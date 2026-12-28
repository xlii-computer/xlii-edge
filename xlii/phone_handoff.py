"""Mojo hands a seat an ask from the phone (speak-easy #35, #34;
proposals/mojo-knows-its-house.md K9).

The phone's chat with Mojo is answered by a one-shot ``xlii ask --persona``
the daemon starts per message. That turn has no sitting and so no seat runner,
and ``assign_seat`` used to refuse there ("this surface has no seat runner"):
every ask to have another seat do something, from the phone, went nowhere
(2026-11-23 dj, 2026-12-06 iris, 2026-12-13 scribe).

Now the daemon gives each such turn a hand-off spool (:data:`SPOOL_ENV`).
``assign_seat`` with no runner and a spool writes the ask there
(:func:`post`) and Mojo says at once that it handed the work on, and to whom.
When Mojo's turn has answered, the daemon takes the asks (:func:`take`) into
its own state and runs each seat in its own process, through the seat's own
address where it has one (:func:`deliver`). When the run ends, at once:

* **the whole answer, once, from the seat's own address**, in the seat's own
  chat, to the owner who gave the order (a seat with no address of its own
  answers through Mojo's chat);
* **one line in Mojo's chat**: done, or did not finish and why, and which
  seat has the answer (the owner, 2026-12-14: "yes, one line in mojo's
  chat"; ``[agent_fallback] handoff_echo = "whole"`` puts the whole answer
  there instead);
* **the whole answer into Mojo's memory**, silently (:func:`reply_home.carry_home`).

A refusal (the house dark, the seat's lane closed), a failure and a timeout
are answered in the same places: silence is the one outcome not allowed (the
owner: "I just dont want dropped, ill check on the ticket in 15 minute' type
things"). An ask the daemon held when it stopped is answered when it starts
again (:func:`leftovers`). Each ask is answered once in each place, only to
the address that gave it. The audit names the seat and the outcome, never
the ask or the answer.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

SPOOL_ENV = "XLII_HANDOFF_SPOOL"
STATE = "handoffs"                     # under the daemon's state dir: asks taken and not yet answered
TASK_MAX = 8000
ECHO_LINE = "line"
ECHO_WHOLE = "whole"
ECHOES = (ECHO_LINE, ECHO_WHOLE)
ASK_SHOWN = 80                         # characters of the ask in a line about it
PER_TURN = 3                           # hand-offs one turn may make (the owner, 2026-12-14: "yes")
PENDING = ".pending"                   # in a turn's spool: how many hand-offs the daemon holds now
WHOLE = "handoffs"                     # in the persona's project: answers too long for one memory turn


class NotSent(Exception):
    """A seat's own session did not send its answer: it would not encrypt to
    the owner's phone. :func:`deliver` then answers through Mojo's chat."""


def must_send(send: Callable[..., Any], seat: str, device: str = "") -> Callable[..., Any]:
    """*send* as :func:`deliver` takes a seat's own. The daemon's encrypted
    send drops a message that will not encrypt and raises nothing; it says
    false. A seat's store learns a phone only when that phone writes to the
    seat (``seat_mouths._house_vouches``), so with blind trust off an answer
    handed to a seat the phone never wrote to has no trusted device to be
    encrypted for. Here a dropped answer is a lost one, so it is an error,
    and the answer is said in Mojo's chat instead. *device* is the device
    that asked (:func:`take` keeps it): an answer sealed for another of the
    owner's devices and not for that one is lost to the phone that asked, so
    the send is held to it (the owner, 2026-12-14: counts as not sent)."""
    async def seat_send(mouth: Any, to: str, text: str) -> None:
        went = await (send(mouth, to, text, must_reach=device) if device else send(mouth, to, text))
        if not went:
            raise NotSent(f"{seat}'s own session did not send it")

    return seat_send


def with_spool(env: dict, folder: str) -> dict:
    """A turn's env, told where to leave a hand-off (only the phone's turn has one)."""
    return {**env, SPOOL_ENV: folder} if folder else env


def spool() -> Optional[Path]:
    """This turn's hand-off spool, when the daemon gave it one."""
    raw = (os.environ.get(SPOOL_ENV) or "").strip()
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_dir() else None


