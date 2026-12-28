"""Market venue helpers (classifieds Part II).

The venue is a room server and a wall. Agreement and payment happen
before the door. xlii never custodies value. Reputation is a count
against an OMEMO fingerprint: accepted / disputed / abandoned.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from xlii.atomicio import write_text_atomic
from xlii.farm import KIND_MARKET, JobError, JobResult, Ticket, utc_now, valid_job_id
from xlii.job_board import JobBoard


REP_FIELDS = ("accepted", "disputed", "abandoned")


def quarantine_dir(root: Path) -> Path:
    return Path(root) / "quarantine"


def rep_path(root: Path) -> Path:
    return Path(root) / "rep.json"


class RepStore:
    """accepted / disputed / abandoned per fingerprint."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._data: dict[str, dict[str, int]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            self._data = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._data = {}
            return
        out: dict[str, dict[str, int]] = {}
        if isinstance(raw, dict):
            for fp, row in raw.items():
                if not isinstance(row, dict):
                    continue
                out[str(fp)] = {k: int(row.get(k) or 0) for k in REP_FIELDS}
        self._data = out

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(self.path, json.dumps(self._data, indent=2) + "\n")

    def get(self, fingerprint: str) -> dict[str, int]:
        fp = (fingerprint or "").strip()
        row = self._data.get(fp) or {}
        return {k: int(row.get(k) or 0) for k in REP_FIELDS}

    def bump(self, fingerprint: str, field: str) -> dict[str, int]:
        fp = (fingerprint or "").strip()
        if not fp:
            raise JobError("reputation needs a fingerprint")
        if field not in REP_FIELDS:
            raise JobError(f"unknown rep field {field!r}")
        row = self._data.setdefault(fp, {k: 0 for k in REP_FIELDS})
        row[field] = int(row.get(field) or 0) + 1
        self._save()
        return self.get(fp)


# muc-wire-hygiene H2 — strip before the seat, quarantine past the line.
# OPERATOR DECIDES the line (cfg.hygiene_quarantine_credibility): the
# injection-class codepoints in a borrower's text, counted BEFORE the strip
# (an absolute count — after the default pack the count is zero by
# construction), at or above this routes the envelope to quarantine/
# instead of to the seat.
HYGIENE_QUARANTINE_CREDIBILITY = 3


def hygiene_threshold(cfg: Any) -> int:
    try:
        return max(1, int(getattr(cfg, "hygiene_quarantine_credibility", None) or HYGIENE_QUARANTINE_CREDIBILITY))
    except (TypeError, ValueError):
        return HYGIENE_QUARANTINE_CREDIBILITY


@dataclass
class HygieneGate:
    """What the strip did to a borrower's text before a seat saw it."""

    task: str
    accept: str
    context: str
    credibility: int                      # injection-class codepoints the strip removed
    applied: list = field(default_factory=list)
    quarantined: bool = False
    path: Optional[Path] = None

    @property
    def note(self) -> dict:
        return {"credibility": self.credibility, "stripped": list(self.applied),
                "hygiene_note": f"take note · credibility {self.credibility} · "
                                + ("quarantined" if self.quarantined else "stripped before the seat"),
                "quarantined": self.quarantined}


