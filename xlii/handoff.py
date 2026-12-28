"""The handoff — run a system agent on a question Mojo passed it, inline.

One mechanism for the reflex (xlii.reflex) to call: the seat starts from a
preloaded brief (``handoff_framing``) so its lens is focused before it reads
the question, runs with its own palette/desk (the same binding a house
ticket uses), and may refuse with ``hand_back`` when the reflex grabbed
something that isn't its lane — then the turn falls to Mojo (stage 2) with
the seat's one-line note. A reflex can never keep a turn it shouldn't have.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

from xlii.tool_context import ToolContext, ToolResult

HAND_BACK_PREFIX = "hand_back:"


def bind_seat_agent(agent: Any, seat: Any, workplace: Any) -> None:
    """Stamp a seat's desk + palette flags onto a transient agent — THE
    binding shared by house tickets and handoffs."""
    agent.project = workplace
    agent.lab_project = workplace
    sess = getattr(agent, "session", None)
    if sess is None:
        return
    sess.lab_project = workplace
    sess.seat_star = True
    sess.hire = seat.hire
    sess.seat_name = seat.name
    sess.seat_borrowed = False
    sess.conductor = bool(getattr(seat, "conductor", False))
    sess.seat_plugins = bool(getattr(seat, "plugins", False))
    sess.seat_images = bool(getattr(seat, "images", False))
    sess.seat_packauthor = bool(getattr(seat, "packauthor", False))
    sess.seat_seatbuilder = bool(getattr(seat, "seatbuilder", False))
    sess.seat_doctor = bool(getattr(seat, "doctor", False))
    sess.seat_selfdesk = bool(getattr(seat, "selfdesk", False))
    sess.seat_agent_desk = bool(getattr(seat, "agent_desk", False))
    sess.seat_live = bool(getattr(seat, "live", False))
    sess.seat_reads_documents = bool(getattr(seat, "reads_documents", False))
    sess.seat_traffic = bool(getattr(seat, "traffic", False))
    sess.seat_loadout_only = bool(getattr(seat, "loadout_only", False))
    from xlii.seat_run import forced_palette

    sess.seat_palette = forced_palette()       # a narrow run (seat run --palette): exactly that palette


@dataclass
class HandoffResult:
    seat: str
    text: str = ""
    handed_back: Optional[str] = None   # the seat's reason, when it refused
    error: str = ""                     # the handoff couldn't run → stage 2

    @property
    def answered(self) -> bool:
        return self.handed_back is None and not self.error


CAP_SENTINEL_PREFIX = "(stopped: hit "


def capped_only(text: str) -> bool:
    """True when a reply is nothing but the tool-cap sentinel."""
    t = (text or "").strip()
    return t.startswith(CAP_SENTINEL_PREFIX) and "\n" not in t


def handoff_marker(reflex: Any) -> str:
    """The one dim line the owner sees: who took it and why."""
    return f"→ {reflex.seat} · {reflex.label}"


def run_handoff(
    reflex: Any,
    question: str,
    *,
    cfg: Any,
    console: Any,
    pool: Any = None,
    xai_clients: Any = None,
    session_project: Any = None,
    cancelled: Optional[Callable[[], bool]] = None,
    emit_door: Optional[Callable[[dict], None]] = None,
    oneshot: Optional[Callable] = None,
    thread: "list[tuple[str, str]] | tuple" = (),
) -> HandoffResult:
    """Run *reflex.seat* on *question* now. Never raises — any failure comes
    back as ``error`` so the caller falls through to Mojo."""
    from xlii.reflex import handoff_framing

    try:
        from xlii.persona import Persona
        from xlii.roster import load_roster
        from xlii.seat_run import resolve_seat_larynx, resolve_seat_workplace

        seat = load_roster().seats.get(reflex.seat)
        if seat is None:
            return HandoffResult(seat=reflex.seat, error="not on the roster")
        ticket = SimpleNamespace(borrowed=False, kind="house")
        workplace = resolve_seat_workplace(
            ticket, seat, cfg,
            session_project=getattr(session_project, "project_root", session_project),
        )
        persona = Persona(seat.persona or seat.name)
        fn = oneshot
        backend = None
        if fn is None:
            from xlii.cmds.sessions.ask import run_persona_oneshot as fn

            pool, backend, xai_clients = resolve_seat_larynx(
                cfg, seat, pool=pool, xai_clients=xai_clients,
            )
    except Exception as e:  # noqa: BLE001 — a failed handoff is stage 2, not a crash
        return HandoffResult(seat=reflex.seat, error=f"{type(e).__name__}: {e}")

    caught: list[str] = []

    def _doors(payload: dict) -> None:
        action = str((payload or {}).get("action") or "")
        if action.startswith(HAND_BACK_PREFIX):
            caught.append(action[len(HAND_BACK_PREFIX):].strip() or "not my lane")
            return
        if callable(emit_door):     # stork's prefill still reaches the input
            emit_door(payload)
            return
        # no surface behind this door (the REPL / TUI front door): a proposal or
        # a prefill would be dropped on the floor, and the tool would tell the
        # owner to approve a row that does not exist — refuse it instead, so the
        # tool hands the line to the owner (instruments P4.2 review)
        raise RuntimeError("no door on this surface")

    def _on_agent(agent: Any) -> None:
        bind_seat_agent(agent, seat, workplace)
        sess = getattr(agent, "session", None)
        if sess is not None:
            sess.reflex_handoff = True      # advertises hand_back
            sess.emit_door = _doors

    try:
        text = fn(
            persona,
            handoff_framing(reflex, question, thread),
            pool=pool,
            cfg=cfg,
            console=console,
            hire=seat.hire,
            drain=False,
            ambient_context="",
            seat_role=getattr(seat, "role", "") or "",
            cancelled=cancelled,
            persist=True,
            local_only=True,
            auto_pull=False,
            on_agent=_on_agent,
            chat_backend=backend,
            xai_clients=xai_clients,
        )
    except Exception as e:  # noqa: BLE001
        return HandoffResult(seat=reflex.seat, error=f"{type(e).__name__}: {e}")
    if caught:
        return HandoffResult(seat=reflex.seat, text=text or "", handed_back=caught[0])
    if capped_only(text):
        # It ran out of tool steps before saying anything: that is not an
        # answer, and the owner should not read a config hint as one. Mojo
        # gets the turn with the reason (2026-09-27, the blind stork handoff).
        return HandoffResult(seat=reflex.seat, text=text or "",
                             handed_back="ran out of tool steps before answering")
    return HandoffResult(seat=reflex.seat, text=text or "")


def handed_back_note(result: HandoffResult) -> str:
    """What Mojo is told when a system agent returned the question."""
    return (f"[{result.seat} was handed this by the reflex and handed it back: "
            f"{result.handed_back}. It is yours — answer it normally.]")


def log_reflex(reflex: Any, outcome: str) -> None:
    """Append one line per reflex decision — the data that tunes the bar."""
    try:
        import json
        import time

        from xlii.config import global_config_dir

        path = global_config_dir() / "reflex.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "t": round(time.time(), 1), "lane": reflex.lane,
                "seat": reflex.seat, "why": reflex.why, "outcome": outcome,
            }) + "\n")
    except Exception:
        pass  # the log is advisory; a turn never fails on it


# --- hand_back: the seat's release valve ----------------------------------- #

def t_hand_back(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Refuse a handed-off question that isn't this seat's lane."""
    reason = " ".join(str(args.get("reason") or "").split()) or "not my lane"
    emit = getattr(ctx, "emit_door", None)
    if callable(emit):
        try:
            emit({"action": f"{HAND_BACK_PREFIX}{reason}"})
        except Exception:
            pass  # the door is a courtesy to the face; a dead emitter must not fail the hand-back
    return ToolResult(
        "handed back to Mojo. Stop now — reply with one short line, no answer."
    )


