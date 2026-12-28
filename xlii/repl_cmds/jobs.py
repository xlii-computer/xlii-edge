"""`/jobs` — list · inspect · cancel session-owned background jobs (Vector J).

The engine + registry live in :mod:`xlii.jobs`; this is the REPL surface only.
Jobs are dispatched by their producers (``/tasks --background`` today; III's
Conductor registers ``fleet`` jobs on the same registry tomorrow) and notify on
completion via the live console. Session-scoped — they die with the session,
never a daemon.

    /jobs            list active + recent jobs
    /jobs show <id>  one job's detail (+ result preview)
    /jobs cancel <id>  request cancellation (cooperative)
    /jobs clear      forget finished jobs
    /jobs approve <d-id> [--request <r-id>]           the owner's yes to a waiting durable job
    /jobs deny <d-id> [--request <r-id>] [reason]     the owner's no: the job fails by name

``approve`` / ``deny`` answer a durable job (``d-…``, :mod:`xlii.job_runs`)
that waits on the owner (J3); they work with or without a live session, and
refuse anywhere but the owner's own input (a task step, a background job).
"""

from __future__ import annotations

from typing import Any, Optional

from rich.text import Text

from xlii import jobs as J
from xlii.commands import REPLCommand, register_repl_command


def _short(text: str, limit: int = 120) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _result_text(result: Any) -> str:
    """The human-useful bit of a job result — a pipeline's carry, else ``str``."""
    carry = getattr(result, "carry", None)
    if carry is not None:
        return str(carry)
    return str(result) if result is not None else ""


def _job_text(job: J.BackgroundJob) -> Text:
    """One glanceable line: ``⠹ t1  task build  running  4s · A1 ✓ A2 ⠹``."""
    status_style = J._STATUS_STYLE.get(job.status, "")
    t = Text("  ")
    t.append(f"{job.glyph} ", style=status_style)
    t.append(job.job_id, style="cyan")
    t.append(f"  {job.kind}", style=J._KIND_STYLE.get(job.kind, ""))
    if job.name and job.name != job.kind:
        t.append(f" {job.name}", style="bold")
    t.append(f"  {job.status}", style=status_style or "dim")
    t.append(f"  {job.elapsed():.0f}s", style="dim")
    if job.progress:
        done, total = job.progress
        t.append(f"  {done}/{total}", style="dim")
    if job.detail:
        t.append(f"  · {job.detail}", style="dim")
    if job.error:
        t.append(f"  — {job.error}", style="red")
    return t


def _do_list(console: Any, reg: J.JobRegistry) -> None:
    jobs = reg.jobs()
    if not jobs:
        console.print("[dim]no background jobs — /tasks run --background '<pipe>' to start one[/dim]")
        return
    active = [j for j in jobs if j.active]
    head = f"[bold]background jobs[/bold] [dim]({len(active)} active · session-scoped)[/dim]"
    console.print(head)
    for job in jobs:
        console.print(_job_text(job))


def _do_show(console: Any, reg: J.JobRegistry, rest: str) -> None:
    job_id = rest.split()[0] if rest.split() else ""
    if not job_id:
        console.print("[dim]usage:[/dim] [cyan]/jobs show <id>[/cyan]")
        return
    job = reg.get(job_id)
    if job is None:
        console.print(f"[yellow]no job {job_id}[/yellow] [dim](/jobs to list)[/dim]")
        return
    console.print(_job_text(job))
    if job.status == J.DONE:
        preview = _short(_result_text(job.result))
        if preview:
            console.print(f"  [dim]result:[/dim] {preview}")


def _do_cancel(console: Any, reg: J.JobRegistry, rest: str) -> None:
    job_id = rest.split()[0] if rest.split() else ""
    if not job_id:
        console.print("[dim]usage:[/dim] [cyan]/jobs cancel <id>[/cyan]")
        return
    if reg.cancel(job_id):
        console.print(f"[dim][jobs] cancel requested for {job_id} "
                      "(running work finishes; its result is discarded)[/dim]")
    else:
        console.print(f"[yellow]nothing to cancel for {job_id}[/yellow] "
                      "[dim](unknown id, or already finished)[/dim]")


def _do_clear(console: Any, reg: J.JobRegistry) -> None:
    n = reg.clear_finished()
    console.print(f"[dim][jobs] cleared {n} finished job{'' if n == 1 else 's'}[/dim]")


_USAGE = (
    "[dim]usage:[/dim] [cyan]/jobs[/cyan] · [cyan]show <id>[/cyan] · "
    "[cyan]cancel <id>[/cyan] · [cyan]clear[/cyan] · "
    "[cyan]approve <d-id> [--request <r-id>][/cyan] · "
    "[cyan]deny <d-id> [--request <r-id>] [reason][/cyan]"
)


def _parse_answer(rest: str) -> tuple[str, Optional[str], str]:
    """``<d-id> [--request <r-id>] [reason …]`` → (id, request, reason)."""
    words = rest.split()
    job_id = words[0] if words else ""
    request: Optional[str] = None
    reason: list[str] = []
    i = 1
    while i < len(words):
        if words[i] == "--request" and i + 1 < len(words):
            request = words[i + 1]
            i += 2
            continue
        if words[i].startswith("--request="):
            request = words[i].split("=", 1)[1] or None
            i += 1
            continue
        reason.append(words[i])
        i += 1
    return job_id, request, " ".join(reason)


