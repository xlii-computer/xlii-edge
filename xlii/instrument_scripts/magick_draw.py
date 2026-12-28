"""The sketchbook — the ``magick`` stock card's ``draw`` (proposals/instruments.md P5.1).

``python -m xlii.instrument_scripts.magick_draw draw <output> --recipe=<args> [--input1 <file> …]``

A recipe is ImageMagick 7's own argument language — generators (``xc:``,
``gradient:``, ``label:`` …), draws, stacks in parentheses, layers — written
WITHOUT the leading ``magick`` and WITHOUT the output. The language can read
any file (``label:@file``, ``text:``, a bare path, ``-fill <image>``), fetch
a URL, run a script (``msl:``) or write a second file (``-write``), so it
never reaches ImageMagick as written. Two walls:

1. **The token checker** (:func:`check_recipe`, pure, no program run): the
   recipe is split like a shell would and every token is placed — an option
   on :data:`OPTIONS` with its arguments, each argument checked by its kind
   (a geometry, a color, a number, a name off a list, literal text, a
   ``-draw`` string parsed primitive by primitive), a parenthesis, a
   generator on :data:`GENERATORS`, or exactly ``$1`` / ``$2`` / ``$3`` —
   the pictures named as ``input1`` … ``input3``, the only way a file is
   read. Anything else is refused by name before ImageMagick runs.
2. **ImageMagick's own security policy** (``magick_policy.xml`` beside this
   file): each draw gets a private work folder holding copies of the named
   pictures and the one output; the policy is written for that folder and
   ImageMagick runs with ``MAGICK_CONFIGURE_PATH`` pointing at it, every
   ``MAGICK_*`` from the caller's environment dropped, a throwaway HOME, the
   work folder as its cwd, and ``-limit`` flags in argv. The policy denies
   every delegate, every coder but the generators and the four picture
   formats, every path but the work folder, and every ``@file``. Before a
   draw, ``magick -list policy`` must name that policy file AND a must-fail
   probe — a picture just outside the work folder — must be refused by the
   policy, or nothing runs. Every ImageMagick run is its own process group,
   killed whole on a timeout.

The output is one NEW file (:func:`dest_file` / :func:`write_new`), .png,
.jpg, .webp or .gif, drawn inside the work folder, checked by its header and
size, then published. ImageMagick 7 only: the ``magick`` entry point. A box
with only ``convert`` (ImageMagick 6, or GraphicsMagick's wrapper) cannot run
a recipe's parenthesised stacks, and is refused by name.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from xlii.instrument_scripts import MAX_PIXELS, Parser, Refusal, dest_file, input_file, play, write_new

POLICY_FILE = Path(__file__).with_name("magick_policy.xml")
WORK_MARK = "XLII_WORK"
MAX_SIDE = 8192                    # the policy's width / height, and the check on what was drawn
MAX_RECIPE = 8000                  # characters
MAX_TOKENS = 600
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAGICK_TIMEOUT = 40.0              # seconds; ImageMagick's own time limit is 30, the card's door waits 60
LIMITS = (("memory", "256MiB"), ("map", "512MiB"), ("disk", "1GiB"), ("area", "64MP"), ("width", str(MAX_SIDE)),
          ("height", str(MAX_SIDE)), ("list-length", "256"), ("time", "30"), ("thread", "2"))
OUTPUT_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".gif": "GIF"}
INPUT_SLOTS = ("$1", "$2", "$3")

# --------------------------------------------------------------------------- #
#  argument kinds
# --------------------------------------------------------------------------- #

_NUMBER = re.compile(r"^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?%?$")
_GEOMETRY = re.compile(r"^[0-9xX.+\-%!<>^@]{1,40}$")
_NUMLIST = re.compile(r"^[0-9.,%+\-\s]{1,400}$")
_INDEXES = re.compile(r"^-?\d{1,4}(?:-{1,2}\d{1,4})?(?:,-?\d{1,4}(?:-{1,2}\d{1,4})?)*$")
_WORD = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
_FONT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,63}$")
_FONT_FILE = re.compile(r"\.(?:ttf|ttc|otf|otc|pfa|pfb|afm|dfont|woff2?|pcf|bdf)$", re.I)
_COLOR_NAME = re.compile(r"^[A-Za-z]{1,30}[0-9]{0,3}$")
_COLOR_HEX = re.compile(r"^#(?:[0-9A-Fa-f]{3,4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8}|[0-9A-Fa-f]{12}|[0-9A-Fa-f]{16})$")
_COLOR_FN = re.compile(r"^(?:s?rgba?|hsla?|hsba?|hwba?|gray|graya|grey|greya|cmyka?|lab|lch|icc-color)\("
                       r"[0-9.%,\s]{1,80}\)$", re.I)
_PREFIX = re.compile(r"^([A-Za-z][A-Za-z0-9_-]{0,23}):(.*)$", re.S)
_IMAGE_SUFFIX = re.compile(r"\.(?:png|jpe?g|gif|webp|bmp|tiff?|svg|svgz|pdf|eps|ps|ai|mvg|msl|txt|ico|heic|avif|jxl|"
                           r"miff|mpc|xcf|psd|ppm|pgm|pbm|pnm|exr|hdr|dds|tga|pcx|xpm|xbm|html?|json|xml)$", re.I)

GRAVITIES = frozenset({"none", "center", "east", "forget", "northeast", "north", "northwest", "southeast", "south",
                       "southwest", "west"})
LAYER_METHODS = frozenset({"merge", "flatten", "mosaic", "trimbounds", "coalesce", "dispose", "optimize",
                           "optimizeplus", "optimizetransparency", "removedups", "removezero", "compareany",
                           "compareclear", "compareoverlay"})
ALPHA_METHODS = frozenset({"on", "off", "set", "opaque", "transparent", "extract", "copy", "shape", "remove",
                           "background", "activate", "deactivate", "associate", "disassociate", "discrete"})
TYPES = frozenset({"bilevel", "grayscale", "grayscalealpha", "palette", "palettealpha", "palettebilevelalpha",
                   "truecolor", "truecoloralpha", "colorseparation", "colorseparationalpha", "optimize"})
PATTERNS = frozenset({
    "bricks", "checkerboard", "circles", "crosshatch", "crosshatch30", "crosshatch45", "fishscales", "gray0",
    "gray5", "gray10", "gray15", "gray20", "gray25", "gray30", "gray35", "gray40", "gray45", "gray50", "gray55",
    "gray60", "gray65", "gray70", "gray75", "gray80", "gray85", "gray90", "gray95", "gray100", "hexagons",
    "horizontal", "horizontal2", "horizontal3", "horizontalsaw", "hs_bdiagonal", "hs_cross", "hs_diagcross",
    "hs_fdiagonal", "hs_horizontal", "hs_vertical", "left30", "left45", "leftshingle", "octagons", "right30",
    "right45", "rightshingle", "smallfishscales", "vertical", "vertical2", "vertical3", "verticalbricks",
    "verticalleftshingle", "verticalrightshingle", "verticalsaw",
})


def _flat(word: str) -> str:
    return word.lower().replace("-", "").replace("_", "")


def _say(token: str) -> str:
    """A token as a reason quotes it: one line, at most 60 characters."""
    t = " ".join(str(token).split())
    return repr(t if len(t) <= 60 else t[:57] + "...")


def check_color(value: str, where: str) -> str:
    """A color: a name (snow4), #hex, or rgb(…)/hsl(…)/… of numbers. IM7
    reads a -fill / -stroke that is not a color as an IMAGE FILE, so anything
    else is refused."""
    v = value.strip()
    if _COLOR_NAME.match(v) or _COLOR_HEX.match(v) or _COLOR_FN.match(v):
        return v
    if v.lower().startswith("url("):
        raise Refusal(f"{where}: url(…) is a reference, never a color here: {_say(value)}")
    raise Refusal(f"{where} takes a color (a name like snow4, #rrggbb, rgb(…)), got {_say(value)} — "
                  "anything else ImageMagick would read as a file")


def percent_escape(value: str) -> str:
    """The first percent escape in *value* (``%f``, ``%[w]``), or ''. ``%%``
    is a literal percent and is skipped as a pair."""
    i = 0
    while i < len(value):
        if value[i] == "%":
            nxt = value[i + 1:i + 2]
            if nxt == "%":
                i += 2
                continue
            if nxt == "[" or (nxt.isascii() and nxt.isalpha()):
                return "%" + nxt
        i += 1
    return ""


def check_text(value: str, where: str) -> str:
    """Literal text: never ``@file`` (ImageMagick reads the file as the text),
    never a percent escape — ``%`` before a letter or ``[`` (``%f`` / ``%d``
    / ``%i`` / ``%o`` draw a file name or the work folder's path, ``%[…]``
    reads properties, options and fx). A ``%`` before a space, a digit or the
    end (``50 %``) is just a character, and so is ``%%``."""
    if value.lstrip().startswith("@"):
        raise Refusal(f"{where}: text never starts with @ — @name reads that file as the text: {_say(value)}")
    escape = percent_escape(value)
    if escape:
        raise Refusal(f"{where}: {escape} is a percent escape — ImageMagick fills it in (a file name, a path, "
                      f"a property, fx); literal text only (write %% for a literal %): {_say(value)}")
    if "\x00" in value or len(value) > 500:
        raise Refusal(f"{where}: text is at most 500 plain characters")
    return value


def _check_number(v: str, where: str) -> None:
    if not _NUMBER.match(v):
        raise Refusal(f"{where} takes a number, got {_say(v)}")


def _check_geometry(v: str, where: str) -> None:
    if not _GEOMETRY.match(v) or not re.search(r"\d", v) or v.startswith("@"):
        raise Refusal(f"{where} takes a geometry (320x90, 80x3+3+3, 50%), got {_say(v)}")


def _check_numlist(v: str, where: str) -> None:
    if not _NUMLIST.match(v) or not re.search(r"\d", v):
        raise Refusal(f"{where} takes numbers (10%,90% or 100,50,100), got {_say(v)}")


def _check_sampling(v: str, where: str) -> None:
    if not re.match(r"^[0-9][0-9x:.,]{0,19}$", v):
        raise Refusal(f"{where} takes 2x2 or 4:2:0, got {_say(v)}")


def _check_indexes(v: str, where: str) -> None:
    if not _INDEXES.match(v):
        raise Refusal(f"{where} takes image indexes (0, -1, 1,2, 0--1), got {_say(v)}")


def _check_rotate(v: str, where: str) -> None:
    if not re.match(r"^[-+]?\d+(?:\.\d+)?[<>]?$", v):
        raise Refusal(f"{where} takes degrees (90, -15.5, 90>), got {_say(v)}")


def _check_font(v: str, where: str) -> None:
    """A font by NAME (DejaVu-Sans, Helvetica) — never a path or a font file:
    the policy guards image paths, not the font loader."""
    if "/" in v or "\\" in v or v.startswith("~") or v.startswith(".") or not _FONT.match(v) or _FONT_FILE.search(v):
        raise Refusal(f"{where} takes a font name (DejaVu-Sans), never a path or a font file: {_say(v)}")


def _one_of(names: frozenset, what: str) -> Callable[[str, str], None]:
    def check(v: str, where: str) -> None:
        if _flat(v) not in {_flat(n) for n in names}:
            raise Refusal(f"{where}: {_say(v)} is not a {what} the sketchbook takes ({', '.join(sorted(names))})")
    return check


def _word(v: str, where: str) -> None:
    if not _WORD.match(v):
        raise Refusal(f"{where} takes one name (Over, sRGB, Arc), got {_say(v)}")


# --------------------------------------------------------------------------- #
#  -draw: the primitives, one by one
# --------------------------------------------------------------------------- #

_MVG_TOKEN = re.compile(r"""'[^']*'|"[^"]*"|\{[^}]*\}|[A-Za-z][A-Za-z0-9_-]*\([^)]*\)|[^\s,'"{}]+""")
_PATH_DATA = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9eE.,+\-\s]{1,4000}$")
_SHAPES = {"point": 2, "line": 4, "rectangle": 4, "roundrectangle": 6, "arc": 6, "ellipse": 6, "circle": 4}
_POINT_LISTS = frozenset({"polyline", "polygon", "bezier"})
_PAINT_METHODS = frozenset({"point", "replace", "floodfill", "filltoborder", "reset"})
_TRANSFORMS = {"affine": 6, "translate": 2, "scale": 2, "rotate": 1, "skewx": 1, "skewy": 1, "viewbox": 4}
_SETTINGS_NUMBER = frozenset({"stroke-width", "font-size", "fill-opacity", "stroke-opacity", "opacity",
                              "stroke-miterlimit", "stroke-dashoffset", "interline-spacing", "interword-spacing",
                              "kerning", "stroke-antialias", "text-antialias"})
