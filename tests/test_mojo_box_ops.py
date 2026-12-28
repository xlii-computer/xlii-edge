"""The taskbar box as an operator's window (proposals/mojo-operator-hand.md O0,
O2, O3): the pre-approve checkbox, the activity line, Stop, hide-on-Esc with
Clear, and Wake xlii. The window itself needs a display and is checked on the
desk; the pieces under it are tested here.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

from xlii import face_door as fd
from xlii import mojo_box_app as app

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def short_dir():
    d = Path(tempfile.mkdtemp(prefix="bo", dir="/tmp"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_the_checkbox_rides_the_ask_as_a_hint_and_is_absent_when_unchecked():
    """source: spec proposals/mojo-operator-hand.md §1 (checked, the ask carries "pre_approve": true)"""
    assert app.ask_request("tidy the notes folder") == {"ask": "tidy the notes folder"}
    assert app.ask_request("tidy the notes folder", pre_approve=True) == {
        "ask": "tidy the notes folder", "pre_approve": True}
    assert "project and network commands" in app.PRE_APPROVE_LABEL


def test_a_checked_line_goes_through_the_door_with_the_hint(short_dir):
    """source: owner 2026-12-06 "hows about we use a checkbox the user checks before they press send on the request\""""
    seen = []

    def face(req):
        seen.append(dict(req))
        yield {"working": True, "pre_approved": "pre-approved for this request: project and network commands"}
        yield {"done": True, "ok": True, "text": "tidied"}

    door = fd.FaceDoor(face, path=short_dir / "face.sock")
    door.start()
    lines = []
    try:
        assert app.ask_live(str(door.path), "tidy up", lines.append, pre_approve=True) == (True, "tidied")
        assert app.ask_live(str(door.path), "and again", lines.append) == (True, "tidied")
    finally:
        door.stop()
    assert seen == [{"ask": "tidy up", "pre_approve": True}, {"ask": "and again"}]


def test_the_checkbox_unchecks_itself_after_every_send():
    """source: spec proposals/mojo-operator-hand.md decision 5 (unchecked after every send, no sticky config)"""
    src = (REPO / "xlii" / "mojo_box_app.py").read_text()
    send = src.split("def _send(self, *_):", 1)[1].split("def _ask(self", 1)[0]
    assert "pre = bool(self.pre.get_active())" in send and "self.pre.set_active(False)" in send
    assert send.index("self.pre.set_active(False)") < send.index("threading.Thread")


def test_the_box_says_a_prompt_is_waiting_and_where_it_is_answered():
    """source: spec proposals/mojo-operator-hand.md §1 (the box pauses its spinner and says a prompt is waiting; it never answers one)"""
    got = app.progress({"confirm_waiting": {"intent": "modifies-system", "command": "sudo apt install scrcpy",
                                            "card": True, "where": "the approval window"}})
    assert got == {"text": "Waiting for your approval in the approval window — modifies-system sudo apt install scrcpy",
                   "waiting": True, "card": True}
    got = app.progress({"confirm_waiting": {"intent": "", "command": "", "card": False,
                                            "where": "xlii's own window — this xlii could not raise the approval window"}})
    assert got["waiting"] is True and got["card"] is False and "xlii's own window" in got["text"]
    assert app.progress({"confirm_closed": {}}) == {"text": "Mojo is working…", "waiting": False}


def test_the_activity_line_names_the_running_tool_and_the_last_command():
    """source: spec proposals/mojo-operator-hand.md O2 (compact live activity line showing the current tool/command, e.g. Running: dpkg -l | grep kdeconnect…)"""
    assert app.progress({"tool_start": {"name": "bash", "preview": "dpkg -l | grep kdeconnect"}}) == {
        "text": "Running: dpkg -l | grep kdeconnect"}
    assert app.progress({"tool_start": {"name": "read_file", "preview": "notes.txt"}}) == {
        "text": "Running: read_file notes.txt"}
    assert app.progress({"shell_ran": {"command": "which scrcpy", "exit_code": 1}}) == {
        "text": "Ran: which scrcpy (exit 1)"}
    assert app.progress({"shell_ran": {"command": "ls", "exit_code": 0}}) == {"text": "Ran: ls"}
    assert app.progress({"queued": True})["text"].startswith("xlii is working")
    assert app.progress({"working": True}) == {"text": "Mojo is thinking…"}
    assert app.progress({"working": True, "pre_approved": "pre-approved …", "note": "x"})["note"] == "pre-approved … · x"
    assert app.progress({"done": True, "ok": True, "text": "hi"}) is None


