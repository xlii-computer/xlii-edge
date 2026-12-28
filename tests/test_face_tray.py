"""The face in the tray (proposals/mojo-at-hand.md Q2): `xlii code --tauri
--hidden` starts the desktop window hidden; the door's `show` brings it back
(the face says {"host": "show"} on the app's handshake stdout), its `quit`
ends the session like Exit; the box's Show/Quit xlii go through the door; the
✕ of a tray app hides; the menu's bare xlii-desktop opens the home desk."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import face_door as fd
from xlii import mojo_box as mb
from xlii import mojo_box_app as app

REPO = Path(__file__).resolve().parents[1]
TAURI = REPO / "desktop" / "src-tauri"


@pytest.fixture
def short_dir():
    d = Path(tempfile.mkdtemp(prefix="ft", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _face():
    from xlii.serve_face.door_mixin import FaceDoorMixin

    srv = FaceDoorMixin()
    srv._agent_running = threading.Event()
    srv._busy = threading.Event()
    srv.state = SimpleNamespace(project=SimpleNamespace(name="home"))
    return srv


# --------------------------------------------------------------------------- #
#  the face side of the door
# --------------------------------------------------------------------------- #

def test_show_tells_the_desktop_app_on_its_handshake_stdout():
    """source: spec proposals/mojo-at-hand.md Q2 ("`show` through the door … Show brings the window back")"""
    srv = _face()
    srv._host_out = io.StringIO()
    out = list(srv._door_handle({"show": True}))
    assert out == [{"done": True, "ok": True, "text": "xlii is in front"}]
    assert [json.loads(x) for x in srv._host_out.getvalue().splitlines()] == [{"host": "show"}]


def test_a_face_with_no_desktop_window_says_so():
    """source: invariant a browser face (no app on its stdout) answers show with ok false, never writes stdout"""
    srv = _face()
    out = list(srv._door_handle({"show": True}))
    assert out[-1]["ok"] is False and "no desktop window" in out[-1]["text"]


def test_quit_ends_the_session_like_exit(monkeypatch):
    """source: spec proposals/mojo-at-hand.md Q2 gate ("Quit ends it (blue)")"""
    srv = _face()
    ended = threading.Event()
    seen = []
    srv._request_session_end = lambda reason="exit": (seen.append(reason), ended.set())
    out = list(srv._door_handle({"quit": True}))
    assert out == [{"done": True, "ok": True, "text": "xlii is saving and closing"}]
    assert ended.wait(2.0) and seen == ["box"]


def test_state_says_whether_the_face_has_a_window(monkeypatch):
    """source: shape — `window` in the door's state: an app reads this face's stdout."""
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    srv = _face()
    assert next(iter(srv._door_handle({"state": True})))["window"] is False
    srv._host_out = io.StringIO()
    assert next(iter(srv._door_handle({"state": True})))["window"] is True


def test_the_command_line_has_show_and_quit():
    """source: shape — `xlii door show|quit`."""
    from xlii.cli import build_parser
    from xlii.cmds.door import cmd_door_quit, cmd_door_show

    assert build_parser().parse_args(["door", "show"]).func is cmd_door_show
    assert build_parser().parse_args(["door", "quit"]).func is cmd_door_quit


def test_door_show_from_the_cli(short_dir, monkeypatch, capsys):
    """source: shape"""
    from xlii.cli import build_parser

    path = short_dir / "face.sock"
    monkeypatch.setenv(fd.DOOR_ENV, str(path))
    door = fd.FaceDoor(lambda req: iter([{"done": True, "ok": bool(req.get("show")), "text": "xlii is in front"}]),
                       path=path)
    door.start()
    try:
        args = build_parser().parse_args(["door", "show"])
        assert args.func(args) == 0
        assert "xlii is in front" in capsys.readouterr().out
    finally:
        door.stop()


# --------------------------------------------------------------------------- #
#  the box
# --------------------------------------------------------------------------- #

def test_the_box_shows_and_quits_through_the_door(short_dir):
    """source: spec proposals/mojo-at-hand.md Q2 gate ("Show brings the window back, and Quit ends it")"""
    asked = []

    def face(req):
        asked.append(req)
        yield {"done": True, "ok": True, "text": "ok"}

    path = short_dir / "face.sock"
    door = fd.FaceDoor(face, path=path)
    door.start()
    try:
        assert app.door_say(str(path), {"show": True}) is True
        assert app.door_say(str(path), {"quit": True}) is True
    finally:
        door.stop()
    assert asked == [{"show": True}, {"quit": True}]
    assert app.door_say(str(path), {"show": True}) is False        # no face: Show starts one instead


def test_install_can_start_the_face_hidden_at_login(monkeypatch, short_dir):
    """source: spec proposals/mojo-at-hand.md Q2 gate ("the face started hidden at login answers the box")"""
    monkeypatch.setenv("XDG_DATA_HOME", str(short_dir / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(short_dir / "config"))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "COSMIC")
    monkeypatch.setattr(mb, "xlii_executable", lambda: "/usr/local/bin/xlii")
    monkeypatch.setattr(mb, "home_desk", lambda: Path("/h/.xlii/scratch/home"))
    lines = mb.install(autostart_face=True, run=lambda *a, **k: None)
    face = short_dir / "config" / "autostart" / "xlii-face-hidden.desktop"
    assert "Exec=/usr/local/bin/xlii code /h/.xlii/scratch/home --tauri --hidden\n" in face.read_text()
    assert any("hidden at login" in x for x in lines)
    mb.uninstall()
    assert not face.exists()


def test_the_command_line_has_autostart_face():
    """source: shape"""
    from xlii.cli import build_parser

    a = build_parser().parse_args(["mojo-box", "--install", "--autostart-face"])
    assert a.autostart_face is True and a.autostart is False


# --------------------------------------------------------------------------- #
#  xlii code --tauri --hidden
# --------------------------------------------------------------------------- #

def test_hidden_passes_through_to_the_desktop_app(monkeypatch, short_dir):
    """source: spec proposals/mojo-at-hand.md Q2 (`xlii-desktop --hidden`)"""
    from xlii.cmds.sessions import code

    monkeypatch.setattr(code, "_resolve_desktop_exe", lambda: "/opt/xlii-desktop")
    seen = []
    monkeypatch.setattr(code.os, "execvp", lambda exe, argv: seen.append(argv))
    monkeypatch.setattr(code.os, "chdir", lambda p: None)
    code._launch_desktop(short_dir, hidden=True)
    code._launch_desktop(short_dir)
    assert seen == [["/opt/xlii-desktop", "--hidden"], ["/opt/xlii-desktop"]]


def test_hidden_leaves_a_running_face_where_it_is(monkeypatch, short_dir):
    """source: invariant the hidden autostart never pops an open face's window forward"""
    from xlii.cmds.sessions import code

    monkeypatch.setattr("xlii.face_instance.prepare_launch", lambda **k: ("resume", SimpleNamespace(pid=1, url="u", port=2)))
    monkeypatch.setattr(code, "_resume_live_face", lambda live: pytest.fail("no resume"))
    assert code.launch_tauri(short_dir, hidden=True) == 0


