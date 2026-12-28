"""Daemon elevation holes closed (proposals/security-audit-2026-11.md S6).

Pure and in memory: the gate, the classifier and the TOTP counter, with a
fixed clock. No daemon start, no sockets, no XMPP. The one wiring check
(`/approve` through ``CommandDaemon._run_approval``) builds the class without
its ``__init__`` and skips where slixmpp is absent, as CI's runner is.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import fabric_approvals as fa
from xlii import totp
from xlii.daemon_gate import (
    ELEVATION_REQUIRED,
    DaemonConfig,
    ElevationGate,
    approval_needs_elevation,
    classify_dispatch,
    daemon_owner_jid,
    elevation_refusal,
    is_admin_jid,
)

_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
_NOW = 50_000.0
_DESTRUCTIVE_ASK = (
    "approve irreversible command?\n  rm -rf ~/old-builds\n"
    "  (rm -rf outside the project root)\napprove? [y/N] "
)
_PLAIN_ASK = "run `git push origin main`? [y/N]"


def _code(now: float = _NOW) -> str:
    return totp._hotp(totp._decode_secret(_SECRET), int(now // 30), 6)


def _cfg(*, allowed: list[str], owners: list[str] | None = None,
         verbs_dir: Path = Path("/nonexistent")) -> DaemonConfig:
    return DaemonConfig(
        jid="daemon@example.test", password_env="PW",
        state_file=Path("/nonexistent/s"), verbs_dir=verbs_dir,
        audit_log=Path("/nonexistent/a"), allowed_jids=allowed,
        max_per_minute=10, lockout_threshold=5, lockout_duration_s=300,
        fallback_enabled=True, fallback_workspace="", grammar="slash",
        admin_jids=owners or [],
    )


# --------------------------------------------------------------------------- #
#  1. Unarmed TOTP is a refusal, not a pass
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("verb", ["kill", "webcode", "remote-control", "approve"])
def test_unarmed_gate_refuses_an_elevation_verb_with_the_arming_hint(verb):
    """source: spec proposals/security-audit-2026-11.md S6 — /kill, /remote-control and /webcode refuse when TOTP is not armed"""
    gate = ElevationGate("")
    reply = elevation_refusal(gate, "me@x", verb, now=_NOW)
    assert reply is not None
    assert f"/{verb}" in reply
    assert "`xlii daemon totp`" in reply
    assert "not armed" in reply


def test_armed_gate_runs_once_per_elevation():
    """source: spec proposals/security-audit-2026-11.md S6 — armed: a live elevation runs the act and is spent"""
    gate = ElevationGate(_SECRET)
    assert elevation_refusal(gate, "me@x", "kill", now=_NOW) == ELEVATION_REQUIRED
    assert gate.attempt("me@x", _code(), now=_NOW) == "elevated"
    assert elevation_refusal(gate, "me@x", "kill", now=_NOW) is None
    assert elevation_refusal(gate, "me@x", "kill", now=_NOW) == ELEVATION_REQUIRED


# --------------------------------------------------------------------------- #
#  2. Custom .sh verbs are owner tier
# --------------------------------------------------------------------------- #

def _verbs_dir(tmp_path: Path) -> Path:
    vd = tmp_path / "verbs"
    vd.mkdir()
    script = vd / "lights.sh"
    script.write_text("#!/bin/sh\necho on\n")
    os.chmod(script, 0o700)
    return vd


@pytest.mark.parametrize("grammar,body", [("slash", "/lights on"), ("bare", "lights on")])
def test_a_sh_verb_from_a_guest_jid_is_refused(tmp_path, grammar, body):
    """source: spec proposals/security-audit-2026-11.md S6 — put .sh verbs on the admin tier"""
    cfg = _cfg(allowed=["me@x", "guest@x"], owners=["me@x"], verbs_dir=_verbs_dir(tmp_path))
    guest = classify_dispatch(body, verbs_dir=cfg.verbs_dir, fallback_enabled=True,
                              sender="guest@x", grammar=grammar,
                              is_admin=is_admin_jid(cfg, "guest@x"))
    assert guest.kind == "unknown" and guest.verb_path is None
    assert guest.reply == "[daemon] not permitted."
    owner = classify_dispatch(body, verbs_dir=cfg.verbs_dir, fallback_enabled=True,
                              sender="me@x", grammar=grammar,
                              is_admin=is_admin_jid(cfg, "me@x"))
    assert owner.kind == "verb" and owner.verb_path == cfg.verbs_dir / "lights.sh"


# --------------------------------------------------------------------------- #
#  3. A TOTP code is good once, for any sender
# --------------------------------------------------------------------------- #

def test_the_same_totp_code_twice_is_refused_even_from_another_sender():
    """source: spec proposals/security-audit-2026-11.md S6 — record the last used TOTP counter"""
    gate = ElevationGate(_SECRET)
    code = _code()
    assert gate.attempt("me@x", code, now=_NOW) == "elevated"
    gate.consume_elevation("me@x")
    assert gate.attempt("me@x", code, now=_NOW + 5) == "invalid"
    assert gate.is_elevated("me@x", now=_NOW + 5) is False
    assert gate.attempt("other@x", code, now=_NOW + 10) == "invalid"
    assert gate.is_elevated("other@x", now=_NOW + 10) is False


def test_an_older_code_still_inside_the_drift_window_is_refused():
    """source: spec proposals/security-audit-2026-11.md S6 — refuse any code at or below the last accepted counter"""
    gate = ElevationGate(_SECRET)
    assert gate.attempt("me@x", _code(_NOW + 30), now=_NOW) == "elevated"   # next step (drift)
    assert gate.attempt("me@x", _code(_NOW), now=_NOW) == "invalid"         # older step
    assert gate.attempt("me@x", _code(_NOW + 60), now=_NOW + 60) == "elevated"


def test_matched_counter_is_pure_and_verify_unchanged():
    """source: spec proposals/security-audit-2026-11.md S6 — totp.verify stays pure; the counter variant reports the step"""
    step = int(_NOW // 30)
    assert totp.matched_counter(_SECRET, _code(), _NOW) == step
    assert totp.matched_counter(_SECRET, _code(), _NOW) == step     # no state kept
    assert totp.verify(_SECRET, _code(), _NOW) is True
    assert totp.matched_counter(_SECRET, "000000x", _NOW) is None
    assert totp.matched_counter("", _code(), _NOW) is None


# --------------------------------------------------------------------------- #
#  4. /approve of a destructive pending ask needs elevation
# --------------------------------------------------------------------------- #

def test_a_destructive_pending_ask_needs_elevation_and_a_plain_one_does_not():
    """source: spec proposals/security-audit-2026-11.md S6 — /approve of a destructive ask requires elevation"""
    assert approval_needs_elevation(_DESTRUCTIVE_ASK) is True
    assert approval_needs_elevation("approve modifies-system command?\n  sudo apt install x") is True
    assert approval_needs_elevation("approve network command?\n  curl https://x") is False
    assert approval_needs_elevation(_PLAIN_ASK) is False
    assert approval_needs_elevation("") is False
    gate = ElevationGate(_SECRET)
    assert elevation_refusal(gate, "me@x", "approve", now=_NOW) == ELEVATION_REQUIRED


@pytest.fixture
def approval_daemon(monkeypatch, tmp_path):
    pytest.importorskip("slixmpp")
    from xlii import daemon as daemon_mod
    from xlii.daemon import CommandDaemon

    monkeypatch.setenv("XLII_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(daemon_mod.time, "time", lambda: _NOW)

    class _D(CommandDaemon):
        def __init__(self):
            self.audit, self.runs = [], []
            self.cfg = SimpleNamespace(max_agent_turns_per_day=0, admin_jids=["me@x"])
            self.elevation = ElevationGate(_SECRET)

        def __del__(self):
            pass

        def _audit(self, s, b, st):
            self.audit.append(st)

        def _turn_budget_allows(self, sender):
            return True

        async def _run_agent(self, prompt, ws, sess, attachments=None, outbox="",
                             force_lab=False, approval="", guest=False):
            self.runs.append(approval)
            return "ran"

        async def _deliver_outbox(self, to_jid, outbox):
            return 0

    return _D()


def test_approve_of_a_destructive_pending_ask_without_elevation_is_refused(approval_daemon):
    """source: spec proposals/security-audit-2026-11.md S6 — /approve re-running a destructive ask needs the TOTP elevation"""
    d = approval_daemon
    rec = fa.request(_DESTRUCTIVE_ASK, session="xmpp:me@x", now=_NOW)
    dec = SimpleNamespace(approval_action="approve", approval_id=rec.id)
    reply = asyncio.run(d._run_approval("me@x", dec))
    assert reply.startswith(ELEVATION_REQUIRED) and "nothing ran" in reply
    assert d.runs == []
    assert fa.pending(rec.id, now=_NOW) is not None           # still pending
    assert d.elevation.attempt("me@x", _code(), now=_NOW) == "elevated"
    assert asyncio.run(d._run_approval("me@x", dec)) == "ran"
    assert d.runs == [rec.id]
    assert d.elevation.is_elevated("me@x", now=_NOW) is False  # spent


def test_approve_of_a_plain_pending_ask_needs_no_elevation(approval_daemon):
    """source: spec proposals/security-audit-2026-11.md S6 — a non-destructive ask stays owner-only, no TOTP"""
    d = approval_daemon
    rec = fa.request(_PLAIN_ASK, now=_NOW)
    dec = SimpleNamespace(approval_action="approve", approval_id=rec.id)
    assert asyncio.run(d._run_approval("me@x", dec)) == "ran"


# --------------------------------------------------------------------------- #
#  5. Empty owner_jids: only the first allowlisted JID is the owner
# --------------------------------------------------------------------------- #

def test_empty_owner_jids_makes_only_the_first_allowlisted_jid_admin():
    """source: spec proposals/security-audit-2026-11.md S6 — when owner_jids is empty, the owner is the first allowlisted JID, as Face does"""
    cfg = _cfg(allowed=["Me@X", "grokbot@x"])
    assert daemon_owner_jid(cfg) == "me@x"
    assert is_admin_jid(cfg, "me@x/phone") is True
    assert is_admin_jid(cfg, "grokbot@x") is False
    assert is_admin_jid(cfg, "") is False


def test_the_daemon_own_jid_is_never_the_implied_owner():
    """source: spec proposals/security-audit-2026-11.md S6 — the implied owner is the first allowlisted JID that is not the daemon itself"""
    cfg = _cfg(allowed=["daemon@example.test", "me@x", "guest@x"])
    assert daemon_owner_jid(cfg) == "me@x"
    assert is_admin_jid(cfg, "daemon@example.test") is False
    assert is_admin_jid(cfg, "guest@x") is False


def test_explicit_owner_jids_still_win():
    """source: spec proposals/security-audit-2026-11.md S6 — an explicit owner list is unchanged"""
    cfg = _cfg(allowed=["me@x", "partner@x"], owners=["me@x", "partner@x"])
    assert is_admin_jid(cfg, "partner@x") is True
