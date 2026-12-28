"""The tape background — global pairings over any skin (owner, 2026-10-03:
"you can pick pairing a, b, or c … but the pairings are customizable. point
to your own bg somewhere" · "global, but let skins keep their own as the
default")."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.test_face_assets import ASSETS
from xlii.serve_face import backdrops as B
from xlii.serve_face import http as H


class _Conn:
    def __init__(self):
        self.out = b""

    def sendall(self, b):
        self.out += b


@pytest.fixture
def folder(tmp_path, monkeypatch):
    d = tmp_path / "backdrops"
    d.mkdir()
    (d / "dusk.png").write_bytes(b"PNGDUSK")
    (d / "shop.jpg").write_bytes(b"JPGSHOP")
    (d / "notes.txt").write_text("no")
    monkeypatch.setattr(B, "backdrops_dir", lambda: d)
    return d


def _cfg(choice="skin", bg=True, **pairs):
    return SimpleNamespace(face_background=bg, face_backdrop=choice, face_backdrops=pairs)


def test_pairings_parse_and_refuse(folder, tmp_path):
    """source: invariant pairings parse and refuse"""
    outside = tmp_path / "elsewhere.webp"
    outside.write_bytes(b"W")
    cfg = _cfg(a={"talk": "dusk.png", "lab": "shop.jpg", "fit": "cover", "opacity": 3},
               b={"talk": str(outside)},                         # one image: both postures
               c={"talk": "missing.png"},
               d={"talk": "notes.txt"},
               skin={"talk": "dusk.png"},
               e={"talk": "dusk.png", "fit": "stretch", "texture": "keep"})
    pairs, problems = B.parse_backdrops(cfg)
    assert sorted(pairs) == ["a", "b", "e"]
    assert pairs["a"].talk == folder / "dusk.png" and pairs["a"].lab == folder / "shop.jpg"
    assert pairs["a"].fit == "cover" and pairs["a"].opacity == 1.0       # clamped
    assert pairs["b"].talk == pairs["b"].lab == outside.resolve()
    assert pairs["e"].fit == "stamp" and pairs["e"].keep_texture
    text = " | ".join(problems)
    assert "missing.png: not found" in text and "not a png" in text
    assert "'skin': not a usable pairing name" in text and "fit must be" in text


def test_choice_defaults_to_the_skin_and_off_is_the_old_toggle(folder):
    """source: spec proposals/tape-background.md"""
    pairs = {"a": {"talk": "dusk.png"}}
    assert B.backdrop_choice(_cfg(**pairs)) == "skin"
    assert B.backdrop_choice(_cfg("a", **pairs)) == "a"
    assert B.backdrop_choice(_cfg("zz", **pairs)) == "skin"          # gone → the theme's own
    assert B.backdrop_choice(_cfg("a", bg=False, **pairs)) == "off"
    assert B.backdrop_state(_cfg(**pairs)) == {"mode": "skin"}
    st = B.backdrop_state(_cfg("a", **pairs))
    assert st["mode"] == "custom" and st["fit"] == "stamp" and st["texture"] == "drop"
    assert st["talk"].startswith("/backdrop/a/talk?v=") and st["lab"].startswith("/backdrop/a/lab?v=")


def test_the_route_serves_only_the_named_file(folder):
    """source: invariant the route serves only the named file"""
    server = SimpleNamespace(state=SimpleNamespace(cfg=_cfg("a", a={"talk": "dusk.png", "lab": "shop.jpg"})))
    conn = _Conn()
    assert H._serve_backdrop(conn, "/backdrop/a/lab?v=1", server) is True
    assert b"200 OK" in conn.out and b"image/jpeg" in conn.out and conn.out.endswith(b"JPGSHOP")
    for bad in ("/backdrop/a/side", "/backdrop/zz/talk", "/backdrop/a", "/backdrop/../config.json",
                "/backdrop/a/talk/../../x"):
        c = _Conn()
        assert H._serve_backdrop(c, bad, server) is True and b"404" in c.out, bad
    assert H._serve_backdrop(_Conn(), "/css/face.css", server) is False


def test_the_page_arrives_dressed_with_the_mode():
    """source: spec proposals/tape-background.md"""
    assert ' data-backdrop="off"' in H._dress_attrs({"backdrop": "off"})
    assert ' data-backdrop="custom"' in H._dress_attrs({"backdrop": "custom"})


def test_config_row_sets_off_skin_or_a_pairing(folder, tmp_path):
    """source: spec proposals/tape-background.md"""
    from xlii import active_session
    from xlii.config import GlobalConfig
    from xlii.panes.face_config import FaceConfigPane
    from tests.test_serve_face import _fake_state

    cfg = GlobalConfig()
    cfg.face_backdrops = {"a": {"talk": "dusk.png", "lab": "shop.jpg", "fit": "cover"},
                          "b": {"talk": "missing.png"}}
    cfg.save = lambda: None
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r for r in pane.render().rows}
        assert rows["backdrop"].text == "tape background · skin"
        assert [v for v, _ in rows["backdrop"].choices] == ["off", "skin", "a"]
        assert rows["backdroprow:a"].text.strip() == "a · talk dusk.png · lab shop.jpg · cover · 12%"
        assert "missing.png: not found" in rows["backdropbad:0"].text
        assert pane.apply_value("faceconfig://backdrop", "a")
        assert (cfg.face_background, cfg.face_backdrop) == (True, "a")
        pane.apply_value("faceconfig://backdrop", "off")
        assert cfg.face_background is False and B.backdrop_choice(cfg) == "off"
        pane.apply_value("faceconfig://backdrop", "skin")
        assert B.backdrop_choice(cfg) == "skin"
    finally:
        active_session.set_active_session(prev)


def test_the_face_paints_it():
    """source: shape"""
    css = (ASSETS / "css/face.css").read_text()
    app = (ASSETS / "js/app.js").read_text()
    # off strips the skin's textures too, and a pairing yields nothing to pack tints
    assert 'html[data-bg="0"],\nhtml[data-backdrop="custom"][data-backdrop-texture="drop"] {' in css
    assert "--texture-transcript: none !important;" in css
    assert 'html[data-backdrop="custom"] .stream-mark[data-posture="code"]' in css
    assert "filter: none !important;" in css
    assert "if (ev.face_backdrop) {\n    applyBackdrop(ev.face_backdrop);" in app
    assert 'document.documentElement.dataset.bg = on ? "1" : "0";' in app


# ------------------------------------------------------------------ the drop page (2026-10-05)
# Owner: "the other way of finding the config folder is too cumbersome for a gui this fancy".

def _img(fmt, size=(24, 16)):
    """Real image bytes (the server now reads the header, so a fake prefix is refused)."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (40, 90, 160)).save(buf, format=fmt)
    return buf.getvalue()


