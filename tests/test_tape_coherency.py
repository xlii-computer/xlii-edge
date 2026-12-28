"""Tape coherency (2026-09-20): the face shows the hole you're IN, not others.

Each project ("hole") owns its talk tape at <project>/.xlii/turns. Switching to a
hole loads THAT hole's tape — never another hole's, never the shared mojo store.
The persona memory store stays a separate, cross-project search concern. seed,
persist, and reset all resolve the tape via one source of truth: hole_tape_dir."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.project_paths import hole_tape_dir


def _proj(name, root):
    return SimpleNamespace(name=name, project_root=str(root))


def test_hole_tape_dir_is_per_project():
    """source: shape"""
    a = hole_tape_dir(_proj("mcTesty", "/p/mcTesty"))
    b = hole_tape_dir(_proj("otherproj", "/p/otherproj"))
    assert str(a).endswith("mcTesty/.xlii/turns")
    assert str(b).endswith("otherproj/.xlii/turns")
    assert a != b  # holes never share a tape


def test_persona_island_uses_persona_store_not_hole():
    # chat/<name> island → None (caller falls back to the persona's own turns_dir)
    """source: shape"""
    assert hole_tape_dir(_proj("chat/sample_persona", "/home/.xlii/chat/sample_persona")) is None


def test_home_desk_is_not_a_hole():
    """source: shape"""
    assert hole_tape_dir(_proj("scratch/home", "/home/.xlii/scratch/home")) is None
    assert hole_tape_dir(None) is None


def test_seed_persist_reset_agree_on_the_tape_dir(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (tape coherency: the face shows the hole you are in)
    The three paths that touch the tape must resolve the SAME dir for a hole,
    or the view, what's written, and what /reset clears would diverge."""
    from xlii.serve_face.streams_mixin import FaceStreamsMixin
    from xlii.repl_cmds.session import _live_turns_dir

    project = _proj("mcTesty", tmp_path / "mcTesty")

    # seed
    f = FaceStreamsMixin.__new__(FaceStreamsMixin)
    f.state = SimpleNamespace(project=project)
    seed_dir = f._talk_seed_turns_dir()

    # reset
    reset_dir = _live_turns_dir(SimpleNamespace(project=project, persona=None, profile=None))

    # canonical
    canon = hole_tape_dir(project)

    assert str(seed_dir) == str(canon)
    assert str(reset_dir) == str(canon)


def test_persist_writes_the_turn_into_the_hole(tmp_path):
    """source: shape
    A talk turn made in a hole lands in THAT hole's tape (so next visit is
    coherent) — the persist side matches the seed side."""
    from xlii.cmds.sessions.ask import _persist_desk_turn
    from xlii.transcript import count_turns

    project = _proj("mcTesty", tmp_path / "mcTesty")
    tape = hole_tape_dir(project)
    _persist_desk_turn(project, "what does maze.py do?", "it builds the grid")
    assert count_turns(tape) == 1


def test_persist_skips_persona_island_and_home(tmp_path):
    """source: shape
    No double-write on a persona island, no tape on the unbound home desk."""
    from xlii.cmds.sessions.ask import _persist_desk_turn
    # island → hole_tape_dir None → no write, no crash
    _persist_desk_turn(_proj("chat/sample_persona", tmp_path / "sample_persona"), "hi", "hey")
    _persist_desk_turn(_proj("scratch/home", tmp_path / "home"), "hi", "hey")
    _persist_desk_turn(None, "hi", "hey")
    # (nothing to assert beyond "did not raise / did not write a stray tape")


def test_switch_reply_sticks_to_arrival_tape(tmp_path):
    """source: shape
    The 'sticky note' fix: when a talk turn switched projects mid-flight, the
    switch reply belongs on the ARRIVAL tape (where the face now reseeds from),
    not the departure tape. _persist_desk_turn prefers the agent's LIVE desk
    (post-switch lab_project) over the pre-turn desk_project."""
    from types import SimpleNamespace

    from xlii.cmds.sessions.ask import _persist_desk_turn
    from xlii.transcript import count_turns

    departure = _proj("oldproj", tmp_path / "oldproj")
    arrival = _proj("mcTesty", tmp_path / "mcTesty")
    agent = SimpleNamespace(lab_project=arrival)  # switched mid-turn

    _persist_desk_turn(departure, "go to mcTesty",
                       "Switched — what do you want to do?", agent=agent)

    assert count_turns(hole_tape_dir(arrival)) == 1   # note stuck on arrival
    assert count_turns(hole_tape_dir(departure)) == 0  # not on the one we left


def test_deferred_land_sticks_switch_reply_on_arrival(tmp_path, monkeypatch):
    """source: shape
    Production Face path: land is deferred while _agent_running, so persist
    runs on the departure desk. After the land applies, the switch reply must
    land on the ARRIVAL hole tape and live stream — not vanish with the splice."""
    import xlii.repl_cmds.switch as switch_mod
    from xlii.serve_face import FaceServer
    from xlii.transcript import count_turns

    old_root = tmp_path / "oldproj"
    new_root = tmp_path / "mcTesty"
    old_root.mkdir()
    new_root.mkdir()
    old_p = _proj("oldproj", old_root)
    new_p = _proj("mcTesty", new_root)
    new_p.xli_dir = new_root / ".xlii"

    state = SimpleNamespace(
        project=old_p,
        scratch=False,
        no_sync=True,
        console=SimpleNamespace(),
        cfg=SimpleNamespace(),
        persona=None,
        as_context_dict=lambda: {"state": state},
    )

    def fake_switch(ctx, project, **_k):
        ctx["state"].project = project
        return True

    monkeypatch.setattr(switch_mod, "switch_to_code_project", fake_switch)
    monkeypatch.setattr(FaceServer, "_seed_talk_from_disk", lambda self: [])

    server = FaceServer(boot=SimpleNamespace(state=state))
    server.posture = "chat"
    server.view_posture = "phone"

    def do_join(name):
        if name == "mcTesty":
            switch_mod.switch_to_code_project(state.as_context_dict(), new_p)
            return server._land_folder(new_p, announce="switched")
        return False

    server.join_project = do_join  # type: ignore

    server._agent_running.set()
    server._emit_door({"action": "land:mcTesty"})
    assert server._pending_door_land == "mcTesty"
    server._deferred_land_sticky_reply = "Switched — what do you want to do?"
    server._agent_running.clear()
    server._flush_deferred_land_and_stick_reply(True)

    tape = hole_tape_dir(new_p)
    assert tape is not None
    assert count_turns(tape) == 1
    assert any(
        "Switched" in (t.get("text") or "")
        for t in server.stream_turns()
    )


def test_no_switch_persists_to_current_hole(tmp_path):
    """source: shape
    No switch: the reply persists to the hole you're in (agent desk == the
    same project). No regression from the arrival-preference logic."""
    from types import SimpleNamespace

    from xlii.cmds.sessions.ask import _persist_desk_turn
    from xlii.transcript import count_turns

    here = _proj("mcTesty", tmp_path / "mcTesty")
    agent = SimpleNamespace(lab_project=here)
    _persist_desk_turn(here, "what next?", "here is the plan", agent=agent)
    assert count_turns(hole_tape_dir(here)) == 1
