"""Tests for the market seat (renamed from broker 2026-12-17), xlii-market
read-only connector card, market-seat-only scoping guards, and the market phone
widget wire (speak-easy #63, proposals/broker-seat.md, xlii-mojo
docs/widgets/broker.md).

All tests run strictly offline against an ephemeral 127.0.0.1 stand-in market
server and scratch config/HOME directories — zero real network traffic, zero
keys, zero live daemon touches.
"""

from __future__ import annotations

import asyncio
import http.client
import http.server
import json
import threading
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from tests.test_seat_jids import _House, _Mouth, _Xep
from xlii import broker_desk as BD
from xlii import plugin as plugin_mod
from xlii import seat_caps as SC
from xlii import seat_mouths as SM
from xlii import widget_wire as WW
from xlii.instrument_scripts import xlii_market as xm_cli
from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, install_stock_seat, stock_loadout

THREAD = "{jabber:client}thread"
STORE = "{urn:xmpp:hints}store"
NO_STORE = "{urn:xmpp:hints}no-store"
OWNER = "sample_owner@home.example"


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    import xlii.config as C
    import xlii.persona as P
    import xlii.roster as R
    from xlii.config import GlobalConfig

    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg / "config.json")
    monkeypatch.setattr(P, "PERSONAS_DIR", cfg / "personas")
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", cfg / "plugins")
    monkeypatch.setattr(R, "ROSTER_FILE", cfg / "roster.json")
    g = GlobalConfig.load()
    g.xmpp = {"domain": "home.example"}
    g.save()
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    # Forbid any non-loopback or HTTPS network call across all tests in this module
    orig_http_connect = http.client.HTTPConnection.connect

    def _no_https(self):
        raise AssertionError(f"live HTTPS forbidden in offline broker test: {self.host}")

    def _loopback_only(self):
        if self.host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"non-loopback HTTP forbidden in offline broker test: {self.host}")
        return orig_http_connect(self)

    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _no_https)
    monkeypatch.setattr(http.client.HTTPConnection, "connect", _loopback_only)
    return tmp_path


class _StandInMarket:
    """Ephemeral 127.0.0.1 HTTP server mimicking market.xlii.work edge functions."""

    def __init__(self, listings_by_board: dict[str, list[dict[str, Any]]], *,
                 redirect_board: str = "", oversize_board: str = "") -> None:
        self.listings_by_board = listings_by_board
        self.redirect_board = redirect_board
        self.oversize_board = oversize_board
        self.requests: list[str] = []
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.requests.append(self.path)
                parsed = urllib.parse.urlsplit(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if parsed.path == "/market-list-listings":
                    board = (qs.get("board") or [""])[0]
                    if outer.redirect_board and board == outer.redirect_board:
                        self.send_response(302)
                        self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                        self.end_headers()
                        return
                    if outer.oversize_board and board == outer.oversize_board:
                        blob = b'{"ok":true,"listings":[{"id":"big","title":"' + (b"x" * (BD.MAX_RESPONSE_BYTES + 4096)) + b'"}]}'
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(blob)))
                        self.end_headers()
                        try:
                            self.wfile.write(blob)
                        except OSError:
                            pass
                        return
                    if board not in BD.XLII_BOARD_IDS:
                        body = json.dumps({"ok": False, "error": "invalid board"}).encode()
                        self.send_response(400)
                    else:
                        rows = outer.listings_by_board.get(board, [])
                        body = json.dumps({"ok": True, "listings": rows}).encode()
                        self.send_response(200)
                elif parsed.path == "/market-get-listing":
                    lid = (qs.get("id") or [""])[0]
                    found = None
                    for rows in outer.listings_by_board.values():
                        for r in rows:
                            if str(r.get("id")) == lid:
                                found = r
                                break
                    if found is None:
                        body = json.dumps({"ok": False, "error": "not found"}).encode()
                        self.send_response(404)
                    else:
                        body = json.dumps({"ok": True, "listing": found}).encode()
                        self.send_response(200)
                else:
                    body = b'{"ok":false}'
                    self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _fmt: str, *_args: Any) -> None:
                pass

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.base_url = f"http://127.0.0.1:{self._srv.server_address[1]}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


class _Stanza(dict):
    def __init__(self, sender: str, *, thread: str = "t-broker", held_s: int = 0):
        super().__init__({"type": "chat", "from": sender, "body": ""})
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, THREAD).text = thread
        if held_s:
            when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - held_s))
            ET.SubElement(self.xml, "{urn:xmpp:delay}delay", stamp=when)


class _Sealed:
    def __init__(self):
        self.xml = ET.Element("{jabber:client}message")
        ET.SubElement(self.xml, STORE)


