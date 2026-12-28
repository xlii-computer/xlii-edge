"""The maps seat (proposals/maps-seat.md; speak-easy #27): the maps page's asks
reach the seat as OMEMO chat messages on the widget's thread and are answered
by code on this box — the owner's named places, a route from the box's own
engine — never by a seat turn, and never audited with a place in them."""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import stat
import urllib.request
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import pytest

from tests.test_seat_jids import _House, _Mouth, _Xep  # the seat-jids fakes (classes only)

from xlii import maps_remote as MR
from xlii import maps_route as RT
from xlii import seat_mouths as SM

THREAD = "{jabber:client}thread"
STORE = "{urn:xmpp:hints}store"
NO_STORE = "{urn:xmpp:hints}no-store"
WEBXDC = "{urn:xmpp:webxdc:0}x"
OWNER = "me@home.example"
HERE = {"lat": 41.9000, "lon": -88.3000, "acc_m": 40}
HOME = (41.9500, -88.3500)
ROAD = [(41.9000, -88.3000), (41.9100, -88.3000), (41.9100, -88.3500), (41.9500, -88.3500)]


_real_plan = RT.route_plan                 # the engine's own call; the house fixture swaps in the fake below


def _plan(frm, to, profile):
    """The engine, faked: one road, three legs."""
    return {"m": 18400, "s": 1260, "line": RT.encode_line(ROAD), "via": "Randall Rd",
            "steps": [{"m": 1100, "s": 90, "say": "north on Main St", "lat": 41.9000, "lon": -88.3000},
                      {"m": 4100, "s": 300, "say": "left on Randall Rd", "lat": 41.9100, "lon": -88.3000},
                      {"m": 4400, "s": 330, "say": "right on Oak Ave", "lat": 41.9100, "lon": -88.3500}]}


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A temp config with an XMPP house, and the seat's places kept under it."""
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
    monkeypatch.setattr(RT, "route_plan", _plan)
    return GlobalConfig


class _Stanza(dict):
    """A chat message as slixmpp hands it over; its body is what the fake OMEMO decrypts."""

    def __init__(self, sender, *, thread="t-maps", held_s=0):
        super().__init__({"type": "chat", "from": sender, "body": ""})
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, THREAD).text = thread
        if held_s:
            when = datetime.now(timezone.utc) - timedelta(seconds=held_s)
            ET.SubElement(self.xml, "{urn:xmpp:delay}delay", stamp=when.strftime("%Y-%m-%dT%H:%M:%SZ"))


class _Sealed:
    """What the OMEMO plugin hands back: the ciphertext and a store hint, nothing else."""

    def __init__(self):
        self.xml = ET.Element("{jabber:client}message")
        ET.SubElement(self.xml, STORE)


def _door(house_fixture, monkeypatch, body, *, sender=OWNER + "/phone", allowed=(OWNER,), lane=True,
          encrypted=True, busy=False, thread="t-maps", held_s=0, answer=None):
    """One message through the seat's real door (handle_dm) to the maps seat's
    mouth: ``(mouth, house, [(to, answer, stanza)], turns)``."""
    h = _House(list(allowed))
    h.cfg.admin_jids = [OWNER]
    m = _Mouth(SM.SeatAccount("atlas", "atlas@home.example", "atlas"), h,
               _Xep(encrypted=encrypted, body=body if isinstance(body, str) else json.dumps(body)))
    m.plain = []
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: lane)
    if busy:
        monkeypatch.setattr(SM, "states", lambda cfg: {"atlas": (SM.BUSY, "busy")})
    sent, turns = [], []

    async def send(client, to, text, dress=None):
        sealed = _Sealed()
        if dress is not None:
            dress(sealed)
        sent.append((to, json.loads(text) if text.startswith("{") else text, sealed))

    def run_seat(name, ask):
        turns.append(ask)
        if answer is None:
            raise AssertionError("a seat turn ran")
        return type("A", (), {"ok": True, "reply": answer, "detail": ""})()

    asyncio.run(SM.handle_dm(m, _Stanza(sender, thread=thread, held_s=held_s), cfg_load=house_fixture.load,
                             run_seat=run_seat, send=send))
    return m, h, sent, turns


def _route(**over):
    return {"maps": 1, "cmd": "route", "id": "a1", "to": "home", "from": HERE, "profile": "auto", **over}


# --------------------------------------------------------------------------- #
#  the wire
# --------------------------------------------------------------------------- #

def test_an_ask_is_one_json_object_with_a_maps_field_and_nothing_else_is():
    """source: spec speak-easy #27 §The wire (every message's body is one line of JSON with "maps": 1)"""
    assert MR.ask_of('{"maps": 1, "cmd": "hello"}') == {"maps": 1, "cmd": "hello"}
    assert MR.ask_of(' {"maps":2,"cmd":"hello"} ') == {"maps": 2, "cmd": "hello"}     # a newer page: handle says so
    assert MR.ask_of("take me to the shop") is None
    assert MR.ask_of('{"dj": 1, "cmd": "next"}') is None
    assert MR.ask_of('[{"maps": 1}]') is None and MR.ask_of('{"maps": 1') is None and MR.ask_of("") is None
    assert MR.ask_of(json.dumps({"maps": 1, "cmd": "route", "to": "x" * MR.ASK_MAX})) is None


