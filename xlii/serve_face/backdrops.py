"""The tape background — global pairings over any skin (2026-10-03).

Owner: "a config setting to control the two modes bg … optional for all [the
themes] … you can pick pairing a, b, or c … but the pairings are customizable.
point to your own bg somewhere". And: "global, but let skins keep their own as
the default".

One choice, ``face_backdrop``:

* ``skin`` (default) — whatever the theme ships: the posture stamps and any
  tape texture (scanlines, grid, page art);
* a pairing name — the owner's two images, one for talk and one for lab, over
  ANY skin, with how they sit (``stamp`` centred · ``cover`` · ``tile``), an
  opacity, and whether the skin's texture stays (``texture: keep``) or goes
  (the default);
* off — Options → background (``face_background = false``), which now also
  strips the skin's textures, not only the stamp.

``face_backdrops`` holds the pairings::

    {"a": {"talk": "~/Pictures/dusk.png", "lab": "shop.jpg",
           "fit": "cover", "opacity": 0.12}}

A path is absolute, ``~``-relative, or relative to ``<config>/backdrops/``. The
face never asks for a path: ``/backdrop/<pairing>/<talk|lab>`` resolves to the
one file that pairing names, and only an image under the size cap.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

BACKDROP_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
FITS = ("stamp", "cover", "tile")
POSTURES = ("talk", "lab")
RESERVED = ("skin", "off")
DEFAULT_OPACITY = 0.12
_MAX_BYTES = 8 * 1024 * 1024
DROP_DEFAULT_FIT = "cover"            # a dropped or a seat's pair reads as a wallpaper: cover, a quarter strong
DROP_DEFAULT_OPACITY = 0.25
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")


@dataclass(frozen=True)
class Backdrop:
    name: str
    talk: Path
    lab: Path
    fit: str
    opacity: float
    keep_texture: bool


def backdrops_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "backdrops"


def _resolve_image(raw: Any) -> tuple[Optional[Path], str]:
    text = str(raw or "").strip()
    if not text:
        return None, "no file named"
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = backdrops_dir() / p
    try:
        p = p.resolve()
        if not p.is_file():
            return None, f"{text}: not found"
        if p.suffix.lower() not in BACKDROP_EXTS:
            return None, f"{text}: not a png / jpg / webp / gif"
        if p.stat().st_size > _MAX_BYTES:
            return None, f"{text}: larger than 8 MB"
    except (OSError, ValueError) as e:
        return None, f"{text}: {type(e).__name__}"
    return p, ""


def parse_backdrops(cfg: Any) -> tuple[dict[str, Backdrop], list[str]]:
    """The usable pairings, and why any others were refused."""
    raw = getattr(cfg, "face_backdrops", None) or {}
    out: dict[str, Backdrop] = {}
    problems: list[str] = []
    if not isinstance(raw, dict):
        return out, ["face_backdrops must be an object"]
    for name, spec in raw.items():
        key = str(name).strip().lower()
        if not _NAME.match(key) or key in RESERVED:
            problems.append(f"{name!r}: not a usable pairing name")
            continue
        if not isinstance(spec, dict):
            problems.append(f"{key}: expected an object")
            continue
        talk, why_t = _resolve_image(spec.get("talk"))
        lab, why_l = _resolve_image(spec.get("lab"))
        if talk is None and lab is None:
            problems.append(f"{key}: {why_t}")
            continue
        # One image is fine — it stands for both postures.
        talk = talk or lab
        lab = lab or talk
        fit = str(spec.get("fit") or "stamp").strip().lower()
        if fit not in FITS:
            problems.append(f"{key}: fit must be stamp, cover or tile")
            fit = "stamp"
        try:
            opacity = float(spec.get("opacity", DEFAULT_OPACITY))
        except (TypeError, ValueError):
            opacity = DEFAULT_OPACITY
        opacity = min(1.0, max(0.02, opacity))
        keep = str(spec.get("texture") or "drop").strip().lower() == "keep"
        out[key] = Backdrop(key, talk, lab, fit, round(opacity, 3), keep)
    return out, problems


def backdrop_choice(cfg: Any) -> str:
    """``off`` · ``skin`` · a pairing name (an unknown name falls back to skin)."""
    if not bool(getattr(cfg, "face_background", True)):
        return "off"
    pick = str(getattr(cfg, "face_backdrop", "") or "skin").strip().lower()
    if pick in ("", "skin"):
        return "skin"
    return pick if pick in parse_backdrops(cfg)[0] else "skin"


def backdrop_file(name: str, posture: str, cfg: Any) -> Optional[Path]:
    """The one file ``/backdrop/<name>/<posture>`` may serve, or None."""
    if posture not in POSTURES:
        return None
    b = parse_backdrops(cfg)[0].get((name or "").strip().lower())
    if b is None:
        return None
    return b.talk if posture == "talk" else b.lab


def seat_backdrop_state(seat: str) -> Optional[dict]:
    """seat-look L3 — follow and snap back: while *seat* has the mouth the
    tape shows its own talk / lab pair when it has one (``look/talk`` and/or
    ``look/lab``; one stands for both), as a pairing would: cover at the drop
    default, the skin's texture dropped. A seat with an icon only, or none,
    returns None and the owner's choice stands. Nothing is persisted.

    The pair is built from what the ``/look`` route will serve (``look_file``:
    the roster and the file), so a folder left behind by ``/seat rm`` is
    nothing — never a blank tape on a 404."""
    if not seat:
        return None
    try:
        from xlii.seat_look import look_file, look_url

        talk, lab = look_file(seat, "talk"), look_file(seat, "lab")
    except Exception:  # noqa: BLE001 — no look folder, no seat: the owner's choice
        return None
    if talk is None and lab is None:
        return None
    # one image stands for both: the url names the file that exists (the route serves only those)
    talk_url = look_url(seat, "talk", talk) if talk is not None else look_url(seat, "lab", lab)
    lab_url = look_url(seat, "lab", lab) if lab is not None else talk_url
    return {"mode": "custom", "name": f"seat:{seat}", "seat": seat,
            "talk": talk_url, "lab": lab_url,
            "fit": DROP_DEFAULT_FIT, "opacity": DROP_DEFAULT_OPACITY, "texture": "drop"}


def backdrop_state(cfg: Any, *, seat: str = "") -> dict:
    """What the face paints: mode, and for a pairing its two urls and how
    they sit. The urls carry the file's mtime so a swapped image repaints.
    With *seat* (the one that has the mouth) the seat's own pair wins while
    it talks and the owner's choice returns when it hands back (L3); the
    owner's ``off`` is never overridden."""
    mode = backdrop_choice(cfg)
    if mode == "off":
        return {"mode": mode}
    own = seat_backdrop_state(seat) if seat else None
    if own is not None:
        return own
    if mode == "skin":
        return {"mode": mode}
    b = parse_backdrops(cfg)[0][mode]

    def url(posture: str, p: Path) -> str:
        try:
            v = int(p.stat().st_mtime)
        except OSError:
            v = 0
        return f"/backdrop/{b.name}/{posture}?v={v}"

    return {"mode": "custom", "name": b.name, "talk": url("talk", b.talk),
            "lab": url("lab", b.lab), "fit": b.fit, "opacity": b.opacity,
            "texture": "keep" if b.keep_texture else "drop"}


