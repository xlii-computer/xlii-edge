"""Instruments P4.1 (proposals/instruments.md): the found programs — the
ImageMagick, poppler and tesseract cards. The probe binds the first of a
card's names on PATH and the actions run under it (`magick <tool>` where only
v7 is present); a card present without one of its tools says so and refuses
that action by name, nothing else; an output that is the input is refused at
the door for every argv card. The live acts run only where the programs are."""

from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import xlii.plugin as plugin_mod
from xlii import instrument_run as ir
from xlii import instruments as ins
from xlii.instruments import _frontmatter
from xlii.plugin import Plugin, _lint_style
from xlii.plugin_manifest import parse_manifest

CARDS = ("imagemagick", "poppler", "tesseract")
PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
       b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
       b"4 0 obj<</Length 44>>stream\nBT /F1 24 Tf 20 40 Td (Hello desk) Tj ET\nendstream\nendobj\n"
       b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R>>\n")


def _card(pid):
    raw = Plugin(id=pid).read_raw()
    return _frontmatter(raw), parse_manifest(raw)


def _png(path: Path, size=(64, 40), color=(200, 30, 30)) -> bytes:
    Image.new("RGB", size, color).save(path)
    return path.read_bytes()


def _fake_path(tmp_path, *names):
    """A PATH holding only *names* (as runnable shims that never run here)."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for n in names:
        exe = bindir / n
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return bindir


# --- the cards and the lint ----------------------------------------------------------------------


def test_the_found_program_cards_lint_clean_and_the_lint_knows_a_list_probe_and_via():
    """source: shape"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert all(findings[c] == [] for c in CARDS), {c: findings[c] for c in CARDS}
    stock = {pid: (meta, man) for pid, meta, man, origin in ins.instrument_cards() if origin == "stock"}
    assert set(CARDS) <= set(stock)
    meta, m = _card("imagemagick")
    assert meta["probe"] == {"binary": ["magick", "convert"]} and m.transport["kind"] == "argv" and m.transport["via"] == "magick"
    assert m.transport["sniff"] == "raster" and ".png" in m.transport["accept"] and m.transport["limits"]["width"] == 16000
    assert ins.probe_binaries(meta["probe"]) == ["magick", "convert"] and ins.probe_binaries({"binary": "tesseract"}) == ["tesseract"]
    for a in m.actions:
        assert a.argv[0] in ("identify", "convert", "composite", "montage") and a.output == "interpret"
    assert _card("poppler")[0]["probe"] == {"binary": ["pdftoppm", "pdftotext"]}
    assert _card("tesseract")[1].risk == "observe"
    bad = json.loads(json.dumps(meta))
    bad["probe"] = {"binary": ["magick", "/usr/bin/convert"]}
    assert any("probe.binary is one program name or a list" in f for f in _lint_style(bad, m))
    bad["probe"] = {"binary": [f"t{i}" for i in range(7)]}
    assert any("probe.binary is one program name or a list" in f for f in _lint_style(bad, m))
    bad = json.loads(json.dumps(meta))
    bad["transport"] = {"kind": "argv", "via": "magick convert"}
    assert any("transport.via is one program name" in f for f in _lint_style(bad, m))
    bad["transport"] = {"kind": "tcp", "via": "magick"}
    assert any("argv transports only" in f for f in _lint_style(bad, m))


# --- the probe binds the first present name; the runner runs under it -----------------------------


def test_gate_the_probe_binds_whichever_name_is_present_and_neither_stays_absent(tmp_path, monkeypatch):
    """source: invariant gate the probe binds whichever name is present and neither stays absent"""
    meta, m = _card("imagemagick")
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "convert", "identify")))
    present, where = ins.probe(meta)
    assert present and where.endswith("/bin/convert")                       # a box with only `convert` binds
    assert ins.missing_actions(m) == ["composite (composite)", "montage (montage)"]   # … and names the two tools it lacks
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "convert", "identify", "composite", "montage")))
    assert ins.missing_actions(m) == []                                     # the whole v6 set: every verb has its tool
    shutil.rmtree(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "magick")))
    assert ins.probe(meta) == (True, str(tmp_path / "bin" / "magick"))      # v7 alone binds too
    assert ins.missing_actions(m) == []                                     # … every v6 tool runs under magick
    shutil.rmtree(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "nothing-else")))
    assert ins.probe(meta) == (False, "")                                   # neither: absent, no guess
    assert not (tmp_path / "ran").exists()


