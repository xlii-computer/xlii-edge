"""Tests for #61 — card table key state agrees with live auth_bearings when
the vault opens by keyring, never calls 'vault not asked' 'unset', and adds
no new keyring unlock call on a seat's turn."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def _make_card(plugins_dir, pid: str, env_var: str) -> None:
    (plugins_dir / f"{pid}.md").write_text(
        f"---\nid: {pid}\nname: {pid}\neffect: read-only\n"
        f"trust: subscription\nauth_env_vars:\n  - {env_var}\nactions:\n"
        f"  - {{id: read, description: r, method: GET, url: 'https://sample.example/r'}}\n"
        "---\nbody\n",
        encoding="utf-8",
    )


def _setup_seat_env(tmp_path, monkeypatch):
    import xlii.config as C
    import xlii.vault as vault_mod
    from xlii.persona import Persona
    from xlii.roster import Roster, Seat, save_roster

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    personas_dir = cfg_dir / "personas"
    personas_dir.mkdir()
    plugins_dir = cfg_dir / "plugins"
    plugins_dir.mkdir()

    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", personas_dir)
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", plugins_dir)
    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.delenv(vault_mod.ENV_VAR, raising=False)
    monkeypatch.delenv(vault_mod.ENV_VAR_LEGACY, raising=False)
    monkeypatch.delenv("SAMPLE_READY_KEY", raising=False)
    monkeypatch.delenv("SAMPLE_MISSING_KEY", raising=False)

    _make_card(plugins_dir, "sample_ready", "SAMPLE_READY_KEY")
    _make_card(plugins_dir, "sample_missing", "SAMPLE_MISSING_KEY")

    (personas_dir / "sample_seat.md").write_text(
        "---\nid: sample_seat\nplugins: [sample_ready, sample_missing]\n---\nSample seat.\n",
        encoding="utf-8",
    )
    save_roster(Roster(seats={
        "sample_seat": Seat(name="sample_seat", persona="sample_seat", role="You are sample_seat.", plugins=True),
    }))
    return cfg_dir, Persona("sample_seat")


def test_keyring_open_vault_without_env_key_gives_same_word_in_both_places(tmp_path, monkeypatch):
    """source: spec speak-easy #61 (a process whose vault is open by keyring, with no vault key in its environment, gives the same word in auth_bearings and the [house] card table, with no extra vault/keyring unlock)"""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod
    from tests.helpers import FakeConsole, make_project
    from xlii.cmds.sessions.ask import run_persona_oneshot

    _cfg_dir, persona = _setup_seat_env(tmp_path, monkeypatch)

    # Scratch vault opened ONLY via simulated OS keyring (no XLII_VAULT_KEY in env, no .vault-key file).
    scratch_master = Fernet.generate_key()
    monkeypatch.setattr(vault_mod, "_read_keyring_key", lambda: scratch_master)
    monkeypatch.setattr(vault_mod, "_write_keyring_key", lambda _k: True)
    secret_val = "sk-sample-never-logged-value"
    vault_mod.Vault.unlock(create_if_missing=True).set("sample_ready", "SAMPLE_READY_KEY", secret_val)

    # Count Vault.unlock calls during the seat's turn: must be at most 1 (never a second open in opening_shop).
    real_unlock = vault_mod.Vault.unlock
    unlock_calls = []

    def counting_unlock(*args, **kwargs):
        unlock_calls.append((args, kwargs))
        return real_unlock(*args, **kwargs)

    monkeypatch.setattr(vault_mod.Vault, "unlock", classmethod(lambda cls, *a, **k: counting_unlock(*a, **k)))
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project", lambda *a, **k: make_project(tmp_path))
    monkeypatch.setattr(
        "xlii.profile.chat_profile",
        lambda *a, **k: SimpleNamespace(
            memory=SimpleNamespace(persist=lambda *a, **k: set(), turns_dir=tmp_path),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.seed_chat_history",
        lambda *a, **k: ([{"role": "system", "content": "s"}], 0, 0),
    )
    seen: dict[str, str] = {}

    class FakeAgent:
        def __init__(self, **kw):
            self.history = kw.get("history") or []
            self.lab_project = None
            self.session = kw.get("session")

        def run_turn(self, message, **k):
            seen["message"] = message
            return ("ok", set(), None)

    monkeypatch.setattr("xlii.cmds.sessions.ask.Agent", FakeAgent)
    run_persona_oneshot(
        persona, "hey hey",
        pool=SimpleNamespace(primary=lambda: None),
        cfg=SimpleNamespace(management_api_key="", gigwork={}),
        console=FakeConsole(), local_only=True, auto_pull=False, persist=False,
        seat_role="You are sample_seat.",
    )

    msg = seen["message"]
    # Both places agree for the set card AND the unset card.
    assert "sample_ready: ready" in msg
    assert "sample_ready · key set" in msg
    assert "sample_missing: SAMPLE_MISSING_KEY unset" in msg
    assert "sample_missing · key unset" in msg
    # Auth header explicitly states precedence over any card table below.
    assert "supersedes any earlier turn's claim and any card table below" in msg
    # Never prints "unset (env)" or leaks the secret value.
    assert "unset (env)" not in msg
    assert secret_val not in msg
    # Vault opened once (by auth_bearings_with_states), zero extra opens from opening_shop.
    assert len(unlock_calls) == 1


def test_unreadable_vault_reports_vault_unreadable_in_both_places(tmp_path, monkeypatch):
    """source: spec speak-easy #61 — unreadable vault never masquerades as key unset in auth_bearings or the card table"""
    import xlii.vault as vault_mod
    from xlii.opening_shop import opening_shop
    from xlii.plugin_form import auth_bearings_with_states

    _setup_seat_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        vault_mod.Vault, "unlock",
        classmethod(lambda cls, *a, **k: (_ for _ in ()).throw(vault_mod.VaultError("sealed"))),
    )
    line, states = auth_bearings_with_states(["sample_ready", "sample_missing"])
    assert "vault UNREADABLE" in line
    assert states == {"sample_ready": "vault unreadable", "sample_missing": "vault unreadable"}
    block = opening_shop("sample_seat", SimpleNamespace(gigwork={}), card_key_states=states)
    assert "sample_ready · key vault unreadable" in block
    assert "sample_missing · key vault unreadable" in block
    assert "key unset" not in block