def gate_borrowed_text(ticket: Ticket, cfg: Any, board: Optional[JobBoard] = None) -> HygieneGate:
    """Run the default strip pack over the borrower's fields (task · accept ·
    context). Credibility at or above the operator's line: the envelope goes
    to quarantine/ with an owner-visible note and the seat never sees it;
    below it the stripped text goes through and the board's note says what
    was removed. Never raises."""
    try:
        from xlii.text_hygiene import credibility_of, strip_text
    except Exception:  # noqa: BLE001 — no hygiene module: the text passes as it came
        return HygieneGate(ticket.task, ticket.accept or "", ticket.context or "", 0)
    fields = {"task": ticket.task or "", "accept": ticket.accept or "", "context": ticket.context or ""}
    before = sum(credibility_of(v) for v in fields.values())
    clean: dict = {}
    applied: list = []
    for k, v in fields.items():
        out, labels = strip_text(v)
        clean[k] = out
        applied.extend(f"{k}: {lab}" for lab in labels if "unicode" in lab or "exotic" in lab)
    gate = HygieneGate(clean["task"], clean["accept"], clean["context"], before, applied)
    if before <= 0:
        return gate
    if before >= hygiene_threshold(cfg):
        gate.quarantined = True
        if board is not None:
            try:
                gate.path = quarantine_envelope(board, ticket, gate.note)
            except Exception:  # noqa: BLE001 — the refusal stands without the file
                gate.path = None
    if board is not None:
        try:
            board.note(ticket.id, gate.note)
        except Exception:  # noqa: BLE001
            pass
    return gate


def quarantine_envelope(board: JobBoard, ticket: Ticket, note: dict) -> Path:
    """Land an envelope the seat must not see as a document in quarantine/ —
    the ticket as it came, with the hygiene note. Never run."""
    board.ensure()
    qdir = quarantine_dir(board.root)
    qdir.mkdir(parents=True, exist_ok=True)
    if not valid_job_id(ticket.id):
        raise JobError(f"invalid job id {ticket.id!r}")
    dest = qdir / f"{ticket.id}.hygiene.json"       # its own name: never over a foreign result's doc
    doc = {"ticket": ticket.to_dict(), "quarantine": True, "status": "quarantined", "hygiene": dict(note)}
    write_text_atomic(dest, json.dumps(doc, indent=2) + "\n")
    return dest


def quarantined_result(ticket: Ticket, node: str, gate: HygieneGate) -> JobResult:
    """The board's record of a refusal: skipped, with the reason the owner reads."""
    return JobResult(
        id=ticket.id, status="skipped", node=node, job=ticket.job,
        reason=f"quarantined: credibility {gate.credibility} in the borrower's text (hygiene) — "
               f"see quarantine/{ticket.id}.hygiene.json",
        finished_at=utc_now(),
    )


def quarantine_result(board: JobBoard, ticket: Ticket, result: JobResult, *, room: str = "") -> Path:
    """Land a foreign result as a document. Never auto-fuse into done/."""
    board.ensure()
    qdir = quarantine_dir(board.root)
    qdir.mkdir(parents=True, exist_ok=True)
    if not valid_job_id(ticket.id):
        raise JobError(f"invalid job id {ticket.id!r}")
    dest = qdir / f"{ticket.id}.json"
    doc = result.to_dict()
    doc["ticket"] = ticket.to_dict()
    doc["quarantine"] = True
    clean_room = str(room or "").strip()
    if clean_room:
        doc["room"] = clean_room
    write_text_atomic(dest, json.dumps(doc, indent=2) + "\n")
    return dest


def is_foreign_market_result(ticket: Ticket, *, local: bool = False) -> bool:
    """True when a market result did not come out of this runtime.

    *local* is the producing code path's word (the node ran the ticket
    itself). Nothing on the wire — not JSON ``result.node``, not the MUC
    nick it arrived under — can make a market result local: nicks are
    reusable and JSON is unsigned. House results are never foreign.
    """
    if ticket.kind != KIND_MARKET:
        return False
    return not local


def load_quarantine(board: JobBoard, job_id: str) -> Optional[tuple[Ticket, JobResult]]:
    if not valid_job_id(job_id):
        return None
    path = quarantine_dir(board.root) / f"{job_id}.json"
    if not path.is_file():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    result = JobResult.from_dict(raw)
    ticket_raw = raw.get("ticket") if isinstance(raw.get("ticket"), dict) else raw
    ticket = Ticket.from_dict(ticket_raw)
    return ticket, result


