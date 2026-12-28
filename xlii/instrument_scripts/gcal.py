"""Google Calendar — the ``gcal`` stock card (xlii/stock_plugins/gcal.md,
proposals/google-ecosphere.md §3.6, G3).

``python -m xlii.instrument_scripts.gcal <verb> …`` on the owner's Calendar
grant (``xlii auth google calendar``: ``calendar.readonly``; ``--events``
adds ``calendar.events`` for ``propose-event``), read inside this process
from its own reserved vault slot by :mod:`xlii.google_oauth`:

* ``upcoming`` — the primary calendar's events from now for N days;
* ``agenda`` — the events of a day (or N days) from local midnight;
* ``propose-event`` — ONE event added to the primary calendar: a title, a
  start, an end (or minutes), a place, notes — no guests, so nobody is
  invited and nothing is mailed (``sendUpdates=none``). The owner's line
  (``plan: true``), its preview (:func:`preview_line`) showing exactly the
  event; refused before anything is sent when the grant has no
  ``calendar.events``.

Times are this box's local time zone, with its offset written out. The
token reaches only the primary calendar's events (``google_oauth.wall``):
read them, or add one. Event titles, places and organisers are strangers'
words (an invitation is anyone's): the read actions are ``untrusted_output``.
"""

from __future__ import annotations

import datetime as _dt
import re
import sys
import unicodedata
import urllib.parse
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, play
from xlii.instrument_scripts.google_common import call, clean, quoted, require

COMPARTMENT = "calendar"
API = "https://www.googleapis.com/calendar/v3/calendars/primary"
READ_SCOPES = ("https://www.googleapis.com/auth/calendar.readonly",
               "https://www.googleapis.com/auth/calendar.events")
EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"

UPCOMING_DAYS = 7
UPCOMING_MAX_DAYS = 90
AGENDA_MAX_DAYS = 31
EVENTS_MAX = 100
TITLE_MAX = 200
PLACE_MAX = 300
NOTES_MAX = 4_000
EVENT_MINUTES_MAX = 14 * 24 * 60
ALL_DAY_MAX = 14

DATA_PARAMS: dict[str, tuple[str, ...]] = {}


# --------------------------------------------------------------------------- #
#  windows
# --------------------------------------------------------------------------- #

def _now() -> _dt.datetime:
    return _dt.datetime.now().astimezone()


def _days(raw: Any, default: int, most: int) -> int:
    try:
        n = int(str(raw if raw not in (None, "") else default).strip())
    except ValueError:
        raise Refusal(f"days is a whole number from 1 to {most}, got {clean(raw, 20)!r}") from None
    if not 1 <= n <= most:
        raise Refusal(f"days is from 1 to {most}, got {n}")
    return n


def _date(raw: Any, now: Optional[_dt.datetime] = None) -> _dt.date:
    s = str(raw or "today").strip().lower()
    today = (now or _now()).date()
    if s == "today":
        return today
    if s == "tomorrow":
        return today + _dt.timedelta(days=1)
    try:
        return _dt.date.fromisoformat(s)
    except ValueError:
        raise Refusal(f"date is YYYY-MM-DD, today or tomorrow, got {clean(raw, 30)!r}") from None


def window_upcoming(days: int, now: Optional[_dt.datetime] = None) -> tuple[_dt.datetime, _dt.datetime]:
    start = (now or _now()).replace(microsecond=0)
    return start, start + _dt.timedelta(days=days)


def window_agenda(day: _dt.date, days: int, tz: Optional[_dt.tzinfo] = None) -> tuple[_dt.datetime, _dt.datetime]:
    if tz is not None:
        start = _dt.datetime.combine(day, _dt.time(0, 0), tzinfo=tz)
        return start, start + _dt.timedelta(days=days)
    # this box's zone, each end at its own offset (a window across a DST change)
    start = _dt.datetime.combine(day, _dt.time(0, 0)).astimezone()
    return start, _dt.datetime.combine(day + _dt.timedelta(days=days), _dt.time(0, 0)).astimezone()


def events_url(start: _dt.datetime, end: _dt.datetime) -> str:
    q = {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
         "orderBy": "startTime", "maxResults": str(EVENTS_MAX)}
    return f"{API}/events?" + urllib.parse.urlencode(q)


