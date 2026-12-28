"""Tag verbs — the ``tags`` stock card (xlii/stock_plugins/tags.md).

``read <file>``: every tag of an audio file, as ``key: value`` lines, through
ffprobe. It reads only.

``set <file>``, ``batch-set <folder>`` and ``undo <backup>`` write tags IN
PLACE — the one exception to "a card never writes over a source" (owner,
2026-10-12: "in place with approval"), every run an owner-approved ``/play``
line (``plan: true`` on the card). They write through mutagen, an optional
extra (``xlii[audio]``; mutagen is GPL, xlii is MIT): imported inside the
verbs, never at xlii import time, a missing one refused in one line.

Why not ffmpeg: the first build (2026-10-12) remuxed through ``ffmpeg -map 0
-c copy`` and a review showed that loses what ffprobe never shows — Serato's
GEOB cues and beatgrids, POPM, UFID, RVA2, the ID3v1 tag, COMM/USLT turned
into TXXX, v2.3 rewritten as v2.4; on an M4A the tmpo, rtng and freeform
atoms. mutagen edits frame by frame and keeps every frame it is not told to
touch, by value; this module proves it on every write:

1. the file is opened once and locked (flock) for the whole verb, and split
   into head (tag block) + audio + tail (a trailing ID3v1) by format;
2. the edit is REHEARSED on a copy: the audio must hash the same, every
   frame / atom / Vorbis entry not named must re-read with the same value
   (and be there by id, as the bytes say), the named fields must read back
   as asked — else the file is never touched;
3. a backup JSON (the head and tail bytes, the hashes before and after, the
   inode, the fields before and after) is written and fsynced, and the
   verified copy kept beside it as ``<backup>.full.<ext>``, BEFORE the file
   is touched;
4. the file itself is written in place from that copy (same inode — hard
   links, mode and owner survive; never a rename), signals held, only when
   its head and tail are still what was read and the card's budget leaves
   room; it must equal the rehearsal byte for byte, else it is put back.

A write cut off anyway (SIGKILL, power) leaves the backup and its .full
copy: ``set`` refuses that file and names the ``undo`` that rolls it back
from the copy. ``undo`` itself builds the restored file in a copy first and
writes it the same way, only on the same inode and only while the file
still hashes as the edit left it.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Optional

from xlii.instrument_scripts import Parser, Refusal, input_file, input_folder, play

AUDIO_SUFFIXES = (".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav")
WRITE_FORMATS = {".mp3": "mp3", ".flac": "flac", ".m4a": "m4a"}
FIELDS = ("title", "artist", "album", "album_artist", "track", "date", "genre", "comment")
_CONTAINER_KEYS = frozenset({"major_brand", "minor_version", "compatible_brands", "handler_name", "vendor_id"})
_RUN_TIMEOUT_S = 60

NOT_WRITTEN = "tags are written on mp3, flac and m4a"
MUTAGEN_MISSING = ("mutagen is not installed — pip install 'xlii[audio]' (Doctor offers the line); "
                   "the tags card writes tags through it")
BATCH_MAX = 200
BACKUP_SCHEMA = "xlii.tag-backup/2"
STALE_REHEARSAL_S = 3600         # a .rehearsal-* copy this old was left by a killed run
WRITE_MARGIN = 3.0               # the in-place write starts only with 3x the rehearsal's time left
BACKUP_MAX_BYTES = 256 << 20     # a head with cover art is megabytes; base64 adds a third
VALUE_MAX = 1000
NEW_ID3_VERSION = 3              # an mp3 with no ID3v2 tag gets v2.3 (read by every player and DJ program)
_CHUNK = 1 << 20
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TRACK = re.compile(r"^(\d{1,4})(?:/(\d{1,4}))?$")
_DATE = re.compile(r"^(\d{4})(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?$")

# what each field is, per format
_ID3_IDS = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "album_artist": "TPE2", "track": "TRCK",
            "genre": "TCON"}
_ID3_DATE_IDS = ("TDRC", "TYER", "TDAT", "TIME")
_ID3_FIELD_OF = {**{v: k for k, v in _ID3_IDS.items()}, **{i: "date" for i in _ID3_DATE_IDS}}
_FLAC_KEYS = {"title": ("TITLE",), "artist": ("ARTIST",), "album": ("ALBUM",), "album_artist": ("ALBUMARTIST",),
              "track": ("TRACKNUMBER",), "date": ("DATE",), "genre": ("GENRE",), "comment": ("COMMENT",)}
_FLAC_TRACK_ALL = ("TRACKNUMBER", "TRACKTOTAL", "TOTALTRACKS")
_MP4_KEYS = {"title": ("\xa9nam",), "artist": ("\xa9ART",), "album": ("\xa9alb",), "album_artist": ("aART",),
             "track": ("trkn",), "date": ("\xa9day",), "genre": ("\xa9gen", "gnre"), "comment": ("\xa9cmt",)}


# --------------------------------------------------------------------------- #
#  read — through ffprobe
# --------------------------------------------------------------------------- #

def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise Refusal(f"{name} is not on PATH — the tags card reads through ffprobe")
    return path


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=_RUN_TIMEOUT_S,  # noqa: S603 — a list
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Refusal(f"{os.path.basename(argv[0])} took over {_RUN_TIMEOUT_S}s") from None
    except OSError as e:
        raise Refusal(f"cannot run {argv[0]}: {e}") from None


def _first_line(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else "no reason given"


def probe(path: Path) -> dict[str, Any]:
    cp = _run([_tool("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)])
    if cp.returncode != 0:
        raise Refusal(f"ffprobe cannot read {path}: {_first_line(cp.stderr)}")
    try:
        data = json.loads(cp.stdout or "{}")
    except ValueError:
        raise Refusal(f"ffprobe gave no answer for {path}") from None
    return data if isinstance(data, dict) else {}


def read_tags(path: Path, info: Optional[dict[str, Any]] = None) -> dict[str, str]:
    """Every tag ffprobe sees — the container's, then the first audio
    stream's (where Ogg keeps them) — with lower-case keys. Refused when
    there is no audio stream."""
    info = info if info is not None else probe(path)
    audio = [s for s in (info.get("streams") or []) if isinstance(s, dict) and s.get("codec_type") == "audio"]
    if not audio:
        raise Refusal(f"no audio stream in {path} — the tags card reads audio files only")
    tags: dict[str, str] = {}
    for source in ((info.get("format") or {}).get("tags") or {}, audio[0].get("tags") or {}):
        for k, v in source.items():
            key = str(k).lower()
            if key not in _CONTAINER_KEYS:
                tags.setdefault(key, str(v))
    return tags


def audio_file(raw: str) -> Path:
    """An existing audio file, by name (the real file behind a link)."""
    p = input_file(raw)
    real = Path(os.path.realpath(p))
    if real.suffix.lower() not in AUDIO_SUFFIXES:
        raise Refusal(f"not an audio file the tags card reads ({' '.join(s.lstrip('.') for s in AUDIO_SUFFIXES)}): {raw}")
    return real


# --------------------------------------------------------------------------- #
#  write — the edit asked for
# --------------------------------------------------------------------------- #

def _mutagen() -> Any:
    """mutagen, or the one install line. Imported here, never at xlii import."""
    try:
        import mutagen
        import mutagen.flac
        import mutagen.id3
        import mutagen.id3._id3v1
        import mutagen.mp3
        import mutagen.mp4  # noqa: F401 — every module the verbs use, so a half install is refused here
    except ImportError as e:
        try:
            installed = importlib.util.find_spec("mutagen") is not None
        except (ImportError, ValueError):
            installed = False
        if not installed:
            raise Refusal(MUTAGEN_MISSING) from None
        raise Refusal(f"mutagen is installed but {e.name or 'a part of it'} does not import — {e}") from None
    return mutagen


def edits_from(args: argparse.Namespace) -> dict[str, Optional[str]]:
    """The edit: field → new value, or None to clear it. Refused on one line."""
    out: dict[str, Optional[str]] = {}
    for field in FIELDS:
        raw = getattr(args, field, None)
        if raw is None:
            continue
        value = str(raw).strip()
        if not value:
            raise Refusal(f"{field} is empty — clear={field} empties a field")
        if len(value) > VALUE_MAX:
            raise Refusal(f"{field} is over {VALUE_MAX} characters")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise Refusal(f"{field} holds a control character")
        if field == "track" and not _TRACK.match(value):
            raise Refusal(f"track is a number, 3 or 3/12, got {value!r}")
        if field == "date" and not _DATE.match(value):
            raise Refusal(f"date is a year or a date, 1997 or 1997-05-21, got {value!r}")
        out[field] = value
    for name in (c.strip().lower().replace("-", "_") for c in str(getattr(args, "clear", None) or "").split(",")):
        if not name:
            continue
        if name not in FIELDS:
            raise Refusal(f"clear names no field {name!r} (fields: {', '.join(FIELDS)})")
        if name in out and out[name] is not None:
            raise Refusal(f"{name} is both set and cleared")
        out[name] = None
    if not out:
        raise Refusal("nothing to change — name a field (title=…) or clear=<field>")
    return out


def _write_format(real: str, shown: str) -> str:
    ext = os.path.splitext(real)[1].lower()
    if ext in WRITE_FORMATS:
        return WRITE_FORMATS[ext]
    if ext in AUDIO_SUFFIXES:
        raise Refusal(f"{shown}: {ext.lstrip('.')} tags are read, not written — {NOT_WRITTEN}")
    raise Refusal(f"{shown}: not an audio file — {NOT_WRITTEN}")


# --------------------------------------------------------------------------- #
#  the split: head + audio + tail
# --------------------------------------------------------------------------- #

@dataclass
class Span:
    start: int          # the audio's first byte
    end: int            # one past its last
    size: int           # the whole file
    id3: int = 0        # mp3: the ID3v2 version (3 or 4); 0 when there is none


def _syncsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _fsize(fh: BinaryIO) -> int:
    if fh.writable():
        fh.flush()
    return os.fstat(fh.fileno()).st_size


def _split_mp3(fh: BinaryIO, size: int, shown: str) -> Span:
    from mutagen.id3._id3v1 import find_id3v1

    fh.seek(0)
    hdr = fh.read(10)
    start, ver = 0, 0
    if hdr[:4] == b"RIFF":
        raise Refusal(f"{shown}: an mp3 wrapped in RIFF/WAVE — not written (its tags are not ID3 at the front)")
    if hdr[:3] == b"ID3":
        if len(hdr) < 10:
            raise Refusal(f"{shown}: a cut-off ID3 header — not written")
        ver = hdr[3]
        if ver == 2:
            raise Refusal(f"{shown}: an ID3v2.2 tag — not written (it would be rewritten as v2.3/v2.4)")
        if ver not in (3, 4):
            raise Refusal(f"{shown}: an ID3v2.{ver} tag — not written")
        if any(b & 0x80 for b in hdr[6:10]):
            raise Refusal(f"{shown}: an ID3 tag size that is not synchsafe — not written")
        if ver == 4 and hdr[5] & 0x10:
            raise Refusal(f"{shown}: an ID3v2.4 tag with a footer — not written")
        start = 10 + _syncsafe(hdr[6:10])
    end = size
    tag, offset = find_id3v1(fh)
    if tag is not None:
        if offset != -128:
            raise Refusal(f"{shown}: an ID3v1 tag that is not the last 128 bytes — not written")
        end = size - 128
    if end < start:
        raise Refusal(f"{shown}: its tags run past the end of the file — not written")
    return Span(start, end, size, ver)


def _flac_blocks(fh: BinaryIO, size: int, shown: str) -> tuple[int, list[tuple[int, bytes]]]:
    """The audio's first byte and the metadata blocks (type, body) in order."""
    fh.seek(0)
    first = fh.read(10)
    pos = 10 + _syncsafe(first[6:10]) if first[:3] == b"ID3" and len(first) == 10 else 0
    fh.seek(pos)
    if fh.read(4) != b"fLaC":
        raise Refusal(f"{shown}: not a flac inside — not written")
    pos += 4
    blocks: list[tuple[int, bytes]] = []
    while True:
        h = fh.read(4)
        if len(h) < 4 or len(blocks) > 4096:
            raise Refusal(f"{shown}: its flac metadata runs past the end — not written")
        length = int.from_bytes(h[1:4], "big")
        body = fh.read(length)
        if len(body) != length:
            raise Refusal(f"{shown}: its flac metadata runs past the end — not written")
        blocks.append((h[0] & 0x7F, body))
        pos += 4 + length
        if h[0] & 0x80:
            return pos, blocks


