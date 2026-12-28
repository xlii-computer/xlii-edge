"""Job receipts name the brain that served them (proposals/seat-jids.md S4,
owner 2026-10-11)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.test_seat_run import _cfg, _roster, _ticket
from xlii.farm import JobResult, brain_line
from xlii.farm_muc import encode_result, parse_farm_body
from xlii.job_board import JobBoard


@pytest.fixture
def seat_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


def test_a_receipt_carries_its_brain_across_the_room_and_a_room_cannot_stuff_it():
    """source: owner 2026-10-11 "we need reciept on the bots.. so if sample_seat@sample.xlii.work changes from claude to glm or kimi or muse.. people know" """
    r = JobResult(id="a" * 32, status="done", node="throne", job="explore", text="ok",
                  brain={"provider": "anthropic", "model": "claude-sonnet-5", "spec": "home"})
    op, data = parse_farm_body(encode_result(r))
    back = JobResult.from_dict(data["result"])
    assert back.brain == {"provider": "anthropic", "model": "claude-sonnet-5", "spec": "home"}
    assert brain_line(back) == "served by anthropic · claude-sonnet-5"
    hostile = dict(r.to_dict(), brain={"provider": "x" * 500, "model": "grok\n4.7", "secret": "k", "spec": 7})
    assert JobResult.from_dict(hostile).brain == {"provider": "x" * 80, "model": "grok 4.7", "spec": "7"}
    old = {k: v for k, v in r.to_dict().items() if k != "brain"}                # a node from before
    assert JobResult.from_dict(old).brain == {} and brain_line(JobResult.from_dict(old)) == ""
    assert "brain" not in JobResult(id="b" * 32, status="done", node="n", job="explore").to_dict()


def test_the_provider_is_named_for_every_kind_of_brain():
    """source: spec proposals/seat-jids.md S4 (receipts name the brain: provider and model)"""
    from xlii.brains import brain_provider, receipt_brain_for

    cfg = SimpleNamespace(home={"provider": "anthropic"}, gigwork={})
    assert brain_provider("model:grok-4.7", cfg) == "xai" and brain_provider("pool", cfg) == "xai"
    assert brain_provider("home", cfg) == "anthropic"
    assert brain_provider("gig:kimi", cfg) == "kimi"
    assert receipt_brain_for("model:grok-4.7", "grok-4.7", cfg) == {"provider": "xai", "model": "grok-4.7",
                                                                   "spec": "model:grok-4.7"}


def test_a_house_run_files_the_brain_its_last_turn_ran_on(seat_env, tmp_path):
    """source: live 2026-10-26 the token ledger knew dj ran on grok-4.7 (`"brain":"model:grok-4.7","model":"grok-4.7"`) while the ticket said nothing of it"""
    from xlii.seat_run import run_seat_ticket

    _roster({"dj": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="dj", task="put the radio on")
    board.post(ticket)

    def oneshot(persona, task, **kw):
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        agent.session.on_turn_brain("model:grok-4.7", "grok-4.7")       # what the ledger hook reports
        return "Radio on — rock and roll."

    result = run_seat_ticket(ticket, cfg, board=board, oneshot=oneshot)
    assert result.status == "done"
    assert result.brain == {"provider": "xai", "model": "grok-4.7", "spec": "model:grok-4.7"}
    on_disk = json.loads((tmp_path / "board" / "done" / f"{ticket.id}.json").read_text())
    assert on_disk["brain"] == {"provider": "xai", "model": "grok-4.7", "spec": "model:grok-4.7"}


def test_the_ledger_hook_tells_the_session_which_brain_served_the_turn(monkeypatch, tmp_path):
    """source: invariant the brain a seat run's receipt names is the one the token ledger wrote for that turn, never a guess"""
    from xlii import brain_ledger

    monkeypatch.setattr(brain_ledger, "append_lines", lambda lines, **kw: len(lines))
    heard = []
    agent = SimpleNamespace(session=SimpleNamespace(seat_name="dj", door_surface="repl",
                                                   on_turn_brain=lambda spec, model: heard.append((spec, model))),
                            chat_backend=None, cfg=None, project=None)
    stats = SimpleNamespace(orch=SimpleNamespace(model="grok-4.7", prompt_tokens=10, completion_tokens=5),
                            workers=None, judges=None, tier="", effort=None)
    assert brain_ledger.record_agent_turn(agent, stats) == 1
    assert heard == [("model:grok-4.7", "grok-4.7")]


def test_a_run_that_stopped_before_finishing_still_names_its_brain(seat_env, tmp_path):
    """source: invariant a receipt names the brain that served whether the run finished or stopped short — the stop is part of that brain's record"""
    from xlii.seat_run import run_seat_ticket

    _roster({"dj": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="dj", task="build two playlists")
    board.post(ticket)

    def stops(persona, task, **kw):
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        agent.session.on_turn_brain("model:grok-4.7", "grok-4.7")
        return "I'll rebuild both lists from the files themselves."

    result = run_seat_ticket(ticket, cfg, board=board, oneshot=stops)
    assert result.status == "error" and result.reason.startswith("stopped before finishing")
    assert result.brain["model"] == "grok-4.7"
