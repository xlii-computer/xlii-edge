"""The public web face signs a browser out: on /exit, and when its page stays closed.

Before 2026-12-05 a grant ended only by idle, the eight-hour cap or a revoke, so
a browser that had exited and been closed was let back in with no code.
Skips without the [web] extra, same doctrine as test_serve_face_public.
"""

from __future__ import annotations

import asyncio
import json

from tests.test_serve_face import (  # noqa: F401 — helpers + autouse cleanup
    _cleanup_servers,
    _fake_state,
    _start_server,
)
from tests.test_serve_face_public import (  # noqa: F401 — helpers + fixture
    _FakeProc,
    _pair,
    _run_with_client,
    _ws_recv_until,
    gate,
)


def _live_sids(server) -> list[str]:
    return [s.id for s in server.gate.sessions()]


async def _wait_for(cond, *, what: str) -> None:
    for _ in range(250):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def test_exit_on_the_web_face_signs_the_browser_out(tmp_path, gate):  # noqa: F811
    """source: live 2026-12-05 on the box the owner typed exit, closed the browser, and ten minutes later was let back in with no code: the page had reconnected and a new face started under the same grant
    """
    from aiohttp import WSMsgType

    state = _fake_state(tmp_path)
    port, _t = _start_server(state)
    proc = _FakeProc()

    async def body(client, server):
        async def spawner():
            return proc, port, "tok"

        server._face_spawner = spawner
        grant = await _pair(client, gate, server)
        ws = await client.ws_connect("/face/ws", headers=grant)
        sid = _live_sids(server)[0]
        await _ws_recv_until(ws, "hello")
        await _ws_recv_until(ws, "mode_state")
        await _ws_recv_until(ws, "chrome_state")
        # Code posture, so /exit stays local and never asks the persona engine.
        await ws.send_str(json.dumps({"type": "set_posture", "posture": "code"}))
        await _ws_recv_until(ws, "mode_state")

        await ws.send_str(json.dumps({"type": "input", "text": "/exit"}))
        end = await _ws_recv_until(ws, "session_end", limit=40)
        assert end["reason"] == "exit"
        for _ in range(40):
            msg = await asyncio.wait_for(ws.receive(), timeout=5)
            if msg.type in {WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED}:
                break
        else:
            raise AssertionError("the browser socket was not closed after /exit")
        assert ws.close_code == 4001

        await _wait_for(lambda: proc.stdin_closed, what="the face to be reaped")
        assert sid not in _live_sids(server)
        again = await client.get("/face/", headers=grant, allow_redirects=False)
        assert again.status == 303 and again.headers["Location"] == "/"
        refused = await client.get("/face/ws", headers=grant)
        assert refused.status == 401
        audit = (tmp_path / "audit.log").read_text()
        assert f"session_signed_out sid={sid} reason=exit" in audit
        assert f"face_reaped sid={sid} reason=exit" in audit
        assert "reason=crash" not in audit

    _run_with_client(tmp_path, gate, body, face_linger_s=1800)


def test_a_grant_with_no_page_open_for_a_minute_ends(tmp_path, gate):  # noqa: F811
    """source: owner 2026-12-05 "Yes, after 1 minute" (asked whether closing the browser without exit should also sign out)
    """
    state = _fake_state(tmp_path)
    port, _t = _start_server(state)
    proc = _FakeProc()
    clock = {"now": 1_000.0}

    async def body(client, server):
        async def spawner():
            return proc, port, "tok"

        server._face_spawner = spawner
        grant = await _pair(client, gate, server, now=clock["now"], clock=clock)
        ws = await client.ws_connect("/face/ws", headers=grant)
        sid = _live_sids(server)[0]
        await _ws_recv_until(ws, "hello")

        # Ten minutes with the page open: the clock is not running.
        clock["now"] = 1_600.0
        await server._sweep_tick()
        assert sid in _live_sids(server)

        await ws.close()
        await _wait_for(lambda: sid in server._away_since, what="the away clock")
        clock["now"] = 1_659.0
        await server._sweep_tick()
        assert sid in _live_sids(server)

        clock["now"] = 1_661.0
        await server._sweep_tick()
        assert sid not in _live_sids(server)
        again = await client.get("/face/", headers=grant, allow_redirects=False)
        assert again.status == 303
        audit = (tmp_path / "audit.log").read_text()
        assert f"session_expired sid={sid} reason=away" in audit
        # The face is kept for whoever pairs next, as before.
        assert not proc.stdin_closed

    _run_with_client(tmp_path, gate, body, face_linger_s=1800)


def test_a_reload_inside_the_minute_keeps_the_grant(tmp_path, gate):  # noqa: F811
    """source: invariant a page that is closed and opened again within the minute (a reload, a dropped connection) keeps its grant
    """
    state = _fake_state(tmp_path)
    port, _t = _start_server(state)
    proc = _FakeProc()
    clock = {"now": 1_000.0}

    async def body(client, server):
        async def spawner():
            return proc, port, "tok"

        server._face_spawner = spawner
        grant = await _pair(client, gate, server, now=clock["now"], clock=clock)
        ws = await client.ws_connect("/face/ws", headers=grant)
        sid = _live_sids(server)[0]
        await _ws_recv_until(ws, "hello")
        await ws.close()
        await _wait_for(lambda: sid in server._away_since, what="the away clock")

        clock["now"] = 1_030.0
        ws2 = await client.ws_connect("/face/ws", headers=grant)
        await _ws_recv_until(ws2, "hello")
        assert sid not in server._away_since

        clock["now"] = 1_630.0
        await server._sweep_tick()
        assert sid in _live_sids(server)
        await ws2.close()

    _run_with_client(tmp_path, gate, body, face_linger_s=1800)


