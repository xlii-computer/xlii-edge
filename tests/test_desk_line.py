"""Tests for scripts/desk_line.py — the desk-wide FIFO heavy-job lock (speak-easy #37)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "desk_line.py"
PY = sys.executable


def _env(lock_dir: Path, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env["DESK_LINE_DIR"] = str(lock_dir)
    # Strip any outer DESK_LINE_HELD so tests exercise fresh locking even when
    # pytest itself runs inside scripts/pr_gate.sh.
    env.pop("DESK_LINE_HELD", None)
    env.update(extra)
    return env


def _status_json(lock_dir: Path) -> dict:
    out = subprocess.check_output(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "status", "--json"],
        env=_env(lock_dir),
        text=True,
        timeout=10,
    )
    return json.loads(out)


def _text(path: Path) -> str:
    """What a file a test's own job wrote under tmp_path holds now ('' until it is there)."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _wait_until(predicate, *, timeout: float = 10.0, step: float = 0.03) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(step)
    raise AssertionError("timed out waiting for condition")


def _spawn_holder(lock_dir: Path, label: str, ready_file: Path, release_file: Path) -> subprocess.Popen:
    code = (
        "import pathlib, time; "
        f"pathlib.Path({str(ready_file)!r}).write_text('ready'); "
        f"r = pathlib.Path({str(release_file)!r}); "
        "deadline = time.monotonic() + 30; "
        "\nwhile not r.exists() and time.monotonic() < deadline: time.sleep(0.02)\n"
    )
    return subprocess.Popen(
        [PY, str(SCRIPT), "--dir", str(lock_dir), label, "--", PY, "-c", code],
        env=_env(lock_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_desk_line_runs_command_and_preserves_exit_code(tmp_path):
    """source: spec speak-easy #37 (one command wraps a heavy job, runs it, and exits with its code)"""
    lock_dir = tmp_path / "line"
    ok = subprocess.run(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "job-ok", "--", PY, "-c", "print('hello-line')"],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert ok.returncode == 0
    assert ok.stdout.strip() == "hello-line"
    assert _status_json(lock_dir)["held"] is False

    bad = subprocess.run(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "job-fail", "--", PY, "-c", "import sys; sys.exit(7)"],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert bad.returncode == 7
    assert _status_json(lock_dir)["held"] is False

    missing = subprocess.run(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "job-missing", "--", "/no/such/desk-line-binary"],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert missing.returncode == 127
    assert _status_json(lock_dir)["held"] is False


def test_desk_line_enforces_strict_fifo_arrival_order(tmp_path):
    """source: spec speak-easy #37 (first come first served: a line they can form and its not cut throat)"""
    lock_dir = tmp_path / "line"
    log_file = tmp_path / "events.log"
    ready_a = tmp_path / "ready_a"
    release_a = tmp_path / "release_a"

    holder = _spawn_holder(lock_dir, "job-A", ready_a, release_a)
    waiters: list[subprocess.Popen] = []
    try:
        _wait_until(ready_a.exists)

        for name in ("job-B", "job-C", "job-D"):
            code = (
                "import pathlib, time; "
                f"p = pathlib.Path({str(log_file)!r}); "
                f"f = p.open('a'); f.write('start:{name}\\n'); f.flush(); "
                "time.sleep(0.05); "
                f"f.write('end:{name}\\n'); f.close()"
            )
            proc = subprocess.Popen(
                [PY, str(SCRIPT), "--dir", str(lock_dir), name, "--", PY, "-c", code],
                env=_env(lock_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            waiters.append(proc)
            # Wait until this waiter's ticket is registered before launching the next
            # so arrival order is strictly deterministic.
            _wait_until(lambda n=name: any(w["label"] == n for w in _status_json(lock_dir)["waiting"]))

        snap = _status_json(lock_dir)
        assert snap["held"] is True
        assert snap["holder"]["label"] == "job-A"
        assert [w["label"] for w in snap["waiting"]] == ["job-B", "job-C", "job-D"]

        release_a.write_text("go")
        assert holder.wait(timeout=10) == 0
        for proc in waiters:
            assert proc.wait(timeout=15) == 0

        lines = log_file.read_text(encoding="utf-8").splitlines()
        assert lines == [
            "start:job-B",
            "end:job-B",
            "start:job-C",
            "end:job-C",
            "start:job-D",
            "end:job-D",
        ]
        assert _status_json(lock_dir)["held"] is False
        assert _status_json(lock_dir)["waiting"] == []
    finally:
        release_a.write_text("go")
        for p in [holder, *waiters]:
            if p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_reports_live_wait_status_and_holder_info(tmp_path):
    """source: spec speak-easy #37 (while waiting it says who holds the line, and status shows holder and queue in order)"""
    lock_dir = tmp_path / "line"
    ready_a = tmp_path / "ready_a"
    release_a = tmp_path / "release_a"

    holder = _spawn_holder(lock_dir, "pr-gate:address-search", ready_a, release_a)
    waiter_b = None
    waiter_c = None
    try:
        _wait_until(ready_a.exists)

        # Each waiter's stderr goes to a file, so it can be read while the wait lasts.
        b_said = tmp_path / "b.stderr"
        c_said = tmp_path / "c.stderr"
        with b_said.open("w") as b_err_file:
            waiter_b = subprocess.Popen(
                [PY, str(SCRIPT), "--dir", str(lock_dir), "pr-gate:brain-posture", "--", PY, "-c", "print('b-ran')"],
                env=_env(lock_dir),
                stdout=subprocess.PIPE,
                stderr=b_err_file,
                text=True,
            )
        _wait_until(lambda: len(_status_json(lock_dir)["waiting"]) == 1)

        with c_said.open("w") as c_err_file:
            waiter_c = subprocess.Popen(
                [PY, str(SCRIPT), "--dir", str(lock_dir), "mojo-build", "--", PY, "-c", "print('c-ran')"],
                env=_env(lock_dir),
                stdout=subprocess.PIPE,
                stderr=c_err_file,
                text=True,
            )
        _wait_until(lambda: len(_status_json(lock_dir)["waiting"]) == 2)

        text_status = subprocess.check_output(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "status"],
            env=_env(lock_dir),
            text=True,
            timeout=10,
        )
        assert "held by pr-gate:address-search" in text_status
        assert "1. pr-gate:brain-posture" in text_status
        assert "2. mojo-build" in text_status

        # Said while the wait lasts: both lines are read before the holder lets go.
        _wait_until(lambda: "waiting (#1 in line" in _text(b_said))
        _wait_until(lambda: "waiting (#2 in line, behind pr-gate:brain-posture)" in _text(c_said))
        assert "pr-gate:address-search" in _text(b_said)

        release_a.write_text("go")
        assert holder.wait(timeout=10) == 0
        b_out, _ = waiter_b.communicate(timeout=10)
        c_out, _ = waiter_c.communicate(timeout=10)
        assert waiter_b.returncode == 0 and b_out.strip() == "b-ran"
        assert waiter_c.returncode == 0 and c_out.strip() == "c-ran"
        assert "acquired (pr-gate:brain-posture)" in _text(b_said)
    finally:
        release_a.write_text("go")
        for p in (holder, waiter_b, waiter_c):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_recovers_automatically_after_sigkill_of_holder(tmp_path):
    """source: invariant kernel-held flock drops immediately when the holder is SIGKILL'd, leaving no stale lock"""
    lock_dir = tmp_path / "line"
    ready_a = tmp_path / "ready_a"
    release_a = tmp_path / "release_a"

    holder = _spawn_holder(lock_dir, "doomed-holder", ready_a, release_a)
    waiter = None
    try:
        _wait_until(ready_a.exists)

        waiter = subprocess.Popen(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "survivor", "--", PY, "-c", "print('acquired-after-kill')"],
            env=_env(lock_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_until(lambda: len(_status_json(lock_dir)["waiting"]) == 1)

        # SIGKILL the holder process directly: no Python finally block can run.
        holder.kill()
        holder.wait(timeout=10)

        out, _err = waiter.communicate(timeout=10)
        assert waiter.returncode == 0
        assert out.strip() == "acquired-after-kill"

        # Leave a stale holder.json behind without a live flock — status must still say idle.
        (lock_dir / "holder.json").write_text(json.dumps({"label": "ghost", "pid": 999999}), encoding="utf-8")
        snap = _status_json(lock_dir)
        assert snap["held"] is False
        assert snap["holder"] is None
    finally:
        release_a.write_text("go")
        for p in (holder, waiter):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_skips_and_prunes_dead_waiter_ticket(tmp_path):
    """source: spec speak-easy #37 (a dead waiter's ticket is skipped and removed)"""
    lock_dir = tmp_path / "line"
    ready_a = tmp_path / "ready_a"
    release_a = tmp_path / "release_a"

    holder = _spawn_holder(lock_dir, "job-A", ready_a, release_a)
    waiter_b = None
    waiter_c = None
    try:
        _wait_until(ready_a.exists)

        waiter_b = subprocess.Popen(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "dead-waiter-B", "--", PY, "-c", "print('b')"],
            env=_env(lock_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_until(lambda: [w["label"] for w in _status_json(lock_dir)["waiting"]] == ["dead-waiter-B"])

        waiter_c = subprocess.Popen(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "live-waiter-C", "--", PY, "-c", "print('c-went')"],
            env=_env(lock_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_until(lambda: [w["label"] for w in _status_json(lock_dir)["waiting"]] == ["dead-waiter-B", "live-waiter-C"])

        # Hard-kill waiter B while it is #1 in line.
        waiter_b.kill()
        waiter_b.wait(timeout=10)

        # Status and waiter C immediately prune dead B and promote C to #1.
        _wait_until(lambda: [w["label"] for w in _status_json(lock_dir)["waiting"]] == ["live-waiter-C"])

        release_a.write_text("go")
        assert holder.wait(timeout=10) == 0
        c_out, _c_err = waiter_c.communicate(timeout=10)
        assert waiter_c.returncode == 0
        assert c_out.strip() == "c-went"
        assert list((lock_dir / "tickets").glob("*.json")) == []
    finally:
        release_a.write_text("go")
        for p in (holder, waiter_b, waiter_c):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_reentrant_call_does_not_deadlock(tmp_path):
    """source: spec speak-easy #37 (pr_gate.sh knows when it is already inside the line)"""
    lock_dir = tmp_path / "line-a"
    other_dir = tmp_path / "line-b"

    same = subprocess.run(
        [
            PY, str(SCRIPT), "--dir", str(lock_dir), "outer", "--",
            PY, str(SCRIPT), "--dir", str(lock_dir), "inner", "--",
            PY, "-c", "print('reentrant-ok')",
        ],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert same.returncode == 0
    assert same.stdout.strip() == "reentrant-ok"

    # A different lock directory must NOT be treated as re-entrant.
    ready_b = tmp_path / "ready_b"
    release_b = tmp_path / "release_b"
    holder_b = _spawn_holder(other_dir, "holder-b", ready_b, release_b)
    nested = None
    try:
        _wait_until(ready_b.exists)
        nested = subprocess.Popen(
            [
                PY, str(SCRIPT), "--dir", str(lock_dir), "outer-a", "--",
                PY, str(SCRIPT), "--dir", str(other_dir), "inner-b", "--",
                PY, "-c", "print('other-dir-acquired')",
            ],
            env=_env(lock_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_until(lambda: [w["label"] for w in _status_json(other_dir)["waiting"]] == ["inner-b"])
        release_b.write_text("go")
        assert holder_b.wait(timeout=10) == 0
        out, _err = nested.communicate(timeout=10)
        assert nested.returncode == 0
        assert out.strip() == "other-dir-acquired"
    finally:
        release_b.write_text("go")
        for p in (holder_b, nested):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_child_background_daemon_does_not_hold_lock(tmp_path):
    """source: invariant spawned background processes like GradleDaemon never inherit the lock fd"""
    lock_dir = tmp_path / "line"
    pid_file = tmp_path / "daemon.pid"

    spawner = (
        "import pathlib, subprocess, sys; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], "
        "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid))"
    )
    daemon_pid: int | None = None
    try:
        res = subprocess.run(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "gradle-sim", "--", PY, "-c", spawner],
            env=_env(lock_dir),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode == 0
        daemon_pid = int(pid_file.read_text(encoding="utf-8").strip())
        # Confirm the background daemon is still alive, yet the line is already free.
        os.kill(daemon_pid, 0)
        assert _status_json(lock_dir)["held"] is False

        # The line being free does not show it: a wrapper that ends by itself unlocks
        # for every holder of the descriptor, so a leaked lock stays held only when
        # the wrapper is killed. What shows it is the wrapped command's own
        # descriptors: none is one of the line's lock files, so nothing it starts
        # can be handed one.
        probe = (
            "import os\n"
            f"line = {str(lock_dir)!r}\n"
            "locks = set()\n"
            "for name in ('run.lock', 'queue.lock'):\n"
            "    st = os.stat(os.path.join(line, name))\n"
            "    locks.add((st.st_dev, st.st_ino))\n"
            "held = []\n"
            "for fd in range(3, 256):\n"
            "    try:\n"
            "        st = os.fstat(fd)\n"
            "    except OSError:\n"
            "        continue\n"
            "    if (st.st_dev, st.st_ino) in locks:\n"
            "        held.append(fd)\n"
            "print('lock descriptors:', held)\n"
        )
        seen = subprocess.run(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "fd-probe", "--", PY, "-c", probe],
            env=_env(lock_dir),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert seen.returncode == 0
        assert seen.stdout.strip() == "lock descriptors: []"
    finally:
        if daemon_pid is not None:
            try:
                os.kill(daemon_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_desk_line_status_fd_streams_live_through_step_capture(tmp_path):
    """source: spec speak-easy #37 (a second gate started while one runs waits and says so, and starts by itself when the first ends)"""
    lock_dir = tmp_path / "line"
    ready_a = tmp_path / "ready_a"
    release_a = tmp_path / "release_a"
    captured_out = tmp_path / "captured.txt"

    holder = _spawn_holder(lock_dir, "pr-gate:first", ready_a, release_a)
    runner = None
    try:
        _wait_until(ready_a.exists)
        # Mirror scripts/pr_gate.sh: capture stdout+stderr into $out while fd 3
        # routes live queue updates straight to the caller's stderr.
        bash_cmd = (
            "exec 3>&2; "
            f'out="$({PY!r} {str(SCRIPT)!r} --dir {str(lock_dir)!r} --status-fd 3 pr-gate:second -- '
            f'{PY!r} -c "print(\'12802 passed\')" 2>&1)"; '
            "exec 3>&-; "
            f'printf "%s\\n" "$out" > {str(captured_out)!r}'
        )
        # The caller's stderr goes to a file, so it can be read while the wait lasts.
        said = tmp_path / "runner.stderr"
        with said.open("w") as err_file:
            runner = subprocess.Popen(
                ["bash", "-c", bash_cmd],
                env=_env(lock_dir),
                stdout=subprocess.PIPE,
                stderr=err_file,
                text=True,
            )
        _wait_until(lambda: [w["label"] for w in _status_json(lock_dir)["waiting"]] == ["pr-gate:second"])
        # Live: the line is there while the first job still holds, not once it is over.
        _wait_until(lambda: "waiting (#1 in line" in _text(said))
        assert "pr-gate:first" in _text(said)
        release_a.write_text("go")
        assert holder.wait(timeout=10) == 0
        runner.communicate(timeout=10)
        assert runner.returncode == 0
        assert "acquired (pr-gate:second)" in _text(said)
        # Captured command output contains ONLY the child's stdout — never desk-line chatter.
        assert captured_out.read_text(encoding="utf-8").strip() == "12802 passed"
    finally:
        release_a.write_text("go")
        for p in (holder, runner):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_waiter_sigterm_cleans_up_ticket(tmp_path):
    """source: invariant terminating a waiting process releases its ticket cleanly without blocking behind it"""
    lock_dir = tmp_path / "line"
    ready_a = tmp_path / "ready_a"
    release_a = tmp_path / "release_a"

    holder = _spawn_holder(lock_dir, "job-A", ready_a, release_a)
    waiter = None
    try:
        _wait_until(ready_a.exists)
        waiter = subprocess.Popen(
            [PY, str(SCRIPT), "--dir", str(lock_dir), "cancelled-waiter", "--", PY, "-c", "print('never')"],
            env=_env(lock_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_until(lambda: [w["label"] for w in _status_json(lock_dir)["waiting"]] == ["cancelled-waiter"])

        waiter.terminate()
        rc = waiter.wait(timeout=10)
        assert rc == 128 + signal.SIGTERM
        # Looked at before status is asked: status removes a dead waiter's ticket itself.
        assert list((lock_dir / "tickets").glob("*.json")) == []
        assert _status_json(lock_dir)["waiting"] == []
    finally:
        release_a.write_text("go")
        for p in (holder, waiter):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_desk_line_keeps_a_hangup_ignored_for_a_job_started_under_nohup(tmp_path):
    """source: invariant a signal the caller ignores (nohup's SIGHUP) stays ignored in the line and in the job it runs"""
    lock_dir = tmp_path / "line"
    started = tmp_path / "started"
    code = (
        "import pathlib, signal, time; "
        "kept = signal.getsignal(signal.SIGHUP) == signal.SIG_IGN; "
        f"pathlib.Path({str(started)!r}).write_text('ignored' if kept else 'not ignored'); "
        "time.sleep(0.5); print('ran-to-the-end')"
    )
    # What nohup does: the hangup is ignored before the command is started.
    job = subprocess.Popen(
        [
            "sh", "-c", 'trap "" HUP; exec "$@"', "sh",
            PY, str(SCRIPT), "--dir", str(lock_dir), "nohup-job", "--", PY, "-c", code,
        ],
        env=_env(lock_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_until(lambda: _text(started) != "")
        job.send_signal(signal.SIGHUP)
        out, _err = job.communicate(timeout=10)
        assert job.returncode == 0
        assert out.strip() == "ran-to-the-end"
        assert _text(started) == "ignored"
        assert _status_json(lock_dir)["held"] is False
    finally:
        if job.poll() is None:
            job.kill()
            job.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux's own")
def test_desk_line_sigkill_on_wrapper_terminates_wrapped_job(tmp_path):
    """source: invariant on Linux, SIGKILL on the desk-line wrapper terminates its wrapped job via PR_SET_PDEATHSIG so it cannot run alongside the next job"""
    lock_dir = tmp_path / "line"
    pid_file = tmp_path / "child.pid"
    code = (
        "import os, pathlib, time; "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); "
        "time.sleep(30)"
    )
    wrapper = subprocess.Popen(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "doomed-wrapper", "--", PY, "-c", code],
        env=_env(lock_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    child_pid: int | None = None
    try:
        _wait_until(lambda: _text(pid_file).strip().isdigit())
        child_pid = int(_text(pid_file).strip())
        os.kill(child_pid, 0)

        wrapper.kill()
        wrapper.wait(timeout=10)

        def _child_gone() -> bool:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                return True
            # Inside a container/PID-namespace without a reaping init, a dead
            # child reparented to PID 1 stays in State: Z (zombie) where
            # kill(pid, 0) still succeeds even though execution has ended.
            try:
                status_text = Path(f"/proc/{child_pid}/status").read_text(encoding="utf-8")
            except OSError:
                return True
            return "State:\tZ" in status_text

        _wait_until(_child_gone, timeout=5.0)
        assert _status_json(lock_dir)["held"] is False
    finally:
        if wrapper.poll() is None:
            wrapper.kill()
            wrapper.wait()
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_desk_line_default_dir_ignores_window_xdg_and_home(tmp_path):
    """source: spec speak-easy #37 (every window of the same OS user shares one line even when XDG_CACHE_HOME or HOME differs)"""
    import importlib.util
    import pwd

    spec = importlib.util.spec_from_file_location("_desk_line_mod", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    expected_home = pwd.getpwuid(os.getuid()).pw_dir
    expected_dir = Path(expected_home) / ".cache" / "xlii-desk-line"

    env = dict(os.environ)
    env.pop("DESK_LINE_DIR", None)
    env["XDG_CACHE_HOME"] = str(tmp_path / "custom-xdg")
    env["HOME"] = str(tmp_path / "custom-home")
    out = subprocess.check_output(
        [PY, "-c", f"import importlib.util; s=importlib.util.spec_from_file_location('m',{str(SCRIPT)!r}); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); print(m.default_lock_dir())"],
        env=env,
        text=True,
        timeout=10,
    ).strip()
    assert Path(out) == expected_dir

    # Explicit DESK_LINE_DIR still overrides the default.
    override = tmp_path / "explicit-line"
    env["DESK_LINE_DIR"] = str(override)
    out_override = subprocess.check_output(
        [PY, "-c", f"import importlib.util; s=importlib.util.spec_from_file_location('m',{str(SCRIPT)!r}); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); print(m.default_lock_dir())"],
        env=env,
        text=True,
        timeout=10,
    ).strip()
    assert Path(out_override) == override


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
def test_desk_line_unwritable_dir_exits_cleanly_without_traceback(tmp_path):
    """source: spec speak-easy #37 (an unwritable lock dir fails with a clear message instead of a Python traceback)"""
    ro_parent = tmp_path / "readonly"
    ro_parent.mkdir()
    ro_parent.chmod(0o500)
    blocked_dir = ro_parent / "xlii-desk-line"
    try:
        run_res = subprocess.run(
            [PY, str(SCRIPT), "--dir", str(blocked_dir), "ro-job", "--", PY, "-c", "print('never')"],
            env=_env(blocked_dir),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert run_res.returncode == 73
        assert "Traceback" not in run_res.stderr
        assert "DESK_LINE_DIR" in run_res.stderr
        assert "never" not in run_res.stdout

        st_res = subprocess.run(
            [PY, str(SCRIPT), "--dir", str(blocked_dir), "status"],
            env=_env(blocked_dir),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert st_res.returncode == 73
        assert "Traceback" not in st_res.stderr
        assert "DESK_LINE_DIR" in st_res.stderr
    finally:
        ro_parent.chmod(0o700)


def test_desk_line_bad_status_fd_and_enoexec_exit_cleanly_without_traceback(tmp_path):
    """source: spec speak-easy #37 (an unopened --status-fd and a script missing #! exit cleanly without a Python traceback)"""
    lock_dir = tmp_path / "line"

    bad_fd = subprocess.run(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "--status-fd", "99", "bad-fd", "--", PY, "-c", "print('never')"],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert bad_fd.returncode == 64
    assert "Traceback" not in bad_fd.stderr
    assert "--status-fd 99" in bad_fd.stderr
    assert "never" not in bad_fd.stdout

    # A number too large to be a descriptor at all is the same usage error.
    huge = "9" * 20
    huge_fd = subprocess.run(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "--status-fd", huge, "huge-fd", "--", PY, "-c", "print('never')"],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert huge_fd.returncode == 64
    assert "Traceback" not in huge_fd.stderr
    assert f"--status-fd {huge}" in huge_fd.stderr
    assert "never" not in huge_fd.stdout

    # Executable file with no #! line -> ENOEXEC (exit 126, no traceback, lock released).
    no_shebang = tmp_path / "no_shebang_cmd"
    no_shebang.write_text("echo hello\n", encoding="utf-8")
    no_shebang.chmod(0o755)
    enoexec = subprocess.run(
        [PY, str(SCRIPT), "--dir", str(lock_dir), "enoexec-job", "--", str(no_shebang)],
        env=_env(lock_dir),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert enoexec.returncode == 126
    assert "Traceback" not in enoexec.stderr
    assert _status_json(lock_dir)["held"] is False
    assert (lock_dir / "README.txt").is_file()


def _load_script(name: str, path: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeSuiteRun:
    returncode = 0
    stdout = "42 passed in 0.1s\n"
    stderr = ""


def test_stamp_version_wraps_suite_with_desk_line(monkeypatch):
    """source: spec speak-easy #37 (other entries to the full suite — stamp_version.py — take the desk line automatically)"""
    sv = _load_script("_sv_line", ROOT / "scripts" / "stamp_version.py")

    seen_sv: list[list[str]] = []

    def _fake_sv_run(cmd, **kw):
        seen_sv.append(list(cmd))
        return _FakeSuiteRun()

    monkeypatch.setattr(sv.subprocess, "run", _fake_sv_run)
    rc, passed = sv.run_suite()
    assert rc == 0 and passed == 42
    assert len(seen_sv) == 1
    assert str(SCRIPT) in seen_sv[0]
    assert "--" in seen_sv[0]
    sep = seen_sv[0].index("--")
    assert seen_sv[0][sep + 1 : sep + 4] == [sys.executable, "-m", "pytest"]


# The export script stays home (scripts/public_allowlist.txt): a public snapshot
# carries this file, the line and the stamp script, but not the export. Its
# other tests skip there the same way (tests/test_export_public.py).
_EXPORT = ROOT / "scripts" / "export_public.py"


@pytest.mark.skipif(not _EXPORT.is_file(), reason="lab-only: the export script is not in a public snapshot")
def test_export_public_wraps_suite_with_desk_line(monkeypatch, tmp_path):
    """source: spec speak-easy #37 (other entries to the full suite — export_public.py --test — take the desk line automatically)"""
    ep = _load_script("_ep_line", _EXPORT)

    seen_ep: list[list[str]] = []

    def _fake_ep_run(cmd, **kw):
        seen_ep.append(list(cmd))
        return _FakeSuiteRun()

    monkeypatch.setattr(ep, "gate_env", lambda dest: {"PATH": os.environ.get("PATH", "")})
    monkeypatch.setattr(ep.subprocess, "run", _fake_ep_run)
    assert ep.run_suite(tmp_path) == 0
    assert len(seen_ep) == 1
    assert str(SCRIPT) in seen_ep[0]
    assert "--" in seen_ep[0]
    sep2 = seen_ep[0].index("--")
    assert seen_ep[0][sep2 + 2 : sep2 + 4] == ["-m", "pytest"]
