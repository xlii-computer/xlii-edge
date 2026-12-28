"""Offline tests for atlas pushing chat-found routes to the maps widget (speak-easy #82).

source: xlii/atlas_hands.py, xlii/maps_remote.py, xlii/seat_mouths.py
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from xlii import atlas_hands as AH
from xlii import maps_remote as MR
from xlii import maps_route as ROUTE
from xlii import seat_mouths as SM
from xlii import widget_wire as WW
from xlii.daemon_gate import DaemonConfig


def _sample_route_plan(n_points: int = 8) -> dict:
    pts = [(12.34 + i * 0.002, -56.78 + i * 0.002) for i in range(n_points)]
    return {
        "m": 11_909.0,
        "s": 1440.0,
        "via": "Sample Ave",
        "line": ROUTE.encode_line(pts),
        "steps": [
            {"m": 6000, "s": 720, "say": "Head north on Sample Rd", "lat": 12.34, "lon": -56.78},
            {"m": 5909, "s": 720, "say": "Turn right onto Sample Ave", "lat": 12.35, "lon": -56.77},
        ],
    }


class _FakeStanza:
    def __init__(self, sender: str, body: str = "", *, thread: str = "") -> None:
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, "{jabber:client}thread").text = thread
        self._vals = {"type": "chat", "from": sender, "body": body}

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


def _setup_atlas_env(tmp_path: Path, monkeypatch):
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "places.json")
    MR.set_place("Sample Home", (12.34, -56.78))
    MR.set_place("Sample Park", (12.354, -56.766))
    AH.forget()
    return rt_dir


def _make_mouth(tmp_path: Path, body: str, *, allowed: list[str], admins: list[str],
                audits: list[str] | None = None):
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
    mouth = SimpleNamespace(
        account=SimpleNamespace(seat="atlas", jid="atlas@example.test", localpart="atlas", bench=False),
        house=house,
        started_at=0.0,
        running=False,
        show=lambda _s: None,
        __getitem__=lambda self, k: xep,
    )
    # Give SimpleNamespace dict-style indexing for mouth["xep_0384"]
    class _Mouth:
        def __init__(self) -> None:
            self.account = mouth.account
            self.house = house
            self.started_at = 0.0
            self.running = False

        def show(self, _state) -> None:
            pass

        def __getitem__(self, key: str):
            assert key == "xep_0384"
            return xep

    return _Mouth(), xep


def test_atlas_chat_route_pushes_to_maps_widget_and_appends_link_line(tmp_path, monkeypatch):
    """source: spec speak-easy #82 (when maps widget said hello in atlas chat, a chat turn that
    plans a route pushes {"maps":1,"push":"route",...} on the widget thread with <no-store/> and
    ends the chat reply with mojo:map?route=<id>; unique ids; no push on non-route turns; no coords in audit)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: _sample_route_plan())
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    owner = "sample_owner@example.test"
    audits: list[str] = []
    mouth, xep = _make_mouth(tmp_path, "", allowed=[owner], admins=[owner], audits=audits)
    sent: list[tuple[str, str, ET.Element]] = []

    async def _fake_send(_mouth, to: str, body: str, *, dress=None):
        st = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(st)
        sent.append((to, body, st.xml))
        return True

    # 1. Maps widget says hello on its thread
    hello_body = json.dumps({"maps": 1, "cmd": "hello", "units": "mi"})
    xep.body = hello_body
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone", thread="maps-widget-t1"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        send=_fake_send,
    ))
    assert len(sent) == 1
    assert json.loads(sent[0][1])["ack"] == "hello"

    # 2. Owner asks atlas for directions -> atlas_hands.route runs inside seat turn
    sent.clear()
    audits.clear()
    xep.body = "Directions from Sample Home to Sample Park"

    def _run_atlas_directions(_seat: str, _ask: str):
        words = AH.route("Sample Home", "Sample Park", "auto")
        assert AH.no_numbers(words)
        return SimpleNamespace(ok=True, reply=f"Take Sample Rd then Sample Ave.\n{words}", detail="")

    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_run_atlas_directions,
        send=_fake_send,
    ))

    # First message: OMEMO push on maps-widget-t1 with <no-store/>
    # Second message: chat reply ending with mojo:map?route=<id>
    assert len(sent) == 2
    push_to, push_body, push_xml = sent[0]
    chat_to, chat_body, _chat_xml = sent[1]
    assert push_to == owner and chat_to == owner

    push_doc = json.loads(push_body)
    assert push_doc["maps"] == 1
    assert push_doc["push"] == "route"
    assert "ack" not in push_doc
    rid1 = push_doc["id"]
    assert isinstance(rid1, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", rid1)
    assert rid1 != "c1"
    assert isinstance(push_doc["at"], int)
    assert push_doc["route"]["to"]["name"] == "Sample Park"
    assert push_doc["route"]["profile"] == "auto"
    assert push_doc["route"]["m"] == 11909
    assert push_doc["route"]["s"] == 1440
    assert push_doc["route"]["line"]
    assert len(push_doc["route"]["steps"]) == 2
    assert "mi" in push_doc["line"] and "Sample Ave" in push_doc["line"]
    assert WW.size_of(push_doc) <= MR.ANSWER_MAX
    assert push_xml.find("{jabber:client}thread").text == "maps-widget-t1"
    assert push_xml.find(f"{{{WW.NS_HINTS}}}no-store") is not None

    assert chat_body.splitlines()[-1] == f"mojo:map?route={rid1}"

    # Audit recorded the push and carries zero place names or coordinates
    audit_joined = "\n".join(audits)
    assert f"push route {rid1}" in audit_joined
    assert "Sample Home" not in audit_joined
    assert "Sample Park" not in audit_joined
    assert "12.34" not in audit_joined
    assert "-56.78" not in audit_joined

    # 3. Second directions turn gets a distinct id within the phone's token contract
    sent.clear()
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_run_atlas_directions,
        send=_fake_send,
    ))
    assert len(sent) == 2
    rid2 = json.loads(sent[0][1])["id"]
    assert isinstance(rid2, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", rid2)
    assert rid2 != rid1
    assert sent[1][1].splitlines()[-1] == f"mojo:map?route={rid2}"

    # 4. Non-route chat turn sends NO push and NO mojo:map link
    sent.clear()
    xep.body = "What places do I have saved?"
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=lambda _s, _a: SimpleNamespace(ok=True, reply="You have Sample Home and Sample Park.", detail=""),
        send=_fake_send,
    ))
    assert len(sent) == 1
    assert "mojo:map?route=" not in sent[0][1]


