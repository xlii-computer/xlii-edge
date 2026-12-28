"""The stuck pill (owner 2026-10-25: "after 264 seconds.. logically buglog is
an option … a promote to buglog button could be produced or generated as a
pill").

The turn on screen counts what it does (``xlii.turn_signals``). When a new
sign of trouble shows — the same tool failing twice, searches finding
nothing three times running, a worker out of iterations, two minutes gone —
the face sends one ``turn_stuck`` with what it saw and a running number
(``buglog #2`` when it gets stuck again). The page's pill asks: stop and
file, file and keep going, or not now. A filed row is the owner's own
report — kept, with the turn's signals as its evidence. The pill goes with
the turn, or with the answer.
"""
from __future__ import annotations

import time
from typing import Any, Optional

STUCK_EVERY_S = 3.0


def _keys(reasons: list[str]) -> set[str]:
    """What kind of trouble each reason is — "running 140 s" and "running
    300 s" are one sign, not two."""
    out = set()
    for r in reasons:
        if r.startswith("running "):
            out.add("time")
        elif " failed " in r:
            out.add("errors:" + r.split(" failed ", 1)[0])
        elif "searches in a row" in r:
            out.add("empty")
        elif "worker ran out" in r:
            out.add("starved")
        else:
            out.add(r)
    return out


class FaceStuckMixin:
    """The pill's look and its answer."""

    def _stuck_turn(self) -> tuple[str, Any]:
        """``(who, agent)`` for the turn on screen, or ``("", None)``."""
        turn = None
        try:
            turn = self._screen_seat_turn()
        except Exception:  # noqa: BLE001
            turn = None
        if turn is not None and getattr(turn, "agent", None) is not None:
            return str(turn.seat or ""), turn.agent
        running = getattr(self, "_agent_running", None)
        if running is not None and running.is_set():
            return "mojo", getattr(getattr(self, "state", None), "agent", None)
        return "", None

    def _stuck_tick(self, *, force: bool = False) -> bool:
        """True when it sent a ``turn_stuck``. Never raises."""
        try:
            now = time.monotonic()
            if not force and now < float(getattr(self, "_stuck_next", 0.0) or 0.0):
                return False
            self._stuck_next = now + STUCK_EVERY_S
            who, agent = self._stuck_turn()
            signals = getattr(agent, "turn_signals", None) if agent is not None else None
            if signals is None:
                return False
            reasons = signals.reasons()
            if not reasons:
                return False
            seen = getattr(self, "_stuck_seen", None)
            if seen is None or seen.get("sig") is not signals:
                seen = self._stuck_seen = {"sig": signals, "keys": set(), "n": 0}
            fresh = _keys(reasons) - seen["keys"]
            if not fresh:
                return False
            seen["keys"] |= fresh
            seen["n"] += 1
            self.send({"type": "turn_stuck", "seat": who, "n": seen["n"], "reasons": reasons,
                       "elapsed": int(signals.elapsed())})
            return True
        except Exception:  # noqa: BLE001 — the next look tries again
            return False

    def handle_stuck_answer(self, msg: dict) -> Optional[dict]:
        """``{type: stuck_answer, choice: stop|file|cancel, seat}``: file the
        owner's report (and stop the turn on screen for ``stop``). Returns the
        row filed, or None."""
        choice = str(msg.get("choice") or "")
        if choice not in ("stop", "file"):
            return None
        who, agent = self._stuck_turn()
        signals = getattr(agent, "turn_signals", None) if agent is not None else None
        seat = str(msg.get("seat") or who or "the turn")
        reasons = signals.reasons() if signals is not None else [str(r) for r in (msg.get("reasons") or [])][:6]
        row = None
        try:
            from xlii import buglog

            project = str(getattr(getattr(getattr(self, "state", None), "project", None), "name", "") or "")
            evidence = {"seat": seat, "reasons": reasons, "stopped": choice == "stop"}
            if signals is not None:
                evidence.update(elapsed_s=int(signals.elapsed()), errors=dict(signals.errors),
                                empty_searches=signals.empty_streak, starved_workers=signals.starved)
            row = buglog.add(f"[stuck] {seat}: " + "; ".join(reasons or ["looked stuck"]), kind="bug",
                             filer="owner", project=project, extra={"source": "stuck-pill", "evidence": evidence})
        except Exception as e:  # noqa: BLE001 — the answer still lands; the reason is said
            self.send({"type": "meta_message", "text": f"buglog: could not file it — {type(e).__name__}: {e}",
                       "level": "error"})
        if row is not None:
            tail = " — stopped" if choice == "stop" else " — the turn keeps going"
            self.send({"type": "meta_message", "level": "info",
                       "text": f"buglog: filed {row['id']} · {seat} looked stuck{tail}"})
        if choice == "stop":
            self.cancel()
        return row
