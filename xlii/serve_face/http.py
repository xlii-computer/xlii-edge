"""``serve_face`` entry + static HTTP / WebSocket accept loop.

Extracted from the former ``xlii/serve_face.py`` god-file.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs

from xlii.serve_face.server import FaceServer
from xlii.serve_face.wire import (
    WireRenderer,
    _LOOPBACK,
    StreamGate,
    _WireFile,
    _is_scratch_desk_root,
    default_assets_dir,
)
from xlii.ws_protocol import handshake_error, handshake_payload, hello_message
from xlii.ws_server import _accept_key, _send_text, _watch_stdin


# Viewport below this (CSS px) counts as a phone hello hint when the client
# did not send an explicit ``view=``. Coarse pointer also counts. Desk is
# Bound header parsing to avoid slowloris/unbounded-header DoS during accept.
_HTTP_HEADER_READ_TIMEOUT_SECONDS = 10.0
_HTTP_MAX_HEADER_BYTES = 16 * 1024
# the default; grants never enter this function.
_PHONE_VIEWPORT_W = 700


def query_view(path: str) -> str:
    """``desk`` | ``phone`` | ``""`` from a request path's ``?view=``."""
    query = path.split("?", 1)[1] if "?" in path else ""
    vals = parse_qs(query, keep_blank_values=True).get("view") or []
    v = (vals[0] if vals else "").strip().lower()
    return v if v in ("desk", "phone") else ""


def query_flag(path: str, name: str) -> bool:
    """True when ``name`` is present as 1/true/yes on the query string."""
    query = path.split("?", 1)[1] if "?" in path else ""
    vals = parse_qs(query, keep_blank_values=True).get(name) or []
    v = (vals[0] if vals else "").strip().lower()
    return v in ("1", "true", "yes")


def derive_view_posture(
    *,
    client_view: str = "",
    viewport_w: int = 0,
    pointer: str = "",
    tauri: bool = False,
    boot_phone: bool = False,
) -> str:
    """Per-connection dress. Sitting/grant never enter.

    Precedence: Tauri → desk (always, no sniffing); explicit client ``view``
    (query, hello, or the visible override); hello hints (coarse pointer or
    narrow viewport); kiosk ``--view phone`` only when the client is silent;
    else desk.
    """
    if tauri:
        return "desk"
    v = (client_view or "").strip().lower()
    if v in ("desk", "phone"):
        return v
    spoke = False
    ptr = (pointer or "").strip().lower()
    if ptr in ("coarse", "fine"):
        spoke = True
        if ptr == "coarse":
            return "phone"
    try:
        width = int(viewport_w or 0)
    except (TypeError, ValueError):
        width = 0
    if width > 0:
        spoke = True
        if width < _PHONE_VIEWPORT_W:
            return "phone"
    if spoke:
        return "desk"
    return "phone" if boot_phone else "desk"

# ---------------------------------------------------------------- HTTP static


_CONTENT_TYPES = {".html": "text/html; charset=utf-8",
                  ".css": "text/css; charset=utf-8",
                  ".js": "text/javascript; charset=utf-8",
                  ".webm": "video/webm",
                  ".png": "image/png",
                  ".svg": "image/svg+xml",
                  ".jpg": "image/jpeg",
                  ".jpeg": "image/jpeg",
                  ".webp": "image/webp",
                  ".gif": "image/gif",
                  ".woff2": "font/woff2",
                  ".webmanifest": "application/manifest+json",
                  ".toml": "application/toml; charset=utf-8"}


_NO_STORE = "Cache-Control: no-store\r\n"


def _with_no_store(extra: str) -> str:
    """Loopback used to omit Cache-Control, so browsers kept letter-stamp CSS."""
    if "Cache-Control:" in extra:
        return extra
    return _NO_STORE + extra


def _http_bytes(
    conn: socket.socket,
    status: str,
    body: bytes,
    ctype: str,
    *,
    extra: str = "",
) -> None:
    extra = _with_no_store(extra)
    conn.sendall(
        (f"HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\n"
         f"Content-Length: {len(body)}\r\n{extra}"
         "Connection: close\r\n\r\n").encode()
        + body
    )


def _serve_static(
    conn: socket.socket,
    path: str,
    assets_dir: Optional[Path],
    *,
    extra: str = "",
    view_phone: bool = False,
    dress: Optional[dict] = None,
) -> None:
    """Plain-HTTP side of the socket: the face page itself. Ungated on
    loopback — the assets are the same public bytes the wheel ships; the WS
    is what the token protects. The tailnet glass listener WhoIs-gates
    before calling this."""
    clean = path.split("?", 1)[0]
    if assets_dir is None or not assets_dir.is_dir():
        body = b"face assets not installed\n"
        _http_bytes(conn, "404 Not Found", body, "text/plain; charset=utf-8", extra=extra)
        return
    if clean in ("/", "/index.html"):
        target = assets_dir / "index.html"
    else:
        # Any other path resolves inside the assets dir — the SAME layout the
        # Tauri webview serves at its root, so index.html's relative links
        # (css/…, js/…, vendor/…) work identically on both surfaces.
        target = (assets_dir / clean.lstrip("/")).resolve()
        try:
            target.relative_to(assets_dir.resolve())
        except ValueError:
            _http_bytes(conn, "403 Forbidden", b"", "text/plain", extra=extra)
            return
    if not target.is_file():
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return
    body = target.read_bytes()
    if target.name == "index.html":
        attrs = ' data-view="phone"' if view_phone else ""
        attrs += _dress_attrs(dress)
        if attrs:
            body = body.replace(b'<html lang="en"', ('<html lang="en"' + attrs).encode(), 1)
        body = _curtain_image(body, (dress or {}).get("splash"))
    ctype = _CONTENT_TYPES.get(target.suffix.lower()) or (
        mimetypes.guess_type(target.name)[0] or "application/octet-stream")
    _http_bytes(conn, "200 OK", body, ctype, extra=extra)


# The page arrives already dressed in the owner's saved look (face-launch-
# curtain, 2026-10-01): the face reads these before its own storage, so the
# first paint under the curtain is theirs instead of the stock face changing
# into it. Only plain tokens and small ints ever reach the attribute.
_DRESS_KEYS = {"skin": "data-skin", "hub_side": "data-hub-side", "bold": "data-bold",
               "bg": "data-bg", "hub_open": "data-hub-open", "hub_w": "data-hub-w",
               "split": "data-split", "backdrop": "data-backdrop"}


