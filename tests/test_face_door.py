"""The face's door on this machine (proposals/mojo-at-hand.md Q0): a 0600
socket in a 0700 folder, one face at a time, ``state`` and ``ask`` one JSON
line each way; the face runs a door line like the phone glass's turn, marked
``box``, waiting behind a running turn; a DARK house refuses."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import face_door as fd


@pytest.fixture
def short_dir():
    # AF_UNIX paths are capped near 108 bytes; pytest's tmp_path can be longer.
    d = Path(tempfile.mkdtemp(prefix="fd", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _echo(req):
    if req.get("state"):
        yield {"live": True, "project": "notes", "busy": False, "dark": False}
        return
    yield {"working": True}
    yield {"done": True, "ok": True, "text": "you said: " + req.get("ask", "")}


def test_the_door_is_a_private_socket_and_answers_state_and_ask(short_dir):
    """source: spec proposals/mojo-at-hand.md Q0 ("the directory 0700, the socket 0600 … one JSON object per line")"""
    path = short_dir / "xlii" / "face.sock"
    (short_dir / "xlii").mkdir(mode=0o755)
    door = fd.FaceDoor(_echo, path=path)
    door.start()
    try:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700     # tightened from 0755
        assert fd.state(path=path) == {"live": True, "project": "notes", "busy": False, "dark": False}
        seen = []
        out = fd.ask("hello", path=path, on_line=seen.append)
        assert out == {"done": True, "ok": True, "text": "you said: hello"}
        assert seen[0] == {"working": True}
    finally:
        door.stop()
    assert not path.exists()


def test_one_face_holds_the_door_and_a_dead_ones_socket_is_replaced(short_dir):
    """source: spec proposals/mojo-at-hand.md ("One face holds it (an flock beside it). A second face says the door is taken")"""
    path = short_dir / "face.sock"
    first = fd.FaceDoor(_echo, path=path)
    first.start()
    try:
        with pytest.raises(fd.DoorTaken, match="another face holds the door"):
            fd.FaceDoor(_echo, path=path).start()
    finally:
        first.stop()
    path.write_text("left by a face that died")        # no lock holds it
    second = fd.FaceDoor(_echo, path=path)
    second.start()
    try:
        assert fd.state(path=path)["live"] is True
    finally:
        second.stop()


def test_no_face_open_is_said_not_raised_for_state(short_dir):
    """source: spec proposals/mojo-at-hand.md Q0 gate ("With no face: xlii door state says no face")"""
    path = short_dir / "face.sock"
    assert fd.state(path=path) == {"live": False, "why": "no xlii face is open on this machine"}
    with pytest.raises(fd.DoorError, match="no xlii face is open"):
        fd.ask("hi", path=path)
    path.write_text("")                                 # a socket file with nobody listening
    assert fd.state(path=path)["live"] is False


def test_the_door_path_follows_the_runtime_dir_and_can_be_off(monkeypatch, short_dir):
    """source: invariant the door lives in XDG_RUNTIME_DIR/xlii, XLII_FACE_DOOR overrides it, "off" shuts it"""
    monkeypatch.delenv(fd.DOOR_ENV, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(short_dir))
    assert fd.door_path() == short_dir / "xlii" / "face.sock"
    monkeypatch.setenv(fd.DOOR_ENV, str(short_dir / "other.sock"))
    assert fd.door_path() == short_dir / "other.sock"
    monkeypatch.setenv(fd.DOOR_ENV, "off")
    assert fd.door_path() is None
    with pytest.raises(fd.DoorError, match="off"):
        fd.FaceDoor(_echo).start()


def test_a_bad_request_is_answered_not_dropped(short_dir):
    """source: invariant a request that is not one JSON object gets a done line saying so"""
    import socket

    path = short_dir / "face.sock"
    door = fd.FaceDoor(_echo, path=path)
    door.start()
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(path))
        s.sendall(b"[1, 2]\n")
        assert b"a request is one JSON object" in s.recv(4096)
        s.close()
    finally:
        door.stop()


# --------------------------------------------------------------------------- #
#  the face side
# --------------------------------------------------------------------------- #

def _face(monkeypatch, reply="Playing it.", **kw):
    from xlii.serve_face.door_mixin import FaceDoorMixin

    srv = FaceDoorMixin()
    srv._agent_running = threading.Event()
    srv._busy = threading.Event()
    srv.state = SimpleNamespace(project=SimpleNamespace(name="home"))
    srv.sent = []
    srv.send = srv.sent.append
    srv._send_busy_state = lambda **k: None
    srv._flush_deferred_door_land = lambda: None
    srv.drain_outbox_to_wire = lambda: None
    calls = []

    def ingest(server, line, *, surface):
        calls.append((line, surface, server._agent_running.is_set()))
        return reply

    monkeypatch.setattr("xlii.face_remote.ingest_local_turn", ingest)
    srv.calls = calls
    return srv


def test_a_door_line_runs_as_a_box_turn_holding_the_face(monkeypatch):
    """source: spec proposals/mojo-at-hand.md Q0 gate ("the turn is on the face's tape marked box")"""
    srv = _face(monkeypatch)
    out = list(srv._door_handle({"ask": "have dj play some van morrison"}))
    assert out == [{"working": True}, {"done": True, "ok": True, "text": "Playing it."}]
    assert srv.calls == [("have dj play some van morrison", "box", True)]   # held while Mojo worked
    assert not srv._agent_running.is_set()
    assert {"type": "turn_done", "ok": True, "exit_code": 0} in srv.sent


def test_a_door_line_waits_behind_a_running_turn(monkeypatch):
    """source: spec proposals/mojo-at-hand.md ("A line sent while the face is mid-turn queues behind it, and the box says so")"""
    srv = _face(monkeypatch)
    srv._agent_running.set()
    threading.Timer(0.4, srv._agent_running.clear).start()
    gen = srv._door_handle({"ask": "next"})
    assert next(gen)["queued"] is True
    rest = list(gen)
    assert rest[-1]["ok"] is True and srv.calls[0][0] == "next"


def test_a_refusal_from_the_face_is_a_failed_answer(monkeypatch):
    """source: invariant a "[face] …" refusal reaches the box as ok false with the reason"""
    srv = _face(monkeypatch, reply="[face] the house is DARK — /live to answer")
    out = list(srv._door_handle({"ask": "hi"}))
    assert out[-1] == {"done": True, "ok": False, "text": "the house is DARK — /live to answer"}


def test_state_names_the_project_and_whether_it_works(monkeypatch):
    """source: spec proposals/mojo-at-hand.md ("{"state": true} → {"live": true, "project": …, "busy": …, "dark": …}")"""
    srv = _face(monkeypatch)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    assert list(srv._door_handle({"state": True})) == [
        {"live": True, "project": "home", "busy": False, "dark": False, "window": False}]
    srv._busy.set()
    assert next(iter(srv._door_handle({"state": True})))["busy"] is True


def test_only_a_real_face_opens_the_door(monkeypatch, short_dir):
    """source: invariant a FaceServer built by a test or an embedder never binds the owner's socket"""
    from xlii.serve_face.door_mixin import FaceDoorMixin

    monkeypatch.setenv(fd.DOOR_ENV, str(short_dir / "face.sock"))
    srv = FaceDoorMixin()
    srv._door_handle = lambda req: iter(())
    srv._door_tick()
    assert srv._door is None and not (short_dir / "face.sock").exists()
    srv._door_enabled = True
    srv._door_tick()
    try:
        assert srv._door.running and (short_dir / "face.sock").exists()
    finally:
        srv._door_close()