_SETTINGS_COLOR = frozenset({"fill", "stroke", "text-undercolor"})
_SETTINGS_WORD = {
    "gravity": GRAVITIES,
    "stroke-linecap": frozenset({"butt", "round", "square"}),
    "stroke-linejoin": frozenset({"miter", "round", "bevel"}),
    "fill-rule": frozenset({"evenodd", "nonzero"}),
    "decorate": frozenset({"none", "underline", "overline", "line-through"}),
}
_REFUSED_PRIMITIVES = {
    "image": "image reads a file — a picture comes in only as input1..input3 named $1..$3",
    "use": "use draws a stored element by reference",
    "clip-path": "clip-path refers to a stored path",
    "class": "class refers to stored styles",
    "font-family": "name a font with -font",
}


def _unquote(tok: str) -> Optional[str]:
    if len(tok) >= 2 and ((tok[0] == tok[-1] and tok[0] in "'\"") or (tok[0] == "{" and tok[-1] == "}")):
        return tok[1:-1]
    return None


def check_draw(value: str, where: str = "-draw") -> str:
    """A ``-draw`` string, primitive by primitive: shapes take numbers, text
    takes a quoted literal, settings take a color / number / name off a
    list, ``push`` / ``pop`` only a graphic-context. ``image``, ``url(…)``,
    ``@file`` and every other primitive are refused by name."""
    text = value.strip()
    if not text:
        raise Refusal(f"{where} is empty")
    if text.startswith("@"):
        raise Refusal(f"{where}: @name reads a file of draw commands — write the primitives here: {_say(value)}")
    if len(text) > 8000:
        raise Refusal(f"{where} is at most 8000 characters")
    tokens = _MVG_TOKEN.findall(text)
    if re.sub(r"[\s,]", "", _MVG_TOKEN.sub("", text)):
        raise Refusal(f"{where}: unbalanced quotes or braces in {_say(value)}")
    i = 0

    def numbers(n: int, prim: str) -> None:
        nonlocal i
        got = tokens[i:i + n]
        if len(got) < n or not all(_NUMBER.match(t) for t in got):
            raise Refusal(f"{where}: {prim} takes {n} numbers ({' '.join(got) or 'none given'})")
        i += n

    while i < len(tokens):
        raw = tokens[i]
        prim = raw.lower()
        i += 1
        if "url(" in prim:
            raise Refusal(f"{where}: url(…) is refused — it refers to something outside the draw: {_say(raw)}")
        if prim.startswith("@"):
            raise Refusal(f"{where}: @name reads a file: {_say(raw)}")
        if prim in _REFUSED_PRIMITIVES:
            raise Refusal(f"{where}: {_REFUSED_PRIMITIVES[prim]} — refused: {_say(value)}")
        if prim in _SHAPES:
            numbers(_SHAPES[prim], prim)
        elif prim in _POINT_LISTS:
            start = i
            while i < len(tokens) and _NUMBER.match(tokens[i]):
                i += 1
            count = i - start
            if count < 4 or count % 2:
                raise Refusal(f"{where}: {prim} takes x,y pairs, at least two")
        elif prim in ("color", "alpha", "matte"):
            numbers(2, prim)
            method = tokens[i].lower() if i < len(tokens) else ""
            if method not in _PAINT_METHODS:
                raise Refusal(f"{where}: {prim} takes a method ({', '.join(sorted(_PAINT_METHODS))}), got {_say(method)}")
            i += 1
        elif prim == "text":
            numbers(2, prim)
            body = _unquote(tokens[i]) if i < len(tokens) else None
            if body is None:
                raise Refusal(f"{where}: text takes x,y and a quoted string ('50 %')")
            check_text(body, f"{where} text")
            i += 1
        elif prim == "path":
            body = _unquote(tokens[i]) if i < len(tokens) else None
            if body is None or not _PATH_DATA.match(body):
                raise Refusal(f"{where}: path takes quoted SVG path data (M 10,10 L 50,50 Z)")
            i += 1
        elif prim in ("push", "pop"):
            what = tokens[i].lower() if i < len(tokens) else ""
            if what != "graphic-context":
                raise Refusal(f"{where}: {prim} takes graphic-context only, got {_say(what)}")
            i += 1
        elif prim in _TRANSFORMS:
            numbers(_TRANSFORMS[prim], prim)
        elif prim in _SETTINGS_NUMBER:
            numbers(1, prim)
        elif prim in _SETTINGS_COLOR:
            if i >= len(tokens):
                raise Refusal(f"{where}: {prim} takes a color")
            tok = tokens[i]
            check_color(_unquote(tok) if _unquote(tok) is not None else tok, f"{where} {prim}")
            i += 1
        elif prim in _SETTINGS_WORD:
            word = (_unquote(tokens[i]) or tokens[i]) if i < len(tokens) else ""
            _one_of(_SETTINGS_WORD[prim], prim)(word, f"{where} {prim}")
            i += 1
        elif prim == "stroke-dasharray":
            if i < len(tokens) and tokens[i].lower() == "none":
                i += 1
            else:
                start = i
                while i < len(tokens) and _NUMBER.match(tokens[i]):
                    i += 1
                if i == start:
                    raise Refusal(f"{where}: stroke-dasharray takes numbers or none")
        elif prim == "font":
            name = (_unquote(tokens[i]) or tokens[i]) if i < len(tokens) else ""
            _check_font(name, f"{where} font")
            i += 1
        else:
            raise Refusal(f"{where}: {_say(raw)} is not a primitive the sketchbook draws "
                          "(point line rectangle roundrectangle arc ellipse circle polyline polygon bezier path "
                          "color alpha text, fill stroke stroke-width font-size gravity, push/pop graphic-context)")
    return value


