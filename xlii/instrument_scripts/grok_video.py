"""grok-imagine video verbs — the ``grok-video`` stock card (xlii/stock_plugins/grok-video.md).

``python -m xlii.instrument_scripts.grok_video <verb> <folder> --desk <desk> …``:
start · status · last-frame (proposals/grok-film.md G1) · stitch (G2). Every verb works
inside one **production folder**, pinned to the desk:
``<desk>/.xlii/agents/iris/film/<name>/`` — never under ``~/.xlii/agents/``
(the house's poll could not open it there), never through a symlink from
``.xlii`` down. Nothing a verb reads or writes is outside that folder.

* ``start`` renders one scene on xAI's video API: the prompt, the length
  (6–15 s, and no longer than the model takes) and up to the model's limit of
  reference pictures inside the folder. Each ref is read once (no symlink, no
  hard link, size-capped), decoded and drawn again as a PNG — those bytes are
  what is sent. Every check runs before the request, and ``renders/`` is made
  and proved writable first; the house meter must be LIVE. The request's
  record lands in ``renders/<id>.json`` (written atomically: the prompt's
  hash, the length, the refs, the model, the time). A render that started but
  could not be recorded still answers ``started <id> but not recorded: …`` —
  a paid render is never lost. Every render spends, so the card marks it
  ``plan: true``, and its preview (:func:`preview_line`) shows the scene, the
  length, the refs and the price before the owner approves.
* ``status`` polls one request. Its answer's first word is a state xlii
  names — ``running``, ``done`` or ``failed`` — never the server's text, so a
  durable job's wait step can branch on it (``until done|failed`` ends); the
  server's words, when any, come after, cleaned, scrubbed and capped. ``done``
  streams the clip into ``renders/`` and publishes it as a NEW file,
  ``renders/<id>.mp4`` (its bytes must be an MP4). ``done`` and the server's
  ``failed`` / ``expired`` are sticky: a later status answers from the record
  and asks nothing. A look that cannot be made — the house DARK, no key, the
  network, a download that broke — exits 1 and changes nothing.
* ``last-frame`` pulls a clip's final frame into a NEW PNG in the folder with
  ffmpeg (``-n``), the next scene's reference.
* ``stitch`` lays the takes end to end over the original audio into one NEW
  ``.mp4`` in the folder, each clip cut to its segment of the cut list and the
  film exactly as long as the audio (``xlii/instrument_scripts/film_stitch.py``);
  ``audio=clips`` is a film with no track: each take keeps its own sound.

The xAI key is read inside this process, the way /imagine reads it (the
config's keys, vault-backed or not) — never from argv — and is scrubbed, with
any 8-character piece of it, from every line before it is cut or printed.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, dest_file, input_folder, play, write_new

# The card's defaults — the card repeats them (a test holds the two together),
# and the preview reads a proposed line with them, since a line names only the
# params given.
DEFAULT_MODEL = "grok-imagine-video-1.5"
DEFAULT_DURATION = 10
DEFAULT_ASPECT = "16:9"
DEFAULT_RESOLUTION = "720p"
MIN_DURATION, MAX_DURATION = 6, 15      # the owner's range for a scene (2026-10-15)
FILM_SEAT = "iris"
FILM_PARTS = (".xlii", "agents", FILM_SEAT, "film")
FILM_HOME = "/".join(FILM_PARTS)        # .xlii/agents/iris/film — on the desk
FILM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PROMPT_MAX = 4000
SHOWN_PROMPT = 1000
SERVER_SHOWN = 200
RENDERS = "renders"
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")      # always fullmatch
FFMPEG_TIMEOUT = 45
SECRET_PIECE = 8                        # the shortest piece of the key that is scrubbed

# What ``failed`` may say next: xlii's words. The server's error codes
# (https://docs.x.ai/developers/model-capabilities/video/generation "Error
# Handling") pass through when they are on this list; anything else is
# ``unknown`` with the server's text after it.
FAIL_REASONS = (
    "invalid_argument", "permission_denied", "failed_precondition", "service_unavailable",
    "internal_error", "moderation", "no_video", "not_mp4", "too_large", "expired", "unknown_request",
    "existing_file_differs", "unknown",
)
# The reasons the server decided: a record that says one of these is final.
STICKY_REASONS = frozenset(FAIL_REASONS) - {"unknown_request", "existing_file_differs"}
STATES = ("running", "done", "failed")

_SECRETS: list[str] = []

# The params this script parses as data (grok-film G3 review L1): last-frame's
# at= is a number of seconds, read as one and nothing else — the film fills it
# from scenes.json (G1 review M1) without asking the owner.
DATA_PARAMS = {"last-frame": ("at",)}


# --------------------------------------------------------------------------- #
#  words that leave this process
# --------------------------------------------------------------------------- #

# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def scrub(text: str) -> str:
    """*text* with every known secret replaced — the whole key, then any
    piece of it at least :data:`SECRET_PIECE` long from either end (what a
    cut line would leave of it)."""
    for s in _SECRETS:
        if not s or len(s) < 4:
            continue
        text = text.replace(s, "[secret]")
        for n in range(len(s) - 1, SECRET_PIECE - 1, -1):
            text = text.replace(s[:n], "[secret]").replace(s[-n:], "[secret]")
    return text


def clean(text: Any, limit: int) -> str:
    """A string as one printable line: secrets scrubbed FIRST, control and
    format characters dropped, whitespace collapsed, at most *limit*
    characters."""
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = scrub(s)
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp") or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def quoted(text: Any, limit: int) -> str:
    """A stranger's words (the server's error, the owner's prompt) inside
    double quotes, scrubbed, cleaned and capped, so they never read as xlii's."""
    return '"' + clean(text, limit).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _job_note(line: str) -> None:
    """A line for the owner that must survive: stderr, and the durable job's
    own log when this runs as a job's step (``XLII_JOB_ID``)."""
    text = scrub(line)
    print(text, file=sys.stderr)
    job = os.environ.get("XLII_JOB_ID", "").strip()
    if not job:
        return
    try:
        from xlii.job_runs import log_path

        with open(log_path(job), "a", encoding="utf-8") as fh:
            fh.write(f"[{_now()}] {job} grok-video: {text}\n")
    except Exception:  # noqa: BLE001 — stderr already has it
        pass


