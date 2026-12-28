"""``/grants`` — the owner's grants to background seats: list them, revoke one
(proposals/spend-grants.md, proposals/harness-grants.md).

A grant is minted only by the owner's yes to Mojo's ask (``assign_seat …
spend_cap_usd=…`` for a spend grant, ``assign_seat … harness_edits=true`` for
a harness grant); there is no command that writes one. The grants listed are
the ones this process holds (the face or REPL where Mojo asked): a restart
forgets them all. ``/grants`` lists the
live ones (``/grants all`` the closed ones too) with what each has spent of its
cap; ``/grants revoke <id>`` stops any further spend on it. A harness grant
(``hg-…``) lists with its folder and the steps it ran; revoking it stops the
seat's next unwatched harness step.
"""

from __future__ import annotations

from typing import Any

from xlii.commands import REPLCommand, register_repl_command


def grant_rows(*, everything: bool = False) -> list[str]:
    """One plain line per grant, newest first."""
    import time

    from xlii.spend_grants import list_grants, neutral, shown_scope, usd

    rows = []
    for g in list_grants(live_only=not everything):
        on = ", ".join(shown_scope(k) for k in g.scope)
        until = time.strftime("%Y-%m-%d %H:%M", time.localtime(g.expires_at))
        state = "live" if g.is_live() else g.status
        held = f", {usd(g.held_usd)} held" if g.held_usd else ""
        rows.append(f"{g.id}  {state:<7} {g.seat} spent est. {usd(g.spent_usd)} of {usd(g.cap_usd)}{held} on {on} · "
                    f"ticket {g.ticket[:12]} · until {until} · \"{neutral(g.task_line)}\"")
    from xlii.harness_grants import list_grants as list_harness

    for h in list_harness(live_only=not everything):
        until = time.strftime("%Y-%m-%d %H:%M", time.localtime(h.expires_at))
        state = "live" if h.is_live() else h.status
        n = len(h.steps)
        rows.append(f"{h.id} {state:<7} {h.seat} unwatched harness in {h.folder} ({n} step{'s' if n != 1 else ''} "
                    f"run) · ticket {h.ticket[:12]} · until {until} · \"{neutral(h.task_line)}\"")
    return rows


def _grants_handler(line: str, ctx: "dict[str, Any]") -> bool:
    from rich.markup import escape

    from xlii.ui import console as _default_console

    console = ctx.get("console") or _default_console
    parts = line.split()[1:]
    if parts and parts[0] in ("-h", "--help", "help"):
        console.print("[dim]/grants[/dim] the live spend and harness grants · [cyan]/grants all[/cyan] · "
                      "[cyan]/grants revoke <id>[/cyan]")
        return True
    if parts and parts[0] == "revoke":
        if len(parts) != 2:
            console.print("[dim]usage: /grants revoke <id> — /grants lists them[/dim]")
            return True
        from xlii.harness_grants import is_grant_id as is_harness_id

        if is_harness_id(parts[1]):
            from xlii.harness_grants import revoke as revoke_harness

            h, why = revoke_harness(parts[1])
            if why:
                console.print(f"[red]{escape(why)}[/red]")
                return True
            console.print(f"revoked {escape(h.id)}: {escape(h.seat)}'s harness starts no further unwatched step "
                          f"in {escape(h.folder)} (one already running finishes)")
            return True
        from xlii.spend_grants import revoke, usd

        g, why = revoke(parts[1])
        if why:
            console.print(f"[red]{escape(why)}[/red]")
            return True
        console.print(f"revoked {escape(g.id)}: {escape(g.seat)} spent est. {usd(g.spent_usd)} of {usd(g.cap_usd)}; "
                      "nothing more is spent on it")
        return True
    everything = bool(parts) and parts[0] == "all"
    if parts and not everything:
        console.print(f"[dim]/grants has no {escape(parts[0])} — /grants, /grants all, /grants revoke <id>[/dim]")
        return True
    rows = grant_rows(everything=everything)
    if not rows:
        console.print("[dim]no live grants[/dim]" if not everything else "[dim]no grants[/dim]")
        return True
    for row in rows:
        console.print(escape(row))
    return True


def register() -> None:
    register_repl_command(REPLCommand(
        name="grants",
        handler=_grants_handler,
        description="The owner's spend and harness grants for background seats — list them, revoke one",
        usage="/grants [all] · /grants revoke <id>",
        category="admin",
        repls=["code", "chat"],
    ))
