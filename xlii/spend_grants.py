"""Spend grants — a background seat may spend, within a cap the owner approved
(proposals/spend-grants.md, owner 2026-10-18: "lets get background seats able
to spend. if mojo tells them its ok. mojo should be able to drop permissions
downward once the user approves").

**A grant is minted by code from the owner's yes, never from a brain's say-so.**
Mojo (a brain) only *asks*: ``assign_seat … spend_cap_usd=… spend_on=[…]``. The
door renders the ask itself (:func:`confirmation_text`) and puts it to the
owner on their live surface — the same ``tools._confirm`` every paid gate
uses (the face's approve, the REPL's y/N). Only a ``y`` mints the grant
(:func:`mint`). A turn no owner can answer (``tools.owner_absent``) asks no
one and mints nothing, and says so by name.

**The authority is in memory, never on disk** (review 2026-10-18: a seat's
bash with a glob raised its own cap in the grant file; Mojo's bash forged a
$5000 grant). The live grants are held in this process — the owner's face or
REPL process, where Mojo asked and where ``assign_seat``'s tickets run, on the
job registry's threads. :func:`live_for`, :func:`reserve`, :func:`settle`,
:func:`release`, :func:`revoke` and :func:`end_for_ticket` work on that
registry only. ``<config>/grants/<id>.json`` and ``ledger.jsonl`` are a
write-only journal: nothing reads them back as authority, and a restart holds
no live grant. A ticket run in another process gets no grant
(:data:`GRANT_AWAY`), and says why.

**What binds it.** The ticket id AND the seat. ``seat_run._run_in_house`` asks
this registry for the grant of the ticket it runs and the seat it runs as and
stamps its id on the seat's session — never from ticket text or ``asked_by``
(porter W4 "Later"). Every spend re-reads the grant and checks both again.

**Spending.** :func:`reserve` before the paid call, under one lock, so two
calls cannot overspend; :func:`settle` once the request may have left (marked
``uncertain`` when the answer was lost); :func:`release` only when the request
provably never left (a check before sending, no key, an HTTP error status the
provider answered with). A grant ends with its ticket and never outlives
:data:`MAX_HOURS` (a monotonic deadline, the wall clock for display only).

**What a grant may cover** (:func:`parse_request`): the paid media tools, a
priced plan action of a non-traffic card the seat holds (grok-video
``start``), and — since G-sandbox's review, 2026-10-18 — a priced NON-plan
card action that spends on the owner's key (``instrument_run.spending_action``:
its script names it in ``SPENDING_ACTIONS`` and has ``price_usd`` —
gemini-sandbox ``exec``, ``ground``). A seat plays such an action itself
while the owner is present; on a turn no owner can answer it plays only
under a grant that covers it, reserved at the card's price and settled by
the same rule. An action no script prices is never in a grant's scope.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import secrets
import stat
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

GRANTS_DIR = "grants"
LEDGER_FILE = "ledger.jsonl"
# A grant never outlives a day, whatever the ticket does.
MAX_HOURS = 24
# A ceiling on what one ask may name: a brain's typo (3000 for 3.00) is
# refused before the owner is asked to read it, and clamped again at mint.
MAX_CAP_USD = 100.0
# What one ask may name: the paid media tools, and plan actions of cards that
# price their own lines (``card:action``).
PAID_TOOLS = ("generate_image", "edit_image")
# What the owner's ask shows of the task (its first line, neutralised).
TASK_SHOWN = 120

LIVE, REVOKED, ENDED, EXPIRED = "live", "revoked", "ended", "expired"

GRANT_AWAY = "this ticket's grant lives in the process that asked the owner; it does not travel"

_ID_RE = re.compile(r"^g-[0-9a-f]{12}$")
_CARD_KEY = re.compile(r"^([a-z0-9][a-z0-9_-]{0,63})[:. ]([a-z0-9][a-z0-9_-]{0,63})$")
_EPS = 1e-9
# Control, format (bidi, zero-width), line/paragraph separators, private use.
_STRIPPED = frozenset({"Cc", "Cf", "Zl", "Zp", "Co"})

_LOCK = threading.RLock()
_LIVE: dict[str, "Grant"] = {}


class GrantError(Exception):
    """A grant that cannot be read or written as asked."""


def neutral(text: Any, cap: int = TASK_SHOWN) -> str:
    """*text* as one plain line the owner can trust: no control, format,
    separator or private-use characters (no ESC/CSI, no bidi override, no
    zero-width), ``"`` as ``'`` (a quote cannot close the ask's), whitespace
    collapsed, clipped to *cap*."""
    out = "".join(" " if unicodedata.category(ch) in ("Zl", "Zp") or ch in "\t\n\r" else
                  ("" if unicodedata.category(ch) in _STRIPPED else ch) for ch in str(text or ""))
    out = " ".join(out.replace('"', "'").split())
    return out if len(out) <= cap else out[: cap - 1].rstrip() + "…"


# --------------------------------------------------------------------------- #
#  The journal (write-only) and the wall around it
# --------------------------------------------------------------------------- #

def grants_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / GRANTS_DIR


def is_grant_id(gid: Any) -> bool:
    return bool(_ID_RE.match(str(gid or "").strip()))


def grants_refusal(path: Any) -> Optional[str]:
    """The wall's line when *path* (as spelled, or its real target) is the
    journal folder or inside it; None otherwise. Every caller's file tools."""
    try:
        root = grants_dir()
        spots = {os.path.abspath(str(root)), os.path.realpath(str(root))}
        spelled = os.path.abspath(os.path.expanduser(str(path)))
        real = os.path.realpath(spelled)
    except (OSError, ValueError, TypeError):
        return None
    for p in (spelled, real):
        for spot in spots:
            if p == spot or p.startswith(spot.rstrip(os.sep) + os.sep):
                return f"refused: {root} holds the owner's spend grants — only the owner's yes writes one"
    return None