# --- the front door: stage 1 wrapped around Mojo's turn -------------------- #

def _quiet_console() -> Any:
    from xlii.shell_toolkit import capturing_console

    con = capturing_console()
    con.supports_live = False
    return con


def owner_desk(agent: Any) -> Any:
    """The desk the owner is on (not Mojo's island)."""
    return (getattr(agent, "lab_project", None)
            or getattr(getattr(agent, "session", None), "lab_project", None))


def desk_is_project(desk: Any) -> bool:
    """True for a real project desk; Home/scratch and persona islands are not."""
    if desk is None:
        return False
    try:
        from xlii.persona import persona_id_from_project_name
        from xlii.project_paths import is_home_desk_project

        if is_home_desk_project(desk):
            return False
        if persona_id_from_project_name(getattr(desk, "name", "") or ""):
            return False
    except Exception:
        return False
    return True


def _house_dark() -> bool:
    try:
        from xlii.power import house_is_dark

        return bool(house_is_dark())
    except Exception:
        return False


def reflex_eligible(agent: Any) -> bool:
    """Only Mojo's plain talk turn has a front door — never a seat room, a
    howto/plan/controller mode, or a loop — and never while the house is
    DARK (seats can't run; announcing a handoff that must fail is noise)."""
    if _house_dark():
        return False
    sess = getattr(agent, "session", None)
    if sess is None or not getattr(sess, "conversational", False):
        return False
    if getattr(sess, "seat_room", "") or getattr(sess, "howto_mode", False):
        return False
    if getattr(sess, "seat_star", False):
        return False
    if getattr(agent, "active_mode", None) is not None:
        return False
    try:
        from xlii.roster import load_roster
        from xlii.stock_seats import is_core_seat

        return any(is_core_seat(n) for n in load_roster().seats)
    except Exception:
        return False


