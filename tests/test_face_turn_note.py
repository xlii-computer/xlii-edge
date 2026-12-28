"""The harness note on the face (action_claims): "no card ran this turn —
nothing was done" lands as its own row after the seat's reply, replays from
the talk tape and the lab tape, and the harness's re-ask never shows as the
owner's words."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_seat_action_honesty import (
    _Brain,
    _face,
    _install_brain,
    _owner_desk_after_the_switches,
)
from xlii.action_claims import HISTORY_TAIL, REPROMPT_NOTE, UNBACKED_LINE, seed_record, strip_seed_marks


def test_the_face_lands_the_note_after_the_reply_and_in_dj_record(tmp_path, monkeypatch):
    """source: live 2026-10-14 dj "Stopped." ×3 with no tool call (ledger out 2)
    The face talk turn in dj's room: assistant_answer, then a meta_message of
    kind turn_note; the talk tape holds a note row; dj's turn file holds the
    ## harness section; the re-ask never lands on the tape as the owner's."""
    state = _owner_desk_after_the_switches(tmp_path, monkeypatch, "claude")
    _install_brain(monkeypatch, _Brain(("Stopped.", None), ("Stopped.", None)))
    server, sent = _face(state, monkeypatch)
    server._run_chat_input("stop the music for a min")
    kinds = [(e.get("type"), e.get("kind")) for e in sent]
    answer = kinds.index(("assistant_answer", None))
    note = kinds.index(("meta_message", "turn_note"))
    assert note > answer
    assert sent[note]["text"] == UNBACKED_LINE and sent[note]["level"] == "warn"
    assert list(server._talk_tape)[-1] == {"role": "note", "text": UNBACKED_LINE}
    assert not [r for r in server._talk_tape if r.get("text") == REPROMPT_NOTE]
    from xlii.persona import Persona

    newest = sorted(Persona("dj").turns_dir.glob("*.md"))[-1].read_text()
    assert f"- {UNBACKED_LINE}" in newest and "## user\nstop the music for a min\n" in newest


def test_transcript_js_replays_a_note_row_as_its_meta_row():
    """source: shape"""
    from pathlib import Path

    import xlii

    js = (Path(xlii.__file__).parent / "face_assets/js/transcript.js").read_text()
    assert 'role === "note"' in js
    assert 'this.handle({ type: "meta_message", text, level: "warn", kind: "turn_note" });' in js
    assert "if (ev.kind) el.dataset.kind = ev.kind;" in js


def test_the_lab_tape_never_shows_the_reask_as_the_owner(tmp_path, monkeypatch):
    """source: invariant the harness re-ask is never shown on a tape as the owner's words"""
    from xlii.action_claims import HISTORY_TAIL, reprompt_message
    from xlii.serve_face.server import FaceServer

    agent = SimpleNamespace(history=[{"role": "system", "content": "S"},
                                     {"role": "user", "content": "stop"},
                                     {"role": "assistant", "content": "Stopped."}])
    note = reprompt_message()
    note.outcome = "unbacked"
    agent.history += [note, {"role": "assistant", "content": "Stopped."}]
    server = FaceServer(boot=SimpleNamespace(state=SimpleNamespace(agent=agent)))
    rows = [{"role": "user", "text": "stop"}, {"role": "assistant", "text": "Stopped."},
            {"role": "note", "text": UNBACKED_LINE}]
    assert server._code_agent_turns() == rows                       # mid-turn
    agent.history = [{"role": "system", "content": "S"}, {"role": "user", "content": "stop"},
                     {"role": "assistant", "content": f"Stopped.\n\n{HISTORY_TAIL}"}]
    assert server._code_agent_turns() == rows                       # settled


def test_an_empty_reask_answer_leaves_the_first_claim_as_the_reply(tmp_path, monkeypatch):
    """source: invariant the reply that stands is the one judged; an empty re-ask answer leaves the claim standing, unbacked"""
    from tests.test_seat_action_honesty import _dj_room_agent
    from xlii.action_claims import harness_lines
    from xlii.turn_store import final_reply_from_history

    agent = _dj_room_agent(tmp_path, monkeypatch)
    _install_brain(monkeypatch, _Brain(("Stopped.", None), ("", None)))
    agent.run_turn("stop the music")
    assert final_reply_from_history(agent.history) == "Stopped."
    assert harness_lines(agent.history)[-1] == UNBACKED_LINE