def test_standalone_opening_shop_never_opens_keyring_and_never_says_unset(tmp_path, monkeypatch):
    """source: invariant speak-easy #61 + 2026-09-27 — standalone opening_shop never touches the vault/keyring without XLII_VAULT_KEY and says 'vault not asked', never 'unset'"""
    import xlii.vault as vault_mod
    from xlii.opening_shop import opening_shop, seat_cards

    _setup_seat_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        vault_mod, "_read_keyring_key",
        lambda: pytest.fail("opening_shop must never call the OS keyring"),
    )
    monkeypatch.setattr(
        vault_mod.Vault, "unlock",
        classmethod(lambda cls, *a, **k: pytest.fail("opening_shop must never open the vault without XLII_VAULT_KEY")),
    )
    cards = dict((pid, st) for pid, st, _sigs in seat_cards("sample_seat"))
    assert cards == {"sample_ready": "vault not asked", "sample_missing": "vault not asked"}
    block = opening_shop("sample_seat", SimpleNamespace(gigwork={}))
    assert "sample_ready · key vault not asked" in block
    assert "unset" not in block


def test_a_token_the_watcher_found_rejected_stands_in_the_table_and_the_live_line_gives_way_to_it(tmp_path, monkeypatch):
    """source: spec speak-easy #61 (neon 2026-12-15 22:34 CST: "Watcher auth_waits still take precedence if a token was rejected"). The live line says whether a key is stored; a stored key the service refused is the table's to say, and the line that stands over the table gives way to it there."""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod
    from xlii.opening_shop import opening_shop
    from xlii.plugin_form import auth_bearings_with_states

    _setup_seat_env(tmp_path, monkeypatch)
    master = Fernet.generate_key()
    monkeypatch.setattr(vault_mod, "_read_keyring_key", lambda: master)
    monkeypatch.setattr(vault_mod, "_write_keyring_key", lambda _k: True)
    vault_mod.Vault.unlock(create_if_missing=True).set("sample_ready", "SAMPLE_READY_KEY", "sample-value-0001")
    monkeypatch.setattr(
        "xlii.watch_engine.auth_waits",
        lambda *a, **k: {"sample_ready": "token rejected — store a new one and the source resumes"},
    )

    line, states = auth_bearings_with_states(["sample_ready", "sample_missing"])
    assert states == {"sample_ready": "set", "sample_missing": "unset"}       # the key is stored: the live check's word
    assert "sample_ready: ready" in line
    block = opening_shop("sample_seat", SimpleNamespace(gigwork={}), card_key_states=states)
    assert "sample_ready · key token rejected" in block                       # the table still says the service refused it
    assert "sample_ready · key set" not in block
    assert "sample_missing · key unset" in block                              # a card with no wait takes the live word
    assert "except where the table says a token was rejected" in line         # and the line above does not overrule the table there