# A follow-up belongs to its thread only while the thread is warm: the guard
# is for "still broken" a minute later, not for every question all session.
MID_THREAD_SECONDS = 300


def front_door_seat(holder: Any, attr: str = "_reflex_last") -> str:
    """The seat that answered the last front-door turn, or "" when Mojo did."""
    try:
        kind = getattr(holder, attr, None)[0]
    except Exception:
        return ""
    return kind.split(":", 1)[1] if str(kind).startswith("handoff:") else ""


def mark_turn(holder: Any, attr: str, kind: str) -> None:
    """Record who owned the last front-door turn ("mojo" | "handoff:<seat>")."""
    import time

    try:
        setattr(holder, attr, (kind, time.monotonic()))
    except Exception:
        pass  # a read-only holder (a frozen state double) keeps no mark; the reflex still runs


def is_mid_thread(holder: Any, attr: str) -> bool:
    """True when the previous front-door turn was Mojo's and still warm."""
    import time

    last = getattr(holder, attr, None)
    if not isinstance(last, tuple) or len(last) != 2:
        return False
    kind, at = last
    return kind == "mojo" and (time.monotonic() - at) < MID_THREAD_SECONDS


def thread_from_history(history: Any) -> list[tuple[str, str]]:
    """``(owner, mojo)`` pairs from an agent's history, oldest first — plain
    text turns only (tool calls and results are not the conversation)."""
    from xlii.reflex import THREAD_TURNS

    pairs: list[tuple[str, str]] = []
    pending = ""
    for msg in history or []:
        if not isinstance(msg, dict) or not isinstance(msg.get("content"), str):
            continue
        role, text = msg.get("role"), msg["content"].strip()
        if role == "user" and text:
            pending = text
        elif role == "assistant" and text and pending:
            pairs.append((pending, text))
            pending = ""
    return pairs[-THREAD_TURNS:]


