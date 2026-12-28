"""Google's image models — the ``gemini-image`` stock card
(xlii/stock_plugins/gemini-image.md, proposals/google-ecosphere.md §3.3, G1).

``python -m xlii.instrument_scripts.gemini_image <verb> …`` on the owner's
Gemini key, for Iris on any home brain:

* ``generate`` draws a NEW picture from a prompt. On an **Imagen** model (the
  default, ``imagen-4.0-generate-001``) it is ``POST /v1beta/models/<model>:predict``
  — a text-to-image model with a flat price per picture and nothing but the
  picture back; on a **Gemini image** model (``gemini-2.5-flash-image``) it is
  ``generateContent`` with ``responseModalities: ["TEXT", "IMAGE"]``.
* ``edit`` changes a picture the owner has: the file is read ONCE (no
  symlink, no hard link, at most 10 MiB, a PNG, JPEG or WebP within 25 MP),
  drawn again as a PNG, and sent with the prompt to a Gemini image model's
  ``generateContent`` — Google's native image editing. Imagen's editing is
  Vertex AI's, not the Gemini API's, so ``edit`` takes Gemini models only.

Why Imagen for ``generate``: a picture from words is what it is made for, it
answers with the picture alone (no text to fence), and its price is one
number per picture. The Gemini image model is there for a picture that should
follow a conversation's look, and is the one that edits.

Both are paid, so the card marks them ``plan: true`` (the owner's line, or a
spend grant), and :func:`price_usd` / :func:`preview_line` read the price from
the line. What comes back is decoded as a picture within 25 MP and written as
a NEW ``.png`` (``write_new``: never over anything, never the input), drawn
again so only the picture's pixels are kept. A refusal after Google answered
(no picture came back, the file could not be written) exits 3 — the call may
have been billed, so a grant counts it; an HTTP error status exits 1.

The key, the host, the scrub and the DARK meter are gemini-video's
(:mod:`xlii.instrument_scripts.gemini_video`): the gig slot's
``GEMINI_API_KEY``, the ``x-goog-api-key`` header only, a loopback
``XLII_GEMINI_BASE`` or Google's host.

**Verify against live docs** (no network on this build): the model ids, the
aspect ratios each takes, the request field names (``imageConfig`` on the
Gemini model) and the per-picture prices in :data:`MODELS`.
"""

from __future__ import annotations

import base64
import contextlib
import io
import os
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, Parser, Refusal, SentUnknown, dest_file, play, write_new
from xlii.instrument_scripts import gemini_video as gvid

PREDICT_PATH = "/v1beta/models/{model}:predict"
GENERATE_PATH = "/v1beta/models/{model}:generateContent"
PROMPT_MAX = 4000
ANSWER_MAX = 64 << 20                       # bytes of Google's answer read — a picture rides it in base64 (G1 review H1)
NOTE_SHOWN = 300
PRICE_READ = gvid.PRICE_READ

IMAGEN_ASPECTS = ("1:1", "3:4", "4:3", "9:16", "16:9")
GEMINI_ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")


# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


@dataclass(frozen=True)
class ImageModel:
    """One image model as the Gemini API takes it — verify against live docs."""
    api: str                    # "predict" (Imagen) | "generateContent" (Gemini)
    usd_per_picture: float
    aspects: tuple[str, ...]

    @property
    def edits(self) -> bool:
        return self.api == "generateContent"


