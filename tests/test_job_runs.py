"""Durable jobs J0 — the record, the lease, requeue-at-cursor, and the reads.

The gate (proposals/durable-jobs.md J0): a durable task killed with ``kill -9``
mid-step is requeued by the next runner at the step it was in, finished steps
are not re-run, and ``jobs://`` shows it from a fresh process with no session."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii
from helpers import FakeConsole, make_agent, make_cfg
from xlii import job_runs as R
from xlii import tasks as T
from xlii.repl_cmds import register_all
from xlii.repl_cmds.tasks import _parse_run_flags, _tasks_handler
from xlii.repl_state import REPLState

register_all()

_WORKTREE = Path(xlii.__file__).resolve().parents[1]

_GATE_TOML = """name = "gate"
[[step]]
id = "a"
run = "echo a >> log"
[[step]]
id = "b"
run = "if [ -f s ]; then echo b2 >> log; else touch s; echo b >> log; sleep 60; fi"
[[step]]
id = "c"
run = "echo c >> log"
"""


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    return d


def _project(tmp_path: Path, toml: str = _GATE_TOML, name: str = "gate") -> tuple[Path, Path]:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(toml)
    return root, xli


def _post(tmp_path: Path, *, toml: str = _GATE_TOML, name: str = "gate", lease_s: float = 2.0) -> dict:
    root, xli = _project(tmp_path, toml, name)
    pipe = T.load_pipeline(xli, name)
    return R.post(pipe, {}, project_root=root, xli_dir=xli, options={"yes": True}, lease_s=lease_s)


def _child_env(cfg_dir: Path, home: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS")}
    env.update(PYTHONPATH=str(_WORKTREE), XLII_CONFIG_DIR=str(cfg_dir), HOME=str(home))
    return env


def _held_elsewhere(job_id: str) -> None:
    """Make the lease look like another machine's runner: only its TTL can expire it
    (a runner on this host and boot that is still alive holds its lease)."""
    path = R.runs_root() / f"{job_id}.json"
    data = json.loads(path.read_text())
    data["lease"]["host"] = "elsewhere.invalid"
    path.write_text(json.dumps(data))


def _wait_for(pred, *, deadline_s: float = 30.0, step: float = 0.05) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return pred()


# --------------------------------------------------------------------------- #
#  The gate
# --------------------------------------------------------------------------- #

def test_gate_kill9_mid_step_requeues_at_that_step_and_skips_finished_ones(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0 (Gate)"""
    from xlii.shellgate import MODIFIES_SYSTEM, NETWORK, classify_command

    rec = _post(tmp_path)
    root = Path(rec["project_root"])
    for s in rec["run"]["steps"]:
        assert classify_command(s["body"], root) not in (NETWORK, MODIFIES_SYSTEM)

    home = tmp_path / "home"
    home.mkdir()
    with open(tmp_path / "runner.log", "wb") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "xlii", "job", "run-due", "--id", rec["id"]],
            cwd=str(tmp_path), env=_child_env(cfg_dir, home),
            stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )
    try:
        log = root / "log"
        assert _wait_for(lambda: log.exists() and log.read_text().split() == ["a", "b"]), \
            (tmp_path / "runner.log").read_text()
    finally:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)

    killed = R.load(rec["id"])
    assert killed["state"] == R.RUNNING
    assert killed["run"]["cursor_id"] == "b"
    assert killed["lease"] is not None

    listing = subprocess.run(
        [sys.executable, "-m", "xlii", "ls", "jobs://"],
        cwd=str(tmp_path), env=_child_env(cfg_dir, home),
        capture_output=True, text=True, timeout=60,
    )
    assert listing.returncode == 0, listing.stderr
    assert rec["id"] in listing.stdout and "running" in listing.stdout

    ran = R.run_due(now=time.time() + 3)
    assert [r["id"] for r in ran] == [rec["id"]]
    done = R.load(rec["id"])
    assert (root / "log").read_text().split() == ["a", "b", "b2", "c"]
    assert done["state"] == R.DONE
    assert done["requeues"] == 1 and done["attempts"] == 2
    assert any(h["note"] == "lease expired; requeued at b" for h in done["history"])


