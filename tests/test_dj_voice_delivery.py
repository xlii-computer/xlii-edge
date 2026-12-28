"""DJ voice delivery (speak-easy #55 V1–V4): all xAI voices with cached
provider list and 5-voice fallback, radio.voice.speed (0.7–1.5) with soft
refusal fallback, short allowlisted xAI speech tags stripped everywhere else,
and an energetic on-air tone apart from _DJ_ROLE's 'Dry, one line.'."""

from __future__ import annotations

import json
import random
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from tests.test_radio import STATUS
from tests.test_radio_page import _ask
from tests.test_radio_requests import _req, _wait_reply
from xlii import radio, radio_interlude as ri, stock_seats, voices


@pytest.fixture(autouse=True)
def _isolated_cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    return cfg


def _scripted_gemini(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Gemini's speech door answered from a script: the texts it was handed, in order."""
    import base64

    from xlii import gemini_rest

    texts: list[str] = []

    def fake_gen(model: str, body: dict, *, key: str, timeout: float, what: str) -> dict:
        for part in body["contents"][0]["parts"]:
            texts.append(part["text"])
        pcm = b"\x00\x00" * 100
        return {"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}
        ]}}]}

    monkeypatch.setattr(gemini_rest, "generate", fake_gen)
    return texts


def _fake_encoder(track: Path) -> list[str]:
    code = "import sys, time; sys.stdout.buffer.write(b'AUDIO'); sys.stdout.buffer.flush(); time.sleep(0.05)"
    return [sys.executable, "-c", code]


# --------------------------------------------------------------------------- #
#  V1: voices — 26 known, cached GET /v1/tts/voices, DARK, log-once, soft retry
# --------------------------------------------------------------------------- #

def test_v1_xai_voices_cache_refresh_dark_and_log_once_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: owner 2026-12-15 speak-easy #55 ('i say both. and lets try helix or eve'; V1 cached GET /v1/tts/voices with 5-voice fallback, stops under DARK, unknown voice falls back to eve and logs once in station.log)"""
    # All 26 documented voices (case-insensitive) including helix are accepted out of the box
    assert len(voices.XAI_VOICES) == 26
    assert "helix" in voices.XAI_VOICES
    assert voices.XAI_FALLBACK_VOICES == ("eve", "ara", "rex", "sal", "leo")
    assert voices.voice_of({"engine": "xai", "voice": "HeLiX"}).voice == "helix"
    assert voices.voice_of({"engine": "xai", "voice": "a1b2c3d4"}).voice == "a1b2c3d4"

    # Unknown name falls back to eve and records requested for one-time logging
    bad = voices.voice_of({"engine": "xai", "voice": "NoSuchVoice"})
    assert bad.voice == "eve" and bad.requested == "nosuchvoice"

    # Station.voice() logs the fallback ONCE (never spamming every break)
    logs: list[str] = []
    st = radio.Station(
        [], radio.Settings(port=0, voice=bad), source="test",
        binds=["127.0.0.1"], log=logs.append, talk_only=True,
    )
    assert st.voice().voice == "eve"
    assert st.voice().voice == "eve"
    assert st.voice().voice == "eve"
    fallback_logs = [ln for ln in logs if "unknown xai voice" in ln]
    assert len(fallback_logs) == 1 and "'nosuchvoice'" in fallback_logs[0]

    # Provider list fetch parses flexible shapes, writes 0600 cache, honors 24h TTL
    calls: list[str] = []

    def fake_get(url: str, *, key: str, timeout: float) -> Any:
        calls.append(url)
        return {"voices": [{"voice_id": "Helix"}, {"id": "eve"}, {"name": "nova27"}, "sal"]}

    t0 = 1_800_000_000.0
    got = voices.refresh_xai_voices(key="k-test", get=fake_get, now=t0)
    assert got == ("helix", "eve", "nova27", "sal")
    assert calls == ["https://api.x.ai/v1/tts/voices"]
    cache = voices.xai_voices_cache_path()
    assert cache.is_file() and (cache.stat().st_mode & 0o777) == 0o600
    # Cached provider voice (nova27) is now accepted by voice_of; voice absent from cache falls back
    assert voices.voice_of({"engine": "xai", "voice": "nova27"}).voice == "nova27"
    assert voices.voice_of({"engine": "xai", "voice": "carina"}).voice == "eve"

    # Within TTL: zero network calls
    got2 = voices.refresh_xai_voices(key="k-test", get=fake_get, now=t0 + 3600)
    assert got2 == ("helix", "eve", "nova27", "sal") and len(calls) == 1

    # Past TTL under DARK: zero network calls, keeps stale cache (or 5-voice fallback if no cache)
    warns: list[str] = []
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    got_dark = voices.refresh_xai_voices(key="k-test", get=fake_get, now=t0 + voices.XAI_VOICES_TTL_S + 10, on_warn=warns.append)
    assert got_dark == ("helix", "eve", "nova27", "sal") and len(calls) == 1
    assert warns and "failed" in warns[0]

    # With no cache on disk and DARK: falls back to the original 5 voices
    cache.unlink()
    got_dark_no_cache = voices.refresh_xai_voices(key="k-test", get=fake_get, now=t0, on_warn=warns.append)
    assert got_dark_no_cache == voices.XAI_FALLBACK_VOICES
    assert len(calls) == 1


