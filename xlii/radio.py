"""The radio (proposals/radio.md R0): dj's music as a station on the owner's
own network.

One process, started on ask (the ``radio`` card's ``start``), plays a setlist
or a folder through ONE encoder at a time — an ``ffmpeg`` per track at real
time (``-re``) into MP3 — and hands the same bytes to every listener. Ten
listeners cost one encode. Nothing here is an app: ``GET /radio`` on the
station's port, in a phone browser or VLC.

**Where it listens.** ``127.0.0.1`` and the box's tailnet IPv4, never
``0.0.0.0`` and never Tailscale Funnel. A loopback caller is this box. A
tailnet caller is looked up in tailscaled's status by its address
(:func:`admit`): any device in the owner's tailnet is let in (the owner's
other machines, an office's on the same tailnet); a device SHARED IN from
another tailnet (status ``ShareeNode``) only when named on ``radio.allow``;
``radio.deny`` keeps a device out; ``radio.only_mine`` narrows it to the
owner's own user. Anything else is a 403 and a line in the station's log.

**When it runs.** Only when asked: the card starts it, ``stop`` ends it, the
house going DARK ends it, and so does no listener for ``radio.idle_minutes``
(30). Its state lives in ``<config>/radio/station.json`` while it runs; a
restart leaves no station (the process is gone, the state names a dead pid).

``python -m xlii.radio serve --list <m3u> | --folder <dir> [--shuffle]
[--port N]`` is the station process; the card is its only caller.
"""

from __future__ import annotations

import argparse
import collections
import hmac
import json
import os
import queue
import random
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_PORT = 8740
IDLE_MINUTES = 30
CHUNK = 4096
LISTENER_CHUNKS = 256              # ~1 MiB behind: a listener further back is dropped, never waited on
BITRATE = "192k"
AUDIO_SUFFIXES = frozenset({".mp3", ".flac", ".wav", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".wma",
                            ".aif", ".aiff", ".alac", ".ape", ".mka"})
TRACKS_MAX = 5000
REQUEST_MAX = 8192
STREAM_PATHS = ("/radio", "/radio.mp3")
PAGE_PATHS = ("/", "/player")              # the phone page (R2)
NOW_PATH = "/now"
NEXT_PATH = "/next"
STOP_PATH = "/stop"                       # the owner's Stop on the page (the transport, 2026-10-25)
PAGE_HEADER = "x-radio-page"             # a page's own POST carries it: a plain form from another site cannot
QUEUE_MAX = 500                     # tracks waiting up next
COMING_SHOWN = 5                    # what now and status say is coming
TOKEN_HEADER = "x-radio-token"
LOOPBACK = "127.0.0.1"
LOG_LINES_MAX = 2000
REQUESTS_PER_HOUR = 6                # R4: a device's requests an hour (the owner's devices: OWNER_PER_HOUR)
OWNER_PER_HOUR = 30
ASK_MAX = 300                        # characters in one request (R4)
REPLY_SHOWN = 500                    # characters of dj's line on the page
REQUEST_PATH = "/request"
VOICE_PATH = "/voice"                # R5: a recorded clip → text → a request
VOICE_MAX = 4 << 20                  # bytes of one clip (a minute of opus is ~0.5 MiB)
HTTPS_PORT_OFFSET = 3                # the station's https door: its port + 3 (8743 beside 8740)
TLS_DIR = "tls"
SAY_PATH = "/say"                    # R6: the asking device's last reply, spoken (an engine that makes files)
ONAIR_PATH = "/onair"                # R6: the owner's trigger — dj's line into the shared stream
SAY_DIR = "say"
STATION_FACE_FILE = "station_face.json"
STATION_NAME_MAX = 40
STATION_NOT_YET_MAX = 120
STATION_DEFAULT_FALLBACK = "xlii radio"
STATION_ON_THE_DEFAULT = 1
STATION_NOT_YET_NEWS = "no public news feeds chosen yet"
STATION_NOT_YET_WEATHER = "no town set for the weather"
_UNSET = object()


# --------------------------------------------------------------------------- #
#  settings
# --------------------------------------------------------------------------- #

@dataclass
class Settings:
    port: int = DEFAULT_PORT
    idle_minutes: float = IDLE_MINUTES
    allow: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()
    only_mine: bool = False
    request_line: bool = True                  # R4: the one switch (radio.request_line)
    requests: tuple[str, ...] = ()             # devices or users besides the owner's that may ask
    requests_per_hour: int = REQUESTS_PER_HOUR  # each device's asks an hour (every one is a paid turn)
    library: tuple[str, ...] = ()              # radio.library: the owner's music folders, searched by find
    voice: Any = None                          # R6: radio.voice — {"engine": "device"|"xai"|"gemini"|"elevenlabs", "voice": "rex"}
    interlude: Any = None                      # Live-DJ between-track interludes (radio_interlude.InterludeConfig)


def _names(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return ()
    return tuple(s.strip().lower() for s in raw if isinstance(s, str) and s.strip())


def settings(cfg: Any) -> Settings:
    """``cfg.radio`` with the defaults filled in and junk ignored."""
    raw = getattr(cfg, "radio", None) if cfg is not None else None
    raw = raw if isinstance(raw, dict) else {}
    out = Settings(allow=_names(raw.get("allow")), deny=_names(raw.get("deny")),
                   only_mine=raw.get("only_mine") is True, request_line=raw.get("request_line") is not False,
                   requests=_names(raw.get("requests")),
                   library=tuple(str(x) for x in (raw.get("library") or []) if isinstance(x, str) and x.strip())
                   if isinstance(raw.get("library"), list) else ())
    from xlii.radio_interlude import config_of as interlude_config_of
    from xlii.voices import voice_of

    out.voice = voice_of(raw.get("voice"))
    out.interlude = interlude_config_of(raw.get("interlude"))
    try:
        out.requests_per_hour = max(0, min(120, int(raw.get("requests_per_hour", REQUESTS_PER_HOUR))))
    except (TypeError, ValueError):
        pass
    try:
        port = int(raw.get("port", DEFAULT_PORT))
        out.port = port if 1024 <= port <= 65535 else DEFAULT_PORT
    except (TypeError, ValueError):
        pass
    try:
        out.idle_minutes = max(1.0, min(24 * 60.0, float(raw.get("idle_minutes", IDLE_MINUTES))))
    except (TypeError, ValueError):
        pass
    return out


def load_settings() -> Settings:
    try:
        from xlii.config import GlobalConfig

        return settings(GlobalConfig.load())
    except Exception:  # noqa: BLE001 — a config that does not read is the defaults
        return Settings()


# --------------------------------------------------------------------------- #
#  what plays
# --------------------------------------------------------------------------- #

def _playable(p: Path) -> bool:
    try:
        return p.suffix.lower() in AUDIO_SUFFIXES and p.is_file()
    except OSError:
        return False


def tracks_from_m3u(path: Path) -> list[Path]:
    """The setlist's tracks in order: each non-comment line a path, relative
    lines read from the list's own folder. A line that is not a playable file
    on this box is left out; URLs are left out (the station plays files)."""
    out: list[Path] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise ValueError(f"cannot read the setlist {path.name}: {e}") from None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "://" in line:
            continue
        p = Path(os.path.expanduser(line))
        if not p.is_absolute():
            p = path.parent / p
        if _playable(p):
            out.append(p)
        if len(out) >= TRACKS_MAX:
            break
    return out


def tracks_from_folder(folder: Path, *, limit: int = TRACKS_MAX) -> list[Path]:
    """Every playable file under *folder*, by path (an album plays in order);
    the first *limit* of them. ``limit=1`` answers "is there music here"
    without listing a whole artist on a share."""
    out: list[Path] = []
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):
            p = Path(root) / name
            if not name.startswith(".") and _playable(p):
                out.append(p)
                if len(out) >= min(limit, TRACKS_MAX):
                    return out
    return out


def track_title(path: Path) -> str:
    """``Artist — Title`` from the file's own tags (mutagen, when it is
    installed), else the file's name. Tags are strangers' words: one line,
    capped."""
    artist, title = track_tags(path)
    line = f"{artist} — {title}" if artist and title else (title or path.stem)
    line = " ".join(line.split())
    return line if len(line) <= 160 else line[:159] + "…"


def item_path(item: str, desk: str) -> Path:
    """Where an item is: an absolute path as given, else under the desk, else
    — when nothing is there — under a music root of the index. ``find`` shows
    a folder by its path below the root as well as in full, and dj passed the
    short one back: every such play was refused (live 2026-12-08)."""
    p = Path(os.path.expanduser(str(item or "").strip()))
    if p.is_absolute():
        return p
    at_desk = Path(desk or ".") / p
    if ".." in p.parts or at_desk.exists():
        return at_desk
    for root in read_index().get("roots") or {}:
        q = Path(root) / p
        if q.exists() and not _holds_home(Path(root)):
            return q
    return at_desk


def path_on_air(path: Path) -> tuple[bool, str]:
    """Whether *path* is admitted on the radio station under the local
    catalog's ``on_air`` policy (speak-easy #49). Always returns ``(True, "")``
    when no catalog is registered on this box."""
    from xlii import library as collection_library

    return collection_library.radio_path_allowed(path)


def filter_on_air(paths: list[Path]) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Partition *paths* into ``(allowed, refused)`` under the local catalog's
    ``on_air`` policy. When no catalog is registered, returns ``(paths, [])``."""
    if not paths:
        return [], []
    from xlii import library as collection_library

    return collection_library.filter_radio_paths(paths)


def folder_tracks_for_station(folder: Path, *, limit: int = TRACKS_MAX) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Playable tracks under *folder* admitted for the air, plus refused paths
    when a catalog is registered. Prunes off-air subtrees during the walk when
    a catalog policy is active so ``limit=1`` finds the first on-air track even
    if an excluded or off-air subfolder sorts earlier."""
    from xlii import library as collection_library

    policy = collection_library.load_air_policy()
    if policy is None:
        return tracks_from_folder(folder, limit=limit), []

    cap = min(limit, TRACKS_MAX)
    allowed: list[Path] = []
    refused: list[tuple[Path, str]] = []
    # Check quickly if the entire folder cannot hold any on-air files: still
    # look for at least one playable file so an empty folder stays "nothing
    # playable" while a folder holding off-air audio gets the plain on-air refusal.
    if not policy.folder_may_hold_on_air(folder):
        sample = tracks_from_folder(folder, limit=1)
        if not sample:
            return [], []
        ok, why = policy.check_path(sample[0])
        if not ok:
            return [], [(sample[0], why)]
        # No collection's folder, yet its first track is admitted: links that lead into an
        # on-air collection. Every file is then judged by itself, as in a setlist.
        for p in tracks_from_folder(folder):
            ok, why = policy.check_path(p)
            if ok:
                allowed.append(p)
                if len(allowed) >= cap:
                    break
            else:
                refused.append((p, why))
        return allowed, refused

    for root, dirs, files in os.walk(folder):
        dirs.sort()
        keep_dirs: list[str] = []
        for d in dirs:
            if d.startswith("."):
                continue
            sub = Path(root) / d
            if policy.folder_may_hold_on_air(sub):
                keep_dirs.append(d)
            elif not refused:
                sample = tracks_from_folder(sub, limit=1)
                if sample:
                    ok, why = policy.check_path(sample[0])
                    if not ok:
                        refused.append((sample[0], why))
        dirs[:] = keep_dirs
        for name in sorted(files):
            p = Path(root) / name
            if name.startswith(".") or not _playable(p):
                continue
            ok, why = policy.check_path(p)
            if ok:
                allowed.append(p)
                if len(allowed) >= cap:
                    return allowed, refused
            else:
                refused.append((p, why))
    return allowed, refused


def tracks_for_station(item: str, desk: str) -> tuple[list[Path], list[tuple[Path, str]]]:
    """What ``play`` and ``queue`` resolve for the station: ``(allowed, refused)``
    under the catalog's ``on_air`` policy."""
    raw = str(item or "").strip()
    if not raw:
        return [], []
    p = item_path(raw, desk)
    if p.is_dir():
        return folder_tracks_for_station(p)
    if p.suffix.lower() in (".m3u", ".m3u8") or not p.suffix:
        lst = p if p.suffix else resolve_list(raw, desk)
        if not lst.is_file():
            return [], []
        return filter_on_air(tracks_from_m3u(lst))
    if not _playable(p):
        return [], []
    return filter_on_air([p])


def tracks_for(item: str, desk: str) -> list[Path]:
    """What ``queue`` adds: a setlist (by name or .m3u), a folder, or one track,
    filtered through the catalog's ``on_air`` policy when a catalog exists."""
    return tracks_for_station(item, desk)[0]


def resolve_list(name: str, desk: str) -> Path:
    """``list=sunday`` → dj's setlist ``.xlii/agents/dj/setlist/sunday.m3u`` on
    the desk; a path to an ``.m3u`` is that file."""
    raw = str(name or "").strip()
    p = Path(os.path.expanduser(raw))
    if p.suffix.lower() in (".m3u", ".m3u8") and (p.is_absolute() or p.exists()):
        return p if p.is_absolute() else Path(desk or ".") / p
    safe = "".join(c for c in raw if c.isalnum() or c in "._- ")
    return Path(desk or ".") / ".xlii" / "agents" / "dj" / "setlist" / f"{safe}.m3u"


# --------------------------------------------------------------------------- #
#  taste: the play ledger (R3)
# --------------------------------------------------------------------------- #

LEDGER = "plays.jsonl"
LEDGER_MAX = 4 << 20                 # bytes; past it the older half is dropped
EARLY_S = 30.0                       # a skip in a track's first 30 s says "not this"
EARLY_SKIPS = 3                      # … three of them in WEEK_S keeps it out of like=
WEEK_S = 7 * 86400
LIKE_MAX = 25


def ledger_path() -> Path:
    return state_dir() / LEDGER


def ledger_append(row: dict[str, Any]) -> None:
    """One play into the ledger — the station process's own write, under the
    config dir no seat may touch (Decision 5). Never raises."""
    try:
        state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
        path = ledger_path()
        line = json.dumps(row, ensure_ascii=False) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line)
        if path.stat().st_size > LEDGER_MAX:
            from xlii.atomicio import write_text_atomic

            keep = path.read_text(encoding="utf-8").splitlines()[-2000:]
            write_text_atomic(path, "\n".join(keep) + "\n")
            os.chmod(path, 0o600)
    except OSError:
        pass


def read_ledger(path: Optional[Path] = None) -> list[dict[str, Any]]:
    out = []
    try:
        text = (path or ledger_path()).read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("track"), str):
            out.append(row)
    return out


def early_skips(rows: list[dict[str, Any]], now: float) -> dict[str, int]:
    """Track → how often it was skipped in its first :data:`EARLY_S` this week."""
    out: dict[str, int] = {}
    for r in rows:
        try:
            recent = now - float(r.get("at") or 0) <= WEEK_S
            early = float(r.get("played_s") or 0) < EARLY_S
        except (TypeError, ValueError):
            continue
        if r.get("how") == "skipped" and recent and early:
            out[r["track"]] = out.get(r["track"], 0) + 1
    return out


FIND_MAX = 20
FIND_TAGS_S = 5.0                    # seconds one find may spend opening unplayed tracks for their tags
INDEX = "library.json"              # the music folders' index (find reads it; a NAS walk takes minutes)
INDEX_DEPTH = 6                      # root/Music/A/Artist/Album/CD 1
INDEX_MAX_DIRS = 300_000
INDEX_STALE_S = 86400
_WORD = __import__("re").compile(r"[^\w]+")


