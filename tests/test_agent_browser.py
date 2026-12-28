"""Agent Chromium research browser (CDP path 3) — unit + optional live tests."""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock, patch

import pytest

from xlii import agent_browser as ab
from xlii.tool_handlers import t_browser
from xlii.tool_schemas import REGISTRY

# Live Chromium is opt-in locally; GitHub Actions installs Chrome but CDP is flaky.
_LIVE_BROWSER = (
    ab.find_chromium() is not None
    and os.environ.get("CI", "").strip().lower() not in ("1", "true", "yes")
)


def test_browser_tool_registered():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    assert "browser" in REGISTRY


def test_extract_js_caps_in_page():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    js = ab._extract_js(24000)
    assert "slice" in js
    assert "24000" in js
    assert "innerText" in js
    assert "document.body.innerText" not in js or "cap" in js


def test_safe_url_rejects_bad_schemes():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    with pytest.raises(ValueError, match="scheme"):
        ab._safe_url("javascript:alert(1)")
    with pytest.raises(ValueError, match="scheme"):
        ab._safe_url("data:text/html,hi")
    with pytest.raises(ValueError, match="scheme"):
        ab._safe_url("file:///etc/passwd")
    assert ab._safe_url("https://example.com/x") == "https://example.com/x"


def test_find_chromium_env_override(tmp_path, monkeypatch):
    """source: shape"""
    fake = tmp_path / "chrome"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("XLII_CHROMIUM", str(fake))
    assert ab.find_chromium() == str(fake)


def test_t_browser_unknown_action():
    """source: shape"""
    ctx = MagicMock()
    ctx.project = None
    # _cap_output may use ctx; provide a passthrough if needed
    with patch("xlii.tool_handlers.web._cap_output", side_effect=lambda c, t: t):
        res = t_browser(ctx, {"action": "dance"})
    assert res.is_error
    assert "unknown action" in res.content


def test_t_browser_goto_requires_url():
    """source: shape"""
    ctx = MagicMock()
    ctx.project = None
    with patch("xlii.tool_handlers.web._cap_output", side_effect=lambda c, t: t):
        res = t_browser(ctx, {"action": "goto"})
    assert res.is_error
    assert "url" in res.content


def test_t_browser_status_no_session():
    """source: shape"""
    ab.close_session()
    ctx = MagicMock()
    ctx.project = None
    with patch("xlii.tool_handlers.web._cap_output", side_effect=lambda c, t: t):
        res = t_browser(ctx, {"action": "status"})
    assert res.is_error or "no browser" in res.content.lower()


def test_session_peek_is_cheap_and_honest():
    """source: shape"""
    from types import SimpleNamespace

    ab.close_session()
    dead = ab.session_peek()
    assert dead.ok is False
    class Fake:
        headless = False
        last_url = "https://example.com"
        last_title = "Ex"
        proc = SimpleNamespace(pid=3)
        def alive(self):
            return True
    ab._SESSION = Fake()
    try:
        peek = ab.session_peek()
        assert peek.ok and peek.headless is False
        assert peek.url == "https://example.com"
        assert peek.pid == 3
    finally:
        ab._SESSION = None


def test_default_headless_follows_desk(monkeypatch):
    """source: shape"""
    monkeypatch.delenv("XLII_BROWSER_HEADLESS", raising=False)
    monkeypatch.setenv("CI", "1")
    monkeypatch.setenv("DISPLAY", ":0")
    assert ab._default_headless() is True
    monkeypatch.delenv("CI")
    assert ab._default_headless() is False
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert ab._default_headless() is True
    monkeypatch.setenv("XLII_BROWSER_HEADLESS", "0")
    assert ab._default_headless() is False


