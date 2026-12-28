"""A closed bug becomes troubleshooting help (proposals/buglog.md B6)."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from xlii import buglog as B
from xlii import buglog_graduate as G

TOPIC = """# Troubleshooting

## Sync & Collections

| Symptom | Fix |
| --- | --- |
| Sync: "Empty stream received" | 0-byte files are skipped. |

## In-session help

- `/howto troubleshoot` — re-attach this guide.
"""


@pytest.fixture
def book(tmp_path, monkeypatch):
    base = tmp_path / "buglog"
    monkeypatch.setattr(B, "buglog_dir", lambda: base)
    return base


def _closed_bug(book, text="sync hangs forever on a wedged socket", outcome="restarted the sync with a timeout"):
    r = B.add(text, kind="bug", filer="owner", base=book)
    B.close(r["id"], outcome=outcome, base=book)
    return r["id"]


def test_a_graduated_row_is_found_by_the_next_howto_fix(book, monkeypatch):
    """source: spec proposals/buglog.md B6 gate (a graduated row is found by the next /howto fix for that symptom)"""
    from xlii.repl_cmds import howto

    rid = _closed_bug(book)
    ok, msg = G.graduate(rid)
    assert ok and "graduated" in msg
    monkeypatch.setattr(howto, "_run_doctor", lambda: None)
    filed = []
    monkeypatch.setattr("xlii.buglog_self.file_self", lambda *a, **k: filed.append(a))
    out = io.StringIO()
    ctx = {"console": Console(file=out, width=200, color_system=None)}
    assert howto._howto_fix(ctx, "sync hangs on a socket") is True
    text = out.getvalue()
    assert rid in text and "restarted the sync with a timeout" in text
    assert not filed                       # found: no "/howto fix found no fix" draft


def test_only_a_closed_bug_with_an_outcome_graduates(book):
    """source: spec proposals/buglog.md B6 (drafts a page from a closed bug and its fix)"""
    open_id = B.add("the tab button did nothing", filer="owner", base=book)["id"]
    ok, msg = G.graduate(open_id, base=book)
    assert not ok and f"/buglog close {open_id}" in msg
    bare = B.add("menu flickers", filer="owner", base=book)["id"]
    B.close(bare, base=book)
    assert not G.graduate(bare, base=book)[0]
    note = B.add("try the hub on the right", kind="note", filer="owner", base=book)["id"]
    B.close(note, outcome="tried it", base=book)
    assert not G.graduate(note, base=book)[0]
    assert not G.graduated_dir(book).exists() or not list(G.graduated_dir(book).iterdir())


def test_a_page_never_carries_a_secret(book):
    """source: invariant every text layer that leaves the book passes redact_secrets first"""
    rid = _closed_bug(book, text="auth fails with key xai-AbCdEf0123456789AbCdEf0123456789xyz",
                      outcome="set XAI_API_KEY=sk-ant-AbCdEf0123456789AbCdEf012345 in the vault")
    assert G.graduate(rid, base=book)[0]
    page = (G.graduated_dir(book) / f"{rid}.md").read_text()
    assert "AbCdEf0123456789" not in page


def test_a_different_symptom_does_not_find_the_page(book):
    """source: property find answers only when the page's symptom names most of the typed words"""
    rid = _closed_bug(book)
    G.graduate(rid, base=book)
    assert [p["id"] for p in G.find("sync hangs forever", base=book)] == [rid]
    assert G.find("the face renders blank", base=book) == []


def test_docs_flag_adds_one_row_under_from_the_buglog(book, tmp_path):
    """source: spec proposals/buglog.md B6 (the owner approves the docs change like any other)"""
    checkout = tmp_path / "co"
    topic = checkout / "docs" / "help" / "topics" / "troubleshooting.md"
    topic.parent.mkdir(parents=True)
    topic.write_text(TOPIC)
    rid = _closed_bug(book)
    ok, msg = G.graduate(rid, docs=True, base=book, checkout=checkout)
    assert ok and "From the buglog" in msg
    G.graduate(rid, docs=True, base=book, checkout=checkout)        # twice: still one row
    text = topic.read_text()
    assert text.count("sync hangs forever on a wedged socket") == 1
    assert text.index("## From the buglog") < text.index("## In-session help")
    ok, msg = G.graduate(rid, docs=True, base=book, checkout=None)
    assert ok and "not on a checkout" in msg


def test_the_slash_verb_graduates_by_id(book):
    """source: spec proposals/buglog.md B6 (/buglog graduate <id>)"""
    from xlii.repl_cmds.buglog import buglog_line

    rid = _closed_bug(book)
    ok, msg = buglog_line(f"/buglog graduate {rid}")
    assert ok and f"{rid} graduated" in msg
    ok, msg = buglog_line("/buglog graduate the whole team")       # no id: a bug is filed
    assert ok and "filed" in msg
