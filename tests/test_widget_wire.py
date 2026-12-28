"""The wire every widget seat shares, and scribe's pad on it (proposals/
widget-wire.md; xlii-mojo docs/widgets/wire.md, scribe.md; speak-easy #28,
#30): a widget's encrypted message is answered by code at the seat that
serves it, is never a seat turn anywhere, and a seat says which widgets it
serves."""
from __future__ import annotations

import asyncio
import json
import stat
import sys
import time
import types
from xml.etree import ElementTree as ET

import pytest

from tests.test_seat_jids import _House, _Mouth, _Xep  # the seat-jids fakes (classes only)

from xlii import scribe_inbox as SI
from xlii import seat_mouths as SM
from xlii import widget_wire as WW

THREAD = "{jabber:client}thread"
STORE = "{urn:xmpp:hints}store"
NO_STORE = "{urn:xmpp:hints}no-store"
OWNER = "me@home.example"


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A temp config and home: scribe's desk is under it."""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    import xlii.config as C
    from xlii.config import GlobalConfig

    (tmp_path / "cfg").mkdir(exist_ok=True)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "cfg" / "config.json")
    cfg = GlobalConfig.load()
    cfg.xmpp = {"domain": "home.example"}
    cfg.save()
    return GlobalConfig


class _Stanza(dict):
    def __init__(self, sender, *, thread="t-pad", held_s=0):
        super().__init__({"type": "chat", "from": sender, "body": ""})
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, THREAD).text = thread
        if held_s:
            when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - held_s))
            ET.SubElement(self.xml, "{urn:xmpp:delay}delay", stamp=when)


class _Sealed:
    def __init__(self):
        self.xml = ET.Element("{jabber:client}message")
        ET.SubElement(self.xml, STORE)


def _door(house_fixture, monkeypatch, body, *, seat="scribe", sender=OWNER + "/phone", lane=True, busy=False,
          thread="t-pad", held_s=0, answer="kept"):
    """One message through the seat's real door (handle_dm): ``(house, [(to, answer, stanza)], turns)``."""
    h = _House([OWNER])
    m = _Mouth(SM.SeatAccount(seat, f"{seat}@home.example", seat), h,
               _Xep(encrypted=True, body=body if isinstance(body, str) else json.dumps(body)))
    m.plain = []
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: lane)
    if busy:
        monkeypatch.setattr(SM, "states", lambda cfg: {seat: (SM.BUSY, "busy")})
    sent, turns = [], []

    async def send(client, to, text, dress=None):
        sealed = _Sealed()
        if dress is not None:
            dress(sealed)
        sent.append((to, json.loads(text) if text.startswith("{") else text, sealed))

    def run_seat(name, ask):
        turns.append(ask)
        return type("A", (), {"ok": True, "reply": answer, "detail": ""})()

    asyncio.run(SM.handle_dm(m, _Stanza(sender, thread=thread, held_s=held_s), cfg_load=house_fixture.load,
                             run_seat=run_seat, send=send))
    return h, sent, turns


def _note(nid="n1", text="order 3/8 end mills", bucket="Shop", **over):
    return {"scribe": 1, "cmd": "note", "id": nid, "bucket": bucket, "at": int(time.time()) - 60, "text": text, **over}


def _inbox(tmp_path):
    folder = tmp_path / ".xlii" / "agents" / "scribe" / "desk" / "inbox"
    files = sorted(p for p in folder.glob("*.md")) if folder.is_dir() else []
    return folder, "".join(p.read_text(encoding="utf-8") for p in files)


# --------------------------------------------------------------------------- #
#  the wire
# --------------------------------------------------------------------------- #

