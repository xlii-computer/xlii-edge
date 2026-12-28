"""Durable jobs J1 — the bounded retry, driven by an injected clock.

The gate (proposals/durable-jobs.md J1): a step that fails ``quota`` three times
then passes waits three times by ``every``, honours a larger ``Retry-After``,
and finishes; one that never passes fails by name after ``for``; a hard failure
never waits."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import job_runs as R
from xlii import tasks as T

T0 = 1_900_000_000.0   # an injected clock: run_due(now=…) drives every wait


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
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


# A counter file decides each attempt: quota with no wait twice, then quota with
# a Retry-After of an hour (more than every = 20m), then success.
_GATE = """name = "job"
[[step]]
id = "a"
run = "echo a >> log"
[[step]]
id = "b"
run = '''
n=$(cat count 2>/dev/null || echo 0); n=$((n+1)); echo $n > count; echo b$n >> log
if [ $n -le 2 ]; then echo "quota wall hit" >&2; echo "xlii: retry 0 quota"; exit 1; fi
if [ $n -eq 3 ]; then echo "quota wall hit" >&2; echo "xlii: retry 3600 quota"; exit 1; fi
echo b ok
'''
retry = { on = ["quota"], every = "20m", for = "24h" }
[[step]]
id = "c"
run = "echo c >> log"
"""


def test_gate_quota_three_times_then_passes(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J1 (Gate)"""
    rec = _post(tmp_path, _GATE)
    jid = rec["id"]
    seen: list[tuple[float, str, object]] = []

    def tick(t: float) -> None:
        R.run_due(now=t)
        cur = R.load(jid)
        seen.append((t - T0, cur["state"], None if cur["until"] is None else cur["until"] - T0))

    tick(T0)              # a, then b attempt 1: quota, no minimum → every (20m)
    tick(T0 + 600)        # not yet
    tick(T0 + 1200)       # b attempt 2: quota → 20m
    tick(T0 + 2400)       # b attempt 3: quota, Retry-After 3600 > every
    tick(T0 + 3600)       # every alone would have woken it here: still waiting
    tick(T0 + 6000)       # b attempt 4 passes, then c

    assert seen == [
        (0, "waiting", 1200),
        (600, "waiting", 1200),
        (1200, "waiting", 2400),
        (2400, "waiting", 6000),
        (3600, "waiting", 6000),
        (6000, "done", None),
    ]
    done = R.load(jid)
    assert _log(done) == ["a", "b1", "b2", "b3", "b4", "c"]   # b four times, a and c once
    assert done["attempts"] == 4 and done["requeues"] == 0
    waits = [h["note"] for h in done["history"] if h["event"] == "waiting"]
    assert [w.split(":")[0] for w in waits] == ["retry 1", "retry 2", "retry 3"]
    assert all(w.endswith("last error: quota wall hit") for w in waits)
    assert all(h["cursor_id"] == "b" for h in done["history"] if h["event"] in ("waiting", "queued"))
    assert done["retry"] is None   # b got past: its window closed


