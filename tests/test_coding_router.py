"""The coding router — a conductor seat's steps across the owner's lanes
(proposals/coding-router.md R0–R2). Harness runs are fakes; no CLI is launched,
no brain is called."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import coding_router as CR
from xlii.coding_router import LaneOutcome, LaneStatus, RouterConfig


class _Cfg(SimpleNamespace):
    """A GlobalConfig stand-in: the router's section, and a save that counts."""

    def save(self):
        self.saves = getattr(self, "saves", 0) + 1


def _cfg(**router):
    return _Cfg(coding_router=dict(router), onboard={}, gigwork={}, pricing={})


def _ctx(tmp_path, cfg, *, seat="sarah", room="", console=None, yolo=False, owner_absent=""):
    return SimpleNamespace(
        cfg=cfg, seat_name=seat, seat_room=room, console=console, yolo=yolo, owner_absent=owner_absent,
        project=SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii"),
    )


@pytest.fixture(autouse=True)
def _router_state(tmp_path, monkeypatch):
    """The cool-down table, the step log and the brain ledger in this test's own dirs."""
    state = tmp_path / "router-state"
    monkeypatch.setattr(CR, "router_dir", lambda: state)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "config"))
    with CR._LOCK:
        CR._RUNS.clear()
        CR._KEPT.clear()
    yield


def _ready(*lanes, **over):
    """Every lane found and signed in; *over* maps a lane to a LaneStatus."""
    def fake(cfg, rc=None, *, now=None):
        rc = rc if rc is not None else CR.load_config(cfg)
        table = CR.read_cooling(now=now)
        out = []
        for lane in rc.all_lanes():
            if lane in over:
                out.append(over[lane])
                continue
            cool = table.get(lane) or {}
            out.append(LaneStatus(lane, True, True, cool.get("until"), cool.get("cls", ""), "/bin/" + lane))
        return out
    return fake


class _Runner:
    """Scripted lanes: each lane answers its next outcome; every call is kept."""

    def __init__(self, **script):
        self.script = {k: list(v) if isinstance(v, list) else [v] for k, v in script.items()}
        self.calls: list[tuple[str, str, dict]] = []

    def __call__(self, lane, task, **kw):
        self.calls.append((lane, task, kw))
        queue = self.script.get(lane) or [LaneOutcome(text=f"{lane} did it")]
        return queue.pop(0) if len(queue) > 1 else queue[0]


def _clock(start=1_800_000_000.0):
    t = {"now": start}

    def now():
        return t["now"]

    now.t = t
    return now


# ------------------------------------------------------------------ R0: off = today


def test_router_off_delegate_harness_runs_exactly_as_today(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R0 gate "With the router off, sarah runs exactly as today"
    A conductor's call with the router off (no section, or a section that names
    another seat) reaches run_delegate with today's arguments and answers today's
    bytes."""
    from xlii.tool_handlers import delegate as dh

    seen = []

    def fake_run_delegate(name, task, **kw):
        seen.append((name, task, kw))
        return SimpleNamespace(error=None, text="did the thing", files_touched=["a.py"])

    monkeypatch.setattr("xlii.harness.delegate.run_delegate", fake_run_delegate)
    for cfg in (_cfg(), _cfg(seats=["someone-else"], lanes=["codex"]), None):
        seen.clear()
        res = dh.t_delegate_harness(_ctx(tmp_path, cfg), {"harness": "cursor", "task": "fix it", "mode": "agent"})
        assert not res.is_error
        assert res.content == "[cursor · touched 1 file(s)]\ndid the thing"
        assert seen == [("cursor", "fix it", {"mode": "agent", "model": None, "permission": "allow",
                                              "project_root": tmp_path,
                                              "xli_dir": tmp_path / ".xlii", "timeout_s": 600.0})]
    # today's refusal of a non-ACP harness stands while off
    res = dh.t_delegate_harness(_ctx(tmp_path, _cfg()), {"harness": "codex", "task": "x"})
    assert res.is_error and "harness must be one of" in res.content


def test_router_off_palette_is_the_same_list(tmp_path):
    """source: spec proposals/coding-router.md R0 gate "With the router off, sarah runs exactly as today"
    routed_palette hands back the very list when the router is off for the seat,
    and the agent's conductor palette carries today's delegate_harness schema."""
    from tests.helpers import make_agent
    from xlii.seat_run import seat_run_schemas
    from xlii.tool_schemas import conductor_tool_schemas

    schemas = seat_run_schemas("read", conductor=True)
    assert CR.routed_palette(schemas, _cfg(seats=["other"]), "sarah") is schemas
    assert CR.routed_palette(schemas, None, "sarah") is schemas
    agent = make_agent(tmp_path)
    s = agent.session
    s.conversational, s.seat_star, s.seat_name, s.hire, s.conductor = True, True, "sarah", "read", True
    got = [x for x in agent._assemble_turn_schemas(None)[0] if x["function"]["name"] == "delegate_harness"]
    assert got == conductor_tool_schemas()


def test_router_on_palette_names_kinds_not_harnesses(tmp_path):
    """source: spec proposals/coding-router.md R1 "sarah splits an ask into steps"
    On, the conductor's delegate_harness takes a kind per step (the stock kinds and
    the owner's) and no harness to pick; the tool keeps its name, so it dispatches."""
    from tests.helpers import make_agent

    agent = make_agent(tmp_path)
    agent.cfg.coding_router = {"seats": ["sarah"], "lanes": ["cursor"], "prefer": {"frontend": ["cursor"]}}
    s = agent.session
    s.conversational, s.seat_star, s.seat_name, s.hire, s.conductor = True, True, "sarah", "read", True
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    dh = next(x for x in schemas if x["function"]["name"] == "delegate_harness")
    params = dh["function"]["parameters"]
    assert params["required"] == ["task", "kind"]
    assert "harness" not in params["properties"] and "step" in params["properties"]
    assert "plan, edit, tests, review, frontend" in params["properties"]["kind"]["description"]
    assert "delegate_harness" in allowed


def test_a_run_with_no_router_step_carries_no_route():
    """source: invariant a house run the router took no step in has a receipt byte-identical to today's"""
    from xlii.farm import JobResult, route_line

    CR.begin_run("sarah")
    r = JobResult(id="h-1", status="done", node="n", job="explore", text="ok", route=CR.end_run("sarah"))
    assert "route" not in r.to_dict() and route_line(r) == ""


# --------------------------------------------------- R0: running out hands the step on


