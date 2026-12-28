"""``xlii runs`` — owner CLI for atlas's kept runs (speak-easy #57).

    xlii runs list [--kind walk|run|ride|hike|other]    list kept runs (owner-only; names and figures only)
    xlii runs rm <id>                                   delete one kept run on the box (destroy)
"""

from __future__ import annotations

import argparse
import sys


def cmd_runs_list(args: argparse.Namespace) -> int:
    from xlii import atlas_runs as AR

    print(AR.format_runs_list(AR.list_runs(kind=args.kind or None)))
    return 0


def cmd_runs_rm(args: argparse.Namespace) -> int:
    from xlii import atlas_runs as AR

    try:
        removed = AR.delete_run(args.id)
    except AR.RunsError as e:
        print(f"xlii runs rm: {e}", file=sys.stderr)
        return 1
    if not removed:
        print(f"xlii runs rm: no kept run named {args.id!r}", file=sys.stderr)
        return 1
    print(f"deleted kept run {args.id}")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    from xlii import atlas_runs as AR

    p = sub.add_parser("runs", help="Atlas kept runs: list or delete kept exercise runs on this box")
    rs = p.add_subparsers(dest="runs_action", required=True)

    pl = rs.add_parser("list", help="List kept runs (owner-only; names and figures only, never coordinates)")
    pl.add_argument("--kind", choices=sorted(AR.KINDS), default=None, help="Filter by run kind")
    pl.set_defaults(func=cmd_runs_list)

    pr = rs.add_parser("rm", help="Delete one kept run from the box")
    pr.add_argument("id", help="Run id (e.g. rmj3k2a1)")
    pr.set_defaults(func=cmd_runs_rm)
