"""Durable jobs J0 in the task engine: the ``on_checkpoint`` hook and ``once`` steps.

``on_checkpoint`` replaces the project run file as the checkpoint sink (the
durable record uses it); ``once = true`` makes a step run at most once per run —
a recorded output is reused, and a step that started without recording one
fails by name rather than running again."""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import tasks as T


def _pipe(*steps: T.Step, name: str = "p") -> T.Pipeline:
    return T.Pipeline(name=name, steps=list(steps))


def _ctx(root: Path) -> dict:
    return {"console": None, "project": SimpleNamespace(project_root=root, xli_dir=None)}


def _abc(root: Path) -> T.Pipeline:
    return _pipe(
        T.Step(kind=T.KIND_SHELL, body="printf A", id="a"),
        T.Step(kind=T.KIND_SHELL, body=f"echo ran >> {root / 'marker'}; printf B", id="b", once=True),
        T.Step(kind=T.KIND_SHELL, body="cat; printf C", id="c"),
    )


# --------------------------------------------------------------------------- #
#  on_checkpoint
# --------------------------------------------------------------------------- #

def test_on_checkpoint_receives_every_checkpoint_instead_of_the_run_file(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    pipe = _abc(tmp_path)
    run = T.new_run(pipe)
    seen: list[tuple[str, str]] = []
    xli = tmp_path / ".xlii"
    out = T.run_pipeline(pipe, _ctx(tmp_path), yes=True, run=run, xli_dir=xli,
                         on_checkpoint=lambda r: seen.append((r.status, r.cursor_id)))
    assert out.ok
    assert seen[-1] == ("done", "")
    assert ("active", "c") in seen
    assert not T.runs_dir(xli).exists()  # the hook wins over the project run file


def test_on_checkpoint_exception_stops_the_run_before_the_next_step(tmp_path):
    """source: invariant an exception from on_checkpoint propagates and nothing after it runs"""
    pipe = _pipe(
        T.Step(kind=T.KIND_SHELL, body="printf one", id="one"),
        T.Step(kind=T.KIND_SHELL, body=f"touch {tmp_path / 'two'}", id="two"),
    )

    class Fenced(Exception):
        pass

    def hook(_run):
        raise Fenced()

    with pytest.raises(Fenced):
        T.run_pipeline(pipe, _ctx(tmp_path), yes=True, run=T.new_run(pipe), on_checkpoint=hook)
    assert not (tmp_path / "two").exists()


def test_without_hook_checkpoints_still_land_in_the_project_run_file(tmp_path):
    """source: invariant /tasks resume keeps reading run files when no hook is given"""
    pipe = _abc(tmp_path)
    xli = tmp_path / ".xlii"
    run = T.new_run(pipe)
    T.run_pipeline(pipe, _ctx(tmp_path), yes=True, run=run, xli_dir=xli)
    saved = T.latest_run(xli)
    assert saved is not None and saved.status == "done"


# --------------------------------------------------------------------------- #
#  once
# --------------------------------------------------------------------------- #

def test_once_step_records_started_before_it_runs_and_output_after(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    pipe = _abc(tmp_path)
    run = T.new_run(pipe)
    snaps: list[T.TaskRun] = []
    out = T.run_pipeline(pipe, _ctx(tmp_path), yes=True, run=run,
                         on_checkpoint=lambda r: snaps.append(copy.deepcopy(r)))
    assert out.ok and out.carry == "BC"
    stamped = [s for s in snaps if "b" in s.once and "output" not in s.once["b"]]
    assert stamped and stamped[0].cursor_id == "b"   # started, checkpointed at b, not yet run
    assert run.once["b"]["output"] == "B"
    assert (tmp_path / "marker").read_text() == "ran\n"


def test_once_step_with_recorded_output_is_skipped_and_its_output_reused(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    pipe = _abc(tmp_path)
    run = T.new_run(pipe)
    run.cursor, run.cursor_id, run.carry = 1, "b", "A"
    run.once = {"b": {"started": "2026-10-11T00:00:00+00:00", "output": "RECORDED"}}
    out = T.run_pipeline(pipe, _ctx(tmp_path), carry0="A", yes=True, run=run,
                         on_checkpoint=lambda r: None)
    assert out.ok
    assert out.carry == "RECORDEDC"            # the recorded output is c's stdin
    assert not (tmp_path / "marker").exists()  # b's command never ran


def test_once_step_started_without_output_fails_by_name_and_never_reruns(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    pipe = _abc(tmp_path)
    run = T.new_run(pipe)
    run.cursor, run.cursor_id, run.carry = 1, "b", "A"
    run.once = {"b": {"started": "2026-10-11T00:00:00+00:00"}}
    out = T.run_pipeline(pipe, _ctx(tmp_path), carry0="A", yes=True, keep_going=True,
                         run=run, on_checkpoint=lambda r: None)
    assert not out.ok and out.failed_index == 1
    assert "once step 'b' already started" in run.last_error
    assert not (tmp_path / "marker").exists()
    assert run.status == "failed" and run.cursor_id == "b"


def test_once_without_a_run_record_just_runs(tmp_path):
    """source: invariant once needs a run to record into; with none the step runs normally"""
    pipe = _abc(tmp_path)
    out = T.run_pipeline(pipe, _ctx(tmp_path), yes=True)
    assert out.ok and out.carry == "BC"


# --------------------------------------------------------------------------- #
#  once in TOML
# --------------------------------------------------------------------------- #

def _write(tmp_path: Path, name: str, text: str) -> Path:
    xli = tmp_path / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(text)
    return xli


def test_once_round_trips_through_toml_and_the_maker_spec(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    xli = _write(tmp_path, "rt", 'name = "rt"\n[[step]]\nid = "send"\nrun = "echo hi"\nonce = true\n'
                                  '[[step]]\nrun = "cat"\n')
    pipe = T.load_pipeline(xli, "rt")
    assert [s.once for s in pipe.steps] == [True, False]
    spec = T.pipeline_as_spec(pipe)
    assert spec["steps"][0]["once"] is True and spec["steps"][1]["once"] is False
    text = T.emit_pipeline_toml(spec)
    assert "once = true" in text
    T.write_pipeline_toml(xli, "rt", text)
    assert [s.once for s in T.load_pipeline(xli, "rt").steps] == [True, False]
    assert any("(once)" in ln and "echo hi" in ln for ln in T.render_plan(pipe))


def test_once_must_be_a_bool(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    xli = _write(tmp_path, "bad", 'name = "bad"\n[[step]]\nrun = "x"\nonce = "yes"\n')
    with pytest.raises(T.TaskParseError, match="once must be true or false"):
        T.load_pipeline(xli, "bad")


def test_once_is_refused_on_a_split_step(tmp_path):
    """source: spec proposals/durable-jobs.md J0"""
    xli = _write(tmp_path, "bad", 'name = "bad"\n'
                 '[[step]]\nid = "fan"\nsplit = ["x", "y"]\njoin = "j"\nonce = true\n'
                 '[[step]]\nid = "x"\nrun = "echo x"\n[[step]]\nid = "y"\nrun = "echo y"\n'
                 '[[step]]\nid = "j"\nrun = "cat"\n')
    with pytest.raises(T.TaskParseError, match="once is not valid on a split step or its branches"):
        T.load_pipeline(xli, "bad")


def test_once_is_refused_on_a_split_branch_step(tmp_path):
    """source: invariant a split branch never reads the once record, so once is refused there"""
    xli = _write(tmp_path, "bad", 'name = "bad"\n'
                 '[[step]]\nid = "fan"\nsplit = ["x", "y"]\njoin = "j"\n'
                 '[[step]]\nid = "x"\nrun = "echo x"\nonce = true\n[[step]]\nid = "y"\nrun = "echo y"\n'
                 '[[step]]\nid = "j"\nrun = "cat"\n')
    with pytest.raises(T.TaskParseError, match="once is not valid on a split step or its branches"):
        T.load_pipeline(xli, "bad")


def test_once_is_refused_on_a_verdict_routing_step(tmp_path):
    """source: invariant a reused output cannot re-derive a verdict branch, so once and edges do not mix"""
    xli = _write(tmp_path, "bad", 'name = "bad"\n'
                 '[[step]]\nid = "pick"\nask = "choose"\nonce = true\n'
                 '[[step]]\nid = "yes"\nrun = "echo y"\n'
                 '[[edge]]\nfrom = "pick"\nwhen = { branch = "y" }\nto = "yes"\n')
    with pytest.raises(T.TaskParseError, match="routes by verdict"):
        T.load_pipeline(xli, "bad")
