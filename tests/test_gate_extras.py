"""The gate runs pytest extras-blind, as CI's runner is (scripts/gate_extras.py)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("gate_extras", ROOT / "scripts" / "gate_extras.py")
gate_extras = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate_extras)


def test_it_reads_the_extras_ci_installs_from_test_yml():
    """source: live 2026-10-27 #911: CI's `uv sync --frozen --extra dev --extra tui --extra audio` had no omemo; the desk's .venv had every extra"""
    assert gate_extras.ci_extras() == {"dev", "tui", "audio"}


def test_it_hides_the_daemon_extra_and_never_what_ci_installs():
    """source: live 2026-10-27 #911: four seat-JID tests imported omemo and one slixmpp — green on the desk, red in CI"""
    from importlib import metadata

    try:
        metadata.distribution("slixmpp")
    except metadata.PackageNotFoundError:
        pytest.skip("the daemon extra is not installed here: nothing of it to hide")
    hidden = set(gate_extras.hidden_modules())
    assert {"slixmpp", "omemo"} <= hidden
    assert not hidden & {"textual", "mutagen", "openai", "rich", "xlii", "pytest"}   # CI has these


def test_every_process_under_the_gate_sees_a_hidden_module_as_missing():
    """source: live 2026-10-27 the "without the extra, a friendly hint" CLI tests run xlii in a subprocess: the hiding must reach every interpreter, and look exactly like a module that is not installed"""
    code = ("import importlib.util, sys\n"
            "assert importlib.util.find_spec('sqlite3') is None, 'find_spec saw it'\n"
            "try:\n    import sqlite3\nexcept ModuleNotFoundError:\n    pass\nelse:\n    sys.exit(4)\n"
            "import json\n")
    env = dict(os.environ, XLII_GATE_HIDE_MODULES="sqlite3", PYTHONPATH=str(ROOT / "scripts" / "gate_site"))
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