def test_open_session_does_not_hide_a_headed_window(tmp_path, monkeypatch):
    """source: shape
    Agent default headless must not kill the face-opened window."""
    closed = []

    class FakeSess:
        headless = False

        def alive(self):
            return True

        def close(self):
            closed.append(True)

        def goto(self, url):
            return ab.BrowserSnapshot(ok=True, url=url, headless=False, pid=7)

    monkeypatch.setattr(ab, "find_chromium", lambda: "/bin/chromium")
    monkeypatch.setattr(ab, "_SESSION", FakeSess())
    try:
        snap = ab.open_session(url="https://example.com", headless=True)
        assert snap.ok
        assert snap.headless is False
        assert closed == []
    finally:
        ab._SESSION = None


def test_open_session_promotes_headless_to_a_window(tmp_path, monkeypatch):
    """source: shape"""
    closed = []
    captured = {}

    class DeadAfterClose:
        headless = True
        _alive = True

        def alive(self):
            return self._alive

        def close(self):
            closed.append(True)
            self._alive = False

    class FakeProc:
        pid = 9

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(ab, "find_chromium", lambda: "/bin/chromium")
    monkeypatch.setattr(ab, "_free_port", lambda: 9334)
    monkeypatch.setattr(ab, "_wait_cdp", lambda *a, **k: None)
    monkeypatch.setattr(ab.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ab.BrowserSession, "attach_page", lambda self: None)
    ab._SESSION = DeadAfterClose()
    try:
        snap = ab.open_session(user_data_dir=tmp_path / "profile", headless=False)
        assert snap.ok, snap.error
        assert snap.headless is False
        assert closed == [True]
        assert "--headless=new" not in captured["cmd"]
    finally:
        ab.close_session()


def test_open_session_does_not_expose_cdp_to_all_origins(tmp_path, monkeypatch):
    """source: shape"""
    captured = {}

    class FakeProc:
        pid = 1234

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(ab, "find_chromium", lambda: "/bin/chromium")
    monkeypatch.setattr(ab, "_free_port", lambda: 9333)
    monkeypatch.setattr(ab, "_wait_cdp", lambda *a, **k: None)
    monkeypatch.setattr(ab.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ab.BrowserSession, "attach_page", lambda self: None)

    ab.close_session()
    try:
        snap = ab.open_session(user_data_dir=tmp_path / "profile")
        assert snap.ok, snap.error
        assert "--remote-allow-origins=*" not in captured["cmd"]
    finally:
        ab.close_session()


