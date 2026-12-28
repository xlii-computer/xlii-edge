"""/brain — the brain posture at the desk (proposals/one-provider.md F1).

``/brain`` says where the house stands and what each position is designated
to; ``/brain multi`` · ``/brain one`` · ``/brain paranoid`` flip it. Human
only, like ``/dark``: no seat rewires the house's brain. The flip writes the
posture's state file and nothing in config, then points this session at the
brain the posture now names, as ``/home`` does. Designating a provider is
the calm-weather act of ``xlii brain designate`` in a terminal.
"""

from __future__ import annotations

import os
from typing import Any

from xlii.commands import REPLCommand, register_repl_command


def _actor() -> str:
    return os.environ.get("USER") or os.environ.get("LOGNAME") or "human"


def h_brain(line: str, ctx: dict[str, Any]) -> bool:
    from xlii import brain_posture as bp
    from xlii.config import GlobalConfig

    console = ctx["console"]
    words = line.split()[1:]
    if not words:
        cfg = GlobalConfig.load()
        for row in bp.status_lines(cfg):
            console.print(row, markup=False, highlight=False)
        return True
    if words[0] == "designate":
        console.print("designate in a terminal: xlii brain designate one|paranoid <provider> "
                      "[--model <id>] [--lenient] (it runs the brain test once)", markup=False)
        return True
    if len(words) != 1 or words[0] not in bp.POSITIONS:
        console.print(bp.USAGE, markup=False)
        return True
    state = ctx.get("state")
    agent = getattr(state, "agent", None) if state is not None else ctx.get("agent")
    busy_fn = getattr(state, "_turn_busy", None) if state is not None else None
    busy = bool(ctx.get("busy")) or bool(busy_fn() if callable(busy_fn) else False)
    stop_turn = ctx.get("stop_turn") or (getattr(state, "_stop_running_turn", None) if state is not None else None)
    running_fn = getattr(state, "_running_turn_agents", None) if state is not None else None
    try:
        lines = bp.flip_session(
            words[0],
            agent=agent,
            state=state,
            actor=_actor(),
            busy=busy,
            stop_turn=stop_turn,
            running=running_fn() if callable(running_fn) else None,
        )
    except bp.PostureError as e:
        console.print(str(e), markup=False)
        return True
    for row in lines:
        console.print(row, markup=False, highlight=False)
    return True


def register() -> None:
    register_repl_command(REPLCommand(
        name="brain",
        handler=h_brain,
        capability="admin",
        human_only=True,
        category="admin",
        source="builtin",
        description="The brain posture: multi-brain, one-brain or paranoid — say it, or flip it.",
        usage="/brain [multi|one|paranoid]",
        repls=["code", "chat"],
    ))
