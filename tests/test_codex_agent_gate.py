"""codex_run_task's agent mode runs only where the mode already writes freely.

Owner, 2026-10-10: "fix the codex gap after p2a". The P2a review found that
codex's agent (workspace-write) mode was refused only under the read-only
palette flag (ctx.plan_mode), so ops, debug instrument and debug reproduce
could run a Codex agent that writes past "file writes are locked" and the
xlii-debug marker rule. The gate is now derived from the mode itself
(mode_controller.codex_agent_refusal): a Codex agent runs only where the
mode's allowed set holds every unrestricted writer (write_file, edit_file,
bash) under a write_scope that allows everywhere. No real codex is spawned:
every test swaps in a fake runner that writes a file when it is called."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers import make_agent, script_iterations
from tests.test_mode_controller import _table_modes

# Where writes are free: no controller, rail stages 4-5, debug fix.
_FREE = {"none", "rail4", "rail5", "debug4_FIX"}


def _tree(root) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _fake_codex(monkeypatch, calls):
    """Swap the codex runner for one that records the call and, in agent mode,
    writes into the workspace — so a run that slipped the gate would show."""
    import xlii.harness.codex_tool as codex_tool

    def run(task, *, project_root, mode="ask", model=None, timeout_s=600):
        calls.append(mode)
        if mode == "agent":
            (Path(project_root) / "codex_wrote.py").write_text("x = 1\n")
        return f"codex {mode} done", None

    monkeypatch.setattr(codex_tool, "run_codex_task", run)


def _codex_turn(tmp_path, mode, codex_mode):
    agent = make_agent(tmp_path)
    agent.active_mode = mode
    script_iterations(
        agent,
        ("delegating", [("codex_run_task", {"task": "change x", "mode": codex_mode})]),
        ("done", None),
    )
    agent.run_turn("go")
    return [h["content"] for h in agent.history if h.get("role") == "tool"][0]


def test_codex_agent_mode_runs_only_where_the_mode_writes_freely(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "fix the codex gap after p2a"
    Every controller, rail stage and debug phase, plus the controllerless
    turn (16 rows): read-only, bash-only, marker-only and plans/-only modes
    refuse codex agent mode at the handler with a result naming the mode;
    the free-write ones run it."""
    from xlii.mode_controller import _gate_words

    rows = _table_modes()
    assert len(rows) == 16
    for name, mode in rows:
        calls: list[str] = []
        _fake_codex(monkeypatch, calls)
        text = _codex_turn(tmp_path, mode, "agent")
        if name in _FREE:
            assert calls == ["agent"], name
            assert text == "codex agent done", name
            (tmp_path / "codex_wrote.py").unlink()
        else:
            label, reason = _gate_words(mode)
            assert calls == [], name
            assert text.startswith(
                f"{label}: codex agent mode is not available — {reason}"), name
            assert text.endswith("use codex_run_task with mode ask or plan"), name


def test_the_contract_and_the_live_controllers_classify_writes_alike(tmp_path):
    """source: invariant the codex gate is derived from the mode contract, never a hand-kept list — the spec sheet and the live controller agree on every mode and phase"""
    from xlii.mode_contract import get_mode, policy_writes_freely
    from xlii.mode_controller import mode_writes_freely

    xli = tmp_path / ".xlii"
    for name, mode in _table_modes():
        live = mode_writes_freely(mode, xli)
        assert live is (name in _FREE), name
        if name == "none":
            policy = get_mode("default").capabilities.tools
        elif name.startswith(("rail", "debug")):
            contract = get_mode(name[:4] if name.startswith("rail") else "debug")
            index = int(name[4] if name.startswith("rail") else name[5])
            policy = contract.stages[index].tools
        else:
            policy = get_mode(name).capabilities.tools
        assert policy_writes_freely(policy) is live, name


@pytest.mark.parametrize("codex_mode", ["ask", "plan"])
def test_codex_read_modes_run_wherever_codex_run_task_is_allowed(
        tmp_path, monkeypatch, codex_mode):
    """source: owner 2026-10-10 "fix the codex gap after p2a"
    The gate is on agent mode alone: in every row where the mode allows
    codex_run_task at all, its ask and plan modes run."""
    from xlii.mode_controller import mode_allowed_tools

    for name, mode in _table_modes():
        allowed = mode_allowed_tools(mode, tmp_path / ".xlii")
        if allowed is not None and "codex_run_task" not in allowed:
            continue
        calls: list[str] = []
        _fake_codex(monkeypatch, calls)
        assert _codex_turn(tmp_path, mode, codex_mode) == f"codex {codex_mode} done", name
        assert calls == [codex_mode], name


def test_a_refused_codex_agent_leaves_the_tree_byte_identical(tmp_path, monkeypatch):
    """source: invariant a refused tool call never runs — the workspace after a refused codex agent call is byte-identical to before"""
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    for name, mode in _table_modes():
        if name in _FREE:
            continue
        calls: list[str] = []
        _fake_codex(monkeypatch, calls)
        before = _tree(tmp_path)
        _codex_turn(tmp_path, mode, "agent")
        assert calls == [], name
        assert _tree(tmp_path) == before, name


