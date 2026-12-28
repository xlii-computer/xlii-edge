"""Daemon `_dispatch` × elevation — the real wiring (needs the [daemon] extra).

Drives the live `_dispatch`: /admin <code> elevates, destructive verbs (kill/webcode)
require it when the gate is armed, and 3 bad codes lock the daemon. Time is
pinned by monkeypatching the daemon module's clock so the TOTP is deterministic.

CI and the gate skip this file (no slixmpp there): the /admin decisions it
drives — the status that does not refresh the window, lock, not armed, the
desk words, the retired /xsu — are pinned on the pure layer in
test_daemon_elevation.py. This file is the wiring check.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

pytest.importorskip("slixmpp")

from xlii import daemon as daemon_mod
from xlii import totp
from xlii.daemon import CommandDaemon
from xlii.daemon_gate import DaemonConfig, ElevationGate

_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
_NOW = 50_000.0


def _code(now: float = _NOW) -> str:
    return totp._hotp(totp._decode_secret(_SECRET), int(now // 30), 6)


class _ElevDaemon(CommandDaemon):
    def __init__(self, *, secret: str, admin_jids: list[str] | None = None) -> None:
        self.cfg = DaemonConfig(
            jid="daemon@example.test", password_env="PW",
            state_file=Path("/tmp/s"), verbs_dir=Path("/tmp/verbs"),
            audit_log=Path("/tmp/a"), allowed_jids=["me@x", "chat@x"],
            max_per_minute=10, lockout_threshold=5, lockout_duration_s=300,
            fallback_enabled=True, fallback_workspace="", grammar="slash",
            admin_jids=admin_jids or [],
        )
        self.elevation = ElevationGate(secret)
        self.shutdown_requested = False
        self.audit: list = []
        self.webcode_runs = 0
        self.agent_runs = 0

    def __del__(self):
        pass

    def _audit(self, s, b, st):
        self.audit.append((s, b, st))

    def _run_webcode(self, sender, decision):
        self.webcode_runs += 1
        return "[webcode minted]"

    async def _run_agent(self, prompt, ws, sess, attachments=None, outbox="",
                         force_lab=False, guest=False):
        self.agent_runs += 1
        return "[agent reply]"

    async def _run_verb(self, path, args):
        return "[verb]"


@pytest.fixture(autouse=True)
def _pin_clock(monkeypatch, tmp_path):
    monkeypatch.setattr(daemon_mod.time, "time", lambda: _NOW)
    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))


def _dispatch(d, body, sender="me@x"):
    return asyncio.run(d._dispatch(sender, body))


# --------------------------------------------------------------------------- #
#  Gate ARMED (TOTP configured)
# --------------------------------------------------------------------------- #

def test_admin_good_code_then_kill_shuts_down():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, f"/admin {_code()}") == "[daemon] elevated."
    assert _dispatch(d, "/kill") == "[daemon] shutting down."
    assert d.shutdown_requested is True


def test_kill_without_elevation_is_refused():
    """source: invariant kill without elevation is refused"""
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, "/kill") == "[daemon] elevation required"
    assert d.shutdown_requested is False


def test_webcode_requires_elevation_the_mfa_unlocks_the_magic_link():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, "/webcode") == "[daemon] elevation required"
    assert d.webcode_runs == 0
    _dispatch(d, f"/admin {_code()}")
    assert _dispatch(d, "/webcode") == "[webcode minted]"
    assert d.webcode_runs == 1


def test_elevation_is_spent_on_one_destructive_act():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET)
    _dispatch(d, f"/admin {_code()}")
    assert _dispatch(d, "/webcode") == "[webcode minted]"      # consumes it
    assert _dispatch(d, "/webcode") == "[daemon] elevation required"  # gone


def test_three_bad_codes_lock_the_whole_daemon():
    """source: shape"""
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, "/admin 000000") == "[daemon] denied."
    assert _dispatch(d, "/admin 000000") == "[daemon] denied — one more attempt."
    assert _dispatch(d, "/admin 000000") == "[daemon] locked — restart required"
    # Locked → EVERYTHING is refused, even chat, until an SSH/console restart.
    assert _dispatch(d, "hello") == "[daemon] locked — restart required"
    assert _dispatch(d, f"/admin {_code()}") == "[daemon] locked — restart required"
    assert d.agent_runs == 0


def test_non_admin_admin_attempts_do_not_lock_the_daemon():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET, admin_jids=["me@x"])
    for _ in range(3):
        assert _dispatch(d, "/admin 000000", sender="chat@x") == "[daemon] not permitted."
    assert d.elevation.is_locked() is False
    assert _dispatch(d, "hello", sender="me@x") == "[agent reply]"


def test_chat_still_flows_while_armed_but_unelevated():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, "hello Nova") == "[agent reply]"
    assert d.agent_runs == 1


# --------------------------------------------------------------------------- #
#  Gate UNARMED (no TOTP) — destructive verbs refused; /admin says not armed
# --------------------------------------------------------------------------- #

def test_unconfigured_remote_control_is_refused_with_the_arming_hint():
    """source: spec proposals/security-audit-2026-11.md S6 (/remote-control refuses when TOTP is not armed)"""
    d = _ElevDaemon(secret="")
    reply = _dispatch(d, "/remote-control")
    assert "not armed" in reply and "`xlii daemon totp`" in reply
    from xlii.occupancy_store import load_live
    assert not load_live(now=_NOW).remote_lab.open


def test_unconfigured_kill_and_webcode_are_refused_with_the_arming_hint():
    """source: spec proposals/security-audit-2026-11.md S6 (/kill and /webcode refuse when TOTP is not armed)"""
    d = _ElevDaemon(secret="")
    assert "`xlii daemon totp`" in _dispatch(d, "/kill")
    assert d.shutdown_requested is False
    assert "`xlii daemon totp`" in _dispatch(d, "/webcode")
    assert d.webcode_runs == 0


def test_remote_control_requires_elevation_when_sitting_closed():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, "/remote-control") == "[daemon] elevation required"
    _dispatch(d, f"/admin {_code()}")
    reply = _dispatch(d, "/remote-control")
    assert "sitting open" in reply.lower()
    from xlii.occupancy_store import load_live
    occ = load_live(now=_NOW)
    assert occ.remote_lab.open and not occ.remote_lab.locked
    assert occ.remote_lab.source == "phone"


def test_phone_remote_control_consumes_elevation():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    d = _ElevDaemon(secret=_SECRET)
    _dispatch(d, f"/admin {_code()}")
    assert "sitting open" in _dispatch(d, "/remote-control").lower()
    assert _dispatch(d, "/webcode") == "[daemon] elevation required"


def test_face_sitting_skips_admin_for_daemon_remote_control():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    from xlii.occupancy_store import load_live, mutate

    mutate(lambda o: o.open_remote_lab(now=_NOW, source="face"), now=_NOW)
    d = _ElevDaemon(secret=_SECRET)
    reply = _dispatch(d, "/remote-control")
    assert "sitting open" in reply.lower()
    assert d.elevation.is_elevated("me@x", now=_NOW) is False
    occ = load_live(now=_NOW)
    assert occ.remote_lab.source == "face"


def test_remote_control_drop_does_not_need_elevation():
    """source: spec proposals/fabric.md (elevation wired into dispatch)"""
    from xlii.occupancy_store import load_live, mutate

    mutate(lambda o: o.open_remote_lab(now=_NOW, source="phone"), now=_NOW)
    d = _ElevDaemon(secret=_SECRET)
    reply = _dispatch(d, "/remote-control drop")
    assert "sitting closed" in reply.lower()
    assert not load_live(now=_NOW).remote_lab.open


def test_unconfigured_admin_says_not_armed_and_never_locks():
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    d = _ElevDaemon(secret="")
    for body in ("/admin 000000", "/admin", "/admin lock", "/admin unlock x"):
        assert _dispatch(d, body) == (
            "[daemon] admin is not armed — run `xlii daemon totp` on the box")
    # Spamming it never locks a disabled gate.
    for _ in range(5):
        _dispatch(d, "/admin 000000")
    assert d.elevation.is_locked() is False
    assert _dispatch(d, "hello") == "[agent reply]"


def test_unconfigured_admin_from_a_guest_is_only_not_permitted():
    """source: invariant a guest JID learns nothing about the elevation gate, armed or not"""
    for secret in ("", _SECRET):
        d = _ElevDaemon(secret=secret, admin_jids=["me@x"])
        assert _dispatch(d, "/admin", sender="chat@x") == "[daemon] not permitted."
        assert _dispatch(d, "/admin 000000", sender="chat@x") == "[daemon] not permitted."


# --------------------------------------------------------------------------- #
#  /admin status · /admin lock · the retired /xsu
# --------------------------------------------------------------------------- #

def test_bare_admin_reports_locked_then_elevated_with_time_left(monkeypatch):
    """source: owner 2026-10-28 "xsu was just xlii su.. but admin is a better verb" """
    d = _ElevDaemon(secret=_SECRET)
    assert _dispatch(d, "/admin") == "[daemon] admin locked"
    assert _dispatch(d, f"/admin {_code()}") == "[daemon] elevated."
    assert _dispatch(d, "/admin") == "[daemon] admin elevated · 5:00 left"
    monkeypatch.setattr(daemon_mod.time, "time", lambda: _NOW + 48)
    assert _dispatch(d, "/admin status") == "[daemon] admin elevated · 4:12 left"


def test_admin_status_does_not_refresh_the_idle_window(monkeypatch):
    """source: invariant asking how long the elevation has left is not activity, so it never extends it"""
    d = _ElevDaemon(secret=_SECRET)
    _dispatch(d, f"/admin {_code()}")
    monkeypatch.setattr(daemon_mod.time, "time", lambda: _NOW + 200)
    assert _dispatch(d, "/admin") == "[daemon] admin elevated · 1:40 left"
    monkeypatch.setattr(daemon_mod.time, "time", lambda: _NOW + 301)
    assert _dispatch(d, "/admin") == "[daemon] admin locked"
    assert _dispatch(d, "/kill") == "[daemon] elevation required"


def test_other_inbound_still_refreshes_the_idle_window(monkeypatch):
    """source: spec proposals/fabric.md (elevation wired into dispatch; inbound from you refreshes)"""
    d = _ElevDaemon(secret=_SECRET)
    _dispatch(d, f"/admin {_code()}")
    monkeypatch.setattr(daemon_mod.time, "time", lambda: _NOW + 200)
    assert _dispatch(d, "hello") == "[agent reply]"
    assert _dispatch(d, "/admin") == "[daemon] admin elevated · 5:00 left"


def test_admin_lock_spends_the_elevation_now():
    """source: owner 2026-10-28 "xsu was just xlii su.. but admin is a better verb" """
    d = _ElevDaemon(secret=_SECRET)
    _dispatch(d, f"/admin {_code()}")
    assert _dispatch(d, "/admin lock") == "[daemon] admin locked"
    assert _dispatch(d, "/admin") == "[daemon] admin locked"
    assert _dispatch(d, "/webcode") == "[daemon] elevation required"
    assert d.webcode_runs == 0
    # Locking when not elevated is a no-op with the same answer.
    assert _dispatch(d, "/admin lock") == "[daemon] admin locked"
    assert d.elevation.is_locked() is False


def test_admin_desk_words_on_the_phone_never_count_toward_the_lockout():
    """source: invariant the desk's /admin unlock and set-key typed on the phone never count as a TOTP attempt"""
    from xlii.daemon_gate import ADMIN_USAGE

    d = _ElevDaemon(secret=_SECRET)
    for body in ("/admin unlock hunter2", "/admin set-key hunter2", "/admin unlock") * 2:
        assert _dispatch(d, body) == ADMIN_USAGE
    assert d.elevation.is_locked() is False
    assert _dispatch(d, "/admin 000000") == "[daemon] denied."   # the ladder starts fresh