# --------------------------------------------------------------------------- #
#  the production folder — on the desk, no symlink from .xlii down
# --------------------------------------------------------------------------- #

def folder_shape_problem(raw: Any) -> str:
    """'' when *raw* (as a line names it) reads as a production folder —
    ``.xlii/agents/iris/film/<name>`` on the desk — else why. Nothing on disk
    is read."""
    text = str(raw or "").strip()
    if not text:
        return f"folder is the production folder, {FILM_HOME}/<name>/ on the desk"
    from xlii.project_paths import xlii_user_root

    expanded = os.path.normpath(os.path.expanduser(text))
    agents = os.path.normpath(str(xlii_user_root() / "agents"))
    real = os.path.realpath(expanded) if os.path.isabs(expanded) else expanded
    if any(x == agents or x.startswith(agents + os.sep) for x in (expanded, real)):
        return (f"refused: {text} is under ~/.xlii/agents/ — a production folder lives on the desk, "
                f"{FILM_HOME}/<name>/, where the house's poll can read it")
    parts = expanded.split(os.sep)
    if len(parts) < 5 or tuple(parts[-5:-1]) != FILM_PARTS or not FILM_NAME.fullmatch(parts[-1]):
        return f"folder is the production folder, {FILM_HOME}/<name>/ on the desk, got {clean(text, 120)}"
    return ""


def production_folder(raw: str, desk: str) -> Path:
    """The folder, checked: exactly ``<desk>/.xlii/agents/iris/film/<name>``,
    each of those parts a real folder (no symlink), never under
    ``~/.xlii/agents/``."""
    why = folder_shape_problem(raw)
    if why:
        raise Refusal(why)
    if not str(desk or "").strip():
        raise Refusal("no desk: the card passes --desk ${XLII_DESK}")
    desk_p = Path(os.path.normpath(os.path.expanduser(str(desk))))
    folder = Path(os.path.normpath(os.path.expanduser(str(raw))))
    if not folder.is_absolute():
        folder = Path(os.path.normpath(desk_p / folder))
    if folder.parent != desk_p.joinpath(*FILM_PARTS):
        raise Refusal(f"folder {folder} is not this desk's {FILM_HOME}/<name>/ ({desk_p})")
    walk = desk_p
    for part in (*FILM_PARTS, folder.name):
        walk = walk / part
        try:
            st = os.lstat(walk)
        except FileNotFoundError:
            raise Refusal(f"no such folder: {walk}") from None
        if stat.S_ISLNK(st.st_mode):
            raise Refusal(f"refused: {walk} is a symlink — a production folder is a real folder on the desk")
        if not stat.S_ISDIR(st.st_mode):
            raise Refusal(f"not a folder: {walk}")
    return input_folder(str(folder))


def inside(folder: Path, raw: str, *, what: str) -> Path:
    """*raw* (relative to the folder, or absolute) as a path whose real path
    is inside the folder's — a symlink, a ``..`` or an absolute path out is
    refused by name."""
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = folder / p
    real, home = os.path.realpath(p), os.path.realpath(folder)
    if os.path.commonpath([real, home]) != home or real == home:
        raise Refusal(f"{what} {clean(raw, 120)} is outside the production folder {folder}")
    return p


def renders_dir(folder: Path, *, make: bool = False) -> Path:
    """``<folder>/renders`` — a plain folder inside the production folder
    (never a symlink or a file that would carry a record or a clip out)."""
    renders = folder / RENDERS
    if make and not os.path.lexists(renders):
        try:
            renders.mkdir()
        except FileExistsError:
            pass
        except OSError as e:
            raise Refusal(f"cannot make {renders}: {clean(e, 120)}") from None
    try:
        st = os.lstat(renders)
    except FileNotFoundError:
        return renders
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise Refusal(f"{renders} is not a folder this card writes into (a file or a symlink)")
    return renders


