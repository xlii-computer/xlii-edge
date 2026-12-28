"""The program files itself (proposals/buglog.md B2): each signal files one
draft, twice is one row, a storm is one row, and nothing acts on a draft."""

from __future__ import annotations

import pytest

from xlii import buglog
from xlii import buglog_self as bs


@pytest.fixture(autouse=True)
def _book(monkeypatch, tmp_path):
    monkeypatch.setattr(buglog, "buglog_dir", lambda: tmp_path / "buglog")
    monkeypatch.setattr(bs, "enabled", lambda: True)


def test_a_signal_files_one_draft_by_self():
    """source: spec proposals/buglog.md B2 gate (each signal files one draft)"""
    row = bs.file_self("tool", "read_file", "file not found: /home/x/a.txt", project="p",
                       evidence={"tool": "read_file"})
    assert row["status"] == "draft" and row["filer"] == "self" and row["kind"] == "bug"
    assert row["text"] == "[tool] read_file: file not found: /home/x/a.txt"
    assert row.get("evidence") == {"tool": "read_file"}


def test_the_second_time_is_a_count_not_a_row():
    """source: spec proposals/buglog.md B2 gate (twice is one row: the error's first line with numbers, hashes and paths folded)"""
    a = bs.file_self("tool", "read_file", "file not found: /home/x/a.txt")
    b = bs.file_self("tool", "read_file", "file not found: /srv/y/b.txt")
    assert a["id"] == b["id"] and int(b["count"]) == 2
    assert len(buglog.list_rows()) == 1


def test_a_storm_stops_at_the_daily_cap(monkeypatch):
    """source: spec proposals/buglog.md decision 5 (a per-day cap so a storm is bounded)"""
    monkeypatch.setattr(bs, "DAILY_CAP", 3)
    for i in range(10):
        bs.file_self("tool", f"tool_{chr(97 + i)}", "boom")
    assert len(buglog.list_rows()) == 3


def test_the_owners_dismissal_is_a_note():
    """source: spec proposals/buglog.md decision 5 (the owner's [n] files kind note, not bug: a dismissal is a judgment, not a failure)"""
    assert bs.file_self("shell", "dismissed a suggested command", "rm -rf build",
                        kind="note")["kind"] == "note"


def test_a_filer_never_breaks_its_host(monkeypatch):
    """source: invariant a self-filer that fails returns None and never raises into the turn, the job or the tool"""
    monkeypatch.setattr(buglog, "add", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert bs.file_self("turn", "the turn failed", "boom") is None


def test_the_switch_turns_it_off(monkeypatch):
    """source: spec proposals/buglog.md decision 4 (a switch that is off means no capture)"""
    monkeypatch.setattr(bs, "enabled", lambda: False)
    assert bs.file_self("turn", "the turn failed", "boom") is None
    assert buglog.list_rows() == []


def test_a_failed_turn_files_and_still_raises(monkeypatch):
    """source: spec proposals/buglog.md B2 (a failed turn files a draft)"""
    from types import SimpleNamespace as NS

    from xlii.agent import Agent

    agent = Agent.__new__(Agent)
    agent.project = NS(name="proj")
    agent.session = NS(freeball_restore=None)
    agent._tier_turn_backend = None
    monkeypatch.setattr(Agent, "_run_turn_body",
                        lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("model said no")))
    with pytest.raises(RuntimeError):
        agent.run_turn("hi")
    [row] = buglog.list_rows()
    assert row["text"] == "[turn] the turn failed: RuntimeError: model said no"
    assert row["project"] == "proj"


def test_a_failed_job_files_with_its_id():
    """source: spec proposals/buglog.md B2 (the job board's on_complete for error; evidence by reference)"""
    from xlii.jobs import JobRegistry

    board = JobRegistry()
    jid = board.adopt("task", "nightly-sync", notify=False)
    board.finish(jid, error="exit 3: remote refused")
    [row] = buglog.list_rows()
    assert row["text"].startswith("[job] nightly-sync: exit 3")
    assert row["evidence"] == {"job": jid}


