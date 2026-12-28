"""mugshots.bot verbs — the ``mugshots`` stock card (xlii/stock_plugins/mugshots.md).

``python -m xlii.instrument_scripts.mugshots <verb> …``: lineup · portrait ·
sheet. The owner's mugshots.bot draws the same 100 subjects for a name every
time (generator contract ``v=1``, frozen), so a seat's face can be asked for
by its recipe — name, index, pack and style — and drawn again byte for byte.

The API is keyless and read-only. Every request is pinned: https on this
host, ``v=1``, our own ``X-Client-Id``, a time budget and a byte cap; a
redirect anywhere else is refused, and so is a lineup whose JSON says it was
drawn with another generator version (``X-Mugshot-Version`` is the server's
build, not the version served — API.md, 2026-10-25). The
SVG is never handed on as served: it is parsed as UTF-8 and checked against
an allow-list — the plain shapes a mugshot is drawn with, their presentation
attributes, ``url(#…)`` references inside the file and nothing else (no
declaration but UTF-8, no DOCTYPE, comment or processing instruction, no
style, script, image, link or event attribute) — and what is written or drawn
is xlii's own serialization of that checked tree, so a byte the check did not
read never reaches a renderer. A seat's look takes raster images only, so a
``.png`` dest is drawn from it by the first renderer on the box —
``rsvg-convert``, ``inkscape``, ``magick`` or ``convert`` — inside the door's
time limit, under a throwaway HOME, within ``MAX_PIXELS``. Like every
instrument script, a verb writes one NEW file and prints one line.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import MAX_PIXELS, Parser, Refusal, dest_file, play, whole, write_new

HOST = "mugshots.bot"
BASE = f"https://{HOST}/api"
VERSION = 1
PACKS = ("bots", "animals")
INKS = ("ink", "chalk", "blueprint", "sodium", "paper")
FILLS = ("sticker", "outline")
PALS = ("candy", "ocean", "retro", "pastel")
BGS = ("none", "transparent", "paper", "chalk", "light", "ink", "blueprint", "sodium")
MIN_SIZE, MAX_SIZE = 64, 2048
LINEUP = 100
MAX_BYTES = 4 * 1024 * 1024          # the contact sheet is ~650 KB; one portrait ~10 KB
# The door gives a verb 30 s (plugin_call); the fetch and the drawing finish
# inside it, so the door never has to kill this process and orphan a renderer.
FETCH_BUDGET = 10.0
RENDER_TIMEOUT = 15
RENDERERS = ("rsvg-convert", "inkscape", "magick", "convert")
SVG_NS = "http://www.w3.org/2000/svg"
# What a mugshot is drawn with (read off the live API 2026-10-11: portraits,
# both packs, every fill and background, the contact sheets), plus a few plain
# shapes of the same kind. Anything else is refused, not stripped.
SVG_TAGS = frozenset({"svg", "g", "defs", "clipPath", "path", "circle", "ellipse", "line", "rect",
                      "polygon", "polyline", "text", "tspan", "title", "desc"})
SVG_ATTRS = frozenset({
    "viewBox", "width", "height", "id", "d", "points", "transform", "opacity",
    "fill", "fill-opacity", "fill-rule", "clip-path", "clip-rule", "clipPathUnits",
    "stroke", "stroke-width", "stroke-opacity", "stroke-linejoin", "stroke-linecap",
    "stroke-dasharray", "stroke-dashoffset", "stroke-miterlimit",
    "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "dx", "dy",
    "font-family", "font-size", "font-weight", "font-style", "text-anchor", "dominant-baseline",
    "letter-spacing", "preserveAspectRatio",
})
_LOCAL_URL = re.compile(r"url\(#[A-Za-z0-9_.-]+\)")
_TRANSFORM = re.compile(r"(?:\s*(?:matrix|translate|scale|rotate|skewX|skewY)\s*\([-+0-9.eE,\s]*\)\s*,?)*\s*")
_XML_DECL = re.compile(r'<\?xml\s+version="1\.[01]"(?:\s+encoding="utf-8")?(?:\s+standalone="(?:yes|no)")?\s*\?>', re.I)
# The live API wrote one attribute twice on some animal parts (fill="none" fill="none",
# 2026-10-11): an identical repeat says nothing new, so it is folded before the strict parse.
# A booking as the sheet prints it, or as the owner reads it off: "SAR-0008-3152",
# "SAR-0008", "#8", "no. 8", "8". Bookings count from 1; the API's index from 0.
# The prefix is the roll name's first letters — up to three, fewer for a short
# name ("DJ-0036-8435", 2026-10-11: three only, and booking 36 matched nothing).
_BOOKING = re.compile(r"^\s*(?:no\.?\s*|#)?(?:([A-Za-z][A-Za-z0-9]{0,2})-)?0*(\d{1,3})(?:-(\d{1,8}))?\s*$", re.I)
_SAME_ATTR_TWICE = re.compile(r'(\s([A-Za-z][\w:.-]*)="([^"<&]*)")\s+\2="\3"')


# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def client_id() -> str:
    try:
        from xlii import __version__
    except Exception:  # noqa: BLE001
        __version__ = "unknown"
    return f"xlii/{__version__}"


def roll_name(raw: str) -> str:
    """The API's own rule: uppercase A–Z and 0–9, at most 12 characters."""
    name = re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())[:12]
    if not name:
        raise Refusal(f"name needs a letter or digit (A-Z, 0-9), got {raw!r}")
    return name