def test_hello_names_the_seat_and_what_it_can_do(house):
    """source: spec speak-easy #27 §The wire ({"maps": 1, "ack": "hello", "seat": "atlas", "can": ["route", "name", "places"]}) + mojo-desk's A5 draft of 2026-12-13 21:20 CST (near, along and trip in can, each once it is answered)"""
    doc, words = MR.run("atlas", {"maps": 1, "cmd": "hello"})
    assert doc == {"maps": 1, "ack": "hello", "seat": "atlas",
                   "can": ["route", "name", "places", "near", "along", "trip"]}
    assert words == "hello"


def test_a_page_that_speaks_another_version_or_an_unknown_ask_hears_so(house):
    """source: invariant an ask this seat cannot read is answered with a code and a sentence, never run as something else"""
    doc, _ = MR.run("atlas", {"maps": 2, "cmd": "hello"})
    assert doc["no"] == "bad-ask" and doc["ack"] == "hello" and "maps 1" in doc["line"]
    assert MR.run("atlas", {"maps": True, "cmd": "hello"})[0]["no"] == "bad-ask"      # true is not 1
    doc, _ = MR.run("atlas", {"maps": 1, "cmd": "pings", "id": "p9"})
    assert doc["no"] == "bad-ask" and doc["id"] == "p9"


def test_a_place_is_named_from_the_phone_and_places_answers_names_never_where(house):
    """source: spec speak-easy #27 §The wire ({"cmd": "name", "name": "home", "at": {lat, lon}}; {"ack": "places", "places": [{"name": "home"}]}) + §Finding the place (the owner's named places are the only thing the seat keeps)"""
    doc, words = MR.run("atlas", {"maps": 1, "cmd": "name", "name": "Home", "at": {"lat": HOME[0], "lon": HOME[1]}})
    assert doc == {"maps": 1, "ack": "name", "places": [{"name": "Home"}]} and words == "name set"
    MR.run("atlas", {"maps": 1, "cmd": "name", "name": "the shop", "at": {"lat": 41.8, "lon": -88.2}})
    doc, words = MR.run("atlas", {"maps": 1, "cmd": "places"})
    assert doc == {"maps": 1, "ack": "places", "places": [{"name": "Home"}, {"name": "the shop"}]}
    assert words == "places 2"
    assert MR.places()["home"] == {"name": "Home", "lat": HOME[0], "lon": HOME[1]}
    MR.run("atlas", {"maps": 1, "cmd": "name", "name": "home", "at": {"lat": 42.0, "lon": -88.0}})   # a name moves
    assert len(MR.places()) == 2 and MR.places()["home"]["lat"] == 42.0


def test_naming_needs_a_name_and_a_point_on_the_globe(house):
    """source: invariant a named place is a name and a point on the globe; anything else names nothing"""
    for ask in ({"name": "home"}, {"name": "home", "at": {"lat": 91, "lon": 0}}, {"name": "home", "at": "here"},
                {"name": "home", "at": {"lat": True, "lon": 0}}, {"name": " ", "at": {"lat": 1, "lon": 1}}):
        doc, words = MR.run("atlas", {"maps": 1, "cmd": "name", **ask})
        assert doc["no"] == "bad-ask" and words == "name bad-ask"
    assert MR.places() == {}


def test_a_name_given_no_place_is_forgotten(house):
    """source: shape"""
    MR.run("atlas", {"maps": 1, "cmd": "name", "name": "work", "at": {"lat": 41.8, "lon": -88.2}})
    doc, words = MR.run("atlas", {"maps": 1, "cmd": "name", "name": "Work", "at": None})
    assert doc == {"maps": 1, "ack": "name", "places": []} and words == "name forgot" and MR.places() == {}
    assert MR.run("atlas", {"maps": 1, "cmd": "name", "name": "work", "at": None})[0]["no"] == "not-found"


def test_the_named_places_are_kept_in_a_file_only_the_owner_reads(house):
    """source: invariant where the owner lives and works is kept in a file no other user on the box can read"""
    MR.set_place("home", HOME)
    path = MR.places_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_a_route_answer_carries_the_place_the_line_the_distance_the_time_and_the_turns(house):
    """source: spec speak-easy #27 §The wire ({"ack": "route", "id", "at", "route": {"to", "profile", "m", "s", "line", "steps"}, "line": "18 km, 21 min by Randall Rd"})"""
    MR.set_place("Home", HOME)
    doc, words = MR.run("atlas", _route())
    assert doc["maps"] == 1 and doc["ack"] == "route" and doc["id"] == "a1" and doc["at"] > 0 and "no" not in doc
    r = doc["route"]
    assert r["to"] == {"name": "Home", "lat": HOME[0], "lon": HOME[1]} and r["profile"] == "auto"
    assert r["m"] == 18400 and r["s"] == 1260
    assert RT.decode_line(r["line"]) == ROAD
    assert r["steps"][1] == {"m": 4100, "s": 300, "say": "left on Randall Rd", "lat": 41.91, "lon": -88.3}
    assert doc["line"] == "18 km, 21 min by Randall Rd"
    assert words == "route ok 18.4 km 21 min"


