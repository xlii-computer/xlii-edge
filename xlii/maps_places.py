"""The maps seat's place search (proposals/maps-seat.md A2): names, streets
and addresses from the box's own map extract, in one SQLite file on the box.

:func:`build_index` reads the extract's named things — one GeoJSON feature a
line, as ``osmium export -f geojsonseq`` writes them — and keeps a row for
each place worth asking for: a named shop, park or town; a street, once for
every couple of kilometres of it; an address where the map has house
numbers. :func:`find_places` matches an ask's words against them (full-text,
"st" as street or saint, "5th" as fifth): a place of exactly the name asked
answers before anything nearer that only shares its words; otherwise the
nearest first, streets first for an ask that ends in a street word.

An ask may be an address as people write one: street, town, state, ZIP. The
map's rows hold no state, a street holds no town and most addresses no ZIP,
so those trailing parts are not words every row must have. The state and the
country are set aside, the town and the ZIP say *where* (the search is made
around the town's own point, or the middle of the ZIP's rows), and a name
asked without its apostrophe or its plural s ("mcdonalds", "premium outlet")
finds the name the map writes.

Nothing here asks anyone: the index is a file (:func:`index_path`), the
search a read of it. OpenStreetMap's street addresses are patchy in much of
the US, so a house number the map does not hold finds its street instead.

``python -m xlii.maps_places build <features.geojsonseq | ->`` builds it;
``python -m xlii.maps_places find "<words>" <lat> <lon>`` asks it by hand.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

Point = tuple[float, float]          # (lat, lon), decimal degrees

EARTH_M = 6371008.8
CELL_DEG = 0.02                      # a street gets one row per cell of this size (about 2 km)
BATCH = 20_000
FETCH_MAX = 50_000                   # rows read from one ring of a search
RINGS_DEG = (0.05, 0.25, 1.0, 4.0)   # a search looks this far around the asker, then everywhere
SAME_M = 400.0                       # two rows of one name this close are one place (a site's point and its grounds)
EXACT_NEAR = 0.5                     # a street of exactly the name asked ranks as if this much nearer
REFS_MAX = 3                         # road numbers one road is listed under ("I 90;I 94")
NUMBER = re.compile(r"^\d+[a-z]?$")  # a house number as asked: 1420, 12b (5th is a street)
# What makes a named thing a place to go to, and the word it is listed under.
POI_KEYS = ("amenity", "shop", "tourism", "leisure", "office", "craft", "healthcare", "historic",
            "aeroway", "place", "natural", "public_transport", "railway", "building")
ROADS = frozenset({"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
                   "living_street", "service", "pedestrian", "motorway_link", "trunk_link", "primary_link",
                   "secondary_link", "tertiary_link", "road"})
RAIL = frozenset({"station", "halt", "tram_stop"})
FILLERS = frozenset({"the", "a", "an", "to", "in", "on", "at", "of", "near", "by", "and"})
# Words that are written more than one way; each side finds the other.
SAME_WORDS = (
    ("st", "street"), ("str", "street"), ("st", "saint"), ("ave", "avenue"), ("av", "avenue"), ("rd", "road"),
    ("dr", "drive"), ("blvd", "boulevard"), ("ln", "lane"), ("ct", "court"), ("pl", "place"),
    ("hwy", "highway"), ("pkwy", "parkway"), ("cir", "circle"), ("trl", "trail"), ("ter", "terrace"),
    ("sq", "square"), ("mt", "mount"), ("ft", "fort"), ("ctr", "center"), ("rte", "route"),
    ("n", "north"), ("s", "south"), ("e", "east"), ("w", "west"),
    ("ne", "northeast"), ("nw", "northwest"), ("se", "southeast"), ("sw", "southwest"),
    ("1st", "first"), ("2nd", "second"), ("3rd", "third"), ("4th", "fourth"), ("5th", "fifth"),
    ("6th", "sixth"), ("7th", "seventh"), ("8th", "eighth"), ("9th", "ninth"), ("10th", "tenth"),
)
_ALSO: dict[str, set[str]] = {}
for _a, _b in SAME_WORDS:
    _ALSO.setdefault(_a, set()).add(_b)
    _ALSO.setdefault(_b, set()).add(_a)
_ONE: dict[str, str] = {}             # every way of writing a word → the one it is compared as
for _w in list(_ALSO):
    _seen, _todo = {_w}, [_w]
    while _todo:
        for _x in _ALSO.get(_todo.pop(), ()):
            if _x not in _seen:
                _seen.add(_x)
                _todo.append(_x)
    _ONE[_w] = min(_seen)
_WORD = re.compile(r"[^\W_]+")
# An ask that ends in one of these is an ask for a street ("state street", "randall rd").
STREET_WORDS = frozenset(_ONE.get(w, w) for w in (
    "street", "avenue", "road", "drive", "boulevard", "lane", "court", "highway", "parkway", "circle", "trail",
    "terrace", "way", "route"))


# What trails an address and is in no row: the state, by name or by its two
# letters, and the country.
STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar", "california": "ca", "colorado": "co",
    "connecticut": "ct", "delaware": "de", "florida": "fl", "georgia": "ga", "hawaii": "hi", "idaho": "id",
    "illinois": "il", "indiana": "in", "iowa": "ia", "kansas": "ks", "kentucky": "ky", "louisiana": "la",
    "maine": "me", "maryland": "md", "massachusetts": "ma", "michigan": "mi", "minnesota": "mn",
    "mississippi": "ms", "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv",
    "new hampshire": "nh", "new jersey": "nj", "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or", "pennsylvania": "pa",
    "rhode island": "ri", "south carolina": "sc", "south dakota": "sd", "tennessee": "tn", "texas": "tx",
    "utah": "ut", "vermont": "vt", "virginia": "va", "washington": "wa", "west virginia": "wv",
    "wisconsin": "wi", "wyoming": "wy", "district of columbia": "dc",
}
STATE_NAMES = frozenset(tuple(name.split()) for name in STATES)
STATE_LETTERS = frozenset(STATES.values())
COUNTRIES = (("united", "states", "of", "america"), ("united", "states"), ("usa",), ("us",))
ZIP = re.compile(r"^\d{5}$")
ZIP_PLUS = re.compile(r"^\d{4}$")
# The kinds of place an address names as its town, and how far around the
# town's own point its streets are looked for.
TOWN_KINDS = ("city", "town", "village", "hamlet", "suburb", "neighbourhood", "quarter", "borough", "municipality")
TOWN_KINDS_UNSAID = ("city", "town", "village", "hamlet")   # with no comma before it ("target downtown" names no town)
TOWN_REACH_M = {"city": 30_000.0}
TOWN_REACH_DEFAULT_M = 12_000.0
TOWN_PULL = {"city": 8.0, "town": 3.0, "village": 1.5}      # of towns of one name, a bigger one is meant from further off
PAST_TOWN = 2.0                      # nothing in the town said: this many times its reach, and no further
DIRECTIONS = frozenset({"n", "s", "e", "w", "ne", "nw", "se", "sw"})
# A number straight after one of these is the road's own, not a house's or a unit's: "Route 34",
# "US 34", "Hwy 20", "I 55", "CR 12", "SR 5". So is one after a state's two letters ("IL 59"),
# and after "County Road" and "State Road"
ROAD_WORDS = frozenset(_ONE.get(w, w) for w in ("route", "highway", "us", "interstate", "i", "cr", "sr"))
ROAD_OF = frozenset({"county", "state"})
# A number that is a name's own word, as the map writes it out: "5 lanterns" is Five Lanterns
NUMBER_WORDS = dict(zip((str(n) for n in range(1, 21)), (
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty")))
ZIP_REACH_M = 25_000.0
ZIP_ROWS = 300                       # rows read to find the middle of a ZIP
ZIP_ROWS_MIN = 3
TOWN_WORDS_MAX = 3                   # "Fond du Lac", "Oak Park"
KEYS_MAX = 40                        # ways of writing one name that are looked up as exactly it


class NoIndex(Exception):
    """There is no place index on this box (it has not been built)."""


def index_path() -> Path:
    """The index: ``$XLII_MAPS_PLACES``, else ``<data>/xlii/maps/places.sqlite``."""
    raw = os.environ.get("XLII_MAPS_PLACES", "").strip()
    if raw:
        return Path(raw)
    from xlii.project_paths import xdg_data_home

    return xdg_data_home() / "xlii" / "maps" / "places.sqlite"


def metres(a: Point, b: Point) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(h)))


def words(text: str) -> list[str]:
    """*text* as the index's tokenizer splits it: letters and digits, case aside."""
    return _WORD.findall(str(text or "").casefold())


