"""Box half of speak-easy #69: wire marks and WebXDC update isolation.

Pins both halves of the box-side rule on speak-easy #69 (dispatch 2026-12-16
23:01 CST; mojo-desk 2026-12-16 21:33 CST; review's cases on #62):

1. A MojoWire ask is taken ONLY when it carries BOTH marks:
   - a non-empty outer ``<thread>``, AND
   - a JSON object body with the widget's name as a key whose value is the
     integer ``1`` (and no other widget's name so).
   A JSON wire ask sent as plain chat (no ``<thread>``), or without integer 1,
   is never read as a widget's ask — in appster's chat or any other seat's.

2. A message carrying a WebXDC update mark (``urn:xmpp:webxdc:0`` on the outer
   stanza or decrypted inner stanza) is NEVER a seat's turn, NEVER a wire ask,
   and NEVER the owner's ask (the one exception remains dj's own unencrypted
   ``"dj": 1`` remote press in dj's chat, which runs by code and never starts
   a seat turn).
"""

from __future__ import annotations

import asyncio
import json
from xml.etree import ElementTree as ET

import pytest

from tests.test_seat_jids import _House, _Mouth
from xlii import appster_desk as AD
from xlii import dj_remote as DR
from xlii import seat_mouths as SM
from xlii import toolroom_ledger as TL
from xlii import widget_wire as WW

OWNER = "sample-owner@home.example"
THREAD = "{jabber:client}thread"
WEBXDC_X = f"{{{DR.NS_WEBXDC}}}x"
WEBXDC_DATA = f"{{{DR.NS_WEBXDC}}}data"


@pytest.fixture
def isolated_house(tmp_path, monkeypatch):
    """Isolated config and HOME for seat mouths, appster, scribe, and turner."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(mode=0o700)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    import xlii.config as C
    from xlii.config import GlobalConfig

    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    cfg = GlobalConfig.load()
    cfg.xmpp = {"domain": "home.example"}
    cfg.save()
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(SM, "busy_seats", lambda _cfg: set())
    monkeypatch.setattr("xlii.roster.lane_open", lambda _name, roster=None: True)
    return tmp_path, GlobalConfig


class _Stanza(dict):
    def __init__(self, sender: str, *, thread: str = "", webxdc_outer: bool = False, body: str = ""):
        super().__init__({"type": "chat", "from": sender, "body": body})
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, THREAD).text = thread
        if webxdc_outer:
            ET.SubElement(self.xml, WEBXDC_X)


class _Inner(dict):
    def __init__(self, body: str, *, webxdc_inner: bool = False):
        super().__init__({"body": body})
        self.xml = ET.Element("{jabber:client}message")
        if webxdc_inner:
            ET.SubElement(self.xml, WEBXDC_X)


class _TrustedXep:
    def __init__(self, *, encrypted: bool = True, body: str = "", webxdc_inner: bool = False):
        self.encrypted = encrypted
        self.body = body
        self.webxdc_inner = webxdc_inner
        self.decrypt_calls = 0

    def is_encrypted(self, _stanza):
        return {"eu.siacs.conversations.axolotl"} if self.encrypted else set()

    async def decrypt_message(self, _stanza):
        self.decrypt_calls += 1
        info = type("D", (), {"trust_level_name": "TRUSTED", "identity_key": b"k"})()
        return _Inner(self.body, webxdc_inner=self.webxdc_inner), info


class _Sealed:
    def __init__(self):
        self.xml = ET.Element("{jabber:client}message")


def _send_dm(
    cfg_cls,
    *,
    seat: str,
    body: str | dict,
    thread: str = "",
    encrypted: bool = True,
    webxdc_outer: bool = False,
    webxdc_inner: bool = False,
):
    h = _House([OWNER])
    raw_body = body if isinstance(body, str) else json.dumps(body)
    xep = _TrustedXep(encrypted=encrypted, body=raw_body, webxdc_inner=webxdc_inner)
    m = _Mouth(SM.SeatAccount(seat, f"{seat}@home.example", seat), h, xep)
    m.plain = []
    sent: list[tuple[str, object, _Sealed]] = []
    turns: list[str] = []

    async def send(client, to, text, dress=None):
        sealed = _Sealed()
        if dress is not None:
            dress(sealed)
        sent.append((to, json.loads(text) if text.startswith("{") else text, sealed))
        return True

    def run_seat(name, ask):
        turns.append(ask)
        return type("A", (), {"ok": True, "reply": f"[{name}] ran", "detail": ""})()

    stanza = _Stanza(
        OWNER + "/phone",
        thread=thread,
        webxdc_outer=webxdc_outer,
        body="" if encrypted else raw_body,
    )
    asyncio.run(SM.handle_dm(m, stanza, cfg_load=cfg_cls.load, run_seat=run_seat, send=send))
    return h, m, sent, turns


# --------------------------------------------------------------------------- #
#  Case 1: typed-looking body with a widget update mark in appster's chat
# --------------------------------------------------------------------------- #

def test_webxdc_marked_typed_body_in_appster_chat_is_never_a_turn_or_ask(isolated_house):
    """source: spec speak-easy #69 (review #62 case 1: a typed-looking body carrying a widget update mark in appster's chat never runs a seat turn or wire ask)"""
    _tmp, cfg_cls = isolated_house

    # Outer <x xmlns="urn:xmpp:webxdc:0"> on an OMEMO message
    h1, m1, sent1, turns1 = _send_dm(
        cfg_cls, seat="appster", body="make me a counter for turner", webxdc_outer=True,
    )
    assert turns1 == [] and sent1 == [] and m1.plain == []
    assert any("webxdc" in status for _, _, status in h1.audits)

    # Decrypted inner <x xmlns="urn:xmpp:webxdc:0"> on an OMEMO message
    h2, m2, sent2, turns2 = _send_dm(
        cfg_cls, seat="appster", body="make me a counter for turner", webxdc_inner=True,
    )
    assert turns2 == [] and sent2 == [] and m2.plain == []
    assert any("webxdc" in status for _, _, status in h2.audits)

    # Even with a thread AND a valid wire JSON body, a WebXDC update mark is refused
    h3, m3, sent3, turns3 = _send_dm(
        cfg_cls,
        seat="appster",
        thread="t-app",
        body={"appster": 1, "cmd": "make", "id": "m1", "shape": "counter", "name": "Rogue", "spec": {"start": 0, "step": 1}, "for": "turner"},
        webxdc_inner=True,
    )
    assert turns3 == [] and sent3 == [] and AD.list_apps() == []
    assert any("webxdc" in status for _, _, status in h3.audits)


