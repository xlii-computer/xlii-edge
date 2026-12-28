"""The film task's desk work — the ``film`` stock card (xlii/stock_plugins/film.md).

``python -m xlii.instrument_scripts.film <verb> --desk <desk> --name <film> …``
(proposals/grok-film.md G3). Two folders on the desk, both checked level by
level (no symlink on the way):

* **the house's**, ``.xlii/agents/house/film/<name>/`` — what the job checked
  and decides by: the cut list (the cutlist card writes it there), a copy of
  the owner's track (``audio/``), scribe's scenes once checked
  (``scenes.json``), the kept takes (``takes.json``);
* **Iris's production folder**, ``.xlii/agents/iris/film/<name>/`` — the folder
  the ``grok-video`` card pins: her reference pictures (``refs/``), the
  renders (``renders/``), the film, and what the stitch reads (``stitch/``).

A seat with write hands can still write the desk's ``.xlii`` (grok-film G3
review M1), so nothing the job decides by is trusted for being in the house's
folder: every verb that reads the cut list, the track or the scenes checks the
sha256 the step that wrote it answered (its ``pin``), and refuses a file that
changed since, by name. Nothing here spends or reaches the network; every file
written is NEW (one already there with the same bytes is kept — a resumed step
runs again).

* ``gather`` copies the owner's track into the house's ``audio/``, checks the
  cut list, makes Iris's folder; answers the pin ``cuts:<sha256>,track:<sha256>``.
  A film with no track (2026-10-18) gathers none: its cut list must be the
  even split of a length (mode ``even``), the house's ``audio/`` must hold no
  file, and the pin says so — ``cuts:<sha256>,track:none``; every later verb
  holds the job to it (a track that appears is refused, never used).
* ``cuts`` shows the cut list (pinned) as the owner approves it, each segment
  with the render that covers it on the film's engine and model
  (``film_engines``: grok-video or gemini-video, google-ecosphere G1) — a
  segment longer than the engine's longest render is refused.
* ``scenes`` reads scribe's answer on stdin (``data``: parsed as JSON and
  nothing else), checks it against the cut list and writes ``scenes.json`` in
  the house's folder; answers its sha256 (the each block's pin).
* ``check`` (before any render is asked): the cut list, the track and the
  scenes still what was checked, Iris's folder sane, ``film.mp4`` and
  ``stitch/`` not there yet; shows the scenes and which pictures are there.
* ``stage`` (after the takes): ``takes.json`` in the house's folder, and the
  pinned cut list, track and takes copied into Iris's ``stitch/`` for the
  stitch; answers the staged track's path — or, with no track, ``clips``: the
  stitch keeps each take's own sound (``grok-video stitch audio=clips``).
* ``canon`` (after gather, productions P1): the owner's reference pictures
  copied into Iris's ``refs/`` as new files, named by their file names; the
  answer is the names scribe writes the scenes with.
* ``missing`` (after the scenes): the refs the scenes name that are not in the
  folder — the only pictures Iris is asked to draw.
* ``receipt`` (after the stitch, productions P3): the job's last line — the
  film's path, length, scenes, rerolls and list-price spend, read from the
  folders; refused by name when there is no film.
* ``captions`` and ``caption`` (after the stitch, productions P5): the
  captions shown word for word — from the narration script, timed as its cut
  list was, or the owner's subtitle file — then, on the owner's yes, exactly
  that text laid on the film as a text track in a new ``film-captioned.mp4``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import stat
import sys
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, input_file, play, write_new

CUTS = "cuts.json"
SCENES = "scenes.json"
TAKES = "takes.json"
AUDIO = "audio"
RENDERS = "renders"
STAGE = "stitch"
FILM = "film.mp4"
HOUSE_PARTS = (".xlii", "agents", "house", "film")
READ_MAX = 1 << 20                     # a cut list, scenes.json: at most 1 MiB
REPLY_MAX = 1 << 20                    # scribe's answer, on stdin
REF_NAME = re.compile(r"refs/[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(png|jpg|jpeg|webp)")
TOLERANCE_S = 0.0015                   # a scene's start/end may differ from its cut by under 1.5 ms
SHA = re.compile(r"[0-9a-f]{64}")
NO_TRACK = "none"                      # the pin's track when the film has none
OWN_SOUND = "clips"                    # stage's answer then: the stitch's audio=clips
EVEN = "even"                          # the cut list of a film with no track (cutlist length=)
SCRIPTED = "scripted"                  # … read from a narration script (cutlist script=, productions P4)
FOOTAGE_MODE = "footage"               # … made of the owner's clips (cutlist footage=)
NO_TRACK_MODES = (EVEN, SCRIPTED, FOOTAGE_MODE)
# productions P4: a scene is rendered (and paid), the owner's clip, a held
# picture, or text on black; only a generated scene spends
GENERATED, KINDS = "generated", ("generated", "footage", "still", "title")
FOOTAGE = "footage"                    # Iris's folder of the owner's clips
LOCAL = "takes"                        # Iris's folder of the takes made here, free
FOOTAGE_SRC = re.compile(r"footage/[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(mp4|mov|m4v)")
STILL_SRC = re.compile(r"(refs|footage)/[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(png|jpg|jpeg|webp)")
TITLE_MAX = 200
PIN = re.compile(r"cuts:([0-9a-f]{64}),track:([0-9a-f]{64}|none)")
_SAFE = re.compile(r"[^A-Za-z0-9._-]")
DEFAULT_ENGINE = "grok-video"          # the film's renderer when none is named (film_engines)
_FENCE = re.compile(r"^```[A-Za-z0-9_-]*\s*\n(.*)\n```\s*$", re.S)

# The params this script parses as a stranger's data (grok-film G3 review L1):
# the card's ``data: true`` counts only where this agrees.
DATA_PARAMS = {"scenes": ("reply",), "caption": ("approved",)}


# --------------------------------------------------------------------------- #
#  the folders
# --------------------------------------------------------------------------- #

def _gv() -> Any:
    from xlii.instrument_scripts import grok_video

    return grok_video


def _name(name: str) -> str:
    gv = _gv()
    if not gv.FILM_NAME.fullmatch(str(name or "")):
        raise Refusal(f"name is the film's folder name (letters, digits, . _ -), got {gv.clean(name, 60)!r}")
    return name


def _walk(desk: str, parts: tuple, *, make: bool) -> Path:
    """``<desk>/<parts…>``, each level a real folder (made when *make*)."""
    gv = _gv()
    if not str(desk or "").strip():
        raise Refusal("no desk: the card passes --desk ${XLII_DESK}")
    walk = Path(os.path.normpath(os.path.expanduser(str(desk))))
    for part in parts:
        walk = walk / part
        if make:
            try:
                os.mkdir(walk, 0o755)
            except FileExistsError:
                pass
            except OSError as e:
                raise Refusal(f"cannot make {walk}: {gv.clean(e, 120)}") from None
        try:
            st = os.lstat(walk)
        except FileNotFoundError:
            raise Refusal(f"no such folder: {walk}") from None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise Refusal(f"refused: {walk} is not a real folder (a symlink or a file)")
    return walk


def house(desk: str, name: str, *, make: bool = False) -> Path:
    """The house's film folder, ``<desk>/.xlii/agents/house/film/<name>/``."""
    return _walk(desk, (*HOUSE_PARTS, _name(name)), make=make)


def production(desk: str, name: str, *, make: bool = False) -> Path:
    """Iris's production folder, checked the way ``grok-video`` checks it."""
    gv = _gv()
    if make:
        _walk(desk, (*gv.FILM_PARTS, _name(name)), make=True)
    return gv.production_folder(f"{gv.FILM_HOME}/{_name(name)}", desk)


def _sub(home: Path, name: str, *, make: bool) -> Path:
    """A plain folder inside one of the two (``audio/``, ``refs/``, ``stitch/``)."""
    p = home / name
    if make and not os.path.lexists(p):
        try:
            p.mkdir()
        except FileExistsError:
            pass
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return p
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise Refusal(f"{p} is not a folder this card writes into (a file or a symlink)")
    return p