def name_key(text: str) -> str:
    """What makes two names the same name: their words in order, case and
    punctuation aside, without "the", "of" and the like, each word written
    one way ("Main St" is "Main Street")."""
    asked = words(text)
    kept = [w for w in asked if w not in FILLERS] or asked
    return " ".join(_ONE.get(w, w) for w in kept)


def _plain(word: str) -> bool:
    """A word that can take a plural or possessive s: letters, not one of the
    short forms ("st", "ave")."""
    return len(word) >= 4 and word.isalpha() and word not in _ALSO


def _fold(word: str) -> str:
    return word[:-1] if _plain(word) and word.endswith("s") and not word.endswith("ss") else word


def loose_key(key: str) -> str:
    """A name's key with plurals and possessives aside: "mcdonalds",
    "mcdonald s" (as the index splits McDonald's) and "mcdonald" are one."""
    out: list[str] = []
    for w in key.split():
        if (w == "s" and out and len(out[-1]) >= 3 and out[-1].isalpha()
                and out[-1] not in _ALSO and out[-1] not in STREET_WORDS):
            continue                       # the s of "McDonald's"; a leading or lone s is South,
        out.append(_fold(w))               # and so is the s after a street's own word ("Elm Street South")
    return " ".join(out)


def keys_like(key: str) -> list[str]:
    """The keys a name may be stored under: itself, and each word with its s
    added, split off or dropped (one word at a time)."""
    asked = key.split()
    out = [key]
    for i, w in enumerate(asked):
        if not _plain(w):
            continue
        ways = (w[:-1], w[:-1] + " s") if _fold(w) != w else (w + "s", w + " s")
        out += [" ".join([*asked[:i], way, *asked[i + 1:]]) for way in ways]
    return list(dict.fromkeys(out))[:KEYS_MAX]


# --------------------------------------------------------------------------- #
#  building the index
# --------------------------------------------------------------------------- #

