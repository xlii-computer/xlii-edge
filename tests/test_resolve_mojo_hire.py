"""resolve_mojo_hire — Mojo+ hire follows desk, not remote sitting."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.repl_cmds.mojo import resolve_mojo_hire
from tests.helpers import make_project


def test_home_desk_write_hire(tmp_path):
    """source: shape"""
    home = make_project(tmp_path / "home")
    home.name = "scratch/home"
    state = SimpleNamespace(project=home)
    assert resolve_mojo_hire(state) == "write"


def test_folder_desk_write_hire(tmp_path):
    """source: spec proposals/mojo-plus.md (resolve_mojo_hire: the Mojo+ hire follows the desk)"""
    folder = make_project(tmp_path / "folder")
    state = SimpleNamespace(project=folder)
    assert resolve_mojo_hire(state) == "write"


def test_no_desk_read_hire():
    """source: shape"""
    state = SimpleNamespace(project=None)
    assert resolve_mojo_hire(state) == "read"
