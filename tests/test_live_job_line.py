"""The live job line (2026-09-24): a seat working in the background shows
who · how long · what now (n tools) on its pill, so a 2-minute job never
looks hung. Live-fire: howie took 114s behind a static "running" pill."""

from __future__ import annotations

from types import SimpleNamespace

from tests.helpers import make_agent
from xlii import jobs as J


def _registry():
    return J.JobRegistry()


def _running_house(reg, gate):
    jid = reg.dispatch("house", "howie", lambda: gate.wait(5))
    for _ in range(200):
        job = reg.get(jid)
        if job.status == J.RUNNING:
            return jid
        import time
        time.sleep(0.01)
    raise AssertionError("job never started")


def test_house_job_is_live_from_its_first_second():
    """source: shape"""
    import threading

    reg, gate = _registry(), threading.Event()
    try:
        jid = _running_house(reg, gate)
        pill = J._pill(reg.get(jid), unseen=False)
        assert pill["live"] is True and pill["tools"] == 0
        assert "howie · 0:0" in pill["label"] and "thinking (0)" in pill["label"]
    finally:
        gate.set()


def test_note_tool_feeds_the_pill_and_repaints(monkeypatch):
    """source: shape"""
    import threading

    fired: list = []
    prev = J.set_job_listener(lambda: fired.append(1))
    reg, gate = _registry(), threading.Event()
    try:
        jid = _running_house(reg, gate)
        fired.clear()
        reg.NOTE_MIN_INTERVAL = 0.0
        reg.note_tool(jid, "read_file")
        reg.note_tool(jid, "grep")
        job = reg.get(jid)
        assert (job.activity, job.tools) == ("grep", 2)
        assert "grep (2)" in J._pill(job, unseen=False)["label"]
        assert len(fired) == 2
    finally:
        gate.set()
        J.set_job_listener(prev)


def test_bursts_are_throttled():
    """source: shape"""
    import threading

    fired: list = []
    prev = J.set_job_listener(lambda: fired.append(1))
    reg, gate = _registry(), threading.Event()
    try:
        jid = _running_house(reg, gate)
        fired.clear()
        for _ in range(20):                      # a burst of parallel reads
            reg.note_tool(jid, "read_file")
        assert reg.get(jid).tools == 20 and len(fired) <= 1
    finally:
        gate.set()
        J.set_job_listener(prev)


def test_finished_or_unknown_jobs_are_ignored():
    """source: spec docs/ARCHITECTURE.md §13 (the live job line, 2026-09-24)"""
    reg = _registry()
    reg.note_tool("nope", "read_file")            # never raises
    jid = reg.dispatch("house", "howie", lambda: "ok")
    reg.get(jid)._future.result(timeout=5)
    reg.note_tool(jid, "read_file")
    job = reg.get(jid)
    assert job.tools == 0
    assert J._pill(job, unseen=True)["live"] is False
    assert "·" not in J._pill_label(job)          # plain once it's done


def test_the_agent_reports_every_tool_it_starts(tmp_path):
    """source: shape"""
    agent = make_agent(tmp_path)
    (tmp_path / "a.txt").write_text("hi\n")
    seen: list = []
    agent.session.on_tool_start = seen.append

    def fake(*a, **k):
        if not getattr(fake, "done", False):
            fake.done = True
            calls = [
                SimpleNamespace(id="c0", function=SimpleNamespace(
                    name="read_file", arguments='{"path": "a.txt"}')),
                SimpleNamespace(id="c1", function=SimpleNamespace(
                    name="list_dir", arguments='{"path": "."}')),
                SimpleNamespace(id="c2", function=SimpleNamespace(
                    name="write_file", arguments='{"path": "b.txt", "content": "x"}')),
            ]
            return (SimpleNamespace(content="x", tool_calls=calls), None, False)
        return (SimpleNamespace(content="done", tool_calls=None), None, False)

    agent._stream_orchestrator_iteration = fake
    agent.yolo = True
    agent.run_turn("go")
    assert seen == ["read_file", "list_dir", "write_file"]   # parallel pair, then the write


def test_a_broken_callback_never_breaks_the_turn(tmp_path):
    """source: invariant a broken callback never breaks the turn"""
    agent = make_agent(tmp_path)
    (tmp_path / "a.txt").write_text("hi\n")

    def boom(name):
        raise RuntimeError("pill exploded")
    agent.session.on_tool_start = boom

    def fake(*a, **k):
        if not getattr(fake, "done", False):
            fake.done = True
            tc = SimpleNamespace(id="c0", function=SimpleNamespace(
                name="read_file", arguments='{"path": "a.txt"}'))
            return (SimpleNamespace(content="x", tool_calls=[tc]), None, False)
        return (SimpleNamespace(content="done", tool_calls=None), None, False)

    agent._stream_orchestrator_iteration = fake
    assert agent.run_turn("go")[0] == "done"


def test_a_house_ticket_wires_the_seat_to_its_job(tmp_path, monkeypatch):
    """source: shape"""
    from xlii import seat_run

    def fake_ticket(ticket, cfg, **kw):
        kw["on_tool"]("grep")
        return SimpleNamespace(status="done", text="ok")

    monkeypatch.setattr(seat_run, "run_seat_ticket", fake_ticket)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    from xlii.roster import save_roster, validate

    save_roster(validate({"v": 1, "seats": {
        "howie": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    noted: list = []
    order: dict = {}

    def dispatch(kind, name, fn, detail=None, **_kw):
        # the real registry hands back the id, THEN runs fn on its pool
        order["fn"] = fn
        return "h1"

    reg = SimpleNamespace(dispatch=dispatch, get=lambda jid: None,
                          note_tool=lambda jid, tool: noted.append((jid, tool)))
    board = SimpleNamespace(ensure=lambda: None, post=lambda t: None)
    seat_run.post_house_seat("howie", "look", SimpleNamespace(), registry=reg,
                             board=board, publish=lambda *a, **k: None)
    order["fn"]()
    assert noted == [("h1", "grep")]
