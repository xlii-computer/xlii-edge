"""`/help` and `/status` are the daemon's own answers, as slashes — what the
faux-phone page hints and a phone types (proposals/faux-phone.md F1)."""

from __future__ import annotations

from xlii.daemon_commands import help_text, status_text
from xlii.daemon_gate import CHAT_COMMANDS, classify_dispatch


def _slash(body, tmp_path, **kw):
    kw.setdefault("fallback_enabled", True)
    return classify_dispatch(body, verbs_dir=tmp_path, grammar="slash", **kw)


class _Probe:
    def __init__(self, dark=False, sitting=False):
        self._dark, self._sitting = dark, sitting

    def dark(self):
        return self._dark

    def sitting_open(self):
        return self._sitting


def test_slash_help_is_the_daemons_own_answer_for_anyone_at_the_gate(tmp_path):
    """source: live 2026-11-15 faux-phone page on box #1 — `/help` came back "unknown command" while the page says "ask, or /help" """
    for body in ("/help", "/HELP", "/help me"):
        d = _slash(body, tmp_path, is_admin=False)
        assert d.kind == "command" and d.command == "help" and d.reply is None
    assert "/help" in CHAT_COMMANDS and "/status" in CHAT_COMMANDS
    assert CHAT_COMMANDS in help_text() and "Buttons: status, help." in help_text()


def test_slash_status_is_the_owners_and_reads_the_live_probe(tmp_path):
    """source: invariant the house meter and an open sitting are the owner's to read; a guest's /status is "not permitted" """
    d = _slash("/status", tmp_path, is_admin=True)
    assert d.kind == "command" and d.command == "status"
    guest = _slash("/status", tmp_path, is_admin=False)
    assert guest.kind == "unknown" and guest.reply == "[daemon] not permitted."
    assert status_text(_Probe()) == "[daemon] up · house LIVE · sitting closed"
    assert status_text(_Probe(dark=True, sitting=True)) == "[daemon] up · house DARK · sitting open"


def test_a_slashed_typo_still_lists_help_and_never_reaches_the_agent(tmp_path):
    """source: shape"""
    d = _slash("/halp", tmp_path, is_admin=True)
    assert d.kind == "unknown" and "unknown command '/halp'" in d.reply and "/help" in d.reply


def test_a_boxs_own_status_verb_still_wins_over_the_built_in(tmp_path):
    """source: spec proposals/security-audit-2026-11.md S6 — the verbs dir is the owner's extension point; a status.sh there is the /status, admin tier"""
    import os

    verb = tmp_path / "status.sh"
    verb.write_text("#!/bin/sh\necho mine\n")
    os.chmod(verb, 0o755)
    d = _slash("/status now", tmp_path, is_admin=True)
    assert d.kind == "verb" and d.verb_args == ["now"]
    assert _slash("/status", tmp_path, is_admin=False).reply == "[daemon] not permitted."
    assert _slash("/help", tmp_path, is_admin=False).kind == "command"     # no help.sh: the built-in
