"""The stream — everything the house's logs see, merged, unfiltered.

Owner 2026-11-08: "what if there was a tape that just showed 'the stream' ..
the matrix of all the requests and streams as the log sees it, unfiltered. so
at the desk one can look on long tasks what may really be happening behind the
scenes, rather than the filtered cleanup normal tape view."

The normal tape folds traces to marks on purpose; the stream is the other lens.
It reads the append-only logs xlii already keeps and merges them by time:

* ``tool``   — one line per tool start/finish, from every process that runs an
  agent (``xlii/agent_dispatch.py`` calls :func:`note`). Names and short args
  only; tool bodies never reach this file.
* ``brain``  — every model call (the brain ledger).
* ``router`` — coding-router steps (which lane did which step).
* ``house``  — the house audit (power, decisions).
* ``phone``  — the daemon audit (phone messages, buttons).
* ``job``    — job board tickets as they open, are claimed, finish.

Desk only: lines are raw. The phone gets redacted one-line summaries (a later
mini app, proposals/xlii-mojo.md).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

ROTATE_BYTES = 5 * 1024 * 1024     # the tool notes roll to stream.jsonl.1 past this
TEXT_CAP = 240                     # one line per event, never a body
TAIL_READ_BYTES = 256 * 1024       # how far back a tail looks in each log


def stream_path() -> Path:
    from xlii.project_paths import xlii_user_root

    return xlii_user_root() / "stream.jsonl"


def _clip(text: str) -> str:
    one = " ".join(str(text or "").split())
    return one if len(one) <= TEXT_CAP else one[: TEXT_CAP - 1] + "…"


def note(src: str, who: str, text: str, *, path: Optional[Path] = None) -> None:
    """Append one line to the stream. Never raises: the stream is a window,
    never a reason for a turn to fail."""
    try:
        p = path or stream_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.stat().st_size > ROTATE_BYTES:
                os.replace(p, p.with_name(p.name + ".1"))
        except FileNotFoundError:
            pass
        line = json.dumps({"ts": round(time.time(), 3), "src": src, "who": who or "", "text": _clip(text)},
                          ensure_ascii=False)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- the sources

@dataclass(frozen=True)
class Source:
    name: str
    paths: Callable[[], list[Path]]
    parse: Callable[[dict], Optional[dict]]


def _ts(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _ev(ts: Any, src: str, who: str, text: str) -> Optional[dict]:
    t = _ts(ts)
    return {"ts": t, "src": src, "who": str(who or ""), "text": _clip(text)} if t else None


def _parse_tool(d: dict) -> Optional[dict]:
    return _ev(d.get("ts"), "tool", d.get("who", ""), d.get("text", ""))


def _parse_brain(d: dict) -> Optional[dict]:
    usd = d.get("usd")
    cost = f" · ${usd:.4f}" if isinstance(usd, (int, float)) else ""
    text = (f"{d.get('model', '?')} ({d.get('role', '') or d.get('brain', '')}) · "
            f"in {d.get('in', 0)} (cached {d.get('cached', 0)}) · out {d.get('out', 0)}{cost}")
    return _ev(d.get("ts"), "brain", d.get("agent", ""), text)


def _parse_router(d: dict) -> Optional[dict]:
    secs = d.get("s")
    took = f" ({secs:.0f}s)" if isinstance(secs, (int, float)) else ""
    return _ev(d.get("ts"), "router", d.get("seat", ""),
               f"{d.get('kind', '?')} on {d.get('lane', '?')} → {d.get('outcome', '?')}{took}")


def _parse_house(d: dict) -> Optional[dict]:
    bits = [d.get("decision", ""), d.get("cap", ""), d.get("traffic", ""), d.get("role", "")]
    return _ev(d.get("ts"), "house", d.get("seat") or d.get("actor", ""),
               " · ".join(b for b in bits if b) or "event")


def _parse_phone(d: dict) -> Optional[dict]:
    body = d.get("body") or ""
    return _ev(d.get("ts"), "phone", d.get("from", ""),
               f"{body} — {d.get('status', '')}" if body else str(d.get("status", "")))


def _ledger_paths() -> list[Path]:
    from xlii.brain_ledger import ledger_dir

    d = ledger_dir()
    return sorted(d.glob("*.jsonl"))[-2:] if d.is_dir() else []


def _router_paths() -> list[Path]:
    from xlii.coding_router import router_dir

    return [router_dir() / "steps.jsonl"]


def _house_paths() -> list[Path]:
    from xlii.project_paths import xlii_user_root

    return [xlii_user_root() / "house-audit.jsonl"]


def _phone_paths() -> list[Path]:
    from xlii.daemon_gate import DEFAULT_AUDIT_LOG

    return [DEFAULT_AUDIT_LOG]


def _tool_paths() -> list[Path]:
    p = stream_path()
    return [p.with_name(p.name + ".1"), p]


SOURCES: tuple[Source, ...] = (
    Source("tool", _tool_paths, _parse_tool),
    Source("brain", _ledger_paths, _parse_brain),
    Source("router", _router_paths, _parse_router),
    Source("house", _house_paths, _parse_house),
    Source("phone", _phone_paths, _parse_phone),
)


def _lines_from(path: Path, start: int) -> tuple[list[str], int]:
    """Whole lines from byte offset *start*; returns them and the new offset
    (a partial last line waits for the next read)."""
    try:
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read()
    except OSError:
        return [], start
    cut = data.rfind(b"\n")
    if cut < 0:
        return [], start
    return data[: cut + 1].decode("utf-8", "replace").splitlines(), start + cut + 1


def _parse_lines(lines: Iterable[str], parse: Callable[[dict], Optional[dict]]) -> list[dict]:
    out = []
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            ev = parse(d)
            if ev:
                out.append(ev)
    return out


# ------------------------------------------------------------- the job board

def _jobs_root() -> Path:
    from xlii.project_paths import xlii_user_root

    return xlii_user_root() / "jobs"


def _job_events(root: Path, seen: dict[str, tuple[str, float]], *, since: float = 0.0) -> list[dict]:
    """A ticket that appeared or moved folder since the last look, as one line."""
    out = []
    for state in ("open", "claimed", "done", "cancelled"):
        d = root / state
        if not d.is_dir():
            continue
        for f in d.glob("*.json"):
            try:
                mtime = f.stat().st_mtime
            except OSError:
                continue
            key = f.stem
            if seen.get(key) == (state, mtime) or mtime < since:
                seen.setdefault(key, (state, mtime))
                continue
            seen[key] = (state, mtime)
            try:
                d_ = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                d_ = {}
            t = d_.get("ticket") if isinstance(d_.get("ticket"), dict) else d_
            who = t.get("assignee") or t.get("claimed_by") or ""
            task = t.get("task") or t.get("job") or ""
            ev = _ev(mtime, "job", who, f"{state} · {key[:8]} · {task}")
            if ev:
                out.append(ev)
    return out


# ------------------------------------------------------------------ reading

class Follower:
    """Remembers where each log was read to, so :meth:`poll` returns only what
    was written since. A rotated or truncated file starts over from its top."""

    def __init__(self) -> None:
        self._offsets: dict[str, tuple[int, int]] = {}    # path -> (inode, offset)
        self._jobs: dict[str, tuple[str, float]] = {}

    def tail(self, n: int = 200) -> list[dict]:
        """The last *n* events across every source, oldest first; the follower
        then picks up from the end of each log."""
        events: list[dict] = []
        for src in SOURCES:
            for p in src.paths():
                try:
                    st = p.stat()
                except OSError:
                    continue
                start = max(0, st.st_size - TAIL_READ_BYTES)
                lines, end = _lines_from(p, start)
                if start:
                    lines = lines[1:]            # the first line may be cut mid-way
                events.extend(_parse_lines(lines, src.parse))
                self._offsets[str(p)] = (st.st_ino, end)
        events.extend(_job_events(_jobs_root(), self._jobs))
        events.sort(key=lambda e: e["ts"])
        return events[-n:]

    def poll(self) -> list[dict]:
        events: list[dict] = []
        for src in SOURCES:
            for p in src.paths():
                try:
                    st = p.stat()
                except OSError:
                    continue
                ino, off = self._offsets.get(str(p), (st.st_ino, st.st_size))
                if ino != st.st_ino or st.st_size < off:
                    off = 0
                lines, end = _lines_from(p, off)
                self._offsets[str(p)] = (st.st_ino, end)
                events.extend(_parse_lines(lines, src.parse))
        events.extend(_job_events(_jobs_root(), self._jobs))
        events.sort(key=lambda e: e["ts"])
        return events


__all__ = ["Follower", "SOURCES", "note", "stream_path"]