def probe_writable(renders: Path) -> None:
    try:
        fd, tmp = tempfile.mkstemp(dir=str(renders), prefix=".probe-", suffix=".part")
        os.close(fd)
        os.unlink(tmp)
    except OSError as e:
        raise Refusal(f"cannot write into {renders}: {clean(e, 120)} — nothing was sent") from None


# --------------------------------------------------------------------------- #
#  the checks — every one before any request
# --------------------------------------------------------------------------- #

def model_limits(model: str) -> Any:
    from xlii.media_client import VIDEO_MODELS

    spec = VIDEO_MODELS.get(model)
    if spec is None:
        raise Refusal(f"model is one of {', '.join(VIDEO_MODELS)}, got {clean(model, 60)!r}")
    return spec


def film_limits(model: str) -> Any:
    """What the film task needs to know of *model* (``film_engines.FilmLimits``):
    renders of 6 s up to the model's longest (15, or 10 on the base model), a
    cut list of 6–15 s (5–10 on the base model: its audio rule needs the
    longest at least twice the shortest), the model's references less one for
    the last frame of the scene before, xAI's list price."""
    from xlii.instrument_scripts.film_engines import FilmLimits, cut_range
    from xlii.media_client import video_usd

    spec = model_limits(model)
    top = min(MAX_DURATION, spec.max_seconds)
    durations = tuple(range(MIN_DURATION, top + 1))
    lo, hi = cut_range(durations)
    return FilmLimits(engine="grok-video", model=model, durations=durations, cut_min=lo, cut_max=hi,
                      scene_refs=spec.max_refs - 1, usd_per_second=video_usd(model, 1))


def check_duration(raw: Any, model: str) -> int:
    text = str(raw if raw not in (None, "") else DEFAULT_DURATION).strip()
    top = min(MAX_DURATION, model_limits(model).max_seconds)
    if not re.fullmatch(r"[0-9]{1,3}(\.0+)?", text):
        raise Refusal(f"duration is whole seconds from {MIN_DURATION} to {top} on {model}, got {clean(text, 20)!r}")
    n = int(text.split(".")[0])
    if not MIN_DURATION <= n <= top:
        raise Refusal(f"duration is {MIN_DURATION} to {top} seconds on {model}, got {n}")
    return n


def ref_names(raw: Any) -> list[str]:
    """``refs=a.png,cast/b.png`` → the names, in order; empty pieces dropped."""
    return [p.strip() for p in str(raw or "").split(",") if p.strip()]


def picture_names(params: dict[str, Any]) -> list[str]:
    """Every picture a start sends, in order: the refs, then ``image`` — the
    picture that leads the scene in (the film's last frame of the scene
    before), which grok-imagine takes as one more reference (google-ecosphere
    G1: the film names it apart, so an engine with a first-frame slot can put
    it there)."""
    image = str(params.get("image") or "").strip()
    return ref_names(params.get("refs")) + ([image] if image else [])


def _choice(params: dict[str, Any], key: str, default: str) -> str:
    return str(params.get(key) or default).strip()


def check_start_params(params: dict[str, Any]) -> str:
    """The pure half of ``start``'s checks (no file read): '' or the reason."""
    try:
        if "folder" in params:
            why = folder_shape_problem(params.get("folder"))
            if why:
                raise Refusal(why)
        model = _choice(params, "model", DEFAULT_MODEL)
        spec = model_limits(model)
        check_duration(params.get("duration"), model)
        prompt = str(params.get("prompt") or "")
        if not prompt.strip():
            raise Refusal("prompt is the scene to render; it is empty")
        if len(prompt) > PROMPT_MAX:
            raise Refusal(f"prompt is at most {PROMPT_MAX} characters, got {len(prompt)}")
        names = picture_names(params)
        if len(names) > spec.max_refs:
            raise Refusal(f"refs: {len(names)} pictures; {model} takes at most {spec.max_refs}")
        if len(set(names)) != len(names):
            raise Refusal("refs: a picture is named twice")
        for n in names:
            if not n.lower().endswith(PICTURE_SUFFIXES):
                raise Refusal(f"refs: {clean(n, 80)} is not a picture ({', '.join(PICTURE_SUFFIXES)})")
        from xlii.media_client import VIDEO_ASPECTS, VIDEO_RESOLUTIONS

        aspect = _choice(params, "aspect", DEFAULT_ASPECT)
        if aspect not in VIDEO_ASPECTS:
            raise Refusal(f"aspect is one of {', '.join(VIDEO_ASPECTS)}, got {clean(aspect, 20)!r}")
        res = _choice(params, "resolution", DEFAULT_RESOLUTION)
        if res not in VIDEO_RESOLUTIONS:
            raise Refusal(f"resolution is one of {', '.join(VIDEO_RESOLUTIONS)}, got {clean(res, 20)!r}")
    except Refusal as e:
        return str(e)
    return ""


