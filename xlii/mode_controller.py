"""Mode controller protocol — unified surface for plan / rail / debug modes.

Track A of the godzilla refactor (proposals/godzilla-refactor.md): one
``ModeController`` slot on the Agent replaces the duplicated rail→debug→plan
ladders. Phase A1 defines the protocol and makes existing controllers conform;
consumers are rewired in later phases.

**One palette, a gate per mode** (anthropic-parity P2a, owner 2026-10-10: "one
stable tool list for every mode is fine"). A mode no longer changes what the
model is SHOWN: every turn advertises the same palette, so entering or leaving a
mode keeps the cached tools (and the rail behind them) on xAI and Anthropic
alike. ``tool_schemas`` now names what the mode may CALL — its allowed set —
and :func:`mode_allowed_tools` reads it; a call outside it is refused at
dispatch with :func:`mode_tool_refusal`, and :func:`mode_tools_line` tells the
model the set in the mode directive (the tail, never the rail).
"""

from __future__ import annotations

from typing import Any, Optional, Protocol, runtime_checkable


@runtime_checkable
class ModeController(Protocol):
    """Shared surface the agent turn loop routes through for gated modes."""

    @property
    def suppresses_claim_check(self) -> bool:
        """True when read-only stages may legitimately call zero tools."""
        ...

    def tool_schemas(self, project_xli_dir: Any = None) -> list[dict]:
        """The tools the current stage/phase may CALL — its allowed set
        (anthropic-parity P2a). Not what is advertised: the palette is one
        stable list in every mode; this set gates dispatch."""
        ...

    def tool_gate(self) -> tuple[str, str]:
        """``(label, reason)`` for a refused call, e.g. ``("plan mode", "plan
        mode reads only")``. Readers use :func:`mode_tool_refusal`, which
        falls back for controllers that predate the method."""
        ...

    def write_scope(
        self, project_xli_dir: Any = None
    ) -> tuple[Optional[tuple[str, ...]], tuple[str, ...]]:
        """Path-scoped write profile for this mode (plan-write-domain P0):
        ``(allow, deny)`` of RESOLVED absolute dir paths as strings. ``allow``
        None = unrestricted; deny wins. The uniform rule: the planner allows
        ONLY ``<xli_dir>/plans/``; every other mode denies it ("not the planner
        ⇒ plans/ denied" — the rail's write stages are the flagship implementer
        path and must not edit the spec either; see non_planner_write_scope).
        Readers must use a defensive ``getattr`` (fakes and third-party
        controllers may predate this; they get unrestricted ``(None, ())``)."""
        ...

    def get_system_directive(self) -> str:
        """Enforcement block injected into the system prompt each turn."""
        ...

    def status_tag(self) -> Optional[tuple[str, str]]:
        """(label, mode-key) for status rendering, or None when inactive."""
        ...

    def advance(self) -> bool:
        """Move to the next stage/phase. Returns False at the terminal step."""
        ...

    def back(self) -> bool:
        """Move to the previous stage/phase. Returns False at the first step."""
        ...

    def on_enter(self, agent: Any) -> None:
        """Hook when this mode becomes active (mutual-exclusion site in A2)."""
        ...

    def on_exit(self, agent: Any) -> None:
        """Hook when this mode is cleared."""
        ...


def non_planner_write_scope(
    project_xli_dir: Any = None,
) -> tuple[Optional[tuple[str, ...]], tuple[str, ...]]:
    """The write profile of every mode that is NOT the planner: repo per its
    palette, ``<xli_dir>/plans/`` denied — the implementer (rail write stages,
    debug fix, ops) cannot edit the spec. Shared by Ops/Discovery/Rail/Debug
    and mirrored by the execute (no-mode) profile in ``Agent.run_turn``.
    For read-only palettes the deny is belt-and-braces."""
    if project_xli_dir is None:
        return (None, ())
    from pathlib import Path

    plans = (Path(project_xli_dir) / "plans").resolve()
    return (None, (str(plans),))


def mode_allowed_tools(mode: Any, project_xli_dir: Any = None) -> Optional[frozenset[str]]:
    """The tool names *mode* may call this turn, or None when no mode is active
    (anthropic-parity P2a). The source is the mode's own palette function —
    the live truth mode_contract's snapshots are pinned to."""
    if mode is None:
        return None
    return frozenset(
        s["function"]["name"] for s in mode.tool_schemas(project_xli_dir)
    )


def _gate_words(mode: Any) -> tuple[str, str]:
    gate = getattr(mode, "tool_gate", None)
    if callable(gate):
        return gate()
    tag = mode.status_tag() if callable(getattr(mode, "status_tag", None)) else None
    label = f"{tag[1].lower()} mode" if tag else "this mode"
    return (label, "it is not in this mode's tools")