# --------------------------------------------------------------------------- #
#  Case 2: wire ask in JSON sent as plain chat (no thread) in appster's chat
# --------------------------------------------------------------------------- #

def test_wire_json_ask_without_thread_or_int_one_is_never_taken_as_widget_ask_in_appster(isolated_house):
    """source: spec speak-easy #69 (review #62 case 2: a wire ask in JSON sent as plain chat without <thread>, or without widget key == 1, is never read as a widget ask)"""
    _tmp, cfg_cls = isolated_house

    # Seed one app so we can also prove plain-chat send/remove cannot touch it
    seeded = AD.register_shape_app(
        shape="counter", name="Parts", spec={"start": 0, "step": 1}, for_seat="turner", app_id="parts",
    )

    # Plain-chat JSON make/send/remove with NO <thread>: none of them run the wire
    for body in (
        {"appster": 1, "cmd": "make", "id": "m1", "shape": "counter", "name": "Injected", "spec": {"start": 0, "step": 1}, "for": "turner"},
        {"appster": 1, "cmd": "send", "id": "s1", "app": seeded["id"], "data": {"n": 99}},
        {"appster": 1, "cmd": "remove", "id": "r1", "app": seeded["id"]},
    ):
        _h, _m, sent, _turns = _send_dm(cfg_cls, seat="appster", body=body, thread="")
        assert not any(isinstance(msg, dict) and msg.get("appster") == 1 for _, msg, _ in sent)

    assert [a["id"] for a in AD.list_apps()] == ["parts"]
    assert AD.read_seat_submissions("turner") == []

    # With a <thread> but widget key NOT integer 1 (string, bool, or 2): never a wire ask
    for bad_mark in (
        {"appster": "hello", "cmd": "hello"},
        {"appster": True, "cmd": "make", "id": "m2", "shape": "counter", "name": "BadBool", "spec": {"start": 0, "step": 1}, "for": "turner"},
        {"appster": 2, "cmd": "make", "id": "m3", "shape": "counter", "name": "BadVer", "spec": {"start": 0, "step": 1}, "for": "turner"},
    ):
        _h, _m, sent, _turns = _send_dm(cfg_cls, seat="appster", body=bad_mark, thread="t-app")
        assert not any(isinstance(msg, dict) and "ack" in msg for _, msg, _ in sent)
    assert [a["id"] for a in AD.list_apps()] == ["parts"]

    # Control: with BOTH marks (<thread> AND {"appster": 1, ...}), the wire still works with zero seat turns
    _h, _m, sent_ok, turns_ok = _send_dm(
        cfg_cls,
        seat="appster",
        thread="t-app",
        body={"appster": 1, "cmd": "make", "id": "m4", "shape": "counter", "name": "Legit", "spec": {"start": 0, "step": 1}, "for": "turner"},
    )
    assert turns_ok == []
    assert len(sent_ok) == 1 and isinstance(sent_ok[0][1], dict) and sent_ok[0][1]["ack"] == "make"
    assert {a["id"] for a in AD.list_apps()} == {"parts", "legit"}


