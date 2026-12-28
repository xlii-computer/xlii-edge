"""The admin badge on the face (owner 2026-10-28): desk admin's lock in the
status bar's corner — locked, or unlocked with the time left on its idle
window (:mod:`xlii.admin_lock`) — and the one tape line when the window lapses.

The idle loop calls :meth:`FaceAdminMixin._admin_tick`: it applies the window
(a lapse says ``admin locked — 15 min idle`` once, as a meta line) and sends
``admin_state`` when what the badge shows changes — elevation, the window's
length, a refusal for lack of elevation (the badge pulses), a new client — and
at most once a minute while the owner's input keeps restarting the window.
The page counts the seconds down itself, and restarts its own count on the
same messages that restart the window here (:meth:`_admin_hands`), so an owner
at work is not answered with a frame per click::

    {type: admin_state, elevated, left_s, idle_s, refused}

A client message is the owner's hands at the desk unless it is the keepalive
``ping``, the ``hello`` dress facts, the page's echo of an agent's door
(``door: true``), or it came over a glass the verb cut fences — preview access
or the phone dress, neither of which reaches desk admin (the phone's input is
the elevated-Mojo path, never the command gate). :meth:`_admin_touch` restarts
the window, or says the lapse first when it already passed (the message never
revives a past window). The badge's click is the page's own prefill — no new
client verb.
"""
from __future__ import annotations

from typing import Any


class FaceAdminMixin:
    """Desk admin's idle window and its badge."""

    def _admin_frame(self) -> dict[str, Any]:
        from xlii.admin_lock import snapshot

        return {"type": "admin_state", **snapshot(getattr(self, "state", None))}

    def _admin_say_notice(self) -> None:
        from xlii.admin_lock import take_notice

        note = take_notice(getattr(self, "state", None))
        if note:
            self.send({"type": "meta_message", "text": note, "level": "info"})

    def _admin_tick(self, *, force: bool = False) -> bool:
        """True when it sent the badge. Never raises."""
        try:
            from xlii.admin_lock import check, window_mark

            if getattr(self, "_hello_pending", False):
                return False   # dropped before hello: send once the handshake is out
            with self._client_lock:
                client = self._client
            if client is None:
                return False   # no glass: a lapse waits for one to be said on
            state = getattr(self, "state", None)
            check(state)
            self._admin_say_notice()
            sig = window_mark(state)
            # attach_client clears _admin_seen under this lock (a new client
            # gets the badge — never keyed on id(), which a fresh socket can
            # reuse); the compare-and-set sits under it too, so an attach
            # between the two never leaves the new page without a frame
            with self._client_lock:
                if getattr(self, "_hello_pending", False) or self._client is None:
                    return False
                if not force and sig == getattr(self, "_admin_seen", None):
                    return False
                self._admin_seen = sig
            self.send(self._admin_frame())
            return True
        except Exception:  # noqa: BLE001 — the next idle tick tries again
            return False

    def _admin_hands(self, kind: Any, msg: Any, *, conn_glass: bool, mode: str) -> bool:
        """True when a client message is the owner's hands at the desk."""
        if kind in ("ping", "hello"):
            return False   # the keepalive, and the dress facts a view flip resends
        if isinstance(msg, dict) and msg.get("door"):
            return False   # the page opening a pane an agent's door asked for
        if conn_glass:
            if str(mode or "full").strip().lower() == "preview":
                return False   # a preview viewer cannot reach desk admin
            phone = getattr(self, "_phone_glass", None)
            if callable(phone) and phone():
                return False   # the phone glass talks to Mojo, never the command gate
        return True

    def _admin_touch(self, kind: Any, msg: Any, *, conn_glass: bool = False,
                     mode: str = "full") -> None:
        """The owner's hands on the glass restart the window. Never raises."""
        try:
            if not self._admin_hands(kind, msg, conn_glass=conn_glass, mode=mode):
                return
            from xlii.admin_lock import touch

            note = touch(getattr(self, "state", None))
            if note:
                self.send({"type": "meta_message", "text": note, "level": "info"})
        except Exception:  # noqa: BLE001 — the gates read elevation themselves
            pass