def test_the_browser_never_waits_on_the_desktop_keyring(tmp_path, monkeypatch):
    """source: live 2026-12-04 the owner was remote and the desk keyring locked: headless Chromium hung on every HTTP page (25 s, killed) and loaded in 0.5 s with --password-store=basic"""
    captured = {}

    class FakeProc:
        pid = 4321

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(ab, "find_chromium", lambda: "/bin/chromium")
    monkeypatch.setattr(ab, "_free_port", lambda: 9335)
    monkeypatch.setattr(ab, "_wait_cdp", lambda *a, **k: None)
    monkeypatch.setattr(ab.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(ab.BrowserSession, "attach_page", lambda self: None)

    ab.close_session()
    try:
        for headless in (True, False):
            assert ab.open_session(user_data_dir=tmp_path / f"p{headless}", headless=headless).ok
            assert "--password-store=basic" in captured["cmd"], headless
            ab.close_session()
    finally:
        ab.close_session()


def test_snapshot_summary():
    """source: shape"""
    s = ab.BrowserSnapshot(
        ok=True, url="https://example.com", title="Ex", text="hello " * 100,
    )
    out = s.summary(max_chars=40)
    assert "example.com" in out
    assert "Ex" in out
    assert out.endswith("…") or len(out) < 500


@pytest.mark.skipif(not _LIVE_BROWSER, reason="live Chromium tests skipped in CI")
def test_live_open_goto_extract_close():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    ab.close_session()
    try:
        snap = ab.open_session(url="https://example.com", headless=True)
        assert snap.ok, snap.error
        assert "example" in (snap.url or "").lower() or "Example" in (snap.title or "")
        ext = ab.extract(max_chars=2000)
        assert ext.ok, ext.error
        assert "Example" in (ext.title + ext.text)
        st = ab.session_status()
        assert st.ok
    finally:
        closed = ab.close_session()
        assert closed.ok


@pytest.mark.skipif(not _LIVE_BROWSER, reason="live Chromium tests skipped in CI")
def test_live_dump_dom_once():
    """source: invariant live dump dom once"""
    snap = ab.dump_dom_once("https://example.com", max_chars=5000)
    assert snap.ok, snap.error
    assert "Example" in (snap.title + snap.text)


@pytest.mark.skipif(not _LIVE_BROWSER, reason="live Chromium tests skipped in CI")
def test_live_t_browser_extract_flow():
    """source: shape"""
    ab.close_session()
    ctx = MagicMock()
    ctx.project = None
    with patch("xlii.tool_handlers.web._cap_output", side_effect=lambda c, t: t):
        try:
            r = t_browser(ctx, {
                "action": "open",
                "url": "https://example.com",
                "headless": True,
            })
            assert not r.is_error, r.content
            r2 = t_browser(ctx, {"action": "extract", "max_chars": 3000})
            assert not r2.is_error, r2.content
            assert "Example" in r2.content
        finally:
            t_browser(ctx, {"action": "close"})


def test_cdp_socket_roundtrip_mocked():
    """source: shape
    Handshake shape: pure unit smoke via dump_dom path already covers chrome."""
    # Ensure BrowserSnapshot.as_dict is JSON-safe for face meta later.
    d = ab.BrowserSnapshot(ok=True, url="u", title="t", text="x", pid=1).as_dict()
    json.dumps(d)


def test_clear_stale_singleton_removes_dead_lock(tmp_path):
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    lock = tmp_path / "SingletonLock"
    cookie = tmp_path / "SingletonCookie"
    # dead pid
    lock.symlink_to("host-99999999")
    cookie.symlink_to("deadcookie")
    assert ab._clear_stale_singleton(tmp_path) is True
    assert not lock.exists()
    assert not cookie.exists()


def test_clear_stale_singleton_keeps_live_lock(tmp_path):
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    lock = tmp_path / "SingletonLock"
    lock.symlink_to(f"host-{os.getpid()}")
    assert ab._clear_stale_singleton(tmp_path) is False
    # dangling symlink: Path.exists() is False; is_symlink() is the truth
    assert lock.is_symlink()


# --------------------------------------------------------------------------- #
#  snapshot — the controls map the agent acts on (agent-browser-drive.md P1)
# --------------------------------------------------------------------------- #

def _fake_session(cdp_value):
    proc = MagicMock()
    proc.poll.return_value = None
    proc.pid = 4242
    sess = ab.BrowserSession(proc=proc, port=0, user_data_dir=MagicMock(), headless=True)
    sess.ws = MagicMock()
    sess.cdp = MagicMock(return_value={"result": {"value": cdp_value}})
    return sess


def test_snapshot_js_stamps_refs_and_never_returns_passwords():
    """source: invariant snapshot js stamps refs and never returns passwords"""
    js = ab._snapshot_js(50)
    assert "const cap = 50;" in js
    assert "data-xlii-ref" in js
    # refs are restamped every call, so a stale ref cannot name a new element
    assert "removeAttribute('data-xlii-ref')" in js
    assert "'password'" in js and "value=(filled)" in js


def test_snapshot_js_clamps_node_cap():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    assert "const cap = 20;" in ab._snapshot_js(1)
    assert "const cap = 2000;" in ab._snapshot_js(10**6)


def test_session_snapshot_renders_lines_and_counts_overflow():
    """source: shape"""
    sess = _fake_session({
        "title": "Sign in", "url": "https://ex.test/",
        "lines": ['heading1 "Sign in"', '[e1] button "Continue"'],
        "total": 5, "shown": 2,
    })
    snap = sess.snapshot(max_nodes=2)
    assert snap.ok
    assert snap.title == "Sign in"
    assert snap.text.splitlines() == [
        'heading1 "Sign in"', '[e1] button "Continue"', "… 3 more not shown",
    ]
    method, params = sess.cdp.call_args.args
    assert method == "Runtime.evaluate"
    assert "const cap = 20;" in params["expression"]


def test_session_snapshot_empty_page_says_so():
    """source: shape"""
    sess = _fake_session({"title": "", "url": "about:blank", "lines": [], "total": 0})
    assert sess.snapshot().text == "(no headings or controls found)"


def test_session_snapshot_reports_cdp_failure():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    sess = _fake_session({})
    sess.cdp.side_effect = RuntimeError("CDP Runtime.evaluate: boom")
    snap = sess.snapshot()
    assert not snap.ok
    assert "boom" in snap.error


def test_snapshot_without_session_is_an_error():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    ab.close_session()
    assert not ab.snapshot().ok


def test_t_browser_snapshot_routes_to_snapshot():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    ctx = MagicMock()
    ctx.project = None
    fake = ab.BrowserSnapshot(ok=True, url="https://ex.test/", title="T",
                              text='[e1] link "Docs" -> https://ex.test/docs')
    with patch("xlii.tool_handlers.web._cap_output", side_effect=lambda c, t: t), \
         patch.object(ab, "snapshot", return_value=fake) as snap_fn:
        res = t_browser(ctx, {"action": "snapshot", "max_chars": 9000})
    assert not res.is_error
    assert "[e1] link" in res.content
    snap_fn.assert_called_once_with(max_chars=9000)


def test_browser_schema_lists_snapshot():
    """source: shape"""
    from xlii.tool_schemas import BUILTIN_TOOLS

    tool = next(t for t in BUILTIN_TOOLS if t.name == "browser")
    props = tool.parameters["properties"]
    assert "snapshot" in props["action"]["enum"]


_SIGN_IN_PAGE = b"""<!doctype html><html><head><title>Sign in</title></head><body>
<main><h1>Sign in</h1>
<label for=em>Email</label><input id=em type=email required>
<label>Password <input type=password value="hunter2"></label>
<button type=submit>Continue</button><button disabled>Later</button>
<button style="display:none">Ghost</button>
<div aria-hidden=true><a href="/hidden">Hidden link</a></div>
<a href="/reset"><img alt="Forgot password?" src=""></a>
</main></body></html>"""


@pytest.mark.skipif(not _LIVE_BROWSER, reason="live Chromium tests skipped in CI")
def test_live_snapshot_maps_a_sign_in_page():
    """source: spec proposals/typed-workbenches.md (browser path 3) and proposals/agent-browser-drive.md P1"""
    import http.server
    import threading

    class _H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(_SIGN_IN_PAGE)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    ab.close_session()
    try:
        assert ab.open_session(url=url, headless=True).ok
        snap = ab.snapshot()
        assert snap.ok, snap.error
        lines = snap.text.splitlines()
        assert lines == [
            'heading1 "Sign in"',
            '[e1] textbox "Email" (required)',
            '[e2] textbox "Password" value=(filled)',
            '[e3] button "Continue"',
            '[e4] button "Later" (disabled)',
            f'[e5] link "Forgot password?" -> {url}reset',
        ]
        assert "hunter2" not in snap.text
        # a second snapshot restamps from e1 — no stale refs pile up
        assert ab.snapshot().text.splitlines()[1].startswith("[e1] ")
    finally:
        ab.close_session()
        srv.shutdown()


# --- the window line: a result says whether the owner can see the browser ---


class _FakeLiveSession:
    """A live session with no Chromium behind it."""

    last_url = "https://ex.test/"
    last_title = "T"

    def __init__(self, headless: bool):
        self.headless = headless
        self.proc = MagicMock(pid=7)

    def alive(self):
        return True

    def close(self):
        pass


def _run_browser(args, **patches):
    ctx = MagicMock()
    ctx.project = None
    with patch("xlii.tool_handlers.web._cap_output", side_effect=lambda c, t: t):
        if not patches:
            return t_browser(ctx, args)
        name, value = next(iter(patches.items()))
        with patch.object(ab, name, return_value=value):
            return t_browser(ctx, args)


def test_a_dump_result_says_the_owner_saw_nothing(monkeypatch):
    """source: owner 2026-12-07 "i just asked it to open a browswer and it did not. but it claimed it did\""""
    page = ab.BrowserSnapshot(ok=True, url="https://ex.test/", title="T", text="pet doors")
    monkeypatch.setattr(ab, "_safe_url", lambda u: u)
    monkeypatch.setattr(ab, "open_session", lambda **k: page)
    monkeypatch.setattr(ab, "extract", lambda **k: page)
    monkeypatch.setattr(ab, "close_session", lambda: ab.BrowserSnapshot(ok=True))
    res = _run_browser({"action": "dump", "url": "https://ex.test/"})
    assert not res.is_error
    assert f"window: {ab.WINDOW_NONE}" in res.content
    assert "the owner saw nothing" in res.content
    assert ab.WINDOW_SHOWN not in res.content


def test_a_dump_is_always_hidden(monkeypatch):
    """source: live turn 0236, 2026-12-07: four dumps on a desk with a display opened no window"""
    seen = {}

    def fake_open(**kw):
        seen.update(kw)
        return ab.BrowserSnapshot(ok=False, error="stop here")

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(ab, "_safe_url", lambda u: u)
    monkeypatch.setattr(ab, "close_session", lambda: ab.BrowserSnapshot(ok=True))
    monkeypatch.setattr(ab, "open_session", fake_open)
    ab.dump_dom_once("https://ex.test/")
    assert seen["headless"] is True


def test_a_visible_session_result_says_on_the_owners_screen(monkeypatch):
    """source: invariant a browser result names where the window is, so the model never has to guess"""
    monkeypatch.setattr(ab, "_SESSION", _FakeLiveSession(headless=False))
    page = ab.BrowserSnapshot(ok=True, url="https://ex.test/", title="T", text="hello")
    res = _run_browser({"action": "extract"}, extract=page)
    assert f"window: {ab.WINDOW_SHOWN}" in res.content


def test_a_hidden_session_result_says_the_owner_sees_nothing(monkeypatch):
    """source: invariant a browser result names where the window is, so the model never has to guess"""
    monkeypatch.setattr(ab, "_SESSION", _FakeLiveSession(headless=True))
    page = ab.BrowserSnapshot(ok=True, url="https://ex.test/", title="T", text="hello")
    res = _run_browser({"action": "extract"}, extract=page)
    assert f"window: {ab.WINDOW_HIDDEN}" in res.content
    assert ab.WINDOW_SHOWN not in res.content


def test_close_and_errors_carry_no_window_line(monkeypatch):
    """source: invariant no window line where there is no window to speak of"""
    monkeypatch.setattr(ab, "_SESSION", None)
    closed = _run_browser({"action": "close"})
    assert "window:" not in closed.content
    failed = _run_browser({"action": "extract"})
    assert failed.is_error and "window:" not in failed.content


def test_browser_schema_tells_dump_from_open():
    """source: owner 2026-12-07 "i just asked it to open a browswer and it did not. but it claimed it did\""""
    from xlii.tool_schemas import BUILTIN_TOOLS

    tool = next(t for t in BUILTIN_TOOLS if t.name == "browser")
    assert "the owner sees nothing" in tool.description
    assert ab.WINDOW_SHOWN in tool.description
    assert "hidden" in tool.parameters["properties"]["action"]["description"]
