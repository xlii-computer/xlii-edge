"""``xlii_run`` — Mojo runs one xlii command (proposals/mojo-knows-its-house.md
K7).

Owner, 2026-11-30: Mojo "should be able to *do* a few commands of xlii on its
own" — most are harmless; a small spend goes ahead, a large one asks first,
minting keys is doctor's alone, destroy is refused.

One command, as words (argv), never a shell line: the words go to this
install's own ``xlii`` as a child process with no terminal. What happens is
decided by the command's class (``xlii/command_class.py``), in code, before
anything runs:

* ``read`` · ``change`` · ``spend-small`` run;
* ``spend-large`` and ``ask`` (a publish to a connected remote) ask the owner
  on their live surface, and only a ``y`` runs;
* ``mint`` · ``destroy`` · ``owner`` are refused, with the reason and the line
  the owner can run.

Only the owner's own turn holds it (Mojo's talk; a seat is refused), a turn
with no owner present runs reads only, and a command started here cannot
start another.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output

RUN_TIMEOUT_S = 180
ARGV_MAX = 40
WORD_MAX = 2000
DEPTH_ENV = "XLII_RUN_DEPTH"

REFUSALS = {
    "mint": "minting or changing a key or an account is doctor's alone: hand it to doctor with assign_seat",
    "destroy": "it deletes or revokes, and Mojo never runs a destroy",
    "owner": ("it is the owner's to run: it needs a terminal or a secret, opens something or makes it public, "
              "speaks for the owner, or reaches any file or remote"),
}
# The classes that run only on the owner's y, and what the ask calls them.
ASKS = {
    "spend-large": "a large spend",
    "ask": "a publish to a remote",
}


def _line(argv: list[str]) -> str:
    return "xlii " + shlex.join(argv)


def _run(argv: list[str], cwd: Any) -> "subprocess.CompletedProcess[str]":
    env = {k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE", "PY_COLORS")}
    env.update({"NO_COLOR": "1", DEPTH_ENV: "1"})
    return subprocess.run(  # noqa: S603 — argv, no shell; the class gate ran first
        [sys.executable, "-m", "xlii", *argv], stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=RUN_TIMEOUT_S, env=env, cwd=str(cwd) if cwd else None)


def t_xlii_run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii import command_class as C
    from xlii import tools
    from xlii.tool_handlers.seats import _asking_seat
    from xlii.tools import no_owner_line, owner_absent

    raw = args.get("argv")
    if not isinstance(raw, list) or not raw or len(raw) > ARGV_MAX:
        return ToolResult("xlii_run: argv is the command's words as a list, e.g. [\"account\", \"usage\"]",
                          is_error=True)
    argv = [str(w) for w in raw]
    if any(len(w) > WORD_MAX or "\x00" in w for w in argv):
        return ToolResult("xlii_run: a word is too long or holds a NUL", is_error=True)
    if argv[0] == "xlii":
        argv = argv[1:]
    if _asking_seat(ctx):
        return ToolResult(f"xlii_run is Mojo's own door, never a seat's ({_asking_seat(ctx)}'s turn) — nothing ran",
                          is_error=True)
    if os.environ.get(DEPTH_ENV):
        return ToolResult("xlii_run: this turn was itself started by xlii_run — a command never starts another; "
                          "nothing ran", is_error=True)
    v = C.classify(argv)
    line = _line(argv)
    if not v.cls:
        known = v.path or (argv[0] if argv else "")
        return ToolResult(f"xlii_run: {known!r} is not a command xlii runs (xlii help lists them) — nothing ran",
                          is_error=True)
    why = f" ({v.why})" if v.why else ""
    if v.cls in REFUSALS:
        return ToolResult(f"refused: `{v.path}` is {v.cls}-class{why} — {REFUSALS[v.cls]}. Nothing ran. "
                          f"The owner's line: {line}", is_error=True)
    absent = owner_absent(ctx)
    if absent and v.cls != C.READ:
        return ToolResult(f"refused: `{v.path}` is {v.cls}-class and {no_owner_line(absent)} — a turn with no "
                          f"owner present runs reads only. Nothing ran. The owner's line: {line}", is_error=True)
    if v.cls in ASKS:
        what = ASKS[v.cls]
        try:
            answer = str(tools._confirm(f"Mojo asks to run {what}{why}: {line} — run it? [y/N] ") or "")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() != "y":
            return ToolResult(f"`{v.path}` is {what}{why}: the owner was asked and did not say yes — "
                              f"nothing ran. The owner's line: {line}", is_error=True)
    cwd = getattr(getattr(getattr(ctx, "sitting", None), "project", None), "project_root", None)
    try:
        done = _run(argv, cwd)
    except subprocess.TimeoutExpired:
        return ToolResult(f"{line} ({v.cls}) did not finish in {RUN_TIMEOUT_S} s and was stopped", is_error=True)
    except OSError as e:
        return ToolResult(f"{line} could not start: {type(e).__name__}: {e}", is_error=True)
    out = (done.stdout or "").rstrip()
    err = (done.stderr or "").rstrip()
    body = out + (("\n[stderr]\n" + err[-2000:]) if err else "")
    head = f"{line} ({v.cls}) → exit {done.returncode}"
    return ToolResult(_cap_output(ctx, f"{head}\n{body}".rstrip()), is_error=done.returncode != 0)
