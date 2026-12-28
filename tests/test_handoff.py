"""The handoff + front door (2026-09-23): a system agent answers inline with
its lens preloaded, may hand the question back, and Mojo takes everything
else. Fake oneshot — no model."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.handoff import (
    face_front_door,
    front_door_run_turn,
    run_handoff,
    t_hand_back,
)
from xlii.reflex import Reflex


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    from xlii.stock_seats import ensure_core_seats

    ensure_core_seats()
    return cfg_dir


HOWIE = Reflex(lane="howto", seat="howie", why="ssh")


def _oneshot(answer="use /remote add", *, hand_back=None, door=None, seen=None):
    def fn(persona, prompt, *, on_agent, **kw):
        sess = SimpleNamespace()
        agent = SimpleNamespace(session=sess)
        on_agent(agent)
        if seen is not None:
            seen.update(prompt=prompt, session=sess, agent=agent, persona=persona.name)
        if door:
            sess.emit_door(door)
        if hand_back:
            t_hand_back(SimpleNamespace(emit_door=sess.emit_door), {"reason": hand_back})
            return "not mine"
        return answer
    return fn


def test_handoff_runs_the_seat_with_its_lens_preloaded(cfg_env):
    """source: shape"""
    seen: dict = {}
    res = run_handoff(HOWIE, "how do I ssh into a project", cfg=None, console=None,
                      oneshot=_oneshot(seen=seen))
    assert res.answered and res.text == "use /remote add"
    assert seen["persona"] == "howie"
    assert seen["prompt"].startswith("Mojo is handing this to you (howie)")
    assert seen["session"].reflex_handoff is True        # hand_back advertised
    assert seen["session"].seat_selfdesk is True         # howie's own binding


def test_hand_back_falls_through_with_the_reason(cfg_env):
    """source: shape"""
    res = run_handoff(HOWIE, "q", cfg=None, console=None,
                      oneshot=_oneshot(hand_back="a bug in their project, not xlii"))
    assert not res.answered and res.handed_back == "a bug in their project, not xlii"


def test_other_doors_still_reach_the_surface(cfg_env):
    """source: shape"""
    got: list = []
    stork = Reflex(lane="newbot", seat="stork", why="bot")
    run_handoff(stork, "make me a bot", cfg=None, console=None, emit_door=got.append,
                oneshot=_oneshot(door={"action": "prefill:/seat add mailman"}))
    assert got == [{"action": "prefill:/seat add mailman"}]


def test_missing_seat_is_an_error_not_a_crash(tmp_path, monkeypatch):
    """source: invariant missing seat is an error not a crash"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "empty"))
    res = run_handoff(HOWIE, "q", cfg=None, console=None, oneshot=_oneshot())
    assert res.error and not res.answered


# --- the REPL/TUI front door (drive_turn wraps run_turn) ------------------- #

def _state(**sess):
    base = dict(conversational=True, seat_room="", howto_mode=False,
                seat_star=False, emit_door=None)
    base.update(sess)
    agent = SimpleNamespace(session=SimpleNamespace(**base), active_mode=None,
                            history=[], lab_project=None, cfg=None, pool=None)
    return SimpleNamespace(agent=agent, console=SimpleNamespace(print=lambda *a, **k: None),
                           cfg=None, pool=None)


def test_front_door_answers_and_records_the_exchange(cfg_env, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: SimpleNamespace(answered=True, text="use /remote add",
                                                        handed_back=None, error=""))
    state = _state()
    called: list = []
    wrapped = front_door_run_turn(state, lambda p, *r: called.append(p) or ("mojo", set(), None))
    text, dirty, stats = wrapped("how do I connect ssh to a project")
    assert called == []                                   # Mojo's turn skipped
    assert text.startswith("→ howie · how-to") and "use /remote add" in text
    assert state.agent.history[-1]["content"] == text     # persistence + next turn see it
    assert state.reflex_last[0] == "handoff:howie"


def test_front_door_leaves_everything_else_to_mojo(cfg_env):
    """source: shape"""
    state = _state()
    called: list = []
    wrapped = front_door_run_turn(state, lambda p, *r: called.append(p) or ("mojo", set(), None))
    assert wrapped("what should we have for dinner")[0] == "mojo"
    assert called and state.reflex_last[0] == "mojo"


