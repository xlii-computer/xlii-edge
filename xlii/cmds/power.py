"""``xlii dark`` / ``xlii live`` — headless house meter control.

``xlii dark`` darkens this machine and, on a throne, orders every roster node
dark through the running daemon; ``xlii dark <node>`` orders one node and
leaves this machine as it is; ``xlii dark <node> --cut`` then revokes that
node's recorded keys and drops its house accounts (proposals/
mojo-everywhere.md H0b, H1; xlii/house_switch.py). ``xlii live`` relights this
machine only: a node is woken at its own address, behind its own /admin.
"""

from __future__ import annotations

import argparse
import os

from xlii.power import house_meter, set_meter
from xlii.ui import console


def _actor() -> str:
    return os.environ.get("USER") or os.environ.get("LOGNAME") or "cli"


def cmd_dark(args: argparse.Namespace) -> int:
    from xlii import house_switch as hs
    from xlii.config import GlobalConfig

    target = (getattr(args, "node", "") or "").strip()
    cut = bool(getattr(args, "cut", False))
    if cut and not target:
        console.print("dark: which node? xlii dark <node> --cut", markup=False)
        return 1
    if not target:
        set_meter("dark", actor=_actor())
        console.print(house_meter())
    try:
        cfg = GlobalConfig.load()
        line = hs.order_from_desk(cfg, target)
    except hs.HouseSwitchError as e:
        console.print(f"dark: {e}", markup=False)
        return 1
    except Exception as e:  # noqa: BLE001 — this machine is already dark; say the nodes were not ordered
        console.print(f"nodes NOT ordered: {type(e).__name__}: {e}", markup=False)
        return 1
    if line:
        console.print(line, markup=False, highlight=False, soft_wrap=True)
    if not cut:
        return 0
    return _cut(cfg, hs.resolve_node(cfg, target))


def _cut(cfg, name: str) -> int:
    """``--cut``: the plan shown, one yes from a person at the desk, then the
    three vendors. The owner's yes is the owner's: no flag answers it."""
    from xlii import house_switch as hs
    from xlii.node_install import owner_present
    from xlii.ui import confirm

    if not owner_present(console):
        console.print("dark: a node is cut by the owner at the desk (a terminal), or from the phone "
                      "behind /admin — not by a seat or a job", markup=False)
        return 1
    plan = hs.cut_plan(cfg, name)
    if not plan:
        console.print(f"dark: nothing is on record for {name} (no xAI child, no Anthropic key id, no house "
                      "account) — nothing to cut", markup=False)
        return 1
    console.print(f"cut {name} — this cannot be undone here:", markup=False)
    for row in plan:
        console.print(f"  {row}", markup=False, highlight=False)
    if not confirm(f"cut {name}? [y/N] "):
        console.print("cancelled — nothing was revoked", markup=False)
        return 0
    result = hs.cut_node(cfg, name, actor=_actor())
    for row in result.lines():
        console.print(row, markup=False, highlight=False, soft_wrap=True)
    return 0 if result.ok else 1


def cmd_live(_args: argparse.Namespace) -> int:
    set_meter("live", actor=_actor())
    console.print(house_meter())
    return 0


def register(sub) -> None:
    p = sub.add_parser(
        "dark",
        help="Set house meter to DARK (refuse model HTTP); on a throne, order the roster nodes dark too.",
        description=(
            "xlii dark: this machine goes DARK, and every roster node is ordered dark through the running "
            "daemon; each node is reported confirmed or not. xlii dark <node>: one node only, this machine "
            "unchanged. xlii dark <node> --cut: after the order, delete the node's recorded xAI child key, "
            "set its recorded Anthropic key inactive and drop its house XMPP accounts — for a node that "
            "may be compromised. A node is woken at its own address (/admin <code>, then /live)."
        ),
    )
    p.add_argument("node", nargs="?", default="", help="A roster node (xlii fabric nodes): order only that node.")
    p.add_argument("--cut", action="store_true",
                   help="With a node: revoke its recorded keys and drop its house accounts (asks first).")
    p.set_defaults(func=cmd_dark)
    p = sub.add_parser("live", help="Set house meter to LIVE (this machine only).")
    p.set_defaults(func=cmd_live)