def _door(monkeypatch: pytest.MonkeyPatch, body: str | dict, *, seat: str = "market",
          dark: bool = False, held_s: int = 0, thread: str = "t-broker"):
    from xlii.config import GlobalConfig

    h = _House([OWNER])
    m = _Mouth(SM.SeatAccount(seat, f"{seat}@home.example", seat), h,
               _Xep(encrypted=True, body=body if isinstance(body, str) else json.dumps(body)))
    m.plain = []
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: dark)
    monkeypatch.setattr(SM, "busy_seats", lambda cfg: set())
    if dark:
        monkeypatch.setattr(SM, "states", lambda cfg: {seat: (SM.UNAVAILABLE, "the house is dark")})
    monkeypatch.setattr("xlii.roster.lane_open", lambda name, roster=None: True)
    sent, turns = [], []

    async def send(client, to, text, dress=None):
        sealed = _Sealed()
        if dress is not None:
            dress(sealed)
        sent.append((to, json.loads(text) if text.startswith("{") else text, sealed))

    def run_seat(name, ask):
        turns.append(ask)
        return type("A", (), {"ok": True, "reply": "seat reply", "detail": ""})()

    asyncio.run(SM.handle_dm(m, _Stanza(OWNER + "/phone", thread=thread, held_s=held_s),
                             cfg_load=GlobalConfig.load, run_seat=run_seat, send=send))
    return h, sent, turns


# --------------------------------------------------------------------------- #
#  1. Stock seat spec, no-live-by-default (#58), and service discovery
# --------------------------------------------------------------------------- #

def test_broker_stock_seat_installs_cleanly_not_live_and_advertises_widget(isolated_env):
    """source: owner 2026-12-16 & 2026-12-17 (speak-easy #63 & #58: market is an optional read-only stock seat renamed from broker, with its own desk and xlii-market card, ships with live=False, and advertises urn:xlii:widget:market only for market)"""
    assert "market" in STOCK_SEATS and "market" not in CORE_SEATS
    assert "broker" not in STOCK_SEATS
    spec = STOCK_SEATS["market"]
    assert spec.live is False
    assert spec.hire == "read" and spec.cap == "worker"
    assert spec.agent_desk is True and spec.loadout_only is True and spec.plugins is True
    assert stock_loadout(spec) == ["xlii-market"]

    ok, note = install_stock_seat("market")
    assert ok is True and "seat added" in note
    from xlii.roster import load_roster

    row = load_roster().seats["market"]
    assert row.live is False and row.lane is False and row.agent_desk is True and row.loadout_only is True

    # Service discovery advertises market widget ONLY on market (never broker or any other seat)
    assert WW.widgets_of("market") == ["market"]
    assert WW.features_of("market") == ["urn:xlii:seat:0", "urn:xlii:widget:market"]
    for other in ("broker", "dj", "courier", "paperbot", "scribe", "atlas", "turner", "iris", "biff", "porter"):
        assert "market" not in WW.widgets_of(other) and "broker" not in WW.widgets_of(other), other

    # Card manifest is strictly read-only (observe only, zero write actions)
    manifest = plugin_mod.Plugin(id="xlii-market").manifest()
    assert manifest is not None
    assert set(manifest.action_ids) == {"boards", "listings", "listing"}
    assert all(a.risk == "observe" and a.plan is False and a.untrusted_output is True for a in manifest.actions)


# --------------------------------------------------------------------------- #
#  2. Stand-in market wire contract field-for-field + OMEMO door + audit safety
# --------------------------------------------------------------------------- #