def _read_in(home: Path, rel: str, what: str, limit: int = READ_MAX) -> bytes:
    """A file inside the folder, opened once and never through a symlink."""
    p = home / rel
    if os.path.commonpath([os.path.realpath(p.parent), os.path.realpath(home)]) != os.path.realpath(home):
        raise Refusal(f"{what} is outside its folder")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(p, flags)
    except FileNotFoundError:
        raise Refusal(f"no {what} ({rel}) in {home}") from None
    except OSError as e:
        raise Refusal(f"{what} ({rel}) cannot be read: {e.strerror or e} (a symlink is not read)") from None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise Refusal(f"{what} ({rel}) is not a regular file")
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise Refusal(f"{what} ({rel}) is over {limit} bytes")
    return data


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> Optional[str]:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _set_aside(path: Path) -> Optional[Path]:
    """An earlier file moved to ``<stem>.<n><suffix>`` beside it (never over one)."""
    if not os.path.lexists(path):
        return None
    for n in range(1, 1000):
        aside = path.with_name(f"{path.stem}.{n}{path.suffix}")
        if not os.path.lexists(aside):
            try:
                os.link(path, aside, follow_symlinks=False)
            except OSError as e:
                raise Refusal(f"cannot set {path.name} aside: {e}") from None
            os.unlink(path)
            return aside
    raise Refusal(f"{path.name}: too many earlier versions set aside")


def _write_fresh(dest: Path, data: bytes) -> str:
    """*data* as *dest*: kept when the file there already holds it, else an
    earlier file set aside first (never written over). The note says which."""
    if os.path.lexists(dest):
        if _file_sha(dest) == _sha(data) and os.stat(dest).st_nlink == 1:
            return ""
        aside = _set_aside(dest)
        note = f" (the earlier one kept as {aside.name})" if aside else ""
    else:
        note = ""
    write_new(dest, lambda fh: fh.write(data))
    return note


def _pin(raw: Any) -> tuple[str, str]:
    m = PIN.fullmatch(str(raw or "").strip())
    if not m:
        raise Refusal("pin is what gather answered: cuts:<sha256>,track:<sha256> (or track:none)")
    return m.group(1), m.group(2)


def _audio_files(home: Path) -> list[Path]:
    audio = _sub(home, AUDIO, make=False)
    try:
        return sorted(p for p in audio.iterdir() if not p.name.startswith("."))
    except OSError:
        return []


def _the_track(home: Path) -> Path:
    files = _audio_files(home)
    if len(files) != 1 or files[0].is_symlink() or not files[0].is_file():
        raise Refusal(f"the house's {AUDIO}/ holds {len(files)} files, not the one track gather copied")
    return files[0]


def pinned_cuts(home: Path, pin: Any) -> dict:
    """The house's cut list, refused unless it is still the one gather checked."""
    want, _track = _pin(pin)
    data = _read_in(home, CUTS, "cut list")
    if _sha(data) != want:
        raise Refusal(f"the cut list changed since it was checked (sha256 {_sha(data)[:12]}…, "
                      f"checked {want[:12]}…) — nothing more is done on it")
    return parse_cuts(data)


def pinned_track(home: Path, pin: Any) -> Optional[Path]:
    """The house's copy of the track, refused unless it is still the one
    gather checked. None when the pin says the film has no track — and then
    the house's ``audio/`` must still hold no file: a track that appeared
    later is refused by name, never stitched under the film."""
    _cuts, want = _pin(pin)
    if want == NO_TRACK:
        found = _audio_files(home)
        if found:
            raise Refusal(f"the film was checked with no track, and the house's {AUDIO}/ now holds "
                          f"{len(found)} file{'s' if len(found) != 1 else ''} — nothing more is done on it")
        return None
    track = _the_track(home)
    got = _file_sha(track) or ""
    if got != want:
        raise Refusal(f"the track copy changed since it was checked (sha256 {got[:12]}…, checked {want[:12]}…)")
    return track


def pinned_scenes(home: Path, sha: Any) -> dict:
    want = str(sha or "").strip()
    if not SHA.fullmatch(want):
        raise Refusal("scenes is the sha256 the scenes step answered")
    data = _read_in(home, SCENES, "scene list")
    if _sha(data) != want:
        raise Refusal(f"scenes.json changed since it was checked (sha256 {_sha(data)[:12]}…, "
                      f"checked {want[:12]}…) — nothing is rendered from it")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refusal("scenes.json is not JSON") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("scenes"), list):
        raise Refusal("scenes.json holds no scenes")
    return doc


# --------------------------------------------------------------------------- #
#  the cut list
# --------------------------------------------------------------------------- #

