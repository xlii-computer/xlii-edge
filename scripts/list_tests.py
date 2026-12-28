#!/usr/bin/env python3
"""List every test as a sentence with its source line and automatic marks (test-provenance T0).

A test written by the same mind as the code pins what that mind understood. This
lister is the free first pass of ``proposals/test-provenance.md``: one line per
test — ``file:line``, the sentence its name makes, the source line if it carries
one, and the marks below. It edits nothing and always exits 0; the ratchet that
refuses an unsourced new test is T1's.

The source line is the first line of the test's docstring, or a ``# source:``
comment directly above the ``def`` (decorators and comment lines in between
count as directly above; a blank line ends the search), in one of the forms::

    source: owner 2026-10-08 "there will be no home brain"
    source: live <what was recorded, when>
    source: spec <document>
    source: invariant <sentence>
    source: property <sentence>
    source: shape

``disputed: <four words>`` on the next docstring line, or as a ``# disputed:``
comment, is carried beside it.

Marks are mechanical; the foreign-eyes pass (T2) refines them:

``asserts-source-text``
    the test reads the repo's own source (``read_text`` / ``read_bytes`` on a
    path anchored at the repo, or ``inspect.getsource``) and asserts over it.
``exact-string``
    an ``==`` against a string literal of 60+ characters, or ``splitlines()``
    compared to a list.
``fake-mirror``
    a ``monkeypatch.setattr`` / ``patch`` / ``patch.object`` whose target is a
    kernel module, named ``xlii.…`` or through an import alias of the test
    module.
``xai-wire``
    the test names an xAI wire shape (``x-grok-conv-id``, ``stream_options``,
    ``prompt_tokens_details``, a ``grok-`` model id, ``api.x.ai``).
``no-source``
    no source line.

``--new BASE`` lists only the tests this tree adds since git *BASE* (by file
and name): the **Tests** list a PR body carries. ``--root`` may name one file.

Usage::

    python scripts/list_tests.py [--root tests|FILE] [--new BASE] [--summary]
                                 [--by-area] [--mark MARK ...] [--json]
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

MARKS = ("asserts-source-text", "exact-string", "fake-mirror", "xai-wire", "no-source")

# A read of the repo's own files, as opposed to a file the test or the code just
# wrote under a tmp dir: the path is anchored at the repo in one of these spellings.
_REPO_ANCHORS = (
    "REPO_ROOT", "REPO /", "ROOT /", "ASSETS", "SCRIPT", "Path(__file__)", "xlii.__file__",
    '"xlii/', "'xlii/", '"docs/', "'docs/", '"proposals/', "'proposals/", '"scripts/', "'scripts/",
)
_XAI_WIRE = re.compile(r"x-grok-conv-id|stream_options|prompt_tokens_details|grok-\d|api\.x\.ai")
_EXACT_STRING_MIN = 60
_PATCH_CALLS = ("patch", "patch.object", "mock.patch", "mock.patch.object")


@dataclass
class TestRow:
    file: str
    line: int
    name: str
    sentence: str
    source: str = ""
    disputed: str = ""
    marks: list[str] = field(default_factory=list)

    @property
    def area(self) -> str:
        stem = Path(self.file).stem
        return stem[len("test_"):].split("_")[0] if stem.startswith("test_") else stem


# --------------------------------------------------------------------------- #
#  reading one file
# --------------------------------------------------------------------------- #

def _kernel_aliases(tree: ast.Module) -> set[str]:
    """Names the test module binds to kernel modules or members (``xlii…``)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "xlii" or alias.name.startswith("xlii."):
                    names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "xlii" or mod.startswith("xlii."):
                for alias in node.names:
                    names.add(alias.asname or alias.name)
    return names


def _call_name(func: ast.expr) -> str:
    parts: list[str] = []
    node = func
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _root_name(node: ast.expr) -> str:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _targets_kernel(target: ast.expr, aliases: set[str]) -> bool:
    if isinstance(target, ast.Constant) and isinstance(target.value, str):
        return target.value == "xlii" or target.value.startswith("xlii.")
    return _root_name(target) in aliases


def _source_from_comments(lines: list[str], def_lineno: int) -> tuple[str, str]:
    """``# source:`` / ``# disputed:`` directly above the def (decorators and
    other comments may sit between; a blank or code line ends the search)."""
    source = disputed = ""
    idx = def_lineno - 2
    while idx >= 0:
        stripped = lines[idx].strip()
        if stripped.startswith("@"):
            idx -= 1
            continue
        if not stripped.startswith("#"):
            break
        body = stripped.lstrip("#").strip()
        low = body.lower()
        if low.startswith("source:") and not source:
            source = body[len("source:"):].strip()
        elif low.startswith("disputed:") and not disputed:
            disputed = body[len("disputed:"):].strip()
        idx -= 1
    return source, disputed