# Verify against live docs (https://ai.google.dev/gemini-api/docs/imagen,
# …/image-generation and the pricing page), read 2025-10, not re-read on this
# build. The Gemini model's price is its output picture's (1290 tokens at its
# output rate); its input tokens are added to the estimate below.
MODELS: dict[str, ImageModel] = {
    "imagen-4.0-generate-001": ImageModel("predict", 0.04, IMAGEN_ASPECTS),
    "imagen-4.0-fast-generate-001": ImageModel("predict", 0.02, IMAGEN_ASPECTS),
    "imagen-4.0-ultra-generate-001": ImageModel("predict", 0.06, IMAGEN_ASPECTS),
    "imagen-3.0-generate-002": ImageModel("predict", 0.03, IMAGEN_ASPECTS),
    "gemini-2.5-flash-image": ImageModel("generateContent", 0.039, GEMINI_ASPECTS),
    "gemini-2.5-flash-image-preview": ImageModel("generateContent", 0.039, GEMINI_ASPECTS),
}
DEFAULT_MODEL = "imagen-4.0-generate-001"
DEFAULT_EDIT_MODEL = "gemini-2.5-flash-image"
DEFAULT_ASPECT = "1:1"
GEMINI_INPUT_USD_PER_TOKEN = 0.30 / 1e6     # the Gemini image model's text and image input rate
EST_PICTURE_IN_TOKENS = 1290                # an input picture, counted as the output one is (an upper estimate)


# --------------------------------------------------------------------------- #
#  the checks — before any request
# --------------------------------------------------------------------------- #

def model_spec(model: Any, *, edit: bool = False) -> ImageModel:
    spec = MODELS.get(str(model or ""))
    if spec is None:
        raise Refusal(f"model is one of {', '.join(MODELS)}, got {gvid.clean(model, 60)!r}")
    if edit and not spec.edits:
        gem = ", ".join(m for m, s in MODELS.items() if s.edits)
        raise Refusal(f"{model} does not edit a picture on the Gemini API (Imagen's editing is Vertex AI's) — "
                      f"edit takes {gem}")
    return spec


def _choice(params: dict[str, Any], key: str, default: str) -> str:
    return str(params.get(key) or default).strip()


def _model(action_id: str, params: dict[str, Any]) -> str:
    return _choice(params, "model", DEFAULT_EDIT_MODEL if action_id == "edit" else DEFAULT_MODEL)


def check_line(action_id: str, params: dict[str, Any]) -> str:
    """The pure checks of a generate or edit line (no file read): '' or why."""
    try:
        if action_id not in ("generate", "edit"):
            return ""
        model = _model(action_id, params)
        spec = model_spec(model, edit=action_id == "edit")
        prompt = str(params.get("prompt") or "")
        if not prompt.strip():
            raise Refusal("prompt is what to draw; it is empty")
        if len(prompt) > PROMPT_MAX:
            raise Refusal(f"prompt is at most {PROMPT_MAX} characters, got {len(prompt)}")
        if action_id == "generate":
            aspect = _choice(params, "aspect", DEFAULT_ASPECT)
            if aspect not in spec.aspects:
                raise Refusal(f"aspect on {model} is one of {', '.join(spec.aspects)}, got {gvid.clean(aspect, 20)!r}")
        else:
            src = str(params.get("file") or "").strip()
            if not src:
                raise Refusal("file is the picture to edit")
            if not src.lower().endswith(gvid.PICTURE_SUFFIXES):
                raise Refusal(f"file is a picture ({', '.join(gvid.PICTURE_SUFFIXES)}), got {gvid.clean(src, 80)}")
        out = str(params.get("output") or "").strip()
        if out and not out.lower().endswith(".png"):
            raise Refusal("output is a NEW .png")
    except Refusal as e:
        return str(e)
    return ""


def usd(action_id: str, model: str, prompt: str) -> float:
    spec = model_spec(model)
    if spec.api == "predict":
        return round(spec.usd_per_picture, 4)
    tokens_in = len(prompt) / 3 + (EST_PICTURE_IN_TOKENS if action_id == "edit" else 0)
    return round(spec.usd_per_picture + tokens_in * GEMINI_INPUT_USD_PER_TOKEN, 4)


# --------------------------------------------------------------------------- #
#  the request and the answer
# --------------------------------------------------------------------------- #

def predict_body(prompt: str, aspect: str) -> dict[str, Any]:
    return {"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1, "aspectRatio": aspect}}


def generate_body(prompt: str, *, aspect: str = "", picture: Optional[bytes] = None) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if picture is not None:
        parts.append({"inlineData": {"mimeType": "image/png", "data": base64.b64encode(picture).decode("ascii")}})
    config: dict[str, Any] = {"responseModalities": ["TEXT", "IMAGE"]}
    if aspect:
        config["imageConfig"] = {"aspectRatio": aspect}
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}