# The outbox grant never reaches a mode turn: before P2a every mode turn passed
# None to apply_outbox_gate, which strips send_file. The stable palette now
# carries it on a mode turn (the grant follows the sitting), so the mode's
# allowed set withholds it — P2a changes what the model sees, never what a mode
# may do.
MODE_TURN_WITHHELD = frozenset({"send_file"})


def mode_tool_refusal(mode: Any, name: str) -> str:
    """The tool_result text for a call the active mode does not allow: names
    the mode and the tool, says why, never runs it."""
    label, reason = _gate_words(mode)
    if name in MODE_TURN_WITHHELD:
        reason = "the outbox grant does not reach a mode turn"
    return f"{label}: {name} is not available — {reason}"


def mode_writes_freely(mode: Any, project_xli_dir: Any = None) -> bool:
    """True when *mode* writes the workspace without limit: no controller, or
    one whose allowed set holds every unrestricted writer
    (``mode_contract.FREE_WRITE_TOOLS``: write_file, edit_file, bash) and whose
    ``write_scope`` allows everywhere. Derived from the mode's own palette and
    scope, never a list of names, so a new mode or phase classifies itself.

    The plans/ deny every non-planner mode carries is not counted as a limit:
    the controllerless code turn carries it too, and it is the free-write
    baseline this gate measures against."""
    if mode is None:
        return True
    from xlii.mode_contract import FREE_WRITE_TOOLS

    allowed = mode_allowed_tools(mode, project_xli_dir) or frozenset()
    if not FREE_WRITE_TOOLS <= allowed:
        return False
    scope = getattr(mode, "write_scope", None)
    if callable(scope):
        try:
            allow, _deny = scope(project_xli_dir)
        except Exception:
            return False  # a scope that cannot say is not free (fail closed)
        if allow is not None:
            return False
    return True


_CODEX_ASK = "use codex_run_task with mode ask or plan"


def codex_agent_refusal(
    mode: Any,
    project_xli_dir: Any = None,
    *,
    loop_lock_tests: bool = False,
    write_allow: Optional[tuple[str, ...]] = None,
    seat_guard: bool = False,
    read_hire: bool = False,
) -> str:
    """The tool_result text refusing codex_run_task's agent mode this turn, or
    ``""`` when the turn writes freely (owner 2026-10-10: "fix the codex gap
    after p2a"). A Codex agent writes the workspace with no limit, so it can
    honour no write lock: not the mode's (read-only, bash-only, instrument's
    marked lines, plan's plans/ dir — :func:`mode_writes_freely`), and not the
    turn's own:

    - ``loop_lock_tests`` — a /loop turn may not edit test files;
    - ``write_allow`` — a path-limited domain (a seat room, the drafts desk,
      an agent desk; plan's comes through the mode);
    - ``seat_guard`` — a seat run's config-dir and borrowed-island refusals;
    - ``read_hire`` — a seat (a house run or a /chat room) hired read-only.

    THE one place the decision lives: a new per-turn write lock is added
    here, and the agent loop passes it. The plans/ deny every non-planner turn
    carries is the free-write baseline, not a lock. codex's ask and plan modes
    read, and run."""
    if not mode_writes_freely(mode, project_xli_dir):
        label, reason = _gate_words(mode)
        return (f"{label}: codex agent mode is not available — {reason}, and a "
                f"Codex agent writes without limit; {_CODEX_ASK}")
    if loop_lock_tests:
        return ("/loop: codex agent mode is not available — test files are "
                f"locked this loop; {_CODEX_ASK}")
    if write_allow is not None:
        return ("this turn: codex agent mode is not available — writes are "
                f"limited to {', '.join(write_allow) or 'nothing'}; {_CODEX_ASK}")
    if read_hire:
        return ("read hire: codex agent mode is not available — this seat is "
                f"hired read-only; {_CODEX_ASK}")
    if seat_guard:
        return _SEAT_GUARD_REFUSAL
    return ""


# The last lock codex_agent_refusal checks: when the text is exactly this, the
# seat's guard is the turn's ONLY lock (harness_agent_refusal reads that).
_SEAT_GUARD_REFUSAL = ("seat run: codex agent mode is not available — a seat's writes "
                       f"are path-guarded; {_CODEX_ASK}")


_HARNESS_ASK = "use delegate_harness with mode ask or plan"


