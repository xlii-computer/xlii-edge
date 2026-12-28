"""House-team P4b — borrowed isolation without MUC.

Complements ``tests/test_seat_run.py``. Does not add a farm fire path.
No daemon extra; isolation is file-board + SeatRunner only.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_seat_run import _cfg, _roster, _ticket
from xlii.farm import KIND_HOUSE, KIND_MARKET, Ticket, skip_reason
from xlii.job_board import JobBoard
from xlii.seat_caps import refuse_path
from xlii.seat_run import (
    lend_turns_dir,
    private_island_dir,
    run_seat_ticket,
)
from xlii.turn_store import persist_turn
from xlii.worker_agent import CANCELLED_SENTINEL


@pytest.fixture
def seat_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


def _live_project(tmp_path: Path) -> Path:
    desk = tmp_path / "live-proj"
    xli = desk / ".xlii"
    xli.mkdir(parents=True)
    (xli / "project.json").write_text(
        json.dumps({
            "name": "live-proj",
            "collection_id": "must-not-use",
            "created_at": "2020-01-01T00:00:00+00:00",
        }),
        encoding="utf-8",
    )
    return desk


def _island_marker(persona: str = "writer") -> tuple[Path, int]:
    island = private_island_dir(persona)
    turns = island / "turns"
    turns.mkdir(parents=True)
    marker = turns / "keep.md"
    marker.write_text("private-island\n", encoding="utf-8")
    return marker, marker.stat().st_mtime_ns


def _assert_island_untouched(marker: Path, before: int) -> None:
    assert marker.read_text(encoding="utf-8") == "private-island\n"
    assert marker.stat().st_mtime_ns == before
    assert list(marker.parent.glob("*.md")) == [marker]


@pytest.mark.parametrize(
    "kw",
    [
        {"borrowed": True, "kind": KIND_HOUSE},
        {"borrowed": False, "kind": KIND_MARKET},
    ],
    ids=["borrowed=true", "kind=market"],
)
def test_borrowed_and_market_isolate_tape_workplace_oneshot(
    seat_env, tmp_path, monkeypatch, kw,
):
    """source: spec proposals/house-team.md P4b (borrowed isolation without MUC)"""
    _roster({"writer": {"persona": "writer", "cap": "worker", "hire": "read", "brain": "pool"}})
    marker, before = _island_marker()
    lend = lend_turns_dir("writer")
    lend.mkdir(parents=True)
    persist_turn(lend, "prior user", "prior lend reply")

    oneshot_calls = []

    def boom(*a, **k):
        oneshot_calls.append((a, k))
        raise AssertionError("run_persona_oneshot must not run on borrowed")

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", boom)

    seen = {}

    class CaptureWorker:
        def __init__(self, **kwargs):
            seen["omit"] = kwargs.get("omit_tools")
            seen["guard"] = kwargs.get("seat_guard")
            seen["borrowed"] = kwargs.get("seat_borrowed")
            seen["project"] = kwargs.get("project")

        def run(self, task, extra_messages=None, should_stop=None, max_iterations=None):
            seen["extra"] = extra_messages
            seen["task"] = task
            return ("lend-ok", SimpleNamespace())

    monkeypatch.setattr("xlii.seat_run.WorkerAgent", CaptureWorker)

    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="writer", task="borrowed look", **kw)
    board.post(ticket)
    desk = _live_project(tmp_path)

    result = run_seat_ticket(
        ticket, cfg, board=board, session_project=desk,
        # oneshot omitted on purpose: borrowed must not import-and-call it.
    )
    assert result.status == "done"
    assert result.text == "lend-ok"
    assert oneshot_calls == []
    assert "search_project" in (seen["omit"] or ())
    assert seen["guard"] is True
    assert seen["borrowed"] is True
    assert "xlii-job-brief-" in str(seen["project"].project_root)
    assert seen["project"].project_root.resolve() != desk.resolve()
    extras = seen["extra"] or []
    blob = " ".join(str(m.get("content", "")) for m in extras)
    assert "prior lend reply" in blob
    _assert_island_untouched(marker, before)
    new_turns = [p for p in lend.glob("*.md") if "lend-ok" in p.read_text(encoding="utf-8")]
    assert new_turns


@pytest.mark.parametrize(
    "kw",
    [
        {"borrowed": True, "kind": KIND_HOUSE},
        {"borrowed": False, "kind": KIND_MARKET},
    ],
    ids=["borrowed=true", "kind=market"],
)
def test_dark_cancels_borrowed_before_worker(seat_env, tmp_path, monkeypatch, kw):
    """source: invariant dark cancels borrowed before worker"""
    (seat_env / "power").write_text("dark\n", encoding="utf-8")
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    marker, before = _island_marker()
    constructed = []

    class BoomWorker:
        def __init__(self, **kwargs):
            constructed.append(kwargs)
            raise AssertionError("WorkerAgent must not construct while DARK")

        def run(self, *a, **k):
            raise AssertionError("WorkerAgent.run must not run while DARK")

    monkeypatch.setattr("xlii.seat_run.WorkerAgent", BoomWorker)
    monkeypatch.setattr(
        "xlii.cmds.sessions.ask.run_persona_oneshot",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("oneshot must not run while DARK")
        ),
    )
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="writer", **kw)
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board)
    assert result.status == "cancelled"
    assert result.reason == "dark"
    assert constructed == []
    _assert_island_untouched(marker, before)
    lane, _, _stored = board.get(ticket.id)
    assert lane == "done"


def test_borrowed_cancelled_sentinel_does_not_persist_tape(
    seat_env, tmp_path, monkeypatch,
):
    """source: spec proposals/house-team.md P4b (borrowed isolation without MUC)"""
    _roster({"writer": {"persona": "writer", "cap": "worker", "hire": "read", "brain": "pool"}})
    marker, before = _island_marker()

    class CancelWorker:
        def __init__(self, **kwargs):
            pass

        def run(self, task, extra_messages=None, should_stop=None, max_iterations=None):
            return (CANCELLED_SENTINEL, SimpleNamespace())

    monkeypatch.setattr("xlii.seat_run.WorkerAgent", CancelWorker)
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(borrowed=True, kind=KIND_MARKET)
    board.post(ticket)
    result = run_seat_ticket(ticket, cfg, board=board)
    assert result.status == "cancelled"
    assert result.text == CANCELLED_SENTINEL
    _assert_island_untouched(marker, before)
    lend = lend_turns_dir("writer")
    # mkdir happens before run; persist_turn must not write the sentinel body.
    if lend.exists():
        for path in lend.glob("*.md"):
            body = path.read_text(encoding="utf-8")
            assert CANCELLED_SENTINEL not in body


def test_borrowed_search_project_absent_on_live_worker(seat_env, tmp_path, monkeypatch):
    """source: shape
    Default factory (not a hand-built WorkerAgent) omits search_project."""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    captured = {}

    class CaptureWorker:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def run(self, *a, **k):
            return ("ok", SimpleNamespace())

    monkeypatch.setattr("xlii.seat_run.WorkerAgent", CaptureWorker)
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(borrowed=True)
    board.post(ticket)
    run_seat_ticket(ticket, cfg, board=board)
    omit = captured.get("omit_tools") or ()
    assert "search_project" in omit
    assert captured.get("role") == "explore"
    assert captured.get("worker_writes") is False


def test_borrowed_factory_failure_completes_board_done(seat_env, tmp_path):
    """source: spec proposals/house-team.md P4b (borrowed isolation without MUC)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(borrowed=True)
    board.post(ticket)

    def _boom_factory(*_a, **_k):
        raise RuntimeError("factory boom")

    result = run_seat_ticket(ticket, cfg, board=board, worker_factory=_boom_factory)
    assert result.status == "error"
    assert "RuntimeError: factory boom" in (result.reason or "")
    lane, _stored_ticket, stored_result = board.get(ticket.id)
    assert lane == "done"
    assert stored_result is not None
    assert stored_result.status == "error"


def test_borrowed_refuse_private_island_path(seat_env, tmp_path):
    """source: invariant borrowed refuse private island path"""
    _roster({"writer": {"persona": "writer", "cap": "worker", "hire": "read", "brain": "pool"}})
    island = private_island_dir("writer") / "turns" / "keep.md"
    island.parent.mkdir(parents=True)
    island.write_text("x\n")
    assert refuse_path(island, borrowed=True, seat="writer") is not None
    lend = lend_turns_dir("writer") / "ok.md"
    lend.parent.mkdir(parents=True)
    lend.write_text("ok\n")
    assert refuse_path(lend, borrowed=True, seat="writer") is None


def test_market_assignee_still_skipped_by_farm_consider(seat_env, tmp_path):
    """source: spec proposals/house-team.md P4b (borrowed isolation without MUC)
    PR 12 does not wire daemon consider — assigned market stays skipped."""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    ticket = Ticket.make(
        kind=KIND_MARKET, job="explore", task="look", assignee="writer",
    )
    assert skip_reason(ticket, cfg) == "assignee set; SeatRunner not wired"


def test_this_file_does_not_import_xmpp():
    """source: shape"""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    joined = " ".join(names)
    assert "slixmpp" not in joined
    assert "farm_xmpp" not in joined
