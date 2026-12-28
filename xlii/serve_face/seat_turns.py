"""Per-seat talk turns on the face (owner, 2026-10-10).

"to not be able to switch agents while one works is bad" — a seat's talk turn
used to hold the whole face: one busy flag, one cancel, one in-flight line,
one queued door land. Now each seat's turn is a :class:`SeatTurn` keyed by the
seat (the talk persona id the turn started on): the owner can switch to another
seat and talk there while the first one works, at most one turn per seat.

Two switch rules, kept apart on purpose:

* **Owner moves** (the agent strip, the recent-agents menu, a typed ``/chat``)
  leave the running turn where it started. Its streaming paints only while its
  seat is on screen; a reply that finishes off screen lands like a house job's
  (a receipt row, then the bubble under the seat's name —
  ``FaceInputMixin._land_seat_reply_away``),
  and a door land it queued is dropped, never applied over the seat the owner
  moved to.
* **Agent moves** (a door ``land:`` from the turn itself, ``assign_seat``) keep
  the arrival rule: with no owner move during the turn, the land applies after
  the turn and the switch reply sticks on the arrival tape.

Kernel-tier helpers for :mod:`xlii.serve_face.input_mixin`; no face imports.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional


class QuietLine(str):
    """An input line the owner did not type (a strip click): run it like the
    typed line, but paint no user row for it."""


class SeatTurn:
    """One seat's talk turn: its own in-flight line, cancel, agent and land."""

    def __init__(self, seat: str, ask: str) -> None:
        self.seat = seat
        self.ask = ask
        self.started = time.monotonic()
        self.user_row: Optional[dict[str, Any]] = None
        self.cancelled = threading.Event()
        self.agent: Any = None
        self.pending_land: Optional[str] = None
        self.sticky_reply: Optional[str] = None
        self.background = False
        # Set when the owner switched seats while this turn ran: its door land
        # is dropped and its reply never repaints the tape the owner is on.
        self.owner_moved = False
        # Whether the reply landed on the seat on screen (None until it lands).
        self.landed_here: Optional[bool] = None
        # hand_to (2026-10-25): the seat this turn points the owner at, offered
        # as a pill once its reply has landed
        self.handoff: Optional[dict[str, str]] = None

    def elapsed(self) -> float:
        return max(0.0, time.monotonic() - self.started)


HANDOFF_REPLY_MAX = 2000


def handoff_offer(turn: Any, speaker: str, reply: str) -> Optional[dict[str, Any]]:
    """The ``handoff_offer`` event for a turn whose seat called ``hand_to``:
    the target, the seat's one line for it, and the owner's message to send
    there — their question and the reply, quoted (the owner edits and sends
    it; nothing is sent for them). None when the turn pointed nowhere."""
    h = getattr(turn, "handoff", None)
    if not h or not h.get("to"):
        return None
    who = speaker or getattr(turn, "seat", "") or "the seat"
    said = (reply or "").strip()
    if len(said) > HANDOFF_REPLY_MAX:
        said = said[:HANDOFF_REPLY_MAX] + "…"
    quoted = "\n".join("> " + ln for ln in said.splitlines()) or "> (no reply)"
    ask = " ".join(str(getattr(turn, "ask", "") or "").split())
    why = h.get("why") or ""
    text = (f"{who} pointed me to you" + (f" — {why}" if why else "") + ".\n"
            + (f"I asked {who}: {ask}\n" if ask else "")
            + f"{who} said:\n{quoted}")
    return {"type": "handoff_offer", "from": who, "to": h["to"], "why": why, "text": text}


class TurnConsole:
    """The session console as one seat's turn sees it: prints and streamed
    chunks reach the wire only while ``visible()`` (the seat is on screen).
    Everything else is the session console's own."""

    def __init__(self, inner: Any, visible: Callable[[], bool]) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_visible", visible)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._inner, name, value)

    def _shown(self) -> bool:
        try:
            return bool(self._visible())
        except Exception:  # noqa: BLE001 — an unreadable screen shows nothing
            return False

    def print(self, *args: Any, **kwargs: Any) -> Any:
        if self._shown():
            return self._inner.print(*args, **kwargs)
        return None

    def log(self, *args: Any, **kwargs: Any) -> Any:
        if self._shown():
            log = getattr(self._inner, "log", None)
            if callable(log):
                return log(*args, **kwargs)
        return None

    @property
    def on_content_chunk(self) -> Any:
        inner = getattr(self._inner, "on_content_chunk", None)
        if inner is None:
            return None

        def _chunk(text: str) -> None:
            if self._shown():
                inner(text)

        return _chunk


class TurnSitting:
    """The live session as one turn's tools see it, with ``project`` pinned to
    the desk the turn started on. ``assign_seat`` posts its house job against
    ``sitting.project``; after an owner switch the live state stands on
    another seat's island, and the job must not follow it there."""

    def __init__(self, state: Any, project: Any) -> None:
        object.__setattr__(self, "_state", state)
        object.__setattr__(self, "project", project)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._state, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "project":
            object.__setattr__(self, "project", value)
            return
        setattr(self._state, name, value)