def harness_agent_refusal(ctx: Any) -> str:
    """The tool_result text refusing an agent harness's agent mode this turn
    (``delegate_harness``, and the coding router's harness lanes), or ``""``
    when it may run (proposals/security-audit-2026-11.md S2).

    A harness in agent mode runs its own tools auto-approved (claude
    ``--dangerously-skip-permissions``, gemini ``--approval-mode yolo``, codex
    ``--ask-for-approval never``, ACP ``allow_once``); xlii mediates none of
    them. So it runs only where a Codex agent may — every lock
    :func:`codex_agent_refusal` folds into ``ctx.codex_agent_refusal`` (the
    mode, a read hire, write_allow, the /loop test lock, a seat's guard) — and
    only with an owner present to watch it (:func:`xlii.tools.owner_absent`).
    Ask and plan read, and run.

    One way past, the owner's yes given in advance (proposals/harness-grants.md):
    a house ticket holding a live harness grant for this ticket, seat and
    folder (:func:`xlii.harness_grants.turn_refusal`) runs agent mode. The
    grant lifts the ticket's two own locks — no owner at the prompt, and the
    seat's guard when it is the turn's only lock — and no other."""
    from xlii.harness_grants import DOORS, turn_refusal
    from xlii.tools import OWNER_ABSENT_TICKET, no_owner_line, owner_absent

    why = owner_absent(ctx)
    granted = False
    if why:
        held, grant_why = turn_refusal(ctx) if why == OWNER_ABSENT_TICKET else (False, "")
        if not held:
            return (f"delegate_harness: agent mode is not available — {no_owner_line(why)}, "
                    "and a harness runs its own tools auto-approved, unmediated by xlii"
                    + (f" ({grant_why})" if grant_why else "") + f"; {DOORS}; {_HARNESS_ASK}")
        granted = True
    codex = str(getattr(ctx, "codex_agent_refusal", "") or "")
    if codex and not (granted and codex == _SEAT_GUARD_REFUSAL):
        # one decision, worded for this tool
        return (codex.replace("codex agent mode", "harness agent mode")
                .replace("a Codex agent writes", "a harness writes")
                .replace(_CODEX_ASK, _HARNESS_ASK))
    if getattr(ctx, "plan_mode", False):
        return f"read-only mode: harness agent mode is not available; {_HARNESS_ASK}"
    return ""


def mediated_writer_refusal(ctx: Any) -> str:
    """Why one of xlii's OWN writer workers may not edit for this turn ('' when
    it may) — the coding router's pool lane (proposals/coding-router.md R4).

    Unlike a harness, such a worker's every tool call passes xlii's gates: its
    writes are jailed to the work tree, its shell goes through shellgate, a
    seat's guard rides it, and anything that needs the owner's yes refuses by
    name where no owner can answer. So neither an absent owner nor the seat's
    guard stops it — the seat already holds the same write tools itself on a
    write hire. Every lock that limits what this turn may write still does: a
    read hire, a mode that limits writes, a path-limited turn, the /loop test
    lock, read-only mode."""
    codex = str(getattr(ctx, "codex_agent_refusal", "") or "")
    if codex and codex != _SEAT_GUARD_REFUSAL:
        return (codex.replace("codex agent mode", "a writing worker")
                .replace("a Codex agent writes without limit", "the pool's worker writes the whole work tree")
                .replace(f"; {_CODEX_ASK}", ""))
    if getattr(ctx, "plan_mode", False):
        return "read-only mode: a writing worker is not available"
    return ""


def mode_tools_line(mode: Any, allowed: Any, advertised: Any) -> str:
    """One line for the mode directive naming what this mode may call, so a
    model reading the full palette wastes few rounds on refused tools. Built
    from the turn's true allowed set against what the palette advertises;
    sorted, so the tail is byte-stable for a given mode, stage and sitting."""
    allowed, advertised = set(allowed), set(advertised)
    label, _reason = _gate_words(mode)
    if allowed >= advertised:
        return f"[MODE TOOLS] {label} may call every tool in the palette."
    refused = advertised - allowed
    if len(refused) <= 3 and allowed <= advertised:
        return (f"[MODE TOOLS] {label} may call every tool in the palette except "
                f"{', '.join(sorted(refused))}.")
    return (
        f"[MODE TOOLS] {label} may call: {', '.join(sorted(allowed))}. "
        "The palette lists more tools; a call to any other is refused."
    )