def test_a_wire_message_carries_one_widgets_name_and_anything_else_is_not_one():
    """source: spec xlii-mojo docs/widgets/wire.md §What travels (a JSON object that carries the widget's own manifest name as a key with the integer 1; a body that names two widgets is nobody's)"""
    assert WW.ask_of('{"scribe": 1, "cmd": "hello"}') == ("scribe", {"scribe": 1, "cmd": "hello"})
    assert WW.ask_of('{"maps": 2, "cmd": "hello"}') is None                                           # speak-easy #69: key must be int 1
    assert WW.ask_of('{"maps": 1, "scribe": 1, "cmd": "hello"}')[0] == ""                             # two: nobody's
    assert WW.ask_of('{"toolroom": 1, "cmd": "close_shift"}')[0] == "toolroom"
    assert WW.ask_of('{"appster": 1, "cmd": "hello"}') == ("appster", {"appster": 1, "cmd": "hello"})
    assert WW.ask_of('{"calendar": 1, "cmd": "hello"}')[0] == ""                                      # a widget this box does not know
    for not_a_message in ("file this note for me", '{"note": "a json a person typed"}', '["scribe", 1]', '{"scribe": 1',
                          "", '{"cmd": "hello"}'):
        assert WW.ask_of(not_a_message) is None
    assert WW.ask_of(json.dumps({"scribe": 1, "cmd": "note", "text": "x" * WW.ASK_MAX})) is None


def test_a_seat_says_which_widgets_it_serves(monkeypatch):
    """source: spec speak-easy #28 (`urn:xlii:seat:0` on every seat's address; `urn:xlii:widget:<name>` for each widget it serves: dj on dj, maps on atlas; a seat with no widget advertises only the first)"""
    assert WW.features_of("dj") == ["urn:xlii:seat:0", "urn:xlii:widget:dj"]
    assert WW.features_of("atlas") == ["urn:xlii:seat:0", "urn:xlii:widget:maps", "urn:xlii:widget:runs"]
    assert WW.features_of("scribe") == ["urn:xlii:seat:0", "urn:xlii:widget:scribe"]
    assert WW.features_of("turner") == ["urn:xlii:seat:0", "urn:xlii:widget:toolroom"]
    assert WW.features_of("appster") == ["urn:xlii:seat:0", "urn:xlii:widget:appster"]
    assert WW.features_of("iris") == ["urn:xlii:seat:0"]

    class _Disco:
        def __init__(self):
            self.features = []

        def add_feature(self, f):
            self.features.append(f)

    class _Session(dict):
        def __init__(self):
            super().__init__({"xep_0030": _Disco()})
            self.plugins = []

        def register_plugin(self, name):
            self.plugins.append(name)

    s = _Session()
    assert SM.say_widgets(s, "atlas") == ["urn:xlii:seat:0", "urn:xlii:widget:maps", "urn:xlii:widget:runs"]
    assert s["xep_0030"].features == ["urn:xlii:seat:0", "urn:xlii:widget:maps", "urn:xlii:widget:runs"] and s.plugins == ["xep_0115"]
    broken = _Session()
    broken.register_plugin = lambda name: (_ for _ in ()).throw(RuntimeError("no caps"))
    assert SM.say_widgets(broken, "dj") == []                         # it still logs in, saying nothing


def test_the_real_session_carries_the_features_in_its_service_discovery():
    """source: spec speak-easy #28 §Done when (a test that a seat's disco#info carries the features for its widgets and no others)"""
    pytest.importorskip("slixmpp")
    mouth = SM._mouth_class()(SM.SeatAccount("atlas", "atlas@home.example", "atlas"), "pw", None)
    mouth.register_plugin("xep_0030")
    assert SM.say_widgets(mouth, "atlas") == ["urn:xlii:seat:0", "urn:xlii:widget:maps", "urn:xlii:widget:runs"]
    info = asyncio.run(mouth["xep_0030"].get_info(jid=mouth.boundjid, local=True))
    said = {f for f in info["features"] if f.startswith("urn:xlii:")}        # a local read answers the DiscoInfo itself
    assert said == {"urn:xlii:seat:0", "urn:xlii:widget:maps", "urn:xlii:widget:runs"} and "xep_0115" in mouth.plugin