def test_hand_back_gives_mojo_the_turn_with_a_note(cfg_env, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: SimpleNamespace(answered=False, text="", seat="howie",
                                                        handed_back="their code, not xlii",
                                                        error=""))
    state = _state()
    called: list = []
    wrapped = front_door_run_turn(state, lambda p, *r: called.append(p) or ("mojo", set(), None))
    wrapped("how do I connect ssh to a project")
    assert "handed it back: their code, not xlii" in called[0]


def test_a_seat_room_has_no_front_door(cfg_env, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: pytest.fail("a seat room must not reflex"))
    state = _state(seat_room="sarah")
    wrapped = front_door_run_turn(state, lambda p, *r: ("sarah", set(), None))
    assert wrapped("how do I connect ssh to a project")[0] == "sarah"


def test_no_system_agents_no_front_door(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "empty"))
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: pytest.fail("no system agents, no reflex"))
    state = _state()
    wrapped = front_door_run_turn(state, lambda p, *r: ("mojo", set(), None))
    assert wrapped("how do I connect ssh to a project")[0] == "mojo"


# --- the face front door --------------------------------------------------- #

def test_face_front_door_answers_and_marks(cfg_env, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: SimpleNamespace(answered=True, text="use /remote add",
                                                        handed_back=None, error=""))
    monkeypatch.setattr("xlii.handoff.persist_front_door_turn", lambda *a, **k: None)
    sent: list = []
    server = SimpleNamespace(send=sent.append, _emit_door=None,
                             _turn_cancelled=SimpleNamespace(is_set=lambda: False))
    reply, note = face_front_door(server, SimpleNamespace(cfg=None, pool=None, agent=None),
                                  SimpleNamespace(name="mojo"), "how do I connect ssh to a project",
                                  None)
    assert reply.startswith("→ howie · how-to") and note == ""
    assert any("→ howie" in m.get("text", "") for m in sent)


def test_face_front_door_on_a_project_desk_stays_quiet(cfg_env, tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: pytest.fail("project desk: no reflex"))
    desk = SimpleNamespace(project_root=tmp_path / "app", name="app")
    server = SimpleNamespace(send=lambda m: None)
    reply, note = face_front_door(server, SimpleNamespace(), SimpleNamespace(name="mojo"),
                                  "how do I connect ssh to a project", desk)
    assert reply is None and server._reflex_last[0] == "mojo"


# --- palettes + Mojo's lanes ----------------------------------------------- #

def test_hand_back_only_during_a_handoff():
    """source: invariant hand back only during a handoff"""
    from xlii.door_tools import register
    from xlii.tool_schemas import tool_schemas

    register()
    assert "hand_back" not in {s["function"]["name"] for s in tool_schemas()}


def test_mojo_knows_the_system_lanes_and_the_project_boundary(cfg_env):
    """source: shape"""
    from xlii.turn_prompt import house_assigner_addendum

    text = house_assigner_addendum()
    assert "[SYSTEM AGENTS]" in text
    for name in ("howie", "doctor", "stork"):
        assert f"{name} —" in text
    assert "The owner's project" in text and "not theirs" in text
    # 2026-09-27: the provider ledger rides along, so Mojo neither asks for a
    # base URL it already has nor invents a provider file.
    assert "[HOUSE LEDGER] gig providers configured:" in text


def test_every_decision_is_logged(cfg_env):
    """source: shape"""
    from xlii.handoff import log_reflex

    log_reflex(HOWIE, "answered")
    line = (cfg_env / "reflex.log").read_text().strip()
    assert '"seat": "howie"' in line and '"outcome": "answered"' in line


def test_a_failed_handoff_does_not_mark_the_thread(cfg_env, monkeypatch):
    # live-fire: dark house → handoff error → the retry read as mid-thread
    # and never reached the reflex.
    """source: invariant a failed handoff does not mark the thread"""
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: SimpleNamespace(answered=False, text="",
                                                        handed_back=None,
                                                        error="HouseDark"))
    server = SimpleNamespace(send=lambda m: None, _emit_door=None)
    face_front_door(server, SimpleNamespace(), SimpleNamespace(name="mojo"),
                    "how do I connect ssh to a project", None)
    from xlii.handoff import is_mid_thread

    assert not is_mid_thread(server, "_reflex_last")
    state = _state()
    wrapped = front_door_run_turn(state, lambda p, *r: ("mojo", set(), None))
    wrapped("how do I connect ssh to a project")
    assert not is_mid_thread(state, "reflex_last")


