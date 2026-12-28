"""Provider ladders — each brain's mode equivalences (proposals/jam-brains.md J1)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

_KEY = "ANTHROPIC_LADDER_TEST_KEY"


def _claude_home(tmp_path, monkeypatch, *, rungs=None, extra=None, pricing=None):
    from xlii import config as C

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv(_KEY, "sk-ant-test")
    row = {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
           "api_key_env": _KEY, "model": "claude-sonnet-5"}
    if rungs is not None:
        row["rungs"] = rungs
    if pricing is not None:
        row["pricing"] = pricing
    providers = {"anthropic": row, **(extra or {})}
    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": providers}
    cfg.home = {"provider": "anthropic", "workers": "home"}
    return cfg


def test_config_shows_the_anthropic_ladder_on_a_claude_home(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J1 gate ("Config shows the Anthropic ladder (haiku · sonnet · opus) on the desk")"""
    from xlii.panes.face_config import _ladder_rows

    cfg = _claude_home(tmp_path, monkeypatch)
    rows = {key: text for key, text, _kind, _act in _ladder_rows(cfg)}
    line = rows["ladder:anthropic"]
    assert line.startswith("anthropic (home) · ")
    assert "fast claude-haiku-5-5" in line
    assert "expert claude-sonnet-5-5 (effort high)" in line
    assert "top claude-opus-5-5 (effort xhigh)" in line


