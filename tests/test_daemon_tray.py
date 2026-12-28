"""The daemon in the Mojo box's corner (proposals/mojo-at-hand.md Q3): the tray
icon's dot is lit while the XMPP daemon runs and hollow when it is off; Start
goes through the open face's unlocked session first, else a password box hands
the admin secret to `xlii daemon start --key-stdin`; Stop needs no key."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import face_door as fd
from xlii import mojo_box as mb
from xlii import mojo_box_app as app


@pytest.fixture
def short_dir():
    d = Path(tempfile.mkdtemp(prefix="dt", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------- #
#  the dot
# --------------------------------------------------------------------------- #

def test_the_dot_reads_the_pidfile_and_the_log(short_dir):
    """source: owner 2026-11-23 "should that system icon show whether the daemon is on/off too" """
    pid, log = short_dir / "xmpp-daemon.pid", short_dir / "xmpp-daemon.log"
    assert app.daemon_state(str(pid), str(log)) == {"running": False, "pid": None, "xmpp": "stopped"}
    pid.write_text(f"{os.getpid()}\n")
    log.write_text("…\nxmpp online: me@home\n")
    assert app.daemon_state(str(pid), str(log)) == {"running": True, "pid": os.getpid(), "xmpp": "online"}
    assert app.daemon_line(app.daemon_state(str(pid), str(log))) == "daemon on · xmpp connected"
    pid.write_text("999999999\n")                     # a dead pid is off
    assert app.daemon_state(str(pid), str(log))["running"] is False


def test_the_box_reads_xmpp_the_way_xlii_does(short_dir, monkeypatch):
    """source: invariant the box's log reading (no xlii import) agrees with daemon_lifecycle.daemon_xmpp_status"""
    from xlii import daemon_lifecycle as dl

    log = short_dir / "xmpp-daemon.log"
    pid = short_dir / "p"
    pid.write_text(f"{os.getpid()}\n")
    monkeypatch.setattr(dl, "log_path", lambda: log)
    for body in ("xmpp online: a\n", "Authentication failed\n", "xmpp online: a\nAuthentication failed\n",
                 "disconnected unexpectedly\n", "nothing\n"):
        log.write_text(body)
        assert app.daemon_state(str(pid), str(log))["xmpp"] == dl.daemon_xmpp_status(), body


def test_four_icons_lit_or_hollow(short_dir):
    """source: spec proposals/mojo-at-hand.md Q3 ("lit when it's running, hollow when it's off")"""
    icons = app.icon_files(short_dir / "cache")
    assert set(icons) == {"live", "oneoff", "live-daemon", "oneoff-daemon"}
    assert app.DAEMON_ON in Path(icons["live-daemon"]).read_text()
    assert app.DAEMON_OFF in Path(icons["oneoff"]).read_text()
    assert app.icon_name({"live": True}, {"running": True}) == "live-daemon"
    assert app.icon_name({"live": False}, {"running": False}) == "oneoff"


def test_the_launcher_hands_the_box_the_daemons_files(monkeypatch, short_dir):
    """source: shape"""
    monkeypatch.setenv("XLII_STATE_DIR", str(short_dir))
    argv = mb.box_argv(python="/usr/bin/python3")
    opts = dict(zip(argv[2::2], argv[3::2]))
    assert opts["--daemon-pid"] == str(short_dir / "xmpp-daemon.pid")
    assert opts["--daemon-log"] == str(short_dir / "xmpp-daemon.log")


# --------------------------------------------------------------------------- #
#  Start: the face's unlocked key first, then the password box
# --------------------------------------------------------------------------- #

def _door(answer):
    def request(door, obj):
        assert obj == {"daemon": "start"}
        yield answer
    return request


def _no_face(door, obj):
    raise OSError("no xlii face is open")


def test_an_unlocked_face_starts_it_and_no_secret_is_asked():
    """source: owner 2026-11-23 "do both" — through the open xlii when it's unlocked"""
    out = app.daemon_start("d", "xlii", ask_key=lambda why: pytest.fail("never asked"),
                           request=_door({"done": True, "ok": True, "text": "daemon started (pid 7)"}),
                           cli=lambda *a, **k: pytest.fail("the face did it"))
    assert out["ok"] is True


def test_a_locked_face_falls_back_to_the_password_box():
    """source: owner 2026-11-23 "do both" — the password box when xlii is not unlocked"""
    calls = []

    def cli(xlii, argv, stdin=""):
        calls.append((argv, stdin))
        return {"ok": True, "text": "daemon started (pid 9)"}

    out = app.daemon_start("d", "xlii", ask_key=lambda why: "s3cret",
                           request=_door({"done": True, "ok": False, "text": "daemon is keyed — export", "needs_key": True}),
                           cli=cli)
    assert out["ok"] is True
    assert calls == [(["daemon", "start", "--key-stdin"], "s3cret\n")]   # on stdin, never argv


