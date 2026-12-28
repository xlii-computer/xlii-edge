"""One curtain, then the owner's face (proposals/face-launch-curtain.md, built
2026-10-01).

Launching the face was five seconds of the stock face changing into the
owner's look, one preference at a time. Now the page is served already
dressed (the saved look on <html>), a first-loaded module hands it to the
face's own readers, and a splash curtain covers the first paint until the
first chrome_state has been applied."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state
from xlii.serve_face import http as H

ROOT = Path(__file__).resolve().parents[1]


class _Conn:
    def __init__(self):
        self.out = b""

    def sendall(self, b):
        self.out += b


def test_dress_attrs_take_only_plain_tokens():
    """source: invariant dress attrs take only plain tokens"""
    attrs = H._dress_attrs({"skin": "pack:claw", "hub_side": "right", "bold": "1", "hub_w": 310,
                            "split": 62, "bg": "0", "hub_open": "1"})
    for frag in ('data-skin="pack:claw"', 'data-hub-side="right"', 'data-bold="1"',
                 'data-hub-w="310"', 'data-split="62"', 'data-bg="0"', 'data-hub-open="1"'):
        assert frag in attrs
    evil = H._dress_attrs({"skin": 'x" onload="alert(1)', "hub_side": "<b>"})
    assert evil == ""
    assert H._dress_attrs(None) == "" and H._dress_attrs({}) == ""


def test_the_served_page_is_dressed(tmp_path):
    """source: spec proposals/face-launch-curtain.md (one curtain, then the owner's face)"""
    conn = _Conn()
    H._serve_static(conn, "/", ASSETS, dress={"skin": "light", "hub_side": "right"})
    head = conn.out.split(b"<head", 1)[0]
    assert b'<html lang="en" data-skin="light" data-hub-side="right"' in head
    conn2 = _Conn()
    H._serve_static(conn2, "/", ASSETS, view_phone=True, dress={"bold": "1"})
    assert b'<html lang="en" data-view="phone" data-bold="1"' in conn2.out
    conn3 = _Conn()
    H._serve_static(conn3, "/css/face.css", ASSETS, dress={"skin": "light"})
    assert b"data-skin" not in conn3.out.split(b"\r\n\r\n", 1)[0]   # only index.html is dressed


def test_face_dress_reads_the_saved_look(tmp_path, monkeypatch):
    """source: spec proposals/face-launch-curtain.md (one curtain, then the owner's face)"""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    monkeypatch.setattr("xlii.skin_packs.is_known_skin", lambda s: s == "light")
    server.state.cfg = SimpleNamespace(face_skin="light", hub_side="right", face_bold=True,
                                       face_background=False, face_hub_open=True,
                                       face_hub_width=300, face_split_pct=62)
    assert server.face_dress() == {"skin": "light", "hub_side": "right", "bold": "1", "bg": "0",
                                   "hub_open": "1", "hub_w": 300, "split": 62,
                                   "backdrop": "off"}   # the tape background's mode
    server.state.cfg = SimpleNamespace(face_skin="nope", hub_side="up", face_split_pct=400)
    d = server.face_dress()
    assert "skin" not in d and "hub_side" not in d and "split" not in d


def test_the_boot_module_runs_first_and_seeds_the_readers():
    """source: shape"""
    app = (ASSETS / "js/app.js").read_text()
    boot = (ASSETS / "js/boot_dress.js").read_text()
    first_import = next(line for line in app.splitlines() if line.startswith("import "))
    assert "./boot_dress.js" in first_import
    for key in ('"xlii-face-skin", d.skin', '"xlii.face.bold", d.bold', '"xlii.face.background", d.bg',
                '"xlii.face.hub", d.hubOpen', '"xlii.face.hubw", d.hubW', '"xlii-face-split-left", d.split'):
        assert f"put({key})" in boot


def test_the_curtain_covers_until_the_look_is_applied():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    css = (ASSETS / "css/face.css").read_text()
    app = (ASSETS / "js/app.js").read_text()
    assert html.index('id="curtain"') < html.index('id="shell"')
    # the image is this launch's splash, set by the server; none → black + loading…
    assert H._CURTAIN_IMG.decode() in html and '<p class="curtain-note">loading…</p>' in html
    assert "#curtain { position: fixed; inset: 0; z-index: 1000;" in css and "background: #000;" in css
    assert "#curtain.lifting { opacity: 0;" in css
    # it lifts on boot_done (the whole connect sequence drawn), never on the
    # first chrome_state — that was a half-second blip before the slow parts
    chrome = app.split('case "chrome_state":', 1)[1].split("break;", 1)[0]
    assert "liftCurtain" not in chrome
    done = app.split('case "boot_done":', 1)[1].split("break;", 1)[0]
    assert "liftCurtain();" in done
    assert "setTimeout(liftCurtain, 20000);" in app           # never a stuck splash


def test_the_desktop_boot_page_shows_the_picked_splash_and_passes_it_on():
    """source: shape"""
    boot = (ROOT / "desktop/boot/index.html").read_text()
    rs = (ROOT / "desktop/src-tauri/src/main.rs").read_text()
    assert 'await t.core.invoke("splash")' in boot and 'splashQ = "&splash=" + encodeURIComponent(s.name);' in boot
    assert "+ encodeURIComponent(h.token) + splashQ" in boot
    assert '<p id="msg">loading…</p>' in boot
    # the Rust side picks once, serves it to the boot page, and adds it to its own navigate
    assert "*app.state::<SidecarState>().splash.lock().unwrap() = pick_splash();" in rs
    assert 'format!("&splash={}", s.name)' in rs
    handlers = rs.split("generate_handler![", 1)[1].split("]", 1)[0]
    assert "splash" in [h.strip() for h in handlers.split(",")]
    assert '"allow-splash"' in (ROOT / "desktop/src-tauri/capabilities/default.json").read_text()


def test_the_server_says_boot_done_after_the_whole_connect_sequence():
    """source: shape"""
    import inspect

    src = inspect.getsource(H)
    i_tape = src.index("server.sync_stream()")
    i_slots = src.index("server.deck.send_slots()")
    i_done = src.index('server.send({"type": "boot_done"})')
    i_reader = src.index("server.reader(", i_done)
    assert i_slots < i_done and i_tape < i_done < i_reader
