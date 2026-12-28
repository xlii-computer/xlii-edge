"""The maps seat's geometry and its two calls out (proposals/maps-seat.md).

A route crosses the wire as an encoded polyline, precision 6 (the engine's
own shape): :func:`encode_line` / :func:`decode_line`. :func:`thin` drops the
points a drawn road does not need, so an answer fits the wire's size cap.

The two calls are the seams the door's tests fake and the box's engine
fills: :func:`route_plan` (Valhalla on this box, reached on loopback and
nowhere else: :func:`engine_url`) and :func:`find_places` (a read of the
place index :mod:`xlii.maps_places` builds from the same map extract).
Neither asks anyone off the box.
"""

from __future__ import annotations

import ipaddress
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

PRECISION = 6
EARTH_M = 6371008.8
PROFILES = ("auto", "foot", "bike")
ENGINE_URL = "http://127.0.0.1:8002"        # the engine on this box (Valhalla's own port), loopback only
ENGINE_ENV = "XLII_MAPS_ENGINE"             # another loopback address for it
ENGINE_WAIT_S = 20.0
COSTING = {"auto": "auto", "foot": "pedestrian", "bike": "bicycle"}     # the wire's profile → Valhalla's costing
# Valhalla's own error codes (its API reference, "Internal error codes"), as the wire's:
NO_ROUTE_CODES = {442: "no-route",          # No path could be found for input
                  170: "no-route",          # Locations are in unconnected regions
                  171: "outside",           # No suitable edges near location
                  154: "too-long"}          # Path distance exceeds the max distance limit

Point = tuple[float, float]          # (lat, lon), decimal degrees


class Unavailable(Exception):
    """The box cannot do this yet (no engine, no index): the wire's ``closed``."""


class NoRoute(Exception):
    """The engine answered that no route exists. ``code`` is the wire's:
    ``no-route`` (nothing connects the two points), ``outside`` (a point is
    off the map this box holds) or ``too-long`` (further than the engine
    plans for that way of travelling)."""

    def __init__(self, code: str = "no-route") -> None:
        super().__init__(code)
        self.code = code if code in ("no-route", "outside", "too-long") else "no-route"


# --------------------------------------------------------------------------- #
#  the line
# --------------------------------------------------------------------------- #

def _enc(value: int, out: list[str]) -> None:
    value = ~(value << 1) if value < 0 else value << 1
    while value >= 0x20:
        out.append(chr((0x20 | (value & 0x1F)) + 63))
        value >>= 5
    out.append(chr(value + 63))


def encode_line(points: list[Point], precision: int = PRECISION) -> str:
    """*points* as an encoded polyline: each coordinate's change from the one
    before, as a scaled integer, five bits a character."""
    scale = 10 ** precision
    out: list[str] = []
    last_lat = last_lon = 0
    for lat, lon in points:
        ilat, ilon = round(lat * scale), round(lon * scale)
        _enc(ilat - last_lat, out)
        _enc(ilon - last_lon, out)
        last_lat, last_lon = ilat, ilon
    return "".join(out)


def decode_line(line: str, precision: int = PRECISION) -> list[Point]:
    """The points of an encoded polyline. A line cut short or holding a
    character outside the alphabet raises ValueError."""
    scale = 10 ** precision
    points: list[Point] = []
    lat = lon = 0
    i, n = 0, len(line)
    while i < n:
        pair = []
        for _ in range(2):
            shift = result = 0
            while True:
                if i >= n:
                    raise ValueError("polyline cut short")
                b = ord(line[i]) - 63
                i += 1
                if not 0 <= b < 64:
                    raise ValueError("not a polyline")
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            pair.append(~(result >> 1) if result & 1 else result >> 1)
        lat += pair[0]
        lon += pair[1]
        points.append((lat / scale, lon / scale))
    return points


