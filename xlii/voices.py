"""The voices — an audio-engine registry: words in, speech out (radio R6,
proposals/radio.md; productions decision 6 reads the same registry for
narration later; the Gemini engine and the two-host script are
proposals/antigravity-google-parity.md §3.2).

Four engines, picked by name (``radio.voice.engine`` for the radio):

* ``device`` — the listener's own device speaks (a browser's speech
  synthesis). Free, private, nothing leaves the box; there is no file, so
  it cannot go on air.
* ``xai`` — ``POST https://api.x.ai/v1/tts`` on the owner's xAI key, MP3
  back (the shape read 2026-10-25 from docs.x.ai, model-capabilities/audio/
  text-to-speech: ``text``, ``voice_id``, ``language``, ``output_format``
  ``{codec, sample_rate, bit_rate}``; raw audio bytes in the answer). The
  built-in voices: eve (the default), ara, rex, sal, leo.
* ``gemini`` — ``generateContent`` on a Gemini TTS model
  (``gemini-2.5-flash-preview-tts`` by default) on the gig slot's
  ``GEMINI_API_KEY``, WAV written here: ``responseModalities: ["AUDIO"]``,
  ``speechConfig.voiceConfig.prebuiltVoiceConfig.voiceName`` for one voice,
  ``speechConfig.multiSpeakerVoiceConfig.speakerVoiceConfigs`` for two named
  speakers in one pass (a two-host script: ``Name: words`` lines). The answer
  is base64 PCM — 24 kHz, 16-bit, mono — wrapped here into a ``.wav``; a
  model that answers a whole RIFF WAV (Gemini 3.8 TTS does by default) is
  read as one. Shapes: the v1beta discovery document (SpeechConfig,
  MultiSpeakerVoiceConfig, SpeakerVoiceConfig, VoiceConfig,
  PrebuiltVoiceConfig, Part.speechMetadata) and
  https://ai.google.dev/gemini-api/docs/speech-generation, read 2026-10-28.
  The 2.5 TTS preview's input is 8,192 tokens and its output 16,384 (about
  11 minutes of speech), so a long script is spoken in passes at turn ends
  and the passes' PCM joined into one file. Google lists the 2.5 and 3.1 TTS
  previews to shut down on 2026-11-17 (the deprecations page, read
  2026-10-28; replacement ``gemini-3.8-flash-tts``): ``model`` on the voice
  takes the next one.
* ``elevenlabs`` — ``POST https://api.elevenlabs.io/v1/text-to-speech/<voice_id>``
  on the owner's vault key (``elevenlabs`` / ``ELEVENLABS_API_KEY``), MP3 back
  (``output_format=mp3_44100_128``). Routed through :mod:`xlii.url_safe` with
  redirects refused, daily character and USD caps checked before send, xAI
  speech tags stripped cleanly, and brain-posture enforcement (refused under
  ``paranoid`` and strict ``one``-brain; speak-easy #70).

:func:`synthesize` writes one spoken line as a NEW file and answers its path;
:func:`dialogue` a two-host script; :func:`speak` is the front door that
reads the engine's key itself. Nothing goes while the house is DARK.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import fcntl
import http.client
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

ENGINES = ("device", "xai", "gemini", "elevenlabs")
DEFAULT_ENGINE = "device"
ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"
ELEVENLABS_VAULT_NS = "elevenlabs"
ELEVENLABS_KEY_ENV = "ELEVENLABS_API_KEY"
ELEVENLABS_DEFAULT_MODEL = "eleven_multilingual_v2"
ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"
ELEVENLABS_VOICES_CACHE_FILE = "elevenlabs_voices.json"
ELEVENLABS_USAGE_FILE = "elevenlabs_usage.json"
ELEVENLABS_VOICES_TTL_S = 86400          # refresh account voice list at most once a day
ELEVENLABS_VOICES_TIMEOUT_S = 15.0
ELEVENLABS_VOICES_MAX_BYTES = 256 << 10
ELEVENLABS_VOICES_MAX_COUNT = 256
ELEVENLABS_SPEED_MIN = 0.7
ELEVENLABS_SPEED_MAX = 1.2
ELEVENLABS_DEFAULT_DAILY_CHARS_CAP = 10_000  # ~35-65 DJ breaks/day; 0 disables
# Conservative reference USD per 1,000 characters by model (speak-easy #70).
ELEVENLABS_USD_PER_1K_CHARS: dict[str, float] = {
    "eleven_multilingual_v2": 0.30,
    "eleven_flash_v2_5": 0.15,
    "eleven_turbo_v2_5": 0.15,
    "eleven_v3": 0.30,
}
ELEVENLABS_DEFAULT_USD_PER_1K = 0.30
_ELEVENLABS_VOICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_ELEVENLABS_MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
XAI_FALLBACK_VOICES = ("eve", "ara", "rex", "sal", "leo")
# Documented on docs.grok.com (read 2026-12-15, speak-easy #55); [confirm]
# against the live GET /v1/tts/voices endpoint when a real call is allowed.
XAI_VOICES = (
    "carina", "zagan", "helix", "orion", "luna", "iris", "altair", "zenith",
    "perseus", "helios", "lux", "kepler", "rigel", "cosmo", "celeste", "ursa",
    "sirius", "lumen", "castor", "naksh", "atlas", "ara", "eve", "leo", "rex", "sal",
)
XAI_DEFAULT_VOICE = "eve"
TTS_PATH = "/tts"
XAI_VOICES_PATH = "/tts/voices"
XAI_VOICES_CACHE_FILE = "xai_voices.json"
XAI_VOICES_TTL_S = 86400                 # refresh provider voice list once a day
XAI_VOICES_TIMEOUT_S = 15.0
XAI_VOICES_MAX_BYTES = 256 << 10
XAI_VOICES_MAX_COUNT = 256
XAI_SPEED_MIN = 0.7
XAI_SPEED_MAX = 1.5
XAI_SPEED_DEFAULT = 1.0
VOICE_TONE_MAX = 200
# Short allowlisted xAI inline & wrapping speech tags (speak-easy #55 V3).
# Any tag outside this set is stripped before synthesis; ALL tags (including
# allowlisted ones) are stripped everywhere else a break's words go.
XAI_INLINE_TAGS = ("pause", "laugh")
XAI_WRAP_TAGS = ("loud", "build-intensity", "fast", "emphasis")
XAI_MAX_TAGS_PER_LINE = 6
_XAI_VOICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_XAI_CUSTOM_VOICE_RE = re.compile(r"^(?=.*\d)[a-z0-9]{8}$")
# An angle tag is known by its name, with or without attributes after it
# (`<emphasis level="strong">`, `<break time="1s"/>`): a tag all the same.
_SPEECH_TAG_TOKEN_RE = re.compile(
    r"<(/?)([a-zA-Z][a-zA-Z0-9_-]{0,31})(?:\s[^<>]{0,80})?/?>|\[([a-zA-Z][a-zA-Z0-9 _-]{0,39})\]"
)
_PUNCT_SPACE_RE = re.compile(r"\s+([,;:!?])|\s+\.(?!\.)")
TEXT_MAX = 2000                          # one spoken line, not a book (the API takes 60,000)
ANSWER_MAX = 16 << 20
TIMEOUT_S = 60.0

# Gemini (speech-generation guide, read 2026-10-28): the 30 prebuilt voices
# and the word Google gives each.
GEMINI_VOICE_NOTES = {
    "Zephyr": "bright", "Puck": "upbeat", "Charon": "informative", "Kore": "firm", "Fenrir": "excitable",
    "Leda": "youthful", "Orus": "firm", "Aoede": "breezy", "Callirrhoe": "easy-going", "Autonoe": "bright",
    "Enceladus": "breathy", "Iapetus": "clear", "Umbriel": "easy-going", "Algieba": "smooth", "Despina": "smooth",
    "Erinome": "clear", "Algenib": "gravelly", "Rasalgethi": "informative", "Laomedeia": "upbeat",
    "Achernar": "soft", "Alnilam": "firm", "Schedar": "even", "Gacrux": "mature", "Pulcherrima": "forward",
    "Achird": "friendly", "Zubenelgenubi": "casual", "Vindemiatrix": "gentle", "Sadachbia": "lively",
    "Sadaltager": "knowledgeable", "Sulafat": "warm",
}
GEMINI_VOICES = tuple(GEMINI_VOICE_NOTES)
GEMINI_DEFAULT_VOICE = "Kore"
GEMINI_TTS_MODEL = "gemini-2.5-flash-preview-tts"
GEMINI_SPEAKERS_MAX = 2                  # multiSpeakerVoiceConfig takes two prebuilt voices a pass
GEMINI_TIMEOUT_S = 300.0                 # a pass is minutes of speech
PCM_RATE = 24000                         # Hz; 16-bit signed little-endian, mono
PCM_WIDTH = 2
PASS_WORDS = 700                         # about 4.7 minutes a pass — inside the 16,384 output tokens
DIALOGUE_WORDS_MAX = 4500                # about half an hour of speech in one file
WORDS_PER_SECOND = 2.5                   # a speaker's pace: 150 words a minute
AUDIO_TOKENS_PER_SECOND = 25             # Gemini counts speech out at 25 tokens a second (pricing page)
# US dollars per million tokens, (text in, audio out) — the pricing page, read
# 2026-10-28 (paid tier, standard); verify before trusting a total.
GEMINI_TTS_PRICES: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash-preview-tts": (0.50, 10.00),
    "gemini-3.8-flash-tts": (0.50, 9.00),
    "gemini-3.8-flash-lite-tts": (0.50, 6.00),
}
PRICE_READ = "2026-10-28"
SPEAKER_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 .'-]{0,31}$")
# The 2.5 and 3.1 TTS previews read a "Name: words" transcript after one line
# that names the conversation; the 3.8+ TTS models speak their text verbatim,
# so there each turn is its own part with speechMetadata.speaker.
_CLASSIC_TTS = re.compile(r"^gemini-(?:2\.|3\.[01]-)")


class VoiceError(RuntimeError):
    """No speech: the engine refused, the key is missing, the house is dark.
    ``billed`` is True when the engine answered (or may have) before it
    failed — that speech may have been charged."""

    def __init__(
        self,
        message: str = "",
        *,
        billed: bool = False,
        status_code: int = 0,
        cap_reached: bool = False,
    ) -> None:
        super().__init__(message)
        self.billed = billed
        self.status_code = int(status_code or 0)
        self.cap_reached = bool(cap_reached)


@dataclass(frozen=True)
class Voice:
    engine: str = DEFAULT_ENGINE
    voice: str = ""
    model: str = ""                      # TTS model override (gemini or elevenlabs)
    speed: Optional[float] = None        # radio.voice.speed (xai: 0.7..1.5, elevenlabs: 0.7..1.2)
    tone: str = ""                       # radio.voice.tone (owner's on-air tone, bounded)
    daily_chars_cap: Optional[int] = None   # elevenlabs daily char cap (None=default 10000, 0=uncapped)
    daily_usd_cap: Optional[float] = None   # optional daily USD cap for elevenlabs
    fallback: str = ""                   # optional fallback file-making engine (xai | gemini)
    fallback_voice: str = ""             # optional voice name on fallback engine
    requested: str = field(default="", compare=False)  # original voice name when rejected/fell back

    @property
    def makes_files(self) -> bool:
        """True when this engine makes audio here (it can go on air)."""
        return self.engine != "device"

    @property
    def suffix(self) -> str:
        """The file this engine makes: ``.mp3`` (xai, elevenlabs), ``.wav`` (gemini), '' (device)."""
        return {"xai": ".mp3", "gemini": ".wav", "elevenlabs": ".mp3"}.get(self.engine, "")


# --------------------------------------------------------------------------- #
#  speech tags, speed, tone, and cached provider voice list (speak-easy #55)
# --------------------------------------------------------------------------- #

def clean_voice_tone(raw: Any) -> str:
    """Sanitize ``radio.voice.tone``: single line, no control chars or unpaired
    surrogates, capped at :data:`VOICE_TONE_MAX` characters."""
    if not isinstance(raw, str):
        return ""
    stripped = "".join(" " if ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in raw)
    return " ".join(stripped.split())[:VOICE_TONE_MAX]


def parse_xai_speed(raw: Any) -> Optional[float]:
    """Parse ``radio.voice.speed`` into ``[XAI_SPEED_MIN, XAI_SPEED_MAX]``
    (0.7..1.5), or ``None`` when unset or invalid."""
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return round(max(XAI_SPEED_MIN, min(XAI_SPEED_MAX, val)), 2)


def _needs_space_join(left: str, right: str) -> bool:
    return bool(left and right and left[-1].isalnum() and right[0].isalnum())


def _tighten_stripped(text: str) -> str:
    collapsed = " ".join(text.split())
    return _PUNCT_SPACE_RE.sub(lambda m: m.group(1) if m.group(1) else ".", collapsed).strip()


def strip_speech_tags(text: Any) -> str:
    """Remove ALL inline (``[pause]``, ``[laugh]``, ``[sigh]``, …) and wrapping
    (``<loud>…</loud>``, ``<emphasis>…</emphasis>``, ``<unknown>…</unknown>``, …)
    speech tags while preserving the spoken words inside wrapping tags.

    Used everywhere a break's words are displayed, logged, stored, or handed to
    an engine that does not understand xAI speech tags (``device``, ``gemini``,
    ``interludes.jsonl``, ``/now``, ``/status``, ``station.log``). Never alters
    plain spoken prose such as worded radio times."""
    s = str(text or "")
    if not s:
        return ""
    out: list[str] = []
    pos = 0
    for m in _SPEECH_TAG_TOKEN_RE.finditer(s):
        if m.start() > pos:
            out.append(s[pos:m.start()])
        is_inline = m.group(3) is not None
        left = out[-1] if out else ""
        right = s[m.end():m.end() + 1]
        if is_inline or _needs_space_join(left, right):
            out.append(" ")
        pos = m.end()
    if pos < len(s):
        out.append(s[pos:])
    return _tighten_stripped("".join(out))


def filter_xai_speech_tags(text: Any, *, max_tags: int = XAI_MAX_TAGS_PER_LINE) -> str:
    """Keep ONLY the short allowlisted xAI speech tags (:data:`XAI_INLINE_TAGS`
    and balanced, non-empty :data:`XAI_WRAP_TAGS`, normalized lowercase, capped
    at *max_tags*) and strip every other tag cleanly. Unclosed, mismatched, or
    empty wrapping tags are stripped so xAI never reads a tag literally."""
    s = str(text or "")
    if not s:
        return ""
    out: list[str] = []
    # Stack entries: (tag_name, index_in_out)
    stack: list[tuple[str, int]] = []
    used_tags = 0
    pos = 0
    for m in _SPEECH_TAG_TOKEN_RE.finditer(s):
        if m.start() > pos:
            out.append(s[pos:m.start()])
        slash, angle_name, bracket_name = m.group(1), m.group(2), m.group(3)
        left = "".join(out)
        right = s[m.end():m.end() + 1]
        if bracket_name is not None:
            tag = " ".join(bracket_name.strip().lower().split())
            if tag in XAI_INLINE_TAGS and used_tags < max_tags:
                if left and not left[-1].isspace():
                    out.append(" ")
                out.append(f"[{tag}]")
                if right and not right.isspace() and right not in ",.;:!?":
                    out.append(" ")
                used_tags += 1
            else:
                out.append(" ")
        else:
            tag = angle_name.lower()
            is_self_closing = m.group(0).endswith("/>")
            if slash:
                if stack and stack[-1][0] == tag:
                    _t, open_idx = stack.pop()
                    inner = "".join(out[open_idx + 1:]).strip()
                    if inner:
                        out.append(f"</{tag}>")
                    else:
                        out[open_idx] = ""
                        out.append(" ")
                elif _needs_space_join(left, right):
                    out.append(" ")
            elif not is_self_closing and tag in XAI_WRAP_TAGS and used_tags < max_tags and all(t != tag for t, _ in stack):
                open_idx = len(out)
                out.append(f"<{tag}>")
                stack.append((tag, open_idx))
                used_tags += 1
            elif _needs_space_join(left, right):
                out.append(" ")
        pos = m.end()
    if pos < len(s):
        out.append(s[pos:])
    # Strip any unclosed opening tags left on the stack
    for _t, open_idx in stack:
        out[open_idx] = " " if open_idx > 0 else ""
    return _tighten_stripped("".join(out))


def xai_voices_cache_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "voices" / XAI_VOICES_CACHE_FILE


def _normalize_voice_ids(raw_ids: Any) -> tuple[str, ...]:
    if not isinstance(raw_ids, (list, tuple)):
        return ()
    seen: set[str] = set()
    out: list[str] = []
    for item in raw_ids:
        vid = ""
        if isinstance(item, str):
            vid = item.strip().lower()
        elif isinstance(item, dict):
            for k in ("voice_id", "id", "name"):
                v = item.get(k)
                if isinstance(v, str) and v.strip():
                    vid = v.strip().lower()
                    break
        if vid and vid not in seen and _XAI_VOICE_ID_RE.fullmatch(vid):
            seen.add(vid)
            out.append(vid)
            if len(out) >= XAI_VOICES_MAX_COUNT:
                break
    return tuple(out)


def parse_xai_voices_response(data: Any) -> tuple[str, ...]:
    """Extract normalized lowercase voice IDs from a ``GET /v1/tts/voices``
    JSON payload (handles ``{"voices": [...]}``, ``{"data": [...]}``, or a bare
    list of strings or objects)."""
    if isinstance(data, list):
        return _normalize_voice_ids(data)
    if isinstance(data, dict):
        for key in ("voices", "data", "items"):
            if isinstance(data.get(key), list):
                return _normalize_voice_ids(data[key])
    return ()


def read_xai_voices_cache(*, now: Optional[float] = None, max_age_s: Optional[float] = None) -> tuple[str, ...]:
    """Read cached xAI voices from ``<config>/voices/xai_voices.json``. Returns
    ``()`` when absent, unreadable, empty, or older than *max_age_s*."""
    path = xai_voices_cache_path()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(doc, dict):
        return ()
    if max_age_s is not None:
        t_now = time.time() if now is None else float(now)
        try:
            fetched_at = float(doc.get("fetched_at") or 0.0)
        except (TypeError, ValueError):
            return ()
        if fetched_at <= 0 or (t_now - fetched_at) > max_age_s:
            return ()
    return _normalize_voice_ids(doc.get("voices"))


def write_xai_voices_cache(voices_list: list[str] | tuple[str, ...], *, now: Optional[float] = None) -> tuple[str, ...]:
    """Atomically persist *voices_list* to ``<config>/voices/xai_voices.json`` (0600)."""
    from xlii.atomicio import write_text_atomic

    clean = _normalize_voice_ids(list(voices_list))
    if not clean:
        return ()
    path = xai_voices_cache_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ts = round(time.time() if now is None else float(now), 1)
    write_text_atomic(path, json.dumps({"fetched_at": ts, "voices": list(clean)}, indent=1) + "\n")
    os.chmod(path, 0o600)
    return clean


def _xai_get_voices(url: str, *, key: str, timeout: float) -> Any:
    import httpx

    from xlii.key_scrub import scrub
    from xlii.power import assert_live

    assert_live(what="speech")
    resp = httpx.get(
        url,
        headers={"Authorization": f"Bearer {key}"},
        timeout=timeout,
        follow_redirects=False,
    )
    if 300 <= resp.status_code < 400:
        raise VoiceError(f"xAI voices list redirected (HTTP {resp.status_code})", status_code=resp.status_code)
    if resp.status_code != 200:
        said = scrub(resp.text[:200].replace("\n", " "), [key])
        raise VoiceError(f"xAI voices list answered HTTP {resp.status_code}: {said}", status_code=resp.status_code)
    if len(resp.content) > XAI_VOICES_MAX_BYTES:
        raise VoiceError("xAI voices list exceeded 256 KiB")
    try:
        return resp.json()
    except ValueError as e:
        raise VoiceError(f"xAI voices list was not JSON: {e}") from None


def refresh_xai_voices(
    *,
    key: str = "",
    base_url: str = "https://api.x.ai/v1",
    cfg: Any = None,
    force: bool = False,
    get: Optional[Callable[..., Any]] = None,
    now: Optional[float] = None,
    on_warn: Optional[Callable[[str], None]] = None,
) -> tuple[str, ...]:
    """Fetch ``GET /v1/tts/voices`` when the on-box cache is missing or past
    :data:`XAI_VOICES_TTL_S` (24 h). Stops cleanly under DARK (via
    ``power.assert_live``) and fails soft to any existing cache or
    :data:`XAI_FALLBACK_VOICES` on any error."""
    if not force:
        fresh = read_xai_voices_cache(now=now, max_age_s=XAI_VOICES_TTL_S)
        if fresh:
            return fresh
    stale = read_xai_voices_cache()
    fallback = stale or XAI_FALLBACK_VOICES
    try:
        tok = key or engine_key("xai", cfg)
    except Exception as e:  # noqa: BLE001 — fail soft to fallback list
        if on_warn is not None:
            on_warn(f"xAI voices refresh skipped: {e}")
        return fallback
    if not tok:
        return fallback
    from xlii.power import assert_live

    try:
        assert_live(what="speech")
        url = base_url.rstrip("/") + XAI_VOICES_PATH
        raw = (get or _xai_get_voices)(url, key=tok, timeout=XAI_VOICES_TIMEOUT_S)
        parsed = parse_xai_voices_response(raw)
    except Exception as e:  # noqa: BLE001 — DARK or network miss never crashes radio
        if on_warn is not None:
            on_warn(f"xAI voices refresh failed ({e}) — using fallback voice list")
        return fallback
    if not parsed:
        if on_warn is not None:
            on_warn("xAI voices refresh returned no voices — using fallback voice list")
        return fallback
    try:
        write_xai_voices_cache(parsed, now=now)
    except OSError:
        pass
    return parsed


def available_xai_voices() -> tuple[str, ...]:
    """The xAI voice list available on this box: the cached provider list from
    ``GET /v1/tts/voices`` when present, else :data:`XAI_VOICES`."""
    cached = read_xai_voices_cache()
    return cached or XAI_VOICES


def gemini_voice(name: Any) -> str:
    """The prebuilt Gemini voice *name* names (any case), '' for none."""
    want = str(name or "").strip().lower()
    return next((v for v in GEMINI_VOICES if v.lower() == want), "")


def parse_elevenlabs_speed(raw: Any) -> Optional[float]:
    """Parse ``radio.voice.speed`` for ElevenLabs into ``[0.7, 1.2]``, or ``None``."""
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return round(max(ELEVENLABS_SPEED_MIN, min(ELEVENLABS_SPEED_MAX, val)), 2)


def _parse_daily_chars_cap(raw: Any, *, default: Optional[int]) -> Optional[int]:
    if raw is None or raw == "" or isinstance(raw, bool):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return default if val < 0 else val


def _parse_daily_usd_cap(raw: Any) -> Optional[float]:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    return round(val, 4)


def _parse_fallback(raw: Any, *, primary: str) -> tuple[str, str]:
    """Parse ``radio.voice.fallback`` (string engine name or ``{engine, voice}``)
    into ``(engine, voice)`` for a valid non-self file-making fallback engine."""
    fb_engine = ""
    fb_voice = ""
    if isinstance(raw, str):
        fb_engine = raw.strip().lower()
    elif isinstance(raw, dict):
        fb_engine = str(raw.get("engine") or "").strip().lower()
        fb_voice = str(raw.get("voice") or "").strip()
    if fb_engine not in ("xai", "gemini") or fb_engine == primary:
        return "", ""
    return fb_engine, fb_voice


def voice_of(raw: Any, *, allowed_xai: Optional[tuple[str, ...] | set[str]] = None) -> Voice:
    """``{"engine": "xai", "voice": "helix", "speed": 1.1, "tone": "..."}`` (or
    junk) → a :class:`Voice`; junk is the default. Unknown xAI voice names fall
    back to ``eve`` with ``Voice.requested`` naming the rejected value so the
    station can log it once."""
    raw = raw if isinstance(raw, dict) else {}
    engine = str(raw.get("engine") or DEFAULT_ENGINE).strip().lower()
    if engine not in ENGINES:
        engine = DEFAULT_ENGINE
    tone = clean_voice_tone(raw.get("tone"))
    fb_engine, fb_voice = _parse_fallback(raw.get("fallback"), primary=engine)
    if engine == "gemini":
        from xlii.gemini_rest import model_ok

        model = str(raw.get("model") or "").strip()
        raw_v = str(raw.get("voice") or "").strip()
        picked = gemini_voice(raw_v)
        req = raw_v if (raw_v and not picked) else ""
        return Voice("gemini", picked or GEMINI_DEFAULT_VOICE,
                     model if model_ok(model) else "", tone=tone,
                     fallback=fb_engine, fallback_voice=fb_voice, requested=req)
    if engine == "xai":
        raw_v = str(raw.get("voice") or "").strip().lower()
        valid = {v.lower() for v in (allowed_xai if allowed_xai is not None else available_xai_voices())}
        speed = parse_xai_speed(raw.get("speed"))
        if not raw_v:
            return Voice("xai", XAI_DEFAULT_VOICE, speed=speed, tone=tone,
                         fallback=fb_engine, fallback_voice=fb_voice)
        if raw_v in valid or _XAI_CUSTOM_VOICE_RE.fullmatch(raw_v):
            return Voice("xai", raw_v, speed=speed, tone=tone,
                         fallback=fb_engine, fallback_voice=fb_voice)
        return Voice("xai", XAI_DEFAULT_VOICE, speed=speed, tone=tone,
                     fallback=fb_engine, fallback_voice=fb_voice, requested=raw_v)
    if engine == "elevenlabs":
        raw_v = str(raw.get("voice") or "").strip()
        picked = raw_v if _ELEVENLABS_VOICE_ID_RE.fullmatch(raw_v) else ""
        req = raw_v if (raw_v and not picked) else ""
        raw_model = str(raw.get("model") or "").strip()
        model = raw_model if _ELEVENLABS_MODEL_ID_RE.fullmatch(raw_model) else ""
        speed = parse_elevenlabs_speed(raw.get("speed"))
        chars_cap = _parse_daily_chars_cap(raw.get("daily_chars_cap"), default=ELEVENLABS_DEFAULT_DAILY_CHARS_CAP)
        usd_cap = _parse_daily_usd_cap(raw.get("daily_usd_cap"))
        return Voice(
            "elevenlabs",
            picked,
            model=model,
            speed=speed,
            tone=tone,
            daily_chars_cap=chars_cap,
            daily_usd_cap=usd_cap,
            fallback=fb_engine,
            fallback_voice=fb_voice,
            requested=req,
        )
    return Voice(engine, "", tone=tone)


def engine_key(engine: str, cfg: Any = None) -> str:
    """The key *engine* speaks on: the gig slot's ``GEMINI_API_KEY`` (vault
    first, environment second) for gemini, the first xAI key pair for xai,
    vault ``elevenlabs`` / ``ELEVENLABS_API_KEY`` (the vault only, never the
    environment) for elevenlabs, '' for device or when there is none. A config or vault
    that cannot be read is a VoiceError with its own words — unreadable is
    not unset. Never printed."""
    if engine == "gemini":
        from xlii.gemini_rest import api_key

        return api_key()
    if engine == "xai":
        try:
            if cfg is None:
                from xlii.config import GlobalConfig

                cfg = GlobalConfig.load()
            pairs = cfg.key_pairs()
        except Exception as e:  # noqa: BLE001 — a sealed vault says so, never "no key"
            raise VoiceError(str(e) or type(e).__name__) from e
        return pairs[0].api_key if pairs else ""
    if engine == "elevenlabs":
        from xlii.vault import Vault

        try:
            v = Vault.unlock(create_if_missing=False)
        except Exception as e:  # noqa: BLE001 — sealed/unreadable vault says so honestly
            raise VoiceError(str(e) or type(e).__name__) from e
        val = ""
        if v is not None:
            # Vault.get takes the namespace alone and answers its dict of names
            got = (v.get(ELEVENLABS_VAULT_NS) or {}).get(ELEVENLABS_KEY_ENV)
            if isinstance(got, str) and got.strip():
                val = got.strip()
        # the vault only: a key in the environment is never read (the owner's yes, speak-easy #70)
        return val
    return ""


# --------------------------------------------------------------------------- #
#  Brain posture gate, daily spend/char caps, and guarded ElevenLabs HTTP (#70)
# --------------------------------------------------------------------------- #

def voice_engine_allowed_by_posture(engine: str, cfg: Any = None) -> tuple[bool, str]:
    """Check whether speech *engine* is allowed under the active brain posture.

    * ``device``: always local, always allowed.
    * ``multi``: all speech engines allowed.
    * ``paranoid`` (always strict) or ``one`` with ``strict=True`` (default):
      ``elevenlabs`` is a third-party speech provider outside the house's
      designated LLM brain, so it is refused fail-closed. ``xai`` and ``gemini``
      are allowed only when they match the designated provider.
    * ``one`` with ``strict=False``: allowed (owner opted out of strict).
    """
    eng = str(engine or DEFAULT_ENGINE).strip().lower()
    if eng == "device":
        return True, ""
    from xlii import brain_posture as bp

    pos = bp.brain_posture()
    if pos == bp.MULTI:
        return True, ""
    if cfg is None:
        try:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001
            cfg = None
    d = bp.current(cfg, pos) if cfg is not None else None
    if pos == bp.ONE and d is not None and not d.strict:
        return True, ""
    if d is None:
        return (
            False,
            f"{eng} speech refused under {pos} brain posture (no designated provider configured)",
        )
    if eng == "elevenlabs":
        if pos == bp.PARANOID:
            return (
                False,
                "ElevenLabs speech refused under paranoid brain posture (third-party speech provider)",
            )
        return (
            False,
            f"ElevenLabs speech refused under strict one-brain posture "
            f"(only designated provider {d.provider!r} is allowed)",
        )
    if eng == "xai":
        from xlii.chat_backend import RESERVED_HOME

        if d.provider == RESERVED_HOME or d.provider.lower() == "xai":
            return True, ""
        return False, f"xAI speech refused under {pos} brain posture (designated provider is {d.provider!r})"
    if eng == "gemini":
        prov_name = d.provider.lower()
        kind = ""
        if cfg is not None:
            rows = (getattr(cfg, "gigwork", None) or {}).get("providers") or {}
            row = rows.get(d.provider) if isinstance(rows, dict) else None
            if isinstance(row, dict):
                kind = str(row.get("kind") or "").strip().lower()
        if prov_name == "gemini" or kind == "gemini_native":
            return True, ""
        return False, f"Gemini speech refused under {pos} brain posture (designated provider is {d.provider!r})"
    return False, f"unknown voice engine {eng!r}"


def check_voice_posture(engine: str, cfg: Any = None) -> None:
    """Raise :class:`VoiceError` (``billed=False``) when *engine* is refused by
    the active brain posture."""
    ok, why = voice_engine_allowed_by_posture(engine, cfg=cfg)
    if not ok:
        raise VoiceError(why, billed=False)


def elevenlabs_cost_usd(chars: int, model: str = "") -> float:
    """Conservative reference cost in USD for *chars* spoken on *model*."""
    n = max(0, int(chars))
    rate = ELEVENLABS_USD_PER_1K_CHARS.get(model or ELEVENLABS_DEFAULT_MODEL, ELEVENLABS_DEFAULT_USD_PER_1K)
    return round((n / 1000.0) * rate, 6)


def elevenlabs_usage_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "voices" / ELEVENLABS_USAGE_FILE


def _utc_day(now: Optional[float] = None) -> str:
    ts = time.time() if now is None else float(now)
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d")


@contextlib.contextmanager
def _elevenlabs_usage_lock():
    path = elevenlabs_usage_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = path.parent / ".elevenlabs_usage.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)


def read_elevenlabs_usage(*, day: Optional[str] = None, now: Optional[float] = None) -> dict[str, Any]:
    """Read today's ElevenLabs usage ``{day, chars, usd_est, calls}``."""
    want_day = day or _utc_day(now)
    try:
        doc = json.loads(elevenlabs_usage_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"day": want_day, "chars": 0, "usd_est": 0.0, "calls": 0}
    if not isinstance(doc, dict) or doc.get("day") != want_day:
        return {"day": want_day, "chars": 0, "usd_est": 0.0, "calls": 0}
    try:
        chars = max(0, int(doc.get("chars") or 0))
    except (TypeError, ValueError):
        chars = 0
    try:
        usd_est = max(0.0, float(doc.get("usd_est") or 0.0))
        if not math.isfinite(usd_est):
            usd_est = 0.0
    except (TypeError, ValueError):
        usd_est = 0.0
    try:
        calls = max(0, int(doc.get("calls") or 0))
    except (TypeError, ValueError):
        calls = 0
    return {"day": want_day, "chars": chars, "usd_est": round(usd_est, 6), "calls": calls}