PNG = _img("PNG")
JPG = _img("JPEG")
WEBP = _img("WEBP")
WEBP_HEAD = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 40


def test_the_dropped_bytes_are_sniffed_capped_and_written_as_the_pairings_file(folder, monkeypatch):
    """source: shape"""
    assert B.sniff_image(PNG) == ".png" and B.sniff_image(JPG) == ".jpg" and B.sniff_image(WEBP_HEAD) == ".webp"
    assert B.save_dropped_image("lab", WEBP_HEAD)[1].startswith("not a readable image")   # a header alone is no image
    assert B.sniff_image(b"GIF89a....") == ".gif" and B.sniff_image(b"<svg/>") == "" and B.sniff_image(b"") == ""
    rel, why = B.save_dropped_image("talk", PNG)
    assert (rel, why) == ("mine/talk.png", "") and (folder / "mine" / "talk.png").read_bytes() == PNG
    rel, _ = B.save_dropped_image("talk", JPG)                               # a new type replaces the old file
    assert rel == "mine/talk.jpg" and sorted(p.name for p in (folder / "mine").iterdir()) == ["talk.jpg"]
    assert B.save_dropped_image("lab", b"not an image")[1] == "not a png / jpg / webp / gif"
    assert B.save_dropped_image("desk", PNG)[1].startswith("posture must be talk or lab")
    assert B.save_dropped_image("talk", b"")[1] == "empty file"
    monkeypatch.setattr(B, "_MAX_BYTES", 16)
    assert B.save_dropped_image("talk", PNG)[1] == "larger than 0 MB"
    assert B.save_dropped_image("talk", PNG, pairing="skin")[1] == "'skin': not a usable pairing name"


