"""Shared helpers for the input-line history panel (Track F).

Reads the same ``.xlii/repl_history`` file the inline REPL and TUI share
(prompt_toolkit ``FileHistory`` format). Newest-first for visual browse.
"""

from __future__ import annotations

from pathlib import Path


def is_secret_line(text: str) -> bool:
    """True for a line the tape shows redacted (``/admin unlock|set-key
    <secret>``, ``/admin <code>`` — xlii/repl_redact.py): never kept in
    history, never offered back on up/down."""
    from xlii.repl_redact import redact_repl_display

    return redact_repl_display(text or "") != (text or "").rstrip("\n")


def secret_safe_history(path: Path | str):
    """The shared ``repl_history`` as a prompt_toolkit ``FileHistory`` that
    neither writes a secret line nor reads one back — including one an older
    build already wrote. The inline REPLs and the TUI open it the same way."""
    from prompt_toolkit.history import FileHistory

    class _SecretSafeHistory(FileHistory):
        def load_history_strings(self):
            for line in super().load_history_strings():
                if not is_secret_line(line):
                    yield line

        def append_string(self, string: str) -> None:
            if not is_secret_line(string):
                super().append_string(string)

        def store_string(self, string: str) -> None:
            if not is_secret_line(string):
                super().store_string(string)

    return _SecretSafeHistory(str(path))


def load_repl_history_strings(xli_dir: Path | str) -> list[str]:
    """Return submitted lines, newest first. Empty when unreadable."""
    try:
        path = Path(xli_dir) / "repl_history"
        if not path.exists():
            return []
        return list(secret_safe_history(path).load_history_strings())
    except Exception:
        return []


def clear_repl_history(xli_dir: Path | str) -> bool:
    """Wipe ``.xlii/repl_history``. True when the file is gone afterwards.

    Does not touch working talk (``/reset``), journal, or wiki. Face ↑/↓ is a
    separate localStorage pile — the surface that runs this also clears that.
    """
    path = Path(xli_dir) / "repl_history"
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return not path.exists()
    return not path.exists()


def history_line_kind(line: str) -> str:
    """Classify a stored input line: slash / ask / shell / text."""
    s = (line or "").lstrip()
    if s.startswith("/"):
        return "slash"
    if s.startswith("?"):
        return "ask"
    if s.startswith("!"):
        return "shell"
    return "text"


def abbreviate_history_line(line: str, *, max_chars: int = 72) -> str:
    """One-line preview for the panel list."""
    text = (line or "").replace("\n", " ").strip()
    if len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 1)].rstrip() + "…"


def format_history_row(line: str, *, max_chars: int = 72) -> str:
    kind = history_line_kind(line)
    body = abbreviate_history_line(line, max_chars=max_chars)
    return f"[{kind}] {body}"
