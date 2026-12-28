"""The coding router's lanes strip on the face (proposals/coding-router.md R3).

The idle loop looks every few seconds (:func:`router_tick`) and sends
``router_lanes`` when the strip's words change: while the router is on for
any seat, each lane's mark (signed in · found · cooling until hh:mm · signed
out · missing) and the lane a step runs on now; once, ``{on: false}``, when it
goes off — the strip hides. A face whose router was never on is sent nothing.
Logins are looked up every :data:`FOUND_EVERY_S`; the cool-down table and the
working lane on every look. Self-contained: its state rides the server object
under ``_router_strip_*``.

A new client is sent the strip on its first look after its handshake, as the
admin badge is: ``attach_client`` clears ``_router_strip_seen`` and
``_router_strip_next`` (never keyed on ``id(client)``, which a fresh socket can
reuse), and a look while ``_hello_pending`` — when ``send`` drops every frame
but hello — records nothing, so a reloaded page is never left without it.
"""
from __future__ import annotations

import contextlib
import time
from typing import Any

ROUTER_STRIP_EVERY_S = 3.0
FOUND_EVERY_S = 30.0


def strip_frame(state: Any) -> dict[str, Any]:
    """The wire frame for :func:`xlii.coding_router.strip_state`'s answer."""
    if not state:
        return {"type": "router_lanes", "on": False}
    return {"type": "router_lanes", "on": True, **state}


def _no_page(server: Any) -> bool:
    """No glass, or one whose handshake has not gone out (``send`` drops it)."""
    return bool(getattr(server, "_hello_pending", False)) or getattr(server, "_client", None) is None


def router_tick(server: Any, *, force: bool = False) -> bool:
    """True when it sent the strip. Never raises."""
    try:
        if _no_page(server):
            return False            # nothing recorded: the page gets the strip after hello
        now = time.monotonic()
        seen = getattr(server, "_router_strip_seen", None)       # (last state,) this client was given
        if not force and seen is not None and now < float(getattr(server, "_router_strip_next", 0.0) or 0.0):
            return False
        server._router_strip_next = now + ROUTER_STRIP_EVERY_S
        cfg = getattr(getattr(server, "state", None), "cfg", None)
        from xlii.coding_router import load_config, strip_state

        rc = load_config(cfg)
        if not rc.seats:
            state = None
        else:
            key = repr(rc.to_dict())
            cached = getattr(server, "_router_strip_found", None)   # (key, at, statuses)
            found = cached[2] if cached and cached[0] == key and now - cached[1] < FOUND_EVERY_S else None
            if found is None:
                from xlii.coding_router import lanes_status

                found = lanes_status(cfg, rc)
                server._router_strip_found = (key, now, found)
            state = strip_state(cfg, found=found)
        # attach_client clears _router_strip_seen under the client lock; the
        # compare-and-set sits under it too, so an attach between the look and
        # the record never leaves the new page without a frame
        lock = getattr(server, "_client_lock", None) or contextlib.nullcontext()
        with lock:
            if _no_page(server):
                return False
            seen = getattr(server, "_router_strip_seen", None)
            if seen is not None and seen[0] == state:
                return False
            server._router_strip_seen = (state,)
        if state is None and not (seen is not None and seen[0] is not None):
            return False          # off, and this client was never shown the strip
        server.send(strip_frame(state))
        return True
    except Exception:  # noqa: BLE001 — the next look tries again
        return False