def test_a_lane_that_runs_out_hands_the_step_on_with_the_brief(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R0 gate "a lane that answers quota hands the step to the next lane with the brief … the receipt names both lanes"
    cursor answers quota mid-step: it cools, codex gets the ask, what is done in
    the tree and what is left, and the receipt line names both lanes."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git_repo(repo)
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    clock = _clock()

    class Runner(_Runner):
        def __call__(self, lane, task, **kw):
            if lane == "cursor":
                (repo / "app.py").write_text("print('half')\n")       # the work it got done
                (repo / "new.py").write_text("x = 1\n")
            return super().__call__(lane, task, **kw)

    runner = Runner(cursor=LaneOutcome(error="You've hit your usage limit.", cls=CR.QUOTA))
    ctx = _ctx(repo, _cfg(seats=["sarah"], lanes=["cursor", "codex"]))
    content, err = CR.run_step(ctx, {"task": "add the login form", "kind": "edit"}, runner=runner, clock=clock)
    assert not err
    assert [c[0] for c in runner.calls] == ["cursor", "codex"]
    assert runner.calls[0][1] == "add the login form"
    brief = runner.calls[1][1]
    assert "began on cursor, which ran out" in brief and "The ask:\nadd the login form" in brief
    assert "  app.py  +1 -1\n  new.py  (new file)" in brief and "What is left:" in brief
    hhmm = time.strftime("%H:%M", time.localtime(clock()))
    assert f"route: edit → cursor → codex (cursor ran out {hhmm})" in content
    assert "codex did it" in content
    cool = CR.read_cooling(now=clock())
    assert cool["cursor"]["cls"] == "quota"
    assert cool["cursor"]["until"] == pytest.approx(clock() + CR.COOL_DEFAULT_S["quota"])


def test_a_cooling_lane_is_skipped_until_its_wait_ends(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R0 gate "and is skipped until its cool-down ends"
    The wait the lane named (codex: "try again in 2 hours 13 minutes") is its
    cool-down; the next step skips it and says until when; past it, it is first
    again."""
    monkeypatch.setattr(CR, "lanes_status", _ready("codex", "claude"))
    clock = _clock()
    runner = _Runner()
    ctx = _ctx(tmp_path, _cfg(seats=["sarah"], lanes=["codex", "claude"]))
    real = CR.run_harness_lane

    def fake_delegate(name, task, **kw):
        if name == "codex":
            return SimpleNamespace(error="codex harness failed: You've hit your usage limit. Try again in "
                                         "2 hours 13 minutes.", notes=[], model="gpt")
        return SimpleNamespace(error=None, text="claude did it", files_touched=[], model="sonnet")

    monkeypatch.setattr("xlii.harness.delegate.run_delegate", fake_delegate)
    content, err = CR.run_step(ctx, {"task": "t", "kind": "edit"}, runner=real, clock=clock)
    assert not err and "edit → codex → claude (codex ran out" in content
    until = CR.read_cooling(now=clock())["codex"]["until"]
    assert until == pytest.approx(clock() + 2 * 3600 + 13 * 60)
    clock.t["now"] += 60
    content, err = CR.run_step(ctx, {"task": "t2", "kind": "edit"}, runner=runner, clock=clock)
    assert [c[0] for c in runner.calls] == ["claude"]
    assert f"codex cooling until {time.strftime('%H:%M', time.localtime(until))} (quota)" in content
    clock.t["now"] = until + 1
    runner.calls.clear()
    CR.run_step(ctx, {"task": "t3", "kind": "edit"}, runner=runner, clock=clock)
    assert [c[0] for c in runner.calls] == ["codex"]


def test_a_hard_failure_ends_the_step_on_its_lane(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 4 "A lane that answers quota or throttled cools down"
    Only quota, throttled and signed out hand a step on; any other failure is
    the step's answer, with the route, and the next lane never runs."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    runner = _Runner(cursor=LaneOutcome(error="cursor-agent: prompt is too long: context limit reached"))
    content, err = CR.run_step(_ctx(tmp_path, _cfg(seats=["sarah"], lanes=["cursor", "codex"])),
                               {"task": "t", "kind": "edit"}, runner=runner, clock=_clock())
    assert err and content.startswith("delegate_harness[cursor] failed: cursor-agent: prompt is too long")
    assert "route: edit → cursor (failed)" in content
    assert [c[0] for c in runner.calls] == ["cursor"]
    assert CR.read_cooling() == {}


def test_a_signed_out_lane_hands_the_step_on_and_cools_until_cleared(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R1 gate "a lane that answers signed-out is skipped like one that ran out"
    A CLI lane whose login cannot be told is tried; when it answers signed out
    the step goes to the next lane, the receipt names it, and it cools for the
    default hour — skipped and said so — until the owner's try-it-now clears it.
    An api lane's refused key (GigAuth) is the same class."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    clock = _clock()
    ctx = _ctx(tmp_path, _cfg(seats=["sarah"], lanes=["cursor", "codex"]))
    ran: list[str] = []

    def fake_delegate(name, task, **kw):
        ran.append(name)
        if name == "cursor":
            return SimpleNamespace(error="cursor-agent: not logged in", notes=[], model="")
        return SimpleNamespace(error=None, text="codex did it", files_touched=[], model="gpt")

    monkeypatch.setattr("xlii.harness.delegate.run_delegate", fake_delegate)
    content, err = CR.run_step(ctx, {"task": "t", "kind": "edit"}, runner=CR.run_harness_lane, clock=clock)
    hhmm = time.strftime("%H:%M", time.localtime(clock()))
    until = clock() + CR.COOL_DEFAULT_S[CR.AUTH]
    back = time.strftime("%H:%M", time.localtime(until))
    assert not err and ran == ["cursor", "codex"] and "codex did it" in content
    assert f"route: edit → cursor → codex (cursor signed out {hhmm})" in content
    assert f"cursor answered signed out {hhmm}, cooling until {back}" in content
    cool = CR.read_cooling(now=clock())["cursor"]
    assert cool["cls"] == "auth" and cool["until"] == pytest.approx(until)
    assert CR.lane_record("edit", now=clock()) == {"codex": (1, 1)}  # a sign-out is not a try

    ran.clear()
    clock.t["now"] += 60
    content, err = CR.run_step(ctx, {"task": "t2", "kind": "edit"}, runner=CR.run_harness_lane, clock=clock)
    assert not err and ran == ["codex"]
    assert f"cursor cooling until {back} (signed out)" in content

    assert CR.clear_cooling("cursor") == ["cursor"]  # the pane's "try it now"
    ran.clear()
    CR.run_step(ctx, {"task": "t3", "kind": "edit"}, runner=CR.run_harness_lane, clock=clock)
    assert ran == ["cursor", "codex"]

    from xlii import chat_backend

    class Refused:
        model = "m"

        def create(self, **kw):
            raise chat_backend.GigAuth("anthropic: the key was refused (401) — invalid x-api-key")

    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: Refused())
    out = CR.run_api_lane("api:anthropic", "p", cfg=_cfg(), mode="plan", root=tmp_path)
    assert out.error and (out.cls, out.retry_after) == (CR.AUTH, None)


def test_no_lane_left_says_so(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 7 "Receipts say who did each step"
    Every lane runs out: the step is refused with each hand-off on the line."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    runner = _Runner(cursor=LaneOutcome(error="rate limited (429)", cls=CR.THROTTLED),
                     codex=LaneOutcome(error="usage limit", cls=CR.QUOTA))
    clock = _clock()
    content, err = CR.run_step(_ctx(tmp_path, _cfg(seats=["sarah"], lanes=["cursor", "codex"])),
                               {"task": "t", "kind": "tests"}, runner=runner, clock=clock)
    hhmm = time.strftime("%H:%M", time.localtime(clock()))
    assert err and content.startswith("delegate_harness: no lane left for this tests step")
    assert f"tests → cursor → codex (cursor throttled {hhmm}) → none left (codex ran out {hhmm})" in content


def test_quota_words_are_read_from_each_cli(monkeypatch):
    """source: spec proposals/coding-router.md decision 4 "Running out is learned, not forecast"
    Each CLI's own words for running out read as quota (claude's epoch is its
    wait), a plain 429 as throttled, anything else as no class."""
    now = 1_800_000_000.0
    assert CR.classify_failure(f"Claude AI usage limit reached|{int(now) + 900}", now=now) == (CR.QUOTA, 900.0)
    assert CR.classify_failure("You've hit your usage limit. Try again in 3 hours.", now=now) == (CR.QUOTA, 10800.0)
    assert CR.classify_failure("429 RESOURCE_EXHAUSTED: Quota exceeded for quota metric", now=now)[0] == CR.QUOTA
    assert CR.classify_failure("stream error: last status: 429 Too Many Requests", now=now) == (CR.THROTTLED, None)
    assert CR.classify_failure("Retry after 30s: rate limit", now=now) == (CR.THROTTLED, 30.0)
    assert CR.classify_failure("5-hour limit reached ∙ resets 3pm", now=now) == (CR.QUOTA, None)
    assert CR.classify_failure("You exceeded your current quota. Please retry in 22.5s.", now=now) == (CR.QUOTA, 22.5)
    assert CR.classify_failure("prompt is too long: context limit reached", now=now) == ("", None)


def test_signed_out_words_read_as_auth_and_xliis_own_hints_do_not():
    """source: spec proposals/coding-router.md R1 gate "a lane that answers signed-out is skipped like one that ran out"
    A CLI's or a provider's word that it is signed out reads as auth; the hint
    xlii adds to a start failure, a CLI's install hint, a context limit, a
    bare 401 and git's own auth failure do not; a spent allowance beside a
    sign-in word is still quota."""
    now = 1_800_000_000.0
    for text in ("cursor-agent: not logged in", "Error: Please log in to continue (run `codex login`)",
                 "401 Unauthorized", "API key not valid. Please pass a valid API key. (API_KEY_INVALID)",
                 "anthropic: the key was refused (401) — invalid x-api-key", "OAuth token has expired",
                 "request failed: HTTP 401"):
        assert CR.classify_failure(text, now=now) == (CR.AUTH, None), text
    for text in ("session/new timed out — is the harness logged in? run `cursor-agent login`",
                 "prompt is too long: context limit reached",
                 "codex exited 1: SyntaxError at app.py:401",
                 "fatal: Authentication failed for 'https://github.com/o/r.git/'"):
        assert CR.classify_failure(text, now=now) == ("", None), text
    assert CR.classify_failure("agy CLI not found (agy (sign in on first launch))", now=now) == (CR.UNAVAILABLE, None)
    assert CR.classify_failure("not logged in: usage limit reached for this plan", now=now)[0] == CR.QUOTA


# ------------------------------------------------------------- R1: steps and auto


def test_a_step_lane_comes_only_from_usable_lanes():
    """source: spec proposals/coding-router.md R1 gate "a step's lane is chosen only from lanes that are signed in, or not known to be signed out, and not cooling"
    A missing CLI, a signed-out api lane and a cooling lane are never chosen,
    and each is named with why."""
    rc = RouterConfig(seats=["sarah"], mode=CR.AUTO, lanes=["cursor", "api:anthropic", "claude", "codex"])
    st = [LaneStatus("cursor", False, None, None, "", "not on PATH"),
          LaneStatus("api:anthropic", True, False, None, "", "no key: ANTHROPIC_API_KEY"),
          LaneStatus("claude", True, None, 1_900_000_000.0, "quota", "/bin/claude"),
          LaneStatus("codex", True, None, None, "", "/bin/codex")]
    ch = CR.choose("plan", rc, st, step_mode="plan")
    assert ch.lanes == ["codex"]
    why = dict(ch.skipped)
    assert why["cursor"].startswith("missing") and why["api:anthropic"].startswith("signed out")
    assert why["claude"].startswith("cooling until")


def test_auto_picks_by_record_and_says_why(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R1 gate "the choice and its reason are on the receipt"
    auto: the lane with the best record on this kind of step goes first, the
    receipt line tags it and the why names the record; a kind with no record
    keeps the owner's order."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    for outcome in ("done", "done", "done"):
        CR.log_attempt(seat="sarah", kind="tests", lane="codex", outcome=outcome, now=1_799_999_000.0)
    CR.log_attempt(seat="sarah", kind="tests", lane="cursor", outcome="failed", now=1_799_999_000.0)
    CR.log_attempt(seat="sarah", kind="tests", lane="cursor", outcome="quota", now=1_799_999_000.0)
    ctx = _ctx(tmp_path, _cfg(seats=["sarah"], mode="auto", lanes=["cursor", "codex"]))
    runner = _Runner()
    content, err = CR.run_step(ctx, {"task": "run the tests", "kind": "tests"}, runner=runner, clock=_clock())
    assert not err and runner.calls[0][0] == "codex"
    assert "route: tests → codex (record 3/3)" in content
    assert "codex — record on tests steps: 3 of 3 done" in content
    assert CR.lane_record("tests", now=1_800_000_000.0) == {"codex": (4, 4), "cursor": (0, 1)}
    runner.calls.clear()
    content, _ = CR.run_step(ctx, {"task": "review it", "kind": "review"}, runner=runner, clock=_clock())
    assert runner.calls[0][0] == "cursor" and "cursor — no record on review steps yet; your order" in content


def test_a_lane_is_kept_for_its_whole_step(tmp_path, monkeypatch):
    """source: owner 2026-10-28 "per step" (proposals/coding-router.md decision 2: a lane is kept for its whole step)
    Calls that name the same step stay on the lane the step runs on, even when
    the order would now pick another; a new step chooses afresh."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    ctx = _ctx(tmp_path, _cfg(seats=["sarah"], lanes=["cursor", "codex"]))
    runner = _Runner(cursor=[LaneOutcome(error="usage limit", cls=CR.QUOTA), LaneOutcome(text="cursor did it")])
    CR.run_step(ctx, {"task": "part one", "kind": "edit", "step": "login"}, runner=runner, clock=_clock())
    CR.clear_cooling("cursor")                         # cursor is back
    runner.calls.clear()
    content, _ = CR.run_step(ctx, {"task": "part two", "kind": "edit", "step": "login"}, runner=runner,
                             clock=_clock())
    assert [c[0] for c in runner.calls] == ["codex"] and "edit → codex (kept)" in content
    runner.calls.clear()
    CR.run_step(ctx, {"task": "other", "kind": "edit"}, runner=runner, clock=_clock())
    assert [c[0] for c in runner.calls] == ["cursor"]


def test_a_kept_lane_lasts_its_turn_and_its_settings(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R2 gate "A set row always wins"
    In a /chat room a step's kept lane lasts the turn only: the next turn with
    the same step name chooses afresh. A routing change mid-turn lets the new
    prefer row win over the lane the step was kept on."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"])
    runner = _Runner(cursor=[LaneOutcome(error="usage limit", cls=CR.QUOTA), LaneOutcome(text="cursor did it")])
    turn = _ctx(tmp_path, cfg, room="sarah")
    CR.run_step(turn, {"task": "one", "kind": "tests", "step": "tests"}, runner=runner, clock=_clock())
    assert [c[0] for c in runner.calls] == ["cursor", "codex"]
    CR.clear_cooling("cursor")
    runner.calls.clear()
    content, _ = CR.run_step(turn, {"task": "two", "kind": "tests", "step": "tests"}, runner=runner,
                             clock=_clock())
    assert [c[0] for c in runner.calls] == ["codex"] and "tests → codex (kept)" in content
    runner.calls.clear()
    turn = _ctx(tmp_path, cfg, room="sarah")                 # the owner's next message
    content, _ = CR.run_step(turn, {"task": "three", "kind": "tests", "step": "tests"}, runner=runner,
                             clock=_clock())
    assert [c[0] for c in runner.calls] == ["cursor"] and "(kept)" not in content
    cfg.coding_router = {"seats": ["sarah"], "mode": "fine-tune", "lanes": ["cursor", "codex"],
                         "prefer": {"tests": ["codex"]}}
    runner.calls.clear()
    content, _ = CR.run_step(turn, {"task": "four", "kind": "tests", "step": "tests"}, runner=runner,
                             clock=_clock())
    assert [c[0] for c in runner.calls] == ["codex"] and "tests → codex (preferred)" in content