def test_a_drop_makes_the_pairing_the_choice_with_cover_at_a_quarter_and_clear_falls_back(folder):
    """source: shape"""
    cfg = _cfg("skin", True)
    cfg.face_backdrops = {}
    B.save_dropped_image("talk", PNG)
    spec = B.set_pairing_image(cfg, "talk", "mine/talk.png")
    assert spec == {"talk": "mine/talk.png", "fit": "cover", "opacity": 0.25}
    assert (cfg.face_backdrop, cfg.face_background) == ("mine", True) and B.backdrop_choice(cfg) == "mine"
    st = B.page_state(cfg)
    assert st["active"] and st["has_pairing"] and st["talk"]["file"] == "talk.png" and st["talk"]["url"].startswith("/backdrop/mine/talk?v=")
    assert st["lab"] == {"file": "", "url": "", "problem": ""} and st["fit"] == "cover" and st["opacity"] == 0.25
    assert st["dir"] == str(folder / "mine") and st["problems"] == []
    # adjustments are validated by name
    assert B.adjust_pairing(cfg, fit="tile", opacity=0.5, texture="keep") == (True, "")
    assert cfg.face_backdrops["mine"] == {"talk": "mine/talk.png", "fit": "tile", "opacity": 0.5, "texture": "keep"}
    assert B.adjust_pairing(cfg, fit="stretch") == (False, "fit must be stamp, cover or tile")
    assert B.adjust_pairing(cfg, opacity=7) == (False, "opacity must be between 0.02 and 1")
    assert B.adjust_pairing(cfg, texture="maybe") == (False, "texture must be keep or drop")
    assert cfg.face_backdrops["mine"]["fit"] == "tile"                      # a refusal moved nothing
    # a second image for lab, then clearing talk keeps the pairing; clearing both drops it
    B.save_dropped_image("lab", JPG)
    B.set_pairing_image(cfg, "lab", "mine/lab.jpg")
    assert B.clear_pairing_image(cfg, "talk") == (True, "")
    assert not (folder / "mine" / "talk.png").exists() and cfg.face_backdrops["mine"]["lab"] == "mine/lab.jpg"
    assert B.backdrop_choice(cfg) == "mine"
    assert B.clear_pairing_image(cfg, "lab") == (True, "")
    assert "mine" not in cfg.face_backdrops and cfg.face_backdrop == "skin" and not (folder / "mine" / "lab.jpg").exists()
    assert B.adjust_pairing(cfg, fit="cover") == (False, "drop an image first")
    assert B.clear_pairing_image(cfg, "desk")[0] is False
    # a hand-written pairing pointing outside the folder is never deleted by clear
    outside = folder.parent / "keep.png"
    outside.write_bytes(PNG)
    cfg.face_backdrops = {"mine": {"talk": str(outside)}}
    B.clear_pairing_image(cfg, "talk")
    assert outside.exists()


def test_the_wire_takes_a_browser_drop_a_desktop_path_adjustments_and_the_choice(folder, tmp_path):
    """source: spec proposals/tape-background.md"""
    import base64

    from tests.test_face_prefs_persist import _server

    server = _server(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    saved: list = []
    server.state.cfg = _cfg("skin", True)
    server.state.cfg.face_backdrops = {}
    server.state.cfg.save = lambda: saved.append(1)
    d = lambda kind, msg: server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=False, mode="full")  # noqa: E731
    d("backdrop_page", {})
    assert sent[-1]["type"] == "backdrop_page" and sent[-1]["mode"] == "skin" and not sent[-1]["has_pairing"]
    d("backdrop_drop", {"posture": "talk", "name": "evil.exe", "b64": base64.b64encode(PNG).decode()})
    assert (folder / "mine" / "talk.png").exists() and saved == [1]          # the bytes name the type, not the file name
    kinds = [m["type"] for m in sent[-3:]]
    assert kinds[-2:] == ["chrome_state", "backdrop_page"]                   # the tape repaints, the page refreshes
    assert sent[-2]["face_backdrop"]["mode"] == "custom" and sent[-1]["active"] is True
    # junk and non-images are refused by name; nothing saved
    d("backdrop_drop", {"posture": "lab", "b64": "***"})
    assert sent[-3]["type"] == "meta_message" and "invalid base64" in sent[-3]["text"] and saved == [1]
    assert [m["type"] for m in sent[-2:]] == ["chrome_state", "backdrop_page"]   # a refusal re-sends both
    d("backdrop_drop", {"posture": "lab", "b64": base64.b64encode(b"<svg/>").decode()})
    assert "not a png" in sent[-3]["text"] and saved == [1]
    # the desktop window hands a path; the first one is read on this machine
    server.client_tauri = True
    src = tmp_path / "shop.webp"
    src.write_bytes(WEBP)
    d("backdrop_paths", {"posture": "lab", "paths": [str(src), "/nope"]})
    assert (folder / "mine" / "lab.webp").exists() and saved == [1, 1]
    d("backdrop_paths", {"posture": "lab", "paths": ["relative.png"]})
    assert "not an image file" in sent[-3]["text"] and saved == [1, 1]
    # fit / opacity / texture, then the choice itself
    d("backdrop_set", {"fit": "tile", "opacity": 0.4})
    assert server.state.cfg.face_backdrops["mine"]["fit"] == "tile" and sent[-1]["opacity"] == 0.4
    d("backdrop_set", {"mode": "skin"})
    assert B.backdrop_choice(server.state.cfg) == "skin" and sent[-1]["active"] is False
    d("backdrop_set", {"mode": "mine"})
    assert B.backdrop_choice(server.state.cfg) == "mine"
    d("backdrop_set", {"mode": "off"})
    assert server.state.cfg.face_background is False and sent[-1]["mode"] == "off"
    d("backdrop_set", {"mode": "elsewhere"})
    assert "no such choice" in sent[-3]["text"]
    n = len(saved)
    d("backdrop_clear", {"posture": "talk"})
    assert not (folder / "mine" / "talk.png").exists() and len(saved) == n + 1 and sent[-1]["talk"]["file"] == ""


