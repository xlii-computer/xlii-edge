"""What the owner is shown when a durable job waits on them, and who may answer.

Durable jobs J3 (proposals/durable-jobs.md decision 8). Two halves:

**Display integrity.** An ask shows the command that will run. Redaction may
hide a secret only inside a *pure literal* word — one with no shell
metacharacter (``$ ` ; | & ( ) < > \\ ' " # * ? [ ] { } ~ !``, no control
character): such a word is data, so hiding part of it cannot hide or merge
structure. A word that carries a metacharacter is shown as it is, secret or
not (``--api-key=x;touch${IFS}PWNED`` stays whole). :func:`shown_command`
checks the result word by word and refuses — "the command can't be shown
faithfully" — when the shown text differs from the run text anywhere else.
:func:`printable` then escapes every control and format character (C0 as the
Unicode control pictures ␍ ␛ ␊ …, DEL as ␡; C1, bidi and zero-width marks and
line separators as ``⟪U+XXXX⟫``), so a carriage return or an escape sequence
can never repaint what a terminal or the face shows. It is idempotent (its
output has nothing left to escape), so text escaped once at the source can be
escaped again where it is printed; the price is that a command holding a
literal ``␛`` reads like one holding ESC — neither changes what the shell
parses.

**Who answers.** Answering is the owner's. Everything runs as the owner's Unix
user, so no same-user mechanism makes an approval unforgeable: a seat with a
write hire or an owner-authored durable step already runs arbitrary code and
could do the gated thing directly. The boundary is the hire level (a read-hire
seat has no shell). What is here raises the bar and closes the easy paths:
:func:`agent_command_refusal` refuses an agent's bash that runs ``xlii job
approve|deny`` or ``/jobs approve|deny`` in any spelling it can normalise
(``env -u … xlii``, ``python -m xlii``, quoted, nested ``sh -c``), or that
names the durable-jobs records (``$XLII_CONFIG_DIR``, ``~`` and relative paths
expanded and resolved, then compared as paths); :func:`agent_env` marks an
agent's or a harness's process with ``XLII_AGENT``.
"""

from __future__ import annotations

import os
import re
import shlex
import unicodedata
from pathlib import Path
from typing import Optional

AGENT_VAR = "XLII_AGENT"

UNFAITHFUL = "the command can't be shown faithfully"

_META = set("$`;|&()<>\\'\"#*?[]{}~!")
_OPEN, _CLOSE = "⟪", "⟫"
_SECRET_FLAG = re.compile(r"(?i)^--?(?:token|password|passwd|secret|api[-_]?key|access[-_]?token)$")
_WS = re.compile(r"(\s+)")
_SECRET_FLAG_EQ = re.compile(
    r"(?i)^(--?(?:token|password|passwd|secret|api[-_]?key|access[-_]?token))=([^/]+)$")


# --------------------------------------------------------------------------- #
#  Display
# --------------------------------------------------------------------------- #

def _escape_char(ch: str) -> str:
    code = ord(ch)
    if code < 0x20:
        return chr(0x2400 + code)
    if code == 0x7F:
        return "␡"
    if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs"):
        return f"{_OPEN}U+{code:04X}{_CLOSE}"
    return ch


def printable(text: str) -> str:
    """``text`` with every control, format and separator character escaped
    visibly (see the module docstring): safe to print on one line anywhere."""
    s = str(text or "")
    if s.isprintable():
        return s
    return "".join(_escape_char(c) for c in s)


def _literal(word: str) -> bool:
    """A word the shell takes as plain data: no metacharacter, nothing unprintable."""
    return bool(word) and word.isprintable() and not any(c in _META for c in word)


def _redact_word(word: str) -> str:
    out = word
    try:
        from xlii.turn_receipt import _redact_bash_command

        out = _redact_bash_command(out)
    except Exception:  # noqa: BLE001 — fall through to the broader pass
        pass
    try:
        from xlii.buglog import redact_secrets

        out = redact_secrets(out)
    except Exception:  # noqa: BLE001
        pass
    return out


def _redact(command: str) -> str:
    """Redact secret-shaped values, but only inside pure literal words."""
    parts = _WS.split(command)
    words = parts[0::2]
    shown = list(words)
    for i, word in enumerate(words):
        if not _literal(word):
            continue
        prev = words[i - 1] if i > 0 else ""
        if prev and _literal(prev) and _SECRET_FLAG.match(prev):
            shown[i] = "[redacted]"
            continue
        red = _redact_word(word)
        if red != word and not _WS.search(red):
            m = _SECRET_FLAG_EQ.match(word)
            shown[i] = f"{m.group(1)}=[redacted]" if m else red
    out = list(parts)
    out[0::2] = shown
    return "".join(out)


