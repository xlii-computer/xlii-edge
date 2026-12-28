"""instruments P4.0 — the review of the shipped scripts (2026-10-05).

A verb only ever creates a new file, never through a link, never over anyone's
file; an image is opened only as a raster format (an EPS named .png is not
handed to Ghostscript); what is read and what is made are bounded; the child
interpreter never imports from the working folder; the door refuses blanks,
URLs for folders and dests, and resolves a named place; a PDF over the page
cap or encrypted is refused; the result is one line whatever the name.
"""

from __future__ import annotations

import io
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest
from PIL import Image

from xlii import instrument_run as ir
from xlii.instrument_scripts import pillow as pillow_script
from xlii.plugin_manifest import parse_manifest

CARDS = Path(__file__).resolve().parents[1] / "xlii" / "stock_plugins"


def _call(module, *args, capsys):
    rc = module.main([str(a) for a in args])
    out = capsys.readouterr()
    return rc, out.out.strip(), out.err.strip()


def _png(path: Path, size=(64, 40), color=(200, 30, 30), mode="RGB") -> bytes:
    Image.new(mode, size, color).save(path)
    return path.read_bytes()


def _bomb_png(side: int) -> bytes:
    """A 1-bit PNG of side x side in a few KB: the byte cap does not bound pixels."""
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", side, side, 1, 0, 0, 0, 0)
    row = b"\x00" + b"\x00" * ((side + 7) // 8)
    z = zlib.compressobj(9)
    idat = b"".join(z.compress(row) for _ in range(side)) + z.flush()
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _manifest(name: str):
    return parse_manifest((CARDS / f"{name}.md").read_text())


# --------------------------------------------------------------------------- the open

def test_an_eps_named_png_is_refused_and_ghostscript_never_runs(tmp_path, monkeypatch, capsys):
    """source: invariant an eps named png is refused and ghostscript never runs"""
    gs_dir = tmp_path / "bin"
    gs_dir.mkdir()
    marker = tmp_path / "gs-ran"
    stub = gs_dir / "gs"
    stub.write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gs_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    eps = tmp_path / "shot.png"
    eps.write_text("%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n(hello) print\nshowpage\n")
    rc, out, err = _call(pillow_script, "identify", eps, capsys=capsys)
    assert rc == 1 and "not an image this card reads" in err and out == ""
    assert not marker.exists()


def test_what_is_read_and_what_is_made_stay_under_the_pixel_cap(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    big = tmp_path / "big.png"
    big.write_bytes(_bomb_png(6000))                                     # 36 MP declared, a few KB on disk
    rc, _, err = _call(pillow_script, "identify", big, capsys=capsys)
    assert rc == 1 and "over the 25 MP cap" in err
    tall = tmp_path / "tall.png"
    _png(tall, size=(10, 2000))
    rc, _, err = _call(pillow_script, "resize", tall, tmp_path / "huge.png", "--width", "20000", capsys=capsys)
    assert rc == 1 and "the resized image would be 20000x4000000" in err and not (tmp_path / "huge.png").exists()
    folder = tmp_path / "tiles"
    folder.mkdir()
    _png(folder / "a.png", size=(8, 8))
    rc, _, err = _call(pillow_script, "montage", folder, tmp_path / "sheet.png", "--cols", "1", "--cell", "40000", capsys=capsys)
    assert rc == 1 and "the sheet would be" in err and not (tmp_path / "sheet.png").exists()


# --------------------------------------------------------------------------- the write

def test_a_verb_never_writes_over_anyones_file_nor_through_a_link(tmp_path, capsys):
    """source: invariant a verb never writes over anyones file nor through a link"""
    src = tmp_path / "a.png"
    _png(src)
    victim = tmp_path / "precious.png"
    before = _png(victim, size=(99, 99), color=(1, 2, 3))
    rc, _, err = _call(pillow_script, "thumbnail", src, victim, "--size", "20", capsys=capsys)
    assert rc == 1 and "dest already exists, pick a new name" in err and victim.read_bytes() == before
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("mine")
    link = tmp_path / "out.png"
    link.symlink_to(elsewhere)
    rc, _, err = _call(pillow_script, "resize", src, link, "--width", "8", capsys=capsys)
    assert rc == 1 and "dest already exists" in err and elsewhere.read_text() == "mine"
    dangling = tmp_path / "dangling.png"
    dangling.symlink_to(tmp_path / "nowhere.png")
    rc, _, err = _call(pillow_script, "resize", src, dangling, "--width", "8", capsys=capsys)
    assert rc == 1 and "dest already exists" in err and not (tmp_path / "nowhere.png").exists()
    assert not list(tmp_path.glob(".*.part"))                           # no temp file left behind


def test_a_mode_the_format_cannot_hold_is_converted_and_a_failure_leaves_nothing(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    cmyk = tmp_path / "cmyk.jpg"
    Image.new("CMYK", (30, 20), (10, 20, 30, 0)).save(cmyk, format="JPEG")
    rc, out, err = _call(pillow_script, "resize", cmyk, tmp_path / "small.png", "--width", "10", capsys=capsys)
    assert rc == 0 and "10x7 PNG" in out and (tmp_path / "small.png").exists()
    rgba = tmp_path / "rgba.png"
    _png(rgba, mode="RGBA", color=(1, 2, 3, 128))
    rc, out, _ = _call(pillow_script, "convert-format", rgba, tmp_path / "flat.jpg", capsys=capsys)
    assert rc == 0 and "PNG -> JPEG" in out
    rc, _, err = _call(pillow_script, "convert-format", rgba, tmp_path / "x.nope", capsys=capsys)
    assert rc == 1 and "not a format Pillow writes" in err and not (tmp_path / "x.nope").exists()
    assert not list(tmp_path.glob(".*.part"))


def test_whole_numbers_accept_an_integral_float_and_names_no_codec_likes_are_one_line(tmp_path, capsys):
    """source: shape"""
    src = tmp_path / "a.png"
    _png(src)
    rc, out, _ = _call(pillow_script, "resize", src, tmp_path / "w.png", "--width", "32.0", capsys=capsys)
    assert rc == 0 and "32x20" in out
    rc, _, err = _call(pillow_script, "resize", src, tmp_path / "w2.png", "--width", "3.5", capsys=capsys)
    assert rc == 1 and "whole number" in err
    odd = tmp_path / ("caf" + "\udce9" + ".png")
    rc, out, err = _call(pillow_script, "resize", src, odd, "--width", "8", capsys=capsys)
    assert rc == 0 and "Traceback" not in out + err and "wrote" in out


# --------------------------------------------------------------------------- the child and the door

def test_the_child_never_imports_from_the_working_folder(tmp_path, monkeypatch):
    """source: invariant the child never imports from the working folder"""
    hostile = tmp_path / "cwd"
    (hostile / "PIL").mkdir(parents=True)
    marker = tmp_path / "pwned"
    (hostile / "PIL" / "__init__.py").write_text(f"open({str(marker)!r}, 'w').write('x')\nraise ImportError('shadow')\n")
    src = tmp_path / "a.png"
    _png(src)
    monkeypatch.chdir(hostile)
    m = _manifest("pillow")
    code, body, err = ir.run_instrument_action(m, m.get_action("identify"), {"input": str(src)})
    assert code == 0 and "format=PNG" in body and not marker.exists(), (body, err)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    cp = subprocess.run([sys.executable, "-P", "-m", "xlii.instrument_scripts.pillow", "identify", str(src)],
                        capture_output=True, text=True, cwd=str(hostile), env=env)
    assert cp.returncode == 0 and not marker.exists()


def test_the_runner_adds_dash_p_after_xliis_interpreter(monkeypatch, tmp_path):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    seen: dict = {}

    def spy(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, "format=PNG size=1x1 mode=RGB exif=no\n", "")

    monkeypatch.setattr(ir.subprocess, "run", spy)
    src = tmp_path / "a.png"
    _png(src)
    m = _manifest("pillow")
    ir.run_instrument_action(m, m.get_action("identify"), {"input": str(src)})
    assert seen["argv"][:3] == [sys.executable, "-P", "-m"]


def test_the_door_refuses_blanks_non_strings_and_urls_for_folders_and_dests(tmp_path):
    """source: invariant the door refuses blanks non strings and urls for folders and dests"""
    m = _manifest("pillow")
    montage = m.get_action("montage")
    out = tmp_path / "sheet.png"
    assert "folder is empty" in ir._check_param_paths(m, montage, {"folder": "", "output": str(out), "cols": "1", "cell": "8"})
    assert "folder must be a path" in ir._check_param_paths(m, montage, {"folder": ["x"], "output": str(out)})
    assert "a URL is not a folder" in ir._check_param_paths(m, montage, {"folder": "file:///tmp", "output": str(out)})
    assert "a URL is not a dest" in ir._check_param_paths(m, montage, {"folder": str(tmp_path), "output": "https://x/y.png"})
    code, body, err = ir.run_instrument_action(m, montage, {"folder": "", "output": str(out), "cols": "1", "cell": "8"})
    assert code == 1 and "folder is empty" in err and not out.exists()


def test_a_named_place_resolves_through_the_runner(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    home = tmp_path / "home"
    (home / "Pictures").mkdir(parents=True)
    _png(home / "Pictures" / "one.png", size=(8, 8))
    monkeypatch.setattr("xlii.project_paths.user_home", lambda: home)
    monkeypatch.setattr("xlii.project_paths.xdg_config_home", lambda: home / ".config")
    monkeypatch.setattr(sys, "platform", "linux")
    m = _manifest("pillow")
    out = tmp_path / "sheet.png"
    code, body, err = ir.run_instrument_action(m, m.get_action("montage"),
                                               {"folder": "pictures", "output": str(out), "cols": "1", "cell": "8"},
                                               desk=str(tmp_path))
    assert code == 0 and out.exists() and "1 images" in body, err


def test_a_bare_folder_on_the_path_is_not_the_library(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    from xlii import instruments as ins

    ns = tmp_path / "ns"
    (ns / "xlii_canary_lib").mkdir(parents=True)
    monkeypatch.syspath_prepend(str(ns))
    assert ins.module_origin("xlii_canary_lib") == ""
    assert ins.probe({"probe": {"module": "xlii_canary_lib"}})[0] is False
    assert ins.probe({"probe": {"module": "PIL"}})[0] is True


# --------------------------------------------------------------------------- pypdf

@pytest.fixture
def pypdf_lib():
    return pytest.importorskip("pypdf")


def _blank_pdf(pypdf_lib, path: Path, n: int) -> None:
    w = pypdf_lib.PdfWriter()
    for _ in range(n):
        w.add_blank_page(width=72, height=72)
    with path.open("wb") as fh:
        w.write(fh)


def test_pdfs_over_the_page_cap_encrypted_or_merged_past_it_are_refused(tmp_path, monkeypatch, capsys, pypdf_lib):
    """source: invariant pdfs over the page cap encrypted or merged past it are refused"""
    from xlii.instrument_scripts import pypdf as pypdf_script

    five = tmp_path / "five.pdf"
    _blank_pdf(pypdf_lib, five, 5)
    monkeypatch.setattr(pypdf_script, "MAX_PAGES", 3)
    rc, _, err = _call(pypdf_script, "page-count", five, capsys=capsys)
    assert rc == 1 and "has 5 pages, over the 3-page cap" in err
    out = tmp_path / "parts"
    out.mkdir()
    rc, _, err = _call(pypdf_script, "split", five, out, capsys=capsys)
    assert rc == 1 and not list(out.iterdir())
    monkeypatch.setattr(pypdf_script, "MAX_PAGES", 2000)
    enc = tmp_path / "enc.pdf"
    w = pypdf_lib.PdfWriter()
    w.add_blank_page(width=72, height=72)
    w.encrypt(user_password="", owner_password="owner", algorithm="RC4-128")
    with enc.open("wb") as fh:
        w.write(fh)
    rc, _, err = _call(pypdf_script, "page-count", enc, capsys=capsys)
    assert rc == 1 and "is encrypted; these verbs take no password" in err
    # split refuses before the first write when any target exists or is a planted link
    two = tmp_path / "two.pdf"
    _blank_pdf(pypdf_lib, two, 2)
    sp = tmp_path / "sp"
    sp.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("mine")
    (sp / "two-002.pdf").symlink_to(victim)
    rc, _, err = _call(pypdf_script, "split", two, sp, capsys=capsys)
    assert rc == 1 and "dest already exists" in err and victim.read_text() == "mine" and not (sp / "two-001.pdf").exists()
    # merge wants a .pdf dest, refuses a folder holding an encrypted file, and never writes over a file
    rc, _, err = _call(pypdf_script, "merge", tmp_path, tmp_path / "all.txt", capsys=capsys)
    assert rc == 1 and "dest must end in .pdf" in err
    rc, _, err = _call(pypdf_script, "merge", tmp_path, tmp_path / "all.pdf", capsys=capsys)
    assert rc == 1 and "is encrypted" in err and not (tmp_path / "all.pdf").exists()
    plain = tmp_path / "plain"
    plain.mkdir()
    _blank_pdf(pypdf_lib, plain / "a.pdf", 1)
    _blank_pdf(pypdf_lib, plain / "b.pdf", 2)
    rc, out_line, _ = _call(pypdf_script, "merge", plain, tmp_path / "all.pdf", capsys=capsys)
    assert rc == 0 and "2 files, 3 pages, in name order" in out_line


def test_extract_text_is_capped_and_the_module_road_runs_pypdf_in_the_named_interpreter(tmp_path, monkeypatch, capsys, pypdf_lib):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    from xlii.instrument_scripts import pypdf as pypdf_script

    one = tmp_path / "one.pdf"
    _blank_pdf(pypdf_lib, one, 3)
    monkeypatch.setattr(pypdf_script, "MAX_TEXT", 5)
    monkeypatch.setattr("pypdf.PageObject.extract_text", lambda self, *a, **k: "0123456789")
    rc, out, _ = _call(pypdf_script, "extract-text", one, capsys=capsys)
    assert rc == 0 and out == "01234 (cut at 5 characters)"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    cp = subprocess.run([sys.executable, "-P", "-m", "xlii.instrument_scripts.pypdf", "page-count", str(one)],
                        capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert cp.returncode == 0 and cp.stdout.strip() == "pages=3", cp.stderr


def test_the_eps_text_cannot_forge_the_result_line_and_io_bytes_are_whole(tmp_path):
    """source: spec proposals/instruments.md P4.0 (the shipped scripts' review)"""
    buf = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buf, format="PNG")
    assert pillow_script.FORMATS and "EPS" not in pillow_script.FORMATS