def test_a_seat_says_its_widgets_again_under_the_address_its_login_gives_it():
    """source: live 2026-12-13 (speak-easy #28: the phone's capability cache held five seat sessions and no urn:xlii feature; features said before login are kept under the bare address and the bound one starts empty)"""
    class _Disco:
        """Keeps features by the session's full address, as slixmpp's does."""

        def __init__(self, session):
            self.session, self.by_address = session, {}

        def add_feature(self, f):
            self.by_address.setdefault(self.session.full, []).append(f)

    class _Caps:
        def __init__(self, session):
            self.session, self.carried, self.sends = session, [], []

        async def update_caps(self, broadcast=True):
            self.sends.append(broadcast)
            self.carried.append(list(self.session["xep_0030"].by_address.get(self.session.full, [])))

    class _Session(dict):
        full = "scribe@home.example"

        def __init__(self):
            super().__init__()
            self["xep_0030"], self["xep_0115"] = _Disco(self), _Caps(self)

        def register_plugin(self, name):
            pass

    s = _Session()
    wanted = ["urn:xlii:seat:0", "urn:xlii:widget:scribe"]
    assert SM.say_widgets(s, "scribe") == wanted
    s.full = "scribe@home.example/first"                               # login: a new address, nothing said under it
    assert "scribe@home.example/first" not in s["xep_0030"].by_address
    assert asyncio.run(SM.say_widgets_bound(s, "scribe")) == wanted
    assert s["xep_0030"].by_address["scribe@home.example/first"] == wanted
    assert s["xep_0115"].carried == [wanted]                           # the presence's capabilities are made after
    assert s["xep_0115"].sends == [False]                              # made, not sent: presence is the tick's
    s.full = "scribe@home.example/second"                              # a reconnect is another new address
    assert asyncio.run(SM.say_widgets_bound(s, "scribe")) == wanted
    assert s["xep_0030"].by_address["scribe@home.example/second"] == wanted and len(s["xep_0115"].carried) == 2
    assert asyncio.run(SM.say_widgets_bound(s, "sarah")) == ["urn:xlii:seat:0"]   # a seat with no widget says only that
    s["xep_0115"].update_caps = None                                   # it cannot say it: it stays logged in
    assert asyncio.run(SM.say_widgets_bound(s, "scribe")) == []


def test_every_login_says_the_widgets_first_where_the_gate_can_see_it(monkeypatch):
    """source: invariant every login is a new address, so every session start says what the seat serves, and first: the tick shows the seat again once `shown` is cleared, and that presence has to carry them (speak-easy #28; the real-session tests skip wherever slixmpp is hidden, the gate included)"""
    order: list = []

    class _Client:                                                     # stands in for slixmpp.ClientXMPP
        def __init__(self, jid, password):
            self.handlers = {}

        def add_event_handler(self, name, handler):
            self.handlers[name] = handler

        async def get_roster(self):
            order.append(("roster", self.shown))

    async def bound(mouth, seat):
        order.append(("widgets", seat, mouth.shown))
        return []

    async def nothing():
        return None

    monkeypatch.setitem(sys.modules, "slixmpp", types.SimpleNamespace(ClientXMPP=_Client))
    monkeypatch.setattr(SM, "say_widgets_bound", bound)
    mouth = SM._mouth_class()(SM.SeatAccount("atlas", "atlas@home.example", "atlas"), "pw", None)
    monkeypatch.setattr(mouth, "_publish_avatar", nothing)
    shown = (SM.AVAILABLE, "free")
    for _login in ("the first", "a reconnect"):
        del order[:]
        mouth.shown = shown                                            # what the last tick showed
        asyncio.run(mouth.handlers["session_start"](None))
        assert order[0] == ("widgets", "atlas", shown)                 # first of all, the tick not yet told to show again
        assert mouth.shown is None                                     # then it is: the next presence carries them


