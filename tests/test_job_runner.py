"""Durable jobs J2 — the runner, its one lock, its stop, and the reboot.

The gate (proposals/durable-jobs.md J2): with the runner under a service that
restarts it, a waiting job resumes after a simulated reboot (the runner process
is killed and a new one started, as ``Restart=always`` does) and finishes."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import xlii
from xlii import job_runner as JR
from xlii import job_runs as R
from xlii import tasks as T

_WORKTREE = Path(xlii.__file__).resolve().parents[1]


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return d


def _post(tmp_path: Path, toml: str, name: str = "job") -> dict:
    root = tmp_path / "proj"
    xli = root / ".xlii"
    T.tasks_dir(xli).mkdir(parents=True, exist_ok=True)
    (T.tasks_dir(xli) / f"{name}.toml").write_text(toml)
    pipe = T.load_pipeline(xli, name)
    return R.post(pipe, {}, project_root=root, xli_dir=xli, options={"yes": True})


def _log(rec: dict) -> list[str]:
    path = Path(rec["project_root"]) / "log"
    return path.read_text().split() if path.exists() else []


def _child_env(cfg_dir: Path, home: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS", "XLII_HOUSE_METER")}
    env.update(PYTHONPATH=str(_WORKTREE), XLII_CONFIG_DIR=str(cfg_dir), HOME=str(home))
    return env


def _runner(tmp_path: Path, cfg_dir: Path, *args: str, log: str = "runner.log") -> subprocess.Popen:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    with open(tmp_path / log, "ab") as out:
        return subprocess.Popen(
            [sys.executable, "-m", "xlii", "job", "runner", *args],
            cwd=str(tmp_path), env=_child_env(cfg_dir, home),
            stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )


def _wait_for(pred, *, deadline_s: float = 15.0, step: float = 0.05) -> bool:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return pred()


def _state(job_id: str) -> str:
    return (R.load(job_id) or {}).get("state", "")


def _gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


# --------------------------------------------------------------------------- #
#  The gate
# --------------------------------------------------------------------------- #

# Step b asks to be tried again in a second on its first attempt and passes on
# its second; a and c count how often they ran.
_GATE = """name = "job"
[[step]]
id = "a"
run = "echo a >> log"
[[step]]
id = "b"
run = '''
n=$(cat count 2>/dev/null || echo 0); n=$((n+1)); echo $n > count; echo b$n >> log
if [ $n -eq 1 ]; then echo "xlii: retry 1 transient"; exit 1; fi
echo b ok
'''
retry = { on = ["transient"], every = "1s", for = "1h" }
[[step]]
id = "c"
run = "echo c >> log"
"""


def test_gate_a_waiting_job_resumes_after_the_runner_is_killed_and_restarted(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (Gate)"""
    rec = _post(tmp_path, _GATE)
    jid = rec["id"]
    first = _runner(tmp_path, cfg_dir)          # a pass now, the next in a minute
    try:
        assert _wait_for(lambda: _state(jid) == R.WAITING), (tmp_path / "runner.log").read_text()
    finally:
        first.kill()                            # the reboot: no clean exit, no requeue
        first.wait(timeout=10)
    assert first.returncode == -signal.SIGKILL
    assert _state(jid) == R.WAITING and _log(rec) == ["a", "b1"]

    second = _runner(tmp_path, cfg_dir, "--every", "0.5")   # what Restart=always starts
    try:
        assert _wait_for(lambda: _state(jid) == R.DONE), (tmp_path / "runner.log").read_text()
    finally:
        second.send_signal(signal.SIGTERM)
        assert second.wait(timeout=15) == 0
    done = R.load(jid)
    assert _log(rec) == ["a", "b1", "b2", "c"]          # a ran once, b resumed, c finished
    assert done["attempts"] == 2 and done["lease"] is None
    events = [(h["event"], h["cursor_id"]) for h in done["history"]]
    assert ("waiting", "b") in events and ("queued", "b") in events
    out = (tmp_path / "runner.log").read_text()
    assert "job runner up" in out and f"runner pass: {jid} done" in out and "job runner stopped" in out
    last = JR.last_pass()
    assert last["runner"] == "runner" and last["pid"] == second.pid


# --------------------------------------------------------------------------- #
#  Stopping a runner
# --------------------------------------------------------------------------- #

_SLEEPER = """name = "job"
[[step]]
id = "a"
run = "if [ -f once ]; then echo a >> log; else touch once; echo $$ > pgid; echo a >> log; sleep 30; fi"
[[step]]
id = "b"
run = "echo b >> log"
"""