# --------------------------------------------------------------------------- #
#  The record and the lease
# --------------------------------------------------------------------------- #

def test_post_writes_a_queued_record_under_the_config_dir(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path)
    assert R.is_durable_id(rec["id"])
    path = cfg_dir / "jobs" / "runs" / f"{rec['id']}.json"
    on_disk = json.loads(path.read_text())
    assert on_disk["state"] == R.QUEUED and on_disk["lease"] is None
    assert on_disk["kind"] == "task" and on_disk["name"] == "gate"
    assert on_disk["options"]["yes"] is True
    assert on_disk["progress"] == {"done": 0, "total": 3, "step": "a"}
    assert on_disk["run"]["cursor"] == 0


def test_claim_takes_a_queued_record_once(tmp_path, cfg_dir):
    """source: invariant two runners cannot both hold one record"""
    rec = _post(tmp_path)
    first = R.claim(rec["id"], "host:1:aaaa")
    assert first is not None and first["state"] == R.RUNNING and first["attempts"] == 1
    assert R.claim(rec["id"], "host:2:bbbb") is None


def test_reap_requeues_an_expired_lease_at_the_cursor(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path, lease_s=2)
    R.claim(rec["id"], "host:1:aaaa")
    _held_elsewhere(rec["id"])
    assert R.reap_expired(time.time()) == []
    assert R.reap_expired(time.time() + 10) == [rec["id"]]
    back = R.load(rec["id"])
    assert back["state"] == R.QUEUED and back["requeues"] == 1 and back["lease"] is None
    assert back["history"][-1]["note"] == "lease expired; requeued at a"


