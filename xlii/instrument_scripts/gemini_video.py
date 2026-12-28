"""Google Veo video verbs — the ``gemini-video`` stock card
(xlii/stock_plugins/gemini-video.md, proposals/google-ecosphere.md §3.2, G1).

``python -m xlii.instrument_scripts.gemini_video <verb> <folder> --desk <desk> …``:
start · status · last-frame — the ``grok-video`` card's action names and
shapes, so the film task (``engine=gemini-video``) swaps one for the other.
Every verb works inside the same **production folder** grok-video pins,
``<desk>/.xlii/agents/iris/film/<name>/`` (its checks are reused, not copied):
nothing a verb reads or writes is outside it.

* ``start`` asks Veo for one scene: ``POST /v1beta/models/<model>:predictLongRunning``
  on ``generativelanguage.googleapis.com`` with the prompt, the length, the
  aspect and — where the model takes them — the first frame (``image``, the
  last frame of the scene before in a film), the last frame (``last_frame``,
  first-to-last interpolation) and reference pictures (``refs``, Veo 3.1's
  asset references). Each picture is read once (no symlink, no hard link,
  size-capped), decoded and drawn again as a PNG — those bytes are what is
  sent. Every check runs before the request; ``renders/`` is made and proved
  writable first; the house meter must be LIVE. The answer's operation
  (``models/<model>/operations/<id>``) is recorded in ``renders/<id>.json``
  (written atomically) and ``<id>`` is the request id ``status`` takes. It is
  paid: the card marks it ``plan: true``, :func:`preview_line` and
  :func:`price_usd` read the price from the line.
* ``status`` polls the operation. The first word is ``running``, ``done`` or
  ``failed`` (then a reason from :data:`FAIL_REASONS`). ``done`` downloads the
  clip as a NEW ``renders/<id>.mp4``: https to a public host or Google's own
  API origin (the key is sent to that origin only, never after a redirect
  off it), at most :data:`VIDEO_MAX_BYTES`, its bytes an MP4. ``done`` and
  Google's failures are final; a look that cannot be made exits 1.
* ``last-frame`` is grok-video's verb itself (ffmpeg, a NEW ``.png``).

The stitch is not here: ``grok-video stitch`` reads any MP4 in the folder,
spends nothing and needs no key, so the film keeps it for every engine.

The key is the gigwork ``gemini`` preset's — the vault's ``gig`` namespace
first, the environment second (``chat_backend.resolve_gig_key``), the slot
gemini-sandbox reads — read inside this process, sent only as the
``x-goog-api-key`` header, and scrubbed (``xlii.key_scrub``: every
8-character window, any case, its base64) from every line printed. The host
is fixed; ``XLII_GEMINI_BASE`` overrides it only for a loopback origin (the
test suite's dead port).

**Verify against live docs** (no network on this build): the model ids, their
lengths, aspects, resolutions, which take ``lastFrame`` and
``referenceImages``, the request field names (the google-genai SDK's
``bytesBase64Encoded`` / ``mimeType`` for a picture, ``sampleCount``) and the
per-second prices in :data:`MODELS`. ``xlii models list --provider gemini
--all-models`` shows the ids the key can see.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import io
import json
import logging
import os
import re
import socket
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, Parser, Refusal, SentUnknown, play
from xlii.instrument_scripts import grok_video as gv

ENGINE = "gemini-video"
START_PATH = "/v1beta/models/{model}:predictLongRunning"
OPERATION_PATH = "/v1beta/{name}"
PRICE_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"
PRICE_READ = "2025-10, not re-read on this build"
VIDEO_MAX_BYTES = 512 * 1024 * 1024       # a finished clip, downloaded or inline
REQUEST_TIMEOUT = 100                     # seconds; the card's door waits 120
DOWNLOAD_TIMEOUT = 240                    # the status door waits 300
ANSWER_READ_MAX = 1 << 20                 # bytes of a start answer read (an operation name, nothing more)
STATUS_READ_MAX = 96 << 20                # bytes of a status answer read: Google may send the clip inline (G1 review H1)
REDIRECTS = (301, 302, 303, 307, 308)
SERVER_SHOWN = 200
PROMPT_MAX = gv.PROMPT_MAX
SHOWN_PROMPT = gv.SHOWN_PROMPT
RENDERS = gv.RENDERS
PICTURE_SUFFIXES = gv.PICTURE_SUFFIXES
REQUEST_ID = gv.REQUEST_ID
OPERATION = re.compile(r"(?:models/[a-z0-9][a-z0-9.-]{0,80}/)?operations/([A-Za-z0-9][A-Za-z0-9_.-]{0,127})")


# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


@dataclass(frozen=True)
class Veo:
    """One Veo model as the Gemini API takes it — verify against live docs."""
    durations: tuple[int, ...]        # durationSeconds it takes
    aspects: tuple[str, ...]
    resolutions: tuple[str, ...]
    max_refs: int                     # referenceImages (asset); 0 = none
    last_frame: bool                  # lastFrame (first-to-last interpolation)
    audio: bool                       # the clip carries generated sound
    usd_per_second: float


# Verify against live docs (https://ai.google.dev/gemini-api/docs/video and the
# pricing page): ids, lengths, aspects, what each takes, and the price, read
# 2025-10 and not re-read on this build. The 3.0 preview ids
# (veo-3.0-generate-preview, veo-3.0-fast-generate-preview) were superseded by
# the -001 ids and are not offered.
MODELS: dict[str, Veo] = {
    "veo-3.0-fast-generate-001": Veo((8,), ("16:9", "9:16"), ("720p", "1080p"), 0, False, True, 0.15),
    "veo-3.0-generate-001": Veo((8,), ("16:9", "9:16"), ("720p", "1080p"), 0, False, True, 0.40),
    "veo-3.1-fast-generate-preview": Veo((4, 6, 8), ("16:9", "9:16"), ("720p", "1080p"), 3, True, True, 0.15),
    "veo-3.1-generate-preview": Veo((4, 6, 8), ("16:9", "9:16"), ("720p", "1080p"), 3, True, True, 0.40),
    "veo-2.0-generate-001": Veo((5, 6, 7, 8), ("16:9", "9:16"), ("720p",), 0, False, False, 0.35),
}
DEFAULT_MODEL = "veo-3.0-fast-generate-001"
DEFAULT_DURATION = 8
DEFAULT_ASPECT = "16:9"
DEFAULT_RESOLUTION = "720p"               # Google's default: it is never sent, so a model without the field takes the line

# What ``failed`` may say next (google.rpc codes by name, and xlii's own).
FAIL_REASONS = (
    "invalid_argument", "permission_denied", "failed_precondition", "service_unavailable", "internal_error",
    "resource_exhausted", "deadline_exceeded", "cancelled", "moderation", "no_video", "not_mp4", "too_large",
    "unknown_request", "existing_file_differs", "unknown",
)
STICKY_REASONS = frozenset(FAIL_REASONS) - {"unknown_request", "existing_file_differs"}
_RPC = {1: "cancelled", 3: "invalid_argument", 4: "deadline_exceeded", 7: "permission_denied",
        8: "resource_exhausted", 9: "failed_precondition", 13: "internal_error", 14: "service_unavailable"}
STATES = ("running", "done", "failed")

_SECRETS: list[str] = []

# last-frame's at= is parsed as a number and nothing else (grok-video's verb, the same rule).
DATA_PARAMS = {"last-frame": ("at",)}


# --------------------------------------------------------------------------- #
#  words that leave this process
# --------------------------------------------------------------------------- #

def scrub(text: str) -> str:
    from xlii.key_scrub import scrub as _scrub

    return _scrub(str(text), _SECRETS)


def clean(text: Any, limit: int) -> str:
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = scrub(s)
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp") or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def quoted(text: Any, limit: int) -> str:
    return '"' + clean(text, limit).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _job_note(line: str) -> None:
    """A line that must survive: stderr, and the durable job's log (``XLII_JOB_ID``)."""
    text = scrub(line)
    print(text, file=sys.stderr)
    job = os.environ.get("XLII_JOB_ID", "").strip()
    if not job:
        return
    try:
        from xlii.job_runs import log_path

        with open(log_path(job), "a", encoding="utf-8") as fh:
            fh.write(f"[{_now()}] {job} {ENGINE}: {text}\n")
    except Exception:  # noqa: BLE001 — stderr already has it
        pass


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
#  the key, the house, the host — gemini-sandbox's slot and rules
# --------------------------------------------------------------------------- #

