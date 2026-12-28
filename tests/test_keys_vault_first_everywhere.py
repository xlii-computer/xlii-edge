"""Every reader of a provider key looks in the vault's ``gig`` slot first and
the environment second — /consult's judges and the memory embedder read the
environment only, so a key moved out of the shell rc broke them (2026-10-19)."""

from __future__ import annotations

import pytest

from xlii import chat_backend as cb


@pytest.fixture
def vault_keys(monkeypatch):
    keys: dict[str, str] = {}
    monkeypatch.setattr(cb, "_gig_vault_keys", lambda: keys)
    return keys


def test_the_embedder_reads_the_vault_first_then_the_env(vault_keys, monkeypatch):
    """source: owner 2026-10-19 — moving keys out of ~/.bashrc into the vault ("lets switch it then"); the embedder read only the environment"""
    from xlii import embedder

    monkeypatch.delenv("EMBED_TEST_KEY", raising=False)
    with pytest.raises(embedder.EmbedderError):
        embedder._resolve_api_key("EMBED_TEST_KEY", key_optional=False)
    monkeypatch.setenv("EMBED_TEST_KEY", "from-env")
    assert embedder._resolve_api_key("EMBED_TEST_KEY", key_optional=False) == "from-env"
    vault_keys["EMBED_TEST_KEY"] = "from-vault"
    assert embedder._resolve_api_key("EMBED_TEST_KEY", key_optional=False) == "from-vault"
    assert embedder._resolve_api_key("", key_optional=True) == "unused"


def test_consult_reads_the_vault_first_and_names_the_store_command(vault_keys, monkeypatch):
    """source: owner 2026-10-19 — moving keys out of ~/.bashrc into the vault; /consult's judges read only the environment"""
    from xlii import secondary_ai as sa

    monkeypatch.delenv("JUDGE_TEST_KEY", raising=False)
    monkeypatch.setattr(sa, "_resolve_profile", lambda p: {
        "provider": "openai", "model": "m", "api_key_env": "JUDGE_TEST_KEY", "base_url": "http://127.0.0.1:9/v1"})
    with pytest.raises(RuntimeError, match=r"JUDGE_TEST_KEY not set — store it with `xlii auth set gig JUDGE_TEST_KEY`"):
        sa.query_with_profile(None, "x")
    seen: list[str] = []

    class _Stop(Exception):
        pass

    def fake_post(req, *a, **k):
        seen.append(repr(req.header_items()))
        raise _Stop

    vault_keys["JUDGE_TEST_KEY"] = "vault-judge-key"
    monkeypatch.setattr(sa.urllib.request, "urlopen", fake_post)
    with pytest.raises(Exception):
        sa.query_with_profile(None, "x")
    assert seen and "vault-judge-key" in "".join(seen)
