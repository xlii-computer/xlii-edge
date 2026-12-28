"""faux-phone F1 — the local door between the page and the daemon (proposals/faux-phone.md)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from types import SimpleNamespace

import pytest

from xlii import faux_phone_door as door
from xlii.daemon_gate import DaemonConfig, faux_phone_login, is_admin_jid

LOGIN = "owner@github"


def _write_cfg(tmp_path, extra=""):
    p = tmp_path / "daemon.toml"
    p.write_text(
        '[daemon]\njid = "daemon@desktop.tailnet"\n'
        '[whitelist]\nallowed_jids = ["me@phone.tailnet"]\n' + extra
    )
    return p


class _Limiter:
    def __init__(self, ok=True, reason=""):
        self.ok, self.reason, self.seen = ok, reason, []

    def check(self, sender):
        self.seen.append(sender)
        return self.ok, self.reason


class _Daemon:
    """The slice of CommandDaemon the door touches, without slixmpp."""

    def __init__(self, logins=(LOGIN,), reply="pong", ok=True, reason="", raise_=None):
        self.cfg = SimpleNamespace(faux_phone_logins=list(logins), node_name="node9")
        self.rate_limiter = _Limiter(ok, reason)
        self.audit, self.dispatched = [], []
        self._reply, self._raise = reply, raise_

    def _audit(self, sender, body, status):
        self.audit.append((sender, body, status))

    async def _dispatch(self, sender, body, attachments=None):
        self.dispatched.append((sender, body))
        if self._raise:
            raise self._raise
        return self._reply

    def faux_phone_who(self):
        return "Mojo · node9"


def test_sender_prefix_is_never_a_jid_and_reads_back():
    """source: invariant the page's sender cannot collide with a phone's bare JID"""
    s = door.sender_for(" Owner@GitHub ")
    assert s == "faux-phone:owner@github" and faux_phone_login(s) == "owner@github"
    assert faux_phone_login("me@phone.tailnet") == "" and faux_phone_login("") == ""
    assert "@" not in door.FAUX_PHONE_SENDER_PREFIX if hasattr(door, "FAUX_PHONE_SENDER_PREFIX") else True


def test_config_reads_faux_phone_logins_and_defaults_shut(tmp_path):
    """source: spec proposals/faux-phone.md F1 — [faux_phone] logins; empty keeps the door shut"""
    assert DaemonConfig.load(_write_cfg(tmp_path)).faux_phone_logins == []
    cfg = DaemonConfig.load(_write_cfg(tmp_path, '[faux_phone]\nlogins = [" Owner@github ", ""]\n'))
    assert cfg.faux_phone_logins == ["Owner@github"]


def test_listed_login_is_the_owner_and_others_are_nobody(tmp_path):
    """source: spec proposals/faux-phone.md F1 — a listed login is the owner for routing, an unlisted one is nobody"""
    cfg = DaemonConfig.load(_write_cfg(tmp_path, '[faux_phone]\nlogins = ["owner@github"]\n'))
    assert is_admin_jid(cfg, "faux-phone:Owner@GitHub") is True
    assert is_admin_jid(cfg, "faux-phone:someone@else") is False
    shut = DaemonConfig.load(_write_cfg(tmp_path))
    assert is_admin_jid(shut, "faux-phone:owner@github") is False
    assert is_admin_jid(cfg, "me@phone.tailnet") is True  # the phone's role is untouched


def test_parse_request_bounds_every_field():
    """source: invariant everything on the socket is bounded and a control character empties a name"""
    ok, why = door.parse_request(json.dumps({"caller": {"login": LOGIN, "node": "handset", "addr": "100.64.0.9"},
                                             "text": " hello "}))
    assert why == "" and ok == {"login": LOGIN, "node": "handset", "addr": "100.64.0.9", "text": "hello"}
    assert door.parse_request(b"nope")[1] == "not JSON"
    assert door.parse_request(b"[]")[1] == "not an object"
    assert door.parse_request(json.dumps({"text": "x"}))[1] == "no caller"
    assert door.parse_request(json.dumps({"caller": {"login": "a b"}, "text": "x"}))[1] == "no login"
    assert door.parse_request(json.dumps({"caller": {"login": "a\x00b"}, "text": "x"}))[1] == "no login"
    assert door.parse_request(json.dumps({"caller": {"login": LOGIN}, "text": "  "}))[1] == "nothing said"
    long = door.parse_request(json.dumps({"caller": {"login": LOGIN, "node": "n" * 500}, "text": "t" * 5000}))[0]
    assert len(long["text"]) == door.MAX_TEXT and len(long["node"]) == door.MAX_FIELD


def _run(coro):
    return asyncio.run(coro)


def test_handle_request_refuses_a_login_off_the_list_and_audits_it():
    """source: spec proposals/faux-phone.md F1 — the node's list is a second gate behind WhoIs"""
    d = _Daemon(logins=("someone@else",))
    out = _run(door.handle_request({"login": LOGIN, "node": "handset", "addr": "100.64.0.9", "text": "hi"}, daemon=d))
    assert out == {"error": door.NOT_ON_LIST}
    assert d.dispatched == []
    assert d.audit[0][0] == "faux-phone:owner@github" and "refused login" in d.audit[0][2]


