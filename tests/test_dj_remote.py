"""dj's remote (proposals/dj-remote.md): the dj widget's presses reach the dj
seat as WebXDC updates on the widget's thread and come back as the station's
state; the seat's door takes them from the owner only, never as a turn."""
from __future__ import annotations

import asyncio
import itertools
import json

import pytest
from xml.etree import ElementTree as ET

from tests.test_seat_jids import _House, _Mouth, _Xep  # the seat-jids fakes (classes only)

from xlii import dj_remote as DR
from xlii import seat_mouths as SM

X = "{urn:xmpp:webxdc:0}x"
J = "{urn:xmpp:json:0}json"
SUMMARY = "{urn:xmpp:webxdc:0}summary"
STORE = "{urn:xmpp:hints}store"
THREAD = "{jabber:client}thread"
OWNER = "me@home.example"
ON = {"on": True, "source": "setlist sunday", "title": "Hank Williams – Jambalaya", "track_s": 12.0,
      "upnext": ["a", "b"], "listening": 1, "page": "http://box:8740/", "stream": "http://box:8740/radio",
      "talk_only": False}


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A temp config with an XMPP house and no roster seat. The door needs only
    the ledger and the allowlist; seat-jids' own fixture adds a seat, and that
    leaks into tests that run after it (the Gemini card tests), so not here."""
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
    """A message as slixmpp hands it over: the headers by key, the rest as ``.xml``."""

    def __init__(self, sender, *, thread="t-1", payload=None, body="", raw=None):
        super().__init__({"type": "chat", "from": sender, "body": body})
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, THREAD).text = thread
        if payload is not None or raw is not None:
            x = ET.SubElement(self.xml, X)
            if payload is not None:
                ET.SubElement(x, J).text = json.dumps(payload)
            if raw is not None:
                raw(x)


class _Msg(dict):
    def __init__(self, wire):
        super().__init__()
        self.xml = ET.Element("{jabber:client}message")
        self.wire = wire

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if key == "thread":
            ET.SubElement(self.xml, THREAD).text = value

    def send(self):
        self.wire.append(self)


class _DjMouth(_Mouth):
    """The seat-jids fake mouth as dj, sending real-shaped messages."""

    def __init__(self, house_, xep):
        super().__init__(SM.SeatAccount("dj", "dj@home.example", "dj"), house_, xep)
        self.wire: list = []
        self.plain: list = []

    def make_message(self, mto, mtype="chat"):
        m = _Msg(self.wire)
        dict.__setitem__(m, "to", mto)
        return m


def _payload(msg):
    return json.loads(msg.xml.find(X).find(J).text)


async def _noop():
    return None


def _door(house_fixture, monkeypatch, tmp_path, stanza, *, allowed=(OWNER,), xep=None, lane=True, state=None,
          ran=None):
    """One message through the seat's real door (handle_dm) to a dj mouth."""
    cfg_cls = house_fixture
    h = _House(list(allowed))
    m = _DjMouth(h, xep or _Xep(encrypted=False))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: lane)
    monkeypatch.setattr(DR, "state_doc", lambda: dict(state or {"on": False}))
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")

    def fake_run(cmd, args, *, who):
        if ran is not None:
            ran.append((cmd, dict(args), who))
        return cmd, f"did {cmd}"

    monkeypatch.setattr(DR, "run", fake_run)
    sent = []

    def send(client, to, body):
        sent.append((to, body))
        return _noop()

    def run_seat(name, ask):
        raise AssertionError("a seat turn ran")

    asyncio.run(SM.handle_dm(m, stanza, cfg_load=cfg_cls.load, run_seat=run_seat, send=send))
    return m, h, sent


def test_a_press_is_read_from_a_webxdc_update_and_nothing_else_is():
    """source: spec proposals/dj-remote.md §The wire (a JSON payload with "dj": 1 on the widget's thread; anything else is not ours)"""
    assert DR.update_of(_Stanza(OWNER, payload={"dj": 1, "cmd": "next"})) == ("t-1", {"dj": 1, "cmd": "next"})
    assert DR.update_of(_Stanza(OWNER, thread="", payload={"dj": 1, "cmd": "next"})) is None
    assert DR.update_of(_Stanza(OWNER, payload={"game": "chess"})) is None
    assert DR.update_of(_Stanza(OWNER, payload={"dj": 2, "cmd": "next"})) is None
    assert DR.update_of(_Stanza(OWNER, raw=lambda x: ET.SubElement(x, "{urn:xmpp:webxdc:0}data"))) is None
    assert DR.update_of({"type": "chat", "from": OWNER}) is None