def api_key() -> str:
    """The key the gigwork gemini preset reads: the vault's ``gig`` namespace
    first, the environment second. Never from argv."""
    from xlii.instrument_scripts import gemini_sandbox as gs

    try:
        from xlii.chat_backend import resolve_gig_key

        key = str(resolve_gig_key(gs.KEY_PROVIDER, gs.key_env()) or "").strip()
    except Exception as e:  # noqa: BLE001 — an unreadable vault is the reason
        raise Refusal(f"{gs.key_howto()} ({clean(e, 120)})") from None
    if not key:
        raise Refusal(gs.key_howto())
    _SECRETS.append(key)
    if not gs.KEY_SHAPE.fullmatch(key):
        raise Refusal("the stored Gemini key is not a key (8 to 256 letters, digits, - or _) — store it again: "
                      f"`xlii auth set gig {gs.key_env()}`. Nothing was sent.")
    return key


def assert_live(what: str) -> None:
    from xlii.power import HouseDark
    from xlii.power import assert_live as _live

    try:
        _live(what=what)
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


def api_base() -> str:
    from xlii.instrument_scripts.gemini_sandbox import api_base as _base

    return _base()


def _origin(url: str) -> tuple[str, str]:
    u = urllib.parse.urlsplit(url)
    return u.scheme, u.netloc


