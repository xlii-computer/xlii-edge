"""``xlii cron`` — owner timers, Phase 1 (C1) (proposals/cron-timers.md, speak-easy #36).

    xlii cron add <task> (--at ISO | --every MINUTES | --daily HH:MM)
                  [--arg KEY=VALUE ...] [--max-firings N] [--until ISO]
                  [--daily-cap N] [--spend-cap USD] [--project-root DIR]
    xlii cron list [--state armed|firing|done|expired|stopped]
    xlii cron show <id>
    xlii cron stop <id>
"""

from __future__ import annotations

import argparse
import sys
from typing import Any


def parse_kv_args(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in items or []:
        if "=" not in raw:
            raise ValueError(f"expected key=value, got {raw!r}")
        k, _, v = raw.partition("=")
        k = k.strip()
        if not k:
            raise ValueError(f"empty key in {raw!r}")
        out[k] = v
    return out


def cmd_cron_add(args: argparse.Namespace) -> int:
    from xlii import cron as C

    try:
        task_args = parse_kv_args(args.arg or [])
    except ValueError as e:
        print(f"xlii cron add: {e}", file=sys.stderr)
        return 1

    if args.at:
        schedule: dict[str, Any] = {"kind": C.KIND_ONCE, "at": args.at}
        max_firings = args.max_firings if args.max_firings is not None else 1
    elif args.every is not None:
        schedule = {"kind": C.KIND_EVERY, "minutes": args.every}
        max_firings = args.max_firings
    elif args.daily:
        schedule = {"kind": C.KIND_DAILY, "time": args.daily}
        max_firings = args.max_firings
    else:
        print("xlii cron add: choose one of --at, --every, or --daily", file=sys.stderr)
        return 1

    budget: dict[str, Any] = {
        "max_firings": max_firings,
        "until": args.until,
        "daily_cap": args.daily_cap,
        "spend_cap": args.spend_cap,
    }
    try:
        rec = C.add_timer(
            task=args.task,
            schedule=schedule,
            budget=budget,
            args=task_args,
            project_root=args.project_root,
        )
    except C.CronError as e:
        print(f"xlii cron add: {e}", file=sys.stderr)
        return 1
    print(f"armed {rec['id']}  task={rec['payload']['task']}  next={rec['next_due']}")
    return 0


def cmd_cron_list(args: argparse.Namespace) -> int:
    from xlii import cron as C

    print(C.format_timer_list(C.list_timers(state=args.state or None)))
    return 0


def cmd_cron_show(args: argparse.Namespace) -> int:
    from xlii import cron as C

    try:
        rec = C.get_timer(args.id)
    except C.CronError as e:
        print(f"xlii cron show: {e}", file=sys.stderr)
        return 1
    if rec is None:
        print(f"xlii cron show: no timer named {args.id!r}", file=sys.stderr)
        return 1
    print(C.format_timer_detail(rec))
    return 0


def cmd_cron_stop(args: argparse.Namespace) -> int:
    from xlii import cron as C

    try:
        rec = C.stop_timer(args.id)
    except C.CronError as e:
        print(f"xlii cron stop: {e}", file=sys.stderr)
        return 1
    print(f"stopped {rec['id']} ({rec['last_result']})")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    from xlii import cron as C

    p = sub.add_parser(
        "cron",
        help="Owner timers: schedule durable stock tasks on the daemon pass",
    )
    cs = p.add_subparsers(dest="cron_action", required=True)

    pa = cs.add_parser("add", help="Arm an owner timer (interactive confirm required)")
    pa.add_argument("task", help="Durable stock task name (never free text)")
    sched = pa.add_mutually_exclusive_group(required=True)
    sched.add_argument("--at", help="Fire once at ISO-8601 UTC time (e.g. 2026-12-20T09:00:00Z)")
    sched.add_argument("--every", type=int, help=f"Fire every N minutes (floor {C.MIN_EVERY_MINUTES})")
    sched.add_argument("--daily", help="Fire daily at HH:MM UTC (e.g. 08:30)")
    pa.add_argument("--arg", action="append", default=[], metavar="KEY=VALUE", help="Task argument (repeatable)")
    pa.add_argument("--max-firings", type=int, default=None, help="Maximum total firings (defaults to 1 for --at)")
    pa.add_argument("--until", default=None, help="Expire after ISO-8601 UTC time")
    pa.add_argument("--daily-cap", type=int, default=C.DEFAULT_DAILY_CAP, help="Maximum firings per UTC day")
    pa.add_argument("--spend-cap", type=float, default=C.DEFAULT_SPEND_CAP, help="Spend cap in USD (must be > 0)")
    pa.add_argument("--project-root", default=None, help="Project directory the task runs against (default: cwd)")
    pa.set_defaults(func=cmd_cron_add)

    pl = cs.add_parser("list", help="List every timer, its next due time, and last result")
    pl.add_argument("--state", choices=C.STATES, default=None, help="Filter by timer state")
    pl.set_defaults(func=cmd_cron_list)

    ps = cs.add_parser("show", help="Show one timer's record, capsule, caps, and last result")
    ps.add_argument("id", help="Timer id (e.g. c-0123456789)")
    ps.set_defaults(func=cmd_cron_show)

    px = cs.add_parser("stop", help="Stop an armed timer")
    px.add_argument("id", help="Timer id (e.g. c-0123456789)")
    px.set_defaults(func=cmd_cron_stop)
