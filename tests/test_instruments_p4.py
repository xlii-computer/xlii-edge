"""Instruments P4.0 (proposals/instruments.md): the ``module`` probe answers
with find_spec and runs nothing; the shipped pillow and pypdf cards pass the
lint and ride the stock ledger; ``${XLII_PYTHON}`` is this interpreter; and
run_instrument_action plays the cards end to end through the argv transport."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from PIL import Image

import xlii
import xlii.plugin as plugin_mod
from xlii import instrument_run as ir
from xlii import instruments as ins
from xlii.instruments import _frontmatter
from xlii.plugin import Plugin, _lint_style
from xlii.plugin_manifest import parse_manifest

REPO = Path(xlii.__file__).resolve().parents[1]
# the child's ``-m xlii…`` resolves to THIS tree whatever pytest's cwd is (and keeps what the parent had)
ENV = {"PYTHONPATH": os.pathsep.join(p for p in (str(REPO), os.environ.get("PYTHONPATH", "")) if p)}


# --- the module probe -----------------------------------------------------------------------


def test_module_probe_answers_with_find_spec_and_runs_nothing(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P4.0 (the module probe)"""
    present, where = ins.probe({"probe": {"module": "PIL"}})
    assert present and where.endswith(os.path.join("PIL", "__init__.py"))
    assert ins.module_origin("PIL") == where
    assert ins.probe({"probe": {"module": "no_such_module_xlii_p4"}}) == (False, "")
    # nothing is imported or run to answer: a module whose body writes a marker
    marker = tmp_path / "ran"
    (tmp_path / "xlii_probe_canary.py").write_text(f"open({str(marker)!r}, 'w').write('ran')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    present, where = ins.probe({"probe": {"module": "xlii_probe_canary"}})
    assert present and where == str(tmp_path / "xlii_probe_canary.py")
    assert not marker.exists() and "xlii_probe_canary" not in sys.modules
    # only a top-level name: a dotted name would import its parent to answer
    assert ins.probe({"probe": {"module": "os.path"}}) == (False, "")
    assert ins.probe({"probe": {"module": "PIL; import os"}}) == (False, "")
    assert ins.probe({"probe": {"module": ""}}) == (False, "")
    # a binary probe still answers first; the module answers when it is absent
    assert ins.probe({"probe": {"binary": "no-such-binary-xlii-p4", "module": "PIL"}})[0] is True
    assert ins.probe({"probe": {"binary": "no-such-binary-xlii-p4", "module": "no_such_module_xlii_p4"}}) == (False, "")


def test_the_lint_accepts_a_module_probe_and_refuses_a_dotted_one():
    """source: invariant the lint accepts a module probe and refuses a dotted one"""
    raw = Plugin(id="pillow").read_raw()
    meta, m = _frontmatter(raw), parse_manifest(raw)
    assert m.probe == {"module": "PIL"} and _lint_style(meta, m) == []
    bad = json.loads(json.dumps(meta))
    bad["probe"] = {"module": "os.path"}
    assert any("probe.module must be one top-level import name" in f for f in _lint_style(bad, m))
    bad = json.loads(json.dumps(meta))
    bad["probe"] = {}
    assert any(f.startswith("instrument needs probe") and "module" in f for f in _lint_style(bad, m))


# --- the shipped cards ----------------------------------------------------------------------


def test_the_shipped_cards_pass_the_lint_and_ride_the_stock_ledger():
    """source: spec proposals/instruments.md P4.0 (the module probe)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["pillow"] == [] and findings["pypdf"] == []
    stock = {pid: (meta, man) for pid, meta, man, origin in ins.instrument_cards() if origin == "stock"}
    assert {"pillow", "pypdf"} <= set(stock)
    for pid in ("pillow", "pypdf"):
        meta, man = stock[pid]
        assert man.is_instrument and man.transport["kind"] == "argv" and man.plan is False
        assert "instrument" in meta["categories"] and meta["effect"] == "local-system" and meta["trust"] == "subscription"
        for a in man.actions:
            assert a.argv[:3] == ["${XLII_PYTHON}", "-m", f"xlii.instrument_scripts.{pid}"], (pid, a.id)
            assert a.argv[3] == a.id, (pid, a.id)                            # the verb IS the action id
            assert a.output == ("raw" if (pid, a.id) in {("pypdf", "extract-text"), ("pypdf", "metadata")} else "interpret")
            for pn, spec in a.params.items():
                if pn in ("input",):
                    assert spec.kind == "file", (pid, a.id, pn)
                if pn == "output":
                    assert spec.kind == "dest", (pid, a.id)
                if pn == "folder":
                    assert spec.kind == "folder", (pid, a.id)
    pil = stock["pillow"][1]
    assert set(pil.action_ids) == {"identify", "resize", "thumbnail", "convert-format", "crop", "strip-exif", "montage"}
    assert pil.get_action("identify").risk == "observe"
    assert {pil.get_action(a).risk for a in ("resize", "thumbnail", "convert-format", "crop", "strip-exif", "montage")} == {"act"}
    assert pil.get_action("resize").params["width"].kind == "number"
    assert pil.get_action("montage").params["cols"].kind == "number" and pil.get_action("montage").params["cell"].kind == "number"
    pdf = stock["pypdf"][1]
    assert set(pdf.action_ids) == {"page-count", "metadata", "extract-text", "split", "merge"}
    assert {pdf.get_action(a).risk for a in ("page-count", "metadata", "extract-text")} == {"observe"}
    assert {pdf.get_action(a).risk for a in ("split", "merge")} == {"act"}
    assert pdf.get_action("extract-text").params["pages"].default == "all"
    assert "dest" not in pdf.get_action("extract-text").params                  # the card's extract-text only reads
    # on this box Pillow is a dependency, so the card's probe says present
    present, where = ins.probe(stock["pillow"][0])
    assert present and where.endswith(os.path.join("PIL", "__init__.py"))
    # the scan carries it like any instrument: a row with the module's origin as ``where``
    sc = ins.scan()
    row = next(r for r in sc.instruments if r.id == "pillow")
    assert row.present and row.transport == "argv" and row.where == where


# --- ${XLII_PYTHON} ---------------------------------------------------------------------------


def test_xlii_python_is_filled_with_this_interpreter(monkeypatch, tmp_path):
    """source: spec proposals/instruments.md P4.0 (the module probe)"""
    assert ir._unfilled(["${XLII_PYTHON}", "${XLII_DESK}", "${XLII_SEAT}"], {}) == []
    m = parse_manifest(Plugin(id="pillow").read_raw())
    seen: dict = {}

    def spy(argv, **kw):
        seen["argv"] = argv
        raise OSError("spy")

    monkeypatch.setattr(ir.subprocess, "run", spy)
    src = tmp_path / "a.png"
    src.write_bytes(b"")
    code, _b, err = ir.run_instrument_action(m, m.get_action("identify"), {"input": str(src)})
    assert code == 1 and err.endswith("spy")
    assert seen["argv"] == [sys.executable, "-P", "-m", "xlii.instrument_scripts.pillow", "identify", str(src)]   # -P: never the cwd on the import path


# --- end to end through instrument_run ------------------------------------------------------


def test_run_instrument_action_plays_identify_and_resize_through_the_pillow_card(tmp_path):
    """source: spec proposals/instruments.md P4.0 (the module probe)"""
    m = parse_manifest(Plugin(id="pillow").read_raw())
    src = tmp_path / "photo.png"
    Image.new("RGB", (64, 40), (1, 2, 3)).save(src)
    before = src.read_bytes()
    code, body, err = ir.run_instrument_action(m, m.get_action("identify"), {"input": str(src)}, env=ENV, timeout=60)
    assert (code, err) == (0, "") and body.strip() == "format=PNG size=64x40 mode=RGB exif=no"
    dest = tmp_path / "photo-32.png"
    code, body, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(dest), "width": 32},
                                               env=ENV, timeout=60)
    assert (code, err) == (0, "") and body.startswith(f"wrote {dest} (32x20 PNG") and Image.open(dest).size == (32, 20)
    assert src.read_bytes() == before
    # the door refuses before anything runs: a missing input, a dest folder that is not there, a width that is no number
    code, _b, err = ir.run_instrument_action(m, m.get_action("identify"), {"input": str(tmp_path / "gone.png")}, env=ENV)
    assert code == 1 and err.startswith("pillow.identify: no such file:")
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"),
                                             {"input": str(src), "output": str(tmp_path / "nope" / "x.png"), "width": 32}, env=ENV)
    assert code == 1 and "no such folder to write into" in err
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(dest), "width": "wide"}, env=ENV)
    assert code == 1 and "width must be a number" in err
    # the script's own refusal rides back as the error: never over the input
    code, body, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(src), "width": 8},
                                               env=ENV, timeout=60)
    assert code == 1 and "never writes over the input" in err and src.read_bytes() == before


def test_run_instrument_action_plays_page_count_through_the_pypdf_card(tmp_path):
    """source: spec proposals/instruments.md P4.0 (the module probe)"""
    pypdf = pytest.importorskip("pypdf")
    # the child is sys.executable with the venv's own path; hand it the pypdf
    # THIS process found (the conftest exposes the user site to tests, the
    # child sees only the venv), so the run is end to end wherever pypdf lives
    env = {"PYTHONPATH": os.pathsep.join([str(Path(pypdf.__file__).resolve().parents[1]), ENV["PYTHONPATH"]])}
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_blank_page(width=100, height=100)
    src = tmp_path / "two.pdf"
    with open(src, "wb") as fh:
        writer.write(fh)
    before = src.read_bytes()
    m = parse_manifest(Plugin(id="pypdf").read_raw())
    code, body, err = ir.run_instrument_action(m, m.get_action("page-count"), {"input": str(src)}, env=env, timeout=60)
    assert (code, err) == (0, "") and body.strip() == "pages=2" and src.read_bytes() == before
    code, body, err = ir.run_instrument_action(m, m.get_action("extract-text"), {"input": str(src)}, env=env, timeout=60)
    assert (code, err) == (0, "") and body.startswith("(no text on pages 1-2 of two.pdf")
    code, _b, err = ir.run_instrument_action(m, m.get_action("split"), {"input": str(src), "folder": str(tmp_path / "pages")}, env=env)
    assert code == 1 and err.startswith("pypdf.split: no such folder:")              # the door, before the script