def test_the_local_door_skips_the_remote_sitting_but_not_dark(monkeypatch):
    """source: spec proposals/mojo-at-hand.md ("The box is the desk itself … does not need /remote-control open … a DARK house refuses")"""
    import xlii.face_remote as fr

    monkeypatch.setattr(fr, "sitting_allows_remote", lambda: pytest.fail("the local door never asks the remote sitting"))
    seen = []
    marks = []
    monkeypatch.setattr(fr, "_talk_turn", lambda server, t, surface=None, **kw: (
        marks.append(kw), seen.append((t, surface)))[1] or "ok")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    assert fr.ingest_local_turn(object(), "  hello  ") == "ok"
    assert seen == [("hello", "box")]
    assert marks == [{"local_desk": True, "pre_approve": False}]     # the local door is the desk itself
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    assert fr.ingest_local_turn(object(), "hello").startswith("[face] the house is DARK")
    assert len(seen) == 1


def test_the_command_line_has_ask_and_state():
    """source: spec proposals/mojo-at-hand.md Q0 (`xlii door ask|state`)"""
    from xlii.cli import build_parser

    a = build_parser().parse_args(["door", "ask", "have dj play some van morrison"])
    assert a.line == "have dj play some van morrison"
    assert build_parser().parse_args(["door", "state", "--json"]).json is True


def test_state_through_the_cli_with_a_face_open(short_dir, monkeypatch, capsys):
    """source: shape"""
    from xlii.cli import build_parser
    from xlii.cmds.door import cmd_door_state

    path = short_dir / "face.sock"
    monkeypatch.setenv(fd.DOOR_ENV, str(path))
    door = fd.FaceDoor(_echo, path=path)
    door.start()
    try:
        assert cmd_door_state(build_parser().parse_args(["door", "state"])) == 0
        assert "face open · project notes · idle" in capsys.readouterr().out
    finally:
        door.stop()
    time.sleep(0.05)
    assert cmd_door_state(build_parser().parse_args(["door", "state"])) == 1
    assert os.path.exists(path) is False
