"""``/router`` — the coding router's card (proposals/coding-router.md R3).

Who the router is on for, the mode, each lane (signed in · found · cooling
until hh:mm · signed out · missing), the prefer rows and the limits, and the
doors that change them. The settings change only through ``/seat edit
<conductor> --router…`` (typed, or a conductor's proposal the owner approved)
and the router pane; this card reads. On the face a bare ``/router`` opens the
pane instead (``serve_face.input_mixin``).
"""

from __future__ import annotations

from typing import Any

from xlii.commands import REPLCommand, register_repl_command

_USAGE = "/router"


def _router_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    from xlii.coding_router import status_lines
    from xlii.repl_cmds.roster import _state_cfg

    rest = line.split()[1:]
    if rest:
        console.print(f"[dim]usage: {_USAGE}  (the settings: /seat edit <conductor> --router-…)[/dim]")
        return True
    try:
        lines = status_lines(_state_cfg(ctx.get("state")))
    except Exception as e:  # noqa: BLE001 — a slash never ends the session
        console.print(f"[red]router: {type(e).__name__}: {e}[/red]")
        return True
    for row in lines:
        console.print(row, markup=False)
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="router",
            handler=_router_handler,
            description="The coding router: who it is on for, its mode, each lane and its settings (the face opens its pane).",
            usage=_USAGE,
            category="general",
            repls=["code", "chat"],
        )
    )