def test_a_row_the_collector_explains_carries_its_command():
    """source: spec proposals/buglog.md B3 gate (a row the collector covers is paired and carries the exact command)"""
    from types import SimpleNamespace as NS

    from xlii.buglog_doctor import pair_rows

    row = bs.file_self("turn", "the turn failed", "MissingCredentials: management key not set in the vault")
    finding = NS(severity="bad", message="xAI management key not set",
                 runnable_fix="", fix="xlii auth mgmt set")
    unrelated = NS(severity="warn", message="journal daemon not running", runnable_fix="", fix="x")
    assert pair_rows([unrelated, finding]) == [(row["id"], "xAI management key not set")]
    got = buglog.get(row["id"])
    assert got["command"] == "xlii auth mgmt set"
    assert pair_rows([finding]) == []                   # paired once


def test_a_red_gate_files_once_per_run(tmp_path):
    """source: spec proposals/buglog.md B2 (the gate marker and log: a red gate files a draft)"""
    from xlii.buglog_doctor import file_red_gate

    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "pr-gate.log").write_text(
        "▶ pytest\nFAILED tests/test_x.py::test_y - AssertionError\n"
        "✗ pr-gate FAILED at: pytest   (full log: …)\n")
    row = file_red_gate(tmp_path)
    assert row["text"] == "[gate] red gate at pytest: tests/test_x.py::test_y"
    assert row["evidence"]["failed"] == ["tests/test_x.py::test_y"]
    assert file_red_gate(tmp_path) is None              # the same run is not filed twice


def test_the_house_brief_names_the_newest_row():
    """source: spec proposals/buglog.md B3 gate (the [house] brief names the newest row)"""
    from xlii.buglog_doctor import newest_line

    bs.file_self("tool", "grep", "bad regex")
    bs.file_self("watch", "source edgar", "HTTP 503")
    assert newest_line().startswith("newest: ") and "[watch] source edgar: HTTP 503" in newest_line()


def _paired(cmd):
    row = bs.file_self("turn", "the turn failed", "x")
    buglog.set_fields(row["id"], {"paired": "a finding", "command": cmd})
    return row["id"]


def test_fix_runs_a_whitelisted_paired_command_on_yes_and_closes_the_row(monkeypatch):
    """source: spec proposals/buglog.md B5 gate (approve closes a whitelist row with its outcome; nothing runs without the owner's word)"""
    from xlii.repl_cmds import buglog as cmd

    rid = _paired("xlii auth mgmt set")
    ran = []
    monkeypatch.setattr("xlii.doctor.is_runnable_fix", lambda f: True)
    monkeypatch.setattr("xlii.doctor.apply_doctor_fix", lambda f, **k: ran.append(f) or "done")
    monkeypatch.setattr("xlii.ui.confirm", lambda q: False)
    ok, text = cmd.buglog_line(f"/buglog fix {rid}")
    assert ok and "nothing ran" in text and ran == []
    monkeypatch.setattr("xlii.ui.confirm", lambda q: True)
    ok, text = cmd.buglog_line(f"/buglog fix {rid}")
    assert ok and ran == ["xlii auth mgmt set"]
    row = buglog.get(rid)
    assert row["status"] == "closed" and "fixed by `xlii auth mgmt set`" in row["outcome"]


def test_a_fix_off_the_whitelist_never_runs(monkeypatch):
    """source: spec proposals/buglog.md decision 9 (an install-sick row rides Doctor's whitelisted command; codebase edits never run)"""
    from xlii.repl_cmds import buglog as cmd

    rid = _paired("sudo rm -rf /var/cache")
    monkeypatch.setattr("xlii.doctor.apply_doctor_fix",
                        lambda f, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    ok, text = cmd.buglog_line(f"/buglog fix {rid}")
    assert not ok and "a step for you" in text
    assert buglog.get(rid)["status"] == "draft"