def _words(text: str) -> list[str]:
    """Words, case and punctuation ignored: 'Williams Jr., Hank' → williams jr hank."""
    return [w for w in _WORD.split(str(text or "").casefold()) if w]


def _holds_home(folder: Path) -> bool:
    """True for a folder the owner's whole home sits in (``/home`` on its own
    partition, the home itself): its tree is not the owner's music."""
    try:
        home = Path(os.path.expanduser("~")).resolve()
    except (OSError, RuntimeError):
        return False
    return folder == home or folder in home.parents


def _mount_root(folder: Path) -> Optional[Path]:
    """The mount a folder is on (the owner's NAS share, a disk), or None for
    the system disk and for the mount the owner's home is on — their whole
    tree is not the owner's music."""
    try:
        p = folder.resolve()
    except OSError:
        return None
    for q in [p, *p.parents]:
        if q == Path(q.anchor):
            return None
        try:
            if os.path.ismount(q):
                return None if _holds_home(q) else q
        except OSError:
            return None
    return None


MUSIC_FOLDERS_MAX = 40               # distinct folders of a setlist looked at for their mounts


def _music_folders(src: Path) -> list[Path]:
    """Where a station's music is: its folder; for a setlist, the folders its
    tracks are in. dj keeps the setlist itself on the desk, so the list's own
    mount is the owner's home: a station started from ``night-shift`` indexed
    ``/home`` for find and never the share its tracks are on (station.log
    2026-12-08)."""
    if src.suffix.lower() not in (".m3u", ".m3u8"):
        return [src]
    out: list[Path] = []
    seen: set[str] = set()
    for track in tracks_from_m3u(src):
        if str(track.parent) not in seen:
            seen.add(str(track.parent))
            out.append(track.parent)
            if len(out) >= MUSIC_FOLDERS_MAX:
                break
    return out


def library_roots(s: Optional[Settings] = None, st: Optional[dict] = None) -> list[Path]:
    """Where the owner's music is: ``radio.library``; else the mount the
    playing station's folder is on (the NAS share), and the Music place."""
    s = s or load_settings()
    roots = [Path(os.path.expanduser(x)) for x in s.library]
    if not roots:
        st = read_state() if st is None else st
        src = Path(str(st.get("from") or "")) if st else None
        for folder in (_music_folders(src) if src and str(src) not in ("", ".") else []):
            mount = _mount_root(folder)
            if mount is not None:
                roots.append(mount)
        try:
            from xlii.user_places import place_path

            music = place_path("Music")
            if music:
                roots.append(Path(music))
        except Exception:  # noqa: BLE001 — no places: the mount alone
            pass
    seen, out = set(), []
    for r in roots:
        if str(r) not in seen and r.is_dir():
            seen.add(str(r))
            out.append(r)
    return out


def index_path() -> Path:
    return state_dir() / INDEX


