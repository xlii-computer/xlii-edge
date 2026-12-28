"""`xlii team` — team_id discovery and config caching."""

import argparse
import json
from types import SimpleNamespace

import xlii.bootstrap as boot
import xlii.config as config_mod
from xlii.cmds.provision import team as team_mod


def test_team_id_from_validation_prefers_scope_id():
    """source: shape"""
    data = {
        "scope": "SCOPE_TEAM",
        "scopeId": "aaaa-bbbb",
        "teamId": "legacy-id",
    }
    assert boot.team_id_from_validation(data) == "aaaa-bbbb"


def test_team_id_from_validation_falls_back_to_team_id():
    """source: shape"""
    assert boot.team_id_from_validation({"teamId": "tid-1"}) == "tid-1"


def test_discover_team_id_uses_validation_before_teams_list(monkeypatch):
    """source: shape"""
    calls: list[str] = []

    def fake_request(method, url, mgmt, **kw):
        calls.append(url)
        if "validation" in url:
            return {"scopeId": "from-validation", "scope": "SCOPE_TEAM"}
        raise boot.BootstrapError("should not list teams")

    monkeypatch.setattr(boot, "_request", fake_request)
    cfg = SimpleNamespace(team_id=None, management_api_key="mgmt")
    assert boot.discover_team_id(cfg) == "from-validation"
    assert len(calls) == 1
    assert "validation" in calls[0]


def test_discover_team_id_cached_wins(monkeypatch):
    """source: shape"""
    monkeypatch.setattr(boot, "_request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    cfg = SimpleNamespace(team_id="cached", management_api_key="mgmt")
    assert boot.discover_team_id(cfg) == "cached"


def _patch_config_file(monkeypatch, cfg_file):
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    monkeypatch.setattr(boot, "GLOBAL_CONFIG_FILE", cfg_file)
    monkeypatch.setattr(team_mod, "GLOBAL_CONFIG_FILE", cfg_file)


def test_team_discover_writes_config(tmp_path, monkeypatch):
    """source: shape"""
    cfg_dir = tmp_path / "xlii"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "config.json"
    cfg_file.write_text(json.dumps({"team_id": "", "keys": []}))
    _patch_config_file(monkeypatch, cfg_file)

    meta = {"name": "lab", "scope": "SCOPE_TEAM", "scopeId": "team-uuid-1"}
    monkeypatch.setattr(team_mod, "validate_management_key_meta", lambda _k: meta)
    monkeypatch.setattr(team_mod, "discover_team_id_from_validation", lambda _k: "team-uuid-1")
    monkeypatch.setattr(team_mod, "verify_team_access", lambda _k, _t: 3)
    monkeypatch.setattr(team_mod, "require_management_key", lambda _c: "mgmt")

    lines: list[str] = []
    monkeypatch.setattr(team_mod.console, "print", lambda *a, **k: lines.append(" ".join(str(x) for x in a)))

    rc = team_mod.cmd_team(argparse.Namespace(action="discover", force=False, verify=True))
    assert rc == 0
    saved = json.loads(cfg_file.read_text())
    assert saved["team_id"] == "team-uuid-1"


def test_team_set_rejects_bad_uuid(tmp_path, monkeypatch):
    """source: spec docs/ARCHITECTURE.md §13 (xlii team: team_id discovery and config caching)"""
    cfg_dir = tmp_path / "xlii"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "config.json"
    cfg_file.write_text("{}")
    _patch_config_file(monkeypatch, cfg_file)
    monkeypatch.setattr(boot, "require_management_key", lambda _c: "mgmt")

    rc = team_mod.cmd_team(argparse.Namespace(action="set", team_id="not-a-uuid", verify=False))
    assert rc == 1