def test_the_face_carries_the_page():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    app = (ASSETS / "js/app.js").read_text()
    pagejs = (ASSETS / "js/backdrop_page.js").read_text()
    menu = (ASSETS / "js/menubar.js").read_text()
    inp = (ASSETS / "js/input.js").read_text()
    css = (ASSETS / "css/face.css").read_text()
    assert '<div id="bgpage" hidden>' in html and 'data-posture="talk"' in html and 'data-posture="lab"' in html
    assert 'accept="image/png,image/jpeg,image/webp,image/gif"' in html
    assert 'case "backdrop_page":' in app and "installBackdropPage(wire);" in app
    assert "window.__xliiOpenBackdropPage = openBackdropPage;" in app
    assert 'id: "opt:backdrop"' in menu and "window.__xliiOpenBackdropPage()" in menu
    # the page owns a desktop drop while it is open; the input bar stands down
    assert 'const page = document.getElementById("bgpage");\n        if (page && !page.hidden) return;' in inp
    assert 'type: "backdrop_paths"' in pagejs and 'type: "backdrop_drop"' in pagejs and "e.stopPropagation()" in pagejs
    assert "#bgpage[hidden] { display: none; }" in css


def test_a_broken_pairing_or_junk_message_never_takes_the_socket_down_and_the_page_hears_why(folder, tmp_path):
    """source: invariant a broken pairing or junk message never takes the socket down and the page hears why"""
    import base64

    from tests.test_face_prefs_persist import _server

    server = _server(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    server.state.cfg = _cfg("mine", True)
    server.state.cfg.face_backdrops = {"mine": "junk"}
    server.state.cfg.save = lambda: None
    server.client_tauri = True
    d = lambda kind, msg: server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=False, mode="full")  # noqa: E731
    # the page renders over a pairing that is not an object, and names it without a traceback
    assert B.page_state(server.state.cfg)["has_pairing"] is False
    d("backdrop_page", {})
    assert sent[-1]["type"] == "backdrop_page" and sent[-1]["mode"] == "skin"
    # a drop against it heals the shape (the file lands, the pairing becomes an object)
    d("backdrop_drop", {"posture": "lab", "b64": base64.b64encode(JPG).decode()})
    assert server.state.cfg.face_backdrops["mine"]["lab"] == "mine/lab.jpg" and sent[-1]["active"] is True
    # junk b64 types, bad shapes under adjust and clear: refused, reader alive, the page carries the reason
    for payload in ({"posture": "talk", "b64": 123}, {"posture": "talk", "b64": ["x"]}):
        d("backdrop_drop", payload)
        assert sent[-1]["type"] == "backdrop_page" and sent[-1]["problems"][0] == "invalid base64"
    server.state.cfg.face_backdrops = "junk"
    d("backdrop_set", {"fit": "tile"})
    assert sent[-1]["problems"][0] == "drop an image first" and server.state.cfg.face_backdrops == "junk"
    d("backdrop_clear", {"posture": "lab"})
    assert sent[-1]["type"] == "backdrop_page"                                 # survived
    # a page-state failure of any other kind is still a page, not a Python error on the status line
    server.state.cfg = None
    d("backdrop_page", {})
    assert sent[-1]["type"] == "backdrop_page"


