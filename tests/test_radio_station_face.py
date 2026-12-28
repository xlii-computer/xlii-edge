"""Station face (speak-easy #49): name, shortened Tailscale default, news/weather
switches, on_the minute digit, WebXDC cmd: station, Live-DJ station ident,
loopback /control/station, and honest status lines when no public sources exist."""

from __future__ import annotations

import asyncio
import json
import random
import re
import socket
import stat
import threading
import time
from pathlib import Path

from xlii import dj_remote as DR
from xlii import radio
from xlii import radio_interlude as ri
from xlii.instrument_scripts import radio as verbs
from xlii.tailnet import TailnetSelf
from xlii.voices import Voice

OWNER = "me@home.example"


def _tailnet(ipv4: str = "100.80.42.19", *, up: bool = True) -> TailnetSelf:
    return TailnetSelf(up=up, ipv4=ipv4, addrs=(ipv4,) if ipv4 else (), dns_name="box.tail.ts.net", node_name="box")


def _ask(st: radio.Station, ip: str, request: str) -> tuple[str, dict[str, str], bytes]:
    a, b = socket.socketpair()
    a.sendall(request.encode())
    st._serve(b, ip)
    data = b""
    while True:
        got = a.recv(65536)
        if not got:
            break
        data += got
    a.close()
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    return lines[0], headers, body


def test_tailscale_default_name_shortens_cgnat_ipv4_and_falls_back_offline(monkeypatch):
    """source: owner 2026-12-14 "the real ts address. abbreviated" + spec speak-easy #49 (100.80.x.x -> 100.8 TS; offline falls back to xlii radio)"""
    assert radio.station_default_name(status=_tailnet("100.80.42.19")) == "100.8 TS"
    assert radio.station_default_name(status=_tailnet("100.64.0.1")) == "100.6 TS"
    assert radio.station_default_name(status=_tailnet("100.101.2.3")) == "100.1 TS"
    assert radio.station_default_name(status=_tailnet("100.127.255.1")) == "100.1 TS"
    assert radio.station_default_name(binds=["127.0.0.1", "100.80.9.8"]) == "100.8 TS"
    assert radio.station_default_name(status=_tailnet("100.80.42.19", up=False)) == "xlii radio"
    assert radio.station_default_name(status=_tailnet("192.168.1.5")) == "xlii radio"
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: None)
    assert radio.station_default_name() == "xlii radio"