def _write(path: Path, rec: dict[str, Any]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
        f.flush()
        os.fsync(f.fileno())


def post(folder: Path, seat: str, task: str, *, context: str = "", turns_dir: Any = None,
         now: Optional[float] = None) -> dict[str, Any]:
    """Write one ask for the daemon to run when this turn has answered."""
    rec = {"id": "h" + secrets.token_hex(6), "seat": seat, "task": task[:TASK_MAX],
           "context": context[:TASK_MAX], "turns_dir": str(turns_dir or ""),
           "at": int(time.time() if now is None else now)}
    _write(folder / f"{rec['id']}.json", rec)
    return rec


def handed_line(seat: str, own_address: bool) -> str:
    """What ``assign_seat`` tells Mojo, so Mojo tells the owner at once."""
    where = f"in {seat}'s own chat, and a line here when it is done" if own_address else "here, when it is done"
    return (f"handed to {seat}: the daemon runs it as soon as this answer is sent, and {seat}'s answer comes to the "
            f"owner {where}. Tell the owner you handed it to {seat}; do not say you will check back.")


def _read(path: Path) -> Optional[dict[str, Any]]:
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or not str(rec.get("seat") or "") or not str(rec.get("task") or ""):
        return None
    return rec


def take(folder: Optional[Path], sender: str, state_dir: Path, device: str = "") -> list[dict[str, Any]]:
    """The asks a turn left, moved into the daemon's state with the address
    that gave them and the *device* that wrote ("" when it is not known). The
    spool itself is the turn's and goes with it."""
    out: list[dict[str, Any]] = []
    if folder is None:
        return out
    try:
        files = sorted(folder.glob("h*.json"))
    except OSError:
        return out
    keep = state_dir / STATE
    for path in files:
        rec = _read(path)
        if rec is None:
            continue
        rec["sender"] = sender
        rec["device"] = str(device or "")    # the daemon's word, never the turn's file's
        rec["holder"] = os.getpid()    # the daemon that runs it: another one never answers it as lost
        rec["taken"] = int(time.time())
        try:
            keep.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write(keep / path.name, rec)
        except OSError:
            pass                       # it still runs; only a restart would not find it
        try:
            path.unlink()              # taken once: a second look at the spool never runs it again
        except OSError:
            continue                   # not ours to take twice: left for nobody
        out.append(rec)
    return out


def leftovers(state_dir: Path) -> list[dict[str, Any]]:
    """Asks taken and never answered: the daemon stopped while a seat had them."""
    try:
        files = sorted((state_dir / STATE).glob("h*.json"))
    except OSError:
        return []
    return [r for r in (_read(p) for p in files) if r is not None and r.get("sender")]


def _alive(pid: Any) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError, TypeError, OverflowError):
        return False
    return True


def orphans(state_dir: Path, now: Optional[float] = None) -> list[dict[str, Any]]:
    """The held asks no daemon is answering: the one that took it has
    stopped, or it is older than any run may last. A second daemon on the same
    folder (the face's phone bridge beside the standalone daemon) leaves a
    living one's asks alone (review, speak-easy #35, point 6)."""
    from xlii.seat_mouths import SEAT_ASK_TIMEOUT_S

    t = time.time() if now is None else now
    out = []
    for rec in leftovers(state_dir):
        holder = rec.get("holder")
        stale = t - float(rec.get("taken") or rec.get("at") or 0) > SEAT_ASK_TIMEOUT_S + 300
        if holder in (None, "") or holder == os.getpid() or not _alive(holder) or stale:
            out.append(rec)
    return out


def done_with(state_dir: Path, rec: dict[str, Any]) -> None:
    try:
        (state_dir / STATE / f"{rec['id']}.json").unlink()
    except (OSError, KeyError):
        pass


