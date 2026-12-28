"""Amazon Bedrock Nova Canvas — the ``bedrock-image`` stock card
(xlii/stock_plugins/bedrock-image.md, proposals/bedrock-ecosphere.md B3).

``python -m xlii.instrument_scripts.bedrock_image <verb> …`` on the owner's
Bedrock API key (``gig.AWS_BEARER_TOKEN_BEDROCK``):

* ``generate`` draws a NEW picture from a prompt via ``TEXT_IMAGE`` on
  ``amazon.nova-canvas-v1:0``.
* ``remove-bg`` strips the background from one local picture via
  ``BACKGROUND_REMOVAL`` and writes a NEW transparent ``.png`` (the source file
  is never modified).

Both are paid, so the card marks them ``plan: true`` (the owner's line or a
spend grant) and :func:`price_usd` / :func:`preview_line` compute the estimate
deterministically from the line. What comes back is decoded within 25 MP,
re-encoded as a PNG via Pillow, and written as a NEW ``.png`` via ``write_new``.

Security:
* ``MODEL_TRAFFIC = True`` — a DARK house refuses every action before starting.
* Key read from ``chat_backend.resolve_gig_key("bedrock", "AWS_BEARER_TOKEN_BEDROCK")``
  only (strictly isolated from ``stack_aws`` IAM credentials), sent ONLY in
  ``Authorization: Bearer``, and scrubbed from all stdout/stderr lines.
* Never follows HTTP redirects; honors loopback ``XLII_BEDROCK_BASE`` for tests.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from xlii.bedrock_caps import DEFAULT_REGION, is_valid_region, runtime_base_url
from xlii.bedrock_native import api_base as bedrock_api_base
from xlii.bedrock_native import scrub as bedrock_scrub
from xlii.instrument_scripts import (
    MAY_HAVE_BEEN_SENT,
    Parser,
    Refusal,
    SentUnknown,
    dest_file,
    play,
    write_new,
)

MODEL_TRAFFIC = True

MODEL_ID = "amazon.nova-canvas-v1:0"
KEY_ENV = "AWS_BEARER_TOKEN_BEDROCK"
PROMPT_MAX = 1024
NEGATIVE_MAX = 1024
ANSWER_MAX = 64 << 20
PRICE_READ = "2026-12-03"
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")

ASPECTS: dict[str, tuple[int, int]] = {
    "1:1": (1024, 1024),
    "16:9": (1280, 720),
    "9:16": (720, 1280),
    "4:3": (1024, 768),
    "3:4": (768, 1024),
}
QUALITIES: dict[str, float] = {
    "standard": 0.04,
    "premium": 0.06,
}
REMOVE_BG_USD = 0.04
DEFAULT_ASPECT = "1:1"
DEFAULT_QUALITY = "standard"

_SECRETS: list[str] = []


def _clean(val: Any, limit: int = 160) -> str:
    s = " ".join(str(val or "").split())
    return s[:limit]


def _scrub(text: str) -> str:
    from xlii.key_scrub import scrub as _ks

    return _ks(text, _SECRETS)


def _assert_live(what: str) -> None:
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=f"bedrock-image {what}")
    except HouseDark as e:
        raise Refusal(str(e)) from None


def _api_key() -> str:
    from xlii.chat_backend import resolve_gig_key

    key = resolve_gig_key("bedrock", KEY_ENV)
    if not key:
        raise Refusal(
            f"no Bedrock API key set — store {KEY_ENV} via `xlii auth set gig {KEY_ENV}`, "
            "the keys:// pane, or this card's set-key form"
        )
    if key not in _SECRETS:
        _SECRETS.append(key)
    return key


def _choice(params: dict[str, Any], key: str, default: str) -> str:
    return str(params.get(key) or default).strip()


def check_line(action_id: str, params: dict[str, Any]) -> str:
    """Pure parameter validation (no disk or network I/O): '' or refusal text."""
    try:
        if action_id not in ("generate", "remove-bg"):
            return ""
        region = _choice(params, "region", DEFAULT_REGION).lower()
        if not is_valid_region(region):
            raise Refusal(f"region must be a valid AWS region (e.g. us-east-1), got {_clean(region, 32)!r}")
        if action_id == "generate":
            prompt = str(params.get("prompt") or "")
            if not prompt.strip():
                raise Refusal("prompt is what to draw; it is empty")
            if len(prompt) > PROMPT_MAX:
                raise Refusal(f"prompt is at most {PROMPT_MAX} characters, got {len(prompt)}")
            negative = str(params.get("negative") or "")
            if len(negative) > NEGATIVE_MAX:
                raise Refusal(f"negative is at most {NEGATIVE_MAX} characters, got {len(negative)}")
            aspect = _choice(params, "aspect", DEFAULT_ASPECT)
            if aspect not in ASPECTS:
                raise Refusal(f"aspect is one of {', '.join(ASPECTS)}, got {_clean(aspect, 20)!r}")
            quality = _choice(params, "quality", DEFAULT_QUALITY).lower()
            if quality not in QUALITIES:
                raise Refusal(f"quality is one of {', '.join(QUALITIES)}, got {_clean(quality, 20)!r}")
        else:
            src = str(params.get("file") or "").strip()
            if not src:
                raise Refusal("file is the picture to remove the background from")
            if not src.lower().endswith(PICTURE_SUFFIXES):
                raise Refusal(f"file is a picture ({', '.join(PICTURE_SUFFIXES)}), got {_clean(src, 80)}")
        out = str(params.get("output") or "").strip()
        if out and not out.lower().endswith(".png"):
            raise Refusal("output is a NEW .png")
    except Refusal as e:
        return str(e)
    return ""


def usd(action_id: str, quality: str = DEFAULT_QUALITY) -> float:
    if action_id == "remove-bg":
        return REMOVE_BG_USD
    return QUALITIES.get((quality or DEFAULT_QUALITY).strip().lower(), QUALITIES[DEFAULT_QUALITY])


def generate_body(
    prompt: str,
    *,
    aspect: str = DEFAULT_ASPECT,
    quality: str = DEFAULT_QUALITY,
    negative: str = "",
) -> dict[str, Any]:
    w, h = ASPECTS[aspect]
    text_params: dict[str, Any] = {"text": prompt}
    if negative.strip():
        text_params["negativeText"] = negative.strip()
    return {
        "taskType": "TEXT_IMAGE",
        "textToImageParams": text_params,
        "imageGenerationConfig": {
            "width": w,
            "height": h,
            "quality": quality,
            "cfgScale": 7.5,
            "numberOfImages": 1,
        },
    }


def remove_bg_body(picture_png: bytes) -> dict[str, Any]:
    return {
        "taskType": "BACKGROUND_REMOVAL",
        "backgroundRemovalParams": {
            "image": base64.b64encode(picture_png).decode("ascii"),
        },
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect refused ({code})", headers, fp)


def _invoke(region: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    from xlii.power import assert_live

    assert_live(what="bedrock-image invoke")
    base = bedrock_api_base(runtime_base_url(region))
    encoded = urllib.parse.quote(MODEL_ID, safe="")
    url = f"{base}/model/{encoded}/invoke"
    raw = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=140) as resp:
            data = resp.read(ANSWER_MAX + 1)
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read(4096).decode("utf-8", "replace")
        except Exception:
            err_body = ""
        detail = bedrock_scrub(err_body or str(e.reason), key)
        raise Refusal(f"Bedrock HTTP {e.code}: {_clean(detail, 260)} — nothing was made") from None
    except urllib.error.URLError as e:
        raise Refusal(f"Bedrock unreachable: {_clean(bedrock_scrub(str(e.reason), key), 220)}") from None
    except TimeoutError:
        raise SentUnknown(f"Bedrock request timed out ({MAY_HAVE_BEEN_SENT})") from None

    if len(data) > ANSWER_MAX:
        raise SentUnknown(f"Bedrock answer exceeded {ANSWER_MAX:,} bytes ({MAY_HAVE_BEEN_SENT})")
    try:
        parsed = json.loads(data.decode("utf-8", "replace"))
    except ValueError:
        raise SentUnknown(f"Bedrock returned unreadable JSON ({MAY_HAVE_BEEN_SENT})") from None
    if not isinstance(parsed, dict):
        raise SentUnknown(f"Bedrock returned non-object JSON ({MAY_HAVE_BEEN_SENT})")
    return parsed


def picture_of(payload: dict[str, Any]) -> tuple[Optional[bytes], str]:
    err = payload.get("error")
    if err:
        return None, str(err)
    images = payload.get("images")
    if isinstance(images, list) and images and isinstance(images[0], str):
        try:
            return base64.b64decode(images[0], validate=True), ""
        except ValueError:
            return None, "invalid base64 image data"
    return None, "Nova Canvas returned no image"


def _billed(why: str) -> SentUnknown:
    return SentUnknown(f"{why} (Bedrock answered, so the call may have been billed — {MAY_HAVE_BEEN_SENT})")


def _keep(data: Optional[bytes], dest: Path, note: str) -> tuple[int, int, int]:
    from PIL import Image

    from xlii.media_client import reencode_png

    if not data:
        raise _billed(f"no picture came back: {_clean(note, 200)}" if note else "no picture came back")
    try:
        png = reencode_png(data, "Nova Canvas picture")
    except ValueError as e:
        raise _billed(f"what came back is not a picture xlii keeps: {_clean(e, 120)}") from None
    try:
        write_new(dest, lambda fh: fh.write(png))
    except Refusal as e:
        raise _billed(f"the picture came back and could not be written: {_clean(e, 160)}") from None
    with Image.open(io.BytesIO(png)) as im:
        w, h = im.size
    return w, h, len(png)


def _check_seat_area(path: Path, by: str, label: str) -> None:
    seat = (by or "").strip()
    if not seat:
        return
    from xlii.instrument_scripts.sqlite_read import in_own_area

    if not in_own_area(os.path.realpath(path), seat, os.getcwd()):
        raise Refusal(f"{label} must be inside seat {seat!r}'s own area (.xlii/agents/{seat}/…)")


def v_generate(a: Any) -> str:
    params = {
        "prompt": a.prompt,
        "output": a.output,
        "aspect": a.aspect,
        "quality": a.quality,
        "negative": a.negative,
        "region": a.region,
    }
    why = check_line("generate", params)
    if why:
        raise Refusal(why)
    aspect = _choice(params, "aspect", DEFAULT_ASPECT)
    quality = _choice(params, "quality", DEFAULT_QUALITY).lower()
    region = _choice(params, "region", DEFAULT_REGION).lower()
    dest = dest_file(a.output)
    _check_seat_area(dest, a.by, "output")
    _assert_live("generate")
    key = _api_key()
    body = generate_body(a.prompt, aspect=aspect, quality=quality, negative=a.negative or "")
    data, note = picture_of(_invoke(region, body, key))
    w, h, n = _keep(data, dest, note)
    return (
        f"generate {dest} — {w}x{h} PNG, {n:,} bytes · {MODEL_ID} ({quality}, {region}) · "
        f"≈ ${usd('generate', quality):.2f} (AWS Bedrock list price, read {PRICE_READ} — verify)"
    )


def v_remove_bg(a: Any) -> str:
    from xlii.media_client import load_reference_png

    params = {"file": a.file, "output": a.output, "region": a.region}
    why = check_line("remove-bg", params)
    if why:
        raise Refusal(why)
    region = _choice(params, "region", DEFAULT_REGION).lower()
    src = Path(os.path.expanduser(a.file))
    if not src.is_file():
        raise Refusal(f"no such file: {_clean(a.file, 120)}")
    dest = dest_file(a.output, src)
    _check_seat_area(src, a.by, "file")
    _check_seat_area(dest, a.by, "output")
    try:
        picture = load_reference_png(str(src))
    except ValueError as e:
        raise Refusal(f"file: {_clean(str(e).replace('reference image', 'the picture'), 200)}") from None
    _assert_live("remove-bg")
    key = _api_key()
    data, note = picture_of(_invoke(region, remove_bg_body(picture), key))
    w, h, n = _keep(data, dest, note)
    return (
        f"remove-bg {dest} — {w}x{h} PNG, {n:,} bytes · {MODEL_ID} ({region}) · "
        f"≈ ${usd('remove-bg'):.2f} (AWS Bedrock list price, read {PRICE_READ} — verify)"
    )


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #


def check_params(action_id: str, params: dict[str, Any]) -> str:
    return check_line(action_id, params)


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    if action_id not in ("generate", "remove-bg") or check_line(action_id, params):
        return None
    return usd(action_id, _choice(params, "quality", DEFAULT_QUALITY))


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    if action_id not in ("generate", "remove-bg"):
        return ""
    why = check_line(action_id, params)
    if why:
        return f"preview refused: {why}"
    region = _choice(params, "region", DEFAULT_REGION).lower()
    if action_id == "remove-bg":
        return (
            f"remove-bg ≈ ${usd('remove-bg'):.2f} (one picture, AWS Bedrock list price read {PRICE_READ}) · "
            f"{MODEL_ID} ({region}) · cuts background from {_clean(params.get('file'), 160)} · "
            f"into NEW {_clean(params.get('output'), 160)}"
        )
    quality = _choice(params, "quality", DEFAULT_QUALITY).lower()
    aspect = _choice(params, "aspect", DEFAULT_ASPECT)
    prompt = " ".join(str(params.get("prompt") or "").split())
    shown = prompt[:400] + (f" …{len(prompt) - 400} more" if len(prompt) > 400 else "")
    return (
        f"generate ≈ ${usd('generate', quality):.2f} (one picture, AWS Bedrock list price read {PRICE_READ}) · "
        f"{MODEL_ID} ({quality}, {aspect}, {region}) · into NEW {_clean(params.get('output'), 160)} · "
        f"prompt: {shown!r}"
    )


def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.bedrock_image", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("generate")
    s.add_argument("--prompt", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--aspect", default=DEFAULT_ASPECT)
    s.add_argument("--quality", default=DEFAULT_QUALITY)
    s.add_argument("--negative", default="")
    s.add_argument("--region", default=DEFAULT_REGION)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_generate)

    s = sub.add_parser("remove-bg")
    s.add_argument("--file", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--region", default=DEFAULT_REGION)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_remove_bg)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    out, err = io.StringIO(), io.StringIO()
    _SECRETS.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(build_parser(), argv)
    sys.stdout.write(_scrub(out.getvalue()))
    sys.stderr.write(_scrub(err.getvalue()))
    return code


__all__ = [
    "ASPECTS",
    "MODEL_ID",
    "QUALITIES",
    "build_parser",
    "check_params",
    "generate_body",
    "main",
    "picture_of",
    "preview_line",
    "price_usd",
    "remove_bg_body",
]

if __name__ == "__main__":
    sys.exit(main())
