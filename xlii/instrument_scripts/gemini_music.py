"""Google's Lyria music models — the ``gemini-music`` stock card
(xlii/stock_plugins/gemini-music.md, proposals/antigravity-google-parity.md
§4.1 and google-ecosphere.md §3.4).

``python -m xlii.instrument_scripts.gemini_music <verb> …`` on the owner's
Gemini key, for any seat on any brain:

* ``clip`` asks **Lyria 3 Clip** (``lyria-3-clip-preview``) for one 30-second
  clip or loop;
* ``track`` asks **Lyria 3.5** (``lyria-3.5``, the default) — or the older
  ``lyria-3-pro-preview`` — for a full song, a couple of minutes, its length
  steered by the prompt (``[0:00 - 0:10] Intro: …`` timestamps, section tags).

Both take a prompt and, optionally, one picture (``image=``: a film's key frame,
a set picture) the music is scored to; the picture is read ONCE (no symlink, no
hard link, at most 10 MiB, a PNG, JPEG or WebP within 25 MP) and drawn again as
a PNG — those bytes are what is sent.

The wire, as Google's docs give it (read 2026-10-28,
https://ai.google.dev/gemini-api/docs/music-generation and the Interactions API
reference https://ai.google.dev/api/interactions-api):
``POST /v1beta/interactions`` with ``{"model", "input"}`` — ``input`` the prompt
as a string, or a list of content blocks (``{"type": "text", "text"}``,
``{"type": "image", "mime_type", "data"}``). The answer is an Interaction:
``status`` (``completed``, ``failed``, ``incomplete`` …) and ``steps``, whose
``model_output`` step carries content blocks — ``{"type": "audio", "data":
<base64>, "mime_type"}`` and ``{"type": "text", "text"}`` (the lyrics, or the
song's structure). MP3 is the default format and the only one asked for.
Every track carries Google's SynthID audio watermark (the same docs).

Both verbs are paid — the pricing page, read 2026-10-28
(https://ai.google.dev/gemini-api/docs/pricing), Paid Tier only, per request:
Lyria 3.5 $0.08 a song, Lyria 3 Clip $0.04, Lyria 3 Pro $0.08 — so the card
marks them ``plan: true`` (the owner's line, or a spend grant), and
:func:`price_usd` / :func:`preview_line` read the price from the line. What
comes back is checked as MP3 bytes (an ID3 tag or an MPEG frame sync) within
:data:`AUDIO_MAX` and written as a NEW ``.mp3`` (``write_new``: never over
anything, never the picture). A refusal after Google answered (no audio came
back, it was no MP3, the file could not be written, the interaction failed)
exits 3 — the call may have been billed, so a grant counts it; an HTTP error
status exits 1.

The key, the host, the scrub and the DARK meter are gemini-video's
(:mod:`xlii.instrument_scripts.gemini_video`): the gig slot's
``GEMINI_API_KEY``, the ``x-goog-api-key`` header only, a loopback
``XLII_GEMINI_BASE`` or Google's host.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import io
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, Parser, Refusal, SentUnknown, dest_file, play, write_new
from xlii.instrument_scripts import gemini_video as gvid
from xlii.instrument_scripts.google_common import block

INTERACTIONS_PATH = "/v1beta/interactions"
PRICE_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"
PRICE_READ = "2026-10-28"
PROMPT_MAX = 8000                           # characters: a song's prompt may carry its own lyrics
AUDIO_MAX = 48 << 20                        # bytes of audio kept (a few minutes of 44.1 kHz stereo MP3)
ANSWER_MAX = 72 << 20                       # bytes of Google's answer read — the audio rides it in base64
WORDS_SHOWN = 2000                          # characters of the lyrics / structure shown
NOTE_SHOWN = 300
CLIP_TIMEOUT = 140                          # seconds; the card's door waits 150
TRACK_TIMEOUT = 290                         # seconds; the card's door waits 300
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


@dataclass(frozen=True)
class Lyria:
    """One Lyria model as the Gemini API takes it."""
    verb: str                   # "clip" | "track"
    usd_per_song: float
    length: str                 # what the docs say it makes


# Google's docs and pricing page, read 2026-10-28 (see the module docstring).
MODELS: dict[str, Lyria] = {
    "lyria-3-clip-preview": Lyria("clip", 0.04, "a 30-second clip"),
    "lyria-3.5": Lyria("track", 0.08, "a full song, a couple of minutes"),
    "lyria-3-pro-preview": Lyria("track", 0.08, "a full song, a couple of minutes"),
}
DEFAULT_MODEL = {"clip": "lyria-3-clip-preview", "track": "lyria-3.5"}
ACTION_VERB = {"generate-clip": "clip", "generate-track": "track"}


# --------------------------------------------------------------------------- #
#  the checks — before any request
# --------------------------------------------------------------------------- #

def _verb(action_id: str) -> str:
    return ACTION_VERB.get(action_id, action_id)


def model_of(verb: str, params: dict[str, Any]) -> str:
    return str(params.get("model") or DEFAULT_MODEL.get(verb, "")).strip()


def model_spec(verb: str, model: Any) -> Lyria:
    spec = MODELS.get(str(model or ""))
    takes = ", ".join(m for m, s in MODELS.items() if s.verb == verb)
    if spec is None or spec.verb != verb:
        raise Refusal(f"model for {verb} is one of {takes}, got {gvid.clean(model, 60)!r}")
    return spec


def check_line(action_id: str, params: dict[str, Any]) -> str:
    """The pure checks of a clip or track line (no file read): '' or why."""
    verb = _verb(action_id)
    if verb not in DEFAULT_MODEL:
        return ""
    try:
        model_spec(verb, model_of(verb, params))
        prompt = str(params.get("prompt") or "")
        if not prompt.strip():
            raise Refusal("prompt is the music to make; it is empty")
        if len(prompt) > PROMPT_MAX:
            raise Refusal(f"prompt is at most {PROMPT_MAX} characters, got {len(prompt)}")
        image = str(params.get("image") or "").strip()
        if image and not image.lower().endswith(PICTURE_SUFFIXES):
            raise Refusal(f"image is a picture ({', '.join(PICTURE_SUFFIXES)}), got {gvid.clean(image, 80)}")
        out = str(params.get("output") or "").strip()
        if not out:
            raise Refusal("output is the NEW .mp3 to write")
        if not out.lower().endswith(".mp3"):
            raise Refusal("output is a NEW .mp3")
    except Refusal as e:
        return str(e)
    return ""


def usd(verb: str, model: str) -> float:
    return round(model_spec(verb, model).usd_per_song, 4)


# --------------------------------------------------------------------------- #
#  the request and the answer
# --------------------------------------------------------------------------- #

def interaction_body(model: str, prompt: str, picture: Optional[bytes] = None) -> dict[str, Any]:
    """``{"model", "input"}`` — the prompt alone, or the prompt and one picture
    as content blocks (the music-generation guide's image example)."""
    if picture is None:
        return {"model": model, "input": prompt}
    return {"model": model, "input": [
        {"type": "text", "text": prompt},
        {"type": "image", "mime_type": "image/png", "data": base64.b64encode(picture).decode("ascii")},
    ]}


@dataclass
class Music:
    audio: Optional[bytes]
    mime: str
    words: str                  # the lyrics or the structure Google sent with it
    why: str                    # why no audio came, when none did


def _blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The content blocks of every ``model_output`` step, in order."""
    out: list[dict[str, Any]] = []
    steps = payload.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        content = step.get("content")
        out.extend(c for c in (content if isinstance(content, list) else []) if isinstance(c, dict))
    return out


def music_of(payload: dict[str, Any]) -> Music:
    """The first audio block in Google's answer and the words that came with it."""
    blocks = _blocks(payload)
    words = "\n".join(str(b.get("text")) for b in blocks if b.get("type") == "text" and isinstance(b.get("text"), str))
    status = str(payload.get("status") or "")
    errors = payload.get("errors")
    said = "; ".join(str(e.get("message")) for e in (errors if isinstance(errors, list) else [])
                     if isinstance(e, dict) and e.get("message"))
    for b in blocks:
        if b.get("type") != "audio":
            continue
        raw = b.get("data")
        if not isinstance(raw, str) or len(raw) > ANSWER_MAX:
            continue
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            return Music(None, "", words, "the audio Google sent is not base64")
        return Music(data, str(b.get("mime_type") or ""), words, "")
    why = said or (f"the interaction is {status}" if status and status != "completed" else "")
    return Music(None, "", words, why or "Lyria sent no audio")


def is_mp3(data: bytes) -> bool:
    """An ID3 tag, or an MPEG audio frame sync (11 set bits) at the start."""
    return data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)


