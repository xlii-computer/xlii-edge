"""Durable jobs J1 in the task engine: the ``retry`` declaration on a step.

``retry = { on = [...], every = "20m", for = "24h" }`` parses, validates,
round-trips and shows in the plan. Outside a durable job a step that asks to
be tried later fails as before, and says the retry needs ``--durable``."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import tasks as T

_RETRY = 'retry = { on = ["quota", "throttled"], every = "20m", for = "24h" }'


def _write(tmp_path: Path, name: str, text: str) -> Path:
    xli = tmp_path / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(text)
    return xli


def test_retry_round_trips_through_toml_the_spec_and_the_plan(tmp_path):
    """source: spec proposals/durable-jobs.md J1"""
    xli = _write(tmp_path, "rt", f'name = "rt"\n[[step]]\nid = "audit"\nrun = "echo hi"\n{_RETRY}\n'
                                  '[[step]]\nrun = "cat"\n')
    pipe = T.load_pipeline(xli, "rt")
    want = {"on": ["quota", "throttled"], "every": "20m", "for": "24h"}
    assert pipe.steps[0].retry == want and pipe.steps[1].retry == {}
    spec = T.pipeline_as_spec(pipe)
    assert spec["steps"][0]["retry"] == want
    text = T.emit_pipeline_toml(spec)
    assert 'retry = { on = ["quota", "throttled"], every = "20m", for = "24h" }' in text
    T.write_pipeline_toml(xli, "rt", text)
    assert T.load_pipeline(xli, "rt").steps[0].retry == want
    assert any("(retry quota,throttled every 20m for 24h)" in ln for ln in T.render_plan(pipe))


@pytest.mark.parametrize("retry,match", [
    ('"often"', "must be a table"),
    ('{ on = ["quota"], every = "20m" }', "needs for"),
    ('{ on = [], every = "20m", for = "1h" }', "non-empty list"),
    ('{ on = ["weather"], every = "20m", for = "1h" }', "unknown class weather"),
    ('{ on = ["quota"], every = "soon", for = "1h" }', r"every: 'soon' is not a duration"),
    ('{ on = ["quota"], every = "2h", for = "1h" }', "for must be at least every"),
    ('{ on = ["quota"], every = "0s", for = "1h" }', "every must be more than zero"),
    ('{ on = ["quota"], every = "1m", for = "1h", max = 3 }', "unknown keys: max"),
])
def test_retry_is_validated(tmp_path, retry, match):
    """source: spec proposals/durable-jobs.md J1"""
    xli = _write(tmp_path, "bad", f'name = "bad"\n[[step]]\nrun = "x"\nretry = {retry}\n')
    with pytest.raises(T.TaskParseError, match=match):
        T.load_pipeline(xli, "bad")


def test_retry_is_refused_on_a_split_step(tmp_path):
    """source: spec proposals/durable-jobs.md J1"""
    xli = _write(tmp_path, "bad", 'name = "bad"\n'
                 f'[[step]]\nid = "fan"\nsplit = ["x", "y"]\njoin = "j"\n{_RETRY}\n'
                 '[[step]]\nid = "x"\nrun = "echo x"\n[[step]]\nid = "y"\nrun = "echo y"\n'
                 '[[step]]\nid = "j"\nrun = "cat"\n')
    with pytest.raises(T.TaskParseError, match="set it on its branch steps"):
        T.load_pipeline(xli, "bad")


def test_retry_parses_on_agent_and_slash_steps(tmp_path):
    """source: spec proposals/durable-jobs.md J1 (a retry on an agent or slash step parses; only shell steps signal)"""
    xli = _write(tmp_path, "ok", f'name = "ok"\n[[step]]\nask = "summarize"\n{_RETRY}\n')
    assert T.load_pipeline(xli, "ok").steps[0].retry["on"] == ["quota", "throttled"]


def test_a_foreground_retry_fails_as_before_and_names_the_retry(tmp_path):
    """source: spec proposals/durable-jobs.md J1"""
    pipe = T.Pipeline(name="p", steps=[
        T.Step(kind=T.KIND_SHELL, body='echo "xlii: retry 60 quota"; exit 1', id="a",
               retry={"on": ["quota"], "every": "20m", "for": "1h"}),
        T.Step(kind=T.KIND_SHELL, body="echo never", id="b"),
    ])
    ctx = {"console": None, "project": SimpleNamespace(project_root=tmp_path)}
    out = T.run_pipeline(pipe, ctx, yes=True)
    assert not out.ok and out.failed_index == 0 and out.retry is None
    assert "would retry on quota (retry needs --durable)" in out.steps[0].detail


def test_a_signal_whose_class_is_not_listed_is_a_hard_failure(tmp_path):
    """source: spec proposals/durable-jobs.md decision 3"""
    pipe = T.Pipeline(name="p", steps=[
        T.Step(kind=T.KIND_SHELL, body="exit 75", id="a",
               retry={"on": ["quota"], "every": "20m", "for": "1h"}),
    ])
    ctx = {"console": None, "project": SimpleNamespace(project_root=tmp_path), "durable": True}
    out = T.run_pipeline(pipe, ctx, yes=True)
    assert not out.ok and out.retry is None
    assert "retry needs" not in out.steps[0].detail