def faithful(run: str, shown: str) -> bool:
    """Whether ``shown`` differs from ``run`` only inside pure literal words."""
    a, b = _WS.split(run), _WS.split(shown)
    if len(a) != len(b):
        return False
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        if i % 2 or not _literal(x):
            return False
    return True


def _hides_an_option_or_path(command: str) -> bool:
    """J5 review (L5): a redaction inside a word that starts with ``-`` or
    holds a ``/`` (an option, a path) would hide what the command acts on —
    unless the word is a pure value after a known secret flag
    (``--api-key=…``). Such a command is not asked about."""
    for word in _WS.split(command)[0::2]:
        if not _literal(word) or not (word.startswith("-") or "/" in word):
            continue
        if _redact_word(word) == word or _SECRET_FLAG_EQ.match(word):
            continue
        return True
    return False


def shown_command(command: str) -> tuple[str, str]:
    """``(shown, refusal)``: the command as the owner sees it (redacted inside
    literal words, then :func:`printable`), or a refusal when that could not be
    done faithfully. The approval is bound to ``command`` itself, never this."""
    run = str(command or "")
    if _hides_an_option_or_path(run):
        return "", UNFAITHFUL
    shown = _redact(run)
    if not faithful(run, shown):
        return "", UNFAITHFUL
    return printable(shown), ""


def _escape_glyph(ch: str) -> bool:
    code = ord(ch)
    return 0x2400 <= code <= 0x241F or ch in ("␡", _OPEN, _CLOSE)


def shown_plan_line(command: str) -> tuple[str, str]:
    """``(shown, refusal)`` for a paid ``/play`` line (grok-film G3 review L4):
    nothing is redacted — every value is what the card sends, a stranger's
    prompt included, so the owner reads it whole, its control and format
    characters escaped by :func:`printable`. A line that already holds one of
    the escape glyphs (``␊``, ``␡``, ``⟪``, ``⟫``) would read the same as one
    holding the character it stands for: refused by name, never asked."""
    run = str(command or "")
    if any(_escape_glyph(c) for c in run):
        return "", (f"{UNFAITHFUL}: a value holds one of the display's escape marks "
                    "(␀–␟, ␡, ⟪, ⟫), which would read as the character it stands for")
    return printable(run), ""


def shown_text(text: str) -> str:
    """What an owner step shows the owner (durable jobs J5): the text verbatim,
    line by line, each line escaped like a command (:func:`printable`) — the
    line breaks are kept, every other control or format character is made
    visible. Nothing is redacted: the owner judges the text itself. The answer
    is bound to the text as it was before escaping."""
    lines = str(text or "").replace("\r\n", "\n").split("\n")
    return "\n".join(printable(line) for line in lines)


# --------------------------------------------------------------------------- #
#  Who answers
# --------------------------------------------------------------------------- #

def agent_env(who: str, base: Optional[dict] = None, *,
              inject: Optional[dict] = None) -> dict:
    """A process environment marked as an agent's (``XLII_AGENT=<who>``).

    *base* (``os.environ`` when None) is scrubbed of xlii's own secrets
    (:func:`xlii.child_env.scrub_child_env`: the vault key, the management key,
    the daemon key, the TOTP secret, ``*_PASSWORD``); *inject* — what the vault
    hands this one child — is added after the scrub, so a card's declared
    ``*_PASSWORD`` still reaches it. Provider keys stay."""
    from xlii.child_env import scrub_child_env

    env = scrub_child_env(os.environ if base is None else base)
    env.update({str(k): str(v) for k, v in (inject or {}).items()})
    env[AGENT_VAR] = str(who or "agent")
    return env


def _split(text: str) -> list[str]:
    try:
        return shlex.split(text, comments=False, posix=True)
    except ValueError:
        return text.split()


def _words(cmd: str, depth: int = 3) -> list[str]:
    """Every word of ``cmd``, with words that hold more shell (``sh -c "…"``,
    ``a;b``, ``$(…)``) split again, a few levels down."""
    out: list[str] = []
    for tok in _split(cmd):
        if depth > 0 and (any(c.isspace() for c in tok) or any(c in ";|&()`$<>" for c in tok)):
            inner = re.sub(r"[;|&()`$<>]", " ", tok)
            out.append(tok)
            out.extend(_words(inner, depth - 1))
        else:
            out.append(tok)
    return out


def _is_xlii(word: str) -> bool:
    w = word.strip().lower()
    if w.startswith("-m") and len(w) > 2:
        w = w[2:]
    base = os.path.basename(w)
    return base in ("xlii", "xlii.cli", "xlii.__main__") or base.startswith("xlii.cli")


