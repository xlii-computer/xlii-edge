"""The transport bar on the face (owner, 2026-10-25): Next, Pause and Stop
for what is playing, without a model turn.

The idle loop looks (:func:`xlii.transport.look`) every few seconds and
sends ``transport`` when what is on changes — the radio station, dj's player
on this box's speakers, or neither (the bar hides). A button sends
``transport_act {target, verb}``; it runs on its own thread at once — never
behind a turn, never through a seat — and the bar is sent again with the
answer. The radio has no station-wide pause: the page pauses its own player.
"""
from __future__ import annotations

import threading
import time
from typing import Any

TRANSPORT_EVERY_S = 3.0


class FaceTransportMixin:
    """What is playing, and its buttons."""

    def _transport_send(self, state: dict[str, Any], note: str = "") -> None:
        ev: dict[str, Any] = {"type": "transport", "radio": state.get("radio"), "player": state.get("player")}
        if note:
            ev["note"] = note
        self.send(ev)

    def _transport_tick(self, *, force: bool = False) -> bool:
        """True when it sent the bar. Never raises."""
        try:
            now = time.monotonic()
            if not force and now < float(getattr(self, "_transport_next", 0.0) or 0.0):
                return False
            self._transport_next = now + TRANSPORT_EVERY_S
            from xlii.transport import look

            state = look()
            if not force and state == getattr(self, "_transport_seen", None):
                return False
            self._transport_seen = state
            self._transport_send(state)
            return True
        except Exception:  # noqa: BLE001 — the next look tries again
            return False

    def handle_transport_act(self, msg: dict, *, wait: bool = False) -> threading.Thread:
        """``{type: transport_act, target: radio|player, verb}`` — run now, on
        its own thread; the bar comes back with the answer as its note."""
        target, verb = str(msg.get("target") or ""), str(msg.get("verb") or "")

        def run() -> None:
            from xlii.transport import act, look

            try:
                note = act(target, verb)
            except ValueError as e:
                note = str(e)
            except Exception as e:  # noqa: BLE001 — the button says what went wrong
                note = f"{target} {verb}: {type(e).__name__}: {e}"
            try:
                state = look()
                self._transport_seen = state
                self._transport_send(state, note)
            except Exception:  # noqa: BLE001 — a closed socket; the next look sends the bar
                pass

        t = threading.Thread(target=run, name="xlii-transport", daemon=True)
        t.start()
        if wait:
            t.join(10)
        return t
