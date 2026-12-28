"""The courier pad's wire (speak-easy #47; proposals/widget-wire.md W6): the
owner's phone reads what came in to his inboxes and what courier drafted.

courier is the mail-and-socials seat: the watchers keep what arrives in the
observation store (:mod:`xlii.watch_engine`: Bluesky DMs ``dm:bsky``,
Bluesky mentions ``mention:<handle>``, Gmail ``mail:gmail``, X mentions
``mention:x``), and courier drafts replies it never sends. The pad asks over
the wire (:mod:`xlii.widget_wire`)::

    {"courier": 1, "cmd": "hello"}
    {"courier": 1, "cmd": "inbox", "id": "i1", "hours": 72, "source": "dm"}
    {"courier": 1, "cmd": "drafts", "id": "d1"}

and :func:`run` answers by code from the store and courier's own desk — never
a turn, so no brain is handed the ask and no job record keeps it.

What it reads and what it never does:

* ``inbox`` answers **who, when and from where** (the inbox, a link to the
  message, a conversation id) and never the sender's own words: whether the
  pad shows them is the owner's question on #47, and until he answers the
  text stays on the box.
* ``drafts`` answers courier's own drafts, which ``draft_reply`` files by code
  in ``drafts/<year>-<month>.jsonl`` on courier's desk
  (:func:`file_draft`). A draft is courier's words to the owner; showing one
  sends nothing. Approving a send from the pad is the owner's second
  question, and nothing here sends.
* The audit counts and never names: ``inbox 3``, ``drafts 2``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

PROTO = 1                                   # the body's ``courier`` field
SEATS = frozenset({"courier"})              # the seats whose mouth answers the pad
CAN = ["inbox", "drafts"]
# the inboxes a watcher keeps, by the store's ``channel``, with the name the pad may show
INBOXES = {"dm": "Bluesky messages", "mention": "Bluesky mentions", "mail": "Gmail", "xmention": "X mentions"}
HOURS_DEFAULT = 72
HOURS_MAX = 24 * 30
ITEMS_MAX = 50
DRAFTS_MAX = 30
DRAFT_TEXT_MAX = 2000                        # a DM is at most 1,000 characters; room for more later
DRAFTS = "drafts"
_LOCK = threading.Lock()


def drafts_dir(seat: str) -> Path:
    """courier's drafts: ``~/.xlii/agents/<seat>/desk/drafts/``."""
    from xlii.project_paths import agent_home

    return agent_home(seat) / "desk" / DRAFTS


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())[:limit]


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:                       # a whole number too large to be a float (JSON allows any length)
        return None


# --------------------------------------------------------------------------- #
#  drafts
# --------------------------------------------------------------------------- #

def file_draft(seat: str, *, to: str, convo: str, text: str, now: Optional[float] = None) -> dict[str, Any]:
    """Append one draft to the month's file on *seat*'s desk (0600, its folder
    0700) and return it. Nothing is sent."""
    at = int(time.time() if now is None else now)
    to, convo, text = _text(to, 300), _text(convo, 128), str(text or "")[:DRAFT_TEXT_MAX]
    rid = hashlib.sha1(f"{at}\n{to}\n{convo}\n{text}".encode("utf-8")).hexdigest()[:12]
    row = {"id": rid, "at": at, "network": "bsky", "to": to, "convo": convo, "text": text}
    folder = drafts_dir(seat)
    with _LOCK:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / time.strftime("%Y-%m.jsonl", time.localtime(at))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
    return row


def drafts(seat: str, limit: int = DRAFTS_MAX) -> list[dict[str, Any]]:
    """The newest *limit* drafts, newest first; the months are read from the
    newest back, and no further than it takes to have that many."""
    months: list[list[dict[str, Any]]] = []
    try:
        files = sorted(drafts_dir(seat).glob("*.jsonl"), reverse=True)
    except OSError:
        return []
    for path in files:
        if sum(len(m) for m in months) >= limit:
            break
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        month: list[dict[str, Any]] = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("id") and isinstance(row.get("text"), str):
                month.append({"id": _text(row["id"], 40), "at": int(_num(row.get("at")) or 0),
                              "network": _text(row.get("network"), 12) or "bsky", "to": _text(row.get("to"), 300),
                              "convo": _text(row.get("convo"), 128), "text": row["text"][:DRAFT_TEXT_MAX]})
        months.append(month)
    # the older month first, so lines run in the order written
    rows = [row for month in reversed(months) for row in month]
    # newest first by time, and in one second the one written later (files and lines in order)
    order = {id(r): i for i, r in enumerate(sorted(rows, key=lambda r: r["at"]))}
    rows.sort(key=lambda r: (r["at"], order[id(r)]), reverse=True)
    return rows[:limit]


# --------------------------------------------------------------------------- #
#  the inbox
# --------------------------------------------------------------------------- #

def kept_inboxes() -> list[str]:
    """The inboxes a watcher keeps on this box (the radar's social entries),
    by the store's channel name."""
    from xlii.watch_engine import load_radar, social_channel

    kept = set()
    try:
        entries = load_radar(None)
    except Exception:  # noqa: BLE001 — an unreadable radar keeps nothing
        return []
    for e in entries:
        if e.get("kind") != "social":
            continue
        try:
            channel = social_channel(str(e.get("subject") or ""))
        except ValueError:
            continue
        if channel in INBOXES:
            kept.add(channel)
    return sorted(kept)