def _source_from_docstring(node: ast.AST) -> tuple[str, str]:
    doc = ast.get_docstring(node) or ""
    if not doc:
        return "", ""
    doc_lines = [ln.strip() for ln in doc.splitlines()]
    source = disputed = ""
    if doc_lines and doc_lines[0].lower().startswith("source:"):
        source = doc_lines[0][len("source:"):].strip()
        for ln in doc_lines[1:3]:
            if ln.lower().startswith("disputed:"):
                disputed = ln[len("disputed:"):].strip()
    return source, disputed


def _marks_for(node: ast.AST, segment: str, aliases: set[str]) -> list[str]:
    marks: list[str] = []
    has_assert = any(isinstance(c, ast.Assert) for c in ast.walk(node))
    reads_repo = "getsource(" in segment or (
        ("read_text(" in segment or "read_bytes(" in segment)
        and any(anchor in segment for anchor in _REPO_ANCHORS)
    )
    if has_assert and reads_repo:
        marks.append("asserts-source-text")

    exact = False
    fake = False
    for child in ast.walk(node):
        if isinstance(child, ast.Compare) and any(isinstance(op, (ast.Eq, ast.NotEq)) for op in child.ops):
            sides = [child.left, *child.comparators]
            if any(isinstance(s, ast.Constant) and isinstance(s.value, str) and len(s.value) >= _EXACT_STRING_MIN
                   for s in sides):
                exact = True
            if (any(isinstance(s, ast.Call) and isinstance(s.func, ast.Attribute) and s.func.attr == "splitlines"
                    for s in sides)
                    and any(isinstance(s, ast.List) for s in sides)):
                exact = True
        elif isinstance(child, ast.Call) and child.args:
            name = _call_name(child.func)
            if name.endswith("monkeypatch.setattr") or name in _PATCH_CALLS or name.endswith(".patch") \
                    or name.endswith(".patch.object"):
                if _targets_kernel(child.args[0], aliases):
                    fake = True
    if exact:
        marks.append("exact-string")
    if fake:
        marks.append("fake-mirror")
    if _XAI_WIRE.search(segment):
        marks.append("xai-wire")
    return marks


_BLOCKS = ("body", "orelse", "finalbody", "handlers", "cases")


def _function_defs(tree: ast.AST):
    """Every function definition in *tree*, at any depth. A def is always a
    statement, so this walks statement blocks only, never the expressions
    inside them — the same functions :func:`ast.walk` finds, at a fraction
    of the nodes."""
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node
        for block in _BLOCKS:
            stack.extend(getattr(node, block, ()) or ())


def rows_from_text(text: str, rel_file: str, *, marks: bool = True) -> list[TestRow]:
    """Every ``test_*`` function or method in *text*, labelled *rel_file*.
    ``marks=False`` computes only ``no-source`` (the ratchet's question),
    skipping the walk of every test body."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    lines = text.splitlines()
    aliases = _kernel_aliases(tree)
    rows: list[TestRow] = []
    for node in _function_defs(tree):
        if not node.name.startswith("test_"):
            continue
        end = node.end_lineno or node.lineno
        segment = "\n".join(lines[node.lineno - 1:end])
        source, disputed = _source_from_docstring(node)
        if not source:
            source, disputed_c = _source_from_comments(lines, node.lineno)
            disputed = disputed or disputed_c
        found = _marks_for(node, segment, aliases) if marks else []
        if not source:
            found.append("no-source")
        rows.append(TestRow(
            file=rel_file, line=node.lineno, name=node.name,
            sentence=node.name[len("test_"):].replace("_", " ").strip(),
            source=source, disputed=disputed, marks=found,
        ))
    rows.sort(key=lambda r: r.line)
    return rows


def read_file(path: Path, *, root: Path, marks: bool = True) -> list[TestRow]:
    """Every ``test_*`` function or method in *path*, labelled relative to *root*'s parent."""
    text = path.read_text(encoding="utf-8", errors="replace")
    rel = path.relative_to(root.parent) if root in path.parents or path.parent == root else path
    return rows_from_text(text, str(rel).replace("\\", "/"), marks=marks)


def scan(root: Path, *, marks: bool = True) -> list[TestRow]:
    """All rows under *root* (``test_*.py``, recursive), file order then line order."""
    root = Path(root)
    if root.is_file():
        return read_file(root, root=root.parent, marks=marks)
    rows: list[TestRow] = []
    for path in sorted(root.rglob("test_*.py")):
        rows.extend(read_file(path, root=root, marks=marks))
    return rows


