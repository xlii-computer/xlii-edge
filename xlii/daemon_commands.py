"""XEP-0050 ad-hoc commands for the daemon — buttons on the phone (xlii-mojo M2).

The pure core: which commands exist, who may see them, and the text each one
answers with. No slixmpp, no OMEMO, no filesystem — ``xlii/daemon.py`` wires
it to the XMPP plugin and hands it a :class:`StatusProbe` for the live state.

Ad-hoc commands are IQ stanzas: the server sees the request and the result,
and the sender's JID is stamped by the server, so a hostile server could forge
one (proposals/xlii-mojo.md §M2 brief). Hence the rules this module holds:

* only whitelisted bare JIDs see or run a command, and running re-checks
  the sender rather than trusting the list;
* every command reads and answers, none acts (``acts`` is False throughout,
  and a test pins that no acting verb ever appears);
* the answer goes out on the daemon's OMEMO reply path, never in the IQ —
  this module returns the text and the daemon decides where it travels.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

COMMANDS_NODE = "http://jabber.org/protocol/commands"


@dataclass(frozen=True)
class Command:
    node: str
    name: str
    acts: bool = False


COMMANDS: tuple[Command, ...] = (
    Command("status", "Status"),
    Command("help", "Help"),
)


class CommandRefused(Exception):
    """Unknown node, or a sender not on the whitelist."""


class StatusProbe(Protocol):
    def dark(self) -> bool: ...

    def sitting_open(self) -> bool: ...


def _bare(jid: str) -> str:
    return (jid or "").split("/", 1)[0].strip().lower()


def _allowed(sender: str, allowed: Sequence[str]) -> bool:
    bare = _bare(sender)
    return bool(bare) and bare in {_bare(a) for a in (allowed or ())}


def commands_for(sender: str, allowed: Sequence[str]) -> list[Command]:
    """The commands *sender* may see: all of them for a whitelisted JID, none otherwise."""
    return list(COMMANDS) if _allowed(sender, allowed) else []


def run_command(node: str, sender: str, allowed: Sequence[str], *, probe: StatusProbe) -> str:
    """The answer text for one command. Raises :class:`CommandRefused` for a
    sender off the whitelist or a node this table doesn't hold."""
    if not _allowed(sender, allowed):
        raise CommandRefused(f"not whitelisted: {_bare(sender) or '(none)'}")
    if node == "status":
        return status_text(probe)
    if node == "help":
        return help_text()
    raise CommandRefused(f"unknown command: {node}")


def status_text(probe: StatusProbe) -> str:
    """The status answer — the button's and ``/status``'s (daemon_gate)."""
    house = "DARK" if probe.dark() else "LIVE"
    sitting = "open" if probe.sitting_open() else "closed"
    return f"[daemon] up · house {house} · sitting {sitting}"


def help_text() -> str:
    """The help answer — the button's and ``/help``'s. One list with the
    unknown-command reply, so the two can't drift."""
    from xlii.daemon_gate import CHAT_COMMANDS

    return ("[daemon] Text = a chat turn. "
            f"Commands: {CHAT_COMMANDS}. "
            "Buttons: status, help.")


__all__ = [
    "COMMANDS", "COMMANDS_NODE", "Command", "CommandRefused", "StatusProbe", "help_text", "status_text",
    "commands_for", "run_command",
]
