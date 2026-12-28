"""The reply chip names its speaker. Every talk turn lands on one tape, so a
/chat persona switch (or a seat room, or a front-door handoff) must leave a
trace on the reply itself — "chat" alone can't tell mojo from sarah."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_serve_face import _fake_state
from xlii.handoff import front_door_seat, mark_turn
from xlii.status import turn_record


def test_turn_record_names_the_chat_persona(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.status.frame_mode", lambda s: ("chat", "magenta"))
    state = SimpleNamespace(persona=SimpleNamespace(name="sarah"), active_role=None)
    assert turn_record(state) == ("chat", "magenta", "sarah")


def test_turn_record_keeps_equipped_role_in_code(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.status.frame_mode", lambda s: ("code", "green"))
    state = SimpleNamespace(persona=SimpleNamespace(name="sarah"), active_role="rev")
    assert turn_record(state) == ("code", "green", "role:rev")


def test_turn_record_code_without_role_stays_silent(monkeypatch):
    """source: invariant turn record code without role stays silent"""
    monkeypatch.setattr("xlii.status.frame_mode", lambda s: ("code", "green"))
    state = SimpleNamespace(persona=SimpleNamespace(name="sarah"), active_role=None)
    assert turn_record(state)[2] == ""


def test_front_door_seat_reads_the_handoff_mark():
    """source: shape"""
    holder = SimpleNamespace()
    assert front_door_seat(holder) == ""
    mark_turn(holder, "_reflex_last", "handoff:howie")
    assert front_door_seat(holder) == "howie"
    mark_turn(holder, "_reflex_last", "mojo")
    assert front_door_seat(holder) == ""


def test_talk_tape_rows_carry_the_speaker(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (the reply chip names its speaker)"""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.view_posture = "phone"
    server._begin_talk_turn("hi")
    server._finish_talk_turn("hello", "sarah")
    server._begin_talk_turn("again")
    server._finish_talk_turn("plain")
    turns = server.stream_turns()
    assert turns[1] == {"role": "assistant", "text": "hello", "who": "sarah"}
    assert "who" not in turns[3]
