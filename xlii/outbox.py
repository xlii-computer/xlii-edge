"""The LOCAL delivery channel — the desktop/inline mouth (tui-media-delivery P0).

Media-out shipped for the daemon (XEP-0363 → the phone renders inline); the
local surfaces were mouths that couldn't deliver — "send it as an image"
generated the file and showed it nowhere (the elephant bug). This module makes
every local surface a real mouth by the SAME seam the phone uses:

- ``grant_local_outbox`` gives the session a temp ``outbox_dir`` → the shipped
  ``apply_outbox_gate`` advertises ``send_file`` + ``generate_image`` exactly as
  it does for the daemon (phone parity through one gate, zero new plumbing).
- ``drain_outbox`` runs after each turn: images render through the same
  ``maybe_preview`` cascade ``/imagine`` uses (renderable sink in the TUI,
  chafa/sixel/path-line inline); other files print a delivery line. Drained
  files MOVE to ``delivered/`` (never unlink — textual-image widgets mount
  lazily on the main thread; a vanished path would race), so a second drain is
  a no-op and nothing leaks into the next turn.
- ``release_local_outbox`` tears the dir down at surface exit.
- ``note_source`` / ``read_record``: on a LOCAL outbox, ``send_file`` records
  where a file came from, with the size and sha256 of the bytes it queued, in
  ``.xlii-sources/`` (a folder ``grant_local_outbox`` makes — a caller-granted
  outbox never has one, so it never gets records; drains take files only, and
  a sent file never takes that name). ``move_delivered`` carries the record
  into ``delivered/``. The record names where the file lasts, for the card's
  LABEL; what Save copies is the delivered bytes. Only when those are gone may
  ``verified_source`` stand in: a regular file (no link) under a root the
  caller names, with the recorded size and hash (owner, 2026-10-12; review).

The grant is LOCAL-ONLY by marker: a caller-granted dir (``xlii ask --outbox``,
the daemon's) is never touched — the daemon drains its own outbox its own way.
Kernel-leaf: stdlib + terminal_image only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
_DELIVERED = "delivered"
RECORDS = ".xlii-sources"
RESERVED_NAMES = frozenset({RECORDS, _DELIVERED})


def free_name(folder: Path, name: str) -> Path:
    """*name* in *folder*, or ``1-name``, ``2-name``… when that is taken or
    is one of the outbox's own names (``delivered``, the records folder)."""
    dest = Path(folder) / name
    i = 1
    while dest.name in RESERVED_NAMES or os.path.lexists(dest):
        dest = Path(folder) / f"{i}-{name}"
        i += 1
    return dest


def _digest(path: Path) -> "tuple[int, str] | None":
    """``(size, sha256)`` of the regular file at *path*, opened without
    following a link; None when it is not one."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        h = hashlib.sha256()
        size = 0
        with os.fdopen(fd, "rb", closefd=False) as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
                size += len(chunk)
        return size, h.hexdigest()
    finally:
        os.close(fd)


def note_source(queued: Path, source: Path) -> None:
    """Record that *queued* (a file just copied into a LOCAL outbox) came
    from *source*, with the size and sha256 of the queued bytes. Nothing is
    written where the outbox has no records folder (a caller-granted outbox).
    Best-effort: a missing record leaves the card on the outbox path."""
    q = Path(queued)
    d = q.parent / RECORDS
    if d.is_symlink() or not d.is_dir():
        return
    got = _digest(q)
    if got is None:
        return
    try:
        rec = {"source": str(Path(source).resolve()), "size": got[0], "sha256": got[1]}
        (d / q.name).write_text(json.dumps(rec), encoding="utf-8")
    except OSError:
        pass


def read_record(outbox: "Path | str | None", path: Path) -> "dict | None":
    """The record for *path* — only when *path* sits directly in this
    *outbox* or its ``delivered/`` (never a record beside an arbitrary file);
    ``{source, size, sha256}`` or None."""
    if not outbox:
        return None
    try:
        box = Path(outbox).resolve()
        parent = Path(path).parent.resolve()
    except OSError:
        return None
    if parent not in (box, box / _DELIVERED):
        return None
    rec_file = parent / RECORDS / Path(path).name
    try:
        if rec_file.is_symlink():
            return None
        rec = json.loads(rec_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(rec, dict) or not isinstance(rec.get("source"), str)
            or not isinstance(rec.get("size"), int) or not isinstance(rec.get("sha256"), str)):
        return None
    return rec


def record_source(rec: "dict | None") -> "Path | None":
    """The file a record names, while it is still a regular file (no link)
    — for the card's label; never what is copied."""
    if not rec:
        return None
    p = Path(rec["source"])
    try:
        return p if stat.S_ISREG(os.lstat(p).st_mode) else None
    except OSError:
        return None


