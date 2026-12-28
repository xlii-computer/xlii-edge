"""Instruments P4.0 (proposals/instruments.md): the xlii-owned scripts behind
the pillow and pypdf cards. One test per verb on tmp files; after every act
the input's bytes are unchanged; a dest equal to the input is refused; a
missing input is refused by name; an unknown verb is one line, never a
traceback; a missing library is a one-line reason."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

import xlii
from xlii.instrument_scripts import pillow as pillow_script
from xlii.instrument_scripts import pypdf as pypdf_script

REPO = Path(xlii.__file__).resolve().parents[1]


def _call(module, *args, capsys) -> tuple[int, str, str]:
    code = module.main([str(a) for a in args])
    out, err = capsys.readouterr()
    return code, out.strip(), err.strip()


def _png(path: Path, size=(64, 40), color=(200, 30, 30)) -> bytes:
    Image.new("RGB", size, color).save(path)
    return path.read_bytes()


def _jpeg_with_exif(path: Path) -> bytes:
    exif = Image.Exif()
    exif[271] = "xlii test camera"                       # Make
    Image.new("RGB", (48, 32), (10, 120, 200)).save(path, exif=exif.tobytes())
    return path.read_bytes()


# --- pillow: one test per verb --------------------------------------------------------------


def test_identify_reads_format_size_mode_and_exif(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    png = tmp_path / "a.png"
    before = _png(png)
    code, out, err = _call(pillow_script, "identify", png, capsys=capsys)
    assert (code, err) == (0, "") and out == "format=PNG size=64x40 mode=RGB exif=no"
    jpg = tmp_path / "b.jpg"
    _jpeg_with_exif(jpg)
    code, out, _e = _call(pillow_script, "identify", jpg, capsys=capsys)
    assert code == 0 and out == "format=JPEG size=48x32 mode=RGB exif=yes"
    assert png.read_bytes() == before


def test_resize_keeps_the_aspect_when_one_side_is_given(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "a.png"
    before = _png(src)
    dest = tmp_path / "a-32.png"
    code, out, err = _call(pillow_script, "resize", src, dest, "--width", 32, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (32x20 PNG")
    assert Image.open(dest).size == (32, 20)
    code, _o, _e = _call(pillow_script, "resize", src, tmp_path / "a-h.png", "--height", 10, capsys=capsys)
    assert code == 0 and Image.open(tmp_path / "a-h.png").size == (16, 10)
    code, _o, _e = _call(pillow_script, "resize", src, tmp_path / "a-both.jpg", "--width", 30, "--height", 30, capsys=capsys)
    assert code == 0 and Image.open(tmp_path / "a-both.jpg").size == (30, 30)
    code, _o, err = _call(pillow_script, "resize", src, tmp_path / "x.png", capsys=capsys)
    assert code == 1 and "needs --width and/or --height" in err
    code, _o, err = _call(pillow_script, "resize", src, tmp_path / "x.png", "--width", 0, capsys=capsys)
    assert code == 1 and "above 0" in err and not (tmp_path / "x.png").exists()
    assert src.read_bytes() == before


def test_thumbnail_fits_inside_the_square_and_never_enlarges(tmp_path, capsys):
    """source: invariant thumbnail fits inside the square and never enlarges"""
    src = tmp_path / "a.png"
    before = _png(src)
    dest = tmp_path / "a-thumb.png"
    code, out, err = _call(pillow_script, "thumbnail", src, dest, "--size", 16, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (16x10 PNG")
    assert Image.open(dest).size == (16, 10)
    code, _o, _e = _call(pillow_script, "thumbnail", src, tmp_path / "a-big.png", "--size", 500, capsys=capsys)
    assert code == 0 and Image.open(tmp_path / "a-big.png").size == (64, 40)       # never enlarged
    assert src.read_bytes() == before


def test_convert_format_takes_the_format_from_the_dest_extension(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "a.png"
    before = _png(src)
    dest = tmp_path / "a.jpg"
    code, out, err = _call(pillow_script, "convert-format", src, dest, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (PNG -> JPEG, 64x40)")
    assert Image.open(dest).format == "JPEG"
    # alpha is flattened for a format that has none
    rgba = tmp_path / "t.png"
    Image.new("RGBA", (8, 8), (0, 255, 0, 128)).save(rgba)
    code, _o, err = _call(pillow_script, "convert-format", rgba, tmp_path / "t.jpg", capsys=capsys)
    assert (code, err) == (0, "") and Image.open(tmp_path / "t.jpg").mode == "RGB"
    code, _o, err = _call(pillow_script, "convert-format", src, tmp_path / "noext", capsys=capsys)
    assert code == 1 and "needs an extension" in err
    code, _o, err = _call(pillow_script, "convert-format", src, tmp_path / "a.xyz", capsys=capsys)
    assert code == 1 and "not a format Pillow writes: a.xyz" in err
    assert src.read_bytes() == before


def test_crop_cuts_the_box_and_refuses_one_outside_the_image(tmp_path, capsys):
    """source: invariant crop cuts the box and refuses one outside the image"""
    src = tmp_path / "a.png"
    before = _png(src)
    dest = tmp_path / "a-crop.png"
    code, out, err = _call(pillow_script, "crop", src, dest, "--box", "10,5,40,25", capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (30x20 PNG, box 10,5,40,25)")
    assert Image.open(dest).size == (30, 20)
    for bad, why in (("1,2,3", "four whole numbers"), ("a,b,c,d", "four whole numbers"),
                     ("50,5,40,25", "empty or outside"), ("0,0,100,100", "empty or outside")):
        code, _o, err = _call(pillow_script, "crop", src, tmp_path / "bad.png", "--box", bad, capsys=capsys)
        assert code == 1 and why in err, bad
    assert not (tmp_path / "bad.png").exists() and src.read_bytes() == before


def test_strip_exif_writes_the_pixels_without_the_metadata(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "shot.jpg"
    before = _jpeg_with_exif(src)
    assert dict(Image.open(src).getexif())                              # the input has EXIF
    dest = tmp_path / "shot-clean.jpg"
    code, out, err = _call(pillow_script, "strip-exif", src, dest, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (48x32 JPEG")
    assert dict(Image.open(dest).getexif()) == {} and Image.open(dest).size == (48, 32)
    code, _o, _e = _call(pillow_script, "identify", dest, capsys=capsys)
    assert _o.endswith("exif=no")
    assert src.read_bytes() == before and dict(Image.open(src).getexif())   # the input still has its EXIF


def test_montage_lays_out_every_image_in_the_folder_by_name(tmp_path, capsys):
    """source: shape"""
    folder = tmp_path / "shots"
    folder.mkdir()
    befores = {
        "c.png": _png(folder / "c.png", color=(0, 0, 255)),
        "a.png": _png(folder / "a.png", color=(255, 0, 0)),
        "b.jpg": _png(folder / "b.jpg", color=(0, 255, 0)),
    }
    (folder / "notes.txt").write_text("not an image")
    (folder / "d.tiff").write_bytes(b"")                                 # not a montage format: skipped
    dest = tmp_path / "sheet.png"
    code, out, err = _call(pillow_script, "montage", folder, dest, "--cols", 2, "--cell", 20, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (3 images, 2 per row, 20px cells, 40x40 PNG)")
    sheet = Image.open(dest).convert("RGB")
    assert sheet.size == (40, 40)
    assert sheet.getpixel((10, 10)) == (255, 0, 0)                        # a.png first
    assert sheet.getpixel((30, 10))[1] > 200 and sheet.getpixel((30, 10))[0] < 60    # b.jpg (lossy) second
    assert sheet.getpixel((10, 30)) == (0, 0, 255)                        # c.png third, second row
    assert sheet.getpixel((30, 30)) == (255, 255, 255)                    # the empty cell
    for name, raw in befores.items():
        assert (folder / name).read_bytes() == raw
    empty = tmp_path / "empty"
    empty.mkdir()
    code, _o, err = _call(pillow_script, "montage", empty, tmp_path / "e.png", "--cols", 2, "--cell", 20, capsys=capsys)
    assert code == 1 and err.startswith(f"no images in {empty}")
    code, _o, err = _call(pillow_script, "montage", folder, folder / "a.png", "--cols", 2, "--cell", 20, capsys=capsys)
    assert code == 1 and err == f"never writes over the input: {folder / 'a.png'}"
    assert (folder / "a.png").read_bytes() == befores["a.png"]


# --- the rules every verb keeps -------------------------------------------------------------


def test_a_missing_input_is_refused_by_name(tmp_path, capsys):
    """source: invariant a missing input is refused by name"""
    gone = tmp_path / "gone.png"
    code, out, err = _call(pillow_script, "identify", gone, capsys=capsys)
    assert code == 1 and out == "" and err == f"no such file: {gone}"
    code, _o, err = _call(pillow_script, "resize", gone, tmp_path / "o.png", "--width", 10, capsys=capsys)
    assert code == 1 and err == f"no such file: {gone}"
    code, _o, err = _call(pillow_script, "montage", tmp_path / "nofolder", tmp_path / "m.png", "--cols", 2, "--cell", 10, capsys=capsys)
    assert code == 1 and err == f"no such folder: {tmp_path / 'nofolder'}"
    code, _o, err = _call(pillow_script, "identify", tmp_path, capsys=capsys)
    assert code == 1 and err == f"not a file: {tmp_path}"
    code, _o, err = _call(pypdf_script, "page-count", tmp_path / "gone.pdf", capsys=capsys)
    assert code == 1 and err == f"no such file: {tmp_path / 'gone.pdf'}"
    code, _o, err = _call(pypdf_script, "merge", tmp_path / "nofolder", tmp_path / "m.pdf", capsys=capsys)
    assert code == 1 and err == f"no such folder: {tmp_path / 'nofolder'}"


def test_a_dest_equal_to_the_input_is_refused(tmp_path, capsys):
    """source: invariant a dest equal to the input is refused"""
    src = tmp_path / "a.png"
    before = _png(src)
    for verb, extra in (("resize", ["--width", "10"]), ("thumbnail", ["--size", "10"]), ("convert-format", []),
                        ("crop", ["--box", "0,0,10,10"]), ("strip-exif", [])):
        code, out, err = _call(pillow_script, verb, src, src, *extra, capsys=capsys)
        assert code == 1 and out == "" and err == f"never writes over the input: {src}", verb
    # another spelling of the same file is still the input
    link = tmp_path / "link.png"
    link.symlink_to(src)
    code, _o, err = _call(pillow_script, "convert-format", src, link, capsys=capsys)
    assert code == 1 and err == f"never writes over the input: {link}"
    assert src.read_bytes() == before


def test_a_dest_whose_folder_is_missing_or_that_is_a_folder_is_refused(tmp_path, capsys):
    """source: invariant a dest whose folder is missing or that is a folder is refused"""
    src = tmp_path / "a.png"
    before = _png(src)
    code, _o, err = _call(pillow_script, "resize", src, tmp_path / "nope" / "a.png", "--width", 10, capsys=capsys)
    assert code == 1 and err == f"no such folder to write into: {tmp_path / 'nope'}"
    code, _o, err = _call(pillow_script, "resize", src, tmp_path, "--width", 10, capsys=capsys)
    assert code == 1 and err == f"dest is a folder, not a file: {tmp_path}"
    assert src.read_bytes() == before


def test_unknown_verbs_and_bad_arguments_are_one_line_refusals(tmp_path, capsys):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    code, out, err = _call(pillow_script, "eval", "print(1)", capsys=capsys)
    assert code == 1 and out == "" and "invalid choice: 'eval'" in err and "\n" not in err
    code, _o, err = _call(pypdf_script, "shell", "ls", capsys=capsys)
    assert code == 1 and "invalid choice: 'shell'" in err
    code, _o, err = _call(pillow_script, capsys=capsys)
    assert code == 1 and "verb" in err
    src = tmp_path / "a.png"
    _png(src)
    code, _o, err = _call(pillow_script, "resize", src, tmp_path / "o.png", "--width", "ten", capsys=capsys)
    assert code == 1 and "whole number" in err
    code, _o, err = _call(pillow_script, "identify", src, "--extra", capsys=capsys)
    assert code == 1 and "unrecognized arguments" in err


def test_a_missing_library_is_a_one_line_reason_not_a_traceback(tmp_path, capsys, monkeypatch):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "a.png"
    _png(src)
    monkeypatch.setitem(sys.modules, "PIL", None)                 # import of PIL now fails
    code, out, err = _call(pillow_script, "identify", src, capsys=capsys)
    assert code == 1 and out == "" and err.startswith("PIL is not importable in this interpreter")
    monkeypatch.setitem(sys.modules, "pypdf", None)
    code, out, err = _call(pypdf_script, "page-count", src, capsys=capsys)
    assert code == 1 and out == "" and err.startswith("pypdf is not importable in this interpreter")


def test_the_module_road_runs_in_the_named_interpreter(tmp_path):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)
    The card's argv is ``${XLII_PYTHON} -m xlii.instrument_scripts.pillow …``:
    the same verbs, one process, one line out, exit 1 on a refusal."""
    src = tmp_path / "a.png"
    before = _png(src)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (str(REPO), os.environ.get("PYTHONPATH", "")) if p)}
    cp = subprocess.run([sys.executable, "-m", "xlii.instrument_scripts.pillow", "identify", str(src)],
                        capture_output=True, text=True, env=env, timeout=60)
    assert cp.returncode == 0 and cp.stdout.strip() == "format=PNG size=64x40 mode=RGB exif=no"
    cp = subprocess.run([sys.executable, "-m", "xlii.instrument_scripts.pillow", "resize", str(src), str(src), "--width", "8"],
                        capture_output=True, text=True, env=env, timeout=60)
    assert cp.returncode == 1 and cp.stdout == "" and cp.stderr.strip() == f"never writes over the input: {src}"
    assert "Traceback" not in cp.stderr and src.read_bytes() == before


