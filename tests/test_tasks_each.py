"""Durable jobs J5b — the each block: a body of steps run once per item of a
JSON list, in order (proposals/grok-film.md "for each scene").

Seats are faked at the process boundary (``job_steps.seat_argv`` points at a
script that answers the way ``xlii seat run --json`` does); the paid line is a
fake instrument card's plan action, played in a durable job through the
durable /play door (grok-film G3) and in the foreground through a faked slash
dispatch. No provider is ever called."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii
from xlii import job_runs as R
from xlii import job_steps as S
from xlii import tasks as T

_WORKTREE = Path(xlii.__file__).resolve().parents[1]

FAKE_SEAT = textwrap.dedent('''
    import json, os, sys
    sys.stdin.read()
    reply = open(os.path.join(os.environ["FAKE_SEAT_DIR"], "reply.txt")).read()
    print(json.dumps({"status": "done", "ticket": "t", "reply": reply}))
''')


def _card_text() -> str:
    py = json.dumps(sys.executable)
    # each play is a line in $FAKE_SEAT_DIR/played.txt (the durable /play door runs it)
    played = json.dumps("import os; open(os.path.join(os.environ['FAKE_SEAT_DIR'], 'played.txt'), 'a')"
                        ".write('played\\n'); print('started')")
    return f"""---
