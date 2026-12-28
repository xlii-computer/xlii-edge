"""One Gemini key in the vault reaches every shared seam (proposals/
antigravity-google-parity.md, gate A2: "with only GEMINI_API_KEY in the
vault"): speech-to-text, text-to-speech and the evaluator's judge each send
the vault's ``gig`` · ``GEMINI_API_KEY`` in the ``x-goog-api-key`` header
with no environment variable set.

Offline: a temp vault, and httpx faked at ``httpx.post``; no key is real."""

from __future__ import annotations

import base64
import json

import pytest

VAULT_KEY = "gem-vault-only-key"


class _Resp:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)
        self.content = self.text.encode()

    def json(self):
        return self._payload


def _answer(part: dict) -> dict:
    return {"candidates": [{"content": {"parts": [part]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10}}


@pytest.fixture
def vaulted(monkeypatch, tmp_path):
    """The Gemini key in a temp vault's gig slot and nowhere else, the house
    LIVE, no local Whisper, and a fake Google answering each model's shape;
    every request is kept."""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod
    from xlii import evaluator as ev
    from xlii.chat_backend import forget_gig_vault_cache

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    vault_mod.Vault.unlock(create_if_missing=True).set("gig", "GEMINI_API_KEY", VAULT_KEY)
    forget_gig_vault_cache()
    monkeypatch.setitem(ev._BACKENDS, "gemini", ev.GeminiBackend())
    seen: list = []

    def post(url, *, headers, json, timeout, follow_redirects):
        seen.append({"url": url, "headers": headers})
        if "-tts:" in url:
            pcm = (1000).to_bytes(2, "little", signed=True) * 2400
            return _Resp(_answer({"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000",
                                                 "data": base64.b64encode(pcm).decode()}}))
        if "flash-lite:" in url:
            return _Resp(_answer({"text": '{"rel0": {"answer": "yes", "probabilities": [0.8, 0.2]}}'}))
        return _Resp(_answer({"text": "turn the spindle off"}))

    monkeypatch.setattr("httpx.post", post)
    yield seen
    forget_gig_vault_cache()


def test_with_the_key_only_in_the_vault_every_seam_sends_it(vaulted, tmp_path):
    """source: spec proposals/antigravity-google-parity.md (A2 gate: with only GEMINI_API_KEY in the vault, stt, voices and the evaluator all work)"""
    import os
    import wave

    from xlii import evaluator as ev
    from xlii import stt
    from xlii import voices as V

    assert "GEMINI_API_KEY" not in os.environ
    note = tmp_path / "note.ogg"
    note.write_bytes(b"OggS fake opus")
    assert stt.transcribe(note) == "turn the spindle off"
    out = V.speak("The spindle is warm.", tmp_path / "line.wav", engine="gemini")
    with wave.open(str(out), "rb") as w:
        assert (w.getframerate(), w.getnframes()) == (24000, 2400)
    verdict = ev.evaluate({"headlines": ["Nvidia downgraded"]},
                          {"rel0": {"type": "noul", "instructions": "Is headline 0 about Nvidia itself?",
                                    "criteria": {"about_the_subject": "the story's subject is this company"}}},
                          backend="gemini")
    assert verdict["answers"]["rel0"]["noul"] == pytest.approx(0.8)
    models = [r["url"].rsplit("/", 1)[-1] for r in vaulted]
    assert models[0] == "gemini-3.8-flash:generateContent" and "-tts:" in models[1] and "flash-lite:" in models[-1]
    assert {r["headers"]["x-goog-api-key"] for r in vaulted} == {VAULT_KEY}
    assert not any(VAULT_KEY in r["url"] for r in vaulted)