# --------------------------------------------------------------------------- #
#  the options, with their arguments
# --------------------------------------------------------------------------- #

IMAGE = "image"           # an argument read as a picture: a generator or $1..$3 (-tile)

#: Every option the sketchbook takes, with the kind of each argument. Anything
#: not here is refused by name — -write / +write (a second output), -read,
#: -script, -fx / -process (languages), -define / -set / -limit (settings that
#: reach the policy, the coders or the limits), -texture / -profile / -mask
#: (they read files), -print / -format / -identify (they report), and the rest.
OPTIONS: dict[str, tuple] = {
    "-size": (_check_geometry,), "+size": (),
    "-stroke": (check_color,), "-strokewidth": (_check_number,),
    "-fill": (check_color,), "-background": (check_color,), "-bordercolor": (check_color,),
    "-mattecolor": (check_color,), "-undercolor": (check_color,), "-transparent": (check_color,),
    "-tile": (IMAGE,), "+tile": (),
    "-draw": (check_draw,),
    "-annotate": (_check_geometry, check_text),
    "-pointsize": (_check_number,), "-font": (_check_font,), "-kerning": (_check_number,),
    "-interline-spacing": (_check_number,), "-interword-spacing": (_check_number,),
    "-antialias": (), "+antialias": (),
    "-gravity": (_one_of(GRAVITIES, "gravity"),), "+gravity": (),
    "-shadow": (_check_geometry,),
    "-layers": (_one_of(LAYER_METHODS, "layers method"),),
    "-append": (), "+append": (),
    "-extent": (_check_geometry,), "-trim": (), "+repage": (), "-repage": (_check_geometry,),
    "-page": (_check_geometry,), "+page": (),
    "-insert": (_check_indexes,),
    "+clone": (), "-clone": (_check_indexes,), "+swap": (), "-swap": (_check_indexes,),
    "+delete": (), "-delete": (_check_indexes,),
    "-resize": (_check_geometry,), "-scale": (_check_geometry,), "-rotate": (_check_rotate,),
    "-blur": (_check_geometry,), "-gaussian-blur": (_check_geometry,), "-sharpen": (_check_geometry,),
    "-compose": (_word,), "-composite": (), "-flatten": (), "-mosaic": (),
    "-border": (_check_geometry,), "-frame": (_check_geometry,),
    "-raise": (_check_geometry,), "+raise": (_check_geometry,), "-vignette": (_check_geometry,),
    "-alpha": (_one_of(ALPHA_METHODS, "alpha method"),),
    "-colorize": (_check_numlist,), "-modulate": (_check_numlist,), "-level": (_check_numlist,),
    "-negate": (), "+negate": (), "-flop": (), "-flip": (), "-strip": (),
    "-crop": (_check_geometry,), "-geometry": (_check_geometry,), "-shave": (_check_geometry,),
    "-density": (_check_geometry,), "-quality": (_check_number,), "-fuzz": (_check_number,),
    "-type": (_one_of(TYPES, "type"),), "-depth": (_check_number,), "-colorspace": (_word,),
    "-distort": (_word, _check_numlist), "+distort": (_word, _check_numlist),
    "-sampling-factor": (_check_sampling,),
}

