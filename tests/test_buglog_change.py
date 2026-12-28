"""A change rides a buglog report to xlii-reports as an issue, not a pull
request (owner, 2026-11-02): ``/buglog file <id> --with <path>…``."""

from __future__ import annotations

import subprocess
import urllib.parse
from pathlib import Path

import pytest

from xlii import buglog as B
from xlii.buglog_change import FILE_MAX, change_for, changes_for

STOCK_TASK = "ci-workflow-audit"


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "buglog_dir", lambda: tmp_path / "book")
    return tmp_path


def _query(url: str) -> dict[str, list[str]]:
    parts = urllib.parse.urlsplit(url)
    assert parts.netloc == "github.com" and parts.path == "/xlii-computer/xlii-reports/issues/new"
    return urllib.parse.parse_qs(parts.query)


def _shadow_task(tmp_path: Path) -> Path:
    from xlii.tasks.store import stock_tasks_dir

    stock = (stock_tasks_dir() / f"{STOCK_TASK}.toml").read_text(encoding="utf-8")
    p = tmp_path / "cfg" / "tasks" / f"{STOCK_TASK}.toml"
    p.parent.mkdir(parents=True)
    p.write_text(stock + "\n# a line the owner added\n", encoding="utf-8")
    return p


def test_a_shadowing_task_rides_the_issue_as_a_diff_against_its_stock_copy(book):
    """source: owner 2026-11-02 "so. maybe an issue is better than a PR?" """
    row = B.add("the ci audit task skips the weekly workflow", kind="bug", filer="owner")
    changes, err = changes_for([str(_shadow_task(book))])
    assert not err and changes[0].kind == "diff"
    assert changes[0].lands == f"xlii/stock_tasks/{STOCK_TASK}.toml"
    rep = B.report_for(row["id"], changes=changes)
    q = _query(rep["url"])
    assert q["template"] == ["change.yml"] and q["labels"] == ["buglog,change"]
    assert "the ci audit task skips the weekly workflow" in q["report"][0]
    assert f"+++ b/xlii/stock_tasks/{STOCK_TASK}.toml" in q["change"][0]
    assert "+# a line the owner added" in q["change"][0]
    assert q["where"] == [f"xlii/stock_tasks/{STOCK_TASK}.toml"]
    assert "### The change" in rep["report"] and not rep["cut"]


def test_a_report_without_a_change_keeps_the_buglog_form(book):
    """source: invariant /buglog file with no --with files exactly what it filed before the change road"""
    row = B.add("the radio page shows only the player", kind="bug", filer="owner")
    rep = B.report_for(row["id"])
    q = _query(rep["url"])
    assert q["template"] == ["buglog.yml"] and "change" not in q and "### The change" not in rep["report"]


def test_a_card_with_no_stock_twin_goes_whole_with_the_folder_it_would_ship_in(book):
    """source: spec proposals/now/2026-11-02-buglog-file-with.md"""
    card = book / "cfg" / "plugins" / "my-weather-card.md"
    card.parent.mkdir(parents=True)
    card.write_text("# weather\n\nprobe.binary: curl\n", encoding="utf-8")
    ch, err = change_for(card)
    assert not err and ch.kind == "new" and ch.lands == "xlii/stock_plugins/my-weather-card.md"
    assert ch.text == "# weather\n\nprobe.binary: curl\n"
    skill = book / "cfg" / "skills" / "evidence-led-investigation" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: evidence-led-investigation\n---\nmine\n", encoding="utf-8")
    ch, _ = change_for(skill)
    assert ch.kind == "diff" and ch.lands == "xlii/stock_skills/evidence-led-investigation/SKILL.md"
    loose = book / "notes.txt"
    loose.write_text("a seat charter I rewrote\n", encoding="utf-8")
    ch, _ = change_for(loose)
    assert ch.kind == "new" and ch.lands == ""


def test_secrets_in_a_change_never_ride_the_link(book):
    """source: invariant a change leaves the box redacted like the export, and the spans are counted"""
    key = "xai-" + "Ab3" * 20
    card = book / "cfg" / "plugins" / "leaky.md"
    card.parent.mkdir(parents=True)
    card.write_text(f"# leaky\n\napi_key = {key}\n", encoding="utf-8")
    row = B.add("a card that leaks", kind="bug", filer="owner")
    changes, _ = changes_for([str(card)])
    rep = B.report_for(row["id"], changes=changes)
    assert key not in rep["url"] and key not in rep["report"] and rep["spans"] >= 1
    assert "[redacted]" in urllib.parse.unquote_plus(rep["url"])