def test_gate_the_runner_runs_a_v6_name_under_magick_and_names_both_when_neither_is_there(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P4.1 (the found-program cards)"""
    _meta, m = _card("imagemagick")
    action = m.get_action("identify")
    ran: list = []

    def fake_run(argv, **kw):
        ran.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="a.png PNG 64x40\n", stderr="")

    monkeypatch.setattr(ir.subprocess, "run", fake_run)
    monkeypatch.setattr(ir.shutil, "which", lambda n: "/opt/im7/magick" if n == "magick" else None)
    code, body, err = ir._run_argv(m, action, {"input": "/tmp/a.png"}, env=None, timeout=5)
    assert (code, err) == (0, "") and ran[-1] == ["magick", "identify", "/tmp/a.png"] and "PNG" in body
    monkeypatch.setattr(ir.shutil, "which", lambda n: "/usr/bin/identify" if n == "identify" else None)
    assert ir._run_argv(m, action, {"input": "/tmp/a.png"}, env=None, timeout=5)[0] == 0
    assert ran[-1] == ["identify", "/tmp/a.png"]                            # v6 present: runs as itself
    monkeypatch.setattr(ir.shutil, "which", lambda n: None)
    code, _b, err = ir._run_argv(m, action, {"input": "/tmp/a.png"}, env=None, timeout=5)
    assert code == 1 and err == "imagemagick: 'identify' is not on PATH (nor 'magick')"


def test_gate_a_missing_pdfinfo_drops_page_count_and_nothing_else(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P4.1 (the found-program cards)"""
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "pdftoppm", "pdftotext", "convert", "identify", "composite", "montage")))
    monkeypatch.setattr(ins, "network_shares", lambda: [])
    sc = ins.scan()
    rows = {r.id: r for r in sc.instruments}
    assert rows["poppler"].present and rows["poppler"].missing == "page-count (pdfinfo)"
    assert rows["imagemagick"].present and rows["imagemagick"].missing == ""
    assert not rows["tesseract"].present
    assert "poppler (argv, act; without page-count (pdfinfo))" in ins.ledger_lines(sc)[0]
    assert "imagemagick (argv, act)" in ins.ledger_lines(sc)[0]
    assert any(line.startswith("  poppler ·") and "without: page-count (pdfinfo)" in line for line in ins.render_scan(sc).splitlines())
    again = ins.Scan.from_dict(sc.to_dict())
    assert {r.id: r.missing for r in again.instruments}["poppler"] == "page-count (pdfinfo)"
    _meta, m = _card("poppler")
    pdf = tmp_path / "t.pdf"
    pdf.write_bytes(PDF)
    code, _b, err = ir.run_instrument_action(m, m.get_action("page-count"), {"input": str(pdf)})
    assert code == 1 and err == "poppler: 'pdfinfo' is not on PATH"         # that one action, by name


def test_the_door_refuses_an_output_that_is_the_input_for_every_argv_card(tmp_path):
    """source: invariant the door refuses an output that is the input for every argv card"""
    _meta, m = _card("imagemagick")
    src = tmp_path / "a.png"
    _png(src)
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(src), "width": 10})
    assert code == 1 and err == "imagemagick.resize: output is the input — a card never writes over the input; write a new file beside it"
    link = tmp_path / "same.png"
    os.symlink(src, link)
    code, _b, err = ir.run_instrument_action(m, m.get_action("strip-metadata"), {"input": str(src), "output": str(link)})
    assert code == 1 and "is the input" in err
    hard = tmp_path / "hard.png"
    os.link(src, hard)                                                          # a hard link is the same file
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(hard), "width": 8})
    assert code == 1 and "is the input" in err and Image.open(src).size == (64, 40)
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": f"file://{src}", "output": str(src), "width": 8})
    assert code == 1 and "is the input" in err and Image.open(src).size == (64, 40)     # file:// is a local path
    # a NEW file: anything that exists, or a symlink to anywhere, is refused by name
    other = tmp_path / "other.png"
    before = _png(other, (10, 10), (1, 2, 3))
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(other), "width": 8})
    assert code == 1 and err == f"imagemagick.resize: output already exists, pick a new name: {other}" and other.read_bytes() == before
    dangling = tmp_path / "dangling.png"
    os.symlink(tmp_path / "nowhere.png", dangling)
    assert "already exists" in ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(dangling), "width": 8})[2]
    # montage never writes into the folder it reads
    (tmp_path / "pics").mkdir()
    _png(tmp_path / "pics" / "b.png", (20, 20))
    code, _b, err = ir.run_instrument_action(m, m.get_action("montage"), {"folder": str(tmp_path / "pics"), "output": str(tmp_path / "pics" / "sheet.png")})
    assert code == 1 and "is inside pics, the folder the action reads" in err
    # pdf-to-images never writes over an earlier run's pages
    _meta2, pop = _card("poppler")
    pdf = tmp_path / "t.pdf"
    pdf.write_bytes(PDF)
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages" / "page-1.png").write_bytes(b"x")
    code, _b, err = ir.run_instrument_action(pop, pop.get_action("pdf-to-images"), {"input": str(pdf), "folder": str(tmp_path / "pages")})
    assert code == 1 and "already holds page-1.png" in err and "pick an empty folder" in err


