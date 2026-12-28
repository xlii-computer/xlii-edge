"""``xlii appster`` — owner CLI for appster apps (proposals/appster.md shape A;
speak-easy #62).

    xlii appster list [--seat <seat>]                  list registered apps (owner-only)
    xlii appster pack <dir> [--for <seat>]             pack manifest.toml + index.html into a waiting .xdc (owner-only)
    xlii appster approve <id>                          verify and approve a waiting coded .xdc (owner-only)
    xlii appster rm <id>                               delete registry row and packed .xdc file (destroy)
    xlii appster move <id> <seat>                      re-home an app to another owning seat (owner-only)
    xlii appster inbox <seat>                          view described-app submissions stored for <seat> (owner-only)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def cmd_appster_list(args: argparse.Namespace) -> int:
    from xlii import appster_desk as AD

    print(AD.format_apps_list(AD.list_apps(for_seat=args.seat or None)))
    return 0


def cmd_appster_pack(args: argparse.Namespace) -> int:
    from xlii import appster_desk as AD

    try:
        rec = AD.register_coded_app(
            Path(args.dir),
            for_seat=args.for_seat,
            app_id=args.id or "",
            name=args.name or "",
            about=args.about or "",
        )
    except AD.AppsterError as e:
        print(f"xlii appster pack: {e}", file=sys.stderr)
        return 1
    files = ", ".join(rec.get("files") or [])
    print(
        f"packed {rec['id']} v{rec['v']} (waiting for approval; for={rec['for']}, "
        f"{rec['size_bytes']} bytes, sha256={rec['sha256'][:12]}…)\n"
        f"files: {files}\n"
        f"approve at this terminal with: xlii appster approve {rec['id']}"
    )
    return 0


def cmd_appster_approve(args: argparse.Namespace) -> int:
    from xlii import appster_desk as AD

    try:
        rec = AD.approve_coded_app(args.id)
    except AD.AppsterError as e:
        print(f"xlii appster approve: {e}", file=sys.stderr)
        return 1
    print(
        f"approved {rec['id']} v{rec['v']} (for={rec['for']}, "
        f"{rec['size_bytes']} bytes, sha256={rec['sha256'][:12]}…)"
    )
    return 0


def cmd_appster_rm(args: argparse.Namespace) -> int:
    from xlii import appster_desk as AD

    try:
        removed = AD.remove_app(args.id, owner_only=True)
    except AD.AppsterError as e:
        print(f"xlii appster rm: {e}", file=sys.stderr)
        return 1
    if not removed:
        print(f"xlii appster rm: no app named {args.id!r}", file=sys.stderr)
        return 1
    print(f"removed app {args.id}")
    return 0


def cmd_appster_move(args: argparse.Namespace) -> int:
    from xlii import appster_desk as AD

    try:
        rec = AD.rehome_app(args.id, args.seat, owner_only=True)
    except AD.AppsterError as e:
        print(f"xlii appster move: {e}", file=sys.stderr)
        return 1
    print(f"moved app {rec['id']} to owner={rec['owner']} (maker={rec['maker']})")
    return 0


def cmd_appster_inbox(args: argparse.Namespace) -> int:
    from xlii import appster_desk as AD

    rows = AD.read_seat_submissions(args.seat)
    print(AD.format_seat_inbox(args.seat, rows))
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    from xlii import appster_desk as AD

    p = sub.add_parser("appster", help="Appster phone apps: list, pack, approve, remove, or view seat inbox")
    ap = p.add_subparsers(dest="appster_action", required=True)

    pl = ap.add_parser("list", help="List registered appster apps (owner-only)")
    pl.add_argument("--seat", default=None, help="Filter by owning seat (e.g. turner)")
    pl.set_defaults(func=cmd_appster_list)

    pp = ap.add_parser("pack", help="Pack manifest.toml + index.html into a waiting coded .xdc (owner-only)")
    pp.add_argument("dir", help="Source directory containing manifest.toml and index.html")
    pp.add_argument("--for", dest="for_seat", default=AD.DEFAULT_SEAT, help="Owning seat (default: turner)")
    pp.add_argument("--id", default="", help="Optional app id ([a-z0-9][a-z0-9-]{0,39})")
    pp.add_argument("--name", default="", help="Optional display name (defaults to manifest.toml name)")
    pp.add_argument("--about", default="", help="Short one-line description for the phone menu")
    pp.set_defaults(func=cmd_appster_pack)

    pa = ap.add_parser("approve", help="Verify and approve a waiting coded app so the phone can fetch it (owner-only)")
    pa.add_argument("id", help="App id to approve")
    pa.set_defaults(func=cmd_appster_approve)

    pr = ap.add_parser("rm", help="Delete an appster app's registry row and packed .xdc file")
    pr.add_argument("id", help="App id to remove")
    pr.set_defaults(func=cmd_appster_rm)

    pm = ap.add_parser("move", help="Re-home an appster app to another owning seat (owner-only)")
    pm.add_argument("id", help="App id to re-home")
    pm.add_argument("seat", help="New owning seat (e.g. atlas)")
    pm.set_defaults(func=cmd_appster_move)

    pi = ap.add_parser("inbox", help="Show described-app submissions stored for a seat (owner-only)")
    pi.add_argument("seat", help="Seat name (e.g. turner)")
    pi.set_defaults(func=cmd_appster_inbox)