def test_a_house_run_keeps_a_step_lane_across_its_turns(tmp_path, monkeypatch):
    """source: owner 2026-10-28 "per step" (proposals/coding-router.md decision 2: a lane is kept for its whole step)
    Inside a house run a step's kept lane holds for the run, whichever turn
    names the step again; the run's end lets it go."""
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"])
    runner = _Runner(cursor=[LaneOutcome(error="usage limit", cls=CR.QUOTA), LaneOutcome(text="cursor did it")])
    CR.begin_run("sarah")
    CR.run_step(_ctx(tmp_path, cfg), {"task": "one", "kind": "edit", "step": "login"}, runner=runner,
                clock=_clock())
    CR.clear_cooling("cursor")
    runner.calls.clear()
    content, _ = CR.run_step(_ctx(tmp_path, cfg), {"task": "two", "kind": "edit", "step": "login"},
                             runner=runner, clock=_clock())
    assert [c[0] for c in runner.calls] == ["codex"] and "edit → codex (kept)" in content
    CR.end_run("sarah")
    runner.calls.clear()
    CR.begin_run("sarah")
    CR.run_step(_ctx(tmp_path, cfg), {"task": "three", "kind": "edit", "step": "login"}, runner=runner,
                clock=_clock())
    CR.end_run("sarah")
    assert [c[0] for c in runner.calls] == ["cursor"]