def test_the_widget_arriving_is_known_by_its_file_link():
    """source: spec proposals/dj-remote.md §How it reaches the chat (the file's aesgcm link ends in .xdc; a plain ask or another file is a DM)"""
    assert DR.widget_file("aesgcm://home.example/upload/abc/dj.xdc#0123abcd")
    assert DR.widget_file("https://home.example/upload/abc/dj.xdc")
    assert not DR.widget_file("https://home.example/upload/abc/photo.jpg")
    assert not DR.widget_file("play some hank")
    assert not DR.widget_file("")


def test_the_state_is_off_the_air_without_a_station_and_the_stations_status_with_one(monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §dj → app + speak-easy #49 (off the air is {"on": false} plus station; on, the whole state with the page, stream, and station)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: None)
    monkeypatch.setattr("xlii.radio.read_state", lambda: None)
    assert DR.state_doc() == {
        "on": False,
        "station": {"name": "", "default": "xlii radio", "news": False, "weather": False, "on_the": 1},
    }
    st = {"port": 8740, "binds": ["127.0.0.1", "100.64.0.1"], "source": "setlist sunday",
          "tailnet_name": "box.tail.ts.net", "talk_only": False}
    monkeypatch.setattr("xlii.radio.read_state", lambda: st)
    monkeypatch.setattr("xlii.radio.station_status",
                        lambda port: {"title": "Hank Williams – Jambalaya", "track_s": 12.5,
                                      "upnext": ["a", "b", "c", "d"], "listeners": ["phone", "laptop"]})
    got = DR.state_doc()
    assert got["on"] and got["title"] == "Hank Williams – Jambalaya" and got["listening"] == 2
    assert got["upnext"] == ["a", "b", "c"] and got["source"] == "setlist sunday"
    assert got["page"] == "http://box.tail.ts.net:8740/" and got["stream"] == "http://box.tail.ts.net:8740/radio"
    assert got["station"] == {"name": "", "default": "100.6 TS", "news": False, "weather": False, "on_the": 1}
    assert DR.summary(got) == "dj: Hank Williams – Jambalaya · 2 listening"
    assert DR.summary({"on": False}) == "dj: off the air"


def test_each_button_runs_the_radio_cards_verb_and_a_refusal_is_the_line(monkeypatch):
    """source: spec proposals/dj-remote.md §App → dj (the radio card's own verbs; ask is the request line's narrow dj; a refusal is the line, never a raise)"""
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as verbs

    calls = []
    monkeypatch.setattr("xlii.radio.read_state", lambda: {"desk": "/tmp/desk"})
    monkeypatch.setattr(verbs, "v_next", lambda a: calls.append(("next", a.desk)) or "skipped x")
    monkeypatch.setattr(verbs, "v_stop", lambda a: calls.append(("stop", a.desk)) or "radio off")
    monkeypatch.setattr(verbs, "v_start", lambda a: calls.append(("start", a.list, a.folder, a.shuffle)) or "radio on")

    def refuse(a):
        raise Refusal("nothing like that")

    monkeypatch.setattr(verbs, "v_like", refuse)
    monkeypatch.setattr("xlii.radio.ask_dj_process",
                        lambda text, who, desk="": calls.append(("ask", text, who, desk)) or "coming up")
    assert DR.run("next", {}, who=OWNER) == ("next", "skipped x")
    assert DR.run("stop", {}, who=OWNER) == ("stop", "radio off")
    assert DR.run("start", {"item": "sunday", "shuffle": True}, who=OWNER) == ("start", "radio on")
    assert DR.run("start", {}, who=OWNER)[1].startswith("say what to play")
    assert DR.run("like", {"item": "Hank"}, who=OWNER) == ("like", "nothing like that")
    assert DR.run("ask", {"text": "  play   some hank  "}, who=OWNER) == ("ask", "coming up")
    assert DR.run("now", {}, who=OWNER) == ("now", "")
    assert DR.run("rm -rf /", {}, who=OWNER)[1].startswith("no such button")
    assert calls == [("next", "/tmp/desk"), ("stop", "/tmp/desk"), ("start", "sunday", "", "yes"),
                     ("ask", "play some hank", OWNER, "/tmp/desk")]


def test_an_answer_rides_the_thread_as_a_webxdc_update_with_the_chat_rows_summary():
    """source: spec proposals/dj-remote.md §The wire (the answer is a status update on the same thread; the summary is the chat row's line; a store hint keeps it)"""
    m = _DjMouth(_House([OWNER]), _Xep())
    DR.send_update(m, OWNER, "t-9", DR.answer(ON, ack="next"), summary_line=DR.summary(ON))
    (msg,) = m.wire
    assert msg["to"] == OWNER and msg.xml.find(THREAD).text == "t-9"
    doc = _payload(msg)
    assert doc["dj"] == 1 and doc["ack"] == "next" and doc["state"] == ON and doc["at"] > 0
    assert msg.xml.find(X).find(SUMMARY).text == "dj: Hank Williams – Jambalaya · 1 listening"
    assert msg.xml.find(STORE) is not None


def test_the_door_takes_a_press_from_the_owner_unencrypted_and_runs_no_seat_turn(house, monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §The wire (a press is unencrypted and still taken from an allowlisted sender; it is code, never a seat turn; audited)"""
    ran = []
    m, h, sent = _door(house, monkeypatch, tmp_path, _Stanza(OWNER + "/phone", payload={"dj": 1, "cmd": "next"}),
                       ran=ran)
    assert ran == [("next", {"dj": 1, "cmd": "next"}, OWNER)]
    assert m.plain == [] and sent == []                        # no "OMEMO required", no DM reply
    (msg,) = m.wire
    assert _payload(msg)["ack"] == "next" and _payload(msg)["line"] == "did next"
    assert msg.xml.find(THREAD).text == "t-1" and msg["to"] == OWNER
    assert (OWNER, None, "seat dj: dj remote: next") in h.audits
    assert DR.remotes()["t-1"]["jid"] == OWNER


def test_a_stranger_and_another_seat_get_nothing_and_a_closed_lane_says_why(house, monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §The wire (an allowlisted sender only, never a seat) + seat-lanes L0 (a closed lane refuses the owner by name, nothing runs)"""
    monkeypatch.setattr(SM, "seat_accounts",                 # iris holds a seat address (no roster write:
                        lambda cfg: [SM.SeatAccount("iris", "iris@home.example", "iris")])  # it leaks into later tests)
    for sender in ("x@evil.example/a", "iris@home.example/b"):
        m, h, sent = _door(house, monkeypatch, tmp_path, _Stanza(sender, payload={"dj": 1, "cmd": "stop"}),
                           allowed=(OWNER, "iris@home.example"), ran=[])
        assert m.wire == [] and m.plain == [] and sent == []
    ran = []
    m, h, sent = _door(house, monkeypatch, tmp_path, _Stanza(OWNER + "/phone", payload={"dj": 1, "cmd": "next"}),
                       lane=False, ran=ran)
    assert ran == [] and sent == []
    (msg,) = m.wire
    assert _payload(msg)["line"].startswith("this seat's lane is closed") and "ack" not in _payload(msg)


def test_a_press_the_server_held_while_dj_was_offline_runs_nothing_and_still_answers(house, monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §The wire + seat mouths (owner 2026-11-09: no old-DM backlogs run) — a held press runs nothing; the app still gets the state"""
    monkeypatch.setattr(SM, "held_stamp", lambda mouth, stanza, now=None: 1.0)
    ran = []
    m, h, sent = _door(house, monkeypatch, tmp_path, _Stanza(OWNER + "/phone", payload={"dj": 1, "cmd": "stop"}),
                       ran=ran)
    assert ran == []
    (msg,) = m.wire
    assert _payload(msg)["state"] == {"on": False} and "offline" in _payload(msg)["line"]


def test_the_widget_arriving_in_the_chat_is_answered_with_the_state_and_starts_no_turn(house, monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §How it reaches the chat (dj answers the state on the file's thread at once, with no seat turn)"""
    xep = _Xep(encrypted=True, body="aesgcm://home.example/upload/k/dj.xdc#abcd")
    m, h, sent = _door(house, monkeypatch, tmp_path, _Stanza(OWNER + "/phone", thread="t-file"), xep=xep, state=ON)
    assert sent == []
    (msg,) = m.wire
    assert msg.xml.find(THREAD).text == "t-file" and _payload(msg)["state"] == ON
    assert msg.xml.find(X).find(SUMMARY).text == "dj: Hank Williams – Jambalaya · 1 listening"
    assert "t-file" in DR.remotes()


def test_the_tick_pushes_the_state_once_per_change_to_every_remembered_thread(monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §dj → app (a push with "push": true on each change of track or air, to the remembered threads, from the dj mouth only; the listener count alone pushes nothing)"""
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")
    DR._last_push.clear()
    m = _DjMouth(_House([OWNER]), _Xep())
    other = _DjMouth(_House([OWNER]), _Xep())
    other.account = SM.SeatAccount("iris", "iris@home.example", "iris")
    DR.remember("t-1", OWNER)
    DR.remember("t-2", OWNER)
    states = [dict(ON), dict(ON, listening=5), dict(ON, title="Next song"), {"on": False}]
    monkeypatch.setattr(DR, "state_doc", lambda: states.pop(0))
    for _ in range(4):
        DR.tick([m, other])
    assert other.wire == []
    assert [x.xml.find(THREAD).text for x in m.wire] == ["t-1", "t-2"] * 3
    assert all(_payload(x)["push"] and "ack" not in _payload(x) for x in m.wire)
    assert _payload(m.wire[-1])["state"] == {"on": False}
    assert DR.tick([]) is None and len(m.wire) == 6                       # no dj mouth, nothing to push


def test_dj_remembers_the_newest_twenty_threads_only(monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §dj → app (the last 20 threads are remembered)"""
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")
    clock = itertools.count(1000)
    monkeypatch.setattr(DR.time, "time", lambda: next(clock))
    for i in range(25):
        DR.remember(f"t-{i}", OWNER)
    kept = DR.remotes()
    assert len(kept) == 20 and "t-0" not in kept and "t-4" not in kept and "t-5" in kept and "t-24" in kept


def test_a_press_with_no_body_reaches_the_door_through_slixmpps_own_matchers(monkeypatch):
    """source: live 2026-12-08 (the dj remote's first live press, "ask", left the phone and nothing ran: slixmpp raises "message" only for a stanza with a <body>, and Cheogram sends a widget press with none)"""
    pytest.importorskip("slixmpp")
    got: list = []

    async def door(mouth, stanza, *, cfg_load):
        got.append((mouth.account.seat, DR.update_of(stanza)))

    monkeypatch.setattr(SM, "handle_dm", door)
    head = '<message xmlns="jabber:client" type="chat" from="me@home.example/phone" to="{to}">'
    x = '<x xmlns="urn:xmpp:webxdc:0"><json xmlns="urn:xmpp:json:0">{doc}</json></x>'
    press = head + "<thread>t-1</thread>" + x.format(doc='{{"dj":1,"cmd":"ask","text":"play some don williams"}}') + "</message>"
    other = head + "<thread>t-1</thread>" + x.format(doc='{{"score":3}}') + "</message>"
    with_body = press.replace("</message>", "<body>ask</body></message>")

    async def go():
        cls = SM._mouth_class()
        dj = cls(SM.SeatAccount("dj", "dj@home.example", "dj"), "pw", house=object())
        sarah = cls(SM.SeatAccount("sarah", "sarah@home.example", "sarah"), "pw", house=object())
        dj._spawn_event(ET.fromstring(press.format(to="dj@home.example")))        # the press as the phone sends it
        dj._spawn_event(ET.fromstring(other.format(to="dj@home.example")))        # another app's update: not ours
        dj._spawn_event(ET.fromstring(with_body.format(to="dj@home.example")))    # with a body: "message" has it, once
        sarah._spawn_event(ET.fromstring(press.format(to="sarah@home.example")))  # a seat with no widget: no matcher
        await asyncio.sleep(0.05)

    asyncio.run(go())
    ask = ("t-1", {"dj": 1, "cmd": "ask", "text": "play some don williams"})
    assert got == [("dj", ask), ("dj", ask)]


def test_with_no_station_the_remote_works_on_the_home_desk_not_the_daemons_folder(monkeypatch, tmp_path):
    """source: live 2026-12-08 (read on the desk: with the radio off, the remote's desk was the daemon's working folder, the owner's home; a Start with "night-shift" looked for dj's setlist there and an ask ran dj there, while dj keeps its setlists on the Home desk)"""
    from xlii import radio
    from xlii.instrument_scripts import radio as verbs
    from xlii.instruments import instrument_desk_root

    monkeypatch.setattr(radio, "read_state", lambda: None)
    monkeypatch.chdir(tmp_path)
    home = instrument_desk_root(None)
    assert DR._desk() == home and home != str(tmp_path)
    seen: list = []
    monkeypatch.setattr(verbs, "v_start", lambda ns: seen.append((ns.desk, ns.list, ns.folder)) or "radio on")
    assert DR.run("start", {"item": "night-shift"}, who=OWNER) == ("start", "radio on")
    assert seen == [(home, "night-shift", "")]
    asked: list = []
    monkeypatch.setattr(radio, "ask_dj_process", lambda text, who, *, desk="": asked.append((text, desk)) or "on it")
    assert DR.run("ask", {"text": "play some violent femmes"}, who=OWNER) == ("ask", "on it")
    assert asked == [("play some violent femmes", home)]
    monkeypatch.setattr(radio, "read_state", lambda: {"desk": "/srv/desk"})       # a station names its own desk
    assert DR._desk() == "/srv/desk"


def test_start_takes_a_folder_by_its_path_below_the_music_root(monkeypatch, tmp_path):
    """source: live 2026-12-08 (find names a folder by its path below the music root, "Music -- A-Z/N/Nelson, Willie"; typed into the widget's Start box it was read against dj's desk and started as a setlist of that name)"""
    from xlii import radio
    from xlii.instrument_scripts import radio as verbs

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    artist = tmp_path / "share" / "Music -- A-Z" / "N" / "Nelson, Willie"
    artist.mkdir(parents=True)
    (artist / "01.mp3").write_bytes(b"ID3")
    radio.build_index([tmp_path / "share"])
    monkeypatch.setattr(radio, "read_state", lambda: None)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path / "desk"))
    seen: list = []
    monkeypatch.setattr(verbs, "v_start", lambda ns: seen.append((ns.list, ns.folder)) or "radio on")
    assert DR.run("start", {"item": "Music -- A-Z/N/Nelson, Willie"}, who=OWNER) == ("start", "radio on")
    assert DR.run("play", {"item": "night-shift"}, who=OWNER) == ("play", "radio on")
    assert seen == [("", str(artist)), ("night-shift", "")]


def test_off_the_air_the_state_names_djs_setlists_for_the_start_buttons(monkeypatch, tmp_path):
    """source: owner 2026-12-08 ("press start with night shift? what are you talking about?" — a setlist's name is not typed on a phone; the app shows dj's setlists as buttons)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: None)
    monkeypatch.setattr("xlii.radio.read_state", lambda: None)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path))
    base_station = {"name": "", "default": "xlii radio", "news": False, "weather": False, "on_the": 1}
    assert DR.state_doc() == {"on": False, "station": base_station}      # none kept: no setlists key
    lists = tmp_path / ".xlii" / "agents" / "dj" / "setlist"
    lists.mkdir(parents=True)
    for name in ("sunday", "night-shift", "Alabama 3"):
        (lists / f"{name}.m3u").write_text("#EXTM3U\n")
    (lists / "notes.txt").write_text("not a setlist")
    (lists / "link.m3u").symlink_to(lists / "sunday.m3u")
    assert DR.state_doc() == {"on": False, "station": base_station, "setlists": ["Alabama 3", "night-shift", "sunday"]}
    assert DR.summary(DR.state_doc()) == "dj: off the air"
    assert DR.fingerprint(DR.state_doc()) == DR.fingerprint({"on": False})  # a new setlist is not a push
    for n in range(40):
        (lists / f"like-{n:02d}.m3u").write_text("#EXTM3U\n")
    assert len(DR.state_doc()["setlists"]) == DR.SETLISTS_MAX


def test_a_setlist_button_switches_the_music_on_the_air_and_starts_it_off_the_air(monkeypatch, tmp_path):
    """source: owner 2026-12-08 "make play here open the page and keep building" (the widget is the radio's remote: a setlist button plays that setlist whether the radio is on or off, with no dj turn)"""
    from xlii import radio
    from xlii.instrument_scripts import radio as verbs

    calls: list = []
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path))
    monkeypatch.setattr(verbs, "v_play", lambda a: calls.append(("play", a.item, a.shuffle, a.desk)) or "now playing setlist sunday")
    monkeypatch.setattr(verbs, "v_start", lambda a: calls.append(("start", a.list, a.folder, a.shuffle)) or "radio on")
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1, "desk": str(tmp_path)})       # on the air
    assert DR.run("play", {"item": "sunday", "shuffle": True}, who=OWNER) == ("play", "now playing setlist sunday")
    assert DR.run("play", {}, who=OWNER)[1].startswith("say what to play")
    monkeypatch.setattr(radio, "read_state", lambda: None)                                       # off the air
    assert DR.run("play", {"item": "sunday"}, who=OWNER) == ("play", "radio on")
    assert calls == [("play", "sunday", "yes", str(tmp_path)), ("start", "sunday", "", "")]
    lists = tmp_path / ".xlii" / "agents" / "dj" / "setlist"
    lists.mkdir(parents=True)
    (lists / "sunday.m3u").write_text("#EXTM3U\n")
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1, "binds": ["127.0.0.1"], "source": "setlist sunday"})
    monkeypatch.setattr(radio, "station_status", lambda port: {"title": "A – B"})
    assert DR.state_doc()["on"] and DR.state_doc()["setlists"] == ["sunday"]                  # the buttons, on the air too


