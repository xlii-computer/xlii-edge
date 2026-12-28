"""The maps seat's place search (proposals/maps-seat.md A2): an index built on
the box from the map extract's named things, read on the box; an ask's words
find a place, a street or an address, the nearest first."""
from __future__ import annotations

import json
import sqlite3

import pytest

from xlii import maps_places as MP
from xlii import maps_remote as MR
from xlii import maps_route as RT

HERE = (41.0000, -88.0000)


def _pt(lat, lon, **tags):
    return {"type": "Feature", "properties": tags, "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def _line(points, **tags):
    return {"type": "Feature", "properties": tags,
            "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in points]}}


def _area(points, **tags):
    ring = [[lon, lat] for lat, lon in points]
    return {"type": "Feature", "properties": tags, "geometry": {"type": "Polygon", "coordinates": [ring + ring[:1]]}}


TOLLWAY = _line([(41.070, -88.050), (41.080, -88.050)], highway="motorway", name="Prairie Memorial Tollway",
                ref="I 88;IL 110")

# A made-up town, Millbrook, around 41.0, -88.0, and a second one, Alder, 30 km north.
TOWN = [
    _line([(41.000, -88.010), (41.000, -88.005), (41.000, -88.000)], highway="residential", name="North Main Street"),
    _line([(41.000, -88.000), (41.000, -87.995), (41.000, -87.990)], highway="residential", name="North Main Street"),
    _line([(41.300, -88.010), (41.300, -88.000)], highway="residential", name="North Main Street"),      # Alder's
    _line([(41.010, -88.020), (41.020, -88.020)], highway="secondary", name="Fifth Avenue"),
    _line([(41.030, -88.000), (41.040, -88.000)], highway="motorway", ref="I 90"),
    _line([(41.050, -88.000), (41.060, -88.000)], waterway="river", name="Mill River"),
    _pt(41.0010, -88.0020, **{"addr:housenumber": "1420", "addr:street": "North Main Street", "addr:city": "Millbrook"}),
    _pt(41.3010, -88.0020, **{"addr:housenumber": "1420", "addr:street": "North Main Street", "addr:city": "Alder"}),
    _pt(41.0020, -88.0030, name="Corner Hardware", shop="hardware", **{"addr:street": "Fifth Avenue"}),
    _pt(41.0030, -88.0040, name="Saint Charles Library", amenity="library"),
    _pt(41.0400, -88.0400, name="Millbrook", place="town"),
    _area([(41.0100, -88.0100), (41.0100, -88.0080), (41.0120, -88.0080), (41.0120, -88.0100)],
          name="Veterans Park", leisure="park"),
    _pt(41.0111, -88.0091, name="Veterans Park", leisure="park"),                      # the park again, as a point
    _pt(41.0200, -88.0000, name="Veterans Park Diner", amenity="restaurant"),
    *[_pt(41.0 + i / 100, -88.0, name="Fuel Stop", amenity="fuel", **{"addr:street": f"{i}th Road"}) for i in (6, 2, 5, 1, 4, 3, 7)],
    _pt(41.9000, -88.0000, name="Lone Pine Lookout", tourism="viewpoint"),             # 100 km north
    TOLLWAY,
    _line([(41.004, -88.010), (41.004, -88.000)], highway="residential", name="North State Street"),
    _pt(41.0001, -88.0001, name="State Street Barbers", shop="hairdresser"),
    _pt(41.0002, -88.0002, name="Antique Mall of Millbrook", shop="antiques"),
    _pt(44.8500, -93.2400, name="Mall of Millbrook", shop="mall"),                    # 450 km north-west
    _pt(41.0050, -88.0000, name="Unnamed thing's river", waterway="dam"),
]


@pytest.fixture
def index(tmp_path, monkeypatch):
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    counts = MP.build_index(json.dumps(f) for f in TOWN)
    return path, counts


def _names(text, near=HERE, limit=5):
    return [r["name"] for r in MP.find_places(text, near, limit)]


def test_a_map_feature_becomes_an_address_a_named_place_or_a_road_and_nothing_else():
    """source: spec proposals/maps-seat.md A2 (the index holds names, streets and addresses where the map has them; a river, a power line or a boundary is no place to go to)"""
    assert list(MP.rows_of(TOWN[6])) == [("1420 North Main Street, Millbrook", "1420 North Main Street", "Millbrook",
                                          "address", 41.001, -88.002)]
    assert list(MP.rows_of(TOWN[8])) == [("Corner Hardware, Fifth Avenue", "Corner Hardware", "Fifth Avenue",
                                          "hardware", 41.002, -88.003)]
    assert list(MP.rows_of(TOWN[0])) == [("North Main Street", "North Main Street", "", "street", 41.0, -88.005)]
    assert list(MP.rows_of(TOWN[4])) == [("I 90", "I 90", "", "street", 41.04, -88.0)]          # a road known by its number
    assert list(MP.rows_of(TOWN[5])) == [] and list(MP.rows_of(TOWN[-1])) == []                 # a river, a dam
    park = list(MP.rows_of(TOWN[11]))
    assert park[0][:4] == ("Veterans Park", "Veterans Park", "", "park")
    assert park[0][4] == pytest.approx(41.011) and park[0][5] == pytest.approx(-88.009)         # the middle of its outline
    shop = _pt(41.0, -88.0, name="Ace", shop="hardware", **{"addr:housenumber": "12", "addr:street": "Oak Street"})
    assert [r[3] for r in MP.rows_of(shop)] == ["address", "hardware"]                          # both an address and a shop
    for junk in (None, {}, {"properties": {"name": "x"}}, _pt(95, 0, name="x", shop="y"),
                 {"properties": {"name": "x", "shop": "y"}, "geometry": {"type": "Point", "coordinates": ["a"]}}):
        assert list(MP.rows_of(junk)) == []


def test_the_index_is_built_from_a_text_sequence_and_swapped_in_whole(tmp_path, index):
    """source: spec proposals/maps-seat.md A2 (built from the extract's features, one a line as osmium export writes them; a search never reads half an index)"""
    path, counts = index
    assert counts == {"places": 17, "streets": 9, "addresses": 2, "features": len(TOWN)}
    assert not path.with_name("places.sqlite.building").exists()
    facts = MP.index_facts()
    assert facts["places"] == "17" and facts["streets"] == "9" and int(facts["built_at"]) > 0
    lines = ["\x1e" + json.dumps(TOWN[9]) + "\n", "\n", "not json\n", json.dumps(TOWN[10])]     # separators, junk
    again = MP.build_index(lines, source="two.geojsonseq")
    assert again == {"places": 2, "streets": 0, "addresses": 0, "features": 2}
    assert _names("saint charles library") == ["Saint Charles Library"] and _names("corner hardware") == []
    assert MP.index_facts()["source"] == "two.geojsonseq"


def test_a_street_is_kept_once_for_every_couple_of_kilometres_of_it(index):
    """source: spec proposals/maps-seat.md A2 (a street is many short pieces on the map; the index keeps one row per name per 2 km cell, so a long road is found near where the asker is)"""
    db = sqlite3.connect(index[0])
    rows = db.execute("SELECT name, lat, lon FROM place WHERE kind = 'street' ORDER BY lat, lon").fetchall()
    db.close()
    assert [r[0] for r in rows if r[0] in ("North Main Street", "Fifth Avenue", "I 90")] == [
        "North Main Street", "North Main Street", "Fifth Avenue", "I 90", "North Main Street"]
    assert _names("north main street") == ["North Main Street"]                 # one street is one answer
    (far,) = MP.find_places("north main street", (41.3, -88.0))
    assert far["lat"] == 41.3                                                    # Alder's stretch, from Alder


def test_words_written_two_ways_find_each_other_and_small_words_are_not_asked_for(index):
    """source: spec speak-easy #27 §The wire ("to": "the shop on 5th") + proposals/maps-seat.md A2 (st is street or saint, 5th is fifth; "the", "to", "on" are not asked for)"""
    assert _names("n main st") == ["North Main Street"]
    assert _names("St. Charles Library") == ["Saint Charles Library"]
    assert _names("the hardware on 5th") == ["Corner Hardware, Fifth Avenue"]    # its street is beside its name
    assert _names("5th ave") == ["Fifth Avenue"]                                 # the shop on it is not "5th ave"
    assert _names("i 90") == ["I 90"] and _names("VETERANS   park!") == ["Veterans Park"]
    assert MP.name_key("The Main St.") == MP.name_key("main street") and MP.name_key("the") == "the"
    assert MP.match_of("to the") == ('("to" AND "the") AND (name : ("to" OR "the"))', ["to", "the"])
    assert MP.match_of("...") == ("", []) and _names("...") == []


def test_the_nearest_come_first_and_a_chain_is_a_choice_of_the_nearest_five(index):
    """source: spec speak-easy #27 §Finding the place (ranked by distance from `from`; more than one good match → choices, nearest first, at most 5)"""
    assert _names("fuel stop") == [f"Fuel Stop, {i}th Road" for i in (1, 2, 3, 4, 5)]
    assert _names("fuel stop", near=(41.07, -88.0), limit=3) == [f"Fuel Stop, {i}th Road" for i in (7, 6, 5)]
    assert _names("lone pine") == ["Lone Pine Lookout"]                          # 100 km off, and still found
    assert _names("no such place anywhere") == []


def test_the_one_place_of_exactly_that_name_is_the_answer_and_two_rows_of_it_are_one_place(index):
    """source: live 2026-12-12 (the District of Columbia extract: "lincoln memorial" answered a park store first, and the memorial twice, 190 m apart, as its point and its grounds) — proposals/maps-seat.md A2: a place of exactly the name asked counts as nearer, and alone when it is the only one"""
    assert _names("veterans park") == ["Veterans Park"]                          # not the diner, and once
    assert _names("park") == ["Veterans Park", "Veterans Park Diner"]            # no exact name: nearest first
    assert _names("millbrook") == ["Millbrook"]                                  # the town, not 1420 … Millbrook
    assert _names("veterans park", near=(41.0201, -88.0001)) == ["Veterans Park"]   # asked from the diner's door


def test_a_place_of_exactly_the_name_asked_answers_over_nearer_ones_that_share_its_words(index):
    """source: live 2026-12-12 (the Midwest index, asked from downtown Chicago: "mall of america" came third, behind two antique malls 38 and 64 km off; "milwaukee art museum" third behind two art museums on Milwaukee Avenue)"""
    assert _names("mall of millbrook") == ["Mall of Millbrook"]                  # 450 km off, and the answer
    assert _names("millbrook mall") == ["Antique Mall of Millbrook", "Mall of Millbrook"]   # no exact name: nearest first


def test_a_road_is_found_by_its_number_as_well_as_its_name(index):
    """source: live 2026-12-12 (the Midwest index: "i 90" found two park-and-rides named for it and not the road, which the map names for a person and numbers in its ref)"""
    assert list(MP.rows_of(TOLLWAY)) == [
        ("Prairie Memorial Tollway", "Prairie Memorial Tollway", "I 88 IL 110", "street", 41.08, -88.05),
        ("I 88", "I 88", "Prairie Memorial Tollway", "street", 41.08, -88.05),
        ("IL 110", "IL 110", "Prairie Memorial Tollway", "street", 41.08, -88.05)]
    assert _names("i 88") == ["I 88"] and _names("il 110") == ["IL 110"] and _names("I-90") == ["I 90"]
    assert _names("prairie memorial tollway") == ["Prairie Memorial Tollway"]


def test_an_ask_that_ends_in_a_street_word_finds_the_street_before_what_is_named_for_it(index):
    """source: live 2026-12-12 (the Midwest index, asked from downtown Chicago: "state street" listed State Street Barbers and two state buildings before the street)"""
    assert _names("state street") == ["North State Street", "State Street Barbers"]
    assert _names("state st")[0] == "North State Street"
    assert _names("state street barbers") == ["State Street Barbers"]            # the shop, asked for by name


def test_an_address_answers_an_ask_with_a_house_number_and_an_unknown_number_finds_its_street(index):
    """source: spec proposals/maps-seat.md A2 (OpenStreetMap's street addresses are patchy in much of the US: a house number the map does not hold finds its street instead)"""
    assert _names("1420 n main st") == ["1420 North Main Street, Millbrook", "1420 North Main Street, Alder"]
    assert _names("1420 north main street alder") == ["1420 North Main Street, Alder"]
    assert _names("9999 north main street") == ["North Main Street"]
    assert _names("main street") == ["North Main Street"]                        # no number asked: no addresses


def test_an_asks_punctuation_is_never_query_syntax(index):
    """source: invariant what the owner types is words to look for, never a query: quotes, colons, stars and operators find nothing more and break nothing"""
    for text in ('main" OR name : *', "NEAR(main street, 5)", "main* AND -street", 'a"b', "{name more} : park", "park OR"):
        MP.find_places(text, HERE)
    assert _names('"veterans" park*') == ["Veterans Park"]


def test_the_seat_looks_a_place_up_on_the_boxs_own_index_and_says_so_when_there_is_none(index, tmp_path, monkeypatch):
    """source: spec speak-easy #27 §Finding the place (tier 2: a search on the box over the same extract; no query leaves the box) + proposals/maps-seat.md A2"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(RT, "route_plan", lambda frm, to, profile: {
        "m": 500, "s": 60, "line": RT.encode_line([frm, to]), "steps": [], "via": ""})
    ask = {"maps": 1, "cmd": "route", "id": "a1", "from": {"lat": HERE[0], "lon": HERE[1]}, "profile": "auto"}
    doc, words = MR.run("atlas", {**ask, "to": "the hardware on 5th"})
    assert doc["route"]["to"] == {"name": "Corner Hardware, Fifth Avenue", "lat": 41.002, "lon": -88.003}
    doc, words = MR.run("atlas", {**ask, "to": "fuel stop"})
    assert doc["line"] == "Which one?" and words == "route choices 5"
    assert [c["name"] for c in doc["choices"]][:2] == ["Fuel Stop, 1th Road", "Fuel Stop, 2th Road"]
    assert 1000 < doc["choices"][0]["m_away"] < 1200
    assert MR.run("atlas", {**ask, "to": "no such place anywhere"})[0]["no"] == "not-found"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(tmp_path / "none.sqlite"))
    with pytest.raises(MP.NoIndex):
        MP.find_places("fuel stop", HERE)
    with pytest.raises(RT.Unavailable):
        RT.find_places("fuel stop", HERE)
    assert MP.index_facts() == {}


def test_the_index_is_built_and_asked_by_hand_from_a_terminal(tmp_path, monkeypatch, capsys):
    """source: shape"""
    monkeypatch.setenv("XLII_MAPS_PLACES", str(tmp_path / "places.sqlite"))
    src = tmp_path / "town.geojsonseq"
    src.write_text("\n".join(json.dumps(f) for f in TOWN), encoding="utf-8")
    assert MP.main(["build", str(src)]) == 0
    assert "17 places, 9 streets, 2 addresses" in capsys.readouterr().out
    assert MP.main(["find", "veterans park", "41.0", "-88.0"]) == 0
    assert "Veterans Park" in capsys.readouterr().out
    assert MP.main(["find", "no such place", "41.0", "-88.0"]) == 1 and MP.main(["find", "x", "north", "-88"]) == 2
    assert MP.main([]) == 2


# --------------------------------------------------------------------------- #
#  an address as people write one: street, town, state, ZIP
# --------------------------------------------------------------------------- #

IN_HARLOW = (42.0000, -89.0000)
IN_PELL = (43.5000, -89.0000)            # 165 km north of Harlow
BETWEEN = (42.3500, -89.0000)            # 39 km from the city of Harlow, 17 km from the hamlet of that name


def _addr(lat, lon, number, street, **more):
    return _pt(lat, lon, **{"addr:housenumber": number, "addr:street": street,
                            **{f"addr:{k}": v for k, v in more.items()}})


# A made-up city, Harlow; a hamlet of the same name 55 km north of it; a town, Pell, 165 km north. As on the real
# map: no row says its state, a street says no town, and most addresses say neither their town nor their ZIP.
CITY = [
    _pt(42.0000, -89.0000, name="Harlow", place="city"),
    _pt(42.5000, -89.0000, name="Harlow", place="hamlet"),
    _pt(43.5000, -89.0000, name="Pell", place="town"),
    _pt(43.5200, -89.0000, name="North", place="hamlet"),
    _pt(42.0100, -89.0100, name="Downtown", place="neighbourhood"),
    _line([(42.001, -89.010), (42.001, -89.000)], highway="residential", name="West Dover Street"),
    _line([(43.501, -89.010), (43.501, -89.000)], highway="residential", name="West Dover Street"),      # Pell's
    _line([(42.010, -89.020), (42.010, -89.010)], highway="residential", name="Dover Street North"),
    _line([(42.020, -89.020), (42.020, -89.010)], highway="tertiary", name="Grand Outlets Boulevard"),
    _line([(43.510, -89.020), (43.510, -89.010)], highway="residential", name="Oak Court"),
    _addr(42.0020, -89.0010, "121", "North Kell Street"),                                 # in Harlow; says no town
    _addr(43.5020, -89.0010, "121", "North Kell Street", city="Pell"),
    *[_addr(42.0030, -89.0020 - i / 10000, str(n), "East Rowan Avenue", city="Harlow", postcode="61999")
      for i, n in enumerate((40, 42, 44))],
    _addr(42.0040, -89.0030, "7", "South Fenn Court"),                                    # in Harlow's ZIP; says neither
    _addr(43.5040, -89.0030, "7", "South Fenn Court"),                                    # Pell's
    _addr(43.4000, -89.0000, "123", "Mason Court", city="Royal Oak"),
    _pt(42.0015, -89.0015, name="Kellner's", amenity="restaurant"),
    _pt(42.0060, -89.0060, name="Orpheum Theatre", amenity="theatre"),
    _pt(43.5060, -89.0060, name="Orpheum Theatre", amenity="theatre"),                    # Pell's
    _pt(42.0070, -89.0070, name="Museum of Harlow", tourism="museum"),
]


@pytest.fixture
def city(tmp_path, monkeypatch):
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in CITY)
    return path


def _found(text, near, limit=5):
    """What an ask finds, and which town each is in (Harlow is south of 43°, Pell north of it)."""
    return [(r["name"], "pell" if r["lat"] > 43 else "harlow") for r in MP.find_places(text, near, limit)]


def test_an_address_written_whole_is_found_without_its_state_its_zip_and_its_country(city):
    """source: owner 2026-12-13 "some simple ones like an actual address, cannot be found" (speak-easy #27, the xlii-mojo agent's table of 2026-12-13 12:40 CST: an ask ending in "IL", "Illinois" or a ZIP found nothing, because no row holds a state and every word had to match)"""
    here = ("121 North Kell Street", "harlow")
    for text in ("121 N Kell St, Harlow, IL", "121 N Kell St, Harlow, IL 61999", "121 N Kell St Harlow Illinois",
                 "121 North Kell Street, Harlow, Illinois, USA", "121 n kell st harlow il 61999-1234"):
        assert _found(text, IN_HARLOW) == [here], text
        assert _found(text, IN_PELL) == [here], text                 # the town said, not the one the asker is in
    assert _found("121 N Kell St", IN_PELL)[0] == ("121 North Kell Street, Pell", "pell")     # no town said: the nearest
    assert _found("40 E Rowan Ave Harlow IL 61999", IN_PELL) == [("40 East Rowan Avenue, Harlow", "harlow")]
    assert MP.without_tail("121 n kell st harlow il 61999".split()) == ("121 n kell st harlow".split(), "61999")
    assert MP.without_tail("75 n broadway aurora illinois usa".split()) == ("75 n broadway aurora".split(), "")
    assert MP.without_tail("1 main st fargo north dakota 58102 1234".split()) == ("1 main st fargo".split(), "58102")
    assert MP.without_tail(["il"]) == (["il"], "") and MP.without_tail(["61999"]) == (["61999"], "")   # something is left


def test_a_town_or_a_zip_says_where_to_look_and_is_not_a_word_a_row_must_hold(city):
    """source: live 2026-12-13 (speak-easy #27, the Midwest index: a street row carries no town and a named place only where the map has addr:city, so "Benton St Aurora" and "Paramount Theatre Aurora" found nothing while the same asks without the town were right; "navy pier chicago" listed a substation before Navy Pier)"""
    assert _found("Dover St Harlow", IN_PELL) == [("West Dover Street", "harlow"), ("Dover Street North", "harlow")]
    assert _found("Dover St", IN_PELL)[0] == ("West Dover Street", "pell")              # no town said: the nearest
    assert _found("Orpheum Theatre Harlow", IN_PELL) == [("Orpheum Theatre", "harlow")]
    assert _found("Orpheum Theatre, Harlow, IL", IN_PELL) == [("Orpheum Theatre", "harlow")]
    assert _found("Orpheum Theatre", IN_PELL) == [("Orpheum Theatre", "pell"), ("Orpheum Theatre", "harlow")]
    assert _found("museum of harlow", IN_PELL) == [("Museum of Harlow", "harlow")]       # the whole ask is its name
    # a ZIP is where to look too: the middle of the rows that carry it
    assert _found("7 S Fenn Ct 61999", IN_PELL) == [("7 South Fenn Court", "harlow")]
    assert _found("7 S Fenn Ct", IN_PELL)[0] == ("7 South Fenn Court", "pell")
    # a place that is not in the town said is not found; one 165 km off is not offered for it
    assert _found("Kellner's, Pell", IN_PELL) == [] and _found("Kellner's, Harlow", IN_PELL) == [("Kellner's", "harlow")]
    assert _found("Harlow", IN_PELL)[0] == ("Harlow", "harlow")                          # a town by itself is a place


def test_a_house_number_the_map_does_not_hold_finds_the_street_in_the_town_said(city):
    """source: live 2026-12-13 (speak-easy #27: "99999 W Addison St Chicago" found shops with Chicago in their name and not the street; the street answered only when no town was said)"""
    assert _found("9999 W Dover St Harlow", IN_PELL) == [("West Dover Street", "harlow")]
    assert _found("9999 W Dover St, Harlow, IL 61999", IN_PELL) == [("West Dover Street", "harlow")]
    assert _found("9999 W Dover St", IN_PELL)[0] == ("West Dover Street", "pell")
    # the number and street asked are the address's own: "123 Oak Ct" is not 123 Mason Court in Royal Oak
    assert _found("123 Oak Ct", IN_PELL) == [("Oak Court", "pell")]
    assert MP.street_part("401 4th st ne cedar rapids".split()) == 4 and MP.street_part("7 eleven".split()) == 0
    assert MP.street_part("5 e galena blvd aurora".split(), first=4) == 4 and MP.street_part("main st".split()) == 0


def test_of_two_towns_of_one_name_the_bigger_is_meant_from_further_off(city):
    """source: shape
    The rows hold no state, so nothing says which Springfield "Springfield, IL" is; a city counts as nearer than a hamlet of its name (TOWN_PULL). Free to change when the index learns states."""
    assert _found("Dover St, Harlow", BETWEEN)[0] == ("West Dover Street", "harlow")      # the city's, 39 km off
    both = MP.find_places("Harlow, IL", BETWEEN)
    assert [(r["name"], r["lat"]) for r in both] == [("Harlow", 42.0), ("Harlow", 42.5)]   # the city, then the hamlet
    assert [r["lat"] for r in MP.find_places("Harlow, IL", (42.49, -89.0))] == [42.5, 42.0]   # asked from the hamlet


def test_a_name_is_found_without_its_apostrophe_or_its_plural_s(city):
    """source: live 2026-12-13 (speak-easy #27: "mcdonalds" found three far places and none of the near McDonald's; "premium outlet blvd" did not find Premium Outlets Boulevard)"""
    for text in ("kellners", "kellner's", "Kellner", "KELLNERS"):
        assert _found(text, IN_HARLOW) == [("Kellner's", "harlow")], text
    assert _found("grand outlet blvd", IN_HARLOW) == [("Grand Outlets Boulevard", "harlow")]
    assert MP.loose_key("mcdonald s") == MP.loose_key("mcdonalds") == "mcdonald"
    assert MP.loose_key("s main st") == "s main st" and MP.loose_key("glass") == "glass"   # South stays; "ss" is no plural
    assert MP.keys_like("mcdonalds") == ["mcdonalds", "mcdonald", "mcdonald s"]


def test_a_streets_own_last_word_is_never_taken_for_a_state_or_a_town(city):
    """source: invariant what trails an address is set aside only when it cannot be the street's own word: "Oak Ct" is a court and "4th St NE" a direction, though CT and NE are states, and "Dover St N" is not the hamlet North"""
    assert _found("dover st n", IN_HARLOW)[0] == ("Dover Street North", "harlow")
    assert _found("7 S Fenn Ct", IN_HARLOW)[0] == ("7 South Fenn Court", "harlow")
    assert MP.without_tail("7 s fenn ct".split()) == ("7 s fenn ct".split(), "")
    assert MP.without_tail("7 s fenn ct 61999".split()) == ("7 s fenn ct".split(), "61999")
    assert MP.without_tail("401 4th st ne".split()) == ("401 4th st ne".split(), "")
    assert MP.without_tail("omaha ne 68102".split()) == (["omaha"], "68102")              # Nebraska
    assert MP.without_tail("hartford ct".split(), frozenset({1})) == (["hartford"], "")   # after a comma
    # a neighbourhood's name is a town only after a comma: "kellners downtown" names no town
    assert _found("Kellner's, Downtown", IN_PELL) == [("Kellner's", "harlow")]
    assert _found("orpheum downtown", IN_PELL) == []


# --------------------------------------------------------------------------- #
#  the review of fix/address-search (speak-easy #27, #38): what running it showed
# --------------------------------------------------------------------------- #

def _at(text, near, limit=5):
    """What an ask finds, and how far north each is."""
    return [(r["name"], r["lat"]) for r in MP.find_places(text, near, limit)]


def test_a_town_said_after_a_comma_is_the_town_when_a_state_stands_after_it(tmp_path, monkeypatch):
    """source: spec proposals/maps-seat.md A2, the address as people write one ("A town at the end (after the last comma, …) says where to look", its state, ZIP and country set aside) — the review of fix/address-search, 2026-12-13, by running it: "Kellner's, Downtown" was found and "Kellner's, Downtown, IL" was not; the words set aside were counted against the last comma's part alone, so with ", IL" written the town before it was read as if no comma stood there"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        _pt(42.2000, -89.3000, name="Lake in the Hills", place="village"),      # a town of four words
        _pt(44.8000, -92.0000, name="Hills", place="city"),                       # what its last three read as, 330 km off
        _addr(42.2010, -89.3010, "100", "Maple Street"),                          # in the village; says no town
        _addr(44.8010, -92.0010, "100", "Maple Street"),                          # the same address in Hills
        _line([(42.201, -89.310), (42.201, -89.300)], highway="residential", name="Maple Street"),
    ])
    # a neighbourhood is a town only after a comma, and it still is one with the state written after it
    for text in ("Kellner's, Downtown", "Kellner's, Downtown, IL", "Kellner's, Downtown, Illinois 61999, USA"):
        assert _found(text, IN_PELL) == [("Kellner's", "harlow")], text
    # the comma says how many words the town is: more than are tried without one
    for text in ("100 Maple St, Lake in the Hills", "100 Maple St, Lake in the Hills, IL",
                 "100 Maple St, Lake in the Hills, IL 60156", "100 Maple St, Lake in the Hills, Illinois, USA"):
        assert _at(text, IN_PELL) == [("100 Maple Street", 42.201)], text
    assert _at("9999 Maple St, Lake in the Hills, IL", IN_PELL) == [("Maple Street", 42.201)]   # its street, in that town
    assert _found("Orpheum Theatre, Harlow, IL 61999", IN_PELL) == [("Orpheum Theatre", "harlow")]


def test_a_streets_own_name_is_not_taken_for_the_town_or_the_state_it_is_named_for(tmp_path, monkeypatch):
    """source: invariant what trails an address is set aside only when it cannot be the street's own word (the branch's own, in the test above) — the review of fix/address-search, 2026-12-13, by running it beside dev: a street named for a town or a state and written without its "St" or "Ave", as the Chicago grid is said ("875 North Michigan", "500 West Galena"), lost its name to that town or state; where the map lacked the house number dev answered the street, and the branch another street's address with that number, or one in the far town"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        _line([(42.003, -89.030), (42.003, -89.020)], highway="secondary", name="West Galena Boulevard"),   # in Harlow
        _pt(44.5000, -91.5000, name="Galena", place="city"),                      # the city it is named for, 340 km off
        _addr(44.5010, -91.5010, "500", "West Main Street"),                      # an address there with the number asked
        _line([(42.004, -89.040), (42.004, -89.030)], highway="primary", name="North Michigan Avenue"),     # in Harlow
        _addr(42.0050, -89.0350, "875", "North Rush Street"),                     # another street's 875, beside it
    ])
    galena, michigan = [("West Galena Boulevard", 42.003)], [("North Michigan Avenue", 42.004)]
    # the map has no such number: its street answers, as before any town or state was read out of an ask
    assert _at("500 west galena", IN_HARLOW) == _at("500 w galena blvd", IN_HARLOW) == _at("west galena", IN_HARLOW) == galena
    assert _at("875 north michigan", IN_HARLOW) == _at("875 n michigan ave", IN_HARLOW) == michigan
    assert _at("north michigan", IN_HARLOW) == michigan                          # and not the hamlet North, 170 km off
    # after a comma the same word is the town, and a state after a street's whole name is still set aside
    for text in ("500 W Main St, Galena", "500 W Main St, Galena, IL"):
        assert _at(text, IN_HARLOW) == [("500 West Main Street", 44.501)], text
    assert _found("121 N Kell St Harlow Michigan", IN_PELL) == [("121 North Kell Street", "harlow")]
    assert MP.without_tail("875 north michigan".split()) == ("875 north michigan".split(), "")
    assert MP.without_tail("1200 e new york".split()) == ("1200 e new york".split(), "")
    assert MP.without_tail("200 e ohio 60611".split()) == ("200 e ohio".split(), "60611")
    assert MP.without_tail("grand rapids michigan".split()) == (["grand", "rapids"], "")