def test_a_path_that_is_not_a_text_change_is_refused_by_name_and_nothing_half_rides(book):
    """source: invariant a report never carries half of what the owner named"""
    good = book / "cfg" / "plugins" / "fine.md"
    good.parent.mkdir(parents=True)
    good.write_text("# fine\n", encoding="utf-8")
    (book / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe\x00")
    (book / "big.md").write_text("x" * (FILE_MAX + 1), encoding="utf-8")
    same = book / "cfg" / "tasks" / f"{STOCK_TASK}.toml"
    same.parent.mkdir(parents=True)
    from xlii.tasks.store import stock_tasks_dir

    same.write_text((stock_tasks_dir() / f"{STOCK_TASK}.toml").read_text(encoding="utf-8"), encoding="utf-8")
    for bad, why in ((book / "nope.md", "no such file"), (book / "cfg", "not a file"),
                     (book / "pic.png", "not a text file"), (book / "big.md", "kB"),
                     (same, "nothing changed")):
        changes, err = changes_for([str(good), str(bad)])
        assert changes == [] and why in err and str(bad) in err


def test_a_change_too_long_for_the_link_goes_by_name_never_cut_in_half(book):
    """source: invariant a diff cut in half applies to nothing — the whole change is one command away"""
    card = book / "cfg" / "plugins" / "long.md"
    card.parent.mkdir(parents=True)
    card.write_text("".join(f"line {i} of a long card\n" for i in range(600)), encoding="utf-8")
    row = B.add("a long card", kind="bug", filer="owner")
    changes, _ = changes_for([str(card)])
    rep = B.report_for(row["id"], changes=changes)
    q = _query(rep["url"])
    assert rep["cut"] and len(rep["url"]) <= B.URL_MAX
    assert "line 0 of a long card" not in q["change"][0]
    assert f"xlii buglog export {row['id']} --with {card}" in q["change"][0]
    assert "line 599 of a long card" in rep["report"]           # shown whole before the link


def test_a_file_in_a_checkout_is_measured_against_head(book):
    """source: invariant on a checkout the change is the working file against the commit it came from"""
    root = book / "checkout"
    (root / "xlii").mkdir(parents=True)
    (root / "xlii" / "__init__.py").write_text("", encoding="utf-8")
    f = root / "xlii" / "thing.py"
    f.write_text("a = 1\n", encoding="utf-8")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git[:3], "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    f.write_text("a = 2\n", encoding="utf-8")
    ch, err = change_for(f)
    assert not err and ch.kind == "diff" and ch.lands == "xlii/thing.py"
    assert "-a = 1\n+a = 2\n" in ch.text


def test_the_row_keeps_where_it_went(book):
    """source: invariant after the owner submits, the row names the issue it became; a pull request stays a pull request"""
    from xlii.buglog_road import link

    row = B.add("the tab button did nothing", kind="bug", filer="owner")
    ok, text = link(row["id"], "https://github.com/xlii-computer/xlii-reports/issues/7")
    assert ok and "(the issue)" in text
    got = B.get(row["id"])
    assert got["issue"].endswith("/issues/7") and "pr" not in got
    assert "filed: https://github.com/xlii-computer/xlii-reports/issues/7" in B.render_row(got)
    link(row["id"], "https://github.com/xlii-computer/xlii/pull/12")
    assert B.get(row["id"])["pr"].endswith("/pull/12")


def test_the_slash_and_the_shell_take_with(book, capsys):
    """source: owner 2026-11-02 "ok go ahead and build it" — /buglog file <id> --with <path>… and xlii buglog file|export --with"""
    import argparse

    from xlii.cmds.buglog import cmd_buglog_export, cmd_buglog_file
    from xlii.repl_cmds.buglog import buglog_line

    path = _shadow_task(book)
    row = B.add("the ci audit task skips the weekly workflow", kind="bug", filer="owner")
    ok, text = buglog_line(f"/buglog file {row['id']} --with {path}")
    assert ok and "### The change" in text and "template=change.yml" in text.splitlines()[-1]
    assert f"/buglog link {row['id']}" in text
    ok, text = buglog_line(f"/buglog export {row['id']} --with {path}")
    assert ok and "+# a line the owner added" in text and text.rstrip().endswith("spans")
    ok, text = buglog_line(f"/buglog file {row['id']} with {path}")
    assert not ok and text.startswith("usage: /buglog file <id> [--with")
    assert cmd_buglog_file(argparse.Namespace(id=row["id"], with_paths=[str(path)], open=False)) == 0
    assert "template=change.yml" in capsys.readouterr().out
    assert cmd_buglog_export(argparse.Namespace(id=row["id"], with_paths=[str(book / "nope")])) == 1
    assert "no such file" in capsys.readouterr().err