def answers_for_owner(cmd: str) -> bool:
    """Whether ``cmd`` runs ``xlii job approve|deny`` or ``/jobs approve|deny``."""
    words = [w.strip().lower() for w in _words(cmd or "")]
    for i, w in enumerate(words):
        if w not in ("approve", "deny") or i == 0:
            continue
        prev = words[i - 1]
        if prev == "/jobs" or prev.endswith("/jobs"):
            return True
        if prev == "job" and any(_is_xlii(x) for x in words[: i - 1]):
            return True
    return False


def _expand(cmd: str, cfg: str) -> str:
    text = str(cmd or "")
    for spelling in ("${XLII_CONFIG_DIR}", "$XLII_CONFIG_DIR"):
        text = text.replace(spelling, cfg)
    return os.path.expandvars(text)


def touches_runs(cmd: str, cwd: Optional[Path] = None) -> bool:
    """Whether ``cmd`` names the durable-jobs records: a path that resolves to
    the runs dir, inside it, or to an ancestor of it inside the config dir."""
    from xlii.job_runs import runs_root

    return touches_dir(cmd, runs_root(), cwd)


def touches_dir(cmd: str, runs: Path, cwd: Optional[Path] = None) -> bool:
    """Whether ``cmd`` names the records dir *runs*: a path that resolves to
    it, inside it, or to an ancestor of it inside the config dir (the
    durable-jobs records, the spend grants)."""
    from xlii.config import global_config_dir

    cfg = global_config_dir()
    cfg_r = cfg.resolve()
    runs_r = runs.resolve()
    text = _expand(cmd, str(cfg))
    if str(runs) in text or str(runs_r) in text:
        return True
    base = Path(cwd) if cwd else Path.cwd()
    for word in _words(text):
        for part in re.split(r"[=:,]", word):
            part = part.strip("'\"")
            if not part or not ("/" in part or part.startswith("~") or part in (".", "..")):
                continue
            p = Path(os.path.expanduser(part))
            if not p.is_absolute():
                p = base / p
            try:
                rp = p.resolve(strict=False)
            except (OSError, RuntimeError):
                continue
            if rp == runs_r or runs_r in rp.parents:
                return True
            if rp in runs_r.parents and (rp == cfg_r or cfg_r in rp.parents):
                return True
            if _glob_hits(str(p), runs_r, cfg_r):
                return True
    return False


_GLOB_CHARS = frozenset("*?[")


def _glob_hits(pattern: str, runs_r: Path, cfg_r: Path) -> bool:
    """A word with a glob in it (``$HOME/c?g/gr?nts/*``) names what it
    matches: True when any match is the records dir, inside it, or an
    ancestor of it in the config dir. Best-effort — a path built at run time
    from pieces is not seen; the hire is the wall."""
    if not _GLOB_CHARS & set(pattern):
        return False
    import glob

    try:
        matches = glob.glob(pattern)[:256]
    except (OSError, ValueError, re.error):
        return False
    for m in matches:
        try:
            rm = Path(m).resolve(strict=False)
        except (OSError, RuntimeError):
            continue
        if rm == runs_r or runs_r in rm.parents:
            return True
        if rm in runs_r.parents and (rm == cfg_r or cfg_r in rm.parents):
            return True
    return False


def agent_command_refusal(cmd: str, cwd: Optional[Path] = None) -> str:
    """Why an agent's bash may not run ``cmd`` ("" when it may)."""
    if answers_for_owner(cmd):
        return ("refused: only the owner approves or denies a durable job — "
                "an agent cannot run xlii job approve|deny")
    try:
        if touches_runs(cmd, cwd):
            return "refused: the durable-jobs records are the runner's and the owner's, not an agent's"
    except Exception:  # noqa: BLE001 — an unreadable config dir refuses nothing here
        pass
    try:
        from xlii.spend_grants import command_names_grants, grants_dir

        if command_names_grants(cmd) or touches_dir(cmd, grants_dir(), cwd):
            return "refused: the spend grants are the owner's — only the owner's yes writes one"
    except Exception:  # noqa: BLE001
        pass
    try:
        from xlii.tool_guidance import command_refusal

        guidance = command_refusal(cmd, cwd)
        if guidance:
            return guidance
    except Exception:  # noqa: BLE001
        pass
    try:
        # the face's door (proposals/mojo-operator-hand.md O0, door hygiene)
        from xlii.face_door import command_refusal as door_refusal

        door = door_refusal(cmd)
        if door:
            return door
    except Exception:  # noqa: BLE001
        pass
    return ""
