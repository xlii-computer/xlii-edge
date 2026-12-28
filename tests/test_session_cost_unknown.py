"""Cost honesty: unknown-cost turns must not display as $0."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.agent_stats import CallStats, TurnStats
from xlii.session_meter import (
    format_session_cost_line,
    record_turn,
    session_cost_label,
    session_usage_text,
)
from xlii.tui.status import session_cost as status_session_cost


def _unknown_turn(**kw) -> TurnStats:
    ts = TurnStats(**kw)
    ts.orch.model = "grok-x"
    ts.orch.prompt_tokens = 100
    ts.orch.completion_tokens = 50
    ts.orch.cost_usd = None
    return ts


def _known_zero_turn() -> TurnStats:
    ts = TurnStats()
    ts.orch.model = "grok-x"
    ts.orch.prompt_tokens = 10
    ts.orch.completion_tokens = 5
    ts.orch.cost_usd = 0.0
    return ts


def _known_paid_turn(cost: float = 0.02, traffic: str = "work") -> TurnStats:
    ts = TurnStats(traffic=traffic)
    ts.orch.model = "grok-x"
    ts.orch.prompt_tokens = 200
    ts.orch.completion_tokens = 100
    ts.orch.cost_usd = cost
    return ts


def test_unknown_cost_never_shows_dollar_zero():
    """source: invariant unknown cost never shows dollar zero"""
    session = SimpleNamespace(
        session_cost=0.0,
        session_tokens=150,
        session_cost_unknown=False,
        work_cost_usd=0.0,
        blank_cost_usd=0.0,
        work_unknown=False,
        blank_unknown=False,
        budget_usd=None,
        last_turn_stats=None,
    )
    record_turn(session, _unknown_turn())
    state = SimpleNamespace(session_cost=session.session_cost, budget_usd=None, agent=SimpleNamespace(session=session))

    assert "$0" not in session_cost_label(state)
    assert "$0" not in status_session_cost(state)
    assert "$0" not in session_usage_text(state)
    assert "$0" not in format_session_cost_line(session)
    assert "?" in session_cost_label(state) or "unknown" in format_session_cost_line(session).lower()


def test_known_zero_cost_still_dollar_zero():
    """source: spec proposals/done/terminal-native-toolkit.md Phase 4 (cost honesty: unknown is not $0)"""
    session = SimpleNamespace(
        session_cost=0.0,
        session_tokens=15,
        session_cost_unknown=False,
        work_cost_usd=0.0,
        blank_cost_usd=0.0,
        work_unknown=False,
        blank_unknown=False,
        budget_usd=None,
        last_turn_stats=None,
    )
    record_turn(session, _known_zero_turn())
    line = format_session_cost_line(session)
    assert "work $0" in line and "blank $0" in line


def test_mixed_known_and_unknown_cost():
    """source: spec proposals/done/terminal-native-toolkit.md Phase 4 (cost honesty: unknown is not $0)"""
    session = SimpleNamespace(
        session_cost=0.0,
        session_tokens=0,
        session_cost_unknown=False,
        work_cost_usd=0.0,
        blank_cost_usd=0.0,
        work_unknown=False,
        blank_unknown=False,
        budget_usd=None,
        last_turn_stats=None,
    )
    record_turn(session, _known_paid_turn(0.05))
    record_turn(session, _unknown_turn())
    line = format_session_cost_line(session)
    assert "≥$0.050" in line
    assert "unknown" in line.lower()


def test_untagged_dispatch_counts_as_work():
    """source: shape"""
    session = SimpleNamespace(
        session_cost=0.0,
        session_tokens=0,
        session_cost_unknown=False,
        work_cost_usd=0.0,
        blank_cost_usd=0.0,
        work_unknown=False,
        blank_unknown=False,
        budget_usd=None,
        last_turn_stats=None,
    )
    record_turn(session, _known_paid_turn(0.03, traffic="work"))
    assert abs(session.work_cost_usd - 0.03) < 1e-9
    assert session.blank_cost_usd == 0.0


def test_blank_traffic_buckets_separately():
    """source: shape"""
    session = SimpleNamespace(
        session_cost=0.0,
        session_tokens=0,
        session_cost_unknown=False,
        work_cost_usd=0.0,
        blank_cost_usd=0.0,
        work_unknown=False,
        blank_unknown=False,
        budget_usd=None,
        last_turn_stats=None,
    )
    record_turn(session, _known_paid_turn(0.04, traffic="blank"))
    assert abs(session.blank_cost_usd - 0.04) < 1e-9
    assert session.work_cost_usd == 0.0


def test_callstats_has_traffic_field():
    """source: shape"""
    cs = CallStats()
    assert cs.traffic == "work"
