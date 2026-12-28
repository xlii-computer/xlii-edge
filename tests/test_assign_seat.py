"""House-team P2 — Mojo assign_seat / job_result (opt-in, roster-gated)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_agent, make_tool_ctx, script_iterations
from tests.test_chat_safe_repl import _capture_schemas, _names
from tests.test_seat_run import _cfg, _oneshot_capture, _roster
from xlii.door_tools import register
from xlii.farm import KIND_HOUSE, JobResult, Ticket
from xlii.job_board import JobBoard
from xlii.jobs import JobRegistry, get_registry
from xlii.seat_run import maybe_publish_house_ad, post_house_seat
from xlii.tool_handlers.seats import t_assign_seat, t_job_result
from xlii.tool_schemas import HOUSE_SEAT_DOORS, house_seat_door_schemas
from xlii.turn_prompt import HOUSE_ASSIGNER_ADDENDUM, house_assigner_addendum


@pytest.fixture
def seat_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


def _ctx(tmp_path, cfg, sitting=None):
    ctx = make_tool_ctx(tmp_path)
    ctx.cfg = cfg
    ctx.sitting = sitting
    ctx.console = FakeConsole()
    return ctx


def _schema_names(tmp_path, *, conversational, roster=None, howto=False, seat_star=False,
                  hire="read"):
    register()
    if roster is not None:
        _roster(roster)
    elif not (tmp_path / "config" / "roster.json").exists():
        _roster({})
    agent = make_agent(tmp_path)
    agent.session.conversational = conversational
    agent.session.howto_mode = howto
    agent.session.seat_star = seat_star
    agent.session.hire = hire
    captured = _capture_schemas(agent)
    agent.run_turn("hello")
    return _names(captured)


def test_empty_roster_schema_names_match_today(seat_env, tmp_path):
    """source: shape"""
    _roster({})
    empty = _schema_names(tmp_path, conversational=True, roster={})
    assert "assign_seat" not in empty
    assert "job_result" not in empty
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    full = _schema_names(tmp_path, conversational=True)
    # the router also keeps plugin_search with nothing subscribed: its search
    # covers every seat's cards and the tasks (house view, 2026-10-18)
    assert full - empty == HOUSE_SEAT_DOORS | {"plugin_search"}
    assert empty == full - HOUSE_SEAT_DOORS - {"plugin_search"}


def test_lab_omits_assign_seat_even_with_roster(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    names = _schema_names(tmp_path, conversational=False)
    assert "assign_seat" not in names
    assert "job_result" not in names


def test_mojo_talk_gains_doors_and_keeps_dispatch(seat_env, tmp_path):
    """source: spec proposals/house-team.md P2 (Mojo assign_seat and job_result, roster-gated)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    names = _schema_names(tmp_path, conversational=True, hire="read")
    assert "assign_seat" in names
    assert "job_result" in names
    assert "dispatch_subagent" in names
    assert "post_job" in names
    schema = next(
        s for s in house_seat_door_schemas() if s["function"]["name"] == "assign_seat"
    )
    assert "gig" not in schema["function"]["parameters"]["properties"]
    assert schema["function"]["parameters"].get("additionalProperties") is False


