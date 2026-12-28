"""node-network N5 — the user's places, read from the OS's own map.

A probe, never a guess: freedesktop's ``user-dirs.dirs`` (localized names
honoured), macOS's fixed folders, ``~/<Name>`` as the fallback; only a folder
that exists is a place. The Local root lists them, a ``kind: folder`` param
takes a place name, the ``[house]`` ledger says where they are.
"""

from __future__ import annotations

import os
import sys

import pytest

from xlii import user_places as UP

XDG = """# This file is written by xdg-user-dirs-update
XDG_DESKTOP_DIR="$HOME/Desktop"
XDG_DOWNLOAD_DIR="$HOME/Downloads"
XDG_TEMPLATES_DIR="$HOME/Templates"
XDG_DOCUMENTS_DIR="$HOME/Dokumente"
XDG_MUSIC_DIR="/mnt/nas/music"
XDG_PICTURES_DIR="$HOME/Bilder"
XDG_VIDEOS_DIR="$HOME"
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    cfg = h / ".config"
    cfg.mkdir()
    monkeypatch.setattr("xlii.project_paths.user_home", lambda: h)
    monkeypatch.setattr("xlii.project_paths.xdg_config_home", lambda: cfg)
    monkeypatch.setattr(sys, "platform", "linux")
    return h


def test_the_freedesktop_map_wins_localized_names_and_absolute_paths_included(home):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    (home / ".config" / "user-dirs.dirs").write_text(XDG)
    for d in ("Desktop", "Downloads", "Dokumente", "Bilder", "Pictures", "Videos"):
        (home / d).mkdir()
    rows = UP.user_places()
    by = {r["key"]: r for r in rows}
    assert [r["key"] for r in rows] == ["documents", "pictures", "downloads", "desktop"]   # the map's order, not the file's
    assert by["documents"]["path"] == str(home / "Dokumente")                             # localized, read not guessed
    assert by["pictures"]["path"] == str(home / "Bilder") and (home / "Pictures").exists()  # the English folder is not it
    assert "music" not in by                                                               # /mnt/nas/music is not on this box
    assert "videos" not in by                                                              # XDG_VIDEOS_DIR="$HOME" means unset
    assert all(r["mount"] is False for r in rows)


def test_without_the_file_the_english_defaults_are_probed_not_assumed(home):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    (home / "Music").mkdir()
    (home / "Documents").write_text("a file, not a folder")
    assert [(r["key"], r["path"]) for r in UP.user_places()] == [("music", str(home / "Music"))]


def test_macos_uses_the_fixed_folders_and_movies_for_videos(home, monkeypatch):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    monkeypatch.setattr(sys, "platform", "darwin")
    (home / ".config" / "user-dirs.dirs").write_text('XDG_VIDEOS_DIR="$HOME/Elsewhere"\n')
    (home / "Movies").mkdir()
    (home / "Elsewhere").mkdir()
    assert [(r["key"], r["path"]) for r in UP.user_places()] == [("videos", str(home / "Movies"))]


def test_a_place_on_another_filesystem_is_marked_as_a_mount(home, monkeypatch):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    (home / "Music").mkdir()
    real_stat = os.stat

    class _St:
        def __init__(self, st, dev):
            self._st, self.st_dev = st, dev

        def __getattr__(self, n):
            return getattr(self._st, n)

    def fake_stat(p, *a, **k):
        st = real_stat(p, *a, **k)
        return _St(st, 99) if str(p).endswith("/Music") else st

    monkeypatch.setattr(os, "stat", fake_stat)
    rows = UP.user_places()
    assert rows and rows[0]["mount"] is True
    assert UP.ledger_lines() == ["places (name them, not paths — a folder param takes 'pictures'): Music ~/Music (a mount)"]


@pytest.mark.parametrize("value,key", [
    ("pictures", "pictures"), ("Pictures", "pictures"), ("my pictures", "pictures"), ("photos", "pictures"),
    ("place:music", "music"), ("places://downloads", "downloads"), ("~videos", "videos"), ("movies", "videos"),
    ("docs", "documents"), ("Desktop/", "desktop"),
])
def test_place_names_and_their_aliases(value, key):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    assert UP.is_place_name(value) and UP._key_of(value) == key


@pytest.mark.parametrize("value", ["~/Pictures", "/home/x/Music", "pictures/2024", "http://x/music", "kitchen", ""])
def test_paths_and_unknown_words_are_not_place_names(value):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    assert not UP.is_place_name(value)


def test_place_path_resolves_an_existing_place_and_none_otherwise(home):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    (home / "Pictures").mkdir()
    assert UP.place_path("my photos") == str(home / "Pictures")
    assert UP.place_path("music") is None                      # a known name, no folder
    assert UP.place_path("kitchen") is None


def test_the_instrument_door_takes_a_place_name_and_refuses_a_missing_one_by_name(home, tmp_path):
    """source: invariant the instrument door takes a place name and refuses a missing one by name"""
    from tests.test_instrument_run import IPC_SERVER, _card
    from xlii import instrument_run as ir
    from xlii.plugin_manifest import parse_manifest

    (home / "Music").mkdir()
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"], extra_actions="""
  - id: play-folder
    description: play a folder
    risk: act
    send: {command: ["loadfile", "${path}", "replace"]}
    params:
      path: {required: true, kind: folder}
"""))
    a = m.get_action("play-folder")
    merged = {"path": "my music"}
    assert ir._check_param_paths(m, a, merged) == "" and merged["path"] == str(home / "Music")   # resolved in place
    err = ir._check_param_paths(m, a, {"path": "pictures"})
    assert err == (f"{m.plugin_id}.play-folder: no place named 'pictures' on this box "
                   "(places: Music; the names are documents, pictures, downloads, music, videos, desktop)")
    typo = str(tmp_path / "nowhere")
    assert ir._check_param_paths(m, a, {"path": typo}).startswith(f"{m.plugin_id}.play-folder: no such folder: {typo}")


def test_the_house_ledger_says_where_the_places_are(home, monkeypatch):
    """source: spec proposals/node-network.md N5 (the user's places, read from the OS's own map)"""
    from xlii.opening_shop import Ledger, render_ledger

    (home / "Bilder").mkdir()
    (home / ".config" / "user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Bilder"\n')
    led = Ledger()
    led.places = UP.ledger_lines()
    text = render_ledger(led)
    assert "places (name them, not paths — a folder param takes 'pictures'): Pictures ~/Bilder" in text
    assert UP.short_path(str(home / "Bilder")) == "~/Bilder" and UP.short_path("/mnt/nas") == "/mnt/nas"
