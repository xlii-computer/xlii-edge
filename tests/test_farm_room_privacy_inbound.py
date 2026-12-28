"""Inbound daemon deal-door & house direct-result tests (speak-easy #51 P1).

Exercises ``XliiDaemon._on_message`` directly with ``_FakeDaemon`` /
``_FakeStanza`` (same pattern as ``tests/test_house_switch_inbound.py``) to
prove every refusal before and after decrypt on the daemon's narrow deal door.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("omemo")
pytest.importorskip("slixmpp_omemo")

from tests.test_daemon_inbound import _FakeDaemon, _FakeStanza  # noqa: E402
from xlii import farm_market as FM  # noqa: E402
from xlii.farm import KIND_ADVISORY, KIND_MARKET, JobResult, Ticket, utc_now  # noqa: E402
from xlii.farm_muc import encode_direct_result  # noqa: E402
from xlii.job_board import JobBoard  # noqa: E402

SELLER = "seller@sample-house-b.example"
STRANGER = "stranger@sample-other.example"
NODE = "worker@sample-house-a.example"
VENUE = "conference.sample-venue.example"
DEAL = f"deal-0123456789ab@{VENUE}"


class _DealDaemon(_FakeDaemon):
    def __init__(self, *, board_root: Path, state_file: Path, blind_trust: bool = False,
                 nodes=(), **kw) -> None:
        super().__init__(blind_trust=blind_trust, **kw)
        self.cfg.state_file = state_file
        self._board_root = board_root
        self._nodes = frozenset(nodes)
        self._node_orders = {}
        self.plain: list[tuple[str, str]] = []

    def _farm_board_root(self):
        return self._board_root

    def _node_addresses(self) -> frozenset:
        return self._nodes

    def _send_plain(self, to_jid: str, body: str) -> None:
        self.plain.append((to_jid, body))


def _state(tmp_path: Path, rows: dict[str, str], name: str = "state.json") -> Path:
    p = tmp_path / name
    p.write_text(json.dumps({**rows, "/own_device_id": 1}), encoding="utf-8")
    return p


def _setup_deal(tmp_path: Path):
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = Ticket.make(job="explore", task="check sample", kind=KIND_MARKET)
    board.post(ticket)
    FM.remember_deal_room(board.root, DEAL, SELLER, role="buyer")
    res = JobResult(
        id=ticket.id, status="done", node="sample-seller", job="explore",
        text="sealed deal answer", finished_at=utc_now(),
    )
    body, _sha = encode_direct_result(res, room=DEAL)
    return board, ticket, body


def test_deal_door_accepts_pinned_open_deal_result_into_quarantine(tmp_path):
    """source: spec speak-easy #51 P1 — pinned peer in an open deal decrypts and lands market result in quarantine, never dispatching to Mojo"""
    board, ticket, body = _setup_deal(tmp_path)
    sf = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, trust_level="TRUSTED", body=body)
    asyncio.run(d._on_message(_FakeStanza(sender=SELLER + "/daemon")))

    assert d._xep.decrypt_calls == 1
    assert d.dispatched == [] and d.replies == [] and d.plain == []
    q = FM.load_quarantine(board, ticket.id)
    assert q is not None and q[1].text == "sealed deal answer"
    assert board.get(ticket.id)[0] != "done"
    assert "deal door: accepted" in d.audit[-1][2]


def test_deal_door_refuses_unknown_jid_before_decrypt(tmp_path):
    """source: spec speak-easy #51 P1 — unknown JID gets zero decrypts, silent drop"""
    board, _ticket, body = _setup_deal(tmp_path)
    sf = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, trust_level="TRUSTED", body=body)
    asyncio.run(d._on_message(_FakeStanza(sender=STRANGER + "/phone")))

    assert d._xep.decrypt_calls == 0
    assert d.dispatched == [] and d.replies == []
    assert d.audit[-1][2] == "rejected: not in whitelist"