def test_a_kind_sets_the_step_mode_and_api_lanes_never_edit(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 2 "An ask is split into steps — plan, edit, tests, review"
    A plan step with no mode runs read-only (plan), and may go to an api lane;
    an edit step (mode agent) never does — an api lane answers in text."""
    monkeypatch.setattr(CR, "lanes_status", _ready("api:anthropic", "codex"))
    ctx = _ctx(tmp_path, _cfg(seats=["sarah"], lanes=["api:anthropic", "codex"]))
    runner = _Runner(**{"api:anthropic": LaneOutcome(text="the plan", usd=0.04, model="claude-x")})
    content, _ = CR.run_step(ctx, {"task": "plan the login", "kind": "plan"}, runner=runner, clock=_clock())
    assert runner.calls[0][0] == "api:anthropic" and runner.calls[0][2]["mode"] == "plan"
    assert content.startswith("[api:anthropic · claude-x]") and "route: plan → api:anthropic ($0.04)" in content
    runner.calls.clear()
    content, _ = CR.run_step(ctx, {"task": "write it", "kind": "edit"}, runner=runner, clock=_clock())
    assert [c[0] for c in runner.calls] == ["codex"] and runner.calls[0][2]["mode"] == "agent"
    assert "api:anthropic an API lane answers in text" in content


def test_a_house_run_carries_every_step_on_its_route(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 7 "plan → api:claude ($0.04) · edit → cursor (preferred) → codex (cursor ran out 14:20) · tests → codex"
    A house run's steps join into the run's route, in order; a /chat room's
    steps are on each result only."""
    from xlii.farm import JobResult, route_line

    monkeypatch.setattr(CR, "lanes_status", _ready("api:anthropic", "cursor", "codex"))
    clock = _clock()
    cfg = _cfg(seats=["sarah"], mode="fine-tune", lanes=["cursor", "codex", "api:anthropic"],
               prefer={"plan": ["api:anthropic"], "edit": ["cursor"], "tests": ["codex"]})
    runner = _Runner(**{"api:anthropic": LaneOutcome(text="p", usd=0.04),
                        "cursor": LaneOutcome(error="usage limit", cls=CR.QUOTA)})
    CR.begin_run("sarah")
    ctx = _ctx(tmp_path, cfg)
    for kind in ("plan", "edit", "tests"):
        CR.run_step(ctx, {"task": kind, "kind": kind}, runner=runner, clock=clock)
    CR.run_step(_ctx(tmp_path, cfg, room="sarah"), {"task": "x", "kind": "tests"}, runner=runner, clock=clock)
    hhmm = time.strftime("%H:%M", time.localtime(clock()))
    route = CR.end_run("sarah")
    assert route == (f"plan → api:anthropic (preferred; $0.04) · edit → cursor (preferred) → codex "
                     f"(cursor ran out {hhmm}) · tests → codex (preferred)")
    r = JobResult.from_dict(JobResult(id="h-1", status="done", node="n", job="explore", route=route).to_dict())
    assert r.route == route and route_line(r) == f"route: {route}"


def test_a_house_ticket_files_its_route_on_the_board(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R0 gate "the receipt names both lanes"
    A sarah ticket whose turn takes a routed step files the step's route on its
    result and on the board's done receipt."""
    import json

    from tests.test_seat_run import _cfg as seat_cfg
    from tests.test_seat_run import _roster as seat_roster
    from tests.test_seat_run import _ticket
    from xlii.job_board import JobBoard
    from xlii.seat_run import run_seat_ticket

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setattr(CR, "lanes_status", _ready("cursor", "codex"))
    seat_roster({"sarah": {"cap": "worker", "hire": "read", "brain": "pool", "conductor": True}})
    cfg = seat_cfg(tmp_path)
    cfg.coding_router = {"seats": ["sarah"], "lanes": ["cursor", "codex"]}
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="sarah", task="add the login form")
    board.post(ticket)
    runner = _Runner(cursor=LaneOutcome(error="usage limit reached", cls=CR.QUOTA))
    clock = _clock()

    def oneshot(persona, task, **kw):
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        ctx = _ctx(tmp_path, kw["cfg"], seat=agent.session.seat_name)       # the seat's own tool call
        CR.run_step(ctx, {"task": task, "kind": "edit"}, runner=runner, clock=clock)
        return "Done: the login form is in."

    result = run_seat_ticket(ticket, cfg, board=board, oneshot=oneshot)
    hhmm = time.strftime("%H:%M", time.localtime(clock()))
    assert result.status == "done" and result.route == f"edit → cursor → codex (cursor ran out {hhmm})"
    on_disk = json.loads((tmp_path / "board" / "done" / f"{ticket.id}.json").read_text())
    assert on_disk["route"] == result.route


# ---------------------------------------------------------- R2: fine-tune and limits


def test_a_prefer_row_always_wins_and_auto_decides_the_rest():
    """source: spec proposals/coding-router.md R2 gate "A set row always wins … auto still decides kinds with no row"
    The owner's row for tests beats a better record; a kind with no row goes by
    the record; a cooling preferred lane falls to auto, named with why."""
    rec = {"codex": (5, 5), "cursor": (0, 3)}
    rc = RouterConfig(seats=["sarah"], mode=CR.FINE_TUNE, lanes=["cursor", "codex"], prefer={"tests": ["cursor"]})
    st = [LaneStatus("cursor", True, True), LaneStatus("codex", True, True)]
    ch = CR.choose("tests", rc, st, record=rec)
    assert ch.lanes == ["cursor", "codex"] and ch.tags["cursor"] == "preferred"
    assert CR.choose("edit", rc, st, record=rec).lanes == ["codex", "cursor"]
    st_cool = [LaneStatus("cursor", True, True, 1_900_000_000.0, "quota"), LaneStatus("codex", True, True)]
    ch = CR.choose("tests", rc, st_cool, record=rec)
    assert ch.lanes == ["codex"] and ch.skipped[0][0] == "cursor"


def test_past_the_api_cap_no_api_lane_runs(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R2 gate "past the cap no API lane is used"
    Today's router spend on the brain ledger is past the cap: the plan goes to
    the next lane and the api lane never runs."""
    from xlii.brain_ledger import append_lines

    monkeypatch.setattr(CR, "lanes_status", _ready("api:anthropic", "codex"))
    clock = _clock(time.time())
    append_lines([{"ts": clock(), "surface": "router", "agent": "sarah", "brain": "gig:anthropic",
                   "model": "m", "role": "lane", "in": 10, "cached": 0, "out": 10, "usd": 1.2},
                  {"ts": clock(), "surface": "face", "agent": "mojo", "brain": "home",
                   "model": "m", "role": "orch", "in": 10, "cached": 0, "out": 10, "usd": 50.0}])
    assert CR.api_spent_today() == pytest.approx(1.2)
    cfg = _cfg(seats=["sarah"], lanes=["api:anthropic", "codex"], limits={"api_usd_per_day": 1.0})
    runner = _Runner()
    content, err = CR.run_step(_ctx(tmp_path, cfg), {"task": "plan", "kind": "plan"}, runner=runner, clock=clock)
    assert not err and [c[0] for c in runner.calls] == ["codex"]
    assert "api:anthropic past today's API cap ($1.20 of $1.00)" in content


def test_ask_before_api_asks_the_owner_and_never_a_ticket(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R2 gate "past the cap no API lane is used (or the owner is asked)"
    With ask before API on, the owner's yes runs the api lane (past the cap
    too), a no skips it; a background ticket is not asked and skips it by name."""
    from tests.helpers import FakeConsole
    from xlii import tools

    monkeypatch.setattr(CR, "lanes_status", _ready("api:anthropic", "codex"))
    monkeypatch.setattr(CR, "api_spent_today", lambda **kw: 5.0)
    cfg = _cfg(seats=["sarah"], lanes=["api:anthropic", "codex"],
               limits={"api_usd_per_day": 1.0, "ask_before_api": True})
    asked = []
    for answer, ran in (("y", "api:anthropic"), ("n", "codex")):
        monkeypatch.setattr(tools, "_confirm", lambda prompt, a=answer: asked.append(prompt) or a)
        runner = _Runner()
        content, _ = CR.run_step(_ctx(tmp_path, cfg, console=FakeConsole()), {"task": "p", "kind": "plan"},
                                 runner=runner, clock=_clock())
        assert runner.calls[0][0] == ran
    assert "past the $1.00 cap" in asked[0] and "api:anthropic the owner said no" in content
    asked.clear()
    runner = _Runner()
    content, _ = CR.run_step(_ctx(tmp_path, cfg, console=FakeConsole(), owner_absent="a background seat ticket"),
                             {"task": "p", "kind": "plan"}, runner=runner, clock=_clock())
    assert asked == [] and runner.calls[0][0] == "codex"
    assert "no owner present (a background seat ticket)" in content


def test_yolo_answers_the_api_ask_only_under_the_cap(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R2 gate "past the cap no API lane is used (or the owner is asked)"
    With ask before API on, yolo is the owner's standing yes while today's
    spend is under the cap; past the cap the owner is still asked (a no skips
    the lane), and with no console the api lane is skipped by name."""
    from tests.helpers import FakeConsole
    from xlii import tools

    monkeypatch.setattr(CR, "lanes_status", _ready("api:anthropic"))
    cfg = _cfg(seats=["sarah"], lanes=["api:anthropic"],
               limits={"api_usd_per_day": 1.0, "ask_before_api": True})
    asked = []
    monkeypatch.setattr(tools, "_confirm", lambda prompt: asked.append(prompt) or "n")
    monkeypatch.setattr(CR, "api_spent_today", lambda **kw: 0.5)
    runner = _Runner()
    _content, err = CR.run_step(_ctx(tmp_path, cfg, console=FakeConsole(), yolo=True),
                                {"task": "p", "kind": "plan"}, runner=runner, clock=_clock())
    assert not err and asked == [] and [c[0] for c in runner.calls] == ["api:anthropic"]
    monkeypatch.setattr(CR, "api_spent_today", lambda **kw: 5.0)
    runner = _Runner()
    content, err = CR.run_step(_ctx(tmp_path, cfg, console=FakeConsole(), yolo=True),
                               {"task": "p", "kind": "plan"}, runner=runner, clock=_clock())
    assert err and runner.calls == [] and len(asked) == 1 and "past the $1.00 cap" in asked[0]
    assert "api:anthropic the owner said no" in content
    asked.clear()
    content, err = CR.run_step(_ctx(tmp_path, cfg, yolo=True), {"task": "p", "kind": "plan"},
                               runner=runner, clock=_clock())
    assert err and runner.calls == [] and asked == [] and "no console is attached" in content


def test_an_api_lane_is_one_plain_call_on_the_ledger(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md "the lanes" (api:<provider>, a plain brain call through the gig's backend)
    One call to the gig's backend with the task; its spend priced by the
    provider's rates and written on the brain ledger as the router's; a quota
    answer names its class and wait."""
    from xlii import chat_backend
    from xlii.brain_ledger import read_lines

    sent = []

    class Backend:
        model = "claude-x"
        pricing = {"input_per_million": 3.0, "output_per_million": 15.0}

        def create(self, **kw):
            sent.append(kw)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="the plan"))],
                                   usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=2000))

    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: Backend())
    out = CR.run_api_lane("api:anthropic", "plan the login", cfg=_cfg(), mode="plan", root=tmp_path,
                          seat="sarah", kind="plan")
    assert out.text == "the plan" and out.usd == pytest.approx(0.033)
    assert sent[0]["model"] == "claude-x" and sent[0]["messages"][1]["content"].startswith("plan the login")
    line = [r for r in read_lines(0, nodes=False) if r.get("surface") == "router"][-1]
    assert (line["agent"], line["brain"], line["in"], line["out"]) == ("sarah", "gig:anthropic", 1000, 2000)

    class Spent(Backend):
        def create(self, **kw):
            raise chat_backend.GigQuota("anthropic: quota spent (429)", retry_after=120.0)

    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: Spent())
    out = CR.run_api_lane("api:anthropic", "p", cfg=_cfg(), mode="plan", root=tmp_path)
    assert (out.cls, out.retry_after) == (CR.QUOTA, 120.0) and out.error


