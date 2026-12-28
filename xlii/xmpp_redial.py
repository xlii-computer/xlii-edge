"""Dial again after a dropped XMPP session.

slixmpp has no ``auto_reconnect`` (the attribute was gone by 1.8; setting it
does nothing). ``connect()`` retries a failed *attempt* with its own back-off,
but a session that was up and then drops (a reset from the network, a NAT
timeout) stays down until something calls ``connect()`` again. On 2026-11-08
the dj seat's session was reset at 19:52 and never came back: its address
took messages and nothing answered.

:func:`stay_connected` is that something. Pure — no slixmpp import — so the
back-off is tested without the ``[daemon]`` extra.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger(__name__)

FIRST_WAIT_S = 5.0
MAX_WAIT_S = 300.0


def next_wait(previous: float) -> float:
    """5 s, then doubling, capped at 5 minutes."""
    if previous <= 0:
        return FIRST_WAIT_S
    return min(MAX_WAIT_S, previous * 2)


def stay_connected(client: Any, *, stopping: Callable[[], bool], name: str,
                   login: str = "") -> None:
    """Redial ``client`` whenever its session drops, unless ``stopping()``.

    The wait grows while sessions keep failing and starts over once one comes
    up (``session_start``), so a flapping server is not hammered and a single
    blip costs five seconds.

    A refused password (slixmpp's ``failed_all_auth``) is said once per
    streak, at ERROR, naming ``login`` — where the password came from. It
    still dials (the fix may land without a restart for a server-side reset),
    but the log says why it is down instead of a bare redial line (2026-11-23:
    112 silent redials on a stale password)."""
    state: dict[str, Any] = {"wait": 0.0, "pending": None, "refused": False}

    def _dial() -> None:
        state["pending"] = None
        if stopping():
            return
        client.connect()

    def _on_disconnected(_reason: Any = None) -> None:
        if stopping() or state["pending"] is not None:
            return
        state["wait"] = next_wait(state["wait"])
        log.warning("%s: session dropped (%s) — dialing again in %ds", name, _reason, int(state["wait"]))
        state["pending"] = client.loop.call_later(state["wait"], _dial)

    def _on_session_start(_event: Any = None) -> None:
        state["wait"] = 0.0
        state["refused"] = False

    def _on_refused(_event: Any = None) -> None:
        if state["refused"]:
            return
        state["refused"] = True
        log.error("%s: the server refused the login (not-authorized) — %s is wrong; "
                  "fix it, then restart", name, login or "the password")

    client.add_event_handler("disconnected", _on_disconnected)
    client.add_event_handler("session_start", _on_session_start)
    client.add_event_handler("failed_all_auth", _on_refused)