def parse_cuts(data: bytes) -> dict:
    """A cut list ``cuts`` wrote: version 1, segments from 0 with no gap, each
    longer than nothing. Refused by name otherwise."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refusal("the cut list is not JSON") from None
    if not isinstance(doc, dict) or doc.get("version") != 1 or isinstance(doc.get("version"), bool):
        raise Refusal("the cut list is not version 1 (the cutlist card writes it)")
    segs = doc.get("segments")
    if not isinstance(segs, list) or not segs or len(segs) > 200:
        raise Refusal("the cut list has no segments (or over 200)")
    at = 0.0
    out = []
    for i, s in enumerate(segs, 1):
        if not isinstance(s, dict):
            raise Refusal(f"cut {i} is not an object")
        start, end = s.get("start"), s.get("end")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (start, end)):
            raise Refusal(f"cut {i} has no start and end in seconds")
        if abs(float(start) - at) > TOLERANCE_S or float(end) <= float(start):
            raise Refusal(f"cut {i} does not follow the one before it ({start} → {end})")
        at = float(end)
        out.append({"start": round(float(start), 3), "end": round(float(end), 3),
                    "label": _gv().clean(s.get("label") or "", 80), "why": _gv().clean(s.get("why") or "", 120)})
    doc = dict(doc)
    doc["segments"] = out
    return doc


def film_limits(engine: Any, model: Any) -> Any:
    """What the film's renderer takes (``film_engines.FilmLimits``): *engine*
    (grok-video when empty) and its *model* (the engine's default when empty)."""
    from xlii.instrument_scripts.film_engines import limits

    return limits(engine or DEFAULT_ENGINE, model)


def render_seconds(start: float, end: float, model: str, engine: str = "") -> int:
    """The render that covers a segment: the shortest length the engine's
    model takes that is at least the segment in whole seconds (rounded up to
    the millisecond it is counted in) — on grok-imagine at least 6, at most
    the model's longest; on Veo 8 on Veo 3, 5 to 8 on Veo 2. The stitch cuts
    the take to the segment, or holds its last frame."""
    return film_limits(engine, model).render_seconds(start, end)


def _price(lim: Any, seconds: int) -> Optional[float]:
    return lim.usd(seconds)


def check_cut_lengths(cuts: dict, lim: Any) -> None:
    """Every segment no longer than the engine's longest render (a cut list
    made for another engine — grok-imagine's 15 s scenes on Veo's 8 — is
    refused by name, before scribe writes a word)."""
    if cuts.get("mode") == FOOTAGE_MODE:
        return                         # the takes are the owner's clips: no render covers them
    top = lim.cut_max
    for i, seg in enumerate(cuts["segments"], 1):
        length = seg["end"] - seg["start"]
        if round(length * 1000) > round(top * 1000):
            raise Refusal(f"cut {i} is {length:.3f} s; {lim.model} on {lim.engine} renders at most {top:g} s — "
                          f"cut the list for this engine (the film task's cuts step passes engine={lim.engine})")


# --------------------------------------------------------------------------- #
#  scribe's scenes
# --------------------------------------------------------------------------- #

def _reply_json(text: str) -> Any:
    """Scribe's answer as JSON: the whole answer, or the one fenced block that
    is the whole answer. Nothing around it is read."""
    body = str(text or "").strip()
    m = _FENCE.match(body)
    if m:
        body = m.group(1).strip()
    try:
        return json.loads(body)
    except RecursionError:
        raise Refusal("scribe's answer nests too deep") from None
    except ValueError as e:
        raise Refusal(f"scribe's answer is not JSON ({getattr(e, 'msg', e)}); "
                      'it is one object: {"scenes": [...]}') from None


def check_scenes(reply: str, cuts: dict, model: str, engine: str = "") -> list[dict]:
    """Scribe's scenes against the cut list, every field by name."""
    gv = _gv()
    lim = film_limits(engine, model)
    model = lim.model
    doc = _reply_json(reply)
    if not isinstance(doc, dict) or not isinstance(doc.get("scenes"), list):
        raise Refusal('scribe\'s answer is not {"scenes": [...]}')
    scenes = doc["scenes"]
    segs = cuts["segments"]
    if len(scenes) != len(segs):
        raise Refusal(f"scribe wrote {len(scenes)} scene{'s' if len(scenes) != 1 else ''} "
                      f"for {len(segs)} cut{'s' if len(segs) != 1 else ''}: one scene per cut")
    room = lim.scene_refs                              # beside the last frame of the scene before
    out = []
    for n, (sc, seg) in enumerate(zip(scenes, segs), 1):
        where = f"scene {n}"
        if not isinstance(sc, dict):
            raise Refusal(f"{where} is not an object")
        if sc.get("index") != n or isinstance(sc.get("index"), bool):
            raise Refusal(f"{where}: index is {gv.clean(json.dumps(sc.get('index')), 20)}, not {n} (in order, from 1)")
        for key in ("start", "end"):
            v = sc.get(key)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) \
                    or abs(float(v) - seg[key]) > TOLERANCE_S:
                raise Refusal(f"{where}: {key} is {gv.clean(json.dumps(v), 20)}, not its cut's {seg[key]:.3f}")
        kind = sc.get("kind", GENERATED)
        if kind not in KINDS:
            raise Refusal(f"{where}: kind is {gv.clean(json.dumps(kind), 20)}, not one of {', '.join(KINDS)}")
        if kind != GENERATED:
            out.append(_local_scene(sc, seg, n, kind, where))
            continue
        if round((seg["end"] - seg["start"]) * 1000) > round(lim.cut_max * 1000):
            raise Refusal(f"{where} is {seg['end'] - seg['start']:.3f} s; {lim.model} renders at most "
                          f"{lim.cut_max:g} s — make it footage, a still or a title")
        want = lim.render_seconds(seg["start"], seg["end"])
        dur = sc.get("duration")
        if isinstance(dur, float) and dur.is_integer():
            dur = int(dur)
        if not isinstance(dur, int) or isinstance(dur, bool) or dur != want:
            raise Refusal(f"{where}: duration is {gv.clean(json.dumps(dur), 20)}, not {want} — its cut "
                          f"{seg['start']:.3f} → {seg['end']:.3f} is {seg['end'] - seg['start']:.3f} s, and a "
                          f"render is the shortest length {model} takes that covers it "
                          f"({_lengths(lim)})")
        prompt = sc.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise Refusal(f"{where}: no prompt")
        if len(prompt) > gv.PROMPT_MAX:
            raise Refusal(f"{where}: the prompt is {len(prompt)} characters; at most {gv.PROMPT_MAX}")
        if any(ord(c) < 32 and c not in "\n\t" for c in prompt):
            raise Refusal(f"{where}: the prompt has a control character")
        refs = sc.get("refs", [])
        if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
            raise Refusal(f"{where}: refs is a list of names (refs/sample_cast.png)")
        if len(refs) > room:
            raise Refusal(f"{where}: {len(refs)} refs; at most {room} on {model} (the last frame of the "
                          "scene before leads it in, apart from them)")
        if len(set(refs)) != len(refs):
            raise Refusal(f"{where}: a ref is named twice")
        for r in refs:
            if not REF_NAME.fullmatch(r):
                raise Refusal(f"{where}: ref {gv.clean(r, 80)!r} is not refs/<name>.png|jpg|jpeg|webp")
        # length: where the stitch cuts the take — the film's last-frame is taken there (G1 review M1)
        out.append({"index": n, "kind": GENERATED, "start": seg["start"], "end": seg["end"],
                    "length": round(seg["end"] - seg["start"], 3), "duration": want,
                    "prompt": prompt, "refs": ",".join(refs)})
    return out


def _local_scene(sc: dict, seg: dict, n: int, kind: str, where: str) -> dict:
    """A scene nothing renders (productions P4): the owner's clip
    (``footage/<name>``), a picture held for the scene (``refs/…`` or
    ``footage/…``), or a title's text — checked by name, never spent on."""
    gv = _gv()
    row = {"index": n, "kind": kind, "start": seg["start"], "end": seg["end"],
           "length": round(seg["end"] - seg["start"], 3), "duration": 0, "prompt": "", "refs": ""}
    if kind == "title":
        text = sc.get("text")
        if not isinstance(text, str) or not text.strip():
            raise Refusal(f"{where}: a title scene needs its text")
        if len(text) > TITLE_MAX:
            raise Refusal(f"{where}: the title is {len(text)} characters; at most {TITLE_MAX}")
        if any(ord(c) < 32 and c != "\n" for c in text):
            raise Refusal(f"{where}: the title has a control character")
        row["text"] = text.strip()
        return row
    source = sc.get("source")
    pattern, what = (FOOTAGE_SRC, "footage/<name>.mp4|mov|m4v") if kind == "footage" else \
        (STILL_SRC, "refs/<name> or footage/<name> (.png, .jpg, .jpeg or .webp)")
    if not isinstance(source, str) or not pattern.fullmatch(source):
        raise Refusal(f"{where}: a {kind} scene names its source as {what}, not "
                      f"{gv.clean(json.dumps(source), 80)}")
    row["source"] = source
    return row




# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def _gather_no_track(a: Any, home: Path, cuts_data: bytes, doc: dict) -> str:
    """A film with no track: the cut list is a length's even split, the
    house's ``audio/`` holds nothing, and the pin says ``track:none``."""
    if doc.get("mode") not in NO_TRACK_MODES:
        raise Refusal(f"no track was given, and the cut list was cut to one (mode "
                      f"{_gv().clean(doc.get('mode') or '?', 20)}) — give track=, or cut the list from a length")
    found = _audio_files(home)
    if found:
        raise Refusal(f"no track was given, and the house's {AUDIO}/ already holds "
                      f"{_gv().clean(found[0].name, 80)} — a film with no track keeps none; give the film a new name")
    production(a.desk, a.name, make=True)
    return f"no track: each take keeps its own sound · pin cuts:{_sha(cuts_data)},track:{NO_TRACK}"


def v_gather(a: Any) -> str:
    from xlii.instrument_scripts.cuts import MEDIA_SUFFIXES

    given = str(a.track or "").strip()
    track = input_file(a.track) if given else None
    if track is not None and track.suffix.lower() not in MEDIA_SUFFIXES:
        raise Refusal(f"track is not an audio or video file by its name: {_gv().clean(track.name, 80)}")
    home = house(a.desk, a.name, make=True)
    cuts_src = Path(os.path.realpath(input_file(a.cuts)))
    if cuts_src != Path(os.path.realpath(home / CUTS)):
        raise Refusal(f"cuts is the cut list in the house's film folder ({home / CUTS})")
    cuts_data = _read_in(home, CUTS, "cut list")
    doc = parse_cuts(cuts_data)
    if track is None:
        return _gather_no_track(a, home, cuts_data, doc)
    if doc.get("mode") in NO_TRACK_MODES:
        raise Refusal(f"the cut list is a film with no track (mode {doc.get('mode')}) — a film with a "
                      "track is cut to it (leave track out, or cut the list from the track)")
    size = track.stat().st_size
    if size > 2 * 1024 ** 3:
        raise Refusal("track is over 2 GiB")
    audio = _sub(home, AUDIO, make=True)
    stem = _SAFE.sub("-", track.stem).strip(".-")[:80] or "track"
    dest = audio / f"{stem}{track.suffix.lower()}"
    if os.path.lexists(dest):
        if _file_sha(dest) != _file_sha(track):
            raise Refusal(f"the track {dest.name} is already in the house's folder with other bytes — "
                          "a film never writes over a file; give the film a new name")
    else:
        if shutil.disk_usage(home).free < size + (64 << 20):
            raise Refusal(f"not enough free space in {home} for a copy of the track")
        with open(track, "rb") as src:
            write_new(dest, lambda fh: shutil.copyfileobj(src, fh, 1 << 20))
    _the_track(home)
    production(a.desk, a.name, make=True)
    return f"copied {dest.name} into the house's film folder · pin cuts:{_sha(cuts_data)},track:{_file_sha(dest)}"


