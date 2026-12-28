"""Collection library (proposals/collection-library.md, Phase L0): fast local
SQLite + FTS5 snapshot catalog for music and large collections.

One house-wide catalog lives on the box's own local disk at
``<config>/library/catalog.sqlite`` (WAL mode, 0600) — never on a NAS share.
Collection files are opened read-only and never modified.

Snapshot design (measured on the owner's CIFS SMB 1.0 share, 2026-12-15):
- Every folder walk calls ``entry.stat(follow_symlinks=False)`` IMMEDIATELY
  while iterating that folder's ``os.scandir`` listing (inside CIFS
  ``actimeo=1``), never in a second pass.
- Unchanged files (same ``rel_path``, ``size``, ``mtime_ns``) are skipped with
  zero file opens.
- Metadata extraction runs incrementally in resumable, budgeted batches from
  SQLite's ``extract_state = 'pending'`` queue, single-threaded by default.
- Mount-away and >50% mass-vanish guards prevent an unmounted share from wiping
  the catalog; local searches, browsing, and tidbits keep working offline.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.radio import AUDIO_SUFFIXES

LIBRARY_DIR = "library"
CATALOG_DB = "catalog.sqlite"
EXTRACT_LOCK = "extract.lock"        # beside the catalog: held by the one tag read that is running
SCAN_LOCK = "scan.lock"              # beside the catalog: held by the one background scan pass
SCAN_STATE_FILE = "scan_state.json"  # live progress of the current / last background scan pass
SCAN_ERR_FILE = "scan.err"
SCAN_SLICE_DEFAULT_S = 600.0         # 10-minute extract slices inside a work-shift pass
SCAN_SLICE_MIN_S = 1.0
SCAN_SLICE_MAX_S = 1800.0
ENRICH_LOCK = "enrich.lock"          # beside the catalog: held by the one catalog enrichment batch that is running
EXTRACT_BATCH_DEFAULT = 50
VANISH_THRESHOLD = 0.50
VANISH_MIN_ITEMS = 10
FIND_LIMIT_MAX = 200
BROWSE_LIMIT_MAX = 200
TIDBIT_TEXT_MAX = 500
TIDBIT_SOURCE_MAX = 80
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_FTS_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _storable_name(name: str) -> bool:
    """False for a name that is not valid UTF-8 (Python carries its odd bytes as
    lone surrogates): SQLite cannot store such text."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True

VALID_KINDS = frozenset({"audio", "generic"})
MEDIA_CLASSES = ("music", "comedy", "skit", "commercial", "spoken", "other")
VALID_MEDIA_CLASSES = frozenset(MEDIA_CLASSES)
TIDBIT_SCOPES = frozenset({"artist", "album", "item", "collection"})

# Top-level bucket names commonly used in music archives that are not artists
_BUCKET_DIRS = frozenset({
    "music", "audio", "songs", "tracks", "library", "albums", "artists",
    "compilations", "soundtracks", "singles", "va", "various", "various artists",
    "comedy", "audiobooks", "audio books", "commercials", "skits", "spoken",
    "misc", "other", "new", "unsorted",
})
_DISC_DIR_RE = re.compile(r"^(?:cd|disc|disk)\s*\d+$", re.IGNORECASE)
_LETTER_DIR_RE = re.compile(r"^(?:[A-Za-z0-9#]|0-9|A-Z)$")


# --------------------------------------------------------------------------- #
#  paths & database
# --------------------------------------------------------------------------- #

def library_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / LIBRARY_DIR


def catalog_path() -> Path:
    return library_dir() / CATALOG_DB


def _clean_text(raw: Any, limit: int = 240) -> str:
    s = _CONTROL_RE.sub(" ", str(raw or ""))
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: max(0, limit - 1)] + "…"


def _norm_rel(rel: str) -> str:
    parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError(f"path may not contain '..': {rel!r}")
    return "/".join(parts)


def validate_collection_name(name: str) -> str:
    clean = str(name or "").strip()
    if not NAME_RE.fullmatch(clean):
        raise ValueError("collection name must be 1–64 letters, digits, dots, dashes or underscores")
    return clean


