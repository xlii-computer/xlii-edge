"""dj speaks back (proposals/radio.md R6): spoken answers through the voices
registry, private to the device that asked; on air only from the owner's
device; walkie-talkie with no music playing."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from tests.test_radio import STATUS
from tests.test_radio_page import _ask
from tests.test_radio_requests import _req, _wait_reply
from xlii import radio, voices


def _station(tmp_path, *, engine="xai", requests=(), binds=("127.0.0.1", "100.64.0.1"), **kw):
    s = radio.Settings(port=0, voice=voices.voice_of({"engine": engine, "voice": "rex"}), requests=tuple(requests))
    spoken: list = []

    def speak(line, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"ID3" + line.encode())
        spoken.append(line)
        return dest

    st = radio.Station(kw.pop("tracks", [tmp_path / "a.mp3"]), s, source="t", status=lambda: STATUS,
                       binds=list(binds), ask_dj=lambda text, who: "Pastel Blues is up next.",
                       speak=speak, **kw)
    st.spoken_lines = spoken
    return st


@pytest.fixture(autouse=True)
def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))


def test_the_voices_registry_names_its_engines_and_writes_speech_as_a_new_file(tmp_path, monkeypatch):
    """source: spec https://docs.x.ai/developers/model-capabilities/audio/text-to-speech (read 2026-10-25: POST /v1/tts, text, voice_id, language, output_format; raw audio back)"""
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    sent: dict = {}

    def post(url, *, key, body, timeout):
        sent.update(url=url, key=key, body=body)
        return b"ID3mp3"

    v = voices.voice_of({"engine": "xai", "voice": "rex"})
    out = voices.synthesize("  Pastel Blues   is up next. ", tmp_path / "s.mp3", voice=v, key="k", post=post)
    assert out.read_bytes() == b"ID3mp3" and (out.stat().st_mode & 0o777) == 0o600
    assert sent["url"] == "https://api.x.ai/v1/tts" and sent["key"] == "k"
    assert sent["body"]["text"] == "Pastel Blues is up next." and sent["body"]["voice_id"] == "rex"
    with pytest.raises(FileExistsError):
        voices.synthesize("again", out, voice=v, key="k", post=post)           # never over a file
    with pytest.raises(voices.VoiceError, match="makes no file"):
        voices.synthesize("hi", tmp_path / "d.mp3", voice=voices.voice_of({}))
    assert voices.voice_of({"engine": "nope"}) == voices.Voice("device", "")
    assert voices.voice_of({"engine": "xai", "voice": "nobody"}).voice == "eve"


