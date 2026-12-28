"""Supabase registry stub — no-op without env."""

from __future__ import annotations

import xlii.supabase_registry as reg


def test_not_configured_without_env(monkeypatch):
    """source: spec docs/ARCHITECTURE.md §13 (the Supabase registry stub, a no-op without env)"""
    for name in reg._REQUIRED:
        monkeypatch.delenv(name, raising=False)
    assert reg.is_configured() is False
    assert reg.public_client_config() is None
    status = reg.registry_status()
    assert status["configured"] is False
    assert status["url_set"] is False


def test_configured_when_all_env_set(monkeypatch):
    """source: spec docs/ARCHITECTURE.md §13 (the Supabase registry stub, a no-op without env)"""
    monkeypatch.setenv(reg.ENV_URL, "https://example.supabase.co")
    monkeypatch.setenv(reg.ENV_ANON_KEY, "anon-test")
    monkeypatch.setenv(reg.ENV_SERVICE_ROLE_KEY, "service-test")
    assert reg.is_configured() is True
    cfg = reg.public_client_config()
    assert cfg == {
        "url": "https://example.supabase.co",
        "anon_key": "anon-test",
    }
    status = reg.registry_status()
    assert status["configured"] is True
    assert "service-test" not in str(status)


def test_partial_env_is_not_configured(monkeypatch):
    """source: spec docs/ARCHITECTURE.md §13 (the Supabase registry stub, a no-op without env)"""
    monkeypatch.setenv(reg.ENV_URL, "https://example.supabase.co")
    monkeypatch.delenv(reg.ENV_ANON_KEY, raising=False)
    monkeypatch.delenv(reg.ENV_SERVICE_ROLE_KEY, raising=False)
    assert reg.is_configured() is False
    assert reg.public_client_config() is None
