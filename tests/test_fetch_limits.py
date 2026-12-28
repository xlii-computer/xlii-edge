"""Tests for HTTP fetch guards: tailnet SSRF block, body size cap, and total wall-time cap (speak-easy #49)."""

from __future__ import annotations

import http.client
import http.server
import socket
import threading
import time
import urllib.error
import urllib.parse

import pytest

from xlii import plugin_call, url_safe
from xlii.plugin_manifest import ActionSpec, ParamSpec


def _start_server(handler_cls):
    """Run an ephemeral loopback ThreadingHTTPServer on port 0; return (server, base_url, thread)."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def _allow_only_test_server(monkeypatch, base_url: str) -> None:
    """Allow only the ephemeral loopback test server URL while keeping the real SSRF guard for every other URL."""
    real_validate = url_safe.validate_url_host
    parsed_ok = urllib.parse.urlparse(base_url)

    def _wrapped(url: str):
        p = urllib.parse.urlparse(url)
        if p.hostname == parsed_ok.hostname and p.port == parsed_ok.port and p.scheme == "http":
            return None
        return real_validate(url)

    monkeypatch.setattr(url_safe, "validate_url_host", _wrapped)
    monkeypatch.setattr(plugin_call, "validate_url_host", _wrapped)


def _rss_fetch_action() -> ActionSpec:
    return ActionSpec(
        id="fetch",
        description="fetch feed",
        method="GET",
        url="{feed_url}",
        params={"feed_url": ParamSpec(name="feed_url", required=True)},
    )


def test_tailnet_cgnat_range_blocked_direct_and_dns(monkeypatch):
    """source: owner 2026-12-15 "yes to all three" (speak-easy #49: 100.64.0.0/10 tailnet range refused by xlii/url_safe.py as private addresses are)"""
    # Boundaries and interior of RFC 6598 / Tailscale 100.64.0.0/10, plus IPv4-mapped IPv6
    for addr in ("100.64.0.0", "100.64.0.1", "100.100.100.100", "100.127.255.254", "[::ffff:100.80.1.2]"):
        err = url_safe.validate_url_host(f"http://{addr}/feed.xml")
        assert err and "blocked host" in err, f"expected blocked for {addr}, got {err!r}"

    # Immediate public neighbors outside 100.64.0.0/10 are NOT blocked
    for pub in ("100.63.255.254", "100.128.0.1"):
        assert url_safe.validate_url_host(f"http://{pub}/feed.xml") is None, pub

    # DNS hostname resolving to a tailnet address is blocked
    def _fake_getaddrinfo(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.80.10.20", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)
    dns_err = url_safe.validate_url_host("https://sample-host.example/feed.xml")
    assert dns_err and "blocked host" in dns_err


def test_redirect_to_tailnet_blocked_in_safe_urlopen_and_plugin_call(monkeypatch):
    """source: owner 2026-12-15 "yes to all three" (speak-easy #49: redirects into 100.64.0.0/10 and non-http schemes are refused by url_safe and plugin_call)"""

    class _RedirectHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            target = (
                "ftp://sample-host.example/file"
                if self.path == "/ftp"
                else "http://100.64.0.1/secret"
            )
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_a):
            pass

    real_connect = http.client.HTTPConnection.connect

    def _guard_connect(self):
        if self.host != "127.0.0.1":
            raise AssertionError(f"test must never connect outside loopback; attempted {self.host}")
        return real_connect(self)

    monkeypatch.setattr(http.client.HTTPConnection, "connect", _guard_connect)

    server, base_url, _t = _start_server(_RedirectHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        with pytest.raises(urllib.error.URLError, match="blocked host"):
            url_safe.safe_urlopen(f"{base_url}/start", timeout=3)

        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(),
            {"feed_url": f"{base_url}/start"},
            timeout=3,
        )
        assert code == 0 and body == ""
        assert "blocked host" in err

        # Redirect to non-http/https scheme (ftp://) is also refused
        with pytest.raises(urllib.error.URLError, match="unsupported redirect scheme"):
            url_safe.safe_urlopen(f"{base_url}/ftp", timeout=3)

        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(),
            {"feed_url": f"{base_url}/ftp"},
            timeout=3,
        )
        assert code == 0 and body == ""
        assert "unsupported redirect scheme" in err
    finally:
        server.shutdown()
        server.server_close()


