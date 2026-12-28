"""The user's places — Documents · Pictures · Downloads · Music · Videos ·
Desktop (proposals/node-network.md N5).

Every desktop OS keeps the same handful of folders by a different route, and
the route is readable, not guessed: freedesktop's ``user-dirs.dirs`` on Linux
(names are localized — ``~/Bilder`` is Pictures), the fixed folders under
``~`` on macOS (``~/Movies`` is Videos), ``~/<Name>`` as the fallback. A probe,
never a guess: only a folder that exists is a place. Three things read the
map — the Local root (``local://``), the instrument door (a ``kind: folder``
param may name a place instead of a path) and the ``[house]`` ledger.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

__all__ = ["PLACES", "user_places", "place_path", "place_label", "is_place_name", "ledger_lines", "short_path"]

# (key, label, XDG name) — the order a person looks for them
PLACES: tuple[tuple[str, str, str], ...] = (
    ("documents", "Documents", "DOCUMENTS"),
    ("pictures", "Pictures", "PICTURES"),
    ("downloads", "Downloads", "DOWNLOAD"),
    ("music", "Music", "MUSIC"),
    ("videos", "Videos", "VIDEOS"),
    ("desktop", "Desktop", "DESKTOP"),
)
_MAC_NAMES = {"videos": "Movies"}
_ALIASES = {
    "document": "documents", "docs": "documents", "doc": "documents",
    "picture": "pictures", "photos": "pictures", "photo": "pictures", "images": "pictures", "image": "pictures",
    "download": "downloads", "dl": "downloads",
    "song": "music", "songs": "music", "tunes": "music", "audio": "music",
    "video": "videos", "movies": "videos", "movie": "videos", "films": "videos",
    "home screen": "desktop",
}


def _home() -> Path:
    from xlii.project_paths import user_home

    return user_home()


def _xdg_map(home: Path) -> dict[str, str]:
    """``{XDG name: path}`` from ``$XDG_CONFIG_HOME/user-dirs.dirs`` — the
    file xdg-user-dirs-update writes: ``XDG_PICTURES_DIR="$HOME/Bilder"`` or
    an absolute path, shell-quoted. Missing or unreadable → empty."""
    from xlii.project_paths import xdg_config_home

    try:
        text = (xdg_config_home() / "user-dirs.dirs").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line or not line.startswith("XDG_"):
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key.endswith("_DIR"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        value = value.replace("\\\"", "\"").replace("\\$", "$")
        if value.startswith("$HOME/"):
            value = str(home / value[len("$HOME/"):])
        elif value == "$HOME":
            value = str(home)
        elif not value.startswith("/"):
            continue
        out[key[len("XDG_"):-len("_DIR")]] = os.path.normpath(value)
    return out


def _candidate(key: str, label: str, xdg: str, home: Path, xdg_map: dict[str, str]) -> str:
    if sys.platform == "darwin":
        return str(home / _MAC_NAMES.get(key, label))
    mapped = xdg_map.get(xdg)
    if mapped:
        return mapped
    return str(home / label)


def user_places() -> list[dict]:
    """``[{key, label, path, mount}]`` in PLACES order — only the folders that
    exist. ``mount`` is True when the place sits on a different filesystem
    from home (a NAS folder, a second disk): it is just a path, so it
    browses, but its row says so. ``$HOME`` itself is never a place (a
    freedesktop file that points a dir at ``$HOME`` means "unset")."""
    home = _home()
    try:
        home_dev = os.stat(home).st_dev
    except OSError:
        home_dev = None
    xdg_map = {} if sys.platform == "darwin" else _xdg_map(home)
    rows: list[dict] = []
    for key, label, xdg in PLACES:
        path = _candidate(key, label, xdg, home, xdg_map)
        if os.path.normpath(path) == os.path.normpath(str(home)):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        if not os.path.isdir(path):
            continue
        rows.append({"key": key, "label": label, "path": path,
                     "mount": home_dev is not None and st.st_dev != home_dev})
    return rows


def _key_of(value: str) -> str:
    v = " ".join(str(value or "").strip().lower().split())
    for prefix in ("place:", "places://", "~"):
        if v.startswith(prefix):
            v = v[len(prefix):].strip()
    if v.startswith("my "):
        v = v[3:].strip()
    v = v.rstrip("/")
    if v in _ALIASES:
        v = _ALIASES[v]
    return v


def is_place_name(value: str) -> bool:
    """True when *value* names a place (``pictures``, ``my music``,
    ``place:downloads``, ``~videos``) rather than a path — no slash in it."""
    raw = str(value or "").strip()
    if not raw or ("://" in raw and not raw.startswith("places://")):
        return False
    key = _key_of(raw)
    return "/" not in key and key in {k for k, _, _ in PLACES}


def place_path(value: str) -> Optional[str]:
    """The folder a place name resolves to on this box, or None (unknown
    name or the folder is missing — the caller refuses by name)."""
    if not is_place_name(value):
        return None
    key = _key_of(value)
    for row in user_places():
        if row["key"] == key:
            return row["path"]
    return None


def place_label(value: str) -> str:
    """The label of the place *value* names (``my music`` → ``Music``), or
    *value* itself when it names none."""
    key = _key_of(value)
    return next((label for k, label, _x in PLACES if k == key), str(value))


def short_path(path: str) -> str:
    home = str(_home()).rstrip("/")
    p = str(path)
    return "~" + p[len(home):] if home and (p == home or p.startswith(home + "/")) else p


def ledger_lines() -> list[str]:
    """The ``[house]`` line: where this user's pictures and music actually
    are, so a seat says ``~/Bilder`` and not ``~/Pictures``."""
    rows = user_places()
    if not rows:
        return []
    parts = [f"{r['label']} {short_path(r['path'])}" + (" (a mount)" if r["mount"] else "") for r in rows]
    return ["places (name them, not paths — a folder param takes 'pictures'): " + " · ".join(parts)]