def command_names_grants(cmd: str) -> bool:
    """Whether a shell line names the journal folder by its path (``~`` and
    ``$XLII_CONFIG_DIR`` expanded, or its real path). A best-effort read wall:
    the hire is the wall (proposals/spend-grants.md)."""
    from xlii.config import global_config_dir

    root = grants_dir()
    text = str(cmd or "")
    for spelling in ("${XLII_CONFIG_DIR}", "$XLII_CONFIG_DIR"):
        text = text.replace(spelling, str(global_config_dir()))
    text = os.path.expandvars(os.path.expanduser(text))
    marks = {str(root), os.path.realpath(str(root))}
    return any(m in text for m in marks)


def _journal_dir() -> Optional[Path]:
    root = grants_dir()
    try:
        try:
            st = os.lstat(root)
        except FileNotFoundError:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            st = os.lstat(root)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return None
        os.chmod(root, 0o700)
    except OSError:
        return None
    return root


def _journal(grant: "Grant") -> None:
    """Write the grant's snapshot for the record. Never read back; never raises."""
    root = _journal_dir()
    if root is None:
        return
    try:
        from xlii.atomicio import write_text_atomic

        write_text_atomic(root / f"{grant.id}.json", json.dumps(grant.to_dict(), indent=2) + "\n", mode=0o600)
    except OSError:
        pass


def _ledger(event: str, grant: Optional["Grant"] = None, **extra: Any) -> None:
    """One line in the journal's ledger; never raises."""
    line: dict[str, Any] = {"ts": round(time.time(), 3), "event": event}
    if grant is not None:
        line.update({"grant": grant.id, "ticket": grant.ticket, "seat": grant.seat,
                     "cap": round(grant.cap_usd, 4), "spent": round(grant.spent_usd, 4),
                     "left": round(grant.left_usd, 4)})
    line.update({k: v for k, v in extra.items() if v not in (None, "", False)})
    _append(line)


def _append(line: dict[str, Any]) -> None:
    """One line onto the ledger; never raises."""
    root = _journal_dir()
    if root is None:
        return
    try:
        fd = os.open(root / LEDGER_FILE, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, sort_keys=True) + "\n")
    except OSError:
        pass


