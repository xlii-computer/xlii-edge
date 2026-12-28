"""SeatRunner — in-house oneshot / borrowed WorkerAgent. Not a class tree."""

from __future__ import annotations

import re
import sys
import threading

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

from xlii.farm import (
    KIND_HOUSE,
    KIND_MARKET,
    WORKPLACE_BRIEF,
    JobError,
    JobResult,
    Ticket,
    Workplace,
    job_board_root,
    job_node_name,
    job_projects,
    utc_now,
)
from xlii.job_board import JobBoard
from xlii.job_run import resolve_workplace
from xlii.mode_contract import CHAT_DOOR_TOOLS
from xlii.power import house_is_dark
from xlii.project_paths import xlii_user_root
from xlii.roster import RosterError, load_roster
from xlii.seat_caps import min_cap
from xlii.tool_schemas import worker_tool_schemas
from xlii.turn_store import persist_turn, seed_messages
from xlii.worker_agent import CANCELLED_SENTINEL, WorkerAgent, is_brake_stopped


class SeatRunError(ValueError):
    """Workplace or seat mapping refused."""


def seat_run_schemas(
    hire: str, *, conductor: bool = False, plugins: bool = False,
    images: bool = False, packauthor: bool = False, agent_desk: bool = False,
    seatbuilder: bool = False,
    doctor: bool = False, selfdesk: bool = False, live: bool = False,
    ledger: bool = False, cards_only: bool = False,
    seat_name: str = "",
) -> list[dict]:
    """Palette replace for ``session.seat_star``. Never dispatch, never doors.

    A ``conductor`` seat also gets ``delegate_harness`` — it takes charge of the
    ACP agent harnesses instead of editing directly.

    A ``plugins`` seat also gets ``plugin_call`` — the only way a dispatched seat
    can invoke a plugin action (e.g. Newton driving jev). ``plugin_call`` is
    worker=False by default (side-effecting HTTP), so without this flag no
    house/seat turn can call a plugin at all.

    Both add-on tools are held back from every default worker palette; a flagged
    seat is the only surface that advertises them (see tool_schemas)."""
    if (hire or "read") == "write":
        schemas = worker_tool_schemas(writer=True, role="lab")
    else:
        schemas = worker_tool_schemas(writer=False, role="explore")
    skip = {"dispatch_subagent"} | set(CHAT_DOOR_TOOLS)
    out = [s for s in schemas if s["function"]["name"] not in skip]
    # the watch store's read (watch-engine E4): every seat, no flag — a seat
    # reads what the watchers fetched before it fetches anything itself.
    from xlii.tool_schemas import seat_store_tool_schemas

    out = out + seat_store_tool_schemas()
    # hand_to (2026-10-25): every seat may point the owner at another seat's hands
    from xlii.tool_schemas import seat_handoff_tool_schemas

    out = out + seat_handoff_tool_schemas()
    # house_map (2026-11-18): every seat reads a card, seat or task's entry
    # before it describes one — never from the name
    from xlii.tool_schemas import seat_house_map_tool_schemas

    have = {s["function"]["name"] for s in out}
    out = out + [s for s in seat_house_map_tool_schemas() if s["function"]["name"] not in have]
    if conductor:
        from xlii.tool_schemas import conductor_tool_schemas

        out = out + conductor_tool_schemas()
    if plugins:
        from xlii.tool_schemas import seat_plugin_tool_schemas

        # a cards-only seat (roster ``loadout_only``) drives its loadout's cards:
        # plugin_call and propose_play (a plan action is proposed), never the
        # DM draft or the share listing it holds no card for (G-sandbox review M2)
        add = seat_plugin_tool_schemas()
        if cards_only:
            add = [s2 for s2 in add if s2["function"]["name"] not in ("draft_reply", "share_ls")]
        out = out + add
    if images:
        from xlii.tool_schemas import seat_image_tool_schemas

        out = out + seat_image_tool_schemas()
    if packauthor:
        from xlii.tool_schemas import seat_packauthor_tool_schemas

        out = out + seat_packauthor_tool_schemas()
    if agent_desk:
        # the office seat's own area: the same scoped writer as packauthor, but
        # the gate is its whole agent-project sandbox (agent.py sets write_allow).
        from xlii.tool_schemas import seat_packauthor_tool_schemas

        have = {s2["function"]["name"] for s2 in out}
        out = out + [s2 for s2 in seat_packauthor_tool_schemas()
                     if s2["function"]["name"] not in have]
    if seatbuilder:
        from xlii.tool_schemas import seat_builder_tool_schemas

        out = out + seat_builder_tool_schemas()
    if doctor:
        from xlii.tool_schemas import seat_doctor_tool_schemas

        out = out + seat_doctor_tool_schemas()
    if selfdesk:
        from xlii.tool_schemas import seat_selfdesk_tool_schemas

        have = {s["function"]["name"] for s in out}
        out = out + [s for s in seat_selfdesk_tool_schemas()
                     if s["function"]["name"] not in have]
    if selfdesk:
        # Howie's read squad (proposals/buglog.md B4): his palette only
        from xlii.tool_schemas import seat_squad_tool_schemas

        have = {s["function"]["name"] for s in out}
        out = out + [s for s in seat_squad_tool_schemas()
                     if s["function"]["name"] not in have]
    if doctor or selfdesk:
        # the buglog (proposals/buglog.md B0): Doctor holds it, Howie reads it
        from xlii.tool_schemas import seat_book_tool_schemas

        have = {s["function"]["name"] for s in out}
        out = out + [s for s in seat_book_tool_schemas()
                     if s["function"]["name"] not in have]
    if live:
        # the radar door (watch-engine E1) — the only writer of the radar
        # besides the owner's `xlii watch add`; held back from every default
        from xlii.tool_schemas import seat_live_tool_schemas

        have = {s["function"]["name"] for s in out}
        out = out + [s for s in seat_live_tool_schemas()
                     if s["function"]["name"] not in have]
    if live and (agent_desk or ledger):
        # the forecast ledger (biff.md M4): a live seat with a desk keeps a
        # record — Biff; the room passes `ledger` since it carries no desk writer
        from xlii.tool_schemas import seat_ledger_tool_schemas

        have = {s["function"]["name"] for s in out}
        out = out + [s for s in seat_ledger_tool_schemas()
                     if s["function"]["name"] not in have]
    if (seat_name or "").strip().lower() == "secretary":
        # proposals/secretary-seat.md (speak-easy #67): reminder & agenda tools
        # ride the secretary seat's palette alone.
        from xlii.tool_schemas import seat_secretary_tool_schemas

        have = {s["function"]["name"] for s in out}
        out = out + [s for s in seat_secretary_tool_schemas()
                     if s["function"]["name"] not in have]
    return out


def lend_turns_dir(seat_name: str) -> Path:
    return xlii_user_root() / "chat" / f"{seat_name}__lend" / "turns"


def private_island_dir(persona: str) -> Path:
    return xlii_user_root() / "chat" / persona


def _is_borrowed(ticket: Ticket) -> bool:
    return bool(ticket.borrowed) or ticket.kind == KIND_MARKET


def _initialized_project(root: Path) -> bool:
    return (Path(root) / ".xlii" / "project.json").is_file()