def _check_elevenlabs_caps(
    chars: int,
    *,
    model: str,
    chars_cap: Optional[int],
    usd_cap: Optional[float],
    now: Optional[float] = None,
) -> None:
    """Refuse BEFORE sending if adding *chars* would exceed the daily char or USD cap,
    or if a cap is set and today's count cannot be written: a cap that cannot count
    does not stop."""
    capped = bool((chars_cap is not None and chars_cap > 0) or (usd_cap is not None and usd_cap > 0))
    if not capped:
        return
    est_usd = elevenlabs_cost_usd(chars, model)
    try:
        with _elevenlabs_usage_lock():
            cur = read_elevenlabs_usage(now=now)
            if chars_cap is not None and chars_cap > 0 and (cur["chars"] + chars) > chars_cap:
                raise VoiceError(
                    f"ElevenLabs daily character cap reached ({cur['chars']} + {chars} > {chars_cap} chars today)",
                    billed=False,
                    cap_reached=True,
                )
            if usd_cap is not None and usd_cap > 0 and (cur["usd_est"] + est_usd) > (usd_cap + 1e-9):
                raise VoiceError(
                    f"ElevenLabs daily spend cap reached (${cur['usd_est']:.4f} + ${est_usd:.4f} > ${usd_cap:.2f} today)",
                    billed=False,
                    cap_reached=True,
                )
            from xlii.atomicio import write_text_atomic

            path = elevenlabs_usage_path()
            write_text_atomic(path, json.dumps(cur, indent=1) + "\n")
            os.chmod(path, 0o600)
    except OSError as e:
        raise VoiceError(
            f"ElevenLabs daily count cannot be written ({e.strerror or type(e).__name__}): nothing sent",
            billed=False,
        ) from None


