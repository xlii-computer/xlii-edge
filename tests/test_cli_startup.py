"""Building the `xlii` parser stays cheap: every `xlii …` builds the whole
parser (all command modules' `register`), so a command module that imports a
provider SDK at module level taxes every command — the Mojo box's panel and
hotkey launch paid ~2.2 s for it before handing off to GTK (2026-11-24)."""

from __future__ import annotations

import json
import subprocess
import sys

_HEAVY = ("openai", "xai_sdk", "anthropic", "xlii.agent", "xlii.imagine_run")

_PROBE = f"""
import json, sys
from xlii.cli import build_parser
build_parser()
print(json.dumps([m for m in {_HEAVY!r} if m in sys.modules]))
"""


def _loaded_after_build_parser() -> list[str]:
    out = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True,
                         text=True, timeout=120, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_build_parser_imports_no_provider_sdk_or_agent():
    """source: owner 2026-11-24 "why is the system tray 'ask mojo' 5X faster than the panel popup?"

    The panel launch is `xlii mojo-box`, which builds the full parser first;
    openai alone cost ~1.1 s of it, pulled in by cmds.artifact, cmds.sessions,
    cmds.diag, cmds.memory and cmds.project at module level."""
    assert _loaded_after_build_parser() == []


def test_sessions_package_names_still_resolve():
    """source: invariant the lazy sessions package hands out the same objects its submodules define"""
    import xlii.cmds.sessions as sessions
    from xlii.cmds.sessions import ask, loadout, resolve

    assert sessions.cmd_ask is ask.cmd_ask
    assert sessions._apply_persona_loadout is loadout._apply_persona_loadout
    assert sessions._resolve_persona_to_load is resolve._resolve_persona_to_load
    for name in sessions.__all__:
        assert getattr(sessions, name) is not None


def test_session_subcommands_dispatch_to_their_module(monkeypatch):
    """source: invariant `xlii ask` runs cmd_ask from xlii.cmds.sessions.ask, resolved when it runs"""
    import argparse

    from xlii.cmds.sessions import ask
    from xlii.cmds.sessions.register import register

    seen = []
    monkeypatch.setattr(ask, "cmd_ask", lambda a: seen.append(a.prompt) or 7)
    p = argparse.ArgumentParser()
    register(p.add_subparsers())
    args = p.parse_args(["ask", "hello"])
    assert args.func.__name__ == "cmd_ask"
    assert args.func(args) == 7 and seen == ["hello"]
