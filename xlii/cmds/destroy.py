"""``xlii destroy-all`` — CLI front door to the same ``run_destroy`` kernel."""

from __future__ import annotations

import argparse

from xlii.ui import console


def cmd_destroy_all(args: argparse.Namespace) -> int:
    from xlii.destroy import run_destroy

    # Dry-run is the default. Live wipe requires an explicit --keys-and-local.
    # --dry-run wins if both are passed.
    level = 1 if args.keys_and_local else 0
    with_app = bool(getattr(args, "with_app", False))
    if with_app:
        level = 2
    if args.dry_run and not with_app:
        level = 0          # --dry-run wins over --keys-and-local, as it always has
    # --with-app --dry-run keeps level 2 so the plan shows the app step.
    dry_run = level == 0 or args.dry_run
    report = run_destroy(
        args.aim,
        target=args.target or "",
        level=level,
        dry_run=dry_run,
        local_only=args.local_only,
        console=console,
    )
    console.print(
        f"destroy aim={report.aim} level={report.level} dry_run={report.dry_run} "
        f"planned={len(report.planned)} done={len(report.done)} failed={len(report.failed)}"
    )
    for step in report.planned:
        if step.get("kind") == "app":
            console.print(f"app: {step.get('command') or 'not removed — ' + str(step.get('refused'))}")
    for line in report.residuals:
        console.print(f"[dim]{line}[/dim]")
    return 1 if report.failed else 0


def register(sub) -> None:
    p = sub.add_parser(
        "destroy-all",
        help="Human-only deny ladder — dry-run default; keys-and-local wipes this body. "
        "Collections only: does not drop a Pinecone shared index.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Level 0 inventory only (the default). Harmless if passed with --keys-and-local.",
    )
    p.add_argument(
        "--keys-and-local",
        action="store_true",
        help="Level 1: revoke minted ids and wipe this body's local state.",
    )
    p.add_argument(
        "--with-app",
        action="store_true",
        dest="with_app",
        help="Level 2: level 1, then remove xlii itself from this body (pipx / its own venv; "
             "never an editable checkout or the system Python). With --dry-run, shows the plan.",
    )
    p.add_argument(
        "--local-only",
        action="store_true",
        help="Skip cloud revokes; journal surviving ids.",
    )
    p.add_argument(
        "--aim",
        default="all",
        choices=("all", "throne", "node"),
        help="Destroy scope (Wave 1: all/throne = this body).",
    )
    p.add_argument(
        "--target",
        default="",
        help="Node name when --aim=node.",
    )
    p.set_defaults(func=cmd_destroy_all)