def _when(ev: dict[str, Any]) -> str:
    start, end = ev.get("start") or {}, ev.get("end") or {}
    if start.get("date"):
        try:
            d0 = _dt.date.fromisoformat(str(start["date"]))
            d1 = _dt.date.fromisoformat(str(end.get("date") or start["date"]))
        except ValueError:
            return clean(start.get("date"), 20)
        span = (d1 - d0).days
        return f"{d0:%a %Y-%m-%d} all day" + (f" ({span} days)" if span > 1 else "")
    try:
        t0 = _dt.datetime.fromisoformat(str(start.get("dateTime"))).astimezone()
        t1 = _dt.datetime.fromisoformat(str(end.get("dateTime") or start.get("dateTime"))).astimezone()
    except (ValueError, TypeError):
        return clean(start.get("dateTime"), 30) or "?"
    tail = f"{t1:%H:%M}" if t1.date() == t0.date() else f"{t1:%a %Y-%m-%d %H:%M}"
    return f"{t0:%a %Y-%m-%d %H:%M}–{tail}"


def listing(start: _dt.datetime, end: _dt.datetime, what: str) -> str:
    granted = _granted()
    if not any(s in granted for s in READ_SCOPES):
        require(COMPARTMENT, READ_SCOPES[0])
    doc = call(COMPARTMENT, "GET", events_url(start, end), "list events")
    items = [e for e in (doc.get("items") or []) if isinstance(e, dict) and e.get("status") != "cancelled"]
    span = f"{start:%a %Y-%m-%d %H:%M} → {end:%a %Y-%m-%d %H:%M} ({start:%Z}{start:%z})"
    if not items:
        return f"no events {what} — {span}"
    lines = [f"{len(items)} event{'s' if len(items) != 1 else ''} {what} — {span}:"]
    for ev in items[:EVENTS_MAX]:
        parts = [_when(ev), quoted(ev.get("summary") or "(no title)", TITLE_MAX)]
        if ev.get("location"):
            parts.append(f"at {quoted(ev['location'], 120)}")
        org = (ev.get("organizer") or {}).get("email")
        if org and not (ev.get("organizer") or {}).get("self"):
            parts.append(f"from {clean(org, 80)}")
        if ev.get("status") == "tentative":
            parts.append("tentative")
        lines.append(" · ".join(parts))
    if doc.get("nextPageToken"):
        lines.append(f"… more than {EVENTS_MAX} events — ask a shorter window")
    return "\n".join(lines)


def _granted() -> frozenset:
    from xlii import google_oauth as go

    return go.granted_scopes(COMPARTMENT)


# --------------------------------------------------------------------------- #
#  propose-event — the owner's line
# --------------------------------------------------------------------------- #

def _plain(raw: Any, what: str, most: int, *, required: bool = False) -> str:
    s = str(raw or "")
    if required and not s.strip():
        raise Refusal(f"{what} is required — nothing was added")
    if len(s) > most:
        raise Refusal(f"{what} is at most {most:,} characters — nothing was added")
    return s.strip()