def thread_from_turns(turns_dir: Any) -> list[tuple[str, str]]:
    """``(owner, mojo)`` pairs from a persona's last persisted turns."""
    from xlii.reflex import THREAD_TURNS
    from xlii.transcript import load_recent_turns

    try:
        return [(t.user, t.assistant)
                for t in load_recent_turns(Path(turns_dir), THREAD_TURNS)]
    except Exception:
        return []   # no readable tape: the seat gets the bare question, as before


def known_commands() -> list[str]:
    try:
        from xlii.commands import iter_repl_commands

        out: list[str] = []
        for c in iter_repl_commands():
            out.append(c.name)
            out.extend(getattr(c, "aliases", None) or [])
        return out
    except Exception:
        return []


def classify_front_door(state: Any, prompt: str) -> Any:
    """The stage-1 decision for this surface, or None."""
    from xlii.reflex import classify

    agent = getattr(state, "agent", None)
    if agent is None or not reflex_eligible(agent):
        return None
    return classify(
        prompt,
        on_project=desk_is_project(owner_desk(agent)),
        mid_thread=is_mid_thread(state, "reflex_last"),
        known_commands=known_commands(),
        cfg=getattr(state, "cfg", None),
    )


def front_door_run_turn(state: Any, run_turn: Callable) -> Callable:
    """Wrap Mojo's ``run_turn`` with the reflex (the REPL/TUI spine calls this
    from ``drive_turn``). A hit runs the system agent, appends the exchange to
    Mojo's history (so persistence and Mojo's next turn both see it) and
    returns its answer as the reply; a hand-back or failure falls through to
    Mojo with a note."""

    def _wrapped(prompt: str, *rest: Any):
        reflex = classify_front_door(state, prompt)
        if reflex is None:
            mark_turn(state, "reflex_last", "mojo")
            return run_turn(prompt, *rest)
        agent = state.agent
        console = getattr(state, "console", None)
        marker = handoff_marker(reflex)
        try:
            console.print(f"[dim]{marker} …[/dim]")
        except Exception:
            pass  # no console (headless) — the marker line is decoration, not the turn
        mid = is_mid_thread(state, "reflex_last")
        res = run_handoff(
            reflex, prompt,
            thread=thread_from_history(getattr(agent, "history", None)) if mid else (),
            cfg=getattr(state, "cfg", None) or getattr(agent, "cfg", None),
            console=_quiet_console(),
            pool=getattr(state, "pool", None) or getattr(agent, "pool", None),
            xai_clients=getattr(agent, "xai_clients", None),
            session_project=owner_desk(agent),
            emit_door=getattr(getattr(agent, "session", None), "emit_door", None),
        )
        if not res.answered:
            log_reflex(reflex, "handed_back" if res.handed_back else "error")
            if res.handed_back:
                # Mojo now owns this thread. An ERROR (dark, missing key…)
                # says nothing about the thread — leave it, or a retry of the
                # same question reads as a mid-thread follow-up and never
                # reaches the reflex (2026-09-23 live-fire).
                mark_turn(state, "reflex_last", "mojo")
            note = handed_back_note(res) if res.handed_back else ""
            try:
                console.print(f"[dim]{reflex.seat} "
                              + (f"handed it back: {res.handed_back}" if res.handed_back
                                 else f"couldn't take it ({res.error})")
                              + " — Mojo has it[/dim]")
            except Exception:
                pass  # no console (headless) — the hand-back note is decoration, not the turn
            return run_turn(f"{prompt}\n\n{note}" if note else prompt, *rest)
        log_reflex(reflex, "answered")
        mark_turn(state, "reflex_last", f"handoff:{reflex.seat}")
        reply = f"{marker}\n\n{res.text.strip()}"
        agent.history.append({"role": "user", "content": prompt})
        agent.history.append({"role": "assistant", "content": reply})
        return reply, set(), None

    return _wrapped