def test_vault_controlled_tailnet_host_still_allowed(monkeypatch):
    """source: owner 2026-12-15 "yes to all three" (speak-easy #49: vault-controlled hosts like ${ARCHIVEBOX_BASE} keep working on tailnet addresses)"""
    action = ActionSpec(
        id="list",
        description="",
        method="GET",
        url="${ARCHIVEBOX_BASE}/api/v1/core/snapshots",
        keys=("ARCHIVEBOX_BASE",),
    )

    class _FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self):
            return b"ok"

    seen = {}

    def _fake_open(req, timeout, *, check_host=True):
        seen["url"] = req.full_url
        seen["check_host"] = check_host
        return _FakeResp()

    monkeypatch.setattr(plugin_call, "_open_plugin_url", _fake_open)
    code, body, err = plugin_call.execute_http_action(
        action, {}, env={"ARCHIVEBOX_BASE": "http://100.64.0.1:8000"}, timeout=5,
    )
    assert code == 200 and body == "ok" and err == ""
    assert seen["url"] == "http://100.64.0.1:8000/api/v1/core/snapshots"
    assert seen["check_host"] is False


def test_plugin_fetch_caps_response_body_size(monkeypatch):
    """source: owner 2026-12-15 "yes to all three" (speak-easy #49: house HTTP fetch caps response body size for both Content-Length and streamed bodies)"""
    cap = plugin_call.MAX_RESPONSE_BYTES
    assert cap <= 10 * 1024 * 1024  # hard upper sanity bound (not unbounded 40 MiB)

    streamed_bytes_sent = 0
    stop_stream = threading.Event()

    class _BigBodyHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal streamed_bytes_sent
            if self.path == "/declared-huge":
                # Declares Content-Length over the cap; client should fail fast before reading
                self.send_response(200)
                self.send_header("Content-Length", str(cap + 1024))
                self.end_headers()
                return
            if self.path == "/stream-huge":
                # Streams bytes with no Content-Length (connection close) well past the cap
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.end_headers()
                chunk = b"x" * 65536
                target = cap + 512 * 1024
                sent = 0
                while sent < target and not stop_stream.is_set():
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        sent += len(chunk)
                    except OSError:
                        break
                streamed_bytes_sent = sent
                return
            if self.path == "/small":
                payload = b"<rss><channel><title>Sample</title></channel></rss>"
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/big-error":
                payload = b"E" * (200 * 1024)
                self.send_response(500)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except OSError:
                    pass

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_BigBodyHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        # Declared Content-Length over cap fails cleanly
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/declared-huge"}, timeout=5,
        )
        assert code == 0 and body == ""
        assert "too large" in err.lower()

        # Streamed body without Content-Length over cap fails cleanly
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/stream-huge"}, timeout=5,
        )
        assert code == 0 and body == ""
        assert "too large" in err.lower()

        # Normal small response succeeds
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/small"}, timeout=5,
        )
        assert code == 200 and err == "" and "<title>Sample</title>" in body

        # Huge HTTP 500 error body is bounded, not read whole
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/big-error"}, timeout=5,
        )
        assert code == 500 and len(body) <= 8000 and "HTTP 500" in err
    finally:
        stop_stream.set()
        server.shutdown()
        server.server_close()