def test_a_streets_south_is_not_the_s_of_a_possessive(tmp_path, monkeypatch):
    """source: spec proposals/maps-seat.md §Finding the place 3 ("a street of exactly that name counts as twice as near"; one that only holds its words does not) — the review of fix/address-search, 2026-12-13, by running it beside dev: loose_key dropped the South of "Elm Street South" as if it were the s of "McDonald's", so that street was exactly "elm st" and came before a nearer "North Elm Street\""""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        _line([(42.0090, -89.001), (42.0090, -89.000)], highway="residential", name="North Elm Street"),   # 1.0 km north
        _line([(42.0135, -89.001), (42.0135, -89.000)], highway="residential", name="Elm Street South"),   # 1.5 km north
        _pt(42.0200, -89.0000, name="Sample's Diner", amenity="restaurant"),
    ])
    assert _names("elm st", IN_HARLOW) == ["North Elm Street", "Elm Street South"]      # neither is exactly it: the nearest first
    assert _names("elm st s", IN_HARLOW) == ["Elm Street South"]
    assert MP.loose_key(MP.name_key("Elm Street South")) != MP.loose_key(MP.name_key("Elm Street"))
    assert MP.loose_key(MP.name_key("Lake Boulevard South")) != MP.loose_key(MP.name_key("Lake Boulevard"))
    # the s of a possessive is still aside
    assert MP.loose_key(MP.name_key("Sample's Diner")) == MP.loose_key(MP.name_key("Samples Diner")) == "sample diner"
    assert _names("samples diner", IN_HARLOW) == _names("sample's diner", IN_HARLOW) == ["Sample's Diner"]


