"""The preview — a picture over the tape, nothing moved (proposals/image-preview.md).

Owner, 2026-10-07: "i still get stray '3rd' panels opening occasionally … around
either images/canvas/and or attachments/artifact stuff … popups to show images
when those panels are opened — this way the 'popup' acts as a preview, and a
user can preview images in a folder before 'send'ing it to the tape as opened or
focused on"; "lets do clicks".

The face asks ``preview_state(root, state, address=…)`` for one picture and its
company: the pictures in the same folder, the artifact store for a made picture,
the attachment tray for an attached one — the picture inline (the file card's cap)
and the company as small thumbnails, so the card over the tape can page through
them. Read-only: nothing here opens a pane, writes a row or touches a file. The
terminal's ``/preview`` uses the same resolver and draws with the terminal's own
inline preview where it can.
"""

from __future__ import annotations

import base64
import io
import os
import threading
from pathlib import Path
from typing import Any, Optional

__all__ = ["THUMB_PX", "THUMB_WINDOW", "MAX_SIBLINGS", "IMAGE_SUFFIXES", "images_in",
           "resolve_preview", "thumb_b64", "preview_state"]

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})   # the face's inline set (serve_face.wire)
MAX_INLINE_BYTES = 5 * 1024 * 1024    # the file card's cap (serve_face.wire.MAX_INLINE_IMAGE_BYTES)
THUMB_PX = 96                         # a thumbnail's long side; the strip draws it at 64 css px
THUMB_WINDOW = 24                     # thumbnails around the picture; the rest of the folder is named, not drawn
MAX_SIBLINGS = 80                     # names carried per reply
_IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")   # Pillow opens nothing else here (a hand-named file is still only these)
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
_THUMB_CACHE = 400
_thumbs: dict[str, tuple[tuple[int, int], str]] = {}   # path → ((mtime_ns, size), b64) — a folder pages without re-decoding
_thumbs_lock = threading.Lock()                        # previews build off the reader: two may overlap


def _mtime_ns(p: Path) -> int:
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return 0


