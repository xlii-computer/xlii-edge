"""The house door — the desk's ``/dark`` reaches the roster nodes through the
running daemon (proposals/mojo-everywhere.md H0b).

The desk (``xlii dark``, ``/dark`` in a session, the face's switch) holds no
XMPP session; the daemon does. A daemon on a machine that rosters nodes opens
a unix socket in its own state directory, owner-only: opening it is being this
user, as with the face's door (``xlii/face_door.py``). One JSON line in, one
JSON line out:

    {"dark": "<node>"}      "" = every roster node
    {"orders": [{"node": …, "address": …, "outcome": …, "said": …}], "line": …}
    {"error": …}

The door only orders nodes dark and reports. It never flips this machine's
meter (the desk did that itself), never relights anything, and never cuts:
the cut runs where the keys are — ``xlii dark <node> --cut`` at the desk, or
the phone's ``/dark <node> --cut`` behind ``/admin``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
from pathlib import Path
from typing import Any, Optional

SOCKET_NAME = "house.sock"
MAX_LINE = 4096
DOOR_CLOSED = "the daemon is not running on this machine, so no node was ordered"
NO_ANSWER = "the daemon did not answer in time"
DESK_SENDER = "desk"


def socket_path() -> Path:
    """``<state dir>/house.sock`` — the daemon's own directory."""
    from xlii.daemon_lifecycle import runtime_dir

    return runtime_dir() / SOCKET_NAME


async def handle_request(req: Any, *, daemon: Any) -> dict[str, Any]:
    """The daemon's side of one request (duck-typed: ``_house_config``,
    ``_order_nodes``, ``_audit``)."""
    from xlii import house_switch as hs

    if not isinstance(req, dict) or not isinstance(req.get("dark"), str):
        return {"error": "house door: bad request"}
    target = req["dark"].strip()[:64]
    gcfg = daemon._house_config()
    try:
        if gcfg is None:
            raise hs.HouseSwitchError("this machine has no node roster")
        orders = hs.plan(gcfg, target)
    except hs.HouseSwitchError as e:
        daemon._audit(DESK_SENDER, "/dark", f"house door refused: {e}")
        return {"error": str(e)}
    await daemon._order_nodes(orders)
    line = hs.report_line(orders)
    daemon._audit(DESK_SENDER, "/dark" + (f" {target}" if target else ""), line[:300] or "no roster nodes")
    return {"orders": [{"node": o.node, "address": o.address, "outcome": o.outcome, "said": o.said}
                       for o in orders], "line": line}


async def _serve_one(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, daemon: Any) -> None:
    out: dict[str, Any]
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=30)
        out = await handle_request(json.loads(line.decode("utf-8")), daemon=daemon)
    except (asyncio.TimeoutError, ValueError, UnicodeDecodeError):
        out = {"error": "house door: bad request"}
    except Exception as e:  # noqa: BLE001 — one bad connection never takes the door down
        logging.exception("house door error")
        out = {"error": f"house door: {type(e).__name__}"}
    try:
        writer.write(json.dumps(out, ensure_ascii=False).encode("utf-8") + b"\n")
        await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


async def serve_door(daemon: Any, *, path: Optional[Path] = None) -> Any:
    """Open the socket (a stale one is removed), owner-only, on the daemon's
    loop. Returns the asyncio server."""
    sock = Path(path) if path is not None else socket_path()
    sock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if stat.S_ISSOCK(os.lstat(sock).st_mode):
            sock.unlink()
    except FileNotFoundError:
        pass

    async def _cb(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _serve_one(reader, writer, daemon=daemon)

    server = await asyncio.start_unix_server(_cb, path=str(sock), limit=MAX_LINE * 16)
    os.chmod(sock, 0o600)
    logging.info("house door open at %s", sock)
    return server


def order_dark(target: str = "", *, path: Optional[Path] = None, timeout: Optional[float] = None) -> dict[str, Any]:
    """The desk's side: ask the running daemon to order *target* (or every
    roster node) dark. ``{"orders": …, "line": …}`` or ``{"error": …}``;
    never raises. Blocks for at most the order's wait plus a margin."""
    import socket

    from xlii.house_switch import ANSWER_WAIT_S

    wait = (ANSWER_WAIT_S + 15.0) if timeout is None else timeout
    sock = Path(path) if path is not None else socket_path()
    try:
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except OSError:
        return {"error": DOOR_CLOSED}
    try:
        conn.settimeout(wait)
        try:
            conn.connect(str(sock))
        except OSError:
            return {"error": DOOR_CLOSED}
        conn.sendall(json.dumps({"dark": target}).encode("utf-8") + b"\n")
        buf = b""
        while not buf.endswith(b"\n") and len(buf) < MAX_LINE * 16:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
        out = json.loads(buf.decode("utf-8")) if buf.strip() else None
        return out if isinstance(out, dict) else {"error": NO_ANSWER}
    except (OSError, ValueError, UnicodeDecodeError):
        return {"error": NO_ANSWER}
    finally:
        conn.close()
