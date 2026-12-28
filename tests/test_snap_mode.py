"""Config "mode after commands" (owner, 2026-09-30).

Some commands flip the face into lab (a /switch into a code project lands in
the raw shell). Someone who prefers the assistant can have every command snap
back to talk ("chat"), or always to lab ("code"); "" follows the command, as
before. Only a flip the COMMAND made is undone: the user's own flip (Ctrl+M,
the chip) stands, and the explicit mode verbs (/code, /chat, /off) are theirs."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_serve_face import _fake_state


def _server(tmp_path, snap):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.sent = []
    server.send = server.sent.append
    server.state.cfg = SimpleNamespace(face_snap_mode=snap)
    return server


def test_default_follows_the_command(tmp_path):
    """source: shape"""
    server = _server(tmp_path, "")
    server._set_posture("code")                      # the command flipped it
    server._snap_back_after_command("/switch proj", "chat")
    assert server.posture == "code"


def test_chat_undoes_a_flip_the_command_made(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (the mode-after-commands config, 2026-09-30)"""
    server = _server(tmp_path, "chat")
    server._set_posture("code")
    server._snap_back_after_command("/switch proj", "chat")
    assert server.posture == "chat"
    assert any(e.get("type") == "mode_state" or e.get("mode") == "chat" for e in server.sent if isinstance(e, dict))


def test_the_users_own_flip_and_the_mode_verbs_stand(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (the mode-after-commands config, 2026-09-30)"""
    server = _server(tmp_path, "chat")
    server._set_posture("code")
    server._snap_back_after_command("ls", "code")    # already in lab before: the user's flip
    assert server.posture == "code"
    for verb in ("/code", "/chat now", "/off"):
        server._set_posture("code")
        server._snap_back_after_command(verb, "chat")
        assert server.posture == "code", verb


def test_snapping_to_lab_passes_the_same_gates_as_ctrl_m(tmp_path, monkeypatch):
    """source: spec docs/ARCHITECTURE.md §13 (the mode-after-commands config, 2026-09-30)"""
    server = _server(tmp_path, "code")
    monkeypatch.setattr("xlii.glass.face_may_accept", lambda door: (False, "no lab here"))
    server._set_posture("chat")
    server._snap_back_after_command("/switch notes", "code")
    assert server.posture == "chat"                   # the gate said no: no automatic lab
    monkeypatch.setattr("xlii.glass.face_may_accept", lambda door: (True, ""))
    monkeypatch.setattr(type(server), "_seat_lock_name", lambda self: "dj")
    server._snap_back_after_command("/switch notes", "code")
    assert server.posture == "chat"                   # a seat's locked room has no lab
    monkeypatch.setattr(type(server), "_seat_lock_name", lambda self: "")
    server._snap_back_after_command("/switch notes", "code")
    assert server.posture == "code"


def test_junk_config_is_follow(tmp_path):
    """source: shape"""
    server = _server(tmp_path, "sideways")
    assert server._snap_mode() == ""


def test_the_landing_obeys_it_too():
    """source: shape"""
    import inspect

    from xlii.serve_face import projects_mixin

    src = inspect.getsource(projects_mixin)
    assert "if snap and posture != self.posture and snap != posture and self._snap_allows(snap):" in src


def test_both_command_runners_snap_back():
    """source: shape"""
    import inspect

    from xlii.serve_face import input_mixin

    src = inspect.getsource(input_mixin)
    assert src.count("posture_before = self.posture") == 2
    assert src.count("self._snap_back_after_command(text, posture_before)") == 2


def test_the_config_row(tmp_path):
    """source: shape"""
    from xlii import active_session
    from xlii.config import GlobalConfig
    from xlii.panes.face_config import FaceConfigPane

    assert GlobalConfig().face_snap_mode == ""
    cfg = SimpleNamespace(face_snap_mode="", save=lambda: None)
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        row = next(r for r in pane.render().rows if r.address.endswith("/snapmode"))
        assert row.text == "mode after commands · follow"
        assert pane._choices_for("cycle:snapmode") == (
            (("follow", "follow"), ("chat", "talk"), ("code", "lab")), "follow")
        pane.apply_value("faceconfig://snapmode", "chat")
        assert cfg.face_snap_mode == "chat"
        pane.apply_value("faceconfig://snapmode", "follow")
        assert cfg.face_snap_mode == ""
    finally:
        active_session.set_active_session(prev)


def test_a_plain_command_no_longer_drops_talk_into_lab(tmp_path):
    """source: shape
    The bug under the preference (reproduced live 2026-09-30): in talk on a
    code desk, /status — even an unknown command — flipped the face into lab,
    because the resync compared the face to the profile ("code" on a code
    desk) instead of to what the command changed."""
    server = _server(tmp_path, "")
    server.state.profile = SimpleNamespace(mode="code")
    assert server.posture == "chat"
    server._resync_posture_after_command("code", "/status")
    assert server.posture == "chat"
    server._resync_posture_after_command("code", "/nosuchcommand")
    assert server.posture == "chat"


def test_a_real_surface_change_and_the_explicit_verbs_still_move_the_face(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (the mode-after-commands config, 2026-09-30)"""
    server = _server(tmp_path, "")
    server.state.profile = SimpleNamespace(mode="code")
    server._resync_posture_after_command("chat", "/off")       # left a seat room: chat → code
    assert server.posture == "code"
    server._resync_posture_after_command("code", "/chat")      # asked for talk
    assert server.posture == "chat"
    server._resync_posture_after_command("code", "/code")      # asked for lab, profile unchanged
    assert server.posture == "code"
