"""A change that rides a buglog report (owner, 2026-11-02: "maybe an issue is
better than a PR?").

xlii-reports holds no source, so a pull request there has nothing to merge
into; the maintainers port every change into the lab and run the gate there.
A change goes along with its report instead, as one more section of the issue
``/buglog file <id> --with <path>…`` pre-fills: a unified diff per file,
redacted like the rest of the export.

What each path is measured against:

- a card, task, role, persona or skill in user space (``…/plugins/x.md``,
  ``…/tasks/x.toml``, ``…/roles/x.md``, ``…/personas/x.md``,
  ``…/skills/<name>/SKILL.md``): the stock copy of the same name it shadows,
  diffed; with no stock copy, the whole file, as new, with the folder it would
  ship in;
- a file inside a checkout of xlii: the checkout's ``HEAD``;
- a file inside a pip install's package tree: the whole file (the wheel keeps
  hashes, not the original bytes).

Nothing here sends anything. A binary file, a directory, or a file over
:data:`FILE_MAX` is refused by name.
"""

from __future__ import annotations

import difflib
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

FILE_MAX = 64_000                 # a card or a task; a code file this long is a patch to paste

# user-space folder name → the stock folder inside the package, and the suffix it holds
_SHADOWS = {"plugins": ("stock_plugins", ".md"), "tasks": ("stock_tasks", ".toml"),
            "roles": ("stock_roles", ".md"), "personas": ("stock_personas", ".md")}


@dataclass(frozen=True)
class Change:
    """One file's part of the report. ``kind`` ∈ {diff, new, whole};
    ``lands`` is where it belongs in xlii (``xlii/stock_tasks/x.toml``), or
    '' when the path says nothing about it."""
    path: str
    lands: str
    kind: str
    text: str
    spans: int


def _package_dir() -> Path:
    import xlii

    return Path(xlii.__file__).resolve().parent


def _stock_twin(p: Path, pkg: Path) -> Optional[tuple[str, Path]]:
    """The stock file a user-space file shadows: (lands, stock path)."""
    if p.name == "SKILL.md" and p.parent.parent.name == "skills":
        rel = f"stock_skills/{p.parent.name}/SKILL.md"
        return f"xlii/{rel}", pkg / rel
    hit = _SHADOWS.get(p.parent.name)
    if hit and p.suffix == hit[1]:
        rel = f"{hit[0]}/{p.name}"
        return f"xlii/{rel}", pkg / rel
    return None


def _git_head(p: Path) -> Optional[tuple[str, Optional[str]]]:
    """(path from the checkout's root, its bytes at HEAD or None when new) for
    a file inside a git checkout of xlii; None outside one."""
    try:
        top = subprocess.run(["git", "-C", str(p.parent), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=10)
        if top.returncode != 0:
            return None
        root = Path(top.stdout.strip()).resolve()
        if not (root / "xlii" / "__init__.py").is_file():
            return None
        rel = p.relative_to(root).as_posix()
        shown = subprocess.run(["git", "-C", str(root), "show", f"HEAD:{rel}"],
                               capture_output=True, text=True, timeout=10)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return rel, (shown.stdout if shown.returncode == 0 else None)


def _diff(old: str, new: str, lands: str) -> str:
    lines = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                 fromfile=f"a/{lands}", tofile=f"b/{lands}")
    return "".join(ln if ln.endswith("\n") else ln + "\n" for ln in lines)   # a last line with no newline


def change_for(path: str | Path) -> tuple[Optional[Change], str]:
    """One path as a :class:`Change`, or (None, why it was refused)."""
    from xlii.buglog import redact_counted

    raw = str(path)
    p = Path(raw).expanduser()
    if not p.exists():
        return None, f"buglog: {raw}: no such file"
    if not p.is_file():
        return None, f"buglog: {raw}: not a file — name each file"
    p = p.resolve()
    if p.stat().st_size > FILE_MAX:
        return None, (f"buglog: {raw} is over {FILE_MAX // 1000} kB — attach it to the issue by hand, "
                      "or send the part that changed")
    try:
        new = p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None, f"buglog: {raw} is not a text file — a report carries text only"

    pkg = _package_dir()
    head = _git_head(p)
    lands, kind, text = "", "new", new
    if head is not None:
        lands, old = head
        if old is not None:
            kind, text = "diff", _diff(old, new, lands)
    elif p.is_relative_to(pkg):
        lands, kind = f"xlii/{p.relative_to(pkg).as_posix()}", "whole"
    else:
        twin = _stock_twin(p, pkg)
        if twin is not None:
            lands = twin[0]
            if twin[1].is_file():
                kind, text = "diff", _diff(twin[1].read_text(encoding="utf-8"), new, lands)
    if kind == "diff" and not text:
        return None, f"buglog: {raw} is the same as {lands} — nothing changed"
    out, spans = redact_counted(text)
    return Change(path=raw, lands=lands, kind=kind, text=out, spans=spans), ""


def changes_for(paths: list[str]) -> tuple[list[Change], str]:
    """Every path as a change, or ([], the first refusal): a report never
    carries half of what the owner named."""
    out: list[Change] = []
    for raw in paths:
        ch, err = change_for(raw)
        if ch is None:
            return [], err
        out.append(ch)
    return out, ""


_KIND_LINE = {"diff": "changed", "new": "new file", "whole": "changed (the whole file; this install keeps no original)"}


def render(changes: list[Change]) -> str:
    """The change as Markdown: per file, where it belongs and a fenced block."""
    from xlii.buglog import _FENCE

    out: list[str] = []
    for ch in changes:
        where = ch.lands or "(say where it belongs)"
        out += [f"#### {where}", "", f"{_KIND_LINE[ch.kind]} · from `{ch.path}`", "",
                _FENCE + ("diff" if ch.kind == "diff" else ""), ch.text.rstrip("\n").replace(_FENCE, "'''"),
                _FENCE, ""]
    return "\n".join(out).rstrip() + "\n"


def section(changes: list[Change]) -> str:
    """The change as the report's last section (export and the shown report)."""
    return "### The change\n\n" + render(changes)


def where_lines(changes: list[Change]) -> str:
    return "\n".join(ch.lands or f"{ch.path} (say where it belongs)" for ch in changes)
