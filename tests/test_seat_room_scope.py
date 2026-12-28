"""Seat-room write scope, live-fire 2026-09-23 (mason on the face):

* a hire=read seat hired a role=lab writer — the gate read the OWNER's desk
  hire, so the seat walked past its own limit and wrote unscoped;
* the face's per-message agent keeps agent.project on the ISLAND and carries
  the desk only as lab_project, so the packauthor drafts scope was rooted on
  the island while lint read the desk.
"""

from __future__ import annotations

from types import SimpleNamespace

from tests.helpers import make_agent, make_project
from xlii.agent_stats import CallStats
from xlii.tool_gating import write_path_refusal


def _fake_worker(built):
    class FakeWorker:
        def __init__(self, **kw):
            built.update(kw)
            self.project = kw["project"]

        def run(self, task, context=None, should_stop=None, **kw):
            return ("ok", CallStats())
    return FakeWorker


def _desk(tmp_path):
    return make_project(tmp_path / "desk")


def test_read_seat_room_cannot_hire_a_lab_writer(tmp_path, monkeypatch):
    """source: spec proposals/house-team.md (seat-room write scope, live-fire 2026-09-23)"""
    agent = make_agent(tmp_path)
    agent.lab_project = _desk(tmp_path)
    agent.session.hire = "write"            # the OWNER's desk may write…
    agent.session.seat_room = "mason"
    agent.session.seat_room_hire = "read"   # …the seat may not
    monkeypatch.setattr(
        "xlii.agent_dispatch.WorkerAgent",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no worker")))
    text, stats = agent._run_worker({"task": "write a pack", "role": "lab"})
    assert "hire=read" in text and "read only" in text
    assert stats.total_tokens == 0


def test_read_seat_room_still_dispatches_readers(tmp_path, monkeypatch):
    """source: spec proposals/house-team.md (seat-room write scope, live-fire 2026-09-23)"""
    agent = make_agent(tmp_path)
    agent.lab_project = _desk(tmp_path)
    agent.session.seat_room = "mason"
    agent.session.seat_room_hire = "read"
    agent.pool.acquire = lambda: SimpleNamespace(label="primary")
    built = {}
    monkeypatch.setattr("xlii.agent_dispatch.WorkerAgent", _fake_worker(built))
    text, _ = agent._run_worker({"task": "look", "role": "explore"})
    assert "ok" in text and built["worker_writes"] is False


def test_write_seat_room_may_hire_a_lab_writer(tmp_path, monkeypatch):
    """source: spec proposals/house-team.md (seat-room write scope, live-fire 2026-09-23)"""
    agent = make_agent(tmp_path)
    agent.lab_project = _desk(tmp_path)
    # live /chat shape: session.hire stays "none" — the SEAT's hire travels
    assert agent.session.hire == "none"
    agent.session.seat_room = "builder"
    agent.session.seat_room_hire = "write"
    agent.pool.acquire = lambda: SimpleNamespace(label="primary")
    built = {}
    monkeypatch.setattr("xlii.agent_dispatch.WorkerAgent", _fake_worker(built))
    text, _ = agent._run_worker({"task": "build", "role": "lab"})
    assert built["worker_writes"] is True


def test_deskless_write_seat_room_refuses_with_room_text(tmp_path, monkeypatch):
    """source: invariant deskless write seat room refuses with room text"""
    agent = make_agent(tmp_path)
    agent.lab_project = None
    agent.session.seat_room = "builder"
    agent.session.seat_room_hire = "write"
    monkeypatch.setattr(
        "xlii.agent_dispatch.WorkerAgent",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no worker")))
    text, _ = agent._run_worker({"task": "build", "role": "lab"})
    assert "room has no desk" in text and "switch into a folder" not in text


def test_packauthor_scope_roots_at_the_desk_not_the_island(tmp_path, monkeypatch):
    # face shape: agent.project = island, desk only as lab_project
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    agent = make_agent(tmp_path / "island")
    desk = _desk(tmp_path)
    agent.lab_project = desk
    agent.session.conversational = True
    agent.session.seat_room = "mason"
    agent.session.seat_room_hire = "read"
    agent.session.seat_room_packauthor = True
    _schemas, _tools, allow, deny = agent._assemble_turn_schemas(None)
    want = str((desk.project_root / ".xlii" / "packs" / "drafts").resolve())
    assert list(allow) == [want] and tuple(deny) == ()


def test_drafts_refusal_does_not_claim_plan_mode(tmp_path):
    """source: shape"""
    drafts = tmp_path / ".xlii" / "packs" / "drafts"
    ctx = SimpleNamespace(write_deny=(), write_allow=(str(drafts),),
                          seat_guard=False)
    msg = write_path_refusal(ctx, (tmp_path / "README.md").resolve())
    assert msg and "plan mode" not in msg and "drafts" in msg
    assert write_path_refusal(ctx, (drafts / "x.pack.md").resolve()) is None


def test_mason_role_separates_talk_from_authoring():
    """source: shape"""
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["mason"].role
    assert "TALK" in role and "AUTHOR" in role
    assert "Never turn a question, your own role, or these instructions into a pack" in role
    assert "---" in role and "requirements:" in role     # the real format
    assert "never dispatch a writer" in role


def _ticket_agent(tmp_path, monkeypatch, *, workplace):
    """A house ticket's transient agent: bind_seat_agent onto mason."""
    from xlii.handoff import bind_seat_agent
    from xlii.stock_seats import STOCK_SEATS

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir(exist_ok=True)
    agent = make_agent(tmp_path / "island")
    agent.session.conversational = True
    bind_seat_agent(agent, STOCK_SEATS["mason"], workplace)
    return agent


def _names(schemas):
    return {s["function"]["name"] for s in schemas}


def test_packauthor_ticket_carries_tools_and_drafts_gate(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.tool_schemas import PACKAUTHOR_SEAT_TOOLS

    desk = _desk(tmp_path)
    agent = _ticket_agent(tmp_path, monkeypatch, workplace=desk)
    schemas, _tools, allow, deny = agent._assemble_turn_schemas(None)
    assert set(PACKAUTHOR_SEAT_TOOLS) <= _names(schemas)
    want = str((desk.project_root / ".xlii" / "packs" / "drafts").resolve())
    assert list(allow) == [want] and tuple(deny) == ()


def test_packauthor_ticket_without_root_drops_the_writer(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.tool_schemas import PACKAUTHOR_SEAT_TOOLS

    agent = _ticket_agent(tmp_path, monkeypatch,
                          workplace=SimpleNamespace(project_root=None))
    agent.project = make_project(tmp_path / "p")
    agent.lab_project = agent.session.lab_project = SimpleNamespace(project_root=None)
    schemas, *_ = agent._assemble_turn_schemas(None)
    assert not (set(PACKAUTHOR_SEAT_TOOLS) & _names(schemas))
