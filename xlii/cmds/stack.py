"""``xlii stack`` — the owner's side of the stack cards (proposals/stack.md S1).

``status`` says which CLIs are installed, which keys the house holds, and —
for AWS — who the key is. ``destroy`` is the only door for a destroy-tier call
(terminate, delete, revoke, stop, a credential, a permission, a shell): a
terminal, the admin secret asked fresh, then the operation typed back — the
gate ``destroy-all`` uses. A seat never reaches it."""

from __future__ import annotations

import argparse
from typing import Any, Optional

from xlii.ui import console


def destroy_gate(con: Any, operation: str) -> Optional[str]:
    """None when a person at this terminal proved it (the admin secret, fresh)
    and typed *operation* back; else why not."""
    from xlii.console_prompt import stdio_is_tty
    from xlii.human_gate import confirm_typed_phrase, is_foreground_console, verify_fresh_admin

    if not (stdio_is_tty() and is_foreground_console(con)):
        return "a destroy-tier call runs only from the owner's own terminal"
    if not verify_fresh_admin(con):
        return "admin secret wrong or not set (set it with /admin set-key in a session)"
    if not confirm_typed_phrase(con, operation, prompt=f"Type {operation!r} to run it"):
        return "the operation was not typed back; nothing ran"
    return None


def split_cli(line: str) -> tuple[str, str, str]:
    """``"aws ec2 terminate-instances …"`` → ``("aws", "", "ec2 terminate-instances …")``;
    ``"github@sample-org pr merge 4 …"`` → ``("github", "sample-org", "pr merge 4 …")``."""
    head, _, rest = str(line or "").strip().partition(" ")
    cli, _, account = head.lower().partition("@")
    return cli, account, rest.strip()


def cmd_stack_destroy(args: argparse.Namespace) -> int:
    from xlii.stack_cli import DESTROY, StackRefused, audit, parse, pick_account, provider, run

    cli, account, rest = split_cli(args.call)
    try:
        prov = provider(cli)
        call = parse(rest, prov)
        chosen = pick_account(call, prov, account)
    except StackRefused as e:
        console.print(f"xlii stack: {e}")
        return 1
    whose = f"{cli}@{chosen}" if chosen else f"{cli} (default key)"
    from rich.markup import escape

    console.print(f"[bold]{call.tier}[/bold] on {escape(whose)}: {escape(call.line())}", highlight=False)
    why = destroy_gate(console, call.operation)
    if why:
        audit(call, cli=cli, door=DESTROY, by="owner", verdict=f"refused: {why}", account=chosen)
        console.print(f"xlii stack: {why}")
        return 1
    code, out, err = run(rest, prov, door=DESTROY, by="owner", account=chosen)
    if out:
        console.print(out, markup=False, highlight=False)
    if err:
        console.print(err, markup=False, highlight=False)
    return code


def cmd_stack_status(_args: argparse.Namespace) -> int:
    import shutil

    from xlii.stack_aws import DEFAULT_REGION, KEY_ID, REGION
    from xlii.stack_cli import READ, accounts, providers, run, vault_secrets

    code = 0
    for name, prov in sorted(providers().items()):
        where = shutil.which(prov.binary) or f"not installed ({prov.install_hint})"
        console.print(f"[bold]{name}[/bold]: {where}")
        for account in ("", *accounts(name)):
            secrets = vault_secrets(f"{name}@{account}" if account else name)
            label = f"account {account}" if account else "default"
            if not secrets:
                if not account:
                    console.print(f"  default: none — /plugin call {name}.set")
                continue
            if name == "aws":
                key_id = str(secrets.get(KEY_ID) or "")
                console.print(f"  {label}: key …{key_id[-4:]} · region: {secrets.get(REGION) or DEFAULT_REGION}",
                              markup=False, highlight=False)
                rc, out, err = run("sts get-caller-identity", prov, door=READ, by="owner", account=account)
                console.print(out.strip() if rc == 0 else f"  AWS says: {err or 'no answer'}",
                              markup=False, highlight=False)
                code = code or rc
            else:
                console.print(f"  {label}: key held", markup=False, highlight=False)
    return code


def register(sub) -> None:
    p = sub.add_parser("stack", help="The stack cards' owner side: status, and the destroy-tier door.")
    ssub = p.add_subparsers(dest="stack_cmd", required=True)
    s = ssub.add_parser("status", help="Each stack CLI: installed, the key held, and who AWS says the key is.")
    s.set_defaults(func=cmd_stack_status)
    d = ssub.add_parser("destroy", help="Run one destroy-tier call: admin secret, then the operation typed back.")
    d.add_argument("call", help='The CLI (cli@account for a named one) and the call, quoted: '
                                '"aws ec2 terminate-instances --instance-ids i-0abc"')
    d.set_defaults(func=cmd_stack_destroy)