def test_a_head_is_not_refused_for_the_length_a_get_would_carry(monkeypatch):
    """source: invariant the size cap weighs the body a response carries; a HEAD carries none, whatever length its server declares"""
    over_cap = str(plugin_call.MAX_RESPONSE_BYTES * 100)

    class _BigFileHandler(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", over_cap)
            self.end_headers()

        def do_GET(self):
            self.do_HEAD()

        def log_message(self, *_a):
            pass

    def _action(method: str) -> ActionSpec:
        return ActionSpec(
            id="probe",
            description="",
            method=method,
            url="{feed_url}",
            params={"feed_url": ParamSpec(name="feed_url", required=True)},
        )

    server, base_url, _t = _start_server(_BigFileHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        # A HEAD has no body to weigh: it answers, with nothing read
        code, body, err = plugin_call.execute_http_action(
            _action("HEAD"), {"feed_url": f"{base_url}/big.bin"}, timeout=3,
        )
        assert (code, body, err) == (200, "", ""), (code, body, err)

        # The GET of the same file is still refused before a byte of it is read
        code, body, err = plugin_call.execute_http_action(
            _action("GET"), {"feed_url": f"{base_url}/big.bin"}, timeout=3,
        )
        assert (code, body) == (0, "") and "too large" in err.lower(), (code, body, err)
    finally:
        server.shutdown()
        server.server_close()


def test_a_body_cut_short_of_its_declared_length_is_a_failed_fetch(monkeypatch):
    """source: invariant a body that ends before the length its server declared is a failed fetch, never a whole answer"""

    class _CutShortHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            # Declares 1000 bytes, sends 10, and the connection closes (HTTP/1.0)
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"<rss><chan")

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_CutShortHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/feed.xml"}, timeout=3,
        )
        assert (code, body) == (0, ""), (code, body)
        assert err.startswith("network error") and "IncompleteRead" in err, err
    finally:
        server.shutdown()
        server.server_close()


def test_plugin_fetch_caps_total_wall_time_not_per_read(monkeypatch):
    """source: owner 2026-12-15 "yes to all three" (speak-easy #49: house HTTP fetch enforces total wall-clock timeout across slow-drip bodies and redirect chains)"""
    stop_drip = threading.Event()

    class _SlowDripHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            if self.path == "/drip":
                # Drips 1 byte every 0.12s for 30 iterations (~3.6s total).
                # Each read completes well inside timeout=0.5s, so a per-read
                # socket timeout would let the whole 3.6s run finish.
                self.send_response(200)
                self.send_header("Content-Length", "30")
                self.send_header("Connection", "close")
                self.end_headers()
                for _ in range(30):
                    if stop_drip.wait(0.12):
                        break
                    try:
                        self.wfile.write(b"a")
                        self.wfile.flush()
                    except OSError:
                        break
                return
            if self.path == "/drip-chunked":
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                for _ in range(30):
                    if stop_drip.wait(0.12):
                        break
                    try:
                        self.wfile.write(b"1\r\na\r\n")
                        self.wfile.flush()
                    except OSError:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except OSError:
                    pass
                return
            if self.path.startswith("/hop/"):
                n = int(self.path.rsplit("/", 1)[-1])
                stop_drip.wait(0.25)
                if n < 6:
                    self.send_response(302)
                    self.send_header("Location", f"/hop/{n + 1}")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", "2")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(b"ok")

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_SlowDripHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        # Slow-drip Content-Length body must abort near timeout=0.5s (not run ~3.6s)
        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/drip"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 0 and body == "" and "timeout" in err.lower()
        assert elapsed < 1.5, f"slow-drip ran {elapsed:.2f}s past 0.5s total timeout"

        # Slow-drip chunked body must also abort near timeout=0.5s
        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/drip-chunked"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 0 and body == "" and "timeout" in err.lower()
        assert elapsed < 1.5, f"chunked slow-drip ran {elapsed:.2f}s past 0.5s total timeout"

        # Slow redirect chain (6 hops * 0.25s = 1.5s) must abort near timeout=0.5s
        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/hop/0"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 0 and body == "" and "timeout" in err.lower()
        assert elapsed < 1.5, f"slow redirect chain ran {elapsed:.2f}s past 0.5s total timeout"

        # safe_urlopen + read_bounded directly enforces total wall-time too
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            with url_safe.safe_urlopen(f"{base_url}/drip", timeout=0.5) as resp:
                url_safe.read_bounded(resp, max_bytes=1024, timeout=0.5)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5
    finally:
        stop_drip.set()
        server.shutdown()
        server.server_close()