def test_tier_fast_on_a_claude_home_runs_haiku(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J1 gate ("/tier fast on the Claude home runs Haiku and the turn's receipt says claude-haiku-…, not a grok id")"""
    from xlii.agent import Agent
    from xlii.chat_tiers import resolve_tier, resolve_tier_model

    cfg = _claude_home(tmp_path, monkeypatch)
    tier = resolve_tier("fast", cfg=cfg)
    agent = NS(cfg=cfg, model_override=None, chat_backend=None, console=NS(print=print))
    backend = Agent._tier_backend_for(agent, tier)
    assert backend is not None and backend.model == "claude-haiku-5-5"
    # the chat slot (what the turn's vision gate and receipt read before the
    # backend's model wins) names the same rung
    assert resolve_tier_model(cfg, "fast") == "claude-haiku-5-5"


def test_an_undeclared_rung_is_shown_as_the_rows_model(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J1 ("A rung the row does not declare is the row's own model, and every view that shows the ladder says so")"""
    from xlii.panes.face_config import _ladder_rows

    kimi = {"base_url": "https://api.kimi.com/coding/v1", "api_key_env": "KIMI_LADDER_TEST",
            "model": "k3", "rungs": {"top": "k3-max"}}
    cfg = _claude_home(tmp_path, monkeypatch, extra={"kimi": kimi})
    rows = {key: text for key, text, _kind, _act in _ladder_rows(cfg)}
    assert rows["ladder:kimi"] == (
        "kimi · fast k3 — the row's model · expert k3 — the row's model · top k3-max")


def test_a_rows_rungs_override_the_stock_ladder_per_rung(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J1 ("config overrides per rung")"""
    from xlii.chat_backend import gig_providers
    from xlii.ladders import FROM_ROW, FROM_STOCK, provider_ladder

    cfg = _claude_home(tmp_path, monkeypatch, rungs={"fast": "claude-haiku-4-5"})
    ladder = provider_ladder(gig_providers(cfg)["anthropic"])
    assert (ladder["fast"].model, ladder["fast"].source) == ("claude-haiku-4-5", FROM_ROW)
    assert (ladder["expert"].model, ladder["expert"].source) == ("claude-sonnet-5-5", FROM_STOCK)


@pytest.mark.parametrize("rungs, needle", [
    ({"slow": "claude-haiku-5-5"}, "not a rung"),
    ({"fast": {"model": "claude-haiku-5-5", "temperature": 1}}, "unknown field 'temperature'"),
    ({"fast": {"model": "claude-haiku-4-5", "effort": "high"}}, "rungs.fast"),
])
def test_a_bad_rung_is_refused_by_name(tmp_path, monkeypatch, rungs, needle):
    """source: invariant a provider row's malformed entry raises GigError naming it, never silently dropped"""
    from xlii.chat_backend import GigError, gig_providers

    cfg = _claude_home(tmp_path, monkeypatch, rungs=rungs)
    with pytest.raises(GigError, match="gigwork.providers.anthropic.rungs") as e:
        gig_providers(cfg)
    assert needle in str(e.value)


def test_a_rung_on_another_model_does_not_bill_at_the_rows_rates(tmp_path, monkeypatch):
    """source: property a row's pricing block prices the row's model; a rung on another model falls back to cfg.pricing[model]"""
    from xlii.chat_backend import resolve_home_backend

    rates = {"input_per_million": 2.0, "output_per_million": 10.0}
    cfg = _claude_home(tmp_path, monkeypatch, pricing=rates)
    assert resolve_home_backend(cfg).pricing == rates
    assert resolve_home_backend(cfg, rung="fast").pricing is None


def test_a_rung_model_that_refuses_the_rows_knobs_fails_by_name(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md decision 6 ("Nothing degrades in silence … a rung … that cannot be reached fails by name")"""
    from xlii.chat_backend import GigError, resolve_home_backend

    cfg = _claude_home(tmp_path, monkeypatch)
    cfg.gigwork["providers"]["anthropic"]["thinking"] = "off"
    # Sonnet 5.5 (the expert rung) refuses thinking disabled
    with pytest.raises(GigError, match="anthropic rung expert"):
        resolve_home_backend(cfg, rung="expert")


def test_the_xai_ladder_is_the_economy_and_reason_profiles():
    """source: spec proposals/jam-brains.md J1 ("The xAI profiles become the xAI ladder")"""
    from xlii.chat_tiers import resolve_tier_model, tier_backend, resolve_tier
    from xlii.ladders import xai_ladder
    from xlii.model_profiles import effective_model_profiles

    cfg = NS(home={}, gigwork={}, brain_tiers={}, model_profiles={})
    profiles = effective_model_profiles(cfg)
    ladder = xai_ladder(cfg)
    assert ladder["expert"].model == profiles["reason"]["chat"]
    assert ladder["top"].model == profiles["reason"]["orchestrator"]
    assert resolve_tier_model(cfg, "expert") == ladder["expert"].model
    # an xAI home takes the model in the chat slot: no backend is minted
    assert tier_backend(cfg, resolve_tier("fast", cfg=cfg)) is None


def test_a_seat_tier_on_a_claude_home_runs_the_rung_not_a_grok_id(tmp_path, monkeypatch):
    """source: invariant a seat's >>tier on a foreign home never puts an xAI model id in the slot (the 2026-11-19 seat that answered under a grok name)"""
    from xlii.seat_tier import apply_seat_tier

    cfg = _claude_home(tmp_path, monkeypatch)
    agent = NS(chat_backend=None, model_override="grok-4.20-reasoning",
               session=NS(seat_name="news"), history=[])
    apply_seat_tier(agent, cfg, "expert")
    assert agent.model_override is None
    assert agent.chat_backend.model == "claude-sonnet-5-5"
    assert agent.chat_backend.effort == "high"


def test_sonnet_and_haiku_5_5_have_caps_rows():
    """source: spec claude-api skill model table (cached 2026-11-03): Sonnet 5.5 refuses thinking disabled; Haiku 5.5 takes it off only at effort high or below"""
    from xlii.anthropic_caps import knob_problem

    assert "thinking: off is refused" in (knob_problem("claude-sonnet-5-5", thinking="off") or "")
    assert knob_problem("claude-haiku-5-5", thinking="off", effort="high") is None
    assert knob_problem("claude-haiku-5-5", thinking="off", effort="xhigh")