def _record_elevenlabs_usage(chars: int, *, model: str, now: Optional[float] = None) -> dict[str, Any]:
    """Atomically record *chars* spoken on ElevenLabs for today's UTC day (0600)."""
    from xlii.atomicio import write_text_atomic

    est_usd = elevenlabs_cost_usd(chars, model)
    with _elevenlabs_usage_lock():
        cur = read_elevenlabs_usage(now=now)
        updated = {
            "day": cur["day"],
            "chars": cur["chars"] + max(0, int(chars)),
            "usd_est": round(cur["usd_est"] + est_usd, 6),
            "calls": cur["calls"] + 1,
        }
        path = elevenlabs_usage_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(updated, indent=1) + "\n")
        os.chmod(path, 0o600)
        return updated


def _elevenlabs_request(
    url: str,
    *,
    method: str = "GET",
    key: str,
    body: Optional[dict[str, Any]] = None,
    accept: str = "application/json",
    timeout: float = TIMEOUT_S,
    max_bytes: int = ANSWER_MAX,
) -> bytes:
    """Guarded HTTP request to ElevenLabs through :mod:`xlii.url_safe`:
    checks DARK, validates host, enforces one wall-clock deadline and byte cap,
    refuses all 3xx redirects so ``xi-api-key`` is never forwarded, and scrubs
    the key from every error message."""
    from xlii.key_scrub import scrub
    from xlii.power import assert_live
    from xlii.url_safe import ResponseTooLargeError, deadline_http_handlers, read_bounded, validate_url_host

    assert_live(what="speech")
    host_err = validate_url_host(url)
    if host_err:
        raise VoiceError(f"ElevenLabs request blocked: {host_err}", billed=False)

    if not (key.isascii() and key.isprintable()):
        # http.client quotes a header value it refuses in its own error: the key must never reach one
        raise VoiceError(
            "the ElevenLabs key holds a character no key has (a line break?) — store it again: "
            "xlii auth set elevenlabs ELEVENLABS_API_KEY",
            billed=False,
        )
    deadline = time.monotonic() + float(timeout)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "xi-api-key": key,
        "Accept": accept,
        "User-Agent": "xlii/voices",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=payload, headers=headers, method=method)

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            if fp is not None:
                with contextlib.suppress(OSError):
                    fp.close()
            raise VoiceError(f"ElevenLabs redirected (HTTP {code})", billed=False, status_code=code)

    http_h, https_h = deadline_http_handlers(deadline)
    opener = urllib.request.build_opener(http_h, https_h, _NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return read_bounded(resp, max_bytes=max_bytes, deadline=deadline)
    except VoiceError:
        raise
    except urllib.error.HTTPError as e:
        raw_err = b""
        try:
            raw_err = e.read(4096) or b""
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                e.close()
        said = scrub(raw_err.decode("utf-8", errors="replace")[:200].replace("\n", " "), [key])
        raise VoiceError(
            f"ElevenLabs answered HTTP {e.code}: {said}",
            billed=(method == "POST" and e.code >= 500),
            status_code=e.code,
        ) from None
    except ResponseTooLargeError as e:
        raise VoiceError(f"ElevenLabs response exceeded limit: {e}", billed=(method == "POST")) from None
    except TimeoutError as e:
        raise VoiceError(f"ElevenLabs request timed out: {e}", billed=(method == "POST")) from None
    except urllib.error.URLError as e:
        msg = scrub(str(getattr(e, "reason", e)), [key])
        raise VoiceError(f"ElevenLabs request failed: {msg}", billed=False) from None
    except http.client.HTTPException as e:
        # the answer began and broke off (an IncompleteRead, a bad status line): the words were sent
        raise VoiceError(
            f"ElevenLabs answer broke off ({type(e).__name__})", billed=(method == "POST")
        ) from None
    except OSError as e:
        msg = scrub(str(e), [key])
        raise VoiceError(f"ElevenLabs request failed: {msg}", billed=(method == "POST")) from None


def _elevenlabs_post(url: str, *, key: str, body: dict[str, Any], timeout: float) -> bytes:
    return _elevenlabs_request(
        url,
        method="POST",
        key=key,
        body=body,
        accept="audio/mpeg",
        timeout=timeout,
        max_bytes=ANSWER_MAX,
    )


def _elevenlabs_get_voices(url: str, *, key: str, timeout: float) -> Any:
    raw = _elevenlabs_request(
        url,
        method="GET",
        key=key,
        body=None,
        accept="application/json",
        timeout=timeout,
        max_bytes=ELEVENLABS_VOICES_MAX_BYTES,
    )
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise VoiceError(f"ElevenLabs voices list was not JSON: {e}") from None


def elevenlabs_voices_cache_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "voices" / ELEVENLABS_VOICES_CACHE_FILE


def parse_elevenlabs_voices_response(data: Any) -> tuple[dict[str, str], ...]:
    """Extract sanitized ``[{voice_id, name, category}]`` entries from a
    ``GET /v1/voices`` JSON response."""
    items = data.get("voices") if isinstance(data, dict) else (data if isinstance(data, list) else None)
    if not isinstance(items, list):
        return ()
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        vid = str(item.get("voice_id") or item.get("id") or "").strip()
        if not vid or vid in seen or not _ELEVENLABS_VOICE_ID_RE.fullmatch(vid):
            continue
        name = " ".join(str(item.get("name") or "").split())[:64]
        cat = " ".join(str(item.get("category") or "").split())[:32]
        seen.add(vid)
        out.append({"voice_id": vid, "name": name or vid, "category": cat})
        if len(out) >= ELEVENLABS_VOICES_MAX_COUNT:
            break
    return tuple(out)


def read_elevenlabs_voices_cache(
    *,
    now: Optional[float] = None,
    max_age_s: Optional[float] = None,
) -> tuple[dict[str, str], ...]:
    """Read cached ElevenLabs account voices from ``<config>/voices/elevenlabs_voices.json``."""
    try:
        doc = json.loads(elevenlabs_voices_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(doc, dict):
        return ()
    if max_age_s is not None:
        t_now = time.time() if now is None else float(now)
        try:
            fetched_at = float(doc.get("fetched_at") or 0.0)
        except (TypeError, ValueError):
            return ()
        if fetched_at <= 0 or (t_now - fetched_at) > max_age_s:
            return ()
    return parse_elevenlabs_voices_response(doc)


def write_elevenlabs_voices_cache(
    voices_list: list[dict[str, str]] | tuple[dict[str, str], ...],
    *,
    now: Optional[float] = None,
) -> tuple[dict[str, str], ...]:
    """Atomically persist *voices_list* to ``<config>/voices/elevenlabs_voices.json`` (0600)."""
    from xlii.atomicio import write_text_atomic

    clean = parse_elevenlabs_voices_response(list(voices_list))
    if not clean:
        return ()
    path = elevenlabs_voices_cache_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ts = round(time.time() if now is None else float(now), 1)
    write_text_atomic(path, json.dumps({"fetched_at": ts, "voices": list(clean)}, indent=1) + "\n")
    os.chmod(path, 0o600)
    return clean


def list_elevenlabs_voices(
    *,
    key: str = "",
    base_url: str = ELEVENLABS_BASE_URL,
    cfg: Any = None,
    get: Optional[Callable[..., Any]] = None,
    now: Optional[float] = None,
) -> tuple[dict[str, str], ...]:
    """Fetch ``GET /v1/voices`` for the owner's ElevenLabs account (strictly
    honoring DARK and brain posture), persist the cache, and return the voice
    records. Raises :class:`VoiceError` on any refusal or failure."""
    from xlii.power import assert_live

    assert_live(what="speech")
    check_voice_posture("elevenlabs", cfg=cfg)
    tok = key or engine_key("elevenlabs", cfg)
    if not tok:
        raise VoiceError(
            "no ELEVENLABS_API_KEY here — store it: xlii auth set elevenlabs ELEVENLABS_API_KEY",
            billed=False,
        )
    url = base_url.rstrip("/") + "/voices"
    raw = (get or _elevenlabs_get_voices)(url, key=tok, timeout=ELEVENLABS_VOICES_TIMEOUT_S)
    parsed = parse_elevenlabs_voices_response(raw)
    if parsed:
        with contextlib.suppress(OSError):
            write_elevenlabs_voices_cache(parsed, now=now)
    return parsed


def refresh_elevenlabs_voices(
    *,
    key: str = "",
    base_url: str = ELEVENLABS_BASE_URL,
    cfg: Any = None,
    force: bool = False,
    get: Optional[Callable[..., Any]] = None,
    now: Optional[float] = None,
    on_warn: Optional[Callable[[str], None]] = None,
) -> tuple[dict[str, str], ...]:
    """Fail-soft cached refresh of ``GET /v1/voices`` (24 h TTL). Stops cleanly
    under DARK or strict brain posture and falls back to any existing cache."""
    if not force:
        fresh = read_elevenlabs_voices_cache(now=now, max_age_s=ELEVENLABS_VOICES_TTL_S)
        if fresh:
            return fresh
    stale = read_elevenlabs_voices_cache()
    try:
        return list_elevenlabs_voices(key=key, base_url=base_url, cfg=cfg, get=get, now=now)
    except Exception as e:  # noqa: BLE001 — DARK, posture, or network miss never crashes radio
        if on_warn is not None:
            on_warn(f"ElevenLabs voices refresh skipped: {e}")
        return stale


def _xai_post(url: str, *, key: str, body: dict, timeout: float) -> bytes:
    import httpx

    from xlii.key_scrub import scrub
    from xlii.power import assert_live

    assert_live(what="speech")
    resp = httpx.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json=body, timeout=timeout, follow_redirects=False)
    if resp.status_code != 200:
        said = scrub(resp.text[:200].replace("\n", " "), [key])
        raise VoiceError(f"xAI text-to-speech answered HTTP {resp.status_code}: {said}", status_code=resp.status_code)
    data = resp.content
    if len(data) > ANSWER_MAX:
        raise VoiceError("the speech came back over 16 MiB")
    return data


def _write_new(dest: Path, data: bytes) -> Path:
    """*data* as a NEW file at *dest* (0600, never over a file, never through a link)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return dest


def _xai_synthesize_soft(
    post_fn: Callable[..., bytes],
    url: str,
    *,
    key: str,
    body: dict[str, Any],
    timeout: float,
    on_warn: Optional[Callable[[str], None]] = None,
) -> bytes:
    """POST ``/v1/tts`` with soft fallbacks for unconfirmed provider fields:
    if HTTP 400/422 refuses ``speed``, drop ``speed`` and retry once; if HTTP
    400/404/422 refuses a non-default ``voice_id``, fall back to ``eve`` once.
    Never retries auth/quota/5xx errors."""
    from xlii.power import assert_live

    cur = dict(body)
    try:
        return post_fn(url, key=key, body=cur, timeout=timeout)
    except VoiceError as e:
        if e.status_code not in (400, 404, 422):
            raise
        if "speed" in cur and e.status_code in (400, 422):
            dropped = cur.pop("speed")
            if on_warn is not None:
                on_warn(f"xAI TTS refused speed={dropped} (HTTP {e.status_code}) — retrying without speed")
            assert_live(what="speech")
            try:
                return post_fn(url, key=key, body=cur, timeout=timeout)
            except VoiceError as e2:
                if e2.status_code not in (400, 404, 422) or cur.get("voice_id") == XAI_DEFAULT_VOICE:
                    raise
                e = e2
        if cur.get("voice_id") != XAI_DEFAULT_VOICE:
            bad = cur["voice_id"]
            cur["voice_id"] = XAI_DEFAULT_VOICE
            if on_warn is not None:
                on_warn(f"xAI TTS refused voice {bad!r} (HTTP {e.status_code}) — falling back to {XAI_DEFAULT_VOICE}")
            assert_live(what="speech")
            return post_fn(url, key=key, body=cur, timeout=timeout)
        raise


def _elevenlabs_synthesize_soft(
    post_fn: Callable[..., bytes],
    url: str,
    *,
    key: str,
    body: dict[str, Any],
    timeout: float,
    on_warn: Optional[Callable[[str], None]] = None,
) -> bytes:
    """POST ``/v1/text-to-speech/<voice_id>`` with one soft retry dropping
    ``voice_settings.speed`` if HTTP 400/422 refuses it. Never retries auth,
    quota, or 5xx errors."""
    from xlii.power import assert_live

    cur = dict(body)
    try:
        return post_fn(url, key=key, body=cur, timeout=timeout)
    except VoiceError as e:
        vs = cur.get("voice_settings")
        if e.status_code in (400, 422) and isinstance(vs, dict) and "speed" in vs:
            dropped = vs["speed"]
            next_vs = {k: v for k, v in vs.items() if k != "speed"}
            if next_vs:
                cur["voice_settings"] = next_vs
            else:
                cur.pop("voice_settings", None)
            if on_warn is not None:
                on_warn(f"ElevenLabs refused speed={dropped} (HTTP {e.status_code}) — retrying without speed")
            assert_live(what="speech")
            return post_fn(url, key=key, body=cur, timeout=timeout)
        raise


def synthesize(text: str, dest: Path, *, voice: Voice, language: str = "en", key: str = "",
               base_url: str = "https://api.x.ai/v1", elevenlabs_base_url: str = ELEVENLABS_BASE_URL,
               post: Optional[Callable[..., bytes]] = None,
               on_warn: Optional[Callable[[str], None]] = None,
               cfg: Any = None, now: Optional[float] = None) -> Path:
    """Speak *text* into a NEW file at *dest* on *voice*'s engine — an MP3 on
    xai or elevenlabs, a WAV on gemini (*key* is that engine's key; *post* the
    HTTP transport). On ``xai``, allowlisted speech tags are passed and all
    others stripped; on ``gemini`` and ``elevenlabs``, all speech tags are
    stripped so none is ever spoken as words."""
    words = " ".join(str(text or "").split())[:TEXT_MAX]
    if not words:
        raise VoiceError("nothing to say")
    if not voice.makes_files:
        raise VoiceError("the device voice speaks on the listener's device; it makes no file "
                         "(radio.voice.engine xai, gemini, or elevenlabs makes one)")
    if voice.engine == "xai":
        spoken = filter_xai_speech_tags(words)[:TEXT_MAX]
        if not strip_speech_tags(spoken):
            raise VoiceError("nothing to say")
        if not key:
            raise VoiceError("no xAI key here for text-to-speech")
        from xlii.power import assert_live

        assert_live(what="speech")
        body: dict[str, Any] = {
            "text": spoken,
            "voice_id": voice.voice or XAI_DEFAULT_VOICE,
            "language": language or "auto",
            "output_format": {"codec": "mp3", "sample_rate": 44100, "bit_rate": 128000},
        }
        if voice.speed is not None:
            body["speed"] = voice.speed
        data = _xai_synthesize_soft(
            post or _xai_post, base_url.rstrip("/") + TTS_PATH,
            key=key, body=body, timeout=TIMEOUT_S, on_warn=on_warn,
        )
        if not data:
            raise VoiceError("xAI text-to-speech sent no audio")
        return _write_new(dest, data)
    if voice.engine == "gemini":
        plain = strip_speech_tags(words)[:TEXT_MAX]
        if not plain:
            raise VoiceError("nothing to say")
        name = gemini_voice(voice.voice) or GEMINI_DEFAULT_VOICE
        return _gemini_file([("", plain)], {"": name}, dest, model=voice.model, key=key)
    if voice.engine == "elevenlabs":
        plain = strip_speech_tags(words)[:TEXT_MAX]
        if not plain:
            raise VoiceError("nothing to say")
        vid = (voice.voice or "").strip()
        if not vid or not _ELEVENLABS_VOICE_ID_RE.fullmatch(vid):
            raise VoiceError(
                "no valid ElevenLabs voice id set — set radio.voice.voice to an account voice id "
                "(list yours with `python -m xlii.voices list --engine elevenlabs`)",
                billed=False,
            )
        if not key:
            raise VoiceError(
                "no ELEVENLABS_API_KEY here for text-to-speech — store it: "
                "xlii auth set elevenlabs ELEVENLABS_API_KEY",
                billed=False,
            )
        from xlii.power import assert_live

        assert_live(what="speech")
        check_voice_posture("elevenlabs", cfg=cfg)
        model = voice.model or ELEVENLABS_DEFAULT_MODEL
        chars_cap = (
            ELEVENLABS_DEFAULT_DAILY_CHARS_CAP
            if voice.daily_chars_cap is None
            else voice.daily_chars_cap
        )
        _check_elevenlabs_caps(
            len(plain),
            model=model,
            chars_cap=chars_cap,
            usd_cap=voice.daily_usd_cap,
            now=now,
        )
        url = (
            f"{elevenlabs_base_url.rstrip('/')}/text-to-speech/"
            f"{urllib.parse.quote(vid, safe='')}?output_format={ELEVENLABS_OUTPUT_FORMAT}"
        )
        body = {"text": plain, "model_id": model}
        if voice.speed is not None:
            body["voice_settings"] = {"speed": voice.speed}
        try:
            data = _elevenlabs_synthesize_soft(
                post or _elevenlabs_post,
                url,
                key=key,
                body=body,
                timeout=TIMEOUT_S,
                on_warn=on_warn,
            )
        except VoiceError as e:
            if e.billed:
                with contextlib.suppress(OSError):
                    _record_elevenlabs_usage(len(plain), model=model, now=now)
            raise
        # the answer is paid for whether or not its file can be written: count it first
        with contextlib.suppress(OSError):
            _record_elevenlabs_usage(len(plain), model=model, now=now)
        if not data:
            raise VoiceError("ElevenLabs text-to-speech sent no audio", billed=True)
        return _write_new(dest, data)
    raise VoiceError(f"no engine {voice.engine!r}")


def speak_with_fallback(
    text: str,
    dest: Path,
    *,
    voice: Voice,
    cfg: Any = None,
    base_url: str = "https://api.x.ai/v1",
    elevenlabs_base_url: str = ELEVENLABS_BASE_URL,
    on_warn: Optional[Callable[[str], None]] = None,
    post: Optional[Callable[..., bytes]] = None,
    now: Optional[float] = None,
) -> Path:
    """Speak *text* on *voice*'s engine; if it fails (e.g. daily cap, posture,
    or HTTP error) and ``voice.fallback`` names another file-making engine
    permitted under the active brain posture, fall back to it cleanly and log
    the switch via *on_warn*. Otherwise raise so the caller skips the break."""
    def _call(v: Voice, dst: Path, k: str, *, use_post: bool) -> Path:
        kw: dict[str, Any] = {"voice": v, "key": k, "base_url": base_url}
        if on_warn is not None:
            kw["on_warn"] = on_warn
        if use_post and post is not None:
            kw["post"] = post
        if now is not None:
            kw["now"] = now
        if v.engine == "elevenlabs":
            if elevenlabs_base_url != ELEVENLABS_BASE_URL:
                kw["elevenlabs_base_url"] = elevenlabs_base_url
            if cfg is not None:
                kw["cfg"] = cfg
        return synthesize(text, dst, **kw)

    try:
        key = engine_key(voice.engine, cfg)
        return _call(voice, dest, key, use_post=True)
    except VoiceError as primary_err:
        fb = (voice.fallback or "").strip().lower()
        if not fb or fb == voice.engine or fb not in ("xai", "gemini"):
            raise
        allowed, why = voice_engine_allowed_by_posture(fb, cfg=cfg)
        if not allowed:
            if on_warn is not None:
                on_warn(f"radio.voice: {voice.engine} failed ({primary_err}); fallback {fb} refused ({why})")
            raise VoiceError(
                f"{primary_err} (fallback {fb} refused: {why})",
                billed=primary_err.billed,
                cap_reached=primary_err.cap_reached,
            ) from None
        fb_voice = voice_of({"engine": fb, "voice": voice.fallback_voice, "tone": voice.tone})
        fb_dest = dest.with_suffix(fb_voice.suffix) if fb_voice.suffix else dest
        if on_warn is not None:
            on_warn(
                f"radio.voice: {voice.engine} unavailable ({primary_err}) — "
                f"falling back to {fb_voice.engine} ({fb_voice.voice})"
            )
        fb_key = engine_key(fb_voice.engine, cfg)
        return _call(fb_voice, fb_dest, fb_key, use_post=False)


def _can_speak_engine(
    voice: Voice,
    *,
    chars: int = 1,
    cfg: Any = None,
    now: Optional[float] = None,
) -> tuple[bool, str]:
    """Zero-network readiness check for a single file-making speech engine."""
    if not voice.makes_files:
        return (
            False,
            f"radio.voice.engine is {voice.engine!r} "
            "(set radio.voice.engine to xai, gemini, or elevenlabs for on-air breaks)",
        )
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what="speech")
    except HouseDark as e:
        return False, str(e)

    if voice.engine == "elevenlabs":
        # the speech path asks the posture of elevenlabs alone (check_voice_posture);
        # xai and gemini are asked it only as a fallback (can_speak, speak_with_fallback)
        allowed, why = voice_engine_allowed_by_posture(voice.engine, cfg=cfg)
        if not allowed:
            return False, why
        vid = (voice.voice or "").strip()
        if not vid or not _ELEVENLABS_VOICE_ID_RE.fullmatch(vid):
            return (
                False,
                "no valid ElevenLabs voice id set — set radio.voice.voice to an account voice id "
                "(list yours with `python -m xlii.voices list --engine elevenlabs`)",
            )
        try:
            key = engine_key("elevenlabs", cfg)
        except VoiceError as e:
            return False, str(e)
        if not key:
            return (
                False,
                "no ELEVENLABS_API_KEY here for text-to-speech — store it: "
                "xlii auth set elevenlabs ELEVENLABS_API_KEY",
            )
        if not (key.isascii() and key.isprintable()):
            return (
                False,
                "the ElevenLabs key holds a character no key has (a line break?) — store it again: "
                "xlii auth set elevenlabs ELEVENLABS_API_KEY",
            )
        model = voice.model or ELEVENLABS_DEFAULT_MODEL
        chars_cap = (
            ELEVENLABS_DEFAULT_DAILY_CHARS_CAP
            if voice.daily_chars_cap is None
            else voice.daily_chars_cap
        )
        try:
            _check_elevenlabs_caps(
                max(1, int(chars)),
                model=model,
                chars_cap=chars_cap,
                usd_cap=voice.daily_usd_cap,
                now=now,
            )
        except VoiceError as e:
            return False, str(e)
        return True, ""

    if voice.engine == "xai":
        try:
            key = engine_key("xai", cfg)
        except VoiceError as e:
            return False, str(e)
        if not key:
            return False, "no xAI key here for text-to-speech"
        return True, ""

    if voice.engine == "gemini":
        try:
            key = engine_key("gemini", cfg)
        except VoiceError as e:
            return False, str(e)
        if not key:
            return False, "no GEMINI_API_KEY here for text-to-speech"
        return True, ""

    return False, f"no engine {voice.engine!r}"


def can_speak(
    voice: Voice,
    *,
    chars: int = 1,
    cfg: Any = None,
    now: Optional[float] = None,
) -> tuple[bool, str]:
    """Ask the voice whether it (or its configured fallback) can speak right now,
    with ZERO network calls — used by the radio station before spending a DJ
    brain turn on an interlude (speak-easy #70).

    Checks DARK, brain posture, key presence (vault-only for ElevenLabs),
    valid ElevenLabs voice id, daily char/USD caps, and usage-file writability.
    Returns ``(True, "")`` when either the primary engine or a valid fallback
    engine can speak; otherwise ``(False, reason)``."""
    ok, why = _can_speak_engine(voice, chars=chars, cfg=cfg, now=now)
    if ok:
        return True, ""
    fb = (voice.fallback or "").strip().lower()
    if not fb or fb == voice.engine or fb not in ("xai", "gemini"):
        return False, why
    fb_allowed, fb_why = voice_engine_allowed_by_posture(fb, cfg=cfg)
    if not fb_allowed:
        return False, f"{why} (fallback {fb}: {fb_why})"
    fb_voice = voice_of({"engine": fb, "voice": voice.fallback_voice, "tone": voice.tone})
    fb_ok, fb_why = _can_speak_engine(fb_voice, chars=chars, cfg=cfg, now=now)
    if fb_ok:
        return True, ""
    return False, f"{why} (fallback {fb}: {fb_why})"


# --------------------------------------------------------------------------- #
#  the Gemini engine — one voice or two, a pass at a time, one WAV
# --------------------------------------------------------------------------- #

def wav_bytes(pcm: bytes, rate: int = PCM_RATE) -> bytes:
    """16-bit mono PCM at *rate* as a whole RIFF WAV."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(PCM_WIDTH)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - (len(pcm) % PCM_WIDTH)])
    return buf.getvalue()


def _rate_of(mime: str) -> int:
    m = re.search(r"rate=(\d{4,6})", mime)
    return int(m.group(1)) if m else PCM_RATE


def audio_of(answer: Any) -> tuple[bytes, int]:
    """``(pcm, rate)`` from a Gemini TTS answer: every audio ``inlineData``
    part, raw L16/PCM (its ``rate=`` read from the MIME type, 24 kHz when
    unsaid) or a RIFF WAV read open; anything else is a VoiceError."""
    from xlii.gemini_rest import answer_parts, stop_reason

    pcm = bytearray()
    rate = 0
    for part in answer_parts(answer):
        inline = part.get("inlineData") or part.get("inline_data")
        if not isinstance(inline, dict):
            continue
        mime = str(inline.get("mimeType") or inline.get("mime_type") or "").lower()
        try:
            raw = base64.b64decode(str(inline.get("data") or ""), validate=True)
        except ValueError:
            raise VoiceError("Gemini's audio was not base64") from None
        if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            try:
                with wave.open(io.BytesIO(raw), "rb") as w:
                    if w.getnchannels() != 1 or w.getsampwidth() != PCM_WIDTH:
                        raise VoiceError(f"Gemini's WAV is {w.getnchannels()} channel(s) of "
                                         f"{8 * w.getsampwidth()}-bit audio, not 16-bit mono")
                    got, part_rate = w.readframes(w.getnframes()), w.getframerate()
            except (wave.Error, EOFError) as e:
                raise VoiceError(f"Gemini's WAV did not read: {e}") from None
        elif mime.startswith(("audio/l16", "audio/pcm")):
            got, part_rate = raw, _rate_of(mime)
        else:
            raise VoiceError(f"Gemini answered {mime or 'audio of no type'}, not PCM or WAV")
        if rate and part_rate != rate:
            raise VoiceError(f"Gemini's audio changed rate mid-answer ({rate} → {part_rate} Hz)")
        rate = part_rate
        pcm += got
    if not pcm:
        why = stop_reason(answer)
        raise VoiceError("Gemini text-to-speech sent no audio" + (f": {why}" if why else ""))
    return bytes(pcm), rate or PCM_RATE


def tts_body(turns: list[tuple[str, str]], voices: dict[str, str], model: str) -> dict:
    """The ``generateContent`` body for one pass: one voice
    (``voiceConfig``) or two named speakers (``multiSpeakerVoiceConfig``,
    each turn labelled with its speaker's name)."""
    def _voice(name: str) -> dict:
        return {"prebuiltVoiceConfig": {"voiceName": name}}

    multi = len(voices) > 1
    if multi:
        speech: dict[str, Any] = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": who, "voiceConfig": _voice(v)} for who, v in voices.items()]}}
    else:
        speech = {"voiceConfig": _voice(next(iter(voices.values())))}
    if not multi:
        parts: list[dict] = [{"text": " ".join(w for _who, w in turns)}]
    elif _CLASSIC_TTS.match(model):
        a, b = list(voices)
        lines = "\n".join(f"{who}: {w}" for who, w in turns)
        parts = [{"text": f"TTS the following conversation between {a} and {b}:\n{lines}"}]
    else:
        parts = [{"text": w, "speechMetadata": {"speaker": who}} for who, w in turns]
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech}}


