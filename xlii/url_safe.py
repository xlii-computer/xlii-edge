"""SSRF-safe, bounded URL fetching — shared by plugin_call, media-in, and TUI @-pinning."""

from __future__ import annotations

import http.client
import io
import ipaddress
import time
import urllib.error
import urllib.request
from typing import Any, Optional, Union
from urllib.parse import urlparse
from urllib.request import Request

UrlOrRequest = Union[str, Request]

# RFC 6598 Shared Address Space (CGNAT / Tailscale tailnet). Python's
# ipaddress.IPv4Address.is_private is False for 100.64.0.0/10, so we check it
# explicitly alongside private/loopback/link-local ranges (speak-easy #49).
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")

_DEFAULT_CHUNK_BYTES = 65536


class ResponseTooLargeError(ValueError):
    """Raised when an HTTP response body exceeds its configured byte cap."""


def _blocked_ip(ip) -> bool:
    if not isinstance(ip, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _blocked_ip(ip.ipv4_mapped)
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_url_host(url: str) -> Optional[str]:
    """Return an error message when the URL host must not be fetched (SSRF guard)."""
    import socket

    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        return "invalid url: missing host"
    if host.rstrip(".").lower() in ("localhost", "localhost.localdomain"):
        return f"blocked host: {host}"
    try:
        ip = ipaddress.ip_address(host)
        if _blocked_ip(ip):
            return f"blocked host: {host}"
        return None
    except ValueError:
        # host is a DNS name rather than an IP literal, so it is resolved below and every address it returns is
        # checked against _blocked_ip. The guard is not bypassed here.
        pass
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        for res in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            addr = res[4][0]
            if _blocked_ip(ipaddress.ip_address(addr)):
                return f"blocked host: {host} resolves to a private, loopback, or tailnet address"
    except OSError as e:
        return f"could not resolve host: {e}"
    return None


def _url_string(url_or_req: UrlOrRequest) -> str:
    return url_or_req if isinstance(url_or_req, str) else url_or_req.full_url


def _remaining_timeout(deadline: float) -> float:
    """Return remaining seconds until *deadline* (>= 0.01) or raise TimeoutError."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("fetch wall-time budget exceeded")
    return max(0.01, remaining)


class _DeadlineRawIO(io.RawIOBase):
    """Wrap an HTTPResponse's detached raw reader under one monotonic deadline.

    Wraps ``resp.fp.detach()`` (the ``socket.SocketIO`` created by
    ``sock.makefile()``) rather than the bare socket so the socket's
    ``_io_refs`` reference count stays alive after ``urllib`` closes the
    connection's socket when ``getresponse()`` returns. ``close()`` releases
    only the wrapped raw reader and never closes the underlying socket
    directly, keeping ``http.client._tunnel()`` proxy reuse intact.
    """

    def __init__(self, raw: Any, deadline: float) -> None:
        super().__init__()
        self._raw = raw
        self._deadline = float(deadline)

    def tighten_deadline(self, new_deadline: float) -> None:
        """Tighten (never loosen) the deadline enforced on future reads."""
        self._deadline = min(self._deadline, float(new_deadline))

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> Optional[int]:
        rem = _remaining_timeout(self._deadline)
        sock = getattr(self._raw, "_sock", None)
        if sock is not None and hasattr(sock, "settimeout"):
            try:
                sock.settimeout(rem)
            except OSError:
                pass
        return self._raw.readinto(b)

    def close(self) -> None:
        if not self.closed:
            try:
                self._raw.close()
            finally:
                super().close()


def deadline_http_handlers(deadline: float) -> tuple[type, type]:
    """Build urllib HTTP/HTTPS handlers that enforce one monotonic *deadline*.

    Covers response status lines, header lines (``parse_headers``), chunk-size
    lines and trailers (``_read_next_chunk_size``), body reads, error-body
    reads, and redirect hops via ``_DeadlineRawIO`` around ``resp.fp.detach()``.
    TCP connect, TLS ``wrap_socket``, and each ``send()`` each re-clamp the
    socket timeout to the remaining budget before starting.

    What stays outside this single wall clock (by stdlib limits without
    threads): blocking C-level DNS resolution (``socket.getaddrinfo``),
    multi-address TCP connect retries inside ``socket.create_connection``
    (which gives each candidate IP up to the remaining timeout), and
    multi-segment kernel writes inside a single ``sendall()``.
    """

    class _DeadlineHTTPResponse(http.client.HTTPResponse):
        def __init__(self, sock, *args, **kwargs):
            super().__init__(sock, *args, **kwargs)
            if self.fp is not None and hasattr(self.fp, "detach"):
                raw = self.fp.detach()
                self.fp = io.BufferedReader(_DeadlineRawIO(raw, deadline))

    class _DeadlineHTTPConnection(http.client.HTTPConnection):
        response_class = _DeadlineHTTPResponse

        def connect(self):
            self.timeout = _remaining_timeout(deadline)
            super().connect()

        def send(self, data):
            if self.sock is None and self.auto_open:
                self.connect()
            try:
                rem = _remaining_timeout(deadline)
            except TimeoutError:
                self.close()
                raise
            if self.sock is not None and hasattr(self.sock, "settimeout"):
                self.sock.settimeout(rem)
            super().send(data)

    class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
        response_class = _DeadlineHTTPResponse

        def connect(self):
            self.timeout = _remaining_timeout(deadline)
            # Call HTTPConnection.connect dynamically so test guards on
            # http.client.HTTPConnection.connect keep intercepting connects,
            # and proxy _tunnel() still runs before TLS wrap.
            http.client.HTTPConnection.connect(self)
            try:
                rem = _remaining_timeout(deadline)
            except TimeoutError:
                self.close()
                raise
            if self.sock is not None and hasattr(self.sock, "settimeout"):
                self.sock.settimeout(rem)
            server_hostname = self._tunnel_host if self._tunnel_host else self.host
            self.sock = self._context.wrap_socket(
                self.sock, server_hostname=server_hostname
            )

        def send(self, data):
            if self.sock is None and self.auto_open:
                self.connect()
            try:
                rem = _remaining_timeout(deadline)
            except TimeoutError:
                self.close()
                raise
            if self.sock is not None and hasattr(self.sock, "settimeout"):
                self.sock.settimeout(rem)
            super().send(data)

    class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(_DeadlineHTTPConnection, req)

    class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(
                _DeadlineHTTPSConnection, req, context=self._context
            )

    return _DeadlineHTTPHandler, _DeadlineHTTPSHandler


def set_response_timeout(resp: Any, remaining: float) -> None:
    """Best-effort tighten the deadline or socket timeout on an HTTPResponse.

    When *resp* was opened via :func:`deadline_http_handlers`, its
    ``_DeadlineRawIO`` enforces the opener's deadline on every read and this
    can only tighten it further. For plain ``HTTPResponse`` objects opened
    elsewhere, falls back to tightening ``raw._sock.settimeout``.
    """
    fp = getattr(resp, "fp", None)
    raw = getattr(fp, "raw", None)
    tighten = getattr(raw, "tighten_deadline", None)
    if callable(tighten):
        tighten(time.monotonic() + max(0.01, float(remaining)))
        return
    sock = getattr(raw, "_sock", None)
    if sock is not None and hasattr(sock, "settimeout"):
        try:
            sock.settimeout(max(0.01, float(remaining)))
        except OSError:
            pass


def _declared_content_length(resp: Any) -> Optional[int]:
    # http.client keeps the count of body bytes still to come: 0 for a HEAD (or a 204/304),
    # whatever Content-Length its server sends. That count is the body this read will see.
    left = getattr(resp, "length", None)
    if isinstance(left, int) and not isinstance(left, bool) and left >= 0:
        return left
    headers = getattr(resp, "headers", None)
    if headers is None or not hasattr(headers, "get"):
        return None
    raw = headers.get("Content-Length")
    if raw is None:
        return None
    try:
        n = int(str(raw).strip())
        return n if n >= 0 else None
    except (ValueError, TypeError):
        return None


def read_bounded(
    resp: Any,
    *,
    max_bytes: int,
    deadline: Optional[float] = None,
    timeout: Optional[float] = None,
    chunk_size: int = _DEFAULT_CHUNK_BYTES,
    truncate: bool = False,
) -> bytes:
    """Read an HTTP response body enforcing both *max_bytes* and a total wall-clock *deadline*.

    Uses ``read1()`` on real ``http.client.HTTPResponse`` / ``BufferedReader``
    objects so each slow-drip read returns after at most one syscall, letting
    us re-check the monotonic deadline and tighten the socket timeout before
    the next read. Falls back cleanly to ``read(n)`` / ``read()`` for test fakes.
    """
    if deadline is None and timeout is not None:
        deadline = time.monotonic() + float(timeout)

    if not truncate:
        declared = _declared_content_length(resp)
        if declared is not None and declared > max_bytes:
            raise ResponseTooLargeError(f"response too large ({declared} > {max_bytes} bytes)")

    def _check_deadline() -> None:
        if deadline is None:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("fetch wall-time budget exceeded")
        set_response_timeout(resp, remaining)

    read1 = getattr(resp, "read1", None)
    reader = read1 if callable(read1) else getattr(resp, "read", None)
    if reader is None:
        return b""

    chunks: list[bytes] = []
    total = 0
    while True:
        _check_deadline()
        want = min(chunk_size, max_bytes - total + (0 if truncate else 1))
        if want <= 0:
            break
        try:
            chunk = reader(want)
        except TypeError:
            # Test fakes sometimes define a 0-arg ``def read(self) -> bytes:``.
            chunk = resp.read()
            if not chunk:
                break
            if len(chunk) > max_bytes:
                if truncate:
                    return chunk[:max_bytes]
                raise ResponseTooLargeError(f"response too large (>{max_bytes} bytes)")
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError("fetch wall-time budget exceeded")
            return chunk
        if not chunk:
            break
        if total + len(chunk) > max_bytes:
            if truncate:
                chunks.append(chunk[: max_bytes - total])
                break
            raise ResponseTooLargeError(f"response too large (>{max_bytes} bytes)")
        chunks.append(chunk)
        total += len(chunk)
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("fetch wall-time budget exceeded")
        if truncate and total >= max_bytes:
            break
    return b"".join(chunks)


def safe_urlopen(url_or_req: UrlOrRequest, timeout: float = 15):
    """Fetch a URL with SSRF checks, redirect re-validation, and one monotonic wall-time deadline."""
    deadline = time.monotonic() + float(timeout)

    err = validate_url_host(_url_string(url_or_req))
    if err:
        raise urllib.error.URLError(err)

    class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"timeout after {timeout:g}s")
            scheme = urlparse(newurl).scheme.lower()
            if scheme not in ("http", "https"):
                raise urllib.error.URLError(f"unsupported redirect scheme: {scheme or '(none)'}")
            hop_err = validate_url_host(newurl)
            if hop_err:
                raise urllib.error.URLError(hop_err)
            # Close the redirect response before HTTPRedirectHandler drains fp.read()
            # unboundedly, and carry only the remaining wall-clock budget to the next hop.
            if fp is not None:
                try:
                    fp.close()
                except OSError:
                    pass
            req.timeout = max(0.05, remaining)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    http_handler, https_handler = deadline_http_handlers(deadline)
    opener = urllib.request.build_opener(
        http_handler, https_handler, _SafeRedirectHandler
    )
    return opener.open(url_or_req, timeout=timeout)
