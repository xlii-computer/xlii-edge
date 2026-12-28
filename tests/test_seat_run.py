"""SeatRunner + caps + lend isolation (house-team P1c)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_agent, make_msg, make_cfg, make_project, make_tool_ctx
from tests.test_chat_safe_repl import _capture_schemas, _names
from tests.test_gigwork import _resp
from xlii.farm import KIND_HOUSE, KIND_MARKET, Ticket
from xlii.job_board import JobBoard
from xlii.mode_contract import CHAT_DOOR_TOOLS
from xlii.roster import save_roster, validate
from xlii.seat_caps import NUKE_CAPS, command_hits_denylist, min_cap, refuse_path
from xlii.seat_run import (
    post_house_seat,
    private_island_dir,
    run_seat_ticket,
    seat_run_schemas,
)
from xlii.worker_agent import WorkerAgent


@pytest.fixture
def seat_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


def _cfg(tmp_path, **jobs):
    data = {"board": str(tmp_path / "board"), "node": "test-node"}
    data.update(jobs)
    cfg = make_cfg()
    cfg.jobs = data
    cfg.management_api_key = "mgmt-test"
    cfg.max_worker_iterations = 4
    return cfg


def _roster(seats):
    roster = validate({"v": 1, "seats": seats})
    save_roster(roster)
    return roster


def _ticket(*, assignee="writer", borrowed=False, kind=KIND_HOUSE, task="do the thing"):
    return Ticket.make(
        kind=kind,
        job="explore",
        task=task,
        assignee=assignee,
        cap_snap="worker",
        traffic="work",
        borrowed=borrowed,
    )


def _oneshot_capture():
    captured = {"calls": 0, "kw": None, "agent": None}

    def oneshot(persona, task, **kw):
        captured["calls"] += 1
        captured["kw"] = kw
        captured["persona"] = persona
        captured["task"] = task
        on_agent = kw.get("on_agent")
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        if on_agent is not None:
            on_agent(agent)
        captured["agent"] = agent
        return "seat-ok"

    return oneshot, captured


def test_dark_cancels_with_zero_http(seat_env, tmp_path):
    """source: invariant dark cancels with zero http"""
    (seat_env / "power").write_text("dark\n", encoding="utf-8")
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)

    def boom(*a, **k):
        raise AssertionError("oneshot must not run while DARK")

    def wboom(*a, **k):
        raise AssertionError("worker must not run while DARK")

    result = run_seat_ticket(
        ticket, cfg, oneshot=boom, worker_factory=wboom, board=board,
    )
    assert result.status == "cancelled"
    assert result.reason == "dark"
    lane, _t, stored = board.get(ticket.id)
    assert lane == "done"
    assert stored.status == "cancelled"


def test_in_house_oneshot_kwargs_and_seat_star(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool",
                        "role": "you are the test hat"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    oneshot, cap = _oneshot_capture()
    desk = tmp_path / "desk"
    desk.mkdir()
    (desk / ".xlii").mkdir()
    (desk / ".xlii" / "project.json").write_text(
        json.dumps({
            "name": "desk",
            "collection_id": "",
            "created_at": "2026-01-01T00:00:00+00:00",
            "local_only": True,
        })
    )
    result = run_seat_ticket(
        ticket, cfg, oneshot=oneshot, board=board, session_project=desk,
    )
    assert result.status == "done"
    assert cap["calls"] == 1
    assert cap["kw"]["local_only"] is True
    assert cap["kw"]["auto_pull"] is False
    assert cap["kw"]["drain"] is False
    assert cap["kw"]["hire"] == "read"
    assert cap["kw"]["persist"] is True
    assert cap["kw"]["ambient_context"] == ""
    # The seat's roster role is threaded into the turn (seat = brain+palette+ROLE).
    assert cap["kw"]["seat_role"] == "you are the test hat"
    assert cap["agent"].session.seat_star is True
    assert cap["agent"].project.project_root == desk.resolve() or cap["agent"].project.project_root == desk


def test_ticket_cap_snapshot_is_applied_before_bind(seat_env, tmp_path, monkeypatch):
    """source: shape"""
    _roster({"writer": {"cap": "operator", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    oneshot, _cap = _oneshot_capture()
    seen = {}

    def _bind(agent, seat, workplace):
        seen["cap"] = seat.cap

    monkeypatch.setattr("xlii.handoff.bind_seat_agent", _bind)
    result = run_seat_ticket(ticket, cfg, oneshot=oneshot, board=board)
    assert result.status == "done"
    assert seen["cap"] == "worker"


def test_maybe_auto_pull_not_called_when_auto_pull_false(monkeypatch, tmp_path):
    """source: shape"""
    pulled = []
    monkeypatch.setattr(
        "xlii.fabric.maybe_auto_pull", lambda *a, **k: pulled.append(1),
    )
    monkeypatch.setattr(
        "xlii.session_boot.ensure_persona_project",
        lambda *a, **k: make_project(tmp_path),
    )
    monkeypatch.setattr(
        "xlii.profile.chat_profile",
        lambda *a, **k: SimpleNamespace(
            memory=SimpleNamespace(persist=lambda *a, **k: set(), turns_dir=tmp_path),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.seed_chat_history",
        lambda *a, **k: ([{"role": "system", "content": "s"}], 0, 0),
    )

    class FakeAgent:
        def __init__(self, **kw):
            self.history = [{"role": "system", "content": "s"}]
            self.lab_project = None
            self.session = kw.get("session")

        def run_turn(self, *a, **k):
            return ("hi", set(), None)

    monkeypatch.setattr("xlii.cmds.sessions.ask.Agent", FakeAgent)
    from xlii.cmds.sessions.ask import run_persona_oneshot

    text = run_persona_oneshot(
        SimpleNamespace(name="writer"),
        "task",
        pool=SimpleNamespace(primary=lambda: None),
        cfg=SimpleNamespace(management_api_key="mgmt"),
        console=FakeConsole(),
        local_only=True,
        auto_pull=False,
        persist=False,
    )
    assert text == "hi"
    assert pulled == []


def test_seat_role_appends_to_the_system_prompt(seat_env, monkeypatch, tmp_path):
    """source: shape
    seat.role is the job hat layered on the base persona voice — appended to
    the SYSTEM prompt (identity), not the user message. Makes the roster role
    load-bearing (was dead metadata before 2026-09-20)."""
    monkeypatch.setattr(
        "xlii.session_boot.ensure_persona_project",
        lambda *a, **k: make_project(tmp_path),
    )
    monkeypatch.setattr(
        "xlii.profile.chat_profile",
        lambda *a, **k: SimpleNamespace(
            memory=SimpleNamespace(persist=lambda *a, **k: set(), turns_dir=tmp_path),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.seed_chat_history",
        lambda *a, **k: ([{"role": "system", "content": "BASE VOICE"}], 0, 0),
    )
    seen = {}

    class FakeAgent:
        def __init__(self, **kw):
            self.history = kw.get("history") or []
            self.lab_project = None
            self.session = kw.get("session")

        def run_turn(self, *a, **k):
            seen["system"] = self.history[0]["content"] if self.history else ""
            return ("ok", set(), None)

    monkeypatch.setattr("xlii.cmds.sessions.ask.Agent", FakeAgent)
    from xlii.cmds.sessions.ask import run_persona_oneshot

    run_persona_oneshot(
        SimpleNamespace(name="unit-role-persona"), "score these",
        pool=SimpleNamespace(primary=lambda: None),
        cfg=SimpleNamespace(management_api_key="mgmt"),
        console=FakeConsole(), local_only=True, auto_pull=False, persist=False,
        seat_role="You are a fast number-cruncher.",
    )
    assert "BASE VOICE" in seen["system"]
    assert "You are a fast number-cruncher." in seen["system"]
    # role comes AFTER the base voice (layered hat, not replacement)
    assert seen["system"].index("BASE VOICE") < seen["system"].index("number-cruncher")


def test_run_persona_oneshot_self_heals_missing_persona(monkeypatch, tmp_path):
    """source: shape
    A missing persona .md is created at the read site rather than crashing the
    turn with FileNotFoundError (the 2026-09-20 newton house-job bug). Verified
    in-memory — never touches the real frozen ~/.config personas dir."""
    created = {"names": []}
    monkeypatch.setattr(
        "xlii.session_boot.ensure_persona_project",
        lambda *a, **k: make_project(tmp_path),
    )
    monkeypatch.setattr(
        "xlii.profile.chat_profile",
        lambda *a, **k: SimpleNamespace(
            memory=SimpleNamespace(persist=lambda *a, **k: set(), turns_dir=tmp_path),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.seed_chat_history",
        lambda *a, **k: ([{"role": "system", "content": "s"}], 0, 0),
    )
    monkeypatch.setattr(
        "xlii.persona.create_persona",
        lambda name, **k: created["names"].append(name),
    )

    class FakeAgent:
        def __init__(self, **kw):
            self.history = kw.get("history") or []
            self.lab_project = None
            self.session = kw.get("session")

        def run_turn(self, *a, **k):
            return ("ok", set(), None)

    monkeypatch.setattr("xlii.cmds.sessions.ask.Agent", FakeAgent)
    from xlii.cmds.sessions.ask import run_persona_oneshot

    ghost = SimpleNamespace(name="ghost", exists=lambda: False)
    run_persona_oneshot(
        ghost, "task",
        pool=SimpleNamespace(primary=lambda: None),
        cfg=SimpleNamespace(management_api_key="mgmt"),
        console=FakeConsole(), local_only=True, auto_pull=False, persist=False,
    )
    assert "ghost" in created["names"]


def test_oneshot_ambient_carries_live_auth_bearings(monkeypatch, tmp_path):
    """source: shape
    A loadout-subscribed plugin's vault-auth state is checked LIVE at turn
    start and injected into the ambient — the seat's seeded history can carry a
    stale "blocked — key unset" verdict past the store that fixed it (the
    2026-09-20 newton loop), so the check of NOW must outrank the memory of THEN."""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod

    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "demo_auth.md").write_text(
        "---\nid: demo_auth\nname: DemoAuth\neffect: read-only\n"
        "trust: subscription\nauth_env_vars:\n  - DEMO_KEY\nactions:\n"
        "  - {id: fetch, description: f, method: GET, url: 'https://e.com/r'}\n"
        "---\nx\n"
    )
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", plugins_dir)
    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    vault_mod.Vault.unlock().set("demo_auth", "DEMO_KEY", "sk-1")

    monkeypatch.setattr(
        "xlii.session_boot.ensure_persona_project",
        lambda *a, **k: make_project(tmp_path),
    )
    monkeypatch.setattr(
        "xlii.profile.chat_profile",
        lambda *a, **k: SimpleNamespace(
            memory=SimpleNamespace(persist=lambda *a, **k: set(), turns_dir=tmp_path),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.seed_chat_history",
        lambda *a, **k: ([{"role": "system", "content": "s"}], 0, 0),
    )
    seen = {}

    class FakeAgent:
        def __init__(self, **kw):
            self.history = kw.get("history") or []
            self.lab_project = None
            self.session = kw.get("session")

        def run_turn(self, message, **k):
            seen["message"] = message
            return ("ok", set(), None)

    monkeypatch.setattr("xlii.cmds.sessions.ask.Agent", FakeAgent)
    from xlii.cmds.sessions.ask import run_persona_oneshot

    persona = SimpleNamespace(
        name="unit-bearings", exists=lambda: True,
        loadout=lambda: {"plugins": ["demo_auth"]},
    )
    run_persona_oneshot(
        persona, "score these",
        pool=SimpleNamespace(primary=lambda: None),
        cfg=SimpleNamespace(management_api_key="mgmt"),
        console=FakeConsole(), local_only=True, auto_pull=False, persist=False,
    )
    assert "demo_auth: ready" in seen["message"]
    assert "supersedes any earlier turn" in seen["message"]
    # the raw prompt still closes the message (ambient rides in FRONT)
    assert seen["message"].rstrip().endswith("score these")


def test_live_guard_skips_a_console_without_set_live():
    """source: shape
    The 2026-09-20 newton fix: the streaming path opens rich.Live only on a
    console that is actually Live-capable. A headless stub (print-only, no
    set_live) must be rejected even though supports_live defaults True — that
    default was what let rich.Live crash on set_live/clear_live. This pins the
    guard predicate used in agent._stream_orchestrator_iteration."""
    import rich.console as _rc

    def live_ok(console):
        return getattr(console, "supports_live", True) and hasattr(console, "set_live")

    # Headless stub like the seat runner builds → NOT live-capable.
    stub = SimpleNamespace(print=lambda *a, **k: None)
    assert live_ok(stub) is False
    stub2 = SimpleNamespace(print=lambda *a, **k: None, supports_live=False)
    assert live_ok(stub2) is False
    # A real rich Console IS live-capable (has set_live, supports_live default).
    real = _rc.Console()
    assert hasattr(real, "set_live")
    assert live_ok(real) is True


def test_seat_headless_console_captures_and_skips_live(seat_env, tmp_path):
    """source: shape
    The seat runner's headless console is a CAPTURING console (records the turn
    for the watchable tape) that declares supports_live=False so the turn skips
    the Live preview. Captured via an injected oneshot that records its console."""
    captured = {}
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})

    def oneshot(persona, task, **kw):
        captured["console"] = kw.get("console")
        return "ok"

    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    # Pass oneshot= AND console=None → _run_in_house calls our oneshot with the
    # capturing console the runner built.
    run_seat_ticket(ticket, cfg, oneshot=oneshot, board=board)
    con = captured["console"]
    assert getattr(con, "supports_live", None) is False
    assert callable(getattr(con, "export_text", None))  # capturing


def test_in_house_schema_snapshot_read_and_write():
    """source: property in house schema snapshot read and write"""
    read_names = {s["function"]["name"] for s in seat_run_schemas("read")}
    write_names = {s["function"]["name"] for s in seat_run_schemas("write")}
    assert "read_file" in read_names
    assert "write_file" not in read_names
    assert "dispatch_subagent" not in read_names
    assert not (read_names & CHAT_DOOR_TOOLS)
    assert "desk_switch" not in read_names
    assert "post_job" not in read_names
    assert "read_file" in write_names
    assert "write_file" in write_names
    assert "dispatch_subagent" not in write_names
    assert "desk_switch" not in write_names
    assert "post_job" not in write_names


def test_seat_star_replaces_chat_palette(tmp_path):
    """source: shape"""
    agent = make_agent(tmp_path)
    agent.session.conversational = True
    agent.session.seat_star = True
    agent.session.hire = "read"
    captured = _capture_schemas(agent)
    agent.run_turn("hello")
    names = _names(captured)
    assert "read_file" in names
    assert "write_file" not in names
    assert "dispatch_subagent" not in names
    assert "desk_switch" not in names
    assert "post_job" not in names

    agent = make_agent(tmp_path)
    agent.session.conversational = True
    agent.session.seat_star = True
    agent.session.hire = "write"
    captured = _capture_schemas(agent)
    agent.run_turn("hello")
    names = _names(captured)
    assert "read_file" in names
    assert "write_file" in names
    assert "dispatch_subagent" not in names
    assert "post_job" not in names


def test_borrowed_does_not_touch_private_island(seat_env, tmp_path):
    """source: spec proposals/house-team.md P1c (SeatRunner, caps, lend isolation)"""
    _roster({"writer": {"persona": "writer", "cap": "worker", "hire": "read", "brain": "pool"}})
    island = private_island_dir("writer")
    island.mkdir(parents=True)
    marker = island / "turns" / "keep.md"
    marker.parent.mkdir(parents=True)
    marker.write_text("private\n")
    before = marker.stat().st_mtime_ns

    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(borrowed=True, kind=KIND_MARKET)
    board.post(ticket)

    oneshot, _cap = _oneshot_capture()

    class FakeWorker:
        def run(self, task, extra_messages=None, should_stop=None, max_iterations=None):
            assert extra_messages is not None
            return ("borrowed-ok", SimpleNamespace())

    def factory(cfg, project, backend):
        return FakeWorker()

    result = run_seat_ticket(
        ticket, cfg, oneshot=oneshot, worker_factory=factory, board=board,
    )
    assert result.status == "done"
    assert _cap["calls"] == 0  # oneshot must not run
    assert marker.read_text() == "private\n"
    assert marker.stat().st_mtime_ns == before
    lend = tmp_path / ".xlii" / "chat" / "writer__lend" / "turns"
    assert any(lend.glob("*"))


def test_borrowed_strips_search_project_and_uses_brief(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(borrowed=True)
    board.post(ticket)
    seen = {}
    oneshot, cap = _oneshot_capture()

    def factory(cfg, project, backend):
        seen["root"] = project.project_root
        seen["omit"] = None

        class W:
            def run(self, task, extra_messages=None, should_stop=None, max_iterations=None):
                return ("ok", SimpleNamespace())

        # The default factory sets omit_tools; this custom one is the
        # monkeypatch target. Assert default WorkerAgent construction instead
        # via a real WorkerAgent when factory is None — here check brief root.
        return W()

    result = run_seat_ticket(
        ticket, cfg, oneshot=oneshot, worker_factory=factory, board=board,
    )
    assert result.status == "done"
    assert cap["calls"] == 0
    assert "xlii-job-brief-" in str(seen["root"])

    schemas = {s["function"]["name"] for s in seat_run_schemas("read")}
    assert "search_project" in schemas  # in-house still has it
    w = WorkerAgent(
        clients=SimpleNamespace(),
        project=make_project(tmp_path),
        cfg=make_cfg(),
        role="explore",
        omit_tools=("search_project",),
    )
    w.cfg.max_worker_iterations = 4
    # schemas built inside run(); capture via create
    captured = {}

    class _Completions:
        def create(self, **kwargs):
            captured["names"] = {s["function"]["name"] for s in kwargs["tools"]}
            return _resp(make_msg("done", None))

    w.clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
        label="primary",
    )
    w.run("look")
    assert "search_project" not in captured["names"]
    assert "read_file" in captured["names"]


def test_worker_run_without_extra_messages_is_todays_history(tmp_path):
    """source: shape"""
    captured = {}

    class _Completions:
        def create(self, **kwargs):
            captured["messages"] = [dict(m) for m in kwargs["messages"]]
            return _resp(make_msg("done", None))

    w = WorkerAgent(
        clients=SimpleNamespace(
            chat=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
            label="primary",
        ),
        project=make_project(tmp_path),
        cfg=make_cfg(),
        role="explore",
    )
    w.cfg.max_worker_iterations = 4
    w.run("look")
    msgs = captured["messages"]
    assert msgs[0]["role"] == "system"
    assert msgs[1]["role"] == "user"
    assert msgs[1]["content"].startswith("Task:\nlook")
    assert len(msgs) == 2

    w.run("look", extra_messages=[{"role": "user", "content": "prev"}])
    msgs = captured["messages"]
    assert msgs[1]["role"] == "user"
    assert msgs[1]["content"] == "prev"
    assert msgs[2]["content"].startswith("Task:\nlook")


def test_write_on_home_refused(seat_env, tmp_path):
    """source: invariant write on home refused"""
    _roster({
        "writer": {
            "cap": "worker", "hire": "write", "brain": "pool", "desk": "home",
        }
    })
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    oneshot, cap = _oneshot_capture()
    result = run_seat_ticket(ticket, cfg, oneshot=oneshot, board=board)
    assert result.status == "error"
    assert "Home" in result.reason
    assert cap["calls"] == 0


def test_bash_to_power_refused_by_prefix(seat_env, tmp_path):
    """source: invariant bash to power refused by prefix"""
    power = seat_env / "power"
    power.write_text("live\n")
    hit = command_hits_denylist(f"cat {power}", borrowed=False, seat="writer")
    assert hit is not None
    ctx = make_tool_ctx(tmp_path)
    ctx.seat_guard = True
    ctx.seat_name = "writer"
    from xlii.tool_handlers.shell import t_bash

    out = t_bash(ctx, {"command": f"cat {power}", "intent": "read-only"})
    assert out.is_error
    assert "refused" in out.content


def test_write_power_refused_by_prefix(seat_env, tmp_path):
    """source: invariant write power refused by prefix"""
    power = seat_env / "power"
    power.write_text("live\n")
    assert refuse_path(power, borrowed=False, seat="writer") is not None
    assert "kill" in NUKE_CAPS
    assert "admin" in NUKE_CAPS and "xsu" not in NUKE_CAPS
    assert min_cap("worker", "operator") == "worker"
    assert min_cap("operator", "worker") == "worker"


def test_seat_run_in_cli_help():
    """source: shape"""
    from xlii.cli import build_parser

    p = build_parser()
    sub = next(a for a in p._actions if a.__class__.__name__ == "_SubParsersAction")
    seat_p = sub.choices["seat"]
    seat_sub = next(
        a for a in seat_p._actions if a.__class__.__name__ == "_SubParsersAction"
    )
    assert "run" in seat_sub.choices


def test_post_house_seat_uses_explore_and_dispatch(seat_env, tmp_path):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    oneshot, cap = _oneshot_capture()
    ticket, result = post_house_seat(
        "writer", "review auth", cfg, oneshot=oneshot,
    )
    assert ticket.job == "explore"
    assert ticket.kind == KIND_HOUSE
    assert ticket.assignee == "writer"
    assert result.status == "done"
    assert cap["calls"] == 1


def test_missing_seat_skipped(seat_env, tmp_path):
    """source: spec proposals/house-team.md P1c (SeatRunner, caps, lend isolation)"""
    _roster({})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="ghost")
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board, oneshot=lambda *a, **k: "nope")
    assert result.status == "skipped"
    assert "missing" in result.reason


def test_ticket_cap_snapshot_clamps_runtime_seat_cap(seat_env, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md P1c (SeatRunner, caps, lend isolation)"""
    _roster({"writer": {"cap": "operator", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    oneshot, _cap = _oneshot_capture()
    seen = {}

    def _bind(agent, seat, workplace):
        seen["cap"] = seat.cap

    monkeypatch.setattr("xlii.handoff.bind_seat_agent", _bind)
    result = run_seat_ticket(ticket, cfg, oneshot=oneshot, board=board)
    assert result.status == "done"
    assert seen["cap"] == "worker"


def _boot_pool(*, chat=True, backend=None):
    client = SimpleNamespace(label="xai", chat=(object() if chat else None), xai=None)
    return SimpleNamespace(
        pool=SimpleNamespace(primary=lambda: client),
        chat_backend=backend,
        xai_clients=None,
    )


def _run_real_oneshot(tmp_path, monkeypatch, *, boot, oneshot, pool=None, assignee="writer"):
    monkeypatch.setattr("xlii.session_boot.boot_session_pool", lambda cfg: boot)
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", oneshot)
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee=assignee)
    board.post(ticket)
    return run_seat_ticket(ticket, cfg, board=board, pool=pool), cfg, board, ticket


def test_in_house_boots_session_pool_when_pool_missing(seat_env, tmp_path, monkeypatch):
    """source: shape
    Live-fire: assign_seat / /seat run dispatched with pool=None. Must boot."""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    boot = _boot_pool()
    oneshot, cap = _oneshot_capture()
    result, *_ = _run_real_oneshot(tmp_path, monkeypatch, boot=boot, oneshot=oneshot)
    assert result.status == "done"
    assert cap["calls"] == 1
    assert cap["kw"]["pool"] is boot.pool
    assert cap["kw"]["chat_backend"] is None


def test_in_house_reuses_sitting_pool_and_does_not_boot(seat_env, tmp_path, monkeypatch):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    booted = []
    monkeypatch.setattr(
        "xlii.session_boot.boot_session_pool",
        lambda cfg: booted.append(1) or _boot_pool(),
    )
    oneshot, cap = _oneshot_capture()
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", oneshot)
    sitting = SimpleNamespace(label="xai", chat=object(), xai=None)
    pool = SimpleNamespace(primary=lambda: sitting)
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board, pool=pool)
    assert result.status == "done"
    assert cap["kw"]["pool"] is pool
    assert cap["kw"]["chat_backend"] is None
    assert booted == []


def test_in_house_gig_brain_on_keyless_box_uses_stub_pool(seat_env, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md P1c (SeatRunner, caps, lend isolation)"""
    from xlii.client import MissingCredentials

    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "gig:kimi"}})
    backend = object()
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda cfg, name: backend)
    monkeypatch.setattr(
        "xlii.session_boot.boot_session_pool",
        lambda cfg: (_ for _ in ()).throw(MissingCredentials("no API keys configured")),
    )
    oneshot, cap = _oneshot_capture()
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", oneshot)
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board)
    assert result.status == "done"
    assert cap["kw"]["chat_backend"] is backend
    assert cap["kw"]["pool"] is not None
    assert cap["kw"]["pool"].primary().chat is None


def test_in_house_gig_brain_threads_backend(seat_env, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md P1c (SeatRunner, caps, lend isolation)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "gig:kimi"}})
    backend = object()
    monkeypatch.setattr(
        "xlii.chat_backend.resolve_gig_backend",
        lambda cfg, name: backend if name == "kimi" else (_ for _ in ()).throw(
            AssertionError(name)
        ),
    )
    boot = _boot_pool()
    oneshot, cap = _oneshot_capture()
    result, *_ = _run_real_oneshot(tmp_path, monkeypatch, boot=boot, oneshot=oneshot)
    assert result.status == "done"
    assert cap["kw"]["chat_backend"] is backend
    assert cap["kw"]["pool"] is boot.pool


def test_in_house_home_brain_uses_home_backend(seat_env, tmp_path, monkeypatch):
    """source: spec proposals/house-team.md P1c (SeatRunner, caps, lend isolation)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "home"}})
    backend = object()
    monkeypatch.setattr("xlii.chat_backend.resolve_home_backend", lambda cfg: backend)
    boot = _boot_pool()
    oneshot, cap = _oneshot_capture()
    result, *_ = _run_real_oneshot(tmp_path, monkeypatch, boot=boot, oneshot=oneshot)
    assert result.status == "done"
    assert cap["kw"]["chat_backend"] is backend


