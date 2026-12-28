"""xAI Imagine image generation — thin client over the OpenAI-compatible API.

Never returns base64 to callers outside this module; artifacts.py decodes and
writes bytes locally.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from typing import Any, Optional, Sequence

import httpx
from openai import OpenAI

DEFAULT_IMAGE_MODEL = "grok-imagine-image"
DEFAULT_ASPECT_RATIO = "16:9"
DEFAULT_RESOLUTION = "1k"

# Image generation legitimately takes tens of seconds, but the OpenAI SDK's
# default 600s timeout + 2 retries turns a slow/stalled endpoint into a ~30min
# silent hang in the REPL. Bound it so a stuck request surfaces as an error the
# handler can report instead of looking dead. Override via XLII_IMAGE_TIMEOUT.
_DEFAULT_IMAGE_TIMEOUT_S = 120.0
# A paid request is sent once (spend grants review, 2026-10-18): a retry
# after a timeout can render — and charge — the same picture again while a
# grant's cap counts it once, and the owner's y/N approved one call. No SDK
# retry on any paid call; edit_image and the video start ride httpx, which
# retries nothing by default.
_DEFAULT_IMAGE_RETRIES = 0


def _image_timeout() -> float:
    raw = os.environ.get("XLII_IMAGE_TIMEOUT", "").strip()
    try:
        val = float(raw)
        return val if val > 0 else _DEFAULT_IMAGE_TIMEOUT_S
    except ValueError:
        return _DEFAULT_IMAGE_TIMEOUT_S


# A loopback base the test suite sets for every process it starts (conftest),
# so a call no test faked lands on a dead local port, never on x.ai. Honoured
# only for a loopback host: the bearer key never follows it anywhere else.
BASE_OVERRIDE_VAR = "XLII_XAI_BASE"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _base_override() -> str:
    raw = os.environ.get(BASE_OVERRIDE_VAR, "").strip()
    if not raw:
        return ""
    from urllib.parse import urlsplit

    try:
        u = urlsplit(raw)
        host = u.hostname
    except ValueError:
        return ""
    return raw.rstrip("/") if u.scheme in ("http", "https") and host in _LOOPBACK_HOSTS else ""


def _api_base() -> str:
    """Region-aware base URL (cfg.region / XAI_REGION). Callers pass api_key but
    not cfg, so resolve here — media calls are seconds-long, a config read is
    noise. Falls back to the global edge if config is unreadable. A loopback
    ``XLII_XAI_BASE`` wins (the test suite's dead port)."""
    override = _base_override()
    if override:
        return override
    try:
        from xlii.config import GlobalConfig

        return GlobalConfig.load().api_base_url()
    except Exception:
        return "https://api.x.ai/v1"

# Flat per-image ballparks for operator guidance — always label "(approx)".
_MEDIA_PRICING_USD: dict[str, float] = {
    "grok-imagine-image": 0.05,
    "grok-imagine-image-quality": 0.10,
    "grok-2-image": 0.05,
}

# Video is priced per second of output. xAI's list prices, read off
# https://docs.x.ai/developers/models on 2026-10-15 (the model pages say the
# same: "Output: $0.080 per second" for 1.5). Inputs (reference images) and
# resolution are not priced there, so every figure stays labelled approx.
VIDEO_PRICE_SOURCE = "https://docs.x.ai/developers/models"
VIDEO_PRICE_CHECKED = "2026-10-15"
_VIDEO_USD_PER_SECOND: dict[str, float] = {
    "grok-imagine-video": 0.050,
    "grok-imagine-video-1.5": 0.080,
    "grok-imagine-video-1.5-lite": 0.020,
}
# What a request without `duration` renders (the reference-to-video page's
# default; the generation page says 8 — the estimate takes the longer).
DEFAULT_VIDEO_SECONDS = 10


@dataclass
class GeneratedImage:
    data: bytes
    mime_type: str
    model: str
    revised_prompt: str = ""


def _ext_for_mime(mime: str) -> str:
    m = (mime or "").lower().split(";")[0].strip()
    return {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/webp": "webp",
    }.get(m, "png")


def estimate_image_cost(model: str, n: int = 1) -> str:
    """Human-readable approximate cost line for one or more images."""
    unit = _MEDIA_PRICING_USD.get(model, 0.05)
    total = unit * max(1, n)
    return f"~${total:.2f} (approx)"


def image_usd(model: str, n: int = 1) -> Optional[float]:
    """The list-price dollars of *n* output images on *model*, as a number —
    what a seat's spend grant reserves for one image call. None for a model
    the table does not price: a grant never guesses (review 2026-10-18 M3)."""
    unit = _MEDIA_PRICING_USD.get(model)
    if unit is None:
        return None
    return round(unit * max(1, n), 4)


def edit_cost_line(model: str, n: int = 1) -> str:
    """The edit's estimate: the outputs at list price, and plainly that the
    reference pictures sent with it are not priced here."""
    usd = image_usd(model, n)
    if usd is None:
        return f"price unknown for {model} (approx)"
    return f"~${usd:.2f} for the output(s) (approx; reference inputs not priced)"


def _pre(exc: BaseException) -> BaseException:
    """Mark *exc* as raised before any request left this process."""
    exc.not_sent = True  # type: ignore[attr-defined]
    return exc


def not_sent(exc: BaseException) -> bool:
    """Whether *exc* proves the paid request never cost anything: a check
    before sending (:func:`_pre`), or an HTTP error status the provider
    answered with. A timeout, a lost connection, an odd answer or anything
    unknown is not proof — the provider may have charged."""
    if getattr(exc, "not_sent", False):
        return True
    if isinstance(exc, MediaHTTPError):
        return True
    try:
        import openai

        if isinstance(exc, openai.APIStatusError):
            return True
    except Exception:  # noqa: BLE001 — no SDK: nothing more is proof
        pass
    return False


def video_usd(model: str, seconds: Optional[int] = None) -> Optional[float]:
    """The list price of one render of *seconds* (None: the API's default
    length), or None when xAI lists no rate for *model*."""
    rate = _VIDEO_USD_PER_SECOND.get(model)
    if rate is None:
        return None
    return rate * (seconds or DEFAULT_VIDEO_SECONDS)


def estimate_video_cost(model: str = "grok-imagine-video", seconds: Optional[int] = None) -> str:
    """Human-readable approximate cost line for one video kickoff (M4)."""
    total = video_usd(model, seconds)
    secs = seconds or DEFAULT_VIDEO_SECONDS
    if total is None:
        return f"price unknown for {model} (approx)"
    return f"~${total:.2f} for {secs} s (approx)"


def generate_image(
    prompt: str,
    *,
    api_key: str,
    model: str = DEFAULT_IMAGE_MODEL,
    aspect_ratio: str = DEFAULT_ASPECT_RATIO,
    resolution: str = DEFAULT_RESOLUTION,
    n: int = 1,
) -> list[GeneratedImage]:
    """Call POST /v1/images/generations with b64_json; return decoded bytes."""
    if not prompt.strip():
        raise _pre(ValueError("prompt is required"))
    client = OpenAI(
        api_key=api_key,
        base_url=_api_base(),
        timeout=_image_timeout(),
        max_retries=_DEFAULT_IMAGE_RETRIES,
    )
    # aspect_ratio + resolution are xAI Imagine extensions, not OpenAI SDK
    # kwargs — passing them directly raises "unexpected keyword argument". The
    # SDK forwards extra_body into the request JSON, which is how xAI receives
    # them. model/prompt/n/response_format are real SDK params.
    from xlii.power import assert_live

    try:
        assert_live(what="image generation")
    except Exception as e:
        raise _pre(e)
    resp = client.images.generate(
        model=model,
        prompt=prompt.strip(),
        n=max(1, min(10, n)),
        response_format="b64_json",
        extra_body={"aspect_ratio": aspect_ratio, "resolution": resolution},
    )
    return _decode_image_data(resp.data, model=model)


def _fetch_bytes(url: str) -> bytes:
    from xlii.power import assert_live

    assert_live(what="image URL fetch")
    with httpx.Client(timeout=_image_timeout()) as http:
        r = http.get(url)
    if r.status_code >= 400 or not r.content:
        raise RuntimeError(f"image URL fetch failed ({r.status_code})")
    return r.content


def _get(item: Any, key: str) -> Any:
    """Read *key* off an SDK model OR a plain dict (faked responses)."""
    return getattr(item, key, None) or (item.get(key) if isinstance(item, dict) else None)


def _decode_image_data(data: Any, *, model: str) -> list[GeneratedImage]:
    """Decode an images API ``data`` array (SDK objects or dicts) to bytes.
    Shared by generate + edit so both handle the same b64/mime/revised shape."""
    out: list[GeneratedImage] = []
    for item in data or []:
        b64 = _get(item, "b64_json")
        raw = b""
        mime = str(_get(item, "mime_type") or "")
        if b64:
            raw = base64.b64decode(b64)
        else:
            url = str(_get(item, "url") or "")
            if url.startswith("http://") or url.startswith("https://"):
                raw = _fetch_bytes(url)
        if not raw:
            raise RuntimeError("image API returned no b64_json payload")
        out.append(
            GeneratedImage(
                data=raw,
                mime_type=mime or "image/png",
                model=model,
                revised_prompt=str(_get(item, "revised_prompt") or ""),
            )
        )
    if not out:
        raise RuntimeError("image API returned empty data array")
    return out


# Reference-image edits (media-artifacts M5). xAI's /v1/images/edits accepts up
# to a few reference images; the SDK's images.edit takes `image=` as one file or
# a list. Kept SEPARATE from generate_image so the paid-tool schema and the
# no-references common case stay simple.
MAX_REFERENCE_IMAGES = 3


def _mime_for_path(path: Any) -> str:
    ext = str(getattr(path, "suffix", "") or "").lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }.get(ext, "image/png")


