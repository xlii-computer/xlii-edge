"""Speech-to-text — voice-in for the mouths, on one of three engines.

A Conversations voice note reaches the daemon as an encrypted audio file and is
materialized by media-in exactly like a photo (``xlii/media_in.py``). This
module turns that file into text: ``transcribe()`` returns the transcript. The
caller (``xlii ask``'s voice resolver, the radio's mic) then makes the
transcript the TURN'S MESSAGE — a voice note isn't an attachment to look at, it
IS the user talking.

The engines (:data:`ENGINES`, proposals/antigravity-google-parity.md §3.1):

* ``xai`` — a multipart POST to ``{base}/stt`` on the xAI key (Bearer auth; the
  ``file`` part last, per the API contract). It takes OGG/Opus/M4A/AAC/MP3/
  WAV/FLAC/MP4/MKV containers directly — exactly what phone clients record —
  so there is NO transcode step. Batch STT is priced per audio-hour; a voice
  note is seconds, so cost is noise.
* ``gemini`` — the audio as ``inlineData`` beside "Generate a transcript of the
  speech." to ``gemini-3.8-flash`` on the gig slot's ``GEMINI_API_KEY``
  (:mod:`xlii.gemini_rest`; the audio-understanding guide,
  https://ai.google.dev/gemini-api/docs/audio, read 2026-10-28: audio/wav,
  mp3, aiff, aac, ogg, flac, m4a, opus, webm inline, 20 MB a request in all,
  32 tokens a second of audio).
* ``device`` — a local Whisper on PATH: ``whisper`` (openai-whisper, which
  downloads its model the first time it runs) or ``whisper-cli`` /
  ``whisper-cpp`` (whisper.cpp, which needs a ggml model file:
  ``stt.whisper_model`` in config.json or ``XLII_WHISPER_MODEL``). The audio
  never leaves the box.

``auto`` (the default, ``stt.engine`` in config.json) takes the first engine
that is ready, in that order — xai first when its key is present, so a house
that transcribed on xAI before transcribes on xAI still. With none ready,
:class:`STTNoKeyError` names every way to get one; it never returns a
fabricated transcript.
"""

from __future__ import annotations

import base64
import mimetypes
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

ENGINES = ("xai", "gemini", "device")
AUTO = "auto"
GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_PROMPT = "Generate a transcript of the speech. Answer with the words spoken only."
GEMINI_AUDIO_MAX = 14 << 20       # bytes of audio inline: base64 grows it a third; Google takes 20 MB a request
# Whisper binaries probed on PATH, in order: whisper.cpp's two names, then openai-whisper.
WHISPER_CPP = ("whisper-cli", "whisper-cpp")
WHISPER_PY = "whisper"
WHISPER_MODEL_ENV = "XLII_WHISPER_MODEL"
WHISPER_PY_MODEL = "base"         # openai-whisper's model name when none is set

# Containers the xAI STT endpoint documents (docs.x.ai → audio/speech-to-text),
# plus ``.oga`` (the OGG-audio suffix some clients use for opus voice notes).
AUDIO_EXTS = {
    ".wav", ".mp3", ".ogg", ".oga", ".opus", ".flac", ".aac", ".mp4", ".m4a", ".mkv",
}
# What Gemini's inline audio names each container (its audio guide's list;
# .mkv is not on it).
GEMINI_MIME = {
    ".wav": "audio/wav", ".mp3": "audio/mp3", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".flac": "audio/flac", ".aac": "audio/aac", ".m4a": "audio/m4a", ".webm": "audio/webm",
    ".mp4": "audio/m4a",          # a phone's .mp4 voice note is the m4a container
}

DEFAULT_TIMEOUT_S = 120.0  # a voice note is seconds of audio; minutes of slack


class SttError(RuntimeError):
    """Transcription failed (transport, HTTP status, or a malformed response)."""


class STTNoKeyError(SttError):
    """No engine is ready: no xAI key, no Gemini key and no local Whisper."""


