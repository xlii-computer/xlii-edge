"""`xlii sync`'s delete-guard question must look like a question.

2026-10-23: two interactive syncs sat 15h and 2h on the 169-doc delete prompt —
the spinner kept animating "syncing project…" under it and the "[y/N]" hint
was eaten as Rich markup, so the run read as still working.
"""

from __future__ import annotations

import argparse
import io
import sys
from types import SimpleNamespace

from rich.console import Console

import xlii.storage_backend as storage_backend
import xlii.tools as tools
import xlii.tui as tui
from xlii.cmds.project import lifecycle
from xlii.sync import SyncStats


def _wire_sync(monkeypatch, tmp_path, ask):
    """cmd_sync over a fake project whose sync_project asks the delete question."""
    con = Console(file=io.StringIO(), force_terminal=True, width=120)
    statuses = []
    real_status = con.status

    def spy_status(*a, **k):
        s = real_status(*a, **k)
        statuses.append(s)
        return s

    monkeypatch.setattr(con, "status", spy_status)
    monkeypatch.setattr(lifecycle, "console", con)
    monkeypatch.setattr(lifecycle.GlobalConfig, "load", classmethod(lambda cls: SimpleNamespace()))
    monkeypatch.setattr(lifecycle.ProjectConfig, "load", classmethod(lambda cls, p: SimpleNamespace()))
    monkeypatch.setattr(storage_backend, "project_needs_xai_management", lambda p: False)
    monkeypatch.setattr(storage_backend, "throne_attach_pending", lambda p, c: False)
    monkeypatch.setattr(storage_backend, "project_storage_kind", lambda p: "collections")

    def fake_sync(clients, project, cfg, *, dry_run, confirm_deletes):
        ask["answer"] = confirm_deletes(["notes/a.md", "notes/b.md"])
        return SyncStats()

    monkeypatch.setattr(lifecycle, "sync_project", fake_sync)
    args = argparse.Namespace(path=str(tmp_path), dry_run=False)
    return con, statuses, args


def test_sync_spinner_stops_while_the_delete_question_waits(monkeypatch, tmp_path):
    """source: live 2026-10-23 xlii sync sat 15h + 2h on an unanswered delete prompt under a running spinner"""
    ask: dict = {}
    con, statuses, args = _wire_sync(monkeypatch, tmp_path, ask)
    spinning_at_ask = []

    def fake_confirm(text):
        spinning_at_ask.append(statuses[0]._live.is_started)
        return True

    monkeypatch.setattr(lifecycle, "confirm", fake_confirm)

    assert lifecycle.cmd_sync(args) == 0
    assert spinning_at_ask == [False]
    assert ask["answer"] is True
    assert statuses[0]._live.is_started is False  # the with-block closed it after


def test_sync_spinner_restarts_after_a_no(monkeypatch, tmp_path):
    """source: invariant the spinner resumes for the rest of the sync whatever the answer"""
    ask: dict = {}
    con, statuses, args = _wire_sync(monkeypatch, tmp_path, ask)
    restarted = []
    real_start = None

    def fake_confirm(text):
        nonlocal real_start
        real_start = statuses[0].start
        monkeypatch.setattr(statuses[0], "start", lambda: (restarted.append(True), real_start()))
        return False

    monkeypatch.setattr(lifecycle, "confirm", fake_confirm)

    assert lifecycle.cmd_sync(args) == 0
    assert ask["answer"] is False
    assert restarted == [True]


def test_console_prompt_keeps_the_answer_hint(monkeypatch):
    """source: live 2026-10-24 the delete prompt rendered "delete these from the collection?" with its [y/N] stripped as markup"""
    buf = io.StringIO()
    monkeypatch.setattr(tui, "console", Console(file=buf, force_terminal=False, width=200))
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    monkeypatch.setattr(tools, "_confirm", tools.stdin_confirm)   # the console path; a face test's dying wire may still own the hook

    assert tui.confirm("delete these from the collection? [y/N] ") is True
    assert "delete these from the collection? [y/N]" in buf.getvalue()


def test_console_prompt_keeps_multi_answer_hint_and_real_markup(monkeypatch):
    """source: shape"""
    buf = io.StringIO()
    monkeypatch.setattr(tui, "console", Console(file=buf, force_terminal=False, width=200))
    monkeypatch.setattr(sys, "stdin", io.StringIO("q\n"))
    monkeypatch.setattr(tools, "_confirm", tools.stdin_confirm)   # the console path; a face test's dying wire may still own the hook

    assert tui.prompt("run [cyan]xlii gc[/cyan]? [y/N/a=all/q=quit] ") == "q"
    assert "run xlii gc? [y/N/a=all/q=quit]" in buf.getvalue()
