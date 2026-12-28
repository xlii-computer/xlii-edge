"""Task+ T+P5 — typed-verdict (jev) routing: a slash/plugin step routes to a
branch off its TYPED output, with NO writer in the loop."""

from __future__ import annotations

import json
from pathlib import Path

from helpers import FakeConsole, make_agent, make_cfg
from xlii import tasks as T
from xlii.repl_state import REPLState
from xlii.commands import REPLCommand, register_repl_command


def _state(tmp_path: Path, *, agent=None) -> REPLState:
    agent = agent or make_agent(tmp_path, cfg=make_cfg())
    (tmp_path / ".xlii").mkdir(parents=True, exist_ok=True)
    return REPLState(
        console=FakeConsole(),
        agent=agent,
        project=agent.project,
        cfg=agent.cfg,
        pool=agent.pool,
    )


def _register_fake_jev(name: str, verdict_json: str) -> None:
    """A fake /plugin-call-shaped command that emits a canned Jev verdict."""
    register_repl_command(REPLCommand(
        name=name,
        handler=lambda line, ctx: (ctx["console"].print(verdict_json) or True),
        description="fake jev", repls=["code", "chat"],
    ))


def _choice_toml(xli: Path, call_cmd: str) -> None:
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "jroute.toml").write_text(
        'name = "jroute"\n'
        'description = "jev choice routing demo"\n'
        "[[step]]\n"
        'id = "decide"\n'
        f'slash = "/{call_cmd}"\n'
        "[step.route]\n"
        'answer = "call"\n'
        "\n"
        "[[step]]\n"
        'id = "go"\n'
        'run = "printf went-go"\n'
        "\n"
        "[[step]]\n"
        'id = "no"\n'
        'run = "printf went-no"\n'
        "\n"
        "[[edge]]\n"
        'from = "decide"\n'
        'when = { branch = "go" }\n'
        'to = "go"\n'
        "\n"
        "[[edge]]\n"
        'from = "decide"\n'
        'when = { branch = "no" }\n'
        'to = "no"\n'
    )


def _verdict(choice: str, conf: float = 0.9) -> str:
    return json.dumps({"model": "jev-1.13.0", "answers": {
        "call": {"type": "choice", "choice": choice, "confidence": conf}}})


def test_choice_routes_to_matching_arm(tmp_path):
    """source: spec proposals/done/task+plus.md T+P5 (jev routing)"""
    _register_fake_jev("fakejev_go", _verdict("go"))
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    _choice_toml(xli, "fakejev_go")
    p = T.load_pipeline(xli, "jroute")
    assert T.pipeline_has_branching(p)
    out = T.run_pipeline(p, st.as_context_dict(), confirm_shell=False)
    assert out.ok
    # No agent step ran — the decision was Jev's, deterministically.
    assert [s.kind for s in out.steps] == ["slash", "shell"]
    assert out.carry.strip() == "went-go"


def test_choice_routes_to_the_other_arm(tmp_path):
    """source: spec proposals/done/task+plus.md T+P5 (jev routing)"""
    _register_fake_jev("fakejev_no", _verdict("no"))
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    _choice_toml(xli, "fakejev_no")
    p = T.load_pipeline(xli, "jroute")
    out = T.run_pipeline(p, st.as_context_dict(), confirm_shell=False)
    assert out.ok
    assert out.carry.strip() == "went-no"
    assert [s.resolved for s in out.steps][-1] == "printf went-no"


def test_unmatched_choice_fails_closed(tmp_path):
    # Jev returns a key with no matching edge → routing failure, fail closed
    # (never fall through and run every arm).
    """source: spec proposals/done/task+plus.md T+P5 (jev routing)"""
    _register_fake_jev("fakejev_bad", _verdict("maybe"))
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    _choice_toml(xli, "fakejev_bad")
    p = T.load_pipeline(xli, "jroute")
    out = T.run_pipeline(p, st.as_context_dict(), confirm_shell=False)
    assert not out.ok
    assert out.failed_index == 0
    assert "no matching edge" in (out.steps[0].detail or "")
    # Neither arm ran.
    assert all(s.kind != "shell" for s in out.steps)