def _image_url_part(path: Any) -> dict[str, str]:
    """xAI edits want a JSON ``{url, type}`` — data URI, not multipart."""
    from pathlib import Path as _Path

    p = _Path(path)
    raw = p.read_bytes()
    uri = f"data:{_mime_for_path(p)};base64,{base64.b64encode(raw).decode('ascii')}"
    return {"url": uri, "type": "image_url"}


def _err_from_payload(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err.get("type") or "")
    if isinstance(err, str):
        return err
    return str(payload.get("message") or "")


class MediaHTTPError(RuntimeError):
    """The Imagine API answered an HTTP error; ``status`` is its code and the
    message is the server's own text (a stranger's words: escape it)."""

    def __init__(self, message: str, *, status: int, code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _err_code_from_payload(payload: Any) -> str:
    err = payload.get("error") if isinstance(payload, dict) else None
    return str(err.get("code") or "") if isinstance(err, dict) else ""


def _answer_json(r: Any, *, what: str) -> dict[str, Any]:
    payload: Any = None
    try:
        payload = r.json()
    except Exception:
        payload = None
    if r.status_code >= 400:
        msg = _err_from_payload(payload) or (r.text or "")[:240] or f"HTTP {r.status_code}"
        raise MediaHTTPError(msg, status=r.status_code, code=_err_code_from_payload(payload))
    if not isinstance(payload, dict):
        raise RuntimeError(f"{what} returned non-JSON")
    return payload


def _post_json(path: str, body: dict[str, Any], *, api_key: str,
               what: str = "image API request") -> dict[str, Any]:
    """JSON POST against the Imagine API. Avoid the OpenAI SDK here:

    * ``images.edit()`` sends multipart (xAI rejects it)
    * ``client.post(..., cast_to=dict)`` unpacks ``get_args(dict)`` and
      raises ``not enough values to unpack (expected 2, got 0)``
    """
    url = _api_base().rstrip("/") + path
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    from xlii.power import assert_live

    try:
        assert_live(what=what)
    except Exception as e:
        raise _pre(e)
    with httpx.Client(timeout=_image_timeout()) as http:
        r = http.post(url, headers=headers, json=body)
    return _answer_json(r, what="image API" if what == "image API request" else what)


def _get_json(path: str, *, api_key: str, what: str) -> dict[str, Any]:
    """JSON GET against the Imagine API (a video's status), the same walls."""
    url = _api_base().rstrip("/") + path
    from xlii.power import assert_live

    assert_live(what=what)
    with httpx.Client(timeout=_image_timeout()) as http:
        r = http.get(url, headers={"Authorization": f"Bearer {api_key}"})
    return _answer_json(r, what=what)


def edit_image(
    prompt: str,
    reference_paths: "Sequence[Any]",
    *,
    api_key: str,
    model: str = DEFAULT_IMAGE_MODEL,
    n: int = 1,
) -> list[GeneratedImage]:
    """Call POST /v1/images/edits with up to MAX_REFERENCE_IMAGES references.

    xAI requires ``application/json`` (data-URI ``image``). The OpenAI SDK
    ``images.edit()`` sends multipart/form-data and the API rejects it with
    ``Expected request with Content-Type: application/json``.
    """
    from pathlib import Path as _Path
    if not prompt.strip():
        raise _pre(ValueError("prompt is required"))
    refs = [_Path(p) for p in (reference_paths or [])]
    if not refs:
        raise _pre(ValueError("edit_image needs at least one reference image"))
    if len(refs) > MAX_REFERENCE_IMAGES:
        raise _pre(ValueError(
            f"too many reference images ({len(refs)}); max {MAX_REFERENCE_IMAGES}"))
    for r in refs:
        if not r.exists():
            raise _pre(FileNotFoundError(f"reference image not found: {r}"))

    try:
        parts = [_image_url_part(r) for r in refs]
    except OSError as e:
        raise _pre(e)
    body: dict[str, Any] = {
        "model": model,
        "prompt": prompt.strip(),
        "n": max(1, min(4, n)),
        "response_format": "b64_json",
        "image": parts[0] if len(parts) == 1 else parts,
    }
    payload = _post_json("/images/edits", body, api_key=api_key)
    return _decode_image_data(payload.get("data"), model=model)


# --- Video (media-artifacts M4; grok-film G1) — async, command-first ----------
#
# The wire, read off xAI's docs on 2026-10-15:
#   https://docs.x.ai/developers/model-capabilities/video/generation
#   https://docs.x.ai/developers/model-capabilities/video/reference-to-video
# POST /v1/videos/generations {model, prompt, duration, aspect_ratio,
# resolution, reference_images: [{url}, …]} answers {"request_id": …};
# GET /v1/videos/{request_id} answers {"status": "pending" | "done" |
# "failed", "video": {"url", "duration"}, "error": {"code", "message"}}.
# A reference image's url may be a base64 data URI. Each name the wire uses is
# one constant below, so a wrong one is a one-line fix.

DEFAULT_VIDEO_MODEL = "grok-imagine-video"

VIDEO_START_PATH = "/videos/generations"
VIDEO_STATUS_PATH = "/videos/{request_id}"
VIDEO_FIELD_DURATION = "duration"
VIDEO_FIELD_ASPECT = "aspect_ratio"
VIDEO_FIELD_RESOLUTION = "resolution"
VIDEO_FIELD_REFERENCES = "reference_images"

VIDEO_PENDING = "pending"
VIDEO_DONE = "done"
VIDEO_FAILED = "failed"
VIDEO_EXPIRED = "expired"


@dataclass(frozen=True)
class VideoModel:
    """What one video model takes with references (reference-to-video's
    "Limits by Model" table): reference images and the longest clip."""
    max_refs: int
    max_seconds: int


VIDEO_MODELS: dict[str, VideoModel] = {
    "grok-imagine-video-1.5": VideoModel(max_refs=14, max_seconds=15),
    "grok-imagine-video": VideoModel(max_refs=7, max_seconds=10),
}
VIDEO_ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2")
VIDEO_RESOLUTIONS = ("480p", "720p")             # 720p is the most a render with references takes
VIDEO_REF_MAX_BYTES = 10 * 1024 * 1024           # one reference picture as read from disk
VIDEO_REF_MAX_PIXELS = 25_000_000                # the face's cap for any picture read or made
VIDEO_MAX_BYTES = 512 * 1024 * 1024              # a finished clip, downloaded or inline

# A picture by its first bytes, never its name.
_PICTURE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))
_PICTURE_FORMATS = ("PNG", "JPEG", "WEBP")


