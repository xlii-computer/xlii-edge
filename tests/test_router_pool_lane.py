"""The coding router's pool lane (proposals/coding-router.md R4): xlii's own
worker on the xAI key pool, as a lane a conductor's steps can run on.

The owner, 2026-12-06: "now that we have the xai working again. we should use
it as workers. the original swarm idea. give sarah a fleet of em." A harness
lane runs its own tools with no xlii gate, so on a ticket it needs the owner's
harness grant. The pool's worker runs xlii's own gated tools, so it needs
none: it stops only where the turn's own write locks do. Fakes only — no xAI
call is made."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

import xlii.tools as tools_mod
from tests.test_coding_router import _cfg, _clock, _ready, _router_state, _Runner  # noqa: F401 — fixture
from xlii import coding_router as CR
from xlii import harness_grants as hg
from xlii.agent_stats import CallStats
from xlii.coding_router import LaneOutcome, RouterConfigError
from xlii.mode_controller import codex_agent_refusal, mediated_writer_refusal

TICKET = tools_mod.OWNER_ABSENT_TICKET
SEAT_GUARD = codex_agent_refusal(None, None, seat_guard=True)


def _ctx(tmp_path, cfg, *, owner_absent="", locks="", emit=None, **over):
    return SimpleNamespace(
        cfg=cfg, seat_name="sarah", seat_room="", console=None, yolo=False, owner_absent=owner_absent,
        codex_agent_refusal=locks, spend_ticket="t-a", harness_grant="", harness_away="", emit_door=emit,
        project=SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii"), **over)


def _step(ctx, runner, **args):
    return CR.run_step(ctx, {"task": "write core.js", "kind": "edit", **args}, runner=runner, clock=_clock())


# ------------------------------------------------------------------ the lane

def test_pool_is_a_lane_the_owner_can_name_and_its_status_opens_no_vault():
    """source: spec proposals/coding-router.md R4 (the lane is named pool; its status counts keys[] and never resolves a key)"""
    assert CR.check_lane("pool") == "pool" and CR.is_pool_lane("pool") and CR.spends_api("pool")
    assert not CR.is_api_lane("pool") and CR.spends_api("api:anthropic") and not CR.spends_api("codex")
    with pytest.raises(RouterConfigError, match="or pool \\(xlii's own worker on the xAI key pool\\)"):
        CR.check_lane("pools!")

    class Keys(SimpleNamespace):
        def key_pairs(self):                       # resolving a key unlocks the vault: the status must not
            raise AssertionError("the status opened the keys")

        def get_model_for_role(self, role):
            return "grok-4.7"

    st = CR.lane_status("pool", Keys(keys=[{"vault_ref": "a"}, {"vault_ref": "b"}]), cooling={})
    assert (st.state, st.detail) == ("ready", "2 xAI keys · grok-4.7")
    st = CR.lane_status("pool", Keys(keys=[]), cooling={})
    assert st.state == "signed out" and "no xAI key in keys[]" in st.detail


# ------------------------------------------------- what stops it, and what does not

def test_a_ticket_with_no_grant_runs_its_edit_step_on_the_pool(tmp_path, monkeypatch):
    """source: owner 2026-12-06 "we should use it as workers. the original swarm idea. give sarah a fleet of em"
    On a house ticket with no harness grant the outside harnesses are left
    out by name, the pool's worker edits, and no rerun is offered."""
    monkeypatch.setattr(CR, "lanes_status", _ready("kimi", "pool"))
    runner, emitted = _Runner(), []
    cfg = _cfg(seats=["sarah"], lanes=["kimi", "pool"])
    content, is_error = _step(_ctx(tmp_path, cfg, owner_absent=TICKET, locks=SEAT_GUARD, emit=emitted.append), runner)
    assert not is_error, content
    assert [(lane, kw["mode"], kw["permission"]) for lane, _t, kw in runner.calls] == [("pool", "agent", "allow")]
    assert "kimi an outside harness edits only with the owner present or under their harness grant" in content
    assert emitted == []


def test_the_turns_own_write_locks_still_stop_the_pools_writer(tmp_path, monkeypatch):
    """source: invariant a mediated writer is stopped by every lock on what the turn may write, and by nothing else"""
    assert mediated_writer_refusal(SimpleNamespace(codex_agent_refusal="")) == ""
    assert mediated_writer_refusal(SimpleNamespace(codex_agent_refusal=SEAT_GUARD)) == ""
    assert "read-only mode" in mediated_writer_refusal(SimpleNamespace(codex_agent_refusal="", plan_mode=True))
    monkeypatch.setattr(CR, "lanes_status", _ready("pool"))
    cfg = _cfg(seats=["sarah"], lanes=["pool"])
    for over in ({"read_hire": True}, {"loop_lock_tests": True}, {"write_allow": (str(tmp_path),)}):
        locks = codex_agent_refusal(None, None, seat_guard=True, **over)
        assert "a writing worker is not available" in mediated_writer_refusal(SimpleNamespace(codex_agent_refusal=locks))
        for absent in (TICKET, ""):
            runner = _Runner()
            content, is_error = _step(_ctx(tmp_path, cfg, owner_absent=absent, locks=locks), runner)
            assert is_error and "agent mode is not available" in content and runner.calls == [], (over, absent)