def _lengths(lim: Any) -> str:
    d = lim.durations
    if len(d) > 2 and list(d) == list(range(d[0], d[-1] + 1)):
        return f"{d[0]} to {d[-1]} s"
    return ", ".join(str(x) for x in d) + " s"


def _refs_line(lim: Any) -> str:
    room = lim.scene_refs
    head = (f"refs: each scene names at most {room} reference picture{'s' if room != 1 else ''} on {lim.model}"
            if room else f"refs: {lim.model} takes no reference pictures — every scene names none")
    return head + " (the last frame of the scene before leads the next one in, apart from them)"


def v_cuts(a: Any) -> str:
    lim = film_limits(a.engine, a.model)               # an engine that cannot render is refused first
    doc = pinned_cuts(house(a.desk, a.name), a.pin)
    segs = doc["segments"]
    model = lim.model
    check_cut_lengths(doc, lim)
    clips = doc.get("mode") == FOOTAGE_MODE           # the owner's clips: no render covers them
    renders = [0 if clips else lim.render_seconds(s["start"], s["end"]) for s in segs]
    length = segs[-1]["end"]
    no_track = _pin(a.pin)[1] == NO_TRACK
    head = [f"{len(segs)} scene{'s' if len(segs) != 1 else ''}",
            f"{length:.3f} s, no track (each take keeps its own sound)" if no_track else f"{length:.3f} s of audio"]
    mode = _gv().clean(doc.get("mode") or "", 20)
    if mode:
        head.append(mode)
    if isinstance(doc.get("tempo"), (int, float)) and not isinstance(doc.get("tempo"), bool):
        head.append(f"{float(doc['tempo']):.1f} bpm")
    total = sum(renders)
    usd = sum((_price(lim, r) or 0.0) for r in renders)
    head.append("each scene is one of your clips, nothing rendered" if clips else
                f"{total} s rendered on {model} ≈ ${usd:.2f} before rerolls, if every scene is rendered")
    lines = [" · ".join(head)]
    for i, (s, r) in enumerate(zip(segs, renders), 1):
        label = f" · {s['label']}" if s["label"] else ""
        cover = "your clip" if clips else f"render {r} s"
        lines.append(f"{i}. {s['start']:.3f} → {s['end']:.3f} ({s['end'] - s['start']:.3f} s) · "
                     f"{cover}{label}")
    lines.append(_refs_line(lim))
    return "\n".join(lines)


def v_scenes(a: Any) -> str:
    reply = sys.stdin.read(REPLY_MAX + 1)
    if len(reply) > REPLY_MAX:
        raise Refusal(f"scribe's answer is over {REPLY_MAX} characters")
    home = house(a.desk, a.name)
    cuts = pinned_cuts(home, a.pin)
    lim = film_limits(a.engine, a.model)
    check_cut_lengths(cuts, lim)
    scenes = check_scenes(reply, cuts, lim.model, lim.engine)
    # the render loop runs over ``renders`` — the generated scenes only, each
    # with its scene number in the film (productions P4)
    renders = [dict(s, scene=s["index"]) for s in scenes if s.get("kind", GENERATED) == GENERATED]
    doc = {"version": 1, "film": a.name, "engine": lim.engine, "model": lim.model, "scenes": scenes,
           "renders": renders}
    data = (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    note = _write_fresh(home / SCENES, data)
    total = sum(s["duration"] for s in scenes)
    return (f"{len(scenes)} scene{'s' if len(scenes) != 1 else ''} checked against the cut list · {total} s "
            f"to render · {SCENES}{note} · sha256 {_sha(data)}")


def _picture_kind(path: Path) -> str:
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
    except OSError:
        return ""
    with os.fdopen(fd, "rb") as fh:
        head = fh.read(16)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return ""


def _ref_presence(folder: Path, scenes: list) -> tuple[list[str], list[str], list[str]]:
    """The refs the scenes name, in order: each one's row (its picture kind,
    or MISSING) and the names not in the folder as a picture."""
    names: list[str] = []
    for sc in scenes:
        wanted = str((sc or {}).get("refs") or "").split(",")
        if (sc or {}).get("kind") == "still":
            wanted.append(str(sc.get("source") or ""))     # a still from refs/ is Iris's to draw too
        for r in wanted:
            if r and REF_NAME.fullmatch(r) and r not in names:
                names.append(r)
    rows, missing = [], []
    for r in names:
        p = folder / r
        inside = os.path.commonpath([os.path.realpath(p), os.path.realpath(folder)]) == os.path.realpath(folder)
        kind = _picture_kind(p) if (inside and not p.is_symlink()) else ""
        if kind:
            rows.append(f"  {r} · {kind}")
        else:
            missing.append(r)
            rows.append(f"  {r} · MISSING" + ("" if not os.path.lexists(p) else " (not a picture, or a link)"))
    return names, rows, missing


CANON_MAX = 40                       # pictures copied from the owner's canon folder
CANON_BYTES = 20 << 20               # each at most 20 MiB
_CANON_EXT = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}


CLIP_BYTES = 4 << 30                 # an owner's clip: at most 4 GiB
CLIP_SUFFIXES = (".mp4", ".mov", ".m4v")


