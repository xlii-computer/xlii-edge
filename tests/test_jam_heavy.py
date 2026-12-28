"""Heavy as 4× (proposals/jam-brains.md J3): four expert passes on the live
web, merged on the top rung, the cost stated before it runs."""

from __future__ import annotations

import pytest

from tests.helpers import make_agent

_KEY = "ANTHROPIC_HEAVY_TEST_KEY"


def _claude_home(tmp_path, monkeypatch, *, pricing=None):
    from xlii import config as C

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv(_KEY, "sk-ant-test")
    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {"anthropic": {
        "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
        "api_key_env": _KEY, "model": "claude-sonnet-5"}}}
    cfg.home = {"provider": "anthropic", "workers": "home"}
    if pricing:
        cfg.pricing = pricing
    return cfg


def test_heavy_on_a_claude_home_is_four_sonnet_passes_and_an_opus_merge(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J3 gate ("on the desk, >>heavy <question> shows four Sonnet runs and an Opus merge in the job record")"""
    from xlii.chat_tiers import tier_model_caption
    from xlii.jam import resolve_jam

    cfg = _claude_home(tmp_path, monkeypatch)
    spec = resolve_jam(cfg, "heavy")
    assert len(spec.members) == 4
    assert {(m.backend, m.rung, m.kit) for m in spec.members} == {("home", "expert", "research")}
    assert (spec.merge, spec.merge_rung) == ("synth_conflicts", "top")
    assert tier_model_caption(cfg, "heavy") == (
        "heavy → jam: 4 × anthropic · claude-sonnet-5-5, "
        "merged on anthropic · claude-opus-5-5 (top)")


def test_heavy_on_an_xai_home_is_four_grok_reasoning_passes(tmp_path):
    """source: spec proposals/jam-brains.md J3 gate ("on an xAI home the same jam runs four grok reasoning passes and a top-rung merge")"""
    from xlii.config import GlobalConfig
    from xlii.jam import brains_line
    from xlii.ladders import xai_ladder

    cfg = GlobalConfig()
    ladder = xai_ladder(cfg)
    assert brains_line(cfg, "heavy") == (
        f"4 × xai · {ladder['expert'].model}, merged on xai · {ladder['top'].model} (top)")
    assert "reasoning" in ladder["expert"].model


def test_heavy_states_its_cost_before_it_runs(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J3 ("Before it runs, heavy states its estimated cost from the pricing table (budgets stay hint-only, brains B5)")"""
    from xlii.jam import estimate_line, resolve_jam

    cfg = _claude_home(tmp_path, monkeypatch)
    line = estimate_line(cfg, resolve_jam(cfg, "heavy"))
    # 4 × (30k × $2 + 4k × $10)/M + (18k × $4 + 3k × $20)/M = $0.40 + $0.13
    assert "about $0.53 at list price" in line
    owned = _claude_home(tmp_path, monkeypatch, pricing={
        "claude-sonnet-5-5": {"input_per_million": 1.0, "output_per_million": 5.0},
        "claude-opus-5-5": {"input_per_million": 2.0, "output_per_million": 10.0}})
    assert "about $0.27 at your rates" in estimate_line(owned, resolve_jam(owned, "heavy"))


def test_an_unpriced_model_is_named_not_guessed(tmp_path):
    """source: invariant the estimate never invents a rate: a model with none is named (brains B4: usd only from a known price)"""
    from xlii.config import GlobalConfig
    from xlii.jam import estimate_line, resolve_jam

    cfg = GlobalConfig()
    line = estimate_line(cfg, resolve_jam(cfg, "heavy"))
    assert "unpriced (" in line and "has no rate" in line and "$" not in line


def test_a_heavy_turn_prints_the_estimate_then_runs_the_jam(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J3 (heavy states its cost before it runs; the merged answer lands in the thread, J2)"""
    from xlii.jam import JamMember, JamResult, JamSpec, MemberResult

    agent = make_agent(tmp_path, cfg=_claude_home(tmp_path, monkeypatch))
    agent.session.conversational = True
    order: list[str] = []

    def fake_run_jam(name, question, **kw):
        order.append(f"run {name}")
        m = JamMember("home", kit="research", rung="expert")
        spec = JamSpec(name, (m, m), "synth_conflicts", 2)
        return JamResult(spec=spec, merged="## Agreements\nx\n## Sources\nhttps://a.example",
                         results=[MemberResult(member=m, text="a", model="claude-sonnet-5-5"),
                                  MemberResult(member=m, text="b", model="claude-sonnet-5-5")],
                         synth_model="claude-opus-5-5", synth_brain="anthropic")

    monkeypatch.setattr("xlii.jam.run_jam", fake_run_jam)
    agent.console.print = lambda *a, **k: order.append(" ".join(map(str, a)))
    text, _dirty, stats = agent.run_turn(">>heavy what changed in the EU AI act this month?")
    est = next(i for i, line in enumerate(order) if "about $" in line)
    assert est < order.index("run heavy")
    assert "## Sources" in text and stats.orch.model == "claude-opus-5-5"


def test_the_research_kit_is_explore_plus_the_providers_own_search():
    """source: spec proposals/jam-brains.md J3 ("each with the whole question and that provider's search")"""
    from xlii.anthropic_native import AnthropicNativeBackend
    from xlii.tool_schemas import worker_tool_schemas

    explore = {s["function"]["name"] for s in worker_tool_schemas(role="explore")}
    research = {s["function"]["name"] for s in worker_tool_schemas(role="research")}
    assert research - explore == {"web_search", "x_search"}
    claude = AnthropicNativeBackend(label="anthropic", model="claude-sonnet-5-5",
                                    api_key="sk-test", base_url="https://api.anthropic.com/v1")
    assert claude.allows_tool("web_search") and not claude.allows_tool("x_search")


def test_sonnet_5_5_searches_with_the_current_web_tool():
    """source: spec claude-api skill (web_search_20260209 on Opus 5.5/5/4.8/4.7/4.6, Sonnet 5.5, Sonnet 5, Sonnet 4.6)"""
    from xlii.anthropic_server_tools import WEB_SEARCH_CURRENT, web_search_type

    assert web_search_type("claude-sonnet-5-5") == WEB_SEARCH_CURRENT


def test_four_identical_members_that_cannot_run_are_named_once(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.chat_backend import GigError
    from xlii.config import GlobalConfig
    from xlii.jam import _resolve_planes, resolve_jam

    cfg = GlobalConfig()                         # an xAI home with no xAI client here
    with pytest.raises(GigError) as e:
        _resolve_planes(resolve_jam(cfg, "heavy"), cfg=cfg, clients=None, pool=None)
    assert str(e.value).count("member home(research)@expert") == 1
    assert "(×4)" in str(e.value)
