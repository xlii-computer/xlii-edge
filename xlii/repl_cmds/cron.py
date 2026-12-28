"""``/cron`` — REPL surface for owner timers (Phase 1 / C1, speak-easy #36)."""

from __future__ import annotations

import shlex
from typing import Any

from rich.markup import escape

from xlii.commands import REPLCommand, register_repl_command

_USAGE = (
    "/cron [list [--state S] | show <id> | stop <id> | "
    "add <task> (--at ISO | --every N | --daily HH:MM) "
    "[--max-firings N] [--until ISO] [--daily-cap N] [--spend-cap USD] [key=value ...]]"
)


def _parse_add_tokens(tokens: list[str]) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, str]]:
    from xlii import cron as C

    if not tokens:
        raise C.CronError("usage: /cron add <task> (--at ISO | --every N | --daily HH:MM) [caps] [key=value ...]")

    task = tokens[0]
    rest = tokens[1:]
    sched: dict[str, Any] = {}
    max_firings: int | None = None
    until: str | None = None
    daily_cap: int = C.DEFAULT_DAILY_CAP
    spend_cap: float = C.DEFAULT_SPEND_CAP
    task_args: dict[str, str] = {}

    i = 0
    while i < len(rest):
        tok = rest[i]

        def _val() -> str:
            nonlocal i
            if i + 1 >= len(rest):
                raise C.CronError(f"{tok} requires a value")
            i += 1
            return rest[i]

        if tok == "--at":
            if sched:
                raise C.CronError("choose only one of --at, --every, or --daily")
            sched = {"kind": C.KIND_ONCE, "at": _val()}
        elif tok == "--every":
            if sched:
                raise C.CronError("choose only one of --at, --every, or --daily")
            raw = _val()
            try:
                mins = int(raw)
            except ValueError:
                raise C.CronError(f"--every expects integer minutes, got {raw!r}") from None
            sched = {"kind": C.KIND_EVERY, "minutes": mins}
        elif tok == "--daily":
            if sched:
                raise C.CronError("choose only one of --at, --every, or --daily")
            sched = {"kind": C.KIND_DAILY, "time": _val()}
        elif tok == "--max-firings":
            raw = _val()
            try:
                max_firings = int(raw)
            except ValueError:
                raise C.CronError(f"--max-firings expects an integer, got {raw!r}") from None
        elif tok == "--until":
            until = _val()
        elif tok == "--daily-cap":
            raw = _val()
            try:
                daily_cap = int(raw)
            except ValueError:
                raise C.CronError(f"--daily-cap expects an integer, got {raw!r}") from None
        elif tok == "--spend-cap":
            raw = _val()
            try:
                spend_cap = float(raw)
            except ValueError:
                raise C.CronError(f"--spend-cap expects a number, got {raw!r}") from None
        elif tok == "--arg":
            raw = _val()
            if "=" not in raw:
                raise C.CronError(f"--arg expects key=value, got {raw!r}")
            k, _, v = raw.partition("=")
            task_args[k.strip()] = v
        elif "=" in tok and not tok.startswith("-"):
            k, _, v = tok.partition("=")
            task_args[k.strip()] = v
        else:
            raise C.CronError(f"unexpected argument: {tok!r}")
        i += 1

    if not sched:
        raise C.CronError("choose one of --at, --every, or --daily")
    if sched.get("kind") == C.KIND_ONCE and max_firings is None:
        max_firings = 1

    budget = {
        "max_firings": max_firings,
        "until": until,
        "daily_cap": daily_cap,
        "spend_cap": spend_cap,
    }
    return task, sched, budget, task_args


def cron_line(line: str, ctx: dict[str, Any]) -> tuple[bool, str]:
    from xlii import cron as C

    try:
        parts = shlex.split(line)
    except ValueError as e:
        return False, f"cron: {e}"
    rest = parts[1:] if parts and parts[0].lstrip("/") == "cron" else parts
    if not rest or rest[0] == "list":
        state = None
        if len(rest) >= 3 and rest[1] == "--state":
            state = rest[2]
        return True, C.format_timer_list(C.list_timers(state=state))

    verb = rest[0]
    if verb == "show":
        if len(rest) < 2:
            return False, "usage: /cron show <id>"
        try:
            rec = C.get_timer(rest[1])
        except C.CronError as e:
            return False, f"cron: {e}"
        if rec is None:
            return False, f"cron: no timer named {rest[1]!r}"
        return True, C.format_timer_detail(rec)

    if verb == "stop":
        if len(rest) < 2:
            return False, "usage: /cron stop <id>"
        try:
            rec = C.stop_timer(rest[1])
        except C.CronError as e:
            return False, f"cron: {e}"
        return True, f"stopped {rec['id']} ({rec['last_result']})"

    if verb == "add":
        project = ctx.get("project")
        proj_root = getattr(project, "project_root", None) if project is not None else None
        try:
            task, sched, budget, task_args = _parse_add_tokens(rest[1:])
            rec = C.add_timer(
                task=task,
                schedule=sched,
                budget=budget,
                args=task_args,
                project_root=proj_root,
                console=ctx.get("console"),
            )
        except C.CronError as e:
            return False, f"cron: {e}"
        return True, f"armed {rec['id']}  task={rec['payload']['task']}  next={rec['next_due']}"

    return False, f"usage: {_USAGE}"


def _cron_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    try:
        ok, text = cron_line(line, ctx)
    except Exception as e:  # noqa: BLE001 — a slash never ends the session
        ok, text = False, f"cron: {type(e).__name__}: {e}"
    if console is not None:
        console.print(escape(text) if ok else f"[red]{escape(text)}[/red]")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="cron",
            handler=_cron_handler,
            description="Owner timers: add, list, show, and stop scheduled durable stock tasks.",
            usage=_USAGE,
            category="general",
            repls=["code", "chat"],
        )
    )