def test_where_to_is_text_a_name_of_the_owners_or_a_point(house, monkeypatch):
    """source: spec speak-easy #27 §The wire (`to` is text, or {"name": "home"}, or {"lat": …, "lon": …})"""
    asked = []
    monkeypatch.setattr(RT, "route_plan", lambda frm, to, profile: asked.append((frm, to, profile)) or _plan(frm, to, profile))
    MR.set_place("The Shop", (41.8, -88.2))
    for to in ("the shop", "SHOP", "my shop", {"name": "shop"}):
        doc, _ = MR.run("atlas", _route(to=to, profile="bike"))
        assert doc["route"]["to"] == {"name": "The Shop", "lat": 41.8, "lon": -88.2}
    doc, _ = MR.run("atlas", _route(to={"lat": 41.7, "lon": -88.1}, profile="foot"))
    assert doc["route"]["to"] == {"name": "", "lat": 41.7, "lon": -88.1} and doc["route"]["profile"] == "foot"
    assert asked[0] == ((41.9, -88.3), (41.8, -88.2), "bike") and asked[-1] == ((41.9, -88.3), (41.7, -88.1), "foot")
    assert MR.run("atlas", _route(to={"name": "nowhere"}))[0]["no"] == "not-found"


def test_an_ask_with_no_start_or_an_unknown_way_to_travel_plans_nothing(house, monkeypatch):
    """source: spec speak-easy #27 §The wire (`from` is one coarse position; `profile` is auto, foot or bike)"""
    monkeypatch.setattr(RT, "route_plan", lambda *a: pytest.fail("the engine was asked"))
    MR.set_place("home", HOME)
    for over in ({"from": None}, {"from": {"lat": "41.9", "lon": -88.3}}, {"profile": "boat"}):
        doc, words = MR.run("atlas", _route(**over))
        assert doc["no"] == "bad-ask" and doc["id"] == "a1" and words == "route bad-ask"


def test_a_place_is_looked_for_among_the_owners_names_first_then_on_the_boxs_own_map(house, monkeypatch):
    """source: spec speak-easy #27 §Finding the place (three tiers, nearest first: the owner's named places; a search on the box; more than one good match → choices, nearest first, at most 5; none → not-found)"""
    searched = []

    def find(text, near, limit=5):
        searched.append(text)
        if text == "nowhere at all":
            return []
        if text == "the only one":
            return [{"name": "The Only One", "lat": 41.93, "lon": -88.31}]
        return [{"name": f"Shell #{i}", "lat": 41.9 + i / 100, "lon": -88.3} for i in (1, 2, 3, 4, 5, 6, 7)]

    monkeypatch.setattr(RT, "find_places", find)
    MR.set_place("home", HOME)
    assert MR.run("atlas", _route(to="home"))[0]["route"]["to"]["name"] == "home" and searched == []    # tier 1
    doc, words = MR.run("atlas", _route(to="the only one"))                                             # tier 2, one
    assert doc["route"]["to"] == {"name": "The Only One", "lat": 41.93, "lon": -88.31}
    doc, words = MR.run("atlas", _route(to="shell"))                                                    # tier 3
    assert doc["line"] == "Which one?" and "route" not in doc and doc["id"] == "a1" and words == "route choices 5"
    assert [c["name"] for c in doc["choices"]] == ["Shell #1", "Shell #2", "Shell #3", "Shell #4", "Shell #5"]
    assert 1000 < doc["choices"][0]["m_away"] < 1200 and set(doc["choices"][0]) == {"name", "lat", "lon", "m_away"}
    doc, words = MR.run("atlas", _route(to="nowhere at all"))
    assert doc["no"] == "not-found" and words == "route not-found"


def test_before_the_box_can_look_places_up_only_a_name_or_a_point_is_found(house, monkeypatch, tmp_path):
    """source: spec proposals/maps-seat.md A2 (with no place index built, text that is no name of the owner's is not-found, and the sentence says what works)"""
    monkeypatch.setenv("XLII_MAPS_PLACES", str(tmp_path / "none.sqlite"))
    doc, _ = MR.run("atlas", _route(to="the shop on 5th"))
    assert doc["no"] == "not-found" and "long-press" in doc["line"]


def test_no_route_off_the_map_and_no_engine_are_each_their_own_code(house, monkeypatch):
    """source: spec speak-easy #27 §The wire (`no` is a short code the page can branch on; `line` is the sentence for the owner) + proposals/maps-seat.md (outside: a point off the map this box holds)"""
    MR.set_place("home", HOME)

    def raising(exc):
        def plan(frm, to, profile):
            raise exc
        return plan

    for exc, code in ((RT.NoRoute(), "no-route"), (RT.NoRoute("outside"), "outside"),
                      (RT.Unavailable("no routing engine on this box yet"), "closed")):
        monkeypatch.setattr(RT, "route_plan", raising(exc))
        doc, words = MR.run("atlas", _route())
        assert doc["no"] == code and doc["id"] == "a1" and doc["line"].endswith(".") and words == f"route {code}"
    assert MR.run("atlas", _route())[0]["line"] == "No routing engine on this box yet."