def _split_long(words: str, limit: int) -> list[str]:
    """One turn longer than a pass, cut at sentence ends (at word ends when a
    sentence alone is longer)."""
    out: list[str] = []
    cur: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", words):
        toks = sentence.split()
        while len(toks) > limit:
            if cur:
                out.append(" ".join(cur))
                cur = []
            out.append(" ".join(toks[:limit]))
            toks = toks[limit:]
        if len(cur) + len(toks) > limit and cur:
            out.append(" ".join(cur))
            cur = []
        cur.extend(toks)
    if cur:
        out.append(" ".join(cur))
    return out


def passes(turns: list[tuple[str, str]], limit: int = PASS_WORDS) -> list[list[tuple[str, str]]]:
    """*turns* in passes of at most *limit* words, cut at turn ends."""
    out: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    n = 0
    for who, words in turns:
        for piece in _split_long(words, limit):
            size = len(piece.split())
            if cur and n + size > limit:
                out.append(cur)
                cur, n = [], 0
            cur.append((who, piece))
            n += size
    if cur:
        out.append(cur)
    return out


def _gemini_file(turns: list[tuple[str, str]], voices: dict[str, str], dest: Path, *, model: str,
                 key: str) -> Path:
    from xlii.gemini_rest import GeminiRestError, generate

    if not key:
        raise VoiceError("no GEMINI_API_KEY here for text-to-speech — store it: xlii auth set gig GEMINI_API_KEY")
    model = model or GEMINI_TTS_MODEL
    pcm = bytearray()
    rate = 0
    chunks = passes(turns)
    for i, chunk in enumerate(chunks, 1):
        made = (f" — {'pass 1' if i == 2 else f'passes 1 to {i - 1}'} of {len(chunks)} spoke (and may have been "
                "billed); nothing was written") if i > 1 else ""
        try:
            answer = generate(model, tts_body(chunk, voices, model), key=key, timeout=GEMINI_TIMEOUT_S,
                              what="speech")
        except GeminiRestError as e:
            raise VoiceError(f"Gemini text-to-speech, pass {i} of {len(chunks)}: {e}{made}",
                             billed=i > 1 or e.maybe_sent) from None
        try:
            got, got_rate = audio_of(answer)
        except VoiceError as e:                 # Google answered, with no speech this file keeps
            raise VoiceError(f"Gemini text-to-speech, pass {i} of {len(chunks)}: {e}{made}", billed=True) from None
        if rate and got_rate != rate:
            raise VoiceError(f"Gemini's passes came back at {rate} and {got_rate} Hz — nothing was written",
                             billed=True)
        rate = got_rate
        pcm += got
    return _write_new(dest, wav_bytes(bytes(pcm), rate or PCM_RATE))