def metres(a: Point, b: Point) -> float:
    """The great-circle distance between two points."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(h)))


def _off_line_m(p: Point, a: Point, b: Point) -> float:
    """How far *p* is from the segment a–b, in metres, on a flat map around
    *a* (good to a metre over the few kilometres a segment spans)."""
    k = math.cos(math.radians(a[0]))
    px, py = (p[1] - a[1]) * k, p[0] - a[0]
    bx, by = (b[1] - a[1]) * k, b[0] - a[0]
    seg = bx * bx + by * by
    t = 0.0 if seg == 0 else max(0.0, min(1.0, (px * bx + py * by) / seg))
    dx, dy = px - t * bx, py - t * by
    return math.radians(math.hypot(dx, dy)) * EARTH_M


def thin(points: list[Point], tolerance_m: float) -> list[Point]:
    """*points* without the ones a drawn road does not need: a kept point,
    then the furthest later point such that every point skipped lies within
    *tolerance_m* of the line between the two. One pass over the line (a
    sleeve narrowed by each point; Douglas–Peucker took 28 s on a 30,000
    point line of even bends, measured 2026-12-12, against an answer due in
    30). The ends are kept, the order is kept, and a stretch that doubles
    back keeps its far end."""
    n = len(points)
    if n < 3 or tolerance_m <= 0:
        return list(points)
    out = [points[0]]
    anchor = prev = points[0]
    k = math.cos(math.radians(anchor[0]))
    ref: float | None = None            # the bearing the sleeve is measured from
    lo, hi, far = -math.pi, math.pi, 0.0
    i = 1
    while i < n:
        p = points[i]
        x = math.radians(p[1] - anchor[1]) * k * EARTH_M
        y = math.radians(p[0] - anchor[0]) * EARTH_M
        d = math.hypot(x, y)
        fits = d >= far                                    # still going away from the anchor, not back towards it
        if fits and d > tolerance_m:
            bearing = math.atan2(y, x)
            if ref is None:
                ref = bearing
            rel = (bearing - ref + math.pi) % (2 * math.pi) - math.pi
            if lo <= rel <= hi:
                half = math.asin(tolerance_m / d)
                lo, hi, far = max(lo, rel - half), min(hi, rel + half), max(far, d)
            else:
                fits = False
        if fits:
            prev = p
            i += 1
            continue
        out.append(prev)                                   # the sleeve ends at the point before; start again from it
        anchor = prev
        k = math.cos(math.radians(anchor[0]))
        ref, lo, hi, far = None, -math.pi, math.pi, 0.0
    out.append(points[-1])
    return out


# --------------------------------------------------------------------------- #
#  the two calls out — both on this box
# --------------------------------------------------------------------------- #

def engine_url() -> str:
    """Where the routing engine listens: :data:`ENGINE_URL`, or the address
    in ``$XLII_MAPS_ENGINE``. Only ever this box: an address that is not
    loopback is refused (:class:`Unavailable`), so no setting can send an ask
    — its start and its end — to someone else's server."""
    url = (os.environ.get(ENGINE_ENV) or "").strip() or ENGINE_URL
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if parts.scheme != "http" or not local:
        raise Unavailable("the routing engine's address is not on this box")
    return url.rstrip("/")