def test_the_setlists_likes_kept_never_crowd_djs_own_off_the_phone(monkeypatch, tmp_path):
    """source: invariant each Like from the phone keeps a new `like-<track>` setlist and nothing removes them (told to the owner 2026-12-11), while the app shows SETLISTS_MAX buttons; by name alone 24 of them hid `night-shift` and `sunday`"""
    import os

    lists = tmp_path / ".xlii" / "agents" / "dj" / "setlist"
    lists.mkdir(parents=True)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path))
    for name in ("sunday", "night-shift", "Alabama 3"):
        (lists / f"{name}.m3u").write_text("#EXTM3U\n")
    for i in range(30):
        p = lists / f"like-track-{i:02d}.m3u"
        p.write_text("#EXTM3U\n")
        os.utime(p, (1_000_000 + i, 1_000_000 + i))                      # the higher the number, the newer the Like
    got = DR.setlists()
    assert got[:3] == ["Alabama 3", "night-shift", "sunday"]              # dj's own first, by name
    assert got[3:6] == ["like-track-29", "like-track-28", "like-track-27"]  # then the Likes, the newest first
    assert len(got) == DR.SETLISTS_MAX and "like-track-00" not in got    # the oldest Likes are the ones that do not fit


def test_a_push_goes_only_to_threads_pressed_in_the_last_twelve_hours(monkeypatch, tmp_path):
    """source: invariant every widget ever sent is a thread dj remembers, and a push is a stored message to the owner's phone on each track; a thread nobody has pressed or opened for PUSH_FRESH_S gets none, and one press brings it back"""
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")
    DR._last_push.clear()
    m = _DjMouth(_House([OWNER]), _Xep())
    clock = [1_000_000.0]
    monkeypatch.setattr(DR.time, "time", lambda: clock[0])
    DR.remember("old", OWNER)
    clock[0] += DR.PUSH_FRESH_S + 60
    DR.remember("fresh", OWNER)
    states = [dict(ON), dict(ON, title="Next song"), dict(ON, title="Third song")]
    monkeypatch.setattr(DR, "state_doc", lambda: states.pop(0))
    DR.tick([m])
    assert [x.xml.find(THREAD).text for x in m.wire] == ["fresh"]
    DR.remember("old", OWNER)                                             # a press: remembered again from now
    DR.tick([m])
    assert sorted(x.xml.find(THREAD).text for x in m.wire[1:]) == ["fresh", "old"]
    clock[0] += DR.PUSH_FRESH_S + 60                                      # nobody for twelve hours: no state read, no push
    monkeypatch.setattr(DR, "state_doc", lambda: pytest.fail("the station was read with nobody to tell"))
    DR.tick([m])
    assert len(m.wire) == 3


