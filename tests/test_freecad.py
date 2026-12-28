"""The freecad card (proposals/freecad.md F0): fixed verbs over freecadcmd.

The script FreeCAD runs ships with xlii. A caller's values go in a JSON
sidecar. A bad name, a bad length, a file that is not a document, and a dest
that exists are refused before freecadcmd starts. CI has no FreeCAD: those
checks run everywhere. The box, the look and the export run only where
freecadcmd is on PATH.
"""

from __future__ import annotations

import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

import xlii.plugin as plugin_mod
from xlii import instruments as ins
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import freecad as fc
from xlii.stock_seats import STOCK_SEATS, stock_loadout

PAYLOAD = "import os"


def _document(path: Path, xml: str = "<Document/>") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Document.xml", xml)


def _card():
    stock = {pid: (meta, man) for pid, meta, man, origin in ins.instrument_cards() if origin == "stock"}
    return stock["freecad"]


def test_the_card_passes_the_lint_and_names_its_verbs():
    """source: spec proposals/freecad.md F0 (version, look, export, box through freecadcmd on PATH; no flatpak launch), F2 (files lists a folder) and the round trip (import reads a STEP, STL or BREP into a new .FCStd)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["freecad"] == []
    meta, man = _card()
    assert man.is_instrument and man.plan and man.transport["kind"] == "argv"
    assert meta["probe"]["binary"] == ["freecadcmd", "FreeCADCmd"]
    assert meta["probe"]["desktop"] == "freecad"
    assert "flatpak" not in man.transport
    assert man.action_ids == ["version", "look", "files", "export", "import", "box"]
    assert man.needs_plan(man.get_action("version")) is False
    assert man.needs_plan(man.get_action("look")) is False
    assert man.needs_plan(man.get_action("export")) is True
    assert man.needs_plan(man.get_action("import")) is True
    assert man.needs_plan(man.get_action("box")) is True
    look = man.get_action("look")
    assert look.untrusted_output and look.params["file"].accept == (".fcstd",)
    export = man.get_action("export")
    assert export.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "export"]
    assert export.params["dest"].kind == "dest" and export.params["object"].default == ""
    incoming = man.get_action("import")
    assert incoming.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.freecad", "import"]
    assert incoming.params["file"].accept == (".step", ".stp", ".stl", ".brep")
    assert incoming.params["dest"].kind == "dest"
    box = man.get_action("box")
    assert all(box.params[key].kind == "number" for key in ("length", "width", "height"))


def test_the_open_window_does_not_gain_import():
    """source: spec proposals/freecad.md (import writes a new file; the live card stays version, look, export, box)"""
    stock = {pid: man for pid, _meta, man, origin in ins.instrument_cards() if origin == "stock"}
    assert stock["freecad-live"].action_ids == ["version", "look", "export", "box"]


def test_no_seat_carries_the_card():
    """source: spec proposals/freecad.md F0 (no seat carries the card in F0)"""
    for name, spec in STOCK_SEATS.items():
        assert "freecad" not in stock_loadout(spec), name


def test_a_name_that_is_not_an_identifier_never_starts_freecad(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a name that is not an identifier never starts FreeCAD)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    src = tmp_path / "model.FCStd"
    _document(src)
    dest = tmp_path / "out.step"
    code = fc.main(["export", "--file", str(src), "--format", "step", "--dest", str(dest), "--object", PAYLOAD])
    assert code == 1 and "not an object name" in capsys.readouterr().err and not dest.exists()


def test_a_length_outside_the_range_never_starts_freecad(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a length is from 0.01 to 10000 millimetres)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    dest = tmp_path / "box.FCStd"
    code = fc.main(["box", "--length", "10001", "--width", "20", "--height", "5", "--dest", str(dest)])
    assert code == 1 and "10000" in capsys.readouterr().err and not dest.exists()


@pytest.mark.parametrize("bad", ["0", "-1", "0.009"])
def test_a_short_or_negative_length_is_refused(bad, tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a length is from 0.01 to 10000 millimetres)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    code = fc.main(["box", "--length", bad, "--width", "1", "--height", "1", "--dest", str(tmp_path / "box.FCStd")])
    assert code == 1 and "millimetres" in capsys.readouterr().err


def test_the_ends_of_the_range_reach_freecad(tmp_path, monkeypatch):
    """source: spec proposals/freecad.md F0 (0.01 and 10000 are inside the range)"""
    seen: list[float] = []

    def grab(*_a, **_k):
        seen.append(1.0)
        raise Refusal("stop")

    monkeypatch.setattr(fc, "find_freecadcmd", lambda: "freecadcmd")
    monkeypatch.setattr(fc, "run_freecad", grab)
    for length in ("0.01", "10000"):
        dest = tmp_path / f"box-{length}.FCStd"
        assert fc.main(["box", "--length", length, "--width", "1", "--height", "1", "--dest", str(dest)]) == 1
        assert not dest.exists()
    assert seen == [1.0, 1.0]


def test_a_file_that_is_not_a_document_never_starts_freecad(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a file that is not a zip with Document.xml is refused)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    src = tmp_path / "notes.FCStd"
    src.write_text("hello", encoding="utf-8")
    code = fc.main(["look", str(src)])
    err = capsys.readouterr().err
    assert code == 1 and "not a FreeCAD document" in err
    empty = tmp_path / "empty.FCStd"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("readme.txt", "no document")
    assert fc.main(["look", str(empty)]) == 1
    assert "not a FreeCAD document" in capsys.readouterr().err


def test_a_file_that_is_not_a_step_stl_or_brep_never_starts_freecad(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md (import reads a .step, .stp, .stl or .brep; a link, an empty file and an existing dest never start FreeCAD)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    notes = tmp_path / "notes.txt"
    notes.write_text("hello", encoding="utf-8")
    code = fc.main(["import", "--file", str(notes), "--dest", str(tmp_path / "out.FCStd")])
    assert code == 1 and "step" in capsys.readouterr().err
    real = tmp_path / "solid.step"
    real.write_bytes(b"ISO-10303-21;")
    link = tmp_path / "linked.step"
    link.symlink_to(real)
    code = fc.main(["import", "--file", str(link), "--dest", str(tmp_path / "from-link.FCStd")])
    assert code == 1 and "link" in capsys.readouterr().err
    empty = tmp_path / "empty.step"
    empty.write_bytes(b"")
    code = fc.main(["import", "--file", str(empty), "--dest", str(tmp_path / "from-empty.FCStd")])
    assert code == 1 and "empty" in capsys.readouterr().err
    present = tmp_path / "already.FCStd"
    present.write_bytes(b"already")
    code = fc.main(["import", "--file", str(real), "--dest", str(present)])
    assert code == 1 and "already exists" in capsys.readouterr().err
    assert present.read_bytes() == b"already"
    code = fc.main(["import", "--file", str(real), "--dest", str(tmp_path / "out.step")])
    assert code == 1 and ".fcstd" in capsys.readouterr().err
    assert not (tmp_path / "out.step").exists()


@pytest.mark.parametrize("suffix,copy_name,kind", [
    (".step", "in.step", "step"),
    (".stp", "in.step", "step"),
    (".stl", "in.stl", "stl"),
    (".brep", "in.brep", "brep"),
    (".STEP", "in.step", "step"),
])
def test_the_copy_freecad_reads_keeps_the_suffix(suffix, copy_name, kind, tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md (FreeCAD chooses the reader from the suffix; .stp is copied as in.step)"""
    seen: dict = {}

    def grab(_exe, runner, work, _env, _timeout):
        job = json.loads((work / "job.json").read_text(encoding="utf-8"))
        seen["source"] = Path(job["source"]).name
        seen["format"] = job["format"]
        seen["dest"] = Path(job["dest"]).name
        seen["script"] = Path(runner).read_text(encoding="utf-8")
        raise Refusal("stop")

    monkeypatch.setattr(fc, "find_freecadcmd", lambda: "freecadcmd")
    monkeypatch.setattr(fc, "run_freecad", grab)
    src = tmp_path / f"part{suffix}"
    src.write_bytes(b"solid")
    before = src.read_bytes()
    dest = tmp_path / "out.FCStd"
    assert fc.main(["import", "--file", str(src), "--dest", str(dest)]) == 1
    assert "stop" in capsys.readouterr().err
    assert seen["source"] == copy_name and seen["format"] == kind and seen["dest"] == "out.FCStd"
    assert "import os" not in seen["script"]
    assert src.read_bytes() == before and not dest.exists()