def check_refs(folder: Path, raw: Any, model: str) -> tuple[list[bytes], list[str]]:
    """Each named picture inside the folder by its real path, read ONCE and
    re-encoded (``media_client.check_video_references``): the PNG bytes to
    send, and each ref's path relative to the real folder. Nothing is sent.
    *raw* is ``refs=``'s text or a list of names."""
    from xlii.media_client import check_video_references

    home = os.path.realpath(folder)
    names = raw if isinstance(raw, list) else ref_names(raw)
    real = [os.path.realpath(inside(folder, n, what="ref")) for n in names]
    try:
        pngs = check_video_references(real, model=model)
    except ValueError as e:
        raise Refusal(f"refs: {clean(e, 200)}") from None
    return pngs, [os.path.relpath(r, home) for r in real]


# --------------------------------------------------------------------------- #
#  the key, the record
# --------------------------------------------------------------------------- #

def api_key() -> str:
    """The xAI key the way /imagine finds it: the config's first key pair
    (a vault-backed entry is opened here). Never from argv or the env."""
    try:
        from xlii.config import GlobalConfig

        pairs = GlobalConfig.load().key_pairs()
    except Exception as e:  # noqa: BLE001 — an unreadable config or vault is the reason
        raise Refusal(f"no xAI key: {clean(e, 200)}") from None
    key = str(pairs[0].api_key or "") if pairs else ""
    if not key:
        raise Refusal("no xAI API key configured — run xlii setup")
    _SECRETS.append(key)
    return key


def assert_live(what: str) -> None:
    from xlii.power import HouseDark
    from xlii.power import assert_live as _live

    try:
        _live(what=what)
    except HouseDark as e:
        raise Refusal(str(e)) from None


def record_path(folder: Path, request_id: str) -> Path:
    return renders_dir(folder) / f"{request_id}.json"


def write_record(folder: Path, record: dict[str, Any]) -> None:
    from xlii.atomicio import write_text_atomic

    path = record_path(folder, record["request_id"])
    if path.is_symlink():
        raise Refusal(f"the record {path} is a symlink; refused")
    write_text_atomic(path, json.dumps(record, indent=1, sort_keys=True) + "\n")


def set_aside(path: Path) -> Optional[Path]:
    """An earlier record under the same id is kept: moved to
    ``<id>.<UTC time>[-n].json``, never written over."""
    if not os.path.lexists(path):
        return None
    stem = path.name[: -len(".json")]
    for n in range(100):
        aside = path.with_name(f"{stem}.{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
                               + (f"-{n}" if n else "") + ".json")
        try:
            os.link(path, aside, follow_symlinks=False)
        except FileExistsError:
            continue
        os.unlink(path)
        return aside
    raise Refusal(f"cannot set the earlier record {path.name} aside")


INTENT_PREFIX = ".intent-"