def journal_record(record: Any) -> None:
    """Write *record*'s snapshot (``.id`` + ``.to_dict()``) to the journal —
    the door a sibling grant (:mod:`xlii.harness_grants`) records through, so
    one walled folder holds every grant's record. Never read back; never raises."""
    _journal(record)


def ledger_event(event: str, **fields: Any) -> None:
    """One line in the journal's ledger for a sibling grant's *event* (its
    own fields, ``grant`` included)."""
    _append({"ts": round(time.time(), 3), "event": event,
             **{k: v for k, v in fields.items() if v not in (None, "", False)}})


def ledger_path() -> Path:
    return grants_dir() / LEDGER_FILE


def ledger_lines(grant_id: str = "") -> list[dict]:
    """The ledger's lines, for the owner's reading (``/grants``, tests) — never
    for a spend's check."""
    try:
        fd = os.open(ledger_path(), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    out: list[dict] = []
    for raw in text.splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and (not grant_id or line.get("grant") == grant_id):
            out.append(line)
    return out


def journal_names(ticket_id: str, seat: str) -> bool:
    """Whether the journal records a grant for this ticket and seat — read only
    to word a refusal (:data:`GRANT_AWAY`), never as authority: a forged file
    here grants nothing."""
    root = grants_dir()
    try:
        names = os.listdir(root)
    except OSError:
        return False
    for name in names:
        if not (name.endswith(".json") and is_grant_id(name[:-5])):
            continue
        try:
            fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "r", encoding="utf-8") as f:
                raw = json.loads(f.read())
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and raw.get("ticket") == ticket_id and raw.get("seat") == seat:
            return True
    return False


# --------------------------------------------------------------------------- #
#  The registry (the authority)
# --------------------------------------------------------------------------- #

def _num(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


@dataclass
class Grant:
    id: str
    ticket: str
    seat: str
    scope: list[str]
    cap_usd: float
    expires_at: float          # wall clock, for display
    created_at: float
    approval: str
    task_line: str = ""
    spent_usd: float = 0.0
    reserved: dict[str, dict] = field(default_factory=dict)
    spends: list[dict] = field(default_factory=list)
    status: str = LIVE
    ended_at: float = 0.0
    ended_why: str = ""
    expires_mono: float = 0.0  # the monotonic deadline every check reads

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": 1, "id": self.id, "ticket": self.ticket, "seat": self.seat,
            "scope": list(self.scope), "cap_usd": round(self.cap_usd, 4),
            "spent_usd": round(self.spent_usd, 4), "reserved": dict(self.reserved),
            "spends": list(self.spends), "expires_at": self.expires_at,
            "created_at": self.created_at, "approval": self.approval,
            "task_line": self.task_line, "status": self.status,
            "ended_at": self.ended_at, "ended_why": self.ended_why,
            "journal": "a record only — the live grant is held in the process that minted it",
        }

    @property
    def held_usd(self) -> float:
        return sum(_num(r.get("usd")) for r in self.reserved.values())

    @property
    def left_usd(self) -> float:
        return max(0.0, min(self.cap_usd, MAX_CAP_USD) - self.spent_usd - self.held_usd)

    def covers(self, key: str) -> bool:
        return key in self.scope

    def is_live(self) -> bool:
        return self.status == LIVE and time.monotonic() < self.expires_mono


def _copy(g: Optional[Grant]) -> Optional[Grant]:
    return copy.deepcopy(g) if g is not None else None


def reset() -> None:
    """Forget every grant this process holds — what a restart is."""
    with _LOCK:
        _LIVE.clear()


def _expire_locked(g: Grant) -> None:
    g.status, g.ended_at, g.ended_why = EXPIRED, time.time(), "expired"
    _journal(g)
    _ledger("expire", g)


def _sweep_locked() -> None:
    for g in _LIVE.values():
        if g.status == LIVE and time.monotonic() >= g.expires_mono:
            _expire_locked(g)