def test_no_maps_widget_hello_sends_neither_push_nor_link(tmp_path, monkeypatch):
    """source: spec speak-easy #82 (with no maps widget that said hello in the chat,
    send neither the route push nor the mojo:map link line)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: _sample_route_plan())
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    owner = "sample_owner@example.test"
    mouth, xep = _make_mouth(tmp_path, "Directions to Sample Park", allowed=[owner], admins=[owner])
    sent: list[tuple[str, str, ET.Element]] = []

    async def _fake_send(_mouth, to: str, body: str, *, dress=None):
        st = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(st)
        sent.append((to, body, st.xml))
        return True

    def _run_route(_s, _a):
        words = AH.route("Sample Home", "Sample Park", "auto")
        return SimpleNamespace(ok=True, reply=words, detail="")

    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_run_route,
        send=_fake_send,
    ))
    assert len(sent) == 1
    assert "mojo:map?route=" not in sent[0][1]


def test_guest_sender_never_gets_route_push_or_link(tmp_path, monkeypatch):
    """source: invariant speak-easy #82 (routes go only to the owner's own paired phone, never a guest)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: _sample_route_plan())
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    owner = "sample_owner@example.test"
    guest = "sample_guest@example.test"
    mouth, xep = _make_mouth(tmp_path, "", allowed=[owner, guest], admins=[owner])
    sent: list[tuple[str, str, ET.Element]] = []

    async def _fake_send(_mouth, to: str, body: str, *, dress=None):
        st = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(st)
        sent.append((to, body, st.xml))
        return True

    # Guest says hello on maps widget -> must not register widget for push
    xep.body = json.dumps({"maps": 1, "cmd": "hello"})
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{guest}/phone", thread="guest-thread"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        send=_fake_send,
    ))
    assert MR.widget_for(guest) is None

    # Guest asks for directions -> no push and no link line
    sent.clear()
    xep.body = "Directions to Sample Park"
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{guest}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=lambda _s, _a: SimpleNamespace(ok=True, reply=AH.route("Sample Home", "Sample Park"), detail=""),
        send=_fake_send,
    ))
    assert len(sent) == 1
    assert "mojo:map?route=" not in sent[0][1]


