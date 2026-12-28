"""The single source of truth for "which persona is the default here".

`resolve_default_persona` unifies `/mojo`, the daemon `/whoami`, and the
daemon fallback so talk lands on the SAME journal (mojo). It returns an ID
(on-disk-resolvable, lowercase), never the display name.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.persona import (
    _LEGACY_UNNAMED_ID as OLD_ID,
    DEFAULT_PERSONA_DISPLAY,
    DEFAULT_PERSONA_ID,
    factory_persona_id,
    journal_knob_id,
    persona_id_from_project_name,
    resolve_default_persona,
    talk_persona_id,
)


def test_precedence_project_over_cfg_over_shipped_default():
    """source: shape"""
    proj = SimpleNamespace(bound_persona="sample_persona")
    cfg = SimpleNamespace(fallback_persona="sample_persona_2")  # same field GlobalConfig now persists
    assert resolve_default_persona(project=proj, cfg=cfg) == "sample_persona"   # binding wins
    assert resolve_default_persona(cfg=cfg) == "sample_persona_2"                 # then cfg fallback
    assert resolve_default_persona() == DEFAULT_PERSONA_ID           # then shipped default


def test_blank_and_whitespace_are_treated_as_unset():
    """source: invariant blank and whitespace are treated as unset"""
    proj = SimpleNamespace(bound_persona="   ")
    cfg = SimpleNamespace(fallback_persona="")
    assert resolve_default_persona(project=proj, cfg=cfg) == DEFAULT_PERSONA_ID


def test_a_leftover_knob_with_the_old_spelling_is_the_journal():
    """source: shape
    An earlier build spelled the journal's id differently. A knob that
    still says it must keep [M] / the daemon on the journal."""
    cfg = SimpleNamespace(fallback_persona=OLD_ID)
    assert journal_knob_id(OLD_ID) == DEFAULT_PERSONA_ID
    assert journal_knob_id("") == ""
    assert journal_knob_id("scout") == "scout"
    assert factory_persona_id(cfg) == DEFAULT_PERSONA_ID
    assert resolve_default_persona(cfg=cfg) == DEFAULT_PERSONA_ID
    # A project explicitly bound to a persona of that name stays on it
    # (the name is free for the owner to use again).
    proj = SimpleNamespace(bound_persona=OLD_ID)
    assert resolve_default_persona(project=proj, cfg=cfg) == OLD_ID


def test_reserved_default_and_mojo_are_factory_companion():
    """source: spec proposals/mojo-plus.md (the single source of truth for the default persona)"""
    from xlii.persona import canonicalize_persona_id, create_persona

    assert canonicalize_persona_id("default") == DEFAULT_PERSONA_ID
    assert canonicalize_persona_id("mojo") == DEFAULT_PERSONA_ID
    assert canonicalize_persona_id("DEFAULT") == DEFAULT_PERSONA_ID
    # Any other name is that persona — the old spelling is not an alias.
    assert canonicalize_persona_id(OLD_ID) == OLD_ID
    proj = SimpleNamespace(bound_persona="default")
    assert resolve_default_persona(project=proj) == DEFAULT_PERSONA_ID
    with pytest.raises(ValueError, match="reserved"):
        create_persona("default")


def test_talk_persona_id_uses_chat_folder_not_bound_default():
    """source: shape
    A persona island is that persona alone — bound_persona must not leak in."""
    proj = SimpleNamespace(name="chat/sample_persona_3", bound_persona="sample_persona")
    state = SimpleNamespace(project=proj, persona=None, cfg=None)
    assert persona_id_from_project_name("chat/sample_persona_3") == "sample_persona_3"
    assert talk_persona_id(state=state, project=proj) == "sample_persona_3"
    assert talk_persona_id(project=SimpleNamespace(name="lab", bound_persona="sample_persona")) == "sample_persona"


def test_returns_id_not_display_name():
    # The result must be handed straight to _lookup_persona (case-sensitive on
    # the on-disk file), so it must be the lowercase id, never the display name.
    """source: shape"""
    assert resolve_default_persona() == "mojo"
    assert resolve_default_persona() != DEFAULT_PERSONA_DISPLAY


def test_whoami_reply_uses_resolver_and_shows_display_name(monkeypatch):
    # CommandDaemon lives behind the optional [daemon] extra (omemo/slixmpp).
    # CI installs .[dev,tui] only — skip cleanly when the extra is absent.
    """source: shape"""
    pytest.importorskip("omemo")
    pytest.importorskip("slixmpp_omemo")

    # The daemon /whoami string: resolver picks the id; the shipped default is
    # shown by its display name (a display literal never matched the lowercase
    # on-disk id).
    from xlii.persona import DEFAULT_PERSONA_DISPLAY as DISP

    class _D:
        cfg = SimpleNamespace(node_name="throne", fallback_persona="",
                              jid="daemon@home.test")
        _whoami_reply = __import__("xlii.daemon", fromlist=["CommandDaemon"]).CommandDaemon._whoami_reply
        # /whoami names the persona through _persona_display since faux-phone F1.
        _persona_display = __import__("xlii.daemon", fromlist=["CommandDaemon"]).CommandDaemon._persona_display

    out = _D._whoami_reply(_D())
    assert f"persona: {DISP}" in out and "throne" in out

    # A CUSTOM fallback shows its configured id verbatim (not forced to display).
    class _D2:
        cfg = SimpleNamespace(node_name="node1", fallback_persona="scout",
                              jid="daemon@home.test")
        _whoami_reply = _D._whoami_reply
        _persona_display = _D._persona_display

    assert "persona: scout" in _D2._whoami_reply(_D2())

    # A leftover knob with the journal's old spelling shows Mojo.
    class _D3:
        cfg = SimpleNamespace(node_name="throne", fallback_persona=OLD_ID,
                              jid="daemon@home.test")
        _whoami_reply = _D._whoami_reply
        _persona_display = _D._persona_display

    assert f"persona: {DISP}" in _D3._whoami_reply(_D3())
    assert OLD_ID not in _D3._whoami_reply(_D3()).lower()