def test_a_grant_whose_page_never_opened_ends_after_the_minute(tmp_path, gate):  # noqa: F811
    """source: invariant a grant lives only while a page of it is open, or was within the last minute
    """
    clock = {"now": 1_000.0}

    async def body(client, server):
        await _pair(client, gate, server, now=clock["now"], clock=clock)
        sid = _live_sids(server)[0]
        clock["now"] = 1_059.0
        await server._sweep_tick()
        assert sid in _live_sids(server)
        clock["now"] = 1_060.0
        await server._sweep_tick()
        assert sid not in _live_sids(server)

    _run_with_client(tmp_path, gate, body)


def test_a_slow_face_start_is_not_read_as_no_page_open(tmp_path, gate):  # noqa: F811
    """source: invariant a page that is waiting for its face to start is an open page
    """
    state = _fake_state(tmp_path)
    port, _t = _start_server(state)
    proc = _FakeProc()
    clock = {"now": 1_000.0}

    async def body(client, server):
        started = asyncio.Event()

        async def spawner():
            await started.wait()
            return proc, port, "tok"

        server._face_spawner = spawner
        grant = await _pair(client, gate, server, now=clock["now"], clock=clock)
        sid = _live_sids(server)[0]
        opening = asyncio.create_task(client.ws_connect("/face/ws", headers=grant))
        await _wait_for(lambda: server._connecting.get(sid), what="the page to ask")

        clock["now"] = 1_120.0
        await server._sweep_tick()
        assert sid in _live_sids(server)

        started.set()
        ws = await opening
        await _ws_recv_until(ws, "hello")
        await ws.close()

    _run_with_client(tmp_path, gate, body, face_linger_s=1800)


def test_away_timeout_zero_turns_the_rule_off(tmp_path, gate):  # noqa: F811
    """source: spec docs/GUIDE.md (serve.public.away_timeout_s: 0 turns the rule off)
    """
    clock = {"now": 1_000.0}

    async def body(client, server):
        await _pair(client, gate, server, now=clock["now"], clock=clock)
        sid = _live_sids(server)[0]
        clock["now"] = 1_600.0
        await server._sweep_tick()
        assert sid in _live_sids(server)

    _run_with_client(tmp_path, gate, body, away_timeout_s=0)


def test_only_the_owners_exit_is_a_sign_out():
    """source: invariant the server closing the face (stdin) and the desk app's own door (box) are not the owner leaving the page
    """
    from xlii.serve_public import _face_backend_frame_is_exit as is_exit

    assert is_exit(json.dumps({"type": "session_end", "reason": "exit"}))
    assert is_exit(json.dumps({"type": "session_end", "reason": "quit"}))
    assert not is_exit(json.dumps({"type": "session_end", "reason": "stdin"}))
    assert not is_exit(json.dumps({"type": "session_end", "reason": "box"}))
    assert not is_exit(json.dumps({"type": "meta_message", "text": '"session_end" exit'}))
    assert not is_exit("not json")


def test_the_away_timeout_is_a_setting(tmp_path):
    """source: shape
    """
    from xlii.config import GlobalConfig

    def cfg(pub: dict) -> GlobalConfig:
        return GlobalConfig(serve={"public": pub})

    assert cfg({}).serve_public_away_timeout_s == 60
    assert cfg({"away_timeout_s": 300}).serve_public_away_timeout_s == 300
    assert cfg({"away_timeout_s": 0}).serve_public_away_timeout_s == 0
    assert cfg({"away_timeout_s": True}).serve_public_away_timeout_s == 60
    assert cfg({"away_timeout_s": -5}).serve_public_away_timeout_s == 60


def _served_with(monkeypatch, tmp_path, public: dict) -> dict:
    """Run `xlii serve --public` against a config and return what the server was built with."""
    import argparse

    import pytest

    pytest.importorskip("textual_serve")
    import xlii.serve_public as SP
    from xlii.cmds.serve_web import cmd_serve

    from xlii.config import GlobalConfig

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    cfg = GlobalConfig(serve={"public": public})
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls, *a, **k: cfg))
    built: dict = {}

    class _Server:
        def serve(self) -> None:
            built["served"] = True

    def fake_make(command, **kw):
        built.update(kw)
        return _Server()

    monkeypatch.setattr(SP, "make_public_server", fake_make)
    args = argparse.Namespace(
        ws=False, public=True, host="127.0.0.1", port=8042, preview=False, base_url=None,
    )
    assert cmd_serve(args) == 0
    assert built.get("served") is True
    return built


def test_the_face_linger_setting_reaches_the_server(monkeypatch, tmp_path):
    """source: owner 2026-12-05 "wire up the face_linger_s setting"
    """
    built = _served_with(monkeypatch, tmp_path, {
        "base_url": "https://example.test",
        "idle_timeout_s": 28800,
        "face_linger_s": 120,
        "face_attach_existing": True,
        "away_timeout_s": 45,
    })
    assert built["face_linger_s"] == 120
    assert built["face_attach_existing"] is True
    assert built["idle_timeout_s"] == 28800
    assert built["away_timeout_s"] == 45


def test_with_no_linger_set_the_face_lingers_for_the_idle_timeout(monkeypatch, tmp_path):
    """source: spec docs/GUIDE.md (face_linger_s default: same as idle_timeout_s)
    """
    built = _served_with(monkeypatch, tmp_path, {
        "base_url": "https://example.test",
        "idle_timeout_s": 900,
    })
    assert built["face_linger_s"] == 900
    assert built["face_attach_existing"] is False
