"""Three-way merge on GlobalConfig.save() so concurrent/long-running sessions do not clobber disk."""

from __future__ import annotations

import json
from dataclasses import asdict

import xlii.config as C


def _global_cfg_sandbox(monkeypatch, tmp_path):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "config.json")
    C.GlobalConfig().save()


def _provider_row(name: str) -> dict:
    return {
        "kind": "openai_compat",
        "base_url": f"https://{name}.example/v1",
        "api_key_env": f"{name.upper()}_API_KEY",
        "model": f"{name}-1",
    }


def _disk_json() -> dict:
    return json.loads(C.GLOBAL_CONFIG_FILE.read_text())


def test_two_instances_different_top_level_keys_both_survive(tmp_path, monkeypatch):
    """source: live 2026-11-01 — a running session's save reverted max_chat_tool_iterations 40→20 and the router fine-tune→auto"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    a = C.GlobalConfig.load()
    b = C.GlobalConfig.load()

    a.max_chat_tool_iterations = 40
    a.save()

    b.coding_router["mode"] = "fine-tune"
    b.save()

    reloaded = C.GlobalConfig.load()
    assert reloaded.max_chat_tool_iterations == 40
    assert reloaded.coding_router.get("mode") == "fine-tune"


def test_two_instances_add_different_provider_rows_both_survive(tmp_path, monkeypatch):
    """source: invariant two loaded instances adding distinct gigwork.providers entries both survive on disk"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    a = C.GlobalConfig.load()
    b = C.GlobalConfig.load()

    a.gigwork.setdefault("providers", {})["alpha"] = _provider_row("alpha")
    a.save()

    b.gigwork.setdefault("providers", {})["beta"] = _provider_row("beta")
    b.save()

    providers = C.GlobalConfig.load().gigwork.get("providers", {})
    assert "alpha" in providers and providers["alpha"]["model"] == "alpha-1"
    assert "beta" in providers and providers["beta"]["model"] == "beta-1"


def test_same_key_changed_by_both_later_save_wins(tmp_path, monkeypatch):
    """source: invariant when two loaded instances modify the same key, the later save wins"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    a = C.GlobalConfig.load()
    b = C.GlobalConfig.load()

    a.max_chat_tool_iterations = 30
    a.save()

    b.max_chat_tool_iterations = 40
    b.save()

    assert C.GlobalConfig.load().max_chat_tool_iterations == 40


def test_key_deleted_by_one_stays_deleted(tmp_path, monkeypatch):
    """source: invariant a nested dict key deleted by one loaded instance stays deleted after another saves an unrelated change"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    seed = C.GlobalConfig.load()
    seed.gigwork = {"providers": {"x": _provider_row("x"), "keep": _provider_row("keep")}}
    seed.save()

    a = C.GlobalConfig.load()
    b = C.GlobalConfig.load()

    del a.gigwork["providers"]["x"]
    a.save()

    b.max_chat_tool_iterations = 40
    b.save()

    reloaded = C.GlobalConfig.load()
    assert "x" not in reloaded.gigwork.get("providers", {})
    assert "keep" in reloaded.gigwork.get("providers", {})
    assert reloaded.max_chat_tool_iterations == 40


def test_stale_unchanged_instance_writes_nothing_over_other(tmp_path, monkeypatch):
    """source: live 2026-11-01 — a running session's save reverted max_chat_tool_iterations 40→20 and the router fine-tune→auto"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    b = C.GlobalConfig.load()
    a = C.GlobalConfig.load()

    a.max_chat_tool_iterations = 40
    a.coding_router["mode"] = "fine-tune"
    a.save()

    b.save()

    reloaded = C.GlobalConfig.load()
    assert reloaded.max_chat_tool_iterations == 40
    assert reloaded.coding_router.get("mode") == "fine-tune"


def test_fresh_instance_writes_whole_object(tmp_path, monkeypatch):
    """source: invariant an un-loaded GlobalConfig() instance has no snapshot and writes its full state to disk"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    a = C.GlobalConfig.load()
    a.max_chat_tool_iterations = 40
    a.save()

    g = C.GlobalConfig()
    g.save()

    expected = asdict(g)
    expected.pop("management_api_key", None)
    assert _disk_json() == expected