def inbox(hours: float, source: str = "", now: Optional[float] = None) -> list[dict[str, Any]]:
    """What came in over the last *hours*, newest first: who, when, from
    where. Never the text.

    For mail items (proposals/courier-mail-screen.md §2.4 Step 1, M0):
    ``from`` is the bare checked email address — never the sender's untrusted
    display name — plus ``auth`` (``verified`` | ``unverified``), ``screen``
    (``clean`` | ``flagged`` | ``held``), and ``screen_reasons`` when present.
    Held mail stays visible to the owner here with its reasons and Gmail link.
    """
    from xlii import mail_screen as ms
    from xlii.watch_engine import read_observations

    t = time.time() if now is None else now
    items = []
    for r in read_observations(since=t - hours * 3600, kind="post"):
        channel = str(r.get("channel") or "")
        if channel not in INBOXES or (source and channel != source):
            continue
        if channel == "mail":
            bare = str(r.get("from_addr") or "").strip()
            if not bare:
                _n, bare = ms.parse_from_header(str(r.get("author") or ""))
            who = _text(bare, 120) or "(unknown)"
            st = str(r.get("screen_status") or "").lower()
            reasons = [str(x) for x in (r.get("screen_reasons") or ()) if x]
            if st not in (ms.VERDICT_CLEAN, ms.VERDICT_FLAGGED, ms.VERDICT_HELD):
                v = ms.screen_mail(sender=str(r.get("author") or ""), subject=str(r.get("text") or ""))
                st, reasons = v.status, list(v.reasons)
                if not bare and v.from_addr:
                    who = _text(v.from_addr, 120)
            auth = "verified" if r.get("auth_ok") else "unverified"
            item: dict[str, Any] = {
                "id": _text(r.get("key"), 40),
                "source": channel,
                "from": who,
                "at": int(_num(r.get("posted_ts")) or _num(r.get("ts")) or 0),
                "link": _text(r.get("link"), 500),
                "auth": auth,
                "screen": st,
            }
            if reasons:
                item["screen_reasons"] = [_text(x, 40) for x in reasons[:6] if _text(x, 40)]
        else:
            item = {"id": _text(r.get("key"), 40), "source": channel, "from": _text(r.get("author"), 120),
                    "at": int(_num(r.get("posted_ts")) or _num(r.get("ts")) or 0),
                    "link": _text(r.get("link"), 500)}
        if channel == "dm":
            item["convo"] = _text(r.get("convo"), 128)
            item["unread"] = int(_num(r.get("unread")) or 0)
        if channel == "xmention":
            if r.get("spam"):
                item["spam"] = _text(r.get("spam"), 60)       # the code's rule, never the post's words
            if r.get("replied"):
                item["answered"] = True
        items.append(item)
    items.sort(key=lambda i: i["at"], reverse=True)
    return items[:ITEMS_MAX]


# --------------------------------------------------------------------------- #
#  answering
# --------------------------------------------------------------------------- #

def _no(ack: str, rid: str, line: str) -> dict[str, Any]:
    doc: dict[str, Any] = {"courier": PROTO, "ack": ack}
    if rid:
        doc["id"] = rid
    doc.update(no="bad-ask", line=line)
    return doc


def _hours_of(raw: Any) -> Optional[float]:
    if raw is None:
        return float(HOURS_DEFAULT)
    h = _num(raw)
    return h if h is not None and 1 <= h <= HOURS_MAX else None


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def run(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """One ask from the courier pad as ``(answer, audit words)``. The audit
    words count; they never carry a sender, a link or a draft."""
    cmd, rid = _text(ask.get("cmd"), 20), _text(ask.get("id"), 40)
    if type(ask.get("courier")) is not int or ask.get("courier") != PROTO:
        return _no(cmd, rid, f"This seat speaks courier {PROTO}."), f"{cmd or 'ask'} bad-ask"
    if cmd == "hello":
        return {"courier": PROTO, "ack": "hello", "seat": seat, "can": list(CAN)}, "hello"
    if cmd == "inbox":
        hours = _hours_of(ask.get("hours"))
        source = _text(ask.get("source"), 12)
        if hours is None:
            return _no(cmd, rid, f"hours is 1 to {HOURS_MAX}."), "inbox bad-ask"
        if source and source not in INBOXES:
            return _no(cmd, rid, f"source is one of {', '.join(INBOXES)}, or none for all."), "inbox bad-ask"
        kept = kept_inboxes()
        items = inbox(hours, source)
        if items:
            line = f"{_count(len(items), 'message', 'messages')} in the last {hours:g} hours, newest first"
        elif not kept:
            line = "No inbox is watched on the box yet."
        else:
            line = f"Nothing came in the last {hours:g} hours."
        doc = {"courier": PROTO, "ack": "inbox", "kept": kept, "items": items, "line": line}
        if rid:
            doc["id"] = rid
        return doc, f"inbox {len(items)}"
    if cmd == "drafts":
        rows = drafts(seat)
        line = (f"{_count(len(rows), 'draft', 'drafts')}, newest first; each is sent only on your approve at the desk"
                if rows else "No drafts.")
        doc = {"courier": PROTO, "ack": "drafts", "drafts": rows, "line": line}
        if rid:
            doc["id"] = rid
        return doc, f"drafts {len(rows)}"
    return _no(cmd, rid, "The courier pad says hello, inbox or drafts."), "ask bad-ask"