def test_a_refused_set_moves_nothing_and_the_tape_is_resent(folder, tmp_path):
    """source: invariant a refused set moves nothing and the tape is resent"""
    from tests.test_face_prefs_persist import _server

    server = _server(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    saved: list = []
    server.state.cfg = _cfg("mine", True, mine={"talk": "dusk.png", "fit": "cover", "opacity": 0.25})
    server.state.cfg.save = lambda: saved.append(1)
    d = lambda kind, msg: server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=False, mode="full")  # noqa: E731
    d("backdrop_set", {"mode": "off", "opacity": "x"})
    assert server.state.cfg.face_background is True and saved == []          # the mode did not move ahead of the bad opacity
    assert [m["type"] for m in sent[-3:]] == ["meta_message", "chrome_state", "backdrop_page"]
    assert sent[-1]["problems"][0] == "opacity must be a number" and sent[-1]["mode"] == "mine"
    d("backdrop_set", {"mode": "skin", "fit": "stretch"})
    assert server.state.cfg.face_backdrop == "mine" and server.state.cfg.face_backdrops["mine"]["fit"] == "cover"
    d("backdrop_set", {"mode": "skin", "fit": "tile"})
    assert server.state.cfg.face_backdrop == "skin" and server.state.cfg.face_backdrops["mine"]["fit"] == "tile" and saved == [1]


def test_a_path_drop_is_the_desktop_windows_alone_and_a_miss_says_one_thing(folder, tmp_path):
    """source: shape"""
    from tests.test_face_prefs_persist import _server

    server = _server(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    server.state.cfg = _cfg("skin", True)
    server.state.cfg.face_backdrops = {}
    server.state.cfg.save = lambda: None
    d = lambda kind, msg: server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=False, mode="full")  # noqa: E731
    src = tmp_path / "ok.png"
    src.write_bytes(PNG)
    # a browser (no tauri in its hello) may not name a path on this machine
    d("backdrop_paths", {"posture": "talk", "paths": [str(src)]})
    assert "desktop window" in sent[-1]["problems"][0] and not (folder / "mine").exists()
    server.apply_view_posture(client_view="desk", viewport_w=1400, pointer="fine", tauri=True)
    assert server.client_tauri is True
    # missing, unreadable-looking, wrong type, relative, junk: the same words every time
    for raw in ["/etc/nonexistent-zzz", "/etc/hostname", "relative.png", 5, "a\x00b", str(tmp_path)]:
        d("backdrop_paths", {"posture": "talk", "paths": [raw]})
        assert sent[-1]["problems"][0] == "not an image file", raw
    (tmp_path / "text.png").write_text("not really")
    d("backdrop_paths", {"posture": "talk", "paths": [str(tmp_path / "text.png")]})
    assert sent[-1]["problems"][0] == "not an image file"
    d("backdrop_paths", {"posture": "talk", "paths": [str(src)]})
    assert (folder / "mine" / "talk.png").exists() and sent[-1]["active"] is True
    # a hand-written pairing elsewhere: the page names the file, never the folder
    secret = tmp_path / "secret" / "x.png"
    server.state.cfg.face_backdrops = {"mine": {"talk": str(secret), "opacity": "abc"}}
    st = B.page_state(server.state.cfg)
    assert st["talk"]["problem"] == "x.png: not found" and all("secret" not in p for p in st["problems"])
    assert st["opacity"] == 0.25 and st["fit"] == "cover"


def test_the_page_yields_to_the_glass_and_keeps_focus():
    """source: shape"""
    pagejs = (ASSETS / "js/backdrop_page.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    assert "if (!p || !_wire || glassUp()) return;" in pagejs                 # no page under a lock
    assert "backdropPageOnGlass(document.documentElement.dataset.glass" in app
    assert "if (page().hidden || glassUp()) return;" in pagejs                # a desktop drop under the glass goes nowhere
    assert 'if (!posture) { _status(_seat ? "drop it on icon, talk or lab" : "drop it on talk or lab", "warn"); return; }' in pagejs   # a mis-aimed drop never lands on talk
    assert "_restoreFocus = document.activeElement;" in pagejs and "first.focus();" in pagejs
    assert 'role="dialog" aria-modal="true"' in (ASSETS / "index.html").read_text()
