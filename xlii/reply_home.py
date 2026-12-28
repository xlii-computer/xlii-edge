"""A seat's reply comes home (proposals/mojo-knows-its-house.md K0).

Owner, 2026-11-30: "bring it back and not judge unless i tell it too. but it
should still know what the other agent said."

``assign_seat`` posts a ticket and returns its id. The seat's answer landed on
the board and on the tape; the persona that asked never had it. Four tickets
on 2026-11-29 ended with Mojo saying "ask and I'll pull the job" and citing
one it had not read.

When a ticket a persona's own turn posted completes, :func:`carry_home` writes
the result into that persona's turn store as one turn:

* the user side is a line code wrote, never the owner's words:
  ``[doctor replied · <ticket>] asked: "<the task>"``;
* the assistant side is a lead in the persona's own voice and then the seat's
  reply, word for word, capped as ``job_result``'s short form is
  (:data:`REPLY_HOME_CHARS`) with the board path to the rest. A ticket that
  did not finish comes home the same way, with its status and reason. A seat
  that reads documents or carries traffic keeps its fence.

The turn carries a ``## harness`` line (:data:`CARRIED`), so it is written
once per ticket and a replayed tape shows it under the seat's own name.

Plain code: no model turn is spent, so nothing judges the reply on the way.
The persona's next turn has it — a talk thread folds in the turns its store
gained elsewhere (talk_thread.py), and a fresh one-shot seeds from the same
files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

__all__ = [
    "CARRIED",
    "REPLY_HOME_CHARS",
    "already_home",
    "carried_pair",
    "carry_home",
    "persona_turns_dir",
    "seat_reply",
    "tape_row",
]

CARRIED = "seat reply carried"      # the harness line: "<CARRIED>: <seat> <ticket> <status>"
REPLY_HOME_CHARS = 2000             # job_result's short form (JOB_RESULT_DEFAULT_CHARS)
ASK_CHARS = 160                     # the task, on the line that says which ask this answers
_RECENT = 60                        # turn files read to see whether a ticket is home already


def seat_reply(result: Any) -> str:
    """The seat's own words from a result: the reply after the captured turn."""
    from xlii.addressing.builtins.jobs import split_trace

    return split_trace(str(getattr(result, "text", "") or ""))[1]


def _one_line(text: str, cap: int) -> str:
    line = " ".join((text or "").split())
    return (line[:cap] + "…") if len(line) > cap else line


def _harness_line(seat: str, ticket_id: str, status: str) -> str:
    return f"{CARRIED}: {seat} {ticket_id} {status}"


def carried_pair(ticket: Any, result: Any, *, path: Any = None,
                 cap: int = REPLY_HOME_CHARS, where: str = "board") -> tuple[str, str]:
    """``(user, assistant)`` for the turn that brings *result* home."""
    from xlii.tool_handlers.seats import fence_document_reply

    seat = str(getattr(ticket, "assignee", "") or "seat")
    tid = str(getattr(ticket, "id", "") or "")
    status = str(getattr(result, "status", "") or "")
    done = status == "done"
    reason = _one_line(str(getattr(result, "reason", "") or ""), 400)
    reply = seat_reply(result)
    omitted = max(0, len(reply) - cap)
    if omitted:
        reply = reply[:cap]
    reply = fence_document_reply(seat, reply)
    ask = _one_line(str(getattr(ticket, "task", "") or ""), ASK_CHARS)
    head = f"[{seat} replied · {tid}]" if done else f"[{seat} did not finish · {tid} · {status}]"
    user = f'{head} asked: "{ask}"' if ask else head
    if done:
        lead = f"(I handed this to @{seat}. Their reply, word for word:)"
    else:
        lead = (f"(I handed this to @{seat}. It did not finish — {status}"
                + (f": {reason}" if reason else "") + ".)")
    parts = [lead]
    if reply:
        parts.append(reply)
    elif done:
        parts.append("(no text)")
    if done and reason:
        parts.append(f"({reason})")
    if omitted:
        tail = f"… ({omitted} chars omitted)"
        if path:
            tail += f"\n{where}: {path}"
        parts.append(tail)
    return user, "\n\n".join(parts)


def already_home(turns_dir: Any, ticket_id: str) -> bool:
    """Whether one of the store's recent turns already carries this ticket."""
    if turns_dir is None or not ticket_id:
        return False
    try:
        files = sorted(Path(turns_dir).glob("*.md"))[-_RECENT:]
    except OSError:
        return False
    for f in files:
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:600]
        except OSError:
            continue
        if f"- {CARRIED}: " in head and f" {ticket_id} " in head:
            return True
    return False


def carry_home(turns_dir: Any, ticket: Any, result: Any, *, path: Any = None,
               where: str = "board") -> Optional[Path]:
    """Write *result* into the asking persona's turn store, once per ticket.
    Returns the turn file, or None when there was nothing to write or it was
    home already. Never raises: the ticket is complete on the board either way."""
    if turns_dir is None or ticket is None or result is None:
        return None
    try:
        tid = str(getattr(ticket, "id", "") or "")
        if already_home(turns_dir, tid):
            return None
        from xlii.transcript import write_turn

        user, assistant = carried_pair(ticket, result, path=path, where=where)
        line = _harness_line(str(getattr(ticket, "assignee", "") or "seat"), tid,
                             str(getattr(result, "status", "") or ""))
        return write_turn(Path(turns_dir), user, assistant, harness=[line])
    except Exception:  # noqa: BLE001 — the reply is on the board and the tape; the next ask can still pull it
        return None


def persona_turns_dir(project: Any) -> Optional[Path]:
    """The turn store of the persona whose turn runs over *project*: a
    ``chat/<name>`` project's ``turns/``. None for any other project (a lab
    turn, a worker) — nothing is carried into a store that is not a persona's —
    and None on a guest's turn: what a guest asked and was told is no part of
    the owner's conversation (speak-easy #88)."""
    try:
        from xlii.child_env import guest_turn
        from xlii.persona import persona_id_from_project_name

        if guest_turn():
            return None
        if not persona_id_from_project_name(str(getattr(project, "name", "") or "")):
            return None
        root = getattr(project, "project_root", None)
        return (Path(root) / "turns") if root else None
    except Exception:  # noqa: BLE001 — no store found: nothing is carried
        return None


def tape_row(turn: Any) -> Optional[dict[str, str]]:
    """The tape row a carried turn replays as — the seat's reply under the
    seat's own name — or None for any other turn."""
    for line in getattr(turn, "harness", None) or ():
        if not str(line).startswith(f"{CARRIED}: "):
            continue
        seat = str(line)[len(CARRIED) + 2:].split(" ", 1)[0].strip()
        text = str(getattr(turn, "assistant", "") or "")
        lead, sep, body = text.partition("\n\n")
        return {"role": "assistant", "text": (body if sep else lead)[:8000], "who": seat or "seat"}
    return None
