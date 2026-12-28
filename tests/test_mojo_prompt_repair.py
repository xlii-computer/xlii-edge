"""A stale mojo.md (an earlier build's stock starter) is healed before a Mojo+ turn."""

from __future__ import annotations

from xlii.persona import (
    DEFAULT_PERSONA_ID,
    Persona,
    _LEGACY_STARTER_MARKERS,
    mojo_prompt_is_legacy,
    repair_stale_mojo_prompt,
)

# an earlier build's starter, built from the markers the repair looks for
_STALE = "\n".join(_LEGACY_STARTER_MARKERS[1:]) + "\n"


def test_detects_an_earlier_starter_in_mojo(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr(
        "xlii.persona.PERSONAS_DIR",
        tmp_path / "personas",
    )
    p = Persona(DEFAULT_PERSONA_ID)
    p.write_prompt(_STALE)
    assert mojo_prompt_is_legacy(p.prompt_body()) is True


def test_repair_replaces_legacy_mojo(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr(
        "xlii.persona.PERSONAS_DIR",
        tmp_path / "personas",
    )
    p = Persona(DEFAULT_PERSONA_ID)
    p.write_prompt(_STALE)
    assert repair_stale_mojo_prompt(p) is True
    body = p.prompt_body()
    assert "the mojo hires the worker" in body
    assert not mojo_prompt_is_legacy(body)
    assert p.prompt_path.with_suffix(".md.legacy").is_file()


def test_a_starter_naming_the_old_spelling_is_reseeded(tmp_path, monkeypatch):
    """source: live 2026-10-26 the owner's "good morning" over XMPP got "I'm mojo not ixaac": their mojo.md still said `/chat ixaac`, its only difference from the shipped starter"""
    from xlii.persona import DEFAULT_PERSONA_DISPLAY, stock_persona_prompt

    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "personas")
    stale = stock_persona_prompt(DEFAULT_PERSONA_DISPLAY).replace(
        "Other chat personas (`/chat <name>`)", "Chat personas (`/chat ixaac`)")
    assert "/chat ixaac" in stale
    p = Persona(DEFAULT_PERSONA_ID)
    p.write_prompt(stale)
    assert repair_stale_mojo_prompt(p) is True
    assert "ixaac" not in p.prompt_body().lower()
    assert "/chat ixaac" in p.prompt_path.with_suffix(".md.legacy").read_text()