def test_a_redirects_or_an_errors_own_body_cannot_hold_a_fetch_past_its_cap(monkeypatch):
    """source: spec speak-easy #49 (dispatch's brief, 2026-12-15 23:43 CST: "a cap on a body's size and on a fetch's whole time (not per read)")"""
    stop_drip = threading.Event()

    class _DripHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _drip(self, code: int, extra: dict) -> None:
            # 30 bytes, one each 0.12s (~3.6s): every read ends well inside timeout=0.5s,
            # so a read of this body that is bounded only per read runs all of it.
            self.send_response(code)
            for key, value in extra.items():
                self.send_header(key, value)
            self.send_header("Content-Length", "30")
            self.send_header("Connection", "close")
            self.end_headers()
            for _ in range(30):
                if stop_drip.wait(0.12):
                    break
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    break

        def do_GET(self):
            if self.path == "/moved":
                self._drip(302, {"Location": "/small"})
            elif self.path == "/broken":
                self._drip(500, {})
            elif self.path == "/small":
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b"ok")

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_DripHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        # A 302 whose own body drips: the fetch goes on to where it points and reads none of it
        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/moved"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert (code, body, err) == (200, "ok", ""), (code, body, err)
        assert elapsed < 1.5, f"the redirect's own body held the fetch {elapsed:.2f}s"

        # safe_urlopen goes the same road
        t0 = time.monotonic()
        with url_safe.safe_urlopen(f"{base_url}/moved", timeout=0.5) as resp:
            assert url_safe.read_bounded(resp, max_bytes=1024, timeout=0.5) == b"ok"
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"the redirect's own body held safe_urlopen {elapsed:.2f}s"

        # A 500 whose body drips: the status comes back at the cap
        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/broken"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 500 and "HTTP 500" in err, (code, err)
        assert elapsed < 1.5, f"the error's own body held the fetch {elapsed:.2f}s"
    finally:
        stop_drip.set()
        server.shutdown()
        server.server_close()


