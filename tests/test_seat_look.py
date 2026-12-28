"""seat-look L0 + L1 — a seat's images, the drop page's seat target.

Owner, 2026-10-05: "the image would be the face to the reply … they can drag
and drop their own image for them". One folder per seat, presence is the
fact; the writes are the backdrop page's; icon sizes are derived by code; the
route serves only the folder's files; the page targets a seat and the tape's
own pairing is untouched.
"""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import pytest

from xlii import seat_look as SL
from xlii.roster import Roster, Seat, save_roster


def _png(w=48, h=32, rgba=(200, 30, 30, 255)):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGBA", (w, h), rgba).save(buf, format="PNG")
    return buf.getvalue()


def _jpg(w=40, h=40):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 30)).save(buf, format="JPEG")
    return buf.getvalue()


JPG = _jpg()
JPG_HEAD = b"\xff\xd8\xff\xe0" + b"\x00" * 40


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    agents = tmp_path / "agents"
    monkeypatch.setattr("xlii.project_paths.agent_home", lambda seat: agents / seat)
    save_roster(Roster(seats={"howie": Seat(name="howie", persona="howie", role="r"),
                              "doctor": Seat(name="doctor", persona="doctor", role="r")}))
    return SimpleNamespace(agents=agents, tmp=tmp_path)


def test_names_the_roster_could_hold_and_nothing_that_escapes():
    """source: spec proposals/seat-look.md L0–L1"""
    assert SL.valid_seat_name("howie") and SL.valid_seat_name("dj-2")
    for bad in ("", "../x", "a/b", "a\\b", "a\x00b", "..", "mojo?"):
        assert not SL.valid_seat_name(bad), bad


def test_save_sniffs_caps_derives_icon_sizes_and_clear_removes_only_its_own(env, monkeypatch):
    """source: invariant save sniffs caps derives icon sizes and clear removes only its own"""
    assert SL.seat_look("howie") == {"icon": None, "talk": None, "lab": None}      # no folder: nothing, no error
    rel, why = SL.save_look_image("howie", "icon", _png())
    assert (rel, why) == ("icon.png", "")
    d = env.agents / "howie" / "look"
    assert sorted(p.name for p in d.iterdir()) == [".sizes-from", "icon.png", "icon@256.png", "icon@32.png", "icon@64.png"]
    assert (d / ".sizes-from").read_text().startswith("icon.png\t")                # the sizes say what they were cut from
    from PIL import Image

    with Image.open(d / "icon@32.png") as im:
        assert im.size == (32, 32)                                               # square, centre-cropped
    rel, _ = SL.save_look_image("howie", "icon", JPG)                             # a new type replaces the old file
    assert rel == "icon.jpg" and not (d / "icon.png").exists()
    assert SL.save_look_image("howie", "talk", b"<svg/>")[1] == "not a png / jpg / webp / gif"
    assert SL.save_look_image("howie", "desk", _png())[1].startswith("role must be")
    assert SL.save_look_image("../x", "icon", _png())[1].endswith("not a seat name")
    monkeypatch.setattr(SL, "MAX_BYTES", 16)
    assert SL.save_look_image("howie", "talk", _png())[1] == "larger than 0 MB"
    monkeypatch.setattr(SL, "MAX_BYTES", 8 * 1024 * 1024)
    SL.save_look_image("howie", "talk", _png())
    (d / "keep.txt").write_text("mine")
    assert SL.clear_look("howie", "icon") == (True, "")
    assert sorted(p.name for p in d.iterdir()) == [".sizes-from", "icon@256.png", "icon@32.png", "icon@64.png", "keep.txt", "talk.png"]
    assert SL.seat_look("howie")["icon"] is None and SL.seat_icon("howie")[1] is True   # its own gone; the sizes return, cut from the talk image
    assert (d / ".sizes-from").read_text().startswith("talk.png\t")
    assert SL.clear_look("howie", "talk") == (True, "")
    assert sorted(p.name for p in d.iterdir()) == ["keep.txt"]                      # the talk image takes its icon with it; the rest untouched
    assert SL.clear_look("howie", "lab") == (True, "") and SL.clear_look("nobody", "icon") == (True, "")
    assert SL.clear_look("../x", "icon")[0] is False


def test_the_route_serves_only_a_roster_seats_own_files(env, monkeypatch):
    """source: invariant the route serves only a roster seats own files"""
    SL.save_look_image("howie", "icon", _png())
    SL.save_look_image("stranger", "icon", _png())                               # a folder, but not on the roster
    assert SL.look_file("howie", "icon").name == "icon.png"
    assert SL.look_file("howie", "icon@32").name == "icon@32.png"
    assert SL.look_file("howie", "talk") is None                                 # no talk image
    assert SL.look_file("stranger", "icon") is None
    for bad in ("icon@48", "icon.png", "../icon", "", "lab/.."):
        assert SL.look_file("howie", bad) is None, bad
    assert SL.look_file("../howie", "icon") is None
    (env.agents / "howie" / "look" / "icon@32.png").unlink()
    assert SL.look_file("howie", "icon@32").name == "icon@32.png"                # a size gone by hand is cut again on read
    (env.agents / "howie" / "look" / "icon@32.png").unlink()
    real = SL._derive_icon_sizes
    monkeypatch.setattr(SL, "_derive_icon_sizes", lambda b: ([], "icon not readable (X)"))
    assert SL.look_file("howie", "icon@32").name == "icon.png"                   # no size that stands for it: the original stands in
    assert SL.look_file("howie", "icon@64").name == "icon.png"                   # … and a size cut for an earlier stamp is not served
    monkeypatch.setattr(SL, "_derive_icon_sizes", real)
    SL._uncut.clear()
    looks = SL.seat_looks(["howie", "doctor"])                                  # the roster's names, as chrome passes them
    assert set(looks) == {"howie"} and looks["howie"]["icon"].startswith("/look/howie/icon?v=")
    assert looks["howie"]["icon32"].startswith("/look/howie/icon@32?v=") and looks["howie"]["talk"] == ""
    # over HTTP: the file, a 404 for anything else
    from xlii.serve_face import http as H

    class _Conn:
        def __init__(self):
            self.out = b""

        def sendall(self, b):
            self.out += b

    c = _Conn()
    assert H._serve_look(c, "/look/howie/icon?v=1") is True and c.out.startswith(b"HTTP/1.1 200") and b"image/png" in c.out
    c = _Conn()
    assert H._serve_look(c, "/look/stranger/icon") is True and c.out.startswith(b"HTTP/1.1 404")
    c = _Conn()
    assert H._serve_look(c, "/look/howie/../../etc/passwd") is True and c.out.startswith(b"HTTP/1.1 404")
    assert H._serve_look(_Conn(), "/backdrop/mine/talk") is False


