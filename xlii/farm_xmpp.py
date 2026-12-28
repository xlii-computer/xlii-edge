"""XMPP MUC adapter for farm tickets. Requires the ``[daemon]`` extra.

Joins a members-only room as the node's daemon JID (same identity as
``xlii daemon``). Groupchat is plaintext on the hub — not OMEMO.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.daemon_gate import DEFAULT_CONFIG_PATH, DaemonConfig
from xlii.farm import (
    KIND_HOUSE,
    KIND_MARKET,
    JobResult,
    Ticket,
    job_allowance,
    job_board_root,
    job_gig,
    job_muc_room,
    job_node_name,
    job_offers,
    job_skills,
    job_specialty,
    skip_reason,
)
from xlii.farm_muc import (
    CLAIM_GRACE_S,
    OP_AD,
    OP_BENCH,
    OP_CANCEL,
    OP_CLAIM,
    OP_OFFER,
    OP_RESULT,
    OP_RESULT_PTR,
    STEER_OPS,
    RoomLedger,
    encode_ad,
    encode_bench,
    encode_cancel,
    encode_claim,
    encode_direct_result,
    encode_offer,
    encode_result_pointer,
    parse_direct_result,
    parse_farm_body,
)
from xlii.job_board import JobBoard
from xlii.job_run import run_ticket


log = logging.getLogger("xlii.farm")


def _password(env: str, jid: str = "") -> str:
    """The XMPP password: with ``jid``, the vault's house slot first
    (:func:`xlii.jid_house.account_password` — the daemon's own order); then
    the environment, then the owner's own env files
    (``fabric.env``, ``daemon.env`` — what the daemon itself reads). An
    ``xlii ask`` turn the daemon starts runs on a scrubbed env (security audit
    2026-11 S3), so the farm room's ad reads the file, never an inherited
    secret (2026-11-01: the ad lost XMPP_THRONE_PASSWORD)."""
    if jid:
        from xlii.jid_house import account_password

        return account_password(jid, env, env_files=True).value
    got = os.environ.get(env, "").strip()
    if got:
        return got
    try:
        from xlii.daemon_lifecycle import env_file_candidates, parse_export_env_file

        for f in env_file_candidates():
            val = parse_export_env_file(f).get(env, "").strip()
            if val:
                return val
    except Exception:  # noqa: BLE001 — no file: the caller says the env is unset
        pass
    return ""


def _creds(config_path: Optional[Path] = None) -> tuple[DaemonConfig, str]:
    """Daemon.toml first; Face ``[remote]`` on the throne if no daemon file."""
    path = Path(config_path or DEFAULT_CONFIG_PATH).expanduser()
    if not path.exists():
        face = Path.home() / ".config" / "xlii" / "face.toml"
        if face.exists():
            import tomllib
            data = tomllib.loads(face.read_text())
            remote = data.get("remote") or {}
            jid = str(remote.get("jid") or "").strip()
            env = str(remote.get("password_env") or "XMPP_THRONE_PASSWORD")
            password = _password(env, jid)
            if not jid or not password:
                raise RuntimeError(
                    f"face.toml [remote] missing jid, or no password for it in the vault (xlii:xmpp), {env}, fabric.env or daemon.env"
                )
            node = str(remote.get("node_name") or "throne").strip() or "throne"
            cfg = DaemonConfig(
                jid=jid,
                password_env=env,
                state_file=Path.home() / ".config" / "xlii" / "face-remote-omemo-state.json",
                verbs_dir=Path.home() / ".config" / "xlii" / "verbs",
                audit_log=Path.home() / ".local" / "share" / "xlii" / "daemon-audit.log",
                allowed_jids=list(remote.get("allowed_jids") or []),
                max_per_minute=10,
                lockout_threshold=5,
                lockout_duration_s=300,
                fallback_enabled=False,
                fallback_workspace="",
                node_name=node,
            )
            return cfg, password
        raise RuntimeError(f"no daemon.toml at {path} and no face.toml")
    cfg = DaemonConfig.load(path)
    password = _password(cfg.password_env, cfg.jid)
    if not password:
        raise RuntimeError(
            f"no XMPP password for {cfg.jid}: not in the vault (xlii:xmpp), and {cfg.password_env} is set in neither the env nor fabric.env / daemon.env (daemon.toml)"
        )
    return cfg, password


def seat_nick(seat: str) -> str:
    """A seat's own room nick: its address's localpart (seat-jids S3c), or
    ``""`` when it has no address."""
    try:
        from xlii.config import GlobalConfig
        from xlii.jid_house import seat_jid

        jid = seat_jid(GlobalConfig.load(), seat)
    except Exception:  # noqa: BLE001 — no house, no nick
        return ""
    return jid.split("@", 1)[0] if jid else ""


def room_seats_path(board_root: Path) -> Path:
    return Path(board_root) / "room_seats.json"


def room_seat_holder(board_root: Path, seat: str) -> str:
    """The other machine that lends *seat*, from its last offer, or ``""``."""
    import json

    try:
        data = json.loads(room_seats_path(board_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    row = data.get(seat) if isinstance(data, dict) else None
    return str((row or {}).get("node") or "") if isinstance(row, dict) else ""


# Ops whose JSON ``node`` names the sender. Only honoured when the MUC
# occupant nick (the resource the service put on the stanza) says the same.
IDENTITY_OPS = frozenset({OP_OFFER, OP_RESULT, OP_RESULT_PTR, OP_CLAIM})


def _house_vouched(data: dict[str, Any], from_nick: str, ledger: Optional[RoomLedger]) -> bool:
    """A claim or result that names a ``house`` (a lent seat speaking for
    itself, seat-jids S3c) counts only when that house's own offer — vouched
    under the house's nick — lists the sender's nick among its seats. One
    that names no house is a machine speaking: the nick rule alone."""
    house = str((data or {}).get("house") or "").strip()
    if not house:
        return True
    offer = (ledger.offers.get(house) if ledger is not None else None) or {}
    nicks = {str((row or {}).get("nick") or "") for row in (offer.get("seats") or []) if isinstance(row, dict)}
    return bool(from_nick) and from_nick in nicks


def _claimed_node(data: dict[str, Any], op: str) -> str:
    if op == OP_RESULT:
        raw = data.get("result") if isinstance(data.get("result"), dict) else data
        return str((raw or {}).get("node") or "").strip()
    return str((data or {}).get("node") or "").strip()


def _node_vouched(claimed: str, from_nick: str) -> bool:
    """Occupant nick present and equal to the claimed node. Empty → False."""
    nick = (from_nick or "").strip()
    node = (claimed or "").strip()
    return bool(nick and node and nick == node)


def _trusted_result_ticket(
    result: Any,
    *,
    ledger: Optional[RoomLedger],
    board: JobBoard,
) -> Optional[Ticket]:
    """Kind and identity come from the room ad (ledger), then the file board.

    A missing ad is not an invitation to synthesize an advisory ticket —
    that would send unknown market results into ``done/``.
    """
    if ledger is not None:
        ticket = ledger.ads.get(result.id)
        if ticket is not None:
            return ticket
    found = board.get(result.id)
    if found is not None:
        return found[1]
    return None


def _mirror(
    board: JobBoard,
    op: str,
    data: dict[str, Any],
    *,
    ledger: Optional[RoomLedger] = None,
    from_nick: str = "",
    local: bool = False,
) -> None:
    """Keep the local file board in sync so ``xlii job ls`` works.

    *local* is true only for results this runtime produced itself. A result
    read from the room is never local, whatever nick it arrived under —
    nicks are reusable, so ``from_nick == self.node`` proves nothing about
    who did the work.
    """
    board.ensure()
    try:
        def _land_note(op_: str, ident: str, job_id: str) -> None:
            # muc-wire-hygiene H1: a take-note on this envelope lands beside the job —
            # only for an envelope the board trusts (an ad of its own, a claim on a
            # known ad, a result with a trusted ad), never for a fabricated id
            if ledger is None:
                return
            note = dict(ledger.note_for(op_, ident) or {})
            warn = ledger.warning_for(op_, ident) if op_ == OP_CLAIM else None
            if warn:
                note.update(warning=warn["warning"], looks_like=warn["looks_like"], op=op_)
            if note:
                board.note(job_id, note)

        from xlii.farm_muc import envelope_text

        ident, _ = envelope_text(op, data)
        if op == OP_CLAIM:
            job_id = ident.rsplit("@", 1)[0]
            if ledger is not None and job_id in ledger.ads:
                _land_note(op, ident, job_id)
        if op == OP_AD:
            _land_note(op, ident, ident)
            ticket = Ticket.from_dict(data.get("ticket") or data)
            if board.get(ticket.id) is None:
                board.post(ticket)
        elif op == OP_RESULT:
            from xlii.farm_market import is_foreign_market_result, quarantine_result

            result = JobResult.from_dict(data.get("result") or data)
            if from_nick and not (_node_vouched(result.node, from_nick)
                                  and _house_vouched(data, from_nick, ledger)):
                return
            ticket = _trusted_result_ticket(result, ledger=ledger, board=board)
            if ticket is None:
                log.warning(
                    "farm board mirror: unknown result %s refused (no trusted ad)",
                    result.id,
                )
                return
            _land_note(op, ident, ticket.id)
            found = board.get(ticket.id)
            if found is not None and found[0] == "done":
                # First result settled it. The room's echo of our own result,
                # a replay after restart, or a late spoof never rewrites done/.
                return
            if is_foreign_market_result(ticket, local=local):
                quarantine_result(board, ticket, result)
                return
            board.complete(ticket, result)
        elif op == OP_RESULT_PTR:
            # Thin pointer (proposals/farm-room-privacy.md): never settles done/
            # or quarantine/ by itself — the 1:1 OMEMO direct result carries the
            # deliverable and completes or quarantines the ticket.
            job_id = str(data.get("id") or "").strip()
            if job_id and ledger is not None and job_id in ledger.ads:
                _land_note(op, ident, job_id)
        elif op == OP_CANCEL:
            job_id = str(data.get("job_id") or "").strip()
            if job_id:
                board.cancel(job_id)
    except Exception as e:
        log.warning("farm board mirror failed: %s: %s", type(e).__name__, e)


def ingest_direct_result(
    body: str,
    *,
    sender: str,
    board: JobBoard,
    deal: bool,
    allowed_rooms: Any = (),
    ledger: Optional[RoomLedger] = None,
) -> tuple[bool, str]:
    """Ingest a 1:1 OMEMO-decrypted ``xlii.farm.direct`` result (#51 P1).

    * ``deal=True`` (the daemon's deal door): accepts ONLY ``op == 'result'``
      for an open deal room listed in *allowed_rooms* and a known ``KIND_MARKET``
      ticket; lands foreign market results in ``quarantine/`` (M7).
    * ``deal=False`` (house room node/throne lane): accepts a result for a known
      ticket on the board/ledger and completes ``done/`` (or ``quarantine/`` for
      foreign market tickets).
    * If a room pointer (``OP_RESULT_PTR``) already recorded a non-empty
      ``sha256`` for this ticket, the decrypted payload's salted ``sha256`` must
      match or it is refused.
    """
    from xlii.farm_market import is_deal_room, is_foreign_market_result, quarantine_result

    parsed = parse_direct_result(body)
    if parsed is None:
        return False, "not a farm direct result"
    result: JobResult = parsed["result"]
    room = str(parsed.get("room") or "").strip()
    digest = str(parsed.get("sha256") or "")

    if deal:
        rooms_ok = {str(r).strip().lower() for r in (allowed_rooms or ()) if str(r).strip()}
        if not room or not is_deal_room(room) or room.lower() not in rooms_ok:
            return False, f"room {room!r} is not an open deal with {sender}"

    board.ensure()
    ticket = _trusted_result_ticket(result, ledger=ledger, board=board)
    if ticket is None:
        return False, f"unknown ticket {result.id}"
    if deal and ticket.kind != KIND_MARKET:
        return False, f"deal door refuses non-market ticket {ticket.id} ({ticket.kind})"

    if ledger is not None:
        ptr = ledger.result_pointers.get(ticket.id)
        ptr_sha = str((ptr or {}).get("sha256") or "").strip()
        if ptr_sha and digest != ptr_sha:
            return False, f"result sha256 mismatch for {ticket.id}"

    found = board.get(ticket.id)
    if found is not None and found[0] == "done":
        return False, f"ticket {ticket.id} already done"

    if is_foreign_market_result(ticket, local=False):
        quarantine_result(board, ticket, result, room=room)
        if ledger is not None:
            ledger.results[ticket.id] = result
        return True, f"quarantined market result {ticket.id}"

    board.complete(ticket, result)
    if ledger is not None:
        ledger.results[ticket.id] = result
    return True, f"completed result {ticket.id}"


class FarmRuntime:
    """Ledger + pickup. Transport is ``send_body(str)`` (MUC groupchat) plus
    1:1 OMEMO ``send_direct(to_jid, body)`` for results (#51 P1)."""

    def __init__(
        self,
        gcfg: Any,
        *,
        node: str,
        board: JobBoard,
        send_body,
        pickup: bool,
        deal: bool = False,
        room: str = "",
        send_direct: Any = None,
        state_file: Any = None,
        blind_trust: bool = False,
        throne_jid: str = "",
        node_jids: Optional[dict[str, str]] = None,
    ) -> None:
        self.gcfg = gcfg
        self.node = node
        self.board = board
        self.send_body = send_body
        self.pickup = pickup
        # A deal room (speak-easy #39): its owner is the other house, not this
        # house's throne, so only market tickets count in it (classifieds M6).
        self.deal = deal
        self.room = str(room or "").strip()
        self.send_direct = send_direct
        self.state_file = state_file
        self.blind_trust = bool(blind_trust)
        self.throne_jid = str(throne_jid or "").strip().lower()
        self.node_jids: dict[str, str] = {
            str(k).strip(): str(v).split("/", 1)[0].strip().lower()
            for k, v in (node_jids or {}).items()
            if str(k).strip() and str(v).strip()
        }
        self.ledger = RoomLedger()
        self._pending: set[str] = set()
        self._last_offer: str = ""
        # a lent seat's own session in the room (seat-jids S3c): nick → send
        self.seat_senders: dict[str, Any] = {}

    def speaker_for(self, ticket: Ticket) -> tuple[str, Any, str]:
        """Who claims and answers *ticket* in the room: ``(nick, send, house)``
        — a lend ask for a seat whose own session is in the room speaks as
        that seat, naming this machine as its house; anything else is this
        machine, as before."""
        if ticket.kind == KIND_HOUSE and ticket.lend:
            nick = seat_nick(ticket.assignee)
            send = self.seat_senders.get(nick) if nick else None
            if send is not None:
                return nick, send, self.node
        return self.node, self.send_body, ""

    def ingest(self, body: str, *, owner: bool = False, from_nick: str = "") -> Optional[str]:
        parsed = parse_farm_body(body)
        if parsed is None:
            return None
        op, data = parsed
        if op in STEER_OPS and not owner:
            log.warning(
                "farm ingest: ignored non-owner %s (by=%r)",
                op, (data or {}).get("by") or (data or {}).get("from"),
            )
            return None
        if op in IDENTITY_OPS and not (
            _node_vouched(_claimed_node(data or {}, op), from_nick)
            and _house_vouched(data or {}, from_nick, self.ledger)
        ):
            log.warning(
                "farm ingest: ignored %s node %r from nick %r (occupancy mismatch)",
                op, _claimed_node(data or {}, op), from_nick,
            )
            return None
        if self.deal and not self._counts_in_a_deal_room(op, data or {}):
            log.warning("farm ingest: ignored %s in a deal room (only market tickets count there)", op)
            return None
        applied = self.ledger.apply_body(body, owner=owner)
        if applied is None:
            return None
        _mirror(self.board, op, data, ledger=self.ledger, from_nick=from_nick)
        if op == OP_OFFER and not self.deal:
            # the house's map of who lends which seat: never from another house's offer
            self.note_room_seats()
        if op == OP_BENCH:
            node = str((data or {}).get("node") or "").strip()
            if node and node == self.node:
                self.pickup = False
                log.info("farm bench: %s pickup → observe", self.node)
                self.post_offer()
        return op

    def _counts_in_a_deal_room(self, op: str, data: dict[str, Any]) -> bool:
        """Whether an envelope said in a deal room counts. The room's owner
        there is the other house (speak-easy #39), and this house's own tickets
        are never its to post, steer or answer (classifieds M6, M7): an ad
        counts only as a market ticket, and a claim, a result or a cancel only
        for a market ticket, known from the room or from the board. A ticket
        the board holds as any other kind is not touched from a deal room."""
        if op == OP_AD:
            raw = data.get("ticket") if isinstance(data.get("ticket"), dict) else data
            job_id = str(raw.get("id") or "").strip()
            kinds = [str(raw.get("kind") or "").strip()]
        elif op in (OP_CLAIM, OP_RESULT, OP_RESULT_PTR, OP_CANCEL):
            raw = data.get("result") if op == OP_RESULT and isinstance(data.get("result"), dict) else data
            job_id = str(raw.get("job_id" if op == OP_CANCEL else "id") or "").strip()
            ad = self.ledger.ads.get(job_id)
            kinds = [ad.kind] if ad is not None else []
        else:
            return True                                    # an offer, a bench: the room's own
        found = self.board.get(job_id)
        if found is not None:
            kinds.append(found[1].kind)
        return bool(kinds) and all(kind == KIND_MARKET for kind in kinds)

    def _hide_offer_gig(self) -> bool:
        """Omit ``gig`` from ``OP_OFFER`` in deal rooms and under paranoid posture (#51)."""
        if self.deal:
            return True
        try:
            from xlii.brain_posture import brain_posture

            return brain_posture() == "paranoid"
        except Exception:  # noqa: BLE001
            return False

    def current_offer_body(self) -> str:
        from xlii.power import house_is_dark

        offers = [] if house_is_dark() else sorted(job_offers(self.gcfg))
        gig = "" if self._hide_offer_gig() else job_gig(self.gcfg)
        return encode_offer(
            node=self.node,
            offers=offers,
            gig=gig,
            busy=bool(self._pending),
            allowance=job_allowance(self.gcfg).to_dict(),
            specialty=job_specialty(self.gcfg),
            skills=job_skills(self.gcfg),
            seats=self.offer_seats(),
        )

    def note_room_seats(self) -> None:
        """Write which seats the house's other machines lend, from their
        vouched offers, beside the board (``room_seats.json``): the posting
        side of a lend ask reads it from any process (seat-jids S3b)."""
        import json
        import time

        from xlii.atomicio import write_text_atomic

        seats: dict[str, dict[str, Any]] = {}
        for node, offer in self.ledger.offers.items():
            if node == self.node or not isinstance(offer, dict):
                continue
            for row in offer.get("seats") or []:
                name = str((row or {}).get("id") or "").strip()
                if name:
                    seats[name] = {"node": node, "at": round(time.time(), 1)}
        try:
            write_text_atomic(room_seats_path(self.board.root), json.dumps(seats, indent=2) + "\n")
        except OSError as e:
            log.warning("room seats not written: %s", e)

    def offer_seats(self) -> list[dict[str, Any]]:
        """The lent seats this body offers (house-team v2-B, seat-jids S3a):
        id, job and hire only — never keys, paths or the house's state; none
        while benched or DARK (``lendable_seats`` is empty under DARK), and
        none in a deal room: a seat is lent to the house's own machines."""
        if self.deal or not self.pickup or self.ledger.is_benched(self.node):
            return []
        try:
            from xlii.roster import lendable_seats

            rows = []
            for name in lendable_seats():
                row = {"id": name, "job": "explore", "hire": "read"}
                nick = seat_nick(name)
                if nick:
                    row["nick"] = nick           # its own session speaks for it (S3c)
                rows.append(row)
            return rows
        except Exception:  # noqa: BLE001 — an unreadable roster offers nothing
            return []

    def post_offer(self, *, force: bool = False) -> None:
        """Post the offer beacon if it changed (or *force* on join)."""
        body = self.current_offer_body()
        if not force and body == self._last_offer:
            return
        self._last_offer = body
        self.ledger.apply_body(body)
        self.send_body(body)

    def eligible(self) -> list[Ticket]:
        from xlii.power import house_is_dark

        if not self.pickup or self.ledger.is_benched(self.node) or house_is_dark():
            return []
        out: list[Ticket] = []
        for ticket in self.ledger.open_tickets():
            if skip_reason(ticket, self.gcfg):
                continue
            if ticket.id in self._pending:
                continue
            out.append(ticket)
        return out

    def _resolve_direct_recipient(self, ticket: Optional[Ticket]) -> tuple[str, bool]:
        """Resolve where a 1:1 OMEMO result goes, NEVER reading an address out
        of the room or ticket (proposals/farm-room-privacy.md §2, §5).

        Returns ``(bare_jid, self_post)``. When ``self_post`` is True this node
        itself posted the ticket (result already lives on its local board);
        otherwise ``bare_jid`` is empty when no pinned recipient is configured.
        """
        from xlii.farm_market import deal_peer_for_room, is_jid_pinned

        if self.deal:
            if self.blind_trust:
                return "", False
            peer = deal_peer_for_room(self.board.root, self.room)
            if not peer:
                return "", False
            if self.state_file is not None and not is_jid_pinned(peer, self.state_file, blind_trust=False):
                return "", False
            return peer, False

        if ticket is not None and ticket.posted_by == self.node:
            return "", True
        target = ""
        if self.throne_jid:
            target = self.throne_jid
        elif ticket is not None and ticket.posted_by in self.node_jids:
            target = self.node_jids[ticket.posted_by]
        if not target:
            return "", False
        if self.state_file is not None and not is_jid_pinned(target, self.state_file, blind_trust=self.blind_trust):
            return "", False
        return target, False

    async def _emit_own_result(
        self,
        result: JobResult,
        *,
        nick: str = "",
        send: Any = None,
        house: str = "",
        ticket: Optional[Ticket] = None,
    ) -> JobResult:
        """Stamp occupancy nick, keep full result locally, seal 1:1 OMEMO to
        the pinned recipient, and publish ONLY a thin ``result_ptr`` to the
        room — NEVER plaintext ``text``, ``reason``, ``brain``, ``route``,
        ``proposals``, ``spend_note``, or ``spent_usd`` (#51 P1). Fail closed
        on any sealing failure."""
        result.node = nick or self.node
        _mirror(
            self.board, OP_RESULT, {"result": result.to_dict()},
            ledger=self.ledger, from_nick=result.node, local=True,
        )
        direct_body, digest = encode_direct_result(result, room=self.room, house=house)
        to_jid, self_post = self._resolve_direct_recipient(ticket)
        sealed_ok = False
        if self_post:
            sealed_ok = True
        elif to_jid and callable(self.send_direct):
            try:
                res = self.send_direct(to_jid, direct_body)
                if inspect.isawaitable(res):
                    res = await res
                sealed_ok = bool(res)
            except Exception as e:  # noqa: BLE001 — fail closed, never plaintext
                log.warning("farm result OMEMO send failed for %s: %s: %s", result.id, type(e).__name__, e)
                sealed_ok = False
        else:
            log.warning(
                "farm result %s: no pinned OMEMO delivery path (deal=%s, recipient=%r) — "
                "posting error pointer only, never plaintext",
                result.id, self.deal, to_jid,
            )

        if sealed_ok:
            ptr = encode_result_pointer(result, sha256=digest, house=house)
        else:
            # Fail closed: neither result fields nor key-state reason go into the room.
            ptr = encode_result_pointer(result, sha256="", house=house, status="error")
        self.ledger.apply_body(ptr)
        (send or self.send_body)(ptr)
        return result

    async def consider(self, ticket: Ticket) -> Optional[Any]:
        from xlii.power import house_is_dark

        if not self.pickup or self.ledger.is_benched(self.node) or house_is_dark():
            return None
        if skip_reason(ticket, self.gcfg):
            return None
        if self.ledger.is_cancelled(ticket.id):
            return None
        if self.ledger.winner(ticket.id) or ticket.id in self._pending:
            return None
        self._pending.add(ticket.id)
        self.post_offer()
        nick, send, house = self.speaker_for(ticket)
        try:
            body = encode_claim(job_id=ticket.id, node=nick, house=house)
            self.ledger.apply_body(body)
            send(body)
            await asyncio.sleep(CLAIM_GRACE_S)
            if self.ledger.is_cancelled(ticket.id):
                from xlii.farm import utc_now

                return await self._emit_own_result(JobResult(
                    id=ticket.id, status="cancelled", node=nick,
                    job=ticket.job, reason="cancelled", finished_at=utc_now(),
                ), nick=nick, send=send, house=house, ticket=ticket)
            if self.ledger.winner(ticket.id) != nick:
                log.info("farm claim lost %s (winner %s)", ticket.id,
                         self.ledger.winner(ticket.id))
                return None
            loop = asyncio.get_running_loop()
            node = self.node
            def _cancelled() -> bool:
                return self.ledger.is_cancelled(ticket.id) or house_is_dark()

            if ticket.kind == KIND_HOUSE:
                # a lend ask for a seat this machine lends (seat-jids S3b): the
                # seat's own runner, under this machine's DARK, cap and meter
                from xlii.seat_run import run_seat_ticket

                result = await loop.run_in_executor(
                    None, lambda: run_seat_ticket(ticket, self.gcfg, cancelled=_cancelled, board=self.board))
            else:
                result = await loop.run_in_executor(
                    None, lambda: run_ticket(ticket, self.gcfg, cancelled=_cancelled, node=node, board=self.board))
            return await self._emit_own_result(result, nick=nick, send=send, house=house, ticket=ticket)
        finally:
            self._pending.discard(ticket.id)
            self.post_offer()


def _send_groupchat(xmpp: Any, room: str, body: str) -> None:
    xmpp.send_message(mto=room, mbody=body, mtype="groupchat")


# --------------------------------------------------------------------------- #
#  Stanza shapes
#
#  Everything below reads slixmpp stanzas through their ``.xml`` root (or a
#  bare ElementTree element / a ``{"from", "body"}`` dict in tests) so the
#  parse never depends on which stanza plugins the client registered, and
#  never mutates the stanza the way ``stanza['muc']`` does.
# --------------------------------------------------------------------------- #

NS_MUC_USER = "http://jabber.org/protocol/muc#user"
NS_ADDRESS = "http://jabber.org/protocol/address"  # XEP-0033
NS_OCCUPANT_ID = "urn:xmpp:occupant-id:0"  # XEP-0421


def _is_element(obj: Any) -> bool:
    return (
        callable(getattr(obj, "find", None))
        and hasattr(obj, "tag")
        and hasattr(obj, "attrib")
    )


def stanza_xml(stanza: Any) -> Any:
    """ElementTree root of a stanza: slixmpp ``.xml``, or the element itself."""
    if stanza is None or isinstance(stanza, dict):
        return None
    if _is_element(stanza):
        return stanza
    xml = getattr(stanza, "xml", None)
    return xml if _is_element(xml) else None


def _stanza_attr(stanza: Any, key: str) -> str:
    if stanza is None:
        return ""
    if isinstance(stanza, dict):
        return str(stanza.get(key) or "").strip()
    if _is_element(stanza):
        return str(stanza.get(key) or "").strip()
    try:
        value = stanza[key]
    except Exception:
        value = getattr(stanza, key, None)
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() == "none" else text


def stanza_from(stanza: Any) -> str:
    return _stanza_attr(stanza, "from")


def stanza_type(stanza: Any) -> str:
    return _stanza_attr(stanza, "type").lower()


def stanza_body(stanza: Any) -> str:
    if isinstance(stanza, dict):
        return str(stanza.get("body") or "")
    if _is_element(stanza):
        for child in stanza:
            tag = str(child.tag)
            if tag == "body" or tag.endswith("}body"):
                return str(child.text or "")
        return ""
    try:
        return str(stanza["body"] or "")
    except Exception:
        return str(getattr(stanza, "body", "") or "")


def _split_jid(full: str) -> tuple[str, str]:
    """``user@host/res`` → (lowercased bare, resource). Empty on garbage."""
    text = (full or "").strip()
    if not text or text.lower() == "none":
        return "", ""
    if "/" in text:
        bare, resource = text.split("/", 1)
    else:
        bare, resource = text, ""
    return bare.strip().lower(), resource.strip()


def _bare_jid(value: Any) -> str:
    if value is None or value == "":
        return ""
    bare = getattr(value, "bare", None)
    if callable(bare):
        try:
            bare = bare()
        except Exception:
            bare = None
    if bare not in (None, ""):
        return str(bare).strip().lower()
    return _split_jid(str(value))[0]


def same_room(stanza: Any, room: str) -> bool:
    """True when the stanza's bare ``from`` is *room*. Empty room never matches."""
    want = _bare_jid(room)
    if not want:
        return False
    return _split_jid(stanza_from(stanza))[0] == want


def muc_occupant_nick(stanza: Any, *, room: str = "") -> str:
    """MUC occupant nick from a groupchat stanza (``room@host/nick``).

    Farm joins with the node's name as the nick. That resource is the only
    occupancy identity we trust — JSON ``node`` is unsigned. With *room*
    given, a stanza whose bare ``from`` is not the room yields ``""``: a
    resource on some other origin is not an occupant of our room, however
    it is spelled.
    """
    bare, nick = _split_jid(stanza_from(stanza))
    if not bare:
        return ""
    if room and bare != _bare_jid(room):
        return ""
    return nick


def authentic_occ_node(stanza: Any, data: dict[str, Any], *, room: str = "") -> str:
    """Occupancy node if JSON ``node`` matches the room occupant nick, else ``""``."""
    nick = muc_occupant_nick(stanza, room=room)
    claimed = str((data or {}).get("node") or "").strip()
    if not nick or not claimed or nick != claimed:
        return ""
    return claimed


def _muc_plugin(xmpp: Any) -> Any:
    if not xmpp:
        return None
    try:
        return xmpp["xep_0045"]
    except Exception:
        return None


def _live_property(xmpp: Any, room: str, nick: str, prop: str) -> Any:
    """XEP-0045 occupancy map lookup for a present nick; ``None`` if unknown."""
    muc = _muc_plugin(xmpp)
    if muc is None or not room or not nick:
        return None
    try:
        return muc.get_jid_property(room, nick, prop)
    except Exception:
        return None


def muc_affiliation_is_owner(xmpp: Any, room: str, nick: str) -> bool:
    """True if XEP-0045 presence says *nick* in *room* has affiliation ``owner``.

    Server-vouched. JSON ``by`` is never consulted. Missing plugin / unknown
    or departed nick / any error → False (fail closed).
    """
    aff = _live_property(xmpp, (room or "").strip(), (nick or "").strip(), "affiliation")
    return str(aff or "").strip().lower() == "owner"


def muc_live_real_jid(xmpp: Any, room: str, nick: str) -> str:
    """Bare real JID of a *present* nick (non-anonymous rooms), else ``""``."""
    return _bare_jid(_live_property(xmpp, (room or "").strip(), (nick or "").strip(), "jid"))


@dataclass(frozen=True)
class HistoryIdentity:
    """Who sent a MUC history message, as far as the wire can say.

    ``occupant_id`` is XEP-0421: stamped by the service, which strips any
    client copy first, so it is the one forgery-proof carrier. ``real_jid``
    is the bare JID an in-band carrier claims — XEP-0033 ``ofrom`` (what
    XEP-0313 §5.1.2 specifies for MUC archives) first, then the muc#user
    ``<item jid>`` MAM-backed servers append in non-anonymous rooms. Those
    two are only as trustworthy as the service's sanitising; ``conflict``
    is set when carriers disagree, and a conflicting stanza never vouches.
    """

    occupant_id: str = ""
    real_jid: str = ""
    conflict: bool = False


def history_identity(stanza: Any) -> HistoryIdentity:
    xml = stanza_xml(stanza)
    if xml is None:
        return HistoryIdentity()
    oids: set[str] = set()
    for el in xml.findall(f"{{{NS_OCCUPANT_ID}}}occupant-id"):
        oid = str(el.get("id") or "").strip()
        if oid:
            oids.add(oid)
    ofrom: set[str] = set()
    for addr in xml.findall(f"{{{NS_ADDRESS}}}addresses/{{{NS_ADDRESS}}}address"):
        if str(addr.get("type") or "").strip().lower() != "ofrom":
            continue
        bare = _bare_jid(addr.get("jid"))
        if bare:
            ofrom.add(bare)
    item_jids: set[str] = set()
    for item in xml.findall(f"{{{NS_MUC_USER}}}x/{{{NS_MUC_USER}}}item"):
        bare = _bare_jid(item.get("jid"))
        if bare:
            item_jids.add(bare)
    claimed = ofrom | item_jids
    conflict = len(oids) > 1 or len(claimed) > 1
    return HistoryIdentity(
        occupant_id=next(iter(oids)) if len(oids) == 1 else "",
        real_jid=next(iter(claimed)) if len(claimed) == 1 else "",
        conflict=conflict,
    )


@dataclass(frozen=True)
class Occupant:
    """A present occupant as announced by the join presences."""

    nick: str
    jid: str  # bare; "" in semi-anonymous rooms
    affiliation: str
    occupant_id: str


OccupantIndex = dict[str, Occupant]  # keyed by XEP-0421 occupant-id


def index_occupants(presences: Any, *, room: str = "") -> OccupantIndex:
    """occupant-id → occupant, from the presences a join returned.

    Presences without an occupant-id (service without XEP-0421) are not
    indexed; the nick-keyed XEP-0045 occupancy map still covers them.
    """
    out: OccupantIndex = {}
    for pres in presences or []:
        nick = muc_occupant_nick(pres, room=room)
        if not nick:
            continue
        xml = stanza_xml(pres)
        if xml is None:
            continue
        oid_el = xml.find(f"{{{NS_OCCUPANT_ID}}}occupant-id")
        oid = str(oid_el.get("id") or "").strip() if oid_el is not None else ""
        if not oid:
            continue
        item = xml.find(f"{{{NS_MUC_USER}}}x/{{{NS_MUC_USER}}}item")
        jid = _bare_jid(item.get("jid")) if item is not None else ""
        aff = str(item.get("affiliation") or "").strip().lower() if item is not None else ""
        out[oid] = Occupant(nick=nick, jid=jid, affiliation=aff, occupant_id=oid)
    return out


def _affiliation_item_jid(item: Any) -> str:
    """Bare JID of one XEP-0045 affiliation-list item.

    slixmpp's ``get_affiliation_list`` yields ``item['jid']`` — a string
    (or JID) that may carry a resource and mixed case. Dicts and stanza
    items with a ``jid`` key are accepted too. No ``@`` → not a user.
    """
    if item is None or item == "":
        return ""
    if isinstance(item, str):
        return _bare_jid(item) if "@" in item else ""
    if isinstance(item, dict):
        return _affiliation_item_jid(item.get("jid"))
    if getattr(item, "bare", None) not in (None, ""):
        return _bare_jid(item)
    try:
        return _affiliation_item_jid(item["jid"])
    except Exception:
        return ""


OwnerAffiliations = Optional[frozenset[str]]


async def fetch_owner_affiliations(xmpp: Any, room: str) -> OwnerAffiliations:
    """XEP-0045 owner list as bare JIDs. ``None`` if the fetch failed.

    Fail closed: a missing plugin, missing method, IQ error or
    ``forbidden`` means history cannot vouch departed senders. An empty
    successful list is not a failure. Nicks are never taken from the
    list — they are reusable and slixmpp does not return them anyway.
    """
    room = (room or "").strip()
    muc = _muc_plugin(xmpp)
    if muc is None or not room:
        return None
    getter = getattr(muc, "get_affiliation_list", None)
    if not callable(getter):
        return None
    try:
        raw = getter(room, "owner")
        if hasattr(raw, "__await__"):
            raw = await raw
    except Exception as e:
        log.warning(
            "farm MUC: owner affiliation list fetch failed: %s: %s",
            type(e).__name__, e,
        )
        return None
    if raw is None:
        return None
    try:
        items = list(raw)
    except TypeError:
        return None
    jids: set[str] = set()
    for item in items:
        jid = _affiliation_item_jid(item)
        if jid:
            jids.add(jid)
    return frozenset(jids)


def history_sender_is_owner(
    xmpp: Any,
    room: str,
    nick: str,
    stanza: Any,
    owner_aff: OwnerAffiliations,
    *,
    occupants: Optional[OccupantIndex] = None,
) -> bool:
    """Vouch a MUC history sender as owner. JSON ``by`` is never consulted.

    In order:

    1. The stanza's XEP-0421 occupant-id names a *present* occupant → that
       occupant's presence is the authority (owner affiliation, or real
       JID on the owner list). Nick reuse cannot fake this.
    2. Departed sender with an in-band real JID (``ofrom`` / muc#user
       item) → owner iff that bare JID is on the fetched owner list.
    3. No carrier → live presence for the nick (affiliation owner, or real
       JID on the list) — unless the service stamps occupant-ids and this
       one is not present, in which case the nick holder is someone else.

    ``owner_aff is None`` (fetch failed / forbidden) → only presence
    vouches. Conflicting carriers never vouch.
    """
    room = (room or "").strip()
    nick = (nick or "").strip()
    if not room or not nick:
        return False
    ident = history_identity(stanza)
    if ident.conflict:
        log.warning("farm MUC: history from %r carries conflicting identities", nick)
        return False
    present = (occupants or {}).get(ident.occupant_id) if ident.occupant_id else None
    if present is not None:
        if present.affiliation == "owner":
            return True
        return bool(owner_aff and present.jid and present.jid in owner_aff)
    if ident.real_jid:
        return bool(owner_aff and ident.real_jid in owner_aff)
    if ident.occupant_id and occupants:
        return False
    if muc_affiliation_is_owner(xmpp, room, nick):
        return True
    if owner_aff:
        live = muc_live_real_jid(xmpp, room, nick)
        return bool(live and live in owner_aff)
    return False


def replay_farm_history(
    rt: FarmRuntime,
    history: Any,
    *,
    xmpp: Any,
    room: str,
    owner_aff: OwnerAffiliations,
    occupants: Optional[OccupantIndex] = None,
) -> None:
    """Apply join-time MUC history. Steer ops need an owner vouch.

    Stanzas not from *room* (or from the room itself, no nick) are skipped.
    """
    for msg in history or []:
        try:
            nick = muc_occupant_nick(msg, room=room)
            if not nick:
                continue
            owner = history_sender_is_owner(
                xmpp, room, nick, msg, owner_aff, occupants=occupants,
            )
            rt.ingest(stanza_body(msg), owner=owner, from_nick=nick)
        except Exception:
            continue


async def evict_occupant(
    xmpp: Any, room: str, nick: str, *, reason: str = "evicted",
) -> None:
    """Revoke membership and kick *nick* via XEP-0045. The enforced rung.

    ``set_affiliation(..., 'none')`` is the membership revoke; ``set_role(...,
    'none')`` is the kick. A node that already left still loses membership.
    """
    nick = (nick or "").strip()
    room = (room or "").strip()
    if not xmpp or not room or not nick:
        raise RuntimeError("evict requires xmpp, room, and nick")
    try:
        muc = xmpp["xep_0045"]
    except Exception as e:
        raise RuntimeError(f"evict: no XEP-0045 plugin ({e})") from e
    await muc.set_affiliation(room, "none", nick=nick, reason=reason)
    try:
        await muc.set_role(room, nick, "none", reason=reason)
    except Exception as e:
        log.info("farm evict: kick after revoke skipped for %s: %s", nick, e)


def ingest_occ_stanza(stanza: Any, *, self_node: str, room: str = "", ours: bool = True) -> bool:
    """Apply occupancy from a MUC stanza. True if the body was an occ envelope.

    With *room* given, an envelope from any other origin is consumed and
    ignored — its resource is not one of our occupants. With *ours* false (a
    deal room, speak-easy #39) every envelope is consumed and ignored: its
    occupants are another house's, and only this house's own machines move
    its glass.
    """
    from xlii.glass import apply_remote_claim, apply_remote_release
    from xlii.occ_bus import parse_occ

    occ = parse_occ(stanza_body(stanza))
    if occ is None:
        return False
    op, data = occ
    if not ours:
        log.warning("occ ingest: ignored %s from %r (a deal room is not this house's)", op, stanza_from(stanza))
        return True
    if room and not same_room(stanza, room):
        log.warning(
            "occ ingest: ignored %s from %r (not %s)", op, stanza_from(stanza), room,
        )
        return True
    n = authentic_occ_node(stanza, data, room=room)
    if not n:
        log.warning(
            "occ ingest: ignored spoofed node %r from nick %r",
            (data or {}).get("node"),
            muc_occupant_nick(stanza, room=room),
        )
        return True
    if op == "claim":
        apply_remote_claim(n, self_node=self_node)
    elif op == "release":
        apply_remote_release(n, self_node=self_node)
    return True


def make_room_handler(rt: FarmRuntime, *, xmpp: Any, room: str):
    """Live groupchat handler bound to one room.

    The occupant nick is only ever the resource of a stanza whose bare
    ``from`` is *room*. Anything else — another room, a bare user JID with
    a resource spelled like the throne or like ourselves — is dropped
    before occupancy or the ledger see it.
    """

    async def _on_muc(stanza: Any) -> None:
        if stanza_type(stanza) != "groupchat":
            return
        if not same_room(stanza, room):
            log.warning(
                "farm MUC: ignored groupchat from %r (not %s)", stanza_from(stanza), room,
            )
            return
        nick = muc_occupant_nick(stanza, room=room)
        if not nick:
            return
        body = stanza_body(stanza)
        try:
            if ingest_occ_stanza(stanza, self_node=rt.node, room=room, ours=not rt.deal):
                return
        except Exception as e:
            log.warning("occ ingest: %s: %s", type(e).__name__, e)
        try:
            owner = muc_affiliation_is_owner(xmpp, room, nick)
            op = rt.ingest(body, owner=owner, from_nick=nick)
        except Exception as e:
            log.warning("farm ingest: %s: %s", type(e).__name__, e)
            return
        if op == OP_AD and rt.pickup:
            for t in rt.eligible():
                asyncio.create_task(rt.consider(t))

    return _on_muc


def _make_omemo_sender(xmpp: Any) -> Any:
    """Return a 1:1 OMEMO sender bound to *xmpp* if it carries ``xep_0384``,
    else ``None`` (fail-closed: never falls back to plaintext)."""
    try:
        plugin = xmpp["xep_0384"]
    except Exception:  # noqa: BLE001
        return None
    if plugin is None:
        return None

    async def _send(to_jid: str, payload: str) -> bool:
        from xlii.daemon import send_encrypted

        return await send_encrypted(xmpp, to_jid, payload)

    return _send


def _register_watch_omemo(xmpp: Any, state_file: Any) -> bool:
    """Give a standalone ``xlii job watch`` client an OMEMO session (with
    ``blind_trust=False`` always — proposals/farm-room-privacy.md §7 item 1).

    Refuses to open or seal on *state_file* while another process (e.g. the
    daemon) holds the single-writer lock on that store (#51 review point 1),
    saying so clearly on log and stderr so results fail closed instead of
    clobbering live OMEMO sessions.
    """
    import sys

    from xlii.daemon_gate import OmemoStoreLockError, omemo_store_held

    if state_file is None:
        return False
    holder = omemo_store_held(state_file)
    if holder:
        msg = (
            f"farm watch: OMEMO store {state_file} is held by {holder}; "
            "sealing disabled while that program has the store open (results will fail closed)"
        )
        log.warning("%s", msg)
        print(msg, file=sys.stderr)
        return False
    try:
        import xlii.daemon  # noqa: F401 — registers XEP_0384Impl with slixmpp

        xmpp.register_plugin(
            "xep_0384",
            {"json_file_path": str(state_file), "blind_trust": False, "lock_holder": "watch"},
        )
        return True
    except OmemoStoreLockError as e:
        msg = f"farm watch: {e}; sealing disabled (results will fail closed)"
        log.warning("%s", msg)
        print(msg, file=sys.stderr)
        return False
    except Exception as e:  # noqa: BLE001 — fail closed: send_direct stays None
        log.warning("farm watch OMEMO unavailable (%s: %s); results will fail closed", type(e).__name__, e)
        return False


async def attach_farm(
    xmpp: Any, gcfg: Any, *, auto_consider: bool = True, room: str = "", primary: bool = True,
    send_direct: Any = None, state_file: Any = None, blind_trust: Optional[bool] = None,
) -> Optional[FarmRuntime]:
    """Join the jobs room on an already-connected daemon client, or *room*
    (a deal room, speak-easy #39). Only the *primary* room is the house's
    pool: it carries the occupancy fan-out and the scheduled post; a deal
    room carries its own tickets only."""
    from xlii.farm_market import is_deal_room

    room = room or job_muc_room(gcfg)
    if not room:
        return None
    # A deal room is never the pool, whoever attaches it: `xlii job watch --room
    # <deal room>` comes here with primary's default.
    primary = primary and not is_deal_room(room)
    dcfg = getattr(xmpp, "cfg", None)
    node = job_node_name(gcfg, getattr(dcfg, "node_name", ""))
    pickup = bool(job_offers(gcfg))
    try:
        xmpp["xep_0045"]
    except Exception:
        xmpp.register_plugin("xep_0045")
    muc = xmpp["xep_0045"]
    from slixmpp.jid import JID

    pres, _subj, joined, history = await muc.join_muc_wait(
        JID(room), node, maxstanzas=80, timeout=30,
    )
    board = JobBoard(job_board_root(gcfg))
    board.ensure()
    sf = state_file if state_file is not None else getattr(dcfg, "state_file", None)
    bt = bool(blind_trust) if blind_trust is not None else bool(getattr(dcfg, "blind_trust", False))
    throne_jid = str(getattr(dcfg, "throne_jid", "") or "").strip().lower()
    node_jids: dict[str, str] = {}
    if not throne_jid:
        try:
            from xlii.house_switch import node_addresses

            node_jids = dict(node_addresses(gcfg) or {})
        except Exception:  # noqa: BLE001
            node_jids = {}
    direct_fn = send_direct if send_direct is not None else _make_omemo_sender(xmpp)
    rt = FarmRuntime(
        gcfg, node=node, board=board,
        send_body=lambda b: _send_groupchat(xmpp, room, b),
        pickup=pickup, deal=is_deal_room(room),
        room=room, send_direct=direct_fn, state_file=sf, blind_trust=bt,
        throne_jid=throne_jid, node_jids=node_jids,
    )
    occupants = index_occupants([pres, *(joined or [])], room=room)
    owner_aff = await fetch_owner_affiliations(xmpp, room)
    if owner_aff is None:
        log.warning(
            "farm MUC: owner affiliation list unavailable; history steer ops "
            "fail closed for departed senders",
        )
    replay_farm_history(
        rt, history, xmpp=xmpp, room=room, owner_aff=owner_aff, occupants=occupants,
    )
    log.info(
        "farm MUC joined %s as %s (%s)",
        room, node, "pickup" if pickup else "observe",
    )
    xmpp.add_event_handler("groupchat_message", make_room_handler(rt, xmpp=xmpp, room=room))
    if not primary:
        try:
            deal_map = getattr(xmpp, "_deal_runtimes", None)
            if not isinstance(deal_map, dict):
                deal_map = {}
                xmpp._deal_runtimes = deal_map
            deal_map[room.lower()] = rt
        except Exception:  # noqa: BLE001
            pass
        rt.post_offer(force=True)
        if pickup and auto_consider:
            for t in rt.eligible():
                asyncio.create_task(rt.consider(t))
        return rt
    xmpp._farm_runtime = rt
    try:
        from xlii.occ_bus import bind_sender

        bind_sender(rt.send_body)
    except Exception:
        # Without the occ_bus binding occupancy still persists to disk -- only the fan-out is missing.
        pass
    rt.post_offer(force=True)
    try:
        from xlii.farm_schedule import fire_scheduled_post

        posted = fire_scheduled_post(gcfg)
        if posted is not None:
            rt.ingest(encode_ad(posted), owner=True)
            rt.send_body(encode_ad(posted))
    except Exception as e:
        log.warning("farm scheduled post: %s: %s", type(e).__name__, e)
    if pickup and auto_consider:
        for t in rt.eligible():
            asyncio.create_task(rt.consider(t))
    return rt


def publish_farm_body(gcfg: Any, body: str, *, daemon_toml: Optional[Path] = None, room: str = "") -> int:
    """One-shot: connect, join, post a farm envelope, disconnect. *room*
    (a deal room) instead of the house's jobs room."""
    try:
        dcfg, password = _creds(daemon_toml)
    except Exception as e:
        print(f"job: MUC skipped ({e})", file=sys.stderr)
        return 1
    room = room or job_muc_room(gcfg)
    if not room:
        print("job: jobs.muc is empty", file=sys.stderr)
        return 1

    async def _go() -> None:
        from slixmpp import ClientXMPP
        from slixmpp.jid import JID

        node = job_node_name(gcfg, dcfg.node_name)
        xmpp = ClientXMPP(dcfg.jid, password)
        xmpp.register_plugin("xep_0030")
        xmpp.register_plugin("xep_0045")
        done = asyncio.Event()

        async def _start(_e=None) -> None:
            try:
                xmpp.send_presence()
                muc = xmpp["xep_0045"]
                await muc.join_muc_wait(JID(room), node, maxstanzas=0, timeout=30)
                xmpp.send_message(mto=room, mbody=body, mtype="groupchat")
                await asyncio.sleep(0.4)
            finally:
                xmpp.disconnect()
                done.set()

        xmpp.add_event_handler("session_start", _start)
        xmpp.connect()
        await done.wait()

    asyncio.run(_go())
    return 0


def publish_ad(gcfg: Any, ticket: Ticket, *, daemon_toml: Optional[Path] = None, room: str = "") -> int:
    """One-shot: connect, join, post an ad, disconnect."""
    return publish_farm_body(gcfg, encode_ad(ticket), daemon_toml=daemon_toml, room=room)


def publish_cancel(
    gcfg: Any, job_id: str, *, by: str = "", daemon_toml: Optional[Path] = None,
) -> int:
    who = by or job_node_name(gcfg)
    return publish_farm_body(
        gcfg, encode_cancel(job_id=job_id, by=who), daemon_toml=daemon_toml,
    )


def publish_bench(
    gcfg: Any, node: str, *, by: str = "", until: str = "",
    daemon_toml: Optional[Path] = None,
) -> int:
    who = by or job_node_name(gcfg)
    return publish_farm_body(
        gcfg, encode_bench(node=node, by=who, until=until), daemon_toml=daemon_toml,
    )


def evict_node(
    gcfg: Any, nick: str, *, reason: str = "evicted",
    daemon_toml: Optional[Path] = None,
) -> int:
    """Throne verb: XEP-0045 affiliation revoke + kick. Not a room JSON op."""
    try:
        dcfg, password = _creds(daemon_toml)
    except Exception as e:
        print(f"job evict: {e}", file=sys.stderr)
        return 1
    room = job_muc_room(gcfg)
    if not room:
        print("job evict: jobs.muc is empty — evict is a MUC admin act", file=sys.stderr)
        return 1
    nick = (nick or "").strip()
    if not nick:
        print("job evict: node/nick is required", file=sys.stderr)
        return 1

    async def _go() -> int:
        from slixmpp import ClientXMPP
        from slixmpp.jid import JID

        node = job_node_name(gcfg, dcfg.node_name)
        xmpp = ClientXMPP(dcfg.jid, password)
        xmpp.register_plugin("xep_0030")
        xmpp.register_plugin("xep_0045")
        done = asyncio.Event()
        rc = 0

        async def _start(_e=None) -> None:
            nonlocal rc
            try:
                xmpp.send_presence()
                muc = xmpp["xep_0045"]
                await muc.join_muc_wait(JID(room), node, maxstanzas=0, timeout=30)
                if not muc_affiliation_is_owner(xmpp, room, node):
                    print(
                        "job evict: this occupant is not a MUC owner — "
                        "affiliation revoke refused",
                        file=sys.stderr,
                    )
                    rc = 1
                    return
                await evict_occupant(xmpp, room, nick, reason=reason)
            except Exception as e:
                print(f"job evict: {type(e).__name__}: {e}", file=sys.stderr)
                rc = 1
            finally:
                xmpp.disconnect()
                done.set()

        xmpp.add_event_handler("session_start", _start)
        xmpp.connect()
        await done.wait()
        return rc

    return asyncio.run(_go())


async def join_deal_rooms(
    xmpp: Any, gcfg: Any, state_file: Any, *, blind_trust: Optional[bool] = None,
) -> list[str]:
    """Join the open deal rooms joined before whose peer this house still pins,
    and from now on any deal room a pinned house invites it to (XEP-0045
    mediated invite). An invite to any other room, from an unpinned house, or
    while ``blind_trust`` is enabled is refused and nothing is answered.
    Returns the rooms joined now."""
    from xlii.farm_market import expire_deal_rooms, invite_refusal, open_deal_rooms, remember_deal_room

    bt = (
        bool(blind_trust)
        if blind_trust is not None
        else bool(getattr(getattr(xmpp, "cfg", None), "blind_trust", False))
    )
    board_root = job_board_root(gcfg)
    expire_deal_rooms(board_root)
    joined: list[str] = []
    seen: set[str] = set()

    async def _join(room: str) -> None:
        if room in seen:
            return
        seen.add(room)
        try:
            if await attach_farm(xmpp, gcfg, room=room, primary=False) is not None:
                joined.append(room)
        except Exception as e:  # noqa: BLE001 — one room that will not join stops no other
            seen.discard(room)
            log.warning("deal room %s not joined: %s", room, type(e).__name__)

    async def _on_invite(msg: Any) -> None:
        room = _bare_jid(msg["from"])
        try:
            inviter = _bare_jid(msg["muc"]["invite"]["from"])
        except Exception:  # noqa: BLE001 — an invite that names no inviter is no invite
            inviter = ""
        why = invite_refusal(room, inviter, state_file, blind_trust=bt)
        if why:
            log.info("deal room invite not joined: %s", why)
            return
        remember_deal_room(board_root, room, inviter)
        log.info("deal room invite from %s: joining %s", inviter, room)
        await _join(room)

    xmpp.add_event_handler("groupchat_invite", _on_invite)
    for row in open_deal_rooms(board_root):
        room = str(row.get("room") or "")
        peer = str(row.get("peer") or row.get("inviter") or "")
        # trust is asked again, not remembered: a house distrusted since the invite is out
        why = invite_refusal(room, peer, state_file, blind_trust=bt)
        if why:
            log.info("deal room %s not joined again: %s", room, why)
            continue
        await _join(room)
    return joined


def run_watch(gcfg: Any, *, once: bool = False, daemon_toml: Optional[Path] = None, room: str = "") -> int:
    """Long-lived MUC watch (node). ``--once``: consider history, one pickup or idle.

    *room* watches that room alone (a deal room). Otherwise the house's jobs
    room, the deal rooms joined before, and any deal room a trusted house
    invites this one to (speak-easy #39)."""
    dcfg, password = _creds(daemon_toml)
    chosen = room
    room = room or job_muc_room(gcfg)
    if not room:
        raise RuntimeError("jobs.muc is empty")

    async def _go() -> int:
        from slixmpp import ClientXMPP

        node = job_node_name(gcfg, dcfg.node_name)
        xmpp = ClientXMPP(dcfg.jid, password)
        xmpp.cfg = dcfg  # job_node_name fallback shape
        xmpp.register_plugin("xep_0030")
        xmpp.register_plugin("xep_0045")
        _register_watch_omemo(xmpp, dcfg.state_file)
        stopping = {"now": once}   # a one-shot run ends on its first drop
        from xlii.xmpp_redial import stay_connected

        stay_connected(xmpp, stopping=lambda: stopping["now"], name="farm")
        produced = asyncio.Event()
        exit_code = 0

        async def _start(_e=None) -> None:
            xmpp.send_presence(pstatus=node)
            rt = await attach_farm(xmpp, gcfg, auto_consider=not once, room=chosen)
            if rt is None:
                return
            if not chosen and not once:
                await join_deal_rooms(xmpp, gcfg, dcfg.state_file)
            orig_send = rt.send_body

            def _send(body: str) -> None:
                orig_send(body)
                parsed = parse_farm_body(body)
                if parsed and parsed[0] in (OP_RESULT, OP_RESULT_PTR):
                    produced.set()

            rt.send_body = _send
            if once:
                tasks = [asyncio.create_task(rt.consider(t)) for t in rt.eligible()]
                if not tasks:
                    xmpp.disconnect()
                    return
                results = await asyncio.gather(*tasks, return_exceptions=True)
                nonlocal exit_code
                if not any(getattr(r, "status", None) == "done" for r in results if r and not isinstance(r, Exception)):
                    exit_code = 1
                xmpp.disconnect()

        xmpp.add_event_handler("session_start", _start)
        xmpp.connect()
        if once:
            await xmpp.disconnected
            return exit_code
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            stopping["now"] = True
            xmpp.disconnect()
            return 0
        return 0

    return asyncio.run(_go())
