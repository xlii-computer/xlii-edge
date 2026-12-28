"""``xlii project scan`` — discover .xlii trees and adopt into the registry."""

from __future__ import annotations

import argparse
from pathlib import Path

from xlii.housekeep import print_scan_preview, run_project_scan
from xlii.project_scan import default_scan_roots
from xlii.ui import console


def cmd_project_scan(args: argparse.Namespace) -> int:
    roots = None
    if getattr(args, "roots", None):
        roots = [Path(p) for p in args.roots]
    found, registered, skipped = run_project_scan(
        roots=roots,
        assume_yes=bool(args.yes),
        dry_run=bool(args.dry_run),
        prompt=None if (args.yes or args.dry_run) else (lambda m: console.input(m)),
        include_chat_islands=bool(args.include_chat),
    )
    if args.dry_run:
        print_scan_preview(found, console)
        if found:
            console.print(
                f"\n[dim]{len(found)} unregistered — run without --dry-run to adopt[/dim]"
            )
        return 0
    if not found:
        console.print("[dim]no unregistered .xlii projects under scan roots[/dim]")
        console.print(
            "[dim]roots:[/dim] "
            + ", ".join(str(p) for p in (roots or default_scan_roots()))
        )
        return 0
    if args.yes:
        print_scan_preview(found, console)
        console.print(f"[green]✓[/green] registered {registered} project(s)")
        return 0
    console.print(f"[green]✓[/green] registered {registered} · skipped {skipped}")
    return 0


def register_scan(sub) -> None:
    p = sub.add_parser(
        "scan",
        help="Find .xlii/project.json on disk and register unlisted projects.",
        description=(
            "Walk common roots (cwd, home, ~/projects) for initialized project "
            "trees that are not in projects.json. For each hit, ask whether to "
            "register (y), skip (n), adopt all remaining (a), or quit (q). "
            "Does not re-init or touch Collections."
        ),
    )
    p.add_argument(
        "--roots",
        nargs="+",
        metavar="PATH",
        help="Directories to scan (default: cwd, ~, ~/projects).",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="List discoveries only; do not prompt or register.",
    )
    p.add_argument(
        "--yes", "-y",
        action="store_true",
        help="Register every discovery without prompting.",
    )
    p.add_argument(
        "--include-chat",
        action="store_true",
        help="Include ~/.xlii/chat/* persona memory islands.",
    )
    p.set_defaults(func=cmd_project_scan)
