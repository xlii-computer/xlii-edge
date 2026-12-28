"""Speech-to-text as a registry (proposals/antigravity-google-parity.md §3.1,
gate A2): ``xai``, ``gemini`` and ``device`` behind one ``transcribe()``,
``auto`` taking the first that is ready — xai first when its key is there,
so a house that transcribed on xAI still does.

Offline: httpx is faked at ``httpx.post`` (the Gemini door's transport) and
the xAI multipart transport is injected; a local Whisper is a fake binary
answer. No network, no audio model."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import stt


class _Resp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)
        self.content = self.text.encode()

    def json(self):
        return self._payload


def _note(tmp_path: Path, name: str = "note.ogg", data: bytes = b"OggS fake opus") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.fixture
def live(monkeypatch):
    """The house LIVE, no Gemini key anywhere (vault or env) and no local
    Whisper — a test adds the one it needs."""
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setattr("xlii.chat_backend._gig_vault_keys", lambda: {})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr("shutil.which", lambda name: None)       # no local Whisper unless a test puts one


@pytest.fixture
def gemini(monkeypatch, live):
    """Only a Gemini key (the gig slot, read through resolve_gig_key) and a
    fake Google that transcribes; every request is kept."""
    from xlii.chat_backend import forget_gig_vault_cache

    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")
    seen: list = []

    def post(url, *, headers, json, timeout, follow_redirects):
        seen.append({"url": url, "headers": headers, "json": json, "follow_redirects": follow_redirects})
        return _Resp(payload={"candidates": [{"content": {"parts": [{"text": " turn the spindle off \n"}]},
                                              "finishReason": "STOP"}]})

    monkeypatch.setattr("httpx.post", post)
    yield seen
    forget_gig_vault_cache()


def test_with_only_a_gemini_key_transcribe_sends_the_audio_inline_and_returns_the_words(gemini, tmp_path):
    """source: spec proposals/antigravity-google-parity.md (A2 gate: with only GEMINI_API_KEY, stt.transcribe() transcribes an audio fixture)"""
    out = stt.transcribe(_note(tmp_path))
    assert out == "turn the spindle off"
    (req,) = gemini
    assert req["url"].endswith("/models/gemini-3.8-flash:generateContent")
    assert req["headers"]["x-goog-api-key"] == "gem-test-key" and "gem-test-key" not in req["url"]
    assert req["follow_redirects"] is False
    text, audio = req["json"]["contents"][0]["parts"]
    assert "transcript" in text["text"].lower()
    assert audio["inlineData"]["mimeType"] == "audio/ogg"
    assert base64.b64decode(audio["inlineData"]["data"]) == b"OggS fake opus"


def test_a_transcript_on_2_5_flash_turns_thinking_off(gemini, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/thinking (2.5 Flash thinks by default and bills the thoughts; thinkingBudget 0 turns it off)"""
    stt.transcribe(_note(tmp_path), engine="gemini", model="gemini-2.5-flash")
    stt.transcribe(_note(tmp_path), engine="gemini", model="gemini-2.5-flash-lite")
    stt.transcribe(_note(tmp_path), engine="gemini", model="gemini-3.8-flash")
    flash, lite, other = (r["json"]["generationConfig"] for r in gemini)
    assert flash == lite == {"temperature": 0, "thinkingConfig": {"thinkingBudget": 0}}
    assert other == {"temperature": 0}                             # a model this was not written for is sent as it was
    assert gemini[2]["url"].endswith("/models/gemini-3.8-flash:generateContent")


def test_with_an_xai_key_auto_still_picks_xai(gemini, tmp_path):
    """source: spec proposals/antigravity-google-parity.md (A2 gate: with xai keys present, auto still picks xai)"""
    sent = {}

    def xai_post(url, *, headers, data, files, timeout):
        sent.update(url=url, auth=headers["Authorization"])
        return SimpleNamespace(status_code=200, text="", json=lambda: {"text": "from xai"})

    assert stt.resolve_engine("auto", xai_key="X", gemini_key="G") == "xai"
    assert stt.transcribe(_note(tmp_path), api_key="X", post=xai_post) == "from xai"
    assert sent == {"url": "https://api.x.ai/v1/stt", "auth": "Bearer X"} and gemini == []   # Google never asked


