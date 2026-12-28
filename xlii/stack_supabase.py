"""Supabase for the stack seat (proposals/stack.md S2).

``<group> <command> [args…]`` (Supabase CLI 2.x) sorted into read · change ·
destroy. A personal access token reaches the whole account and cannot be
narrowed, so this table is strict: a copy of a whole database (``db dump``),
SQL of any kind (``db query``), every key or secret read (``projects
api-keys``, ``gen keys``, ``encryption get-root-key``) and every credential
written (``secrets set``) are destroy. The CLI's own login and local
project/Docker commands are refused — the stack seat manages hosted projects,
by ``--project-ref``. The key is the house's own (vault namespace
``supabase``); the owner's ``SUPABASE_*`` variables never reach the child, and
a database password, when stored, rides the environment, never argv."""

from __future__ import annotations

import re
from typing import Mapping

from xlii.stack_cli import CHANGE, DESTROY, READ, Call, Provider, StackRefused

TOKEN = "SUPABASE_ACCESS_TOKEN"
DB_PASSWORD = "SUPABASE_DB_PASSWORD"

_READ = {
    ("projects", "list"), ("orgs", "list"), ("functions", "list"), ("secrets", "list"),
    ("db", "lint"), ("db", "advisors"), ("db", "schema"), ("migration", "list"),
    ("branches", "list"), ("storage", "ls"), ("backups", "list"), ("domains", "get"),
    ("config", "diff"), ("gen", "types"), ("sso", "list"), ("sso", "show"), ("sso", "info"),
    ("postgres-config", "get"), ("network-bans", "get"), ("network-restrictions", "get"),
    ("ssl-enforcement", "get"), ("vanity-subdomains", "get"), ("vanity-subdomains", "check-availability"),
    ("snippets", "list"), ("snippets", "download"),
}
_DESTROY = {
    # gone, or overwritten
    ("projects", "delete"), ("functions", "delete"), ("secrets", "unset"), ("db", "reset"),
    ("migration", "down"), ("branches", "delete"), ("storage", "rm"), ("backups", "restore"),
    ("domains", "delete"), ("postgres-config", "delete"), ("vanity-subdomains", "delete"),
    ("sso", "remove"), ("network-restrictions", "update"),
    # a whole database out, or SQL that may write anything
    ("db", "dump"), ("db", "query"),
    # a key, a secret or a credential, read or written
    ("projects", "api-keys"), ("secrets", "set"), ("gen", "keys"), ("gen", "signing-key"),
    ("gen", "bearer-jwt"), ("encryption", "get-root-key"), ("encryption", "update-root-key"),
    ("sso", "add"), ("sso", "update"),
}
# the CLI's own login and setup, and local project / Docker work
_REFUSED_GROUPS = {"login", "logout", "link", "unlink", "init", "start", "stop", "status", "bootstrap",
                   "completion", "test", "seed", "telemetry", "issue", "services"}
_REFUSED_COMMANDS = {("db", "start"), ("db", "diff"), ("db", "pull"), ("functions", "serve"),
                     ("functions", "new"), ("migration", "new")}
# flags that move the call to another API, another folder, onto argv secrets, or out to support
_REFUSED_FLAGS = {"--profile", "--workdir", "--debug", "--db-url", "--password", "-p", "--create-ticket",
                  "--wizard", "--network-id", "--log-level"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def tier_of(group: str, command: str) -> str:
    key = (group.lower(), command.lower())
    if key in _DESTROY:
        return DESTROY
    if key in _READ or group == "inspect":            # inspect report / inspect db <query>: reads
        return READ
    return CHANGE


def parse_words(words: list[str]) -> Call:
    if not words:
        raise StackRefused("name a group and a command: `projects list`")
    group = words[0].lower()
    if group == "migrations":
        group = "migration"
    if group in _REFUSED_GROUPS:
        raise StackRefused(f"`supabase {group}` is the CLI's own setup or local work — never the seat's "
                           "(hosted projects only, by --project-ref)")
    if len(words) < 2:
        raise StackRefused(f"name a command after `{group}`: `{group} list`")
    command, args = words[1].lower(), tuple(words[2:])
    if not _NAME.match(group) or not _NAME.match(command):
        raise StackRefused("a group and a command are lowercase words: `projects list`")
    if (group, command) in _REFUSED_COMMANDS:
        raise StackRefused(f"`supabase {group} {command}` runs Docker or writes this folder — never the seat's")
    for arg in args:
        flag = arg.split("=", 1)[0]
        if flag in _REFUSED_FLAGS:
            raise StackRefused(f"{flag} is never the call's (a database password is stored with the card's set)")
        if "postgres://" in arg or "postgresql://" in arg:
            raise StackRefused("a database URL carries a password — store it with the card's set instead")
    return Call("supabase", (group, command, *args), tier_of(group, command), command, f"{group} {command}")


def key_env(secrets: Mapping[str, str]) -> dict[str, str]:
    token = str(secrets.get(TOKEN) or "").strip()
    if not token:
        raise StackRefused("no Supabase token in the vault — run the card's set: /plugin call supabase.set "
                           "(an access token from supabase.com/dashboard/account/tokens)")
    env = {TOKEN: token}
    password = str(secrets.get(DB_PASSWORD) or "").strip()
    if password:
        env[DB_PASSWORD] = password
    return env


SUPABASE = Provider(
    name="supabase",
    binary="supabase",
    parse=parse_words,
    key_env=key_env,
    drop_prefixes=("SUPABASE_",),
    fixed_env={"DO_NOT_TRACK": "1"},
    install_hint="the Supabase CLI, from supabase.com/docs/guides/cli",
)