def picture_of(payload: dict[str, Any]) -> tuple[Optional[bytes], str]:
    """The first picture in Google's answer (Imagen's ``predictions`` or a
    Gemini candidate's ``inlineData`` part) and any words that came with it —
    a note, or why nothing came."""
    preds = payload.get("predictions")
    if isinstance(preds, list):
        for p in preds:
            if isinstance(p, dict) and isinstance(p.get("bytesBase64Encoded"), str):
                return _b64(p["bytesBase64Encoded"]), ""
        why = next((str(p.get("raiFilteredReason")) for p in preds
                    if isinstance(p, dict) and p.get("raiFilteredReason")), "")
        return None, why or "Imagen sent no picture (filtered, or nothing made)"
    words: list[str] = []
    cands = payload.get("candidates")
    first = cands[0] if isinstance(cands, list) and cands and isinstance(cands[0], dict) else {}
    content = first.get("content") if isinstance(first.get("content"), dict) else {}
    parts = content.get("parts") if isinstance(content.get("parts"), list) else []
    for part in parts:
        if not isinstance(part, dict) or part.get("thought"):
            continue
        inline = part.get("inlineData") or part.get("inline_data")
        if isinstance(inline, dict) and str(inline.get("mimeType") or inline.get("mime_type") or "").startswith("image/"):
            return _b64(inline.get("data")), " ".join(words)
        if isinstance(part.get("text"), str):
            words.append(part["text"])
    finish = str(first.get("finishReason") or "")
    block = payload.get("promptFeedback") if isinstance(payload.get("promptFeedback"), dict) else {}
    reason = " ".join(words) or str(block.get("blockReason") or "") or (f"finish {finish}" if finish else "")
    return None, reason or "Gemini sent no picture"


def _b64(raw: Any) -> Optional[bytes]:
    if not isinstance(raw, str) or len(raw) > ANSWER_MAX:
        return None
    try:
        return base64.b64decode(raw, validate=True)
    except ValueError:
        return None


def _billed(why: str) -> SentUnknown:
    return SentUnknown(f"{why} (Google answered, so the call may have been billed — {MAY_HAVE_BEEN_SENT})")


