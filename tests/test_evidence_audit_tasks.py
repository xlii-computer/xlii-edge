"""Stock tasks that turn the evidence-audit skills into repeatable workflows."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from xlii import tasks as T
from xlii.repl_cmds import register_all

register_all()

STOCK_SKILLS = {
    "evidence-investigate": "evidence-led-investigation",
    "ci-workflow-audit": "ci-and-test-audit",
    "ci-focused-test-audit": "ci-and-test-audit",
}


def _xli(tmp_path: Path) -> Path:
    d = tmp_path / ".xlii"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load(tmp_path: Path, name: str) -> T.Pipeline:
    return T.load_pipeline(_xli(tmp_path), name)


def test_evidence_audit_tasks_are_present_and_valid(tmp_path):
    """source: spec proposals/now/2026-11-02-evidence-audit-tasks.md"""
    names = {p.stem for p in T.stock_tasks_dir().glob("*.toml")}
    assert STOCK_SKILLS.keys() <= names
    entries = dict(T.list_pipeline_entries(_xli(tmp_path)))
    for name in STOCK_SKILLS:
        pipeline = _load(tmp_path, name)
        assert pipeline.name == name
        assert pipeline.steps
        assert entries[name] == "stock"


def test_each_task_attaches_its_skill_before_any_evidence_step(tmp_path):
    """source: spec proposals/now/2026-11-02-evidence-audit-tasks.md"""
    for name, skill in STOCK_SKILLS.items():
        first = _load(tmp_path, name).steps[0]
        assert first.kind == T.KIND_SLASH
        assert first.body == f"/skill {skill}"


def test_investigation_requires_a_question_and_bounds_its_scope(tmp_path):
    """source: spec proposals/now/2026-11-02-evidence-audit-tasks.md"""
    pipeline = _load(tmp_path, "evidence-investigate")
    with pytest.raises(T.TaskParseError):
        T.bind_task_args(pipeline.params, [])
    bound = T.bind_task_args(pipeline.params, ["Which path handles retries?"])
    assert bound == {"question": "Which path handles retries?", "scope": "."}
    assert {p.name: p.kind for p in pipeline.params}["scope"] == "folder"
    assert "read-only" in pipeline.steps[-1].body
    assert "partially answered, or unresolved" in pipeline.steps[-1].body


def test_workflow_audit_is_explicitly_unexecuted(tmp_path):
    """source: spec proposals/now/2026-11-02-evidence-audit-tasks.md"""
    pipeline = _load(tmp_path, "ci-workflow-audit")
    assert not any("python -m pytest" in step.body for step in pipeline.steps if step.kind == T.KIND_SHELL)
    assert "Baseline: unexecuted" in pipeline.steps[-1].body
    assert "Do not run tests, edit files, or perform mutation testing" in pipeline.steps[-1].body


def test_focused_audit_has_no_full_suite_default_and_quotes_target(tmp_path):
    """source: spec proposals/now/2026-11-02-evidence-audit-tasks.md"""
    pipeline = _load(tmp_path, "ci-focused-test-audit")
    with pytest.raises(T.TaskParseError):
        T.bind_task_args(pipeline.params, [])
    bound = T.bind_task_args(pipeline.params, ["tests/test_example.py", "Can this oracle fail?"])
    assert bound == {"target": "tests/test_example.py", "question": "Can this oracle fail?"}
    focused = next(step for step in pipeline.steps if step.id == "focused")
    assert focused.on_failure == "audit"
    assert focused.body == "python -m pytest {{target}} -q"
    resolved = T.substitute(
        focused.body,
        {"prev": "", **T.bind_task_args(pipeline.params, ["tests; echo unexpected", "question"])},
        kind=T.KIND_SHELL,
    )
    assert "'tests; echo unexpected'" in resolved
    assert T.pipeline_has_branching(pipeline)
    assert "focused ─fail→ audit" in "\n".join(T.render_plan(pipeline))


def test_focused_failure_skips_green_note_and_reaches_audit(tmp_path, monkeypatch):
    """source: spec proposals/now/2026-11-02-evidence-audit-tasks.md"""
    import os
    import shlex
    import sys

    from helpers import FakeConsole, make_agent, make_cfg, script_iterations
    from xlii.repl_state import REPLState

    # the task's shell line runs `python -m pytest`: the interpreter this test
    # runs under answers to that name, on a machine that has only `python3`
    # (speak-easy #42; Linux review gate host). A two-line script, not a
    # link: a link to a venv's python from outside the venv is the base
    # interpreter, with none of the venv's packages, and `python -m pytest`
    # then dies of "No module named pytest" where the red test should run.
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python").write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    (shim / "python").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}{os.pathsep}{os.environ.get('PATH', '')}")

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "--allow-empty", "-qm", "baseline"],
        cwd=tmp_path,
        check=True,
    )
    test_file = tmp_path / "test_red.py"
    test_file.write_text("def test_red():\n    assert False\n")
    agent = make_agent(tmp_path, cfg=make_cfg())
    script_iterations(agent, ("Baseline and focused failure audited.", None))
    state = REPLState(
        console=FakeConsole(), agent=agent, project=agent.project,
        cfg=agent.cfg, pool=agent.pool,
    )
    outcome = T.run_pipeline(
        _load(tmp_path, "ci-focused-test-audit"),
        state.as_context_dict(),
        confirm_shell=False,
        args={"target": str(test_file), "question": "What does this failure establish?"},
    )
    assert [step.index for step in outcome.steps] == [1, 2, 3, 5]
    assert outcome.had_errors
    # the focused step failed because the red test ran and failed, not because
    # the command could not start: any failure takes the same road to the audit
    assert not outcome.steps[2].ok and "1 failed" in outcome.steps[2].carry
    assert "No module named" not in outcome.steps[2].detail
    assert outcome.carry == "Baseline and focused failure audited."
    assert "attached skill" in outcome.steps[0].carry
    assert "ci-and-test-audit" in outcome.steps[0].carry