class _Hold(urllib.request.HTTPRedirectHandler):
    """No redirect is followed by urllib: a 3xx comes back as an HTTPError the
    caller reads (the API answers none; the download hops by its own rules)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def _opener(url: str) -> Any:
    handlers: list[Any] = [_Hold()]
    host = urllib.parse.urlsplit(url).hostname or ""
    if host in ("127.0.0.1", "localhost", "::1"):
        handlers.append(urllib.request.ProxyHandler({}))     # a loopback origin is never proxied
    return urllib.request.build_opener(*handlers)


def _headers(key: str) -> dict[str, str]:
    from xlii.instrument_scripts.gemini_sandbox import KEY_HEADER, client_id

    return {KEY_HEADER: key, "Content-Type": "application/json", "User-Agent": client_id()}


def _server_words(e: urllib.error.HTTPError) -> str:
    try:
        raw = e.read(8192) or b""
    except Exception:  # noqa: BLE001
        raw = b""
    try:
        err = json.loads(raw.decode("utf-8", "replace")).get("error") or {}
        said = " ".join(str(x) for x in (err.get("status"), err.get("message")) if x)
    except Exception:  # noqa: BLE001
        said = raw.decode("utf-8", "replace")
    return quoted(said, SERVER_SHOWN) if said.strip() else "(no reason given)"


class ApiAnswered(Exception):
    """Google answered an HTTP error status: nothing started, nothing billed."""

    def __init__(self, status: int, said: str) -> None:
        super().__init__(f"Gemini answered HTTP {status}: {said}")
        self.status = status


class AnswerTooLarge(ValueError):
    """Google's answer is over the cap the caller set; nothing more is read."""


def _read_capped(resp: Any, cap: int) -> bytes:
    chunks, got = [], 0
    while True:
        chunk = resp.read(1 << 16)
        if not chunk:
            break
        chunks.append(chunk)
        got += len(chunk)
        if got > cap:
            raise AnswerTooLarge(f"the answer is over {cap >> 10} KiB")
    return b"".join(chunks)