def _ask(action_id: str, model: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    spec = model_spec(model)
    path = (PREDICT_PATH if spec.api == "predict" else GENERATE_PATH).format(
        model=urllib.parse.quote(model, safe=".-_"))
    try:
        return gvid.call("POST", path, key, body, sent_unknown=True, max_bytes=ANSWER_MAX)
    except gvid.ApiAnswered as e:
        raise Refusal(f"{action_id} failed: {gvid.clean(e, 260)} — nothing was made") from None


def _keep(data: Optional[bytes], dest: Path, note: str) -> tuple[int, int, int]:
    """The picture Google sent, decoded within 25 MP and drawn again as a PNG,
    written as the NEW *dest*; (width, height, bytes). Anything else is a
    refusal after a paid answer (exit 3)."""
    from xlii.media_client import reencode_png

    if not data:
        raise _billed(f"no picture came back: {gvid.quoted(note, NOTE_SHOWN)}" if note else "no picture came back")
    try:
        png = reencode_png(data, "Google's picture")
    except ValueError as e:
        raise _billed(f"what came back is not a picture xlii keeps: {gvid.clean(e, 120)}") from None
    try:
        write_new(dest, lambda fh: fh.write(png))
    except Refusal as e:
        raise _billed(f"the picture came back and could not be written: {gvid.clean(e, 160)}") from None
    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        w, h = im.size
    return w, h, len(png)


def _answer(verb: str, dest: Path, model: str, prompt: str, size: tuple[int, int, int], note: str) -> str:
    w, h, n = size
    line = (f"{verb} {dest} — {w}x{h} PNG, {n:,} bytes · {model} · ≈ ${usd(verb, model, prompt):.3f} "
            f"(Google list price, read {PRICE_READ} — verify)")
    if note.strip():
        line += f" · the model said {gvid.quoted(note, NOTE_SHOWN)}"
    return line


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def v_generate(a: Any) -> str:
    params = {"prompt": a.prompt, "model": a.model, "aspect": a.aspect, "output": a.output}
    why = check_line("generate", params)
    if why:
        raise Refusal(why)
    model, aspect = _model("generate", params), _choice(params, "aspect", DEFAULT_ASPECT)
    dest = dest_file(a.output)
    gvid.assert_live("picture generation")
    key = gvid.api_key()
    spec = model_spec(model)
    body = predict_body(a.prompt, aspect) if spec.api == "predict" else generate_body(a.prompt, aspect=aspect)
    data, note = picture_of(_ask("generate", model, body, key))
    return _answer("generate", dest, model, a.prompt, _keep(data, dest, note), note if data else "")


def v_edit(a: Any) -> str:
    from xlii.media_client import load_reference_png

    params = {"prompt": a.prompt, "model": a.model, "file": a.file, "output": a.output}
    why = check_line("edit", params)
    if why:
        raise Refusal(why)
    model = _model("edit", params)
    src = Path(os.path.expanduser(a.file))
    if not src.is_file():
        raise Refusal(f"no such file: {gvid.clean(a.file, 120)}")
    dest = dest_file(a.output, src)
    try:
        picture = load_reference_png(str(src))        # read once, drawn again: only its pixels are sent
    except ValueError as e:
        raise Refusal(f"file: {gvid.clean(str(e).replace('reference image', 'the picture'), 200)}") from None
    gvid.assert_live("picture edit")
    key = gvid.api_key()
    data, note = picture_of(_ask("edit", model, generate_body(a.prompt, picture=picture), key))
    return _answer("edit", dest, model, a.prompt, _keep(data, dest, note), note if data else "")


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    return check_line(action_id, params)


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """What one generate or edit line spends, in US dollars, from its own
    params: the model's list price per picture (plus a Gemini model's input
    tokens, estimated). None for a line this card would refuse."""
    if action_id not in ("generate", "edit") or check_line(action_id, params):
        return None
    return usd(action_id, _model(action_id, params), str(params.get("prompt") or ""))


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed generate or edit line: the price,
    the model, the picture edited, the new file and the prompt — from the line."""
    if action_id not in ("generate", "edit"):
        return ""
    why = check_line(action_id, params)
    if why:
        return f"preview refused: {why}"
    model = _model(action_id, params)
    prompt = " ".join(str(params.get("prompt") or "").split())
    more = len(prompt) - 600
    shown = gvid.quoted(prompt[:600], 601) + (f" …{more} more" if more > 0 else "")
    what = (f"edits {gvid.clean(params.get('file'), 160)}" if action_id == "edit"
            else f"draws {_choice(params, 'aspect', DEFAULT_ASPECT)}")
    return (f"{action_id} ≈ ${usd(action_id, model, prompt):.3f} (one picture, Google list price read {PRICE_READ}) · "
            f"{model} · {what} · into NEW {gvid.clean(params.get('output'), 160)} · prompt: {shown}")


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.gemini_image", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("generate")
    s.add_argument("--prompt", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--model", default=DEFAULT_MODEL)
    s.add_argument("--aspect", default=DEFAULT_ASPECT)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_generate)
    s = sub.add_parser("edit")
    s.add_argument("--file", required=True)
    s.add_argument("--prompt", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--model", default=DEFAULT_EDIT_MODEL)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_edit)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    """Run one verb; everything it prints is scrubbed of the key first."""
    out, err = io.StringIO(), io.StringIO()
    gvid._SECRETS.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(build_parser(), argv)
    sys.stdout.write(gvid.scrub(out.getvalue()))
    sys.stderr.write(gvid.scrub(err.getvalue()))
    return code


__all__ = ["MODELS", "build_parser", "check_params", "generate_body", "main", "picture_of", "predict_body",
           "preview_line", "price_usd"]

if __name__ == "__main__":
    sys.exit(main())