def test_a_widget_that_arrived_and_never_spoke_djs_wire_is_pushed_to_for_a_quarter_hour_only(monkeypatch, tmp_path):
    """source: design xlii-mojo docs/widgets/maps.md §Phase 1 (2026-12-11: Mojo ships a second widget, maps; any `.xdc` arriving in the dj chat was remembered as dj's remote and pushed radio state for 12 hours, and the upload link does not name the widget); invariant a thread is dj's remote once it has sent one of dj's own updates"""
    import asyncio

    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")
    DR._last_push.clear()
    m = _DjMouth(_House([OWNER]), _Xep())
    clock = [1_000_000.0]
    monkeypatch.setattr(DR.time, "time", lambda: clock[0])
    titles = iter(f"song {i}" for i in range(20))
    monkeypatch.setattr(DR, "state_doc", lambda: dict(ON, title=next(titles)))
    asyncio.run(DR.greet(m, OWNER, "t-maps"))                             # a widget file arrived: greeted, as any is
    assert len(m.wire) == 1 and DR.remotes()["t-maps"]["spoke"] is False
    DR.tick([m])
    assert len(m.wire) == 2                                               # the dj widget just sent is told the next track
    clock[0] += DR.GREET_FRESH_S + 60
    DR.remember("t-dj", OWNER)                                            # another thread, so the station is still read
    DR.tick([m])
    assert [x.xml.find(THREAD).text for x in m.wire[2:]] == ["t-dj"]      # it never spoke: no more radio on its thread
    asyncio.run(DR.handle(m, OWNER, "t-maps", {"dj": 1, "cmd": "now"}, run_fn=lambda cmd, payload, who: (cmd, "")))
    assert DR.remotes()["t-maps"]["spoke"] is True                        # it was dj's widget after all: opened, it asked
    clock[0] += DR.GREET_FRESH_S + 60
    sent = len(m.wire)
    DR.tick([m])
    assert sorted(x.xml.find(THREAD).text for x in m.wire[sent:]) == ["t-dj", "t-maps"]
    asyncio.run(DR.greet(m, OWNER, "t-maps"))                             # the file delivered again does not unlearn it
    assert DR.remotes()["t-maps"]["spoke"] is True
    (tmp_path / "remotes.json").write_text('{"t-kept": {"jid": "me@home.example", "at": %d}}' % int(clock[0]))
    clock[0] += DR.GREET_FRESH_S + 60
    DR.tick([m])
    assert m.wire[-1].xml.find(THREAD).text == "t-kept"                   # a row kept from before the rule is one that spoke