def load(gid: str) -> Optional[Grant]:
    """A copy of grant *gid* as this process holds it, or None."""
    with _LOCK:
        _sweep_locked()
        return _copy(_LIVE.get(str(gid or "").strip()))


def list_grants(*, live_only: bool = False) -> list[Grant]:
    """The grants this process holds, newest first (*live_only*: those that
    may still spend)."""
    with _LOCK:
        _sweep_locked()
        grants = [_copy(g) for g in _LIVE.values()]
    grants.sort(key=lambda g: g.created_at, reverse=True)
    return [g for g in grants if g.is_live()] if live_only else grants


def live_for(ticket_id: str, seat: str) -> Optional[Grant]:
    """The live grant bound to *ticket_id* AND *seat* in this process."""
    ticket_id, seat = str(ticket_id or "").strip(), str(seat or "").strip()
    if not ticket_id or not seat:
        return None
    for g in list_grants(live_only=True):
        if g.ticket == ticket_id and g.seat == seat:
            return g
    return None


# --------------------------------------------------------------------------- #
#  The ask (Mojo's) and the owner's yes
# --------------------------------------------------------------------------- #

def usd(value: float) -> str:
    return f"${value:.2f}"


def scope_key(item: Any) -> str:
    """``generate_image`` stays; ``grok-video start`` / ``grok-video.start`` /
    ``grok-video:start`` read as ``grok-video:start``; '' for anything else."""
    text = " ".join(str(item or "").split()).strip().lower()
    if text in PAID_TOOLS:
        return text
    m = _CARD_KEY.match(text)
    return f"{m.group(1)}:{m.group(2)}" if m else ""


def shown_scope(key: str) -> str:
    return key.replace(":", " ")


@dataclass
class GrantRequest:
    seat: str
    scope: list[str]
    cap_usd: float
    task_line: str


def _seat_holds_card(seat: str, card: str) -> bool:
    try:
        from xlii.house_view import house_cards

        return any(c.id == card and seat in c.seats for c in house_cards())
    except Exception:  # noqa: BLE001 — no roster: nothing is held
        return False


def _card_scope_problem(seat: str, key: str) -> str:
    card, action_id = key.split(":", 1)
    try:
        from xlii.plugin import Plugin

        plugin = Plugin(id=card)
        manifest = plugin.manifest() if plugin.exists() else None
    except Exception:  # noqa: BLE001
        manifest = None
    if manifest is None or not manifest.is_instrument:
        return f"{card} is not an instrument card on this box"
    action = manifest.get_action(action_id)
    if action is None:
        return f"{card} has no action {action_id}"
    from xlii.instrument_run import spending_action

    if not manifest.needs_plan(action) and not spending_action(manifest, action):
        return f"{card} {action_id} is not a paid line (a seat already plays it)"
    from xlii.seat_caps import is_traffic_card

    if is_traffic_card(card):
        return f"{card} carries traffic — an intake is the owner's approve every time, never a grant's"
    from xlii.instrument_run import _script_hook

    if _script_hook(action, "price_usd") is None:
        return f"{card} {action_id} prices no line (its card has no price_usd) — a grant spends only a price code computed"
    if not _seat_holds_card(seat, card):
        return f"{seat} does not hold {card}"
    return ""


