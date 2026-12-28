"""``/guidance`` — the owner's door onto tool guidance (proposals/tool-guidance.md T0).

    /guidance                                   every layer: file, state, size against its cap, lines
    /guidance add "<line>" [--project | --seat <name>]   append one bullet (desk by default)
    /guidance edit [--project | --seat <name>]  open the file in the editor (a starter on first use)
    /guidance accept                            read this project's file and accept it into its turns

Tool guidance is the owner's notes on how to drive the tools on this desk:
flow, never permission. This command and the owner's own editor are the only
writers — every agent's file tools refuse the files (``tool_guidance.write_refusal``).
A project's file is in no prompt until the owner accepted it here, and falls
out again when it changes.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.commands import REPLCommand, register_repl_command

_USAGE = ('/guidance · /guidance add "<line>" [--project | --seat <name>] · '
          "/guidance edit [--project | --seat <name>] · /guidance accept")


def _desk_root(ctx: dict[str, Any]) -> Optional[Path]:
    project = ctx.get("project") or getattr(ctx.get("state"), "project", None)
    if project is None or getattr(project, "state_dir_override", None) is not None:
        return None
    root = getattr(project, "project_root", None)
    return Path(root) if root else None


def _target(words: list[str]) -> tuple[str, str, list[str], str]:
    """``(layer, seat, the other words, error)`` from ``--project`` / ``--seat <name>``."""
    layer, seat, rest = "desk", "", []
    i = 0
    while i < len(words):
        w = words[i]
        if w == "--project":
            layer = "project"
        elif w == "--seat":
            if i + 1 >= len(words):
                return layer, seat, rest, "guidance: --seat needs a name"
            layer, seat = "seat", words[i + 1]
            i += 1
        elif w.startswith("--seat="):
            layer, seat = "seat", w.split("=", 1)[1]
        else:
            rest.append(w)
        i += 1
    if layer == "seat" and not seat.strip():
        return layer, seat, rest, "guidance: --seat needs a name"
    return layer, seat, rest, ""


def show(desk_root: Optional[Path] = None, config_dir: Optional[Path] = None) -> str:
    """Every layer on this desk as plain text."""
    from xlii import tool_guidance as G

    rows: list[tuple[str, str, Path, str]] = [("desk", "Desk", G.desk_path(config_dir), "")]
    if desk_root is not None:
        rows.append(("project", "Project", G.project_path(desk_root), ""))
    try:
        seats = sorted(p for p in G.seat_dir(config_dir).glob("*.md") if p.is_file())
    except OSError:
        seats = []
    rows += [("seat", f"Seat: {p.stem}", p, p.stem) for p in seats]
    out: list[str] = []
    for name, label, path, _seat in rows:
        one = G._layer(name, label, path, config_dir=config_dir)
        if one.state == "missing":
            out.append(f"{label} — {path} (no file)")
            continue
        if one.state == "empty":
            out.append(f"{label} — {path} (no lines)")
            continue
        lines = sum(1 for ln in (G.clean(G._read(path) or "")).split("\n") if ln.strip())
        size = f"{lines} line{'s' if lines != 1 else ''}, {one.chars} of {G.PER_FILE_CAP} characters"
        if one.state == "unaccepted":
            out.append(f"{label} — {path} · {size} · NOT ACCEPTED: in no prompt until /guidance accept")
            continue
        if one.state == "changed":
            out.append(f"{label} — {path} · {size} · CHANGED since you accepted it: in no prompt until "
                       "/guidance accept")
            continue
        cut = " · over its cap, the rest is cut" if one.cut else ""
        out.append(f"{label} — {path} · {size}{cut}")
        out.extend("  " + ln for ln in one.text.split("\n"))
    out.append(f"a worker gets the project file, then the desk file, in {G.WORKER_CAP} characters; "
               f"all layers on one turn share {G.COMBINED_CAP}")
    return "\n".join(out)


def _accept(desk_root: Optional[Path], confirm: Callable[[str], str],
            config_dir: Optional[Path] = None) -> tuple[bool, str]:
    from xlii import tool_guidance as G

    if desk_root is None:
        return False, "guidance: no project is bound here — there is no project file to accept"
    path = G.project_path(desk_root)
    state = G.project_state(path, config_dir)
    if state == "missing":
        return False, f"guidance: {path} does not exist — /guidance edit --project makes it"
    if state == "empty":
        return True, f"guidance: {path} has no lines — nothing to accept"
    if state == "active":
        return True, f"guidance: {path} is already accepted as it is"
    body = G.clean(G._read(path) or "")
    what = "changed since you accepted it" if state == "changed" else "has not been accepted"
    prompt = (f"{path} {what}. Accepted, these lines go into every turn bound to this project "
              f"({len(body)} characters; the first {G.PER_FILE_CAP} at most):\n\n{body}\n\n"
              "accept this file? [y/N] ")
    try:
        yes = confirm(prompt).strip().lower() in ("y", "yes")
    except Exception:  # noqa: BLE001 — no way to ask is a no
        yes = False
    if not yes:
        return False, f"guidance: not accepted — {path} stays out of every prompt"
    if G.clean(G._read(path) or "") != body:
        return False, f"guidance: {path} changed while you were reading it — /guidance accept again"
    G.accept(path, config_dir)
    return True, f"guidance: accepted {path}"


def _edit(layer: str, seat: str, desk_root: Optional[Path], cfg: Any,
          confirm: Callable[[str], str], config_dir: Optional[Path] = None) -> tuple[bool, str]:
    from xlii import editor as E
    from xlii import tool_guidance as G

    try:
        path = G.layer_path(layer, desk_root=desk_root, seat=seat, config_dir=config_dir)
    except ValueError as e:
        return False, f"guidance: {e}"
    made = G.ensure_starter(path)
    rc = E.open_for_edit(path, cfg=cfg)
    head = f"guidance: {'made ' if made else ''}{path}"
    if rc == E.EDITOR_UNAVAILABLE:
        return False, f"{head} — no editor is set; open that file in your own, or set the editor row in /config"
    if rc == E.EDITOR_NEEDS_TTY:
        return False, f"{head} — that editor needs a terminal; open the file there, or set a window editor in /config"
    if layer != "project":
        return True, f"{head} — /guidance shows what is mounted once you save"
    if rc == E.EDITOR_DETACHED:
        return True, f"{head} — after you save, /guidance accept puts it into this project's turns"
    ok, said = _accept(desk_root, confirm, config_dir)
    return ok, f"{head}\n{said}"


def guidance_line(line: str, *, desk_root: Optional[Path] = None, cfg: Any = None,
                  confirm: Optional[Callable[[str], str]] = None,
                  config_dir: Optional[Path] = None) -> tuple[bool, str]:
    """Run one ``/guidance`` line. Returns (ok, plain text)."""
    from xlii import tool_guidance as G

    if confirm is None:
        from xlii import tools

        confirm = tools._confirm
    try:
        words = shlex.split(line.strip())[1:]
    except ValueError as e:
        return False, f"guidance: {e} — quote the line: /guidance add \"<one line>\""
    if not words or words[0] in ("show", "list", "ls"):
        return True, show(desk_root, config_dir)
    verb, rest = words[0].lower(), words[1:]
    if verb in ("help", "-h", "--help"):
        return True, "usage: " + _USAGE
    if verb == "accept":
        return _accept(desk_root, confirm, config_dir)
    if verb not in ("add", "edit"):
        return False, f"guidance: no {verb} — " + _USAGE
    layer, seat, other, err = _target(rest)
    if err:
        return False, err
    if layer == "project" and desk_root is None:
        return False, "guidance: no project is bound here — the desk layer is /guidance " + verb
    if verb == "edit":
        if other:
            return False, "guidance: edit takes no line — /guidance edit [--project | --seat <name>]"
        return _edit(layer, seat, desk_root, cfg, confirm, config_dir)
    return G.add_line(" ".join(other), layer, desk_root=desk_root, seat=seat, config_dir=config_dir)


def _guidance_handler(line: str, ctx: "dict[str, Any]") -> bool:
    from rich.markup import escape

    from xlii.ui import console as _default_console

    console = ctx.get("console") or _default_console
    cfg = ctx.get("cfg") or getattr(ctx.get("agent"), "cfg", None)
    ok, text = guidance_line(line, desk_root=_desk_root(ctx), cfg=cfg)
    console.print(escape(text) if ok else f"[yellow]{escape(text)}[/yellow]")
    return True


def register() -> None:
    register_repl_command(REPLCommand(
        name="guidance",
        handler=_guidance_handler,
        description="Tool guidance: the owner's notes on driving the tools here — show, add a line, edit, accept a project's file",
        usage=_USAGE,
        category="admin",
        repls=["code", "chat"],
    ))
