import json

import pytest

from xlii import sync as sync_mod
from xlii.config import GlobalConfig, ProjectConfig
from xlii.sync import sync_project


@pytest.fixture
def project(tmp_path):
    d = tmp_path / ".xlii"
    d.mkdir()
    (d / "project.json").write_text(json.dumps({
        "name": "t", "root": str(tmp_path.resolve()), "collection_id": "c1",
        "created_at": "2026-01-01", "conversation_id": "x", "local_only": False,
    }))
    return ProjectConfig.load(tmp_path)


def _remote(paths):
    return {p: {"file_id": f"id-{p}", "sha256": "0" * 64, "name": p} for p in paths}


def test_sha_skip_path(project, tmp_path, monkeypatch):
    """source: shape"""
    from xlii.sync import hash_file
    (tmp_path / "a.py").write_text("print(1)")
    sha = hash_file(tmp_path / "a.py")
    remote = {"a.py": {"file_id": "id-a", "sha256": sha, "name": "a.py"}}
    monkeypatch.setattr(sync_mod, "_remote_state", lambda b: remote)
    stats = sync_project(None, project, GlobalConfig())
    assert stats.unchanged == 1
    assert stats.uploaded == stats.updated == stats.deleted == 0


def test_dry_run_lists_exact_paths(project, tmp_path, monkeypatch):
    """source: shape"""
    (tmp_path / "new.py").write_text("x")
    monkeypatch.setattr(sync_mod, "_remote_state",
                        lambda b: _remote(["gone.py"]))
    stats = sync_project(None, project, GlobalConfig(), dry_run=True)
    assert stats.planned["upload"] == ["new.py"]
    assert stats.planned["delete"] == ["gone.py"]


def test_delete_guard_blocks_empty_local_scan(project, monkeypatch):
    # No local files at all, remote has docs → must refuse to delete.
    """source: shape"""
    monkeypatch.setattr(sync_mod, "_remote_state",
                        lambda b: _remote([f"f{i}.py" for i in range(3)]))
    stats = sync_project(None, project, GlobalConfig())
    assert stats.deleted == 0
    assert any("delete-guard" in e for e in stats.errors)


def test_delete_guard_threshold_requires_confirmation(project, tmp_path, monkeypatch):
    """source: shape"""
    (tmp_path / "keep.py").write_text("x")
    remote = _remote([f"f{i}.py" for i in range(15)])
    monkeypatch.setattr(sync_mod, "_remote_state", lambda b: remote)
    # keep.py would upload — stub the network ops so no real calls happen
    monkeypatch.setattr(sync_mod, "_do_upload", lambda *a, **k: "fake-id")
    deleted_ids = []
    monkeypatch.setattr(sync_mod, "_do_delete", lambda b, fid: deleted_ids.append(fid))

    # Without a confirmer: skipped
    stats = sync_project(None, project, GlobalConfig())
    assert stats.deleted == 0
    assert deleted_ids == []
    assert any("delete-guard" in e for e in stats.errors)

    # Confirmer declines: skipped
    stats = sync_project(None, project, GlobalConfig(), confirm_deletes=lambda paths: False)
    assert stats.deleted == 0
    assert deleted_ids == []

    # Confirmer approves: deletions run
    stats = sync_project(None, project, GlobalConfig(), confirm_deletes=lambda paths: True)
    assert stats.deleted == 15
    assert len(deleted_ids) == 15


def test_small_deletions_pass_without_confirmation(project, tmp_path, monkeypatch):
    """source: shape"""
    (tmp_path / "keep.py").write_text("x")
    monkeypatch.setattr(sync_mod, "_remote_state",
                        lambda b: _remote(["old.py"]))
    monkeypatch.setattr(sync_mod, "_do_upload", lambda *a, **k: "fake-id")
    monkeypatch.setattr(sync_mod, "_do_delete", lambda *a, **k: None)
    stats = sync_project(None, project, GlobalConfig())
    assert stats.deleted == 1
    assert not stats.errors


def test_rate_limit_retry_uses_injectable_sleep(monkeypatch):
    """source: shape"""
    sleeps = []
    monkeypatch.setattr(sync_mod, "_sleep", sleeps.append)
    monkeypatch.setattr(sync_mod, "_is_rate_limited", lambda e: True)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("429")
        return "ok"

    assert sync_mod._with_rate_limit_retry(flaky) == "ok"
    assert sleeps == [2, 3]  # 2**0+1, 2**1+1 — no real time elapsed


def test_transient_internal_errors_are_retried(monkeypatch):
    """source: shape"""
    sleeps = []
    monkeypatch.setattr(sync_mod, "_sleep", sleeps.append)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("INTERNAL: Failed to create storage ledger file (update_document)")
        return "ok"

    assert sync_mod._with_rate_limit_retry(flaky) == "ok"
    assert sleeps == [2]


def test_non_transient_errors_are_not_retried(monkeypatch):
    """source: shape"""
    sleeps = []
    monkeypatch.setattr(sync_mod, "_sleep", sleeps.append)

    def fatal():
        raise RuntimeError("PERMISSION_DENIED: key expired")

    with pytest.raises(RuntimeError):
        sync_mod._with_rate_limit_retry(fatal)
    assert sleeps == []


def _ticking_clock(monkeypatch, step: float):
    """A clock that advances `step` seconds per read: each attempt looks that long."""
    now = {"t": 0.0}

    def clock():
        now["t"] += step
        return now["t"]

    monkeypatch.setattr(sync_mod, "_clock", clock)


def test_a_spent_deadline_is_not_retried(monkeypatch):
    """source: live 2026-10-24 the xAI SDK's 27-min RPC deadline retried 5x = 2h15m on one wedged op"""
    sleeps = []
    monkeypatch.setattr(sync_mod, "_sleep", sleeps.append)
    _ticking_clock(monkeypatch, step=sync_mod.SPENT_DEADLINE_SECONDS)
    calls = {"n": 0}

    def wedged():
        calls["n"] += 1
        raise RuntimeError("<_InactiveRpcError: StatusCode.DEADLINE_EXCEEDED Deadline Exceeded>")

    with pytest.raises(RuntimeError, match="DEADLINE_EXCEEDED"):
        sync_mod._with_rate_limit_retry(wedged)
    assert calls["n"] == 1
    assert sleeps == []


def test_a_quick_server_deadline_is_still_retried(monkeypatch):
    """source: invariant a deadline_exceeded that returns fast is a server hiccup and keeps its retry"""
    sleeps = []
    monkeypatch.setattr(sync_mod, "_sleep", sleeps.append)
    _ticking_clock(monkeypatch, step=0.1)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("DEADLINE_EXCEEDED: upstream indexer")
        return "ok"

    assert sync_mod._with_rate_limit_retry(flaky) == "ok"
    assert sleeps == [2]
