"""/dark · /live — desk-only house meter control."""

from __future__ import annotations

import os
from typing import Any

from xlii.commands import REPLCommand, register_repl_command
from xlii.power import set_meter


def _actor() -> str:
    return os.environ.get("USER") or os.environ.get("LOGNAME") or "human"


def h_dark(line: str, ctx: dict[str, Any]) -> bool:
    """``/dark`` · ``/dark <node>``: this machine, then the roster nodes
    through the running daemon (proposals/mojo-everywhere.md H0b)."""
    from xlii import house_switch as hs

    console = ctx["console"]
    args = line.split()[1:]
    words = [a for a in args if not a.startswith("-")]
    flags = [a for a in args if a.startswith("-")]
    if len(words) > 1 or [f for f in flags if f != "--cut"]:
        console.print("usage: /dark [node]", markup=False)
        return True
    target = words[0] if words else ""
    if flags:
        console.print(f"the cut runs in a terminal: xlii dark {target or '<node>'} --cut "
                      "(or /dark <node> --cut from the phone, behind /admin)", markup=False)
        return True
    if not target:
        set_meter("dark", actor=_actor())
        console.print("[yellow]house meter → DARK[/yellow] (no model HTTP)")
    try:
        from xlii.config import GlobalConfig

        note = hs.order_from_desk(GlobalConfig.load(), target)
    except hs.HouseSwitchError as e:
        console.print(str(e), markup=False)
        return True
    except Exception as e:  # noqa: BLE001 — this machine is already dark; say the nodes were not ordered
        console.print(f"nodes NOT ordered: {type(e).__name__}: {e}", markup=False)
        return True
    if note:
        console.print(note, markup=False, highlight=False)
    return True


def h_live(_line: str, ctx: dict[str, Any]) -> bool:
    set_meter("live", actor=_actor())
    ctx["console"].print("[green]house meter → LIVE[/green]")
    return True


def register() -> None:
    register_repl_command(REPLCommand(
        name="dark",
        handler=h_dark,
        capability="admin",
        human_only=True,
        category="admin",
        source="builtin",
        description="Flip the house meter to DARK (refuse all model HTTP); order the roster nodes dark too.",
        usage="/dark [node]",
        repls=["code", "chat"],
    ))
    register_repl_command(REPLCommand(
        name="live",
        handler=h_live,
        capability="admin",
        human_only=True,
        category="admin",
        source="builtin",
        description="Restore the house meter to LIVE (this machine only).",
        usage="/live",
        repls=["code", "chat"],
    ))