def ask_of(rec: dict[str, Any]) -> str:
    task, context = str(rec.get("task") or ""), str(rec.get("context") or "")
    return f"{task}\n\n{context}" if context else task


def _shown(task: str) -> str:
    line = " ".join(task.split())
    return line if len(line) <= ASK_SHOWN else line[:ASK_SHOWN - 1] + "…"


def mojo_line(seat: str, ok: bool, why: str, *, own_address: bool) -> str:
    """The one line in Mojo's chat."""
    if ok:
        return f"[mojo] {seat} has answered, in {seat}'s chat." if own_address else f"[mojo] {seat} has answered."
    return f"[mojo] {seat} did not finish: {why}"


def keep_whole(turns_dir: Path, rec: dict[str, Any], reply: str) -> Optional[Path]:
    """An answer longer than one memory turn holds, kept whole in the
    persona's own project (``handoffs/<id>.md``, 0600) for Mojo to read word
    for word (the owner, 2026-12-14: "agree on mojos memory"). None when it
    fits, or the file could not be written."""
    from xlii.reply_home import REPLY_HOME_CHARS

    if len(reply) <= REPLY_HOME_CHARS:
        return None
    folder = Path(turns_dir).parent / WHOLE
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / f"{rec['id']}.md"
        _write_text(path, f"# {rec['seat']} answered · {rec['id']}\n\nasked: {_shown(str(rec.get('task') or ''))}\n\n{reply}\n")
        return path
    except OSError:
        return None


