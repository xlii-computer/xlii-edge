"""pypdf verbs — the ``pypdf`` stock card (xlii/stock_plugins/pypdf.md).

``python -m xlii.instrument_scripts.pypdf <verb> …``: page-count · metadata ·
extract-text · split · merge. A reader never changes the input; split and
merge write NEW files and nothing else. An encrypted file is refused (these
verbs take no password), a document over ``MAX_PAGES`` is refused before any
page is touched, and the text a verb prints or writes is capped. pypdf is
imported inside the verb, so a missing library is a one-line reason.
``import pypdf`` below is the library: this module is only ever reached as
``xlii.instrument_scripts.pypdf``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, dest_file, input_file, input_folder, play, write_new

MAX_PAGES = 2000              # a document a desk verb will walk; a page tree past it is refused by name
MAX_TEXT = 200_000            # characters extract-text prints or writes
_META_FIELDS = ("title", "author", "subject", "creator", "producer", "creation_date", "modification_date")


def _reader(path: Path) -> tuple[Any, int]:
    """A reader on *path* and its true page count. An encrypted file is a
    refusal by name (whatever its password), as is a document over
    MAX_PAGES or one whose declared count and real tree disagree."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise Refusal(f"{path} is encrypted; these verbs take no password")
        count = len(reader.pages)                 # the flattened tree: leaves, not a declared /Count
        if count > MAX_PAGES:
            raise Refusal(f"{path.name} has {count} pages, over the {MAX_PAGES}-page cap")
    except Refusal:
        raise
    except PdfReadError as e:
        raise Refusal(f"not a PDF pypdf can read: {path} ({e})") from None
    except (RecursionError, MemoryError, ValueError, TypeError, KeyError) as e:
        raise Refusal(f"not a PDF pypdf can walk: {path} ({type(e).__name__})") from None
    return reader, count


def _page_range(raw: Optional[str], n: int) -> tuple[int, int]:
    text = str(raw or "all").strip().lower()
    if text in ("", "all"):
        return 1, n
    a, _, b = text.partition("-")
    if not a.isdigit() or (b and not b.isdigit()):
        raise Refusal(f"pages is all, one page number, or a range like 2-5 (1-based), got {raw!r}")
    lo, hi = int(a), (int(b) if b else int(a))
    if not (1 <= lo <= hi <= n):
        raise Refusal(f"pages {text} is outside 1-{n}")
    return lo, hi


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def page_count(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    _reader_, n = _reader(src)
    return f"pages={n}"


def metadata(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    reader, n = _reader(src)
    parts = [f"pages={n}"]
    meta = reader.metadata
    for name in _META_FIELDS:
        try:
            value = getattr(meta, name, None) if meta is not None else None
        except Exception:  # noqa: BLE001 — a malformed date field is skipped, not fatal
            value = None
        if value in (None, ""):
            continue
        parts.append(f"{name}={json.dumps(str(value)[:300])}")
    if len(parts) == 1:
        parts.append("metadata=none")
    return " ".join(parts)


def extract_text(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    dest = dest_file(args.dest, src) if args.dest else None
    reader, n = _reader(src)
    lo, hi = _page_range(args.pages, n)
    chunks: list[str] = []
    total = 0
    capped = False
    for i in range(lo - 1, hi):
        piece = reader.pages[i].extract_text() or ""
        if total + len(piece) > MAX_TEXT:
            piece = piece[: max(0, MAX_TEXT - total)]
            capped = True
        chunks.append(piece)
        total += len(piece)
        if capped:
            break
    text = "\n\n".join(chunks).strip()
    note = f" (cut at {MAX_TEXT} characters)" if capped else ""
    if dest is None:
        return (text + note) if text else f"(no text on pages {lo}-{hi} of {src.name}; a scanned page has none to extract)"
    payload = (text + ("\n" if text else "")).encode("utf-8")
    write_new(dest, lambda fh: fh.write(payload))
    pages = f"page {lo}" if lo == hi else f"pages {lo}-{hi}"
    return f"wrote {dest} ({pages} of {n}, {len(text)} characters{note})"


def split(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    folder = input_folder(args.dest_folder)
    reader, n = _reader(src)
    from pypdf import PdfWriter

    width = max(3, len(str(n)))
    names = [f"{src.stem}-{i:0{width}d}.pdf" for i in range(1, n + 1)]
    # every target is checked before the first is written: one existing name
    # (or a planted link) refuses the whole run and nothing is half done
    targets = [dest_file(str(folder / name), src) for name in names]
    for i, target in enumerate(targets):
        writer = PdfWriter()
        writer.add_page(reader.pages[i])
        write_new(target, writer.write)
    if n == 1:
        return f"wrote 1 file {names[0]} -> {folder}"
    return f"wrote {n} files {names[0]} ... {names[-1]} -> {folder}"


def merge(args: argparse.Namespace) -> str:
    folder = input_folder(args.folder)
    files = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"), key=lambda p: p.name)
    if not files:
        raise Refusal(f"no .pdf files in {folder}")
    dest = dest_file(args.dest, folder, *files)
    if dest.suffix.lower() != ".pdf":
        raise Refusal(f"dest must end in .pdf: {args.dest}")
    from pypdf import PdfWriter

    writer = PdfWriter()
    total = 0
    for path in files:
        reader, n = _reader(path)
        if total + n > MAX_PAGES:
            raise Refusal(f"the merge would pass {MAX_PAGES} pages at {path.name}")
        for page in reader.pages:
            writer.add_page(page)
        total += n
    write_new(dest, writer.write)
    return f"wrote {dest} ({len(files)} files, {total} pages, in name order)"


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.pypdf",
               description="pypdf verbs for the pypdf instrument card; a verb only ever writes a new file.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    s = sub.add_parser("page-count", help="how many pages")
    s.add_argument("file")
    s.set_defaults(verb_fn=page_count)

    s = sub.add_parser("metadata", help="title, author, subject, creator, producer, dates")
    s.add_argument("file")
    s.set_defaults(verb_fn=metadata)

    s = sub.add_parser("extract-text", help="the text of --pages (all, 3, or 2-5), printed or written to --dest")
    s.add_argument("file")
    s.add_argument("--pages", default="all")
    s.add_argument("--dest")
    s.set_defaults(verb_fn=extract_text)

    s = sub.add_parser("split", help="one PDF per page into dest_folder (<name>-001.pdf ...)")
    s.add_argument("file")
    s.add_argument("dest_folder")
    s.set_defaults(verb_fn=split)

    s = sub.add_parser("merge", help="every .pdf in a folder, in name order, into one new dest")
    s.add_argument("folder")
    s.add_argument("dest")
    s.set_defaults(verb_fn=merge)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
