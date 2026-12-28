"""atlas's hands (proposals/maps-seat.md A3): what the house's geographer can
do with the map this box holds, said in names and never in numbers.

Owner 2026-12-13: "atlas, we need it to do more. it is our geographer", and
on a brain reading asks: "yes. names and distances only, never coordinates.
unless the user uses the 'share coordinates' feature that is built into the
app. then it is intentional."

So every verb here takes places as words and answers in words: a place's
name, what kind of place it is, how far, how long, in what order, by which
road. The numbers stay in this process. A place is said as

* ``here`` — where the owner last was: the position of the maps page's
  latest ask, or a location the owner shared in the chat. Kept in a
  house-only file (:func:`here_path`) so a restart keeps it, and dropped
  after :data:`HERE_S` (speak-easy #83);
* one of his own names (``home``, ``work``; :mod:`xlii.maps_remote`);
* a handle (``p:3fa2c1``) a verb gave a found place, good for :data:`HANDLE_S`,
  so "the second one" can be asked for again without its coordinates;
* any other words — looked up on the box's own place index.

On a guest's turn (:func:`xlii.child_env.guest_turn`) the first two are the
owner's alone: "here" is refused, and a saved name is looked up like any
other words, so the answer never tells whether it is saved (speak-easy #88).

The verbs: :func:`find` (a place by name, or a kind of place near
somewhere), :func:`route`, :func:`nearest` (which of several is closest by
road), :func:`order` (the best order for several stops), :func:`within` (a
kind of place inside so many minutes), :func:`along` (a kind of place on the
way). Each returns text for a seat's brain, and :func:`no_numbers` is the
test's own check that none of it carries a coordinate.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from xlii import maps_places, maps_remote, maps_route
from xlii.child_env import guest_turn
from xlii.maps_route import Point

HERE_S = 900.0                     # "here" is good this long after it was last told
HANDLE_S = 3600.0                  # a found place's handle
HANDLES_MAX = 300
FOUND_MAX = 6                      # places one find answers
STOPS_MAX = 12
STEPS_SHOWN = 10
NEAR_M = 15_000.0                  # "near" for a kind of place, when no distance is asked
ALONG_OFF_M = 2_000.0              # how far off a route "on the way" reaches
ALONG_EVERY_M = 2_000.0            # the road is looked along at marks this far apart …
ALONG_REACH_M = 2_300.0            # … each looking this far, so nothing within ALONG_OFF_M of the road is missed
ALONG_MARKS_MAX = 450              # 900 km of road
SPEED_M_PER_MIN = {"auto": 1300.0, "bike": 300.0, "foot": 90.0}     # generous: the engine then says what is in reach
HERE_WORDS = frozenset({"here", "my location", "current location", "where i am", "me"})
_HANDLE = re.compile(r"^p:[0-9a-f]{6}$")
_COORD = re.compile(r"-?\d{1,3}\.\d{3,}")


class Lost(Exception):
    """A place could not be said: the message is the sentence for the seat."""


def no_numbers(text: str) -> bool:
    """True when *text* carries nothing that reads as a coordinate (a number
    with three or more decimals)."""
    return _COORD.search(text or "") is None


# --------------------------------------------------------------------------- #
#  memory that is never written to a disk
# --------------------------------------------------------------------------- #

def memory_dir() -> Optional[Path]:
    """``$XDG_RUNTIME_DIR/xlii/atlas`` (a RAM disk, gone at logout); None
    where there is none, and then nothing is remembered."""
    base = (os.environ.get("XDG_RUNTIME_DIR") or "").strip() or f"/run/user/{os.getuid()}"
    root = Path(base)
    if not root.is_dir():
        return None
    folder = root / "xlii" / "atlas"
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        return None
    return folder


def _load(name: str) -> dict[str, Any]:
    folder = memory_dir()
    if folder is None:
        return {}
    try:
        got = json.loads((folder / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _save(name: str, doc: dict[str, Any]) -> None:
    folder = memory_dir()
    if folder is None:
        return
    try:
        from xlii.atomicio import write_text_atomic

        write_text_atomic(folder / name, json.dumps(doc))
    except OSError:
        pass


def here_path() -> Path:
    """Where ``here`` is kept across a daemon restart for its remaining
    :data:`HERE_S` — beside :func:`xlii.maps_remote.places_path`, mode
    ``0600`` in a ``0700`` directory only the house can read, and unlinked as
    soon as it runs out (speak-easy #83)."""
    return maps_remote.places_path().parent / "here.json"


def _load_here() -> dict[str, Any]:
    path = here_path()
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _drop_here() -> None:
    try:
        here_path().unlink(missing_ok=True)
    except OSError:
        pass


def set_here(point: Point, *, shared: bool = False) -> float:
    """Remember where the owner is: the page's latest ask, or (*shared*) a
    location he sent on purpose. Stored mode ``0600`` in :func:`here_path` so
    it survives a daemon restart for its remaining :data:`HERE_S`. Returns the
    Unix timestamp when ``here`` runs out."""
    from xlii.atomicio import write_text_atomic

    now = time.time()
    path = here_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        write_text_atomic(
            path,
            json.dumps({"lat": float(point[0]), "lon": float(point[1]), "at": now, "shared": bool(shared)}),
            mode=0o600,
        )
    except OSError:
        pass
    return now + HERE_S


def _fresh_at(doc: dict[str, Any], now: Optional[float] = None) -> Optional[float]:
    raw_at = doc.get("at")
    if isinstance(raw_at, bool) or not isinstance(raw_at, (int, float)) or not math.isfinite(raw_at) or raw_at <= 0:
        return None
    at_ts = float(raw_at)
    cur = time.time() if now is None else float(now)
    # a stamp ahead of this clock (the clock was set back since) gives no time
    # to keep it by: "here" lasts its fifteen minutes, never past them (#83)
    return None if cur - at_ts > HERE_S or at_ts - cur > 60 else at_ts


def here() -> Optional[Point]:
    """Where the owner last was, when that is still fresh; drops the file when
    it has run out or is unreadable."""
    doc = _load_here()
    if not doc:
        return None
    at = maps_remote.point_of(doc)
    if at is None or _fresh_at(doc) is None:
        _drop_here()
        return None
    return at


def here_status(now: Optional[float] = None) -> Optional[tuple[float, float, bool]]:
    """When ``here`` is currently known and fresh, ``(at_ts, until_ts, shared)``
    — timestamps and origin flag only, never a coordinate; else None (unlinking
    an expired or corrupt file)."""
    doc = _load_here()
    if not doc:
        return None
    if maps_remote.point_of(doc) is None:
        _drop_here()
        return None
    at_ts = _fresh_at(doc, now)
    if at_ts is None:
        _drop_here()
        return None
    return at_ts, at_ts + HERE_S, bool(doc.get("shared"))


def here_left(now: Optional[float] = None) -> Optional[float]:
    """Seconds until ``here`` runs out, or None when none is held. Through
    :func:`here_status`, a file that has run out is dropped here whether or
    not anything reads it again: the daemon's pass calls this (#83)."""
    status = here_status(now)
    if status is None:
        return None
    cur = time.time() if now is None else float(now)
    return max(0.0, status[1] - cur)


def forget() -> None:
    _drop_here()
    folder = memory_dir()
    if folder is not None:
        for name in ("here.json", "handles.json", "last_route.json", "widget.json"):
            (folder / name).unlink(missing_ok=True)


def set_last_route(to_name: str, to_point: Point, profile: str, route_data: dict[str, Any]) -> None:
    """Stash the latest route planned by :func:`route` in RAM only (never on
    persistent disk, never handed to a brain) so :mod:`xlii.seat_mouths` can
    push it to the maps widget when atlas's chat turn finishes (speak-easy #82)."""
    line = str(route_data.get("line") or "")
    if not line:
        return
    _save("last_route.json", {
        "at": time.time(),
        "to": {
            "name": maps_remote._text(to_name, maps_remote.NAME_MAX),
            "lat": round(float(to_point[0]), 6),
            "lon": round(float(to_point[1]), 6),
        },
        "profile": profile if profile in maps_route.PROFILES else "auto",
        "m": float(maps_remote._number(route_data.get("m")) or 0),
        "s": float(maps_remote._number(route_data.get("s")) or 0),
        "via": maps_remote._text(route_data.get("via"), maps_remote.NAME_MAX),
        "line": line,
        "steps": maps_remote._steps(route_data.get("steps")),
    })


def clear_last_route() -> None:
    """Drop any stashed chat route before starting a new atlas turn."""
    folder = memory_dir()
    if folder is not None:
        (folder / "last_route.json").unlink(missing_ok=True)


def take_last_route(*, since: float = 0.0) -> Optional[dict[str, Any]]:
    """Consume and remove the stashed chat route if it was recorded at or after
    *since*, else None."""
    doc = _load("last_route.json")
    clear_last_route()
    if not doc:
        return None
    raw_at = doc.get("at")
    if isinstance(raw_at, bool) or not isinstance(raw_at, (int, float)) or not math.isfinite(raw_at):
        return None
    if since > 0 and float(raw_at) < since:
        return None
    if maps_remote.point_of(doc.get("to")) is None or not str(doc.get("line") or ""):
        return None
    return doc


def _handle(name: str, at: Point) -> str:
    """A short name for a found place, to ask for it again; remembered for
    :data:`HANDLE_S`."""
    h = "p:" + hashlib.sha1(f"{name}|{at[0]:.6f}|{at[1]:.6f}".encode("utf-8")).hexdigest()[:6]
    now = time.time()
    rows = {k: v for k, v in _load("handles.json").items()
            if isinstance(v, dict) and now - float(v.get("at") or 0) <= HANDLE_S}
    rows[h] = {"name": name, "lat": at[0], "lon": at[1], "at": now}
    if len(rows) > HANDLES_MAX:
        for old in sorted(rows, key=lambda k: rows[k]["at"])[: len(rows) - HANDLES_MAX]:
            rows.pop(old, None)
    _save("handles.json", rows)
    return h


# --------------------------------------------------------------------------- #
#  saying a place, saying a distance
# --------------------------------------------------------------------------- #

def _far(m: float) -> str:
    """A distance both ways the owner may read it."""
    km, mi = m / 1000, m / 1609.344
    if m < 950:
        return f"{int(round(m / 10) * 10)} m ({int(round(m * 3.28084 / 50) * 50)} ft)"
    return f"{km:.1f} km ({mi:.1f} mi)" if km < 20 else f"{km:.0f} km ({mi:.0f} mi)"


def _long(s: float) -> str:
    minutes = max(1, int(round(s / 60)))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def _words(text: Any) -> str:
    return " ".join(str(text or "").split())[:maps_remote.TEXT_MAX]


APPROX_TAG = " (approximate — house number not on map)"


def _row_name(row: dict[str, Any], fallback: str) -> str:
    name = str(row.get("name") or fallback)
    return name + APPROX_TAG if row.get("approximate") and APPROX_TAG not in name else name


def place(words: str, near: Optional[Point] = None) -> tuple[str, Point]:
    """``(name, point)`` for a place said in words. :class:`Lost` with the
    sentence to say when it cannot be told, or when more than one fits (the
    sentence then lists them, each with its handle)."""
    said = _words(words)
    low = said.casefold()
    if not said:
        raise Lost("Say which place.")
    if low in HERE_WORDS:
        if guest_turn():
            raise Lost('Name a place: "here" is not available to guests.')
        at = here()
        if at is None:
            raise Lost("I do not know where the owner is right now: he can share his location in this chat, "
                       "or name a place to start from.")
        return "here", at
    if _HANDLE.match(low):
        row = _load("handles.json").get(low)
        at = maps_remote.point_of(row) if isinstance(row, dict) else None
        if at is None or time.time() - float(row.get("at") or 0) > HANDLE_S:
            raise Lost(f"{said} is not a place I still hold: find it again.")
        return str(row.get("name") or said), at
    is_guest = guest_turn()
    named = None if is_guest else maps_remote._named(said)
    if named:
        return named["name"], (named["lat"], named["lon"])
    ref = near if near is not None else (None if is_guest else here())
    try:
        found = maps_route.find_places(said, ref or (0.0, 0.0), FOUND_MAX)
    except maps_route.Unavailable:
        if is_guest:
            raise Lost("This box cannot look places up yet (no place index).") from None
        raise Lost("This box cannot look places up yet (no place index); only the owner's own names and \"here\" work.") from None
    rows = [(_row_name(r, said), (float(r["lat"]), float(r["lon"]))) for r in found if maps_remote.point_of(r)]
    if not rows:
        raise Lost(f"Nothing called \"{said}\" is on this box's map.")
    if len(rows) == 1:
        return rows[0]
    lines = [f"More than one place fits \"{said}\"; say which by its handle:"]
    for name, at in rows:
        away = f" — {_far(maps_places.metres(ref, at))} away" if ref else ""
        lines.append(f"- {name}{away} · {_handle(name, at)}")
    raise Lost("\n".join(lines))


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def find(words: str = "", near: str = "here", kind: str = "") -> str:
    """A place by name, or a *kind* of place near somewhere."""
    try:
        ref_name, ref = place(near) if _words(near) else ("", None)
    except Lost as e:
        if _words(kind) or _words(near).casefold() not in HERE_WORDS:
            return str(e)
        ref_name, ref = "", None                     # a name can still be looked up with no "here"
    if _words(kind):
        if ref is None:
            return "Say near where."
        kinds = maps_places.kinds_of(kind)
        try:
            rows = maps_places.find_kind(kinds, ref, NEAR_M, FOUND_MAX)
        except maps_places.NoIndex:
            return "This box cannot look places up yet (no place index)."
        if not rows:
            return f"No {_words(kind)} within {_far(NEAR_M)} of {ref_name}."
        lines = [f"{_words(kind)} near {ref_name}, nearest first (straight-line; nearest or within says the drive):"]
        lines += [f"- {r['name']} — {_far(r['m'])} · {_handle(r['name'], (r['lat'], r['lon']))}" for r in rows]
        return "\n".join(lines)
    said = _words(words)
    if not said:
        return "Say what to find: a name, or a kind of place."
    try:
        found = maps_route.find_places(said, ref or (0.0, 0.0), FOUND_MAX)
    except maps_route.Unavailable:
        return "This box cannot look places up yet (no place index)."
    if not found:
        return f"Nothing called \"{said}\" is on this box's map."
    lines = [f"\"{said}\" on this box's map" + (f", from {ref_name}:" if ref else ":")]
    for r in found:
        at = (float(r["lat"]), float(r["lon"]))
        name = _row_name(r, said)
        away = f" — {_far(maps_places.metres(ref, at))}" if ref else ""
        lines.append(f"- {name}{away} · {_handle(name, at)}")
    return "\n".join(lines)


def _two(frm: str, to: str) -> tuple[tuple[str, Point], tuple[str, Point]]:
    a = place(frm or "here")
    return a, place(to, a[1])


def _engine_said(e: Exception) -> str:
    if isinstance(e, maps_route.Unavailable):
        return "The routing engine on this box is not answering."
    if isinstance(e, maps_route.NoRoute):
        return {"outside": "One of those is off the map this box holds.",
                "too-long": "That is further than this box plans a route for that way of travelling."
                }.get(e.code, "No road connects those.")
    if isinstance(e, TimeoutError):
        return "The routing engine is taking too long; ask again."
    raise e


def route(frm: str = "here", to: str = "", by: str = "auto") -> str:
    """The way from one place to another: how far, how long, by which road,
    and the turns."""
    by = by if by in maps_route.PROFILES else "auto"
    try:
        (a_name, a), (b_name, b) = _two(frm, to)
        r = maps_route.route_plan(a, b, by)
    except Lost as e:
        return str(e)
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_said(e)
    set_last_route(b_name, b, by, r)
    via = f" by {r['via']}" if r.get("via") else ""
    lines = [f"{a_name} to {b_name}, {'by car' if by == 'auto' else 'on foot' if by == 'foot' else 'by bike'}: "
             f"{_far(r['m'])}, {_long(r['s'])}{via}."]
    steps = [s for s in r.get("steps") or [] if s.get("say")]
    shown = sorted(steps, key=lambda s: -float(s.get("m") or 0))[:STEPS_SHOWN]
    keep = {id(s) for s in shown} | ({id(steps[0]), id(steps[-1])} if steps else set())
    for s in steps:
        if id(s) in keep:
            lines.append(f"- {s['say']}" + (f" ({_far(float(s['m']))})" if s.get("m") else ""))
    if len(steps) > len(keep):
        lines.append(f"({len(steps) - len(keep)} shorter turns left out; the maps page shows them all)")
    return "\n".join(lines)


def _each(names: str, near: Optional[Point]) -> list[tuple[str, Point]]:
    parts = [p.strip() for p in re.split(r"[;\n]", str(names or "")) if p.strip()][:STOPS_MAX]
    if not parts:
        raise Lost("Name the places, with a semicolon between them.")
    return [place(p, near) for p in parts]


def _one(a: Point, b: Point, by: str) -> Optional[tuple[int, int]]:
    """``(seconds, metres)`` of one route, None where there is none. The
    engine's table reaches a few hundred kilometres; a route reaches further."""
    try:
        r = maps_route.route_plan(a, b, by)
    except maps_route.NoRoute:
        return None
    return int(r["s"]), int(r["m"])


def nearest(frm: str = "here", places: str = "", by: str = "auto") -> str:
    """Which of several places is closest by road."""
    by = by if by in maps_route.PROFILES else "auto"
    try:
        a_name, a = place(frm or "here")
        rows = _each(places, a)
        try:
            table = maps_route.drive_table(a, [at for _n, at in rows], by)
        except maps_route.NoRoute as e:
            if e.code != "too-long":
                raise
            table = [_one(a, at, by) for _n, at in rows]      # past the table's reach: a route each
    except Lost as e:
        return str(e)
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_said(e)
    ranked = sorted(((t, name) for (name, _at), t in zip(rows, table)), key=lambda x: (x[0] is None, x[0] or (0, 0)))
    lines = [f"From {a_name}, nearest by road first:"]
    lines += [f"- {name} — {_far(t[1])}, {_long(t[0])}" if t else f"- {name} — no road reaches it" for t, name in ranked]
    return "\n".join(lines)


def order(frm: str = "here", stops: str = "", end: str = "", by: str = "auto") -> str:
    """The best order for several stops, starting at *frm* and ending at
    *end* (back at the start when none is given)."""
    by = by if by in maps_route.PROFILES else "auto"
    try:
        a_name, a = place(frm or "here")
        rows = _each(stops, a)
        z_name, z = place(end, a) if _words(end) else (a_name, a)
        points = [a, *(at for _n, at in rows), z]
        got = maps_route.best_order(points, by)
    except Lost as e:
        return str(e)
    except maps_route.NoRoute as e:
        if e.code == "too-long":
            return ("Those stops are too far apart for this box to put in order (its engine orders stops within a few "
                    "hundred kilometres of each other); nearest gives each one's distance.")
        return _engine_said(e)
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_said(e)
    names = [a_name, *(n for n, _at in rows), z_name]
    lines = [f"Best order from {a_name}, {_far(got['m'])} and {_long(got['s'])} of driving in all:"]
    for i, (s, m) in enumerate(got["legs"], 1):
        lines.append(f"{i}. {names[got['order'][i]]} — {_far(m)}, {_long(s)}")
    return "\n".join(lines)


def in_reach(a: Point, mins: int, kind: str, by: str) -> list[tuple[tuple[int, int], dict[str, Any]]]:
    """The places of *kind* the engine says are inside *mins* minutes of *a*:
    ``[((seconds, metres), place)]``, nearest by road first. The sums behind
    :func:`within`, and behind the maps page's ``near``. Raises as the index
    and the engine do."""
    cands = maps_places.find_kind(maps_places.kinds_of(kind), a, mins * SPEED_M_PER_MIN[by], 25)
    table = maps_route.drive_table(a, [(c["lat"], c["lon"]) for c in cands], by) if cands else []
    return sorted(((t, c) for c, t in zip(cands, table) if t and t[0] <= mins * 60), key=lambda x: x[0])


def met_along(a: Point, b: Point, kind: str, by: str) -> tuple[dict[str, Any], list[tuple[float, float, dict[str, Any]]]]:
    """The route from *a* to *b* and the places of *kind* within
    :data:`ALONG_OFF_M` of it: ``(route, [(metres along, metres off, place)])``
    in the order met. The sums behind :func:`along`, and behind the maps
    page's ``along``. Raises as the index and the engine do."""
    r = maps_route.route_plan(a, b, by)
    line = maps_route.decode_line(r["line"])
    marks: list[tuple[float, Point]] = []            # (metres along, point): one every ALONG_EVERY_M of the road,
    gone, due = 0.0, 0.0                              # laid along each stretch, however long and straight it is
    for p, q in zip(line, line[1:]):
        seg = maps_places.metres(p, q)
        while seg and due <= gone + seg:
            t = (due - gone) / seg
            marks.append((due, (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)))
            due += ALONG_EVERY_M
        gone += seg
    marks.append((gone, line[-1]))
    seen: dict[tuple[str, float, float], tuple[list[float], dict[str, Any]]] = {}
    kinds = maps_places.kinds_of(kind)
    for at_m, p in marks[:ALONG_MARKS_MAX]:
        for c in maps_places.find_kind(kinds, p, ALONG_REACH_M, 8):
            seen.setdefault((c["name"], c["lat"], c["lon"]), ([], c))[0].append(at_m)
    # how far along and how far off is measured from the road itself, not from the mark that
    # found the place (speak-easy #27, review 2026-12-14: 64 of 219 roadside places read >500 m too far)
    cum = [0.0]
    for p, q in zip(line, line[1:]):
        cum.append(cum[-1] + maps_places.metres(p, q))
    span = ALONG_REACH_M + ALONG_EVERY_M
    met = []
    for at_ms, c in seen.values():
        # a road that doubles back passes a place more than once, and the first mark to see it may
        # stand on the far pass. Each stretch of marks that saw it is measured, and the place is met
        # where the road comes nearest (speak-easy #27, review 2026-12-14: a station 50 m from the
        # later leg of such a road read 2.1 km off the first leg and was not met at all)
        runs: list[list[float]] = []
        for at_m in at_ms:
            if runs and at_m - runs[-1][1] <= 2 * span:
                runs[-1][1] = at_m
            else:
                runs.append([at_m, at_m])
        along_m, off = min((_on_line((c["lat"], c["lon"]), line, cum, lo - span, hi + span) for lo, hi in runs),
                           key=lambda x: x[1])
        if off <= ALONG_OFF_M:
            met.append((along_m, off, c))
    return r, sorted(met, key=lambda x: x[0])


def _on_line(at: Point, line: list[Point], cum: list[float], lo: float, hi: float) -> tuple[float, float]:
    """``(metres along, metres off)`` of the nearest point of *line* to *at*,
    looking at the stretches between *lo* and *hi* metres along (flat sums
    around *at*: the stretches are a few km)."""
    k = math.cos(math.radians(at[0]))
    per_deg = maps_places.EARTH_M * math.pi / 180.0

    def xy(p: Point) -> tuple[float, float]:
        return (p[1] - at[1]) * k * per_deg, (p[0] - at[0]) * per_deg

    first = max(0, bisect.bisect_left(cum, lo) - 1)
    last = min(len(line) - 1, bisect.bisect_right(cum, hi))
    best = (cum[first], float("inf"))
    for i in range(first, max(first, last)):
        (ax, ay), (bx, by) = xy(line[i]), xy(line[i + 1])
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
        off = math.hypot(ax + t * dx, ay + t * dy)
        if off < best[1]:
            best = (cum[i] + t * (cum[i + 1] - cum[i]), off)
    if best[1] == float("inf"):                       # a line of one point
        best = (0.0, maps_places.metres(at, line[0]))
    return best


def within(frm: str = "here", minutes: Any = 15, kind: str = "", by: str = "auto") -> str:
    """A kind of place inside so many minutes, by the engine's own times."""
    by = by if by in maps_route.PROFILES else "auto"
    try:
        mins = max(1, min(180, int(float(minutes))))
    except (TypeError, ValueError):
        return "Say how many minutes."
    if not _words(kind):
        return "Say what kind of place: fuel, food, hardware, pharmacy …"
    try:
        a_name, a = place(frm or "here")
        reach = in_reach(a, mins, kind, by)
    except Lost as e:
        return str(e)
    except maps_places.NoIndex:
        return "This box cannot look places up yet (no place index)."
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_said(e)
    if not reach:
        return f"No {_words(kind)} within {mins} minutes of {a_name}."
    lines = [f"{_words(kind)} within {mins} minutes of {a_name}, nearest by road first:"]
    lines += [f"- {c['name']} — {_long(t[0])}, {_far(t[1])} · {_handle(c['name'], (c['lat'], c['lon']))}"
              for t, c in reach[:FOUND_MAX + 2]]
    return "\n".join(lines)


def along(frm: str = "here", to: str = "", kind: str = "", by: str = "auto") -> str:
    """A kind of place on the way from one place to another."""
    by = by if by in maps_route.PROFILES else "auto"
    if not _words(kind):
        return "Say what kind of place: fuel, food, hardware, pharmacy …"
    try:
        (a_name, a), (b_name, b) = _two(frm, to)
        r, rows = met_along(a, b, kind, by)
    except Lost as e:
        return str(e)
    except maps_places.NoIndex:
        return "This box cannot look places up yet (no place index)."
    except (maps_route.Unavailable, maps_route.NoRoute, TimeoutError) as e:
        return _engine_said(e)
    if not rows:
        return f"No {_words(kind)} within {_far(ALONG_OFF_M)} of the way from {a_name} to {b_name}."
    step = max(1, len(rows) // 8)
    lines = [f"{_words(kind)} on the way from {a_name} to {b_name} ({_far(r['m'])}, {_long(r['s'])}), in the order met:"]
    lines += [f"- {c['name']} — about {_far(at_m)} along, {_far(off)} off the road · {_handle(c['name'], (c['lat'], c['lon']))}"
              for at_m, off, c in rows[::step][:8]]
    return "\n".join(lines)
