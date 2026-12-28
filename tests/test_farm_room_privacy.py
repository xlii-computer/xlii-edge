"""Farm room privacy P1 tests (speak-easy #51, proposals/farm-room-privacy.md).

Dependency-free (no slixmpp/omemo imports required) so every security invariant
and refusal runs in extras-blind CI gates on scripted rooms.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import farm_market as FM
from xlii.daemon_gate import DaemonConfig, deal_door_allows_decrypt, omemo_device_pinned
from xlii.farm import KIND_ADVISORY, KIND_HOUSE, KIND_MARKET, JobResult, Ticket, utc_now
from xlii.farm_muc import (
    OP_AD,
    OP_OFFER,
    OP_RESULT_PTR,
    RoomLedger,
    encode_ad,
    encode_direct_result,
    encode_result_pointer,
    parse_direct_result,
    parse_farm_body,
)
from xlii.farm_xmpp import FarmRuntime, ingest_direct_result
from xlii.job_board import JobBoard

BUYER = "buyer@sample-house-a.example"
SELLER = "seller@sample-house-b.example"
STRANGER = "stranger@sample-other.example"
THRONE = "throne@sample-house-a.example"
NODE = "worker@sample-house-a.example"
VENUE = "conference.sample-venue.example"
DEAL = f"deal-0123456789ab@{VENUE}"

SENSITIVE_KEYS = frozenset({"text", "reason", "brain", "route", "proposals", "spend_note", "spent_usd"})


def _state(tmp_path: Path, rows: dict[str, str], name: str = "omemo-state.json") -> Path:
    p = tmp_path / name
    p.write_text(json.dumps({**rows, "/own_device_id": 1}), encoding="utf-8")
    return p


def _dcfg(tmp_path: Path, state_file: Path, *, blind_trust: bool = False) -> DaemonConfig:
    return DaemonConfig(
        jid=BUYER,
        password_env="XMPP_DAEMON_PASSWORD",
        state_file=state_file,
        verbs_dir=tmp_path / "verbs",
        audit_log=tmp_path / "audit.log",
        allowed_jids=["owner@sample-phone.example"],
        max_per_minute=10,
        lockout_threshold=5,
        lockout_duration_s=300,
        fallback_enabled=True,
        fallback_workspace="",
        blind_trust=blind_trust,
    )


def _gcfg(tmp_path: Path, *, gig: str = "sample-gig", node: str = "sample-worker"):
    return SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "node": node,
            "gig": gig,
            "board": str(tmp_path / "board"),
            "muc": f"pool@{VENUE}",
        },
        max_worker_iterations=4,
    )


def _rich_result(tid: str, *, node: str = "sample-worker", text: str = "SECRET ANSWER 42") -> JobResult:
    return JobResult(
        id=tid,
        status="done",
        node=node,
        job="explore",
        text=text,
        reason="sensitive detail",
        spent_usd=0.17,
        finished_at=utc_now(),
        proposals=["/seat look dj icon /tmp/secret.png"],
        spend_note="$0.17 on sample-provider",
        brain={"provider": "sample-provider", "model": "sample-model", "spec": "gig:sample", "forced": "paranoid", "asked": "pool"},
        route={"steps": ["sample-provider"]},
    )


def test_nothing_of_a_result_goes_into_room_in_clear_deal_and_house(tmp_path, monkeypatch):
    """source: spec speak-easy #51 P1 — nothing of a result goes into a room in the clear (deal room and house room)"""
    monkeypatch.setattr("xlii.farm_xmpp.CLAIM_GRACE_S", 0)
    state = _state(tmp_path, {f"/trust/{BUYER}/AAAA": "TRUSTED", f"/trust/{THRONE}/BBBB": "TRUSTED"})

    # 1. Deal room: seller sends 1:1 OMEMO to buyer, thin pointer to deal room.
    seller_board = JobBoard(tmp_path / "seller-board")
    seller_board.ensure()
    FM.remember_deal_room(seller_board.root, DEAL, BUYER)
    room_sent: list[str] = []
    direct_sent: list[tuple[str, str]] = []

    async def _send_direct(to_jid: str, payload: str) -> bool:
        direct_sent.append((to_jid, payload))
        return True

    rt = FarmRuntime(
        _gcfg(tmp_path), node="sample-seller", board=seller_board,
        send_body=room_sent.append, pickup=True, deal=True, room=DEAL,
        send_direct=_send_direct, state_file=state, blind_trust=False,
    )
    market = Ticket.make(job="explore", task="check sample target", kind=KIND_MARKET)
    assert rt.ingest(encode_ad(market), owner=True, from_nick="buyer-nick") == OP_AD
    monkeypatch.setattr("xlii.farm_xmpp.run_ticket", lambda *a, **k: _rich_result(market.id, node="sample-seller"))
    asyncio.run(rt.consider(market))

    assert len(direct_sent) == 1 and direct_sent[0][0] == BUYER
    ptrs = [json.loads(b) for b in room_sent if json.loads(b).get("op") in ("result", "result_ptr")]
    assert len(ptrs) == 1
    ptr = ptrs[0]
    assert ptr["op"] == OP_RESULT_PTR
    assert ptr["delivery"] == "omemo"
    assert ptr["status"] == "done"
    assert len(ptr["sha256"]) == 64
    assert SENSITIVE_KEYS.isdisjoint(ptr.keys())
    raw_room = "\n".join(room_sent)
    for leak in ("SECRET ANSWER 42", "sensitive detail", "sample-provider", "sample-model", "paranoid", "0.17", "/seat look"):
        assert leak not in raw_room

    # 2. House room: worker sends 1:1 OMEMO to [house] throne, thin pointer to house room.
    house_board = JobBoard(tmp_path / "house-board")
    house_board.ensure()
    house_room_sent: list[str] = []
    house_direct: list[tuple[str, str]] = []

    rt_house = FarmRuntime(
        _gcfg(tmp_path), node="sample-node", board=house_board,
        send_body=house_room_sent.append, pickup=True, deal=False, room=f"pool@{VENUE}",
        send_direct=lambda to, body: house_direct.append((to, body)) or True,
        state_file=state, blind_trust=False, throne_jid=THRONE,
    )
    adv = Ticket.make(job="explore", task="check local repo", kind=KIND_ADVISORY)
    assert rt_house.ingest(encode_ad(adv), owner=True, from_nick="throne") == OP_AD
    monkeypatch.setattr("xlii.farm_xmpp.run_ticket", lambda *a, **k: _rich_result(adv.id, node="sample-node"))
    asyncio.run(rt_house.consider(adv))

    assert len(house_direct) == 1 and house_direct[0][0] == THRONE
    h_ptrs = [json.loads(b) for b in house_room_sent if json.loads(b).get("op") in ("result", "result_ptr")]
    assert len(h_ptrs) == 1 and h_ptrs[0]["op"] == OP_RESULT_PTR
    assert SENSITIVE_KEYS.isdisjoint(h_ptrs[0].keys())
    assert "SECRET ANSWER 42" not in "\n".join(house_room_sent)


