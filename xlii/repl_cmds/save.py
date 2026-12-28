"""``/save`` — a copy of a file somewhere normal (owner, 2026-10-12).

    /save <file>                 a copy in Downloads
    /save <file> music           a copy in one of your places
    /save <file> ~/Mixes         a copy in a folder you name

``<file>`` is a path, or a bare name looked for the way ``/seat look`` looks
(the shell cwd, the desk, ``.xlii/artifacts/``), then in this sitting's
delivered files, then in the seats' own areas (``dj/clips/…``). A delivered
copy whose source still exists is copied from that source. The copy is a new
file: a name already there gets ``-2``, ``-3``…, nothing is replaced. The same
words on the REPL, the TUI and the face; a seat proposes the line
(``propose_play line=…``) and the owner's approve runs it.
"""

from __future__ import annotations

import os
import shlex
from typing import Any

from rich.markup import escape

from xlii.commands import REPLCommand, register_repl_command

_USAGE = "/save <file> [place|folder]"


def _split(rest: str) -> "list[str]":
    try:
        return shlex.split(rest)
    except ValueError:
        return rest.split()


def _is_folder_word(word: str, base: Any) -> bool:
    """True when *word* names where to save: a place, an existing folder, or
    a path written as one (``~/…``, ``/…``, ``./…`` — so a missing folder is
    refused as a folder, not read as part of the file's name)."""
    from xlii.user_places import is_place_name

    if is_place_name(word):
        return True
    if word.startswith(("~", "/", "./", "../")):
        return True
    p = os.path.expanduser(word)
    if not os.path.isabs(p) and base is not None:
        p = os.path.join(str(base), p)
    return os.path.isdir(p)


def save_line(line: str, state: Any) -> "tuple[bool, str]":
    """Run one ``/save`` line. Returns (ok, the one line to show)."""
    from xlii.save_copy import SaveRefused, resolve_owner_file, save_copy
    from xlii.user_places import short_path

    tail = line.strip().split(None, 1)
    rest = tail[1].strip() if len(tail) > 1 else ""
    if not rest:
        return False, "usage: " + _USAGE
    if rest in ("-h", "--help", "help"):
        return True, "usage: " + _USAGE
    project = getattr(state, "project", None)
    root = getattr(project, "project_root", None)
    base = getattr(state, "shell_cwd", None) or root
    words = _split(rest)
    if len(words) >= 2 and _is_folder_word(words[-1], base):
        name, where = " ".join(words[:-1]), words[-1]   # an unquoted name with spaces, then the place
    else:
        name, where = " ".join(words), ""              # 'my clip.mp3': the whole line is the name
    try:
        path, looked, shadowed = resolve_owner_file(name, state)
        if path is None:
            hint = f" (looked in {', '.join(looked)})" if looked else ""
            return False, f"save: no such file: {name}{hint}"
        dest = save_copy(path, where, base=base, project_root=root)
    except SaveRefused as e:
        return False, f"save: {e}"
    return True, f"saved · {short_path(str(dest))}" + (" (the delivered copy)" if shadowed else "")


def _save_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    try:
        ok, text = save_line(line, ctx.get("state"))
    except Exception as e:  # noqa: BLE001 — a slash never ends the session
        ok, text = False, f"save: {type(e).__name__}: {e}"
    if console is not None:
        console.print(escape(text) if ok else f"[red]{escape(text)}[/red]")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="save",
            handler=_save_handler,
            description="Save a copy of a file in one of your places (Downloads by default) or a folder you name.",
            usage=_USAGE,
            category="general",
            repls=["code", "chat"],
        )
    )
