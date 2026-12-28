"""Side-panel slash commands (/panel · /file-tab · /file-view) — Vector P/A.

``/panel <target>`` opens any content panel — a content-type doorway
(skills/docs/bookmarks/images/wiki/tasks/jobs) in Pane 2, or the file explorer —
now that the input-frame chips only surface a kind while it's riding the turn. It
is the command home for the panels the chips used to be the only door to.
``/file-tab`` remains as the file-explorer-specific opener (**selecting an item in
the tree attaches it** for the next turn; **clicking a file tab swaps the panel**
to that file's view).

The commands are front-end-agnostic: they route through the published panel host
seam (``xlii.tui.panels``), which ``launch()`` wires to the running Textual app.
Off the TUI (the inline REPL) there is no host, so they nudge the user to
``--tui`` instead of failing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from xlii.commands import REPLCommand, escape_markup, register_repl_command

_USAGE = "/file-tab [on|off] [explorer|locker|vfs|transcript] [--image] [--set left|right]"
_FILE_VIEW_USAGE = "/file-view <path>"
_PANEL_USAGE = "/panel [home|skills|docs|bookmarks|images|wiki|tasks|jobs|roster|seatmake|gigwork|plan|files] [off] [--set left|right]"

# A /panel target word (+ aliases) → how to open it: a ("door", scheme) opens ``scheme://`` in Pane 2
# through the open_doorway seam; ("files", None) docks the vfs file explorer. Mirrors
# XliiApp._DOORWAY_SCHEMES (keyed by hotkey letter) plus files→vfs — duplicated here on purpose so the
# command lives off tui_textual.py (where other work is active).
_PANEL_TARGETS: "dict[str, tuple[str, Optional[str]]]" = {
    "skills": ("door", "skills"), "skill": ("door", "skills"),
    "docs": ("door", "docs"), "doc": ("door", "docs"),
    "bookmarks": ("door", "mark"), "bookmark": ("door", "mark"),
    "marks": ("door", "mark"), "mark": ("door", "mark"),
    "images": ("door", "locker"), "image": ("door", "locker"), "locker": ("door", "locker"),
    "wiki": ("door", "wiki"),
    "tasks": ("door", "tasks"), "task": ("door", "tasks"),
    "jobs": ("door", "jobs"), "job": ("door", "jobs"),
    "farm": ("door", "farm"),
    "roster": ("door", "roster"),
    "radar": ("door", "radar"),
    "buglog": ("door", "buglog"),
    "onion": ("door", "onion"),
    "radio": ("door", "radio"),
    "router": ("door", "router"),
    "seatmake": ("door", "seatmake"),
    "gigwork": ("door", "gigwork"), "gig": ("door", "gigwork"),
    "jams": ("door", "gigwork"), "jam": ("door", "gigwork"),
    "plan": ("door", "plan"), "plans": ("door", "plan"),
    "git": ("door", "git"),
    "home": ("door", "home"),
    "projects": ("door", "projects"), "project": ("door", "projects"),
    "join": ("door", "projects"),
    "switch": ("door", "projects"),
    "sources": ("door", "sources"), "source": ("door", "sources"),
    "results": ("door", "results"), "result": ("door", "results"),
    "artifacts": ("door", "artifacts"), "assets": ("door", "artifacts"),
    "menu": ("door", "menu"), "commands": ("door", "menu"), "cmds": ("door", "menu"),
    "history": ("door", "history"), "hist": ("door", "history"),
    "remote": ("door", "remote"), "remotes": ("door", "remote"),
    # node-network (2026-09-29): Network / nodes and Local, same words as the face
    "network": ("door", "remote"), "nodes": ("door", "remote"),
    "local": ("door", "local"),
    "daemonsetup": ("door", "daemonsetup"), "remote-setup": ("door", "daemonsetup"),
    "phone": ("door", "daemonsetup"),
    "files": ("files", None), "file": ("files", None),
    "explorer": ("files", None), "vfs": ("files", None),
}


def _persist_panel_side(host: Any, side: str) -> None:
    """Write an explicit ``--set`` / ``--left`` / ``--right`` through the host seam."""
    setter = getattr(host, "set_panel_side", None)
    if callable(setter):
        setter(side, persist=True)


def _panel_targets_help() -> str:
    return ("[dim]open a panel:[/dim] "
            "[cyan]/panel home|projects|skills|docs|bookmarks|images|wiki|tasks|"
            "jobs|farm|roster|seatmake|gigwork|plan|git|files|sources|results[/cyan] "
            "[dim](· [/dim][cyan]/panel off[/cyan][dim] to close · --set left|right on TUI)[/dim]")


def _parse(tokens: list[str], console: Any) -> tuple[bool, bool, Optional[str], Optional[str], bool]:
    """Return ``(want_on, want_off, view, side, error)`` from the arg tokens.

    ``error`` is set for a malformed option (a bad ``--set``); the handler then
    warns-and-stops rather than half-applying. An *unknown* flag is tolerated (a
    warning, parse continues)."""
    want_on = False
    want_off = False
    view: Optional[str] = None
    side: Optional[str] = None
    error = False
    k = 0
    while k < len(tokens):
        t = tokens[k].lower()
        if t in ("off", "close", "hide"):
            want_off = True
        elif t in ("on", "open", "show"):
            want_on = True
        elif t in ("--image", "--images", "--locker"):
            view = "locker"
            want_on = True
        elif t == "--left":
            side = "left"
            want_on = True
        elif t == "--right":
            side = "right"
            want_on = True
        elif t in ("--set", "--side", "--dock"):
            if k + 1 < len(tokens) and tokens[k + 1].lower() in ("left", "right"):
                side = tokens[k + 1].lower()
                want_on = True
                k += 1
            else:
                console.print("[yellow]/file-tab --set needs 'left' or 'right'[/yellow]")
                error = True
        elif t.startswith("-"):
            console.print(f"[yellow]ignoring unknown option {tokens[k]}[/yellow]")
        else:
            view = t
            want_on = True
        k += 1
    return want_on, want_off, view, side, error


def _resolve_file_view_path(console: Any, state: Any, raw: str) -> Optional[Path]:
    """Resolve a user path, jailed to the project root (like ``/editthis``)."""
    from xlii.project_paths import PathOutsideProject, resolve_project_path

    project = getattr(state, "project", None)
    root = getattr(project, "project_root", None) if project is not None else None
    if root is None:
        console.print("[dim]/file-view needs a project — run it in [cyan]xlii code[/cyan][/dim]")
        return None
    try:
        path = resolve_project_path(raw, Path(str(root)), cwd=getattr(state, "shell_cwd", None))
    except PathOutsideProject:
        console.print(f"[red]refused — outside the project root:[/red] {raw}")
        return None
    if path.is_dir():
        console.print(f"[red]not a file (it's a directory):[/red] {raw}")
        return None
    return path


def _no_host_message(console: Any) -> None:
    console.print(
        "[dim]panel commands need a surface with a panel host — run "
        "[cyan]xlii code --tui[/cyan], [cyan]xlii scratch --tauri[/cyan], "
        "or [cyan]xlii serve --face[/cyan].[/dim]"
    )


def open_door(console: Any, scheme: str, *, hint: str = "") -> None:
    """Open the ``scheme://`` doorway in Pane 2 — the shared opener for panel
    verbs on other commands (``/gigwork panel`` → ``open_door(…, "gigwork")``),
    so this module stays the one command home for the panel-host seam. Off the
    TUI it nudges (with the caller's inline ``hint`` when given) instead of
    failing."""
    from xlii.tui import panels

    if panels.current_panel_host() is None:
        extra = f" {hint}" if hint else ""
        console.print(
            "[dim]this panel needs the full-screen TUI — run "
            f"[cyan]xlii code --tui[/cyan] (or [cyan]/tui[/cyan]) first.{extra}[/dim]"
        )
        return
    if panels.open_doorway(scheme):
        console.print(f"[green]✓[/green] [cyan]{scheme}[/cyan] panel")
    else:
        console.print("[yellow]couldn't open the panel[/yellow]")


def _cmd_file_view(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    state = ctx.get("state")
    if not state:
        console.print("[red]No active REPLState[/red]")
        return True

    from xlii.tui import panels

    tokens = line.split()[1:]
    if not tokens:
        console.print(f"[yellow]usage:[/yellow] {_FILE_VIEW_USAGE}")
        return True

    path = _resolve_file_view_path(console, state, tokens[0])
    if path is None:
        return True

    if panels.current_panel_host() is None:
        _no_host_message(console)
        return True

    if panels.show_file_view(path):
        console.print(f"[green]✓[/green] viewing [cyan]{path.name}[/cyan]")
    else:
        console.print("[yellow]couldn't open the file view[/yellow]")
    return True


def _cmd_file_tab(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    state = ctx.get("state")
    if not state:
        console.print("[red]No active REPLState[/red]")
        return True

    from xlii.tui import panels

    tokens = line.split()[1:]  # drop the leading '/file-tab'
    want_on, want_off, view, side, error = _parse(tokens, console)
    if error:
        return True  # malformed option already warned; do nothing rather than half-apply

    known = panels.panel_views()
    if view is not None and view not in known:
        avail = ", ".join(known) or "(none)"
        console.print(f"[yellow]unknown view '{view}'[/yellow] — available: [cyan]{avail}[/cyan]")
        return True

    host = panels.current_panel_host()
    if host is None:
        _no_host_message(console)
        return True

    if side is not None:
        _persist_panel_side(host, side)

    open_now = host.is_open()
    cur_side = host.current_side() or "right"

    if want_off:
        if open_now:
            panels.hide_panel()
            console.print("[green]✓[/green] file panel closed")
        else:
            console.print("[dim]file panel already closed[/dim]")
        return True

    requested_open = want_on or view is not None or side is not None
    if not requested_open:
        # bare /file-tab — open the one file explorer (the kernel Dock), same as `/file-tab vfs`.
        side_for = side or cur_side or "right"
        if panels.show_panel(side_for, "vfs", state=state):
            console.print(f"[green]✓[/green] files [dim]{side_for}[/dim]")
        else:
            console.print("[yellow]couldn't open the file panel[/yellow]")
        return True

    target_side = side or cur_side or "right"
    if view == "locker":
        ok = panels.show_gallery(side=target_side)
        label = "gallery"
    elif view in (None, "explorer", "vfs"):
        # One file explorer: the kernel Dock. `/file-tab`, `/file-tab explorer`, and
        # `/file-tab vfs` all dock the same Dock surface — the legacy tree (show_tree) is retired
        # as the default so there's a single file-tab the chips can drive.
        ok = panels.show_panel(target_side, "vfs", state=state)
        label = "files"
    else:
        # any other registered view (e.g. the transcript surface) docks generically.
        ok = panels.show_panel(target_side, view, state=state)
        label = view
    if ok:
        console.print(
            f"[green]✓[/green] [cyan]{label}[/cyan] panel docked "
            f"[dim]{target_side}[/dim] — select a file to attach it for the next turn"
        )
    else:
        console.print("[yellow]couldn't open the file panel[/yellow]")
    return True


def _cmd_panel(line: str, ctx: dict[str, Any]) -> bool:
    """/panel <target> — open a content panel: a content-type doorway (skills/docs/bookmarks/images/
    wiki/tasks/jobs) in Pane 2, or the file explorer. Bare ``/panel`` opens the file explorer (the
    old ``/panel`` alias's behaviour); ``/panel off`` closes the panel; ``/panel ?`` lists targets."""
    console = ctx["console"]
    state = ctx.get("state")
    if not state:
        console.print("[red]No active REPLState[/red]")
        return True

    from xlii.tui import panels

    tokens = line.split()[1:]  # drop the leading '/panel'
    target: Optional[str] = None
    want_off = False
    want_list = False
    side: Optional[str] = None
    k = 0
    while k < len(tokens):
        t = tokens[k].lower()
        if t in ("off", "close", "hide"):
            want_off = True
        elif t in ("?", "help", "list", "--help", "-h"):
            want_list = True
        elif t == "--left":
            side = "left"
        elif t == "--right":
            side = "right"
        elif t in ("--set", "--side", "--dock"):
            if k + 1 < len(tokens) and tokens[k + 1].lower() in ("left", "right"):
                side = tokens[k + 1].lower()
                k += 1
            else:
                console.print("[yellow]/panel --set needs 'left' or 'right'[/yellow]")
                return True
        elif t.startswith("-"):
            console.print(f"[yellow]ignoring unknown option {tokens[k]}[/yellow]")
        elif target is None:
            target = t
        k += 1

    if want_list:
        console.print(_panel_targets_help())
        return True

    host = panels.current_panel_host()
    if host is None:
        _no_host_message(console)
        return True

    if side is not None:
        _persist_panel_side(host, side)

    if want_off:
        if panels.hide_panel():
            console.print("[green]✓[/green] panel closed")
        else:
            console.print("[dim]panel already closed[/dim]")
        return True

    # bare /panel opens the file explorer — the old /panel alias & bare /file-tab default.
    kind, scheme = _PANEL_TARGETS.get(target or "files", ("", None))
    if not kind:
        console.print(f"[yellow]unknown panel '{target}'[/yellow]")
        console.print(_panel_targets_help())
        return True

    if kind == "files":
        target_side = side or host.current_side() or "right"
        if panels.show_panel(target_side, "vfs", state=state):
            console.print(
                f"[green]✓[/green] files [dim]{target_side}[/dim] — "
                "select a file to attach it for the next turn"
            )
        else:
            console.print("[yellow]couldn't open the file panel[/yellow]")
        return True

    # a content-type doorway — open scheme:// in Pane 2 (mounts the Dock if none is docked). The
    # doorway's side follows the app's current dock side, so --set is a no-op here (files only).
    if panels.open_doorway(scheme or ""):
        console.print(f"[green]✓[/green] [cyan]{target}[/cyan] panel")
    else:
        console.print("[yellow]couldn't open the panel[/yellow]")
    return True


_PREVIEW_USAGE = "/preview [file|folder]"


def _cmd_preview(line: str, ctx: dict[str, Any]) -> bool:
    """``/preview [file|folder]`` — look at a picture without moving anything.
    On the face a card over the tape with the folder's pictures under it (the
    server answers this line before it reaches here); in a terminal the inline
    preview where the terminal can draw one, else the path. Bare: the latest
    made picture. A relative name is read where you stand."""
    console = ctx["console"]
    state = ctx.get("state")
    extra = line.split(maxsplit=1)
    rest = extra[1].strip() if len(extra) > 1 else ""
    from xlii.image_preview import resolve_preview

    root = getattr(getattr(state, "project", None), "project_root", None)
    base = getattr(state, "shell_cwd", None) or root
    files, index, where, problem = resolve_preview(rest, root, state, base=Path(base) if base else None)
    if problem:
        console.print(f"[yellow]preview: {escape_markup(problem)}[/yellow]")
        return True
    p = files[index]
    console.print(f"{escape_markup(p)}  [dim]({index + 1}/{len(files)} in {escape_markup(where)})[/dim]")
    try:
        from xlii.terminal_image import has_local_preview, maybe_preview

        if has_local_preview():
            maybe_preview(p, enabled=True, backend="auto", console=console, force=True)
    except Exception:  # noqa: BLE001 — the path line above is the answer where nothing can draw
        pass
    return True


def _cmd_home(line: str, ctx: dict[str, Any]) -> bool:
    """``/home`` — the home hub (alias for ``/panel home``); ``/home brain`` and
    ``/home <provider> …`` show and switch the home brain (brain-on-the-line H1)."""
    from xlii.home_brain import is_brain_request

    extra = line.split(maxsplit=1)
    rest = extra[1] if len(extra) > 1 else ""
    if is_brain_request(rest):
        return _home_brain(rest, ctx)
    return _cmd_panel(f"/panel home {rest}".rstrip(), ctx)


def _home_brain(rest: str, ctx: dict[str, Any]) -> bool:
    """Show or switch the home brain. A switch merges into ``home`` (never
    replaces it), is confirmed naming both brains, refuses an unset key by
    name, and re-points the live session so the next turn answers on it."""
    import copy

    from rich.markup import escape

    from xlii.chat_backend import GigError
    from xlii.config import GlobalConfig
    from xlii.home_brain import (
        HOME_USAGE,
        brain_status,
        parse_home_args,
        rebind_session,
        set_home,
        switch_line,
    )
    from xlii.ui import confirm

    console = ctx["console"]
    state = ctx.get("state")
    agent = state.agent if state else ctx.get("agent")
    try:
        req = parse_home_args(rest)
    except GigError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        console.print(f"[dim]{escape(HOME_USAGE)}[/dim]")
        return True
    cfg = GlobalConfig.load()
    if req.show:
        for ln in brain_status(cfg):
            console.print(escape(ln))
        return True
    if req.then is not None and not req.provider:
        # the brains after the first (mojo-knows-its-house K6): no switch, no spend moves
        from xlii.home_brain import set_then

        try:
            then = set_then(cfg, req.then)
        except GigError as e:
            console.print(f"[red]{escape(str(e))}[/red]")
            return True
        if req.dry_run:
            console.print("[dim]--dry-run: nothing written[/dim]")
            return True
        cfg.save()
        if agent is not None:
            # the file's whole home block comes in, and as the file's: left a plain copy, the
            # session's next save wrote it back over a home switched elsewhere since
            adopt = getattr(agent.cfg, "adopt_from", None)
            if callable(adopt):
                adopt(cfg, ("home",))
            else:
                agent.cfg.home = copy.deepcopy(cfg.home)
        console.print("then: " + (escape(", ".join(then)) if then else "none")
                      + " [dim](a one-off turn the brain before refuses is answered by the next)[/dim]")
        return True
    old_home = copy.deepcopy(getattr(cfg, "home", None) or {})
    old_gig = copy.deepcopy(getattr(cfg, "gigwork", None) or {})
    try:
        diff = set_home(cfg, req.provider, model=req.model, workers=req.workers,
                        cache_ttl=req.cache_ttl)
        if req.then is not None:
            from xlii.home_brain import set_then

            set_then(cfg, req.then)
    except GigError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return True
    for key, before, after in diff.changes:
        console.print(f"  [dim]{escape(key)}: {escape(repr(before))} → {escape(repr(after))}[/dim]")
    for note in diff.notes:
        console.print(f"  [yellow]{escape(note)}[/yellow]")
    if not diff.changed:
        console.print(f"[dim]brain already {escape(diff.after)} — nothing to change[/dim]")
        return True
    if req.dry_run:
        console.print("[dim]--dry-run: nothing written[/dim]")
        return True
    if diff.before.split(" · ")[0] != diff.after.split(" · ")[0] and not req.yes:
        if not confirm(f"switch the home brain {diff.before} → {diff.after}? "
                       f"spend moves to that account [y/N] "):
            console.print("[dim]kept the brain as it was[/dim]")
            return True
    cfg.save()
    if agent is not None:
        live = agent.cfg
        adopt = getattr(live, "adopt_from", None)
        if callable(adopt):
            adopt(cfg, ("home", "gigwork"))
        elif live is not cfg:
            live.home = copy.deepcopy(cfg.home)
            live.gigwork = copy.deepcopy(cfg.gigwork)
        try:
            rebind_session(agent, live, state)
            from xlii.repl_cmds.switch import reseat_after_rebind

            reseat_after_rebind(state, agent)     # typed in a seat's room: the room keeps its seat's brain
        except Exception as e:  # noqa: BLE001 — undo, then say why
            cfg.home, cfg.gigwork = old_home, old_gig
            cfg.save()
            if callable(adopt):
                adopt(cfg, ("home", "gigwork"))
            elif live is not cfg:
                live.home, live.gigwork = copy.deepcopy(old_home), copy.deepcopy(old_gig)
            console.print(f"[red]switch undone — the session could not start on "
                          f"{escape(diff.after)}: {escape(str(e))}[/red]")
            return True
    console.print(f"[dim]{escape(switch_line(diff))}[/dim]")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="panel",
            handler=_cmd_panel,
            description="Open a side panel — home/projects/skills/docs/… (TUI or face)",
            usage=_PANEL_USAGE,
            category="knowledge",
            repls=["code", "chat"],
        )
    )
    register_repl_command(
        REPLCommand(
            name="preview",
            handler=_cmd_preview,
            description="Look at a picture (the folder's pictures with it) without moving a panel",
            usage=_PREVIEW_USAGE,
            category="knowledge",
            repls=["code", "chat"],
        )
    )
    register_repl_command(
        REPLCommand(
            name="home",
            handler=_cmd_home,
            description="The home hub panel; /home brain shows and /home <provider> switches the home brain",
            usage="/home [brain | <provider> [--model m] [--workers pool|home] [--ttl 5m|1h] [--dry-run] [--yes]]",
            category="knowledge",
            repls=["code", "chat"],
        )
    )
    register_repl_command(
        REPLCommand(
            name="file-tab",
            aliases=["filetab"],
            handler=_cmd_file_tab,
            description="Dock the file explorer; select an item to attach it (TUI) — prefer /panel",
            usage=_USAGE,
            category="knowledge",
        )
    )
    register_repl_command(
        REPLCommand(
            name="file-view",
            aliases=["fileview"],
            handler=_cmd_file_view,
            description="Open the file-tab panel to a file's contents (TUI)",
            usage=_FILE_VIEW_USAGE,
            category="knowledge",
        )
    )