#: The options refused with a reason of their own (any other option not on
#: OPTIONS is refused as "not an option the sketchbook takes").
REFUSED_OPTIONS = {
    "-write": "a second output; the one output is output=",
    "+write": "a second output; the one output is output=",
    "-read": "it reads a file; a picture comes in only as input1..input3 named $1..$3",
    "-script": "it runs a file of commands",
    "-fx": "it is a language",
    "-process": "it runs a filter module",
    "-define": "it reaches coder and policy settings",
    "-set": "it reaches properties and the output's file name",
    "-limit": "the sketchbook sets its own limits",
    "-texture": "it reads a file",
    "-profile": "it reads a file", "+profile": "it reads a file",
    "-mask": "it reads a file", "-read-mask": "it reads a file", "-write-mask": "it reads a file",
    "-clut": "it reads a second picture as a table", "-hald-clut": "it reads a second picture as a table",
    "-print": "it reports through escapes", "-format": "it reports through escapes", "-identify": "it reports",
    "-monitor": "it reports", "-debug": "it reports", "-log": "it reports", "-authenticate": "it opens encrypted files",
}

#: Pseudo-images that make a picture from nothing but their own argument.
GENERATORS = ("xc", "canvas", "gradient", "radial-gradient", "plasma", "pattern", "label", "caption")

