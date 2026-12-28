"""The test lister (test-provenance T0): every test as a sentence with its source and marks.

The fixture below is parsed, never run — one test per mark, a sourced test, a
disputed one, a class method, and a helper that must not be listed.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "list_tests.py"


def _load():
    spec = importlib.util.spec_from_file_location("list_tests", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod  # dataclasses resolves string annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


_FIXTURE = '''\
from pathlib import Path
from xlii import watch_engine as WE
import xlii.cmds.watch

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_the_owner_said_so():
    """source: owner 2026-10-08 "there will be no home brain"
    disputed: four words right here
    """
    assert 1 + 1 == 2


# source: shape
def test_pins_the_current_shape():
    assert "a" in "abc"


def test_reads_the_repo_source(tmp_path):
    html = (REPO_ROOT / "xlii" / "face_assets" / "index.html").read_text()
    assert 'role="dialog"' in html


def test_reads_a_file_the_code_wrote(tmp_path):
    (tmp_path / "out.txt").write_text("hello")
    assert (tmp_path / "out.txt").read_text() == "hello"


def test_compares_exact_lines():
    out = "a\\nb"
    assert out.splitlines() == ["a", "b"]


def test_compares_a_long_literal():
    assert "x" * 3 == "a very long literal that pins the exact wording of an output line of the program"


def test_fakes_the_kernel(monkeypatch):
    monkeypatch.setattr(WE, "tick", lambda *a, **k: None)
    assert True


def test_fakes_the_kernel_by_dotted_string(monkeypatch):
    monkeypatch.setattr("xlii.cmds.watch.time", None)
    assert True


def test_fakes_only_the_stdlib(monkeypatch):
    import time
    monkeypatch.setattr(time, "time", lambda: 0.0)
    assert True


def test_names_the_xai_wire():
    headers = {"x-grok-conv-id": "abc"}
    assert headers


class TestInsideAClass:
    def test_a_method_counts(self):
        assert True


def helper_is_not_a_test():
    return 1
'''


@pytest.fixture
def fixture_root(tmp_path):
    root = tmp_path / "tests"
    root.mkdir()
    (root / "test_fixture_area.py").write_text(_FIXTURE)
    return root


def _by_name(rows):
    return {r.name: r for r in rows}


def test_every_test_function_and_method_is_listed_and_helpers_are_not(fixture_root):
    """source: spec proposals/test-provenance.md T0 — one line per test, nothing else"""
    rows = _by_name(_load().scan(fixture_root))
    assert "helper_is_not_a_test" not in rows
    assert "test_a_method_counts" in rows
    assert len(rows) == 11
    assert rows["test_the_owner_said_so"].file == "tests/test_fixture_area.py"
    assert rows["test_the_owner_said_so"].sentence == "the owner said so"
    assert rows["test_the_owner_said_so"].area == "fixture"


def test_the_source_line_is_read_from_the_docstring_or_the_comment_above(fixture_root):
    """source: spec proposals/test-provenance.md — the rule's six forms and the disputed line"""
    rows = _by_name(_load().scan(fixture_root))
    owner = rows["test_the_owner_said_so"]
    assert owner.source == 'owner 2026-10-08 "there will be no home brain"'
    assert owner.disputed == "four words right here"
    assert "no-source" not in owner.marks
    shape = rows["test_pins_the_current_shape"]
    assert shape.source == "shape" and "no-source" not in shape.marks
    assert "no-source" in rows["test_compares_exact_lines"].marks


def test_each_mark_lands_on_exactly_the_test_built_for_it(fixture_root):
    """source: spec proposals/test-provenance.md T0 gate — a fixture with one test per mark yields exactly those marks"""
    rows = _by_name(_load().scan(fixture_root))
    expect = {
        "test_the_owner_said_so": set(),
        "test_pins_the_current_shape": set(),
        "test_reads_the_repo_source": {"asserts-source-text", "no-source"},
        "test_reads_a_file_the_code_wrote": {"no-source"},
        "test_compares_exact_lines": {"exact-string", "no-source"},
        "test_compares_a_long_literal": {"exact-string", "no-source"},
        "test_fakes_the_kernel": {"fake-mirror", "no-source"},
        "test_fakes_the_kernel_by_dotted_string": {"fake-mirror", "no-source"},
        "test_fakes_only_the_stdlib": {"no-source"},
        "test_names_the_xai_wire": {"xai-wire", "no-source"},
        "test_a_method_counts": {"no-source"},
    }
    got = {name: set(r.marks) for name, r in rows.items()}
    assert got == expect


def test_the_summary_counts_files_tests_sources_and_marks(fixture_root):
    """source: spec proposals/test-provenance.md T0 — the --summary over main is the recorded baseline"""
    mod = _load()
    s = mod.summarize(mod.scan(fixture_root))
    assert s == {
        "files": 1, "tests": 11, "with-source": 2, "asserts-source-text": 1, "exact-string": 2,
        "fake-mirror": 2, "xai-wire": 1, "no-source": 9,
    }


