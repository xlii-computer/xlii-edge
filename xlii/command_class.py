"""Every xlii command has a class (proposals/mojo-knows-its-house.md K7).

Owner, 2026-11-30: "mojo should be aware of projects. it should be able to
*do* a few commands of xlii on its own" — and the few are the ones it should
NOT run: "like destroy commands. but otherwise most commands are fairly
harmless". The lines the owner drew: a small spend goes ahead with no ask, a
large one asks first, minting keys is doctor's alone, destroy is refused.

:data:`COMMAND_CLASS` names every leaf command of the command line, one
class each. ``scripts/check_docs.py`` fails on a command with no row, and on a
row that names no command, so a new command cannot arrive unclassed.

==============  =========================================================
class           what Mojo's ``xlii_run`` does with it
==============  =========================================================
``read``        runs
``change``      runs (never on a turn with no owner present)
``spend-small`` runs, no spend ask (an image, one short clip)
``spend-large`` asks the owner first; a no runs nothing
``ask``         asks the owner first; a no runs nothing — it sends files
                to a remote the owner already connected (``remote
                publish``)
``mint``        refused — keys and accounts are doctor's
``destroy``     refused — anything that deletes or revokes
``owner``       refused — it needs a terminal or a secret, opens something
                or makes it public, speaks for the owner (an approval, a
                pairing, a message sent), or reaches any file or remote
==============  =========================================================

The classes lean to ``owner`` where a command could go either way: the table
is one file, and loosening a row is the owner's one-line edit.

``ask`` (2026-12-02): ``remote publish`` was ``owner``. On the box the owner
asked for a new site; the agent built it, was refused the publish four times
and had the owner paste the line each time. Owner: "yes build it" — the agent
runs a publish itself after asking for a yes. ``--delete`` still makes the
call a destroy, and a flag that answers a confirmation still makes it the
owner's.

A flag can outrank its command's class (:func:`classify`): ``--mint…`` is
mint, ``--revoke…`` / ``--delete…`` / ``--purge…`` / ``--wipe…`` are destroy,
and a flag that answers a confirmation or opens something for the owner
(:data:`OWNER_FLAGS`) makes the call the owner's. A command with ``--help``
and nothing else is a read. A spend with a length of :data:`LARGE_SECONDS` or more is large.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

__all__ = [
    "ASK", "CHANGE", "CLASSES", "COMMAND_CLASS", "DESTROY", "LARGE_SECONDS", "MINT", "OWNER", "OWNER_FLAGS", "READ",
    "SPEND_LARGE", "SPEND_SMALL", "Verdict", "classify", "leaf_commands", "resolve", "stale", "unclassed",
]

READ = "read"
CHANGE = "change"
SPEND_SMALL = "spend-small"
SPEND_LARGE = "spend-large"
ASK = "ask"
MINT = "mint"
DESTROY = "destroy"
OWNER = "owner"
CLASSES = (READ, CHANGE, SPEND_SMALL, SPEND_LARGE, ASK, MINT, DESTROY, OWNER)

LARGE_SECONDS = 30                  # owner: "long videos (30 s plus, heavy rendering) = ask"
_LENGTH_FLAGS = ("--duration", "--length", "--seconds")
_MINT_FLAGS = ("--mint",)
_DESTROY_FLAGS = ("--revoke", "--delete", "--purge", "--wipe", "--destroy")
# Flags that answer a confirmation for the owner, show a secret, open a
# session or a browser, clear a record, or push: the call is then the owner's.
OWNER_FLAGS = ("--yes", "-y", "--yolo", "--force", "--reveal", "--open", "--clear", "--push", "--migrate-legacy")

COMMAND_CLASS: dict[str, str] = {
    # --- read (60)
    "account": READ, "auth list": READ, "buglog card": READ, "buglog cite": READ, "buglog cut": READ,
    "buglog export": READ, "buglog file": READ, "buglog pair": READ, "buglog rule-source": READ,
    "cron list": READ, "cron show": READ,
    "daemon status": READ, "deps review": READ, "doctor": READ, "door state": READ,
    "email accounts list": READ,
    "fabric nodes": READ, "find": READ, "help": READ, "jid ls": READ, "jid show": READ, "job ls": READ,
    "job result": READ, "job runner status": READ, "job show": READ, "keys list": READ, "map": READ,
    "models list": READ, "models profile list": READ, "models recommended": READ, "page inbox": READ,
    "page ls": READ, "projects": READ, "remote list": READ, "remote test": READ, "role list": READ,
    "role show": READ, "roster": READ, "seat qr": READ, "seat show": READ, "serve sessions": READ,
    "shell-init": READ, "skin check": READ, "skin list": READ, "stack status": READ, "status": READ,
    "team show": READ, "team verify": READ, "tool list": READ, "tor auth ls": READ, "tor service status": READ,
    "tor status": READ, "watch calendar": READ, "watch calibration": READ, "watch chart": READ,
    "watch list": READ, "watch note": READ, "watch thesis list": READ,
    "watch trigger list": READ, "watch trips": READ, "wiki list": READ, "wiki show": READ,
    # --- change (31)
    "artifact pdf": CHANGE, "buglog link": CHANGE, "config": CHANGE, "daemon restart": CHANGE,
    "daemon start": CHANGE, "door show": CHANGE, "fabric add-node": CHANGE, "fabric new": CHANGE,
    "fabric pull": CHANGE, "fabric sync-projects": CHANGE, "init": CHANGE, "job bench": CHANGE,
    "job cancel": CHANGE, "models profile set": CHANGE, "models set": CHANGE, "new": CHANGE,
    "pr sweep": CHANGE, "project scan": CHANGE, "scan": CHANGE, "seat look": CHANGE, "skin install": CHANGE,
    "sync": CHANGE, "team discover": CHANGE, "watch add": CHANGE, "watch rm": CHANGE,
    "watch thesis add": CHANGE, "watch thesis resolve": CHANGE, "watch thesis rm": CHANGE,
    "watch tick": CHANGE, "watch trigger rm": CHANGE, "wiki new": CHANGE,
    # --- spend-small (4)
    "artifact edit": SPEND_SMALL, "artifact image": SPEND_SMALL, "artifact video": SPEND_SMALL, "keys test": SPEND_SMALL,
    # --- spend-large (3)
    "job run-due": SPEND_LARGE, "loop": SPEND_LARGE, "memory reindex": SPEND_LARGE,
    # --- mint (10)
    "bootstrap": MINT, "daemon totp": MINT, "jid add": MINT, "journal key": MINT, "keys add": MINT,
    "keys expire": MINT, "keys migrate": MINT, "keys rotate": MINT, "node setup": MINT, "tor auth new": MINT,
    # --- destroy (23)
    "appster rm": DESTROY, "auth clear": DESTROY, "destroy-all": DESTROY, "fabric rm-node": DESTROY, "gc": DESTROY, "jid rm": DESTROY,
    "job runner uninstall": DESTROY, "journal uninstall": DESTROY, "keys prune": DESTROY,
    "keys revoke": DESTROY, "memory gc": DESTROY, "page unpublish": DESTROY, "project rm": DESTROY,
    "remote rm": DESTROY, "remote unpublish": DESTROY, "rm": DESTROY, "runs rm": DESTROY, "seat rm": DESTROY,
    "serve revoke": DESTROY, "stack destroy": DESTROY, "sweep": DESTROY, "tor auth revoke": DESTROY,
    "tor service uninstall": DESTROY, "wiki rm": DESTROY,
    # --- ask (1)
    "remote publish": ASK,
    # --- owner (93)
    "agy plugin": OWNER, "appster approve": OWNER, "appster inbox": OWNER, "appster list": OWNER, "appster move": OWNER, "appster pack": OWNER,
    "ask": OWNER, "auth google": OWNER, "brain": OWNER, "auth mgmt": OWNER, "auth set": OWNER,
    "auth x": OWNER, "cat": OWNER, "chat": OWNER, "code": OWNER, "cp": OWNER, "cron add": OWNER,
    "cron stop": OWNER, "daemon": OWNER,
    "daemon pair": OWNER, "daemon panic-check": OWNER, "daemon panic-phrases": OWNER, "daemon stop": OWNER,
    "daemon trust": OWNER, "dark": OWNER, "doc": OWNER, "door ask": OWNER, "door cancel": OWNER, "door quit": OWNER,
    "email accounts add": OWNER, "email list": OWNER, "email read": OWNER, "email search": OWNER, "email send": OWNER,
    "export": OWNER, "housekeep": OWNER, "import": OWNER,
    "jid house": OWNER, "job accept": OWNER, "job approve": OWNER, "job close-deal": OWNER, "job deny": OWNER, "job evict": OWNER,
    "job invite": OWNER, "job post": OWNER, "job runner": OWNER, "job runner install": OWNER,
    "job watch": OWNER, "journal install": OWNER, "journal serve": OWNER, "live": OWNER, "ls": OWNER,
    "make": OWNER, "mcp deep-contexts": OWNER, "memory move": OWNER, "memory restore": OWNER, "mkdir": OWNER,
    "mojo-box": OWNER, "mv": OWNER, "node install": OWNER, "notify": OWNER, "onboard": OWNER,
    "page deal": OWNER, "page key": OWNER, "page pay": OWNER, "page publish": OWNER, "page serve": OWNER,
    "pair": OWNER, "plugin": OWNER, "pr watch": OWNER, "remote add": OWNER, "remote gdrive": OWNER,
    "runs list": OWNER, "scratch": OWNER, "seat add": OWNER, "seat cap": OWNER, "seat edit": OWNER, "seat lane": OWNER,
    "seat lend": OWNER, "seat restock": OWNER, "seat run": OWNER, "serve": OWNER, "serve mint": OWNER, "serve-inbox": OWNER,
    "setup": OWNER, "stat": OWNER, "team": OWNER, "team set": OWNER, "tool call": OWNER, "tool make": OWNER,
    "tor service install": OWNER, "tor setup": OWNER, "watch show": OWNER, "watch trigger add": OWNER, "wiki verify": OWNER,
}


@dataclass
class Verdict:
    path: str               # the command, as the table names it ('' when argv names none)
    cls: str                # one of CLASSES ('' when the command is unknown)
    why: str = ""           # what raised the class above the table's, when a flag did


_LEAVES: Optional[list[str]] = None
_TREE: Any = None


def _parser() -> Any:
    global _TREE
    if _TREE is None:
        from xlii.cli import build_parser

        _TREE = build_parser()
    return _TREE


def leaf_commands() -> list[str]:
    """Every dispatchable command of the command line, as docgen lists them."""
    global _LEAVES
    if _LEAVES is None:
        from xlii.docgen import _iter_leaf_commands

        _LEAVES = [cmd.split(" ", 1)[1] for cmd, _help, _p in _iter_leaf_commands(_parser(), "xlii") if " " in cmd]
    return list(_LEAVES)


def unclassed() -> list[str]:
    """Commands with no row in :data:`COMMAND_CLASS`."""
    return sorted(c for c in leaf_commands() if c not in COMMAND_CLASS)


def stale() -> list[str]:
    """Rows that name no command, or a class that is not one."""
    leaves = set(leaf_commands())
    return sorted(k for k, v in COMMAND_CLASS.items() if k not in leaves or v not in CLASSES)


def resolve(argv: list[str]) -> tuple[str, list[str]]:
    """``(command path, the rest)`` for *argv* (the words after ``xlii``): the
    deepest command the words name, read off the parser itself, with an
    alias turned into its command's first name."""
    import argparse

    parser = _parser()
    path: list[str] = []
    i = 0
    while i < len(argv):
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        word = argv[i]
        if not subs or word.startswith("-") or word not in subs[0].choices:
            break
        nxt = subs[0].choices[word]
        path.append(next(name for name, p in subs[0].choices.items() if p is nxt))
        parser = nxt
        i += 1
    return " ".join(path), list(argv[i:])


