"""The Mojo box (proposals/mojo-at-hand.md Q1): live through an open face's
door (green), one-off without one (blue); the launcher finds a Python with GTK
and installs the launcher, hotkey and tray autostart. The window itself needs a
display and is checked on the desk; everything under it is tested here."""

from __future__ import annotations

import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import face_door as fd
from xlii import mojo_box as mb
from xlii import mojo_box_app as app


@pytest.fixture
def short_dir():
    d = Path(tempfile.mkdtemp(prefix="mb", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _face(req):
    if req.get("state"):
        yield {"live": True, "project": "scratch/home", "busy": False, "dark": False}
        return
    yield {"queued": True, "text": "xlii is working"}
    yield {"working": True}
    yield {"done": True, "ok": True, "text": "Handed to dj — **Van Morrison** coming up."}


def test_the_box_is_live_through_an_open_faces_door(short_dir):
    """source: spec proposals/mojo-at-hand.md Q1 ("Door up: the green dot, live · your open xlii (<project>), and the line goes through the door")"""
    path = short_dir / "face.sock"
    door = fd.FaceDoor(_face, path=path)
    door.start()
    try:
        st = app.door_state(str(path))
        assert st["live"] is True
        color, line = app.mode_line(st)
        assert color == app.LIVE_COLOR and line == "live · your open xlii (scratch/home)"
        seen = []
        ok, text = app.ask_live(str(path), "have dj play some van morrison", seen.append)
        assert ok and "Van Morrison" in text
        assert [s.get("queued") or s.get("working") for s in seen[:2]] == [True, True]
    finally:
        door.stop()


def test_with_no_face_the_box_is_one_off_and_blue(short_dir):
    """source: owner 2026-11-22 ("a color indicator if an xlii is open … so a user is aware its a one off, versus an open sess … maybe blue vs green")"""
    st = app.door_state(str(short_dir / "face.sock"))
    assert st == {"live": False}
    color, line = app.mode_line(st)
    assert color == app.ONEOFF_COLOR and line.startswith("one-off · no seats")
    assert app.door_state("") == {"live": False}


def test_a_one_off_runs_xlii_ask_as_mojo(short_dir):
    """source: spec proposals/mojo-at-hand.md Q1 ("No door: the blue dot … and xlii ask --persona mojo as today")"""
    fake = short_dir / "xlii"
    fake.write_text('#!/bin/sh\n[ "$1 $2 $3 $4" = "ask --persona mojo --no-sync" ] || exit 9\necho "one-off: $5"\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    ok, text = app.ask_one_off(str(fake), "hello", err_log=str(short_dir / "err"))
    assert (ok, text) == (True, "one-off: hello")
    bad = short_dir / "bad"
    bad.write_text('#!/bin/sh\necho "agent error: GigError: refused" >&2\nexit 1\n')
    bad.chmod(bad.stat().st_mode | stat.S_IEXEC)
    ok, text = app.ask_one_off(str(bad), "hello", err_log=str(short_dir / "err"))
    assert not ok and "GigError: refused" in text


def test_the_tray_icons_are_green_and_blue(short_dir):
    """source: spec proposals/mojo-at-hand.md ("green while a face holds the door and blue otherwise")"""
    icons = app.icon_files(short_dir / "cache")
    assert app.LIVE_COLOR in Path(icons["live"]).read_text()
    assert app.ONEOFF_COLOR in Path(icons["oneoff"]).read_text()


def test_replies_get_a_little_markdown():
    """source: shape"""
    assert app.to_markup("**bold** and `code`\n- item\n## Head <x>") == (
        "<b>bold</b> and <tt>code</tt>\n• item\n<b>Head &lt;x&gt;</b>")


def test_the_box_file_needs_nothing_from_xlii():
    """source: invariant the box runs as a script on the system Python: only the standard library at import, gi inside run()"""
    import ast

    tree = ast.parse(Path(app.__file__).read_text())
    mods = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    mods += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [m for m in mods if m == "xlii" or m.startswith("xlii.")]
    top = [a.name for n in tree.body if isinstance(n, ast.Import) for a in n.names]
    top += [n.module or "" for n in tree.body if isinstance(n, ast.ImportFrom)]
    assert "gi" not in top and not any(m.startswith("gi.") for m in top)


# --------------------------------------------------------------------------- #
#  the launcher
# --------------------------------------------------------------------------- #

def test_the_launcher_falls_back_to_a_system_python_with_gtk(monkeypatch):
    """source: live 2026-11-22 (xlii's venv has no gi; the desk's /usr/bin/python3 does)"""
    monkeypatch.setitem(sys.modules, "gi", None)                    # this interpreter: no gi
    monkeypatch.setattr(mb, "_SYSTEM_PYTHONS", ("/usr/bin/python3",))
    monkeypatch.setattr(mb.os, "access", lambda p, m: True)
    calls = []

    def run(argv, **kw):
        calls.append(argv[0])
        return SimpleNamespace(returncode=0 if argv[0] == "/usr/bin/python3" else 1)

    assert mb.gtk_python(run=run) == "/usr/bin/python3"
    with pytest.raises(mb.BoxError, match="python3-gi gir1.2-gtk-3.0"):
        mb.gtk_python(run=lambda argv, **kw: SimpleNamespace(returncode=1))


def test_the_box_is_handed_the_door_xlii_and_the_home_desk(monkeypatch, short_dir):
    """source: spec proposals/mojo-at-hand.md Q1 (the launcher passes what it knows: the face's door, the xlii executable, the home desk)"""
    monkeypatch.setenv(fd.DOOR_ENV, str(short_dir / "face.sock"))
    monkeypatch.setattr(mb, "xlii_executable", lambda: "/usr/local/bin/xlii")
    argv = mb.box_argv(tray=True, python="/usr/bin/python3")
    assert argv[:2] == ["/usr/bin/python3", str(Path(app.__file__).resolve())]
    opts = dict(zip(argv[2:-1:2], argv[3:-1:2]))
    assert opts["--door"] == str(short_dir / "face.sock") and opts["--xlii"] == "/usr/local/bin/xlii"
    assert opts["--desk"].endswith("scratch/home") and argv[-1] == "--tray"


def _home(monkeypatch, root: Path, de: str):
    monkeypatch.setenv("XDG_DATA_HOME", str(root / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", de)
    monkeypatch.setattr(mb, "xlii_executable", lambda: "/usr/local/bin/xlii")


def test_install_on_mate_takes_the_next_free_keybinding_and_writes_the_entries(monkeypatch, short_dir):
    """source: owner 2026-11-22 ("yes set up the panel button and hotkey"); spec proposals/mojo-at-hand.md Q1 (--install)"""
    _home(monkeypatch, short_dir, "MATE")
    monkeypatch.setattr(mb.shutil, "which", lambda name: f"/usr/bin/{name}")
    writes = []

    def run(argv, **kw):
        if argv[:2] == ["dconf", "dump"]:
            return SimpleNamespace(stdout="[custom0]\nname='browser'\n\n[custom1]\nname='vim'\n", returncode=0)
        writes.append(argv)
        return SimpleNamespace(stdout="", returncode=0)

    lines = mb.install(autostart=True, run=run)
    assert ["dconf", "write", "/org/mate/desktop/keybindings/custom2/binding", "'<Mod4>space'"] in writes
    assert ["dconf", "write", "/org/mate/desktop/keybindings/custom2/action", "'/usr/local/bin/xlii mojo-box'"] in writes
    entry = (short_dir / "data" / "applications" / "xlii-mojo-box.desktop").read_text()
    tray = (short_dir / "config" / "autostart" / "xlii-mojo-box-tray.desktop").read_text()
    assert "Exec=/usr/local/bin/xlii mojo-box\n" in entry and "Exec=/usr/local/bin/xlii mojo-box --tray" in tray
    assert any("MATE keybinding custom2" in line for line in lines)


def test_install_again_reuses_its_own_keybinding(monkeypatch, short_dir):
    """source: invariant a second --install rewrites the box's own keybinding, never adds another"""
    _home(monkeypatch, short_dir, "MATE")
    monkeypatch.setattr(mb.shutil, "which", lambda name: f"/usr/bin/{name}")
    writes = []

    def run(argv, **kw):
        if argv[:2] == ["dconf", "dump"]:
            return SimpleNamespace(stdout="[custom0]\nname='browser'\n[custom6]\nname='xlii mojo-box'\naction='x mojo-box'\n", returncode=0)
        writes.append(argv[2])
        return SimpleNamespace(stdout="", returncode=0)

    mb.install(run=run)
    assert all(w.startswith("/org/mate/desktop/keybindings/custom6/") for w in writes)


def test_install_on_gnome_adds_one_custom_keybinding(monkeypatch, short_dir):
    """source: spec proposals/mojo-at-hand.md Q1 (MATE and GNOME: custom keybinding)"""
    _home(monkeypatch, short_dir, "GNOME")
    monkeypatch.setattr(mb.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if argv[1] == "get":
            return SimpleNamespace(stdout="@as []", returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    mb.install(run=run)
    path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/xlii-mojo-box/"
    assert ["gsettings", "set", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings", str([path])] in calls
    assert ["gsettings", "set", f"org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:{path}",
            "binding", "<Super>space"] in calls


def test_on_another_desktop_the_hotkey_is_the_owners_line(monkeypatch, short_dir):
    """source: spec proposals/mojo-at-hand.md Q1 ("others: the line to paste")"""
    _home(monkeypatch, short_dir, "COSMIC")
    lines = mb.install(run=lambda *a, **k: pytest.fail("no settings are written on COSMIC"))
    assert any(line.startswith("hotkey: set <Super>space to run `/usr/local/bin/xlii mojo-box`") for line in lines)


def test_uninstall_removes_the_entries_and_names_the_hotkey(monkeypatch, short_dir):
    """source: invariant uninstall removes only what install wrote; the keyboard settings stay the owner's"""
    _home(monkeypatch, short_dir, "COSMIC")
    mb.install(autostart=True, run=lambda *a, **k: None)
    lines = mb.uninstall()
    assert not (short_dir / "data" / "applications" / "xlii-mojo-box.desktop").exists()
    assert not (short_dir / "config" / "autostart" / "xlii-mojo-box-tray.desktop").exists()
    assert "stays in your keyboard settings" in lines[-1]


def test_the_command_line_has_the_box_tray_install_and_uninstall():
    """source: spec proposals/mojo-at-hand.md Q1 (`xlii mojo-box`, `--install`, `--tray`)"""
    from xlii.cli import build_parser

    a = build_parser().parse_args(["mojo-box", "--install", "--autostart", "--hotkey", "<Super>m"])
    assert (a.install, a.autostart, a.hotkey, a.tray) == (True, True, "<Super>m", False)
    assert build_parser().parse_args(["mojo-box", "--tray"]).tray is True
    assert build_parser().parse_args(["mojo-box", "--uninstall"]).uninstall is True


def test_the_box_runs_on_the_system_python_if_one_has_gtk():
    """source: live 2026-11-22 (the desk's system Python imports gi; the box file compiles there)"""
    py = shutil.which("python3")
    if py is None or subprocess.run([py, "-c", mb._GI_PROBE], capture_output=True).returncode != 0:
        pytest.skip("no Python with GTK here (CI)")
    assert subprocess.run([py, "-m", "py_compile", str(Path(app.__file__))], capture_output=True).returncode == 0