def test_v1_v2_synthesize_sends_speed_and_fails_soft_on_provider_refusal(tmp_path: Path):
    """source: spec speak-easy #55 (dispatch 2026-12-15 19:06 CST: radio.voice.speed clamped 0.7..1.5; unconfirmed voice or speed refused with HTTP 400/422 fails soft by dropping speed / falling back to eve and logging)"""
    # Speed parsing & clamping
    assert voices.voice_of({"engine": "xai", "voice": "helix"}).speed is None
    assert voices.voice_of({"engine": "xai", "voice": "helix", "speed": 0.2}).speed == 0.7
    assert voices.voice_of({"engine": "xai", "voice": "helix", "speed": 2.9}).speed == 1.5
    assert voices.voice_of({"engine": "xai", "voice": "helix", "speed": "1.15"}).speed == 1.15
    assert voices.voice_of({"engine": "xai", "voice": "helix", "speed": True}).speed is None
    assert voices.voice_of({"engine": "xai", "voice": "helix", "speed": "fast"}).speed is None

    # Happy path: sends helix and speed=1.15
    seen_bodies: list[dict[str, Any]] = []

    def ok_post(url: str, *, key: str, body: dict, timeout: float) -> bytes:
        seen_bodies.append(dict(body))
        return b"ID3ok"

    v = voices.voice_of({"engine": "xai", "voice": "helix", "speed": 1.15})
    out = voices.synthesize("Turn it up!", tmp_path / "ok.mp3", voice=v, key="k", post=ok_post)
    assert out.read_bytes() == b"ID3ok"
    assert seen_bodies == [{
        "text": "Turn it up!",
        "voice_id": "helix",
        "language": "en",
        "output_format": {"codec": "mp3", "sample_rate": 44100, "bit_rate": 128000},
        "speed": 1.15,
    }]

    # Soft-fail 1: provider refuses speed (HTTP 422), then refuses helix (HTTP 400), succeeds on eve without speed
    attempts: list[dict[str, Any]] = []
    warns: list[str] = []

    def picky_post(url: str, *, key: str, body: dict, timeout: float) -> bytes:
        attempts.append(dict(body))
        if "speed" in body:
            raise voices.VoiceError("unknown field speed", status_code=422)
        if body.get("voice_id") != "eve":
            raise voices.VoiceError("unknown voice helix", status_code=400)
        return b"ID3fallback"

    out2 = voices.synthesize("Hello!", tmp_path / "soft.mp3", voice=v, key="k", post=picky_post, on_warn=warns.append)
    assert out2.read_bytes() == b"ID3fallback"
    assert len(attempts) == 3
    assert attempts[0]["voice_id"] == "helix" and attempts[0]["speed"] == 1.15
    assert attempts[1]["voice_id"] == "helix" and "speed" not in attempts[1]
    assert attempts[2]["voice_id"] == "eve" and "speed" not in attempts[2]
    assert any("refused speed=1.15" in w for w in warns)
    assert any("refused voice 'helix'" in w for w in warns)

    # Auth/5xx errors are NEVER retried
    auth_calls = 0

    def auth_fail(url: str, *, key: str, body: dict, timeout: float) -> bytes:
        nonlocal auth_calls
        auth_calls += 1
        raise voices.VoiceError("unauthorized", status_code=401)

    with pytest.raises(voices.VoiceError, match="unauthorized"):
        voices.synthesize("Hi", tmp_path / "auth.mp3", voice=v, key="k", post=auth_fail)
    assert auth_calls == 1


