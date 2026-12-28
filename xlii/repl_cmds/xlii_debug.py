"""``/xlii-debug [on|off]`` — debug mode for this sitting (owner, 2026-10-25;
:mod:`xlii.xlii_debug`). Bare flips it. On the face it is also the last item
of Options, and the status bar says DEBUG while it is on."""

from __future__ import annotations

from typing import Any

from rich.markup import escape

from xlii.commands import REPLCommand, register_repl_command

_USAGE = "/xlii-debug [on|off] — bare flips it; it lasts this sitting only"


def _handler(line: str, ctx: dict[str, Any]) -> bool:
    from xlii import xlii_debug

    parts = line.strip().split(None, 1)
    word = parts[1].strip() if len(parts) > 1 else ""
    if word and word.lower() not in ("on", "off", "yes", "no", "1", "0", "true", "false"):
        text = "usage: " + _USAGE
    else:
        xlii_debug.toggle(word)
        text = xlii_debug.status_line()
    console = ctx.get("console")
    if console is not None:
        console.print(escape(text))
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="xlii-debug",
            handler=_handler,
            description="Debug mode for this sitting: every line acted on fresh, failures filed and named.",
            usage=_USAGE,
            category="general",
            repls=["code", "chat"],
        )
    )
