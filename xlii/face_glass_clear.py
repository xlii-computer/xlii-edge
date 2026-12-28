"""Per-project Face glass-clear mark — pixels wiped, talk on disk stays.

When the user clears the Face transcript (``/clear``, ``/cls``, menubar Clear),
we record which turn was last visible so ``stream_sync`` on reconnect does not
rehydrate wiped pixels. Talk files under ``.xlii/turns`` are untouched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from xlii.atomicio import write_text_atomic

MARK_NAME = "face-glass-clear.json"

# Rows that belong to the turn before them — a harness note, a reply's source
# chips: never a clear's cursor, and wiped with the row they follow.
_TRAILING = ("note", "sources")


def _xli_dir(project: Any) -> Optional[Path]:
    if project is None:
        return None
    xli = getattr(project, "xli_dir", None)
    if xli is not None:
        return Path(xli)
    root = getattr(project, "project_root", None)
    if root is not None:
        return Path(root).expanduser() / ".xlii"
    return None


def mark_path(project: Any = None, *, project_root: Path | str | None = None) -> Optional[Path]:
    """Path to the glass-clear mark for a project, or None when unknown."""
    if project_root is not None:
        return Path(project_root).expanduser() / ".xlii" / MARK_NAME
    xli = _xli_dir(project)
    if xli is None:
        return None
    return xli / MARK_NAME


def read_mark(project: Any = None, *, project_root: Path | str | None = None) -> dict[str, Any]:
    """Load the clear mark. Missing / corrupt → empty dict."""
    path = mark_path(project, project_root=project_root)
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_mark_from_turns(project: Any, turns: list[dict[str, str]]) -> None:
    """Persist a clear cursor from the turns visible on the glass right now."""
    path = mark_path(project)
    if path is None:
        return
    if not turns:
        # Nothing visible to cursor — no mark needed (disk was empty too after
        # seed). An ``empty: true`` mark used to hide *all* later turns until
        # ``/reset``; legacy marks are ignored in :func:`filter_turns_after_clear`.
        clear_mark(project)
        return
    else:
        # a harness note row is the same words under every turn it lands on:
        # the cursor is the row it follows (filter skips the notes and the
        # source chips after it)
        rows = [t for t in turns if t.get("role") not in _TRAILING] or turns
        last = rows[-1]
        payload = {
            "empty": False,
            "last_role": str(last.get("role") or ""),
            "last_text": str(last.get("text") or ""),
        }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(
            path,
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            mode=0o600,
        )
    except OSError:
        pass  # if writing fails, any older clear mark stays in place; stale filtering is better than failing the clear


def clear_mark(project: Any = None, *, project_root: Path | str | None = None) -> None:
    """Remove the glass-clear mark (e.g. after ``/reset``)."""
    path = mark_path(project, project_root=project_root)
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # a mark we cannot remove leaves the previous clear in force; nothing worse


def filter_turns_after_clear(
    turns: list[dict[str, str]],
    project: Any = None,
    *,
    project_root: Path | str | None = None,
) -> list[dict[str, str]]:
    """Return only turns that appeared on the glass after the last clear."""
    mark = read_mark(project, project_root=project_root)
    if not mark:
        return turns
    if mark.get("empty"):
        # Legacy bug mark — treat as absent so post-clear talk is visible again.
        return turns
    role = mark.get("last_role")
    text = mark.get("last_text")
    if not role or text is None:
        return turns
    for i in range(len(turns) - 1, -1, -1):
        row = turns[i]
        if row.get("role") == role and row.get("text") == text:
            j = i + 1
            while j < len(turns) and turns[j].get("role") in _TRAILING and role not in _TRAILING:
                j += 1          # the cleared turn's own harness notes and source chips
            return turns[j:]
    return turns