def test_a_long_routes_line_is_thinned_until_the_answer_is_under_40_kb(house, monkeypatch):
    """source: spec speak-easy #27 §The wire (an answer is under 40 kB: thin the line until it fits; a few metres of tolerance draws a road)"""
    import math

    wiggly = [(round(41.0 + i * 0.0002, 6), round(-88.0 + 0.0003 * math.sin(i / 7), 6))
              for i in range(30000)]                                    # ~670 km of bends
    monkeypatch.setattr(RT, "route_plan", lambda frm, to, profile: {**_plan(frm, to, profile),
                                                                    "line": RT.encode_line(wiggly)})
    MR.set_place("home", HOME)
    assert len(RT.encode_line(wiggly)) > MR.ANSWER_MAX
    doc, words = MR.run("atlas", _route())
    assert "no" not in doc and MR.size_of(doc) <= 40_000
    drawn = RT.decode_line(doc["route"]["line"])
    assert drawn[0] == wiggly[0] and drawn[-1] == wiggly[-1] and 100 < len(drawn) < len(wiggly)


def test_a_route_that_cannot_be_made_to_fit_is_said_to_be_too_long(house, monkeypatch):
    """source: invariant an answer over the wire's cap is never sent; the page hears why instead"""
    monkeypatch.setattr(MR, "ANSWER_MAX", 300)
    MR.set_place("home", HOME)
    doc, words = MR.run("atlas", _route())
    assert doc == {"maps": 1, "ack": "route", "id": "a1", "no": "too-long",
                   "line": "That route is too long to send to the phone."} and words == "route too-long"


def test_the_sentence_under_a_route_reads_in_the_phones_units():
    """source: spec speak-easy #27 §The wire ("18 km, 21 min by Randall Rd"); miles when the phone asks in them"""
    assert MR.route_line(18400, 1260, "Randall Rd") == "18 km, 21 min by Randall Rd"
    assert MR.route_line(1400, 200) == "1.4 km, 3 min" and MR.route_line(430, 20) == "430 m, 1 min"
    assert MR.route_line(18400, 1260, "Randall Rd", "mi") == "11 mi, 21 min by Randall Rd"
    assert MR.route_line(1400, 200, units="mi") == "0.9 mi, 3 min" and MR.route_line(90, 60, units="mi") == "300 ft, 1 min"
    assert MR.route_line(402000, 14700) == "402 km, 4 h 05"


# --------------------------------------------------------------------------- #
#  the line
# --------------------------------------------------------------------------- #