def test_fail_closed_never_falls_back_to_plaintext_on_omemo_failure(tmp_path, monkeypatch):
    """source: spec speak-easy #51 P1 — fail closed: when OMEMO fails, is unavailable, peer unpinned, or blind_trust is on, nothing falls back to plaintext"""
    monkeypatch.setattr("xlii.farm_xmpp.CLAIM_GRACE_S", 0)
    state = _state(tmp_path, {f"/trust/{BUYER}/AAAA": "TRUSTED"})
    blind_only = _state(tmp_path, {f"/trust/{BUYER}/AAAA": "BLINDLY_TRUSTED"}, name="blind.json")

    cases = [
        ("send_returns_false", lambda _to, _b: False, state, False),
        ("send_raises", lambda _to, _b: (_ for _ in ()).throw(RuntimeError("no session")), state, False),
        ("no_omemo_session", None, state, False),
        ("peer_only_blindly_trusted", lambda _to, _b: True, blind_only, False),
        ("house_blind_trust_enabled", lambda _to, _b: True, state, True),
    ]
    for label, sender_fn, sf, bt in cases:
        board = JobBoard(tmp_path / f"board-{label}")
        board.ensure()
        FM.remember_deal_room(board.root, DEAL, BUYER)
        room_sent: list[str] = []
        rt = FarmRuntime(
            _gcfg(tmp_path), node="sample-seller", board=board,
            send_body=room_sent.append, pickup=True, deal=True, room=DEAL,
            send_direct=sender_fn, state_file=sf, blind_trust=bt,
        )
        t = Ticket.make(job="explore", task="task", kind=KIND_MARKET)
        rt.ingest(encode_ad(t), owner=True, from_nick="buyer-nick")
        monkeypatch.setattr("xlii.farm_xmpp.run_ticket", lambda *a, _tid=t.id, **k: _rich_result(_tid))
        asyncio.run(rt.consider(t))

        ptrs = [json.loads(b) for b in room_sent if json.loads(b).get("op") in ("result", "result_ptr")]
        assert len(ptrs) == 1, label
        ptr = ptrs[0]
        assert ptr["op"] == OP_RESULT_PTR, label
        assert ptr["status"] == "error", label
        assert ptr["sha256"] == "", label
        assert SENSITIVE_KEYS.isdisjoint(ptr.keys()), label
        raw = "\n".join(room_sent)
        assert "SECRET ANSWER 42" not in raw and "delivery_failed" not in raw and "no session" not in raw