def test_lease_on_this_host_with_a_dead_pid_is_expired_now(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    lease = {"owner": "x", "host": R.socket.gethostname(), "pid": proc.pid,
             "boot_id": R._boot_id(), "expires_at": time.time() + 600}
    if not lease["boot_id"]:
        pytest.skip("no boot id on this platform")
    assert R.lease_expired(lease, time.time())
    assert not R.lease_expired({**lease, "pid": os.getpid()}, time.time())


def test_heartbeat_renews_the_lease(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path, lease_s=0.5)
    held = R.claim(rec["id"], "host:1:aaaa")
    first_expiry = held["lease"]["expires_at"]
    beat = R._Heartbeat(rec["id"], "host:1:aaaa", 0.5)
    beat.start()
    try:
        assert _wait_for(lambda: beat.renewals >= 2, deadline_s=5)
    finally:
        beat.stop()
    assert R.load(rec["id"])["lease"]["expires_at"] > first_expiry
    assert not beat.lost


def test_a_runner_that_lost_its_lease_cannot_write(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path, lease_s=2)
    R.claim(rec["id"], "old:1:aaaa")
    _held_elsewhere(rec["id"])
    R.reap_expired(time.time() + 10)
    assert R.claim(rec["id"], "new:2:bbbb") is not None
    before = R.load(rec["id"])

    run = T.TaskRun.from_dict(before["run"])
    run.cursor, run.cursor_id, run.carry = 2, "c", "stale"
    with pytest.raises(R.LeaseLost):
        R._checkpointer(rec["id"], "old:1:aaaa")(run)
    with pytest.raises(R.LeaseLost):
        R.renew(rec["id"], "old:1:aaaa")
    with pytest.raises(R.LeaseLost):
        R.finish(rec["id"], R.DONE, owner="old:1:aaaa")
    after = R.load(rec["id"])
    assert after["run"] == before["run"]
    assert after["lease"]["owner"] == "new:2:bbbb" and after["state"] == R.RUNNING


def test_lease_lost_mid_run_stops_before_the_next_step(tmp_path, cfg_dir):
    """source: invariant fencing: a superseded runner stops at its next checkpoint and writes nothing"""
    rec = _post(tmp_path, lease_s=2)
    held = R.claim(rec["id"], "old:1:aaaa")
    _held_elsewhere(rec["id"])
    R.reap_expired(time.time() + 10)
    R.claim(rec["id"], "new:2:bbbb")
    out = R._run_claimed(held, "old:1:aaaa")
    root = Path(rec["project_root"])
    assert (root / "log").read_text().split() == ["a"]   # a ran; the checkpoint after it was refused
    assert out["lease"]["owner"] == "new:2:bbbb"
    assert R.load(rec["id"])["run"]["cursor"] == 0


def test_cancel_a_queued_record_is_immediate(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path)
    assert R.cancel(rec["id"])["state"] == R.CANCELLED
    assert R.run_due() == []


def test_cancel_a_running_record_stops_it_at_the_next_checkpoint(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path, toml='name = "two"\n[[step]]\nid = "one"\nrun = "echo 1 >> log"\n'
                               '[[step]]\nid = "two"\nrun = "echo 2 >> log"\n', name="two")
    held = R.claim(rec["id"], "host:1:aaaa")
    asked = R.cancel(rec["id"])
    assert asked["state"] == R.RUNNING and asked["cancel_requested"] is True
    out = R._run_claimed(held, "host:1:aaaa")
    assert out["state"] == R.CANCELLED
    assert (Path(rec["project_root"]) / "log").read_text().split() == ["1"]


def test_a_gate_that_would_prompt_waits_on_the_owner(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md decision 8 (J3 replaces J0's fail-closed)"""
    _post(tmp_path, toml='name = "net"\n[[step]]\nid = "fetch"\nrun = "curl http://example.invalid"\n',
                name="net")
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER
    assert out["ask"]["reason"] == "classified as network"
    assert out["ask"]["command"] == "curl http://example.invalid"


def test_agent_steps_fail_the_runner_by_name(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    root, xli = _project(tmp_path)
    pipe = T.parse_inline("echo hi |> ?summarize")
    R.post(pipe, {}, project_root=root, xli_dir=xli, options={"yes": True})
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and R.J0_STEP_KINDS_NOTE in out["error"]


def test_run_due_prunes_finished_records_older_than_thirty_days(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    old_done = _post(tmp_path)
    R.finish(old_done["id"], R.DONE)
    old_queued = _post(tmp_path)
    R.cancel(old_queued["id"])  # cancelled: finished, but recent
    fresh_done = _post(tmp_path)
    R.finish(fresh_done["id"], R.DONE)
    path = R.runs_root() / f"{old_done['id']}.json"
    data = json.loads(path.read_text())
    data["updated_at"] = R._iso(time.time() - 31 * 86400)
    path.write_text(json.dumps(data))
    R.log_path(old_done["id"]).write_text("log\n")

    assert R.prune() == [old_done["id"]]
    assert R.load(old_done["id"]) is None and not R.log_path(old_done["id"]).exists()
    assert R.load(old_queued["id"]) is not None and R.load(fresh_done["id"]) is not None


def test_durable_runs_stay_out_of_the_project_run_files(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path, toml='name = "one"\n[[step]]\nrun = "echo 1"\n', name="one")
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert not T.runs_dir(Path(rec["xli_dir"])).exists()


def test_history_is_capped(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    rec = _post(tmp_path)

    def noisy(r):
        for i in range(80):
            R._history(r, "note", str(i))
        return True

    out = R._mutate(rec["id"], noisy)
    assert len(out["history"]) == R.HISTORY_CAP and out["history"][-1]["note"] == "79"


# --------------------------------------------------------------------------- #
#  Reads: jobs://, xlii job ls / show / cancel
# --------------------------------------------------------------------------- #

def test_jobs_provider_lists_and_reads_durable_records_with_no_session(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    from xlii.addressing import Address
    from xlii.addressing.builtins.jobs import JobsProvider

    rec = _post(tmp_path)
    prov = JobsProvider()
    nodes = prov.list(Address.parse("jobs://"))
    assert [n.address for n in nodes] == [f"jobs://{rec['id']}"]
    assert "queued" in nodes[0].name and nodes[0].extra["durable"] is True
    addr = Address.parse(f"jobs://{rec['id']}")
    assert prov.exists(addr) and prov.resolve(addr).ok
    text = prov.read(addr).decode()
    assert text.startswith(f"# job {rec['id']} — gate")
    assert "- state: ◦ queued" in text
    assert not prov.exists(Address.parse("jobs://d-000000000000"))


def test_xlii_job_ls_shows_a_durable_section(tmp_path, cfg_dir, capsys):
    """source: spec proposals/durable-jobs.md J0"""
    from xlii.cmds.jobs import cmd_job_ls

    rec = _post(tmp_path)
    R.claim(rec["id"], "host:1:aaaa")
    assert cmd_job_ls(SimpleNamespace()) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "durable"
    assert out[1].split()[:4] == [rec["id"], "running", "task", "gate"]
    assert out[1].rstrip().endswith("0/3  · step a")


def test_xlii_job_ls_with_nothing_says_no_jobs(tmp_path, cfg_dir, capsys):
    """source: shape"""
    from xlii.cmds.jobs import cmd_job_ls

    assert cmd_job_ls(SimpleNamespace()) == 0
    assert capsys.readouterr().out.strip() == "(no jobs)"


def test_xlii_job_show_and_cancel_handle_durable_ids(tmp_path, cfg_dir, capsys):
    """source: spec proposals/durable-jobs.md J0"""
    from xlii.cmds.jobs import cmd_job_cancel, cmd_job_show

    rec = _post(tmp_path)
    assert cmd_job_show(SimpleNamespace(id=rec["id"])) == 0
    assert f"# job {rec['id']}" in capsys.readouterr().out
    assert cmd_job_cancel(SimpleNamespace(id=rec["id"])) == 0
    assert capsys.readouterr().out.strip() == rec["id"]
    assert cmd_job_cancel(SimpleNamespace(id=rec["id"])) == 1
    assert "already cancelled" in capsys.readouterr().err


def test_xlii_job_run_due_reports_each_record(tmp_path, cfg_dir, capsys):
    """source: spec proposals/durable-jobs.md J0"""
    from xlii.cmds.jobs import cmd_job_run_due

    rec = _post(tmp_path, toml='name = "one"\n[[step]]\nrun = "echo 1"\n', name="one")
    assert cmd_job_run_due(SimpleNamespace(id=rec["id"])) == 0
    assert capsys.readouterr().out.strip() == f"{rec['id']}  done"
    assert cmd_job_run_due(SimpleNamespace(id="d-000000000000")) == 1


# --------------------------------------------------------------------------- #
#  /tasks --durable
# --------------------------------------------------------------------------- #

def _state(tmp_path: Path) -> REPLState:
    agent = make_agent(tmp_path, cfg=make_cfg())
    (tmp_path / ".xlii").mkdir(parents=True, exist_ok=True)
    return REPLState(console=FakeConsole(), agent=agent, project=agent.project,
                     cfg=agent.cfg, pool=agent.pool)


def test_durable_flag_parsed():
    """source: shape"""
    opts, target = _parse_run_flags("--durable gate --yes")
    assert opts["durable"] is True and opts["yes"] is True and target == "gate"


def test_tasks_durable_refuses_without_a_project(cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    con = FakeConsole()
    _tasks_handler("/tasks --durable 'echo hi' --yes", {"console": con})
    assert "needs a project" in con.text
    assert R.list_records() == []


def test_tasks_durable_refuses_agent_and_slash_steps(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J0"""
    st = _state(tmp_path)
    _tasks_handler("/tasks --durable --yes 'echo hi |> ?summarize'", st.as_context_dict())
    assert R.J0_STEP_KINDS_NOTE in st.console.text
    assert R.list_records() == []


def test_tasks_durable_posts_and_spawns_a_runner(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J0"""
    spawned: list[str] = []
    monkeypatch.setattr(R, "spawn_runner", lambda jid: spawned.append(jid) or 0)
    st = _state(tmp_path)
    _tasks_handler("/tasks run --durable --yes 'echo hi |> cat'", st.as_context_dict())
    (rec,) = R.list_records()
    assert spawned == [rec["id"]]
    assert rec["state"] == R.QUEUED and rec["options"]["yes"] is True
    assert f"xlii job show {rec['id']}" in st.console.text


def test_tasks_durable_without_yes_asks_once_up_front(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J0"""
    import xlii.tools as tools

    monkeypatch.setattr(R, "spawn_runner", lambda jid: 0)
    asked: list[str] = []
    answers = iter(["n", "y"])
    monkeypatch.setattr(tools, "_confirm", lambda p="": asked.append(p) or next(answers))
    st = _state(tmp_path)
    _tasks_handler("/tasks --durable 'echo hi'", st.as_context_dict())
    assert "(not posted)" in st.console.text and R.list_records() == []
    _tasks_handler("/tasks --durable 'echo hi'", st.as_context_dict())
    (rec,) = R.list_records()
    assert rec["options"]["yes"] is True
    assert len(asked) == 2 and "pipeline:" in st.console.text


# --------------------------------------------------------------------------- #
#  Review fold (2026-10-11)
# --------------------------------------------------------------------------- #

_SPLIT_NET_TOML = """name = "fan"
[[step]]
id = "fan"
split = ["x", "y"]
join = "j"
[[step]]
id = "x"
run = "curl http://example.invalid ; touch B_RAN"
[[step]]
id = "y"
run = "echo y"
[[step]]
id = "j"
run = "cat"
"""


def test_a_classified_split_branch_waits_on_the_owner_and_never_runs(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md decision 8 (J3: a split branch the shell gate stops waits on the owner)"""
    rec = _post(tmp_path, toml=_SPLIT_NET_TOML, name="fan")
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER
    assert out["ask"]["step"] == "x" and out["ask"]["reason"] == "classified as network"
    assert not (Path(rec["project_root"]) / "B_RAN").exists()


def test_a_classified_split_branch_asks_in_the_foreground_even_with_yes(tmp_path, monkeypatch):
    """source: invariant a split branch passes the same shell gate as a plain shell step"""
    import xlii.tools as tools

    root, xli = _project(tmp_path, _SPLIT_NET_TOML, "fan")
    asked: list[str] = []
    monkeypatch.setattr(tools, "_confirm", lambda p="": asked.append(p) or "n")
    con = FakeConsole()
    out = T.run_pipeline(T.load_pipeline(xli, "fan"),
                         {"console": con, "project": SimpleNamespace(project_root=root)}, yes=True)
    assert not out.ok and len(asked) == 1
    assert "classified as network" in con.text
    assert not (root / "B_RAN").exists()


def test_killing_only_the_runner_pid_never_overlaps_the_step(tmp_path, cfg_dir):
    """source: invariant a step left running by a dead runner is gone before the step runs again"""
    rec = _post(tmp_path, toml='name = "long"\n[[step]]\nid = "long"\n'
                               'run = "echo start >> log; sleep 3; echo end >> log"\n', name="long")
    root = Path(rec["project_root"])
    home = tmp_path / "home"
    home.mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-m", "xlii", "job", "run-due", "--id", rec["id"]],
        cwd=str(tmp_path), env=_child_env(cfg_dir, home),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    log = root / "log"
    try:
        assert _wait_for(lambda: log.exists() and (R.load(rec["id"])["lease"] or {}).get("steps"))
    finally:
        os.kill(proc.pid, signal.SIGKILL)   # the runner only, not its group
        proc.wait(timeout=10)
    pgids = [g["pgid"] for g in R.load(rec["id"])["lease"]["steps"]]

    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert log.read_text().split() == ["start", "start", "end"]
    for pgid in pgids:
        with pytest.raises(ProcessLookupError):
            os.killpg(pgid, 0)
    time.sleep(0.2)
    assert log.read_text().split() == ["start", "start", "end"]


def test_a_live_runner_holds_its_lease_past_the_wall_clock(tmp_path, cfg_dir):
    """source: invariant on one host and boot a live runner with the recorded start time keeps its lease"""
    rec = _post(tmp_path, lease_s=2)
    held = R.claim(rec["id"], "host:1:aaaa")
    if not held["lease"].get("boot_id"):
        pytest.skip("no /proc on this platform")
    later = time.time() + 86400
    assert not R.lease_expired(held["lease"], later)
    assert R.reap_expired(later) == []
    reused = {**held["lease"], "pid_start": "1"}       # the pid now belongs to another process
    assert R.lease_expired(reused, time.time())


@pytest.mark.parametrize("variant", ["run_list", "steps_str", "cursor_str"])
def test_a_malformed_record_is_skipped_and_newer_jobs_still_run(tmp_path, cfg_dir, variant):
    """source: invariant one bad record never stops a runner pass"""
    toml = 'name = "ok"\n[[step]]\nrun = "echo ok"\n'
    bad = _post(tmp_path, toml=toml, name="ok")
    good = _post(tmp_path, toml=toml, name="ok")
    path = R.runs_root() / f"{bad['id']}.json"
    data = json.loads(path.read_text())
    if variant == "run_list":
        data["run"] = [1]
    elif variant == "steps_str":
        data["run"]["steps"] = "abc"
    else:
        data["run"]["cursor"] = "x"
    path.write_text(json.dumps(data))
    ran = R.run_due()
    assert [r["id"] for r in ran] == [good["id"]] and ran[0]["state"] == R.DONE
    assert R.load(bad["id"]) is None
    assert [r["id"] for r in R.list_records()] == [good["id"]]
    with pytest.raises(R.JobRunError):
        R.cancel(bad["id"])
    with pytest.raises(R.JobRunError):
        R.finish(bad["id"], R.FAILED)


def test_run_due_survives_an_error_in_one_job(tmp_path, cfg_dir, monkeypatch):
    """source: invariant one bad record never stops a runner pass"""
    toml = 'name = "ok"\n[[step]]\nrun = "echo ok"\n'
    first = _post(tmp_path, toml=toml, name="ok")
    second = _post(tmp_path, toml=toml, name="ok")
    real = R._run_claimed

    def flaky(rec, owner, cfg=None, now=None, **kw):
        if rec["id"] == first["id"]:
            raise RuntimeError("boom")
        return real(rec, owner, cfg, now, **kw)

    monkeypatch.setattr(R, "_run_claimed", flaky)
    ran = R.run_due()
    assert [r["id"] for r in ran] == [second["id"]] and ran[0]["state"] == R.DONE


def test_a_cancel_during_the_last_step_finishes_done(tmp_path, cfg_dir):
    """source: invariant a run whose every step finished is done, not cancelled"""
    rec = _post(tmp_path, toml='name = "one"\n[[step]]\nid = "one"\nrun = "echo 1 >> log"\n', name="one")
    held = R.claim(rec["id"], "host:1:aaaa")
    R.cancel(rec["id"])
    out = R._run_claimed(held, "host:1:aaaa")
    assert out["state"] == R.DONE


def test_spawn_runner_reaps_the_runner(tmp_path, cfg_dir):
    """source: invariant the spawned runner does not linger as a zombie"""
    rec = _post(tmp_path, toml='name = "one"\n[[step]]\nrun = "echo 1"\n', name="one")
    pid = R.spawn_runner(rec["id"])
    assert _wait_for(lambda: R.load(rec["id"])["state"] == R.DONE)
    assert _wait_for(lambda: not Path(f"/proc/{pid}").exists(), deadline_s=10)
