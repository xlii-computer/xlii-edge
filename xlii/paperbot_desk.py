"""The paperbot pad's wire (speak-easy #53): the owner's phone reads public
headlines and enrolled weather readings from the house's isolated daemon pool
through the ``paperbot`` seat, by code — never a seat turn.

The page in ``paperbot``'s chat talks over the encrypted widget wire
(:mod:`xlii.widget_wire`, manifest name ``paperbot``, wire key ``paper``)::

    {"paper": 1, "cmd": "hello"}
    {"paper": 1, "cmd": "headlines", "id": "h1", "hours": 24, "source": "<optional>"}
    {"paper": 1, "cmd": "weather", "id": "w1"}

What it reads and what it never does:

* Reads ONLY the owner-configured public RSS news pool (:mod:`xlii.radio_news`,
  ``kind="news"``) and enrolled daemon pool sources (:mod:`xlii.pool_sources`,
  ``kind="weather"``). Never reads ``watch/observations/``, ``mail:gmail``,
  ``dm:bsky``, or courier's inboxes, and never includes podcast episodes in
  ``headlines``.
* A headline is a stranger's words: stripped, length-bounded text only, with
  ``https://`` or ``http://`` links only (any other scheme dropped), plus its
  source and category.
* Weather reads the newest fresh reading from an enrolled weather pool source
  (e.g. ``open-meteo`` in °F and mph, coarse town only, zero coordinates), or
  answers ``no: "not-yet"`` honestly (matching the station's ``not_yet``
  contract) until configured and enrolled.
* The audit counts and never carries a headline, title, feed URL, or link:
  ``hello``, ``headlines 12``, ``headlines not-yet``, ``weather ok``,
  ``weather not-yet``.
"""

from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

PROTO = 1                                    # the body's ``paper`` field
WIDGET_NAME = "paperbot"                     # service-discovery manifest name (urn:xlii:widget:paperbot)
SEATS = frozenset({"paperbot"})              # clean cut (speak-easy #53): paperbot only
CAN = ["headlines", "weather"]

HOURS_DEFAULT = 24
HOURS_MAX = 24 * 30
SOURCES_MAX = 12
ITEMS_MAX = 50
TITLE_MAX = 220
SOURCE_NAME_MAX = 48
CATEGORY_MAX = 32
LINK_MAX = 500

NOT_YET_NO_FEEDS = "No public news feeds chosen yet."
NOT_YET_NO_WEATHER = "No town set for the weather yet."


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    stripped = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in str(value))
    return " ".join(stripped.split())[:limit]


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _hours_of(raw: Any) -> Optional[float]:
    if raw is None:
        return float(HOURS_DEFAULT)
    h = _num(raw)
    return h if h is not None and 1 <= h <= HOURS_MAX else None


def _safe_link(raw: Any) -> str:
    s = _text(raw, LINK_MAX)
    if not s:
        return ""
    low = s.lower()
    if not low.startswith(("https://", "http://")):
        return ""
    if any(ch.isspace() for ch in s):
        return ""
    return s


def _source_id(feed_url: str) -> str:
    return hashlib.sha1(feed_url.encode("utf-8")).hexdigest()[:10]