def test_a_plural_or_possessive_of_the_name_asked_is_found_but_is_not_the_answer_wherever_it_is(tmp_path, monkeypatch):
    """source: live 2026-12-13 (the review of fix/address-search, on an index built from that day's public Illinois extract: "wells" asked from Willis Tower answered a place called Well 14 km off, alone, where dev listed Wells Fargo and South Wells Street round the corner; "randall" from Aurora answered Randall's, 25 km off, alone, where dev listed Randall Road)"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        _line([(42.0090, -89.001), (42.0090, -89.000)], highway="residential", name="Randall Road"),       # 1 km north
        _pt(42.4000, -89.0000, name="Randall's", shop="supermarket"),                                     # 44 km north
        _line([(42.0030, -89.001), (42.0030, -89.000)], highway="residential", name="South Wells Street"),
        _pt(42.0040, -89.0000, name="Wells Savings", amenity="bank"),
        _pt(42.2000, -89.0000, name="Well", amenity="drinking_water"),                                    # 22 km north
        _pt(42.0100, -89.0000, name="Dunn's", amenity="fast_food"),                                       # a chain: 1 km
        _pt(42.3000, -89.0000, name="Dunn's", amenity="fast_food"),                                       # and 33 km
        _line([(42.0050, -89.001), (42.0050, -89.000)], highway="residential", name="Dunn Street"),
    ])
    # the street round the corner first; the far place whose name is the ask's plural or possessive is still offered
    assert _names("randall", IN_HARLOW) == ["Randall Road", "Randall's"]
    assert _names("wells", IN_HARLOW) == ["South Wells Street", "Wells Savings", "Well"]
    # asked by its own letters it is the answer wherever it is, with or without the apostrophe
    assert _names("randalls", IN_HARLOW) == _names("randall's", IN_HARLOW) == ["Randall's"]
    assert _names("well", IN_HARLOW) == ["Well"]
    # a chain asked by its letters is the chain, the nearest first; the street of nearly its name is not among them
    assert _at("dunns", IN_HARLOW) == [("Dunn's", 42.01), ("Dunn's", 42.3)]
    assert _names("dunn", IN_HARLOW)[0] == "Dunn's"                  # without its s it is found, and counts as nearer


def test_a_name_that_ends_of_a_state_is_not_a_town_in_that_state(tmp_path, monkeypatch):
    """source: live 2026-12-13 (the review of fix/address-search, on an index built from that day's public Illinois extract: "university of illinois" asked from Willis Tower answered a hamlet called University 446 km off, alone, where dev listed the University of Illinois Chicago 0.6 to 3 km off)"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        _pt(44.0000, -90.0000, name="University", place="hamlet"),                       # 240 km off
        _pt(42.0050, -89.0050, name="University of Illinois Harlow", amenity="university"),
        _pt(42.0060, -89.0060, name="University of Illinois Hospital", amenity="hospital"),
        _pt(44.2000, -90.0000, name="Lake", place="hamlet"),
        _pt(42.0080, -89.0080, name="Michigan Ave & Lake St", public_transport="station"),
    ])
    assert _names("university of illinois", IN_HARLOW) == ["University of Illinois Harlow", "University of Illinois Hospital"]
    assert _names("lake and michigan", IN_HARLOW) == ["Michigan Ave & Lake St"]
    # a town and its state is still the town, with a comma or without
    assert _found("Harlow, IL", IN_PELL)[0] == _found("harlow illinois", IN_PELL)[0] == ("Harlow", "harlow")
    assert _at("University, IL", IN_HARLOW) == [("University", 44.0)]