def test_auto_falls_through_gemini_then_device_and_names_every_way_when_none_is_ready(live, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §3.1 (auto selects the first configured engine)"""
    assert stt.resolve_engine("", gemini_key="G") == "gemini"
    with pytest.raises(stt.STTNoKeyError) as e:
        stt.resolve_engine("auto")
    assert "xlii setup" in str(e.value) and "GEMINI_API_KEY" in str(e.value) and "Whisper" in str(e.value)
    assert isinstance(e.value, stt.SttError)                     # every caller's `except SttError` still holds
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/whisper" if name == "whisper" else None)
    assert stt.resolve_engine("auto") == "device"


def test_a_named_engine_is_that_engine_or_a_refusal_by_name(live):
    """source: invariant a named speech-to-text engine never falls back to another vendor"""
    with pytest.raises(stt.STTNoKeyError, match="no xAI key"):
        stt.resolve_engine("xai", gemini_key="G")
    with pytest.raises(stt.STTNoKeyError, match="GEMINI_API_KEY"):
        stt.resolve_engine("gemini", xai_key="X")
    with pytest.raises(stt.STTNoKeyError, match="no local Whisper"):
        stt.resolve_engine("device", xai_key="X", gemini_key="G")
    with pytest.raises(stt.SttError, match="no speech-to-text engine"):
        stt.resolve_engine("whisperish")
    assert stt.resolve_engine("gemini", xai_key="X", gemini_key="G") == "gemini"


def test_gemini_errors_are_named_and_the_key_never_shows(gemini, monkeypatch, tmp_path):
    """source: invariant the Gemini key is never in an error message"""
    monkeypatch.setattr("httpx.post", lambda url, **kw: _Resp(
        status=400, payload={"error": {"status": "INVALID_ARGUMENT", "message": "bad key gem-test-key"}}))
    with pytest.raises(stt.SttError) as e:
        stt.transcribe(_note(tmp_path))
    assert "HTTP 400" in str(e.value) and "INVALID_ARGUMENT" in str(e.value) and "gem-test-key" not in str(e.value)
    monkeypatch.setattr("httpx.post", lambda url, **kw: _Resp(payload={
        "candidates": [{"content": {"parts": []}, "finishReason": "SAFETY"}]}))
    with pytest.raises(stt.SttError, match="no transcript text: the model stopped"):
        stt.transcribe(_note(tmp_path))
    with pytest.raises(stt.SttError, match="takes"):
        stt.transcribe(_note(tmp_path, "clip.mkv"), engine="gemini")


def test_the_device_engine_runs_a_local_whisper_and_reads_its_txt(live, monkeypatch, tmp_path):
    """source: spec proposals/antigravity-google-parity.md §3.1 ("device" delegates to a local Whisper binary when present)"""
    monkeypatch.setattr("shutil.which", lambda name: "/opt/bin/whisper" if name == "whisper" else None)
    ran: list = []

    def run(argv, **kw):
        ran.append(argv)
        out = Path(argv[argv.index("--output_dir") + 1])
        (out / "note.txt").write_text("  the coolant is low \n")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert stt.transcribe(_note(tmp_path), language="en", run=run) == "the coolant is low"
    assert ran[0][:2] == ["/opt/bin/whisper", str(tmp_path / "note.ogg")] and ran[0][ran[0].index("--language") + 1] == "en"

    def fails(argv, **kw):
        return SimpleNamespace(returncode=2, stdout="", stderr="RuntimeError: no model")

    with pytest.raises(stt.SttError, match="exited 2: RuntimeError: no model"):
        stt.transcribe(_note(tmp_path), engine="device", run=fails)


def test_whisper_cpp_needs_its_model_file_and_gets_16k_wav(live, monkeypatch, tmp_path):
    """source: spec proposals/antigravity-google-parity.md §3.1 (whisper.cpp probed on PATH, refused cleanly otherwise)"""
    monkeypatch.setattr("shutil.which", lambda name: {"whisper-cli": "/opt/bin/whisper-cli",
                                                      "ffmpeg": "/usr/bin/ffmpeg"}.get(name))
    exe, why = stt.device_binary("")
    assert exe == "" and "ggml model file" in why
    model = tmp_path / "ggml-base.en.bin"
    model.write_bytes(b"ggml")
    ran: list = []

    def run(argv, **kw):
        ran.append(argv)
        if argv[0] == "/usr/bin/ffmpeg":
            Path(argv[-1]).write_bytes(b"RIFF")
        else:
            Path(argv[argv.index("-of") + 1] + ".txt").write_text("feed hold\n")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert stt.transcribe(_note(tmp_path), engine="device", whisper_model=str(model), run=run) == "feed hold"
    ffmpeg, cli = ran
    assert ffmpeg[ffmpeg.index("-ar") + 1] == "16000" and cli[0] == "/opt/bin/whisper-cli"
    assert cli[cli.index("-m") + 1] == str(model) and cli[cli.index("-f") + 1].endswith("in.wav")


def test_an_ffmpeg_that_hangs_or_will_not_start_is_an_stt_error_and_one_budget_covers_both_runs(live, monkeypatch,
                                                                                                tmp_path):
    """source: invariant transcribe raises SttError on any failure, never a raw subprocess error"""
    import subprocess

    monkeypatch.setattr("shutil.which", lambda name: {"whisper-cli": "/opt/bin/whisper-cli",
                                                      "ffmpeg": "/usr/bin/ffmpeg"}.get(name))
    model = tmp_path / "ggml-base.en.bin"
    model.write_bytes(b"ggml")
    timeouts: list = []

    def hangs(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    with pytest.raises(stt.SttError, match="ffmpeg took over 9s"):
        stt.transcribe(_note(tmp_path), engine="device", whisper_model=str(model), timeout=9, run=hangs)

    def no_ffmpeg(argv, **kw):
        timeouts.append(kw["timeout"])
        if argv[0] == "/usr/bin/ffmpeg":
            raise FileNotFoundError(argv[0])
        Path(argv[argv.index("-of") + 1] + ".txt").write_text("feed hold\n")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert stt.transcribe(_note(tmp_path), engine="device", whisper_model=str(model), timeout=9,
                          run=no_ffmpeg) == "feed hold"
    assert timeouts[0] == 9 and 0 < timeouts[1] <= 9                 # the Whisper run gets what is left
    clock = iter([100.0, 200.0])                                    # ffmpeg ran past the whole budget
    monkeypatch.setattr(stt, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(stt.SttError, match="ffmpeg used the whole 9s"):
        stt.transcribe(_note(tmp_path), engine="device", whisper_model=str(model), timeout=9, run=no_ffmpeg)


def test_the_ask_resolver_with_no_xai_key_transcribes_on_gemini(gemini, tmp_path):
    """source: spec proposals/antigravity-google-parity.md §3.1 (a Claude + Gemini house gets STTNoKeyError on voice notes today)"""
    from xlii.cmds.sessions.ask import _resolve_voice

    note = _note(tmp_path, "note.m4a", b"m4a bytes")
    cfg = SimpleNamespace(api_base_url=lambda: "https://api.x.ai/v1", key_pairs=lambda: [], stt={})
    pool = SimpleNamespace(primary=lambda: (_ for _ in ()).throw(RuntimeError("no xAI client")))
    said: list = []
    ui = SimpleNamespace(print=lambda *a, **k: said.append(a[0]))
    prompt, attach = _resolve_voice("", [str(note)], cfg=cfg, pool=pool, ui=ui)
    assert prompt == "[voice note] turn the spindle off" and attach is None
    assert gemini[0]["json"]["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "audio/m4a"


def test_stt_settings_read_the_config_block_and_junk_is_auto():
    """source: shape"""
    assert stt.settings(None) == {"engine": "auto", "model": "", "whisper_model": ""}
    assert stt.engine_of(SimpleNamespace(stt={"engine": "Gemini"})) == "gemini"
    assert stt.engine_of(SimpleNamespace(stt={"engine": "nope"})) == "auto"
    assert stt.engine_of(SimpleNamespace(stt="junk")) == "auto"
    from xlii.config import GlobalConfig

    assert GlobalConfig().stt == {}


def test_the_radio_mic_hears_on_gemini_when_the_house_has_no_xai_key(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §3.1 (the /voice walkie-talkie gets STTNoKeyError today)"""
    from xlii import radio

    clip = tmp_path / "clip.ogg"
    clip.write_bytes(b"ogg")
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: SimpleNamespace(
        key_pairs=lambda: [], api_base_url=lambda: "https://api.x.ai/v1", stt={"engine": "auto"})))
    got = radio.hear_clip(clip, transcribe=lambda p, **kw: f"{kw['api_key']!r}:{kw['engine']}")
    assert got == "'':auto"
