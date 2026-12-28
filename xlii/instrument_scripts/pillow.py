"""Pillow verbs — the ``pillow`` stock card (xlii/stock_plugins/pillow.md).

``python -m xlii.instrument_scripts.pillow <verb> …``: identify · resize ·
thumbnail · convert-format · crop · strip-exif · montage. Each verb opens the
input as one of the raster formats the card names (never by sniffing into a
format with a decoder that runs a program — an EPS named ``.png`` is refused,
not handed to Ghostscript), bounds what it reads and what it makes at
``MAX_PIXELS``, writes a NEW file where asked and leaves every other file
alone; the result is one line. Pillow is imported inside the verb, so a
missing library is a one-line reason.
"""

from __future__ import annotations

import argparse
import io
import math
import sys
import warnings
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import MAX_PIXELS, Parser, Refusal, dest_file, input_file, input_folder, play, whole, write_new

FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF", "ICO", "PPM")     # decoders that are code, not a program
MONTAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
_KEEP_INFO = frozenset({"icc_profile", "transparency", "dpi"})               # pixels, not provenance


def _open(path: Path) -> Any:
    """The input as an image: one of FORMATS, within MAX_PIXELS by its
    header before a pixel is decoded, the first frame of an animation."""
    from PIL import Image, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(path, formats=FORMATS)
            w, h = img.size
            if w * h > MAX_PIXELS:
                raise Refusal(f"image is {w}x{h}, over the {MAX_PIXELS // 1_000_000} MP cap: {path.name}")
            img.load()
    except Refusal:
        raise
    except UnidentifiedImageError:
        raise Refusal(f"not an image this card reads ({', '.join(f.lower() for f in FORMATS)}): {path}") from None
    except Image.DecompressionBombWarning:
        raise Refusal(f"image declares a size over the {MAX_PIXELS // 1_000_000} MP cap: {path.name}") from None
    except Image.DecompressionBombError as e:
        raise Refusal(f"image over the {MAX_PIXELS // 1_000_000} MP cap: {e}") from None
    except (OSError, ValueError) as e:
        raise Refusal(f"cannot read {path}: {e}") from None
    return img


def _out_cap(w: int, h: int, what: str) -> None:
    if w * h > MAX_PIXELS:
        raise Refusal(f"{what} would be {w}x{h}, over the {MAX_PIXELS // 1_000_000} MP cap")


def _format_for(dest: Path) -> str:
    from PIL import Image

    fmt = Image.registered_extensions().get(dest.suffix.lower())
    if not fmt or fmt not in Image.SAVE:
        raise Refusal(f"dest extension {dest.suffix or '(none)'} is not a format Pillow writes: {dest.name}")
    return fmt


def _render(img: Any, fmt: str) -> bytes:
    """The image as *fmt* bytes; a mode the format cannot hold (CMYK or a
    palette into PNG, alpha into JPEG) is converted once and retried."""
    buf = io.BytesIO()
    try:
        img.save(buf, format=fmt)
        return buf.getvalue()
    except (ValueError, OSError) as first:
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        try:
            buf = io.BytesIO()
            img.convert("RGBA" if has_alpha and fmt not in ("JPEG", "BMP", "PPM", "PCX") else "RGB").save(buf, format=fmt)
            return buf.getvalue()
        except (ValueError, OSError):
            raise Refusal(f"cannot write {fmt.lower()} from mode {img.mode}: {first}") from None


def _save(img: Any, dest: Path) -> str:
    """Publish *img* as a NEW file at *dest*; returns the format written."""
    fmt = _format_for(dest)
    data = _render(img, fmt)
    write_new(dest, lambda fh: fh.write(data))
    return fmt


def _positive(name: str, value: Optional[int]) -> int:
    if value is None or value <= 0:
        raise Refusal(f"{name} is a whole number above 0, got {value!r}")
    return value