def new_tests(root: Path, base: str) -> list[TestRow]:
    """Tests under *root* now and absent at git *base*, by file and name.

    Compares *base* to the working tree (uncommitted and untracked test files
    count), so it answers "what does this tree add". Raises
    ``subprocess.CalledProcessError`` / ``FileNotFoundError`` outside a checkout.
    """
    import subprocess

    root = Path(root).resolve()
    top = Path(subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True,
                              text=True, check=True).stdout.strip()).resolve()
    rel_root = root.relative_to(top).as_posix()

    def git(*args: str) -> str:
        # from the toplevel: pathspecs and `ls-files` output are then top-relative, like `diff --name-only`
        return subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True, check=True).stdout

    changed = set(git("diff", "--name-only", "--diff-filter=AMR", base, "--", rel_root).split())
    changed |= set(git("ls-files", "-o", "--exclude-standard", "--", rel_root).split())
    out: list[TestRow] = []
    for rel in sorted(changed):
        path = top / rel
        if not (path.name.startswith("test_") and path.suffix == ".py" and path.is_file()):
            continue
        now = rows_from_text(path.read_text(encoding="utf-8", errors="replace"), rel)
        try:
            before_text = git("show", f"{base}:{rel}")
        except subprocess.CalledProcessError:
            before_text = ""
        before = {r.name for r in rows_from_text(before_text, rel)}
        out.extend(r for r in now if r.name not in before)
    return out


# --------------------------------------------------------------------------- #
#  rendering
# --------------------------------------------------------------------------- #

def summarize(rows: list[TestRow]) -> dict[str, int]:
    out = {"files": len({r.file for r in rows}), "tests": len(rows),
           "with-source": sum(1 for r in rows if r.source)}
    for mark in MARKS:
        out[mark] = sum(1 for r in rows if mark in r.marks)
    return out


def render_line(row: TestRow) -> str:
    marks = ",".join(m for m in row.marks) or "-"
    line = f"{row.file}:{row.line}  [{marks}]  {row.sentence}"
    if row.source:
        line += f"  ← source: {row.source}"
    if row.disputed:
        line += f"  ← disputed: {row.disputed}"
    return line


def render_summary(rows: list[TestRow]) -> str:
    s = summarize(rows)
    head = (f"files {s['files']} · tests {s['tests']} · with source {s['with-source']} · "
            f"no-source {s['no-source']}")
    body = "\n".join(f"{s[m]:6d}  {m}" for m in MARKS if m != "no-source")
    return head + "\n" + body


def render_area_table(rows: list[TestRow]) -> str:
    areas: dict[str, list[TestRow]] = {}
    for r in rows:
        areas.setdefault(r.area, []).append(r)
    cols = ["tests", "with-source", *MARKS]
    width = max((len(a) for a in areas), default=4)
    out = [f"{'area':<{width}}  " + "  ".join(f"{c:>{len(c)}}" for c in cols)]
    for area in sorted(areas):
        s = summarize(areas[area])
        out.append(f"{area:<{width}}  " + "  ".join(f"{s[c]:>{len(c)}d}" for c in cols))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="list every test as a sentence with its source and marks")
    ap.add_argument("--root", default=str(REPO_ROOT / "tests"), help="tests directory or one file (default: tests/)")
    ap.add_argument("--new", metavar="BASE", help="only the tests added since git BASE, e.g. --new origin/main")
    ap.add_argument("--summary", action="store_true", help="counts only")
    ap.add_argument("--by-area", action="store_true", help="group by area (the word after test_ in the file name)")
    ap.add_argument("--mark", action="append", default=[], choices=MARKS, help="only tests carrying this mark")
    ap.add_argument("--json", action="store_true", help="rows as JSON")
    args = ap.parse_args(argv)

    if args.new:
        try:
            rows = new_tests(Path(args.root), args.new)
        except (OSError, Exception) as exc:  # noqa: BLE001 — not a checkout, or git missing: say so, list nothing
            print(f"list_tests: --new needs a git checkout ({exc.__class__.__name__})", file=sys.stderr)
            rows = []
    else:
        rows = scan(Path(args.root))
    if args.mark:
        rows = [r for r in rows if all(m in r.marks for m in args.mark)]

    if args.json:
        print(json.dumps([asdict(r) | {"area": r.area} for r in rows], indent=1))
        return 0
    if args.summary:
        print(render_area_table(rows) if args.by_area else render_summary(rows))
        return 0
    if args.by_area:
        current = None
        for r in rows:
            if r.area != current:
                current = r.area
                print(f"== {current} ==")
            print(render_line(r))
        return 0
    for r in rows:
        print(render_line(r))
    return 0


if __name__ == "__main__":
    try:
        rc = main()
        sys.stdout.flush()
        sys.exit(rc)
    except BrokenPipeError:  # `| head` closed the pipe: leave quietly, as the docs recipe does
        import os

        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