def test_never_passes_fails_by_name_after_for(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J1 (Gate)"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "audit"
run = 'echo audit >> log; echo "kimi says no" >&2; echo "xlii: retry - quota"; exit 1'
retry = { on = ["quota"], every = "20m", for = "1h" }
""")
    for t in (T0, T0 + 1200, T0 + 2400, T0 + 3600):
        R.run_due(now=t)
    out = R.load(rec["id"])
    assert out["state"] == R.FAILED
    assert out["error"] == "waited 1h on quota; last error: kimi says no"
    assert _log(out) == ["audit"] * 4
    assert out["retry"]["attempts"] == 4
    assert R.run_due(now=T0 + 99_999) == []


def test_a_hard_failure_never_waits(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md J1 (Gate)"""
    _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = "echo x >> log; exit 3"
retry = { on = ["quota", "transient"], every = "20m", for = "24h" }
""")
    (out,) = R.run_due(now=T0)
    assert out["state"] == R.FAILED and out["until"] is None
    assert not any(h["event"] == "waiting" for h in out["history"])


def test_exit_75_waits_as_transient(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md decision 4"""
    _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = '''n=$(cat count 2>/dev/null || echo 0); n=$((n+1)); echo $n > count; [ $n -ge 2 ] || exit 75'''
retry = { on = ["transient"], every = "90s", for = "1h" }
""")
    (out,) = R.run_due(now=T0)
    assert out["state"] == R.WAITING and out["reason"] == "transient" and out["until"] == T0 + 90
    assert R.run_due(now=T0 + 89) == []
    (out,) = R.run_due(now=T0 + 90)
    assert out["state"] == R.DONE


def test_waiting_rows_name_the_time_the_class_and_the_retry(tmp_path, cfg_dir, capsys):
    """source: spec proposals/durable-jobs.md J1"""
    from xlii.addressing import Address
    from xlii.addressing.builtins.jobs import JobsProvider
    from xlii.cmds.jobs import cmd_job_ls

    rec = _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = 'echo "xlii: retry 0 throttled"; exit 1'
retry = { on = ["throttled"], every = "20m", for = "1h" }
""")
    R.run_due(now=T0)
    note = f"waiting until {R._iso(T0 + 1200)} because throttled (retry 1)"
    assert R.waiting_note(R.load(rec["id"])) == note
    assert cmd_job_ls(SimpleNamespace()) == 0
    assert note in capsys.readouterr().out
    prov = JobsProvider()
    (node,) = prov.list(Address.parse("jobs://"))
    assert note in node.name
    assert f"- {note}" in prov.read(Address.parse(f"jobs://{rec['id']}")).decode()


def test_cancel_a_waiting_job(tmp_path, cfg_dir):
    """source: invariant a waiting job cancels at once and never runs again"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = 'echo x >> log; echo "xlii: retry 0 quota"; exit 1'
retry = { on = ["quota"], every = "20m", for = "1h" }
""")
    R.run_due(now=T0)
    assert R.cancel(rec["id"])["state"] == R.CANCELLED
    assert R.run_due(now=T0 + 99_999) == []
    assert _log(rec) == ["x"]