def _atoms(fh: BinaryIO, start: int, end: int, shown: str):
    """(offset, header length, size, name) for each atom in [start, end)."""
    pos = start
    while pos + 8 <= end:
        fh.seek(pos)
        h = fh.read(8)
        size, name, hl = int.from_bytes(h[:4], "big"), h[4:8], 8
        if size == 1:
            size, hl = int.from_bytes(fh.read(8), "big"), 16
        elif size == 0:
            size = end - pos
        if size < hl or pos + size > end:
            raise Refusal(f"{shown}: not a well-formed m4a — not written")
        yield pos, hl, size, name
        pos += size


def _split_m4a(fh: BinaryIO, size: int, shown: str) -> Span:
    tops = list(_atoms(fh, 0, size, shown))
    if not any(name == b"moov" for *_x, name in tops):
        raise Refusal(f"{shown}: not an m4a inside (no moov) — not written")
    mdats = [a for a in tops if a[3] == b"mdat"]
    if len(mdats) != 1:
        raise Refusal(f"{shown}: an m4a with {len(mdats) or 'no'} mdat atoms — only one is written")
    off, hl, total, _n = mdats[0]
    return Span(off + hl, off + total, size)


def _split(fmt: str, fh: BinaryIO, shown: str) -> Span:
    size = _fsize(fh)
    if fmt == "mp3":
        return _split_mp3(fh, size, shown)
    if fmt == "flac":
        return Span(_flac_blocks(fh, size, shown)[0], size, size)
    return _split_m4a(fh, size, shown)


_MP4_PATH = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}


def _chunk_offsets(fh: BinaryIO, size: int, shown: str) -> list[int]:
    """Every stco / co64 entry under moov — where the player looks for the
    audio. A tag that grows in front of mdat moves the audio; these must move
    with it."""
    out: list[int] = []

    def walk(start: int, end: int) -> None:
        for off, hl, total, name in list(_atoms(fh, start, end, shown)):
            if name in _MP4_PATH:
                walk(off + hl, off + total)
            elif name in (b"stco", b"co64"):
                fh.seek(off + hl)
                body = fh.read(total - hl)
                width = 4 if name == b"stco" else 8
                count = int.from_bytes(body[4:8], "big")
                if len(body) < 8 + count * width:
                    raise Refusal(f"{shown}: a cut-off chunk offset table — not written")
                out.extend(int.from_bytes(body[8 + i * width:8 + (i + 1) * width], "big") for i in range(count))

    for off, hl, total, name in list(_atoms(fh, 0, size, shown)):
        if name == b"moov":
            walk(off + hl, off + total)
    return out


def _hash(fh: BinaryIO, start: int, end: int) -> str:
    h = hashlib.sha256()
    fh.seek(start)
    left = end - start
    while left > 0:
        buf = fh.read(min(_CHUNK, left))
        if not buf:
            break
        h.update(buf)
        left -= len(buf)
    return h.hexdigest()


def _read(fh: BinaryIO, start: int, end: int) -> bytes:
    fh.seek(start)
    return fh.read(end - start)


# --------------------------------------------------------------------------- #
#  mutagen: load, apply, read back
# --------------------------------------------------------------------------- #

def _load(fmt: str, fh: BinaryIO, shown: str) -> Any:
    """The tags object: ID3 (None when the mp3 has no ID3v2), FLAC, MP4."""
    from mutagen import MutagenError

    fh.seek(0)
    try:
        if fmt == "mp3":
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                return ID3(fh, translate=False, load_v1=False)
            except ID3NoHeaderError:
                return None
        if fmt == "flac":
            from mutagen.flac import FLAC

            return FLAC(fh)
        from mutagen.mp4 import MP4

        return MP4(fh)
    except MutagenError as e:
        raise Refusal(f"{shown}: mutagen cannot read it — {e}") from None


def _check_audio(fmt: str, fh: BinaryIO, span: Span, shown: str) -> None:
    if fmt != "mp3":
        return                                  # FLAC() / MP4() refuse a file that is not one
    from mutagen import MutagenError
    from mutagen.mp3 import MPEGInfo

    try:
        MPEGInfo(fh, offset=span.start)
    except MutagenError:
        raise Refusal(f"{shown}: no MPEG audio after its tags — not an mp3 inside; not written") from None