def _engine(path: str, doc: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """POST *doc* to the engine: ``(HTTP status, its JSON answer)``. No engine
    listening is :class:`Unavailable`; an engine that takes longer than
    :data:`ENGINE_WAIT_S` raises TimeoutError."""
    req = urllib.request.Request(engine_url() + path, data=json.dumps(doc).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=ENGINE_WAIT_S) as r:   # noqa: S310 — loopback, checked above
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except TimeoutError:
        raise
    except OSError as e:
        if isinstance(getattr(e, "reason", None), TimeoutError):
            raise TimeoutError("the routing engine did not answer in time") from None
        raise Unavailable("no routing engine is answering on this box") from None
    try:
        got = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        got = {}
    return status, got if isinstance(got, dict) else {}


def route_of(got: dict[str, Any]) -> dict[str, Any]:
    """Valhalla's ``/route`` answer (asked in kilometres) as the seat's own:
    metres, seconds, the shape as it came (an encoded polyline, precision
    6), each maneuver a step at the point where it begins, and ``via``: the
    named road the longest stretch is on."""
    trip = got.get("trip") if isinstance(got.get("trip"), dict) else {}
    legs = [leg for leg in trip.get("legs") or [] if isinstance(leg, dict)]
    if not legs:
        raise NoRoute()
    points: list[Point] = []
    steps: list[dict[str, Any]] = []
    via, longest = "", 0.0
    for leg in legs:
        shape = decode_line(str(leg.get("shape") or ""))
        for man in leg.get("maneuvers") or []:
            if not isinstance(man, dict):
                continue
            at = int(man.get("begin_shape_index") or 0)
            if not 0 <= at < len(shape):
                continue
            km = float(man.get("length") or 0)
            names = [str(n) for n in man.get("street_names") or [] if n]
            if names and km > longest:
                via, longest = names[0], km
            steps.append({"m": int(round(km * 1000)), "s": int(round(float(man.get("time") or 0))),
                          "say": str(man.get("instruction") or "").strip().rstrip("."),
                          "lat": shape[at][0], "lon": shape[at][1]})
        points += shape if not points else shape[1:]
    summary = trip.get("summary") if isinstance(trip.get("summary"), dict) else {}
    if len(points) < 2:
        raise NoRoute()
    return {"m": int(round(float(summary.get("length") or 0) * 1000)),
            "s": int(round(float(summary.get("time") or 0))),
            "line": encode_line(points), "steps": steps, "via": via}


def route_plan(frm: Point, to: Point, profile: str) -> dict[str, Any]:
    """A route from *frm* to *to* for *profile* (``auto``, ``foot``, ``bike``),
    from the routing engine on this box (Valhalla, proposals/maps-seat.md A1)::

        {"m": metres, "s": seconds, "line": "<polyline6>",
         "steps": [{"m": …, "s": …, "say": "Turn left onto Main Street", "lat": …, "lon": …}],
         "via": "Randall Road"}        # the named road most of it is on; may be ""

    Each end is snapped to the nearest road the engine holds (a coarse start
    is still a start). Raises :class:`NoRoute` with the wire's code when the
    engine finds none, :class:`Unavailable` when no engine answers, and
    TimeoutError when it takes too long. An engine error it has no code for
    is a RuntimeError that names the engine's code and nothing of the ask."""
    return route_of(_asked("/route", {
        "locations": [_loc(frm), _loc(to)], "costing": COSTING.get(profile, "auto"), "units": "kilometers"}))


def route_through(points: list[Point], profile: str) -> dict[str, Any]:
    """One route through every point in *points*, in that order: the first is
    the start, the last the end, each one between a stop the way goes to and
    leaves from. The same answer as :func:`route_plan`, its line and steps
    running through every stop. Raises as :func:`route_plan` does."""
    if len(points) < 2:
        raise NoRoute()
    return route_of(_asked("/route", {
        "locations": [_loc(p) for p in points], "costing": COSTING.get(profile, "auto"), "units": "kilometers"}))


def _loc(p: Point) -> dict[str, float]:
    return {"lat": p[0], "lon": p[1]}


def _asked(path: str, doc: dict[str, Any]) -> dict[str, Any]:
    """The engine's answer to *doc*, or its refusal as :class:`NoRoute` (the
    wire's code) or a RuntimeError that names the engine's code alone."""
    status, got = _engine(path, doc)
    if status == 200:
        return got
    code = got.get("error_code")
    if code in NO_ROUTE_CODES:
        raise NoRoute(NO_ROUTE_CODES[code])
    raise RuntimeError(f"routing engine error {code if isinstance(code, int) else status}")


def drive_table(frm: Point, targets: list[Point], profile: str) -> list[Optional[tuple[int, int]]]:
    """How far each of *targets* is from *frm* by road: ``(seconds, metres)``
    in their order, None for one no road reaches. One ask of the engine
    (Valhalla's ``sources_to_targets``)."""
    if not targets:
        return []
    got = _asked("/sources_to_targets", {"sources": [_loc(frm)], "targets": [_loc(t) for t in targets],
                                         "costing": COSTING.get(profile, "auto"), "units": "kilometers"})
    rows = got.get("sources_to_targets")
    out: list[Optional[tuple[int, int]]] = [None] * len(targets)
    for row in rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], list) else []:
        if not isinstance(row, dict):
            continue
        i, t, d = row.get("to_index"), row.get("time"), row.get("distance")
        if isinstance(i, int) and 0 <= i < len(out) and isinstance(t, (int, float)) and isinstance(d, (int, float)):
            out[i] = (int(round(t)), int(round(d * 1000)))
    return out


def best_order(points: list[Point], profile: str) -> dict[str, Any]:
    """The shortest way round *points*: the first is the start, the last the
    end, the ones between visited in the engine's best order (Valhalla's
    ``optimized_route``)::

        {"order": [0, 2, 1, 3], "legs": [(seconds, metres), …], "s": total, "m": total}

    ``order`` is positions into *points*; ``legs[i]`` is the drive to
    ``order[i + 1]``."""
    if len(points) < 2:
        raise NoRoute()
    got = _asked("/optimized_route", {"locations": [_loc(p) for p in points],
                                      "costing": COSTING.get(profile, "auto"), "units": "kilometers"})
    trip = got.get("trip") if isinstance(got.get("trip"), dict) else {}
    order = [loc.get("original_index") for loc in trip.get("locations") or [] if isinstance(loc, dict)]
    legs = []
    for leg in trip.get("legs") or []:
        summary = leg.get("summary") if isinstance(leg, dict) and isinstance(leg.get("summary"), dict) else {}
        legs.append((int(round(float(summary.get("time") or 0))), int(round(float(summary.get("length") or 0) * 1000))))
    if sorted(o for o in order if isinstance(o, int)) != list(range(len(points))) or len(legs) != len(points) - 1:
        raise NoRoute()
    return {"order": order, "legs": legs, "s": sum(s for s, _m in legs), "m": sum(m for _s, m in legs)}


def find_places(text: str, near: Point, limit: int = 5) -> list[dict[str, Any]]:
    """Places on this box's own map whose name or address matches *text*,
    best first (the nearest, a place of exactly that name counting as nearer):
    ``[{"name": …, "lat": …, "lon": …}]``. A read of the index
    :mod:`xlii.maps_places` built from the map extract (proposals/maps-seat.md
    A2); no query leaves the box. :class:`Unavailable` until it is built."""
    from xlii import maps_places

    try:
        return maps_places.find_places(text, near, limit)
    except maps_places.NoIndex:
        raise Unavailable("no place search on this box yet") from None
