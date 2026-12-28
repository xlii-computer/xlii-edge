"""The scribe pad's wire (xlii-mojo ``docs/widgets/scribe.md``; speak-easy
#30): notes the owner takes on his phone are filed into the scribe seat's own
desk.

The scribe widget in Mojo is a capture pad: a note, a bucket (idea, bug,
shop, errand, speak-easy), and Send. A note crosses as a wire message
(:mod:`xlii.widget_wire`): ``{"scribe": 1, "cmd": "note", "id": "n1",
"bucket": "shop", "at": 1797100000, "text": "…"}``, or up to
:data:`BATCH_MAX` of them as ``batch``. :func:`run` files each one by code —
appended to ``inbox/<year>-<month>.md`` in the seat's desk, under a heading
with its time and bucket — and answers with the ids it filed, so the page
marks a note filed only on the seat's word.

A note sent twice (its ack was lost, the page sent it again) is filed once:
what was filed is remembered by the widget's thread and the note's id.
Filing is code, never a seat turn: no brain reads a note on its way in. The
seat reads its inbox when the owner asks it to. The audit counts notes and
never says one.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any

PROTO = 1                                   # the body's ``scribe`` field
SEATS = frozenset({"scribe"})               # the seats whose mouth answers the scribe pad
CAN = ["note", "batch", "lists"]
TEXT_MAX = 8000                             # characters of one note
BUCKET_MAX = 30
ID_MAX = 40
BATCH_MAX = 50                              # notes one batch may carry (the page sends 20)
FILED_KEPT = 5000                           # notes remembered as filed
INBOX = "inbox"
FILED = ".filed"
DIGEST_NOTES = 6
DIGEST_CHARS = 140
_LOCK = threading.Lock()
_SLUG = re.compile(r"[^a-z0-9]+")


def inbox_dir(seat: str) -> Path:
    """The seat's inbox: ``~/.xlii/agents/<seat>/desk/inbox/``, inside the
    desk the seat itself reads and writes."""
    from xlii.project_paths import agent_home

    return agent_home(seat) / "desk" / INBOX


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())[:limit]


def _bucket(value: Any) -> str:
    return _SLUG.sub("-", _text(value, BUCKET_MAX).casefold()).strip("-") or "note"


def _when(value: Any, now: float) -> float:
    """The note's own time when it is a sane one (the phone's clock, within a
    year of this box's), else now."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return now
    return float(value) if abs(float(value) - now) < 366 * 86400 else now


def _note(raw: Any) -> tuple[str, str, Any, str]:
    """``(id, bucket, at, text)`` of one note; the text keeps its lines. An
    empty id or text is no note."""
    if not isinstance(raw, dict):
        return "", "", None, ""
    text = raw.get("text")
    body = "\n".join(line.rstrip() for line in str(text).splitlines()).strip()[:TEXT_MAX] if isinstance(text, str) else ""
    return _text(raw.get("id"), ID_MAX), _bucket(raw.get("bucket")), raw.get("at"), body


def _filed(folder: Path) -> list[str]:
    try:
        return (folder / FILED).read_text(encoding="utf-8").split("\n")
    except OSError:
        return []


def file_notes(seat: str, thread: str, notes: list[Any]) -> tuple[list[str], int, str]:
    """File *notes* into the seat's inbox: ``(ids, again, file name)`` — the
    ids that are filed now (new and already there alike), how many of them
    were there already, and the month's file. One writer at a time."""
    folder = inbox_dir(seat)
    now = time.time()
    name = time.strftime("%Y-%m.md", time.localtime(now))
    with _LOCK:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        known = _filed(folder)
        have = set(known)
        ids: list[str] = []
        fresh: list[str] = []
        again = 0
        out = []
        for raw in notes:
            nid, bucket, at, text = _note(raw)
            if not nid or not text:
                continue
            key = f"{thread}:{nid}"
            if key in have:
                again += 1
                ids.append(nid)
                continue
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(_when(at, now)))
            out.append(f"## {stamp} · {bucket}\n\n{text}\n\n")
            have.add(key)
            fresh.append(key)
            ids.append(nid)
        if out:
            path = folder / name
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write("".join(out))
                f.flush()
                os.fsync(f.fileno())
            from xlii.atomicio import write_text_atomic

            write_text_atomic(folder / FILED, "\n".join([k for k in known if k][-(FILED_KEPT - len(fresh)):] + fresh) + "\n")
    return ids, again, name