def picture_mime(head: bytes) -> str:
    """``image/png`` · ``image/jpeg`` · ``image/webp`` from a file's first
    bytes, '' for anything else."""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    for magic, mime in _PICTURE_MAGIC:
        if head.startswith(magic):
            return mime
    return ""


def reencode_png(data: bytes, name: str = "reference") -> bytes:
    """*data* decoded as a PNG, JPEG or WebP picture within
    :data:`VIDEO_REF_MAX_PIXELS` and drawn again as a PNG — what is sent is
    the picture, never the file's other bytes (a header with a secret after
    it does not decode). ValueError names why."""
    import io
    import warnings

    if not picture_mime(data[:16]):
        raise ValueError(f"reference image is not a PNG, JPEG or WebP picture: {name}")
    from PIL import Image

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in _PICTURE_FORMATS:
                    raise ValueError(f"reference image is not a PNG, JPEG or WebP picture: {name}")
                w, h = im.size
                if not w or not h or w * h > VIDEO_REF_MAX_PIXELS:
                    raise ValueError(f"reference image is over {VIDEO_REF_MAX_PIXELS:,} pixels: {name}")
                im.load()
                alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
                out = io.BytesIO()
                im.convert("RGBA" if alpha else "RGB").save(out, "PNG")
    except ValueError:
        raise
    except Exception:  # noqa: BLE001 — Pillow's many ways of saying "not a picture"
        raise ValueError(f"reference image does not decode as a picture: {name}") from None
    return out.getvalue()