def test_dark_house_has_no_front_door(cfg_env, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    monkeypatch.setattr("xlii.handoff.run_handoff",
                        lambda *a, **k: pytest.fail("dark house: no handoff"))
    sent: list = []
    reply, _ = face_front_door(SimpleNamespace(send=sent.append), SimpleNamespace(),
                               SimpleNamespace(name="mojo"),
                               "how do I connect ssh to a project", None)
    assert reply is None and sent == []           # no marker, no noise
    state = _state()
    wrapped = front_door_run_turn(state, lambda p, *r: ("mojo", set(), None))
    assert wrapped("how do I connect ssh to a project")[0] == "mojo"


def test_the_mid_thread_guard_cools_off(monkeypatch):
    """source: shape"""
    from xlii.handoff import MID_THREAD_SECONDS, is_mid_thread, mark_turn

    holder = SimpleNamespace()
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    mark_turn(holder, "last", "mojo")
    assert is_mid_thread(holder, "last")              # "still broken" a minute later
    clock[0] += MID_THREAD_SECONDS + 1
    assert not is_mid_thread(holder, "last")          # a new question later is new
    mark_turn(holder, "last", "handoff:howie")
    assert not is_mid_thread(holder, "last")          # a handoff isn't Mojo's thread


def test_a_bare_cap_out_is_handed_back_and_a_narrated_one_is_an_answer(cfg_env):
    """source: shape"""
    from xlii.handoff import capped_only, run_handoff

    bare = "(stopped: hit max_chat_tool_iterations — bump it in config if needed)"
    assert capped_only(bare) and not capped_only("started the set\n\n" + bare) and not capped_only("")
    res = run_handoff(HOWIE, "make me an agent", cfg=None, console=None, oneshot=_oneshot(answer=bare))
    assert res.handed_back == "ran out of tool steps before answering" and not res.answered
    res = run_handoff(HOWIE, "make me an agent", cfg=None, console=None,
                      oneshot=_oneshot(answer="started the set\n\n" + bare))
    assert res.answered and res.text.startswith("started the set")


def test_thread_from_history_keeps_plain_owner_mojo_pairs():
    """source: shape"""
    from xlii.handoff import thread_from_history

    history = [{"role": "system", "content": "you are mojo"},
               {"role": "user", "content": "can dj stream youtube?"},
               {"role": "assistant", "content": [{"type": "tool_use"}]},
               {"role": "tool", "content": "{}"},
               {"role": "assistant", "content": "no card does"}]
    assert thread_from_history(history) == [("can dj stream youtube?", "no card does")]


def test_a_mid_thread_face_handoff_reads_mojos_last_turns(cfg_env, tmp_path, monkeypatch):
    """source: live 2026-11-17 19:01 desk face — howie got one line with no YouTube context"""
    turns = tmp_path / "turns"
    turns.mkdir()
    (turns / "20261118T005859Z-0154.md").write_text(
        "# turn — 2026-11-18 00:58:59 UTC\n\n## user\nstream youtube in dj?\n\n"
        "## assistant\nno card streams youtube directly\n")
    seen: dict = {}

    def fake(reflex, prompt, **kw):
        seen.update(kw)
        return SimpleNamespace(answered=True, text="ok", handed_back=None, error="")

    monkeypatch.setattr("xlii.handoff.run_handoff", fake)
    monkeypatch.setattr("xlii.handoff.persist_front_door_turn", lambda *a, **k: None)
    monkeypatch.setattr("xlii.handoff.is_mid_thread", lambda *a: True)
    server = SimpleNamespace(send=lambda m: None, _emit_door=None,
                             _turn_cancelled=SimpleNamespace(is_set=lambda: False))
    reply, _ = face_front_door(server, SimpleNamespace(cfg=None, pool=None, agent=None),
                               SimpleNamespace(name="mojo", turns_dir=turns),
                               "howie, what do you think?", None)
    assert reply is not None
    assert seen["thread"] == [("stream youtube in dj?", "no card streams youtube directly")]