def test_broker_wire_matches_drafted_contract_against_stand_in_market(isolated_env, monkeypatch):
    """source: spec xlii-mojo docs/widgets/broker.md & speak-easy #63 (wire hello/boards/deals match field for field against a stand-in market, newest first, alias-only by, https-only links, counts-only audit, never a seat turn)"""
    zw = "\u200b"
    standin = _StandInMarket({
        "hire": [
            {
                "id": "list-100",
                "board": "hire",
                "title": f"Need a seat that reads sample manuals{zw}",
                "body": "Two weeks, sample shop work.",
                "poster_name": "sample_shop",
                "poster_jid": "hidden@market.example",
                "created_at": "2026-12-16T10:00:00Z",
            },
            {
                "id": "list-101",
                "board": "hire",
                "title": "Need routing helper",
                "body": "One week.",
                # Hostile/broken server putting a raw JID in poster_name -> must collapse to "member"
                "poster_name": "leaked.house@market.example",
                "created_at": "2026-12-16T12:00:00Z",
            },
        ],
        "tools": [
            {
                "id": "tool-200",
                "board": "tools",
                "title": "Sample lint pack",
                "body": "Read-only checker.",
                "poster_name": "",
                "link": "http://insecure.example/bad",   # non-https must be dropped!
                "created_at": "2026-12-16T11:00:00Z",
            },
        ],
    })
    monkeypatch.setenv(BD.API_BASE_ENV, standin.base_url)
    try:
        # 1. hello via real seat_mouths OMEMO door -> zero seat turns, thread & no-store set
        h, sent, turns = _door(monkeypatch, {"broker": 1, "cmd": "hello", "id": "h1"})
        assert turns == [] and len(sent) == 1
        _to, ans_hello, sealed = sent[0]
        assert ans_hello == {
            "broker": 1,
            "ack": "hello",
            "id": "h1",
            "seat": "market",
            "can": ["boards", "deals"],
            "markets": [{"id": "xlii", "name": "market.xlii.work"}],
        }
        assert sealed.xml.find(THREAD).text == "t-broker"
        assert sealed.xml.find(NO_STORE) is not None and sealed.xml.find(STORE) is None

        # 2. boards (all boards) -> newest first, raw JID never leaks, https-only links, hygiene stripped
        h, sent, turns = _door(monkeypatch, {"broker": 1, "cmd": "boards", "id": "b1"})
        assert turns == [] and len(sent) == 1
        _to, ans_boards, _ = sent[0]
        assert ans_boards["broker"] == 1 and ans_boards["ack"] == "boards" and ans_boards["id"] == "b1"
        assert [b["id"] for b in ans_boards["boards"]] == ["hire", "for-hire", "gigs", "tools", "collab"]
        items = ans_boards["items"]
        assert [it["id"] for it in items] == ["list-101", "tool-200", "list-100"]
        assert ans_boards["line"] == "3 listings, newest first"

        by_id = {it["id"]: it for it in items}
        assert by_id["list-100"]["by"] == "sample_shop"
        assert zw not in by_id["list-100"]["title"]
        assert by_id["list-100"]["link"] == "https://market.xlii.work/l/list-100/"
        assert by_id["list-100"]["market"] == "xlii"
        assert "hidden@market.example" not in json.dumps(ans_boards)
        # Raw JID in poster_name and blank alias both collapse to "member"
        assert by_id["list-101"]["by"] == "member"
        assert by_id["tool-200"]["by"] == "member"
        # Non-https link dropped in favor of safe https canonical link (never http://)
        assert by_id["tool-200"]["link"].startswith("https://")
        assert "http://" not in json.dumps(ans_boards)

        # Audit words carry counts only — never a title, alias, or query
        audit_text = " ".join(str(x) for row in h.audits for x in (row if isinstance(row, tuple) else (row,)))
        assert "broker boards 3" in audit_text
        assert "sample_shop" not in audit_text and "manuals" not in audit_text

        # 3. board filter + search q (Option B: "broker": 1 mark coexists cleanly with "market": "xlii")
        ans_q, audit_q = BD.run("market", {"broker": 1, "cmd": "boards", "id": "b2", "market": "xlii", "board": "hire", "q": "manuals"})
        assert [it["id"] for it in ans_q["items"]] == ["list-100"]
        assert ans_q["line"] == "1 listing, newest first"
        assert audit_q == "boards 1"

        # 4. deals: empty desk returns empty buying/selling; populated desk normalizes states, aliases, https-only links
        ans_empty, audit_empty = BD.run("market", {"broker": 1, "cmd": "deals", "id": "d0"})
        assert ans_empty == {
            "broker": 1, "ack": "deals", "id": "d0",
            "buying": [], "selling": [], "line": "No deals yet.",
        }
        assert audit_empty == "deals 0+0"

        dp = BD.deals_path("market")
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_text(json.dumps({
            "buying": [{
                "id": "deal-1",
                "with": "sample_seller",
                "what": "sample routing seat, one week",
                "state": "running",
                "at": 1797096400,
                "line": "job 3 of 5 done",
                "link": "https://market.xlii.work/d/deal-1/",
            }],
            "selling": [{
                "id": "deal-2",
                "with": "raw.buyer@market.example",    # raw address must collapse to "member"
                "what": "sample manual reading",
                "state": "unknown-state",          # unknown state must normalize to "offered"
                "at": 1797099700,
                "link": "javascript:alert(1)",     # non-https link must be dropped
            }],
        }), encoding="utf-8")

        ans_deals, audit_deals = BD.run("market", {"broker": 1, "cmd": "deals", "id": "d1"})
        assert ans_deals["line"] == "1 bought, 1 sold"
        assert audit_deals == "deals 1+1"
        assert ans_deals["buying"][0]["state"] == "running"
        assert ans_deals["buying"][0]["link"] == "https://market.xlii.work/d/deal-1/"
        assert ans_deals["selling"][0]["with"] == "member"
        assert ans_deals["selling"][0]["state"] == "offered"
        assert "link" not in ans_deals["selling"][0]
    finally:
        standin.close()


# --------------------------------------------------------------------------- #
#  3. Read-only enforcement, DARK fail-closed, redirect/oversize refusal, wrong seat drop
# --------------------------------------------------------------------------- #

