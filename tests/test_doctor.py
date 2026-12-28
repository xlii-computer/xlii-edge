"""xlii/doctor.py — the kernel doctor engine (GVM B3), plus its two kernel
helpers: hooks.inert_hooks and vault.master_key_backend.

The CLI façade (cmds/diag.py) and the old import paths are covered by the
pre-existing suites (test_doctor_fix.py, test_grades_phases.py doctor test,
test_howto.py), which pass unmodified against the re-exports.
"""

from __future__ import annotations

import os
import stat
import subprocess
from argparse import Namespace

import pytest

from xlii.doctor import (
    DoctorFinding,
    DoctorReport,
    apply_doctor_fix,
    collect_doctor_findings,
    is_runnable_fix,
)


# --------------------------------------------------------------------------- #
#  whitelist + fix executor (kernel import paths)
# --------------------------------------------------------------------------- #

def test_whitelist_and_report_from_kernel():
    """source: spec proposals/done/godzilla-mothra.md B3 (the kernel doctor engine)"""
    assert is_runnable_fix("chmod 600 /tmp/cfg")
    assert is_runnable_fix("xlii sync --dry-run")
    assert not is_runnable_fix("sudo ln -sf /a /b")
    report = DoctorReport(
        findings=[
            DoctorFinding("ok", "fine"),
            DoctorFinding("warn", "g", "echo '.xlii/' >> .gitignore"),
        ],
        problems=0,
        warn_count=1,
    )
    assert report.exit_code == 0
    assert [f.message for f in report.runnable()] == ["g"]


def test_apply_chmod_600_from_kernel(tmp_path):
    """source: shape"""
    p = tmp_path / "config.json"
    p.write_text("{}")
    os.chmod(p, 0o644)
    assert "chmod 600" in apply_doctor_fix(f"chmod 600 {p}")
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_apply_rejects_non_whitelist():
    """source: spec proposals/done/godzilla-mothra.md B3 (the kernel doctor engine)"""
    with pytest.raises(ValueError, match="not auto-applicable"):
        apply_doctor_fix("sudo ln -sf /a /b")


def test_apply_sync_runs_via_subprocess(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.doctor.subprocess.run", lambda *a, **k: type("P", (), {
        "returncode": 0, "stdout": "", "stderr": ""
    })())
    monkeypatch.setattr("xlii.doctor.ProjectConfig",
                        type("P", (), {"load": staticmethod(lambda root: object())}))
    assert apply_doctor_fix("xlii sync --dry-run", cwd=tmp_path) == "ran xlii sync --dry-run"


def test_apply_sync_times_out_after_120s(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.doctor._IN_PROCESS_SYNC_TIMEOUT_S", 0.01)
    monkeypatch.setattr("xlii.doctor.subprocess.run",
                        lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("xlii", 0.01)))
    monkeypatch.setattr("xlii.doctor.ProjectConfig", type("P", (), {"load": staticmethod(lambda root: object())}))
    with pytest.raises(RuntimeError, match="timed out after 0.01s"):
        apply_doctor_fix("xlii sync --dry-run", cwd=tmp_path)


def test_apply_sync_outside_project_refuses(tmp_path, monkeypatch):
    """source: invariant apply sync outside project refuses"""
    from xlii.config import ProjectConfig
    assert ProjectConfig.load(tmp_path) is None  # tmp_path is not a project
    with pytest.raises(RuntimeError, match="not an xlii project"):
        apply_doctor_fix("xlii sync --dry-run", cwd=tmp_path)


