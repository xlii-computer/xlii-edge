"""House tickets on the farm file board (house-team P1a)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.farm import KIND_HOUSE, JobError, Ticket, skip_reason
from xlii.farm_muc import encode_ad
from xlii.job_board import JobBoard
from xlii.job_run import pick_and_run


def _cfg(tmp_path):
    return SimpleNamespace(
        jobs={
            "offers": ["explore"],
            "gig": "kimi",
            "node": "kimi-laptop",
            "board": str(tmp_path / "board"),
        },
        max_worker_iterations=4,
    )


def test_house_ticket_round_trip_and_encode_ad():
    """source: spec proposals/house-team.md P1a (house tickets on the farm file board)"""
    t = Ticket.make(
        kind=KIND_HOUSE,
        job="explore",
        task="review the auth module",
        assignee="writer",
        cap_snap="worker",
        traffic="work",
        borrowed=False,
    )
    text = t.dump()
    loaded = Ticket.from_json(text)
    assert loaded.assignee == "writer"
    assert loaded.cap_snap == "worker"
    assert loaded.traffic == "work"
    assert loaded.borrowed is False
    assert loaded.kind == KIND_HOUSE

    ad = encode_ad(loaded)
    from xlii.farm_muc import parse_farm_body

    op, data = parse_farm_body(ad)
    assert op == "ad"
    assert data["ticket"]["assignee"] == "writer"


def test_house_ticket_refuses_non_explore_job():
    """source: invariant house ticket refuses non explore job"""
    with pytest.raises(JobError, match="house tickets must use job 'explore'"):
        Ticket.make(kind=KIND_HOUSE, job="code-architect", task="nope")


def test_house_ticket_skip_reason(tmp_path):
    """source: spec proposals/house-team.md P1a (house tickets on the farm file board)"""
    t = Ticket.make(kind=KIND_HOUSE, job="explore", task="seat work")
    assert skip_reason(t, _cfg(tmp_path)) == "kind 'house' is not advisory"


def test_house_ticket_not_claimed_by_pick_and_run(tmp_path):
    """source: shape"""
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    t = Ticket.make(kind=KIND_HOUSE, job="explore", task="house job", assignee="writer")
    board.post(t)

    ran = {"n": 0}

    def factory(*a, **k):
        ran["n"] += 1
        raise AssertionError("house ticket must not run")

    result = pick_and_run(cfg, board, worker_factory=factory)
    assert result is None
    assert ran["n"] == 0
    assert board.list_open()[0].id == t.id


def test_market_assignee_skips_fail_closed(tmp_path):
    """source: spec proposals/house-team.md P1a (house tickets on the farm file board)"""
    cfg = _cfg(tmp_path)
    t = Ticket.make(kind="market", job="explore", task="cross throne", assignee="writer")
    reason = skip_reason(t, cfg)
    assert reason == "assignee set; SeatRunner not wired"


def test_old_ticket_json_without_new_keys_loads(tmp_path):
    """source: spec proposals/house-team.md P1a (house tickets on the farm file board)"""
    raw = """{
      "v": 1,
      "id": "abc123",
      "kind": "advisory",
      "job": "explore",
      "task": "legacy",
      "workplace": {"mode": "brief"},
      "budget": {"max_iters": 8},
      "from": "throne",
      "created_at": "2026-01-01T00:00:00+00:00"
    }"""
    t = Ticket.from_json(raw)
    assert t.assignee == ""
    assert t.cap_snap == ""
    assert t.traffic == "work"
    assert t.borrowed is False