def read_index() -> dict[str, Any]:
    try:
        doc = json.loads(index_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def build_index(roots: list[Path], *, now: Optional[float] = None) -> dict[str, Any]:
    """Every folder under each root, by its path below the root, written to
    the index as it goes (find works on a half-built one). Folders only —
    the walk never opens a music file."""
    from xlii.atomicio import write_text_atomic

    doc = read_index()
    built = doc.setdefault("roots", {})
    for kept in [r for r in built if _holds_home(Path(r))]:
        del built[kept]             # a root from before 2026-12-08, when the owner's home could be one
    for root in roots:
        dirs: list[str] = []
        stack = [(root, 0)]
        while stack and len(dirs) < INDEX_MAX_DIRS:
            folder, depth = stack.pop()
            try:
                with os.scandir(folder) as it:
                    kids = sorted((e for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")),
                                  key=lambda e: e.name, reverse=True)
            except OSError:
                continue
            for e in kids:
                rel = os.path.relpath(e.path, root)
                dirs.append(rel)
                if depth + 1 < INDEX_DEPTH:
                    stack.append((Path(e.path), depth + 1))
            if len(dirs) % 2000 < len(kids):
                built[str(root)] = {"built": 0, "dirs": dirs}
                state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
                write_text_atomic(index_path(), json.dumps(doc))
        built[str(root)] = {"built": round(time.time() if now is None else now, 1), "dirs": dirs}
        state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
        write_text_atomic(index_path(), json.dumps(doc))
    return doc


def index_stale(roots: list[Path], *, now: Optional[float] = None) -> list[Path]:
    now = time.time() if now is None else now
    have = read_index().get("roots") or {}
    return [r for r in roots if now - float((have.get(str(r)) or {}).get("built") or 0) > INDEX_STALE_S]


def find_folders(query: str, *, limit: int = FIND_MAX) -> list[tuple[Path, str, list[str]]]:
    """Folders of the index whose path holds every word of *query* (any
    order, punctuation ignored), the shallowest first — an artist before its
    albums — each with up to 12 of its own subfolders' names."""
    words = _words(query)
    if not words:
        return []
    # an index kept from before may hold the owner's home as a root: never searched
    roots = {r: e for r, e in (read_index().get("roots") or {}).items() if not _holds_home(Path(r))}
    out = _find_folders(roots, words, limit, whole=True)
    # a word as a prefix ('chain' finds Chains) only when no folder holds it whole:
    # 'disco' must not bring every Discography and Disconnected (live 2026-10-25)
    return out or _find_folders(roots, words, limit, whole=False)


# Words a name is asked for with and filed without, or filed last: 'the beastie
# boys' is the folder Beastie Boys, 'guns and roses' is Guns 'N' Roses, 'the
# who' is Who, The (owner 2026-12-08: artists are sorted last name first).
FILLERS = frozenset({"the", "a", "an", "and", "n"})


def _core(words: list[str]) -> list[str]:
    """*words* without the fillers; all of them when nothing else is left (The The)."""
    return [w for w in words if w not in FILLERS] or words


def _find_folders(roots: dict, words: list[str], limit: int, *, whole: bool) -> list[tuple[Path, str, list[str]]]:
    hits: list[tuple[int, int, Path, str]] = []
    words = _core(words)
    asked = set(words)
    children: dict[str, list[str]] = {}
    for root, entry in roots.items():
        dirs = entry.get("dirs") or []
        matched: list[str] = []
        for rel in dirs:
            have = _words(rel)
            if all((w in have) if whole else any(t.startswith(w) for t in have) for w in words):
                matched.append(rel)
        matched.sort(key=lambda r: (r.count(os.sep), r.casefold()))
        kept: list[str] = []
        for rel in matched:
            if not any(rel.startswith(k + os.sep) for k in kept):
                kept.append(rel)
        for rel in kept:
            # the folder named exactly what was asked comes before one that only holds
            # the words: 'the who' is the artist, not a soundtrack with "who" in its name
            named = set(_core(_words(os.path.basename(rel)))) == asked
            hits.append((0 if named else 1, rel.count(os.sep), Path(root) / rel, rel))
        want = set(kept)
        for rel in dirs:
            parent = os.path.dirname(rel)
            if parent in want:
                children.setdefault(parent, []).append(os.path.basename(rel))
    hits.sort(key=lambda h: (h[0], h[1], h[3].casefold()))
    from xlii import library as collection_library

    policy = collection_library.load_air_policy()
    out = []
    for _rank, _depth, path, rel in hits:
        if policy is not None and not policy.folder_may_hold_on_air(path):
            continue
        out.append((path, rel, sorted(children.get(rel, []))[:12]))
        if len(out) >= limit:
            break
    return out


def library(desk: str) -> list[Path]:
    """What the request line may pick from (R4): the playing station's own
    setlist or folder, dj's setlists, and every track the ledger has played —
    the owner's music on this box, nothing else."""
    out: list[Path] = []
    st = read_state()
    if st is not None and st.get("from"):
        src = Path(str(st["from"]))
        out += tracks_from_m3u(src) if src.suffix.lower() in (".m3u", ".m3u8") else tracks_from_folder(src)
    lists = Path(desk or ".") / ".xlii" / "agents" / "dj" / "setlist"
    try:
        for m3u in sorted(lists.glob("*.m3u")):
            if not m3u.is_symlink():
                out += tracks_from_m3u(m3u)
    except OSError:
        pass
    out += [Path(r["track"]) for r in read_ledger()]
    seen, uniq = set(), []
    for p in out:
        if str(p) not in seen:
            seen.add(str(p))
            uniq.append(p)
    allowed, _refused = filter_on_air(uniq)
    return allowed[:TRACKS_MAX]


def find(query: str, desk: str, *, limit: int = FIND_MAX) -> list[tuple[Path, str]]:
    """What holds every word of *query*: dj's setlists by name (``(m3u,
    "setlist <name>")``), album folders by name (``(folder, "album <name>")``)
    and tracks by tags or file name (``(path, "Artist — Title")``)."""
    words = [w for w in (query or "").casefold().split() if w]
    if not words:
        return []
    hits: list[tuple[Path, str]] = []
    seen_hits: set[str] = set()
    from xlii import library as collection_library

    air_policy = collection_library.load_air_policy()
    lists = Path(desk or ".") / ".xlii" / "agents" / "dj" / "setlist"
    try:
        for m3u in sorted(lists.glob("*.m3u")):
            if all(w in m3u.stem.casefold() for w in words):
                if air_policy is not None:
                    raw_m3u = tracks_from_m3u(m3u)
                    if raw_m3u and not any(air_policy.check_path(t)[0] for t in raw_m3u):
                        continue
                hits.append((m3u, f"setlist {m3u.stem}"))
                seen_hits.add(str(m3u))
    except OSError:
        pass
    for path, rel, kids in find_folders(query):
        more = f" — holds {', '.join(kids)}" if kids else ""
        hits.append((path, f"folder {rel}{more}"))
        seen_hits.add(str(path))
    # Local collection catalog bridge (proposals/collection-library.md L0):
    # read-only lookup in <config>/library/catalog.sqlite with zero share opens.
    # Falls back silently when no catalog exists.
    try:
        from xlii import library as collection_library

        cat_hits = collection_library.radio_find_hits(query, limit=limit)
    except Exception:  # noqa: BLE001 — catalog bridge never breaks radio.find
        cat_hits = None
    if cat_hits:
        for path, label in cat_hits:
            key = str(path)
            if key not in seen_hits:
                seen_hits.add(key)
                hits.append((path, label))
            if len(hits) >= limit:
                return hits[:limit]
    tracks = library(desk)
    albums: dict[str, Path] = {}
    for p in tracks:
        albums.setdefault(str(p.parent), p.parent)
    for d in albums.values():
        if (all(w in _words(f"{d.parent.name} {d.name}") for w in words) and d.is_dir()
                and not any(str(d) == str(h[0]) or str(d).startswith(str(h[0]) + os.sep) for h in hits)):
            hits.append((d, f"album {d.name}"))
            seen_hits.add(str(d))
    # A track's tags come from the ledger when it has played (the station wrote
    # them there), with no file opened. One that has not is matched by its
    # names first; its file is opened for tags only while nothing has matched
    # yet (a folder, a setlist, a name) and only while FIND_TAGS_S lasts.
    # Opening every track took 170 s of one request on the owner's NAS (live
    # 2026-12-08: 435 played tracks, ~0.15 s each over SMB, more when cold).
    known = {str(r.get("track") or ""): (str(r.get("artist") or ""), str(r.get("title") or ""))
             for r in read_ledger()}
    opened_until = time.monotonic() + FIND_TAGS_S
    for p in tracks:
        if str(p) in seen_hits:
            continue
        names = f"{p.stem} {p.parent.name}".casefold()
        artist, title = known.get(str(p), ("", ""))
        label = ""
        if artist or title:
            hit = all(w in f"{artist} {title} {names}".casefold() for w in words)
            label = _title_line(artist, title, p)
        elif all(w in names for w in words):
            hit = True
        elif not hits and time.monotonic() < opened_until:
            artist, title = track_tags(p)
            hit = all(w in f"{artist} {title} {names}".casefold() for w in words)
            label = _title_line(artist, title, p)
        else:
            hit = False
        if hit and p.is_file():
            seen_hits.add(str(p))
            hits.append((p, label or track_title(p)))
        if len(hits) >= limit:
            break
    return hits[:limit]


def _title_line(artist: str, title: str, path: Path) -> str:
    """:func:`track_title`'s line from tags already in hand."""
    line = " ".join((f"{artist} — {title}" if artist and title else (title or path.stem)).split())
    return line if len(line) <= 160 else line[:159] + "…"


def track_meta(path: Path) -> tuple[str, str, float]:
    """``(artist, title, duration_s)`` from one open of *path* (``0.0`` when unknown)."""
    title = artist = ""
    duration_s = 0.0
    try:
        import mutagen

        f = mutagen.File(str(path), easy=True)
        if f is not None:
            if f.tags is not None:
                title = str((f.tags.get("title") or [""])[0])
                artist = str((f.tags.get("artist") or [""])[0])
            info = getattr(f, "info", None)
            raw_len = getattr(info, "length", 0.0) if info is not None else 0.0
            if raw_len and raw_len > 0:
                duration_s = float(raw_len)
    except Exception:  # noqa: BLE001 — no mutagen, or a file it cannot read
        pass
    return " ".join(artist.split())[:120], " ".join(title.split())[:160], duration_s


def track_tags(path: Path) -> tuple[str, str]:
    """``(artist, title)`` from the file's own tags, '' where there is none."""
    artist, title, _ = track_meta(path)
    return artist, title


def _artist_of(path: Path, rows_by_track: dict[str, dict]) -> str:
    row = rows_by_track.get(str(path))
    if row is not None and "artist" in row:
        # the ledger's row is the file's own tags as the station read them, '' when it has
        # no artist tag: an untagged track was opened again for each like (84 of them, 0.15 s
        # each on the owner's share, 12.6 of a like's 13.2 s, measured 2026-12-11)
        return str(row["artist"] or "")
    return track_tags(path)[0]


@dataclass
class Liked:
    seed: str                          # what was asked, as read: an artist, a track, a setlist
    artists: list[str]
    tracks: list[Path]
    left_out: list[tuple[Path, int]]   # skipped early this often this week
    pool: int                          # tracks looked at


def like(item: str, desk: str, *, folder: str = "", now: Optional[float] = None,
         rows: Optional[list[dict[str, Any]]] = None, limit: int = LIKE_MAX) -> Liked:
    """A setlist like *item* — a setlist, a track or an artist — from the
    ledger's tracks, *folder*'s and the setlist's own, by the tags: the same
    artists, most played through first, never a track skipped in its first
    30 s three times this week. Plays nothing and writes nothing."""
    now = time.time() if now is None else now
    rows = read_ledger() if rows is None else rows
    by_track: dict[str, dict] = {}
    for r in rows:
        by_track[r["track"]] = r
    pool: list[Path] = [Path(t) for t in by_track]
    seed_tracks: list[Path] = []
    raw = (item or "").strip()
    if not raw:
        raise ValueError("like= is a setlist, a track or an artist")
    lst = resolve_list(raw, desk)
    if lst.is_file() and not lst.is_symlink():
        raw_seed = tracks_from_m3u(lst)
        seed_tracks, seed_refused = filter_on_air(raw_seed)
        if raw_seed and not seed_tracks and seed_refused:
            raise ValueError(seed_refused[0][1])
        seed = f"the setlist {lst.stem}"
    else:
        p = Path(os.path.expanduser(raw))
        if not p.is_absolute() and desk:
            p = Path(desk) / p
        if p.is_file() and _playable(p):
            ok_air, air_why = path_on_air(p)
            if not ok_air:
                raise ValueError(air_why)
            seed_tracks, seed = [p], f"the track {track_title(p)}"
        else:
            seed = f"the artist {raw}"
    if folder:
        f_allowed, f_refused = folder_tracks_for_station(Path(os.path.expanduser(folder)))
        if not f_allowed and f_refused:
            raise ValueError(f_refused[0][1])
        pool += f_allowed
    pool, _pool_refused = filter_on_air(pool)
    pool += seed_tracks
    seen, uniq = set(), []
    for p in pool:
        key = str(p)
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    uniq = uniq[:TRACKS_MAX]
    if seed_tracks:
        artists = sorted({a for a in (_artist_of(p, by_track) for p in seed_tracks) if a}, key=str.casefold)
    else:
        artists = [raw]
    want = {a.casefold() for a in artists}
    # Local collection catalog bridge (proposals/collection-library.md L0):
    # union matching catalog tracks without opening them for tags over SMB.
    cat_matched: set[str] = set()
    try:
        from xlii import library as collection_library

        cat_tracks = collection_library.radio_like_tracks(artists, limit=TRACKS_MAX)
    except Exception:  # noqa: BLE001 — catalog bridge never breaks radio.like
        cat_tracks = None
    if cat_tracks:
        for p in cat_tracks:
            key = str(p)
            cat_matched.add(key)
            if key not in seen and len(uniq) < TRACKS_MAX:
                seen.add(key)
                uniq.append(p)
    # whether a track is still there is asked of the picked ones only: asked of every
    # ledger track first, a like took 20.7 s on the owner's share (1,301 tracks, measured
    # 2026-12-11), past the 20 s the phone's remote waits for a button.
    # With a catalog the picked ones can be every track an artist has (up to TRACKS_MAX), and
    # the answer is `limit` of them. So they are put in order first, with no look at the
    # share, and "is it still there" is asked going down that order until the setlist is
    # full, and of the few left out for early skips. The setlist is the same one.
    matched = [p for p in uniq
               if p in seed_tracks or str(p) in cat_matched or _artist_of(p, by_track).casefold() in want]
    skips = early_skips(rows, now)
    left_out = [(p, skips[str(p)]) for p in matched if skips.get(str(p), 0) >= EARLY_SKIPS and p.is_file()]
    played = {}
    for r in rows:
        if r.get("how") == "played":
            played[r["track"]] = played.get(r["track"], 0) + 1
    in_order = [p for p in matched if skips.get(str(p), 0) < EARLY_SKIPS]
    in_order.sort(key=lambda p: (p not in seed_tracks[:1], -played.get(str(p), 0), str(p).casefold()))
    kept: list[Path] = []
    for p in in_order:
        if len(kept) >= limit:
            break
        if p.is_file():
            kept.append(p)
    return Liked(seed=seed, artists=artists, tracks=kept, left_out=left_out, pool=len(uniq))


# --------------------------------------------------------------------------- #
#  who may listen
# --------------------------------------------------------------------------- #

def admit(ip: str, s: Settings, status: Any) -> tuple[bool, str]:
    """``(let in, who or why not)`` for a caller at *ip*. Loopback is this box;
    a tailnet caller is the status peer that owns the address."""
    ip = (ip or "").strip()
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    if ip in (LOOPBACK, "::1"):
        return True, "this box"
    if status is None or not getattr(status, "up", False):
        return False, "no tailnet here"
    if ip in getattr(status, "addrs", ()):
        return True, "this box"
    peer = next((p for p in status.peers if ip in p.addrs), None)
    if peer is None:
        return False, f"{ip} is not on the tailnet"
    names = set(peer.identities()) | ({peer.user.lower()} if peer.user else set())
    who = peer.node_name or peer.dns_name or ip
    # deny also matches the self-reported hostname (a refusal); allow never does (security audit S7)
    if (names | set(peer.lookup_names())) & set(s.deny):
        return False, f"{who} is on radio.deny"
    if names & set(s.allow):
        return True, who
    if peer.sharee:
        return False, f"{who} is shared in from another tailnet — add it to radio.allow"
    if s.only_mine and peer.user_id != getattr(status, "user_id", ""):
        return False, f"{who} is not one of your devices (radio.only_mine)"
    return True, who


def is_owner(ip: str, status: Any) -> bool:
    """True when the caller at *ip* is one of the owner's own devices: this
    box, or a tailnet peer of the owner's own user that is not shared in.
    Only the owner's devices press Next on the page (R2)."""
    ip = (ip or "").strip()
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    if ip in (LOOPBACK, "::1"):
        return True
    if status is None or not getattr(status, "up", False):
        return False
    if ip in getattr(status, "addrs", ()):
        return True
    mine = str(getattr(status, "user_id", "") or "")
    peer = next((p for p in status.peers if ip in p.addrs), None)
    return bool(peer is not None and mine and peer.user_id == mine and not peer.sharee)


def host_names(binds: list[str], status: Any) -> set[str]:
    """The names a page's request may carry in ``Host``: the station's own
    addresses, ``localhost`` and the box's tailnet names — so a page served
    under another name (a rebinding trick) reads nothing and skips nothing."""
    out = {b.lower() for b in binds} | {"localhost"}
    if status is not None and getattr(status, "up", False):
        for raw in (getattr(status, "dns_name", ""), getattr(status, "node_name", "")):
            name = str(raw or "").strip().rstrip(".").lower()
            if name:
                out.add(name)
                out.add(name.split(".", 1)[0])
        out |= {str(a).lower() for a in getattr(status, "addrs", ())}
    return out


def _host_only(value: str) -> str:
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[1:].split("]", 1)[0]
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


# --------------------------------------------------------------------------- #
#  the station
# --------------------------------------------------------------------------- #

def encoder_argv(track: Path) -> list[str]:
    """One track at real time into MP3 on stdout. MP3 frames stand alone, so
    one encode after another is one stream to a player."""
    import shutil

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file",
            "-re", "-i", str(track), "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "44100",
            "-c:a", "libmp3lame", "-b:a", BITRATE, "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "pipe:1"]


def state_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "radio"


def state_path() -> Path:
    return state_dir() / "station.json"


def station_face_path() -> Path:
    return state_dir() / STATION_FACE_FILE


def _shorten_tailscale_ip(ip: str) -> str:
    """Shorten a Tailscale IPv4 (100.64.0.0/10) like an FM dial spot:
    ``100.80.x.x`` -> ``"100.8 TS"``, ``100.101.x.x`` -> ``"100.1 TS"``.
    Returns ``""`` when *ip* is not a Tailscale CGNAT IPv4."""
    raw = str(ip or "").strip()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    parts = raw.split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return ""
    nums = [int(p) for p in parts]
    if any(n < 0 or n > 255 for n in nums):
        return ""
    if nums[0] != 100 or not (64 <= nums[1] <= 127):
        return ""
    return f"{nums[0]}.{parts[1][0]} TS"


def station_default_name(*, status: Any = None, binds: Optional[list[str]] = None) -> str:
    """Default station ident: the box's shortened Tailscale address + ``TS``
    (e.g. ``100.80.x.x`` -> ``"100.8 TS"``), else ``"xlii radio"``."""
    for host in binds or ():
        short = _shorten_tailscale_ip(str(host))
        if short:
            return short
    st = status
    if st is None:
        try:
            from xlii import tailnet

            st = tailnet.self_status()
        except Exception:  # noqa: BLE001 — offline or missing tailscaled
            st = None
    if st is not None and getattr(st, "up", False):
        short = _shorten_tailscale_ip(getattr(st, "ipv4", ""))
        if short:
            return short
        for addr in getattr(st, "addrs", ()):
            short = _shorten_tailscale_ip(str(addr))
            if short:
                return short
    return STATION_DEFAULT_FALLBACK


def _clean_station_name(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    # not a control character, and not half of a pair: JSON carries an unpaired
    # surrogate ("\ud83d") and UTF-8 cannot write one, so the station's log and
    # dj's prompt both failed on a name that held it, at every break
    stripped = "".join(" " if ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in raw)
    return " ".join(stripped.split())[:STATION_NAME_MAX]


def _normalize_station_face(raw: Any) -> dict[str, Any]:
    doc = raw if isinstance(raw, dict) else {}
    on_the = doc.get("on_the")
    if not (isinstance(on_the, int) and not isinstance(on_the, bool) and 0 <= on_the <= 9):
        on_the = STATION_ON_THE_DEFAULT
    return {
        "name": _clean_station_name(doc.get("name")),
        "news": doc.get("news") is True,
        "weather": doc.get("weather") is True,
        "on_the": on_the,
    }


def read_station_face() -> dict[str, Any]:
    """Persistent station face settings (name, news, weather, on_the).
    Reads ``<config>/radio/station_face.json``; falls back to optional
    ``config.json`` ``radio.station`` defaults when no face file exists."""
    path = station_face_path()
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(got, dict):
            return _normalize_station_face(got)
    except (OSError, ValueError):
        pass
    try:
        from xlii.config import GlobalConfig

        cfg_radio = getattr(GlobalConfig.load(), "radio", None)
        if isinstance(cfg_radio, dict) and isinstance(cfg_radio.get("station"), dict):
            return _normalize_station_face(cfg_radio["station"])
    except Exception:  # noqa: BLE001 — unreadable config falls back to defaults
        pass
    return _normalize_station_face({})


def write_station_face(face: dict[str, Any]) -> dict[str, Any]:
    """Atomically persist *face* under ``<config>/radio/station_face.json`` (0600)."""
    from xlii.atomicio import write_text_atomic

    clean = _normalize_station_face(face)
    state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    path = station_face_path()
    write_text_atomic(path, json.dumps(clean, indent=1) + "\n")
    os.chmod(path, 0o600)
    return clean


def _clean_not_yet_line(raw: Any, fallback: str) -> str:
    if isinstance(raw, str):
        stripped = "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else " " for ch in raw)
        cleaned = " ".join(stripped.split())[:STATION_NOT_YET_MAX]
        if cleaned:
            return cleaned
    return fallback[:STATION_NOT_YET_MAX]


def station_not_yet(*, news: bool, weather: bool) -> dict[str, str]:
    """Why a switched-on station kind is not airing yet (speak-easy #49).
    Includes a key ONLY while its switch is on; always a real non-blank line
    (<= 120 chars) with nothing private. ``news`` drops out once the daemon's
    public RSS news pool holds fresh headlines."""
    out: dict[str, str] = {}
    if news:
        try:
            from xlii.radio_news import news_not_yet_reason

            why_news = news_not_yet_reason()
        except Exception:  # noqa: BLE001 — unreadable pool stays honest
            why_news = STATION_NOT_YET_NEWS
        if why_news:
            out["news"] = _clean_not_yet_line(why_news, STATION_NOT_YET_NEWS)
    if weather:
        try:
            from xlii.pool_sources import weather_not_yet_reason

            why_weather = weather_not_yet_reason()
        except Exception:  # noqa: BLE001 — unreadable pool stays honest
            why_weather = STATION_NOT_YET_WEATHER
        if why_weather:
            out["weather"] = _clean_not_yet_line(why_weather, STATION_NOT_YET_WEATHER)
    return out


def station_wire(*, status: Any = None, binds: Optional[list[str]] = None,
                 face: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Wire-safe ``station`` block for WebXDC, ``/status`` and ``/now``."""
    f = read_station_face() if face is None else _normalize_station_face(face)
    not_yet = station_not_yet(news=f["news"], weather=f["weather"])
    doc: dict[str, Any] = {
        "name": f["name"],
        "default": station_default_name(status=status, binds=binds),
        "news": f["news"],
        "weather": f["weather"],
        "on_the": f["on_the"],
    }
    if not_yet:
        doc["not_yet"] = not_yet
    return doc


def station_display_name(wire: dict[str, Any]) -> str:
    """Effective on-air station ident: the custom name when set, else the default."""
    return str(wire.get("name") or "").strip() or str(wire.get("default") or STATION_DEFAULT_FALLBACK)


def _station_honest_caveat(news: bool, weather: bool) -> str:
    missing: list[str] = []
    if news:
        try:
            from xlii.radio_news import news_not_yet_reason

            why_news = news_not_yet_reason()
        except Exception:  # noqa: BLE001
            why_news = STATION_NOT_YET_NEWS
        if why_news:
            missing.append("no public news feeds" if why_news == STATION_NOT_YET_NEWS else "no fresh headlines in the pool yet")
    if weather:
        try:
            from xlii.pool_sources import weather_not_yet_reason

            why_weather = weather_not_yet_reason()
        except Exception:  # noqa: BLE001
            why_weather = STATION_NOT_YET_WEATHER
        if why_weather:
            missing.append(
                "no public station weather location"
                if why_weather == STATION_NOT_YET_WEATHER
                else "no fresh weather reading in the pool yet"
            )
    if not missing:
        return ""
    joined = " and ".join(missing)
    return f"{joined} wired to the station yet, so nothing will read on air until configured"


def _station_schedule_label(on_the: int) -> str:
    return f"on the {on_the}s (:{on_the:02d}, :{10 + on_the:02d}, :{20 + on_the:02d} …)"


def update_station_face(
    *,
    name: Any = _UNSET,
    news: Any = _UNSET,
    weather: Any = _UNSET,
    on_the: Any = _UNSET,
    status: Any = None,
    binds: Optional[list[str]] = None,
) -> tuple[dict[str, Any], str]:
    """Validate, persist, and summarize an update to the station face.
    Raises :class:`ValueError` on invalid types or ranges without mutating disk."""
    cur = read_station_face()
    nxt = dict(cur)
    changed: list[str] = []

    if name is not _UNSET:
        if not isinstance(name, str):
            raise ValueError("station name must be text")
        nxt["name"] = _clean_station_name(name)
        changed.append("name")

    if news is not _UNSET:
        if not isinstance(news, bool):
            raise ValueError("news must be true or false")
        nxt["news"] = news
        changed.append("news")

    if weather is not _UNSET:
        if not isinstance(weather, bool):
            raise ValueError("weather must be true or false")
        nxt["weather"] = weather
        changed.append("weather")

    if on_the is not _UNSET:
        if not isinstance(on_the, int) or isinstance(on_the, bool) or not (0 <= on_the <= 9):
            raise ValueError("on_the must be an integer from 0 to 9")
        nxt["on_the"] = on_the
        changed.append("on_the")

    saved = write_station_face(nxt) if changed else cur
    wire = station_wire(status=status, binds=binds, face=saved)

    if not changed:
        ident = station_display_name(wire)
        sw = f"news {'on' if wire['news'] else 'off'}, weather {'on' if wire['weather'] else 'off'}"
        line = f"station {ident} · {sw} · {_station_schedule_label(wire['on_the'])}"
        caveat = _station_honest_caveat(wire["news"], wire["weather"])
        return wire, f"{line} — {caveat}" if caveat else line

    bits: list[str] = []
    caveat_news = False
    caveat_weather = False
    if "name" in changed:
        if wire["name"]:
            bits.append(f"station named {wire['name']}")
        else:
            bits.append(f"station name reset to default ({wire['default']})")
    if "news" in changed:
        if wire["news"]:
            bits.append(f"news on (on the {wire['on_the']}s)")
            caveat_news = True
        else:
            bits.append("news off")
    if "weather" in changed:
        if wire["weather"]:
            bits.append(f"weather on (on the {wire['on_the']}s)")
            caveat_weather = True
        else:
            bits.append("weather off")
    if "on_the" in changed:
        bits.append(f"news & weather {_station_schedule_label(wire['on_the'])}")
        if wire["news"]:
            caveat_news = True
        if wire["weather"]:
            caveat_weather = True

    line = " · ".join(bits)
    caveat = _station_honest_caveat(caveat_news, caveat_weather)
    return wire, f"{line} — {caveat}" if caveat else line


@dataclass
class Listener:
    who: str
    conn: socket.socket
    chunks: "queue.Queue[Optional[bytes]]" = field(default_factory=lambda: queue.Queue(LISTENER_CHUNKS))
    since: float = field(default_factory=time.time)


class Station:
    """The encoder loop, the listeners and the doors. ``encoder`` and
    ``status`` are seams (tests: a fake encoder, a fake tailnet)."""

    def __init__(self, tracks: list[Path], s: Settings, *, source: str = "",
                 encoder: Callable[[Path], list[str]] = encoder_argv,
                 status: Callable[[], Any] = lambda: None,
                 dark: Callable[[], bool] = lambda: False,
                 binds: Optional[list[str]] = None, log: Callable[[str], None] = lambda line: None,
                 ledger: Callable[[dict], None] = lambda row: None,
                 ask_dj: Optional[Callable[[str, str], str]] = None,
                 hear: Optional[Callable[[Path], str]] = None, tls: Any = None,
                 speak: Optional[Callable[[str, Path], Path]] = None, talk_only: bool = False,
                 make_interlude: Optional[Callable[[Any], str]] = None,
                 interlude_ledger: Optional[Callable[[dict], None]] = None,
                 rng: Optional[random.Random] = None,
                 interlude_join_s: float = 1.5,
                 voice_loader: Optional[Callable[[], Any]] = None,
                 can_speak: Optional[Callable[..., tuple[bool, str]]] = None) -> None:
        from xlii.radio_interlude import InterludeScheduler, config_of as interlude_config_of

        self.log = log
        allowed_tracks, refused_tracks = filter_on_air(list(tracks))
        if refused_tracks:
            self.log(f"left out {len(refused_tracks)} off-air track(s): {refused_tracks[0][1]}")
        self.tracks = allowed_tracks
        self.s = s
        self.source = source
        self.encoder = encoder
        self.status = status
        self.dark = dark
        self.ledger = ledger              # R3: each play's row, written by this process only
        self.ask_dj = ask_dj              # R4: (request, who) → dj's one line, a narrow turn
        self.hear = hear                  # R5: a recorded clip → its words (speech-to-text)
        self.tls = tls                    # R5: an ssl.SSLContext with the tailnet's certificate, or None
        self.tls_port = 0
        self.tls_socks: list[socket.socket] = []
        self.speak = speak                # R6: (line, dest) → an MP3 (xai) or WAV (gemini) of it, on the radio.voice engine
        self.can_speak = can_speak if can_speak is not None else (can_speak_line if speak is speak_line else None)
        self._voice_loader = voice_loader
        self._logged_voice_fallbacks: set[str] = set()
        self.talk_only = talk_only        # R6: walkie-talkie — the doors with no music
        self.make_interlude = make_interlude
        self.interlude_ledger = interlude_ledger or (lambda row: None)
        self.interludes = InterludeScheduler(interlude_config_of(s.interlude), rng=rng)
        self.interlude_join_s = max(0.0, float(interlude_join_s))
        self._interlude_lock = threading.Lock()
        self._interlude_busy = False
        self._interlude_seq = 0
        self._interlude_thread: Optional[threading.Thread] = None
        self._ready_interlude: Optional[tuple[str, Path, Any, str]] = None
        self._cap_floor: Optional[tuple[str, str, int]] = None
        self.spoken: dict[str, Path] = {} # who → the MP3 of their last reply
        self.breaks: set[str] = set()     # on-air breaks: files the ledger never counts
        self.breaking = False
        self.switching = False            # a switch cut the track: no skip in the ledger
        self.replies_n = 0
        self.asking = threading.Lock()    # one request at a time
        self.asks: dict[str, "collections.deque[float]"] = {}
        self.replies: dict[str, dict[str, Any]] = {}   # the last exchange, per asking device
        self.listeners: dict[int, Listener] = {}
        self.lock = threading.Lock()
        self.upnext: "collections.deque[Path]" = collections.deque()
        self.title = ""
        self.token = ""                   # the control door's key (the state file holds it)
        self.skip = threading.Event()
        self.played = 0                   # how far round the list the rotation is
        self.stopping = threading.Event()
        self.current: Optional[Path] = None
        self.track_started = 0.0
        self.encodes = 0
        self.proc: Optional[subprocess.Popen] = None
        self.socks: list[socket.socket] = []
        self.started = time.time()
        self.idle_since = time.time()
        self.binds = binds if binds is not None else self._binds()
        self.port = s.port
        self._station_face: dict[str, Any] = read_station_face()

    def station_wire(self) -> dict[str, Any]:
        with self.lock:
            face = dict(self._station_face)
        return station_wire(status=self.status(), binds=self.binds, face=face)

    def set_station_face(self, face: dict[str, Any]) -> dict[str, Any]:
        clean = _normalize_station_face(face)
        with self.lock:
            self._station_face = clean
        wire = station_wire(status=self.status(), binds=self.binds, face=clean)
        self.log(f"station: {station_display_name(wire)} · news={'on' if wire['news'] else 'off'} · "
                 f"weather={'on' if wire['weather'] else 'off'} · on_the={wire['on_the']}")
        return wire

    # -- doors --------------------------------------------------------------
    def _binds(self) -> list[str]:
        st = self.status()
        out = [LOOPBACK]
        if st is not None and getattr(st, "up", False) and getattr(st, "ipv4", ""):
            out.append(st.ipv4)
        return out

    def open(self) -> None:
        """Bind every door now, so a busy port is said before anything plays."""
        for host in self.binds:
            sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sk.bind((host, self.port))
            except OSError as e:
                sk.close()
                self.close()
                raise OSError(f"cannot listen on {host}:{self.port}: {e.strerror or e}") from None
            if self.port == 0:
                self.port = sk.getsockname()[1]
            sk.listen(16)
            self.socks.append(sk)
        if self.tls is not None:
            want = self.port + HTTPS_PORT_OFFSET if self.s.port else 0
            for host in self.binds:
                sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sk.bind((host, self.tls_port or want))
                except OSError as e:
                    sk.close()
                    self.log(f"no https door on {host}:{self.tls_port or want}: {e.strerror or e} — the mic needs it")
                    continue
                self.tls_port = sk.getsockname()[1]
                sk.listen(16)
                self.tls_socks.append(sk)

    def close(self) -> None:
        for sk in self.tls_socks:
            try:
                sk.close()
            except OSError:
                pass
        self.tls_socks = []
        for sk in self.socks:
            try:
                sk.close()
            except OSError:
                pass
        self.socks = []

    # -- run ----------------------------------------------------------------
    def run(self) -> None:
        threads = [threading.Thread(target=self._accept, args=(sk,), daemon=True) for sk in self.socks]
        threads += [threading.Thread(target=self._accept, args=(sk, True), daemon=True) for sk in self.tls_socks]
        threads.append(threading.Thread(target=self._play, daemon=True))
        for t in threads:
            t.start()
        try:
            while not self.stopping.wait(1.0):
                if self.dark():
                    self.log("the house went dark — the station stops")
                    break
                with self.lock:
                    empty = not self.listeners
                    if not empty:
                        self.idle_since = time.time()
                if empty and time.time() - self.idle_since > self.s.idle_minutes * 60:
                    self.log(f"no listener for {self.s.idle_minutes:g} minutes — the station stops")
                    break
        finally:
            self.stop()

    def stop(self) -> None:
        self.stopping.set()
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
        self.close()
        with self.lock:
            gone = list(self.listeners.values())
            self.listeners.clear()
        for li in gone:
            try:
                li.chunks.put_nowait(None)
            except queue.Full:
                pass

    def _peek_next_music(self) -> Optional[Path]:
        with self.lock:
            for p in self.upnext:
                if str(p) not in self.breaks:
                    return p
            if self.tracks:
                return self.tracks[self.played % len(self.tracks)]
        return None

    def _discard_ready_interlude(self) -> None:
        with self._interlude_lock:
            self._ready_interlude = None

    def _check_can_speak(self, voice: Any, *, chars: int, now_ts: float) -> tuple[bool, str]:
        fn = self.can_speak
        if fn is None:
            return True, ""
        import inspect

        params = inspect.signature(fn).parameters
        kw: dict[str, Any] = {}
        if "chars" in params:
            kw["chars"] = chars
        if "now" in params:
            kw["now"] = now_ts
        return fn(voice, **kw)

    def _maybe_prepare_interlude(self, track: Path) -> None:
        """Pre-buffer a spoken interlude in the background while *track* plays,
        so it slides cleanly between tracks without ever cutting the song."""
        if self.talk_only or self.stopping.is_set() or str(track) in self.breaks:
            return
        if self.make_interlude is None or self.speak is None:
            return
        with self._interlude_lock:
            if self._interlude_busy:
                return
            if self._ready_interlude is not None and self._ready_interlude[0] == str(track):
                return
            v = self.voice()
            if not v.makes_files:
                if self.interludes.should_prepare():
                    reason = (f"radio.voice.engine is {v.engine!r} "
                              "(set radio.voice.engine to xai, gemini, or elevenlabs for on-air breaks)")
                    if self.interludes.record_error(reason):
                        self.log(f"live-dj interlude skipped: {reason}")
                return
            now_ts = time.time()
            if not self.interludes.should_prepare(now_ts):
                return
            if self.can_speak is not None:
                from xlii.voices import _utc_day

                min_chars = 1
                today = _utc_day(now_ts)
                if self._cap_floor is not None:
                    f_day, f_eng, f_chars = self._cap_floor
                    if f_day == today and f_eng == v.engine:
                        min_chars = max(1, f_chars)
                    else:
                        self._cap_floor = None
                try:
                    ok, why = self._check_can_speak(v, chars=min_chars, now_ts=now_ts)
                except Exception as e:  # noqa: BLE001 — fail closed before burning a DJ turn
                    ok, why = False, str(e) or type(e).__name__
                if not ok:
                    reason = why or f"radio.voice ({v.engine}) cannot speak right now"
                    if self.interludes.record_error(reason):
                        self.log(f"live-dj interlude skipped: {reason}")
                    return
            nxt = self._peek_next_music()
            p_art, p_title, p_dur = track_meta(track)
            n_art, n_title = track_tags(nxt) if nxt is not None else ("", "")
            elapsed = max(0.0, now_ts - self.track_started) if self.track_started else 0.0
            air_at = now_ts + max(0.0, p_dur - elapsed) if p_dur > 0 else 0.0
            wire = self.station_wire()
            news_lines: tuple[str, ...] = ()
            news_ids: tuple[str, ...] = ()
            weather_line = ""
            if (air_at > 0 and self.interludes.should_prepare(now_ts)
                    and (wire.get("news") is True or wire.get("weather") is True)):
                from xlii.radio_interlude import on_the_window

                if on_the_window(air_at, int(wire.get("on_the", STATION_ON_THE_DEFAULT))):
                    if wire.get("news") is True and self.interludes.news_due(now_ts):
                        from xlii.radio_news import format_headline_line, pick_headlines

                        picked = pick_headlines(limit=4, now=now_ts, mark_used=False)
                        if picked:
                            news_lines = tuple(format_headline_line(h) for h in picked)
                            news_ids = tuple(str(h.get("id") or "") for h in picked if h.get("id"))
                    if wire.get("weather") is True:
                        try:
                            from xlii.pool_sources import format_dj_weather_line, fresh_weather

                            weather_line = format_dj_weather_line(fresh_weather(now=now_ts))
                        except Exception:  # noqa: BLE001 — unreadable weather never blocks a break
                            weather_line = ""
            recap: tuple[str, ...] = ()
            if self.interludes.should_prepare(now_ts) and self.interludes.recap_due(now_ts):
                from xlii.radio_interlude import hour_recap_tracks

                recap = tuple(hour_recap_tracks(read_ledger(), now=now_ts, exclude_track=str(track)))
            cue = self.interludes.plan_cue(
                prev_track=track, prev_artist=p_art, prev_title=p_title or track.stem,
                next_track=nxt, next_artist=n_art, next_title=(n_title or nxt.stem) if nxt else "",
                source=self.source, now=now_ts, air_at=air_at,
                station_name=station_display_name(wire),
                news_headlines=news_lines,
                news_headline_ids=news_ids,
                hour_recap=recap,
                weather=weather_line,
                tone=str(getattr(v, "tone", "") or ""),
                allow_speech_tags=(v.engine == "xai"),
            )
            if cue is None:
                return
            self._interlude_busy = True
            self._interlude_seq += 1
            seq = self._interlude_seq

        def _prep() -> None:
            from xlii.radio_interlude import INTERLUDE_DIR, agent_sentinel, clean_spoken_copy
            from xlii.voices import strip_speech_tags

            cur_voice = v
            plain_line = ""
            try:
                raw_line = self.make_interlude(cue) if self.make_interlude is not None else ""
                cur_voice = self.voice()
                spoken_line = clean_spoken_copy(raw_line, keep_xai_tags=(cur_voice.engine == "xai"))
                # what is kept and shown is what is spoken, less its tags: one cut at the length cap, not two
                plain_line = strip_speech_tags(spoken_line)
                if self.stopping.is_set():
                    return
                if not plain_line:
                    reason = "dj returned empty interlude copy"
                    with self._interlude_lock:
                        self.interludes.record_error(reason)
                    self.log(f"live-dj interlude skipped: {reason}")
                    return
                notice = agent_sentinel(raw_line) or agent_sentinel(plain_line)
                if notice:
                    reason = f"dj interlude stopped before speaking: {notice}"
                    with self._interlude_lock:
                        self.interludes.record_error(reason)
                    self.log(f"live-dj interlude skipped: {reason}")
                    return
                sfx = cur_voice.suffix or ".mp3"
                dest = state_dir() / INTERLUDE_DIR / f"break-{os.getpid()}-{int(time.time())}-{seq}{sfx}"
                clip = self.speak(spoken_line, dest) if self.speak is not None else None
                if self.stopping.is_set():
                    return
                if clip is None:
                    reason = "voice engine returned no audio clip"
                    with self._interlude_lock:
                        self.interludes.record_error(reason)
                    self.log(f"live-dj interlude skipped: {reason}")
                    return
                stored = False
                with self._interlude_lock:
                    self._cap_floor = None
                    if str(self.current or "") == str(track) and not self.skip.is_set():
                        self._ready_interlude = (str(track), clip, cue, plain_line)
                        stored = True
                if stored:
                    self.log(f"live-dj break ready ({cue.angle}, ~{cue.target_s}s) — plays after current track")
                else:
                    self.log(f"live-dj break discarded ({cue.angle}): current track already changed or skipped")
            except Exception as e:  # noqa: BLE001 — an interlude miss never stops the music
                with self._interlude_lock:
                    if getattr(e, "cap_reached", False):
                        from xlii.voices import _utc_day

                        today = _utc_day(time.time())
                        needed = max(1, len(plain_line))
                        if (self._cap_floor is None
                                or self._cap_floor[0] != today
                                or self._cap_floor[1] != cur_voice.engine):
                            self._cap_floor = (today, cur_voice.engine, needed)
                        else:
                            self._cap_floor = (today, cur_voice.engine, min(self._cap_floor[2], needed))
                    self.interludes.record_error(str(e))
                self.log(f"live-dj interlude skipped: {e}")
            finally:
                with self._interlude_lock:
                    self._interlude_busy = False

        t = threading.Thread(target=_prep, name="radio-interlude", daemon=True)
        with self._interlude_lock:
            self._interlude_thread = t
        t.start()

    def _take_ready_interlude(self, track: Path) -> Optional[tuple[Path, Any, str]]:
        with self._interlude_lock:
            t = self._interlude_thread
        if t is not None and t.is_alive() and self.interlude_join_s > 0 and not self.stopping.is_set() and not self.skip.is_set():
            t.join(timeout=self.interlude_join_s)
        with self._interlude_lock:
            ready = self._ready_interlude
            self._ready_interlude = None
        if ready is None or ready[0] != str(track):
            return None
        return ready[1], ready[2], ready[3]

    def _live_dj_status(self) -> dict[str, Any]:
        with self._interlude_lock:
            st = self.interludes.status_dict()
            ready = self._ready_interlude is not None and self._ready_interlude[0] == str(self.current or "")
            busy = self._interlude_busy
        if ready:
            st["break_queued"] = True
        st["break_ready"] = ready
        st["break_building"] = busy
        return st

    def configure_live_dj(self, *, mode: Any = "", songs: Any = "", length: Any = "", vibe: Any = "",
                          max_per_hour: Any = None, shuffle_on_loop: Any = None) -> dict[str, Any]:
        """Update Live-DJ interlude settings on a running station."""
        from xlii.radio_interlude import apply_overrides

        new_cfg = apply_overrides(
            self.interludes.config,
            mode=mode, songs=songs, length=length, vibe=vibe,
            max_per_hour=max_per_hour, shuffle_on_loop=shuffle_on_loop,
        )
        with self._interlude_lock:
            self.interludes.configure(new_cfg)
            if not new_cfg.enabled:
                self._ready_interlude = None
        cur = self.current
        if new_cfg.enabled and cur is not None:
            self._maybe_prepare_interlude(cur)
        self.log(f"live-dj: {'on' if new_cfg.enabled else 'off'} · songs={new_cfg.songs_label} · "
                 f"length={new_cfg.length_label} · vibe={new_cfg.vibe}")
        return self._live_dj_status()

    def request_break_next(self) -> dict[str, Any]:
        """Queue a fresh spoken interlude right after the current music track."""
        with self._interlude_lock:
            self.interludes.request_break_next()
        cur = self.current
        if cur is not None:
            self._maybe_prepare_interlude(cur)
        self.log("live-dj: break queued after current track")
        return self._live_dj_status()

    def _play(self) -> None:
        """Each track through its own encoder, in order, round and round."""
        from xlii.radio_interlude import reshuffle_tracks

        failures = 0
        while not self.stopping.is_set() and (self.tracks or self.upnext):
            with self.lock:
                queued = self.upnext.popleft() if self.upnext else None
                if queued is None and self.tracks:
                    if (self.played >= len(self.tracks) and len(self.tracks) > 1
                            and self.interludes.config.enabled and self.interludes.config.shuffle_on_loop):
                        self.tracks = reshuffle_tracks(self.tracks, last_track=self.current, rng=self.interludes.rng)
                        self.played = 0
                    track = self.tracks[self.played % len(self.tracks)]
                    self.played += 1
                else:
                    track = queued
            if track is None:
                break
            is_break = str(track) in self.breaks
            if not is_break:
                ok_air, air_why = path_on_air(track)
                if not ok_air:
                    self.log(f"skipped off-air track: {air_why}")
                    failures += 1
                    if failures >= min(max(len(self.tracks), 1), 5):
                        self.log("no on-air track left — the station stops")
                        self.stopping.set()
                    continue
            self.skip.clear()
            self.current, self.track_started = track, time.time()
            self.title = "dj break" if is_break else track_title(track)
            self.log(f"on: {self.title}")
            if not is_break:
                self._maybe_prepare_interlude(track)
            try:
                self.proc = subprocess.Popen(self.encoder(track), stdin=subprocess.DEVNULL,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except OSError as e:
                self.log(f"cannot start the encoder: {e}")
                break
            self.encodes += 1
            if self.skip.is_set():
                self.proc.terminate()             # next came while this track was starting: it still skips
            sent = 0
            assert self.proc.stdout is not None
            while not self.stopping.is_set():
                chunk = self.proc.stdout.read(CHUNK)
                if not chunk:
                    break
                sent += len(chunk)
                self._broadcast(chunk)
            self.proc.wait()
            self._ledger_row(track, by_hand=queued is not None, sent=sent)
            if self.skip.is_set():
                if not is_break:
                    self._discard_ready_interlude()
                    with self._interlude_lock:
                        self.interludes.on_music_track_ended(skipped=True)
                failures = 0                      # cut short on purpose: not a track that failed
                continue
            if not is_break and sent and not self.stopping.is_set():
                ready = self._take_ready_interlude(track)
                if ready is not None:
                    clip, cue, line = ready
                    self.breaks.add(str(clip))
                    with self.lock:
                        self.upnext.appendleft(clip)
                    with self._interlude_lock:
                        self.interludes.record_break_played(line=line, angle=cue.angle, target_s=cue.target_s)
                    if cue.angle == "news-brief" and getattr(cue, "news_headline_ids", ()):
                        try:
                            from xlii.radio_news import mark_headlines_used

                            mark_headlines_used(cue.news_headline_ids)
                        except Exception:  # noqa: BLE001 — news bookkeeping never stops the music
                            pass
                    self.log(f"live-dj break ({cue.angle}, ~{cue.target_s}s): {line[:120]}")
                    try:
                        self.interlude_ledger({
                            "at": round(time.time(), 3),
                            "prev_track": cue.prev_track, "prev_artist": cue.prev_artist, "prev_title": cue.prev_title,
                            "next_track": cue.next_track, "next_artist": cue.next_artist, "next_title": cue.next_title,
                            "angle": cue.angle, "vibe": cue.vibe, "target_s": cue.target_s,
                            "on_demand": cue.on_demand, "source": self.source, "line": line,
                        })
                    except Exception:  # noqa: BLE001 — ledger never stops the music
                        pass
                else:
                    with self._interlude_lock:
                        self.interludes.on_music_track_ended(skipped=False)
            failures = 0 if sent else failures + 1
            if failures >= min(len(self.tracks), 5):
                self.log("no track would play — the station stops")
                self.stopping.set()
        self.current = None

    def _ledger_row(self, track: Path, *, by_hand: bool, sent: int) -> None:
        """What became of the track that just ended: played through, skipped
        (and how far in), or it would not play. A stop is no verdict."""
        if self.stopping.is_set() and not self.skip.is_set():
            return
        if str(track) in self.breaks:
            return                        # dj's own words on air are no play of the owner's music
        how = "skipped" if self.skip.is_set() else ("played" if sent else "failed")
        if self.breaking and how == "skipped":
            how, self.breaking = "cut for a break", False     # the owner's trigger, not a "not this"
        elif self.switching and how == "skipped":
            how, self.switching = "cut for a switch", False   # new music asked for, not a "not this"
        artist, title = track_tags(track)
        try:
            self.ledger({"at": round(self.track_started, 3), "track": str(track), "artist": artist, "title": title,
                         "played_s": round(time.time() - self.track_started, 1), "how": how, "by_hand": by_hand,
                         "source": self.source})
        except Exception:  # noqa: BLE001 — the ledger never stops the music
            pass

    def next(self) -> str:
        """Cut the playing track: the next one starts at once (the queue's
        first, else the list's next)."""
        proc = self.proc
        self.skip.set()
        if proc is not None and proc.poll() is None:
            proc.terminate()
        return self.title

    def switch(self, tracks: list[Path], source: str = "") -> int:
        """Change the music NOW (2026-10-25: "it wont just replace a playlist
        when you want to switch music. and you have to skip 50 songs"): what
        was queued is dropped, *tracks* become the station's list, and the
        first starts at once. The track cut is no verdict on it."""
        playable = [p for p in tracks if _playable(p)]
        ok, refused = filter_on_air(playable)
        if refused:
            self.log(f"refused {len(refused)} off-air track(s) on switch: {refused[0][1]}")
        ok = ok[:TRACKS_MAX]
        if not ok or self.talk_only:
            return 0
        with self.lock:
            self.upnext.clear()
            self.tracks = ok
            self.played = 0
            if source:
                self.source = source
        self.switching = True
        self.next()
        return len(ok)

    def clear(self) -> int:
        """Drop what is queued; the list plays on."""
        with self.lock:
            n = len(self.upnext)
            self.upnext.clear()
        return n

    def queue(self, tracks: list[Path]) -> int:
        """Put *tracks* up next, after anything already queued, in order. A
        path that is not a playable file on this box is left out."""
        playable = [p for p in tracks if _playable(p)]
        ok, refused = filter_on_air(playable)
        if refused:
            self.log(f"refused {len(refused)} off-air track(s) on queue: {refused[0][1]}")
        with self.lock:
            room = QUEUE_MAX - len(self.upnext)
            self.upnext.extend(ok[:max(0, room)])
        return min(len(ok), max(0, room))

    def _broadcast(self, chunk: bytes) -> None:
        with self.lock:
            listeners = list(self.listeners.items())
        for key, li in listeners:
            try:
                li.chunks.put_nowait(chunk)
            except queue.Full:
                self.log(f"{li.who} fell behind — dropped")
                self._drop(key)

    def _drop(self, key: int) -> None:
        with self.lock:
            li = self.listeners.pop(key, None)
            if not self.listeners:
                self.idle_since = time.time()
        if li is not None:
            try:
                li.chunks.put_nowait(None)
            except queue.Full:
                try:
                    li.conn.close()
                except OSError:
                    pass

    # -- one connection ------------------------------------------------------
    def _accept(self, sk: socket.socket, tls: bool = False) -> None:
        while not self.stopping.is_set():
            try:
                conn, addr = sk.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn, addr[0], tls), daemon=True).start()

    def _serve(self, conn: socket.socket, ip: str, tls: bool = False) -> None:
        try:
            conn.settimeout(5)
            if tls:
                # the station holds the tailnet's certificate itself (decision 10), so
                # the who-gets-in check still reads the caller's own tailnet address
                try:
                    conn = self.tls.wrap_socket(conn, server_side=True)
                except (OSError, ValueError):
                    return None
            data = b""
            while b"\r\n\r\n" not in data and len(data) < REQUEST_MAX:
                got = conn.recv(1024)
                if not got:
                    break
                data += got
            head, _, body = data.partition(b"\r\n\r\n")
            line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace").split()
            method, path = (line[0], line[1].split("?", 1)[0]) if len(line) >= 2 else ("", "")
            if path.startswith("/control/"):
                return self._control(conn, ip, method, path, head, body)
            if path in PAGE_PATHS or path in (NOW_PATH, NEXT_PATH, STOP_PATH, REQUEST_PATH, VOICE_PATH, SAY_PATH,
                                              ONAIR_PATH):
                return self._page(conn, ip, method, path, head, body)
            if method not in ("GET", "HEAD"):
                return _reply(conn, "405 Method Not Allowed", b"")
            if path == "/status":
                if ip not in (LOOPBACK, "::1", "::ffff:127.0.0.1"):
                    return _reply(conn, "403 Forbidden", b"")
                return _reply(conn, "200 OK", json.dumps(self.snapshot()).encode(), "application/json")
            if path not in STREAM_PATHS:
                return _reply(conn, "404 Not Found", b"")
            ok, who = admit(ip, self.s, self.status())
            if not ok:
                self.log(f"refused {ip}: {who}")
                return _reply(conn, "403 Forbidden", (who + "\n").encode())
            conn.settimeout(None)
            conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: audio/mpeg\r\nCache-Control: no-store\r\n"
                         b"icy-name: xlii radio\r\nConnection: close\r\n\r\n")
            if method == "HEAD":
                return None
            self._listen(conn, who)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
        return None

    def _control(self, conn: socket.socket, ip: str, method: str, path: str, head: bytes, body: bytes) -> None:
        """``POST /control/next`` and ``/control/queue`` (``{"paths": […]}``):
        loopback only, with the station's token — the card's door, nobody
        else's."""
        if ip not in (LOOPBACK, "::1", "::ffff:127.0.0.1"):
            return _reply(conn, "403 Forbidden", b"")
        headers = _headers(head)
        if not self.token or not hmac.compare_digest(headers.get(TOKEN_HEADER, ""), self.token):
            return _reply(conn, "403 Forbidden", b"")
        if method != "POST":
            return _reply(conn, "405 Method Not Allowed", b"")
        try:
            want = int(headers.get("content-length") or 0)
        except ValueError:
            want = 0
        while len(body) < min(want, REQUEST_MAX * 160):
            got = conn.recv(65536)
            if not got:
                break
            body += got
        if path == "/control/next":
            was = self.next()
            return _reply(conn, "200 OK", json.dumps({"skipped": was}).encode(), "application/json")
        if path == "/control/clear":
            n = self.clear()
            return _reply(conn, "200 OK", json.dumps({"cleared": n}).encode(), "application/json")
        if path == "/control/play":
            try:
                doc = json.loads(body.decode("utf-8") or "{}")
                paths, source = doc.get("paths") or [], str(doc.get("source") or "")[:120]
            except (ValueError, AttributeError):
                return _reply(conn, "400 Bad Request", b"")
            cand = [Path(str(x)) for x in paths if isinstance(x, str)]
            playable_cand = [p for p in cand if _playable(p)]
            ok_paths, refused_paths = filter_on_air(playable_cand)
            if playable_cand and not ok_paths and refused_paths:
                self.log(f"control/play refused: {refused_paths[0][1]}")
                return _reply(
                    conn,
                    "403 Forbidden",
                    json.dumps({"error": refused_paths[0][1], "refused": len(refused_paths)}).encode(),
                    "application/json",
                )
            if doc.get("shuffle"):
                random.shuffle(ok_paths)
            if any(doc.get(k) not in (None, "") for k in ("live_dj", "songs", "length", "vibe")):
                self.configure_live_dj(
                    mode=doc.get("live_dj", ""),
                    songs=doc.get("songs", ""),
                    length=doc.get("length", ""),
                    vibe=doc.get("vibe", ""),
                )
            n = self.switch(ok_paths, source)
            if n:
                _restate(source=self.source, src=str(doc.get("from") or ""))
            resp: dict[str, Any] = {"playing": n, "source": self.source, "live_dj": self._live_dj_status()}
            if refused_paths:
                resp["refused"] = len(refused_paths)
            return _reply(conn, "200 OK", json.dumps(resp).encode(), "application/json")
        if path == "/control/live_dj":
            from xlii.radio_interlude import apply_overrides

            try:
                doc = json.loads(body.decode("utf-8") or "{}")
            except ValueError:
                return _reply(conn, "400 Bad Request", b"")
            want = apply_overrides(
                self.interludes.config,
                mode=doc.get("mode", doc.get("live_dj", "")),
                songs=doc.get("songs", ""),
                length=doc.get("length", ""),
                vibe=doc.get("vibe", ""),
                max_per_hour=doc.get("max_per_hour"),
                shuffle_on_loop=doc.get("shuffle_on_loop"),
            )
            v = self.voice()
            if want.enabled and not v.makes_files:
                msg = f"live-dj breaks need radio.voice.engine xai, gemini, or elevenlabs (currently {v.engine})"
                self.log(f"live-dj refused: {msg}")
                return _reply(conn, "409 Conflict", json.dumps({"error": msg}).encode(), "application/json")
            st_live = self.configure_live_dj(
                mode=doc.get("mode", doc.get("live_dj", "")),
                songs=doc.get("songs", ""),
                length=doc.get("length", ""),
                vibe=doc.get("vibe", ""),
                max_per_hour=doc.get("max_per_hour"),
                shuffle_on_loop=doc.get("shuffle_on_loop"),
            )
            return _reply(conn, "200 OK", json.dumps({"live_dj": st_live}).encode(), "application/json")
        if path == "/control/break":
            if self.talk_only:
                return _reply(conn, "409 Conflict", json.dumps({"error": "talk-only station"}).encode(),
                              "application/json")
            v = self.voice()
            if not v.makes_files:
                return _reply(conn, "409 Conflict",
                              json.dumps({"error": f"live-dj breaks need radio.voice.engine xai, gemini, or elevenlabs (currently {v.engine})"}).encode(),
                              "application/json")
            st_live = self.request_break_next()
            return _reply(conn, "200 OK", json.dumps({"queued": True, "live_dj": st_live}).encode(),
                          "application/json")
        if path == "/control/station":
            try:
                doc = json.loads(body.decode("utf-8") or "{}")
            except ValueError:
                return _reply(conn, "400 Bad Request", b"")
            if not isinstance(doc, dict):
                return _reply(conn, "400 Bad Request", b"")
            if doc.get("reload") is True and not any(k in doc for k in ("name", "news", "weather", "on_the")):
                wire = self.set_station_face(read_station_face())
                return _reply(conn, "200 OK", json.dumps({"station": wire}).encode(), "application/json")
            try:
                wire, line = update_station_face(
                    name=doc["name"] if "name" in doc else _UNSET,
                    news=doc["news"] if "news" in doc else _UNSET,
                    weather=doc["weather"] if "weather" in doc else _UNSET,
                    on_the=doc["on_the"] if "on_the" in doc else _UNSET,
                    status=self.status(),
                    binds=self.binds,
                )
            except ValueError as e:
                return _reply(conn, "400 Bad Request", json.dumps({"error": str(e)}).encode(), "application/json")
            wire = self.set_station_face(wire)
            return _reply(conn, "200 OK", json.dumps({"station": wire, "line": line}).encode(), "application/json")
        if path == "/control/queue":
            try:
                paths = json.loads(body.decode("utf-8") or "{}").get("paths") or []
            except (ValueError, AttributeError):
                return _reply(conn, "400 Bad Request", b"")
            cand = [Path(str(x)) for x in paths if isinstance(x, str)][:QUEUE_MAX]
            playable_cand = [p for p in cand if _playable(p)]
            ok_paths, refused_paths = filter_on_air(playable_cand)
            if playable_cand and not ok_paths and refused_paths:
                self.log(f"control/queue refused: {refused_paths[0][1]}")
                return _reply(
                    conn,
                    "403 Forbidden",
                    json.dumps({"error": refused_paths[0][1], "refused": len(refused_paths)}).encode(),
                    "application/json",
                )
            n = self.queue(ok_paths)
            resp_q: dict[str, Any] = {"queued": n, "upnext": len(self.upnext)}
            if refused_paths:
                resp_q["refused"] = len(refused_paths)
            return _reply(conn, "200 OK", json.dumps(resp_q).encode(), "application/json")
        return _reply(conn, "404 Not Found", b"")

    def _page(self, conn: socket.socket, ip: str, method: str, path: str, head: bytes,
              body: bytes = b"") -> None:
        """The phone page (R2): ``GET /`` is the player, ``GET /now`` what is
        on, ``POST /next`` the skip — the same tailnet door as the stream,
        and Next from the owner's own devices only."""
        status = self.status()
        ok, who = admit(ip, self.s, status)
        if not ok:
            self.log(f"refused {ip}: {who}")
            return _reply(conn, "403 Forbidden", (who + "\n").encode())
        headers = _headers(head)
        if path in PAGE_PATHS:
            if method not in ("GET", "HEAD"):
                return _reply(conn, "405 Method Not Allowed", b"")
            return _reply(conn, "200 OK", b"" if method == "HEAD" else PAGE_HTML.encode(),
                          "text/html; charset=utf-8", extra=f"Content-Security-Policy: {PAGE_CSP}\r\n"
                          "X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n")
        names = host_names(self.binds, status)
        if _host_only(headers.get("host", "")) not in names:
            return _reply(conn, "403 Forbidden", b"not this station's name\n")
        owner = is_owner(ip, status)
        if path == NOW_PATH:
            if method != "GET":
                return _reply(conn, "405 Method Not Allowed", b"")
            snap = self.snapshot()
            live = snap.get("live_dj")
            if isinstance(live, dict):
                # why a break was skipped is the box's own word (loopback /status):
                # this door is every listener's, a coworker's device too
                live = {k: v for k, v in live.items() if k != "last_error"}
            now = {"on": bool(snap["track"]), "title": snap["title"], "upnext": snap["upnext"],
                   "track_s": snap["track_s"], "listening": len(snap["listeners"]), "owner": owner,
                   "requests": self.may_request(ip, who, owner, status)[0], "reply": self.replies.get(who),
                   "mic": bool(self.hear is not None and self.tls_port), "https": self.https_url(status),
                   "voice": self.voice().engine, "talk_only": self.talk_only,
                   "onair": bool(owner and self.voice().makes_files and not self.talk_only),
                   "live_dj": live, "station": snap.get("station")}
            return _reply(conn, "200 OK", json.dumps(now).encode(), "application/json")
        if path == SAY_PATH:
            if method != "GET":
                return _reply(conn, "405 Method Not Allowed", b"")
            return self._say(conn, who)
        if method != "POST":
            return _reply(conn, "405 Method Not Allowed", b"")
        origin = headers.get("origin", "")
        if headers.get(PAGE_HEADER) != "1" or (origin and _host_only(origin.split("://", 1)[-1]) not in names):
            return _reply(conn, "403 Forbidden", b"not from the station's page\n")
        if path == REQUEST_PATH:
            return self._request(conn, ip, who, owner, status, headers, body)
        if path == VOICE_PATH:
            return self._voice(conn, ip, who, owner, status, headers, body)
        if path == ONAIR_PATH:
            return self._onair(conn, who, owner)
        verb = "skip" if path == NEXT_PATH else "stop"
        if not owner:
            self.log(f"{verb} refused for {who}: not one of the owner's devices")
            return _reply(conn, "403 Forbidden", f"only the owner's devices {verb}\n".encode())
        if path == STOP_PATH:
            self.log(f"{who} took the station off the air from the page")
            _reply(conn, "200 OK", json.dumps({"stopped": True}).encode(), "application/json")
            self.stop()
            return None
        was = self.next()
        self.log(f"{who} skipped from the page")
        return _reply(conn, "200 OK", json.dumps({"skipped": was}).encode(), "application/json")

    # -- the request line (R4) ------------------------------------------------
    def may_request(self, ip: str, who: str, owner: bool, status: Any) -> tuple[bool, str]:
        """``(may ask, why not)``: the line on, and the owner's own device or
        one named on ``radio.requests``. Listening is a separate door."""
        if not self.s.request_line:
            return False, "the request line is off (radio.request_line)"
        if self.ask_dj is None:
            return False, "the request line has no dj on this station"
        if owner:
            return True, ""
        ip = ip[7:] if ip.startswith("::ffff:") else ip
        peer = None
        if status is not None and getattr(status, "up", False):
            peer = next((p for p in status.peers if ip in p.addrs), None)
        names = ({who.lower()} | (set(peer.identities()) | ({peer.user.lower()} if peer.user else set())
                                  if peer is not None else set()))
        if names & set(self.s.requests):
            return True, ""
        return False, f"{who} can listen; requests come from the owner's devices and the ones on radio.requests"

    def _rate_ok(self, who: str, owner: bool, now: float) -> bool:
        cap = OWNER_PER_HOUR if owner else self.s.requests_per_hour
        with self.lock:
            q = self.asks.setdefault(who, collections.deque())
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= cap:
                return False
            q.append(now)
            return True

    def _request(self, conn: socket.socket, ip: str, who: str, owner: bool, status: Any, headers: dict,
                 body: bytes) -> None:
        ok, why = self.may_request(ip, who, owner, status)
        if not ok:
            self.log(f"request refused for {who}: {why}")
            return _reply(conn, "403 Forbidden", (why + "\n").encode())
        try:
            want = min(int(headers.get("content-length") or 0), 4096)
        except ValueError:
            want = 0
        while len(body) < want:
            got = conn.recv(4096)
            if not got:
                break
            body += got
        try:
            text = str(json.loads(body.decode("utf-8") or "{}").get("text") or "")
        except (ValueError, AttributeError, UnicodeDecodeError):
            return _reply(conn, "400 Bad Request", b"a request is {\"text\": ...}\n")
        return self._start_request(conn, who, owner, text)

    def voice(self) -> Any:
        from xlii.voices import Voice

        v: Any = None
        if self._voice_loader is not None:
            try:
                v = self._voice_loader()
            except Exception:  # noqa: BLE001 — fall back to startup voice if config is momentarily unreadable
                v = None
        if v is None:
            v = self.s.voice if self.s.voice is not None else Voice()
        req = str(getattr(v, "requested", "") or "")
        if req:
            key = f"{v.engine}:{req}->{v.voice}"
            if key not in self._logged_voice_fallbacks:
                self._logged_voice_fallbacks.add(key)
                self.log(f"radio.voice: unknown {v.engine} voice {req!r} — falling back to {v.voice}")
        return v

    def _spoken(self, who: str) -> Optional[Path]:
        """The speech of *who*'s last answered reply (an MP3 on xai, a WAV on
        gemini), made once on the radio.voice engine; None when the engine
        makes no file or there is no reply."""
        r = self.replies.get(who) or {}
        if r.get("state") != "answered" or not r.get("line") or self.speak is None or not self.voice().makes_files:
            return None
        have = self.spoken.get(who)
        if have is not None and have.is_file():
            return have
        import hashlib

        tag = hashlib.sha1(who.encode()).hexdigest()[:10]
        dest = state_dir() / SAY_DIR / f"reply-{os.getpid()}-{r.get('n', 0)}-{tag}{self.voice().suffix or '.mp3'}"
        if dest.exists():
            dest.unlink()
        made = self.speak(str(r["line"]), dest)
        self.spoken[who] = made
        return made

    def _say(self, conn: socket.socket, who: str) -> None:
        """``GET /say`` (R6): the asking device's last reply, spoken — its own
        reply only, never another device's."""
        try:
            made = self._spoken(who)
        except Exception as e:  # noqa: BLE001 — the page falls back to its text box
            self.log(f"could not speak to {who}: {e}")
            return _reply(conn, "502 Bad Gateway", f"no speech: {e}\n".encode()[:300])
        if made is None:
            return _reply(conn, "404 Not Found", b"no spoken reply here (the device voice speaks on the phone)\n")
        return _reply(conn, "200 OK", made.read_bytes(), "audio/wav" if made.suffix.lower() == ".wav" else "audio/mpeg")

    def _onair(self, conn: socket.socket, who: str, owner: bool) -> None:
        """``POST /onair`` (R6, decision 9): dj's last line to the owner goes
        into the shared stream for every listener — a DJ break — from the
        owner's own device only. The track playing is cut; the list goes on."""
        if not owner:
            self.log(f"on air refused for {who}: not one of the owner's devices")
            return _reply(conn, "403 Forbidden", b"only the owner puts dj on air\n")
        if self.talk_only:
            return _reply(conn, "409 Conflict", b"there is no stream to go on air in (a talk-only station)\n")
        if not self.voice().makes_files:
            return _reply(conn, "409 Conflict", b"on air needs a voice made here: radio.voice.engine xai, gemini, or elevenlabs\n")
        try:
            made = self._spoken(who)
        except Exception as e:  # noqa: BLE001 — the box says what went wrong
            return _reply(conn, "502 Bad Gateway", f"no speech: {e}\n".encode()[:300])
        if made is None:
            return _reply(conn, "404 Not Found", b"no answered reply to put on air\n")
        self.breaks.add(str(made))
        with self.lock:
            self.upnext.appendleft(made)
        self.breaking = True
        self.next()
        self.log(f"{who} put dj on air: {self.replies[who]['line'][:120]}")
        return _reply(conn, "200 OK", json.dumps({"on_air": True}).encode(), "application/json")

    def https_url(self, status: Any) -> str:
        """The page's https address (R5), '' when the station has no https door."""
        if not self.tls_port:
            return ""
        name = str(getattr(status, "dns_name", "") or "").rstrip(".") if status is not None else ""
        host = name or (self.binds[-1] if self.binds else LOOPBACK)
        return f"https://{host}:{self.tls_port}/"

    def _voice(self, conn: socket.socket, ip: str, who: str, owner: bool, status: Any, headers: dict,
               body: bytes) -> None:
        """``POST /voice`` (R5): a recorded clip from the page's mic → its words
        (``hear``) → the same request a typed one is. Only over https: a
        browser gives a page the mic only there."""
        ok, why = self.may_request(ip, who, owner, status)
        if not ok:
            self.log(f"voice refused for {who}: {why}")
            return _reply(conn, "403 Forbidden", (why + "\n").encode())
        if self.hear is None or not isinstance(conn, ssl.SSLSocket):
            return _reply(conn, "403 Forbidden", b"the mic works on the station's https page only\n")
        try:
            want = int(headers.get("content-length") or 0)
        except ValueError:
            want = 0
        if want <= 0 or want > VOICE_MAX:
            return _reply(conn, "413 Payload Too Large", f"a clip is at most {VOICE_MAX >> 20} MiB\n".encode())
        conn.settimeout(30)
        while len(body) < want:
            got = conn.recv(65536)
            if not got:
                break
            body += got
        ctype = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        suffix = {"audio/ogg": ".ogg", "audio/webm": ".webm", "audio/mp4": ".m4a", "audio/mpeg": ".mp3",
                  "audio/wav": ".wav", "audio/x-wav": ".wav"}.get(ctype)
        if suffix is None:
            return _reply(conn, "415 Unsupported Media Type", b"a clip is ogg, webm, mp4, mp3 or wav audio\n")
        import tempfile

        with tempfile.TemporaryDirectory(prefix="xlii-radio-voice-") as d:
            clip = Path(d) / f"clip{suffix}"
            clip.write_bytes(body[:want])
            try:
                text = self.hear(clip)
            except Exception as e:  # noqa: BLE001 — the box says what went wrong
                self.log(f"could not hear {who}: {e}")
                return _reply(conn, "502 Bad Gateway", f"could not make out the clip: {e}\n".encode()[:300])
        return self._start_request(conn, who, owner, text, heard=True)

    def _start_request(self, conn: socket.socket, who: str, owner: bool, text: str, *, heard: bool = False) -> None:
        text = " ".join(str(text or "").split())[:ASK_MAX]
        if not text:
            return _reply(conn, "400 Bad Request",
                          b"nothing heard in the clip\n" if heard else b"say what you want to hear\n")
        if not self._rate_ok(who, owner, time.time()):
            cap = OWNER_PER_HOUR if owner else self.s.requests_per_hour
            self.log(f"request refused for {who}: over {cap} an hour")
            return _reply(conn, "429 Too Many Requests", f"{who}: {cap} requests an hour — try later\n".encode())
        if not self.asking.acquire(blocking=False):
            return _reply(conn, "429 Too Many Requests", b"dj is on another request - try again in a moment\n")
        self.replies_n += 1
        n = self.replies_n
        self.idle_since = time.time()     # a talk-only station lives while it is talked to
        self.replies[who] = {"ask": text, "line": "", "state": "asking", "at": round(time.time(), 1),
                             "heard": heard, "n": n}
        self.spoken.pop(who, None)
        self.log(f"{who} {'said' if heard else 'asked'}: {text}")

        def run() -> None:
            try:
                line = self.ask_dj(text, who) if self.ask_dj is not None else ""
                state = "answered"
            except Exception as e:  # noqa: BLE001 — the box says what went wrong
                line, state = f"dj could not answer: {e}", "failed"
            finally:
                self.asking.release()
            from xlii.voices import strip_speech_tags

            line = strip_speech_tags(" ".join(str(line or "").split()))
            self.replies[who] = {"ask": text, "line": line[:REPLY_SHOWN], "state": state,
                                 "at": round(time.time(), 1), "heard": heard, "n": n}
            self.log(f"dj to {who}: {line[:160]}")

        threading.Thread(target=run, name="radio-request", daemon=True).start()
        return _reply(conn, "202 Accepted", json.dumps({"asked": text}).encode(), "application/json")

    def _listen(self, conn: socket.socket, who: str) -> None:
        li = Listener(who=who, conn=conn)
        key = id(li)
        with self.lock:
            self.listeners[key] = li
        self.log(f"{who} tuned in")
        try:
            while not self.stopping.is_set():
                try:
                    chunk = li.chunks.get(timeout=1.0)
                except queue.Empty:
                    continue
                if chunk is None:
                    break
                conn.sendall(chunk)
        except OSError:
            pass
        finally:
            self._drop(key)
            self.log(f"{who} tuned out")

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            who = [li.who for li in self.listeners.values()]
        with self.lock:
            queued_paths = list(self.upnext)[:COMING_SHOWN]
            queued = len(self.upnext)
        # what is coming: anything queued by hand, then the list's own order
        coming = list(queued_paths)
        if self.tracks:
            k = self.played
            while len(coming) < COMING_SHOWN and k < self.played + len(self.tracks):
                coming.append(self.tracks[k % len(self.tracks)])
                k += 1
        upnext = [track_title(p) for p in coming[:COMING_SHOWN]]
        return {"source": self.source, "tracks": len(self.tracks), "track": str(self.current or ""),
                "title": self.title if self.current else "", "upnext": upnext, "queued": queued,
                "left_in_list": max(0, len(self.tracks) - (self.played % len(self.tracks) if self.tracks else 0)),
                "track_s": round(time.time() - self.track_started, 1) if self.current else 0,
                "listeners": who, "port": self.port, "binds": self.binds, "encodes": self.encodes,
                "started": round(self.started, 3),
                "live_dj": self._live_dj_status(),
                "station": self.station_wire()}


# --------------------------------------------------------------------------- #
#  the phone page (R2)
# --------------------------------------------------------------------------- #

PAGE_CSP = ("default-src 'none'; media-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")

PAGE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>xlii radio</title>
<style>
:root { color-scheme: light dark; --bg: #f6f5f2; --fg: #1d1d1b; --dim: #6b6a66; --line: #d9d7d0; --btn: #ebe9e3; }
@media (prefers-color-scheme: dark) { :root { --bg: #151514; --fg: #ecebe6; --dim: #9a9892; --line: #2c2b29; --btn: #23221f; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.45 system-ui, sans-serif; }
main { max-width: 32rem; margin: 0 auto; padding: 20px 16px 32px; }
h1 { font-size: 13px; font-weight: 600; letter-spacing: .08em; text-transform: uppercase; color: var(--dim); margin: 0 0 14px; }
#title { font-size: 22px; font-weight: 600; margin: 0 0 4px; overflow-wrap: anywhere; }
#meta { color: var(--dim); font-size: 13px; margin: 0 0 16px; }
audio { width: 100%; margin: 0 0 12px; }
button { font: inherit; color: inherit; background: var(--btn); border: 1px solid var(--line); border-radius: 10px;
  padding: 10px 18px; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
h2 { font-size: 13px; font-weight: 600; color: var(--dim); margin: 22px 0 6px; }
ol { margin: 0; padding-left: 1.3em; }
li { padding: 3px 0; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
#say { color: var(--dim); font-size: 13px; min-height: 1.4em; margin: 8px 0 0; }
.row { display: flex; flex-wrap: wrap; gap: 10px; }
#askline { flex: 1 1 12rem; font: inherit; color: inherit; background: var(--btn); border: 1px solid var(--line);
  border-radius: 10px; padding: 10px 12px; }
#reply { min-height: 1.4em; margin: 10px 0 0; overflow-wrap: anywhere; }
#reply .who { color: var(--dim); }
.note { color: var(--dim); font-size: 13px; margin: 6px 0 0; overflow-wrap: anywhere; }
.note a { color: inherit; }
#mic.live { background: #b3261e; color: #fff; border-color: #b3261e; }
#modes { margin-top: 10px; }
#modes button.on { font-weight: 700; border-color: var(--fg); }
#onair { border-color: #b3261e; }
#play { min-width: 7rem; font-weight: 600; }
</style></head>
<body><main>
<h1>xlii radio</h1>
<p id="title">tuning in…</p>
<p id="meta"></p>
<audio id="player" controls preload="none" src="/radio"></audio>
<div class="row"><button id="play" type="button">Play</button>
<button id="next" type="button" hidden>Next</button>
<button id="stop" type="button" hidden>Stop</button></div>
<p id="say"></p>
<form id="ask" hidden autocomplete="off">
<h2>Ask dj</h2>
<div class="row"><input id="askline" type="text" maxlength="300" placeholder="put on some Nina Simone">
<button id="asksend" type="submit">Ask</button>
<button id="mic" type="button">Talk</button></div>
<p id="micnote" class="note"></p>
<p id="reply"></p>
<div class="row" id="modes" role="group" aria-label="how dj answers">
<button type="button" data-mode="transistor">Text</button>
<button type="button" data-mode="dual">Spoken</button>
<button type="button" data-mode="walkie">Walkie-talkie</button>
<button type="button" id="onair" hidden>On air</button></div>
<p id="modenote" class="note"></p>
</form>
<h2>Up next</h2>
<ol id="upnext"></ol>
</main>
<script>
(function () {
  var title = document.getElementById("title"), meta = document.getElementById("meta");
  var upnext = document.getElementById("upnext"), next = document.getElementById("next");
  var say = document.getElementById("say");
  var player = document.getElementById("player"), play = document.getElementById("play");
  var stop = document.getElementById("stop");
  var ask = document.getElementById("ask"), askline = document.getElementById("askline");
  var reply = document.getElementById("reply");
  // the mic (R5): tap Talk, say it, tap again — the clip goes to the station,
  // becomes words, and runs as a request. A browser gives the mic only on https.
  var mic = document.getElementById("mic"), micnote = document.getElementById("micnote");
  var rec = null, chunks = [];
  var canRecord = !!(window.isSecureContext && navigator.mediaDevices && window.MediaRecorder);
  function paintMic(d) {
    micnote.textContent = "";
    if (canRecord && d.mic) { mic.hidden = false; return; }
    mic.hidden = true;
    if (!d.requests) return;
    if (d.https && !window.isSecureContext) {
      micnote.appendChild(document.createTextNode("Talk to dj on the https page: "));
      var a = document.createElement("a"); a.href = d.https; a.textContent = d.https; micnote.appendChild(a);
    } else if (!d.https) {
      micnote.textContent = "Talking needs the station's https page — the radio card's https action makes it once.";
    } else {
      micnote.textContent = "This browser cannot record here.";
    }
  }
  mic.addEventListener("click", function () {
    if (rec && rec.state === "recording") { rec.stop(); return; }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      chunks = [];
      rec = new MediaRecorder(stream);
      rec.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
      rec.onstop = function () {
        stream.getTracks().forEach(function (t) { t.stop(); });
        mic.classList.remove("live"); mic.textContent = "Talk";
        var blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
        say.textContent = "sending…";
        fetch("/voice", { method: "POST", headers: { "X-Radio-Page": "1", "Content-Type": (blob.type || "audio/webm").split(";")[0] },
                          body: blob })
          .then(function (r) { return r.ok ? null : r.text(); })
          .then(function (why) { say.textContent = why ? why.trim() : ""; })
          .catch(function () { say.textContent = "the station is off"; })
          .then(function () { setTimeout(look, 600); });
      };
      rec.start();
      mic.classList.add("live"); mic.textContent = "Send";
    }).catch(function () { say.textContent = "the mic was not allowed"; });
  });
  // how dj answers (R6): Text (the box), Spoken (this phone says it, the music
  // dips, then comes back — nobody else hears it), Walkie-talkie (no music
  // here, voice in and out). On air is the owner's: dj's line in the stream.
  var modes = document.getElementById("modes"), modenote = document.getElementById("modenote");
  var onair = document.getElementById("onair");
  var mode = "transistor", lastN = null, speaking = false, talkOnly = false, voiceEngine = "device";
  try { mode = localStorage.getItem("radio-mode") || mode; } catch (e) {}
  function setMode(m) {
    mode = m;
    try { localStorage.setItem("radio-mode", m); } catch (e) {}
    Array.prototype.forEach.call(modes.querySelectorAll("button[data-mode]"), function (b) {
      b.classList.toggle("on", b.getAttribute("data-mode") === m);
    });
    if (m === "walkie" && !player.paused) { player.pause(); player.removeAttribute("src"); player.load(); }
    player.hidden = m === "walkie" || talkOnly;
    play.hidden = m === "walkie" || talkOnly;
    modenote.textContent = m === "dual" ? "dj's answers are spoken on this phone; the music dips, then comes back."
      : m === "walkie" ? "No music on this phone: talk, and dj answers out loud." : "";
  }
  Array.prototype.forEach.call(modes.querySelectorAll("button[data-mode]"), function (b) {
    b.addEventListener("click", function () { setMode(b.getAttribute("data-mode")); });
  });
  function restore(vol) { speaking = false; player.volume = vol; }
  function speak(r) {
    if (speaking) return;
    speaking = true;
    var vol = player.volume;
    if (mode === "dual") player.volume = Math.min(vol, 0.15);
    if (voiceEngine === "device" || !voiceEngine) {
      if (!window.speechSynthesis) { restore(vol); return; }
      var u = new SpeechSynthesisUtterance(r.line);
      u.onend = u.onerror = function () { restore(vol); };
      window.speechSynthesis.speak(u);
      return;
    }
    var a = new Audio("/say?n=" + r.n);
    a.onended = a.onerror = function () { restore(vol); };
    a.play().catch(function () { restore(vol); });
  }
  function hearReply(d) {
    voiceEngine = d.voice || "device";
    if (d.talk_only && !talkOnly) { talkOnly = true; if (mode === "transistor") setMode("walkie"); else setMode(mode); }
    var r = d.reply;
    onair.hidden = !(d.onair && r && r.state === "answered" && r.line);
    if (!r || r.state !== "answered") return;
    if (lastN === null) { lastN = r.n; return; }          // an answer from before this page opened: shown, not said
    if (r.n !== lastN) {
      lastN = r.n;
      if (mode !== "transistor" && r.line) speak(r);
    }
  }
  onair.addEventListener("click", function () {
    onair.disabled = true;
    fetch("/onair", { method: "POST", headers: { "X-Radio-Page": "1" } })
      .then(function (r) { return r.ok ? null : r.text(); })
      .then(function (why) { say.textContent = why ? why.trim() : "dj is on air"; })
      .catch(function () { say.textContent = "the station is off"; })
      .then(function () { onair.disabled = false; });
  });
  setMode(mode);
  ask.addEventListener("submit", function (e) {
    e.preventDefault();
    var text = (askline.value || "").trim();
    if (!text) return;
    fetch("/request", { method: "POST", headers: { "X-Radio-Page": "1", "Content-Type": "application/json" },
                        body: JSON.stringify({ text: text }) })
      .then(function (r) { return r.ok ? null : r.text(); })
      .then(function (why) { say.textContent = why ? why.trim() : ""; if (!why) askline.value = ""; })
      .catch(function () { say.textContent = "the station is off"; })
      .then(function () { setTimeout(look, 600); });
  });
  // Play / Pause is this device only: the station plays on for everyone else
  function playLabel() { play.textContent = player.paused ? "Play" : "Pause"; }
  play.addEventListener("click", function () {
    if (player.paused) { player.src = "/radio"; player.play().catch(function () {}); }
    else { player.pause(); player.removeAttribute("src"); player.load(); }
  });
  player.addEventListener("play", playLabel);
  player.addEventListener("pause", playLabel);
  function mmss(s) { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ":" + ("0" + s % 60).slice(-2); }
  function paint(d) {
    title.textContent = d.on ? (d.title || "playing") : "off the air";
    meta.textContent = d.on ? (mmss(d.track_s) + " in · " + d.listening + " listening") : "";
    upnext.textContent = "";
    (d.upnext || []).forEach(function (t) { var li = document.createElement("li"); li.textContent = t; upnext.appendChild(li); });
    next.hidden = !d.owner;
    stop.hidden = !d.owner || !d.on;
    ask.hidden = !d.requests;
    paintMic(d);
    hearReply(d);
    var r = d.reply;
    reply.textContent = "";
    if (r) {
      var who = document.createElement("span");
      who.className = "who";
      who.textContent = (r.heard ? "you said: " : "you: ") + r.ask + " — ";
      reply.appendChild(who);
      reply.appendChild(document.createTextNode(r.state === "asking" ? "dj is on it…" : (r.line || "(no answer)")));
    }
  }
  function look() {
    fetch("/now", { cache: "no-store" }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) paint(d); }).catch(function () { title.textContent = "the station is off"; });
  }
  next.addEventListener("click", function () {
    next.disabled = true;
    fetch("/next", { method: "POST", headers: { "X-Radio-Page": "1" } })
      .then(function (r) { say.textContent = r.ok ? "skipped" : "the station refused the skip"; })
      .catch(function () { say.textContent = "the station is off"; })
      .then(function () { next.disabled = false; setTimeout(look, 800); });
  });
  stop.addEventListener("click", function () {
    stop.disabled = true;
    fetch("/stop", { method: "POST", headers: { "X-Radio-Page": "1" } })
      .then(function (r) { say.textContent = r.ok ? "off the air" : "the station refused the stop"; })
      .catch(function () { say.textContent = "the station is off"; })
      .then(function () { stop.disabled = false; player.pause(); setTimeout(look, 800); });
  });
  look();
  setInterval(look, 4000);
})();
</script>
</body></html>
"""


def _headers(head: bytes) -> dict[str, str]:
    out = {}
    for raw in head.split(b"\r\n")[1:]:
        k, _, v = raw.decode("latin-1", "replace").partition(":")
        out[k.strip().lower()] = v.strip()
    return out


def _reply(conn: socket.socket, status: str, body: bytes, ctype: str = "text/plain; charset=utf-8",
           extra: str = "") -> None:
    conn.sendall(f"HTTP/1.0 {status}\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n"
                 f"{extra}Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + body)


# --------------------------------------------------------------------------- #
#  the state file and the card's side
# --------------------------------------------------------------------------- #

def read_state() -> Optional[dict[str, Any]]:
    """The running station's state, or None — a state whose process is gone
    (a restart, a kill) is removed and reads as no station."""
    path = state_path()
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = int(st.get("pid") or 0) if isinstance(st, dict) else 0
    if pid <= 0 or not _is_station(pid):
        try:
            path.unlink()
        except OSError:
            pass
        return None
    return st


def _is_station(pid: int) -> bool:
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True                               # no /proc (macOS): the pid is alive
    return b"xlii.radio" in cmd and b"serve" in cmd


def _restate(*, source: str, src: str) -> None:
    """The running station's state file after a switch: its source and its
    folder (the music index's root follows the folder). Never raises."""
    try:
        st = json.loads(state_path().read_text(encoding="utf-8"))
        if int(st.get("pid") or 0) != os.getpid():
            return
        st["source"] = source
        if src:
            st["from"] = src
        _write_state(st)
    except (OSError, ValueError):
        pass


def _write_state(st: dict[str, Any]) -> None:
    from xlii.atomicio import write_text_atomic

    state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    write_text_atomic(state_path(), json.dumps(st, indent=1) + "\n")
    os.chmod(state_path(), 0o600)                 # it holds the control token


def station_status(port: int) -> Optional[dict[str, Any]]:
    """The running station's own ``/status`` (loopback), or None."""
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/status", timeout=2) as r:  # noqa: S310 — loopback
            got = json.loads(r.read().decode())
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def listen_urls(st: dict[str, Any]) -> list[str]:
    port = st.get("port")
    out = []
    for host in st.get("binds") or []:
        out.append(f"http://{host}:{port}/radio")
    name = str(st.get("tailnet_name") or "")
    if name:
        out.insert(0, f"http://{name}:{port}/radio")
    return out


def page_url(st: dict[str, Any]) -> str:
    """The phone page's address (R2): the tailnet name when there is one,
    else the first door."""
    port = st.get("port")
    name = str(st.get("tailnet_name") or "").rstrip(".")
    if name and st.get("https_port"):
        return f"https://{name}:{st['https_port']}/"      # R5: the page with the mic
    binds = [b for b in st.get("binds") or [] if b != LOOPBACK] or list(st.get("binds") or [LOOPBACK])
    return f"http://{name or binds[0]}:{port}/"


# --------------------------------------------------------------------------- #
#  the station process
# --------------------------------------------------------------------------- #

# 150 s dropped both of the owner's requests on 2026-10-26 (dj on grok-4.7, a
# narrow turn past it); a dropped request now names where dj had got to.
ASK_TIMEOUT_S = 360


def request_ask(text: str, who: str) -> str:
    """The narrow dj turn's ask (R4): the listener's words are a stranger's,
    fenced; the four hands and one line."""
    from xlii.seat_caps import fence_untrusted

    return ("A request on the radio's request line, from " + who + ". Answer it with music and ONE short "
            "line: radio_find to look for it in the library, then radio_play to switch to what you found "
            "(put on / play / switch to X — it replaces the music now; shuffle a whole artist), radio_queue "
            "only to add it after what is playing (add X / after this), radio_next to skip the track, "
            "radio_now for what is on. When the radio is off, radio_play turns it on with what you found "
            "(radio_queue cannot). A hand that answers REFUSED changed nothing: your line then says the "
            "radio could not do it and why, never that something is playing. The library is "
            "searched by folder and setlist NAMES (artists, albums, compilations) — a genre or a mood is "
            "found only where a folder is named for it (a 'VA - Country' compilation): for 'some disco' "
            "try the genre word once and at most two artists you know fit, then say in your line that "
            "you find music by name. Search at most three times; never more "
            "than what they asked for; when nothing fits, say so in that line. The request:\n"
            + fence_untrusted("radio request", text))


def tool_trail(err: Any, *, last: int = 6) -> str:
    """The tools a seat process started, from its stderr's ``tool <name>``
    lines (``xlii seat run --json``), the last few, in order."""
    if isinstance(err, bytes):
        err = err.decode("utf-8", errors="replace")
    names = [ln.split(" ", 1)[1].strip() for ln in str(err or "").splitlines()
             if ln.startswith("tool ") and ln[5:].strip()]
    shown = names[-last:]
    return (f"{len(names) - len(shown)} more, then " if len(names) > len(shown) else "") + ", ".join(shown)


def ask_dj_process(text: str, who: str, *, desk: str = "", runner: Any = None) -> str:
    """Run dj on the request line in its own process — ``xlii seat run dj
    --json --stdin --palette radio``: exactly the four radio hands. Answers
    dj's line, or why it could not."""
    from xlii.job_steps import parse_seat_answer

    argv = [sys.executable, "-P", "-m", "xlii", "seat", "run", "dj", "--json", "--stdin", "--palette", "radio"]
    run = runner or subprocess.run
    try:
        cp = run(argv, input=request_ask(text, who), capture_output=True, text=True, timeout=ASK_TIMEOUT_S,
                 cwd=desk or None, check=False)
    except subprocess.TimeoutExpired as e:
        trail = tool_trail(e.stderr)
        return (f"dj took over {ASK_TIMEOUT_S // 60:g} minutes — the request was dropped"
                + (f" (it got as far as: {trail})" if trail else " (before its first tool)"))
    ans = parse_seat_answer("dj", cp.stdout, cp.stderr, cp.returncode)
    return ans.reply if ans.ok else f"dj could not answer: {ans.detail}"


def speak_line(line: str, dest: Path, *, on_warn: Optional[Callable[[str], None]] = None) -> Path:
    """dj's line spoken on ``radio.voice`` (R6, :mod:`xlii.voices`) — an MP3
    on ``xai`` or ``elevenlabs``, a WAV on ``gemini`` (the stream's encoder
    takes either for a break). Honors ``radio.voice.fallback`` when configured."""
    from xlii import voices
    from xlii.config import GlobalConfig

    cfg = GlobalConfig.load()
    v = load_settings().voice or voices.Voice()
    return voices.speak_with_fallback(
        line,
        dest,
        voice=v,
        cfg=cfg,
        base_url=cfg.api_base_url(),
        on_warn=on_warn,
    )


def can_speak_line(
    voice: Any = None,
    *,
    chars: int = 1,
    cfg: Any = None,
    now: Optional[float] = None,
) -> tuple[bool, str]:
    """Zero-network preflight check before asking the DJ for an interlude:
    returns ``(True, "")`` when ``radio.voice`` (or its configured fallback)
    can speak right now, else ``(False, reason)`` (speak-easy #70)."""
    from xlii import voices
    from xlii.config import GlobalConfig

    if cfg is None:
        cfg = GlobalConfig.load()
    v = voice if voice is not None else (load_settings().voice or voices.Voice())
    return voices.can_speak(v, chars=chars, cfg=cfg, now=now)


def tls_paths(name: str) -> tuple[Path, Path]:
    """Where the station keeps the tailnet's certificate for *name* (R5):
    ``<config>/radio/tls/<name>.crt`` and ``.key`` — the radio card's
    ``https`` action writes them with ``tailscale cert``."""
    safe = "".join(c for c in name if c.isalnum() or c in ".-")
    d = state_dir() / TLS_DIR
    return d / f"{safe}.crt", d / f"{safe}.key"


def tls_context(name: str) -> Optional[ssl.SSLContext]:
    """The https door's context, or None when no certificate is there (the
    page then says how to get one)."""
    if not name:
        return None
    crt, key = tls_paths(name)
    if not crt.is_file() or not key.is_file():
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        ctx.load_cert_chain(str(crt), str(key))
    except (OSError, ssl.SSLError):
        return None
    return ctx


def hear_clip(clip: Path, *, run: Any = None, transcribe: Any = None) -> str:
    """A phone's recorded clip → its words (R5): remuxed to OGG by ffmpeg
    (Chrome records WebM, which the speech-to-text door does not name), then
    xlii's own voice-note path (:func:`xlii.stt.transcribe`: the xAI key, the
    Gemini key or a local Whisper — ``stt.engine``)."""
    import shutil

    from xlii import stt

    src = clip
    if clip.suffix.lower() != ".ogg":
        exe = shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("ffmpeg is not on PATH")
        out = clip.with_suffix(".ogg")
        argv = [exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip), "-vn", "-c:a", "copy", str(out)]
        cp = (run or subprocess.run)(argv, capture_output=True, text=True, timeout=60, check=False)
        if cp.returncode != 0 or not out.is_file():
            argv[argv.index("copy")] = "libopus"
            cp = (run or subprocess.run)(argv, capture_output=True, text=True, timeout=120, check=False)
        if cp.returncode != 0 or not out.is_file():
            raise RuntimeError("ffmpeg could not read the clip")
        src = out
    from xlii.config import GlobalConfig

    cfg = GlobalConfig.load()
    pairs = cfg.key_pairs()
    opts = stt.settings(cfg)
    # No xAI key: stt's auto engine goes on to the Gemini key or a local
    # Whisper, and says so by name when none is ready (STTNoKeyError).
    return (transcribe or stt.transcribe)(src, api_key=pairs[0].api_key if pairs else "",
                                          base_url=cfg.api_base_url(), engine=opts["engine"],
                                          model=opts["model"], whisper_model=opts["whisper_model"])


def serve(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m xlii.radio serve")
    p.add_argument("--list", default="")
    p.add_argument("--folder", default="")
    p.add_argument("--shuffle", action="store_true")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--source", default="")
    p.add_argument("--talk", action="store_true")      # R6: walkie-talkie — the doors, no music
    p.add_argument("--live-dj", dest="live_dj", default="")
    p.add_argument("--songs", default="")
    p.add_argument("--length", default="")
    p.add_argument("--vibe", default="")
    a = p.parse_args(argv)
    from xlii import tailnet
    from xlii.power import house_meter
    from xlii.radio_interlude import (
        apply_overrides as interlude_overrides,
        config_of as interlude_config_of,
        interlude_append,
        interlude_dj_process,
        m3u_interlude_hints,
    )

    s = load_settings()
    if a.port:
        s.port = a.port
    hints = m3u_interlude_hints(Path(a.list)) if a.list else {}
    icfg = interlude_config_of(s.interlude)
    if hints:
        icfg = interlude_overrides(
            icfg,
            mode=hints.get("live_dj") or hints.get("mode") or hints.get("preset", ""),
            songs=hints.get("songs", ""),
            length=hints.get("length", ""),
            vibe=hints.get("vibe", ""),
            shuffle_on_loop=hints.get("shuffle_on_loop"),
        )
    if any((a.live_dj, a.songs, a.length, a.vibe)):
        icfg = interlude_overrides(icfg, mode=a.live_dj, songs=a.songs, length=a.length, vibe=a.vibe)
    s.interlude = icfg
    refused_startup: list[tuple[Path, str]] = []
    if a.talk:
        tracks = []
    elif a.list:
        tracks, refused_startup = filter_on_air(tracks_from_m3u(Path(a.list)))
    else:
        tracks, refused_startup = folder_tracks_for_station(Path(a.folder))
    want_shuffle = a.shuffle or (str(hints.get("shuffle") or "").lower() in ("1", "true", "yes", "on"))
    if want_shuffle:
        random.shuffle(tracks)
    if not tracks and not a.talk:
        if refused_startup:
            print(f"radio: {refused_startup[0][1]}", file=sys.stderr)
        else:
            print("radio: nothing playable", file=sys.stderr)
        return 1
    log_path = state_dir() / "station.log"
    state_dir().mkdir(parents=True, exist_ok=True)

    def log(line: str) -> None:
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")
        except OSError:
            pass

    desk = os.getcwd()
    me = tailnet.self_status()
    tls = tls_context(me.dns_name.rstrip(".") if me is not None and me.up else "")
    station = Station(tracks, s, source=a.source, status=tailnet.self_status,
                      dark=lambda: house_meter() == "dark", log=log, ledger=ledger_append,
                      ask_dj=lambda text, who: ask_dj_process(text, who, desk=desk),
                      hear=hear_clip, tls=tls, speak=lambda line, dest: speak_line(line, dest, on_warn=log),
                      talk_only=a.talk,
                      make_interlude=lambda cue: interlude_dj_process(cue, desk=desk),
                      interlude_ledger=interlude_append,
                      voice_loader=lambda: load_settings().voice,
                      can_speak=can_speak_line)
    import secrets

    station.token = secrets.token_urlsafe(24)

    def refresh_voices() -> None:
        try:
            v0 = s.voice
            if v0 is not None and getattr(v0, "engine", "") == "xai":
                from xlii import voices
                from xlii.config import GlobalConfig

                cfg = GlobalConfig.load()
                voices.refresh_xai_voices(base_url=cfg.api_base_url(), cfg=cfg, on_warn=log)
            elif v0 is not None and getattr(v0, "engine", "") == "elevenlabs":
                from xlii import voices
                from xlii.config import GlobalConfig

                cfg = GlobalConfig.load()
                voices.refresh_elevenlabs_voices(cfg=cfg, on_warn=log)
        except Exception:  # noqa: BLE001 — voice refresh never blocks or crashes the station
            pass

    threading.Thread(target=refresh_voices, name="radio-voices", daemon=True).start()

    def index_library() -> None:
        try:
            roots = library_roots(s, {"from": str(Path(a.list or a.folder).resolve()) if not a.talk else ""})
            stale = index_stale(roots)
            if stale:
                log(f"indexing the music folders for find: {', '.join(map(str, stale))}")
                build_index(stale)
                log("the music index is ready")
        except Exception as e:  # noqa: BLE001 — find says the index is missing
            log(f"could not index the music folders: {e}")

    threading.Thread(target=index_library, name="radio-index", daemon=True).start()
    try:
        station.open()
    except OSError as e:
        print(f"radio: {e}", file=sys.stderr)
        return 1
    st = tailnet.self_status()
    _write_state({"pid": os.getpid(), "port": station.port, "binds": station.binds, "source": a.source,
                  "from": str(Path(a.list or a.folder).resolve()) if not a.talk else "", "desk": os.getcwd(),
                  "talk_only": bool(a.talk),
                  "https_port": station.tls_port,
                  "token": station.token,
                  "tracks": len(tracks), "started": time.time(),
                  "tailnet_name": (st.dns_name if st is not None and st.up else "")})
    signal.signal(signal.SIGTERM, lambda *_: station.stopping.set())
    signal.signal(signal.SIGHUP, lambda *_: station.stopping.set())
    log(f"on air — {a.source} · {len(tracks)} tracks · port {station.port} on {', '.join(station.binds)}")
    if refused_startup:
        log(f"left out {len(refused_startup)} off-air track(s) at start: {refused_startup[0][1]}")
    try:
        station.run()
    finally:
        log("off air")
        try:
            st_now = json.loads(state_path().read_text(encoding="utf-8"))
            if int(st_now.get("pid") or 0) == os.getpid():
                state_path().unlink()
        except (OSError, ValueError):
            pass
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["serve"]:
        return serve(args[1:])
    print("usage: python -m xlii.radio serve --list <m3u> | --folder <dir> [--shuffle] [--port N]",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
