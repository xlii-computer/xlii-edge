"""panel-hub H1 — the fold-back row (proposals/panel-hub.md §2–§3).

When a panel folds back (asked-while-open, or collapsed) exactly one
``↩ <label>`` row lands on the tape at that point: a pointer to the panel
address, never a snapshot. Gate: open-and-back writes nothing; ask-while-open
writes one row before the user turn; replayed tapes re-render the row;
consecutive fold-backs of the same panel with no turn between collapse."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from tests.test_face_panes import _deck
from tests.test_serve_face import _fake_state
from xlii.panel_views import (
    PANEL_MARK,
    is_panel_turn,
    panel_address_from_marks,
    panel_label,
    panel_mark,
    panel_row,
    panel_row_from_turn,
    write_panel_return,
)
from xlii.transcript import (
    Turn,
    is_system_turn,
    list_marks,
    load_recent_turns,
    turns_to_history,
    write_turn,
)

ASSETS = Path(__file__).resolve().parents[1] / "xlii" / "face_assets"


# --- the record: an empty turn with a system mark ---------------------------------


def test_panel_turn_round_trips_and_is_recognised(tmp_path):
    """source: property panel turn round trips and is recognised"""
    write_panel_return(tmp_path, "lint://")
    write_turn(tmp_path, "hello", "hi")
    turns = load_recent_turns(tmp_path, 10)
    assert [is_panel_turn(t) for t in turns] == [True, False]
    assert turns[0].marks == [panel_mark("lint://")] and panel_mark("lint://") == PANEL_MARK + "lint://"
    assert panel_address_from_marks(turns[0].marks) == "lint://"
    assert is_system_turn(turns[0]) and not is_system_turn(turns[1])


def test_panel_turn_never_reaches_model_history_or_bookmarks(tmp_path):
    """source: invariant panel turn never reaches model history or bookmarks"""
    write_turn(tmp_path, "q1", "a1")
    write_panel_return(tmp_path, "git://")
    write_turn(tmp_path, "q2", "a2", marks=["thesis"])
    hist = turns_to_history(load_recent_turns(tmp_path, 10))
    assert [h["content"] for h in hist] == ["q1", "a1", "q2", "a2"]
    assert [name for name, _ in list_marks(tmp_path)] == ["thesis"]


def test_write_panel_return_is_quiet_without_a_hole_and_on_bad_input(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    assert write_panel_return(None, "git://") is None
    assert write_panel_return(tmp_path, "") is None
    assert list(tmp_path.glob("*.md")) == []


def test_panel_row_shape_label_and_pane():
    """source: shape"""
    row = panel_row("git://")
    assert row["role"] == "panel" and row["address"] == "git://" and row["pane"] == "git"
    assert row["label"] and row["label"] != "git://"
    assert panel_label("file:///tmp/x") == "Files"
    assert panel_label("nosuch://") == "nosuch"
    t = Turn(timestamp="", user="", assistant="", marks=[panel_mark("lint://")])
    assert panel_row_from_turn(t)["address"] == "lint://"
    assert panel_row_from_turn(Turn(timestamp="", user="x", assistant="y")) is None


# --- the face writer: memory · wire · disk · dedupe · replay ----------------------


def _server(tmp_path):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.view_posture = "phone"
    sent: list[dict] = []
    server.send = lambda obj: sent.append(obj)
    return server, sent


def test_fold_back_lands_one_row_in_memory_on_the_wire_and_on_disk(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    server, sent = _server(tmp_path)
    assert server.panel_fold_back("git://") is True
    assert [t["role"] for t in server.stream_turns()] == ["panel"]
    ev = [e for e in sent if e.get("type") == "panel_return"]
    assert len(ev) == 1 and ev[0]["address"] == "git://" and ev[0]["pane"] == "git"
    tape = tmp_path / ".xlii" / "turns"
    turns = load_recent_turns(tape, 10)
    assert len(turns) == 1 and is_panel_turn(turns[0])


def test_ask_while_open_puts_the_row_before_the_user_turn(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    server, _sent = _server(tmp_path)
    server.panel_fold_back("git://")
    server._begin_talk_turn("what changed?")
    server._finish_talk_turn("two files", "mojo")
    roles = [t["role"] for t in server.stream_turns()]
    assert roles == ["panel", "user", "assistant"]


def test_consecutive_fold_backs_collapse_until_a_turn_lands(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    server, sent = _server(tmp_path)
    assert server.panel_fold_back("git://") is True
    assert server.panel_fold_back("git://") is False   # same panel, no turn between
    assert server.panel_fold_back("lint://") is True   # a different panel is a new row
    server._begin_talk_turn("hm")
    server._finish_talk_turn("ok")
    assert server.panel_fold_back("lint://") is True   # a turn landed → new row
    roles = [t["role"] for t in server.stream_turns()]
    assert roles == ["panel", "panel", "user", "assistant", "panel"]
    assert sum(1 for e in sent if e.get("type") == "panel_return") == 3


def test_replayed_tape_re_renders_the_row(tmp_path):
    """source: shape"""
    first, _ = _server(tmp_path)
    first.panel_fold_back("git://")
    first._begin_talk_turn("q")
    first._finish_talk_turn("a")
    # persist the talk turn the way the face does for the hole tape
    write_turn(tmp_path / ".xlii" / "turns", "q", "a")
    fresh, _ = _server(tmp_path)          # a new process: empty in-memory tape
    rows = fresh.stream_turns()
    assert rows[0]["role"] == "panel" and rows[0]["address"] == "git://"
    assert [r["role"] for r in rows] == ["panel", "user", "assistant"]


def test_empty_address_writes_nothing(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    server, sent = _server(tmp_path)
    assert server.panel_fold_back("") is False
    assert server.stream_turns() == [] and not [e for e in sent if e.get("type") == "panel_return"]


# --- the deck triggers: ask-while-open and collapse; open writes nothing --------


def _armed(tmp_path, posture="chat"):
    deck, server, _state = _deck(tmp_path)
    server.posture = posture
    server.folds: list[str] = []
    server.panel_fold_back = lambda address: server.folds.append(address) or True
    return deck, server


def test_open_and_back_writes_nothing_ask_while_open_writes_one(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    deck, server = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "git", "b"
    assert server.folds == []                      # opening never folds
    deck.note_submitted_command("what changed?")   # bare talk in chat posture = ask
    assert server.folds == ["git://"]


def test_commands_do_not_fold_and_questions_do_in_code_posture(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    deck, server = _armed(tmp_path, posture="code")
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "git", "b"
    deck.note_submitted_command("/panel roster")
    deck.note_submitted_command("!ls")
    deck.note_submitted_command("?> explain")
    deck.note_submitted_command("ls -la")          # bare text in code posture = shell
    assert server.folds == []
    deck.note_submitted_command("?why is this red")
    assert server.folds == ["git://"]


def test_hub_and_stream_are_not_panels(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    deck, server = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "home", "b"
    deck.note_submitted_command("hello")
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "stream:abc", "b"
    deck.note_submitted_command("hello")
    assert server.folds == []


def test_collapse_folds_back(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    deck, server = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "git", "b"
    deck.close_slot("b")
    assert server.folds == ["git://"]
    deck._slot_a, deck._slot_b = "stream", "stream:abc"
    deck.close_slot("b")                            # a peek tape is not a panel
    assert server.folds == ["git://"]


def test_ask_folds_the_other_slot_when_focus_is_on_the_stream(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    deck, server = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "explorer", "a"
    deck.note_submitted_command("where is the config?")
    assert len(server.folds) == 1 and server.folds[0].startswith("file://")


def test_panel_address_prefers_the_hub_target(tmp_path):
    """source: shape"""
    deck, _server = _armed(tmp_path)
    assert deck._panel_address("git") == "git://"
    assert deck._panel_address("nosuchpane") == "nosuchpane://"


def test_fold_back_is_quiet_on_a_server_without_the_seam(tmp_path):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    deck, server, _ = _deck(tmp_path)
    server.posture = "chat"
    deck._slot_a, deck._slot_b, deck._slot_focus = "stream", "git", "b"
    deck.note_submitted_command("hello")            # _FakeServer has no panel_fold_back
    deck.close_slot("b")


# --- the two renderers ------------------------------------------------------------


def test_tui_transcript_renders_the_row_and_reopens_the_panel(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md H1 (the fold-back row)"""
    from xlii import active_session
    from xlii.panes import RETARGET_SLOT
    from xlii.panes.transcript import TranscriptPane

    turns = tmp_path / ".xlii" / "turns"
    write_turn(turns, "q", "a")
    write_panel_return(turns, "git://")
    monkeypatch.chdir(tmp_path)  # conv://. is the cwd project's tape
    state = SimpleNamespace(project=SimpleNamespace(project_root=tmp_path, name="proj", xli_dir=tmp_path / ".xlii"))
    prev = active_session.set_active_session(state)
    try:
        pane = TranscriptPane()
        pane.mount("conv://.")
        rows = pane.render().rows
        panel_rows = [r for r in rows if r.text.startswith("↩ ")]
        assert len(panel_rows) == 1 and panel_rows[0].text != "↩ git://"
        pane.mount("conv://.", select=panel_rows[0].address)
        acts = pane.actions()
        assert [a.name for a in acts] == ["open"]
        assert acts[0].outcome.kind == RETARGET_SLOT and acts[0].outcome.address == "git://"
    finally:
        active_session.set_active_session(prev)


def test_face_transcript_replays_and_renders_the_button():
    """source: shape"""
    js = (ASSETS / "js" / "transcript.js").read_text()
    assert 'role === "panel"' in js and '"panel_return"' in js
    assert "_on_panel_return(ev)" in js and "panel-return" in js
    assert '{ type: "open_pane", pane: btn.dataset.pane }' in js
    css = (ASSETS / "css" / "face.css").read_text()
    assert ".panel-return" in css
