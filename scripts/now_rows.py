#!/usr/bin/env python3
"""The **Now** register: one file per track under ``proposals/now/``.

Each file is ``<YYYY-MM-DD>-<slug>.md`` and holds a one-row markdown table
(the header, its separator, one row starting ``| **<track>**``), so GitHub
renders it alone. A new track adds its own file; nothing edits a shared
table, so pull requests that land side by side never conflict on the
register (2026-10-18: every PR's row in ``proposals/README.md`` conflicted
with the next one's).

    python scripts/now_rows.py              # the whole table, newest first
    python scripts/now_rows.py --grep film  # rows naming a word
    python scripts/now_rows.py --check      # every file well formed (check_docs runs it)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADER = "| Track | Status | Where |\n|-------|--------|--------|"
NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*\.md$")


def now_dir(root: Path = ROOT) -> Path:
    return root / "proposals" / "now"


def rows(root: Path = ROOT) -> list[tuple[str, str]]:
    """``(file name, row)`` for every track, newest first (by file name)."""
    out: list[tuple[str, str]] = []
    folder = now_dir(root)
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.md"), key=lambda p: p.name, reverse=True):
        row = next((ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("| **")), "")
        if row:
            out.append((path.name, row))
    return out


def table(picked: list[tuple[str, str]]) -> str:
    return HEADER + "\n" + "\n".join(row for _name, row in picked) if picked else ""


def matching(words: set[str], root: Path = ROOT, limit: int | None = None) -> list[tuple[str, str]]:
    """The rows whose text names one of *words* (whole lowercase words)."""
    words = {w.lower() for w in words}
    hit = [(n, r) for n, r in rows(root) if set(re.findall(r"[a-z0-9]+", r.lower())) & words]
    return hit[:limit] if limit is not None else hit


def problems(root: Path = ROOT) -> list[str]:
    """Why a file under ``proposals/now/`` is not a register entry ('' list when all are)."""
    out: list[str] = []
    folder = now_dir(root)
    if not folder.is_dir():
        return [f"{folder.relative_to(root)}: missing"]
    for path in sorted(folder.iterdir()):
        rel = path.relative_to(root).as_posix()
        if not NAME.match(path.name):
            out.append(f"{rel}: not named <YYYY-MM-DD>-<slug>.md (lowercase letters, digits, -)")
            continue
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if "\n".join(lines[:2]) != HEADER:
            out.append(f"{rel}: must start with the table header\n{HEADER}")
        body = lines[2:]
        if len(body) != 1 or not body[0].startswith("| **"):
            out.append(f"{rel}: must hold exactly one row, starting '| **<track>**'")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--grep", action="append", default=[], help="only rows naming this word (repeatable)")
    ap.add_argument("--check", action="store_true", help="every file well formed; exit 1 naming any that is not")
    ap.add_argument("--root", type=Path, default=ROOT)
    a = ap.parse_args(argv)
    if not (a.root / "proposals").is_dir():
        print("now_rows: no proposals/ here — a public snapshot; the register is lab-only")
        return 0
    if a.check:
        bad = problems(a.root)
        for line in bad:
            print(line, file=sys.stderr)
        if not bad:
            print(f"now_rows: {len(rows(a.root))} tracks, all well formed")
        return 1 if bad else 0
    picked = matching(set(a.grep), a.root) if a.grep else rows(a.root)
    print(table(picked) or "no rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