# ----------------------------------------------------------------- the drop page
# Owner, 2026-10-05: "we need to create a drag and drop page for new bg image
# changes. the other way of finding the config folder is too cumbersome for a
# gui this fancy". The page writes ONE pairing, ``mine``, under
# ``<config>/backdrops/mine/<talk|lab>.<ext>`` and points face_backdrop at it;
# the JSON pairings stay for anyone who wants to write them by hand.

DROP_PAIRING = "mine"


def _pairs_of(cfg: Any) -> dict:
    """face_backdrops as a dict copy whatever shape config holds; a pairing
    that is not an object reads as empty (parse_backdrops refuses it by name)."""
    raw = getattr(cfg, "face_backdrops", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _spec_of(pairs: dict, pairing: str) -> dict:
    cur = pairs.get(pairing)
    return dict(cur) if isinstance(cur, dict) else {}


def _by_name(why: str, raw: Any) -> str:
    """A problem text names the file, never the owner's folders."""
    text = str(raw or "")
    return why.replace(text, Path(text).name) if text else why


_MAGIC = ((b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"GIF87a", ".gif"), (b"GIF89a", ".gif"))


MAX_PIXELS = 25_000_000       # a backdrop or a look at most 25 MP: the 8 MB byte cap does not bound pixels


def image_too_large(data: bytes) -> str:
    """'' when the image's header says it fits MAX_PIXELS, else the reason.
    Header only — nothing is decoded — so a 20 KB decompression bomb that
    would unpack to gigapixels in the browser or in Pillow is refused by its
    declared size, cheaply."""
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
    except Exception as e:  # noqa: BLE001 — unreadable to Pillow: not an image we can show
        return f"not a readable image ({type(e).__name__})"
    if w * h > MAX_PIXELS:
        return f"image too large ({w}x{h}); at most {MAX_PIXELS // 1_000_000} MP"
    return ""


def sniff_image(data: bytes) -> str:
    """The extension the BYTES say they are (never the dropped name): png ·
    jpg · gif · webp, or '' for anything else."""
    head = bytes(data[:16] or b"")
    for magic, ext in _MAGIC:
        if head.startswith(magic):
            return ext
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return ""


def save_dropped_image(posture: str, data: bytes, *, pairing: str = DROP_PAIRING) -> tuple[str, str]:
    """Write a dropped image as the pairing's *posture* file. Returns the
    config-relative path (``mine/talk.png``) or ('', why). The bytes are
    sniffed for the type, capped at the backdrop size, written atomically;
    the posture's previous file of another type is removed so the pairing
    names one file."""
    if posture not in POSTURES:
        return "", f"posture must be talk or lab, not {posture!r}"
    if not _NAME.match(pairing or "") or pairing in RESERVED:
        return "", f"{pairing!r}: not a usable pairing name"
    if not data:
        return "", "empty file"
    if len(data) > _MAX_BYTES:
        return "", f"larger than {_MAX_BYTES // (1024 * 1024)} MB"
    ext = sniff_image(data)
    if not ext:
        return "", "not a png / jpg / webp / gif"
    too_big = image_too_large(data)
    if too_big:
        return "", too_big
    from xlii.atomicio import write_bytes_atomic

    d = backdrops_dir() / pairing
    try:
        d.mkdir(parents=True, exist_ok=True)
        write_bytes_atomic(d / f"{posture}{ext}", data)
        for old in d.glob(f"{posture}.*"):
            if old.suffix.lower() != ext:
                old.unlink(missing_ok=True)
    except OSError as e:
        return "", f"could not write under {d}: {type(e).__name__}"
    return f"{pairing}/{posture}{ext}", ""


def set_pairing_image(cfg: Any, posture: str, rel: str, *, pairing: str = DROP_PAIRING) -> dict:
    """Point the pairing's *posture* at *rel* and make the pairing the choice
    (background on). A first drop gets the drop defaults, cover at 25%."""
    pairs = _pairs_of(cfg)
    spec = _spec_of(pairs, pairing)
    spec[posture] = rel
    spec.setdefault("fit", DROP_DEFAULT_FIT)
    spec.setdefault("opacity", DROP_DEFAULT_OPACITY)
    pairs[pairing] = spec
    cfg.face_backdrops = pairs
    cfg.face_backdrop = pairing
    cfg.face_background = True
    return spec


def adjust_pairing(cfg: Any, *, pairing: str = DROP_PAIRING, fit: Any = None, opacity: Any = None,
                   texture: Any = None) -> tuple[bool, str]:
    """fit · opacity · texture on the pairing, each validated; junk is
    refused by name, nothing else moves."""
    pairs = _pairs_of(cfg)
    spec = _spec_of(pairs, pairing)
    if not (spec.get("talk") or spec.get("lab")):
        return False, "drop an image first"
    if fit is not None:
        if str(fit) not in FITS:
            return False, "fit must be stamp, cover or tile"
        spec["fit"] = str(fit)
    if opacity is not None:
        try:
            o = float(opacity)
        except (TypeError, ValueError):
            return False, "opacity must be a number"
        if not 0.02 <= o <= 1.0:
            return False, "opacity must be between 0.02 and 1"
        spec["opacity"] = round(o, 3)
    if texture is not None:
        if str(texture) not in ("keep", "drop"):
            return False, "texture must be keep or drop"
        spec["texture"] = str(texture)
    pairs[pairing] = spec
    cfg.face_backdrops = pairs
    return True, ""


def clear_pairing_image(cfg: Any, posture: str, *, pairing: str = DROP_PAIRING) -> tuple[bool, str]:
    """Forget the pairing's *posture* image and delete its file; when nothing
    is left the pairing goes and the choice falls back to the skin."""
    if posture not in POSTURES:
        return False, f"posture must be talk or lab, not {posture!r}"
    pairs = _pairs_of(cfg)
    spec = _spec_of(pairs, pairing)
    rel = spec.pop(posture, None)
    if isinstance(rel, str) and rel:
        p = Path(rel).expanduser()
        if not p.is_absolute():
            p = backdrops_dir() / p
        try:
            if p.resolve().is_relative_to(backdrops_dir().resolve()):   # only the page's own files are deleted
                p.unlink(missing_ok=True)
        except (OSError, ValueError):
            # best-effort delete; a stale path must not block clearing the pairing
            pass
    if spec.get("talk") or spec.get("lab"):
        pairs[pairing] = spec
    else:
        pairs.pop(pairing, None)
        if str(getattr(cfg, "face_backdrop", "") or "") == pairing:
            cfg.face_backdrop = "skin"
    cfg.face_backdrops = pairs
    return True, ""


def page_state(cfg: Any, *, pairing: str = DROP_PAIRING) -> dict:
    """What the drop page shows: the choice, the pairing's two sides (file
    name, a url the face can paint, a problem if the file is gone), fit,
    opacity, texture, and the folder, so a person can still find it."""
    mode = backdrop_choice(cfg)
    pairs, problems = parse_backdrops(cfg)
    spec = _spec_of(_pairs_of(cfg), pairing)
    b = pairs.get(pairing)

    def side(posture: str) -> dict:
        raw = spec.get(posture)
        if not isinstance(raw, str) or not raw:
            return {"file": "", "url": "", "problem": "not a file name" if raw else ""}
        p, why = _resolve_image(raw)
        url = ""
        if p is not None and b is not None:
            try:
                v = int(p.stat().st_mtime)
            except OSError:
                v = 0
            url = f"/backdrop/{pairing}/{posture}?v={v}"
        return {"file": Path(raw).name, "url": url, "problem": _by_name(why, raw)}

    if b is not None:
        fit, opacity, texture = b.fit, b.opacity, ("keep" if b.keep_texture else "drop")
    else:
        fit = str(spec.get("fit") or DROP_DEFAULT_FIT)
        fit = fit if fit in FITS else DROP_DEFAULT_FIT
        try:
            opacity = min(1.0, max(0.02, float(spec.get("opacity", DROP_DEFAULT_OPACITY))))
        except (TypeError, ValueError):
            opacity = DROP_DEFAULT_OPACITY
        texture = "keep" if str(spec.get("texture") or "") == "keep" else "drop"
    own = [p for p in problems if p.startswith(f"{pairing}:")]
    for key in ("talk", "lab"):
        own = [_by_name(p, spec.get(key)) for p in own]
    return {"type": "backdrop_page", "mode": mode, "name": pairing, "active": mode == pairing,
            "has_pairing": bool(spec.get("talk") or spec.get("lab")),
            "talk": side("talk"), "lab": side("lab"),
            "fit": fit, "opacity": opacity, "texture": texture,
            "problems": own, "dir": str(backdrops_dir() / pairing)}
