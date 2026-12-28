"""/agy — Google Antigravity CLI over ACP (permanent alias for /delegate agy).

Mirrors ``/cursor``, ``/claude``, and ``/grok-build``: one-shot tasks,
persistent ``@name`` sessions, and ``/agy on`` foreground mode all route
through the shared ``run_delegate_command(..., default_harness="agy")`` path.
Like ``/cursor``, ``/agy`` is a model-host harness and honors ``--model <m>``.
"""

from __future__ import annotations

from typing import Any

from xlii.commands import REPLCommand, register_repl_command
from xlii.repl_cmds.delegate import run_delegate_command


def _agy_handler(line: str, ctx: dict[str, Any]) -> bool:
    return run_delegate_command(line, ctx, default_harness="agy")


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="agy",
            handler=_agy_handler,
            description=(
                "Drive Google Antigravity (agy) over ACP: one-shot, @name sessions, "
                "'on/off' mode (alias for /delegate agy)"
            ),
            usage=(
                "/agy [--plan|--ask] [--model <m>] [--context] <task> | "
                "new <name> | @<name> [--bg] <task> | ls | close <name> | on [<name>] | off | plugin"
            ),
            category="mode",
            repls=["code", "chat"],
            conversational=True,
        )
    )