def test_in_house_missing_larynx_is_job_error_not_attrerror(seat_env, tmp_path, monkeypatch):
    """source: shape"""
    from xlii.client import MissingCredentials

    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    monkeypatch.setattr(
        "xlii.session_boot.boot_session_pool",
        lambda cfg: (_ for _ in ()).throw(MissingCredentials("no API keys configured")),
    )
    called = []
    monkeypatch.setattr(
        "xlii.cmds.sessions.ask.run_persona_oneshot",
        lambda *a, **k: called.append(1) or "nope",
    )
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board)
    assert result.status == "error"
    assert "no API keys" in result.reason
    assert "AttributeError" not in result.reason
    assert called == []


def test_in_house_stub_pool_without_backend_refuses(seat_env, tmp_path, monkeypatch):
    """source: invariant in house stub pool without backend refuses
    The throne live-fire: stub pool chat=None and no gig backend."""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    stub = SimpleNamespace(label="gig", chat=None, xai=None)
    monkeypatch.setattr(
        "xlii.session_boot.boot_session_pool",
        lambda cfg: SimpleNamespace(
            pool=SimpleNamespace(primary=lambda: stub),
            chat_backend=None,
            xai_clients=None,
        ),
    )
    called = []
    monkeypatch.setattr(
        "xlii.cmds.sessions.ask.run_persona_oneshot",
        lambda *a, **k: called.append(1) or "nope",
    )
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board)
    assert result.status == "error"
    assert "no chat client" in result.reason
    assert called == []