_NOT_GENERATORS = {
    "text": "text: reads a file as the text",
    "msl": "msl: is ImageMagick's scripting language",
    "mvg": "mvg: reads a file of draw commands",
    "svg": "svg: reads an SVG file (and what it links)",
    "ephemeral": "ephemeral: reads a file and deletes it",
    "inline": "inline: decodes a picture carried in the argument",
    "fd": "fd: reads an open file descriptor",
    "mpr": "mpr: is a second, in-memory output",
    "url": "url: fetches from the network", "http": "a URL is never fetched", "https": "a URL is never fetched",
    "ftp": "a URL is never fetched", "file": "file: reads a path",
    "info": "info: is a second output", "null": "null: is not used here",
}


def _check_generator(token: str, where: str) -> None:
    m = _PREFIX.match(token)
    prefix = m.group(1).lower() if m else ""
    if not m or prefix not in GENERATORS:
        if prefix in _NOT_GENERATORS:
            raise Refusal(f"{where}: {_NOT_GENERATORS[prefix]} — refused: {_say(token)}")
        if token.startswith("|"):
            raise Refusal(f"{where}: |… runs a program — refused: {_say(token)}")
        if token == "-":
            raise Refusal(f"{where}: - reads standard input — refused")
        if token.startswith("@"):
            raise Refusal(f"{where}: @name reads that file — refused: {_say(token)}")
        if token.startswith("~") or "/" in token or "\\" in token:
            raise Refusal(f"{where}: {_say(token)} is a path — a picture comes in only as input1..input3 named $1..$3")
        if _IMAGE_SUFFIX.search(token.split("[", 1)[0]):
            raise Refusal(f"{where}: {_say(token)} is a file name — the output goes in output=, and a picture comes "
                          "in only as input1..input3 named $1..$3")
        if m:
            raise Refusal(f"{where}: {prefix}: is not a generator the sketchbook takes ({', '.join(g + ':' for g in GENERATORS)})")
        raise Refusal(f"{where}: {_say(token)} is not an option, a generator or $1..$3 — ImageMagick would read it as a file")
    body = m.group(2)
    if prefix in ("label", "caption"):
        check_text(body, prefix)
    elif prefix == "pattern":
        if body.lower() not in PATTERNS:
            raise Refusal(f"pattern: takes a named pattern (checkerboard, hexagons, bricks …), got {_say(body)}")
    elif body:
        parts = body.split("-") if prefix in ("gradient", "radial-gradient", "plasma") else [body]
        if len(parts) > 2:
            raise Refusal(f"{prefix}: takes one color or two (white-snow4), got {_say(body)}")
        for part in parts:
            check_color(part, f"{prefix}:")