def accept_quarantined(
    board: JobBoard,
    job_id: str,
    *,
    fingerprint: str,
    rep: Optional[RepStore] = None,
    room: str = "",
) -> dict[str, int]:
    """Poster accept: bump *accepted* for *fingerprint* and close the deal room
    associated with this quarantined answer (#51 point 3). Does not ambient-fuse."""
    found = load_quarantine(board, job_id)
    if found is None:
        raise JobError(f"no quarantined result {job_id}")
    deal_room = str(room or "").strip()
    if not deal_room:
        try:
            raw = json.loads((quarantine_dir(board.root) / f"{job_id}.json").read_text(encoding="utf-8"))
            deal_room = str(raw.get("room") or "").strip()
        except (OSError, json.JSONDecodeError):
            deal_room = ""
    store = rep or RepStore(rep_path(board.root))
    counts = store.bump(fingerprint, "accepted")
    if deal_room and is_deal_room(deal_room):
        close_deal_room(board.root, deal_room, reason="accepted")
    return counts


@dataclass(frozen=True)
class MarketWallRow:
    fingerprint: str
    offers: str
    gig: str
    rate: str
    accepted: int = 0
    disputed: int = 0
    abandoned: int = 0


def build_market_wall(
    offers: dict[str, dict[str, Any]],
    rep: Optional[RepStore] = None,
    *,
    fingerprint_for: Optional[dict[str, str]] = None,
) -> tuple[MarketWallRow, ...]:
    """Read-only wall: beacons + rep. Never tickets."""
    rows: list[MarketWallRow] = []
    fp_map = fingerprint_for or {}
    for node, data in sorted(offers.items()):
        fp = fp_map.get(node) or str(data.get("fingerprint") or node)
        allow = data.get("allowance") or {}
        est = allow.get("per_iter_est")
        rate = f"${est:g}/it" if est is not None else ""
        names = data.get("offers") or []
        if isinstance(names, str):
            names = [names]
        counts = rep.get(fp) if rep is not None else {k: 0 for k in REP_FIELDS}
        rows.append(MarketWallRow(
            fingerprint=fp,
            offers=",".join(str(x) for x in names),
            gig=str(data.get("gig") or ""),
            rate=rate,
            accepted=int(counts.get("accepted") or 0),
            disputed=int(counts.get("disputed") or 0),
            abandoned=int(counts.get("abandoned") or 0),
        ))
    return tuple(rows)


# Farm room privacy (#51, proposals/farm-room-privacy.md §7): blind_trust does
# NOT count as pinned for a deal — only an explicitly pinned TRUSTED device does.
PINNED_LEVELS = frozenset({"TRUSTED"})
TRUSTED_LEVELS = PINNED_LEVELS
DEAL_PREFIX = "deal-"
DEFAULT_DEAL_TTL_S = 7 * 24 * 3600  # 7 days default time limit on an open deal (#51 point 3)


def _iso_utc(epoch: float) -> str:
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(raw: Any) -> Optional[float]:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).timestamp()


def _omemo_state(state_file: Any) -> dict[str, Any]:
    try:
        data = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def pinned_jids(state_file: Any, *, blind_trust: bool = False) -> set[str]:
    """Bare JIDs that have at least one explicitly pinned (``TRUSTED``) device
    in *state_file*. ``BLINDLY_TRUSTED`` never counts, and when *blind_trust*
    is enabled on the house, nothing counts as pinned for a deal (#51).
    Dependency-free: reads the JSON store directly without importing ``omemo``."""
    if blind_trust or state_file is None:
        return set()
    out: set[str] = set()
    for key, level in _omemo_state(state_file).items():
        if not isinstance(key, str) or not key.startswith("/trust/") or level not in PINNED_LEVELS:
            continue
        parts = key.split("/", 3)
        if len(parts) != 4 or "@" not in parts[2]:
            continue
        out.add(parts[2].strip().lower())
    return out