def test_sigterm_stops_the_steps_process_group_and_requeues_the_job_at_that_step(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    rec = _post(tmp_path, _SLEEPER)
    jid = rec["id"]
    pgid_file = Path(rec["project_root"]) / "pgid"
    proc = _runner(tmp_path, cfg_dir, "--grace", "0.5")
    try:
        assert _wait_for(lambda: pgid_file.exists() and pgid_file.read_text().strip()), \
            (tmp_path / "runner.log").read_text()
        pgid = int(pgid_file.read_text())
        assert _wait_for(lambda: [g["pgid"] for g in (R.load(jid)["lease"] or {}).get("steps", [])] == [pgid])
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    assert _gone(pgid)                                   # no orphan: the step's group is gone
    after = R.load(jid)
    assert after["state"] == R.QUEUED and after["lease"] is None
    assert after["run"]["cursor"] == 0                   # at the step it was in
    assert after["history"][-1]["note"] == "runner stopped; requeued at a"
    assert _log(rec) == ["a"]
    # The next runner takes it at once and runs the step again (at-least-once).
    assert [r["state"] for r in R.run_due()] == [R.DONE]
    assert _log(rec) == ["a", "a", "b"]


def test_a_step_that_finishes_within_the_grace_keeps_its_result(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "a"
run = "echo a >> log"
[[step]]
id = "b"
run = "echo b >> log; sleep 0.6; echo b-done >> log"
[[step]]
id = "c"
run = "echo c >> log"
""")
    flag = JR.StopFlag()
    out: list = []
    t = threading.Thread(target=lambda: out.append(R.due_pass(stop=flag, grace_s=10)))
    t.start()
    assert _wait_for(lambda: "b" in _log(rec))
    flag.set()
    t.join(timeout=15)
    assert not t.is_alive()
    after = R.load(rec["id"])
    assert _log(rec) == ["a", "b", "b-done"]
    assert after["state"] == R.QUEUED and after["lease"] is None
    assert after["progress"]["step"] == "c" and after["run"]["cursor"] == 2
    assert [r["state"] for r in out[0].ran] == [R.QUEUED]


def test_a_failure_while_stopping_is_not_recorded(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2
    A step killed by the stop (here: it exits non-zero once the flag is up)
    must not fail the job; it runs again on the next runner."""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "a"
run = "echo a >> log; while [ ! -f stop ]; do sleep 0.05; done; exit 3"
""")
    flag = JR.StopFlag()
    t = threading.Thread(target=lambda: R.due_pass(stop=flag, grace_s=10))
    t.start()
    assert _wait_for(lambda: "a" in _log(rec))
    flag.set()
    (Path(rec["project_root"]) / "stop").touch()
    t.join(timeout=15)
    after = R.load(rec["id"])
    assert after["state"] == R.QUEUED and after["error"] == "" and after["run"]["last_error"] == ""


def test_a_stopped_runner_claims_nothing_more(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1 >> log"\n')
    flag = JR.StopFlag()
    flag.set()
    assert R.due_pass(stop=flag).ran == []
    assert _state(rec["id"]) == R.QUEUED and _log(rec) == []


# --------------------------------------------------------------------------- #
#  One lock, three runners
# --------------------------------------------------------------------------- #

_BLOCKER = """name = "job"
[[step]]
id = "a"
run = "echo a >> log; while [ ! -f go ]; do sleep 0.05; done"
"""


def test_two_passes_started_together_one_runs_and_the_other_skips(tmp_path, cfg_dir):
    """source: invariant one pass at a time per config dir; a busy runner skips its turn"""
    rec = _post(tmp_path, _BLOCKER)
    gate = threading.Barrier(2)
    reports: dict[str, JR.PassReport] = {}

    def go(name: str) -> None:
        gate.wait()
        reports[name] = JR.run_pass(runner=name)

    threads = [threading.Thread(target=go, args=(n,)) for n in ("face", "daemon")]
    for t in threads:
        t.start()
    assert _wait_for(lambda: len(reports) == 1)
    skipped = next(iter(reports.values()))
    assert skipped.skipped == JR.SKIP_BUSY and skipped.ran == []
    (Path(rec["project_root"]) / "go").touch()
    for t in threads:
        t.join(timeout=15)
    ran = [r for r in reports.values() if not r.skipped]
    assert len(ran) == 1 and [x["state"] for x in ran[0].ran] == [R.DONE]
    assert _log(rec) == ["a"]


def test_run_due_skips_while_another_runner_is_mid_pass(tmp_path, cfg_dir, capsys):
    """source: invariant one pass at a time per config dir; a busy runner skips its turn"""
    from xlii.cmds.jobs import cmd_job_run_due

    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1 >> log"\n')
    with JR.pass_lock() as held:
        assert held
        assert cmd_job_run_due(SimpleNamespace(id="")) == 0
        assert "another runner is mid-pass" in capsys.readouterr().err
        assert _state(rec["id"]) == R.QUEUED
    assert cmd_job_run_due(SimpleNamespace(id="")) == 0
    assert _state(rec["id"]) == R.DONE


def test_a_pass_skips_with_no_jobs_and_while_the_house_is_dark(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J2"""
    assert JR.run_pass(runner="face").skipped == JR.SKIP_EMPTY
    assert not R.runs_root().exists()            # a face with no jobs creates nothing
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1 >> log"\n')
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    assert JR.run_pass(runner="face").skipped == JR.SKIP_DARK
    assert _state(rec["id"]) == R.QUEUED
    rep = JR.run_pass(runner="run-due", dark_gate=False)   # the owner's own run-due
    assert [r["state"] for r in rep.ran] == [R.DONE]


def test_a_pass_records_when_it_ran_and_logs_only_when_it_did_something(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1 >> log"\n')
    flag = JR.StopFlag()
    calls: list[int] = []
    lines: list[str] = []

    def load_cfg():
        calls.append(1)
        if len(calls) == 3:
            flag.set()
        return None

    assert JR.run_forever(flag, every_s=0.1, load_cfg=load_cfg, log=lines.append) == 0
    passes = [ln for ln in lines if "runner pass:" in ln]
    assert passes == [f"runner pass: {rec['id']} done"]
    assert lines[0].startswith("job runner up") and lines[-1] == "job runner stopped"
    last = JR.last_pass()
    assert last["runner"] == "runner" and last["pid"] == os.getpid()


def test_the_daemon_clock_hands_ticks_to_the_background_runner():
    """source: spec proposals/durable-jobs.md J2"""
    stop = JR.StopFlag()
    seen: list = []

    class _Bg:
        def tick(self, cfg):
            seen.append(cfg)
            if len(seen) == 2:
                stop.set()

    asyncio.run(asyncio.wait_for(JR.tick_forever(_Bg(), stop, lambda: "CFG", every_s=0), 10))
    assert seen == ["CFG", "CFG"]


def test_a_background_pass_runs_on_its_own_thread_and_one_at_a_time(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    rec = _post(tmp_path, _BLOCKER)
    bg = JR.BackgroundRunner("daemon", every_s=0)
    assert bg.tick(None)
    assert _wait_for(lambda: _state(rec["id"]) == R.RUNNING)
    assert bg._thread.name == "daemon-jobs" and bg._thread is not threading.current_thread()
    assert bg.tick(None) is False                      # busy: no second pass
    (Path(rec["project_root"]) / "go").touch()
    assert bg.close() and _state(rec["id"]) == R.DONE
    assert bg.tick(None) is False                      # closed: nothing more


_LONG = """name = "job"
[[step]]
id = "a"
run = "if [ -f once ]; then echo a >> log; else touch once; echo $$ > pgid; echo a >> log; sleep 30; fi"
[[step]]
id = "b"
run = "echo b >> log"
"""


def test_sigterm_to_the_daemon_requeues_its_running_job_and_leaves_no_step(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review M2)"""
    rec = _post(tmp_path, _LONG)
    calls: list = []
    daemon = SimpleNamespace(shutdown_requested=False,
                             disconnect=lambda: calls.append("disconnect"),
                             loop=SimpleNamespace(stop=lambda: None,
                                                  call_later=lambda t, fn: calls.append(("later", t))))
    bg = JR.BackgroundRunner("daemon", stop=lambda: daemon.shutdown_requested, every_s=0, grace_s=0.3)
    bg.tick(None)
    pgid_file = Path(rec["project_root"]) / "pgid"
    assert _wait_for(lambda: pgid_file.exists() and pgid_file.read_text().strip())
    pgid = int(pgid_file.read_text())
    t0 = time.monotonic()
    JR.daemon_term_handler(daemon, bg)()
    assert daemon.shutdown_requested and calls == ["disconnect", ("later", 5.0)]
    assert bg.close()
    assert time.monotonic() - t0 < 8
    after = R.load(rec["id"])
    assert after["state"] == R.QUEUED and after["lease"] is None and after["run"]["cursor"] == 0
    assert _gone(pgid)


def test_the_daemon_wires_its_runner_and_closes_it(monkeypatch):
    """source: spec proposals/durable-jobs.md J2"""
    pytest.importorskip("omemo")
    pytest.importorskip("slixmpp")
    from xlii.daemon import CommandDaemon

    fake = SimpleNamespace(shutdown_requested=False)
    bg = CommandDaemon._jobs_runner(fake)
    assert isinstance(bg, JR.BackgroundRunner) and bg.runner == "daemon"
    assert CommandDaemon._jobs_runner(fake) is bg and bg.stopping() is False
    fake.shutdown_requested = True
    assert bg.stopping() is True and CommandDaemon.close_jobs(fake) is True


def _face(tmp_path):
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    state.cfg = SimpleNamespace()
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = lambda obj: None
    return server


def test_the_face_runs_its_pass_on_its_own_thread_once_a_minute(tmp_path, monkeypatch):
    """source: spec proposals/durable-jobs.md J2"""
    server = _face(tmp_path)
    seen: list = []
    done = threading.Event()

    def fake_pass(cfg, **kw):
        seen.append((threading.current_thread().name, kw["runner"]))
        done.set()
        return JR.PassReport(runner="face")

    monkeypatch.setattr("xlii.job_runner.run_pass", fake_pass)
    server._jobs_tick()
    assert done.wait(5)
    assert server.close_jobs(timeout=5)
    assert seen == [("face-jobs", "face")]
    server._jobs_tick()          # closed (and inside the minute): nothing
    assert len(seen) == 1


def test_closing_the_face_requeues_its_running_job_and_leaves_no_step(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review M2)"""
    rec = _post(tmp_path, _LONG)
    server = _face(tmp_path)
    server._jobs = JR.BackgroundRunner("face", stop=server._shutdown.is_set, grace_s=0.3)
    server._jobs_tick()
    pgid_file = Path(rec["project_root"]) / "pgid"
    assert _wait_for(lambda: pgid_file.exists() and pgid_file.read_text().strip())
    pgid = int(pgid_file.read_text())
    assert server.close_jobs() is True                 # what teardown and the stdin-close path call
    after = R.load(rec["id"])
    assert after["state"] == R.QUEUED and after["lease"] is None and after["run"]["cursor"] == 0
    assert _gone(pgid)


# --------------------------------------------------------------------------- #
#  install / uninstall / status
# --------------------------------------------------------------------------- #

class _Spy:
    def __init__(self, stdout: str = "", fail: tuple[str, ...] = ()) -> None:
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []
        self.stdout = stdout
        self.fail = fail      # a call whose argv contains one of these words fails

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        self.timeouts.append(kw.get("timeout"))
        rc = 1 if any(w in argv for w in self.fail) else 0
        return subprocess.CompletedProcess(argv, rc, self.stdout, "boom" if rc else "")


_PROBE = ["systemctl", "--user", "show-environment"]


def _which(name: str) -> str:
    return f"/usr/bin/{name}"


@pytest.fixture
def xdg(tmp_path, monkeypatch, cfg_dir):
    d = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(d))
    monkeypatch.setenv("PATH", "/opt/tools/bin:/usr/bin:/bin")
    monkeypatch.setenv("USER", "owner")
    return d


def test_the_unit_runs_this_python_with_the_config_dir_pinned_and_restarts():
    """source: spec proposals/durable-jobs.md J2"""
    from xlii.runner_service import unit_text

    text = unit_text(python="/opt/my env/bin/python", config_dir="/c/xlii", path_env="/a:/b%c")
    lines = text.splitlines()
    for want in (
        'ExecStart="/opt/my env/bin/python" -m xlii job runner',
        'Environment="XLII_CONFIG_DIR=/c/xlii"',
        'Environment="PATH=/a:/b%%c"',          # a lone % is a systemd specifier
        "Restart=always",
        "RestartSec=10",
        "KillMode=mixed",                       # SIGTERM to the runner only; it stops its steps
        f"TimeoutStopSec={int(R.DEFAULT_GRACE_S) + 30}",
        "WantedBy=default.target",
    ):
        assert want in lines, want


def test_install_writes_the_unit_and_enables_it_through_the_run_function(xdg):
    """source: spec proposals/durable-jobs.md J2"""
    from xlii import runner_service as S

    spy = _Spy()
    res = S.install(platform="linux", run=spy, which=_which)
    unit = xdg / "systemd" / "user" / "xlii-runner.service"
    assert res.rc == 0 and unit.is_file()
    assert unit.read_text() == S.unit_text(python=sys.executable, config_dir=os.environ["XLII_CONFIG_DIR"],
                                           path_env="/opt/tools/bin:/usr/bin:/bin")
    assert spy.calls == [_PROBE, ["systemctl", "--user", "daemon-reload"],
                         ["systemctl", "--user", "enable", "--now", "xlii-runner.service"]]
    said = "\n".join(res.lines)
    assert "loginctl enable-linger owner" in said             # printed, never run
    assert not any("loginctl" in c[0] for c in spy.calls)
    # Again, unchanged: the same two calls, the file as it was.
    again = S.install(platform="linux", run=spy, which=_which)
    assert again.rc == 0 and any(ln.startswith("unchanged") for ln in again.lines)


def test_install_refuses_to_overwrite_an_edited_unit_without_force(xdg):
    """source: spec proposals/durable-jobs.md J2"""
    from xlii import runner_service as S

    S.install(platform="linux", run=_Spy(), which=_which)
    unit = xdg / "systemd" / "user" / "xlii-runner.service"
    edited = unit.read_text().replace("RestartSec=10", "RestartSec=30")
    unit.write_text(edited)
    spy = _Spy()
    res = S.install(platform="linux", run=spy, which=_which)
    assert res.rc == 1 and unit.read_text() == edited and spy.calls == [_PROBE]
    said = "\n".join(res.lines)
    assert "--force" in said and "-RestartSec=30" in said and "+RestartSec=10" in said
    spy = _Spy()
    forced = S.install(force=True, platform="linux", run=spy, which=_which)
    assert forced.rc == 0 and "RestartSec=10" in unit.read_text()
    # the running runner picks up the rewritten unit
    assert spy.calls[-1] == ["systemctl", "--user", "try-restart", "xlii-runner.service"]


def test_uninstall_disables_removes_and_reloads(xdg):
    """source: spec proposals/durable-jobs.md J2"""
    from xlii import runner_service as S

    S.install(platform="linux", run=_Spy(), which=_which)
    unit = xdg / "systemd" / "user" / "xlii-runner.service"
    spy = _Spy()
    res = S.uninstall(platform="linux", run=spy, which=_which)
    assert res.rc == 0 and not unit.exists()
    assert spy.calls == [["systemctl", "--user", "disable", "--now", "xlii-runner.service"],
                         ["systemctl", "--user", "daemon-reload"]]
    assert spy.timeouts[0] == S.STOP_WAIT_S == R.DEFAULT_GRACE_S + S.STOP_SLACK_S + 10
    spy2 = _Spy()
    gone = S.uninstall(platform="linux", run=spy2, which=_which)
    assert gone.rc == 0 and "not installed" in gone.lines[0] and spy2.calls == []


def test_status_reads_installed_active_linger_and_the_last_pass(xdg, tmp_path):
    """source: spec proposals/durable-jobs.md J2"""
    from xlii import runner_service as S

    spy = _Spy(stdout="active\n")
    res = S.status(platform="linux", run=spy, which=_which)
    assert res.lines[0].startswith("installed: no") and "last pass: none recorded" in res.lines
    S.install(platform="linux", run=_Spy(), which=_which)
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1"\n')
    JR.run_pass(runner="runner")
    spy = _Spy(stdout="active\n")
    res = S.status(platform="linux", run=spy, which=_which)
    assert res.rc == 0
    assert res.lines[0].startswith("installed: yes") and "differs" not in res.lines[0]
    assert "active: active" in res.lines
    assert spy.calls == [["systemctl", "--user", "is-active", "xlii-runner.service"],
                         ["loginctl", "show-user", "owner", "--property=Linger", "--value"]]
    assert any(ln.startswith("last pass: ") and f"{rec['id']} done" in ln and "by runner" in ln
               for ln in res.lines)


def test_the_launchd_agent_keeps_the_runner_alive(tmp_path, monkeypatch, cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    import plistlib

    from xlii import runner_service as S

    body = plistlib.loads(S.plist_text(python="/py", config_dir="/c", path_env="/usr/bin").encode())
    assert body["Label"] == "work.xlii.runner"
    assert body["ProgramArguments"] == ["/py", "-m", "xlii", "job", "runner"]
    assert body["KeepAlive"] is True and body["RunAtLoad"] is True
    assert body["EnvironmentVariables"] == {"XLII_CONFIG_DIR": "/c", "PATH": "/usr/bin"}

    monkeypatch.setenv("HOME", str(tmp_path / "mac"))
    spy = _Spy()
    res = S.install(platform="darwin", run=spy, which=_which)
    plist = tmp_path / "mac" / "Library" / "LaunchAgents" / "work.xlii.runner.plist"
    assert res.rc == 0 and plist.is_file()
    dom = f"gui/{os.getuid()}"
    assert spy.calls == [["launchctl", "bootout", f"{dom}/work.xlii.runner"],
                         ["launchctl", "bootstrap", dom, str(plist)]]
    spy = _Spy()
    assert S.uninstall(platform="darwin", run=spy, which=_which).rc == 0
    assert spy.calls == [["launchctl", "bootout", f"{dom}/work.xlii.runner"]] and not plist.exists()


def test_other_platforms_are_refused_by_name(cfg_dir):
    """source: spec proposals/durable-jobs.md J2"""
    from xlii import runner_service as S

    spy = _Spy()
    for fn in (S.install, S.uninstall):
        res = fn(platform="win32", run=spy, which=_which)
        assert res.rc == 1 and "win32" in res.lines[0]
    assert spy.calls == []


def test_kill_never_touches_the_runner_unit(monkeypatch):
    """source: invariant /kill masks the daemon's unit only; the runner's unit is not one of its names"""
    from xlii import daemon_kill
    from xlii.runner_service import UNIT_NAME

    assert UNIT_NAME not in daemon_kill.UNIT_CANDIDATES
    monkeypatch.delenv("XLII_TEST_HOME", raising=False)
    monkeypatch.setattr(daemon_kill, "_systemd_available", lambda: True)
    spy = _Spy(stdout="Loaded: loaded")
    assert daemon_kill.disable_systemd_restart(run=spy).startswith("masked user unit xlii-daemon.service")
    assert spy.calls and not any(UNIT_NAME in " ".join(c) for c in spy.calls)


def test_the_cli_routes_runner_and_its_verbs():
    """source: shape"""
    from xlii.cli import build_parser
    from xlii.cmds import jobs as C

    p = build_parser()
    a = p.parse_args(["job", "runner"])
    assert a.func is C.cmd_job_runner and a.every == 60.0 and a.grace == R.DEFAULT_GRACE_S
    assert p.parse_args(["job", "runner", "install", "--user", "--force"]).func is C.cmd_job_runner_install
    assert p.parse_args(["job", "runner", "uninstall"]).func is C.cmd_job_runner_uninstall
    assert p.parse_args(["job", "runner", "status"]).func is C.cmd_job_runner_status


def test_state_file_is_json_next_to_the_records(tmp_path, cfg_dir):
    """source: shape"""
    _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1"\n')
    JR.run_pass(runner="runner")
    data = json.loads((R.runs_root() / ".runner.json").read_text())
    assert set(data) >= {"last_pass_at", "runner", "pid", "ran", "woke", "reaped"}
    assert [r.get("id") for r in R.list_records()] == [data["ran"][0]["id"]]


# --------------------------------------------------------------------------- #
#  The review fold (2026-10-13)
# --------------------------------------------------------------------------- #

def test_a_stop_is_bounded_by_the_grace_for_a_split_and_starts_no_queued_branch(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review M1)"""
    names = [f"b{i}" for i in range(12)]
    toml = 'name = "job"\n[[step]]\nid = "fan"\nsplit = ' + json.dumps(names) + '\njoin = "j"\n'
    for n in names:
        toml += f'[[step]]\nid = "{n}"\nrun = "echo start-{n} >> log; sleep 8; echo end-{n} >> log"\n'
    toml += '[[step]]\nid = "j"\nrun = "cat > /dev/null"\n'
    rec = _post(tmp_path, toml)
    flag = JR.StopFlag()
    t = threading.Thread(target=lambda: R.due_pass(stop=flag, grace_s=0.3))
    t.start()
    assert _wait_for(lambda: len(_log(rec)) >= 4)       # the first wave (4 workers) is running
    t0 = time.monotonic()
    flag.set()
    t.join(timeout=30)
    took = time.monotonic() - t0
    assert not t.is_alive() and took < 5, took           # not 8 s per wave
    log = _log(rec)
    assert len(log) == 4 and not any(x.startswith("end-") for x in log)   # no queued branch started
    after = R.load(rec["id"])
    assert after["state"] == R.QUEUED and after["run"]["cursor"] == 0 and after["lease"] is None


def test_a_step_that_double_forks_out_of_its_group_is_swept_by_the_runner(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review M3)
    The runner is a child subreaper, so the orphan is its child; a stop sweeps it."""
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nid = "a"\nrun = "sh ./step.sh"\n')
    root = Path(rec["project_root"])
    (root / "step.sh").write_text(f"""trap '' TERM
{sys.executable} -c 'import os, sys, time
if os.fork(): sys.exit(0)
os.setsid()
open("gc", "w").write(str(os.getpid()))
time.sleep(60)
' </dev/null >/dev/null 2>&1
while true; do sleep 0.1; done
""")
    proc = _runner(tmp_path, cfg_dir, "--grace", "0.3")
    try:
        assert _wait_for(lambda: (root / "gc").exists() and (root / "gc").read_text().strip()), \
            (tmp_path / "runner.log").read_text()
        gc = int((root / "gc").read_text())

        def ppid() -> int:
            try:
                return int(Path(f"/proc/{gc}/stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                return -1

        assert _wait_for(lambda: ppid() == proc.pid), ppid()   # reparented to the runner, not to init
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=20) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    alive = Path(f"/proc/{gc}").exists()
    if alive:
        os.kill(gc, signal.SIGKILL)
    assert not alive
    assert _state(rec["id"]) == R.QUEUED


def test_a_step_that_finishes_cleanly_after_the_kill_keeps_its_result(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review L1)
    The step's own process traps SIGTERM and exits 0 (``exec``: no wrapper shell
    to die of the signal first)."""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "pay"
once = true
run = "exec sh ./s.sh"
[[step]]
id = "b"
run = "echo b >> log"
""")
    (Path(rec["project_root"]) / "s.sh").write_text(
        "trap 'echo paid >> log; exit 0' TERM\necho start >> log\nwhile true; do sleep 0.1; done\n")
    flag = JR.StopFlag()
    t = threading.Thread(target=lambda: R.due_pass(stop=flag, grace_s=0.2))
    t.start()
    assert _wait_for(lambda: "start" in _log(rec))
    flag.set()
    t.join(timeout=20)
    after = R.load(rec["id"])
    assert after["state"] == R.QUEUED and after["run"]["cursor"] == 1
    assert [r["state"] for r in R.run_due()] == [R.DONE]
    assert _log(rec) == ["start", "paid", "b"]           # the once step did not fail, nor run twice


def test_every_runner_writes_the_jobs_own_log_once(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review L2)"""
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1"\n')
    JR.run_pass(runner="face")
    text = R.log_path(rec["id"]).read_text()
    assert f"{rec['id']} done" in text
    # spawn_runner's stderr already is that file: the line is not written twice
    rec2 = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1"\n')
    log = R.log_path(rec2["id"])
    with open(log, "ab") as fh:
        subprocess.run([sys.executable, "-m", "xlii", "job", "run-due", "--id", rec2["id"]],
                       env=_child_env(cfg_dir, tmp_path), stdout=fh, stderr=subprocess.STDOUT,
                       cwd=str(tmp_path), timeout=60)
    assert log.read_text().count(f"{rec2['id']} done") == 1


def test_the_house_going_dark_mid_pass_stops_the_next_claim(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/durable-jobs.md J2 (review L3)"""
    # Either job, run first, pulls the handbrake; the other must not be claimed.
    # The step drops a flag the meter reads: a step writing the config dir
    # itself now waits on the owner (security-audit-2026-11 S1).
    monkeypatch.setattr(JR, "_dark", lambda: any(tmp_path.rglob("dark.flag")))
    toml = 'name = "job"\n[[step]]\nrun = "touch dark.flag"\n'
    ids = {_post(tmp_path, toml)["id"], _post(tmp_path, toml)["id"]}
    rep = JR.run_pass(runner="runner")
    assert len(rep.ran) == 1 and rep.ran[0]["state"] == R.DONE
    (left,) = ids - {rep.ran[0]["id"]}
    assert _state(left) == R.QUEUED


def test_the_unit_refuses_line_breaks_and_escapes_dollars(xdg):
    """source: spec proposals/durable-jobs.md J2 (review L4)"""
    from xlii import runner_service as S

    text = S.unit_text(python="/opt/$X/bin/python", config_dir="/c/$HOME", path_env="/bin")
    assert 'ExecStart="/opt/$$X/bin/python" -m xlii job runner' in text.splitlines()
    for bad in ("python", "config_dir", "path_env"):
        kw = dict(python="/py", config_dir="/c", path_env="/bin")
        kw[bad] = "/x\nExecStartPre=/bin/touch /tmp/PWNED"
        with pytest.raises(ValueError):
            S.unit_text(**kw)
        with pytest.raises(ValueError):
            S.plist_text(**kw)
    os.environ["PATH"] = "/bin\nExecStartPre=/bin/true"
    spy = _Spy()
    res = S.install(platform="linux", run=spy, which=_which)
    assert res.rc == 1 and "line break" in res.lines[0] and spy.calls == [_PROBE]
    assert not (xdg / "systemd" / "user" / "xlii-runner.service").exists()


def test_a_relative_config_dir_is_pinned_absolute(tmp_path, monkeypatch):
    """source: spec proposals/durable-jobs.md J2 (review L5)"""
    from xlii import runner_service as S

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XLII_CONFIG_DIR", "rel/cfg")
    assert S._config_dir() == str(tmp_path / "rel" / "cfg")


def test_install_writes_nothing_without_a_user_manager_and_rolls_back_a_failed_enable(xdg):
    """source: spec proposals/durable-jobs.md J2 (review L8)"""
    from xlii import runner_service as S

    unit = xdg / "systemd" / "user" / "xlii-runner.service"
    spy = _Spy(fail=("show-environment",))
    res = S.install(platform="linux", run=spy, which=_which)
    assert res.rc == 1 and "nothing written" in res.lines[0] and spy.calls == [_PROBE]
    assert not unit.exists()
    spy = _Spy(fail=("enable",))
    res = S.install(platform="linux", run=spy, which=_which)
    assert res.rc == 1 and not unit.exists()
    assert spy.calls[-1] == ["systemctl", "--user", "daemon-reload"]


def test_status_tells_a_moved_path_from_an_edit(xdg):
    """source: spec proposals/durable-jobs.md J2 (review L9)"""
    from xlii import runner_service as S

    S.install(platform="linux", run=_Spy(), which=_which)
    os.environ["PATH"] = "/somewhere/else:/usr/bin"
    line = S.status(platform="linux", run=_Spy(), which=_which).lines[0]
    assert "PATH changed since install" in line and "--force" in line
    unit = xdg / "systemd" / "user" / "xlii-runner.service"
    unit.write_text(unit.read_text().replace("RestartSec=10", "RestartSec=30"))
    line = S.status(platform="linux", run=_Spy(), which=_which).lines[0]
    assert "differs from what install would write" in line


def test_the_launchd_install_makes_its_log_folder(tmp_path, monkeypatch, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review L9)"""
    from xlii import runner_service as S

    monkeypatch.setenv("HOME", str(tmp_path / "mac"))
    assert not R.runs_root().exists()
    assert S.install(platform="darwin", run=_Spy(), which=_which).rc == 0
    assert R.runs_root().is_dir()


def test_the_runner_log_keeps_its_last_megabyte(cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review L9)"""
    R.runs_root().mkdir(parents=True)
    log = R.runs_root() / JR.LOG_FILE
    log.write_bytes(b"old line\n" * 200 + b"new line\n" * 20)
    assert JR.trim_log(keep=100) is True
    assert log.read_bytes() == b"new line\n" * 11 and JR.trim_log(keep=100) is False


def test_a_malformed_record_is_reported_once_per_process(cfg_dir, capsys, monkeypatch):
    """source: spec proposals/durable-jobs.md J2 (review L9)"""
    monkeypatch.setattr(R, "_WARNED_MALFORMED", set())
    R.runs_root().mkdir(parents=True)
    (R.runs_root() / "d-000000000001.json").write_text("{}")
    for _ in range(3):
        assert R.list_records() == []
    assert capsys.readouterr().err.count("malformed durable job record") == 1


def test_a_runner_killed_mid_step_is_reaped_and_a_new_runner_finishes_the_job(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J2 (review L10)"""
    rec = _post(tmp_path, _LONG)
    jid = rec["id"]
    pgid_file = Path(rec["project_root"]) / "pgid"
    first = _runner(tmp_path, cfg_dir)
    try:
        assert _wait_for(lambda: pgid_file.exists() and pgid_file.read_text().strip()), \
            (tmp_path / "runner.log").read_text()
        pgid = int(pgid_file.read_text())
        assert _state(jid) == R.RUNNING
    finally:
        first.kill()
        first.wait(timeout=10)
    assert _state(jid) == R.RUNNING                      # nobody requeued it: the runner died
    second = _runner(tmp_path, cfg_dir, "--every", "0.5", log="second.log")
    try:
        assert _wait_for(lambda: _state(jid) == R.DONE), (tmp_path / "second.log").read_text()
    finally:
        second.send_signal(signal.SIGTERM)
        assert second.wait(timeout=15) == 0
    assert _gone(pgid)     # the step's shell died with the runner; the next runner stopped the rest of its group
    done = R.load(jid)
    notes = [h["note"] for h in done["history"] if h["event"] == "requeued"]
    assert notes == ["lease expired; requeued at a"]
    assert _log(rec) == ["a", "a", "b"] and done["attempts"] == 2


# --------------------------------------------------------------------------- #
#  a runner that outlived an update runs no job
# --------------------------------------------------------------------------- #

def test_a_file_changed_after_the_process_started_is_stale_code(tmp_path):
    """source: live 2026-10-18 — a job runner service up since 10-14 claimed the owner's film job, read its owner step with the code it had loaded ("durable jobs run shell and split steps for now (J0)") and failed it"""
    pkg = tmp_path / "xlii"
    (pkg / "sub").mkdir(parents=True)
    old, new = pkg / "a.py", pkg / "sub" / "b.py"
    old.write_text("x = 1\n")
    new.write_text("y = 2\n")
    started = time.time()
    os.utime(old, (started - 3600, started - 3600))
    os.utime(new, (started - 3600, started - 3600))
    assert JR.stale_code(pkg, started_at=started) == ""
    os.utime(new, (started + 30, started + 30))
    assert JR.stale_code(pkg, started_at=started) == "xlii/sub/b.py"


def test_a_stale_process_claims_no_job_and_the_service_runner_exits(tmp_path, cfg_dir, monkeypatch):
    """source: invariant a process running code older than the code on disk never claims a durable job; the service's runner exits so Restart=always starts it on the new code, the face's and daemon's runners say so once and skip"""
    rec = _post(tmp_path, 'name = "job"\n[[step]]\nrun = "echo 1 >> log"\n')
    monkeypatch.setattr(JR, "stale_code", lambda *a, **k: "xlii/job_runs.py")
    rep = JR.run_pass(runner="face")
    assert rep.skipped == JR.SKIP_STALE and not rep.ran
    assert R.load(rec["id"])["state"] == R.QUEUED and _log(rec) == []
    lines: list[str] = []
    assert JR.run_forever(JR.StopFlag(), every_s=0.1, load_cfg=lambda: None, log=lines.append) == 0
    assert any("xlii changed on disk since this runner started (xlii/job_runs.py)" in ln for ln in lines)
    assert R.load(rec["id"])["state"] == R.QUEUED
    said: list[str] = []
    bg = JR.BackgroundRunner("face", every_s=0.0, log=said.append)
    for _ in range(2):
        bg._run(None)
    assert len(said) == 1 and "started before xlii changed on disk" in said[0]
