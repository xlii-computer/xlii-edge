"""Howie's read squad — the closed facts as code, the reading as task-file
prompts, one recipe for the owner and Howie (proposals/buglog.md B4)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from xlii import buglog_squad as sq
from xlii.tool_handlers import buglog as bl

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
OUTSIDE = '''
def test_other():
    """source: spec proposals/x.md (the other part)"""
    assert True
'''


@pytest.fixture
def tree(tmp_path):
    """A tiny git checkout: tests/ + scripts/list_tests.py, then an edit."""
    if shutil.which("git") is None:
        pytest.skip("no git")
    root = tmp_path / "xlii-checkout"
    (root / "tests").mkdir(parents=True)
    (root / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "list_tests.py", root / "scripts" / "list_tests.py")
    (root / "tests" / "test_a.py").write_text(SHAPE)
    (root / "tests" / "test_c.py").write_text(OUTSIDE)

    def git(*a):
        subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    (root / "tests" / "test_a.py").write_text(SHAPE + "\n# edited\n")       # in the drift
    (root / "tests" / "test_b.py").write_text(INVARIANT)                    # new: in the drift
    return root


def test_cut_sorts_the_reds_into_the_three_buckets(tree, monkeypatch):
    """source: spec proposals/buglog.md B4 gate (cut on a fixture tree returns the three buckets the fixture was built to produce)"""
    monkeypatch.setattr("xlii.alt_version.divergence", lambda: NS(state="dev", files=()))
    monkeypatch.setattr(sq, "_lister", sq._lister.__wrapped__)
    monkeypatch.setattr(sq, "checkout_root", lambda: tree)
    got = sq.cut(["tests/test_a.py::test_shape_thing", "tests/test_b.py::test_never_breaks",
                  "tests/test_c.py::test_other"], root=tree)
    assert [e["node"] for e in got["shape_in_drift"]] == ["tests/test_a.py::test_shape_thing"]
    assert [e["node"] for e in got["claim_in_drift"]] == ["tests/test_b.py::test_never_breaks"]
    assert [e["node"] for e in got["outside_drift"]] == ["tests/test_c.py::test_other"]
    assert got["claim_in_drift"][0]["class"] == "invariant"


def test_card_copies_the_failing_assertion(tree, monkeypatch, tmp_path):
    """source: spec proposals/buglog.md decision 8 (card: file and line, the sentence, the source line verbatim, the failing assertion copied)"""
    monkeypatch.setattr(sq, "checkout_root", lambda: tree)
    log = tmp_path / "gate.log"
    log.write_text("____ test_other ____\n    assert 1 == 2\nE       assert 1 == 2\n"
                   "____ test_x ____\nE   nope\n")
    [c] = sq.card(["tests/test_c.py::test_other"], root=tree, log=log)
    assert (c.file, c.line, c.klass) == ("tests/test_c.py", 2, "spec")
    assert c.source == "spec proposals/x.md (the other part)"
    assert c.assertion == ["assert 1 == 2"]


def test_pair_never_applies_a_fix(monkeypatch):
    """source: spec proposals/buglog.md B4 gate (pair never calls apply_doctor_fix)"""
    finding = NS(severity="bad", message="vault key file missing", runnable_fix="xlii vault repair",
                 fix="")
    monkeypatch.setattr("xlii.doctor.collect_doctor_findings",
                        lambda **k: NS(findings=[finding]))
    monkeypatch.setattr("xlii.doctor.apply_doctor_fix",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not apply")))
    got = sq.pair("the vault key file is missing")
    assert got["hit"] and got["command"] == "xlii vault repair"
    assert not sq.pair("the moon is green")["hit"]


def test_the_owners_task_and_howies_verb_return_the_same_packet(tree, monkeypatch):
    """source: spec proposals/buglog.md B4 gate (the owner runs /task run squad-cut on a red run and gets the same buckets Howie's verb returns)"""
    monkeypatch.setattr("xlii.alt_version.divergence", lambda: NS(state="dev", files=()))
    monkeypatch.setattr(sq, "checkout_root", lambda: tree)
    node = "tests/test_b.py::test_never_breaks"
    _, direct = sq.run_job(["cut", node])
    ok, packet = bl.squad_packet("squad-cut", {"nodes": node})
    assert ok and packet == direct


def test_editing_a_task_file_changes_what_howie_is_asked(monkeypatch, tmp_path):
    """source: spec proposals/buglog.md B4 gate (the cite and rule prompts are read from their task files, and editing one changes what Howie is asked)"""
    stock = tmp_path / "stock"
    stock.mkdir()
    (stock / "squad-cite.toml").write_text(
        'name = "squad-cite"\n[params.name]\nrequired = true\n'
        '[[step]]\nask = "Say only where {{name}} is defined, in one line."\n')
    monkeypatch.setattr("xlii.tasks.store.stock_tasks_dir", lambda: stock)
    ok, packet = bl.squad_packet("squad-cite", {"name": "run_destroy"})
    assert ok and packet.endswith("Say only where run_destroy is defined, in one line.")


def test_a_step_that_is_not_the_squads_own_is_refused(monkeypatch, tmp_path):
    """source: invariant debug_squad runs only xlii buglog read commands — a task file cannot hand Howie a shell"""
    stock = tmp_path / "stock"
    stock.mkdir()
    (stock / "squad-pair.toml").write_text(
        'name = "squad-pair"\n[params.symptom]\nrequired = true\n[[step]]\nrun = "rm -rf {{symptom}}"\n')
    monkeypatch.setattr("xlii.tasks.store.stock_tasks_dir", lambda: stock)
    ok, packet = bl.squad_packet("squad-pair", {"symptom": "x"})
    assert not ok and "will not run" in packet


def test_the_verb_is_refused_off_howies_palette():
    """source: spec proposals/buglog.md B4 gate (the tool is refused off Howie's palette)"""
    for role in ("holder", ""):
        res = bl.t_debug_squad(NS(book_role=role), {"task": "squad-pair", "params": {"symptom": "x"}})
        assert res.is_error and "Howie's" in res.content


def test_the_stock_squad_tasks_are_the_five_and_parse():
    """source: spec proposals/buglog.md decision 8 (the five jobs are stock tasks the owner can run)"""
    from xlii.tasks.store import stock_tasks_dir
    from xlii.tool_schemas import SQUAD_TASKS

    import tomllib

    for name in SQUAD_TASKS:
        data = tomllib.loads((stock_tasks_dir() / f"{name}.toml").read_text())
        assert data["name"] == name and data["step"]
