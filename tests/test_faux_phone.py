"""faux-phone F0 — the door (proposals/faux-phone.md)."""

from __future__ import annotations

import argparse
import asyncio
from types import SimpleNamespace

import pytest

from xlii import faux_phone
from xlii.faux_phone import Caller, door, forwarded_addr, page_html

OWNER = "owner@example.com"
PHONE = SimpleNamespace(user=OWNER, tags=(), node_name="handset", dns_name="handset.tailnet.ts.net")
BOX = SimpleNamespace(user="", tags=("tag:sample-box",), node_name="sample-box", dns_name="")


def _whois_of(peer):
    def _ask(ip: str, port: int):
        return peer
    return _ask


def _headers(login: str | None = OWNER, xff: str | None = "100.64.0.9") -> dict[str, str]:
    h: dict[str, str] = {}
    if login is not None:
        h[faux_phone.LOGIN_HEADER] = login
    if xff is not None:
        h[faux_phone.FORWARDED_HEADER] = xff
    return h


def test_door_admits_owner_device():
    """source: spec proposals/faux-phone.md F0 gate — from the owner's devices the page loads"""
    caller, why = door("127.0.0.1", _headers(), whois=_whois_of(PHONE))
    assert why == ""
    assert caller == Caller(login=OWNER, node="handset", addr="100.64.0.9")


def test_door_refuses_non_loopback_peer():
    """source: spec proposals/faux-phone.md F0 — the request must come through tailscaled, not the network"""
    caller, why = door("100.64.0.9", _headers(), whois=_whois_of(PHONE))
    assert caller is None and "loopback" in why


def test_door_refuses_without_tailnet_login():
    """source: spec proposals/faux-phone.md F0 — tailscaled sets no login for a tagged node or a Funnel visitor"""
    caller, why = door("127.0.0.1", _headers(login=None), whois=_whois_of(PHONE))
    assert caller is None and "login" in why
    caller, why = door("127.0.0.1", _headers(login="  "), whois=_whois_of(PHONE))
    assert caller is None


def test_door_refuses_tagged_peer():
    """source: spec proposals/faux-phone.md F0 gate — from a tagged box nothing answers"""
    caller, why = door("127.0.0.1", _headers(login="tagged-devices"), whois=_whois_of(BOX))
    assert caller is None and "tagged" in why


def test_door_refuses_when_tailscaled_is_silent():
    """source: invariant the door fails closed when WhoIs answers nothing or raises"""
    assert door("127.0.0.1", _headers(), whois=_whois_of(None))[0] is None

    def _boom(ip: str, port: int):
        raise OSError("no socket")
    caller, why = door("127.0.0.1", _headers(), whois=_boom)
    assert caller is None and "tailscaled" in why


def test_door_refuses_login_mismatch_and_missing_address():
    """source: invariant the header must agree with the tailnet's own answer, on an address tailscaled saw"""
    other = SimpleNamespace(user="someone@else.example", tags=(), node_name="x", dns_name="")
    caller, why = door("127.0.0.1", _headers(), whois=_whois_of(other))
    assert caller is None and "match" in why
    caller, why = door("127.0.0.1", _headers(xff=None), whois=_whois_of(PHONE))
    assert caller is None and "forwarded" in why


def test_door_login_match_ignores_case():
    """source: shape login comparison is case-insensitive"""
    caller, _ = door("127.0.0.1", _headers(login=OWNER.upper()), whois=_whois_of(PHONE))
    assert caller is not None and caller.login == OWNER


def test_forwarded_addr_takes_the_rightmost_entry():
    """source: invariant client addr trusts the rightmost forwarded entry only (mirrors serve_public)"""
    assert forwarded_addr({faux_phone.FORWARDED_HEADER: "1.2.3.4, 100.64.0.9"}) == "100.64.0.9"
    assert forwarded_addr({}) == ""


def test_page_names_the_caller_and_carries_no_face_assets():
    """source: spec proposals/faux-phone.md — one page, the caller named, none of the face"""
    body = page_html(Caller(login=OWNER, node="handset", addr="100.64.0.9"))
    assert "faux-phone" in body and OWNER in body and "handset" in body
    assert "/face" not in body and "xlii_serve_grant" not in body
    assert 'action="/say"' in body and 'src="/app.js"' in body


