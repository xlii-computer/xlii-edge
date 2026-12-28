"""Names on the box's map (speak-easy #27; review 2026-12-14): a chain asked by
its short name finds its branches, a town is the town and not a shop of its
name, and a word the owner means as his own place is never a stranger's."""
from __future__ import annotations

import json

import pytest

from xlii import maps_places as MP
from xlii import maps_remote as MR

HERE = (41.0, -88.0)


def _pt(lat, lon, **tags):
    return {"type": "Feature", "properties": tags, "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def _far_branches(name, kind="chemist", n=12):
    """A chain's branches far away (about 700 km north-west): a branch's own name is many
    places, as "CVS Pharmacy" is (2,547 on the desk's index; MP.CHAIN_MIN)."""
    return [_pt(46.0 + i * 0.01, -95.0, name=name, shop=kind) for i in range(n)]


MAP = [
    # a chain: one shop named just the word, far; its branches by their longer name, near
    _pt(41.36, -88.0, name="CVS", shop="chemist"),                                 # 40 km
    _pt(42.80, -88.1, name="CVS", shop="chemist"),                                 # 200 km: a name of several places
    _pt(41.009, -88.0, name="CVS Pharmacy", shop="chemist"),                       # 1 km
    _pt(41.045, -88.0, name="CVS Pharmacy", shop="chemist"),                       # 5 km
    _pt(40.995, -88.0, name="CVS Drive", highway="residential"),                   # a street: never a branch
    _pt(41.09, -88.0, name="Walmart", shop="supermarket"),                         # 10 km
    _pt(42.90, -88.1, name="Walmart", shop="supermarket"),                         # 211 km
    _pt(41.0915, -88.0, name="Walmart Pharmacy", shop="chemist"),                  # in that store: no branch of its own
    _pt(41.053, -88.0, name="Walmart Supercenter", shop="supermarket"),            # 5.9 km
    *_far_branches("CVS Pharmacy"), *_far_branches("Walmart Supercenter", "supermarket"),
    # these longer names are many places too, so only its own rule keeps each from being a branch:
    # the store's own pharmacy, a road named for the store, the shop that carries a town's name
    *_far_branches("Walmart Pharmacy"), *_far_branches("Peoria Packing", "butcher"),
    _pt(40.995, -88.001, name="CVS Pharmacy", highway="residential"),              # 0.6 km: a road, never a branch
    # a town is a town, not a shop that carries its name
    _pt(42.80, -88.0, name="Peoria", place="city"),                               # 200 km
    _pt(41.01, -88.0, name="Peoria Packing", shop="butcher"),                      # 1 km
    _pt(41.90, -88.0, name="Peoria", place="hamlet"),                             # 100 km
    # a town and a thing of its name on one spot
    _pt(41.35, -88.0, name="Naperton", place="city"),
    _pt(41.35, -88.0003, name="Naperton", tourism="artwork"),
    _pt(41.3507, -88.0, name="Naperton", railway="station"),
    # two cities of one name, about as far
    _pt(43.0, -88.0, name="Fairview", place="city"),                              # 222 km
    _pt(39.0, -88.0, name="Fairview", place="city"),                              # 222 km south
    # strangers' places that carry the owner's words
    _pt(41.005, -88.0, name="At Home", shop="furniture"),
    _pt(41.006, -88.0, name="Home", shop="furniture"),
    _pt(41.007, -88.0, name="The Shop", shop="hairdresser"),
]


@pytest.fixture
def names(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("XLII_MAPS_PLACES", str(tmp_path / "places.sqlite"))
    MP.build_index(json.dumps(f) for f in MAP)
    return tmp_path


def _found(text, near=HERE, limit=5):
    return [(r["name"], round(MP.metres(near, (r["lat"], r["lon"])) / 1000, 1)) for r in MP.find_places(text, near, limit)]


def test_a_chain_asked_by_its_short_name_finds_its_branches_nearest_first(names):
    """source: live review 2026-12-14 (speak-easy #27: "cvs" from Elgin was "CVS" 56 km and 400 km off where "CVS Pharmacy" is 1.4 km; "walmart" from Pontiac three named "Walmart" 85 km off where the Supercenter is 2.7 km; the desk's index holds 2,547 "CVS Pharmacy" and 12 "cvs")"""
    got = _found("cvs")
    assert got[0] == ("CVS Pharmacy", 1.0) and ("CVS", 40.0) in got
    assert not [n for n, _ in got if "Drive" in n]                                 # a street is no branch
    got = _found("walmart")
    assert got[0] == ("Walmart Supercenter", 5.9) and ("Walmart", 10.0) in got
    assert "Walmart Pharmacy" not in [n for n, _ in got]                          # part of that store, not a branch


def test_one_place_of_exactly_the_name_is_still_its_own_answer(names):
    """source: spec maps_places._search (the one place of exactly that name is the answer; a chain is a name of several places) + live 2026-12-14 (with branches for any name, "Veterans Park" was the park and the Veterans Park Diner)"""
    MP.build_index(json.dumps(f) for f in [*MAP, _pt(41.02, -88.0, name="Lone Elm", leisure="park"),
                                           _pt(41.021, -88.0, name="Lone Elm Diner", amenity="restaurant"),
                                           _pt(41.03, -88.0, name="Lone Elm Diner", amenity="restaurant"),   # 1.1 km from the park
                                           *_far_branches("Lone Elm Diner", "restaurant")])   # a chain of diners, even
    assert [n for n, _ in _found("lone elm")] == ["Lone Elm"]


def test_a_towns_name_is_the_town_not_a_shop_that_carries_it(names):
    """source: live 2026-12-14 (with branches counted, "peoria" from Elgin was "Peoria Packing Butcher Shop": a town's name in a shop's is no branch of the town)"""
    assert [n for n, _ in _found("peoria")] == ["Peoria", "Peoria"]               # the hamlet and the city; no butcher


def test_a_town_and_a_thing_of_its_name_on_one_spot_keep_the_towns_row(names):
    """source: live 2026-12-14 (from Elgin the search answered "Naperville" with its station and an artwork of that name, and lost the city on their spot, so a town's size could not count)"""
    kinds = {r["kind"] for r in MP.find_places("naperton", HERE, 5)}
    assert "city" in kinds and "artwork" not in kinds


def test_a_typed_stop_weighs_a_city_above_a_hamlet_of_its_name_and_one_spot_is_one_place(names):
    """source: live review 2026-12-14 (speak-easy #27: a town typed as a trip's end was asked about between the town and its own station a few hundred metres apart; Springfield, Peoria, Champaign … could not end a typed trip) + spec maps_places._town_first (a city counts as several times nearer than a hamlet of its name)"""
    got, why = MR._one_place("peoria", HERE, find=None)
    assert got is not None and got["lat"] == 42.8, why                           # the city 200 km, not the hamlet 100 km
    got, why = MR._one_place("naperton", HERE, find=None)
    assert got is not None and abs(got["lat"] - 41.35) < 0.001, why               # city, artwork, station: one spot
    got, why = MR._one_place("fairview", HERE, find=None)
    assert got is None and why.startswith('Say which "fairview" more closely: Fairview (city), Fairview (city)')


def test_a_chain_typed_as_a_stop_is_its_nearest_branch(names):
    """source: owner 2026-12-14 (speak-easy #27: of review's three ways, the box takes the nearest when the rest are far) + live review 2026-12-14 (the chain names)"""
    got, _ = MR._one_place("cvs", HERE, find=None)
    assert (got["name"], got["lat"]) == ("CVS Pharmacy", 41.009)
    got, _ = MR._one_place("walmart", HERE, find=None)
    assert got["name"] == "Walmart Supercenter"


def test_a_word_the_owner_means_as_his_own_place_is_never_a_strangers(names):
    """source: live review 2026-12-14 (speak-easy #27: "home" asked among "At Home" stores, so "the bank then home" was refused on a box with no Home named; "the shop" from the Loop was "The Shop", 11.4 km)"""
    for words in ("home", "Home", "the shop", "my house", "work"):
        kind, why = MR.where_to(words, HERE)
        assert kind == "no" and why == f'Nothing of yours is named "{words}" yet: name that place on the map, then ask again.'
    got, why = MR._one_place("home", HERE, find=None)
    assert got is None and why.endswith("then ask again.") and why.count('"home"') == 1
    MR.set_place("Home", (41.2, -88.1))
    assert MR._one_place("home", HERE, find=None)[0]["lat"] == 41.2              # once named, it is his
    assert MR.where_to("at home", HERE)[0] != "no"                                # a stranger's place by its own name


# --------------------------------------------------------------------------- #
#  review's reading of the chain names, 2026-12-14 (speak-easy #27)
# --------------------------------------------------------------------------- #

def test_a_part_of_a_towns_name_is_that_place_not_a_shop_that_carries_it(names):
    """source: live review 2026-12-14 (speak-easy #27, on the Illinois index: with branches counted, "old town" from the Loop was "Old Town Barbershop" 1.5 km off where the quarter is 3.4 km, and "lincoln square" a pottery studio: a neighbourhood's name in a shop's is no branch of the neighbourhood)"""
    MP.build_index(json.dumps(f) for f in [
        *MAP,
        _pt(41.03, -88.0, name="Old Town", place="quarter"),                       # 3.3 km: the place asked for
        _pt(42.50, -88.0, name="Old Town", place="neighbourhood"),                 # 167 km: the name is several places
        _pt(41.013, -88.0, name="Old Town Barbershop", shop="hairdresser"),        # 1.4 km: carries the name
        _pt(41.05, -88.0, name="Lake View", place="suburb"),
        _pt(42.60, -88.0, name="Lake View", leisure="park"),
        _pt(41.011, -88.0, name="Lake View High School", amenity="school"),
        # each longer name is many places, so the place's kind alone keeps it from being a branch
        *_far_branches("Old Town Barbershop", "hairdresser"), *_far_branches("Lake View High School", "books"),
    ])
    assert [n for n, _ in _found("old town")] == ["Old Town", "Old Town"]
    assert [n for n, _ in _found("lake view")] == ["Lake View", "Lake View"]
    got, why = MR._one_place("old town", HERE, find=None)
    assert got is not None and (got["name"], got["lat"]) == ("Old Town", 41.03), why
    assert _found("cvs")[0] == ("CVS Pharmacy", 1.0)                              # a chain still finds its branches


def test_the_say_which_line_names_a_spot_once(names):
    """source: live review 2026-12-14 (speak-easy #27, on the Illinois index: "walmart" from the Loop was asked as "Walmart Supercenter, West North Avenue, Walmart Pharmacy, West North Avenue, Walmart Supercenter, South Cicero Avenue": the second is the first store's own pharmacy, which the stop rule itself counts as one spot with it)"""
    rows = [{"name": "Big Store, North Avenue", "lat": 41.09, "lon": -88.0, "kind": "supermarket"},              # 10 km
            {"name": "Big Store Pharmacy, North Avenue", "lat": 41.0905, "lon": -88.0, "kind": "pharmacy"},       # in that store
            {"name": "Big Store, Cicero Avenue", "lat": 41.0, "lon": -88.131, "kind": "supermarket"},             # 11 km, elsewhere
            {"name": "Big Store Garden Center, Cicero Avenue", "lat": 41.0005, "lon": -88.131, "kind": "garden_centre"},
            {"name": "Big Store, Diversey Avenue", "lat": 40.9, "lon": -88.0, "kind": "supermarket"}]             # 11 km, elsewhere
    got, why = MR._one_place("big store", HERE, find=lambda text, near, limit: rows)
    assert got is None
    assert why == ('Say which "big store" more closely: Big Store, North Avenue, Big Store, Cicero Avenue, '
                   'Big Store, Diversey Avenue')


def test_a_word_of_the_owners_typed_with_a_full_stop_is_still_theirs(names):
    """source: live review 2026-12-14 (speak-easy #27: the maps page cuts a typed trip at "then" and keeps the full stop, so "the bank then home." asks for "home."; on the Illinois index that was "Home Federal Building", a stranger's, whether a Home was named or not)"""
    for typed, word in (("home.", "home"), ("Home!", "Home"), ("the shop,", "the shop"), (" my house. ", "my house")):
        kind, why = MR.where_to(typed, HERE)
        assert kind == "no", typed
        assert why == f'Nothing of yours is named "{word}" yet: name that place on the map, then ask again.'
        assert MR._one_place(typed, HERE, find=None) == (None, why)                # a stop says the same, and says it once
    MR.set_place("Home", (41.2, -88.1))
    assert MR._one_place("home.", HERE, find=None)[0]["lat"] == 41.2             # named, it is the owner's, full stop or not
    assert MR.where_to("Home.", HERE) == ("place", {"name": "Home", "lat": 41.2, "lon": -88.1})
    assert MR.where_to("at home.", HERE)[0] != "no"                               # a stranger's place by its own name


def test_a_town_keeps_its_row_when_the_thing_of_its_name_is_the_nearer_row(names):
    """source: live 2026-12-14 (xlii-desk on speak-easy #27: from Elgin the search answered "Naperville" with its station and an artwork of that name, and lost the city on their spot)"""
    MP.build_index(json.dumps(f) for f in [
        _pt(41.5, -88.0, name="Riverton", place="town"),
        _pt(41.4995, -88.0, name="Riverton", tourism="artwork"),                   # 55 m nearer the asker than the town's point
    ])
    (row,) = MP.find_places("riverton", HERE, 5)
    assert (row["kind"], row["lat"]) == ("town", 41.5)


def test_a_chains_nearest_branch_is_found_however_far_and_as_far_east_as_north(names):
    """source: property a chain's nearest branch is the nearest place whose name is the word and more, however far off and in whatever direction; a name that only begins with the same letters is no branch"""
    zeds = [_pt(44.0, -88.0, name="Zed", shop="chemist"), _pt(44.5, -88.0, name="Zed", shop="chemist")]   # several places, 330 km off
    zeds += _far_branches("Zed Pharmacy")
    MP.build_index(json.dumps(f) for f in [*zeds, _pt(41.6, -88.0, name="Zed Pharmacy", shop="chemist")])
    assert _found("zed")[0] == ("Zed Pharmacy", 66.7)                               # past the first box looked in (28 km)
    MP.build_index(json.dumps(f) for f in [
        *zeds,
        _pt(41.0, -87.714, name="Zed Pharmacy", shop="chemist"),                   # 24 km east
        _pt(41.234, -88.0, name="Zed Pharmacy", shop="chemist"),                   # 26 km north
        _pt(41.004, -88.0, name="Zedmart Liquors", shop="alcohol"),                # 0.4 km: begins with the letters only
        *_far_branches("Zedmart Liquors", "alcohol"),                              # and is many places itself
    ])
    got = _found("zed")
    assert got[:2] == [("Zed Pharmacy", 24.0), ("Zed Pharmacy", 26.0)]
    assert "Zedmart Liquors" not in [n for n, _ in got]


def test_a_typed_stop_weighs_twelve_matches_so_a_city_past_the_first_five_still_counts(names):
    """source: live 2026-12-14 (xlii-desk on speak-easy #27: twelve matches are weighed, not five; Springfield the capital was not among the first five)"""
    hamlets = [_pt(41.9 + i * 0.05, -88.0, name="Capitol", place="hamlet") for i in range(6)]            # six hamlets, 100 to 128 km
    MP.build_index(json.dumps(f) for f in [*hamlets, _pt(42.9, -88.0, name="Capitol", place="city")])     # the city, 211 km
    got, why = MR._one_place("capitol", HERE, find=None)
    assert got is not None and got["lat"] == 42.9, why


def test_one_spot_is_one_place_a_suburb_and_its_station_a_store_and_its_own_pharmacy(names):
    """source: live review 2026-12-14 (speak-easy #27: a town typed as a trip's end was asked about between the town and its own station a few hundred metres apart; on the Illinois index "walmart" from Pontiac is a Supercenter 2.7 km off, its own pharmacy 133 m from it, and the next store 34.6 km)"""
    MP.build_index(json.dumps(f) for f in [
        _pt(41.3, -88.0, name="Riverton", place="suburb"),                         # 33 km
        _pt(41.292, -88.0, name="Riverton", railway="station"),                    # its station, 890 m from it
        _pt(44.0, -88.0, name="Riverton", place="suburb"),                         # a namesake 334 km off
    ])
    got, why = MR._one_place("riverton", HERE, find=None)
    assert got is not None and abs(got["lat"] - 41.3) < 0.01, why
    rows = [{"name": "Big Store, Reynolds Street", "lat": 41.024, "lon": -88.0, "kind": "supermarket"},     # 2.7 km
            {"name": "Big Store Pharmacy", "lat": 41.0252, "lon": -88.0, "kind": "pharmacy"},               # 133 m from it
            {"name": "Big Store, Bloomington Street", "lat": 41.31, "lon": -88.0, "kind": "supermarket"}]   # 34.5 km
    got, why = MR._one_place("big store", HERE, find=lambda text, near, limit: rows)
    assert got is not None and got["name"] == "Big Store, Reynolds Street", why


def test_a_name_that_only_starts_a_one_off_place_is_no_chain(names):
    """source: live review 2026-12-14 (speak-easy #27: on the Illinois index "midway" from the Loop was "Midway Moving & Storage", "ymca" "YMCA Child Care" and "salvation army" from Elgin a playground: a longer name carried by one place, or a few, is no chain's branch) + spec maps_places.CHAIN_MIN"""
    MP.build_index(json.dumps(f) for f in [
        _pt(41.12, -88.0, name="Midway", place="hamlet"),                          # 13 km
        _pt(42.80, -88.0, name="Midway", railway="station"),
        _pt(41.05, -88.0, name="Midway Moving & Storage", shop="storage"),         # 5.6 km: one place
        _pt(41.08, -88.0, name="YMCA", leisure="sports_centre"),                   # 8.9 km
        _pt(42.70, -88.0, name="YMCA", leisure="sports_centre"),
        *[_pt(41.06 + i * 0.001, -88.0, name="YMCA Child Care", amenity="childcare") for i in range(3)],  # 6.7 km: three
    ])
    assert [n for n, _ in _found("midway")] == ["Midway", "Midway"]
    assert [n for n, _ in _found("ymca")] == ["YMCA", "YMCA"]


def test_a_chain_typed_without_its_apostrophe_finds_its_branches(names):
    """source: live review 2026-12-14 (speak-easy #27: "caseys" from Pontiac was asked about with the nearest 30.9 km off, while "casey's" was the General Store 671 m away; ten chains with and without the apostrophe from nine towns, 23 of 90 answers differed)"""
    MP.build_index(json.dumps(f) for f in [
        _pt(41.30, -88.0, name="Casey's", shop="convenience"),                     # 33 km
        _pt(42.90, -88.0, name="Casey's", shop="convenience"),
        _pt(41.006, -88.0, name="Casey's General Store", shop="convenience"),      # 0.7 km
        *_far_branches("Casey's General Store", "convenience"),
    ])
    for typed in ("caseys", "casey's", "Caseys"):
        assert _found(typed)[0] == ("Casey's General Store", 0.7), typed


def test_a_town_found_only_by_the_s_of_the_ask_does_not_stop_a_chain(names):
    """source: live review 2026-12-14 (speak-easy #27, on the Illinois index: "caseys" from Effingham was "Casey's" 28.8 km off, where "casey's" was the General Store 5.7 km away: the town of Casey, 51.5 km, is found for "caseys" by its s, and a town among the rows stopped the chain; from Champaign the same ask found the store as a route's end and not as a trip's stop, which weighs twelve rows)"""
    MP.build_index(json.dumps(f) for f in [
        _pt(41.26, -88.0, name="Casey's", shop="convenience"),                     # 29 km
        _pt(41.38, -88.0, name="Casey's", shop="convenience"),                     # 42 km
        _pt(41.46, -88.0, name="Casey", place="town"),                             # 51 km: the town, found by the s
        _pt(41.051, -88.0, name="Casey's General Store", shop="convenience"),      # 5.7 km
        *_far_branches("Casey's General Store", "convenience"),
    ])
    for typed in ("caseys", "casey's"):
        assert _found(typed)[0] == ("Casey's General Store", 5.7), typed
        got, why = MR._one_place(typed, HERE, find=None)
        assert got is not None and got["name"] == "Casey's General Store", (typed, why)
    assert "Casey's General Store" not in [n for n, _ in _found("casey")]          # the town's own name is the town's


def _many(name, n, lat=44.0, **tags):
    """*n* places of one name, far off to the north (330 km and more)."""
    return [_pt(lat + i * 0.01, -88.0, name=name, **tags) for i in range(n)]


def test_a_longer_name_is_a_chains_only_by_its_share_of_the_name_itself(names):
    """source: spec proposals/maps-seat.md (a longer name is a branch only when it is carried by at least 10 places and by at least a quarter as many as carry the name itself: "ymca child care", 22 against 365, is not) + live review 2026-12-14 (speak-easy #27: with the share set to nothing, or to the whole, every maps test still passed)"""
    MP.build_index(json.dumps(f) for f in [
        *_many("Alder", 60, leisure="sports_centre"),                              # the name itself: sixty places
        *_many("Alder Child Care", 11, lat=46.0, amenity="childcare"),
        _pt(41.05, -88.0, name="Alder Child Care", amenity="childcare"),           # 5.6 km: twelve in all, under a quarter of 60
        *_many("Birch", 40, shop="convenience"),                                   # the name itself: forty places
        *_many("Birch", 30, lat=47.0, highway="residential"),                      # roads of the name are no places of it
        *_many("Birch Mart", 11, lat=46.0, shop="convenience"),
        _pt(41.05, -88.0, name="Birch Mart", shop="convenience"),                  # 5.6 km: twelve in all, over a quarter of 40
    ])
    assert "Alder Child Care" not in [n for n, _ in _found("alder")]
    assert _found("birch")[0] == ("Birch Mart", 5.6)


def test_a_longer_name_of_ten_places_is_a_chains_and_of_nine_is_not(names):
    """source: spec maps_places.CHAIN_MIN (a longer name is a chain's branch when ten places carry it) + live review 2026-12-14 (speak-easy #27: the tests gave every branch name thirteen places, so thirteen for ten went unnoticed)"""
    MP.build_index(json.dumps(f) for f in [
        *_many("Cedar", 2, shop="hardware"), *_many("Cedar Depot", 9, lat=46.0, shop="hardware"),
        _pt(41.05, -88.0, name="Cedar Depot", shop="hardware"),                    # 5.6 km: the tenth
        *_many("Dogwood", 2, shop="hardware"), *_many("Dogwood Depot", 8, lat=46.0, shop="hardware"),
        _pt(46.5, -88.0, name="Dogwood Depot", highway="residential"),             # a road of the longer name is no place of it
        _pt(41.05, -88.0, name="Dogwood Depot", shop="hardware"),                  # 5.6 km: the ninth
    ])
    assert _found("cedar")[0] == ("Cedar Depot", 5.6)
    assert "Dogwood Depot" not in [n for n, _ in _found("dogwood")]


def test_a_branch_is_found_under_the_name_as_it_was_typed_too(names):
    """source: spec maps_places._branches (the longer names are looked for under the key typed and under the keys of the places it matched)"""
    MP.build_index(json.dumps(f) for f in [
        _pt(41.30, -88.0, name="Sample's", shop="convenience"),                    # 33 km
        _pt(42.90, -88.0, name="Sample's", shop="convenience"),
        _pt(41.05, -88.0, name="Samples Mart", shop="convenience"),                # 5.6 km: the map writes it with no apostrophe
        *_far_branches("Samples Mart", "convenience"),
    ])
    assert _found("samples")[0] == ("Samples Mart", 5.6)