def test_like_with_nothing_given_is_like_the_track_that_plays_by_its_path(monkeypatch, tmp_path):
    """source: live 2026-12-08 15:44 (the widget's Like, nothing typed, answered "nothing like the artist Tom Petty & The Heartbreakers — You Tell Me": the title was the seed and like read it as an artist); spec proposals/dj-remote.md §App → dj (like: default what plays)"""
    from xlii.instrument_scripts import radio as verbs

    track = "/music/T/Tom Petty/Echo/You Tell Me.mp3"
    seen = []
    monkeypatch.setattr("xlii.radio.read_state", lambda: {"desk": str(tmp_path), "port": 8799})
    monkeypatch.setattr("xlii.radio.station_status",
                        lambda port: {"track": track, "title": "Tom Petty & The Heartbreakers — You Tell Me"})
    monkeypatch.setattr(verbs, "v_like", lambda a: seen.append(a.item) or "like the track x: 2 tracks by Tom Petty")
    ack, line = DR.run("like", {}, who=OWNER)
    assert ack == "like" and seen == [track]
    seen.clear()
    assert DR.run("like", {"item": "Hank Williams"}, who=OWNER)[0] == "like" and seen == ["Hank Williams"]
    monkeypatch.setattr("xlii.radio.station_status", lambda port: {"track": "", "title": ""})
    seen.clear()
    assert DR.run("like", {}, who=OWNER) == ("like", "nothing is playing to be like") and seen == []
    monkeypatch.setattr("xlii.radio.read_state", lambda: None)
    assert DR.run("like", {}, who=OWNER) == ("like", "nothing is playing to be like")


