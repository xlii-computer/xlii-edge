"""Offline loopback tests for the ElevenLabs voice engine (speak-easy #70)."""

from __future__ import annotations

import http.client
import http.server
import json
import socket
import threading
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import brain_posture as bp
from xlii import url_safe, voices


def _start_server(handler_cls):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def _guard_network_for_loopback(monkeypatch: pytest.MonkeyPatch, base_url: str) -> None:
    """Forbid any non-loopback or HTTPS connect and allow only our ephemeral loopback test server."""
    real_http_connect = http.client.HTTPConnection.connect

    def _guard_http(self):
        if self.host != "127.0.0.1":
            raise AssertionError(f"test must never connect outside loopback; attempted {self.host}")
        return real_http_connect(self)

    def _forbid_https(self):
        raise AssertionError(f"test must never make live HTTPS requests; attempted {self.host}")

    monkeypatch.setattr(http.client.HTTPConnection, "connect", _guard_http)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _forbid_https)

    parsed_ok = urllib.parse.urlparse(base_url)
    real_validate = url_safe.validate_url_host

    def _wrapped_validate(url: str):
        p = urllib.parse.urlparse(url)
        if p.scheme == "http" and p.hostname == parsed_ok.hostname and p.port == parsed_ok.port:
            return None
        return real_validate(url)

    monkeypatch.setattr(url_safe, "validate_url_host", _wrapped_validate)


@pytest.fixture
def voice_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import xlii.config as C
    import xlii.power as power_mod
    import xlii.vault as vault_mod

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_POWER_FILE", str(tmp_path / "power"))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)
    monkeypatch.delenv(voices.ELEVENLABS_KEY_ENV, raising=False)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(power_mod, "house_is_dark", lambda: False)

    store: dict[tuple[str, str], str] = {}

    class _FakeVault:
        def set(self, ns: str, key: str, value: str) -> None:
            store[(ns, key)] = value

        def get(self, ns: str) -> dict[str, str]:
            # the real Vault.get's shape: the namespace alone, its dict of names back
            return {k: v for (n, k), v in store.items() if n == ns}

        def list_plugins(self) -> list[str]:
            return sorted({n for n, _ in store})

    fv = _FakeVault()
    monkeypatch.setattr(vault_mod.Vault, "unlock", classmethod(lambda cls, **kw: fv))
    return SimpleNamespace(cfg_dir=cfg_dir, vault_store=store, power_mod=power_mod, vault_cls=vault_mod.Vault)


def test_elevenlabs_registry_voice_of_validation_and_suffix():
    """source: spec speak-easy #70 (elevenlabs is the fourth engine in voices.ENGINES, returns MP3, preserves case-sensitive voice IDs, clamps speed 0.7..1.2, parses caps and fallback)"""
    assert "elevenlabs" in voices.ENGINES

    v = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoiceId001",
        "model": "eleven_flash_v2_5",
        "speed": 1.8,
        "daily_chars_cap": 5000,
        "daily_usd_cap": 2.5,
        "fallback": {"engine": "xai", "voice": "eve"},
    })
    assert v.engine == "elevenlabs"
    assert v.makes_files is True and v.suffix == ".mp3"
    assert v.voice == "SampleVoiceId001"  # case preserved
    assert v.model == "eleven_flash_v2_5"
    assert v.speed == voices.ELEVENLABS_SPEED_MAX
    assert v.daily_chars_cap == 5000 and v.daily_usd_cap == 2.5
    assert v.fallback == "xai" and v.fallback_voice == "eve"

    # Negative daily_chars_cap never disables cap; explicit 0 disables it; bad voice id records requested
    v_bad = voices.voice_of({"engine": "elevenlabs", "voice": "bad/voice!", "daily_chars_cap": -10})
    assert v_bad.voice == "" and v_bad.requested == "bad/voice!"
    assert v_bad.daily_chars_cap == voices.ELEVENLABS_DEFAULT_DAILY_CHARS_CAP
    assert voices.voice_of({"engine": "elevenlabs", "daily_chars_cap": 0}).daily_chars_cap == 0