def parse_request(seat: str, cap: Any, spend_on: Any, task: str) -> tuple[Optional[GrantRequest], str]:
    """Mojo's ask, checked: ``(request, '')`` or ``(None, why)``. Nothing is
    granted here — this only shapes what the owner is asked."""
    if isinstance(cap, bool):
        return None, "spend_cap_usd is a number of dollars"
    try:
        cap_f = float(cap)
    except (TypeError, ValueError):
        return None, "spend_cap_usd is a number of dollars"
    if not math.isfinite(cap_f) or cap_f <= 0:
        return None, "spend_cap_usd is more than $0"
    if cap_f > MAX_CAP_USD:
        return None, f"spend_cap_usd is at most {usd(MAX_CAP_USD)} per ticket"
    items = spend_on if isinstance(spend_on, list) else [spend_on] if isinstance(spend_on, str) else []
    scope: list[str] = []
    for item in items:
        key = scope_key(item)
        if not key:
            return None, (f"spend_on names {neutral(item, 40)!r} — name generate_image, edit_image, or a card's "
                          "paid action as card:action (grok-video:start)")
        if key not in scope:
            scope.append(key)
    if not scope:
        return None, "spend_on names what the seat may spend on (generate_image, edit_image, grok-video:start)"
    seat_rec = None
    try:
        from xlii.roster import load_roster

        seat_rec = load_roster().seats.get(seat)
    except Exception:  # noqa: BLE001
        seat_rec = None
    for key in scope:
        if key in PAID_TOOLS:
            if seat_rec is None or not getattr(seat_rec, "images", False):
                return None, f"{seat} holds no {key} (only an images seat does)"
            continue
        why = _card_scope_problem(seat, key)
        if why:
            return None, why
    lines = str(task or "").strip().splitlines()
    first = neutral(lines[0] if lines else "")
    return GrantRequest(seat=seat, scope=scope, cap_usd=round(cap_f, 2), task_line=first), ""


