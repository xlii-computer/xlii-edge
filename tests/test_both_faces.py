"""V9 both-faces — grants are ACCESS; the client's hello picks dress.

Repro matrix (proposals/face-flow-punchlist.md V9):

  phone-then-desk attach  — leftover view_posture never dresses the desk
  desktop-through-public  — /face/ is not phone-shaped; hello can pick desk
  Tauri                   — always desk, no sniffing
  real phone              — coarse / narrow hello → phone; visible desk escape
  desk-through-webcode    — glass sitting + view=desk → full desktop face
"""
from __future__ import annotations

import socket
import time
from types import SimpleNamespace

from tests.test_serve_face import (
    _LIVE_SERVERS,
    _connect,
    _fake_state,
    _recv_event,
    _recv_until,
    _send,
    _start_server,
)
from tests.test_tailnet_glass import (
    _open_glass_ws,
    _ws_recv_error,
    _ws_send_json,
)
from xlii.face_panes import FaceDeck
from xlii.occupancy_store import mutate
from xlii.serve_face.http import derive_view_posture, query_view
from xlii.ws_protocol import serialize_event
from xlii.workbench import BUILTIN_WORKBENCHES


def test_derive_view_posture_precedence():
    """source: shape
    Tauri > explicit view > hello hints > silent kiosk --view phone > desk."""
    assert derive_view_posture(tauri=True, client_view="phone",
                               pointer="coarse", boot_phone=True) == "desk"
    assert derive_view_posture(client_view="desk", pointer="coarse") == "desk"
    assert derive_view_posture(client_view="phone", pointer="fine",
                               viewport_w=1920) == "phone"
    assert derive_view_posture(pointer="coarse") == "phone"
    assert derive_view_posture(viewport_w=390, pointer="fine") == "phone"
    assert derive_view_posture(viewport_w=1280, pointer="fine") == "desk"
    assert derive_view_posture(boot_phone=True) == "phone"
    assert derive_view_posture(boot_phone=True, viewport_w=1440,
                               pointer="fine") == "desk"
    assert derive_view_posture() == "desk"


def test_query_view_parses_desk_and_phone():
    """source: shape"""
    assert query_view("/") == ""
    assert query_view("/?token=x") == ""
    assert query_view("/?view=phone") == "phone"
    assert query_view("/face/ws?view=desk&x=1") == "desk"
    assert query_view("/?view=PHONE") == "phone"
    assert query_view("/?view=tablet") == ""


def test_glass_ws_desk_default_is_full_face(tmp_path, monkeypatch):
    """source: shape
    Desk-through-webcode: glass ACCESS, desk dress."""
    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    door, server, ws = _open_glass_ws(tmp_path, monkeypatch, mode="full", view="desk")
    try:
        assert server._client_glass is True
        assert server.view_posture == "desk"
        assert server._phone_glass() is False
    finally:
        try:
            ws.close()
        except OSError:
            # best-effort close; socket may already be torn down by the peer
            pass
        door.close()


def test_glass_access_does_not_cut_desk_panes(tmp_path):
    """source: shape
    Sitting/grant never imply the D2 pane cut — that's phone dress."""
    from tests.test_face_panes import _FakeServer, _state
    from xlii import active_session

    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    prev = active_session.set_active_session(state)
    try:
        server = _FakeServer(state)
        server._client_glass = True
        server.view_posture = "desk"
        deck = FaceDeck(server)
        snap = serialize_event(deck.snapshot())
        ids = {p["id"] for p in snap["panes"]}
        assert snap["posture"] == "desk"
        assert "explorer" in ids
    finally:
        active_session.set_active_session(prev)