def test_injected_oneshot_does_not_boot(seat_env, tmp_path, monkeypatch):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    monkeypatch.setattr(
        "xlii.session_boot.boot_session_pool",
        lambda cfg: (_ for _ in ()).throw(AssertionError("must not boot for injected oneshot")),
    )
    oneshot, cap = _oneshot_capture()
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket()
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, oneshot=oneshot, board=board)
    assert result.status == "done"
    assert cap["calls"] == 1


def test_tape_text_folds_transcript_before_reply():
    """source: shape
    _tape_text puts the captured turn (tool calls, failures) in front of the
    reply, so a house job's result is watchable (the 2026-09-20 newton black
    box)."""
    from xlii.seat_run import _tape_text
    from xlii.shell_toolkit import capturing_console

    con = capturing_console()
    con.print("x plugin_call: not subscribed")
    out = _tape_text(con, "final reply")
    assert "--- turn ---" in out
    assert "not subscribed" in out
    assert "--- reply ---" in out
    assert "final reply" in out
    # a plain (non-capturing) console → just the reply, no tape framing
    from types import SimpleNamespace
    plain = _tape_text(SimpleNamespace(), "just the reply")
    assert plain == "just the reply"


def test_extra_subscriptions_union_in_live_subscriptions():
    """source: shape
    session.extra_subscriptions (from a persona loadout's plugins:) unions on
    top of file-based subs — the seam that lets a house seat reach jev even with
    no plugins.txt."""
    from types import SimpleNamespace
    from xlii.plugin import live_subscriptions
    proj = SimpleNamespace(xli_dir=None)
    sess = SimpleNamespace(plugin_xli_dirs=(), extra_subscriptions=["jev", "hackernews"])
    subs = live_subscriptions(proj, sess)
    assert "jev" in subs and "hackernews" in subs