def test_howto_and_seat_star_omit_assign_seat(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    howto = _schema_names(tmp_path, conversational=True, howto=True)
    assert "assign_seat" not in howto
    star = _schema_names(tmp_path, conversational=True, seat_star=True)
    assert "assign_seat" not in star


def test_unknown_seat_lists_roster(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    result = t_assign_seat(_ctx(tmp_path, cfg), {"seat": "ghost", "task": "hi"})
    assert result.is_error
    assert "ghost" in result.content
    assert "writer" in result.content


def test_handler_returns_before_seat_pass_finishes(seat_env, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md P2 (Mojo assign_seat and job_result, roster-gated)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    started = threading.Event()
    release = threading.Event()

    def slow_oneshot(*a, **k):
        started.set()
        release.wait(timeout=5)
        return "SEAT_BODY_SECRET"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", slow_oneshot)
    reg = JobRegistry(max_workers=1)
    sitting = SimpleNamespace(
        job_registry=reg, cfg=cfg, project=None, console=FakeConsole(),
    )
    t0 = time.monotonic()
    result = t_assign_seat(
        _ctx(tmp_path, cfg, sitting),
        {"seat": "writer", "task": "draft the README"},
    )
    elapsed = time.monotonic() - t0
    assert not result.is_error
    assert result.content.startswith("assigned writer → ")
    assert result.content.endswith("(open)")
    assert "SEAT_BODY_SECRET" not in result.content
    assert elapsed < 0.8
    assert not release.is_set()
    release.set()
    for job in reg.jobs():
        reg.wait(job.job_id, timeout=5)
    reg.shutdown(wait=True)


def test_fifth_open_house_job_refused(seat_env, tmp_path, monkeypatch):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    for i in range(4):
        board.post(Ticket.make(
            kind=KIND_HOUSE, job="explore", task=f"t{i}", assignee="writer",
        ))
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run"))
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", boom)
    result = t_assign_seat(_ctx(tmp_path, cfg), {"seat": "writer", "task": "fifth"})
    assert result.is_error
    assert "cap" in result.content.lower() or "4" in result.content


def test_non_owner_publish_ad_not_sent(seat_env, tmp_path, monkeypatch):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path, muc="jobs@conference.example")
    sent = []
    monkeypatch.setattr(
        "xlii.farm_xmpp.publish_ad",
        lambda *a, **k: sent.append(a) or 0,
    )
    monkeypatch.setattr("xlii.seat_run.posting_jid_is_muc_owner", lambda cfg: False)
    ticket, _ = post_house_seat(
        "writer", "task", cfg, wait=False, oneshot=lambda *a, **k: "nope",
    )
    assert ticket.kind == KIND_HOUSE
    assert sent == []
    monkeypatch.setattr("xlii.seat_run.posting_jid_is_muc_owner", lambda cfg: True)
    maybe_publish_house_ad(cfg, ticket, is_owner=True, publish=lambda c, t: sent.append(t))
    assert sent == [ticket]


def test_no_muc_does_not_publish(seat_env, tmp_path):
    """source: spec proposals/house-team.md P2 (Mojo assign_seat and job_result, roster-gated)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    sent = []
    ticket, _ = post_house_seat(
        "writer", "task", cfg, wait=False,
        oneshot=lambda *a, **k: "nope",
        is_owner=True,
        publish=lambda c, t: sent.append(t),
    )
    assert sent == []
    assert ticket.id


def test_mojo_history_omits_seat_tape(seat_env, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md P2 (Mojo assign_seat and job_result, roster-gated)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(
        "xlii.cmds.sessions.ask.run_persona_oneshot",
        lambda *a, **k: "SEAT_BODY_SECRET",
    )
    register()
    console = FakeConsole()
    sitting = SimpleNamespace(
        job_registry=None, cfg=cfg, project=None, console=console,
    )
    get_registry(sitting)
    agent = make_agent(tmp_path, cfg=cfg, console=console)
    agent.session.conversational = True
    agent.session.hire = "read"
    agent.sitting = sitting
    script_iterations(
        agent,
        ("working", [("assign_seat", {"seat": "writer", "task": "draft README"})]),
        ("ok", None),
    )
    agent.run_turn("have writer draft the README")
    blob = repr(agent.history)
    assert "SEAT_BODY_SECRET" not in blob
    tool_texts = [
        m.get("content", "") for m in agent.history if m.get("role") == "tool"
    ]
    assert any("assigned writer →" in t and "(open)" in t for t in tool_texts)
    sitting.job_registry.shutdown(wait=True)


def test_job_result_default_and_full_caps(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = Ticket.make(
        kind=KIND_HOUSE, job="explore", task="draft", assignee="writer",
    )
    board.post(ticket)
    body = "R" * 9000
    board.complete(
        ticket,
        JobResult(
            id=ticket.id, status="done", node="n", job="explore", text=body,
        ),
    )
    ctx = _ctx(tmp_path, cfg)
    short = t_job_result(ctx, {"job_id": ticket.id})
    assert not short.is_error
    assert "board:" in short.content
    assert str(tmp_path / "board") in short.content
    assert "chars omitted" in short.content
    pre = short.content.split("\nboard:")[0]
    assert "chars omitted" in pre
    assert len(pre.split("\n…")[0]) <= 2000
    full = t_job_result(ctx, {"job_id": ticket.id, "full": True})
    assert "chars omitted" in full.content
    pre_full = full.content.split("\nboard:")[0]
    assert len(pre_full.split("\n…")[0]) <= 8000
    missing = t_job_result(ctx, {"job_id": "nope"})
    assert missing.is_error


def test_assigner_addendum_only_while_seats_exist(seat_env, tmp_path):
    """source: invariant assigner addendum only while seats exist"""
    _roster({})
    assert house_assigner_addendum() == ""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    text = house_assigner_addendum()
    # the thirteen-line addendum (two lines on paid renders, 2026-10-18; the film's
    # intake questions, productions P1 2026-10-24; a seat's reply comes back by
    # itself, mojo-knows-its-house K0 2026-12-01; look yourself with
    # house_look, K3 2026-12-01; xlii's own commands with xlii_run, K7
    # 2026-12-01; a build's harness grant, harness-grants 2026-12-06), then the roster by name
    # (2026-10-05: Mojo answers "who is on the roster" from the file, never
    # from memory), then the house map's tasks line and its read rule
    # (proposals/house-map.md M0, 2026-11-03), then its machines line
    # (mojo-knows-its-house K1, 2026-12-01)
    assert text.startswith(HOUSE_ASSIGNER_ADDENDUM + "\n[HOUSE LEDGER] roster: writer")
    assert text.count("\n") == 16
    assert "\n[HOUSE MAP] this machine: " in text
    assert "\n[HOUSE MAP] tasks: " in text and "house_map kind=task|seat|card" in text
    agent = make_agent(tmp_path)
    agent.session.conversational = True
    agent.session.hire = "read"
    _capture_schemas(agent)
    agent.run_turn("hello")
    sys_msg = agent.history[0]["content"]
    assert "[HOUSE]" in sys_msg
    assert "assign_seat" in sys_msg
    agent.session.conversational = False
    agent.base_system_prompt = "SYSTEM"
    _capture_schemas(agent)
    agent.run_turn("hello")
    assert "[HOUSE]" not in agent.history[0]["content"]


def test_house_completion_notice(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    console = FakeConsole()
    sitting = SimpleNamespace(
        job_registry=None, cfg=cfg, project=None, console=console,
    )
    reg = get_registry(sitting)
    oneshot, cap = _oneshot_capture()
    ticket, jid = post_house_seat(
        "writer", "review auth", cfg, registry=reg, oneshot=oneshot,
    )
    reg.wait(jid, timeout=5)
    assert "✓ house" in console.text
    assert ticket.id in console.text
    assert "writer" in console.text
    assert cap["calls"] == 1
    reg.shutdown(wait=True)


def test_assign_seat_without_runner_fails_closed(seat_env, tmp_path):
    """source: invariant assign seat without runner fails closed
    No local registry = no runner: refuse — never post a ticket nothing
    will claim while the agent narrates "they'll reply when ready" (the
    2026-09-20 sarah black hole from a $-flipped chat surface)."""
    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    result = t_assign_seat(
        _ctx(tmp_path, cfg, sitting=None),
        {"seat": "sarah", "task": "what is your job"},
    )
    assert result.is_error
    assert "no seat runner" in result.content
    board = JobBoard(tmp_path / "board")
    board.ensure()
    assert list(board.open_dir.glob("*.json")) == [], "nothing may land on the board"


def test_chat_profile_system_prompt_carries_seat_role(seat_env, tmp_path):
    """source: spec proposals/house-team.md P2 (Mojo assign_seat and job_result, roster-gated)
    /chat parity with the house path: a persona that IS a roster seat knows
    its role in its own chat thread (role-blind sarah answered 'still waiting
    on a job description' to 'what is your job')."""
    from xlii.profile import Profile

    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool",
                       "role": "You are a planning & design partner."}})
    persona = SimpleNamespace(name="sarah", system_prompt=lambda: "BASE VOICE")
    p = Profile(mode="chat", identity=persona, project=None,
                memory=None, loadout=SimpleNamespace(persona=None),
                affordances=frozenset())
    out = p.system_prompt()
    assert "BASE VOICE" in out
    assert "planning & design partner" in out
    assert out.index("BASE VOICE") < out.index("planning & design partner")

    # not a seat -> unchanged
    ghost = SimpleNamespace(name="ghost", system_prompt=lambda: "BASE VOICE")
    p2 = Profile(mode="chat", identity=ghost, project=None,
                 memory=None, loadout=SimpleNamespace(persona=None),
                 affordances=frozenset())
    assert p2.system_prompt() == "BASE VOICE"


