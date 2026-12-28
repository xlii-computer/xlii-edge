"""``/page`` — ``xlii page`` from inside a session (proposals/onion-pages.md,
the face panel). The onion pane prefills these lines; the owner reads one and
sends it.

The same parser and the same handlers as the CLI (``xlii/cmds/page.py``), so
the two can never drift: the line is split like a shell line, parsed, run, and
what the command printed lands on the console. ``/page serve`` is refused here
— it runs until stopped, which is a terminal's job, not a turn's.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import shlex
from typing import Any

from rich.markup import escape

from xlii.commands import REPLCommand, register_repl_command


def run_page(line: str) -> tuple[int, str]:
    """Run one ``/page …`` line; ``(exit code, what it printed)``."""
    try:
        argv = shlex.split(line)[1:]
    except ValueError as e:
        return 1, f"/page: {e}"
    if argv[:1] == ["serve"]:
        return 1, "/page serve runs until stopped — start it in a terminal: xlii page serve"
    from xlii.cmds.page import register

    parser = argparse.ArgumentParser(prog="/", add_help=False, exit_on_error=False)
    register(parser.add_subparsers(dest="command"))
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            args = parser.parse_args(["page", *argv])
            code = int(args.func(args) or 0)
    except SystemExit as e:                       # argparse's usage error (it prints first)
        code = int(e.code or 0) if isinstance(e.code, int) else 2
    except argparse.ArgumentError as e:
        print(f"/page: {e}", file=out)
        code = 2
    return code, out.getvalue().rstrip() or ("usage: /page publish|ls|unpublish|deal|inbox|key|pay …"
                                             if not argv else "")


def _handler(line: str, ctx: dict[str, Any]) -> bool:
    code, text = run_page(line)
    console = ctx.get("console")
    if console is not None and text:
        console.print(f"[red]{escape(text)}[/red]" if code else escape(text))
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="page",
            handler=_handler,
            description="Onion pages: publish, client links, answers, keys, payment (the onion panel prefills it).",
            usage="/page publish|ls|unpublish|deal|inbox|key|pay …",
            category="general",
            repls=["code", "chat"],
        )
    )