def parse_start(raw: Any) -> tuple[Optional[_dt.datetime], Optional[_dt.date]]:
    """``YYYY-MM-DD HH:MM`` (or ``T``) in this box's zone → a timed start;
    ``YYYY-MM-DD`` → an all-day event."""
    s = str(raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return None, _dt.date.fromisoformat(s)
        except ValueError:
            pass
    else:
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[T ](\d{1,2}):(\d{2})", s)
        if m:
            try:
                naive = _dt.datetime.fromisoformat(f"{m.group(1)}T{int(m.group(2)):02d}:{m.group(3)}")
                return naive.astimezone(), None          # this box's zone, its offset on that date
            except ValueError:
                pass
    raise Refusal(f"start is YYYY-MM-DD HH:MM (this box's time) or YYYY-MM-DD for all day, got {clean(s, 40)!r} "
                  "— nothing was added")


def _minutes(raw: Any) -> int:
    try:
        n = int(str(raw if raw not in (None, "") else 60).strip())
    except ValueError:
        raise Refusal(f"minutes is a whole number, got {clean(raw, 20)!r} — nothing was added") from None
    if not 1 <= n <= EVENT_MINUTES_MAX:
        raise Refusal(f"minutes is from 1 to {EVENT_MINUTES_MAX:,} — nothing was added")
    return n


def event_of(params: dict[str, Any]) -> dict[str, Any]:
    """The exact event body sent — built only from the line's params."""
    title = _plain(params.get("title"), "title", TITLE_MAX, required=True)
    place = _plain(params.get("location"), "location", PLACE_MAX)
    notes = _plain(params.get("notes"), "notes", NOTES_MAX).replace("\r\n", "\n").replace("\r", "\n")
    bad = next((c for c in notes if c not in "\n\t" and unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")), None)
    if bad is not None:
        # the preview shows the notes as sent, so nothing in them may read differently there (G3 review L3)
        raise Refusal(f"notes carry a control or format character (U+{ord(bad):04X}) — nothing was added")
    for v, what in ((title, "title"), (place, "location")):
        if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in v):
            raise Refusal(f"{what} is one plain line — nothing was added")
    start, day = parse_start(params.get("start"))
    ev: dict[str, Any] = {"summary": title}
    if day is not None:
        span = _days(params.get("days"), 1, ALL_DAY_MAX)
        ev["start"] = {"date": day.isoformat()}
        ev["end"] = {"date": (day + _dt.timedelta(days=span)).isoformat()}   # Google's end is exclusive
    else:
        assert start is not None
        end = start + _dt.timedelta(minutes=_minutes(params.get("minutes")))
        ev["start"] = {"dateTime": start.isoformat()}
        ev["end"] = {"dateTime": end.isoformat()}
    if place:
        ev["location"] = place
    if notes:
        ev["description"] = notes
    return ev


def insert_url() -> str:
    return f"{API}/events?" + urllib.parse.urlencode({"sendUpdates": "none"})


def propose_event(params: dict[str, Any]) -> str:
    ev = event_of(params)
    require(COMPARTMENT, EVENTS_SCOPE)
    doc = call(COMPARTMENT, "POST", insert_url(), "add the event", json_body=ev)
    return (f"added to your primary calendar: {quoted(ev['summary'], 120)} · {_when(ev)} · id "
            f"{clean(doc.get('id') or '?', 80)} — no guests, nobody was invited")


def check_params(action_id: str, params: dict[str, Any]) -> str:
    try:
        if action_id == "propose-event":
            event_of(params)
        elif action_id == "upcoming":
            _days(params.get("days"), UPCOMING_DAYS, UPCOMING_MAX_DAYS)
        elif action_id == "agenda":
            _date(params.get("date"))
            _days(params.get("days"), 1, AGENDA_MAX_DAYS)
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed ``/play gcal propose-event …``
    line: exactly the event, read from the line itself."""
    if action_id != "propose-event":
        return ""
    try:
        ev = event_of(params)
    except Refusal as e:
        return f"preview refused: {e}"
    zone = _now().strftime("%Z %z")
    lines = [f"Google Calendar — ONE event added to your primary calendar, no guests, nobody invited "
             f"(times are this box's, {zone})",
             f"Title: {ev['summary']}", f"When: {_when(ev)}"]
    if ev.get("location"):
        lines.append(f"Where: {ev['location']}")
    if ev.get("description"):
        lines.append("Notes:\n" + str(ev["description"]))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def v_upcoming(a: Any) -> str:
    days = _days(a.days, UPCOMING_DAYS, UPCOMING_MAX_DAYS)
    start, end = window_upcoming(days)
    return listing(start, end, f"in the next {days} day{'s' if days != 1 else ''}")


def v_agenda(a: Any) -> str:
    day = _date(a.date)
    days = _days(a.days, 1, AGENDA_MAX_DAYS)
    start, end = window_agenda(day, days)
    return listing(start, end, f"on {day:%a %Y-%m-%d}" + (f" and the {days - 1} days after" if days > 1 else ""))


def v_propose_event(a: Any) -> str:
    return propose_event({"title": a.title, "start": a.start, "minutes": a.minutes, "days": a.days,
                          "location": a.location, "notes": a.notes})


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.gcal",
               description="Google Calendar for the gcal card: read a window, or add one event (no guests).")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    u = sub.add_parser("upcoming", help="events from now for N days")
    u.add_argument("--days", default=str(UPCOMING_DAYS))
    u.set_defaults(verb_fn=v_upcoming)
    g = sub.add_parser("agenda", help="the events of a day (or N days)")
    g.add_argument("--date", default="today")
    g.add_argument("--days", default="1")
    g.set_defaults(verb_fn=v_agenda)
    e = sub.add_parser("propose-event", help="add ONE event to the primary calendar, no guests")
    e.add_argument("--title", required=True)
    e.add_argument("--start", required=True)
    e.add_argument("--minutes", default="60")
    e.add_argument("--days", default="1")
    e.add_argument("--location", default="")
    e.add_argument("--notes", default="")
    e.set_defaults(verb_fn=v_propose_event)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
