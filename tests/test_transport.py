"""The transport bar (owner 2026-10-25): next, pause and stop for what is
playing, as code — never a model turn."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from xlii import instrument_run as ir
from xlii import radio
from xlii import transport as T

FAKE_MPV = r'''
import json, os, socket, sys
path = sys.argv[1]
state = {"idle-active": False, "pause": False, "media-title": "Nina Simone - Feeling Good", "playlist-pos": 0}
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(path); srv.listen(8)
log = open(sys.argv[2], "a")
while True:
    c, _ = srv.accept()
    buf = b""
    while b"\n" not in buf:
        got = c.recv(4096)
        if not got:
            break
        buf += got
    if not buf:
        c.close(); continue
    msg = json.loads(buf.split(b"\n")[0])
    cmd = msg["command"]
    log.write(json.dumps(cmd) + "\n"); log.flush()
    data = None
    if cmd[0] == "get_property":
        data = state.get(cmd[1])
    elif cmd[0] == "set_property":
        state[cmd[1]] = cmd[2]
    elif cmd[0] == "stop":
        state["idle-active"] = True
    elif cmd[0] == "playlist-next":
        state["media-title"] = "Nina Simone - Sinnerman"
    c.sendall((json.dumps({"request_id": msg["request_id"], "error": "success", "data": data}) + "\n").encode())
    c.close()
'''


@pytest.fixture
def mpv(monkeypatch):
    """A player on this box's speakers: a stand-in mpv on a JSON socket,
    held by this sitting as the mpv card's session (CI has no mpv)."""
    d = Path(tempfile.mkdtemp(prefix="tp"))
    sock, log = d / "mpv.sock", d / "sent.jsonl"
    (d / "fake.py").write_text(FAKE_MPV)
    proc = subprocess.Popen([sys.executable, str(d / "fake.py"), str(sock), str(log)])
    deadline = time.time() + 5
    while not sock.exists() and time.time() < deadline:
        time.sleep(0.02)
    monkeypatch.setitem(ir.sessions, "mpv", ir.Session(instrument="mpv", kind="ipc-socket", proc=proc,
                                                       sock_path=str(sock)))
    yield NS(sent=lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else [])
    proc.kill()
    proc.wait()
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def no_radio(monkeypatch):
    monkeypatch.setattr(radio, "read_state", lambda: None)


def test_the_bar_shows_the_player_and_its_buttons_run_on_its_socket(mpv, no_radio):
    """source: owner 2026-10-25 "many times for simple next, pause, and stop stuff .a few buttons would be great for the user" """
    got = T.look()
    assert got == {"radio": None, "player": {"title": "Nina Simone - Feeling Good", "paused": False}}
    assert T.act("player", "pause") == "player paused" and T.look()["player"]["paused"] is True
    assert T.act("player", "resume") == "player playing"
    assert T.act("player", "next") == "player: next track"
    assert T.look()["player"]["title"] == "Nina Simone - Sinnerman"
    assert T.act("player", "stop") == "player stopped" and T.look()["player"] is None     # idle: the bar hides
    sent = [c for c in mpv.sent() if c[0] != "get_property"]
    assert sent == [["set_property", "pause", True], ["set_property", "pause", False], ["playlist-next"], ["stop"]]


def test_nothing_playing_starts_nothing(no_radio, monkeypatch):
    """source: invariant a transport button never launches a player or a station — with nothing on it answers so"""
    monkeypatch.setattr(ir, "_launch", lambda *a, **k: pytest.fail("launched a player"))
    monkeypatch.setattr(ir, "_session_from_ledger", lambda name: None)
    monkeypatch.delitem(ir.sessions, "mpv", raising=False)
    assert T.look() == {"radio": None, "player": None}
    assert T.act("player", "pause") == "player: nothing is playing"
    assert T.act("radio", "next") == "radio is off"
    with pytest.raises(ValueError, match="radio buttons are next, stop"):
        T.act("radio", "pause")                       # no station-wide pause: the device pauses itself