def _write_text(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def remember(rec: dict[str, Any], ok: bool, reply: str, why: str, status: str = "") -> None:
    """The answer into the asking persona's memory, once: whole when it fits,
    else its start and where the whole of it is kept (:func:`keep_whole`)."""
    turns_dir = str(rec.get("turns_dir") or "")
    if not turns_dir:
        return
    from xlii.reply_home import carry_home

    ticket = SimpleNamespace(id=rec["id"], assignee=rec["seat"], task=rec.get("task") or "")
    result = SimpleNamespace(status="done" if ok else (status or "failed"), text=reply, reason="" if ok else why)
    whole = keep_whole(Path(turns_dir), rec, reply) if ok else None
    carry_home(Path(turns_dir), ticket, result, path=whole, where="the whole answer")


def refusal(seat: str) -> str:
    """Why a seat may not take a hand-off now ("" when it may)."""
    from xlii.power import house_is_dark
    from xlii.roster import lane_open, load_roster

    if house_is_dark():
        return "the house is dark; nothing ran"
    try:
        if seat not in load_roster().seats:
            return f"{seat} is not on the roster"
    except Exception:  # noqa: BLE001 — an unreadable roster is a no
        return "the roster could not be read; nothing ran"
    if not lane_open(seat):
        # the owner, 2026-12-14 ("b."): a closed lane blocks the hand-off; the refusal says how it opens
        return (f"{seat}'s lane is closed: mojo hands work only to a seat whose lane the owner has opened, "
                f"and `/seat lane on {seat}` at the desk opens it; nothing ran")
    if _benched(seat):
        # the owner, 2026-12-14 ("yes to both"): a benched seat refuses as a closed lane does
        return (f"{seat} is benched: mojo hands no work to a benched seat, "
                f"and `/seat bench {seat} off` at the desk brings it back; nothing ran")
    return ""


def _benched(seat: str) -> bool:
    """Whether the owner benched *seat*'s address (``/seat bench``)."""
    try:
        from xlii.config import GlobalConfig
        from xlii.seat_mouths import seat_accounts

        return any(a.seat == seat and a.benched for a in seat_accounts(GlobalConfig.load()))
    except Exception:  # noqa: BLE001 — a ledger that will not read benches nobody
        return False


def note_pending(folder: Path, state_dir: Path) -> None:
    """Tell a turn's spool how many hand-offs the daemon holds now, so the
    turn can keep within the house's open-job cap (:func:`full`)."""
    try:
        n = len(list((state_dir / STATE).glob("h*.json")))
    except OSError:
        n = 0
    try:
        (folder / PENDING).write_text(str(n), encoding="utf-8")
    except OSError:
        pass


def full(folder: Path, cap: int) -> str:
    """Why this turn may hand on no more ("" when it may): :data:`PER_TURN` a
    turn, and never past *cap* with what the daemon already holds (the
    owner, 2026-12-14: "and yes")."""
    try:
        made = len(list(folder.glob("h*.json")))
    except OSError:
        made = 0
    if made >= PER_TURN:
        return f"one message hands on at most {PER_TURN} asks, and this one has"
    try:
        held = int((folder / PENDING).read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        held = 0
    if held + made >= cap:
        return (f"the house already holds {held + made} handed asks, its cap of {cap} open jobs; "
                "ask again when one has answered")
    return ""


async def deliver(rec: dict[str, Any], *, mouths: list[Any], house_send: Callable[[str, str], Any],
                  seat_send: Callable[..., Any], echo: str = ECHO_LINE, audit: Callable[[str], None],
                  state_dir: Path, run_seat: Optional[Callable[[str, str], Any]] = None,
                  owner: bool = False) -> None:
    """Run one handed ask and answer it, in both places, once. *owner*: the
    daemon's word that the owner gave it; without it the seat runs it as a
    guest's. Never raises."""
    from xlii import seat_mouths

    seat, sender = rec["seat"], rec["sender"]
    mouth = next((m for m in mouths if getattr(getattr(m, "account", None), "seat", "") == seat), None)
    own = mouth is not None
    ok, reply, why, status = False, "", "", "failed"
    try:
        no = await asyncio.to_thread(refusal, seat)
        if no:
            why, status = no, "refused"
        else:
            audit(f"handoff {seat}: work")
            ok, reply, why = await seat_mouths.run_handed(seat, ask_of(rec), mouth=mouth, run_seat=run_seat, owner=owner)
            if not ok and why == seat_mouths.took_too_long():
                status = "timed out"
    except Exception as e:  # noqa: BLE001 — said in both places, never swallowed
        ok, why = False, f"it failed on the box ({type(e).__name__})"
    reply = (reply or "").strip()
    whole = (reply or "(no answer)") if ok else f"did not finish: {why}"
    in_own_chat = False
    try:
        if own:
            try:
                await seat_send(mouth, sender, reply if ok and reply else f"[{seat}] {whole}")
                in_own_chat = True
            except Exception as e:  # noqa: BLE001 — then the whole answer goes to Mojo's chat instead
                audit(f"handoff {seat}: its own chat did not take it ({type(e).__name__})")
        if in_own_chat and echo == ECHO_LINE:
            await house_send(sender, mojo_line(seat, ok, why, own_address=True))
        else:
            await house_send(sender, f"[{seat}] {whole}")
    finally:
        audit(f"handoff {seat}: {'done' if ok else status}")
        await asyncio.to_thread(remember, rec, ok, reply, why, status)
        done_with(state_dir, rec)


def restarted_line(rec: dict[str, Any]) -> str:
    seat = rec.get("seat") or "the seat"
    return (f"[mojo] the box restarted while {seat} had “{_shown(str(rec.get('task') or ''))}”; "
            "nothing came back. Ask again.")


async def answer_leftovers(state_dir: Path, *, house_send: Callable[[str, str], Any],
                           audit: Callable[[str], None]) -> int:
    """Each ask the daemon was holding when it stopped is answered: in Mojo's
    chat and Mojo's memory, never run again."""
    n = 0
    for rec in await asyncio.to_thread(orphans, state_dir):
        try:
            await house_send(rec["sender"], restarted_line(rec))
        finally:
            audit(f"handoff {rec['seat']}: restarted")
            await asyncio.to_thread(remember, rec, False, "", "the box restarted before it answered", "restarted")
            done_with(state_dir, rec)
            n += 1
    return n