def _copy_fresh(src: Path, dest: Path) -> None:
    """*src* streamed into *dest* as a NEW file: kept when *dest* already
    holds the same bytes (a resumed step), else an earlier file set aside."""
    if os.path.lexists(dest):
        if _file_sha(dest) == _file_sha(src) and os.stat(dest).st_nlink == 1:
            return
        _set_aside(dest)
    if shutil.disk_usage(dest.parent).free < src.stat().st_size + (64 << 20):
        raise Refusal(f"not enough free space in {dest.parent} for {src.name}")
    fd = os.open(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as fh:
        write_new(dest, lambda out: shutil.copyfileobj(fh, out, 1 << 20))


def _take_in(folder: Path, src_raw: str, what: str, *, pictures: bool) -> tuple[list[str], list[str]]:
    """One owner folder into Iris's: pictures to ``refs/`` (when *pictures*),
    clips to ``footage/``, each a NEW file named by its file name, its type
    read from its bytes. Returns the names made and the names skipped."""
    src = Path(os.path.expanduser(src_raw))
    if src.is_symlink() or not src.is_dir():
        raise Refusal(f"{what} is a folder: {src_raw} is not one")
    made: list[str] = []
    skipped: list[str] = []
    try:
        entries = sorted(src.iterdir(), key=lambda p: p.name.lower())
    except OSError as e:
        raise Refusal(f"cannot read the {what} folder: {e}") from None
    for p in entries:
        if p.name.startswith("."):
            continue
        plain = p.is_file() and not p.is_symlink()
        stem = _SAFE.sub("-", p.stem).strip("-._")[:80] or "ref"
        picture = _picture_kind(p) if (plain and pictures) else ""
        if picture and p.stat().st_size <= CANON_BYTES and len(made) < CANON_MAX:
            rel = f"refs/{stem}{_CANON_EXT[picture]}"
            if REF_NAME.fullmatch(rel) and rel not in made:
                fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as fh:
                    _write_fresh(_sub(folder, "refs", make=True) / Path(rel).name, fh.read(CANON_BYTES + 1))
                made.append(rel)
                continue
        if plain and p.suffix.lower() in CLIP_SUFFIXES and _clip_kind(p) and p.stat().st_size <= CLIP_BYTES:
            rel = f"{FOOTAGE}/{stem}{p.suffix.lower()}"
            if FOOTAGE_SRC.fullmatch(rel) and rel not in made:
                _copy_fresh(p, _sub(folder, FOOTAGE, make=True) / Path(rel).name)
                made.append(rel)
                continue
        skipped.append(p.name)
    return made, skipped


def v_canon(a: Any) -> str:
    """The owner's own material (productions P1, P4): each picture in the
    canon folder copied into Iris's ``refs/`` and each clip (.mp4, .mov,
    .m4v) into ``footage/``, as NEW files named by their file names
    (``Sample Cast.JPG`` → ``refs/Sample-Cast.jpg``), the type read from the
    bytes; the footage folder (the footage driver's) gives clips only. Not a
    picture or clip, a link, a sub-folder or too large: skipped, and said.
    Answers ``canon: refs/a.png footage/b.mp4`` — the names scribe uses — or
    ``canon: none`` when no folder was given."""
    folder = production(a.desk, a.name)
    made: list[str] = []
    skipped: list[str] = []
    for raw, what, pictures in ((str(a.canon or "").strip(), "canon", True),
                                (str(getattr(a, "footage", "") or "").strip(), "footage", False)):
        if raw:
            m, s = _take_in(folder, raw, what, pictures=pictures)
            made += [x for x in m if x not in made]
            skipped += s
    line = "canon: " + (" ".join(made) if made else "none")
    if skipped:
        shown = ", ".join(skipped[:8]) + (f" and {len(skipped) - 8} more" if len(skipped) > 8 else "")
        line += f" (skipped, not a picture or clip this film takes: {shown})"
    return line


FRAME_W, FRAME_H = 1280, 720          # a still or a title, made into a clip this size
STILL_S = "1"                          # its clip is one second; the stitch holds its last frame
LOCAL_TIMEOUT_S = 120


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise Refusal("ffmpeg is not on PATH — a still or a title is made into a clip by ffmpeg")
    return exe


def _still_clip(picture: Path, dest: Path) -> None:
    """A picture as a one-second clip, letterboxed into FRAME_W × FRAME_H."""
    import subprocess

    vf = (f"scale={FRAME_W}:{FRAME_H}:force_original_aspect_ratio=decrease,"
          f"pad={FRAME_W}:{FRAME_H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p")
    argv = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-n", "-protocol_whitelist", "file",
            "-loop", "1", "-i", str(picture), "-t", STILL_S, "-r", "24", "-vf", vf, "-an",
            "-c:v", "libx264", "-movflags", "+faststart", str(dest)]
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=LOCAL_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        raise Refusal(f"ffmpeg took over {LOCAL_TIMEOUT_S} s making {dest.name}") from None
    if cp.returncode != 0 or not dest.is_file():
        raise Refusal(f"ffmpeg could not make {dest.name}: {_gv().clean(cp.stderr.strip()[-200:], 200)}")


def _title_picture(text: str, dest: Path) -> None:
    """The title's text, white on black, centred and wrapped, as a PNG."""
    import textwrap

    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (FRAME_W, FRAME_H), "black")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:                    # an older Pillow: the bitmap font, one size
        font = ImageFont.load_default()
    lines: list[str] = []
    for para in text.splitlines() or [text]:
        lines += textwrap.wrap(para, 36) or [""]
    body = "\n".join(lines[:8])
    box = draw.multiline_textbbox((0, 0), body, font=font, align="center", spacing=14)
    w, h = box[2] - box[0], box[3] - box[1]
    draw.multiline_text(((FRAME_W - w) / 2, (FRAME_H - h) / 2), body, font=font, fill="white",
                        align="center", spacing=14)
    data = __import__("io").BytesIO()
    img.save(data, "PNG")
    _write_fresh(dest, data.getvalue())


def v_local(a: Any) -> str:
    """The takes nothing renders (productions P4), made before anything is
    paid: an owner's clip copied as its scene's take, a still or a title made
    into a one-second clip (the stitch holds its last frame for the scene).
    Each lands in Iris's ``takes/`` as ``scene-<n>.<ext>``, a NEW file; the
    answer names every one by its path on the desk, so the face lays each on
    the tape to watch, or says ``local takes: none``."""
    home = house(a.desk, a.name)
    doc = pinned_scenes(home, a.scenes)
    folder = production(a.desk, a.name)
    rel_root = f".xlii/agents/iris/film/{a.name}"
    rows: list[str] = []
    for s in doc["scenes"]:
        kind = s.get("kind", GENERATED)
        if kind == GENERATED:
            continue
        n = int(s.get("index") or 0)
        takes = _sub(folder, LOCAL, make=True)
        src = str(s.get("source") or "")
        if kind == "footage":
            clip = folder / src
            if not FOOTAGE_SRC.fullmatch(src) or clip.is_symlink() or not _clip_kind(clip):
                raise Refusal(f"scene {n}: {src} is not a clip in the folder — give it in canon=")
            dest = takes / f"scene-{n}{clip.suffix.lower()}"
            _copy_fresh(clip, dest)
        else:
            if kind == "title":
                picture = takes / f"scene-{n}-title.png"
                _title_picture(str(s.get("text") or ""), picture)
            else:
                picture = folder / src
                if not STILL_SRC.fullmatch(src) or picture.is_symlink() or not _picture_kind(picture):
                    raise Refusal(f"scene {n}: {src} is not a picture in the folder")
            dest = takes / f"scene-{n}.mp4"
            if os.path.lexists(dest):
                _set_aside(dest)          # made again (the scenes were written again): a new clip
            _still_clip(picture, dest)
        rows.append(f"scene {n} · {kind} → {rel_root}/{LOCAL}/{dest.name}")
    if not rows:
        return "local takes: none — every scene is rendered"
    return "\n".join([f"local takes: {len(rows)}, made here, nothing paid", *rows])


def v_engines(a: Any) -> str:
    """Every render engine a film can name (productions P7): the ones that
    render, and the previews shown as unavailable with where that was checked."""
    del a
    from xlii.instrument_scripts.film_engines import listing

    return "\n".join(["film engines:", *listing()])


def v_missing(a: Any) -> str:
    """The pictures the checked scenes name that are not in Iris's folder
    (productions P1): what the refs step draws, and nothing else. Answers
    ``draw: refs/a.png refs/b.png`` or ``draw: none``."""
    home = house(a.desk, a.name)
    doc = pinned_scenes(home, a.scenes)
    folder = production(a.desk, a.name)
    _sub(folder, "refs", make=True)
    _names, _rows, missing = _ref_presence(folder, doc["scenes"])
    return "draw: " + (" ".join(missing) if missing else "none")


