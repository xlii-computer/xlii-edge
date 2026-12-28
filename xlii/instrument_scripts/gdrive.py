"""Google Drive export — the ``gdrive`` stock card's ``export``
(xlii/stock_plugins/gdrive.md, proposals/google-ecosphere.md §3.6, G3).

``python -m xlii.instrument_scripts.gdrive export --file <id|link|path> --as
<format> [--to <new file>]`` reads a Google Doc, Sheet or Slides deck as text
with Google's own export (``files/<id>/export?mimeType=…``) on the owner's
Drive grant (``drive.readonly``, :mod:`xlii.google_oauth`'s ``drive``
compartment — the same sign-in as ``gdrive://``):

* a Doc as ``markdown`` (``text/markdown``) or ``text`` (``text/plain``);
* a Sheet as ``csv`` (``text/csv`` — Google exports the first sheet);
* a Slides deck as ``text``.

``--file`` is the file's path in My Drive (``Notes/Story``, or
``gdrive://Notes/Story``), ``id:<its id>``, or its ``docs.google.com`` link — a
bare value is always a path, never guessed to be an id. The answer is capped:
:data:`EXPORT_MAX` bytes are read at most (a larger export is refused, nothing
kept), :data:`OUTPUT_MAX` characters are shown. ``--to`` keeps the whole
export as a NEW file instead (never over anything; a seat's only in its own
area — the door's ``kind: dest`` rule). A file's words are a stranger's: the
action is ``untrusted_output``.
"""

from __future__ import annotations

import re
import sys
import urllib.parse
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, dest_file, play, write_new
from xlii.instrument_scripts.google_common import block, call, call_raw, clean, quoted

COMPARTMENT = "drive"
API = "https://www.googleapis.com/drive/v3"
EXPORT_MAX = 4 << 20             # bytes of an export read (Google's own export limit is 10 MB)
OUTPUT_MAX = 16_000              # characters shown
DOC = "application/vnd.google-apps.document"
SHEET = "application/vnd.google-apps.spreadsheet"
SLIDES = "application/vnd.google-apps.presentation"
FORMATS = {"markdown": "text/markdown", "text": "text/plain", "csv": "text/csv"}
ALLOWED = {DOC: ("markdown", "text"), SHEET: ("csv",), SLIDES: ("text",)}
KIND = {DOC: "Google Doc", SHEET: "Google Sheet", SLIDES: "Google Slides deck"}
_ID = re.compile(r"[A-Za-z0-9_-]{20,200}")
_LINK_ID = re.compile(r"/d/([A-Za-z0-9_-]{20,200})(?:[/?#]|$)")

DATA_PARAMS: dict[str, tuple[str, ...]] = {}


def file_id(raw: Any) -> tuple[str, list[str]]:
    """``(id, [])`` for ``id:<id>`` or a Google link, ``('', parts)`` for a
    path in My Drive. A bare value is ALWAYS a path — a long name with no
    slash (``Quarterly_Report_2026_final``) is a name, never taken for an id
    (G3 review L5); an id is said as ``id:<id>``."""
    s = str(raw or "").strip()
    if not s:
        raise Refusal("file is required — a path in My Drive, id:<id>, or a docs.google.com link")
    if s.lower().startswith(("https://", "http://")):
        try:
            u = urllib.parse.urlsplit(s)
            host = (u.hostname or "").lower()
        except ValueError:
            raise Refusal(f"not a link: {clean(s, 80)!r}") from None
        if host not in ("docs.google.com", "drive.google.com"):
            raise Refusal(f"a link is docs.google.com or drive.google.com, got {clean(host, 60)!r}")
        m = _LINK_ID.search(u.path)
        q = urllib.parse.parse_qs(u.query).get("id", [""])[0]
        fid = m.group(1) if m else q
        if not _ID.fullmatch(fid or ""):
            raise Refusal("no file id in that link — open the file and copy its address")
        return fid, []
    if s.lower().startswith("id:"):
        fid = s[3:].strip()
        if not _ID.fullmatch(fid):
            raise Refusal(f"id:{clean(fid, 60)} is not a Drive file id (20 or more letters, digits, - and _)")
        return fid, []
    if s.startswith("gdrive://"):
        s = s[len("gdrive://"):]
    parts = [urllib.parse.unquote(p) for p in s.strip("/").split("/") if p]
    if not parts:
        raise Refusal("file names a file, not My Drive itself")
    return "", parts