def call(method: str, path: str, key: str, body: Optional[dict] = None, *, sent_unknown: bool,
         max_bytes: int = ANSWER_READ_MAX, timeout: Optional[float] = None) -> dict:
    """One request to the API origin: the key in ``x-goog-api-key`` only, no
    redirect followed, at most *max_bytes* of answer read (a picture rides
    its answer: gemini-image reads 64 MiB, G1 review H1). :class:`ApiAnswered`
    on an HTTP error status; a Refusal when it never left (no route); with
    *sent_unknown* a lost answer (a timeout, a dropped connection, an answer
    that is no JSON object or over the cap) is :class:`SentUnknown` — a paid
    request may have been made; without it, an answer over the cap is
    :class:`AnswerTooLarge`. *timeout* is the seconds the answer is waited
    for, :data:`REQUEST_TIMEOUT` unless the caller says (gemini-music's full
    track takes longer than a render's start)."""
    base = api_base()
    url = base + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=_headers(key))
    host = urllib.parse.urlsplit(base).hostname or "Gemini"

    def lost(why: str) -> Refusal:
        return SentUnknown(why) if sent_unknown else Refusal(why)

    try:
        with _opener(url).open(req, timeout=timeout or REQUEST_TIMEOUT) as resp:
            raw = _read_capped(resp, max_bytes)
    except AnswerTooLarge as e:
        if sent_unknown:
            raise SentUnknown(f"{host}: {clean(e, 160)} — not read") from None
        raise
    except urllib.error.HTTPError as e:
        if e.code in REDIRECTS:
            raise Refusal(f"{host} redirected the request ({e.code}) — refused: the key follows no redirect") from None
        raise ApiAnswered(e.code, _server_words(e)) from None
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
            raise Refusal(f"cannot reach {host}: {clean(reason, 160)} — nothing was sent") from None
        raise lost(f"no answer from {host}: {clean(reason, 160)}") from None
    except ValueError as e:
        raise lost(f"{host}: {clean(e, 160)}") from None
    except (TimeoutError, ConnectionError, http.client.HTTPException, OSError) as e:
        raise lost(f"no answer from {host}: {clean(e, 160)}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise lost(f"{host} answered something that is not JSON") from None
    if not isinstance(payload, dict):
        raise lost(f"{host} answered something that is not an object")
    return payload


# --------------------------------------------------------------------------- #
#  the checks — every one before any request
# --------------------------------------------------------------------------- #

def model_spec(model: Any) -> Veo:
    spec = MODELS.get(str(model or ""))
    if spec is None:
        raise Refusal(f"model is one of {', '.join(MODELS)}, got {clean(model, 60)!r}")
    return spec


def film_limits(model: str) -> Any:
    """What the film task needs to know of a Veo model (``film_engines``):
    its lengths, a cut list of 4 to 8 s (half the longest render up to it),
    its reference images (the last frame of the scene before rides as the
    first frame, apart from them), the list price per second."""
    from xlii.instrument_scripts.film_engines import FilmLimits, cut_range

    spec = model_spec(model)
    lo, hi = cut_range(spec.durations)
    return FilmLimits(engine=ENGINE, model=model, durations=spec.durations, cut_min=lo, cut_max=hi,
                      scene_refs=spec.max_refs, usd_per_second=spec.usd_per_second)


def _choice(params: dict[str, Any], key: str, default: str) -> str:
    return str(params.get(key) or default).strip()


def check_duration(raw: Any, model: str) -> int:
    spec = model_spec(model)
    text = str(raw if raw not in (None, "") else DEFAULT_DURATION).strip()
    legal = ", ".join(str(d) for d in spec.durations)
    if not re.fullmatch(r"[0-9]{1,3}(\.0+)?", text):
        raise Refusal(f"duration is whole seconds — {legal} on {model} — got {clean(text, 20)!r}")
    n = int(text.split(".")[0])
    if n not in spec.durations:
        raise Refusal(f"duration on {model} is {legal} seconds, got {n}")
    return n


def _pictures(params: dict[str, Any]) -> tuple[list[str], str, str]:
    return (gv.ref_names(params.get("refs")), str(params.get("image") or "").strip(),
            str(params.get("last_frame") or "").strip())


def check_start_params(params: dict[str, Any]) -> str:
    """The pure half of ``start``'s checks (no file read): '' or the reason."""
    try:
        if "folder" in params:
            why = gv.folder_shape_problem(params.get("folder"))
            if why:
                raise Refusal(why)
        model = _choice(params, "model", DEFAULT_MODEL)
        spec = model_spec(model)
        check_duration(params.get("duration"), model)
        prompt = str(params.get("prompt") or "")
        if not prompt.strip():
            raise Refusal("prompt is the scene to render; it is empty")
        if len(prompt) > PROMPT_MAX:
            raise Refusal(f"prompt is at most {PROMPT_MAX} characters, got {len(prompt)}")
        refs, image, last = _pictures(params)
        if len(refs) > spec.max_refs:
            raise Refusal(f"refs: {len(refs)} pictures; {model} takes "
                          + (f"at most {spec.max_refs}" if spec.max_refs else "no reference pictures")
                          + " (the first frame goes in image=)")
        if last and not spec.last_frame:
            raise Refusal(f"last_frame: {model} takes no last frame (Veo 3.1 does)")
        if last and not image:
            raise Refusal("last_frame needs image= too: Veo interpolates from the first frame to the last")
        names = refs + [n for n in (image, last) if n]
        if len(set(names)) != len(names):
            raise Refusal("refs: a picture is named twice")
        for n in names:
            if not n.lower().endswith(PICTURE_SUFFIXES):
                raise Refusal(f"{clean(n, 80)} is not a picture ({', '.join(PICTURE_SUFFIXES)})")
        aspect = _choice(params, "aspect", DEFAULT_ASPECT)
        if aspect not in spec.aspects:
            raise Refusal(f"aspect on {model} is {' or '.join(spec.aspects)}, got {clean(aspect, 20)!r}")
        res = _choice(params, "resolution", DEFAULT_RESOLUTION)
        if res not in spec.resolutions:
            raise Refusal(f"resolution on {model} is {' or '.join(spec.resolutions)}, got {clean(res, 20)!r}")
    except Refusal as e:
        return str(e)
    return ""


def load_picture(folder: Path, name: str, what: str) -> tuple[bytes, str]:
    """One picture inside the folder by its real path, read ONCE (no symlink,
    no hard link, size-capped) and drawn again as a PNG
    (``media_client.load_reference_png``): the bytes to send and its path
    relative to the real folder."""
    from xlii.media_client import load_reference_png

    real = os.path.realpath(gv.inside(folder, name, what=what))
    try:
        png = load_reference_png(real)
    except ValueError as e:
        raise Refusal(f"{what}: {clean(e, 200)}") from None
    return png, os.path.relpath(real, os.path.realpath(folder))


def _picture(png: bytes) -> dict[str, str]:
    return {"bytesBase64Encoded": base64.b64encode(png).decode("ascii"), "mimeType": "image/png"}


def start_body(prompt: str, seconds: int, aspect: str, resolution: str, *, image: Optional[bytes] = None,
               last: Optional[bytes] = None, refs: tuple[bytes, ...] = ()) -> dict[str, Any]:
    """``predictLongRunning``'s body: one instance, one sample."""
    instance: dict[str, Any] = {"prompt": prompt}
    if image is not None:
        instance["image"] = _picture(image)
    if last is not None:
        instance["lastFrame"] = _picture(last)
    if refs:
        instance["referenceImages"] = [{"image": _picture(p), "referenceType": "asset"} for p in refs]
    parameters: dict[str, Any] = {"aspectRatio": aspect, "durationSeconds": seconds, "sampleCount": 1}
    if resolution != DEFAULT_RESOLUTION:
        parameters["resolution"] = resolution
    return {"instances": [instance], "parameters": parameters}


def usd(model: str, seconds: int) -> float:
    return round(model_spec(model).usd_per_second * int(seconds), 4)


def price_line(model: str, seconds: int) -> str:
    return f"≈ ${usd(model, seconds):.2f} for {seconds} s (Google list price, read {PRICE_READ} — verify)"


# --------------------------------------------------------------------------- #
#  start
# --------------------------------------------------------------------------- #

def v_start(a: Any) -> str:
    folder = gv.production_folder(a.folder, a.desk)
    params = {"prompt": a.prompt, "refs": a.refs, "image": a.image, "last_frame": a.last_frame,
              "duration": a.duration, "model": a.model, "aspect": a.aspect, "resolution": a.resolution}
    why = check_start_params(params)
    if why:
        raise Refusal(why)
    model = _choice(params, "model", DEFAULT_MODEL)
    aspect, res = _choice(params, "aspect", DEFAULT_ASPECT), _choice(params, "resolution", DEFAULT_RESOLUTION)
    seconds = check_duration(a.duration, model)
    ref_names, image_name, last_name = _pictures(params)
    refs = [load_picture(folder, n, "ref") for n in ref_names]
    image = load_picture(folder, image_name, "image") if image_name else None
    last = load_picture(folder, last_name, "last_frame") if last_name else None
    renders = gv.renders_dir(folder, make=True)
    gv.probe_writable(renders)
    assert_live("video render")
    key = api_key()
    prompt_sha = hashlib.sha256(a.prompt.encode("utf-8")).hexdigest()
    shown = {"refs": [r[1] for r in refs], "image": image[1] if image else "", "last_frame": last[1] if last else ""}
    body = start_body(a.prompt, seconds, aspect, res, image=image[0] if image else None,
                      last=last[0] if last else None, refs=tuple(r[0] for r in refs))
    intent = gv.write_intent(renders, {"prompt_sha256": prompt_sha, "duration": seconds, **shown, "model": model,
                                       "engine": ENGINE, "by": clean(a.by, 40), "started_at": _now(),
                                       "status": "sending"})
    path = START_PATH.format(model=urllib.parse.quote(model, safe=".-_"))
    try:
        answer = call("POST", path, key, body, sent_unknown=True)
    except ApiAnswered as e:
        gv._drop(intent)                    # Google refused it: nothing started
        raise Refusal(f"start failed: {clean(e, SERVER_SHOWN + 40)}") from None
    except SentUnknown as e:
        raise SentUnknown(f"start failed, {MAY_HAVE_BEEN_SENT} (the intent is kept in renders/): {e}") from None
    except Refusal:
        gv._drop(intent)                    # it never left
        raise
    name = str(answer.get("name") or "")
    m = OPERATION.fullmatch(name)
    if not m:
        # Google took the request and named no operation this card can poll: it may be paid
        raise SentUnknown(f"start answered no operation name ({quoted(name, 80)}), {MAY_HAVE_BEEN_SENT} "
                          "(the intent is kept in renders/)")
    request_id = m.group(1)
    try:
        aside = gv.set_aside(renders / f"{request_id}.json")
        gv.write_record(folder, {
            "request_id": request_id, "operation": name, "engine": ENGINE, "model": model, "duration": seconds,
            "aspect": aspect, "resolution": res, "prompt_sha256": prompt_sha, **shown,
            "started_at": _now(), "by": clean(a.by, 40), "status": "running",
        })
        gv._drop(intent)
    except Exception as e:  # noqa: BLE001 — never lose a paid render
        why = str(e) if isinstance(e, Refusal) else f"{type(e).__name__}: {e}"
        line = f"started {request_id} but not recorded: {clean(why, 200)} (operation {name})"
        _job_note(line)
        return line
    kept = f"; the earlier record under that id kept as {aside.name}" if aside else ""
    lead = f", first frame {shown['image']}" if image else ""
    lead += f", last frame {shown['last_frame']}" if last else ""
    return (f"started {request_id} — {seconds} s, {len(refs)} ref(s){lead}, {model}, {price_line(model, seconds)}; "
            f"record {RENDERS}/{request_id}.json{kept}; poll with status request={request_id}")


# --------------------------------------------------------------------------- #
#  status
# --------------------------------------------------------------------------- #

@dataclass
class OpState:
    state: str                      # running | done | failed
    reason: str = ""
    said: str = ""
    url: str = ""
    data: Optional[bytes] = None


def _get(d: Any, *names: str) -> Any:
    if not isinstance(d, dict):
        return None
    for n in names:
        if n in d:
            return d[n]
    return None


def read_operation(payload: dict[str, Any]) -> OpState:
    """A long-running operation as a state xlii names. Not done is running;
    done with an error is that error's reason; done with a sample is the
    clip's URL (or its bytes, inline); done with none is moderation when
    Google says it filtered the clip, else no_video."""
    if payload.get("done") is not True:
        return OpState("running")
    err = payload.get("error")
    if isinstance(err, dict):
        code = err.get("code")
        reason = _RPC.get(code, "unknown") if isinstance(code, int) and not isinstance(code, bool) else "unknown"
        return OpState("failed", reason, str(err.get("message") or ""))
    resp = payload.get("response") if isinstance(payload.get("response"), dict) else {}
    gvr = _get(resp, "generateVideoResponse", "generate_video_response")
    gvr = gvr if isinstance(gvr, dict) else resp
    samples = _get(gvr, "generatedSamples", "generated_samples", "videos")
    first = samples[0] if isinstance(samples, list) and samples and isinstance(samples[0], dict) else None
    if first is None:
        reasons = _get(gvr, "raiMediaFilteredReasons", "rai_media_filtered_reasons")
        count = _get(gvr, "raiMediaFilteredCount", "rai_media_filtered_count")
        if reasons or (isinstance(count, int) and count > 0):
            said = "; ".join(str(r) for r in reasons) if isinstance(reasons, list) else str(reasons or "")
            return OpState("failed", "moderation", said)
        return OpState("failed", "no_video")
    video = first.get("video") if isinstance(first.get("video"), dict) else first
    b64 = _get(video, "bytesBase64Encoded", "videoBytes", "video_bytes")
    if isinstance(b64, str) and b64:
        if len(b64) > min(VIDEO_MAX_BYTES // 3 + 1, STATUS_READ_MAX // 4 + 1) * 4:
            return OpState("failed", "too_large")
        try:
            return OpState("done", data=base64.b64decode(b64, validate=True))
        except ValueError:
            return OpState("failed", "no_video", "the inline clip is not base64")
    url = _get(video, "uri", "url")
    if isinstance(url, str) and url:
        return OpState("done", url=url)
    return OpState("failed", "no_video")


class ClipTooLarge(RuntimeError):
    """The clip is over the byte cap; nothing more is read."""


def public_ip(host: str, port: int) -> str:
    """The address to connect to when every address *host* resolves to is
    globally routable (``ipaddress.is_global``: no loopback, private,
    link-local, CGNAT 100.64/10, reserved or multicast — G1 review L5); ''
    otherwise. The caller connects to THIS address (:func:`_fetch_pinned`),
    so a second lookup cannot swap in a private one."""
    import ipaddress

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return ""
    first = ""
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            return ""
        if not ip.is_global or ip.is_multicast:
            return ""
        first = first or str(ip)
    return first


def clip_url_refusal(url: str) -> str:
    """'' when the clip may be fetched from *url*: the API's own origin, or
    https to a host whose every address is public."""
    if _origin(url) == _origin(api_base()):
        return ""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        return "the clip's URL is not https"
    if u.username or u.password:
        return "the clip's URL carries a login"
    if not public_ip(u.hostname, u.port or 443):
        return "the clip's URL is not a public host"
    return ""


class _PinnedHTTPS(http.client.HTTPSConnection):
    """https to *ip*, the address the check passed, with the name kept for SNI,
    the certificate and ``Host`` — no second lookup (G1 review L5)."""

    def __init__(self, host: str, ip: str, port: int, timeout: float) -> None:
        import ssl

        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _fetch_pinned(url: str, ip: str, fh: Any, budget: int) -> tuple[int, str, int]:
    """One GET of a clip link off the API origin, connected to the checked
    *ip*, never with the key: ``(status, location, bytes written)``; over
    *budget* bytes is :class:`ClipTooLarge`."""
    u = urllib.parse.urlsplit(url)
    conn = _PinnedHTTPS(u.hostname or "", ip, u.port or 443, DOWNLOAD_TIMEOUT)
    try:
        conn.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""),
                     headers={"User-Agent": _headers("")["User-Agent"]})
        resp = conn.getresponse()
        if resp.status in REDIRECTS or resp.status >= 400:
            return resp.status, str(resp.getheader("Location") or ""), 0
        n = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                return resp.status, "", n
            n += len(chunk)
            if n > budget:
                raise ClipTooLarge(f"the clip is over {budget >> 20} MiB")
            fh.write(chunk)
    finally:
        conn.close()


