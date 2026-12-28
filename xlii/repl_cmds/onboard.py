"""/onboard — the first-run interview on this session's own surface
(proposals/onboard-lifecycle.md P2 I3): the same steps as ``xlii onboard
--interview``, asked through the TUI's modal or the face's sheet."""

from __future__ import annotations

import copy
from typing import Any

from xlii.commands import REPLCommand, register_repl_command


def h_onboard(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    if line.split()[1:2] == ["hide"]:
        from xlii.config import GlobalConfig
        from xlii.onboard_interview import hide_hint

        hide_hint(GlobalConfig.load())
        console.print("The /onboard hint won't show again; /onboard still runs the interview.", markup=False)
        return True
    from xlii.console_prompt import can_prompt

    if not can_prompt(console):
        console.print("/onboard asks questions: run it in the TUI, the face, or `xlii onboard --interview` in a terminal",
                      markup=False)
        return True
    from xlii.config import GlobalConfig
    from xlii.onboard_interview import SurfaceRunner, run

    before = copy.deepcopy(getattr(GlobalConfig.load(), "home", None) or {})
    run(SurfaceRunner(console), cfg_load=GlobalConfig.load)
    _move_session(ctx, before)
    return True


def _move_session(ctx: dict[str, Any], before: dict) -> None:
    """A home brain picked in the interview takes this session over now, the
    way ``/home`` does; when the session cannot start on it, the next one will."""
    from xlii.config import GlobalConfig

    cfg = GlobalConfig.load()
    if (getattr(cfg, "home", None) or {}) == before:
        return
    state = ctx.get("state")
    agent = state.agent if state is not None else ctx.get("agent")
    if agent is None:
        return
    from xlii.home_brain import rebind_session

    live = agent.cfg
    adopt = getattr(live, "adopt_from", None)
    if callable(adopt):
        adopt(cfg, ("home", "gigwork", "system_brain"))
    else:
        live.home = copy.deepcopy(cfg.home)
        live.gigwork = copy.deepcopy(cfg.gigwork)
        live.system_brain = getattr(cfg, "system_brain", "")
    try:
        rebind_session(agent, live, state)
    except Exception as e:  # noqa: BLE001 — the config is written; say why this session stays
        ctx["console"].print(f"This session stays on its brain ({type(e).__name__}: {e}); the next session starts on the new one.",
                             markup=False)


def register() -> None:
    register_repl_command(REPLCommand(
        name="onboard",
        handler=h_onboard,
        description="The first-run interview: xlii looks at this machine and asks about what it finds.",
        usage="/onboard [hide]",
        category="session",
        repls=["code", "chat"],
    ))