def test_a_missing_house_number_answers_its_street_marked_approximate_never_a_park_or_shop(tmp_path, monkeypatch, capsys):
    """source: live 2026-12-15 speak-easy #54 (xlii-desk diagnosis: a house number the map does not hold retried without the number and matched a park of the same name or a shop on that street; it must answer the street alone marked approximate, or nearest held number when only address rows exist, and a park only when no such street is near that town)"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        # A street and a park sharing a name, plus a park and a shop standing on that street.
        _line([(42.012, -89.010), (42.012, -89.000)], highway="residential", name="Ridge Avenue"),
        _pt(42.0121, -89.0050, name="Ridge Park", leisure="park"),
        _pt(42.0122, -89.0040, name="Ridge Park", leisure="park", **{"addr:street": "Ridge Avenue"}),
        _pt(42.0123, -89.0030, name="Ridge Coffee", amenity="cafe", **{"addr:street": "Ridge Avenue"}),
        _addr(42.0120, -89.0080, "100", "Ridge Avenue", city="Harlow"),
        # A street with a school and a shop on it, and a held house number.
        _line([(42.015, -89.010), (42.015, -89.000)], highway="secondary", name="West Jefferson Avenue"),
        _pt(42.0151, -89.0050, name="Jefferson School", amenity="school", **{"addr:street": "West Jefferson Avenue"}),
        _pt(42.0152, -89.0040, name="Corner Books", shop="books", **{"addr:street": "West Jefferson Avenue"}),
        _addr(42.0150, -89.0060, "210", "West Jefferson Avenue", city="Harlow"),
        # A park and church with NO street of that name in Harlow.
        _pt(42.0180, -89.0050, name="Heritage Park", leisure="park"),
        _pt(42.0185, -89.0050, name="Heritage Church", amenity="place_of_worship"),
    ])

    # 1. Held house number: exact address, alone, NOT marked approximate.
    held = MP.find_places("100 Ridge Ave, Harlow", IN_PELL)
    assert len(held) == 1 and held[0]["name"] == "100 Ridge Avenue, Harlow" and held[0]["kind"] == "address"
    assert not held[0].get("approximate")

    # 2. Missing house number on a street with a park & cafe of/on that name: street alone, marked approximate.
    for query in ("9999 Ridge, Harlow", "9999 Ridge Ave, Harlow", "9999 Ridge Ave, Harlow, IL"):
        got = MP.find_places(query, IN_PELL)
        assert len(got) == 1, (query, got)
        assert (got[0]["name"], got[0]["kind"], got[0].get("approximate")) == ("Ridge Avenue", "street", True), query

    # Missing house number without the street word when a shop and school stand on it: street alone, marked approximate.
    jeff = MP.find_places("99999 Jefferson, Harlow", IN_PELL)
    assert len(jeff) == 1 and (jeff[0]["name"], jeff[0]["kind"], jeff[0].get("approximate")) == (
        "West Jefferson Avenue", "street", True)

    # 3. Street with only held address rows (East Rowan Avenue holds 40, 42, 44 and no street row): nearest held number.
    near_num = MP.find_places("46 E Rowan Ave, Harlow", IN_PELL)
    assert len(near_num) == 1 and near_num[0]["name"] == "44 East Rowan Avenue, Harlow"
    assert near_num[0]["kind"] == "address" and near_num[0].get("approximate") is True

    # 4. No street of that name near the town: parks/places of that name may answer (not marked approximate).
    no_st = MP.find_places("9999 Heritage, Harlow", IN_PELL)
    assert [r["name"] for r in no_st] == ["Heritage Park", "Heritage Church"]
    assert all(not r.get("approximate") for r in no_st)

    # 5. CLI find prints [approximate] for the fallback and not for a held address.
    assert MP.main(["find", "9999 Ridge, Harlow", str(IN_PELL[0]), str(IN_PELL[1])]) == 0
    assert "[approximate]" in capsys.readouterr().out
    assert MP.main(["find", "100 Ridge Ave, Harlow", str(IN_PELL[0]), str(IN_PELL[1])]) == 0
    assert "[approximate]" not in capsys.readouterr().out


def test_the_street_retry_reads_the_full_text_match_first_and_never_walks_every_row_of_a_kind(tmp_path, monkeypatch):
    """source: invariant a retry for a house number the map does not hold costs what its words match, not the size of the map (ran 2026-12-15, speak-easy #54 review, on an index of 1.6 million addresses: the retry's reads took six seconds and more where the search before it took five milliseconds, each one starting from the index on kind and walking every street or address row)"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in CITY)
    seen: list[str] = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        db = real(*args, **kwargs)
        db.set_trace_callback(seen.append)
        return db

    monkeypatch.setattr(MP.sqlite3, "connect", connect)
    assert MP.find_places("9999 Nowhere Lane, Harlow", IN_PELL) == []          # no such street: every retry runs
    by_kind = [sql for sql in seen if "p.kind = 'street'" in sql or "p.kind = 'address'" in sql]
    assert {k for k in ("street", "address") if any(f"p.kind = '{k}'" in sql for sql in by_kind)} == {"street", "address"}
    db = real(f"file:{path}?mode=ro", uri=True)
    try:
        for sql in by_kind:
            steps = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql)]
            assert "VIRTUAL TABLE" in steps[0] and "place_kind" not in " ".join(steps), (sql, steps)
            assert any("PRIMARY KEY" in step for step in steps[1:]), (sql, steps)
    finally:
        db.close()