def _keep_padding(info: Any) -> int:
    """Keep the padding there is whenever the new tags fit in it, so the audio
    does not move; only a tag that outgrows it gets mutagen's default."""
    return info.padding if info.padding >= 0 else info.get_default_padding()


def _id3_enc(ver: int, value: str) -> int:
    if ver == 4:
        return 3                                 # UTF-8
    try:
        value.encode("latin-1")
        return 0
    except UnicodeEncodeError:
        return 1                                 # UTF-16 with BOM: v2.3 has no UTF-8


def _id3_field(frame: Any) -> Optional[str]:
    if frame.FrameID == "COMM":
        return "comment" if frame.desc == "" else None
    return _ID3_FIELD_OF.get(frame.FrameID)


def _id3_apply(tags: Any, ver: int, edits: dict[str, Optional[str]]) -> None:
    from mutagen import id3

    for field, value in edits.items():
        if field == "comment":
            plain = [k for k, fr in list(tags.items()) if fr.FrameID == "COMM" and fr.desc == ""]
            langs = [tags[k].lang for k in plain]
            for k in plain:
                del tags[k]
            if value is not None:
                for lang in langs or ["eng"]:
                    tags.add(id3.COMM(encoding=_id3_enc(ver, value), lang=lang, desc="", text=[value]))
        elif field == "date":
            for fid in _ID3_DATE_IDS:
                tags.delall(fid)
            if value is not None:
                if ver == 4:
                    tags.add(id3.TDRC(encoding=3, text=[value]))
                else:
                    tags.add(id3.TYER(encoding=0, text=[value[:4]]))
                    if len(value) == 10:
                        tags.add(id3.TDAT(encoding=0, text=[value[8:10] + value[5:7]]))
        else:
            fid = _ID3_IDS[field]
            tags.delall(fid)
            if value is not None:
                tags.add(getattr(id3, fid)(encoding=_id3_enc(ver, value), text=[value]))


_V1_GENRE = 127


def v1_patch(old: bytes, edits: dict[str, Optional[str]]) -> bytes:
    """An ID3v1 block with the edited fields written and every other byte
    as it was (mutagen would rebuild it from the v2 frames and lose a v1
    comment, track or year the v2 tag does not carry)."""
    from mutagen.id3 import TCON

    b = bytearray(old)

    def put(lo: int, hi: int, text: Optional[str]) -> None:
        raw = (text or "").encode("latin-1", "replace")[:hi - lo]
        b[lo:hi] = raw.ljust(hi - lo, b"\x00")

    v11 = b[125] == 0
    for field, value in edits.items():
        if field == "title":
            put(3, 33, value)
        elif field == "artist":
            put(33, 63, value)
        elif field == "album":
            put(63, 93, value)
        elif field == "date":
            put(93, 97, (value or "")[:4])
        elif field == "comment":
            put(97, 125 if v11 else 127, value)
        elif field == "track" and v11:
            n = int(value.split("/")[0]) if value else 0
            b[126] = n if 0 < n < 256 else 0
        elif field == "genre":
            names = [g.lower() for g in TCON.GENRES]
            b[_V1_GENRE] = names.index(value.lower()) if value and value.lower() in names else 255
    return bytes(b)


def _flac_keys(field: str, value: Optional[str]) -> tuple[str, ...]:
    if field == "track" and (value is None or "/" in value):
        return _FLAC_TRACK_ALL
    return _FLAC_KEYS[field]


def _apply(fmt: str, fh: BinaryIO, edits: dict[str, Optional[str]], ver: int, tail: bytes, shown: str) -> None:
    """The one edit, applied to the open file *fh* where it is."""
    obj = _load(fmt, fh, shown)
    if fmt == "mp3":
        from mutagen.id3 import ID3

        tags = obj if obj is not None else ID3()
        _id3_apply(tags, ver, edits)
        fh.seek(0)                               # mutagen reads the header where the file object stands
        tags.save(fh, v1=1, v2_version=ver, v23_sep=None, padding=_keep_padding)
        if tail:
            fh.seek(-128, 2)
            fh.write(v1_patch(tail, edits))
    elif fmt == "flac":
        if obj.tags is None:
            obj.add_tags()
        t = obj.tags
        for field, value in edits.items():
            for key in _flac_keys(field, value):
                with contextlib.suppress(KeyError):
                    del t[key]
            if value is None:
                continue
            if field == "track" and "/" in value:
                n, total = value.split("/", 1)
                t["TRACKNUMBER"], t["TRACKTOTAL"] = [n], [total]
            else:
                t[_FLAC_KEYS[field][0]] = [value]
        fh.seek(0)
        obj.save(fh, padding=_keep_padding)
    else:
        if obj.tags is None:
            obj.add_tags()
        t = obj.tags
        for field, value in edits.items():
            for key in _MP4_KEYS[field]:
                t.pop(key, None)
            if value is None:
                continue
            if field == "track":
                n, _sep, total = value.partition("/")
                t["trkn"] = [(int(n), int(total or 0))]
            else:
                t[_MP4_KEYS[field][0]] = [value]
        fh.seek(0)
        obj.save(fh, padding=_keep_padding)
    fh.flush()


def _text(frame: Any) -> list[str]:
    return [str(t) for t in getattr(frame, "text", [])]


def _misses(fmt: str, obj: Any, edits: dict[str, Optional[str]], ver: int) -> list[str]:
    """The named fields that do NOT read back as asked."""
    out: list[str] = []
    if fmt == "mp3":
        frames = list(obj.values()) if obj is not None else []
        for field, value in edits.items():
            if field == "comment":
                plain = [f for f in frames if f.FrameID == "COMM" and f.desc == ""]
                ok = not plain if value is None else bool(plain) and all(_text(f) == [value] for f in plain)
            elif field == "date":
                got = {fid: [_text(f) for f in frames if f.FrameID == fid] for fid in _ID3_DATE_IDS}
                want: dict[str, list] = {fid: [] for fid in _ID3_DATE_IDS}
                if value is not None and ver == 4:
                    want["TDRC"] = [[value]]
                elif value is not None:
                    want["TYER"] = [[value[:4]]]
                    if len(value) == 10:
                        want["TDAT"] = [[value[8:10] + value[5:7]]]
                ok = got == want
            else:
                got_frames = [_text(f) for f in frames if f.FrameID == _ID3_IDS[field]]
                ok = got_frames == ([] if value is None else [[value]])
            if not ok:
                out.append(field)
        return out
    t = obj.tags
    for field, value in edits.items():
        if fmt == "flac":
            if t is None:
                ok = value is None
            elif value is None:
                ok = not any(t.get(k) for k in _flac_keys(field, None))
            elif field == "track" and "/" in value:
                n, total = value.split("/", 1)
                ok = t.get("TRACKNUMBER") == [n] and t.get("TRACKTOTAL") == [total] and not t.get("TOTALTRACKS")
            else:
                ok = t.get(_FLAC_KEYS[field][0]) == [value]
        else:
            keys = _MP4_KEYS[field]
            if t is None:
                ok = value is None
            elif value is None:
                ok = not any(k in t for k in keys)
            elif field == "track":
                n, _sep, total = value.partition("/")
                ok = t.get("trkn") == [(int(n), int(total or 0))]
            else:
                ok = t.get(keys[0]) == [value] and not any(k in t for k in keys[1:])
        if not ok:
            out.append(field)
    return out