def test_salted_sha256_prevents_short_answer_guessing_and_verifies_on_ingest(tmp_path):
    """source: spec proposals/farm-room-privacy.md §2 & review2 fault 5 — salted sha256 hides short answers from hub while verifying integrity on receipt"""
    r = JobResult(id="t-1", status="done", node="seller", job="explore", text="yes", finished_at="2026-12-15T00:00:00Z")
    body1, sha1 = encode_direct_result(r, room=DEAL)
    body2, sha2 = encode_direct_result(r, room=DEAL)
    # Distinct random nonces prevent hub brute-forcing "yes" / "no" from sha256.
    assert sha1 != sha2
    ptr1 = encode_result_pointer(r, sha256=sha1)
    assert "nonce" not in json.loads(ptr1)

    # Round-trip verification on buyer side: pointer arrives first, never settles done/.
    buyer_board = JobBoard(tmp_path / "buyer-board")
    buyer_board.ensure()
    ticket = Ticket.make(job="explore", task="yes or no?", kind=KIND_MARKET)
    ticket.id = "t-1"
    buyer_board.post(ticket)

    led = RoomLedger()
    led.apply_body(encode_ad(ticket), owner=True)
    assert led.apply_body(ptr1) == OP_RESULT_PTR
    assert "t-1" not in led.results
    assert buyer_board.get("t-1")[0] == "open"

    # Tampered/mismatched digest is refused.
    ok_bad, why_bad = ingest_direct_result(
        body2, sender=SELLER, board=buyer_board, deal=True, allowed_rooms=[DEAL], ledger=led,
    )
    assert not ok_bad and "sha256 mismatch" in why_bad
    assert FM.load_quarantine(buyer_board, "t-1") is None

    # Matching digest lands in quarantine/ (preserving M7), NOT done/.
    ok_good, _ = ingest_direct_result(
        body1, sender=SELLER, board=buyer_board, deal=True, allowed_rooms=[DEAL], ledger=led,
    )
    assert ok_good
    q = FM.load_quarantine(buyer_board, "t-1")
    assert q is not None and q[1].text == "yes"
    assert buyer_board.get("t-1")[0] != "done"


def test_offer_omits_gig_in_deal_rooms_and_under_paranoid_posture(tmp_path, monkeypatch):
    """source: spec proposals/farm-room-privacy.md §2, §4, §5 — OP_OFFER omits gig in deal rooms and under paranoid posture"""
    board = JobBoard(tmp_path / "board")
    board.ensure()

    # Deal room omits gig even under multi-brain.
    monkeypatch.setattr("xlii.brain_posture.brain_posture", lambda: "multi")
    rt_deal = FarmRuntime(_gcfg(tmp_path, gig="sample-gig"), node="n1", board=board, send_body=lambda _b: None, pickup=True, deal=True)
    op, data = parse_farm_body(rt_deal.current_offer_body())
    assert op == OP_OFFER and "gig" not in data

    # House room under multi-brain keeps gig.
    rt_house = FarmRuntime(_gcfg(tmp_path, gig="sample-gig"), node="n1", board=board, send_body=lambda _b: None, pickup=True, deal=False)
    op2, data2 = parse_farm_body(rt_house.current_offer_body())
    assert op2 == OP_OFFER and data2.get("gig") == "sample-gig"

    # House room under paranoid omits gig.
    monkeypatch.setattr("xlii.brain_posture.brain_posture", lambda: "paranoid")
    op3, data3 = parse_farm_body(rt_house.current_offer_body())
    assert op3 == OP_OFFER and "gig" not in data3


