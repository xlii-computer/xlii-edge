"""Harness grants — a conductor seat's background ticket may run an agent
harness in agent mode, in one folder, on the owner's yes
(proposals/harness-grants.md, owner 2026-12-06: "sarah now worked, but she
wasnt able to get anyone to work for her").

A harness in agent mode runs its own tools auto-approved and xlii mediates none
of them, so a turn no owner can answer refuses it (security-audit-2026-11 S2,
:func:`xlii.mode_controller.harness_agent_refusal`). That refusal took the
conductor's hands off every house ticket: Mojo handed a build to a seat that
could never build. A harness grant is the owner's yes given in advance, the
same shape as a spend grant (:mod:`xlii.spend_grants`):

**Minted by code from the owner's yes, never from a brain's say-so.** Mojo only
*asks*: ``assign_seat … harness_edits=true``. The door renders the ask itself
(:func:`confirmation_text`) — the seat, the folder, the task's first line, and
that xlii does not check what the harness does — and puts it to the owner
through ``tools._confirm``. Only a ``y`` mints (:func:`mint`). A turn no owner
can answer asks no one and mints nothing.

**The authority is in memory, never on disk.** The live grants are held in the
process that asked (the face or REPL, where ``assign_seat``'s tickets run).
The snapshot and ledger lines in ``<config>/grants/`` are the spend grants'
write-only journal: nothing reads them back as authority, a restart holds no
grant, and a ticket run in another process gets none (:data:`GRANT_AWAY`).

**What binds it.** The ticket id, the seat AND the folder the ticket works in.
``seat_run._run_in_house`` stamps the grant's id on the seat's session from
this registry — never from ticket text or ``asked_by``. Every agent-mode step
re-reads the grant and checks all three (:func:`turn_refusal`).

**What it lifts.** Only the two locks a house ticket of a write-hire conductor
carries: no owner at the prompt, and the seat's write guard. A read hire, a
mode that limits writes, a path-limited turn and the /loop test lock still
refuse. The folder is where the harness starts, not a wall around it: the ask
says so, and the home directory, anything above it, and xlii's own folders are
never granted.

A grant ends with its ticket and never outlives :data:`MAX_HOURS`.
"""

from __future__ import annotations

import copy
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from xlii.spend_grants import MAX_HOURS, neutral

LIVE, REVOKED, ENDED, EXPIRED = "live", "revoked", "ended", "expired"

GRANT_AWAY = "this ticket's harness grant lives in the process that asked the owner; it does not travel"

# What a refusal hands on: the two doors a build has.
DOORS = ("on a ticket an outside harness edits only under the owner's harness grant (the rerun row, or "
         "Mojo's assign_seat … harness_edits=true when the owner asks for one), or on the owner's own turn in "
         "/chat <seat>; the router's pool lane and the seat's own tools need none")

# What a refusal over the folder hands the owner.
OPEN_PROJECT = "open the project the build belongs in (/project <name>) and ask again"

_ID_RE = re.compile(r"^hg-[0-9a-f]{12}$")

_LOCK = threading.RLock()
_LIVE: dict[str, "HarnessGrant"] = {}


def is_grant_id(gid: Any) -> bool:
    return bool(_ID_RE.match(str(gid or "").strip()))


@dataclass
class HarnessGrant:
    id: str
    ticket: str
    seat: str
    folder: str                # resolved, absolute
    expires_at: float          # wall clock, for display
    created_at: float
    approval: str
    task_line: str = ""
    steps: list[dict] = field(default_factory=list)
    status: str = LIVE
    ended_at: float = 0.0
    ended_why: str = ""
    expires_mono: float = 0.0  # the monotonic deadline every check reads

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": 1, "kind": "harness", "id": self.id, "ticket": self.ticket, "seat": self.seat,
            "folder": self.folder, "steps": list(self.steps), "expires_at": self.expires_at,
            "created_at": self.created_at, "approval": self.approval, "task_line": self.task_line,
            "status": self.status, "ended_at": self.ended_at, "ended_why": self.ended_why,
            "journal": "a record only — the live grant is held in the process that minted it",
        }

    def is_live(self) -> bool:
        return self.status == LIVE and time.monotonic() < self.expires_mono


def _copy(g: Optional[HarnessGrant]) -> Optional[HarnessGrant]:
    return copy.deepcopy(g) if g is not None else None