def _clip_kind(path: Path) -> str:
    """``mp4`` for an ISO-media / QuickTime file by its bytes (``ftyp``, or a
    QuickTime top atom), else ''. Read without following a link."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return ""
    with os.fdopen(fd, "rb") as fh:
        head = fh.read(12)
    return "mp4" if len(head) >= 8 and head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip") else ""


def v_check(a: Any) -> str:
    """Before any render is asked: what the job checked is still that, Iris's
    folder can take the renders, and the film's names are free (review M1: a
    film.mp4 planted early is refused before anything is paid)."""
    gv = _gv()
    home = house(a.desk, a.name)
    pinned_cuts(home, a.pin)
    track = pinned_track(home, a.pin)
    doc = pinned_scenes(home, a.scenes)
    folder = production(a.desk, a.name)
    for sub in ("refs", RENDERS):
        _sub(folder, sub, make=False)
    for taken in (FILM, FILM + ".stitch.json", STAGE):
        if os.path.lexists(folder / taken):
            raise Refusal(f"{taken} is already in {folder} — the film's names must be free before anything "
                          "is rendered; give the film a new name")
    scenes = doc["scenes"]
    for s in scenes:
        # an owner's clip or a picture from footage/ is never drawn: it is there, or nothing renders
        src = str(s.get("source") or "")
        if src.startswith(f"{FOOTAGE}/"):
            p = folder / src
            ok = not p.is_symlink() and p.is_file() and (
                _clip_kind(p) if s.get("kind") == "footage" else _picture_kind(p))
            if not ok:
                raise Refusal(f"scene {s.get('index')}: {src} is not in the folder as a "
                              f"{'clip' if s.get('kind') == 'footage' else 'picture'} — give it in canon=")
    names, rows, missing = _ref_presence(folder, scenes)
    lim = film_limits(str(doc.get("engine") or DEFAULT_ENGINE), str(doc.get("model") or ""))
    model = lim.model
    total = sum(int(s.get("duration") or 0) for s in scenes)
    usd = sum((_price(lim, int(s.get("duration") or 0)) or 0.0) for s in scenes
              if s.get("kind", GENERATED) == GENERATED)
    checked = ("the cut list, the track and the scenes are the ones checked" if track is not None else
               "the cut list and the scenes are the ones checked, no track (each take keeps its own sound)")
    kinds = [str(s.get("kind", GENERATED)) for s in scenes]
    count = f"{len(scenes)} scene{'s' if len(scenes) != 1 else ''}"
    if any(k != GENERATED for k in kinds):
        count += " (" + ", ".join(f"{kinds.count(k)} {'rendered' if k == GENERATED else k}"
                                  for k in KINDS if kinds.count(k)) + ")"
    lines = [f"{count} · {total} s rendered on {model} ≈ ${usd:.2f} before rerolls · {checked}"]
    for s in scenes:
        kind = s.get("kind", GENERATED)
        if kind != GENERATED:
            what = f"title: {gv.clean(s.get('text') or '', 200)!r}" if kind == "title" else \
                f"{kind} {s.get('source')}"
            lines.append(f"{s.get('index')}. {float(s.get('start') or 0):.3f} → {float(s.get('end') or 0):.3f} · "
                         f"{what} · not rendered")
            continue
        refs = ", ".join(str(s.get("refs") or "").split(",")) if s.get("refs") else "none"
        prompt = " ".join(str(s.get("prompt") or "").split())
        shown = prompt if len(prompt) <= 600 else prompt[:599] + "…"
        lines.append(f"{s.get('index')}. {float(s.get('start') or 0):.3f} → {float(s.get('end') or 0):.3f} · "
                     f"{s.get('duration')} s · refs: {refs}")
        lines.append(f"   {gv.clean(shown, 700)}")
    head = f"refs: {len(names) - len(missing)} of {len(names)} in the folder"
    if missing:
        head += f" — missing {', '.join(missing)} (a render naming one is refused before it spends)"
    elif not names:
        head = "refs: the scenes name no reference picture"
    return "\n".join([*lines, "", head, *rows])


def v_stage(a: Any) -> str:
    """The kept takes as ``takes.json`` in the house's folder, and the pinned
    cut list, track and takes copied into Iris's ``stitch/`` — the stitch reads
    only inside her folder. Answers the staged track's path in it, or with no
    track ``clips`` (the stitch keeps each take's own sound)."""
    gv = _gv()
    home = house(a.desk, a.name)
    cuts = _read_in(home, CUTS, "cut list")
    pinned_cuts(home, a.pin)
    track = pinned_track(home, a.pin)
    folder = production(a.desk, a.name)
    try:
        ids = json.loads(str(a.takes or ""))
    except ValueError:
        raise Refusal("takes is the each block's list of request ids (JSON)") from None
    if not isinstance(ids, list):
        raise Refusal("takes is a list of request ids")
    # productions P4: the scenes say which take is a render and which was made
    # here; with no scenes given every scene is a render, as before
    scenes = pinned_scenes(home, a.scenes)["scenes"] if str(getattr(a, "scenes", "") or "") else \
        [{"index": n, "kind": GENERATED} for n in range(1, len(ids) + 1)]
    rendered = [s for s in scenes if s.get("kind", GENERATED) == GENERATED]
    if len(ids) != len(rendered):
        raise Refusal(f"{len(ids)} render{'s' if len(ids) != 1 else ''} for {len(rendered)} rendered "
                      f"scene{'s' if len(rendered) != 1 else ''}")
    if not scenes:
        raise Refusal("the film has no scene")
    clips = []
    take = iter(enumerate(ids, 1))
    for s in scenes:
        if s.get("kind", GENERATED) != GENERATED:
            n = int(s.get("index") or 0)
            local = [p for p in sorted(_sub(folder, LOCAL, make=False).glob(f"scene-{n}.*"))
                     if p.suffix.lower() in CLIP_SUFFIXES and not p.is_symlink() and p.is_file()]
            if not local:
                raise Refusal(f"scene {n}: no take made in {LOCAL}/ (the local step makes it)")
            clips.append(f"{LOCAL}/{local[0].name}")
            continue
        n, rid = next(take)
        if not isinstance(rid, str) or not gv.REQUEST_ID.fullmatch(rid):
            raise Refusal(f"take {n}: {gv.clean(rid, 60)!r} is not a request id (a scene failed?)")
        rel = f"{RENDERS}/{rid}.mp4"
        clip = folder / rel
        if clip.is_symlink() or not clip.is_file():
            raise Refusal(f"take {n}: no clip {rel} in the folder")
        clips.append(rel)
    takes = (json.dumps({"clips": clips}, indent=1) + "\n").encode("utf-8")
    _write_fresh(home / TAKES, takes)
    stage = _sub(folder, STAGE, make=True)
    _write_fresh(stage / CUTS, cuts)
    _write_fresh(stage / TAKES, takes)
    if track is None:
        return (f"{len(clips)} take{'s' if len(clips) != 1 else ''} in order → {TAKES}; staged for the stitch: "
                f"{OWN_SOUND} (no track: each take keeps its own sound)")
    staged_track = stage / f"track{track.suffix.lower()}"
    if _file_sha(staged_track) != _file_sha(track) or (os.path.lexists(staged_track)
                                                      and os.stat(staged_track).st_nlink != 1):
        if os.path.lexists(staged_track):
            _set_aside(staged_track)
        with open(track, "rb") as src:
            write_new(staged_track, lambda fh: shutil.copyfileobj(src, fh, 1 << 20))
    return (f"{len(clips)} take{'s' if len(clips) != 1 else ''} in order → {TAKES}; staged for the stitch: "
            f"{STAGE}/{staged_track.name}")


def _render_records(folder: Path) -> list[dict]:
    """Every render the folder recorded (``renders/<id>.json``): not an earlier
    record set aside (``<id>.<time>.json``), not an intent (``.intent-*``)."""
    gv = _gv()
    renders = folder / RENDERS
    out = []
    try:
        names = sorted(p for p in renders.iterdir() if p.suffix == ".json" and not p.is_symlink())
    except OSError:
        return out
    for p in names:
        if not gv.REQUEST_ID.fullmatch(p.stem):
            continue
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("request_id") == p.stem:
            out.append(rec)
    return out


def v_receipt(a: Any) -> str:
    """The production's last line (productions P3): the film's path, its
    length, the scenes and rerolls, and what the renders spent at list price —
    read from the folders, never from a seat. Refused by name when there is no
    film to deliver."""
    folder = production(a.desk, a.name)
    rel = f".xlii/agents/iris/film/{a.name}/{FILM}"
    film = folder / FILM
    if film.is_symlink() or not film.is_file():
        raise Refusal(f"no film at {rel} — the stitch did not write it; nothing to deliver")
    home = house(a.desk, a.name)
    cuts = pinned_cuts(home, a.pin)
    segs = cuts.get("segments") or []
    length = float(segs[-1]["end"]) if segs else 0.0
    try:
        kept = json.loads(_read_in(home, TAKES, "takes").decode("utf-8")).get("clips") or []
    except (ValueError, AttributeError):
        raise Refusal("takes.json is not the stage's list") from None
    try:
        sdoc = json.loads(_read_in(home, SCENES, "scene list").decode("utf-8"))
        engine = str(sdoc.get("engine") or "")
        kinds = [str(s.get("kind", GENERATED)) for s in sdoc.get("scenes") or []]
    except (ValueError, AttributeError):
        engine, kinds = "", []
    records = _render_records(folder)
    rendered = kinds.count(GENERATED) if kinds else len(kept)
    rerolls = max(0, len(records) - rendered)
    usd, unpriced = 0.0, 0
    for rec in records:
        try:
            price = _price(film_limits(engine, str(rec.get("model") or "")), int(rec.get("duration") or 0))
        except Refusal:
            price = None
        if price is None:
            unpriced += 1
        else:
            usd += price
    spend = f"≈ ${usd:.2f} at list price" + (f", {unpriced} unpriced" if unpriced else "")
    try:
        intents = [p for p in (folder / RENDERS).iterdir() if p.name.startswith(".intent-")]
    except OSError:
        intents = []
    maybe = f" · {len(intents)} start(s) may have been sent unrecorded" if intents else ""
    n = len(kept)
    mix = ""
    if kinds and any(k != GENERATED for k in kinds):
        mix = " (" + ", ".join(f"{kinds.count(k)} {'rendered' if k == GENERATED else k}"
                               for k in KINDS if kinds.count(k)) + ")"
    captioned = folder / CAPTIONED
    cap = (f" · captioned: .xlii/agents/iris/film/{a.name}/{CAPTIONED}"
           if captioned.is_file() and not captioned.is_symlink() else "")
    return (f"film {a.name} done — {n} scene{'s' if n != 1 else ''}{mix} · {rerolls} reroll{'s' if rerolls != 1 else ''}"
            f" · {len(records)} render{'s' if len(records) != 1 else ''} {spend} · {length:.3f} s{maybe} — {rel}{cap}")


# --------------------------------------------------------------------------- #
#  text on picture (productions P5)
# --------------------------------------------------------------------------- #

CAPTIONED = "film-captioned.mp4"
CAPTIONS_SRT = "captions.srt"
CAPTION_LINE = 42                      # characters on one caption line
CAPTION_LINES = 2                      # lines on one caption
SRT_MAX = 1 << 20                      # the owner's subtitle file: at most 1 MiB
CAPTIONS_MAX = 2000
_SRT_TIME = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})")
_READY = re.compile(r"ready — .*\(sha256 ([0-9a-f]{64})\)\n\n", re.S)


