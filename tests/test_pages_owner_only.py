"""Offline tests: every agent's widget page answers only the owner (speak-easy #88).

source: xlii/seat_mouths.py, xlii/widget_wire.py
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from xlii import maps_remote as MR
from xlii import seat_mouths as SM
from xlii import widget_wire as WW
from xlii.daemon_gate import DaemonConfig

OWNER = "sample_owner@example.test"
GUEST = "sample_guest@example.test"


class _FakeStanza:
    def __init__(self, sender: str, *, thread: str = "") -> None:
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, "{jabber:client}thread").text = thread
        self._vals = {"type": "chat", "from": sender, "body": ""}

    def __getitem__(self, key: str) -> str:
        return self._vals[key]


class _FakeInner:
    def __init__(self, body: str) -> None:
        self._body = body
        self.xml = ET.Element("{jabber:client}message")

    def __getitem__(self, key: str) -> str:
        return self._body if key == "body" else ""


class _FakeXEP:
    def __init__(self, body: str) -> None:
        self.body = body

    def is_encrypted(self, _stanza: object) -> set[str]:
        return {"eu.siacs.conversations.axolotl"}

    async def decrypt_message(self, stanza: object):
        bare = stanza["from"].split("/")[0]
        return (
            _FakeInner(self.body),
            SimpleNamespace(trust_level_name="TRUSTED", device_id=7, bare_jid=bare, identity_key="samplekey"),
        )


def _make_mouth(
    tmp_path: Path,
    seat: str,
    body: str,
    *,
    allowed: list[str],
    admins: list[str] | None,
    audits: list[str] | None = None,
):
    if admins is None:
        cfg = SimpleNamespace(allowed_jids=allowed)
    else:
        cfg = DaemonConfig(
            jid="throne@example.test",
            password_env="PW",
            state_file=tmp_path / "state",
            verbs_dir=tmp_path / "verbs",
            audit_log=tmp_path / "audit.log",
            allowed_jids=allowed,
            max_per_minute=30,
            lockout_threshold=5,
            lockout_duration_s=300,
            fallback_enabled=False,
            fallback_workspace=tmp_path,
            admin_jids=admins,
        )
    house = SimpleNamespace(
        cfg=cfg,
        rate_limiter=SimpleNamespace(check=lambda _s: (True, "")),
        boundjid=SimpleNamespace(bare="throne@example.test"),
        _audit=(lambda _s, _c, msg: audits.append(msg)) if audits is not None else (lambda *_a: None),
    )
    xep = _FakeXEP(body)

    class _Mouth:
        def __init__(self) -> None:
            self.account = SimpleNamespace(
                seat=seat,
                jid=f"{seat}@example.test",
                localpart=seat,
                bench=False,
            )
            self.house = house
            self.started_at = 0.0
            self.running = False

        def show(self, _state) -> None:
            pass

        def __getitem__(self, key: str):
            assert key == "xep_0384"
            return xep

    return _Mouth(), xep


def _send_dm(
    tmp_path: Path,
    monkeypatch,
    *,
    seat: str,
    sender: str,
    body: str,
    thread: str = "sample-thread",
    allowed: list[str] | None = None,
    admins: list[str] | None = None,
    run_seat=None,
):
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    audits: list[str] = []
    sent: list[tuple[str, str, ET.Element]] = []
    mouth, _ = _make_mouth(
        tmp_path,
        seat,
        body,
        allowed=allowed if allowed is not None else [OWNER, GUEST],
        admins=admins,
        audits=audits,
    )

    async def _fake_send(_mouth, to: str, text: str, *, dress=None):
        st = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(st)
        sent.append((to, text, st.xml))
        return True

    kwargs = {"cfg_load": lambda: SimpleNamespace(xmpp={}), "send": _fake_send}
    if run_seat is not None:
        kwargs["run_seat"] = run_seat

    asyncio.run(SM.handle_dm(mouth, _FakeStanza(f"{sender}/phone", thread=thread), **kwargs))
    return sent, audits


@pytest.mark.parametrize(
    ("seat", "widget", "ask"),
    [
        ("atlas", "maps", {"maps": 1, "cmd": "places", "id": "p1"}),
        ("atlas", "maps", {"maps": 1, "cmd": "name", "id": "n1", "name": "Sample Home", "at": None}),
        ("courier", "courier", {"courier": 1, "cmd": "hello", "id": "c1"}),
        ("scribe", "scribe", {"scribe": 1, "cmd": "hello", "id": "s1"}),
        ("turner", "toolroom", {"toolroom": 1, "cmd": "hello", "id": "t1"}),
        ("appster", "appster", {"appster": 1, "cmd": "hello", "id": "a1"}),
        ("quentin", "lyria", {"lyria": 1, "cmd": "hello", "id": "q1"}),
    ],
)
def test_guest_page_ask_is_refused_and_runs_nothing(tmp_path, monkeypatch, seat, widget, ask):
    """source: spec speak-easy #88 (every agent's widget page refuses a guest on the allow list
    before widget_wire.handle runs anything)."""
    ran: list[str] = []

    async def _forbid_handle(*_a, **_kw):
        ran.append("ran")
        raise AssertionError("widget_wire.handle must not run for a guest")

    monkeypatch.setattr(WW, "handle", _forbid_handle)

    sent, audits = _send_dm(
        tmp_path,
        monkeypatch,
        seat=seat,
        sender=GUEST,
        body=json.dumps(ask),
        admins=[OWNER],
    )

    assert not ran
    assert len(sent) == 1
    to, text, xml = sent[0]
    assert to == GUEST
    doc = json.loads(text)
    assert doc[widget] == 1
    assert doc["ack"] == ask["cmd"]
    assert doc["id"] == ask["id"]
    assert doc["no"] == "closed"
    assert "owner" in doc["line"].lower()
    assert xml.find("{jabber:client}thread").text == "sample-thread"
    assert xml.find(f"{{{WW.NS_HINTS}}}no-store") is not None
    assert any("refused (not owner)" in line for line in audits)
    assert all("Sample Home" not in line for line in audits)


def test_every_page_the_house_serves_refuses_a_guest(tmp_path, monkeypatch):
    """source: owner 2026-12-25 "yes to all three" (speak-easy #88: every agent's page answers only
    the owner; the pages are read from the house's own list, so one added later is asked too)."""
    pages = WW.wires()
    # a house where appster has made no app yet serves "made" at no seat
    pages["made"] = dataclasses.replace(pages["made"], seats=frozenset({"turner"}))
    monkeypatch.setattr(WW, "wires", lambda: pages)
    ran: list[str] = []

    async def _forbid_handle(wire, *_a, **_kw):
        ran.append(wire.name)

    monkeypatch.setattr(WW, "handle", _forbid_handle)
    asked = sorted((name, seat) for name, wire in pages.items() for seat in wire.seats)
    assert {name for name, _seat in asked} == set(pages)
    for name, seat in asked:
        sent, _ = _send_dm(
            tmp_path,
            monkeypatch,
            seat=seat,
            sender=GUEST,
            body=json.dumps({name: 1, "cmd": "hello", "id": "e1"}),
            admins=[OWNER],
        )
        assert [json.loads(text).get("no") for _to, text, _xml in sent] == ["closed"], (name, seat)
    assert ran == []


def test_guest_maps_page_cannot_read_or_modify_owner_places_or_widget_memory(tmp_path, monkeypatch):
    """source: spec speak-easy #88 (guest maps page asks cannot see or delete named places
    and never record a widget thread)."""
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "places.json")
    MR.set_place("Sample Home", (12.34, -56.78))

    sent_places, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="atlas",
        sender=GUEST,
        body=json.dumps({"maps": 1, "cmd": "places", "id": "g1"}),
        admins=[OWNER],
    )
    doc = json.loads(sent_places[0][1])
    assert doc["no"] == "closed"
    assert "Sample Home" not in sent_places[0][1]

    sent_del, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="atlas",
        sender=GUEST,
        body=json.dumps({"maps": 1, "cmd": "name", "id": "g2", "name": "Sample Home", "at": None}),
        admins=[OWNER],
    )
    assert json.loads(sent_del[0][1])["no"] == "closed"
    assert MR.place_key("Sample Home") in MR.places()
    assert MR.widget_for(GUEST) is None


