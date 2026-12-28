"""The fcstd-step task (proposals/freecad.md F2): every .FCStd in a folder
becomes a new STEP, one owner yes per file.

``files`` lists the documents and does not start FreeCAD. CI has no
FreeCAD: the list, the task's shape, and the job's asks run everywhere.
The second document's failure is the task's own answer, so the earlier
STEP is left in place without freecadcmd.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

import xlii.plugin as plugin_mod
from xlii import instruments as ins
from xlii import job_runs as R
from xlii import job_steps as S
from xlii.instrument_scripts import freecad as fc
from xlii.stock_seats import STOCK_SEATS, stock_loadout
from xlii.tasks.store import load_stock_pipeline


def _document(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Document.xml", "<Document/>")


def _run_files(capsys, folder: Path, dest: Path) -> tuple[int, str, str]:
    code = fc.main(["files", "--folder", str(folder), "--into", str(dest)])
    got = capsys.readouterr()
    return code, got.out, got.err


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    d.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(d))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)
    plugins = d / "plugins"
    plugins.mkdir()
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", plugins)
    return d


def test_files_names_each_document_and_does_not_start_freecad(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F2 (files names every .FCStd in the folder; FreeCAD is not started)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    src, dest = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    dest.mkdir()
    _document(src / "b.FCStd")
    _document(src / "a.FCStd")
    (src / "notes.txt").write_text("no", encoding="utf-8")
    _document(src / "nested" / "later.FCStd")
    code, out, err = _run_files(capsys, src, dest)
    assert code == 0, err
    rows = json.loads(out)
    assert [row["name"] for row in rows] == ["a", "b"]
    assert rows[0]["file"].endswith("/a.FCStd") and rows[0]["dest"].endswith("/a.step")
    assert rows[1]["dest"].endswith("/b.step")
    assert fc._FILES_MAX == 200


def test_files_refuses_a_link_an_existing_step_and_a_name_the_line_cannot_carry(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F2 (a link, an existing STEP, or a name a task line cannot carry is refused)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    src, dest = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    dest.mkdir()
    _document(src / "a.FCStd")
    (src / "b.FCStd").symlink_to(src / "a.FCStd")
    code, _out, err = _run_files(capsys, src, dest)
    assert code == 1 and "link" in err
    (src / "b.FCStd").unlink()
    _document(src / "a;b.FCStd")
    code, _out, err = _run_files(capsys, src, dest)
    assert code == 1 and "can carry" in err
    (src / "a;b.FCStd").unlink()
    (dest / "a.step").write_text("kept", encoding="utf-8")
    code, _out, err = _run_files(capsys, src, dest)
    assert code == 1 and "already exists" in err
    assert (dest / "a.step").read_text(encoding="utf-8") == "kept"


def test_files_refuses_an_empty_folder_and_more_documents_than_the_task_can_walk(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F2 (no document is refused; more than 200 documents is refused)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    src, dest = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    dest.mkdir()
    code, _out, err = _run_files(capsys, src, dest)
    assert code == 1 and "no .FCStd" in err
    _document(src / "a.FCStd")
    _document(src / "b.FCStd")
    monkeypatch.setattr(fc, "_FILES_MAX", 1)
    code, _out, err = _run_files(capsys, src, dest)
    assert code == 1 and "more than 1" in err
    assert list(dest.iterdir()) == []


def test_the_task_plays_freecad_and_no_seat_carries_it():
    """source: spec proposals/freecad.md F2 (the task plays freecad verbs; one approve per file; a failure stops)"""
    pipe = load_stock_pipeline("fcstd-step")
    assert pipe.name == "fcstd-step"
    files, export = pipe.steps
    assert files.kind == "slash" and files.body == "/play freecad files folder={{folder}} into={{dest}}"
    assert S.play_line_refusal(files.body) == "" and S.play_step_refusal(files.body) == ""
    assert export.kind == "each" and export.continue_on_error is False
    assert export.each["over"] == "{{steps.files.output}}" and export.each["as"] == "part"
    write = export.each_steps[0]
    assert write.body == "/play freecad export file={{part.file}} format=step dest={{part.dest}}"
    assert S.play_line_refusal(write.body) == "" and S.play_step_refusal(write.body) == ""
    _meta, man = next(
        (meta, manifest) for pid, meta, manifest, origin in ins.instrument_cards()
        if origin == "stock" and pid == "freecad")
    assert man.needs_plan(man.get_action("files")) is False
    assert man.needs_plan(man.get_action("export")) is True
    for name, spec in STOCK_SEATS.items():
        loadout = stock_loadout(spec)
        assert "freecad" not in loadout and "freecad-live" not in loadout, name


def test_one_yes_per_file_and_a_failed_document_leaves_the_earlier_step(tmp_path, cfg_dir, monkeypatch):
    """source: spec proposals/freecad.md F2 gate (one approve per file that is written; a failed step leaves the earlier files)"""
    src, dest = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    dest.mkdir()
    _document(src / "a.FCStd")
    _document(src / "b.FCStd")
    real = S.run_play
    exports: list[str] = []

    def play(template, resolved, desk, *, owner, watch=None, tainted=None):
        if str(resolved).startswith("/play freecad export "):
            exports.append(resolved)
            if len(exports) == 1:
                from xlii.instrument_run import parse_play_line

                _card, steps = parse_play_line(resolved[len("/play "):])
                path = Path(steps[0][1]["dest"])
                path.write_text("STEP\n", encoding="utf-8")
                return S.PlayAnswer(path.name, True)
            return S.PlayAnswer("", False, "refused: the second document failed")
        return real(template, resolved, desk, owner=owner, watch=watch, tainted=tainted)

    monkeypatch.setattr(S, "run_play", play)
    root = tmp_path / "proj"
    root.mkdir()
    xli = root / ".xlii"
    rec = R.post(
        load_stock_pipeline("fcstd-step"),
        {"folder": str(src), "dest": str(dest)},
        project_root=root, xli_dir=xli, options={"yes": True})
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and out["reason"] == R.OWNER, out.get("error")
    assert "a.FCStd" in out["ask"]["command"] and not (dest / "a.step").exists()
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.WAITING and "b.FCStd" in out["ask"]["command"], out.get("error")
    assert (dest / "a.step").read_text(encoding="utf-8") == "STEP\n"
    R.approve(rec["id"])
    (out,) = R.run_due()
    assert out["state"] == R.FAILED and "part 2 of 2" in out["error"]
    assert (dest / "a.step").read_text(encoding="utf-8") == "STEP\n"
    assert not (dest / "b.step").exists()
    assert len(exports) == 2