def _source_label(entry: dict[str, str]) -> str:
    label = _text(entry.get("label"), SOURCE_NAME_MAX)
    if label:
        return label
    host = (urlsplit(entry.get("url") or "").hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return _text(host or "feed", SOURCE_NAME_MAX)


def public_sources(*, cfg: Any = None, base: Optional[Path] = None) -> list[dict[str, str]]:
    """The pool's configured public news sources as ``[{id, name, category}]``,
    capped at :data:`SOURCES_MAX` (12) for the phone's source chips."""
    from xlii import radio_news as rn

    feeds = rn.read_feeds(cfg=cfg, base=base, kind="news")
    out: list[dict[str, str]] = []
    for entry in feeds[:SOURCES_MAX]:
        out.append({
            "id": _source_id(entry["url"]),
            "name": _source_label(entry),
            "category": _text(entry.get("category") or rn.DEFAULT_CATEGORY, CATEGORY_MAX),
        })
    return out


def headlines(
    hours: float,
    source: str = "",
    *,
    now: Optional[float] = None,
    cfg: Any = None,
    base: Optional[Path] = None,
) -> tuple[list[dict[str, str]], list[dict[str, Any]], str]:
    """Read fresh public news headlines from the shared pool.

    Returns ``(sources, items, not_yet_line)``. ``not_yet_line`` is non-empty
    only when no public news feeds are chosen yet or the pool has no fresh
    headlines yet (so the wire answers ``no: "not-yet"``)."""
    from xlii import radio_news as rn

    t = time.time() if now is None else float(now)
    feeds = rn.read_feeds(cfg=cfg, base=base, kind="news")
    if not feeds:
        return [], [], NOT_YET_NO_FEEDS

    sources = public_sources(cfg=cfg, base=base)
    by_url = {e["url"]: (_source_id(e["url"]), _source_label(e), _text(e.get("category") or rn.DEFAULT_CATEGORY, CATEGORY_MAX))
              for e in feeds}

    all_fresh = rn.fresh_headlines(now=t, cfg=cfg, base=base, kind="news", ttl_s=max(rn.POOL_TTL_S, hours * 3600.0))
    if not all_fresh:
        return sources, [], rn.WAITING_ON_HEADLINES_REASON

    cutoff = t - hours * 3600.0
    items: list[dict[str, Any]] = []
    for row in all_fresh:
        feed_url = str(row.get("feed") or "")
        meta = by_url.get(feed_url)
        if meta is None:
            continue
        sid, sname, cat = meta
        if source and sid != source:
            continue
        pub_ts = _num(row.get("published_ts")) or 0.0
        fetch_ts = _num(row.get("fetched_at")) or 0.0
        at = int(pub_ts if pub_ts > 0 else fetch_ts)
        # Filter by the requested window using the item's timestamp (or fetch time when undated)
        ref_ts = pub_ts if pub_ts > 0 else fetch_ts
        if ref_ts < cutoff:
            continue
        title = _text(row.get("title"), TITLE_MAX)
        if not title:
            continue
        pub_source = _text(row.get("source"), SOURCE_NAME_MAX) or sname
        items.append({
            "id": _text(row.get("id"), 40),
            "source": pub_source,
            "source_id": sid,
            "category": _text(row.get("category") or cat, CATEGORY_MAX),
            "title": title,
            "at": at,
            "link": _safe_link(row.get("link")),
        })
    items.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
    return sources, items[:ITEMS_MAX], ""


def _no(ack: str, rid: str, code: str, line: str) -> dict[str, Any]:
    doc: dict[str, Any] = {"paper": PROTO, "ack": ack}
    if rid:
        doc["id"] = rid
    doc.update(no=code, line=line)
    return doc


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _fit_answer(doc: dict[str, Any]) -> dict[str, Any]:
    """Ensure the JSON wire reply always stays within ``widget_wire.ANSWER_MAX``."""
    from xlii.widget_wire import ANSWER_MAX, size_of

    if size_of(doc) <= ANSWER_MAX:
        return doc
    items = list(doc.get("items") or [])
    out = dict(doc)
    while items and size_of(out) > ANSWER_MAX:
        items.pop()
        out["items"] = items
    return out


def run(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """One ask from the paperbot page as ``(answer, audit words)``. Never calls
    a model; audit words count and never carry a headline, title, or link."""
    cmd, rid = _text(ask.get("cmd"), 20), _text(ask.get("id"), 40)
    if type(ask.get("paper")) is not int or ask.get("paper") != PROTO:
        return _no(cmd, rid, "bad-ask", f"This seat speaks paper {PROTO}."), f"{cmd or 'ask'} bad-ask"
    if cmd == "hello":
        doc: dict[str, Any] = {"paper": PROTO, "ack": "hello", "seat": seat, "can": list(CAN)}
        if rid:
            doc["id"] = rid
        return doc, "hello"
    if cmd == "headlines":
        hours = _hours_of(ask.get("hours"))
        if hours is None:
            return _no("headlines", rid, "bad-ask", f"hours is 1 to {HOURS_MAX}."), "headlines bad-ask"
        source = _text(ask.get("source"), 40)
        sources, items, not_yet = headlines(hours, source)
        if not_yet:
            return _no("headlines", rid, "not-yet", not_yet), "headlines not-yet"
        if source and source not in {s["id"] for s in sources}:
            return _no("headlines", rid, "bad-ask", "Unknown news source id."), "headlines bad-ask"
        if items:
            line = f"{_count(len(items), 'headline', 'headlines')} in the last {hours:g} hours, newest first"
        else:
            line = f"No headlines in the last {hours:g} hours."
        wire_sources = [{"id": s["id"], "name": s["name"]} for s in sources]
        doc = {"paper": PROTO, "ack": "headlines", "sources": wire_sources, "items": items, "line": line}
        if rid:
            doc["id"] = rid
        doc = _fit_answer(doc)
        if len(doc["items"]) != len(items):
            # the size cap took some off the end: the line counts what the page is sent
            doc["line"] = f"{_count(len(doc['items']), 'headline', 'headlines')} in the last {hours:g} hours, newest first"
        return doc, f"headlines {len(doc['items'])}"
    if cmd == "weather":
        from xlii import pool_sources as ps
        from xlii import radio as _radio

        reading = ps.fresh_weather()
        if reading is None:
            why = ps.weather_not_yet_reason()
            if not why or why == _radio.STATION_NOT_YET_WEATHER:
                why = NOT_YET_NO_WEATHER
            return _no("weather", rid, "not-yet", why), "weather not-yet"
        raw_now = reading.get("now") if isinstance(reading.get("now"), dict) else {}
        now_clean: dict[str, Any] = {}
        temp_v = _num(raw_now.get("temp"))
        if temp_v is not None:
            now_clean["temp"] = int(round(temp_v))
        feels_v = _num(raw_now.get("feels"))
        if feels_v is not None:
            now_clean["feels"] = int(round(feels_v))
        sky_v = _text(raw_now.get("sky"), 60)
        if sky_v:
            now_clean["sky"] = sky_v
        wind_v = _num(raw_now.get("wind"))
        if wind_v is not None:
            now_clean["wind"] = int(round(wind_v))
        hum_v = _num(raw_now.get("humidity"))
        if hum_v is not None:
            now_clean["humidity"] = max(0, min(100, int(round(hum_v))))
        wdir_v = _text(raw_now.get("wind_dir"), 8)
        if wdir_v:
            now_clean["wind_dir"] = wdir_v
        place = _text(reading.get("place"), 80)
        units = "C" if str(reading.get("units") or "F").upper() == "C" else "F"
        weather_doc: dict[str, Any] = {
            "place": place,
            "units": units,
            "now": now_clean,
        }

        raw_today = reading.get("today")
        if isinstance(raw_today, dict):
            today_clean: dict[str, Any] = {}
            hi_v = _num(raw_today.get("high"))
            if hi_v is not None:
                today_clean["high"] = int(round(hi_v))
            lo_v = _num(raw_today.get("low"))
            if lo_v is not None:
                today_clean["low"] = int(round(lo_v))
            rain_v = _num(raw_today.get("rain"))
            if rain_v is not None:
                today_clean["rain"] = max(0, min(100, int(round(rain_v))))
            tsky_v = _text(raw_today.get("sky"), 60)
            if tsky_v:
                today_clean["sky"] = tsky_v
            rise_v = _text(raw_today.get("sunrise"), 16)
            if rise_v:
                today_clean["sunrise"] = rise_v
            set_v = _text(raw_today.get("sunset"), 16)
            if set_v:
                today_clean["sunset"] = set_v
            if today_clean:
                weather_doc["today"] = today_clean

        raw_hours = reading.get("hours")
        if isinstance(raw_hours, list):
            hours_clean: list[dict[str, Any]] = []
            for item in raw_hours[:12]:
                if not isinstance(item, dict):
                    continue
                h_lbl = _text(item.get("h"), 12)
                t_val = _num(item.get("temp"))
                if not h_lbl or t_val is None:
                    continue
                hrow: dict[str, Any] = {"h": h_lbl, "temp": int(round(t_val))}
                r_val = _num(item.get("rain"))
                if r_val is not None:
                    hrow["rain"] = max(0, min(100, int(round(r_val))))
                s_val = _text(item.get("sky"), 60)
                if s_val:
                    hrow["sky"] = s_val
                hours_clean.append(hrow)
            if hours_clean:
                weather_doc["hours"] = hours_clean

        raw_days = reading.get("days")
        if isinstance(raw_days, list):
            days_clean: list[dict[str, Any]] = []
            for item in raw_days[:5]:
                if not isinstance(item, dict):
                    continue
                d_lbl = _text(item.get("day"), 16)
                hi_val = _num(item.get("high"))
                lo_val = _num(item.get("low"))
                if not d_lbl or hi_val is None or lo_val is None:
                    continue
                drow: dict[str, Any] = {"day": d_lbl, "high": int(round(hi_val)), "low": int(round(lo_val))}
                r_val = _num(item.get("rain"))
                if r_val is not None:
                    drow["rain"] = max(0, min(100, int(round(r_val))))
                s_val = _text(item.get("sky"), 60)
                if s_val:
                    drow["sky"] = s_val
                days_clean.append(drow)
            if days_clean:
                weather_doc["days"] = days_clean

        line = _text(ps.format_dj_weather_line(reading), 200) or f"Weather for {place or 'your area'}"
        doc = {"paper": PROTO, "ack": "weather", "weather": weather_doc, "line": line}
        if rid:
            doc["id"] = rid
        doc = _fit_answer(doc)
        return doc, "weather ok"
    return _no(cmd, rid, "bad-ask", "The paperbot pad says hello, headlines or weather."), "ask bad-ask"