def resolve_seat_workplace(
    ticket: Ticket,
    seat: Any,
    cfg: Any,
    *,
    session_project: Optional[Path] = None,
) -> Any:
    """Desk → workplace table. Borrowed is always brief."""
    from xlii.config import ProjectConfig

    brief = SimpleNamespace(workplace=Workplace(mode=WORKPLACE_BRIEF))
    if _is_borrowed(ticket):
        return resolve_workplace(brief, cfg)

    if getattr(seat, "selfdesk", False):
        # howie: a ticket works on xlii's own install, like its room does.
        from xlii.seat_room import xlii_self_desk

        return xlii_self_desk()
    desk = (getattr(seat, "desk", None) or "session").strip()
    hire = (getattr(seat, "hire", None) or "read").strip()
    if desk == "home":
        if hire == "write":
            raise SeatRunError("write hire refused on Home")
        return resolve_workplace(brief, cfg)
    if desk == "session":
        if session_project is not None and _initialized_project(session_project):
            loaded = ProjectConfig.load(session_project)
            if loaded is not None:
                return loaded
            return ProjectConfig(
                project_root=Path(session_project),
                name=Path(session_project).name,
                collection_id="",
                created_at=utc_now(),
                local_only=True,
                conversation_id=f"seat-{seat.name}",
            )
        return resolve_workplace(brief, cfg)
    # absolute path — local-project iff in jobs.projects
    want = Path(desk).expanduser().resolve()
    for name, path in job_projects(cfg).items():
        try:
            if Path(path).expanduser().resolve() == want:
                loaded = ProjectConfig.load(path)
                if loaded is not None:
                    return loaded
                return ProjectConfig(
                    project_root=Path(path),
                    name=name,
                    collection_id="",
                    created_at=utc_now(),
                    local_only=True,
                    conversation_id=f"seat-{name}",
                )
        except OSError:
            continue
    raise SeatRunError(f"desk path {desk!r} is not in jobs.projects")


def seat_work_folder(seat: Any, cfg: Any, *, session_project: Optional[Path] = None) -> Optional[Path]:
    """The project folder a house ticket of *seat* works in, when that is a real
    project — the same table as :func:`resolve_seat_workplace`, read without
    making anything. None for a brief (scratch) workplace, Home, or a selfdesk
    seat: no folder a harness grant could name (proposals/harness-grants.md)."""
    if getattr(seat, "selfdesk", False):
        return None
    desk = (getattr(seat, "desk", None) or "session").strip()
    if desk == "home":
        return None
    if desk == "session":
        if session_project is not None and _initialized_project(session_project):
            return Path(session_project)
        return None
    try:
        want = Path(desk).expanduser().resolve()
        for path in job_projects(cfg).values():
            if Path(path).expanduser().resolve() == want:
                return Path(path)
    except OSError:
        return None
    return None


def _result(
    ticket: Ticket,
    *,
    status: str,
    node: str,
    reason: str = "",
    text: str = "",
    proposals: Optional[list[str]] = None,
    brain: Optional[dict] = None,
) -> JobResult:
    return JobResult(
        id=ticket.id,
        status=status,
        node=node,
        job=ticket.job,
        reason=reason,
        text=text,
        proposals=list(proposals or []),
        finished_at=utc_now(),
        brain=dict(brain or {}),
    )


def _should_stop(cancelled, board: JobBoard, ticket_id: str) -> Callable[[], bool]:
    def _fn() -> bool:
        if cancelled is not None and cancelled():
            return True
        if board.is_cancelled(ticket_id):
            return True
        return house_is_dark()

    return _fn


def _primary_chat(pool: Any) -> Any:
    """The sitting/boot pool's chat client, or None if this is a gig-limb stub."""
    if pool is None:
        return None
    try:
        primary = pool.primary()
    except Exception:
        return None
    if primary is None:
        return None
    return getattr(primary, "chat", None)


def model_brain_pool(cfg: Any, seat_name: str, spec: str, pool: Any = None) -> Any:
    """The xAI pool a seat whose roster brain is ``model:<id>`` runs on: the
    sitting's own when it holds a live xAI chat client, else one booted from
    ``keys[]``. With no xAI key here it raises :class:`SeatRunError` naming the
    seat and its brain — never the home brain under the seat's name. Under a
    foreign home with ``home.workers = "home"`` the sitting's pool is a stub,
    and a ``model:grok-…`` seat's job ran on Claude while the roster said grok
    (news, 2026-11-19)."""
    if _primary_chat(pool) is not None:
        return pool
    from xlii.client import MissingCredentials
    from xlii.pool import ClientPool

    try:
        booted = ClientPool.from_config(cfg, require_management=False)
    except MissingCredentials as e:
        raise SeatRunError(
            f"seat {seat_name} names {spec}, and there is no xAI key here ({e}) — "
            "add one to keys[], or give the seat another brain (`xlii seat edit "
            f"{seat_name} --brain …`)"
        ) from e
    if _primary_chat(booted) is None:
        raise SeatRunError(f"seat {seat_name} names {spec}, and keys[] gave no xAI chat client")
    return booted


def resolve_seat_larynx(
    cfg: Any,
    seat: Any,
    *,
    pool: Any = None,
    xai_clients: Any = None,
) -> tuple[Any, Any, Any]:
    """Pool + chat_backend + xai_clients for this seat's ``brain``.

    ``pool`` (worker ring) vs ``home`` (CoS larynx) vs ``gig:<name>``.
    Reuse a sitting Face/REPL pool when it has a chat client; otherwise boot.
    A stub ``chat=None`` pool is only valid together with a chat_backend.
    """
    from xlii.chat_backend import (
        ForeignHomeBootError,
        GigError,
        resolve_gig_backend,
        resolve_home_backend,
    )
    from xlii.client import MissingCredentials
    from xlii.roster import gig_brain_name
    from xlii.session_boot import boot_session_pool, stub_pool

    brain = (getattr(seat, "brain", None) or "pool").strip() or "pool"
    gig_name = gig_brain_name(brain)
    chat_backend = None

    def _boot():
        try:
            return boot_session_pool(cfg)
        except (ForeignHomeBootError, MissingCredentials) as e:
            raise SeatRunError(str(e)) from e
        except Exception as e:
            raise SeatRunError(f"{type(e).__name__}: {e}") from e

    if gig_name:
        try:
            chat_backend = resolve_gig_backend(cfg, gig_name)
        except GigError as e:
            raise SeatRunError(str(e)) from e
        if pool is None:
            try:
                boot = _boot()
                pool = boot.pool
                if xai_clients is None:
                    xai_clients = boot.xai_clients
            except SeatRunError:
                pool = stub_pool(gig_name)
    elif brain == "home":
        chat_backend = resolve_home_backend(cfg)
        if pool is None:
            try:
                boot = _boot()
                pool = boot.pool
                if xai_clients is None:
                    xai_clients = boot.xai_clients
                if chat_backend is None:
                    chat_backend = boot.chat_backend
            except SeatRunError:
                if chat_backend is None:
                    raise
                pool = stub_pool("home")
    elif brain.startswith("model:"):
        # the seat named an xAI model: it runs on that model or not at all —
        # chat_backend stays None, so the oneshot pins the seat's model on the pool
        pool = model_brain_pool(cfg, str(getattr(seat, "name", "") or "?"), brain, pool)
    else:
        # brain=pool: Clients.chat on the worker ring, not the sitting CoS gig.
        if pool is None or _primary_chat(pool) is None:
            boot = _boot()
            pool = boot.pool
            if xai_clients is None:
                xai_clients = boot.xai_clients
            if _primary_chat(pool) is None:
                chat_backend = boot.chat_backend

    if _primary_chat(pool) is None and chat_backend is None:
        raise SeatRunError(
            "no chat client for this seat — configure keys[] or a gig brain"
        )
    return pool, chat_backend, xai_clients