def test_low_confidence_choice_fails_closed(tmp_path):
    """source: shape"""
    _register_fake_jev("fakejev_lowconf", _verdict("go", conf=0.2))
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "jconf.toml").write_text(
        'name = "jconf"\n'
        "[[step]]\n"
        'id = "decide"\n'
        'slash = "/fakejev_lowconf"\n'
        "[step.route]\n"
        'answer = "call"\n'
        "min_confidence = 0.6\n"
        "\n"
        "[[step]]\n"
        'id = "go"\n'
        'run = "printf went-go"\n'
        "\n"
        "[[edge]]\n"
        'from = "decide"\n'
        'when = { branch = "go" }\n'
        'to = "go"\n'
    )
    p = T.load_pipeline(xli, "jconf")
    out = T.run_pipeline(p, st.as_context_dict(), confirm_shell=False)
    assert not out.ok
    assert "confidence" in (out.steps[0].detail or "")


def _noul_toml(xli: Path, call_cmd: str) -> None:
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "jnoul.toml").write_text(
        'name = "jnoul"\n'
        "[[step]]\n"
        'id = "gate"\n'
        f'slash = "/{call_cmd}"\n'
        "[step.route]\n"
        'answer = "pass"\n'
        "threshold = 0.5\n"
        'above = "keep"\n'
        'below = "drop"\n'
        "\n"
        "[[step]]\n"
        'id = "keep"\n'
        'run = "printf kept"\n'
        "\n"
        "[[step]]\n"
        'id = "drop"\n'
        'run = "printf dropped"\n'
        "\n"
        "[[edge]]\n"
        'from = "gate"\n'
        'when = { branch = "keep" }\n'
        'to = "keep"\n'
        "\n"
        "[[edge]]\n"
        'from = "gate"\n'
        'when = { branch = "drop" }\n'
        'to = "drop"\n'
    )


def _noul(v: float) -> str:
    return json.dumps({"answers": {"pass": {"type": "noul", "noul": v}}})


def test_noul_above_threshold_routes_keep(tmp_path):
    """source: shape"""
    _register_fake_jev("fakejev_hi", _noul(0.98))
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    _noul_toml(xli, "fakejev_hi")
    p = T.load_pipeline(xli, "jnoul")
    out = T.run_pipeline(p, st.as_context_dict(), confirm_shell=False)
    assert out.ok
    assert out.carry.strip() == "kept"


def test_noul_below_threshold_routes_drop(tmp_path):
    """source: shape"""
    _register_fake_jev("fakejev_lo", _noul(0.02))
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    _noul_toml(xli, "fakejev_lo")
    p = T.load_pipeline(xli, "jnoul")
    out = T.run_pipeline(p, st.as_context_dict(), confirm_shell=False)
    assert out.ok
    assert out.carry.strip() == "dropped"


def test_route_on_non_slash_step_is_rejected(tmp_path):
    """source: shape"""
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "jbad.toml").write_text(
        'name = "jbad"\n'
        "[[step]]\n"
        'id = "decide"\n'
        'run = "echo hi"\n'
        "[step.route]\n"
        'answer = "call"\n'
    )
    try:
        T.load_pipeline(xli, "jbad")
        assert False, "expected a parse error for route on a non-slash step"
    except T.TaskParseError as e:
        assert "route is only valid on a slash step" in str(e)


def test_route_without_edges_is_rejected(tmp_path):
    """source: spec proposals/done/task+plus.md T+P5 (jev routing)"""
    st = _state(tmp_path)
    xli = Path(st.project.xli_dir)
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / "jnoedge.toml").write_text(
        'name = "jnoedge"\n'
        "[[step]]\n"
        'id = "decide"\n'
        'slash = "/fakejev_go"\n'
        "[step.route]\n"
        'answer = "call"\n'
    )
    try:
        T.load_pipeline(xli, "jnoedge")
        assert False, "expected a parse error for a route step with no edges"
    except T.TaskParseError as e:
        assert "at least one [[edge]]" in str(e)
