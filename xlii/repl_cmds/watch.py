"""``/watch`` — the watch engine's door from inside a session.

The same verbs as ``xlii watch`` (add · rm · list · tick · show · trigger ·
trips · thesis · calibration), parsed by the same argparse tree, printed on
the session's console. The radar pane prefills these lines (pin, drop, a
trigger, tick), so the review-before-run law holds: a pane never writes
the radar; the command does.
"""

from __future__ import annotations

import argparse
import io
import shlex
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

from xlii.commands import REPLCommand, register_repl_command


class _Quiet(argparse.ArgumentParser):
    """argparse that raises instead of exiting the process."""

    def error(self, message: str) -> None:  # noqa: D401 — argparse hook
        raise ValueError(message)

    def exit(self, status: int = 0, message: str | None = None) -> None:  # noqa: D401
        raise ValueError((message or "").strip() or "usage")


def _parser() -> argparse.ArgumentParser:
    from xlii.cmds import watch as W

    p = _Quiet(prog="/watch", add_help=False)
    sub = p.add_subparsers(dest="cmd", required=True)
    # the CLI's own tree, so /watch and xlii watch never drift
    W.register(sub)
    return p


def _watch_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    try:
        tail = shlex.split(line)[1:]
    except ValueError as e:
        if console is not None:
            console.print(f"[red]/watch: {e}[/red]")
        return True
    if not tail or tail[0] in ("help", "-h", "--help"):
        if console is not None:
            console.print(
                "[dim]usage:[/dim] /watch list · add <SUBJECT> [--label L] [--pin] · rm <SUBJECT> · tick [--force] · "
                "show [SUBJECT] [--hours N]\n"
                "[dim]       /watch trigger add <SUBJECT> --cross L [--direction above|below] | --move PCT "
                "[--action brief|task|both] [--repeat] [--xmpp] · trigger rm <id> · trigger list · trips[/dim]\n"
                "[dim]       /watch thesis add <SUBJECT> --above L | --below L | --move PCT [--down] | --beats T "
                "--days N --prob P · thesis list|rm|resolve · calibration[/dim]"
            )
        return True
    from xlii.cmds import watch as W

    out = io.StringIO()
    rc = 0
    # argparse's own help/usage and the CLI handlers both print on the process
    # stdout; everything is captured here and carried to the session's console
    # (what a face or TUI shows), as plain text — rich's ANSI converted back
    with redirect_stdout(out), redirect_stderr(out):
        try:
            ns = _parser().parse_args(["watch", *tail])   # the CLI tree hangs under its own `watch` word
        except ValueError as e:
            rc = 1
            out.write(f"/watch: {e}\n")
            ns = None
        if ns is not None:
            try:
                rc = int(ns.func(ns) or 0)
            except Exception as e:  # noqa: BLE001 — a slash never ends the session
                rc = 1
                out.write(f"/watch: {type(e).__name__}: {e}\n")
    text = out.getvalue().rstrip()
    if console is not None:
        if text:
            from rich.text import Text

            console.print(Text.from_ansi(text))
        elif rc:
            console.print("[red]/watch: failed[/red]")
    del W
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="watch",
            handler=_watch_handler,
            description="The watch engine: radar, triggers, trips, theses — the same verbs as `xlii watch`.",
            usage="/watch list|add|rm|tick|show|trigger|trips|thesis|calibration …",
            category="general",
            repls=["code", "chat"],
        )
    )