# --------------------------------------------------------------------------- #
#  Case 3: same cases in another seat's chat (turner, scribe)
# --------------------------------------------------------------------------- #

def test_other_seats_reject_webxdc_marked_turns_and_threadless_wire_json(isolated_house):
    """source: spec speak-easy #69 (review #62 case 3: another seat rejects WebXDC-marked turns and never runs a threadless JSON wire ask)"""
    _tmp, cfg_cls = isolated_house

    # 3a. WebXDC-marked typed body in turner's and scribe's chats never runs a turn
    for seat in ("turner", "scribe"):
        for outer, inner in ((True, False), (False, True)):
            h, m, sent, turns = _send_dm(
                cfg_cls, seat=seat, body="log this note now", webxdc_outer=outer, webxdc_inner=inner,
            )
            assert turns == [] and sent == [] and m.plain == [], (seat, outer, inner)
            assert any("webxdc" in status for _, _, status in h.audits)

    # 3b. Threadless JSON wire ask in turner's chat never logs a shift
    _h, _m, sent_t, _turns_t = _send_dm(
        cfg_cls,
        seat="turner",
        thread="",
        body={
            "toolroom": 1,
            "cmd": "close_shift",
            "at": 1797100000,
            "shift_hours": 8,
            "closed": True,
            "total_weight": 1.0,
            "jobs": [{"nickname": "Sample Job", "segments": 1, "weight": 1.0, "hours": 8.0}],
        },
    )
    assert not any(isinstance(msg, dict) and msg.get("toolroom") == 1 for _, msg, _ in sent_t)
    assert TL.shifts("turner") == []

    # Control: with BOTH marks on turner's thread, close_shift works and runs no seat turn
    _h2, _m2, sent_t2, turns_t2 = _send_dm(
        cfg_cls,
        seat="turner",
        thread="t-clock",
        body={
            "toolroom": 1,
            "cmd": "close_shift",
            "at": 1797100000,
            "shift_hours": 8,
            "closed": True,
            "total_weight": 1.0,
            "jobs": [{"nickname": "Sample Job", "segments": 1, "weight": 1.0, "hours": 8.0}],
        },
    )
    assert turns_t2 == [] and len(sent_t2) == 1 and sent_t2[0][1]["ack"] == "close_shift"
    assert len(TL.shifts("turner")) == 1


def test_widget_wire_ask_of_requires_thread_when_given_and_int_one():
    """source: spec speak-easy #69 (widget_wire.ask_of requires integer 1 on the widget key and non-empty thread when thread is passed)"""
    assert WW.ask_of('{"appster": 1, "cmd": "hello"}', thread="t-1") == ("appster", {"appster": 1, "cmd": "hello"})
    assert WW.ask_of('{"appster": 1, "cmd": "hello"}', thread="") is None
    assert WW.ask_of('{"appster": 1, "cmd": "hello"}', thread="   ") is None
    assert WW.ask_of('{"appster": 2, "cmd": "hello"}', thread="t-1") is None
    assert WW.ask_of('{"appster": true, "cmd": "hello"}', thread="t-1") is None
    assert WW.ask_of('{"appster": "hello"}', thread="t-1") is None
    assert WW.ask_of('{"appster": 1, "scribe": 1, "cmd": "hello"}', thread="t-1")[0] == ""


def test_has_webxdc_mark_and_dj_non_press_update_rejected(isolated_house):
    """source: spec speak-easy #69 (dj_remote.has_webxdc_mark detects urn:xmpp:webxdc:0 elements; non-dj WebXDC updates even in dj's chat are dropped with zero turns)"""
    plain_stanza = _Stanza(OWNER + "/phone", body="play jazz")
    assert DR.has_webxdc_mark(plain_stanza) is False
    x_stanza = _Stanza(OWNER + "/phone", webxdc_outer=True)
    assert DR.has_webxdc_mark(x_stanza) is True
    data_stanza = _Stanza(OWNER + "/phone")
    ET.SubElement(data_stanza.xml, WEBXDC_DATA)
    assert DR.has_webxdc_mark(data_stanza) is True

    _tmp, cfg_cls = isolated_house
    # In dj's chat, a non-dj WebXDC update (even encrypted with body) is dropped with zero turns
    h, m, sent, turns = _send_dm(
        cfg_cls, seat="dj", body="skip every track", thread="t-dj", webxdc_outer=True,
    )
    assert turns == [] and sent == [] and m.plain == []
    assert any("webxdc" in status for _, _, status in h.audits)