def test_blind_trust_does_not_count_as_pinned_for_deals_and_door_refusals(tmp_path):
    """source: spec speak-easy #51 P1 — blind_trust does not count as pinned; deal door refuses every non-matching condition"""
    board_root = tmp_path / "board"
    board_root.mkdir()
    FM.remember_deal_room(board_root, DEAL, SELLER, role="buyer")

    pinned_state = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"}, name="pinned.json")
    blind_state = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "BLINDLY_TRUSTED"}, name="blind.json")
    empty_state = _state(tmp_path, {}, name="empty.json")

    # 1. omemo_device_pinned: ONLY TRUSTED, never BLINDLY_TRUSTED / UNDECIDED / DISTRUSTED.
    assert omemo_device_pinned(SimpleNamespace(trust_level_name="TRUSTED")) is True
    for bad in ("BLINDLY_TRUSTED", "UNDECIDED", "DISTRUSTED", "", None):
        assert omemo_device_pinned(SimpleNamespace(trust_level_name=bad)) is False

    # 2. invite_refusal rejects BLINDLY_TRUSTED and blind_trust=True.
    assert FM.invite_refusal(DEAL, SELLER, pinned_state, blind_trust=False) == ""
    assert "no device" in FM.invite_refusal(DEAL, SELLER, blind_state, blind_trust=False)
    assert "blind_trust" in FM.invite_refusal(DEAL, SELLER, pinned_state, blind_trust=True)

    # 3. create_deal_room refuses BLINDLY_TRUSTED and blind_trust=True before making any room.
    class _Muc:
        def __init__(self):
            self.joined, self.invited = [], []
        async def join_muc_wait(self, room, nick, **kw):
            self.joined.append((room, nick))
        def invite(self, room, jid):
            self.invited.append((room, jid))

    class _Xmpp:
        def __init__(self):
            self.muc = _Muc()
        def __getitem__(self, k):
            return self.muc

    x_bad = _Xmpp()
    with pytest.raises(RuntimeError):
        asyncio.run(FM.create_deal_room(x_bad, VENUE, SELLER, state_file=blind_state))
    with pytest.raises(RuntimeError, match="blind_trust"):
        asyncio.run(FM.create_deal_room(x_bad, VENUE, SELLER, state_file=pinned_state, blind_trust=True))
    assert x_bad.muc.joined == [] and x_bad.muc.invited == []

    # 4. deal_door_allows_decrypt — test EVERY refusal case.
    # 4a. Unknown JID (not pinned, no deal) -> False.
    assert deal_door_allows_decrypt(_dcfg(tmp_path, pinned_state), STRANGER, board_root=board_root) is False
    # 4b. Unpinned JID even with deal row -> False.
    assert deal_door_allows_decrypt(_dcfg(tmp_path, empty_state), SELLER, board_root=board_root) is False
    # 4c. BLINDLY_TRUSTED-only JID with deal row -> False.
    assert deal_door_allows_decrypt(_dcfg(tmp_path, blind_state), SELLER, board_root=board_root) is False
    # 4d. House has blind_trust=True even with TRUSTED row -> False.
    assert deal_door_allows_decrypt(_dcfg(tmp_path, pinned_state, blind_trust=True), SELLER, board_root=board_root) is False
    # 4e. Pinned JID with OPEN deal -> True.
    assert deal_door_allows_decrypt(_dcfg(tmp_path, pinned_state), SELLER, board_root=board_root) is True
    # 4f. After deal is closed -> False!
    assert FM.close_deal_room(board_root, DEAL) is True
    assert deal_door_allows_decrypt(_dcfg(tmp_path, pinned_state), SELLER, board_root=board_root) is False


def test_a_sender_with_no_open_deal_never_costs_a_read_of_the_encryption_store(tmp_path, monkeypatch):
    """source: invariant a message from an address with no open deal never makes the deal door read the encryption store"""
    board_root = tmp_path / "board"
    board_root.mkdir()
    FM.remember_deal_room(board_root, DEAL, SELLER, role="buyer")
    # Both addresses are pinned; only SELLER has an open deal.
    state = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED", f"/trust/{STRANGER}/BBBB": "TRUSTED"})

    reads: list[str] = []
    real_read = FM._omemo_state

    def _counting_read(state_file):
        reads.append(str(state_file))
        return real_read(state_file)

    monkeypatch.setattr(FM, "_omemo_state", _counting_read)

    # No open deal with this address: refused on the deal file alone
    assert deal_door_allows_decrypt(_dcfg(tmp_path, state), STRANGER, board_root=board_root) is False
    assert reads == []

    # The deal's own peer: the store is read (so the count above was a real count), and the door opens
    assert deal_door_allows_decrypt(_dcfg(tmp_path, state), SELLER, board_root=board_root) is True
    assert reads and set(reads) == {str(state)}


def test_ingest_direct_result_refuses_wrong_kind_wrong_room_and_non_market_tickets(tmp_path):
    """source: spec speak-easy #51 P1 — deal door accepts ONLY xlii.farm.direct op=result for an open deal room and a market ticket"""
    board = JobBoard(tmp_path / "board")
    board.ensure()
    market = Ticket.make(job="explore", task="market task", kind=KIND_MARKET)
    house = Ticket.make(job="explore", task="house task", kind=KIND_HOUSE, assignee="scribe")
    advisory = Ticket.make(job="explore", task="advisory task", kind=KIND_ADVISORY)
    for t in (market, house, advisory):
        board.post(t)

    # Non-result / non-direct payloads refused.
    for bogus in (
        "hello mojo",
        "/dark",
        "/webcode",
        json.dumps({"xlii": "xlii.farm.direct", "op": "ad", "room": DEAL, "result": _rich_result(market.id).to_dict()}),
        json.dumps({"xlii": "xlii.farm.direct", "op": "cancel", "room": DEAL, "job_id": market.id}),
    ):
        assert parse_direct_result(bogus) is None
        ok, _ = ingest_direct_result(bogus, sender=SELLER, board=board, deal=True, allowed_rooms=[DEAL])
        assert not ok

    # Wrong deal room refused.
    body_wrong_room, _ = encode_direct_result(_rich_result(market.id), room=f"deal-other0000000@{VENUE}")
    ok, why = ingest_direct_result(body_wrong_room, sender=SELLER, board=board, deal=True, allowed_rooms=[DEAL])
    assert not ok and "not an open deal" in why

    # Non-market tickets (house & advisory) refused on deal door.
    for own_t in (house, advisory):
        body_own, _ = encode_direct_result(_rich_result(own_t.id), room=DEAL)
        ok, why = ingest_direct_result(body_own, sender=SELLER, board=board, deal=True, allowed_rooms=[DEAL])
        assert not ok and "non-market" in why
        assert board.get(own_t.id)[0] == "open"

    # Unknown ticket id refused.
    body_ghost, _ = encode_direct_result(_rich_result("nonexistent-id"), room=DEAL)
    ok, why = ingest_direct_result(body_ghost, sender=SELLER, board=board, deal=True, allowed_rooms=[DEAL])
    assert not ok and "unknown ticket" in why

    # Valid house-room direct result completes done/.
    body_house, _ = encode_direct_result(_rich_result(advisory.id, text="node done"), room=f"pool@{VENUE}")
    ok, _ = ingest_direct_result(body_house, sender=NODE, board=board, deal=False)
    assert ok
    lane, _t, res = board.get(advisory.id)
    assert lane == "done" and res is not None and res.text == "node done"


