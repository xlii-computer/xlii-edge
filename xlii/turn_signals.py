"""A turn that looks stuck, by plain signals (owner 2026-10-25).

dj, asked what was in the radio's queue, spent 264 s grepping, globbing,
reading outside its desk (``path escapes project root``) and dispatching a
worker that ran out of iterations — and nothing offered to stop it or file
it. "after 264 seconds.. logically buglog is an option." This module counts
what a turn does, by code, never by a model's opinion:

- the same tool erroring twice;
- searches coming back empty three times running;
- a worker that hit ``max_worker_iterations`` without finishing;
- the turn running past ``STUCK_AFTER_S``.

``reasons()`` is what the face's stuck pill names. Counting never raises.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

STUCK_AFTER_S = 120.0
SAME_ERROR_TIMES = 2
EMPTY_SEARCHES = 3
SEARCH_TOOLS = frozenset({"grep", "glob", "find_files", "search_project", "search_files", "list_dir"})
EMPTY_MARKS = ("no matches", "no files matched", "0 matches", "nothing found", "(empty)")


@dataclass
class TurnSignals:
    started: float = field(default_factory=time.monotonic)
    errors: dict[str, int] = field(default_factory=dict)
    empty_streak: int = 0
    starved: int = 0

    def tool(self, name: str, result: Any, is_error: bool) -> None:
        try:
            text = str(result or "")
            if is_error:
                self.errors[name] = self.errors.get(name, 0) + 1
            if name in SEARCH_TOOLS:
                low = text.strip().lower().strip("()").strip()
                empty = not low or any(low.startswith(m) or low == m for m in EMPTY_MARKS)
                self.empty_streak = self.empty_streak + 1 if empty else 0
            if name == "dispatch_subagent":
                from xlii.worker_agent import STARVED_SENTINEL

                if STARVED_SENTINEL in text:
                    self.starved += 1
        except Exception:  # noqa: BLE001 — counting must never break a turn
            pass

    def elapsed(self) -> float:
        return max(0.0, time.monotonic() - self.started)

    def reasons(self) -> list[str]:
        out: list[str] = []
        for name, n in sorted(self.errors.items()):
            if n >= SAME_ERROR_TIMES:
                out.append(f"{name} failed {n} times")
        if self.empty_streak >= EMPTY_SEARCHES:
            out.append(f"{self.empty_streak} searches in a row found nothing")
        if self.starved:
            out.append("a worker ran out of iterations" + (f" ({self.starved}×)" if self.starved > 1 else ""))
        if self.elapsed() >= STUCK_AFTER_S:
            out.append(f"running {int(self.elapsed())} s")
        return out
