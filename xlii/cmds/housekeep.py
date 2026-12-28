"""``xlii housekeep`` — wizard for scan, registry, tapes, and gc preview."""

from __future__ import annotations

import argparse

from xlii.housekeep import (
    forget_persona_tapes,
    list_persona_tapes,
    print_persona_tape_table,
    print_scan_preview,
    prune_dead_registry,
    run_housekeep_menu,
    run_project_scan,
)
from xlii.ui import confirm, console


def _is_interactive() -> bool:
    from xlii.console_prompt import stdio_is_tty

    return stdio_is_tty()


def cmd_housekeep(args: argparse.Namespace) -> int:
    if args.menu or not any((
        args.scan,
        args.prune_registry,
        args.forget,
        args.gc_dry_run,
        args.gc_yes,
        args.leave,
        args.doctor,
    )):
        if not _is_interactive():
            console.print(
                "[red]housekeep needs a TTY for the menu, or pass flags "
                "(--scan, --prune-registry, …)[/red]"
            )
            return 1
        run_housekeep_menu(
            console=console,
            confirm_fn=confirm,
        )
        return 0

    if args.scan or args.scan_yes:
        dry = bool(args.scan and not args.scan_yes)
        found, registered, _skipped = run_project_scan(
            assume_yes=bool(args.scan_yes),
            dry_run=dry,
            prompt=None if (args.scan_yes or dry) else (lambda m: console.input(m)),
            include_chat_islands=bool(args.include_chat),
        )
        if dry:
            print_scan_preview(found, console)
        else:
            console.print(f"[green]✓[/green] registered {registered} project(s)")
        return 0

    if args.prune_registry:
        dead = prune_dead_registry(dry_run=bool(args.dry_run))
        if not dead:
            console.print("[dim]no ghost registry rows[/dim]")
            return 0
        for e in dead:
            console.print(f"  · {e.name}  [dim]{e.path}[/dim]")
        if args.dry_run:
            console.print(f"\n[dim]{len(dead)} would be pruned[/dim]")
            return 0
        if args.yes or confirm(f"prune {len(dead)} ghost row(s)? [y/N] "):
            prune_dead_registry()
            console.print(f"[green]✓[/green] pruned {len(dead)} row(s)")
        return 0

    if args.forget:
        names = [p.strip() for p in args.forget.split(",") if p.strip()]
        if not names:
            console.print("[red]--forget needs persona name(s), comma-separated[/red]")
            return 1
        if names == ["all"]:
            names = [r.name for r in list_persona_tapes()]
        rows = [r for r in list_persona_tapes() if r.name.lower() in {n.lower() for n in names}]
        total = sum(r.turns for r in rows)
        if not total:
            console.print("[dim]nothing to forget[/dim]")
            return 0
        if args.dry_run:
            print_persona_tape_table(rows, console)
            return 0
        if args.yes or confirm(f"delete {total} turn file(s)? [y/N] "):
            removed = forget_persona_tapes(names)
            console.print(f"[green]✓[/green] forgot {removed} turn(s)")
        return 0

    if args.gc_dry_run or args.gc_yes:
        from xlii.cmds.project.gc import cmd_gc

        if args.gc_dry_run:
            return cmd_gc(argparse.Namespace(dry_run=True, yes=False))
        if args.yes or confirm("delete orphan Collections? [y/N] "):
            return cmd_gc(argparse.Namespace(dry_run=False, yes=True))
        return 0

    if args.leave:
        from xlii.config import GlobalConfig
        from xlii.onboard import build_leave_inventory

        inv = build_leave_inventory(GlobalConfig.load())
        console.print("\n[bold]teardown inventory[/bold] [dim](plan only)[/dim]")
        for layer in inv.get("layers") or []:
            cmd = layer.get("command") or layer.get("path") or ""
            note = layer.get("note") or ""
            console.print(f"  [cyan]{cmd}[/cyan]  [dim]{note}[/dim]")
        return 0

    if args.doctor:
        from xlii.cmds.diag import run_doctor

        return run_doctor(
            argparse.Namespace(
                online=bool(args.online),
                migrate_legacy=False,
                dry_run=False,
            )
        ).exit_code

    return 0


def register(sub) -> None:
    p = sub.add_parser(
        "housekeep",
        help="Housekeeping wizard — scan projects, prune registry, forget tapes.",
        description=(
            "Tidy a dev machine after testing: discover .xlii projects on disk, "
            "prune dead registry rows, clear persona chat tapes, preview/run gc. "
            "Bare command opens an interactive menu. Nuclear teardown stays on "
            "xlii destroy-all / onboard --leave."
        ),
    )
    p.add_argument(
        "--menu",
        action="store_true",
        help="Force interactive menu even when other flags are set.",
    )
    p.add_argument("--scan", action="store_true", help="List unregistered projects (dry-run).")
    p.add_argument(
        "--scan-yes",
        action="store_true",
        help="Register all discovered projects without prompting.",
    )
    p.add_argument(
        "--include-chat",
        action="store_true",
        help="With --scan: include ~/.xlii/chat persona islands.",
    )
    p.add_argument(
        "--prune-registry",
        action="store_true",
        help="Drop registry rows whose project path is gone.",
    )
    p.add_argument(
        "--forget",
        metavar="NAMES",
        help="Clear persona turn tapes (comma-separated, or 'all').",
    )
    p.add_argument("--gc-dry-run", action="store_true", help="Preview orphan Collections.")
    p.add_argument("--gc-yes", action="store_true", help="Delete orphan Collections (--yes).")
    p.add_argument(
        "--leave",
        action="store_true",
        help="Print onboard leave / teardown inventory.",
    )
    p.add_argument("--doctor", action="store_true", help="Run xlii doctor.")
    p.add_argument("--online", action="store_true", help="With --doctor: probe Collections.")
    p.add_argument("--dry-run", action="store_true", help="Plan only for --prune-registry / --forget.")
    p.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompts.")
    p.set_defaults(func=cmd_housekeep)
