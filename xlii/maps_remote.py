"""The maps seat's wire (proposals/maps-seat.md): the maps widget in Mojo
asks for a route, the seat answers it on this box.

Mojo's maps widget (xlii-mojo, ``widgets/maps/``) lives in the seat's own
chat. An ask is one OMEMO-encrypted chat message on the widget's
``<thread>``, body one line of JSON with ``"maps": 1``; the answer goes back
the same way. Unlike dj's remote it is never a WebXDC update: Cheogram sends
those unencrypted, and this channel says where the owner is and is going.

Typed text at the maps seat is the geographer's own turn, through its
hands (:mod:`xlii.atlas_hands`: names, never numbers); a location the owner
shares in the chat is taken by code (:func:`told`).

It is one of the wires of :mod:`xlii.widget_wire`, which holds the door every
wire seat shares (after the house's gate: OMEMO, a trusted device, the
allowlist, the rate limit) and calls :func:`run` here — code, never a seat
turn, so no brain is handed a destination and no job record keeps one. The
only thing kept is the owner's named places (:func:`places_path`). The audit
says what happened and never where: :func:`run`'s words are "route ok 18.4
km 21 min", not the ask's text, a name or a coordinate.

Finding the route and finding a place are :mod:`xlii.maps_route`'s two calls
on this box; :func:`fit` thins a route's line until the answer is under the
wire's size cap.
"""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

from xlii import maps_route
from xlii.maps_route import Point
from xlii.widget_wire import body_of, dress, size_of  # noqa: F401 — the wire's own, kept under this name too

PROTO = 1                                   # the body's ``maps`` field
MAPS_SEATS = frozenset({"atlas"})           # the seats whose mouth answers the maps wire
CMDS = ("hello", "route", "name", "places", "near", "along", "trip")
CAN = ["route", "name", "places", "near", "along", "trip"]
ASK_MAX = 4000                              # bytes of an ask's body; a longer one is not an ask
ANSWER_MAX = 40_000                         # bytes of an answer's body
TEXT_MAX = 200                              # chars of a destination as typed
NAME_MAX = 60                               # chars of a named place's name
ID_MAX = 40
SAY_MAX = 120                               # chars of one step's words
PLACES_MAX = 100                            # named places kept
CHOICES_MAX = 5
FOUND_MAX = 8                               # places one near or along answers
MINUTES_DEFAULT = 15
STOPS_MAX = 12                              # stops one trip visits (atlas's hands take as many)
PLAN_WAIT_S = 25.0                          # the engine's time; the wire promises an answer inside 30 s
THIN_M = 2.0                                # a line is thinned this much before it is sent at all …
THIN_MAX_M = 500.0                          # … and at most this much to fit; past it the route is too long to send
# A location the owner shares from the app (attach → location) is a geo URI
# as the whole body (RFC 5870: ``geo:<lat>,<lon>[,<alt>][;params][?z=…]``).
_GEO = re.compile(r"^geo:(-?\d{1,3}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)(?:,-?\d+(?:\.\d+)?)?(?:;[^?\s]*)?(?:\?\S*)?$", re.I)
SHARED_LINE = 'That is "here" for the next fifteen minutes.'
SHARED_TURN_TASK = (
    "The owner shared a location from their phone. "
    "Confirm briefly and offer to help with places or directions from here."
)


def shared_location(body: str) -> Optional[Point]:
    """The point when *body* is a location shared from the app, else None."""
    m = _GEO.match((body or "").strip())
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def shared_line(until_ts: Optional[float] = None) -> str:
    """Confirmation line saying when ``here`` runs out (no coordinates)."""
    if until_ts is not None:
        try:
            until_s = time.strftime("%H:%M", time.localtime(until_ts))
            return f'That is "here" until {until_s} (fifteen minutes).'
        except (OSError, OverflowError, ValueError):
            pass
    return SHARED_LINE


def shared_point_context(point: Point, until_ts: Optional[float] = None) -> str:
    """One-turn brain context for a location the owner shared on purpose
    (speak-easy #83, owner 2026-12-20: option A). Never written to a log,
    tape, file, notes, memory, ticket or report."""
    lat, lon = float(point[0]), float(point[1])
    until_part = ""
    if until_ts is not None:
        try:
            until_part = f' until {time.strftime("%H:%M", time.localtime(until_ts))}'
        except (OSError, OverflowError, ValueError):
            until_part = ""
    return (
        "The owner shared a location on purpose from their phone for this one turn only: "
        f"{lat:.6f}, {lon:.6f}. "
        f'It is also saved as "here" for the map tools{until_part}. '
        "Use this point to answer this turn; never save it to notes, memory, or files."
    )


