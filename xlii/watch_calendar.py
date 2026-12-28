"""The watch calendar — dated events from the store, and an ``.ics`` of them (E5).

proposals/watch-engine.md E5. Nothing here is invented by a model: every
event is a date the engine already holds —

    thesis      an open thesis's horizon (the forecast ledger)
    radar       the day an unpinned radar entry fades
    filing      a filing the ``filings`` watcher fetched (its file date)
    trip        a trigger that tripped (the row's time)

``events()`` lists them in a window around today; ``to_ics()`` renders the
list as a calendar file any calendar app imports (RFC 5545, all-day events,
one UID per event so a re-import updates instead of duplicating).

Earnings dates are not here yet: no keyless card returns forward earnings
dates (the Yahoo quote is chart meta, Alpha Vantage's calendar is a CSV
endpoint the card format does not carry). When a card does, it is one more
line in ``events()``.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_AHEAD_DAYS = 60
DEFAULT_BACK_DAYS = 30
_DAY = 86400.0


def _day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _event(kind: str, when: float, summary: str, *, subject: str = "", detail: str = "",
           uid: str = "") -> dict:
    return {"kind": kind, "at": float(when), "day": _day_of(when), "subject": subject,
            "summary": summary, "detail": detail, "uid": uid or f"{kind}-{subject}-{int(when)}"}


def events(*, now: Optional[float] = None, ahead_days: int = DEFAULT_AHEAD_DAYS,
           back_days: int = DEFAULT_BACK_DAYS, base: Optional[Path] = None) -> list[dict]:
    """Dated events in ``[now - back_days, now + ahead_days]``, oldest first.
    Never raises; a store that cannot be read contributes nothing."""
    t = time.time() if now is None else now
    lo, hi = t - back_days * _DAY, t + ahead_days * _DAY
    out: list[dict] = []
    try:
        from xlii.forecast_ledger import describe, load_theses

        for th in load_theses(base):
            if th.get("status") != "open":
                continue
            when = float(th.get("resolves_at") or 0)
            if lo <= when <= hi:
                out.append(_event("thesis", when, f"thesis resolves · {describe(th).split(' · resolves')[0]}",
                                  subject=str(th.get("subject") or ""), detail=str(th.get("claim") or ""),
                                  uid=f"thesis-{th.get('id')}"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from xlii.watch_engine import load_radar

        for e in load_radar(base):
            if e.get("pinned") or e.get("expires") is None:
                continue
            when = float(e["expires"])
            if lo <= when <= hi:
                out.append(_event("radar", when, f"radar · {e.get('subject')} fades unless mentioned again",
                                  subject=str(e.get("subject") or ""), detail=str(e.get("provenance") or ""),
                                  uid=f"radar-{e.get('subject')}-{e.get('kind')}"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from xlii.watch_engine import read_observations

        for r in read_observations(since=lo, kind="filing", base=base):
            when = _parse_day(str(r.get("file_date") or "")) or float(r.get("ts") or 0)
            if lo <= when <= hi:
                out.append(_event("filing", when, f"filing · {r.get('subject')} {r.get('form')} · {r.get('filer') or ''}".strip(),
                                  subject=str(r.get("subject") or ""), detail=str(r.get("link") or ""),
                                  uid=f"filing-{r.get('key') or r.get('adsh') or int(when)}"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from xlii.watch_triggers import list_trips

        for tr in list_trips(since=lo, base=base):
            when = float(tr.get("at") or 0)
            if lo <= when <= hi:
                out.append(_event("trip", when, f"trip · {tr.get('subject')} · {tr.get('note')}",
                                  subject=str(tr.get("subject") or ""), detail=str(tr.get("owner") or ""),
                                  uid=f"trip-{tr.get('id')}"))
    except Exception:  # noqa: BLE001
        pass
    out.sort(key=lambda e: (e["at"], e["kind"], e["subject"]))
    return out


def _parse_day(raw: str) -> Optional[float]:
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").timestamp()
    except ValueError:
        return None


def _ics_text(s: str) -> str:
    """RFC 5545 TEXT: escape backslash, comma, semicolon, newline; one line."""
    s = " ".join(str(s or "").split())
    return s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")


def _fold(line: str) -> str:
    """Lines of at most 75 octets, continuation lines start with a space."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    out, chunk = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(chunk) + len(b) > (75 if not out else 74):
            out.append(chunk.decode("utf-8"))
            chunk = b""
        chunk += b
    out.append(chunk.decode("utf-8"))
    return "\r\n ".join(out)


def to_ics(evs: list[dict], *, now: Optional[float] = None) -> str:
    """The events as one VCALENDAR of all-day VEVENTs."""
    t = time.time() if now is None else now
    stamp = datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//xlii//watch//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:xlii watch"]
    for e in evs:
        day = datetime.fromtimestamp(float(e["at"]))
        lines += ["BEGIN:VEVENT",
                  _fold(f"UID:{_ics_text(e.get('uid') or '')}@xlii.watch"),
                  f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                  _fold(f"SUMMARY:{_ics_text(e.get('summary') or '')}")]
        if e.get("detail"):
            lines.append(_fold(f"DESCRIPTION:{_ics_text(e['detail'])}"))
        lines.append(_fold(f"CATEGORIES:{_ics_text(e.get('kind') or 'watch')}"))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def write_ics(path: Path, evs: list[dict], *, now: Optional[float] = None) -> Path:
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(to_ics(evs, now=now).encode("utf-8"))      # CRLF kept: text mode would fold it
    return path


def render_lines(evs: list[dict], *, now: Optional[float] = None, limit: int = 40) -> list[str]:
    """What the CLI and the pane print: ``YYYY-MM-DD  kind  summary``."""
    t = time.time() if now is None else now
    out = []
    for e in evs[:limit]:
        mark = "·" if float(e["at"]) >= t else "✓"
        out.append(f"{e['day']}  {mark} {e['kind']:<7} {e['summary']}")
    return out