def test_page_escapes_the_caller():
    """source: invariant the caller's names are escaped into the page"""
    body = page_html(Caller(login="<b>x</b>", node="", addr=""))
    assert "<b>x</b>" not in body and "&lt;b&gt;x&lt;/b&gt;" in body


def _run(coro):
    return asyncio.run(coro)


def test_app_serves_the_owner_and_refuses_a_stranger():
    """source: spec proposals/faux-phone.md F0 gate — the page over the door, a 403 with one line for the rest"""
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    app = faux_phone.make_app(whois=_whois_of(PHONE))

    async def _go():
        async with TestClient(TestServer(app)) as c:
            ok = await c.get("/", headers=_headers())
            page = await ok.text()
            assert ok.status == 200 and "faux-phone" in page and OWNER in page
            assert ok.headers["Content-Security-Policy"].startswith("default-src 'none'")
            assert ok.headers["Cache-Control"] == "no-store"
            assert "Set-Cookie" not in ok.headers
            css = await c.get("/style.css", headers=_headers())
            assert css.status == 200
            no = await c.get("/", headers={})
            assert no.status == 403
            assert (await no.text()).strip() == faux_phone.REFUSAL
            js = await c.get("/app.js", headers={})
            assert js.status == 403
    _run(_go())


def test_app_say_is_not_built_until_f1():
    """source: spec proposals/faux-phone.md — /say answers 501 until F1; the seam carries the caller"""
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    async def _go():
        async with TestClient(TestServer(faux_phone.make_app(whois=_whois_of(PHONE)))) as c:
            r = await c.post("/say", json={"text": "hello"}, headers=_headers())
            assert r.status == 501 and (await r.json())["error"] == faux_phone.NOT_BUILT
        seen: list[tuple[str, str]] = []

        def _say(caller: Caller, text: str) -> str:
            seen.append((caller.login, text))
            return "pong"
        async with TestClient(TestServer(faux_phone.make_app(whois=_whois_of(PHONE), say=_say))) as c:
            r = await c.post("/say", json={"text": "ping"}, headers=_headers())
            assert r.status == 200 and (await r.json())["reply"] == "pong"
            assert seen == [(OWNER, "ping")]
            empty = await c.post("/say", json={"text": "  "}, headers=_headers())
            assert empty.status == 400
    _run(_go())


def test_app_say_carries_who_and_turns_a_door_error_into_503():
    """source: spec proposals/faux-phone.md F1 — an async seam answers {reply, who}; a closed door is 503, no traceback"""
    pytest.importorskip("aiohttp")
    from aiohttp.test_utils import TestClient, TestServer

    async def _say(caller: Caller, text: str) -> dict:
        if text == "closed":
            return {"error": "faux-phone: the daemon is not listening (door closed)"}
        return {"reply": f"{caller.login} said {text}", "who": "Mojo · node9"}

    async def _go():
        async with TestClient(TestServer(faux_phone.make_app(whois=_whois_of(PHONE), say=_say))) as c:
            r = await c.post("/say", json={"text": "hi"}, headers=_headers())
            assert r.status == 200 and (await r.json()) == {"reply": f"{OWNER} said hi", "who": "Mojo · node9"}
            r = await c.post("/say", json={"text": "closed"}, headers=_headers())
            assert r.status == 503 and "door closed" in (await r.json())["error"]
    _run(_go())


def test_cmd_serve_faux_phone_refuses_non_loopback_host(capsys):
    """source: spec proposals/faux-phone.md F0 — loopback bind only; tailscale serve owns the tailnet side"""
    from xlii.cmds.serve_web import cmd_serve

    args = argparse.Namespace(faux_phone=True, host="100.64.0.2", port=8043)
    assert cmd_serve(args) == 1
    assert "loopback" in capsys.readouterr().err


def test_serve_registers_the_faux_phone_flag():
    """source: shape `xlii serve --faux-phone` parses and routes to its handler"""
    from xlii.cmds.serve_web import cmd_serve, register

    ap = argparse.ArgumentParser()
    register(ap.add_subparsers(dest="cmd"))
    ns = ap.parse_args(["serve", "--faux-phone", "--port", "8043"])
    assert ns.faux_phone is True and ns.func is cmd_serve and ns.host == "127.0.0.1"
