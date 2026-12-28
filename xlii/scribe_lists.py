"""Scribe's checklists (proposals/widget-wire.md W4; owner 2026-12-13:
"scribe should have a checklist, for grocieries and stuff like that. lists are
right up scribes alley").

A list is a plain file in the scribe seat's own desk,
``lists/<name>.md``, one item a line::

    # groceries

    - [ ] milk
    - [x] eggs

so the seat can read and change it in a turn ("put eggs on the grocery
list") and the owner can read it with no phone. The scribe pad asks for the
lists and sends what the owner did as small operations (add, check, uncheck,
remove, clear the done ones); :func:`apply_ops` changes the file and answers
the list as it now stands, which is what the page shows.

An item is known by its text (case and spacing aside): the same text is the
same item. So every operation can be sent twice and changes nothing the
second time, and what the owner checked off with no signal can be sent when
he is back in range. Lists are one owner's for now; an item's identity and
the operations are what a second phone would need.
"""

from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path
from typing import Any

LISTS = "lists"
LISTS_MAX = 50
ITEMS_MAX = 300
OPS_MAX = 200
TEXT_MAX = 200
NAME_MAX = 40
_LOCK = threading.Lock()
_ITEM = re.compile(r"^\s*[-*]\s+\[( |x|X)\]\s+(.*\S)\s*$")
_SLUG = re.compile(r"[^a-z0-9]+")


def lists_dir(seat: str) -> Path:
    """The seat's lists: ``~/.xlii/agents/<seat>/desk/lists/``."""
    from xlii.project_paths import agent_home

    return agent_home(seat) / "desk" / LISTS


def slug(name: Any) -> str:
    """A list's file name: letters, digits and hyphens of what it is called."""
    text = " ".join(str(name).split()) if isinstance(name, str) else ""
    return _SLUG.sub("-", text.casefold()).strip("-")[:NAME_MAX]


def _clean(text: Any) -> str:
    return " ".join(str(text).split())[:TEXT_MAX] if isinstance(text, str) else ""


def item_id(text: str) -> str:
    """What makes two items the same item: their text, case and spacing aside."""
    return hashlib.sha1(" ".join(text.casefold().split()).encode("utf-8")).hexdigest()[:10]


def _rows(path: Path) -> list[Any]:
    """The file as rows: ``[done, text]`` for an item, the line itself for
    anything else (its title, a note the seat wrote)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows: list[Any] = []
    for line in lines:
        m = _ITEM.match(line)
        rows.append([m.group(1) != " ", _clean(m.group(2))] if m else line)
    return rows


def _items(rows: list[Any]) -> list[dict[str, Any]]:
    seen, out = set(), []
    for r in rows:
        if isinstance(r, list) and r[1]:
            iid = item_id(r[1])
            if iid not in seen:
                seen.add(iid)
                out.append({"id": iid, "text": r[1], "done": bool(r[0])})
    return out


def _write(path: Path, rows: list[Any]) -> None:
    from xlii.atomicio import write_text_atomic

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    text = "\n".join(f"- [{'x' if r[0] else ' '}] {r[1]}" if isinstance(r, list) else r for r in rows)
    write_text_atomic(path, text.rstrip("\n") + "\n")


def names(seat: str) -> list[dict[str, Any]]:
    """Every list by name with how many items are open and done."""
    folder = lists_dir(seat)
    out = []
    try:
        files = sorted(p for p in folder.glob("*.md") if p.is_file() and not p.is_symlink())
    except OSError:
        return out
    for path in files[:LISTS_MAX]:
        items = _items(_rows(path))
        out.append({"name": path.stem, "open": sum(1 for i in items if not i["done"]),
                    "done": sum(1 for i in items if i["done"])})
    return out


def read_list(seat: str, name: Any) -> list[dict[str, Any]] | None:
    """A list's items in the file's order, or None when there is no such list."""
    key = slug(name)
    path = lists_dir(seat) / f"{key}.md"
    if not key or not path.is_file() or path.is_symlink():
        return None
    return _items(_rows(path))


def apply_ops(seat: str, name: Any, ops: Any) -> tuple[list[dict[str, Any]] | None, str]:
    """Do *ops* to a list and answer ``(its items now, "")``, or ``(None,
    why not)``. ``add`` makes the list when it is not there. Each operation
    is safe to send twice."""
    key = slug(name)
    if not key:
        return None, "A list needs a name."
    if not isinstance(ops, list) or len(ops) > OPS_MAX:
        return None, f"At most {OPS_MAX} changes at a time."
    path = lists_dir(seat) / f"{key}.md"
    with _LOCK:
        if path.is_symlink():
            return None, "That list cannot be changed."
        rows = _rows(path)
        fresh = not path.is_file()
        if fresh:
            if len(names(seat)) >= LISTS_MAX:
                return None, f"{LISTS_MAX} lists are kept already."
            rows = [f"# {_clean(name) or key}", ""]
        changed = False
        for op in ops:
            if not isinstance(op, dict):
                continue
            what = op.get("op")
            if what == "add":
                text = _clean(op.get("text"))
                if not text:
                    continue
                iid = item_id(text)
                if any(isinstance(r, list) and item_id(r[1]) == iid for r in rows):
                    continue
                if sum(1 for r in rows if isinstance(r, list)) >= ITEMS_MAX:
                    return None, f"A list holds at most {ITEMS_MAX} items."
                rows.append([False, text])
                changed = True
            elif what in ("check", "uncheck"):
                for r in rows:
                    if isinstance(r, list) and item_id(r[1]) == op.get("id") and r[0] != (what == "check"):
                        r[0] = what == "check"
                        changed = True
            elif what == "remove":
                kept = [r for r in rows if not (isinstance(r, list) and item_id(r[1]) == op.get("id"))]
                changed = changed or len(kept) != len(rows)
                rows = kept
            elif what == "clear_done":
                kept = [r for r in rows if not (isinstance(r, list) and r[0])]
                changed = changed or len(kept) != len(rows)
                rows = kept
        if fresh and not any(isinstance(r, list) for r in rows):
            return None, "No list by that name; adding an item makes one."
        if changed or fresh:
            _write(path, rows)
        return _items(rows), ""


def digest(seat: str) -> list[str]:
    """A line for the start of the seat's run: the lists and what is open on each."""
    rows = [r for r in names(seat) if r["open"] or r["done"]]
    if not rows:
        return []
    return ["checklists (lists/<name>.md, one `- [ ] item` a line; the owner checks them off on his phone): "
            + ", ".join(f"{r['name']} {r['open']} open" + (f", {r['done']} done" if r["done"] else "") for r in rows)]