# --- pypdf: one test per verb ---------------------------------------------------------------


@pytest.fixture
def pypdf_lib():
    return pytest.importorskip("pypdf")


def _pdf_with_text(path: Path, pages: list[str]) -> bytes:
    """A small PDF by hand: one Helvetica line per page, so extract-text has
    something to find (pypdf's writer makes blank pages only)."""
    n = len(pages)
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Kids [" + " ".join(f"{4 + 2 * i} 0 R" for i in range(n)) + f"] /Count {n} >>").encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        content = f"BT /F1 24 Tf 20 100 Td ({text}) Tj ET".encode()
        objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
                     f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>").encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return bytes(out)


def _blank_pdf(pypdf_lib, path: Path, n: int = 1, meta: dict | None = None) -> bytes:
    writer = pypdf_lib.PdfWriter()
    for _ in range(n):
        writer.add_blank_page(width=120, height=90)
    if meta:
        writer.add_metadata(meta)
    with open(path, "wb") as fh:
        writer.write(fh)
    return path.read_bytes()


def test_page_count(tmp_path, capsys, pypdf_lib):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "three.pdf"
    before = _pdf_with_text(src, ["one", "two", "three"])
    code, out, err = _call(pypdf_script, "page-count", src, capsys=capsys)
    assert (code, out, err) == (0, "pages=3", "")
    assert src.read_bytes() == before
    not_pdf = tmp_path / "words.pdf"
    not_pdf.write_text("not a pdf at all")
    code, _o, err = _call(pypdf_script, "page-count", not_pdf, capsys=capsys)
    assert code == 1 and err.startswith(f"not a PDF pypdf can read: {not_pdf}")