def _query(name: str, pack: str, extra: Optional[dict[str, Any]] = None) -> dict[str, str]:
    q: dict[str, str] = {"v": str(VERSION), "name": name}
    if pack != "bots":                     # omitted = the frozen bot output, the URL every existing face was drawn from
        q["pack"] = pack
    for k, v in (extra or {}).items():
        q[k] = str(v)
    return q


class _SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or u.hostname != HOST or u.port not in (None, 443):
            raise Refusal(f"{HOST} redirected off https://{HOST} to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(path: str, query: dict[str, str]) -> tuple[bytes, dict[str, str]]:
    """GET ``BASE + path`` with *query*: the body and its headers (lowercased
    names), or a one-line refusal. The answer must say version 1."""
    url = f"{BASE}{path}?{urllib.parse.urlencode(query)}"
    req = urllib.request.Request(url, headers={"X-Client-Id": client_id(), "User-Agent": client_id()})
    opener = urllib.request.build_opener(_SameHost())
    deadline = time.monotonic() + FETCH_BUDGET
    try:
        with opener.open(req, timeout=FETCH_BUDGET / 2) as resp:
            chunks: list[bytes] = []
            got_bytes = 0
            while got_bytes <= MAX_BYTES:
                if time.monotonic() > deadline:
                    raise Refusal(f"{HOST} took over {FETCH_BUDGET:g} s to answer {path}")
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
                got_bytes += len(chunk)
            body = b"".join(chunks)
            headers = {k.lower(): v for k, v in resp.headers.items()}
    except Refusal:
        raise
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read(4096) or b"{}").get("error", "")
        except Exception:  # noqa: BLE001
            pass
        if e.code == 429:
            wait = e.headers.get("Retry-After") if e.headers else None
            when = f"{wait} s" if wait and str(wait).strip().isdigit() else "a minute"
            raise Refusal(f"{HOST} is rate limiting this desk; try again in {when}") from None
        raise Refusal(f"{HOST} answered {e.code}{': ' + detail if detail else ''} for {path}") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise Refusal(f"cannot reach {HOST}: {reason}") from None
    if len(body) > MAX_BYTES:
        raise Refusal(f"{HOST} sent more than {MAX_BYTES // (1024 * 1024)} MB for {path}")
    # ``X-Mugshot-Version`` is the server's generator BUILD, "not the same as
    # query v" (mugshots.bot/api/API.md, read 2026-10-25: it says 3 for every
    # request while v=1 is still served frozen). What was drawn is pinned by
    # the query's v=1; a JSON answer also says it (``generatorVersion``,
    # checked by the lineup); an unsupported v is the server's 400.
    return body, headers


