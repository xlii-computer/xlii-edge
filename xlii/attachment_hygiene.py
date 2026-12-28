"""Attachment hygiene at the wire (proposals/muc-wire-hygiene.md H4).

A payload need not ride in text: a file handed to a seat (an image for a
vision seat, a PDF, an archive) is a byte surface no human reviews. This is
the **deterministic** half of the detector catalog — cheap, no false
positives on clean files — and nothing statistical (no chi-square / RS over
pixels; that stays out of the hot path by design).

- **Magic vs. name**: the format from the file's first bytes against the
  extension it claims.
- **Trailing data**: bytes after a PNG's IEND, a PDF's last ``%%EOF``, a
  ZIP's end-of-central-directory record.
- **Polyglot**: a second format's signature inside the file (PNG+ZIP is the
  classic), or a PDF header not at the start.
- **Metadata strings**: PNG tEXt / iTXt / zTXt chunks and JPEG comments and
  APP1 (EXIF / XMP) segments run through the text wall (text_hygiene); a long
  base64 or hex blob there is noted.

Each structural finding counts toward credibility, so the H2 quarantine
threshold (``hygiene_quarantine_credibility``, default 3) applies to files
exactly as it does to text.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Optional

from xlii.text_hygiene import Finding, HygieneReport, scan_text

# (format, signature, offset)
_MAGIC: tuple[tuple[str, bytes, int], ...] = (
    ("png", b"\x89PNG\r\n\x1a\n", 0),
    ("jpeg", b"\xff\xd8\xff", 0),
    ("gif", b"GIF87a", 0), ("gif", b"GIF89a", 0),
    ("webp", b"WEBP", 8),
    ("tiff", b"II*\x00", 0), ("tiff", b"MM\x00*", 0),
    ("bmp", b"BM", 0),
    ("wav", b"WAVE", 8),
    ("aiff", b"AIFF", 8),
    ("au", b".snd", 0),
    ("pdf", b"%PDF-", 0),
    ("zip", b"PK\x03\x04", 0), ("zip", b"PK\x05\x06", 0),
    ("gzip", b"\x1f\x8b", 0),
    ("tar", b"ustar", 257),
    ("sqlite", b"SQLite format 3\x00", 0),
)
_EXT = {
    "png": {"png"}, "jpeg": {"jpg", "jpeg", "jpe"}, "gif": {"gif"}, "webp": {"webp"},
    "tiff": {"tif", "tiff"}, "bmp": {"bmp"}, "wav": {"wav"}, "aiff": {"aif", "aiff"},
    "au": {"au", "snd"}, "pdf": {"pdf"},
    "zip": {"zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "jar", "apk", "epub"},
    "gzip": {"gz", "tgz"}, "tar": {"tar"}, "sqlite": {"sqlite", "sqlite3", "db"},
}
_INNER = ((b"PK\x03\x04", "zip"), (b"%PDF-", "pdf"), (b"\x89PNG\r\n\x1a\n", "png"),
          (b"Rar!\x1a\x07", "rar"), (b"7z\xbc\xaf\x27\x1c", "7z"))
_CONTAINERS = frozenset({"zip", "gzip", "tar"})
_META_HARMLESS = frozenset({"BOM"})     # a byte-order mark in EXIF text is not a carrier
_BLOB = re.compile(rb"(?:[A-Za-z0-9+/]{120,}={0,2})|(?:[0-9a-fA-F]{160,})")
_SCAN_LIMIT = 50_000_000


def sniff(data: bytes) -> str:
    """The format the first bytes name, or ''."""
    for fmt, sig, off in _MAGIC:
        if data[off:off + len(sig)] == sig:
            if fmt in ("webp", "wav", "aiff") and data[:4] not in (b"RIFF", b"FORM"):
                continue
            return fmt
    return ""


def _png_chunks(data: bytes):
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        yield ctype, body, pos + 12 + length
        if ctype == b"IEND":
            return
        pos += 12 + length


def _trailing(fmt: str, data: bytes) -> int:
    """Bytes past the format's own end, or 0."""
    if fmt == "png":
        end = 0
        for ctype, _body, nxt in _png_chunks(data):
            if ctype == b"IEND":
                end = nxt
        return max(0, len(data) - end) if end else 0
    if fmt == "pdf":
        i = data.rfind(b"%%EOF")
        return len(data[i + 5:].strip(b" \t\r\n\x00")) if i >= 0 else 0
    if fmt == "zip":
        i = data.rfind(b"PK\x05\x06")
        if i < 0 or i + 22 > len(data):
            return 0
        comment_len = struct.unpack("<H", data[i + 20:i + 22])[0]
        return max(0, len(data) - (i + 22 + comment_len))
    # Not JPEG: a phone's motion photo appends its video after the end marker
    # by design — that is not a finding.
    return 0


