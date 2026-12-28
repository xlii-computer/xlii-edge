"""Cloudflare for the stack seat (proposals/stack.md S3), through ``wrangler``.

Wrangler 4.x nests its commands two and three deep (``d1 execute``,
``kv key put``, ``r2 bucket cors set``), so a call is sorted by its verb, the
first word of its command path that names an action, after the special paths:
every secret written (``secret put``, ``pages secret``, ``versions secret``,
``secrets-store``), SQL (``d1 execute``), a whole database out (``d1
export``), a credential uploaded (``cert upload``, ``hyperdrive create``) and
a shell in a container are destroy; reading a stored value out (``kv key
get``, ``r2 object get``) is a change, as AWS's ``s3 cp`` is. Logins, local
servers, long-running streams and tunnels (``login``, ``auth``, ``dev``,
``tail``, ``tunnel run``) are refused. The card is ``cloudflare`` (vault
namespace too); the token is one of the house's own, narrowed to the job; the
owner's ``wrangler login`` and ``CLOUDFLARE_*`` variables never reach the
child."""

from __future__ import annotations

import re
from typing import Mapping

from xlii.stack_cli import CHANGE, DESTROY, READ, Call, Provider, StackRefused

TOKEN = "CLOUDFLARE_API_TOKEN"
ACCOUNT = "CLOUDFLARE_ACCOUNT_ID"

_READ_VERBS = {"list", "info", "get", "view", "describe", "status", "insights", "list-vectors", "get-vectors",
               "query", "list-metadata-index", "whoami", "models", "settings"}
_DESTROY_VERBS = {"delete", "terminate", "purge", "remove", "delete-vectors", "delete-metadata-index", "disable"}
_CHANGE_VERBS = {"create", "update", "put", "deploy", "upload", "add", "rename", "apply", "enable", "trigger",
                 "send-event", "restart", "pause", "resume", "pause-delivery", "resume-delivery", "insert",
                 "upsert", "rollback", "preview", "duplicate", "download", "set", "configure", "restore",
                 "credentials", "bulk"}
_VERBS = _READ_VERBS | _DESTROY_VERBS | _CHANGE_VERBS

# paths whose tier is not their verb's
_SPECIAL: dict[tuple[str, ...], str] = {
    # a secret written, read or removed: power
    ("secret", "put"): DESTROY, ("secret", "bulk"): DESTROY, ("secret", "delete"): DESTROY,
    ("pages", "secret", "put"): DESTROY, ("pages", "secret", "bulk"): DESTROY,
    ("pages", "secret", "delete"): DESTROY,
    ("versions", "secret", "put"): DESTROY, ("versions", "secret", "bulk"): DESTROY,
    ("versions", "secret", "delete"): DESTROY,
    # SQL can write anything; an export is the whole database out; a restore overwrites it
    ("d1", "execute"): DESTROY, ("d1", "export"): DESTROY, ("d1", "time-travel", "restore"): DESTROY,
    ("d1", "time-travel", "info"): READ,
    # a credential or a connection string with a password in it
    ("hyperdrive", "create"): DESTROY, ("hyperdrive", "update"): DESTROY, ("hyperdrive", "planetscale"): DESTROY,
    ("cert", "upload"): DESTROY, ("mtls-certificate", "upload"): DESTROY,
    ("containers", "registries", "configure"): DESTROY, ("containers", "registries", "credentials"): DESTROY,
    # a shell in a container
    ("containers", "ssh"): DESTROY,
    # a stored value out: a change, as AWS's s3 cp
    ("kv", "key", "get"): CHANGE, ("kv", "bulk", "get"): CHANGE, ("r2", "object", "get"): CHANGE,
    ("kv", "bulk", "delete"): DESTROY,
}
_SECRET_GROUPS = {"secrets-store"}       # anything there but a list is power
# logins, local servers and builds, long-running streams, files written here
_REFUSED: set[tuple[str, ...]] = {
    ("login",), ("logout",), ("auth",), ("dev",), ("init",), ("setup",), ("docs",), ("complete",), ("tail",),
    ("types",), ("pages", "dev"), ("pages", "functions"), ("tunnel", "run"), ("tunnel", "quick-start"),
    ("containers", "build"), ("containers", "push"), ("d1", "migrations", "create"),
}
# flags that switch the identity or the folder, or load files of secrets
_REFUSED_FLAGS = {"--profile", "--cwd", "--env-file", "--install-skills"}
_WORD = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


def _path(words: list[str]) -> tuple[str, ...]:
    """The command path: the leading lowercase words, up to the first flag."""
    out: list[str] = []
    for w in words:
        if w.startswith("-") or not _WORD.match(w):
            break
        out.append(w)
    return tuple(out)


def tier_of(path: tuple[str, ...]) -> tuple[str, str]:
    """``(tier, verb)`` for a command path."""
    for n in (3, 2):
        tier = _SPECIAL.get(path[:n]) if len(path) >= n else None
        if tier is not None:
            return tier, path[n - 1]
    verb = next((w for w in path if w in _VERBS), path[0] if path else "")
    if path and path[0] in _SECRET_GROUPS and verb != "list":
        return DESTROY, verb
    if verb in _READ_VERBS:
        return READ, verb
    if verb in _DESTROY_VERBS:
        return DESTROY, verb
    return CHANGE, verb


def parse_words(words: list[str]) -> Call:
    path = _path(words)
    if not path:
        raise StackRefused("name a command: `whoami`, `d1 list`, `kv namespace list`")
    for n in (3, 2, 1):
        if len(path) >= n and path[:n] in _REFUSED:
            raise StackRefused(f"`wrangler {' '.join(path[:n])}` is a login, a local server, a stream or a "
                               "file written here — never the seat's")
    for arg in words[len(path):]:
        flag = arg.split("=", 1)[0]
        if flag in _REFUSED_FLAGS:
            raise StackRefused(f"{flag} is never the call's")
    tier, verb = tier_of(path)
    return Call("cloudflare", tuple(words), tier, verb, " ".join(path[:4]))


def key_env(secrets: Mapping[str, str]) -> dict[str, str]:
    token = str(secrets.get(TOKEN) or "").strip()
    if not token:
        raise StackRefused("no Cloudflare token in the vault — run the card's set: /plugin call cloudflare.set "
                           "(an API token from dash.cloudflare.com → My Profile → API Tokens)")
    env = {TOKEN: token}
    account = str(secrets.get(ACCOUNT) or "").strip()
    if account:
        env[ACCOUNT] = account
    return env


CLOUDFLARE = Provider(
    name="cloudflare",
    binary="wrangler",
    parse=parse_words,
    key_env=key_env,
    drop_prefixes=("CLOUDFLARE_", "CF_", "WRANGLER_"),
    fixed_env={"WRANGLER_SEND_METRICS": "false"},
    install_hint="npm install -g wrangler",
)