def _billed(why: str) -> SentUnknown:
    return SentUnknown(f"{why} (Google answered, so the call may have been billed — {MAY_HAVE_BEEN_SENT})")


def _ask(verb: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    try:
        return gvid.call("POST", INTERACTIONS_PATH, key, body, sent_unknown=True, max_bytes=ANSWER_MAX,
                         timeout=CLIP_TIMEOUT if verb == "clip" else TRACK_TIMEOUT)
    except gvid.ApiAnswered as e:
        raise Refusal(f"{verb} failed: {gvid.clean(e, 260)} — nothing was made") from None


def _keep(music: Music, dest: Path) -> int:
    """The MP3 Google sent, written as the NEW *dest*; its size. Anything else
    is a refusal after a paid answer (exit 3)."""
    if not music.audio:
        raise _billed(f"no audio came back: {gvid.quoted(music.why, NOTE_SHOWN)}")
    if len(music.audio) > AUDIO_MAX:
        raise _billed(f"the audio is over {AUDIO_MAX >> 20} MiB — not kept")
    if not is_mp3(music.audio):
        raise _billed(f"what came back is not an MP3 ({gvid.clean(music.mime or 'no type', 40)}) — not kept")
    data = music.audio
    try:
        write_new(dest, lambda fh: fh.write(data))
    except Refusal as e:
        raise _billed(f"the track came back and could not be written: {gvid.clean(e, 160)}") from None
    return len(data)


def _answer(verb: str, dest: Path, model: str, size: int, words: str) -> str:
    spec = model_spec(verb, model)
    line = (f"{verb} {dest} — MP3, {size:,} bytes · {model} ({spec.length}) · ≈ ${usd(verb, model):.2f} "
            f"(Google list price, read {PRICE_READ}) · SynthID-watermarked")
    shown = block(words, WORDS_SHOWN) if words.strip() else ""
    return line + (f"\nthe words Lyria sent with it:\n{shown}" if shown else "")


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def _make(verb: str, a: Any) -> str:
    action_id = f"generate-{verb}"
    params = {"prompt": a.prompt, "model": a.model, "image": a.image, "output": a.output}
    why = check_line(action_id, params)
    if why:
        raise Refusal(why)
    model = model_of(verb, params)
    picture: Optional[bytes] = None
    src: Optional[Path] = None
    if str(a.image or "").strip():
        from xlii.media_client import load_reference_png

        src = Path(os.path.expanduser(a.image))
        if not src.is_file():
            raise Refusal(f"no such file: {gvid.clean(a.image, 120)}")
        try:
            picture = load_reference_png(str(src))        # read once, drawn again: only its pixels are sent
        except ValueError as e:
            raise Refusal(f"image: {gvid.clean(str(e).replace('reference image', 'the picture'), 200)}") from None
    dest = dest_file(a.output, *((src,) if src is not None else ()))
    gvid.assert_live("music generation")
    key = gvid.api_key()
    music = music_of(_ask(verb, interaction_body(model, a.prompt, picture), key))
    return _answer(verb, dest, model, _keep(music, dest), music.words)


def v_clip(a: Any) -> str:
    return _make("clip", a)


def v_track(a: Any) -> str:
    return _make("track", a)


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    return check_line(action_id, params)


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """What one clip or track line spends, in US dollars: the model's list
    price per song. None for a line this card would refuse."""
    verb = _verb(action_id)
    if verb not in DEFAULT_MODEL or check_line(action_id, params):
        return None
    return usd(verb, model_of(verb, params))


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed clip or track line: the price, the
    model and what it makes, the picture scored, the new file and the prompt."""
    verb = _verb(action_id)
    if verb not in DEFAULT_MODEL:
        return ""
    why = check_line(action_id, params)
    if why:
        return f"preview refused: {why}"
    model = model_of(verb, params)
    prompt = " ".join(str(params.get("prompt") or "").split())
    more = len(prompt) - 600
    shown = gvid.quoted(prompt[:600], 601) + (f" …{more} more" if more > 0 else "")
    image = str(params.get("image") or "").strip()
    scored = f" · scored to {gvid.clean(image, 160)}" if image else ""
    return (f"{action_id} ≈ ${usd(verb, model):.2f} (one song, Google list price read {PRICE_READ}, paid tier) · "
            f"{model}: {model_spec(verb, model).length}{scored} · into NEW {gvid.clean(params.get('output'), 160)} · "
            f"prompt: {shown}")


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.gemini_music", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for verb, fn in (("clip", v_clip), ("track", v_track)):
        s = sub.add_parser(verb)
        s.add_argument("--prompt", required=True)
        s.add_argument("--output", required=True)
        s.add_argument("--model", default=DEFAULT_MODEL[verb])
        s.add_argument("--image", default="")
        s.add_argument("--by", default="")
        s.set_defaults(verb_fn=fn)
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


__all__ = ["MODELS", "build_parser", "check_params", "interaction_body", "is_mp3", "main", "music_of",
           "preview_line", "price_usd"]

if __name__ == "__main__":
    sys.exit(main())