def test_chrome_carries_the_looks_and_the_page_targets_a_seat(env, tmp_path, monkeypatch):
    """source: spec proposals/seat-look.md L0–L1"""
    from tests.test_face_prefs_persist import _server
    from xlii.serve_face import backdrops as B

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    server = _server(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    server.state.cfg = SimpleNamespace(face_background=True, face_backdrop="skin", face_backdrops={}, save=lambda: None)
    d = lambda kind, msg: server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=False, mode="full")  # noqa: E731
    assert server.chrome_state()["seat_looks"] == {}
    d("backdrop_page", {})
    assert [t["name"] for t in sent[-1]["targets"]] == ["doctor", "howie"] and sent[-1]["seat"] == ""
    d("backdrop_page", {"seat": "howie"})
    assert sent[-1]["seat"] == "howie" and sent[-1]["look"]["icon"]["file"] == ""
    # a drop on a seat writes under its folder; the tape's pairing does not move
    d("backdrop_drop", {"seat": "howie", "posture": "icon", "b64": base64.b64encode(_png()).decode()})
    assert (env.agents / "howie" / "look" / "icon.png").exists() and not (tmp_path / "backdrops").exists()
    assert server.state.cfg.face_backdrop == "skin" and server.state.cfg.face_backdrops == {}
    assert [m["type"] for m in sent[-2:]] == ["chrome_state", "backdrop_page"]      # the strip repaints, the page refreshes
    assert sent[-2]["seat_looks"]["howie"]["icon64"].startswith("/look/howie/icon@64?v=")
    assert sent[-1]["look"]["icon"]["url"].startswith("/look/howie/icon?v=") and sent[-1]["seat"] == "howie"
    assert next(t for t in sent[-1]["targets"] if t["name"] == "howie")["icon"].startswith("/look/howie/icon@64")
    # a seat the roster does not hold is refused by name, nothing written
    d("backdrop_drop", {"seat": "stranger", "posture": "icon", "b64": base64.b64encode(_png()).decode()})
    assert sent[-1]["problems"][0] == "no seat named 'stranger' on the roster" and not (env.agents / "stranger").exists()
    d("backdrop_drop", {"seat": "../howie", "posture": "icon", "b64": base64.b64encode(_png()).decode()})
    assert "no seat named" in sent[-1]["problems"][0]
    # a path drop for a seat (desktop window), then clear
    server.client_tauri = True
    src = tmp_path / "talk.png"
    src.write_bytes(_png(64, 64))
    d("backdrop_paths", {"seat": "howie", "posture": "talk", "paths": [str(src)]})
    assert (env.agents / "howie" / "look" / "talk.png").exists() and sent[-1]["look"]["talk"]["file"] == "talk.png"
    d("backdrop_clear", {"seat": "howie", "posture": "icon"})
    assert not (env.agents / "howie" / "look" / "icon.png").exists() and sent[-1]["look"]["icon"]["file"] == ""
    # the icon cleared with a talk image there: the page's square shows the one cut from it, nothing of its own to clear
    assert sent[-1]["look"]["icon"]["derived"] is True and sent[-1]["look"]["icon"]["url"].startswith("/look/howie/icon?v=")
    looks = server.chrome_state()["seat_looks"]["howie"]
    assert looks["icon32"].startswith("/look/howie/icon@32?v=") and looks["talk"]
    d("backdrop_clear", {"seat": "howie", "posture": "talk"})
    assert sent[-1]["look"]["icon"] == {"file": "", "url": "", "problem": "", "derived": False}
    assert "howie" not in server.chrome_state()["seat_looks"]
    # the tape target still works as before
    d("backdrop_drop", {"posture": "talk", "b64": base64.b64encode(_png()).decode()})
    assert (tmp_path / "backdrops" / "mine" / "talk.png").exists() and server.state.cfg.face_backdrop == "mine"


def test_the_page_carries_the_target_row():
    """source: shape"""
    from tests.test_face_assets import ASSETS

    html = (ASSETS / "index.html").read_text()
    js = (ASSETS / "js/backdrop_page.js").read_text()
    css = (ASSETS / "css/face.css").read_text()
    assert '<select id="bgpage-target"' in html and 'data-posture="icon"' in html
    assert 'class="bgpage-row bgpage-tape-only"' in html                         # fit and opacity are the tape's
    assert "function _withSeat(msg)" in js and 'type: "backdrop_drop"' in js
    assert 'card.dataset.target = _seat ? "seat" : "tape"' in js
    assert '.bgpage-card[data-target="seat"] .bgpage-tape-only { display: none; }' in css


# ------------------------------------------------------------------ the review (2026-10-05)