def test_broker_wire_is_read_only_respects_dark_and_refuses_redirects_and_wrong_seat(isolated_env, monkeypatch):
    """source: owner 2026-12-16 (speak-easy #63: read-only enforced with no write verbs, fail-closed DARK, no redirects, bounded reads, wire asks dropped at other seats)"""
    standin = _StandInMarket(
        {"hire": [{"id": "l1", "board": "hire", "title": "Sample", "body": "Hi", "poster_name": "sample_user", "created_at": 100}]},
        redirect_board="gigs",
        oversize_board="collab",
    )
    monkeypatch.setenv(BD.API_BASE_ENV, standin.base_url)
    try:
        # Every write verb is refused cleanly — no write code exists
        for verb in ("post", "offer", "accept", "buy", "sell", "pay", "delete"):
            ans, audit = BD.run("market", {"broker": 1, "cmd": verb, "id": "w1"})
            assert ans["no"] == "bad-ask" and "read only" in ans["line"].lower()
            assert "bad-ask" in audit

        # Non-loopback XLII_MARKET_BASE is ignored (falls back to market.xlii.work)
        monkeypatch.setenv(BD.API_BASE_ENV, "http://100.64.1.2:9000")
        assert BD.xlii_api_base() == (BD.DEFAULT_API_BASE, False)
        monkeypatch.setenv(BD.API_BASE_ENV, standin.base_url)

        # Redirect and oversized response are refused honestly
        ans_redir, _ = BD.run("market", {"broker": 1, "cmd": "boards", "id": "r1", "board": "gigs"})
        assert ans_redir["no"] == "unavailable" and "not answering" in ans_redir["line"]
        ans_big, _ = BD.run("market", {"broker": 1, "cmd": "boards", "id": "r2", "board": "collab"})
        assert ans_big["no"] == "unavailable"

        # Fail-closed DARK: zero requests sent to stand-in when dark OR when house meter raises
        before = len(standin.requests)
        monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
        ans_dark, audit_dark = BD.run("market", {"broker": 1, "cmd": "boards", "id": "dk1", "board": "hire"})
        assert ans_dark["no"] == "closed" and audit_dark == "boards closed"
        assert len(standin.requests) == before

        def _meter_broken() -> bool:
            raise OSError("meter unreadable")

        monkeypatch.setattr("xlii.power.house_is_dark", _meter_broken)
        ans_err, _ = BD.run("market", {"broker": 1, "cmd": "boards", "id": "dk2", "board": "hire"})
        assert ans_err["no"] == "closed"
        assert len(standin.requests) == before

        # Held ask at market's door is answered stale without running; wire ask at old broker or another seat is never a turn
        monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
        _h, sent_held, turns_held = _door(monkeypatch, {"broker": 1, "cmd": "boards", "id": "old"}, held_s=600)
        assert turns_held == [] and sent_held[0][1]["no"] == "stale"

        for wrong_seat in ("courier", "broker"):
            _h2, sent_wrong, turns_wrong = _door(monkeypatch, {"broker": 1, "cmd": "hello"}, seat=wrong_seat)
            assert turns_wrong == [] and sent_wrong == []
    finally:
        standin.close()


# --------------------------------------------------------------------------- #
#  4. Broker-only scoping: no other seat and never Mojo can subscribe or call xlii-market
# --------------------------------------------------------------------------- #

def test_market_card_is_scoped_strictly_to_broker_and_refused_to_mojo_and_other_seats(isolated_env, monkeypatch):
    """source: review2 2026-12-16 (proposals/broker-seat.md §6 point 3: market connector cards are scoped to broker — refused to Mojo, other seats, and project desk subscriptions; broker calls return fenced untrusted data)"""
    from xlii import shellgate
    from xlii.tool_handlers.plugins import t_plugin_call

    assert SC.is_market_card("xlii-market") is True
    assert "xlii.instrument_scripts.xlii_market" in shellgate.NETWORK_INSTRUMENT_SCRIPTS

    # Project desk subscriptions refuse market connector cards
    xli_dir = isolated_env / "proj" / ".xlii"
    xli_dir.mkdir(parents=True)
    state = SimpleNamespace(elevated=True, project=SimpleNamespace(xli_dir=xli_dir))
    allowed, reason = plugin_mod.can_subscribe(state, plugin_mod.Plugin(id="xlii-market"))
    assert allowed is False and "market seat" in (reason or "")
    assert plugin_mod.add_subscription(xli_dir, "xlii-market") is False
    plugin_mod.save_subscriptions(xli_dir, ["xlii-market", "wikipedia"])
    assert plugin_mod.load_subscriptions(xli_dir) == ["wikipedia"]

    # Turn-subscription gating drops market cards from Mojo, old broker, and other seats, keeps them on market
    assert SC.gate_market(["xlii-market", "wikipedia"], SimpleNamespace(seat_name="", seat_room="")) == ["wikipedia"]
    assert SC.gate_market(["xlii-market", "wikipedia"], SimpleNamespace(seat_name="dj", seat_room="")) == ["wikipedia"]
    assert SC.gate_market(["xlii-market", "wikipedia"], SimpleNamespace(seat_name="broker", seat_room="")) == ["wikipedia"]
    assert SC.gate_market(["xlii-market", "wikipedia"], SimpleNamespace(seat_name="market", seat_room="")) == [
        "xlii-market", "wikipedia",
    ]

    # t_plugin_call refuses Mojo (seat_name=""), old broker, and other seats ("dj", "courier")
    for caller in ("", "dj", "courier", "broker"):
        ctx = SimpleNamespace(
            seat_name=caller, live_seat="", seat_room="", project=None, cfg=None,
            subscribed_plugins=["xlii-market"],
        )
        res = t_plugin_call(ctx, {"plugin": "xlii-market", "action": "boards", "params": {}})
        assert res.is_error is True and "market seat" in res.content

    # Instrument script itself refuses non-market seats
    with pytest.raises(xm_cli.Refusal, match="market seat"):
        xm_cli.v_boards(SimpleNamespace(seat="dj"))

    # The market seat itself CAN call xlii-market through t_plugin_call against the stand-in, fenced as UNTRUSTED
    standin = _StandInMarket({
        "hire": [{
            "id": "l-42", "board": "hire", "title": "Sample CNC task",
            "body": "Two days work.", "poster_name": "sample_poster", "created_at": 1797099400,
        }],
    })
    monkeypatch.setenv(BD.API_BASE_ENV, standin.base_url)
    try:
        install_stock_seat("market")
        market_ctx = SimpleNamespace(
            seat_name="market", live_seat="", seat_room="", project=None, cfg=None,
            subscribed_plugins=["xlii-market"],
        )
        res_list = t_plugin_call(
            market_ctx,
            {"plugin": "xlii-market", "action": "listings", "params": {"board": "hire"}},
        )
        assert res_list.is_error is False
        assert "<<<UNTRUSTED xlii-market" in res_list.content
        assert "Sample CNC task" in res_list.content and "sample_poster" in res_list.content

        res_one = t_plugin_call(
            market_ctx,
            {"plugin": "xlii-market", "action": "listing", "params": {"id": "l-42"}},
        )
        assert res_one.is_error is False and "https://market.xlii.work/l/l-42/" in res_one.content
    finally:
        standin.close()


