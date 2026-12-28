"""xAI team binding (`xlii team`) — discover, set, and verify team_id."""

from __future__ import annotations

import argparse
import re

from xlii.bootstrap import (
    BootstrapError,
    discover_team_id_from_validation,
    require_management_key,
    set_team_id_in_config,
    team_id_from_validation,
    validate_management_key_meta,
    verify_team_access,
)
from xlii.config import GLOBAL_CONFIG_FILE, GlobalConfig
from xlii.ui import console

_TEAM_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _ensure_config() -> GlobalConfig:
    if not GLOBAL_CONFIG_FILE.exists():
        GlobalConfig.write_template()
        console.print(f"[green]✓[/green] wrote config template at {GLOBAL_CONFIG_FILE}")
    return GlobalConfig.load()


def _print_validation(meta: dict) -> None:
    name = meta.get("name") or "(unnamed)"
    scope = meta.get("scope") or "—"
    scope_id = team_id_from_validation(meta) or "—"
    redacted = meta.get("redactedApiKey") or meta.get("reactedApiKey") or ""
    redacted_note = f"  key={redacted}" if redacted else ""
    console.print(f"[dim]management key[/dim]  {name}  scope={scope}  team={scope_id}{redacted_note}")


def cmd_team(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "show"
    cfg = _ensure_config()

    if action == "show":
        return _team_show(cfg)

    if action == "discover":
        return _team_discover(cfg, force=bool(args.force), verify=bool(args.verify))

    if action == "set":
        return _team_set(cfg, args.team_id, verify=bool(args.verify))

    if action == "verify":
        return _team_verify(cfg)

    console.print(f"[red]unknown action: {action}[/red]")
    return 1


def _team_show(cfg: GlobalConfig) -> int:
    cached = (cfg.team_id or "").strip()
    if cached:
        console.print(f"[bold]team_id[/bold]  {cached}  [dim](cached in config)[/dim]")
    else:
        console.print("[yellow]team_id not set[/yellow]  [dim]run `xlii team discover`[/dim]")

    try:
        mgmt = require_management_key(cfg)
    except BootstrapError as e:
        console.print(f"[dim]{e}[/dim]")
        return 0 if cached else 1

    try:
        meta = validate_management_key_meta(mgmt)
    except BootstrapError as e:
        console.print(f"[red]{e}[/red]")
        return 1

    _print_validation(meta)
    discovered = team_id_from_validation(meta)
    if discovered and discovered != cached:
        console.print(
            f"[yellow]hint[/yellow]  validation reports team [cyan]{discovered}[/cyan] "
            f"— run `xlii team discover` to cache it"
        )
    return 0


def _team_discover(cfg: GlobalConfig, *, force: bool, verify: bool) -> int:
    cached = (cfg.team_id or "").strip()
    if cached and not force:
        console.print(f"[dim]·[/dim] team_id already cached: {cached}")
        console.print("[dim]  re-run with --force to replace from the management key[/dim]")
        return 0

    try:
        mgmt = require_management_key(cfg)
    except BootstrapError as e:
        console.print(f"[red]{e}[/red]")
        return 1

    try:
        meta = validate_management_key_meta(mgmt)
        team_id = discover_team_id_from_validation(mgmt)
    except BootstrapError as e:
        console.print(f"[red]{e}[/red]")
        return 1

    _print_validation(meta)
    if verify:
        try:
            n = verify_team_access(mgmt, team_id)
        except BootstrapError as e:
            console.print(f"[red]team verify failed:[/red] {e}")
            return 1
        console.print(f"[dim]·[/dim] management key can list API keys ({n} on server)")

    path = set_team_id_in_config(team_id)
    console.print(f"[green]✓[/green] team_id cached: [cyan]{team_id}[/cyan]")
    console.print(f"[dim]  saved to {path}[/dim]")
    console.print("[dim]  next: `xlii setup` to mint chat keys[/dim]")
    return 0


def _team_set(cfg: GlobalConfig, team_id: str, *, verify: bool) -> int:
    tid = (team_id or "").strip()
    if not _TEAM_ID_RE.match(tid):
        console.print(
            "[red]team_id must be a UUID[/red] "
            "[dim](console.x.ai → team settings → copy team id)[/dim]"
        )
        return 1

    # saving an id needs no key; only --verify asks xAI, and that needs one
    if verify:
        try:
            mgmt = require_management_key(cfg)
            n = verify_team_access(mgmt, tid)
        except BootstrapError as e:
            console.print(f"[red]team verify failed:[/red] {e}")
            return 1
        console.print(f"[dim]·[/dim] management key can list API keys ({n} on server)")

    was = (cfg.team_id or "").strip()
    path = set_team_id_in_config(tid)
    console.print(f"[green]✓[/green] team_id set: [cyan]{tid}[/cyan]")
    if was and was != tid:
        console.print(f"[dim]  it was {was}[/dim]")
    console.print(f"[dim]  saved to {path}[/dim]")
    return 0


def _team_verify(cfg: GlobalConfig) -> int:
    tid = (cfg.team_id or "").strip()
    if not tid:
        console.print("[red]team_id not set[/red]  [dim]run `xlii team discover` first[/dim]")
        return 1

    try:
        mgmt = require_management_key(cfg)
    except BootstrapError as e:
        console.print(f"[red]{e}[/red]")
        return 1

    try:
        meta = validate_management_key_meta(mgmt)
        n = verify_team_access(mgmt, tid)
    except BootstrapError as e:
        console.print(f"[red]{e}[/red]")
        return 1

    _print_validation(meta)
    console.print(f"[green]✓[/green] team [cyan]{tid}[/cyan] reachable ({n} API key(s) on server)")
    return 0


def cmd_team_interactive(_args: argparse.Namespace) -> int:
    """TTY-friendly default: discover when team_id is missing, else show."""
    cfg = _ensure_config()
    from xlii.console_prompt import stdio_is_tty

    if not (cfg.team_id or "").strip() and stdio_is_tty():
        console.print("[dim]no team_id cached — discovering from management key…[/dim]")
        return _team_discover(cfg, force=False, verify=True)
    return _team_show(cfg)
