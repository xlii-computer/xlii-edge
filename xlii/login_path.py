"""Adopt the login shell's PATH once, at a desktop start.

A face or a Mojo box started from the panel, the menu or a hotkey inherits the
desktop session's PATH (MATE's panel: ``/usr/local/bin:/usr/bin:/bin``), not
the one your terminal builds in ``.profile``/``.bashrc``. The router lanes
(agy, kimi, cursor-agent, grok, claude) live in ``~/.local/bin``,
``~/.kimi-code/bin``, ``~/.npm-global/bin`` …, so a desktop-launched face showed
them all crossed out while the same face from a terminal found every one.

:func:`adopt` asks your login shell for its PATH once (``$SHELL -l -i -c``, a
few hundred milliseconds, stdin closed, a timeout), puts those entries first and
keeps any of the current ones it lacks, and marks the environment so the
children it starts (they inherit ``os.environ``) do not ask again. Shells it
does not know how to ask (fish, nu …) and a shell that errors or hangs leave
PATH as it was.
"""

from __future__ import annotations

import os
import pwd
import subprocess
from typing import Callable, MutableMapping, Optional

# Set once a process has adopted (or tried to): its children skip the shell.
MARK = "XLII_LOGIN_PATH"

_FENCE = "__XLII_PATH__"
_SH_FAMILY = frozenset({"bash", "zsh", "sh", "dash", "ksh", "mksh", "yash"})

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def user_shell(environ: Optional[MutableMapping[str, str]] = None) -> str:
    """``$SHELL``, else the passwd entry's shell, else empty."""
    env = os.environ if environ is None else environ
    shell = (env.get("SHELL") or "").strip()
    if shell:
        return shell
    try:
        return pwd.getpwuid(os.getuid()).pw_shell or ""
    except (KeyError, OSError):
        return ""


def login_path(shell: str, *, run: Runner = subprocess.run, timeout: float = 4.0) -> Optional[str]:
    """The PATH *shell* builds as an interactive login shell; None when it is
    not an sh-family shell, fails, hangs or prints nothing usable."""
    if os.path.basename(shell) not in _SH_FAMILY:
        return None
    # Fenced so a chatty .bashrc (motd, fortune, a prompt hook) cannot leak in.
    script = f'printf "\\n{_FENCE}%s{_FENCE}\\n" "$PATH"'
    try:
        res = run([shell, "-l", "-i", "-c", script], stdin=subprocess.DEVNULL,
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                  timeout=timeout, start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        return None
    out = res.stdout or ""
    head, sep, rest = out.partition(_FENCE)
    path, sep2, _ = rest.partition(_FENCE)
    if not sep or not sep2 or not path.strip():
        return None
    return path.strip()


def merge(login: str, current: str) -> str:
    """*login*'s entries in order, then *current*'s it lacks; no repeats, no
    empty entries."""
    seen: set[str] = set()
    out: list[str] = []
    for part in login.split(os.pathsep) + current.split(os.pathsep):
        if part and part not in seen:
            seen.add(part)
            out.append(part)
    return os.pathsep.join(out)


def adopt(environ: Optional[MutableMapping[str, str]] = None, *,
          run: Runner = subprocess.run) -> bool:
    """Put the login shell's PATH into *environ* (``os.environ``) once. True
    when PATH changed. ``XLII_LOGIN_PATH=off`` turns it off."""
    env = os.environ if environ is None else environ
    if env.get(MARK):
        return False
    env[MARK] = "1"
    found = login_path(user_shell(env), run=run)
    if not found:
        return False
    current = env.get("PATH", "")
    merged = merge(found, current)
    if merged == current:
        return False
    env["PATH"] = merged
    return True
