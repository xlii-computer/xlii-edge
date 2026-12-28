"""Commands panel → Describe (owner, 2026-09-30).

The panel seeds a command into the input (review-before-run). It now also
describes one: Describe runs ``/describe <name>`` straight away (it only
reads), the answer lands on the tape, and a ``↩ Commands`` row above it
reopens the panel — a lookup is a question in command form."""

from __future__ import annotations

from xlii.face_panes.views import STREAM_VIEW
from xlii.panes import ENQUEUE_TURN, PREFILL
from tests.test_panel_hub_h2 import _armed
from xlii import active_session
from xlii.repl_cmds import register_all

register_all()


def test_the_menu_offers_seed_first_then_describe():
    """source: shape"""
    from xlii.panes.menu import MenuPane

    prev = active_session.set_active_session(None)
    try:
        pane = MenuPane("menu://")
        pane.mount(pane.address, select="menu://tasks")
        acts = pane.actions()
    finally:
        active_session.set_active_session(prev)
    assert [a.name for a in acts] == ["seed", "describe"]
    assert acts[0].outcome.kind == PREFILL
    assert acts[1].outcome.kind == ENQUEUE_TURN and acts[1].outcome.text == "/describe tasks"


def test_a_lookup_folds_the_panel_back_with_a_return_row(tmp_path):
    """source: shape"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_panel("menu") is True
    deck.note_submitted_command("/describe help")
    assert deck.slot_tuple()[0] == STREAM_VIEW                 # the tape is back for the answer
    assert server.folds == []                                  # the row waits for the answer
    assert deck.flush_lookup_fold() is True                    # the input loop, after the output
    assert server.folds and server.folds[-1].startswith("menu://")
    assert deck.flush_lookup_fold() is False                   # once
    # an ordinary command still brings the tape back without a row
    server.folds.clear()
    deck.open_panel("menu")
    deck.note_submitted_command("/status")
    assert server.folds == []


def test_a_slash_line_from_a_pane_runs_as_written():
    """source: shape
    The face (and TUI) fold a pane's selection into a submitted PROMPT as
    context; a slash command must run as written, or /describe looks up the
    whole block (caught live 2026-09-30)."""
    from xlii.face_panes.views import _with_context
    from xlii.tui.dock_surface import _with_context as tui_with_context

    for fold in (_with_context, tui_with_context):
        assert fold("/describe tasks", "menu://tasks") == "/describe tasks"
        assert fold("  /describe tasks", "menu://tasks") == "  /describe tasks"
        assert fold("explain this", "") == "explain this"


def test_the_input_loop_flushes_the_lookup_row_after_the_command():
    """source: shape"""
    import inspect

    from xlii.serve_face import input_mixin

    src = inspect.getsource(input_mixin)
    run = src.index("result = self._run_chat_input(text)")
    flush = src.index("self.deck.flush_lookup_fold()")
    assert run < flush                                         # after the command wrote its output