def clean_svg(data: bytes) -> bytes:
    """The served SVG checked against the allow-list and serialized again by
    xlii: what a renderer draws or a ``.svg`` holds is this tree, never the
    served bytes. Refuses (never strips) anything outside the list."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal("the SVG is not UTF-8 text") from None
    text = text.lstrip("\ufeff").lstrip()
    decl = _XML_DECL.match(text)
    if decl:
        text = text[decl.end():].lstrip()
    if "<?" in text or "<!" in text:
        raise Refusal("the SVG carries a declaration, DOCTYPE, comment or processing instruction; refused")
    if not text.startswith("<svg"):
        raise Refusal("not an SVG document")
    while True:
        folded = _SAME_ATTR_TWICE.sub(r"\1", text)
        if folded == text:
            break
        text = folded
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise Refusal(f"the SVG does not parse: {e}") from None
    for el in root.iter():
        ns, _, tag = el.tag.rpartition("}") if isinstance(el.tag, str) else ("", "", "")
        if ns.lstrip("{") != SVG_NS or tag not in SVG_TAGS:
            raise Refusal(f"the SVG carries a <{tag or el.tag}>, which a mugshot is not drawn with; refused")
        for key, value in el.attrib.items():
            if key not in SVG_ATTRS:
                raise Refusal(f"the SVG carries the attribute {key} on <{tag}>; refused")
            v = str(value)
            if key == "transform":
                if not _TRANSFORM.fullmatch(v):
                    raise Refusal(f"the SVG carries a transform this card does not draw ({v[:40]}); refused")
            elif "(" in v or "\\" in v or "@" in v:
                if not _LOCAL_URL.fullmatch(v.strip()):
                    raise Refusal(f"the SVG references outside itself ({key}={v[:60]}); refused")
    ET.register_namespace("", SVG_NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)


def _aspect(svg: bytes) -> float:
    """Height over width of the checked SVG (its viewBox, else width/height)."""
    root = ET.fromstring(svg)
    box = (root.get("viewBox") or "").replace(",", " ").split()
    try:
        if len(box) == 4:
            w, h = float(box[2]), float(box[3])
        else:
            w = float(re.sub(r"[a-z%]+$", "", root.get("width") or "0"))
            h = float(re.sub(r"[a-z%]+$", "", root.get("height") or "0"))
    except ValueError:
        raise Refusal("the SVG has no readable size") from None
    if w <= 0 or h <= 0:
        raise Refusal("the SVG has no readable size")
    return h / w


def _renderer() -> tuple[str, str]:
    for name in RENDERERS:
        found = shutil.which(name)
        if found:
            return name, found
    raise Refusal("no SVG renderer on this box (rsvg-convert, inkscape, magick or convert): "
                  "write the .svg, or install librsvg2-bin for rsvg-convert")


def _render_argv(name: str, exe: str, src: Path, out: Path, width: int, square: bool) -> list[str]:
    """*width* px wide; a portrait is square, a sheet keeps its aspect."""
    if name == "rsvg-convert":
        return [exe, "-w", str(width), *(["-h", str(width)] if square else []), "-f", "png", "-o", str(out), str(src)]
    if name == "inkscape":
        return [exe, str(src), "--export-type=png", f"--export-width={width}",
                *([f"--export-height={width}"] if square else []), f"--export-filename={out}"]
    # ImageMagick, v7 or v6 names: a transparent canvas, then fit the width
    return [exe, "-background", "none", str(src), "-resize", f"{width}x{width}" if square else f"{width}x",
            f"png:{out}"]


def render_png(svg: bytes, width: int, square: bool = True) -> tuple[bytes, str]:
    """The checked SVG (``clean_svg``'s bytes) drawn as a PNG *width* px wide
    by the first renderer found; ``(png bytes, renderer name)``. Refused
    before a renderer starts when the picture would pass ``MAX_PIXELS``."""
    height = width if square else int(round(width * _aspect(svg)))
    if width * height > MAX_PIXELS:
        raise Refusal(f"the picture would be {width}x{height}, over the {MAX_PIXELS // 1_000_000} MP cap")
    name, exe = _renderer()
    with tempfile.TemporaryDirectory(prefix="xlii-mugshot-") as tmp:
        src, out = Path(tmp) / "in.svg", Path(tmp) / "out.png"
        src.write_bytes(svg)
        home = Path(tmp) / "home"
        home.mkdir()
        # a throwaway HOME: inkscape keeps preferences and a recent-files list there
        env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                   XDG_DATA_HOME=str(home / ".local" / "share"), XDG_CACHE_HOME=str(home / ".cache"),
                   MAGICK_WIDTH_LIMIT="16KP", MAGICK_HEIGHT_LIMIT="16KP", MAGICK_AREA_LIMIT="25MP",
                   MAGICK_LIMIT_PIXELS=str(MAX_PIXELS))
        try:
            proc = subprocess.run(_render_argv(name, exe, src, out, width, square), capture_output=True,
                                  timeout=RENDER_TIMEOUT, env=env, cwd=tmp, check=False)
        except subprocess.TimeoutExpired:
            raise Refusal(f"{name} took over {RENDER_TIMEOUT} s drawing the SVG") from None
        if proc.returncode != 0 or not out.is_file():
            why = " ".join((proc.stderr or b"").decode("utf-8", "replace").split())[:160]
            raise Refusal(f"{name} could not draw the SVG (exit {proc.returncode}){': ' + why if why else ''}")
        png = out.read_bytes()
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise Refusal(f"{name} did not write a PNG")
    return png, name


def _png_size(png: bytes) -> str:
    if len(png) >= 24 and png[12:16] == b"IHDR":
        return f"{int.from_bytes(png[16:20], 'big')}x{int.from_bytes(png[20:24], 'big')}"
    return "?"


def _not_shown(dest: Path) -> str:
    """A drawn file is not in the owner's chat until it is sent (2026-10-11:
    Iris said "the second row is in the chat" after two sheet calls and no
    send_file — nothing arrived)."""
    return f"; not shown yet — send_file {dest} puts it in the chat"


def _write_picture(svg: bytes, dest: Path, size: int, square: bool = True) -> str:
    """Write *svg* to *dest* as .svg, or drawn as .png; the 'wrote …' clause."""
    suffix = dest.suffix.lower()
    if suffix == ".svg":
        write_new(dest, lambda fh: fh.write(svg))
        return f"wrote {dest} ({len(svg)} bytes SVG)"
    if suffix == ".png":
        png, how = render_png(svg, size, square)
        write_new(dest, lambda fh: fh.write(png))
        return f"wrote {dest} ({_png_size(png)} PNG via {how})"
    raise Refusal(f"dest must end .png (for a seat's look) or .svg, got {dest.suffix or '(none)'}: {dest.name}")


def _style(args: argparse.Namespace) -> dict[str, str]:
    return {"ink": args.ink, "fill": args.fill, "pal": args.pal, "bg": args.bg}


def _recipe(name: str, pack: str, style: dict[str, str], **more: Any) -> str:
    parts = [f"name={name}", *(f"{k}={v}" for k, v in more.items()), f"pack={pack}",
             *(f"{k}={v}" for k, v in style.items())]
    return f"{HOST} v{VERSION} " + " ".join(parts)


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def _subjects(name: str, pack: str) -> list[dict[str, Any]]:
    """The lineup a name rolls: the API's subject rows, in index order."""
    body, _headers = fetch("/lineup", _query(name, pack))
    try:
        data = json.loads(body)
    except ValueError:
        raise Refusal(f"{HOST} lineup is not JSON") from None
    got = data.get("generatorVersion", data.get("v")) if isinstance(data, dict) else None
    if got is not None and got != VERSION:       # none stated: the query's v=1 pin stands
        raise Refusal(f"{HOST} drew the lineup with generator version {got}, this card draws v{VERSION} only")
    subjects = data.get(pack) or data.get("bots") or data.get("animals") or []
    subjects = [s for s in subjects if isinstance(s, dict)] if isinstance(subjects, list) else []
    if not subjects:
        raise Refusal(f"{HOST} returned no lineup for {name}")
    return subjects[:LINEUP]


