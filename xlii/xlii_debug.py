"""Debug mode — ``/xlii-debug`` (owner, 2026-10-25).

"so that mojo gets pre-prompted knowing whatever is coming is possible
garbage, or repeat … the user that is modifying their install or the
developer building the initial builds has a way to just slip into debug
mode … and also maybe offer buglog forwarding faster."

And how it treats a repeat: "a debug mode would force all commands as new.
basically. force it make it. but not necessarily unaware of history."

A switch for THIS sitting — this process — never a config value: it ends
when xlii does, so it is never still on next week. While it is on:

* every turn's system prompt carries :data:`PREAMBLE` — a repeated line is a
  fresh retest, acted on again, never answered from an earlier turn; the
  history stays in view;
* a self-filed buglog draft (a failed turn, a tool error) is named at the
  end of the turn with the one command that sends it to xlii-reports
  (:func:`turn_note`).

The face shows it on the status bar and as the last item of Options.
"""

from __future__ import annotations

import threading
from typing import Any, Optional

PREAMBLE = (
    "[DEBUG MODE] The owner is building or changing xlii right now. What comes may be garbage, a "
    "repeat, a half-finished line or a test. A line that repeats an earlier one is a FRESH RETEST: do it "
    "again now, with the tools, as if it were new — never answer that it is done, posted or handled "
    "because an earlier turn did it. Keep the history in view, but trust only what this turn's tools "
    "show. Answer short and diagnostic: what you did, what came back, what changed since the last try. "
    "Never change config, keys or memory on your own to make a test pass."
)

_lock = threading.Lock()
_on = False
_filed: dict[int, list[str]] = {}       # thread → buglog rows self-filed during its turn


def on() -> bool:
    return _on


def set_on(value: bool) -> bool:
    global _on
    with _lock:
        _on = bool(value)
    return _on


def toggle(word: str = "") -> bool:
    """``on`` / ``off`` / '' (flip). Returns the new state."""
    w = (word or "").strip().lower()
    if w in ("on", "yes", "1", "true"):
        return set_on(True)
    if w in ("off", "no", "0", "false"):
        return set_on(False)
    return set_on(not _on)


def preamble() -> str:
    return PREAMBLE if _on else ""


def turn_start() -> None:
    with _lock:
        _filed.pop(threading.get_ident(), None)


def filed(row: Optional[dict[str, Any]]) -> None:
    """A self-filed draft during this thread's turn (buglog_self calls it)."""
    if not _on or not isinstance(row, dict) or not row.get("id"):
        return
    with _lock:
        rows = _filed.setdefault(threading.get_ident(), [])
        if row["id"] not in rows:
            rows.append(str(row["id"]))


def turn_note() -> str:
    """The end-of-turn line naming what this turn filed, '' when nothing."""
    with _lock:
        rows = _filed.pop(threading.get_ident(), [])
    if not _on or not rows:
        return ""
    return (f"debug: filed {', '.join(rows)} in the buglog — /buglog file {rows[0]} "
            "shows the report and the link that sends it to xlii-reports")


def status_line() -> str:
    return ("debug mode is ON for this sitting — every line is acted on fresh; failures are filed and "
            "named. /xlii-debug off ends it" if _on else
            "debug mode is off — /xlii-debug on for this sitting (it ends when xlii does)")


__all__ = ["PREAMBLE", "filed", "on", "preamble", "set_on", "status_line", "toggle", "turn_note", "turn_start"]
