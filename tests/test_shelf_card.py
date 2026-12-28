"""The shelf card and the turner seat (proposals/turner.md T0): a seat's own
shelf of manuals and programs is indexed, found by word and read by page, and
every answer names its file and page."""
from __future__ import annotations

import os

import pytest

from tests.test_instrument_scripts import _pdf_with_text  # a small PDF with a line of text per page

from xlii import instrument_run as ir
from xlii.instrument_scripts import shelf as SH
from xlii.plugin import Plugin, lint_plugins

MACRO = "\n".join(["O9010 (PROBE Z)", "#100=#5023 (MACHINE Z)", "G65 P9811 Z#100"]
                  + [f"N{i} G04 P0.1 (DWELL {i})" for i in range(4, 96)] + ["#500=#5063 (SKIP Z)", "M99"])


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throwaway home with turner's shelf: a three-page manual, a macro of 97 lines."""
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / ".xlii" / "agents" / "turner" / "shelf"
    (root / "haas-ngc-mill").mkdir(parents=True)
    (root / "my-macros").mkdir()
    _pdf_with_text(root / "haas-ngc-mill" / "Mill-Operators-Manual.pdf",
                   ["Introduction to the control", "G83 Normal Peck Drilling Canned Cycle Q peck depth",
                    "Setting 22 Canned Cycle Delta Z retract for G73"])
    (root / "my-macros" / "O9010-probe-z.nc").write_text(MACRO, encoding="utf-8")
    return root


def _run(*argv, capsys=None):
    code = SH.main(list(argv))
    out = capsys.readouterr() if capsys is not None else None
    return code, (out.out if out else ""), (out.err if out else "")


def _turner(verb, *rest, capsys):
    return _run(verb, "--seat", "turner", *rest, capsys=capsys)


def test_the_shelf_is_read_into_its_index_a_page_of_a_manual_and_forty_lines_of_a_program_at_a_time(home, capsys):
    """source: owner 2026-12-12 "i will upload cnc manuals to some specified folder and it can use those as sources for machine specific things and rules\""""
    code, out, _ = _turner("shelves", capsys=capsys)
    assert code == 0 and "2 files on 2 shelves; 2 not indexed yet" in out
    code, out, _ = _turner("index", capsys=capsys)
    assert code == 0 and out.splitlines()[0] == "indexed 2 files — the shelf holds 2 files, 6 pages and parts"
    assert "haas-ngc-mill/Mill-Operators-Manual.pdf: 3 pages" in out
    assert "my-macros/O9010-probe-z.nc: 3 parts of 40 lines" in out
    code, out, _ = _turner("index", capsys=capsys)
    assert out.splitlines()[0] == "nothing new to index — the shelf holds 2 files, 6 pages and parts"
    code, out, _ = _turner("shelves", capsys=capsys)
    assert out.splitlines() == ["2 files on 2 shelves", "haas-ngc-mill/Mill-Operators-Manual.pdf: 3 pages",
                                "my-macros/O9010-probe-z.nc: 3 parts"]
    assert sorted(p.name for p in home.iterdir()) == [".shelf-index.sqlite", "haas-ngc-mill", "my-macros"]


def test_find_answers_the_pages_that_hold_every_word_and_names_each_by_file_and_page(home, capsys):
    """source: spec proposals/turner.md T0 (every machine-specific statement cites the manual and page: find answers shelf/file p.N with a line of its text; a program is cited by its lines)"""
    _turner("index", capsys=capsys)
    code, out, _ = _turner("find", "--", "G83 peck", capsys=capsys)
    assert code == 0 and out.splitlines()[0].startswith("1 places hold all of: g83 peck")
    assert out.splitlines()[1].startswith("haas-ngc-mill/Mill-Operators-Manual.pdf p.2 — G83 Normal Peck Drilling")
    code, out, _ = _turner("find", "--", "canned cycle", capsys=capsys)
    assert sorted(line.split(" — ")[0] for line in out.splitlines()[1:]) == [
        "haas-ngc-mill/Mill-Operators-Manual.pdf p.2", "haas-ngc-mill/Mill-Operators-Manual.pdf p.3"]
    code, out, _ = _turner("find", "--", "5063", capsys=capsys)
    assert out.splitlines()[1].startswith("my-macros/O9010-probe-z.nc l.81-120 — ")
    code, out, _ = _turner("find", "--shelf", "my-macros", "--", "G83", capsys=capsys)
    assert out.startswith("nothing on the shelf holds all of: g83")
    code, out, _ = _turner("find", "--", "G83 threading", capsys=capsys)
    assert out.startswith("nothing on the shelf holds all of: g83 threading")