def test_the_radio_buttons_are_next_and_stop_through_the_cards_own_verbs(monkeypatch):
    """source: owner 2026-10-25 "i think a 'mute' is more what you are thinking.. otherwise its a multistream propblem" — next and stop act on the station; pausing is the device's own player"""
    from xlii.instrument_scripts import radio as card

    calls: list[str] = []
    monkeypatch.setattr(card, "v_next", lambda a: calls.append("next") or "skipped A — the next one is on")
    monkeypatch.setattr(card, "v_stop", lambda a: calls.append("stop") or "radio off — sunday")
    assert T.act("radio", "next") == "skipped A — the next one is on" and T.act("radio", "stop") == "radio off — sunday"
    assert calls == ["next", "stop"] and T.RADIO_VERBS == ("next", "stop")
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 8740, "binds": ["127.0.0.1"], "tailnet_name": "box"})
    monkeypatch.setattr(radio, "station_status", lambda port: {"title": "A — One", "listeners": ["phone"]})
    monkeypatch.setattr(ir, "live_send", lambda *a, **k: None)
    assert T.look()["radio"] == {"title": "A — One", "port": 8740, "page": "http://box:8740/", "listening": 1}


def test_a_button_runs_at_once_while_a_turn_is_busy(tmp_path, mpv, no_radio):
    """source: owner 2026-10-25 "the ai isnt fast enough or could run into network error … stopping things is normally a more desired 'lets do this quicker' type thing" """
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append
    server._busy.set()                                 # the worker is mid-turn
    server._agent_running.set()
    server._dispatch_client_message("transport_act", {"type": "transport_act", "target": "player", "verb": "pause"},
                                    conn_glass=False, mode="full")
    deadline = time.time() + 5
    while not any(e.get("type") == "transport" for e in sent) and time.time() < deadline:
        time.sleep(0.02)
    (bar,) = [e for e in sent if e.get("type") == "transport"]
    assert bar["note"] == "player paused" and bar["player"]["paused"] is True
    assert ["set_property", "pause", True] in mpv.sent()


def test_the_face_sends_the_bar_only_when_what_plays_changes(tmp_path, mpv, no_radio):
    """source: invariant the bar follows what plays, one message per change — it hides when nothing does"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append
    assert server._transport_tick(force=True)
    server._transport_next = 0
    assert not server._transport_tick()                # the same: nothing sent
    T.act("player", "stop")
    server._transport_next = 0
    assert server._transport_tick()
    assert [e["player"] for e in sent] == [{"title": "Nina Simone - Feeling Good", "paused": False}, None]


def test_a_glass_full_grant_may_press_a_button_and_a_preview_may_not():
    """source: invariant the transport reaches what Stop reaches — the owner's full grant, never a preview"""
    from xlii.serve_face.glass import glass_verb_allowed

    assert glass_verb_allowed("transport_act", mode="full")[0]
    assert not glass_verb_allowed("transport_act", mode="preview")[0]


def test_the_phone_page_stops_the_station_only_for_the_owners_devices(tmp_path):
    """source: owner 2026-10-25 "in both the remote radio and the tauri face" — the station's page gets Stop beside Next, the owner's devices only"""
    from tests.test_radio import STATUS
    from tests.test_radio_page import _ask

    st = radio.Station([tmp_path / "a.mp3"], radio.Settings(port=0), source="t", status=lambda: STATUS,
                       binds=["127.0.0.1", "100.64.0.1"])
    post = "POST /stop HTTP/1.1\r\nHost: box:8740\r\nX-Radio-Page: 1\r\nContent-Length: 0\r\n\r\n"
    assert _ask(st, "100.64.0.3", post)[0].endswith("403 Forbidden") and not st.stopping.is_set()
    assert _ask(st, "100.64.0.3", post.replace("/stop", "/next"))[0].endswith("403 Forbidden")
    status, _h, body = _ask(st, "100.64.0.2", post)
    assert status.endswith("200 OK") and json.loads(body) == {"stopped": True} and st.stopping.is_set()
    page = _ask(radio.Station([tmp_path / "a.mp3"], radio.Settings(port=0), status=lambda: STATUS,
                              binds=["127.0.0.1"]), "100.64.0.2", "GET / HTTP/1.1\r\nHost: box\r\n\r\n")[2]
    assert b'id="play"' in page and b'id="stop"' in page and b"this device only" in page