def _bomb_png(side=6000):
    """A 1-bit PNG of side x side (36 MP) in a few KB: the byte cap does not bound pixels."""
    import struct
    import zlib

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", side, side, 1, 0, 0, 0, 0)
    row = b"\x00" + b"\x00" * ((side + 7) // 8)
    z = zlib.compressobj(9)
    idat = b"".join(z.compress(row) for _ in range(side)) + z.flush()
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def test_a_decompression_bomb_is_refused_by_its_header_for_looks_and_backdrops(env, tmp_path, monkeypatch):
    """source: invariant a decompression bomb is refused by its header for looks and backdrops"""
    from xlii.serve_face import backdrops as B

    bomb = _bomb_png()
    assert len(bomb) < 200_000
    assert B.image_too_large(bomb).startswith("image too large (6000x6000); at most 25 MP")
    assert B.image_too_large(_png()) == ""
    rel, why = SL.save_look_image("howie", "icon", bomb)
    assert rel == "" and why.startswith("image too large") and not (env.agents / "howie" / "look").exists()
    rel, why = SL.save_look_image("howie", "talk", bomb)
    assert rel == "" and why.startswith("image too large")
    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    assert B.save_dropped_image("talk", bomb)[1].startswith("image too large")
    assert not (tmp_path / "backdrops" / "mine").exists()


def test_an_icon_pillow_cannot_read_is_refused_and_the_previous_look_stands(env):
    """source: invariant an icon pillow cannot read is refused and the previous look stands"""
    d = env.agents / "howie" / "look"
    assert SL.save_look_image("howie", "icon", _png()) == ("icon.png", "")
    before = sorted(p.name for p in d.iterdir())
    rel, why = SL.save_look_image("howie", "icon", JPG_HEAD)           # sniffs as jpg, is no image
    assert rel == "" and why.startswith("not a readable image")
    truncated = _png(200, 200)[:-60]                                   # a real header, a torn body
    rel, why = SL.save_look_image("howie", "icon", truncated)
    assert rel == "" and why.startswith("icon not readable")
    assert sorted(p.name for p in d.iterdir()) == before               # nothing moved: the green icon and ITS sizes stand
    from PIL import Image

    with Image.open(d / "icon@32.png") as im:
        assert im.getpixel((0, 0))[:3] == (200, 30, 30)
    # a fresh seat refused on its first icon has no folder at all
    assert SL.save_look_image("doctor", "icon", truncated)[0] == "" and not (env.agents / "doctor").exists()


def test_derived_sizes_are_written_atomically_never_through_a_symlink(env, tmp_path):
    """source: invariant derived sizes are written atomically never through a symlink"""
    d = env.agents / "howie" / "look"
    d.mkdir(parents=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("mine")
    (d / "icon@32.png").symlink_to(victim)
    assert SL.save_look_image("howie", "icon", _png()) == ("icon.png", "")
    assert victim.read_text() == "mine" and not (d / "icon@32.png").is_symlink()
    from PIL import Image

    with Image.open(d / "icon@32.png") as im:
        assert im.size == (32, 32)


def test_backdrop_set_with_a_seat_is_refused_and_the_tape_does_not_move(env, tmp_path, monkeypatch):
    """source: invariant backdrop set with a seat is refused and the tape does not move"""
    from tests.test_face_prefs_persist import _server
    from xlii.serve_face import backdrops as B

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    server = _server(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    saved: list = []
    server.state.cfg = SimpleNamespace(face_background=True, face_backdrop="mine",
                                       face_backdrops={"mine": {"talk": "mine/talk.png", "fit": "cover", "opacity": 0.25}},
                                       save=lambda: saved.append(1))
    d = lambda kind, msg: server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=False, mode="full")  # noqa: E731
    d("backdrop_set", {"seat": "howie", "fit": "tile", "opacity": 0.9, "mode": "off"})
    assert server.state.cfg.face_backdrops["mine"] == {"talk": "mine/talk.png", "fit": "cover", "opacity": 0.25}
    assert server.state.cfg.face_background is True and server.state.cfg.face_backdrop == "mine" and saved == []
    assert sent[-1]["seat"] == "howie" and "a seat has only its images" in sent[-1]["problems"][0]
    d("backdrop_set", {"seat": "nobody", "mode": "skin"})
    assert server.state.cfg.face_backdrop == "mine" and "no seat named 'nobody'" in sent[-1]["problems"][0]


def test_a_seat_name_with_a_trailing_newline_is_not_a_name():
    """source: spec proposals/seat-look.md L0–L1"""
    from xlii.persona import is_valid_name

    assert is_valid_name("howie") and not is_valid_name("howie\n") and not SL.valid_seat_name("howie\n")


# ------------------------------------------------------------------ L2: the face to the reply

def test_the_face_wears_a_seats_icon_on_the_strip_the_roster_and_the_reply_chip():
    """source: shape"""
    from tests.test_face_assets import ASSETS

    app = (ASSETS / "js/app.js").read_text()
    panes = (ASSETS / "js/panes.js").read_text()
    tape = (ASSETS / "js/transcript.js").read_text()
    css = (ASSETS / "css/face.css").read_text()
    assert "window.__xliiSeatLooks = ev.seat_looks;" in app                      # chrome hands the looks to the page
    assert "looks: (ev.seat_looks && typeof ev.seat_looks === \"object\") ? ev.seat_looks : undefined," in app
    marks = (ASSETS / "js/seat_marks.js").read_text()                           # the strip, flip and chip share one module
    assert "export function seatFaceUrl(name, looks)" in marks
    assert 'img.className = "strip-face";' in panes and '} else if (drawn.kind === "stroke") b.innerHTML = drawn.svg;' in panes   # icon → mark → initial
    # seatMark keeps that order: photo, then the stroke mark, then the initial
    assert marks.index('if (face) return { kind: "photo"') < marks.index('if (svg) return { kind: "stroke"') < marks.index('kind: "initial"')
    assert 'addr.startsWith("roster://")' in panes and 'img.className = "row-face";' in panes
    assert 'img.className = "chip-face";' in tape and "el.dataset.who = String(ev.role);" in tape
    assert "function seatFace(name)" in tape and "look.icon32 || look.icon64 || look.icon" in tape
    assert ".strip-btn img.strip-face" in css and ".answer .chip img.chip-face" in css and ".pane-row img.row-face" in css
    assert 'from "./panes.js?v=marks1"' in app and 'from "./transcript.js?v=save1"' in app


# ------------------------------------------------------------------ L3: follow and snap back

def test_the_tape_follows_the_seat_that_has_the_mouth_and_snaps_back(env, tmp_path, monkeypatch):
    """source: spec proposals/seat-look.md L0–L1"""
    from xlii.serve_face import backdrops as B

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    cfg = SimpleNamespace(face_background=True, face_backdrop="skin", face_backdrops={})
    assert B.backdrop_state(cfg, seat="howie") == {"mode": "skin"}                 # no look: the owner's choice
    SL.save_look_image("howie", "icon", _png())
    assert B.backdrop_state(cfg, seat="howie") == {"mode": "skin"}                 # an icon only changes nothing
    SL.save_look_image("howie", "talk", _png(64, 64))
    st = B.backdrop_state(cfg, seat="howie")
    assert st["mode"] == "custom" and st["seat"] == "howie" and st["name"] == "seat:howie"
    assert st["talk"].startswith("/look/howie/talk?v=") and st["lab"] == st["talk"]  # one image stands for both
    assert (st["fit"], st["opacity"], st["texture"]) == ("cover", 0.25, "drop")
    SL.save_look_image("howie", "lab", _png(64, 64))
    assert B.backdrop_state(cfg, seat="howie")["lab"].startswith("/look/howie/lab?v=")
    assert B.backdrop_state(cfg, seat="") == {"mode": "skin"}                      # Mojo's turn: the owner's own
    assert B.backdrop_state(cfg, seat="doctor") == {"mode": "skin"}
    # the owner's own pairing returns on hand-back, and "off" is never overridden
    (tmp_path / "backdrops" / "mine").mkdir(parents=True)
    (tmp_path / "backdrops" / "mine" / "talk.png").write_bytes(_png())
    cfg.face_backdrops = {"mine": {"talk": "mine/talk.png"}}
    cfg.face_backdrop = "mine"
    assert B.backdrop_state(cfg, seat="howie")["seat"] == "howie"
    assert B.backdrop_state(cfg, seat="")["name"] == "mine"
    cfg.face_background = False
    assert B.backdrop_state(cfg, seat="howie") == {"mode": "off"}
    # over the wire: chrome paints the seat's pair while it has the mouth, the owner's after
    from tests.test_face_prefs_persist import _server

    cfg.face_background = True
    server = _server(tmp_path)
    server.state.cfg = cfg
    mouth = {"seat": "howie"}
    monkeypatch.setattr(type(server), "_named_chat_persona", lambda self: mouth["seat"])
    assert server.chrome_state()["face_backdrop"]["seat"] == "howie"
    mouth["seat"] = ""
    assert server.chrome_state()["face_backdrop"]["name"] == "mine"                # snapped back, nothing written
    assert cfg.face_backdrop == "mine" and cfg.face_backdrops == {"mine": {"talk": "mine/talk.png"}}


def test_a_lab_only_seat_stands_it_in_and_a_folder_the_roster_no_longer_holds_is_nothing(env, tmp_path, monkeypatch):
    """source: invariant a lab only seat stands it in and a folder the roster no longer holds is nothing"""
    from xlii.serve_face import backdrops as B

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    cfg = SimpleNamespace(face_background=True, face_backdrop="skin", face_backdrops={})
    SL.save_look_image("doctor", "lab", _png(64, 64))
    st = B.backdrop_state(cfg, seat="doctor")
    assert st["talk"].startswith("/look/doctor/lab?v=") and st["lab"] == st["talk"]   # the lab image stands in for talk
    SL.save_look_image("howie", "talk", _png(64, 64))
    assert B.backdrop_state(cfg, seat="howie")["name"] == "seat:howie"
    # /seat rm leaves the folder: the route would 404, so the owner's choice stands, never a blank tape
    save_roster(Roster(seats={"doctor": Seat(name="doctor", persona="doctor", role="r")}))
    assert SL.seat_look("howie")["talk"] is not None and SL.look_file("howie", "talk") is None
    assert B.backdrop_state(cfg, seat="howie") == {"mode": "skin"}
    (tmp_path / "backdrops" / "mine").mkdir(parents=True)
    (tmp_path / "backdrops" / "mine" / "talk.png").write_bytes(_png())
    cfg.face_backdrops, cfg.face_backdrop = {"mine": {"talk": "mine/talk.png"}}, "mine"
    assert B.backdrop_state(cfg, seat="howie")["name"] == "mine"                      # the owner's pairing, not a skin fallback
    assert SL.look_file("doctor", "talk@32") is None and SL.look_file("doctor", "lab@64") is None   # only the icon has sizes


def test_the_tape_follows_the_front_door_seat_while_its_answer_is_the_last_word(env, tmp_path, monkeypatch):
    """source: spec proposals/seat-look.md L0–L1
    A front-door answer gives the seat the mouth (the chip names it, the tape
    follows); Mojo's next turn, a CC turn, a /chat switch or a persona that is
    not a seat take it back — and chrome goes out BEFORE Mojo's reply streams."""
    from tests.test_face_prefs_persist import _server
    from xlii.handoff import mark_turn
    from xlii.serve_face import backdrops as B

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    (tmp_path / "backdrops" / "mine").mkdir(parents=True)
    (tmp_path / "backdrops" / "mine" / "talk.png").write_bytes(_png())
    cfg = SimpleNamespace(face_background=True, face_backdrop="mine", face_backdrops={"mine": {"talk": "mine/talk.png"}})
    SL.save_look_image("howie", "talk", _png(64, 64))
    monkeypatch.setenv("XLII_FG_TURNS", "1")
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona", lambda pid: SimpleNamespace(name=pid))
    monkeypatch.setattr("xlii.repl_cmds.mojo.build_mojo_ambient", lambda state, q, **k: "")
    server = _server(tmp_path)
    server.state.cfg = cfg
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    door = {"answer": None}

    def fake_front_door(srv, state, persona, text, desk):
        if door["answer"]:
            mark_turn(srv, "_reflex_last", "handoff:howie")
            return door["answer"], ""
        mark_turn(srv, "_reflex_last", "mojo")
        return None, ""

    monkeypatch.setattr("xlii.handoff.face_front_door", fake_front_door)
    seen: list = []

    def fake_oneshot(persona, prompt, **kw):
        seen.append([o["face_backdrop"]["name"] for o in sent if o.get("type") == "chrome_state"])
        return "ok"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", fake_oneshot)

    def fake_repl(state, text):
        arg = text.split(None, 1)[1].strip() if " " in text.strip() else ""
        state.persona = SimpleNamespace(name=arg) if arg else None
        return None, True

    monkeypatch.setattr("xlii.repl.process_repl_input", fake_repl)

    def turn(line):
        del sent[:]
        assert server._run_chat_input(line) is True
        server._finish_unit(True)
        return [o["face_backdrop"]["name"] for o in sent if o.get("type") == "chrome_state"]

    assert turn("hello") == ["mine"]
    door["answer"] = "howie: the exact command is …"
    assert turn("how do I add a seat") == ["seat:howie"] and server._mouth_seat == "howie"
    server.send_backdrop_page()
    assert sent[-1]["type"] == "backdrop_page" and sent[-1]["following"] == "howie"
    # Mojo's next turn: chrome with the owner's pairing goes out before the oneshot runs
    door["answer"] = None
    del seen[:]
    assert turn("and what about the weather") == ["mine", "mine"] and seen[0] == ["mine"] and server._mouth_seat == ""
    # a front-door answer, then a /chat switch and back: the switch takes the mouth back
    door["answer"] = "howie: …"
    assert turn("how do I add a seat")[-1] == "seat:howie"
    assert turn("/chat doctor") == ["mine"] and server._mouth_seat == ""          # doctor has no look: the owner's choice
    assert turn("/chat") == ["mine"]
    # a named persona that is not a roster seat never beats the seat that answered
    assert turn("/chat researcher") == ["mine"]
    door["answer"] = "howie: …"
    assert turn("how do I add a seat")[-1] == "seat:howie"
    assert turn("/chat") == ["mine"]
    # a tailnet-glass client is served /look and /backdrop behind its grant: the same chrome paints there
    door["answer"] = "howie: …"
    assert turn("how do I add a seat")[-1] == "seat:howie"
    server._client_glass = True
    assert server.chrome_state()["face_backdrop"]["name"] == "seat:howie" and server.face_dress()["backdrop"] == "custom"
    assert cfg.face_backdrop == "mine" and cfg.face_backdrops == {"mine": {"talk": "mine/talk.png"}}


def test_glass_serves_the_look_and_backdrop_routes_behind_the_grant(env, tmp_path, monkeypatch):
    """source: spec proposals/seat-look.md L0–L1"""
    from xlii.serve_face import backdrops as B
    from xlii.serve_face import http as H

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    (tmp_path / "backdrops" / "mine").mkdir(parents=True)
    (tmp_path / "backdrops" / "mine" / "talk.png").write_bytes(_png())
    SL.save_look_image("howie", "icon", _png())
    cfg = SimpleNamespace(face_background=True, face_backdrop="mine", face_backdrops={"mine": {"talk": "mine/talk.png"}})
    server = SimpleNamespace(state=SimpleNamespace(cfg=cfg), assets_dir=tmp_path / "assets")
    monkeypatch.setattr("xlii.face_remote.auth_tailnet_peer", lambda peer, rate_limit=False: ("phone", None))
    grants = SimpleNamespace(valid=lambda cookie, device="", sitting_id="": SimpleNamespace(mode="full"))

    class Conn:
        def __init__(self):
            self.out = b""

        def sendall(self, b):
            self.out += b

    def get(path):
        conn = Conn()
        H._handle_glass_http(conn, method="GET", path=path, headers={}, request=b"", peer=("100.64.0.2", 1),
                             server=server, grants=grants)
        head, _, body = conn.out.partition(b"\r\n\r\n")
        return head.split(b"\r\n")[0].decode(), body

    assert get("/look/howie/icon@32?v=1")[0] == "HTTP/1.1 200 OK" and get("/look/howie/icon@32")[1][:8] == b"\x89PNG\r\n\x1a\n"
    assert get("/backdrop/mine/talk?v=1")[0] == "HTTP/1.1 200 OK"
    assert get("/look/howie/talk@32")[0] == "HTTP/1.1 404 Not Found"                     # only the icon has sizes
    assert get("/look/nobody/icon")[0] == "HTTP/1.1 404 Not Found"
    assert get("/backdrop/mine/lab")[0] == "HTTP/1.1 200 OK"                            # the talk image stands in for lab
    assert get("/backdrop/nope/talk")[0] == "HTTP/1.1 404 Not Found"


def test_a_room_open_and_close_through_the_command_path_sends_chrome_with_the_owners_pairing_last(env, tmp_path, monkeypatch):
    """source: shape
    The L3 gate's wire test: /chat <seat> then /chat, each through the face's
    command path and _finish_unit; chrome goes out after each, the seat's pair
    first and the owner's pairing last, with nothing written."""
    from tests.test_face_prefs_persist import _server
    from xlii.serve_face import backdrops as B

    monkeypatch.setattr(B, "backdrops_dir", lambda: tmp_path / "backdrops")
    (tmp_path / "backdrops" / "mine").mkdir(parents=True)
    (tmp_path / "backdrops" / "mine" / "talk.png").write_bytes(_png())
    cfg = SimpleNamespace(face_background=True, face_backdrop="mine", face_backdrops={"mine": {"talk": "mine/talk.png"}})
    SL.save_look_image("howie", "talk", _png(64, 64))
    server = _server(tmp_path)
    server.state.cfg = cfg
    sent: list = []
    server.send = lambda obj: sent.append(obj)

    def fake_repl(state, text):
        arg = text.split(None, 1)[1].strip() if " " in text.strip() else ""
        state.persona = SimpleNamespace(name=arg) if arg else None
        return None, True

    monkeypatch.setattr("xlii.repl.process_repl_input", fake_repl)

    def chrome_after(line):
        n = len(sent)
        assert server._run_chat_input(line) is True
        server._finish_unit(True)
        frames = [o for o in sent[n:] if o.get("type") == "chrome_state"]
        assert frames, line
        return frames[-1]["face_backdrop"]

    assert chrome_after("/chat howie")["name"] == "seat:howie"
    assert chrome_after("/chat")["name"] == "mine"
    assert cfg.face_backdrop == "mine" and cfg.face_backdrops == {"mine": {"talk": "mine/talk.png"}}
    # the open drop page follows chrome (seat-look L3): the page script re-renders its status from face_backdrop.seat
    from tests.test_face_assets import ASSETS

    page_js, app_js = (ASSETS / "js/backdrop_page.js").read_text(), (ASSETS / "js/app.js").read_text()
    assert "export function backdropPageFollow(seat)" in page_js and "_last = { ..._last, following };" in page_js
    assert "backdropPageFollow(ev.face_backdrop.seat);" in app_js and 'from "./backdrop_page.js?v=look5"' in app_js
    assert "else if (ev.following) _status(`showing ${ev.following}'s images while ${ev.following} talks" in page_js


# ------------------------------------------------------------------ L4: Iris makes the look; the cast on the door

def test_a_look_is_set_from_a_file_by_the_command_and_the_cli_never_by_a_move(env, tmp_path, capsys):
    """source: invariant a look is set from a file by the command and the cli never by a move"""
    from argparse import Namespace
    from types import SimpleNamespace as NS

    from xlii.cmds.roster import cmd_seat_look
    from xlii.repl_cmds.roster import _seat_handler

    src = tmp_path / "made.png"
    src.write_bytes(_png(64, 64))
    lines: list = []
    ctx = {"console": NS(print=lambda *a, **k: lines.append(" ".join(str(x) for x in a))), "state": NS(cfg=None)}
    assert _seat_handler("/seat look howie", ctx) is True and "no images yet" in lines[-1]
    assert _seat_handler(f"/seat look howie icon {src}", ctx) is True and lines[-1].startswith("[green]set[/green] howie's icon")
    assert SL.seat_look("howie")["icon"] is not None and src.exists()                     # a copy: the file stays
    assert (SL.look_dir("howie") / "icon@32.png").is_file()
    assert _seat_handler("/seat look nobody icon x.png", ctx) is True and "no seat named" in lines[-1]
    assert _seat_handler(f"/seat look howie hat {src}", ctx) is True and "usage" in lines[-1]
    assert _seat_handler("/seat look howie talk /no/such.png", ctx) is True and "no such file" in lines[-1]
    (tmp_path / "trojan.png").write_bytes(b"%!PS-Adobe-3.0\n")
    assert _seat_handler(f"/seat look howie talk {tmp_path / 'trojan.png'}", ctx) is True and "not a png" in lines[-1]
    assert _seat_handler("/seat look howie --clear icon", ctx) is True and "cleared" in lines[-1]
    assert SL.seat_look("howie")["icon"] is None
    assert _seat_handler("/seat look howie --clear icon", ctx) is True and "howie has no icon" in lines[-1]   # says what it found
    # a relative name is the desk's: the shell cwd after a /cd, else the project root — never the process's cwd
    desk = tmp_path / "desk"
    (desk / "art").mkdir(parents=True)
    (desk / "art" / "r.png").write_bytes(_png(40, 40))
    ctx["state"] = NS(cfg=None, shell_cwd=desk, project=NS(project_root=desk))
    assert _seat_handler("/seat look howie lab art/r.png", ctx) is True and lines[-1].startswith("[green]set[/green] howie's lab")
    ctx["state"] = NS(cfg=None, shell_cwd=None, project=NS(project_root=desk / "art"))
    assert _seat_handler("/seat look howie lab r.png", ctx) is True and "set" in lines[-1]
    assert cmd_seat_look(Namespace(name="howie", role="talk", file=str(src), clear=None)) == 0
    assert "set howie's talk" in capsys.readouterr().out and SL.seat_look("howie")["talk"] is not None
    assert cmd_seat_look(Namespace(name="howie", role=None, file="", clear=None)) == 0 and "talk: talk.png" in capsys.readouterr().out
    assert cmd_seat_look(Namespace(name="howie", role=None, file="", clear="talk")) == 0 and SL.seat_look("howie")["talk"] is None
    assert cmd_seat_look(Namespace(name="howie", role=None, file="", clear="talk")) == 0 and "howie has no talk" in capsys.readouterr().out
    assert cmd_seat_look(Namespace(name="ghost", role="icon", file=str(src), clear=None)) == 1
    assert "no seat named" in capsys.readouterr().err
    name, why = SL.save_look_file("howie", "icon", "")
    assert not name and why == "need an image file"
    # the real parser takes all three forms (a string default would be checked against the choices and fail)
    from xlii.cli import build_parser

    parser = build_parser()
    bare = parser.parse_args(["seat", "look", "howie"])
    assert bare.role is None and bare.file == "" and bare.clear is None
    assert parser.parse_args(["seat", "look", "howie", "--clear", "icon"]).clear == "icon"
    ns = parser.parse_args(["seat", "look", "howie", "icon", "/x/y.png"])
    assert (ns.role, ns.file) == ("icon", "/x/y.png")
    with pytest.raises(SystemExit):
        parser.parse_args(["seat", "look", "howie", "hat", "/x/y.png"])


def test_gate_iris_proposes_a_picture_as_a_seats_look_and_never_sets_it(env, tmp_path):
    """source: invariant gate iris proposes a picture as a seats look and never sets it"""
    from types import SimpleNamespace as NS

    from xlii.tool_handlers.media import t_propose_look
    from xlii.tool_schemas import LOOK_SEAT_TOOLS, seat_image_tool_schemas, tool_schemas

    root = tmp_path / "proj"
    (root / ".xlii" / "artifacts").mkdir(parents=True)
    made = root / ".xlii" / "artifacts" / "img-abc123.png"
    made.write_bytes(_png(64, 64))
    doors: list = []
    ctx = NS(project=NS(project_root=root), emit_door=doors.append, seat_name="iris")
    r = t_propose_look(ctx, {"seat": "howie", "role": "icon", "path": ".xlii/artifacts/img-abc123.png"})
    assert not r.is_error and doors[-1] == {"action": f"propose:/seat look howie icon {made}", "seat": "iris", "name": "howie icon"}
    assert "approve sets it" in r.content and SL.seat_look("howie")["icon"] is None       # proposed, never set
    # the proposed line, approved, sets it through the same writer the drop page uses
    from xlii.repl_cmds.roster import _seat_handler

    lines: list = []
    _seat_handler(doors[-1]["action"][len("propose:"):], {"console": NS(print=lambda *a, **k: lines.append(str(a[0]))), "state": NS(cfg=None)})
    assert SL.seat_look("howie")["icon"] is not None and "set" in lines[-1]
    assert t_propose_look(ctx, {"seat": "nobody", "role": "icon", "path": str(made)}).is_error
    assert t_propose_look(ctx, {"seat": "howie", "role": "hat", "path": str(made)}).is_error
    assert "not found" in t_propose_look(ctx, {"seat": "howie", "role": "talk", "path": "nope.png"}).content
    (root / "a.txt").write_text("x")
    assert "not a png" in t_propose_look(ctx, {"seat": "howie", "role": "talk", "path": "a.txt"}).content
    # the writer's own rules, before a line is proposed: a line the owner approves is one the look folder takes
    (root / "trojan.png").write_bytes(b"%!PS-Adobe-3.0\n")
    r = t_propose_look(ctx, {"seat": "howie", "role": "talk", "path": "trojan.png"})
    assert r.is_error and "would be refused as howie's talk: not a png / jpg / webp / gif" in r.content
    (root / "big.png").write_bytes(_png(64, 64) + b"\x00" * (SL.MAX_BYTES + 1))
    r = t_propose_look(ctx, {"seat": "howie", "role": "talk", "path": "big.png"})
    assert r.is_error and "larger than 8 MB" in r.content
    assert len(doors) == 1                                                                   # nothing proposed for those
    r = t_propose_look(NS(project=NS(project_root=root)), {"seat": "howie", "role": "talk", "path": str(made)})
    assert "the owner runs this line to set it" in r.content
    room: list = []
    t_propose_look(NS(project=NS(project_root=root), emit_door=room.append, seat_room="muse"), {"seat": "howie", "role": "talk", "path": str(made)})
    assert room[-1]["seat"] == "muse"                                                         # the room's own name, never a literal
    assert "propose_look" in {s["function"]["name"] for s in seat_image_tool_schemas()}
    assert "propose_look" not in {s["function"]["name"] for s in tool_schemas()} and LOOK_SEAT_TOOLS == {"propose_look"}
    from xlii.stock_seats import STOCK_SEATS

    assert "propose_look(seat, role, path)" in STOCK_SEATS["iris"].role and "never set a look yourself" in STOCK_SEATS["iris"].role


def test_the_cast_joins_the_splash_rotation_and_the_curtain_shows_a_seats_art(env, tmp_path, monkeypatch):
    """source: spec proposals/seat-look.md L0–L1"""
    from tests.test_face_assets import ASSETS
    from xlii.serve_face import http as H
    from xlii.serve_face import splash as S

    folder = tmp_path / "splash"
    folder.mkdir()
    (folder / "door.webp").write_bytes(b"x")
    monkeypatch.setattr(S, "splash_dir", lambda: folder)
    assert S.cast_names() == []                                                           # no talk image: no cast
    SL.save_look_image("howie", "talk", _png(64, 64))
    SL.save_look_image("doctor", "icon", _png())                                          # an icon alone is not a door
    assert S.cast_names() == ["look:howie"]
    picks = {S.pick_splash() for _ in range(40)}
    assert picks == {"door.webp", "look:howie"}
    assert S.pick_splash("door.webp") == "door.webp"                                      # the boot page's pick wins (the desktop)
    (folder / "door.webp").unlink()
    assert S.pick_splash() == "" and S.cast_names() == ["look:howie"]                     # an emptied folder: no image, the cast never overrides
    (folder / "door.webp").write_bytes(b"x")
    assert S.pick_splash("look:howie") == "look:howie" and S.pick_splash("look:doctor") in picks
    assert S.splash_src("door.webp") == "/splash/door.webp" and S.splash_src("look:howie").startswith("/look/howie/talk?v=")
    assert S.splash_src("look:doctor") == "" and S.splash_src("../x") == ""

    class Conn:
        def __init__(self):
            self.out = b""

        def sendall(self, b):
            self.out += b

    conn = Conn()
    H._serve_static(conn, "/", ASSETS, dress={"splash": "look:howie"})
    assert b'<img id="curtain-img" src="/look/howie/talk?v=' in conn.out
    conn = Conn()
    H._serve_static(conn, "/", ASSETS, dress={"splash": "door.webp"})
    assert b'src="/splash/door.webp"' in conn.out
    conn = Conn()
    H._serve_static(conn, "/", ASSETS, dress={"splash": "look:doctor"})
    assert H._CURTAIN_IMG in conn.out                                                      # not one of ours: hidden


# ── the derived icon (owner, 2026-10-07: "do the derived icon from the talk image") ──


def _px(path, xy=(16, 16)):
    from PIL import Image

    with Image.open(path) as im:
        return im.size, im.getpixel(xy)


def _by_hand(path, data):
    """A picture rewritten in place by a person: a second after it was last
    written, as no hand is faster. Written in the same clock tick, same size
    and same file, it is the same picture by any stat (speak-easy #42)."""
    import os

    before = path.stat().st_mtime_ns if path.exists() else 0
    path.write_bytes(data)
    later = max(before + 1_000_000_000, path.stat().st_mtime_ns)
    os.utime(path, ns=(later, later))


def test_two_pictures_saved_in_one_clock_tick_are_two_pictures(env, monkeypatch):
    """source: live 2026-12-13 (speak-easy #42, coarse-tick Linux filesystem: 1,992 of 2,000 pairs of writes got the same time on a 4 ms tick, and a second picture of the same size was taken for the first, its icon never cut)"""
    import os

    import xlii.atomicio as A

    tick = 1_700_000_000_000_000_000
    real = A.write_bytes_atomic

    def one_tick(path, data, *a, **k):                                          # every save lands in one tick
        out = real(path, data, *a, **k)
        os.utime(path, ns=(tick, tick))
        return out

    monkeypatch.setattr(A, "write_bytes_atomic", one_tick)
    d = env.agents / "howie" / "look"
    blue, green = (10, 10, 200, 255), (20, 200, 20, 255)
    assert len(_png(60, 60, blue)) == len(_png(60, 60, green))                  # one size
    SL.save_look_image("howie", "talk", _png(60, 60, blue))
    assert _px(d / "icon@32.png") == ((32, 32), blue)
    SL.save_look_image("howie", "talk", _png(60, 60, green))
    assert SL.seat_icon("howie")[1] is True and _px(d / "icon@32.png") == ((32, 32), green)


def test_a_talk_only_seat_wears_an_icon_cut_from_the_talk_image_until_its_own_is_dropped(env):
    """source: invariant a talk only seat wears an icon cut from the talk image until its own is dropped"""
    d = env.agents / "howie" / "look"
    blue, green, red = (10, 10, 200, 255), (20, 200, 20, 255), (200, 30, 30, 255)
    assert SL.seat_icon("howie") == (None, False)
    SL.save_look_image("howie", "talk", _png(80, 40, blue))
    assert sorted(p.name for p in d.iterdir()) == [".sizes-from", "icon@256.png", "icon@32.png", "icon@64.png", "talk.png"]  # the sizes alone: the derived icon
    assert SL.seat_look("howie")["icon"] is None                                        # presence stays the fact: none of its own
    assert SL.seat_icon("howie") == (d / "icon@256.png", True)
    assert _px(d / "icon@32.png") == ((32, 32), blue)                                   # the talk image's square, the strip's size
    assert SL.look_file("howie", "icon") == d / "icon@256.png" and SL.look_file("howie", "icon@32") == d / "icon@32.png"
    looks = SL.seat_looks(["howie", "doctor"])
    assert set(looks) == {"howie"} and looks["howie"]["icon"].startswith("/look/howie/icon?v=")
    assert looks["howie"]["icon32"].startswith("/look/howie/icon@32?v=") and looks["howie"]["talk"].startswith("/look/howie/talk?v=")
    st = SL.look_state("howie")
    assert st["icon"] == {"file": "", "url": looks["howie"]["icon"], "problem": "", "derived": True}   # the square shows it; nothing to clear
    assert "derived" not in st["talk"]
    # the derived icon follows the talk image
    SL.save_look_image("howie", "talk", _png(80, 40, green))
    assert _px(d / "icon@32.png") == ((32, 32), green) and SL.seat_icon("howie")[1] is True
    # an icon of its own wins; a new talk image then leaves it alone, and clearing talk leaves its sizes
    SL.save_look_image("howie", "icon", _png(40, 40, red))
    assert SL.seat_icon("howie") == (d / "icon.png", False) and _px(d / "icon@32.png") == ((32, 32), red)
    assert SL.look_state("howie")["icon"]["derived"] is False and SL.look_state("howie")["icon"]["file"] == "icon.png"
    SL.save_look_image("howie", "talk", _png(80, 40, blue))
    assert _px(d / "icon@32.png") == ((32, 32), red)
    assert SL.clear_look("howie", "talk") == (True, "") and _px(d / "icon@32.png") == ((32, 32), red)
    # the icon cleared with a talk image there: back to the one cut from it; the talk image cleared takes it along
    SL.save_look_image("howie", "talk", _png(80, 40, blue))
    assert SL.clear_look("howie", "icon") == (True, "")
    assert SL.seat_icon("howie") == (d / "icon@256.png", True) and _px(d / "icon@32.png") == ((32, 32), blue)
    assert SL.clear_look("howie", "talk") == (True, "")
    assert SL.seat_icon("howie") == (None, False) and not list(d.glob("icon@*")) and SL.seat_looks(["howie"]) == {}


def test_a_folder_from_before_and_a_talk_image_changed_by_hand_are_mended_on_read(env, monkeypatch):
    """source: spec proposals/seat-look.md L0–L1"""
    import os
    import time

    d = env.agents / "howie" / "look"
    d.mkdir(parents=True)
    blue, green = (10, 10, 200, 255), (20, 200, 20, 255)
    (d / "talk.png").write_bytes(_png(60, 60, blue))                                     # a desk from before: talk alone, no sizes
    looks = SL.seat_looks(["howie"])["howie"]
    assert looks["icon32"].startswith("/look/howie/icon@32?v=") and _px(d / "icon@32.png") == ((32, 32), blue)   # built on first read
    (d / "talk.png").write_bytes(_png(60, 60, green))                                    # replaced by hand, newer than the sizes
    later = time.time() + 30
    os.utime(d / "talk.png", (later, later))
    assert SL.look_file("howie", "icon@32") == d / "icon@32.png" and _px(d / "icon@32.png") == ((32, 32), green)
    assert SL.look_file("howie", "icon@64") == d / "icon@64.png" and SL.seat_icon("howie")[1] is True   # fresh now: nothing rebuilt
    # sizes left behind with neither an icon nor a talk image are nothing: not served, not in chrome
    (d / "talk.png").unlink()
    assert SL.seat_icon("howie") == (None, False) and SL.look_file("howie", "icon@32") is None and SL.look_file("howie", "icon") is None
    assert SL.seat_looks(["howie"]) == {} and SL.look_state("howie")["icon"] == {"file": "", "url": "", "problem": "", "derived": False}
    # a talk image Pillow cannot cut: the talk image stands, there is no icon, nothing written over
    for p in d.glob("icon@*.png"):
        p.unlink()
    (d / "talk.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    assert SL.seat_icon("howie") == (None, False) and SL.look_file("howie", "talk") == d / "talk.png"
    assert not list(d.glob("icon@*.png"))
    looks = SL.seat_looks(["howie"])["howie"]
    assert looks["icon"] == "" and looks["icon32"] == "" and looks["talk"].startswith("/look/howie/talk?v=")
    # … and is not opened again on every read until it changes (chrome asks on every event)
    import xlii.seat_look as _mod

    calls: list = []
    real = _mod._derive_icon_sizes
    monkeypatch.setattr(_mod, "_derive_icon_sizes", lambda b: (calls.append(1), real(b))[1])
    SL.seat_looks(["howie"])
    SL.look_file("howie", "icon@32")
    assert calls == []
    (d / "talk.png").write_bytes(_png(60, 60, blue))
    os.utime(d / "talk.png", (later + 30, later + 30))
    assert SL.seat_icon("howie")[1] is True and calls == [1]                          # changed: cut once more
    # a talk file that points out of the folder is never read on the mend
    SL.clear_look("howie", "talk")
    outside = env.tmp / "elsewhere.png"
    outside.write_bytes(_png(60, 60, green))
    (d / "talk.png").symlink_to(outside)
    calls.clear()
    assert SL.seat_icon("howie") == (None, False) and calls == [] and not list(d.glob("icon@*.png"))
    (d / "talk.png").unlink()
    # a stranger's folder is still nothing on the route, derived or not (chrome only ever names roster seats)
    SL.save_look_image("stranger", "talk", _png(60, 60, blue))
    assert SL.look_file("stranger", "icon@32") is None and SL.look_file("stranger", "icon") is None


def test_the_route_the_commands_and_the_page_name_the_derived_icon(env, capsys):
    """source: shape"""
    from argparse import Namespace
    from types import SimpleNamespace as NS

    from tests.test_face_assets import ASSETS
    from xlii.cmds.roster import cmd_seat_look
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.serve_face import http as H

    SL.save_look_image("howie", "talk", _png(64, 64, (10, 10, 200, 255)))

    class _Conn:
        def __init__(self):
            self.out = b""

        def sendall(self, b):
            self.out += b

    for name, side in (("icon@32?v=3", 32), ("icon@64", 64), ("icon", 256)):
        c = _Conn()
        assert H._serve_look(c, f"/look/howie/{name}") is True and c.out.startswith(b"HTTP/1.1 200") and b"image/png" in c.out
        assert _px(io.BytesIO(c.out.split(b"\r\n\r\n", 1)[1]), (8, 8)) == ((side, side), (10, 10, 200, 255))
    c = _Conn()
    assert H._serve_look(c, "/look/howie/talk@32") is True and c.out.startswith(b"HTTP/1.1 404")
    lines: list = []
    ctx = {"console": NS(print=lambda *a, **k: lines.append(" ".join(str(x) for x in a))), "state": NS(cfg=None)}
    assert _seat_handler("/seat look howie", ctx) is True and "icon: cut from talk.png · talk: talk.png" in lines[-1]
    assert _seat_handler("/seat look howie --clear icon", ctx) is True
    assert lines[-1] == "[dim]howie has no icon of its own — it wears one cut from talk.png (clear talk to drop it)[/dim]"
    assert SL.seat_icon("howie")[1] is True                                              # nothing of its own: nothing cleared
    assert cmd_seat_look(Namespace(name="howie", role=None, file="", clear=None)) == 0
    assert "howie's look: icon: cut from talk.png · talk: talk.png" in capsys.readouterr().out
    assert cmd_seat_look(Namespace(name="howie", role=None, file="", clear="icon")) == 0
    assert "has no icon of its own" in capsys.readouterr().out and (SL.look_dir("howie") / "icon@32.png").is_file()
    assert cmd_seat_look(Namespace(name="howie", role=None, file="", clear="talk")) == 0
    assert SL.seat_icon("howie") == (None, False)
    assert _seat_handler("/seat look howie --clear icon", ctx) is True and lines[-1] == "[dim]howie has no icon[/dim]"
    page = (ASSETS / "js" / "backdrop_page.js").read_text()
    assert 'side.derived ? "cut from the talk image · drop one of its own" : "drop an image here"' in page
    assert "clear.hidden = !side.file" in page                                            # a derived icon has no clear button


def test_the_sizes_know_what_they_were_cut_from(env, monkeypatch):
    """source: shape
    Review fold (2026-10-07): the sizes alone could not say whether they were an
    icon's own or cut from the talk image; `.sizes-from` says, and a mismatch is
    cut again on read."""
    import os
    import time

    import xlii.seat_look as _mod

    d = env.agents / "howie" / "look"
    blue, green, red = (10, 10, 200, 255), (20, 200, 20, 255), (200, 30, 30, 255)
    calls: list = []
    real = _mod._derive_icon_sizes
    monkeypatch.setattr(_mod, "_derive_icon_sizes", lambda b: (calls.append(1), real(b))[1])
    # an own icon deleted by hand: its sizes are not passed off as cut from the talk image
    SL.save_look_image("howie", "talk", _png(80, 40, red))
    SL.save_look_image("howie", "icon", _png(40, 40, blue))
    (d / "icon.png").unlink()
    assert SL.seat_icon("howie") == (d / "icon@256.png", True) and _px(d / "icon@32.png") == ((32, 32), red)
    assert SL.look_state("howie")["icon"]["derived"] is True
    # an icon dropped by hand on a talk-only seat gets sizes of its own, not the talk crop
    _by_hand(d / "icon.png", _png(40, 40, green))
    assert SL.seat_icon("howie") == (d / "icon.png", False)
    assert SL.look_file("howie", "icon@32") == d / "icon@32.png" and _px(d / "icon@32.png") == ((32, 32), green)
    assert SL.seat_looks(["howie"])["howie"]["icon32"].startswith("/look/howie/icon@32?v=")
    # a talk image moved in by hand with an OLDER date (mv, cp -p) is cut again all the same
    (d / "icon.png").unlink()
    SL.seat_icon("howie")
    assert _px(d / "icon@32.png") == ((32, 32), red)
    older = env.tmp / "older.png"
    older.write_bytes(_png(80, 40, blue))
    then = time.time() - 3600
    os.utime(older, (then, then))
    os.replace(older, d / "talk.png")
    assert SL.seat_icon("howie")[1] is True and _px(d / "icon@32.png") == ((32, 32), blue)
    # a talk image dated in the future is cut once, not on every read
    calls.clear()
    (d / "talk.png").write_bytes(_png(80, 40, green))
    ahead = time.time() + 3600
    os.utime(d / "talk.png", (ahead, ahead))
    for _ in range(3):
        assert SL.seat_icon("howie")[1] is True and SL.look_file("howie", "icon@64") == d / "icon@64.png"
    assert calls == [1] and _px(d / "icon@32.png") == ((32, 32), green)
    # a stamp that does not match (a crash between the sizes and the stamp) is cut again
    (d / ".sizes-from").write_text("talk.png\t1\t1")
    calls.clear()
    assert SL.seat_icon("howie")[1] is True and calls == [1]
    assert SL.clear_look("howie", "talk") == (True, "") and not (d / ".sizes-from").exists()


def test_a_hand_placed_file_that_is_not_one_of_ours_never_reaches_a_decoder(env, monkeypatch):
    """source: invariant a hand placed file that is not one of ours never reaches a decoder"""
    import xlii.seat_look as _mod

    d = env.agents / "howie" / "look"
    d.mkdir(parents=True)
    calls: list = []
    real = _mod._derive_icon_sizes
    monkeypatch.setattr(_mod, "_derive_icon_sizes", lambda b: (calls.append(1), real(b))[1])
    (d / "talk.png").write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 64 64\n" + b"\n" * 40)
    assert SL.seat_icon("howie") == (None, False) and calls == [] and not list(d.glob("icon@*"))    # refused by its header
    assert SL.look_file("howie", "talk") == d / "talk.png"                                        # the tape still gets the file
    # … and Pillow itself opens only the four types, so a decoder for anything else is never reached
    import PIL.EpsImagePlugin as EPS

    monkeypatch.setattr(EPS, "Ghostscript", lambda *a, **k: (_ for _ in ()).throw(AssertionError("gs reached")))
    sizes, why = real(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 64 64\n" + b"\n" * 40)
    assert sizes == [] and why.startswith("icon not readable")


def test_a_cut_that_cannot_be_written_is_not_retried_on_every_read(env, monkeypatch):
    """source: shape"""
    import os
    import stat

    import xlii.seat_look as _mod

    if os.geteuid() == 0:
        pytest.skip("root writes anywhere")
    d = env.agents / "howie" / "look"
    d.mkdir(parents=True)
    (d / "talk.png").write_bytes(_png(60, 60, (10, 10, 200, 255)))
    calls: list = []
    real = _mod._derive_icon_sizes
    monkeypatch.setattr(_mod, "_derive_icon_sizes", lambda b: (calls.append(1), real(b))[1])
    d.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        assert SL.seat_icon("howie") == (None, False) and calls == [1]                 # cut, could not be written: none
        assert SL.seat_looks(["howie"])["howie"]["icon"] == "" and calls == [1]       # not cut again
    finally:
        d.chmod(stat.S_IRWXU)
    _by_hand(d / "talk.png", _png(60, 60, (20, 200, 20, 255)))                         # the file changed: tried again
    assert SL.seat_icon("howie")[1] is True and calls == [1, 1]


def test_clear_icon_names_the_derived_icon_only_when_there_is_one(env):
    """source: invariant clear icon names the derived icon only when there is one"""
    from types import SimpleNamespace as NS

    from xlii.repl_cmds.roster import _seat_handler

    d = env.agents / "howie" / "look"
    d.mkdir(parents=True)
    (d / "talk.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)                # a talk image Pillow cannot cut
    lines: list = []
    ctx = {"console": NS(print=lambda *a, **k: lines.append(" ".join(str(x) for x in a))), "state": NS(cfg=None)}
    assert _seat_handler("/seat look howie --clear icon", ctx) is True and lines[-1] == "[dim]howie has no icon[/dim]"
    assert _seat_handler("/seat look howie", ctx) is True and "talk: talk.png" in lines[-1] and "icon:" not in lines[-1]


def test_a_bare_name_finds_a_seats_picture_in_the_desks_artifacts(env, tmp_path):
    """source: owner 2026-10-11 screenshot — `/seat look dj icon dj-dial-tone.png` said no such file; Iris wrote it to the desk's .xlii/artifacts/"""
    from types import SimpleNamespace as NS

    from xlii.repl_cmds.roster import _seat_handler

    home, desk = tmp_path / "home", tmp_path / "desk"
    (desk / ".xlii" / "artifacts").mkdir(parents=True)
    home.mkdir()
    (desk / ".xlii" / "artifacts" / "dj-dial-tone.png").write_bytes(_png(64, 64))
    lines: list = []
    state = NS(cfg=None, shell_cwd=str(home), project=NS(project_root=desk, xli_dir=desk / ".xlii"))
    ctx = {"console": NS(print=lambda *a, **k: lines.append(" ".join(str(x) for x in a))), "state": state}
    assert _seat_handler("/seat look howie icon dj-dial-tone.png", ctx) is True
    assert lines[-1].startswith("[green]set[/green] howie's icon from ") and "artifacts" in lines[-1]
    assert _seat_handler("/seat look howie talk nope.png", ctx) is True
    assert "no such file: nope.png" in lines[-1] and str(home) in lines[-1] and "artifacts" in lines[-1]