def test_the_door_reads_every_input_by_its_header_and_caps_every_number(tmp_path):
    """source: shape"""
    _meta, m = _card("imagemagick")
    eps = tmp_path / "trojan.png"
    eps.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n/Helvetica findfont 12 scalefont setfont\n")
    code, _b, err = ir.run_instrument_action(m, m.get_action("identify"), {"input": str(eps)})
    assert code == 1 and err == f"imagemagick.identify: input is not a raster image (png, jpeg, gif, webp, bmp, tiff) this card reads: {eps}"
    for head, ok in ((b"\x89PNG\r\n\x1a\n", True), (b"\xff\xd8\xff\xe0", True), (b"GIF89a", True), (b"RIFF\x00\x00\x00\x00WEBP", True),
                     (b"BM", True), (b"II*\x00", True), (b"MM\x00*", True), (b"%PDF-1.4", False), (b"hello", False)):
        assert (ir._sniff_kind(str(_blob(tmp_path, head))) == "raster") is ok, head
    _meta2, pop = _card("poppler")
    fake = tmp_path / "t.pdf"
    fake.write_bytes(b"not a pdf at all")
    code, _b, err = ir.run_instrument_action(pop, pop.get_action("page-count"), {"input": str(fake)})
    assert code == 1 and err == f"poppler.page-count: input is not a PDF this card reads: {fake}"
    src = tmp_path / "a.png"
    _png(src)
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(tmp_path / "r.png"), "width": 20000})
    assert code == 1 and err == "imagemagick.resize: width is at most 16000, got 20000"
    pdf = tmp_path / "real.pdf"
    pdf.write_bytes(PDF)
    (tmp_path / "out").mkdir()
    code, _b, err = ir.run_instrument_action(pop, pop.get_action("pdf-to-images"), {"input": str(pdf), "folder": str(tmp_path / "out"), "dpi": 601})
    assert code == 1 and err == "poppler.pdf-to-images: dpi is at most 600, got 601"


def _blob(tmp_path, head):
    p = tmp_path / f"blob-{abs(hash(head))}.bin"
    p.write_bytes(head + b"\x00" * 32)
    return p


