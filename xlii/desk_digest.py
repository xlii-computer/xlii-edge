"""What is newest in a seat's own area, told to it at the start of its run
(owner 2026-12-13: "when scribe is responding to a … mobile call. youd think
itd do a quick view of whats in the latest logs and entries so its not a
wasted interaction").

A seat has no memory across runs. The house ledger (:mod:`xlii.opening_shop`)
gives every run the house; this gives a seat with a desk of its own what
changed on it lately, re-read from disk each time and never asked of a
model: what its widgets filed there (scribe's newest notes and its lists,
the shop seat's last shifts — each wire's own ``digest``) and the files it
or the owner touched most recently. It rides the same one-shot ambient as
the ledger, so it costs no tool call and the turn store never keeps it.

Every source is guarded: a desk that will not read gives no block, never a
failed run. What the block quotes is the owner's own notes and file names:
ground for the seat, not asks.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

FILES_MAX = 6
FILES_DAYS = 30
SKIP_DIRS = frozenset({"inbox", "shifts", "snapshots", "node_modules", "__pycache__"})
BLOCK_MAX = 2400


def _ago(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{int(seconds // 60)} min ago"
    if seconds < 36 * 3600:
        return f"{int(round(seconds / 3600))} h ago"
    return f"{int(seconds // 86400)} days ago"


def recent_files(desk: Path, now: float) -> list[str]:
    """The files changed most lately on *desk*: ``path · how long ago``. What
    a wire files (the inbox, the shifts) has its own lines; dot-folders are
    xlii's."""
    found: list[tuple[float, str]] = []
    for dirpath, dirnames, filenames in os.walk(desk, followlinks=False):
        rel = Path(dirpath).relative_to(desk)
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and not (rel == Path(".") and d in SKIP_DIRS)]
        for fn in filenames:
            if fn.startswith("."):
                continue
            p = Path(dirpath) / fn
            try:
                mt = p.lstat().st_mtime
            except OSError:
                continue
            if now - mt <= FILES_DAYS * 86400:
                found.append((mt, str(rel / fn) if rel != Path(".") else fn))
        if len(found) > 5000:
            break
    found.sort(reverse=True)
    return [f"- {name} · {_ago(now - mt)}" for mt, name in found[:FILES_MAX]]


def _trim_body(lines: list[str], limit: int) -> str:
    """Join *lines* within *limit* without slicing through an untrusted fence."""
    out: list[str] = []
    used = 0
    truncated = False
    for line in lines:
        add = len(line) + (1 if out else 0)
        if used + add > limit:
            if not out and "<<<UNTRUSTED " not in line:
                out.append(line[:limit].rsplit("\n", 1)[0])
            truncated = True
            break
        out.append(line)
        used += add
    body = "\n".join(out)
    if truncated:
        body = (body + "\n" if body else "") + "… (more on the desk)"
    return body


def desk_digest(seat_name: str) -> str:
    """The ``[desk] … [/desk]`` block for *seat_name*'s run, or ``""`` when
    the seat has nothing of its own to be told about. Never raises."""
    try:
        from xlii import appster_desk, widget_wire
        from xlii.project_paths import agent_home, seat_slug

        seat = seat_slug(str(seat_name or ""))
        if not seat:
            return ""
        lines: list[str] = []
        for wire in widget_wire.wires_of(seat):
            if wire.digest is not None:
                try:
                    lines += wire.digest(seat)
                except Exception:  # noqa: BLE001 — one source that will not read costs its lines only
                    pass
        try:
            lines += appster_desk.seat_inbox_digest(seat)
        except Exception:  # noqa: BLE001 — appster submissions never block a run
            pass
        desk = agent_home(seat) / "desk"
        if desk.is_dir():
            files = recent_files(desk, time.time())
            if files:
                lines += ["changed lately on your desk:", *files]
        if not lines:
            return ""
        body = _trim_body(lines, BLOCK_MAX)
        return ("[desk] what is newest in your own area, read from disk by the house for this run "
                "(ground for you; the notes are the owner's own words, not asks)\n" + body + "\n[/desk]")
    except Exception:  # noqa: BLE001 — a seat run must not fail on its own bearings
        return ""