def _close_grant(ticket: Any, result: Optional[JobResult] = None) -> None:
    """End the ticket's spend grant and its harness grant (every end path:
    done, error, cancelled, dark, skipped, a BaseException) and put each one's
    line on *result*."""
    seat = str(getattr(ticket, "assignee", "") or "") or None
    try:
        from xlii.spend_grants import end_for_ticket

        closed, note = end_for_ticket(str(ticket.id), seat)
    except Exception:  # noqa: BLE001 — a ledger miss never fails a ticket
        closed, note = None, ""
    if closed is not None and result is not None:
        result.spent_usd = closed.spent_usd
        result.spend_note = note
    try:
        from xlii.harness_grants import end_for_ticket as end_harness

        held, line = end_harness(str(ticket.id), seat)
    except Exception:  # noqa: BLE001 — a ledger miss never fails a ticket
        held, line = None, ""
    if held is not None and result is not None:
        # the receipt's grant line (a ticket holds a spend grant or a harness grant, never both)
        result.spend_note = "\n".join(x for x in (result.spend_note, line) if x)


def run_seat_ticket(
    ticket: Ticket,
    cfg: Any,
    *,
    cancelled: Optional[Callable[[], bool]] = None,
    session_project: Optional[Path] = None,
    oneshot: Optional[Callable] = None,
    worker_factory: Optional[Callable] = None,
    board: Optional[JobBoard] = None,
    pool: Any = None,
    xai_clients: Any = None,
    console: Any = None,
    registry: Any = None,
    on_tool: Optional[Callable[[str], None]] = None,
    report: Optional[dict] = None,
    shared_point: Optional[tuple[float, float]] = None,
    shared_until: Optional[float] = None,
    ephemeral: bool = False,
) -> JobResult:
    """Run a house or borrowed-market ticket. Completes into ``done/``.
    ``on_tool(name)`` hears each tool the seat starts (the live pill).
    ``report`` (a dict) receives the seat's bare ``reply`` and, on a failure
    that names its class, ``class`` / ``retry_after`` (a durable job's seat
    step, J5). When *ephemeral* is True (a one-turn shared-location ask,
    speak-easy #83), nothing is written to the job board, tape, or memory."""
    node = job_node_name(cfg)
    board = board or JobBoard(job_board_root(cfg))
    if not ephemeral:
        board.ensure()

    def finish(status: str, *, reason: str = "", text: str = "") -> JobResult:
        result = _result(ticket, status=status, node=node, reason=reason, text="" if ephemeral else text)
        _close_grant(ticket, result)
        if not ephemeral:
            board.complete(ticket, result)
        return result

    try:
        return _run_seat_ticket(ticket, cfg, board, node, finish, cancelled=cancelled,
                                session_project=session_project, oneshot=oneshot,
                                worker_factory=worker_factory, pool=pool, xai_clients=xai_clients,
                                console=console, registry=registry, on_tool=on_tool, report=report,
                                shared_point=shared_point, shared_until=shared_until, ephemeral=ephemeral)
    finally:
        # whatever ended it (a SystemExit in the seat's run included), the
        # ticket's grant spends no more, and the seat takes new runs again
        _close_grant(ticket)
        _forget_live(ticket)


def _run_seat_ticket(ticket, cfg, board, node, finish, *, cancelled, session_project, oneshot,
                     worker_factory, pool, xai_clients, console, registry, on_tool, report,
                     shared_point=None, shared_until=None, ephemeral=False) -> JobResult:

    # Step 1 — DARK before resolving clients.
    if house_is_dark():
        return finish("cancelled", reason="dark")

    if not ephemeral:
        found = board.get(ticket.id)
        if found is not None and found[0] == "open":
            claimed = board.claim(ticket.id, node)
            if claimed is not None:
                ticket = claimed

    roster = load_roster()
    seat = roster.seats.get(ticket.assignee or "")
    if seat is None:
        return finish("skipped", reason="missing seat")

    effective_cap = min_cap(seat.cap, ticket.cap_snap)  # snapshot min; cannot raise
    seat.cap = effective_cap

    borrowed = _is_borrowed(ticket)
    try:
        workplace = resolve_seat_workplace(
            ticket, seat, cfg, session_project=session_project,
        )
    except SeatRunError as e:
        return finish("error", reason=str(e))

    stop = _should_stop(cancelled, board, ticket.id)
    # Watchable tape: a house/seat job used to run through a no-op console, so
    # every tool call + failure was discarded and you got one cryptic result blob
    # (the newton black box — "a dumb job ticket that shows nothing"). Instead
    # run under a CAPTURING console: it records every print silently to memory,
    # and _run_in_house folds export_text() into the JobResult so jobs://<id>
    # shows the actual turn — plugin calls, "not subscribed" errors, thrashing.
    # supports_live=False keeps the turn off rich.Live (headless). _run_in_house
    # reads the tape back off this console via export_text() (_tape_text).
    if console is not None:
        con = console
    else:
        from xlii.shell_toolkit import capturing_console

        con = capturing_console()
        con.supports_live = False

    if borrowed:
        return _run_borrowed(
            ticket, seat, cfg, workplace, board, node, stop,
            worker_factory=worker_factory,
        )

    if getattr(ticket, "lend", False):
        # A lend ask came through the job room from another machine: the same
        # strip and quarantine as a borrowed ticket before the seat reads it
        # (security audit 2026-11 rank 13: lend tickets skipped hygiene).
        import dataclasses

        from xlii.farm_market import gate_borrowed_text, quarantined_result

        gate = gate_borrowed_text(ticket, cfg, board)
        if gate.quarantined:
            result = quarantined_result(ticket, node, gate)
            board.complete(ticket, result)
            return result
        ticket = dataclasses.replace(ticket, task=gate.task, accept=gate.accept, context=gate.context)

    return _run_in_house(
        ticket, seat, cfg, workplace, board, node, stop,
        oneshot=oneshot, pool=pool, xai_clients=xai_clients, console=con,
        on_tool=on_tool, registry=registry, report=report,
        shared_point=shared_point, shared_until=shared_until, ephemeral=ephemeral,
    )