def load_reference_png(path: Any) -> bytes:
    """Read one reference ONCE — opened without following a symlink, a
    regular file with no second name (a hard link), at most
    :data:`VIDEO_REF_MAX_BYTES` read from that descriptor — and re-encode it
    (:func:`reencode_png`). A file swapped after this read changes nothing:
    these bytes are what is sent."""
    import errno
    import stat as _stat

    name = os.path.basename(str(path))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError:
        raise ValueError(f"reference image not found: {name}") from None
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise ValueError(f"reference image is a symlink: {name}") from None
        raise ValueError(f"reference image cannot be read: {name}") from None
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode):
            raise ValueError(f"reference image is not a regular file: {name}")
        if st.st_nlink != 1:
            raise ValueError(f"reference image has another name (a hard link): {name}")
        chunks: list[bytes] = []
        got = 0
        while got <= VIDEO_REF_MAX_BYTES:
            chunk = os.read(fd, min(1 << 20, VIDEO_REF_MAX_BYTES + 1 - got))
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
    finally:
        os.close(fd)
    if got > VIDEO_REF_MAX_BYTES:
        raise ValueError(f"reference image over {VIDEO_REF_MAX_BYTES // (1024 * 1024)} MiB: {name}")
    return reencode_png(b"".join(chunks), name)


