"""`xlii node` — stamp another limb of this house.

P0 of the install wizard: mint the two JIDs (daemon + Face glass) and
print the Face recipe. Full rsync/venv seed is the same ceremony; this
command must exist so the form is not a fake.
"""

from __future__ import annotations

import argparse

from xlii.config import GlobalConfig
from xlii.jid_house import (
    JidError,
    add_account,
    house_domain,
    is_limb_name,
    next_node_name,
)
from xlii.node_install import owner_present
from xlii.ui import confirm, console


def cmd_node_setup(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    name = (args.name or "").strip().lower()
    if not name:
        name = next_node_name(cfg)
        console.print(f"[dim]node setup: naming this limb {name}[/dim]")
    if getattr(args, "anthropic_key_id", None) is not None or getattr(args, "forget_anthropic_key", False):
        return _anthropic_key_id(cfg, name, args)
    wants_key = bool(getattr(args, "mint_xai", False) or getattr(args, "revoke_xai", False)
                     or getattr(args, "swap_xai", False))
    if wants_key and name in (cfg.fabric_nodes or {}) and not is_limb_name(name):
        # A node the throne already rosters under its own name (the AWS box is
        # `cloudbox`): its key door needs no limb name and no JID ceremony.
        return _child_key(cfg, name, args)
    if not is_limb_name(name):
        console.print(
            f"[red]node setup:[/red] limbs are node1, node2, … — not hostnames. "
            f"Next free name is [cyan]{next_node_name(cfg)}[/cyan]"
        )
        return 1
    if not house_domain(cfg):
        console.print(
            "[red]node setup:[/red] no XMPP domain — "
            "[cyan]xlii jid house --domain home.example[/cyan] first"
        )
        return 1
    minted = []
    try:
        mint = add_account(cfg, name, role="node", node=name)
        minted.append(mint)
        how = "registered" if mint.registered else "command printed below"
        console.print(f"[green]✓[/green] {mint.jid} ({mint.role}) {how}")
        if not mint.registered:
            console.print(f"  [cyan]{mint.command}[/cyan]")
    except JidError as e:
        if "already" in str(e):
            console.print(f"[dim]jid {name}: already on the ledger[/dim]")
        else:
            console.print(f"[red]node setup:[/red] {e}")
            return 1
    from xlii.persona import factory_persona_id

    journal = (getattr(args, "journal", None) or "").strip() or factory_persona_id(cfg)
    remote = (getattr(args, "remote", None) or "").strip()
    if remote:
        nodes = dict(cfg.fabric_nodes or {})
        if name not in nodes:
            nodes[name] = {"remote": remote, "persona": journal}
            cfg.fabric_nodes = nodes
            cfg.save()
            console.print(f"[green]✓[/green] fabric node {name!r} → remote {remote!r}")
        else:
            console.print(f"[dim]fabric node {name} already rostered[/dim]")
            entry = dict(nodes.get(name) or {})
            if not str(entry.get("persona") or "").strip():
                entry["persona"] = journal
                nodes[name] = entry
                cfg.fabric_nodes = nodes
                cfg.save()
    gig = (getattr(args, "gig", None) or "").strip()
    if gig:
        console.print(f"[dim]larynx gig={gig} — set jobs.gig on the box, do not copy the throne vault[/dim]")
    if getattr(args, "mint_xai", False) or getattr(args, "revoke_xai", False):
        rc = _child_key(cfg, name, args)
        if rc:
            return rc
    if getattr(args, "new_key", False):
        console.print(
            "[dim]--new-key: generate a dedicated SSH key on the next pass[/dim]"
        )
    console.print(
        f"[dim]same Mojo as this throne:[/dim] [magenta]{journal}[/magenta]  "
        f"— on that box run [cyan]xlii setup --journal {journal}[/cyan] "
        f"(daemon cannot /name)"
    )
    console.print(
        "[dim]Face on that limb:[/dim] "
        f"[cyan]xlii serve --face --host tailnet --expose[/cyan]  "
        f"then /remote-control open — phone POSTs /remote-turn on the tailnet door "
        f"(or DMs [cyan]{name}@{house_domain(cfg)}[/cyan] over XMPP)"
    )
    return 0


def _anthropic_key_id(cfg: GlobalConfig, name: str, args: argparse.Namespace) -> int:
    """``--anthropic-key-id apikey_…`` / ``--forget-anthropic-key``: the id of
    the Anthropic key a node holds, recorded so ``/dark <node> --cut`` can set
    exactly that key inactive (xlii/house_switch.py). Anthropic keys are made
    in the Console, never by API, so the id is recorded by hand. Records only:
    no network call, and never the key itself."""
    from xlii.house_switch import HouseSwitchError, record_anthropic_key, resolve_node

    node = resolve_node(cfg, name)
    if not node:
        console.print(f"node setup: {name} is not a roster node (xlii fabric nodes)", markup=False)
        return 1
    forget = bool(getattr(args, "forget_anthropic_key", False))
    try:
        kid = record_anthropic_key(cfg, node, "" if forget else str(args.anthropic_key_id or ""))
    except HouseSwitchError as e:
        console.print(f"node setup: {e}", markup=False)
        return 1
    if kid:
        console.print(f"recorded {node}'s Anthropic key id {kid} — /dark {node} --cut sets it inactive",
                      markup=False, highlight=False)
    else:
        console.print(f"{node} has no Anthropic key id on record now", markup=False)
    return 0


def _child_key(cfg: GlobalConfig, name: str, args: argparse.Namespace) -> int:
    """``--mint-xai`` / ``--revoke-xai``: the node's capped child (xlii/node_keys.py).
    The secret is shown once, so only a person at the desk may ask."""
    from rich.markup import escape

    from xlii.bootstrap import BootstrapError
    from xlii.node_keys import (
        CHILD_EXPIRE_DAYS,
        ChildKeyError,
        child_records,
        handoff_lines,
        mint_child,
        revoke_child,
    )

    mint = bool(getattr(args, "mint_xai", False))
    revoke = bool(getattr(args, "revoke_xai", False))
    swap = bool(getattr(args, "swap_xai", False))
    if mint + revoke + swap > 1:
        console.print("[red]node setup:[/red] one of --mint-xai, --revoke-xai, --swap-xai")
        return 1
    if not owner_present(console):
        console.print("[red]node setup:[/red] a node's key is minted or revoked by the owner "
                      "at the desk (a terminal) — not a seat, a job or the phone")
        return 1
    if swap:
        return _swap_key(cfg, name, args)
    try:
        if revoke:
            have = child_records(cfg).get(name)
            if not have:
                raise ChildKeyError(f"{name} has no child on record — nothing to revoke")
            if not confirm(f"revoke {have.get('name')} on xAI — {name} goes dark on the brain? [y/N] "):
                console.print("[dim]cancelled[/dim]")
                return 0
            revoke_child(cfg, name)
            console.print(f"[green]✓[/green] revoked {escape(str(have.get('name')))} — "
                          f"{name} has no brain key until the next --mint-xai")
            return 0
        days = int(getattr(args, "xai_expire_days", 0) or 0) or CHILD_EXPIRE_DAYS
        child = mint_child(cfg, name, expire_days=days)
    except (BootstrapError, ChildKeyError) as e:
        console.print(f"[red]node setup:[/red] {escape(str(e))}")
        return 1
    for line in handoff_lines(child):
        console.print(line, markup=False, highlight=False, soft_wrap=True)
    return 0


def swap_over_remote(cfg: GlobalConfig, name: str, *, expire_days: int = 0):
    """Run node_keys.swap_child over the node's own remote: one connection,
    the probe first (which xlii its services start), then the swap. Shared by
    ``node setup --swap-xai`` and doctor's ``node_key_swap``. Raises
    ChildKeyError / BootstrapError; returns the SwapResult."""
    from xlii.node_install import InstallError, probe
    from xlii.node_keys import CHILD_EXPIRE_DAYS, ChildKeyError, swap_child
    from xlii.remotefs import manager

    remote = str(((cfg.fabric_nodes or {}).get(name) or {}).get("remote") or "")
    if not remote:
        raise ChildKeyError(f"{name} is not a roster node with a remote (xlii fabric nodes) — a swap sends "
                            "the key over that remote")
    try:
        conn = manager.get(remote)
    except (OSError, FileNotFoundError, ValueError) as e:
        raise ChildKeyError(f"{name} does not answer over remote {remote} ({type(e).__name__}) — nothing "
                            "was minted") from None
    try:
        try:
            p = probe(conn.run)
        except InstallError as e:
            raise ChildKeyError(f"{name}: {e} — nothing was minted") from None
        return swap_child(cfg, name, run=conn.run, service_path=p.service_path,
                          expire_days=expire_days or CHILD_EXPIRE_DAYS)
    finally:
        manager.close(remote)


def _swap_key(cfg: GlobalConfig, name: str, args: argparse.Namespace) -> int:
    """``--swap-xai``: a new child into the node's vault over its remote, the
    old one revoked once the node answers on the new (node_keys.swap_child).
    The key is never shown."""
    from rich.markup import escape

    from xlii.bootstrap import BootstrapError
    from xlii.node_keys import ChildKeyError

    if not confirm(f"swap {name}'s xAI key: mint a new capped child, send it into {name}'s vault over its "
                   "remote, test it there, then revoke the old one? [y/N] "):
        console.print("[dim]cancelled[/dim]")
        return 0
    try:
        done = swap_over_remote(cfg, name, expire_days=int(getattr(args, "xai_expire_days", 0) or 0))
    except (BootstrapError, ChildKeyError) as e:
        console.print(f"[red]node setup:[/red] {escape(str(e))}")
        return 1
    for step in done.steps:
        console.print(f"  {step}", markup=False, highlight=False, soft_wrap=True)
    console.print("[green]✓[/green] swapped" if done.revoked_old or done.node_class == "ok"
                  else "[yellow]the new key is in place; read the last line above[/yellow]")
    return 0


def cmd_node_install(args: argparse.Namespace) -> int:
    """``xlii node install <name>`` (proposals/node-install.md N0)."""
    from xlii.node_install import InstallError, build_into_temp, install, owner_present

    if not owner_present(console):
        console.print("[red]node install:[/red] the owner runs this at the desk (a terminal) — "
                      "not a seat, a job or the phone")
        return 1
    cfg = GlobalConfig.load()
    name = (args.name or "").strip().lower()
    if not is_limb_name(name):
        console.print(f"[red]node install:[/red] limbs are node1, node2, … — next free is "
                      f"[cyan]{next_node_name(cfg)}[/cyan]")
        return 1
    rostered = name in (cfg.fabric_nodes or {})
    remote = (args.remote or "").strip() or str(((cfg.fabric_nodes or {}).get(name) or {}).get("remote") or "")
    if not remote:
        console.print(f"[red]node install:[/red] which remote reaches {name}? --remote <name> "
                      "(an sftp:// remote: xlii remote add …)")
        return 1
    from xlii.console_prompt import request_line
    from xlii.remotefs import manager

    def confirm(what: str) -> bool:
        return (request_line(console, f"{what}? [y/N]") or "").strip().lower() in ("y", "yes")

    def wire() -> bool:
        return cmd_node_setup(argparse.Namespace(name=name, remote=remote, journal="", gig="",
                                                 mint_xai=False, revoke_xai=False, new_key=False)) == 0

    tmp = None
    try:
        console.print("[dim]node install: building the wheel from this checkout…[/dim]")
        wheel, tmp = build_into_temp()
        conn = manager.get(remote)
        try:
            status = install(name, remote, conn=conn, confirm=confirm, out=lambda s: console.print(s, markup=False),
                             wheel=wheel, rostered=rostered, dry_run=args.dry_run, wire=wire)
        finally:
            manager.close(remote)
    except (InstallError, OSError) as e:
        console.print(f"[red]node install:[/red] {e}", markup=False)
        return 1
    finally:
        if tmp is not None:
            tmp.cleanup()
    words = {"dry-run": "dry run — nothing changed on the box", "declined": "stopped — you said no",
             "unchanged": "the box already runs this wheel — nothing to do", "installed": "done"}
    console.print(f"node install: {words[status]}")
    return 0


def register(sub) -> None:
    p = sub.add_parser(
        "node",
        help="Stamp a fabric node: mint JIDs, roster it, print the Face recipe.",
    )
    nsub = p.add_subparsers(dest="node_cmd", required=True)
    p_setup = nsub.add_parser(
        "setup",
        help="Mint daemon + Face JIDs for a named limb and roster it when --remote is set.",
    )
    p_setup.add_argument(
        "name", nargs="?", default="",
        help="Limb name (node1, node2, …). Default: next free nodeN. With --mint-xai / --revoke-xai, "
             "a rostered node's own name works too (xlii fabric nodes).",
    )
    p_setup.add_argument("--remote", default="", help="Existing xlii remote name that reaches this box")
    p_setup.add_argument("--key-path", default="", dest="key_path", help="SSH key path (existing)")
    p_setup.add_argument("--new-key", action="store_true", help="Generate a dedicated SSH key (option)")
    p_setup.add_argument("--gig", default="", help="jobs.gig larynx name on the box")
    p_setup.add_argument(
        "--mint-xai", action="store_true",
        help="Mint this node's capped xAI chat key with the throne's management key; "
             "shown once, carried by you to the node (xlii keys add there).",
    )
    p_setup.add_argument(
        "--swap-xai", action="store_true",
        help="Give a roster node a new xAI child without the key ever being shown: minted here, sent "
             "into the node's own vault over its remote, tested there, and the old child revoked "
             "once the node answers on the new one.",
    )
    p_setup.add_argument(
        "--revoke-xai", action="store_true",
        help="Delete this node's child key on xAI: the node goes dark on the brain.",
    )
    p_setup.add_argument(
        "--anthropic-key-id", default=None, dest="anthropic_key_id", metavar="ID",
        help="Record the id (apikey_…, from the Console's API keys page) of the Anthropic key this "
             "roster node holds, so `xlii dark <node> --cut` can set it inactive. The id only, "
             "never the key.",
    )
    p_setup.add_argument(
        "--forget-anthropic-key", action="store_true", dest="forget_anthropic_key",
        help="Forget the recorded Anthropic key id for this node.",
    )
    p_setup.add_argument(
        "--xai-expire-days", type=int, default=0, dest="xai_expire_days",
        help="The child key's expiry in days (default: 90).",
    )
    p_setup.add_argument(
        "--journal", default="",
        help="Mojo nickname to stamp on the limb (default: this throne's /name).",
    )
    p_setup.set_defaults(func=cmd_node_setup)
    p_install = nsub.add_parser(
        "install",
        help="Install this throne's xlii on a node over its SSH remote (probe, plan, copy, pipx).",
    )
    p_install.add_argument("name", help="Limb name (node1, node2, …).")
    p_install.add_argument("--remote", default="", help="The sftp:// remote that reaches it (default: its roster entry).")
    p_install.add_argument("--dry-run", action="store_true", help="Probe and print the plan; change nothing.")
    p_install.set_defaults(func=cmd_node_install)
