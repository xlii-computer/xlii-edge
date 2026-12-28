"""The radio's phone page and the face's card (proposals/radio.md R2)."""

from __future__ import annotations

import json
import socket
from types import SimpleNamespace as NS

from tests.test_radio import STATUS
from xlii import radio


def _station(tmp_path):
    return radio.Station([tmp_path / "a.mp3"], radio.Settings(port=0), source="test", status=lambda: STATUS,
                         binds=["127.0.0.1", "100.64.0.1"])


def _ask(st, ip, request: str) -> tuple[str, dict, bytes]:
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


def test_the_phone_page_loads_for_a_tailnet_device_and_plays_the_same_stream(tmp_path):
    """source: spec proposals/radio.md R2 gate (the phone page loads and plays on a tailnet device with no app installed)"""
    st = _station(tmp_path)
    status, headers, body = _ask(st, "100.64.0.2", "GET / HTTP/1.1\r\nHost: box:8740\r\n\r\n")
    assert status.endswith("200 OK") and headers["content-type"].startswith("text/html")
    assert b'<audio id="player" controls preload="none" src="/radio">' in body
    assert "media-src 'self'" in headers["content-security-policy"]
    assert _ask(st, "203.0.113.9", "GET / HTTP/1.1\r\nHost: box\r\n\r\n")[0].endswith("403 Forbidden")
    assert "/" not in radio.STREAM_PATHS and "/radio" in radio.STREAM_PATHS


def test_now_says_what_is_on_and_whether_this_device_may_skip(tmp_path):
    """source: spec proposals/radio.md R2 gate (it shows the track and a next button that only the owner's devices can press)"""
    st = _station(tmp_path)
    st.current, st.title = tmp_path / "a.mp3", "A — One"
    _, _, mine = _ask(st, "100.64.0.2", "GET /now HTTP/1.1\r\nHost: box.tail.ts.net:8740\r\n\r\n")
    _, _, theirs = _ask(st, "100.64.0.3", "GET /now HTTP/1.1\r\nHost: 100.64.0.1:8740\r\n\r\n")
    assert json.loads(mine)["title"] == "A — One" and json.loads(mine)["owner"] is True
    assert json.loads(theirs)["owner"] is False                    # a coworker's device listens, never skips
    assert "listeners" not in json.loads(theirs)                   # a count, not the owner's device names


def test_next_from_the_page_skips_only_for_the_owners_devices(tmp_path):
    """source: spec proposals/radio.md R2 gate (a next button that only the owner's devices can press)"""
    st = _station(tmp_path)
    skips: list[str] = []
    st.next = lambda: skips.append("x") or "A — One"
    post = "POST /next HTTP/1.1\r\nHost: box:8740\r\nX-Radio-Page: 1\r\nContent-Length: 0\r\n\r\n"
    assert _ask(st, "100.64.0.3", post)[0].endswith("403 Forbidden") and skips == []
    assert _ask(st, "100.64.0.2", post)[0].endswith("200 OK") and skips == ["x"]
    assert _ask(st, "127.0.0.1", post)[0].endswith("200 OK") and len(skips) == 2


def test_a_page_from_anywhere_else_cannot_skip_or_read(tmp_path):
    """source: invariant the doors trust a device by its tailnet address, so a page under another name (another site's form, a rebinding trick) reads nothing and skips nothing"""
    st = _station(tmp_path)
    st.next = lambda: (_ for _ in ()).throw(AssertionError("skipped"))
    no_mark = "POST /next HTTP/1.1\r\nHost: box:8740\r\nContent-Length: 0\r\n\r\n"
    foreign = ("POST /next HTTP/1.1\r\nHost: box:8740\r\nOrigin: http://evil.example\r\nX-Radio-Page: 1\r\n"
               "Content-Length: 0\r\n\r\n")
    rebound = "GET /now HTTP/1.1\r\nHost: evil.example:8740\r\n\r\n"
    for req in (no_mark, foreign, rebound):
        assert _ask(st, "100.64.0.2", req)[0].endswith("403 Forbidden")


def test_the_card_says_where_the_phone_page_is(tmp_path):
    """source: spec proposals/radio.md R2 (a phone-width page behind the same gate) — start and status name its address"""
    st = {"port": 8740, "binds": ["127.0.0.1", "100.64.0.1"], "tailnet_name": "box.tail.ts.net"}
    assert radio.page_url(st) == "http://box.tail.ts.net:8740/"
    assert radio.page_url({"port": 8740, "binds": ["127.0.0.1"]}) == "http://127.0.0.1:8740/"


def _on(monkeypatch, snap):
    monkeypatch.setattr(radio, "read_state", lambda: {"port": 8741, "binds": ["127.0.0.1"], "started": 5.0})
    monkeypatch.setattr(radio, "station_status", lambda port: dict(snap))


