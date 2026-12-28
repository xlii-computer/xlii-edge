"""The stuck pill (owner 2026-10-25: "after 264 seconds.. logically buglog is
an option … a promote to buglog button could be produced or generated as a
pill")."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from xlii import buglog as B
from xlii import turn_signals as TS
from xlii.worker_agent import STARVED_SENTINEL


def test_the_turn_counts_the_signs_dj_showed():
    """source: live owner's desk 2026-10-24 (dj on the radio queue: read_file "path escapes project root" twice, glob and grep "(no matches)", a worker out of iterations, 264 s)"""
    s = TS.TurnSignals()
    assert s.reasons() == []
    s.tool("read_file", "tool raised: ValueError: path escapes project root", True)
    s.tool("read_file", "tool raised: ValueError: path escapes project root", True)
    for _ in range(3):
        s.tool("grep", "(no matches)", False)
    s.tool("dispatch_subagent", STARVED_SENTINEL, False)
    s.started -= TS.STUCK_AFTER_S + 5
    reasons = s.reasons()
    assert "read_file failed 2 times" in reasons
    assert "3 searches in a row found nothing" in reasons
    assert "a worker ran out of iterations" in reasons
    assert any(r.startswith("running ") for r in reasons)


def test_a_search_that_finds_something_resets_the_streak_and_one_error_is_not_trouble():
    """source: invariant the pill names trouble, not one miss — one failed tool or two empty searches say nothing"""
    s = TS.TurnSignals()
    s.tool("glob", "(no matches)", False)
    s.tool("glob", "(no matches)", False)
    s.tool("grep", "xlii/radio.py:12: def now", False)
    s.tool("glob", "(no matches)", False)
    s.tool("bash", "exit 1", True)
    assert s.reasons() == []


class _Face:
    """The mixin on a bare host: what it sends, a turn on screen, Stop."""

    def __init__(self, signals):
        from xlii.serve_face.stuck_mixin import FaceStuckMixin

        self.sent: list[dict] = []
        self.stopped = 0
        host = self

        class Host(FaceStuckMixin):
            def send(self, ev):
                host.sent.append(ev)

            def _screen_seat_turn(self):
                return NS(seat="dj", agent=NS(turn_signals=signals))

            def cancel(self):
                host.stopped += 1

        self.face = Host()
        self.face.state = NS(project=NS(name="home"))


def _stuck_signals(**kw):
    s = TS.TurnSignals()
    s.tool("read_file", "boom", True)
    s.tool("read_file", "boom", True)
    return s


def test_the_pill_comes_once_per_new_sign_and_counts_up():
    """source: owner 2026-10-25 "pill needs to disappear after it passes tho. unless more buglogs are needed.. but then maybe add a counter (buglog #)" """
    s = _stuck_signals()
    f = _Face(s)
    assert f.face._stuck_tick(force=True)
    assert f.sent[-1]["type"] == "turn_stuck" and f.sent[-1]["n"] == 1 and f.sent[-1]["seat"] == "dj"
    assert not f.face._stuck_tick(force=True)                  # the same sign: no second pill
    s.started -= TS.STUCK_AFTER_S + 1
    assert f.face._stuck_tick(force=True) and f.sent[-1]["n"] == 2   # a new sign: buglog #2
    s.started -= 200
    assert not f.face._stuck_tick(force=True)                  # more time is the same sign


def test_a_new_turn_starts_the_count_over():
    """source: invariant the pill's count belongs to one turn — the next turn starts at buglog #1"""
    f = _Face(_stuck_signals())
    f.face._stuck_tick(force=True)
    f.face._screen_seat_turn = lambda: NS(seat="dj", agent=NS(turn_signals=_stuck_signals()))
    assert f.face._stuck_tick(force=True) and f.sent[-1]["n"] == 1


@pytest.fixture
def book(tmp_path, monkeypatch):
    base = tmp_path / "buglog"
    monkeypatch.setattr(B, "buglog_dir", lambda: base)
    return base


def test_file_and_keep_going_files_the_owners_report_and_leaves_the_turn(book):
    """source: owner 2026-10-25 "do you want to stop yes/no/file-con? … maybe its learniing something, genuinely.. and either way its feed back" """
    f = _Face(_stuck_signals())
    row = f.face.handle_stuck_answer({"type": "stuck_answer", "choice": "file", "seat": "dj"})
    assert row is not None and row["filer"] == "owner" and row["status"] == "kept"
    assert row["text"].startswith("[stuck] dj: read_file failed 2 times")
    got = B.get(row["id"])
    assert got["evidence"]["errors"] == {"read_file": 2} and got["evidence"]["stopped"] is False
    assert f.stopped == 0
    assert f.sent[-1]["text"].endswith("dj looked stuck — the turn keeps going")


def test_stop_and_file_stops_the_turn_and_not_now_files_nothing(book):
    """source: owner 2026-10-25 "a click on file the bug, means 'do you want to stop yes/no/file-con?'" """
    f = _Face(_stuck_signals())
    row = f.face.handle_stuck_answer({"choice": "stop", "seat": "dj"})
    assert row is not None and B.get(row["id"])["evidence"]["stopped"] is True and f.stopped == 1
    n = len(B.list_rows())
    assert f.face.handle_stuck_answer({"choice": "cancel"}) is None and len(B.list_rows()) == n


def test_a_glass_face_with_a_full_grant_may_answer_and_a_preview_may_not():
    """source: invariant the stuck answer reaches what Stop reaches — a full grant's owner, never a preview"""
    from xlii.serve_face.glass import glass_verb_allowed

    assert glass_verb_allowed("stuck_answer", mode="full")[0]
    assert not glass_verb_allowed("stuck_answer", mode="preview")[0]


def test_a_real_turn_counts_its_own_tool_errors(tmp_path, monkeypatch):
    """source: invariant the pill's counts come from the turn's own tool results, counted by code — a fresh count every turn"""
    from tests.helpers import make_agent, script_iterations

    monkeypatch.setattr("xlii.buglog_self.file_self", lambda *a, **k: None)
    agent = make_agent(tmp_path)
    script_iterations(agent, ("looking", [("read_file", {"path": "nope-1.txt"}),
                                          ("read_file", {"path": "nope-2.txt"})]), ("done", None))
    agent.run_turn("find it")
    assert agent.turn_signals.errors.get("read_file") == 2
    assert "read_file failed 2 times" in agent.turn_signals.reasons()
    script_iterations(agent, ("ok", None))
    agent.run_turn("again")
    assert agent.turn_signals.errors == {}
