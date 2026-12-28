"""The launch splash: a random image from the owner's splash folder (2026-10-01).

Since 2026-11-08 the shipped set is the edge build's zodiac picture, drawn
for its sign and animal from the XLII mark (scripts/zodiac_splash.py); the
four stock pictures are gone. :func:`sync_zodiac` keeps that one current in
the rotation.

Owner: "why cant it be random? i will just load a few as i create em. swap em
out." One folder holds the rotation — ``<config>/splash/`` (``~/.config/xlii/
splash/`` by default). Any png / jpg / webp / gif in it can be the splash; the
next launch picks one at random. The folder is created on first use with the
shipped set (``face_assets/img/splash/``) so there are real files to swap; an
EMPTY folder means no image — black and "loading…" only.

The desktop's boot page picks first (its Rust side reads the same folder) and
passes the name in the face URL (``?splash=<name>``) so the face's curtain shows
the SAME image. A browser face without one picks here.

seat-look L4 — the cast: a roster seat with a talk image joins the rotation as
``look:<seat>`` (served by its own ``/look/<seat>/talk`` route, nothing copied
here). The desktop's Rust picker draws from the same two sets — the roster
taken all-or-nothing the way the kernel takes it, the talk file the way this
route picks it — and passes ``splash=look:<seat>`` the way it passes a file
name, so the boot page and the curtain show the same picture there too. An
emptied folder is still the owner's "no image": the cast never overrides it,
on either side.
"""

from __future__ import annotations

import random
import re
import shutil
from pathlib import Path
from typing import Optional

SPLASH_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
_MAX_BYTES = 8 * 1024 * 1024


def splash_dir() -> Path:
    from xlii.config import GLOBAL_CONFIG_DIR

    return Path(GLOBAL_CONFIG_DIR) / "splash"


def shipped_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "face_assets" / "img" / "splash"


def shipped_images() -> list[Path]:
    try:
        return sorted(p for p in shipped_dir().glob("*") if p.is_file() and p.suffix.lower() in SPLASH_EXTS)
    except OSError:
        return []


# The zodiac splash (owner 2026-11-08): an edge build ships ONE picture drawn
# for its sign and animal, ``zodiac-<sign>-<animal>.webp``, from the XLII mark
# (scripts/zodiac_splash.py). It joins the owner's rotation, and a later build
# swaps it for the new sign — unless the owner deleted it, which stays so.
# ``.zodiac`` in the folder names the one this folder was given.
ZODIAC_MARK = ".zodiac"
_ZODIAC = re.compile(r"zodiac-[a-z]+-[a-z]+\.(?:webp|png|jpg)")


def shipped_zodiac() -> Optional[Path]:
    picks = [p for p in shipped_images() if _ZODIAC.fullmatch(p.name)]
    return picks[-1] if picks else None


def sync_zodiac(folder: Optional[Path] = None) -> None:
    """Bring the shipped zodiac picture into the rotation: added once to a
    folder that holds pictures (an emptied folder is the owner's "no image"),
    swapped for the new sign's while the owner keeps it, and never brought
    back once the owner removed it. Never raises."""
    folder = folder or splash_dir()
    new = shipped_zodiac()
    if new is None or not folder.is_dir():
        return
    mark = folder / ZODIAC_MARK
    try:
        given = mark.read_text(encoding="utf-8").strip() if mark.is_file() else None
        if given == new.name:
            return
        if given is None:
            if not splash_names(folder):
                return                                   # the owner's empty folder: no image, no zodiac
        elif not (folder / given).is_file():
            return                                       # the owner took it out: it stays out
        else:
            (folder / given).unlink()                    # last sign's picture, ours to replace
        shutil.copy2(new, folder / new.name)
        mark.write_text(new.name + "\n", encoding="utf-8")
    except OSError:
        pass  # the rotation is a courtesy; the launch goes on with what is there


def ensure_splash_dir(folder: Optional[Path] = None) -> Path:
    """Create the folder with the shipped set the first time. A folder that
    exists — even empty, the owner's choice — is never refilled (only the
    zodiac picture is kept current: :func:`sync_zodiac`). A build that ships
    no picture creates no folder: an empty one made here would read as the
    owner's "no image" forever."""
    folder = folder or splash_dir()
    if folder.exists():
        sync_zodiac(folder)
        return folder
    shipped = shipped_images()
    if not shipped:
        return folder
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for src in shipped:
            shutil.copy2(src, folder / src.name)
        zodiac = shipped_zodiac()
        if zodiac is not None:
            (folder / ZODIAC_MARK).write_text(zodiac.name + "\n", encoding="utf-8")
    except OSError:
        pass  # splash folder is optional; face falls back to shipped art
    return folder


def splash_names(folder: Optional[Path] = None) -> list[str]:
    folder = folder or splash_dir()
    try:
        return sorted(p.name for p in folder.iterdir()
                      if p.is_file() and p.suffix.lower() in SPLASH_EXTS and _NAME.fullmatch(p.name))
    except OSError:
        return []


def splash_file(name: str, folder: Optional[Path] = None) -> Optional[Path]:
    """The image *name* in the splash folder, or None. Only a plain file name
    with an image extension — never a path."""
    name = (name or "").strip()
    if not _NAME.fullmatch(name) or Path(name).suffix.lower() not in SPLASH_EXTS:
        return None
    folder = folder or splash_dir()
    p = folder / name
    try:
        if p.is_file() and p.stat().st_size <= _MAX_BYTES:
            return p
    except OSError:
        return None
    return None


LOOK_PREFIX = "look:"            # a cast pick: "look:<seat>" → the seat's talk image (seat-look L4)


def cast_names() -> list[str]:
    """``look:<seat>`` for every roster seat with a talk image — the cast
    joins the rotation, so a new seat's art reaches the door by itself."""
    try:
        from xlii.roster import load_roster
        from xlii.seat_look import look_file

        return [f"{LOOK_PREFIX}{name}" for name in sorted(load_roster().seats) if look_file(name, "talk") is not None]
    except Exception:  # noqa: BLE001 — no roster, no cast
        return []


def splash_src(name: str) -> str:
    """The url the curtain shows for a pick: ``/splash/<file>`` or, for a cast
    pick, the seat's own route — '' for anything that is not one of ours."""
    name = (name or "").strip()
    if name.startswith(LOOK_PREFIX):
        seat = name[len(LOOK_PREFIX):]
        try:
            from xlii.seat_look import look_file, look_url

            p = look_file(seat, "talk")
            return look_url(seat, "talk", p) if p is not None else ""
        except Exception:  # noqa: BLE001
            return ""
    return f"/splash/{name}" if splash_file(name) is not None else ""


def pick_splash(requested: str = "", folder: Optional[Path] = None) -> str:
    """The splash for this launch: the boot page's pick when it is valid,
    else a random one from the folder and the cast (a seat's talk image,
    ``look:<seat>``), else "" (no image)."""
    folder = ensure_splash_dir(folder)
    if requested and (splash_file(requested, folder) is not None
                      or (requested.startswith(LOOK_PREFIX) and requested in cast_names())):
        return requested
    names = splash_names(folder)
    if not names:
        return ""                                # an emptied folder: the owner's "no image" — the cast never overrides it
    return random.choice(names + cast_names())