def test_glass_ws_phone_view_cuts_panes(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    door, server, ws = _open_glass_ws(tmp_path, monkeypatch, mode="full", view="phone")
    try:
        assert server._client_glass is True
        assert server.view_posture == "phone"
        assert server._phone_glass() is True
    finally:
        try:
            ws.close()
        except OSError:
            # best-effort close; socket may already be torn down by the peer
            pass
        door.close()


def test_glass_ws_hello_frame_picks_phone(tmp_path, monkeypatch):
    """source: shape
    Silent glass attach is desk; a phone hello dresses this socket only."""
    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    door, server, ws = _open_glass_ws(tmp_path, monkeypatch, mode="full")
    try:
        assert server.view_posture == "desk"
        _ws_send_json(ws, {
            "type": "hello",
            "view": "",
            "viewport_w": 390,
            "pointer": "coarse",
            "tauri": False,
        })
        deadline = time.time() + 2.0
        while time.time() < deadline and server.view_posture != "phone":
            time.sleep(0.02)
        assert server.view_posture == "phone"
        assert server._client_glass is True
    finally:
        try:
            ws.close()
        except OSError:
            # best-effort close; socket may already be torn down by the peer
            pass
        door.close()


def test_posture_never_inherited_phone_then_desk(tmp_path, monkeypatch):
    """source: invariant posture never inherited phone then desk
    Phone-then-desk attach: leftover dress dies with the socket."""
    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    phone_a, phone_b = socket.socketpair()
    desk_a, desk_b = socket.socketpair()
    try:
        now = time.time()
        mutate(
            lambda o: o.open_remote_lab(now=now, device="phone", tier="glass"),
            now=now,
        )
        assert server.attach_glass_client(
            phone_a, grant=SimpleNamespace(mode="full"),
        )
        server.apply_view_posture(client_view="phone")
        assert server.view_posture == "phone"
        assert server._client_glass is True

        assert server.attach_client(desk_a) is True
        assert server._client_glass is False
        assert server.view_posture == "desk"
        assert server._phone_glass() is False
    finally:
        for s in (phone_a, phone_b, desk_a, desk_b):
            try:
                s.close()
            except OSError:
                # best-effort close; socket may already be torn down by the peer
                pass


def test_boot_view_phone_overridden_by_desk_hello(tmp_path):
    """source: shape
    --view phone is kiosk default; a desk hello still wins."""
    port, _t = _start_server(_fake_state(tmp_path), view="phone")
    server = _LIVE_SERVERS[-1][0]
    assert server._boot_view_phone is True
    conn = _connect(port, extra="view=desk")
    hello = _recv_event(conn)
    assert hello.get("type") == "hello"
    assert hello.get("view_posture") == "desk"
    deadline = time.time() + 2.0
    while time.time() < deadline and server._client is None:
        time.sleep(0.02)
    assert server.view_posture == "desk"
    conn.close()


def test_tauri_query_forces_desk_against_phone_hints(tmp_path):
    """source: shape"""
    port, _t = _start_server(_fake_state(tmp_path), view="phone")
    conn = _connect(port, extra="view=phone&tauri=1")
    hello, _seen = _recv_until(conn, "hello")
    assert hello.get("view_posture") == "desk"
    conn.close()


def test_client_hello_frame_overrides_boot_phone(tmp_path):
    """source: shape"""
    port, _t = _start_server(_fake_state(tmp_path), view="phone")
    server = _LIVE_SERVERS[-1][0]
    conn = _connect(port)
    hello, _seen = _recv_until(conn, "hello")
    assert hello.get("view_posture") == "phone"
    _send(conn, {
        "type": "hello",
        "view": "desk",
        "viewport_w": 1440,
        "pointer": "fine",
        "tauri": False,
    })
    deadline = time.time() + 2.0
    while time.time() < deadline and server.view_posture != "desk":
        time.sleep(0.02)
    assert server.view_posture == "desk"
    conn.close()


def test_desk_through_glass_allows_open_terminal(tmp_path, monkeypatch):
    """source: shape
    Full grant + desk dress is the desktop face — not the phone verb cut."""
    launched: list[str] = []

    def _launch(cwd, run="", preferred=""):
        launched.append(run)
        return True, "launched"

    monkeypatch.setattr(
        "xlii.interactive.launch_in_external_terminal", _launch,
    )
    door, server, ws = _open_glass_ws(tmp_path, monkeypatch, mode="full", view="desk")
    try:
        assert server.view_posture == "desk"
        _ws_send_json(ws, {"type": "open_terminal", "run": "bash"})
        deadline = time.time() + 2.0
        while time.time() < deadline and not launched:
            time.sleep(0.02)
        assert launched == ["bash"]
    finally:
        try:
            ws.close()
        except OSError:
            # best-effort close; socket may already be torn down by the peer
            pass
        door.close()


def test_phone_through_glass_still_refuses_open_terminal(tmp_path, monkeypatch):
    """source: invariant phone through glass still refuses open terminal"""
    launched: list[str] = []
    monkeypatch.setattr(
        "xlii.interactive.launch_in_external_terminal",
        lambda *a, **k: launched.append("x") or (True, "launched"),
    )
    door, server, ws = _open_glass_ws(
        tmp_path, monkeypatch, mode="full", view="phone",
    )
    try:
        _ws_send_json(ws, {"type": "open_terminal", "run": "bash"})
        err = _ws_recv_error(ws)
        assert "open_terminal" in (err.get("message") or "")
        assert launched == []
    finally:
        try:
            ws.close()
        except OSError:
            # best-effort close; socket may already be torn down by the peer
            pass
        door.close()


def test_assets_client_hello_and_view_escape():
    """source: shape"""
    from xlii.serve_face import default_assets_dir

    assets = default_assets_dir()
    app = (assets / "js/app.js").read_text()
    html = (assets / "index.html").read_text()
    menu = (assets / "js/menubar.js").read_text()
    assert "function decideView(" in app
    assert 'type: "hello"' in app
    assert "viewport_w" in app
    assert "pointer: coarse" in app or '"(pointer: coarse)"' in app
    assert "isTauriHost" in app
    assert "toggleView" in app
    assert 'id="thumb-view"' in html
    assert "desktop view" in html
    assert 'id: "opt:view"' in menu
    assert "__xliiSetViewPosture" in app
    assert "__xliiViewPosture" in app
    # First-paint chooser lives in the document, before CSS.
    assert "pointer: coarse" in html
    assert "xlii.face.view" in html
    assert html.find("data-view") < html.find("css/face.css") or "setAttribute" in html
