"""Face Options prefs survive a restart (punch-list item 3, 2026-09-28).

The desktop face spawns `xlii serve --face --handshake`, which binds an
ephemeral port, so the webview loads from a new origin every launch and its
localStorage starts empty. A browser-only pref (Autosnap, Show background)
therefore reset on every restart. They are now mirrored into config.json the
way skin / F-keys / top menu / bold already were, and chrome_state hands them
back to the face on connect."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state


def _server(tmp_path):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    return server


def test_config_defaults_and_chrome_state_fields():
    """source: spec proposals/face-flow-punchlist.md (item 3, 2026-09-28)"""
    from xlii.config import GlobalConfig
    from xlii.turn_events import ChromeState

    cfg = GlobalConfig()
    assert cfg.face_autosnap is False and cfg.face_background is True
    cs = ChromeState()
    assert cs.face_autosnap is False and cs.face_background is True


def test_server_persists_autosnap_and_background(tmp_path):
    """source: spec proposals/face-flow-punchlist.md (item 3, 2026-09-28)"""
    server = _server(tmp_path)
    saved: list[int] = []
    server.state.cfg = SimpleNamespace(face_autosnap=False, face_background=True,
                                       save=lambda: saved.append(1))
    server._dispatch_client_message("set_face_autosnap", {"type": "set_face_autosnap", "on": True},
                                    conn_glass=False, mode="full")
    server._dispatch_client_message("set_face_background", {"type": "set_face_background", "on": "off"},
                                    conn_glass=False, mode="full")
    assert server.state.cfg.face_autosnap is True
    assert server.state.cfg.face_background is False
    assert len(saved) == 2
    # junk is ignored, never flips the pref
    server._dispatch_client_message("set_face_autosnap", {"type": "set_face_autosnap", "on": "maybe"},
                                    conn_glass=False, mode="full")
    assert server.state.cfg.face_autosnap is True and len(saved) == 2


def test_chrome_state_hands_the_prefs_back(tmp_path):
    """source: spec proposals/face-flow-punchlist.md (item 3, 2026-09-28)"""
    server = _server(tmp_path)
    server.state.cfg = SimpleNamespace(face_autosnap=True, face_background=False)
    ev = server.chrome_state()
    assert ev["face_autosnap"] is True and ev["face_background"] is False


def test_the_face_mirrors_on_toggle_and_applies_only_on_change():
    """source: shape"""
    app = (ASSETS / "js/app.js").read_text()
    assert '{ type: "set_face_autosnap", on: !!on }' in app
    assert '{ type: "set_face_background", on: !!on }' in app
    # chrome_state arrives often; turning autosnap on jumps to the latest line,
    # so the face applies the config copy ONLY when it differs from the current.
    assert "!!ev.face_autosnap !== !!window.__xliiAutosnap()" in app
    assert "!!ev.face_background !== backgroundVisible()" in app


def test_the_hub_open_state_and_width_persist(tmp_path):
    """source: spec proposals/face-flow-punchlist.md (item 3, 2026-09-28)
    The desk hub forgot it was open (and its dragged width) on every
    restart, for the same fresh-origin reason as autosnap. Both are in
    config now; chrome_state hands them back."""
    from xlii.config import GlobalConfig
    from xlii.turn_events import ChromeState

    assert GlobalConfig().face_hub_open is False and GlobalConfig().face_hub_width == 0
    assert ChromeState().face_hub_open is False and ChromeState().face_hub_width == 0
    server = _server(tmp_path)
    saved: list[int] = []
    server.state.cfg = SimpleNamespace(face_hub_open=False, face_hub_width=0, save=lambda: saved.append(1))
    send = lambda msg: server._dispatch_client_message(msg["type"], msg, conn_glass=False, mode="full")
    send({"type": "set_face_hub", "open": True})
    send({"type": "set_face_hub", "width": 300})
    assert server.state.cfg.face_hub_open is True and server.state.cfg.face_hub_width == 300
    assert len(saved) == 2
    for junk in ({"open": "yes"}, {"width": 5}, {"width": True}, {"width": "wide"}):
        send({"type": "set_face_hub", **junk})
    assert server.state.cfg.face_hub_open is True and server.state.cfg.face_hub_width == 300
    assert len(saved) == 2
    ev = server.chrome_state()
    assert ev["face_hub_open"] is True and ev["face_hub_width"] == 300


def test_the_face_sends_hub_prefs_and_applies_them_carefully():
    """source: shape"""
    panes = (ASSETS / "js/panes.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    assert 'wire.send({ type: "set_face_hub", ...pref })' in panes
    assert "this._sendHubPref({ open: true });" in panes and "this._sendHubPref({ open: false });" in panes
    assert "this._sendHubPref({ width: w });" in panes
    # never on the phone, only on a change, and not right after a local click
    apply = panes.split("applyHubPrefs(open, width) {", 1)[1].split("\n  }\n", 1)[0]
    assert "if (this._isPhone()) return;" in apply
    assert "Date.now() - this._hubLocalAt < 2000" in apply
    assert "open === hub.hidden" in apply
    assert "window.__xliiDeck.applyHubPrefs(!!ev.face_hub_open" in app


def test_the_dragged_split_persists(tmp_path):
    """source: spec proposals/face-flow-punchlist.md (item 3, 2026-09-28)
    The two-pane split you dragged reset on every restart (localStorage
    only, fresh origin per launch). It is in config now as the left column's
    percent; chrome_state hands it back and the face takes it over the knob."""
    from xlii.config import GlobalConfig
    from xlii.turn_events import ChromeState

    assert GlobalConfig().face_split_pct == 0 and ChromeState().face_split_pct == 0
    server = _server(tmp_path)
    saved: list[int] = []
    server.state.cfg = SimpleNamespace(face_split_pct=0, save=lambda: saved.append(1))
    send = lambda msg: server._dispatch_client_message(msg["type"], msg, conn_glass=False, mode="full")
    send({"type": "set_face_split", "pct": 62})
    assert server.state.cfg.face_split_pct == 62 and len(saved) == 1
    for junk in (0, 100, True, "62", None):
        send({"type": "set_face_split", "pct": junk})
    assert server.state.cfg.face_split_pct == 62 and len(saved) == 1
    assert server.chrome_state()["face_split_pct"] == 62
    server.state.cfg.face_split_pct = 140                       # a hand-edited config
    assert server.chrome_state()["face_split_pct"] == 0


def test_the_face_sends_the_split_on_drag_end_and_applies_it_first():
    """source: shape"""
    resize = (ASSETS / "js/pane_resize.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    assert 'wire.send({ type: "set_face_split", pct })' in resize
    assert "if (pct > 0) sendSplit(pct);" in resize
    chrome = resize.split("export function applyPaneChrome(", 1)[1].split("\n}\n", 1)[0]
    assert chrome.index("applyConfigSplit(splitPct)") < chrome.index("if (first && hasStoredSplit()) return;")
    apply = resize.split("function applyConfigSplit(pct) {", 1)[1].split("\n}\n", 1)[0]
    assert "Date.now() - splitLocalAt < 2000" in apply and "p === storedSplitPct()" in apply
    assert "splitPct: ev.face_split_pct," in app
