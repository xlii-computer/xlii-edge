"""Face Config → on exit (owner, 2026-09-29): "mojo forget on exit" and
"clear tape on exit" — convenience for the final debugging passes. Both off by
default. Forget is /forget for the desk's MOJO (never the seat that happened to
be chatting); clear is /cls (the tape starts empty; talk files stay)."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_serve_face import _fake_state


def _server(tmp_path, **flags):
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    state.cfg = SimpleNamespace(face_forget_mojo_on_exit=False, face_clear_tape_on_exit=False,
                                save=lambda: None, **flags)
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = lambda obj: None
    return server


def _seed(persona_name, n):
    from xlii.cmds.sessions.resolve import _lookup_persona, ensure_default_persona
    from xlii.persona import Persona

    p = ensure_default_persona() if persona_name == "mojo" else (_lookup_persona(persona_name) or Persona(persona_name))
    p.turns_dir.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (p.turns_dir / f"20260929T00000{i}Z-000{i}.md").write_text(f"# turn\n\n## user\nhi {i}\n")
    return p


def test_both_off_by_default_does_nothing(tmp_path):
    """source: shape"""
    from xlii.config import GlobalConfig

    cfg = GlobalConfig()
    assert cfg.face_forget_mojo_on_exit is False and cfg.face_clear_tape_on_exit is False
    mojo = _seed("mojo", 2)
    assert _server(tmp_path).run_exit_housekeeping() == []
    assert len(list(mojo.turns_dir.glob("*.md"))) == 2


def test_forget_wipes_the_desks_mojo_and_nothing_else(tmp_path):
    """source: shape"""
    from xlii.transcript import count_turns

    mojo = _seed("mojo", 3)
    scribe = _seed("scribe", 2)
    server = _server(tmp_path)
    server.state.cfg.face_forget_mojo_on_exit = True
    assert server.run_exit_housekeeping() == ["forgot mojo (3 turns)"]
    assert count_turns(mojo.turns_dir) == 0
    assert count_turns(scribe.turns_dir) == 2          # another seat's talk is untouched


def test_clear_writes_the_tape_mark_and_keeps_talk_files(tmp_path, monkeypatch):
    """source: shape"""
    server = _server(tmp_path)
    server.state.cfg.face_clear_tape_on_exit = True
    marks: list = []
    monkeypatch.setattr("xlii.face_glass_clear.write_mark_from_turns",
                        lambda project, turns: marks.append((project, list(turns))))
    assert server.run_exit_housekeeping() == ["cleared tape"]
    assert len(marks) == 1


def test_forget_runs_before_clear(tmp_path, monkeypatch):
    """source: shape"""
    _seed("mojo", 1)
    server = _server(tmp_path)
    server.state.cfg.face_forget_mojo_on_exit = True
    server.state.cfg.face_clear_tape_on_exit = True
    monkeypatch.setattr("xlii.face_glass_clear.write_mark_from_turns", lambda project, turns: None)
    assert server.run_exit_housekeeping() == ["forgot mojo (1 turns)", "cleared tape"]


def test_config_rows_toggle_the_two_options(tmp_path):
    """source: shape"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(face_forget_mojo_on_exit=False, face_clear_tape_on_exit=False, saves=0)
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r for r in pane.render().rows if r.kind == "leaf"}
        # the face shows only the text before the first " · " as the label
        assert rows["exitforget"].text.split(" · ")[0] == "forget mojo on exit"
        assert rows["exitclear"].text.split(" · ")[0] == "clear tape on exit"
        leaves = [r.address for r in pane.render().rows if r.kind == "leaf"]
        pane.select_index(next(i for i, a in enumerate(leaves) if a.endswith("/exitclear")))
        assert pane.apply_selection() is True
        assert cfg.face_clear_tape_on_exit is True and cfg.face_forget_mojo_on_exit is False
        assert pane._choices_for("cycle:exitforget") == ((("off", "off"), ("on", "on")), "off")
    finally:
        active_session.set_active_session(prev)


def test_the_face_shutdown_runs_it():
    """source: shape"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "xlii" / "serve_face" / "http.py").read_text()
    assert 'getattr(server, "run_exit_housekeeping", None)' in src


def test_the_graceful_end_runs_it_once(tmp_path, monkeypatch):
    """source: invariant the graceful end runs it once
    Exit AND a closed window both go through _request_session_end; the
    stdin-close path then os._exit(0)s, never reaching serve's finally — so the
    graceful end is where it must run. Once per sitting."""
    from xlii.transcript import count_turns

    mojo = _seed("mojo", 2)
    server = _server(tmp_path)
    server.state.cfg.face_forget_mojo_on_exit = True
    monkeypatch.setattr("xlii.exit_sequence.run_graceful_exit", lambda *a, **k: None)
    monkeypatch.setattr("xlii.exit_sequence.end_code_session", lambda *a, **k: None)
    server._request_session_end(reason="stdin")
    assert count_turns(mojo.turns_dir) == 0
    _seed("mojo", 1)
    assert server.run_exit_housekeeping() == []           # serve's finally: already done
    assert count_turns(mojo.turns_dir) == 1
