"""The shelf card's verbs (proposals/turner.md T0): a seat's own shelf of
manuals and programs, found by word and read by page.

A seat's shelf is ``~/.xlii/agents/<seat>/shelf/<shelf>/…``: folders the owner
fills — a control's manuals as PDFs, the owner's own macros and programs as
text. ``index`` reads what is new or changed into one SQLite file beside
them (a page of a PDF, forty lines of a program: one row each, full-text);
``find`` answers an ask's words with the pages that hold them; ``read``
gives the text of a few pages; ``shelves`` lists what is there. Every answer
names its file and its page or lines, so what a seat says about a machine can
be checked against the paper.

Only the seat's own shelf is read: the door hands the seat's name, and a
shelf is found under that seat's real area and nowhere else. A link is never
followed (it could bring any file in). Nothing on the shelf is ever written
or changed; the index is the one file this script makes, and it can be
deleted.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import stat
from pathlib import Path
from typing import Any, Iterator, Optional

from xlii.instrument_scripts import Parser, Refusal, play

SHELF_DIR = "shelf"
INDEX_NAME = ".shelf-index.sqlite"
PART_LINES = 40                  # a program is read forty lines to a part
FILES_MAX = 2000                 # files on one seat's shelf
PDF_PAGES_MAX = 5000             # pages of one PDF
TEXT_MAX = 4_000_000             # bytes of one program or text file
FIND_MAX = 12                    # hits one find answers
READ_PARTS_MAX = 6               # pages (or parts) one read answers
READ_CHARS_MAX = 24_000          # … and characters, under the door's own cap
SNIPPET_WORDS = 24
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,79}$")
_WORD = re.compile(r"[^\W_]+")


# --------------------------------------------------------------------------- #
#  whose shelf
# --------------------------------------------------------------------------- #

def shelf_root(seat: str, of: str = "") -> Path:
    """The shelf folder this call reads. A seat reads its own and no other's.
    The owner at the desk and the house have none of their own and say whose
    (``of``); a caller with no name is refused."""
    from xlii.project_paths import agent_home, seat_slug

    name, whose = seat_slug(str(seat or "")), seat_slug(str(of or ""))
    if not name or name == "unnamed":
        raise Refusal("a shelf is read by a named seat, or by the owner naming whose")
    if name in ("owner", "house"):
        if not whose or whose in ("owner", "house", "unnamed"):
            raise Refusal("say whose shelf: of=<seat>")
        return agent_home(whose) / SHELF_DIR
    if whose and whose != name:
        raise Refusal(f"{name} reads its own shelf, not {whose}'s")
    return agent_home(name) / SHELF_DIR


def _files(root: Path) -> Iterator[tuple[str, str, Path]]:
    """``(shelf, name, path)`` for every regular file on the shelf: a shelf
    is a folder directly under the root, a file anything below it. Links,
    dot-files and the index are passed over."""
    if not root.is_dir():
        return
    n = 0
    for shelf in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")):
        for dirpath, dirnames, filenames in os.walk(shelf, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                if fn.startswith(".") or p.is_symlink():
                    continue
                try:
                    if not stat.S_ISREG(p.lstat().st_mode):
                        continue
                except OSError:
                    continue
                n += 1
                if n > FILES_MAX:
                    raise Refusal(f"more than {FILES_MAX} files on the shelf")
                yield shelf.name, str(p.relative_to(shelf)), p


def _kind(path: Path) -> str:
    """``pdf``, ``text``, or ``""`` for a file the shelf cannot read (a
    picture, an archive, a program too large to be one)."""
    if path.suffix.lower() == ".pdf":
        return "pdf"
    try:
        if path.stat().st_size > TEXT_MAX:
            return ""
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return ""
    return "" if b"\x00" in head else "text"


# --------------------------------------------------------------------------- #
#  the index
# --------------------------------------------------------------------------- #

def _open(root: Path, *, write: bool = False) -> Optional[sqlite3.Connection]:
    path = root / INDEX_NAME
    if not write:
        if not path.is_file():
            return None
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS file(id INTEGER PRIMARY KEY, shelf TEXT NOT NULL, name TEXT NOT NULL,
                                        kind TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
                                        parts INTEGER NOT NULL, blank INTEGER NOT NULL, UNIQUE(shelf, name));
        CREATE TABLE IF NOT EXISTS part(id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, n INTEGER NOT NULL,
                                        text TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS part_of ON part(file_id, n);
        CREATE VIRTUAL TABLE IF NOT EXISTS part_fts USING fts5(text, content='part', content_rowid='id',
                                                              tokenize='unicode61 remove_diacritics 2');
    """)
    return db