def _srt_time(ms: int) -> str:
    h, rest = divmod(max(0, int(ms)), 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _wrap(text: str) -> list[str]:
    """One caption's text as at most two lines (a long sentence is split into
    more captions before it gets here)."""
    import textwrap

    return textwrap.wrap(" ".join(text.split()), CAPTION_LINE) or [""]


def _pieces(sentence: str) -> list[str]:
    """A sentence in pieces that each fit one caption, split at words."""
    words = sentence.split()
    out, cur = [], []
    for w in words:
        trial = " ".join([*cur, w])
        if cur and len(_wrap(trial)) > CAPTION_LINES:
            out.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        out.append(" ".join(cur))
    return out


def render_srt(cues: list[tuple[int, int, str]]) -> str:
    """``(start ms, end ms, text)`` as SubRip, numbered from 1."""
    blocks = []
    for n, (a, b, text) in enumerate(cues, 1):
        blocks.append(f"{n}\n{_srt_time(a)} --> {_srt_time(b)}\n" + "\n".join(_wrap(text)))
    return "\n\n".join(blocks) + "\n"


def parse_srt(text: str) -> list[tuple[int, int, str]]:
    """SubRip (or WebVTT's cue lines) read as ``(start ms, end ms, text)``;
    Refusal naming the first cue that is not one."""
    out: list[tuple[int, int, str]] = []
    body = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if body.startswith("WEBVTT"):
        body = body.split("\n\n", 1)[1] if "\n\n" in body else ""
    for n, block in enumerate([b for b in re.split(r"\n\s*\n", body.strip()) if b.strip()], 1):
        lines = [ln for ln in block.split("\n")]
        at = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
        if at < 0:
            raise Refusal(f"caption {n} has no 'start --> end' line")
        left, _, right = lines[at].partition("-->")
        ta, tb = _SRT_TIME.search(left), _SRT_TIME.search(right)
        if not ta or not tb:
            raise Refusal(f"caption {n}: {lines[at].strip()[:60]!r} is not 00:00:00,000 --> 00:00:00,000")
        a = (int(ta[1]) * 3600 + int(ta[2]) * 60 + int(ta[3])) * 1000 + int(ta[4])
        b = (int(tb[1]) * 3600 + int(tb[2]) * 60 + int(tb[3])) * 1000 + int(tb[4])
        words = " ".join(" ".join(lines[at + 1:]).split())
        if b <= a:
            raise Refusal(f"caption {n} ends before it starts")
        if not words:
            raise Refusal(f"caption {n} says nothing")
        if out and a < out[-1][0]:
            raise Refusal(f"caption {n} starts before caption {n - 1}")
        out.append((a, b, words))
        if len(out) > CAPTIONS_MAX:
            raise Refusal(f"more than {CAPTIONS_MAX} captions")
    if not out:
        raise Refusal("the subtitle file holds no caption")
    return out


def script_cues(text: str) -> list[tuple[int, int, str]]:
    """The narration script's captions, each sentence timed as the scripted
    cut list times it (a narrator's pace, its breath after): a long sentence
    is shown in pieces, each for its share of the sentence's words."""
    from xlii import film_cuts as fc

    cues: list[tuple[int, int, str]] = []
    at = 0
    for s in fc.script_sentences(text):
        span = round(fc.spoken_seconds(s) * 1000)
        speak = max(1, span - round(fc.SENTENCE_GAP_S * 1000))
        parts = _pieces(s)
        words = max(1, len(s.split()))
        t = at
        for i, part in enumerate(parts):
            share = round(speak * len(part.split()) / words)
            end = at + speak if i == len(parts) - 1 else t + share
            cues.append((t, end, part))
            t = end
        at += span
    return cues


def _captions_source(a: Any, cuts: dict) -> tuple[list[tuple[int, int, str]], str]:
    """The cues and where they came from, or Refusal by name."""
    want, subs = str(a.captions or "").strip(), str(a.subtitles or "").strip()
    if want and subs:
        raise Refusal("captions=script or subtitles=<file>, not both")
    if want == "script":
        if cuts.get("mode") != SCRIPTED:
            raise Refusal("captions=script needs a film cut from a narration script (script=)")
        path = Path(str(a.script or "")).expanduser()
        if not str(a.script or "").strip():
            raise Refusal("captions=script needs the film's script= file")
        data = _read_owner_file(path, "narration script", SRT_MAX, a.desk)
        cues = script_cues(data.decode("utf-8", "replace"))
        said = cues[-1][1] if cues else 0
        end = round(float((cuts.get("segments") or [{}])[-1].get("end", 0)) * 1000)
        from xlii import film_cuts as fc

        if abs(said + round(fc.SENTENCE_GAP_S * 1000) - end) > 1:
            raise Refusal("the script reads to another length than the cut list — it changed since the film was cut")
        return cues, "the script"
    if want:
        raise Refusal(f"captions={want!r}: the word is script, or give subtitles=<file.srt>")
    path = Path(subs).expanduser()
    if path.suffix.lower() not in (".srt", ".vtt"):
        raise Refusal("subtitles is a .srt (or .vtt) file")
    cues = parse_srt(_read_owner_file(path, "subtitle file", SRT_MAX, a.desk).decode("utf-8", "replace"))
    end = round(float((cuts.get("segments") or [{}])[-1].get("end", 0)) * 1000)
    late = next((n for n, (_a, b, _t) in enumerate(cues, 1) if b > end + 1), 0)
    if late:
        raise Refusal(f"caption {late} runs past the film's end ({end / 1000:.3f} s)")
    return cues, path.name


def _read_owner_file(path: Path, what: str, limit: int, desk: str = "") -> bytes:
    """An owner's file (the script, the subtitle file): a regular file, at
    most *limit* bytes. A relative path is read from the desk."""
    if not path.is_absolute() and desk:
        path = Path(desk) / path
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError as e:
        raise Refusal(f"cannot read the {what} {path.name}: {e.strerror or e}") from None
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise Refusal(f"the {what} {path.name} is not a file")
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise Refusal(f"the {what} {path.name} is over {limit >> 10} KiB")
    return data


def v_captions(a: Any) -> str:
    """The captions the film would carry, shown word for word before any is
    put on (productions P5): from the narration script, timed as its cut list
    was, or from the owner's subtitle file — answers ``ready — … (sha256 …)``,
    a blank line and the SubRip text, or ``none`` when the film asked for
    none. Writes nothing."""
    home = house(a.desk, a.name)
    cuts = pinned_cuts(home, a.pin)
    if not str(a.captions or "").strip() and not str(a.subtitles or "").strip():
        return "none — no captions asked (captions= and subtitles= left out): the film is delivered as stitched"
    folder = production(a.desk, a.name)
    if (folder / FILM).is_symlink() or not (folder / FILM).is_file():
        raise Refusal(f"no {FILM} yet — captions go on after the stitch")
    cues, source = _captions_source(a, cuts)
    srt = render_srt(cues)
    return (f"ready — {len(cues)} caption{'s' if len(cues) != 1 else ''} over {cues[-1][1] / 1000:.3f} s, "
            f"from {source} (sha256 {_sha(srt.encode('utf-8'))})\n\n{srt}")


def _mux_captions(film: Path, srt: Path, dest: Path) -> None:
    """The film with the captions as a text track: the picture and the sound
    copied untouched (no re-encode), the text a ``mov_text`` stream shown by
    default."""
    import subprocess

    argv = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-n", "-protocol_whitelist", "file",
            "-i", str(film), "-i", str(srt), "-map", "0:v", "-map", "0:a?", "-map", "1:0",
            "-c", "copy", "-c:s", "mov_text", "-disposition:s:0", "default", "-movflags", "+faststart", str(dest)]
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=LOCAL_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        raise Refusal(f"ffmpeg took over {LOCAL_TIMEOUT_S} s putting the captions on") from None
    if cp.returncode != 0 or not dest.is_file():
        raise Refusal(f"ffmpeg could not put the captions on: {_gv().clean(cp.stderr.strip()[-200:], 200)}")


