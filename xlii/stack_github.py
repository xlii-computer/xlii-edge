"""GitHub for the stack seat (proposals/stack.md S4), through ``gh``.

``<group> <command> [args…]`` (gh 2.x) sorted into read · change · destroy,
and ``gh api`` sorted by its method: GET reads, POST, PATCH and PUT change,
DELETE destroys. A merge is destroy, every one (``pr merge``, the merge
endpoints): gh cannot say a pull request's base before it runs, and a merge
into ``main`` is the owner's "push to main". So are a commit written straight
to a branch (``contents``, ``git/refs``), every secret, key, collaborator,
ruleset, branch protection and webhook, a repository's visibility, and any
GraphQL mutation. ``workflow run``, ``run rerun`` and opening a pull request
are changes that start a billed CI run, and the owner's line says so.

The CLI's own login, aliases, extensions and config are refused, and so is
anything that works on a clone here (``pr checkout``, ``repo clone``,
downloads): the seat names its repository with ``-R owner/repo``. The token is
a fine-grained one of the house's own (vault namespace ``github``); the
owner's ``gh auth login``, config and ``GH_*``/``GITHUB_*`` variables never
reach the child."""

from __future__ import annotations

import os
import re
from typing import Mapping, Optional

from xlii.stack_cli import CHANGE, DESTROY, READ, Call, Provider, StackRefused

TOKEN = "GH_TOKEN"
BILLED = "a billed CI run"

_GROUPS = {"issue", "pr", "repo", "release", "run", "workflow", "gist", "secret", "variable", "label",
           "ruleset", "cache", "org", "project", "ssh-key", "gpg-key", "search", "status", "api"}
# the CLI's own login and setup, a browser, a remote VM, files read or written here
_REFUSED_GROUPS = {"auth", "alias", "config", "extension", "ext", "completion", "browse", "codespace", "cs",
                   "attestation", "help"}
_REFUSED_COMMANDS = {("pr", "checkout"), ("repo", "clone"), ("gist", "clone"), ("repo", "set-default"),
                     ("release", "download"), ("run", "download"), ("run", "watch")}
# a browser, a stream, another host, a clone or a checkout here, a folder pushed, a file read here
_REFUSED_FLAGS = {"--web", "-w", "--watch", "--hostname", "--clone", "--remote", "--checkout", "--source",
                  "--push", "--body-file", "--notes-file", "--env-file", "--input", "--recover"}
# the short forms of a file read here, per group (-F is a typed field in api and workflow run)
_FILE_FLAGS = {"issue": {"-F"}, "pr": {"-F"}, "release": {"-F"}, "secret": {"-f"}, "variable": {"-f"}}

_READ_VERBS = {"list", "view", "get", "status", "diff", "checks", "check", "field-list", "item-list"}
_DESTROY_VERBS = {"delete", "delete-asset", "field-delete", "item-delete", "archive", "transfer"}
_SPECIAL: dict[tuple[str, ...], str] = {
    ("pr", "merge"): DESTROY,                       # every merge: main is the owner's "push to main"
    ("repo", "unarchive"): CHANGE, ("project", "item-archive"): CHANGE,
}
_NOTES = {("workflow", "run"): BILLED, ("run", "rerun"): BILLED, ("pr", "create"): BILLED,
          ("pr", "reopen"): BILLED, ("pr", "ready"): BILLED}

_METHODS = {"GET", "HEAD", "POST", "PATCH", "PUT", "DELETE"}
_FIELD_FLAGS = {"-f", "--raw-field", "-F", "--field"}
_VALUE_FLAGS = _FIELD_FLAGS | {"-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template", "--cache",
                               "-p", "--preview"}
# REST paths where anything but a look is power: who may write, what a key opens, where code lands
_POWER_PATH = re.compile(
    r"(^|/)(secrets|keys|gpg_keys|ssh_signing_keys|collaborators|invitations|rulesets|protection|hooks|"
    r"merges|merge|contents|git/refs|permissions|members|memberships|teams|installations|"
    r"registration-token|remove-token|transfer|authorizations)(/|$)")