def verified_source(rec: "dict | None", roots: "list[Path]") -> "Path | None":
    """The recorded source standing in for gone delivered bytes: a regular
    file (no link) under one of *roots*, whose size and sha256 are still the
    ones recorded at send time; else None."""
    p = record_source(rec)
    if p is None:
        return None
    try:
        resolved = p.resolve()
    except OSError:
        return None
    inside = False
    for root in roots:
        try:
            r = Path(root).resolve()
        except OSError:
            continue
        if resolved == r or resolved.is_relative_to(r):
            inside = True
            break
    if not inside:
        return None
    got = _digest(p)
    if got is None or got != (rec["size"], rec["sha256"]):
        return None
    return p


def move_delivered(outbox: Path, src: Path) -> Path:
    """Move one queued file into ``delivered/`` (a taken name gets ``1-``,
    ``2-``… in front) and carry its record along; return the new path.
    Raises OSError like ``shutil.move``."""
    done = Path(outbox) / _DELIVERED
    done.mkdir(exist_ok=True)
    dest = free_name(done, src.name)
    rec = read_record(outbox, src)
    shutil.move(str(src), str(dest))
    if rec is not None:
        try:
            (Path(outbox) / RECORDS / src.name).unlink()
        except OSError:
            pass
        try:
            (done / RECORDS).mkdir(exist_ok=True)
            (done / RECORDS / dest.name).write_text(json.dumps(rec), encoding="utf-8")
        except OSError:
            pass
    return dest


def grant_local_outbox(session: Any) -> "Path | None":
    """Grant the session a LOCAL delivery dir; return it ONLY when this call
    did the granting (None when one already exists — a caller-granted
    ``--outbox`` dir, or an enclosing surface's grant). Callers release only
    what they granted, so `/tui` from the inline REPL can't tear down the
    inline loop's channel on exit."""
    if getattr(session, "outbox_dir", None) is not None:
        return None
    path = Path(tempfile.mkdtemp(prefix="xlii-outbox-"))
    (path / RECORDS).mkdir()                      # local only: send_file records sources here
    session.outbox_dir = path
    session._local_outbox = True
    return path


def drain_outbox(session: Any, console: Any, *, backend: str = "auto") -> int:
    """Deliver everything the turn queued: render images, announce files, move
    all of it to ``delivered/``. Locally-granted outboxes only; never raises
    (a delivery hiccup must not sink the turn's reply)."""
    if not getattr(session, "_local_outbox", False):
        return 0
    outbox = getattr(session, "outbox_dir", None)
    if outbox is None:
        return 0
    outbox = Path(outbox)
    try:
        files = sorted(p for p in outbox.iterdir() if p.is_file())
    except OSError:
        return 0
    if not files:
        return 0

    n = 0
    for src in files:
        try:
            # Move FIRST, preview the delivered/ path — it stays stable for the
            # session, so a lazily-mounted graphics widget never loses its file.
            dest = move_delivered(outbox, src)
            if dest.suffix.lower() in _IMAGE_SUFFIXES:
                from xlii.terminal_image import maybe_preview
                maybe_preview(dest, enabled=True, backend=backend,
                              console=console, force=True)
            elif console is not None:
                console.print(f"[dim]delivered: {dest.name} — {dest}[/dim]")
            n += 1
        except Exception:  # noqa: BLE001 — best-effort delivery, per file
            continue
    return n


def release_local_outbox(session: Any) -> None:
    """Tear down a locally-granted outbox at surface exit (best-effort)."""
    if not getattr(session, "_local_outbox", False):
        return
    outbox = getattr(session, "outbox_dir", None)
    session.outbox_dir = None
    session._local_outbox = False
    if outbox is not None:
        shutil.rmtree(str(outbox), ignore_errors=True)
