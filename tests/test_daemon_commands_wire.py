"""The daemon's ad-hoc wiring (xlii/daemon.py, xlii-mojo M2): the disco list
per requester, and a press whose answer rides OMEMO, never the IQ."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("slixmpp")
pytest.importorskip("omemo")
pytest.importorskip("slixmpp_omemo")

from slixmpp import JID  # noqa: E402
from slixmpp.exceptions import XMPPError  # noqa: E402

from xlii.daemon import CommandDaemon  # noqa: E402

OWNER = "me@home.example"


def _daemon(monkeypatch, replies: list, audits: list):
    d = object.__new__(CommandDaemon)  # no XMPP init — the methods under test
    d._run_out_filters = None          # what slixmpp's __del__ reads on a never-started stream
    d.cfg = SimpleNamespace(allowed_jids=[OWNER])
    d.rate_limiter = SimpleNamespace(check=lambda sender: (True, ""))
    d._audit = lambda sender, body, status: audits.append((sender, body, status))

    async def fake_reply(to_jid, body):
        replies.append((to_jid, body))

    d._encrypted_reply = fake_reply
    monkeypatch.setattr("xlii.daemon._DaemonProbe.dark", lambda self: False)
    monkeypatch.setattr("xlii.daemon._DaemonProbe.sitting_open", lambda self: False)
    return d


def _session(node: str) -> dict:
    return {"node": node, "payload": None, "next": None, "has_next": False, "notes": None}


def test_the_disco_list_shows_the_owner_the_buttons_and_a_stranger_nothing(monkeypatch):
    """source: spec proposals/xlii-mojo.md §M2 brief rule 1 (disco#items lists nothing to anyone else)"""
    d = _daemon(monkeypatch, [], [])
    me = JID("throne@home.example/desk")
    owner_items = d._adhoc_items(me, "http://jabber.org/protocol/commands", JID(OWNER + "/phone"), {})
    assert sorted(i[1] for i in owner_items["items"]) == ["help", "status"]   # disco items are a set
    stranger_items = d._adhoc_items(me, "http://jabber.org/protocol/commands", JID("x@elsewhere.example/a"), {})
    assert list(stranger_items["items"]) == []


def test_a_press_sends_the_answer_encrypted_and_the_iq_carries_none_of_it(monkeypatch):
    """source: spec proposals/xlii-mojo.md §M2 brief rule 3 (the answer never rides the IQ; the encrypted send is called with the reply)"""
    import asyncio

    replies, audits = [], []
    d = _daemon(monkeypatch, replies, audits)
    iq = {"from": JID(OWNER + "/phone")}

    async def press():
        session = d._adhoc_start(iq, _session("status"))
        await asyncio.sleep(0)                 # let the scheduled reply run
        return session

    session = asyncio.run(press())
    assert replies == [(OWNER, "[daemon] up · house LIVE · sitting closed")]
    assert session["payload"] is None and session["next"] is None
    assert session["notes"] == [("info", "answer sent to your chat")]
    assert "house" not in str(session)          # the answer appears nowhere in the IQ result
    assert audits == [(OWNER, "adhoc:status", "answered via=adhoc")]


def test_a_stranger_press_is_refused_and_nothing_is_sent(monkeypatch):
    """source: spec proposals/xlii-mojo.md §M2 brief rule 1 (execute re-checks the sender) and rule 4 (the audit line, via=adhoc)"""
    import asyncio

    replies, audits = [], []
    d = _daemon(monkeypatch, replies, audits)

    async def press():
        with pytest.raises(XMPPError):
            d._adhoc_start({"from": JID("x@elsewhere.example/a")}, _session("status"))
        await asyncio.sleep(0)

    asyncio.run(press())
    assert replies == []
    assert audits == [("x@elsewhere.example", "adhoc:status", "rejected via=adhoc")]


def test_a_rate_limited_sender_is_refused_before_the_command_runs(monkeypatch):
    """source: spec proposals/xlii-mojo.md §M2 brief rule 4 (same audit as a chat dispatch) — the chat path's rate limit holds for buttons too"""
    replies, audits = [], []
    d = _daemon(monkeypatch, replies, audits)
    d.rate_limiter = SimpleNamespace(check=lambda sender: (False, "slow down"))
    with pytest.raises(XMPPError):
        d._adhoc_start({"from": JID(OWNER + "/phone")}, _session("help"))
    assert replies == [] and audits[0][2].startswith("rate-limited via=adhoc")