def test_resuming_a_desktop_face_asks_the_door_first(monkeypatch):
    """source: invariant a window hidden in the tray is unmapped — wmctrl cannot find it, the door can"""
    from xlii.cmds.sessions import code

    monkeypatch.setattr(code, "_desktop_hosted", lambda pid: True)
    monkeypatch.setattr(code, "_show_through_door", lambda: True)
    monkeypatch.setattr(code, "_raise_desktop_window", lambda: pytest.fail("the door answered"))
    assert code._resume_live_face(SimpleNamespace(pid=1, url="u", port=2)) == 0


def test_the_code_command_has_hidden():
    """source: shape"""
    from xlii.cli import build_parser

    assert build_parser().parse_args(["code", ".", "--tauri", "--hidden"]).hidden is True


def test_a_bare_desktop_app_in_home_opens_the_home_desk(monkeypatch, short_dir):
    """source: live 2026-11-23 (the menu's xlii-desktop starts in ~ and was refused: "not an xlii project")"""
    from xlii.cmds import serve_face as sf

    desk = short_dir / "home"
    desk.mkdir()
    monkeypatch.setattr("xlii.mojo_box.home_desk", lambda: desk)
    monkeypatch.setattr("xlii.cmds.sessions.resolve._resolve_project_target", lambda a: short_dir)
    monkeypatch.setattr("xlii.config.ProjectConfig.load", staticmethod(lambda p: object() if Path(p) == desk else None))
    monkeypatch.setattr(sf.os, "chdir", lambda p: None)
    started = []
    monkeypatch.setattr(sf, "serve_face", lambda root, **kw: started.append(root) or 0)
    args = SimpleNamespace(workspace=None, port=0, host="127.0.0.1", handshake=True)
    assert sf.cmd_serve_face(args) == 0
    assert started == [desk.resolve()]
    # a workspace named on the command line is never swapped
    started.clear()
    args.workspace = str(short_dir)
    assert sf.cmd_serve_face(args) == 1 and started == []