def persist_front_door_turn(persona: Any, prompt: str, reply: str, desk: Any) -> None:
    """Record a handed-off turn in Mojo's memory (and the desk's tape) so the
    thread stays coherent — the face's Mojo turn would have done the same."""
    try:
        from xlii.config import ProjectConfig
        from xlii.profile import chat_profile

        project = ProjectConfig.load(persona.project_root)
        if project is not None:
            chat_profile(persona, project).memory.persist(
                [{"role": "user", "content": prompt},
                 {"role": "assistant", "content": reply}], prompt, set())
    except Exception:
        pass  # memory persistence is best-effort; the reply already reached the owner
    try:
        from xlii.cmds.sessions.ask import _persist_desk_turn

        _persist_desk_turn(desk, prompt, reply)
    except Exception:
        pass  # the desk tape write is best-effort; the reply already reached the owner


def _turn_cancel_check(server: Any) -> Any:
    """The cancel check of the turn this handoff runs in: a face seat turn's
    own when the server keeps one per seat, else the face's."""
    own = getattr(server, "turn_cancel_check", None)
    if callable(own):
        return own()
    return getattr(getattr(server, "_turn_cancelled", None), "is_set", None)


def _turn_door(server: Any) -> Any:
    """The door of the turn this handoff runs in, bound to that turn so its
    lands and panels follow the seat that asked, not the one on screen."""
    door = getattr(server, "_emit_door", None)
    current = getattr(server, "_current_seat_turn", None)
    turn = current() if callable(current) and callable(door) else None
    if turn is None:
        return door
    return lambda payload: door(payload, turn=turn)


def face_front_door(server: Any, state: Any, persona: Any, prompt: str,
                    desk: Any) -> "tuple[Optional[str], str]":
    """Stage 1 on the face's Mojo turn. Returns ``(reply, note)``: a reply
    when a system agent answered (Mojo's turn is skipped), else ``None`` plus
    a note for Mojo's ambient when the agent handed it back."""
    from xlii.reflex import classify

    if _house_dark():
        return None, ""
    try:
        from xlii.roster import load_roster
        from xlii.stock_seats import is_core_seat

        if not any(is_core_seat(n) for n in load_roster().seats):
            return None, ""
    except Exception:
        return None, ""
    mid = is_mid_thread(server, "_reflex_last")
    reflex = classify(
        prompt,
        on_project=desk_is_project(desk),
        mid_thread=mid,
        known_commands=known_commands(),
        cfg=getattr(getattr(server, "state", None), "cfg", None),
    )
    if reflex is None:
        mark_turn(server, "_reflex_last", "mojo")
        return None, ""
    marker = handoff_marker(reflex)
    try:
        server.send({"type": "meta_message", "text": f"{marker} …", "level": "info"})
    except Exception:
        pass  # a closed socket cannot show the marker; the handoff proceeds regardless
    turns_dir = getattr(persona, "turns_dir", None)
    res = run_handoff(
        reflex, prompt,
        thread=thread_from_turns(turns_dir) if mid and turns_dir else (),
        cfg=getattr(state, "cfg", None),
        console=_quiet_console(),
        pool=getattr(state, "pool", None),
        xai_clients=getattr(getattr(state, "agent", None), "xai_clients", None),
        session_project=desk,
        cancelled=_turn_cancel_check(server),
        emit_door=_turn_door(server),
    )
    if not res.answered:
        log_reflex(reflex, "handed_back" if res.handed_back else "error")
        if res.handed_back:
            mark_turn(server, "_reflex_last", "mojo")   # an error leaves it alone
        return None, handed_back_note(res) if res.handed_back else ""
    log_reflex(reflex, "answered")
    mark_turn(server, "_reflex_last", f"handoff:{reflex.seat}")
    reply = f"{marker}\n\n{res.text.strip()}"
    persist_front_door_turn(persona, prompt, reply, desk)
    return reply, ""