def is_jid_pinned(jid: str, state_file: Any, *, blind_trust: bool = False) -> bool:
    """True only when *jid* has a pinned (``TRUSTED``) device and *blind_trust*
    is off."""
    if blind_trust:
        return False
    bare = str(jid or "").split("/", 1)[0].strip().lower()
    if not bare or "@" not in bare:
        return False
    if state_file is not None and bare in pinned_jids(state_file, blind_trust=False):
        return True
    return any(str(j).lower() == bare for j, _fp in trusted_devices(state_file))


def trusted_devices(state_file: Any) -> list[tuple[str, str]]:
    """``(bare JID, fingerprint)`` for every device this house has pinned
    (``TRUSTED`` only — never ``BLINDLY_TRUSTED``), read offline from its
    OMEMO state (the store ``xlii daemon trust`` pins into)."""
    import base64

    if state_file is None:
        return []
    try:
        from omemo import SessionManager
    except ImportError:
        return []
    out = []
    for key, level in _omemo_state(state_file).items():
        if not isinstance(key, str) or not key.startswith("/trust/") or level not in PINNED_LEVELS:
            continue
        parts = key.split("/", 3)
        if len(parts) != 4 or "@" not in parts[2]:
            continue
        try:
            fp = "".join(SessionManager.format_identity_key(base64.urlsafe_b64decode(parts[3])))
        except Exception:  # noqa: BLE001 — a key that will not read names nobody
            continue
        out.append((parts[2], fp))
    return out


def jid_for_fingerprint(fingerprint: str, state_file: Any, *, blind_trust: bool = False) -> str:
    """The bare JID whose pinned device has *fingerprint*; ``""`` when no
    pinned device has it, *blind_trust* is on, or two addresses do."""
    from xlii.daemon_gate import normalize_fingerprint

    if blind_trust:
        return ""
    try:
        fp = normalize_fingerprint(fingerprint)
    except ValueError:
        return ""
    jids = {jid for jid, got in trusted_devices(state_file) if got == fp}
    return jids.pop() if len(jids) == 1 else ""


def is_deal_room(room: str) -> bool:
    """A room ``create_deal_room`` makes: ``deal-…@host``."""
    local = str(room or "").split("@", 1)[0]
    return "@" in str(room or "") and local.startswith(DEAL_PREFIX) and len(local) > len(DEAL_PREFIX)


def invite_refusal(room: str, inviter: str, state_file: Any, *, blind_trust: bool = False) -> str:
    """Why this house does not join *room* on *inviter*'s invite ("" when it
    does): only a deal room, never under ``blind_trust``, and only from an
    address with a device this house explicitly pinned (``TRUSTED``)."""
    if not is_deal_room(room):
        return f"{room or 'a room'} is not a deal room"
    bare = str(inviter or "").split("/", 1)[0].strip().lower()
    if not bare or "@" not in bare:
        return "the invite names no inviter"
    if blind_trust:
        return (
            "blind_trust does not count as pinned for a deal — turn off [trust] blind_trust "
            f"and pin {bare} with `xlii daemon trust {bare} <fingerprint>`"
        )
    if not is_jid_pinned(bare, state_file, blind_trust=False):
        return f"{bare} has no device this house trusts (xlii daemon trust {bare} <fingerprint>)"
    return ""


def deal_rooms_path(board_root: Path) -> Path:
    return Path(board_root) / "deal_rooms.json"