def test_read_gives_a_page_whole_under_a_heading_that_names_it(home, capsys):
    """source: spec proposals/turner.md T0 (read gives the page a find named and the ones beside it, at most six, each under its file and page)"""
    _turner("index", capsys=capsys)
    code, out, _ = _turner("read", "--pages", "2-3", "--", "haas-ngc-mill", "Mill-Operators-Manual.pdf", capsys=capsys)
    assert code == 0 and out.count("--- haas-ngc-mill/Mill-Operators-Manual.pdf p.") == 2
    assert "p.2 ---\nG83 Normal Peck Drilling" in out and "p.3 ---\nSetting 22" in out
    code, out, _ = _turner("read", "--pages", "3", "--", "my-macros", "O9010-probe-z.nc", capsys=capsys)
    assert out.startswith("--- my-macros/O9010-probe-z.nc l.81-120 ---") and "#500=#5063" in out and "M99" in out
    code, out, _ = _turner("read", "--pages", "1-99", "--", "my-macros", "O9010-probe-z.nc", capsys=capsys)
    assert out.count("--- my-macros/O9010-probe-z.nc l.") == 3                  # six at most; it has three
    for rest, why in ((("--pages", "9", "--", "haas-ngc-mill", "Mill-Operators-Manual.pdf"), "has 3 pages"),
                      (("--pages", "two", "--", "haas-ngc-mill", "Mill-Operators-Manual.pdf"), "one number or a range"),
                      (("--", "haas-ngc-mill", "no-such.pdf"), "no such file on the shelf"),
                      (("--", "../../etc", "passwd"), "name the shelf")):
        code, out, err = _turner("read", *rest, capsys=capsys)
        assert code == 1 and why in err


def test_a_changed_file_is_read_again_and_one_that_left_is_forgotten(home, capsys):
    """source: owner 2026-12-12 "i will give you personal programs later … provide that it will be there later when you program for it" (what the owner adds later is found after the next index; nothing else is set up)"""
    _turner("index", capsys=capsys)
    macro = home / "my-macros" / "O9010-probe-z.nc"
    macro.write_text("O9010 (PROBE Z, SECOND TRY)\n#101=#5043 (WORK Z)\nM99\n", encoding="utf-8")
    os.utime(macro, ns=(macro.stat().st_atime_ns, macro.stat().st_mtime_ns + 5_000_000_000))
    (home / "my-macros" / "O9020-tool-life.nc").write_text("O9020 (TOOL LIFE)\n#3003=1\nM99\n", encoding="utf-8")
    (home / "haas-ngc-mill" / "Mill-Operators-Manual.pdf").unlink()
    code, out, _ = _turner("shelves", capsys=capsys)
    assert "2 not indexed yet" in out
    code, out, _ = _turner("index", capsys=capsys)
    assert out.splitlines()[0] == "indexed 2 files, forgot 1 that left the shelf — the shelf holds 2 files, 2 pages and parts"
    assert "5043" in _turner("find", "--", "5043", capsys=capsys)[1] and "O9020-tool-life.nc l.1-40" in \
        _turner("find", "--", "tool life", capsys=capsys)[1]
    assert _turner("find", "--", "5063", capsys=capsys)[1].startswith("nothing on the shelf")       # the old text is gone
    assert _turner("find", "--", "G83", capsys=capsys)[1].startswith("nothing on the shelf")        # so is the manual


def test_a_scan_is_named_and_a_file_the_shelf_cannot_read_is_passed_over(home, capsys):
    """source: spec proposals/turner.md T0 (old manuals are often scans: index says how many pages have no text; a picture or an archive on the shelf is named and passed over)"""
    _pdf_with_text(home / "haas-ngc-mill" / "old-scan.pdf", ["", "", "", "G00 rapid positioning motion at the maximum rate"])
    (home / "haas-ngc-mill" / "photo.bin").write_bytes(b"\x00\x01\x02" * 50)
    code, out, _ = _turner("index", capsys=capsys)
    assert "old-scan.pdf: 4 pages; 3 of them have no text (a scan needs OCR before it can be found)" in out
    assert "photo.bin" not in out
    code, out, _ = _turner("shelves", capsys=capsys)
    assert "haas-ngc-mill/photo.bin: not a manual or a program the shelf can read" in out
    code, out, _ = _turner("read", "--pages", "1", "--", "haas-ngc-mill", "old-scan.pdf", capsys=capsys)
    assert "(no text on this page: a picture, or a scan)" in out