def fetch_clip(url: str, key: str, fh: Any, *, max_bytes: int = VIDEO_MAX_BYTES) -> int:
    """Stream the clip into *fh*; the bytes written. The key rides only a
    request to the API's own origin (Google's ``files/…:download`` link), and
    only until a hop has left it (G1 review L4: a link that leaves and comes
    back never gets the key again); a redirect is followed by these same
    rules, each hop checked again; a hop off the origin is https to a public
    host, connected to the address the check passed. At most *max_bytes*
    (:class:`ClipTooLarge`)."""
    left = False
    for _hop in range(5):
        why = clip_url_refusal(url)
        if why:
            raise RuntimeError(why)
        same = _origin(url) == _origin(api_base())
        if not same:
            left = True
            u = urllib.parse.urlsplit(url)
            ip = public_ip(u.hostname or "", u.port or 443)
            if not ip:
                raise RuntimeError("the clip's URL is not a public host")
            status, location, n = _fetch_pinned(url, ip, fh, max_bytes)
            if status in REDIRECTS:
                if not location:
                    raise RuntimeError(f"the clip redirected ({status}) to nowhere")
                url = urllib.parse.urljoin(url, location)
                continue
            if status >= 400:
                raise RuntimeError(f"clip download failed (HTTP {status})")
            return n
        headers = _headers(key) if not left else {"User-Agent": _headers("")["User-Agent"]}
        headers.pop("Content-Type", None)
        req = urllib.request.Request(url, method="GET", headers=headers)
        try:
            with _opener(url).open(req, timeout=DOWNLOAD_TIMEOUT) as resp:
                n = 0
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        return n
                    n += len(chunk)
                    if n > max_bytes:
                        raise ClipTooLarge(f"the clip is over {max_bytes >> 20} MiB")
                    fh.write(chunk)
        except urllib.error.HTTPError as e:
            if e.code in REDIRECTS:
                nxt = str(e.headers.get("Location") or "")
                if not nxt:
                    raise RuntimeError(f"the clip redirected ({e.code}) to nowhere") from None
                url = urllib.parse.urljoin(url, nxt)
                continue
            raise RuntimeError(f"clip download failed (HTTP {e.code})") from None
    raise RuntimeError("the clip's URL redirected too many times")