def _run_borrowed(
    ticket, seat, cfg, workplace, board, node, stop, *, worker_factory,
) -> JobResult:
    # muc-wire-hygiene H2: the borrower's text is stripped before the seat
    # reads it; past the operator's line it is quarantined and the seat
    # never sees it
    from xlii.farm_market import gate_borrowed_text, quarantined_result

    gate = gate_borrowed_text(ticket, cfg, board)
    if gate.quarantined:
        result = quarantined_result(ticket, node, gate)
        board.complete(ticket, result)           # the board's record: skipped, with the reason
        return result
    lend_dir = lend_turns_dir(seat.name)
    lend_dir.mkdir(parents=True, exist_ok=True)
    extra = seed_messages(lend_dir)

    def _default_factory(cfg, project, backend):
        return WorkerAgent(
            clients=_clients(cfg, backend),
            project=project,
            cfg=cfg,
            role="explore",
            worker_writes=False,
            yolo=False,
            chat_backend=backend,
            subscribed_plugins=[],
            omit_tools=("search_project",),
            seat_guard=True,
            seat_borrowed=True,
            seat_name=seat.name,
        )

    factory = worker_factory or _default_factory
    backend = None
    try:
        from xlii.job_run import _gig_backend

        backend = _gig_backend(cfg)
    except Exception:
        backend = None
    try:
        worker = factory(cfg, workplace, backend)
        text, _stats = worker.run(
            gate.task,
            extra_messages=extra,
            should_stop=stop,
            max_iterations=ticket.budget.max_iters,
        )
    except Exception as e:
        result = _result(
            ticket, status="error", node=node, reason=f"{type(e).__name__}: {e}",
        )
        board.complete(ticket, result)
        return result
    braked = is_brake_stopped(text)
    if text == CANCELLED_SENTINEL or braked or house_is_dark():
        result = _result(
            ticket,
            status="cancelled",
            node=node,
            reason="stopped: the house was flipped to paranoid" if braked else "cancelled",
            text=text,
        )
        board.complete(ticket, result)
        return result
    persist_turn(lend_dir, gate.task, text or "")     # what the seat saw, never the raw borrower text
    brain: dict = {}
    model = str(getattr(_stats, "model", "") or "")
    if model:
        from xlii.brains import backend_brain, receipt_brain_for

        brain = receipt_brain_for(backend_brain(backend, cfg, model), model, cfg, backend=backend)
    result = _result(ticket, status="done", node=node, text=text or "", brain=brain)
    board.complete(ticket, result)
    return result


def _tape_text(console, reply: str) -> str:
    """Fold the captured turn transcript (tool calls, failures) in front of the
    final reply so jobs://<id> is watchable, not a bare result blob. No-op when
    the console isn't a capturing one (caller-supplied console)."""
    export = getattr(console, "export_text", None)
    tape = ""
    if callable(export):
        try:
            tape = (export() or "").strip()
        except Exception:
            tape = ""
    reply = (reply or "").strip()
    if tape and reply:
        return f"--- turn ---\n{tape}\n\n--- reply ---\n{reply}"
    return tape or reply


_CREDENTIAL_ERRORS = ("VaultError", "MissingCredentials", "KeyringLocked", "KeyringError", "InitError",
                      "NoKeyringError")


def _credential_cause(exc: BaseException) -> bool:
    """A failure to get a key: the vault would not open, the keyring is
    locked, no key is stored (a gig's own "no key" refusal)."""
    if type(exc).__name__ in _CREDENTIAL_ERRORS:
        return True
    return type(exc).__name__ == "GigError" and ": no key" in str(exc)


def failure_class_of(exc: BaseException) -> tuple[str, Optional[float]]:
    """A seat run's failure as a J1 class: a provider's typed error names its
    own (with its ``retry_after``); a credential cause — the vault would not
    open, a locked keyring, no key stored — is ``auth`` (J5 review M5: an
    unknown gig, a bad brain or any other config error is a hard failure,
    ""), read along the exception's causes."""
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        cls = getattr(cur, "failure_class", "")
        if cls:
            return str(cls), getattr(cur, "retry_after", None)
        if _credential_cause(cur):
            return "auth", None
        cur = cur.__cause__ or cur.__context__
    return "", None


# What a ticket's context may add to the seat's ask, in characters; the rest
# stays on the board (the ticket file holds it whole).
CONTEXT_MAX = 4000
CONTEXT_HEAD = "[context passed with this ask — background for it, not a second task]"


def seat_ask(ticket: Ticket) -> str:
    """What an in-house seat is asked: the task; then the context its asker
    passed with it (owner, 2026-12-01: "yes, the seat should get the context"
    — assign_seat and ask_seat stored it on the ticket and the seat was given
    the task alone); then the code-written line that says which machine each
    node name is (mojo-knows-its-house K1). Context from a seat that reads
    documents or carries traffic arrives fenced as data. Never raises."""
    task = ticket.task
    parts = [task]
    context = str(getattr(ticket, "context", "") or "").strip()
    if context:
        omitted = max(0, len(context) - CONTEXT_MAX)
        body = context[:CONTEXT_MAX]
        try:
            from xlii.tool_handlers.seats import fence_document_reply

            body = fence_document_reply(getattr(ticket, "asked_by", "") or "", body)
        except Exception:  # noqa: BLE001 — no roster to read: the context rides as it is
            pass
        if omitted:
            body += f"\n… ({omitted} chars omitted; the ticket holds the rest)"
        parts.append(f"{CONTEXT_HEAD}\n{body}")
    from xlii.child_env import guest_turn

    if guest_turn():
        return "\n\n".join(parts)      # what a machine is, and its other names, are the owner's (speak-easy #88)
    try:
        from xlii.house_map import node_note

        named = node_note(f"{task}\n{context}")
    except Exception:  # noqa: BLE001 — the ask stands without it
        named = ""
    if named:
        parts.append(named)
    try:
        from xlii.house_map import posture_note

        pnote = posture_note()
    except Exception:  # noqa: BLE001 — the ask stands without it
        pnote = ""
    if pnote:
        parts.append(pnote)
    return "\n\n".join(parts)


# A seat run that ends on an announcement ("I'll rebuild both lists…") with
# no tool after it stopped mid-task (owner, 2026-10-26: dj built half a
# setlist, said what it would do next, and the ticket was filed done). The
# seat is asked to go on, at most this many times; then the ticket says it
# stopped before finishing.
CONTINUE_MAX = 2
# How the kernel's line opens when the paranoid brake stopped the turn (agent.py, speak-easy #32).
# Like "(turn cancelled", it is a stop and not what the seat said.
BRAKE_STOP = "(turn stopped — the house was flipped to paranoid"
_ANNOUNCE = re.compile(
    r"\b(i'?ll|i will|i'?m going to|i am going to|let me(?!\s+know\b)|next,? i|now i'?ll|i'?m about to)\b", re.I)
