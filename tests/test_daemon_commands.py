"""The daemon's ad-hoc command core (xlii/daemon_commands.py) — who sees the
buttons, what they answer, and that none of them acts."""
from __future__ import annotations

import pytest

from xlii.daemon_commands import COMMANDS, CommandRefused, commands_for, run_command

OWNER = "me@home.example"
ALLOWED = [OWNER]


class _Probe:
    def __init__(self, dark: bool = False, sitting: bool = False):
        self._dark, self._sitting = dark, sitting

    def dark(self) -> bool:
        return self._dark

    def sitting_open(self) -> bool:
        return self._sitting


def test_a_stranger_sees_no_commands_and_is_refused_on_execute():
    """source: spec proposals/xlii-mojo.md §M2 brief rule 1 (offered only to whitelisted bare JIDs; execute re-checks)"""
    assert commands_for("stranger@elsewhere.example", ALLOWED) == []
    with pytest.raises(CommandRefused):
        run_command("status", "stranger@elsewhere.example", ALLOWED, probe=_Probe())


def test_the_owner_sees_status_and_help_from_any_resource():
    """source: spec proposals/xlii-mojo.md §M2 brief (first menu: status and help; a phone's full JID carries a resource)"""
    assert [c.node for c in commands_for(OWNER + "/phone", ALLOWED)] == ["status", "help"]
    assert [c.node for c in commands_for("ME@Home.Example", ALLOWED)] == ["status", "help"]


def test_no_command_acts_and_no_acting_verb_is_ever_offered():
    """source: spec proposals/xlii-mojo.md §M2 brief rule 2 (kill, webcode, remote-control, approvals, verbs, /admin stay chat-only until M4)"""
    assert all(not c.acts for c in COMMANDS)
    acting = {"kill", "webcode", "remote-control", "admin", "approve", "deny", "verbs", "agent"}
    assert not {c.node for c in COMMANDS} & acting


def test_an_unknown_node_is_refused_even_for_the_owner():
    """source: spec proposals/xlii-mojo.md §M2 brief gate (an unknown node is refused)"""
    with pytest.raises(CommandRefused):
        run_command("kill", OWNER, ALLOWED, probe=_Probe())


def test_status_reads_the_house_and_the_sitting():
    """source: spec proposals/xlii-mojo.md §M2 brief (status: daemon up, house LIVE/DARK, open sitting if any)"""
    assert run_command("status", OWNER, ALLOWED, probe=_Probe()) == \
        "[daemon] up · house LIVE · sitting closed"
    assert run_command("status", OWNER, ALLOWED, probe=_Probe(dark=True, sitting=True)) == \
        "[daemon] up · house DARK · sitting open"


def test_help_lists_the_same_chat_commands_as_the_unknown_command_reply():
    """source: spec proposals/xlii-mojo.md §M2 brief (help: the chat grammar) — one list, so the two can't drift"""
    from xlii.daemon_gate import CHAT_COMMANDS

    text = run_command("help", OWNER, ALLOWED, probe=_Probe())
    assert CHAT_COMMANDS in text and "Buttons: status, help." in text


def test_an_empty_whitelist_refuses_everyone():
    """source: spec proposals/xlii-mojo.md §M2 brief rule 1 — no whitelist, no buttons"""
    assert commands_for(OWNER, []) == []
    with pytest.raises(CommandRefused):
        run_command("help", OWNER, [], probe=_Probe())