def is_audio(path: Any) -> bool:
    """Whether ``path`` names an audio file the STT endpoint can ingest."""
    return Path(str(path)).suffix.lower() in AUDIO_EXTS


def settings(cfg: Any) -> dict:
    """``cfg.stt`` (``{"engine": "auto", "model": "", "whisper_model": ""}``)
    with junk read as the defaults."""
    raw = getattr(cfg, "stt", None) if cfg is not None else None
    raw = raw if isinstance(raw, dict) else {}
    engine = str(raw.get("engine") or AUTO).strip().lower()
    return {"engine": engine if engine in (AUTO, *ENGINES) else AUTO,
            "model": str(raw.get("model") or "").strip(),
            "whisper_model": str(raw.get("whisper_model") or "").strip()}


def engine_of(cfg: Any) -> str:
    """The engine ``stt.engine`` names, ``auto`` when it names none."""
    return settings(cfg)["engine"]


def _whisper_model(whisper_model: str) -> str:
    return (whisper_model or os.environ.get(WHISPER_MODEL_ENV, "")).strip()


def device_binary(whisper_model: str = "") -> tuple[str, str]:
    """``(path, flavour)`` of the local Whisper that can run here — flavour
    ``cpp`` (whisper.cpp, only with a model file that exists) or ``py``
    (openai-whisper) — or ``('', why not)``."""
    model = _whisper_model(whisper_model)
    cpp = next((p for p in (shutil.which(n) for n in WHISPER_CPP) if p), "")
    if cpp and model and os.path.isfile(os.path.expanduser(model)):
        return cpp, "cpp"
    py = shutil.which(WHISPER_PY) or ""
    if py:
        return py, "py"
    if cpp:
        return "", (f"{os.path.basename(cpp)} needs a ggml model file: set stt.whisper_model in config.json "
                    f"(or {WHISPER_MODEL_ENV}) to its path")
    return "", f"no local Whisper on PATH ({', '.join((*WHISPER_CPP, WHISPER_PY))})"


def resolve_engine(engine: str = "", *, xai_key: str = "", gemini_key: str = "", whisper_model: str = "") -> str:
    """The engine a transcription runs on. A named engine is that engine —
    :class:`STTNoKeyError` when it is not ready; ``auto`` (or '') the first
    ready of xai, gemini, device."""
    name = str(engine or AUTO).strip().lower()
    if name not in (AUTO, *ENGINES):
        raise SttError(f"no speech-to-text engine {name!r} — one of auto, {', '.join(ENGINES)}")
    if name == "xai" and not xai_key:
        raise STTNoKeyError("no xAI key here for speech-to-text — run xlii setup")
    if name == "gemini" and not gemini_key:
        raise STTNoKeyError("no GEMINI_API_KEY here for speech-to-text — store it: xlii auth set gig GEMINI_API_KEY")
    if name == "device":
        exe, why = device_binary(whisper_model)
        if not exe:
            raise STTNoKeyError(f"the device engine has {why}")
    if name != AUTO:
        return name
    if xai_key:
        return "xai"
    if gemini_key:
        return "gemini"
    exe, why = device_binary(whisper_model)
    if exe:
        return "device"
    raise STTNoKeyError("no speech-to-text here: no xAI key (xlii setup), no GEMINI_API_KEY "
                        f"(xlii auth set gig GEMINI_API_KEY), and {why}")


def _default_post(url: str, *, headers: dict, data: dict, files: dict, timeout: float):
    import httpx

    from xlii.power import assert_live

    assert_live(what="speech transcription")
    return httpx.post(url, headers=headers, data=data, files=files, timeout=timeout)


def _read_audio(p: Path) -> bytes:
    try:
        return p.read_bytes()
    except OSError as e:
        raise SttError(f"cannot read audio file: {e}") from e


