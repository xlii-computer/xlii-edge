"""A heavy member's fan-out (proposals/jam-brains.md J3b): deep research on
the member's own brain and its provider's own search, once per jam run."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

from xlii.tool_context import ToolResult


class _Brain:
    """A member's ChatBackend stand-in: answers the plan call with sub-queries."""

    def __init__(self, model="claude-sonnet-5-5"):
        self.model = model
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        plan = [{"query": "EU AI act November changes", "kind": "search", "channel": "web"},
                {"query": "AI act GPAI code of practice", "kind": "search", "channel": "x"}]
        text = json.dumps(plan) if len(self.calls) == 1 else "[]"
        return NS(choices=[NS(message=NS(content=text))])


def _ctx(brain, fanout, who="home(research)@expert#1"):
    return NS(brain=brain, clients=None, cfg=NS(max_parallel_workers=2), project=None,
              fanout=fanout, fanout_who=who, max_output_chars=50_000)


def test_the_fan_out_plans_on_the_members_brain_and_searches_with_its_provider(monkeypatch):
    """source: spec proposals/jam-brains.md ("The research fan-out … becomes a step any heavy member may use, on the member's own brain and that provider's own search")"""
    import xlii.tool_handlers.web as W
    from xlii.jam import FanOut

    searched = []

    def fake_web(ctx, args):
        searched.append(("web", args["query"]))
        return ToolResult(f"found {args['query']}", sources=[{"title": "t", "uri": "https://e.example/1"}])

    monkeypatch.setattr(W, "t_web_search", fake_web)
    monkeypatch.setattr(W, "t_x_search", lambda ctx, a: searched.append(("x", a["query"])))
    monkeypatch.setattr("xlii.power.assert_live", lambda **k: None)
    brain, budget = _Brain(), FanOut()
    r = W.t_deep_research(_ctx(brain, budget), {"question": "what changed in the EU AI act?"})
    assert not r.is_error
    assert brain.calls and brain.calls[0]["model"] == "claude-sonnet-5-5"   # planned on the member
    # x is the xAI plane's: on a foreign brain the x sub-query runs on the web
    assert [k for k, _ in searched] == ["web", "web"]
    assert "Sources:" in r.content and "https://e.example/1" in r.content
    assert (budget.taken_by, budget.searches) == ("home(research)@expert#1", 2)


def test_one_fan_out_per_run_and_the_second_member_is_told_who_took_it(monkeypatch):
    """source: owner 2026-11-21 "i say built it. with one fan out per run." """
    import xlii.tool_handlers.web as W
    from xlii.jam import FanOut

    budget = FanOut()
    assert budget.take("home(research)@expert#3")
    r = W.t_deep_research(_ctx(_Brain(), budget, who="home(research)@expert#1"), {"question": "q"})
    assert r.is_error and "taken by home(research)@expert#3" in r.content
    assert "web_search" in r.content


def test_deep_research_is_offered_only_to_a_research_member_holding_a_fan_out(monkeypatch, tmp_path):
    """source: invariant deep_research never reaches the orchestrator's palette or a non-jam worker"""
    from xlii.tool_schemas import tool_schemas, worker_tool_schemas

    names = lambda schemas: {s["function"]["name"] for s in schemas}  # noqa: E731
    assert "deep_research" not in names(tool_schemas())
    assert "deep_research" not in names(worker_tool_schemas(role="research"))
    from xlii.tool_handlers.web import t_deep_research

    out = t_deep_research(_ctx(_Brain(), None), {"question": "q"})
    assert out.is_error and "only inside a heavy jam" in out.content


def test_every_research_member_of_a_run_shares_one_fan_out(monkeypatch, tmp_path):
    """source: spec proposals/jam-brains.md J3b (one fan-out per heavy run, shared by the four members)"""
    import xlii.jam as J
    from tests.helpers import make_agent

    seen = []

    class FakeWorker:
        def __init__(self, **kw):
            seen.append((kw.get("fanout"), kw.get("fanout_who")))

        def run(self, task, context=None):
            return "answer", NS(model="m", iterations=1, total_tokens=1,
                                prompt_tokens=1, completion_tokens=0)

    monkeypatch.setattr("xlii.worker_agent.WorkerAgent", FakeWorker)
    plane = J._Plane(brain="anthropic", clients=None, backend=NS(model="m"))
    monkeypatch.setattr(J, "_resolve_planes", lambda spec, **kw: ([plane] * len(spec.members), None))
    monkeypatch.setattr(J, "resolve_jam", lambda cfg, name: J._spec_from_raw(name, J.STOCK_JAMS["heavy"]))
    agent = make_agent(tmp_path)
    J.run_jam("heavy", "q?", cfg=agent.cfg, project=agent.project, clients=None)
    budgets = {id(b) for b, _ in seen}
    assert len(seen) == 4 and len(budgets) == 1 and seen[0][0] is not None
    # members start on threads, in any order
    assert sorted(w for _, w in seen) == [f"home(research)@expert#{i}" for i in range(1, 5)]


def test_the_estimate_says_the_fan_out_is_not_in_the_figure(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J3 (heavy states its estimated cost) — J3b: the one fan-out's searches are named, not priced"""
    from xlii.config import GlobalConfig
    from xlii.jam import estimate_line, resolve_jam

    cfg = GlobalConfig()
    assert "one member may fan out once, up to 12 searches" in estimate_line(cfg, resolve_jam(cfg, "heavy"))
    assert "fan out" not in estimate_line(cfg, resolve_jam(cfg, "fast"))