_REPO_PATH = re.compile(r"^repos/[^/]+/[^/]+$")    # the repository's own settings: visibility, name, archive
_BILLED_PATH = re.compile(r"(^|/)(dispatches|rerun|rerun-failed-jobs|pulls)(/|$)")
_WORD = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


def _path(words: list[str]) -> tuple[str, ...]:
    """The command path: the leading lowercase words, up to the first flag."""
    out: list[str] = []
    for w in words:
        if w.startswith("-") or not _WORD.match(w):
            break
        out.append(w)
    return tuple(out)


def _flag_value(args: tuple[str, ...], *names: str) -> Optional[str]:
    """The value of the first of *names* (``-X PUT``, ``--method=PUT``, ``-XPUT``)."""
    for i, arg in enumerate(args):
        for name in names:
            if arg == name and i + 1 < len(args):
                return args[i + 1]
            if arg.startswith(name + "="):
                return arg.split("=", 1)[1]
            if len(name) == 2 and arg.startswith(name) and len(arg) > 2:
                return arg[2:]
    return None


def api_tier(args: tuple[str, ...]) -> tuple[str, str, str]:
    """``(tier, operation, note)`` for ``gh api <endpoint> [flags]``."""
    endpoint = ""
    for i, arg in enumerate(args):                  # the first word that is not a flag or a flag's value
        if not arg.startswith("-") and not (i and args[i - 1] in _VALUE_FLAGS):
            endpoint = arg
            break
    if not endpoint:
        raise StackRefused("name an endpoint: `api repos/OWNER/REPO/pulls`")
    fields = any(a in _FIELD_FLAGS or a.startswith(("--raw-field=", "--field="))
                 or (a[:2] in ("-f", "-F") and len(a) > 2) for a in args)
    method = (_flag_value(args, "-X", "--method") or ("POST" if fields else "GET")).upper()
    if method not in _METHODS:
        raise StackRefused(f"{method} is not an HTTP method gh sends")
    path = endpoint.split("?", 1)[0].strip("/")
    if path == "graphql":
        if "mutation" in " ".join(args).lower():
            return DESTROY, "graphql", ""
        return READ, "graphql", ""
    if method in ("GET", "HEAD"):
        return READ, method, ""
    if method == "DELETE" or _POWER_PATH.search(path) or _REPO_PATH.match(path):
        return DESTROY, method, ""
    return CHANGE, method, BILLED if method == "POST" and _BILLED_PATH.search(path) else ""


def tier_of(path: tuple[str, ...], args: tuple[str, ...] = ()) -> tuple[str, str, str]:
    """``(tier, operation, note)`` for a command path and its arguments."""
    if path[:1] == ("api",):
        return api_tier(args)
    tier = _SPECIAL.get(path[:2])
    if tier is not None:
        return tier, path[1], ""
    group = path[0]
    verb = path[1] if len(path) > 1 else group
    note = _NOTES.get(path[:2], "")
    if group in ("secret", "ssh-key", "gpg-key") or path[:2] == ("repo", "deploy-key"):
        last = path[-1]                             # a credential set, added or removed
        return (READ if last == "list" else DESTROY), last, ""
    if path[:2] == ("repo", "edit") and any(a.split("=", 1)[0] == "--visibility" for a in args):
        return DESTROY, "edit", ""                  # public leaks it, private cuts access
    if path[:2] == ("repo", "sync") and any(a in ("--force", "-f") for a in args):
        return DESTROY, "sync", ""                  # overwrites the fork's branch
    if group in ("search", "status", "org", "ruleset") or verb in _READ_VERBS:
        return READ, verb, ""
    if verb in _DESTROY_VERBS:
        return DESTROY, verb, ""
    return CHANGE, verb, note


