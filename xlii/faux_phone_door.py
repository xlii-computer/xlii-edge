"""faux-phone F1 — the local door between the page and the daemon
(proposals/faux-phone.md).

The page server (``xlii serve --faux-phone``) holds no credential: no JID,
no OMEMO device, no key (owner, 2026-11-14: "we dont want a page to be an
xmpp device. cause then theoretically our page could be hijacked"). It
reaches the daemon through a unix socket the daemon opens for the same
user in its own state directory, one JSON line in, one JSON line out:

    {"caller": {"login": …, "node": …, "addr": …}, "text": …}
    {"reply": …, "who": …}   or   {"error": …}

The caller is what the tailnet said at the page's door (WhoIs); it travels
as data. The daemon applies its own gate: the login must be on the node's
``[faux_phone] logins`` list, the sender ``faux-phone:<login>`` goes through
the same rate limit, dispatch and audit as a phone's JID, and nothing on
this socket can reach OMEMO, the roster or the vault. A page that was
somehow turned could still only say words through that gate.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
from pathlib import Path
from typing import Any, Mapping, Optional

from xlii.daemon_gate import FAUX_PHONE_SENDER_PREFIX, faux_phone_login

SOCKET_NAME = "faux-phone.sock"
MAX_LINE = 16_384
MAX_TEXT = 2000
MAX_FIELD = 200
DEFAULT_TIMEOUT_S = 330.0          # above the daemon's agent turn timeout (300 s)
DOOR_CLOSED = "faux-phone: the daemon is not listening (door closed)"
NOT_ON_LIST = ("faux-phone: this login is not on the node's list — "
               "[faux_phone] logins in daemon.toml")
NO_ANSWER = "faux-phone: the daemon did not answer in time"
FILES_NOTE = "[faux-phone] {n} file(s) from this turn were not delivered: no media on this page."


def socket_path() -> Path:
    """``<state dir>/faux-phone.sock`` — the daemon's own directory
    (``daemon_lifecycle.runtime_dir``), so both units of one user agree."""
    from xlii.daemon_lifecycle import runtime_dir

    return runtime_dir() / SOCKET_NAME


def sender_for(login: str) -> str:
    """The audit and dispatch identity of a page caller: ``faux-phone:<login>``."""
    return f"{FAUX_PHONE_SENDER_PREFIX}{(login or '').strip().lower()}"


def _clean(value: Any, limit: int = MAX_FIELD) -> str:
    s = str(value or "").strip()
    if any(ord(ch) < 32 for ch in s):
        return ""
    return s[:limit]


def parse_request(line: bytes | str) -> tuple[Optional[dict[str, Any]], str]:
    """One request line → ``({"login", "node", "addr", "text"}, "")`` or
    ``(None, why)``. Everything is bounded; a control character anywhere in a
    name empties it."""
    raw = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line or "")
    try:
        data = json.loads(raw or "null")
    except json.JSONDecodeError:
        return None, "not JSON"
    if not isinstance(data, dict):
        return None, "not an object"
    caller = data.get("caller")
    if not isinstance(caller, dict):
        return None, "no caller"
    login = _clean(caller.get("login"))
    if not login or " " in login:
        return None, "no login"
    text = str(data.get("text") or "").strip()
    if not text:
        return None, "nothing said"
    return {
        "login": login,
        "node": _clean(caller.get("node")),
        "addr": _clean(caller.get("addr"), 64),
        "text": text[:MAX_TEXT],
    }, ""


def login_allowed(login: str, logins: Any) -> bool:
    want = (login or "").strip().lower()
    return bool(want) and want in {str(x).strip().lower() for x in (logins or []) if str(x).strip()}


async def handle_request(req: Mapping[str, Any], *, daemon: Any) -> dict[str, Any]:
    """The daemon's side of one request. *daemon* is the live CommandDaemon
    (duck-typed: ``cfg.faux_phone_logins``, ``rate_limiter.check``,
    ``_dispatch``, ``_audit``, ``faux_phone_who``)."""
    login = str(req.get("login") or "")
    sender = sender_for(login)
    device = " ".join(x for x in (str(req.get("node") or ""), str(req.get("addr") or "")) if x)
    if not login_allowed(login, getattr(daemon.cfg, "faux_phone_logins", [])):
        daemon._audit(sender, None, f"faux-phone: refused login ({device or 'no device'})")
        return {"error": NOT_ON_LIST}
    daemon._audit(sender, None, f"faux-phone: {device or 'no device'}")
    ok, reason = daemon.rate_limiter.check(sender)
    if not ok:
        daemon._audit(sender, None, f"rate-limited: {reason}")
        return {"error": f"[daemon] {reason}"}
    text = str(req.get("text") or "")
    try:
        reply = await daemon._dispatch(sender, text)
    except Exception as e:  # noqa: BLE001 — the page gets the line the phone would
        logging.exception("faux-phone dispatch error")
        reply = f"[daemon] error: {type(e).__name__}: {e}"
        daemon._audit(sender, text, f"dispatch error: {e}")
    who = ""
    try:
        who = str(daemon.faux_phone_who() or "")
    except Exception:  # noqa: BLE001 — the name is a courtesy, never a gate
        who = ""
    return {"reply": str(reply or ""), "who": who}


async def _serve_one(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, daemon: Any) -> None:
    out: dict[str, Any]
    try:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=30)
        except (asyncio.LimitOverrunError, ValueError):
            line = b""
        req, why = parse_request(line) if line else (None, "empty request")
        if req is None:
            daemon._audit(f"{FAUX_PHONE_SENDER_PREFIX}?", None, f"faux-phone: bad request ({why})")
            out = {"error": f"faux-phone: bad request ({why})"}
        else:
            out = await handle_request(req, daemon=daemon)
    except asyncio.TimeoutError:
        out = {"error": "faux-phone: no request"}
    except Exception as e:  # noqa: BLE001 — one bad connection never takes the door down
        logging.exception("faux-phone door error")
        out = {"error": f"faux-phone: {type(e).__name__}"}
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
    """Open the socket (a stale one is removed) with owner-only permissions
    and answer requests on the daemon's loop. Returns the asyncio server."""
    sock = Path(path) if path is not None else socket_path()
    sock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if stat.S_ISSOCK(os.lstat(sock).st_mode):
            sock.unlink()
    except FileNotFoundError:
        pass

    async def _cb(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _serve_one(reader, writer, daemon=daemon)

    server = await asyncio.start_unix_server(_cb, path=str(sock), limit=MAX_LINE)
    os.chmod(sock, 0o600)
    logging.info("faux-phone door open at %s", sock)
    return server


async def ask(caller: Mapping[str, Any], text: str, *, path: Optional[Path] = None,
              timeout: float = DEFAULT_TIMEOUT_S) -> dict[str, Any]:
    """The page server's side: one request, one answer. A missing or refusing
    socket is ``{"error": DOOR_CLOSED}``; silence past *timeout* is
    ``{"error": NO_ANSWER}``."""
    sock = Path(path) if path is not None else socket_path()
    payload = json.dumps({"caller": {k: str(caller.get(k) or "") for k in ("login", "node", "addr")},
                          "text": str(text or "")}, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        reader, writer = await asyncio.open_unix_connection(path=str(sock), limit=MAX_LINE)
    except (FileNotFoundError, ConnectionRefusedError, PermissionError, OSError):
        return {"error": DOOR_CLOSED}
    try:
        writer.write(payload)
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
    except asyncio.TimeoutError:
        return {"error": NO_ANSWER}
    except (ConnectionError, OSError, asyncio.LimitOverrunError, ValueError):
        return {"error": DOOR_CLOSED}
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        data = json.loads(line.decode("utf-8", "replace") or "null")
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        return {"error": DOOR_CLOSED}
    return data


__all__ = ["DOOR_CLOSED", "NOT_ON_LIST", "NO_ANSWER", "ask", "faux_phone_login", "handle_request",
           "login_allowed", "parse_request", "sender_for", "serve_door", "socket_path"]