def test_no_face_tries_the_cli_first_and_asks_only_if_it_must():
    """source: invariant a key in the environment or daemon.env starts it without a prompt"""
    out = app.daemon_start("d", "xlii", ask_key=lambda why: pytest.fail("never asked"), request=_no_face,
                           cli=lambda xlii, argv, stdin="": {"ok": True, "text": "started"})
    assert out["ok"] is True


def test_a_wrong_secret_asks_again_and_cancel_ends_it():
    """source: invariant a mistyped secret is asked again; Cancel starts nothing"""
    whys = []
    answers = iter(["wrong", None])

    def ask(why):
        whys.append(why)
        return next(answers)

    out = app.daemon_start("d", "xlii", ask_key=ask, request=_no_face,
                           cli=lambda xlii, argv, stdin="": {"ok": False, "text": "no", "needs_key": True})
    assert out == {"ok": False, "text": "not started"}
    assert "did not match" in whys[1]


def test_a_refusal_no_secret_can_fix_is_said_not_asked():
    """source: invariant "no admin key is set" is shown, never a password box"""
    out = app.daemon_start("d", "xlii", ask_key=lambda why: pytest.fail("never asked"), request=_no_face,
                           cli=lambda *a, **k: {"ok": False, "text": "daemon is keyed but no admin key is set",
                                                "needs_key": False})
    assert out["ok"] is False and "no admin key" in out["text"]


# --------------------------------------------------------------------------- #
#  the kernel side
# --------------------------------------------------------------------------- #

def test_needs_key_only_for_a_missing_or_wrong_key(monkeypatch):
    """source: spec xlii/daemon_gate.py evaluate_daemon_launch (export $XLII_DAEMON_KEY / does not match / no admin key)"""
    from xlii.cmds import daemon as cd

    for reason, want in (("daemon is keyed — export $XLII_DAEMON_KEY (the admin key) to launch it", True),
                         ("$XLII_DAEMON_KEY does not match the admin key — refusing to launch", True),
                         ("daemon is keyed but no admin key is set — run `xlii` then /admin set-key", False),
                         ("no daemon.toml at /x", False)):
        monkeypatch.setattr("xlii.daemon_lifecycle.launch_decision",
                            lambda **k: SimpleNamespace(allowed=False, reason=reason))
        assert cd.needs_key() is want, reason


def test_start_reads_the_key_from_stdin(monkeypatch, capsys):
    """source: invariant the secret arrives on stdin and is handed to start_daemon, never printed"""
    import io

    from xlii.cli import build_parser

    seen = {}
    monkeypatch.setattr("xlii.daemon_lifecycle.start_daemon",
                        lambda launch_key=None, session_key=None: (seen.setdefault("k", launch_key), (True, "daemon started (pid 3)"))[1])
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cret\n"))
    args = build_parser().parse_args(["daemon", "start", "--key-stdin", "--json"])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert seen["k"] == "s3cret" and "s3cret" not in out
    assert json.loads(out.strip().splitlines()[-1])["ok"] is True


def test_status_and_stop_from_the_command_line(monkeypatch, capsys, short_dir):
    """source: shape — `xlii daemon status|stop --json`."""
    from xlii.cli import build_parser

    monkeypatch.setenv("XLII_STATE_DIR", str(short_dir))
    args = build_parser().parse_args(["daemon", "status", "--json"])
    assert args.func(args) == 1
    assert json.loads(capsys.readouterr().out)["running"] is False
    args = build_parser().parse_args(["daemon", "stop", "--json"])
    assert args.func(args) == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "text": "daemon is not running"}


def test_the_door_starts_with_the_faces_session_key(monkeypatch):
    """source: spec proposals/mojo-at-hand.md Q3 ("the tray asks the face to start the daemon with the session's key")"""
    from xlii.serve_face.door_mixin import FaceDoorMixin

    srv = FaceDoorMixin()
    srv._session_launch_key = lambda: "session-k"
    seen = {}
    monkeypatch.setattr("xlii.daemon_lifecycle.start_daemon",
                        lambda session_key=None, launch_key=None: (seen.setdefault("k", session_key), (True, "started"))[1])
    out = list(srv._door_handle({"daemon": "start"}))
    assert out == [{"done": True, "ok": True, "text": "started", "needs_key": False}]
    assert seen["k"] == "session-k"
    monkeypatch.setattr("xlii.daemon_lifecycle.stop_daemon", lambda: (True, "daemon stop sent (pid 1)"))
    assert list(srv._door_handle({"daemon": "stop"}))[-1]["ok"] is True


def test_the_box_never_imports_xlii_for_the_daemon():
    """source: invariant the box stays a standard-library script on the system Python"""
    import ast

    tree = ast.parse((Path(app.__file__)).read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m == "xlii" or m.startswith("xlii.") for m in mods)


def test_door_quiet_without_face(short_dir):
    """source: shape — the box's door client raises OSError with no face, which daemon_start treats as no face."""
    with pytest.raises(OSError):
        list(app.door_request(str(short_dir / "none.sock"), {"daemon": "start"}))
    assert fd.door_path() is None or isinstance(fd.door_path(), Path)