def find_booking(subjects: list[dict[str, Any]], raw: str, pack: str) -> dict[str, Any]:
    """The subject whose booking is *raw* — the full booking matched exactly,
    or its number (and prefix, when given) as printed under the face."""
    m = _BOOKING.match(str(raw or ""))
    if not m:
        raise Refusal(f"booking reads like SAR-0008-3152, SAR-0008 or 8 (the number under a face on the sheet), got {raw!r}")
    prefix, number, code = (m.group(1) or "").upper(), int(m.group(2)), m.group(3)
    for s in subjects:
        sm = _BOOKING.match(str(s.get("booking") or ""))
        if not sm or int(sm.group(2)) != number:
            continue
        if prefix and (sm.group(1) or "").upper() != prefix:
            continue
        if code is not None and str(s.get("booking", "")).upper() != str(raw).strip().upper():
            continue
        return s
    first = str(subjects[0].get("booking") or "")[:3]
    hint = " — ANI- bookings are pack=animals" if prefix == "ANI" and pack != "animals" else ""
    raise Refusal(f"no booking {raw} in this lineup (its bookings run {first}-0001 to {first}-{len(subjects):04d}){hint}")


def lineup(args: argparse.Namespace) -> str:
    name = roll_name(args.name)
    subjects = _subjects(name, args.pack)
    lines = [f"{name} lineup ({args.pack}, {HOST} v{VERSION}): {len(subjects)} — "
             "pick one by its booking, the number under its face on the sheet"]
    for s in subjects:
        t = s.get("traits") or {}
        looks = ", ".join(str(t[k]) for k in ("breed", "kind", "head", "hair", "hat", "outfit", "extra")
                          if t.get(k) not in (None, "", "none"))
        lines.append(f"{s.get('booking', '')} \"{s.get('nickname', '')}\" {s.get('role', '')}"
                     f"{' — ' + looks if looks else ''} [index {s.get('i')}]")
    return "\n".join(lines)


