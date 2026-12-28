"""Tests for owner timers — Phase 1 / C1 (proposals/cron-timers.md, speak-easy #36)."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import cron as C


def _allow_confirm(_prompt: str) -> str:
    return "y"


def _deny_confirm(_prompt: str) -> str:
    return "n"


def _clean_cron(monkeypatch, tmp_path: Path) -> Path:
    from xlii import roster as R

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.delenv("XLII_AGENT", raising=False)
    monkeypatch.delenv("XLII_SEAT", raising=False)
    monkeypatch.delenv("XLII_JOB_ID", raising=False)
    monkeypatch.setattr("xlii.cron._is_dark", lambda: False)
    R.save_roster(R.Roster(seats={
        "courier": R.Seat(name="courier", cap="worker", hire="read", brain="pool"),
        "paperbot": R.Seat(name="paperbot", cap="worker", hire="read", brain="pool"),
    }))
    return cfg_dir


def _stock_durable_task() -> str:
    # morning-brief is a genuine timer-ready durable stock task with zero required params.
    return "morning-brief"


def test_durable_stock_task_validation_and_rejections(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (C1: only stock tasks whose every step is a durable kind)"""
    _clean_cron(monkeypatch, tmp_path)
    durable = C.list_durable_stock_tasks()
    assert len(durable) >= 19
    assert "deploy-status" in durable
    assert "bump-note" not in durable

    now = 1_800_000_000.0
    # Free-text / unknown task refused
    with pytest.raises(C.CronError, match="no stock task|invalid stock task"):
        C.add_timer(
            task="say hello to the desk",
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=now,
            confirm_fn=_allow_confirm,
        )

    # Non-durable stock task (has an agent step) refused
    with pytest.raises(C.CronError, match="non-durable step"):
        C.add_timer(
            task="bump-note",
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=now,
            confirm_fn=_allow_confirm,
        )


def test_schedule_shapes_and_floor(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§2.1, §7.1: three shapes, 15-minute floor)"""
    _clean_cron(monkeypatch, tmp_path)
    now = 1_800_000_000.0  # 2027-01-15T08:00:00Z

    # Below 15m floor refused
    with pytest.raises(C.CronError, match="15-minute floor"):
        C.normalize_schedule({"kind": C.KIND_EVERY, "minutes": 5}, now=now)

    # Naive timestamp refused
    with pytest.raises(C.CronError, match="timezone"):
        C.normalize_schedule({"kind": C.KIND_ONCE, "at": "2027-01-15T09:00:00"}, now=now)

    # Past once_at refused
    with pytest.raises(C.CronError, match="future"):
        C.normalize_schedule({"kind": C.KIND_ONCE, "at": C._iso(now - 60)}, now=now)

    # Valid once_at, every, daily_at
    s_once, d_once = C.normalize_schedule({"kind": C.KIND_ONCE, "at": C._iso(now + 600)}, now=now)
    assert s_once["kind"] == C.KIND_ONCE and d_once == pytest.approx(now + 600)

    s_every, d_every = C.normalize_schedule({"kind": C.KIND_EVERY, "minutes": 15}, now=now)
    assert s_every == {"kind": C.KIND_EVERY, "minutes": 15} and d_every == pytest.approx(now + 900)

    s_daily, d_daily = C.normalize_schedule({"kind": C.KIND_DAILY, "time": "08:30"}, now=now)
    assert s_daily == {"kind": C.KIND_DAILY, "time": "08:30"} and d_daily > now

    with pytest.raises(C.CronError, match="HH:MM"):
        C.normalize_schedule({"kind": C.KIND_DAILY, "time": "25:99"}, now=now)


def test_budget_caps_are_never_empty(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§2.1: owner timers never carry empty caps)"""
    _clean_cron(monkeypatch, tmp_path)
    now = 1_800_000_000.0

    for bad in (
        {},
        {"max_firings": 5, "daily_cap": 1},                                   # missing spend_cap
        {"max_firings": 5, "daily_cap": 1, "spend_cap": 0},                   # zero spend_cap
        {"max_firings": 5, "daily_cap": 0, "spend_cap": 1.0},                 # zero daily_cap
        {"daily_cap": 1, "spend_cap": 1.0},                                   # neither max_firings nor until
        {"until": C._iso(now - 10), "daily_cap": 1, "spend_cap": 1.0},        # past until
    ):
        with pytest.raises(C.CronError):
            C.normalize_budget(bad, now=now)

    ok = C.normalize_budget({"max_firings": 3, "daily_cap": 2, "spend_cap": 1.5}, now=now)
    assert ok == {"max_firings": 3, "until": None, "daily_cap": 2, "spend_cap": 1.5}