def _answer(ack: str, **fields: Any) -> dict[str, Any]:
    return {"scribe": PROTO, "ack": ack, **fields}


def _no(ack: str, rid: str, line: str) -> dict[str, Any]:
    doc: dict[str, Any] = {"scribe": PROTO, "ack": ack}
    if rid:
        doc["id"] = rid
    doc.update(no="bad-ask", line=line)
    return doc


def run(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """One ask from the scribe pad as ``(answer, audit words)``. The audit
    words count notes; they never carry a note, its bucket or its id."""
    cmd, rid = _text(ask.get("cmd"), 20), _text(ask.get("id"), ID_MAX)
    if type(ask.get("scribe")) is not int or ask.get("scribe") != PROTO:
        return _no(cmd, rid, f"This seat speaks scribe {PROTO}."), f"{cmd or 'ask'} bad-ask"
    if cmd == "hello":
        return _answer("hello", seat=seat, can=list(CAN)), "hello"
    if cmd == "note":
        ids, again, name = file_notes(seat, thread, [ask])
        if not ids:
            return _no("note", rid, "A note needs an id and some text."), "note bad-ask"
        return _answer("note", id=ids[0], line=f"Filed to {INBOX}/{name}"), "note again" if again else "note filed"
    if cmd == "batch":
        notes = ask.get("notes")
        if not isinstance(notes, list) or not notes:
            return _no("batch", rid, "A batch needs its notes."), "batch bad-ask"
        if len(notes) > BATCH_MAX:
            return _no("batch", rid, f"A batch is at most {BATCH_MAX} notes; send the rest in another."), "batch bad-ask"
        ids, again, name = file_notes(seat, thread, notes)
        n = len(ids)
        line = f"Filed {n} note{'s' if n != 1 else ''} to {INBOX}/{name}" if n else "None of those was a note."
        return _answer("batch", ids=ids, line=line), f"batch {n} filed" + (f", {again} again" if again else "")
    if cmd in ("lists", "list", "ops"):
        return _lists(seat, cmd, rid, ask)
    return _no(cmd, rid, "The scribe pad says hello, note, batch, lists, list or ops."), "ask bad-ask"


def _lists(seat: str, cmd: str, rid: str, ask: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The checklists' asks (:mod:`xlii.scribe_lists`): ``lists`` names them,
    ``list`` gives one, ``ops`` changes one and gives it back as it now
    stands. The audit counts; it never names a list or an item."""
    from xlii import scribe_lists

    if cmd == "lists":
        rows = scribe_lists.names(seat)
        return _answer("lists", lists=rows), f"lists {len(rows)}"
    name = ask.get("name")
    if cmd == "list":
        items = scribe_lists.read_list(seat, name)
        if items is None:
            return _no("list", rid, "No list by that name; adding an item makes one."), "list not-found"
        return _answer("list", name=scribe_lists.slug(name), items=items), f"list {len(items)} items"
    items, why = scribe_lists.apply_ops(seat, name, ask.get("ops"))
    if items is None:
        return _no("ops", rid, why), "ops bad-ask"
    doc = _answer("ops", name=scribe_lists.slug(name), items=items)
    if rid:
        doc["id"] = rid
    n = len(ask.get("ops") or [])
    return doc, f"ops {n} on a list of {len(items)}"


def digest(seat: str) -> list[str]:
    """Lines for the start of the seat's run: the newest notes the pad
    filed, newest first, and the checklists."""
    from xlii import scribe_lists

    folder = inbox_dir(seat)
    entries: list[tuple[str, str]] = []
    try:
        files = sorted(folder.glob("*.md"), reverse=True)
    except OSError:
        files = []
    for path in files:
        try:
            blocks = path.read_text(encoding="utf-8").split("\n## ")
        except OSError:
            continue
        for block in reversed(blocks):
            head, _, rest = block.lstrip("# ").partition("\n")
            text = " ".join(rest.split())
            if head.strip() and text:
                entries.append((head.strip(), text[:DIGEST_CHARS] + ("…" if len(text) > DIGEST_CHARS else "")))
            if len(entries) >= DIGEST_NOTES:
                break
        if len(entries) >= DIGEST_NOTES:
            break
    lines = []
    if entries:
        lines.append("notes from the owner's phone, newest first (inbox/<year>-<month>.md holds every one):")
        lines += [f"- {head} — {text}" for head, text in entries]
    return lines + scribe_lists.digest(seat)
