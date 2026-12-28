"""Mojo's operator hand (proposals/mojo-operator-hand.md O1).

At the local desk, opted in, Mojo's own turn holds ``bash``, ``read_file``,
``glob`` and ``grep`` — no worker hop — so "what phone-sync tools
do I have?" is one read-only look and "install scrcpy" is one line the owner
approves in the face's approval card.

Three things in code, none in the prompt:

* :func:`armed` — who gets the hand: Mojo's own talk turn, with the owner's
  switch on (``cfg.mojo_operator_hand``, off by default), on a turn a caller
  marked ``session.local_desk`` (the face's own window, the box, the REPL).
  A phone message, the tailnet glass, a seat, a background ticket, a job and
  a remote node never set that mark, so they never hold the hand.
* the gate — ``tool_context.hand_needs_confirm``: every tier above read-only
  asks (``modifies-project`` too), and the two lower tiers only run unasked
  when the owner pre-approved them for that one request.
* :func:`read_refusal` / :func:`command_refusal` — the secrets read wall.
  ``read-only`` is not harmless (it reads a private key), and Mojo's thread
  holds text she did not write, so the hand refuses the owner's secret places
  by name, with no prompt to click through.
"""

from __future__ import annotations

import glob as _glob
import os
import re
import shlex
from pathlib import Path
from typing import Any, Optional

HAND_TOOLS = ("bash", "read_file", "glob", "grep")

NOTE = (
    "[YOUR HAND] At this desk you have a hand of your own on this machine: bash, read_file, glob and grep. "
    "When the owner asks for something done here (install a package, open a port, see what is installed), "
    "do it yourself with bash. Do not hand the command back as text for them to run, and do not ask in "
    "words first: code grades every bash line, a read-only look (which, ls, cat, dpkg -l, git status) runs "
    "at once, and anything that changes a file, uses the network or changes the system is shown to the "
    "owner in an approval window with the exact command before it runs. Their click there is the yes or "
    "the no, so calling bash IS the ask. Look first, then call bash with the one command that does the "
    "job. A sudo line is called plainly (never sudo -S, never a piped password): once approved it opens a "
    "terminal where the owner types the password, and you say that terminal is open. Your turn ends "
    "there and nothing tells you when the command finishes, so never say you will check afterwards: say "
    "the owner can ask you to check once it is done. If the owner denies, stop and say so. read_file, glob and grep see the desk's own folder; for a file elsewhere use a "
    "read-only bash line. The owner's secrets (xlii's config, ~/.ssh, ~/.gnupg, cloud and package "
    "credentials, browser profiles, .env files) are refused to this hand; say so and let the owner read them."
)

# Folders and files under the owner's home, by name.
_HOME_SECRETS = (
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker/config.json",
    ".config/gcloud", ".config/gh", ".config/op", ".netrc", ".npmrc", ".pypirc",
    ".git-credentials", ".password-store", ".local/share/keyrings", ".pki",
    ".mozilla", ".thunderbird", ".config/google-chrome", ".config/chromium",
    ".config/BraveSoftware", ".config/microsoft-edge", ".config/vivaldi", ".config/opera",
    ".var/app/org.mozilla.firefox", ".config/Bitwarden", ".config/1Password",
    ".config/keepassxc", ".electrum", ".bitcoin", ".ethereum", ".config/solana",
    ".config/rclone", ".config/hub",
)
# A path component that names a secret place wherever it sits (a relative
# `.ssh/id_ed25519`, another user's home, a copy of one).
_SECRET_PARTS = frozenset({".ssh", ".gnupg", ".aws", ".password-store", ".netrc", ".npmrc", ".pypirc",
                           ".git-credentials"})
_ENV_FILE = re.compile(r"^\.env(\..+)?$|^.+\.env$")
_REDIRECT_PREFIX = re.compile(r"^(?:\d*|&)(?:>>|>\||>&|<>|>|<)")
_SPLIT = re.compile(r"[=:,]")
_GLOB_CHARS = re.compile(r"[*?\[]")
_GLOB_MAX = 200
# Programs that read every file under a folder they are pointed at: aimed at a
# folder that HOLDS a secret place (the home directory, ~/.config), they read
# the place without ever naming it.
_ALWAYS_RECURSIVE = frozenset({"rg", "ag", "ack", "tar", "zip", "7z", "7za", "rsync", "scp", "bsdtar", "cpio"})
_GREPS = frozenset({"grep", "egrep", "fgrep", "zgrep"})
_FIND_ACTS = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fls", "-fprintf"})
_SEGMENT = re.compile(r"\|\||&&|[;|&\n]")


def armed(session: Any, cfg: Any) -> bool:
    """Whether this turn holds the hand."""
    if session is None or not bool(getattr(cfg, "mojo_operator_hand", False)):
        return False
    if not getattr(session, "local_desk", False):
        return False
    if not getattr(session, "conversational", False) or getattr(session, "howto_mode", False):
        return False
    if getattr(session, "seat_star", False) or getattr(session, "seat_room", ""):
        return False
    if str(getattr(session, "seat_name", "") or "").strip():
        return False
    if getattr(session, "lean", False):
        return False
    from xlii.tools import owner_absent

    return not owner_absent(session)


def add_hand(schemas: list[dict], palette: list[dict]) -> list[dict]:
    """*schemas* with the hand's tools appended from *palette* (the full code
    palette), each once."""
    have = {s["function"]["name"] for s in schemas}
    return schemas + [s for s in palette
                      if s["function"]["name"] in HAND_TOOLS and s["function"]["name"] not in have]


# --------------------------------------------------------------------------- #
#  The secrets read wall
# --------------------------------------------------------------------------- #