def test_radio_news_fetch_honors_tailnet_size_and_wall_time_limits(monkeypatch, tmp_path):
    """source: owner 2026-12-15 "yes to all three" (speak-easy #49: radio_news._fetch_rss_xml inherits tailnet block, size cap, and total wall-time cap via rss card)"""
    from xlii import plugin as plugin_mod
    from xlii import radio_news

    pdir = tmp_path / "plugins"
    pdir.mkdir()
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", pdir)
    plugin_mod.install_stock_cards(["rss"])

    stop_drip = threading.Event()

    class _FeedGuardHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            if self.path == "/to-tailnet":
                self.send_response(302)
                self.send_header("Location", "http://100.100.100.100/rss.xml")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            if self.path == "/huge":
                self.send_response(200)
                self.send_header("Content-Length", str(plugin_call.MAX_RESPONSE_BYTES + 4096))
                self.send_header("Connection", "close")
                self.end_headers()
                return
            if self.path == "/slow":
                self.send_response(200)
                self.send_header("Content-Length", "30")
                self.send_header("Connection", "close")
                self.end_headers()
                for _ in range(30):
                    if stop_drip.wait(0.12):
                        break
                    try:
                        self.wfile.write(b"<")
                        self.wfile.flush()
                    except OSError:
                        break

        def log_message(self, *_a):
            pass

    real_connect = http.client.HTTPConnection.connect

    def _guard_connect(self):
        if self.host != "127.0.0.1":
            raise AssertionError(f"attempted non-loopback connect to {self.host}")
        return real_connect(self)

    monkeypatch.setattr(http.client.HTTPConnection, "connect", _guard_connect)

    server, base_url, _t = _start_server(_FeedGuardHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        body, err = radio_news._fetch_rss_xml(f"{base_url}/to-tailnet", timeout=3)
        assert body == "" and "blocked host" in err

        body, err = radio_news._fetch_rss_xml(f"{base_url}/huge", timeout=3)
        assert body == "" and "too large" in err.lower()

        t0 = time.monotonic()
        body, err = radio_news._fetch_rss_xml(f"{base_url}/slow", timeout=0.5)
        elapsed = time.monotonic() - t0
        assert body == "" and "timeout" in err.lower()
        assert elapsed < 1.5
    finally:
        stop_drip.set()
        server.shutdown()
        server.server_close()


def test_deadline_clock_covers_slow_headers_chunk_size_redirect_hop_and_4xx_error(monkeypatch):
    """source: spec speak-easy #49 follow-up (clock over response header lines, chunk size lines, redirect hop headers, and 4xx error bodies, plus >300 KB body read after opener returns)"""
    stop_drip = threading.Event()
    large_payload = b"L" * (320 * 1024)

    class _HeaderAndChunkDripHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _drip_headers_then_ok(self) -> None:
            # Drip 30 valid header lines, one every 0.12s (~3.6s total).
            # Each line arrives well inside timeout=0.5s, so a per-read socket
            # timeout lets parse_headers() run the whole ~3.6s.
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                self.wfile.flush()
                for i in range(30):
                    if stop_drip.wait(0.12):
                        return
                    self.wfile.write(f"X-Drip-{i}: ok\r\n".encode("ascii"))
                    self.wfile.flush()
                self.wfile.write(b"Content-Length: 2\r\nConnection: close\r\n\r\nok")
                self.wfile.flush()
            except OSError:
                pass

        def do_GET(self):
            if self.path == "/slow-headers":
                self._drip_headers_then_ok()
                return
            if self.path == "/slow-chunk-size":
                # Headers arrive immediately, then the hex chunk-size line
                # drips 1 byte every 0.12s (~3.6s total) before the first CRLF.
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    for _ in range(30):
                        if stop_drip.wait(0.12):
                            return
                        self.wfile.write(b"0")
                        self.wfile.flush()
                    self.wfile.write(b"1\r\na\r\n0\r\n\r\n")
                    self.wfile.flush()
                except OSError:
                    pass
                return
            if self.path == "/hop-to-slow-headers":
                stop_drip.wait(0.18)
                self.send_response(302)
                self.send_header("Location", "/slow-headers")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            if self.path == "/slow-404-chunk":
                self.send_response(404)
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    for _ in range(30):
                        if stop_drip.wait(0.12):
                            return
                        self.wfile.write(b"0")
                        self.wfile.flush()
                    self.wfile.write(b"3\r\nerr\r\n0\r\n\r\n")
                    self.wfile.flush()
                except OSError:
                    pass
                return
            if self.path == "/large-body":
                self.send_response(200)
                self.send_header("Content-Length", str(len(large_payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(large_payload)
                    self.wfile.flush()
                except OSError:
                    pass

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_HeaderAndChunkDripHandler)
    try:
        _allow_only_test_server(monkeypatch, base_url)

        # 1. Large (>300 KB) body read after safe_urlopen returns must succeed
        #    (verifies refcount on self.fp.detach() prevents EBADF).
        with url_safe.safe_urlopen(f"{base_url}/large-body", timeout=5) as resp:
            got = url_safe.read_bounded(resp, max_bytes=512 * 1024, timeout=5)
        assert got == large_payload
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/large-body"}, timeout=5,
        )
        assert code == 200 and err == "" and len(body) == len(large_payload)

        # 2. Slow-drip response header lines abort near timeout=0.5s
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            with url_safe.safe_urlopen(f"{base_url}/slow-headers", timeout=0.5):
                pass
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"safe_urlopen slow headers ran {elapsed:.2f}s"

        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/slow-headers"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 0 and body == "" and "timeout" in err.lower()
        assert elapsed < 1.5, f"plugin_call slow headers ran {elapsed:.2f}s"

        # 3. Slow-drip chunk size line aborts near timeout=0.5s
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            with url_safe.safe_urlopen(f"{base_url}/slow-chunk-size", timeout=0.5) as resp:
                url_safe.read_bounded(resp, max_bytes=1024, timeout=0.5)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"safe_urlopen slow chunk size ran {elapsed:.2f}s"

        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/slow-chunk-size"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 0 and body == "" and "timeout" in err.lower()
        assert elapsed < 1.5, f"plugin_call slow chunk size ran {elapsed:.2f}s"

        # 4. Slow-drip headers on second hop of a redirect share the single clock
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            with url_safe.safe_urlopen(f"{base_url}/hop-to-slow-headers", timeout=0.5):
                pass
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"safe_urlopen 2nd-hop slow headers ran {elapsed:.2f}s"

        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/hop-to-slow-headers"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 0 and body == "" and "timeout" in err.lower()
        assert elapsed < 1.5, f"plugin_call 2nd-hop slow headers ran {elapsed:.2f}s"

        # 5. Slow-drip 4xx chunked error body aborts under the same clock
        t0 = time.monotonic()
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            url_safe.safe_urlopen(f"{base_url}/slow-404-chunk", timeout=0.5)
        with pytest.raises(TimeoutError):
            exc_info.value.fp.read(1024)
        exc_info.value.close()
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"safe_urlopen slow 404 chunk ran {elapsed:.2f}s"

        t0 = time.monotonic()
        code, body, err = plugin_call.execute_http_action(
            _rss_fetch_action(), {"feed_url": f"{base_url}/slow-404-chunk"}, timeout=0.5,
        )
        elapsed = time.monotonic() - t0
        assert code == 404 and "HTTP 404" in err
        assert elapsed < 1.5, f"plugin_call slow 404 chunk ran {elapsed:.2f}s"
    finally:
        stop_drip.set()
        server.shutdown()
        server.server_close()


def test_deadline_raw_io_close_releases_reader_without_closing_socket():
    """source: spec speak-easy #49 review (2026-12-16 03:23 CST: _DeadlineRawIO.close() must release the wrapped raw reader and never close the socket directly, preserving http.client._tunnel proxy reuse)"""

    class _FakeSock:
        def __init__(self) -> None:
            self.closed = False
            self.timeouts: list[float] = []

        def settimeout(self, t: float) -> None:
            self.timeouts.append(t)

        def close(self) -> None:
            self.closed = True

    class _FakeRaw:
        def __init__(self, sock: _FakeSock) -> None:
            self._sock = sock
            self.closed = False

        def readinto(self, b) -> int:
            b[0] = ord("x")
            return 1

        def close(self) -> None:
            self.closed = True

    sock = _FakeSock()
    raw = _FakeRaw(sock)
    wrapped = url_safe._DeadlineRawIO(raw, time.monotonic() + 5.0)
    buf = bytearray(4)
    assert wrapped.readinto(buf) == 1
    assert buf[:1] == b"x"
    assert sock.timeouts and sock.timeouts[-1] > 0
    wrapped.close()
    assert raw.closed is True
    assert sock.closed is False


def test_compose_timeout_reports_action_timeout_not_leftover_slice(monkeypatch):
    """source: spec speak-easy #49 review (compose timeout message names the action's original timeout rather than the leftover slice)"""
    action = ActionSpec(
        id="compose_post",
        description="",
        method="POST",
        url="http://sample-host.example/final",
        compose={
            "steps": [{"id": "s1", "method": "GET", "url": "http://sample-host.example/step1"}],
            "body": {},
        },
    )

    # Each call is given the slice of the action's 2.5 s that is left, and a call that times
    # out names the slice it was given: 0.75 s here, with most of the budget spent before it.
    # Once at the step, once at the final send.
    for timed_out in ("s1", "compose_post"):

        def _fake_exec(
            step_action, query, *, env=None, timeout=30,
            max_bytes=plugin_call.MAX_RESPONSE_BYTES, _at=timed_out,
        ):
            if step_action.id == _at:
                return 0, "", "timeout after 0.75s"
            return 200, "{}", ""

        monkeypatch.setattr(plugin_call, "execute_http_action", _fake_exec)
        code, body, err = plugin_call._run_compose(action, {}, env={}, timeout=2.5)
        assert code == 0 and body == "", timed_out
        assert err == "timeout after 2.5s", timed_out