def _do_answer(console: Any, ctx: dict[str, Any], verb: str, rest: str) -> None:
    """``/jobs approve|deny``: the owner's answer to a durable job waiting on
    them. Every answer, refused or not, is told to the answer listener (the
    face settles its row on it, never on the click)."""
    from rich.markup import escape

    from xlii import job_runs

    job_id, request, reason = _parse_answer(rest)
    if not job_runs.is_durable_id(job_id):
        console.print(f"[dim]usage:[/dim] [cyan]/jobs {verb} <d-id> [--request <r-id>]"
                      f"{' [reason]' if verb == 'deny' else ''}[/cyan] "
                      "[dim](a durable job waiting on you — /jobs lists them)[/dim]")
        return
    verdict = "approved" if verb == "approve" else "denied"
    before = job_runs.load(job_id) or {}
    if job_runs.is_question(before):
        verdict = "yes" if verb == "approve" else "no"   # an owner step's answer (J5)
    try:
        if verb == "approve":
            rec = job_runs.approve(job_id, request)
        else:
            rec = job_runs.deny(job_id, request, reason=reason)
    except job_runs.JobRunError as e:
        console.print(f"[yellow]/jobs {verb}: {escape(str(e))}[/yellow]")
        job_runs.notify_answer(job_id=job_id, request=request, verdict=verdict, ok=False, text=str(e))
        return
    if verb == "deny" and rec.get("state") == job_runs.QUEUED:
        # an owner step's no is an answer, not a failure: the job goes on
        what = rec.get("answered") or {}
        try:
            job_runs.spawn_runner(job_id)
            tail = "running it now"
        except OSError as e:
            tail = f"the next runner pass runs it (runner did not start: {e})"
        text = f"▶ {job_id} answered no to step {what.get('step')}: {what.get('command')} — {tail}"
        console.print(f"[green]▶ {job_id} answered no[/green] [dim]step {escape(str(what.get('step')))}:[/dim] "
                      f"{escape(str(what.get('command')))} [dim]— {escape(tail)} · jobs://{job_id}[/dim]")
        job_runs.notify_answer(job_id=job_id, request=request or what.get("request"), verdict=verdict,
                               ok=True, text=text)
        return
    if verb == "deny":
        text = f"✗ {job_id} failed — {rec.get('error') or ''}"
        console.print(f"[red]✗ {job_id} failed[/red] [dim]— {escape(str(rec.get('error') or ''))}[/dim]")
        job_runs.notify_answer(job_id=job_id, request=request, verdict=verdict, ok=True, text=text)
        return
    what = rec.get("approved") or {}
    try:
        job_runs.spawn_runner(job_id)
        tail = "running it now" if rec.get("state") == job_runs.QUEUED else job_runs.waiting_note(rec)
    except OSError as e:
        tail = f"the next runner pass runs it (runner did not start: {e})"
    text = f"▶ {job_id} approved step {what.get('step')}: {what.get('command')} — {tail}"
    console.print(f"[green]▶ {job_id} approved[/green] [dim]step {escape(str(what.get('step')))}:[/dim] "
                  f"{escape(str(what.get('command')))} [dim]— {escape(tail)} · jobs://{job_id}[/dim]")
    job_runs.notify_answer(job_id=job_id, request=request or what.get("request"), verdict=verdict,
                           ok=True, text=text)


def _print_owner_asks(console: Any) -> int:
    """Durable jobs waiting on the owner, first: the ask verbatim and the answers."""
    from rich.markup import escape

    from xlii import job_runs

    try:
        asks = job_runs.owner_asks()
    except Exception:  # noqa: BLE001 — an unreadable runs dir hides the asks, never the list
        return 0
    for rec in asks:
        console.print(f"[bold yellow]{escape(job_runs.ask_line(rec))}[/bold yellow]")
        for line in job_runs.show_excerpt(rec):   # an owner step's text: never answered blind
            console.print(f"  [dim]│[/dim] {escape(line)}", markup=True, highlight=False)
        console.print(f"  [cyan]{escape(job_runs.approve_line(rec))}[/cyan] [dim]·[/dim] "
                      f"[cyan]{escape(job_runs.deny_line(rec))}[/cyan] [dim][reason][/dim]")
    return len(asks)


def _jobs_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    if console is None:
        return True
    parts = line.split(maxsplit=2)
    sub = parts[1].strip().lower() if len(parts) > 1 else "list"
    rest = parts[2].strip() if len(parts) > 2 else ""
    if sub in ("approve", "deny"):
        _do_answer(console, ctx, sub, rest)
        return True
    if sub in ("", "list", "ls"):
        _print_owner_asks(console)

    state = ctx.get("state")
    reg: Optional[J.JobRegistry] = J.get_registry(state)
    if reg is None:
        console.print("[dim](no live session — background jobs need a running REPL)[/dim]")
        return True

    if sub in ("", "list", "ls"):
        _do_list(console, reg)
    elif sub in ("show", "info", "status"):
        _do_show(console, reg, rest)
    elif sub == "cancel":
        _do_cancel(console, reg, rest)
    elif sub == "clear":
        _do_clear(console, reg)
    elif sub in ("help", "-h", "--help"):
        console.print(_USAGE)
    else:
        console.print(f"[yellow]unknown /jobs subcommand: {sub}[/yellow]")
        console.print(_USAGE)
    return True


def register() -> None:
    # Visibility (Q4): register the frame-tab fallback through A1's published seam
    # so jobs show in the input-frame tabs even before S places the profile-bar
    # call line (J4). Best-effort no-op if the seam isn't present — safe day 1.
    J.register_job_seams()
    register_repl_command(
        REPLCommand(
            name="jobs",
            handler=_jobs_handler,
            description="List, inspect, or cancel session-owned background jobs (/tasks --background, fleets); "
                        "approve or deny a durable job waiting on you.",
            usage="/jobs [show <id> | cancel <id> | clear | approve <d-id> [--request <r-id>] | "
                  "deny <d-id> [--request <r-id>] [reason]]",
            category="general",
            repls=["code", "chat"],
        )
    )
