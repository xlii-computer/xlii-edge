"""A seat's look — the images that belong to an agent (proposals/seat-look.md L0).

Owner, 2026-10-05: "we can associate images with agents so they have icons and
bg switches … the image would be the face to the reply … they can drag and
drop their own image for them."

One folder per seat, ``~/.xlii/agents/<seat>/look/``, up to three files:
``icon.<ext>`` (the face to the reply), ``talk.<ext>`` and ``lab.<ext>`` (the
pair the tape shows while the seat has the mouth, L3). Presence is the fact:
there is no roster field. The writes are the backdrop page's — the bytes are
sniffed for the type, capped, written atomically — and an icon also gets its
small sizes (``icon@32.png`` …) derived by code at save time, so the strip
never scales a full-size painting and no model touches an image. The face
reads them through ``/look/<seat>/<role>[@size]`` which serves only this
folder's files.

Owner, 2026-10-07: "do the derived icon from the talk image." A seat with a
talk image and no icon of its own wears one cut from the talk image — the
same centre-cropped square at the same sizes — until an icon is dropped; the
dropped icon wins, and the derived one follows the talk image (rebuilt when
it changes, gone when it is cleared). On disk the derived icon is the sizes
alone, ``icon@32.png`` … with no ``icon.<ext>`` beside them: presence stays
the fact, and ``seat_look(seat)["icon"]`` stays the seat's own. The sizes know what they
were cut from: ``.sizes-from`` beside them names the file (its name, mtime
and size, and the file itself: its inode and change time, :func:`_stamp`);
sizes that do not match the file they should stand for — an icon
deleted by hand, an icon dropped by hand on a talk-only seat, a talk image
moved in with an older date — are cut again on the next read.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any, Optional

__all__ = ["LOOK_ROLES", "ICON_SIZES", "valid_seat_name", "look_dir", "seat_look", "seat_icon", "save_look_image",
           "clear_look", "look_file", "look_url", "seat_looks", "look_state", "THRONE_LOOK", "THRONE_NAMES",
           "look_owner"]

LOOK_ROLES = ("icon", "talk", "lab")
ICON_SIZES = (32, 64, 256)
# speak-easy #79: the throne (the owner's Mojo chat, the address the daemon
# itself speaks as) keeps its look in the same store under this key, and the
# daemon wears it as its photo. ``/seat look throne|mojo …`` names it.
THRONE_LOOK = "throne"
THRONE_NAMES = frozenset({"throne", "mojo"})
MAX_BYTES = 8 * 1024 * 1024          # the backdrop cap, the same for a seat's images
_ROLE_FILE = re.compile(r"^(icon|talk|lab)(?:@(32|64|256))?$")
_SIZES_FROM = ".sizes-from"           # beside icon@N.png: the stamp (:func:`_stamp`) of what they were cut from
_IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")   # the four the writer takes: Pillow opens nothing else here
_LOCK = threading.Lock()              # one process's writers and menders take turns in a look folder
_uncut: dict[str, str] = {}           # source file → its stamp when it could not be cut: not retried each read


def valid_seat_name(seat: str) -> bool:
    """The roster's own name rule (persona.is_valid_name) and a safe folder
    stem: no separators, no dot-dot, no NUL."""
    s = str(seat or "")
    if not s or "/" in s or "\\" in s or ".." in s or "\x00" in s:
        return False
    try:
        from xlii.persona import is_valid_name

        return bool(is_valid_name(s))
    except Exception:  # noqa: BLE001
        return False


def look_dir(seat: str) -> Path:
    from xlii.project_paths import agent_home

    return agent_home(seat) / "look"


def _role_files(d: Path, role: str) -> list[Path]:
    try:
        return sorted(p for p in d.glob(f"{role}.*") if p.is_file())
    except OSError:
        return []


def seat_look(seat: str) -> dict[str, Optional[Path]]:
    """``{icon, talk, lab}`` → the file or None. A seat with no folder, or a
    name the roster could not hold, reads as nothing — never an error."""
    out: dict[str, Optional[Path]] = {r: None for r in LOOK_ROLES}
    if not valid_seat_name(seat):
        return out
    d = look_dir(seat)
    if not d.is_dir():
        return out
    for role in LOOK_ROLES:
        files = _role_files(d, role)
        out[role] = files[0] if files else None
    return out


def seat_icon(seat: str) -> tuple[Optional[Path], bool]:
    """The icon the face wears for *seat*: ``(file, derived)``. The seat's own
    ``icon.<ext>`` when it has one (derived=False); else, when it has a talk
    image, the square cut from it (derived=True — the file is the largest
    size, cut now if the sizes are missing or were cut from something else);
    else ``(None, False)``. A derived icon that could not be cut reads as
    none: the stroke mark stands in, as before."""
    icon, derived, _sizes = _icon_files(seat)
    return icon, derived


def _icon_files(seat: str) -> tuple[Optional[Path], bool, dict[int, Path]]:
    """``(icon, derived, sizes)``: the icon the face wears and the sizes that
    stand for it — only sizes cut from that very file, mended on read when
    they are not (an icon dropped by hand gets its own, a deleted one takes
    its sizes along)."""
    look = seat_look(seat)
    d = look_dir(seat)
    if look["icon"] is not None:
        return look["icon"], False, _sizes_for(d, "icon", look["icon"])
    talk = look["talk"]
    if talk is None:
        return None, False, {}
    sizes = _sizes_for(d, "talk", talk)
    big = sizes.get(ICON_SIZES[-1])
    return (big, True, sizes) if big is not None else (None, False, {})


def _stamp(src: Path) -> str:
    """What tells one picture from the next: its name, times and size, and
    the file itself (its inode). Times alone do not: on a fast machine two
    saves land in one clock tick (speak-easy #42: 1,992 of 2,000 pairs of
    writes on a 4 ms tick), and two pictures of one size were taken for one,
    so the second's icon was never cut. A save replaces the file
    (``write_bytes_atomic``), so every save is a new inode."""
    st = src.stat()
    return f"{src.name}\t{st.st_mtime_ns}\t{st.st_size}\t{st.st_ino}\t{st.st_ctime_ns}"


def _sizes_fresh(d: Path, stamp: str, files: dict[int, Path]) -> bool:
    try:
        return (d / _SIZES_FROM).read_text() == stamp and all(p.is_file() for p in files.values())
    except OSError:
        return False


def _sizes_for(d: Path, role: str, src: Path, data: Optional[bytes] = None) -> dict[int, Path]:
    """The ``icon@N.png`` that stand for *src* (the seat's own icon, or its
    talk image when it has no icon): ``{size: file}`` when they exist and
    ``.sizes-from`` says they were cut from this very file, else cut now and
    written; ``{}`` when *src* cannot be cut. The read path never follows a
    file out of the folder, never reads one over the cap, opens only the
    four types the writer takes, and does not retry a file it could not cut
    (or write beside) until that file changes. Nothing is cleared first: each
    size is replaced atomically, the stamp last, so a failure leaves what was
    there and the next read tries again. Under the lock, what is written is
    checked once more against the folder (the file unchanged, no icon of the
    seat's own landed while a talk image was being cut) — a writer that
    raced is not undone; the writer hands the bytes it has just checked."""
    files = {n: d / f"icon@{n}.png" for n in ICON_SIZES}
    try:
        stamp = _stamp(src)
    except OSError:
        return {}
    if _sizes_fresh(d, stamp, files):
        return files
    key = str(src)
    if _uncut.get(key) == stamp:
        return {}
    if data is None:
        try:
            if src.stat().st_size > MAX_BYTES or src.resolve().parent != d.resolve():
                _uncut[key] = stamp
                return {}
            data = src.read_bytes()
        except OSError:
            return {}
        from xlii.serve_face.backdrops import sniff_image

        if not sniff_image(data):
            _uncut[key] = stamp                   # placed by hand and not one of ours: never handed to a decoder
            return {}
    sizes, why = _derive_icon_sizes(data)
    if why:
        _uncut[key] = stamp
        return {}
    with _LOCK:
        try:
            if _stamp(src) != stamp or (role == "talk" and _role_files(d, "icon")):
                return {}                         # the folder moved on while the picture was cut
            _write_sizes(d, stamp, sizes)
        except OSError:
            _uncut[key] = stamp
            return {}
    return files


def _write_sizes(d: Path, stamp: str, sizes: list[tuple[int, bytes]]) -> None:
    """Each size replaced atomically, then the stamp that says what they were
    cut from — a crash between leaves a stamp that does not match, and the
    next read cuts again. Callers hold the lock."""
    from xlii.atomicio import write_bytes_atomic

    for n, png in sizes:
        write_bytes_atomic(d / f"icon@{n}.png", png)
    write_bytes_atomic(d / _SIZES_FROM, stamp.encode())


def _clear_icon_sizes(d: Path) -> None:
    for p in list(d.glob("icon@*.png")) + [d / _SIZES_FROM]:
        try:
            if p.is_file() and p.resolve().parent == d.resolve():
                p.unlink(missing_ok=True)
        except OSError:
            pass


def _derive_icon_sizes(data: bytes) -> tuple[list[tuple[int, bytes]], str]:
    """The ``icon@32.png`` … bytes for an icon: square, centre-cropped, PNG,
    rendered in memory BEFORE anything is written, so a failure changes no
    file. The header is checked before any decode (the byte cap does not
    bound pixels), a JPEG decodes at a draft size, the first frame of an
    animation is the icon. Returns (sizes, '') or ([], why)."""
    import io

    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data), formats=_IMAGE_FORMATS) as im:
            w, h = im.size
            if w * h > _max_pixels():
                return [], f"image too large ({w}x{h}); at most {_max_pixels() // 1_000_000} MP"
            side = min(w, h)
            if im.format == "JPEG":
                im.draft("RGB", (side, side))
            try:
                ImageOps.exif_transpose(im, in_place=True)
            except TypeError:  # an older Pillow without in_place
                im = ImageOps.exif_transpose(im)
            im = im.convert("RGBA")
            side = min(im.size)
            left, top = (im.width - side) // 2, (im.height - side) // 2
            square = im.crop((left, top, left + side, top + side))
            out: list[tuple[int, bytes]] = []
            for n in ICON_SIZES:
                buf = io.BytesIO()
                square.resize((n, n), Image.LANCZOS).save(buf, format="PNG")
                out.append((n, buf.getvalue()))
            return out, ""
    except Exception as e:  # noqa: BLE001 — named, and the save is refused
        return [], f"icon not readable ({type(e).__name__})"


def _max_pixels() -> int:
    from xlii.serve_face.backdrops import MAX_PIXELS

    return MAX_PIXELS


def check_look_bytes(role: str, data: bytes) -> tuple[str, list[tuple[int, bytes]], str]:
    """The writer's rules on *data* for *role*, without writing: the type by
    header, the byte and pixel caps, and for an icon the derived sizes (an
    icon the strip cannot draw is no icon). Returns ``(ext, icon sizes, '')``
    or ``('', [], why)``. L4: Iris's proposal runs the same checks, so a line
    the owner approves is one the writer will take."""
    if role not in LOOK_ROLES:
        return "", [], f"role must be icon, talk or lab, not {role!r}"
    if not data:
        return "", [], "empty file"
    if len(data) > MAX_BYTES:
        return "", [], f"larger than {MAX_BYTES // (1024 * 1024)} MB"
    from xlii.serve_face.backdrops import image_too_large, sniff_image

    ext = sniff_image(data)
    if not ext:
        return "", [], "not a png / jpg / webp / gif"
    too_big = image_too_large(data)
    if too_big:
        return "", [], too_big
    sizes: list[tuple[int, bytes]] = []
    if role == "icon":
        sizes, why = _derive_icon_sizes(data)
        if why:
            return "", [], why
    return ext, sizes, ""


def save_look_image(seat: str, role: str, data: bytes) -> tuple[str, str]:
    """Write *data* as the seat's *role* image. Returns (``<role>.<ext>``, '')
    or ('', why). The role's previous file of another type is removed; an
    icon's small sizes are rebuilt."""
    if not valid_seat_name(seat):
        return "", f"{seat!r}: not a seat name"
    ext, sizes, why = check_look_bytes(role, data)
    if why:
        return "", why
    from xlii.atomicio import write_bytes_atomic

    d = look_dir(seat)
    try:
        d.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            write_bytes_atomic(d / f"{role}{ext}", data)
            for old in d.glob(f"{role}.*"):
                if old.suffix.lower() != ext:
                    old.unlink(missing_ok=True)
            if role == "icon":
                _clear_icon_sizes(d)                 # the sizes always match the icon they stand for
                _write_sizes(d, _stamp(d / f"{role}{ext}"), sizes)
        if role == "talk" and not _role_files(d, "icon"):
            _sizes_for(d, "talk", d / f"{role}{ext}", data)   # the derived icon follows the talk image
    except OSError as e:
        return "", f"could not write under {d}: {type(e).__name__}"
    return f"{role}{ext}", ""


def save_look_file(seat: str, role: str, path: Any) -> tuple[str, str]:
    """L4: the seat's *role* image from a file the owner already has (a
    generated picture, a GIMP export) — read whole, capped, then the same
    rules as a drop. Returns (``<role>.<ext>``, '') or ('', why). The file
    is read, never moved: the look folder gets its own copy."""
    p = Path(os.path.expanduser(str(path or "")))
    if not str(path or "").strip():
        return "", "need an image file"
    try:
        if not p.is_file():
            return "", f"no such file: {path}"
        if p.stat().st_size > MAX_BYTES:
            return "", f"{p.name}: larger than {MAX_BYTES // (1024 * 1024)} MB"
        data = p.read_bytes()
    except OSError as e:
        return "", f"{p.name}: {type(e).__name__}"
    name, why = save_look_image(seat, role, data)
    return name, (f"{p.name}: {why}" if why else "")


def clear_look(seat: str, role: str) -> tuple[bool, str]:
    """Forget the seat's *role* image: the file and, for an icon, its sizes.
    Only files inside the look folder are ever touched. Clearing what is not
    there is nothing to do, not an error (the commands say so themselves)."""
    if not valid_seat_name(seat):
        return False, f"{seat!r}: not a seat name"
    if role not in LOOK_ROLES:
        return False, f"role must be icon, talk or lab, not {role!r}"
    d = look_dir(seat)
    if not d.is_dir():
        return True, ""
    try:
        with _LOCK:
            own_icon = bool(_role_files(d, "icon"))
            sizes_go = role == "icon" or (role == "talk" and not own_icon)   # the sizes go with what they were cut from
            for p in list(d.glob(f"{role}.*")):
                if p.is_file() and p.resolve().parent == d.resolve():
                    p.unlink(missing_ok=True)
            if sizes_go:
                _clear_icon_sizes(d)
        if role == "icon":
            talk = _role_files(d, "talk")
            if talk:
                _sizes_for(d, "talk", talk[0])        # back to the icon cut from the talk image
    except OSError as e:
        return False, f"could not clear under {d}: {type(e).__name__}"
    return True, ""


def look_file(seat: str, name: str) -> Optional[Path]:
    """The one file ``/look/<seat>/<name>`` may serve: ``icon`` · ``talk`` ·
    ``lab`` · ``icon@32|64|256``. Anything else, or a seat the roster does
    not hold, is None."""
    m = _ROLE_FILE.match(str(name or ""))
    if not m or not valid_seat_name(seat) or not _roster_has(seat):
        return None
    role, size = m.group(1), m.group(2)
    if size and role != "icon":
        return None                               # only the icon has derived sizes: talk@32 is nothing
    if role != "icon":
        return seat_look(seat)[role]
    icon, _derived, sizes = _icon_files(seat)
    if icon is None:
        return None
    if size:
        return sizes.get(int(size), icon)         # no size cut from this icon: the original (or the largest derived size) stands in
    return icon


def roster_seat(seat: str) -> bool:
    """True when the roster holds *seat* — the face asks before it follows a
    named persona's look (a persona that is not a seat has none)."""
    return valid_seat_name(seat) and _roster_has(seat)


def look_owner(name: str) -> Optional[tuple[str, str]]:
    """What ``/seat look <name>`` writes to: ``(key, label)`` — a roster
    seat's own look, or, for ``throne``/``mojo`` when no seat holds that name,
    the throne's (speak-easy #79); None when the name is neither."""
    n = str(name or "").strip()
    if roster_seat(n):
        return n, n
    if n.lower() in THRONE_NAMES:
        return THRONE_LOOK, "the throne"
    return None


def _roster_has(seat: str) -> bool:
    try:
        from xlii.roster import load_roster

        return str(seat) in load_roster().seats
    except Exception:  # noqa: BLE001 — no roster: no seat
        return False


def _mtime(p: Path) -> int:
    try:
        return int(p.stat().st_mtime)
    except OSError:
        return 0


def look_url(seat: str, role: str, p: Optional[Path], *, size: Optional[int] = None) -> str:
    if p is None:
        return ""
    tag = f"@{size}" if size and role == "icon" else ""
    return f"/look/{seat}/{role}{tag}?v={_mtime(p)}"


def seat_looks(names: Any) -> dict[str, dict[str, str]]:
    """``{seat: {icon, icon32, icon64, talk, lab}}`` urls for the seats that
    have any image — what chrome_state hands the face so the strip and the
    tape paint without a second round trip."""
    out: dict[str, dict[str, str]] = {}
    for name in names or ():
        look = seat_look(str(name))
        if not any(look.values()):
            continue
        icon, _derived = seat_icon(str(name))
        out[str(name)] = {"icon": look_url(name, "icon", icon),
                          "icon32": look_url(name, "icon", icon, size=32),
                          "icon64": look_url(name, "icon", icon, size=64),
                          "talk": look_url(name, "talk", look["talk"]),
                          "lab": look_url(name, "lab", look["lab"])}
    return out


def look_state(seat: str) -> dict:
    """The drop page's view of one seat: each role's file name and url. An
    icon cut from the talk image has no file of its own (``file`` is empty,
    nothing to clear) but a url and ``derived: True``, so the square shows it
    and says where it came from."""
    look = seat_look(seat)
    st = {"seat": seat, "dir": str(look_dir(seat)),
          **{role: {"file": p.name if p else "", "url": look_url(seat, role, p), "problem": ""}
             for role, p in look.items()}}
    icon, derived = seat_icon(seat)
    st["icon"]["derived"] = derived
    if derived:
        st["icon"]["url"] = look_url(seat, "icon", icon)
    return st