def test_deal_door_refuses_unpinned_and_blindly_trusted_and_blind_trust_before_decrypt(tmp_path):
    """source: spec speak-easy #51 P1 — unpinned JID, BLINDLY_TRUSTED device, and blind_trust=True all get zero decrypts"""
    board, _ticket, body = _setup_deal(tmp_path)
    pinned = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"}, name="pinned.json")
    blind_dev = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "BLINDLY_TRUSTED"}, name="blind.json")
    empty = _state(tmp_path, {}, name="empty.json")

    for sf, bt in ((empty, False), (blind_dev, False), (pinned, True)):
        d = _DealDaemon(board_root=board.root, state_file=sf, blind_trust=bt, trust_level="TRUSTED", body=body)
        asyncio.run(d._on_message(_FakeStanza(sender=SELLER)))
        assert d._xep.decrypt_calls == 0
        assert d.dispatched == [] and d.replies == []


def test_deal_door_refuses_closed_deal_before_decrypt(tmp_path):
    """source: spec speak-easy #51 P1 — closed deal gets zero decrypts even for a pinned house"""
    board, _ticket, body = _setup_deal(tmp_path)
    assert FM.close_deal_room(board.root, DEAL) is True
    sf = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, trust_level="TRUSTED", body=body)
    asyncio.run(d._on_message(_FakeStanza(sender=SELLER)))

    assert d._xep.decrypt_calls == 0
    assert d.dispatched == [] and d.replies == []


@pytest.mark.parametrize("trust_level", ["UNDECIDED", "BLINDLY_TRUSTED", "DISTRUSTED"])
def test_deal_door_refuses_unpinned_sender_device_after_decrypt(tmp_path, trust_level):
    """source: spec speak-easy #51 P1 — even if peer has a pinned key, a message from an unpinned/blindly-trusted device is dropped silently"""
    board, ticket, body = _setup_deal(tmp_path)
    sf = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, trust_level=trust_level, body=body)
    asyncio.run(d._on_message(_FakeStanza(sender=SELLER)))

    assert d.dispatched == [] and d.replies == []
    assert FM.load_quarantine(board, ticket.id) is None
    assert "deal door: rejected unpinned device" in d.audit[-1][2]


@pytest.mark.parametrize("payload", ["/dark", "/webcode", "hey mojo", '{"xlii":"xlii.farm.direct","op":"ad"}'])
def test_deal_door_drops_non_result_messages_from_deal_peer(tmp_path, payload):
    """source: spec speak-easy #51 P1 — a pinned peer in an open deal may send deal results only; chat, /dark, /webcode, other ops are silently dropped"""
    board, _ticket, _body = _setup_deal(tmp_path)
    sf = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, trust_level="TRUSTED", body=payload)
    asyncio.run(d._on_message(_FakeStanza(sender=SELLER)))

    assert d.dispatched == [] and d.replies == []
    assert "deal door: dropped" in d.audit[-1][2]


def test_deal_door_drops_unencrypted_message_silently(tmp_path):
    """source: invariant #51 P1 — unencrypted message from a deal peer is dropped with no plaintext reply"""
    board, _ticket, body = _setup_deal(tmp_path)
    sf = _state(tmp_path, {f"/trust/{SELLER}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, trust_level="TRUSTED", body=body, encrypted=False)
    asyncio.run(d._on_message(_FakeStanza(sender=SELLER, body=body)))

    assert d._xep.decrypt_calls == 0
    assert d.dispatched == [] and d.replies == [] and d.plain == []


def test_house_node_direct_result_completes_local_board(tmp_path):
    """source: spec speak-easy #51 P1 — 1:1 OMEMO result from a roster node completes the throne's board without dispatching to Mojo"""
    board = JobBoard(tmp_path / "board")
    board.ensure()
    adv = Ticket.make(job="explore", task="check local", kind=KIND_ADVISORY)
    board.post(adv)
    res = JobResult(
        id=adv.id, status="done", node="worker", job="explore",
        text="sealed house answer", finished_at=utc_now(),
    )
    body, _sha = encode_direct_result(res, room=f"pool@{VENUE}")
    sf = _state(tmp_path, {f"/trust/{NODE}/AAAA": "TRUSTED"})
    d = _DealDaemon(board_root=board.root, state_file=sf, nodes={NODE}, trust_level="TRUSTED", body=body)
    asyncio.run(d._on_message(_FakeStanza(sender=NODE + "/daemon")))

    assert d.dispatched == [] and d.replies == []
    lane, _t, kept = board.get(adv.id)
    assert lane == "done" and kept is not None and kept.text == "sealed house answer"
