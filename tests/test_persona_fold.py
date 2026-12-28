"""The Fold — Vector A: `/personas` folds into `/persona`.

Bare `/persona` lists every persona (house convention: bare-lists, argument-acts),
current marked; `/personas` is a hidden alias that lands on the same handler. The
list prints through the session console (the `out` seam), not the buried global.
"""

from __future__ import annotations

import xlii.persona
from xlii.repl_cmds.chat import _persona_handler
from tests.helpers import FakeConsole

Persona = xlii.persona.Persona


def _isolate(monkeypatch, tmp_path, *names):
    pdir = tmp_path / "personas"
    monkeypatch.setattr(xlii.persona, "PERSONAS_DIR", pdir)
    monkeypatch.setattr(xlii.persona, "CHAT_STATE_DIR", tmp_path / "chat")
    pdir.mkdir(parents=True, exist_ok=True)
    for n in names:
        (pdir / f"{n}.md").write_text(f"You are {n}.")


def _ctx(current):
    con = FakeConsole()
    return {"persona": Persona(current), "console": con}, con


def test_bare_persona_lists_with_current_marked(tmp_path, monkeypatch):
    """source: spec proposals/done/the-fold.md (Vector A, /personas folds into /persona)"""
    _isolate(monkeypatch, tmp_path, "sample_persona_1", "sample_persona_2")
    ctx, con = _ctx("sample_persona_1")
    assert _persona_handler("/persona", ctx) is True
    text = con.text
    assert "sample_persona_1" in text and "sample_persona_2" in text        # every persona listed
    assert "●" in text                              # current is marked
    assert "to switch" in text                      # bare-lists + usage hint


def test_personas_alias_lists_the_same(tmp_path, monkeypatch):
    """source: spec proposals/done/the-fold.md (Vector A, /personas folds into /persona)
    `/personas` routes to `_persona_handler` (a hidden alias) → bare listing."""
    _isolate(monkeypatch, tmp_path, "sample_persona_1", "sample_persona_2")
    ctx, con = _ctx("sample_persona_2")
    assert _persona_handler("/personas", ctx) is True
    text = con.text
    assert "sample_persona_1" in text and "sample_persona_2" in text
    assert "to switch" in text


def test_bare_persona_prints_to_session_console_not_global(tmp_path, monkeypatch):
    """source: shape
    The `out` seam: the listing must land on ctx['console'] (the buried global
    would be invisible in the TUI)."""
    _isolate(monkeypatch, tmp_path, "sample_persona_1")
    ctx, con = _ctx("sample_persona_1")
    _persona_handler("/persona", ctx)
    assert "sample_persona_1" in con.text                       # went to the session console
