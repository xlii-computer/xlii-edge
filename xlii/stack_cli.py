"""The stack seat's hands: other people's stacks through their own CLIs, every
call sorted by code (proposals/stack.md S1).

One CLI per card (``aws``, ``supabase``, Cloudflare's ``wrangler`` and
GitHub's ``gh``), one :class:`Provider` per CLI holding what differs: how
a line parses, which tier each call is, the key's names. What is shared lives
here, so every CLI gets the same three doors:

* **read** reports and changes nothing; it runs at once.
* **change** alters state and can be undone; the card's ``change`` action is a
  plan, so it runs only on the owner's ``/play`` line (typed, or approved on
  the face).
* **destroy** loses data, cuts access, or hands out power (a credential, a
  permission, a shell, a copy of a whole database). It runs only from the
  owner's own terminal, ``xlii stack destroy``, after the admin secret and the
  operation typed back.

A call a provider's table does not know is **change**: it fails closed. The
key is the house's own, from the vault under the card's namespace; the owner's
own CLI setup (``~/.aws``, a ``gh auth`` login, …) never reaches the child.

A card can hold several keys (S5): the default under ``<card>``, and named
accounts under ``<card>@<account>`` (``/plugin call github.set
account=sample-org``). A call names its account, or the provider picks one from
the call itself (gh's ``-R owner/repo``) when that account is held, else the
default runs it.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

READ = "read"
CHANGE = "change"
DESTROY = "destroy"
_RANK = {READ: 0, CHANGE: 1, DESTROY: 2}

OUTPUT_CAP = 16_000
TIMEOUT_S = 120.0
_SECRETISH = re.compile(r"(?i)(secret|password|passwd|token|private|credential|auth-code|key-material)")


class StackRefused(ValueError):
    """The line is refused before anything runs; the message says why."""


@dataclass(frozen=True)
class Call:
    cli: str                  # the provider's name: aws
    words: tuple[str, ...]    # everything after the binary: ec2 describe-instances --max-items 5
    tier: str
    operation: str            # what the owner types back for a destroy: terminate-instances
    label: str                # how a refusal names it: ec2 terminate-instances
    note: str = ""            # what the owner's line adds: a billed CI run

    def line(self) -> str:
        return " ".join(shlex.quote(w) for w in self.words)


@dataclass(frozen=True)
class Provider:
    name: str                                         # the card id and the vault namespace
    binary: str                                       # the program on PATH
    parse: Callable[[list[str]], Call]                # words after the binary → a Call, or StackRefused
    key_env: Callable[[Mapping[str, str]], dict[str, str]]  # vault values → the child's key variables
    drop_prefixes: tuple[str, ...]                    # the owner's own variables to drop (AWS_)
    fixed_env: Mapping[str, str] = field(default_factory=dict)  # always set (no pager, no prompt …)
    extra_argv: tuple[str, ...] = ()                  # always appended (--output json)
    install_hint: str = ""
    cwd: Optional[str] = None                         # where the child runs (gh: no clone there)
    account_of: Optional[Callable[[Call], str]] = None  # the account a call names by itself (gh: -R owner)


def split(command: str, provider: Provider) -> list[str]:
    """The words of a line, a leading program name dropped."""
    try:
        words = shlex.split(str(command or "").strip())
    except ValueError as e:
        raise StackRefused(f"the command does not parse: {e}") from None
    if words and words[0] == provider.binary:
        words = words[1:]
    return words


def parse(command: str, provider: Provider) -> Call:
    return provider.parse(split(command, provider))


def allowed(call: Call, door: str, account: str = "") -> str:
    """'' when *door* (read · change · destroy) may run *call*; else the line
    that names the right door (and the account, when one is named)."""
    if _RANK[call.tier] <= _RANK[door]:
        return ""
    if call.tier == CHANGE:
        also = f" ({call.note})" if call.note else ""
        named = f" account={account}" if account else ""
        return (f"`{call.label}` changes your {call.cli} account{also} — the owner's line: "
                f"/play {call.cli} change{named} command={shlex.quote(call.line())}")
    cli = f"{call.cli}@{account}" if account else call.cli
    return (f"`{call.label}` is destroy-tier — only the owner runs it, from their own terminal: "
            f"xlii stack destroy {shlex.quote(cli + ' ' + call.line())}")


def child_env(provider: Provider, secrets: Mapping[str, str],
              base: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    """The child's environment: xlii's secrets scrubbed, the owner's own
    variables for this CLI dropped, then the house's key and the provider's
    fixed settings. Refused without a key (``key_env`` raises)."""
    from xlii.child_env import scrub_child_env

    keys = provider.key_env(secrets)
    env = {k: v for k, v in scrub_child_env(base).items()
           if not k.upper().startswith(provider.drop_prefixes)}
    env.update(keys)
    env.update(provider.fixed_env)
    return env


def redacted(words: tuple[str, ...]) -> list[str]:
    """The words for the audit: a value after a secret-looking flag, or a
    ``--flag=value`` with a secret-looking name, becomes ``[redacted]``."""
    out: list[str] = []
    hide = False
    for word in words:
        if hide:
            out.append("[redacted]")
            hide = False
            continue
        flag, eq, _value = word.partition("=")
        if flag.startswith("-") and _SECRETISH.search(flag):
            if eq:
                out.append(f"{flag}=[redacted]")
            else:
                out.append(flag)
                hide = True
            continue
        out.append(word)
    return out


def audit_path() -> Path:
    from xlii.project_paths import xlii_user_root

    return xlii_user_root() / "stack-audit.jsonl"


def audit(call: Optional[Call], *, cli: str, door: str, by: str, verdict: str, code: Optional[int] = None,
          command: str = "", account: str = "") -> None:
    """One line per call or refusal — the CLI, tier, the redacted words, who
    asked, the verdict. A record, never a gate."""
    row: dict[str, Any] = {"ts": datetime.now(timezone.utc).isoformat(), "cli": cli, "door": door,
                           "by": by or "", "verdict": verdict}
    if call is not None:
        row.update(tier=call.tier, operation=call.label, words=redacted(call.words))
    else:
        row["command"] = command[:200]
    if code is not None:
        row["code"] = code
    if account:
        row["account"] = account
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError:
        pass  # the audit line is a record, not a gate


def vault_secrets(namespace: str) -> dict[str, str]:
    """The house's key for one CLI from the vault; ``{}`` without one."""
    try:
        from xlii.vault import Vault

        return dict(Vault.unlock(create_if_missing=False).get(namespace))
    except Exception:  # noqa: BLE001 — no vault: no key; key_env says how to set one
        return {}