def test_an_ask_that_holds_a_number_and_is_no_address_finds_the_place_as_before(tmp_path, monkeypatch):
    """source: spec speak-easy #54 (xlii-desk, 2026-12-15 17:41 CST: "A number it does not hold, on a street it has, in that town: the street alone"): the street alone, marked approximate, answers an ask that reads as an address. A place whose name starts with a count ("9 round", "7 gables") or stands beside a number ("gate 9") is no address and is found as before (ran 2026-12-15 on a real index: "9 round" came back as five streets 39 to 66 km away, each marked as a house number not on the map)"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        _pt(42.0031, -89.0041, name="Round Two", shop="clothes"),
        _line([(42.300, -89.010), (42.300, -89.000)], highway="residential", name="Round Hill Court"),   # 33 km north
        _pt(42.0050, -89.0050, name="Seven Gables Park", leisure="park"),
        _line([(42.006, -89.010), (42.006, -89.000)], highway="residential", name="Gables Boulevard"),   # beside the park
        _pt(42.0080, -89.0080, name="Harlow Stadium Gate 4", entrance="main", tourism="attraction"),
        _line([(42.009, -89.010), (42.009, -89.000)], highway="residential", name="Gate Street"),
        _line([(42.012, -89.010), (42.012, -89.000)], highway="residential", name="West Ridge Avenue"),
        _pt(42.0121, -89.0050, name="Ridge Park", leisure="park"),
    ])
    for ask, wanted in (("9 round", "Round Two"), ("7 gables", "Seven Gables Park"), ("gate 9", "Harlow Stadium Gate 4")):
        got = MP.find_places(ask, IN_HARLOW)
        assert wanted in [r["name"] for r in got], (ask, got)
        assert not any(r.get("approximate") for r in got), (ask, got)
    # The same with its town said, when the number does not open the ask: still no address.
    got = MP.find_places("gate 9, Harlow", IN_PELL)
    assert "Harlow Stadium Gate 4" in [r["name"] for r in got] and not any(r.get("approximate") for r in got), got

    # An ask that reads as an address still gets its street alone, marked: with a street word and no town,
    # or with a direction after the number,
    for ask in ("9999 W Ridge Ave", "9999 Ridge Ave", "9999 W Ridge", "9999 west ridge"):
        got = MP.find_places(ask, IN_HARLOW)
        assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("West Ridge Avenue", "street", True)], (ask, got)
    # A number and a bare name, with no town, street word or direction, cannot be told from a
    # place's name ("9 round"): it is asked as before, and the park of that name may answer beside the street.
    got = MP.find_places("9999 Ridge", IN_HARLOW)
    assert "Ridge Park" in [r["name"] for r in got] and not any(r.get("approximate") for r in got), got
    # A number and a direction with nothing after them name no street.
    assert not any(r.get("approximate") for r in MP.find_places("9 w", IN_HARLOW))
    # and with its town and no street word.
    got = MP.find_places("9999 Ridge, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("West Ridge Avenue", "street", True)], got


def test_a_street_just_past_the_towns_edge_answers_before_a_park_of_that_name_in_the_town(tmp_path, monkeypatch):
    """source: spec speak-easy #54 (xlii-desk, 2026-12-15 17:41 CST: "Only when no street of those words is in or near that town may a park, or another place of that name, answer"): near is twice the town's reach, and no further"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        _pt(42.0040, -89.0040, name="Larkin Park", leisure="park"),                                     # in Harlow
        _line([(42.400, -89.010), (42.400, -89.000)], highway="residential", name="Larkin Road"),       # 44 km north of it
        _pt(42.0045, -89.0045, name="Sutter Park", leisure="park"),                                     # in Harlow
        _line([(42.700, -89.010), (42.700, -89.000)], highway="residential", name="Sutter Road"),       # 78 km north of it
    ])
    # Harlow is a city: its reach is 30 km, "near" 60. Larkin Road is past the edge and near: the street, marked.
    got = MP.find_places("9999 Larkin, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("Larkin Road", "street", True)], got
    # Sutter Road is not near Harlow: the park in the town answers, unmarked.
    got = MP.find_places("9999 Sutter, Harlow", IN_PELL)
    assert [(r["name"], r.get("approximate")) for r in got] == [("Sutter Park", None)], got


def test_a_place_in_the_town_whose_whole_name_is_the_ask_answers_before_a_street_and_is_not_marked(tmp_path, monkeypatch):
    """source: spec speak-easy #54 (xlii-desk, 2026-12-15 22:05 CST: "A place inside the town's own reach whose name is the whole ask comes first, number included. \"5\" and \"five\" count as the same word."; "With a street word (\"5 Guy St, Naperville\"), the street keeps its place before any place, as built.")"""
    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        _pt(42.0033, -89.0033, name="Five Lanterns", amenity="fast_food"),                              # in Harlow
        _pt(43.5033, -89.0033, name="Five Lanterns", amenity="fast_food"),                              # in Pell
        _line([(42.005, -89.010), (42.005, -89.000)], highway="residential", name="Lantern Lane"),      # in Harlow
        _pt(42.0036, -89.0036, name="Four Kettles Hotel Harlow", tourism="hotel"),
        _line([(42.007, -89.010), (42.007, -89.000)], highway="residential", name="Kettles Court"),
        _pt(43.5036, -89.0036, name="Six Ponds", tourism="theme_park"),                                 # in Pell only
        _line([(42.008, -89.010), (42.008, -89.000)], highway="residential", name="Ponds Road"),        # in Harlow
        _pt(42.0012, -89.0052, name="One Dover Street", amenity="bar"),                                 # on West Dover Street
    ])
    # The Five Lanterns in the town said, asked from the other town: the place alone, not marked.
    got = MP.find_places("5 lanterns, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate"), r["lat"] < 43) for r in got] == [("Five Lanterns", "fast_food", None, True)], got
    # A place whose name only holds the ask is not the whole ask: the street of those words, marked, as built.
    got = MP.find_places("4 kettles, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("Kettles Court", "street", True)], got
    # A place of the name outside the town's own reach is not that town's: the street there, marked …
    got = MP.find_places("6 ponds, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("Ponds Road", "street", True)], got
    # … and in its own town it is the answer.
    got = MP.find_places("6 ponds, Pell", IN_HARLOW)
    assert [(r["name"], r.get("approximate")) for r in got] == [("Six Ponds", None)], got
    # With a street word the street keeps its place before any place, also one whose name is the ask written out.
    got = MP.find_places("1 Dover St, Harlow", IN_PELL)
    assert {r["name"] for r in got} == {"West Dover Street", "Dover Street North"}, got
    assert all(r["kind"] == "street" and r.get("approximate") for r in got), got


def test_a_road_keeps_its_own_number_in_the_street_retry_and_a_units_number_goes(tmp_path, monkeypatch):
    """source: spec speak-easy #54 (xlii-desk, 2026-12-15 22:05 CST: "A number straight after a road word is the road's, and stays in the retry"; "Any other second number is treated as a unit too"; "Never mark a road the ask did not name as \"house number not on map\".")"""
    def road(lat, kind, **tags):
        return _line([(lat, -89.020), (lat, -89.010)], highway=kind, **tags)

    path = tmp_path / "data" / "places.sqlite"
    monkeypatch.setenv("XLII_MAPS_PLACES", str(path))
    MP.build_index(json.dumps(f) for f in [
        *CITY,
        # two roads of each kind in Harlow: the one with another number is the nearer to the town's middle
        road(42.015, "primary", name="State Route 30"), road(42.040, "primary", name="State Route 34"),
        road(42.016, "primary", name="Carver Road", ref="US 20"), road(42.041, "primary", name="Ogden Road", ref="US 34"),
        road(42.017, "secondary", ref="IL 47"), road(42.042, "secondary", ref="IL 59"),
        road(42.018, "secondary", name="County Highway 8"), road(42.043, "secondary", name="County Highway 21"),
        road(42.019, "motorway", name="Interstate 80", ref="I 80"), road(42.044, "motorway", name="Interstate 55", ref="I 55"),
        road(42.020, "tertiary", name="County Road 9", ref="CR 9"), road(42.045, "tertiary", name="County Road 12", ref="CR 12"),
        road(42.021, "tertiary", name="State Road 3", ref="SR 3"), road(42.046, "tertiary", name="State Road 5", ref="SR 5"),
        road(42.022, "secondary", ref="NE 7"), road(42.047, "secondary", ref="NE 2"),
        _addr(42.0200, -89.0300, "51", "Quarry Route"),                  # house 51 on a road the map has no line for
    ])
    for ask, wanted in (
        ("9999 Route 34, Harlow", "State Route 34"), ("9999 Rte 34, Harlow", "State Route 34"),
        ("9999 US 34, Harlow", "US 34"), ("9999 IL 59, Harlow", "IL 59"),
        ("9999 Highway 21, Harlow", "County Highway 21"), ("9999 Hwy 21, Harlow", "County Highway 21"),
        ("9999 I-55, Harlow", "I 55"), ("9999 Interstate 55, Harlow", "Interstate 55"),
        ("9999 County Road 12, Harlow", "County Road 12"), ("9999 CR 12, Harlow", "CR 12"),
        ("9999 State Road 5, Harlow", "State Road 5"), ("9999 SR 5, Harlow", "SR 5"),
        ("9999 NE 2, Harlow", "NE 2"),                                   # a state's letters straight after the house number
    ):
        got = MP.find_places(ask, IN_PELL)
        assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [(wanted, "street", True)], (ask, got)
    # No road of that number in or near the town: the street step answers nothing, and the ask is
    # answered as before it, unmarked. Never a road of another number as "house number not on map".
    got = MP.find_places("9999 Route 77, Harlow", IN_PELL)
    assert "State Route 30" in [r["name"] for r in got] and not any(r.get("approximate") for r in got), got
    # … nor a house of that number on a road of another name.
    got = MP.find_places("9999 Route 51, Harlow", IN_PELL)
    assert got and not any(r.get("approximate") or "Quarry" in r["name"] for r in got), got
    # Any other second number is a unit's and goes: the street answers, marked.
    got = MP.find_places("9999 W Dover St 4, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate"), r["lat"] < 43) for r in got] == [("West Dover Street", "street", True, True)], got
    # … also after a street's own "Road": only County Road and State Road are numbered.
    got = MP.find_places("9999 Carver Road 4, Harlow", IN_PELL)
    assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("Carver Road", "street", True)], got
    # "Ct" after a street's name is its Court, not Connecticut's road 4.
    got = MP.find_places("99 Oak Ct 4, Pell", IN_HARLOW)
    assert [(r["name"], r["kind"], r.get("approximate")) for r in got] == [("Oak Court", "street", True)], got