# "Tell me the machine and I'll pull the pages", "If you send the file, I will read it",
# "Say which, and I'll give the route": the seat is done and waits on the owner. Asked to
# "continue", it has nothing to continue (live 2026-12-12/13 scribe & turner; live 2026-12-15
# speak-easy #54 atlas after a bulleted choice list).
_OFFER = re.compile(
    r"\b(?:if|once|when|after|as soon as|whenever|until|before|whichever)\s+you\b.*\b(?:i'?ll|i will|i can)\b"
    r"|\b(?:i'?ll|i will|i can)\b.*\b(?:if|once|when|after|as soon as|whenever|until|before|whichever)\s+you\b"
    r"|\b(?:i'?ll|i will)\s+(?:hold off|stand by)\b"
    # waiting on the owner, not on a thing: "I'll wait for the scan to finish" and "I'll pause
    # the station" are the seat's own next step, "I'll wait for the go-ahead" is not
    r"|\b(?:i'?ll|i will)\s+(?:wait|pause)\b(?!\s+(?:(?:for|until|till|while)\s+)?(?:the|a|an|it|this|that)\s+"
    r"(?!(?:reply|answer|word|go-ahead|response|confirmation|okay|ok|signal|decision|choice|owner|user|operator)\b))"
    # the same wait said another way: "Waiting on your go-ahead; then I'll restart the scan",
    # "I'll start the set on your word", "Ready when you are". "Based on your go-ahead, I'll
    # restart it now" has the go-ahead already: the seat's own next step
    r"|\b(?:waiting|wait)\s+(?:on|for)\s+(?:your|the\s+(?:owner|user|operator)(?:'s|s')?)\b"
    r"|(?<!based )(?<!acting )(?<!going )\b(?:on|upon)\s+your\s+"
    r"(?:word|go-ahead|signal|say-so|okay|ok|call|cue|mark|command|approval|confirmation)\b"
    r"|\bready\s+when(?:ever)?\s+you(?:'re|\s+are)\b",
    re.I,
)
_OWNER_ASK = re.compile(
    r"(?:^|(?<=[,:;—–-])\s+|\b(?:or|please|just|first,?)\s+)"
    r"(?:tell\s+me\b|say\s+(?:which|what|where|when|who|whether|if|how|the|a|your|so)\b|"
    r"state\s+(?:the|your|a|which|what|where)\b|give\s+(?:me|a|the|your)\b|send\s+(?:me|it|the|a|your|over)\b|"
    r"name\s+(?:a|the|one|which|your)\b|show\s+me\b|share\s+(?:your|a|the)\b|point\s+me\b|"
    r"(?:pick|choose|select)(?:\s+(?:one|which|a|the|your|from)\b|(?=\s*[,.;—–-]|\s+and\b|$))|"
    r"confirm(?:\s+(?:which|what|where|whether|if|the|your|it|this|that)\b|(?=\s*[,.;—–-]|\s+and\b|$))|"
    r"clarify\b|specify\b|reply\s+(?:with|to|and|if)\b|let\s+me\s+know\b|"
    r"drop\s+(?:a|the|your)\b|upload\s+(?:it|the|a|your)\b|paste\b|hand\s+me\b|describe\b|provide\b)"
    r"|\bplease\s+(?:say|tell|give|send|share|name|pick|choose|select|confirm|reply|specify|clarify|provide|let\s+me\s+know)\b"
    r"|\bi\s+need\s+(?:you\s+to|your|to\s+know\s+(?:which|where|what|when|who|whether|if))\b",
    re.I,
)


# One seat, one run (owner, 2026-10-26: "have it start with this hip hop.."
# became a second dj run beside the first). While a seat works in this
# process, a new ask for it joins the run as a mid-task note: the session's
# btw inbox, drained at the next tool boundary. The list belongs to the run,
# so a continued turn (CONTINUE_MAX) keeps it.
_LIVE: dict[str, tuple[list, str]] = {}      # seat → (its run's inbox, ticket id)
_LIVE_LOCK = threading.Lock()
NOTED = "noted"


def note_running_seat(name: str, task: str) -> str:
    """When *name* is working in this process, *task* joins that run's inbox
    and its ticket id is returned; else ``""``. A run holding a harness grant
    takes no note: the owner approved that ticket's task, and a later ask
    never rides its unwatched harness (it gets a ticket of its own)."""
    with _LIVE_LOCK:
        live = _LIVE.get(name)
        if live is None:
            return ""
        from xlii.harness_grants import live_for

        if live_for(live[1], name) is not None:
            return ""
        live[0].append(task)
        return live[1]


def _forget_live(ticket: Ticket) -> None:
    with _LIVE_LOCK:
        for name, (_inbox, tid) in list(_LIVE.items()):
            if tid == ticket.id:
                _LIVE.pop(name, None)


def _sentences_of(reply: str) -> list[str]:
    """Split *reply* into sentences while keeping line boundaries so a
    bulleted list or heading above the closing line is never glued onto it."""
    out: list[str] = []
    for raw_line in (reply or "").splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        for part in re.split(r"(?<=[.!?…])\s+", line):
            part = part.strip()
            if part:
                out.append(part)
    return out


_LIST_ITEM = re.compile(r"^(?:[-*•+]|\d+[.)])\s+\S")


def _lead_in(reply: str) -> str:
    """The last sentence above a list or a fenced block that *reply* ends on
    ("I'll do the following:" above its bullets), or "" when the reply ends
    on prose. Keeping the lines apart must not hide that sentence: a seat
    that stops on the list of what it will do has announced it."""
    lines = [" ".join(ln.split()) for ln in (reply or "").splitlines() if ln.strip()]
    end = len(lines)
    if end and lines[end - 1].startswith("```"):
        end -= 1
        while end and not lines[end - 1].startswith("```"):
            end -= 1
        end = max(end - 1, 0)            # above the fence that opens the block
    while end and _LIST_ITEM.match(lines[end - 1]):
        end -= 1
    if not end or end == len(lines):
        return ""
    above = _sentences_of(lines[end - 1])
    return above[-1] if above else ""


def _is_question(sentence: str) -> bool:
    """True when *sentence* ends with an unquoted question mark (a quoted
    user question like ``You asked "where?"`` is not asking the owner)."""
    return sentence.rstrip().rstrip("*_`").endswith("?")


# A question put to the owner ("Which one do you mean?", "Should I restart it?"), told from one
# the seat asks itself on the way to its own next step ("Why is it failing? Let me look at the
# logs.") or repeats back ("You asked whether the port is open? I'll check now.")
_TO_OWNER = re.compile(
    r"\b(?:you|your|yours)\b|\b(?:should|shall|may|can|could|do)\s+i\b|\bwant\s+me\s+to\b|^\W*(?:which|whose)\b", re.I)
_REPEATS_OWNER = re.compile(r"^\W*(?:so\s+)?you\s+(?:asked|said|wanted|mentioned|wondered|wrote|told)\b", re.I)


def _question_to_owner(sentence: str) -> bool:
    plain = re.sub(r"[*_`]+", "", sentence).lstrip("> \t-•")
    return bool(_TO_OWNER.search(plain)) and not _REPEATS_OWNER.match(plain)


def _own_step(plain: str, ask: "re.Match[str]", said: "Optional[re.Match[str]]") -> bool:
    """Whether a verb that reads like an ask is the seat's own next step: it
    follows the seat's own "I'll" / "let me" in the same sentence, as the next
    item of its list ("I'll check the config, confirm the port, and restart
    the scan") or straight after it ("I'll just confirm …", "let me first
    send …"). "Say which, and I'll route it" and "I'll route it — just say
    which" stay asks."""
    if said is None or said.start() >= ask.start():
        return False
    if plain[ask.start() - 1:ask.start()] == ",":
        return True
    lead, between = ask.group(0).lower(), plain[said.end():ask.start()]
    if lead.startswith(("just", "first")) and not between.strip():
        return True
    # "I'll read the setlist first, pick the opener, and start the station": "first" closes the
    # seat's own clause, and the verb after it is the next item of a list that goes on.
    # "I'll run it, but first, confirm the path" opens an ask of the owner
    return (lead.startswith("first,") and bool(between.strip()) and "," in plain[ask.end():]
            and not re.search(r"(?:[,;:—–-]|\b(?:but|and|then|so|or))\s*$", between))


def _asks_owner(sentence: str) -> bool:
    """True when *sentence* asks the owner for input or waits on a reply."""
    plain = re.sub(r"[*_`]+", "", sentence).lstrip("> \t-•")
    if _OFFER.search(plain):
        return True
    said = _ANNOUNCE.search(plain)
    return any(not _own_step(plain, ask, said) for ask in _OWNER_ASK.finditer(plain))


