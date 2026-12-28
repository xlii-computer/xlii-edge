"""Which brains can answer on this machine (proposals/jam-brains.md J4): the
Doctor row and the onboarding plan's check."""

from __future__ import annotations

import pytest

_KEY = "ANTHROPIC_REACH_TEST_KEY"


@pytest.fixture
def claude_home(tmp_path, monkeypatch):
    from xlii import config as C

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setenv(_KEY, "sk-ant-test")
    cfg = C.GlobalConfig()
    cfg.keys = []
    cfg.gigwork = {"providers": {
        "anthropic": {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
                      "api_key_env": _KEY, "model": "claude-sonnet-5"},
        "meta-muse": {"base_url": "https://api.meta.ai/v1", "api_key_env": "MUSE_REACH_UNSET",
                      "model": "muse-spark-1.3"}}}
    cfg.home = {"provider": "anthropic", "workers": "home"}
    cfg.system_brain = "home"
    return cfg


def test_each_brain_kind_says_whether_it_can_answer_here(claude_home, monkeypatch):
    """source: spec proposals/jam-brains.md J4 ("Every line is checked against a working key")"""
    from xlii.brains import brain_reach

    monkeypatch.delenv("MUSE_REACH_UNSET", raising=False)
    assert brain_reach(claude_home, "home") == ""
    assert brain_reach(claude_home, "gig:anthropic") == ""
    assert "no xAI key" in brain_reach(claude_home, "model:grok-4.20-0309-non-reasoning")
    assert "MUSE_REACH_UNSET" in brain_reach(claude_home, "gig:meta-muse")
    assert "not configured" in brain_reach(claude_home, "gig:kimi")
    assert brain_reach(claude_home, "pool") == ""            # the standard brain is home
    claude_home.system_brain = "model:latest"
    assert brain_reach(claude_home, "pool").startswith("the standard brain model:latest: no xAI key")


def test_doctor_names_the_seats_whose_brains_cannot_answer(claude_home, monkeypatch):
    """source: spec proposals/jam-brains.md J4 gate ("xlii doctor on the desk names news and scribe until their brains are reachable")"""
    import xlii.doctor as doc
    from xlii.roster import seat_add

    claude_home.save()
    seat_add("news", brain="model:grok-4.20-0309-non-reasoning")
    seat_add("scribe", brain="gig:meta-muse")
    seat_add("howie", brain="home")
    monkeypatch.delenv("MUSE_REACH_UNSET", raising=False)
    report = doc.collect_doctor_findings(include_project=False)
    warned = [f.message for f in report.findings if f.severity == "warn"]
    assert any(m.startswith("seat news: brain model:grok-4.20") and "no xAI key" in m for m in warned)
    assert any(m.startswith("seat scribe: brain gig:meta-muse") for m in warned)
    assert not any(m.startswith("seat howie: brain") for m in warned)