def test_likes_answer_on_the_phone_is_its_first_line_and_where_the_setlist_is(monkeypatch, tmp_path):
    """source: spec proposals/dj-remote.md §In the app (dj's line shows under the buttons; the card's like answers numbered rows and its own `start list=` syntax, and the kept setlist is one of the state's `setlists`, a button)"""
    from xlii.instrument_scripts import radio as verbs

    said = ("like the track Tom Petty — You Tell Me: 2 tracks by Tom Petty (of 40 looked at) — kept as the setlist "
            "like-you-tell-me, NOT playing\n1. Tom Petty — You Tell Me\n2. Tom Petty — Refugee\n"
            "to play it: start list=like-you-tell-me — or queue item=like-you-tell-me — on the owner's word")
    monkeypatch.setattr("xlii.radio.read_state", lambda: {"desk": str(tmp_path), "port": 8799})
    monkeypatch.setattr("xlii.radio.station_status", lambda port: {"track": "/music/a.mp3"})
    monkeypatch.setattr(verbs, "v_like", lambda a: said)
    line = DR.run("like", {}, who=OWNER)[1]
    assert line.startswith("like the track Tom Petty — You Tell Me: 2 tracks by Tom Petty")
    assert "like-you-tell-me" in line and line.endswith("it is among the playlists now, a tap plays it")
    assert "\n" not in line and "start list=" not in line and "1. Tom Petty" not in line