def test_an_existing_dest_is_refused(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a dest that exists is refused)"""
    monkeypatch.setattr(fc, "run_freecad", lambda *a, **k: (_ for _ in ()).throw(AssertionError("freecad started")))
    dest = tmp_path / "box.FCStd"
    dest.write_bytes(b"already")
    code = fc.main(["box", "--length", "10", "--width", "20", "--height", "5", "--dest", str(dest)])
    assert code == 1 and "already exists" in capsys.readouterr().err
    assert dest.read_bytes() == b"already"


def test_the_payload_is_in_the_sidecar_and_not_in_the_script(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a value such as import os is in the sidecar, not the script)"""
    monkeypatch.setenv("PYTHONPATH", PAYLOAD)
    monkeypatch.setenv("PYTHONSTARTUP", PAYLOAD)
    monkeypatch.setenv("PYTHONHOME", PAYLOAD)
    seen: dict = {}

    def grab(_exe, runner, work, env, _timeout):
        seen["path"] = str(runner)
        seen["runner"] = Path(runner).read_text(encoding="utf-8")
        seen["job"] = json.loads((work / "job.json").read_text(encoding="utf-8"))
        seen["env"] = env
        seen["work"] = work
        raise Refusal("stop after the sidecar")

    monkeypatch.setattr(fc, "find_freecadcmd", lambda: "freecadcmd")
    monkeypatch.setattr(fc, "run_freecad", grab)
    src = tmp_path / PAYLOAD / "model.FCStd"
    _document(src)
    before = src.read_bytes()
    dest = tmp_path / "out.step"
    assert fc.main(["export", "--file", str(src), "--format", "step", "--dest", str(dest)]) == 1
    assert "stop after the sidecar" in capsys.readouterr().err
    assert seen["job"]["asked_file"].endswith(str(Path(PAYLOAD) / "model.FCStd"))
    assert PAYLOAD in json.dumps(seen["job"])
    assert PAYLOAD not in seen["runner"]
    assert seen["path"] == str(fc.RUNNER)
    assert seen["runner"] == fc.RUNNER.read_text(encoding="utf-8")
    assert "import os" not in fc.RUNNER.read_text(encoding="utf-8")
    env = seen["env"]
    assert env["HOME"] == str(seen["work"] / "home")
    assert env["XDG_DATA_HOME"] == str(seen["work"] / "data")
    assert env["XDG_CONFIG_HOME"] == str(seen["work"] / "config")
    assert env["XDG_CACHE_HOME"] == str(seen["work"] / "cache")
    assert not any(key in env for key in ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME"))
    assert src.read_bytes() == before and not dest.exists()


def test_the_answer_is_the_result_file_not_freecads_banner(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (FreeCAD's banner is not the answer; the result file is)"""
    import subprocess

    def fake(_exe, _runner, work, _env, _timeout):
        _document(work / "out.FCStd")
        (work / "result.json").write_text(
            json.dumps({"ok": True, "lines": ["Block\tPart::Feature"], "reason": ""}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(["freecadcmd"], 0, "FreeCAD 1.0.2 banner\n", "")

    monkeypatch.setattr(fc, "find_freecadcmd", lambda: "freecadcmd")
    monkeypatch.setattr(fc, "run_freecad", fake)
    dest = tmp_path / "block.FCStd"
    assert fc.main(["box", "--length", "10", "--width", "20", "--height", "5", "--dest", str(dest)]) == 0
    out = capsys.readouterr().out
    assert "Block" in out and "Part::Feature" in out and "banner" not in out and dest.is_file()


def test_a_refusal_in_the_result_file_is_the_answer(tmp_path, monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (a refusal comes back as one line, ahead of the banner)"""
    import subprocess

    def fake(_exe, _runner, work, _env, _timeout):
        (work / "result.json").write_text(
            json.dumps({"ok": False, "lines": [], "reason": "refused: the document has no solid"}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(["freecadcmd"], 0, "FreeCAD banner\n", "")

    monkeypatch.setattr(fc, "find_freecadcmd", lambda: "freecadcmd")
    monkeypatch.setattr(fc, "run_freecad", fake)
    src = tmp_path / "model.FCStd"
    _document(src)
    dest = tmp_path / "out.step"
    assert fc.main(["export", "--file", str(src), "--format", "step", "--dest", str(dest)]) == 1
    assert "no solid" in capsys.readouterr().err and not dest.exists()


def test_a_banner_with_no_result_file_is_no_answer(monkeypatch, capsys):
    """source: spec proposals/freecad.md F0 (no result file and no answer line is a refusal)"""
    import subprocess

    def fake(_exe, _runner, _work, _env, _timeout):
        return subprocess.CompletedProcess(["freecadcmd"], 0, "FreeCAD 1.0.2 banner\n", "")

    monkeypatch.setattr(fc, "find_freecadcmd", lambda: "freecadcmd")
    monkeypatch.setattr(fc, "run_freecad", fake)
    assert fc.main(["version"]) == 1
    assert "no answer" in capsys.readouterr().err


def test_a_proposed_line_refuses_a_bad_name_before_anyone_approves():
    """source: spec proposals/freecad.md F0 (writes wait for the owner; a bad name is refused on the line)"""
    from xlii.instrument_run import play_line

    _meta, man = _card()
    line, why = play_line("freecad", man.get_action("export"), {
        "file": "model.FCStd", "format": "step", "dest": "out.step", "object": PAYLOAD,
    })
    assert line == "" and "not an object name" in why


def _signature(home: Path) -> tuple:
    rows = []
    for rel in (Path(".config") / "FreeCAD", Path(".local") / "share" / "FreeCAD"):
        root = home / rel
        if not root.exists():
            rows.append((str(root), "missing"))
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for name in sorted(filenames):
                path = Path(dirpath) / name
                info = path.lstat()
                rows.append((str(path), info.st_mtime_ns, info.st_size))
    return tuple(rows)


@pytest.mark.skipif(shutil.which("freecadcmd") is None and shutil.which("FreeCADCmd") is None,
                    reason="freecadcmd is not on PATH")
def test_gate_box_look_and_export_leave_the_source_and_the_user_dir(tmp_path, capsys):
    """source: spec proposals/freecad.md F0 gate (a 10 by 20 by 5 box, look names Block, export writes a new step)"""
    real = Path(os.environ["XLII_TEST_REAL_HOME"])
    home = Path(os.environ["HOME"])
    before = {real: _signature(real), home: _signature(home)}
    dest = tmp_path / "block.FCStd"
    assert fc.main(["box", "--length", "10", "--width", "20", "--height", "5", "--dest", str(dest)]) == 0
    made = capsys.readouterr().out
    assert "Block" in made and "Part::Feature" in made and dest.is_file()
    original = dest.read_bytes()
    assert fc.main(["look", str(dest)]) == 0
    looked = capsys.readouterr().out
    assert "Block" in looked and "Part::Feature" in looked
    step = tmp_path / "block.step"
    assert fc.main(["export", "--file", str(dest), "--format", "step", "--dest", str(step)]) == 0
    assert step.is_file() and step.stat().st_size > 0
    assert dest.read_bytes() == original
    assert _signature(real) == before[real] and _signature(home) == before[home]
    assert fc.main(["version"]) == 0
    assert "FreeCAD" in capsys.readouterr().out


@pytest.mark.timeout(120)
@pytest.mark.skipif(shutil.which("freecadcmd") is None and shutil.which("FreeCADCmd") is None,
                    reason="freecadcmd is not on PATH")
def test_gate_import_reads_a_step_and_an_stl_into_a_new_document(tmp_path, capsys):
    """source: spec proposals/freecad.md (a STEP or STL becomes a new .FCStd; the file that was read is unchanged)"""
    real = Path(os.environ["XLII_TEST_REAL_HOME"])
    home = Path(os.environ["HOME"])
    before = {real: _signature(real), home: _signature(home)}
    src = tmp_path / "block.FCStd"
    assert fc.main(["box", "--length", "10", "--width", "20", "--height", "5", "--dest", str(src)]) == 0
    capsys.readouterr()
    original = src.read_bytes()
    step = tmp_path / "block.step"
    stl = tmp_path / "block.stl"
    assert fc.main(["export", "--file", str(src), "--format", "step", "--dest", str(step)]) == 0
    assert fc.main(["export", "--file", str(src), "--format", "stl", "--dest", str(stl)]) == 0
    step_bytes = step.read_bytes()
    stl_bytes = stl.read_bytes()
    solid = tmp_path / "from-step.FCStd"
    assert fc.main(["import", "--file", str(step), "--dest", str(solid)]) == 0
    brought = capsys.readouterr().out
    assert "Solid" in brought and "Part::Feature" in brought and solid.is_file()
    assert fc.main(["look", str(solid)]) == 0
    looked = capsys.readouterr().out
    assert "Solid" in looked and "Part::Feature" in looked
    assert "10" in looked and "20" in looked and "5" in looked
    mesh = tmp_path / "from-stl.FCStd"
    assert fc.main(["import", "--file", str(stl), "--dest", str(mesh)]) == 0
    brought = capsys.readouterr().out
    assert "Mesh" in brought and "Mesh::Feature" in brought and mesh.is_file()
    assert fc.main(["look", str(mesh)]) == 0
    looked = capsys.readouterr().out
    assert "Mesh" in looked and "Mesh::Feature" in looked
    assert src.read_bytes() == original
    assert step.read_bytes() == step_bytes and stl.read_bytes() == stl_bytes
    assert _signature(real) == before[real] and _signature(home) == before[home]