def test_an_api_lane_prices_cache_reads_and_cache_storage_like_the_agent_loop(tmp_path, monkeypatch):
    """source: invariant an api lane's call is priced as CallStats.absorb_usage prices the agent loop's (cached share at the cached rate, a claimed explicit cache's storage at the storage rate), and the ledger row and the day's API cap carry it
    A gemini_native-shaped answer (usage_to_openai) with 8,000 of 10,000 prompt
    tokens served from an explicit cache and 8,000 token-hours of its storage
    claimed: the lane's dollars, the ledger row's cached count and the day's
    spend the cap reads all include both."""
    from xlii import chat_backend
    from xlii.brain_ledger import read_lines
    from xlii.gemini_native import usage_to_openai

    usage = usage_to_openai({"promptTokenCount": 10_000, "cachedContentTokenCount": 8_000,
                             "candidatesTokenCount": 800, "thoughtsTokenCount": 200},
                            storage_token_hours=8_000.0)

    class Backend:
        model = "gemini-x"
        pricing = {"input_per_million": 2.0, "output_per_million": 12.0, "cached_input_per_million": 0.2,
                   "cache_storage_per_million_hour": 4.5}

        def create(self, **kw):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="looks fine"))],
                                   usage=usage)

    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: Backend())
    out = CR.run_api_lane("api:gemini", "review the diff", cfg=_cfg(), mode="ask", root=tmp_path,
                          seat="sarah", kind="review")
    # 2,000 fresh at $2 + 8,000 cached at $0.2 + 1,000 out at $12 + 8,000 token-hours at $4.5
    want = 0.004 + 0.0016 + 0.012 + 0.036
    assert out.text == "looks fine" and out.usd == pytest.approx(want)
    (line,) = [r for r in read_lines(0, nodes=False) if r.get("surface") == "router"]
    assert (line["brain"], line["role"], line["step"]) == ("gig:gemini", "lane", "review")
    assert (line["in"], line["cached"], line["out"], line["thoughts"]) == (10_000, 8_000, 1_000, 200)
    assert line["usd"] == pytest.approx(want)
    assert CR.api_spent_today() == pytest.approx(want)


