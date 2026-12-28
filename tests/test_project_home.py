"""`/project home` — leave the bound project for the home desk (scratch, shell in ~)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole
from xlii.repl_cmds.code import _project_handler


def _desk(root: Path, name: str) -> SimpleNamespace:
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(project_root=root, name=name, local_only=True, xli_dir=root / ".xlii")


@pytest.fixture
def sitting(tmp_path, monkeypatch):
    """A session bound to project `lab`, with the home desk and the switch faked."""
    home = _desk(tmp_path / "scratch-home", "scratch/home")
    lab = _desk(tmp_path / "lab", "lab")
    user_home = tmp_path / "userhome"
    user_home.mkdir()
    state = SimpleNamespace(
        project=lab, scratch=False, no_sync=False, shell_cwd=lab.project_root, workbench=None,
    )
    switched: list[str] = []

    def fake_switch(ctx, project, **kw):
        switched.append(project.name)
        ctx["state"].project = project
        return True

    monkeypatch.setattr("xlii.cmds.project.scratch._ensure_home_desk", lambda: home.project_root)
    monkeypatch.setattr("xlii.config.ProjectConfig.load", lambda root: home)
    monkeypatch.setattr("xlii.repl_cmds.switch.switch_to_code_project", fake_switch)
    monkeypatch.setattr(
        "xlii.project_paths.is_home_desk_project",
        lambda p: getattr(p, "name", "") == "scratch/home",
    )
    monkeypatch.setattr("xlii.project_paths.scratch_home_roam_cwd", lambda p: user_home)
    monkeypatch.setattr("xlii.recent_desks.touch_desk", lambda p: None)
    console = FakeConsole()
    ctx = {"console": console, "state": state}
    return SimpleNamespace(
        ctx=ctx, state=state, console=console, switched=switched,
        home=home, lab=lab, user_home=user_home,
    )


def _text(console: FakeConsole) -> str:
    return "\n".join(console.lines)


@pytest.mark.parametrize("word", ["home", "exit", "leave"])
def test_project_home_leaves_the_project_for_scratch_in_the_home_directory(sitting, word):
    """source: owner 2026-12-05 "we also need a command within the '/project' slash command to exit the project. return to just scratch mode in the home directory."
    """
    from xlii.workbench import BUILTIN_WORKBENCHES

    assert _project_handler(f"/project {word}", sitting.ctx) is True

    assert sitting.switched == ["scratch/home"]
    assert sitting.state.project is sitting.home
    assert sitting.state.scratch is True
    assert sitting.state.no_sync is True
    assert sitting.state.shell_cwd == sitting.user_home
    assert sitting.state.workbench is BUILTIN_WORKBENCHES.get("home")
    assert "left lab" in _text(sitting.console)


def test_project_home_when_already_home_switches_nothing(sitting):
    """source: shape
    """
    sitting.state.project = sitting.home

    assert _project_handler("/project home", sitting.ctx) is True

    assert sitting.switched == []
    assert "already home" in _text(sitting.console)


def test_project_home_takes_no_argument(sitting):
    """source: shape
    """
    assert _project_handler("/project home lab", sitting.ctx) is True

    assert sitting.switched == []
    assert sitting.state.project is sitting.lab
    assert "usage: /project home" in _text(sitting.console)


def test_project_home_needs_a_session(sitting):
    """source: invariant a command that moves the session says so when there is no session, and moves nothing
    """
    console = FakeConsole()

    assert _project_handler("/project home", {"console": console}) is True

    assert sitting.switched == []
    assert "needs an interactive session" in _text(console)


def test_on_the_face_project_home_is_the_faces_own_home_door(sitting):
    """source: invariant on the face the server owns the landing (tape, deck, chrome); a typed command never switches the desk behind it
    """
    landed: list[int] = []
    sitting.state.go_home = lambda: landed.append(1) or True

    assert _project_handler("/project home", sitting.ctx) is True

    assert landed == [1]
    assert sitting.switched == []


def test_the_face_lands_a_typed_project_home_while_the_command_owns_the_turn(tmp_path, monkeypatch, sitting):
    """source: invariant a typed command already owns the turn; the Home door's busy check is for a click that arrives beside a running turn
    """
    from tests.test_serve_face import FaceServer, _fake_state

    state = _fake_state(tmp_path)
    state.scratch = False
    state.project = sitting.lab
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.posture = "code"
    sent: list[dict] = []
    server.send = sent.append  # type: ignore[method-assign]

    server._busy.set()
    try:
        assert server.go_home() is False          # the door: refused beside a turn
        assert sitting.switched == []
        console = FakeConsole()
        assert _project_handler("/project home", {"console": console, "state": state}) is True
    finally:
        server._busy.clear()

    assert sitting.switched == ["scratch/home"]
    assert state.project is sitting.home
    assert state.scratch is True and state.no_sync is True
    assert state.shell_cwd == sitting.user_home
    assert server.posture == "code"
    texts = [e.get("text") for e in sent if e.get("type") == "meta_message"]
    assert any(t and "blank slate" in t for t in texts)


def test_scratch_inside_a_project_says_it_is_still_in_the_project(sitting):
    """source: owner 2026-12-05 "i tried '/scratch'.. and it went into scratch, but it remained in the project"
    """
    from xlii.repl_cmds.scratch import _scratch_handler

    assert _scratch_handler("/scratch", sitting.ctx) is True

    text = _text(sitting.console)
    assert sitting.state.scratch is True
    assert sitting.state.project is sitting.lab
    assert "still in project lab" in text and "/project home" in text


def test_scratch_on_the_home_desk_says_nothing_about_a_project(sitting):
    """source: shape
    """
    from xlii.repl_cmds.scratch import _scratch_handler

    sitting.state.project = sitting.home

    assert _scratch_handler("/scratch", sitting.ctx) is True

    assert "still in project" not in _text(sitting.console)