def test_handle_request_runs_the_daemons_dispatch_as_the_faux_phone_sender():
    """source: spec proposals/faux-phone.md F1 gate — the same dispatch the phone gets, the device in the audit"""
    d = _Daemon()
    out = _run(door.handle_request({"login": LOGIN, "node": "handset", "addr": "100.64.0.9", "text": "/whoami"},
                                   daemon=d))
    assert out == {"reply": "pong", "who": "Mojo · node9"}
    assert d.dispatched == [("faux-phone:owner@github", "/whoami")]
    assert d.rate_limiter.seen == ["faux-phone:owner@github"]
    assert any("handset 100.64.0.9" in a[2] for a in d.audit)


def test_handle_request_honors_the_rate_limit_and_survives_a_dispatch_error():
    """source: invariant the page gets the line the phone would: a rate-limit reason, a dispatch error"""
    limited = _Daemon(ok=False, reason="slow down")
    out = _run(door.handle_request({"login": LOGIN, "text": "hi"}, daemon=limited))
    assert out == {"error": "[daemon] slow down"} and limited.dispatched == []
    broken = _Daemon(raise_=RuntimeError("boom"))
    out = _run(door.handle_request({"login": LOGIN, "text": "hi"}, daemon=broken))
    assert out["reply"].startswith("[daemon] error: RuntimeError") and out["who"] == "Mojo · node9"


def test_round_trip_over_the_socket(tmp_path):
    """source: spec proposals/faux-phone.md F1 — one JSON line in, one out, over a 0600 same-user socket"""
    if not hasattr(asyncio, "start_unix_server"):
        pytest.skip("no unix sockets here")
    sock = tmp_path / "faux-phone.sock"
    d = _Daemon(reply="hello from the node")

    async def _go():
        server = await door.serve_door(d, path=sock)
        try:
            assert stat.S_IMODE(os.stat(sock).st_mode) == 0o600
            out = await door.ask({"login": LOGIN, "node": "handset", "addr": "100.64.0.9"}, "hi there", path=sock)
            assert out == {"reply": "hello from the node", "who": "Mojo · node9"}
            assert d.dispatched == [("faux-phone:owner@github", "hi there")]
            bad = await door.ask({"login": "", "node": "", "addr": ""}, "hi", path=sock)
            assert bad["error"].startswith("faux-phone: bad request")
            # a raw bad line never takes the door down
            r, w = await asyncio.open_unix_connection(path=str(sock))
            w.write(b"not json\n")
            await w.drain()
            line = await r.readline()
            w.close()
            assert json.loads(line)["error"].startswith("faux-phone: bad request")
            again = await door.ask({"login": LOGIN}, "still there?", path=sock)
            assert again["reply"] == "hello from the node"
        finally:
            server.close()
            await server.wait_closed()
    _run(_go())


def test_ask_with_no_door_is_closed_not_an_exception(tmp_path):
    """source: invariant a missing socket is DOOR_CLOSED, never a traceback on the page"""
    out = _run(door.ask({"login": LOGIN}, "hi", path=tmp_path / "absent.sock"))
    assert out == {"error": door.DOOR_CLOSED}


def test_socket_path_is_the_daemons_own_directory(monkeypatch, tmp_path):
    """source: shape the socket lives beside the daemon's pidfile (XLII_STATE_DIR honored)"""
    monkeypatch.setenv("XLII_STATE_DIR", str(tmp_path))
    assert door.socket_path() == tmp_path / "faux-phone.sock"