def test_the_real_session_still_carries_the_features_once_it_is_bound(monkeypatch):
    """source: live 2026-12-13 (speak-easy #28, the xlii-mojo agent's reproduction on slixmpp 1.17.0: after session_bind the bound address holds caps, disco#info, jabber:x:data and ping, and no urn:xlii feature)"""
    slixmpp = pytest.importorskip("slixmpp")

    async def run():
        mouth = SM._mouth_class()(SM.SeatAccount("atlas", "atlas@home.example", "atlas"), "pw", None)
        mouth.register_plugin("xep_0030")
        mouth.register_plugin("xep_0199")
        SM.say_widgets(mouth, "atlas")

        async def nothing(*a, **k):
            return None

        monkeypatch.setattr(mouth, "get_roster", nothing)
        monkeypatch.setattr(mouth, "_publish_avatar", nothing)
        seen = []
        for resource in ("first", "second"):                           # a login, then a reconnect
            mouth.boundjid = slixmpp.JID(f"atlas@home.example/{resource}")
            mouth.event("session_bind", mouth.boundjid)
            await asyncio.sleep(0.05)                                  # the plugins' own bind handlers have run
            async def said():                                          # a local read is the live record: read it now
                info = await mouth.plugin["xep_0030"].get_info(jid=mouth.boundjid.full, local=True)
                return {f for f in info["features"] if f.startswith("urn:xlii:")}

            before = await said()
            await mouth._on_start(None)                                # what every session start runs
            ver = await mouth.plugin["xep_0115"].get_verstring(mouth.boundjid.full)
            seen.append((before, await said(), bool(ver)))
        return seen

    wanted = {"urn:xlii:seat:0", "urn:xlii:widget:maps", "urn:xlii:widget:runs"}
    assert asyncio.run(run()) == [(set(), wanted, True), (set(), wanted, True)]


def test_a_session_start_sends_no_presence_of_its_own_and_the_capabilities_ride_the_one_the_tick_shows(monkeypatch):
    """source: invariant a seat's presence is its state (the house DARK or the seat benched reads unavailable, xlii/seat_mouths.py); a session start makes the capabilities and sends nothing, and they ride the presence the tick shows (speak-easy #28)"""
    slixmpp = pytest.importorskip("slixmpp")

    def brief(raw):
        if not raw.startswith("<presence"):
            return raw
        kind = "unavailable" if 'type="unavailable"' in raw else "dnd" if "<show>dnd</show>" in raw else "available"
        return (kind, "<c " in raw)                                    # what it says, and whether capabilities ride it

    async def login(state, *, tick_first):
        mouth = SM._mouth_class()(SM.SeatAccount("atlas", "atlas@home.example", "atlas"), "pw", None)
        mouth.register_plugin("xep_0030")
        mouth.register_plugin("xep_0199")
        SM.say_widgets(mouth, "atlas")

        async def nothing(*a, **k):
            return None

        monkeypatch.setattr(mouth, "get_roster", nothing)
        monkeypatch.setattr(mouth, "_publish_avatar", nothing)
        wire = []
        monkeypatch.setattr(mouth, "send_raw", lambda data: wire.append(brief(str(data))))

        async def settled():                                           # the loop has turned: what was handed over is out
            for _ in range(400):
                await asyncio.sleep(0)
            return list(wire)

        pump = asyncio.ensure_future(mouth.run_filters())              # slixmpp's own send queue and out-filters
        try:
            if tick_first:
                mouth.show(state)                                      # the loop's first tick: slixmpp holds it until login
            mouth.boundjid = slixmpp.JID("atlas@home.example/first")
            mouth.event("session_bind", mouth.boundjid)
            mouth.sessionstarted = True                                # as slixmpp's bind does, then the event
            mouth.event("session_start")
            at_login = await settled()
            del wire[:]
            mouth.show(state)                                          # the next tick
            return at_login, await settled()
        finally:
            pump.cancel()

    free, busy, benched = (SM.AVAILABLE, "free"), (SM.BUSY, "busy"), (SM.UNAVAILABLE, "benched")
    # a login before the seat has shown anything: nothing goes out until the tick says what the seat is
    assert asyncio.run(login(benched, tick_first=False)) == ([], [("unavailable", False)])
    assert asyncio.run(login(busy, tick_first=False)) == ([], [("dnd", True)])
    # the first tick came before the login: that presence and no other, and the tick after it carries the capabilities
    at_login, next_tick = asyncio.run(login(free, tick_first=True))
    assert [kind for kind, _caps in at_login] == ["available"] and next_tick == [("available", True)]
    assert asyncio.run(login(benched, tick_first=True)) == ([("unavailable", False)], [("unavailable", False)])