def parse_words(words: list[str]) -> Call:
    path = _path(words)
    if not path:
        raise StackRefused("name a command: `repo list`, `pr list -R owner/repo`, `api user`")
    group = path[0]
    if group in _REFUSED_GROUPS:
        raise StackRefused(f"`gh {group}` is the CLI's own login or setup, a browser or a remote machine "
                           "— never the seat's")
    if group not in _GROUPS:
        raise StackRefused(f"`gh {group}` is not a gh command the seat knows (an alias or an extension "
                           "runs code of its own)")
    if len(path) >= 2 and path[:2] in _REFUSED_COMMANDS:
        raise StackRefused(f"`gh {' '.join(path[:2])}` works on a clone or a file here, or never ends "
                           "— never the seat's")
    args = tuple(words[len(path):])
    for arg in args:
        flag = arg.split("=", 1)[0]
        if flag in _REFUSED_FLAGS:
            raise StackRefused(f"{flag} is never the call's (a browser, a stream, another host, a clone or "
                               "a file read here)")
        if flag in _FILE_FLAGS.get(group, ()):
            raise StackRefused(f"{flag} reads a file here — pass the value itself")
        if arg.startswith("@") or "=@" in arg:
            raise StackRefused("an @file value reads a local file — pass the value itself")
    if group == "api":
        tier, operation, note = tier_of(path[:1], tuple(words[1:]))
        label = f"api {operation}"
    else:
        if len(path) < 2 and group not in ("status",):
            raise StackRefused(f"name a command after `{group}`: `{group} list`")
        tier, operation, note = tier_of(path, args)
        label = " ".join(path[:3])
    return Call("github", tuple(words), tier, operation, label, note)


_OWNER_PATH = re.compile(r"^/?(?:repos|orgs|users)/([A-Za-z0-9][A-Za-z0-9-]{0,38})(?:/|$)")


def account_of(call: Call) -> str:
    """The owner a call names by itself — ``-R owner/repo``, ``api
    repos/owner/…``, ``repo view owner/repo``, ``repo list owner`` — as the
    account to run it on (lowercase); '' when it names none."""
    words = call.words
    repo = _flag_value(words, "-R", "--repo")
    if repo and "/" in repo:
        return repo.split("/", 1)[0].lower()
    path = _path(list(words))
    rest = [w for w in words[len(path):] if not w.startswith("-")]
    if path[:1] == ("api",):
        endpoint = next((w for w in words[1:] if not w.startswith("-")), "")
        m = _OWNER_PATH.match(endpoint)
        return m.group(1).lower() if m else ""
    if path[:2] == ("repo", "list"):                 # the owner is a plain word: it may read as a path word
        owner = path[2] if len(path) > 2 else (rest[0] if rest else "")
        return owner.lower()
    if path[:1] == ("repo",) and rest and "/" in rest[0]:
        return rest[0].split("/", 1)[0].lower()
    return ""


def config_dir() -> str:
    """An empty gh config of the house's own: the owner's login, aliases and
    settings never load."""
    from xlii.project_paths import xlii_user_root

    path = xlii_user_root() / "stack" / "gh-config"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def key_env(secrets: Mapping[str, str]) -> dict[str, str]:
    token = str(secrets.get(TOKEN) or "").strip()
    if not token:
        raise StackRefused("no GitHub token in the vault — run the card's set: /plugin call github.set "
                           "(a fine-grained token from github.com/settings/personal-access-tokens)")
    return {TOKEN: token, "GH_CONFIG_DIR": config_dir()}


GITHUB = Provider(
    name="github",
    binary="gh",
    parse=parse_words,
    key_env=key_env,
    drop_prefixes=("GH_", "GITHUB_", "GIT_"),
    fixed_env={"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_PAGER": "cat",
               "GH_SPINNER_DISABLED": "1"},
    cwd=os.path.abspath(os.sep),                    # no clone here: the repository is named with -R
    account_of=account_of,                          # -R owner/repo picks owner's key when it is held
    install_hint="GitHub CLI, from cli.github.com",
)