def test_a_line_is_an_encoded_polyline():
    """source: spec Google's Encoded Polyline Algorithm Format, its worked example (precision 5); the wire's lines are precision 6"""
    example = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    assert RT.encode_line(example, precision=5) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert RT.decode_line("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5) == example
    assert RT.decode_line(RT.encode_line(ROAD)) == ROAD and RT.encode_line([]) == "" and RT.decode_line("") == []
    for bad in ("_p~iF", "_p~iF~ps|U_", "\x00\x01"):
        with pytest.raises(ValueError):
            RT.decode_line(bad)


def test_a_line_survives_the_wire_to_the_millionth_of_a_degree():
    """source: property any list of points on the globe decodes to itself after encoding, to six decimals"""
    import random

    rnd = random.Random(27)
    pts = [(round(rnd.uniform(-90, 90), 6), round(rnd.uniform(-180, 180), 6)) for _ in range(500)]
    assert RT.decode_line(RT.encode_line(pts)) == pts


def test_thinning_keeps_the_ends_and_the_corners_and_drops_what_lies_on_the_road():
    """source: property a thinned line starts and ends where the line did, keeps its order, and no dropped point is further from it than the tolerance"""
    straight = [(41.0 + i * 0.0001, -88.0) for i in range(100)]
    assert RT.thin(straight, 2.0) == [straight[0], straight[-1]]
    corner = straight + [(41.0099, -88.0 - i * 0.0001) for i in range(1, 100)]
    assert RT.thin(corner, 2.0) == [corner[0], straight[-1], corner[-1]]
    assert RT.thin(corner, 0) == corner and RT.thin(corner[:2], 5.0) == corner[:2]
    assert 110 < RT.metres((41.0, -88.0), (41.001, -88.0)) < 112
    out_and_back = straight + straight[-2::-1]                 # up a road and back down it: the far end stays
    assert RT.thin(out_and_back, 2.0) == [straight[0], straight[-1], straight[0]]
    import random

    rnd = random.Random(27)
    walk, lat, lon = [], 41.0, -88.0
    for _ in range(3000):                                      # a road that wanders
        lat, lon = lat + rnd.uniform(0, 0.0003), lon + rnd.uniform(-0.0002, 0.0002)
        walk.append((round(lat, 6), round(lon, 6)))
    kept = RT.thin(walk, 10.0)
    assert kept[0] == walk[0] and kept[-1] == walk[-1] and len(kept) < len(walk) / 2
    at = [walk.index(p) for p in kept]
    assert at == sorted(at)
    for a, b in zip(at, at[1:]):
        assert all(RT._off_line_m(walk[i], walk[a], walk[b]) <= 10.5 for i in range(a + 1, b))


# --------------------------------------------------------------------------- #
#  the door
# --------------------------------------------------------------------------- #

def test_the_door_answers_an_encrypted_ask_from_the_owner_by_code_on_its_thread(house, monkeypatch):
    """source: spec speak-easy #27 §The door (a maps message is code, never a seat turn; taken from a sender on the house allowlist; the answer is an OMEMO message on the widget's thread, never a WebXDC update)"""
    MR.set_place("home", HOME)
    m, h, sent, turns = _door(house, monkeypatch, _route())
    ((to, doc, sealed),) = sent
    assert to == OWNER and doc["ack"] == "route" and doc["id"] == "a1" and doc["route"]["m"] == 18400
    assert turns == [] and m.plain == []                                   # no turn, nothing in the clear
    assert sealed.xml.find(THREAD).text == "t-maps" and sealed.xml.find(WEBXDC) is None
    assert (OWNER, None, "seat atlas: maps route ok 18.4 km 21 min") in h.audits


def test_an_answer_goes_out_on_the_widgets_thread_and_the_server_keeps_no_copy():
    """source: spec slixmpp-omemo 2.2.0 encrypt_message (the encrypted stanza is cleared to the ciphertext and a store hint: the thread has to be put back) + proposals/maps-seat.md (a route proposal is for the page that waits, not the archive)"""
    sealed = _Sealed()
    ET.SubElement(sealed.xml, "{eu.siacs.conversations.axolotl}encrypted")
    MR.dress(sealed, "t-9")
    assert sealed.xml.find(THREAD).text == "t-9" and sealed.xml.find(NO_STORE) is not None
    assert sealed.xml.find(STORE) is None and sealed.xml.find("{eu.siacs.conversations.axolotl}encrypted") is not None
    MR.dress(sealed, "t-9")
    assert len(sealed.xml.findall(THREAD)) == 1


def test_the_real_message_stanza_carries_the_thread_after_dressing():
    """source: invariant what dress writes is what slixmpp serializes as the message's thread"""
    slixmpp = pytest.importorskip("slixmpp")
    msg = slixmpp.Message()
    msg["body"] = "ciphertext stands here"
    msg.enable("store") if "store" in msg.plugin_attrib_map else ET.SubElement(msg.xml, STORE)
    MR.dress(msg, "t-real")
    assert msg["thread"] == "t-real" and "no-store" in str(msg) and "<store" not in str(msg)


def test_a_stranger_another_seat_and_an_unencrypted_ask_get_no_route(house, monkeypatch):
    """source: spec speak-easy #27 §The door (taken only from a sender on the house allowlist, never from another seat, through the house rate limiter) + seat mouths (OMEMO only)"""
    MR.set_place("home", HOME)
    monkeypatch.setattr(SM, "seat_accounts", lambda cfg: [SM.SeatAccount("iris", "iris@home.example", "iris")])
    for sender in ("x@evil.example/a", "iris@home.example/b"):
        m, h, sent, turns = _door(house, monkeypatch, _route(), sender=sender, allowed=(OWNER, "iris@home.example"))
        assert sent == [] and m.plain == [] and turns == []
    m, h, sent, turns = _door(house, monkeypatch, _route(), encrypted=False)
    assert sent == [] and turns == [] and m.plain == ["[atlas] OMEMO required; message rejected."]


def test_an_ask_runs_while_the_seat_shows_busy_and_a_closed_lane_says_why(house, monkeypatch):
    """source: spec speak-easy #27 §The door (it runs even when the seat's address shows busy) + seat-lanes L0 (a closed lane refuses the owner by name, nothing runs)"""
    MR.set_place("home", HOME)
    m, h, sent, turns = _door(house, monkeypatch, _route(), busy=True)
    assert sent[0][1]["route"]["m"] == 18400
    monkeypatch.setattr(RT, "route_plan", lambda *a: pytest.fail("the engine was asked"))
    m, h, sent, turns = _door(house, monkeypatch, _route(), lane=False)
    ((to, doc, sealed),) = sent
    assert doc["no"] == "closed" and doc["id"] == "a1" and doc["line"].startswith("This seat's lane is closed")
    assert sealed.xml.find(THREAD).text == "t-maps" and (OWNER, None, "seat atlas: maps: closed") in h.audits


def test_an_ask_the_server_held_is_answered_stale_and_runs_nothing(house, monkeypatch):
    """source: spec speak-easy #27 §The door (a message the server held longer than two minutes is answered `stale` or not at all: its `from` is old)"""
    monkeypatch.setattr(RT, "route_plan", lambda *a: pytest.fail("the engine was asked"))
    m, h, sent, turns = _door(house, monkeypatch, _route(), held_s=600)
    ((to, doc, sealed),) = sent
    assert doc == {"maps": 1, "ack": "route", "id": "a1", "no": "stale",
                   "line": "That ask came while the seat was offline; nothing ran."}
    m, h, sent, turns = _door(house, monkeypatch, {"maps": 1, "cmd": "name", "name": "home",
                                                    "at": {"lat": 1, "lon": 1}}, held_s=600)
    assert sent[0][1]["no"] == "stale" and MR.places() == {}
    assert (OWNER, None, "seat atlas: maps name stale") in h.audits
    m, h, sent, turns = _door(house, monkeypatch, {"maps": 1, "cmd": "hello"}, held_s=60)      # a minute is live
    assert sent[0][1]["ack"] == "hello" and "no" not in sent[0][1]


def test_a_widget_file_that_arrives_is_not_greeted(house, monkeypatch):
    """source: live 2026-12-11 (dj greeted the maps widget when its file arrived: the upload link does not name the widget) — speak-easy #27 §The door: the seat does not greet a file that arrives, it waits for hello"""
    m, h, sent, turns = _door(house, monkeypatch, "aesgcm://home.example/upload/k/maps.xdc#abcd")
    assert sent == [] and m.plain == [] and turns == []
    assert (OWNER, None, "seat atlas: maps: a widget file arrived, not greeted") in h.audits


def test_text_typed_at_the_maps_seat_is_the_geographers_turn(house, monkeypatch):
    """source: owner 2026-12-13 "atlas, we need it to do more. it is our geographer" … "yes. names and distances only, never coordinates" (typed text at atlas is a turn through its hands; before, it got one fixed line)"""
    m, h, sent, turns = _door(house, monkeypatch, "which hardware store is nearest", answer="Corner Hardware, 2.2 km")
    assert turns == ["which hardware store is nearest"]
    assert [(to, text) for to, text, _ in sent] == [(OWNER, "Corner Hardware, 2.2 km")]
    m, h, sent, turns = _door(house, monkeypatch, "which hardware store is nearest", lane=False)
    assert turns == [] and sent[0][1].startswith("[atlas] this seat's lane is closed")


def test_a_location_the_owner_shares_becomes_here_and_reaches_brain_for_one_turn(house, monkeypatch, tmp_path):
    """source: owner 2026-12-20 "A, and make here survive restarts" (speak-easy #83: an intentional
    geo URI from the owner saves "here" on disk, reaches atlas's brain for that one turn only,
    says when "here" runs out, and never puts coordinates in the audit)."""
    from xlii import atlas_hands as AH

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    (tmp_path / "run").mkdir()
    assert AH.here() is None
    m, h, sent, turns = _door(house, monkeypatch, "geo:41.878900,-87.635900", answer="Got your location.")
    assert len(turns) == 1 and "41.878900, -87.635900" in turns[0]
    assert len(sent) == 1 and sent[0][0] == OWNER and "Got your location." in sent[0][1]
    assert 'That is "here" until ' in sent[0][1]
    assert AH.here() == (41.8789, -87.6359)
    assert (OWNER, None, "seat atlas: maps: a shared location, kept as here") in h.audits
    assert not [status for _s, _b, status in h.audits if "41.8" in status or "87.6" in status]
    for uri, point in (("geo:41.5,-88.25,210;u=12?z=16", (41.5, -88.25)), ("GEO:-33.9,151.2", (-33.9, 151.2))):
        assert MR.shared_location(uri) == point
    for not_one in ("geo:91,0", "geo:41.5", "meet me at geo:41.5,-88.25", "41.5,-88.25", ""):
        assert MR.shared_location(not_one) is None
    AH.forget()
    m, h, sent, turns = _door(house, monkeypatch, "geo:41.878900,-87.635900", held_s=600)      # an old one sets nothing
    assert AH.here() is None and turns == []
    m, h, sent, turns = _door(house, monkeypatch, "geo:41.878900,-87.635900", lane=False)       # a closed lane takes nothing
    assert AH.here() is None and sent[0][1].startswith("[atlas] this seat's lane is closed")


def test_the_audit_and_the_log_say_what_happened_and_never_where(house, monkeypatch, caplog):
    """source: spec speak-easy #27 §The door (audit without places: the audit line says what happened, never the text asked, a name, or a coordinate; same for any log another agent may be shown)"""
    secrets = ("Grandma", "grandma", "41.9", "88.3", "41.95", "88.35", "Randall", "5th", "t-maps")
    caplog.set_level(logging.DEBUG)
    lines = []
    for body in ({"maps": 1, "cmd": "name", "name": "Grandma's", "at": {"lat": HOME[0], "lon": HOME[1]}},
                 _route(to="grandma's"), _route(to="the shop on 5th"), _route(to={"name": "Grandma's"}),
                 {"maps": 1, "cmd": "places"}, {"maps": 1, "cmd": "name", "name": "Grandma's", "at": None}):
        m, h, sent, turns = _door(house, monkeypatch, body)
        lines += [status for _s, _b, status in h.audits]

    def crash(frm, to, profile):
        raise RuntimeError(f"engine choked on {frm} -> {to} for Grandma's")

    MR.set_place("Grandma's", HOME)
    monkeypatch.setattr(RT, "route_plan", crash)
    m, h, sent, turns = _door(house, monkeypatch, _route(to="grandma's"))
    lines += [status for _s, _b, status in h.audits]
    assert sent[0][1]["no"] == "closed" and "Grandma" not in sent[0][1]["line"]
    assert lines == ["seat atlas: maps name set", "seat atlas: maps route ok 18.4 km 21 min",
                     "seat atlas: maps route not-found", "seat atlas: maps route ok 18.4 km 21 min",
                     "seat atlas: maps places 1", "seat atlas: maps name forgot", "seat atlas: maps route failed"]
    said = "\n".join(lines) + "\n" + caplog.text
    assert "maps: route failed (RuntimeError)" in caplog.text
    assert not [s for s in secrets if s in said]


# --------------------------------------------------------------------------- #
#  the engine on this box (A1)
# --------------------------------------------------------------------------- #

# Valhalla 3.9.3's answer to POST /route, on foot, from the Lincoln Memorial to the Vietnam
# Veterans Memorial (the District of Columbia extract, 2026-12-12), its maneuvers cut to four.
VALHALLA_OK = {"trip": {"legs": [{"maneuvers": [
    {"type": 1, "instruction": "Walk east on the walkway.", "time": 13.411, "length": 0.019,
     "begin_shape_index": 0, "end_shape_index": 2},
    {"type": 40, "instruction": "Take the stairs.", "street_names": ["Lincoln Steps"], "time": 3.529, "length": 0.005,
     "begin_shape_index": 2, "end_shape_index": 3},
    {"type": 10, "instruction": "Turn right onto the walkway.", "time": 67.147, "length": 0.095,
     "begin_shape_index": 36, "end_shape_index": 38},
    {"type": 4, "instruction": "You have arrived at your destination.", "time": 0.0, "length": 0.0,
     "begin_shape_index": 38, "end_shape_index": 38}],
    "shape": "urrdiAxrw}qCAsI?wAAmB?}B?mAAyA?WqHBm@@Em]sIA_BAw@@[Ia@s@`Ay@fBu@XA?wA?oFAcK?kAkHAmC?sAc@kAwA[a@oAwCgCkBqFoFqCmAgDuA_Is@Wd@uBfBsDpCmd@}o@??"}],
    "summary": {"time": 285.559, "length": 0.403}, "units": "kilometers", "status": 0}}
# … and its refusals, as they came: a point in Denver, a point it could not reach, a costing it does not have.
VALHALLA_NO = {171: {"error_code": 171, "error": "No suitable edges near location", "status_code": 400, "status": "Bad Request"},
               442: {"error_code": 442, "error": "No path could be found for input", "status_code": 400, "status": "Bad Request"},
               125: {"error_code": 125, "error": "No costing method found: 'boat'", "status_code": 400, "status": "Bad Request"}}


def test_the_engines_answer_becomes_metres_seconds_the_line_and_a_step_where_each_turn_begins():
    """source: live 2026-12-12 (Valhalla 3.9.3 on the District of Columbia extract, the Lincoln Memorial to the Vietnam Veterans Memorial on foot: its answer as it came, the maneuvers cut to four)"""
    r = RT.route_of(VALHALLA_OK)
    assert r["m"] == 403 and r["s"] == 286 and r["via"] == "Lincoln Steps"
    assert r["line"] == VALHALLA_OK["trip"]["legs"][0]["shape"]
    shape = RT.decode_line(r["line"])
    assert len(shape) == 39 and shape[0] == (38.889275, -77.050173)
    assert r["steps"] == [
        {"m": 19, "s": 13, "say": "Walk east on the walkway", "lat": 38.889275, "lon": -77.050173},
        {"m": 5, "s": 4, "say": "Take the stairs", "lat": shape[2][0], "lon": shape[2][1]},
        {"m": 95, "s": 67, "say": "Turn right onto the walkway", "lat": shape[36][0], "lon": shape[36][1]},
        {"m": 0, "s": 0, "say": "You have arrived at your destination", "lat": shape[38][0], "lon": shape[38][1]}]
    with pytest.raises(RT.NoRoute):
        RT.route_of({"trip": {"legs": []}})


def test_a_route_is_asked_of_the_engine_in_a_post_body_never_in_the_address(monkeypatch):
    """source: live 2026-12-12 (the engine's log names each request's line, "POST /route HTTP/1.1", and nothing of its body: 0 log lines held a coordinate after 9 asks; a GET carries the ask in the address) + spec Valhalla API reference (costing auto, pedestrian, bicycle; units kilometers)"""
    asked = []

    class _Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps(VALHALLA_OK).encode()

    def urlopen(req, timeout=None):
        asked.append((req.get_method(), req.full_url, json.loads(req.data), timeout))
        return _Answer()

    monkeypatch.delenv(RT.ENGINE_ENV, raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    for profile in ("auto", "foot", "bike"):
        assert RT.route_plan((38.8893, -77.0502), (38.8913, -77.0477), profile)["m"] == 403
    assert [a[2]["costing"] for a in asked] == ["auto", "pedestrian", "bicycle"]
    method, url, body, timeout = asked[0]
    assert method == "POST" and url == "http://127.0.0.1:8002/route" and timeout == RT.ENGINE_WAIT_S
    assert body == {"locations": [{"lat": 38.8893, "lon": -77.0502}, {"lat": 38.8913, "lon": -77.0477}],
                    "costing": "auto", "units": "kilometers"}


def test_the_engines_refusals_are_the_wires_codes(house, monkeypatch):
    """source: live 2026-12-12 (Valhalla 3.9.3's bodies as they came: 171 for a point in Denver on the District of Columbia extract, 442 for a point no road reaches, 125 for a costing it does not have) + spec Valhalla API reference, internal error codes (170 unconnected regions, 154 over the max distance)"""
    for code, wire in ((171, "outside"), (442, "no-route"), (170, "no-route"), (154, "too-long")):
        monkeypatch.setattr(RT, "_engine", lambda path, doc, code=code: (400, VALHALLA_NO.get(code, {"error_code": code})))
        with pytest.raises(RT.NoRoute) as e:
            _real_plan((38.8899, -77.0091), (39.7392, -104.9903), "auto")
        assert e.value.code == wire
    monkeypatch.setattr(RT, "_engine", lambda path, doc: (400, VALHALLA_NO[125]))
    with pytest.raises(RuntimeError) as e:
        _real_plan((38.8899, -77.0091), (38.8893, -77.0502), "auto")
    assert str(e.value) == "routing engine error 125"                     # the engine's code, nothing of the ask
    MR.set_place("home", HOME)
    monkeypatch.setattr(RT, "_engine", lambda path, doc: (400, VALHALLA_NO[171]))
    doc, words = MR.run("atlas", _route(), plan=_real_plan)
    assert doc["no"] == "outside" and doc["line"] == "That is off the map this box holds." and words == "route outside"
    monkeypatch.setattr(RT, "_engine", lambda path, doc: (400, {"error_code": 154}))
    doc, words = MR.run("atlas", _route(), plan=_real_plan)
    assert doc["no"] == "too-long" and "further than this box plans" in doc["line"]


def test_the_engine_is_only_ever_on_this_box(monkeypatch):
    """source: invariant an ask's start and end go to a routing engine on this box and to no other server, whatever is configured"""
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("a connection was opened"))
    monkeypatch.delenv(RT.ENGINE_ENV, raising=False)
    assert RT.engine_url() == "http://127.0.0.1:8002"
    for ok in ("http://127.0.0.1:8003", "http://localhost:8002/", "http://[::1]:8002", "http://127.0.0.9:9000"):
        monkeypatch.setenv(RT.ENGINE_ENV, ok)
        assert RT.engine_url() == ok.rstrip("/")
    for off in ("https://api.mapbox.com", "http://10.0.0.5:8002", "http://valhalla.example:8002",
                "https://127.0.0.1:8002", "http://0.0.0.0:8002", "ftp://localhost"):
        monkeypatch.setenv(RT.ENGINE_ENV, off)
        with pytest.raises(RT.Unavailable):
            RT.route_plan((38.8893, -77.0502), (38.8913, -77.0477), "auto")


def test_no_engine_listening_is_closed_and_one_that_does_not_answer_is_busy(house, monkeypatch):
    """source: invariant a route ask always gets an answer the page can branch on: `closed` when no engine listens on this box, `busy` when it takes too long"""
    MR.set_place("home", HOME)
    with socket.socket() as s:                      # a loopback port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv(RT.ENGINE_ENV, f"http://127.0.0.1:{port}")
    doc, words = MR.run("atlas", _route(), plan=_real_plan)
    assert doc["no"] == "closed" and doc["line"] == "No routing engine is answering on this box." and words == "route closed"
    with socket.socket() as silent:                 # … and one that takes the connection and says nothing
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        monkeypatch.setenv(RT.ENGINE_ENV, f"http://127.0.0.1:{silent.getsockname()[1]}")
        monkeypatch.setattr(RT, "ENGINE_WAIT_S", 0.3)
        doc, words = MR.run("atlas", _route(), plan=_real_plan)
    assert doc["no"] == "busy" and doc["id"] == "a1" and words == "route busy"




def test_the_maps_seat_ships_as_the_stock_seat_atlas_the_geographer():
    """source: owner 2026-12-12 "name the seat atlas"; 2026-12-13 "atlas, we need it to do more. it is our geographer" … "names and distances only, never coordinates\""""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, stock_loadout

    assert "atlas" in STOCK_SEATS and "atlas" not in CORE_SEATS and MR.MAPS_SEATS == {"atlas"}
    atlas = STOCK_SEATS["atlas"]
    assert atlas.hire == "read" and atlas.cap == "worker" and atlas.needs == ()
    assert atlas.plugins and atlas.loadout_only and stock_loadout(atlas) == ["geo"]       # its hands, and no other card
    for said in ("geographer", "NAMES, NEVER NUMBERS", "never ask for, guess, state or repeat a latitude",
                 "answered by code on this box, not by you"):
        assert said in atlas.role, said