def test_with_the_owner_present_the_pool_takes_its_place_in_the_order(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R4 (the pool is one more lane: chosen, kept and handed on like any other)"""
    monkeypatch.setattr(CR, "lanes_status", _ready("pool", "codex"))
    cfg = _cfg(seats=["sarah"], lanes=["pool", "codex"])
    runner = _Runner(pool=LaneOutcome(error="429 rate limit", cls=CR.THROTTLED))
    content, is_error = _step(_ctx(tmp_path, cfg), runner)
    assert not is_error, content
    assert [lane for lane, _t, _kw in runner.calls] == ["pool", "codex"]
    assert "pool" in CR.read_cooling()
    runner = _Runner()
    content, _ = CR.run_step(_ctx(tmp_path, cfg), {"task": "what is here", "kind": "review"}, runner=runner,
                             clock=_clock(1_800_010_000.0))
    assert [(lane, kw["mode"]) for lane, _t, kw in runner.calls] == [("pool", "ask")]


def test_a_pool_that_cannot_finish_on_a_ticket_offers_the_grant(tmp_path, monkeypatch):
    """source: spec proposals/harness-grants.md G0b (the offer is made where the grant is the way on)"""
    from xlii.roster import Roster, Seat, save_roster

    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "config" / "personas")
    save_roster(Roster(seats={"sarah": Seat(name="sarah", persona="sarah", role="x", hire="write", conductor=True)}))
    hg.reset()
    monkeypatch.setattr(CR, "lanes_status", _ready("kimi", "pool"))
    cfg = _cfg(seats=["sarah"], lanes=["kimi", "pool"])
    runner, emitted = _Runner(pool=LaneOutcome(error="401 invalid api key", cls=CR.AUTH)), []
    content, is_error = _step(_ctx(tmp_path, cfg, owner_absent=TICKET, locks=SEAT_GUARD, emit=emitted.append), runner)
    assert is_error and "the pool did not finish this edit step" in content and "harness_edits=true" in content
    assert [lane for lane, _t, _kw in runner.calls] == ["pool"]
    assert [e["action"] for e in emitted] == ["propose:/seat rerun t-a --harness"]
    hg.reset()


def test_the_days_api_cap_and_the_ask_cover_the_pool(tmp_path, monkeypatch):
    """source: invariant the pool bills the owner's keys by the call, so the day's cap and ask-before-API are about it too"""
    monkeypatch.setattr(CR, "lanes_status", _ready("pool", "codex"))
    monkeypatch.setattr(CR, "api_spent_today", lambda **kw: 3.0)
    cfg = _cfg(seats=["sarah"], lanes=["pool", "codex"], limits={"api_usd_per_day": 1.0})
    runner = _Runner()
    content, _ = _step(_ctx(tmp_path, cfg), runner)
    assert [lane for lane, _t, _kw in runner.calls] == ["codex"]
    assert "pool past today's API cap ($3.00 of $1.00)" in content
    cfg = _cfg(seats=["sarah"], lanes=["pool", "codex"], limits={"api_usd_per_day": 9.0, "ask_before_api": True})
    asked: list = []
    monkeypatch.setattr(tools_mod, "_confirm", lambda prompt: asked.append(prompt) or "y")
    runner = _Runner()
    _step(_ctx(tmp_path, cfg, owner_absent=TICKET, locks=SEAT_GUARD), runner)
    assert asked == [] and runner.calls == []          # no owner to ask: skipped by name, and codex is a harness


# ------------------------------------------------------------- the worker itself

class _Pool:
    def __init__(self, fail=None):
        self.clients, self.fail, self.ok, self.bad = SimpleNamespace(label="worker-3"), fail, 0, 0

    def acquire(self):
        if self.fail is not None:
            raise self.fail
        return self.clients

    def report_success(self, clients):
        self.ok += 1

    def report_auth_failure(self, clients):
        self.bad += 1


@pytest.fixture
def worker(monkeypatch):
    """WorkerAgent replaced: it records how it was built, and its run does what the test scripts."""
    made: list = []
    script = {"text": "wrote core.js", "do": None, "raise": None,
              "call": CallStats(model="grok-4.7", prompt_tokens=1200, completion_tokens=300, cost_usd=0.0123)}

    class Fake:
        def __init__(self, **kw):
            self.kw = kw
            made.append(self)

        def run(self, task, should_stop=None, **_):
            self.task, self.should_stop = task, should_stop
            if script["raise"] is not None:
                raise script["raise"]
            if script["do"] is not None:
                script["do"]()
            return script["text"], script["call"]

    monkeypatch.setattr("xlii.worker_agent.WorkerAgent", Fake)
    return SimpleNamespace(made=made, script=script)


def _repo(tmp_path):
    root = tmp_path / "toolroom"
    root.mkdir()
    for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "t@example.invalid"],
                ["git", "config", "user.name", "t"], ["git", "commit", "-q", "--allow-empty", "-m", "start"]):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    return root


def _pool_cfg():
    return SimpleNamespace(keys=["k"], get_model_for_role=lambda role: "grok-4.7", pricing={})


def test_an_edit_step_gets_a_guarded_writer_and_its_spend_is_on_the_ledger(tmp_path, worker):
    """source: spec proposals/coding-router.md R4 (a writer jailed to the work tree, under the seat's guard; one ledger line the day's cap reads)"""
    root = _repo(tmp_path)
    worker.script["do"] = lambda: (root / "core.js").write_text("export const x = 1\n", encoding="utf-8")
    pool = _Pool()
    out = CR.run_pool_lane("pool", "write core.js", cfg=_pool_cfg(), mode="agent", root=root, seat="sarah",
                           kind="edit", permission="allow", pool=pool)
    assert (out.error, out.text, out.files_touched, out.model) == ("", "wrote core.js", ["core.js"], "grok-4.7")
    assert out.usd == pytest.approx(0.0123) and (pool.ok, pool.bad) == (1, 0)
    (w,) = worker.made
    assert w.kw["worker_writes"] is True and w.kw["seat_guard"] is True and w.kw["seat_name"] == "sarah"
    assert w.kw["clients"] is pool.clients and w.kw["project"].project_root == root
    assert w.task == "write core.js"
    from xlii.brain_ledger import read_lines

    (line,) = [x for x in read_lines(0.0, nodes=False) if x.get("surface") == CR.ROUTER_SURFACE]
    assert (line["brain"], line["agent"], line["role"], line["step"], line["usd"]) == ("pool", "sarah", "lane", "edit", 0.0123)
    assert CR.api_spent_today() == pytest.approx(0.0123)


def test_a_read_step_or_a_locked_turn_gets_a_worker_with_no_write_tool(tmp_path, worker):
    """source: invariant only a step in mode agent whose writes the turn allows gets a writer"""
    root = _repo(tmp_path)
    for mode, permission in (("plan", "allow"), ("ask", "allow"), ("agent", "reject")):
        CR.run_pool_lane("pool", "what is here", cfg=_pool_cfg(), mode=mode, root=root, seat="sarah",
                         permission=permission, pool=_Pool())
        w = worker.made[-1]
        assert w.kw["worker_writes"] is False, (mode, permission)
        assert w.task.startswith("what is here") and "You hold no write tool on it" in w.task


def test_a_pool_run_that_fails_says_so_with_its_class(tmp_path, worker):
    """source: invariant a lane's failure names its class so the step hands on or fails; an empty answer that changed nothing is never done"""
    from xlii.client import MissingCredentials
    from xlii.worker_agent import CANCELLED_SENTINEL, STARVED_SENTINEL

    root = _repo(tmp_path)

    def run(**kw):
        return CR.run_pool_lane("pool", "write core.js", cfg=_pool_cfg(), mode="agent", root=root, seat="sarah",
                                permission="allow", **kw)

    out = run(pool=_Pool(fail=MissingCredentials("no API keys configured")))
    assert out.cls == CR.AUTH and "no API keys configured" in out.error and worker.made == []
    worker.script["raise"] = RuntimeError("Error code: 429 - rate limit exceeded")
    out = run(pool=_Pool())
    assert out.cls == CR.THROTTLED and "429" in out.error
    worker.script["raise"] = None
    worker.script["text"] = CANCELLED_SENTINEL
    out = run(pool=_Pool(), timeout_s=30)
    assert out.error == "the pool worker ran past 30 s and was stopped" and out.cls == ""
    worker.script["text"] = STARVED_SENTINEL
    assert "used all its tool rounds" in run(pool=_Pool()).error
    worker.script["text"] = "   "
    assert run(pool=_Pool()).error == "the pool worker answered nothing and changed nothing"
    worker.script["do"] = lambda: (root / "a.txt").write_text("a\n", encoding="utf-8")
    out = run(pool=_Pool())
    assert out.error == "" and out.files_touched == ["a.txt"]      # it wrote: the tree is the answer


def test_the_deadline_stops_the_worker(tmp_path, worker):
    """source: invariant a step's timeout bounds the pool worker the way it bounds a harness"""
    root = _repo(tmp_path)
    t = {"now": 100.0}
    CR.run_pool_lane("pool", "write core.js", cfg=_pool_cfg(), mode="agent", root=root, permission="allow",
                     pool=_Pool(), timeout_s=60, clock=lambda: t["now"])
    stop = worker.made[-1].should_stop
    assert stop() is False
    t["now"] = 160.0
    assert stop() is True