class _Answer:
    """One scripted httpx answer."""

    def __init__(self, status_code: int, *, content: bytes = b"", text: str = "", doc: Any = None) -> None:
        self.status_code = status_code
        self.text = text
        self.content = content or text.encode()
        self._doc = doc

    def json(self) -> Any:
        if self._doc is None:
            raise ValueError("no JSON here")
        return self._doc


def test_the_real_xai_doors_run_as_shipped_and_keep_the_key_out_of_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant every xAI speech call and the voice list go out through voices._xai_post and voices._xai_get_voices, so each must run as shipped with only httpx scripted (the list's shape is the one xAI's REST reference shows, read 2026-12-15; not tried live)"""
    import httpx

    key = "not-a-real-key-0123456789"
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake_post(url: str, **kw: Any) -> _Answer:
        calls.append(("POST", url, kw))
        return _Answer(200, content=b"ID3real")

    monkeypatch.setattr(httpx, "post", fake_post)
    v = voices.voice_of({"engine": "xai", "voice": "helix", "speed": 1.1})
    out = voices.synthesize("Turn it up!", tmp_path / "real.mp3", voice=v, key=key)       # no post=: the real door
    assert out.read_bytes() == b"ID3real"
    _, url, kw = calls[0]
    assert url == "https://api.x.ai/v1/tts" and kw["follow_redirects"] is False
    assert kw["headers"]["Authorization"] == f"Bearer {key}"
    assert (kw["json"]["text"], kw["json"]["voice_id"], kw["json"]["speed"]) == ("Turn it up!", "helix", 1.1)

    # xAI refuses and echoes the key: its words are kept, the key is not
    echo = f'{{"error": "Incorrect API key provided: {key}"}}'
    monkeypatch.setattr(httpx, "post", lambda url, **kw: _Answer(401, text=echo))
    with pytest.raises(voices.VoiceError) as refused:
        voices.synthesize("Hi", tmp_path / "no.mp3", voice=v, key=key)
    assert refused.value.status_code == 401
    assert "Incorrect API key provided" in str(refused.value) and "0123456789" not in str(refused.value)

    # the voice list, by its own door
    def fake_get(url: str, **kw: Any) -> _Answer:
        calls.append(("GET", url, kw))
        return _Answer(200, text="{}", doc={"voices": [
            {"voice_id": "eve", "name": "Eve", "language": "en"},
            {"voice_id": "helix", "name": "Helix", "language": "en"},
        ]})

    monkeypatch.setattr(httpx, "get", fake_get)
    warns: list[str] = []
    assert voices.refresh_xai_voices(key=key, on_warn=warns.append) == ("eve", "helix") and warns == []
    _, url, kw = calls[-1]
    assert url == "https://api.x.ai/v1/tts/voices" and kw["follow_redirects"] is False
    assert kw["headers"] == {"Authorization": f"Bearer {key}"}
    assert voices.read_xai_voices_cache() == ("eve", "helix")

    # refused: said in the caller's log with the key out, and the list kept on the box stands
    monkeypatch.setattr(httpx, "get", lambda url, **kw: _Answer(401, text=echo))
    assert voices.refresh_xai_voices(key=key, force=True, on_warn=warns.append) == ("eve", "helix")
    assert len(warns) == 1 and "HTTP 401" in warns[0] and "0123456789" not in warns[0]


# --------------------------------------------------------------------------- #
#  V3: speech tags — allowlist to xAI, stripped everywhere else, worded time safe
# --------------------------------------------------------------------------- #

def test_v3_speech_tags_filtered_for_xai_stripped_for_gemini_and_worded_time_unharmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #55 (V3: short allowlist passed to xAI, unknown/unclosed tags stripped, ALL tags stripped for Gemini/device/display, worded radio time phrases come through unharmed)"""
    sample = (
        "<LOUD>Turn it up!</LOUD> [PAUSE] <whisper>Keep it secret</whisper> [sigh] "
        "<build-intensity>Here comes Tom Petty</build-intensity> [LAUGH] "
        "<emphasis>almost quarter after three this afternoon</emphasis> <fast>unclosed"
    )
    for_xai = voices.filter_xai_speech_tags(sample)
    assert for_xai == (
        "<loud>Turn it up!</loud> [pause] Keep it secret "
        "<build-intensity>Here comes Tom Petty</build-intensity> [laugh] "
        "<emphasis>almost quarter after three this afternoon</emphasis> unclosed"
    )
    assert "<whisper>" not in for_xai and "[sigh]" not in for_xai and "<fast>" not in for_xai

    plain = voices.strip_speech_tags(sample)
    assert plain == (
        "Turn it up! Keep it secret Here comes Tom Petty "
        "almost quarter after three this afternoon unclosed"
    )
    for forbidden in ("<", ">", "[", "]"):
        assert forbidden not in plain

    # Every worded_radio_time phrase across all 1,440 minutes of the day passes through unharmed
    for h in range(24):
        for m in range(60):
            lt = time.struct_time((2026, 12, 15, h, m, 0, 1, 349, 0))
            phrase = ri.worded_radio_time(lt, with_weekday=True)
            assert voices.strip_speech_tags(phrase) == phrase
            assert voices.filter_xai_speech_tags(phrase) == phrase

    # xAI synthesize passes allowlisted tags & strips unknowns; refuses tag-only text
    xai_sent: list[str] = []
    v_xai = voices.voice_of({"engine": "xai", "voice": "helix"})
    voices.synthesize(
        "<loud>Hey!</loud> [pause] <bad>go</bad> [sigh]", tmp_path / "x.mp3",
        voice=v_xai, key="k",
        post=lambda url, *, key, body, timeout: (xai_sent.append(body["text"]) or b"ID3"),
    )
    assert xai_sent == ["<loud>Hey!</loud> [pause] go"]
    with pytest.raises(voices.VoiceError, match="nothing to say"):
        voices.synthesize("[pause] <loud></loud>", tmp_path / "empty.mp3", voice=v_xai, key="k")

    # Gemini synthesize (the station's road: a break, a spoken reply) strips ALL tags so Gemini never speaks them as words
    gem_texts = _scripted_gemini(monkeypatch)
    v_gem = voices.voice_of({"engine": "gemini", "voice": "Puck"})
    voices.synthesize("<loud>Big news!</loud> [pause] [laugh] Next up.", tmp_path / "g1.wav", voice=v_gem, key="gk")
    assert gem_texts == ["Big news! Next up."]


