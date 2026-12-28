"""Starter lint packs + shipped samples (2026-09-23): a preview of what lint
does, runnable with no key — a CNC program, a SQL migration, a deploy script,
a shop traveler; a clean and a flawed one each."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.lint import (
    Pack,
    _walk_artifact,
    lint,
    lint_text,
    parse_pack,
    resolve_sample,
    stock_samples,
)


@pytest.mark.parametrize("pid", ["gcode-spindle", "sql-migration",
                                 "shell-safety", "procedure-order"])
def test_every_starter_pack_passes_its_own_pack_check(pid):
    """source: shape"""
    from pathlib import Path

    import xlii

    raw = (Path(xlii.__file__).parent / "lint_packs" / f"{pid}.pack.md").read_text()
    assert lint_text(raw, comparison="pack-check", pack_id=pid) == []


@pytest.mark.parametrize("sample,want", [
    ("spindle-ok.nc", []),
    ("spindle-toolchange.nc", [("require.G01", "line 9")]),
    ("migration-ok.sql", []),
    ("migration-unsafe.sql", [("require.DELETE FROM", "line 5"),
                              ("require.DROP TABLE", "line 6")]),
    ("deploy-ok.sh", []),
    ("deploy-unsafe.sh", [("require.rm", "line 3")]),
    ("traveler-ok.proc.md", []),
    ("traveler-skip.proc.md", [("require.approve", "line 2")]),
])
def test_each_sample_shows_its_pack(sample, want):
    """source: shape"""
    assert [(f.rule_id, f.locator) for f in lint(f"sample:{sample}")] == want


def test_every_shipped_sample_is_covered_above():
    """source: shape"""
    assert set(stock_samples()) == {
        "spindle-ok.nc", "spindle-toolchange.nc", "migration-ok.sql",
        "migration-unsafe.sql", "deploy-ok.sh", "deploy-unsafe.sh",
        "traveler-ok.proc.md", "traveler-skip.proc.md"}


def test_suffixes_route_by_file_type(tmp_path):
    """source: spec proposals/lint.md (the starter packs and shipped samples)"""
    prog = tmp_path / "PART.NC"                       # shops shout their filenames
    prog.write_text("T1 M06\nG01 X1.0 F20.\n")
    assert [f.rule_id for f in lint(str(prog))] == ["require.G01"]
    mig = tmp_path / "0009.sql"
    mig.write_text("truncate audit_log;\n")
    assert [f.pack_id for f in lint(str(mig))] == ["sql-migration"]


def test_pack_declared_comments_are_skipped():
    """source: spec proposals/lint.md (the starter packs and shipped samples)"""
    pack = Pack(pack_id="p", kind="k", vocabulary=["go"], comments=["--", "("],
                state=[{"word": "ready", "persists": "r"}],
                requirements=[{"word": "go", "needs": "r"}])
    assert _walk_artifact("-- go\n(go later)\nready\ngo\n", pack) == []


def test_default_comment_prefix_is_unchanged():
    """source: shape"""
    pack = parse_pack("---\nid: x\nkind: k\nvocabulary: [go]\n---\n")
    assert pack.comments == ["#"] and pack.ignore_case is False


def test_ignore_case_is_the_packs_choice():
    """source: shape"""
    rules = dict(pack_id="p", kind="k", vocabulary=["DROP TABLE"],
                 requirements=[{"word": "DROP TABLE", "needs": "txn"}])
    assert _walk_artifact("drop table t;\n", Pack(**rules)) == []            # default: exact
    hits = _walk_artifact("drop table t;\n", Pack(**rules, ignore_case=True))
    assert [f.rule_id for f in hits] == ["require.DROP TABLE"]


def test_sample_prefix_only_rewrites_sample_paths():
    """source: invariant sample prefix only rewrites sample paths"""
    assert resolve_sample("/x/y.sql") == "/x/y.sql"
    assert resolve_sample("sample:spindle-ok.nc").endswith("lint_packs/samples/spindle-ok.nc")


def test_lint_tool_lists_samples():
    """source: shape"""
    import json

    from xlii.tool_handlers.lint import t_lint

    out = json.loads(t_lint(SimpleNamespace(), {"path": "samples"}).content)
    assert "spindle-toolchange.nc" in out["samples"] and "sample:<name>" in out["run"]


def test_newton_can_show_lint():
    """source: shape"""
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["newton"].role
    assert "lint path=samples" in role and "sample:<name>" in role
