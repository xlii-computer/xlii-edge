"""CC'ing a seat in a message to Mojo — and Mojo on watch (owner, 2026-09-29).

"can you have @sarah find out about program xyz": the ask goes to Sarah right
away, in the owner's own words (the chief of staff does not reword the boss),
and Mojo keeps a WATCH on her job for accountability:

* when the job lands, a follow-up row says she finished and what she found;
* if it has not landed after ``cc_followup_minutes`` (config, 15 by default,
  0 = never nudge), one nudge row says she is late — and the watch stays, so a
  later finish still reports.

A leading ``@sarah …`` is a DIRECT ask (roster.direct_ask_line) — the boss
handing it over himself, no watch. This module is the CC half; both use the
same notion of a seat name, and the watch list is what agents will later use
to hold each other to an ask.

Accountability is plain code: no model turn is spent to watch or to report.
The watch list lives beside the job board (``<jobs>/cc-watch.json``) so it
survives a restart of the face.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "DEFAULT_MINUTES",
    "FOLLOWUP_RING",
    "add_watch",
    "cc_mentions",
    "check_watches",
    "load_watches",
    "watch_path",
]

DEFAULT_MINUTES = 15
FOLLOWUP_RING = (0, 5, 10, 15, 30, 60, 120)   # minutes; 0 = never nudge

# an @ that STARTS a word (not sample_user@dj.example), then a seat-shaped name
_MENTION = re.compile(r"(?<![\w.@/])@([A-Za-z0-9][A-Za-z0-9_.-]*)")


def cc_mentions(text: str, *, seats: "Optional[list[str]]" = None) -> list[str]:
    """Seats CC'd anywhere in *text* (``@name`` starting a word, exact roster
    name, case-insensitive), in order, each once. A line that STARTS with a
    direct ask is the caller's to route first (roster.direct_ask_line)."""
    try:
        if seats is None:
            from xlii.roster import load_roster

            seats = list(load_roster().seats)
    except Exception:  # noqa: BLE001 — no roster → nobody to CC
        return []
    by_lower = {s.lower(): s for s in seats}
    out: list[str] = []
    for m in _MENTION.finditer(text or ""):
        # "… to @scribe." — the sentence's period is not part of the name
        # (seat names may hold dots inside: @music.dj).
        seat = by_lower.get(m.group(1).lower()) or by_lower.get(m.group(1).rstrip(".").lower())
        if seat and seat not in out:
            out.append(seat)
    return out


# --------------------------------------------------------------------------- #
#  the watch list
# --------------------------------------------------------------------------- #

def watch_path(cfg: Any) -> Path:
    from xlii.farm import job_board_root

    return job_board_root(cfg) / "cc-watch.json"


def load_watches(cfg: Any) -> list[dict]:
    try:
        raw = json.loads(watch_path(cfg).read_text(encoding="utf-8"))
        return [w for w in raw if isinstance(w, dict) and w.get("id")] if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def _save(cfg: Any, watches: list[dict]) -> None:
    from xlii.atomicio import write_text_atomic

    path = watch_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(watches, indent=1) + "\n")


def add_watch(cfg: Any, *, job_id: str, seat: str, ask: str, now: Optional[float] = None) -> dict:
    w = {"id": job_id, "seat": seat, "ask": ask.strip(), "asked_at": float(time.time() if now is None else now),
         "nudged": False}
    watches = [x for x in load_watches(cfg) if x.get("id") != job_id]
    watches.append(w)
    _save(cfg, watches)
    return w


def _reply_of(result: Any) -> str:
    text = str(getattr(result, "text", "") or "")
    if "--- reply ---" in text:
        text = text.split("--- reply ---", 1)[1]
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return (line[:240] + "…") if len(line) > 240 else line


def full_reply(result: Any, cap: int = 4000) -> str:
    """The seat's whole reply (after ``--- reply ---``), capped — what Mojo
    reads back, where the tape row shows only the first line."""
    text = str(getattr(result, "text", "") or "")
    if "--- reply ---" in text:
        text = text.split("--- reply ---", 1)[1]
    text = text.strip()
    return (text[:cap] + "\n…") if len(text) > cap else text