# --------------------------------------------------------------------------- #
#  the desktop app (its Rust has its own `cargo test`)
# --------------------------------------------------------------------------- #

def test_the_desktop_app_keeps_the_face_in_the_tray():
    """source: spec proposals/mojo-at-hand.md Q2 (`--hidden`, close-to-hide, `show`, Quit)"""
    main = (TAURI / "src" / "main.rs").read_text()
    for needle in ('a == "--hidden"', 'Some("show") => show_main', "fn hide_to_tray",
                   "handle.exit(0)", "win.hide()"):
        assert needle in main, needle
    conf = json.loads((TAURI / "tauri.conf.json").read_text())
    assert conf["app"]["windows"][0]["visible"] is False      # shown in setup unless --hidden
    cap = json.loads((TAURI / "capabilities" / "live-face-remote.json").read_text())
    assert "allow-hide-to-tray" in cap["permissions"]


def test_the_faces_close_button_asks_to_hide_first():
    """source: spec proposals/mojo-at-hand.md Q2 ("close-to-hide")"""
    js = (REPO / "xlii" / "face_assets" / "js" / "menubar.js").read_text()
    body = js.split("_requestExit(win) {", 1)[1].split("_exitNow(win) {", 1)[0]
    assert 'invoke("hide_to_tray")' in body and "this._exitNow(win)" in body


# --------------------------------------------------------------------------- #
#  the box opens xlii in tray mode, once (live 2026-11-23)
# --------------------------------------------------------------------------- #

def test_show_with_a_face_open_never_starts_one():
    """source: invariant an open face (shown or hidden) is brought forward, never started again"""
    assert app.show_or_start("d", started_at=0.0, now=100.0, say=lambda d, o: True) == "shown"


def test_a_second_show_while_the_face_boots_waits_for_it():
    """source: live 2026-11-23 (two Show xlii clicks 4 s apart started two faces; the second was refused, "face already running", and left a dead window)"""
    t = {"now": 104.0}
    answers = iter([False, False, False, True])

    def sleep(s):
        t["now"] += s

    got = app.show_or_start("d", started_at=100.0, now=104.0, say=lambda d, o: next(answers),
                            sleep=sleep, clock=lambda: t["now"])
    assert got == "waited"