def _when(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def expiry_for(now: float) -> float:
    return now + MAX_HOURS * 3600


def confirmation_text(req: GrantRequest, expires_at: float) -> str:
    """What the owner is asked, rendered here from the checked ask — the
    task's first line neutralised, the cap and the seat said again last."""
    on = ", ".join(shown_scope(k) for k in req.scope)
    cap = usd(req.cap_usd)
    return (f"{req.seat} may spend up to {cap} on {on} for this ticket "
            f"(\"{neutral(req.task_line)}\"), until the ticket ends (at the latest {_when(expires_at)}) "
            f"— approve {cap} for {req.seat}? [y/N] ")


def mint(req: GrantRequest, ticket_id: str, approval: str, *, now: Optional[float] = None) -> Grant:
    """Hold a new live grant in this process — called only after the owner's
    ``y`` (assign_seat's door), with the same *now* the ask was rendered from.
    The cap and the expiry are clamped whatever the request says."""
    wall = time.time()
    t = wall if now is None else float(now)
    expires_at = min(expiry_for(t), t + MAX_HOURS * 3600)
    grant = Grant(
        id="g-" + secrets.token_hex(6), ticket=str(ticket_id), seat=req.seat, scope=list(req.scope),
        cap_usd=min(max(0.0, _num(req.cap_usd)), MAX_CAP_USD), expires_at=expires_at, created_at=t,
        approval=neutral(approval, 400), task_line=neutral(req.task_line),
        expires_mono=time.monotonic() + (expires_at - wall),
    )
    with _LOCK:
        _LIVE[grant.id] = grant
        _journal(grant)
        _ledger("mint", grant, scope=",".join(grant.scope), approval=grant.approval)
    return _copy(grant)


def not_granted(req: Optional[GrantRequest], why: str) -> None:
    """Ledger an ask that minted nothing (the owner's no, or no owner)."""
    _ledger("not-granted", None, seat=getattr(req, "seat", ""), reason=why,
            cap=getattr(req, "cap_usd", None), scope=",".join(getattr(req, "scope", []) or []))


# --------------------------------------------------------------------------- #
#  Spending
# --------------------------------------------------------------------------- #

def _dead_line(g: Grant) -> str:
    if g.status == REVOKED:
        return f"spend grant {g.id} was revoked by the owner"
    if g.status == ENDED:
        return f"spend grant {g.id} ended with its ticket"
    return f"spend grant {g.id} expired at {_when(g.expires_at)}"


def reserve(gid: str, ticket: str, seat: str, key: str, amount: float, what: str) -> tuple[str, str]:
    """Hold *amount* (an estimate) against the grant before a paid call:
    ``(hold_id, '')``, or ``('', why)`` — not held here, not this ticket's or
    seat's, not live, not in scope, or over what is left."""
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount < 0:
        return "", "this spend has no price code computed"
    with _LOCK:
        g = _LIVE.get(str(gid or ""))
        if g is None or g.ticket != ticket or g.seat != seat:
            return "", "no spend grant covers this ticket"
        if g.status == LIVE and time.monotonic() >= g.expires_mono:
            _expire_locked(g)
        if g.status != LIVE:
            _ledger("refuse", g, what=what, usd=round(amount, 4), est=True, reason=g.status)
            return "", _dead_line(g)
        if not g.covers(key):
            on = ", ".join(shown_scope(k) for k in g.scope)
            _ledger("refuse", g, what=what, usd=round(amount, 4), est=True, reason="scope")
            return "", f"spend grant {g.id} does not cover {shown_scope(key)} (it covers {on})"
        if amount > g.left_usd + _EPS:
            _ledger("refuse", g, what=what, usd=round(amount, 4), est=True, reason="over the cap")
            return "", (f"est. {usd(amount)} is over what spend grant {g.id} has left "
                        f"({usd(g.left_usd)} of {usd(g.cap_usd)})")
        hold = "h-" + secrets.token_hex(6)
        g.reserved[hold] = {"usd": round(float(amount), 4), "what": what, "key": key, "ts": round(time.time(), 3)}
        _journal(g)
        _ledger("reserve", g, hold=hold, usd=round(amount, 4), est=True, what=what)
    return hold, ""


def settle(gid: str, hold: str, *, uncertain: bool = False) -> Optional[Grant]:
    """The request may have left: the held estimate is spent (``uncertain``
    when its answer was lost — counted, since the provider may have charged)."""
    with _LOCK:
        g = _LIVE.get(str(gid or ""))
        if g is None:
            return None
        held = g.reserved.pop(hold, None)
        if held is not None:
            amount = _num(held.get("usd"))
            g.spent_usd = round(g.spent_usd + amount, 4)
            g.spends.append({"usd": amount, "what": str(held.get("what") or ""), "est": True,
                             "uncertain": bool(uncertain), "key": str(held.get("key") or ""),
                             "ts": round(time.time(), 3)})
            _journal(g)
            _ledger("spend", g, hold=hold, usd=amount, est=True, uncertain=uncertain,
                    what=str(held.get("what") or ""))
        return _copy(g)


def release(gid: str, hold: str, why: str = "") -> Optional[Grant]:
    """The request provably never left: the held amount goes back."""
    with _LOCK:
        g = _LIVE.get(str(gid or ""))
        if g is None:
            return None
        held = g.reserved.pop(hold, None)
        if held is not None:
            _journal(g)
            _ledger("release", g, hold=hold, usd=_num(held.get("usd")), est=True,
                    what=str(held.get("what") or ""), reason=neutral(why, 160))
        return _copy(g)


def spend_line(g: Grant, amount: float, what: str, *, uncertain: bool = False) -> str:
    """``iris spent est. $0.80 of $3.00 (grok-video start …; this one est.
    $0.80, $2.20 left on grant g-…)`` — every amount a list-price estimate."""
    lost = " — its answer was lost, so it may have been charged and is counted" if uncertain else ""
    return (f"{g.seat} spent est. {usd(g.spent_usd)} of {usd(g.cap_usd)} ({neutral(what, 160)}; this one est. "
            f"{usd(amount)}, {usd(g.left_usd)} left on grant {g.id}){lost}")


def revoke(gid: str) -> tuple[Optional[Grant], str]:
    """The owner's revoke: no further spend (a call already in flight still
    settles). ``(grant, '')`` or ``(None|grant, why)``."""
    gid = str(gid or "").strip()
    if not is_grant_id(gid):
        return None, f"not a grant id: {neutral(gid, 40)!r} (/grants lists them)"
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


def end_for_ticket(ticket_id: str, seat: Optional[str] = None) -> tuple[Optional[Grant], str]:
    """Close every grant bound to this ticket (and *seat*, when named) as the
    ticket ends: ``(grant, note)`` — the one line the tape shows — or
    ``(None, '')`` when it held none. Idempotent."""
    found: Optional[Grant] = None
    with _LOCK:
        for g in _LIVE.values():
            if g.ticket != ticket_id or (seat is not None and g.seat != seat):
                continue
            if g.status == LIVE:
                g.status, g.ended_at, g.ended_why = ENDED, time.time(), "the ticket ended"
                _journal(g)
                _ledger("end", g)
            found = _copy(g)
    if found is None:
        return None, ""
    return found, ticket_note(found)


def ticket_note(g: Grant) -> str:
    on = ", ".join(shown_scope(k) for k in g.scope)
    n = len(g.spends)
    lost = sum(1 for s in g.spends if s.get("uncertain"))
    closed = "the grant is closed" if g.status == ENDED else f"the grant was {g.status}"
    unsure = f", {lost} with its answer lost" if lost else ""
    return (f"[spend] {g.seat} spent est. {usd(g.spent_usd)} of {usd(g.cap_usd)} on {on} "
            f"({n} paid call{'s' if n != 1 else ''}{unsure}); {usd(max(0.0, g.cap_usd - g.spent_usd))} unspent — "
            f"{closed} ({g.id})")


# --------------------------------------------------------------------------- #
#  A turn's grant
# --------------------------------------------------------------------------- #

def turn_grant(where: Any) -> Optional[Grant]:
    """The live grant for a turn (*where* is a ToolContext or a session): the
    id ``_run_in_house`` stamped, read from this process's registry, and only
    when it is still bound to that ticket AND that seat."""
    gid = str(getattr(where, "spend_grant", "") or "").strip()
    ticket = str(getattr(where, "spend_ticket", "") or "").strip()
    seat = str(getattr(where, "seat_name", "") or "").strip()
    if not gid or not ticket or not seat:
        return None
    g = load(gid)
    if g is None or g.ticket != ticket or g.seat != seat or not g.is_live():
        return None
    return g


def covered_tools(where: Any) -> frozenset:
    """The paid media tools a turn's live grant covers (its palette keeps these)."""
    g = turn_grant(where)
    return frozenset(k for k in (g.scope if g else []) if k in PAID_TOOLS)


@dataclass
class Hold:
    """A reservation on a turn's grant, finished once: :meth:`settle` when the
    request may have left, :meth:`release` only when it provably did not."""
    grant: str
    hold: str
    amount: float
    what: str
    done: bool = False

    def settle(self, *, uncertain: bool = False) -> str:
        if self.done:
            return ""
        self.done = True
        g = settle(self.grant, self.hold, uncertain=uncertain)
        return spend_line(g, self.amount, self.what, uncertain=uncertain) if g is not None else ""

    def release(self, why: str = "") -> None:
        if not self.done:
            self.done = True
            release(self.grant, self.hold, why)


def hold_for(where: Any, key: str, amount: Optional[float], what: str) -> tuple[Optional[Hold], str]:
    """Reserve on the turn's grant: ``(hold, '')``; ``(None, '')`` when the
    turn holds no grant (the caller refuses as it always did); ``(None, why)``
    when it holds one that does not allow this spend, or its grant was minted
    in another process (:data:`GRANT_AWAY`)."""
    away = str(getattr(where, "spend_away", "") or "").strip()
    gid = str(getattr(where, "spend_grant", "") or "").strip()
    if not gid:
        return None, away
    ticket = str(getattr(where, "spend_ticket", "") or "").strip()
    seat = str(getattr(where, "seat_name", "") or "").strip()
    if amount is None:
        return None, f"{shown_scope(key)} has no known price for this call — a grant spends only a price code computed"
    hold, why = reserve(gid, ticket, seat, key, float(amount), what)
    if not hold:
        return None, why
    return Hold(grant=gid, hold=hold, amount=float(amount), what=what), ""


def grant_refusal(why: str, description: str, est_cost: str) -> str:
    """The paid gate's line for a grant that does not allow this spend."""
    from xlii.tool_handlers.media import PAID_DOORS

    return f"refused: {why} — nothing was spent ({description}; est. {est_cost}). {PAID_DOORS}"