# --------------------------------------------------------------------------- #
#  scribe's pad
# --------------------------------------------------------------------------- #

def test_hello_names_the_seat_and_what_the_pad_may_send(house):
    """source: spec xlii-mojo docs/widgets/scribe.md §Phase 2 wire ({"scribe": 1, "ack": "hello", "seat": "scribe", "can": ["note", "batch"]})"""
    assert SI.run("scribe", {"scribe": 1, "cmd": "hello"}) == (
        {"scribe": 1, "ack": "hello", "seat": "scribe", "can": ["note", "batch", "lists"]}, "hello")
    doc, words = SI.run("scribe", {"scribe": 2, "cmd": "hello"})
    assert doc["no"] == "bad-ask" and "scribe 1" in doc["line"]
    assert SI.run("scribe", {"scribe": 1, "cmd": "forget-all"})[0]["no"] == "bad-ask"


def test_a_note_is_filed_into_the_seats_own_desk_under_its_time_and_bucket(house, tmp_path):
    """source: spec speak-easy #30 (a narrow OMEMO door on scribe: appending notes to its local inbox) + xlii-mojo docs/widgets/scribe.md §Phase 2 wire ({"ack": "note", "id": "n1", "line": "Filed to …"})"""
    at = int(time.time()) - 3600
    doc, words = SI.run("scribe", _note(at=at, text="order 3/8 end mills\n  two flute, stub length  "), "t-pad")
    month = time.strftime("%Y-%m.md")
    assert doc == {"scribe": 1, "ack": "note", "id": "n1", "line": f"Filed to inbox/{month}"} and words == "note filed"
    folder, text = _inbox(tmp_path)
    assert text == f"## {time.strftime('%Y-%m-%d %H:%M', time.localtime(at))} · shop\n\norder 3/8 end mills\n  two flute, stub length\n\n"
    assert stat.S_IMODE((folder / month).stat().st_mode) == 0o600 and stat.S_IMODE(folder.stat().st_mode) == 0o700
    for bad in ({"id": ""}, {"text": "   "}, {"text": 7}):
        doc, words = SI.run("scribe", _note(**bad), "t-pad")
        assert doc["no"] == "bad-ask" and words == "note bad-ask"
    assert _inbox(tmp_path)[1] == text


def test_a_note_sent_twice_is_filed_once_and_acked_both_times(house, tmp_path):
    """source: spec xlii-mojo docs/widgets/scribe.md §Storage & privacy rules 4 (60 s with no ack reverts a note to "on phone": the page sends it again, and it must not be filed twice)"""
    assert SI.run("scribe", _note(), "t-pad")[1] == "note filed"
    doc, words = SI.run("scribe", _note(), "t-pad")
    assert doc["ack"] == "note" and doc["id"] == "n1" and "no" not in doc and words == "note again"
    assert _inbox(tmp_path)[1].count("order 3/8 end mills") == 1
    assert SI.run("scribe", _note(), "t-another-pad")[1] == "note filed"          # another pad's n1 is another note
    assert _inbox(tmp_path)[1].count("order 3/8 end mills") == 2