def _schema_init(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA synchronous = NORMAL;
        PRAGMA foreign_keys = ON;
        PRAGMA busy_timeout = 10000;

        CREATE TABLE IF NOT EXISTS collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            root TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'audio',
            include_json TEXT NOT NULL DEFAULT '[]',
            exclude_json TEXT NOT NULL DEFAULT '[]',
            on_air INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'ready',
            last_snapshot_id INTEGER,
            last_snapshot_at REAL,
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            started_at REAL NOT NULL,
            finished_at REAL,
            status TEXT NOT NULL,
            dirs_seen INTEGER NOT NULL DEFAULT 0,
            files_seen INTEGER NOT NULL DEFAULT 0,
            added INTEGER NOT NULL DEFAULT 0,
            modified INTEGER NOT NULL DEFAULT 0,
            unchanged INTEGER NOT NULL DEFAULT 0,
            missing INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            rel_path TEXT NOT NULL,
            abs_path TEXT NOT NULL,
            ext TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'present',
            missing_since REAL,
            kind TEXT NOT NULL DEFAULT 'audio',
            media_class TEXT NOT NULL DEFAULT 'music',
            extract_state TEXT NOT NULL DEFAULT 'pending',
            extract_error TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            summary_text TEXT NOT NULL DEFAULT '',
            meta_json TEXT NOT NULL DEFAULT '{}',
            first_seen_at REAL NOT NULL,
            last_seen_snapshot_id INTEGER,
            UNIQUE(collection_id, rel_path)
        );

        CREATE TABLE IF NOT EXISTS audio_meta (
            item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
            artist TEXT NOT NULL DEFAULT '',
            album_artist TEXT NOT NULL DEFAULT '',
            album TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            track_no TEXT NOT NULL DEFAULT '',
            disc_no TEXT NOT NULL DEFAULT '',
            year INTEGER,
            genre TEXT NOT NULL DEFAULT '',
            duration_s REAL NOT NULL DEFAULT 0.0,
            bitrate INTEGER NOT NULL DEFAULT 0,
            mb_artist_id TEXT NOT NULL DEFAULT '',
            mb_recording_id TEXT NOT NULL DEFAULT '',
            mb_release_id TEXT NOT NULL DEFAULT '',
            path_artist_hint TEXT NOT NULL DEFAULT '',
            path_album_hint TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            last_used_at REAL,
            use_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS enrichment_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            artist_key TEXT NOT NULL,
            album_key TEXT NOT NULL,
            artist TEXT NOT NULL,
            album TEXT NOT NULL DEFAULT '',
            mb_artist_id TEXT NOT NULL DEFAULT '',
            mb_release_id TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'pending',
            artist_checked INTEGER NOT NULL DEFAULT 0,
            tidbits_written INTEGER NOT NULL DEFAULT 0,
            mb_year INTEGER,
            source TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL,
            UNIQUE(collection_id, artist_key, album_key)
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
            title,
            artist,
            album,
            genre,
            rel_path,
            media_class,
            summary_text,
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE INDEX IF NOT EXISTS idx_items_col_status_extract
            ON items(collection_id, status, extract_state);
        CREATE INDEX IF NOT EXISTS idx_items_media_class
            ON items(media_class);
        CREATE INDEX IF NOT EXISTS idx_items_abs_path
            ON items(abs_path);
        CREATE INDEX IF NOT EXISTS idx_audio_artist
            ON audio_meta(artist COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_audio_album
            ON audio_meta(album COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_audio_genre
            ON audio_meta(genre COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_audio_year
            ON audio_meta(year);
        CREATE INDEX IF NOT EXISTS idx_audio_path_artist
            ON audio_meta(path_artist_hint COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_notes_scope
            ON notes(scope, scope_key);
        CREATE INDEX IF NOT EXISTS idx_enrichment_col_state
            ON enrichment_queue(collection_id, state, id);
        """
    )
    cols = {str(r[1]) for r in con.execute("PRAGMA table_info(collections)").fetchall()}
    if "on_air" not in cols:
        con.execute("ALTER TABLE collections ADD COLUMN on_air INTEGER NOT NULL DEFAULT 0")
    eq_cols = {str(r[1]) for r in con.execute("PRAGMA table_info(enrichment_queue)").fetchall()}
    if "artist_checked" not in eq_cols:
        con.execute("ALTER TABLE enrichment_queue ADD COLUMN artist_checked INTEGER NOT NULL DEFAULT 0")


def open_catalog(*, db_path: Optional[Path] = None, readonly: bool = False) -> sqlite3.Connection:
    """Open the local catalog SQLite database. Creates the parent directory
    (0700) and file (0600) when *readonly* is False."""
    path = Path(db_path) if db_path is not None else catalog_path()
    if readonly:
        if not path.is_file():
            raise FileNotFoundError(f"catalog does not exist: {path}")
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0)
        con.row_factory = sqlite3.Row
        return con
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existed = path.exists()
    con = sqlite3.connect(str(path), timeout=10.0)
    con.row_factory = sqlite3.Row
    _schema_init(con)
    if not existed or (path.stat().st_mode & 0o777) != 0o600:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return con


# --------------------------------------------------------------------------- #
#  collections
# --------------------------------------------------------------------------- #

def add_collection(
    name: str,
    root: str | Path,
    *,
    kind: str = "audio",
    include: Optional[list[str]] = None,
    exclude: Optional[list[str]] = None,
    on_air: Optional[bool] = None,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Register or update a named collection root in the catalog.

    ``on_air`` defaults to ``False`` for new collections so a registered
    collection is never reachable by the radio station until the owner marks it
    for the air. Passing ``on_air=None`` on an existing collection preserves
    its current ``on_air`` mark.

    ``include`` and ``exclude`` are kept the same way (the owner, 2026-12-15,
    speak-easy #49: "i agree on the exclusions being upheld on multiple
    library adds"): ``None`` on an existing collection leaves what it has, a
    list replaces it, and an empty list clears it. What a collection leaves
    out stays out of its scan, and off the air, until the owner's own line
    names it."""
    cname = validate_collection_name(name)
    ckind = str(kind or "audio").strip().lower()
    if ckind not in VALID_KINDS:
        raise ValueError(f"unsupported collection kind {kind!r} (supported: {', '.join(sorted(VALID_KINDS))})")
    root_path = Path(os.path.expanduser(str(root))).resolve()
    if not root_path.is_dir():
        raise ValueError(f"collection root is not a directory: {root_path}")
    inc = None if include is None else [_norm_rel(x) for x in include if str(x or "").strip()]
    exc = None if exclude is None else [_norm_rel(x) for x in exclude if str(x or "").strip()]
    now = time.time()
    con = open_catalog(db_path=db_path)
    try:
        row = con.execute("SELECT id, on_air, include_json, exclude_json FROM collections WHERE name = ?",
                          (cname,)).fetchone()
        if row is None:
            air_val = 1 if on_air is True else 0
            con.execute(
                "INSERT INTO collections(name, root, kind, include_json, exclude_json, on_air, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'ready', ?)",
                (cname, str(root_path), ckind, json.dumps(inc or []), json.dumps(exc or []), air_val, now),
            )
        else:
            air_val = int(row["on_air"] or 0) if on_air is None else (1 if on_air else 0)
            # what the call does not name stays as the collection has it
            inc_json = str(row["include_json"] or "[]") if inc is None else json.dumps(inc)
            exc_json = str(row["exclude_json"] or "[]") if exc is None else json.dumps(exc)
            con.execute(
                "UPDATE collections SET root = ?, kind = ?, include_json = ?, exclude_json = ?, on_air = ? WHERE name = ?",
                (str(root_path), ckind, inc_json, exc_json, air_val, cname),
            )
        con.commit()
        return get_collection(cname, db_path=db_path)
    finally:
        con.close()


def get_collection(name: str, *, db_path: Optional[Path] = None) -> dict[str, Any]:
    con = open_catalog(db_path=db_path)
    try:
        row = con.execute("SELECT * FROM collections WHERE name = ?", (name,)).fetchone()
        if row is None:
            raise LookupError(f"unknown collection {name!r}")
        return _collection_dict(con, row)
    finally:
        con.close()


def list_collections(*, db_path: Optional[Path] = None) -> list[dict[str, Any]]:
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    con = open_catalog(db_path=path, readonly=True)
    try:
        rows = con.execute("SELECT * FROM collections ORDER BY name COLLATE NOCASE").fetchall()
        return [_collection_dict(con, r) for r in rows]
    finally:
        con.close()


def _collection_dict(con: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    cid = int(row["id"])
    counts = con.execute(
        "SELECT "
        "SUM(CASE WHEN status = 'present' THEN 1 ELSE 0 END) AS present_n, "
        "SUM(CASE WHEN status = 'missing' THEN 1 ELSE 0 END) AS missing_n, "
        "SUM(CASE WHEN status = 'present' AND extract_state = 'pending' THEN 1 ELSE 0 END) AS pending_n, "
        "SUM(CASE WHEN status = 'present' AND extract_state = 'error' THEN 1 ELSE 0 END) AS error_n "
        "FROM items WHERE collection_id = ?",
        (cid,),
    ).fetchone()
    return {
        "id": cid,
        "name": str(row["name"]),
        "root": str(row["root"]),
        "kind": str(row["kind"]),
        "include": json.loads(row["include_json"] or "[]"),
        "exclude": json.loads(row["exclude_json"] or "[]"),
        "on_air": bool(row["on_air"]) if "on_air" in row.keys() else False,
        "status": str(row["status"]),
        "last_snapshot_id": row["last_snapshot_id"],
        "last_snapshot_at": row["last_snapshot_at"],
        "present": int((counts["present_n"] if counts else 0) or 0),
        "missing": int((counts["missing_n"] if counts else 0) or 0),
        "pending_extract": int((counts["pending_n"] if counts else 0) or 0),
        "extract_errors": int((counts["error_n"] if counts else 0) or 0),
    }


# --------------------------------------------------------------------------- #
#  path hints & audio metadata reader (read-only)
# --------------------------------------------------------------------------- #

def infer_path_hints(rel_path: str) -> tuple[str, str, str]:
    """Infer ``(artist_hint, album_hint, title_hint)`` from a relative file path
    such as ``Music -- A-Z/W/Williams, Hank/Greatest Hits/01 Jambalaya.mp3``.
    Never touches the filesystem."""
    parts = [p for p in _norm_rel(rel_path).split("/") if p]
    if not parts:
        return "", "", ""
    filename = parts[-1]
    title_hint = _clean_text(Path(filename).stem, 160)
    dirs = parts[:-1]
    # Drop trailing disc folders (CD 1, Disc 2) so album stays the album folder
    while dirs and _DISC_DIR_RE.fullmatch(dirs[-1].strip()):
        dirs.pop()
    # Filter out leading archive/letter bucket folders
    meaningful: list[str] = []
    for d in dirs:
        low = d.strip().lower()
        if not meaningful and (
            low in _BUCKET_DIRS
            or low.startswith("music --")
            or _LETTER_DIR_RE.fullmatch(d.strip())
        ):
            continue
        meaningful.append(_clean_text(d, 120))
    if len(meaningful) >= 2:
        return meaningful[-2], meaningful[-1], title_hint
    if len(meaningful) == 1:
        return "", meaningful[0], title_hint
    return "", "", title_hint


@dataclass
class AudioTags:
    artist: str = ""
    album_artist: str = ""
    album: str = ""
    title: str = ""
    track_no: str = ""
    disc_no: str = ""
    year: Optional[int] = None
    genre: str = ""
    duration_s: float = 0.0
    bitrate: int = 0
    mb_artist_id: str = ""
    mb_recording_id: str = ""
    mb_release_id: str = ""
    reader: str = ""


def _parse_year(raw: Any) -> Optional[int]:
    m = YEAR_RE.search(str(raw or ""))
    if not m:
        return None
    y = int(m.group(1))
    return y if 1900 <= y <= 2099 else None


def _first_tag(tags: Any, *keys: str) -> str:
    if not tags:
        return ""
    for k in keys:
        val = tags.get(k)
        if val is None:
            continue
        if isinstance(val, (list, tuple)):
            for item in val:
                s = _clean_text(item, 200)
                if s:
                    return s
        else:
            s = _clean_text(val, 200)
            if s:
                return s
    return ""


def _read_audio_mutagen(path: Path) -> Optional[AudioTags]:
    try:
        import mutagen
    except ImportError:
        return None
    f = mutagen.File(str(path), easy=True)
    if f is None:
        return None
    tags = f.tags or {}
    info = getattr(f, "info", None)
    dur = float(getattr(info, "length", 0.0) or 0.0) if info is not None else 0.0
    br = int(getattr(info, "bitrate", 0) or 0) if info is not None else 0
    out = AudioTags(
        artist=_first_tag(tags, "artist"),
        album_artist=_first_tag(tags, "albumartist", "album_artist"),
        album=_first_tag(tags, "album"),
        title=_first_tag(tags, "title"),
        track_no=_first_tag(tags, "tracknumber", "track"),
        disc_no=_first_tag(tags, "discnumber", "disc"),
        year=_parse_year(_first_tag(tags, "date", "year", "originaldate")),
        genre=_first_tag(tags, "genre"),
        duration_s=round(dur, 2) if dur > 0 else 0.0,
        bitrate=br if br > 0 else 0,
        mb_artist_id=_first_tag(tags, "musicbrainz_artistid"),
        mb_recording_id=_first_tag(tags, "musicbrainz_trackid", "musicbrainz_recordingid"),
        mb_release_id=_first_tag(tags, "musicbrainz_albumid", "musicbrainz_releaseid"),
        reader="mutagen",
    )
    return out


def _read_audio_ffprobe(path: Path) -> Optional[AudioTags]:
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    cp = subprocess.run(
        [
            exe, "-v", "error",
            "-show_entries", "format=duration,bit_rate:format_tags:stream_tags",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL, check=False,
    )
    if cp.returncode != 0:
        return None
    try:
        data = json.loads(cp.stdout or "{}")
    except ValueError:
        return None
    fmt = data.get("format") if isinstance(data, dict) else {}
    if not isinstance(fmt, dict):
        fmt = {}
    merged: dict[str, str] = {}
    for src in (fmt.get("tags") or {}, *((s.get("tags") or {}) for s in (data.get("streams") or []) if isinstance(s, dict))):
        if isinstance(src, dict):
            for k, v in src.items():
                merged.setdefault(str(k).lower(), str(v))
    try:
        dur = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    try:
        br = int(float(fmt.get("bit_rate") or 0))
    except (TypeError, ValueError):
        br = 0
    return AudioTags(
        artist=_first_tag(merged, "artist"),
        album_artist=_first_tag(merged, "album_artist", "albumartist"),
        album=_first_tag(merged, "album"),
        title=_first_tag(merged, "title"),
        track_no=_first_tag(merged, "track"),
        disc_no=_first_tag(merged, "disc"),
        year=_parse_year(_first_tag(merged, "date", "year", "tyer", "tdrc")),
        genre=_first_tag(merged, "genre"),
        duration_s=round(dur, 2) if dur > 0 else 0.0,
        bitrate=br if br > 0 else 0,
        mb_artist_id=_first_tag(merged, "musicbrainz_artistid", "musicbrainz artist id"),
        mb_recording_id=_first_tag(merged, "musicbrainz_trackid", "musicbrainz_recordingid"),
        mb_release_id=_first_tag(merged, "musicbrainz_albumid", "musicbrainz release id"),
        reader="ffprobe",
    )


def tag_reader_available() -> bool:
    """Whether this box can read an audio file's tags at all: ``mutagen`` (the
    tags extra) or ``ffprobe`` on PATH."""
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return shutil.which("ffprobe") is not None
    return True


def read_audio_tags(path: Path) -> AudioTags:
    """Read audio tags read-only via optional ``mutagen``, falling back to
    ``ffprobe``. Never writes to *path*."""
    got = _read_audio_mutagen(path)
    if got is not None:
        return got
    got = _read_audio_ffprobe(path)
    if got is not None:
        return got
    return AudioTags(reader="none")


# --------------------------------------------------------------------------- #
#  FTS5 helper
# --------------------------------------------------------------------------- #

def _upsert_fts(
    con: sqlite3.Connection,
    item_id: int,
    *,
    title: str,
    artist: str,
    album: str,
    genre: str,
    rel_path: str,
    media_class: str,
    summary_text: str,
) -> None:
    con.execute("DELETE FROM items_fts WHERE rowid = ?", (item_id,))
    con.execute(
        "INSERT INTO items_fts(rowid, title, artist, album, genre, rel_path, media_class, summary_text) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, title, artist, album, genre, rel_path, media_class, summary_text),
    )


def _fts_query(raw: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(str(raw or "").casefold())
    if not tokens:
        return ""
    # Prefix-match each sanitized alphanumeric token so 'hank william' hits 'Williams, Hank'
    return " AND ".join(f'"{t}"*' for t in tokens[:12])


# --------------------------------------------------------------------------- #
#  snapshot + diff + mount-away guard
# --------------------------------------------------------------------------- #

@dataclass
class SnapshotResult:
    collection: str
    snapshot_id: int
    status: str          # done | offline | aborted_vanish | partial
    dirs_seen: int = 0
    files_seen: int = 0
    added: int = 0
    modified: int = 0
    unchanged: int = 0
    missing: int = 0
    elapsed_s: float = 0.0
    note: str = ""
    unread: int = 0      # folders or files the walk could not read (nothing under them is marked missing)


def _path_excluded(rel_posix: str, excludes: list[str]) -> bool:
    low = rel_posix.casefold()
    for exc in excludes:
        e = exc.casefold()
        if not e:
            continue
        if low == e or low.startswith(e + "/"):
            return True
    return False


def _dir_needed_for_includes(rel_posix: str, includes: list[str]) -> bool:
    if not includes:
        return True
    low = rel_posix.casefold()
    for inc in includes:
        i = inc.casefold()
        if not i:
            continue
        # Descend if this folder is inside an included prefix OR is an ancestor of one
        if low == i or low.startswith(i + "/") or i.startswith(low + "/"):
            return True
    return False


def _file_included(rel_posix: str, includes: list[str]) -> bool:
    if not includes:
        return True
    low = rel_posix.casefold()
    for inc in includes:
        i = inc.casefold()
        if low == i or low.startswith(i + "/"):
            return True
    return False


def _suffixes_for_kind(kind: str) -> Optional[frozenset[str]]:
    if kind == "audio":
        return AUDIO_SUFFIXES
    return None


def take_snapshot(
    collection_name: str,
    *,
    budget_s: float = 0.0,
    allow_prune: bool = False,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> SnapshotResult:
    """Take a point-in-time snapshot of *collection_name* and diff against the
    prior snapshot.

    In-loop stat law: calls ``entry.stat(follow_symlinks=False)`` immediately
    inside each folder's ``os.scandir`` loop (within CIFS ``actimeo=1``), never
    in a second pass. Protects against unmounted shares and >50% mass-vanish."""
    t_wall = time.time() if now is None else now
    t0 = time.monotonic()
    deadline = (t0 + float(budget_s)) if budget_s and budget_s > 0 else 0.0

    con = open_catalog(db_path=db_path)
    try:
        col = con.execute("SELECT * FROM collections WHERE name = ?", (collection_name,)).fetchone()
        if col is None:
            raise LookupError(f"unknown collection {collection_name!r}")
        cid = int(col["id"])
        root = Path(str(col["root"]))
        kind = str(col["kind"])
        includes: list[str] = json.loads(col["include_json"] or "[]")
        excludes: list[str] = json.loads(col["exclude_json"] or "[]")
        suffixes = _suffixes_for_kind(kind)

        cur = con.execute(
            "INSERT INTO snapshots(collection_id, started_at, status) VALUES (?, ?, 'running')",
            (cid, t_wall),
        )
        snap_id = int(cur.lastrowid)
        con.commit()

        existing_rows = con.execute(
            "SELECT id, rel_path, abs_path, size, mtime_ns, status, media_class FROM items WHERE collection_id = ?",
            (cid,),
        ).fetchall()
        existing = {str(r["rel_path"]): dict(r) for r in existing_rows}
        prev_present = {rp for rp, r in existing.items() if r["status"] == "present"}

        # Mount-away pre-check: unreadable root, non-dir, or empty root when items existed before
        root_ok = False
        root_empty = True
        try:
            if root.is_dir():
                with os.scandir(root) as it:
                    for _ in it:
                        root_empty = False
                        break
                root_ok = True
        except OSError:
            root_ok = False

        if not root_ok or (root_empty and len(prev_present) > 0 and not allow_prune):
            note = (
                f"mount unavailable or unreachable: {root}"
                if not root_ok
                else f"root appears empty ({root}) while {len(prev_present)} items were previously present — "
                     "marking offline (pass allow_prune=yes to force)"
            )
            con.execute(
                "UPDATE snapshots SET finished_at = ?, status = 'offline', note = ? WHERE id = ?",
                (time.time(), note, snap_id),
            )
            con.execute("UPDATE collections SET status = 'offline' WHERE id = ?", (cid,))
            con.commit()
            return SnapshotResult(
                collection=collection_name, snapshot_id=snap_id, status="offline",
                elapsed_s=round(time.monotonic() - t0, 3), note=note,
            )

        dirs_seen = 0
        files_seen = 0
        odd_names = 0
        unstorable_names = 0
        seen_files: dict[str, tuple[str, str, int, int]] = {}  # rel_path -> (abs_path, ext, size, mtime_ns)
        partial = False
        stopped = False
        # What the walk could not read: a folder whose listing failed (or broke off part way)
        # and an entry that would not answer. A share that stops answering gives an error,
        # not an empty folder; nothing at or under these is taken for gone.
        unread: set[str] = set()
        stack: list[tuple[Path, str]] = [(root, "")]

        while stack:
            if should_stop is not None and should_stop():
                partial = True
                stopped = True
                break
            if deadline and time.monotonic() >= deadline:
                partial = True
                break
            folder, rel_dir = stack.pop()
            dirs_seen += 1
            try:
                with os.scandir(folder) as it:
                    sub_dirs: list[tuple[Path, str]] = []
                    for entry in it:
                        ename = entry.name
                        if not ename or ename.startswith("."):
                            continue
                        if _CONTROL_RE.search(ename):
                            # A name with a line break (or another control character) is left out:
                            # a playlist line and a find line cannot carry it, and read back it is
                            # another path (the station took the second half for a file elsewhere).
                            odd_names += 1
                            continue
                        if not _storable_name(ename):
                            # A name that is not valid UTF-8 cannot be stored: SQLite refused its
                            # row, and with it the whole snapshot, every time (ran it: one such
                            # name and nothing of the collection was catalogued). It is left out
                            # and counted; a folder so named is left out with what it holds.
                            unstorable_names += 1
                            continue
                        rel_entry = f"{rel_dir}/{ename}" if rel_dir else ename
                        if _path_excluded(rel_entry, excludes):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if _dir_needed_for_includes(rel_entry, includes):
                                    sub_dirs.append((Path(entry.path), rel_entry))
                                continue
                            if not entry.is_file(follow_symlinks=False):
                                continue
                        except OSError:
                            unread.add(rel_entry)
                            continue
                        if not _file_included(rel_entry, includes):
                            continue
                        ext = Path(ename).suffix.lower()
                        if suffixes is not None and ext not in suffixes:
                            continue
                        # CRITICAL (xlii-desk 2026-12-15): stat inside the same scandir loop
                        # while CIFS actimeo=1 still holds the folder listing attributes (~33 us).
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            unread.add(rel_entry)
                            continue
                        files_seen += 1
                        seen_files[rel_entry] = (entry.path, ext, int(st.st_size), int(st.st_mtime_ns))
            except OSError:
                unread.add(rel_dir)
                continue
            if sub_dirs:
                sub_dirs.sort(key=lambda pair: pair[1], reverse=True)
                stack.extend(sub_dirs)

        def _not_read(rel_p: str) -> bool:
            # the path itself, or a folder above it (the root is ""), could not be read
            if "" in unread:
                return True
            cur = rel_p
            while cur:
                if cur in unread:
                    return True
                cur = cur.rpartition("/")[0]
            return False

        # Compute diff
        missing_paths = set() if partial else (prev_present - set(seen_files))
        if unread:
            missing_paths = {p for p in missing_paths if not _not_read(p)}
        if (
            not partial
            and not allow_prune
            and prev_present
            and (
                (len(seen_files) == 0 and len(prev_present) > 0)
                or (len(prev_present) >= VANISH_MIN_ITEMS and len(missing_paths) / len(prev_present) > VANISH_THRESHOLD)
            )
        ):
            pct = round(100.0 * len(missing_paths) / len(prev_present), 1)
            note = (
                f"mass-vanish guard triggered: {len(missing_paths)}/{len(prev_present)} ({pct}%) "
                "previously present items disappeared — collection marked offline and nothing pruned "
                "(pass allow_prune=yes if this deletion was intentional)"
            )
            con.execute(
                "UPDATE snapshots SET finished_at = ?, status = 'aborted_vanish', dirs_seen = ?, "
                "files_seen = ?, note = ? WHERE id = ?",
                (time.time(), dirs_seen, files_seen, note, snap_id),
            )
            con.execute("UPDATE collections SET status = 'offline' WHERE id = ?", (cid,))
            con.commit()
            return SnapshotResult(
                collection=collection_name, snapshot_id=snap_id, status="aborted_vanish",
                dirs_seen=dirs_seen, files_seen=files_seen,
                elapsed_s=round(time.monotonic() - t0, 3), note=note,
            )

        added = modified = unchanged = 0
        for rel_p, (abs_p, ext, size, mtime_ns) in seen_files.items():
            prev = existing.get(rel_p)
            if prev is not None and int(prev["size"]) == size and int(prev["mtime_ns"]) == mtime_ns:
                unchanged += 1
                if prev["status"] == "present" and str(prev["abs_path"]) == abs_p:
                    con.execute(
                        "UPDATE items SET last_seen_snapshot_id = ? WHERE id = ?",
                        (snap_id, int(prev["id"])),
                    )
                else:
                    # Back after being away, and the same file by size and time: present again as
                    # it was. Its tags, class and index row are kept and nothing is opened. Put on
                    # the queue instead, every track a dropped share took with it was read twice.
                    # The same statement serves a collection whose root has moved (a share mounted
                    # somewhere else and registered again there): the same file, answered with the
                    # path it has now and not the one it was first seen at.
                    con.execute(
                        "UPDATE items SET status = 'present', missing_since = NULL, abs_path = ?, "
                        "last_seen_snapshot_id = ? WHERE id = ?",
                        (abs_p, snap_id, int(prev["id"])),
                    )
                continue
            art_hint, alb_hint, title_hint = infer_path_hints(rel_p)
            summary = " ".join(x for x in (art_hint, alb_hint, title_hint) if x)
            if prev is None:
                added += 1
                cur_i = con.execute(
                    "INSERT INTO items(collection_id, rel_path, abs_path, ext, size, mtime_ns, status, "
                    "kind, media_class, extract_state, title, summary_text, first_seen_at, last_seen_snapshot_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'present', ?, 'music', 'pending', ?, ?, ?, ?)",
                    (cid, rel_p, abs_p, ext, size, mtime_ns, kind, title_hint, summary, t_wall, snap_id),
                )
                iid = int(cur_i.lastrowid)
                if kind == "audio":
                    con.execute(
                        "INSERT OR REPLACE INTO audio_meta(item_id, path_artist_hint, path_album_hint) "
                        "VALUES (?, ?, ?)",
                        (iid, art_hint, alb_hint),
                    )
                _upsert_fts(
                    con, iid, title=title_hint, artist=art_hint, album=alb_hint,
                    genre="", rel_path=rel_p, media_class="music", summary_text=summary,
                )
            else:
                modified += 1
                iid = int(prev["id"])
                mclass = str(prev["media_class"] or "music")
                con.execute(
                    "UPDATE items SET abs_path = ?, ext = ?, size = ?, mtime_ns = ?, status = 'present', "
                    "missing_since = NULL, extract_state = 'pending', extract_error = '', "
                    "last_seen_snapshot_id = ? WHERE id = ?",
                    (abs_p, ext, size, mtime_ns, snap_id, iid),
                )
                if kind == "audio":
                    con.execute(
                        "INSERT INTO audio_meta(item_id, path_artist_hint, path_album_hint) VALUES (?, ?, ?) "
                        "ON CONFLICT(item_id) DO UPDATE SET path_artist_hint = excluded.path_artist_hint, "
                        "path_album_hint = excluded.path_album_hint",
                        (iid, art_hint, alb_hint),
                    )
                _upsert_fts(
                    con, iid, title=title_hint, artist=art_hint, album=alb_hint,
                    genre="", rel_path=rel_p, media_class=mclass, summary_text=summary,
                )

        missing_n = 0
        for rel_p in missing_paths:
            iid = int(existing[rel_p]["id"])
            con.execute(
                "UPDATE items SET status = 'missing', missing_since = COALESCE(missing_since, ?) WHERE id = ?",
                (t_wall, iid),
            )
            missing_n += 1

        final_status = "partial" if partial else "done"
        # not "re-run snapshot to finish": the walk is not resumable, each run starts at the root,
        # so a run with the same budget stops at the same place
        if stopped:
            note = "stopped on request during walk — nothing marked missing"
        elif partial:
            note = (
                "budget reached during walk — nothing marked missing; the walk starts again from the root "
                "each run, so it needs a longer budget, or none, to finish"
            )
        else:
            note = ""
        if unread:
            note = (f"{note} · " if note else "") + (
                f"{len(unread)} folder(s) or file(s) could not be read — nothing under them was marked missing"
            )
        if odd_names:
            note = (f"{note} · " if note else "") + (
                f"{odd_names} name(s) with a line break or control character left out"
            )
        if unstorable_names:
            note = (f"{note} · " if note else "") + (
                f"{unstorable_names} name(s) that are not valid UTF-8 left out, with what a folder so named holds"
            )
        con.execute(
            "UPDATE snapshots SET finished_at = ?, status = ?, dirs_seen = ?, files_seen = ?, "
            "added = ?, modified = ?, unchanged = ?, missing = ?, note = ? WHERE id = ?",
            (time.time(), final_status, dirs_seen, files_seen, added, modified, unchanged, missing_n, note, snap_id),
        )
        con.execute(
            "UPDATE collections SET status = 'ready', last_snapshot_id = ?, last_snapshot_at = ? WHERE id = ?",
            (snap_id, t_wall, cid),
        )
        con.commit()
        return SnapshotResult(
            collection=collection_name, snapshot_id=snap_id, status=final_status,
            dirs_seen=dirs_seen, files_seen=files_seen,
            added=added, modified=modified, unchanged=unchanged, missing=missing_n,
            elapsed_s=round(time.monotonic() - t0, 3), note=note, unread=len(unread),
        )
    finally:
        con.close()


# --------------------------------------------------------------------------- #
#  resumable, budgeted metadata extraction
# --------------------------------------------------------------------------- #

@dataclass
class ExtractResult:
    collection: str
    processed: int = 0
    errors: int = 0
    remaining: int = 0
    stopped_by: str = "complete"     # complete | budget | limit | offline | no_reader | busy
    elapsed_s: float = 0.0
    unreachable: int = 0             # files that were not there to read: left pending, not closed


def _take_lock_file(lock_path: Path) -> Optional[int]:
    """Acquire a non-blocking exclusive kernel flock on *lock_path*. Returns
    the open fd on success, ``None`` when another process holds it, or ``-1``
    when ``fcntl`` is unavailable."""
    try:
        import fcntl
    except ImportError:
        return -1
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _lock_busy(lock_path: Path) -> bool:
    """True when another process currently holds *lock_path*'s flock."""
    if not lock_path.exists():
        return False
    fd = _take_lock_file(lock_path)
    if fd is None:
        return True
    if fd >= 0:
        os.close(fd)
    return False


def _take_extract_lock(db_file: Path) -> Optional[int]:
    """The one tag read at a time: a lock on a file beside the catalog, held for
    as long as the run lasts and freed by the kernel when its process ends.
    ``None`` when another run holds it; ``-1`` where there is no flock (no
    guard, as before)."""
    return _take_lock_file(db_file.parent / EXTRACT_LOCK)


def _is_there(path: Path) -> bool:
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def _root_away(root: Path) -> bool:
    """The snapshot's own test of a share that has left: no folder there, one
    that will not list, or an empty one."""
    try:
        if not root.is_dir():
            return True
        with os.scandir(root) as it:
            for _ in it:
                return False
        return True
    except OSError:
        return True


def _write_extracted(
    con: sqlite3.Connection,
    iid: int,
    path: Path,
    rel_p: str,
    mclass: str,
    art_hint: str,
    alb_hint: str,
    tags: AudioTags,
) -> None:
    """One read file's tags into the catalog and its row in the search index
    (the caller commits)."""
    eff_artist = tags.artist or tags.album_artist or art_hint
    eff_album = tags.album or alb_hint
    eff_title = tags.title or _clean_text(path.stem, 160)
    con.execute(
        "INSERT INTO audio_meta(item_id, artist, album_artist, album, title, track_no, disc_no, "
        "year, genre, duration_s, bitrate, mb_artist_id, mb_recording_id, mb_release_id, "
        "path_artist_hint, path_album_hint) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "artist=excluded.artist, album_artist=excluded.album_artist, album=excluded.album, "
        "title=excluded.title, track_no=excluded.track_no, disc_no=excluded.disc_no, "
        "year=excluded.year, genre=excluded.genre, duration_s=excluded.duration_s, "
        "bitrate=excluded.bitrate, mb_artist_id=excluded.mb_artist_id, "
        "mb_recording_id=excluded.mb_recording_id, mb_release_id=excluded.mb_release_id",
        (
            iid, tags.artist, tags.album_artist, tags.album, tags.title,
            tags.track_no, tags.disc_no, tags.year, tags.genre,
            tags.duration_s, tags.bitrate,
            tags.mb_artist_id, tags.mb_recording_id, tags.mb_release_id,
            art_hint, alb_hint,
        ),
    )
    summary = " ".join(x for x in (eff_artist, eff_album, eff_title, tags.genre, str(tags.year or "")) if x)
    con.execute(
        "UPDATE items SET title = ?, summary_text = ?, extract_state = 'done', extract_error = '' "
        "WHERE id = ?",
        (eff_title, summary, iid),
    )
    _upsert_fts(
        con, iid, title=eff_title, artist=eff_artist, album=eff_album,
        genre=tags.genre, rel_path=rel_p, media_class=mclass, summary_text=summary,
    )


def extract_pending(
    collection_name: str = "",
    *,
    budget_s: float = 0.0,
    limit: int = 0,
    batch_size: int = EXTRACT_BATCH_DEFAULT,
    db_path: Optional[Path] = None,
    reader: Optional[Callable[[Path], AudioTags]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> ExtractResult:
    """Incrementally extract metadata for ``extract_state = 'pending'`` items.

    Single-threaded, committed every *batch_size* items, stopping cleanly when
    *budget_s* or *limit* is reached so large first scans resume across runs.

    The files of a batch are read first and written after, in one short
    transaction: the catalog's write lock is never held while a file on the
    share is being read."""
    t0 = time.monotonic()
    deadline = (t0 + float(budget_s)) if budget_s and budget_s > 0 else 0.0
    read_fn = reader or read_audio_tags
    batch_n = max(1, int(batch_size or EXTRACT_BATCH_DEFAULT))
    # No mutagen and no ffprobe: nothing on this box can read a tag. An audio file is then
    # left on the queue. Closed as read, the card said "N tagged" of files nobody had opened,
    # no later run read them when a reader came, and audit-tags proposed folder names as
    # tags for every one of them, tagged or not.
    no_reader = reader is None and not tag_reader_available()

    con = open_catalog(db_path=db_path)
    lock_fd: Optional[int] = -1
    # What the batch has read and not yet written: (row, tags or None for a kind with no
    # reader, error text). Written as each file was read, the first write of a batch opened a
    # transaction that stayed open across the rest of the batch's reads, and any other writer
    # (a tidbit, a class, a second scan) was refused "database is locked" after its 10 s wait
    # (ran it: a batch of 50 reads at 0.24 s each, the owner's share's measured pace).
    read: list[tuple[sqlite3.Row, Optional[AudioTags], str]] = []

    def _write_batch() -> int:
        """Write what the batch read, in one transaction. Returns how many answers the
        catalog could not store: each is closed as that file's own error, as a file that
        will not read is, and the rest go on. A failure of the database itself (locked,
        disk) is no file's fault and is raised."""
        unstored = 0
        for row, tags, err in read:
            iid = int(row["id"])
            if not err and tags is not None:
                try:
                    _write_extracted(
                        con, iid, Path(str(row["abs_path"])), str(row["rel_path"]),
                        str(row["media_class"] or "music"),
                        str(row["path_artist_hint"] or ""), str(row["path_album_hint"] or ""), tags,
                    )
                    continue
                except sqlite3.OperationalError:
                    raise
                except Exception as e:  # noqa: BLE001 — one file's odd answer never aborts a scan
                    err = _clean_text(f"{type(e).__name__}: {e}", 200)
                    unstored += 1
            if err:
                con.execute(
                    "UPDATE items SET extract_state = 'error', extract_error = ? WHERE id = ?",
                    (err.encode("utf-8", "replace").decode("utf-8"), iid),
                )
            else:
                con.execute("UPDATE items SET extract_state = 'done', extract_error = '' WHERE id = ?", (iid,))
        con.commit()
        read.clear()
        return unstored

    try:
        cid: Optional[int] = None
        if collection_name:
            col = con.execute("SELECT id FROM collections WHERE name = ?", (collection_name,)).fetchone()
            if col is None:
                raise LookupError(f"unknown collection {collection_name!r}")
            cid = int(col["id"])

        processed = 0
        errors = 0
        unreachable = 0
        stopped_by = "complete"

        where = "i.status = 'present' AND i.extract_state = 'pending'"
        params: list[Any] = []
        if cid is not None:
            where += " AND i.collection_id = ?"
            params.append(cid)

        # One tag read at a time. A second run started while one is going takes the same
        # queue in the same order, and the share is asked for every file twice (ran it: 120
        # files opened 220 times), beside a live station the plan reads one file at a time for.
        lock_fd = _take_extract_lock(Path(db_path) if db_path is not None else catalog_path())
        if lock_fd is None:
            waiting = con.execute(f"SELECT COUNT(*) FROM items i WHERE {where}", params).fetchone()[0]
            return ExtractResult(
                collection=collection_name or "(all)", remaining=int(waiting), stopped_by="busy",
                elapsed_s=round(time.monotonic() - t0, 3),
            )

        rows = con.execute(
            f"SELECT i.id, i.abs_path, i.rel_path, i.kind, i.media_class, c.root AS root, "
            f"COALESCE(a.path_artist_hint, '') AS path_artist_hint, "
            f"COALESCE(a.path_album_hint, '') AS path_album_hint "
            f"FROM items i JOIN collections c ON c.id = i.collection_id "
            f"LEFT JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE {where} ORDER BY i.collection_id, i.rel_path",
            params,
        ).fetchall()

        total_pending = len(rows)
        if no_reader:
            rows = [r for r in rows if str(r["kind"]) != "audio"]
        for r in rows:
            if should_stop is not None and should_stop():
                stopped_by = "stopped"
                break
            if limit > 0 and processed >= limit:
                stopped_by = "limit"
                break
            # a file that was not there to read was tried too: the budget ends the run all the
            # same, or a stretch of such files would be gone through to its end past any budget
            if deadline and (processed or unreachable) and time.monotonic() >= deadline:
                stopped_by = "budget"
                break
            tags: Optional[AudioTags] = None
            err = ""
            if str(r["kind"]) == "audio":
                path = Path(str(r["abs_path"]))
                try:
                    tags = read_fn(path)
                except Exception as e:  # noqa: BLE001 — one corrupt file never aborts a scan
                    err = _clean_text(f"{type(e).__name__}: {e}", 200)
                if (err or getattr(tags, "reader", "") == "none") and not _is_there(path):
                    # The file was not there to read, which says nothing about its tags: it is
                    # not a corrupt file and not an untagged one, and it is not closed as either.
                    # Closed, a share that left in mid-read turned the rest of the queue into
                    # errors (or into "done" with no tags) at the speed of a failing open, and
                    # nothing read them again. The snapshot decides whether a file is missing.
                    if _root_away(Path(str(r["root"]))):
                        stopped_by = "offline"
                        break
                    unreachable += 1
                    continue
                if err:
                    errors += 1
            read.append((r, tags, err))
            processed += 1
            if len(read) >= batch_n:
                errors += _write_batch()
        errors += _write_batch()

        remaining = max(0, total_pending - processed)
        if no_reader and remaining and stopped_by == "complete":
            stopped_by = "no_reader"
        return ExtractResult(
            collection=collection_name or "(all)",
            processed=processed, errors=errors, remaining=remaining,
            stopped_by=stopped_by, elapsed_s=round(time.monotonic() - t0, 3),
            unreachable=unreachable,
        )
    finally:
        try:
            if read:
                # stopped part way (Ctrl-C, or a write that failed): what was read is kept if it
                # can be; what cannot be written stays pending for the next run
                try:
                    _write_batch()
                except Exception:  # noqa: BLE001 — already stopping; the first failure is the one raised
                    pass
        finally:
            # whatever happened above, the catalog and the lock are let go
            con.close()
            if lock_fd is not None and lock_fd >= 0:
                os.close(lock_fd)


# --------------------------------------------------------------------------- #
#  queries: find, browse, tag_class, playlist, tidbits, audit-tags
# --------------------------------------------------------------------------- #

def find_items(
    *,
    query: str = "",
    artist: str = "",
    album: str = "",
    genre: str = "",
    year: Optional[int] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    kind: str = "",
    media_class: str = "",
    collection: str = "",
    max_duration_s: Optional[float] = None,
    min_duration_s: Optional[float] = None,
    include_missing: bool = False,
    on_air_only: bool = False,
    limit: int = 40,
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Fast local SQLite + FTS5 search across the catalog. Zero share I/O."""
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    lim = max(1, min(FIND_LIMIT_MAX, int(limit or 40)))
    con = open_catalog(db_path=path, readonly=True)
    try:
        col_cols = {str(r[1]) for r in con.execute("PRAGMA table_info(collections)").fetchall()}
        has_on_air_col = "on_air" in col_cols
        joins = [
            "FROM items i",
            "JOIN collections c ON c.id = i.collection_id",
            "LEFT JOIN audio_meta a ON a.item_id = i.id",
        ]
        wheres: list[str] = []
        params: list[Any] = []
        order = "ORDER BY COALESCE(NULLIF(a.artist, ''), a.path_artist_hint) COLLATE NOCASE, i.rel_path"

        fts = _fts_query(query)
        if not fts and str(query or "").strip():
            # Words were asked for and none can be searched (punctuation only): that is nothing
            # found. Read as "no words", it answered with the first rows of the whole catalog,
            # and the radio's find handed those to the request line as hits.
            return []
        if fts:
            joins.append("JOIN items_fts ON items_fts.rowid = i.id")
            wheres.append("items_fts MATCH ?")
            params.append(fts)
            order = "ORDER BY bm25(items_fts), i.rel_path"

        if not include_missing:
            wheres.append("i.status = 'present'")
        if on_air_only:
            if not has_on_air_col:
                return []
            wheres.append("c.on_air = 1")
        if collection:
            wheres.append("c.name = ?")
            params.append(collection)
        if kind:
            wheres.append("i.kind = ?")
            params.append(kind.lower())
        if media_class:
            wheres.append("i.media_class = ?")
            params.append(media_class.lower())
        if artist:
            pat = f"%{artist.strip()}%"
            wheres.append("(a.artist LIKE ? COLLATE NOCASE OR a.album_artist LIKE ? COLLATE NOCASE OR a.path_artist_hint LIKE ? COLLATE NOCASE)")
            params.extend([pat, pat, pat])
        if album:
            pat = f"%{album.strip()}%"
            wheres.append("(a.album LIKE ? COLLATE NOCASE OR a.path_album_hint LIKE ? COLLATE NOCASE)")
            params.extend([pat, pat])
        if genre:
            wheres.append("a.genre LIKE ? COLLATE NOCASE")
            params.append(f"%{genre.strip()}%")
        if year is not None:
            wheres.append("a.year = ?")
            params.append(int(year))
        if year_min is not None:
            wheres.append("a.year >= ?")
            params.append(int(year_min))
        if year_max is not None:
            wheres.append("a.year <= ?")
            params.append(int(year_max))
        if max_duration_s is not None:
            wheres.append("a.duration_s > 0 AND a.duration_s <= ?")
            params.append(float(max_duration_s))
        if min_duration_s is not None:
            wheres.append("a.duration_s >= ?")
            params.append(float(min_duration_s))

        where_sql = ("WHERE " + " AND ".join(wheres)) if wheres else ""
        on_air_expr = "c.on_air AS collection_on_air" if has_on_air_col else "0 AS collection_on_air"
        sql = (
            f"SELECT i.id, c.name AS collection, c.status AS collection_status, {on_air_expr}, "
            "i.rel_path, i.abs_path, "
            "i.ext, i.size, i.status, i.kind, i.media_class, i.extract_state, i.title AS item_title, "
            "a.artist, a.album_artist, a.album, a.title AS tag_title, a.year, a.genre, a.duration_s, "
            "a.path_artist_hint, a.path_album_hint "
            f"{' '.join(joins)} {where_sql} {order} LIMIT ?"
        )
        params.append(lim)
        rows = con.execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            eff_artist = str(r["artist"] or r["album_artist"] or r["path_artist_hint"] or "")
            eff_album = str(r["album"] or r["path_album_hint"] or "")
            eff_title = str(r["tag_title"] or r["item_title"] or Path(str(r["rel_path"])).stem)
            out.append({
                "id": int(r["id"]),
                "collection": str(r["collection"]),
                "collection_status": str(r["collection_status"]),
                "on_air": bool(r["collection_on_air"]),
                "rel_path": str(r["rel_path"]),
                "abs_path": str(r["abs_path"]),
                "ext": str(r["ext"]),
                "size": int(r["size"]),
                "status": str(r["status"]),
                "kind": str(r["kind"]),
                "media_class": str(r["media_class"]),
                "extract_state": str(r["extract_state"]),
                "artist": eff_artist,
                "album": eff_album,
                "title": eff_title,
                "year": r["year"],
                "genre": str(r["genre"] or ""),
                "duration_s": float(r["duration_s"] or 0.0),
            })
        return out
    finally:
        con.close()


def browse(
    what: str,
    *,
    collection: str = "",
    media_class: str = "",
    limit: int = 50,
    db_path: Optional[Path] = None,
) -> list[tuple[str, int]]:
    """Exact catalog counts by ``artists``, ``albums``, ``genres``, ``years``,
    ``media_classes``, or ``missing_tags``."""
    kind_key = str(what or "").strip().lower()
    valid = {"artists", "albums", "genres", "years", "media_classes", "missing_tags"}
    if kind_key not in valid:
        raise ValueError(f"browse expects one of: {', '.join(sorted(valid))}")
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    lim = max(1, min(BROWSE_LIMIT_MAX, int(limit or 50)))
    con = open_catalog(db_path=path, readonly=True)
    try:
        wheres = ["i.status = 'present'"]
        params: list[Any] = []
        if collection:
            wheres.append("c.name = ?")
            params.append(collection)
        if media_class:
            wheres.append("i.media_class = ?")
            params.append(media_class.lower())
        w = " AND ".join(wheres)
        if kind_key == "missing_tags":
            row = con.execute(
                f"SELECT "
                f"SUM(CASE WHEN COALESCE(a.artist, '') = '' THEN 1 ELSE 0 END) AS no_artist, "
                f"SUM(CASE WHEN COALESCE(a.album, '') = '' THEN 1 ELSE 0 END) AS no_album, "
                f"SUM(CASE WHEN COALESCE(a.title, '') = '' THEN 1 ELSE 0 END) AS no_title, "
                f"SUM(CASE WHEN COALESCE(a.genre, '') = '' THEN 1 ELSE 0 END) AS no_genre, "
                f"SUM(CASE WHEN a.year IS NULL THEN 1 ELSE 0 END) AS no_year, "
                f"SUM(CASE WHEN i.extract_state = 'pending' THEN 1 ELSE 0 END) AS pending "
                f"FROM items i JOIN collections c ON c.id = i.collection_id "
                f"LEFT JOIN audio_meta a ON a.item_id = i.id WHERE {w}",
                params,
            ).fetchone()
            if row is None:
                return []
            return [
                ("missing_artist", int(row["no_artist"] or 0)),
                ("missing_album", int(row["no_album"] or 0)),
                ("missing_title", int(row["no_title"] or 0)),
                ("missing_genre", int(row["no_genre"] or 0)),
                ("missing_year", int(row["no_year"] or 0)),
                ("pending_extract", int(row["pending"] or 0)),
            ]
        expr = {
            "artists": "COALESCE(NULLIF(a.artist, ''), NULLIF(a.album_artist, ''), a.path_artist_hint)",
            "albums": "COALESCE(NULLIF(a.album, ''), a.path_album_hint)",
            "genres": "a.genre",
            "years": "CAST(a.year AS TEXT)",
            "media_classes": "i.media_class",
        }[kind_key]
        sql = (
            f"SELECT {expr} AS k, COUNT(*) AS n "
            f"FROM items i JOIN collections c ON c.id = i.collection_id "
            f"LEFT JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE {w} AND {expr} IS NOT NULL AND {expr} != '' "
            f"GROUP BY k COLLATE NOCASE ORDER BY n DESC, k COLLATE NOCASE LIMIT ?"
        )
        params.append(lim)
        return [(str(r["k"]), int(r["n"])) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def tag_class(
    collection_name: str,
    *,
    media_class: str,
    path_prefix: str = "",
    db_path: Optional[Path] = None,
) -> int:
    """Set ``media_class`` on matching catalog items (catalog-only, never
    touches collection files). Returns count updated."""
    mc = str(media_class or "").strip().lower()
    if mc not in VALID_MEDIA_CLASSES:
        raise ValueError(f"media_class must be one of: {', '.join(MEDIA_CLASSES)}")
    pref = _norm_rel(path_prefix) if path_prefix else ""
    con = open_catalog(db_path=db_path)
    try:
        col = con.execute("SELECT id FROM collections WHERE name = ?", (collection_name,)).fetchone()
        if col is None:
            raise LookupError(f"unknown collection {collection_name!r}")
        cid = int(col["id"])
        wheres = ["i.collection_id = ?"]
        params: list[Any] = [cid]
        if pref:
            # the prefix is a folder's name, taken literally: unescaped, its "_" and "%" were
            # LIKE's wildcards and the class went onto the folders beside it as well
            literal = pref.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            wheres.append("(i.rel_path = ? COLLATE NOCASE OR i.rel_path LIKE ? ESCAPE '\\')")
            params.extend([pref, literal + "/%"])
        rows = con.execute(
            f"SELECT i.id, i.title, i.rel_path, i.summary_text, "
            f"COALESCE(NULLIF(a.artist, ''), a.path_artist_hint, '') AS artist, "
            f"COALESCE(NULLIF(a.album, ''), a.path_album_hint, '') AS album, "
            f"COALESCE(a.genre, '') AS genre "
            f"FROM items i LEFT JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE {' AND '.join(wheres)}",
            params,
        ).fetchall()
        for r in rows:
            iid = int(r["id"])
            con.execute("UPDATE items SET media_class = ? WHERE id = ?", (mc, iid))
            _upsert_fts(
                con, iid, title=str(r["title"]), artist=str(r["artist"]), album=str(r["album"]),
                genre=str(r["genre"]), rel_path=str(r["rel_path"]), media_class=mc,
                summary_text=str(r["summary_text"]),
            )
        con.commit()
        return len(rows)
    finally:
        con.close()


def export_playlist(
    items: list[dict[str, Any]],
    dest: Path,
    *,
    header: str = "",
) -> Path:
    """Write *items* as an ``#EXTM3U`` playlist to *dest* atomically. Refuses
    symlinks."""
    from xlii.atomicio import write_text_atomic

    if dest.is_symlink():
        raise ValueError(f"refusing to overwrite symlink: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = ["#EXTM3U"]
    if header:
        lines.append(f"# {header.splitlines()[0]}")
    for it in items:
        dur = int(round(float(it.get("duration_s") or 0)))
        artist = str(it.get("artist") or "").strip()
        title = str(it.get("title") or "").strip()
        label = f"{artist} - {title}" if artist and title else (title or Path(str(it["abs_path"])).stem)
        lines.append(f"#EXTINF:{dur},{_clean_text(label, 200)}")
        lines.append(str(it["abs_path"]))
    write_text_atomic(dest, "\n".join(lines) + "\n")
    return dest


# --------------------------------------------------------------------------- #
#  tidbits / knowledge notes
# --------------------------------------------------------------------------- #

def add_tidbit(
    scope: str,
    scope_key: str,
    text: str,
    *,
    label: str = "",
    source: str = "",
    deduplicate: bool = False,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    sc = str(scope or "").strip().lower()
    if sc not in TIDBIT_SCOPES:
        raise ValueError(f"scope must be one of: {', '.join(sorted(TIDBIT_SCOPES))}")
    raw_key = _clean_text(scope_key, 160)
    if not raw_key:
        raise ValueError("scope_key is required")
    body = _clean_text(text, TIDBIT_TEXT_MAX)
    if not body:
        raise ValueError("tidbit text is required")
    src = _clean_text(source, TIDBIT_SOURCE_MAX)
    lbl = _clean_text(label or raw_key, 160)
    norm_key = raw_key.casefold()
    ts = time.time() if now is None else now
    con = open_catalog(db_path=db_path)
    try:
        if deduplicate:
            existing = con.execute(
                "SELECT * FROM notes WHERE scope = ? AND scope_key = ? AND lower(text) = lower(?) LIMIT 1",
                (sc, norm_key, body),
            ).fetchone()
            if existing is not None:
                row = dict(existing)
                row["deduplicated"] = True
                return row
        cur = con.execute(
            "INSERT INTO notes(scope, scope_key, label, text, source, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (sc, norm_key, lbl, body, src, ts),
        )
        con.commit()
        return {
            "id": int(cur.lastrowid), "scope": sc, "scope_key": norm_key,
            "label": lbl, "text": body, "source": src, "created_at": ts,
            "last_used_at": None, "use_count": 0,
        }
    finally:
        con.close()


def album_tidbit_key(artist: str, album: str) -> str:
    """The key an album tidbit found by enrichment is filed under: the artist
    and the album together. A title alone names many records ("Greatest
    Hits"), and a fact about one artist's record must never be handed to a
    break about another's."""
    return f"{_clean_text(artist, 160)} — {_clean_text(album, 160)}"


def mark_tidbits_used(
    tidbit_ids: list[int] | tuple[int, ...],
    *,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> int:
    """Stamp ``last_used_at`` and bump ``use_count`` for *tidbit_ids* (anti-repetition)."""
    ids = [int(i) for i in tidbit_ids if int(i) > 0]
    if not ids:
        return 0
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return 0
    ts = time.time() if now is None else float(now)
    con = open_catalog(db_path=path)
    try:
        updated = 0
        for tid in ids:
            cur = con.execute(
                "UPDATE notes SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                (ts, tid),
            )
            updated += int(cur.rowcount or 0)
        con.commit()
        return updated
    finally:
        con.close()


def artists_for_paths(
    paths: list[str] | tuple[str, ...],
    *,
    db_path: Optional[Path] = None,
) -> list[str]:
    """Look up, for absolute file paths, both the track artist and the album
    artist (local SQLite only) so compilation tracks also find tidbits filed
    under their ``album_artist``."""
    clean = [str(p or "").strip() for p in paths if str(p or "").strip()]
    if not clean:
        return []
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    try:
        con = open_catalog(db_path=path, readonly=True)
    except sqlite3.Error:
        return []
    try:
        ph = ",".join("?" for _ in clean)
        rows = con.execute(
            f"SELECT a.artist, a.album_artist, a.path_artist_hint "
            f"FROM items i JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE i.abs_path IN ({ph})",
            clean,
        ).fetchall()
        names: list[str] = []
        for r in rows:
            for col in ("artist", "album_artist", "path_artist_hint"):
                val = _clean_text(r[col], 160)
                if val:
                    names.append(val)
        return list(dict.fromkeys(names))
    except sqlite3.Error:
        return []
    finally:
        con.close()


def albums_for_paths(
    paths: list[str] | tuple[str, ...],
    *,
    db_path: Optional[Path] = None,
) -> list[str]:
    """Look up, for absolute file paths, the keys their album tidbits are filed
    under (local SQLite only): the album's name, which is how a tidbit the owner
    types is keyed, and the artist and album together (:func:`album_tidbit_key`),
    which is how enrichment files what it finds."""
    clean = [str(p or "").strip() for p in paths if str(p or "").strip()]
    if not clean:
        return []
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    try:
        con = open_catalog(db_path=path, readonly=True)
    except sqlite3.Error:
        return []
    try:
        ph = ",".join("?" for _ in clean)
        rows = con.execute(
            f"SELECT COALESCE(NULLIF(a.album, ''), a.path_album_hint, '') AS alb, "
            # the artist as the enrichment queue reads it (sync_enrichment_queue), so the keys agree
            f"COALESCE(NULLIF(a.album_artist, ''), NULLIF(a.artist, ''), a.path_artist_hint, '') AS art "
            f"FROM items i JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE i.abs_path IN ({ph})",
            clean,
        ).fetchall()
        keys: list[str] = []
        for r in rows:
            alb = _clean_text(r["alb"], 160)
            if not alb:
                continue
            keys.append(alb)
            art = _clean_text(r["art"], 160)
            if art:
                keys.append(album_tidbit_key(art, alb))
        return list(dict.fromkeys(keys))
    except sqlite3.Error:
        return []
    finally:
        con.close()


def get_tidbits_for_cue(
    *,
    artists: list[str] | tuple[str, ...] = (),
    albums: list[str] | tuple[str, ...] = (),
    limit: int = 2,
    mark_used: bool = False,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> list[dict[str, Any]]:
    """Read least-recently-used tidbits matching any of *artists* or *albums*
    from the local catalog, taking at most ONE tidbit per ``(scope, scope_key)``
    so multiple tidbits for the same artist rotate across separate breaks.
    Returns ``[]`` softly if no catalog exists."""
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    art_keys = list(dict.fromkeys(_clean_text(a, 160).casefold() for a in artists if _clean_text(a, 160)))
    alb_keys = list(dict.fromkeys(_clean_text(a, 160).casefold() for a in albums if _clean_text(a, 160)))
    if not art_keys and not alb_keys:
        return []
    lim = max(1, min(10, int(limit or 2)))
    try:
        con = open_catalog(db_path=path, readonly=not mark_used)
    except sqlite3.Error:
        return []
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if art_keys:
            ph = ",".join("?" for _ in art_keys)
            clauses.append(f"(scope = 'artist' AND scope_key IN ({ph}))")
            params.extend(art_keys)
        if alb_keys:
            ph = ",".join("?" for _ in alb_keys)
            clauses.append(f"(scope = 'album' AND scope_key IN ({ph}))")
            params.extend(alb_keys)
        rows = con.execute(
            f"SELECT * FROM notes WHERE {' OR '.join(clauses)} "
            "ORDER BY COALESCE(last_used_at, 0) ASC, use_count ASC, id ASC LIMIT ?",
            [*params, lim * 6],
        ).fetchall()
        picked: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for r in rows:
            k = (str(r["scope"]), str(r["scope_key"]))
            if k in seen_keys:
                continue
            seen_keys.add(k)
            picked.append(dict(r))
            if len(picked) >= lim:
                break
        if mark_used and picked:
            ts = time.time() if now is None else float(now)
            for r in picked:
                con.execute(
                    "UPDATE notes SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                    (ts, int(r["id"])),
                )
                r["last_used_at"] = ts
                r["use_count"] = int(r["use_count"]) + 1
            con.commit()
        return picked
    except sqlite3.Error:
        return []
    finally:
        con.close()


def get_tidbits(
    *,
    scope: str = "",
    scope_key: str = "",
    limit: int = 10,
    mark_used: bool = False,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> list[dict[str, Any]]:
    """Read tidbits, least-recently-used first (for Live DJ anti-repetition)."""
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    lim = max(1, min(100, int(limit or 10)))
    con = open_catalog(db_path=path, readonly=not mark_used)
    try:
        wheres: list[str] = []
        params: list[Any] = []
        if scope:
            wheres.append("scope = ?")
            params.append(scope.strip().lower())
        if scope_key:
            wheres.append("scope_key = ?")
            params.append(_clean_text(scope_key, 160).casefold())
        w = ("WHERE " + " AND ".join(wheres)) if wheres else ""
        rows = con.execute(
            f"SELECT * FROM notes {w} ORDER BY COALESCE(last_used_at, 0) ASC, use_count ASC, id ASC LIMIT ?",
            [*params, lim],
        ).fetchall()
        out = [dict(r) for r in rows]
        if mark_used and out:
            ts = time.time() if now is None else now
            for r in out:
                con.execute(
                    "UPDATE notes SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                    (ts, int(r["id"])),
                )
                r["last_used_at"] = ts
                r["use_count"] = int(r["use_count"]) + 1
            con.commit()
        return out
    finally:
        con.close()


# --------------------------------------------------------------------------- #
#  audit-tags (propose-only — never writes audio files)
# --------------------------------------------------------------------------- #

def audit_tags(
    *,
    collection: str = "",
    limit: int = 30,
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Return present extracted audio tracks with missing core tags and
    suggested propose-only ``/play tags set`` hints. Never modifies files."""
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return []
    lim = max(1, min(200, int(limit or 30)))
    con = open_catalog(db_path=path, readonly=True)
    try:
        wheres = [
            "i.status = 'present'",
            "i.kind = 'audio'",
            "i.extract_state = 'done'",
            "(COALESCE(a.artist, '') = '' OR COALESCE(a.album, '') = '' OR COALESCE(a.title, '') = '' OR COALESCE(a.genre, '') = '' OR a.year IS NULL)",
        ]
        params: list[Any] = []
        if collection:
            wheres.append("c.name = ?")
            params.append(collection)
        rows = con.execute(
            f"SELECT i.collection_id, i.abs_path, i.rel_path, a.artist, a.album_artist, a.album, a.title, a.genre, a.year, "
            f"a.path_artist_hint, a.path_album_hint "
            f"FROM items i JOIN collections c ON c.id = i.collection_id "
            f"JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE {' AND '.join(wheres)} ORDER BY i.rel_path LIMIT ?",
            [*params, lim],
        ).fetchall()
        # Optional MusicBrainz release-year hints already collected by L1 enrichment (propose-only)
        mb_years: dict[tuple[int, str, str], int] = {}
        try:
            for er in con.execute(
                "SELECT collection_id, artist_key, album_key, mb_year FROM enrichment_queue WHERE mb_year IS NOT NULL"
            ).fetchall():
                mb_years[(int(er["collection_id"]), str(er["artist_key"]), str(er["album_key"]))] = int(er["mb_year"])
        except sqlite3.Error:
            pass
        out: list[dict[str, Any]] = []
        for r in rows:
            missing: list[str] = []
            suggestions: dict[str, str] = {}
            if not r["artist"]:
                missing.append("artist")
                if r["path_artist_hint"]:
                    suggestions["artist"] = str(r["path_artist_hint"])
            if not r["album"]:
                missing.append("album")
                if r["path_album_hint"]:
                    suggestions["album"] = str(r["path_album_hint"])
            if not r["title"]:
                missing.append("title")
                suggestions["title"] = _clean_text(Path(str(r["rel_path"])).stem, 120)
            if not r["genre"]:
                missing.append("genre")
            if r["year"] is None:
                missing.append("year")
                eff_artist = _clean_text(r["album_artist"] or r["artist"] or r["path_artist_hint"] or "", 160).casefold()
                eff_album = _clean_text(r["album"] or r["path_album_hint"] or "", 160).casefold()
                hint_year = mb_years.get((int(r["collection_id"]), eff_artist, eff_album))
                if hint_year:
                    suggestions["date"] = str(hint_year)
            out.append({
                "abs_path": str(r["abs_path"]),
                "rel_path": str(r["rel_path"]),
                "missing": missing,
                "suggestions": suggestions,
            })
        return out
    finally:
        con.close()


# --------------------------------------------------------------------------- #
#  read-only bridge for xlii.radio
# --------------------------------------------------------------------------- #

def has_catalog(*, on_air_only: bool = False, db_path: Optional[Path] = None) -> bool:
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return False
    try:
        con = open_catalog(db_path=path, readonly=True)
        try:
            if on_air_only:
                row = con.execute(
                    "SELECT 1 FROM items i JOIN collections c ON c.id = i.collection_id "
                    "WHERE i.status = 'present' AND i.kind = 'audio' AND c.on_air = 1 LIMIT 1"
                ).fetchone()
            else:
                row = con.execute(
                    "SELECT 1 FROM items WHERE status = 'present' AND kind = 'audio' LIMIT 1"
                ).fetchone()
            return row is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


def radio_find_hits(query: str, *, limit: int = 20, db_path: Optional[Path] = None) -> Optional[list[tuple[Path, str]]]:
    """Fast local catalog hits for :func:`xlii.radio.find`. Reads ONLY
    collections the owner marked ``on_air``; returns ``None`` when no on-air
    collection has present audio items so ``radio.find`` falls back cleanly."""
    if not has_catalog(on_air_only=True, db_path=db_path):
        return None
    hits = find_items(query=query, kind="audio", on_air_only=True, limit=limit, db_path=db_path)
    out: list[tuple[Path, str]] = []
    for it in hits:
        artist = it["artist"]
        title = it["title"]
        label = f"{artist} — {title}" if artist and title else (title or Path(it["rel_path"]).stem)
        out.append((Path(it["abs_path"]), _clean_text(label, 160)))
    return out


def radio_like_tracks(artists: list[str], *, limit: int = 5000, db_path: Optional[Path] = None) -> Optional[list[Path]]:
    """Fast local catalog artist tracks for :func:`xlii.radio.like`. Reads ONLY
    collections the owner marked ``on_air``; returns ``None`` when no on-air
    collection has present audio items so ``radio.like`` falls back cleanly."""
    if not has_catalog(on_air_only=True, db_path=db_path):
        return None
    want = [a.strip() for a in artists if a and a.strip()]
    if not want:
        return []
    path = Path(db_path) if db_path is not None else catalog_path()
    con = open_catalog(db_path=path, readonly=True)
    try:
        placeholders = ",".join("?" for _ in want)
        sql = (
            "SELECT i.abs_path FROM items i "
            "JOIN collections c ON c.id = i.collection_id "
            "JOIN audio_meta a ON a.item_id = i.id "
            "WHERE i.status = 'present' AND i.kind = 'audio' AND c.on_air = 1 "
            f"AND (a.artist COLLATE NOCASE IN ({placeholders}) "
            f"OR a.album_artist COLLATE NOCASE IN ({placeholders}) "
            f"OR a.path_artist_hint COLLATE NOCASE IN ({placeholders})) "
            "ORDER BY i.rel_path LIMIT ?"
        )
        rows = con.execute(sql, [*want, *want, *want, max(1, int(limit))]).fetchall()
        return [Path(str(r["abs_path"])) for r in rows]
    finally:
        con.close()


# --------------------------------------------------------------------------- #
#  station on-air path guard (speak-easy #49)
# --------------------------------------------------------------------------- #

def _rel_under(target: Path, root: Path) -> Optional[str]:
    if target == root:
        return ""
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        return None


@dataclass(frozen=True)
class _AirCollection:
    name: str
    root: Path
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    on_air: bool
    kind: str = "audio"


def _mark_line(col: _AirCollection) -> str:
    """The line that marks *col* for the air and leaves the rest of it as it is.
    ``library add`` on a collection that exists keeps its include and exclude
    when the line leaves them out, and takes its kind from the line (audio when
    left out). The line names all three, so it reads as the whole collection
    and marks nothing the collection leaves out. Values are quoted as the
    ``/play`` door reads them, so a folder with a space in its name stays whole."""
    bits = [f"name={shlex.quote(col.name)}", f"root={shlex.quote(str(col.root))}"]
    if col.kind and col.kind != "audio":
        bits.append(f"kind={shlex.quote(col.kind)}")
    if col.include:
        bits.append(f"include={shlex.quote(','.join(col.include))}")
    if col.exclude:
        bits.append(f"exclude={shlex.quote(','.join(col.exclude))}")
    return "/play library add " + " ".join(bits) + " on_air=yes"


@dataclass(frozen=True)
class AirPolicy:
    """Snapshot of the catalog's registered collections for station on-air
    admission checks.

    Admission is root-and-scope based (resolved ``realpath`` + each
    collection's ``include``/``exclude``), NOT ``items``-table based:
    - An unscanned file under an ``on_air=yes`` collection root is allowed
      immediately without waiting for ``library scan``.
    - A file under an ``on_air=no`` collection (or outside all registered
      collections, or excluded from an on-air collection) is refused plainly.
    - Nested collections resolve by deepest matching root; ties at the exact
      same root fail closed if any matching collection is off-air.
    - Symlinks are resolved before matching so a link into an off-air
      collection cannot bypass the guard.
    """

    collections: tuple[_AirCollection, ...]
    unreadable: str = ""

    def check_path(self, path: Path) -> tuple[bool, str]:
        if self.unreadable:
            return False, f"refused: {self.unreadable}"
        resolved = Path(os.path.realpath(os.path.expanduser(str(path))))
        by_depth: dict[int, list[tuple[_AirCollection, str]]] = {}
        for col in self.collections:
            rel = _rel_under(resolved, col.root)
            if rel is not None:
                by_depth.setdefault(len(col.root.parts), []).append((col, rel))

        excluded_by: Optional[_AirCollection] = None
        for depth in sorted(by_depth, reverse=True):
            in_scope: list[_AirCollection] = []
            for col, rel in by_depth[depth]:
                # include/exclude narrow what an on-air collection lets on the air. A collection
                # that is not for the air keeps its whole folder off it: what its own scan
                # leaves out is still under its root, and no parent collection takes it back.
                if col.on_air and rel and (
                    not _file_included(rel, list(col.include))
                    or _path_excluded(rel, list(col.exclude))
                ):
                    if excluded_by is None:
                        excluded_by = col
                    continue
                in_scope.append(col)
            if not in_scope:
                continue
            off = next((c for c in in_scope if not c.on_air), None)
            if off is not None:
                return (
                    False,
                    f"refused: {path.name} is in collection '{off.name}', which is not marked for the air "
                    f"(mark it with: {_mark_line(off)})",
                )
            return True, ""

        if excluded_by is not None:
            return (
                False,
                f"refused: {path.name} is outside the on-air scope of collection '{excluded_by.name}' "
                "(excluded or not included) — not marked for the air",
            )
        return (
            False,
            f"refused: {path.name} is not in any collection marked for the air "
            f"(mark its folder with: /play library add name=<name> root={shlex.quote(str(resolved.parent))} on_air=yes)",
        )

    def folder_may_hold_on_air(self, folder: Path) -> bool:
        """True if *folder* (or a subtree inside it) may contain any file
        admitted for the air."""
        if self.unreadable:
            return False
        resolved = Path(os.path.realpath(os.path.expanduser(str(folder))))
        for col in self.collections:
            if col.on_air and (resolved == col.root or resolved in col.root.parents):
                return True
        by_depth: dict[int, list[tuple[_AirCollection, str]]] = {}
        for col in self.collections:
            rel = _rel_under(resolved, col.root)
            if rel is not None:
                by_depth.setdefault(len(col.root.parts), []).append((col, rel))
        for depth in sorted(by_depth, reverse=True):
            in_scope: list[_AirCollection] = []
            for col, rel in by_depth[depth]:
                if col.on_air and rel and (
                    not _dir_needed_for_includes(rel, list(col.include))
                    or _path_excluded(rel, list(col.exclude))
                ):
                    continue
                in_scope.append(col)
            if not in_scope:
                continue
            return all(c.on_air for c in in_scope)
        return False


def load_air_policy(*, db_path: Optional[Path] = None) -> Optional[AirPolicy]:
    """Load the station on-air policy from the local catalog.

    Returns ``None`` when no catalog exists on this box OR when the catalog has
    zero registered collections (a house that has never set up the library goes
    on playing as before). Fails closed if the catalog file exists but cannot
    be read."""
    path = Path(db_path) if db_path is not None else catalog_path()
    if not path.is_file():
        return None
    try:
        con = open_catalog(db_path=path, readonly=True)
        try:
            col_names = {str(r[1]) for r in con.execute("PRAGMA table_info(collections)").fetchall()}
            has_on_air = "on_air" in col_names
            kind_col = "kind" if "kind" in col_names else "'audio' AS kind"
            sql = (
                f"SELECT name, root, include_json, exclude_json, on_air, {kind_col} FROM collections"
                if has_on_air
                else f"SELECT name, root, include_json, exclude_json, 0 AS on_air, {kind_col} FROM collections"
            )
            rows = con.execute(sql).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return AirPolicy(collections=(), unreadable="catalog is unreadable — cannot verify on-air collection mark")
    if not rows:
        return None
    entries: list[_AirCollection] = []
    for r in rows:
        try:
            inc = tuple(str(x) for x in json.loads(r["include_json"] or "[]") if str(x or "").strip())
            exc = tuple(str(x) for x in json.loads(r["exclude_json"] or "[]") if str(x or "").strip())
        except (TypeError, ValueError):
            inc, exc = (), ()
        entries.append(
            _AirCollection(
                name=str(r["name"]),
                root=Path(os.path.realpath(os.path.expanduser(str(r["root"])))),
                include=inc,
                exclude=exc,
                on_air=bool(r["on_air"]),
                kind=str(r["kind"] or "audio"),
            )
        )
    entries.sort(key=lambda c: (len(c.root.parts), len(str(c.root))), reverse=True)
    return AirPolicy(collections=tuple(entries))


def radio_path_allowed(
    path: Path,
    *,
    db_path: Optional[Path] = None,
    policy: Optional[AirPolicy] = None,
) -> tuple[bool, str]:
    """Check whether *path* is allowed on the radio station under the catalog's
    ``on_air`` policy. Always allows when no catalog is registered."""
    pol = policy if policy is not None else load_air_policy(db_path=db_path)
    if pol is None:
        return True, ""
    return pol.check_path(path)


def filter_radio_paths(
    paths: list[Path],
    *,
    db_path: Optional[Path] = None,
) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Partition *paths* into ``(allowed, refused)`` under the catalog's
    ``on_air`` policy using a single read-only catalog open."""
    pol = load_air_policy(db_path=db_path)
    if pol is None:
        return list(paths), []
    allowed: list[Path] = []
    refused: list[tuple[Path, str]] = []
    for p in paths:
        ok, why = pol.check_path(p)
        if ok:
            allowed.append(p)
        else:
            refused.append((p, why))
    return allowed, refused


# --------------------------------------------------------------------------- #
#  one-approval whole-pass background scan worker (speak-easy #49)
# --------------------------------------------------------------------------- #

def scan_state_path(*, db_path: Optional[Path] = None) -> Path:
    base = Path(db_path).parent if db_path is not None else library_dir()
    return base / SCAN_STATE_FILE


def scan_lock_path(*, db_path: Optional[Path] = None) -> Path:
    base = Path(db_path).parent if db_path is not None else library_dir()
    return base / SCAN_LOCK


def scan_err_path(*, db_path: Optional[Path] = None) -> Path:
    base = Path(db_path).parent if db_path is not None else library_dir()
    return base / SCAN_ERR_FILE


def _is_scan_worker(pid: int) -> bool:
    """True only when *pid* is a live ``xlii.library run-pass`` process (never
    an unrelated reused PID)."""
    if pid <= 0:
        return False
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    return b"xlii.library" in cmd and b"run-pass" in cmd


def _lower_priority() -> None:
    """Best-effort CPU nice (+19) and Linux idle I/O priority (ionice -c3) so a
    work-shift scan never starves the live radio station or interactive use."""
    try:
        os.nice(19)
    except (OSError, AttributeError):
        pass
    if sys.platform.startswith("linux"):
        try:
            import ctypes
            import platform

            nr = {"x86_64": 251, "amd64": 251, "aarch64": 30, "arm64": 30}.get(platform.machine().lower())
            if nr is not None:
                libc = ctypes.CDLL(None, use_errno=True)
                # IOPRIO_WHO_PROCESS=1, who=0 (self), IOPRIO_CLASS_IDLE=3 << 13
                libc.syscall(nr, 1, 0, 3 << 13)
        except Exception:  # noqa: BLE001 — optional OS optimization only
            pass


def _write_scan_state(doc: dict[str, Any], *, db_path: Optional[Path] = None) -> None:
    from xlii.atomicio import write_text_atomic

    path = scan_state_path(db_path=db_path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(doc, indent=1) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_scan_state(*, db_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Read the current or most recent background scan pass state, verifying
    whether its worker PID is still alive and refreshing live catalog counts."""
    path = scan_state_path(db_path=db_path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    pid = int(doc.get("pid") or 0)
    live = doc.get("state") == "running" and _is_scan_worker(pid)
    out = dict(doc)
    out["live"] = live
    if out.get("state") == "running" and not live:
        out["state"] = "interrupted"
        col_name = str(out.get("collection") or "")
        resume = f"/play library scan-start collection={col_name}"
        if str(out.get("phase") or "") == "snapshot":
            # The walk had not finished, and a walk starts again from the root. Sent on with
            # mode=extract, the next pass read what little the catalog held and said "pass
            # complete" over a share it had never walked (ran: 12 files there, 0 in the catalog).
            if str(out.get("mode") or "") == "snapshot":
                resume += " mode=snapshot"
            out["note"] = (
                f"worker process is gone (stopped or rebooted) during the walk — catalog is whole, "
                f"the walk starts again from the root; resume with {resume}"
            )
        else:
            out["note"] = (
                f"worker process is gone (stopped or rebooted) — catalog is whole; "
                f"resume with {resume} mode=extract"
            )
    col_name = str(out.get("collection") or "")
    if col_name:
        try:
            col = get_collection(col_name, db_path=db_path)
            out["present"] = col["present"]
            out["pending"] = col["pending_extract"]
            out["failed"] = col["extract_errors"]
        except (LookupError, sqlite3.Error, OSError):
            pass
    return out


def scan_worker_running(*, db_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Return the scan state dict if a background scan pass is currently alive,
    else ``None``."""
    st = read_scan_state(db_path=db_path)
    if st is not None and st.get("live"):
        return st
    return None


def scan_busy_reason(*, db_path: Optional[Path] = None) -> str:
    """Non-empty reason if a background scan pass OR a foreground tag read is
    currently holding a scan lock; empty string when idle."""
    live = scan_worker_running(db_path=db_path)
    if live is not None:
        return (
            f"a scan pass is already running for {live.get('collection')!r} "
            f"(pid {live.get('pid')}, phase {live.get('phase')}) — "
            "check with library scan-status or stop with library scan-stop"
        )
    if _lock_busy(scan_lock_path(db_path=db_path)):
        return "another scan holds the scan lock — wait for it to finish, or stop it first"
    db_file = Path(db_path) if db_path is not None else catalog_path()
    if _lock_busy(db_file.parent / EXTRACT_LOCK):
        return "another tag read is currently running on the share — wait for it to finish first"
    return ""


def run_scan_pass(
    collection_name: str,
    *,
    mode: str = "both",
    slice_s: float = SCAN_SLICE_DEFAULT_S,
    slice_limit: int = 0,
    batch_size: int = EXTRACT_BATCH_DEFAULT,
    allow_prune: bool = False,
    db_path: Optional[Path] = None,
    reader: Optional[Callable[[Path], AudioTags]] = None,
    stop_event: Optional[threading.Event] = None,
    install_signals: bool = False,
    lower_priority: bool = True,
) -> dict[str, Any]:
    """Execute one whole scan pass of *collection_name* in resumable slices
    until done, offline, or told to stop (speak-easy #49).

    Holds ``scan.lock`` for the entire pass so two scans never overlap, commits
    every batch cleanly, updates ``scan_state.json`` after every phase/slice,
    and exits permanently when finished (one approval = one pass)."""
    m = str(mode or "both").strip().lower()
    if m not in ("both", "extract", "snapshot"):
        raise ValueError("mode must be both, extract, or snapshot")
    col = get_collection(collection_name, db_path=db_path)

    lock_fd = _take_lock_file(scan_lock_path(db_path=db_path))
    if lock_fd is None:
        return {
            "collection": collection_name,
            "state": "busy",
            "note": "another scan pass is already running",
        }

    stop_ev = stop_event or threading.Event()
    walk_note = ""
    prev_term = None
    prev_int = None
    if install_signals:
        def _on_stop(_signum: int, _frame: Any) -> None:
            stop_ev.set()

        prev_term = signal.signal(signal.SIGTERM, _on_stop)
        prev_int = signal.signal(signal.SIGINT, _on_stop)

    if lower_priority:
        _lower_priority()

    t_start = round(time.time(), 3)
    state: dict[str, Any] = {
        "pass_id": uuid.uuid4().hex[:10],
        "collection": collection_name,
        "mode": m,
        "pid": os.getpid(),
        "state": "running",
        "phase": "snapshot" if m in ("both", "snapshot") else "extract",
        "started_at": t_start,
        "updated_at": t_start,
        "finished_at": None,
        "slice_s": float(slice_s),
        "slices_done": 0,
        "files_seen": int(col["present"]),
        "present": int(col["present"]),
        "read": 0,
        "tagged": 0,
        "pending": int(col["pending_extract"]),
        "failed": int(col["extract_errors"]),
        "unreachable": 0,
        "note": "",
    }
    _write_scan_state(state, db_path=db_path)

    def _refresh_counts() -> None:
        try:
            c = get_collection(collection_name, db_path=db_path)
            state["present"] = int(c["present"])
            state["pending"] = int(c["pending_extract"])
            state["failed"] = int(c["extract_errors"])
        except (LookupError, sqlite3.Error, OSError):
            pass
        state["updated_at"] = round(time.time(), 3)

    try:
        if m in ("both", "snapshot"):
            snap = take_snapshot(
                collection_name,
                allow_prune=allow_prune,
                db_path=db_path,
                should_stop=stop_ev.is_set,
            )
            state["files_seen"] = int(snap.files_seen)
            if snap.status == "done":
                # what a finished walk could not read ("N folder(s) or file(s) could not be read"):
                # kept through the tag read to the pass's last note, or "pass complete" is said
                # over folders the walk never saw
                walk_note = str(snap.note or "")
                state["note"] = walk_note
            _refresh_counts()
            if stop_ev.is_set():
                state["state"] = "stopped"
                state["finished_at"] = round(time.time(), 3)
                state["note"] = (
                    f"stopped on request during snapshot — nothing marked missing; "
                    f"resume with /play library scan-start collection={collection_name}"
                )
                return state
            if snap.status in ("offline", "aborted_vanish"):
                state["state"] = snap.status
                state["finished_at"] = round(time.time(), 3)
                state["note"] = snap.note
                return state
            if m == "snapshot":
                state["state"] = "done"
                state["phase"] = "done"
                state["finished_at"] = round(time.time(), 3)
                state["note"] = snap.note or "snapshot pass complete"
                return state

        if m in ("both", "extract"):
            state["phase"] = "extract"
            _write_scan_state(state, db_path=db_path)
            stalled_slices = 0
            while not stop_ev.is_set():
                ext = extract_pending(
                    collection_name,
                    budget_s=max(0.0, float(slice_s)),
                    limit=max(0, int(slice_limit)),
                    batch_size=batch_size,
                    db_path=db_path,
                    reader=reader,
                    should_stop=stop_ev.is_set,
                )
                state["slices_done"] = int(state["slices_done"]) + 1
                state["read"] = int(state["read"]) + int(ext.processed)
                state["tagged"] = int(state["tagged"]) + max(0, int(ext.processed) - int(ext.errors))
                # not a sum: each slice starts again at the head of the queue and meets the same
                # files, so a sum counts each of them once a slice (ran: 2 files, 3 slices, "6")
                state["unreachable"] = int(ext.unreachable)
                _refresh_counts()

                if ext.stopped_by == "stopped" or stop_ev.is_set():
                    state["state"] = "stopped"
                    state["finished_at"] = round(time.time(), 3)
                    state["note"] = (
                        f"stopped on request — catalog is whole; "
                        f"resume with /play library scan-start collection={collection_name} mode=extract"
                    )
                    return state
                if ext.stopped_by == "offline":
                    state["state"] = "offline"
                    state["finished_at"] = round(time.time(), 3)
                    state["note"] = (
                        f"share stopped answering — nothing closed or marked missing; "
                        f"resume when back with /play library scan-start collection={collection_name} mode=extract"
                    )
                    return state
                if ext.stopped_by == "no_reader":
                    state["state"] = "no_reader"
                    state["finished_at"] = round(time.time(), 3)
                    state["note"] = "no tag reader on this box (mutagen or ffprobe)"
                    return state
                if ext.stopped_by == "busy":
                    state["state"] = "busy"
                    state["finished_at"] = round(time.time(), 3)
                    state["note"] = "another tag read holds the extract lock"
                    return state
                if ext.remaining == 0 or ext.stopped_by == "complete":
                    state["state"] = "done"
                    state["phase"] = "done"
                    state["finished_at"] = round(time.time(), 3)
                    state["note"] = (
                        f"pass complete ({state['unreachable']} file(s) not there to read — left pending for next snapshot)"
                        if state["unreachable"] and state["pending"]
                        else "pass complete"
                    )
                    return state
                if ext.processed == 0:
                    stalled_slices += 1
                    if stalled_slices >= 2:
                        state["state"] = "stopped"
                        state["finished_at"] = round(time.time(), 3)
                        state["note"] = (
                            "stopped after consecutive slices with no readable pending files — "
                            f"run a fresh snapshot: /play library scan-start collection={collection_name}"
                        )
                        return state
                else:
                    stalled_slices = 0
                _write_scan_state(state, db_path=db_path)

            state["state"] = "stopped"
            state["finished_at"] = round(time.time(), 3)
            state["note"] = (
                f"stopped on request — catalog is whole; "
                f"resume with /play library scan-start collection={collection_name} mode=extract"
            )
            return state
        return state
    except Exception as e:  # noqa: BLE001 — record failure cleanly instead of leaving 'running'
        _refresh_counts()
        state["state"] = "error"
        state["finished_at"] = round(time.time(), 3)
        state["note"] = _clean_text(f"{type(e).__name__}: {e}", 240)
        return state
    finally:
        if walk_note and walk_note not in str(state.get("note") or ""):
            state["note"] = f"{state['note']} · {walk_note}" if state.get("note") else walk_note
        _write_scan_state(state, db_path=db_path)
        if install_signals:
            if prev_term is not None:
                signal.signal(signal.SIGTERM, prev_term)
            if prev_int is not None:
                signal.signal(signal.SIGINT, prev_int)
        if lock_fd is not None and lock_fd >= 0:
            os.close(lock_fd)


def stop_scan_pass(*, db_path: Optional[Path] = None, wait_s: float = 10.0) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """Send SIGTERM to the running background scan pass (only after verifying
    its PID is ``xlii.library run-pass``) and wait cleanly for it to commit and
    exit so the catalog is left whole."""
    st = read_scan_state(db_path=db_path)
    if st is None or not st.get("live"):
        return False, "no background scan pass is running", st
    pid = int(st.get("pid") or 0)
    if not _is_scan_worker(pid):
        return False, "no background scan pass is running", st
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as e:
        return False, f"could not signal scan worker (pid {pid}): {e}", st
    deadline = time.monotonic() + max(0.5, float(wait_s))
    cur = st
    while time.monotonic() < deadline:
        cur = read_scan_state(db_path=db_path) or cur
        if not cur.get("live"):
            return True, f"stopped scan pass for {cur.get('collection')} — catalog is whole", cur
        time.sleep(0.1)
    return True, f"stop requested for {cur.get('collection')} (pid {pid}) — finishing current batch", cur


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["run-pass"]:
        p = argparse.ArgumentParser(prog="python -m xlii.library run-pass")
        p.add_argument("--collection", required=True)
        p.add_argument("--mode", default="both")
        p.add_argument("--slice-s", dest="slice_s", type=float, default=SCAN_SLICE_DEFAULT_S)
        p.add_argument("--slice-limit", dest="slice_limit", type=int, default=0)
        p.add_argument("--batch-size", dest="batch_size", type=int, default=EXTRACT_BATCH_DEFAULT)
        p.add_argument("--allow-prune", dest="allow_prune", action="store_true")
        a = p.parse_args(args[1:])
        try:
            st = run_scan_pass(
                a.collection,
                mode=a.mode,
                slice_s=a.slice_s,
                slice_limit=a.slice_limit,
                batch_size=a.batch_size,
                allow_prune=a.allow_prune,
                install_signals=True,
                lower_priority=True,
            )
        except (LookupError, ValueError) as e:
            print(f"library: {e}", file=sys.stderr)
            return 1
        return 0 if st.get("state") in ("done", "stopped", "offline", "aborted_vanish", "no_reader") else 1
    print("usage: python -m xlii.library run-pass --collection <name> [--mode both|extract|snapshot] [--slice-s N]",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