def portrait(args: argparse.Namespace) -> str:
    name = roll_name(args.name)
    booking = str(args.booking or "").strip()
    has_booking = booking.lower() not in ("", "none")
    if args.index != -1 and not 0 <= args.index < LINEUP:
        raise Refusal(f"index is 0 to {LINEUP - 1}, got {args.index}")
    if has_booking and not _BOOKING.match(booking):
        raise Refusal(f"booking reads like SAR-0008-3152, SAR-0008 or 8 (the number under a face on the sheet), got {booking!r}")
    if args.index == -1 and not has_booking:
        raise Refusal("give booking (the number under the face on the sheet, e.g. 8 or SAR-0008-3152) or index (0-99)")
    if not MIN_SIZE <= args.size <= MAX_SIZE:
        raise Refusal(f"size is {MIN_SIZE} to {MAX_SIZE} px, got {args.size}")
    dest = dest_file(args.dest)
    style = _style(args)
    index, who = args.index, ""
    if has_booking:
        subject = find_booking(_subjects(name, args.pack), booking, args.pack)
        found = int(subject.get("i", -1))
        if index != -1 and index != found:
            raise Refusal(f"index {index} and booking {subject.get('booking')} (index {found}) are two faces; give one")
        index = found
        who = f" — \"{subject.get('nickname', '')}\" {subject.get('booking', '')}"
    body, _h = fetch("/portrait", _query(name, args.pack, {"i": index, "size": args.size, **style}))
    wrote = _write_picture(clean_svg(body), dest, args.size)
    return (f"{wrote}{who} — {_recipe(name, args.pack, style, i=index, size=args.size)}" + _not_shown(dest)
            + f"; propose_look(seat, role, path={dest}) puts its look line on the tape")


_RANGE = re.compile(r"^\s*(\d{1,3})\s*-\s*(\d{1,3})\s*$")
MAX_COLS = 10