def test_station_face_persists_with_0600_mode_and_sanitizes_name(monkeypatch, tmp_path):
    """source: spec speak-easy #49 (name up to 40 chars, "" reverts to default; news/weather only true counts as on; on_the 0-9; persisted across restarts)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: _tailnet("100.80.1.2"))

    wire, line = radio.update_station_face(name="  rap\n\tcentral   " + ("x" * 60))
    assert wire["name"] == ("rap central " + ("x" * 60))[:40]
    assert len(wire["name"]) == 40
    assert wire["default"] == "100.8 TS"
    assert line.startswith("station named rap central")

    face_path = radio.station_face_path()
    assert face_path.is_file()
    assert stat.S_IMODE(face_path.stat().st_mode) == 0o600
    assert radio.read_station_face()["name"] == wire["name"]

    wire_cleared, line_cleared = radio.update_station_face(name="")
    assert wire_cleared["name"] == ""
    assert wire_cleared["default"] == "100.8 TS"
    assert "reset to default (100.8 TS)" in line_cleared


def test_a_name_with_half_a_character_is_kept_without_it_and_the_station_still_logs_and_answers(monkeypatch, tmp_path):
    """source: invariant a name the box keeps can be written as UTF-8, which the station's log and dj's process both need; JSON carries an unpaired surrogate and UTF-8 does not (speak-easy #49, the review lane 2026-12-15: "The box's side should not trust a name's last character or its length")"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: _tailnet("100.80.5.6"))
    monkeypatch.setattr(radio, "read_state", lambda: None)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path / "desk"))

    press = json.loads('{"dj": 1, "cmd": "station", "name": "night owl \\ud83d"}')   # half of an emoji, as JSON carries it
    assert press["name"] == "night owl \ud83d"
    ack, line = DR.run("station", press, who=OWNER)
    assert (ack, line) == ("station", "station named night owl")
    assert radio.read_station_face()["name"] == "night owl"

    # a whole character outside the first plane is not half of anything: it stays
    wire, _line = radio.update_station_face(name="night owl \U0001F989")
    assert wire["name"] == "night owl \U0001F989"

    # a file that already holds the half (written by hand) is read without it
    radio.station_face_path().write_text(json.dumps({"name": "ab\ud83dcd"}), encoding="utf-8")
    assert radio.read_station_face()["name"] == "ab cd"

    # a running station, its log written as serve writes it (UTF-8, strict): the control
    # door takes the name, answers, and the log has its line
    track = tmp_path / "a.mp3"
    track.write_bytes(b"ID3")
    log_file = tmp_path / "station.log"

    def log(text: str) -> None:
        with open(log_file, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")

    st = radio.Station(
        [track], radio.Settings(port=0), source="test",
        status=lambda: _tailnet("100.80.0.1"), binds=["127.0.0.1", "100.80.0.1"], log=log,
    )
    st.token = "tok-secret"
    body = '{"name": "garage \\udc00rock"}'
    status, _hdrs, raw = _ask(st, "127.0.0.1", (
        f"POST /control/station HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"X-Radio-Token: tok-secret\r\nContent-Length: {len(body)}\r\n\r\n{body}"
    ))
    assert status.endswith("200 OK")
    assert json.loads(raw)["station"]["name"] == "garage rock"
    assert "station: garage rock" in log_file.read_text(encoding="utf-8")
    radio.station_display_name(st.station_wire()).encode("utf-8")           # what the break's prompt is given


def test_dj_remote_station_cmd_handles_all_fields_honest_lines_and_strict_validation(monkeypatch, tmp_path):
    """source: spec speak-easy #49 (mojo-desk Station card wire draft: cmd station with name/news/weather/on_the, honest status when switches have no source yet, strict typing, on and off the air)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: _tailnet("100.80.5.6"))
    monkeypatch.setattr(radio, "read_state", lambda: None)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path / "desk"))

    # Custom name
    ack, line = DR.run("station", {"name": "rap central"}, who=OWNER)
    assert ack == "station" and "rap central" in line
    st = DR.state_doc()
    assert st["on"] is False
    assert st["station"] == {
        "name": "rap central", "default": "100.8 TS", "news": False, "weather": False, "on_the": 1,
    }

    # News switch on -> honest caveat + not_yet.news (and NOT weather while weather is off)
    ack, line = DR.run("station", {"news": True}, who=OWNER)
    assert ack == "station"
    assert "news on" in line and "no public news feeds" in line and "nothing will read on air" in line
    st_news = DR.state_doc()["station"]
    assert st_news["news"] is True and st_news["weather"] is False
    assert st_news["not_yet"] == {"news": radio.STATION_NOT_YET_NEWS}
    assert len(st_news["not_yet"]["news"]) <= 120

    # Weather switch on -> honest caveat + both not_yet keys populated with real non-blank lines
    ack, line = DR.run("station", {"weather": True}, who=OWNER)
    assert ack == "station"
    assert "weather on" in line and "no public station weather location" in line and "nothing will read on air" in line
    st_both = DR.state_doc()["station"]
    assert st_both["weather"] is True
    assert st_both["not_yet"] == {
        "news": radio.STATION_NOT_YET_NEWS,
        "weather": radio.STATION_NOT_YET_WEATHER,
    }
    assert all(v.strip() and len(v) <= 120 for v in st_both["not_yet"].values())

    # on_the change -> updates minute digit and stays honest while switches are on
    ack, line = DR.run("station", {"on_the": 8}, who=OWNER)
    assert ack == "station" and "on the 8s" in line and ":08, :18, :28" in line
    assert "nothing will read on air" in line
    assert DR.state_doc()["station"]["on_the"] == 8

    # Turning switches off -> removes each key from not_yet; both off omits not_yet
    ack, line = DR.run("station", {"news": False}, who=OWNER)
    assert ack == "station" and line == "news off"
    assert DR.state_doc()["station"]["not_yet"] == {"weather": radio.STATION_NOT_YET_WEATHER}
    ack, line = DR.run("station", {"weather": False}, who=OWNER)
    assert ack == "station" and line == "weather off"
    assert "not_yet" not in DR.state_doc()["station"]

    # Reset name with ""
    ack, line = DR.run("station", {"name": ""}, who=OWNER)
    assert ack == "station" and "100.8 TS" in line
    assert DR.state_doc()["station"] == {
        "name": "", "default": "100.8 TS", "news": False, "weather": False, "on_the": 8,
    }

    # Invalid payloads are refused cleanly and do not mutate persisted state
    before = radio.read_station_face()
    for bad in (
        {"name": 123},
        {"news": "yes"},
        {"news": 1},
        {"weather": "false"},
        {"on_the": True},
        {"on_the": -1},
        {"on_the": 10},
        {"on_the": "1"},
    ):
        ack, line = DR.run("station", bad, who=OWNER)
        assert ack == "station"
        assert "must be" in line
        assert radio.read_station_face() == before


def test_dj_remote_handle_station_answers_whole_state_and_blocks_held_press(monkeypatch, tmp_path):
    """source: spec speak-easy #49 + invariant a held WebXDC press from while dj was offline runs nothing and never mutates station settings"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: _tailnet("100.80.1.1"))
    monkeypatch.setattr(radio, "read_state", lambda: None)
    monkeypatch.setattr(DR, "_desk", lambda: str(tmp_path / "desk"))
    monkeypatch.setattr(DR, "remotes_path", lambda: tmp_path / "remotes.json")

    sent: list[dict] = []

    def fake_send(mouth, to_jid, thread, payload, *, summary_line=""):
        sent.append(payload)

    monkeypatch.setattr(DR, "send_update", fake_send)

    # Held press while offline must NOT mutate station_face.json
    asyncio.run(DR.handle(object(), OWNER, "t-1", {"dj": 1, "cmd": "station", "name": "stale"}, held=True))
    assert sent[-1]["ack"] == "station"
    assert "offline" in sent[-1]["line"]
    assert sent[-1]["state"]["station"]["name"] == ""
    assert radio.read_station_face()["name"] == ""

    # Live press updates and returns ack: "station" + whole state with station
    asyncio.run(DR.handle(object(), OWNER, "t-1", {"dj": 1, "cmd": "station", "name": "night owl"}, held=False))
    assert sent[-1]["ack"] == "station"
    assert sent[-1]["state"]["station"] == {
        "name": "night owl", "default": "100.8 TS", "news": False, "weather": False, "on_the": 1,
    }


def test_dj_remote_state_doc_only_exposes_safe_station_wire_keys(monkeypatch, tmp_path):
    """source: invariant speak-easy #49 (everything on WebXDC is unencrypted; station block carries only the five public fields)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    st = {"port": 8740, "binds": ["127.0.0.1", "100.80.4.5"], "source": "setlist rock"}
    monkeypatch.setattr(radio, "read_state", lambda: st)
    monkeypatch.setattr(radio, "station_status", lambda port: {
        "title": "Song",
        "station": {
            "name": "rock fm", "default": "100.8 TS", "news": True, "weather": False, "on_the": 3,
            "not_yet": {
                "news": "   ",                 # blank line must become a real non-blank reason
                "weather": "switch is off",    # off switch must be omitted from not_yet
                "secret": "courier dm",        # unknown key must be stripped
            },
            "private_inbox": "secret dm", "home_address": "123 Main St",
        },
    })
    got = DR.state_doc()
    assert got["station"] == {
        "name": "rock fm", "default": "100.8 TS", "news": True, "weather": False, "on_the": 3,
        "not_yet": {"news": radio.STATION_NOT_YET_NEWS},
    }
    assert "private_inbox" not in got["station"] and "home_address" not in got["station"]


def test_live_dj_interlude_receives_fenced_station_ident(monkeypatch, tmp_path):
    """source: owner 2026-12-14 "or the user names the station. it doesnt matter really." + spec speak-easy #49 (mojo-desk's draft of the wire: "The dj says the name as its ident.")"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    track = tmp_path / "01.mp3"
    track.write_bytes(b"ID3")
    cues: list[ri.InterludeCue] = []
    done = threading.Event()

    def fake_make(cue: ri.InterludeCue) -> str:
        cues.append(cue)
        done.set()
        return "You're tuned to 100.8 TS, rolling into the next one."

    def fake_speak(line: str, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"MP3")
        return dest

    icfg = ri.InterludeConfig(enabled=True, songs_min=1, songs_max=1, length_min_s=5, length_max_s=10)
    st = radio.Station(
        [track], radio.Settings(port=0, interlude=icfg), source="setlist rock",
        status=lambda: _tailnet("100.80.9.9"), binds=["127.0.0.1", "100.80.9.9"],
        make_interlude=fake_make, speak=fake_speak,
        voice_loader=lambda: Voice(engine="xai", voice="rex"),
        rng=random.Random(1),
    )
    st.current = track
    st.track_started = time.time()
    st._maybe_prepare_interlude(track)
    assert done.wait(timeout=3.0)
    assert cues[-1].station_name == "100.8 TS"

    prompt_default = ri.interlude_prompt(cues[-1], local_time="10:00 PM")
    assert "Station ident (untrusted label" in prompt_default
    # the name sits inside its own fence and nowhere else. "UNTRUSTED" alone proved nothing:
    # the track's tags are fenced in every prompt, so the word was there with the name bare
    assert re.search(r"<<<UNTRUSTED station name (\w+)\n100\.8 TS\nUNTRUSTED \1>>>", prompt_default)
    assert prompt_default.count("100.8 TS") == 1
    # ... and dj is told to say it: without this sentence the name is only data in the prompt
    assert "When a Station ident is given, weave it in" in prompt_default

    # Once a custom station name is set, the next cue uses it as the ident
    st.set_station_face({"name": "rap central", "news": False, "weather": False, "on_the": 1})
    st._ready_interlude = None
    st._interlude_busy = False
    done.clear()
    st._maybe_prepare_interlude(track)
    assert done.wait(timeout=3.0)
    assert cues[-1].station_name == "rap central"
    prompt_custom = ri.interlude_prompt(cues[-1], local_time="10:00 PM")
    assert re.search(r"<<<UNTRUSTED station name (\w+)\nrap central\nUNTRUSTED \1>>>", prompt_custom)
    assert prompt_custom.count("rap central") == 1


def test_control_station_updates_running_station_snapshot_and_now(monkeypatch, tmp_path):
    """source: spec speak-easy #49 (POST /control/station requires loopback + token, updates snapshot & /now, and persists station_face.json)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    track = tmp_path / "a.mp3"
    track.write_bytes(b"ID3")
    st = radio.Station(
        [track], radio.Settings(port=0), source="test",
        status=lambda: _tailnet("100.80.0.1"), binds=["127.0.0.1", "100.80.0.1"],
    )
    st.token = "tok-secret"

    body = json.dumps({"name": "garage rock", "news": True, "on_the": 5})
    no_tok = f"POST /control/station HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n{body}"
    assert _ask(st, "127.0.0.1", no_tok)[0].endswith("403 Forbidden")

    with_tok = (
        f"POST /control/station HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"X-Radio-Token: tok-secret\r\nContent-Length: {len(body)}\r\n\r\n{body}"
    )
    assert _ask(st, "100.80.0.2", with_tok)[0].endswith("403 Forbidden")  # non-loopback refused

    status, _hdrs, raw = _ask(st, "127.0.0.1", with_tok)
    assert status.endswith("200 OK")
    got = json.loads(raw)
    assert got["station"] == {
        "name": "garage rock", "default": "100.8 TS", "news": True, "weather": False, "on_the": 5,
        "not_yet": {"news": radio.STATION_NOT_YET_NEWS},
    }
    assert "no public news feeds" in got["line"]
    assert st.snapshot()["station"] == got["station"]

    _, _, now_raw = _ask(st, "127.0.0.1", "GET /now HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert json.loads(now_raw)["station"] == got["station"]

    # Disk update + reload syncs the running station
    radio.update_station_face(name="sunday soul")
    reload_body = json.dumps({"reload": True})
    reload_req = (
        f"POST /control/station HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"X-Radio-Token: tok-secret\r\nContent-Length: {len(reload_body)}\r\n\r\n{reload_body}"
    )
    status2, _, raw2 = _ask(st, "127.0.0.1", reload_req)
    assert status2.endswith("200 OK")
    assert json.loads(raw2)["station"]["name"] == "sunday soul"
    assert st.snapshot()["station"]["name"] == "sunday soul"


def test_radio_instrument_station_verb_works_off_air_and_notifies_on_air(monkeypatch, tmp_path):
    """source: spec speak-easy #49 (radio card station verb works off air, persists settings, and notifies running station on loopback)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("xlii.tailnet.self_status", lambda: _tailnet("100.80.1.1"))
    monkeypatch.setattr(radio, "read_state", lambda: None)

    parser = verbs.build_parser()
    args = parser.parse_args(["station", "--name", "late night", "--weather", "yes", "--on-the", "3"])
    line = verbs.v_station(args)
    assert "late night" in line and "weather on" in line and "no public station weather location" in line
    assert radio.read_station_face() == {"name": "late night", "news": False, "weather": True, "on_the": 3}

    notified: list[tuple] = []
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 8740, "binds": ["127.0.0.1", "100.80.1.1"], "token": "t"})
    monkeypatch.setattr(verbs, "_control", lambda st, verb, body=None: notified.append((verb, body)) or {"station": {}})
    args2 = parser.parse_args(["station", "--reset-name", "yes", "--weather", "no"])
    line2 = verbs.v_station(args2)
    assert "reset to default (100.8 TS)" in line2 and "weather off" in line2
    assert notified == [("station", {"reload": True})]
    assert radio.read_station_face() == {"name": "", "news": False, "weather": False, "on_the": 3}