def resolve(raw: Any) -> dict[str, Any]:
    """The file's id, name and type."""
    fid, parts = file_id(raw)
    if parts:
        from xlii import gdrive

        try:
            item = gdrive.resolve_parts(parts)
        except FileNotFoundError as e:
            raise Refusal(str(e)) from None
        except gdrive.GdriveError as e:
            raise Refusal(f"find {quoted('/'.join(parts), 120)}: {e}") from None
        if item.is_folder:
            raise Refusal(f"{quoted('/'.join(parts), 120)} is a folder — export takes a Doc, Sheet or Slides deck")
        return {"id": item.id, "name": item.name, "mimeType": item.mime}
    url = f"{API}/files/{fid}?" + urllib.parse.urlencode({"fields": "id,name,mimeType", "supportsAllDrives": "true"})
    return call(COMPARTMENT, "GET", url, "look the file up")


def pick_format(mime: str, wanted: str) -> str:
    allowed = ALLOWED.get(mime)
    if not allowed:
        raise Refusal(f"export reads Google's own Docs, Sheets and Slides; this is {clean(mime or '?', 80)} — "
                      "read a stored file with gdrive:// instead")
    w = str(wanted or "auto").strip().lower()
    if w in ("", "auto"):
        return allowed[0]
    if w not in allowed:
        raise Refusal(f"a {KIND[mime]} exports as {' or '.join(allowed)}, not {clean(w, 20)}")
    return w


def export_url(fid: str, fmt: str) -> str:
    return f"{API}/files/{fid}/export?" + urllib.parse.urlencode({"mimeType": FORMATS[fmt]})


def v_export(a: Any) -> str:
    dest = dest_file(a.to) if str(a.to or "").strip() else None
    meta = resolve(a.file)
    fid = str(meta.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", fid):
        raise Refusal("Google answered no file id")
    mime = str(meta.get("mimeType") or "")
    fmt = pick_format(mime, a.as_)
    raw = call_raw(COMPARTMENT, "GET", export_url(fid, fmt), "export", max_bytes=EXPORT_MAX)
    name = quoted(meta.get("name") or fid, 120)
    what = f"{name} ({KIND.get(mime, 'file')}) as {fmt}"
    if dest is not None:
        write_new(dest, lambda fh: fh.write(raw))
        return f"exported {what} — {len(raw):,} bytes kept as a new file: {dest}"
    text = raw.decode("utf-8", "replace")
    return f"{what}, {len(raw):,} bytes:\n{block(text, OUTPUT_MAX)}"


def check_params(action_id: str, params: dict[str, Any]) -> str:
    try:
        if action_id == "export":
            file_id(params.get("file"))
            w = str(params.get("as") or "auto").strip().lower()
            if w not in ("auto", *FORMATS):
                raise Refusal(f"as is auto, {', '.join(FORMATS)}")
    except Refusal as e:
        return str(e)
    except ValueError as e:                      # nothing in a line's params escapes as a traceback (L6)
        return f"file: {clean(e, 120)}"
    return ""


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.gdrive",
               description="Export a Google Doc, Sheet or Slides deck as text for the gdrive card.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    e = sub.add_parser("export", help="a Doc as markdown or text, a Sheet as csv, Slides as text")
    e.add_argument("--file", required=True)
    e.add_argument("--as", dest="as_", default="auto", choices=("auto", *FORMATS))
    e.add_argument("--to", default="")
    e.set_defaults(verb_fn=v_export)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
