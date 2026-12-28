"""Vault credential management (`xlii auth`)."""

from __future__ import annotations

import argparse

from xlii.ui import console


def _read_hidden(prompt: str, *, face_door: bool = True) -> "str | None":
    """One value from a terminal with the input hidden; None (and a printed
    reason) when there is no terminal, the read was aborted, or it was empty."""
    import getpass

    from xlii.console_prompt import stdin_is_tty

    if not stdin_is_tty():
        # the face's `!` shell and pipes have no terminal: getpass would warn that the
        # value may be echoed, then read nothing — say what to do instead
        door = (", or store the key from the keys panel in the face (keys://), where a card "
                "with a key form takes it" if face_door else "")
        console.print("[red]this needs a terminal: it asks for the value with the input "
                      f"hidden.[/red] Run it in a terminal window{door}.")
        return None
    try:
        value = getpass.getpass(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        console.print("\n[dim]aborted[/dim]")
        return None
    if not value:
        console.print("[red]empty value — nothing stored[/red]")
        return None
    return value


def _say_store(stored: bool, lines: "list[str]") -> None:
    """Print what a checked store said (the management key's, a provider
    key's): the first line carries the mark, the rest follow plain."""
    mark = "[green]✓[/green]" if stored else "[red]✗[/red]"
    for i, line in enumerate(lines):
        console.print(f"{mark if i == 0 else ' '} ", end="")
        console.print(line, markup=False, highlight=False)


def cmd_auth_mgmt(args: argparse.Namespace) -> int:
    """`xlii auth mgmt [set|clear|status]` — the xAI management key's vault slot.

    ``set`` reads it hidden, asks xAI about it, and stores it in the reserved
    ``xlii:xai`` namespace (no plugin card can name it) only when xAI accepts
    it; ``clear`` removes it; ``status`` (the default) says where the key
    resolves from, how long it is and its last four characters — never its
    value."""
    from xlii.vault import (
        MGMT_ENV,
        MGMT_STORE_CMD,
        MGMT_VAULT_NS,
        VaultError,
        clear_management_key,
        management_key,
    )

    what = getattr(args, "mgmt_action", None) or "status"
    if what == "set":
        value = _read_hidden(f"xAI management key (stored in vault {MGMT_VAULT_NS}): ",
                             face_door=False)
        if value is None:
            return 1
        from xlii.bootstrap import store_management_key_checked

        try:
            stored, lines = store_management_key_checked(value)
        except (VaultError, ValueError) as e:
            console.print(f"[red]vault unavailable: {e}[/red]")
            return 1
        _say_store(stored, lines)
        if not stored:
            return 1
        if management_key().in_env:
            console.print(f"[yellow]{MGMT_ENV} is still exported[/yellow] — remove the export "
                          "from your shell rc (~/.bashrc, ~/.zshrc) so child processes stop "
                          "inheriting it; the vault copy wins either way.")
        return 0
    if what == "clear":
        try:
            removed = clear_management_key()
        except VaultError as e:
            console.print(f"[red]vault unavailable: {e}[/red]")
            return 1
        if removed:
            console.print("[green]✓[/green] removed the management key from the vault")
            if management_key().in_env:
                console.print(f"[dim]{MGMT_ENV} is still exported — xlii reads it from the "
                              "environment now[/dim]")
            return 0
        console.print("[dim]no management key in the vault — nothing removed[/dim]")
        return 1
    mk = management_key()
    if mk.value:
        from xlii.bootstrap import id_shaped, value_shape

        console.print(f"management key: {mk.label()}")
        console.print(f"  {value_shape(mk.value)}", markup=False, highlight=False)
        if id_shaped(mk.value):
            console.print("  [yellow]that is the shape of an id, not of a management key: xAI will "
                          f"refuse it.[/yellow] Store the key itself: [cyan]{MGMT_STORE_CMD}[/cyan]")
        console.print("  [dim]what xAI says about it, and the team it belongs to: xlii team show[/dim]")
        return 0
    console.print(f"management key: unset — store it: [cyan]{MGMT_STORE_CMD}[/cyan]")
    if mk.vault_error:
        console.print(f"[dim]vault unreadable: {mk.vault_error}[/dim]")
    return 1


def cmd_auth_google(args: argparse.Namespace, *, open_url=None) -> int:
    """`xlii auth google drive|gmail|calendar|status` — one Google card's own
    sign-in (proposals/google-ecosphere.md §5.3): the scopes printed first,
    then Google's consent page; ``--disconnect`` forgets that card's grant."""
    from rich.markup import escape

    from xlii import google_oauth as go

    card = getattr(args, "card", "status")
    if card == "status":
        for name in go.COMPARTMENTS:
            console.print(escape(go.status(name)))
        if go.is_connected("drive_files"):
            from xlii.storage_drive import account_line

            console.print(escape("  " + account_line()))
        return 0
    try:
        if getattr(args, "disconnect", False):
            console.print(escape(go.disconnect(card)))
            return 0
        extra = ("events",) if getattr(args, "events", False) else ()
        console.print(escape(go.connect(card, extra=extra, open_url=open_url,
                                        say=lambda s: console.print(escape(s)))))
        if go.compartment(card).name == "drive_files":
            from xlii.storage_drive import account_line

            console.print(escape(account_line()))
        return 0
    except go.GoogleAuthError as e:
        console.print(f"[red]google {escape(card)}:[/red] {escape(str(e))}")
        return 1


def cmd_auth_x(args: argparse.Namespace, *, open_url=None) -> int:
    """`xlii auth x [status] [--post] [--port N] [--disconnect]` — the x
    card's sign-in on the owner's own X account (proposals/x-signin.md): the
    scopes and the exact callback printed first, then X's consent page."""
    from rich.markup import escape

    from xlii import x_oauth as xo

    if getattr(args, "x_action", "connect") == "status":
        console.print(escape(xo.status()))
        return 0
    try:
        if getattr(args, "disconnect", False):
            console.print(escape(xo.disconnect()))
            return 0
        extra = ("post",) if getattr(args, "post", False) else ()
        console.print(escape(xo.connect(extra=extra, port=int(getattr(args, "port", xo.DEFAULT_PORT))
                                        , open_url=open_url, say=lambda s: console.print(escape(s)))))
        return 0
    except xo.XAuthError as e:
        console.print(f"[red]x:[/red] {escape(str(e))}")
        return 1


def cmd_auth(args: argparse.Namespace) -> int:
    """Manage plugin credentials in the encrypted vault (set/list/clear).

    Values are read via getpass (never argv, never echoed) and only ever
    stored encrypted. `list` shows names, never values.
    """
    from xlii.vault import MGMT_ENV, MGMT_STORE_CMD, Vault, VaultError

    if args.auth_action == "mgmt":
        return cmd_auth_mgmt(args)
    if args.auth_action == "google":
        return cmd_auth_google(args)
    if args.auth_action == "x":
        return cmd_auth_x(args)
    if args.auth_action == "set" and args.env_var == MGMT_ENV:
        # its own reserved slot — under a plugin id a card declaring the var
        # would be handed the privileged key
        console.print(f"[red]the management key has its own vault slot[/red] — run "
                      f"[cyan]{MGMT_STORE_CMD}[/cyan]")
        return 1

    try:
        vault = Vault.unlock(create_if_missing=(args.auth_action == "set"))
    except VaultError as e:
        console.print(f"[red]vault unavailable: {e}[/red]")
        return 1

    if args.auth_action == "set":
        value = _read_hidden(f"value for {args.env_var} ({args.plugin_id}): ")
        if value is None:
            return 1
        from xlii.chat_backend import GIG_VAULT_NS

        if args.plugin_id == GIG_VAULT_NS:
            # a provider's key: its provider is asked before the vault is written
            from xlii.key_slots import store_gig_key_checked

            try:
                stored, lines = store_gig_key_checked(args.env_var, value)
            except (VaultError, ValueError) as e:
                console.print(f"[red]vault unavailable: {e}[/red]")
                return 1
            _say_store(stored, lines)
            return 0 if stored else 1
        from xlii.bootstrap import value_shape

        vault.set(args.plugin_id, args.env_var, value)
        console.print(f"[green]✓[/green] stored [cyan]{args.env_var}[/cyan] for plugin [cyan]{args.plugin_id}[/cyan]")
        # a hidden prompt shows nothing: say what arrived (its length; never a password's characters)
        console.print(f"  {value_shape(value, tail=False)}", markup=False, highlight=False)
        return 0

    if args.auth_action == "list":
        plugins = vault.list_plugins()
        if not plugins:
            console.print("[dim](vault is empty — add with `xlii auth set <plugin-id> <ENV_VAR>`)[/dim]")
            return 0
        for pid in plugins:
            names = ", ".join(vault.list_keys(pid))
            console.print(f"  [cyan]{pid}[/cyan]: {names}")
        return 0

    if args.auth_action == "clear":
        removed = vault.unset(args.plugin_id, args.env_var)
        if removed:
            what = args.env_var or "all credentials"
            console.print(f"[green]✓[/green] cleared {what} for [cyan]{args.plugin_id}[/cyan]")
            return 0
        console.print("[dim]nothing matched — see `xlii auth list`[/dim]")
        return 1

    return 1