def test_seat_room_never_advertises_explain_xlii(seat_env, tmp_path):
    """source: shape
    A roster seat's room never speaks for the platform — explain_xlii is
    the desk mouth's door. 'what is this project about' in sarah's room
    answered 'this project is xlii' (2026-09-20): scope bleed today, a
    host-internals map through any outside-facing seat tomorrow."""
    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool"}})
    agent = make_agent(tmp_path)
    agent.session.conversational = True
    captured = _capture_schemas(agent)
    agent.run_turn("hello")
    assert "explain_xlii" in _names(captured), "plain chat keeps the door"

    agent2 = make_agent(tmp_path)
    agent2.session.conversational = True
    agent2.session.seat_room = "sarah"
    captured2 = _capture_schemas(agent2)
    agent2.run_turn("hello")
    names2 = _names(captured2)
    assert "explain_xlii" not in names2, "the room strips the platform door"
    assert "desk_switch" not in names2, "a seat may not steer the desk"
    assert "desk_where" not in names2 and "pane_open" not in names2


def test_live_switch_clears_the_seat_room_mark(seat_env, tmp_path):
    """source: spec proposals/house-team.md P2 (Mojo assign_seat and job_result, roster-gated)"""
    from xlii.repl_cmds.switch import _point_seat_room_at_desk

    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool"}})
    island_root = tmp_path / "island2"
    desk_root = tmp_path / "desk2"
    island_root.mkdir()
    desk_root.mkdir()
    island = SimpleNamespace(project_root=island_root, name="chat/sarah")
    desk = SimpleNamespace(project_root=desk_root, name="mcTesty")
    session = SimpleNamespace(lab_project=island, seat_room="")
    agent = SimpleNamespace(project=island, base_system_prompt="BASE",
                            lab_project=island, session=session)
    ctx = {"state": SimpleNamespace(project=island, agent=agent),
           "console": FakeConsole()}
    _point_seat_room_at_desk(ctx, SimpleNamespace(name="sarah"), desk)
    assert session.seat_room == "sarah"