@dataclass
class Recipe:
    """A checked recipe: the tokens in order, and which of them are pictures
    named by slot (index → ``$1``)."""
    tokens: list[str]
    slots: dict[int, str] = field(default_factory=dict)

    @property
    def used(self) -> set[str]:
        return set(self.slots.values())


def split_recipe(text: str) -> list[str]:
    """The recipe as a shell would split it: quotes, ``\\(`` and line
    continuations (a backslash at the end of a line) as in the owner's paste.
    A leading ``magick`` is dropped."""
    if len(text) > MAX_RECIPE:
        raise Refusal(f"the recipe is at most {MAX_RECIPE} characters")
    joined = re.sub(r"\\\r?\n", " ", text)
    try:
        tokens = shlex.split(joined, comments=False, posix=True)
    except ValueError as e:
        raise Refusal(f"the recipe does not split: {e}") from None
    if tokens and tokens[0].lower() == "magick":
        tokens = tokens[1:]
    if not tokens:
        raise Refusal("the recipe is empty — give ImageMagick's arguments without magick and without the output")
    if len(tokens) > MAX_TOKENS:
        raise Refusal(f"the recipe is at most {MAX_TOKENS} arguments")
    return tokens


def check_recipe(text: str) -> Recipe:
    """Place every token of *text* or refuse by name. Nothing is run."""
    tokens = split_recipe(text)
    recipe = Recipe(tokens=list(tokens))
    depth = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        where = f"argument {i + 1}"
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
            if depth < 0:
                raise Refusal(f"{where}: ) closes nothing")
        elif tok in INPUT_SLOTS:
            recipe.slots[i] = tok
        elif tok in OPTIONS:
            kinds = OPTIONS[tok]
            for k, kind in enumerate(kinds, start=1):
                if i + k >= len(tokens):
                    raise Refusal(f"{tok} takes {len(kinds)} argument{'s' if len(kinds) > 1 else ''}")
                arg = tokens[i + k]
                if kind == IMAGE:
                    if arg in INPUT_SLOTS:
                        recipe.slots[i + k] = arg
                    else:
                        _check_generator(arg, tok)
                else:
                    kind(arg, tok)
            i += len(kinds)
        elif tok in REFUSED_OPTIONS:
            raise Refusal(f"{where}: {tok} is refused — {REFUSED_OPTIONS[tok]}")
        elif len(tok) > 1 and tok[0] in "-+" and not _NUMBER.match(tok):
            raise Refusal(f"{where}: {tok} is not an option the sketchbook takes")
        else:
            _check_generator(tok, where)
        i += 1
    if depth:
        raise Refusal(f"the recipe opens {depth} more ( than it closes")
    return recipe




# --------------------------------------------------------------------------- #
#  the program, under its policy
# --------------------------------------------------------------------------- #

_SNIFF = ((b"\x89PNG\r\n\x1a\n", "PNG", ".png"), (b"\xff\xd8\xff", "JPEG", ".jpg"), (b"GIF87a", "GIF", ".gif"),
          (b"GIF89a", "GIF", ".gif"))


def sniff(head: bytes) -> tuple[str, str]:
    """(ImageMagick format, suffix) from a file's first bytes, or ('', '')."""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP", ".webp"
    for magic, fmt, suffix in _SNIFF:
        if head.startswith(magic):
            return fmt, suffix
    return "", ""