def images_in(folder: Path, *, newest_first: bool = False) -> list[Path]:
    """The pictures in *folder* (by suffix, regular files, nothing hidden):
    name order for a folder of the owner's, newest first for the artifact
    store whose names are hashes."""
    try:
        files = [p for p in Path(folder).iterdir()
                 if not p.name.startswith(".") and p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
    except OSError:
        return []
    if newest_first:
        files.sort(key=lambda p: (-_mtime_ns(p), p.name))
    else:
        files.sort(key=lambda p: p.name.lower())
    return files


def _tray(state: Any) -> list[Path]:
    out: list[Path] = []
    for e in list(getattr(state, "attached_files", None) or []):
        path = e.get("path") if isinstance(e, dict) else e
        if not path:
            continue
        p = Path(str(path))
        if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file():
            out.append(p)
    return out


def _store(root: Optional[Path]) -> Optional[Path]:
    if not root:
        return None
    from xlii.artifacts import artifacts_dir

    return artifacts_dir(Path(root))


def resolve_preview(address: str, root: Optional[Path], state: Any = None,
                    *, base: Optional[Path] = None) -> tuple[list[Path], int, str, str]:
    """``(pictures, index, where, problem)`` for *address*: '' = the latest
    made picture (else the tray); ``artifacts://<name>`` / ``canvas://<name>``
    = that made picture among the store's; ``attachments://`` = the tray;
    ``file://<path>`` or a path = that picture among its folder's, or a
    folder's first. A relative path is read from *base* (the desk's cwd,
    else the project root), never the process's."""
    raw = str(address or "").strip()
    store = _store(root)
    if not raw or raw in ("artifacts://", "canvas://"):
        made = images_in(store, newest_first=True) if store else []
        if made:
            return made, 0, "made pictures", ""
        tray = _tray(state)
        if tray:
            return tray, 0, "attachments", ""
        return [], 0, "", "nothing to preview yet — a made picture or an attached one"
    if raw.startswith(("artifacts://", "canvas://")):
        name = Path(raw.split("://", 1)[1]).name
        made = images_in(store, newest_first=True) if store else []
        for i, p in enumerate(made):
            if p.name == name:
                return made, i, "made pictures", ""
        tray = _tray(state)
        for i, p in enumerate(tray):
            if p.name == name:
                return tray, i, "attachments", ""
        return [], 0, "", f"no picture named {name}"
    if raw in ("attachments://", "locker://", "tray"):
        tray = _tray(state)
        return (tray, 0, "attachments", "") if tray else ([], 0, "", "nothing attached")
    if raw.startswith(("attachments://", "locker://")):
        key = raw.split("://", 1)[1]                  # a sibling's paging address: its place in the tray, or a name
        tray = _tray(state)
        i = int(key) if key.isdigit() else next((k for k, q in enumerate(tray) if q.name == key), -1)
        if 0 <= i < len(tray):
            return tray, i, "attachments", ""
        return [], 0, "", f"no attached picture {key}"
    if raw.startswith("file://"):
        raw = raw[len("file://"):]
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        anchor = base or (Path(root) if root else None)
        if anchor is None:
            return [], 0, "", f"{raw}: need a full path here"
        p = Path(anchor) / p
    if p.is_dir():
        files = images_in(p)
        return (files, 0, str(p), "") if files else ([], 0, str(p), f"no pictures in {p}")
    if p.is_file():
        if p.suffix.lower() not in IMAGE_SUFFIXES:
            return [], 0, "", f"{p.name}: not a picture"
        files = images_in(p.parent)
        i = next((k for k, q in enumerate(files) if q.name == p.name), -1)
        if i < 0:
            files, i = [p], 0                       # a hidden or odd name: alone
        return files, i, str(p.parent), ""
    return [], 0, "", f"no such file: {p}"


def thumb_b64(p: Path) -> str:
    """A JPEG thumbnail of *p* as base64, cached by the file's mtime and size;
    '' when the picture cannot be read (the strip shows the name instead).
    The header is checked before any decode, the four types only."""
    p = Path(p)
    try:
        st = p.stat()
    except OSError:
        return ""
    key, tag = str(p), (st.st_mtime_ns, st.st_size)
    with _thumbs_lock:
        hit = _thumbs.get(key)
    if hit and hit[0] == tag:
        return hit[1]
    out = _make_thumb(p, st.st_size)
    with _thumbs_lock:
        if len(_thumbs) >= _THUMB_CACHE:
            for k in list(_thumbs)[: _THUMB_CACHE // 4]:
                _thumbs.pop(k, None)
        _thumbs[key] = (tag, out)
    return out


def _make_thumb(p: Path, size: int) -> str:
    if size <= 0 or size > 64 * 1024 * 1024:
        return ""
    try:
        from PIL import Image, ImageOps

        from xlii.serve_face.backdrops import MAX_PIXELS

        with Image.open(p, formats=_IMAGE_FORMATS) as im:
            w, h = im.size
            if w * h > MAX_PIXELS:
                return ""
            if im.format == "JPEG":
                im.draft("RGB", (THUMB_PX * 2, THUMB_PX * 2))
            try:
                ImageOps.exif_transpose(im, in_place=True)
            except TypeError:                     # an older Pillow without in_place
                im = ImageOps.exif_transpose(im)
            im.thumbnail((THUMB_PX, THUMB_PX))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=72)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001 — unreadable: no thumbnail, the name stands
        return ""


def _address_of(p: Path, root: Optional[Path]) -> tuple[Path, str]:
    """``artifacts://<name>`` only when the file LIVES in the desk's store —
    a project file that merely shares a store name (``Save into project…``
    makes one) is itself, ``file://``, shown from its own bytes."""
    store = _store(root)
    if store is not None:
        try:
            r = Path(p).resolve()
            r.relative_to(store.resolve())
            return r, f"artifacts://{r.name}"
        except (ValueError, OSError):
            pass
    return Path(p), f"file://{p}"


def _item(p: Path, root: Optional[Path]) -> dict[str, Any]:
    from xlii.artifacts import display_store_path

    durable, address = _address_of(p, root)
    try:
        size = durable.stat().st_size
    except OSError:
        size = 0
    b64, problem = "", ""
    if size <= 0:
        problem = "empty file"
    elif size > MAX_INLINE_BYTES:
        problem = f"too large to show inline ({size // (1024 * 1024)} MB)"
    else:
        try:
            data = durable.read_bytes()
        except OSError as e:
            data, problem = b"", f"unreadable ({type(e).__name__})"
        if data:
            from xlii.serve_face.backdrops import image_too_large

            problem = image_too_large(data)
            if not problem:
                b64 = base64.b64encode(data).decode("ascii")
    return {"name": durable.name, "path": str(durable), "address": address,
            "mime": _MIME.get(durable.suffix.lower(), "image/png"), "b64": b64,
            "bytes": size, "size": _size(size),
            "saved": display_store_path(durable, Path(root) if root else None) if root else "",
            "problem": problem, "canvas": False}


def _size(n: int) -> str:
    if n <= 0:
        return ""
    if n < 1024 * 1024:
        return f"{max(1, n // 1024)} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def preview_state(root: Optional[Path], state: Any, *, address: str = "",
                  base: Optional[Path] = None) -> dict[str, Any]:
    """The ``preview`` wire event: the picture at *address* inline, its
    company as thumbnails (a window of THUMB_WINDOW around it, MAX_SIBLINGS
    named), where they are, the index within the window and the window's
    ``offset`` in the whole list; or ``item: None`` with the problem. A
    sibling's address pages the SAME list — ``artifacts://<name>`` for the
    store, ``attachments://<place>`` for the tray, ``file://<path>`` for a
    folder — and ``item.canvas`` says whether the pad could hold it (the
    store and the tray; a folder picture is not the desk's)."""
    files, index, where, problem = resolve_preview(address, root, state, base=base)
    if problem or not files:
        return {"type": "preview", "item": None, "siblings": [], "index": 0, "offset": 0, "count": 0,
                "folder": where, "problem": problem or "nothing to preview"}
    index = max(0, min(index, len(files) - 1))
    lo = 0
    if len(files) > MAX_SIBLINGS:
        lo = max(0, min(index - MAX_SIBLINGS // 2, len(files) - MAX_SIBLINGS))
    window = files[lo: lo + MAX_SIBLINGS]
    t_lo, t_hi = max(0, index - lo - THUMB_WINDOW // 2), index - lo + THUMB_WINDOW // 2
    siblings = []
    for k, p in enumerate(window):
        if where == "made pictures":
            addr = f"artifacts://{p.name}"
        elif where == "attachments":
            addr = f"attachments://{lo + k}"
        else:
            addr = f"file://{p}"
        siblings.append({"name": p.name, "address": addr,
                         "thumb": thumb_b64(p) if t_lo <= k <= t_hi else ""})
    item = _item(files[index], root)
    item["canvas"] = where in ("made pictures", "attachments")
    return {"type": "preview", "item": item, "siblings": siblings,
            "index": index - lo, "offset": lo, "count": len(files), "folder": where, "problem": ""}
