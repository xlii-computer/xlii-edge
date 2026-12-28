"""The gate's tool-blind PATH (scripts/gate_path.py): the desk's programs
hidden from pytest the way CI's runner lacks them."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("gate_path", ROOT / "scripts" / "gate_path.py")
gate_path = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate_path)


def _exe(folder: Path, name: str) -> Path:
    p = folder / name
    p.write_text("#!/bin/sh\nexit 0\n")
    p.chmod(0o755)
    return p


def test_a_hidden_program_is_gone_and_its_neighbours_stay(tmp_path):
    """source: live CI 2026-10-13 PR #835 (a magick test green on the desk, red on the runner without ImageMagick)"""
    usr, own = tmp_path / "usr", tmp_path / "own"
    usr.mkdir()
    own.mkdir()
    _exe(usr, "ffmpeg")
    _exe(usr, "git")
    _exe(own, "tool")
    path = gate_path.shadow_path(os.pathsep.join([str(usr), str(own)]), ["ffmpeg"], tmp_path / "shadow")
    folders = path.split(os.pathsep)
    assert folders[1] == str(own)                                  # a folder with nothing hidden stays as it is
    assert not (Path(folders[0]) / "ffmpeg").exists()
    assert os.path.realpath(Path(folders[0]) / "git") == str(usr / "git")
    assert (usr / "ffmpeg").exists()                               # the real program is never touched


def test_the_hidden_names_come_from_the_stock_cards_minus_what_the_runner_has(tmp_path):
    """source: invariant every program a stock instrument card probes for is hidden, except what CI's runner carries"""
    cards = tmp_path / "cards"
    cards.mkdir()
    (cards / "a.md").write_text("---\nid: a\nstyle: instrument\nprobe:\n  binary: [foo, node]\n---\n# a\n")
    (cards / "b.md").write_text("---\nid: b\nprobe:\n  binary: notaninstrument\n---\n# b\n")
    names = gate_path.hidden_names(cards)
    assert names == sorted({"foo"} | gate_path.ALSO | gate_path.harness_binaries())
    assert "node" not in names and "notaninstrument" not in names
    real = gate_path.hidden_names()
    for name in ("ffmpeg", "ffprobe", "mpv", "magick", "convert", "aubio",
                 "claude", "cursor-agent", "codex", "grok", "agy", "kimi"):
        assert name in real, name