def test_elevenlabs_synthesize_loopback_strips_speech_tags_retries_speed_and_scrubs_errors(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (POST /v1/text-to-speech/<voice_id> with xi-api-key, MP3 written 0600, xAI speech tags stripped, soft 422 speed retry without double-billing, key scrubbed on HTTP error)"""
    seen: list[dict] = []
    state = {"mode": "ok"}
    sample_key = "el_sample_secret_token_999"

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen.append({"path": self.path, "key": self.headers.get("xi-api-key"), "body": body})
            if state["mode"] == "reject_speed" and "voice_settings" in body:
                raw = b'{"detail":"speed unsupported"}'
                self.send_response(422)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if state["mode"] == "auth_err":
                raw = f"bad key {sample_key}".encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            mp3 = b"ID3sample-mp3-bytes"
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(mp3)))
            self.end_headers()
            self.wfile.write(mp3)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_Handler)
    try:
        _guard_network_for_loopback(monkeypatch, base_url)

        # 1. Tags stripped, MP3 written 0600, usage recorded
        v = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "model": "eleven_flash_v2_5"})
        out1 = tmp_path / "break1.mp3"
        written = voices.synthesize(
            "[pause] <loud>Good morning</loud> [laugh] from Sample Station.",
            out1,
            voice=v,
            key=sample_key,
            elevenlabs_base_url=base_url,
            now=1_765_900_000.0,
        )
        assert written == out1 and out1.read_bytes() == b"ID3sample-mp3-bytes"
        assert (out1.stat().st_mode & 0o777) == 0o600
        assert len(seen) == 1
        assert seen[0]["path"] == f"/text-to-speech/SampleVoice001?output_format={voices.ELEVENLABS_OUTPUT_FORMAT}"
        assert seen[0]["key"] == sample_key
        assert seen[0]["body"]["text"] == "Good morning from Sample Station."
        assert seen[0]["body"]["model_id"] == "eleven_flash_v2_5"

        usage1 = voices.read_elevenlabs_usage(now=1_765_900_000.0)
        assert usage1["chars"] == len("Good morning from Sample Station.")
        assert usage1["calls"] == 1
        assert (voices.elevenlabs_usage_path().stat().st_mode & 0o777) == 0o600

        # 2. Soft retry dropping speed on HTTP 422 records usage only once
        state["mode"] = "reject_speed"
        warns: list[str] = []
        v_spd = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "speed": 1.15})
        out2 = tmp_path / "break2.mp3"
        voices.synthesize(
            "Next up on the air.",
            out2,
            voice=v_spd,
            key=sample_key,
            elevenlabs_base_url=base_url,
            on_warn=warns.append,
            now=1_765_900_000.0,
        )
        assert len(seen) == 3  # 1st with speed (422), 2nd without speed (200)
        assert "voice_settings" in seen[1]["body"] and "voice_settings" not in seen[2]["body"]
        assert any("retrying without speed" in w for w in warns)
        assert voices.read_elevenlabs_usage(now=1_765_900_000.0)["calls"] == 2

        # 3. HTTP 401 scrubs the API key from the raised error
        state["mode"] = "auth_err"
        with pytest.raises(voices.VoiceError) as exc:
            voices.synthesize("Hi", tmp_path / "break3.mp3", voice=v, key=sample_key, elevenlabs_base_url=base_url)
        assert exc.value.status_code == 401 and exc.value.billed is False
        assert sample_key not in str(exc.value)
    finally:
        server.shutdown()
        server.server_close()


def test_elevenlabs_list_and_refresh_voices_caches_atomically_and_stops_under_dark(
    voice_env, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #70 (GET /v1/voices lists account voices when allowed, caches atomically 0600 with 24h TTL, and stops under DARK)"""
    hits = 0

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal hits
            hits += 1
            raw = json.dumps({
                "voices": [
                    {"voice_id": "SampleVoiceA1", "name": "Warm Host", "category": "premade"},
                    {"voice_id": "SampleVoiceB2", "name": "Late Night", "category": "cloned"},
                    {"voice_id": "bad/id", "name": "Invalid", "category": "premade"},
                ]
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_Handler)
    try:
        _guard_network_for_loopback(monkeypatch, base_url)
        voice_env.vault_store[("elevenlabs", "ELEVENLABS_API_KEY")] = "el_sample_key"

        rows = voices.list_elevenlabs_voices(base_url=base_url, now=10_000.0)
        assert [r["voice_id"] for r in rows] == ["SampleVoiceA1", "SampleVoiceB2"]
        assert hits == 1
        assert (voices.elevenlabs_voices_cache_path().stat().st_mode & 0o777) == 0o600

        # Fresh cache avoids network
        cached = voices.refresh_elevenlabs_voices(base_url=base_url, now=10_100.0)
        assert cached == rows and hits == 1

        # Under DARK: list refuses and refresh fails soft to cached list with 0 extra hits
        monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: True)
        with pytest.raises(Exception, match="(?i)dark"):
            voices.list_elevenlabs_voices(base_url=base_url, now=200_000.0)
        warns: list[str] = []
        soft = voices.refresh_elevenlabs_voices(base_url=base_url, force=True, now=200_000.0, on_warn=warns.append)
        assert soft == rows and hits == 1 and warns
    finally:
        server.shutdown()
        server.server_close()


def test_elevenlabs_vault_key_honesty_and_key_slots_info(voice_env, monkeypatch: pytest.MonkeyPatch):
    """source: spec speak-easy #70 (key lives in vault elevenlabs/ELEVENLABS_API_KEY, sealed vault raises honestly, surfaced in key_slots.info_counts)"""
    from xlii import key_slots as ks

    assert voices.engine_key("elevenlabs") == ""
    assert not any("elevenlabs" in label for label, _ in ks.info_counts())

    voice_env.vault_store[("elevenlabs", "ELEVENLABS_API_KEY")] = "el_vault_sample_key"
    assert voices.engine_key("elevenlabs") == "el_vault_sample_key"
    assert ("elevenlabs voice key", 1) in ks.info_counts()

    # Sealed/broken vault raises VoiceError honestly rather than pretending unset
    monkeypatch.setattr(
        voice_env.vault_cls,
        "unlock",
        classmethod(lambda cls, **kw: (_ for _ in ()).throw(RuntimeError("vault is locked"))),
    )
    with pytest.raises(voices.VoiceError, match="vault is locked"):
        voices.engine_key("elevenlabs")


def test_elevenlabs_daily_caps_stop_before_send_and_fallback_switches_or_skips(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (daily char and USD caps stop BEFORE sending with billed=False; default skips break; configured fallback speaks on xai/gemini and logs why)"""
    el_hits = 0

    def _fake_el_post(url, *, key, body, timeout):
        nonlocal el_hits
        el_hits += 1
        return b"ID3sample"

    voice_env.vault_store[("elevenlabs", "ELEVENLABS_API_KEY")] = "el_sample_key"

    # 1. Daily char cap stops before send
    v_cap = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 20})
    voices.synthesize("Short line one.", tmp_path / "a.mp3", voice=v_cap, key="el_sample_key",
                      post=_fake_el_post, now=50_000.0)
    assert el_hits == 1
    with pytest.raises(voices.VoiceError, match="daily character cap") as exc_c:
        voices.synthesize("Second line exceeds.", tmp_path / "b.mp3", voice=v_cap, key="el_sample_key",
                          post=_fake_el_post, now=50_010.0)
    assert exc_c.value.billed is False and el_hits == 1

    # 2. Daily USD cap stops before send (at $0.30/1k chars, 50 chars = $0.015 > $0.01 cap)
    v_usd = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoice001",
        "daily_chars_cap": 0,
        "daily_usd_cap": 0.01,
    })
    with pytest.raises(voices.VoiceError, match="daily spend cap") as exc_u:
        voices.synthesize("x" * 50, tmp_path / "c.mp3", voice=v_usd, key="el_sample_key",
                          post=_fake_el_post, now=50_020.0)
    assert exc_u.value.billed is False and el_hits == 1

    # 3. Default (no fallback): speak_with_fallback raises -> break skipped
    with pytest.raises(voices.VoiceError, match="daily character cap"):
        voices.speak_with_fallback("Too many chars now.", tmp_path / "d.mp3", voice=v_cap,
                                   post=_fake_el_post, now=50_030.0)
    assert el_hits == 1

    # 4. Configured fallback (gemini): speaks on fallback engine, returns .wav, logs why
    v_fb = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoice001",
        "daily_chars_cap": 20,
        "fallback": {"engine": "gemini", "voice": "Kore"},
    })
    warns: list[str] = []
    monkeypatch.setattr(voices, "engine_key", lambda eng, cfg=None: "gem_sample_key" if eng == "gemini" else "el_sample_key")
    monkeypatch.setattr(voices, "_gemini_file", lambda turns, vs, dest, **kw: voices._write_new(dest, b"RIFFsampleWAVE"))
    made = voices.speak_with_fallback(
        "Fallback line for the station.",
        tmp_path / "e.mp3",
        voice=v_fb,
        on_warn=warns.append,
        post=_fake_el_post,
        now=50_040.0,
    )
    assert made == tmp_path / "e.wav" and made.read_bytes() == b"RIFFsampleWAVE"
    assert el_hits == 1
    assert any("falling back to gemini" in w for w in warns)


def test_elevenlabs_respects_dark_and_brain_postures_fail_closed(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (DARK stops speech; paranoid and strict one-brain refuse ElevenLabs fail-closed with 0 sends; corrupt posture file fails closed; non-strict one-brain allows)"""
    sent = 0

    def _fake_post(url, *, key, body, timeout):
        nonlocal sent
        sent += 1
        return b"ID3sample"

    v = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "fallback": "xai"})
    cfg_one_strict = SimpleNamespace(
        brain_posture={"one": {"provider": "xai", "strict": True}, "paranoid": {"provider": "local"}},
        gigwork={"providers": {"local": {"kind": "openai_compat"}}},
    )
    cfg_one_relaxed = SimpleNamespace(
        brain_posture={"one": {"provider": "xai", "strict": False}},
        gigwork={"providers": {}},
    )

    # 1. DARK refuses before send
    monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: True)
    with pytest.raises(Exception, match="(?i)dark"):
        voices.synthesize("Hi", tmp_path / "dark.mp3", voice=v, key="el_k", post=_fake_post, cfg=cfg_one_strict)
    assert sent == 0
    monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: False)

    # 2. Paranoid refuses ElevenLabs (and refuses non-matching xai fallback too!)
    (voice_env.cfg_dir / "brain_posture").write_text("paranoid\n", encoding="utf-8")
    with pytest.raises(voices.VoiceError, match="paranoid") as exc_p:
        voices.synthesize("Hi", tmp_path / "p.mp3", voice=v, key="el_k", post=_fake_post, cfg=cfg_one_strict)
    assert exc_p.value.billed is False and sent == 0
    monkeypatch.setattr(voices, "engine_key", lambda eng, cfg=None: "sample_k")
    with pytest.raises(voices.VoiceError, match="fallback xai refused"):
        voices.speak_with_fallback("Hi", tmp_path / "p2.mp3", voice=v, cfg=cfg_one_strict, post=_fake_post)
    assert sent == 0

    # 3. Strict one-brain refuses ElevenLabs, allows fallback ONLY if it matches designated provider (home -> xai)
    (voice_env.cfg_dir / "brain_posture").write_text("one\n", encoding="utf-8")
    with pytest.raises(voices.VoiceError, match="strict one-brain") as exc_o:
        voices.synthesize("Hi", tmp_path / "o.mp3", voice=v, key="el_k", post=_fake_post, cfg=cfg_one_strict)
    assert exc_o.value.billed is False and sent == 0
    ok_fb, _why = voices.voice_engine_allowed_by_posture("xai", cfg=cfg_one_strict)
    assert ok_fb is True

    # 4. Non-strict one-brain allows ElevenLabs
    made = voices.synthesize("Hi", tmp_path / "o_relaxed.mp3", voice=v, key="el_k",
                             post=_fake_post, cfg=cfg_one_relaxed)
    assert made.exists() and sent == 1

    # 5. Corrupt posture file fails closed to paranoid -> refused
    (voice_env.cfg_dir / "brain_posture").write_text("garbage-token\n", encoding="utf-8")
    assert bp.brain_posture() == bp.PARANOID
    with pytest.raises(voices.VoiceError, match="paranoid"):
        voices.synthesize("Hi", tmp_path / "corrupt.mp3", voice=v, key="el_k", post=_fake_post, cfg=cfg_one_relaxed)
    assert sent == 1