def _fields(fmt: str, obj: Any) -> dict[str, str]:
    """The eight fields as one string each, '' when absent — for the answer
    and the backup, never for a check."""
    out = {f: "" for f in FIELDS}
    if fmt == "mp3":
        if obj is None:
            return out
        for field, fid in _ID3_IDS.items():
            frames = obj.getall(fid)
            out[field] = "; ".join(_text(frames[0])) if frames else ""
        if obj.getall("TDRC"):
            out["date"] = "; ".join(_text(obj.getall("TDRC")[0]))
        elif obj.getall("TYER"):
            out["date"] = "; ".join(_text(obj.getall("TYER")[0]))
            tdat = obj.getall("TDAT")
            if tdat and len(_text(tdat[0])[0]) == 4:
                d = _text(tdat[0])[0]
                out["date"] += f"-{d[2:]}-{d[:2]}"
        plain = [f for f in obj.values() if f.FrameID == "COMM" and f.desc == ""]
        out["comment"] = "; ".join(_text(plain[0])) if plain else ""
        return out
    t = obj.tags
    if t is None:
        return out
    if fmt == "flac":
        for field, keys in _FLAC_KEYS.items():
            out[field] = "; ".join(t.get(keys[0]) or [])
        total = t.get("TRACKTOTAL") or t.get("TOTALTRACKS")
        if out["track"] and total:
            out["track"] += "/" + total[0]
        return out
    for field, keys in _MP4_KEYS.items():
        vals = t.get(keys[0]) or []
        if field == "track":
            out[field] = "; ".join(f"{n}/{m}" if m else str(n) for n, m in vals)
        else:
            out[field] = "; ".join(str(v) for v in vals)
    return out


def _vorbis(body: bytes) -> tuple[bytes, list[bytes]]:
    """A Vorbis comment block, raw: the vendor and each ``KEY=value`` entry."""
    def u32(i: int) -> int:
        return int.from_bytes(body[i:i + 4], "little")

    n = u32(0)
    vendor, pos = body[4:4 + n], 4 + n
    count, pos = u32(pos), pos + 4
    entries = []
    for _ in range(count):
        n = u32(pos)
        entries.append(body[pos + 4:pos + 4 + n])
        pos += 4 + n
    return vendor, entries


_PLAIN_COMM = "COMM:plain"
_ID3_IDS_OF = {**{f: (fid,) for f, fid in _ID3_IDS.items()}, "date": _ID3_DATE_IDS, "comment": (_PLAIN_COMM,)}


def _plain_comm(data: bytes, ver: int, flags: int) -> bool:
    """Is this raw COMM frame the plain comment (an empty description)? A
    frame it cannot read (compressed, encrypted, a bad encoding) is not."""
    if (ver == 3 and flags & 0x00C0) or (ver == 4 and flags & 0x000C):
        return False
    if (ver == 3 and flags & 0x0020) or (ver == 4 and flags & 0x0040):
        data = data[1:]                                   # a group id byte
    if ver == 4 and flags & 0x0001:
        data = data[4:]                                   # a data length indicator
    if ver == 4 and flags & 0x0002:
        data = data.replace(b"\xff\x00", b"\xff")
    if len(data) < 5 or data[0] > 3:
        return False
    desc = data[4:]
    if data[0] in (0, 3):
        return desc[:1] == b"\x00"
    return desc[:2] == b"\x00\x00" or desc[:4] in (b"\xff\xfe\x00\x00", b"\xfe\xff\x00\x00")


def _raw_frame_ids(fh: BinaryIO) -> list[str]:
    """The top-level frame ids of the ID3v2.3/2.4 tag as the bytes say —
    counted beside mutagen's own reading, because a frame mutagen cannot
    parse is dropped on load and would be gone from both of its readings.
    An empty frame (size 0) carries nothing and is not counted."""
    fh.seek(0)
    hdr = fh.read(10)
    if hdr[:3] != b"ID3" or len(hdr) < 10 or hdr[3] not in (3, 4):
        return []
    body = fh.read(_syncsafe(hdr[6:10]))
    if hdr[3] == 3 and hdr[5] & 0x80:
        body = body.replace(b"\xff\x00", b"\xff")           # v2.3 whole-tag unsynchronisation
    pos = 0
    if hdr[5] & 0x40 and len(body) >= 4:                     # an extended header
        pos = (_syncsafe(body[:4]) if hdr[3] == 4 else int.from_bytes(body[:4], "big") + 4)
    out = []
    while pos + 10 <= len(body) and body[pos:pos + 1] not in (b"\x00", b""):
        raw = body[pos + 4:pos + 8]
        size = _syncsafe(raw) if hdr[3] == 4 else int.from_bytes(raw, "big")
        if size:
            fid = body[pos:pos + 4].decode("latin-1")
            flags = int.from_bytes(body[pos + 8:pos + 10], "big")
            if fid == "COMM" and _plain_comm(body[pos + 10:pos + 10 + size], hdr[3], flags):
                fid = _PLAIN_COMM                         # the comment field; a described COMM is counted as kept
            out.append(fid)
        pos += 10 + size
    return sorted(out)


def _ilst_names(fh: BinaryIO, size: int, shown: str) -> list[str]:
    """The item atoms under moov.udta.meta.ilst as the bytes say (a freeform
    ---- item by its mean and name), beside mutagen's own reading."""
    out: list[str] = []

    def find(start: int, end: int, path: list[bytes]) -> None:
        for off, hl, total, name in list(_atoms(fh, start, end, shown)):
            if name != path[0]:
                continue
            inner = off + hl + (4 if name == b"meta" else 0)
            if len(path) > 1:
                find(inner, off + total, path[1:])
                continue
            for ioff, ihl, itotal, iname in list(_atoms(fh, inner, off + total, shown)):
                key = iname.decode("latin-1")
                if iname == b"----":
                    parts = {}
                    for soff, shl, stotal, sname in list(_atoms(fh, ioff + ihl, ioff + itotal, shown)):
                        if sname in (b"mean", b"name"):
                            fh.seek(soff + shl + 4)
                            parts[sname] = fh.read(stotal - shl - 4).decode("latin-1", "replace")
                    key = f"----:{parts.get(b'mean', '')}:{parts.get(b'name', '')}"
                out.append(key)

    find(0, size, [b"moov", b"udta", b"meta", b"ilst"])
    return sorted(out)


def _snapshot(fmt: str, obj: Any, fh: BinaryIO, edits: dict[str, Optional[str]], shown: str) -> dict[str, Any]:
    """Everything the edit must leave alone, as it reads: every frame, atom
    or Vorbis entry the edit does not name — by key and value repr through
    mutagen, by id as the bytes say, and for FLAC by the raw bytes of every
    block and entry."""
    if fmt == "mp3":
        named = {fid for field in edits for fid in _ID3_IDS_OF[field]}
        ids = [i for i in _raw_frame_ids(fh) if i not in named]
        if obj is None:
            return {"frames": [], "unknown": [], "ids": ids}
        return {"frames": sorted((k, repr(fr)) for k, fr in obj.items() if _id3_field(fr) not in edits),
                "unknown": [bytes(u) for u in obj.unknown_frames], "ids": ids}
    if fmt == "flac":
        named = {k for field, value in edits.items() for k in _flac_keys(field, value)}
        _start, blocks = _flac_blocks(fh, _fsize(fh), shown)
        vcs = [body for kind, body in blocks if kind == 4]
        vendor, entries = _vorbis(vcs[0]) if vcs else (None, [])
        kept = [e for e in entries if e.split(b"=", 1)[0].decode("ascii", "replace").upper() not in named]
        return {"blocks": [(kind, body) for kind, body in blocks if kind not in (1, 4)],
                "more_vorbis": vcs[1:], "vendor": vendor, "entries": kept}
    named = {k for field in edits for k in _MP4_KEYS[field]}
    t = obj.tags
    names = [n for n in _ilst_names(fh, _fsize(fh), shown) if n not in named]
    if t is None:
        return {"items": [], "failed": "[]", "names": names}
    return {"items": sorted((k, repr(v)) for k, v in t.items() if k not in named),
            "failed": repr(sorted((k, v) for k, v in getattr(t, "_failed_atoms", {}).items())), "names": names}


def _count_diff(before: list[str], after: list[str]) -> str:
    """The ids whose count differs, e.g. 'COMM ×2 → ×1'."""
    from collections import Counter

    b, a = Counter(before), Counter(after)
    return ", ".join(f"{k} ×{b[k]} → ×{a[k]}" if b[k] and a[k] else k for k in sorted(set(b) | set(a)) if b[k] != a[k])


