"""Where the pairing window lives when the daemon and ``xlii pair`` run in
different environments (a system-unit daemon with no ``XDG_RUNTIME_DIR``, an ssh
shell with one). No test reaches the machine's ``/run/user``: each points
``USER_RUNTIME_ROOT`` at a folder of its own."""

from __future__ import annotations

import os
import tempfile
import time

import pytest

from xlii import pairing_gate
from xlii.pairing_gate import PairingStore, mint_window


@pytest.fixture
def user_runtime(tmp_path, monkeypatch):
    """A stand-in ``/run/user`` holding this user's own runtime folder."""
    root = tmp_path / "run-user"
    mine = root / str(os.getuid())
    mine.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(pairing_gate, "USER_RUNTIME_ROOT", root)
    for var in ("XLII_PAIRING_PATH", "XLII_PAIR_QR_PATH"):
        monkeypatch.delenv(var, raising=False)
    return mine


def test_a_unit_daemon_and_an_ssh_shell_name_the_same_pairing_window(user_runtime, monkeypatch):
    """source: live a node's daemon audit 2026-12-20 03:23Z: a fresh phone install was refused (untrusted device, UNDECIDED); `xlii pair` over ssh writes $XDG_RUNTIME_DIR, the system-unit daemon has none and read /tmp
    The daemon (no XDG_RUNTIME_DIR) and the shell (XDG_RUNTIME_DIR=/run/user/<uid>)
    resolve one pairing file and one QR file."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(user_runtime))
    shell = (pairing_gate.pairing_path(), pairing_gate.qr_png_path())
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    unit = (pairing_gate.pairing_path(), pairing_gate.qr_png_path())
    assert unit == shell
    assert unit[0] == user_runtime / pairing_gate.PAIRING_FILE


def test_a_window_the_shell_opens_is_one_the_unit_daemon_finds(user_runtime, monkeypatch):
    """source: owner 2026-12-20 "yes fix the pair path bug"
    A window minted where the ssh shell writes it is the window the daemon's
    store reads, so the phone's code is evaluated instead of dropped."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(user_runtime))
    window, _code = mint_window(rail="daemon", now=time.time())
    PairingStore().put(window)
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    found = PairingStore().get("daemon")
    assert found is not None and found.code_hash == window.code_hash


def test_with_no_runtime_folder_the_window_stays_in_the_temp_dir(tmp_path, monkeypatch):
    """source: invariant a user with no login session's runtime folder keeps the per-uid temp-dir path"""
    monkeypatch.setattr(pairing_gate, "USER_RUNTIME_ROOT", tmp_path / "absent")
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("XLII_PAIRING_PATH", raising=False)
    assert pairing_gate.pairing_path().parent == pairing_gate.Path(tempfile.gettempdir())


def test_a_runtime_folder_owned_by_someone_else_is_not_used(tmp_path, monkeypatch):
    """source: invariant the window is written only into a runtime folder this user owns"""
    real = os.getuid()
    root = tmp_path / "run-user"
    (root / str(real + 1)).mkdir(parents=True)   # named for "us", owned by the test user
    monkeypatch.setattr(pairing_gate, "USER_RUNTIME_ROOT", root)
    monkeypatch.setattr(pairing_gate.os, "getuid", lambda: real + 1)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert pairing_gate._runtime_dir() is None