# --------------------------------------------------------------- the switch, the doors


def _roster(tmp_path, **seats):
    import json

    path = tmp_path / "config" / "roster.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"v": 1, "max_open_house_jobs": 4, "seats": seats}))


def test_the_switch_takes_conductor_seats_only(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 1 "sarah only, a switch … /seat edit sarah --router on"
    /seat edit on a conductor seat switches the router on (seeding the agent
    CLIs found here as lanes) and off again, keeping the settings; a seat that
    is not a conductor is refused and nothing is written."""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.roster import _seat_handler

    _roster(tmp_path, sarah={"persona": "sarah", "conductor": True}, newton={"persona": "newton"})
    bin_ = tmp_path / "codex-bin"
    bin_.write_text("")
    monkeypatch.setenv("XLII_CODEX_BIN", str(bin_))
    monkeypatch.setattr(CR, "SEED_ORDER", ("codex", "cursor"))
    monkeypatch.setenv("XLII_CURSOR_AGENT_BIN", str(tmp_path / "absent"))
    cfg = _cfg()
    state = SimpleNamespace(cfg=cfg)
    console = FakeConsole()
    assert _seat_handler("/seat edit newton --router on", {"console": console, "state": state}) is True
    assert "not a conductor" in console.text and cfg.coding_router == {}
    console = FakeConsole()
    _seat_handler("/seat edit sarah --router on", {"console": console, "state": state})
    assert cfg.coding_router["seats"] == ["sarah"] and cfg.coding_router["lanes"] == ["codex"]
    assert CR.router_on(cfg, "sarah") and "router on for sarah" in console.text
    _seat_handler("/seat edit sarah --router off", {"console": FakeConsole(), "state": state})
    assert not CR.router_on(cfg, "sarah") and cfg.coding_router["lanes"] == ["codex"]


def test_the_settings_flags_are_checked_before_anything_is_saved(tmp_path):
    """source: spec proposals/coding-router.md decision 5 "The config (coding_router in config.json; both doors write it)"
    Mode, lanes, prefer rows, the cap and ask-before-API go into the one
    section; a lane xlii does not drive is refused and the file is untouched."""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.roster import _seat_handler

    _roster(tmp_path, sarah={"persona": "sarah", "conductor": True})
    cfg = _cfg(seats=["sarah"])
    state = SimpleNamespace(cfg=cfg)
    _seat_handler('/seat edit sarah --router-mode fine-tune --router-lanes cursor,codex,api:anthropic '
                  '--router-prefer "tests=codex;plan=api:anthropic" --router-cap 3.00 --router-ask on',
                  {"console": FakeConsole(), "state": state})
    assert cfg.coding_router == {
        "seats": ["sarah"], "mode": "fine-tune", "lanes": ["cursor", "codex", "api:anthropic"],
        "prefer": {"tests": ["codex"], "plan": ["api:anthropic"]},
        "limits": {"api_usd_per_day": 3.0, "ask_before_api": True}}
    saves = cfg.saves
    console = FakeConsole()
    _seat_handler("/seat edit sarah --router-mode auto --router-lanes cursor,notacli",
                  {"console": console, "state": state})
    assert "'notacli' is not a lane" in console.text
    assert cfg.saves == saves and cfg.coding_router["mode"] == "fine-tune"
    _seat_handler("/seat edit sarah --router-prefer tests=", {"console": FakeConsole(), "state": state})
    assert cfg.coding_router["prefer"] == {"plan": ["api:anthropic"]}


def test_kimi_is_a_lane_with_no_local_harness_file():
    """source: spec proposals/credit-sitting.md target 1 (kimi a built-in router lane; the owner's /seat edit --router-lanes …,kimi was refused 2026-10-31)
    plan_change accepts --router-lanes kimi from any desk — no .xlii/harness.local.py needed — and saves nothing."""
    cfg = _cfg()
    rc, _notes = CR.plan_change(cfg, {"lanes": ["kimi"]})
    assert "kimi" in rc.lanes
    assert getattr(cfg, "saves", 0) == 0


def test_a_seat_the_router_is_on_for_can_always_be_switched_off(tmp_path):
    """source: spec proposals/coding-router.md decision 1 "off until the owner turns it on (`/seat edit sarah --router on`, or the pane)"
    A seat since removed from the roster still takes --router off and the
    settings flags; switching a seat on still needs a conductor; /seat rm of a
    seat the router is on for switches it off."""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.roster import _seat_handler

    _roster(tmp_path)
    cfg = _cfg(seats=["sarah"], lanes=["cursor"])
    state = SimpleNamespace(cfg=cfg)
    console = FakeConsole()
    _seat_handler("/seat edit sarah --router-mode auto --router-clear all", {"console": console, "state": state})
    assert cfg.coding_router["mode"] == "auto" and CR.router_on(cfg, "sarah")
    _seat_handler("/seat edit sarah --router off", {"console": FakeConsole(), "state": state})
    assert not CR.router_on(cfg, "sarah") and cfg.coding_router["lanes"] == ["cursor"]
    console = FakeConsole()
    _seat_handler("/seat edit sarah --router on", {"console": console, "state": state})
    assert "no seat 'sarah'" in console.text and not CR.router_on(cfg, "sarah")
    _roster(tmp_path, sarah={"persona": "sarah", "conductor": True}, newton={"persona": "newton"})
    _seat_handler("/seat edit sarah --router on", {"console": FakeConsole(), "state": state})
    assert CR.router_on(cfg, "sarah")
    saves = cfg.saves
    _seat_handler("/seat rm newton", {"console": FakeConsole(), "state": state})
    assert cfg.saves == saves
    console = FakeConsole()
    _seat_handler("/seat rm sarah", {"console": console, "state": state})
    assert not CR.router_on(cfg, "sarah") and "the coding router is off for sarah" in console.text


def test_lane_status_reads_found_signed_in_cooling_and_missing(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 6 "each lane as found, signed in, cooling down until when, or missing"
    A CLI on PATH with a login file is signed in, one with no evidence is
    found (cannot tell), an absent one is missing, a gig with no key is signed
    out, and a cooled lane says until when."""
    from xlii.project_paths import user_home

    for env in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME",
                "CURSOR_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    for name, env in (("claude", "XLII_CLAUDE_BIN"), ("codex", "XLII_CODEX_BIN")):
        b = tmp_path / name
        b.write_text("")
        monkeypatch.setenv(env, str(b))
    monkeypatch.setenv("XLII_CURSOR_AGENT_BIN", str(tmp_path / "absent"))
    creds = user_home() / ".claude" / ".credentials.json"
    creds.parent.mkdir(parents=True, exist_ok=True)
    creds.write_text("{}")
    try:
        cfg = _cfg(seats=["sarah"], lanes=["claude", "codex", "cursor", "api:anthropic"])
        cfg.gigwork = {"providers": {"anthropic": {"kind": "openai_compat", "base_url": "https://a.test/v1",
                                                   "api_key_env": "ROUTER_TEST_NO_SUCH_KEY", "model": "m"}}}
        now = time.time()
        CR.cool_lane("codex", CR.THROTTLED, 300, now=now)
        got = {s.lane: s for s in CR.lanes_status(cfg, now=now)}
        assert got["claude"].state == "ready" and got["claude"].signed_in is True
        assert got["codex"].state == "cooling" and got["codex"].signed_in is None
        assert got["codex"].cooling_until == pytest.approx(now + 300)
        assert got["cursor"].state == "missing" and not got["cursor"].usable
        assert got["api:anthropic"].state == "signed out"
        assert got["api:anthropic"].to_dict()["detail"] == "no key: ROUTER_TEST_NO_SUCH_KEY"
        lines = CR.show_lines(cfg, "sarah")
        assert lines[0].startswith("  router: on · mode availability") and "claude signed in" in lines[1]
        assert CR.show_lines(cfg, "newton") == ["  router: off  (/seat edit newton --router on)"]
    finally:
        creds.unlink()


def _git_repo(root: Path) -> None:
    def git(*a):
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                       check=True, capture_output=True)

    git("init", "-q")
    (root / "app.py").write_text("print('start')\n")
    git("add", "app.py")
    git("commit", "-q", "-m", "start")


def test_the_cap_counts_every_turn_on_the_api_lanes_key(tmp_path):
    """source: owner 2026-10-29 "the api gigworker she has will be on that free $50 balance"
    sarah's own turns on a row that bills the api lane's key count against the
    cap; a row on another key (the home brain) and the face's turns do not."""
    from xlii.brain_ledger import append_lines

    row = {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1", "model": "m"}
    cfg = _cfg(seats=["sarah"], lanes=["api:credits-worker", "codex"], limits={"api_usd_per_day": 15.0})
    cfg.gigwork = {"providers": {
        "credits": dict(row, api_key_env="CREDITS_KEY"),
        "credits-worker": dict(row, api_key_env="CREDITS_KEY"),
        "claude": dict(row, api_key_env="ANTHROPIC_API_KEY"),
    }}
    rc = CR.load_config(cfg)
    assert CR.key_brains(cfg, rc) == {"gig:credits", "gig:credits-worker"}
    now = time.time()

    def line(surface, brain, usd):
        return {"ts": now, "surface": surface, "agent": "sarah", "brain": brain, "model": "m",
                "role": "orch", "in": 1, "cached": 0, "out": 1, "usd": usd}

    append_lines([line("router", "gig:credits-worker", 1.0), line("seat", "gig:credits", 2.5),
                  line("face", "gig:claude", 40.0), line("seat", "gig:credits", None)])
    assert CR.api_spent_today(now=now) == pytest.approx(1.0)
    assert CR.api_spent_today(now=now, cfg=cfg, rc=rc) == pytest.approx(3.5)


def test_an_unavailable_lane_hands_the_step_on_and_cools_for_ten_minutes(tmp_path, monkeypatch):
    """source: live 2026-11-01 — claude timed out on ACP initialize (b23) and grok failed to spawn xlii-deep-contexts MCP before any edit
    A start failure (ACP initialize timeout, MCP spawn error, missing CLI) reads
    as unavailable, cools the lane for 600s, and hands the step to the next lane."""
    now = 1_800_000_000.0
    assert CR.classify_failure("timeout/no response for initialize", now=now) == (CR.UNAVAILABLE, None)
    assert CR.classify_failure("grok: xlii-deep-contexts MCP spawn error", now=now) == (CR.UNAVAILABLE, None)
    assert CR.classify_failure("claude CLI not found (install Claude Code)", now=now) == (CR.UNAVAILABLE, None)
    assert CR.classify_failure("cursor harness failed to launch: FileNotFoundError", now=now) == (CR.UNAVAILABLE, None)
    assert CR.classify_failure("error: unknown command 'acp'", now=now) == (CR.UNAVAILABLE, None)
    assert CR.classify_failure("tests failed: FileNotFoundError: No such file or directory: 'data.csv'") == ("", None)
    assert CR.classify_failure("ruff: error: unknown command 'lint'") == ("", None)

    repo = tmp_path / "repo"
    repo.mkdir()
    _git_repo(repo)
    monkeypatch.setattr(CR, "lanes_status", _ready("claude", "codex"))
    clock = _clock(now)
    runner = _Runner(claude=LaneOutcome(error="timeout/no response for initialize", cls=CR.UNAVAILABLE))
    ctx = _ctx(repo, _cfg(seats=["sarah"], lanes=["claude", "codex"]))
    content, err = CR.run_step(ctx, {"task": "fix the bug", "kind": "edit"}, runner=runner, clock=clock)
    assert not err
    assert [c[0] for c in runner.calls] == ["claude", "codex"]
    hhmm = time.strftime("%H:%M", time.localtime(now))
    assert f"route: edit → claude → codex (claude could not start {hhmm})" in content
    assert "began on claude, which could not start" in runner.calls[1][1]
    cool = CR.read_cooling(now=now)
    assert cool["claude"]["cls"] == CR.UNAVAILABLE
    assert cool["claude"]["until"] == pytest.approx(now + 600.0)


def test_a_start_failure_after_files_were_touched_ends_the_step(tmp_path, monkeypatch):
    """source: invariant a lane that touched the work tree before failing never hands the step on as a start failure
    If the first lane dirtied the git tree and then returned an unavailable-class
    error, the step ends as a failure on that lane with no cooling."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git_repo(repo)
    monkeypatch.setattr(CR, "lanes_status", _ready("claude", "codex"))
    clock = _clock()

    class TouchingRunner(_Runner):
        def __call__(self, lane, task, **kw):
            if lane == "claude":
                (repo / "app.py").write_text("print('touched')\n")
            return super().__call__(lane, task, **kw)

    runner = TouchingRunner(claude=LaneOutcome(error="timeout/no response for initialize", cls=CR.UNAVAILABLE))
    ctx = _ctx(repo, _cfg(seats=["sarah"], lanes=["claude", "codex"]))
    content, err = CR.run_step(ctx, {"task": "fix the bug", "kind": "edit"}, runner=runner, clock=clock)
    assert err
    assert "route: edit → claude (failed)" in content
    assert [c[0] for c in runner.calls] == ["claude"]
    assert CR.read_cooling(now=clock()) == {}


def test_an_api_lane_passes_32000_or_the_rows_max_tokens_to_create(tmp_path, monkeypatch):
    """source: invariant run_api_lane asks for the gig row's max_tokens when set, else API_MAX_TOKENS (32000)
    A backend with max_tokens=None gets 32000; one with max_tokens=20000 gets 20000."""
    from xlii import chat_backend

    sent: list[dict] = []

    class Backend:
        model = "claude-x"
        pricing = None
        max_tokens = None

        def create(self, **kw):
            sent.append(kw)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))], usage=None)

    b = Backend()
    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: b)
    CR.run_api_lane("api:anthropic", "plan it", cfg=_cfg(), mode="plan", root=tmp_path)
    assert sent[-1]["max_tokens"] == 32000
    assert "stream" not in sent[-1]

    b.max_tokens = 20000
    CR.run_api_lane("api:anthropic", "plan it", cfg=_cfg(), mode="plan", root=tmp_path)
    assert sent[-1]["max_tokens"] == 20000
    assert "stream" not in sent[-1]


def test_an_api_lane_names_a_cut_answer_and_streams_past_nonstreaming_cap(tmp_path, monkeypatch):
    """source: live 2026-11-01 — an api lane plan cut at max_tokens must say so and stream when past anthropic's non-streaming cap
    A non-streamed cut answer ends with 'cut at 32000 tokens'; an anthropic_native
    backend whose nonstreaming_cap is below the ask is called with stream=True,
    joins chunk deltas, and appends 'cut at N tokens' when stopped on max_tokens."""
    from xlii import chat_backend

    class CutBackend:
        model = "claude-x"
        pricing = None

        def create(self, **kw):
            choice = SimpleNamespace(message=SimpleNamespace(content="half a plan"), finish_reason="length")
            return SimpleNamespace(choices=[choice], usage=None)

    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: CutBackend())
    out = CR.run_api_lane("api:anthropic", "plan it", cfg=_cfg(), mode="plan", root=tmp_path)
    assert out.text == "half a plan\ncut at 32000 tokens"
    assert out.text.endswith("cut at 32000 tokens")

    sent: list[dict] = []

    class StreamBackend:
        kind = "anthropic_native"
        model = "claude-opus-5-5"
        pricing = {"input_per_million": 4.0, "output_per_million": 20.0}
        max_tokens = 25000
        nonstreaming_cap = staticmethod(lambda model: 21333)

        def create(self, **kw):
            sent.append(kw)
            return iter([
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="step 1\n"),
                                                         finish_reason=None)], usage=None),
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="step 2"),
                                                         finish_reason="max_tokens")], usage=None),
                SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=500, completion_tokens=1000)),
            ])

    monkeypatch.setattr(chat_backend, "resolve_gig_backend", lambda cfg, name: StreamBackend())
    out = CR.run_api_lane("api:anthropic", "plan it", cfg=_cfg(), mode="plan", root=tmp_path)
    assert sent[-1]["stream"] is True and sent[-1]["max_tokens"] == 25000
    assert out.text == "step 1\nstep 2\ncut at 25000 tokens"
    assert out.usd == pytest.approx(0.022)

