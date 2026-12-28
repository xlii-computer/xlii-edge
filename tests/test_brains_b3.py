"""brains B3 — a tier on one seat message; Howie steps up.

Gate (proposals/brains.md): a question Howie answers thinly shows the hint;
approving it reruns on the expert tier on the same tape; a self-stepped turn
is marked ``expert (auto)`` in the chip and the ledger.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import seat_tier as ST
from xlii.config import GlobalConfig
from tests.helpers import make_agent, make_cfg, script_iterations


@pytest.fixture(autouse=True)
def _fresh_hints():
    ST._shown.clear()
    yield
    ST._shown.clear()


def _howie(tmp_path, cfg=None):
    agent = make_agent(tmp_path, cfg=cfg or GlobalConfig())
    agent.session.seat_name = "howie"
    return agent


def test_the_sigil_is_the_tier_table():
    """source: shape"""
    cfg = GlobalConfig()
    cfg.brain_tiers = {"muse": {"brain": "gig:meta-muse"}}
    assert ST.split_seat_tier(">>expert how do tiers work", cfg) == ("expert", "how do tiers work")
    assert ST.split_seat_tier(">>e how do tiers work", cfg) == ("expert", "how do tiers work")
    assert ST.split_seat_tier(">>muse hi", cfg) == ("muse", "hi")
    assert ST.split_seat_tier(">>auto hi", cfg) == (None, ">>auto hi")
    assert ST.split_seat_tier("plain", cfg) == (None, "plain")
    assert ST.steps_up("howie") and not ST.steps_up("scribe")


def test_explicit_line_reaches_the_seat_either_way_round():
    """source: spec proposals/brains.md B3 (a tier on one seat message)"""
    from xlii.roster import direct_ask_line

    seats = ["howie", "dj"]
    assert direct_ask_line("@howie >>expert how do tiers work", seats=seats) == \
        "/seat run howie >>expert how do tiers work"
    assert direct_ask_line(">>expert @howie how do tiers work", seats=seats) == \
        "/seat run howie >>expert how do tiers work"
    assert direct_ask_line(">>expert how do tiers work", seats=seats) is None
    assert direct_ask_line(">>expert @nobody hi", seats=seats) is None


def test_gate_thin_answer_hint_once_and_its_line():
    """source: invariant gate thin answer hint once and its line"""
    assert ST.is_thin("Tiers pick a model.")
    assert ST.is_thin("I'm not sure — " + "x" * 600)
    assert not ST.is_thin("y" * 600)
    assert ST.go_deeper_line("howie", "how  do tiers work") == "@howie >>expert how do tiers work"
    assert ST.go_deeper_line("howie", "how do tiers work") is None     # never twice
    assert ST.go_deeper_line("scribe", "anything") is None             # only the help seat


def test_apply_sets_model_budget_and_brief(tmp_path):
    """source: spec proposals/brains.md B3 (a tier on one seat message)"""
    agent = _howie(tmp_path)
    ST.apply_seat_tier(agent, agent.cfg, "expert")
    assert agent.model_override == "grok-4.20-reasoning"
    assert agent.session.tool_iteration_floor == ST.MIN_ITERATIONS
    assert ST.READ_FIRST_BRIEF in agent.history[0]["content"]
    assert ST.turn_label(agent) == "expert"
    ST.apply_seat_tier(agent, agent.cfg, "expert", auto=True)
    assert agent.history[0]["content"].count(ST.READ_FIRST_BRIEF) == 1
    assert ST.turn_label(agent) == "expert (auto)"


def test_other_seats_get_the_tier_without_the_brief(tmp_path):
    """source: spec proposals/brains.md B3 (a tier on one seat message)"""
    agent = make_agent(tmp_path, cfg=GlobalConfig())
    agent.session.seat_name = "dj"
    ST.apply_seat_tier(agent, agent.cfg, "fast")
    assert agent.model_override == "grok-build-0.1"
    assert not getattr(agent.session, "tool_iteration_floor", 0)     # fast stays cheap
    assert ST.READ_FIRST_BRIEF not in agent.history[0]["content"]


def test_a_gig_tier_row_speaks_through_its_provider(tmp_path, monkeypatch):
    """source: spec proposals/brains.md B3 (a tier on one seat message)"""
    from xlii import chat_tiers as CT

    cfg = GlobalConfig()
    cfg.brain_tiers = {"muse": {"brain": "gig:meta-muse"}}
    monkeypatch.setattr(CT, "tier_backend", lambda c, t: "muse-backend")
    agent = _howie(tmp_path, cfg)
    agent.model_override = "grok-4.7"
    ST.apply_seat_tier(agent, cfg, "muse")
    assert agent.chat_backend == "muse-backend" and agent.model_override is None


def test_the_floor_raises_the_tool_budget(tmp_path):
    """source: spec proposals/brains.md B3 (a tier on one seat message)"""
    agent = make_agent(tmp_path, cfg=make_cfg(max_tool_iterations=2))
    agent.session.tool_iteration_floor = 4
    script_iterations(agent, *([("loop", [("read_file", {"path": "missing.txt"})])] * 6))
    _text, _dirty, stats = agent.run_turn("go")
    assert stats.orch.iterations == 4


def test_gate_a_capped_turn_steps_up_once(tmp_path):
    """source: invariant gate a capped turn steps up once"""
    agent = _howie(tmp_path)
    calls: list = []

    def rerun(msg):
        calls.append((msg, agent.model_override, ST.turn_label(agent)))
        return "full answer"

    capped = "(stopped: hit max_chat_tool_iterations=8)"
    assert ST.maybe_step_up(agent, agent.cfg, "a real answer", rerun) == "a real answer"
    assert calls == []
    assert ST.maybe_step_up(agent, agent.cfg, capped, rerun) == "full answer"
    assert calls == [("Continue — answer the question above.", "grok-4.20-reasoning", "expert (auto)")]
    assert ST.maybe_step_up(agent, agent.cfg, capped, rerun) == capped    # once


def test_gate_the_ledger_marks_the_tier(tmp_path, monkeypatch):
    """source: spec proposals/brains.md B3 (a tier on one seat message)"""
    from xlii import brain_ledger as BL
    from xlii.agent_stats import CallStats, TurnStats

    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    agent = SimpleNamespace(project=SimpleNamespace(name="chat/howie"),
                            session=SimpleNamespace(seat_name="howie", conversational=True,
                                                    door_surface="face", seat_tier="expert",
                                                    seat_tier_auto=True),
                            chat_backend=None, cfg=SimpleNamespace())
    stats = TurnStats()
    stats.orch = CallStats(model="grok-4.20-reasoning", prompt_tokens=10, completion_tokens=5)
    BL.record_agent_turn(agent, stats)
    (row,) = BL.read_lines()
    assert row["tier"] == "expert (auto)" and row["agent"] == "howie"