def test_the_face_drops_the_streamed_claim_before_the_reask_streams(tmp_path, monkeypatch):
    """source: invariant the claim the re-ask answers leaves the glass before the re-ask's answer streams"""
    state = _owner_desk_after_the_switches(tmp_path, monkeypatch, "xai")
    _install_brain(monkeypatch, _Brain(("Stopped.", None), ("I did not stop it.", None)))
    server, sent = _face(state, monkeypatch)
    server._run_chat_input("stop the music")
    types = [e.get("type") for e in sent]
    assert "stream_break" in types and types.index("stream_break") < types.index("assistant_answer")
    answer = next(e for e in sent if e.get("type") == "assistant_answer")
    assert answer["markdown"] == "I did not stop it."
    assert not [e for e in sent if e.get("kind") == "turn_note"]
    from pathlib import Path

    import xlii

    js = (Path(xlii.__file__).parent / "face_assets/js/transcript.js").read_text()
    assert "_on_stream_break(_ev) {\n    this._settleStream(false);" in js


def test_a_cleared_glass_hides_the_cleared_turns_note_only(tmp_path):
    """source: invariant a glass clear after a harness note hides that turn's note and shows every later one"""
    from xlii.face_glass_clear import filter_turns_after_clear, write_mark_from_turns

    (tmp_path / ".xlii").mkdir()
    proj = SimpleNamespace(xli_dir=tmp_path / ".xlii", project_root=tmp_path)
    before = [{"role": "user", "text": "stop"}, {"role": "assistant", "text": "Stopped."},
              {"role": "note", "text": UNBACKED_LINE}]
    write_mark_from_turns(proj, before)
    later = [{"role": "user", "text": "play bullet proof"}, {"role": "assistant", "text": "Playing it."},
             {"role": "note", "text": UNBACKED_LINE},
             {"role": "user", "text": "louder"}, {"role": "assistant", "text": "Turned it up."}]
    assert filter_turns_after_clear(before + later, proj) == later


def test_a_marked_turn_keeps_its_harness_and_tools(tmp_path):
    """source: invariant marking a turn, and recalling it by its mark, keeps its ## harness and ## tools"""
    from xlii.transcript import get_marked_span, get_marked_turn, mark_last_turn, write_turn

    write_turn(tmp_path, "stop", "Stopped.", harness=["asked again once", UNBACKED_LINE],
               tools=["plugin_call mpv stop → ok"])
    assert mark_last_turn(tmp_path, "keep", 2) and mark_last_turn(tmp_path, "keep", 3)
    t = get_marked_turn(tmp_path, "keep")
    assert t.harness == ["asked again once", UNBACKED_LINE] and t.tools == ["plugin_call mpv stop → ok"]
    (span,) = get_marked_span(tmp_path, "keep")
    assert span.tools == t.tools and span.harness == t.harness


def test_a_reload_replays_the_note_row_from_the_turn_record(tmp_path):
    """source: invariant the harness note replays from the turn record under its reply"""
    from xlii.serve_face.server import FaceServer
    from xlii.transcript import write_turn

    write_turn(tmp_path, "stop", "Stopped.", harness=["asked again once", UNBACKED_LINE])
    write_turn(tmp_path, "what's on", "Bullet Proof.")
    server = FaceServer(boot=SimpleNamespace(state=SimpleNamespace(agent=None, project=None, cfg=None)))
    server._talk_seed_turns_dir = lambda: tmp_path
    rows = server._seed_talk_from_disk()
    assert rows == [{"role": "user", "text": "stop"}, {"role": "assistant", "text": "Stopped."},
                    {"role": "note", "text": UNBACKED_LINE},
                    {"role": "user", "text": "what's on"}, {"role": "assistant", "text": "Bullet Proof."}]


def test_the_lab_tape_shows_a_reseeded_turn_as_it_was_said():
    """source: invariant the owner's tape never shows the seeded [ran: …] or [harness: …] marks"""
    assert strip_seed_marks("[ran: plugin_call mpv stop → ok]\nStopped.") == "Stopped."
    assert strip_seed_marks(f"Stopped.\n\n{HISTORY_TAIL}") == "Stopped."
    assert strip_seed_marks(f"skip\n\n{seed_record(['plugin_call mpv skip → ok'])}") == "skip"
    assert strip_seed_marks("Plain [ran: inline] words.") == "Plain [ran: inline] words."
    from types import SimpleNamespace

    from xlii.serve_face.server import FaceServer

    agent = SimpleNamespace(history=[{"role": "user", "content": f"skip\n\n{seed_record(['plugin_call mpv skip → ok'])}"},
                                     {"role": "assistant", "content": f"Skipped.\n\n{HISTORY_TAIL}"}])
    server = FaceServer(boot=SimpleNamespace(state=SimpleNamespace(agent=agent)))
    assert server._code_agent_turns() == [{"role": "user", "text": "skip"},
                                          {"role": "assistant", "text": "Skipped."},
                                          {"role": "note", "text": UNBACKED_LINE}]