# --- two-project seat room: memory on the island, work on the desk ---------- #


def _room(tmp_path):
    from tests.helpers import FakeConsole

    island_root = tmp_path / "island"
    desk_root = tmp_path / "desk"
    island_root.mkdir(exist_ok=True)
    desk_root.mkdir(exist_ok=True)
    island = SimpleNamespace(project_root=island_root, name="chat/sarah")
    desk = SimpleNamespace(project_root=desk_root, name="xlii-lab")
    agent = SimpleNamespace(project=island, base_system_prompt="BASE",
                            lab_project=island,
                            session=SimpleNamespace(lab_project=island))
    state = SimpleNamespace(project=island, agent=agent)
    return {"state": state, "console": FakeConsole()}, island, desk, agent, state


def test_seat_room_work_surface_is_the_origin_desk(seat_env, tmp_path):
    """source: shape
    'lets talk about this project' in sarah's room inspected her own empty
    island (2026-09-20). A roster seat's room keeps the ORIGIN desk as its
    work surface (agent.project → ToolContext roots) while state.project
    stays the island (session/tape/turn store)."""
    from xlii.repl_cmds.switch import _point_seat_room_at_desk

    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool"}})
    ctx, island, desk, agent, state = _room(tmp_path)
    _point_seat_room_at_desk(ctx, SimpleNamespace(name="sarah"), desk)
    assert agent.project is desk, "work surface follows the desk"
    assert agent.lab_project is desk, "reader workers resolve lab_project first"
    assert agent.session.lab_project is desk
    assert state.project is island, "island keeps session/tape semantics"
    assert "xlii-lab" in agent.base_system_prompt
    assert "DESK OVERRIDE" in agent.base_system_prompt
    assert "fresh tool calls" in agent.base_system_prompt