def test_a_split_retries_only_the_failed_branch(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md decision 3 (split items retry one at a time)"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "fan"
split = ["x", "y"]
join = "j"
[[step]]
id = "x"
run = "echo x >> log; echo xout"
[[step]]
id = "y"
run = '''n=$(cat count 2>/dev/null || echo 0); n=$((n+1)); echo $n > count; echo y$n >> log
if [ $n -eq 1 ]; then echo "xlii: retry 0 throttled"; exit 1; fi
echo yout'''
retry = { on = ["throttled"], every = "5m", for = "1h" }
[[step]]
id = "j"
run = "cat > joined"
""")
    (out,) = R.run_due(now=T0)
    assert out["state"] == R.WAITING and out["until"] == T0 + 300
    assert out["run"]["split_done"] == {"fan": ["x"]}
    (out,) = R.run_due(now=T0 + 300)
    assert out["state"] == R.DONE
    assert sorted(_log(out)) == ["x", "y1", "y2"]          # x ran once, y twice
    joined = (Path(rec["project_root"]) / "joined").read_text()
    assert "xout" in joined and "yout" in joined           # the finished branch's carry was kept


def test_a_once_step_that_asks_to_retry_runs_again(tmp_path, cfg_dir):
    """source: invariant a once step that signalled try-later did not spend its once"""
    _post(tmp_path, """name = "job"
[[step]]
id = "send"
run = '''n=$(cat count 2>/dev/null || echo 0); n=$((n+1)); echo $n > count; echo s$n >> log
[ $n -ge 2 ] || { echo "xlii: retry 0 quota"; exit 1; }'''
once = true
retry = { on = ["quota"], every = "1m", for = "1h" }
""")
    R.run_due(now=T0)
    (out,) = R.run_due(now=T0 + 60)
    assert out["state"] == R.DONE and _log(out) == ["s1", "s2"]
    assert "output" in out["run"]["once"]["send"]


# --------------------------------------------------------------------------- #
#  Review fold (2026-10-11)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("secs", ["99999999999", "1" + "0" * 400], ids=["huge", "overflows"])
def test_for_caps_the_wait_a_step_asks_for(tmp_path, cfg_dir, secs):
    """source: spec proposals/durable-jobs.md decision 3 (for caps the total wait)"""
    rec = _post(tmp_path, f"""name = "job"
[[step]]
id = "x"
run = 'echo x >> log; echo "xlii: retry {secs} quota"; exit 1'
retry = {{ on = ["quota"], every = "20m", for = "1h" }}
""")
    (out,) = R.run_due(now=T0)
    assert out["state"] == R.WAITING
    assert out["until"] <= T0 + 3600
    assert R.waiting_note(out)                       # renders without an out-of-range time
    (out,) = R.run_due(now=T0 + 3600)
    assert out["state"] == R.FAILED and out["error"].startswith("waited 1h on quota")
    assert _log(rec) == ["x", "x"]


def test_every_past_the_cap_waits_only_to_the_cap(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md decision 3 (for caps the total wait)"""
    _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = 'echo "xlii: retry 0 quota"; exit 1'
retry = { on = ["quota"], every = "40m", for = "1h" }
""")
    R.run_due(now=T0)
    (out,) = R.run_due(now=T0 + 2400)
    assert out["state"] == R.WAITING and out["until"] == T0 + 3600


def test_iso_never_sees_an_out_of_range_time():
    """source: invariant rendering a stored time never raises"""
    assert R._iso(1e12) and R._iso(float("inf")) and R._iso(-1e20)


def test_leaving_waiting_clears_reason_and_until(tmp_path, cfg_dir):
    """source: invariant only a waiting job carries a reason and an until"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = '''n=$(cat count 2>/dev/null || echo 0); n=$((n+1)); echo $n > count; [ $n -ge 2 ] || exit 75'''
retry = { on = ["transient"], every = "90s", for = "1h" }
""")
    R.run_due(now=T0)
    R.wake_due(T0 + 90)
    woke = R.load(rec["id"])
    assert woke["state"] == R.QUEUED and woke["until"] is None and woke["reason"] is None
    (out,) = R.run_due(now=T0 + 90)
    assert out["state"] == R.DONE and out["until"] is None and out["reason"] is None


def test_the_waiting_row_counts_retries_not_attempts(tmp_path, cfg_dir):
    """source: invariant the waiting row's counter is not the claim count named attempts"""
    rec = _post(tmp_path, """name = "job"
[[step]]
id = "x"
run = 'echo "xlii: retry 0 throttled"; exit 1'
retry = { on = ["throttled"], every = "20m", for = "1h" }
""")
    R.run_due(now=T0)
    assert R.waiting_note(R.load(rec["id"])).endswith("because throttled (retry 1)")


def test_a_finished_branch_is_recorded_before_the_split_ends(tmp_path, cfg_dir):
    """source: spec proposals/durable-jobs.md decision 3 (a finished item is never re-run)"""
    import os
    import signal
    import subprocess
    import sys
    import time

    import xlii

    rec = _post(tmp_path, """name = "job"
[[step]]
id = "fan"
split = ["x", "y"]
join = "j"
[[step]]
id = "x"
run = "echo x >> log; echo xout"
[[step]]
id = "y"
run = "if [ -f s ]; then echo y2 >> log; else touch s; echo y1 >> log; sleep 60; fi"
[[step]]
id = "j"
run = "cat > joined"
""")
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS")}
    env.update(PYTHONPATH=str(Path(xlii.__file__).resolve().parents[1]),
               XLII_CONFIG_DIR=os.environ["XLII_CONFIG_DIR"], HOME=str(home))
    proc = subprocess.Popen([sys.executable, "-m", "xlii", "job", "run-due", "--id", rec["id"]],
                            cwd=str(tmp_path), env=env, start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.monotonic() + 30
        while time.monotonic() < end:
            cur = R.load(rec["id"]) or {}
            if (cur.get("run") or {}).get("split_done", {}).get("fan") == ["x"] and "y1" in _log(rec):
                break
            time.sleep(0.05)
        assert (R.load(rec["id"])["run"]).get("split_done", {}).get("fan") == ["x"]
    finally:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
    (out,) = R.run_due()
    assert out["state"] == R.DONE
    assert sorted(_log(out)) == ["x", "y1", "y2"]          # x never ran twice
    assert "xout" in (Path(rec["project_root"]) / "joined").read_text()