def test_a_batch_files_its_notes_and_answers_the_ids_it_filed(house, tmp_path):
    """source: spec xlii-mojo docs/widgets/scribe.md §Phase 2 wire ({"cmd": "batch", "notes": […]} → {"ack": "batch", "ids": ["n1"], "line": "Filed 1 note to inbox/"}; the page sends at most 20 a message)"""
    SI.run("scribe", _note("n2", "already here"), "t-pad")
    notes = [{"id": "n1", "bucket": "idea", "at": int(time.time()), "text": "a pack per trade"},
             {"id": "n2", "bucket": "idea", "text": "already here"}, {"id": "n3", "bucket": "Speak-Easy", "text": "answer #30"},
             {"id": "", "text": "no id"}, {"id": "n5", "text": ""}, "not a note"]
    doc, words = SI.run("scribe", {"scribe": 1, "cmd": "batch", "notes": notes}, "t-pad")
    month = time.strftime("%Y-%m.md")
    assert doc == {"scribe": 1, "ack": "batch", "ids": ["n1", "n2", "n3"], "line": f"Filed 3 notes to inbox/{month}"}
    assert words == "batch 3 filed, 1 again"
    text = _inbox(tmp_path)[1]
    assert text.count("already here") == 1 and "· idea\n\na pack per trade" in text and "· speak-easy\n\nanswer #30" in text
    assert SI.run("scribe", {"scribe": 1, "cmd": "batch", "notes": []})[0]["no"] == "bad-ask"
    too_many = [{"id": f"m{i}", "text": "x"} for i in range(SI.BATCH_MAX + 1)]
    doc, words = SI.run("scribe", {"scribe": 1, "cmd": "batch", "notes": too_many}, "t-pad")
    assert doc["no"] == "bad-ask" and "at most 50" in doc["line"] and "m0" not in _inbox(tmp_path)[1]


# --------------------------------------------------------------------------- #
#  the door
# --------------------------------------------------------------------------- #

def test_the_door_files_the_pads_note_by_code_and_answers_on_its_thread(house, monkeypatch, tmp_path):
    """source: spec xlii-mojo docs/widgets/wire.md §What the seat must do (a wire message is code, never a seat turn; answers go on the same thread, with no-store) + speak-easy #30"""
    h, sent, turns = _door(house, monkeypatch, {"scribe": 1, "cmd": "hello"})
    assert sent[0][1] == {"scribe": 1, "ack": "hello", "seat": "scribe", "can": ["note", "batch", "lists"]} and turns == []
    h, sent, turns = _door(house, monkeypatch, _note())
    ((to, doc, sealed),) = sent
    assert to == OWNER and doc["ack"] == "note" and doc["id"] == "n1" and turns == []
    assert sealed.xml.find(THREAD).text == "t-pad" and sealed.xml.find(NO_STORE) is not None and sealed.xml.find(STORE) is None
    assert "order 3/8 end mills" in _inbox(tmp_path)[1]
    assert (OWNER, None, "seat scribe: scribe note filed") in h.audits


def test_scribe_still_takes_a_turn_on_what_is_typed_to_it(house, monkeypatch):
    """source: owner 2026-12-13 "we have to work on scribe also. he has a widget now and doesnt know it" — the pad is added to a seat that talks: typed text is its ordinary turn, unlike atlas"""
    h, sent, turns = _door(house, monkeypatch, "start a notepad on the family pack", answer="kept: notepads/family-pack.md")
    assert turns == ["start a notepad on the family pack"]
    assert [(to, text) for to, text, _ in sent] == [(OWNER, "kept: notepads/family-pack.md")]


def test_a_widgets_message_is_never_a_seat_turn_at_a_seat_that_does_not_serve_it(house, monkeypatch, tmp_path):
    """source: invariant a widget opened in the wrong seat's chat says hello and hears nothing: its JSON is never handed to a brain, and nothing is filed"""
    for seat, body in (("scribe", {"maps": 1, "cmd": "hello"}), ("iris", {"scribe": 1, "cmd": "hello"}),
                       ("iris", _note()), ("scribe", {"toolroom": 1, "cmd": "close_shift", "jobs": []}),
                       ("turner", {"scribe": 1, "cmd": "hello"}), ("scribe", {"calendar": 1, "cmd": "hello"}),
                       ("scribe", {"maps": 1, "scribe": 1, "cmd": "hello"})):
        h, sent, turns = _door(house, monkeypatch, body, seat=seat)
        assert sent == [] and turns == [], (seat, body)
        assert (OWNER, None, f"seat {seat}: wire: a message for a widget this seat does not serve, not read") in h.audits
    assert _inbox(tmp_path)[1] == ""