def test_elevenlabs_guarded_fetch_refuses_private_tailnet_redirects_and_limits(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (guarded fetch through url_safe refuses private/tailnet hosts, refuses 3xx redirects without forwarding xi-api-key, enforces byte ceiling and wall-clock timeout)"""
    # 1. Un-patched validate_url_host blocks loopback, RFC1918, and tailnet 100.64.0.0/10
    v = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001"})
    for bad_base in ("http://127.0.0.1:9999/v1", "http://10.0.0.5/v1", "http://100.64.1.2/v1"):
        with pytest.raises(voices.VoiceError, match="blocked"):
            voices.synthesize("Hi", tmp_path / "bad.mp3", voice=v, key="el_k", elevenlabs_base_url=bad_base)

    # 2. 302 redirect refused (secret never forwarded to /leaked), size cap, and slow-drip timeout
    leaked_keys: list[str] = []
    mode = {"kind": "redirect"}

    class _GuardHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if self.path.startswith("/leaked"):
                leaked_keys.append(str(self.headers.get("xi-api-key") or ""))
                self.send_response(200)
                self.end_headers()
                return
            if mode["kind"] == "redirect":
                self.send_response(302)
                self.send_header("Location", "/leaked")
                self.end_headers()
                return
            if mode["kind"] == "oversized":
                self.send_response(200)
                self.send_header("Content-Length", str(voices.ANSWER_MAX + 100))
                self.end_headers()
                return
            if mode["kind"] == "slow":
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.end_headers()
                time.sleep(0.6)
                try:
                    self.wfile.write(b"late")
                except OSError:
                    pass

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_GuardHandler)
    try:
        _guard_network_for_loopback(monkeypatch, base_url)

        # Redirect refused; xi-api-key never reaches /leaked
        with pytest.raises(voices.VoiceError, match="redirected"):
            voices.synthesize("Hi", tmp_path / "r.mp3", voice=v, key="el_secret", elevenlabs_base_url=base_url)
        assert leaked_keys == []

        # Oversized Content-Length refused
        mode["kind"] = "oversized"
        with pytest.raises(voices.VoiceError, match="exceeded limit"):
            voices.synthesize("Hi", tmp_path / "big.mp3", voice=v, key="el_secret", elevenlabs_base_url=base_url)

        # Slow response exceeds wall-clock timeout
        mode["kind"] = "slow"
        monkeypatch.setattr(voices, "TIMEOUT_S", 0.15)
        with pytest.raises(voices.VoiceError, match="timed out"):
            voices.synthesize("Hi", tmp_path / "slow.mp3", voice=v, key="el_secret", elevenlabs_base_url=base_url)
    finally:
        server.shutdown()
        server.server_close()


def test_elevenlabs_cli_list_and_radio_speak_line_wiring(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """source: spec speak-easy #70 (CLI lists cached voices cleanly, exits 1 cleanly under DARK, and radio.speak_line routes through speak_with_fallback)"""
    from xlii import config as C
    from xlii import radio

    # 1. CLI reads cache without hitting network
    voices.write_elevenlabs_voices_cache(
        [{"voice_id": "SampleVoiceA1", "name": "Warm Host", "category": "premade"}],
        now=1000.0,
    )
    rc = voices._cli_main(["list", "--engine", "elevenlabs"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "SampleVoiceA1" in out and "Warm Host" in out

    # 2. CLI --refresh under DARK exits 1 cleanly with stderr message
    monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: True)
    rc_dark = voices._cli_main(["list", "--engine", "elevenlabs", "--refresh"])
    assert rc_dark == 1
    assert "dark" in capsys.readouterr().err.lower()
    monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: False)

    # 3. radio.speak_line routes ElevenLabs through speak_with_fallback
    el_voice = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "fallback": "xai"})
    monkeypatch.setattr(radio, "load_settings", lambda: radio.Settings(voice=el_voice))
    monkeypatch.setattr(
        C.GlobalConfig,
        "load",
        classmethod(lambda cls: SimpleNamespace(api_base_url=lambda: "https://api.x.ai/v1", key_pairs=lambda: [])),
    )
    seen_calls: list[tuple[str, str]] = []

    def _fake_synth(text, dest, **kw):
        seen_calls.append((kw["voice"].engine, text))
        if kw["voice"].engine == "elevenlabs":
            raise voices.VoiceError("ElevenLabs daily character cap reached", billed=False)
        return voices._write_new(dest, b"ID3xai-fallback")

    monkeypatch.setattr(voices, "engine_key", lambda eng, cfg=None: "sample_key")
    monkeypatch.setattr(voices, "synthesize", _fake_synth)
    warns: list[str] = []
    out_file = radio.speak_line("Spinning the next record.", tmp_path / "dj.mp3", on_warn=warns.append)
    assert out_file == tmp_path / "dj.mp3" and out_file.read_bytes() == b"ID3xai-fallback"
    assert seen_calls == [("elevenlabs", "Spinning the next record."), ("xai", "Spinning the next record.")]
    assert any("falling back to xai" in w for w in warns)