def check_video_references(refs: "Sequence[Any]", *, model: str) -> list[bytes]:
    """The references as the PNG bytes to send, or ValueError naming why —
    nothing is sent: no more than *model* takes; a path is read once by
    :func:`load_reference_png`, bytes are taken as one already read that
    way (a PNG, within the size cap)."""
    items = list(refs or ())
    limit = VIDEO_MODELS.get(model, VIDEO_MODELS[DEFAULT_VIDEO_MODEL]).max_refs
    if len(items) > limit:
        raise ValueError(f"too many reference images ({len(items)}); {model} takes at most {limit}")
    out: list[bytes] = []
    for item in items:
        if isinstance(item, (bytes, bytearray)):
            if picture_mime(bytes(item[:16])) != "image/png" or len(item) > 4 * VIDEO_REF_MAX_BYTES:
                raise ValueError("a prepared reference is not a PNG within the cap")
            out.append(bytes(item))
        else:
            out.append(load_reference_png(item))
    return out


def _reference_image_part(png: bytes) -> dict[str, str]:
    """One entry of ``reference_images``: ``{"url": <data URI>}`` — always the
    re-encoded PNG, so the mime is never guessed from a name."""
    return {"url": f"data:image/png;base64,{base64.b64encode(png).decode('ascii')}"}


