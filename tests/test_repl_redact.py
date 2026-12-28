"""repl_redact — tape-safe slash display."""

from xlii.repl_redact import redact_repl_display


def test_admin_unlock_redacted():
    """source: invariant admin unlock redacted"""
    assert redact_repl_display("/admin unlock sekrit") == "/admin unlock [redacted]"


def test_admin_set_key_redacted():
    """source: invariant admin set key redacted"""
    assert redact_repl_display("/admin set-key new-pass") == "/admin set-key [redacted]"


def test_admin_code_redacted():
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    assert redact_repl_display("/admin 123456") == "/admin [redacted]"
    assert redact_repl_display("  /ADMIN 287 082 ") == "/ADMIN [redacted]"
    assert redact_repl_display("/admin 28708O") == "/admin [redacted]"


def test_admin_words_without_a_secret_unchanged():
    """source: invariant the desk's /admin status, lock and bare /admin stay on tape as typed"""
    for line in ("/admin", "/admin status", "/admin lock", "/admin unlock", "/admin clear-key"):
        assert redact_repl_display(line) == line


def test_plain_slash_unchanged():
    """source: invariant plain slash unchanged"""
    assert redact_repl_display("/panel daemonsetup") == "/panel daemonsetup"