def test_a_held_note_is_stale_a_closed_lane_says_why_and_a_busy_scribe_still_files(house, monkeypatch, tmp_path):
    """source: spec xlii-mojo docs/widgets/wire.md §What the seat must do (the door rules of speak-easy #27 hold for every wire seat: a message the server held over two minutes is answered stale; it is code and runs while the seat is busy) + seat-lanes L0"""
    h, sent, turns = _door(house, monkeypatch, _note(), held_s=600)
    assert sent[0][1] == {"scribe": 1, "ack": "note", "id": "n1", "no": "stale",
                          "line": "That ask came while the seat was offline; nothing ran."}
    assert _inbox(tmp_path)[1] == "" and (OWNER, None, "seat scribe: scribe note stale") in h.audits
    h, sent, turns = _door(house, monkeypatch, _note(), lane=False)
    assert sent[0][1]["no"] == "closed" and sent[0][1]["line"].startswith("This seat's lane is closed")
    assert _inbox(tmp_path)[1] == ""
    h, sent, turns = _door(house, monkeypatch, _note(), busy=True)
    assert sent[0][1]["ack"] == "note" and "no" not in sent[0][1] and "order 3/8" in _inbox(tmp_path)[1]


def test_a_widget_file_arriving_at_scribe_is_not_greeted_and_not_a_turn(house, monkeypatch):
    """source: spec xlii-mojo docs/widgets/wire.md §What the seat must do (an arriving .xdc is not greeted: the link does not name the widget; wait for hello)"""
    h, sent, turns = _door(house, monkeypatch, "aesgcm://home.example/upload/k/scribe.xdc#abcd")
    assert sent == [] and turns == []
    assert (OWNER, None, "seat scribe: scribe: a widget file arrived, not greeted") in h.audits


def test_a_widget_file_is_never_a_seats_ask_at_a_seat_that_serves_no_widget(house, monkeypatch):
    """source: live 2026-12-13 00:59 (a widget's file sent into turner's chat ran turner on its link: "… is not a shelf address, node path, or machine file — I have no tool that opens it")"""
    for seat, said in (("gauge", "wire"), ("iris", "wire"), ("turner", "toolroom")):
        h, sent, turns = _door(house, monkeypatch, "aesgcm://home.example/upload/k/toolroom.xdc#abcd", seat=seat)
        assert sent == [] and turns == []
        assert (OWNER, None, f"seat {seat}: {said}: a widget file arrived, not greeted") in h.audits
    h, sent, turns = _door(house, monkeypatch, "what does G83 do", seat="turner", answer="looked up")
    assert turns == ["what does G83 do"]                               # what is typed is still its turn


def test_the_audit_counts_notes_and_never_says_one(house, monkeypatch, caplog):
    """source: spec xlii-mojo docs/widgets/wire.md §What the seat must do (the audit carries no private text) + speak-easy #30 (the audit without the note's text)"""
    lines = []
    for body in (_note("n1", "call the dentist about Thursday", "Errand"),
                 {"scribe": 1, "cmd": "batch", "notes": [{"id": "n2", "bucket": "bug", "text": "the gate hangs on freecad"},
                                                         {"id": "n1", "bucket": "errand", "text": "call the dentist about Thursday"}]}):
        h, sent, turns = _door(house, monkeypatch, body)
        lines += [status for _s, _b, status in h.audits]
    monkeypatch.setattr(SI, "file_notes", lambda *a: (_ for _ in ()).throw(OSError("disk full writing 'call the dentist'")))
    h, sent, turns = _door(house, monkeypatch, _note("n9", "call the dentist again"))
    lines += [status for _s, _b, status in h.audits]
    assert sent[0][1]["no"] == "closed" and "dentist" not in sent[0][1]["line"]
    assert lines == ["seat scribe: scribe note filed", "seat scribe: scribe batch 2 filed, 1 again", "seat scribe: scribe note failed"]
    said = "\n".join(lines) + "\n" + caplog.text
    assert not [w for w in ("dentist", "Thursday", "freecad", "errand", "bug", "n1", "n9", "t-pad") if w in said]


def test_scribe_is_told_where_the_pads_notes_land():
    """source: owner 2026-12-13 "he has a widget now and doesnt know it\""""
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["scribe"].role
    assert "PHONE INBOX." in role and "inbox/<year>-<month>.md" in role and "filed by the house, not by you" in role