def test_the_face_card_runs_the_cards_own_actions(monkeypatch):
    """source: spec proposals/radio.md R2 (a radio card on the face: play the stream, what is on, next)"""
    from xlii.panes.radio import START_LINE, RadioPane

    monkeypatch.setattr(radio, "read_state", lambda: None)
    off = RadioPane("radio://")
    assert [(a.name, a.outcome.text) for a in off.actions()] == [("start", START_LINE)]
    assert 'data-verb="start"' in off.render().form["html"]
    _on(monkeypatch, {"track": "/m/a.mp3", "title": "A — One", "upnext": ["B — Two"], "listeners": ["phone"]})
    on = RadioPane("radio://")
    assert [a.outcome.text for a in on.actions()] == [
        "__plugin_call__:radio:next", "__plugin_call__:radio:now", "__plugin_call__:radio:stop"]
    r = on.render()
    assert "<audio" not in r.form["html"] and "the bar at the bottom" in r.form["html"]   # one player: the bar
    assert [row.text for row in r.rows][:3] == ["on now: A — One", "next 1: B — Two", "listening: phone"]


def test_a_new_track_moves_the_cards_words_and_keeps_its_player(monkeypatch):
    """source: invariant the card's frame stays while the track changes — only its live words move, its rev holds"""
    from xlii.panes.radio import RadioPane

    snap = {"track": "/m/a.mp3", "title": "A — One", "upnext": ["B — Two"], "listeners": []}
    _on(monkeypatch, snap)
    first = RadioPane("radio://").render().form
    snap.update(track="/m/b.mp3", title="B — Two", upnext=["C — Three"])
    second = RadioPane("radio://").render().form
    assert first["rev"] == second["rev"]
    assert second["live"]["title"] == "B — Two" and second["live"]["upnext"] == ["C — Three"]
    monkeypatch.setattr(radio, "read_state", lambda: None)
    assert RadioPane("radio://").render().form["rev"] != first["rev"]   # off the air: a new card


def test_the_face_repaints_a_docked_card_when_the_track_changes(tmp_path, monkeypatch):
    """source: invariant a docked radio card follows the station every look — the tape's line stays once a minute"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    server.send = lambda ev: None
    pushes: list[int] = []
    slots = ["radio", ""]
    server.deck.slot_tuple = lambda: (slots[0], slots[1], "a")
    server.deck.send_snapshot = lambda: pushes.append(1)
    snap = {"track": "/m/a.mp3", "title": "A — One", "listeners": []}
    _on(monkeypatch, snap)
    server._radio_tick(force=True)
    server._radio_tick(force=True)                      # the same track: no repaint
    snap.update(track="/m/b.mp3", title="B — Two")
    server._radio_tick(force=True)
    assert len(pushes) == 2
    slots[0] = "git"
    snap.update(track="/m/c.mp3")
    server._radio_tick(force=True)
    assert len(pushes) == 2                             # no card docked: nothing to move


def test_radio_is_a_panel_on_both_faces():
    """source: spec proposals/radio.md R2 — the card opens as /panel radio on the face and the TUI, and from the Home hub"""
    from xlii.face_panes.views import pane_for_panel_command
    from xlii.home_catalog import entry_for_address
    from xlii.repl_cmds.file_tab import _PANEL_TARGETS

    assert pane_for_panel_command("/panel radio") == "radio"
    assert _PANEL_TARGETS["radio"] == ("door", "radio")
    assert entry_for_address("radio://").pane == "radio"


def test_start_names_the_page_first_and_the_bare_stream_after():
    """source: live owner's phone 2026-10-25 (opened the /radio stream in Firefox and Chrome, saw "just the player" — no buttons, no Ask dj box)"""
    from xlii.instrument_scripts.radio import _tune_in

    line = _tune_in({"port": 8740, "binds": ["127.0.0.1", "100.64.0.1"], "tailnet_name": "box.tail.ts.net"})
    first, second = line.split("\n")
    assert first.startswith("open on a phone or any browser: http://box.tail.ts.net:8740/ — ") and "Ask dj" in first
    assert second.startswith("stream only (VLC, a car): http://box.tail.ts.net:8740/radio")


def test_dj_gives_the_page_address_not_the_bare_stream():
    """source: live owner's face 2026-10-25 (dj started ZZ Top and answered "Tune in at http://<this box>:8740/radio" — the bare stream, a placeholder host, not the page start named)"""
    from xlii.plugin import Plugin
    from xlii.stock_seats import STOCK_SEATS

    assert "give the owner the page address it names first, word for word" in STOCK_SEATS["dj"].role
    desc = Plugin(id="radio").read_raw().split("\n---", 1)[0]
    assert "opens its page at http://<this box>:8740/" in desc and "8740/radio;" not in desc