def _scratch_vault_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The real vault on a file of its own: no keyring, no master key and no voice key from the environment."""
    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.delenv(vault_mod.ENV_VAR, raising=False)
    monkeypatch.delenv(vault_mod.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setattr(vault_mod, "_KEYRING_DEAD", threading.Event())
    monkeypatch.setattr(vault_mod, "_read_keyring_key", lambda: None)
    monkeypatch.setattr(vault_mod, "_write_keyring_key", lambda key: False)
    monkeypatch.delenv(voices.ELEVENLABS_KEY_ENV, raising=False)
    return vault_mod


def test_elevenlabs_key_stored_by_the_owners_line_is_read_from_a_real_vault_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #70 (the key: in the vault under its own name, set by the owner's own line) — review 2026-12-16: the fixture's stand-in vault took a call the real vault refuses, so no test read the key from a vault file"""
    import argparse

    from xlii.cmds.provision import auth as auth_cmd

    vault_mod = _scratch_vault_file(tmp_path, monkeypatch)

    # the owner's own line, `xlii auth set elevenlabs ELEVENLABS_API_KEY`, with its hidden prompt answered
    monkeypatch.setattr(auth_cmd, "_read_hidden", lambda prompt, **kw: "el_vault_sample_key")
    line = argparse.Namespace(auth_action="set", plugin_id=voices.ELEVENLABS_VAULT_NS,
                              env_var=voices.ELEVENLABS_KEY_ENV)
    assert auth_cmd.cmd_auth(line) == 0
    assert (tmp_path / "vault.enc").is_file()
    assert voices.engine_key("elevenlabs") == "el_vault_sample_key"

    # the vault alone answers: the environment's key is not taken, with the vault's key there or gone
    monkeypatch.setenv(voices.ELEVENLABS_KEY_ENV, "el_env_sample_key")
    assert voices.engine_key("elevenlabs") == "el_vault_sample_key"
    assert vault_mod.Vault.unlock(create_if_missing=False).unset(voices.ELEVENLABS_VAULT_NS, voices.ELEVENLABS_KEY_ENV)
    assert voices.engine_key("elevenlabs") == ""


