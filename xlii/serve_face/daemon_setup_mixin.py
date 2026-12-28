"""Face wire handlers for remote/daemon setup panel."""

from __future__ import annotations

import time
from typing import Any


class FaceDaemonSetupMixin:
    def _bind_daemon_setup_hook(self) -> None:
        """Let /admin unlock refresh the setup panel without a shell env file."""
        state = getattr(self, "state", None)
        if state is None:
            return

        def _refresh() -> None:
            try:
                self._refresh_daemon_setup_pane()
            except Exception:
                pass  # a pane that unmounted between the schedule and the refresh has nothing to repaint

        state._refresh_daemon_setup = _refresh

    def _session_launch_key(self) -> str:
        return str(getattr(getattr(self, "state", None), "_admin_launch_key", "") or "")

    def handle_daemon_action(self, msg: dict[str, Any]) -> None:
        verb = str(msg.get("verb") or "").strip().lower()
        extra = msg.get("extra") if isinstance(msg.get("extra"), dict) else {}
        pairing: dict[str, Any] = {}
        text = ""
        ok = True
        session_key = self._session_launch_key()

        try:
            if verb == "status" or verb == "refresh":
                text = "status refreshed"
            elif verb == "start":
                from xlii.daemon_lifecycle import start_daemon
                ok, text = start_daemon(session_key=session_key or None)
            elif verb == "restart":
                from xlii.daemon_lifecycle import restart_daemon
                ok, text = restart_daemon(session_key=session_key or None)
            elif verb == "stop":
                from xlii.daemon_lifecycle import stop_daemon
                ok, text = stop_daemon()
            elif verb == "qr":
                # The QR gallery holds the pairing code until it is closed; the
                # panel's own repaint used to drop it (proposals/xlii-mojo.md).
                self.handle_qr_gallery({})
                return
            elif verb == "pair":
                from xlii.daemon_lifecycle import mint_pairing_qr
                pairing, err = mint_pairing_qr()
                if pairing is None:
                    ok = False
                    pairing = {"error": err}
                    text = err
                else:
                    text = "pairing window open — scan QR, send code over XMPP"
            elif verb == "open":
                device = str(extra.get("device") or "").strip()
                from xlii.repl_cmds.remote_lab import apply_remote_control
                apply_remote_control(
                    "open", now=time.time(), source="face",
                    device=device, tier="glass",
                )
                text = (
                    "glass sitting open"
                    + (f" for {device}" if device else "")
                    + " — tailnet listener up; mint a fresh /webcode on the phone"
                )
            elif verb == "drop":
                from xlii.repl_cmds.remote_lab import apply_remote_control
                apply_remote_control("drop", now=time.time(), source="face")
                text = "sitting dropped"
            else:
                ok = False
                text = f"unknown daemon action: {verb!r}"
        except Exception as e:
            ok = False
            text = f"{type(e).__name__}: {e}"

        level = "success" if ok else "warn"
        if text:
            self.send({"type": "meta_message", "level": level, "text": text})

        self._refresh_daemon_setup_pane(pairing=pairing)
        try:
            self.send(self.chrome_state())
        except Exception:
            pass  # chrome push on a closed socket; the state is already persisted

    def _refresh_daemon_setup_pane(self, *, pairing: dict[str, Any] | None = None) -> None:
        from xlii.daemon_lifecycle import status_snapshot

        snap = status_snapshot(session_launch_key=self._session_launch_key() or None)
        snap["elevated"] = bool(getattr(getattr(self, "state", None), "elevated", False))
        try:
            for slot in getattr(self.deck, "slot_ids", ("A", "B")):
                pane = self.deck.pane(slot)
                if pane is not None and type(pane).__name__ == "DaemonSetupPane":
                    pane.set_snapshot(snap)
                    if pairing:
                        pane.set_pairing(pairing)
        except Exception:
            pass  # a pane object without set_snapshot (an older face build) simply keeps its last view
        try:
            self.deck.send_snapshot()
        except Exception:
            pass  # snapshot push on a closed socket; the next connect re-reads the state