def _snapshot_diff(fmt: str, before: dict[str, Any], after: dict[str, Any]) -> str:
    """'' when everything not named is as it was, else what changed."""
    if fmt == "mp3":
        lost = sorted({k for k, _r in set(before["frames"]) ^ set(after["frames"])})
        if lost:
            return ", ".join(lost[:4])
        if before["ids"] != after["ids"]:
            return _count_diff(before["ids"], after["ids"]) + " (a frame mutagen does not read back)"
        return "" if before["unknown"] == after["unknown"] else "frames mutagen does not know"
    if fmt == "flac":
        if before["blocks"] != after["blocks"]:
            return "a flac metadata block (picture, seek table, cue sheet …)"
        if before["more_vorbis"] != after["more_vorbis"]:
            return "a second Vorbis comment block"
        if before["vendor"] is not None and before["vendor"] != after["vendor"]:
            return "the Vorbis vendor string"
        if before["entries"] != after["entries"]:
            gone = [e.split(b"=", 1)[0].decode("ascii", "replace") for e in before["entries"] if e not in after["entries"]]
            return ", ".join(gone[:4]) or "the order of the Vorbis entries"
        return ""
    lost = sorted({k for k, _r in set(before["items"]) ^ set(after["items"])})
    if lost:
        return ", ".join(lost[:4])
    if before["names"] != after["names"]:
        return _count_diff(before["names"], after["names"]) + " (an atom mutagen does not read back)"
    return "" if before["failed"] == after["failed"] else "atoms mutagen does not know"


# --------------------------------------------------------------------------- #
#  one file: the lock, the rehearsal, the backup, the .full copy, the write
# --------------------------------------------------------------------------- #

@dataclass
class _State:
    """A file as read before an edit."""
    fmt: str
    span: Span
    ver: int
    whole: str
    audio: str
    head: bytes
    tail: bytes
    snap: dict[str, Any]
    fields: dict[str, str]
    offsets: list[int]
    fstat: os.stat_result
    obj: Any


def _state(fmt: str, fh: BinaryIO, edits: dict[str, Optional[str]], shown: str) -> _State:
    fst = os.fstat(fh.fileno())
    span = _split(fmt, fh, shown)
    _check_audio(fmt, fh, span, shown)
    obj = _load(fmt, fh, shown)
    return _State(
        fmt=fmt, span=span, ver=(span.id3 or NEW_ID3_VERSION) if fmt == "mp3" else 0,
        whole=_hash(fh, 0, span.size), audio=_hash(fh, span.start, span.end),
        head=_read(fh, 0, span.start), tail=_read(fh, span.end, span.size),
        snap=_snapshot(fmt, obj, fh, edits, shown), fields=_fields(fmt, obj),
        offsets=_chunk_offsets(fh, span.size, shown) if fmt == "m4a" else [],
        fstat=fst, obj=obj,
    )


def _rehearsal_problem(st: _State, fh: BinaryIO, edits: dict[str, Optional[str]], shown: str) -> tuple[str, dict[str, str]]:
    """Check an edited copy against the original: '' and its fields when it
    is right, else what is wrong."""
    try:
        span = _split(st.fmt, fh, shown)
    except Refusal as e:
        return f"left a file that does not split ({e})", {}
    if span.end - span.start != st.span.end - st.span.start or _hash(fh, span.start, span.end) != st.audio:
        return "changed the audio", {}
    if st.fmt == "mp3":
        if span.id3 != st.ver:
            return f"changed the ID3 version (v2.{st.ver} → v2.{span.id3})", {}
        if _read(fh, span.end, span.size) != (v1_patch(st.tail, edits) if st.tail else b""):
            return "changed the ID3v1 tag beyond the named fields", {}
    if st.fmt == "m4a":
        moved = span.start - st.span.start
        if _chunk_offsets(fh, span.size, shown) != [o + moved for o in st.offsets]:
            return "moved the audio without its chunk offsets", {}
    obj = _load(st.fmt, fh, shown)
    changed = _snapshot_diff(st.fmt, st.snap, _snapshot(st.fmt, obj, fh, edits, shown))
    if changed:
        return f"changed {changed}, which it was not asked to", {}
    missed = _misses(st.fmt, obj, edits, st.ver)
    if missed:
        return f"did not read back {', '.join(missed)} as asked", {}
    return "", _fields(st.fmt, obj)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _record(verb: str, real: str, st: _State, fields_after: dict[str, str], sha256_after: str,
            **extra: Any) -> dict[str, Any]:
    return {
        "schema": BACKUP_SCHEMA, "verb": verb, "made": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "file": real, "format": st.fmt,
        "dev": st.fstat.st_dev, "ino": st.fstat.st_ino, "size": st.span.size, "mtime_ns": st.fstat.st_mtime_ns,
        "sha256": st.whole, "sha256_after": sha256_after,
        "audio": {"offset": st.span.start, "length": st.span.end - st.span.start, "sha256": st.audio},
        "head": _b64(st.head), "tail": _b64(st.tail),
        "fields_before": st.fields, "fields_after": fields_after, **extra,
    }


def backups_dir(raw: str, *, make: bool = True) -> str:
    """The backups folder, made (0700) when missing; never a link."""
    p = os.path.abspath(os.path.expanduser(str(raw)))
    if make:
        try:
            os.makedirs(p, mode=0o700, exist_ok=True)
        except OSError as e:
            raise Refusal(f"cannot make the backups folder {p}: {e.strerror or e}") from None
    if os.path.lexists(p) and (os.path.islink(p) or not os.path.isdir(p)):
        raise Refusal(f"the backups folder is not a plain folder: {p}")
    return p