# --------------------------------------------------------------------------- #
#  5. Multi-market choice when two market connectors exist on broker's loadout
# --------------------------------------------------------------------------- #

def test_broker_wire_offers_multi_market_choice_when_two_connectors_exist(isolated_env, monkeypatch):
    """source: spec proposals/broker-seat.md §4 & docs/widgets/broker.md (when market holds two market connectors, hello lists both in markets and boards routes by market id)"""
    install_stock_seat("market")

    # Install a second read-only market connector card on broker's loadout
    second_md = """---
id: sample-market
name: Sample Market
market_id: sample-market
market_site: https://sample-market.example
market_boards:
  - {id: gigs, name: Gigs}
  - {id: tools, name: Tools}
description: Stand-in second market connector for multi-market broker test
categories: [market, reference]
effect: read-only
trust: subscription
actions:
  - id: listings
    description: Read listings from Sample Market
    method: GET
    url: https://sample-market.example/api/listings
    untrusted_output: true
    output: interpret
    params:
      board: {default: ""}
---
# Sample Market
"""
    plugin_mod.PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    (plugin_mod.PLUGINS_DIR / "sample-market.md").write_text(second_md, encoding="utf-8")

    import xlii.persona as P

    persona_path = P.PERSONAS_DIR / "market.md"
    persona_path.write_text(
        persona_path.read_text(encoding="utf-8").replace(
            "plugins: [xlii-market]",
            "plugins: [xlii-market, sample-market]",
        ),
        encoding="utf-8",
    )

    from xlii import plugin_call

    def _fake_invoke(plugin_id: str, raw_md: str, action_id: str, params: dict[str, Any], **kw: Any):
        assert plugin_id == "sample-market" and action_id == "listings"
        assert kw.get("seat") == "market"
        body = json.dumps({"listings": [{
            "id": "sm-9",
            "board": "gigs",
            "title": "Sample second-market gig",
            "body": "Remote helper needed.",
            "poster_name": "sample_other_org",
            "created_at": 1797100000,
        }]})
        return plugin_call.ActionResult(
            plugin_id=plugin_id, action_id=action_id, mode="interpret",
            code=200, body=body, user_text=body, model_text=body, error="",
        )

    monkeypatch.setattr(plugin_call, "invoke_action", _fake_invoke)

    ans_hello, _ = BD.run("market", {"broker": 1, "cmd": "hello"})
    assert ans_hello["markets"] == [
        {"id": "xlii", "name": "market.xlii.work"},
        {"id": "sample-market", "name": "Sample Market"},
    ]

    ans_second, audit_second = BD.run(
        "market", {"broker": 1, "cmd": "boards", "id": "m2", "market": "sample-market", "board": "gigs"},
    )
    assert ans_second["ack"] == "boards" and ans_second["id"] == "m2"
    assert [b["id"] for b in ans_second["boards"]] == ["gigs", "tools"]
    assert len(ans_second["items"]) == 1
    assert ans_second["items"][0]["market"] == "sample-market"
    assert ans_second["items"][0]["link"] == "https://sample-market.example/l/sm-9/"
    assert audit_second == "boards 1"

    ans_bad, _ = BD.run("market", {"broker": 1, "cmd": "boards", "id": "m3", "market": "no-such-market"})
    assert ans_bad["no"] == "bad-ask"


# --------------------------------------------------------------------------- #
#  6. A link back to the market points at the market
# --------------------------------------------------------------------------- #