def test_the_gap_between_two_tracks_is_not_pushed_unless_it_lasts(monkeypatch, tmp_path):
    """source: read from the owner's phone 2026-12-11 (1,071 of 5,094 widget updates said on the air with no title: a tick that fell between two tracks pushed "between tracks" to every thread, and the next tick pushed the track); invariant a push is a stored message to the owner's phone"""
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")
    DR._last_push.clear()
    m = _DjMouth(_House([OWNER]), _Xep())
    DR.remember("t-1", OWNER)
    gap = dict(ON, title="")
    states = [dict(ON), gap, dict(ON, title="Next song"), gap, gap, gap, gap, dict(ON, title="Third song"),
              dict(ON, title="", talk_only=True)]
    monkeypatch.setattr(DR, "state_doc", lambda: dict(states.pop(0)))
    for _ in range(3):
        DR.tick([m])
    assert [_payload(x)["state"]["title"] for x in m.wire] == [ON["title"], "Next song"]     # the gap: no push
    for _ in range(4):
        DR.tick([m])
    assert [_payload(x)["state"]["title"] for x in m.wire][2:] == [""]      # stuck for GAP_TICKS: said, once
    DR.tick([m])
    DR.tick([m])
    assert [_payload(x)["state"].get("title") for x in m.wire][3:] == ["Third song", ""]   # talk only is a state, not a gap
    assert DR.GAP_TICKS == 3