def _pdf_parts(path: Path) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise Refusal("the PDF asks for a password")
    if len(reader.pages) > PDF_PAGES_MAX:
        raise Refusal(f"over {PDF_PAGES_MAX} pages")
    out = []
    for page in reader.pages:
        try:
            out.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 — one page that will not read is a blank page, not a lost manual
            out.append("")
    return out


def _text_parts(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return ["\n".join(lines[i:i + PART_LINES]) for i in range(0, len(lines), PART_LINES)] or [""]


def _drop(db: sqlite3.Connection, file_id: int) -> None:
    for pid, text in db.execute("SELECT id, text FROM part WHERE file_id = ?", (file_id,)).fetchall():
        db.execute("INSERT INTO part_fts(part_fts, rowid, text) VALUES ('delete', ?, ?)", (pid, text))
    db.execute("DELETE FROM part WHERE file_id = ?", (file_id,))
    db.execute("DELETE FROM file WHERE id = ?", (file_id,))


def _pending(root: Path, db: Optional[sqlite3.Connection]) -> tuple[list[tuple[str, str, Path, str]], list[int]]:
    """What ``index`` has to do: the files that are new or changed (with
    their kind), and the index rows whose file is gone."""
    known = {}
    if db is not None:
        known = {(s, n): (i, size, mt) for i, s, n, size, mt in
                 db.execute("SELECT id, shelf, name, size, mtime_ns FROM file")}
    todo, seen = [], set()
    for shelf, name, path in _files(root):
        kind = _kind(path)
        if not kind:
            continue
        seen.add((shelf, name))
        st = path.stat()
        row = known.get((shelf, name))
        if row is None or (row[1], row[2]) != (st.st_size, st.st_mtime_ns):
            todo.append((shelf, name, path, kind))
    gone = [row[0] for key, row in known.items() if key not in seen]
    return todo, gone


def index_verb(a: argparse.Namespace) -> str:
    """Read what is new or changed on the shelf into its index."""
    root = shelf_root(a.seat, a.of)
    if not root.is_dir():
        raise Refusal(f"no shelf yet: the owner fills {_show(root)}/<shelf>/ with manuals and programs")
    db = _open(root, write=True)
    assert db is not None
    try:
        todo, gone = _pending(root, db)
        lines, pages = [], 0
        for file_id in gone:
            _drop(db, file_id)
        for shelf, name, path, kind in todo:
            try:
                parts = _pdf_parts(path) if kind == "pdf" else _text_parts(path)
            except Refusal as e:
                lines.append(f"{shelf}/{name}: not read ({e})")
                continue
            except Exception as e:  # noqa: BLE001 — one file that will not read never stops the rest
                lines.append(f"{shelf}/{name}: not read ({type(e).__name__})")
                continue
            old = db.execute("SELECT id FROM file WHERE shelf = ? AND name = ?", (shelf, name)).fetchone()
            if old:
                _drop(db, old[0])
            st = path.stat()
            blank = sum(1 for t in parts if len(t.strip()) < 20)
            cur = db.execute("INSERT INTO file(shelf, name, kind, size, mtime_ns, parts, blank) VALUES (?,?,?,?,?,?,?)",
                             (shelf, name, kind, st.st_size, st.st_mtime_ns, len(parts), blank))
            for n, text in enumerate(parts, 1):
                pid = db.execute("INSERT INTO part(file_id, n, text) VALUES (?,?,?)", (cur.lastrowid, n, text)).lastrowid
                db.execute("INSERT INTO part_fts(rowid, text) VALUES (?,?)", (pid, text))
            db.commit()
            pages += len(parts)
            what = f"{len(parts)} pages" if kind == "pdf" else f"{len(parts)} parts of {PART_LINES} lines"
            scan = (f"; {blank} of them have no text (a scan needs OCR before it can be found)"
                    if kind == "pdf" and blank > len(parts) // 4 else "")
            lines.append(f"{shelf}/{name}: {what}{scan}")
        db.commit()
        total = db.execute("SELECT count(*), coalesce(sum(parts), 0) FROM file").fetchone()
    finally:
        db.close()
    head = (f"indexed {len(todo)} file{'s' if len(todo) != 1 else ''}" if todo else "nothing new to index")
    if gone:
        head += f", forgot {len(gone)} that left the shelf"
    return "\n".join([f"{head} — the shelf holds {total[0]} files, {total[1]} pages and parts", *lines])


# --------------------------------------------------------------------------- #
#  shelves, find, read
# --------------------------------------------------------------------------- #

def _show(path: Path) -> str:
    from xlii.project_paths import user_home

    try:
        return "~/" + str(path.relative_to(user_home()))
    except ValueError:
        return str(path)


def _where(kind: str, n: int) -> str:
    """How a part is cited: a PDF's page, a program's lines."""
    return f"p.{n}" if kind == "pdf" else f"l.{(n - 1) * PART_LINES + 1}-{n * PART_LINES}"


def shelves_verb(a: argparse.Namespace) -> str:
    """What is on the shelf, and what the index has not read yet."""
    root = shelf_root(a.seat, a.of)
    if not root.is_dir():
        return f"no shelf yet: the owner fills {_show(root)}/<shelf>/ with manuals and programs"
    db = _open(root)
    try:
        rows = {(s, n): (k, parts) for s, n, k, parts in
                db.execute("SELECT shelf, name, kind, parts FROM file")} if db is not None else {}
        todo, _gone = _pending(root, db)
    finally:
        if db is not None:
            db.close()
    waiting = {(s, n) for s, n, _p, _k in todo}
    lines, shelves = [], set()
    for shelf, name, path in _files(root):
        shelves.add(shelf)
        if (shelf, name) in waiting:
            lines.append(f"{shelf}/{name}: not indexed yet")
        elif (shelf, name) in rows:
            kind, parts = rows[(shelf, name)]
            lines.append(f"{shelf}/{name}: {parts} {'pages' if kind == 'pdf' else 'parts'}")
        else:
            lines.append(f"{shelf}/{name}: not a manual or a program the shelf can read")
    empty = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in shelves)
    lines += [f"{name}/: empty" for name in empty]
    if not lines:
        return f"the shelf is empty: the owner fills {_show(root)}/<shelf>/ with manuals and programs"
    head = f"{len(lines) - len(empty)} files on {len(shelves) + len(empty)} shelves"
    if waiting:
        head += f"; {len(waiting)} not indexed yet — run index before find"
    return "\n".join([head, *lines])


def _match(words: str) -> str:
    """The full-text query: the ask's words, each of them wanted, never its
    punctuation (a quote, a star or a colon is not query syntax here)."""
    found = _WORD.findall(str(words or "").casefold())
    return " AND ".join(f'"{w}"' for w in found[:12])


def _snippet(text: str, wanted: list[str]) -> str:
    flat = text.split()
    low = [w.casefold() for w in flat]
    at = next((i for i, w in enumerate(low) if any(x in w for x in wanted)), 0)
    lo = max(0, at - SNIPPET_WORDS // 3)
    cut = flat[lo:lo + SNIPPET_WORDS]
    return ("… " if lo else "") + " ".join(cut) + (" …" if lo + SNIPPET_WORDS < len(flat) else "")


def find_verb(a: argparse.Namespace) -> str:
    """The pages and parts that hold every word asked, best first."""
    root = shelf_root(a.seat, a.of)
    match = _match(a.words)
    if not match:
        raise Refusal("say what to look for: a code, a cycle's name, a word or two")
    db = _open(root)
    if db is None:
        raise Refusal("the shelf has no index yet — run index first")
    try:
        sql = ("SELECT f.shelf, f.name, f.kind, p.n, p.text FROM part_fts JOIN part p ON p.id = part_fts.rowid "
               "JOIN file f ON f.id = p.file_id WHERE part_fts MATCH ?")
        args: list[Any] = [match]
        if a.shelf:
            sql += " AND f.shelf = ?"
            args.append(a.shelf)
        rows = db.execute(sql + " ORDER BY bm25(part_fts) LIMIT ?", [*args, FIND_MAX + 1]).fetchall()
        todo, _gone = _pending(root, db)
    finally:
        db.close()
    wanted = _WORD.findall(a.words.casefold())
    note = f" ({len(todo)} files on the shelf are not indexed yet — run index)" if todo else ""
    if not rows:
        return f"nothing on the shelf holds all of: {' '.join(wanted)}{note}"
    more = len(rows) > FIND_MAX
    lines = [f"{shelf}/{name} {_where(kind, n)} — {_snippet(text, wanted)}" for shelf, name, kind, n, text in rows[:FIND_MAX]]
    head = (f"{len(lines)} places hold all of: {' '.join(wanted)}" + (" (the best of more; add a word to narrow)" if more else "")
            + f"{note} — read gives a page whole; cite what you use as file p.N")
    return "\n".join([head, *lines])


def _span(raw: str) -> tuple[int, int]:
    """``12`` or ``12-15`` as a first and a last page (1-based)."""
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", str(raw or ""))
    if not m:
        raise Refusal("pages is one number or a range like 381-383")
    first, last = int(m.group(1)), int(m.group(2) or m.group(1))
    if first < 1 or last < first:
        raise Refusal("pages is one number or a range like 381-383")
    return first, min(last, first + READ_PARTS_MAX - 1)


def read_verb(a: argparse.Namespace) -> str:
    """The text of a few pages of one file, each under its own heading."""
    root = shelf_root(a.seat, a.of)
    if not _NAME.match(a.shelf or ""):
        raise Refusal("name the shelf the file is on (shelves lists them)")
    first, last = _span(a.pages)
    db = _open(root)
    if db is None:
        raise Refusal("the shelf has no index yet — run index first")
    try:
        row = db.execute("SELECT id, kind, parts FROM file WHERE shelf = ? AND name = ?", (a.shelf, a.file)).fetchone()
        if row is None:
            raise Refusal(f"no such file on the shelf: {a.shelf}/{a.file} (shelves lists them; a new one needs index)")
        file_id, kind, parts = row
        if first > parts:
            raise Refusal(f"{a.shelf}/{a.file} has {parts} {'pages' if kind == 'pdf' else 'parts'}")
        got = db.execute("SELECT n, text FROM part WHERE file_id = ? AND n BETWEEN ? AND ? ORDER BY n",
                         (file_id, first, last)).fetchall()
    finally:
        db.close()
    out, used = [], 0
    for n, text in got:
        body = text.strip() or "(no text on this page: a picture, or a scan)"
        if used + len(body) > READ_CHARS_MAX and out:
            out.append(f"--- stopped before {_where(kind, n)}: ask for it by itself ---")
            break
        out.append(f"--- {a.shelf}/{a.file} {_where(kind, n)} ---\n{body[:READ_CHARS_MAX]}")
        used += len(body)
    return "\n\n".join(out)


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.shelf",
               description="A seat's own shelf of manuals and programs: index, shelves, find, read.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    def verb(name: str, fn: Any, help_: str) -> Any:
        s = sub.add_parser(name, help=help_)
        s.add_argument("--seat", required=True)            # the door's ${XLII_SEAT}: never assumed
        s.add_argument("--desk", default="")
        s.add_argument("--of", default="")                  # whose shelf, when the owner or the house asks
        s.set_defaults(verb_fn=fn)
        return s

    verb("index", index_verb, "read what is new or changed on the shelf into its index")
    verb("shelves", shelves_verb, "what is on the shelf")
    f = verb("find", find_verb, "the pages that hold every word asked")
    f.add_argument("--shelf", default="")
    f.add_argument("words")
    r = verb("read", read_verb, "the text of a few pages of one file")
    r.add_argument("--pages", default="1")
    r.add_argument("shelf")
    r.add_argument("file")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    import sys

    sys.exit(main())
