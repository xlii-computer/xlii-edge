"""Face [M] /forget and /reset — persona vs desk boundaries and honest feedback."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

import xlii.persona as persona_mod
from tests.helpers import FakeConsole
from tests.test_rail import _bare_agent
from xlii.commands import dispatch_repl_command
from xlii.repl import REPLState
from xlii.repl_cmds import register_all
from xlii.serve_face import FaceServer
from xlii.transcript import count_turns

DEFAULT_PERSONA_ID = persona_mod.DEFAULT_PERSONA_ID
Persona = persona_mod.Persona
ensure_default_persona = persona_mod.ensure_default_persona

register_all()


@pytest.fixture()
def personas(tmp_path, monkeypatch):
    monkeypatch.setattr(persona_mod, "PERSONAS_DIR", tmp_path / "personas")
    monkeypatch.setattr(persona_mod, "CHAT_STATE_DIR", tmp_path / "chat")
    return tmp_path


def _face_like_state(tmp_path, *, personas_root=None):
    """Code-session shape: persona unset, project xlii/turns for desk talk."""
    agent = _bare_agent()
    agent.history = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "code ask"},
        {"role": "assistant", "content": "code reply"},
    ]
    xli = tmp_path / "proj" / ".xlii"
    xli.mkdir(parents=True)
    project = SimpleNamespace(
        project_root=tmp_path / "proj",
        name="lab",
        local_only=True,
        xli_dir=xli,
        bound_persona=None,
    )
    buf = io.StringIO()
    st = REPLState(
        console=Console(file=buf, force_terminal=False, color_system=None),
        agent=agent,
        project=project,
        cfg=SimpleNamespace(fallback_persona=None),
        pool=[],
        persona=None,
        command_scope="chat",
    )
    st.as_context_dict = lambda: {
        "console": st.console,
        "agent": st.agent,
        "project": st.project,
        "cfg": st.cfg,
        "pool": st.pool,
        "state": st,
        "persona": st.persona,
        "command_scope": st.command_scope,
        "yolo": False,
    }
    return st, buf, personas_root


def _write_turn(turns_dir, name: str, *, user: str = "hi", assistant: str = "hey") -> None:
    turns_dir.mkdir(parents=True, exist_ok=True)
    stem = name.removesuffix(".md")
    (turns_dir / name).write_text(
        f"# turn — {stem}\n\n## user\n{user}\n\n## assistant\n{assistant}\n"
    )


def test_forget_silent_noop_when_persona_none_is_fixed(personas, monkeypatch):
    """source: shape
    Face-like state (persona=None) must resolve Mojo and wipe persona turns."""
    ensure_default_persona()
    mojo_turns = Persona(DEFAULT_PERSONA_ID).turns_dir
    _write_turn(mojo_turns, "20260101T000000-1.md")
    assert count_turns(mojo_turns) == 1

    st, buf, _ = _face_like_state(personas)
    monkeypatch.setattr("xlii.repl_cmds.chat.confirm", lambda _p: True)

    dispatch_repl_command("/forget", st.as_context_dict())

    out = buf.getvalue().lower()
    assert "couldn't resolve" not in out
    assert "removed 1 turn" in out or "removed 1 turn(s)" in out
    assert DEFAULT_PERSONA_ID in out or "mojo" in out
    assert count_turns(mojo_turns) == 0
    # Desk/code agent history is /reset's job, not /forget.
    assert len(st.agent.history) == 3


def test_forget_reports_nothing_to_forget(personas, monkeypatch):
    """source: shape"""
    ensure_default_persona()
    st, buf, _ = _face_like_state(personas)
    monkeypatch.setattr("xlii.repl_cmds.chat.confirm", lambda _p: True)

    dispatch_repl_command("/forget", st.as_context_dict())

    out = buf.getvalue().lower()
    assert "nothing to forget" in out
    assert DEFAULT_PERSONA_ID in out or "mojo" in out


def test_forget_reports_aborted(personas, monkeypatch):
    """source: shape"""
    ensure_default_persona()
    mojo_turns = Persona(DEFAULT_PERSONA_ID).turns_dir
    _write_turn(mojo_turns, "20260101T000000-1.md")

    st, buf, _ = _face_like_state(personas)
    monkeypatch.setattr("xlii.repl_cmds.chat.confirm", lambda _p: False)

    dispatch_repl_command("/forget", st.as_context_dict())

    assert "aborted" in buf.getvalue().lower()
    assert count_turns(mojo_turns) == 1


def test_reset_clears_desk_turns_not_persona_turns(personas, monkeypatch):
    """source: shape"""
    ensure_default_persona()
    mojo_turns = Persona(DEFAULT_PERSONA_ID).turns_dir
    _write_turn(mojo_turns, "mojo-1.md")

    st, buf, _ = _face_like_state(personas)
    desk_turns = st.project.xli_dir / "turns"
    _write_turn(desk_turns, "desk-1.md")

    dispatch_repl_command("/reset", st.as_context_dict())

    out = buf.getvalue().lower()
    assert "forgot desk/code talk" in out
    assert "mojo mouth left alone" in out
    assert count_turns(desk_turns) == 0
    assert count_turns(mojo_turns) == 1
    assert st.agent.history == st.agent.history[:1]


def test_reset_message_non_empty_without_disk_turns(personas):
    """source: shape"""
    ensure_default_persona()
    st, buf, _ = _face_like_state(personas)

    dispatch_repl_command("/reset", st.as_context_dict())

    out = buf.getvalue().lower()
    assert "forgot desk/code talk" in out
    assert "mojo mouth left alone" in out
    assert "forgot this chat" not in out


def test_face_forget_clears_talk_tape(personas, monkeypatch):
    """source: shape"""
    ensure_default_persona()
    mojo_turns = Persona(DEFAULT_PERSONA_ID).turns_dir
    _write_turn(mojo_turns, "20260101T000000-1.md")

    st, _, _ = _face_like_state(personas)
    st.console = FakeConsole()
    st.as_context_dict = lambda: {
        "console": st.console,
        "agent": st.agent,
        "project": st.project,
        "cfg": st.cfg,
        "pool": st.pool,
        "state": st,
        "persona": st.persona,
        "command_scope": st.command_scope,
        "yolo": False,
    }
    monkeypatch.setattr("xlii.repl_cmds.chat.confirm", lambda _p: True)

    server = FaceServer(boot=SimpleNamespace(state=st))
    server.view_posture = "phone"
    server._begin_talk_turn("on glass")
    server._finish_talk_turn("still there")
    assert server.stream_turns()

    dispatch_repl_command("/forget", st.as_context_dict())

    assert not list(server._talk_tape)
    assert server._talk_in_flight is None
    assert not any(t.get("text") == "on glass" for t in server.stream_turns())
    assert not any(t.get("text") == "still there" for t in server.stream_turns())
    assert count_turns(mojo_turns) == 0
    assert any("removed" in line.lower() for line in st.console.lines)


def test_forget_clears_glass_clear_mark(personas, monkeypatch):
    """source: shape
    Stale clear cursor must not hide new talk after /forget."""
    from xlii.face_glass_clear import mark_path

    ensure_default_persona()
    mojo_turns = Persona(DEFAULT_PERSONA_ID).turns_dir
    _write_turn(mojo_turns, "20260101T000000-1.md", user="hello", assistant="world")

    st, _, _ = _face_like_state(personas)
    monkeypatch.setattr("xlii.repl_cmds.chat.confirm", lambda _p: True)

    server = FaceServer(boot=SimpleNamespace(state=st))
    server.view_posture = "phone"
    server._begin_talk_turn("hello")
    server._finish_talk_turn("world")
    server._on_clear_screen()
    assert mark_path(st.project).is_file()

    dispatch_repl_command("/forget", st.as_context_dict())

    assert not mark_path(st.project).exists()
    server._begin_talk_turn("hello")
    server._finish_talk_turn("world")
    turns = server.stream_turns()
    assert any(t.get("text") == "hello" for t in turns)
    assert any(t.get("text") == "world" for t in turns)


def test_face_reset_clears_the_hole_tape_and_does_not_bleed_mojo(personas):
    """source: shape
    Tape coherency (2026-09-20 refactor): the face shows THIS hole's own tape,
    not the global mojo store. /reset in a project clears the hole's tape and the
    display does NOT reseed from the mojo store — you forgot this hole's talk, and
    another hole's (or the trunk's) turns must not bleed in. Mojo's memory store
    is left alone (search_project still recalls it on demand)."""
    ensure_default_persona()
    mojo_turns = Persona(DEFAULT_PERSONA_ID).turns_dir
    _write_turn(mojo_turns, "mojo-persisted.md")  # trunk memory — must survive

    st, _, _ = _face_like_state(personas)
    desk_turns = st.project.xli_dir / "turns"
    _write_turn(desk_turns, "desk-only.md", user="hole talk")

    server = FaceServer(boot=SimpleNamespace(state=st))
    server.view_posture = "phone"
    server._begin_talk_turn("stale ram")
    server._finish_talk_turn("gone on reset")
    server._begin_talk_turn("code merged")
    st.agent.history.append({"role": "user", "content": "code merged"})
    st.agent.history.append({"role": "assistant", "content": "lab reply"})

    dispatch_repl_command("/reset", st.as_context_dict())

    # The hole's tape is wiped; Mojo's memory store is untouched.
    assert count_turns(desk_turns) == 0
    assert count_turns(mojo_turns) == 1
    turns = server.stream_turns()
    # New model: no mojo bleed-in ("hi" is the mojo store's turn), and the wiped
    # RAM/hole turns are gone.
    assert not any(t.get("text") == "hi" for t in turns)
    assert not any(t.get("text") == "hole talk" for t in turns)
    assert not any(t.get("text") == "stale ram" for t in turns)
    assert not any(t.get("text") == "code merged" for t in turns)