def generate_video_start(prompt: str, *, api_key: str,
                         model: str = DEFAULT_VIDEO_MODEL,
                         duration: Optional[int] = None,
                         references: "Sequence[Any]" = (),
                         aspect_ratio: Optional[str] = None,
                         resolution: Optional[str] = None) -> str:
    """Kick off an async video generation; return the resumable request_id.

    *references* (paths, or PNG bytes from :func:`check_video_references`)
    ride as ``reference_images``; *duration* is whole seconds within what
    *model* takes (the caller keeps its own, narrower range). Every check runs
    before the request."""
    if not prompt.strip():
        raise ValueError("prompt is required")
    pngs = check_video_references(references, model=model)
    body: dict[str, Any] = {"model": model, "prompt": prompt}
    if duration is not None:
        top = VIDEO_MODELS.get(model, VIDEO_MODELS[DEFAULT_VIDEO_MODEL]).max_seconds
        if isinstance(duration, bool) or not isinstance(duration, int) or not 1 <= duration <= top:
            raise ValueError(f"duration is whole seconds from 1 to {top} on {model}, got {duration!r}")
        body[VIDEO_FIELD_DURATION] = duration
    if aspect_ratio:
        body[VIDEO_FIELD_ASPECT] = aspect_ratio
    if resolution:
        body[VIDEO_FIELD_RESOLUTION] = resolution
    if pngs:
        body[VIDEO_FIELD_REFERENCES] = [_reference_image_part(p) for p in pngs]
    resp = _post_json(VIDEO_START_PATH, body, api_key=api_key, what="video generation")
    request_id = str(resp.get("request_id") or resp.get("id") or "")
    if not request_id:
        raise RuntimeError("video start returned no request id")
    return request_id


def fetch_video_status(request_id: str, *, api_key: str) -> dict[str, Any]:
    """One poll of an async video job: the server's payload as it came."""
    from urllib.parse import quote

    return _get_json(VIDEO_STATUS_PATH.format(request_id=quote(request_id, safe="")),
                     api_key=api_key, what="video status")


def generate_video_status(request_id: str, *, api_key: str) -> "tuple[str, Optional[bytes]]":
    """Poll one async video job. Returns (status, video_bytes_when_done); a
    done answer that carries only a URL is downloaded (:func:`fetch_video_bytes`)."""
    st = read_video_status(fetch_video_status(request_id, api_key=api_key))
    if st.state in (VIDEO_FAILED, VIDEO_EXPIRED):
        return (VIDEO_FAILED, None)
    if st.state != VIDEO_DONE:
        return (VIDEO_PENDING, None)
    return (VIDEO_DONE, st.data if st.data is not None else fetch_video_bytes(st.url))


def parse_video_status_json(payload: dict[str, Any]) -> "tuple[str, Optional[bytes]]":
    """Test seam — normalize a status payload to (pending|done|failed, bytes)."""
    raw_status = str(payload.get("status") or "").lower()
    if raw_status in ("failed", "error", "cancelled"):
        return (VIDEO_FAILED, None)
    b64 = None
    data = payload.get("data")
    if isinstance(data, list) and data:
        b64 = data[0].get("b64_json")
    b64 = b64 or payload.get("b64_json")
    if b64:
        return (VIDEO_DONE, base64.b64decode(b64))
    if raw_status in ("done", "succeeded", "completed"):
        # Completed but no inline payload we understand (e.g. url-only) —
        # surface honestly rather than writing an empty file.
        raise RuntimeError(
            "video reported done but carried no b64 payload "
            "(url-only responses are not supported yet — file an issue with the shape)"
        )
    return (VIDEO_PENDING, None)


@dataclass
class VideoStatus:
    """A status payload read: ``state`` is one of pending | done | failed |
    expired — xlii's words, never the server's. The rest is what came with it;
    ``error_message`` is the server's text (a stranger's words)."""
    state: str
    url: str = ""
    data: Optional[bytes] = None
    duration: Optional[float] = None
    progress: Optional[int] = None
    error_code: str = ""
    error_message: str = ""


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    import math

    return f if math.isfinite(f) else None


def _inline_b64(payload: dict[str, Any], video: dict[str, Any]) -> Any:
    data = payload.get("data")
    first = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    return video.get("b64_json") or payload.get("b64_json") or first.get("b64_json")