def with_expiry_line(reply: str, expiry_line: str, until_ts: Optional[float] = None) -> str:
    """Ensure *reply* tells the owner when ``here`` runs out."""
    text = (reply or "").strip()
    if not text:
        return expiry_line
    if until_ts is not None:
        try:
            if time.strftime("%H:%M", time.localtime(until_ts)) in text:
                return text
        except (OSError, OverflowError, ValueError):
            pass
    if expiry_line in text:
        return text
    return f"{text}\n{expiry_line}"


def told(body: str) -> Optional[tuple[str, str]]:
    """What the maps seat takes by code though it is no wire message: a
    location the owner shared on purpose (owner 2026-12-13, updated 2026-12-20
    speak-easy #83). It becomes ``here`` for the geographer's hands (kept in a
    house-only file for its remaining fifteen minutes across restarts); the
    confirmation and audit carry no coordinate. ``(reply, audit words)``, or
    None for anything else."""
    at = shared_location(body)
    if at is None:
        return None
    from xlii import atlas_hands

    until_ts = atlas_hands.set_here(at, shared=True)
    return shared_line(until_ts), "a shared location, kept as here"


def digest(seat: str) -> list[str]:
    """Lines for the start of the maps seat's run: whether ``here`` is held
    and until when — words and clock times only, never a coordinate."""
    if seat not in MAPS_SEATS:
        return []
    from xlii import atlas_hands
    from xlii.child_env import guest_turn

    if guest_turn():
        return []
    status = atlas_hands.here_status()
    if status is None:
        return []
    at_ts, until_ts, shared = status
    try:
        at_s = time.strftime("%H:%M", time.localtime(at_ts))
        until_s = time.strftime("%H:%M", time.localtime(until_ts))
    except (OSError, OverflowError, ValueError):
        return []
    if shared:
        return [f'the owner shared a location at {at_s}; it is "here" until {until_s}. Use here.']
    return [f'the maps page set "here" at {at_s}; it is "here" until {until_s}. Use here.']


# --------------------------------------------------------------------------- #
#  reading an ask
# --------------------------------------------------------------------------- #