def test_xlii_lists_the_montage_folder_itself_and_the_card_env_rides_every_run(tmp_path, monkeypatch):
    """source: shape"""
    _meta, m = _card("imagemagick")
    pics = tmp_path / "my pics"
    pics.mkdir()
    _png(pics / "b.png", (20, 20))
    _png(pics / "a.jpg", (20, 20))
    (pics / "a.jpg").write_bytes(Image.open(pics / "a.jpg").tobytes()[:0] + (pics / "a.jpg").read_bytes())
    _png(pics / "c.PNG", (20, 20))
    (pics / "notes.txt").write_text("a text page is not an image")
    (pics / "trojan.gif").write_bytes(b"%!PS-Adobe-3.0\n")                          # the name says image, the header says no
    (pics / "nested").mkdir()
    _png(pics / "nested" / "d.png", (20, 20))
    (pics / ".hidden.png").write_bytes((pics / "b.png").read_bytes())
    ran: list = []

    def fake_run(argv, **kw):
        ran.append((list(argv), kw.get("env") or {}))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ir.subprocess, "run", fake_run)
    monkeypatch.setattr(ir.shutil, "which", lambda n: f"/usr/bin/{n}" if n in ("montage", "convert") else None)
    code, _b, err = ir.run_instrument_action(m, m.get_action("montage"), {"folder": str(pics), "output": str(tmp_path / "sheet.png"), "cols": 2})
    assert code == 0, err
    argv, env = ran[-1]
    assert argv[:4] == ["montage", str(pics / "a.jpg"), str(pics / "b.png"), str(pics / "c.PNG")]   # name order, images only
    assert argv[4:] == ["-tile", "2x", "-geometry", "+4+4", str(tmp_path / "sheet.png")]
    assert env.get("MAGICK_LIMIT_PIXELS") == "25000000" and env.get("MAGICK_AREA_LIMIT") == "25MP"   # the card's limits ride the run
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "notes.txt").write_text("x")
    code, _b, err = ir.run_instrument_action(m, m.get_action("montage"), {"folder": str(empty), "output": str(tmp_path / "sheet2.png")})
    assert code == 1 and err == f"imagemagick.montage: no png, jpg, jpeg, webp, gif, bmp, tif, tiff in {empty}"


def test_gate_what_the_scan_bound_is_what_plays(tmp_path, monkeypatch):
    """source: shape
    A box with only `convert`: the card binds, a convert-named action runs as
    `convert`, and the tools it lacks are named. A box with GraphicsMagick's
    `convert` AND an ImageMagick 7 `magick`: the probe binds magick, so every
    verb runs under magick — never a same-named program of another make."""
    _meta, m = _card("imagemagick")
    ran: list = []

    def fake_run(argv, **kw):
        ran.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ir.subprocess, "run", fake_run)
    src = tmp_path / "a.png"
    _png(src)
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "convert")))
    monkeypatch.setattr(ins, "network_shares", lambda: [])
    rows = {r.id: r for r in ins.scan().instruments}
    assert rows["imagemagick"].present and rows["imagemagick"].where.endswith("/bin/convert")
    assert rows["imagemagick"].missing == "identify (identify), composite (composite), montage (montage)"
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(tmp_path / "r.png"), "width": 8})
    assert code == 0 and ran[-1][0] == "convert", err                             # runs under convert, as itself
    assert ir.run_instrument_action(m, m.get_action("identify"), {"input": str(src)})[2] == "imagemagick: 'identify' is not on PATH (nor 'magick')"
    shutil.rmtree(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(_fake_path(tmp_path, "magick", "convert", "identify")))
    assert ins.probe(_meta)[1].endswith("/bin/magick")
    code, _b, err = ir.run_instrument_action(m, m.get_action("identify"), {"input": str(src)})
    assert code == 0 and ran[-1][:2] == ["magick", "identify"], err                # bound to magick: every tool under it
    code, _b, err = ir.run_instrument_action(m, m.get_action("resize"), {"input": str(src), "output": str(tmp_path / "r2.png"), "width": 8})
    assert code == 0 and ran[-1][:2] == ["magick", "convert"]
    _meta3, pil = _card("pillow")
    code, _b, err = ir.run_instrument_action(pil, pil.get_action("identify"), {"input": str(src)})
    assert ran[-1][0] != "magick"                                                 # a ${XLII_PYTHON} card never takes a via


def test_the_lint_knows_the_doors_knobs():
    """source: shape"""
    meta, m = _card("imagemagick")
    assert _lint_style(meta, m) == []
    for bad_transport, needle in (({"kind": "argv", "sniff": "svg"}, "transport.sniff is raster | pdf"),
                                  ({"kind": "argv", "accept": ["png"]}, "transport.accept is a list of suffixes"),
                                  ({"kind": "argv", "accept": []}, "transport.accept is a list of suffixes"),
                                  ({"kind": "argv", "limits": {"width": "big"}}, "transport.limits maps a number param"),
                                  ({"kind": "argv", "limits": {"width": True}}, "transport.limits maps a number param"),
                                  ({"kind": "argv", "env": {"magick_limit": "1"}}, "transport.env maps UPPER_CASE names")):
        bad = json.loads(json.dumps(meta))
        bad["transport"] = bad_transport
        assert any(needle in f for f in _lint_style(bad, m)), bad_transport