def find_magick() -> str:
    """ImageMagick 7's ``magick`` on PATH, or a refusal that names what is
    there instead."""
    exe = shutil.which("magick")
    if exe:
        return exe
    other = shutil.which("convert")
    if other:
        raise Refusal(f"the sketchbook draws with ImageMagick 7's magick, and it is not on PATH — {other} is "
                      "ImageMagick 6 or GraphicsMagick, which cannot run a recipe's ( … ) stacks; install ImageMagick 7")
    raise Refusal("the sketchbook draws with ImageMagick 7's magick, and it is not on PATH — install ImageMagick 7")


def magick_env(config_dir: Path, work: Path, home: Path) -> dict[str, str]:
    """The program's whole environment: no MAGICK_* of the caller's, the
    policy folder, a throwaway HOME (ImageMagick also reads policies under
    ~/.config/ImageMagick), the work folder for its temporary files."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
        "MAGICK_CONFIGURE_PATH": str(config_dir),
        "MAGICK_TEMPORARY_PATH": str(work),
    }
    if os.environ.get("TMPDIR"):
        env["TMPDIR"] = os.environ["TMPDIR"]          # where an AppImage mounts itself
    return env


_SAFE_PATH = re.compile(r"^/[A-Za-z0-9/._-]+$")


def write_policy(config_dir: Path, work: Path) -> Path:
    """The shipped policy with this draw's work folder in it. A work folder
    whose real path holds a glob character or XML would widen or break the
    pattern, so it is refused."""
    real = os.path.realpath(work)
    if not _SAFE_PATH.match(real):
        raise Refusal(f"the work folder's path {real!r} has characters the policy pattern cannot hold; set TMPDIR to a plain path")
    text = POLICY_FILE.read_text(encoding="utf-8")
    head, sep, tail = text.partition("<policymap>")
    if not sep or tail.count(WORK_MARK) != 1:          # the one pattern that opens the work folder
        raise Refusal(f"the shipped policy {POLICY_FILE} is not the sketchbook's")
    out = config_dir / "policy.xml"
    out.write_text(head + sep + tail.replace(WORK_MARK, real), encoding="utf-8")
    return out


def _magick_says(err: str) -> str:
    """ImageMagick's first complaint, without its ``@ error/file.c/Fn/123`` tail."""
    for line in (err or "").splitlines():
        line = line.strip()
        if line:
            return re.sub(r"\s*@\s*(?:error|fatal|warning)/\S+\s*$", "", line)[:300]
    return ""