_FENCE_LINE = re.compile(r"^(```|~~~)[A-Za-z0-9_+.-]*$")
_CUE_LINE = re.compile(r"^(\[[^\[\]]*\]|\([^()]*\))$")      # [Music], (Both laugh): a cue, not words


def parse_script(text: str, hosts: list[str], *,
                 lead: Optional[list[tuple[int, str]]] = None) -> list[tuple[str, str]]:
    """A two-host script → its turns, ``[(host, words)]``. A line is a turn
    when it starts with a host's name and a colon (any case; markdown bold
    or a list mark around the name is read through); a line that is not
    continues the turn before it; a heading (``#``), a rule (``---``), a
    code fence (```` ``` ````, with or without a language), a line that is
    only a bracketed cue (``[Music]``, ``(Both laugh)``) or a blank line is
    not spoken. Text before the first turn is a VoiceError — or, when *lead*
    is a list, is left out and kept there as ``(line number, text)`` (a
    seat's reply that opens with "Here is the script:")."""
    names = {h.lower(): h for h in hosts}
    turn = re.compile(r"^[\s*_>\-]*([^:*_\n]{1,40}?)[\s*_]*:[\s*_]*(.*)$")
    out: list[tuple[str, str]] = []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#") or set(s) <= set("-—=*_") or _FENCE_LINE.match(s) or _CUE_LINE.match(s):
            continue
        m = turn.match(s)
        who = names.get(m.group(1).strip().lower()) if m else None
        if who:
            words = " ".join(m.group(2).replace("**", "").split())
            if words:
                out.append((who, words))
            elif not out or out[-1][0] != who:
                out.append((who, ""))
            continue
        if not out:
            if lead is not None:
                lead.append((n, s))
                continue
            raise VoiceError(f"line {n} is not a turn — every turn starts with {' or '.join(hosts)} and a colon: "
                             f"{s[:80]!r}")
        who, words = out[-1]
        out[-1] = (who, f"{words} {' '.join(s.split())}".strip())
    turns = [(w, t) for w, t in out if t]
    if not turns:
        raise VoiceError("the script has no turns")
    return turns


