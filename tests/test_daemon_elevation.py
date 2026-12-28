"""Fabric elevation gate — the phone's /admin, TOTP, 3-strike lockout (offline).

Pins the state machine (elevate → window → consume) and the failure ladder
(invalid → grace → locked) without a live daemon or a real clock.
"""

from __future__ import annotations

from xlii import totp
from xlii.daemon_gate import (
    ADMIN_NOT_ARMED,
    ADMIN_USAGE,
    ElevationGate,
    audit_body,
    classify_dispatch,
    elevate_reply,
    elevation_refreshes,
    format_idle_left,
)

_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


def _code(now: float) -> str:
    return totp._hotp(totp._decode_secret(_SECRET), int(now // 30), 6)


def _slash(body, tmp_path, **kw):
    kw.setdefault("fallback_enabled", True)
    return classify_dispatch(body, verbs_dir=tmp_path, grammar="slash", **kw)


# --------------------------------------------------------------------------- #
#  classify — /admin is recognized, carries the code, stays out of the hint
# --------------------------------------------------------------------------- #

def test_admin_code_classifies_as_elevate_with_the_code(tmp_path):
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    d = _slash("/admin 287082", tmp_path)
    assert d.kind == "elevate" and d.elevate_action == "code"
    assert d.elevate_code == "287082" and d.audit == "elevation attempt"
    assert _slash("/ADMIN 123456", tmp_path).elevate_code == "123456"


def test_admin_bare_and_status_and_lock_classify_without_a_code(tmp_path):
    """source: owner 2026-10-28 "xsu was just xlii su.. but admin is a better verb" """
    for body in ("/admin", "/admin status", "/admin  STATUS "):
        d = _slash(body, tmp_path)
        assert (d.kind, d.elevate_action, d.elevate_code) == ("elevate", "status", None)
    d = _slash("/admin lock", tmp_path)
    assert (d.kind, d.elevate_action, d.elevate_code) == ("elevate", "lock", None)


def test_admin_desk_words_get_the_usage_line_and_spend_no_attempt(tmp_path):
    """source: invariant the desk's /admin unlock and set-key typed on the phone never count as a TOTP attempt and never land in the audit status"""
    for body in ("/admin unlock hunter2", "/admin set-key hunter2", "/admin unlock",
                 "/admin 287 082", "/admin 28708O"):
        d = _slash(body, tmp_path)
        assert d.kind == "elevate" and d.elevate_action is None, body
        assert d.reply == ADMIN_USAGE and d.elevate_code is None
        assert "hunter2" not in d.audit


def test_admin_is_admin_only_so_chat_users_cannot_lock_daemon(tmp_path):
    """source: invariant the phone's /admin is admin only so chat users cannot lock daemon"""
    for body in ("/admin 287082", "/admin", "/admin lock"):
        d = _slash(body, tmp_path, is_admin=False)
        assert d.kind == "unknown"
        assert d.audit == "denied elevation: non-admin sender"
        assert d.reply == "[daemon] not permitted."


def test_xsu_is_now_an_unknown_command(tmp_path):
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    for body in ("/xsu 287082", "/xsudo 287082", "/xsu"):
        d = _slash(body, tmp_path)
        assert d.kind == "unknown" and d.elevate_code is None
        assert "unknown command" in d.reply


def test_admin_is_not_named_in_the_unknown_command_hint(tmp_path):
    """source: shape"""
    hint = _slash("/frobnicate", tmp_path).reply
    assert "/admin" not in hint            # a guest learns nothing new from the hint
    assert "/webcode" in hint and "/kill" in hint
    assert "/remote-control" in hint


def test_bare_grammar_never_elevates(tmp_path):
    """source: invariant the elevation verb is slash grammar only, as before"""
    d = classify_dispatch("admin 287082", verbs_dir=tmp_path, fallback_enabled=True)
    assert d.kind == "agent"


# --------------------------------------------------------------------------- #
#  ElevationGate — elevate window, consume, and the failure ladder
# --------------------------------------------------------------------------- #

def test_unconfigured_gate_is_disabled():
    """source: spec proposals/fabric.md (elevation: TOTP, lockout; the phone's /admin)"""
    gate = ElevationGate("")
    assert gate.configured is False
    assert gate.is_elevated("me@x", now=0) is False


def test_valid_code_elevates_for_one_window_then_expires():
    """source: spec proposals/fabric.md (elevation: TOTP, lockout; the phone's /admin)"""
    gate = ElevationGate(_SECRET)
    now = 10_000.0
    assert gate.attempt("me@x", _code(now), now=now) == "elevated"
    assert gate.is_elevated("me@x", now=now)
    assert gate.is_elevated("me@x", now=now + 299)
    assert not gate.is_elevated("me@x", now=now + 301)  # 5 min idle lapsed
    assert not gate.is_elevated("other@x", now=now)     # per-sender


def test_remaining_counts_down_the_idle_window_and_reads_m_ss():
    """source: owner 2026-10-28 "xsu was just xlii su.. but admin is a better verb" """
    gate = ElevationGate(_SECRET)
    now = 10_000.0
    assert gate.remaining("me@x", now=now) == 0.0
    gate.attempt("me@x", _code(now), now=now)
    assert gate.remaining("me@x", now=now) == 300.0
    assert gate.remaining("me@x", now=now + 48) == 252.0
    assert gate.remaining("me@x", now=now + 301) == 0.0
    assert gate.remaining("other@x", now=now) == 0.0
    gate.consume_elevation("me@x")
    assert gate.remaining("me@x", now=now) == 0.0
    assert [format_idle_left(x) for x in (300, 252, 59.2, 0.4, 0)] == [
        "5:00", "4:12", "1:00", "0:01", "0:00"]


def test_touch_refreshes_idle_window():
    """source: shape"""
    gate = ElevationGate(_SECRET)
    now = 10_000.0
    gate.attempt("me@x", _code(now), now=now)
    assert not gate.touch("other@x", now=now + 10)
    assert gate.touch("me@x", now=now + 200)
    assert gate.is_elevated("me@x", now=now + 200 + 299)
    assert not gate.is_elevated("me@x", now=now + 200 + 301)
    assert not gate.touch("me@x", now=now + 200 + 301)


def test_consume_spends_the_elevation():
    """source: spec proposals/fabric.md (elevation: TOTP, lockout; the phone's /admin)"""
    gate = ElevationGate(_SECRET)
    now = 20_000.0
    gate.attempt("me@x", _code(now), now=now)
    assert gate.is_elevated("me@x", now=now)
    gate.consume_elevation("me@x")
    assert not gate.is_elevated("me@x", now=now)        # one code, one act


def test_failure_ladder_invalid_grace_then_lockout():
    """source: shape"""
    gate = ElevationGate(_SECRET)
    now = 30_000.0
    assert gate.attempt("me@x", "000000", now=now) == "invalid"
    assert gate.attempt("me@x", "000000", now=now + 1) == "grace"
    assert gate.attempt("me@x", "000000", now=now + 2) == "locked"
    assert gate.is_locked()
    # Locked → every further attempt (even a VALID code) is refused until restart.
    assert gate.attempt("me@x", _code(now + 3), now=now + 3) == "locked"


def test_fail_window_resets_after_a_minute():
    """source: shape"""
    gate = ElevationGate(_SECRET)
    assert gate.attempt("me@x", "000000", now=0) == "invalid"
    assert gate.attempt("me@x", "000000", now=10) == "grace"
    # The first two fall outside the rolling minute before a 3rd arrives…
    assert gate.attempt("me@x", "000000", now=75) == "invalid"   # not locked
    assert not gate.is_locked()


def test_success_clears_the_fail_counter():
    """source: spec proposals/fabric.md (elevation: TOTP, lockout; the phone's /admin)"""
    gate = ElevationGate(_SECRET)
    now = 40_000.0
    gate.attempt("me@x", "000000", now=now)              # 1 fail
    assert gate.attempt("me@x", _code(now), now=now) == "elevated"
    gate.consume_elevation("me@x")
    # Counter reset → two more fails don't lock (would need 3 fresh).
    assert gate.attempt("me@x", "000000", now=now + 1) == "invalid"
    assert gate.attempt("me@x", "000000", now=now + 2) == "grace"
    assert not gate.is_locked()


# --------------------------------------------------------------------------- #
#  The phone's /admin, end to end on the pure layer — CommandDaemon._dispatch
#  composes exactly these (classify → refresh the idle window → elevate_reply),
#  so CI pins them without slixmpp; test_daemon_elevation_dispatch.py is the
#  wiring check when the [daemon] extra is present.
# --------------------------------------------------------------------------- #

def _phone(gate, body, tmp_path, *, now, sender="me@x", is_admin=True):
    """One inbound through the pure pieces _dispatch calls, in its order."""
    if gate.is_locked():
        return "[daemon] locked — restart required"
    d = _slash(body, tmp_path, is_admin=is_admin)
    if gate.configured and elevation_refreshes(d):
        gate.touch(sender, now=now)
    if d.kind == "elevate":
        return elevate_reply(gate, sender, d, now=now)
    return d.reply or d.kind


def test_only_the_bare_admin_status_skips_the_idle_refresh(tmp_path):
    """source: invariant asking how long the elevation has left is not activity, so it never extends it"""
    refreshes = {body: elevation_refreshes(_slash(body, tmp_path))
                 for body in ("/admin", "/admin status", "/admin lock", "/admin 287082",
                              "/admin unlock x", "/kill", "/webcode", "hello", "/xsu 1")}
    assert refreshes == {
        "/admin": False, "/admin status": False, "/admin lock": True,
        "/admin 287082": True, "/admin unlock x": True, "/kill": True,
        "/webcode": True, "hello": True, "/xsu 1": True,
    }


def test_admin_status_does_not_extend_the_window_but_other_inbound_does(tmp_path):
    """source: invariant asking how long the elevation has left is not activity, so it never extends it"""
    gate = ElevationGate(_SECRET)
    now = 50_000.0
    assert _phone(gate, "/admin", tmp_path, now=now) == "[daemon] admin locked"
    assert _phone(gate, f"/admin {_code(now)}", tmp_path, now=now) == "[daemon] elevated."
    assert _phone(gate, "/admin", tmp_path, now=now) == "[daemon] admin elevated · 5:00 left"
    assert _phone(gate, "/admin status", tmp_path, now=now + 48) == (
        "[daemon] admin elevated · 4:12 left")
    assert _phone(gate, "/admin", tmp_path, now=now + 200) == "[daemon] admin elevated · 1:40 left"
    assert _phone(gate, "/admin", tmp_path, now=now + 301) == "[daemon] admin locked"
    assert gate.is_elevated("me@x", now=now + 301) is False

    gate = ElevationGate(_SECRET)
    _phone(gate, f"/admin {_code(now)}", tmp_path, now=now)
    _phone(gate, "hello", tmp_path, now=now + 200)                 # activity refreshes
    assert _phone(gate, "/admin", tmp_path, now=now + 200) == "[daemon] admin elevated · 5:00 left"


def test_admin_lock_spends_the_elevation_and_never_counts_as_a_failure(tmp_path):
    """source: owner 2026-10-28 "xsu was just xlii su.. but admin is a better verb" """
    gate = ElevationGate(_SECRET)
    now = 60_000.0
    _phone(gate, f"/admin {_code(now)}", tmp_path, now=now)
    assert _phone(gate, "/admin lock", tmp_path, now=now) == "[daemon] admin locked"
    assert gate.is_elevated("me@x", now=now) is False
    assert _phone(gate, "/admin", tmp_path, now=now) == "[daemon] admin locked"
    for _ in range(3):                       # locking when not elevated: same answer, no strike
        assert _phone(gate, "/admin lock", tmp_path, now=now) == "[daemon] admin locked"
    assert gate.is_locked() is False


def test_unarmed_admin_says_so_for_every_shape_and_never_locks(tmp_path):
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    gate = ElevationGate("")
    for body in ("/admin 000000", "/admin", "/admin status", "/admin lock",
                 "/admin unlock x") * 2:
        assert _phone(gate, body, tmp_path, now=0.0) == ADMIN_NOT_ARMED
    assert ADMIN_NOT_ARMED == "[daemon] admin is not armed — run `xlii daemon totp` on the box"
    assert gate.is_locked() is False and gate.is_elevated("me@x", now=0.0) is False


def test_admin_desk_words_on_the_phone_spend_no_attempt(tmp_path):
    """source: invariant the desk's /admin unlock and set-key typed on the phone never count as a TOTP attempt"""
    gate = ElevationGate(_SECRET)
    now = 70_000.0
    for body in ("/admin unlock hunter2", "/admin set-key hunter2", "/admin unlock",
                 "/admin 287 082") * 2:
        assert _phone(gate, body, tmp_path, now=now) == ADMIN_USAGE
    assert gate.is_locked() is False
    # The ladder starts fresh: the first real bad code is the first strike.
    assert _phone(gate, "/admin 000000", tmp_path, now=now) == "[daemon] denied."
    assert _phone(gate, "/admin 000000", tmp_path, now=now) == "[daemon] denied — one more attempt."
    assert _phone(gate, "/admin 000000", tmp_path, now=now) == "[daemon] locked — restart required"
    assert _phone(gate, "hello", tmp_path, now=now) == "[daemon] locked — restart required"


def test_guest_admin_is_not_permitted_and_spends_nothing_armed_or_not(tmp_path):
    """source: invariant a guest JID learns nothing about the elevation gate, armed or not"""
    for secret in ("", _SECRET):
        gate = ElevationGate(secret)
        for body in ("/admin", "/admin 000000", "/admin 000000", "/admin 000000", "/admin lock"):
            assert _phone(gate, body, tmp_path, now=0.0, sender="chat@x",
                          is_admin=False) == "[daemon] not permitted."
        assert gate.is_locked() is False


def test_xsu_never_elevates_even_with_a_valid_code(tmp_path):
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    gate = ElevationGate(_SECRET)
    now = 80_000.0
    for body in (f"/xsu {_code(now)}", f"/xsudo {_code(now)}", "/xsu 000000",
                 "/xsu 000000", "/xsu 000000"):
        assert "unknown command '/xsu" in _phone(gate, body, tmp_path, now=now)
    assert gate.is_elevated("me@x", now=now) is False
    assert gate.is_locked() is False


# --------------------------------------------------------------------------- #
#  the audit — a secret line keeps its verb and loses its tail
# --------------------------------------------------------------------------- #

def test_the_audit_body_never_keeps_an_admin_secret_or_code():
    """source: invariant the master admin secret, a set-key secret and a TOTP code sent from the phone never land in the daemon's audit log"""
    body = "morning\n/admin unlock hunter2\n/ admin set-key s3cret-key\n/admin 287082\n/ admin 287082"
    kept = audit_body(body)
    for secret in ("hunter2", "s3cret-key", "287082"):
        assert secret not in kept
    assert kept.split("\n")[0] == "morning"
    assert "/admin unlock [redacted]" in kept and "/admin set-key [redacted]" in kept


def test_the_audit_body_leaves_other_lines_as_sent():
    """source: shape lines that hold no secret reach the audit unchanged, a spaced slash included"""
    assert audit_body("/ status") == "/ status"
    assert audit_body("/admin lock") == "/admin lock"
    assert audit_body("/admin") == "/admin"
    assert audit_body(None) == ""


def test_daemon_totp_prints_a_scannable_qr_of_the_uri_and_writes_no_file(tmp_path, monkeypatch, capsys):
    """source: owner 2026-11-01 "itd be nice if it gave me something other than the 32 digits. like a gave a scannable qr code or something" """
    import argparse

    from xlii import pairing_gate
    from xlii.cmds.daemon import cmd_daemon_totp

    seen: list[str] = []
    monkeypatch.setattr(pairing_gate, "qr_ansi", lambda payload: seen.append(payload) or "[QR]")
    monkeypatch.chdir(tmp_path)
    assert cmd_daemon_totp(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert seen and seen[0].startswith("otpauth://totp/")
    assert out.index("[QR]") < out.index("TOTP secret") and seen[0] in out
    assert list(tmp_path.iterdir()) == []


def test_daemon_totp_without_the_qr_encoder_still_prints_secret_and_uri(monkeypatch, capsys):
    """source: invariant the totp ceremony works without the optional qrcode encoder"""
    import argparse

    from xlii import pairing_gate
    from xlii.cmds.daemon import cmd_daemon_totp

    monkeypatch.setattr(pairing_gate, "qr_ansi", lambda payload: "")
    assert cmd_daemon_totp(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "Scan with" not in out and "TOTP secret" in out and "otpauth://totp/" in out