def write_intent(renders: Path, intent: dict[str, Any]) -> Optional[Path]:
    """``renders/.intent-<UTC time>-<pid>.json`` — a render about to be sent
    (review H1). Never written over; None when it could not be written (the
    request is still made: the folder was proved writable just before)."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = renders / f"{INTENT_PREFIX}{stamp}-{os.getpid()}.json"
    try:
        write_new(path, lambda fh: fh.write((json.dumps(intent, indent=1, sort_keys=True) + "\n").encode()))
    except Refusal:
        return None
    return path


def _drop(path: Optional[Path]) -> None:
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink()


def read_record(folder: Path, request_id: str) -> dict[str, Any]:
    path = record_path(folder, request_id)
    if path.is_symlink() or not path.is_file():
        raise Refusal(f"no render {request_id} in {folder / RENDERS} — start one first")
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refusal(f"the record {path.name} is unreadable: {clean(e, 120)}") from None
    if not isinstance(rec, dict) or rec.get("request_id") != request_id:
        raise Refusal(f"the record {path.name} is not render {request_id}")
    return rec


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def price_line(model: str, seconds: int) -> str:
    from xlii.media_client import VIDEO_PRICE_CHECKED, video_usd

    usd = video_usd(model, seconds)
    if usd is None:
        return f"price unknown for {model}"
    return f"≈ ${usd:.2f} for {seconds} s (xAI list price {VIDEO_PRICE_CHECKED}; reference inputs not priced there)"


# --------------------------------------------------------------------------- #
#  start
# --------------------------------------------------------------------------- #

def v_start(a: Any) -> str:
    folder = production_folder(a.folder, a.desk)
    params = {"prompt": a.prompt, "refs": a.refs, "image": a.image, "duration": a.duration, "model": a.model,
              "aspect": a.aspect, "resolution": a.resolution}
    why = check_start_params(params)
    if why:
        raise Refusal(why)
    model, aspect, res = _choice(params, "model", DEFAULT_MODEL), _choice(params, "aspect", DEFAULT_ASPECT), \
        _choice(params, "resolution", DEFAULT_RESOLUTION)
    seconds = check_duration(a.duration, model)
    pngs, refs = check_refs(folder, picture_names(params), model)
    renders = renders_dir(folder, make=True)
    probe_writable(renders)
    assert_live("video render")
    key = api_key()
    from xlii.media_client import generate_video_start

    prompt_sha = hashlib.sha256(a.prompt.encode("utf-8")).hexdigest()
    # The intent, written BEFORE the request (grok-film G3 review H1): a render
    # that was sent and never recorded (the process died before the record) is
    # still on the folder as .intent-*.json — its prompt's hash, its length, when.
    intent = write_intent(renders, {"prompt_sha256": prompt_sha, "duration": seconds, "refs": refs,
                                    "model": model, "by": clean(a.by, 40), "started_at": _now(),
                                    "status": "sending"})
    try:
        request_id = generate_video_start(a.prompt, api_key=key, model=model, duration=seconds,
                                          references=pngs, aspect_ratio=aspect, resolution=res)
    except ValueError as e:
        _drop(intent)                       # refused here, before anything was sent
        raise Refusal(clean(e, 200)) from None
    except Exception as e:  # noqa: BLE001 — the server's refusal, one line
        from xlii.media_client import MediaHTTPError

        if isinstance(e, MediaHTTPError) or getattr(e, "not_sent", False):
            _drop(intent)                   # the server answered (or nothing left): nothing started
            raise Refusal(f"start failed: {quoted(e, SERVER_SHOWN)}") from None
        # a timeout, a lost connection, an odd answer: the render may have
        # started and been paid — the intent stays, and the door is told
        from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, SentUnknown

        raise SentUnknown(f"start failed, {MAY_HAVE_BEEN_SENT} (the intent is kept in renders/): "
                          f"{quoted(e, SERVER_SHOWN)}") from None
    # The render is paid from here on: whatever goes wrong now, its id is said.
    try:
        if not REQUEST_ID.fullmatch(request_id):
            raise Refusal("its id is not a plain name")
        renders = renders_dir(folder)
        aside = set_aside(renders / f"{request_id}.json")
        write_record(folder, {
            "request_id": request_id, "model": model, "duration": seconds, "aspect": aspect, "resolution": res,
            "prompt_sha256": prompt_sha,
            "refs": refs, "started_at": _now(), "by": clean(a.by, 40), "status": "running",
        })
        _drop(intent)                       # merged into renders/<id>.json
    except Exception as e:  # noqa: BLE001 — never lose a paid render
        why = str(e) if isinstance(e, Refusal) else f"{type(e).__name__}: {e}"
        said = request_id if REQUEST_ID.fullmatch(request_id) else quoted(request_id, 140)
        line = f"started {said} but not recorded: {clean(why, 200)}"
        _job_note(line)
        return line
    kept = f"; the earlier record under that id kept as {aside.name}" if aside else ""
    return (f"started {request_id} — {seconds} s, {len(refs)} ref(s), {model}, {price_line(model, seconds)}; "
            f"record {RENDERS}/{request_id}.json{kept}; poll with status request={request_id}")


# --------------------------------------------------------------------------- #
#  status
# --------------------------------------------------------------------------- #

def _fail_reason(code: str) -> str:
    c = str(code or "").strip().lower()
    return c if c in FAIL_REASONS else "unknown"


def _is_mp4(path: Path) -> bool:
    try:
        with open(path, "rb", opener=lambda p, f: os.open(p, f | getattr(os, "O_NOFOLLOW", 0))) as fh:
            return fh.read(8)[4:8] == b"ftyp"
    except OSError:
        return False


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb", opener=lambda p, f: os.open(p, f | getattr(os, "O_NOFOLLOW", 0))) as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _publish(tmp: Path, dest: Path) -> bool:
    """*tmp* linked into place as *dest*, never over anything: False when
    *dest* appeared."""
    try:
        os.link(tmp, dest)
        return True
    except FileExistsError:
        return False
    except OSError as e:
        if e.errno == errno.EEXIST:
            return False
    def copy(fh: Any) -> None:
        with open(tmp, "rb") as src:
            shutil.copyfileobj(src, fh, 1 << 20)

    try:
        write_new(dest, copy)
    except Refusal as e:
        if "already exists" in str(e):
            return False
        raise
    return True


def v_status(a: Any) -> str:
    folder = production_folder(a.folder, a.desk)
    request_id = str(a.request or "")
    if not REQUEST_ID.fullmatch(request_id):
        raise Refusal("request is the id start answered (letters, digits, - _ .)")
    record = read_record(folder, request_id)
    clip_rel = f"{RENDERS}/{request_id}.mp4"
    clip = renders_dir(folder) / f"{request_id}.mp4"
    seconds = record.get("clip_seconds", record.get("duration"))
    if record.get("status") == "done" and record.get("clip") == clip_rel and clip.is_file():
        return f"done {clip_rel} ({seconds} s)"
    if record.get("status") == "failed" and record.get("reason") in STICKY_REASONS:
        return f"failed {record['reason']} — {request_id} (recorded {record.get('polled_at', '')}; start the scene again)"
    assert_live("video status")
    key = api_key()
    from xlii.media_client import (
        VIDEO_DONE,
        VIDEO_EXPIRED,
        VIDEO_FAILED,
        ClipTooLarge,
        MediaHTTPError,
        fetch_video_status,
        fetch_video_to,
        read_video_status,
    )

    def failed(reason: str, said: str = "", *, sticky: bool = True) -> str:
        if sticky:
            record.update(status="failed", reason=reason, polled_at=_now())
        else:
            record.update(polled_at=_now(), last_problem=reason)
        write_record(folder, record)
        return f"failed {reason} — {request_id}" + (f"; the server said {quoted(said, SERVER_SHOWN)}" if said else "")

    try:
        st = read_video_status(fetch_video_status(request_id, api_key=key))
    except MediaHTTPError as e:
        if e.status == 404:
            # another key's request, or one the server never had — not final: the key may come back
            return failed("unknown_request", str(e), sticky=False)
        if e.status == 410:
            return failed("expired", str(e))
        raise Refusal(f"status unavailable (HTTP {e.status}): {quoted(e, SERVER_SHOWN)}") from None
    except Exception as e:  # noqa: BLE001 — the look failed; the wait step reads it as unavailable
        raise Refusal(f"status unavailable: {quoted(e, SERVER_SHOWN)}") from None

    if st.state == VIDEO_EXPIRED:
        return failed("expired", st.error_message)
    if st.state == VIDEO_FAILED:
        return failed(_fail_reason(st.error_code), st.error_message)
    if st.state != VIDEO_DONE:
        record.update(status="running", polled_at=_now())
        write_record(folder, record)
        return "running" + (f" {st.progress}%" if st.progress is not None else "") + f" — {request_id}"

    renders = renders_dir(folder)
    fd, tmp_name = tempfile.mkstemp(dir=str(renders), prefix=f".{request_id}.", suffix=".part")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            if st.data is not None:
                fh.write(st.data)
            else:
                try:
                    fetch_video_to(st.url, fh)
                except ClipTooLarge:
                    return failed("too_large")
                except Exception as e:  # noqa: BLE001 — a local or network fault: try again later
                    raise Refusal(f"status unavailable: the clip did not download ({clean(e, 160)}); "
                                  "nothing recorded — poll again") from None
            fh.flush()
            os.fsync(fh.fileno())
        if not _is_mp4(tmp):
            return failed("not_mp4")
        digest, size = _sha256(tmp), tmp.stat().st_size
        renders_dir(folder)                                       # still a plain folder before the write
        if not _publish(tmp, clip):
            if not (clip.is_file() and not clip.is_symlink() and _is_mp4(clip) and _sha256(clip) == digest):
                return failed("existing_file_differs", sticky=False)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    shown = st.duration if st.duration is not None else seconds
    shown = int(shown) if isinstance(shown, float) and shown.is_integer() else shown
    record.update(status="done", clip=clip_rel, bytes=size, sha256=digest, saved_at=_now(), clip_seconds=shown)
    record.pop("last_problem", None)
    write_record(folder, record)
    return f"done {clip_rel} ({shown} s)"


# --------------------------------------------------------------------------- #
#  last-frame
# --------------------------------------------------------------------------- #

AT_WINDOW_S = 0.25          # last-frame at=: the stretch before the cut that is decoded


def ffmpeg_argv(clip: Path, out: Path, at: Optional[float] = None) -> list[str]:
    """The last frame: seek to the final second and let ``-update 1`` keep
    rewriting one image, so the frame left is the last one decoded. ``-n``:
    never over a file. With *at* (seconds), the last frame BEFORE that time —
    the frame the stitch shows last when it cuts the take to its scene
    (google-ecosphere G1 review M1): only the quarter second before *at* is
    decoded."""
    if at is None:
        seek = ["-sseof", "-1"]
    else:
        start = max(0.0, at - AT_WINDOW_S)
        seek = ["-ss", f"{start:.3f}", "-t", f"{at - start:.3f}"]
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            *seek, "-i", str(clip), "-map", "0:v:0", "-update", "1", str(out)]


def check_at(raw: Any) -> Optional[float]:
    """``at=`` — seconds into the clip, above 0 and at most an hour; None
    when left out (the clip's end)."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        at = round(float(text), 3)
    except ValueError:
        raise Refusal(f"at is seconds into the clip, got {clean(text, 20)!r}") from None
    if not (0 < at <= 3600):
        raise Refusal(f"at is seconds into the clip, above 0 and at most 3600, got {at:g}")
    return at


def _png_size(head: bytes) -> tuple[int, int]:
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return 0, 0
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def v_last_frame(a: Any) -> str:
    at = check_at(getattr(a, "at", ""))
    folder = production_folder(a.folder, a.desk)
    clip = inside(folder, a.clip, what="clip")
    if not clip.is_file():
        raise Refusal(f"no such clip: {clean(a.clip, 120)}")
    if not _is_mp4(Path(os.path.realpath(clip))):
        raise Refusal(f"{clip.name} is not an MP4")
    out = inside(folder, a.output, what="output")
    if not out.name.lower().endswith(".png"):
        raise Refusal("output is a new .png")
    # A frame already there is the same frame when its bytes are what ffmpeg
    # pulls again (a runner killed between the write and its checkpoint,
    # grok-film G3 review M2): it is kept; anything else is never written over.
    existing = out if (os.path.lexists(out) and not out.is_symlink() and out.is_file()) else None
    dest = out if existing is not None else dest_file(str(out), clip)
    exe = shutil.which("ffmpeg")
    if exe is None:
        raise Refusal("ffmpeg is not on PATH — install it (the ffmpeg package) for last-frame")
    work = Path(tempfile.mkdtemp(prefix=".last-frame-", dir=str(dest.parent)))
    try:
        frame = work / "frame.png"
        try:
            cp = subprocess.run(ffmpeg_argv(Path(os.path.realpath(clip)), frame, at), capture_output=True, text=True,
                                timeout=FFMPEG_TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise Refusal(f"ffmpeg took over {FFMPEG_TIMEOUT} s") from None
        if cp.returncode != 0 or not frame.is_file():
            raise Refusal(f"ffmpeg could not read a frame: {clean(cp.stderr, 200) or f'exit {cp.returncode}'}")
        data = frame.read_bytes()
        w, h = _png_size(data[:24])
        if not w or not h:
            raise Refusal("ffmpeg's frame is not a PNG")
        if existing is not None:
            fd = os.open(existing, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as fh:
                there = fh.read(len(data) + 1)
            if there != data or os.stat(existing).st_nlink != 1:
                raise Refusal(f"dest already exists, pick a new name: {a.output}")
        else:
            write_new(dest, lambda fh: fh.write(data))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    when = f"; taken at {at:.3f} s, where its scene ends" if at is not None else ""
    return f"last frame of {clip.name} → {dest} ({w}x{h}, {len(data):,} bytes); a ref for the next scene{when}"


# --------------------------------------------------------------------------- #
#  the door's hooks — read from a proposed line, nothing sent
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's card-specific check of a proposed or refused step
    (``instrument_run.play_line``): '' when this script takes the params,
    else the reason. No file is read and nothing is sent."""
    if action_id == "start":
        return check_start_params(params)
    if "folder" in params:
        why = folder_shape_problem(params.get("folder"))
        if why:
            return why
    if action_id == "status" and not REQUEST_ID.fullmatch(str(params.get("request") or "")):
        return "request is the id start answered (letters, digits, - _ .)"
    if action_id == "last-frame":
        try:
            check_at(params.get("at"))
        except Refusal as e:
            return str(e)
    if action_id == "stitch":
        from xlii.instrument_scripts import film_stitch

        try:
            film_stitch.crossfade_seconds(params.get("crossfade"))
        except Refusal as e:
            return str(e)
        if bool(ref_names(params.get("clips"))) == bool(str(params.get("scenes") or "").strip()):
            return "name the clips once: clips=a.mp4,b.mp4 or scenes=<a manifest in the folder>"
    return ""


def _ref_shown(folder: str, name: str) -> str:
    """A ref as its path relative to the production folder's real path, or
    marked when it lies outside (the run refuses it)."""
    f = os.path.expanduser(folder)
    joined = os.path.join(f, os.path.expanduser(name))
    try:
        if os.path.isabs(f) and os.path.isdir(f):
            home = os.path.realpath(f)
            rel = os.path.relpath(os.path.realpath(joined), home)
        else:
            rel = os.path.relpath(os.path.normpath(joined), os.path.normpath(f))
    except ValueError:
        rel = ".."
    if rel == ".." or rel.startswith(".." + os.sep):
        return f"{clean(name, 80)} (outside the folder: refused)"
    return clean(rel, 120)


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed ``/play grok-video start …`` line
    (``instrument_run.proposal_preview``): the scene, the length, the refs and
    the price, read here from the line's own params — never the seat's words."""
    if action_id != "start":
        return ""
    why = check_start_params(params)
    if why:
        return f"preview refused: {why}"
    model = _choice(params, "model", DEFAULT_MODEL)
    seconds = check_duration(params.get("duration"), model)
    names = picture_names(params)
    folder = str(params.get("folder") or "")
    refs = ", ".join(_ref_shown(folder, n) for n in names) if names else "none"
    prompt = " ".join(str(params.get("prompt") or "").split())
    more = len(prompt) - SHOWN_PROMPT
    shown = quoted(prompt[:SHOWN_PROMPT], SHOWN_PROMPT + 1) + (f" …{more} more" if more > 0 else "")
    return (f"render {price_line(model, seconds)} · {seconds} s · {model} · "
            f"{_choice(params, 'aspect', DEFAULT_ASPECT)} {_choice(params, 'resolution', DEFAULT_RESOLUTION)} · "
            f"refs ({len(names)}): {refs} · scene: {shown} · into {clean(folder, 120)}/{RENDERS}/")


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """What one ``start`` line spends, in US dollars, from its own params
    (``instrument_run.proposal_price``, review L6) — None when the line is not
    a start xAI lists a price for."""
    if action_id != "start" or check_start_params(params):
        return None
    from xlii.media_client import video_usd

    model = _choice(params, "model", DEFAULT_MODEL)
    usd = video_usd(model, check_duration(params.get("duration"), model))
    return round(float(usd), 4) if usd is not None else None


def replay_note(action_id: str, params: dict[str, Any], desk: str, since: float) -> str:
    """What may already have been sent for a ``start`` that a runner started
    and recorded no result for (review H1): the request records and the
    intents in the folder written from a minute before then, newest first,
    with the length and the prompt's hash each holds — so the owner can see a
    render that was paid before approving it again."""
    if action_id != "start":
        return ""
    try:
        folder = production_folder(str(params.get("folder") or ""), desk)
    except Refusal:
        return ""
    renders = folder / RENDERS
    try:
        names = [p for p in renders.iterdir() if p.suffix == ".json" and not p.is_symlink()]
    except OSError:
        return ""
    want = hashlib.sha256(str(params.get("prompt") or "").encode("utf-8")).hexdigest()
    rows = []
    for p in names:
        try:
            st = p.stat()
            rec = json.loads(p.read_text(encoding="utf-8")) if st.st_size < 65536 else {}
        except (OSError, ValueError):
            continue
        if st.st_mtime < since - 60 or not isinstance(rec, dict):
            continue
        same = " · this scene's prompt" if rec.get("prompt_sha256") == want else ""
        if p.name.startswith(INTENT_PREFIX):
            what = f"{RENDERS}/{p.name}: sent at {clean(rec.get('started_at'), 30)}, no request id recorded"
        else:
            what = (f"{RENDERS}/{p.name}: request {clean(rec.get('request_id'), 60)}, "
                    f"{clean(rec.get('status'), 20)}, started {clean(rec.get('started_at'), 30)}")
        rows.append((st.st_mtime, f"{what} · {clean(rec.get('duration'), 6)} s{same}"))
    rows.sort(reverse=True)
    if not rows:
        return f"nothing in {RENDERS}/ since then: it most likely was not sent"
    return "\n".join(r for _t, r in rows[:5])


_LAST_FRAME_ANSWER = re.compile(r"last frame of \S+ → (.+?) \(\d+x\d+, ")


def task_output(action_id: str, answer: str) -> Optional[str]:
    """What a durable task step keeps of an answer (``instrument_run.task_output``,
    grok-film G3): ``start`` keeps the request id (the wait step polls with it,
    the clip is ``renders/<id>.mp4``), ``last-frame`` the new picture's path in
    the production folder (the next scene's ref). "" when the answer holds
    none (a render that started but was not recorded: the step fails by name,
    its id in the job's log); None for the actions whose whole answer is kept."""
    text = str(answer or "").strip()
    if action_id == "start":
        m = re.match(r"started (\S+) — ", text)
        return m.group(1) if m and REQUEST_ID.fullmatch(m.group(1)) else ""
    if action_id == "last-frame":
        m = _LAST_FRAME_ANSWER.match(text)
        if not m:
            return ""
        parts = Path(m.group(1)).parts
        for i in range(len(parts) - 1, 4, -1):
            if tuple(parts[i - 5:i - 1]) == FILM_PARTS:
                return "/".join(parts[i:])          # relative to the folder (refs/scene-1-last.png)
        return ""
    return None


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.grok_video", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("start")
    s.add_argument("folder")
    s.add_argument("--desk", required=True)
    s.add_argument("--prompt", required=True)
    s.add_argument("--refs", default="")
    s.add_argument("--image", default="")
    s.add_argument("--duration", default=str(DEFAULT_DURATION))
    s.add_argument("--model", default=DEFAULT_MODEL)
    s.add_argument("--aspect", default=DEFAULT_ASPECT)
    s.add_argument("--resolution", default=DEFAULT_RESOLUTION)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_start)
    s = sub.add_parser("status")
    s.add_argument("folder")
    s.add_argument("--desk", required=True)
    s.add_argument("--request", required=True)
    s.set_defaults(verb_fn=v_status)
    s = sub.add_parser("last-frame")
    s.add_argument("folder")
    s.add_argument("--desk", required=True)
    s.add_argument("--clip", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--at", default="")
    s.set_defaults(verb_fn=v_last_frame)
    from xlii.instrument_scripts import film_stitch

    film_stitch.add_parser(sub)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    """Run one verb; everything it prints is scrubbed of the key first."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    out, err = io.StringIO(), io.StringIO()
    _SECRETS.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(build_parser(), argv)
    sys.stdout.write(scrub(out.getvalue()))
    sys.stderr.write(scrub(err.getvalue()))
    return code


__all__ = ["FAIL_REASONS", "STATES", "build_parser", "check_params", "ffmpeg_argv", "folder_shape_problem", "main",
           "preview_line"]

if __name__ == "__main__":
    sys.exit(main())