def v_status(a: Any) -> str:
    folder = gv.production_folder(a.folder, a.desk)
    request_id = str(a.request or "")
    if not REQUEST_ID.fullmatch(request_id):
        raise Refusal("request is the id start answered (letters, digits, - _ .)")
    record = gv.read_record(folder, request_id)
    clip_rel = f"{RENDERS}/{request_id}.mp4"
    clip = gv.renders_dir(folder) / f"{request_id}.mp4"
    seconds = record.get("clip_seconds", record.get("duration"))
    if record.get("status") == "done" and record.get("clip") == clip_rel and clip.is_file():
        return f"done {clip_rel} ({seconds} s)"
    if record.get("status") == "failed" and record.get("reason") in STICKY_REASONS:
        return f"failed {record['reason']} — {request_id} (recorded {record.get('polled_at', '')}; start the scene again)"
    operation = str(record.get("operation") or "")
    m = OPERATION.fullmatch(operation)
    if not m or m.group(1) != request_id:
        raise Refusal(f"the record {request_id}.json names no Veo operation — it is not this card's render")
    assert_live("video status")
    key = api_key()

    def failed(reason: str, said: str = "", *, sticky: bool = True) -> str:
        if sticky:
            record.update(status="failed", reason=reason, polled_at=_now())
        else:
            record.update(polled_at=_now(), last_problem=reason)
        gv.write_record(folder, record)
        return f"failed {reason} — {request_id}" + (f"; Google said {quoted(said, SERVER_SHOWN)}" if said else "")

    try:
        st = read_operation(call("GET", OPERATION_PATH.format(name=operation), key, sent_unknown=False,
                                 max_bytes=STATUS_READ_MAX))
    except AnswerTooLarge:
        # the clip came inline and is bigger than this card keeps: final, never a 2 h loop (G1 review H1)
        return failed("too_large", f"Google's answer is over {STATUS_READ_MAX >> 20} MiB (an inline clip) — not read")
    except ApiAnswered as e:
        if e.status == 404:
            # another key's operation, or one Google no longer has — not final: the key may come back
            return failed("unknown_request", str(e), sticky=False)
        raise Refusal(f"status unavailable (HTTP {e.status}): {clean(e, SERVER_SHOWN + 40)}") from None
    except Refusal as e:
        raise Refusal(f"status unavailable: {clean(e, SERVER_SHOWN)}") from None

    if st.state == "failed":
        return failed(st.reason, st.said)
    if st.state != "done":
        record.update(status="running", polled_at=_now())
        gv.write_record(folder, record)
        return f"running — {request_id}"

    renders = gv.renders_dir(folder)
    fd, tmp_name = tempfile.mkstemp(dir=str(renders), prefix=f".{request_id}.", suffix=".part")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            if st.data is not None:
                fh.write(st.data)
            else:
                try:
                    fetch_clip(st.url, key, fh)
                except ClipTooLarge:
                    return failed("too_large")
                except Exception as e:  # noqa: BLE001 — a local or network fault: try again later
                    raise Refusal(f"status unavailable: the clip did not download ({clean(e, 160)}); "
                                  "nothing recorded — poll again") from None
            fh.flush()
            os.fsync(fh.fileno())
        if not gv._is_mp4(tmp):
            return failed("not_mp4")
        digest, size = gv._sha256(tmp), tmp.stat().st_size
        gv.renders_dir(folder)                                   # still a plain folder before the write
        if not gv._publish(tmp, clip):
            if not (clip.is_file() and not clip.is_symlink() and gv._is_mp4(clip) and gv._sha256(clip) == digest):
                return failed("existing_file_differs", sticky=False)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    record.update(status="done", clip=clip_rel, bytes=size, sha256=digest, saved_at=_now(), clip_seconds=seconds)
    record.pop("last_problem", None)
    gv.write_record(folder, record)
    return f"done {clip_rel} ({seconds} s)"


