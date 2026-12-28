"""The voices registry's gemini engine (proposals/antigravity-google-parity.md
§3.2, gate A2): one prebuilt voice or two named speakers on a Gemini TTS
model, base64 PCM back, written here as a valid ``.wav``; the radio's
default voice unchanged.

Offline: httpx is faked at ``httpx.post`` — a fake Google that answers
24 kHz 16-bit mono PCM (or a whole RIFF WAV, as Gemini 3.8 TTS does)."""

from __future__ import annotations

import base64
import io
import json
import wave
from types import SimpleNamespace

import pytest

from xlii import voices as V


def _pcm(n_frames: int, value: int = 1000) -> bytes:
    return int(value).to_bytes(2, "little", signed=True) * n_frames


class _Resp:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)
        self.content = self.text.encode()

    def json(self):
        return self._payload


def _audio_answer(data: bytes, mime: str = "audio/L16;codec=pcm;rate=24000") -> dict:
    return {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": mime,
                                                                  "data": base64.b64encode(data).decode()}}]},
                            "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 50}}


@pytest.fixture
def google(monkeypatch):
    """Only a Gemini key, the house LIVE, and a fake Google TTS: each request
    answers ``frames`` frames of PCM (``answer`` replaces the answer)."""
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()
    monkeypatch.setattr("xlii.chat_backend._gig_vault_keys", lambda: {})
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = SimpleNamespace(requests=[], frames=2400, answer=None)

    def post(url, *, headers, json, timeout, follow_redirects):
        fake.requests.append({"url": url, "headers": headers, "json": json})
        return _Resp(fake.answer if fake.answer is not None else _audio_answer(_pcm(fake.frames)))

    monkeypatch.setattr("httpx.post", post)
    yield fake
    forget_gig_vault_cache()


def _read_wav(path):
    with wave.open(str(path), "rb") as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()