class PlanController:
    """Plan investigation mode — one instance per entry (``started_at`` marks
    when this planning session began; the persistence layer uses it to tell a
    fresh ``plans/current.md`` from a stale one).

    Repo-read-only, but planning IS writing (plan-write-domain P0): the palette
    adds write_file/edit_file, path-gated to ``<xli_dir>/plans/`` via
    ``write_scope`` — the plan lives in a file, not in chat.

    ``chat_backend`` (plan-surface T2) is a hired planner: a gigwork
    ChatBackend that drives THIS plan session's orchestrator turns instead of
    the home plane. It lives on the controller, so ``/execute`` and ``/cancel``
    (``set_mode``) end the hire by construction — plan mode is the one room a
    foreign brain may drive, and it leaves with the room."""

    def __init__(self, chat_backend: Optional[Any] = None) -> None:
        import time

        self.started_at: float = time.time()
        self.chat_backend = chat_backend

    @property
    def suppresses_claim_check(self) -> bool:
        return False

    def tool_schemas(self, project_xli_dir: Any = None) -> list[dict]:
        from xlii.tools import plan_write_schemas

        return plan_write_schemas()

    def tool_gate(self) -> tuple[str, str]:
        return ("plan mode", "plan mode reads only; write_file and edit_file "
                "write under .xlii/plans/ alone")

    def write_scope(
        self, project_xli_dir: Any = None
    ) -> tuple[Optional[tuple[str, ...]], tuple[str, ...]]:
        from pathlib import Path

        plans = (Path(project_xli_dir) / "plans").resolve()
        return ((str(plans),), ())

    def get_system_directive(self) -> str:
        from xlii.agent import PLAN_MODE_PREAMBLE

        directive = PLAN_MODE_PREAMBLE.rstrip()
        if self.chat_backend is not None:
            # One foreign-brain line (the proposal's "prompt tuning"): the
            # hired planner should know the xAI Responses plane is out of reach.
            directive += (
                "\n\nThis planning session runs on a hired non-xAI brain: "
                "xAI Live Search (web_search / x_search) and code_execute are "
                "unavailable — search_project still runs over this project's "
                "memory backend; investigate further with grep, glob, and file reads."
            )
        return directive

    def status_tag(self) -> Optional[tuple[str, str]]:
        if self.chat_backend is not None:
            label = getattr(self.chat_backend, "label", "?")
            return (f"PLAN·gigwork[{label}]", "PLAN")
        return ("PLAN", "PLAN")

    def advance(self) -> bool:
        return False

    def back(self) -> bool:
        return False

    def on_enter(self, agent: Any) -> None:
        pass

    def on_exit(self, agent: Any) -> None:
        pass


class OpsController:
    """OS diagnostics / workflow mode — read-only file tools plus bash for host
    probes. Read-only-first posture; destructive shell still passes shellgate."""

    @property
    def suppresses_claim_check(self) -> bool:
        return True

    def tool_schemas(self, project_xli_dir: Any = None) -> list[dict]:
        from xlii.tool_schemas import ops_mode_schemas

        return ops_mode_schemas()

    def tool_gate(self) -> tuple[str, str]:
        return ("ops mode", "ops mode reads files and runs bash; it writes no files")

    def write_scope(
        self, project_xli_dir: Any = None
    ) -> tuple[Optional[tuple[str, ...]], tuple[str, ...]]:
        return non_planner_write_scope(project_xli_dir)

    def get_system_directive(self) -> str:
        from xlii.agent import OPS_MODE_PREAMBLE

        return OPS_MODE_PREAMBLE.rstrip()

    def status_tag(self) -> Optional[tuple[str, str]]:
        return ("OPS", "OPS")

    def advance(self) -> bool:
        return False

    def back(self) -> bool:
        return False

    def on_enter(self, agent: Any) -> None:
        pass

    def on_exit(self, agent: Any) -> None:
        pass


class DiscoveryController:
    """Read-only discussion/research mode — like plan mode, the tools are locked
    to read-only, but there is no plan deliverable and no /execute step. It's a
    sticky "just talk about the code" gate so the user doesn't have to repeat
    "don't change anything" each session. Stateless, one instance per entry."""

    @property
    def suppresses_claim_check(self) -> bool:
        # A discussion turn legitimately answers from context with zero tool
        # calls — don't flag it as an unsupported claim.
        return True

    def tool_schemas(self, project_xli_dir: Any = None) -> list[dict]:
        from xlii.tools import plan_mode_schemas

        # The read-only palette (read_file/list_dir/glob/grep/search_project) —
        # research needs to read the code, never write it. Unlike plan mode,
        # discovery has no deliverable, so no plans/ write domain either.
        return plan_mode_schemas()

    def tool_gate(self) -> tuple[str, str]:
        return ("discovery mode", "discovery mode reads only")

    def write_scope(
        self, project_xli_dir: Any = None
    ) -> tuple[Optional[tuple[str, ...]], tuple[str, ...]]:
        return non_planner_write_scope(project_xli_dir)

    def get_system_directive(self) -> str:
        from xlii.agent import DISCOVERY_MODE_PREAMBLE

        return DISCOVERY_MODE_PREAMBLE.rstrip()

    def status_tag(self) -> Optional[tuple[str, str]]:
        return ("DISC", "DISC")

    def advance(self) -> bool:
        return False

    def back(self) -> bool:
        return False

    def on_enter(self, agent: Any) -> None:
        pass

    def on_exit(self, agent: Any) -> None:
        pass