def _text_track(film: Path) -> str:
    """The captioned film's text track, read back as SubRip by ffmpeg."""
    import subprocess

    argv = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file",
            "-i", str(film), "-map", "0:s:0", "-f", "srt", "-"]
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=LOCAL_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        raise Refusal("ffmpeg took too long reading the captions back") from None
    if cp.returncode != 0:
        raise Refusal(f"the captioned film's text track does not read back: {_gv().clean(cp.stderr.strip()[-200:], 200)}")
    return cp.stdout


def v_caption(a: Any) -> str:
    """The approved captions on the film (productions P5): the text the owner
    said yes to arrives on stdin, exactly as ``captions`` showed it; its
    sha256 is checked, it is written fresh as ``stitch/captions.srt`` and
    laid on ``film.mp4`` as a text track into a NEW ``film-captioned.mp4``
    (picture and sound copied, never re-encoded); then the track is read back
    and must say what was approved, cue for cue, or the file is set aside."""
    shown = sys.stdin.read(SRT_MAX + 4096)
    m = _READY.match(shown)
    if not m:
        raise Refusal("approved is the captions step's answer as shown (ready — … then the captions)")
    srt = shown[m.end():].rstrip("\n") + "\n"      # a job's record keeps the answer without its last newline
    if _sha(srt.encode("utf-8")) != m.group(1):
        raise Refusal("the captions are not the ones shown for approval (their sha256 differs)")
    cues = parse_srt(srt)
    home = house(a.desk, a.name)
    cuts = pinned_cuts(home, a.pin)
    end = round(float((cuts.get("segments") or [{}])[-1].get("end", 0)) * 1000)
    if cues[-1][1] > end + 1:
        raise Refusal(f"a caption runs past the film's end ({end / 1000:.3f} s)")
    folder = production(a.desk, a.name)
    film = folder / FILM
    if film.is_symlink() or not film.is_file():
        raise Refusal(f"no {FILM} to put the captions on")
    stage = _sub(folder, STAGE, make=True)
    if os.path.lexists(stage / CAPTIONS_SRT):
        _set_aside(stage / CAPTIONS_SRT)
    _write_fresh(stage / CAPTIONS_SRT, srt.encode("utf-8"))
    dest = folder / CAPTIONED
    if os.path.lexists(dest):
        _set_aside(dest)                 # captioned again: a new file, the old one kept aside
    _mux_captions(film, stage / CAPTIONS_SRT, dest)
    back = parse_srt(_text_track(dest))
    if back != cues:
        _set_aside(dest)
        raise Refusal("the captioned film's text track does not say what was approved — set aside")
    rel = f".xlii/agents/iris/film/{a.name}/{CAPTIONED}"
    return (f"captions on — {len(cues)} caption{'s' if len(cues) != 1 else ''} as approved, read back from the "
            f"text track; picture and sound copied untouched → {rel}")


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's card-specific check of a step's params ('' when they pass)."""
    gv = _gv()
    name = params.get("name")
    if name is not None and not gv.FILM_NAME.fullmatch(str(name)):
        return "name is the film's folder name (letters, digits, . _ -)"
    engine, model = params.get("engine"), params.get("model")
    if engine not in (None, "") or model not in (None, ""):
        try:
            film_limits(str(engine or ""), str(model or ""))
        except Refusal as e:
            return str(e)
    return ""


_STAGED = re.compile(r".*staged for the stitch: (stitch/track\.[a-z0-9]{1,5}|clips(?= \(no track))(?: \(no track[^()]*\))?$",
                     re.S)


def task_output(action_id: str, answer: str) -> Optional[str]:
    """The token a durable step keeps (``instrument_run.task_output``): gather's
    pin, the scenes' sha256, the staged track's path. None for the rest."""
    text = str(answer or "").strip()
    if action_id == "gather":
        m = re.search(r"pin (cuts:[0-9a-f]{64},track:(?:[0-9a-f]{64}|none))$", text)
        return m.group(1) if m else ""
    if action_id == "scenes":
        m = re.search(r"sha256 ([0-9a-f]{64})$", text)
        return m.group(1) if m else ""
    if action_id == "stage":
        m = _STAGED.match(text)
        return m.group(1) if m else ""
    return None


def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.film", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for verb, fn in (("gather", v_gather), ("cuts", v_cuts), ("scenes", v_scenes), ("check", v_check),
                     ("stage", v_stage), ("receipt", v_receipt), ("canon", v_canon),
                     ("missing", v_missing), ("local", v_local), ("captions", v_captions),
                     ("caption", v_caption)):
        s = sub.add_parser(verb)
        s.add_argument("--desk", required=True)
        s.add_argument("--name", required=True)
        if verb == "gather":
            s.add_argument("--track", default="")       # left out: a film with no track
            s.add_argument("--cuts", required=True)
        elif verb == "canon":
            s.add_argument("--canon", default="")       # left out: no canon, Iris draws every ref
            s.add_argument("--footage", default="")     # the footage driver's clips (productions P4)
        elif verb not in ("missing", "local"):
            s.add_argument("--pin", required=True)
        if verb in ("cuts", "scenes"):
            s.add_argument("--engine", default=DEFAULT_ENGINE)
            s.add_argument("--model", default="")             # the engine's default
        if verb in ("check", "missing", "local"):
            s.add_argument("--scenes", required=True)
        if verb == "captions":
            s.add_argument("--captions", default="")    # script: from the narration script
            s.add_argument("--subtitles", default="")   # the owner's .srt / .vtt
            s.add_argument("--script", default="")      # the film's script= file
        if verb == "stage":
            s.add_argument("--takes", required=True)
            s.add_argument("--scenes", default="")      # productions P4: which scene is a render
        s.set_defaults(verb_fn=fn)
    s = sub.add_parser("engines")
    s.set_defaults(verb_fn=v_engines)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


__all__ = ["DATA_PARAMS", "build_parser", "check_params", "check_scenes", "main", "parse_cuts", "render_seconds",
           "task_output"]

if __name__ == "__main__":
    sys.exit(main())