def _metadata_text(fmt: str, data: bytes) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    if fmt == "png":
        for ctype, body, _ in _png_chunks(data):
            if ctype in (b"tEXt", b"iTXt", b"zTXt"):
                if ctype == b"zTXt":
                    import zlib

                    key, _, rest = body.partition(b"\x00")
                    try:
                        body = key + b": " + zlib.decompress(rest[1:])
                    except zlib.error:
                        pass
                out.append((ctype.decode(), body))
    elif fmt == "jpeg":
        pos = 2
        while pos + 4 <= len(data) and data[pos] == 0xFF:
            marker = data[pos + 1]
            if marker in (0xD9, 0xDA):          # end, or start of scan: metadata is over
                break
            seglen = struct.unpack(">H", data[pos + 2:pos + 4])[0]
            body = data[pos + 4:pos + 2 + seglen]
            if marker == 0xFE:
                out.append(("COM", body))
            elif marker == 0xE1:
                out.append(("APP1", body))
            pos += 2 + seglen
    return out


def scan_attachment(data: bytes, *, name: str = "") -> HygieneReport:
    """The deterministic structure checks over one file's bytes."""
    rep = HygieneReport(path=name or None, raw_size=len(data), binary_suspect=True)
    data = data[:_SCAN_LIMIT]
    fmt = sniff(data)
    ext = Path(name).suffix.lower().lstrip(".") if name else ""

    def find(kind: str, label: str, detail: str, credible: bool = True) -> None:
        rep.findings.append(Finding(kind=kind, label=label, detail=detail, credibility=credible))
        if credible:
            rep.credibility += 1

    if ext and fmt and ext not in _EXT.get(fmt, set()):
        find("attachment", "MAGIC_MISMATCH", f"named .{ext} but the bytes are {fmt}")
    if fmt:
        extra = _trailing(fmt, data)
        if extra:
            find("attachment", "TRAILING_DATA", f"{extra:,} bytes after the {fmt} end")
    # An archive holds other files by design; a second signature inside one is
    # its contents, not a polyglot (live 2026-10-24: every extension .zip that
    # stores a PNG). The check is for images, documents and audio.
    for sig, inner in (() if fmt in _CONTAINERS else _INNER):
        if inner == fmt:
            continue
        at = data.find(sig, 1)
        # a 4-byte match can happen by chance inside compressed data: an inner
        # zip must also carry a central directory, an inner pdf a version.
        if at > 0 and inner == "zip" and b"PK\x01\x02" not in data[at:]:
            at = -1
        if at > 0 and inner == "pdf" and not re.match(rb"%PDF-\d\.\d", data[at:at + 8]):
            at = -1
        if at > 0:
            find("attachment", "POLYGLOT", f"a {inner} signature at byte {at:,} inside a "
                                            f"{fmt or 'file of unknown type'}")
            break
    for where, raw in _metadata_text(fmt, data):
        text = raw.decode("utf-8", errors="replace")
        meta = scan_text(text)
        for f in meta.findings:
            if f.credibility and f.label not in _META_HARMLESS:
                find("attachment", f"META_{f.label}", f"{where}: {f.detail or f.label}")
        if _BLOB.search(raw):
            find("attachment", "META_BLOB", f"{where}: a long base64/hex blob in the metadata",
                 credible=False)
    return rep


def scan_file(path: Path, *, name: Optional[str] = None) -> HygieneReport:
    p = Path(path)
    return scan_attachment(p.read_bytes(), name=name or p.name)


def summary(rep: HygieneReport) -> str:
    """One line: what was found, or ''."""
    labels = [f.label for f in rep.findings]
    return ", ".join(dict.fromkeys(labels))