def test_cron_add_and_stop_confirm_fails_closed_in_non_owner_contexts(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (review2 2026-12-16: fail-closed confirm on cron add; seat shell blocked)"""
    _clean_cron(monkeypatch, tmp_path)
    from xlii import command_class as CC
    from xlii import jobs, seat_caps

    now = 1_800_000_000.0
    common = dict(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=now,
    )

    # 1. Agent shell env refused even with an allowing confirm_fn
    monkeypatch.setenv("XLII_AGENT", "1")
    with pytest.raises(C.CronError, match="refused"):
        C.add_timer(**common, confirm_fn=_allow_confirm)
    monkeypatch.delenv("XLII_AGENT", raising=False)

    # 2. Seat instrument env refused
    monkeypatch.setenv("XLII_SEAT", "biff")
    with pytest.raises(C.CronError, match="refused"):
        C.add_timer(**common, confirm_fn=_allow_confirm)
    monkeypatch.delenv("XLII_SEAT", raising=False)

    # 3. Durable job step env refused
    monkeypatch.setenv("XLII_JOB_ID", "d-1234567890ab")
    with pytest.raises(C.CronError, match="refused"):
        C.add_timer(**common, confirm_fn=_allow_confirm)
    monkeypatch.delenv("XLII_JOB_ID", raising=False)

    # 4. Headless background confirms refused
    with jobs.headless_confirms():
        with pytest.raises(C.CronError, match="cancelled|refused"):
            C.add_timer(**common)

    # 5. Non-TTY piped stdin refused
    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: False)
    with pytest.raises(C.CronError, match="interactive terminal"):
        C.add_timer(**common)

    # 6. Non-foreground console refused
    bg_console = SimpleNamespace(xlii_foreground=False)
    with pytest.raises(C.CronError, match="foreground"):
        C.add_timer(**common, console=bg_console, confirm_fn=_allow_confirm)

    # 7. User declines ("n") or EOF -> refused
    with pytest.raises(C.CronError, match="cancelled"):
        C.add_timer(**common, confirm_fn=_deny_confirm)

    def _eof(_p: str) -> str:
        raise EOFError

    with pytest.raises(C.CronError, match="cancelled"):
        C.add_timer(**common, confirm_fn=_eof)

    # 8. Command classes & seat_caps shell guard
    assert CC.COMMAND_CLASS["cron add"] == CC.OWNER
    assert CC.COMMAND_CLASS["cron stop"] == CC.OWNER
    assert CC.COMMAND_CLASS["cron list"] == CC.READ
    assert CC.COMMAND_CLASS["cron show"] == CC.READ
    assert seat_caps.command_remote_write_refusal("xlii cron add deploy-status --every 15") is not None
    assert seat_caps.command_remote_write_refusal("xlii cron stop c-0123456789") is not None
    assert seat_caps.command_remote_write_refusal("xlii cron list") is None
    assert seat_caps.command_remote_write_refusal("xlii cron show c-0123456789") is None

    # 9. Genuine owner yes arms the timer; stop is refused in agent env
    rec = C.add_timer(**common, confirm_fn=_allow_confirm)
    assert rec["state"] == C.ARMED
    monkeypatch.setenv("XLII_AGENT", "1")
    with pytest.raises(C.CronError, match="refused"):
        C.stop_timer(rec["id"])
    monkeypatch.delenv("XLII_AGENT", raising=False)
    stopped = C.stop_timer(rec["id"])
    assert stopped["state"] == C.STOPPED and stopped["next_due"] is None


def test_dark_skips_everything_and_never_replays_backlog(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§4, §5: DARK skips all timers and advances with no backlog)"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    once = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 600)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    every = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )

    fired_ids: list[str] = []

    def _fake_fire(rec, _pipe, _cfg, _now, _stop):
        fired_ids.append(rec["id"])
        return {"id": "d-fake00000001", "state": "done", "error": ""}

    # House is DARK when both become due
    monkeypatch.setattr("xlii.cron._is_dark", lambda: True)
    t_dark = t0 + 1000.0
    rep = C.tick(now=t_dark, fire_fn=_fake_fire)
    assert rep.skipped == "dark"
    assert fired_ids == []
    assert set(rep.missed) == {once["id"], every["id"]}

    once_after = C.get_timer(once["id"])
    assert once_after["state"] == C.EXPIRED and once_after["next_due"] is None
    assert "missed while off/DARK" in once_after["last_result"]

    every_after = C.get_timer(every["id"])
    assert every_after["state"] == C.ARMED
    assert "missed while off/DARK" in every_after["last_result"]
    assert C._parse_iso(every_after["next_due"]) > t_dark

    # Returning to LIVE 60 s later replays NOTHING
    monkeypatch.setattr("xlii.cron._is_dark", lambda: False)
    rep_live = C.tick(now=t_dark + 60.0, fire_fn=_fake_fire)
    assert rep_live.fired == [] and fired_ids == []


def test_reboot_missed_once_vs_every_catchup_once(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§5, §7.2: missed once_at marked missed; missed every catches up once)"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    once_late = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    once_ok = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 3600)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    every = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 10, "daily_cap": 10, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )

    fired_ids: list[str] = []

    def _fake_fire(rec, _pipe, _cfg, _now, _stop):
        fired_ids.append(rec["id"])
        return {"id": f"d-fake{len(fired_ids):08d}", "state": "done", "error": ""}

    # Box was off for 1 hour + 10 s: once_late is past MISSED_ONCE_GRACE_S,
    # once_ok is within grace (10 s), and every missed 4 periods -> catches up ONCE.
    t_boot = t0 + 3610.0
    rep = C.tick(now=t_boot, fire_fn=_fake_fire)
    assert once_late["id"] in rep.missed
    assert once_late["id"] not in fired_ids
    assert C.get_timer(once_late["id"])["state"] == C.EXPIRED

    assert once_ok["id"] in rep.fired
    assert C.get_timer(once_ok["id"])["state"] == C.DONE
    assert C.get_timer(once_ok["id"])["next_due"] is None

    assert fired_ids.count(every["id"]) == 1
    ev_after = C.get_timer(every["id"])
    assert ev_after["state"] == C.ARMED and ev_after["firings_total"] == 1
    assert C._parse_iso(ev_after["next_due"]) == pytest.approx(t_boot + 900.0)


def test_task_sha256_change_stops_timer_and_list_says_why(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (review2 2026-12-16: pinned task sha256 stops timer on change; /cron list says why)"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 2, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )

    # Simulate stock task file changing on disk after add
    monkeypatch.setattr("xlii.cron._sha256_file", lambda _p: "0" * 64)
    called = []
    rep = C.tick(now=t0 + 1000.0, fire_fn=lambda *a: called.append(a))
    assert called == []
    assert rep.stopped == [rec["id"]]

    after = C.get_timer(rec["id"])
    assert after["state"] == C.STOPPED and after["next_due"] is None
    assert "changed" in after["last_result"]

    listing = C.format_timer_list(C.list_timers())
    assert rec["id"] in listing and "changed" in listing


def test_daily_cap_and_max_firings_enforcement(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§2.1: daily_cap and max_firings respected across firings)"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0  # 2027-01-15T08:00:00Z
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )

    fired = []

    def _fake_fire(r, _pipe, _cfg, _now, _stop):
        fired.append(r["id"])
        return {"id": f"d-cap{len(fired):09d}", "state": "done", "error": ""}

    # First firing on day 1 succeeds
    C.tick(now=t0 + 905.0, fire_fn=_fake_fire)
    assert len(fired) == 1 and C.get_timer(rec["id"])["state"] == C.ARMED

    # Second due slot same UTC day hits daily_cap -> skipped
    C.tick(now=t0 + 1900.0, fire_fn=_fake_fire)
    assert len(fired) == 1
    assert "daily cap" in C.get_timer(rec["id"])["last_result"]

    # Next UTC day fires #2 and expires at max_firings=2
    C.tick(now=t0 + 86400.0 + 2000.0, fire_fn=_fake_fire)
    assert len(fired) == 2
    final = C.get_timer(rec["id"])
    assert final["state"] == C.EXPIRED and final["next_due"] is None


def test_asking_step_at_fire_time_ends_blocked_not_parked(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§3, §8.7: step that would ask ends blocked, never parked via J3)"""
    _clean_cron(monkeypatch, tmp_path)
    from xlii import job_runs
    from xlii.tasks.model import KIND_SHELL, Pipeline, Step

    # Build a real durable pipeline with a shell step that triggers _OwnerGate (confirm_shell=True, yes=False)
    pipe = Pipeline(name="sample-ask-task", steps=[Step(kind=KIND_SHELL, body="echo hello", id="s1")])
    posted = job_runs.post(
        pipe,
        {},
        project_root=tmp_path,
        xli_dir=None,
        options={"yes": False, "confirm_shell": True, "block_on_ask": True, "cron_id": "c-0123456789"},
        posted_by="cron:c-0123456789",
    )
    assert posted["cron_id"] == "c-0123456789"
    res = job_runs.due_pass(only_id=posted["id"]).ran
    assert len(res) == 1
    assert res[0]["state"] == job_runs.FAILED
    assert res[0]["error"].startswith("blocked: needs ")
    assert job_runs.owner_asks() == []  # never parked for J3

    # And verify cron.tick records the blocked result on the timer
    t0 = 1_800_000_000.0
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    rep = C.tick(now=t0 + 70.0, fire_fn=lambda *_a: res[0])
    assert rep.blocked == [rec["id"]]
    assert C.get_timer(rec["id"])["last_result"].startswith("blocked: needs ")


def test_paranoid_posture_without_designated_provider_skips_seat_task(monkeypatch, tmp_path):
    """source: spec proposals/cron-timers.md (§4: brain posture at fire time governs seat steps)"""
    _clean_cron(monkeypatch, tmp_path)
    from xlii import brain_posture as BP
    from xlii import roster as R

    R.save_roster(R.Roster(seats={
        "courier": R.Seat(name="courier", cap="worker", hire="read", brain="pool"),
        "paperbot": R.Seat(name="paperbot", cap="worker", hire="read", brain="pool"),
    }))

    t0 = 1_800_000_000.0
    # morning-brief is a durable stock task with a seat step
    rec = C.add_timer(
        task="morning-brief",
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 3, "daily_cap": 2, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    monkeypatch.setattr(BP, "brain_posture", lambda: BP.PARANOID)
    monkeypatch.setattr(BP, "current", lambda _cfg, _pos: None)
    called = []
    rep = C.tick(cfg=SimpleNamespace(), now=t0 + 1000.0, fire_fn=lambda *a: called.append(a))
    assert called == [] and rep.fired == []
    assert "paranoid posture" in C.get_timer(rec["id"])["last_result"]


def test_daemon_pass_calls_cron_tick_and_job_runner_does_not(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (dispatch 2026-12-16: fires from daemon's pass alone, not job_runner.run_pass)"""
    _clean_cron(monkeypatch, tmp_path)
    import inspect

    from xlii import job_runner

    # job_runner.run_pass must NOT call cron.tick
    assert "cron" not in inspect.getsource(job_runner.run_pass)

    # daemon.py's _watch_pass wires xlii.cron.tick
    daemon_src = (Path(C.__file__).resolve().parent / "daemon.py").read_text(encoding="utf-8")
    assert "from xlii.cron import tick as cron_tick" in daemon_src
    assert "cron_tick(cfg, stop=stop, notify=_notify if me else None)" in daemon_src

    try:
        from xlii.daemon import CommandDaemon
    except ImportError:
        return  # optional [daemon] extra hidden in extras-blind gate / CI

    seen: list[str] = []
    monkeypatch.setattr("xlii.watch_engine.tick", lambda *a, **kw: None)
    monkeypatch.setattr("xlii.radio_news.refresh_pool", lambda *a, **kw: None)
    monkeypatch.setattr("xlii.watch_score.score_new", lambda *a, **kw: None)
    monkeypatch.setattr("xlii.watch_triggers.check_triggers", lambda *a, **kw: None)
    monkeypatch.setattr("xlii.forecast_ledger.resolve_theses", lambda *a, **kw: None)
    monkeypatch.setattr("xlii.cron.tick", lambda *a, **kw: seen.append("cron_tick"))

    fake_daemon = SimpleNamespace(_owner_jid=lambda: "", _encrypted_reply=lambda *a: None)
    CommandDaemon._watch_pass(fake_daemon, SimpleNamespace(), None, lambda: False)
    assert seen == ["cron_tick"]


def test_cli_and_repl_roundtrip(monkeypatch, tmp_path, capsys):
    """source: spec proposals/cron-timers.md (§2.2: /cron and xlii cron add/list/show/stop)"""
    _clean_cron(monkeypatch, tmp_path)
    from xlii import cli, tools
    from xlii.repl_cmds.cron import cron_line

    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr(tools, "_confirm", _allow_confirm)

    parser = cli.build_parser()
    # CLI add
    args = parser.parse_args([
        "cron", "add", _stock_durable_task(),
        "--every", "20", "--max-firings", "3", "--daily-cap", "2", "--spend-cap", "1.5",
        "--project-root", str(tmp_path),
    ])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert out.startswith("armed c-")
    tid = out.split()[1]

    # CLI list & show
    largs = parser.parse_args(["cron", "list"])
    assert largs.func(largs) == 0
    assert tid in capsys.readouterr().out

    sargs = parser.parse_args(["cron", "show", tid])
    assert sargs.func(sargs) == 0
    show_out = capsys.readouterr().out
    assert tid in show_out and "block_on_ask=True" in show_out

    # REPL list, show, stop
    ok, txt = cron_line("/cron list", {})
    assert ok and tid in txt
    ok, txt = cron_line(f"/cron show {tid}", {})
    assert ok and _stock_durable_task() in txt
    ok, txt = cron_line(f"/cron stop {tid}", {})
    assert ok and "stopped" in txt
    assert C.get_timer(tid)["state"] == C.STOPPED

    # REPL add with foreground console
    fg = SimpleNamespace(xlii_foreground=True, request_input=lambda _p, secret=False: "y")
    ok, txt = cron_line(
        f"/cron add {_stock_durable_task()} --at {C._iso(time.time() + 3600)} --spend-cap 1.0",
        {"console": fg, "project": SimpleNamespace(project_root=tmp_path)},
    )
    assert ok and txt.startswith("armed c-")


def test_crashed_firing_record_recovers_without_replaying_once(monkeypatch, tmp_path):
    """source: invariant a daemon crash mid-firing never leaves a timer stuck in firing or replays a once timer"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    once = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    every = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    # Simulate daemon crash while both were marked FIRING
    once["state"] = C.FIRING
    C._write_record(once)
    every["state"] = C.FIRING
    C._write_record(every)

    fired = []
    rep = C.tick(now=t0 + 120.0, fire_fn=lambda r, *_a: fired.append(r["id"]) or {"id": "d-1", "state": "done", "error": ""})
    assert fired == []
    assert once["id"] in rep.expired
    assert C.get_timer(once["id"])["state"] == C.EXPIRED
    assert "interrupted" in C.get_timer(once["id"])["last_result"]
    ev_after = C.get_timer(every["id"])
    assert ev_after["state"] == C.ARMED and C._parse_iso(ev_after["next_due"]) > t0 + 120.0


def test_a_firing_cut_short_by_a_crash_counts_against_the_caps(monkeypatch, tmp_path):
    """source: invariant a timer never starts more jobs than its max_firings, a daemon crash mid-firing included"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0

    def _add(max_firings: int) -> dict:
        return C.add_timer(
            task=_stock_durable_task(),
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": max_firings, "daily_cap": 5, "spend_cap": 1.0},
            project_root=tmp_path,
            now=t0,
            confirm_fn=_allow_confirm,
        )

    last, more = _add(1), _add(5)
    # The daemon died after it marked each firing: by then the firing's day is on
    # the record and its job is posted.
    for rec in (last, more):
        rec["state"] = C.FIRING
        rec["firings_day"] = C._utc_day(t0 + 905.0)
        C._write_record(rec)

    fired: list[str] = []

    def _fake_fire(r, *_a):
        fired.append(r["id"])
        return {"id": "d-fake00000001", "state": "done", "error": ""}

    rep = C.tick(now=t0 + 960.0, fire_fn=_fake_fire)
    assert fired == []
    used_up = C.get_timer(last["id"])
    assert used_up["state"] == C.EXPIRED and used_up["firings_total"] == 1
    assert last["id"] in rep.expired and "interrupted" in used_up["last_result"]
    kept = C.get_timer(more["id"])
    assert kept["state"] == C.ARMED and kept["firings_total"] == 1 and kept["firings_today"] == 1

    # A later pass starts nothing more for the timer whose one firing the crash used up.
    C.tick(now=t0 + 2000.0, fire_fn=_fake_fire)
    assert fired == [more["id"]]
    assert C.get_timer(more["id"])["firings_total"] == 2


def test_what_a_job_says_reaches_cron_list_as_one_clean_line(monkeypatch, tmp_path):
    """source: invariant a job's error reaches /cron list as one line with its control characters escaped"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0

    def _add() -> dict:
        return C.add_timer(
            task=_stock_durable_task(),
            schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
            budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=t0,
            confirm_fn=_allow_confirm,
        )

    failed, crashed = _add(), _add()
    bad = "step 1 failed: \x1b]0;sample title\x07\x1b[2Jline one\nline two " + "x" * 500

    def _fire(r, *_a):
        if r["id"] == crashed["id"]:
            raise RuntimeError(bad)
        return {"id": "d-fake00000001", "state": "failed", "error": bad}

    C.tick(now=t0 + 70.0, fire_fn=_fire)
    for rec in (failed, crashed):
        last = C.get_timer(rec["id"])["last_result"]
        assert last.isprintable() and "line one line two" in last and len(last) < 260

    listing = C.format_timer_list(C.list_timers())
    assert len(listing.splitlines()) == 2
    assert "\x1b" not in listing and "\x07" not in listing
    assert "\x1b" not in C.format_timer_detail(C.get_timer(failed["id"]))


def test_a_job_that_is_not_finished_is_not_recorded_as_failed(monkeypatch, tmp_path):
    """source: invariant a posted or waiting job is never recorded as failed"""
    _clean_cron(monkeypatch, tmp_path)
    from xlii import job_runs

    t0 = time.time()
    taken = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    # Decoupled firing path: tick() posts the job and returns immediately (queued).
    C.tick(now=t0 + 62.0)
    got = C.get_timer(taken["id"])
    assert got["state"] == C.DONE and got["firings_total"] == 1
    assert "failed" not in got["last_result"] and got["last_result"].startswith("posted (job ")
    job = job_runs.load(got["last_job_id"])
    assert job["state"] == job_runs.QUEUED and job["cron_id"] == taken["id"]
    assert job["options"]["cron_kind"] == C.KIND_ONCE
    assert job["options"]["cron_due"] == C._iso(t0 + 60)

    waits = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 2, "daily_cap": 2, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 905.0, fire_fn=lambda *_a: {"id": "d-fake00000002", "state": "waiting", "error": ""})
    last = C.get_timer(waits["id"])["last_result"]
    assert "failed" not in last and "is waiting" in last


def test_confirm_shows_task_steps_before_arming(monkeypatch, tmp_path, capsys):
    """source: spec speak-easy #36 (dispatch 2026-12-16 13:03 CST point 2: confirm shows the task's steps, not only its name, schedule and caps)"""
    _clean_cron(monkeypatch, tmp_path)
    from xlii import cli, roster as R, tools
    from xlii.repl_cmds.cron import cron_line

    R.save_roster(R.Roster(seats={
        "courier": R.Seat(name="courier", cap="worker", hire="read", brain="pool"),
        "paperbot": R.Seat(name="paperbot", cap="worker", hire="read", brain="pool"),
    }))

    t0 = 1_800_000_000.0
    # 1. Direct add_timer confirm_fn receives the full rendered task steps + schedule + caps
    seen_prompts: list[str] = []

    def _capture(prompt: str) -> str:
        seen_prompts.append(prompt)
        return "y"

    C.add_timer(
        task="morning-brief",
        schedule={"kind": C.KIND_DAILY, "time": "08:00"},
        budget={"max_firings": 3, "daily_cap": 1, "spend_cap": 2.0},
        args={"hours": "24"},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_capture,
    )
    assert len(seen_prompts) == 1
    shown = seen_prompts[0]
    assert "pipeline: morning-brief" in shown
    assert "/play gcal agenda" in shown
    assert "/play gmail search" in shown
    assert "[seat courier]" in shown
    assert "[seat paperbot]" in shown
    assert "hours=24" in shown
    assert "spend=$2.00" in shown

    # 2. REPL foreground console with .print prints the steps BEFORE asking request_input
    printed: list[str] = []
    asked_at: list[int] = []

    def _cprint(msg, **_kw):
        printed.append(str(msg))

    def _cinput(_prompt: str, secret: bool = False) -> str:
        asked_at.append(len(printed))
        return "y"

    fg = SimpleNamespace(xlii_foreground=True, print=_cprint, request_input=_cinput)
    ok, txt = cron_line(
        "/cron add morning-brief --daily 08:00 --max-firings 2 --spend-cap 1.5",
        {"console": fg, "project": SimpleNamespace(project_root=tmp_path)},
    )
    assert ok and txt.startswith("armed c-")
    assert asked_at and asked_at[0] > 0
    joined = "\n".join(printed[:asked_at[0]])
    assert "pipeline: morning-brief" in joined and "[seat courier]" in joined

    # 3. CLI stdin_confirm prints the steps to stdout before prompting
    cli_prompts: list[str] = []
    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr(tools, "confirm_reads_stdin", lambda fn=None: True)
    monkeypatch.setattr(tools, "_confirm", lambda p: cli_prompts.append(p) or "y")
    parser = cli.build_parser()
    args = parser.parse_args([
        "cron", "add", "morning-brief",
        "--daily", "08:00", "--max-firings", "1", "--spend-cap", "1.0",
        "--project-root", str(tmp_path),
    ])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "pipeline: morning-brief" in out and "[seat paperbot]" in out
    assert cli_prompts and "arm timer" in cli_prompts[0]


def test_publish_redeploy_unpublish_refused_at_cron_add_and_fire(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (dispatch 2026-12-16 13:03 CST point 4: publish, redeploy and unpublish refused at cron add)"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    prompted: list[str] = []

    for bad_task in ("deploy-status", "publish", "redeploy", "unpublish"):
        with pytest.raises(C.CronError, match="refused for timers"):
            C.add_timer(
                task=bad_task,
                schedule={"kind": C.KIND_EVERY, "minutes": 15},
                budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
                project_root=tmp_path,
                now=t0,
                confirm_fn=lambda p: prompted.append(p) or "y",
            )
    assert prompted == []  # refused before confirm is ever asked

    # Even a hand-edited timer record on disk naming publish is stopped at fire time.
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    pub_sha = C._sha256_file(C.stock_task_path("publish"))
    rec["payload"]["task"] = "publish"
    rec["payload"]["task_sha256"] = pub_sha
    C._write_record(rec)

    fired: list[str] = []
    rep = C.tick(now=t0 + 65.0, fire_fn=lambda r, *_a: fired.append(r["id"]) or {"id": "d-1", "state": "done"})
    assert fired == [] and rep.stopped == [rec["id"]]
    got = C.get_timer(rec["id"])
    assert got["state"] == C.STOPPED and "refused for timers" in got["last_result"]


def test_spend_cap_stops_timer_from_ledger_spend(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (dispatch 2026-12-16 13:03 CST point 3: spend cap made real via job_runs.spend)"""
    import json

    from xlii import brain_ledger, job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()

    def _write_ledger_line(job_id: str, usd: float, ts: float) -> None:
        ldir = brain_ledger.ledger_dir()
        ldir.mkdir(parents=True, exist_ok=True)
        month = time.strftime("%Y-%m", time.localtime(ts))
        row = {"ts": ts, "job": job_id, "role": "orch", "in": 100, "out": 50, "usd": usd}
        with (ldir / f"{month}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    # 1. Single expensive firing crosses spend_cap ($0.01) -> stops immediately after firing 1.
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 0.01},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    fired: list[str] = []

    def _expensive_fire(r, _pipe, _cfg, now_ep, _stop):
        jid = f"d-spend{len(fired) + 1:06d}"
        fired.append(jid)
        _write_ledger_line(jid, 5.00, now_ep)
        return {"id": jid, "state": "done", "error": "", "created_at": C._iso(now_ep)}

    rep1 = C.tick(now=t0 + 905.0, fire_fn=_expensive_fire)
    assert len(fired) == 1
    assert rec["id"] in rep1.stopped
    after1 = C.get_timer(rec["id"])
    assert after1["state"] == C.STOPPED and after1["next_due"] is None
    assert after1["spend_total"] == pytest.approx(5.0)
    assert "spend cap" in after1["last_result"]
    assert "spend:" in C.format_timer_detail(after1)

    # Later ticks do NOT fire again.
    C.tick(now=t0 + 5000.0, fire_fn=_expensive_fire)
    assert len(fired) == 1

    # 2. Cumulative + delayed spend from a job posted in job_runs (even after job record pruned)
    rec2 = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.00},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    fired2: list[str] = []

    def _async_fire(r, pipe, _cfg, now_ep, _stop):
        posted = job_runs.post(
            pipe,
            {},
            project_root=tmp_path,
            xli_dir=None,
            options={"yes": True, "confirm_shell": True, "block_on_ask": True, "cron_id": r["id"]},
            posted_by=f"cron:{r['id']}",
        )
        fired2.append(posted["id"])
        return posted  # still queued when tick returns (0 spent so far)

    # First firing returns queued ($0 spent) -> timer stays ARMED
    C.tick(now=t0 + 905.0, fire_fn=_async_fire)
    assert len(fired2) == 1 and C.get_timer(rec2["id"])["state"] == C.ARMED

    # Before the second due time, another runner finishes job #1 spending $0.60
    job_runs.finish(fired2[0], job_runs.DONE, "")
    _write_ledger_line(fired2[0], 0.60, t0 + 920.0)
    C.tick(now=t0 + 1810.0, fire_fn=_async_fire)
    assert len(fired2) == 2  # $0.60 < $1.00 -> allowed to fire #2
    assert C.get_timer(rec2["id"])["spend_total"] == pytest.approx(0.60)

    # Prune job #1's record file from disk; job #2 finishes spending $0.50 -> cumulative $1.10 >= $1.00
    job_runs._path(fired2[0]).unlink(missing_ok=True)
    job_runs.finish(fired2[1], job_runs.DONE, "")
    _write_ledger_line(fired2[1], 0.50, t0 + 1820.0)

    rep3 = C.tick(now=t0 + 2715.0, fire_fn=_async_fire)
    assert len(fired2) == 2  # refused to fire #3!
    assert rec2["id"] in rep3.stopped
    after3 = C.get_timer(rec2["id"])
    assert after3["state"] == C.STOPPED and after3["next_due"] is None
    assert after3["spend_total"] == pytest.approx(1.10)
    assert "spend cap" in after3["last_result"]


def test_morning_brief_arms_and_finishes_through_real_firing_path(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (dispatch 2026-12-16 13:03 CST points 1 & 5: morning-brief finishes through real firing path with yes=True; asking steps still block)"""
    from xlii import job_runs, job_steps, plugin_call, roster as R
    from xlii.tasks.model import KIND_OWNER, KIND_SHELL, Pipeline, Step

    _clean_cron(monkeypatch, tmp_path)
    R.save_roster(R.Roster(seats={
        "courier": R.Seat(name="courier", cap="worker", hire="read", brain="pool"),
        "paperbot": R.Seat(name="paperbot", cap="worker", hire="read", brain="pool"),
    }))

    played: list[tuple[str, str]] = []
    seated: list[str] = []

    def _stub_invoke(card, _raw, action_id, _params, **_kw):
        played.append((card, action_id))
        if card == "gcal":
            return SimpleNamespace(body="09:00 sample standup", error="")
        if card == "gmail":
            return SimpleNamespace(body="from sample_sender: sample subject", error="")
        return SimpleNamespace(body="sample ok", error="")

    def _stub_seat(seat, _ask, _cwd, watch=None):
        seated.append(seat)
        return job_steps.SeatAnswer(f"sample {seat} summary", True)

    monkeypatch.setattr(plugin_call, "invoke_action", _stub_invoke)
    monkeypatch.setattr(job_steps, "run_seat_process", _stub_seat)

    t0 = time.time()
    rec = C.add_timer(
        task="morning-brief",
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    assert rec["capsule"]["yes"] is True

    # Real decoupled firing path (fire_fn=None): tick() posts the job immediately
    # without running steps inline; durable-job runner executes it to completion.
    rep = C.tick(now=t0 + 65.0)
    assert rep.fired == [rec["id"]] and rep.blocked == [] and rep.stopped == []
    got = C.get_timer(rec["id"])
    assert got["state"] == C.DONE and got["next_due"] is None
    assert got["last_result"].startswith("posted (job ")
    assert played == [] and seated == []

    job = job_runs.load(got["last_job_id"])
    assert job is not None and job["state"] == job_runs.QUEUED
    assert job["options"]["yes"] is True
    assert job["options"]["confirm_shell"] is True
    assert job["options"]["block_on_ask"] is True
    assert job["options"]["cron_kind"] == C.KIND_ONCE
    assert job["options"]["cron_due"] == C._iso(t0 + 60)
    assert job["cron_id"] == rec["id"]

    # Runner pass executes the posted job to completion.
    ran = job_runs.due_pass(now=t0 + 70.0, only_id=job["id"]).ran
    assert len(ran) == 1 and ran[0]["state"] == job_runs.DONE
    assert played == [("gcal", "agenda"), ("gmail", "search")]
    assert seated == ["courier", "paperbot"]

    # Live read view reflects completion immediately, and next tick persists it.
    assert "ok (job " in C.format_timer_detail(C.get_timer(rec["id"]))
    assert "ok (job " in C.format_timer_list(C.list_timers())
    C.tick(now=t0 + 80.0)
    synced = C.get_timer(rec["id"])
    assert synced["last_result"].startswith("ok (job ")

    # Under Option A (yes=True, confirm_shell=True, block_on_ask=True), what still asks
    # STILL ends blocked and never parks for J3:
    # (a) network shell command
    net_pipe = Pipeline(name="sample-net-task", steps=[Step(kind=KIND_SHELL, body="curl https://example.com", id="s1")])
    net_post = job_runs.post(
        net_pipe,
        {},
        project_root=tmp_path,
        xli_dir=None,
        options={"yes": True, "confirm_shell": True, "block_on_ask": True, "cron_id": rec["id"]},
        posted_by=f"cron:{rec['id']}",
    )
    net_res = job_runs.due_pass(only_id=net_post["id"]).ran
    assert net_res and net_res[0]["state"] == job_runs.FAILED
    assert net_res[0]["error"].startswith("blocked: needs ")

    # (b) owner step
    own_pipe = Pipeline(name="sample-owner-task", steps=[Step(kind=KIND_OWNER, body="approve sample?", id="o1")])
    own_post = job_runs.post(
        own_pipe,
        {},
        project_root=tmp_path,
        xli_dir=None,
        options={"yes": True, "confirm_shell": True, "block_on_ask": True, "cron_id": rec["id"]},
        posted_by=f"cron:{rec['id']}",
    )
    own_res = job_runs.due_pass(only_id=own_post["id"]).ran
    assert own_res and own_res[0]["state"] == job_runs.FAILED
    assert own_res[0]["error"].startswith("blocked: needs ")
    assert job_runs.owner_asks() == []


def test_tick_releases_store_lock_while_job_runs_and_preserves_mid_fire_stop(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (review 2026-12-16 written-down point 3: pass releases timers lock while a job runs)"""
    import threading

    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )

    entered = threading.Event()
    release = threading.Event()
    tick_out: list[C.TickReport] = []

    def _slow_fire(r, _pipe, _cfg, _now, _stop):
        entered.set()
        assert release.wait(timeout=5.0)
        return {"id": "d-slow00000001", "state": "done", "error": ""}

    th = threading.Thread(target=lambda: tick_out.append(C.tick(now=t0 + 905.0, fire_fn=_slow_fire)))
    th.start()
    assert entered.wait(timeout=5.0)

    # While the firing is still running:
    # 1. /cron add does not block on the running job.
    added = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 20},
        budget={"max_firings": 2, "daily_cap": 2, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0 + 910.0,
        confirm_fn=_allow_confirm,
    )
    assert added["state"] == C.ARMED

    # 2. /cron stop on the actively firing timer does not block.
    stopped = C.stop_timer(rec["id"])
    assert stopped["state"] == C.STOPPED and stopped["next_due"] is None

    # 3. An overlapping tick sees TICK_LOCK_FILE busy and does not recover the live firing.
    overlap = C.tick(now=t0 + 915.0, fire_fn=_slow_fire)
    assert overlap.skipped == "busy"

    release.set()
    th.join(timeout=5.0)
    assert not th.is_alive() and len(tick_out) == 1

    # After the slow job returns, the owner's mid-fire stop is preserved (never flipped back to ARMED).
    final = C.get_timer(rec["id"])
    assert final["state"] == C.STOPPED and final["next_due"] is None
    assert final["firings_total"] == 1
    assert "stopped by owner" in final["last_result"]


def test_spend_that_lands_late_on_an_earlier_firings_job_counts_toward_the_cap(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (dispatch 2026-12-16 13:03 CST point 3: every job the timer fired counts toward the spend cap, not only its last)"""
    import json

    from xlii import brain_ledger, job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()

    def _write_ledger_line(job_id: str, usd: float, ts: float) -> None:
        ldir = brain_ledger.ledger_dir()
        ldir.mkdir(parents=True, exist_ok=True)
        month = time.strftime("%Y-%m", time.localtime(ts))
        row = {"ts": ts, "job": job_id, "role": "orch", "in": 100, "out": 50, "usd": usd}
        with (ldir / f"{month}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.00},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    fired: list[str] = []

    def _queued_fire(r, pipe, _cfg, _now_ep, _stop):
        posted = job_runs.post(
            pipe,
            {},
            project_root=tmp_path,
            xli_dir=None,
            options={"yes": True, "confirm_shell": True, "block_on_ask": True, "cron_id": r["id"]},
            posted_by=f"cron:{r['id']}",
        )
        fired.append(posted["id"])
        return posted  # still queued when the pass returns: nothing spent yet

    C.tick(now=t0 + 905.0, fire_fn=_queued_fire)
    job_runs.finish(fired[0], job_runs.DONE, "")
    C.tick(now=t0 + 1810.0, fire_fn=_queued_fire)
    job_runs.finish(fired[1], job_runs.DONE, "")
    armed = C.get_timer(rec["id"])
    assert len(fired) == 2 and armed["state"] == C.ARMED and armed["last_job_id"] == fired[1]

    # Spend lands late on the FIRST firing's job only now, after the second firing: its $1.20 lands
    # on a job that is no longer the timer's last one.
    _write_ledger_line(fired[0], 1.20, t0 + 1820.0)

    rep = C.tick(now=t0 + 2715.0, fire_fn=_queued_fire)
    assert len(fired) == 2  # no third firing
    assert rec["id"] in rep.stopped
    after = C.get_timer(rec["id"])
    assert after["state"] == C.STOPPED and after["next_due"] is None
    assert after["spend_total"] == pytest.approx(1.20)
    assert "spend cap" in after["last_result"]


def test_shellgate_classifies_xlii_from_command_class_and_address_registry():
    """source: spec speak-easy #36 (review2 2026-12-16: shellgate derives xlii command classes from command_class and addressing registry)"""
    from xlii import addressing
    from xlii.shellgate import (
        IRREVERSIBLE,
        MODIFIES_PROJECT,
        MODIFIES_SYSTEM,
        NETWORK,
        SEVERITY,
        classify_command,
    )

    # DESTROY (direct and flag-raised) -> IRREVERSIBLE
    assert classify_command("xlii remote unpublish sftp://samplebox/srv/apps/site") == IRREVERSIBLE
    assert classify_command("xlii rm sftp://samplebox/srv/apps/site") == IRREVERSIBLE
    assert classify_command("xlii remote publish ./dist sftp://samplebox/srv --delete") == IRREVERSIBLE
    assert classify_command("python3 -P -m xlii remote unpublish sftp://samplebox/srv") == IRREVERSIBLE

    # Trust / mint / owner commands -> MODIFIES_SYSTEM (strictly stronger than NETWORK)
    for cmd in (
        "xlii pair --invite",
        "xlii daemon pair",
        "xlii daemon trust",
        "xlii jid add samplebot",
        "xlii ls sftp://samplebox/srv/apps",
        "xlii ls gdrive://Notes/sample.md",
        "xlii ls via://node/sftp://samplebox/srv",
        "xlii notify hello",
        "xlii auth google",
        "python3 -m xlii pair",
    ):
        cls = classify_command(cmd)
        assert cls == MODIFIES_SYSTEM, (cmd, cls)
        assert SEVERITY[cls] > SEVERITY[NETWORK]

    # ASK / SPEND / remote URI on read commands -> NETWORK
    for cmd in (
        "xlii remote publish ./dist sftp://samplebox/srv/apps/site",
        "xlii status sftp://samplebox/srv/apps",
        "xlii status gdrive://Notes",
        "xlii status via://node/sftp://samplebox/srv",
        "xlii artifact image sample",
        "xlii job run-due",
    ):
        assert classify_command(cmd) == NETWORK, cmd

    # Dynamically registered remote provider is picked up from addressing without touching shellgate
    class _SampleRemoteProvider:
        scheme = "samplecloud"
        remote = True

        def resolve(self, address):
            return addressing.Resolution(ok=False, address=address)

    addressing.register(_SampleRemoteProvider())
    try:
        assert "samplecloud" in addressing.remote_schemes()
        assert classify_command("xlii status samplecloud://bucket/item") == NETWORK
    finally:
        addressing._PROVIDERS.pop("samplecloud", None)

    # Local read / --help stay MODIFIES_PROJECT (do not always-ask)
    assert classify_command("xlii buglog card sample-node") == MODIFIES_PROJECT
    assert classify_command("xlii status") == MODIFIES_PROJECT
    assert classify_command("xlii remote unpublish --help") == MODIFIES_PROJECT


def test_refused_unfinishable_stock_tasks_at_cron_add_and_fire(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (follow-up item 4: owner steps, paid /play lines including spending_action, deploy-status, and dj-morning refused)"""
    from xlii.instrument_run import paid_play_steps

    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0

    # Shared paid_play_steps catches both needs_plan AND spending_action (gemini-sandbox exec/ground)
    assert paid_play_steps("/play grok-video start folder=. prompt=sample") == ["grok-video.start"]
    assert paid_play_steps("/play gemini-speech dialogue name=sample pin=p") == ["gemini-speech.dialogue"]
    assert paid_play_steps("/play library enrich limit=5") == ["library.enrich"]
    assert paid_play_steps("/play gemini-sandbox exec code=1+1") == ["gemini-sandbox.exec"]
    assert paid_play_steps("/play gemini-sandbox ground question=sample") == ["gemini-sandbox.ground"]
    assert paid_play_steps("/play gcal agenda date=today") == []
    assert paid_play_steps("/play gmail search query=in:inbox") == []

    # Owner-step tasks refused at cron add before confirm
    for task_name, task_args in (
        ("audio-brief", {"name": "sample", "folder": str(tmp_path)}),
        ("yt-study", {"url": "https://example.com/v", "name": "sample"}),
        ("teamwork-demo", {"topic": "sample", "folder": str(tmp_path)}),
    ):
        with pytest.raises(C.CronError, match="owner approval step"):
            C.add_timer(
                task=task_name,
                args=task_args,
                schedule={"kind": C.KIND_EVERY, "minutes": 15},
                budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
                project_root=tmp_path,
                now=t0,
                confirm_fn=_allow_confirm,
            )

    # Paid /play task (library.enrich is needs_plan) refused at cron add
    with pytest.raises(C.CronError, match="paid/owner /play step"):
        C.add_timer(
            task="dj-catalog",
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=t0,
            confirm_fn=_allow_confirm,
        )

    # Synthetic stock task containing a spending_action (/play gemini-sandbox ground) refused at cron add
    fake_stock = tmp_path / "stock_tasks"
    fake_stock.mkdir()
    (fake_stock / "sample-ground.toml").write_text(
        'name = "sample-ground"\n[[step]]\nslash = "/play gemini-sandbox ground question=sample"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("xlii.tasks.store.stock_tasks_dir", lambda: fake_stock)
    with pytest.raises(C.CronError, match="gemini-sandbox.ground"):
        C.add_timer(
            task="sample-ground",
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=t0,
            confirm_fn=_allow_confirm,
        )
    monkeypatch.undo()
    _clean_cron(monkeypatch, tmp_path)

    # dj-morning refused because its shell step starts with REPL command /seat
    with pytest.raises(C.CronError, match="REPL command '/seat'"):
        C.add_timer(
            task="dj-morning",
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=t0,
            confirm_fn=_allow_confirm,
        )


def test_decoupled_once_timer_past_grace_after_dark_is_marked_missed_never_executed(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (review2 2026-12-16 change 3: once-timer job posted before DARK carries cron_due and is marked missed past grace, never executed late)"""
    from xlii import job_runs, job_steps, plugin_call

    _clean_cron(monkeypatch, tmp_path)
    played: list[str] = []
    seated: list[str] = []
    monkeypatch.setattr(plugin_call, "invoke_action", lambda card, *a, **kw: played.append(card) or SimpleNamespace(body="ok", error=""))
    monkeypatch.setattr(job_steps, "run_seat_process", lambda seat, *a, **kw: seated.append(seat) or job_steps.SeatAnswer("ok", True))

    t0 = time.time()
    rec = C.add_timer(
        task="morning-brief",
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    # Watch pass posts the job within grace right before DARK.
    C.tick(now=t0 + 65.0)
    posted_id = C.get_timer(rec["id"])["last_job_id"]
    assert posted_id and job_runs.load(posted_id)["state"] == job_runs.QUEUED

    # House stays DARK until 600s after due (> MISSED_ONCE_GRACE_S=300s).
    # When LIVE returns, a runner claims the queued job and MUST mark it missed without running any step.
    ran = job_runs.due_pass(now=t0 + 660.0, only_id=posted_id).ran
    assert len(ran) == 1
    assert ran[0]["state"] == job_runs.FAILED
    assert "missed while off/DARK" in ran[0]["error"]
    assert played == [] and seated == []

    # Both live view and next tick surface the missed result on the timer.
    assert "missed while off/DARK" in C.format_timer_detail(C.get_timer(rec["id"]))
    C.tick(now=t0 + 665.0)
    assert "missed while off/DARK" in C.get_timer(rec["id"])["last_result"]


def test_overlapping_due_slot_skips_while_previous_job_still_active(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (follow-up item 2: recurring timer skips overlapping due slot while previous job is still queued/running/waiting)"""
    from xlii import job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )

    # First firing posts job #1 (remains QUEUED).
    rep1 = C.tick(now=t0 + 905.0)
    assert rep1.fired == [rec["id"]]
    first_jid = C.get_timer(rec["id"])["last_job_id"]
    assert job_runs.load(first_jid)["state"] == job_runs.QUEUED

    # Second due slot arrives while job #1 is still QUEUED -> skipped, no duplicate posted.
    rep2 = C.tick(now=t0 + 1810.0)
    assert rep2.fired == []
    mid = C.get_timer(rec["id"])
    assert mid["firings_total"] == 1
    assert mid["last_job_id"] == first_jid
    assert f"skipped: previous job {first_jid} still queued" == mid["last_result"]
    assert C._parse_iso(mid["next_due"]) > t0 + 1810.0

    # Once job #1 finishes, the next due slot posts job #2 cleanly.
    job_runs.finish(first_jid, job_runs.DONE, "")
    rep3 = C.tick(now=t0 + 2720.0)
    assert rep3.fired == [rec["id"]]
    final = C.get_timer(rec["id"])
    assert final["firings_total"] == 2 and final["last_job_id"] != first_jid


def test_tick_reads_clock_per_timer_when_now_is_none(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (follow-up item 3: read time.time() per timer when now is omitted)"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    first = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    second = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    # Enforce deterministic order by id (sorted ascending in list_timers).
    first_id, second_id = sorted([first["id"], second["id"]])

    fake_clock = [t0 + 70.0]
    monkeypatch.setattr(C.time, "time", lambda: fake_clock[0])

    fired: list[str] = []

    def _slow_first(r, _pipe, _cfg, _t, _stop):
        fired.append(r["id"])
        # Firing the first timer consumes 400s (> MISSED_ONCE_GRACE_S=300s).
        fake_clock[0] += 400.0
        return {"id": "d-clk00000001", "state": "done", "error": ""}

    rep = C.tick(fire_fn=_slow_first)
    assert fired == [first_id]
    assert rep.fired == [first_id]
    assert rep.missed == [second_id]
    assert C.get_timer(second_id)["state"] == C.EXPIRED
    assert "missed while off/DARK" in C.get_timer(second_id)["last_result"]


def test_unpriced_ledger_turns_shown_on_cron_show(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (follow-up item 4: show unpriced ledger turn count on /cron show)"""
    import json

    from xlii import brain_ledger, job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 65.0)
    jid = C.get_timer(rec["id"])["last_job_id"]
    job_runs.finish(jid, job_runs.DONE, "")

    ldir = brain_ledger.ledger_dir()
    ldir.mkdir(parents=True, exist_ok=True)
    month = time.strftime("%Y-%m", time.localtime(t0 + 70.0))
    rows = [
        {"ts": t0 + 70.0, "job": jid, "role": "orch", "in": 100, "out": 50, "usd": 0.05},
        {"ts": t0 + 71.0, "job": jid, "role": "orch", "in": 100, "out": 50, "usd": None},
        {"ts": t0 + 72.0, "job": jid, "role": "orch", "in": 100, "out": 50, "usd": None},
    ]
    with (ldir / f"{month}.jsonl").open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")

    detail_live = C.format_timer_detail(C.get_timer(rec["id"]))
    assert "$0.0500 / $1.00 (2 unpriced — counted as $0)" in detail_live

    C.tick(now=t0 + 80.0)
    saved = C.get_timer(rec["id"])
    assert saved["unpriced_total"] == 2
    assert "$0.0500 / $1.00 (2 unpriced — counted as $0)" in C.format_timer_detail(saved)


def test_a_job_that_ends_after_a_skipped_slot_is_still_recorded_on_the_timer(monkeypatch, tmp_path):
    """source: spec docs/help/commands/cron.md (what still asks "ends blocked … and is recorded on the timer") — review 2026-12-16: after a skipped slot the timer kept "skipped: previous job … still queued" for good, and that job's own end, a blocked one too, never reached /cron show"""
    from xlii import job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 905.0)
    jid = C.get_timer(rec["id"])["last_job_id"]
    C.tick(now=t0 + 1810.0)                     # the next slot comes while the job is still queued
    skipped = C.get_timer(rec["id"])["last_result"]
    assert skipped == f"skipped: previous job {jid} still queued"

    # While the job goes on, the skipped slot stays the newest word.
    rep = C.tick(now=t0 + 1830.0)
    assert rep.blocked == [] and C.get_timer(rec["id"])["last_result"] == skipped

    # The job ends blocked: /cron show says so at once, and the next pass records and reports it.
    job_runs.finish(jid, job_runs.FAILED, "blocked: needs the owner's yes (classified as network)")
    assert "last_result: blocked: needs " in C.format_timer_detail(C.get_timer(rec["id"]))
    rep = C.tick(now=t0 + 1900.0)
    assert rep.blocked == [rec["id"]]
    assert C.get_timer(rec["id"])["last_result"].startswith("blocked: needs ")


def test_a_pass_reads_no_job_records_for_timers_that_are_over(monkeypatch, tmp_path):
    """source: invariant a timer pass does not read the job records and the ledger again for a timer that is over and whose last job's end is already recorded — review 2026-12-16: every pass did, for every timer that ever fired, under the store lock (20 finished timers beside 220 job records: 0.8 s a pass, each minute, growing with every timer ever set)"""
    from xlii import job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()
    ids = [
        C.add_timer(
            task=_stock_durable_task(),
            schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
            budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=t0,
            confirm_fn=_allow_confirm,
        )["id"]
        for _ in range(3)
    ]
    C.tick(now=t0 + 65.0)
    jids = [C.get_timer(tid)["last_job_id"] for tid in ids]
    assert all(C.get_timer(tid)["state"] == C.DONE for tid in ids)

    reads: list[str] = []
    real = job_runs.list_records
    monkeypatch.setattr(job_runs, "list_records", lambda *a, **kw: reads.append("records") or real(*a, **kw))

    # Still posted: each is read, so the end of its job is seen when it comes.
    C.tick(now=t0 + 70.0)
    assert len(reads) == 3
    for jid in jids:
        job_runs.finish(jid, job_runs.DONE, "")
    C.tick(now=t0 + 80.0)
    assert all(C.get_timer(tid)["last_result"].startswith("ok (job ") for tid in ids)

    # Over, and the end recorded: a later pass has nothing left to read for them.
    reads.clear()
    C.tick(now=t0 + 140.0)
    assert reads == []
    # /cron show still reads live.
    assert "ok (job " in C.format_timer_detail(C.get_timer(ids[0])) and len(reads) == 1

    # An armed timer is still read on every pass, so its spend cap holds between slots.
    armed = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 905.0)
    job_runs.finish(C.get_timer(armed["id"])["last_job_id"], job_runs.DONE, "")
    C.tick(now=t0 + 920.0)
    assert C.get_timer(armed["id"])["last_result"].startswith("ok (job ")
    reads.clear()
    C.tick(now=t0 + 980.0)
    assert len(reads) == 1


def test_shellgate_classes_xlii_the_same_however_python_is_told_to_run_it():
    """source: spec speak-easy #36 (neon 2026-12-16 16:14 CST: the shell gate's rule covers both `xlii …` and `python -m xlii …`) — review 2026-12-16: the same command run as `python -m xlii.cli` or `python -m xlii.__main__`, with `-m` joined to its module, or with python's switches sharing a word, passed as an unknown program, so an unpublish asked nothing"""
    from xlii.shellgate import IRREVERSIBLE, MODIFIES_PROJECT, MODIFIES_SYSTEM, NETWORK, classify_command

    unpublish = "remote unpublish sftp://samplebox/srv/apps/site"
    for run in (
        "python3 -m xlii",
        "python3 -m xlii.cli",
        "python3 -m xlii.__main__",
        "python3 -mxlii",
        "python3 -mxlii.cli",
        "python3 -Bu -m xlii",
        "python3 -Bum xlii",
        "python3 -BEm xlii.cli",
        "python3 -X dev -Bm xlii",
        "python3 -Xdev -I -m xlii",
        "python3 -W ignore -mxlii",
        ".venv/bin/python -Bm xlii",
    ):
        assert classify_command(f"{run} {unpublish}") == IRREVERSIBLE, run
    assert classify_command("python3 -Bm xlii.cli notify hello") == MODIFIES_SYSTEM
    assert classify_command("python3 -mxlii remote publish ./dist sftp://samplebox/srv/apps/site") == NETWORK
    assert classify_command("python3 -Bm xlii status") == MODIFIES_PROJECT

    # Another module, a script or an inline script is not xlii's command line: classed as before.
    for cmd in (
        "python3 -m xliix remote unpublish site",
        "python3 -m xlii.clix remote unpublish site",
        "python3 -mxliix remote unpublish site",
        "python3 -c pass -m xlii remote unpublish site",
        "python3 run.py -m xlii remote unpublish site",
        "python3 -Wm xlii remote unpublish site",
    ):
        assert classify_command(cmd) == MODIFIES_PROJECT, cmd


def test_shellgate_asks_when_xliis_own_tables_cannot_be_read(monkeypatch):
    """source: invariant when the shell gate cannot read one of xlii's own tables it classes up, never down — review 2026-12-16: an unreadable address registry read as "no remote scheme", under a comment that said fail closed, and the unreadable class table's raise to modifies-system was held by no test"""
    from xlii import addressing, command_class
    from xlii.shellgate import MODIFIES_PROJECT, MODIFIES_SYSTEM, NETWORK, classify_command

    def _broken(*_a, **_kw):
        raise RuntimeError("sample trouble")

    # The address registry cannot be read: any scheme:// may be a remote one.
    with monkeypatch.context() as m:
        m.setattr(addressing, "remote_schemes", _broken)
        assert classify_command("xlii status sftp://samplebox/srv/apps") == NETWORK
        assert classify_command("xlii status samplecloud://bucket/item") == NETWORK
        assert classify_command("xlii status") == MODIFIES_PROJECT

    # The class table cannot be read: every xlii command is the owner's.
    with monkeypatch.context() as m:
        m.setattr(command_class, "classify", _broken)
        assert classify_command("xlii status") == MODIFIES_SYSTEM
        assert classify_command("python3 -m xlii buglog card sample-node") == MODIFIES_SYSTEM


def test_shellgate_holds_each_part_of_the_xlii_rule_alone():
    """source: spec speak-easy #36 (review2 2026-12-16: the gate's classes for xlii come from command_class and the address registry) — review 2026-12-16: every `via://` line and every `remote publish` line in the test above also carries `sftp://`, so the hop's own mark and the ask class's raise could each be undone with every test passing"""
    from xlii.shellgate import NETWORK, classify_command

    # The hop onto another body is remote by its own mark, with no other remote scheme in the line.
    assert classify_command("xlii status via://deskbox/notes") == NETWORK
    # `remote publish` is the table's ask class: network with no address in the line at all.
    assert classify_command("xlii remote publish ./dist site") == NETWORK


def test_a_paid_line_behind_a_card_choice_is_refused_at_cron_add(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (follow-up item 4: a task with a paid /play step is refused at cron add) — review 2026-12-16: a task may name its card through a param ({{card}}, as the film task does); the refusal reads every card the param may name, and no test held that"""
    _clean_cron(monkeypatch, tmp_path)
    fake_stock = tmp_path / "stock_tasks"
    fake_stock.mkdir()
    (fake_stock / "sample-choice.toml").write_text(
        'name = "sample-choice"\n\n[params.card]\ndefault = "gemini-sandbox"\nenum = ["gemini-sandbox"]\n\n'
        '[[step]]\nslash = "/play {{card}} ground question=sample"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("xlii.tasks.store.stock_tasks_dir", lambda: fake_stock)
    with pytest.raises(C.CronError, match="gemini-sandbox.ground"):
        C.add_timer(
            task="sample-choice",
            schedule={"kind": C.KIND_EVERY, "minutes": 15},
            budget={"max_firings": 2, "daily_cap": 1, "spend_cap": 1.0},
            project_root=tmp_path,
            now=1_800_000_000.0,
            confirm_fn=_allow_confirm,
        )


def test_a_once_timers_job_already_under_way_is_not_dropped_as_late(monkeypatch, tmp_path):
    """source: spec docs/help/commands/cron.md (a posted once job that "sits queued past grace" is marked missed and "never executes … late") — review 2026-12-16: only a job that has not begun is dropped; one whose first step ran in time and is taken up again later goes on, and no test held that"""
    import json

    from xlii import job_runs, job_steps, plugin_call

    _clean_cron(monkeypatch, tmp_path)
    played: list[str] = []
    seated: list[str] = []
    monkeypatch.setattr(plugin_call, "invoke_action", lambda card, *a, **kw: played.append(card) or SimpleNamespace(body="ok", error=""))
    monkeypatch.setattr(job_steps, "run_seat_process", lambda seat, *a, **kw: seated.append(seat) or job_steps.SeatAnswer("ok", True))

    t0 = time.time()
    rec = C.add_timer(
        task="morning-brief",
        schedule={"kind": C.KIND_ONCE, "at": C._iso(t0 + 60)},
        budget={"max_firings": 1, "daily_cap": 1, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 65.0)
    jid = C.get_timer(rec["id"])["last_job_id"]

    # As if the first step had run in time before the runner stopped: the stored run stands at its second step.
    path = job_runs._path(jid)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["run"]["cursor"] == 0
    stored["run"]["cursor"] = 1
    path.write_text(json.dumps(stored), encoding="utf-8")

    ran = job_runs.due_pass(now=t0 + 660.0, only_id=jid).ran      # taken up again, past the grace
    assert len(ran) == 1 and ran[0]["state"] == job_runs.DONE
    assert "missed" not in (ran[0].get("error") or "")
    assert played == ["gmail"] and seated == ["courier", "paperbot"]


def test_a_skipped_slot_that_was_the_timers_last_still_gives_way_to_the_jobs_end(monkeypatch, tmp_path):
    """source: spec docs/help/commands/cron.md (what still asks "ends blocked … and is recorded on the timer") — review 2026-12-16: a slot skipped behind a running job can be the timer's last (its `until` passes before the next one); the timer is over then, and its job's end must still reach it"""
    from xlii import job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"until": C._iso(t0 + 2000), "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 905.0)
    jid = C.get_timer(rec["id"])["last_job_id"]
    C.tick(now=t0 + 1810.0)                     # skipped behind the job, and no slot is left before `until`
    over = C.get_timer(rec["id"])
    assert over["state"] == C.EXPIRED and over["next_due"] is None
    assert over["last_result"] == f"skipped: previous job {jid} still queued"

    job_runs.finish(jid, job_runs.FAILED, "blocked: needs the owner's yes (classified as network)")
    rep = C.tick(now=t0 + 1900.0)
    assert rep.blocked == [rec["id"]]
    assert C.get_timer(rec["id"])["last_result"].startswith("blocked: needs ")


def test_the_next_slot_is_counted_from_after_the_post(monkeypatch, tmp_path):
    """source: spec speak-easy #36 (follow-up item 3: the clock is read per timer, and again after the post for the next slot) — review 2026-12-16: the read after the post was held by no test; counted from before a slow post, the next slot can already lie in the past"""
    _clean_cron(monkeypatch, tmp_path)
    t0 = 1_800_000_000.0
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    fake_clock = [t0 + 905.0]
    monkeypatch.setattr(C.time, "time", lambda: fake_clock[0])

    def _slow_post(_r, _pipe, _cfg, _t, _stop):
        fake_clock[0] += 1200.0                  # the post takes twenty minutes: longer than the timer's period
        return {"id": "d-clk00000002", "state": "done", "error": ""}

    rep = C.tick(fire_fn=_slow_post)
    assert rep.fired == [rec["id"]]
    assert C._parse_iso(C.get_timer(rec["id"])["next_due"]) > fake_clock[0]


def test_the_spend_cap_stops_an_armed_timer_between_slots(monkeypatch, tmp_path):
    """source: spec docs/help/commands/cron.md ("once spend_total >= spend_cap, the timer is stopped … before any further firing") — review 2026-12-16: with the job outside the pass its spend lands after the post; the pass stops the timer as soon as the ledger shows the cap is reached, not only at its next slot, and no test held that"""
    import json

    from xlii import brain_ledger, job_runs

    _clean_cron(monkeypatch, tmp_path)
    t0 = time.time()
    rec = C.add_timer(
        task=_stock_durable_task(),
        schedule={"kind": C.KIND_EVERY, "minutes": 15},
        budget={"max_firings": 5, "daily_cap": 5, "spend_cap": 1.0},
        project_root=tmp_path,
        now=t0,
        confirm_fn=_allow_confirm,
    )
    C.tick(now=t0 + 905.0)
    jid = C.get_timer(rec["id"])["last_job_id"]
    job_runs.finish(jid, job_runs.DONE, "")
    spent_at = time.time()
    ldir = brain_ledger.ledger_dir()
    ldir.mkdir(parents=True, exist_ok=True)
    with (ldir / f"{time.strftime('%Y-%m', time.localtime(spent_at))}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": spent_at, "job": jid, "role": "orch", "in": 100, "out": 50, "usd": 1.25}) + "\n")

    rep = C.tick(now=t0 + 960.0)                # no slot is due: the next one is fifteen minutes on
    got = C.get_timer(rec["id"])
    assert rep.fired == [] and rep.stopped == [rec["id"]]
    assert got["state"] == C.STOPPED and got["next_due"] is None and "spend cap" in got["last_result"]
