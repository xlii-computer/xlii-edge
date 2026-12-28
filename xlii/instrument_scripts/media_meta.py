"""Media metadata reads — the ``mediainfo`` and ``exiftool`` stock cards
(xlii/stock_plugins/mediainfo.md, exiftool.md; proposals/instruments.md P5.0).

``python -m xlii.instrument_scripts.media_meta info -- <file>``: what a media
file is — container, streams, codecs, length, size — through MediaInfo's
JSON, rendered as a few bounded ``key: value`` lines per track.

``python -m xlii.instrument_scripts.media_meta exif -- <file>``: every
metadata tag ExifTool reads (EXIF, IPTC, XMP, ICC, QuickTime, ID3, maker
notes), group-qualified (``IFD0:Make``), bounded the same way.

Both only read. The program runs through :func:`run_reader` (a throwaway
HOME, no inherited env, no file it may write, capped) with a fixed list:
``mediainfo --Output=JSON -- <file>`` and ``exiftool -config "" -j -G1 --
<file>`` — ``-config ""`` first, so no ``.ExifTool_config`` (Perl code) is
loaded; no ``-@``, ``-if``, ``-p``, ``-execute``, ``-o``, ``-w`` or
``-tagsFromFile``, and the file always after ``--``. No param reaches either
argv but the file itself.

**Location data is not shown.** A picture's or a phone video's GPS is where
someone stood — often the owner's home. Every tag whose name speaks of a
location (GPS…, …Location…, ©xyz, Coverage, Landmark, a name ending in City,
Country, State, Province, Region, …) is held back; the answer says ``location
data: present (N tags: …) — not shown`` and names the tags, never a value. A
free-text tag (a comment, a caption) can still name a place: no filter reads
prose. The owner reads coordinates on his own terminal; a picture
going anywhere goes through the pillow card's ``strip-exif`` first.

What comes back is strangers' words (a title, a comment, a camera owner's
name): the cards mark it ``untrusted_output`` and the brain gets it fenced.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, input_file, play, run_reader

AUDIO = (".mp3", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".aif", ".aiff", ".wma", ".mka",
         ".ac3", ".ape", ".wv")
VIDEO = (".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".mts",
         ".3gp", ".flv", ".ogv")
IMAGE = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif")
RAW = (".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2", ".pef", ".srw")
INFO_SUFFIXES = AUDIO + VIDEO + IMAGE
EXIF_SUFFIXES = AUDIO + VIDEO + IMAGE + RAW

RUN_TIMEOUT_S = 20
READ_MAX = 4 << 20             # bytes of the program's JSON read; past it the answer is refused, not guessed
VALUE_MAX = 200                # characters of one value shown
LINES_MAX = 150                # lines of an answer
ANSWER_MAX = 16 << 10          # characters of an answer
TRACK_FIELDS_MAX = 40          # fields of one MediaInfo track
TRACKS_MAX = 16

_LOCATION = re.compile(r"gps|location|latitude|longitude|geotag|coordinates|iso6709|landmark|placename|coverage"
                       r"|\bxyz\b|^xyz", re.I)
_LOCATION_SUFFIX = re.compile(r"(city|country|state|province|region|location)$", re.I)
_LOCATION_NAMES = frozenset({"countrycode", "country-primarylocationcode", "sublocation", "sub-location"})
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# what an answer leaves out: a path already named, the reader's own version, clock noise
_EXIF_SKIP = frozenset({"SourceFile", "ExifTool:ExifToolVersion", "System:FileName", "System:Directory",
                        "System:FileAccessDate", "System:FileInodeChangeDate", "System:FilePermissions"})
_INFO_SKIP = frozenset({"@type", "@typeorder", "@ref", "CompleteName", "FolderName", "FileName",
                        "FileNameExtension", "File_Modified_Date_Local", "File_Created_Date_Local"})


def is_location(tag: str) -> bool:
    """A tag that speaks of where — held back from every answer: a name with
    GPS, Location, Latitude, Longitude, Geotag, Coordinates, ISO6709,
    Landmark, PlaceName or Coverage (XMP-dc's place) in it, ©xyz, a name that
    ENDS in City, Country, State, Province, Region or Location (HometownCity,
    DestinationCity, Province-State), and CountryCode. A free-text tag (a
    comment, a description, a title) can name a place too; no filter reads
    prose, so those are shown as written."""
    name = str(tag).rsplit(":", 1)[-1]
    return (bool(_LOCATION.search(name)) or bool(_LOCATION_SUFFIX.search(name))
            or name.lower() in _LOCATION_NAMES)


def clean(value: Any, cap: int = VALUE_MAX) -> str:
    """One value as one short line: lists joined, structures as compact JSON,
    control characters and runs of whitespace folded, cut at *cap*."""
    if isinstance(value, list):
        text = ", ".join(clean(v, cap) for v in value)
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(value)
    text = " ".join(_CONTROL.sub(" ", text).split())
    return text if len(text) <= cap else text[: cap - 1] + "…"


def media_file(raw: str, suffixes: tuple[str, ...], card: str) -> Path:
    """An existing media file by one of *suffixes* — the real file behind a
    link, checked by ITS name too, a regular file."""
    p = input_file(raw)
    real = Path(os.path.realpath(p))
    if real.suffix.lower() not in suffixes:
        raise Refusal(f"not a media file the {card} card reads (audio, video or a picture, by its suffix): {raw}")
    if not real.is_file():
        raise Refusal(f"not a file: {raw}")
    return real


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise Refusal(f"{name} is not on PATH — the {name} card reads through it")
    return path


def mediainfo_argv(path: str, exe: str = "mediainfo") -> list[str]:
    """The one line the mediainfo card runs: JSON out, the file after ``--``."""
    return [exe, "--Output=JSON", "--", str(path)]


def exiftool_argv(path: str, exe: str = "exiftool") -> list[str]:
    """The one line the exiftool card runs: ``-config ""`` FIRST (ExifTool
    loads ``~/.ExifTool_config`` — Perl — unless told not to, and only as the
    first argument), JSON with group names, the file after ``--``."""
    return [exe, "-config", "", "-j", "-G1", "--", str(path)]


def _read_json(argv: list[str], what: str, shown: str) -> Any:
    ran = run_reader(argv, timeout=RUN_TIMEOUT_S, max_bytes=READ_MAX)
    if ran.timed_out:
        raise Refusal(f"{what} took over {RUN_TIMEOUT_S}s on {shown}")
    if ran.truncated:
        raise Refusal(f"{what}'s answer on {shown} is over {READ_MAX >> 20} MiB — not read")
    try:
        return json.loads(ran.out or "null")
    except ValueError:
        reason = clean(ran.err.strip().splitlines()[-1] if ran.err.strip() else f"exit {ran.code}", 300)
        raise Refusal(f"{what} cannot read {shown}: {reason}") from None


class _Answer:
    """Lines under the caps: LINES_MAX lines, ANSWER_MAX characters."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.size = 0
        self.dropped = 0

    def add(self, line: str) -> None:
        if len(self.lines) >= LINES_MAX or self.size + len(line) + 1 > ANSWER_MAX:
            self.dropped += 1
            return
        self.lines.append(line)
        self.size += len(line) + 1

    def text(self, noun: str) -> str:
        tail = [f"… {self.dropped} more {noun} not shown (cap {LINES_MAX} lines, {ANSWER_MAX >> 10} KiB)"] \
            if self.dropped else []
        return "\n".join(self.lines + tail)


def location_line(held: list[str], reader: str = "") -> str:
    if not held:
        return "location data: none found" + (f" in what {reader} reads" if reader else "")
    names = ", ".join(sorted(dict.fromkeys(t.rsplit(":", 1)[-1] for t in held))[:8])
    return f"location data: present ({len(held)} tags: {names}) — not shown"


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def render_info(data: Any, shown: str) -> str:
    """MediaInfo's JSON as ``[Track]`` blocks of ``key: value`` lines."""
    media = data.get("media") if isinstance(data, dict) else None
    tracks = media.get("track") if isinstance(media, dict) else None
    if not isinstance(tracks, list) or not tracks:
        raise Refusal(f"mediainfo finds nothing it reads in {shown}")
    held: list[str] = []
    body = _Answer()
    for track in tracks[:TRACKS_MAX]:
        if not isinstance(track, dict):
            continue
        kind = clean(track.get("@type") or "Track", 40)
        order = track.get("@typeorder")
        body.add(f"[{kind}{' ' + clean(order, 8) if order else ''}]")
        flat: list[tuple[str, Any]] = []
        for k, v in track.items():
            if k == "extra" and isinstance(v, dict):
                flat += [(f"extra.{ek}", ev) for ek, ev in v.items()]
            elif k not in _INFO_SKIP:
                flat.append((k, v))
        shown_fields = 0
        for k, v in flat:
            if is_location(k):
                held.append(f"{kind}:{k}")
                continue
            if shown_fields >= TRACK_FIELDS_MAX:
                body.dropped += 1
                continue
            body.add(f"{clean(k, 60)}: {clean(v)}")
            shown_fields += 1
    if len(tracks) > TRACKS_MAX:
        body.add(f"… {len(tracks) - TRACKS_MAX} more tracks not shown")
    # mediainfo reads containers and streams, not a picture's EXIF: say so, never "none" outright
    return "\n".join([f"file: {shown}", location_line(held, "mediainfo"), body.text("fields")])


def render_exif(data: Any, shown: str) -> str:
    """ExifTool's JSON (one object per file) as ``Group:Tag: value`` lines."""
    rec = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if rec is None:
        raise Refusal(f"exiftool finds nothing it reads in {shown}")
    error = rec.get("ExifTool:Error")
    tags = [(k, v) for k, v in rec.items() if k not in _EXIF_SKIP and not k.startswith("ExifTool:")]
    if error and not any(not k.startswith("System:") for k, _v in tags):
        raise Refusal(f"exiftool cannot read {shown}: {clean(error, 300)}")
    held = [k for k, _v in tags if is_location(k)]
    body = _Answer()
    for k, v in tags:
        if not is_location(k):
            body.add(f"{clean(k, 80)}: {clean(v)}")
    head = [f"file: {shown}", location_line(held)]
    for k in ("ExifTool:Error", "ExifTool:Warning"):
        if rec.get(k):
            head.append(f"{k.split(':')[1].lower()}: {clean(rec[k], 300)}")
    return "\n".join(head + [body.text("tags")])


def info_verb(args: argparse.Namespace) -> str:
    path = media_file(args.file, INFO_SUFFIXES, "mediainfo")
    return render_info(_read_json(mediainfo_argv(str(path), _tool("mediainfo")), "mediainfo", str(path)), str(path))


def exif_verb(args: argparse.Namespace) -> str:
    path = media_file(args.file, EXIF_SUFFIXES, "exiftool")
    return render_exif(_read_json(exiftool_argv(str(path), _tool("exiftool")), "exiftool", str(path)), str(path))


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.media_meta",
               description="Media metadata reads for the mediainfo and exiftool cards; nothing is written.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    s = sub.add_parser("info", help="what a media file is, through mediainfo")
    s.add_argument("file")
    s.set_defaults(verb_fn=info_verb)
    s = sub.add_parser("exif", help="every metadata tag, through exiftool; location data held back")
    s.add_argument("file")
    s.set_defaults(verb_fn=exif_verb)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
