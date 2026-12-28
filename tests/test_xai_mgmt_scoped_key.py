"""Team-scoped management keys are forbidden ``GET /auth/teams`` (403
``management-api-key-auth-forbidden``). Live-fire 2026-09-23: a fresh key
from console.x.ai sank the config pane's account row even though
cfg.team_id was set, because resolve_active_team listed teams FIRST."""

from __future__ import annotations

import pytest

from xlii import bootstrap, xai_mgmt


def _forbid_teams(monkeypatch):
    calls = []

    def list_teams(key):
        calls.append("teams")
        raise xai_mgmt.AccountError(
            'GET /auth/teams → 403: {"code":7, "message":"Action cannot be '
            'performed with a management API key."}')
    monkeypatch.setattr(xai_mgmt, "list_teams", list_teams)
    return calls


def test_preferred_team_never_lists_teams(monkeypatch):
    """source: invariant preferred team never lists teams"""
    calls = _forbid_teams(monkeypatch)
    assert xai_mgmt.resolve_active_team("k", "team-1") == "team-1"
    assert calls == []


def test_no_preferred_uses_the_key_scope(monkeypatch):
    """source: shape"""
    calls = _forbid_teams(monkeypatch)
    monkeypatch.setattr(bootstrap, "validate_management_key_meta",
                        lambda key: {"scopeId": "team-9"})
    assert xai_mgmt.resolve_active_team("k", None) == "team-9"
    assert calls == []


def test_validation_failure_falls_back_to_the_teams_list(monkeypatch):
    """source: shape"""
    def bad(key):
        raise bootstrap.BootstrapError("nope")
    monkeypatch.setattr(bootstrap, "validate_management_key_meta", bad)
    monkeypatch.setattr(xai_mgmt, "list_teams", lambda key: [{"teamId": "only"}])
    assert xai_mgmt.resolve_active_team("k", None) == "only"


def test_team_status_is_empty_not_fatal_for_a_scoped_key(monkeypatch):
    """source: shape"""
    _forbid_teams(monkeypatch)
    assert xai_mgmt.team_status("k", "team-1") == {}


def test_team_status_other_errors_still_empty_but_list_surfaces(monkeypatch):
    """source: shape"""
    _forbid_teams(monkeypatch)
    with pytest.raises(xai_mgmt.AccountError):
        xai_mgmt.list_teams("k")