def transcribe(
    path: Any,
    *,
    api_key: str = "",
    base_url: str = "https://api.x.ai/v1",
    language: str = "",
    timeout: float = DEFAULT_TIMEOUT_S,
    post: Optional[Callable[..., Any]] = None,
    engine: str = AUTO,
    gemini_key: Optional[str] = None,
    model: str = "",
    whisper_model: str = "",
    run: Optional[Callable[..., Any]] = None,
) -> str:
    """Transcribe one audio file → its text, on *engine* (``auto``: xai when
    *api_key* — the xAI key — is given, else gemini on the gig slot's key,
    else a local Whisper). *gemini_key* None reads the vault, then the
    environment. Raises :class:`STTNoKeyError` when no engine is ready and
    :class:`SttError` on any failure; never returns a fabricated transcript."""
    p = Path(str(path))
    if gemini_key is None:
        need_gemini = str(engine or AUTO).strip().lower() == "gemini" or (
            str(engine or AUTO).strip().lower() == AUTO and not api_key)
        if need_gemini:
            from xlii.gemini_rest import api_key as _gemini_key

            gemini_key = _gemini_key()
        else:
            gemini_key = ""
    chosen = resolve_engine(engine, xai_key=api_key, gemini_key=gemini_key, whisper_model=whisper_model)
    if chosen == "gemini":
        return _transcribe_gemini(p, key=gemini_key, language=language, timeout=timeout, model=model)
    if chosen == "device":
        return _transcribe_device(p, language=language, timeout=timeout, whisper_model=whisper_model, run=run)
    return _transcribe_xai(p, api_key=api_key, base_url=base_url, language=language, timeout=timeout, post=post)


def _transcribe_xai(p: Path, *, api_key: str, base_url: str, language: str, timeout: float,
                    post: Optional[Callable[..., Any]]) -> str:
    """Multipart ``POST {base_url}/stt`` with the audio under the ``file`` field
    (kept last — httpx encodes ``data`` fields before ``files``, which the API
    requires). ``language`` opts into text normalization (``format=true`` needs
    it, per the contract)."""
    audio = _read_audio(p)

    data: dict[str, Any] = {}
    if language:
        data["language"] = language
        data["format"] = "true"
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"

    from xlii.power import assert_live

    assert_live(what="speech transcription")
    do_post = post or _default_post
    try:
        resp = do_post(
            f"{base_url.rstrip('/')}/stt",
            headers={"Authorization": f"Bearer {api_key}"},
            data=data,
            files={"file": (p.name, audio, mime)},
            timeout=timeout,
        )
    except Exception as e:  # httpx transport errors and friends
        raise SttError(f"stt request failed: {type(e).__name__}: {e}") from e

    status = getattr(resp, "status_code", None)
    if status != 200:
        detail = ""
        try:
            detail = (resp.text or "")[:200]
        except Exception:
            # detail stays empty; the non-200 status is still reported to the caller.
            pass
        raise SttError(f"stt HTTP {status}: {detail}")
    try:
        text = resp.json().get("text")
    except Exception as e:
        raise SttError(f"stt response was not JSON: {e}") from e
    if not isinstance(text, str) or not text.strip():
        raise SttError("stt response carried no transcript text")
    return text.strip()


def _transcribe_gemini(p: Path, *, key: str, language: str, timeout: float, model: str) -> str:
    """The audio inline beside the transcript prompt, one ``generateContent``."""
    from xlii.gemini_rest import GeminiRestError, answer_text, generate, stop_reason

    mime = GEMINI_MIME.get(p.suffix.lower())
    if mime is None:
        raise SttError(f"gemini speech-to-text takes {', '.join(sorted(GEMINI_MIME))}, not {p.suffix or 'no suffix'}")
    audio = _read_audio(p)
    if not audio:
        raise SttError("the audio file is empty")
    if len(audio) > GEMINI_AUDIO_MAX:
        raise SttError(f"the audio is over {GEMINI_AUDIO_MAX >> 20} MiB — Gemini takes 20 MB a request inline")
    prompt = GEMINI_PROMPT + (f" The speech is in {language}." if language else "")
    model = model or GEMINI_MODEL
    config: dict[str, Any] = {"temperature": 0}
    if model.startswith("gemini-2.5-flash"):
        # A transcript, not a reasoning task: 2.5 Flash and Flash-Lite think
        # by default and bill the thoughts as output; 0 turns it off
        # (https://ai.google.dev/gemini-api/docs/thinking, as the evaluator's judge).
        config["thinkingConfig"] = {"thinkingBudget": 0}
    body = {"contents": [{"role": "user", "parts": [
        {"text": prompt},
        {"inlineData": {"mimeType": mime, "data": base64.b64encode(audio).decode("ascii")}}]}],
        "generationConfig": config}
    try:
        answer = generate(model, body, key=key, timeout=timeout, what="speech transcription")
    except GeminiRestError as e:
        raise SttError(f"stt (gemini): {e}") from None
    text = answer_text(answer).strip()
    if not text:
        why = stop_reason(answer)
        raise SttError("stt (gemini) response carried no transcript text" + (f": {why}" if why else ""))
    return text