def check_hosts(voices: dict[str, str]) -> dict[str, str]:
    """``{host: prebuilt voice}`` checked: one or two distinct names, each a
    known Gemini voice (canonical case)."""
    if not voices or len(voices) > GEMINI_SPEAKERS_MAX:
        raise VoiceError(f"a script has one or {GEMINI_SPEAKERS_MAX} hosts, got {len(voices)}")
    out: dict[str, str] = {}
    for who, v in voices.items():
        who = " ".join(str(who or "").split())
        if not SPEAKER_NAME.fullmatch(who):
            raise VoiceError(f"a host's name is letters first, then letters, digits, spaces, . ' - (up to 32): {who!r}")
        if who.lower() in {k.lower() for k in out}:
            raise VoiceError(f"the hosts need two different names, got {who!r} twice")
        name = gemini_voice(v)
        if not name:
            raise VoiceError(f"{str(v)[:40]!r} is not a Gemini voice — one of {', '.join(GEMINI_VOICES)}")
        out[who] = name
    return out


def dialogue(turns: list[tuple[str, str]], dest: Path, *, voices: dict[str, str], model: str = "",
             key: Optional[str] = None) -> Path:
    """A script's *turns* (``[(host, words)]``, see :func:`parse_script`)
    spoken on Gemini as a NEW WAV at *dest*: *voices* maps each host to a
    prebuilt voice (two hosts: multi-speaker passes); *key* None reads the
    gig slot's ``GEMINI_API_KEY``. At most :data:`DIALOGUE_WORDS_MAX` words."""
    voices = check_hosts(voices)
    if key is None:
        key = engine_key("gemini")
    turns = [(who, " ".join(str(w or "").split())) for who, w in turns]
    turns = [(who, w) for who, w in turns if w]
    if not turns:
        raise VoiceError("nothing to say")
    stray = sorted({who for who, _w in turns if who not in voices})
    if stray:
        raise VoiceError(f"turns name {', '.join(stray)}, who is not one of the hosts ({', '.join(voices)})")
    words = sum(len(w.split()) for _who, w in turns)
    if words > DIALOGUE_WORDS_MAX:
        raise VoiceError(f"the script is {words} words — at most {DIALOGUE_WORDS_MAX} (about half an hour) a file")
    return _gemini_file(turns, voices, dest, model=model, key=key)


