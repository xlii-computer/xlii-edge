"""Mojo says its own name (owner, 2026-10-01).

Mojo kept introducing itself by an earlier build's name and, asked why, said
the name was baked into its prompt. It wasn't: the persona file says Mojo. Its
saved turns from that earlier build carry the old name and ride along as its
history. The journal now gets one line naming it."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.persona import identity_addendum


def test_mojo_gets_its_name_and_no_other():
    """source: spec proposals/mojo-plus.md (Mojo says its own name, owner 2026-10-01)"""
    line = identity_addendum(SimpleNamespace(name="mojo"), SimpleNamespace(fallback_persona=""))
    assert line.startswith("Your name is Mojo. Introduce yourself as Mojo.")
    assert "another name from an earlier build; it is not yours" in line
    assert "name only what is actually in front of you" in line
    assert "xaac" not in line.lower()                     # the old name is never spoken


def test_a_renamed_journal_uses_its_own_name():
    """source: spec proposals/mojo-plus.md (Mojo says its own name, owner 2026-10-01)"""
    line = identity_addendum(SimpleNamespace(name="nova"), SimpleNamespace(fallback_persona="nova"))
    assert line.startswith("Your name is nova.")


def test_other_personas_get_nothing():
    """source: shape"""
    cfg = SimpleNamespace(fallback_persona="")
    for name in ("dj", "scribe", "research", ""):
        assert identity_addendum(SimpleNamespace(name=name), cfg) == ""


def test_the_oneshot_puts_it_in_the_system_prompt():
    """source: shape"""
    import inspect

    from xlii.cmds.sessions import ask

    src = inspect.getsource(ask.run_persona_oneshot)
    assert "who = identity_addendum(persona, cfg)" in src
    assert 'content = content.rstrip() + "\\n\\n" + who' in src