def test_a_link_back_to_the_market_never_points_off_the_market(isolated_env, monkeypatch):
    """source: spec xlii-mojo docs/widgets/broker.md ("Each listing and deal has a link back to the market (https only), where the owner acts") — review 2026-12-16: a row's own link was passed on whatever its host, so a stranger's listing could put any https page on the phone, and in broker's own turn, as the market's"""
    site = BD.DEFAULT_MARKET_SITE
    host = urllib.parse.urlsplit(site).hostname
    off = [
        "https://elsewhere.example/sign-in",
        f"https://{host}.elsewhere.example/l/1/",          # a host that only begins with the market's
        f"https://{host}:8443/l/2/",                       # another port is another site
        f"https://elsewhere.example/?next={site}",
        f"https://elsewhere.example\\@{host}/l/4/",
    ]
    rows = [{"id": f"off-{i}", "board": "hire", "title": f"Sample listing {i}", "body": "Sample.", "poster_name": "sample_poster",
             "created_at": 1797000000 + i, "link": link} for i, link in enumerate(off)]
    rows.append({"id": "on-1", "board": "hire", "title": "Sample listing on the site", "body": "Sample.",
                 "poster_name": "sample_poster", "created_at": 1797000100, "link": f"{site}/l/on-1/?ref=sample"})
    standin = _StandInMarket({"hire": rows})
    monkeypatch.setenv(BD.API_BASE_ENV, standin.base_url)
    try:
        ans, _audit = BD.run("market", {"broker": 1, "cmd": "boards", "id": "k1", "board": "hire"})
        by_id = {it["id"]: it for it in ans["items"]}
        assert len(by_id) == len(rows)
        for i, link in enumerate(off):
            # the row is kept; its link is the market's own page for that id
            assert by_id[f"off-{i}"]["link"] == f"{site}/l/off-{i}/", link
        assert by_id["on-1"]["link"] == f"{site}/l/on-1/?ref=sample"
        assert "elsewhere.example" not in json.dumps(ans)

        # what market's own turn is handed through the card: the same
        text = xm_cli.v_listings(SimpleNamespace(seat="market", board="hire", q="", limit="50"))
        assert "elsewhere.example" not in text and f"{site}/l/off-0/" in text

        # a deal's link likewise: on a market this seat reads, or none
        dp = BD.deals_path("market")
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_text(json.dumps({
            "buying": [{"id": "deal-off", "with": "sample_seller", "what": "sample seat, one week", "state": "accepted",
                        "at": 2, "link": "https://elsewhere.example/pay"}],
            "selling": [{"id": "deal-on", "with": "sample_buyer", "what": "sample reading", "state": "running",
                         "at": 1, "link": f"{site}/d/deal-on/"}],
        }), encoding="utf-8")
        deals, _ = BD.run("market", {"broker": 1, "cmd": "deals", "id": "k2"})
        assert "link" not in deals["buying"][0] and deals["buying"][0]["state"] == "accepted"
        assert deals["selling"][0]["link"] == f"{site}/d/deal-on/"
    finally:
        standin.close()


# --------------------------------------------------------------------------- #
#  7. An answer that is no list of listings is said, never shown as an empty board
# --------------------------------------------------------------------------- #

class _FixedMarket:
    """A 127.0.0.1 market that answers each board with one fixed body and 200,
    whatever the body is; a listing asked by id gets *listing_body*, and the id
    ``gone`` the market's own 404."""

    def __init__(self, bodies: dict[str, str], listing_body: str = '{"ok": true}') -> None:
        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlsplit(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                code = 200
                if parsed.path == "/market-get-listing" and (qs.get("id") or [""])[0] == "gone":
                    body, code = '{"ok": false, "error": "not found"}', 404
                elif parsed.path == "/market-get-listing":
                    body = listing_body
                else:
                    body = bodies.get((qs.get("board") or [""])[0], "{}")
                raw = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, _fmt: str, *_args: Any) -> None:
                pass

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.base_url = f"http://127.0.0.1:{self._srv.server_address[1]}"
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


_SECOND_MARKET_HTTP = """---
id: sample-market
name: Sample Market
market_id: sample-market
market_site: https://sample-market.example
market_boards:
  - {id: gigs, name: Gigs}
description: Stand-in second market connector
categories: [market, reference]
effect: %(effect)s
trust: subscription
actions:
  - id: listings
    description: Read listings from Sample Market
    method: %(method)s
    url: https://sample-market.example/api/listings
    untrusted_output: true
    output: interpret
    params:
      board: {default: ""}
---
# Sample Market
"""


_SECOND_MARKET_INSTRUMENT = """---
id: sample-market
name: Sample Market
style: instrument
market_id: sample-market
market_site: https://sample-market.example
market_boards:
  - {id: gigs, name: Gigs}
description: Stand-in second market connector, as an instrument
categories: [market, reference, instrument]
effect: read-only
trust: subscription
risk: %(risk)s
plan: false
probe:
  module: json
transport:
  kind: argv
actions:
  - id: listings
    description: Read listings from Sample Market
    risk: %(risk)s
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-c", "print('{}')"]
---
# Sample Market
"""