def ask_of(body: str) -> Optional[dict[str, Any]]:
    """The ask when a decrypted *body* is a maps message — one JSON object
    with a ``maps`` field — else None. The version is :func:`handle`'s to
    check, so a newer page hears that this seat speaks ``maps: 1``."""
    text = (body or "").strip()
    if not text.startswith("{") or len(text.encode("utf-8", "replace")) > ASK_MAX:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) and "maps" in doc else None


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())[:limit]


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def point_of(value: Any) -> Optional[Point]:
    """``(lat, lon)`` from ``{"lat": …, "lon": …}`` when both are numbers on
    the globe, else None."""
    if not isinstance(value, dict):
        return None
    lat, lon = _number(value.get("lat")), _number(value.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


# --------------------------------------------------------------------------- #
#  the owner's named places — the only thing the seat keeps
# --------------------------------------------------------------------------- #

def places_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "maps" / "places.json"


def place_key(name: str) -> str:
    """How a name is matched: case and spacing aside, and without a leading
    "the" or "my" ("the shop" is "shop")."""
    words = " ".join(str(name or "").casefold().split())
    for lead in ("the ", "my "):
        if words.startswith(lead) and len(words) > len(lead):
            words = words[len(lead):]
    return words[:NAME_MAX]


def places() -> dict[str, dict[str, Any]]:
    """The named places by key: ``{"home": {"name": "Home", "lat": …, "lon": …}}``."""
    try:
        got = json.loads(places_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(got, dict):
        return {}
    return {k: v for k, v in got.items() if isinstance(v, dict) and point_of(v) is not None}


def _keep(rows: dict[str, dict[str, Any]]) -> None:
    from xlii.atomicio import write_text_atomic

    path = places_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(rows, indent=1, sort_keys=True) + "\n")


def set_place(name: str, at: Point) -> str:
    """Name a place, or move a name to a new place. Returns ``""``, or why not."""
    shown, key = _text(name, NAME_MAX), place_key(name)
    if not key:
        return "a place needs a name"
    rows = places()
    if key not in rows and len(rows) >= PLACES_MAX:
        return f"{PLACES_MAX} places are named already; forget one first"
    rows[key] = {"name": shown, "lat": round(at[0], 6), "lon": round(at[1], 6)}
    _keep(rows)
    return ""


def forget_place(name: str) -> bool:
    rows = places()
    if rows.pop(place_key(name), None) is None:
        return False
    _keep(rows)
    return True


def place_names() -> list[dict[str, str]]:
    """What ``places`` answers: the names, by name. Never where they are."""
    return [{"name": str(r.get("name") or k)} for k, r in sorted(places().items())]


# --------------------------------------------------------------------------- #
#  the answer
# --------------------------------------------------------------------------- #

def answer(ack: str, rid: str = "", **fields: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"maps": PROTO, "ack": ack}
    if rid:
        doc["id"] = rid
    doc.update(fields)
    return doc


def no(ack: str, rid: str, code: str, line: str) -> dict[str, Any]:
    """An ask that got no route: a short code the page branches on, and the
    sentence for the owner."""
    return answer(ack, rid, no=code, line=line)


def _span(m: float, units: str) -> str:
    if units == "mi":
        miles = m / 1609.344
        if miles < 0.1:
            return f"{int(round(m * 3.28084 / 10) * 10)} ft"
        return f"{miles:.1f} mi" if miles < 10 else f"{miles:.0f} mi"
    if m < 1000:
        return f"{int(round(m / 10) * 10)} m"
    return f"{m / 1000:.1f} km" if m < 10_000 else f"{m / 1000:.0f} km"


def _time(s: float) -> str:
    minutes = max(1, int(round(s / 60)))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def route_line(m: float, s: float, via: str = "", units: str = "km") -> str:
    """The sentence under a proposed route: "18 km, 21 min by Randall Rd"."""
    return f"{_span(m, units)}, {_time(s)}" + (f" by {via}" if via else "")


def _steps(raw: Any) -> list[dict[str, Any]]:
    out = []
    for row in raw if isinstance(raw, list) else []:
        at = point_of(row)
        if at is None:
            continue
        out.append({"m": int(_number(row.get("m")) or 0), "s": int(_number(row.get("s")) or 0),
                    "say": _text(row.get("say"), SAY_MAX), "lat": round(at[0], 6), "lon": round(at[1], 6)})
    return out


def fit(doc: dict[str, Any], points: list[Point], limit: int) -> bool:
    """Put the route's line into *doc* (``doc["route"]["line"]``), thinned
    until the whole answer is under *limit* bytes: :data:`THIN_M` always, then
    twice as much each try (each try thins what the one before left), to
    :data:`THIN_MAX_M`. False when even that does not fit — the route is too
    long to send."""
    tolerance = THIN_M
    while True:
        points = maps_route.thin(points, tolerance)
        doc["route"]["line"] = maps_route.encode_line(points)
        if size_of(doc) <= limit:
            return True
        if tolerance >= THIN_MAX_M:
            return False
        tolerance = min(THIN_MAX_M, tolerance * 2)


# --------------------------------------------------------------------------- #
#  where to: the owner's names first, then the box's own search
# --------------------------------------------------------------------------- #

def _named(name: str) -> Optional[dict[str, Any]]:
    row = places().get(place_key(name))
    if row is None:
        return None
    at = point_of(row)
    return None if at is None else {"name": str(row.get("name") or name), "lat": at[0], "lon": at[1]}


def where_to(to: Any, near: Point, *,
             find: Optional[Callable[..., list[dict[str, Any]]]] = None,
             kinds: bool = False) -> tuple[str, Any]:
    """What an ask's ``to`` is: ``("place", {name, lat, lon})`` for a point, a
    named place, or the one match; ``("choices", [{name, lat, lon, m_away}])``
    for more than one, in the search's own order (the nearest first, a place
    of exactly the name asked counting as nearer); ``("no", sentence)`` for
    none. Tier 1 is the owner's named places, tier 2 the search on this box."""
    if isinstance(to, dict):
        at = point_of(to)
        if at is not None:
            return "place", {"name": _text(to.get("name"), NAME_MAX), "lat": at[0], "lon": at[1]}
        name = _text(to.get("name"), NAME_MAX)
        hit = _named(name) if name else None
        return ("place", hit) if hit else ("no", "No place of yours goes by that name.")
    text = _text(to, TEXT_MAX) if isinstance(to, str) else ""
    if not text:
        return "no", "Say where to: a place, an address, or a name of yours."
    hit = _named(text)
    if hit:
        return "place", hit
    own = " ".join(_WORDS.findall(text))             # the word without its full stop: the page cuts a typed trip at
    if own.casefold() in OWN_WORDS:                  # "then", so "the bank then home." asks for "home."
        # the owner's own place, not a stranger's of that name ("At Home", "The Shop"): review 2026-12-14
        hit = _named(own)
        if hit:
            return "place", hit
        return "no", f"Nothing of yours is named \"{own}\" yet: name that place on the map, then ask again."
    try:
        found = (find or maps_route.find_places)(text, near, STOP_ROWS if kinds else CHOICES_MAX)
    except maps_route.Unavailable:
        return "no", ("Nothing of yours goes by that name, and this box cannot look places up yet: "
                      "name a place from the map, or long-press where to go.")
    rows = []
    for row in found if isinstance(found, list) else []:
        at = point_of(row)
        if at is not None:
            rows.append({"name": _text(row.get("name"), TEXT_MAX), "lat": round(at[0], 6), "lon": round(at[1], 6),
                         "m_away": int(maps_route.metres(near, at)),
                         **({"kind": _text(row.get("kind"), 20)} if kinds else {})})
    if not rows:
        return "no", "Nothing by that name on this box's map."
    if len(rows) == 1:
        return "place", {k: rows[0][k] for k in ("name", "lat", "lon")}
    return "choices", rows[:STOP_ROWS if kinds else CHOICES_MAX]


# --------------------------------------------------------------------------- #
#  one ask, answered
# --------------------------------------------------------------------------- #

def _route(ask: dict[str, Any], rid: str, *, plan: Optional[Callable[..., dict[str, Any]]],
           find: Optional[Callable[..., list[dict[str, Any]]]]) -> tuple[dict[str, Any], str]:
    """The answer to a ``route`` ask and its audit words. Runs off the loop."""
    frm = point_of(ask.get("from"))
    if frm is None:
        return no("route", rid, "bad-ask", "The ask did not say where from."), "bad-ask"
    profile = ask.get("profile", "auto")
    if profile not in maps_route.PROFILES:
        return no("route", rid, "bad-ask", "By car, on foot or by bike: auto, foot or bike."), "bad-ask"
    units = "mi" if ask.get("units") == "mi" else "km"
    try:
        from xlii import atlas_hands

        atlas_hands.set_here(frm)                   # "here" for the geographer's hands: a house-only file, minutes
    except Exception:  # noqa: BLE001 — the route does not wait on it
        pass
    kind, got = where_to(ask.get("to"), frm, find=find)
    if kind == "no":
        return no("route", rid, "not-found", got), "not-found"
    if kind == "choices":
        return answer("route", rid, line="Which one?", choices=got), f"choices {len(got)}"
    try:
        r = (plan or maps_route.route_plan)(frm, (got["lat"], got["lon"]), profile)
    except maps_route.Unavailable as e:
        return no("route", rid, "closed", f"{str(e)[:1].upper()}{str(e)[1:]}."), "closed"
    except maps_route.NoRoute as e:
        line = {"outside": "That is off the map this box holds.",
                "too-long": "That is further than this box plans a route for that way of travelling.",
                }.get(e.code, "No road gets there from here.")
        return no("route", rid, e.code, line), e.code
    except TimeoutError:
        return no("route", rid, "busy", "The route is taking too long; ask again."), "busy"
    m, s = float(_number(r.get("m")) or 0), float(_number(r.get("s")) or 0)
    points = maps_route.decode_line(str(r.get("line") or ""))
    if len(points) < 2:
        return no("route", rid, "no-route", "No road gets there from here."), "no-route"
    doc = answer("route", rid, at=int(time.time()),
                 route={"to": {"name": got["name"], "lat": round(got["lat"], 6), "lon": round(got["lon"], 6)},
                        "profile": profile, "m": int(m), "s": int(s), "line": "", "steps": _steps(r.get("steps"))},
                 line=route_line(m, s, _text(r.get("via"), NAME_MAX), units))
    if not fit(doc, points, ANSWER_MAX):
        return no("route", rid, "too-long", "That route is too long to send to the phone."), "too-long"
    return doc, f"ok {m / 1000:.1f} km {max(1, int(round(s / 60)))} min"


def _start(ask: dict[str, Any], ack: str, rid: str) -> tuple[Optional[Point], str, str, Optional[tuple[dict[str, Any], str]]]:
    """What every ask that plans from where the phone is needs: ``(from,
    profile, units, None)``, or a refusal as the last item. A good ``from``
    is "here" for atlas's hands, as on ``route``."""
    frm = point_of(ask.get("from"))
    if frm is None:
        return None, "", "", (no(ack, rid, "bad-ask", "The ask did not say where from."), "bad-ask")
    profile = ask.get("profile", "auto")
    if profile not in maps_route.PROFILES:
        return None, "", "", (no(ack, rid, "bad-ask", "By car, on foot or by bike: auto, foot or bike."), "bad-ask")
    try:
        from xlii import atlas_hands

        atlas_hands.set_here(frm)                   # a house-only file, minutes
    except Exception:  # noqa: BLE001 — the ask does not wait on it
        pass
    return frm, profile, "mi" if ask.get("units") == "mi" else "km", None


def _engine_no(ack: str, rid: str, e: Exception) -> tuple[dict[str, Any], str]:
    """An engine or index that could not answer, as the wire's refusal."""
    if isinstance(e, maps_route.NoRoute):
        line = {"outside": "That is off the map this box holds.",
                "too-long": "That is further than this box plans for that way of travelling.",
                }.get(e.code, "No road gets there from here.")
        return no(ack, rid, e.code, line), e.code
    if isinstance(e, TimeoutError):
        return no(ack, rid, "busy", "That is taking too long; ask again."), "busy"
    return no(ack, rid, "closed", "This box cannot look that up yet."), "closed"


def _kind(ask: dict[str, Any], ack: str, rid: str) -> tuple[str, Optional[tuple[dict[str, Any], str]]]:
    from xlii import maps_places

    kind = " ".join(_text(ask.get("kind"), 40).split())
    if not kind or not maps_places.kinds_of(kind):
        return "", (no(ack, rid, "bad-ask", "Say what kind of place: gas, food, coffee, grocery …"), "bad-ask")
    return kind, None


# A stop typed in words (speak-easy #27; the owner, 2026-12-14, of review's three ways: the box
# takes the nearest when the rest are far): the nearest place of that name is the stop when the next
# nearest is at least NEAR_RATIO times as far; closer than that, they are "about as near" and the
# owner is asked which. Past TAKE_WITHIN_M the next must be FAR_RATIO times as far: a far town is
# one place when its namesakes are much farther (Aurora, 55 km, against the next 600). Matches
# within SAME_SPOT_M of the nearest are one spot (a town and its own station). A word for a kind of
# place ("the bank", "gas") is any of that kind: the nearest within KIND_REACH_M, as ``near`` would
# answer. A word the owner means as a place of his own ("home", "the shop") is never a stranger's.
NEAR_RATIO = 1.5
STOP_ROWS = 12                                       # matches a typed stop is weighed among (route shows CHOICES_MAX)
TAKE_WITHIN_M = 50_000
FAR_RATIO = 3.0
SAME_SPOT_M = 1_500
KIND_REACH_M = 30_000
OWN_WORDS = frozenset({"home", "my home", "work", "my work", "the shop", "my shop", "the office", "my office",
                       "the house", "my house", "the garage", "my garage", "my place"})
_WORDS = re.compile(r"[^\W_]+")                       # letters and digits, as the search itself reads an ask
_KIND_LEAD = ("the ", "a ", "an ", "nearest ", "the nearest ", "closest ", "the closest ")
SAY_WHICH_MAX = 190                                  # the page shows 200 characters of a line


def _kind_word(text: str) -> tuple[str, ...]:
    """The map's kinds when *text* is a word for a kind of place ("the bank",
    "a gas station", "post office"); () for a name."""
    from xlii import maps_places

    said = " ".join(text.casefold().split())
    for lead in sorted(_KIND_LEAD, key=len, reverse=True):
        if said.startswith(lead):
            said = said[len(lead):]
            break
    return maps_places.KINDS.get(said) or maps_places.KINDS.get(said.rstrip("s")) or ()


def _say_which(said: str, names: list[str]) -> str:
    """The line for a stop that is more than one place, the ask first so a
    cut line still says it."""
    head = f"Say which \"{said}\" more closely"
    line = head + "."
    for i in range(len(names), 0, -1):
        cand = f"{head}: {', '.join(names[:i])}" + (" …" if i < len(names) else "")
        if len(cand) <= SAY_WHICH_MAX:
            line = cand
            break
    return line


def _one_place(value: Any, near: Point, *, find: Optional[Callable[..., list[dict[str, Any]]]]) -> tuple[Optional[dict[str, Any]], str]:
    """One place for a stop or an end: ``(place, "")``, or ``(None, why)``.
    A point and the owner's own names are themselves. A word for a kind of
    place is the nearest of that kind. A name that matches several places is
    the nearest when the rest are far (:data:`NEAR_RATIO`), and named back to
    be said more closely when two or more are about as near."""
    text = _text(value, TEXT_MAX) if isinstance(value, str) else ""
    if text and not _named(text):
        kinds = _kind_word(text)
        if kinds:
            from xlii import maps_places

            try:
                hits = maps_places.find_kind(kinds, near, KIND_REACH_M, 1)
            except maps_places.NoIndex:
                hits = []
            if hits:
                h = hits[0]
                return {"name": _text(h["name"], NAME_MAX) or text, "lat": h["lat"], "lon": h["lon"]}, ""
    kind, got = where_to(value, near, find=find, kinds=True)
    if kind == "place":
        return got, ""
    said = _text(value if isinstance(value, str) else (value or {}).get("name") if isinstance(value, dict) else "", 60)
    if kind == "choices":
        from xlii.maps_places import TOWN_KINDS, _town_first

        def reach(c: dict[str, Any]) -> float:
            """How far, a city counting as nearer than a hamlet of its name (the search's own town order)."""
            return _town_first(c["kind"], c["m_away"]) if c.get("kind") in TOWN_KINDS else float(c["m_away"])

        ranked = sorted(got, key=reach)
        first = ranked[0]
        rest = [c for c in ranked[1:]
                if maps_route.metres((first["lat"], first["lon"]), (c["lat"], c["lon"])) > SAME_SPOT_M]
        ratio = NEAR_RATIO if first["m_away"] <= TAKE_WITHIN_M else FAR_RATIO
        if not rest or reach(rest[0]) >= ratio * max(reach(first), 1):
            return {k: first[k] for k in ("name", "lat", "lon")}, ""
        offered: list[dict[str, Any]] = []               # one name a spot, as the rule above counts them:
        for c in ranked:                                 # not the store and then its own pharmacy counter
            if all(maps_route.metres((c["lat"], c["lon"]), (o["lat"], o["lon"])) > SAME_SPOT_M for o in offered):
                offered.append(c)
            if len(offered) == 3:
                break
        return None, _say_which(said, [c["name"] + (f" ({c['kind']})" if c.get("kind") in TOWN_KINDS else "")
                                       for c in offered])
    if said and (f'"{said}"' in got or f'"{" ".join(_WORDS.findall(said))}"' in got):
        return None, got                             # the line already says what was asked (with or without its full stop)
    return None, f"{got[:-1] if got.endswith('.') else got}" + (f": \"{said}\"." if said else ".")


def _near(ask: dict[str, Any], rid: str) -> tuple[dict[str, Any], str]:
    """``near``: places of a kind within so many minutes of where the phone
    is, nearest by road first."""
    from xlii import atlas_hands, maps_places

    frm, profile, _units, bad = _start(ask, "near", rid)
    if bad:
        return bad
    kind, bad = _kind(ask, "near", rid)
    if bad:
        return bad
    try:
        mins = max(1, min(180, int(float(ask.get("minutes", MINUTES_DEFAULT)))))
    except (TypeError, ValueError, OverflowError):      # OverflowError: a number too large to be one (1e999)
        return no("near", rid, "bad-ask", "Say how many minutes, 1 to 180."), "bad-ask"
    try:
        reach = atlas_hands.in_reach(frm, mins, kind, profile)
    except maps_places.NoIndex:
        return no("near", rid, "closed", "This box cannot look places up yet."), "closed"
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_no("near", rid, e)
    rows = [{"name": _text(c["name"], TEXT_MAX), "lat": round(c["lat"], 6), "lon": round(c["lon"], 6),
             "m": int(t[1]), "s": int(t[0])} for t, c in reach[:FOUND_MAX]]
    line = (f"{kind} within {mins} minutes, nearest by road first" if rows
            else f"No {kind} within {mins} minutes.")
    return answer("near", rid, line=line, places=rows), f"{len(rows)}"


def _along(ask: dict[str, Any], rid: str, *,
           find: Optional[Callable[..., list[dict[str, Any]]]]) -> tuple[dict[str, Any], str]:
    """``along``: places of a kind on the way to ``to``, in the order met."""
    from xlii import atlas_hands, maps_places

    frm, profile, units, bad = _start(ask, "along", rid)
    if bad:
        return bad
    kind, bad = _kind(ask, "along", rid)
    if bad:
        return bad
    to, why = _one_place(ask.get("to"), frm, find=find)
    if to is None:
        return no("along", rid, "not-found", why), "not-found"
    try:
        r, met = atlas_hands.met_along(frm, (to["lat"], to["lon"]), kind, profile)
    except maps_places.NoIndex:
        return no("along", rid, "closed", "This box cannot look places up yet."), "closed"
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_no("along", rid, e)
    step = max(1, len(met) // FOUND_MAX)             # spread along the whole way, not bunched at its start
    rows = [{"name": _text(c["name"], TEXT_MAX), "lat": round(c["lat"], 6), "lon": round(c["lon"], 6),
             "m_along": int(at_m), "m_off": int(off)} for at_m, off, c in met[::step][:FOUND_MAX]]
    to_name = to["name"] or "there"
    line = (f"{kind} on the way to {to_name}, in the order met" if rows
            else f"No {kind} within {_span(atlas_hands.ALONG_OFF_M, units)} of the way to {to_name}.")
    return answer("along", rid, line=line, places=rows), f"{len(rows)}"


def _trip(ask: dict[str, Any], rid: str, *,
          find: Optional[Callable[..., list[dict[str, Any]]]]) -> tuple[dict[str, Any], str]:
    """``trip``: a route from where the phone is through ``stops`` to ``end``;
    with ``order: true`` the stops in the engine's best order, ``end`` last.
    Answered as a ``route`` is, with ``route.stops`` in the order visited."""
    frm, profile, units, bad = _start(ask, "trip", rid)
    if bad:
        return bad
    raw = ask.get("stops")
    if not isinstance(raw, list) or not raw or len(raw) > STOPS_MAX:
        return no("trip", rid, "bad-ask", f"A trip has 1 to {STOPS_MAX} stops."), "bad-ask"
    stops = []
    near = frm                                      # each typed stop is the one nearest the stop before it
    for value in raw:
        got, why = _one_place(value, near, find=find)
        if got is None:
            return no("trip", rid, "not-found", why), "not-found"
        stops.append(got)
        near = (got["lat"], got["lon"])
    end, why = _one_place(ask.get("end"), near, find=find)
    if end is None:
        return no("trip", rid, "not-found", why), "not-found"
    try:
        if ask.get("order") is True and len(stops) >= 2:
            points = [frm, *((s["lat"], s["lon"]) for s in stops), (end["lat"], end["lon"])]
            best = maps_route.best_order(points, profile)
            stops = [stops[i - 1] for i in best["order"][1:-1]]
        r = maps_route.route_through([frm, *((s["lat"], s["lon"]) for s in stops), (end["lat"], end["lon"])],
                                     profile)
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        if isinstance(e, maps_route.NoRoute) and e.code == "too-long" and ask.get("order") is True:
            return no("trip", rid, "too-long", "Those stops are too far apart for this box to put in order."), "too-long"
        return _engine_no("trip", rid, e)
    m, s = float(_number(r.get("m")) or 0), float(_number(r.get("s")) or 0)
    points = maps_route.decode_line(str(r.get("line") or ""))
    if len(points) < 2:
        return no("trip", rid, "no-route", "No road gets there from here."), "no-route"
    via = ", ".join(st["name"] for st in stops if st["name"])
    doc = answer("trip", rid, at=int(time.time()),
                 route={"to": {"name": end["name"], "lat": round(end["lat"], 6), "lon": round(end["lon"], 6)},
                        "profile": profile, "m": int(m), "s": int(s), "line": "", "steps": _steps(r.get("steps")),
                        "stops": [{"name": st["name"], "lat": round(st["lat"], 6), "lon": round(st["lon"], 6)}
                                  for st in stops]},
                 line=f"{_span(m, units)}, {_time(s)}" + (f" via {_text(via, TEXT_MAX)}" if via else ""))
    if not fit(doc, points, ANSWER_MAX):
        return no("trip", rid, "too-long", "That trip is too long to send to the phone."), "too-long"
    ordered = " ordered" if ask.get("order") is True and len(stops) >= 2 else ""
    count = f"{len(stops)} stop" + ("s" if len(stops) != 1 else "")
    return doc, f"ok {count}{ordered} {m / 1000:.1f} km {max(1, int(round(s / 60)))} min"


def _name(ask: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """``name``: with ``at`` a place is named (or a name moved); with ``at``
    null the name is forgotten. Answered with the names as ``places`` is."""
    name = _text(ask.get("name"), NAME_MAX)
    if "at" in ask and ask["at"] is None:
        gone = forget_place(name)
        doc = answer("name", places=place_names()) if gone else no("name", "", "not-found",
                                                                   "No place of yours goes by that name.")
        return doc, "forgot" if gone else "not-found"
    at = point_of(ask.get("at"))
    if at is None:
        return no("name", "", "bad-ask", "Naming a place needs where it is."), "bad-ask"
    why = set_place(name, at)
    if why:
        return no("name", "", "bad-ask", f"{why[:1].upper()}{why[1:]}."), "bad-ask"
    return answer("name", places=place_names()), "set"


def run(seat: str, ask: dict[str, Any], *, plan: Optional[Callable[..., dict[str, Any]]] = None,
        find: Optional[Callable[..., list[dict[str, Any]]]] = None) -> tuple[dict[str, Any], str]:
    """One ask as ``(answer, audit words)``. The audit words say what
    happened — a code, a count, a distance and a time — and never where."""
    cmd = _text(ask.get("cmd"), 20)
    rid = _text(ask.get("id"), ID_MAX)
    if type(ask.get("maps")) is not int or ask.get("maps") != PROTO:
        return no(cmd, rid, "bad-ask", f"This seat speaks maps {PROTO}."), f"{cmd or 'ask'} bad-ask"
    if cmd == "hello":
        return answer("hello", seat=seat, can=list(CAN)), "hello"
    if cmd == "places":
        rows = place_names()
        return answer("places", places=rows), f"places {len(rows)}"
    if cmd == "name":
        doc, words = _name(ask)
        return doc, f"name {words}"
    if cmd == "route":
        doc, words = _route(ask, rid, plan=plan, find=find)
        return doc, f"route {words}"
    if cmd == "near":
        doc, words = _near(ask, rid)
        return doc, f"near {words}"
    if cmd == "along":
        doc, words = _along(ask, rid, find=find)
        return doc, f"along {words}"
    if cmd == "trip":
        doc, words = _trip(ask, rid, find=find)
        return doc, f"trip {words}"
    return no(cmd, rid, "bad-ask", "The maps page asks hello, route, name, places, near, along or trip."), "ask bad-ask"


# --------------------------------------------------------------------------- #
#  pushing a chat-found route to the maps widget (speak-easy #82)
# --------------------------------------------------------------------------- #

def _sender_key(sender: str) -> str:
    return str(sender or "").split("/", 1)[0].strip().lower()


WIDGET_CMDS = frozenset({"hello", "route", "near", "along", "trip", "places", "name"})


def remember_widget(sender: str, thread: str, *, cmd: str = "hello", units: Any = None) -> None:
    """Remember the maps widget's ``<thread>`` on any live maps ask from the
    owner's phone (``hello``, ``route``, ``near``, ``along``, ``trip``,
    ``places``, ``name``; RAM only via :mod:`xlii.atlas_hands`), so a box
    restart followed by any ordinary widget ask restores route pushes without
    requiring a fresh ``hello``."""
    from xlii import atlas_hands

    who = _sender_key(sender)
    th = (thread or "").strip()
    cmd_l = str(cmd or "").strip().lower()
    if not who or not th or cmd_l not in WIDGET_CMDS:
        return
    rows = atlas_hands._load("widget.json")
    cur = rows.get(who) if isinstance(rows.get(who), dict) else {}
    entry = {
        "thread": th,
        "at": time.time(),
        "units": "mi" if units == "mi" else ("km" if units == "km" else str(cur.get("units") or "mi")),
        "seq": int(cur.get("seq") or 0),
    }
    rows[who] = entry
    atlas_hands._save("widget.json", rows)


def widget_for(sender: str) -> Optional[tuple[str, str]]:
    """``(thread, units)`` for the maps widget that last said ``hello`` for
    *sender*, or None when no widget has said ``hello``."""
    from xlii import atlas_hands

    who = _sender_key(sender)
    if not who:
        return None
    row = atlas_hands._load("widget.json").get(who)
    if not isinstance(row, dict):
        return None
    th = str(row.get("thread") or "").strip()
    if not th:
        return None
    units = "km" if row.get("units") == "km" else "mi"
    return th, units


def _next_route_id(sender: str) -> str:
    """Unique clock-seeded route id for this chat, stored in RAM.

    Seeded from epoch milliseconds so a reboot, logout, or ``atlas`` forget
    never restarts at ``c1`` and collides with an older link line in chat,
    while ``max(prev + 1, now_ms)`` keeps consecutive pushes strictly unique
    even within the same millisecond or across a backward clock step.
    Format stays well inside the phone's 32-character ``[A-Za-z0-9_-]``
    opaque-token contract (speak-easy #82).
    """
    from xlii import atlas_hands

    who = _sender_key(sender)
    rows = atlas_hands._load("widget.json")
    cur = rows.get(who) if isinstance(rows.get(who), dict) else {}
    now_ms = max(1, int(time.time() * 1000))
    seq = max(int(cur.get("seq") or 0) + 1, now_ms)
    if cur:
        rows[who] = {**cur, "seq": seq}
        atlas_hands._save("widget.json", rows)
    return f"c{seq}"


def route_link(rid: str) -> str:
    """The standalone link line appended to atlas's chat answer (speak-easy #82)."""
    return f"mojo:map?route={rid}"


def build_route_push(sender: str, route_data: dict[str, Any]) -> Optional[tuple[str, str, dict[str, Any], str]]:
    """Build ``(thread, route_id, push_doc, audit_words)`` for a chat-found
    route, thinned under :data:`ANSWER_MAX` (40 kB). Returns None when no maps
    widget has said ``hello`` for *sender*, the route is invalid, or it cannot
    fit under the wire cap."""
    found = widget_for(sender)
    if found is None:
        return None
    thread, units = found
    to_raw = route_data.get("to")
    to_pt = point_of(to_raw)
    if to_pt is None:
        return None
    to_name = _text(to_raw.get("name") if isinstance(to_raw, dict) else "", NAME_MAX)
    profile = route_data.get("profile", "auto")
    if profile not in maps_route.PROFILES:
        profile = "auto"
    m = float(_number(route_data.get("m")) or 0)
    s = float(_number(route_data.get("s")) or 0)
    via = _text(route_data.get("via"), NAME_MAX)
    points = maps_route.decode_line(str(route_data.get("line") or ""))
    if len(points) < 2:
        return None
    rid = _next_route_id(sender)
    doc: dict[str, Any] = {
        "maps": PROTO,
        "push": "route",
        "id": rid,
        "at": int(time.time()),
        "route": {
            "to": {"name": to_name, "lat": round(to_pt[0], 6), "lon": round(to_pt[1], 6)},
            "profile": profile,
            "m": int(m),
            "s": int(s),
            "line": "",
            "steps": _steps(route_data.get("steps")),
        },
        "line": route_line(m, s, via, units),
    }
    if not fit(doc, points, ANSWER_MAX):
        return None
    audit_words = f"push route {rid} {m / 1000:.1f} km {max(1, int(round(s / 60)))} min"
    return thread, rid, doc, audit_words


def consume_chat_route(sender: str, *, since: float = 0.0) -> Optional[tuple[str, str, dict[str, Any], str]]:
    """Pop the route stashed during atlas's latest chat turn and build its push
    payload, or None when no route was planned or no maps widget is active."""
    from xlii import atlas_hands

    route_data = atlas_hands.take_last_route(since=since)
    if route_data is None:
        return None
    return build_route_push(sender, route_data)