def test_metadata(tmp_path, capsys, pypdf_lib):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "report.pdf"
    before = _blank_pdf(pypdf_lib, src, meta={"/Title": "Quarterly", "/Author": "The Owner"})
    code, out, err = _call(pypdf_script, "metadata", src, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith("pages=1 ") and 'title="Quarterly"' in out and 'author="The Owner"' in out
    bare = tmp_path / "bare.pdf"
    _pdf_with_text(bare, ["x"])
    code, out, _e = _call(pypdf_script, "metadata", bare, capsys=capsys)
    assert code == 0 and out == "pages=1 metadata=none"
    assert src.read_bytes() == before


def test_extract_text(tmp_path, capsys, pypdf_lib):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "three.pdf"
    before = _pdf_with_text(src, ["hello one", "hello two", "hello three"])
    code, out, err = _call(pypdf_script, "extract-text", src, capsys=capsys)
    assert (code, err) == (0, "") and "hello one" in out and "hello three" in out
    code, out, _e = _call(pypdf_script, "extract-text", src, "--pages", "2-3", capsys=capsys)
    assert code == 0 and "hello one" not in out and "hello two" in out and "hello three" in out
    code, out, _e = _call(pypdf_script, "extract-text", src, "--pages", "2", capsys=capsys)
    assert code == 0 and out.strip() == "hello two"
    for bad, why in (("5", "outside 1-3"), ("3-2", "outside 1-3"), ("x", "1-based"), ("0", "outside 1-3")):
        code, _o, err = _call(pypdf_script, "extract-text", src, "--pages", bad, capsys=capsys)
        assert code == 1 and why in err, bad
    blank = tmp_path / "blank.pdf"
    _blank_pdf(pypdf_lib, blank, n=2)
    code, out, _e = _call(pypdf_script, "extract-text", blank, capsys=capsys)
    assert code == 0 and out.startswith("(no text on pages 1-2 of blank.pdf")
    # --dest writes the text as a file beside the input, never over it
    dest = tmp_path / "three.txt"
    code, out, err = _call(pypdf_script, "extract-text", src, "--pages", "1-2", "--dest", dest, capsys=capsys)
    assert (code, err) == (0, "") and out.startswith(f"wrote {dest} (pages 1-2 of 3, ")
    assert "hello one" in dest.read_text() and "hello three" not in dest.read_text()
    code, _o, err = _call(pypdf_script, "extract-text", src, "--dest", src, capsys=capsys)
    assert code == 1 and err == f"never writes over the input: {src}"
    assert src.read_bytes() == before


def test_split(tmp_path, capsys, pypdf_lib):
    """source: spec proposals/instruments.md P4.0 (the xlii-owned scripts)"""
    src = tmp_path / "deck.pdf"
    before = _pdf_with_text(src, ["alpha", "bravo", "charlie"])
    out_dir = tmp_path / "pages"
    code, _o, err = _call(pypdf_script, "split", src, out_dir, capsys=capsys)
    assert code == 1 and err == f"no such folder: {out_dir}"
    out_dir.mkdir()
    code, out, err = _call(pypdf_script, "split", src, out_dir, capsys=capsys)
    assert (code, err) == (0, "") and out == f"wrote 3 files deck-001.pdf ... deck-003.pdf -> {out_dir}"
    names = sorted(p.name for p in out_dir.iterdir())
    assert names == ["deck-001.pdf", "deck-002.pdf", "deck-003.pdf"]
    for i, name in enumerate(names):
        reader = pypdf_lib.PdfReader(str(out_dir / name))
        assert len(reader.pages) == 1 and ["alpha", "bravo", "charlie"][i] in reader.pages[0].extract_text()
    assert src.read_bytes() == before
    one = tmp_path / "one.pdf"
    _pdf_with_text(one, ["solo"])
    code, out, _e = _call(pypdf_script, "split", one, out_dir, capsys=capsys)
    assert code == 0 and out == f"wrote 1 file one-001.pdf -> {out_dir}"


def test_merge(tmp_path, capsys, pypdf_lib):
    """source: shape"""
    folder = tmp_path / "parts"
    folder.mkdir()
    befores = {
        "b.pdf": _pdf_with_text(folder / "b.pdf", ["bravo"]),
        "a.pdf": _pdf_with_text(folder / "a.pdf", ["alpha", "alpha two"]),
    }
    (folder / "notes.txt").write_text("not a pdf")
    dest = tmp_path / "all.pdf"
    code, out, err = _call(pypdf_script, "merge", folder, dest, capsys=capsys)
    assert (code, err) == (0, "") and out == f"wrote {dest} (2 files, 3 pages, in name order)"
    reader = pypdf_lib.PdfReader(str(dest))
    assert len(reader.pages) == 3
    assert "alpha" in reader.pages[0].extract_text() and "bravo" in reader.pages[2].extract_text()
    for name, raw in befores.items():
        assert (folder / name).read_bytes() == raw
    code, _o, err = _call(pypdf_script, "merge", folder, folder / "a.pdf", capsys=capsys)
    assert code == 1 and err == f"never writes over the input: {folder / 'a.pdf'}"
    empty = tmp_path / "empty"
    empty.mkdir()
    code, _o, err = _call(pypdf_script, "merge", empty, tmp_path / "none.pdf", capsys=capsys)
    assert code == 1 and err == f"no .pdf files in {empty}"
    assert (folder / "a.pdf").read_bytes() == befores["a.pdf"]