def test_elevenlabs_key_held_only_in_the_environment_is_never_spoken_on(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (the owner's yes of 2026-12-17, as dispatch wrote it there: "the key comes only from the vault") — review 2026-12-17: with no key in the vault the engine spoke on one from the environment"""
    sent: list[str] = []

    def _fake_post(url, *, key, body, timeout):
        sent.append(key)
        return b"ID3sample"

    def _fake_get(url, *, key, timeout):
        sent.append(key)
        return {"voices": []}

    monkeypatch.setenv(voices.ELEVENLABS_KEY_ENV, "el_env_sample_key")
    voice = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001"})

    # the vault holds no voice key: a line and the voice list are refused before anything is sent, nothing billed
    with pytest.raises(voices.VoiceError, match="no ELEVENLABS_API_KEY here") as exc:
        voices.speak_with_fallback("Spinning the next record.", tmp_path / "a.mp3", voice=voice, post=_fake_post)
    assert exc.value.billed is False and sent == [] and not (tmp_path / "a.mp3").exists()
    with pytest.raises(voices.VoiceError, match="no ELEVENLABS_API_KEY here"):
        voices.list_elevenlabs_voices(get=_fake_get)
    assert sent == [] and voices.engine_key("elevenlabs") == ""

    # the vault's own key is the one sent, with the environment's still set
    voice_env.vault_store[(voices.ELEVENLABS_VAULT_NS, voices.ELEVENLABS_KEY_ENV)] = "el_vault_sample_key"
    voices.speak_with_fallback("Spinning the next record.", tmp_path / "a.mp3", voice=voice, post=_fake_post)
    assert sent == ["el_vault_sample_key"] and (tmp_path / "a.mp3").read_bytes() == b"ID3sample"


def test_no_card_can_be_named_for_the_voice_keys_vault_namespace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec speak-easy #70 (the key: in the vault under its own name, never in a file, a log or a test) — review 2026-12-16: a card's vault namespace is its id, so a card named elevenlabs was handed the voice key in a seat's shell command and in a card call"""
    from xlii import plugin as plugin_mod

    vault_mod = _scratch_vault_file(tmp_path, monkeypatch)
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", plugins_dir)
    vault_mod.Vault.unlock(create_if_missing=True).set(
        voices.ELEVENLABS_VAULT_NS, voices.ELEVENLABS_KEY_ENV, "el_vault_sample_key")
    (plugins_dir / f"{voices.ELEVENLABS_VAULT_NS}.md").write_text(
        f"---\nid: {voices.ELEVENLABS_VAULT_NS}\nname: sample\neffect: read-only\ntrust: subscription\n"
        f"auth_env_vars:\n  - {voices.ELEVENLABS_KEY_ENV}\nactions:\n"
        "  - {id: read, description: r, method: GET, url: 'https://sample.example/r'}\n---\nbody\n",
        encoding="utf-8",
    )
    card = plugin_mod.Plugin(id=voices.ELEVENLABS_VAULT_NS)

    assert plugin_mod.is_reserved_id(voices.ELEVENLABS_VAULT_NS)
    assert not plugin_mod.is_valid_id(voices.ELEVENLABS_VAULT_NS)
    shell_line = f'curl -H "xi-api-key: ${voices.ELEVENLABS_KEY_ENV}" https://sample.example/x'
    assert vault_mod.env_for_command(shell_line, [card]) == {}
    assert vault_mod.env_for_plugins([card]) == {}
    # the engine itself still reads its key
    assert voices.engine_key("elevenlabs") == "el_vault_sample_key"


def test_elevenlabs_paid_answer_is_counted_when_its_file_cannot_be_written(voice_env, tmp_path: Path):
    """source: spec speak-easy #70 (spend: a cap the owner can set that stops) — review 2026-12-16: an answer whose file could not be written was paid and not counted, so the cap never stopped the next one"""
    paid: list[int] = []

    def _fake_post(url, *, key, body, timeout):
        paid.append(len(body["text"]))
        return b"ID3sample"

    v_cap = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 100})
    taken = tmp_path / "taken.mp3"
    taken.write_bytes(b"an earlier file")
    for n in range(2):
        with pytest.raises(FileExistsError):
            voices.synthesize("x" * 40, taken, voice=v_cap, key="el_sample_key", post=_fake_post, now=50_000.0 + n)
    assert paid == [40, 40] and taken.read_bytes() == b"an earlier file"
    assert voices.read_elevenlabs_usage(now=50_000.0)["chars"] == 80

    # a third would pass the 100: the cap stops it before anything is sent
    with pytest.raises(voices.VoiceError, match="daily character cap") as exc:
        voices.synthesize("x" * 40, taken, voice=v_cap, key="el_sample_key", post=_fake_post, now=50_010.0)
    assert exc.value.billed is False and paid == [40, 40]


def test_elevenlabs_answer_cut_in_the_middle_is_a_voice_error_and_counted(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (spend: a cap that stops; when the call fails the break is skipped or falls back) — review 2026-12-16: an answer that broke off mid-body raised http.client's own error, so it was not counted and no fallback could speak"""

    class _CutHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"5\r\nID3sa\r\n")  # one chunk, then the line drops with no closing chunk
            self.wfile.flush()
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.close_connection = True

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_CutHandler)
    try:
        _guard_network_for_loopback(monkeypatch, base_url)
        v = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001"})
        line = "A line that was sent."
        with pytest.raises(voices.VoiceError, match="broke off") as exc:
            voices.synthesize(line, tmp_path / "cut.mp3", voice=v, key="el_sample_key",
                              elevenlabs_base_url=base_url, now=60_000.0)
        assert exc.value.billed is True
        assert not (tmp_path / "cut.mp3").exists()
        assert voices.read_elevenlabs_usage(now=60_000.0)["chars"] == len(line)
    finally:
        server.shutdown()
        server.server_close()


def test_elevenlabs_is_refused_before_send_when_the_daily_count_cannot_be_written(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (spend: a cap the owner can set that stops) — review 2026-12-16: when the count could not be written every line was still paid and none was counted, so the cap never stopped and nothing said so"""
    import errno

    import xlii.atomicio as atomicio

    paid: list[int] = []

    def _fake_post(url, *, key, body, timeout):
        paid.append(len(body["text"]))
        return b"ID3sample"

    v_cap = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 100})
    voices.synthesize("z" * 40, tmp_path / "w0.mp3", voice=v_cap, key="el_sample_key", post=_fake_post, now=70_000.0)
    assert paid == [40] and voices.read_elevenlabs_usage(now=70_000.0)["chars"] == 40

    def _disk_full(path, text, **kw):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(atomicio, "write_text_atomic", _disk_full)
    with pytest.raises(voices.VoiceError, match="count cannot be written.*nothing sent") as exc:
        voices.synthesize("z" * 40, tmp_path / "w1.mp3", voice=v_cap, key="el_sample_key", post=_fake_post,
                          now=70_001.0)
    assert exc.value.billed is False
    assert paid == [40] and not (tmp_path / "w1.mp3").exists()

    # with no cap set there is nothing to keep: the line is spoken as before
    v_free = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 0})
    voices.synthesize("z" * 40, tmp_path / "w2.mp3", voice=v_free, key="el_sample_key", post=_fake_post, now=70_002.0)
    assert paid == [40, 40]


def test_elevenlabs_key_with_a_line_break_is_refused_without_being_quoted(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (the key: never in a file, a log, a test or this repo) — review 2026-12-16: a key with a line break inside reached http.client, whose error quotes the header value, and the station writes that error in its log"""
    posts = 0

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal posts
            posts += 1
            self.send_response(200)
            self.send_header("Content-Length", "3")
            self.end_headers()
            self.wfile.write(b"ID3")

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_Handler)
    try:
        _guard_network_for_loopback(monkeypatch, base_url)
        v = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001"})
        for n, bad_key in enumerate(("el_sample\nkey_tail", "el_sample\u2603key_tail")):
            with pytest.raises(voices.VoiceError, match="character no key has") as exc:
                voices.synthesize("Hi", tmp_path / f"k{n}.mp3", voice=v, key=bad_key, elevenlabs_base_url=base_url)
            assert exc.value.billed is False
            assert "el_sample" not in str(exc.value) and "key_tail" not in str(exc.value)
        assert posts == 0
    finally:
        server.shutdown()
        server.server_close()