def accounts(name: str) -> list[str]:
    """The named accounts the vault holds for one CLI (``github@sample-org`` →
    ``sample-org``), sorted; the default slot is not among them."""
    try:
        from xlii.vault import Vault

        held = Vault.unlock(create_if_missing=False).list_plugins()
    except Exception:  # noqa: BLE001 — no vault: no accounts
        return []
    prefix = f"{name}@"
    return sorted(ns[len(prefix):] for ns in held if ns.startswith(prefix))


def pick_account(call: Call, provider: Provider, account: str = "",
                 held: Optional[list[str]] = None) -> str:
    """The account a call runs on: the one named (it must be held), else the
    one the call names by itself when held (gh: ``-R owner/repo``), else ''
    — the default slot. Raises StackRefused for a named account not held."""
    from xlii.plugin_form import account_namespace

    held = accounts(provider.name) if held is None else held
    named = str(account or "").strip().lower()
    if named:
        try:
            account_namespace(provider.name, named)
        except ValueError as e:
            raise StackRefused(str(e)) from None
        if named not in held:
            raise StackRefused(f"no {provider.name} key for account {named!r} — store one: "
                               f"/plugin call {provider.name}.set account={named}"
                               + (f" (held: {', '.join(held)})" if held else ""))
        return named
    implied = (provider.account_of(call) if provider.account_of else "").strip().lower()
    return implied if implied in held else ""


def run(command: str, provider: Provider, *, door: str, by: str = "", account: str = "",
        secrets: Optional[Mapping[str, str]] = None, binary: Optional[str] = None,
        timeout: float = TIMEOUT_S, held: Optional[list[str]] = None) -> tuple[int, str, str]:
    """Run one line through *door* on one account's key (see
    :func:`pick_account`). ``(code, stdout, stderr)``; a refusal is
    ``(1, "", why)`` and nothing runs. Output past :data:`OUTPUT_CAP`
    characters is cut, and says so."""
    cli = provider.name
    try:
        call = parse(command, provider)
        chosen = pick_account(call, provider, account, held)
    except StackRefused as e:
        audit(None, cli=cli, door=door, by=by, verdict=f"refused: {e}", command=command, account=account)
        return 1, "", str(e)
    why = allowed(call, door, chosen)
    if why:
        audit(call, cli=cli, door=door, by=by, verdict="refused: wrong door", account=chosen)
        return 1, "", why
    namespace = f"{cli}@{chosen}" if chosen else cli
    try:
        env = child_env(provider, vault_secrets(namespace) if secrets is None else secrets)
    except StackRefused as e:
        audit(call, cli=cli, door=door, by=by, verdict="refused: no key", account=chosen)
        return 1, "", str(e)
    argv = [binary or provider.binary, *call.words, *provider.extra_argv]
    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, cwd=provider.cwd)
    except FileNotFoundError:
        audit(call, cli=cli, door=door, by=by, verdict="not installed", account=chosen)
        return 1, "", f"{provider.binary} is not installed" + (f" ({provider.install_hint})" if provider.install_hint
                                                              else "")
    except subprocess.TimeoutExpired:
        audit(call, cli=cli, door=door, by=by, verdict="timed out", account=chosen)
        return 1, "", f"{provider.binary} took over {int(timeout)}s; nothing more is known"
    audit(call, cli=cli, door=door, by=by, verdict="ran", code=done.returncode, account=chosen)
    out = done.stdout
    if len(out) > OUTPUT_CAP:
        out = (out[:OUTPUT_CAP] + f"\n… cut at {OUTPUT_CAP} characters of {len(done.stdout)}; "
               "narrow the call (a filter, a limit, a query)")
    return done.returncode, out, done.stderr.strip()[-2000:]


def providers() -> dict[str, Provider]:
    """Every CLI the stack seat drives, by card id."""
    from xlii.stack_aws import AWS
    from xlii.stack_cloudflare import CLOUDFLARE
    from xlii.stack_github import GITHUB
    from xlii.stack_supabase import SUPABASE

    return {p.name: p for p in (AWS, SUPABASE, CLOUDFLARE, GITHUB)}


def provider(name: str) -> Provider:
    found = providers().get((name or "").strip().lower())
    if found is None:
        raise StackRefused(f"no stack CLI named {name!r} (have: {', '.join(sorted(providers()))})")
    return found
