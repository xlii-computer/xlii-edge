"""The radio's now-playing line on the face (proposals/radio.md R1).

The station is its own process; the face asks it on loopback every few
seconds while one is on, and lays one dry line on the tape when the track
changes — at most one a minute. A remote glass or phone sitting gets none:
the device that is listening hears the track, its tape need not say it.

A docked radio card (R2) is re-projected when the track changes or the
station goes on or off — every time, not once a minute: the card's words
move, its player keeps playing.
"""
from __future__ import annotations

import time

RADIO_EVERY_S = 5.0
RADIO_LINE_MIN_S = 60.0


class FaceRadioMixin:
    """Now playing, on the desk face's tape."""

    def _radio_tick(self, *, force: bool = False) -> bool:
        """True when it sent a now-playing line. Never raises."""
        try:
            if getattr(self, "_client_glass", False) or getattr(self, "view_posture", "desk") == "phone":
                return False
            now = time.monotonic()
            if not force and now < float(getattr(self, "_radio_next", 0.0) or 0.0):
                return False
            self._radio_next = now + RADIO_EVERY_S
            from xlii import radio

            st = radio.read_state()
            if st is None:
                self._radio_track = ""
                self._radio_card("")
                return False
            snap = radio.station_status(int(st.get("port") or 0)) or {}
            track, title = str(snap.get("track") or ""), str(snap.get("title") or "")
            self._radio_card(track or "on")
            if not track or track == getattr(self, "_radio_track", ""):
                return False
            if not force and now - float(getattr(self, "_radio_said", -1e9)) < RADIO_LINE_MIN_S:
                return False                      # changed, but a line went out this minute
            self._radio_track, self._radio_said = track, now
            who = snap.get("listeners") or []
            tail = f" · {len(who)} listening" if who else ""
            self.send({"type": "meta_message", "text": f"radio · now: {title}{tail}", "level": "info"})
            return True
        except Exception:  # noqa: BLE001 — the next look tries again
            return False

    def _radio_card(self, mark: str) -> None:
        """Re-project a docked radio card when *mark* (the track, ``on``, or
        ``""`` for off) moved since the last look."""
        if mark == getattr(self, "_radio_card_mark", None):
            return
        self._radio_card_mark = mark
        deck = getattr(self, "deck", None)
        try:
            docked = "radio" in deck.slot_tuple()[:2]
        except Exception:  # noqa: BLE001 — a deck without slots has no card to move
            docked = False
        if docked:
            try:
                deck.send_snapshot()
            except Exception:  # noqa: BLE001 — a closed socket; the next connect re-reads the station
                pass
