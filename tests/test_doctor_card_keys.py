"""Doctor names the keys the seats' cards need — the gigwork lines cover
configured brains only, so a stored GEMINI_API_KEY no brain used read as
nothing (owner 2026-10-19)."""

from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from xlii.roster import load_roster


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg / "personas")
    import xlii.vault as vault

    key = Fernet.generate_key()
    vf = cfg / "vault.enc"
    monkeypatch.setattr(vault, "VAULT_FILE", vf)
    monkeypatch.setattr(vault, "KEY_FILE", cfg / ".vault-key")
    monkeypatch.setenv(vault.ENV_VAR, key.decode())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def store(data: dict) -> None:
        vf.write_bytes(Fernet(key).encrypt(json.dumps(data).encode()))

    from xlii.plugin import install_stock_cards
    from xlii.stock_seats import install_stock_seat

    install_stock_seat("biff")
    install_stock_cards(["gemini-sandbox"])
    assert "biff" in load_roster().seats
    return store


def test_doctor_names_a_card_key_stored_in_its_shared_slot(house):
    """source: owner 2026-10-19 "xlii auth set gig GEMINI_API_KEY doesnt seem to set anything if i check it with xlii doctor afterwords. nothing exists" — the key was stored; doctor never looked"""
    from xlii.doctor import card_key_rows

    house({"gig": {"GEMINI_API_KEY": "AIza-fake-doctor-key"}})
    rows = {(card, env): (seats, where) for card, seats, env, where in card_key_rows()}
    seats, where = rows[("gemini-sandbox", "GEMINI_API_KEY")]
    assert "biff" in seats and where == "vault gig"


def test_doctor_says_where_to_store_a_missing_card_key(house, monkeypatch):
    """source: invariant a card key in neither the vault nor the env is a warn naming the exact store command; an exported one reads 'env'"""
    from xlii.doctor import card_key_rows, collect_doctor_findings

    house({})
    rows = {(card, env): where for card, _s, env, where in card_key_rows()}
    assert rows[("gemini-sandbox", "GEMINI_API_KEY")] == ""
    report = collect_doctor_findings(include_project=False)
    warns = [f for f in report.findings if f.severity == "warn" and "gemini-sandbox" in f.message]
    assert warns and "xlii auth set gig GEMINI_API_KEY" in warns[0].fix
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-fake-env")
    rows = {(card, env): where for card, _s, env, where in card_key_rows()}
    assert rows[("gemini-sandbox", "GEMINI_API_KEY")] == "env"