def test_a_house_with_no_owner_list_pushes_no_route(tmp_path, monkeypatch):
    """source: invariant speak-easy #82 (routes go only to the owner's own paired phone: a house
    whose config names no owner cannot tell, so it neither remembers the widget nor pushes or links)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: _sample_route_plan())
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    who = "sample_user@example.test"
    mouth, xep = _make_mouth(tmp_path, "", allowed=[who], admins=[who])
    mouth.house.cfg = SimpleNamespace(allowed_jids=[who])        # allowlisted; no owner list at all
    sent: list[tuple[str, str]] = []

    async def _fake_send(_mouth, to: str, body: str, *, dress=None):
        sent.append((to, body))
        return True

    xep.body = json.dumps({"maps": 1, "cmd": "hello"})
    asyncio.run(SM.handle_dm(mouth, _FakeStanza(f"{who}/phone", thread="sample-thread"),
                             cfg_load=lambda: SimpleNamespace(xmpp={}), send=_fake_send))
    assert MR.widget_for(who) is None

    sent.clear()
    xep.body = "Directions to Sample Park"
    asyncio.run(SM.handle_dm(
        mouth, _FakeStanza(f"{who}/phone"), cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=lambda _s, _a: SimpleNamespace(ok=True, reply=AH.route("Sample Home", "Sample Park"), detail=""),
        send=_fake_send,
    ))
    assert len(sent) == 1
    assert '"push"' not in sent[0][1] and "mojo:map?route=" not in sent[0][1]
    assert AH.take_last_route() is None


def test_push_send_failure_omits_link_and_long_route_fits_40kb(tmp_path, monkeypatch):
    """source: invariant speak-easy #82 (if OMEMO push fails to send, do not append a broken link;
    long routes are thinned to stay under 40 kB)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    owner = "sample_owner@example.test"
    MR.remember_widget(owner, "maps-t1", cmd="hello", units="mi")

    # Long route with 2,500 points is thinned under ANSWER_MAX (40 kB)
    long_route = _sample_route_plan(n_points=2500)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: long_route)
    AH.route("Sample Home", "Sample Park", "auto")
    pushed = MR.consume_chat_route(owner)
    assert pushed is not None
    _th, _rid, doc, _words = pushed
    assert WW.size_of(doc) <= MR.ANSWER_MAX

    # Failed push send -> chat reply does NOT carry mojo:map?route=
    mouth, xep = _make_mouth(tmp_path, "Directions", allowed=[owner], admins=[owner])
    sent: list[tuple[str, str]] = []

    async def _send_fail_push(_mouth, to: str, body: str, *, dress=None):
        if dress is not None:
            return False  # simulate OMEMO push send failure
        sent.append((to, body))
        return True

    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=lambda _s, _a: SimpleNamespace(ok=True, reply=AH.route("Sample Home", "Sample Park"), detail=""),
        send=_send_fail_push,
    ))
    assert len(sent) == 1
    assert "mojo:map?route=" not in sent[0][1]


