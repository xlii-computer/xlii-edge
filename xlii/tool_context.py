"""Tool context, result types, and bash intent constants."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

import xlii.shellgate as _sg
from xlii.client import Clients
from xlii.config import GlobalConfig, ProjectConfig

if TYPE_CHECKING:
    from xlii.turn_events import ShellRan

# How much of a long output to keep before truncating, per tool call.
MAX_OUTPUT_BYTES = 30_000


@dataclass
class ToolContext:
    project: ProjectConfig
    clients: Clients
    cfg: GlobalConfig
    pool: Any = None        # ClientPool when running in main agent; None for workers
    # The chat brain this turn runs on (a ChatBackend; None = the xAI home). Server
    # tools route by it: on an Anthropic brain web_search / code_execute run on
    # Anthropic's server tools (anthropic-parity P3).
    brain: Any = None
    # jam-brains J3b: a heavy member's share of its run's one deep-research
    # fan-out (jam.FanOut) and the member's name for the receipt; None
    # everywhere else, so deep_research refuses outside a jam member.
    fanout: Any = None
    fanout_who: str = ""
    console: Any = None     # rich.Console for ad-hoc UI; None in workers
    dirty_paths: set[str] = field(default_factory=set)
    yolo: bool = False      # skip per-intent confirmation gate when True
    plan_mode: bool = False # read-only tool palette (/plan); blocks mutating sub-delegates
    auto_approve: frozenset[str] = field(default_factory=lambda: DEFAULT_AUTO_APPROVE)
    is_worker: bool = False # workers cannot run intent > read-only
    worker_writes: bool = False  # writer-workers: write palette + relaxed bash gate
    # NOTE: there is deliberately NO extra_collection_ids field. search_project
    # reaches the project's OWN Collection only — personas are sealed islands
    # (menu-families §5, d96c9d35). Its absence is the structural guard: any
    # attempt to thread extra collections back in is a TypeError here.
    # Subscribed plugin IDs for this session. plugin_search and plugin_get
    # only see plugins in this list (mandatory subscription model — keeps
    # the active set bounded as the catalog grows).
    subscribed_plugins: list[str] = field(default_factory=list)
    # The user's live shell cwd when it has diverged from the project root
    # (shell-primary "flip" mode; proposals/done/flipmode.md). Advisory only — tools
    # stay bound to the project root; this lets a tool surface the divergence.
    user_shell_cwd: Optional[Path] = None
    # Server-tool sub-call usage (Responses API). Server tools fire one-shot
    # responses.create() calls outside the main chat loop; the agent drains
    # these accumulators after each tool batch into its CallStats.
    server_prompt_tokens: int = 0
    server_completion_tokens: int = 0
    server_cost: float = 0.0
    server_calls: int = 0
    # Autonomous loop (L2+): block writes to test paths when set.
    loop_lock_tests: bool = False
    # Media-out delivery channel (`xlii ask --outbox`): a caller-owned dir the
    # send_file tool queues files into; the caller (the XMPP daemon) uploads
    # them encrypted and they land in the peer's chat. None = no channel —
    # send_file is then neither advertised nor allowed to run.
    outbox_dir: Optional[Path] = None
    # Debug mode Instrument phase (cursor-workflows.md B0): when set, edit_file
    # refuses any added line missing DEBUG_MARKER, and write_file is refused
    # outright — so all instrumentation is greppable for the cleanup gate.
    debug_instrument: bool = False
    # codex_run_task's agent (workspace-write) mode refusal — DERIVED per turn
    # (mode_controller.codex_agent_refusal) from the active mode and the turn's
    # write locks: non-empty wherever writes are limited (read-only, bash-only,
    # marker-only, plans/-only, /loop test lock, a path-limited write_allow, a
    # seat guard); "" where writes are free. The handler returns it, never runs.
    codex_agent_refusal: str = ""
    # Path-scoped write profile (plan-write-domain P0) — DERIVED per turn from
    # the active mode, never stored on agent/session state, so there is no flag
    # to forget or desync. Entries are RESOLVED absolute dir paths (strings);
    # write_file/edit_file check the resolved target against them (see
    # tool_gating.write_path_refusal). allow None = unrestricted; deny wins.
    write_allow: Optional[tuple[str, ...]] = None
    write_deny: tuple[str, ...] = ()
    # True when any server-tool sub-call used a model missing from the
    # pricing table — the accumulated cost is then a LOWER BOUND, not $0.
    server_cost_unknown: bool = False
    # Per-turn counter naming spilled tool-output files (A2 dynamic context).
    spill_seq: int = 0
    # Face hook: open a closed plugin form (secrets never come back through chat).
    open_plugin_form: Optional[Callable[[dict], None]] = None
    # Mojo-keeper K6: the live REPL sitting (desk_switch / memory_set) and the
    # Face door emitter (pane_open / land). None on headless / worker turns.
    sitting: Any = None
    emit_door: Optional[Callable[[dict], None]] = None
    door_surface: str = ""
    # proposals/mojo-operator-hand.md: Mojo's own hand at the local desk (O1) —
    # every tier above read-only asks, and the secrets read wall applies — and
    # the tiers the owner pre-approved for this one request (O0, the box's
    # checkbox; only PRE_APPROVE_TIERS ever count).
    operator_hand: bool = False
    pre_approved: frozenset[str] = frozenset()
    # the desk the hand's own tools stand at: Mojo's turn keeps ``project`` on
    # her memory island; her bash and file tools run at the desk she sits in
    hand_project: Any = None
    # House-team seat runs: prefix refuse in bash/write against config dir
    # (and, when borrowed, the private chat island except ``<seat>__lend``).
    seat_guard: bool = False
    seat_borrowed: bool = False
    seat_name: str = ""
    # watch-engine E1: the owner's ask this turn (provenance for a radar add)
    # and the live seat whose turn this is ('' = no radar door).
    turn_question: str = ""
    live_seat: str = ""
    # A document card's words reach this seat (seat_caps.document_compartment):
    # a raw instrument body comes back fenced as data instead of a receipt.
    reads_documents: bool = False
    # porter guard 1 (seat_caps.traffic_compartment): this turn may play a
    # traffic card; every other caller is refused one by name at plugin_call
    traffic: bool = False
    # porter W2 (review M2): the live search id when this traffic turn began —
    # a result proposed for an add must come from the search the ask saw
    turn_search: str = ""
    # porter W4 (review M1): the seat that handed this turn's ask on (a house
    # ticket's ``asked_by``, set by ask_seat / a seat's assign_seat) — '' when
    # no seat did
    turn_asker: str = ""
    # social-watch S3: the seat whose /chat room this turn is ('' = not a room) —
    # a seat's hands in its room are still a seat's (a messaging send is refused)
    seat_room: str = ""
    # the job registry a house run was dispatched on (ask_seat posts through it)
    job_registry: Any = None
    # buglog B0: the seat that holds or reads the book this turn — Doctor (a
    # doctor seat) or Howie (a selfdesk seat), on a run or in its room; '' = none
    book_seat: str = ""
    # its part in the book (decision 1): "holder" (Doctor: list · add drafts ·
    # close self-filed drafts), "reader" (Howie: list), '' = none
    book_role: str = ""
    # The router's turn — the one that holds assign_seat (Mojo's talk with a
    # roster): plugin_search answers from the whole house, every roster seat's
    # cards by the seat that holds them and the stock and desk tasks, not from
    # this desk's subscriptions alone (2026-10-18, xlii/house_view.py). A seat's
    # own search stays its own cards.
    house_view: bool = False
    # Why no owner can answer a prompt on this turn ('' = one can): a house
    # seat ticket's "a background seat ticket" (seat_run stamps the session).
    # A gate reads it through tools.owner_absent and refuses by name — never
    # as the owner's "no" (2026-10-18).
    owner_absent: str = ""
    # A house ticket's spend grant (proposals/spend-grants.md): the grant id and
    # the ticket it binds to, stamped by seat_run._run_in_house from the grant
    # store — never from ticket text. A paid gate re-reads the grant and checks
    # it is this ticket's and this seat's (spend_grants.turn_grant).
    spend_grant: str = ""
    spend_ticket: str = ""
    # Why this ticket holds no grant here though the owner granted one: its
    # grant lives in the process that asked them (spend_grants.GRANT_AWAY)
    spend_away: str = ""
    # A house ticket's harness grant (proposals/harness-grants.md): the owner's
    # yes, in advance, to an agent harness in agent mode on THIS ticket, seat
    # and folder — the id stamped by seat_run._run_in_house from the registry
    # (bound to spend_ticket), re-read at every step (harness_grants.turn_refusal).
    harness_grant: str = ""
    harness_away: str = ""

    def record_server_usage(
        self, model: str, prompt_tokens: int, completion_tokens: int
    ) -> None:
        from xlii.cost import estimate_cost
        self.server_prompt_tokens += prompt_tokens
        self.server_completion_tokens += completion_tokens
        c = estimate_cost(self.cfg.pricing, model, prompt_tokens, completion_tokens)
        if c is not None:
            self.server_cost += c
        else:
            self.server_cost_unknown = True
        self.server_calls += 1

    def drain_server_usage(self) -> tuple[int, int, float, int]:
        """Return accumulated server-tool usage and reset the counters."""
        out = (
            self.server_prompt_tokens,
            self.server_completion_tokens,
            self.server_cost,
            self.server_calls,
        )
        self.server_prompt_tokens = 0
        self.server_completion_tokens = 0
        self.server_cost = 0.0
        self.server_calls = 0
        return out


# Bash intents — declared by the agent on every bash call so the human can
# see what the call is *meant* to do (transparency) and so we gate the
# riskier ones with a y/N prompt (cheap circuit-breaker for hallucinations).
# The category strings themselves live in shellgate (the independent
# classifier) so the declared vocabulary and the classified vocabulary can
# never drift apart; the INTENT_* names are this module's policy-side aliases.
INTENT_READ_ONLY = _sg.READ_ONLY             # ls, cat, grep, find, git status/log/diff, pytest
INTENT_MODIFIES_PROJECT = _sg.MODIFIES_PROJECT  # git add/commit, file rewrites via shell, sed -i in tree
INTENT_MODIFIES_SYSTEM = _sg.MODIFIES_SYSTEM    # apt, sudo, anything outside project, system config
INTENT_NETWORK = _sg.NETWORK                  # curl, wget, pip install, npm install, git push/pull/fetch
INTENT_IRREVERSIBLE = _sg.IRREVERSIBLE        # force-push, rm -rf outside root, terraform destroy, DROP

# IRREVERSIBLE is deliberately NOT a VALID_INTENT: the model cannot *declare*
# it — only the classifier assigns it, so a flagged command always exceeds any
# declared intent and escalates. It IS gated, and it confirms even in yolo.
VALID_INTENTS = {INTENT_READ_ONLY, INTENT_MODIFIES_PROJECT, INTENT_MODIFIES_SYSTEM, INTENT_NETWORK}
GATED_INTENTS = {INTENT_MODIFIES_SYSTEM, INTENT_NETWORK, INTENT_IRREVERSIBLE}
# Standing grants a session starts with. Empty: a grant only matters for a
# GATED intent (and modifies-system can never be granted), so the only
# meaningful member is `network` — read-only / modifies-project never prompt
# regardless and storing them here was a display-only phantom.
DEFAULT_AUTO_APPROVE: frozenset[str] = frozenset()
# What the box's one-request checkbox may waive (proposals/mojo-operator-hand.md
# rule 6): the two lower tiers, never modifies-system or irreversible — a
# pre-check is a yes given before the command is known.
PRE_APPROVE_TIERS: frozenset[str] = frozenset({INTENT_MODIFIES_PROJECT, INTENT_NETWORK})


def hand_needs_confirm(effective: str, *, needs_confirm: bool, operator_hand: bool,
                       pre_approved: frozenset[str] | set[str] | tuple = ()) -> bool:
    """The confirm rule with the operator hand and the one-request pre-approval
    laid over :func:`shell_command_needs_confirm`'s answer.

    A tier the owner pre-approved for this request (the two lower tiers only)
    runs without asking. On Mojo's operator hand every tier above read-only
    asks — ``modifies-project`` too, which no other turn gates: the hand's
    project is the owner's home. ``modifies-system`` and ``irreversible`` are
    untouched by either: they always ask."""
    if effective in PRE_APPROVE_TIERS:
        if effective in (frozenset(pre_approved or ()) & PRE_APPROVE_TIERS):
            return False
        if operator_hand:
            return True
    return needs_confirm


def normalize_declared_intent(
    declared_intent: Optional[str],
) -> tuple[Optional[str], bool]:
    """Return (normalized_intent, invalid_provided).

    normalized_intent is the declared intent when it is a known member of
    VALID_INTENTS, otherwise None.

    invalid_provided is True only when the caller supplied a non-empty value
    that is not in VALID_INTENTS. This lets authorization code distinguish
    "missing intent" from "present but invalid intent" for logging/telemetry
    while preserving fallback behavior.
    """
    if declared_intent is None or declared_intent == "":
        return None, False
    if declared_intent in VALID_INTENTS:
        return declared_intent, False
    return None, True


def default_auto_approve() -> set[str]:
    return set(DEFAULT_AUTO_APPROVE)


def shell_command_needs_confirm(
    classified: str,
    *,
    yolo: bool,
    auto_approve: set[str] | frozenset[str],
) -> bool:
    """Return True when a classified shell command needs human confirmation.

    Shared policy for ``tool_handlers._check_intent_and_gate`` (agent bash) and
    ``shell_toolkit.gate_shell_command`` (REPL /sh, ``!``, failure nudge).

    ``yolo`` is True for both the yolo and freeball tiers: ``TrustState.yolo``
    derives from the single tier slot, so freeball ⇒ yolo holds by construction
    and this gate needs no separate freeball input.

    ``modifies-system`` and ``irreversible`` always confirm — yolo and
    ``auto_approve`` cannot waive them (irreversible = cannot-be-undone, the
    one thing a permissive mode must never wave through). Yolo still skips the
    *network* prompt. ``h_approve`` already refuses to grant system, but the
    policy seam must not trust that a caller-supplied set went through the
    handler."""
    if classified == INTENT_MODIFIES_SYSTEM or classified == INTENT_IRREVERSIBLE:
        return True
    if yolo:
        return False
    if classified not in GATED_INTENTS:
        return False
    if classified in auto_approve:
        return False
    return True


@dataclass
class ShellAuth:
    """Outcome of :func:`authorize_shell` — classify + worker ceiling + confirm."""

    classified: str
    effective: str
    allow: bool
    needs_confirm: bool
    refusal: str = ""
    reason: str = ""          # why the classifier answered as it did (shellgate G5)


def authorize_shell(
    cmd: str,
    *,
    project_root: Optional[Path] = None,
    declared_intent: Optional[str] = None,
    yolo: bool = False,
    auto_approve: set[str] | frozenset[str] = frozenset(),
    is_worker: bool = False,
    worker_writes: bool = False,
) -> ShellAuth:
    """Single policy for agent bash, REPL ``/sh`` / ``!``, tasks, and loop judges.

    Classifies independently of the model-declared intent. Workers are capped
    in code. ``modifies-system`` is never auto-approved and never waived by yolo.
    """
    SEVERITY = _sg.SEVERITY

    classified, reason = _sg.classify_command_explained(cmd, project_root)
    why = f"{reason} (classified {classified})" if reason else f"classified {classified}"
    normalized_declared_intent, invalid_declared_intent = normalize_declared_intent(
        declared_intent
    )
    if normalized_declared_intent is not None:
        effective = (
            classified
            if SEVERITY[classified] > SEVERITY[normalized_declared_intent]
            else normalized_declared_intent
        )
    else:
        effective = classified
    if invalid_declared_intent:
        import logging

        logging.getLogger(__name__).warning(
            "authorize_shell received invalid declared intent %r; falling back to classified intent %r",
            declared_intent,
            classified,
        )

    if is_worker and not worker_writes:
        if (declared_intent or INTENT_READ_ONLY) != INTENT_READ_ONLY or classified != INTENT_READ_ONLY:
            return ShellAuth(
                classified=classified,
                effective=effective,
                allow=False,
                needs_confirm=False,
                refusal=(
                    f"bash refused: workers may only run read-only commands; {why}; declared "
                    f"intent={declared_intent!r}. Report this back to the orchestrator instead."
                ),
                reason=reason,
            )
    elif is_worker and worker_writes:
        if classified == INTENT_MODIFIES_SYSTEM or effective == INTENT_MODIFIES_SYSTEM:
            return ShellAuth(
                classified=classified,
                effective=effective,
                allow=False,
                needs_confirm=False,
                refusal=(
                    f"bash refused: writer-workers may not run system commands; {why}; "
                    f"declared intent={declared_intent!r}."
                ),
                reason=reason,
            )
        if not yolo and (effective == INTENT_NETWORK or classified == INTENT_NETWORK):
            return ShellAuth(
                classified=classified,
                effective=effective,
                allow=False,
                needs_confirm=False,
                refusal=(
                    f"bash refused: writer-workers may not run network commands "
                    f"without --yolo; {why}; declared intent={declared_intent!r}."
                ),
                reason=reason,
            )

    needs = shell_command_needs_confirm(
        effective, yolo=yolo, auto_approve=auto_approve,
    )
    return ShellAuth(
        classified=classified,
        effective=effective,
        allow=True,
        needs_confirm=needs,
        reason=reason,
    )


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    # The action did not do what it was asked, whatever the model is told
    # (an instrument that failed with a body): the turn record's outcome.
    failed: bool = False
    # Structured display event for the bash tool — the same capture the model
    # sees, packaged so the agent can render a ShellBlock (one bash presentation,
    # human or agent). None for every other tool. See xlii.tui.shell.
    shell: Optional["ShellRan"] = None
    # The Google Search sources a grounded lookup named ([{"title", "uri"}]),
    # read from the card's whole output before the model's copy is capped
    # (tool_handlers.plugins._ground_sources): the dispatcher hands them to
    # the face's source chips. None for every other call.
    sources: Optional[list[dict[str, str]]] = None

ToolFn = Callable[["ToolContext", dict[str, Any]], "ToolResult"]