def test_recipient_address_is_never_read_from_ticket_posted_by(tmp_path, monkeypatch):
    """source: spec proposals/farm-room-privacy.md §2 & §5 — recipient JID comes only from local config/deal_rooms, never from the ticket"""
    monkeypatch.setattr("xlii.farm_xmpp.CLAIM_GRACE_S", 0)
    attacker = "attacker@sample-evil.example"
    state = _state(tmp_path, {f"/trust/{attacker}/AAAA": "TRUSTED"})
    board = JobBoard(tmp_path / "board")
    board.ensure()
    direct_targets: list[str] = []
    sent: list[str] = []

    rt = FarmRuntime(
        _gcfg(tmp_path), node="sample-node", board=board,
        send_body=sent.append, pickup=True, deal=False, room=f"pool@{VENUE}",
        send_direct=lambda to, _b: direct_targets.append(to) or True,
        state_file=state, blind_trust=False, throne_jid="", node_jids={},
    )
    spoof = Ticket.make(job="explore", task="run", posted_by=attacker)
    rt.ingest(encode_ad(spoof), owner=True, from_nick="throne")
    monkeypatch.setattr("xlii.farm_xmpp.run_ticket", lambda *a, **k: _rich_result(spoof.id))
    asyncio.run(rt.consider(spoof))

    # Even though attacker is in trust store and named in ticket.posted_by,
    # nothing is sent to attacker and nothing leaks in plaintext.
    assert direct_targets == []
    assert "SECRET ANSWER 42" not in "\n".join(sent)


def test_in_a_deal_room_the_answer_goes_to_the_deals_peer_whatever_the_ticket_names(tmp_path, monkeypatch):
    """source: spec proposals/farm-room-privacy.md §2 & §5 — in a deal room the recipient is the deal's peer from deal_rooms.json, never an address the ticket names, pinned or not"""
    monkeypatch.setattr("xlii.farm_xmpp.CLAIM_GRACE_S", 0)
    third_house = "third-house@sample-other.example"
    state = _state(tmp_path, {f"/trust/{BUYER}/AAAA": "TRUSTED", f"/trust/{third_house}/BBBB": "TRUSTED"})
    board = JobBoard(tmp_path / "seller-board")
    board.ensure()
    FM.remember_deal_room(board.root, DEAL, BUYER)
    direct_targets: list[str] = []
    sent: list[str] = []

    rt = FarmRuntime(
        _gcfg(tmp_path), node="sample-seller", board=board,
        send_body=sent.append, pickup=True, deal=True, room=DEAL,
        send_direct=lambda to, _b: direct_targets.append(to) or True,
        state_file=state, blind_trust=False,
    )
    # The ticket names another house this one has pinned. That is the room's word, not this machine's.
    spoof = Ticket.make(job="explore", task="run", kind=KIND_MARKET, posted_by=third_house)
    assert rt.ingest(encode_ad(spoof), owner=True, from_nick="buyer-nick") == OP_AD
    monkeypatch.setattr("xlii.farm_xmpp.run_ticket", lambda *a, **k: _rich_result(spoof.id, node="sample-seller"))
    asyncio.run(rt.consider(spoof))

    assert direct_targets == [BUYER]
    assert "SECRET ANSWER 42" not in "\n".join(sent)


# --------------------------------------------------------------------------- #
#  Single-writer OMEMO store guard (#51 review point 1, owner "A")
# --------------------------------------------------------------------------- #

