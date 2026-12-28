"""Destroy level 2: remove xlii from this body — never a source tree
(proposals/pocket-substrate.md P2)."""

from __future__ import annotations

import sys
from types import SimpleNamespace as NS

from xlii import destroy


def test_an_editable_checkout_is_never_uninstalled(monkeypatch):
    """source: invariant level 2 never deletes an editable checkout — it is the owner's source tree"""
    monkeypatch.setattr("xlii.alt_version.divergence", lambda: NS(state="dev"))
    cmd, why = destroy.app_removal()
    assert cmd == [] and "editable checkout" in why


def test_a_pipx_install_leaves_through_pipx(monkeypatch, tmp_path):
    """source: spec proposals/pocket-substrate.md ladder (level 2: remove xlii from this body)"""
    monkeypatch.setattr("xlii.alt_version.divergence", lambda: NS(state="stock"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "pipx" / "venvs" / "xlii"))
    assert destroy.app_removal() == (["pipx", "uninstall", "xlii"], "")


def test_a_venv_install_uses_its_own_pip_and_the_system_python_is_refused(monkeypatch, tmp_path):
    """source: invariant level 2 uninstalls from xlii's own environment and never touches the system Python"""
    monkeypatch.setattr("xlii.alt_version.divergence", lambda: NS(state="stock"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    cmd, _ = destroy.app_removal()
    assert cmd[-4:] == ["pip", "uninstall", "-y", "xlii"]
    monkeypatch.setattr(sys, "prefix", "/usr")
    cmd, why = destroy.app_removal()
    assert cmd == [] and "system Python" in why


def test_the_dry_run_plan_names_the_app_step(monkeypatch, tmp_path):
    """source: spec proposals/pocket-substrate.md (dry-run lists everything and changes nothing)"""
    monkeypatch.setattr("xlii.alt_version.divergence", lambda: NS(state="dev"))
    rep = destroy.run_destroy("all", level=2, dry_run=True, journal_path=tmp_path / "j.jsonl")
    app = [p for p in rep.planned if p.get("kind") == "app"]
    assert app and "editable checkout" in app[0]["refused"]
    assert rep.done == [] and rep.failed == []