def test_elevenlabs_voice_list_is_refused_under_paranoid_and_strict_one_brain(voice_env):
    """source: spec speak-easy #70 (the house's rules: under the brain posture a third provider for speech is refused under paranoid and strict one-brain) — review 2026-12-16: nothing held the posture check on the voice-list call"""
    asked = 0

    def _fake_get(url, *, key, timeout):
        nonlocal asked
        asked += 1
        return {"voices": [{"voice_id": "SampleVoiceA1", "name": "Warm Host", "category": "premade"}]}

    cfg_strict = SimpleNamespace(
        brain_posture={"one": {"provider": "xai", "strict": True}, "paranoid": {"provider": "local"}},
        gigwork={"providers": {"local": {"kind": "openai_compat"}}},
    )
    posture_file = voice_env.cfg_dir / "brain_posture"

    posture_file.write_text("paranoid\n", encoding="utf-8")
    with pytest.raises(voices.VoiceError, match="paranoid") as exc_p:
        voices.list_elevenlabs_voices(key="el_sample_key", cfg=cfg_strict, get=_fake_get)
    assert exc_p.value.billed is False and asked == 0

    posture_file.write_text("one\n", encoding="utf-8")
    with pytest.raises(voices.VoiceError, match="strict one-brain"):
        voices.list_elevenlabs_voices(key="el_sample_key", cfg=cfg_strict, get=_fake_get)
    warns: list[str] = []
    assert voices.refresh_elevenlabs_voices(key="el_sample_key", cfg=cfg_strict, force=True, get=_fake_get,
                                            on_warn=warns.append) == ()
    assert asked == 0 and warns and "strict one-brain" in warns[0]

    posture_file.unlink()
    rows = voices.list_elevenlabs_voices(key="el_sample_key", cfg=cfg_strict, get=_fake_get)
    assert asked == 1 and [r["voice_id"] for r in rows] == ["SampleVoiceA1"]


