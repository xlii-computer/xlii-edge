"""Agent loop: Grok chat completion with tool-use, until no more tool calls.

Two flavors:
  - Agent       : main interactive agent. Full tool set incl. dispatch_subagent.
  - WorkerAgent : read-only investigator dispatched by the main agent.
                  Tools: read_file, list_dir, glob, grep, bash, search_project.
                  No write_file / edit_file / dispatch_subagent.
                  Returns a single string summary, no conversation history retained.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional, Sequence

from rich import box
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.markdown import Markdown
from rich.text import Text

from xlii.agent_dispatch import _ToolDispatchMixin
from xlii.agent_render import (
    _streaming_tail,
)
from xlii.agent_stats import (
    TurnStats,
    _cache_headers,
    _detect_unsupported_claim,
)
from xlii.chat_backend import CUT_OFF_FINISH, CUT_OFF_LINE, tool_message
from xlii.client import Clients
from xlii.config import GlobalConfig, ProjectConfig
from xlii.cost import effective_pricing
from xlii.multimodal import model_supports_vision, prepare_user_turn
from xlii.pool import ClientPool
from xlii.debug_mode import DebugController
from xlii.mode_controller import (
    DiscoveryController,
    ModeController,
    OpsController,
    PlanController,
    MODE_TURN_WITHHELD,
    codex_agent_refusal,
    mode_allowed_tools,
    mode_tools_line,
)
from xlii.rail import RailController
from xlii.tools import (
    ToolContext,
    dispatch_subagent_schema,
    tool_schemas,
)
from xlii.turn_prompt import (
    build_code_system_prompt,
    effective_system_prompt,
)
from xlii.turn_events import AssistantAnswer
from xlii.shell_run import styled_enabled

# Backward-compat re-exports: these symbols now live in the split modules, but
# external call sites still do `from xlii.agent import <name>` (the godzilla
# refactor's re-export-façade rule). Not used locally — kept for the façade.
from xlii.agent_render import _format_tool_preview  # noqa: F401
from xlii.agent_stats import CallStats  # noqa: F401
from xlii.session_state import SessionState  # noqa: F401 — façade + used below
from xlii.tools import WORKER_REGISTRY  # noqa: F401  (tests patch xlii.agent.WORKER_REGISTRY)
from xlii.turn_prompt import (  # noqa: F401
    DISCOVERY_MODE_PREAMBLE,
    OPS_MODE_PREAMBLE,
    PLAN_MODE_PREAMBLE,
    load_prompt,
)
from xlii.worker_agent import WorkerAgent  # noqa: F401

# The public surface, including the re-export façade (the godzilla split kept
# `from xlii.agent import <name>` working for external callers and string-based
# test patches). A name listed here is exported on purpose even when this
# module never reads it — CodeQL reads __all__; a lint-suppression comment it does not.
__all__ = [
    "_format_tool_preview",
    "Agent",
    "build_code_system_prompt",
    "CallStats",
    "DISCOVERY_MODE_PREAMBLE",
    "drain_btw_inbox",
    "drain_btw_inbox_notes",
    "load_prompt",
    "OPS_MODE_PREAMBLE",
    "PLAN_MODE_PREAMBLE",
    "resolve_orchestrator_model",
    "resolve_orchestrator_model_for_session",
    "SessionState",
    "set_tool_iteration_cap",
    "tool_iteration_cap",
    "WORKER_REGISTRY",
    "WorkerAgent",
]


# --------------------------------------------------------------------------- #
#  Main agent
# --------------------------------------------------------------------------- #

def _document_compartment(session: Any) -> bool:
    from xlii.seat_caps import document_compartment

    return document_compartment(session)


def _traffic_compartment(session: Any) -> bool:
    from xlii.seat_caps import traffic_compartment

    return traffic_compartment(session)


def _traffic_cards_only(subs: Any) -> bool:
    from xlii.seat_caps import traffic_cards_only

    return traffic_cards_only(subs)


def _document_cards_only(subs: Any) -> bool:
    from xlii.seat_caps import document_cards_only

    return document_cards_only(subs)


def _live_seat_of(session: Any) -> str:
    """The live seat whose turn this is: a house run (``seat_live`` +
    ``seat_name``) or a /chat room (``seat_room_live`` + ``seat_room``); ''
    when neither, so the radar door refuses even if a schema leaked."""
    if getattr(session, "seat_live", False):
        return str(getattr(session, "seat_name", "") or "")
    if getattr(session, "seat_room_live", False):
        return str(getattr(session, "seat_room", "") or "")
    return ""


def _seat_read_hire(session: Any) -> bool:
    """True when this turn is a seat hired read-only — a house run
    (``seat_star`` + ``hire``) or a /chat room (``seat_room`` +
    ``seat_room_hire``). Mojo's own turn and a coding session are no seat:
    False. Feeds the agent-mode lock a harness or Codex agent cannot honour
    (security-audit-2026-11 S2)."""
    if getattr(session, "seat_star", False):
        hire = getattr(session, "hire", "read")
    elif getattr(session, "seat_room", ""):
        hire = getattr(session, "seat_room_hire", "read")
    else:
        return False
    return str(hire or "read").strip() != "write"


def _book_seat_of(session: Any) -> str:
    """The seat whose turn may touch the buglog: a doctor or selfdesk seat on
    a house run / handoff, or in its /chat room; '' otherwise, so the buglog
    tool refuses even if a schema leaked (proposals/buglog.md B0)."""
    if getattr(session, "seat_doctor", False) or getattr(session, "seat_selfdesk", False):
        return str(getattr(session, "seat_name", "") or "")
    if getattr(session, "seat_room_doctor", False) or getattr(session, "seat_room_selfdesk", False):
        return str(getattr(session, "seat_room", "") or "")
    return ""


def _book_role_of(session: Any) -> str:
    """``holder`` for a doctor seat (Doctor holds the book), ``reader`` for a
    selfdesk seat (Howie reads it), '' for any other turn (decision 1)."""
    if getattr(session, "seat_doctor", False) or getattr(session, "seat_room_doctor", False):
        return "holder"
    if getattr(session, "seat_selfdesk", False) or getattr(session, "seat_room_selfdesk", False):
        return "reader"
    return ""


def tool_iteration_cap(cfg: Any, *, chatish: bool) -> tuple[str, int]:
    """Return (config_knob_name, cap) for the orchestrator tool loop."""
    if chatish and hasattr(cfg, "max_chat_tool_iterations"):
        return "max_chat_tool_iterations", cfg.max_chat_tool_iterations
    return "max_tool_iterations", cfg.max_tool_iterations


def set_tool_iteration_cap(cfg: Any, *, chatish: bool, n: int) -> tuple[str, int]:
    """Set the active cap and return (knob_name, previous_value)."""
    knob, _ = tool_iteration_cap(cfg, chatish=chatish)
    old = getattr(cfg, knob)
    setattr(cfg, knob, n)
    return knob, old


def drain_btw_inbox_notes(session: Any, history: list) -> list[str]:
    """Fold queued ``/btw`` steering notes into *history* as one user message.

    Called at the turn loop's tool boundary (the same safe yield point
    ``request_cancel`` uses) — never mid-tool. The note is marked as an
    interjection so the model reads it as mid-task steering, not a new task.
    Returns the drained notes so a failed turn can restore them before rolling
    back history. Best-effort by construction: a session without the inbox
    (older fakes) is simply a no-op.
    """
    inbox = getattr(session, "btw_inbox", None)
    if not inbox:
        return []
    notes = [str(n).strip() for n in inbox if str(n).strip()]
    inbox.clear()
    if not notes:
        return []
    history.append({
        "role": "user",
        "content": "[steering — the user interjected mid-turn via /btw]\n"
                   + "\n".join(f"- {n}" for n in notes),
    })
    return notes


def drain_btw_inbox(session: Any, history: list) -> bool:
    """Backward-compatible boolean wrapper around :func:`drain_btw_inbox_notes`."""
    return bool(drain_btw_inbox_notes(session, history))


def _restore_btw_inbox(session: Any, notes: list[str]) -> None:
    """Put drained notes back at the front of the inbox when a turn is rolled back."""
    if not notes:
        return
    inbox = getattr(session, "btw_inbox", None)
    if inbox is None:
        return
    inbox[:0] = notes


def resolve_orchestrator_model(
    *,
    cfg: Any,
    model_override: Optional[str] = None,
    conversational: bool = False,
    howto_mode: bool = False,
    chat_tier: Optional[str] = None,
    user_message: Optional[str] = None,
) -> tuple[str, str]:
    """Resolve the model id and config role for the orchestrator slot.

    The orchestrator slot serves code (`orchestrator`), persona chat (`chat`),
    /howto help (`help`), or a sticky loadout/persona/skill pin
    (`model_override`). Howto wins over conversational when both are set so
    help stays on the cheap role. Returns ``(model_id, role)``.

    chat-tiers R1: when the role is ``chat`` and a ``chat_tier`` is set, the
    model comes from that tier's model profile (fast→economy, expert/heavy→
    reason) instead of the plain ``chat`` role. ``auto`` is routed per-message by
    :mod:`xlii.chat_router` — pass ``user_message`` so it can classify (without
    it, ``auto`` resolves to expert). A sticky ``model_override`` (persona/
    loadout/skill pin) still wins — pinning a model is deliberate. With no tier
    set, behavior is byte-identical to before.
    """
    if howto_mode:
        role = "help"
    elif conversational:
        role = "chat"
    else:
        role = "orchestrator"
    if model_override:
        return model_override, role
    if role == "chat" and chat_tier:
        from xlii.chat_tiers import resolve_tier_model

        tier_model = resolve_tier_model(cfg, chat_tier, user_message=user_message)
        if tier_model:
            return tier_model, role
    return cfg.get_model_for_role(role), role


def resolve_orchestrator_model_for_session(
    *,
    cfg: Any,
    agent: Any = None,
    state: Any = None,
) -> tuple[str, str]:
    """Resolve the orchestrator slot from live agent/session + optional REPL state."""
    session = getattr(agent, "session", None) if agent is not None else None
    conversational = bool(getattr(session, "conversational", False))
    howto_mode = bool(
        getattr(state, "howto_mode", False)
        if state is not None
        else getattr(session, "howto_mode", False)
    )
    override = getattr(agent, "model_override", None) if agent is not None else None
    chat_tier = getattr(session, "chat_tier", None) if session is not None else None
    return resolve_orchestrator_model(
        cfg=cfg,
        model_override=override,
        conversational=conversational,
        howto_mode=howto_mode,
        chat_tier=chat_tier,
    )


# SessionState lives in xlii.session_state (nested trust/attachments/meter/…);
# re-exported above for `from xlii.agent import SessionState`.


@dataclass
class Agent(_ToolDispatchMixin):
    pool: ClientPool
    project: ProjectConfig
    cfg: GlobalConfig
    history: list[dict[str, Any]] = field(default_factory=list)
    console: Console = field(default_factory=Console)
    # Unified mode slot (godzilla refactor Track A): at most one of plan / rail /
    # debug is active. Read via plan_mode / rail / debug delegating properties.
    active_mode: Optional[ModeController] = None
    # Session flags + attachments — single owner (see SessionState docstring).
    session: SessionState = field(default_factory=SessionState)
    # Optional gig larynx for this agent (persona oneshot on a keyless node).
    # PlanController.chat_backend still wins when a hired planner is active.
    chat_backend: Optional[Any] = None
    # Plane B — Collections memory when foreign home can mint xAI clients.
    xai_clients: Optional[Clients] = None
    # anthropic-parity P2b-2: this thread's kept tool rounds, for replaying
    # their thinking on an Anthropic brain (chat_backend.ThinkingReplay).
    # Owned here, not by a backend, so a tier row's per-turn backend keeps
    # it; a face talk thread hands in its own. Made on first use.
    thinking_replay: Optional[Any] = None
    # Set in __post_init__ — the system prompt before any /doc attachments.
    # Kept separate so _effective_system_prompt can rebuild fresh each turn.
    base_system_prompt: str = ""
    # Cooperative stop (bg-default P0): set from another thread via
    # request_cancel(); run_turn honors it at tool boundaries only — never
    # mid-write — and clears it on every turn start so a stale request from
    # a turn that already ended can't cancel the next one.
    _cancel_requested: bool = field(default=False, repr=False)

    def request_cancel(self) -> None:
        """Ask the in-flight turn to stop at the next tool boundary (thread-safe:
        a bare bool flip). Also kills any live :func:`xlii.shell_run.capture`
        process group (agent ``bash`` or user shell sharing that runner).
        No-op if no turn is running — run_turn clears the flag."""
        self._cancel_requested = True
        try:
            from xlii.shell_run import kill_live_shell

            kill_live_shell()
        except Exception:
            # The cancel flag above is already set; killing the live shell is an extra courtesy on top of it.
            pass

    # --- delegating accessors (storage lives in self.session) ---
    @property
    def plan_mode(self) -> bool:
        return isinstance(self.active_mode, PlanController)

    @property
    def read_only_tool_palette(self) -> bool:
        """True when the active mode restricts tools to the read-only palette."""
        am = self.active_mode
        if am is None:
            return False
        if isinstance(am, (PlanController, DiscoveryController)):
            return True
        if isinstance(am, DebugController) and am.is_read_only_phase:
            return True
        if isinstance(am, RailController) and am.is_read_only_stage:
            return True
        return False

    @plan_mode.setter
    def plan_mode(self, v: bool) -> None:
        if v:
            self.set_mode(PlanController())
        elif isinstance(self.active_mode, PlanController):
            self.set_mode(None)

    @property
    def discovery_mode(self) -> bool:
        return isinstance(self.active_mode, DiscoveryController)

    @discovery_mode.setter
    def discovery_mode(self, v: bool) -> None:
        if v:
            self.set_mode(DiscoveryController())
        elif isinstance(self.active_mode, DiscoveryController):
            self.set_mode(None)

    @property
    def ops_mode(self) -> bool:
        return isinstance(self.active_mode, OpsController)

    @ops_mode.setter
    def ops_mode(self, v: bool) -> None:
        if v:
            self.set_mode(OpsController())
        elif isinstance(self.active_mode, OpsController):
            self.set_mode(None)

    @property
    def rail(self) -> Optional[RailController]:
        return self.active_mode if isinstance(self.active_mode, RailController) else None

    @rail.setter
    def rail(self, v: Optional[RailController]) -> None:
        if v is None:
            if isinstance(self.active_mode, RailController):
                self.set_mode(None)
        else:
            self.set_mode(v)

    @property
    def debug(self) -> Optional[DebugController]:
        return self.active_mode if isinstance(self.active_mode, DebugController) else None

    @debug.setter
    def debug(self, v: Optional[DebugController]) -> None:
        if v is None:
            if isinstance(self.active_mode, DebugController):
                self.set_mode(None)
        else:
            self.set_mode(v)

    def set_mode(self, new: Optional[ModeController]) -> None:
        """Single mutator for plan / rail / debug modes.

        Exactly one ``ModeController`` may be active. Entering a new mode clears
        siblings. Clearing (``None``) drops the active mode.
        """
        old = self.active_mode

        if old is not new and old is not None:
            old.on_exit(self)

        self.active_mode = None
        self.session.plan_mode = False

        if new is None:
            return

        self.active_mode = new
        if isinstance(new, PlanController):
            self.session.plan_mode = True

        new.on_enter(self)

    @property
    def howto_mode(self) -> bool:
        return self.session.howto_mode

    @howto_mode.setter
    def howto_mode(self, v: bool) -> None:
        self.session.howto_mode = v

    @property
    def image_preview_backend(self) -> str:
        return self.session.image_preview_backend

    @image_preview_backend.setter
    def image_preview_backend(self, v: str) -> None:
        self.session.image_preview_backend = v or "auto"

    @property
    def yolo(self) -> bool:
        return self.session.yolo

    @yolo.setter
    def yolo(self, v: bool) -> None:
        self.session.yolo = v

    @property
    def freeball(self) -> bool:
        return self.session.freeball

    @freeball.setter
    def freeball(self, v: bool) -> None:
        self.session.freeball = v

    @property
    def auto_approve(self) -> set[str]:
        return self.session.auto_approve

    @auto_approve.setter
    def auto_approve(self, v: set[str]) -> None:
        self.session.auto_approve = set(v)

    @property
    def next_turn_temp_override(self) -> Optional[float]:
        return self.session.next_turn_temp_override

    @next_turn_temp_override.setter
    def next_turn_temp_override(self, v: Optional[float]) -> None:
        self.session.next_turn_temp_override = v

    @property
    def model_override(self) -> Optional[str]:
        return self.session.model_override

    @model_override.setter
    def model_override(self, v: Optional[str]) -> None:
        self.session.model_override = v

    @property
    def temperature_override(self) -> Optional[float]:
        return self.session.temperature_override

    @temperature_override.setter
    def temperature_override(self, v: Optional[float]) -> None:
        self.session.temperature_override = v

    @property
    def attached_refs(self) -> list[tuple[str, str]]:
        return self.session.attached_refs

    @attached_refs.setter
    def attached_refs(self, v: list[tuple[str, str]]) -> None:
        self.session.attached_refs = v

    @property
    def attached_docs(self) -> list[tuple[str, str]]:
        return self.session.attached_docs

    @attached_docs.setter
    def attached_docs(self, v: list[tuple[str, str]]) -> None:
        self.session.attached_docs = v

    def _tier_backend_for(self, tier: Any) -> Optional[Any]:
        """The backend a gig / home tier row brings, or a built-in tier's rung
        of a foreign home's ladder (jam-brains J1), or None. A pinned model
        (a seat's brain, a loadout) and a seat's own gig brain outrank the
        owner's tier; a missing gig key says so and the turn runs as usual."""
        if tier is None or self.model_override:
            return None
        if not (getattr(tier, "brain", "") or getattr(tier, "rung", "")):
            return None
        from xlii.brains import backend_brain

        if backend_brain(getattr(self, "chat_backend", None), self.cfg).startswith("gig:"):
            return None
        from xlii.chat_backend import GigError
        from xlii.chat_tiers import tier_backend

        try:
            return tier_backend(self.cfg, tier)
        except GigError as e:
            self.console.print(f"[yellow]tier {tier.name}: {e} — this turn runs on the default brain[/yellow]")
            return None

    def _turn_backend(self) -> Optional[Any]:
        """Chat brain for this turn: hired planner first, else this agent's gig."""
        am = self.active_mode
        if am is not None:
            hired = getattr(am, "chat_backend", None)
            if hired is not None:
                return hired
        # brains B2: a gig / home tier row speaks for exactly this turn.
        tier_backend = getattr(self, "_tier_turn_backend", None)
        if tier_backend is not None:
            return tier_backend
        return getattr(self, "chat_backend", None)

    def __post_init__(self) -> None:
        if not self.history:
            # Per-project override: .xlii/prompts/main.md shadows the package prompt.
            self.base_system_prompt = build_code_system_prompt(self.project)
            self.history.append({"role": "system", "content": self._effective_system_prompt()})
        else:
            # History is pre-populated (e.g. persona chat with last-N turns
            # already loaded). Capture history[0] as the base so /doc re-renders
            # work cleanly.
            if self.history and self.history[0].get("role") == "system":
                self.base_system_prompt = self.history[0]["content"]

    def _effective_system_prompt(self) -> str:
        """Base system prompt + any attached /doc content + the active mode
        directive. Rebuilt each turn in run_turn() so /doc, /undoc, and mode
        changes take effect immediately without replaying history.

        Mode directives live here (not on the user message) so they apply only
        while active — baking them into history meant an approved plan's
        execution turns still carried "you are in plan mode, do not write"
        text from earlier turns."""
        return self._system_prompt_parts()[0]

    def _system_prompt_parts(self) -> tuple[str, str]:
        """``(prompt, rail)`` — see :meth:`_system_prompt_layers`."""
        prompt, rail, _sections = self._system_prompt_layers()
        return prompt, rail

    def _system_prompt_layers(self) -> tuple[str, str, list[tuple[str, str]]]:
        """``(prompt, rail, sections)``: the system prompt every path sends, its
        frozen RAIL — the prefix that does not change within a sitting
        (anthropic-parity P1).

        The rail is the base prompt plus the house addendum: both derive from
        files and config only (packaged/overridden prompt, project profile,
        system profile, skills, roster, provider rows), never from a clock, a
        counter or a per-turn value. Everything composed after it is the
        TAIL: the budget note, project rules (their scope grows as the turn
        touches files), the code overlay, attached docs, the mode directive
        and (added by the caller) the writable domain. The split is a boundary
        over the one string, not a second string — ``prompt`` is byte-for-byte
        what it was before P1, and only a backend that asks for the boundary
        (``takes_system_rail``) ever sees it.

        ``sections`` names the same tail ingredients, in tail order (P2b-1):
        ``budget``, ``project rules``, ``code overlay``, ``doc <name>`` per
        attached doc, ``mode``. A model with the mid-conversation channel is
        sent only the sections that changed (turn_prompt.tail_update)."""
        sections: list[tuple[str, str]] = []
        mode_directive = None
        if self.active_mode is not None:
            # P2a: the palette is the same in every mode, so the directive
            # names what THIS mode may call — one generated line ahead of the
            # mode's own text. Tail only: the rail below never sees it.
            try:
                tools_line = self._mode_tools_line() + "\n\n"
            except Exception:
                tools_line = ""  # a fake or half-built agent: the gate still refuses
            mode_directive = tools_line + self.active_mode.get_system_directive()
        from xlii.project_rules import current_scope_paths, rules_addendum

        from xlii.child_env import guest_turn

        base = self.base_system_prompt
        if (
            self.session.conversational
            and not self.session.howto_mode
            and not getattr(self.session, "seat_star", False)
            and not guest_turn()     # the agents, their cards, the machines: the owner's to know
        ):
            from xlii.turn_prompt import house_assigner_addendum

            extra = house_assigner_addendum(getattr(getattr(self, "project", None), "xli_dir", None))
            if extra:
                base = base + "\n\n" + extra
        # Tool guidance (proposals/tool-guidance.md T0): the owner's files on
        # how to drive the tools here — desk, accepted project, seat. Files
        # only, so it is rail; a narrow (lean) run carries none.
        try:
            from xlii.tool_guidance import turn_guidance

            guidance = turn_guidance(self.session, getattr(self, "project", None))
        except Exception:
            guidance = ""  # a fake or half-built agent, an unreadable config dir: no guidance
        if guidance:
            base = base.rstrip() + "\n\n" + guidance
        # Trailing whitespace on the rail is not part of it: the composition
        # below may rstrip() the base before appending a section.
        rail = base.rstrip()
        from xlii import xlii_debug

        debug = xlii_debug.preamble()
        if debug:
            # /xlii-debug (owner 2026-10-25): every line acted on fresh, history kept
            base = base + "\n\n" + debug
            sections.append(("debug mode", debug))
        note = getattr(self.session, "budget_note", None)
        if note:
            budget = (
                f"[BUDGET] {note} Factor this into any costly action you propose "
                "(large swarms, loops, big context). You cannot change the account."
            )
            base = base + "\n\n" + budget
            sections.append(("budget", budget))
        try:
            from xlii import operator_hand as _hand

            if _hand.armed(self.session, getattr(self, "cfg", None)):
                # tail, not rail: the same thread is armed at the desk and
                # bare on the phone
                base = base + "\n\n" + _hand.NOTE
                sections.append(("operator hand", _hand.NOTE))
        except Exception:
            pass  # a fake or half-built agent holds no hand
        project = getattr(self, "project", None)
        if project is not None:
            scope = current_scope_paths(self.session, project.project_root)
            # `xlii code` preview (state_dir_override) reads no project rules —
            # neither the folder's .xlii/rules nor its .agents/rules: a folder not
            # adopted with init does not write the system prompt.
            preview = getattr(project, "state_dir_override", None) is not None
            rules = rules_addendum(project.xli_dir, scope,
                                   project_root=None if preview else project.project_root)
            if rules:
                base = base + "\n\n" + rules
                sections.append(("project rules", rules.strip()))
        # ------------------------------------------------------------------
        # THE CODE OVERLAY INJECTION POINT (panel-hub H4, §7 / §9).
        #
        # What it contains: one delimited section of application-owned style
        # instructions selected by the attached seat's `overlay` preset.
        # Free-form text and seat names never enter this section; schema and
        # length are checked at save and unknown presets render nothing.
        #
        # Where it sits: BELOW the rail (build_code_system_prompt) and the
        # project rules, ABOVE attached docs / the mode directive. Only the
        # nameless code agent gets it — Mojo talk, howto, seat rooms and house
        # tickets return `base` untouched — and dispatched workers never see
        # this property at all (WorkerAgent builds its own prompt).
        #
        # What moving it changes: into WorkerAgent, workers would inherit a
        # voice they must not have. Prompt placement is not a security boundary:
        # the closed preset lookup, not the delimiter, excludes arbitrary
        # instructions. Hackable in the open — change your own
        # install if you want the overlay to drive; ask howie or doctor about
        # what it costs. A changed install shows in About (alt-version).
        # ------------------------------------------------------------------
        from xlii.code_overlay import apply_code_overlay

        overlaid = apply_code_overlay(base, self.session, getattr(self, "cfg", None))
        if overlaid != base:
            sections.append(("code overlay", overlaid[len(base.rstrip()):].strip()))
        base = overlaid
        prompt = effective_system_prompt(
            base, self.attached_docs, mode_directive
        )
        from xlii.turn_prompt import doc_section

        for name, content in self.attached_docs or []:
            sections.append((f"doc {name}", doc_section(content)))
        if mode_directive is not None:
            sections.append(("mode", mode_directive.strip()))
        # A boundary that is not a prefix (an override that rewrote the base)
        # names no rail: the backend then treats the prompt as one block.
        return prompt, (rail if prompt.startswith(rail) else ""), sections

    @property
    def clients(self) -> Clients:
        xc = getattr(self, "xai_clients", None)
        if xc is not None:
            return xc
        return self.pool.primary()

    def _model_role(self) -> str:
        """The config model role for this turn's orchestrator slot.

        - code → ``orchestrator``
        - persona chat → ``chat``
        - /howto overlay → ``help`` (cheap; not the chat flagship)

        A persona/loadout ``model_override`` still wins over this (resolved at
        the call site for the model id; role string still reflects the surface).
        """
        _, role = resolve_orchestrator_model(
            cfg=self.cfg,
            model_override=self.model_override,
            conversational=self.session.conversational,
            howto_mode=self.session.howto_mode,
        )
        return role

    def orchestrator_model_and_role(
        self, user_message: Optional[str] = None,
        tier_override: Optional[str] = None,
    ) -> tuple[str, str]:
        """Active orchestrator-slot model and the config role it resolved from.

        *user_message* lets the ``auto`` chat tier route per-message; callers
        without a message in hand (status line, vision-gate probes) get the
        no-message default (auto→expert). *tier_override* is the one-shot
        ``>>tier`` sigil (Vector D) — it outranks the sticky session tier for
        this resolution only.
        """
        return resolve_orchestrator_model(
            cfg=self.cfg,
            model_override=self.model_override,
            conversational=self.session.conversational,
            howto_mode=self.session.howto_mode,
            chat_tier=tier_override or getattr(self.session, "chat_tier", None),
            user_message=user_message,
        )

    def _turn_subscriptions(self) -> list[str]:
        """The cards this turn may call. An agent desk's are its loadout, never
        a plugins.txt in the desk it writes (a stale one from before
        2026-10-11 must stay inert). A traffic card is dropped from every
        turn but a traffic compartment's — Mojo, a /chat room and every other
        seat never hold one, wherever it was written (porter guard 1). A
        guest's turn plays only the cards named for one (speak-easy #88)."""
        from xlii.child_env import guest_turn
        from xlii.plugin import live_subscriptions
        from xlii.seat_caps import gate_market, gate_traffic

        star = getattr(self.session, "seat_star", False)
        if ((star and (getattr(self.session, "seat_agent_desk", False) or getattr(self.session, "seat_loadout_only", False)))
                or (getattr(self.session, "seat_room", "") and getattr(self.session, "seat_room_loadout_only", False))):
            # its loadout, never the desk's plugins.txt (a cards-only seat: G-sandbox review M2)
            subs = [str(x) for x in (getattr(self.session, "extra_subscriptions", None) or ())]
        else:
            subs = live_subscriptions(self.project, self.session)
        subs = gate_market(gate_traffic(subs, self.session), self.session)
        if guest_turn():
            from xlii.tool_schemas import GUEST_CARDS

            subs = [s for s in subs if s in GUEST_CARDS]
        return subs

    def _assemble_turn_schemas(
        self, resolved_chat_tier: Any,
    ) -> tuple[list[dict[str, Any]], set[str], Optional[tuple[str, ...]], tuple[str, ...]]:
        """Build this turn's advertised tool palette, the tools the active
        mode may call (anthropic-parity P2a: the palette is the same in every
        mode, the allowed set is the mode's), and the write-scope.

        Straight-line phase lifted verbatim out of :meth:`run_turn` (the
        ~195-line schema-gating sequence). No control-flow escapes; returns
        the four values the turn body consumes downstream. Side effects on
        ``self`` (system-prompt refresh, door-tool registration) are preserved.
        """
        # Path-scoped write profile (plan-write-domain P0) — DERIVED from the
        # active mode every turn, never stored, so there is no flag to forget:
        # plan mode writes only under <xli_dir>/plans/ (planning IS writing);
        # every other profile denies plans/ (the implementer can't edit the
        # spec — plan_check is its one sanctioned write there).
        self._hand_armed = False        # set below, only on Mojo's own local-desk turn
        if self.active_mode is not None:
            # getattr default: fakes / third-party controllers may predate the
            # protocol method (same posture as is_instrument_phase below).
            _write_scope = getattr(self.active_mode, "write_scope", None)
            write_allow, write_deny = (
                _write_scope(self.project.xli_dir)
                if callable(_write_scope) else (None, ())
            )
        else:
            _plans = (Path(self.project.xli_dir) / "plans").resolve()
            write_allow, write_deny = None, (str(_plans),)
        # Refresh the system prompt so /doc and /undoc take effect immediately.
        # Cheap when no docs are attached (string identity check); rebuilds
        # only when the attached set changed.
        self._system_rail = ""
        self._system_tail = None
        self._tail_sections: list[tuple[str, str]] = []
        if self.history and self.history[0].get("role") == "system":
            sys_content, self._system_rail, self._tail_sections = self._system_prompt_layers()
            if write_allow:
                # Name the REAL writable domain — keyed off the derived profile,
                # never the mode: under state_dir_override / a symlinked .xlii
                # the plans dir is NOT <project_root>/.xlii/plans, and the model
                # must be told the path that will actually be accepted.
                sys_content += (
                    "\n\nWritable domain this turn: "
                    + ", ".join(write_allow)
                    + " — write your plan file(s) there; writes anywhere else "
                    "are refused."
                )
                self._tail_sections.append(
                    ("writable domain", sys_content.rsplit("\n\n", 1)[-1]))
            # A talk thread's per-turn ambient (talk_thread.py, 2026-10-10):
            # bearings, recall, the desk note ride as named tail sections
            # after everything else, so the human message is only what the
            # owner typed. Set by the persona one-shot on a thread only.
            for name, text in getattr(self, "turn_ambient", None) or ():
                sys_content += "\n\n" + text
                self._tail_sections.append((name, text))
            self.history[0] = {"role": "system", "content": sys_content}
            if self._system_rail:
                # anthropic-parity P2b-1: everything after the rail is this
                # turn's tail; _record_turn_tail anchors it to the turn's
                # human message once that is in history.
                self._system_tail = sys_content[len(self._system_rail):]

        if self.active_mode is None and self.session.conversational:
            try:
                from xlii.door_tools import register as register_door_tools

                register_door_tools()
            except Exception:
                pass  # the door tools are a Mojo convenience; a broken registration leaves the plain palette
        # anthropic-parity P2a (owner 2026-10-10: "one stable tool list for
        # every mode is fine"): every controller turn of the ORCHESTRATOR
        # advertises the same palette as a plain code turn — the full code
        # palette — and never its own. Tools render ahead of the system prompt
        # on Anthropic and xAI caches by prefix, so a palette that changed
        # with the mode missed the cached tools AND the rail on every mode
        # switch. A mode gates at dispatch instead (allowed_tools, returned
        # below). The surface profiles below (howto, chat, doors) still apply
        # only when no controller holds the turn: on the chat surface a
        # controller turn is the code palette.
        #
        # Not the orchestrator's palette, so unchanged from before P2a: a
        # hired planner (`/plan --with`) lives and dies with plan mode on a
        # foreign brain, so a stable list buys it no cache and a smaller gig
        # model pays for every extra tool — it keeps plan mode's own palette,
        # stripped to what that brain can call (plan-surface T2). Seat rooms
        # and seat tickets replace the palette below; workers build their own.
        hired_planner = (
            getattr(self.active_mode, "chat_backend", None)
            if self.active_mode is not None else None
        )
        if hired_planner is not None:
            schemas = [
                s for s in self.active_mode.tool_schemas(self.project.xli_dir)
                if hired_planner.allows_tool(s["function"]["name"])
            ]
        else:
            schemas = tool_schemas() + [dispatch_subagent_schema()]
        # chat-tiers: offer the deep-search escape hatch only to turns that
        # resolved to expert. Resolved heavy runs the coordinator
        # automatically below; resolved fast must stay cheap.
        from xlii.chat_backend import home_is_xai

        if (
            self.active_mode is None
            and self.session.conversational
            and resolved_chat_tier is not None
            and resolved_chat_tier.name == "expert"
            and home_is_xai(self.cfg)
        ):
            from xlii.chat_router import request_deep_search_schema

            schemas = schemas + [request_deep_search_schema()]
        # howto-fast T2 — the /howto overlay is a Q&A palette, not a coding one:
        # read-only investigation plus command_help (the pull side of howto's
        # compact command index) / help_topic / provider_docs, no web. Gated ahead
        # of the chat block because howto is entered from BOTH surfaces and is
        # the narrower, more specific contract: on a chat desk its allowlist
        # must win, or the model loses command_help exactly where it needs it.
        # Same shape as the chat gate — only the controllerless case: a
        # controller turn keeps the code palette and gates at dispatch (P2a).
        if self.active_mode is None and self.session.howto_mode:
            from xlii.mode_contract import howto_tools_policy

            policy = howto_tools_policy()
            schemas = [
                s for s in schemas if policy.permits(s["function"]["name"])
            ]
        # V3b — chat is the safe REPL: the chat surface's capability profile
        # (mode_contract) strips write tools + subagent dispatch outright.
        # Project-blind by default; /chat --read-proj widens the session to
        # the read-only palette. K1 then re-adds dispatch_subagent when the
        # caller armed session.hire (read or write) — Mojo stays project-blind;
        # the worker is her hands. hire="none" keeps talk-only (live /chat).
        # Occupancy sitting is not this gate. Only the chat surface
        # (conversational, no controller) is gated — code, controller modes,
        # and non-chat sessions are untouched. `elif`: a howto turn already
        # took the narrower Q&A palette above, and hiring a worker is not a
        # help question — /howto off returns the desk to Mojo's hands.
        elif self.active_mode is None and self.session.conversational:
            from xlii.mode_contract import chat_tools_policy

            policy = chat_tools_policy(
                read_proj=getattr(self.session, "chat_read_proj", False)
            )
            schemas = [
                s for s in schemas if policy.permits(s["function"]["name"])
            ]
            if self.session.hire != "none":
                schemas += [dispatch_subagent_schema()]
            # Mojo's operator hand (proposals/mojo-operator-hand.md O1): at the
            # local desk, opted in, her own turn holds bash and the three read
            # tools — no write_file / edit_file. operator_hand.armed is the
            # whole rule; the gate and the secrets wall ride the ToolContext.
            from xlii import operator_hand as _hand

            if _hand.armed(self.session, getattr(self, "cfg", None)):
                self._hand_armed = True
                schemas = _hand.add_hand(schemas, tool_schemas())
        # K6 — door tools only when CapabilityProfile.door_tools permits.
        # Chat (conversational, no controller) allows CHAT_DOOR_TOOLS; code
        # posture without a controller must not advertise them even if they
        # remain registered from an earlier talk turn. The howto overlay is
        # its own posture on the same axis (howto-fast T2): it keeps
        # explain_xlii — asking the shipped self-doc IS the help question —
        # and drops the five doors that move the desk or write.
        from xlii.mode_contract import CHAT_DOOR_TOOLS, get_mode

        if self.active_mode is None and self.session.howto_mode:
            door_policy = get_mode("howto").capabilities.door_tools
        elif self.active_mode is None and self.session.conversational:
            door_policy = get_mode("chat").capabilities.door_tools
        else:
            door_policy = get_mode("code").capabilities.door_tools
        schemas = [
            s for s in schemas
            if s["function"]["name"] not in CHAT_DOOR_TOOLS
            or door_policy.permits(s["function"]["name"])
        ]
        # A roster seat's ROOM: palette REPLACE, additive — the same builder
        # house tickets use plus the reader's fan-out hand. The subtractive
        # version of this block spent 2026-09-20/21 chasing leaks one at a
        # time (explain_xlii spoke as the platform; desk_switch let sarah
        # eject the owner to mojo). Built from zero, there is nothing to
        # strip: doors, assigner, and platform self-doc never enter.
        if getattr(self.session, "seat_room", ""):
            from xlii.seat_room import seat_room_schemas, seat_room_write_allow

            schemas = seat_room_schemas(self.session)
            # A packauthor room's write tools are path-gated to
            # .xlii/packs/drafts/ on the DESK. The work desk is lab_project
            # first: the face's per-message agent keeps agent.project on the
            # ISLAND and carries the desk only as lab_project (2026-09-23:
            # drafts scope landed on the island while lint read the desk).
            # No active_mode here, so write_allow defaulted to plans-deny
            # above — override it to the drafts scope.
            _desk = (getattr(self, "lab_project", None)
                     or getattr(self.session, "lab_project", None)
                     or self.project)
            _room_allow = seat_room_write_allow(
                self.session, getattr(_desk, "project_root", None))
            if _room_allow:
                write_allow, write_deny = list(_room_allow), ()
        # House-team seat_star: palette replace, not a one-name strip.
        # Oneshot is conversational, so chat_tools_policy already dropped
        # file tools and K1 re-added only dispatch_subagent. Replace the
        # whole set with the seat hire palette.
        if getattr(self.session, "seat_star", False):
            from xlii.seat_run import seat_run_schemas

            hire = getattr(self.session, "hire", "read") or "read"
            conductor = bool(getattr(self.session, "conductor", False))
            plugins = bool(getattr(self.session, "seat_plugins", False))
            images = bool(getattr(self.session, "seat_images", False))
            packauthor = bool(getattr(self.session, "seat_packauthor", False))
            # A packauthor ticket carries the room's two halves together: the
            # draft-writer tools AND the drafts path-gate on the ticket's
            # workplace (bind_seat_agent sets it as lab_project). No root to
            # gate ⇒ no writer tools — they never ride without the gate.
            if packauthor:
                from xlii.seat_room import drafts_write_allow

                _desk = (getattr(self, "lab_project", None)
                         or getattr(self.session, "lab_project", None)
                         or self.project)
                _allow = drafts_write_allow(getattr(_desk, "project_root", None))
                if _allow:
                    write_allow, write_deny = list(_allow), ()
                else:
                    packauthor = False
            # An agent_desk seat's OWN project sandbox — ~/.xlii/agents/<seat>/
            # desk/ — is both its read desk and its ONLY write scope. Durable
            # across runs and independent of the ticket workplace (a Home-desk
            # house job's is a throwaway temp dir). Its reads (search/list/glob/
            # grep) and writes (write_file/edit_file) are gated to this area and
            # nowhere else outside projects (proposals/agent-desk.md).
            agent_desk = bool(getattr(self.session, "seat_agent_desk", False))
            if agent_desk:
                from xlii.agent_desk import ensure_agent_desk

                desk_cfg = ensure_agent_desk(getattr(self.session, "seat_name", "") or "agent")
                self.project = desk_cfg
                self.lab_project = desk_cfg
                # its .xlii/ is xlii's settings for the desk (plugins.txt, the
                # project file): a seat that could write there could subscribe
                # itself to a card it was never given (2026-10-11)
                write_allow, write_deny = [str(desk_cfg.project_root)], (str(desk_cfg.xli_dir.resolve()),)
            seatbuilder = bool(getattr(self.session, "seat_seatbuilder", False))
            doctor = bool(getattr(self.session, "seat_doctor", False))
            selfdesk = bool(getattr(self.session, "seat_selfdesk", False))
            live = bool(getattr(self.session, "seat_live", False))
            schemas = seat_run_schemas(hire, conductor=conductor,
                                       plugins=plugins, images=images,
                                       packauthor=packauthor,
                                       agent_desk=agent_desk,
                                       seatbuilder=seatbuilder, doctor=doctor,
                                       selfdesk=selfdesk, live=live,
                                       cards_only=bool(getattr(self.session, "seat_loadout_only", False)),
                                       seat_name=str(getattr(self.session, "seat_name", "") or ""))
            if getattr(self.session, "reflex_handoff", False):
                from xlii.tool_schemas import hand_back_tool_schemas

                schemas = schemas + hand_back_tool_schemas()
            # A narrow run (proposals/radio.md R4: the request line): the whole
            # palette is that one — the seat's hire, cards and hand_back are gone.
            narrow = str(getattr(self.session, "seat_palette", "") or "")
            if narrow:
                from xlii.seat_run import narrow_palette_schemas

                schemas = narrow_palette_schemas(narrow)
        # The coding router (proposals/coding-router.md): a conductor seat the
        # owner switched it on for sees the routed delegate_harness — a kind
        # per step, the router picks the lane. Off, the list is untouched.
        if any(s["function"]["name"] == "delegate_harness" for s in schemas):
            from xlii.coding_router import routed_palette

            schemas = routed_palette(
                schemas, getattr(self, "cfg", None),
                str(getattr(self.session, "seat_name", "") or getattr(self.session, "seat_room", "") or ""))
        # House-team P2: assign_seat / job_result only on Mojo talk when the
        # roster is non-empty. Strip any leak from register_agent_tool so [$]
        # and empty-roster chat stay byte-identical to today's names.
        from xlii.tool_schemas import HOUSE_SEAT_DOORS, house_seat_door_schemas

        schemas = [
            s for s in schemas
            if s["function"]["name"] not in HOUSE_SEAT_DOORS
        ]
        if (
            self.active_mode is None
            and self.session.conversational
            and not self.session.howto_mode
            and not getattr(self.session, "seat_star", False)
            # a seat's /chat room is a seat, not Mojo: it never assigns a seat
            # (dj's room carried both doors, found 2026-10-14)
            and not getattr(self.session, "seat_room", "")
        ):
            try:
                from xlii.roster import load_roster

                have_seats = bool(load_roster().seats)
            except Exception:
                have_seats = False
            if have_seats:
                schemas = schemas + house_seat_door_schemas()
        own_palette = (
            hired_planner is not None
            or bool(getattr(self.session, "seat_room", ""))
            or bool(getattr(self.session, "seat_star", False))
        )
        # Seat and hired-planner palettes are built exactly as before P2a: the
        # outbox grant only on a controllerless turn, their own order, and the
        # mode ignored under a seat palette — so what they advertise is what
        # they may call.
        schemas = self._sitting_tool_gates(
            schemas, outbox=(not own_palette) or self.active_mode is None)
        allowed_tools = {s["function"]["name"] for s in schemas}
        if not own_palette:
            # One deterministic order for the orchestrator (P2a): registration
            # history (door tools, project tools loaded mid-sitting) never
            # reorders the bytes.
            schemas = sorted(schemas, key=lambda s: s["function"]["name"])
            # Dispatch-time enforcement (plan-write-domain P0, P2a): what the
            # model may call THIS turn. P2a changes what the model sees, never
            # what a mode may do: narrowing the stable palette to the mode's
            # palette and withholding the outbox grant gives back exactly the
            # set the mode's own palette yielded before (every other filter is
            # per name, so the two orders commute). Anything else is refused at
            # dispatch with a tool_result naming the mode and the tool.
            allowed_tools = self._mode_turn_allowed(allowed_tools)
        from xlii.seat_caps import compartment_drop

        drop = compartment_drop(self.session)
        if drop:
            # a document-reading turn holds nothing that reaches past its study;
            # a traffic seat's (porter's) also loses ask_seat (porter guard 7)
            schemas = [s for s in schemas if s["function"]["name"] not in drop]
            allowed_tools = set(allowed_tools) - drop
        # A paid render is the owner's (2026-10-18): a turn no owner can answer
        # (a background seat ticket, a job, a headless body — tools.owner_absent)
        # holds no paid media tool, so no brain spends a turn on a render it can
        # never be approved for. yolo is the owner's standing yes and keeps them,
        # and a ticket's live spend grant keeps the ones it covers: the owner's
        # approve given in advance (proposals/spend-grants.md).
        from xlii.spend_grants import covered_tools
        from xlii.tool_schemas import PAID_MEDIA_TOOLS
        from xlii.tools import owner_absent

        if not self.yolo and owner_absent(self.session):
            gone = PAID_MEDIA_TOOLS - covered_tools(self.session)
            schemas = [s for s in schemas if s["function"]["name"] not in gone]
            allowed_tools = set(allowed_tools) - gone
        # Last, so that nothing above can add to it: a guest's turn holds only
        # the tools named for one (speak-easy #88). A narrow run is left as it
        # is: the radio's request line holds its own few hands and nothing else,
        # and a station a guest had started keeps the mark for every listener.
        from xlii.child_env import guest_turn

        if guest_turn() and not getattr(self.session, "seat_palette", ""):
            from xlii.tool_schemas import GUEST_TOOLS

            schemas = [s for s in schemas if s["function"]["name"] in GUEST_TOOLS]
            allowed_tools = set(allowed_tools) & GUEST_TOOLS
        return schemas, allowed_tools, write_allow, write_deny

    def _mode_turn_allowed(self, advertised: set[str]) -> set[str]:
        """The advertised (stable) names narrowed to the active mode: its
        palette function's names, minus what the outbox grant added
        (``MODE_TURN_WITHHELD``). No mode: the advertised set itself."""
        mode_allowed = mode_allowed_tools(
            self.active_mode, getattr(getattr(self, "project", None), "xli_dir", None))
        if mode_allowed is None:
            return set(advertised)
        return (set(advertised) & mode_allowed) - MODE_TURN_WITHHELD

    def _mode_tools_line(self) -> str:
        """The directive's ``[MODE TOOLS]`` line for the active mode, from the
        turn's true allowed set against the palette it advertises. Rebuilds
        the orchestrator's mode-turn palette without side effects: on a mode
        turn the surface profiles, door registration and house doors never
        run, so the code palette, the code door strip and the sitting gates
        are the whole of it."""
        from xlii.mode_contract import CHAT_DOOR_TOOLS
        from xlii.tool_schemas import HOUSE_SEAT_DOORS

        hired = getattr(self.active_mode, "chat_backend", None)
        if hired is not None:
            base = [s for s in self.active_mode.tool_schemas(self.project.xli_dir)
                    if hired.allows_tool(s["function"]["name"])]
        else:
            base = tool_schemas() + [dispatch_subagent_schema()]
        base = [s for s in base
                if s["function"]["name"] not in CHAT_DOOR_TOOLS | HOUSE_SEAT_DOORS]
        advertised = {s["function"]["name"]
                      for s in self._sitting_tool_gates(base, outbox=hired is None)}
        allowed = advertised if hired is not None else self._mode_turn_allowed(advertised)
        return mode_tools_line(self.active_mode, allowed, advertised)

    def _sitting_tool_gates(
        self, schemas: list[dict[str, Any]], outbox: bool = True,
    ) -> list[dict[str, Any]]:
        """The palette filters that follow the SITTING, never the mode
        (anthropic-parity P2a): subscribed plugins, a mail account, the
        provider_docs switch, the outbox grant, and the brain's own capability
        strip. Shared by the turn palette and the mode directive's tools line,
        so the line names only tools the palette actually carries.
        ``outbox=False`` (a hired planner's own palette) only strips a dead
        send_file, as every mode turn did before P2a."""
        # Hide plugin_search / plugin_get when no plugins are subscribed —
        # otherwise the agent has tools that always return NO_PLUGIN_MATCH.
        # The router (the turn handed assign_seat) keeps plugin_search: its
        # search covers the whole house, every seat's cards and the tasks,
        # whatever this desk subscribes (house_view, 2026-10-18).
        if not self._turn_subscriptions():
            names = {s["function"]["name"] for s in schemas}
            hide = {"plugin_get"} if "assign_seat" in names else {"plugin_search", "plugin_get"}
            schemas = [s for s in schemas if s["function"]["name"] not in hide]
        # Hide read_email / search_email / send_email when no account is
        # configured — otherwise chat burns its tight iteration cap retrying
        # a guaranteed "no email accounts" fail.
        from xlii.tool_schemas import (
            apply_email_account_gate,
            apply_outbox_gate,
            apply_provider_docs_gate,
        )
        schemas = apply_email_account_gate(schemas, self.cfg)
        schemas = apply_provider_docs_gate(schemas, self.cfg)
        # Media-out: send_file exists exactly when the session has an outbox —
        # the daemon's `ask --outbox` grant, or a local surface's own (TUI /
        # inline; xlii/outbox.py). The grant deliberately runs AFTER the
        # chat-surface strip (delivery goes only to the peer already in this
        # conversation). It no longer reads the mode (P2a): /plan's palette
        # carries generate_image when the sitting has an outbox, and plan
        # mode's dispatch gate refuses it — paid spend never runs from a
        # read-only mode.
        schemas = apply_outbox_gate(
            schemas, getattr(self.session, "outbox_dir", None) if outbox else None)
        # P0 pin: outbox inject (above) then capability strip (below). Never
        # reverse — foreign home would see generate_image again after the strip.
        # Gig larynx (persona oneshot on a keyless node, or a hired planner):
        # strip server/media tools the foreign brain cannot call.
        turn_backend = self._turn_backend()
        if turn_backend is not None:
            schemas = [
                s for s in schemas
                if turn_backend.allows_tool(s["function"]["name"])
            ]
        return schemas

    def _resolve_turn_temperature(self) -> tuple[float, bool]:
        """Resolve this turn's temperature + chat-ish flag.

        Straight-line phase lifted verbatim out of :meth:`run_turn`. Consumes
        (and clears) the one-shot ``next_turn_temp_override`` side effects on
        ``self``; returns ``(temperature, _chatish)`` for the turn body.
        """
        # Resolve temperature for this turn: one-shot /temp override wins, then a
        # sticky persona temperature_override (loadout), else the configured temp.
        slot_role = self._model_role()
        # help shares chat temperature (no separate help_temperature knob).
        _chatish = slot_role in ("chat", "help")
        if self.next_turn_temp_override is not None:
            chat_only = getattr(self.session, "next_turn_temp_chat_only", False)
            if not chat_only or _chatish:
                temperature = self.next_turn_temp_override
                self.next_turn_temp_override = None
                self.session.next_turn_temp_chat_only = False
            elif self.temperature_override is not None:
                temperature = self.temperature_override
            else:
                # Reached only when the override is chat-only and this turn is
                # not chat-ish, so the orchestrator temp is the only option.
                temperature = self.cfg.orchestrator_temp()
        elif self.temperature_override is not None:
            temperature = self.temperature_override
        elif _chatish:
            temperature = self.cfg.chat_temp()
        else:
            temperature = self.cfg.orchestrator_temp()
        return temperature, _chatish

    def run_turn(
        self, user_message: str, attachments: Optional[Sequence[Any]] = None,
        tier_text: Optional[str] = None,
        cancelled: Optional[Callable[[], bool]] = None,
    ) -> tuple[str, set[str], TurnStats]:
        from xlii import xlii_debug

        xlii_debug.turn_start()
        self._redacted_calls = 0                 # paranoid P2: this turn's redacted model calls
        routing = self._start_routing_check(user_message)
        try:
            result = self._run_turn_body(
                user_message, attachments, tier_text=tier_text, cancelled=cancelled,
            )
            # brains B4: one ledger line per model this turn used. Never raises.
            from xlii.brain_ledger import record_agent_turn

            record_agent_turn(self, result[2])
            if routing is not None:
                self._land_routing_hint(routing, user_message)
            self._land_redacted_mark()
            return result
        except Exception as e:
            # buglog B2: a failed turn files a self draft (never raises).
            from xlii.buglog_self import file_self

            file_self("turn", "the turn failed", f"{type(e).__name__}: {e}",
                      project=str(getattr(self.project, "name", "") or ""))
            raise
        finally:
            # /xlii-debug: what this turn filed in the buglog, and how to send it
            _debug_note = xlii_debug.turn_note()
            if _debug_note:
                self._turn_note(_debug_note)
            # A tier row's brain lasts one turn; the next line is back on the
            # sticky tier (or the agent's own brain).
            self._tier_turn_backend = None
            # One-shot freeball (`/yolo --freeball <task>`): this turn ran
            # gates-down; restore the prior tier now the turn is over. Wraps the
            # WHOLE turn — setup and the deep-search prelude raise before the
            # main loop's try — so an interrupted or failed turn still reverts;
            # leaving the gates down would be the dangerous failure mode. No-op
            # for the session TOGGLE form and every normal turn
            # (freeball_restore stays None).
            restore = getattr(self.session, "freeball_restore", None)
            if restore is not None:
                self.session.trust_tier = restore
                self.session.freeball_restore = None

    def _run_turn_body(
        self, user_message: str, attachments: Optional[Sequence[Any]] = None,
        tier_text: Optional[str] = None,
        cancelled: Optional[Callable[[], bool]] = None,
    ) -> tuple[str, set[str], TurnStats]:
        if self.cfg is not None:
            from xlii.brain_posture import sync_session

            sync_session(self, self.cfg)
        # A stop requested against a previous turn (or against a shell command,
        # which can't honor it) must not cancel THIS turn.
        self._cancel_requested = False
        # What this turn does, counted by code: the face's stuck pill reads it
        # (xlii.turn_signals, owner 2026-10-25).
        from xlii.turn_signals import TurnSignals

        self.turn_signals = TurnSignals()

        def _cancel_requested() -> bool:
            if self._cancel_requested:
                return True
            if cancelled is not None and cancelled():
                self._cancel_requested = True
                return True
            return False

        # chat-tiers: the raw user intent, captured before the shell-context /
        # plan-refresher prefixes are folded in below, so the `auto` tier's
        # router classifies what the user actually typed. ``tier_text`` is the
        # same capture for callers whose message arrives PRE-augmented (the
        # persona one-shot fuses journal+wiki ambient ahead of the prompt) —
        # without it the router classifies the injected context (URLs in a
        # journal dump read as a fresh-data ask → a greeting fanned out into
        # a heavy deep search).
        _raw_user_message = tier_text if tier_text is not None else user_message
        resolved_chat_tier = None
        deep_search_turn = False
        jam_turn = ""
        _sigil_tier = None
        if self.active_mode is None and self.session.conversational:
            from xlii.chat_tiers import (
                STRATEGY_DEEP_SEARCH,
                resolve_tier,
                split_tier_sigil,
            )

            # `>>tier message` (Vector D): a one-shot override — wins over the
            # sticky /tier for THIS message, stripped so the model never sees
            # the sigil. Recognized only where the tier machinery consumes it
            # (a conversational turn); elsewhere the text passes through intact.
            # Split on the RAW prompt: in a pre-augmented message the sigil
            # sits at the head of the prompt, which is the TAIL of the blob.
            _sigil_tier, _stripped = split_tier_sigil(_raw_user_message, cfg=self.cfg)
            if _sigil_tier is not None:
                if user_message.endswith(_raw_user_message):
                    user_message = (
                        user_message[: len(user_message) - len(_raw_user_message)]
                        + _stripped
                    )
                else:
                    user_message = _stripped
                _raw_user_message = _stripped
                self.console.print(
                    f"[dim]tier ↑ {_sigil_tier} (this message)[/dim]"
                )
            from xlii.chat_backend import home_is_xai

            resolved_chat_tier = resolve_tier(
                _sigil_tier or getattr(self.session, "chat_tier", None),
                user_message=_raw_user_message,
                cfg=self.cfg,
            )
            self._tier_turn_backend = self._tier_backend_for(resolved_chat_tier)
            from xlii.chat_tiers import auto_skipped_heavy

            if not _sigil_tier and auto_skipped_heavy(
                    getattr(self.session, "chat_tier", None), _raw_user_message, cfg=self.cfg):
                self.console.print(
                    "[dim]auto: this reads like heavy — it runs as expert; "
                    ">>heavy runs the 4× jam[/dim]"
                )
            if not home_is_xai(self.cfg):
                if resolved_chat_tier is not None and (
                    resolved_chat_tier.strategy == STRATEGY_DEEP_SEARCH
                ):
                    self.console.print(
                        "[dim]this home has no Live Search extra.[/dim]"
                    )
                deep_search_turn = False
            else:
                deep_search_turn = (
                    resolved_chat_tier is not None
                    and resolved_chat_tier.strategy == STRATEGY_DEEP_SEARCH
                )
            from xlii.chat_tiers import STRATEGY_JAM

            if resolved_chat_tier is not None and resolved_chat_tier.strategy == STRATEGY_JAM:
                # jam-brains J2: several members' passes + the merge, as the reply
                jam_turn = resolved_chat_tier.jam
            from xlii.child_env import guest_turn

            if guest_turn():
                # Both send workers out with file tools of their own, over the
                # folder where the agent's conversations are kept: a guest's
                # turn answers by itself, on whatever tier (speak-easy #88).
                deep_search_turn, jam_turn = False, ""
        (
            schemas,
            allowed_tools,
            write_allow,
            write_deny,
        ) = self._assemble_turn_schemas(resolved_chat_tier)

        # Live-shell awareness (proposals/done/flipmode.md, Phase 2): when the user's
        # terminal has wandered outside the project, tell the model where it
        # physically is. Injected into the USER message — NOT the cached system
        # prompt — and consumed one-shot so it never accumulates in history.
        user_shell_cwd = getattr(self.session, "user_shell_cwd", None)
        if user_shell_cwd is not None:
            user_message = (
                f"[shell context: my terminal is currently in {user_shell_cwd}, "
                f"outside the project root {self.project.project_root}. Your file "
                f"and bash tools still operate on the project; if I'm asking about "
                f"the current directory rather than the project, say so — you may "
                f"suggest `xlii init` to make it its own project.]\n\n{user_message}"
            )
            self.session.user_shell_cwd = None

        # One-shot plan refresher (/plan continue): fold the saved plan into THIS
        # user turn once, then clear. It enters history as part of this turn and
        # ages out normally — a reminder, not a per-turn /doc attachment.
        plan_refresher = getattr(self.session, "pending_plan_refresher", None)
        if plan_refresher:
            user_message = (
                f"[Resuming a plan I saved earlier — here it is for reference:]\n\n"
                f"{plan_refresher}\n\n"
                f"[Pick up from this plan for what follows.]\n\n{user_message}"
            )
            self.session.pending_plan_refresher = None

        # Multimodal turn build: live image attachments make `content` a parts
        # array (text + image_url); text-only turns stay a plain string, so
        # behavior is byte-identical when nothing is attached. The base64 payload
        # is dropped from history after the turn (see the finally below).
        prepared = prepare_user_turn(user_message, attachments)
        # Vision gate: sending an image to a model that can't see it gets no
        # server-side rejection — the request just stalls (looks like a hang). So
        # resolve the orchestrator model up front and, if it's not vision-capable,
        # omit the images, tell the user, and note it so the model doesn't guess.
        orch_model, orch_role = self.orchestrator_model_and_role(
            _raw_user_message, tier_override=_sigil_tier
        )
        # A backend that speaks for this turn answers for its own brain
        # (anthropic-parity P0: an image on an Anthropic home is not stripped
        # because the xAI role model would not see it). A backend that does not
        # know (None) leaves today's model-name gate in charge.
        _vision_backend = self._turn_backend()
        _sees = getattr(_vision_backend, "sees_images", None)
        _backend_sees = _sees() if callable(_sees) else None
        send_images = prepared.has_images and (
            _backend_sees if _backend_sees is not None
            else model_supports_vision(orch_model)
        )
        if prepared.has_images and not send_images:
            from xlii.chat_backend import home_is_xai

            _on_xai = home_is_xai(self.cfg)
            if self.model_override:
                hint = (
                    "Switch the pinned session model to a vision-capable model (e.g. "
                    "`/model grok-4`, or apply `/model --profile vision`)."
                    if _on_xai
                    else "Switch the pinned session model to a vision-capable model with `/model <name>`."
                )
            else:
                # Point the fix at the slot actually in play: chat turns use
                # `chat`, howto uses `help` — `--orchestrator` would do nothing
                # on those surfaces. The vision profile sets the main roles.
                if orch_role == "chat":
                    hint = (
                        "Switch the chat model to a vision model (grok-4 family), e.g. "
                        "`xlii models set --chat grok-4`, or apply the vision profile."
                        if _on_xai
                        else "Switch to a vision-capable model or set `supports_vision: true` on the provider row."
                    )
                elif orch_role == "help":
                    hint = (
                        "Howto is on the help role — pin a vision-capable "
                        "`help_model` in config.json, or leave howto and use a "
                        "vision chat/orchestrator model."
                    )
                else:
                    hint = (
                        "Switch the orchestrator model to a vision model (grok-4 family), e.g. "
                        "`xlii models set --orchestrator grok-4`, or apply the vision profile."
                        if _on_xai
                        else "Switch to a vision-capable model or set `supports_vision: true` on the provider row."
                    )
            self.console.print(
                f"[yellow]⚠ {orch_model} can't see images — they were omitted.[/yellow] "
                f"[dim]{hint}[/dim]"
            )
            user_content: Any = (
                prepared.compact
                + "\n\n[System note: image attachment(s) were omitted — the active "
                "model cannot process images. Do not guess at their contents; tell "
                "the user to switch to a vision-capable model.]"
            )
        else:
            user_content = prepared.outgoing
        user_idx = len(self.history)
        self.history.append({"role": "user", "content": user_content})
        self._record_turn_tail(user_idx)
        if getattr(self, "history_ttl", None):
            self._mark_turn_ttl(user_idx, self.history_ttl)
        self._current_turn_question = _raw_user_message
        subs = self._turn_subscriptions()
        ctx = ToolContext(
            project=self.project,
            clients=self.clients,
            cfg=self.cfg,
            pool=self.pool,
            brain=self._turn_backend(),
            console=self.console,
            yolo=self.yolo,
            plan_mode=self.read_only_tool_palette,
            auto_approve=frozenset(self.auto_approve),
            subscribed_plugins=subs,
            user_shell_cwd=user_shell_cwd,
            loop_lock_tests=getattr(self.session, "loop_lock_tests", False),
            outbox_dir=getattr(self.session, "outbox_dir", None),
            debug_instrument=getattr(self.active_mode, "is_instrument_phase", False),
            # every per-turn write lock this ctx carries goes to the one
            # codex decision too: a Codex agent can honour none of them
            codex_agent_refusal=codex_agent_refusal(
                self.active_mode, self.project.xli_dir,
                loop_lock_tests=bool(getattr(self.session, "loop_lock_tests", False)),
                write_allow=tuple(write_allow) if write_allow is not None else None,
                seat_guard=bool(getattr(self.session, "seat_star", False)),
                read_hire=_seat_read_hire(self.session)),
            write_allow=tuple(write_allow) if write_allow is not None else None,
            write_deny=tuple(write_deny),
            open_plugin_form=getattr(self.session, "open_plugin_form", None),
            sitting=getattr(self, "sitting", None),
            emit_door=getattr(self.session, "emit_door", None),
            door_surface=getattr(self.session, "door_surface", "") or "",
            # Mojo's operator hand and the box's one-request pre-approval
            operator_hand=bool(getattr(self, "_hand_armed", False)),
            pre_approved=frozenset(getattr(self.session, "pre_approved", ()) or ()),
            hand_project=(getattr(self, "lab_project", None)
                          or getattr(self.session, "lab_project", None)),
            seat_guard=bool(getattr(self.session, "seat_star", False)),
            seat_borrowed=bool(getattr(self.session, "seat_borrowed", False)),
            seat_name=str(getattr(self.session, "seat_name", "") or ""),
            # a house ticket's "no owner at the prompt" (seat_run stamps it)
            owner_absent=str(getattr(self.session, "owner_absent", "") or ""),
            # its spend grant, stamped from the grant store (spend-grants)
            spend_grant=str(getattr(self.session, "spend_grant", "") or ""),
            spend_ticket=str(getattr(self.session, "spend_ticket", "") or ""),
            spend_away=str(getattr(self.session, "spend_away", "") or ""),
            # its harness grant, stamped the same way (harness-grants)
            harness_grant=str(getattr(self.session, "harness_grant", "") or ""),
            harness_away=str(getattr(self.session, "harness_away", "") or ""),
            # the radar door's two facts (watch-engine E1): whose live turn
            # this is (a house run or a /chat room), and the owner's ask
            turn_question=str(_raw_user_message or ""),
            turn_asker=str(getattr(self.session, "seat_asked_by", "") or ""),
            live_seat=_live_seat_of(self.session),
            reads_documents=_document_compartment(self.session) and _document_cards_only(subs),
            traffic=_traffic_compartment(self.session) and _traffic_cards_only(subs),
            seat_room=str(getattr(self.session, "seat_room", "") or ""),
            job_registry=getattr(self.session, "job_registry", None),
            book_seat=_book_seat_of(self.session),
            book_role=_book_role_of(self.session),
            # the router is the turn that was handed the assign_seat door
            house_view="assign_seat" in allowed_tools,
        )
        if ctx.traffic:
            # porter W2 review M2: the search the owner saw is the one live now
            try:
                from xlii.instrument_scripts.prowlarr import live_search_id

                ctx.turn_search = live_search_id()
            except Exception:  # noqa: BLE001 — no search known: a proposal must name its sN
                ctx.turn_search = ""
        stats = TurnStats()
        # The ledger names an owner's tier row (brain_tiers) the turn ran on.
        if resolved_chat_tier is not None and (
                getattr(resolved_chat_tier, "brain", "")
                or getattr(self, "_tier_turn_backend", None) is not None):
            stats.tier = resolved_chat_tier.name
        drained_btw_notes: list[str] = []
        # Orchestrator model: a persona's sticky model_override (loadout) wins
        # over the configured role model (resolved above as orch_model for the
        # vision gate). Workers always use the config role.
        stats.orch.model = orch_model
        stats.workers.model = self.cfg.get_model_for_role("worker")
        model = stats.orch.model
        cache_hdrs = _cache_headers(self.project.conversation_id)
        # Plan-surface T2 / node gig larynx: a ChatBackend drives this turn's
        # orchestrator calls — its model and endpoint replace the home plane
        # for exactly these turns. /execute replaces the controller, so
        # execution is home-plane by construction.
        mode_backend = self._turn_backend()
        if mode_backend is not None and getattr(mode_backend, "model", ""):
            model = mode_backend.model
            stats.orch.model = model
        # The brain that answers this turn, for the turn chip (brains B1).
        self.last_turn_model = model
        # A gig larynx bills at its provider's own rates first (gigwork
        # providers.<name>.pricing), cfg.pricing second; home = cfg.pricing.
        turn_pricing = effective_pricing(
            self.cfg.pricing, model, getattr(mode_backend, "pricing", None))

        try:
            if deep_search_turn:
                call_id = f"auto_deep_search_{user_idx}"
                reason = "resolved chat tier requires coordinated deep search"
                self.history.append({
                    "role": "assistant",
                    "tool_calls": [{
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": "request_deep_search",
                            "arguments": json.dumps({"reason": reason}),
                        },
                    }],
                })
                digest = self._run_deep_search(
                    {"reason": reason}, question=_raw_user_message,
                )
                self.history.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": digest,
                })
                stats.tool_calls += 1
            if jam_turn:
                return self._run_jam_turn(jam_turn, _raw_user_message, stats, ctx)
        except Exception:
            self._current_turn_question = ""
            # Failed before the model ever answered — roll the turn out of
            # history (see the main-loop except below for the full contract).
            if plan_refresher:
                self.session.pending_plan_refresher = plan_refresher
            del self.history[user_idx:]
            raise

        temperature, _chatish = self._resolve_turn_temperature()

        # Chat/persona turns get a tighter tool-loop cap than coding turns: a
        # conversational reply (the phone mouth, /mojo) should answer fast, not
        # spiral through the full coding budget of tool round-trips.
        _iter_knob, _iter_cap = tool_iteration_cap(self.cfg, chatish=_chatish)
        # A seat message on a tier (brains B3) raises the budget, never lowers it.
        _iter_cap = max(_iter_cap, int(getattr(self.session, "tool_iteration_floor", 0) or 0))
        _narrow_capped = False
        if getattr(self.session, "seat_palette", ""):
            # a narrow run (the radio's request line, DJ breaks): a few tool rounds at most
            from xlii.seat_run import NARROW_STEPS

            if NARROW_STEPS <= _iter_cap:
                _iter_cap = NARROW_STEPS
                _narrow_capped = True
        # A seat's claim of an action is backed by a tool call this turn
        # (xlii/action_claims.py; dj's "Stopped." x3, 2026-10-14): a seat turn
        # whose ask requested an action, that ends with no tool call and
        # claims one, is asked once more.
        from xlii.action_claims import turn_guard

        claim_vocab = turn_guard(schemas, subs, self.session, cfg=self.cfg,
                                 active_mode=self.active_mode)
        if claim_vocab is not None and not claim_vocab.asked(
                _raw_user_message, self._previous_ask(user_idx)):
            claim_vocab = None
        reask = None
        first_claim: Optional[tuple[int, bool]] = None   # (history index, streamed)
        cache_notices: set[str] = set()                  # shown this turn (antigravity A1)
        try:
            _step = 0
            while _step < _iter_cap:
                _step += 1
                if _cancel_requested():
                    # Stop requested while the last batch ran — history ends
                    # with tool results, a valid resume point for the next turn.
                    self._cancel_requested = False
                    return ("(turn cancelled — stopped at a tool boundary)",
                            ctx.dirty_paths, stats)
                # Paranoid kernel brake (speak-easy #32, posture 2026-12-15;
                # owner 2026-12-16 "yes to both on the brake"): stands before
                # EVERY model call, including the first, so nothing routing
                # misses (e.g. a hired planner) sends even one round.
                from xlii import brain_posture as _bp

                _brake_to = _bp.brake(self, backend=mode_backend)
                if _brake_to:
                    if _step == 1 and len(self.history) == user_idx + 1:
                        # Stopped before any call or tool ran — roll back the
                        # unanswered user message so history stays API-valid.
                        if plan_refresher:
                            self.session.pending_plan_refresher = plan_refresher
                        del self.history[user_idx:]
                    elif reask is not None and self.history and self.history[-1] is reask:
                        self.history.pop()
                    return (
                        f"(turn stopped — the house was flipped to paranoid; the next turn goes to {_brake_to})",
                        ctx.dirty_paths,
                        stats,
                    )
                # /btw steering (bg-default P2): fold queued user notes into
                # history at this same safe yield point, so the next model
                # step sees them mid-task.
                drained_btw_notes.extend(drain_btw_inbox_notes(self.session, self.history))
                stats.orch.iterations += 1
                try:
                    msg, usage, streamed = self._stream_orchestrator_iteration(
                        model=model,
                        schemas=schemas,
                        temperature=temperature,
                        cache_hdrs=cache_hdrs,
                        backend=mode_backend,
                    )
                except Exception:
                    if reask is None or self.history[-1] is not reask:
                        raise
                    # The re-ask's call failed (a 429, a dropped stream): the
                    # turn the owner saw stands, its claim unbacked — never
                    # thrown away for a check that could not run.
                    return self._settle_reask(reask, "unbacked", user_idx, first_claim,
                                              None, stats, ctx)
                stats.finish_reason = getattr(msg, "finish_reason", None)
                if mode_backend is not None:
                    stats.effort = getattr(mode_backend, "last_effort", None)
                    # antigravity A1: what an opt-in explicit context cache
                    # did that the owner should see (made, refused, failed),
                    # once per turn; only gemini_native names one.
                    notice = getattr(mode_backend, "cache_notice", "")
                    if isinstance(notice, str) and notice and notice not in cache_notices:
                        cache_notices.add(notice)
                        self._turn_note(notice)
                if not msg.tool_calls and stats.finish_reason in CUT_OFF_FINISH:
                    # P2b-2, no silent fail on any provider: a reply cut by
                    # its token cap says so — to the owner (console / tape),
                    # never in the history or the returned text, so the
                    # model never reads the note back as its own words. The
                    # Anthropic adapter names the cap (``cut_off``).
                    note = getattr(msg, "cut_off", None) or CUT_OFF_LINE
                    stats.cut_off = note
                    self.console.print(f"[dim]{note}[/dim]")
                if usage is not None:
                    stats.orch.absorb_usage(usage, model, turn_pricing)
                    # Keep the LAST call's prompt size as live context occupancy
                    # (absorb_usage *sums* into orch; this overwrites to the latest,
                    # so after the loop it holds the most recent call's figures).
                    stats.context_tokens = usage.prompt_tokens
                    _cached = getattr(
                        getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0
                    ) or 0
                    stats.cached_tokens = int(_cached)

                entry: dict[str, Any] = {"role": "assistant"}
                if msg.content:
                    entry["content"] = msg.content
                if msg.tool_calls:
                    _rc = getattr(msg, "reasoning_content", None)
                    if _rc and getattr(mode_backend, "replays_reasoning_content", False):
                        entry["reasoning_content"] = _rc
                    entry["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in msg.tool_calls
                    ]
                self.history.append(entry)

                if not msg.tool_calls:
                    claimed = (claim_vocab is not None and stats.tool_calls == 0
                               and claim_vocab.claim(msg.content))
                    # A seed mark is the harness's record, never the brain's
                    # words: off the reply on every turn, before tape and file.
                    msg.content = self._strip_brain_marks(entry, msg.content, stats)
                    if claimed and reask is None and not _cancel_requested():
                        # The same brain, once, in the same turn: a harness
                        # note, never the owner's words on the tape. One more
                        # call, so one more step on the budget.
                        from xlii.action_claims import reprompt_message

                        reask = reprompt_message()
                        first_claim = (len(self.history) - 1, bool(streamed))
                        stats.reasked = True
                        self._stream_break()
                        self.history.append(reask)
                        _iter_cap += 1
                        continue
                    if reask is not None:
                        # judge the reply that will STAND: an empty or
                        # reasoning-only answer leaves the first claim standing
                        if stats.tool_calls:
                            outcome = "tool"
                        elif claimed or not (msg.content or "").strip():
                            outcome = "unbacked"
                        else:
                            outcome = "declined"
                        return self._settle_reask(reask, outcome, user_idx, first_claim,
                                                  (len(self.history) - 1, bool(streamed)),
                                                  stats, ctx)
                if not msg.tool_calls:
                    # Inspect the actual content (not the empty string we'll return
                    # if streamed) so the claim detector still works post-stream.
                    # Read-only mode stages/phases are prose-only by design and
                    # legitimately call zero tools — don't flag them.
                    from xlii.turn_receipt import claim_gates_mode
                    suppress_claim = (
                        (self.active_mode is not None
                         and self.active_mode.suppresses_claim_check)
                        or claim_gates_mode(self.cfg) == "off"
                    )
                    claim = None if suppress_claim else _detect_unsupported_claim(
                        msg.content or "", stats, ctx.dirty_paths, cfg=self.cfg
                    )
                    if claim is not None:
                        stats.warnings.append(claim)
                    # Content was already streamed live; return empty text so the
                    # REPL doesn't print it again. The history still holds the real
                    # content for the next turn's context.
                    return ("" if streamed else (msg.content or ""), ctx.dirty_paths, stats)

                if _cancel_requested():
                    # Stop requested during the model stream: skip the batch, but
                    # answer every declared call so history stays API-valid (an
                    # assistant tool_calls entry must have matching tool results).
                    for tc in msg.tool_calls:
                        self.history.append(tool_message(
                            tc.id, "(cancelled by user before execution)", is_error=True))
                    self._cancel_requested = False
                    return ("(turn cancelled — stopped before the next tool step)",
                            ctx.dirty_paths, stats)
                from xlii import brain_posture as _bp

                _brake_to = _bp.brake(self, backend=mode_backend)
                if _brake_to:
                    for tc in msg.tool_calls:
                        self.history.append(tool_message(
                            tc.id, "(stopped: the house was flipped to paranoid)", is_error=True))
                    return (
                        f"(turn stopped — the house was flipped to paranoid; the next turn goes to {_brake_to})",
                        ctx.dirty_paths,
                        stats,
                    )
                # Bracket this step's tool calls so a styled surface (the TUI)
                # can fold THIS batch into its own collapsible drawer — one per
                # model step, with reasoning left loose between them. Duck-typed
                # + best-effort: a plain rich Console has neither method, so the
                # inline REPL renders exactly as before.
                _begin_group = getattr(self.console, "begin_tool_group", None)
                if callable(_begin_group):
                    try:
                        _begin_group()
                    except Exception:
                        # Tool-group framing is console decoration; the tool calls still run.
                        pass
                try:
                    self._execute_tool_batch(
                        msg.tool_calls, ctx, stats, allowed_tools=allowed_tools
                    )
                finally:
                    _end_group = getattr(self.console, "end_tool_group", None)
                    if callable(_end_group):
                        try:
                            _end_group()
                        except Exception:
                            # Tool-group framing is console decoration; the turn still completes.
                            pass

                # Drain server-tool sub-call usage (web_search / x_search / code_execute)
                # into orchestrator stats. Cost is pre-computed by ToolContext.
                in_t, out_t, cost, n = ctx.drain_server_usage()
                if ctx.server_cost_unknown:
                    stats.warnings.append(
                        "server-tool model missing from pricing table — displayed cost "
                        "is a lower bound, not $0"
                    )
                    ctx.server_cost_unknown = False
                if n:
                    stats.orch.absorb_server_tool(in_t, out_t, cost)
                    stats.server_tool_calls += n

            # The cap is a stop, not an eraser: whatever the model narrated
            # between tool batches ("whole Audio share started…") is the
            # answer so far — hand it back above the sentinel instead of
            # replacing it (the DJ's first run, 2026-09-27, lost its one line).
            narration = [
                str(e.get("content") or "").strip()
                for e in self.history[user_idx:]
                if e.get("role") == "assistant" and str(e.get("content") or "").strip()
            ]
            if _narrow_capped:
                sentinel = f"(stopped: hit the run's step cap of {_iter_cap})"
            else:
                sentinel = f"(stopped: hit {_iter_knob} — bump it in config if needed)"
            return (
                "\n\n".join(narration + [sentinel]) if narration else sentinel,
                ctx.dirty_paths,
                stats,
            )
        except Exception:
            # Turn-failure rollback: a raised turn (API 5xx, tool crash) must
            # not leave its user message — or partial assistant/tool entries —
            # in history. The error box says "Try again"; if the ghost stays, a
            # LATER successful turn (even on another surface, e.g. howto)
            # answers the stale question — the 2026-07-16 outage symptom.
            # Exception only, deliberately not BaseException: an INTERRUPT
            # keeps the partial turn so /btw steering keeps its referent
            # (repair_interrupted_history restores API validity instead).
            # Restore /btw notes before deleting their history copy. The inbox
            # was cleared when they were folded in, so rollback without restore
            # would silently lose user steering. Same for /plan continue's
            # one-shot refresher: it was cleared before the rolled-back user
            # message entered history, so a retry must get the plan again.
            _restore_btw_inbox(self.session, drained_btw_notes)
            if plan_refresher:
                self.session.pending_plan_refresher = plan_refresher
            del self.history[user_idx:]
            raise
        finally:
            self._current_turn_question = ""
            # A cancel or an early return never leaves the re-ask dangling
            # into the next turn.
            from xlii.action_claims import is_harness_note

            if self.history and is_harness_note(self.history[-1]):
                self.history.pop()

            from xlii.project_rules import extend_scope_from_dirty

            project = getattr(self, "project", None)
            if project is not None:
                extend_scope_from_dirty(
                    self.session, ctx.dirty_paths, project.project_root
                )
            # Drop the base64 image payload from history once the turn is done, so
            # it isn't re-sent on every later turn; leave a text placeholder. The
            # locker re-injects live files next turn if still enabled (U0). Only
            # needed when images were actually sent (send_images).
            if send_images and user_idx < len(self.history):
                self.history[user_idx]["content"] = prepared.compact

    def _previous_ask(self, user_idx: int) -> str:
        """The ask before this turn's (a "try again" inherits it)."""
        from xlii.action_claims import is_turn_opening

        for m in reversed(self.history[:user_idx]):
            if is_turn_opening(m):
                c = m.get("content")
                return c if isinstance(c, str) else ""
        return ""

    def _stream_break(self) -> None:
        """The surface drops the streamed claim before the re-ask streams (the
        face settles its live stream; elsewhere a no-op)."""
        sink = getattr(self, "stream_break_sink", None)
        if callable(sink):
            try:
                sink()
            except Exception:  # noqa: BLE001 — the stream break is cosmetic
                pass

    def _strip_brain_marks(self, entry: dict, content: Optional[str], stats: TurnStats) -> Optional[str]:
        """``content`` without a seed or harness mark the brain wrote; the
        history entry follows, and the turn's warnings say so."""
        from xlii.action_claims import has_marks, log as claims_log, strip_brain_marks

        if not content or not has_marks(content):
            return content
        cleaned = strip_brain_marks(content)
        claims_log.warning("the brain wrote a harness mark; removed from its reply")
        stats.warnings.append("the reply carried a harness mark the brain wrote — removed")
        if cleaned:
            entry["content"] = cleaned
        else:
            entry.pop("content", None)
        return cleaned or None

    def _run_jam_turn(self, name: str, question: str, stats: TurnStats,
                      ctx: Any) -> tuple[str, set[str], TurnStats]:
        """A tier that names a jam of several members (jam-brains J2): the
        members' read-only passes in parallel, then the merge — and the merged
        answer is this turn's reply, in the thread. A member or merge that
        cannot be reached raises GigError naming it (the caller rolls the
        turn out of the history)."""
        from xlii.cost import format_tokens
        from xlii.jam import estimate_line, resolve_jam, run_jam
        from xlii.plugin import live_subscriptions
        from xlii.seat_caps import turn_seat

        # J3: what it will cost, before the first paid pass
        self.console.print(f"[dim]{estimate_line(self.cfg, resolve_jam(self.cfg, name))}[/dim]")
        self.console.print(f"[dim]jam[{name}] · running…[/dim]")
        result = run_jam(
            name, question, cfg=self.cfg, project=self.project, clients=self.clients,
            pool=self.pool, subscribed_plugins=live_subscriptions(self.project, self.session),
            on_progress=lambda msg: self.console.print(f"[dim]  {msg}[/dim]"),
            seat=turn_seat(self.session),
        )
        for r in result.results:
            stats.workers.absorb(CallStats(
                model=r.model, iterations=r.iterations,
                prompt_tokens=r.prompt_tokens, completion_tokens=r.completion_tokens,
            ))
        stats.workers_dispatched += len(result.results)
        stats.tier = name
        if result.synth_model:
            stats.orch.model = result.synth_model
            self.last_turn_model = result.synth_model
        members = " + ".join(
            f"{r.member.label}={r.brain}·{r.model}" if r.ok and r.model else f"{r.member.label} (failed)"
            for r in result.results
        )
        merge = f"synth via {result.synth_label}" if result.synth_model else result.spec.merge
        if result.fanout_by:
            merge += f" · fan-out {result.fanout_by} ({result.fanout_searches} searches)"
        self.console.print(
            f"[dim]--- jam[{name}] · {members} · {merge} · "
            f"{format_tokens(stats.workers.total_tokens)} ---[/dim]"
        )
        self.history.append({"role": "assistant", "content": result.merged})
        return (result.merged, ctx.dirty_paths, stats)

    def _settle_reask(self, reask: Any, outcome: str, user_idx: int,
                      first: Optional[tuple[int, bool]], last: Optional[tuple[int, bool]],
                      stats: TurnStats, ctx: Any) -> tuple[str, set[str], TurnStats]:
        """End a turn the re-ask ran in: the record on the opening message,
        the re-ask out of the history, one standing reply (with a compact
        ``[harness: …]`` tail when its claim is unbacked), the note to the
        surface. Returns the turn's ``(text, dirty, stats)``."""
        from xlii.action_claims import HISTORY_TAIL, UNBACKED_LINE, outcome_lines
        from xlii.chat_backend import TurnMessage

        reask.outcome = outcome
        opening = self.history[user_idx]
        if not isinstance(opening, TurnMessage):
            opening = TurnMessage(opening)
            self.history[user_idx] = opening
        opening.harness_record = outcome_lines(outcome)
        # the standing reply: the last answer, unless it said nothing
        last_entry = self.history[last[0]] if last else None
        stand_first = (outcome == "unbacked"
                       and not str((last_entry or {}).get("content") or "").strip())
        drop = {id(reask)}
        if first is not None and not stand_first:
            drop.add(id(self.history[first[0]]))
        if last_entry is not None and stand_first:
            drop.add(id(last_entry))
        standing = (self.history[first[0]] if (stand_first and first is not None)
                    else last_entry)
        streamed = (first[1] if stand_first and first is not None
                    else (last[1] if last else False))
        self.history[:] = [m for m in self.history if id(m) not in drop]
        text = str((standing or {}).get("content") or "")
        if outcome == "unbacked":
            stats.unbacked = UNBACKED_LINE
            if standing is not None and text:
                standing["content"] = f"{text}\n\n{HISTORY_TAIL}"
            self._turn_note(UNBACKED_LINE)
        return ("" if streamed else text, ctx.dirty_paths, stats)

    def _is_house_turn(self) -> bool:
        """Mojo's talk turn: the turn the house addendum rides."""
        s = self.session
        return bool(getattr(s, "conversational", False) and not getattr(s, "howto_mode", False)
                    and not getattr(s, "seat_star", False))

    def _start_routing_check(self, user_message: str) -> Any:
        """The routing check beside this turn (proposals/house-map.md M2), when
        ``cfg.routing_evaluator`` names a judge and the house has seats. Never
        raises; ``None`` is no check."""
        try:
            if not self._is_house_turn():
                return None
            from xlii.roster import load_roster

            if not load_roster().seats:
                return None
            from xlii.routing_check import start

            return start(user_message, self.cfg, getattr(getattr(self, "project", None), "xli_dir", None))
        except Exception:  # noqa: BLE001 — no check is today's turn
            return None

    def _land_routing_hint(self, routing: Any, user_message: str) -> None:
        """The check's hint, when it disagrees with what Mojo did: to the
        surface's ``routing_hint_sink`` (the face's proposal row) or a dry note.
        It never hands anything off."""
        try:
            from xlii.routing_check import handed_this_turn, hint

            got = hint(routing.result(), handed_this_turn(self.history), user_message)
            if got is None:
                return
            by, line = got
            sink = getattr(self, "routing_hint_sink", None)
            if callable(sink):
                sink(by, line)
            else:
                self._turn_note(f"{by} — {line}")
        except Exception:  # noqa: BLE001 — a hint that cannot land is not shown
            pass

    def _land_redacted_mark(self) -> None:
        """Paranoid P2: a turn whose brain got a redacted copy ends with one
        dim mark whose button (``/redacted``) shows the exact payload that
        left. The reply stays first; an unredacted turn has no mark."""
        calls = int(getattr(self, "_redacted_calls", 0) or 0)
        rec = getattr(self, "_redacted_last", None)
        if not calls or not isinstance(rec, dict):
            return
        by = (f"redacted · {rec.get('placeholders', 0)} placeholders"
              + (f" · {calls} calls" if calls > 1 else "") + f" · {rec.get('brain') or 'this brain'}")
        try:
            sink = getattr(self, "redacted_sink", None)
            if callable(sink):
                sink(by, "/redacted")
            else:
                self._turn_note(f"{by} — /redacted shows what left")
        except Exception:  # noqa: BLE001 — a mark that cannot land is not shown
            pass

    def _turn_note(self, note: str) -> None:
        """A dry line for the owner about this turn (action_claims): to the
        surface's own sink when it places notes itself (the face lands it
        after the reply), else the console. Never in the history."""
        sink = getattr(self, "turn_note_sink", None)
        if callable(sink):
            try:
                sink(note)
                return
            except Exception:  # noqa: BLE001 — a sink that fails falls back to the console
                pass
        try:
            self.console.print(f"[dim]{note}[/dim]")
        except Exception:  # noqa: BLE001 — the note rides stats and the turn record too
            pass

    # ------------------------------------------------------------------ #

    def _record_turn_tail(self, user_idx: int) -> None:
        """Note this turn's tail on the human message that opened the turn
        (anthropic-parity P2b-1). The record rides ON that message
        (chat_backend.TurnMessage, an attribute, never a key), so it lives
        and dies with its history thread: a ``/chat`` round trip parks the
        thread with its records, a rollback or compaction drops them with
        their messages. What is sent is only the sections that changed since
        the thread's newest record (turn_prompt.tail_update); nothing at all
        when none did."""
        if getattr(self, "_system_tail", None) is None:
            return
        from xlii.chat_backend import TurnMessage
        from xlii.turn_prompt import tail_update, thread_tail_state

        before, seq, proven, seen = thread_tail_state(self.history[:user_idx])
        now = list(getattr(self, "_tail_sections", None) or [])
        anchor = TurnMessage(self.history[user_idx])
        # Unproven (an update was lost to compaction or a trimmed front): a
        # complete update that says what no longer stands, never a delta.
        sent = (tail_update(before, now) if proven
                else tail_update([], now, complete=True, gone=seen))
        anchor.tail_record = {"sections": now, "sent": sent, "seq": seq,
                              "full": (not proven) or not before}
        self.history[user_idx] = anchor

    def _mark_turn_ttl(self, user_idx: int, ttl: str) -> None:
        """This turn's human message asks for its history mark at ``ttl``
        (chat_backend.TurnMessage.history_ttl): set by a face talk thread
        whose provider row caches at 1h (talk_thread.py)."""
        from xlii.chat_backend import TurnMessage

        msg = self.history[user_idx]
        if not isinstance(msg, TurnMessage):
            msg = TurnMessage(msg)
            self.history[user_idx] = msg
        msg.history_ttl = ttl

    def _turn_tails_by_index(self) -> Optional[dict[str, Any]]:
        """This request's ``system_tails``: ``{"tail": the full tail string,
        "sent": {history index of an anchor: the update sent there}}``, or
        None when this turn names no tail, or the thread is one whose earlier
        tails cannot be rebuilt (a resumed episode saved without them) —
        that thread keeps P1's layout rather than an edited one."""
        tail = getattr(self, "_system_tail", None)
        if tail is None:
            return None
        sent: dict[int, str] = {}
        for i, m in enumerate(self.history):
            if getattr(m, "tail_untracked", False):
                return None
            rec = getattr(m, "tail_record", None)
            if rec and rec.get("sent"):
                sent[i] = rec["sent"]
        tails: dict[str, Any] = {"tail": tail, "sent": sent}
        if getattr(self, "turn_ambient", None) is not None:
            # A face talk thread's turn (talk_thread.py): a backend with no
            # mid-conversation system message (gemini_native, antigravity A1)
            # moves the tail into the thread only here, where the ambient
            # changes every turn; every other turn keeps today's layout.
            tails["thread"] = True
        return tails

    def _stream_orchestrator_iteration(
        self,
        *,
        model: str,
        schemas: list,
        temperature: float,
        cache_hdrs: Optional[dict],
        backend: Optional[Any] = None,
    ) -> tuple[Any, Any, bool]:
        """One orchestrator chat-completions call, streamed.

        Streams content deltas live to the terminal. Tool-call deltas are
        accumulated silently — the user sees discrete tool events (with
        previews) in the next phase. Returns (msg, usage, streamed_text)
        in the same shape the non-streaming code expects:
        msg.content / msg.tool_calls[i].function.name / .arguments / .id

        `streamed_text` is True iff any content was printed live; the caller
        uses this to suppress double-printing in the REPL.
        """
        kwargs: dict[str, Any] = dict(
            model=model,
            messages=self.history,
            tools=schemas,
            tool_choice="auto",
            temperature=temperature,
            stream=True,
            stream_options={"include_usage": True},
        )
        if cache_hdrs:
            kwargs["extra_headers"] = cache_hdrs

        # Plan-surface T2: a hired planner's backend replaces the home client
        # for this call. backend.create carries the worker-path guarantees —
        # xAI cache headers stripped, provider temperature pins, cache marks.
        from xlii.power import assert_live

        assert_live(what="orchestrator completion")
        # paranoid mode P1 (proposals/paranoid-mode.md): a brain marked redact
        # gets a redacted COPY; the history stays the owner's own words
        restorer = None
        redactor = None
        if backend is not None and getattr(backend, "redact", False):
            from xlii import redact as _redact

            redactor = _redact.build(getattr(self, "cfg", None))
        if backend is not None:
            # anthropic-parity P1: a backend that caches the frozen rail gets
            # the boundary as its own kwarg; history[0] stays the one string
            # and no compat client ever sees the key.
            rail = getattr(self, "_system_rail", "")
            if rail and getattr(backend, "takes_system_rail", False):
                kwargs["system_rail"] = rail
                # P2b-1: each turn's tail and where it was first said; a
                # model with the mid-conversation channel sends them as
                # system messages, any other folds the tail as before.
                tails = self._turn_tails_by_index()
                if tails is not None:
                    kwargs["system_tails"] = tails
            if getattr(backend, "takes_thinking_replay", False):
                # P2b-2: the thread's replay store, whichever backend speaks
                if self.thinking_replay is None:
                    from xlii.chat_backend import ThinkingReplay

                    self.thinking_replay = ThinkingReplay()
                kwargs["thinking_replay"] = self.thinking_replay
            if redactor is not None:
                from xlii import redact as _redact

                sent, more, body = _redact.redact_payload(
                    redactor, kwargs["messages"], system_rail=kwargs.get("system_rail"),
                    system_tails=kwargs.get("system_tails"))
                kwargs["messages"] = sent
                kwargs.update(more)
                self._redacted_last = {"body": body, "placeholders": redactor.count(body),
                                       "brain": str(getattr(backend, "label", "") or "")}
                self._redacted_calls = int(getattr(self, "_redacted_calls", 0) or 0) + 1
                restorer = _redact.StreamRestorer(redactor)
            stream = backend.create(**kwargs)
        else:
            stream = self.clients.chat.chat.completions.create(**kwargs)

        content_parts: list[str] = []
        # Reasoning models (grok-4.20-reasoning, etc.) emit private "thinking"
        # tokens in delta.reasoning_content separately from the user-facing
        # answer in delta.content. Capture them so we can surface them when
        # the model produces reasoning without a final content segment.
        reasoning_parts: list[str] = []
        tool_buf: dict[int, dict[str, str]] = {}
        usage: Any = None
        finish_reason: Optional[str] = None
        cut_off: Optional[str] = None
        live: Optional[Live] = None
        streamed_any = False

        try:
            for chunk in stream:
                # Final usage chunk arrives once stream_options.include_usage is set.
                if getattr(chunk, "usage", None) is not None:
                    usage = chunk.usage
                if not chunk.choices:
                    continue
                # Why the reply stopped (P2b-2): the last chunk that says.
                _fr = getattr(chunk.choices[0], "finish_reason", None)
                if _fr:
                    finish_reason = str(_fr)
                    _note = getattr(chunk.choices[0], "cut_off", None)
                    cut_off = _note if isinstance(_note, str) else None
                delta = chunk.choices[0].delta

                # Reasoning content from reasoning models. Don't render live —
                # treat it as private thinking. Surface it after the stream
                # ends *only if* no actual content arrived (diagnostic mode).
                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning:
                    reasoning_parts.append(reasoning)

                _piece = getattr(delta, "content", None)
                if _piece and restorer is not None:
                    _piece = restorer.feed(_piece)       # placeholders back to the real strings
                if _piece:
                    content_parts.append(_piece)
                    # Kernel Conversation live row (Phase 6): duck-typed hook
                    # installed by drive_turn on the console — never import the
                    # TUI from here; main-log streaming below is unchanged.
                    _chunk_cb = getattr(self.console, "on_content_chunk", None)
                    if _chunk_cb is not None:
                        try:
                            _chunk_cb(_piece)
                        except Exception:
                            # A failing stream consumer must not abort the turn -- content is still accumulated
                            # below.
                            pass
                    # supports_live is absent on real rich Consoles (→ True); only
                    # the Textual transcript console sets it False, since Live's
                    # cursor control can't drive a widget. There, we skip the live
                    # preview and the final answer is rendered once by the caller.
                    #
                    # A HEADLESS console (a house/seat/daemon job runs through a
                    # bare stub with only ``print``) has neither flag — it would
                    # default supports_live=True and then crash inside rich.Live
                    # on ``console.set_live`` / ``clear_live`` (the 2026-09-20
                    # newton house-job bug). Require the console to actually be
                    # Live-capable: rich's live API (``set_live``) must exist.
                    _live_ok = (
                        getattr(self.console, "supports_live", True)
                        and hasattr(self.console, "set_live")
                    )
                    if live is None and _live_ok:
                        # Blank line before the answer; open the Live widget
                        # lazily so iterations with only tool_calls emit
                        # nothing visible from this helper.
                        self.console.print()
                        live = Live(
                            Text(""),
                            console=self.console,
                            refresh_per_second=10,
                            # crop = Live never paints beyond the viewport, so it
                            # only ever addresses lines it can actually redraw;
                            # transient = wipe the preview when the stream ends so
                            # the single final Markdown render below is all that
                            # stays in scrollback. Together these kill the
                            # duplicate-text bug that "visible" + full re-render hit
                            # on any answer taller than the terminal.
                            vertical_overflow="crop",
                            transient=True,
                        )
                        live.start()
                        streamed_any = True
                    if live is not None:
                        def _live_frame(body_text: str) -> Panel:
                            _mode, _mcolor, _role = getattr(
                                self, "turn_record", ("", "", "")
                            )
                            _chip = _mode
                            if _role:
                                _chip = f"{_chip} · {_role}" if _chip else _role
                            # The Panel below adds 2 border rows and re-wraps
                            # the body at width-4 (borders + padding) — charge
                            # the tail for both so the framed region fits the
                            # viewport and Live's crop can't hide the newest
                            # tokens.
                            _body = _streaming_tail(
                                body_text, self.console,
                                frame_rows=2, frame_cols=4,
                            )
                            if _mode:
                                _color = _mcolor or "cyan"
                                return Panel(
                                    _body,
                                    title=Text(f"┤ {_chip} ├", style=f"bold {_color}"),
                                    title_align="right",
                                    border_style=_color,
                                    box=box.ROUNDED,
                                )
                            _title = Text()
                            _title.append("xlii", style="cyan bold")
                            if model:
                                _title.append(f" · {model}", style="grey50")
                            return Panel(
                                _body,
                                title=_title,
                                title_align="left",
                                border_style="cyan",
                                box=box.ROUNDED,
                            )

                        live.update(_live_frame("".join(content_parts)))

                if getattr(delta, "tool_calls", None):
                    for tcd in delta.tool_calls:
                        idx = tcd.index
                        buf = tool_buf.setdefault(
                            idx, {"id": "", "name": "", "arguments": ""}
                        )
                        if getattr(tcd, "id", None):
                            buf["id"] = tcd.id
                        fn = getattr(tcd, "function", None)
                        if fn is not None:
                            if getattr(fn, "name", None):
                                buf["name"] += fn.name
                            if getattr(fn, "arguments", None):
                                buf["arguments"] += fn.arguments
        finally:
            if restorer is not None:
                _tail = restorer.flush()
                if _tail:
                    content_parts.append(_tail)
            if live is not None:
                # The transient preview is wiped on stop; emit the complete
                # answer once, fully rendered. A single print scrolls naturally
                # and — unlike the old growing-buffer Live re-render — cannot
                # duplicate, no matter how long the answer is. Runs in `finally`
                # so an interrupted stream still flushes what arrived.
                live.stop()
                if content_parts:
                    md = "".join(content_parts)
                    if styled_enabled():
                        # Frame the answer in the unified grammar (assistant rule
                        # + Markdown). streamed=False so the renderer prints it —
                        # the transient live preview above was already wiped.
                        _mode, _mcolor, _role = getattr(self, "turn_record", ("", "", ""))
                        self._renderer().emit(
                            AssistantAnswer(markdown=md, model=model, streamed=False,
                                            mode=_mode, mode_color=_mcolor, role=_role)
                        )
                    else:
                        self.console.print(Markdown(md))
            elif content_parts and tool_buf:
                # No live preview (the Textual transcript, supports_live=False) and
                # this step ALSO narrated why it's calling these tools. Surface that
                # interim reasoning as a loose block so it shows BETWEEN the folded
                # tool groups — parity with the inline REPL, which streams it live.
                # Only when tool_buf is set: the final answer (no tool calls) is
                # rendered once by the turn's render slice, so printing it here too
                # would double it. Best-effort — a render hiccup must not fail the turn.
                interim = "".join(content_parts).strip()
                if interim:
                    try:
                        self.console.print(Markdown(interim))
                    except Exception:
                        # The interim render is cosmetic; the accumulated text is returned regardless.
                        pass

        # If a reasoning model produced thinking tokens but no actual content
        # and no tool_calls, the user would see nothing — surface the
        # reasoning so the failure mode is diagnostic rather than silent.
        if reasoning_parts and not content_parts and not tool_buf:
            # NOTE: no local `from rich.panel import Panel` here — a function-local
            # import would shadow the module-level Panel for the WHOLE method and
            # leave `_live_frame`'s closure reading an unbound cell (NameError on
            # the first streamed chunk). Use the module import (line 22).
            from rich.markdown import Markdown as _Markdown
            reasoning_text = "".join(reasoning_parts).strip()
            self.console.print()
            self.console.print(
                Panel(
                    _Markdown(reasoning_text) if reasoning_text else "[dim](empty reasoning)[/dim]",
                    title="[yellow]reasoning only — no final answer was produced[/yellow]",
                    border_style="yellow",
                    padding=(0, 1),
                )
            )
            self.console.print(
                "[dim]The reasoning model thought through the question but "
                "didn't emit a final answer. Try rephrasing, or ask a "
                "follow-up to push it past the reasoning phase.[/dim]"
            )
            streamed_any = True  # suppress empty-text re-print in REPL

        content = "".join(content_parts) or None
        tool_calls: Optional[list[Any]] = None
        if tool_buf:
            tool_calls = []
            for idx in sorted(tool_buf.keys()):
                buf = tool_buf[idx]
                tool_calls.append(
                    SimpleNamespace(
                        id=buf["id"],
                        type="function",
                        function=SimpleNamespace(
                            name=buf["name"],
                            # paranoid P1: `<home>/proj/notes.md` runs against the real path
                            arguments=redactor.restore(buf["arguments"]) if redactor is not None
                            else buf["arguments"],
                        ),
                    )
                )
        reasoning_content = "".join(reasoning_parts) or None
        msg = SimpleNamespace(content=content, tool_calls=tool_calls,
                              reasoning_content=reasoning_content,
                              finish_reason=finish_reason, cut_off=cut_off)
        return msg, usage, streamed_any

    # ------------------------------------------------------------------ #

    def _renderer(self):
        """A Renderer bound to THIS agent's console (the Agent makes its own
        Console, so the module singleton would write to a different stream).
        Cached, rebuilt if the console is swapped."""
        from xlii.ui import Renderer
        r = getattr(self, "_renderer_cache", None)
        if r is None or r.console is not self.console:
            # The TUI transcript console flags itself compact so tool/shell
            # bodies render as a tight ~8-line preview instead of the roomy
            # inline-REPL default; the full output still reaches the model.
            compact = getattr(self.console, "compact_tool_output", False)
            r = Renderer(self.console, compact=compact)
            self._renderer_cache = r
        return r