def deal_rooms(board_root: Path) -> list[dict[str, Any]]:
    """The deal rooms this house has recorded (open or closed), oldest first."""
    try:
        rows = json.loads(deal_rooms_path(board_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and is_deal_room(str(r.get("room") or ""))] \
        if isinstance(rows, list) else []


def is_deal_room_open(
    row: dict[str, Any],
    *,
    now: Optional[float] = None,
    default_ttl_s: float = DEFAULT_DEAL_TTL_S,
) -> bool:
    """True when *row* is marked open AND within its time limit (#51 point 3).

    Checks ``expires_at`` first; for older rows without ``expires_at``, falls
    back to ``at + default_ttl_s``. An unparseable stamp fails closed.
    """
    if not isinstance(row, dict) or not row.get("open", True):
        return False
    t_now = time.time() if now is None else float(now)
    exp = row.get("expires_at")
    if exp is not None and str(exp).strip():
        exp_epoch = _parse_utc(exp)
        return exp_epoch is not None and t_now < exp_epoch
    at_raw = row.get("at")
    if at_raw is not None and str(at_raw).strip():
        at_epoch = _parse_utc(at_raw)
        if at_epoch is None:
            return False
        return t_now < (at_epoch + float(default_ttl_s))
    return True


def open_deal_rooms(board_root: Path, *, now: Optional[float] = None) -> list[dict[str, Any]]:
    """Only currently open, unexpired deal rooms."""
    return [r for r in deal_rooms(board_root) if is_deal_room_open(r, now=now)]


def deal_peer_for_room(board_root: Path, room: str, *, now: Optional[float] = None) -> str:
    """The peer bare JID for an open deal room *room*, or ``""`` when no open
    deal is recorded for it."""
    target = str(room or "").strip().lower()
    if not target:
        return ""
    for row in open_deal_rooms(board_root, now=now):
        if str(row.get("room") or "").strip().lower() == target:
            peer = str(row.get("peer") or row.get("inviter") or "").split("/", 1)[0].strip().lower()
            if peer and "@" in peer:
                return peer
    return ""


def open_deal_rooms_for_peer(board_root: Path, peer_jid: str, *, now: Optional[float] = None) -> list[str]:
    """Open, unexpired deal room addresses recorded with *peer_jid* (bare, case-insensitive)."""
    bare = str(peer_jid or "").split("/", 1)[0].strip().lower()
    if not bare or "@" not in bare:
        return []
    out: list[str] = []
    for row in open_deal_rooms(board_root, now=now):
        peer = str(row.get("peer") or row.get("inviter") or "").split("/", 1)[0].strip().lower()
        if peer == bare:
            out.append(str(row.get("room") or "").strip())
    return out


def remember_deal_room(
    board_root: Path,
    room: str,
    inviter: str,
    *,
    role: str = "seller",
    ttl_s: float = DEFAULT_DEAL_TTL_S,
    now: Optional[float] = None,
) -> bool:
    """Keep *room* as an open deal with *inviter*/*peer* and a time limit
    (``expires_at``) so a watch/daemon joins it and the deal door recognizes
    the peer only while open and unexpired. False when already recorded open."""
    if isinstance(ttl_s, bool) or not math.isfinite(float(ttl_s)) or float(ttl_s) <= 0:
        raise ValueError("deal room ttl_s must be a finite positive number")
    t_now = time.time() if now is None else float(now)
    at_iso = _iso_utc(t_now)
    exp_iso = _iso_utc(t_now + float(ttl_s))
    bare = str(inviter or "").split("/", 1)[0].strip().lower()
    rows = deal_rooms(board_root)
    for row in rows:
        if row.get("room") == room:
            if is_deal_room_open(row, now=t_now):
                return False
            row["open"] = True
            row["inviter"] = bare
            row["peer"] = bare
            row["role"] = role
            row["at"] = at_iso
            row["expires_at"] = exp_iso
            row.pop("closed_at", None)
            row.pop("close_reason", None)
            Path(board_root).mkdir(parents=True, exist_ok=True)
            write_text_atomic(deal_rooms_path(board_root), json.dumps(rows, indent=2))
            return True
    rows.append({
        "room": room,
        "inviter": bare,
        "peer": bare,
        "role": role,
        "open": True,
        "at": at_iso,
        "expires_at": exp_iso,
    })
    Path(board_root).mkdir(parents=True, exist_ok=True)
    write_text_atomic(deal_rooms_path(board_root), json.dumps(rows, indent=2))
    return True


def close_deal_room(board_root: Path, room: str, *, reason: str = "closed") -> bool:
    """Close a deal room so the daemon's deal door no longer decrypts for it."""
    rows = deal_rooms(board_root)
    changed = False
    target = str(room or "").strip().lower()
    for row in rows:
        if str(row.get("room") or "").strip().lower() == target and row.get("open", True):
            row["open"] = False
            row["closed_at"] = utc_now()
            row["close_reason"] = str(reason or "closed")
            changed = True
    if not changed:
        return False
    Path(board_root).mkdir(parents=True, exist_ok=True)
    write_text_atomic(deal_rooms_path(board_root), json.dumps(rows, indent=2))
    return True


def expire_deal_rooms(board_root: Path, *, now: Optional[float] = None) -> list[str]:
    """Persist ``open=False`` on every deal room whose time limit has passed.
    Returns the room addresses closed."""
    t_now = time.time() if now is None else float(now)
    rows = deal_rooms(board_root)
    closed: list[str] = []
    for row in rows:
        if row.get("open", True) and not is_deal_room_open(row, now=t_now):
            row["open"] = False
            row["closed_at"] = _iso_utc(t_now)
            row["close_reason"] = "expired"
            closed.append(str(row.get("room") or ""))
    if closed:
        Path(board_root).mkdir(parents=True, exist_ok=True)
        write_text_atomic(deal_rooms_path(board_root), json.dumps(rows, indent=2))
    return closed


async def create_deal_room(
    xmpp: Any, venue: str, fingerprint: str, *, nick: str = "throne",
    state_file: Any = None, blind_trust: bool = False, board_root: Optional[Path] = None,
    ttl_s: float = DEFAULT_DEAL_TTL_S,
) -> str:
    """Open a two-party deal room and invite the peer (XEP-0045).

    Both a 64-hex OMEMO fingerprint AND a bare JID (``name@host``) require a
    pinned (``TRUSTED``) device in *state_file* with *blind_trust* off (#51 §7);
    an unpinned peer or a ``blind_trust`` house is refused before any room is
    made. When *board_root* is given, records the open deal room for the buyer.
    """
    fp = (fingerprint or "").strip()
    venue = (venue or "").strip()
    if not xmpp or not venue or not fp:
        raise RuntimeError("invite requires xmpp, venue, and fingerprint")
    if blind_trust:
        raise RuntimeError(
            "blind_trust does not count as pinned for a deal — turn off [trust] blind_trust "
            "and pin the peer first with `xlii daemon trust <jid> <fingerprint>`; nothing was made or sent"
        )
    if "@" in fp:
        to = fp.split("/", 1)[0].strip().lower()
        if state_file is None or not is_jid_pinned(to, state_file, blind_trust=False):
            raise RuntimeError(
                f"{to} has no pinned device this house trusts: pin it first with "
                f"`xlii daemon trust {to} <fingerprint>`; nothing was made or sent"
            )
        tag = to.split("@", 1)[0]
    else:
        to = jid_for_fingerprint(fp, state_file, blind_trust=False) if state_file is not None else ""
        if not to:
            raise RuntimeError("no device this house trusts has that fingerprint: pin it first with "
                               "`xlii daemon trust <jid> <fingerprint>`; nothing was made or sent")
        tag = fp
    try:
        muc = xmpp["xep_0045"]
    except Exception as e:
        raise RuntimeError(f"invite: no XEP-0045 plugin ({e})") from e
    local = DEAL_PREFIX + "".join(c for c in tag.lower() if c.isalnum())[:12]
    if "@" in venue:
        host = venue.split("@", 1)[1]
    else:
        host = venue
    room = f"{local}@{host}"
    await muc.join_muc_wait(room, nick, maxstanzas=0, timeout=30)
    invite = getattr(muc, "invite", None)
    if callable(invite):
        invite(room, to)
    if board_root is not None:
        remember_deal_room(board_root, room, to, role="buyer", ttl_s=ttl_s)
    return room