def test_collector_warns_when_gitignore_missing_or_non_rule_match(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    proj = type("Proj", (), {
        "name": "p",
        "project_root": tmp_path,
        "xli_dir": tmp_path / ".xlii",
        "manifest_path": tmp_path / ".xlii" / "manifest.json",
        "local_only": True,
        "collection_id": "",
    })()
    proj.xli_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr("xlii.doctor.ProjectConfig", type("P", (), {"load": staticmethod(lambda _root: proj)}))
    monkeypatch.setattr("xlii.storage.LocalIndex", lambda _project: type("Idx", (), {"exists": lambda self: True})())
    monkeypatch.setattr("xlii.manifest.Manifest.load", lambda _path: type("M", (), {"entries": {}})())
    monkeypatch.setattr("xlii.hooks.inert_hooks", lambda _xli_dir: [])
    monkeypatch.setattr("xlii.storage_backend.project_storage_kind", lambda _project: "local")

    def _stub_effective_judges(self):
        return {"cv": {"kind": "cross_vendor"}}

    def _stub_global_config_load():
        return type("Cfg", (), {"effective_judges": _stub_effective_judges})()

    monkeypatch.setattr(
        "xlii.doctor.GlobalConfig",
        type("G", (), {"load": staticmethod(_stub_global_config_load)}),
    )

    report = collect_doctor_findings(tmp_path, config_file=tmp_path / "missing.json")
    assert any(".xlii/ not in .gitignore" in f.message for f in report.findings)

    (tmp_path / ".gitignore").write_text("backup.xlii-state/\n", encoding="utf-8")
    report = collect_doctor_findings(tmp_path, config_file=tmp_path / "missing.json")
    assert any(".xlii/ not in .gitignore" in f.message for f in report.findings)


# --------------------------------------------------------------------------- #
#  collect_doctor_findings — pure collector + emit stream
# --------------------------------------------------------------------------- #

def _run_collect(tmp_path, monkeypatch, config_name="nope.json", **kw):
    monkeypatch.setattr("xlii.doctor.ProjectConfig",
                        type("P", (), {"load": staticmethod(lambda root: None)}))
    return collect_doctor_findings(
        tmp_path, config_file=tmp_path / config_name, **kw
    )


def test_collector_is_pure_without_emit(tmp_path, monkeypatch, capsys):
    """source: shape"""
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    report = _run_collect(tmp_path, monkeypatch)
    assert capsys.readouterr().out == ""  # no printing
    kinds = {f.severity for f in report.findings}
    assert "bad" in kinds  # missing config.json is a problem
    assert report.exit_code == 1
    # the vault/legacy-aliases line still lands as an ok finding
    assert any("legacy aliases OK" in f.message for f in report.findings)


def test_collector_emit_streams_in_order(tmp_path, monkeypatch):
    """source: property collector emit streams in order"""
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    events: list[tuple[str, object]] = []
    report = _run_collect(tmp_path, monkeypatch, emit=lambda k, p: events.append((k, p)))
    assert events[0] == ("header", "install")
    assert events[-1] == ("note", "[dim](not inside an xlii project — project checks skipped)[/dim]")
    streamed = [p for k, p in events if k == "finding"]
    assert streamed == report.findings  # every finding streamed, in order


def test_collector_threads_config_file(tmp_path, monkeypatch):
    """source: shape
    The config-file path is a parameter, not a baked-in global."""
    cfg = tmp_path / "config.json"
    cfg.write_text("{}")
    os.chmod(cfg, 0o600)
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    calls = []
    _cfg_loaded = type("C", (), {
        "key_pairs": staticmethod(lambda: [("k", "v")]),
        "plaintext_key_count": staticmethod(lambda: 0),
        "effective_judges": staticmethod(lambda: {}),
    })
    def _load(path=None):
        calls.append(path)
        return _cfg_loaded

    monkeypatch.setattr("xlii.doctor.GlobalConfig", type("G", (), {
        "load": staticmethod(_load),
        "mgmt_key_in_file": staticmethod(lambda: False),
    }))
    report = _run_collect(tmp_path, monkeypatch, config_name="config.json", include_project=False)
    assert calls.count(cfg) >= 2
    assert any(f.message == "config.json present, perms 0600" for f in report.findings)


def test_facade_run_doctor_matches_collector(tmp_path, monkeypatch):
    """source: property facade run doctor matches collector
    cmds/diag.run_doctor(args) keeps its old signature and exit contract."""
    from xlii.cmds import diag

    monkeypatch.setattr(diag, "GLOBAL_CONFIG_FILE", tmp_path / "nope.json")
    monkeypatch.setattr(diag.ProjectConfig, "load", classmethod(lambda cls, *a, **k: None))
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    report = diag.run_doctor(Namespace(online=False, migrate_legacy=False, dry_run=False))
    assert isinstance(report, DoctorReport)
    assert report.exit_code == 1  # missing config.json


# --------------------------------------------------------------------------- #
#  hooks.inert_hooks + vault.master_key_backend
# --------------------------------------------------------------------------- #

def test_inert_hooks_finds_only_non_executable(tmp_path):
    """source: invariant inert hooks finds only non executable"""
    from xlii.hooks import inert_hooks

    hooks = tmp_path / "hooks" / "pre-turn"
    hooks.mkdir(parents=True)
    live = hooks / "live.sh"
    dead = hooks / "dead.sh"
    for p in (live, dead):
        p.write_text("#!/bin/sh\n")
    os.chmod(live, 0o755)
    os.chmod(dead, 0o644)
    assert inert_hooks(tmp_path) == [dead]
    assert inert_hooks(tmp_path / "empty") == []  # no hooks dir → no inert hooks


def test_master_key_backend_delegates_the_chain(monkeypatch):
    """source: spec proposals/done/godzilla-mothra.md B3 (the kernel doctor engine)"""
    import xlii.vault as vault

    monkeypatch.setattr(vault, "_resolve_key", lambda: (b"k", vault.BACKEND_ENV))
    assert vault.master_key_backend() == (b"k", vault.BACKEND_ENV)
