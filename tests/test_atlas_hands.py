"""atlas's hands (proposals/maps-seat.md A3): the house's geographer finds
places, routes, the nearest of several, the best order of stops, what is
within some minutes and what is on the way — in names, never in numbers."""
from __future__ import annotations

import json
import time

import pytest

from xlii import atlas_hands as AH
from xlii import instrument_run as ir
from xlii import maps_places as MP
from xlii import maps_remote as MR
from xlii import maps_route as RT
from xlii.instrument_scripts import geo as GEO
from xlii.plugin import Plugin, lint_plugins

HERE = (41.0000, -88.0000)
HOME = (41.0500, -88.0500)


def _pt(lat, lon, **tags):
    return {"type": "Feature", "properties": tags, "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def _line(points, **tags):
    return {"type": "Feature", "properties": tags,
            "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in points]}}


TOWN = [
    _pt(41.0100, -88.0000, name="Fuel Stop", amenity="fuel", **{"addr:street": "First Road"}),
    _pt(41.0300, -88.0000, name="Fuel Stop", amenity="fuel", **{"addr:street": "Third Road"}),
    _pt(41.2000, -88.0000, name="Far Fuel", amenity="fuel"),
    _pt(41.0200, -88.0010, name="Corner Hardware", shop="hardware"),
    _pt(41.0400, -88.0020, name="Millbrook Diner", amenity="restaurant"),
    _pt(41.0600, -88.0000, name="Veterans Park", leisure="park"),
    _pt(41.0800, -88.0000, name="Millbrook Library", amenity="library"),
    _line([(41.000, -88.010), (41.000, -88.000)], highway="residential", name="North Main Street"),
]


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A place index, a faked engine, the owner's home, and a RAM-disk stand-in for atlas's memory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    (tmp_path / "run").mkdir()
    monkeypatch.setenv("XLII_MAPS_PLACES", str(tmp_path / "places.sqlite"))
    MP.build_index(json.dumps(f) for f in TOWN)
    MR.set_place("Home", HOME)

    def plan(frm, to, profile):
        m = int(MP.metres(frm, to) * 1.3)
        mid = ((frm[0] + to[0]) / 2, (frm[1] + to[1]) / 2)
        return {"m": m, "s": int(m / 13), "line": RT.encode_line([frm, mid, to]), "via": "North Main Street",
                "steps": [{"m": m // 2, "s": 60, "say": "Drive north on North Main Street", "lat": frm[0], "lon": frm[1]},
                          {"m": m // 2, "s": 60, "say": "Turn left onto First Road", "lat": mid[0], "lon": mid[1]},
                          {"m": 0, "s": 0, "say": "You have arrived at your destination", "lat": to[0], "lon": to[1]}]}

    def table(frm, targets, profile):
        return [(int(MP.metres(frm, t) * 1.3 / 13), int(MP.metres(frm, t) * 1.3)) for t in targets]

    def best(points, profile):
        inner = sorted(range(1, len(points) - 1), key=lambda i: MP.metres(points[0], points[i]))
        order = [0, *inner, len(points) - 1]
        legs = [(int(MP.metres(points[a], points[b]) * 1.3 / 13), int(MP.metres(points[a], points[b]) * 1.3))
                for a, b in zip(order, order[1:])]
        return {"order": order, "legs": legs, "s": sum(s for s, _ in legs), "m": sum(m for _, m in legs)}

    monkeypatch.setattr(RT, "route_plan", plan)
    monkeypatch.setattr(RT, "drive_table", table)
    monkeypatch.setattr(RT, "best_order", best)
    AH.set_here(HERE)
    return tmp_path


def test_here_is_where_the_owner_last_was_survives_restarts_and_expires(box, monkeypatch):
    """source: owner 2026-12-20 "A, and make here survive restarts" (speak-easy #83: "here"
    survives a daemon restart in a house-only file beside places.json for its remaining fifteen
    minutes, is dropped when it runs out, and never touches the project .xlii desk)."""
    assert AH.here() == HERE and AH.place("here") == ("here", HERE) and AH.place("My Location")[1] == HERE
    assert AH.memory_dir() == box / "run" / "xlii" / "atlas"
    assert AH.here_path() == box / "cfg" / "maps" / "here.json" and AH.here_path().is_file()
    assert not (box / ".xlii").exists()
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + AH.HERE_S + 5)
    assert AH.here() is None and not AH.here_path().exists()
    with pytest.raises(AH.Lost) as e:
        AH.place("here")
    assert "share his location" in str(e.value)
    monkeypatch.setattr(time, "time", real)
    AH.forget()
    assert AH.here() is None
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(box / "no-such-run"))               # survives without RAM disk
    monkeypatch.setattr(AH.os, "getuid", lambda: 999_999)
    AH.set_here(HERE)
    assert AH.memory_dir() is None and AH.here() == HERE


def test_the_maps_pages_ask_tells_the_hands_where_here_is(box):
    """source: spec proposals/maps-seat.md A3 ("here" for the geographer is the position of the maps page's latest ask)"""
    AH.forget()
    MR.run("atlas", {"maps": 1, "cmd": "route", "id": "a1", "to": "home", "from": {"lat": 41.02, "lon": -88.01}, "profile": "auto"})
    assert AH.here() == (41.02, -88.01)


def test_a_place_is_said_as_here_a_name_of_the_owners_a_handle_or_its_own_name(box):
    """source: spec proposals/maps-seat.md A3 (a place goes in as here, as one of the owner's names, as a handle a verb gave, or as any place's name)"""
    assert AH.place("home") == ("Home", HOME)
    assert AH.place("Millbrook Diner") == ("Millbrook Diner", (41.04, -88.002))
    with pytest.raises(AH.Lost) as e:                                              # two Fuel Stops: say which
        AH.place("fuel stop")
    lines = str(e.value).splitlines()
    assert lines[0].startswith('More than one place fits "fuel stop"') and len(lines) == 3
    assert lines[1].startswith("- Fuel Stop, First Road — 1.1 km (0.7 mi) away · p:")
    handle = lines[2].rsplit(" · ", 1)[1]
    assert AH.place(handle) == ("Fuel Stop, Third Road", (41.03, -88.0))
    for words, why in (("p:000000", "not a place I still hold"), ("no such place anywhere", "Nothing called"), ("", "Say which place")):
        with pytest.raises(AH.Lost) as e:
            AH.place(words)
        assert why in str(e.value)


def test_every_verb_answers_in_names_distances_and_times_and_never_a_coordinate(box):
    """source: owner 2026-12-13 "yes. names and distances only, never coordinates\""""
    said = {
        "find a name": AH.find(words="corner hardware"),
        "find a kind": AH.find(kind="gas", near="here"),
        "route": AH.route(to="home"),
        "nearest": AH.nearest(places="Millbrook Library; Veterans Park; Corner Hardware"),
        "order": AH.order(stops="Millbrook Library; Corner Hardware; Veterans Park"),
        "within": AH.within(minutes="10", kind="fuel"),
        "along": AH.along(to="Millbrook Library", kind="food"),
    }
    for verb, text in said.items():
        assert AH.no_numbers(text), (verb, text)
        for number in ("41.0", "-88.0", "88.00", "41.05"):
            assert number not in text, (verb, number, text)
    assert said["find a name"].splitlines()[1].startswith("- Corner Hardware — 2.2 km (1.4 mi) · p:")
    assert [line.split(" — ")[0] for line in said["find a kind"].splitlines()[1:]] == ["- Fuel Stop, First Road", "- Fuel Stop, Third Road"]
    assert said["route"].splitlines()[0].startswith("here to Home, by car: ") and " by North Main Street." in said["route"]
    assert "- Turn left onto First Road (" in said["route"] and "- You have arrived at your destination" in said["route"]
    assert [line.split(" — ")[0] for line in said["nearest"].splitlines()[1:]] == [
        "- Corner Hardware", "- Veterans Park", "- Millbrook Library"]
    assert [line.split(" — ")[0] for line in said["order"].splitlines()[1:]] == [
        "1. Corner Hardware", "2. Veterans Park", "3. Millbrook Library", "4. here"]
    assert "Fuel Stop, First Road — 2 min" in said["within"] and "Far Fuel" not in said["within"]
    assert said["along"].splitlines()[0].startswith("food on the way from here to Millbrook Library")
    assert "- Millbrook Diner — about " in said["along"] and " off the road · p:" in said["along"]
    assert not AH.no_numbers("turn at 41.87890, -87.6359") and AH.no_numbers("2.4 km (1.5 mi), 11 min, 3/8 end mills")


def test_a_place_that_cannot_be_said_is_answered_in_a_sentence_and_plans_nothing(box, monkeypatch):
    """source: invariant a verb that cannot tell a place, or an engine that says no, answers one sentence for the seat and never raises"""
    monkeypatch.setattr(RT, "route_plan", lambda *a: pytest.fail("the engine was asked"))
    assert AH.route(to="atlantis") == 'Nothing called "atlantis" is on this box\'s map.'
    assert AH.route(to="fuel stop").startswith('More than one place fits "fuel stop"')
    AH.forget()
    assert "share his location" in AH.route(to="home") and "share his location" in AH.find(kind="fuel")
    assert AH.find(words="veterans park").splitlines()[1].startswith("- Veterans Park · p:")       # a name needs no "here"
    AH.set_here(HERE)
    for exc, why in ((RT.Unavailable("x"), "not answering"), (RT.NoRoute("outside"), "off the map"),
                     (RT.NoRoute(), "No road connects"), (TimeoutError(), "taking too long")):
        monkeypatch.setattr(RT, "route_plan", lambda *a, exc=exc: (_ for _ in ()).throw(exc))
        monkeypatch.setattr(RT, "drive_table", lambda *a, exc=exc: (_ for _ in ()).throw(exc))
        assert why in AH.route(to="home") and why in AH.nearest(places="home; Veterans Park")
    assert AH.within(minutes="soon", kind="fuel") == "Say how many minutes." and "what kind" in AH.along(to="home")
    assert AH.find() == "Say what to find: a name, or a kind of place."


def test_a_missing_house_number_routes_to_the_street_marked_approximate_without_asking_which_park(box):
    """source: live 2026-12-15 speak-easy #54 (geo route/find on a missing house number must route to the street marked approximate instead of asking between the street and a same-named park, with zero coordinates)"""
    MP.build_index(json.dumps(f) for f in [
        *TOWN,
        _pt(41.0400, -88.0400, name="Millbrook", place="town"),
        _line([(41.015, -88.010), (41.015, -88.000)], highway="residential", name="Sample Street"),
        _pt(41.0155, -88.0050, name="Sample Park", leisure="park"),
        _pt(41.0152, -88.0020, **{"addr:housenumber": "120", "addr:street": "Sample Street", "addr:city": "Millbrook"}),
    ])
    # Missing house number: routes straight to Sample Street, marked approximate, never asks about Sample Park.
    routed = AH.route(frm="9999 Sample Street, Millbrook", to="Millbrook Diner")
    assert routed.startswith("Sample Street (approximate — house number not on map) to Millbrook Diner, by car:")
    assert "Sample Park" not in routed and "More than one place" not in routed and AH.no_numbers(routed)

    # geo find also marks it approximate, and routing via its handle keeps the approximate mark.
    found = AH.find(words="9999 Sample Street, Millbrook")
    assert "Sample Street (approximate — house number not on map)" in found and "Sample Park" not in found
    handle = found.splitlines()[1].rsplit(" · ", 1)[1]
    by_handle = AH.route(frm=handle, to="Millbrook Diner")
    assert by_handle.startswith("Sample Street (approximate — house number not on map) to Millbrook Diner, by car:")

    # Held house number: exact address, NOT marked approximate.
    exact = AH.route(frm="120 Sample Street, Millbrook", to="Millbrook Diner")
    assert exact.startswith("120 Sample Street, Millbrook to Millbrook Diner, by car:")
    assert "approximate" not in exact and AH.no_numbers(exact)


def test_places_past_the_drive_tables_reach_are_still_ranked_and_an_order_too_wide_says_so(box, monkeypatch):
    """source: live 2026-12-13 (the Midwest engine, from downtown Chicago: nearest of Wrigley Field, the Milwaukee Art Museum and the Gateway Arch answered "further than this box plans a route" — the engine's table refuses pairs past 400 km (error 154) though a route to each exists)"""
    monkeypatch.setattr(RT, "drive_table", lambda *a: (_ for _ in ()).throw(RT.NoRoute("too-long")))
    said = AH.nearest(places="Millbrook Library; Corner Hardware")
    assert [line.split(" — ")[0] for line in said.splitlines()[1:]] == ["- Corner Hardware", "- Millbrook Library"]
    monkeypatch.setattr(RT, "best_order", lambda *a: (_ for _ in ()).throw(RT.NoRoute("too-long")))
    assert AH.order(stops="Millbrook Library; Corner Hardware").startswith("Those stops are too far apart")


def test_a_kind_of_place_is_found_by_what_people_call_it(box):
    """source: spec proposals/maps-seat.md A3 (find a kind of place near somewhere: "gas" is the map's fuel, "food" its restaurants; a word the table does not hold is tried as the map's own)"""
    assert MP.kinds_of("Gas") == ("fuel",) and MP.kinds_of("groceries") == MP.KINDS["grocery"]
    assert MP.kinds_of("libraries") == ("libraries",) and MP.kinds_of("library") == ("library",) and MP.kinds_of("") == ()
    rows = MP.find_kind(("fuel",), HERE, 5_000)
    assert [(r["name"], round(r["m"])) for r in rows] == [("Fuel Stop, First Road", 1112), ("Fuel Stop, Third Road", 3336)]
    assert MP.find_kind(("fuel",), HERE, 50_000)[-1]["name"] == "Far Fuel" and MP.find_kind((), HERE, 5_000) == []
    assert MP.ensure_kind_index() is True


def test_the_engines_drive_table_and_stop_order_are_read_as_they_came(monkeypatch):
    """source: live 2026-12-13 (Valhalla 3.9.3 on the Midwest extract, public landmarks in Chicago: /sources_to_targets answered rows of to_index, time and distance in km; /optimized_route answered trip.locations[].original_index = [0, 2, 1, 3, 4] for a trip that had to be reordered)"""
    asked = []

    def engine(path, doc):
        asked.append((path, doc))
        if path == "/sources_to_targets":
            return 200, {"sources_to_targets": [[{"from_index": 0, "to_index": 0, "time": 1023, "distance": 12.444},
                                                 {"from_index": 0, "to_index": 2, "time": 240, "distance": 1.3},
                                                 {"from_index": 0, "to_index": 1, "time": None, "distance": None}]]}
        return 200, {"trip": {"locations": [{"original_index": i} for i in (0, 2, 1, 3)],
                              "legs": [{"summary": {"time": 6098.4, "length": 149.5}}, {"summary": {"time": 6480, "length": 142.6}},
                                       {"summary": {"time": 1020, "length": 12.0}}]}}

    monkeypatch.setattr(RT, "_engine", engine)
    pts = [(41.8789, -87.6359), (41.9484, -87.6553), (43.0401, -87.8972), (41.8827, -87.6233)]
    assert RT.drive_table(pts[0], pts[1:], "auto") == [(1023, 12444), None, (240, 1300)]
    assert asked[0][1]["sources"] == [{"lat": 41.8789, "lon": -87.6359}] and asked[0][1]["costing"] == "auto"
    got = RT.best_order(pts, "bike")
    assert got == {"order": [0, 2, 1, 3], "legs": [(6098, 149500), (6480, 142600), (1020, 12000)], "s": 13598, "m": 304100}
    assert asked[1][0] == "/optimized_route" and asked[1][1]["costing"] == "bicycle" and len(asked[1][1]["locations"]) == 4
    monkeypatch.setattr(RT, "_engine", lambda path, doc: (400, {"error_code": 171}))
    with pytest.raises(RT.NoRoute) as e:
        RT.drive_table(pts[0], pts[1:], "auto")
    assert e.value.code == "outside" and RT.drive_table(pts[0], [], "auto") == []


def test_the_card_lints_clean_and_is_the_maps_seats_and_the_owners(box, tmp_path, monkeypatch, capsys):
    """source: spec proposals/maps-seat.md A3 (the geo card: every verb observes and answers fenced; the hands read where the owner is, so another seat is refused by name)"""
    assert [f.problems for f in lint_plugins() if f.plugin_id == "geo"] == [[]]
    m = Plugin(id="geo").manifest()
    assert [a.id for a in m.actions] == ["find", "route", "nearest", "order", "within", "along"]
    assert all(a.risk == "observe" and a.untrusted_output for a in m.actions)
    assert GEO.main(["route", "--seat", "atlas", "--to", "home"]) == 0
    assert capsys.readouterr().out.startswith("here to Home, by car: ")
    assert GEO.main(["find", "--seat", "scribe", "--kind", "fuel"]) == 1
    assert "the maps seat's hands" in capsys.readouterr().err
    monkeypatch.setattr(AH, "route", lambda **k: "turn at 41.87890, -87.63590")
    assert GEO.main(["route", "--seat", "owner", "--to", "home"]) == 1
    assert "held a coordinate" in capsys.readouterr().err
    monkeypatch.undo()


def test_the_card_runs_through_the_door_as_atlas(box, tmp_path):
    """source: spec proposals/maps-seat.md A3 (atlas calls its hands as a card, through the same door as any card)"""
    m = Plugin(id="geo").manifest()
    desk = tmp_path / "desk"
    desk.mkdir()
    code, out, err = ir.run_instrument_action(m, m.get_action("find"), {"words": "veterans park", "near": "home"},
                                              desk=str(desk), seat="atlas", timeout=60)
    assert code == 0 and "- Veterans Park — " in out and AH.no_numbers(out), err
    code, out, err = ir.run_instrument_action(m, m.get_action("find"), {"kind": "fuel", "near": "home"},
                                              desk=str(desk), seat="dj", timeout=60)
    assert code != 0 and "the maps seat's hands" in (out + err)


# --------------------------------------------------------------------------- #
#  A5: the same hands, asked by the maps page (speak-easy #27)
# --------------------------------------------------------------------------- #

LIBRARY = {"name": "Millbrook Library", "lat": 41.08, "lon": -88.0}
HARDWARE = {"name": "Corner Hardware", "lat": 41.02, "lon": -88.001}


@pytest.fixture
def trips(box, monkeypatch):
    """The faked engine also routes through stops, and says which points it was given."""
    asked: list = []

    def through(points, profile):
        asked.append(list(points))
        m = int(sum(MP.metres(a, b) for a, b in zip(points, points[1:])) * 1.3)
        return {"m": m, "s": int(m / 13), "line": RT.encode_line(list(points)), "via": "",
                "steps": [{"m": 0, "s": 0, "say": f"Stop {i}", "lat": p[0], "lon": p[1]} for i, p in enumerate(points)]}

    monkeypatch.setattr(RT, "route_through", through)
    return asked


def _ask(cmd, **more):
    return {"maps": 1, "cmd": cmd, "id": f"{cmd[0]}1", "from": {"lat": HERE[0], "lon": HERE[1], "acc_m": 30},
            "profile": "auto", "units": "mi", **more}


def test_near_answers_places_of_a_kind_within_the_minutes_nearest_by_road_first(box):
    """source: spec speak-easy #27, mojo-desk's A5 draft of 2026-12-13 21:20 CST (near: kind, minutes; places with name, lat, lon, m, s, nearest by road first; at most 8; an empty list is not a refusal)"""
    doc, words = MR.run("atlas", _ask("near", kind="gas", minutes=15))
    assert doc["ack"] == "near" and doc["id"] == "n1" and doc["line"] == "gas within 15 minutes, nearest by road first"
    assert [p["name"] for p in doc["places"]] == ["Fuel Stop, First Road", "Fuel Stop, Third Road"]   # not Far Fuel, 22 km
    assert [p["lat"] for p in doc["places"]] == [41.01, 41.03]
    assert all(set(p) == {"name", "lat", "lon", "m", "s"} for p in doc["places"])
    assert doc["places"][0]["m"] < doc["places"][1]["m"] and words == "near 2"
    doc, words = MR.run("atlas", _ask("near", kind="pharmacy", minutes=15))
    assert doc["places"] == [] and doc["line"] == "No pharmacy within 15 minutes." and "no" not in doc
    assert MR.run("atlas", _ask("near", kind="", minutes=15))[0]["no"] == "bad-ask"
    assert MR.run("atlas", _ask("near", kind="gas", minutes="soon"))[0]["no"] == "bad-ask"
    assert AH.here() == HERE                                                        # the ask told the hands where here is


def test_along_answers_places_of_a_kind_on_the_way_in_the_order_met(box):
    """source: spec speak-easy #27, mojo-desk's A5 draft of 2026-12-13 21:20 CST (along: kind and to as on route; places with name, lat, lon, m_along, m_off, in the order met)"""
    doc, words = MR.run("atlas", _ask("along", kind="gas", to=dict(LIBRARY)))
    assert doc["ack"] == "along" and doc["line"] == "gas on the way to Millbrook Library, in the order met"
    assert [p["lat"] for p in doc["places"]] == [41.01, 41.03]                     # first met first
    assert all(set(p) == {"name", "lat", "lon", "m_along", "m_off"} for p in doc["places"])
    assert doc["places"][0]["m_along"] < doc["places"][1]["m_along"] and words == "along 2"
    doc, _ = MR.run("atlas", _ask("along", kind="hardware", to={"name": "Home"}))
    assert doc["ack"] == "along" and "no" not in doc                               # the owner's own name for a place
    assert MR.run("atlas", _ask("along", kind="gas", to="no such place anywhere"))[0]["no"] == "not-found"


def test_a_trip_runs_through_its_stops_and_with_order_in_the_best_order_with_the_end_last(trips):
    """source: spec speak-easy #27, mojo-desk's A5 draft of 2026-12-13 21:20 CST and its comment of 23:02 CST (trip: stops and end as on route; order false keeps them as given, order true lets the seat reorder with the end last; answered as a route with route.stops in the order visited)"""
    asked = trips
    stops = [dict(LIBRARY), dict(HARDWARE)]
    doc, words = MR.run("atlas", _ask("trip", stops=stops, end={"name": "Home"}, order=False))
    assert doc["ack"] == "trip" and doc["id"] == "t1"
    assert [s["name"] for s in doc["route"]["stops"]] == ["Millbrook Library", "Corner Hardware"]   # as given
    assert doc["route"]["to"] == {"name": "Home", "lat": HOME[0], "lon": HOME[1]}
    assert asked[-1] == [HERE, (41.08, -88.0), (41.02, -88.001), HOME]
    assert doc["line"].endswith("via Millbrook Library, Corner Hardware") and doc["route"]["line"]
    assert words.startswith("trip ok 2 stops ") and "Library" not in words
    doc, words = MR.run("atlas", _ask("trip", stops=stops, end={"name": "Home"}, order=True))
    assert [s["name"] for s in doc["route"]["stops"]] == ["Corner Hardware", "Millbrook Library"]   # the order visited
    assert asked[-1] == [HERE, (41.02, -88.001), (41.08, -88.0), HOME] and " ordered " in words
    doc, _ = MR.run("atlas", _ask("trip", stops=["corner hardware"], end=dict(LIBRARY), order=True))
    assert [s["name"] for s in doc["route"]["stops"]] == ["Corner Hardware"]       # a stop said in words, found on the box


def test_a_trip_that_cannot_be_placed_or_is_too_big_says_so_and_plans_nothing(trips):
    """source: spec speak-easy #27, mojo-desk's A5 draft of 2026-12-13 21:20 CST (not-found for a stop the box cannot place, with the stop's words in line; at most 12 stops)"""
    asked = trips
    doc, words = MR.run("atlas", _ask("trip", stops=["no such place anywhere"], end={"name": "Home"}))
    assert doc["no"] == "not-found" and '"no such place anywhere"' in doc["line"] and words == "trip not-found"
    between = {"from": {"lat": 41.02, "lon": -88.0, "acc_m": 30}}                     # 1.1 km from each Fuel Stop
    doc, _ = MR.run("atlas", {**_ask("trip", stops=["fuel stop"], end={"name": "Home"}), **between})
    assert doc["no"] == "not-found" and doc["line"].startswith('Say which "fuel stop" more closely: Fuel Stop')
    assert MR.run("atlas", _ask("trip", stops=[], end={"name": "Home"}))[0]["no"] == "bad-ask"
    assert MR.run("atlas", _ask("trip", stops=[dict(LIBRARY)] * 13, end={"name": "Home"}))[0]["no"] == "bad-ask"
    assert MR.run("atlas", _ask("trip", stops=[dict(LIBRARY)], end={"name": "Nowhere of mine"}))[0]["no"] == "not-found"
    assert asked == []


def test_the_new_asks_audit_counts_and_codes_never_where(trips):
    """source: invariant the audit says what happened (a code, a count, a distance and a time) and never where: no place name and no coordinate in the words of any maps ask"""
    for ask in (_ask("near", kind="gas", minutes=15), _ask("along", kind="gas", to=dict(LIBRARY)),
                _ask("trip", stops=[dict(LIBRARY), dict(HARDWARE)], end={"name": "Home"}, order=True),
                _ask("trip", stops=["no such place anywhere"], end={"name": "Home"})):
        _doc, words = MR.run("atlas", ask)
        assert AH.no_numbers(words) and not any(n in words.lower() for n in ("fuel", "library", "hardware", "home", "such"))


def test_minutes_that_are_no_number_of_minutes_are_a_bad_ask_each_with_its_sentence(box):
    """source: invariant an ask the seat cannot read is `bad-ask` with its sentence; the door's "That did not work on the box" is for a failure of the box (speak-easy #27)"""
    for minutes in (float("inf"), "1e999", float("nan"), None, "soon", [15]):       # JSON carries Infinity, NaN and 1e999
        doc, words = MR.run("atlas", _ask("near", kind="gas", minutes=minutes))
        assert doc["no"] == "bad-ask" and "how many minutes" in doc["line"] and words == "near bad-ask", minutes


def test_a_trips_way_is_one_ask_of_the_engine_through_every_stop_and_its_legs_come_back_as_one_line(monkeypatch):
    """source: spec proposals/maps-seat.md A5 (trip: one route through the stops to the end, `maps_route.route_through`, one engine ask) + Valhalla API reference, /route (more than two locations: one leg for each pair, each leg with its own shape and its maneuvers counted into that shape)"""
    asked = []
    a, stop, z = (41.0, -88.0), (41.02, -88.001), (41.05, -88.05)
    bend1, bend2 = (41.01, -88.0005), (41.03, -88.02)

    def leg(points, road):
        return {"shape": RT.encode_line(points), "maneuvers": [
            {"instruction": f"Drive on {road}.", "street_names": [road], "time": 60.0, "length": 1.2, "begin_shape_index": 0},
            {"instruction": "You have arrived at your destination.", "time": 0.0, "length": 0.0, "begin_shape_index": len(points) - 1}]}

    def engine(path, doc):
        asked.append((path, doc))
        return 200, {"trip": {"legs": [leg([a, bend1, stop], "First Road"), leg([stop, bend2, z], "Third Road")],
                              "summary": {"time": 120.0, "length": 2.4}}}

    monkeypatch.setattr(RT, "_engine", engine)
    r = RT.route_through([a, stop, z], "bike")
    assert asked == [("/route", {"locations": [{"lat": 41.0, "lon": -88.0}, {"lat": 41.02, "lon": -88.001}, {"lat": 41.05, "lon": -88.05}],
                                 "costing": "bicycle", "units": "kilometers"})]         # one ask: every point, in the order given
    assert RT.decode_line(r["line"]) == [a, bend1, stop, bend2, z]                       # one line, the stop on it once
    assert [(s["say"], (s["lat"], s["lon"])) for s in r["steps"]] == [
        ("Drive on First Road", a), ("You have arrived at your destination", stop),
        ("Drive on Third Road", stop), ("You have arrived at your destination", z)]      # each leg's steps, each where it begins
    assert (r["m"], r["s"]) == (2400, 120)
    with pytest.raises(RT.NoRoute):
        RT.route_through([a], "auto")
    assert len(asked) == 1                                                               # one point is no trip: the engine is not asked


def test_near_goes_by_the_engines_times_not_by_air_and_metres_and_seconds_are_each_their_own(box, monkeypatch):
    """source: spec speak-easy #27, mojo-desk's A5 draft of 2026-12-13 21:20 CST (near: nearest by road first; m is metres and s is seconds, by road; minutes 1 to 180; the ask tells the hands where here is, as route does)"""
    # the nearer by air is the further by road here, and no drive is as long in metres as in seconds
    monkeypatch.setattr(RT, "drive_table", lambda frm, targets, profile: [(800 - 300 * i, 9000 - 3000 * i) for i in range(len(targets))])
    AH.forget()
    doc, _ = MR.run("atlas", _ask("near", kind="gas", minutes=15))
    assert [(p["lat"], p["m"], p["s"]) for p in doc["places"]] == [(41.03, 6000, 500), (41.01, 9000, 800)]
    assert AH.here() == HERE                                                        # this ask told the hands: nothing else had
    doc, _ = MR.run("atlas", _ask("near", kind="gas", minutes=10))
    assert [p["lat"] for p in doc["places"]] == [41.03]                             # 800 s by road is past ten minutes
    assert MR.run("atlas", _ask("near", kind="gas", minutes=500))[0]["line"] == "gas within 180 minutes, nearest by road first"
    assert "no" not in MR.run("atlas", _ask("near", kind="gas", minutes=0))[0]      # held to 1, not refused


def test_near_and_along_answer_eight_places_at_most_and_along_spreads_them_over_the_way(box):
    """source: spec speak-easy #27, mojo-desk's A5 draft of 2026-12-13 21:20 CST (places: at most 8) + proposals/maps-seat.md A5 (along: at most 8, spread along the whole way)"""
    pumps = [_pt(41.0 + 0.004 * i, -88.0, name=f"Pump {i:02d}", amenity="fuel") for i in range(1, 20)]
    MP.build_index(json.dumps(f) for f in [*TOWN, *pumps])                          # 21 fuel stops on the 8.9 km to the library
    AH.forget()
    doc, words = MR.run("atlas", _ask("near", kind="gas", minutes=15))
    assert len(doc["places"]) == 8 and words == "near 8"
    assert [p["s"] for p in doc["places"]] == sorted(p["s"] for p in doc["places"])
    assert doc["places"][0]["name"] == "Pump 01"                                    # the eight nearest, not any eight
    doc, words = MR.run("atlas", _ask("along", kind="gas", to=dict(LIBRARY)))
    assert len(doc["places"]) == 8 and words == "along 8" and AH.here() == HERE
    along = [p["m_along"] for p in doc["places"]]
    assert along == sorted(along) and along[0] < 1000 and along[-1] >= 5000         # spread over the way, not bunched at its start


# --------------------------------------------------------------------------- #
#  a stop typed in words (speak-easy #27, review 2026-12-14; the owner's choice)
# --------------------------------------------------------------------------- #

def test_a_typed_stop_is_the_nearest_when_the_rest_are_far_and_asked_about_when_two_are_about_as_near(trips):
    """source: owner 2026-12-14 "yes to all four fix trips 1st" (speak-easy #27, dispatch 12:09 CST: of review's three ways, the box takes the nearest when the rest are far; where two or more are about as near, say which) + live review 2026-12-14 (19 of 20 everyday stops refused on the real index)"""
    asked = trips
    doc, _ = MR.run("atlas", _ask("trip", stops=["fuel stop"], end={"name": "Home"}))  # 1.1 km and 3.3 km: the near one
    assert doc["ack"] == "trip" and doc["route"]["stops"][0]["name"] == "Fuel Stop, First Road"
    assert asked[-1][1] == (41.01, -88.0)
    between = {"from": {"lat": 41.02, "lon": -88.0, "acc_m": 30}}                       # 1.1 km from each: about as near
    doc, _ = MR.run("atlas", {**_ask("trip", stops=["fuel stop"], end={"name": "Home"}), **between})
    assert doc["no"] == "not-found"
    # each typed stop is the one nearest the stop before it: from the park, Third Road's (3.3 km against 5.6)
    park = {"name": "Veterans Park", "lat": 41.06, "lon": -88.0}
    doc, _ = MR.run("atlas", _ask("trip", stops=[park, "fuel stop"], end={"name": "Home"}))
    assert [s["name"] for s in doc["route"]["stops"]] == ["Veterans Park", "Fuel Stop, Third Road"]
    MR.NEAR_RATIO, ratio = 4.0, MR.NEAR_RATIO                                        # 3.3 / 1.1 is under four: asked
    try:
        assert MR.run("atlas", _ask("trip", stops=["fuel stop"], end={"name": "Home"}))[0]["no"] == "not-found"
    finally:
        MR.NEAR_RATIO = ratio
    far = {"from": {"lat": 40.5, "lon": -88.0, "acc_m": 30}}                             # 56 km off: never taken by itself
    assert MR.run("atlas", {**_ask("trip", stops=["fuel stop"], end={"name": "Home"}), **far})[0]["no"] == "not-found"


def test_a_word_for_a_kind_of_place_is_the_nearest_of_that_kind(trips):
    """source: live review 2026-12-14 ("the bank then home", the page's own example, refused from the Loop, Elgin and Pontiac: "the bank" matched places named Bank 216 km away) + owner 2026-12-14 (the box takes the nearest)"""
    asked = trips
    for words in ("gas", "the gas station", "a gas station", "the nearest gas"):
        doc, _ = MR.run("atlas", _ask("trip", stops=[words], end={"name": "Home"}))
        assert doc["route"]["stops"][0]["name"] == "Fuel Stop, First Road", words      # the nearest fuel, by kind
    doc, _ = MR.run("atlas", _ask("trip", stops=["the library"], end={"name": "Home"}))
    assert doc["route"]["stops"][0]["name"] == "Millbrook Library"
    assert MR._kind_word("the bank") == ("bank",) and MR._kind_word("city hall") == ("townhall",)
    assert MR._kind_word("walgreens") == () and MR._kind_word("the fuel stop") == ()
    assert len(asked) == 5


def test_the_say_which_line_fits_the_page_and_says_the_ask_first():
    """source: live review 2026-12-14 (the page shows 200 characters of a line; 2 of 57 refusals lost "say which more closely" off the end)"""
    names = [f"A Very Long Place Name Number {i}, Some Long Street Name Avenue" for i in range(3)]
    line = MR._say_which("walgreens", names)
    assert line.startswith('Say which "walgreens" more closely: A Very Long') and len(line) <= 200
    assert line.endswith(" …")
    assert MR._say_which("x" * 60, ["y" * 200]) == f'Say which "{"x" * 60}" more closely.'


def test_along_measures_how_far_off_from_the_road_itself(box, monkeypatch):
    """source: live review 2026-12-14 (m_off was the distance from the mark that found a place: down 426 km, 64 of 219 gas stations read more than 500 m too far, 12 were really over 2 km off and were met)"""
    line = [(41.0, -88.0), (41.2, -88.0)]                                            # due north, 22 km

    def plan(frm, to, profile):
        return {"m": 22239, "s": 1200, "line": RT.encode_line(line), "via": "", "steps": []}

    monkeypatch.setattr(RT, "route_plan", plan)
    pumps = [_pt(41.0890, -88.0, name="On The Road", amenity="fuel"),                  # on the line, 9.9 km along
             _pt(41.1000, -88.0180, name="Off A Bit", amenity="fuel"),                  # 1.5 km west, 11.1 km along
             _pt(41.1500, -88.0290, name="Too Far Off", amenity="fuel")]                # 2.4 km west: not on the way
    MP.build_index(json.dumps(f) for f in pumps)
    _r, met = AH.met_along((41.0, -88.0), (41.2, -88.0), "gas", "auto")
    got = {c["name"]: (round(a), round(o)) for a, o, c in met}
    assert set(got) == {"On The Road", "Off A Bit"}
    assert abs(got["On The Road"][0] - 9896) < 30 and got["On The Road"][1] < 5
    assert abs(got["Off A Bit"][0] - 11119) < 30 and abs(got["Off A Bit"][1] - 1511) < 30


def test_a_place_beside_the_later_leg_of_a_road_that_doubles_back_is_met_there(box, monkeypatch):
    """source: live review 2026-12-14 (speak-easy #27: a road drawn north, 2.1 km west, then south past a real station; 50 m from the later leg, it was measured from the first leg, read 2.1 km off and was not met at all, and a place 0.8 km from the road read 1.3 km)"""
    line = [(41.0, -88.0), (41.108, -88.0), (41.108, -88.025), (40.93, -88.025)]     # north 12 km, west 2.1 km, south 19.8 km

    def plan(frm, to, profile):
        return {"m": 33896, "s": 1800, "line": RT.encode_line(line), "via": "", "steps": []}

    monkeypatch.setattr(RT, "route_plan", plan)
    pumps = [_pt(41.0180, -88.0244, name="By The Later Leg", amenity="fuel"),          # 2.05 km off the first leg, 50 m off the later
             _pt(41.0300, -88.0190, name="Nearer The Later Leg", amenity="fuel"),      # 1.6 km off the first, 0.5 km off the later
             _pt(41.0180, -88.0050, name="By The First Leg", amenity="fuel")]          # 0.4 km off the first, 1.7 km off the later
    MP.build_index(json.dumps(f) for f in pumps)
    _r, met = AH.met_along(line[0], line[-1], "gas", "auto")
    got = {c["name"]: (round(a), round(o)) for a, o, c in met}
    assert [c["name"] for _a, _o, c in met] == ["By The First Leg", "Nearer The Later Leg", "By The Later Leg"]   # as driven past
    assert abs(got["By The First Leg"][0] - 2002) < 30 and abs(got["By The First Leg"][1] - 419) < 30
    assert abs(got["Nearer The Later Leg"][0] - 22777) < 30 and abs(got["Nearer The Later Leg"][1] - 503) < 30
    assert abs(got["By The Later Leg"][0] - 24111) < 30 and abs(got["By The Later Leg"][1] - 50) < 30


def test_a_name_that_is_more_than_one_place_is_taken_past_fifty_km_only_when_the_next_is_three_times_as_far(trips):
    """source: spec proposals/maps-seat.md A5 (a name that is more than one place is the nearest of them when the next is at least 1.5 times as far within 50 km, TAKE_WITHIN_M, and 3 times as far past it, FAR_RATIO) + live review 2026-12-14 (speak-easy #27: a town typed as a trip's end could not be one past 50 km: Aurora 55 km, the next 600)"""
    asked = trips
    MP.build_index(json.dumps(f) for f in [_pt(41.0, -88.0, name="Grain Depot", shop="farm"),
                                           _pt(42.5, -88.0, name="Grain Depot", shop="farm")])
    within = {"from": {"lat": 40.6, "lon": -88.0, "acc_m": 30}}                       # 44 km from one, 211 km from the other
    doc, _ = MR.run("atlas", {**_ask("trip", stops=["grain depot"], end={"name": "Home"}), **within})
    assert doc["ack"] == "trip" and asked[-1][1] == (41.0, -88.0)
    past = {"from": {"lat": 40.49, "lon": -88.0, "acc_m": 30}}                        # 57 km and 223 km: 3.9 times as far
    doc, _ = MR.run("atlas", {**_ask("trip", stops=["grain depot"], end={"name": "Home"}), **past})
    assert doc["ack"] == "trip" and asked[-1][1] == (41.0, -88.0)
    farther = {"from": {"lat": 39.9, "lon": -88.0, "acc_m": 30}}                      # 122 km and 289 km: 2.4 times, asked
    doc, _ = MR.run("atlas", {**_ask("trip", stops=["grain depot"], end={"name": "Home"}), **farther})
    assert doc["no"] == "not-found" and doc["line"].startswith('Say which "grain depot" more closely')
    assert len(asked) == 2


def test_a_kind_word_that_is_the_owners_own_name_for_a_place_is_that_place(trips):
    """source: spec proposals/maps-seat.md A5 (a point, or one of the owner's own names, is itself; a word for a kind of place is the nearest of that kind) + live review 2026-12-14 (with the kind looked up before his names every maps test stayed green)"""
    asked = trips
    assert MR.set_place("The Library", (41.05, -88.03)) == ""                        # the owner's name for a place that is no library
    doc, _ = MR.run("atlas", _ask("trip", stops=["the library"], end={"name": "Home"}))
    assert doc["route"]["stops"][0]["name"] == "The Library"                         # not Millbrook Library, the nearest of the kind
    assert asked[-1][1] == (41.05, -88.03)


def test_a_typed_end_is_the_one_nearest_the_last_stop(trips):
    """source: spec proposals/maps-seat.md A5 (a stop or an end typed in words: each is measured from the stop before it, the first from where the phone is) + live review 2026-12-14 (with the end measured from the phone every maps test stayed green)"""
    asked = trips
    park = {"name": "Veterans Park", "lat": 41.06, "lon": -88.0}
    doc, _ = MR.run("atlas", _ask("trip", stops=[park], end="fuel stop"))             # from the park: 3.3 km against 5.6
    assert doc["ack"] == "trip" and doc["route"]["to"]["name"] == "Fuel Stop, Third Road"
    assert asked[-1] == [HERE, (41.06, -88.0), (41.03, -88.0)]
    doc, _ = MR.run("atlas", _ask("trip", stops=[dict(HARDWARE)], end="fuel stop"))   # from the hardware shop: 1.1 km each, asked
    assert doc["no"] == "not-found" and len(asked) == 1


def test_along_leaves_out_a_place_the_marks_find_over_two_km_off_and_measures_one_past_the_roads_end_to_its_end(box, monkeypatch):
    """source: spec proposals/maps-seat.md A5 (m_off is how far a place is from the nearest point of the route's line; a place more than 2 km off, ALONG_OFF_M, is not on the way) + live review 2026-12-14 (with the 2 km line taken away, or the road run on past its end, every maps test stayed green: the one place too far off in them is 2.4 km off, farther than a mark sees at all)"""
    line = [(41.0, -88.0), (41.2, -88.0)]                                            # due north, 22.2 km

    def plan(frm, to, profile):
        return {"m": 22239, "s": 1200, "line": RT.encode_line(line), "via": "", "steps": []}

    monkeypatch.setattr(RT, "route_plan", plan)
    pumps = [_pt(41.0900, -88.0262, name="Seen And Too Far", amenity="fuel"),          # 2.2 km west of the mark at 10 km: seen by it
             _pt(41.0900, -88.0226, name="Just On The Way", amenity="fuel"),           # 1.9 km west
             _pt(41.2090, -88.0010, name="Past The End", amenity="fuel")]              # 1.0 km on past the road's end, 84 m to the side
    MP.build_index(json.dumps(f) for f in pumps)
    assert [c["name"] for c in MP.find_kind(MP.kinds_of("gas"), (41.08993, -88.0), AH.ALONG_REACH_M, 8)] == [
        "Just On The Way", "Seen And Too Far"]                                       # the mark does see it
    _r, met = AH.met_along((41.0, -88.0), (41.2, -88.0), "gas", "auto")
    got = {c["name"]: (round(a), round(o)) for a, o, c in met}
    assert set(got) == {"Just On The Way", "Past The End"}
    assert abs(got["Just On The Way"][0] - 10008) < 30 and abs(got["Just On The Way"][1] - 1894) < 30
    assert abs(got["Past The End"][0] - 22239) < 30 and abs(got["Past The End"][1] - 1004) < 30   # from the end, not 84 m
