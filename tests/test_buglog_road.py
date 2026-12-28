"""The code road: Howie's "bug" on a row → the owner's goal → a writer's pull
request, linked back (proposals/buglog.md B5, code half)."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from xlii import buglog as B
from xlii import buglog_road as road
from xlii.inbox import list_inbox, parse_inbox_item

REPO = Path(__file__).resolve().parent.parent

SHAPE = '''
def test_shape_thing():
    """source: shape"""
    assert True
'''
INVARIANT = '''
def test_never_breaks():
    """source: invariant it never breaks"""
    assert True
'''


@pytest.fixture
def book(tmp_path, monkeypatch):
    base = tmp_path / "buglog"
    monkeypatch.setattr(B, "buglog_dir", lambda: base)
    return base


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "co"
    (root / "tests").mkdir(parents=True)
    (root / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "list_tests.py", root / "scripts" / "list_tests.py")
    (root / "tests" / "test_a.py").write_text(SHAPE)
    (root / "tests" / "test_b.py").write_text(INVARIANT)
    monkeypatch.setattr("xlii.buglog_squad.checkout_root", lambda: root)
    return root


def _row(text="the destroy aim wiped the throne"):
    return B.add(text, filer="owner")["id"]


def test_a_shape_echo_row_cannot_enqueue_the_goal(book, tree):
    """source: spec proposals/buglog.md B5 gate (a shape-echo row cannot enqueue the goal)"""
    rid = _row()
    ok, _ = road.record_finding(rid, verdict="bug", node="tests/test_a.py::test_shape_thing")
    assert ok
    ok, msg = road.enqueue_goal(rid)
    assert not ok and "shape test" in msg
    assert list_inbox(tree / ".xlii") == []


def test_an_invariant_row_enqueues_only_after_howies_finding(book, tree):
    """source: spec proposals/buglog.md B5 gate (an invariant row can, and only after Howie's finding is on the row)"""
    rid = _row()
    ok, msg = road.enqueue_goal(rid)
    assert not ok and "finding is not on" in msg
    road.record_finding(rid, verdict="bug", node="tests/test_b.py::test_never_breaks",
                        why="the throne is never part of a node's destroy")
    ok, msg = road.enqueue_goal(rid)
    assert ok and "drain-inbox" in msg
    [goal] = list_inbox(tree / ".xlii")
    item = parse_inbox_item(goal)
    assert rid in item.goal and item.judges == ["tests"]
    assert item.test_command.endswith("tests/test_b.py::test_never_breaks")
    body = goal.read_text()
    assert f"buglog/{rid}" in body and f"xlii buglog link {rid}" in body
    assert B.get(rid)["goal"] == str(goal)
    assert road.enqueue_goal(rid)[1].startswith(f"buglog: {rid} is already queued")


def test_your_edit_is_nothing_for_a_writer(book, tree):
    """source: spec proposals/buglog.md decision 8 (Howie answers "your edit" or "a bug"; only a bug goes to a writer)"""
    rid = _row()
    road.record_finding(rid, verdict="your edit", node="tests/test_b.py::test_never_breaks")
    ok, msg = road.enqueue_goal(rid)
    assert not ok and "not a bug" in msg


def test_the_class_is_read_from_the_test_not_the_seat(book, tree):
    """source: invariant the class on a finding is the test's own source line, read by code — a seat cannot relabel a shape test"""
    rid = _row()
    road.record_finding(rid, verdict="bug", node="tests/test_a.py::test_shape_thing")
    assert B.get(rid)["finding"]["class"] == "shape"
    ok, msg = road.record_finding(rid, verdict="bug", node="tests/test_zz.py::test_nope")
    assert not ok and "not a test in this tree" in msg


def test_no_checkout_means_no_pull_request_and_the_row_says_so(book, tree, monkeypatch):
    """source: spec proposals/buglog.md B5 (no checkout means no pull request, and the row says so)"""
    rid = _row()
    road.record_finding(rid, verdict="bug", node="tests/test_b.py::test_never_breaks")
    monkeypatch.setattr("xlii.buglog_squad.checkout_root", lambda: None)
    ok, msg = road.enqueue_goal(rid)
    assert not ok and "no pull request" in msg
    assert "no pull request" in B.get(rid)["no_pr"]
    assert "no pull request" in B.render_row(B.get(rid))


def test_the_link_is_written_back_to_the_row(book, tree):
    """source: spec proposals/buglog.md B5 (the link is written back to the row)"""
    rid = _row()
    ok, _ = road.link(rid, "https://github.com/o/r/pull/7")
    assert ok and B.get(rid)["pr"] == "https://github.com/o/r/pull/7"
    assert B.get(rid)["status"] != "closed"
    assert not road.link(rid, "not a url")[0]


def test_only_howie_puts_a_finding_on_a_row(book, tree):
    """source: spec proposals/buglog.md decision 1 (Doctor holds the book, Howie reads it) + B5 (Howie's finding on the row)"""
    from xlii.tool_handlers.buglog import t_buglog

    rid = _row()
    args = {"op": "finding", "id": rid, "verdict": "bug", "node": "tests/test_b.py::test_never_breaks"}
    res = t_buglog(NS(book_seat="doctor", book_role="holder"), args)
    assert res.is_error and "Howie's" in res.content
    res = t_buglog(NS(book_seat="howie", book_role="reader"), args)
    assert not res.is_error and B.get(rid)["finding"]["by"] == "howie"


def test_the_goal_is_the_owners_word(book, tree):
    """source: spec proposals/buglog.md B5 gate (nothing runs without the owner's word)"""
    from xlii.repl_cmds.buglog import buglog_line

    rid = _row()
    road.record_finding(rid, verdict="bug", node="tests/test_b.py::test_never_breaks")
    assert list_inbox(tree / ".xlii") == []          # the finding alone queues nothing
    ok, msg = buglog_line(f"/buglog goal {rid}")
    assert ok and len(list_inbox(tree / ".xlii")) == 1
    ok, msg = buglog_line(f"/buglog link {rid} https://github.com/o/r/pull/8")
    assert ok and B.get(rid)["pr"].endswith("/8")