def test_the_gemini_cards_own_doors_speak_the_text_as_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec xlii/instrument_scripts/gemini_speech.py (speak: "one prebuilt voice reads the line's own text"; dialogue: the pinned script, "what the owner read is what is spoken")"""
    # the card's speak and dialogue are no road of a break's words: the owner's line and
    # the pinned script reach Gemini whole, a bracketed or angle-marked word included
    gem_texts = _scripted_gemini(monkeypatch)
    line = "Press [Enter] to go on, then type <name>; arr[i] is read. [sic]"
    voices.speak(line, tmp_path / "c1.wav", engine="gemini", voice="Puck", key="gk")
    voices.dialogue(
        [("HostA", "Welcome back! [laughs] So, press <Enter>."), ("HostB", "[sighs] Fine.")],
        tmp_path / "c2.wav", voices={"HostA": "Puck", "HostB": "Kore"}, key="gk",
    )
    assert gem_texts[0] == line
    assert "HostA: Welcome back! [laughs] So, press <Enter>." in gem_texts[1] and "HostB: [sighs] Fine." in gem_texts[1]


def test_v3_station_strips_tags_from_ledger_status_now_log_and_device_replies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #55 (a test that fails if a tag could be spoken as words on device/Gemini or shown in interludes.jsonl, /now, /status, last_line, or station.log)"""
    monkeypatch.setattr(radio, "state_dir", lambda: tmp_path / "radio")
    tracks = []
    for i in (1, 2):
        p = tmp_path / f"song-{i}.mp3"
        p.write_bytes(b"ID3")
        tracks.append(p)

    s = radio.Settings(
        port=0,
        voice=voices.voice_of({"engine": "xai", "voice": "helix", "speed": 1.1, "tone": "Late-night FM hype"}),
        interlude=ri.InterludeConfig(enabled=True, songs_min=1, songs_max=1, length_min_s=6, length_max_s=8),
    )
    spoken_to_tts: list[str] = []
    logs: list[str] = []
    ledger_path = tmp_path / "radio" / "interludes.jsonl"

    def fake_speak(line: str, dest: Path) -> Path:
        spoken_to_tts.append(line)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"ID3" + line.encode())
        return dest

    tagged_break = (
        "<loud>Turn it way up!</loud> [pause] <whisper>Secret</whisper> [sigh] "
        "It's <emphasis>almost quarter after three this afternoon</emphasis>."
    )
    seen_cues: list[ri.InterludeCue] = []

    def fake_make(cue: ri.InterludeCue) -> str:
        seen_cues.append(cue)
        return tagged_break

    st = radio.Station(
        tracks, s, source="setlist demo", encoder=_fake_encoder, status=lambda: STATUS,
        binds=["127.0.0.1"], log=logs.append, speak=fake_speak,
        make_interlude=fake_make,
        ask_dj=lambda text, who: "<loud>Queued!</loud> [pause] Spinning Tom Petty next.",
        interlude_ledger=lambda row: ri.interlude_append(row, path=ledger_path),
        rng=random.Random(3), interlude_join_s=2.0,
    )
    t = threading.Thread(target=st._play, daemon=True)
    t.start()
    deadline = time.time() + 5.0
    while time.time() < deadline and not ledger_path.is_file():
        time.sleep(0.03)
    snap = st.snapshot()
    # Also test request-line reply (which /now exposes and browser device speechSynthesis speaks!)
    assert _ask(st, "100.64.0.2", _req("put on tom petty"))[0].endswith("202 Accepted")
    rep = _wait_reply(st, "100.64.0.2")
    now_doc = json.loads(_ask(st, "100.64.0.2", "GET /now HTTP/1.1\r\nHost: box:8740\r\n\r\n")[2])
    st.stop()
    t.join(timeout=3.0)

    # Cue received xAI tag permission and custom owner tone
    assert seen_cues and seen_cues[0].allow_speech_tags is True and seen_cues[0].tone == "Late-night FM hype"

    # xAI TTS received allowlisted tags ONLY (unknowns stripped)
    assert spoken_to_tts == [
        "<loud>Turn it way up!</loud> [pause] Secret It's <emphasis>almost quarter after three this afternoon</emphasis>."
    ]

    # Every display/storage surface has ZERO tags and preserves the worded time phrase!
    expected_plain = "Turn it way up! Secret It's almost quarter after three this afternoon."
    ledger_rows = [json.loads(ln) for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert ledger_rows[0]["line"] == expected_plain
    assert snap["live_dj"]["last_line"] == expected_plain
    assert now_doc["live_dj"]["last_line"] == expected_plain
    break_logs = [ln for ln in logs if "live-dj break (" in ln]
    assert break_logs and expected_plain[:60] in break_logs[0]
    for surface_text in (
        ledger_rows[0]["line"],
        snap["live_dj"]["last_line"],
        now_doc["live_dj"]["last_line"],
        break_logs[0],
        rep["line"],
        now_doc["reply"]["line"],
    ):
        for bad_tok in ("<loud>", "</loud>", "<emphasis>", "</emphasis>", "<whisper>", "[pause]", "[sigh]", "[laugh]"):
            assert bad_tok not in surface_text, surface_text
    assert rep["line"] == "Queued! Spinning Tom Petty next."

    # Direct calls to record_break_played and interlude_append also strip tags as defense-in-depth
    sched = ri.InterludeScheduler()
    sched.record_break_played(line="<loud>Boom</loud> [laugh] right on time")
    assert sched.status_dict()["last_line"] == "Boom right on time"
    direct_ledger = tmp_path / "direct.jsonl"
    ri.interlude_append({"at": 1.0, "line": "<fast>Go!</fast> [pause]"}, path=direct_ledger)
    assert json.loads(direct_ledger.read_text(encoding="utf-8"))["line"] == "Go!"


def test_v3_the_line_kept_of_a_break_is_the_line_spoken_less_its_tags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: invariant what interludes.jsonl and last_line keep of a break is what was spoken, less its tags, also when the line is cut at the length cap"""
    monkeypatch.setattr(radio, "state_dir", lambda: tmp_path / "radio")
    tracks = []
    for i in (1, 2):
        p = tmp_path / f"song-{i}.mp3"
        p.write_bytes(b"ID3")
        tracks.append(p)
    s = radio.Settings(
        port=0, voice=voices.voice_of({"engine": "xai", "voice": "eve"}),
        interlude=ri.InterludeConfig(enabled=True, songs_min=1, songs_max=1, length_min_s=6, length_max_s=8),
    )
    spoken: list[str] = []
    ledger_path = tmp_path / "radio" / "interludes.jsonl"

    def fake_speak(line: str, dest: Path) -> Path:
        spoken.append(line)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"ID3")
        return dest

    # longer than the cap, its tags near the start: the tags' own characters count toward the cut
    too_long = "<loud>Big one!</loud> <emphasis>Right now</emphasis> " + " ".join(f"word{i}" for i in range(150))
    st = radio.Station(
        tracks, s, source="setlist demo", encoder=_fake_encoder, status=lambda: STATUS,
        binds=["127.0.0.1"], log=lambda ln: None, speak=fake_speak, make_interlude=lambda cue: too_long,
        interlude_ledger=lambda row: ri.interlude_append(row, path=ledger_path),
        rng=random.Random(3), interlude_join_s=2.0,
    )
    t = threading.Thread(target=st._play, daemon=True)
    t.start()
    deadline = time.time() + 5.0
    while time.time() < deadline and not ledger_path.is_file():
        time.sleep(0.03)
    last_line = st.snapshot()["live_dj"]["last_line"]
    st.stop()
    t.join(timeout=3.0)

    assert spoken and spoken[0].startswith("<loud>Big one!</loud> <emphasis>Right now</emphasis> word0")
    assert len(spoken[0]) <= ri.SPOKEN_MAX_CHARS
    said = voices.strip_speech_tags(spoken[0])
    kept = json.loads(ledger_path.read_text(encoding="utf-8").splitlines()[0])["line"]
    assert kept == said                      # not a word more than went to the voice
    assert said.startswith(last_line) and last_line.startswith("Big one! Right now word0")


def test_v3_a_bracketed_stage_direction_never_reaches_the_xai_voice():
    """source: invariant a break's bracketed stage direction is cut before it is spoken on every engine, as it was before the tags came; on xai only the dj's own inline tags stay"""
    raw = "Hey there [1] that was Tom Petty [Applause.] and up next [pause: 2s] Fleetwood Mac [♪] [ LAUGH ] ok [pause]"
    # any engine but xai: every bracketed run goes, as before
    assert ri.clean_spoken_copy(raw) == "Hey there that was Tom Petty and up next Fleetwood Mac ok"
    # xai: a footnote mark, a direction with a stop or a colon in it, a note sign: none of them is the dj's tag
    assert ri.clean_spoken_copy(raw, keep_xai_tags=True) == (
        "Hey there that was Tom Petty and up next Fleetwood Mac [laugh] ok [pause]"
    )


def test_v3_a_tag_with_an_attribute_is_still_a_tag(tmp_path: Path):
    """source: spec speak-easy #55 (dispatch 2026-12-15 19:06 CST: `synthesize` passes the named set and strips every other tag, and a tag is stripped everywhere else a break's words go)"""
    raw = '<emphasis level="strong">Turn it up</emphasis> <break time="1s"/> <prosody rate="fast">right now</prosody>'
    # shown or logged: no tag, the words kept
    assert voices.strip_speech_tags(raw) == "Turn it up right now"
    assert ri.clean_spoken_copy(raw) == "Turn it up right now"
    # to xAI: a tag on the list goes bare, any other goes
    assert voices.filter_xai_speech_tags(raw) == "<emphasis>Turn it up</emphasis> right now"
    sent: list[str] = []
    voices.synthesize(
        raw, tmp_path / "x.mp3", voice=voices.voice_of({"engine": "xai", "voice": "eve"}), key="k",
        post=lambda url, *, key, body, timeout: (sent.append(body["text"]) or b"ID3"),
    )
    assert sent == ["<emphasis>Turn it up</emphasis> right now"]
    # angle marks that open no tag are words, and stay
    plain = "5 < 6 and 7 > 3, I <3 this one"
    assert voices.strip_speech_tags(plain) == plain and voices.filter_xai_speech_tags(plain) == plain


# --------------------------------------------------------------------------- #
#  V4: on-air tone apart from _DJ_ROLE's "Dry, one line."
# --------------------------------------------------------------------------- #

def test_v4_on_air_tone_and_bounded_custom_tone_keep_dj_chat_role_dry():
    """source: owner 2026-12-15 speak-easy #55 ('rex is lame. no energy.'; V4: break prompt carries lively on-air tone + bounded radio.voice.tone while _DJ_ROLE keeps 'Dry, one line.' for chat)"""
    # Chat role stays dry
    assert "Dry, one line." in stock_seats._DJ_ROLE

    # radio.voice.tone is bounded and scrubbed of control chars / unpaired surrogates
    dirty_tone = "Upbeat\n\x00crate-digger\ud83d " + ("x" * 300)
    v = voices.voice_of({"engine": "xai", "voice": "helix", "tone": dirty_tone})
    assert len(v.tone) == voices.VOICE_TONE_MAX
    assert "\n" not in v.tone and "\x00" not in v.tone and "\ud83d" not in v.tone
    assert v.tone.startswith("Upbeat crate-digger")

    # Default on-air tone (no custom radio.voice.tone) overrides dry chat habit
    cue_xai = ri.InterludeCue(
        prev_track="/m/a.mp3", prev_artist="Tom Petty", prev_title="Runnin' Down a Dream",
        next_track="/m/b.mp3", next_artist="Fleetwood Mac", next_title="The Chain",
        target_s=10, target_words_min=20, target_words_max=30, angle="segue", vibe="mixed",
        source="setlist drive", allow_speech_tags=True,
    )
    prompt_xai = ri.interlude_prompt(cue_xai)
    assert ri.DEFAULT_ON_AIR_TONE in prompt_xai
    assert "overrides any chat-only 'dry, one line' style" in prompt_xai
    assert "[pause]" in prompt_xai and "<loud>...</loud>" in prompt_xai and "sparingly" in prompt_xai

    # Custom owner radio.voice.tone replaces default; non-xAI engine does NOT advertise xAI tags
    cue_gem = ri.InterludeCue(
        prev_track="/m/a.mp3", prev_artist="Tom Petty", prev_title="Runnin' Down a Dream",
        next_track="/m/b.mp3", next_artist="Fleetwood Mac", next_title="The Chain",
        target_s=10, target_words_min=20, target_words_max=30, angle="segue", vibe="mixed",
        source="setlist drive", tone="Warm Saturday-morning vinyl host, big grin, zero cheese.",
        allow_speech_tags=False,
    )
    prompt_gem = ri.interlude_prompt(cue_gem)
    assert "Warm Saturday-morning vinyl host, big grin, zero cheese." in prompt_gem
    assert ri.DEFAULT_ON_AIR_TONE not in prompt_gem
    assert "<loud>" not in prompt_gem and "[pause]" not in prompt_gem