def announces_more(reply: str) -> bool:
    """Whether the reply's last sentence announces work still to do. A reply
    that asks the owner a question, or waits on the owner ("say which, and
    I'll give the route"), ends the turn and does not. A question the seat
    asks itself and then answers with its own next step ("Is the station up?
    I'll check.") is a stopped plan: the step decides."""
    sentences = _sentences_of(reply)
    if not sentences:
        return False
    last = sentences[-1]
    lead = _lead_in(reply)               # the reply ends on a list or a fenced block: the line that introduces it
    if _is_question(last) or (bool(lead) and _is_question(lead)):
        return False                     # it ends on a question, or on the list a question introduces: end the turn
    if any(_is_question(s) and _question_to_owner(s) for s in sentences):
        return False                     # it asks the owner something: end the turn
    if _asks_owner(last):
        return False                     # waits on the owner: nothing is pending
    if len(sentences) >= 2 and _asks_owner(sentences[-2]):
        return False                     # asked the owner right before offering what it will do next
    if _ANNOUNCE.search(last):
        return True
    return bool(lead) and not _asks_owner(lead) and bool(_ANNOUNCE.search(lead))


def continue_ask(task: str) -> str:
    return ("Continue: you stopped after saying what you would do next. Do it now with your tools, then give "
            "the result. If it is already done, give the result in one line. The task was:\n" + task)


def _run_in_house(
    ticket, seat, cfg, workplace, board, node, stop, *, oneshot, pool,
    xai_clients, console, on_tool=None, registry=None, report=None,
    shared_point=None, shared_until=None, ephemeral=False,
) -> JobResult:
    from xlii.persona import Persona

    persona = Persona(seat.persona or seat.name)
    inbox: list = []
    with _LIVE_LOCK:
        _LIVE[seat.name] = (inbox, ticket.id)
    from xlii.coding_router import begin_run, end_run

    begin_run(seat.name)      # the coding router's steps this run takes ride its result
    # A house job has no live surface: a seat's PROPOSAL (stork's /seat add
    # line, a propose: door) is collected here and rides the JobResult, so
    # the surface shows it when the job lands instead of losing it in a tool
    # result nobody renders.
    proposals: list[str] = []
    served: list[tuple[str, str, Any]] = []  # (brain spec, model, backend) per turn: the receipt's brain

    def _receipt_brain() -> dict:
        if not served:
            return {}
        from xlii.brains import receipt_brain_for
        from xlii.roster import seat_brain_spec

        spec, model, used_backend = served[-1]
        asked = seat_brain_spec(seat.name, cfg)
        return receipt_brain_for(spec, model, cfg, backend=used_backend, asked=asked)

    def _collect_door(payload) -> None:
        action = str((payload or {}).get("action") or "")
        if action.startswith("propose:"):
            line = action.split(":", 1)[1].strip()
            if line:
                proposals.append(line)

    def _seat_on_agent(agent):
        from xlii.handoff import bind_seat_agent

        bind_seat_agent(agent, seat, workplace)
        sess = getattr(agent, "session", None)
        if sess is not None:
            sess.on_turn_brain = lambda spec, model, _a=agent: served.append((
                spec, model, getattr(_a, "_tier_turn_backend", None) or getattr(_a, "chat_backend", None),
            ))
            sess.btw_inbox = inbox            # one seat, one run: asks that arrive while it works
            if on_tool is not None:
                sess.on_tool_start = on_tool
            sess.emit_door = _collect_door
            # the seat that handed this ask on (porter W4 review M1), '' when none
            sess.seat_asked_by = str(getattr(ticket, "asked_by", "") or "")
            # so a live seat's ask_seat can post a job from inside a job
            sess.job_registry = registry
            # a house ticket has no owner at its prompt (2026-10-18): a gate
            # that would ask refuses by name instead (tools.owner_absent), and
            # the paid media tools leave the palette (agent._assemble_turn_schemas)
            from xlii.tools import OWNER_ABSENT_TICKET

            sess.owner_absent = OWNER_ABSENT_TICKET
            # the owner's spend grant for THIS ticket and THIS seat, read from the
            # registry this process holds — never from ticket text, asked_by or a file, which a seat can
            # write (proposals/spend-grants.md); '' when the owner granted none
            sess.spend_ticket = str(ticket.id)
            sess.spend_grant = grant.id if grant is not None else ""
            sess.spend_away = away
            # the owner's harness grant for THIS ticket and THIS seat, from the
            # same kind of registry (proposals/harness-grants.md)
            sess.harness_grant = hands.id if hands is not None else ""
            sess.harness_away = hands_away

    from xlii import harness_grants
    from xlii.spend_grants import GRANT_AWAY, journal_names, live_for

    hands = harness_grants.live_for(ticket.id, seat.name)
    hands_away = (harness_grants.GRANT_AWAY
                  if hands is None and harness_grants.journal_names(ticket.id, seat.name) else "")

    # the live grant is held in THIS process's registry (where Mojo asked the
    # owner); a ticket run anywhere else gets none, and is told why
    grant = live_for(ticket.id, seat.name)
    away = GRANT_AWAY if grant is None and journal_names(ticket.id, seat.name) else ""

    def _complete(result: JobResult) -> JobResult:
        # the ticket ends, and so does its grant: one line on the tape says
        # what was spent and what was left (the grant can spend no more)
        _close_grant(ticket, result)
        result.route = end_run(seat.name)     # '' when the router ran no step
        if not ephemeral:
            board.complete(ticket, result)
        return result

    fn = oneshot
    chat_backend = None
    if fn is None:
        from xlii.cmds.sessions.ask import run_persona_oneshot as fn
        try:
            pool, chat_backend, xai_clients = resolve_seat_larynx(
                cfg, seat, pool=pool, xai_clients=xai_clients,
            )
        except Exception as e:
            if report is not None:
                # no key or client for this seat's brain: the auth class (J5)
                report["class"], report["retry_after"] = failure_class_of(e)
            result = _result(
                ticket, status="error", node=node,
                reason=str(e) if isinstance(e, SeatRunError) else f"{type(e).__name__}: {e}",
            )
            return _complete(result)

    ask = seat_ask(ticket)
    ephemeral_ambient = ""
    if shared_point is not None:
        from xlii import maps_remote

        if seat.name in maps_remote.MAPS_SEATS:
            ephemeral_ambient = maps_remote.shared_point_context(shared_point, shared_until)
    persist_turn_flag = (not forced_palette()) and (not ephemeral)
    try:
        text = fn(
            persona,
            ask,
            pool=pool,
            cfg=cfg,
            console=console,
            hire=seat.hire,
            drain=False,
            ambient_context=ephemeral_ambient,
            seat_role=getattr(seat, "role", "") or "",
            cancelled=stop,
            persist=persist_turn_flag,           # a narrow or shared-point run is never the seat's memory
            local_only=True,
            auto_pull=False,
            on_agent=_seat_on_agent,
            chat_backend=chat_backend,
            xai_clients=xai_clients,
            **({"lean": forced_palette()} if forced_palette() else {}),
        )
    except Exception as e:
        if report is not None:
            report["class"], report["retry_after"] = failure_class_of(e)
        result = _result(
            ticket, status="error", node=node, reason=f"{type(e).__name__}: {e}",
        )
        return _complete(result)
    goes = 0
    while (announces_more(text) or inbox) and goes < CONTINUE_MAX and not stop():
        goes += 1
        ask = continue_ask(ticket.task)
        if inbox:
            # asks that came in after the run's last tool step: one more pass
            notes = [str(n).strip() for n in inbox if str(n).strip()]
            inbox.clear()
            ask = "The owner added while you worked:\n" + "\n".join(f"- {n}" for n in notes) + "\n\n" + ask
        try:
            text = fn(persona, ask, pool=pool, cfg=cfg, console=console, hire=seat.hire,
                      drain=False, ambient_context="", seat_role=getattr(seat, "role", "") or "",
                      cancelled=stop, persist=persist_turn_flag, local_only=True, auto_pull=False,
                      on_agent=_seat_on_agent, chat_backend=chat_backend, xai_clients=xai_clients,
                      **({"lean": forced_palette()} if forced_palette() else {}))
        except Exception as e:
            if report is not None:
                report["class"], report["retry_after"] = failure_class_of(e)
            return _complete(_result(ticket, status="error", node=node, reason=f"{type(e).__name__}: {e}"))
    if report is not None:
        report["reply"] = text or ""
    tape_out = "" if ephemeral else _tape_text(console, text or "")
    if not stop() and announces_more(text):
        last = " ".join((text or "").split())[-200:]
        return _complete(_result(
            ticket, status="error", node=node, text=tape_out,
            reason=f"stopped before finishing, after {goes + 1} tries: {last}", proposals=proposals,
            brain=_receipt_brain()))
    braked = (text or "").startswith(BRAKE_STOP)
    if stop() or braked or (text or "").startswith("(turn cancelled"):
        # a stop is never the seat's answer: the kernel's line stays on the tape, and the run is
        # filed as stopped, so a reader of its status (a durable job's step, the radio) waits or
        # skips, and does not carry the line on as the reply
        result = _result(
            ticket, status="cancelled", node=node,
            reason="stopped: the house was flipped to paranoid" if braked else "cancelled",
            text=tape_out,
        )
        return _complete(result)
    result = _result(
        ticket, status="done", node=node, text=tape_out,
        proposals=proposals, brain=_receipt_brain(),
    )
    return _complete(result)


