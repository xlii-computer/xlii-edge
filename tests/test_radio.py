"""The radio (proposals/radio.md R0): one encode for every listener, the
tailnet as the edge, on only when asked."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from xlii import radio
from xlii.tailnet import TailnetPeer, TailnetSelf, _parse_status

ME = "111"


def _peer(name, ip, *, user_id=ME, sharee=False, user="me@github"):
    return TailnetPeer(node_name=name, dns_name=f"{name}.tail.ts.net", stable_id=name, addrs=(ip,),
                       user=user, tags=(), user_id=user_id, sharee=sharee)


STATUS = TailnetSelf(up=True, ipv4="100.64.0.1", addrs=("100.64.0.1",), dns_name="box.tail.ts.net",
                     node_name="box", user_id=ME, peers=(
                         _peer("phone", "100.64.0.2"),
                         _peer("office-pc", "100.64.0.3", user_id="222", user="coworker@corp"),
                         _peer("their-laptop", "100.64.0.4", user_id="333", sharee=True, user="friend@x")))


def test_anyone_in_the_tailnet_listens_and_nothing_outside_it():
    """source: owner 2026-10-24 "id say anyone a tailnet, maybe? it open a door for literal interoffice streaming … im not meaning this to be public by any means" """
    s = radio.Settings()
    assert radio.admit("127.0.0.1", s, STATUS) == (True, "this box")
    assert radio.admit("100.64.0.2", s, STATUS) == (True, "phone")
    assert radio.admit("100.64.0.3", s, STATUS) == (True, "office-pc")              # the office, same tailnet
    ok, why = radio.admit("100.64.0.4", s, STATUS)
    assert not ok and "shared in from another tailnet" in why
    assert radio.admit("8.8.8.8", s, STATUS) == (False, "8.8.8.8 is not on the tailnet")
    assert not radio.admit("100.64.0.2", s, None)[0]                                # no tailnet: loopback only


def test_allow_deny_and_only_mine_narrow_the_door():
    """source: spec proposals/radio.md decision 2 (radio.allow lets a shared-in device in, radio.deny keeps one out, radio.only_mine narrows it to the owner's own)"""
    assert radio.admit("100.64.0.4", radio.Settings(allow=("their-laptop",)), STATUS)[0]
    assert radio.admit("100.64.0.4", radio.Settings(allow=("friend@x",)), STATUS)[0]
    assert not radio.admit("100.64.0.2", radio.Settings(deny=("phone",)), STATUS)[0]
    mine = radio.Settings(only_mine=True)
    assert radio.admit("100.64.0.2", mine, STATUS)[0] and not radio.admit("100.64.0.3", mine, STATUS)[0]


def test_the_tailnet_status_names_each_peers_user_and_a_shared_in_device():
    """source: live tailscale status --json 2026-10-24 (peers carry UserID; a shared-in node carries ShareeNode)"""
    st = _parse_status({"BackendState": "Running",
                        "Self": {"TailscaleIPs": ["100.64.0.1"], "HostName": "box", "UserID": 111},
                        "User": {"111": {"LoginName": "me@github"}, "333": {"LoginName": "friend@x"}},
                        "Peer": {"a": {"HostName": "phone", "TailscaleIPs": ["100.64.0.2"], "UserID": 111},
                                 "b": {"HostName": "lap", "TailscaleIPs": ["100.64.0.4"], "UserID": 333,
                                       "ShareeNode": True}}})
    assert st.user_id == "111"
    by = {p.node_name: p for p in st.peers}
    assert (by["phone"].user, by["phone"].sharee) == ("me@github", False)
    assert (by["lap"].user, by["lap"].sharee, by["lap"].user_id) == ("friend@x", True, "333")


def _encoder(tmp_path):
    script = tmp_path / "enc.py"
    script.write_text("import sys, time\nfor i in range(200):\n    sys.stdout.buffer.write(bytes([i]) * 512)\n"
                      "    sys.stdout.flush()\n    time.sleep(0.02)\n")
    return lambda track: [sys.executable, str(script)]


def _station(tmp_path, **kw):
    s = radio.Settings(port=0, idle_minutes=kw.pop("idle", 30.0))
    st = radio.Station([tmp_path / "a.mp3"], s, source="test", encoder=_encoder(tmp_path),
                       status=lambda: STATUS, binds=["127.0.0.1"], **kw)
    st.open()
    return st


def _get(port, path="/radio", n=4096, ip="127.0.0.1"):
    c = socket.create_connection((ip, port), timeout=5)
    c.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    data = b""
    while len(data) < n:
        got = c.recv(65536)
        if not got:
            break
        data += got
    c.close()
    return data


def test_two_listeners_hear_the_same_bytes_from_one_encoder(tmp_path):
    """source: spec proposals/radio.md R0 gate (a station plays to two clients at once from one ffmpeg: one encoder process, both receive the same bytes)"""
    st = _station(tmp_path)
    got: dict[str, bytes] = {}
    threads = [threading.Thread(target=lambda k=k: got.__setitem__(k, _get(st.port, n=8000))) for k in "ab"]
    for t in threads:
        t.start()
    time.sleep(0.15)                                  # both tuned in before the encoder starts
    runner = threading.Thread(target=st.run, daemon=True)
    runner.start()
    for t in threads:
        t.join(10)
    st.stop()
    head_a, _, body_a = got["a"].partition(b"\r\n\r\n")
    head_b, _, body_b = got["b"].partition(b"\r\n\r\n")
    assert head_a.startswith(b"HTTP/1.0 200 OK") and b"audio/mpeg" in head_a
    n = min(len(body_a), len(body_b))
    assert n > 1000 and body_a[:n] == body_b[:n]
    assert st.encodes == 1                            # one encode, two listeners


def test_a_caller_the_door_refuses_gets_403_and_status_is_loopback_only(tmp_path):
    """source: spec proposals/radio.md R0 gate (a device shared in from another tailnet gets a 403 until it is on the allow list; every non-tailnet address gets a 403)"""
    st = _station(tmp_path)
    for ip in ("100.64.0.4", "203.0.113.9"):
        a, b = socket.socketpair()
        a.sendall(b"GET /radio HTTP/1.1\r\n\r\n")
        st._serve(b, ip)
        assert a.recv(4096).startswith(b"HTTP/1.0 403")
        a.close()
    a, b = socket.socketpair()
    a.sendall(b"GET /status HTTP/1.1\r\n\r\n")
    st._serve(b, "100.64.0.2")                        # even a tailnet device never reads /status
    assert a.recv(4096).startswith(b"HTTP/1.0 403")
    a, b = socket.socketpair()
    a.sendall(b"GET /status HTTP/1.1\r\n\r\n")
    st._serve(b, "127.0.0.1")
    assert json.loads(a.recv(65536).partition(b"\r\n\r\n")[2])["source"] == "test"
    st.stop()


def test_it_never_listens_on_every_interface():
    """source: spec proposals/radio.md decision 2 (binds 127.0.0.1 and the box's tailnet address — never 0.0.0.0, never Funnel)"""
    st = radio.Station([], radio.Settings(), status=lambda: STATUS)
    assert st.binds == ["127.0.0.1", "100.64.0.1"]
    assert radio.Station([], radio.Settings(), status=lambda: None).binds == ["127.0.0.1"]


def test_nobody_listening_and_a_dark_house_take_it_off_the_air(tmp_path):
    """source: spec proposals/radio.md decision 3 (it stops on stop, when the desk goes dark, or when the last listener has been gone for radio.idle_minutes)"""
    st = _station(tmp_path, idle=0.01)
    t0 = time.monotonic()
    st.run()
    assert time.monotonic() - t0 < 5 and st.stopping.is_set() and st.socks == []
    dark = _station(tmp_path, dark=lambda: True)
    t0 = time.monotonic()
    dark.run()
    assert time.monotonic() - t0 < 5 and dark.socks == []


def test_after_a_restart_no_station_is_on_until_asked(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R0 gate (no station is running after a restart until asked)"""
    monkeypatch.setattr(radio, "state_dir", lambda: tmp_path)
    (tmp_path / "station.json").write_text(json.dumps({"pid": 999999, "port": 8740, "source": "old"}))
    assert radio.read_state() is None and not (tmp_path / "station.json").exists()
    (tmp_path / "station.json").write_text(json.dumps({"pid": os.getpid(), "port": 8740}))
    assert radio.read_state() is None                 # a live pid that is not the station is not one


def test_a_setlist_plays_its_files_in_order_and_skips_what_is_not_there(tmp_path):
    """source: spec proposals/radio.md R0 (start list=<setlist> — dj's setlists as .m3u on the desk)"""
    lists = tmp_path / ".xlii" / "agents" / "dj" / "setlist"
    lists.mkdir(parents=True)
    (tmp_path / "b.flac").write_bytes(b"x")
    (lists / "a.mp3").write_bytes(b"x")
    m3u = lists / "sunday.m3u"
    m3u.write_text(f"#EXTM3U\na.mp3\n{tmp_path / 'b.flac'}\nhttp://example.com/x.mp3\nmissing.mp3\nnotes.txt\n")
    assert radio.resolve_list("sunday", str(tmp_path)) == m3u
    assert radio.tracks_from_m3u(m3u) == [lists / "a.mp3", tmp_path / "b.flac"]


def test_the_card_refuses_a_second_station_and_a_start_with_nothing_to_play(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R0 (one station per box)"""
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as card

    monkeypatch.setattr(radio, "read_state", lambda: {"pid": 1, "source": "setlist sunday"})
    with pytest.raises(Refusal, match="already on"):
        card.v_start(NS(desk=str(tmp_path), list="sunday", folder="", shuffle="", port=""))
    monkeypatch.setattr(radio, "read_state", lambda: None)
    with pytest.raises(Refusal, match="one of them"):
        card.v_start(NS(desk=str(tmp_path), list="", folder="", shuffle="", port=""))
    with pytest.raises(Refusal, match="no setlist sunday.m3u"):
        card.v_start(NS(desk=str(tmp_path), list="sunday", folder="", shuffle="", port=""))
    (tmp_path / "empty").mkdir()
    with pytest.raises(Refusal, match="nothing playable"):
        card.v_start(NS(desk=str(tmp_path), list="", folder="empty", shuffle="", port=""))
    assert card.v_stop(NS(desk="")) == "radio is off"
    assert card.v_status(NS(desk="")).startswith("radio is off — nothing is on the air")


def test_radio_settings_take_junk_as_the_defaults():
    """source: shape"""
    s = radio.settings(NS(radio={"port": "80", "idle_minutes": "x", "allow": "Phone", "deny": [1, "TV"],
                                 "only_mine": "yes"}))
    assert (s.port, s.idle_minutes, s.allow, s.deny, s.only_mine) == (8740, 30, ("phone",), ("tv",), False)
    assert Path(radio.__file__).name == "radio.py"


# --------------------------------------------------------------------------- #
#  R1 — dj's hands
# --------------------------------------------------------------------------- #

def _marked_encoder(tmp_path):
    """Each track's bytes are its name's first letter, a few seconds' worth."""
    script = tmp_path / "marked.py"
    script.write_text("import sys, time, os\nmark = os.path.basename(sys.argv[1])[:1].encode()\n"
                      "for i in range(400):\n    sys.stdout.buffer.write(mark * 256)\n"
                      "    sys.stdout.flush()\n    time.sleep(0.01)\n")
    return lambda track: [sys.executable, str(script), str(track)]


def _tracks(tmp_path, *names):
    out = []
    for n in names:
        p = tmp_path / f"{n}.mp3"
        p.write_bytes(b"x")
        out.append(p)
    return out


def _marked_station(tmp_path, names=("a", "b")):
    s = radio.Settings(port=0)
    st = radio.Station(_tracks(tmp_path, *names), s, source="test", encoder=_marked_encoder(tmp_path),
                       status=lambda: STATUS, binds=["127.0.0.1"])
    st.token = "tok"
    st.open()
    threading.Thread(target=st.run, daemon=True).start()
    return st


def _listen_until(port, want: bytes, after, timeout=6.0):
    """Read the stream; call *after* once some bytes arrived; return seconds
    from *after* until *want* is heard."""
    c = socket.create_connection(("127.0.0.1", port), timeout=5)
    c.sendall(b"GET /radio HTTP/1.1\r\n\r\n")
    c.recv(4096)
    t_after = None
    got = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = c.recv(65536)
        if not data:
            break
        got += len(data)
        if t_after is None and got > 2048:
            after()
            t_after = time.monotonic()
        if t_after is not None and want in data:
            c.close()
            return time.monotonic() - t_after
    c.close()
    return None


def test_next_changes_the_track_every_listener_hears_within_a_second(tmp_path):
    """source: spec proposals/radio.md R1 gate (next changes the track every listener hears within one second of audio)"""
    st = _marked_station(tmp_path)
    took = _listen_until(st.port, b"b" * 64, st.next)
    st.stop()
    assert took is not None and took < 1.0


def test_queue_plays_up_next_in_order_then_the_list_resumes(tmp_path):
    """source: spec proposals/radio.md R1 gate (queue appends without a gap)"""
    st = _marked_station(tmp_path)
    queued = _tracks(tmp_path, "q", "r")
    # CI 2026-10-25: queued before the first track started, the queue rightly
    # played first (['r', 'a', 'b']) — the list's first track must be on the air
    deadline = time.monotonic() + 5
    while (st.current is None or st.current.name[:1] != "a") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert st.queue([*queued, tmp_path / "missing.mp3", tmp_path / "notes.txt"]) == 2
    order = []
    for _ in range(3):
        st.next()
        time.sleep(0.3)
        order.append(st.current.name[:1] if st.current else "")
    st.stop()
    assert order == ["q", "r", "b"]                     # queued first, in order; then the list's next


def test_the_control_door_is_loopback_and_token_only(tmp_path):
    """source: invariant only the card on this box drives the station: its control door answers loopback with the state file's token, nobody else"""
    st = _marked_station(tmp_path)

    def ask(ip, token):
        a, b = socket.socketpair()
        a.sendall(f"POST /control/next HTTP/1.1\r\nX-Radio-Token: {token}\r\nContent-Length: 0\r\n\r\n".encode())
        st._serve(b, ip)
        return a.recv(4096).split(b"\r\n", 1)[0]
    assert ask("127.0.0.1", "wrong").endswith(b"403 Forbidden")
    assert ask("100.64.0.2", "tok").endswith(b"403 Forbidden")
    assert ask("127.0.0.1", "tok").endswith(b"200 OK")
    st.stop()


def test_now_names_the_track_by_its_tags_and_the_listeners_by_name(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R1 gate (now names the track by its tags and the listeners by their tailnet names)"""
    from xlii.instrument_scripts import radio as card

    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1})
    monkeypatch.setattr(card, "_station_status", lambda port: {
        "title": "Test Bench — Tone 440", "track_s": 75, "upnext": ["A — One", "B — Two"], "queued": 2,
        "listeners": ["phone", "office-pc"]})
    assert card.v_now(NS(desk="")) == ("now: Test Bench — Tone 440 (1:15 in) · up next (2 queued by hand, then "
                                       "the list): A — One, B — Two · 2 listening (phone, office-pc)")
    plain = tmp_path / "No Tags Here.mp3"
    plain.write_bytes(b"not really an mp3")
    assert radio.track_title(plain) == "No Tags Here"


def test_what_is_coming_is_the_queue_then_the_lists_own_order(tmp_path):
    """source: live owner's desk 2026-10-24 (asked "what is in the queue" of a folder station, dj found no queue in now and went searching files and dispatching workers)"""
    st = radio.Station(_tracks(tmp_path, "a", "b", "c", "d"), radio.Settings(port=0), status=lambda: None,
                       binds=["127.0.0.1"])
    st.played = 1                                      # a is on; b, c, d and round again
    assert st.snapshot()["upnext"] == ["b", "c", "d", "a"]
    st.queue(_tracks(tmp_path, "q"))
    snap = st.snapshot()
    assert snap["upnext"][:3] == ["q", "b", "c"] and snap["queued"] == 1


def test_dj_drives_the_radio_and_answers_from_now():
    """source: spec proposals/radio.md R1 gate (dj on any brain answers "what's playing" from now, never from memory)"""
    from xlii.stock_seats import STOCK_SEATS

    dj = STOCK_SEATS["dj"]
    assert "radio]" in dj.persona_md
    assert "are answered from ONE plugin_call radio now" in dj.role
    assert "you never change radio.allow or radio.deny" in dj.role
    # live 2026-10-24: status said off and dj still gave the card's sample address
    assert "never give an address for a station that is not on" in dj.role
    # live 2026-10-24: "what's in the queue" sent dj grepping files and dispatching workers
    assert "never look for it in files" in dj.role and "never dispatch a worker for it" in dj.role


def test_the_desk_face_says_what_is_on_once_a_minute_at_most(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R1 (a now-playing line lands on the tape when a track starts, at most one a minute, never on a phone face's own tape)"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append
    snap = {"track": "/m/a.mp3", "title": "A — One", "listeners": ["phone"]}
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 1})
    monkeypatch.setattr(radio, "station_status", lambda port: dict(snap))
    assert server._radio_tick(force=True)
    assert sent[-1]["text"] == "radio · now: A — One · 1 listening"
    assert not server._radio_tick(force=True)          # the same track: nothing new
    snap.update(track="/m/b.mp3", title="B — Two")
    assert not server._radio_tick()                    # changed, but within the minute and the look's wait
    server._radio_said = -1e9
    server._radio_next = 0.0
    assert server._radio_tick() and sent[-1]["text"].startswith("radio · now: B — Two")
    server.view_posture = "phone"
    snap.update(track="/m/c.mp3", title="C")
    assert not server._radio_tick(force=True)
