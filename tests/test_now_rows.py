"""The Now register as one file per track (scripts/now_rows.py)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("now_rows", REPO / "scripts" / "now_rows.py")
nr = importlib.util.module_from_spec(_spec)
sys.modules["now_rows"] = nr
_spec.loader.exec_module(nr)

ROW = "| **{t}** | **BUILT** ({d}) | where |"


def _entry(root: Path, name: str, title: str, date: str) -> None:
    folder = root / "proposals" / "now"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(nr.HEADER + "\n" + ROW.format(t=title, d=date) + "\n")


@pytest.mark.skipif(not (REPO / "proposals").is_dir(), reason="lab-only: a public snapshot carries no proposals/")
def test_the_repo_register_is_well_formed_and_the_readme_holds_no_row():
    """source: owner 2026-10-18 "do the readme row thing" — every PR's Now row conflicted with the next; a track is its own file"""
    assert nr.problems(REPO) == []
    assert len(nr.rows(REPO)) > 90
    sys.path.insert(0, str(REPO / "scripts"))
    import check_docs

    assert check_docs.check_now_register() == []


def test_rows_come_newest_first_and_grep_matches_whole_words(tmp_path):
    """source: invariant the register reads newest first by file name; a word filter matches whole words only"""
    _entry(tmp_path, "2026-10-01-old-thing.md", "Old thing", "2026-10-01")
    _entry(tmp_path, "2026-10-18-film-name.md", "Film name refused", "2026-10-18")
    _entry(tmp_path, "2026-10-09-filmstrip.md", "Filmstrip", "2026-10-09")
    assert [n for n, _r in nr.rows(tmp_path)] == [
        "2026-10-18-film-name.md", "2026-10-09-filmstrip.md", "2026-10-01-old-thing.md"]
    assert [n for n, _r in nr.matching({"FILM"}, tmp_path)] == ["2026-10-18-film-name.md"]
    assert nr.table(nr.matching({"film"}, tmp_path)).startswith(nr.HEADER + "\n| **Film name refused**")


def test_a_malformed_entry_or_a_row_back_in_the_readme_is_named(tmp_path, monkeypatch):
    """source: invariant check_docs refuses a misnamed or multi-row register file, and a row put back under the README's Now"""
    _entry(tmp_path, "2026-10-18-good.md", "Good", "2026-10-18")
    folder = tmp_path / "proposals" / "now"
    (folder / "Bad Name.md").write_text(nr.HEADER + "\n" + ROW.format(t="x", d="d") + "\n")
    (folder / "2026-10-18-two.md").write_text(nr.HEADER + "\n" + ROW.format(t="a", d="d") + "\n" + ROW.format(t="b", d="d") + "\n")
    (folder / "2026-10-18-nohead.md").write_text(ROW.format(t="c", d="d") + "\n")
    bad = nr.problems(tmp_path)
    assert any("Bad Name.md: not named" in b for b in bad)
    assert any("2026-10-18-two.md: must hold exactly one row" in b for b in bad)
    assert any("2026-10-18-nohead.md: must start with the table header" in b for b in bad)
    assert not any("2026-10-18-good.md" in b for b in bad)
    sys.path.insert(0, str(REPO / "scripts"))
    import check_docs

    (tmp_path / "proposals" / "README.md").write_text("# P\n\n## Now\n\n" + nr.HEADER + "\n" + ROW.format(t="Back", d="d") + "\n\n## Later\n")
    for f in list(folder.iterdir()):
        if f.name != "2026-10-18-good.md":
            f.unlink()
    monkeypatch.setattr(check_docs, "ROOT", tmp_path)
    errs = check_docs.check_now_register()
    assert errs == ["proposals/README.md: a row under ## Now — a track is its own file in "
                    "proposals/now/<date>-<slug>.md (scripts/now_rows.py)"]
