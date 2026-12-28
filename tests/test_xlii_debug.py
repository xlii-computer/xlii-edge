"""Debug mode, /xlii-debug (owner 2026-10-25), and /buglog file — the report
that goes to the separate xlii-reports repo."""

from __future__ import annotations

import urllib.parse
from types import SimpleNamespace as NS

import pytest

from xlii import xlii_debug


@pytest.fixture(autouse=True)
def _off():
    xlii_debug.set_on(False)
    yield
    xlii_debug.set_on(False)


def test_debug_mode_tells_the_brain_a_repeat_is_a_fresh_retest(tmp_path):
    """source: owner 2026-10-25 "a debug mode would force all commands as new. basically. force it make it. but not necessarily unaware of history" """
    from tests.helpers import make_agent, script_iterations

    agent = make_agent(tmp_path)
    seen: list = []
    script_iterations(agent, ("ok", None))
    real = agent._stream_orchestrator_iteration

    def spy(*a, **kw):
        seen.append(agent.history[0]["content"])
        return real(*a, **kw)

    agent._stream_orchestrator_iteration = spy
    agent.run_turn("ask dj to play some sample artist")
    assert "[DEBUG MODE]" not in seen[-1]
    xlii_debug.set_on(True)
    script_iterations(agent, ("ok", None))
    real = agent._stream_orchestrator_iteration
    agent._stream_orchestrator_iteration = spy
    agent.run_turn("ask dj to play some sample artist")
    assert "A line that repeats an earlier one is a FRESH RETEST" in seen[-1]
    assert "Keep the history in view" in seen[-1]


def test_the_command_flips_it_for_this_sitting_only(monkeypatch):
    """source: owner 2026-10-25 ("a gui indicator … set in the options dropdown menu, last option maybe.. debug mode on/off") — and a sitting switch, never config"""
    from xlii.repl_cmds.xlii_debug import _handler

    said: list = []
    ctx = {"console": NS(print=lambda t: said.append(t))}
    _handler("/xlii-debug", ctx)
    assert xlii_debug.on() and "debug mode is ON for this sitting" in said[-1]
    _handler("/xlii-debug off", ctx)
    assert not xlii_debug.on() and "debug mode is off" in said[-1]
    _handler("/xlii-debug maybe", ctx)
    assert not xlii_debug.on() and said[-1].startswith("usage: /xlii-debug")
    from xlii.config import GlobalConfig

    assert not hasattr(GlobalConfig(), "xlii_debug")


def test_a_failure_in_debug_mode_is_filed_and_named_with_the_command_that_sends_it(tmp_path, monkeypatch):
    """source: owner 2026-10-25 ("and also maybe offer buglog forwarding faster in some cases") — the self-filed draft is named at the end of the turn"""
    from tests.helpers import make_agent, script_iterations
    from xlii import buglog as B

    monkeypatch.setattr(B, "buglog_dir", lambda: tmp_path / "book")
    xlii_debug.set_on(True)
    agent = make_agent(tmp_path)
    notes: list = []
    agent.turn_note_sink = notes.append
    script_iterations(agent, ("looking", [("read_file", {"path": "nope.txt"})]), ("done", None))
    agent.run_turn("read nope.txt")
    rows = B.list_rows()
    assert rows and rows[0]["filer"] == "self"
    assert notes and notes[-1].startswith(f"debug: filed {rows[0]['id']} in the buglog — /buglog file {rows[0]['id']}")
    xlii_debug.set_on(False)
    notes.clear()
    script_iterations(agent, ("looking", [("read_file", {"path": "nope2.txt"})]), ("done", None))
    agent.run_turn("read nope2.txt")
    assert not any(n.startswith("debug:") for n in notes)                # off: no note


def test_the_face_knows_it_and_it_works_while_a_seat_is_busy(tmp_path):
    """source: owner 2026-10-25 "we need an gui indicator that test or debug mode is one also" """
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer
    from xlii.serve_face.input_mixin import _ALLOWED_WHILE_AGENT_SLASH_TOKENS as allowed

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    assert server.chrome_state()["xlii_debug"] is False
    xlii_debug.set_on(True)
    assert server.chrome_state()["xlii_debug"] is True
    assert "xlii-debug" in allowed


def test_buglog_file_shows_the_report_and_a_link_to_the_separate_reports_repo(tmp_path, monkeypatch):
    """source: owner 2026-10-25 ("i dont want the xlii repo. i want it separate … the bug report will get sent with xlii information since we have versions and astrolicial signs for pure vs changed versions")"""
    from xlii import buglog as B
    from xlii.repl_cmds.buglog import buglog_line

    monkeypatch.setattr(B, "buglog_dir", lambda: tmp_path / "book")
    row = B.add("the radio page shows only the player", kind="bug", filer="owner")
    ok, text = buglog_line(f"/buglog file {row['id']}")
    assert ok and text.splitlines()[0].startswith("xlii ") and " · install " in text.splitlines()[0]
    url = text.strip().splitlines()[-1]
    parts = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qs(parts.query)
    assert parts.netloc == "github.com" and parts.path == "/xlii-computer/xlii-reports/issues/new"
    assert q["template"] == ["buglog.yml"] and q["labels"] == ["bug,buglog"]
    assert "the radio page shows only the player" in q["report"][0] and q["report"][0].startswith("xlii ")
    assert "xlii sends nothing" in text


def test_a_long_report_is_cut_to_fit_the_link_and_secrets_never_ride_it(tmp_path, monkeypatch):
    """source: invariant a pre-filled link a browser takes whole, redacted like the export — the rest is one command away"""
    from xlii import buglog as B

    monkeypatch.setattr(B, "buglog_dir", lambda: tmp_path / "book")
    key = "xai-" + "Ab3" * 20
    row = B.add("boom " + key, kind="bug", filer="owner", attachments={"tape": "detail " * 3000})
    rep = B.report_for(row["id"])
    assert rep["cut"] and len(rep["url"]) <= B.URL_MAX and key not in rep["url"] and key not in rep["report"]
    assert "xlii buglog export" in urllib.parse.unquote_plus(rep["url"])


def test_the_debug_marker_scan_ignores_the_command_named_in_prose(tmp_path):
    """source: invariant /debug's exit gate finds instrumentation comments only — a doc naming /xlii-debug is no leftover"""
    from xlii.debug_mode import find_debug_markers

    (tmp_path / "a.py").write_text("x = 1  # xlii-debug\n")
    (tmp_path / "b.md").write_text("Run `/xlii-debug on` to slip into debug mode.\n")
    (tmp_path / "c.js").write_text("log(1); // xlii-debug\n")
    assert [h[0] for h in find_debug_markers(tmp_path)] == ["a.py", "c.js"]