def test_a_face_that_never_opens_its_door_is_not_started_twice():
    """source: invariant inside the start window a slow or failed boot is said, never a second face"""
    t = {"now": 101.0}
    got = app.show_or_start("d", started_at=100.0, now=101.0, say=lambda d, o: False,
                            sleep=lambda s: t.__setitem__("now", t["now"] + s), clock=lambda: t["now"])
    assert got == "slow" and t["now"] >= 100.0 + app.START_WAIT_S


def test_with_no_face_and_none_coming_show_starts_one():
    """source: shape"""
    assert app.show_or_start("d", started_at=0.0, now=500.0, say=lambda d, o: False) == "start"
    assert app.show_or_start("d", started_at=100.0, now=100.0 + app.START_WAIT_S + 1,
                             say=lambda d, o: False) == "start"


def test_the_box_opens_xlii_in_tray_mode_and_reaps_it():
    """source: owner 2026-11-23 "i did the minimize thing. but when i went back to show it … it attempted to open a 2nd instance" — the box's window closes to the tray"""
    src = (REPO / "xlii" / "mojo_box_app.py").read_text()
    start = src.split("def _start_face(self):", 1)[1].split("def set_state", 1)[0]
    assert '"--tauri", "--tray"]' in start
    assert "target=proc.wait" in start


def test_tray_passes_through_to_the_desktop_app(monkeypatch, short_dir):
    """source: shape — `xlii code --tauri --tray` → `xlii-desktop --tray`."""
    from xlii.cli import build_parser
    from xlii.cmds.sessions import code

    assert build_parser().parse_args(["code", ".", "--tauri", "--tray"]).tray is True
    monkeypatch.setattr(code, "_resolve_desktop_exe", lambda: "/opt/xlii-desktop")
    seen = []
    monkeypatch.setattr(code.os, "execvp", lambda exe, argv: seen.append(argv))
    monkeypatch.setattr(code.os, "chdir", lambda p: None)
    code._launch_desktop(short_dir, tray=True)
    assert seen == [["/opt/xlii-desktop", "--tray"]]
    main = (TAURI / "src" / "main.rs").read_text()
    assert '!args.into_iter().skip(1).any(|a| a == "--no-tray")' in main and "fn start_hidden" in main


# --------------------------------------------------------------------------- #
#  every desktop window closes to the tray (owner 2026-11-23)
# --------------------------------------------------------------------------- #

def test_every_desktop_window_closes_to_the_tray():
    """source: owner 2026-11-23 "make the menu xlii-desktop close to tray too. and we will just use '/exit' or '/quit' to truly end a session" """
    main = (TAURI / "src" / "main.rs").read_text()
    assert "fn tray_mode" in main and 'a == "--no-tray"' in main
    js = (REPO / "xlii" / "face_assets" / "js" / "menubar.js").read_text()
    assert '"hide to tray (/exit or Exit quits)"' in js


def test_a_second_app_shows_the_open_face_and_ends(monkeypatch, capsys):
    """source: invariant the menu's xlii-desktop while a face sits in the tray brings that face forward — never a dead second window"""
    from xlii.serve_face import http

    monkeypatch.setattr("xlii.face_instance.prepare_serve", lambda replace=False: (False, "face already running (pid 1)"))
    monkeypatch.setattr(http, "_show_running_face", lambda: True)
    rc = http.serve_face(Path("/tmp"), handshake=True, boot=object())
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    assert rc == 0 and out and out[-1]["shown"] is True and "face already running" in out[-1]["error"]


def test_with_no_door_answer_the_refusal_stands(monkeypatch, capsys):
    """source: invariant an older face with no door keeps the old refusal (exit 1, the error line)"""
    from xlii.serve_face import http

    monkeypatch.setattr("xlii.face_instance.prepare_serve", lambda replace=False: (False, "face already running (pid 1)"))
    monkeypatch.setattr(http, "_show_running_face", lambda: False)
    rc = http.serve_face(Path("/tmp"), handshake=True, boot=object())
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    assert rc == 1 and "shown" not in out[-1]