def test_a_spoken_answer_goes_only_to_the_device_that_asked(tmp_path):
    """source: spec proposals/radio.md decision 9 (a spoken reply is private by default: it plays on the requester's device only)"""
    st = _station(tmp_path)
    assert _ask(st, "100.64.0.2", _req("put on pastel blues"))[0].endswith("202 Accepted")
    _wait_reply(st, "100.64.0.2")
    status, headers, body = _ask(st, "100.64.0.2", "GET /say?n=1 HTTP/1.1\r\nHost: box:8740\r\n\r\n")
    assert status.endswith("200 OK") and headers["content-type"] == "audio/mpeg" and body.startswith(b"ID3")
    assert st.spoken_lines == ["Pastel Blues is up next."]
    _ask(st, "100.64.0.2", "GET /say HTTP/1.1\r\nHost: box:8740\r\n\r\n")
    assert len(st.spoken_lines) == 1                                    # made once
    other = _ask(st, "127.0.0.1", "GET /say HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert other[0].endswith("404 Not Found")                           # another device has no reply here


def test_dual_mode_leaves_every_other_listeners_stream_unchanged(tmp_path):
    """source: spec proposals/radio.md R6 gate (in dual mode the requester's page lowers the music, plays the reply and restores it while another listener's stream is byte-for-byte unchanged)"""
    st = _station(tmp_path)
    queued_before = list(st.upnext)
    assert _ask(st, "100.64.0.2", _req("put on pastel blues"))[0].endswith("202 Accepted")
    _wait_reply(st, "100.64.0.2")
    _ask(st, "100.64.0.2", "GET /say HTTP/1.1\r\nHost: box:8740\r\n\r\n")
    assert list(st.upnext) == queued_before and not st.breaks and not st.skip.is_set()
    page = radio.PAGE_HTML
    assert 'data-mode="dual"' in page and "player.volume = Math.min(vol, 0.15)" in page


def test_on_air_comes_only_from_the_owners_device_and_breaks_into_the_stream(tmp_path):
    """source: owner 2026-10-24 "private by default, on air only when i trigger it" + spec proposals/radio.md R6 gate (on air is refused from any device but the owner's)"""
    st = _station(tmp_path, requests=("office-pc",))
    onair = "POST /onair HTTP/1.1\r\nHost: box:8740\r\nX-Radio-Page: 1\r\nContent-Length: 0\r\n\r\n"
    for ip in ("100.64.0.2", "100.64.0.3"):
        assert _ask(st, ip, _req("put on pastel blues"))[0].endswith("202 Accepted")
        _wait_reply(st, ip)
    status, _h, body = _ask(st, "100.64.0.3", onair)
    assert status.endswith("403 Forbidden") and b"only the owner puts dj on air" in body and not st.breaks
    status, _h, body = _ask(st, "100.64.0.2", onair)
    assert status.endswith("200 OK") and json.loads(body) == {"on_air": True}
    (made,) = st.breaks
    assert list(st.upnext)[0] == Path(made) and st.skip.is_set()
    device = _station(tmp_path / "d", engine="device")
    assert _ask(device, "100.64.0.2", _req("x"))[0].endswith("202 Accepted")
    _wait_reply(device, "100.64.0.2")
    status, _h, body = _ask(device, "100.64.0.2", onair)
    assert status.endswith("409 Conflict") and b"radio.voice.engine xai" in body


def test_a_break_is_no_verdict_on_the_owners_music(tmp_path):
    """source: invariant dj's on-air words are not a track the owner played, and the track they cut was not skipped — the taste ledger counts neither"""
    script = tmp_path / "enc.py"
    script.write_text("import sys, time\nfor i in range(40):\n    sys.stdout.buffer.write(b'x' * 256)\n"
                      "    sys.stdout.flush()\n    time.sleep(0.01)\n")
    (tmp_path / "a.mp3").write_bytes(b"ID3")
    rows: list = []
    st = _station(tmp_path, tracks=[tmp_path / "a.mp3"], ledger=rows.append, binds=("127.0.0.1",),
                  encoder=lambda t: [sys.executable, str(script)])
    st.open()
    threading.Thread(target=st.run, daemon=True).start()
    deadline = time.time() + 5
    while st.current is None and time.time() < deadline:
        time.sleep(0.01)
    brk = tmp_path / "break.mp3"
    brk.write_bytes(b"ID3")
    st.breaks.add(str(brk))
    with st.lock:
        st.upnext.appendleft(brk)
    st.breaking = True
    st.next()
    while len(rows) < 2 and time.time() < deadline + 5:
        time.sleep(0.02)
    st.stop()
    assert rows[0]["how"] == "cut for a break" and all(r["track"] != str(brk) for r in rows)
    assert radio.early_skips(rows, time.time()) == {}


def test_walkie_talkie_runs_with_no_station_playing(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R6 gate (walkie-talkie runs with no station playing)"""
    st = _station(tmp_path, tracks=[], talk_only=True)
    now = json.loads(_ask(st, "100.64.0.2", "GET /now HTTP/1.1\r\nHost: box:8740\r\n\r\n")[2])
    assert now["talk_only"] is True and now["on"] is False and now["requests"] is True and now["onair"] is False
    assert _ask(st, "100.64.0.2", _req("what can you play"))[0].endswith("202 Accepted")
    assert _wait_reply(st, "100.64.0.2")["line"] == "Pastel Blues is up next."
    onair = "POST /onair HTTP/1.1\r\nHost: box:8740\r\nX-Radio-Page: 1\r\nContent-Length: 0\r\n\r\n"
    assert _ask(st, "100.64.0.2", onair)[0].endswith("409 Conflict")
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as card

    monkeypatch.setattr(radio, "read_state", lambda: None)
    with pytest.raises(Refusal, match="talk=yes is the station with no music"):
        card.v_start(NS(desk=str(tmp_path), list="sunday", folder="", shuffle="", port="", talk="yes"))