def _second_market(monkeypatch: pytest.MonkeyPatch, body: str, *, card: str = _SECOND_MARKET_HTTP,
                   method: str = "GET", effect: str = "read-only", risk: str = "observe") -> list[str]:
    """A second market card on broker's loadout whose call is answered with
    *body* and never leaves the test. Returns the list its calls are noted in."""
    import xlii.persona as P
    from xlii import plugin_call

    persona = P.PERSONAS_DIR / "market.md"
    if not persona.exists():
        install_stock_seat("market")
    text = persona.read_text(encoding="utf-8")
    if "sample-market" not in text:
        assert "plugins: [xlii-market]" in text
        persona.write_text(text.replace("plugins: [xlii-market]", "plugins: [xlii-market, sample-market]"), encoding="utf-8")
    plugin_mod.PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    (plugin_mod.PLUGINS_DIR / "sample-market.md").write_text(
        card % {"method": method, "effect": effect, "risk": risk}, encoding="utf-8")
    calls: list[str] = []

    def _invoke(plugin_id: str, raw_md: str, action_id: str, params: dict[str, Any], **_kw: Any):
        calls.append(f"{plugin_id}.{action_id}")
        return plugin_call.ActionResult(plugin_id=plugin_id, action_id=action_id, mode="interpret",
                                        code=200, body=body, user_text=body, model_text=body, error="")

    monkeypatch.setattr(plugin_call, "invoke_action", _invoke)
    return calls


def test_an_answer_that_is_no_list_of_listings_is_said_and_never_an_empty_board(isolated_env, monkeypatch):
    """source: spec xlii-mojo docs/widgets/broker.md ("A refusal is `no` with broker's `line`") — review 2026-12-16: a 200 answer with no listings in it (an error object, null, a bare list, a string) read as "No listings match.", a failure shown as an empty board"""
    market = _FixedMarket({
        "hire": '{"ok": false, "error": "sample trouble", "listings": []}',   # the market's own no, a list beside it
        "gigs": "null",
        "tools": "[1, 2]",
        "collab": '{"ok": true, "listings": "none"}',
        "for-hire": '{"ok": true, "listings": []}',
    })
    monkeypatch.setenv(BD.API_BASE_ENV, market.base_url)
    try:
        for board in ("hire", "gigs", "tools", "collab"):
            ans, audit = BD.run("market", {"broker": 1, "cmd": "boards", "id": "u1", "board": board})
            assert ans.get("no") == "unavailable" and "unreadable" in ans["line"], board
            assert "items" not in ans and audit == "boards unavailable"
        # a board that truly holds nothing still reads as empty
        ans, audit = BD.run("market", {"broker": 1, "cmd": "boards", "id": "u2", "board": "for-hire"})
        assert ans["ack"] == "boards" and ans["items"] == [] and ans["line"] == "No listings match."
        assert audit == "boards 0"
        # every board at once: the unreadable one is said, not passed over
        ans, _ = BD.run("market", {"broker": 1, "cmd": "boards", "id": "u3"})
        assert ans.get("no") == "unavailable"

        # market's own turn, through the card: the same
        with pytest.raises(xm_cli.Refusal, match="unreadable"):
            xm_cli.v_listings(SimpleNamespace(seat="market", board="hire", q="", limit="20"))
        with pytest.raises(xm_cli.Refusal, match="unreadable"):
            xm_cli.v_listing(SimpleNamespace(seat="market", id="l-1"))           # 200, and no listing in it
        assert "not found" in xm_cli.v_listing(SimpleNamespace(seat="market", id="gone"))   # the market's own 404

        # a second market's card: the same
        ask = {"broker": 1, "cmd": "boards", "id": "u4", "market": "sample-market"}
        calls = _second_market(monkeypatch, '{"error": "sample trouble"}')
        ans, audit = BD.run("market", ask)
        assert ans.get("no") == "unavailable" and "unreadable" in ans["line"] and calls == ["sample-market.listings"]
        _second_market(monkeypatch, '{"listings": []}')
        ans, _ = BD.run("market", ask)
        assert ans["ack"] == "boards" and ans["items"] == [] and ans["line"] == "No listings yet."
    finally:
        market.close()


# --------------------------------------------------------------------------- #
#  8. Guards that no test held
# --------------------------------------------------------------------------- #

def test_the_market_read_goes_through_the_houses_address_guard(isolated_env, monkeypatch):
    """source: spec speak-easy #63 (the board's item for this read, 2026-12-16: "what the card may reach (the house's fetch limits and address guard)") — review 2026-12-16: every test read the loopback stand-in, which skips the guard, so the guard on the market's own address was held by no test"""
    import socket

    monkeypatch.delenv(BD.API_BASE_ENV, raising=False)
    asked: list[str] = []

    def _resolves_inside(host, port, *_a, **_kw):
        asked.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _resolves_inside)
    ans, audit = BD.run("market", {"broker": 1, "cmd": "boards", "id": "g1", "board": "hire"})
    # refused before any connection: the fixture fails this test on any HTTPS connect
    assert ans["no"] == "unavailable" and audit == "boards unavailable"
    assert asked == [urllib.parse.urlsplit(BD.DEFAULT_API_BASE).hostname]