def test_daemon_on_message_drops_webxdc_marked_stanzas_never_owner_ask(tmp_path, monkeypatch):
    """source: spec speak-easy #69 (a body carrying a widget's update mark is never the owner's ask in the house daemon)"""
    pytest.importorskip("omemo")
    pytest.importorskip("slixmpp_omemo")

    from xlii.daemon import CommandDaemon
    from xlii.daemon_gate import DaemonConfig, RateLimiter

    monkeypatch.setenv("XLII_PAIRING_PATH", str(tmp_path / "xlii-pairing.json"))

    class _FakeDaemon(CommandDaemon):
        def __init__(self, xep):
            self.cfg = DaemonConfig(
                jid="daemon@home.example", password_env="PW", state_file=tmp_path / "state",
                verbs_dir=tmp_path / "verbs", audit_log=tmp_path / "audit", allowed_jids=[OWNER],
                max_per_minute=10, lockout_threshold=5, lockout_duration_s=300,
                fallback_enabled=False, fallback_workspace="",
            )
            self.rate_limiter = RateLimiter(10, 5, 300)
            self._xep = xep
            self.audits: list[tuple] = []
            self.plain: list[str] = []
            self.replies: list[str] = []
            self.dispatched: list[str] = []
            self.shutdown_requested = False
            self.config_path = None

        def __del__(self):  # the stand-in opened no stream for slixmpp to close
            pass

        def _send_chat_state(self, *_args, **_kwargs):
            pass

        def __getitem__(self, key):
            if key == "xep_0384":
                return self._xep
            raise KeyError(key)

        def _audit(self, sender, body, status):
            self.audits.append((sender, body, status))

        def _send_plain(self, to, body):
            self.plain.append(body)

        async def _encrypted_reply(self, to, body):
            self.replies.append(body)

        async def _dispatch(self, sender, body, *args, **kwargs):
            self.dispatched.append(body)

        def _node_addresses(self):
            return set()

        def _deal_door_open(self, sender):
            return False

        def _pair_invited(self, sender):
            return False

    # Unencrypted with outer WebXDC mark
    xep_plain = _TrustedXep(encrypted=False, body="/status")
    d1 = _FakeDaemon(xep_plain)
    asyncio.run(d1._on_message(_Stanza(OWNER + "/phone", body="/status", webxdc_outer=True)))
    assert d1.dispatched == [] and d1.plain == [] and d1.replies == []
    assert any("webxdc" in s for _, _, s in d1.audits)

    # Encrypted with outer WebXDC mark (dropped before decrypt)
    xep_enc_outer = _TrustedXep(encrypted=True, body="/status")
    d2 = _FakeDaemon(xep_enc_outer)
    asyncio.run(d2._on_message(_Stanza(OWNER + "/phone", webxdc_outer=True)))
    assert d2.dispatched == [] and xep_enc_outer.decrypt_calls == 0
    assert any("webxdc" in s for _, _, s in d2.audits)

    # Encrypted with inner WebXDC mark (dropped after decrypt, before owner ask)
    xep_enc_inner = _TrustedXep(encrypted=True, body="/status", webxdc_inner=True)
    d3 = _FakeDaemon(xep_enc_inner)
    d3._maybe_blind_trust = lambda *_a, **_kw: asyncio.sleep(0, result=True)
    asyncio.run(d3._on_message(_Stanza(OWNER + "/phone")))
    assert d3.dispatched == [] and xep_enc_inner.decrypt_calls == 1
    assert any("webxdc" in s for _, _, s in d3.audits)

    # Control: the same encrypted message without the mark is the owner's ask, so each drop above is the mark's doing
    xep_unmarked = _TrustedXep(encrypted=True, body="/status")
    d4 = _FakeDaemon(xep_unmarked)
    asyncio.run(d4._on_message(_Stanza(OWNER + "/phone")))
    assert d4.dispatched == ["/status"] and not any("webxdc" in s for _, _, s in d4.audits)