def _box(raw: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in str(raw).split(",")]
    if len(parts) != 4 or not all(p.lstrip("-").isdigit() for p in parts):
        raise Refusal(f"box is four whole numbers L,T,R,B (pixels), got {raw!r}")
    left, top, right, bottom = (int(p) for p in parts)
    return left, top, right, bottom


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def identify(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    img = _open(src)
    try:
        has_exif = bool(img.getexif())
    except Exception:  # noqa: BLE001 — a damaged EXIF block is still "present"
        has_exif = True
    return (f"format={img.format or '?'} size={img.width}x{img.height} mode={img.mode} "
            f"exif={'yes' if has_exif else 'no'}")


def resize(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    dest = dest_file(args.dest, src)
    if args.width is None and args.height is None:
        raise Refusal("resize needs --width and/or --height")
    w = _positive("width", args.width) if args.width is not None else None
    h = _positive("height", args.height) if args.height is not None else None
    img = _open(src)
    if w is None:
        w = max(1, round(img.width * h / img.height))
    elif h is None:
        h = max(1, round(img.height * w / img.width))
    _out_cap(w, h, "the resized image")
    from PIL import Image

    fmt = _save(img.resize((w, h), Image.Resampling.LANCZOS), dest)
    return f"wrote {dest} ({w}x{h} {fmt}, from {img.width}x{img.height})"


def thumbnail(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    dest = dest_file(args.dest, src)
    size = _positive("size", args.size)
    img = _open(src)
    img.thumbnail((size, size))                 # keeps the aspect, never enlarges
    fmt = _save(img, dest)
    return f"wrote {dest} ({img.width}x{img.height} {fmt}, longest side at most {size})"


def convert_format(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    dest = dest_file(args.dest, src)
    if not dest.suffix:
        raise Refusal(f"dest needs an extension, it picks the format (.png, .jpg, .webp, ...): {args.dest}")
    img = _open(src)
    fmt = _save(img, dest)
    return f"wrote {dest} ({img.format or '?'} -> {fmt}, {img.width}x{img.height})"


def crop(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    dest = dest_file(args.dest, src)
    left, top, right, bottom = _box(args.box)
    img = _open(src)
    if not (0 <= left < right <= img.width and 0 <= top < bottom <= img.height):
        raise Refusal(f"box {args.box} is empty or outside the image ({img.width}x{img.height}); "
                      "L,T,R,B with L<R and T<B")
    fmt = _save(img.crop((left, top, right, bottom)), dest)
    return f"wrote {dest} ({right - left}x{bottom - top} {fmt}, box {args.box})"


def strip_exif(args: argparse.Namespace) -> str:
    src = input_file(args.file)
    dest = dest_file(args.dest, src)
    img = _open(src)
    # Pillow writes EXIF / XMP only when asked to at save time, so a plain
    # re-save already drops them; the info dict is pruned too so nothing a
    # later Pillow might carry over by default (comments, XMP) survives.
    clean = img.copy()
    clean.info = {k: v for k, v in img.info.items() if k in _KEEP_INFO}
    fmt = _save(clean, dest)
    return f"wrote {dest} ({clean.width}x{clean.height} {fmt}, EXIF and other metadata dropped)"


def montage(args: argparse.Namespace) -> str:
    folder = input_folder(args.folder)
    files = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in MONTAGE_SUFFIXES),
                   key=lambda p: p.name)
    if not files:
        raise Refusal(f"no images in {folder} (png, jpeg, webp, gif)")
    dest = dest_file(args.dest, folder, *files)
    cols = _positive("cols", args.cols)
    cell = _positive("cell", args.cell)
    rows = math.ceil(len(files) / cols)
    _out_cap(cols * cell, rows * cell, "the sheet")
    from PIL import Image

    sheet = Image.new("RGB", (cols * cell, rows * cell), "white")
    for i, path in enumerate(files):
        tile = _open(path)
        tile.thumbnail((cell, cell))
        x = (i % cols) * cell + (cell - tile.width) // 2
        y = (i // cols) * cell + (cell - tile.height) // 2
        if tile.mode in ("RGBA", "LA") or (tile.mode == "P" and "transparency" in tile.info):
            tile = tile.convert("RGBA")
            sheet.paste(tile, (x, y), tile)
        else:
            sheet.paste(tile.convert("RGB"), (x, y))
    fmt = _save(sheet, dest)
    return (f"wrote {dest} ({len(files)} images, {cols} per row, {cell}px cells, "
            f"{sheet.width}x{sheet.height} {fmt})")


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.pillow",
               description="Pillow verbs for the pillow instrument card; a verb only ever writes a new file.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    s = sub.add_parser("identify", help="format, size, mode, has-exif")
    s.add_argument("file")
    s.set_defaults(verb_fn=identify)

    s = sub.add_parser("resize", help="resize to --width and/or --height; one given, the other follows the aspect")
    s.add_argument("file")
    s.add_argument("dest")
    s.add_argument("--width", type=whole)
    s.add_argument("--height", type=whole)
    s.set_defaults(verb_fn=resize)

    s = sub.add_parser("thumbnail", help="fit inside --size x --size, aspect kept, never enlarged")
    s.add_argument("file")
    s.add_argument("dest")
    s.add_argument("--size", type=whole, required=True)
    s.set_defaults(verb_fn=thumbnail)

    s = sub.add_parser("convert-format", help="write the image in the format the dest extension names")
    s.add_argument("file")
    s.add_argument("dest")
    s.set_defaults(verb_fn=convert_format)

    s = sub.add_parser("crop", help="cut --box L,T,R,B (pixels) to a new file")
    s.add_argument("file")
    s.add_argument("dest")
    s.add_argument("--box", required=True)
    s.set_defaults(verb_fn=crop)

    s = sub.add_parser("strip-exif", help="the same pixels without EXIF and other metadata")
    s.add_argument("file")
    s.add_argument("dest")
    s.set_defaults(verb_fn=strip_exif)

    s = sub.add_parser("montage", help="every image in a folder (by name) on one sheet, --cols per row, --cell px each")
    s.add_argument("folder")
    s.add_argument("dest")
    s.add_argument("--cols", type=whole, required=True)
    s.add_argument("--cell", type=whole, required=True)
    s.set_defaults(verb_fn=montage)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