def test_empty_admin_jids_treats_first_allowed_as_owner_and_second_as_guest(tmp_path, monkeypatch):
    """source: spec speak-easy #88 (with empty admin_jids, daemon_owner_jid is the owner
    and any other allowlisted JID is a guest)."""
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "places.json")

    guest_sent, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="atlas",
        sender=GUEST,
        body=json.dumps({"maps": 1, "cmd": "hello", "id": "g1"}),
        allowed=[OWNER, GUEST],
        admins=[],
    )
    assert json.loads(guest_sent[0][1])["no"] == "closed"

    owner_sent, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="atlas",
        sender=OWNER,
        body=json.dumps({"maps": 1, "cmd": "hello", "id": "o1"}),
        allowed=[OWNER, GUEST],
        admins=[],
    )
    owner_doc = json.loads(owner_sent[0][1])
    assert owner_doc["ack"] == "hello"
    assert "no" not in owner_doc


def test_house_without_admin_jids_fails_closed_for_pages(tmp_path, monkeypatch):
    """source: spec speak-easy #88 (a house config without admin_jids refuses widget pages)."""
    sent, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="scribe",
        sender=OWNER,
        body=json.dumps({"scribe": 1, "cmd": "hello", "id": "f1"}),
        allowed=[OWNER],
        admins=None,
    )
    assert json.loads(sent[0][1])["no"] == "closed"


def test_owner_pages_still_work_and_guest_typed_chat_still_runs(tmp_path, monkeypatch):
    """source: spec speak-easy #88 (owner page asks still succeed; guest typed chat is untouched)."""
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "places.json")

    owner_maps, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="atlas",
        sender=OWNER,
        body=json.dumps({"maps": 1, "cmd": "hello", "id": "o1"}),
        admins=[OWNER],
    )
    assert json.loads(owner_maps[0][1])["ack"] == "hello"
    assert "no" not in json.loads(owner_maps[0][1])

    owner_scribe, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="scribe",
        sender=OWNER,
        body=json.dumps({"scribe": 1, "cmd": "hello", "id": "o2"}),
        admins=[OWNER],
    )
    assert json.loads(owner_scribe[0][1])["ack"] == "hello"
    assert "no" not in json.loads(owner_scribe[0][1])

    turns: list[tuple[str, str]] = []

    def _run_seat(seat: str, ask: str):
        turns.append((seat, ask))
        return SimpleNamespace(ok=True, reply="Sample typed reply.", detail="")

    guest_chat, _ = _send_dm(
        tmp_path,
        monkeypatch,
        seat="scribe",
        sender=GUEST,
        body="Hello from a guest",
        thread="",
        admins=[OWNER],
        run_seat=_run_seat,
    )
    assert turns == [("scribe", "Hello from a guest")]
    assert len(guest_chat) == 1
    assert "Sample typed reply." in guest_chat[0][1]