def speech_usd(words: int, model: str = "", chars: int = 0) -> Optional[float]:
    """What *words* of speech cost on a Gemini TTS *model* at the list price
    (:data:`GEMINI_TTS_PRICES`): the audio out at a speaker's pace plus the
    text in (*chars*, about four a token). None for a model not priced here."""
    price = GEMINI_TTS_PRICES.get(model or GEMINI_TTS_MODEL)
    if price is None:
        return None
    seconds = words / WORDS_PER_SECOND
    usd = seconds * AUDIO_TOKENS_PER_SECOND * price[1] / 1e6 + (chars / 4) * price[0] / 1e6
    return round(usd, 4)


def wav_seconds(path: Path) -> float:
    """A WAV file's length in seconds (0.0 when it does not read)."""
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 0.0


def speak(text: str, dest: Path, *, engine: str = DEFAULT_ENGINE, voice: str = "", hosts: Optional[dict] = None,
          model: str = "", language: str = "en", key: Optional[str] = None, cfg: Any = None) -> Path:
    """The front door: *text* spoken into a NEW file at *dest* on *engine*,
    with *key* None read from the engine's own slot (:func:`engine_key`).
    *hosts* (``{name: voice}``, gemini only) reads *text* as a two-host
    script; without it the gemini engine speaks the text in one voice, in
    passes when it is long (up to :data:`DIALOGUE_WORDS_MAX` words), and xai
    speaks one line."""
    engine = str(engine or DEFAULT_ENGINE).strip().lower()
    if engine not in ENGINES:
        raise VoiceError(f"no engine {engine!r} — one of {', '.join(ENGINES)}")
    if key is None:
        key = engine_key(engine, cfg)
    if hosts:
        if engine != "gemini":
            raise VoiceError("a two-host script is spoken on the gemini engine")
        checked = check_hosts(hosts)
        return dialogue(parse_script(text, list(checked)), dest, voices=checked, model=model, key=key)
    if engine == "gemini":
        words = " ".join(str(text or "").split())
        if not words:
            raise VoiceError("nothing to say")
        if len(words.split()) > DIALOGUE_WORDS_MAX:
            raise VoiceError(f"the text is over {DIALOGUE_WORDS_MAX} words (about half an hour) — split it")
        name = gemini_voice(voice) or GEMINI_DEFAULT_VOICE
        return _gemini_file([("", words)], {"": name}, dest, model=model, key=key)
    return synthesize(
        text,
        dest,
        voice=voice_of({"engine": engine, "voice": voice, "model": model}),
        language=language,
        key=key,
        cfg=cfg,
    )