def _dress_attrs(dress: Optional[dict]) -> str:
    if not dress:
        return ""
    import re

    out = []
    for key, attr in _DRESS_KEYS.items():
        val = dress.get(key)
        if val is None or val == "":
            continue
        sval = str(val)
        if not re.fullmatch(r"[A-Za-z0-9:_-]{1,40}", sval):
            continue
        out.append(f' {attr}="{sval}"')
    return "".join(out)


_CURTAIN_IMG = b'<img id="curtain-img" src="" alt="" draggable="false" hidden>'


def _curtain_image(body: bytes, name: Optional[str]) -> bytes:
    """Point the launch curtain at this launch's splash (``/splash/<name>``,
    or a cast pick's own ``/look/<seat>/talk`` — seat-look L4), or leave it
    hidden — black and "loading…" — when there is none."""
    from xlii.serve_face.splash import splash_src

    src = splash_src(name or "")
    if not src:
        return body
    src = src.replace('"', "").replace("\\", "")
    tag = f'<img id="curtain-img" src="{src}" alt="" draggable="false">'.encode()
    return body.replace(_CURTAIN_IMG, tag, 1)


def _serve_splash(conn: socket.socket, path: str, *, extra: str = "") -> bool:
    """``/splash/<name>`` → the image from the owner's splash folder. True
    when the request was for it. A name that is not a plain image file there
    is a 404 — never a path."""
    clean = path.split("?", 1)[0]
    if not clean.startswith("/splash/"):
        return False
    from urllib.parse import unquote

    from xlii.serve_face.splash import splash_file

    p = splash_file(unquote(clean[len("/splash/"):]))
    if p is None:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    ctype = _CONTENT_TYPES.get(p.suffix.lower()) or "application/octet-stream"
    _http_bytes(conn, "200 OK", p.read_bytes(), ctype, extra=extra)
    return True


def _serve_look(conn: socket.socket, path: str, *, extra: str = "") -> bool:
    """``/look/<seat>/<icon|talk|lab>[@32|64|256]`` — a roster seat's own
    image from its look folder (seat_look.look_file). True when the request
    was for it. The path is never taken from the request: anything else is
    a 404."""
    clean = path.split("?", 1)[0]
    if not clean.startswith("/look/"):
        return False
    from xlii.seat_look import look_file

    parts = clean[len("/look/"):].split("/")
    p = look_file(parts[0], parts[1]) if len(parts) == 2 else None
    if p is None:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    ctype = _CONTENT_TYPES.get(p.suffix.lower()) or "application/octet-stream"
    try:
        body = p.read_bytes()
    except OSError:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    _http_bytes(conn, "200 OK", body, ctype, extra=extra)
    return True


