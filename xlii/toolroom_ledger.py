"""The toolroom's wire (xlii-mojo ``docs/widgets/toolroom.md``; speak-easy
#30): a closed shift from the owner's phone is logged into the shop seat's
own desk.

The toolroom widget in Mojo is a shift clock: jobs on machines, each job's
share of the shift's hours. The clock runs on the phone and needs no signal.
When the owner closes a shift the page sends it as a wire message
(:mod:`xlii.widget_wire`)::

    {"toolroom": 1, "cmd": "close_shift", "at": 1797100000, "shift_hours": 10,
     "closed": true, "total_weight": 8.6,
     "jobs": [{"nickname": "Job A", "segments": 2, "weight": 2.1, "hours": 2.44}]}

:func:`run` logs it by code — one line of JSON in
``shifts/<year>-<month>.jsonl`` in the seat's desk — and answers that it is
logged. The same shift sent twice (the page's clock ran out and it sent
again) is logged once: a shift is known by the widget's thread and its
``at``. No brain reads a shift on its way in; the seat reads its ledger when
the owner asks about his week. The audit counts jobs and never names one.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any

PROTO = 1                                   # the body's ``toolroom`` field
SEATS = frozenset({"turner"})               # the seats whose mouth answers the toolroom
CAN = ["close_shift"]
JOBS_MAX = 200                              # jobs one shift may carry
NAME_MAX = 60
HOURS_MAX = 24.0
LOGGED_KEPT = 2000                          # shifts remembered as logged
SHIFTS = "shifts"
LOGGED = ".logged"
DIGEST_SHIFTS = 3
_LOCK = threading.Lock()


def ledger_dir(seat: str) -> Path:
    """The seat's shift ledger: ``~/.xlii/agents/<seat>/desk/shifts/``."""
    from xlii.project_paths import agent_home

    return agent_home(seat) / "desk" / SHIFTS


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())[:limit]


def _hours(h: float) -> str:
    return f"{h:g}"


def shift_of(ask: dict[str, Any], now: float) -> tuple[dict[str, Any] | None, str]:
    """The shift an ask carries, made plain: ``(shift, "")``, or ``(None,
    why not)``."""
    hours = _num(ask.get("shift_hours"))
    if hours is None or not 0 < hours <= HOURS_MAX:
        return None, f"A shift is between 0 and {HOURS_MAX:g} hours long."
    raw = ask.get("jobs")
    if not isinstance(raw, list) or len(raw) > JOBS_MAX:
        return None, f"A shift carries its jobs, at most {JOBS_MAX}."
    jobs = []
    for j in raw:
        if not isinstance(j, dict):
            continue
        name = _text(j.get("nickname"), NAME_MAX)
        h = _num(j.get("hours"))
        if not name or h is None or h < 0:
            continue
        jobs.append({"nickname": name, "segments": int(_num(j.get("segments")) or 0),
                     "weight": round(_num(j.get("weight")) or 0.0, 4), "hours": round(h, 2)})
    at = _num(ask.get("at"))
    if at is None or abs(at - now) > 366 * 86400:
        at = now
    return {"at": int(at), "shift_hours": round(hours, 2), "total_weight": round(_num(ask.get("total_weight")) or 0.0, 4),
            "closed": ask.get("closed") is True, "jobs": jobs}, ""


def log_shift(seat: str, thread: str, shift: dict[str, Any], raw_at: Any) -> bool:
    """Append *shift* to the month's ledger. False when this thread's shift
    of that ``at`` is there already."""
    folder = ledger_dir(seat)
    key = f"{thread}:{raw_at if _num(raw_at) is not None else shift['at']}"
    with _LOCK:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            known = (folder / LOGGED).read_text(encoding="utf-8").split("\n")
        except OSError:
            known = []
        if key in known:
            return False
        path = folder / time.strftime("%Y-%m.jsonl", time.localtime(shift["at"]))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps({**shift, "logged_at": int(time.time())}, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        from xlii.atomicio import write_text_atomic

        write_text_atomic(folder / LOGGED, "\n".join([k for k in known if k][-(LOGGED_KEPT - 1):] + [key]) + "\n")
    return True


def shifts(seat: str, limit: int = DIGEST_SHIFTS) -> list[dict[str, Any]]:
    """The newest *limit* logged shifts by their own time, newest first (a
    shift sent late is still where its day puts it). The two newest months
    are read."""
    folder = ledger_dir(seat)
    rows: list[dict[str, Any]] = []
    try:
        files = sorted(folder.glob("*.jsonl"), reverse=True)[:2]
    except OSError:
        return rows
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("jobs"), list):
                rows.append(row)
    rows.sort(key=lambda r: float(_num(r.get("at")) or 0), reverse=True)
    return rows[:limit]


def digest(seat: str) -> list[str]:
    """Lines for the start of the seat's run: its last few shifts."""
    rows = shifts(seat)
    if not rows:
        return []
    lines = ["shifts logged from the toolroom clock, newest first (shifts/<year>-<month>.jsonl holds every one):"]
    for r in rows:
        day = time.strftime("%Y-%m-%d", time.localtime(float(r.get("at") or 0)))
        jobs = ", ".join(f"{_text(j.get('nickname'), NAME_MAX)} {_hours(float(j.get('hours') or 0))} h"
                         for j in r["jobs"][:8] if isinstance(j, dict))
        more = f" and {len(r['jobs']) - 8} more" if len(r["jobs"]) > 8 else ""
        lines.append(f"- {day} · {_hours(float(r.get('shift_hours') or 0))} h shift · {jobs}{more}")
    return lines


def _no(ack: str, line: str) -> dict[str, Any]:
    return {"toolroom": PROTO, "ack": ack, "no": "bad-ask", "line": line}


def run(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """One ask from the toolroom as ``(answer, audit words)``. The audit
    words count jobs; they never carry a job's name or its hours."""
    cmd = _text(ask.get("cmd"), 20)
    if type(ask.get("toolroom")) is not int or ask.get("toolroom") != PROTO:
        return _no(cmd, f"This seat speaks toolroom {PROTO}."), f"{cmd or 'ask'} bad-ask"
    if cmd == "hello":
        return {"toolroom": PROTO, "ack": "hello", "seat": seat, "can": list(CAN)}, "hello"
    if cmd == "close_shift":
        shift, why = shift_of(ask, time.time())
        if shift is None:
            return _no("close_shift", why), "close_shift bad-ask"
        fresh = log_shift(seat, thread, shift, ask.get("at"))
        n = len(shift["jobs"])
        line = f"Logged {_hours(shift['shift_hours'])} h shift ({n} job{'s' if n != 1 else ''})."
        return ({"toolroom": PROTO, "ack": "close_shift", "line": line},
                f"close_shift logged, {n} jobs" if fresh else "close_shift again")
    return _no(cmd, "The toolroom says hello or close_shift."), "ask bad-ask"