def _fsync_dir(path: str) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_backup(folder: str, real: str, record: dict[str, Any], *, full_ext: str = "") -> str:
    """One new JSON file, created exclusively, fsynced with its folder. With
    *full_ext*, ``record["full"]`` names the whole-file copy beside it
    (``<backup stem>.full<ext>``) that the write works from. A backup over
    BACKUP_MAX_BYTES is refused before anything is written: undo could never
    read it."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(real).stem).strip("._")[:60] or "file"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    for i in range(1, 1000):
        name = f"{stamp}-{stem}{'' if i == 1 else f'-{i}'}"
        path = os.path.join(folder, name + ".json")
        if full_ext and os.path.lexists(os.path.join(folder, name + ".full" + full_ext)):
            continue
        if full_ext:
            record["full"] = name + ".full" + full_ext
        data = json.dumps(record, ensure_ascii=False, indent=1).encode("utf-8")
        if len(data) > BACKUP_MAX_BYTES:
            raise Refusal(f"{real}: its tag block and trailing tags are {len(data):,} bytes as a backup, over the "
                          f"{BACKUP_MAX_BYTES:,} a backup may be — not written")
        try:
            fd = os.open(path, flags, 0o600)
        except FileExistsError:
            continue
        except OSError as e:
            raise Refusal(f"cannot write a backup in {folder}: {e.strerror or e}") from None
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as e:
            with contextlib.suppress(OSError):
                os.unlink(path)
            raise Refusal(f"cannot write a backup in {folder}: {e.strerror or e}") from None
        _fsync_dir(folder)
        return path
    raise Refusal(f"cannot name a new backup in {folder}")


def _open_target(real: str, shown: str, undone: str = "not written") -> BinaryIO:
    """The file itself, read-write, locked for the whole verb: never through a
    link, never a FIFO swapped in (O_NONBLOCK, then fstat), never truncated."""
    flags = (os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_CLOEXEC", 0))
    try:
        fd = os.open(real, flags)
    except PermissionError:
        raise Refusal(f"{shown}: the file is read-only — {undone}") from None
    except OSError as e:
        raise Refusal(f"{shown}: cannot open it to write — {e.strerror or e}; {undone}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Refusal(f"{shown}: not a regular file — {undone}")
        try:
            import fcntl
        except ImportError:                      # no flock here (Windows): the head/tail check still runs
            fcntl = None
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Refusal(f"{shown}: another tag edit holds it — {undone}") from None
            except OSError:
                pass                             # a filesystem without locks
        return os.fdopen(fd, "r+b")
    except BaseException:
        os.close(fd)
        raise


_HELD = tuple(getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n))


@contextlib.contextmanager
def signals_held():
    """SIGINT, SIGTERM and SIGHUP wait while the file itself is written. A
    SIGKILL cannot wait — the .full copy is what makes that recoverable."""
    mask = getattr(signal, "pthread_sigmask", None)
    old = mask(signal.SIG_BLOCK, _HELD) if mask is not None else None
    try:
        yield
    finally:
        if mask is not None:
            mask(signal.SIG_SETMASK, old)


def _copy_range(src: BinaryIO, start: int, length: int, dst: BinaryIO, at: int) -> None:
    src.seek(start)
    dst.seek(at)
    left = length
    while left > 0:
        buf = src.read(min(_CHUNK, left))
        if not buf:
            raise OSError(f"short read: {left} bytes missing")
        dst.write(buf)
        left -= len(buf)


def commit(rw: BinaryIO, head: bytes, tail: bytes, *, src: BinaryIO, src_start: int, length: int,
           audio_in_place: bool) -> None:
    """Write head + audio + tail into the open file where it is. The audio is
    copied from *src* (the fsynced .full copy, never the file being written)
    unless it already sits where the new head ends — then only the head and
    the tail are written and the audio is never touched."""
    if not audio_in_place:
        _copy_range(src, src_start, length, rw, len(head))
    rw.seek(0)
    rw.write(head)
    rw.seek(len(head) + length)
    rw.write(tail)
    rw.truncate()
    rw.flush()
    os.fsync(rw.fileno())


def _restore(rw: BinaryIO, fmt: str, rec: dict[str, Any], full: str, shown: str) -> str:
    """Write the file back as *rec* held it before its verb: its head and tail
    around the audio of the .full copy. '' when the whole file hashes as
    recorded, else why not."""
    try:
        with open(full, "rb") as src:
            span = _split(fmt, src, full)
            if span.end - span.start != rec["audio"]["length"] or _hash(src, span.start, span.end) != rec["audio"]["sha256"]:
                return f"the copy {full} does not hold the audio"
            commit(rw, base64.b64decode(rec["head"]), base64.b64decode(rec["tail"]), src=src,
                   src_start=span.start, length=span.end - span.start, audio_in_place=False)
    except Refusal as e:
        return str(e)
    except OSError as e:
        return f"{type(e).__name__}: {e}"
    return "" if _hash(rw, 0, _fsize(rw)) == rec["sha256"] else "the result does not hash as it did"


def _full_of(backup: str, rec: dict[str, Any]) -> str:
    name = rec.get("full") or ""
    return os.path.join(os.path.dirname(backup), name) if name else ""


def sweep(folder: str) -> None:
    """A .rehearsal-* copy over an hour old was left by a killed run: gone.
    A .full copy is never swept — its backup names it until a verb is done."""
    if not os.path.isdir(folder):
        return
    now = time.time()
    for name in os.listdir(folder):
        if not name.startswith(".rehearsal-"):
            continue
        path = os.path.join(folder, name)
        with contextlib.suppress(OSError):
            st = os.lstat(path)
            if stat.S_ISREG(st.st_mode) and now - st.st_mtime > STALE_REHEARSAL_S:
                os.unlink(path)


def interrupted(folder: str, real: str, live: str, *, skip: str = "") -> list[tuple[str, dict[str, Any]]]:
    """The backups of *real* whose verb was cut off mid-write: their .full
    copy is still there and the file hashes neither as before nor as after.
    A .full whose verb finished (or never started) is stale and removed."""
    out: list[tuple[str, dict[str, Any]]] = []
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        if name.startswith(".") or ".full." not in name:
            continue
        try:
            path, rec = load_backup(os.path.join(folder, name.split(".full.", 1)[0] + ".json"), folder)
        except Refusal:
            continue
        if rec["file"] != real or path == skip or rec.get("full") != name:
            continue
        if live in (rec["sha256"], rec["sha256_after"]):
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(folder, name))
            continue
        out.append((path, rec))
    return out


def _stuck(shown: str, real: str, found: list[tuple[str, dict[str, Any]]], undone: str) -> Refusal:
    return Refusal(f"{shown}: a previous edit was interrupted — undo file={real} backup={found[0][0]} "
                   f"finishes it; {undone}")


def _changed_since(rw: BinaryIO, st: _State) -> bool:
    """Has anything else written the file since it was read? Its size, inode,
    head and tail bytes against what the rehearsal started from (never the
    mtime: this card used to keep it, and so may another tagger)."""
    now = os.fstat(rw.fileno())
    if (now.st_dev, now.st_ino, now.st_size) != (st.fstat.st_dev, st.fstat.st_ino, st.span.size):
        return True
    return _read(rw, 0, st.span.start) != st.head or _read(rw, st.span.end, st.span.size) != st.tail


def _record_now(folder: str, real: str, fmt: str, rw: BinaryIO, shown: str, why: str) -> str:
    """Best effort, before an automatic put-back: what the file holds now, so
    nothing is replaced without a record. '' when it cannot be read."""
    try:
        st = _state(fmt, rw, {}, shown)
        return write_backup(folder, real, _record(why, real, st, st.fields, st.whole))
    except Exception:  # noqa: BLE001 — a damaged file has no tags to keep
        return ""


def _time_left(deadline: Optional[float]) -> float:
    return float("inf") if deadline is None else deadline - time.monotonic()


def _changes(before: dict[str, str], after: dict[str, str], edits: dict[str, Optional[str]]) -> str:
    return "; ".join(f"{f} '{before.get(f, '')}' → '{after.get(f, '')}'" for f in FIELDS if f in edits)


def _names(path: str, real: str, given: str) -> str:
    """The file as the answer names it: the real file behind a link."""
    return f"{given} → {real}" if os.path.islink(path) else given


def _links(rw: BinaryIO) -> str:
    n = os.fstat(rw.fileno()).st_nlink
    return f" · {n} names (hard links) see this change" if n > 1 else ""


def _write_in_place(rw: BinaryIO, st: _State, head: bytes, tail: bytes, full: str, new_span: Span,
                    target: str, rec: dict[str, Any], backup: str, folder: str, real: str, shown: str,
                    undone: str) -> None:
    """The file itself, from the verified .full copy, signals held. On a
    failure: what is there now is recorded, the file is put back as it was,
    and the reason raised; the .full copy goes only once the file verifies."""
    with signals_held():
        failed = ""
        try:
            with open(full, "rb") as src:
                commit(rw, head, tail, src=src, src_start=new_span.start, length=new_span.end - new_span.start,
                       audio_in_place=st.span.start == len(head))
            if _hash(rw, 0, _fsize(rw)) != target:
                failed = "the write did not match the rehearsal"
        except BaseException as e:  # noqa: BLE001 — anything at all mid-write: put back below, then say so
            failed = f"the write failed ({type(e).__name__}: {e})"
        if failed:
            _record_now(folder, real, st.fmt, rw, shown, "before put-back")
            why = _restore(rw, st.fmt, rec, full, shown)
            if why:
                raise Refusal(f"{shown}: {failed} and it could NOT be put back ({why}) — undo file={real} "
                              f"backup={backup} finishes it")
            with contextlib.suppress(OSError):
                os.unlink(full)
            raise Refusal(f"{shown}: {failed} — put back as it was; {undone}")
        with contextlib.suppress(OSError):
            os.unlink(full)
        _fsync_dir(folder)


def edit_file(path: str, edits: dict[str, Optional[str]], backups: str, *, shown: str = "",
              deadline: Optional[float] = None) -> tuple[str, str]:
    """Edit one file in place. Returns (answer line, backup path — '' when
    nothing needed writing). A refusal leaves the file as it was."""
    given = shown or path
    real = os.path.realpath(path)
    shown = _names(path, real, given)
    fmt = _write_format(real, shown)
    _mutagen()
    folder = backups_dir(backups, make=False)
    sweep(folder)
    with _open_target(real, shown) as rw:
        st = _state(fmt, rw, edits, shown)
        stuck = interrupted(folder, real, st.whole)
        if stuck:
            raise _stuck(shown, real, stuck, "not written")
        if not _misses(fmt, st.obj, edits, st.ver):
            already = "; ".join(f"{f} '{st.fields[f]}'" for f in FIELDS if f in edits)
            return f"{shown}: already {already} — nothing written", ""
        folder = backups_dir(backups)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".rehearsal-", suffix=Path(real).suffix.lower())
        try:
            # 1. rehearse on a copy of exactly the bytes that were read
            started = time.monotonic()
            with os.fdopen(fd, "w+b") as copy:
                rw.seek(0)
                shutil.copyfileobj(rw, copy, _CHUNK)
                copy.flush()
                if _hash(copy, 0, _fsize(copy)) != st.whole:
                    raise Refusal(f"{shown}: changed while it was read — not written")
                try:
                    _apply(fmt, copy, edits, st.ver, st.tail, shown)
                except Refusal:
                    raise
                except Exception as e:  # noqa: BLE001 — mutagen's failure is the rehearsal's answer
                    raise Refusal(f"{shown}: not written — the rehearsal failed: {type(e).__name__}: {e}") from None
                problem, fields_after = _rehearsal_problem(st, copy, edits, shown)
                if problem:
                    raise Refusal(f"{shown}: not written — the rehearsal {problem}")
                new_span = _split(fmt, copy, shown)
                head, tail = _read(copy, 0, new_span.start), _read(copy, new_span.end, new_span.size)
                rehearsed = _hash(copy, 0, new_span.size)
                os.fsync(copy.fileno())
            took = time.monotonic() - started
            need = WRITE_MARGIN * took + 1.0
            if _time_left(deadline) < need:
                raise Refusal(f"{shown}: not written — {max(0.0, _time_left(deadline)):.0f} s left of the card's wait, "
                              f"the write needs about {need:.0f} s")
            # 2. the backup, naming the .full copy, before the file is touched
            record = _record("set", real, st, fields_after, rehearsed)
            backup = write_backup(folder, real, record, full_ext=Path(real).suffix.lower())
            full = os.path.join(folder, record["full"])
            os.rename(tmp, full)
            _fsync_dir(folder)
            print(f"{shown}: backup {backup} — writing the file", flush=True)
            # 3. the file itself, where it is
            if _changed_since(rw, st):
                for p in (full, backup):
                    with contextlib.suppress(OSError):
                        os.unlink(p)
                raise Refusal(f"{shown}: another program wrote it while it was being edited — not written")
            _write_in_place(rw, st, head, tail, full, new_span, rehearsed, record, backup, folder, real, shown,
                            "not written")
            links = _links(rw)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
    return f"{shown}: {_changes(st.fields, fields_after, edits)}{links} · backup {backup}", backup


# --------------------------------------------------------------------------- #
#  undo
# --------------------------------------------------------------------------- #

def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _b64ok(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        base64.b64decode(v, validate=True)
    except (binascii.Error, ValueError):
        return False
    return True


def _atom_run(data: bytes, *, open_mdat: bool) -> bool:
    """*data* is whole MP4 atoms — and, with *open_mdat*, ends with an mdat
    atom's header whose payload follows it in the file."""
    pos = 0
    while pos < len(data):
        if pos + 8 > len(data):
            return not open_mdat and pos > 0      # a few trailing bytes after whole atoms, as the split allows
        size, name, hl = int.from_bytes(data[pos:pos + 4], "big"), data[pos + 4:pos + 8], 8
        if size == 1:
            if pos + 16 > len(data):
                return False
            size, hl = int.from_bytes(data[pos + 8:pos + 16], "big"), 16
        if not re.fullmatch(rb"[\x20-\x7e\xa9]{4}", name) or size < hl:
            return False
        if name == b"mdat" and open_mdat:
            return pos + hl == len(data)
        pos += size
        if size == 0 or pos > len(data):
            return False
    return not open_mdat