def _centre(geometry: Any) -> Optional[Point]:
    """One point for a feature: the point itself, a line's middle vertex, the
    middle of an area's outline."""
    if not isinstance(geometry, dict):
        return None
    kind, c = geometry.get("type"), geometry.get("coordinates")
    try:
        if kind == "Point":
            lon, lat = c[0], c[1]
        elif kind == "LineString":
            lon, lat = c[len(c) // 2][:2]
        elif kind == "MultiLineString":
            line = c[0]
            lon, lat = line[len(line) // 2][:2]
        elif kind in ("Polygon", "MultiPolygon"):
            ring = c[0] if kind == "Polygon" else c[0][0]
            lons, lats = [p[0] for p in ring], [p[1] for p in ring]
            lon, lat = (min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2
        else:
            return None
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _tag(tags: dict[str, Any], key: str) -> str:
    return " ".join(str(tags.get(key) or "").split())[:200]


def rows_of(feature: Any) -> Iterator[tuple[str, str, str, str, float, float]]:
    """The index rows one map feature gives: ``(label, name, more words,
    kind, lat, lon)`` — the label is what a choice reads as, the name what is
    matched, the more words (its street, its town) match too. An address, a
    named place, a named or numbered road; a feature can be more than one (a
    shop with a house number). Anything else — a river, a power line, a
    boundary — gives none."""
    if not isinstance(feature, dict):
        return
    tags = feature.get("properties")
    at = _centre(feature.get("geometry"))
    if not isinstance(tags, dict) or at is None:
        return
    name, street, number = _tag(tags, "name"), _tag(tags, "addr:street"), _tag(tags, "addr:housenumber")
    town = _tag(tags, "addr:city")
    if number and street:
        yield (f"{number} {street}" + (f", {town}" if town else ""), f"{number} {street}",
               " ".join(x for x in (town, _tag(tags, "addr:postcode")) if x), "address", *at)
    road = _tag(tags, "highway")
    if road in ROADS:
        refs = [r.strip() for r in _tag(tags, "ref").split(";") if r.strip()][:REFS_MAX]
        if name:
            yield name, name, " ".join(refs), "street", *at
        for ref in refs:                    # a road is asked for by its number too ("i 90")
            yield ref, ref, name, "street", *at
        return
    if not name:
        return
    for key in POI_KEYS:
        value = _tag(tags, key)
        if not value or value == "no":
            continue
        if key == "railway" and value not in RAIL:
            continue
        if key == "public_transport" and value != "station":
            continue
        kind = value if key != "building" else "building"
        where = " ".join(x for x in (number, street, town) if x)
        yield (name + (f", {street}" if street else ""), name, where, kind[:40], *at)
        return


def features(lines: Iterable[str]) -> Iterator[Any]:
    """The features of a GeoJSON text sequence: one a line, a record
    separator in front or not. A line that is not JSON is passed over."""
    for line in lines:
        text = line.strip().lstrip("\x1e").strip()
        if not text:
            continue
        try:
            yield json.loads(text)
        except ValueError:
            continue


def build_index(lines: Iterable[str], path: Optional[Path] = None, *, source: str = "") -> dict[str, int]:
    """Build the index at *path* from a map extract's features and return the
    counts ``{"places", "streets", "addresses", "features"}``. Written beside
    the old one and swapped in whole, so a search never reads half an index."""
    path = Path(path) if path is not None else index_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".building")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    counts = {"places": 0, "streets": 0, "addresses": 0, "features": 0}
    try:
        db.executescript("""
            PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
            CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL,
                               lat REAL NOT NULL, lon REAL NOT NULL);
            CREATE VIRTUAL TABLE place_fts USING fts5(name, more, content='',
                                                      tokenize='unicode61 remove_diacritics 2');
            CREATE TABLE street(name TEXT NOT NULL, cy INTEGER NOT NULL, cx INTEGER NOT NULL, more TEXT NOT NULL,
                                lat REAL NOT NULL, lon REAL NOT NULL, PRIMARY KEY(name, cy, cx)) WITHOUT ROWID;
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        next_id = 1
        places: list[tuple[int, str, str, str, float, float]] = []
        texts: list[tuple[int, str, str]] = []
        streets: list[tuple[str, int, int, str, float, float]] = []

        def flush() -> None:
            db.executemany("INSERT INTO place(id, name, key, kind, lat, lon) VALUES (?,?,?,?,?,?)", places)
            db.executemany("INSERT INTO place_fts(rowid, name, more) VALUES (?,?,?)", texts)
            db.executemany("INSERT OR IGNORE INTO street(name, cy, cx, more, lat, lon) VALUES (?,?,?,?,?,?)", streets)
            places.clear()
            texts.clear()
            streets.clear()

        for feature in features(lines):
            counts["features"] += 1
            for label, name, more, kind, lat, lon in rows_of(feature):
                if kind == "street":
                    streets.append((name, math.floor(lat / CELL_DEG), math.floor(lon / CELL_DEG), more, lat, lon))
                else:
                    places.append((next_id, label, name_key(name), kind, round(lat, 6), round(lon, 6)))
                    texts.append((next_id, name, more))
                    next_id += 1
                    counts["addresses" if kind == "address" else "places"] += 1
            if len(places) + len(streets) >= BATCH:
                flush()
        flush()
        for name, more, lat, lon in db.execute("SELECT name, more, lat, lon FROM street").fetchall():
            places.append((next_id, name, name_key(name), "street", round(lat, 6), round(lon, 6)))
            texts.append((next_id, name, more))
            next_id += 1
            counts["streets"] += 1
            if len(places) >= BATCH:
                flush()
        flush()
        db.execute("DROP TABLE street")
        db.execute("CREATE INDEX place_key ON place(key)")
        db.execute("CREATE INDEX place_kind ON place(kind, lat)")
        db.executemany("INSERT INTO meta(key, value) VALUES (?,?)",
                       [("built_at", str(int(time.time()))), ("source", source), *((k, str(v)) for k, v in counts.items())])
        db.commit()
        db.execute("VACUUM")
        db.commit()
    finally:
        db.close()
    os.replace(tmp, path)
    return counts


# --------------------------------------------------------------------------- #
#  asking it
# --------------------------------------------------------------------------- #

def match_of(text: str, named: int = 0) -> tuple[str, list[str]]:
    """The full-text query for an ask and the words it is made of: every word
    must be there (in the name, or in the street and town beside it), a word
    written two ways (st, street, saint) in any of them, and at least one of
    them in the name itself; "the", "to", "on" and the like are not asked
    for, and a plural or possessive s is neither needed nor in the way. The
    ask's first *named* words (a house number and its street) must all be in
    the name: "123 Oak Ct" is not 123 Mason Court in Royal Oak.
    ``("", [])`` when nothing is left to ask."""
    asked = words(text)
    marked = [(w, i < named) for i, w in enumerate(asked) if w not in FILLERS] or [(w, False) for w in asked]
    kept = [w for w, _own in marked]
    terms = []
    for w in kept:
        ways = sorted({w} | _ALSO.get(w, set()))
        if _plain(w):                      # "mcdonalds" is McDonald's, "outlet" is Outlets
            ways += [w[:-1], f"{w[:-1]} s"] if _fold(w) != w else [w + "s"]
        terms.append("(" + " OR ".join(f'"{x}"' for x in ways) + ")" if len(ways) > 1 else f'"{w}"')
    if not terms:
        return "", []
    head = [t for t, (_w, own) in zip(terms, marked) if own]
    if head:
        tail = [t for t, (_w, own) in zip(terms, marked) if not own]
        return f"(name : ({' AND '.join(head)}))" + (f" AND ({' AND '.join(tail)})" if tail else ""), kept
    return f"({' AND '.join(terms)}) AND (name : ({' OR '.join(terms)}))", kept


def street_part(asked: list[str], first: int = 0) -> int:
    """How many of an ask's leading words are a house number and its street:
    the words before the first comma (*first* of them), else through the
    last street word and a direction after it ("1420 N Main St", "401 4th St
    NE"). 0 when the ask does not open with a number or names no street
    ("7 eleven")."""
    if not asked or not NUMBER.match(asked[0]):
        return 0
    if 1 < first <= len(asked):
        return first
    last = max((i for i, w in enumerate(asked) if _ONE.get(w, w) in STREET_WORDS), default=0)
    if last < 1:
        return 0
    if last + 1 < len(asked) and _ONE.get(asked[last + 1], asked[last + 1]) in DIRECTIONS:
        last += 1
    return last + 1


def _rows(db: sqlite3.Connection, where: str, args: list[Any], near: Point, key: str,
          numbered: bool) -> tuple[list[dict[str, Any]], bool]:
    """The rows a query gives, nearest first, and whether the read was cut
    short. With no house number in the ask an address is not an answer."""
    sql = f"SELECT p.name, p.key, p.kind, p.lat, p.lon FROM {where}"
    if not numbered:
        sql += " AND p.kind != 'address'"
    got = db.execute(sql + f" LIMIT {FETCH_MAX}", args).fetchall()
    same = loose_key(key)
    rows = [{"name": n, "key": k, "kind": kind, "lat": la, "lon": lo, "exact": loose_key(k) == same,
             "m": metres(near, (la, lo))} for n, k, kind, la, lo in got]
    rows.sort(key=lambda r: r["m"])
    return rows, len(got) >= FETCH_MAX


def _thin(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """The first *limit* rows that are different places: one street is one
    answer (its nearest stretch), and two rows of one name on one spot (a
    shop mapped as a point and as its building) are one place."""
    out: list[dict[str, Any]] = []
    for r in rows:
        same = next((i for i, o in enumerate(out)
                     if r["key"] == o["key"] and (r["kind"] == "street" == o["kind"] or
                                                  metres((r["lat"], r["lon"]), (o["lat"], o["lon"])) <= SAME_M)), None)
        if same is not None:
            # a town and a thing of its name on its spot (the station, an artwork called Naperville):
            # the town is the row kept, so the town's size can count (speak-easy #27, 2026-12-14)
            if r["kind"] in TOWN_KINDS and out[same]["kind"] not in TOWN_KINDS:
                out[same] = r
            continue
        out.append(r)
        if len(out) >= limit:
            break
    return out


def _exact(db: sqlite3.Connection, key: str, near: Point, limit: int, numbered: bool) -> list[dict[str, Any]]:
    """The rows of exactly the name asked (a plural or possessive s aside), nearest first."""
    keys = keys_like(key)
    rows, _cut = _rows(db, f"place p WHERE p.key IN ({','.join('?' * len(keys))})", list(keys), near, key, numbered)
    return _thin([r for r in rows if r["exact"]], limit)


def _search(db: sqlite3.Connection, match: str, key: str, near: Point, limit: int,
            numbered: bool) -> list[dict[str, Any]]:
    """The places that match, best first.

    A place of exactly the name asked is the answer, wherever it is: alone,
    or the nearest of them when the name is a chain's or several towns' (a
    mall 560 km off is what "mall of america" asks for, not the antique malls
    nearby that share two of its words; read 2026-12-12). A chain's name is
    several places, and its branches go by longer names: the nearest of those
    stand beside it ("cvs" is a CVS Pharmacy round the corner, not the one
    shop named "CVS" 40 km off; :func:`_branches`). The name asked is
    its letters: "mcdonalds" is McDonald's. A name that is only the ask's
    plural or possessive, or the ask without its s, is found and counts as
    nearer, but is not by itself the answer wherever it is: "wells" is not a
    well 14 km off when Wells Street is round the corner, nor "randall" a
    shop called Randall's two towns away. An ask that ends in a street word
    asks for a street, and exactness there only counts as nearness, since
    "State Street" is "North State Street" on the map.

    Otherwise the nearest that hold its words, looked for in widening boxes
    around *near* so a common name ("Main Street") never reads the whole
    index. Within them: rows whose own name holds every word asked come
    first (streets before the rest for a street ask), then the ones that
    needed the street or town beside the name."""
    street_ask = _street_ask(key, numbered)
    exact = _exact(db, key, near, limit, numbered)
    if not street_ask:
        named = [r for r in exact if r["kind"] != "street"]
        letters = key.replace(" ", "")
        if any(r["key"].replace(" ", "") == letters for r in named):
            # a chain asked by its short name: its branches go by longer names that start with it
            # ("cvs" is mostly "CVS Pharmacy", "walmart" "Walmart Supercenter"), so the nearest of
            # those stand beside the places of exactly the name (speak-easy #27, review 2026-12-14)
            # (never a town's: "Peoria Packing" is not a branch of Peoria; nor a part of a town's:
            # "Old Town Barbershop" is not a branch of Old Town)
            # (only for a name that is several places, as a chain's is: one park is its own answer)
            # (a town counts when its name is the letters asked: "caseys" finds the town of Casey
            # too, by its s, and Casey is no reason "caseys" has no branches; review 2026-12-14)
            chain = len(named) >= 2 and not any(
                r["kind"] in TOWNS_PROPER and r["key"].replace(" ", "") == letters for r in named)
            branches = _branches(db, key, near, limit, named) if chain else []
            return _thin(sorted(named + branches, key=lambda r: r["m"]), limit) if branches else named
    wanted = set(loose_key(key).split())

    def tier(r: dict[str, Any]) -> int:
        whole = wanted <= set(loose_key(r["key"]).split())
        if not whole:
            return 2
        return 0 if (r["kind"] == "street" or not street_ask) else 1

    def best(r: dict[str, Any]) -> tuple[int, float]:
        return tier(r), r["m"] * (EXACT_NEAR if r["exact"] else 1.0)

    width = math.cos(math.radians(near[0])) or 1e-6
    loose: list[dict[str, Any]] = []
    for ring in (*RINGS_DEG, None):
        where = "place_fts f JOIN place p ON p.id = f.rowid WHERE place_fts MATCH ?"
        args: list[Any] = [match]
        if ring is not None:
            where += " AND p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ?"
            args += [near[0] - ring, near[0] + ring, near[1] - ring / width, near[1] + ring / width]
        rows, cut = _rows(db, where, args, near, key, numbered)
        loose = _thin(sorted(rows, key=best), limit)
        if ring is None:
            break
        edge_m = math.radians(ring) * EARTH_M
        if len(loose) >= limit and not cut and all(tier(r) == 0 and r["m"] <= edge_m for r in loose):
            break                          # a full hand of the best kind, all nearer than the box's edge
    out = _thin(sorted(exact + loose, key=best), limit)
    if exact and not any(r["exact"] for r in out):
        out[-1] = exact[0]                 # a street of exactly that name is always among the choices
    return out


CHAIN_RINGS_DEG = (0.25, 1.0, 4.0)       # boxes a chain's branches are looked for in, nearest first
SAME_SITE_M = 500.0                      # a longer name this near a place of exactly the name is part of it
# A name one of these goes by is that place, never a chain: a town, and a part of one (a suburb, a
# neighbourhood, a quarter: Old Town, Bucktown, Lincoln Square). Not a hamlet that shares a name.
TOWNS_PROPER = frozenset({"city", "town", "village", "borough", "municipality", "suburb", "neighbourhood", "quarter"})


CHAIN_MIN = 10                           # a longer name is a chain's branch when this many places carry it …
CHAIN_SHARE = 0.25                       # … and at least this share of as many as carry the name itself


def _chain_names(db: sqlite3.Connection, prefixes: set[str]) -> set[str]:
    """The longer names under *prefixes* that are a chain's own: carried by
    :data:`CHAIN_MIN` places or more, and by at least :data:`CHAIN_SHARE` as
    many as carry the name itself. "cvs pharmacy" (2,546 against 12 named
    "cvs"), "walmart supercenter", "casey s general store", "holiday inn
    express" are; a one-off that starts with the word is not, nor a thing
    many places of the name happen to have ("ymca child care", 22 against
    365 YMCAs; "midway park"; "salvation army church"; review 2026-12-14,
    speak-easy #27)."""
    keys = sorted(prefixes)
    marks = ",".join("?" * len(keys))
    itself = db.execute(f"SELECT count(*) FROM place WHERE key IN ({marks}) AND kind NOT IN ('street', 'address')",
                        keys).fetchone()[0]
    floor = max(CHAIN_MIN, CHAIN_SHARE * itself)
    names: set[str] = set()
    for prefix in keys:
        names |= {k for k, _n in db.execute(
            "SELECT key, count(*) FROM place WHERE key >= ? AND key < ? AND kind NOT IN ('street', 'address') "
            "GROUP BY key HAVING count(*) >= ?", [prefix + " ", prefix + " \uffff", floor]).fetchall()}
    return names


def _branches(db: sqlite3.Connection, key: str, near: Point, limit: int,
              named: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The nearest branches of a chain asked by its short name: places whose
    name is the name asked and more, where that longer name is itself a
    chain's (:func:`_chain_names`: "cvs pharmacy" for "cvs"). Looked for
    under the key typed and under the keys of the places it matched, so
    "caseys" finds "Casey's General Store" by the match "casey s". Not a
    street or an address, and not part of a place of exactly the name (the
    mall's own transit station, the store's own pharmacy, within
    :data:`SAME_SITE_M`). Read on the key's own index."""
    names = sorted(_chain_names(db, {key, *(r["key"] for r in named)}))[:200]
    if not names:
        return []
    width = math.cos(math.radians(near[0])) or 1e-6
    marks = ",".join("?" * len(names))
    for ring in CHAIN_RINGS_DEG:
        got = db.execute(
            f"SELECT name, key, kind, lat, lon FROM place WHERE key IN ({marks}) "
            f"AND kind NOT IN ('street', 'address') AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? "
            f"LIMIT {FETCH_MAX}",
            [*names, near[0] - ring, near[0] + ring, near[1] - ring / width, near[1] + ring / width]).fetchall()
        rows = [{"name": n, "key": k, "kind": kind, "lat": la, "lon": lo_, "exact": False, "m": metres(near, (la, lo_))}
                for n, k, kind, la, lo_ in got]
        rows = [r for r in rows if not any(metres((r["lat"], r["lon"]), (o["lat"], o["lon"])) <= SAME_SITE_M
                                           for o in named)]
        if rows:
            return _thin(sorted(rows, key=lambda r: r["m"]), limit)
    return []


def _street_ask(key: str, numbered: bool) -> bool:
    asked = key.split()
    return bool(asked) and not numbered and asked[-1] in STREET_WORDS


def _numbered(asked: list[str]) -> bool:
    return any(NUMBER.match(w) for w in asked)


def _road_numbers(asked: list[str]) -> set[int]:
    """Where in an address's words a number is its road's own: straight after
    a road word ("99999 Route 34", "US 34", "IL 59", "I 55", "County Road
    12"). Two letters that are also a street's word or a direction (Ct, Mt,
    NE) are a state's only straight after the house number: "12 Oak Ct 4" is
    unit 4 on Oak Court."""
    out: set[int] = set()
    for i in range(2, len(asked)):
        if not NUMBER.match(asked[i]):
            continue
        word = asked[i - 1]
        one = _ONE.get(word, word)
        if (one in ROAD_WORDS
                or (word in STATE_LETTERS and (word not in _ALSO or i == 2))
                or (one == _ONE.get("road", "road") and asked[i - 2] in ROAD_OF)):
            out.add(i)
    return out


def _house_int(word: str) -> Optional[int]:
    """The integer part of a house number token ("1420" -> 1420, "12b" -> 12), else None."""
    if not word or not NUMBER.match(word):
        return None
    m = re.match(r"(\d+)", word)
    return int(m.group(1)) if m else None


def _search_kind(db: sqlite3.Connection, match: str, key: str, near: Point, limit: int,
                 kind: str, reach: Optional[float] = None) -> list[dict[str, Any]]:
    """Rows of one *kind* (``'street'`` or ``'address'``) matching *match*,
    within *reach* of *near* when given, else in widening rings."""
    same = loose_key(key)
    width = math.cos(math.radians(near[0])) or 1e-6

    def fetch(box: Optional[tuple[float, float]]) -> tuple[list[dict[str, Any]], bool]:
        # "+p.kind": the full-text match is read first and each row then looked up by its id, as
        # :func:`_rows` reads. Written "p.kind = ?", the read starts from the index on kind and
        # walks every street (or every address) of the map in that band of latitude, asking the
        # full-text index about each one: seconds, where the match itself is a handful of rows
        # (ran on a map of 1.6 million addresses; speak-easy #54, review 2026-12-15)
        where = "place_fts f JOIN place p ON p.id = f.rowid WHERE place_fts MATCH ? AND +p.kind = ?"
        args: list[Any] = [match, kind]
        if box is not None:
            dlat, dlon = box
            where += " AND p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ?"
            args += [near[0] - dlat, near[0] + dlat, near[1] - dlon, near[1] + dlon]
        got = db.execute(f"SELECT p.name, p.key, p.kind, p.lat, p.lon FROM {where} LIMIT {FETCH_MAX}", args).fetchall()
        rows = [{"name": n, "key": k, "kind": kd, "lat": la, "lon": lo, "exact": loose_key(k) == same,
                 "m": metres(near, (la, lo))} for n, k, kd, la, lo in got]
        if reach is not None:
            rows = [r for r in rows if r["m"] <= reach]
        rows.sort(key=lambda r: r["m"] * (EXACT_NEAR if r["exact"] else 1.0))
        return rows, len(got) >= FETCH_MAX

    if reach is not None:
        dlat = math.degrees(reach / EARTH_M) + 0.01
        rows, _cut = fetch((dlat, dlat / width))
        return rows
    rows = []
    for ring in (*RINGS_DEG, None):
        box = None if ring is None else (ring, ring / width)
        rows, cut = fetch(box)
        if ring is None:
            break
        edge_m = math.radians(ring) * EARTH_M
        if kind == "address":
            if rows and not cut:
                break
        else:
            thinned = _thin(rows, limit)
            if len(thinned) >= limit and not cut and all(r["m"] <= edge_m for r in thinned):
                break
    return rows


def _has_name(asked: list[str]) -> bool:
    """Whether these words name a street or a place: one of them is neither a
    house number nor a direction. "875 N" names nothing; "875 N Kell" does."""
    return any(not NUMBER.match(w) and _ONE.get(w, w) not in DIRECTIONS for w in asked)


def without_tail(asked: list[str], own: frozenset[int] = frozenset()) -> tuple[list[str], str]:
    """An ask's words without what trails an address and is in no row — the
    country, the ZIP (and its +4), the state by name or by its two letters —
    and the ZIP. Two letters that are a street's own word ("Oak Ct") or a
    direction after one ("4th St NE") are a state only after a comma (*own*:
    the places in *asked* of words that stand alone between commas); "Omaha
    NE" is Nebraska. A state is the street's own name when nothing but a
    number and a direction would be left of the ask ("875 North Michigan",
    "200 E Ohio", "1200 E New York"), and stays. At least one word is always
    left."""
    left, found = list(asked), ""
    for country in COUNTRIES:
        n = len(country)
        if len(left) > n and tuple(left[-n:]) == country:
            left = left[:-n]
            break
    if len(left) > 2 and ZIP_PLUS.match(left[-1]) and ZIP.match(left[-2]):
        left = left[:-1]
    if len(left) > 1 and ZIP.match(left[-1]):
        found, left = left[-1], left[:-1]
    for n in (3, 2, 1):
        if len(left) > n and tuple(left[-n:]) in STATE_NAMES and _has_name(left[:-n]):
            return left[:-n], found
    if len(left) > 1 and left[-1] in STATE_LETTERS and _has_name(left[:-1]):
        last, before = left[-1], left[-2]
        street_word = _ONE.get(last, last) in STREET_WORDS or (last in _ALSO and _ONE.get(before, before) in STREET_WORDS)
        if (len(left) - 1) in own or not street_word:
            left = left[:-1]
    return left, found


def _zip_middle(db: sqlite3.Connection, code: str) -> Optional[Point]:
    """The middle of the rows that carry a ZIP, or None when too few do."""
    got = db.execute("SELECT p.lat, p.lon FROM place_fts f JOIN place p ON p.id = f.rowid "
                     f"WHERE place_fts MATCH ? LIMIT {ZIP_ROWS}", [f'more : "{code}"']).fetchall()
    if len(got) < ZIP_ROWS_MIN:
        return None
    lats, lons = sorted(r[0] for r in got), sorted(r[1] for r in got)
    return lats[len(lats) // 2], lons[len(lons) // 2]


def _town(db: sqlite3.Connection, asked: list[str], last: int, near: Point) -> tuple[list[str], Optional[dict[str, Any]]]:
    """An ask's words without the town they end in, and the town: the words
    after the last comma (*last* of them; 0 with no comma), else the last one
    to three words, when a town of that name is on the map. Of several towns
    of one name, the nearest to *near*, a bigger one counting as nearer
    (:func:`_town_first`). Something is always left to ask for: a town asked
    for by itself is no address, and with no comma a town's name that would
    leave only a number and a direction is the street's own ("500 W Galena",
    "1060 West Addison")."""
    for n in ([last] if 0 < last < len(asked) else []) + [n for n in range(TOWN_WORDS_MAX, 0, -1) if n != last]:
        if n >= len(asked):
            continue
        key = name_key(" ".join(asked[-n:]))
        if n != last and all(w in _ALSO or NUMBER.match(w) for w in key.split()):
            continue                       # "Lake St N", "Oak Blvd": a street's own last word, not the hamlet North
        if n != last and not _has_name(asked[:-n]):
            continue                       # "500 W Galena": the street's own name, not the city it is named for
        kinds = TOWN_KINDS if n == last else TOWN_KINDS_UNSAID
        got = db.execute(
            f"SELECT name, kind, lat, lon FROM place WHERE key = ? AND kind IN ({','.join('?' * len(kinds))})",
            [key, *kinds]).fetchall()
        if got:
            name, kind, lat, lon = min(got, key=lambda r: _town_first(r[1], metres(near, (r[2], r[3]))))
            return asked[:-n], {"name": name, "kind": kind, "at": (lat, lon),
                                "reach": TOWN_REACH_M.get(kind, TOWN_REACH_DEFAULT_M)}
    return asked, None


def _town_first(kind: str, m: float) -> float:
    """What towns of one name are ordered by: how far, a city counting as
    several times nearer than a hamlet. The map's rows hold no state, so
    this is what tells Springfield the capital from Springfield the village
    when the asker is between them."""
    return m / TOWN_PULL.get(kind, 1.0)


def find_places(text: str, near: Point, limit: int = 5, *, path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Places on this box's map that match *text*, best first:
    ``[{"name": …, "lat": …, "lon": …}]``, at most *limit* — a place of
    exactly the name asked (alone, or the nearest of them), else the nearest
    that hold its words.

    The ask is tried as written first. An address written whole ("121 N
    LaSalle St, Chicago, IL 60602") is then asked without its state and
    country, and its town or ZIP becomes where to look rather than words a
    row must hold: the street and number are looked for around the town's
    own point. A house number the map does not hold is asked again without
    it, so the street answers — the street in that town, when a town was
    said; with a town and no street word, a place there whose whole name is
    the ask ("5 lanterns" is Five Lanterns) answers before a street does. A road's
    own number ("Route 34") is no house number and stays in that ask.
    :class:`NoIndex` when the index has not been built."""
    path = Path(path) if path is not None else index_path()
    if not path.is_file():
        raise NoIndex("no place index on this box")
    parts = [words(p) for p in str(text or "").split(",")]
    parts = [p for p in parts if p]
    full = [w for p in parts for w in p]
    if not match_of(" ".join(full))[0]:
        return []
    own, at = set(), 0
    for p in parts:
        if len(p) == 1:
            own.add(at)
        at += len(p)
    bare, code = without_tail(full, frozenset(own))
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)

    first_part = len(parts[0]) if len(parts) > 1 else 0

    def ask(asked: list[str], around: Point = near, reach: Optional[float] = None,
            exact_only: bool = False) -> list[dict[str, Any]]:
        said = " ".join(asked)
        match, kept = match_of(said, street_part(asked, first_part))
        if not match:
            return []
        if exact_only:
            rows = [r for r in _exact(db, name_key(said), around, limit, False) if r["kind"] != "street"]
        else:
            rows = _search(db, match, name_key(said), around, limit, _numbered(kept))
        return rows if reach is None else [r for r in rows if r["m"] <= reach]

    def towns(asked: list[str]) -> list[dict[str, Any]]:
        """The towns of exactly this name, the likeliest first."""
        rows = _exact(db, name_key(" ".join(asked)), near, limit * 4, False)
        return sorted((r for r in rows if r["kind"] in TOWN_KINDS), key=lambda r: _town_first(r["kind"], r["m"]))[:limit]

    def first(*tries: Any) -> list[dict[str, Any]]:
        for attempt in tries:
            rows = attempt()
            if rows:
                return rows
        return []

    try:
        middle = _zip_middle(db, code) if code else None
        # how many of the bare ask's last words stood after its last comma. The
        # state, ZIP and country set aside may be all that stood after the ask's
        # own last comma ("…, Harlow, IL"): the town is then the part before it
        left, held = len(bare), []
        for p in parts:
            held.append(min(len(p), left))
            left -= held[-1]
        held = [n for n in held if n]
        tail_words = held[-1] if len(held) > 1 else 0
        core, town = _town(db, bare, tail_words, middle or near)
        if town is not None:
            where, reach = town["at"], town["reach"]
        elif middle is not None:
            where, reach = middle, ZIP_REACH_M
        else:
            where, reach = near, None
        placed = reach is not None
        rest = [w for w in core if not NUMBER.match(w)]
        house = _numbered(core) and bool(rest)
        asked_num = _house_int(core[0]) if core else None
        # The street alone, marked approximate, answers an ask that reads as an address: it opens
        # with the house number, and it says its town or ZIP, names a street word, or goes on
        # with a direction ("9999 Ridge, Harlow", "9999 Ridge Ave", "9999 W Ridge"). "9 round",
        # "7 gables" and "gate 9" hold a number and are no address: asked without the number they
        # find the place, as before
        addressed = house and asked_num is not None and (
            placed or street_part(core) > 0
            or (len(core) > 2 and _ONE.get(core[1], core[1]) in DIRECTIONS))
        # With its town said and no street word, the number may be a name's own first word, which
        # the map writes out: "5 lanterns, Naperville" is the Five Lanterns there. A place in the town's own
        # reach whose name is the whole ask, "5" read as "five", answers before any street and is
        # not marked: it is what was asked (xlii-desk on speak-easy #54, 2026-12-15)
        spelled = [NUMBER_WORDS.get(w, w) for w in core[:1]] + core[1:]
        named = spelled != core and street_part(core) == 0
        # What the street retry asks for: the ask without its house number. A road's own number
        # stays ("99999 Route 34" asks Route 34, never whichever Route is nearest); any other
        # second number is a unit's and goes (xlii-desk on speak-easy #54, 2026-12-15)
        roads = _road_numbers(core)
        street_rest = [w for i, w in enumerate(core) if i in roads or not NUMBER.match(w)]

        def ask_street(asked: list[str], around: Point = near, bound: Optional[float] = None) -> list[dict[str, Any]]:
            """Number-dropped fallback when a house number is not on the map:
            matching street row(s) alone, else the nearest held house number
            per matching street — marked approximate, never a park or shop."""
            said = " ".join(asked)
            match, _kept = match_of(said, len(asked))
            if not match:
                return []
            key = name_key(said)
            streets = _thin(_search_kind(db, match, key, around, limit, "street", bound), limit)
            if streets:
                return [{**r, "approximate": True} for r in streets]
            addrs = _search_kind(db, match, key, around, limit, "address", bound)
            if not addrs:
                return []
            own = [w for w in asked if NUMBER.match(w)]      # the road's own number, when the ask has one
            by_street: dict[str, dict[str, Any]] = {}
            for r in addrs:
                parts_k = r["key"].split(None, 1)
                if len(parts_k) != 2:
                    continue
                num, skey = _house_int(parts_k[0]), parts_k[1]
                if any(w not in skey.split() for w in own):
                    continue                   # that number is this row's house number, on a road of another name
                diff = abs(num - asked_num) if (asked_num is not None and num is not None) else float("inf")
                score = (int(r["m"] // TOWN_REACH_DEFAULT_M), diff, r["m"])
                prev = by_street.get(skey)
                if prev is None or score < prev["_score"]:
                    by_street[skey] = {**r, "_score": score}
            picked = sorted(by_street.values(), key=lambda r: (r["m"], r["_score"]))[:limit]
            return [{k: v for k, v in r.items() if k != "_score"} | {"approximate": True} for r in picked]

        # the ask as written, and without its state: near the asker, so never the
        # bare street of an ask that said where by its ZIP alone
        as_written = [lambda: ask(full)] + ([lambda: ask(bare)] if bare != full and (bare != core or not placed) else [])
        if not placed and house:
            found = first(*as_written, *([lambda: ask_street(street_rest)] if addressed else []), lambda: ask(rest))
        elif not placed:
            found = first(
                # "Springfield, IL": a town's own name once its state is set aside. Not after "of" or
                # "and": "University of Illinois" is no hamlet called University, in Illinois
                *([lambda: ask(full, exact_only=True)] if bare != full else []),
                *([lambda: towns(bare)] if bare != full and bare[-1] not in FILLERS else []),
                *as_written)
        elif house:
            found = first(
                *as_written,
                lambda: ask(core, where, reach),                      # the number and street, around the town
                *([lambda: ask(spelled, where, reach, exact_only=True)] if named else []),   # "5 lanterns": the Five Lanterns there
                *([lambda: ask_street(street_rest, where, reach),     # the map has no such number: the street there
                   lambda: ask_street(street_rest, where, reach * PAST_TOWN)]   # or just past the town's edge
                  if addressed else []),
                lambda: ask(rest, where, reach),                      # no such street: a park/place of that name
                *([lambda: ask([w for w in bare if not NUMBER.match(w)])] if bare != core else []),
                lambda: ask(rest, where, reach * PAST_TOWN))
        else:
            found = first(
                lambda: ask(full, exact_only=True),         # the whole ask is a place's name ("University of Chicago")
                *([lambda: ask(bare, exact_only=True)] if bare not in (full, core) else []),
                *([lambda: ask(core, where, reach)] if _street_ask(name_key(" ".join(core)), False) else []),
                lambda: ask(core, where, reach, exact_only=True),   # a place of that name, in that town
                *as_written,
                lambda: ask(core, where, reach),
                lambda: ask(core, where, reach * PAST_TOWN))
    finally:
        db.close()
    return [{"name": r["name"], "lat": r["lat"], "lon": r["lon"], "kind": r.get("kind", ""),
             **({"approximate": True} if r.get("approximate") else {})} for r in found]


# What people call a kind of place → the map's own words for it. A word not
# here is taken as the map's own (``pharmacy``, ``library``, ``car_wash``).
KINDS: dict[str, tuple[str, ...]] = {
    "gas": ("fuel",), "gas station": ("fuel",), "fuel": ("fuel",), "petrol": ("fuel",),
    "food": ("restaurant", "fast_food", "cafe"), "restaurant": ("restaurant",), "fast food": ("fast_food",),
    "coffee": ("cafe",), "cafe": ("cafe",), "bar": ("bar", "pub"),
    "grocery": ("supermarket", "convenience", "greengrocer"), "groceries": ("supermarket", "convenience", "greengrocer"),
    "supermarket": ("supermarket",), "hardware": ("hardware", "doityourself"), "hardware store": ("hardware", "doityourself"),
    "pharmacy": ("pharmacy", "chemist"), "hospital": ("hospital",), "bank": ("bank",), "atm": ("atm", "bank"),
    "hotel": ("hotel", "motel"), "park": ("park",), "charging": ("charging_station",), "parking": ("parking",),
    "post office": ("post_office",), "library": ("library",), "rest area": ("rest_area", "services"),
    "city hall": ("townhall",), "town hall": ("townhall",), "village hall": ("townhall",),
}
KIND_ROWS_MAX = 20_000


def kinds_of(word: str) -> tuple[str, ...]:
    """The map's kinds for what was asked: "gas" is ``fuel``; a word the table
    does not hold is tried as the map's own."""
    asked = " ".join(str(word or "").casefold().split())
    return KINDS.get(asked) or KINDS.get(asked.rstrip("s")) or ((_slug_kind(asked),) if _slug_kind(asked) else ())


def _slug_kind(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")[:40]


def ensure_kind_index(path: Optional[Path] = None) -> bool:
    """Add the by-kind index to an index built before it existed. True when
    it is there afterwards."""
    path = Path(path) if path is not None else index_path()
    if not path.is_file():
        return False
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE INDEX IF NOT EXISTS place_kind ON place(kind, lat)")
        db.commit()
        return True
    except sqlite3.Error:
        return False
    finally:
        db.close()


def find_kind(kinds: Iterable[str], near: Point, radius_m: float, limit: int = 25, *,
              path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Places of the given *kinds* within *radius_m* of *near*, nearest
    first: ``[{"name", "kind", "lat", "lon", "m"}]``. :class:`NoIndex` when
    the index has not been built."""
    path = Path(path) if path is not None else index_path()
    if not path.is_file():
        raise NoIndex("no place index on this box")
    wanted = [k for k in dict.fromkeys(kinds) if k][:8]
    if not wanted:
        return []
    dlat = math.degrees(radius_m / EARTH_M)
    dlon = dlat / (math.cos(math.radians(near[0])) or 1e-6)
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = db.execute(
            f"SELECT name, key, kind, lat, lon FROM place WHERE kind IN ({','.join('?' * len(wanted))}) "
            f"AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? LIMIT {KIND_ROWS_MAX}",
            [*wanted, near[0] - dlat, near[0] + dlat, near[1] - dlon, near[1] + dlon]).fetchall()
    finally:
        db.close()
    found = [{"name": n, "key": k, "kind": kind, "lat": la, "lon": lo, "exact": False, "m": metres(near, (la, lo))}
             for n, k, kind, la, lo in rows]
    found = [r for r in sorted(found, key=lambda r: r["m"]) if r["m"] <= radius_m]
    return [{k: r[k] for k in ("name", "kind", "lat", "lon", "m")} for r in _thin(found, limit)]


def index_facts(path: Optional[Path] = None) -> dict[str, str]:
    """What the index says of itself (when built, from what, how many rows); ``{}`` with none."""
    path = Path(path) if path is not None else index_path()
    if not path.is_file():
        return {}
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {str(k): str(v) for k, v in db.execute("SELECT key, value FROM meta")}
    except sqlite3.Error:
        return {}
    finally:
        db.close()


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "build":
        src = args[1]
        stream = sys.stdin if src == "-" else open(src, encoding="utf-8", errors="replace")  # noqa: SIM115
        try:
            counts = build_index(stream, source="stdin" if src == "-" else Path(src).name)
        finally:
            if stream is not sys.stdin:
                stream.close()
        print(f"{index_path()}: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
        return 0
    if len(args) == 4 and args[0] == "find":
        try:
            near = (float(args[2]), float(args[3]))
            rows = find_places(args[1], near)
        except (ValueError, NoIndex) as e:
            print(str(e), file=sys.stderr)
            return 2
        for r in rows:
            approx = "  [approximate]" if r.get("approximate") else ""
            print(f"{metres(near, (r['lat'], r['lon'])) / 1000:8.1f} km  {r['name']}{approx}  ({r['lat']}, {r['lon']})")
        return 0 if rows else 1
    print('usage: python -m xlii.maps_places build <features.geojsonseq | ->\n'
          '       python -m xlii.maps_places find "<words>" <lat> <lon>', file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