def test_route_ids_seeded_from_clock_never_restart_after_forget_or_reboot(tmp_path, monkeypatch):
    """source: owner 2026-12-20 "yes to all three" (speak-easy #82 follow-up: clock-seeded route
    ids do not restart at c1 after a reboot or forget, stay unique within the same tick, and
    stay within mojo-desk's 32-character [A-Za-z0-9_-] opaque token contract)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: _sample_route_plan())

    clock = [1_797_000_000.123]
    monkeypatch.setattr(MR.time, "time", lambda: clock[0])

    owner = "sample_owner@example.test"
    MR.remember_widget(owner, "maps-t1", cmd="hello", units="mi")

    # Two routes at the exact same clock tick still get distinct, valid tokens
    AH.route("Sample Home", "Sample Park", "auto")
    pushed1 = MR.consume_chat_route(owner)
    assert pushed1 is not None
    rid1 = pushed1[1]

    AH.route("Sample Home", "Sample Park", "auto")
    pushed2 = MR.consume_chat_route(owner)
    assert pushed2 is not None
    rid2 = pushed2[1]

    assert rid1 != "c1"
    assert rid2 != rid1
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,32}", rid1)
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,32}", rid2)

    # Simulate reboot or atlas forget wiping RAM widget.json, then widget says hello again later
    AH.forget()
    clock[0] += 5.0
    MR.remember_widget(owner, "maps-t2", cmd="hello", units="mi")
    AH.route("Sample Home", "Sample Park", "auto")
    pushed3 = MR.consume_chat_route(owner)
    assert pushed3 is not None
    rid3 = pushed3[1]

    assert rid3 != "c1"
    assert rid3 not in {rid1, rid2}
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,32}", rid3)


def test_box_restart_then_ordinary_maps_ask_restores_route_push(tmp_path, monkeypatch):
    """source: spec speak-easy #82 (dispatch 2026-12-20 11:35 CST: the maps widget sends hello once;
    after a box restart wipes RAM, any ordinary maps ask from the owner's phone — route, near,
    along, trip, places, name — restores the widget entry so chat routes push again, while guests
    and houses with no owner list still fail closed)."""
    _setup_atlas_env(tmp_path, monkeypatch)
    monkeypatch.setattr(ROUTE, "route_plan", lambda _a, _b, _p: _sample_route_plan())
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    owner = "sample_owner@example.test"
    guest = "sample_guest@example.test"
    mouth, xep = _make_mouth(tmp_path, "", allowed=[owner, guest], admins=[owner])
    sent: list[tuple[str, str, ET.Element]] = []

    async def _fake_send(_mouth, to: str, body: str, *, dress=None):
        st = SimpleNamespace(xml=ET.Element("{jabber:client}message"))
        if dress is not None:
            dress(st)
        sent.append((to, body, st.xml))
        return True

    # Simulate a box restart wiping RAM — widget never re-sends hello
    AH.forget()
    assert MR.widget_for(owner) is None

    # Owner's widget sends an ordinary ask (places) on its thread
    xep.body = json.dumps({"maps": 1, "cmd": "places"})
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone", thread="maps-after-restart"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        send=_fake_send,
    ))
    assert len(sent) == 1
    assert json.loads(sent[0][1])["ack"] == "places"
    assert MR.widget_for(owner) == ("maps-after-restart", "mi")

    # Owner asks atlas for directions in chat -> push + link line both arrive
    sent.clear()
    xep.body = "Directions from Sample Home to Sample Park"
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=lambda _s, _a: SimpleNamespace(ok=True, reply=AH.route("Sample Home", "Sample Park"), detail=""),
        send=_fake_send,
    ))
    assert len(sent) == 2
    push_doc = json.loads(sent[0][1])
    assert push_doc["push"] == "route"
    assert sent[0][2].find("{jabber:client}thread").text == "maps-after-restart"
    assert sent[0][2].find(f"{{{WW.NS_HINTS}}}no-store") is not None
    assert sent[1][1].splitlines()[-1] == f"mojo:map?route={push_doc['id']}"

    # Every ordinary maps ask restores the entry; unknown cmds do not
    for cmd in ("route", "near", "along", "trip", "places", "name"):
        AH.forget()
        MR.remember_widget(owner, f"maps-{cmd}", cmd=cmd, units="km")
        assert MR.widget_for(owner) == (f"maps-{cmd}", "km")
    AH.forget()
    MR.remember_widget(owner, "maps-bad", cmd="bogus")
    assert MR.widget_for(owner) is None

    # Guest sending an ordinary ask still fails closed
    xep.body = json.dumps({"maps": 1, "cmd": "places"})
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{guest}/phone", thread="guest-after-restart"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        send=_fake_send,
    ))
    assert MR.widget_for(guest) is None