def cc_note(seats: "list[str]") -> str:
    """What Mojo reads on a turn whose message CCs a seat: hand it over with
    ONLY what the ask refers to — never the rest of the conversation."""
    who = ", ".join(f"@{s}" for s in seats)
    return (
        f"The owner CC'd {who} in this message: hand the ask over now with "
        "assign_seat (one call per seat). task: the owner's ask, in their words. "
        "context: only what that seat needs from our conversation to do it — the "
        "facts the ask points at (\"what we talked about\", \"that plan\") and "
        "nothing else. Everything else in our conversation stays with you; the "
        "seat learns nothing beyond the task. Then tell the owner in one or two "
        "lines what you passed along."
    )


def board_ids(board: Any) -> set:
    """Every job id on the board's live and finished lanes."""
    ids: set = set()
    for folder in (board.open_dir, board.claimed_dir, board.done_dir):
        try:
            ids |= {p.stem for p in folder.glob("*.json")}
        except OSError:
            # A missing or unreadable lane dir is treated as empty.
            pass
    return ids


def new_tickets_for(board: Any, before: set, seats: "list[str]") -> dict:
    """seat → job id for the house tickets posted to *seats* since *before*."""
    found: dict = {}
    for jid in sorted(board_ids(board) - before):
        try:
            got = board.get(jid)
        except Exception:  # noqa: BLE001 — a torn record is not a handoff
            continue
        if got is None:
            continue
        seat = str(getattr(got[1], "assignee", "") or "")
        if seat in seats and seat not in found:
            found[seat] = jid
    return found


def _short(ask: str) -> str:
    a = " ".join((ask or "").split())
    return (a[:80] + "…") if len(a) > 80 else a


def check_watches(cfg: Any, *, minutes: Optional[int] = None, board: Any = None,
                  now: Optional[float] = None) -> list[dict]:
    """One pass over the watch list. Returns follow-up events
    ``{kind: done|failed|cancelled|late|gone, seat, id, ask, text}`` and keeps
    only the jobs still running. ``late`` fires once per job."""
    watches = load_watches(cfg)
    if not watches:
        return []
    if board is None:
        from xlii.farm import job_board_root
        from xlii.job_board import JobBoard

        board = JobBoard(job_board_root(cfg))
    mins = DEFAULT_MINUTES if minutes is None else int(minutes)
    now = float(time.time() if now is None else now)
    events: list[dict] = []
    keep: list[dict] = []
    for w in watches:
        seat, jid, ask = w.get("seat", "?"), w.get("id", ""), w.get("ask", "")
        try:
            found = board.get(jid)
        except Exception:  # noqa: BLE001 — a broken record is a lost job, not a crash
            found = None
        if found is None:
            events.append({"kind": "gone", "seat": seat, "id": jid, "ask": ask,
                           "text": f"@{seat}'s job for \"{_short(ask)}\" is no longer on the board"})
            continue
        lane, _ticket, result = found
        if lane == "done" and result is not None:
            ok = str(getattr(result, "status", "")) == "done"
            reply = _reply_of(result)
            if ok:
                text = f"↳ @{seat} finished your CC'd ask \"{_short(ask)}\"" + (f": {reply}" if reply else "")
            else:
                why = str(getattr(result, "reason", "") or getattr(result, "status", ""))
                text = (f"↳ @{seat} did not finish \"{_short(ask)}\" ({why}) — "
                        f"re-ask with @{seat}, or hand it to another seat")
            events.append({"kind": "done" if ok else "failed", "seat": seat, "id": jid, "ask": ask,
                           "text": text, "reply": full_reply(result) if ok else ""})
            continue
        if lane == "cancelled":
            events.append({"kind": "cancelled", "seat": seat, "id": jid, "ask": ask,
                           "text": f"↳ @{seat}'s job for \"{_short(ask)}\" was cancelled"})
            continue
        if mins > 0 and not w.get("nudged") and now - float(w.get("asked_at", now)) >= mins * 60:
            events.append({"kind": "late", "seat": seat, "id": jid, "ask": ask,
                           "text": (f"↳ @{seat} hasn't finished \"{_short(ask)}\" after {mins} min — "
                                    "still watching; /jobs to look, or re-ask")})
            w = {**w, "nudged": True}
        keep.append(w)
    if len(keep) != len(watches) or any(e["kind"] == "late" for e in events):
        _save(cfg, keep)
    return events