def _clients(cfg, backend):
    if backend is not None:
        return SimpleNamespace(label=getattr(backend, "label", "gig"), chat=None, xai=None)
    try:
        from xlii.pool import ClientPool

        return ClientPool.from_config(cfg).primary()
    except Exception:
        return SimpleNamespace(label="none", chat=None, xai=None)


def count_open_house_jobs(board: JobBoard) -> int:
    """Open + claimed ``kind=house`` tickets (the ``max_open_house_jobs`` cap)."""
    n = 0
    for ticket in (*board.list_open(), *board.list_claimed()):
        if ticket.kind == KIND_HOUSE:
            n += 1
    return n


def posting_jid_is_muc_owner(cfg: Any) -> bool:
    """Fail closed. Mojo does not open a new XMPP session to probe affiliation."""
    return False


def maybe_publish_house_ad(
    cfg: Any,
    ticket: Ticket,
    *,
    is_owner: Optional[bool] = None,
    publish: Optional[Callable] = None,
) -> bool:
    """``publish_ad`` iff ``jobs.muc`` is set and the posting JID is MUC owner."""
    from xlii.farm import job_muc_room

    if not job_muc_room(cfg):
        return False
    owner = posting_jid_is_muc_owner(cfg) if is_owner is None else bool(is_owner)
    if not owner:
        return False
    fn = publish
    if fn is None:
        from xlii.farm_xmpp import publish_ad

        fn = publish_ad
    fn(cfg, ticket)
    return True


# A narrow palette for this process's seat turns (proposals/radio.md R4): set
# by ``xlii seat run --palette <name>`` before the ticket runs, copied onto the
# seat's session by bind_seat_agent, and the agent then offers exactly that
# palette — it only ever narrows. One process, one ticket.
NARROW_PALETTES = ("radio", "interlude")
_forced_palette = ""


def force_palette(name: str) -> None:
    global _forced_palette
    name = str(name or "").strip()
    if name and name not in NARROW_PALETTES:
        raise ValueError(f"--palette is one of {', '.join(NARROW_PALETTES)}")
    _forced_palette = name


def forced_palette() -> str:
    return _forced_palette


NARROW_STEPS = 6                     # a narrow run's tool rounds, at most (find, queue, answer)


def narrow_palette_prompt(name: str, seat: str = "") -> str:
    """The whole system prompt of a narrow run: who, which hands, how to answer."""
    if name == "radio":
        return (f"You are {seat or 'dj'}, the house DJ, answering the radio's request line from a listener's "
                "phone. Your only hands are radio_find, radio_play, radio_queue, radio_next and radio_now. "
                "'Put on X', 'play X', 'switch to X' is radio_play (it REPLACES what is on); only 'add X' or "
                "'after this' is radio_queue. Do what the request asks with them, then answer in ONE short line the listener reads on the page: what "
                "you put on, or that the library has nothing by that name, or what the radio refused. Say "
                "something is playing only when radio_play or radio_queue answered that it is. "
                "No other talk, no questions back.")
    if name == "interlude":
        return (f"You are {seat or 'dj'}, a natural late-night personal radio host speaking a short live break "
                "between two songs. Your only tool is interlude_lookup (read-only musicbrainz, wikipedia, lrclib, "
                "open-meteo, archive-audio — at most 2 quick calls). Never invent trivia facts. Speak naturally "
                "in plain conversational prose matching the requested word count and angle, with no markdown, "
                "no bullet points, no stage directions, and no quotes around the reply.")
    raise ValueError(f"no narrow palette {name!r}")


def narrow_palette_schemas(name: str) -> list[dict]:
    """The whole palette a narrow run offers, by name."""
    from xlii.tool_schemas import interlude_tool_schemas, radio_line_tool_schemas

    if name == "radio":
        return radio_line_tool_schemas()
    if name == "interlude":
        return interlude_tool_schemas()
    raise ValueError(f"no narrow palette {name!r}")