def test_a_seat_reads_its_own_shelf_and_no_other_and_a_link_brings_nothing_in(home, tmp_path, capsys):
    """source: invariant a seat reads the shelf under its own area and nothing else on the box: not another seat's shelf, not a file a link points at, and a caller with no name reads nothing"""
    secret = tmp_path / "secret.txt"
    secret.write_text("the vault word is PLUM", encoding="utf-8")
    (home / "my-macros" / "link.nc").symlink_to(secret)
    (home / "linked-shelf").symlink_to(tmp_path)
    _turner("index", capsys=capsys)
    assert _turner("find", "--", "PLUM", capsys=capsys)[1].startswith("nothing on the shelf")
    assert "link.nc" not in _turner("shelves", capsys=capsys)[1]
    for seat, of, why in (("dj", "", "the shelf has no index yet"), ("dj", "turner", "dj reads its own shelf, not turner's"),
                          ("unnamed", "", "read by a named seat"), ("owner", "", "say whose shelf: of=<seat>")):
        code, out, err = _run("find", "--seat", seat, "--of", of, "--", "G83", capsys=capsys)
        assert code == 1 and why in err, (seat, of, err)
    code, out, _ = _run("find", "--seat", "owner", "--of", "turner", "--", "G83", capsys=capsys)     # the owner, naming whose
    assert code == 0 and "Mill-Operators-Manual.pdf p.2" in out


def test_what_is_asked_is_words_never_a_query(home, capsys):
    """source: invariant an ask's punctuation is never query syntax: quotes, stars, colons and operators find nothing more and break nothing"""
    _turner("index", capsys=capsys)
    for words in ('G83" OR text : *', "NEAR(G83 peck, 2)", "peck* -drilling", "{text} : G83", "G83 OR"):
        code, out, err = _turner("find", "--", words, capsys=capsys)
        assert code == 0, err
    code, out, err = _turner("find", "--", "...", capsys=capsys)
    assert code == 1 and "say what to look for" in err


def test_the_card_lints_clean_and_runs_through_the_door_as_the_seat(home, tmp_path):
    """source: spec proposals/turner.md T0 (the shelf card: index is its one act, the rest observe; what a manual says reaches the seat fenced as someone else's words)"""
    assert [f.problems for f in lint_plugins() if f.plugin_id == "shelf"] == [[]]
    m = Plugin(id="shelf").manifest()
    assert [a.id for a in m.actions] == ["shelves", "index", "find", "read"]
    assert m.get_action("index").risk == "act" and m.get_action("find").risk == "observe"
    assert m.get_action("find").untrusted_output and m.get_action("read").untrusted_output
    desk = tmp_path / "desk"
    desk.mkdir()

    def play(action, **params):
        return ir.run_instrument_action(m, m.get_action(action), params, desk=str(desk), seat="turner", timeout=120)

    code, out, err = play("index")
    assert code == 0 and "indexed 2 files" in out, err
    code, out, err = play("find", words="G83 peck")
    assert code == 0 and "haas-ngc-mill/Mill-Operators-Manual.pdf p.2" in out, err
    code, out, err = play("read", shelf="haas-ngc-mill", name="Mill-Operators-Manual.pdf", pages="2")
    assert code == 0 and "G83 Normal Peck Drilling" in out, err
    code, out, err = ir.run_instrument_action(m, m.get_action("find"), {"words": "G83"}, desk=str(desk), seat="dj", timeout=60)
    assert code != 0 and "no index yet" in (out + err)                    # dj's own shelf, which has nothing


def test_turner_ships_as_a_stock_seat_that_looks_things_up_and_never_says_a_program_is_proven():
    """source: owner 2026-12-12 "turner works. start with assisting writing cnc programs" + "we arent anywhere near that level of linting and verification … basic linting and program mods sure.. but not verification or anything other yet\""""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, stock_loadout

    turner = STOCK_SEATS["turner"]
    assert "turner" not in CORE_SEATS and turner.hire == "read" and turner.cap == "worker"
    assert turner.plugins and turner.agent_desk and stock_loadout(turner) == ["shelf"]
    role = turner.role
    for said in ("shelf", "cite", "never from memory", "A new file", "never send", "not verified", "TALK."):
        assert said in role, said