def parse_bookings(spec: str) -> list[tuple[int, str]]:
    """``8,14,27`` · ``1-10`` · ``SAR-0008-3152, #14`` → ``[(number, as said)]`` in
    the order given, each once. Numbers are bookings: they count from 1."""
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    for token in str(spec or "").split(","):
        token = token.strip()
        if not token:
            continue
        r = _RANGE.match(token)
        if r:
            lo, hi = int(r.group(1)), int(r.group(2))
            if not 1 <= lo <= hi <= LINEUP:
                raise Refusal(f"a booking range runs 1 to {LINEUP}, low to high, got {token!r}")
            items = [(n, str(n)) for n in range(lo, hi + 1)]
        else:
            m = _BOOKING.match(token)
            if not m or not 1 <= int(m.group(2)) <= LINEUP:
                raise Refusal(f"bookings read like 8,14,27 or 1-10 or SAR-0008-3152 (1 to {LINEUP}), got {token!r}")
            items = [(int(m.group(2)), token)]
        for n, said in items:
            if n not in seen:
                seen.add(n)
                out.append((n, said))
    if not out:
        raise Refusal("name at least one booking: 8,14,27 or 1-10")
    return out


def _translate(el: Any) -> Optional[tuple[float, float]]:
    m = re.fullmatch(r"\s*translate\(\s*([-\d.]+)[\s,]+([-\d.]+)\s*\)\s*", el.get("transform") or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


def lineup_sheet(svg: bytes, picks: list[tuple[int, str]], cols: int) -> bytes:
    """A checked contact sheet cut down to *picks*, laid out *cols* across.

    The served sheet is a header (backdrop, title, the roll line, a rule)
    then one ``<g transform="translate(x,y)">`` per face in booking order,
    each a face and its caption (``SAR-0008-3152  DIAL TONE``). The picked
    cells are moved into a new grid and the header is fitted to it; nothing
    is drawn that the served sheet did not carry."""
    root = ET.fromstring(svg)
    kids = list(root)
    cells = [k for k in kids if k.tag == f"{{{SVG_NS}}}g" and _translate(k) is not None
             and k.find(f"{{{SVG_NS}}}svg") is not None]
    if len(cells) != LINEUP:
        raise Refusal(f"the sheet has {len(cells)} faces, not {LINEUP}; this card cannot cut it")
    xs = sorted({_translate(c)[0] for c in cells})
    ys = sorted({_translate(c)[1] for c in cells})
    if len(xs) < 2 or len(ys) < 2:
        raise Refusal("the sheet's faces are not on a grid; this card cannot cut it")
    dx, dy, top = xs[1] - xs[0], ys[1] - ys[0], ys[0]
    chosen = []
    for n, said in picks:
        cell = cells[n - 1]
        caption = "".join(t.text or "" for t in cell.iter(f"{{{SVG_NS}}}text")).strip()
        m = _BOOKING.match(said)
        if m and m.group(3) is not None and not caption.upper().startswith(said.strip().upper()):
            raise Refusal(f"no booking {said} on this sheet (face {n} is {caption.split('  ')[0] or '?'})")
        if m and m.group(1) and not caption.upper().startswith(m.group(1).upper() + "-"):
            raise Refusal(f"no booking {said} on this sheet (its faces are {caption[:3]}-…)")
        chosen.append(cell)
    cols = max(1, min(cols, MAX_COLS, len(chosen)))
    rows = -(-len(chosen) // cols)
    width, height = cols * dx, top + rows * dy
    vb = (root.get("viewBox") or "").split()
    old_width = float(vb[2]) if len(vb) == 4 else float(root.get("width") or width)
    for k in kids:
        root.remove(k)
    root.set("viewBox", f"0 0 {width:g} {height:g}")
    root.set("width", f"{width:g}")
    root.set("height", f"{height:g}")
    for k in kids[: kids.index(cells[0])]:            # the header, fitted to the new width
        if k.get("width") == f"{old_width:g}":
            k.set("width", f"{width:g}")
            k.set("height", f"{height:g}")
        if k.get("x2") == f"{old_width:g}":
            k.set("x2", f"{width:g}")
        if k.tag == f"{{{SVG_NS}}}text" and k.get("text-anchor") != "end" and width < old_width:
            try:                                       # the title, sized to a narrower lineup
                k.set("font-size", f"{min(float(k.get('font-size') or 0), round(width * 0.05)):g}")
            except ValueError:
                pass
        if k.get("text-anchor") == "end":
            k.set("x", f"{width - (old_width - float(k.get('x') or old_width)):g}")
            if k.text and "·" in k.text:
                k.text = k.text.split("·")[0].strip() + f" · {len(chosen)} OF {LINEUP}"
        root.append(k)
    for i, cell in enumerate(chosen):
        cell.set("transform", f"translate({(i % cols) * dx:g},{top + (i // cols) * dy:g})")
        root.append(cell)
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)


def _ranges(numbers: list[int]) -> str:
    """``[1,2,3,8,14,15]`` → ``1-3,8,14-15``: the bookings as they can be said back."""
    parts: list[str] = []
    for n in numbers:
        if parts and "-" not in parts[-1].split(",")[-1] and parts[-1].isdigit() and int(parts[-1]) == n - 1:
            parts[-1] = f"{parts[-1]}-{n}"
        elif parts and "-" in parts[-1] and int(parts[-1].split("-")[1]) == n - 1:
            parts[-1] = f"{parts[-1].split('-')[0]}-{n}"
        else:
            parts.append(str(n))
    return ",".join(parts)


def sheet(args: argparse.Namespace) -> str:
    name = roll_name(args.name)
    if not MIN_SIZE <= args.width <= MAX_SIZE * 2:
        raise Refusal(f"width is {MIN_SIZE} to {MAX_SIZE * 2} px, got {args.width}")
    if not 1 <= args.cols <= MAX_COLS:
        raise Refusal(f"cols is 1 to {MAX_COLS}, got {args.cols}")
    picks = parse_bookings(args.bookings)
    dest = dest_file(args.dest)
    style = _style(args)
    body, _h = fetch("/lineup.svg", _query(name, args.pack, style))
    cut = lineup_sheet(clean_svg(body), picks, args.cols)
    wrote = _write_picture(cut, dest, args.width, square=False)
    shown = _ranges([n for n, _said in picks])
    return (f"{wrote} — {_recipe(name, args.pack, style)} bookings={shown} "
            f"({len(picks)} of {LINEUP}; the number under each face is its booking: portrait booking=<it>)" + _not_shown(dest))


def _add_style(s: argparse.ArgumentParser) -> None:
    s.add_argument("--pack", choices=PACKS, default="bots")
    s.add_argument("--ink", choices=INKS, default="chalk")
    s.add_argument("--fill", choices=FILLS, default="sticker")
    s.add_argument("--pal", choices=PALS, default="candy")
    s.add_argument("--bg", choices=BGS, default="none")


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.mugshots",
               description="mugshots.bot verbs for the mugshots card; a verb only ever writes a new file.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    s = sub.add_parser("lineup", help="the 100 subjects a name rolls: number, booking, alias, role, look")
    s.add_argument("name")
    s.add_argument("--pack", choices=PACKS, default="bots")
    s.set_defaults(verb_fn=lineup)

    s = sub.add_parser("portrait", help="one subject as a new .png (drawn from the SVG) or .svg")
    s.add_argument("name")
    s.add_argument("index", type=whole, help="0-99, or -1 when --booking names the face")
    s.add_argument("dest")
    s.add_argument("--booking", default="none", help="the booking under the face on the sheet: 8, SAR-0008 or SAR-0008-3152")
    s.add_argument("--size", type=whole, default=512)
    _add_style(s)
    s.set_defaults(verb_fn=portrait)

    s = sub.add_parser("sheet", help="picked faces (a lineup of five, a range, or all 100) on one new .png or .svg")
    s.add_argument("name")
    s.add_argument("dest")
    s.add_argument("--bookings", default="1-5", help="8,14,27,41,63 · 1-10 · 1-100")
    s.add_argument("--cols", type=whole, default=5)
    s.add_argument("--width", type=whole, default=1000)
    _add_style(s)
    s.set_defaults(verb_fn=sheet)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
