"""Dispatch passes should_stop to nested workers (house-team PR 2)."""

from __future__ import annotations

from types import SimpleNamespace

from tests.helpers import make_agent, make_msg
from tests.test_gigwork import _resp
from xlii.worker_agent import CANCELLED_SENTINEL


def test_dispatch_cancel_mid_worker_returns_sentinel_without_second_create(tmp_path):
    """source: invariant dispatch cancel mid worker returns sentinel without second create"""
    agent = make_agent(tmp_path)
    agent._cancel_requested = False
    agent.cfg.max_worker_iterations = 4
    calls: list[int] = []

    class _Completions:
        def create(self, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                agent._cancel_requested = True
                msg = make_msg("", [("read_file", {"path": "missing.txt"})])
                return _resp(msg)
            raise AssertionError("create called after cancel")

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
        label="primary",
    )
    agent.pool.acquire = lambda: clients
    agent.pool.report_success = lambda _c: None

    text, stats = agent._run_worker({"task": "investigate", "role": "explore"})
    assert CANCELLED_SENTINEL in text
    assert len(calls) == 1
    assert stats.iterations >= 1


def test_dispatch_default_live_produces_history_shape(tmp_path):
    """source: shape"""
    agent = make_agent(tmp_path)
    agent.cfg.max_worker_iterations = 2
    scripted = [_resp(make_msg("done", None))]

    class _Completions:
        def __init__(self):
            self._it = iter(scripted)

        def create(self, **kwargs):
            return next(self._it)

    clients = SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
        label="primary",
    )
    agent.pool.acquire = lambda: clients
    agent.pool.report_success = lambda _c: None

    text, stats = agent._run_worker({"task": "look", "role": "explore"})
    assert "done" in text
    assert "--- worker[primary]" in text
    assert stats.iterations == 1