def test_elevenlabs_server_error_and_late_answer_are_counted_and_a_refused_key_is_asked_once(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (spend: a cap that stops; a server error or a timeout on the answer may be charged, a refused key is not asked again) — review 2026-12-16: nothing held that these two failures are counted, or that a 401 is asked once"""
    mode = {"kind": "500"}
    posts: list[dict] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            posts.append(json.loads(self.rfile.read(length).decode("utf-8")))
            if mode["kind"] == "late":
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.end_headers()
                time.sleep(0.6)
                return
            raw = b'{"detail":"sample"}'
            self.send_response(500 if mode["kind"] == "500" else 401)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_Handler)
    try:
        _guard_network_for_loopback(monkeypatch, base_url)
        v = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "speed": 1.1})
        day = 80_000.0

        with pytest.raises(voices.VoiceError) as exc_500:
            voices.synthesize("Twelve chars", tmp_path / "s.mp3", voice=v, key="el_sample_key",
                              elevenlabs_base_url=base_url, now=day)
        assert exc_500.value.status_code == 500 and exc_500.value.billed is True
        assert voices.read_elevenlabs_usage(now=day)["chars"] == 12

        mode["kind"] = "401"
        asked_before = len(posts)
        with pytest.raises(voices.VoiceError) as exc_401:
            voices.synthesize("Twelve chars", tmp_path / "a.mp3", voice=v, key="el_sample_key",
                              elevenlabs_base_url=base_url, now=day)
        assert exc_401.value.status_code == 401 and exc_401.value.billed is False
        assert len(posts) == asked_before + 1  # asked once: dropping the speed is no answer to a refused key
        assert voices.read_elevenlabs_usage(now=day)["chars"] == 12

        mode["kind"] = "late"
        monkeypatch.setattr(voices, "TIMEOUT_S", 0.15)
        with pytest.raises(voices.VoiceError, match="timed out") as exc_late:
            voices.synthesize("Twelve chars", tmp_path / "l.mp3", voice=v, key="el_sample_key",
                              elevenlabs_base_url=base_url, now=day)
        assert exc_late.value.billed is True
        assert voices.read_elevenlabs_usage(now=day)["chars"] == 24
    finally:
        server.shutdown()
        server.server_close()


def test_elevenlabs_voice_with_no_cap_of_its_own_gets_the_default_cap(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 (spend: a cap the owner can set that stops, 10,000 characters a day when none is set) — review 2026-12-16: nothing held that a voice built without the setting is still capped"""
    paid: list[int] = []

    def _fake_post(url, *, key, body, timeout):
        paid.append(len(body["text"]))
        return b"ID3sample"

    monkeypatch.setattr(voices, "ELEVENLABS_DEFAULT_DAILY_CHARS_CAP", 50)
    bare = voices.Voice("elevenlabs", "SampleVoice001")
    assert bare.daily_chars_cap is None
    voices.synthesize("x" * 40, tmp_path / "d0.mp3", voice=bare, key="el_sample_key", post=_fake_post, now=90_000.0)
    with pytest.raises(voices.VoiceError, match="daily character cap") as exc:
        voices.synthesize("x" * 40, tmp_path / "d1.mp3", voice=bare, key="el_sample_key", post=_fake_post,
                          now=90_001.0)
    assert exc.value.billed is False and paid == [40]


def _forbid_all_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail immediately if any test code attempts an outbound HTTP or HTTPS connection."""
    def _nope(self):
        raise AssertionError(f"preflight test must never connect over network; attempted {self.host}")

    monkeypatch.setattr(http.client.HTTPConnection, "connect", _nope)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _nope)


def test_can_speak_preflight_checks_caps_posture_dark_key_voice_id_and_fallback_offline(
    voice_env, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #70 follow-up (zero-network voices.can_speak checks voice id, vault-only key, DARK, brain posture, daily char/USD caps, usage-file writability, and fallback readiness)"""
    import errno
    import xlii.atomicio as atomicio

    _forbid_all_network(monkeypatch)
    day = 120_000.0
    cfg_multi = SimpleNamespace(
        brain_posture={"one": {"provider": "xai", "strict": True}, "paranoid": {"provider": "local"}},
        gigwork={"providers": {"local": {"kind": "openai_compat"}}},
        key_pairs=lambda: [],
    )
    posture_file = voice_env.cfg_dir / "brain_posture"

    # 1. Invalid/missing voice id
    v_noid = voices.voice_of({"engine": "elevenlabs"})
    ok, why = voices.can_speak(v_noid, cfg=cfg_multi, now=day)
    assert ok is False and "voice id" in why.lower()

    # 2. Missing vault key (ambient env var is NEVER read)
    monkeypatch.setenv(voices.ELEVENLABS_KEY_ENV, "el_env_should_be_ignored")
    v_ok = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 100})
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is False and "ELEVENLABS_API_KEY" in why

    # 3. Malformed vault key (newline) refused
    voice_env.vault_store[("elevenlabs", "ELEVENLABS_API_KEY")] = "el_sample\nbad"
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is False and "character no key has" in why and "el_sample" not in why

    # 4. Valid vault key + under cap + multi posture -> ready!
    voice_env.vault_store[("elevenlabs", "ELEVENLABS_API_KEY")] = "el_sample_key"
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is True and why == ""

    # 5. DARK mode -> refused
    monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: True)
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is False and "dark" in why.lower()
    monkeypatch.setattr(voice_env.power_mod, "house_is_dark", lambda: False)

    # 6. Paranoid & strict one-brain posture -> refused (no fallback)
    posture_file.write_text("paranoid\n", encoding="utf-8")
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is False and "paranoid" in why
    posture_file.write_text("one\n", encoding="utf-8")
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is False and "strict one-brain" in why
    posture_file.unlink()

    # 7. Daily char cap exhausted -> refused; with a keyed & permitted fallback -> ready!
    voices._record_elevenlabs_usage(100, model=voices.ELEVENLABS_DEFAULT_MODEL, now=day)
    ok, why = voices.can_speak(v_ok, cfg=cfg_multi, now=day)
    assert ok is False and "daily character cap" in why

    v_fb_gemini = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoice001",
        "daily_chars_cap": 100,
        "fallback": {"engine": "gemini", "voice": "Kore"},
    })
    # Fallback missing its key -> still refused (names fallback reason)
    monkeypatch.setattr(voices, "engine_key", lambda eng, cfg=None: "el_sample_key" if eng == "elevenlabs" else "")
    ok, why = voices.can_speak(v_fb_gemini, cfg=cfg_multi, now=day)
    assert ok is False and "fallback gemini" in why and "GEMINI_API_KEY" in why

    # Fallback keyed & permitted -> ready!
    monkeypatch.setattr(
        voices,
        "engine_key",
        lambda eng, cfg=None: "gem_sample_key" if eng == "gemini" else "el_sample_key",
    )
    ok, why = voices.can_speak(v_fb_gemini, cfg=cfg_multi, now=day)
    assert ok is True and why == ""

    # Fallback refused by strict one-brain posture (designated xai, fallback gemini) -> refused
    posture_file.write_text("one\n", encoding="utf-8")
    ok, why = voices.can_speak(v_fb_gemini, cfg=cfg_multi, now=day)
    assert ok is False and "fallback gemini" in why
    posture_file.unlink()

    # 8. Daily USD cap already reached -> refused
    v_usd = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoice001",
        "daily_chars_cap": 0,
        "daily_usd_cap": 0.01,
    })
    ok, why = voices.can_speak(v_usd, cfg=cfg_multi, now=day)
    assert ok is False and "daily spend cap" in why

    # 9. Unwritable usage file when capped & under cap -> refused fail-closed
    v_big = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 5000})
    real_write = atomicio.write_text_atomic

    def _disk_full(path, text, **kw):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(atomicio, "write_text_atomic", _disk_full)
    ok, why = voices.can_speak(v_big, cfg=cfg_multi, now=day)
    assert ok is False and "cannot be written" in why
    monkeypatch.setattr(atomicio, "write_text_atomic", real_write)