def _transcribe_device(p: Path, *, language: str, timeout: float, whisper_model: str,
                       run: Optional[Callable[..., Any]]) -> str:
    """A local Whisper writes a ``.txt`` into a temp folder; its words are the
    transcript. whisper.cpp reads 16 kHz WAV best, so other audio is turned
    into that with ffmpeg first when ffmpeg is on PATH."""
    exe, flavour = device_binary(whisper_model)
    if not exe:
        raise STTNoKeyError(f"the device engine has {flavour}")
    if not p.is_file():
        raise SttError(f"cannot read audio file: no such file {p}")
    do_run = run or subprocess.run
    deadline = time.monotonic() + timeout          # one budget for the remux and the Whisper run together
    with tempfile.TemporaryDirectory(prefix="xlii-stt-") as tmp:
        out = Path(tmp)
        src = p
        if flavour == "cpp":
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:
                wav = out / "in.wav"
                try:
                    cp = do_run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(p),
                                 "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
                                capture_output=True, text=True, timeout=timeout, check=False)
                except subprocess.TimeoutExpired:
                    raise SttError(f"stt (device): ffmpeg took over {timeout:.0f}s turning the audio into "
                                   "16 kHz WAV") from None
                except OSError:
                    cp = None                       # ffmpeg did not start: whisper.cpp reads the file as it is
                if cp is not None and cp.returncode == 0 and wav.is_file():
                    src = wav
            model = os.path.expanduser(_whisper_model(whisper_model))
            argv = [exe, "-m", model, "-f", str(src), "-otxt", "-of", str(out / "transcript"), "-np", "-nt"]
            if language:
                argv += ["-l", language]
            want = out / "transcript.txt"
        else:
            argv = [exe, str(src), "--model", WHISPER_PY_MODEL, "--output_format", "txt", "--output_dir", str(out),
                    "--verbose", "False", "--fp16", "False"]
            if language:
                argv += ["--language", language]
            want = out / f"{src.stem}.txt"
        left = deadline - time.monotonic()
        if left <= 0:
            raise SttError(f"stt (device): ffmpeg used the whole {timeout:.0f}s before {os.path.basename(exe)} ran")
        try:
            cp = do_run(argv, capture_output=True, text=True, timeout=left, check=False)
        except subprocess.TimeoutExpired:
            raise SttError(f"stt (device): {os.path.basename(exe)} took over {timeout:.0f}s") from None
        except OSError as e:
            raise SttError(f"stt (device): {os.path.basename(exe)} did not start: {e}") from None
        if cp.returncode != 0:
            said = " ".join(str(cp.stderr or cp.stdout or "").split())[-200:]
            raise SttError(f"stt (device): {os.path.basename(exe)} exited {cp.returncode}: {said}")
        try:
            text = want.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise SttError(f"stt (device): {os.path.basename(exe)} wrote no transcript") from None
    text = " ".join(text.split())
    if not text:
        raise SttError("stt (device): the transcript is empty")
    return text


__all__ = ["AUTO", "ENGINES", "STTNoKeyError", "SttError", "device_binary", "engine_of", "is_audio",
           "resolve_engine", "settings", "transcribe"]
