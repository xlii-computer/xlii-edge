"""``xlii deps`` — read a ``uv.lock`` diff and report it (proposals/supply-chain.md S0).

Report-only. The command never installs, never blocks, and never uses the
network. ``xlii deps review`` always exits 0; ``xlii doctor`` shows the same
findings under ``dependencies``.
"""

from __future__ import annotations

import argparse


def cmd_deps_review(args: argparse.Namespace) -> int:
    from xlii.doctor import _deps_findings

    findings = _deps_findings(base=args.base or "origin/main")
    if not findings:
        print("no findings")
        return 0
    # review_lock_texts already sorts worst first.
    for found in findings:
        print(f"{found.severity}: {found.message}")
    return 0


def register(sub) -> None:
    parser = sub.add_parser(
        "deps",
        help="Report a uv.lock diff against a git base. Never installs, never blocks.",
    )
    commands = parser.add_subparsers(dest="deps_cmd", required=True)
    review = commands.add_parser(
        "review",
        help=(
            "Report lockfile changes against a git base; one sentence per finding, "
            "worst first. Always exits 0."
        ),
    )
    review.add_argument("base", nargs="?", default="origin/main")
    review.set_defaults(func=cmd_deps_review)