def run_magick(argv: list[str], *, env: dict[str, str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    """Run ImageMagick in a session (process group) of its own. The AppImage
    is two processes (its runtime, then the real magick); on a timeout the
    whole group is killed, reaped, and ``TimeoutExpired`` raised."""
    proc = subprocess.Popen(  # noqa: S603 — a list, no shell; every token was checked
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=env, cwd=str(cwd), start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def policy_holds(exe: str, env: dict[str, str], cwd: Path, policy: Path) -> None:
    """ImageMagick 7, and it read the sketchbook's policy — else nothing is drawn."""
    try:
        ver = run_magick([exe, "-version"], env=env, cwd=cwd, timeout=15)
        listed = run_magick([exe, "-list", "policy"], env=env, cwd=cwd, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal(f"{exe} did not answer: {e}") from None
    first = (ver.stdout or "").splitlines()[0] if (ver.stdout or "").strip() else ""
    if "ImageMagick 7" not in first:
        raise Refusal(f"{exe} is not ImageMagick 7 ({first or 'no version line'}) — the sketchbook draws only with it")
    if f"Path: {policy}" not in (listed.stdout or ""):
        raise Refusal(f"{exe} did not load the sketchbook's security policy ({policy}) — nothing drawn")


# a 1x1 PNG: the picture the must-fail probe asks ImageMagick to read from outside the work folder
PROBE_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def policy_wins(exe: str, env: dict[str, str], work: Path, outside: Path) -> None:
    """Listed is not enough: the policy must DECIDE. ImageMagick is asked to
    read a real picture just outside the work folder (*outside*, in the
    draw's own root) and must refuse it by the security policy — a read that
    succeeds, or fails for any other reason, means nothing is drawn."""
    outside.write_bytes(PROBE_PNG)
    out = work / ".probe-out.png"
    try:
        cp = run_magick([exe, *limit_flags(), f"PNG:{outside}", f"PNG:{out}"], env=env, cwd=work, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal(f"{exe} did not answer the policy probe: {e}") from None
    finally:
        with contextlib.suppress(OSError):
            outside.unlink()
    wrote = out.exists() and out.stat().st_size > 0
    with contextlib.suppress(OSError):
        out.unlink()
    if cp.returncode == 0 or wrote or "not allowed by the security policy" not in (cp.stderr or ""):
        raise Refusal("the sketchbook's policy did not hold — nothing drawn")


def limit_flags() -> list[str]:
    out: list[str] = []
    for name, value in LIMITS:
        out += ["-limit", name, value]
    return out


def _check_input(slot: int, raw: str) -> tuple[Path, str, str]:
    """Input *slot*: an existing png, jpeg, gif or webp picture under the caps
    — its path, ImageMagick format and suffix. Checked before ImageMagick is
    even looked for, so a wrong input is named on any box."""
    src = input_file(raw)
    size = src.stat().st_size
    if size > MAX_INPUT_BYTES:
        raise Refusal(f"input{slot} is {size} bytes, over the {MAX_INPUT_BYTES // (1024 * 1024)} MB cap: {raw}")
    with src.open("rb") as fh:
        head = fh.read(16)
    fmt, suffix = sniff(head)
    if not fmt:
        raise Refusal(f"input{slot} is not a png, jpeg, gif or webp picture: {raw}")
    w, h = _pixel_size(src)
    if w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS:
        raise Refusal(f"input{slot} is {w}x{h}, over the cap ({MAX_SIDE} a side, {MAX_PIXELS // 1_000_000} MP): {raw}")
    return src, fmt, suffix


def _copy_input(slot: int, raw: str, work: Path, dest: Path) -> str:
    """Input *slot*'s picture copied into the work folder; its token in argv
    (``PNG:/work/in1.png`` — the format named, never guessed from content)."""
    src, fmt, suffix = _check_input(slot, raw)
    copy = work / f"in{slot}{suffix}"
    shutil.copyfile(src, copy, follow_symlinks=True)
    return f"{fmt}:{copy}"


def _pixel_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    try:
        with Image.open(path, formats=("PNG", "JPEG", "GIF", "WEBP")) as img:
            return img.size
    except Exception as e:  # noqa: BLE001 — a picture that does not open is refused in one line
        raise Refusal(f"cannot read {path.name}: {e}") from None


def draw(args: argparse.Namespace) -> str:
    inputs_raw = {n: getattr(args, f"input{n}") for n in (1, 2, 3)}
    given = {n: raw for n, raw in inputs_raw.items() if raw not in (None, "")}
    dest = dest_file(args.dest, *[Path(os.path.expanduser(r)) for r in given.values()])
    fmt = OUTPUT_FORMATS.get(dest.suffix.lower())
    if not fmt:
        raise Refusal(f"output must end .png, .jpg, .webp or .gif: {dest.name}")
    recipe = check_recipe(args.recipe)                       # the first wall: nothing has run yet
    for slot in sorted(recipe.used):
        n = int(slot[1])
        if n not in given:
            raise Refusal(f"the recipe names {slot} but input{n} is not given")
    for n, raw in given.items():
        _check_input(n, raw)
    exe = find_magick()
    with tempfile.TemporaryDirectory(prefix="xlii-magick-") as tmp:
        root = Path(os.path.realpath(tmp))
        work, config, home = root / "work", root / "policy", root / "home"
        for d in (work, config, home):
            d.mkdir(mode=0o700)
        policy = write_policy(config, work)
        env = magick_env(config, work, home)
        slot_tokens = {f"${n}": _copy_input(n, raw, work, dest) for n, raw in given.items()}
        policy_holds(exe, env, work, policy)                 # the second wall is up, or nothing runs
        policy_wins(exe, env, work, root / "probe.png")      # and it decides: a read outside work is refused
        out = work / f"out{dest.suffix.lower()}"
        argv = [exe, *limit_flags()]
        for idx, tok in enumerate(recipe.tokens):
            argv.append(slot_tokens[tok] if idx in recipe.slots else tok)
        argv.append(f"{fmt}:{out}")
        try:
            proc = run_magick(argv, env=env, cwd=work, timeout=MAGICK_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Refusal(f"ImageMagick did not finish within {MAGICK_TIMEOUT:.0f}s — nothing written") from None
        except OSError as e:
            raise Refusal(f"could not start {exe}: {e}") from None
        if proc.returncode != 0 or not out.is_file():
            said = _magick_says(proc.stderr) or f"exit {proc.returncode}"
            raise Refusal(f"ImageMagick refused the recipe: {said}")
        data = out.read_bytes()
    got, _suffix = sniff(data[:16])
    if got != fmt:
        raise Refusal(f"ImageMagick wrote {got or 'something else'}, not {fmt} — nothing written")
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        w, h = img.size
    if w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS:
        raise Refusal(f"the drawing is {w}x{h}, over the cap ({MAX_SIDE} a side, {MAX_PIXELS // 1_000_000} MP) — nothing written")
    write_new(dest, lambda fh: fh.write(data))
    return f"drew {dest} ({w}x{h} px, {len(data)} bytes); not shown yet — send_file {dest} puts it in the chat"


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.magick_draw",
               description="The sketchbook: an ImageMagick 7 recipe, checked token by token, drawn to one new file.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    s = sub.add_parser("draw", help="draw a recipe (ImageMagick's arguments without magick and the output) to a new file")
    s.add_argument("dest")
    s.add_argument("--recipe", required=True)
    for n in (1, 2, 3):
        s.add_argument(f"--input{n}", default="")
    s.set_defaults(verb_fn=draw)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
