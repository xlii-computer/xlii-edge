"""Interactive session subcommands: code + chat REPLs and their helpers.

Moved out of the former monolithic cli.py (see proposals/done/cli-refactor.md).
"""

from __future__ import annotations

from importlib import import_module

from .register import register

# Each name below lives in a submodule and loads the first time it is asked
# for (PEP 562). `xlii.cli.build_parser` imports this package on every `xlii …`
# just to call `register`; importing `.ask` eagerly pulled in the agent and
# openai (~1.3 s) for commands that never run a turn, the Mojo box launch
# among them.
_LAZY = {
    "cmd_ask": "ask",
    "cmd_chat": "chat",
    "cmd_code": "code",
    "cmd_loop": "loop",
    "_apply_persona_loadout": "loadout",
    "_attachment_tag": "loadout",
    "restore_loadout_profile": "loadout",
    "CHAT_RECENT_TURNS": "memory",
    "_final_reply_from_history": "memory",
    "persist_code_turn": "memory",
    "seed_code_history": "memory",
    "_end_of_turn_sync": "nesting",
    "_mark_session_active": "nesting",
    "_nested_session_guard": "nesting",
    "_resolve_persona_to_load": "resolve",
    "_resolve_project_target": "resolve",
}


def __getattr__(name: str):
    sub = _LAZY.get(name)
    if sub is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{sub}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY))


__all__ = [
    "CHAT_RECENT_TURNS",
    "_apply_persona_loadout",
    "_attachment_tag",
    "_end_of_turn_sync",
    "_final_reply_from_history",
    "_mark_session_active",
    "_nested_session_guard",
    "_resolve_persona_to_load",
    "_resolve_project_target",
    "cmd_ask",
    "cmd_chat",
    "cmd_code",
    "cmd_loop",
    "persist_code_turn",
    "register",
    "restore_loadout_profile",
    "seed_code_history",
]
