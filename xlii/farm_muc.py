"""Farm MUC envelopes + in-room claim ledger.

MUC is not OMEMO. Trust is members-only on the hub. The file board remains
the local mirror so ``xlii job ls`` works on any box that saw the room.

Claim is first-writer-wins by ``at`` then node name, with a short grace
window on the wire (see ``CLAIM_GRACE_S``) so two joiners don't both run.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from typing import Any, Optional

from xlii.farm import JobResult, Ticket, utc_now


FARM_KIND = "xlii.farm"
FARM_DIRECT_KIND = "xlii.farm.direct"
OP_AD = "ad"
OP_CLAIM = "claim"
OP_RESULT = "result"
OP_RESULT_PTR = "result_ptr"
OP_CANCEL = "cancel"
OP_BENCH = "bench"
OP_OFFER = "offer"
CLAIM_GRACE_S = 2.0
RESULT_PTR_VERSION = 2

# Board-steering ops. Honored only when the caller vouches that the sender
# is a MUC owner. JSON ``by`` / ``from`` / ``posted_by`` are informational.
STEER_OPS = frozenset({OP_AD, OP_CANCEL, OP_BENCH})

KNOWN_OPS = frozenset({OP_AD, OP_CLAIM, OP_RESULT, OP_RESULT_PTR, OP_CANCEL, OP_BENCH, OP_OFFER})
DIRECT_KNOWN_OPS = frozenset({OP_RESULT})

# ``nick``: a lent seat's own room nick, its address's localpart (seat-jids S3c)
_OFFER_SEAT_KEYS = frozenset({"id", "job", "skills", "specialty", "hire", "nick"})
_FORBIDDEN_SEAT_KEYS = frozenset({
    "api_key", "api_key_env", "collection_id", "power", "dark", "live", "cap",
})


class OfferSeatError(ValueError):
    """Refused seat row on an offer beacon."""


def encode_ad(ticket: Ticket) -> str:
    return json.dumps({"xlii": FARM_KIND, "op": OP_AD, "ticket": ticket.to_dict()})


def encode_claim(*, job_id: str, node: str, at: str = "", house: str = "") -> str:
    """*house*: a lent seat claims under its own nick (``node``) and names the
    machine whose offer vouches for it (seat-jids S3c)."""
    data = {
        "xlii": FARM_KIND,
        "op": OP_CLAIM,
        "id": job_id,
        "node": node,
        "at": at or utc_now(),
    }
    if house:
        data["house"] = house
    return json.dumps(data)


def encode_result(result: JobResult, *, house: str = "") -> str:
    data: dict[str, Any] = {"xlii": FARM_KIND, "op": OP_RESULT, "result": result.to_dict()}
    if house:
        data["house"] = house
    return json.dumps(data)


def direct_result_sha256(result: JobResult | dict[str, Any], *, nonce: str = "") -> str:
    """Salted SHA-256 over the canonical result payload (proposals/farm-room-privacy.md).

    The random *nonce* travels ONLY inside the 1:1 OMEMO message, never in the
    MUC pointer, so a hub cannot brute-force short answers from the pointer's hash.
    """
    rdict = result.to_dict() if isinstance(result, JobResult) else dict(result or {})
    canon = json.dumps({"nonce": str(nonce or ""), "result": rdict}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def encode_result_pointer(
    result: JobResult,
    *,
    sha256: str = "",
    house: str = "",
    status: str = "",
) -> str:
    """Thin MUC pointer (``op: "result_ptr"``, v2): carries ONLY status and
    digest — NEVER ``text``, ``reason``, ``brain``, ``route``, ``proposals``,
    ``spend_note``, or ``spent_usd``. Uses a distinct op so older nodes ignore
    it instead of settling ``done/`` with blank text."""
    data: dict[str, Any] = {
        "xlii": FARM_KIND,
        "op": OP_RESULT_PTR,
        "v": RESULT_PTR_VERSION,
        "id": result.id,
        "status": status or result.status,
        "node": result.node,
        "job": result.job,
        "finished_at": result.finished_at,
        "delivery": "omemo",
        "sha256": str(sha256 or ""),
    }
    if house:
        data["house"] = house
    return json.dumps(data)


def encode_direct_result(
    result: JobResult,
    *,
    room: str = "",
    house: str = "",
    nonce: str = "",
) -> tuple[str, str]:
    """Build the 1:1 OMEMO ``xlii.farm.direct`` result envelope and its salted
    SHA-256 digest. Returns ``(json_body, sha256)``."""
    salt = str(nonce or "") or secrets.token_hex(16)
    digest = direct_result_sha256(result, nonce=salt)
    data: dict[str, Any] = {
        "xlii": FARM_DIRECT_KIND,
        "op": OP_RESULT,
        "v": RESULT_PTR_VERSION,
        "room": str(room or "").strip(),
        "nonce": salt,
        "result": result.to_dict(),
    }
    if house:
        data["house"] = house
    return json.dumps(data), digest


def parse_direct_result(text: str) -> Optional[dict[str, Any]]:
    """Parse a 1:1 OMEMO ``xlii.farm.direct`` envelope. Only ``op == 'result'``
    is accepted in P1; anything else returns ``None``."""
    raw = (text or "").strip()
    if not raw.startswith("{"):
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("xlii") != FARM_DIRECT_KIND:
        return None
    op = str(data.get("op") or "").strip()
    if op not in DIRECT_KNOWN_OPS:
        return None
    rraw = data.get("result")
    if not isinstance(rraw, dict):
        return None
    try:
        result = JobResult.from_dict(rraw)
    except Exception:  # noqa: BLE001
        return None
    if not result.id:
        return None
    nonce = str(data.get("nonce") or "")
    return {
        "op": op,
        "room": str(data.get("room") or "").strip(),
        "house": str(data.get("house") or "").strip(),
        "nonce": nonce,
        "result": result,
        "sha256": direct_result_sha256(result, nonce=nonce),
    }


def encode_cancel(*, job_id: str, by: str = "") -> str:
    return json.dumps({
        "xlii": FARM_KIND,
        "op": OP_CANCEL,
        "job_id": job_id,
        "by": by,
    })


def encode_bench(*, node: str, by: str = "", until: str = "") -> str:
    data: dict[str, Any] = {
        "xlii": FARM_KIND,
        "op": OP_BENCH,
        "node": node,
        "by": by,
    }
    if until:
        data["until"] = until
    return json.dumps(data)


def _validate_offer_seats(seats: list[dict[str, Any]]) -> None:
    for i, row in enumerate(seats):
        if not isinstance(row, dict):
            raise OfferSeatError(f"seats[{i}] must be an object")
        for key in row:
            if key in _FORBIDDEN_SEAT_KEYS:
                raise OfferSeatError(f"seats[{i}] refuses forbidden key {key!r}")
            if key not in _OFFER_SEAT_KEYS:
                raise OfferSeatError(f"seats[{i}] unknown key {key!r}")
        for val in row.values():
            if isinstance(val, str) and ("/" in val or "~" in val):
                raise OfferSeatError(f"seats[{i}] refuses path-like value {val!r}")


def encode_offer(
    *,
    node: str,
    offers: list[str],
    gig: str = "",
    busy: bool = False,
    allowance: Optional[dict[str, Any]] = None,
    specialty: str = "",
    skills: Optional[list[str]] = None,
    seats: Optional[list[dict[str, Any]]] = None,
) -> str:
    data: dict[str, Any] = {
        "xlii": FARM_KIND,
        "op": OP_OFFER,
        "node": node,
        "offers": list(offers),
        "busy": bool(busy),
        "allowance": dict(allowance or {}),
    }
    if gig:
        data["gig"] = gig
    if specialty:
        data["specialty"] = specialty
    if skills:
        data["skills"] = list(skills)
    if seats is not None:
        _validate_offer_seats(seats)
        data["seats"] = list(seats)
    return json.dumps(data)


def parse_farm_body(text: str) -> Optional[tuple[str, dict[str, Any]]]:
    raw = (text or "").strip()
    if not raw.startswith("{"):
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("xlii") != FARM_KIND:
        return None
    op = str(data.get("op") or "").strip()
    if op not in KNOWN_OPS:
        return None
    return op, data


def envelope_text(op: str, data: dict[str, Any]) -> tuple[str, str]:
    """``(ident, text)`` — the envelope's identity and every text field a
    human reviewer reads, joined; what the hygiene counter scans (H1)."""
    data = data or {}
    if op == OP_AD:
        t = data.get("ticket") if isinstance(data.get("ticket"), dict) else data
        return str(t.get("id") or ""), " ".join(str(t.get(k) or "") for k in ("task", "context", "accept", "job"))
    if op == OP_CLAIM:
        return f"{data.get('id') or ''}@{data.get('node') or ''}", str(data.get("node") or "")
    if op == OP_RESULT:
        r = data.get("result") if isinstance(data.get("result"), dict) else data
        return str(r.get("id") or ""), " ".join(str(r.get(k) or "") for k in ("text", "reason", "node"))
    if op == OP_RESULT_PTR:
        return str(data.get("id") or ""), str(data.get("node") or "")
    if op == OP_OFFER:
        bits = [str(data.get("node") or ""), str(data.get("gig") or ""), str(data.get("specialty") or "")]
        for k in ("offers", "skills"):
            v = data.get(k)
            bits.extend(str(x) for x in (v if isinstance(v, list) else [v] if v else []))
        for seat in data.get("seats") or []:
            if isinstance(seat, dict):
                bits.extend(str(seat.get(k) or "") for k in ("id", "job", "skills", "specialty"))
        return str(data.get("node") or ""), " ".join(b for b in bits if b)
    if op == OP_BENCH:
        return str(data.get("node") or ""), str(data.get("node") or "")
    return "", ""


def _parse_at(raw: str) -> datetime:
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class RoomLedger:
    """In-memory view of ads / claims / results seen in the room (or tests)."""

    def __init__(self) -> None:
        self.ads: dict[str, Ticket] = {}
        self.claims: dict[str, list[tuple[str, str]]] = {}  # id -> [(at, node)]
        self.results: dict[str, JobResult] = {}
        self.result_pointers: dict[str, dict[str, Any]] = {}  # id -> thin pointer dict
        self.cancelled: set[str] = set()
        self.benched: dict[str, str] = {}  # node -> until ("" = until further notice)
        self.offers: dict[str, dict[str, Any]] = {}  # node -> last offer envelope
        # muc-wire-hygiene H1: credibility notes on envelopes whose text carried
        # injection-class Unicode — keyed "<op>:<ident>", note-only, never stripped
        self.notes: dict[str, dict[str, Any]] = {}

    def apply_body(self, text: str, *, owner: bool = False) -> Optional[str]:
        """Apply a farm envelope.

        Steer ops (``ad`` / ``cancel`` / ``bench``) are no-ops unless *owner*
        is true. The caller must have checked MUC affiliation — JSON ``by``
        is never authority.
        """
        parsed = parse_farm_body(text)
        if parsed is None:
            return None
        op, data = parsed
        if op in STEER_OPS and not owner:
            return None
        self._take_note(op, data)
        self._near_match(op, data)
        if op == OP_AD:
            ticket = Ticket.from_dict(data.get("ticket") or data)
            self.ads[ticket.id] = ticket
        elif op == OP_CLAIM:
            job_id = str(data.get("id") or "").strip()
            node = str(data.get("node") or "").strip()
            at = str(data.get("at") or utc_now())
            if job_id and node:
                self.claims.setdefault(job_id, []).append((at, node))
        elif op == OP_RESULT:
            result = JobResult.from_dict(data.get("result") or data)
            if result.id:
                self.results[result.id] = result
        elif op == OP_RESULT_PTR:
            job_id = str(data.get("id") or "").strip()
            if job_id and job_id not in self.result_pointers:
                self.result_pointers[job_id] = dict(data)
        elif op == OP_CANCEL:
            job_id = str(data.get("job_id") or "").strip()
            if job_id:
                self.cancelled.add(job_id)
        elif op == OP_BENCH:
            node = str(data.get("node") or "").strip()
            if node:
                self.benched[node] = str(data.get("until") or "")
        elif op == OP_OFFER:
            node = str(data.get("node") or "").strip()
            if node:
                self.offers[node] = data
        return op

    def _take_note(self, op: str, data: dict[str, Any]) -> None:
        """Run the hygiene counter over the envelope's text fields (the ad's
        task, a claim's node, an offer's seats, a result's text) and keep a
        take-note when any carries injection-class Unicode. Note-only: the
        envelope is applied as it came; the board shows the note."""
        ident, text = envelope_text(op, data)
        if not ident or not text:
            return
        try:
            from xlii.text_hygiene import enrich_meta

            meta = enrich_meta({}, text, source=f"farm {op}")
        except Exception:  # noqa: BLE001 — the counter is a courtesy; the wire goes on
            return
        if meta.get("credibility"):
            self.notes[f"{op}:{ident}"] = {"op": op, "id": ident, **meta}

    def note_for(self, op: str, ident: str) -> Optional[dict[str, Any]]:
        return self.notes.get(f"{op}:{ident}")

    def _known_names(self) -> set[str]:
        """Names a sender could be imitating: nodes seen offering or
        claiming in this room, and the roster's seats (best-effort)."""
        names: set[str] = set(self.offers)
        for rows in self.claims.values():
            names.update(node for _, node in rows)
        try:
            from xlii.roster import load_roster

            names.update(load_roster().seats)
        except Exception:  # noqa: BLE001 — no roster: the room's own names suffice
            pass
        return names

    def _near_match(self, op: str, data: dict[str, Any]) -> None:
        """muc-wire-hygiene H3: a claim or offer whose node name skeleton-
        matches a *different* known name (Cyrillic а for Latin a) earns a
        near-match warning. A warning, never a block — fingerprints stay the
        only identity that counts."""
        if op not in (OP_CLAIM, OP_OFFER):
            return
        node = str((data or {}).get("node") or "").strip()
        if not node:
            return
        try:
            from xlii.text_hygiene import near_match

            like = near_match(node, self._known_names() - {node})
        except Exception:  # noqa: BLE001
            return
        if like:
            ident, _ = envelope_text(op, data)
            self.notes[f"nearmatch:{op}:{ident}"] = {
                "op": op, "id": ident, "looks_like": like,
                "warning": f"near-match · {node!r} looks like {like!r} — not the same name",
            }

    def warning_for(self, op: str, ident: str) -> Optional[dict[str, Any]]:
        return self.notes.get(f"nearmatch:{op}:{ident}")

    def is_cancelled(self, job_id: str) -> bool:
        return job_id in self.cancelled

    def is_benched(self, node: str) -> bool:
        return node in self.benched

    def winner(self, job_id: str, *, now: Optional[datetime] = None) -> Optional[str]:
        ticket = self.ads.get(job_id)
        rows = list(self.claims.get(job_id) or [])
        if not rows:
            return None
        now = now or datetime.now(timezone.utc)
        ttl = ticket.claim_ttl_s if ticket is not None else 300
        live: list[tuple[datetime, str]] = []
        for at, node in rows:
            when = _parse_at(at)
            if (now - when).total_seconds() <= ttl:
                live.append((when, node))
        if not live:
            return None
        live.sort(key=lambda r: (r[0], r[1]))
        return live[0][1]

    def open_tickets(self) -> list[Ticket]:
        out: list[Ticket] = []
        for ticket in self.ads.values():
            if ticket.id in self.cancelled:
                continue
            if ticket.id in self.results or ticket.id in self.result_pointers:
                continue
            if self.winner(ticket.id):
                continue
            out.append(ticket)
        return out