# --------------------------------------------------------------------------- #
#  the door's hooks — read from a proposed line, nothing sent
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's check of a proposed or played step ('' when it passes)."""
    if action_id == "start":
        return check_start_params(params)
    if "folder" in params:
        why = gv.folder_shape_problem(params.get("folder"))
        if why:
            return why
    if action_id == "status" and not REQUEST_ID.fullmatch(str(params.get("request") or "")):
        return "request is the id start answered (letters, digits, - _ .)"
    if action_id == "last-frame":
        try:
            gv.check_at(params.get("at"))
        except Refusal as e:
            return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed ``/play gemini-video start …``
    line: the price, the length, the model, the pictures and the scene — read
    from the line itself, never the seat's words."""
    if action_id != "start":
        return ""
    why = check_start_params(params)
    if why:
        return f"preview refused: {why}"
    model = _choice(params, "model", DEFAULT_MODEL)
    seconds = check_duration(params.get("duration"), model)
    refs, image, last = _pictures(params)
    folder = str(params.get("folder") or "")
    shown_refs = ", ".join(gv._ref_shown(folder, n) for n in refs) if refs else "none"
    lead = f" · first frame: {gv._ref_shown(folder, image)}" if image else ""
    lead += f" · last frame: {gv._ref_shown(folder, last)}" if last else ""
    prompt = " ".join(str(params.get("prompt") or "").split())
    more = len(prompt) - SHOWN_PROMPT
    shown = quoted(prompt[:SHOWN_PROMPT], SHOWN_PROMPT + 1) + (f" …{more} more" if more > 0 else "")
    sound = "with sound" if model_spec(model).audio else "no sound"
    return (f"render {price_line(model, seconds)} · {seconds} s · {model} ({sound}) · "
            f"{_choice(params, 'aspect', DEFAULT_ASPECT)} {_choice(params, 'resolution', DEFAULT_RESOLUTION)}{lead} · "
            f"refs ({len(refs)}): {shown_refs} · scene: {shown} · into {clean(folder, 120)}/{RENDERS}/")


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """What one ``start`` line spends, in US dollars, from its own params
    (``instrument_run.proposal_price``; a spend grant reserves it): the
    model's per-second list price times the length. None for any other line."""
    if action_id != "start" or check_start_params(params):
        return None
    model = _choice(params, "model", DEFAULT_MODEL)
    return usd(model, check_duration(params.get("duration"), model))


