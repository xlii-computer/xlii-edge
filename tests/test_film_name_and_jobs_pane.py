"""Two things seen live on 2026-10-18, after the film task's first runs.

A film name already used is refused when the job is posted. The owner
re-posted ``/tasks --durable film name=car-race …`` after an earlier car-race
job had failed, and step 1 failed at once: ``cutlist.cuts: dest already
exists, pick a new name: …/.xlii/agents/house/film/car-race/cuts.json`` —
every card refuses to write over a file. Now ``kind = "new-name"`` with an
``under`` list (the house's film folder and Iris's) refuses the name at post,
naming the folder; nothing on disk is touched.

The jobs pane shows durable jobs in every state. The owner was told
"durable job d-e285b700aebe — film · xlii job show … · jobs://d-e285b700aebe"
and the jobs pane showed nothing: that job failed within a second, and the
face's pane was never projected again (durable jobs run in another process
and fire no session listener). Now jobs:// lists durable jobs newest first,
a failed one with its error line, one waiting on the owner with its question
and Approve / Deny seeding the ``/jobs`` lines; an open face pane follows the
records."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from helpers import FakeConsole, make_agent, make_cfg
from xlii import job_runs as R
from xlii import tasks as T
from xlii.addressing import Address
from xlii.addressing.builtins.jobs import JobsProvider
from xlii.panes import PREFILL
from xlii.panes.jobs import JobsPane
from xlii.tasks.parse import bind_task_args, post_refusals
from xlii.tasks.store import _read_pipeline_toml, emit_pipeline_toml, load_stock_pipeline, pipeline_as_spec

HOUSE = ".xlii/agents/house/film"
IRIS = ".xlii/agents/iris/film"


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    from xlii.roster import Roster, Seat, save_roster

    save_roster(Roster(seats={s: Seat(name=s, agent_desk=True) for s in ("scribe", "iris")}))
    return d


@pytest.fixture
def desk(tmp_path):
    root = tmp_path / "desk"
    (root / ".xlii").mkdir(parents=True)
    return root


def _film(desk: Path, name: str) -> dict:
    pipe = load_stock_pipeline("film")
    args = bind_task_args(pipe.params, [f"name={name}", "length=30", "brief=two cars race at dusk"])
    return R.post(pipe, args, project_root=desk, xli_dir=desk / ".xlii", options={"yes": True})


def _tree(root: Path) -> dict:
    """Every path under *root* with its bytes and mtime: what "nothing changed" means."""
    out = {}
    for p in sorted(root.rglob("*")):
        st = p.lstat()
        out[str(p.relative_to(root))] = (p.read_bytes() if p.is_file() else b"", st.st_mtime_ns)
    return out


# --------------------------------------------------------------------------- #
#  A taken film name
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("folder", [HOUSE, IRIS])
def test_a_taken_film_name_is_refused_at_post_and_nothing_on_disk_changes(desk, cfg_dir, folder):
    """source: live owner re-posted /tasks --durable film name=car-race after a failed car-race job, 2026-10-18 (step 1: "cutlist.cuts: dest already exists, pick a new name: …/.xlii/agents/house/film/car-race/cuts.json")"""
    taken = desk / folder / "car-race"
    taken.mkdir(parents=True)
    (taken / "cuts.json").write_text('{"cuts": []}\n')
    before = _tree(desk)
    with pytest.raises(R.JobRunError) as e:
        _film(desk, "car-race")
    assert str(e.value) == (f"refused: name=car-race is taken — a film by that name exists ({folder}/car-race/); "
                            "pick another name")
    assert R.list_records() == [] and not any(R.runs_root().glob("*")), "a refused post wrote a job file"
    assert _tree(desk) == before


def test_a_fresh_film_name_posts(desk, cfg_dir):
    """source: owner 2026-10-18 "A fresh name posts" (the fix brief)"""
    (desk / HOUSE / "car-race").mkdir(parents=True)
    rec = _film(desk, "car-race-2")
    assert rec["state"] == R.QUEUED and R.load(rec["id"]) is not None
    assert not (desk / HOUSE / "car-race-2").exists()          # the post makes no folder


@pytest.mark.parametrize("name", ["a/b", "car race", "../car-race"])
def test_a_film_name_that_is_not_letters_digits_dot_underscore_dash_is_refused(desk, cfg_dir, name):
    """source: spec xlii/stock_tasks/film.toml (the name's help: "letters, digits, . _ -")"""
    with pytest.raises(R.JobRunError) as e:
        _film(desk, name)
    assert str(e.value).startswith(f"refused: name={name} is not a name — letters, digits, . _ - (name: ")
    assert R.list_records() == []


def test_the_tasks_line_refuses_a_taken_name_before_it_asks_to_post(tmp_path, cfg_dir, monkeypatch):
    """source: owner 2026-10-18 "post_refusals, which runs in job_runs.post and in /tasks before its prompt" (the fix brief)"""
    import xlii.tools as tools
    from xlii.repl_cmds import register_all
    from xlii.repl_cmds.tasks import _tasks_handler
    from xlii.repl_state import REPLState

    register_all()
    asked: list[str] = []
    monkeypatch.setattr(tools, "_confirm", lambda p="": asked.append(p) or "y")
    monkeypatch.setattr(R, "spawn_runner", lambda jid: pytest.fail("a runner started for a refused post"))
    agent = make_agent(tmp_path, cfg=make_cfg())
    (tmp_path / HOUSE / "car-race").mkdir(parents=True)
    st = REPLState(console=FakeConsole(), agent=agent, project=agent.project, cfg=agent.cfg, pool=agent.pool)
    _tasks_handler('/tasks --durable film name=car-race length=30 brief="two cars"', st.as_context_dict())
    line = f"refused: name=car-race is taken — a film by that name exists ({HOUSE}/car-race/); pick another name"
    assert line in " ".join(st.console.text.split())
    assert asked == [] and R.list_records() == []


def test_new_name_and_its_under_folders_survive_the_task_maker(tmp_path):
    """source: invariant the task maker keeps every param field the TOML declares"""
    pipe = load_stock_pipeline("film")
    name = pipe.params[0]
    assert (name.kind, name.under) == ("new-name", [HOUSE, IRIS])
    path = tmp_path / "film.toml"
    path.write_text(emit_pipeline_toml(pipeline_as_spec(pipe)))
    again = _read_pipeline_toml(path, "film")
    assert (again.params[0].kind, again.params[0].under) == ("new-name", [HOUSE, IRIS])


@pytest.mark.parametrize("decl, why", [
    ('kind = "new-name"\nunder = ["/etc"]', "a folder inside the desk"),
    ('kind = "new-name"\nunder = ["a/../../b"]', "a folder inside the desk"),
    ('under = ["films"]', 'under is for a kind = "new-name" param'),
])
def test_an_under_list_outside_the_desk_or_on_another_kind_is_refused_at_load(tmp_path, decl, why):
    """source: invariant a post-time check only looks inside the desk the job runs in"""
    path = tmp_path / "t.toml"
    path.write_text(f'name = "t"\n[params.name]\nrequired = true\n{decl}\n[[step]]\nrun = "echo {{{{name}}}}"\n')
    with pytest.raises(T.TaskParseError) as e:
        _read_pipeline_toml(path, "t")
    assert why in str(e.value)


def test_a_new_name_with_no_under_list_checks_only_its_characters(tmp_path):
    """source: shape"""
    path = tmp_path / "t.toml"
    path.write_text('name = "t"\n[params.name]\nkind = "new-name"\n[[step]]\nrun = "echo {{name}}"\n')
    pipe = _read_pipeline_toml(path, "t")
    (tmp_path / "x").mkdir()
    assert post_refusals(pipe, {"name": "x"}, base=str(tmp_path)) == ([], {"name": "x"})
    assert post_refusals(pipe, {"name": "x/y"}, base=str(tmp_path))[0][0].startswith("refused: name=x/y is not a name")


# --------------------------------------------------------------------------- #
#  The jobs pane
# --------------------------------------------------------------------------- #

_FAILS = 'name = "bad"\n[[step]]\nid = "a"\nrun = "echo nope >&2; echo boom >&2; exit 3"\n[[step]]\nid = "b"\nrun = "echo b"\n'
_QUESTION = """name = "ask"
[[step]]
id = "a"
run = "echo the cut list"
[[step]]
id = "cuts-ok"
owner = { ask = "Make the film on these cuts?", show = "{{prev}}" }
[[step]]
id = "go"
run = "echo go"
"""


def _post_toml(tmp_path: Path, toml: str, name: str) -> dict:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(toml)
    return R.post(T.load_pipeline(xli, name), {}, project_root=root, xli_dir=xli, options={"yes": True})


def _age(rec: dict, stamp: str) -> None:
    path = R.runs_root() / f"{rec['id']}.json"
    data = json.loads(path.read_text())
    data["created_at"] = stamp
    path.write_text(json.dumps(data))


def test_the_jobs_pane_lists_a_failed_durable_job_with_its_error_newest_first(tmp_path, cfg_dir):
    """source: live owner 2026-10-18 "it says durable job d-e285b700aebe — film · xlii job show … · jobs://d-e285b700aebe.. but it shows nothing in the jobs pane" (it failed within a second)"""
    old = _post_toml(tmp_path, _FAILS, "bad")
    _age(old, "2026-10-01T00:00:00+00:00")
    (failed,) = [r for r in R.run_due(only_id=old["id"])]
    assert failed["state"] == R.FAILED
    new = _post_toml(tmp_path, 'name = "later"\n[[step]]\nrun = "true"\n', "later")
    pane = JobsPane("jobs://")
    rows = [r for r in pane.render().rows if r.address != "jobs://#clear"]
    assert [r.address for r in rows] == [f"jobs://{new['id']}", f"jobs://{old['id']}"]
    assert rows[0].text == f"◦ {new['id']}  later  ·  queued  ·  step 1 0/1"
    assert rows[1].text == f"✗ {old['id']}  bad  ·  failed 0/2  ·  {R.error_line(R.load(old['id']))}"
    assert "boom" in rows[1].text
    (node,) = [n for n in JobsProvider().list(Address.parse("jobs://")) if n.address == f"jobs://{old['id']}"]
    assert node.extra["status"] == "failed" and "boom" in node.extra["error"]
    pane.select_index(2)
    assert [a.name for a in pane.actions()] == ["clear", "view"]   # /jobs cancel reaches no durable job


def test_the_jobs_pane_shows_a_waiting_job_with_its_question_and_seeds_yes_and_no(tmp_path, cfg_dir):
    """source: owner 2026-10-18 "A job waiting on the owner shows its question and the approve/deny actions … reuse the existing /jobs approve|deny wiring" (the fix brief)"""
    rec = _post_toml(tmp_path, _QUESTION, "ask")
    (out,) = R.run_due()
    assert R.waiting_on_owner(out)
    pane = JobsPane("jobs://")
    rows = [r for r in pane.render().rows if r.address != "jobs://#clear"]
    assert [r.address for r in rows] == [f"jobs://{rec['id']}"]          # once, as the ask
    assert rows[0].text.startswith(f"waiting on you: {rec['id']} ask asks: Make the film on these cuts?")
    pane.select_index(1)
    acts = {a.name: a for a in pane.actions()}
    assert [a.name for a in pane.actions()] == ["clear", "view", "approve", "deny"]
    assert (acts["approve"].label, acts["deny"].label) == ("Yes (seed)", "No (seed)")
    assert acts["approve"].outcome.kind == PREFILL and acts["approve"].outcome.text == R.approve_line(out)
    assert acts["deny"].outcome.text == R.deny_line(out)
    assert R.board_state(out) == "waiting on you"


def test_an_open_face_jobs_pane_follows_the_durable_records(tmp_path, cfg_dir):
    """source: live owner 2026-10-18 "it shows nothing in the jobs pane" (the pane was projected before the job failed and never again)"""
    from tests.test_serve_face import _fake_state
    from xlii.panes.dock import Dock
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append
    dock = Dock(slots=("jobs",))
    dock.open_address("jobs://", slot="jobs")
    projected: list[list[str]] = []
    server._deck = SimpleNamespace(_dock=dock, send_snapshot=lambda: projected.append(
        [r.text for r in dock.slots["jobs"].render().rows]))
    assert server._durable_board_tick(force=True) is True             # first look: the board as it is
    assert server._durable_board_tick(force=True) is False            # nothing changed: nothing sent
    rec = _post_toml(tmp_path, _FAILS, "bad")
    R.run_due(only_id=rec["id"])
    assert server._durable_board_tick(force=True) is True
    assert any(t.startswith(f"✗ {rec['id']}  bad  ·  failed") and "boom" in t for t in projected[-1])
    assert server._durable_board_tick() is False                      # the next look waits its few seconds
    server._deck = SimpleNamespace(_dock=Dock(slots=("git",)), send_snapshot=lambda: pytest.fail("no jobs pane"))
    os.utime(R.runs_root() / f"{rec['id']}.json", ns=(1, 1))
    assert server._durable_board_tick(force=True) is False            # no jobs pane open: no deck sent