def _flag(word: str) -> str:
    return word.split("=", 1)[0]


def _is(word: str, flags: tuple[str, ...], *, family: bool = False) -> bool:
    """Whether *word* is one of *flags*, or an abbreviation argparse would
    take for one (``--ye`` for ``--yes``); with *family*, any flag that
    starts with one of them (``--mint-xai`` for ``--mint``)."""
    w = _flag(word)
    if not w.startswith("-"):
        return False
    for f in flags:
        if w == f or (family and w.startswith(f)):
            return True
        if w.startswith("--") and len(w) >= 3 and f.startswith(w):
            return True
    return False


def _length(rest: list[str]) -> Optional[float]:
    for i, word in enumerate(rest):
        if _flag(word) in _LENGTH_FLAGS:
            value = word.split("=", 1)[1] if "=" in word else (rest[i + 1] if i + 1 < len(rest) else "")
            try:
                return float(value)
            except ValueError:
                return None
    return None


def classify(argv: list[str]) -> Verdict:
    """The class of one call: the command's row, raised by what its flags ask."""
    path, rest = resolve([str(a) for a in argv])
    if not path:
        return Verdict("", "")
    if rest in (["-h"], ["--help"]):
        return Verdict(path, READ, "--help only prints")
    cls = COMMAND_CLASS.get(path, "")
    if not cls:
        return Verdict(path, "")
    for word in rest:
        if _is(word, _DESTROY_FLAGS, family=True) and cls != DESTROY:
            return Verdict(path, DESTROY, f"{_flag(word)} deletes or revokes")
    for word in rest:
        if _is(word, _MINT_FLAGS, family=True) and cls not in (MINT, DESTROY):
            return Verdict(path, MINT, f"{_flag(word)} mints a key")
    if cls in (READ, CHANGE, SPEND_SMALL, SPEND_LARGE, ASK):
        for word in rest:
            if _is(word, OWNER_FLAGS):
                return Verdict(path, OWNER, f"{_flag(word)} is the owner's to pass")
    if cls == SPEND_SMALL:
        seconds = _length(rest)
        if seconds is not None and seconds >= LARGE_SECONDS:
            return Verdict(path, SPEND_LARGE, f"{seconds:g} s is {LARGE_SECONDS} s or more")
    return Verdict(path, cls)