def _journal(g: HarnessGrant) -> None:
    from xlii.spend_grants import journal_record

    journal_record(g)


def _ledger(event: str, g: Optional[HarnessGrant] = None, **extra: Any) -> None:
    from xlii.spend_grants import ledger_event

    if g is not None:
        extra = {"grant": g.id, "ticket": g.ticket, "seat": g.seat, "folder": g.folder, **extra}
    ledger_event(f"harness-{event}", **extra)


def reset() -> None:
    """Forget every grant this process holds — what a restart is."""
    with _LOCK:
        _LIVE.clear()
        _OFFERED.clear()


def _expire_locked(g: HarnessGrant) -> None:
    g.status, g.ended_at, g.ended_why = EXPIRED, time.time(), "expired"
    _journal(g)
    _ledger("expire", g)


def _sweep_locked() -> None:
    for g in _LIVE.values():
        if g.status == LIVE and time.monotonic() >= g.expires_mono:
            _expire_locked(g)


def load(gid: str) -> Optional[HarnessGrant]:
    """A copy of grant *gid* as this process holds it, or None."""
    with _LOCK:
        _sweep_locked()
        return _copy(_LIVE.get(str(gid or "").strip()))


def list_grants(*, live_only: bool = False) -> list[HarnessGrant]:
    """The harness grants this process holds, newest first."""
    with _LOCK:
        _sweep_locked()
        grants = [_copy(g) for g in _LIVE.values()]
    grants.sort(key=lambda g: g.created_at, reverse=True)
    return [g for g in grants if g.is_live()] if live_only else grants


def live_for(ticket_id: str, seat: str) -> Optional[HarnessGrant]:
    """The live grant bound to *ticket_id* AND *seat* in this process."""
    ticket_id, seat = str(ticket_id or "").strip(), str(seat or "").strip()
    if not ticket_id or not seat:
        return None
    for g in list_grants(live_only=True):
        if g.ticket == ticket_id and g.seat == seat:
            return g
    return None


def journal_names(ticket_id: str, seat: str) -> bool:
    """Whether the journal records a harness grant for this ticket and seat —
    read only to word a refusal (:data:`GRANT_AWAY`), never as authority."""
    from xlii.spend_grants import ledger_lines

    return any(line.get("event") == "harness-mint" and line.get("ticket") == ticket_id
               and line.get("seat") == seat for line in ledger_lines())


# --------------------------------------------------------------------------- #
#  The ask (Mojo's) and the owner's yes
# --------------------------------------------------------------------------- #

@dataclass
class HarnessRequest:
    seat: str
    folder: str
    task_line: str


def _resolved(path: Any) -> Optional[Path]:
    try:
        return Path(os.path.expanduser(str(path))).resolve()
    except (OSError, ValueError, TypeError, RuntimeError):
        return None


def _inside(root: Path, cand: Path) -> bool:
    try:
        cand.relative_to(root)
        return True
    except ValueError:
        return False


def folder_refusal(folder: Any) -> str:
    """Why *folder* is never a harness grant's ('' when it may be): it must be
    a real directory below the home directory's level — never the home
    directory, a folder that holds it, or xlii's own config and state."""
    if not str(folder or "").strip():
        return f"this ticket has no project folder to work in — {OPEN_PROJECT}"
    path = _resolved(folder)
    if path is None or not path.is_dir():
        return f"{neutral(folder, 160)} is not a folder on this machine"
    from xlii.config import global_config_dir
    from xlii.project_paths import user_home, xlii_user_root

    home = _resolved(user_home())
    if home is not None and _inside(path, home):
        return f"{path} is the home directory or holds it — a harness grant names one project folder"
    for own, what in ((global_config_dir(), "config"), (xlii_user_root(), "state")):
        root = _resolved(own)
        if root is not None and (_inside(root, path) or _inside(path, root)):
            return f"{path} is xlii's own {what} — a harness never works there; {OPEN_PROJECT}"
    return ""