def _cli_main(argv: Optional[list[str]] = None) -> int:
    """``python -m xlii.voices list [--engine elevenlabs|xai|gemini] [--refresh]`` —
    list available voices for an engine (calls the provider only when a real
    call is allowed by DARK and brain posture)."""
    import argparse

    p = argparse.ArgumentParser(prog="python -m xlii.voices")
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="List available voices for an engine")
    ls.add_argument("--engine", default="elevenlabs", choices=("elevenlabs", "xai", "gemini"))
    ls.add_argument("--refresh", action="store_true", help="Fetch fresh list from the provider API")
    args = p.parse_args(argv)
    if args.cmd == "list":
        if args.engine == "gemini":
            for v in GEMINI_VOICES:
                print(f"{v}\t{GEMINI_VOICE_NOTES.get(v, '')}")
            return 0
        if args.engine == "xai":
            vs = refresh_xai_voices(force=args.refresh) if args.refresh else available_xai_voices()
            for v in vs:
                print(v)
            return 0
        # elevenlabs
        from xlii.power import HouseDark

        try:
            rows = (
                list_elevenlabs_voices()
                if args.refresh
                else (read_elevenlabs_voices_cache() or list_elevenlabs_voices())
            )
        except (VoiceError, HouseDark) as e:
            print(f"voices: {e}", file=sys.stderr)
            return 1
        if not rows:
            print("no ElevenLabs voices returned")
            return 0
        for row in rows:
            cat = f" ({row['category']})" if row.get("category") else ""
            print(f"{row['voice_id']}\t{row['name']}{cat}")
        return 0
    return 1


__all__ = ["DEFAULT_ENGINE", "ELEVENLABS_BASE_URL", "ELEVENLABS_DEFAULT_DAILY_CHARS_CAP",
           "ELEVENLABS_DEFAULT_MODEL", "ELEVENLABS_DEFAULT_USD_PER_1K", "ELEVENLABS_KEY_ENV",
           "ELEVENLABS_OUTPUT_FORMAT", "ELEVENLABS_SPEED_MAX", "ELEVENLABS_SPEED_MIN",
           "ELEVENLABS_USD_PER_1K_CHARS", "ELEVENLABS_VAULT_NS", "ENGINES", "GEMINI_TTS_MODEL",
           "GEMINI_VOICES", "VOICE_TONE_MAX", "Voice", "VoiceError", "XAI_FALLBACK_VOICES",
           "XAI_INLINE_TAGS", "XAI_SPEED_DEFAULT", "XAI_SPEED_MAX", "XAI_SPEED_MIN", "XAI_VOICES",
           "XAI_WRAP_TAGS", "audio_of", "available_xai_voices", "can_speak", "check_hosts", "check_voice_posture",
           "clean_voice_tone", "dialogue", "elevenlabs_cost_usd", "elevenlabs_usage_path",
           "elevenlabs_voices_cache_path", "engine_key", "filter_xai_speech_tags", "gemini_voice",
           "list_elevenlabs_voices", "parse_elevenlabs_speed", "parse_elevenlabs_voices_response",
           "parse_script", "parse_xai_speed", "parse_xai_voices_response", "passes",
           "read_elevenlabs_usage", "read_elevenlabs_voices_cache", "read_xai_voices_cache",
           "refresh_elevenlabs_voices", "refresh_xai_voices", "speak", "speak_with_fallback",
           "speech_usd", "strip_speech_tags", "synthesize", "tts_body",
           "voice_engine_allowed_by_posture", "voice_of", "wav_bytes", "wav_seconds",
           "write_elevenlabs_voices_cache", "write_xai_voices_cache", "xai_voices_cache_path"]


if __name__ == "__main__":
    sys.exit(_cli_main())