def test_non_seat_persona_room_stays_on_island(seat_env, tmp_path):
    """source: shape"""
    from xlii.repl_cmds.switch import _point_seat_room_at_desk

    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool"}})
    ctx, island, desk, agent, _state = _room(tmp_path)
    _point_seat_room_at_desk(ctx, SimpleNamespace(name="Nova"), desk)
    assert agent.project is island
    assert agent.base_system_prompt == "BASE"


def test_seat_room_noop_without_an_origin_or_on_own_island(seat_env, tmp_path):
    """source: shape"""
    from xlii.repl_cmds.switch import _point_seat_room_at_desk

    _roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool"}})
    ctx, island, _desk, agent, _state = _room(tmp_path)
    _point_seat_room_at_desk(ctx, SimpleNamespace(name="sarah"), None)
    assert agent.project is island
    # entering from the seat's own island (re-/chat) repoints nothing
    _point_seat_room_at_desk(ctx, SimpleNamespace(name="sarah"), island)
    assert agent.project is island
    assert agent.base_system_prompt == "BASE"


def test_house_job_carries_the_seats_proposal_on_the_result(seat_env, tmp_path):
    """source: shape
    stork ran as a house job with no live door: its propose: door is
    collected and rides the JobResult (and the board's done/ record), so the
    surface can show the line when the job lands."""
    _roster({"stork": {"cap": "worker", "hire": "read", "brain": "pool",
                       "role": "You are Stork.", "seatbuilder": True}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="stork", task="draft a muse tester")
    board.post(ticket)

    def oneshot(persona, task, **kw):
        agent = SimpleNamespace(session=SimpleNamespace())
        kw["on_agent"](agent)
        # Ambient carries the opening-shop ledger for a seat run (seat_role set).
        assert "[house]" in kw.get("ambient_context", "") or kw.get("seat_role")
        agent.session.emit_door({"action": "propose:/seat add muse_test --brain gig:meta-muse",
                                 "seat": "stork", "name": "muse_test"})
        agent.session.emit_door({"action": "pane:roster"})      # other doors are not proposals
        return "muse_test is staged."

    result = run_seat_ticket(ticket, cfg, oneshot=oneshot, board=board)
    assert result.status == "done"
    assert result.proposals == ["/seat add muse_test --brain gig:meta-muse"]
    stored = json.loads((tmp_path / "board" / "done" / f"{ticket.id}.json").read_text())
    assert stored["proposals"] == ["/seat add muse_test --brain gig:meta-muse"]