def seat_refusal(seat: str) -> str:
    """Why *seat* can hold no harness grant ('' when it can): on this
    machine's roster, a conductor, hired to write."""
    seat = str(seat or "").strip()
    rec = None
    try:
        from xlii.roster import load_roster

        rec = load_roster().seats.get(seat)
    except Exception:  # noqa: BLE001 — no roster: no seat to grant
        rec = None
    if rec is None:
        return f"{seat or 'that seat'} is not on this machine's roster (a harness grant does not travel)"
    if not getattr(rec, "conductor", False):
        return f"{seat} holds no harness (only a conductor seat does)"
    if str(getattr(rec, "hire", "") or "read").strip() != "write":
        return (f"{seat} is hired read-only — a harness that edits needs a write hire "
                f"(/seat edit {seat} --hire write)")
    return ""


def parse_request(seat: str, folder: Any, task: str) -> tuple[Optional[HarnessRequest], str]:
    """Mojo's ask, checked: ``(request, '')`` or ``(None, why)``. Nothing is
    granted here — this only shapes what the owner is asked."""
    seat = str(seat or "").strip()
    why = seat_refusal(seat) or folder_refusal(folder)
    if why:
        return None, why
    lines = str(task or "").strip().splitlines()
    return HarnessRequest(seat=seat, folder=str(_resolved(folder)),
                          task_line=neutral(lines[0] if lines else "")), ""