def test_station_asks_voice_before_asking_dj_and_burns_zero_turns_when_capped_refused_or_unkeyed(
    voice_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """source: spec speak-easy #70 follow-up (the station asks the voice whether it can speak BEFORE asking the DJ, so capped, posture-refused, or unkeyed ElevenLabs burns zero DJ brain turns instead of retrying on every track until UTC midnight)"""
    from xlii import radio
    from xlii import radio_interlude as ri

    _forbid_all_network(monkeypatch)
    monkeypatch.setattr(radio, "state_dir", lambda: tmp_path / "radio")
    tracks = []
    for n in range(1, 5):
        p = tmp_path / f"0{n}_sample_song.mp3"
        p.write_bytes(b"ID3sample")
        tracks.append(p)

    # Current voice swapped live via voice_loader (matches radio.serve)
    cur_voice = {"v": voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 50})}
    monkeypatch.setattr(radio, "load_settings", lambda: radio.Settings(port=0, voice=cur_voice["v"]))

    cfg_stub = SimpleNamespace(
        brain_posture={"one": {"provider": "xai", "strict": True}, "paranoid": {"provider": "local"}},
        gigwork={"providers": {"local": {"kind": "openai_compat"}}},
        key_pairs=lambda: [],
        api_base_url=lambda: "http://127.0.0.1:1/v1",
    )
    import xlii.config as C

    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg_stub))

    dj_calls = 0
    el_posts: list[int] = []
    logs: list[str] = []

    def _fake_make(cue) -> str:
        nonlocal dj_calls
        dj_calls += 1
        return "Sample thirty-character break!"  # exactly 30 chars

    def _fake_el_post(url, *, key, body, timeout):
        el_posts.append(len(body["text"]))
        return b"ID3sample-audio"

    monkeypatch.setattr(voices, "_elevenlabs_post", _fake_el_post)

    s = radio.Settings(
        port=0,
        voice=cur_voice["v"],
        interlude=ri.InterludeConfig(enabled=True, songs_min=1, songs_max=1, max_per_hour=50),
    )
    st = radio.Station(
        tracks,
        s,
        source="folder Sample",
        encoder=lambda p: ["true"],
        binds=["127.0.0.1"],
        log=logs.append,
        speak=lambda line, dest: radio.speak_line(line, dest, on_warn=logs.append),
        can_speak=radio.can_speak_line,
        make_interlude=_fake_make,
        voice_loader=lambda: cur_voice["v"],
    )

    def _run_track(t: Path) -> None:
        st.current = t
        st._maybe_prepare_interlude(t)
        th = st._interlude_thread
        if th is not None and th.is_alive():
            th.join(timeout=5)
        st._ready_interlude = None

    # A. Missing vault key, no fallback -> 0 DJ brain turns across 5 tracks, logged once
    for i in range(5):
        _run_track(tracks[i % len(tracks)])
    assert dj_calls == 0 and el_posts == []
    assert "ELEVENLABS_API_KEY" in st.snapshot()["live_dj"]["last_error"]
    assert sum(1 for ln in logs if "ELEVENLABS_API_KEY" in ln) == 1

    # B. Key present, paranoid posture -> 0 DJ brain turns across 5 tracks
    voice_env.vault_store[("elevenlabs", "ELEVENLABS_API_KEY")] = "el_sample_key"
    posture_file = voice_env.cfg_dir / "brain_posture"
    posture_file.write_text("paranoid\n", encoding="utf-8")
    for i in range(5):
        _run_track(tracks[i % len(tracks)])
    assert dj_calls == 0 and el_posts == []
    assert "paranoid" in st.snapshot()["live_dj"]["last_error"]
    posture_file.unlink()

    # C. Partial-remainder cap (50 chars cap, 30-char breaks):
    #    Track 1 succeeds (30/50 used); Track 2 overflows (30+30>50, 0 extra sends) and sets floor=30;
    #    Tracks 3..12 burn ZERO DJ brain turns!
    _run_track(tracks[0])
    assert dj_calls == 1 and el_posts == [30]
    _run_track(tracks[1])
    assert dj_calls == 2 and el_posts == [30]
    assert "daily character cap" in st.snapshot()["live_dj"]["last_error"]

    for i in range(10):
        _run_track(tracks[i % len(tracks)])
    assert dj_calls == 2 and el_posts == [30]  # 0 wasted DJ turns across 10 capped tracks!

    # Raising the daily cap resumes breaks immediately on the very next track
    cur_voice["v"] = voices.voice_of({"engine": "elevenlabs", "voice": "SampleVoice001", "daily_chars_cap": 100})
    _run_track(tracks[2])
    assert dj_calls == 3 and el_posts == [30, 30]

    # D. When ElevenLabs is capped (60/60) AND a ready fallback (gemini) is configured,
    #    preflight lets the DJ speak and falls back cleanly to gemini (.wav).
    cur_voice["v"] = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoice001",
        "daily_chars_cap": 60,
        "fallback": {"engine": "gemini", "voice": "Kore"},
    })
    gemini_calls: list[str] = []
    monkeypatch.setattr(
        voices,
        "engine_key",
        lambda eng, cfg=None: "gem_sample_key" if eng == "gemini" else "el_sample_key",
    )

    def _fake_gemini(turns, vs, dest, **kw):
        gemini_calls.append(turns[0][1])
        return voices._write_new(dest, b"RIFFsampleWAVE")

    monkeypatch.setattr(voices, "_gemini_file", _fake_gemini)
    st.current = tracks[3]
    st._maybe_prepare_interlude(tracks[3])
    assert st._interlude_thread is not None
    st._interlude_thread.join(timeout=5)
    assert dj_calls == 4
    assert el_posts == [30, 30]  # ElevenLabs NOT called again
    assert len(gemini_calls) == 1
    assert st._ready_interlude is not None and st._ready_interlude[1].suffix == ".wav"


def test_can_speak_asks_no_posture_of_a_primary_xai_or_gemini_voice_as_the_speech_path_asks_none(
    voice_env, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant the pre-check refuses only what the speech path refuses: a primary xai or gemini voice is asked no brain posture there, a fallback is (speak-easy #70 review)"""
    _forbid_all_network(monkeypatch)
    day = 120_000.0
    cfg = SimpleNamespace(
        brain_posture={"one": {"provider": "xai", "strict": True}, "paranoid": {"provider": "local"}},
        gigwork={"providers": {"local": {"kind": "openai_compat"}}},
        key_pairs=lambda: [],
    )
    posture_file = voice_env.cfg_dir / "brain_posture"
    monkeypatch.setattr(voices, "engine_key", lambda eng, cfg=None: f"{eng}_sample_key")
    spoken: list[str] = []
    real_synthesize = voices.synthesize

    def _synthesize(text, dest, **kw):
        if kw["voice"].engine == "elevenlabs":
            return real_synthesize(text, dest, **kw)  # refused by the posture before any send
        spoken.append(kw["voice"].engine)
        return dest

    monkeypatch.setattr(voices, "synthesize", _synthesize)

    # strict one-brain on xai: the speech path speaks a gemini voice, so the check says it can
    posture_file.write_text("one\n", encoding="utf-8")
    gem = voices.voice_of({"engine": "gemini", "voice": "Kore"})
    voices.speak_with_fallback("sample line", voice_env.cfg_dir / "sample.wav", voice=gem, cfg=cfg)
    assert spoken == ["gemini"]
    assert voices.can_speak(gem, cfg=cfg, now=day) == (True, "")

    # paranoid on a local brain: the speech path speaks an xai voice, so the check says it can
    posture_file.write_text("paranoid\n", encoding="utf-8")
    xai = voices.voice_of({"engine": "xai"})
    voices.speak_with_fallback("sample line", voice_env.cfg_dir / "sample.mp3", voice=xai, cfg=cfg)
    assert spoken == ["gemini", "xai"]
    assert voices.can_speak(xai, cfg=cfg, now=day) == (True, "")

    # a fallback is asked the posture, by the speech path and by the check alike
    el = voices.voice_of({
        "engine": "elevenlabs",
        "voice": "SampleVoice001",
        "fallback": {"engine": "gemini", "voice": "Kore"},
    })
    with pytest.raises(voices.VoiceError, match="fallback gemini refused"):
        voices.speak_with_fallback("sample line", voice_env.cfg_dir / "sample-2.mp3", voice=el, cfg=cfg)
    assert spoken == ["gemini", "xai"]
    ok, why = voices.can_speak(el, cfg=cfg, now=day)
    assert ok is False and "fallback gemini" in why and "Gemini speech refused" in why
    posture_file.unlink()
