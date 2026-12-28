"""brains B4 + B5 — the ledger, the throne's one-way pull, budget hints.

Gate B4 (proposals/brains.md): a talk turn, a seat job and a gig turn each add
one line with the right agent, brain and model; the panel's totals equal the
sum of the lines. On the throne a node's lines arrive by the throne's
read-only query, tagged with the node; the node is never sent anything.

Gate B5: a cap crossed by a job shows one hint; the job finishes; the next
crossing in the same window shows nothing.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from xlii import brain_budget as BB
from xlii import brain_ledger as BL
from xlii.agent_stats import CallStats, TurnStats


def _stats(model="grok-4.7", tin=1000, tout=200, cached=600, usd=0.01, workers=None):
    s = TurnStats()
    s.orch = CallStats(model=model, prompt_tokens=tin, completion_tokens=tout,
                       cached_tokens=cached, cost_usd=usd)
    if workers:
        s.workers = CallStats(model=workers, prompt_tokens=500, completion_tokens=50, cost_usd=None)
    return s


def _agent(name="", *, seat="", conversational=True, backend=None, cfg=None, surface="face"):
    proj = SimpleNamespace(name=f"chat/{name}" if name else "iXaac-lab")
    sess = SimpleNamespace(seat_name=seat, conversational=conversational, door_surface=surface)
    return SimpleNamespace(project=proj, session=sess, chat_backend=backend,
                           cfg=cfg or SimpleNamespace(brain_budgets={}))


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    return tmp_path / "ledger"


def test_gate_talk_seat_job_and_gig_turns_each_add_one_line(ledger):
    """source: spec proposals/brains.md B4–B5 (the ledger, the throne's pull, budget hints)"""
    from xlii.chat_backend import OpenAICompatBackend

    gig = OpenAICompatBackend.__new__(OpenAICompatBackend)
    gig.label, gig.model = "meta-muse", "muse-spark-1.3"
    assert BL.record_agent_turn(_agent("mojo"), _stats()) == 1                       # talk
    assert BL.record_agent_turn(_agent("howie", surface="house"), _stats("grok-4.6")) == 1  # seat job
    assert BL.record_agent_turn(_agent("scribe", backend=gig), _stats("muse-spark-1.3", usd=None)) == 1
    rows = BL.read_lines()
    assert [(r["agent"], r["brain"], r["model"]) for r in rows] == [
        ("mojo", "model:grok-4.7", "grok-4.7"),
        ("howie", "model:grok-4.6", "grok-4.6"),
        ("scribe", "gig:meta-muse", "muse-spark-1.3"),
    ]
    assert rows[0]["cached"] == 600 and rows[2]["usd"] is None   # tokens only, no invented dollar
    by_brain = BL.totals(rows, "brain")
    assert sum(b["in"] for b in by_brain.values()) == sum(r["in"] for r in rows)
    assert by_brain["gig:meta-muse"]["unpriced"] == 1
    assert round(sum(b["usd"] for b in by_brain.values()), 6) == 0.02


def test_workers_get_their_own_line(ledger):
    """source: spec proposals/brains.md B4–B5 (the ledger, the throne's pull, budget hints)"""
    BL.record_agent_turn(_agent("", conversational=False), _stats(workers="grok-build-0.1"))
    rows = BL.read_lines()
    assert [(r["role"], r["agent"], r["model"]) for r in rows] == [
        ("orch", "code", "grok-4.7"), ("workers", "code", "grok-build-0.1")]
    assert BL.totals(rows, "agent")["code"]["turns"] == 1


def test_a_turn_with_no_tokens_writes_nothing(ledger):
    """source: shape"""
    assert BL.record_agent_turn(_agent("mojo"), TurnStats()) == 0
    assert not ledger.exists() or not list(ledger.glob("*.jsonl"))


def test_windows_and_month_files(ledger):
    """source: shape"""
    now = time.time()
    old = now - 40 * 86400
    BL.append_lines(BL.turn_lines(_stats(), surface="face", agent="a", brain="b", ts=old))
    BL.append_lines(BL.turn_lines(_stats(), surface="face", agent="a", brain="b", ts=now))
    assert len(list(ledger.glob("*.jsonl"))) == 2
    assert len(BL.read_lines(BL.window_start("month", now=now))) == 1
    assert len(BL.read_lines()) == 2
    assert BL.window_start("today", now=now) >= BL.window_start("week", now=now)


class _Node:
    """A read-only node conn — any write would be a bug, so there is none."""

    def __init__(self, files):
        self.files = files
        self.reads: list[str] = []

    def listdir(self, d):
        return [(n, False, len(b)) for n, b in self.files.items()]

    def read(self, path):
        self.reads.append(path)
        return self.files[path.rsplit("/", 1)[-1]]


def test_gate_throne_pulls_node_lines_one_way(ledger):
    """source: spec proposals/brains.md B4–B5 (the ledger, the throne's pull, budget hints)"""
    line = json.dumps({"ts": time.time(), "agent": "mojo", "brain": "model:grok-4.7",
                       "model": "grok-4.7", "role": "orch", "in": 10, "out": 2, "usd": 0.001})
    month = time.strftime("%Y-%m") + ".jsonl"
    node = _Node({month: (line + "\n").encode(), "notes.txt": b"x"})
    copied, errors = BL.pull_node_ledger(node, BL.DEFAULT_REMOTE_LEDGER, "laptop")
    assert (copied, errors) == (1, [])
    assert not hasattr(node, "write") and node.reads == [f"{BL.DEFAULT_REMOTE_LEDGER}/{month}"]
    rows = BL.read_lines()
    assert [r.get("node") for r in rows] == ["laptop"]
    assert BL.totals(rows, "node")["laptop"]["in"] == 10
    # Same size → skipped; the node's own panel (nodes=False) never shows it.
    assert BL.pull_node_ledger(node, BL.DEFAULT_REMOTE_LEDGER, "laptop") == (0, [])
    assert BL.read_lines(nodes=False) == []


def test_fabric_pull_carries_the_ledger(ledger, tmp_path):
    """source: spec proposals/brains.md B4–B5 (the ledger, the throne's pull, budget hints)"""
    from xlii import fabric

    month = time.strftime("%Y-%m") + ".jsonl"
    node = _Node({month: b'{"ts": 1, "in": 1}\n'})
    turns = tmp_path / "turns"
    persona = SimpleNamespace(name="mojo", turns_dir=turns, project_root=tmp_path / "p")

    class _Conn(_Node):
        def listdir(self, d):
            if d.endswith("ledger"):
                return super().listdir(d)
            raise FileNotFoundError(d)

    conn = _Conn(node.files)
    out = fabric.pull_roster({"laptop": {"remote": "lap"}}, connect=lambda r: conn,
                             resolve_persona=lambda n: persona)
    assert out.ledgers == [("laptop", 1)]
    assert (ledger / "nodes" / "laptop" / month).exists()


# ------------------------------------------------------------------ budgets

def _cfg(**caps):
    return SimpleNamespace(brain_budgets=caps)


def test_gate_a_cap_crossed_by_a_job_hints_once(ledger):
    """source: invariant gate a cap crossed by a job hints once"""
    cfg = _cfg(**{"agent:iris": {"day": 0.03}})
    agent = _agent("iris", surface="house", cfg=cfg)
    for _ in range(2):                      # $0.02 — under the cap, nothing
        BL.record_agent_turn(agent, _stats())
    assert BB.drain() == []
    BL.record_agent_turn(agent, _stats())   # $0.03 — crossed: one hint
    hints = BB.drain()
    assert [h["text"] for h in hints] == [
        "budget · iris spent $0.03 today (soft cap $0.03) · nothing was stopped"]
    BL.record_agent_turn(agent, _stats())   # still crossed, same window: nothing
    assert BB.drain() == []
    assert len(BL.read_lines()) == 4        # every turn still ran and was recorded


def test_brain_caps_and_unpriced_lines(ledger):
    """source: shape"""
    cfg = _cfg(**{"brain:gig:meta-muse": {"month": 0.001}, "agent:x": {"week": 1}})
    assert BB.parse_budgets(cfg) == [("brain", "gig:meta-muse", "month", 0.001)]
    lines = BL.turn_lines(_stats("muse", usd=None), surface="f", agent="scribe", brain="gig:meta-muse")
    BL.append_lines(lines)
    assert BB.crossed(cfg, lines) == []     # no price → never counts toward a cap
    lines = BL.turn_lines(_stats("muse", usd=0.5), surface="f", agent="scribe", brain="gig:meta-muse")
    BL.append_lines(lines)
    assert len(BB.crossed(cfg, lines)) == 1


def test_a_new_day_hints_again(ledger):
    """source: shape"""
    cfg = _cfg(**{"agent:iris": {"day": 0.005}})
    # yesterday = an hour before local midnight — not "86400 s ago", which lands
    # on the same date on a 25-hour DST day (red on 2026-11-01)
    day1 = BL.window_start("today") - 3600
    lines = BL.turn_lines(_stats(), surface="f", agent="iris", brain="b", ts=day1)
    BL.append_lines(lines)
    assert len(BB.crossed(cfg, lines, now=day1)) == 1
    lines = BL.turn_lines(_stats(), surface="f", agent="iris", brain="b")
    BL.append_lines(lines)
    assert len(BB.crossed(cfg, lines)) == 1


def test_gate_config_spend_totals_equal_the_lines(ledger, tmp_path):
    """source: spec proposals/brains.md B4–B5 (the ledger, the throne's pull, budget hints)"""
    from xlii import active_session
    from xlii.config import GlobalConfig
    from xlii.panes.face_config import FaceConfigPane
    from tests.test_serve_face import _fake_state

    BL.record_agent_turn(_agent("mojo"), _stats(usd=0.01))
    BL.record_agent_turn(_agent("howie"), _stats("grok-4.6", tin=3000, tout=0, cached=0, usd=0.02))
    BL.record_agent_turn(_agent("scribe"), _stats("muse", tin=10, tout=5, usd=None))
    state = _fake_state(tmp_path)
    state.cfg = GlobalConfig(model="grok-4.7")
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r.text for r in pane.render().rows}
    finally:
        active_session.set_active_session(prev)
    # 1200 + 3000 + 15 tokens; $0.01 + $0.02 priced; scribe tokens only.
    assert rows["spend:all"] == "all · 3 turns · 4.2k tok · $0.03 · 1 call unpriced"
    assert rows["spend:agent:howie"] == "agent howie · 1 turns · 3.0k tok · $0.02"
    assert rows["spend:brain:model:muse"] == "brain model:muse · 1 turns · 15 tok · 1 call unpriced"
    assert rows["spendwin"] == "window · today"