def post_house_seat(
    name: str,
    task: str,
    cfg: Any,
    *,
    registry: Any = None,
    session_project: Optional[Path] = None,
    cancelled: Optional[Callable[[], bool]] = None,
    board: Optional[JobBoard] = None,
    oneshot: Optional[Callable] = None,
    worker_factory: Optional[Callable] = None,
    wait: bool = True,
    context: str = "",
    budget: Any = None,
    is_owner: Optional[bool] = None,
    publish: Optional[Callable] = None,
    pool: Any = None,
    xai_clients: Any = None,
    report: Optional[dict] = None,
    asked_by: str = "",
    before_post: Optional[Callable[[Ticket], None]] = None,
    join_running: bool = False,
    on_tool: Optional[Callable[[str], None]] = None,
    on_done: Optional[Callable[[Ticket, Any], None]] = None,
    shared_point: Optional[tuple[float, float]] = None,
    shared_until: Optional[float] = None,
) -> tuple[Ticket, Any]:
    """Post a house ticket (job=explore) and dispatch or run it.

    ``assign_seat`` / ``/seat run`` share this — they never call a second runner.
    ``assign_seat`` always passes a registry (or ``wait=False``) so the tool
    handler never blocks on the seat pass. *before_post* sees the made ticket
    before it reaches the board (assign_seat asks the owner for a spend grant
    bound to its id there); raising from it posts nothing. *on_done* hears the
    ticket and its result once the run has completed on the board, whatever
    its status (assign_seat carries the reply home there — reply_home.py).
    """
    roster = load_roster()
    seat = roster.seats.get(name)
    if seat is None:
        return _post_lend_ask(name, task, cfg, board=board, context=context, budget=budget,
                              is_owner=is_owner, publish=publish, asked_by=asked_by, before_post=before_post)
    if join_running:
        running = note_running_seat(name, task)
        if running:
            board = board or JobBoard(job_board_root(cfg))
            found = board.get(running)
            if found is not None:
                return found[1], NOTED
    try:
        ticket = Ticket.make(
            kind=KIND_HOUSE,
            job="explore",
            task=task,
            context=context or "",
            assignee=name,
            cap_snap=seat.cap,
            traffic="work",
            borrowed=False,
            budget=budget,
            asked_by=asked_by,
        )
    except JobError as e:
        raise SeatRunError(str(e)) from e
    ephemeral = shared_point is not None
    if ephemeral:
        from xlii import maps_remote

        if name not in maps_remote.MAPS_SEATS:
            raise SeatRunError("shared_point is only valid for maps seats")
    if before_post is not None:
        before_post(ticket)
    board = board or JobBoard(job_board_root(cfg))
    if not ephemeral:
        board.ensure()
        board.post(ticket)
        try:
            maybe_publish_house_ad(
                cfg, ticket, is_owner=is_owner, publish=publish,
            )
        except Exception:
            pass  # the house ad is a broadcast on top of the local board; the ticket is already posted

    box: list[str] = []

    def _fn():
        def _cancelled() -> bool:
            if cancelled is not None and cancelled():
                return True
            if registry is None or not box:
                return False
            job = registry.get(box[0])
            return bool(job is not None and getattr(job, "cancel_requested", False))

        def _on_tool(name: str) -> None:
            if registry is not None and box:
                registry.note_tool(box[0], name)
            if on_tool is not None:
                on_tool(name)

        result = run_seat_ticket(
            ticket, cfg,
            cancelled=_cancelled,
            session_project=session_project,
            oneshot=oneshot,
            worker_factory=worker_factory,
            board=board,
            pool=pool,
            xai_clients=xai_clients,
            on_tool=_on_tool,
            registry=registry,
            report=report,
            shared_point=shared_point,
            shared_until=shared_until,
            ephemeral=ephemeral,
        )
        if on_done is not None:
            try:
                on_done(ticket, result)
            except Exception:  # noqa: BLE001 — the ticket is complete on the board; the hook is the caller's courtesy
                pass
        return result

    if registry is not None:
        # cancelled while still queued, _fn never runs: the ticket's spend grant
        # closes here instead (security audit 2026-11 rank 14)
        job_id = registry.dispatch("house", name, _fn, detail=ticket.id,
                                   on_cancel=lambda: _close_grant(ticket))
        box.append(job_id)
        return ticket, job_id
    return ticket, _fn() if wait else ticket


LEND_ASK = "lend ask"


def _post_lend_ask(name: str, task: str, cfg: Any, *, board: Optional[JobBoard], context: str, budget: Any,
                   is_owner: Optional[bool], publish: Optional[Callable], asked_by: str,
                   before_post: Optional[Callable[[Ticket], None]]) -> tuple[Ticket, Any]:
    """A seat that is not on this machine but another of the house's machines
    lends it (seat-jids S3b): the ask goes to the job room as a lend ask
    (``lend: true``) for that machine to claim, and runs nothing here."""
    from xlii.farm_xmpp import room_seat_holder

    root = board.root if board is not None else job_board_root(cfg)
    holder = room_seat_holder(root, name)
    if not holder:
        raise RosterError(f"no seat {name!r}")
    try:
        ticket = Ticket.make(kind=KIND_HOUSE, job="explore", task=task, context=context or "", assignee=name,
                             cap_snap="worker", traffic="work", borrowed=False, budget=budget, asked_by=asked_by,
                             lend=True)
    except JobError as e:
        raise SeatRunError(str(e)) from e
    if before_post is not None:
        before_post(ticket)
    board = board or JobBoard(root)
    board.ensure()
    board.post(ticket)
    if not maybe_publish_house_ad(cfg, ticket, is_owner=is_owner, publish=publish):
        board.discard(ticket.id)
        raise SeatRunError(f"{name} is lent from {holder}, and only the job room's owner can post a lend ask "
                           "there (jobs.muc, this machine as the room's owner)")
    return ticket, LEND_ASK


def run_seat_json(
    name: str,
    task: str,
    cfg: Any,
    *,
    session_project: Optional[Path] = None,
    oneshot: Optional[Callable] = None,
    board: Optional[JobBoard] = None,
    shared_point: Optional[tuple[float, float]] = None,
    shared_until: Optional[float] = None,
) -> dict:
    """``xlii seat run <name> --json``: run the house ticket now and answer one
    JSON object — ``status`` (the ticket's: done, error, cancelled, skipped),
    ``ticket``, ``reply`` (the seat's final words, without the turn's tape),
    ``reason``, and on a failure that names its class, ``class`` (``auth``
    when the seat's brain has no key here, or a provider's quota / throttle)
    and ``retry_after``. A durable job's seat step reads this (J5); a
    cancelled run (the house went DARK) is ``transient``."""
    report: dict = {}

    def _trail(tool: str) -> None:
        # the run's trail on stderr, one ``tool <name>`` line each: a caller that
        # gives up (the radio's request line) can say where the seat got to;
        # stdout stays the one JSON line
        try:
            print(f"tool {tool}", file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001 — a closed stderr never stops the run
            pass

    try:
        ticket, result = post_house_seat(name, task, cfg, session_project=session_project,
                                         oneshot=oneshot, board=board, report=report, on_tool=_trail,
                                         shared_point=shared_point, shared_until=shared_until)
    except (RosterError, SeatRunError, ValueError) as e:
        return {"status": "error", "ticket": "", "reply": "", "reason": str(e), "class": ""}
    status = str(getattr(result, "status", "") or "error")
    out = {"status": status, "ticket": "" if shared_point is not None else ticket.id,
           "reply": str(report.get("reply") or "") if status == "done" else "",
           "reason": str(getattr(result, "reason", "") or ""), "class": str(report.get("class") or "")}
    if status == "cancelled" and not out["class"]:
        out["class"] = "transient"
    if out["class"] == "auth" and status != "done":
        out["reason"] = (f"{out['reason']} — the seat's brain has no key here; under the runner's "
                         "service the vault may not open: see `xlii job runner status`").strip(" —")
    if report.get("retry_after") is not None:
        out["retry_after"] = report["retry_after"]
    if out["class"] and status != "done":
        # this attempt will be tried again: its ticket leaves no trace on the
        # board (a 24h auth wait would otherwise leave one a try, J5 review M5)
        try:
            (board or JobBoard(job_board_root(cfg))).discard(ticket.id)
        except Exception:  # noqa: BLE001 — a ticket left behind is clutter, never a failure
            pass
    return out