def _serve_delivered(
    conn: socket.socket, path: str, server: Any, *, extra: str = "", mode: str = "full",
) -> bool:
    """``/delivered/<save_id>`` — a file card's file as a browser download,
    for a remote (glass) face whose Save cannot copy onto its own device
    (owner, 2026-10-12). Served only behind the glass grant, never to a
    preview grant (pictures to look at, nothing to take away: 403), and only
    the file this server holds for that card (``held_save``): the path is
    never taken from the request, the file is opened without following a link
    and must be a regular file, and a stand-in source must still hash to what
    was sent. Anything else is a 404. True when the request was for it."""
    clean = path.split("?", 1)[0]
    if not clean.startswith("/delivered/"):
        return False
    import hashlib
    import stat as _stat
    from urllib.parse import quote

    if str(mode or "full") == "preview":
        _http_bytes(conn, "403 Forbidden", b"", "text/plain", extra=extra)
        return True
    sid = clean[len("/delivered/"):]
    held = getattr(server, "held_save", None)
    got = held(sid) if callable(held) and sid and "/" not in sid else None
    fd = -1
    if got is not None:
        p, expect = got
        try:
            fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            st = os.fstat(fd)
            if not _stat.S_ISREG(st.st_mode):
                raise OSError("not a regular file")
            if expect is not None:
                h = hashlib.sha256()
                n = 0
                while True:
                    chunk = os.read(fd, 1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    n += len(chunk)
                if (n, h.hexdigest()) != tuple(expect):
                    raise OSError("changed since it was sent")
                os.lseek(fd, 0, os.SEEK_SET)
        except OSError:
            if fd >= 0:
                os.close(fd)
            fd = -1
    if fd < 0:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    size = st.st_size
    ascii_name = "".join(c if c.isascii() and c.isprintable() and c not in '"\\;' else "_" for c in p.name)
    with os.fdopen(fd, "rb") as fh:
        conn.sendall((
            "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
            f"Content-Disposition: attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(p.name, safe='')}\r\n"
            f"Content-Length: {size}\r\n{_with_no_store(extra)}"
            "Connection: close\r\n\r\n").encode())
        sent = 0
        while sent < size:
            chunk = fh.read(min(1 << 20, size - sent))
            if not chunk:
                break
            conn.sendall(chunk)
            sent += len(chunk)
    return True


_RANGE = re.compile(r"bytes=(\d*)-(\d*)")


def _byte_range(header: str, size: int) -> "Optional[tuple[int, int]]":
    """``(first, last)`` for one ``bytes=`` range within *size*; None for no
    header; ``(-1, -1)`` for one this route cannot answer (several ranges, out
    of the file)."""
    h = (header or "").strip()
    if not h:
        return None
    m = _RANGE.fullmatch(h)
    if not m or (not m.group(1) and not m.group(2)) or size <= 0:
        return (-1, -1)
    if not m.group(1):                               # bytes=-N: the last N bytes
        n = int(m.group(2))
        return (max(0, size - n), size - 1) if n > 0 else (-1, -1)
    first = int(m.group(1))
    last = int(m.group(2)) if m.group(2) else size - 1
    if first >= size or last < first:
        return (-1, -1)
    return first, min(last, size - 1)


def _serve_media(
    conn: socket.socket, path: str, server: Any, headers: "dict[str, str]", *,
    extra: str = "", mode: str = "full",
) -> bool:
    """``/media/<save_id>`` — a video card's file played inline (productions
    P2): ``video/*``, ``Accept-Ranges`` and one ``Range`` per request, so the
    player seeks. The same held-file rule as ``/delivered/``: only the file
    this server put on that card, opened without following a link, a regular
    file, a video suffix; a stand-in source (its delivered copy gone) is not
    played. A preview grant is refused, as it is for downloads. True when the
    request was for it."""
    clean = path.split("?", 1)[0]
    if not clean.startswith("/media/"):
        return False
    import stat as _stat

    from xlii.serve_face.wire import VIDEO_MIME

    if str(mode or "full") == "preview":
        _http_bytes(conn, "403 Forbidden", b"", "text/plain", extra=extra)
        return True
    sid = clean[len("/media/"):]
    held = getattr(server, "held_save", None)
    got = held(sid) if callable(held) and sid and "/" not in sid else None
    fd = -1
    if got is not None and got[1] is None and got[0].suffix.lower() in VIDEO_MIME:
        try:
            fd = os.open(got[0], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            st = os.fstat(fd)
            if not _stat.S_ISREG(st.st_mode):
                raise OSError("not a regular file")
        except OSError:
            if fd >= 0:
                os.close(fd)
            fd = -1
    if fd < 0:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    size = st.st_size
    rng = _byte_range(headers.get("range", ""), size)
    if rng == (-1, -1):
        os.close(fd)
        conn.sendall((f"HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{size}\r\n"
                      f"Content-Length: 0\r\n{_with_no_store(extra)}Connection: close\r\n\r\n").encode())
        return True
    first, last = rng if rng is not None else (0, size - 1)
    length = max(0, last - first + 1)
    status = "206 Partial Content" if rng is not None else "200 OK"
    span = f"Content-Range: bytes {first}-{last}/{size}\r\n" if rng is not None else ""
    with os.fdopen(fd, "rb") as fh:
        conn.sendall((
            f"HTTP/1.1 {status}\r\nContent-Type: {VIDEO_MIME[got[0].suffix.lower()]}\r\n"
            f"Content-Disposition: inline\r\nAccept-Ranges: bytes\r\n{span}"
            f"Content-Length: {length}\r\n{_with_no_store(extra)}"
            "Connection: close\r\n\r\n").encode())
        fh.seek(first)
        sent = 0
        while sent < length:
            chunk = fh.read(min(1 << 20, length - sent))
            if not chunk:
                break
            conn.sendall(chunk)
            sent += len(chunk)
    return True


def _serve_backdrop(conn: socket.socket, path: str, server: Any, *, extra: str = "") -> bool:
    """``/backdrop/<pairing>/<talk|lab>`` — the one image that pairing names
    in config (backdrops.backdrop_file). True when the request was for it.
    The path is never taken from the request: anything else is a 404."""
    clean = path.split("?", 1)[0]
    if not clean.startswith("/backdrop/"):
        return False
    from xlii.serve_face.backdrops import backdrop_file

    parts = clean[len("/backdrop/"):].split("/")
    cfg = getattr(getattr(server, "state", None), "cfg", None)
    p = backdrop_file(parts[0], parts[1], cfg) if len(parts) == 2 else None
    if p is None:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    ctype = _CONTENT_TYPES.get(p.suffix.lower()) or "application/octet-stream"
    try:
        body = p.read_bytes()
    except OSError:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    _http_bytes(conn, "200 OK", body, ctype, extra=extra)
    return True


def _serve_skins(conn: socket.socket, path: str, *, extra: str = "") -> bool:
    """Read-only pack route. True when the request was for ``/skins/``.

    Door-tier TailnetDoor never calls this (404s first). Glass tier WhoIs-
    gates, then serves. Traversal, bad extensions, and oversize files 404.
    """
    clean = path.split("?", 1)[0]
    if clean != "/skins/catalog" and not clean.startswith("/skins/"):
        return False
    from xlii.skin_packs import catalog_entries, resolve_pack_file

    if clean in ("/skins/catalog", "/skins/catalog.json"):
        body = json.dumps({"skins": catalog_entries()}, separators=(",", ":")).encode()
        _http_bytes(conn, "200 OK", body, "application/json", extra=extra)
        return True
    rest = clean[len("/skins/"):]
    if "/" not in rest:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    name, rel = rest.split("/", 1)
    target = resolve_pack_file(name, rel)
    if target is None:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    try:
        body = target.read_bytes()
    except OSError:
        _http_bytes(conn, "404 Not Found", b"", "text/plain", extra=extra)
        return True
    ctype = _CONTENT_TYPES.get(target.suffix.lower()) or (
        mimetypes.guess_type(target.name)[0] or "application/octet-stream")
    _http_bytes(conn, "200 OK", body, ctype, extra=extra)
    return True


_MAX_HTTP_BODY_BYTES = 1024 * 1024  # 1 MiB hard cap for request bodies.


def _read_http_body(request: bytes, conn: socket.socket, headers: dict[str, str]) -> bytes:
    raw_clen = headers.get("content-length")
    try:
        clen = int(raw_clen) if raw_clen is not None else 0
    except (TypeError, ValueError):
        return b""
    if clen < 0 or clen > _MAX_HTTP_BODY_BYTES:
        return b""
    leftover = (
        request.split(b"\r\n\r\n", 1)[1]
        if b"\r\n\r\n" in request else b""
    )
    body = bytearray(leftover[:clen])
    while len(body) < clen:
        chunk = conn.recv(min(65536, clen - len(body)))
        if not chunk:
            break
        body.extend(chunk)
    return bytes(body[:clen])


# ------------------------------------------------------------------ the server


def _handle_connection(
    conn: socket.socket,
    *,
    token: str,
    server: FaceServer,
    on_tailnet_bind: bool = False,
    remote_only: bool = False,
    grants: Any = None,
) -> None:
    with conn:
        request = bytearray()
        old_timeout = conn.gettimeout()
        conn.settimeout(_HTTP_HEADER_READ_TIMEOUT_SECONDS)
        try:
            while b"\r\n\r\n" not in request:
                if len(request) >= _HTTP_MAX_HEADER_BYTES:
                    conn.sendall(
                        b"HTTP/1.1 431 Request Header Fields Too Large\r\n"
                        b"Connection: close\r\n"
                        b"Content-Length: 0\r\n\r\n"
                    )
                    return
                remaining = _HTTP_MAX_HEADER_BYTES - len(request)
                chunk = conn.recv(min(4096, remaining))
                if not chunk:
                    return
                request.extend(chunk)
        except socket.timeout:
            conn.sendall(
                b"HTTP/1.1 408 Request Timeout\r\n"
                b"Connection: close\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
            return
        finally:
            conn.settimeout(old_timeout)
        request = bytes(request)
        head = request.decode(errors="replace")
        request_line = head.split("\r\n", 1)[0]
        headers = {
            line.split(":", 1)[0].strip().lower(): line.split(":", 1)[1].strip()
            for line in head.split("\r\n")[1:]
            if ":" in line
        }
        parts = request_line.split(" ")
        method = parts[0] if parts else "GET"
        path = parts[1] if len(parts) > 1 else "/"
        try:
            peer = conn.getpeername()
        except OSError:
            peer = None

        from xlii.serve_face.glass import SECURITY_HEADER_BLOCK, sitting_tier

        glass = bool(on_tailnet_bind) and (not remote_only) and sitting_tier() == "glass"
        # Dress from THIS request's facts — never leftover view_posture of
        # another client, never the sitting/grant (those are ACCESS).
        boot_phone = bool(getattr(server, "_boot_view_phone", False))
        client_view = query_view(path)
        phone = derive_view_posture(
            client_view=client_view,
            tauri=query_flag(path, "tauri"),
            boot_phone=boot_phone,
        ) == "phone"

        if "websocket" not in headers.get("upgrade", "").lower():
            route = path.split("?", 1)[0]
            if route in ("/remote-turn", "/remote"):
                body = _read_http_body(request, conn, headers)
                from xlii.face_remote import handle_http_remote_turn

                status, payload, ctype = handle_http_remote_turn(
                    method=method, path=path, headers=headers, body=body,
                    token=token, server=server,
                    peer=peer, on_tailnet_bind=on_tailnet_bind,
                )
                extra = SECURITY_HEADER_BLOCK if glass else ""
                conn.sendall((
                    f"HTTP/1.1 {status} {'OK' if status == 200 else 'ERR'}\r\n"
                    f"Content-Type: {ctype}\r\n"
                    f"Content-Length: {len(payload)}\r\n"
                    f"{extra}"
                    "Connection: close\r\n\r\n"
                ).encode() + payload)
                return
            if on_tailnet_bind and not glass:
                conn.sendall(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
                return
            if glass:
                _handle_glass_http(
                    conn, method=method, path=path, headers=headers,
                    request=request, peer=peer, server=server, grants=grants,
                )
                return
            if _serve_skins(conn, path):
                return
            if _serve_splash(conn, path):
                return
            if _serve_backdrop(conn, path, server):
                return
            if _serve_look(conn, path):
                return
            # a take plays on its card (productions P2): the held file, by its card's id
            if _serve_media(conn, path, server, headers):
                return
            dress = None
            try:
                dress = server.face_dress() if hasattr(server, "face_dress") else None
                if dress is not None and path.split("?", 1)[0] in ("/", "/index.html"):
                    from urllib.parse import parse_qs, urlsplit

                    from xlii.serve_face.splash import pick_splash

                    asked = (parse_qs(urlsplit(path).query).get("splash") or [""])[0]
                    dress["splash"] = pick_splash(asked)
            except Exception:  # noqa: BLE001 — an undressed page is the old page
                dress = None
            _serve_static(
                conn, path, server.assets_dir, view_phone=phone, dress=dress,
            )
            return

        if on_tailnet_bind and not glass:
            conn.sendall(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
            return

        glass_grant = None
        if glass:
            glass_grant = _glass_grant(headers, peer, grants)
            if glass_grant is None:
                _http_bytes(
                    conn, "403 Forbidden", b"need grant\n",
                    "text/plain; charset=utf-8", extra=SECURITY_HEADER_BLOCK,
                )
                return
        else:
            query = path.split("?", 1)[1] if "?" in path else ""
            params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            if not secrets.compare_digest(params.get("token", ""), token):
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\nbad token\r\n")
                return
        client_key = headers.get("sec-websocket-key", "")
        if not client_key:
            conn.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\nwebsocket only\r\n")
            return
        conn.sendall((
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {_accept_key(client_key)}\r\n\r\n"
        ).encode())

        # Real tailnet glass (grant present) → attach_glass_client (ACCESS).
        # Dress is applied after attach from this connection's hello facts;
        # ``--view phone`` is a silent-client kiosk default only.
        attached = (
            server.attach_glass_client(conn, grant=glass_grant) if glass
            else server.attach_client(conn)
        )
        if not attached:
            with server._send_lock:
                _send_text(conn, json.dumps(
                    {"type": "error",
                     "message": "another client is mid-turn on this session"},
                    separators=(",", ":")))
            try:
                conn.close()
            except OSError:
                pass  # the refused connection may already be reset by the peer; nothing left to close
            return

        dress = server.apply_view_posture(
            client_view=client_view,
            tauri=query_flag(path, "tauri"),
            resend=False,
        )
        phone = dress == "phone"
        server.send(hello_message(
            session_id=server._wire_session_id,
            view_posture=dress,
            tailnet_glass=glass,
            resumed=server._had_client,
        ))
        server._had_client = True
        try:
            server._replay_owner_asks()   # open durable-job asks land on this tape too (J3)
        except Exception:  # noqa: BLE001 — chrome must never kill a connect
            pass
        if phone:
            try:
                from xlii.serve_face.glass import phone_open_dual

                phone_open_dual(server)
            except Exception:
                pass  # the phone dual-pane open is a convenience; the glass still serves single-pane
        server._apply_workbench_chrome()  # quick-launch pack chrome (not posture)
        server.send(server.mode_state())
        server.send(server.chrome_state())  # F1: the HUD rail + surface door
        try:
            server._emit_focus_state(even_empty=False)
        except Exception:  # noqa: BLE001
            pass
        try:
            server.send(server.command_catalog())  # slash popup — chat-safe in [M]
        except Exception:  # noqa: BLE001 — catalog is a nicety; never block connect
            pass
        try:
            server.send(server.plugin_catalog())  # M2.1: Plugins menu
        except Exception:  # noqa: BLE001
            pass
        try:
            server.send(server.workbench_catalog())  # Workbench menu packs
        except Exception:  # noqa: BLE001
            pass
        try:
            server.send(server.console_catalog())  # Commands → System/Network/…
        except Exception:  # noqa: BLE001
            pass
        try:
            server.send(server.pane_catalog())
        except Exception:  # noqa: BLE001
            pass
        server.deck.send_snapshot()  # B1: the workbench's pane strip, when any
        if not getattr(server, "_restock_notice_sent", False):
            server._restock_notice_sent = True
            try:
                from xlii.seat_restock import stock_restock_notice

                restock_note = stock_restock_notice()
                if restock_note:
                    server.send({"type": "meta_message", "level": "info", "text": restock_note})
            except Exception:  # noqa: BLE001 — notice never blocks connect
                pass
        # panel-hub H2: the hub's rows ride slot_state, which until now went
        # out only on a slot change — a fresh client that pressed F2 before
        # any change opened an empty sidebar. Send the occupancy at connect.
        try:
            server.deck.send_slots()
        except Exception:  # noqa: BLE001 — chrome must never kill a connect
            pass
        try:
            server.note_open_stream(getattr(server.state, "project", None))
            server._stream_live = server.live_stream_id()
        except Exception:  # noqa: BLE001 — catalog can start empty
            pass
        server.sync_stream()  # Face tape = this project's parked history
        try:
            # A gate raised while no client was attached (or mid-handshake,
            # when sends drop) is asked again on this one.
            server.confirm.resend_pending()
        except Exception:  # noqa: BLE001 — a re-ask never blocks a connect
            pass
        try:
            server._emit_resume_meta_from_disk()
        except Exception:  # noqa: BLE001
            pass
        # three-faces Q5: one-line home door welcome on scratch desks
        try:
            from xlii.status import surface_axis

            if surface_axis(server.state) == "scratch":
                from xlii.project_paths import user_home

                home = str(user_home())
                server.send({
                    "type": "meta_message",
                    "text": f"Home — shell at {home} · config "
                            f"~/.xlii/scratch/home · never-sync · chat [M] · "
                            "switch into a project when ready",
                    "level": "info",
                })
        except Exception:  # noqa: BLE001 — welcome line is optional chrome
            pass
        # The first-run hint (onboard-lifecycle I3): /onboard as a proposal row
        # with "not now", on the desk only, while no interview is on record.
        if not glass:
            try:
                from xlii.config import GlobalConfig
                from xlii.onboard_interview import HINT_TEXT, hint_due

                if hint_due(GlobalConfig.load()):
                    server.send({"type": "proposal", "line": "/onboard", "by": "xlii",
                                 "preview": HINT_TEXT.split(" — ", 1)[1], "dismiss": "/onboard hide"})
            except Exception:  # noqa: BLE001 — a hint never blocks a connect
                pass
        # The connect sequence is done — chrome, panels, hub rows, the tape's
        # history. The launch curtain lifts on THIS, not on the first
        # chrome_state: that arrives in milliseconds, before the slow parts,
        # and the curtain was a half-second blip over nothing (owner,
        # 2026-10-01). Messages arrive in order, so all of the above is drawn.
        try:
            server.send({"type": "boot_done"})
        except Exception:  # noqa: BLE001
            pass
        server.reader(
            conn,
            conn_glass=glass,
            grant_mode=str(getattr(glass_grant, "mode", "") or "full"),
        )  # runs until disconnect/shutdown


def _handle_glass_http(
    conn: socket.socket,
    *,
    method: str,
    path: str,
    headers: dict[str, str],
    request: bytes,
    peer: Any,
    server: FaceServer,
    grants: Any,
) -> None:
    """WhoIs every request; pairing page until a sitting-bound grant exists."""
    from xlii.face_remote import auth_tailnet_peer
    from xlii.serve_face.glass import (
        SECURITY_HEADER_BLOCK,
        cookie_value,
        form_code,
        pairing_html,
        set_cookie_header,
        sitting_id,
        spend_webcode,
    )

    if grants is None:
        _http_bytes(
            conn, "403 Forbidden", b"forbidden\n",
            "text/plain; charset=utf-8", extra=SECURITY_HEADER_BLOCK,
        )
        return
    device, denied = auth_tailnet_peer(peer, rate_limit=False)
    if denied is not None:
        _http_bytes(
            conn, "403 Forbidden", b"forbidden\n",
            "text/plain; charset=utf-8", extra=SECURITY_HEADER_BLOCK,
        )
        return

    route = path.split("?", 1)[0]
    query = path.split("?", 1)[1] if "?" in path else ""
    params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
    now = time.time()

    if method == "POST" and route == "/pair":
        body = _read_http_body(request, conn, headers)
        code = form_code(body)
        grant, err = spend_webcode(
            grants, code=code, device=device, remote=device, now=now,
        )
        if grant is None:
            _http_bytes(
                conn, "403 Forbidden",
                pairing_html(error=err or "bad code"),
                "text/html; charset=utf-8", extra=SECURITY_HEADER_BLOCK,
            )
            return
        extra = set_cookie_header(grant.token) + SECURITY_HEADER_BLOCK
        conn.sendall(
            b"HTTP/1.1 302 Found\r\nLocation: /\r\n"
            + extra.encode()
            + b"Content-Length: 0\r\nConnection: close\r\n\r\n"
        )
        return

    sid = sitting_id()
    grant = grants.valid(cookie_value(headers), device=device, sitting_id=sid) if grants else None
    if grant is None:
        prefills = params.get("code") or ""
        _http_bytes(
            conn, "200 OK", pairing_html(code=prefills),
            "text/html; charset=utf-8", extra=SECURITY_HEADER_BLOCK,
        ) if route in ("/", "/index.html", "/pair") else _http_bytes(
            conn, "403 Forbidden", b"need grant\n",
            "text/plain; charset=utf-8", extra=SECURITY_HEADER_BLOCK,
        )
        return
    if _serve_skins(conn, path, extra=SECURITY_HEADER_BLOCK):
        return
    # a file card's Save on a remote face: the browser downloads that file
    if _serve_delivered(conn, path, server, extra=SECURITY_HEADER_BLOCK,
                        mode=str(getattr(grant, "mode", "") or "full")):
        return
    if _serve_media(conn, path, server, headers, extra=SECURITY_HEADER_BLOCK,
                    mode=str(getattr(grant, "mode", "") or "full")):
        return
    # the owner's own images paint on glass too (seat-look L3): both routes serve
    # only what config or a roster seat's look folder names, behind the grant
    if _serve_backdrop(conn, path, server, extra=SECURITY_HEADER_BLOCK):
        return
    if _serve_look(conn, path, extra=SECURITY_HEADER_BLOCK):
        return
    _serve_static(
        conn, path, server.assets_dir,
        extra=SECURITY_HEADER_BLOCK,
        view_phone=query_view(path) == "phone",
    )


def _glass_grant(headers: dict[str, str], peer: Any, grants: Any) -> Any:
    from xlii.face_remote import auth_tailnet_peer
    from xlii.serve_face.glass import cookie_value, sitting_id

    device, denied = auth_tailnet_peer(peer, rate_limit=False)
    if denied is not None or grants is None:
        return None
    return grants.valid(
        cookie_value(headers), device=device, sitting_id=sitting_id(),
    )


class TailnetDoor:
    """Second listener on the tailnet IP. Lives only while a sitting is open.

    Loopback Face serves the UI. Sitting tier ``door`` (default) answers
    only ``/remote-turn``; ``glass`` (``/remote-control open --glass``)
    serves assets, skins, and a grant-gated WebSocket.
    """

    def __init__(self, *, token: str, server: FaceServer, port: int) -> None:
        from xlii.serve_face.glass import GlassGrantStore

        self.token = token
        self.server = server
        self.port = port
        self.grants = GlassGrantStore()
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.bound: Optional[tuple[str, int]] = None
        # Live accepted sockets (HTTP + WS). Listener stop alone leaves
        # per-connection reader threads streaming — track and kill on drop.
        self._live_lock = threading.Lock()
        self._live_conns: set[socket.socket] = set()
        self._active_sitting_id = ""
        self._active_sitting_tier = "door"

    def sync(self) -> None:
        from xlii.face_remote import sitting_allows_remote
        from xlii.serve_face.glass import sitting_id, sitting_tier

        want = sitting_allows_remote()
        sid = sitting_id() if want else ""
        tier = sitting_tier() if want else "door"
        with self._lock:
            if want and self._sock is None:
                self._start_locked()
                if self._sock is not None:
                    self._active_sitting_id = sid
                    self._active_sitting_tier = tier
            elif want and self._sock is not None:
                if (sid != self._active_sitting_id
                        or tier != self._active_sitting_tier):
                    self.grants.drop_all()
                    self._kill_live_conns()
                    self._active_sitting_id = sid
                    self._active_sitting_tier = tier
            elif not want and self._sock is not None:
                self.grants.drop_all()
                self._kill_live_conns()
                self._stop_locked()
                self._active_sitting_id = ""
                self._active_sitting_tier = "door"

    def close(self) -> None:
        deck = getattr(self.server, "_deck", None)
        if deck is not None:
            try:
                deck.save_views()  # panel-hub H0: panes remember where they were
            except Exception:  # noqa: BLE001 — teardown never raises
                pass
        with self._lock:
            self._kill_live_conns()
            self._stop_locked()

    def _track_conn(self, conn: socket.socket) -> None:
        with self._live_lock:
            self._live_conns.add(conn)

    def _untrack_conn(self, conn: socket.socket) -> None:
        with self._live_lock:
            self._live_conns.discard(conn)

    def _kill_live_conns(self) -> None:
        """Close every accepted connection — mid-WS drop must die, not linger."""
        with self._live_lock:
            conns = list(self._live_conns)
            self._live_conns.clear()
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # the peer may already have half-closed; shutdown on a dead socket is expected here
            try:
                c.close()
            except OSError:
                pass  # the socket may already be closed by the peer; nothing left to close

    def _start_locked(self) -> None:
        from xlii.tailnet import self_status

        st = self_status()
        if st is None or not st.up or not st.ipv4:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((st.ipv4, self.port))
        except OSError as e:
            print(
                f"serve-face: tailnet door bind {st.ipv4}:{self.port} failed "
                f"({e.strerror or e})",
                file=sys.stderr,
            )
            sock.close()
            return
        sock.listen(4)
        sock.settimeout(0.5)
        self._sock = sock
        self._stop.clear()
        self.bound = sock.getsockname()[:2]
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()
        name = st.dns_name or st.node_name or st.ipv4
        from xlii.serve_face.glass import sitting_tier

        if sitting_tier() == "glass":
            print(
                f"serve-face: tailnet glass http://{name}:{self.bound[1]}/",
                file=sys.stderr,
            )
        else:
            print(
                f"serve-face: tailnet door http://{name}:{self.bound[1]}/remote-turn",
                file=sys.stderr,
            )

    def _stop_locked(self) -> None:
        self._stop.set()
        sock = self._sock
        thread = self._thread
        self._sock = None
        self._thread = None
        self.bound = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                # Best-effort teardown: socket may already be closed or not connected.
                pass
            try:
                sock.close()
            except OSError:
                # Best-effort teardown: close errors during shutdown are non-fatal.
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _accept(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._track_conn(conn)
            threading.Thread(
                target=self._serve_one,
                args=(conn,),
                daemon=True,
            ).start()

    def _serve_one(self, conn: socket.socket) -> None:
        try:
            _handle_connection(
                conn,
                token=self.token,
                server=self.server,
                on_tailnet_bind=True,
                grants=self.grants,
            )
        finally:
            self._untrack_conn(conn)


def _show_running_face() -> bool:
    """Ask the face already open on this machine to show its window (its
    door's ``show``); True when it did."""
    try:
        from xlii import face_door

        for out in face_door.request({"show": True}, timeout=5.0):
            if out.get("done"):
                return bool(out.get("ok"))
    except Exception:  # noqa: BLE001 — an older face, no door: the refusal stands
        return False
    return False


def _emit_handshake_failure(msg: str, *, handshake: bool) -> None:
    """Stderr always; stdout JSON only in --handshake so Tauri can stop spinning."""
    print(f"serve-face: {msg}", file=sys.stderr)
    if handshake:
        print(json.dumps(handshake_error(msg), separators=(",", ":")), flush=True)


def serve_face(
    root: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    token: Optional[str] = None,
    handshake: bool = False,
    yolo: bool = False,
    force: bool = False,
    replace_instance: bool = False,
    expose: bool = False,
    assets_dir: Optional[Path] = None,
    on_bound: Optional[Callable[[int], None]] = None,
    on_server: Optional[Callable[["FaceServer"], None]] = None,
    boot: Any = None,
    view: str = "desk",
    onion_fronted: bool = False,
) -> int:
    """Run the face server over one live session until stdin closes (handshake
    mode), the client sends ``/exit``, or interrupt.

    ``boot`` (tests/embedders) injects a pre-built CodeSession-shaped object
    and skips ``build_code_session``. ``on_bound`` fires with the real port
    after ``listen()`` — the race-free readiness signal (same contract as
    ``serve_ws``). ``on_server`` hands the embedder the live FaceServer so it
    can trigger a shutdown (tests MUST — an abandoned server keeps the confirm
    hook + active_session swapped for the whole process)."""
    import xlii.tools as _tools
    from xlii import active_session as _active_session
    from xlii.outbox import grant_local_outbox, release_local_outbox

    assets = assets_dir if assets_dir is not None else default_assets_dir()

    own_boot = boot is None
    if boot is None:
        try:
            from xlii.panic_mail import check_on_wake

            r = check_on_wake()
            if r.status == "kill":
                _emit_handshake_failure("panic kill — not starting", handshake=handshake)
                return 1
            if r.status == "destroy_run":
                _emit_handshake_failure("panic destroy — not starting", handshake=handshake)
                return 1
        except Exception:
            # panic-mail is an optional guard: if the check itself fails, boot
            # proceeds rather than bricking the surface.
            pass

    from xlii.bind_posture import bind_advisory, prepare_bind

    host, refused = prepare_bind(host, expose=expose, surface="serve-face")
    if refused:
        _emit_handshake_failure(refused, handshake=handshake)
        return 1

    # proposals/onion-rung.md O4: an onion in front of a loopback port is an
    # exposure — said out loud, and refused when no live onion fronts it.
    from xlii import onion_door

    onion_door.set_fronted(None)
    if onion_fronted:
        if host not in _LOOPBACK:
            _emit_handshake_failure("--onion-fronted binds loopback only: tor forwards to "
                                    "127.0.0.1, so --host/--expose is not this door", handshake=handshake)
            return 1
        onion_host, why = onion_door.verify(port)
        if not onion_host:
            _emit_handshake_failure(f"--onion-fronted refused: {why}", handshake=handshake)
            return 1
        onion_door.set_fronted(onion_host, port)
        print(f"serve-face: onion door {onion_host} → 127.0.0.1:{port} "
              "(transport: onion; a sitting cannot be bound to one device on it)", file=sys.stderr)

    if host not in _LOOPBACK:
        print(
            f"serve-face: WARNING binding {host} (non-localhost) — token auth is "
            "mandatory but the port is still a remote shell. Use tailnet/private "
            "interfaces only.",
            file=sys.stderr,
        )
        note = bind_advisory(host)
        if note:
            print(f"serve-face: WARNING {note}", file=sys.stderr)

    # The wire console exists before any client: sends just drop until one
    # attaches (mode_state on connect covers the catch-up).
    server_box: list[FaceServer] = []

    def _send(obj: dict[str, Any]) -> None:
        if server_box:
            server_box[0].send(obj)

    from rich.console import Console
    stream_gate = StreamGate(_send)
    wire_console = Console(file=_WireFile(_send, stream_gate), force_terminal=False,
                           no_color=True, width=100)
    # No Live preview on a wire console — the render callback is the ONE
    # assistant_answer emitter (same shape as the Textual transcript console).
    wire_console.supports_live = False

    # One face per environment: refuse (or replace) before expensive boot.
    from xlii.face_instance import claim, prepare_serve, release

    ok_start, inst_msg = prepare_serve(replace=replace_instance)
    if not ok_start:
        if handshake and _show_running_face():
            # The menu's xlii-desktop again while a face sits in the tray:
            # that face is in front now, and this app just ends (Q2).
            print(f"serve-face: {inst_msg} — brought it forward", file=sys.stderr)
            print(json.dumps({**handshake_error(inst_msg), "shown": True},
                             separators=(",", ":")), flush=True)
            return 0
        _emit_handshake_failure(inst_msg, handshake=handshake)
        return 1
    if inst_msg:
        print(f"serve-face: {inst_msg}", file=sys.stderr)

    # Bind BEFORE the (expensive) session boot: a taken pinned port fails in
    # milliseconds with a dry message instead of after a full resume+sync.
    # Early connections sit in the listen backlog until the accept loop runs.
    auth_token = token or secrets.token_hex(16)
    if host.strip() in {"", "0.0.0.0", "::"}:
        _emit_handshake_failure(
            f"serve-face: refusing wildcard bind {host!r} — bind 127.0.0.1 "
            "or a specific tailnet/LAN address with --expose",
            handshake=handshake,
        )
        return 1
    is_ipv6_host = ":" in host
    family = socket.AF_INET6 if is_ipv6_host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        bind_host = (host or "").strip()
        if bind_host in {"", "0.0.0.0", "::"}:
            _emit_handshake_failure(
                f"refusing wildcard bind {host!r} — bind 127.0.0.1 "
                "or a specific tailnet/LAN address with --expose",
                handshake=handshake,
            )
            sock.close()
            return 1
        if is_ipv6_host:
            sock.bind((bind_host, port, 0, 0))
        else:
            sock.bind((bind_host, port))
    except OSError as e:
        _emit_handshake_failure(
            f"cannot bind {host}:{port} ({e.strerror or e}) — "
            "another server is on that port; pass --port 0 for an ephemeral "
            "one, or a different --port",
            handshake=handshake,
        )
        sock.close()
        return 1
    sock.listen(4)
    bound_port = sock.getsockname()[1]
    claim(port=bound_port, token=auth_token, host=host)

    if boot is None:
        from xlii.repl_cmds import register_all
        from xlii.session_boot import build_code_session
        register_all()
        # Boot on a REAL stderr console: the refusal reasons (nested-session
        # panel, launch gate, missing credentials) must reach the operator's
        # terminal — the wire console drops everything until a client
        # attaches, which reduced every refusal to a bare "(refused)".
        boot_console = Console(stderr=True)
        # three-faces Q5: projects under ~/.xlii/scratch/ are home/scratch desks
        # — never-sync + scratch surface (7am story for Tauri/face).
        scratch_desk = _is_scratch_desk_root(root)
        outcome = build_code_session(
            root, yolo=yolo, interactive=False, force=force,
            console=boot_console, scratch=scratch_desk, no_sync=scratch_desk,
            launch=True,
        )
        if outcome.status != "ok":
            detail = (outcome.reason or outcome.status).strip()
            msg = f"could not open a session at {root}: {detail}"
            # Tauri only reads stdout for the handshake line. An error
            # object here is how the window learns the vault/boot refusal
            # instead of spinning on "sidecar starting".
            _emit_handshake_failure(msg, handshake=handshake)
            try:
                release()
            except Exception:  # noqa: BLE001
                pass
            sock.close()
            return 1 if outcome.status == "refused" else 0
        boot = outcome.session
        # The session is the wire's from here: repoint both consoles (the
        # same swap run_tui_over_session does) so turn output streams to the
        # client. Injected boots (tests/embedders) keep their own console.
        boot.state.console = wire_console
        boot.state.agent.console = wire_console
    server = FaceServer(boot=boot, yolo=yolo, assets_dir=assets)
    # mojo-at-hand Q0: only a face that built its own session opens the door
    # on this machine; an injected boot (tests, embedders) never binds it.
    server._door_enabled = own_boot
    if (view or "desk").strip().lower() == "phone":
        server._boot_view_phone = True
        server.view_posture = "phone"
    server_box.append(server)
    if on_server is not None:
        on_server(server)
    state = server.state

    # Streaming: content deltas → assistant_chunk frames.
    state.console.on_content_chunk = (
        stream_gate.chunk if state.console is wire_console
        else (lambda t: server.send({"type": "assistant_chunk", "text": t})))
    # The face renderer: typed events straight to the wire (replace, not wrap).
    state.agent._renderer_cache = WireRenderer(state.agent, server.send)

    # Panel host ASAP (before accept / on_bound) so /panel never races a client.
    prev_panel_host_early = None
    try:
        from xlii.face_panes import FacePanelHost
        from xlii.ui import set_panel_host

        prev_panel_host_early = set_panel_host(FacePanelHost(server))
    except Exception as e:  # noqa: BLE001
        print(f"serve-face: panel host unavailable ({type(e).__name__}: {e}) "
              "— /panel still works via face intercept", file=sys.stderr)
        prev_panel_host_early = None

    if on_bound is not None:
        on_bound(bound_port)

    if handshake:
        line = json.dumps(handshake_payload(bound_port, auth_token),
                          separators=(",", ":"))
        print(line, flush=True)
        # mojo-at-hand Q2: the app keeps reading this stdout after the
        # handshake — the door's `show` says {"host": "show"} here.
        if own_boot:
            server._host_out = sys.stdout

        def _stdin_on_close() -> None:
            done = threading.Event()

            def _graceful() -> None:
                try:
                    from xlii.face_receipt import note_project
                    from xlii.face_instance import release as face_release

                    note_project(
                        getattr(server.state, "project", None), reason="stdin",
                    )
                    face_release()
                    server._request_session_end(reason="stdin")
                except Exception:
                    pass  # stdin closed during teardown; the receipt/release/end sequence is best-effort by design
                finally:
                    done.set()

            threading.Thread(
                target=_graceful, name="face-stdin-exit", daemon=True,
            ).start()
            done.wait(timeout=5.0)
            # os._exit follows: a durable job's step must not be orphaned (J2).
            try:
                server.close_jobs()
            except Exception:  # noqa: BLE001 — the exit goes ahead
                pass

        threading.Thread(
            target=lambda: _watch_stdin(_stdin_on_close), daemon=True,
        ).start()
    else:
        print(f"serve-face: http://{host}:{bound_port}/?token={auth_token}",
              file=sys.stderr)
        print("serve-face: ONE live session; the token gates the WebSocket.",
              file=sys.stderr)
        # onion-rung follow-up (owner 2026-11-03): the phone's link and its QR, here
        for line in onion_door.link_lines(auth_token):
            print(line, file=sys.stderr)

    # The face owns this process's confirm hook for its lifetime: gated tool
    # intents round-trip to the client instead of blanket auto-deny. Restored
    # on the way out so an embedding test process is left clean.
    # Through the jobs layer: a background job already running (the watch
    # pass at boot) must not put its older hook back over this one when it
    # ends (2026-10-31, buglog b18).
    from xlii.jobs import install_surface_confirm

    with _tools._CONFIRM_SWAP_LOCK:
        prev_confirm = install_surface_confirm(server.confirm.ask)
    prev_session = _active_session.set_active_session(state)
    prev_panel_host = prev_panel_host_early
    granted = None
    try:
        granted = grant_local_outbox(state.agent.session)
    except Exception:
        # granted stays None: the surface still serves, and the release in the
        # teardown below is skipped accordingly.
        pass

    worker = threading.Thread(target=server.worker, daemon=True)
    worker.start()
    sock.settimeout(0.5)
    host_loopback = host in _LOOPBACK
    door = TailnetDoor(token=auth_token, server=server, port=bound_port) if host_loopback else None
    try:
        while not server._shutdown.is_set():
            if door is not None:
                door.sync()
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            threading.Thread(
                target=_handle_connection, args=(conn,),
                kwargs={
                    "token": auth_token,
                    "server": server,
                    "on_tailnet_bind": not host_loopback,
                },
                daemon=True,
            ).start()
    except KeyboardInterrupt:
        print("\nserve-face: stopped", file=sys.stderr)
    finally:
        if door is not None:
            door.close()
        server._shutdown.set()
        try:
            server._door_close()   # the box's door goes with the face (mojo-at-hand Q0)
        except Exception:  # noqa: BLE001 — teardown must finish
            pass
        try:
            server.close_jobs()   # the jobs pass yields its job before the face goes (J2)
        except Exception:  # noqa: BLE001 — teardown must finish
            pass
        server.confirm.deny_all()
        with server._client_lock:
            live, server._client = server._client, None
        if live is not None:
            try:
                live.close()
            except OSError:
                # Already closed.
                pass
        try:
            from xlii.ui import set_panel_host

            set_panel_host(prev_panel_host)
        except Exception:  # noqa: BLE001
            pass
        with _tools._CONFIRM_SWAP_LOCK:
            install_surface_confirm(prev_confirm)
        _active_session.set_active_session(prev_session)
        if granted is not None:
            try:
                release_local_outbox(state.agent.session)
            except Exception:
                # Teardown path: a failed release must not mask why we are
                # exiting.
                pass
        try:
            release()
        except Exception:  # noqa: BLE001
            pass
        try:
            # Face Config → on exit: forget mojo / clear tape (both off by default)
            housekeeping = getattr(server, "run_exit_housekeeping", None)
            if callable(housekeeping):
                housekeeping()
        except Exception:  # noqa: BLE001 — exit must finish
            pass
        try:
            from xlii.instrument_run import close_all as _close_instruments

            _close_instruments()   # instruments.md: an idle player closes; a playing one outlives the face (2026-10-10)
        except Exception:  # noqa: BLE001
            pass
        sock.close()
    return 0