def test_a_long_activity_line_never_widens_the_box():
    """source: live owner's desk 2026-12-06 (screenshot: after "open freecad" the box was as wide as the screen — an ellipsized label asks for its whole text's width, and a window that cannot be resized takes it)"""
    src = (REPO / "xlii" / "mojo_box_app.py").read_text()
    think = src.split('self.think_lbl = Gtk.Label(label="Mojo is thinking…")', 1)[1].split("self.stop_btn =", 1)[0]
    assert "set_ellipsize(Pango.EllipsizeMode.END)" in think
    assert "self.think_lbl.set_max_width_chars(ACTIVITY_CHARS)" in think
    assert app.ACTIVITY_CHARS <= 70                       # no wider than a reply bubble asks for


def test_stop_is_the_doors_cancel(short_dir):
    """source: spec proposals/mojo-operator-hand.md O2 (a Stop button wired to {"cancel": true})"""
    seen = []

    def face(req):
        seen.append(dict(req))
        yield {"done": True, "ok": True, "text": "stopped"}

    door = fd.FaceDoor(face, path=short_dir / "face.sock")
    door.start()
    try:
        assert app.door_cancel(str(door.path)) is True
    finally:
        door.stop()
    assert seen == [{"cancel": True}]
    assert app.door_cancel(str(short_dir / "nothing.sock")) is False     # no face: nothing to stop


def test_esc_and_close_hide_the_box_and_clear_wipes_the_thread():
    """source: spec proposals/mojo-operator-hand.md O2 (pressing Esc or Close hides the window instead of destroying it, with a Clear button to wipe the visual thread)"""
    src = (REPO / "xlii" / "mojo_box_app.py").read_text()
    keys = src.split("def _keys(self, _w, ev):", 1)[1].split("def _clear", 1)[0]
    assert "self.hide()" in keys and "self.close()" not in keys
    assert 'close_btn.connect("clicked", lambda *_: self.hide())' in src
    assert 'self.connect("delete-event", lambda *_: (self.hide(), True)[1])' in src
    clear = src.split("def _clear(self, *_):", 1)[1].split("def _stop", 1)[0]
    assert "self.thread.remove(child)" in clear
    opened = src.split("def open_box(self):", 1)[1].split("def wake_xlii", 1)[0]
    assert "self.win.show()" in opened and "self.win.present()" in opened


def test_wake_xlii_starts_a_hidden_face_and_typing_never_does():
    """source: spec proposals/mojo-operator-hand.md decision 4 (explicit Wake xlii button, not auto-boot on typing)"""
    assert app.wake_argv("/usr/bin/xlii", "/home/me/.xlii/scratch/home") == [
        "/usr/bin/xlii", "code", "/home/me/.xlii/scratch/home", "--tauri", "--hidden"]
    src = (REPO / "xlii" / "mojo_box_app.py").read_text()
    ask = src.split("def _ask(self, line, pre=False):", 1)[1].split("def _answered", 1)[0]
    assert "_start_face" not in ask and "wake" not in ask          # a typed line in blue mode is a one-off
    assert "ask_one_off(args.xlii, line" in ask


def test_wake_waits_for_the_door_and_gives_up_in_time():
    """source: spec proposals/mojo-operator-hand.md §4 (waits for the door, reusing show_or_start's deadline, and flips the box live)"""
    states = iter([{"live": False}, {"live": False}, {"live": True, "project": "scratch/home"}])
    now = [0.0]

    def sleep(s):
        now[0] += s

    st = app.wait_for_door("/x/face.sock", timeout=60.0, state=lambda door: next(states),
                           sleep=sleep, clock=lambda: now[0])
    assert st == {"live": True, "project": "scratch/home"} and now[0] == 2.0
    now[0] = 0.0
    st = app.wait_for_door("/x/face.sock", timeout=5.0, state=lambda door: {"live": False},
                           sleep=sleep, clock=lambda: now[0])
    assert st == {"live": False} and now[0] == 5.0


def test_the_box_file_still_imports_nothing_from_xlii():
    """source: invariant the box runs on the system Python, where xlii is not installed"""
    import ast

    tree = ast.parse((REPO / "xlii" / "mojo_box_app.py").read_text())
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [n for n in names if n == "xlii" or n.startswith("xlii.")]


def test_the_command_line_has_cancel():
    """source: spec proposals/mojo-operator-hand.md O2 ({"cancel": true} door verb)"""
    from xlii.cli import build_parser
    from xlii.cmds.door import cmd_door_cancel

    assert build_parser().parse_args(["door", "cancel"]).func is cmd_door_cancel