def test_speak_on_gemini_writes_a_valid_wav_with_only_a_gemini_key(google, tmp_path):
    """source: spec proposals/antigravity-google-parity.md (A2 gate: voices.speak(engine="gemini") writes a valid .wav)"""
    out = V.speak("The spindle is warm.", tmp_path / "line.wav", engine="gemini", voice="puck")
    assert _read_wav(out) == (1, 2, 24000, 2400)                       # 0.1 s of 24 kHz 16-bit mono
    assert (out.stat().st_mode & 0o777) == 0o600
    (req,) = google.requests
    assert req["url"].endswith("/models/gemini-2.5-flash-preview-tts:generateContent")
    assert req["headers"]["x-goog-api-key"] == "gem-test-key"
    cfg = req["json"]["generationConfig"]
    assert cfg["responseModalities"] == ["AUDIO"]
    assert cfg["speechConfig"] == {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Puck"}}}
    assert req["json"]["contents"][0]["parts"] == [{"text": "The spindle is warm."}]
    with pytest.raises(FileExistsError):
        V.speak("again", out, engine="gemini")                         # never over a file


def test_two_hosts_speak_in_one_multi_speaker_pass(google, tmp_path):
    """source: spec proposals/antigravity-google-parity.md §3.2 (multiSpeakerVoiceConfig, up to 2 named speakers in one audio pass)"""
    script = "# Brief\nAna: Welcome to the shop brief.\n**Ben:** Today, spindles.\nAnd coolant too.\n\nAna: That is all."
    out = V.speak(script, tmp_path / "brief.wav", engine="gemini", hosts={"Ana": "kore", "Ben": "Charon"})
    assert _read_wav(out)[3] == 2400
    (req,) = google.requests
    speakers = req["json"]["generationConfig"]["speechConfig"]["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]
    assert speakers == [{"speaker": "Ana", "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}},
                        {"speaker": "Ben", "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}}]
    (part,) = req["json"]["contents"][0]["parts"]
    assert part["text"] == ("TTS the following conversation between Ana and Ben:\n"
                            "Ana: Welcome to the shop brief.\nBen: Today, spindles. And coolant too.\nAna: That is all.")
    with pytest.raises(V.VoiceError, match="two different names"):
        V.check_hosts({"Ana": "Kore", "ana": "Puck"})
    with pytest.raises(V.VoiceError, match="not a Gemini voice"):
        V.check_hosts({"Ana": "Kore", "Ben": "Rex"})
    with pytest.raises(V.VoiceError, match="one or 2 hosts"):
        V.check_hosts({"A": "Kore", "B": "Puck", "C": "Leda"})


def test_a_long_script_is_spoken_in_passes_joined_into_one_wav(google, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash-preview-tts (read 2026-10-28: 8,192 tokens in, 16,384 out)"""
    turns = [("Ana", "word " * 400), ("Ben", "word " * 400), ("Ana", "word " * 100)]
    out = V.dialogue(turns, tmp_path / "long.wav", voices={"Ana": "Kore", "Ben": "Puck"})
    assert len(google.requests) == 2 and _read_wav(out)[3] == 4800          # two passes' PCM, one file
    assert [len(V.passes(turns))] == [2] and all(sum(len(w.split()) for _h, w in p) <= V.PASS_WORDS
                                                 for p in V.passes(turns))
    with pytest.raises(V.VoiceError, match="at most 4500"):
        V.dialogue([("Ana", "word " * 4501)], tmp_path / "too.wav", voices={"Ana": "Kore"})


def test_a_riff_answer_is_read_as_one_and_no_audio_is_an_error_that_says_billed(google, tmp_path):
    """source: spec https://ai.google.dev/gemini-api/docs/speech-generation (read 2026-10-28: 3.8 TTS answers a RIFF WAV on unary requests)"""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(_pcm(1200))
    google.answer = _audio_answer(buf.getvalue(), "audio/wav")
    out = V.speak("hello", tmp_path / "riff.wav", engine="gemini", model="gemini-3.8-flash-tts")
    assert _read_wav(out) == (1, 2, 24000, 1200)
    google.answer = {"candidates": [{"content": {"parts": [{"text": "I cannot"}]}, "finishReason": "OTHER"}]}
    with pytest.raises(V.VoiceError) as e:
        V.speak("hello", tmp_path / "none.wav", engine="gemini")
    assert "sent no audio" in str(e.value) and e.value.billed and not (tmp_path / "none.wav").exists()


def test_the_verbatim_tts_models_get_one_part_per_turn_with_its_speaker():
    """source: spec https://generativelanguage.googleapis.com/$discovery/rest?version=v1beta (read 2026-10-28: Part.speechMetadata {speaker, style})"""
    body = V.tts_body([("Ana", "Hi."), ("Ben", "Hello.")], {"Ana": "Kore", "Ben": "Puck"}, "gemini-3.8-flash-tts")
    assert body["contents"][0]["parts"] == [{"text": "Hi.", "speechMetadata": {"speaker": "Ana"}},
                                            {"text": "Hello.", "speechMetadata": {"speaker": "Ben"}}]


def test_no_gemini_key_is_named_and_an_http_error_is_not_billed(google, monkeypatch, tmp_path):
    """source: invariant a refused TTS request writes nothing and names its cause"""
    with pytest.raises(V.VoiceError, match="xlii auth set gig GEMINI_API_KEY"):
        V.speak("hi", tmp_path / "a.wav", engine="gemini", key="")
    monkeypatch.setattr("httpx.post", lambda url, **kw: _Resp({"error": {"status": "PERMISSION_DENIED",
                                                                         "message": "no"}}, status=403))
    with pytest.raises(V.VoiceError) as e:
        V.speak("hi", tmp_path / "b.wav", engine="gemini")
    assert "HTTP 403" in str(e.value) and not e.value.billed and not (tmp_path / "b.wav").exists()


def test_parse_script_reads_turns_and_refuses_words_before_the_first():
    """source: spec proposals/antigravity-google-parity.md §4.3 (a two-host script: every turn Name: words)"""
    turns = V.parse_script("## Title\n- Ana: one\n---\nBEN: two\n  more\nAna:\nthree", ["Ana", "Ben"])
    assert turns == [("Ana", "one"), ("Ben", "two more"), ("Ana", "three")]
    with pytest.raises(V.VoiceError, match="line 1 is not a turn"):
        V.parse_script("Welcome, everyone.\nAna: hi", ["Ana", "Ben"])
    with pytest.raises(V.VoiceError, match="no turns"):
        V.parse_script("# only a heading", ["Ana", "Ben"])


def test_parse_script_never_speaks_a_fence_or_a_cue_and_keeps_a_preamble_aside_when_asked():
    """source: invariant a code fence or a line-long [cue] around a script is markup, never a spoken word"""
    hosts = ["Ana", "Ben"]
    assert V.parse_script("Ana: hi\nBen: yo\n```", hosts) == [("Ana", "hi"), ("Ben", "yo")]
    assert V.parse_script("```markdown\nAna: hi\n~~~\nBen: yo", hosts) == [("Ana", "hi"), ("Ben", "yo")]
    assert V.parse_script("Ana: hi\n[Music]\nBen: yo (laughs)\n(Both laugh)", hosts) == [("Ana", "hi"),
                                                                                       ("Ben", "yo (laughs)")]
    lead: list = []
    assert V.parse_script("Here is the script:\n\nAna: hi\nBen: yo", hosts, lead=lead) == [("Ana", "hi"),
                                                                                         ("Ben", "yo")]
    assert lead == [(1, "Here is the script:")]
    with pytest.raises(V.VoiceError, match="line 1 is not a turn"):    # without lead it stays a refusal
        V.parse_script("Here is the script:\nAna: hi", hosts)
    with pytest.raises(V.VoiceError, match="no turns"):
        V.parse_script("Nothing here.", hosts, lead=[])


def test_voice_of_reads_gemini_and_the_default_engine_is_unchanged():
    """source: spec proposals/antigravity-google-parity.md §3.2 (follow the registry's engine contract; default engine choice unchanged)"""
    assert V.DEFAULT_ENGINE == "device" and V.voice_of({}) == V.Voice("device", "")
    v = V.voice_of({"engine": "gemini", "voice": "zephyr", "model": "gemini-3.8-flash-tts"})
    assert v == V.Voice("gemini", "Zephyr", "gemini-3.8-flash-tts") and v.makes_files and v.suffix == ".wav"
    assert V.voice_of({"engine": "gemini", "voice": "rex", "model": "bad model/../x"}) == V.Voice("gemini", "Kore", "")
    assert V.voice_of({"engine": "xai", "voice": "rex"}).suffix == ".mp3" and V.Voice().suffix == ""
    assert len(V.GEMINI_VOICES) == 30 and V.gemini_voice("SULAFAT") == "Sulafat"


def test_the_price_is_the_list_price_of_the_speech_out():
    """source: spec https://ai.google.dev/gemini-api/docs/pricing (read 2026-10-28: 2.5 Flash Preview TTS $0.50 text in, $10.00 audio out a million tokens; 25 tokens a second)"""
    # 150 words = 60 s of speech = 1,500 audio tokens = $0.015
    assert V.speech_usd(150, "gemini-2.5-flash-preview-tts") == 0.015
    assert V.speech_usd(150, "gemini-3.8-flash-lite-tts") == 0.009
    assert V.speech_usd(150, "gemini-9-unknown-tts") is None


def test_the_radio_speaks_a_gemini_voice_as_a_wav_on_the_gemini_key(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §3.2 (used by Radio R6 dj breaks)"""
    from tests.test_radio import STATUS
    from tests.test_radio_page import _ask
    from tests.test_radio_requests import _req, _wait_reply
    from xlii import radio

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    s = radio.Settings(port=0, voice=V.voice_of({"engine": "gemini", "voice": "Puck"}))
    made: list = []

    def speak(line, dest):
        made.append(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(V.wav_bytes(_pcm(10)))
        return dest

    st = radio.Station([tmp_path / "a.mp3"], s, source="t", status=lambda: STATUS, binds=["127.0.0.1", "100.64.0.1"],
                       ask_dj=lambda text, who: "Pastel Blues is up next.", speak=speak)
    try:
        assert _ask(st, "100.64.0.2", _req("put on pastel blues"))[0].endswith("202 Accepted")
        _wait_reply(st, "100.64.0.2")
        status, headers, body = _ask(st, "100.64.0.2", "GET /say HTTP/1.1\r\nHost: box:8740\r\n\r\n")
        assert status.endswith("200 OK") and headers["content-type"] == "audio/wav" and body[:4] == b"RIFF"
        assert made[0].suffix == ".wav"
    finally:
        st.stop()
    keys: list = []
    monkeypatch.setattr(radio, "load_settings", lambda: s)
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: SimpleNamespace(
        key_pairs=lambda: [SimpleNamespace(api_key="xai-k")], api_base_url=lambda: "https://api.x.ai/v1")))
    monkeypatch.setattr(V, "engine_key", lambda engine, cfg=None: keys.append(engine) or "gem-k")
    monkeypatch.setattr(V, "synthesize", lambda line, dest, *, voice, key, base_url: (voice, key))
    assert radio.speak_line("hi", tmp_path / "x.wav") == (s.voice, "gem-k") and keys == ["gemini"]


def test_an_unreadable_vault_is_named_as_itself_not_as_a_missing_xai_key():
    """source: invariant a vault that cannot be read is never reported as a key that is not set"""
    def sealed():
        raise RuntimeError("a chat key is vault-backed but the vault could not be opened: sealed.")

    with pytest.raises(V.VoiceError, match="the vault could not be opened: sealed") as e:
        V.engine_key("xai", SimpleNamespace(key_pairs=sealed))
    assert "no xAI key" not in str(e.value)
    assert V.engine_key("xai", SimpleNamespace(key_pairs=lambda: [])) == ""
    assert V.engine_key("xai", SimpleNamespace(key_pairs=lambda: [SimpleNamespace(api_key="xai-k")])) == "xai-k"
    assert V.engine_key("device", SimpleNamespace(key_pairs=sealed)) == ""
