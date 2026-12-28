"""The launch splash rotates from the owner's folder (owner, 2026-10-01: "why
cant it be random? i will just load a few as i create em. swap em out").

``<config>/splash/`` holds the rotation; it is created with the shipped set
the first time, an empty folder means no image, and the face's curtain shows
the boot page's pick (``?splash=<name>``) or a random one."""

from __future__ import annotations

import pytest

from tests.test_face_assets import ASSETS
from xlii.serve_face import http as H
from xlii.serve_face import splash as S


class _Conn:
    def __init__(self):
        self.out = b""

    def sendall(self, b):
        self.out += b


def test_the_shipped_set_is_the_zodiac_picture_or_nothing():
    """source: owner 2026-11-08 "drop the four face images" — the edge build ships its zodiac picture; the lab ships none"""
    names = [p.name for p in S.shipped_images()]
    assert all(S._ZODIAC.fullmatch(n) for n in names), names


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    ship = tmp_path / "shipped"
    ship.mkdir()
    monkeypatch.setattr(S, "shipped_dir", lambda: ship)
    return ship


def test_first_use_seeds_the_folder_and_an_empty_one_stays_empty(tmp_path, shipped):
    """source: invariant first use seeds the folder and an empty one stays empty"""
    (shipped / "zodiac-scorpio-horse.webp").write_bytes(b"x")
    folder = tmp_path / "splash"
    S.ensure_splash_dir(folder)
    assert S.splash_names(folder) == ["zodiac-scorpio-horse.webp"]
    for p in folder.iterdir():
        p.unlink()
    (shipped / "zodiac-scorpio-horse.webp").rename(shipped / "zodiac-sagittarius-horse.webp")
    S.ensure_splash_dir(folder)                       # the owner emptied it: never refilled, not even the zodiac
    assert S.splash_names(folder) == []
    assert S.pick_splash(folder=folder) == ""         # → black and loading…


def test_the_zodiac_picture_follows_the_sign_until_the_owner_removes_it(tmp_path, shipped):
    """source: invariant the shipped zodiac joins the owner's rotation, is swapped for each new sign while kept, and never comes back once removed; the owner's own pictures are untouched"""
    folder = tmp_path / "splash"
    folder.mkdir()
    (folder / "mine.png").write_bytes(b"x")
    (shipped / "zodiac-scorpio-horse.webp").write_bytes(b"scorpio")
    S.ensure_splash_dir(folder)                       # an old folder meets its first zodiac
    assert S.splash_names(folder) == ["mine.png", "zodiac-scorpio-horse.webp"]
    (shipped / "zodiac-scorpio-horse.webp").unlink()
    (shipped / "zodiac-sagittarius-horse.webp").write_bytes(b"sagittarius")
    S.pick_splash(folder=folder)                      # a new build: the new sign replaces the old
    assert S.splash_names(folder) == ["mine.png", "zodiac-sagittarius-horse.webp"]
    (folder / "zodiac-sagittarius-horse.webp").unlink()                  # the owner takes it out
    (shipped / "zodiac-sagittarius-horse.webp").unlink()
    (shipped / "zodiac-capricorn-snake.webp").write_bytes(b"capricorn")
    S.pick_splash(folder=folder)
    assert S.splash_names(folder) == ["mine.png"]                         # it stays out


def test_a_build_that_ships_no_picture_makes_no_folder(tmp_path, shipped):
    """source: invariant an empty folder is the owner's "no image" — a build with nothing to ship must not make one, or a later build's zodiac could never arrive"""
    folder = tmp_path / "splash"
    S.ensure_splash_dir(folder)
    assert not folder.exists() and S.pick_splash(folder=folder) == ""
    (shipped / "zodiac-scorpio-horse.webp").write_bytes(b"x")
    S.ensure_splash_dir(folder)
    assert S.splash_names(folder) == ["zodiac-scorpio-horse.webp"]


def test_the_owners_files_rotate_and_the_boot_pick_wins(tmp_path):
    """source: shape"""
    folder = tmp_path / "splash"
    folder.mkdir()
    for n in ("mine.png", "two.jpg", "notes.txt", ".hidden.png"):
        (folder / n).write_bytes(b"x")
    assert S.splash_names(folder) == ["mine.png", "two.jpg"]
    assert {S.pick_splash(folder=folder) for _ in range(40)} <= {"mine.png", "two.jpg"}
    assert S.pick_splash("two.jpg", folder=folder) == "two.jpg"
    assert S.pick_splash("../config.json", folder=folder) in ("mine.png", "two.jpg")   # never a path


def test_splash_file_takes_plain_image_names_only(tmp_path, monkeypatch):
    """source: invariant splash file takes plain image names only"""
    folder = tmp_path / "splash"
    folder.mkdir()
    (folder / "a.webp").write_bytes(b"x")
    monkeypatch.setattr(S, "splash_dir", lambda: folder)
    assert S.splash_file("a.webp") == folder / "a.webp"
    for bad in ("../a.webp", "a.txt", "", "sub/a.webp", "missing.png"):
        assert S.splash_file(bad) is None


def test_the_route_serves_from_the_folder(tmp_path, monkeypatch):
    """source: shape"""
    folder = tmp_path / "splash"
    folder.mkdir()
    (folder / "a.webp").write_bytes(b"WEBPDATA")
    monkeypatch.setattr(S, "splash_dir", lambda: folder)
    conn = _Conn()
    assert H._serve_splash(conn, "/splash/a.webp") is True
    assert b"200 OK" in conn.out and b"image/webp" in conn.out and conn.out.endswith(b"WEBPDATA")
    bad = _Conn()
    assert H._serve_splash(bad, "/splash/..%2Fconfig.json") is True and b"404" in bad.out
    assert H._serve_splash(_Conn(), "/css/face.css") is False


def test_the_curtain_shows_this_launchs_splash(tmp_path, monkeypatch):
    """source: shape"""
    folder = tmp_path / "splash"
    folder.mkdir()
    (folder / "joker.webp").write_bytes(b"x")
    monkeypatch.setattr(S, "splash_dir", lambda: folder)
    conn = _Conn()
    H._serve_static(conn, "/", ASSETS, dress={"splash": "joker.webp"})
    assert b'<img id="curtain-img" src="/splash/joker.webp" alt="" draggable="false">' in conn.out
    none = _Conn()
    H._serve_static(none, "/", ASSETS, dress={"splash": ""})
    assert H._CURTAIN_IMG in none.out                  # hidden: black and loading…