def test_a_desk_secret_typed_on_the_phone_never_lands_in_the_audit(tmp_path):
    """source: invariant the master admin secret, a set-key secret and a TOTP code sent from the phone never land in the daemon's audit log
    The dispatch hands _audit the redacted line (the tape's rule); the log's
    own writer redacts every caller's body too, on whichever line it sits."""
    import json

    d = _ElevDaemon(secret=_SECRET)
    code = _code()
    for body in ("/admin unlock hunter2", "/Admin set-key hunter2", f"/admin {code}"):
        _dispatch(d, body)
    bodies = [b for _, b, _ in d.audit]
    assert bodies == ["/admin unlock [redacted]", "/Admin set-key [redacted]", "/admin [redacted]"]
    assert d.elevation.is_elevated("me@x", now=_NOW) is True        # the code still elevated

    d.cfg.audit_log = tmp_path / "audit.log"                       # the real writer
    CommandDaemon._audit(d, "me@x", "morning\n/admin unlock hunter2", "received")
    CommandDaemon._audit(d, "me@x", f"/admin {code}", "dispatch error: boom")
    CommandDaemon._audit(d, "me@x", "/admin status", "admin: status")
    text = (tmp_path / "audit.log").read_text()
    assert "hunter2" not in text and code not in text
    rows = [json.loads(line)["body"] for line in text.splitlines()]
    assert rows == ["morning\n/admin unlock [redacted]", "/admin [redacted]", "/admin status"]


def test_xsu_is_an_unknown_command_and_never_elevates():
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    d = _ElevDaemon(secret=_SECRET)
    for body in (f"/xsu {_code()}", f"/xsudo {_code()}", "/xsu 000000", "/xsu 000000", "/xsu 000000"):
        assert "unknown command '/xsu" in _dispatch(d, body)
    assert d.elevation.is_elevated("me@x", now=_NOW) is False
    assert d.elevation.is_locked() is False
    assert _dispatch(d, "/kill") == "[daemon] elevation required"
