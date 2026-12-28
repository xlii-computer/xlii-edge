"""The house lanes on the daemon's receive path (proposals/mojo-everywhere.md H0b).

Runs where the [daemon] extra is installed, as tests/test_daemon_inbound.py does.
"""

from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("omemo")
pytest.importorskip("slixmpp_omemo")

from tests.test_daemon_inbound import _FakeDaemon, _FakeStanza  # noqa: E402
from xlii.power import house_meter  # noqa: E402

THRONE = "throne@example.test"
NODE = "aws@example.test"


@pytest.fixture
def meter(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return tmp_path


class _House(_FakeDaemon):
    def __init__(self, *, throne: str = "", nodes=(), **kw) -> None:
        super().__init__(**kw)
        self.cfg.throne_jid = throne
        self.cfg.node_name = "aws" if throne else "throne"
        self._nodes = frozenset(nodes)
        self._node_orders = {}

    def _node_addresses(self) -> frozenset:
        return self._nodes

    def _send_plain(self, to_jid, body) -> None:
        self.plain = [*getattr(self, "plain", []), (to_jid, body)]


def test_dark_from_the_thrones_address_flips_the_node_and_is_audited_with_the_actor(meter):
    """source: spec proposals/mojo-everywhere.md H0 gate (/dark from the throne's address flips a node's meter and is audited with the actor)
    """
    node = _House(throne=THRONE, trust_level="TRUSTED", body="/dark")
    asyncio.run(node._on_message(_FakeStanza(sender=THRONE + "/daemon")))

    assert house_meter() == "dark" and node.dispatched == []
    assert node.replies == [(THRONE, "[daemon] [aws] house meter → DARK (was live): no model calls, no turns. "
                                     "Waking it needs /admin <code>, then /live.")]
    audit = [json.loads(line) for line in (meter / ".xlii" / "house-audit.jsonl").read_text().splitlines()]
    assert audit[-1] == {**audit[-1], "actor": f"daemon:{THRONE}", "decision": "dark"}


@pytest.mark.parametrize("body", ["/live", "hey mojo", "/webcode", "/dark aws", "[daemon] device not trusted."])
def test_anything_else_from_the_thrones_address_is_dropped_without_an_answer(meter, body):
    """source: invariant two daemons never answer each other's refusals; the throne's address may send /dark and nothing else
    """
    node = _House(throne=THRONE, trust_level="TRUSTED", body=body)
    asyncio.run(node._on_message(_FakeStanza(sender=THRONE)))
    assert house_meter() == "live" and node.dispatched == [] and node.replies == []
    assert node.audit[-1][2] == "throne lane: only /dark is taken — dropped"


def test_dark_from_an_address_the_node_does_not_know_is_refused(meter):
    """source: spec proposals/mojo-everywhere.md H0 gate (/dark from anyone else is refused)
    """
    node = _House(throne=THRONE, trust_level="TRUSTED", body="/dark")
    asyncio.run(node._on_message(_FakeStanza(sender="stranger@example.test")))
    assert house_meter() == "live" and node.replies == [] and node._xep.decrypt_calls == 0
    assert node.audit == [("stranger@example.test", None, "rejected: not in whitelist")]


def test_an_untrusted_device_on_a_house_lane_is_rejected_without_an_answer(meter):
    """source: invariant the throne's lane keeps the daemon's device-trust rule, and a refusal is never sent to another daemon
    """
    node = _House(throne=THRONE, trust_level="UNDECIDED", body="/dark")
    asyncio.run(node._on_message(_FakeStanza(sender=THRONE)))
    assert house_meter() == "live" and node.replies == [] and node.dispatched == []
    assert "untrusted device" in node.audit[-1][2]


def test_a_nodes_answer_resolves_the_thrones_order_and_is_never_dispatched(meter):
    """source: invariant a roster node's message is the answer to an order the throne has out, never a turn for Mojo
    """
    said = "[daemon] [aws] house meter → DARK (was live): no model calls, no turns."

    async def body():
        throne = _House(nodes={NODE}, trust_level="TRUSTED", body=said)
        fut = asyncio.get_running_loop().create_future()
        throne._node_orders[NODE] = fut
        await throne._on_message(_FakeStanza(sender=NODE + "/daemon"))
        first = (fut.result(), list(throne.dispatched), list(throne.replies))
        await throne._on_message(_FakeStanza(sender=NODE))        # no order open now
        return first, throne

    (answer, dispatched, replies), throne = asyncio.run(body())
    assert answer == said and dispatched == [] and replies == []
    assert throne.dispatched == [] and throne.replies == []
    assert [a[2] for a in throne.audit] == ["node answered the house order",
                                            "node message with no order open: not dispatched"]


def test_an_unencrypted_message_on_a_house_lane_gets_no_plain_refusal(meter):
    """source: invariant two daemons never answer each other's refusals: the one plaintext line a daemon sends is never sent to another daemon
    """
    node = _House(throne=THRONE, trust_level="TRUSTED", body="/dark", encrypted=False)
    asyncio.run(node._on_message(_FakeStanza(sender=THRONE, body="/dark")))
    assert house_meter() == "live" and getattr(node, "plain", []) == [] and node.replies == []
    phone = _House(throne=THRONE, trust_level="TRUSTED", body="/dark", encrypted=False)
    asyncio.run(phone._on_message(_FakeStanza(sender="phone@example.test", body="hi")))
    assert phone.plain == [("phone@example.test", "[daemon] OMEMO required; message rejected.")]
