"""Canary: the suite must not see the operator's real home / ~/.xlii."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import tests.conftest as iso


def test_conftest_home_seam_is_not_the_real_home():
    """source: spec docs/ARCHITECTURE.md §13 (the canary: the suite never sees the operator's real home)
    Pin the conftest-import HOME isolation dir (Wave 1.4)."""
    assert iso._TEST_HOME != iso._REAL_HOME
    assert Path(iso._TEST_HOME).name.startswith("xlii-test-home-")


def test_persona_chat_state_dir_is_under_isolated_home():
    """source: spec docs/ARCHITECTURE.md §13 (the canary: the suite never sees the operator's real home)
    CHAT_STATE_DIR is baked at import from the isolated HOME — not the real one."""
    from xlii.persona import CHAT_STATE_DIR

    assert CHAT_STATE_DIR == Path(iso._TEST_HOME) / ".xlii" / "chat"
    real = Path(iso._REAL_HOME).resolve()
    assert real not in CHAT_STATE_DIR.resolve().parents
    assert CHAT_STATE_DIR.resolve() != real / ".xlii" / "chat"


def test_config_dir_seam_still_active():
    """source: spec docs/ARCHITECTURE.md §13 (the canary: the suite never sees the operator's real home)"""
    from xlii.config import GLOBAL_CONFIG_DIR

    assert str(GLOBAL_CONFIG_DIR) == iso._TEST_CONFIG_DIR
    assert GLOBAL_CONFIG_DIR.resolve() != (Path(iso._REAL_HOME) / ".config" / "xlii").resolve()


def _runtime_paths() -> dict[str, Path]:
    """Every file xlii keeps in the runtime folder, as xlii resolves it."""
    from xlii import atlas_hands, face_door, occupancy_store, pairing_gate

    atlas = atlas_hands.memory_dir()
    assert atlas is not None
    old = os.environ.pop(face_door.DOOR_ENV, None)      # the canary: the door's default, not "off"
    try:
        door = face_door.door_path()
    finally:
        if old is not None:
            os.environ[face_door.DOOR_ENV] = old
    assert door is not None
    return {
        "occupancy": occupancy_store.occupancy_path(),
        "pairing": pairing_gate.pairing_path(),
        "pair qr": pairing_gate.qr_png_path(),
        "atlas here": atlas / "here.json",
        "face door": door,
    }


def test_the_runtime_folder_is_the_runs_own_never_the_machines():
    """source: live speak-easy #50 2026-12-14: a full run on the desk rewrote the machine's $XDG_RUNTIME_DIR/xlii-occupancy.json, which the owner's live daemon reads, and left a sitting open, device "phone"
    The sitting copy, the pairing windows, the pairing QR, where the owner is and
    the face's door all resolve inside the run's own folder."""
    ours = Path(iso._TEST_RUNTIME_DIR).resolve()
    assert Path(ours).name.startswith("xlii-test-run-")
    assert Path(os.environ["XDG_RUNTIME_DIR"]).resolve() == ours
    real = os.environ.get("XLII_TEST_REAL_RUNTIME_DIR", "")
    for var in ("XLII_OCCUPANCY_PATH", "XLII_PAIRING_PATH", "XLII_PAIR_QR_PATH"):
        assert var not in os.environ, var
    for name, path in _runtime_paths().items():
        assert ours in path.resolve().parents, (name, path)
        if real:
            assert Path(real).resolve() not in path.resolve().parents, (name, path)


def test_a_process_a_test_starts_keeps_the_runs_runtime_folder():
    """source: invariant a process a test starts (a face, a daemon, a card's script) writes the run's runtime folder, never the machine's"""
    probe = (
        "from xlii.occupancy_store import occupancy_path\n"
        "from xlii.pairing_gate import pairing_path\n"
        "print(occupancy_path()); print(pairing_path())\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True,
        cwd=str(Path(__file__).resolve().parents[1]),
    ).stdout.split()
    ours = Path(iso._TEST_RUNTIME_DIR).resolve()
    assert len(out) == 2 and all(ours in Path(p).resolve().parents for p in out), out