def test_management_api_key_never_written(tmp_path, monkeypatch):
    """source: invariant management_api_key and _loaded_snapshot are never persisted to config.json"""
    _global_cfg_sandbox(monkeypatch, tmp_path)

    loaded = C.GlobalConfig.load()
    loaded.management_api_key = "sk-x"
    loaded.max_chat_tool_iterations = 40
    loaded.save()
    raw1 = _disk_json()
    assert "management_api_key" not in raw1
    assert "_loaded_snapshot" not in raw1

    fresh = C.GlobalConfig()
    fresh.management_api_key = "sk-x"
    fresh.save()
    raw2 = _disk_json()
    assert "management_api_key" not in raw2
    assert "_loaded_snapshot" not in raw2


def test_second_save_after_merge_does_not_revert(tmp_path, monkeypatch):
    """source: live 2026-11-01 — a running session's save reverted max_chat_tool_iterations 40→20 and the router fine-tune→auto"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    b = C.GlobalConfig.load()
    a = C.GlobalConfig.load()

    a.max_chat_tool_iterations = 40
    a.save()

    b.coding_router["mode"] = "fine-tune"
    b.save()

    b.max_tool_iterations = 35
    b.save()

    reloaded = C.GlobalConfig.load()
    assert reloaded.max_chat_tool_iterations == 40
    assert reloaded.coding_router.get("mode") == "fine-tune"
    assert reloaded.max_tool_iterations == 35


def test_unknown_disk_keys_preserved(tmp_path, monkeypatch):
    """source: invariant unknown or comment keys present on disk are preserved across repeated saves"""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    a = C.GlobalConfig.load()

    disk = _disk_json()
    disk["_comment"] = "keep this note"
    C.GLOBAL_CONFIG_FILE.write_text(json.dumps(disk, indent=2))

    a.max_chat_tool_iterations = 40
    a.save()
    a.max_tool_iterations = 25
    a.save()

    after = _disk_json()
    assert after.get("_comment") == "keep this note"
    assert after.get("max_chat_tool_iterations") == 40
    assert after.get("max_tool_iterations") == 25


def test_merge3_unit():
    """source: invariant _merge3 merges base, mine, and theirs across scalars, nested dicts, lists, deletions, and theirs-only keys"""
    base = {
        "unchanged": 1,
        "scalar": "old",
        "nested": {"a": 1, "b": 2, "drop": "bye"},
        "items": ["a", "b"],
        "remove_me": True,
    }
    mine = {
        "unchanged": 1,
        "scalar": "mine",
        "nested": {"a": 1, "b": 20, "added_mine": 3},
        "items": ["a", "c"],
    }
    theirs = {
        "unchanged": 99,
        "scalar": "old",
        "nested": {"a": 10, "b": 2, "drop": "bye", "theirs_only": "kept"},
        "items": ["a", "b", "d"],
        "remove_me": True,
        "top_theirs_only": "hello",
    }

    merged = C._merge3(base, mine, theirs)
    assert merged == {
        "unchanged": 99,
        "scalar": "mine",
        "nested": {"a": 10, "b": 20, "added_mine": 3, "theirs_only": "kept"},
        "items": ["a", "c"],
        "top_theirs_only": "hello",
    }


def test_an_unreadable_config_on_disk_is_rewritten_whole_never_cut_to_the_changes(tmp_path, monkeypatch):
    """source: invariant a save never writes a config smaller than the session's own — a broken file on disk gets the whole object, not a merge onto nothing"""
    import json

    import xlii.config as C

    path = tmp_path / "config.json"
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", path)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    C.GlobalConfig(max_tool_iterations=77).save()
    cfg = C.GlobalConfig.load(path)
    path.write_text("{ this is not json")                    # a hand edit that broke the file
    cfg.max_chat_tool_iterations = 33
    cfg.save()
    data = json.loads(path.read_text())
    assert data["max_chat_tool_iterations"] == 33 and data["max_tool_iterations"] == 77
    assert len(data) == len(C.GlobalConfig()._to_disk_dict())