def test_slow_station_retries_once_and_marks_partial_without_faking_empty_live_dj(monkeypatch, tmp_path):
    """source: spec speak-easy #81 (when station_status is slow after a Live DJ change,
    state_doc retries once and, if still None, marks partial: True and omits live_dj/title/upnext/listening
    so clients never mistake a slow station for one without Live DJ)."""
    from xlii import radio

    monkeypatch.setattr(DR, "STATUS_RETRY_DELAY_S", 0.0)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path))
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 8740, "binds": ["127.0.0.1"], "source": "sample-mix"})

    # 1. Slow first call, retry succeeds -> full state, not partial
    responses = [
        None,
        {
            "title": "Sample Artist — Sample Track",
            "track_s": 12.5,
            "upnext": ["Next Sample"],
            "listeners": ["owner"],
            "live_dj": {"enabled": True, "songs": "2", "length": "short", "vibe": "warm"},
        },
    ]
    calls = 0

    def _status_retry(_port: int):
        nonlocal calls
        calls += 1
        return responses.pop(0)

    monkeypatch.setattr(radio, "station_status", _status_retry)
    got_recovered = DR.state_doc()
    assert calls == 2
    assert got_recovered["on"] is True
    assert "partial" not in got_recovered
    assert got_recovered["title"] == "Sample Artist — Sample Track"
    assert got_recovered["live_dj"]["enabled"] is True

    # 2. Both calls return None -> partial: True, no fake empty title/live_dj/upnext/listening
    calls = 0

    def _status_none(_port: int):
        nonlocal calls
        calls += 1
        return None

    monkeypatch.setattr(radio, "station_status", _status_none)
    got_partial = DR.state_doc()
    assert calls == 2
    assert got_partial["on"] is True
    assert got_partial["partial"] is True
    assert got_partial["source"] == "sample-mix"
    assert "live_dj" not in got_partial
    assert "title" not in got_partial
    assert "track_s" not in got_partial
    assert "upnext" not in got_partial
    assert "listening" not in got_partial
    assert DR.summary(got_partial) == "dj: on the air (status slow)"

    # 3. Background pending_push skips a partial state rather than overwriting the phone's full state.
    # Ticked past GAP_TICKS: a state with no title is also held back by the gap rule for its first ticks.
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")
    DR._last_push.clear()
    DR.remember("t-partial", OWNER)
    m = _DjMouth(_House([OWNER]), _Xep())
    for _ in range(DR.GAP_TICKS + 1):
        assert DR.pending_push([m]) is None


def test_station_truly_without_live_dj_is_not_marked_partial(monkeypatch, tmp_path):
    """source: spec speak-easy #81 (a station that answers /status with no live_dj block
    is reported as a normal non-partial state with its real title and without live_dj)."""
    from xlii import radio

    monkeypatch.setattr(DR, "STATUS_RETRY_DELAY_S", 0.0)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path))
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 8740, "binds": ["127.0.0.1"], "source": "sample-mix"})
    monkeypatch.setattr(
        radio,
        "station_status",
        lambda _port: {"title": "Sample Artist — Plain Track", "track_s": 5.0, "upnext": [], "listeners": []},
    )
    got = DR.state_doc()
    assert got["on"] is True
    assert "partial" not in got
    assert got["title"] == "Sample Artist — Plain Track"
    assert "live_dj" not in got