def head_problem(fmt: str, head: bytes, tail: bytes) -> str:
    """'' when *head* and *tail* are what this format's split gives, else what is wrong."""
    if fmt == "mp3":
        if head and not (head[:3] == b"ID3" and len(head) >= 10 and head[3] in (3, 4)
                         and len(head) == 10 + _syncsafe(head[6:10])):
            return "a head that is not an ID3v2.3/2.4 tag"
        ok_tail = (not tail or (len(tail) == 128 and tail[:3] == b"TAG")
                   or (len(tail) == 355 and tail[:4] == b"TAG+" and tail[227:230] == b"TAG"))
        return "" if ok_tail else "a tail that is not an ID3v1 tag"
    if fmt == "flac":
        start = 10 + _syncsafe(head[6:10]) if head[:3] == b"ID3" and len(head) >= 10 else 0
        if head[start:start + 4] != b"fLaC":
            return "a head that does not start a flac"
        return "" if not tail else "a tail on a flac"
    if not _atom_run(head, open_mdat=True):
        return "a head that is not MP4 atoms up to the mdat"
    if tail and not _atom_run(tail, open_mdat=False):
        return "a tail that is not MP4 atoms"
    return ""


def backup_problem(rec: Any) -> str:
    """'' when *rec* is a tag backup this module wrote, else what is wrong."""
    if not isinstance(rec, dict) or rec.get("schema") != BACKUP_SCHEMA:
        return f"no {BACKUP_SCHEMA} schema"
    if not isinstance(rec.get("file"), str) or not os.path.isabs(rec["file"]):
        return "no absolute file"
    if rec.get("format") not in WRITE_FORMATS.values():
        return "no format"
    for key in ("dev", "ino", "size", "mtime_ns"):
        if not _int(rec.get(key)):
            return f"no {key}"
    for key in ("sha256", "sha256_after"):
        if not isinstance(rec.get(key), str) or not _HEX64.match(rec[key]):
            return f"no {key}"
    full = rec.get("full")
    if full is not None and (not isinstance(full, str) or not re.fullmatch(r"[A-Za-z0-9._-]+\.full\.(mp3|flac|m4a)", full)):
        return "a full copy that is not a plain name"
    audio = rec.get("audio")
    if (not isinstance(audio, dict) or not _int(audio.get("offset")) or not _int(audio.get("length"))
            or not isinstance(audio.get("sha256"), str) or not _HEX64.match(audio["sha256"])):
        return "no audio record"
    if not _b64ok(rec.get("head")) or not _b64ok(rec.get("tail")):
        return "no head or tail"
    head, tail = base64.b64decode(rec["head"]), base64.b64decode(rec["tail"])
    if len(head) != audio["offset"] or len(head) + audio["length"] + len(tail) != rec["size"]:
        return "sizes that do not add up"
    why = head_problem(rec["format"], head, tail)
    if why:
        return why
    for key in ("fields_before", "fields_after"):
        f = rec.get(key)
        if not isinstance(f, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in f.items()):
            return f"no {key}"
    return ""


def load_backup(raw: str, folder: str) -> tuple[str, dict[str, Any]]:
    """A backup this card wrote: a plain .json file inside the backups folder."""
    p = os.path.abspath(os.path.expanduser(str(raw)))
    if os.path.islink(p):
        raise Refusal(f"{raw}: a link — a backup is a plain file in {folder}; not undone")
    if not p.lower().endswith(".json"):
        raise Refusal(f"{raw}: not a backup (.json) — not undone")
    real, root = os.path.realpath(p), os.path.realpath(folder)
    if real == root or os.path.commonpath([real, root]) != root:
        raise Refusal(f"{raw}: not in the backups folder {folder} — not undone")
    try:
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_CLOEXEC", 0))
    except OSError as e:
        raise Refusal(f"{raw}: {e.strerror or e} — not undone") from None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise Refusal(f"{raw}: not a regular file — not undone")
        if st.st_size > BACKUP_MAX_BYTES:
            raise Refusal(f"{raw}: too big for a tag backup — not undone")
        data = fh.read()
    try:
        rec = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refusal(f"{raw}: not a tag backup (not JSON) — not undone") from None
    why = backup_problem(rec)
    if why:
        raise Refusal(f"{raw}: not a tag backup ({why}) — not undone")
    return real, rec