def test_the_cli_lists_filters_groups_and_emits_json_and_always_exits_zero(fixture_root, capsys):
    """source: invariant the lister edits nothing and never fails a tree — exit 0 is T1's ratchet to change"""
    mod = _load()
    assert mod.main(["--root", str(fixture_root)]) == 0
    out = capsys.readouterr().out
    assert "tests/test_fixture_area.py:8  [-]  the owner said so  ← source: owner 2026-10-08" in out
    assert "← disputed: four words right here" in out
    assert mod.main(["--root", str(fixture_root), "--mark", "fake-mirror"]) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln]
    assert len(lines) == 2 and all("[fake-mirror,no-source]" in ln for ln in lines)
    assert mod.main(["--root", str(fixture_root), "--by-area"]) == 0
    assert capsys.readouterr().out.startswith("== fixture ==\n")
    assert mod.main(["--root", str(fixture_root), "--summary"]) == 0
    assert capsys.readouterr().out.startswith("files 1 · tests 11 · with source 2 · no-source 9\n")
    assert mod.main(["--root", str(fixture_root), "--summary", "--by-area"]) == 0
    assert "fixture" in capsys.readouterr().out
    assert mod.main(["--root", str(fixture_root), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 11 and data[0]["area"] == "fixture" and "marks" in data[0]


def test_the_real_suite_lists_without_error_and_this_file_is_sourced():
    """source: property the lister runs over the whole suite and lists this very test with its source"""
    mod = _load()
    rows = mod.scan(REPO_ROOT / "tests")
    assert len(rows) > 5000
    mine = [r for r in rows if r.file == "tests/test_list_tests.py"]
    assert mine and all(r.source and "no-source" not in r.marks for r in mine)


# --------------------------------------------------------------------------- #
# T1: --new <base> and a single-file root
# --------------------------------------------------------------------------- #

def _git(repo, *args):
    import subprocess

    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
        check=True, capture_output=True, text=True,
    ).stdout


def test_new_lists_only_the_tests_added_since_a_git_base(tmp_path, capsys):
    """source: spec proposals/test-provenance.md T1 — --new <base> is the Tests list a PR body carries"""
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    old = repo / "tests" / "test_old_area.py"
    old.write_text('def test_was_here():\n    """source: shape"""\n    assert True\n')
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    old.write_text(
        'def test_was_here():\n    """source: shape"""\n    assert True\n\n\n'
        "def test_is_new():\n    assert True\n"
    )
    (repo / "tests" / "test_fresh_area.py").write_text(
        'def test_in_a_new_file():\n    """source: invariant nothing is written"""\n    assert 1\n'
    )
    mod = _load()
    rows = mod.new_tests(repo / "tests", "HEAD")
    assert [(r.file, r.name) for r in rows] == [
        ("tests/test_fresh_area.py", "test_in_a_new_file"),
        ("tests/test_old_area.py", "test_is_new"),
    ]
    assert mod.main(["--root", str(repo / "tests"), "--new", "HEAD"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2
    assert out[0].startswith("tests/test_fresh_area.py:1  [-]  in a new file  ← source: invariant")
    assert out[1].startswith("tests/test_old_area.py:6  [no-source]  is new")
    assert mod.main(["--root", str(repo / "tests"), "--new", "HEAD", "--mark", "no-source"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_new_outside_a_git_checkout_lists_nothing_and_exits_zero(tmp_path, capsys):
    """source: invariant the lister never fails a tree — --new without git says so on stderr and lists nothing"""
    root = tmp_path / "tests"
    root.mkdir()
    (root / "test_x.py").write_text("def test_x():\n    assert True\n")
    mod = _load()
    assert mod.main(["--root", str(root), "--new", "HEAD"]) == 0
    cap = capsys.readouterr()
    assert cap.out == "" and "--new needs a git checkout" in cap.err


def test_root_may_be_a_single_file(fixture_root):
    """source: spec proposals/test-provenance.md T1 — the ratchet's hint names one file"""
    mod = _load()
    rows = mod.scan(fixture_root / "test_fixture_area.py")
    assert len(rows) == 11 and rows[0].file == "tests/test_fixture_area.py"


_NESTED = '''\
import pytest

if True:
    def test_under_an_if():
        assert True

try:
    def test_under_a_try():
        assert True
except ImportError:
    def test_under_an_except():
        assert True
finally:
    pass

with open(__file__):
    def test_under_a_with():
        """source: shape"""
        assert True

class TestOuter:
    class TestInner:
        async def test_an_async_method(self):
            assert True

def make():
    def test_inside_a_function():
        assert True
    return test_inside_a_function

for _ in range(1):
    def test_under_a_for():
        assert True
else:
    def test_under_a_for_else():
        assert True
'''


def test_the_statement_walk_finds_every_test_ast_walk_finds(tmp_path):
    """source: invariant a def is always a statement, so walking statement blocks finds every function ast.walk finds"""
    import ast

    mod = _load()
    for text in (_FIXTURE, _NESTED):
        tree = ast.parse(text)
        walked = sorted((n.lineno, n.name) for n in ast.walk(tree)
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        assert sorted((n.lineno, n.name) for n in mod._function_defs(tree)) == walked
    names = {r.name for r in mod.rows_from_text(_NESTED, "tests/test_nested.py")}
    assert len(names) == 8 and "test_an_async_method" in names and "test_under_a_for_else" in names


def test_the_ratchets_fast_scan_lists_the_same_tests_and_sources(fixture_root):
    """source: invariant marks=False skips the marks walk only; the rows, their sources and no-source are unchanged"""
    mod = _load()
    (fixture_root / "test_nested.py").write_text(_NESTED)
    full, fast = mod.scan(fixture_root), mod.scan(fixture_root, marks=False)
    key = [(r.file, r.line, r.name, r.source, r.disputed, "no-source" in r.marks) for r in full]
    assert key == [(r.file, r.line, r.name, r.source, r.disputed, "no-source" in r.marks) for r in fast]
    assert all(r.marks in ([], ["no-source"]) for r in fast)
    assert any("exact-string" in r.marks for r in full)