def read_video_status(payload: dict[str, Any]) -> VideoStatus:
    """Read a status payload (``fetch_video_status``) into xlii's states."""
    raw = str(payload.get("status") or "").strip().lower()
    video = payload.get("video") if isinstance(payload.get("video"), dict) else {}
    err = payload.get("error")
    code = str(err.get("code") or "") if isinstance(err, dict) else ""
    message = _err_from_payload(payload) if err else ""
    if raw == VIDEO_EXPIRED:
        return VideoStatus(VIDEO_EXPIRED, error_code=code, error_message=message)
    if raw in ("failed", "error", "cancelled"):
        return VideoStatus(VIDEO_FAILED, error_code=code or raw, error_message=message)
    duration = _number(video.get("duration"))
    if raw in ("done", "succeeded", "completed"):
        moderated = video.get("respect_moderation", payload.get("respect_moderation"))
        if moderated is False:
            return VideoStatus(VIDEO_FAILED, error_code="moderation", duration=duration)
        url = str(video.get("url") or payload.get("url") or "")
        b64 = _inline_b64(payload, video)
        data = None
        if isinstance(b64, str) and b64:
            if len(b64) > (VIDEO_MAX_BYTES // 3 + 1) * 4:
                return VideoStatus(VIDEO_FAILED, error_code="too_large", duration=duration)
            data = base64.b64decode(b64)
        if not url and data is None:
            return VideoStatus(VIDEO_FAILED, error_code="no_video", duration=duration)
        return VideoStatus(VIDEO_DONE, url=url, data=data, duration=duration)
    progress = _number(payload.get("progress"))
    pct = int(progress) if progress is not None and 0 <= progress <= 100 else None
    return VideoStatus(VIDEO_PENDING, progress=pct)


class ClipTooLarge(RuntimeError):
    """The clip is over the byte cap; nothing more is read."""


def _public_host(host: str, port: int) -> bool:
    """Every address *host* resolves to is a public unicast one (never
    loopback, private, link-local, multicast, reserved or unspecified)."""
    import ipaddress
    import socket

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            return False
        if (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            return False
    return bool(infos)


def _clip_url_refusal(url: str) -> str:
    """'' when the clip may be fetched from *url*: the API's own origin, or
    https to a host whose every address is public."""
    from urllib.parse import urlsplit

    target, base = urlsplit(url), urlsplit(_api_base())
    if (target.scheme, target.netloc) == (base.scheme, base.netloc):
        return ""
    if target.scheme != "https" or not target.hostname:
        return "the clip's URL is not https"
    if not _public_host(target.hostname, target.port or 443):
        return "the clip's URL is not a public host"
    return ""


def fetch_video_to(url: str, fh: Any, *, max_bytes: int = VIDEO_MAX_BYTES) -> int:
    """Stream a finished clip from the temporary URL a status named into
    *fh*; returns the bytes written. Never with the API key (the URL carries
    its own grant); https to a public host, or the API's own origin; a
    redirect only to the same scheme and host; at most *max_bytes*
    (:class:`ClipTooLarge`)."""
    from urllib.parse import urlsplit

    from xlii.power import assert_live

    why = _clip_url_refusal(url)
    if why:
        raise RuntimeError(why)
    assert_live(what="video download")
    origin = urlsplit(url)[:2]
    with httpx.Client(timeout=_image_timeout(), follow_redirects=False) as http:
        for _hop in range(4):
            with http.stream("GET", url) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    nxt = str(r.headers.get("location") or "")
                    nxt = str(httpx.URL(url).join(nxt)) if nxt else ""
                    if not nxt or urlsplit(nxt)[:2] != origin:
                        raise RuntimeError("the clip's URL redirected off its host")
                    url = nxt
                    continue
                if r.status_code >= 400:
                    raise RuntimeError(f"clip download failed (HTTP {r.status_code})")
                n = 0
                for chunk in r.iter_bytes():
                    n += len(chunk)
                    if n > max_bytes:
                        raise ClipTooLarge(f"the clip is over {max_bytes // (1024 * 1024)} MiB")
                    fh.write(chunk)
                return n
    raise RuntimeError("the clip's URL redirected too many times")


def fetch_video_bytes(url: str, *, max_bytes: int = VIDEO_MAX_BYTES) -> bytes:
    """:func:`fetch_video_to` into memory (``xlii artifact video``)."""
    import io

    buf = io.BytesIO()
    fetch_video_to(url, buf, max_bytes=max_bytes)
    return buf.getvalue()


def generate_image_from_response_json(payload: dict[str, Any], *, model: str) -> list[GeneratedImage]:
    """Test seam — build GeneratedImage list from a faked HTTP JSON body."""
    out: list[GeneratedImage] = []
    for item in payload.get("data") or []:
        b64 = item.get("b64_json")
        if not b64:
            continue
        out.append(
            GeneratedImage(
                data=base64.b64decode(b64),
                mime_type=str(item.get("mime_type") or "image/png"),
                model=model,
                revised_prompt=str(item.get("revised_prompt") or ""),
            )
        )
    if not out:
        raise RuntimeError("fake payload had no decodable images")
    return out