def undo_file(raw_file: str, raw_backup: str, backups: str, *, deadline: Optional[float] = None) -> str:
    _mutagen()
    folder = backups_dir(backups)
    sweep(folder)
    path, rec = load_backup(raw_backup, folder)
    real = os.path.realpath(os.path.expanduser(str(raw_file)))
    shown = _names(os.path.expanduser(str(raw_file)), real, str(raw_file))
    if rec["file"] != real:
        raise Refusal(f"{shown}: {os.path.basename(path)} is a backup of {rec['file']} — not undone")
    fmt = _write_format(real, shown)
    if fmt != rec["format"]:
        raise Refusal(f"{shown}: the backup is of a {rec['format']}, the file is a {fmt} — not undone")
    with _open_target(real, shown, "not undone") as rw:
        now = os.fstat(rw.fileno())
        if (now.st_dev, now.st_ino) != (rec["dev"], rec["ino"]):
            raise Refusal(f"{shown}: the file was replaced since — not undone")
        live = _hash(rw, 0, _fsize(rw))
        full = _full_of(path, rec)
        has_full = bool(full) and os.path.isfile(full) and not os.path.islink(full)
        stuck = interrupted(folder, real, live, skip=path)
        if stuck:
            raise _stuck(shown, real, stuck, "not undone")
        if live == rec["sha256"]:
            if has_full:
                os.unlink(full)
            return f"{shown}: already as {os.path.basename(path)} holds — nothing undone"
        if has_full and live != rec["sha256_after"]:
            # the verb was cut off mid-write: roll it back from the .full copy
            with signals_held():
                why = _restore(rw, fmt, rec, full, shown)
            if why:
                raise Refusal(f"{shown}: the interrupted {rec['verb']} could not be rolled back ({why}) — "
                              f"the copy {full} is kept")
            os.unlink(full)
            _fsync_dir(folder)
            return f"{shown}: the interrupted {rec['verb']} is rolled back — the file is as {os.path.basename(path)} held"
        if live != rec["sha256_after"]:
            try:
                span = _split(fmt, rw, shown)
                same_sound = (span.end - span.start == rec["audio"]["length"]
                              and _hash(rw, span.start, span.end) == rec["audio"]["sha256"])
            except Refusal:
                same_sound = False
            if not same_sound:
                raise Refusal(f"{shown}: the sound changed since — not undone")
            raise Refusal(f"{shown}: the file changed since this edit — not undone; its current tags are kept")
        if has_full:
            os.unlink(full)                       # the verb finished; its copy was left behind
        st = _state(fmt, rw, {}, shown)
        head, tail = base64.b64decode(rec["head"]), base64.b64decode(rec["tail"])
        length = st.span.end - st.span.start
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".rehearsal-", suffix=Path(real).suffix.lower())
        try:
            # 1. the file as it will be, whole, in a copy: what a cut-off write finishes from
            started = time.monotonic()
            with os.fdopen(fd, "w+b") as copy:
                copy.write(head)
                _copy_range(rw, st.span.start, length, copy, len(head))
                copy.seek(len(head) + length)
                copy.write(tail)
                copy.flush()
                if _hash(copy, 0, _fsize(copy)) != rec["sha256"]:
                    raise Refusal(f"{shown}: the backup does not rebuild the file — not undone")
                os.fsync(copy.fileno())
            took = time.monotonic() - started
            need = WRITE_MARGIN * took + 1.0
            if _time_left(deadline) < need:
                raise Refusal(f"{shown}: not undone — {max(0.0, _time_left(deadline)):.0f} s left of the card's wait, "
                              f"the write needs about {need:.0f} s")
            new_rec = _record("undo", real, st, dict(rec["fields_before"]), rec["sha256"], undoes=path)
            new_backup = write_backup(folder, real, new_rec, full_ext=Path(real).suffix.lower())
            ufull = os.path.join(folder, new_rec["full"])
            os.rename(tmp, ufull)
            _fsync_dir(folder)
            print(f"{shown}: backup {new_backup} — writing the file", flush=True)
            if _changed_since(rw, st):
                for p in (ufull, new_backup):
                    with contextlib.suppress(OSError):
                        os.unlink(p)
                raise Refusal(f"{shown}: another program wrote it during the undo — not undone")
            _write_in_place(rw, st, head, tail, ufull, Span(len(head), len(head) + length, rec["size"]),
                            rec["sha256"], new_rec, new_backup, folder, real, shown, "not undone")
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
    after = {f: rec["fields_before"].get(f, "") for f in FIELDS}
    changed = {f: None for f in FIELDS if st.fields.get(f, "") != after[f]}
    what = _changes(st.fields, after, changed) or "tags"
    return f"{shown}: put back as {os.path.basename(path)} held — {what} · backup {new_backup}"


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

_STARTED = time.monotonic()
_DOOR_SLACK_S = 2.0              # the interpreter's start and the door's own work


def _deadline(args: argparse.Namespace) -> Optional[float]:
    budget = getattr(args, "budget", None)
    return None if budget is None else _STARTED + float(budget) - _DOOR_SLACK_S


def read_verb(args: argparse.Namespace) -> str:
    path = audio_file(args.file)
    tags = read_tags(path)
    lines = [f"file: {path}"]
    ordered = [k for k in FIELDS if k in tags] + sorted(k for k in tags if k not in FIELDS)
    lines += [f"{k}: {' '.join(tags[k].split())}" for k in ordered] or ["(no tags)"]
    return "\n".join(lines)


def set_verb(args: argparse.Namespace) -> str:
    _mutagen()
    edits = edits_from(args)
    p = input_file(args.file)
    return edit_file(str(p), edits, args.backups, shown=str(args.file), deadline=_deadline(args))[0]


def _batch_targets(folder: str) -> tuple[list[str], list[str]]:
    """The files batch-set edits (direct children, name order, one per
    inode) and the ones it skips, named with why."""
    targets, skipped, seen = [], [], set()
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if name.startswith(".") or os.path.isdir(path):
            continue                                     # subfolders are never entered
        if not name.lower().endswith(AUDIO_SUFFIXES):
            continue
        real = os.path.realpath(path)
        if os.path.islink(path) and os.path.dirname(real) != folder:
            skipped.append(f"{name} (a link out of the folder)")
            continue
        ext = os.path.splitext(real)[1].lower()
        if ext not in WRITE_FORMATS:
            skipped.append(f"{name} ({ext.lstrip('.') or 'no suffix'} — {NOT_WRITTEN})")
            continue
        try:
            st = os.stat(real)
        except OSError:
            skipped.append(f"{name} (cannot be read)")
            continue
        if (st.st_dev, st.st_ino) in seen:
            continue                                     # a hard link or a link to a sibling: edited once
        seen.add((st.st_dev, st.st_ino))
        targets.append(path)
    return targets, skipped


def batch_verb(args: argparse.Namespace) -> str:
    _mutagen()
    edits = edits_from(args)
    folder = os.path.realpath(input_folder(args.folder))
    targets, skipped = _batch_targets(folder)
    skip_line = f"skipped: {'; '.join(skipped)}" if skipped else ""
    if len(targets) > BATCH_MAX:
        raise Refusal(f"{folder}: {len(targets)} files — batch-set takes at most {BATCH_MAX}; nothing written")
    if not targets:
        raise Refusal(f"{folder}: no mp3, flac or m4a directly in it — nothing written" + (f"; {skip_line}" if skip_line else ""))
    deadline = _deadline(args)
    done: list[str] = []
    lines: list[str] = []
    for path in targets:
        name = os.path.basename(path)
        try:
            line, backup = edit_file(path, edits, args.backups, shown=name, deadline=deadline)
        except Refusal as e:
            raise Refusal(f"{folder}: stopped at {name} — {e}; done before it: {'; '.join(done) or 'none'}; "
                          f"not reached: {len(targets) - len(done) - 1}") from None
        done.append(f"{name} (backup {backup})" if backup else f"{name} (already so)")
        lines.append(line)
    head = f"{folder}: {len(done)} file{'s' if len(done) != 1 else ''} done"
    return "\n".join([head, *lines] + ([skip_line] if skip_line else []))


def undo_verb(args: argparse.Namespace) -> str:
    return undo_file(args.file, args.backup, args.backups, deadline=_deadline(args))


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def _seconds(text: str) -> float:
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"seconds, got {text!r}") from None
    if not 0 < v <= 3600:
        raise argparse.ArgumentTypeError(f"seconds above 0 and at most 3600, got {text!r}")
    return v


def _field_flags(s: argparse.ArgumentParser) -> None:
    s.add_argument("--backups", required=True)
    s.add_argument("--budget", type=_seconds, default=None)
    for field in FIELDS:
        s.add_argument("--" + field.replace("_", "-"), dest=field, default=None)
    s.add_argument("--clear", default=None)


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.tags",
               description="Tag verbs for the tags card: read; set, batch-set and undo in place.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    s = sub.add_parser("read", help="every tag, as key: value lines")
    s.add_argument("file")
    s.set_defaults(verb_fn=read_verb)

    s = sub.add_parser("set", help="change the named tags of one file in place")
    s.add_argument("file")
    _field_flags(s)
    s.set_defaults(verb_fn=set_verb)

    s = sub.add_parser("batch-set", help="the same change on every mp3/flac/m4a directly in one folder")
    s.add_argument("folder")
    _field_flags(s)
    s.set_defaults(verb_fn=batch_verb)

    s = sub.add_parser("undo", help="put a file back as a backup of it holds it")
    s.add_argument("file")
    s.add_argument("backup")
    s.add_argument("--backups", required=True)
    s.add_argument("--budget", type=_seconds, default=None)
    s.set_defaults(verb_fn=undo_verb)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