id: fake-render
name: Fake render
style: instrument
description: a paid render for tests
effect: local-system
trust: subscription
risk: act
probe: {{binary: python3}}
transport: {{kind: argv}}
actions:
  - id: start
    description: a paid render (the owner's line)
    risk: act
    plan: true
    argv: [{py}, "-c", {played}]
---
"""


def _look_text(seen: Path) -> str:
    """An observe action that records the argv it was given and answers done."""
    py = json.dumps(sys.executable)
    code = json.dumps(f"import sys; open({str(seen)!r}, 'a').write(repr(sys.argv[1:]) + '\\n'); print('done')")
    return f"""---
id: fake-look
name: Fake look
style: instrument
description: a look for tests
effect: local-system
trust: subscription
risk: observe
probe: {{binary: python3}}
transport: {{kind: argv}}
actions:
  - id: status
    description: status
    risk: observe
    output: raw
    argv: [{py}, "-c", {code}, "${{id}}"]
    params:
      id: {{required: true}}
---
"""


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    plugins = d / "plugins"
    plugins.mkdir()
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", plugins)
    (plugins / "fake-render.md").write_text(_card_text())
    (plugins / "fake-look.md").write_text(_look_text(tmp_path / "looked.txt"))
    seat_dir = tmp_path / "seat"
    seat_dir.mkdir()
    monkeypatch.setenv("FAKE_SEAT_DIR", str(seat_dir))
    return d


def _project(tmp_path: Path, toml: str, name: str = "job") -> tuple[Path, Path]:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(toml)
    return root, xli


def _load(tmp_path: Path, toml: str, name: str = "job"):
    _root, xli = _project(tmp_path, toml, name)
    return T.load_pipeline(xli, name)


def _post(tmp_path: Path, toml: str, name: str = "job") -> dict:
    root, xli = _project(tmp_path, toml, name)
    pipe = T.load_pipeline(xli, name)
    return R.post(pipe, {}, project_root=root, xli_dir=xli, options={"yes": True})


def _foreground(tmp_path: Path, toml: str, **kw) -> tuple[T.PipelineOutcome, Path]:
    root, xli = _project(tmp_path, toml)
    pipe = T.load_pipeline(xli, "job")
    ctx = {"project": SimpleNamespace(project_root=root, xli_dir=xli)}
    out = T.run_pipeline(pipe, ctx, yes=True, run=T.new_run(pipe), on_checkpoint=lambda r: None, **kw)
    return out, root


def _lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


_THREE = """printf '[{"prompt": "dawn"}, {"prompt": "noon"}, {"prompt": "dusk"}]'"""


# --------------------------------------------------------------------------- #
#  In order, with the item's fields and the previous item's output
# --------------------------------------------------------------------------- #

def test_three_items_run_in_order_with_their_fields_and_the_previous_items_output(tmp_path):
    """source: spec the J5b engine brief 2026-10-16 (items run sequentially, {{scene.*}} fills, {{each.prev.<id>.output}} carries item N into N+1 and is empty for item 1)"""
    out, root = _foreground(tmp_path, f"""name = "job"
[[step]]
id = "plan"
run = {json.dumps(_THREE)}
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene" }}
  [[step.steps]]
  id = "render"
  run = "echo {{{{scene.index}}}}/{{{{scene.count}}}} {{{{scene.prompt}}}} after={{{{each.prev.frame.output}}}} >> log"
  [[step.steps]]
  id = "frame"
  run = "echo frame{{{{scene.index}}}}"
""")
    assert out.ok, [o.detail for o in out.steps]
    assert _lines(root / "log") == ["1/3 dawn after=", "2/3 noon after=frame1", "3/3 dusk after=frame2"]


def test_the_block_output_collects_in_order_for_the_next_step(tmp_path):
    """source: spec the J5b engine brief 2026-10-16 (the block's output is a JSON array of each item's final output, or of collect's step, for the stitch)"""
    out, root = _foreground(tmp_path, f"""name = "job"
[[step]]
id = "plan"
run = {json.dumps(_THREE)}
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene", collect = "render" }}
  [[step.steps]]
  id = "render"
  run = "echo clip-{{{{scene.prompt}}}}.mp4"
  [[step.steps]]
  id = "frame"
  run = "echo frame{{{{scene.index}}}}"
[[step]]
id = "lasts"
each = {{ over = "{{{{steps.plan.output}}}}", as = "shot" }}
  [[step.steps]]
  id = "only"
  run = "echo {{{{shot.index}}}}"
[[step]]
id = "stitch"
run = "printf '%s\\\\n%s\\\\n' {{{{steps.scenes.output}}}} {{{{prev}}}} > stitched"
""")
    assert out.ok, [o.detail for o in out.steps]
    clips, lasts = _lines(root / "stitched")
    assert json.loads(clips) == ["clip-dawn.mp4", "clip-noon.mp4", "clip-dusk.mp4"]   # collect = render
    assert json.loads(lasts) == ["1", "2", "3"]                                    # each item's last output


# --------------------------------------------------------------------------- #
#  The reroll loop, per item; approvals per item and per pass
# --------------------------------------------------------------------------- #

_REROLL = f"""name = "job"
[[step]]
id = "plan"
run = {json.dumps(_THREE)}
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene" }}
  [[step.steps]]
  id = "render"
  run = "echo r{{{{scene.index}}}} >> log; echo take-{{{{scene.prompt}}}}"
  [[step.steps]]
  id = "take"
  owner = {{ ask = "Keep scene {{{{scene.index}}}} of {{{{scene.count}}}}?", show = "{{{{steps.render.output}}}}" }}
  [[step.steps]]
  id = "frame"
  run = "echo f{{{{scene.index}}}} >> log"
  [[step.edges]]
  from = "take"
  when = {{ branch = "no" }}
  to = "render"
  max = 3
"""


def test_a_reroll_loop_counts_per_item_and_the_fourth_no_fails_the_item_by_name(tmp_path, cfg_dir):
    """source: spec the J5b engine brief 2026-10-16 (a reroll back-edge inside the body, max 3 per item; item 2 rerolled twice then yes, item 3's 4th no fails by name)"""
    rec = _post(tmp_path, _REROLL)
    jid, log = rec["id"], Path(rec["project_root"]) / "log"
    (out,) = R.run_due()
    assert out["ask"]["step"] == "scenes.1.take" and out["ask"]["command"] == "Keep scene 1 of 3?"
    assert out["progress"]["step"] == "scenes.1.take"
    assert out["progress"]["items"][0] == {"block": "scenes", "item": 1, "done": 0, "total": 3,
                                           "body_done": 1, "body_total": 3}
    assert "scenes item 1 of 3" in R.row(out)
    assert "- each scenes: item 1 of 3 (0 done) · body step 2 of 3" in R.render_record(out)
    R.approve(jid)
    (out,) = R.run_due()
    assert out["ask"]["step"] == "scenes.2.take" and "iter" not in out["ask"]
    for _ in (1, 2):                                     # two rerolls of scene 2
        R.deny(jid)
        (out,) = R.run_due()
        assert out["ask"]["step"] == "scenes.2.take" and out["ask"]["iter"] > 0
    assert len({a.get("iter", 0) for a in R.load(jid)["approvals"][-2:]} | {out["ask"]["iter"]}) == 3
    R.approve(jid)
    (out,) = R.run_due()
    assert out["ask"]["step"] == "scenes.3.take"
    for _ in range(3):                                   # scene 3 gets its own three rerolls
        R.deny(jid)
        (out,) = R.run_due()
        assert out["state"] == R.WAITING and out["ask"]["step"] == "scenes.3.take"
    R.deny(jid)
    (out,) = R.run_due()
    assert out["state"] == R.FAILED
    assert out["error"] == "scene 3 of 3: looped take→render 3 times; the last branch was 'no'"
    assert _lines(log) == ["r1", "f1", "r2", "r2", "r2", "f2", "r3", "r3", "r3", "r3"]


def test_a_paid_play_line_in_the_body_asks_for_every_item_and_every_reroll(tmp_path, cfg_dir):
    """source: spec the J5b engine brief 2026-10-16 (a paid /play plan line inside the body asks the owner on each item and each reroll pass; no approval carries across items or passes)"""
    played_file = tmp_path / "seat" / "played.txt"

    def played() -> list[str]:
        return _lines(played_file)

    rec = _post(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "printf '[1, 2]'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  id = "render"
  slash = "/play fake-render start"
  [[step.steps]]
  id = "take"
  owner = { ask = "Keep it?", show = "{{steps.render.output}}" }
  [[step.edges]]
  from = "take"
  when = { branch = "no" }
  to = "render"
  max = 2
""")
    jid = rec["id"]
    asks: list[tuple] = []

    def step() -> dict:
        (o,) = R.run_due()
        if o["state"] == R.WAITING:
            asks.append((o["ask"]["step"], o["ask"].get("iter", 0), o["ask"]["kind"]))
        return o

    out = step()
    assert out["ask"]["reason"].startswith("the owner's line (fake-render.start)")
    R.approve(jid)
    step()                       # scene 1's take
    R.deny(jid)
    step()                       # the reroll: the same line asks again
    assert played() == ["played"]
    R.approve(jid)
    step()
    R.approve(jid)
    step()                       # scene 2's render: asks, though the line is the same
    R.approve(jid)
    step()
    R.approve(jid)
    assert step()["state"] == R.DONE
    renders = [a for a in asks if a[0].endswith(".render")]
    assert [(s, k) for s, _i, k in renders] == [("scenes.1.render", "slash"), ("scenes.1.render", "slash"),
                                                ("scenes.2.render", "slash")]
    assert renders[0][1] != renders[1][1]                # the reroll pass is its own approval
    assert len(played()) == 3


# --------------------------------------------------------------------------- #
#  Durability
# --------------------------------------------------------------------------- #

def _child_env(cfg_dir: Path, home: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS", "XLII_HOUSE_METER")}
    env.update(PYTHONPATH=str(_WORKTREE), XLII_CONFIG_DIR=str(cfg_dir), HOME=str(home))
    return env


def _wait_for(pred, deadline_s: float = 30.0) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def test_a_killed_runner_resumes_at_the_items_body_step_and_never_reruns_a_finished_item(tmp_path, cfg_dir):
    """source: spec the J5b engine brief 2026-10-16 (the cursor records block, item and body step; a killed runner mid-item-2 resumes at item 2's current body step; item 1 is not re-run)"""
    rec = _post(tmp_path, f"""name = "job"
[[step]]
id = "plan"
run = {json.dumps(_THREE)}
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene" }}
  [[step.steps]]
  id = "mark"
  run = "echo m{{{{scene.index}}}} >> log"
  [[step.steps]]
  id = "slow"
  run = "if [ {{{{scene.index}}}} = 2 ] && [ ! -e go ]; then touch started; sleep 60; fi; echo s{{{{scene.index}}}} >> log"
  [[step.steps]]
  id = "last"
  run = "echo l{{{{scene.index}}}} >> log"
""")
    jid, root = rec["id"], Path(rec["project_root"])
    home = tmp_path / "home"
    home.mkdir()
    runner = subprocess.Popen([sys.executable, "-m", "xlii", "job", "run-due", "--id", jid],
                              cwd=str(tmp_path), env=_child_env(cfg_dir, home),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        assert _wait_for(lambda: (root / "started").exists())
    finally:
        runner.kill()                                    # the reboot: no clean exit
        runner.wait(timeout=10)
    mid = R.load(jid)
    assert mid["state"] == R.RUNNING and mid["progress"]["step"] == "scenes.2.slow"
    assert _lines(root / "log") == ["m1", "s1", "l1", "m2"]
    (root / "go").write_text("")
    (done,) = R.run_due()                                 # the dead runner's lease is reaped; resumed
    assert done["state"] == R.DONE, done.get("error")
    assert _lines(root / "log") == ["m1", "s1", "l1", "m2", "s2", "l2", "m3", "s3", "l3"]
    assert done["run"]["each"] == {}


# --------------------------------------------------------------------------- #
#  Taint and bounds
# --------------------------------------------------------------------------- #

def test_items_from_a_seat_are_its_words_and_a_shell_step_reading_them_asks_the_owner(tmp_path, cfg_dir, monkeypatch):
    """source: spec the J5b engine brief 2026-10-16 (a seat-sourced item list carries the untrusted taint; a shell step in the body reading {{scene.prompt}} is gated)"""
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={"scribe": Seat(name="scribe", agent_desk=True)}))
    script = tmp_path / "fake_seat.py"
    script.write_text(FAKE_SEAT)
    monkeypatch.setattr(S, "seat_argv", lambda seat: [sys.executable, str(script), seat])
    (tmp_path / "seat" / "reply.txt").write_text('[{"prompt": "a; touch pwned"}]')
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "plan"
seat = "scribe"
ask = "One scene per cut, as JSON."
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  id = "say"
  run = "echo {{scene.prompt}} >> log"
""")
    root = Path(rec["project_root"])
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER
    assert out["ask"]["step"] == "scenes.1.say"
    assert out["ask"]["reason"] == "reads seat scribe's words (untrusted): {{scene.prompt}}"
    assert not (root / "log").exists()
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert _lines(root / "log") == ["a; touch pwned"] and not (root / "pwned").exists()   # one value, quoted


def test_items_from_a_file_are_data_from_outside_and_the_path_stays_in_the_folder(tmp_path, cfg_dir, monkeypatch):
    """source: spec the J5b engine brief 2026-10-16 (over may be a file in the production folder holding a list or an object with a named list field; values from items are data)"""
    monkeypatch.setattr("xlii.tools._confirm", lambda prompt="": "n")
    toml = """name = "job"
[params.film]
default = "demo"
[[step]]
id = "scenes"
each = { over = "film/{{film}}/scenes.json", field = "scenes", as = "scene" }
  [[step.steps]]
  id = "say"
  run = "echo {{scene.prompt}} >> log"
"""
    root, xli = _project(tmp_path, toml)
    (root / "film" / "demo").mkdir(parents=True)
    (root / "film" / "demo" / "scenes.json").write_text('{"scenes": [{"prompt": "x"}]}')
    pipe = T.load_pipeline(xli, "job")
    ctx = {"project": SimpleNamespace(project_root=root, xli_dir=xli)}
    out = T.run_pipeline(pipe, ctx, yes=True, args={"film": "demo"})
    assert not out.ok and not (root / "log").exists()
    assert "reads file film/demo/scenes.json's words (untrusted)" in out.steps[-1].detail
    out = T.run_pipeline(pipe, ctx, yes=True, args={"film": "../../etc"})
    assert out.steps[-1].detail == "scenes: over 'film/../../etc/scenes.json': no .. in the path (it stays inside the task's folder)"
    rec = R.post(pipe, {"film": "demo"}, project_root=root, xli_dir=xli, options={"yes": True})
    (job,) = R.run_due()                                  # a durable run reads {{film}} the same way
    assert job["state"] == R.WAITING and job["ask"]["step"] == "scenes.1.say"
    assert job["ask"]["reason"] == "reads file film/demo/scenes.json's words (untrusted): {{scene.prompt}}"
    R.approve(rec["id"])
    assert R.run_due()[0]["state"] == R.DONE and _lines(root / "log") == ["x"]


def test_more_than_200_items_fail_by_name_before_any_item_runs(tmp_path):
    """source: spec the J5b engine brief 2026-10-16 (at most 200 items; refuse more at run time with a named failure)"""
    out, root = _foreground(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "python3 -c 'import json; print(json.dumps(list(range(201))))'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  run = "echo {{scene}} >> log"
""")
    assert not out.ok and out.steps[-1].detail == "scenes: 201 items; an each block runs at most 200"
    assert not (root / "log").exists()


def test_each_blocks_nest_two_deep_and_a_third_level_is_refused_at_load(tmp_path):
    """source: spec the J5b engine brief 2026-10-16 (validation refuses nested each deeper than 2)"""
    two = """name = "job"
[[step]]
id = "outer"
each = { over = "{{rows}}", as = "row" }
  [[step.steps]]
  id = "inner"
  each = { over = "{{row.cells}}", as = "cell" }
    [[step.steps.steps]]
    id = "say"
    run = "echo {{row.index}}.{{cell.index}}={{cell}} >> log"
[params.rows]
default = '[{"cells": ["a", "b"]}, {"cells": ["c"]}]'
"""
    root, xli = _project(tmp_path, two)
    pipe = T.load_pipeline(xli, "job")
    out = T.run_pipeline(pipe, {"project": SimpleNamespace(project_root=root)}, yes=True,
                         args={"rows": '[{"cells": ["a", "b"]}, {"cells": ["c"]}]'})
    assert out.ok and _lines(root / "log") == ["1.1=a", "1.2=b", "2.1=c"]
    three = two.replace('''    run = "echo {{row.index}}.{{cell.index}}={{cell}} >> log"''', '''    each = { over = "{{cell}}", as = "bit" }
      [[step.steps.steps.steps]]
      run = "echo {{bit}}"''')
    with pytest.raises(T.TaskParseError, match="each blocks nest at most 2 deep"):
        _load(tmp_path, three)


@pytest.mark.parametrize("block, why", [
    ('each = { over = "/etc/scenes.json", as = "scene" }', "the path is relative to the task's folder"),
    ('each = { over = "a/../../scenes.json", as = "scene" }', "no .. in the path"),
    ('each = { over = "{{steps.plan.output:raw}}", as = "scene" }', "the list is read as JSON"),
    ('each = { over = "{{nothing}}", as = "scene" }', "names no output, param or enclosing item"),
    ('each = { over = "{{steps.plan.output}}", as = "prev" }', "each.as 'prev' is taken"),
    ('each = { over = "{{steps.plan.output}}", as = "scene", collect = "nope" }', "each.collect 'nope' is not a step"),
    ('each = { over = "{{steps.plan.output}}", as = "scene" }\nrun = "echo"', "an each block takes no run"),
])
def test_a_malformed_each_block_is_refused_at_load_by_name(tmp_path, block, why):
    """source: invariant an each block's list, name and body are checked when the task loads, and refused by name"""
    with pytest.raises(T.TaskParseError, match=why.replace("(", r"\(").replace(".", r"\.")):
        _load(tmp_path, f"""name = "job"
[[step]]
id = "plan"
run = "echo []"
[[step]]
id = "scenes"
{block}
  [[step.steps]]
  id = "say"
  run = "echo hi"
""")


def test_a_body_is_checked_like_a_task(tmp_path):
    """source: invariant an each body's named ids are unique across the task, its back-edges need max, each.prev names a body step, and split and once stay outside it"""
    base = """name = "job"
[[step]]
id = "plan"
run = "echo []"
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene" }}
  [[step.steps]]
  id = "{first}"
  run = "{run}"
  [[step.steps]]
  id = "take"
  owner = {{ ask = "ok?" }}
{extra}"""
    cases = [
        (dict(first="plan", run="echo", extra=""), "'plan' is also a step id outside it"),
        (dict(first="r", run="echo", extra='  [[step.edges]]\n  from = "take"\n  when = { branch = "no" }\n  to = "r"\n'),
         "a loop needs max"),
        (dict(first="r", run="echo {{each.prev.nope.output}}", extra=""), "names no step of this each block"),
        (dict(first="r", run="echo", extra='[[step]]\nrun = "echo {{each.prev.r.output}}"\n'),
         "is only inside an each block"),
    ]
    for kw, why in cases:
        with pytest.raises(T.TaskParseError, match=why):
            _load(tmp_path, base.format(**kw))
    with pytest.raises(T.TaskParseError, match="once is not valid inside an each block"):
        _load(tmp_path, base.format(first="r", run="echo", extra="").replace('run = "echo"', 'run = "echo"\n  once = true'))


# --------------------------------------------------------------------------- #
#  A failed item
# --------------------------------------------------------------------------- #

_FLAKY = f"""name = "job"
[[step]]
id = "plan"
run = {json.dumps(_THREE)}
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene" }}%s
  [[step.steps]]
  id = "render"
  run = "test {{{{scene.index}}}} != 2 && echo ok{{{{scene.index}}}} && echo {{{{scene.index}}}} >> log"
[[step]]
id = "after"
run = "echo {{{{steps.scenes.output}}}} > out"
"""


def test_a_failed_item_fails_the_job_by_name_or_with_continue_on_error_is_recorded_and_the_next_runs(tmp_path, cfg_dir):
    """source: spec the J5b engine brief 2026-10-16 (a body step failing fails the item; by default the job fails naming the item, continue_on_error = true moves on and records the failure)"""
    rec = _post(tmp_path, _FLAKY % "")
    (out,) = R.run_due()
    root = Path(rec["project_root"])
    assert out["state"] == R.FAILED and out["error"].startswith("scene 2 of 3: exit 1")
    assert _lines(root / "log") == ["1"] and not (root / "out").exists()

    (root / "log").unlink()
    rec = _post(tmp_path, _FLAKY % "\ncontinue_on_error = true")
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert out["error"].startswith("completed with errors: step 2 1 of 3 items failed: scene 2 of 3: exit 1")
    assert _lines(root / "log") == ["1", "3"]
    assert json.loads((root / "out").read_text()) == ["ok1", None, "ok3"]


# --------------------------------------------------------------------------- #
#  The surfaces: /tasks run, the plan, the task maker
# --------------------------------------------------------------------------- #

def _state(tmp_path: Path):
    from helpers import FakeConsole, make_agent, make_cfg
    from xlii.repl_cmds import register_all
    from xlii.repl_state import REPLState

    register_all()
    agent = make_agent(tmp_path, cfg=make_cfg())
    (tmp_path / ".xlii").mkdir(parents=True, exist_ok=True)
    return REPLState(console=FakeConsole(), agent=agent, project=agent.project, cfg=agent.cfg, pool=agent.pool)


def test_tasks_run_refuses_an_each_body_that_waits_and_runs_a_shell_body(tmp_path):
    """source: spec the J5b engine brief 2026-10-16 (foreground /tasks run refuses an each block containing owner or wait steps, like J5a, and allows a pure shell/seat body)"""
    from xlii.repl_cmds.tasks import _tasks_handler

    st = _state(tmp_path)
    tasks = Path(st.project.xli_dir) / "tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    (tasks / "waits.toml").write_text(_REROLL.replace('name = "job"', 'name = "waits"'))
    _tasks_handler("/tasks run --yes waits", st.as_context_dict())
    assert ("waits (owner or wait steps: scenes/take) — post it with /tasks --durable waits"
            in " ".join(st.console.text.split()))
    assert not (Path(st.project.project_root) / "log").exists()
    (tasks / "plain.toml").write_text(f"""name = "plain"
[[step]]
id = "plan"
run = {json.dumps(_THREE)}
[[step]]
id = "scenes"
each = {{ over = "{{{{steps.plan.output}}}}", as = "scene" }}
  [[step.steps]]
  run = "echo {{{{scene.prompt}}}} >> log"
""")
    _tasks_handler("/tasks run --yes plain", st.as_context_dict())
    assert _lines(Path(st.project.project_root) / "log") == ["dawn", "noon", "dusk"]


def test_the_plan_shows_the_block_its_list_and_its_body_indented(tmp_path):
    """source: spec the J5b engine brief 2026-10-16 (the plan renderer shows the block with its body indented, and the item source)"""
    text = "\n".join(T.render_plan(_load(tmp_path, _REROLL)))
    assert ("  2. [scenes] [each scene] over {{steps.plan.output}} — one item at a time, in order, at most 200"
            in text)
    assert "      binds {{scene}} · {{scene.<field>}} · {{scene.index}} · {{scene.count}} · {{each.prev.<id>.output}}" in text
    assert "      output: a JSON list of each item's last output" in text
    assert "      2.2. [take] [owner] asks you: Keep scene {{scene.index}} of {{scene.count}}?" in text
    assert "          verdict edges [take]: no → render (loop, max 3 per item)" in text
    assert "        • render → take ─branch=no ×3→ render ↻" in text


def test_the_task_maker_round_trips_an_each_block(tmp_path):
    """source: invariant the task maker writes back what it read: an each block keeps its list, its body and its edges"""
    pipe = _load(tmp_path, _REROLL)
    again = T.emit_pipeline_toml(T.pipeline_as_spec(pipe))
    back = _load(tmp_path, again, name="again")
    assert T.pipeline_as_spec(back)["steps"] == T.pipeline_as_spec(pipe)["steps"]
    assert "[[step.steps]]" in again and "[[step.edges]]" in again


# --------------------------------------------------------------------------- #
#  Review fold (2026-10-16): the shapes the review found
# --------------------------------------------------------------------------- #

def test_a_body_step_reads_an_earlier_body_steps_output(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (C1, repro r8: {{steps.<body step>.output}} read "" inside a body)"""
    out, root = _foreground(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "printf '[1, 2]'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  id = "render"
  run = "printf clip{{scene}}"
  [[step.steps]]
  id = "use"
  run = "echo got={{steps.render.output}} >> log"
""")
    assert out.ok and _lines(root / "log") == ["got=clip1", "got=clip2"]


def test_an_owner_step_in_a_body_shows_the_items_render(tmp_path, cfg_dir):
    """source: live review of feat/tasks-each, 2026-10-16 (C1, repro r8: the owner's show of a body step's output was empty)"""
    _post(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "printf '[1]'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  id = "render"
  run = "echo take-{{scene}}"
  [[step.steps]]
  id = "take"
  owner = { ask = "Keep?", show = "{{steps.render.output}}" }
""")
    (out,) = R.run_due()
    assert out["ask"]["step"] == "scenes.1.take" and out["ask"]["show"] == "take-1\n"


def test_a_wait_step_in_a_body_polls_with_a_body_steps_output(tmp_path, cfg_dir):
    """source: live review of feat/tasks-each, 2026-10-16 (C1, repro r11: the poll's id was empty)"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "printf '[1, 2]'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  id = "render"
  run = "printf job{{scene}}"
  [[step.steps]]
  id = "look"
  wait = { poll = "/play fake-look status id={{steps.render.output}}", until = ["done"], every = "1m", for = "1h" }
""")
    (out,) = R.run_due()
    assert out["state"] == R.DONE, out.get("error")
    assert _lines(tmp_path / "looked.txt") == ["['job1']", "['job2']"]
    assert rec["id"]


def test_a_nested_block_reads_its_list_from_the_outer_bodys_step(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (C1: a nested over = {{steps.<outer-body step>.output}} read "")"""
    out, root = _foreground(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "printf '[2, 3]'"
[[step]]
id = "rows"
each = { over = "{{steps.plan.output}}", as = "row" }
  [[step.steps]]
  id = "cells"
  run = "python3 -c 'import json, sys; print(json.dumps(list(range(int(sys.argv[1])))))' {{row}}"
  [[step.steps]]
  id = "each-cell"
  each = { over = "{{steps.cells.output}}", as = "cell" }
    [[step.steps.steps]]
    id = "say"
    run = "echo {{row.index}}.{{cell}} >> log"
""")
    assert out.ok, [o.detail for o in out.steps]
    assert _lines(root / "log") == ["1.0", "1.1", "2.0", "2.1", "2.2"]


def test_a_play_line_takes_each_item_value_as_one_token(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/tasks-each, 2026-10-16 (H1, repro r4: a spaced prompt broke the /play line and a ';' prompt added a second paid step)"""
    import xlii.tasks.engine as E
    from xlii.instrument_run import parse_play_line

    lines: list[str] = []
    monkeypatch.setattr(E, "_scrape_slash_output_step", lambda line, ctx: (lines.append(line) or "ok", True, ""))
    monkeypatch.setattr(E, "_confirm_step", lambda console, prompt: True)
    scenes = '[{"prompt": "a cat on the beach"}, {"prompt": "x ; start prompt=second"}]'
    root, xli = _project(tmp_path, """name = "job"
[params.scenes]
default = "[]"
[[step]]
id = "scenes"
each = { over = "{{scenes}}", as = "scene" }
  [[step.steps]]
  id = "render"
  slash = "/play fake-render start prompt={{scene.prompt}}"
""")
    out = T.run_pipeline(T.load_pipeline(xli, "job"), {"project": SimpleNamespace(project_root=root)},
                         yes=True, args={"scenes": scenes})
    assert out.ok, [o.detail for o in out.steps]
    parsed = [parse_play_line(ln[len("/play "):]) for ln in lines]
    assert parsed == [("fake-render", [("start", {"prompt": "a cat on the beach"})]),
                      ("fake-render", [("start", {"prompt": "x ; start prompt=second"})])]


def test_a_play_line_a_raw_value_turned_into_two_steps_is_refused(tmp_path, cfg_dir, monkeypatch):
    """source: live review of feat/tasks-each, 2026-10-16 (H1: a filled /play line that became multi-step is refused, the one-previewed-plan-step rule checked once filled)"""
    import xlii.tasks.engine as E

    lines: list[str] = []
    monkeypatch.setattr(E, "_scrape_slash_output_step", lambda line, ctx: (lines.append(line) or "ok", True, ""))
    monkeypatch.setattr(E, "_confirm_step", lambda console, prompt: True)
    root, xli = _project(tmp_path, """name = "job"
[params.p]
default = "x"
[[step]]
id = "render"
slash = "/play fake-render start prompt={{p:raw}}"
""")
    out = T.run_pipeline(T.load_pipeline(xli, "job"), {"project": SimpleNamespace(project_root=root)},
                         yes=True, args={"p": "x ; start prompt=second"})
    assert not out.ok and lines == []
    assert out.steps[-1].detail == "blocked: a value changed the /play line's card or steps (one value is one token)"


def test_a_look_takes_a_file_items_value_unfenced_and_its_answer_stays_marked(tmp_path, cfg_dir):
    """source: live review of feat/tasks-each, 2026-10-16 (M2, repro r3: a wait poll got the nonce fence as its id; the taint mark stays on the record)"""
    root, xli = _project(tmp_path, """name = "job"
[[step]]
id = "scenes"
each = { over = "scenes.json", as = "scene" }
  [[step.steps]]
  id = "look"
  wait = { poll = "/play fake-look status id={{scene.id}}", until = ["done"], every = "1m", for = "1h" }
  [[step.steps]]
  id = "after"
  run = "echo {{steps.look.output}} >> log"
""")
    (root / "scenes.json").write_text('[{"id": "abc"}]')
    rec = R.post(T.load_pipeline(xli, "job"), {}, project_root=root, xli_dir=xli, options={"yes": True})
    (out,) = R.run_due()
    assert _lines(tmp_path / "looked.txt") == ["['abc']"]
    assert out["state"] == R.WAITING and out["ask"]["step"] == "scenes.1.after"
    assert out["ask"]["reason"] == "reads file scenes.json's words (untrusted): {{steps.look.output}}"
    assert rec["id"]


def test_an_unnamed_task_with_an_unnamed_body_loads_and_runs(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (M3, repro r1: default ids '1', '2' clashed between the top level and the body)"""
    out, root = _foreground(tmp_path, """name = "job"
[[step]]
run = "printf '[1, 2]'"
[[step]]
each = { over = "{{prev}}", as = "scene" }
  [[step.steps]]
  run = "echo {{scene}} >> log"
  [[step.steps]]
  run = "echo again{{scene}} >> log"
""")
    assert out.ok, [o.detail for o in out.steps]
    assert _lines(root / "log") == ["1", "again1", "2", "again2"]


def test_each_prev_is_the_last_good_item_after_either_failure(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (L1, repros r2 and r5: one rule, the last good item's outputs, after a failed step and after a missing field)"""
    out, root = _foreground(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "printf '[{\\"p\\": 1}, {\\"p\\": 2}, {\\"q\\": 3}, {\\"p\\": 4}]'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
continue_on_error = true
  [[step.steps]]
  id = "frame"
  run = "echo prev={{each.prev.frame.output}} >> log; test {{scene.p}} != 2 && echo f{{scene.p}}"
""")
    assert out.ok and out.had_errors
    assert out.steps[-1].detail == ("2 of 4 items failed: scene 2 of 4: exit 1; "
                                   "scene 3 of 4: the item has no 'p'")
    # item 2 failed at its step, item 3 had no field: item 4 still reads item 1's frame
    assert _lines(root / "log") == ["prev=", "prev=f1", "prev=f1"]


@pytest.mark.parametrize("text, why", [
    ("[" * 200000 + "]" * 200000, "nests deeper than 64 levels"),       # past the parser's own limit
    ("[" + "[" * 100 + "]" * 100 + "]", "nests deeper than 64 levels"),  # parseable, still too deep
    ('[' + '"x",' * 400000 + '"x"]', "is over 1000000 bytes"),
], ids=["past-the-parser", "parseable-but-deep", "over-1mb"])
def test_a_list_too_deep_or_too_big_fails_by_name(tmp_path, cfg_dir, text, why):
    """source: live review of feat/tasks-each, 2026-10-16 (L2 and M1, repro r1: a JSON bomb raised RecursionError; non-file lists get the file cap)"""
    for over in ("scenes.json", "{{steps.plan.output}}"):
        root, xli = _project(tmp_path, f"""name = "job"
[[step]]
id = "plan"
run = "cat big.json"
[[step]]
id = "scenes"
each = {{ over = "{over}", as = "scene" }}
  [[step.steps]]
  run = "echo hi >> log"
""")
        (root / "scenes.json").write_text(text)
        (root / "big.json").write_text(text)
        R.post(T.load_pipeline(xli, "job"), {}, project_root=root, xli_dir=xli, options={"yes": True})
        (out,) = R.run_due()
        assert out["state"] == R.FAILED and why in out["error"], (over, out["error"][:200])
        assert not (root / "log").exists()


def test_a_list_nested_64_deep_runs(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (L2: refuse past 64 levels, not at it)"""
    out, root = _foreground(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "python3 -c 'print(\\"[\\" * 64 + \\"]\\" * 64)'"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  run = "echo one >> log"
""")
    assert out.ok, [o.detail for o in out.steps]
    assert _lines(root / "log") == ["one"]


def test_a_list_file_is_read_once_never_through_a_symlink(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (L3: open the list file once, O_NOFOLLOW, inside the folder)"""
    toml = """name = "job"
[[step]]
id = "scenes"
each = { over = "s/scenes.json", as = "scene" }
  [[step.steps]]
  run = "echo {{scene}} >> log"
"""
    root, xli = _project(tmp_path, toml)
    (tmp_path / "scenes.json").write_text('["secret"]')
    (root / "s").symlink_to(tmp_path)                       # a folder that leads outside
    pipe = T.load_pipeline(xli, "job")
    ctx = {"project": SimpleNamespace(project_root=root, xli_dir=xli)}
    out = T.run_pipeline(pipe, ctx, yes=True)
    assert out.steps[-1].detail == "scenes: s/scenes.json is outside the task's folder"
    (root / "s").unlink()
    (root / "s").mkdir()
    (root / "s" / "scenes.json").symlink_to(tmp_path / "scenes.json")   # the file itself a link
    out = T.run_pipeline(pipe, ctx, yes=True)
    assert out.steps[-1].detail.startswith("scenes: s/scenes.json:") and "symlink" in out.steps[-1].detail
    assert not (root / "log").exists()


def test_a_list_read_from_the_run_is_not_kept_twice_and_must_not_change(tmp_path, cfg_dir):
    """source: live review of feat/tasks-each, 2026-10-16 (M1, repro r7: the frozen items were written again with every checkpoint)"""
    rec = _post(tmp_path, _REROLL)
    (out,) = R.run_due()
    state = out["run"]["each"]["scenes"]
    assert "items" not in state and state["sha"]               # the list is the plan's output, already kept
    assert state["run"]["carry0"] == ""                        # the incoming carry is the parent's

    def tamper(r: dict) -> bool:
        r["run"]["outputs"]["plan"] = '[{"prompt": "other"}]'
        return True

    R._mutate(rec["id"], tamper)
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.FAILED
    assert out["error"] == "scenes: its list changed while the block ran (it is read again on a resume and must be the same)"


def test_a_body_error_names_its_block(tmp_path):
    """source: live review of feat/tasks-each, 2026-10-16 (L4: body validation errors name the block)"""
    with pytest.raises(T.TaskParseError, match=r"step 2: each 'scenes', body step 1: on_failure targets unknown id 'plan'"):
        _load(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "echo []"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  run = "false"
  on_failure = "plan"
""")
    with pytest.raises(T.TaskParseError, match=r"job.toml step 2: each 'scenes', body step 1: split is not valid"):
        _load(tmp_path, """name = "job"
[[step]]
id = "plan"
run = "echo []"
[[step]]
id = "scenes"
each = { over = "{{steps.plan.output}}", as = "scene" }
  [[step.steps]]
  split = ["a"]
""")


def test_approvals_are_their_own_in_a_nested_block_and_on_each_pass_of_an_outer_loop(tmp_path, cfg_dir):
    """source: live review of feat/tasks-each, 2026-10-16 (L5, repro r2: nested items and an outer loop back into the block ask again; checked by hand in review)"""
    root, xli = _project(tmp_path, """name = "job"
[params.rows]
default = "[]"
[[step]]
id = "o"
each = { over = "{{rows}}", as = "row" }
  [[step.steps]]
  id = "i"
  each = { over = "{{row.cells}}", as = "cell" }
    [[step.steps.steps]]
    id = "s"
    run = "echo same >> log"
[[step]]
id = "again"
owner = { ask = "again?" }
[[edge]]
from = "again"
when = { branch = "yes" }
to = "o"
max = 1
""")
    rows = '[{"cells": [1, 2]}, {"cells": [1]}]'
    rec = R.post(T.load_pipeline(xli, "job"), {"rows": rows}, project_root=root, xli_dir=xli, options={})
    asks = []
    for _ in range(12):
        (o,) = R.run_due()
        if o["state"] != R.WAITING:
            break
        asks.append((o["ask"]["step"], o["ask"].get("iter", 0)))
        R.approve(rec["id"])
    assert o["state"] == R.FAILED and o["error"].startswith("looped again→o 1 times")
    inner = [a for a in asks if a[0] != "again"]
    assert [s for s, _ in inner] == ["o.1.i.1.s", "o.1.i.2.s", "o.2.i.1.s"] * 2   # the same command, every cell
    assert len(set(inner)) == 6                                                    # the outer pass is its own
    assert _lines(root / "log") == ["same"] * 6