def test_a_market_card_is_dropped_at_turn_build_from_every_turn_but_brokers(isolated_env):
    """source: spec proposals/broker-seat.md §6 point 3 (no seat but broker, and never Mojo, can call the market card) — review 2026-12-16: the gate was tested as a function; that the turn build calls it was held by no test"""
    from xlii.agent import Agent

    cards = ["xlii-market", "wikipedia"]

    def turn(**session: Any) -> list[str]:
        base = dict(seat_star=False, seat_room="", seat_name="", extra_subscriptions=list(cards),
                    plugin_xli_dirs=(), seat_traffic=False)
        return Agent._turn_subscriptions(SimpleNamespace(session=SimpleNamespace(**(base | session)),
                                                         project=SimpleNamespace(xli_dir=None)))

    assert turn(seat_star=True, seat_loadout_only=True, seat_name="market") == cards        # market seat's own run
    assert turn(seat_star=True, seat_loadout_only=True, seat_name="broker") == ["wikipedia"] # old name no longer holds it
    assert turn(seat_star=True, seat_loadout_only=True, seat_name="dj") == ["wikipedia"]     # in another seat's loadout
    assert turn(seat_room="market", seat_room_loadout_only=True) == cards                    # a /chat room of market
    assert turn(seat_room="broker", seat_room_loadout_only=True) == ["wikipedia"]
    assert turn(seat_room="dj", seat_room_loadout_only=True) == ["wikipedia"]
    # Mojo's own turn, the card written by hand into a desk's plugins.txt
    xli = isolated_env / "desk" / ".xlii"
    xli.mkdir(parents=True)
    (xli / plugin_mod.SUBSCRIPTION_FILENAME).write_text("xlii-market\nwikipedia\n", encoding="utf-8")
    mojo = SimpleNamespace(session=SimpleNamespace(seat_star=False, seat_room="", seat_name="", extra_subscriptions=[],
                                                   plugin_xli_dirs=(), seat_traffic=False),
                           project=SimpleNamespace(xli_dir=xli))
    assert Agent._turn_subscriptions(mojo) == ["wikipedia"]


def test_a_deals_file_that_is_a_link_is_never_read(isolated_env):
    """source: invariant the pad's deals come from the file on broker's own desk and never through a link out of it — review 2026-12-16: the check was held by no test"""
    outside = isolated_env / "elsewhere.json"
    outside.write_text(json.dumps({"buying": [{"id": "d-out", "what": "from outside broker's desk"}]}), encoding="utf-8")
    dp = BD.deals_path("market")
    dp.parent.mkdir(parents=True, exist_ok=True)
    dp.symlink_to(outside)
    ans, audit = BD.run("market", {"broker": 1, "cmd": "deals", "id": "s1"})
    assert ans["buying"] == [] and ans["selling"] == [] and audit == "deals 0+0"
    # the desk folder itself a link: the same
    dp.unlink()
    dp.parent.rmdir()
    real = isolated_env / "elsewhere-desk"
    real.mkdir()
    (real / "deals.json").write_text(outside.read_text(encoding="utf-8"), encoding="utf-8")
    dp.parent.symlink_to(real, target_is_directory=True)
    ans, _ = BD.run("market", {"broker": 1, "cmd": "deals", "id": "s2"})
    assert ans["buying"] == [] and ans["line"] == "No deals yet."
    # and the plain file is read
    dp.parent.unlink()
    dp.parent.mkdir()
    dp.write_text(outside.read_text(encoding="utf-8"), encoding="utf-8")
    ans, _ = BD.run("market", {"broker": 1, "cmd": "deals", "id": "s3"})
    assert [d["id"] for d in ans["buying"]] == ["d-out"]


def test_a_second_markets_card_is_called_only_when_it_only_looks_and_never_in_the_dark(isolated_env, monkeypatch):
    """source: owner 2026-12-15 "boards first. read only for now" (speak-easy #63) — review 2026-12-16: for a second market's card the pad's own checks (a call that only looks; nothing in the dark) were held by no test"""
    ask = {"broker": 1, "cmd": "boards", "id": "m1", "market": "sample-market"}
    calls = _second_market(monkeypatch, '{"listings": []}')
    ans, _ = BD.run("market", ask)
    assert ans["ack"] == "boards" and calls == ["sample-market.listings"]

    # the house dark: said closed, and the card is not called
    calls.clear()
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    ans, audit = BD.run("market", ask)
    assert ans["no"] == "closed" and audit == "boards closed" and calls == []
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    # a card whose listings action writes, is not marked read-only, or is an instrument that acts: never called from the pad
    for kw in ({"method": "POST"}, {"effect": "external-write"}, {"card": _SECOND_MARKET_INSTRUMENT, "risk": "act"}):
        calls = _second_market(monkeypatch, '{"listings": []}', **kw)
        ans, _ = BD.run("market", ask)
        assert ans.get("no") == "unavailable" and calls == [], kw
    # an instrument that only looks is called
    calls = _second_market(monkeypatch, '{"listings": []}', card=_SECOND_MARKET_INSTRUMENT)
    ans, _ = BD.run("market", ask)
    assert ans["ack"] == "boards" and calls == ["sample-market.listings"]