def _home() -> Path:
    from xlii.project_paths import user_home

    return user_home()


def secret_roots() -> list[Path]:
    """The owner's secret places this hand never opens: xlii's own config
    folder (the vault, its key, grants, the daemon's files — the place
    ``seat_caps.refuse_path`` refuses a seat), and the credential stores
    under the home directory."""
    from xlii.config import global_config_dir

    home = _home()
    roots = [global_config_dir()]
    roots += [home / rel for rel in _HOME_SECRETS]
    return roots


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _line(what: Any) -> str:
    return (f"refused: {what} is one of the owner's secret places — Mojo's hand does not read it. "
            "Tell the owner; they can read it themselves")


def read_refusal(path: Path | str, *, desk_root: Optional[Path | str] = None) -> Optional[str]:
    """The wall's line when *path* (as spelled, or its real target) is a
    secret place or inside one, or a ``.env`` file outside the bound desk;
    None otherwise."""
    try:
        spelled = os.path.abspath(os.path.expanduser(str(path)))
        real = os.path.realpath(spelled)
    except (OSError, ValueError, TypeError):
        return None
    for root in secret_roots():
        for r in {os.path.abspath(str(root)), os.path.realpath(str(root))}:
            if _under(spelled, r) or _under(real, r):
                return _line(root)
    for p in (spelled, real):
        parts = Path(p).parts
        for part in parts:
            if part in _SECRET_PARTS:
                return _line(p)
        name = parts[-1] if parts else ""
        if _ENV_FILE.match(name) and not _inside_desk(p, desk_root):
            return _line(p)
    return None


def _inside_desk(path: str, desk_root: Optional[Path | str]) -> bool:
    if not desk_root:
        return False
    try:
        root = os.path.realpath(str(desk_root))
    except (OSError, ValueError):
        return False
    return _under(os.path.realpath(path), root)


def _holds_a_secret(path: Path | str) -> Optional[Path]:
    """The secret place a folder holds beneath it (None when it holds none)."""
    try:
        here = os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))
    except (OSError, ValueError, TypeError):
        return None
    for root in secret_roots():
        for r in {os.path.abspath(str(root)), os.path.realpath(str(root))}:
            if r != here and _under(r, here):
                return root
    return None


def _reads_everything_under(words: list[str]) -> bool:
    """Whether a command's words name a program run so that it reads every
    file under its folder arguments."""
    if not words:
        return False
    binary = os.path.basename(words[0])
    flags = [w for w in words[1:] if w.startswith("-")]
    if binary in _ALWAYS_RECURSIVE:
        return True
    if binary in _GREPS:
        return any(w in ("--recursive", "--dereference-recursive") or
                   (not w.startswith("--") and ("r" in w or "R" in w)) for w in flags)
    if binary == "cp":
        return any(not w.startswith("--") and any(c in w for c in "rRa") or w in ("--recursive", "--archive")
                   for w in flags)
    if binary == "find":
        return any(w in _FIND_ACTS for w in words[1:])
    return False


def _recursive_refusal(text: str, base: Path) -> Optional[str]:
    for segment in _SEGMENT.split(text):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        while words and ("=" in words[0] and not words[0].startswith(("/", ".", "~"))):
            words = words[1:]                    # VAR=value before the command word
        if not _reads_everything_under(words):
            continue
        paths = [w for w in words[1:] if not w.startswith("-") and ("/" in w or w in (".", "..", "~"))]
        for raw in paths or ["."]:
            p = Path(os.path.expanduser(raw))
            if not p.is_absolute():
                p = base / p
            held = _holds_a_secret(p)
            if held is not None:
                return (f"refused: that reads everything under {p}, which holds {held} — one of the owner's "
                        "secret places. Name a narrower folder")
    return None


def _expand(cmd: str) -> str:
    """``~`` and ``$VAR`` as the shell would read them, wherever a word starts."""
    home = str(_home())
    text = re.sub(r"(^|[\s>=:<])~(?=/|\s|$)", lambda m: m.group(1) + home, cmd)
    return os.path.expandvars(text)


def command_refusal(cmd: str, *, cwd: Optional[Path | str] = None,
                    desk_root: Optional[Path | str] = None) -> Optional[str]:
    """The wall's line for a shell line that names a secret place — whatever
    its tier, so a pre-approved copy cannot carry a key out either. Best
    effort: a name built by the shell itself (a variable, a subshell) is not
    seen; the gate and the approval card still stand in front of every line
    above read-only."""
    text = _expand(str(cmd or ""))
    for root in secret_roots():
        for r in {str(root), os.path.realpath(str(root))}:
            if r and re.search(re.escape(r) + r"(?![\w.-])", text):
                return _line(root)
    try:
        words = shlex.split(text)
    except ValueError:
        words = text.split()
    base = Path(cwd) if cwd else Path.cwd()
    swept = _recursive_refusal(text, base)
    if swept:
        return swept
    for word in words:
        word = _REDIRECT_PREFIX.sub("", word)
        for part in _SPLIT.split(word):
            part = part.strip("'\"();|&`")
            if not part or part.startswith("-"):
                continue
            pathish = "/" in part or part.startswith((".", "~")) or bool(_GLOB_CHARS.search(part))
            if not pathish:
                continue
            p = Path(os.path.expanduser(part))
            if not p.is_absolute():
                p = base / p
            hit = read_refusal(p, desk_root=desk_root)
            if hit:
                return hit
            if _GLOB_CHARS.search(part):
                try:
                    matches = _glob.glob(str(p))[:_GLOB_MAX]
                except (OSError, ValueError):
                    matches = []
                for m in matches:
                    hit = read_refusal(m, desk_root=desk_root)
                    if hit:
                        return hit
    return None