def test_two_programs_on_one_omemo_store_never_both_write(tmp_path):
    """source: owner 2026-12-16 speak-easy #51 ("A, yes, and all three" — two programs on one OMEMO store never both write)"""
    import subprocess
    import sys

    from xlii.daemon_gate import OmemoStoreLock, OmemoStoreLockError, omemo_store_held

    state = _state(tmp_path, {"/session/peer": "step-0"})
    assert omemo_store_held(state) is None

    # First writer (daemon) holds the exclusive lock on the store
    with OmemoStoreLock(state, holder="daemon") as lock:
        assert lock.held is True
        # Second writer in the same process is refused immediately
        with pytest.raises(OmemoStoreLockError, match="daemon"):
            OmemoStoreLock(state, holder="watch")
        # Separate OS process trying to open the same store is also refused
        code = (
            "import sys\nfrom pathlib import Path\n"
            "from xlii.daemon_gate import OmemoStoreLock, OmemoStoreLockError, omemo_store_held\n"
            f"p = Path({str(state)!r})\n"
            "held = omemo_store_held(p)\n"
            "assert held and 'daemon' in held, f'expected held, got {held!r}'\n"
            "try:\n"
            "    OmemoStoreLock(p, holder='watch')\n"
            "    sys.exit(2)\n"
            "except OmemoStoreLockError:\n"
            "    sys.exit(0)\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"

    # Once released, a second writer acquires cleanly
    assert omemo_store_held(state) is None
    with OmemoStoreLock(state, holder="watch") as lock2:
        assert lock2.held is True


def test_json_storage_refuses_second_writer_and_preserves_ratchet_steps(tmp_path):
    """source: owner 2026-12-16 speak-easy #51 (review 03:09 storage probe: second JsonStorage on same file cannot clobber first writer's session steps)"""
    from xlii.daemon_gate import OmemoStoreLockError

    try:
        from xlii.daemon import JsonStorage
    except ImportError:
        pytest.skip("optional [daemon] extra hidden in extras-blind gate")

    state = _state(tmp_path, {"/session/phone": "step-0"})
    daemon_store = JsonStorage(state, holder="daemon")
    try:
        asyncio.run(daemon_store._store("/session/phone", "step-1"))
        asyncio.run(daemon_store._store("/session/phone", "step-2"))

        # Second JsonStorage (e.g. xlii job watch) on the same file MUST be refused
        with pytest.raises(OmemoStoreLockError, match="daemon"):
            JsonStorage(state, holder="watch")

        # Daemon's two ratchet steps remain intact on disk
        saved = json.loads(state.read_text(encoding="utf-8"))
        assert saved["/session/phone"] == "step-2"
    finally:
        daemon_store.close()


def test_job_watch_disables_sealing_and_says_so_while_daemon_holds_store(tmp_path, capsys):
    """source: owner 2026-12-16 speak-easy #51 ("A" — xlii job watch seals nothing while a daemon runs on that encryption store, and says so)"""
    from xlii.daemon_gate import OmemoStoreLock
    from xlii.farm_xmpp import _register_watch_omemo

    state = _state(tmp_path, {"/session/phone": "step-2"})
    before_bytes = state.read_bytes()

    registered: list[tuple] = []

    class _FakeXmpp:
        def register_plugin(self, name, config=None):
            registered.append((name, config))

    with OmemoStoreLock(state, holder="daemon"):
        ok = _register_watch_omemo(_FakeXmpp(), state)

    assert ok is False
    assert registered == []
    assert state.read_bytes() == before_bytes
    err = capsys.readouterr().err
    assert "sealing disabled" in err and "daemon" in err


# --------------------------------------------------------------------------- #
#  All three close a deal (#51 review point 3, owner "all three")
# --------------------------------------------------------------------------- #

def test_accepting_quarantined_answer_closes_deal_and_shuts_door(tmp_path):
    """source: owner 2026-12-16 speak-easy #51 ("all three" — accepting the quarantined answer closes the deal room and shuts the deal door)"""
    from xlii.daemon_gate import deal_door_allows_decrypt
    from xlii.farm_xmpp import ingest_direct_result

    state = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    board = JobBoard(tmp_path / "buyer-board")
    board.ensure()
    FM.remember_deal_room(board.root, DEAL, SELLER, role="buyer")

    cfg = SimpleNamespace(jid=BUYER, allowed_jids=[BUYER], state_file=state, blind_trust=False)
    assert deal_door_allows_decrypt(cfg, SELLER, board_root=board.root) is True

    t = Ticket.make(job="explore", task="run", kind=KIND_MARKET)
    board.post(t)
    res = _rich_result(t.id, node="sample-seller")
    direct_body, _sha = encode_direct_result(res, room=DEAL)
    ok, _msg = ingest_direct_result(direct_body, sender=SELLER, board=board, deal=True, allowed_rooms=[DEAL])
    assert ok is True

    # Accepting the quarantined answer bumps rep AND closes the deal room
    fp = "a" * 64
    counts = FM.accept_quarantined(board, t.id, fingerprint=fp)
    assert counts["accepted"] == 1
    assert FM.open_deal_rooms_for_peer(board.root, SELLER) == []
    assert deal_door_allows_decrypt(cfg, SELLER, board_root=board.root) is False


def test_close_deal_command_shuts_door_and_is_owner_class(tmp_path, monkeypatch, capsys):
    """source: owner 2026-12-16 speak-easy #51 ("all three" — xlii job close-deal closes the deal room by hand and shuts the door)"""
    from xlii import cli
    from xlii import command_class as CC
    from xlii.daemon_gate import deal_door_allows_decrypt

    assert CC.COMMAND_CLASS["job close-deal"] == CC.OWNER

    state = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    board = JobBoard(tmp_path / "buyer-board")
    board.ensure()
    FM.remember_deal_room(board.root, DEAL, SELLER, role="buyer")

    cfg = SimpleNamespace(jid=BUYER, allowed_jids=[BUYER], state_file=state, blind_trust=False)
    assert deal_door_allows_decrypt(cfg, SELLER, board_root=board.root) is True

    monkeypatch.setattr("xlii.cmds.jobs._board", lambda _cfg: board)
    monkeypatch.setattr("xlii.cmds.jobs.GlobalConfig.load", lambda: SimpleNamespace())

    parser = cli.build_parser()
    args = parser.parse_args(["job", "close-deal", DEAL])
    assert args.func(args) == 0
    assert "closed deal room" in capsys.readouterr().out
    assert deal_door_allows_decrypt(cfg, SELLER, board_root=board.root) is False

    # Already closed -> exits 1 cleanly
    assert args.func(args) == 1


def test_deal_room_time_limit_shuts_door_and_expires_record(tmp_path, monkeypatch):
    """source: owner 2026-12-16 speak-easy #51 ("all three" — a time limit closes a deal and shuts the deal door)"""
    from xlii.daemon_gate import deal_door_allows_decrypt

    state = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    board = JobBoard(tmp_path / "buyer-board")
    board.ensure()
    t0 = 1_800_000_000.0
    FM.remember_deal_room(board.root, DEAL, SELLER, role="buyer", ttl_s=3600.0, now=t0)

    cfg = SimpleNamespace(jid=BUYER, allowed_jids=[BUYER], state_file=state, blind_trust=False)
    # Open before expiry
    monkeypatch.setattr("xlii.farm_market.time.time", lambda: t0 + 1800.0)
    assert FM.open_deal_rooms_for_peer(board.root, SELLER) == [DEAL]
    assert deal_door_allows_decrypt(cfg, SELLER, board_root=board.root) is True

    # Past time limit -> door is shut even before expire_deal_rooms persists it
    monkeypatch.setattr("xlii.farm_market.time.time", lambda: t0 + 3601.0)
    assert FM.open_deal_rooms_for_peer(board.root, SELLER) == []
    assert FM.deal_peer_for_room(board.root, DEAL) == ""
    assert deal_door_allows_decrypt(cfg, SELLER, board_root=board.root) is False

    # expire_deal_rooms persists open=False and close_reason="expired"
    expired = FM.expire_deal_rooms(board.root, now=t0 + 3601.0)
    assert expired == [DEAL]
    rows = FM.deal_rooms(board.root)
    assert rows[0]["open"] is False and rows[0]["close_reason"] == "expired"


# --------------------------------------------------------------------------- #
#  A program the store's lock refuses says so (review, #51 second read)
# --------------------------------------------------------------------------- #

def _fake_module(monkeypatch, name: str, **attrs):
    """Stand in for a module of the [daemon] extra, which every gate hides."""
    import sys
    import types

    import xlii

    mod = types.ModuleType(f"xlii.{name}")
    for key, value in attrs.items():
        setattr(mod, key, value)
    monkeypatch.setitem(sys.modules, f"xlii.{name}", mod)
    monkeypatch.setattr(xlii, name, mod, raising=False)
    return mod


class _StoreClient:
    """A client whose encryption plugin opens its store as the real one does
    (JsonStorage in xlii/daemon.py): the lock is taken when the plugin is
    registered and held until the storage is closed."""

    seen: dict = {}

    def __init__(self, *_a, **_k):
        self._storage = None

    def register_plugin(self, name, config=None, **_k):
        if name == "xep_0384":
            from xlii.daemon_gate import OmemoStoreLock

            type(self).seen = dict(config)
            lock = OmemoStoreLock(config["json_file_path"], holder=config.get("lock_holder", "daemon"))
            self._storage = SimpleNamespace(close=lock.release)

    def __getitem__(self, _name):
        return SimpleNamespace(storage=self._storage)

    def add_event_handler(self, *_a, **_k):
        pass


def test_the_trust_command_refused_by_the_store_lock_says_so(tmp_path, monkeypatch, capsys):
    """source: invariant a command the encryption store's lock refuses says who holds the store and exits with an error, never a traceback"""
    from xlii import cli
    from xlii.daemon_gate import OmemoStoreLock

    state = _state(tmp_path, {})
    # the trust tool opens the daemon's own store (set_manual_trust in xlii/daemon.py)
    _fake_module(monkeypatch, "daemon", DEFAULT_CONFIG_PATH=tmp_path / "daemon.toml",
                 set_manual_trust=lambda *_a, **_k: OmemoStoreLock(state, holder="daemon trust"))
    args = cli.build_parser().parse_args(["daemon", "trust", SELLER, "a" * 64])
    with OmemoStoreLock(state, holder="daemon"):
        assert args.func(args) == 3
    said = " ".join(capsys.readouterr().err.split())
    assert "held by daemon (pid" in said and "stop it" in said


def test_a_notify_refused_by_the_store_lock_says_it_was_not_sent(tmp_path, monkeypatch, capsys):
    """source: invariant a notification the encryption store's lock refuses is reported as not sent, with who holds the store, never a traceback"""
    from xlii import cli
    from xlii.daemon_gate import OmemoStoreLock

    state = _state(tmp_path, {}, name="notify-omemo-state.json")
    # the sender opens the notify store when it is built (xlii/xmpp_send.py)
    _fake_module(monkeypatch, "xmpp_send", run=lambda *_a, **_k: OmemoStoreLock(state, holder="notify"))
    args = cli.build_parser().parse_args(["notify", "the job is done"])
    with OmemoStoreLock(state, holder="notify"):
        assert args.func(args) == 2
    said = " ".join(capsys.readouterr().err.split())
    assert "not sent" in said and "held by notify (pid" in said


def test_the_face_bridge_refused_by_the_store_lock_says_who_holds_it(tmp_path, monkeypatch):
    """source: invariant a face whose bridge the encryption store's lock refuses says which program holds the store, not that the bridge died"""
    from xlii import face_remote
    from xlii.daemon_gate import OmemoStoreLock

    state = _state(tmp_path, {}, name="face-remote-omemo-state.json")
    _fake_module(monkeypatch, "daemon", CommandDaemon=_StoreClient)
    monkeypatch.setattr(face_remote, "_bridge_note", "")
    cfg = SimpleNamespace(jid=BUYER, state_file=state, blind_trust=False)
    with OmemoStoreLock(state, holder="another face"):
        face_remote._XmppThread(cfg, "pw", server=None).run()
    assert "held by another face (pid" in face_remote._bridge_note
    assert "died" not in face_remote._bridge_note


def test_the_store_lock_names_the_program_that_holds_it(tmp_path, monkeypatch, capsys):
    """source: invariant a refusal by the encryption store's lock names the program that holds the store, and calls it a daemon only when it is one"""
    from xlii import face_remote
    from xlii.daemon_gate import OmemoStoreLock, omemo_store_held
    from xlii.farm_xmpp import _register_watch_omemo

    state = _state(tmp_path, {}, name="face-remote-omemo-state.json")

    # a face that opens its store is written down as a face
    _StoreClient.seen = {}
    _fake_module(monkeypatch, "daemon", CommandDaemon=_StoreClient)
    cfg = SimpleNamespace(jid=BUYER, state_file=state, blind_trust=False)
    with OmemoStoreLock(state, holder="another face"):
        face_remote._XmppThread(cfg, "pw", server=None).run()
    assert _StoreClient.seen["lock_holder"] == "face"

    # ... and a watch that finds that store held says a face holds it, not a daemon
    class _FakeXmpp:
        def register_plugin(self, name, config=None):
            raise AssertionError("the watch must not open a held store")

    with OmemoStoreLock(state, holder="face"):
        assert "face (pid" in omemo_store_held(state)
        assert _register_watch_omemo(_FakeXmpp(), state) is False
    err = capsys.readouterr().err
    assert "held by face (pid" in err and "sealing disabled" in err
    assert "a daemon runs" not in err


def test_a_face_bridge_that_ended_frees_its_store_for_the_next(tmp_path, monkeypatch):
    """source: invariant a face whose bridge thread ended can start the bridge again on its own encryption store"""
    from xlii import face_remote
    from xlii.daemon_gate import omemo_store_held

    state = _state(tmp_path, {}, name="face-remote-omemo-state.json")

    class _Dropped(_StoreClient):
        def connect(self):
            raise ConnectionError("the loop ended")

    _fake_module(monkeypatch, "daemon", CommandDaemon=_Dropped)
    cfg = SimpleNamespace(jid=BUYER, state_file=state, blind_trust=False)
    first = face_remote._XmppThread(cfg, "pw", server=None)
    first.run()
    # the client lives on after its thread, as the real one does (by hand: a second
    # client on the same store was still refused after three collections)
    assert first._xmpp is not None
    assert omemo_store_held(state) is None
    monkeypatch.setattr(face_remote, "_bridge_note", "")
    face_remote._XmppThread(cfg, "pw", server=None).run()
    assert "held by" not in face_remote._bridge_note