def replay_note(action_id: str, params: dict[str, Any], desk: str, since: float) -> str:
    """The records and intents in the folder from around a start a runner
    recorded no result for (grok-video's, the same files)."""
    return gv.replay_note(action_id, params, desk, since)


def task_output(action_id: str, answer: str) -> Optional[str]:
    """``start`` keeps the request id, ``last-frame`` the picture's path in the
    folder — grok-video's answers, the same words."""
    return gv.task_output(action_id, answer)


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.gemini_video", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("start")
    s.add_argument("folder")
    s.add_argument("--desk", required=True)
    s.add_argument("--prompt", required=True)
    s.add_argument("--refs", default="")
    s.add_argument("--image", default="")
    s.add_argument("--last-frame", dest="last_frame", default="")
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
    s.set_defaults(verb_fn=gv.v_last_frame)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    """Run one verb; everything it prints is scrubbed of the key first."""
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    out, err = io.StringIO(), io.StringIO()
    _SECRETS.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(build_parser(), argv)
    sys.stdout.write(scrub(out.getvalue()))
    sys.stderr.write(scrub(err.getvalue()))
    return code


__all__ = ["FAIL_REASONS", "MODELS", "STATES", "build_parser", "check_params", "film_limits", "main",
           "preview_line", "price_usd", "read_operation", "start_body"]

if __name__ == "__main__":
    sys.exit(main())