def _when(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def expiry_for(now: float) -> float:
    return now + MAX_HOURS * 3600


def confirmation_text(req: HarnessRequest, expires_at: float) -> str:
    """What the owner is asked, rendered here from the checked ask: the seat,
    the folder, the task's first line neutralised, and what a yes means."""
    return (f"{req.seat} may run an agent harness that edits files, unwatched, starting in "
            f"{neutral(req.folder, 200)} for this ticket (\"{neutral(req.task_line)}\") — the harness runs its own "
            f"tools and xlii does not check them — until the ticket ends (at the latest {_when(expires_at)}) "
            f"— approve an unwatched harness for {req.seat}? [y/N] ")


def mint(req: HarnessRequest, ticket_id: str, approval: str, *, now: Optional[float] = None) -> HarnessGrant:
    """Hold a new live grant in this process — called only after the owner's
    ``y`` (assign_seat's door), with the same *now* the ask was rendered from."""
    wall = time.time()
    t = wall if now is None else float(now)
    expires_at = min(expiry_for(t), t + MAX_HOURS * 3600)
    grant = HarnessGrant(
        id="hg-" + secrets.token_hex(6), ticket=str(ticket_id), seat=req.seat, folder=req.folder,
        expires_at=expires_at, created_at=t, approval=neutral(approval, 600), task_line=neutral(req.task_line),
        expires_mono=time.monotonic() + (expires_at - wall),
    )
    with _LOCK:
        _LIVE[grant.id] = grant
        _journal(grant)
        _ledger("mint", grant, approval=grant.approval)
    return _copy(grant)


def not_granted(req: Optional[HarnessRequest], why: str) -> None:
    """Ledger an ask that minted nothing (the owner's no, or no owner)."""
    _ledger("not-granted", None, seat=getattr(req, "seat", ""), folder=getattr(req, "folder", ""), reason=why)


class NotGranted(Exception):
    """The owner was asked and did not say yes, or could not be asked."""


def ask_and_mint(req: HarnessRequest, ticket_id: str) -> HarnessGrant:
    """Put the code-rendered ask to the owner (``tools._confirm``) and hold the
    grant on their ``y``, bound to *ticket_id*. Anything else raises
    :class:`NotGranted` and holds nothing. THE one place the owner is asked:
    Mojo's ``assign_seat … harness_edits=true`` and the owner's own
    ``/seat rerun <ticket> --harness`` both come through here."""
    from xlii import tools
    from xlii.tools import OWNER_NO_ANSWER, no_owner_line

    now = time.time()                  # the ask and the grant read one clock
    prompt = confirmation_text(req, expiry_for(now))
    try:
        answer = str(tools._confirm(prompt) or "").strip().lower()
    except EOFError:
        not_granted(req, OWNER_NO_ANSWER)
        raise NotGranted(f"{no_owner_line(OWNER_NO_ANSWER)} — nothing was granted")
    except KeyboardInterrupt:
        answer = ""
    if answer != "y":
        not_granted(req, "the owner said no")
        raise NotGranted("the owner said no — nothing was granted")
    asked = prompt.rsplit(" [y/N]", 1)[0].strip()
    return mint(req, ticket_id, f"{asked} — approved by the owner", now=now)


# --------------------------------------------------------------------------- #
#  The offer: a refused ticket hands the owner the line that reruns it granted
# --------------------------------------------------------------------------- #

RERUN = "/seat rerun"
_OFFERED: set[str] = set()


def rerun_line(ticket_id: str, folder: Any = None) -> str:
    """The owner's line that posts *ticket_id*'s task again with the harness
    grant asked: ``/seat rerun <ticket> --harness [--at <folder>]``."""
    import shlex

    line = f"{RERUN} {ticket_id} --harness"
    return f"{line} --at {shlex.quote(str(folder))}" if folder else line


def offer_rerun(where: Any) -> str:
    """A house ticket's agent-mode step was just refused for want of a grant:
    hand the owner the line that runs the ticket again with one — a proposal
    row on the ticket's result, built here from the ticket id and its folder,
    never from the seat's words (owner 2026-12-06: Mojo was given the ask and
    did not make it). Once per ticket; only for a seat that can hold a grant.
    The folder rides the line only when it is one a grant can name, so a
    ticket run from scratch reruns at the desk the owner has open. Returns the
    line, or '' when nothing was offered. Never raises."""
    try:
        from xlii.tools import OWNER_ABSENT_TICKET

        if str(getattr(where, "owner_absent", "") or "") != OWNER_ABSENT_TICKET:
            return ""
        if str(getattr(where, "harness_grant", "") or "").strip():
            return ""                       # it held one (revoked, ended, another folder): the owner's call stands
        ticket = str(getattr(where, "spend_ticket", "") or "").strip()
        seat = str(getattr(where, "seat_name", "") or "").strip()
        emit = getattr(where, "emit_door", None)
        if not ticket or not seat or not callable(emit) or seat_refusal(seat):
            return ""
        with _LOCK:
            if ticket in _OFFERED:
                return ""
            if len(_OFFERED) > 500:
                _OFFERED.clear()
            _OFFERED.add(ticket)
        root = _turn_root(where)
        named = root if root is not None and (root / ".xlii" / "project.json").is_file() \
            and not folder_refusal(root) else None
        line = rerun_line(ticket, named)
        emit({"action": f"propose:{line}", "seat": seat, "name": "harness"})
        _ledger("offer", None, ticket=ticket, seat=seat, folder=str(named or ""))
        return line
    except Exception:  # noqa: BLE001 — an offer that cannot be made is not made; the refusal stands
        return ""


def parse_rerun(line: str) -> tuple[str, bool, str]:
    """``/seat rerun <ticket> [--harness] [--at <folder>]`` → ``(ticket,
    harness, folder)``; ``('', False, why)`` for a line that is not one."""
    import shlex

    try:
        parts = shlex.split(str(line or ""))
    except ValueError:
        return "", False, "that line does not parse"
    if parts[:2] != RERUN.split():
        return "", False, "not a /seat rerun line"
    ticket, harness, folder, rest = "", False, "", parts[2:]
    i = 0
    while i < len(rest):
        word = rest[i]
        if word == "--harness":
            harness = True
        elif word == "--at":
            i += 1
            if i >= len(rest):
                return "", False, "--at needs a project folder"
            folder = rest[i]
        elif word.startswith("--"):
            return "", False, f"/seat rerun has no {neutral(word, 40)}"
        elif not ticket:
            ticket = word
        else:
            return "", False, "one ticket id"
        i += 1
    if not ticket:
        return "", False, "which ticket (/jobs lists them)"
    return ticket, harness, folder


def rerun_preview(line: str) -> str:
    """What approving a ``/seat rerun … --harness`` row does, in words code
    wrote from the line alone (the face shows it under the row). '' for any
    other line."""
    ticket, harness, folder = parse_rerun(line)
    if not ticket or not harness:
        return ""
    where = f"starting in {neutral(folder, 200)}" if folder else "starting in the project you have open"
    return ("its edit step was refused: this ticket held no harness grant. Approving posts the same task "
            f"again and asks you to approve an unwatched harness for the seat, {where}.")


# --------------------------------------------------------------------------- #
#  A turn's grant
# --------------------------------------------------------------------------- #

def _dead_line(g: HarnessGrant) -> str:
    if g.status == REVOKED:
        return f"harness grant {g.id} was revoked by the owner"
    if g.status == ENDED:
        return f"harness grant {g.id} ended with its ticket"
    return f"harness grant {g.id} expired at {_when(g.expires_at)}"


def _turn_root(where: Any) -> Optional[Path]:
    project = getattr(where, "project", None)
    root = getattr(project, "project_root", None)
    return _resolved(root) if root else None


def turn_refusal(where: Any) -> tuple[bool, str]:
    """Whether this turn (*where* is a ToolContext) holds a harness grant that
    covers an agent-mode step now: ``(True, '')``; ``(False, '')`` when it
    holds none; ``(False, why)`` when it holds one that does not allow it —
    another ticket's or seat's, revoked, ended, expired, another folder — or
    its grant was minted in another process (:data:`GRANT_AWAY`)."""
    gid = str(getattr(where, "harness_grant", "") or "").strip()
    if not gid:
        return False, str(getattr(where, "harness_away", "") or "").strip()
    ticket = str(getattr(where, "spend_ticket", "") or "").strip()
    seat = str(getattr(where, "seat_name", "") or "").strip()
    with _LOCK:
        g = _LIVE.get(gid)
        if g is None or not ticket or not seat or g.ticket != ticket or g.seat != seat:
            return False, "no harness grant covers this ticket"
        if g.status == LIVE and time.monotonic() >= g.expires_mono:
            _expire_locked(g)
        if g.status != LIVE:
            _ledger("refuse", g, reason=g.status)
            return False, _dead_line(g)
        root = _turn_root(where)
        if root is None or str(root) != g.folder:
            _ledger("refuse", g, reason="folder", asked=str(root or ""))
            return False, f"harness grant {g.id} covers {g.folder}, and this turn works in {root or 'no folder'}"
    return True, ""


def note_step(where: Any, what: str) -> None:
    """One agent-mode step ran under the turn's grant: counted on it and
    ledgered. Never raises; a turn with no grant notes nothing."""
    gid = str(getattr(where, "harness_grant", "") or "").strip()
    if not gid:
        return
    with _LOCK:
        g = _LIVE.get(gid)
        if g is None:
            return
        g.steps.append({"what": neutral(what, 160), "ts": round(time.time(), 3)})
        _journal(g)
        _ledger("step", g, what=neutral(what, 160), n=len(g.steps))


def revoke(gid: str) -> tuple[Optional[HarnessGrant], str]:
    """The owner's revoke: no further agent-mode step starts (one already
    running finishes). ``(grant, '')`` or ``(None|grant, why)``."""
    gid = str(gid or "").strip()
    if not is_grant_id(gid):
        return None, f"not a harness grant id: {neutral(gid, 40)!r} (/grants lists them)"
    with _LOCK:
        g = _LIVE.get(gid)
        if g is None:
            return None, f"no grant {gid} in this process (a restart forgets every grant)"
        if g.status != LIVE:
            return _copy(g), f"{gid} is already {g.status}"
        g.status, g.ended_at, g.ended_why = REVOKED, time.time(), "revoked by the owner"
        _journal(g)
        _ledger("revoke", g)
        return _copy(g), ""


def end_for_ticket(ticket_id: str, seat: Optional[str] = None) -> tuple[Optional[HarnessGrant], str]:
    """Close every harness grant bound to this ticket (and *seat*, when named)
    as the ticket ends: ``(grant, note)`` — the one line the tape shows — or
    ``(None, '')`` when it held none. Idempotent."""
    found: Optional[HarnessGrant] = None
    with _LOCK:
        for g in _LIVE.values():
            if g.ticket != ticket_id or (seat is not None and g.seat != seat):
                continue
            if g.status == LIVE:
                g.status, g.ended_at, g.ended_why = ENDED, time.time(), "the ticket ended"
                _journal(g)
                _ledger("end", g, n=len(g.steps))
            found = _copy(g)
    if found is None:
        return None, ""
    return found, ticket_note(found)


def ticket_note(g: HarnessGrant) -> str:
    n = len(g.steps)
    closed = "the grant is closed" if g.status == ENDED else f"the grant was {g.status}"
    return (f"[harness] {g.seat} ran {n} unwatched harness step{'s' if n != 1 else ''} in {g.folder} "
            f"— {closed} ({g.id})")