# --- live: only where the programs are -------------------------------------------------------------


@pytest.mark.skipif(shutil.which("convert") is None and shutil.which("magick") is None, reason="no ImageMagick here")
def test_live_imagemagick_plays_every_verb_beside_an_untouched_input(tmp_path):
    """source: invariant live imagemagick plays every verb beside an untouched input"""
    _meta, m = _card("imagemagick")
    src = tmp_path / "a.png"
    before = _png(src)
    (tmp_path / "pics").mkdir()
    _png(tmp_path / "pics" / "b.png", (50, 50), (0, 120, 0))
    _png(tmp_path / "pics" / "c.png", (30, 30), (0, 0, 200))
    (tmp_path / "pics" / "notes.txt").write_text("not an image")
    ov = tmp_path / "ov.png"
    _png(ov, (20, 20), (0, 0, 200))

    def play(action, **params):
        code, body, err = ir.run_instrument_action(m, m.get_action(action), params, timeout=60)
        assert code == 0, (action, err)
        return body

    assert "64x40" in play("identify", input=str(src))
    play("resize", input=str(src), output=str(tmp_path / "r.png"), width=32)
    assert Image.open(tmp_path / "r.png").size == (32, 20)
    play("crop", input=str(src), output=str(tmp_path / "c.png"), width=10, height=8, left=2, top=2)
    assert Image.open(tmp_path / "c.png").size == (10, 8)
    play("convert-format", input=str(src), output=str(tmp_path / "t.jpg"))
    assert Image.open(tmp_path / "t.jpg").format == "JPEG"
    play("composite", overlay=str(ov), input=str(src), output=str(tmp_path / "comp.png"), x=4, y=4)
    assert Image.open(tmp_path / "comp.png").size == (64, 40)
    play("strip-metadata", input=str(src), output=str(tmp_path / "s.png"))
    assert Image.open(tmp_path / "s.png").size == (64, 40)
    play("montage", folder=str(tmp_path / "pics"), output=str(tmp_path / "sheet.png"), cols=2)
    w, h = Image.open(tmp_path / "sheet.png").size
    assert 50 < w <= 200 and 30 <= h <= 100                                     # two cells across; a text page would be hundreds tall
    assert src.read_bytes() == before                                          # the input is untouched


@pytest.mark.skipif(shutil.which("pdftotext") is None or shutil.which("pdftoppm") is None, reason="no poppler here")
def test_live_poppler_renders_reads_and_counts(tmp_path):
    """source: shape"""
    _meta, m = _card("poppler")
    pdf = tmp_path / "t.pdf"
    pdf.write_bytes(PDF)
    (tmp_path / "pages").mkdir()
    code, _b, err = ir.run_instrument_action(m, m.get_action("pdf-to-images"), {"input": str(pdf), "folder": str(tmp_path / "pages"), "dpi": 20}, timeout=60)
    assert code == 0, err
    assert sorted(p.name for p in (tmp_path / "pages").iterdir()) == ["page-1.png"]
    code, _b, err = ir.run_instrument_action(m, m.get_action("pdf-to-text"), {"input": str(pdf), "output": str(tmp_path / "t.txt")}, timeout=60)
    assert code == 0 and "Hello desk" in (tmp_path / "t.txt").read_text()
    if shutil.which("pdfinfo"):
        code, body, err = ir.run_instrument_action(m, m.get_action("page-count"), {"input": str(pdf)}, timeout=60)
        assert code == 0 and "Pages:" in body and "1" in body.split("Pages:")[1].splitlines()[0]
    assert pdf.read_bytes() == PDF


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="no tesseract here")
def test_live_tesseract_lists_its_languages_and_reads_an_image(tmp_path):
    """source: shape"""
    _meta, m = _card("tesseract")
    code, body, err = ir.run_instrument_action(m, m.get_action("list-langs"), {}, timeout=60)
    assert code == 0 and "eng" in body, err
    img = tmp_path / "blank.png"
    _png(img, (200, 60), (255, 255, 255))
    code, _b, err = ir.run_instrument_action(m, m.get_action("image-to-text"), {"input": str(img)}, timeout=120)
    assert code == 0, err                                                       # a blank page reads as nothing, not an error