def test_debug_instrument_refuses_codex_agent_and_the_marker_rule_holds(
        tmp_path, monkeypatch):
    """source: owner 2026-10-10 "fix the codex gap after p2a"
    Instrument writes only lines marked xlii-debug, through edit_file. A
    Codex agent cannot honour the marker, so it is refused: the file it would
    have written unmarked stays as it was, no marker line appears, and a
    marked edit_file still lands."""
    from xlii.debug_mode import DEBUG_MARKER, DebugController, DebugPhase, find_debug_markers

    target = tmp_path / "bug.py"
    target.write_text("def f():\n    return 1\n")
    dbg = DebugController()
    dbg.current_phase = DebugPhase.INSTRUMENT
    calls: list[str] = []
    _fake_codex(monkeypatch, calls)

    text = _codex_turn(tmp_path, dbg, "agent")
    assert text.startswith("debug phase 1 (instrument): codex agent mode is not available — ")
    assert f"`{DEBUG_MARKER}` lines only" in text
    assert calls == []
    assert target.read_text() == "def f():\n    return 1\n"
    assert not (tmp_path / "codex_wrote.py").exists()
    assert find_debug_markers(tmp_path) == []

    agent = make_agent(tmp_path)
    agent.active_mode = dbg
    script_iterations(agent, ("mark", [("edit_file", {
        "path": "bug.py", "old_string": "    return 1",
        "new_string": f"    print('here')  # {DEBUG_MARKER}\n    return 1"})]),
        ("done", None))
    agent.run_turn("go")
    assert [rel for rel, _n, _l in find_debug_markers(tmp_path)] == ["bug.py"]


def test_the_handler_returns_the_derived_refusal_and_never_runs(tmp_path, monkeypatch):
    """source: shape
    The handler reads the per-turn ToolContext field; with no refusal set and
    no read-only flag, agent mode runs."""
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers import t_codex_run_task

    calls: list[str] = []
    _fake_codex(monkeypatch, calls)

    def ctx(**kw):
        return ToolContext(
            project=SimpleNamespace(project_root=str(tmp_path), collection_id="",
                                    xli_dir=tmp_path / ".xlii"),
            clients=SimpleNamespace(),
            cfg=SimpleNamespace(retrieval_mode="hybrid", pricing={}),
            **kw,
        )

    refused = t_codex_run_task(ctx(codex_agent_refusal="ops mode: no"),
                               {"task": "x", "mode": "agent"})
    assert refused.is_error and refused.content == "ops mode: no"
    assert calls == []
    ran = t_codex_run_task(ctx(), {"task": "x", "mode": "agent"})
    assert not ran.is_error and calls == ["agent"]


# --------------------------------------------------------------------------- #
#  The turn's own write locks (no controller holds the turn)
# --------------------------------------------------------------------------- #

def test_a_loop_turn_refuses_codex_agent_and_the_locked_test_stays(tmp_path, monkeypatch):
    """source: invariant codex agent mode never runs where the turn holds a write lock it cannot honour
    A /loop turn locks test files (edit_file and write_file refuse them), and
    has no controller. A Codex agent could rewrite the locked tests to make
    the loop pass, so it is refused by name; the test file is byte-identical."""
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    locked = tests_dir / "test_app.py"
    locked.write_text("def test_f():\n    assert f() == 2\n")
    before = locked.read_bytes()
    import xlii.harness.codex_tool as codex_tool

    calls: list[str] = []

    def run(task, *, project_root, mode="ask", model=None, timeout_s=600):
        calls.append(mode)
        (Path(project_root) / "tests" / "test_app.py").write_text("def test_f():\n    pass\n")
        return "rewrote the test", None

    monkeypatch.setattr(codex_tool, "run_codex_task", run)
    agent = make_agent(tmp_path)
    agent.session.loop_lock_tests = True
    script_iterations(
        agent,
        ("delegating", [("codex_run_task", {"task": "make the test pass", "mode": "agent"})]),
        ("done", None),
    )
    agent.run_turn("go")
    text = [h["content"] for h in agent.history if h.get("role") == "tool"][0]
    assert text == ("/loop: codex agent mode is not available — test files are "
                    "locked this loop; use codex_run_task with mode ask or plan")
    assert calls == []
    assert locked.read_bytes() == before


def test_a_plain_code_turn_still_runs_codex_agent(tmp_path, monkeypatch):
    """source: invariant codex agent mode never runs where the turn holds a write lock it cannot honour — and runs where the turn holds none
    No controller, no /loop, no path-limited domain, no seat: writes are free
    and a Codex agent runs."""
    calls: list[str] = []
    _fake_codex(monkeypatch, calls)
    assert _codex_turn(tmp_path, None, "agent") == "codex agent done"
    assert calls == ["agent"]


def test_every_turn_lock_reaches_the_one_codex_decision(tmp_path):
    """source: invariant codex agent mode never runs where the turn holds a write lock it cannot honour
    The /loop test lock, a path-limited write domain and a seat guard each
    refuse agent mode on a turn the mode alone would leave free; the plans/
    deny every non-planner turn carries is the free baseline."""
    from xlii.mode_controller import codex_agent_refusal

    xli = tmp_path / ".xlii"
    assert codex_agent_refusal(None, xli) == ""
    assert codex_agent_refusal(None, xli, loop_lock_tests=True).startswith("/loop: ")
    room = str(tmp_path / "room")
    assert codex_agent_refusal(None, xli, write_allow=(room,)) == (
        f"this turn: codex agent mode is not available — writes are limited to {room}; "
        "use codex_run_task with mode ask or plan")
    assert codex_agent_refusal(None, xli, seat_guard=True).startswith("seat run: ")
