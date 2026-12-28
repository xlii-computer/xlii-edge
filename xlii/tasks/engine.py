"""Task pipeline runner and step executors."""

from __future__ import annotations

import json
import subprocess
import threading
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.failure_class import RetrySignal, shell_signal

from .model import (
    DEFAULT_CARRY_MAX_CHARS,
    KIND_AGENT,
    KIND_EACH,
    KIND_OWNER,
    KIND_SEAT,
    KIND_SHELL,
    KIND_SLASH,
    KIND_WAIT,
    PREV_TOKEN,
    RAW_TOKEN,
    Emitter,
    Pipeline,
    PipelineOutcome,
    Step,
    StepOutcome,
    TaskParseError,
    TaskRun,
    _CHECKPOINT_UNSET,
    _noop,
)
from .parse import (
    _TOKEN_RE,
    card_choices,
    edge_max,
    edges_by_from,
    loop_edges,
    loop_key,
    references_prev,
    split_branch_ids,
    split_taskplus_trailer,
    step_index_maps,
    substitute,
    truncate_for_inject,
)
from .store import save_run

# Reentrancy stamp for startup-task (and any other "don't fire while a pipe
# is running" guard). Thread-local so a background job doesn't poison the
# foreground REPL, and nested run_pipeline calls nest correctly.
_PIPELINE_DEPTH = threading.local()


def pipeline_in_flight() -> bool:
    """True while ``run_pipeline`` is executing on this thread."""
    return getattr(_PIPELINE_DEPTH, "n", 0) > 0


# --------------------------------------------------------------------------- #
#  Step executors
# --------------------------------------------------------------------------- #

def _last_assistant_text(agent: Any) -> str:
    """The most recent assistant message content (run_turn returns "" when the
    text was streamed live, but the real content still lands in history)."""
    for entry in reversed(getattr(agent, "history", None) or []):
        if entry.get("role") == "assistant" and entry.get("content"):
            return str(entry["content"])
    return ""


def _run_shell_step(
    cmd: str, stdin_carry: str, cwd: Optional[str], watch: Any = None,
) -> tuple[str, int, str]:
    """Run a shell command, piping the carry to stdin. Returns (stdout, rc, stderr).

    ``watch`` (the durable runner's step-process seam, ``ctx["step_watch"]``)
    supplies extra ``Popen`` arguments and is told when the step's process
    starts and ends, so a later runner can find it."""
    if watch is not None:
        return _run_watched_shell(cmd, stdin_carry, cwd, watch)
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=cwd,
            input=stdin_carry,
            capture_output=True,
            text=True,
            errors="replace",  # a branch/step emitting non-UTF-8 bytes must not raise
        )
    except OSError as e:
        return "", 1, f"shell error: {e}"
    return (proc.stdout or ""), proc.returncode, (proc.stderr or "")


def _run_watched_shell(cmd: str, stdin_carry: str, cwd: Optional[str], watch: Any) -> tuple[str, int, str]:
    try:
        proc = subprocess.Popen(
            cmd, shell=True, cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace", **watch.popen_kwargs(),
        )
    except OSError as e:
        return "", 1, f"shell error: {e}"
    watch.started(proc.pid)
    try:
        out, err = proc.communicate(input=stdin_carry)
    finally:
        watch.finished(proc.pid)
    return (out or ""), proc.returncode, (err or "")


def _record_shell_capture(state: Any, cmd: str, stdout: str, stderr: str,
                          rc: int, cwd: Optional[str]) -> None:
    """Feed a pipeline shell step into the session's shell-capture seam — the same
    ``record_last_shell`` the interactive ``!cmd`` path uses.

    Without this, ``state.last_shell`` still held the last *interactive* command,
    so ``ls -al |> /shum`` summarized the PREVIOUS shell output (an off-by-one
    lag), and post-pipeline ``/shum``·``/shplain``·``/replay``·``?>`` were stale
    too. Recording here makes a pipeline shell step "the last shell command",
    exactly as if it had been typed with ``!``. Best-effort: capture must never
    fail a step.
    """
    if state is None:
        return
    try:
        from xlii.shell_toolkit import record_last_shell
        from xlii.turn_events import ShellRan

        record_last_shell(state, ShellRan(
            command=cmd,
            cwd=Path(cwd) if cwd else Path.cwd(),
            stdout=stdout,
            stderr=stderr,
            returncode=rc,
            source="user_bang",   # a task step is user-authored, like a ! escape
        ))
    except Exception:
        # Recording the step's shell event is bookkeeping; the step itself already ran.
        pass


def _agent_prompt(body: str, carry: str, args: Optional[dict[str, str]] = None) -> str:
    """Build the agent turn text: bind ``{{prev}}`` + any declared ``{{param}}``;
    when the author did not place ``{{prev}}`` explicitly, the carry is appended
    under a fence so the common case needs no placeholder."""
    text = substitute(body, {"prev": carry, **(args or {})}, kind=KIND_AGENT)
    if not references_prev(body) and carry:
        return f"{text}\n\n--- piped input ---\n{carry}"
    return text


def _run_agent_step(agent: Any, prompt: str) -> tuple[str, bool, str]:
    if agent is None:
        return "", False, "agent steps need a live session"
    try:
        text, _dirty, _stats = agent.run_turn(prompt)
    except Exception as e:  # noqa: BLE001 — surface any turn failure as a step error
        return "", False, f"agent error: {e}"
    if not text:
        text = _last_assistant_text(agent)
    return (text or ""), True, ""


def _scrape_slash_output(state: Any, slash_line: str) -> tuple[str, bool]:
    """Dispatch a slash command and capture its text output (the carry).

    ⮕ Seam #3 (interaction-layer-II merge contract): this is THE single capture
    chokepoint that *consumes* Vector B's capturing-console primitive. B owns the
    long-lived implementation (``shell_toolkit.run_capturing`` / ``capture_output``
    + the typed ``last_output`` buffer); at integration this body becomes a call
    to that seam so there is exactly one capturing console.
    """
    from xlii.commands import dispatch_repl_command
    from xlii.shell_toolkit import capturing_console

    con = capturing_console()
    ctx = {**state.as_context_dict(), "console": con}
    handled = bool(dispatch_repl_command(slash_line, ctx))
    return con.export_text().strip("\n"), handled


# --------------------------------------------------------------------------- #
#  Security gate
# --------------------------------------------------------------------------- #

def _confirm_step(console: Any, prompt: str) -> bool:
    """Confirm-before-run gate. Fails closed (no/EOF → don't run)."""
    from xlii.tools import _confirm

    try:
        if console is not None:
            console.print(prompt, markup=False)
            answer = _confirm("run? (y/N): ")
        else:
            answer = _confirm(prompt + "\nrun? (y/N): ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in ("y", "yes")


# --------------------------------------------------------------------------- #
#  The runner
# --------------------------------------------------------------------------- #

def validate_pipeline(pipeline: Pipeline, ctx: dict[str, Any],
                      args: Optional[dict[str, str]] = None) -> list[str]:
    """Fail-fast checks before anything runs: unknown slash commands, bad slash
    bodies, a seat step's seat that is not on the roster or carries traffic
    (J5; a ``{{param}}`` seat is checked when ``args`` binds it). Shell/agent
    steps are always well-formed once parsed."""
    from xlii.commands import find_repl_command
    from xlii.job_steps import seat_step_refusals

    repl = _repl_scope(ctx)
    active_role = ctx.get("active_role") or getattr(ctx.get("state"), "active_role", None)
    errs: list[str] = []
    try:
        step_index_maps(pipeline)
    except TaskParseError as e:
        errs.append(str(e))
    from .parse import walk_steps

    for i, step in walk_steps(pipeline.steps):   # an each block's body too (J5b)
        if step.kind != KIND_SLASH:
            continue
        if not step.body.lstrip().startswith("/"):
            errs.append(f"step {i}: slash step must start with '/' (got {step.body!r})")
            continue
        # Strip the carry token before lookup so the first word resolves cleanly.
        probe = step.body.replace(PREV_TOKEN, "").replace(RAW_TOKEN, "")
        if find_repl_command(probe, repl=repl, active_role=active_role) is None:
            token = probe.split(maxsplit=1)[0] if probe.split() else step.body
            errs.append(f"step {i}: unknown slash command {token}")
    errs.extend(seat_step_refusals(pipeline, args))
    from .parse import loop_max_refusals

    errs.extend(loop_max_refusals(pipeline, args))
    return errs


def _repl_scope(ctx: dict[str, Any]) -> str:
    state = ctx.get("state")
    scope = ctx.get("command_scope") or getattr(state, "command_scope", None)
    if scope:
        return scope
    return "chat" if ctx.get("persona") or getattr(state, "persona", None) else "code"


def _resolve_cwd(ctx: dict[str, Any]) -> Optional[str]:
    state = ctx.get("state")
    cwd = getattr(state, "shell_cwd", None) if state is not None else None
    if not cwd:
        project = getattr(state, "project", None) or ctx.get("project")
        cwd = getattr(project, "project_root", None) if project is not None else None
    return str(cwd) if cwd else None


def _always_asks(cls: str) -> bool:
    """A class the task gate stops on whatever ``yes`` says: network, system,
    and irreversible — a command that cannot be undone ran under ``--yes``,
    freeball or a startup ``--auto`` (security audit 2026-11 rank 10; the same
    rule as ``tool_context.shell_command_needs_confirm``)."""
    from xlii.shellgate import IRREVERSIBLE, MODIFIES_SYSTEM, NETWORK

    return cls in (NETWORK, MODIFIES_SYSTEM, IRREVERSIBLE)


def _classify_one(cmd: str, cwd: Optional[str]) -> str:
    """The shell gate's reason for one command ("classified as network", …), or ""."""
    try:
        from xlii.shellgate import classify_command

        cls = classify_command(cmd, Path(cwd) if cwd else None)
    except Exception:
        return "could not classify shell command"
    return f"classified as {cls}" if _always_asks(cls) else ""


def _classify_branches(resolved_branches: list[tuple[str, str]], cwd: Optional[str]) -> str:
    """The gate reason for a split whose branch the shell gate classifies network
    or system ("" when none is) — the same check a plain shell step gets."""
    for bid, cmd in resolved_branches:
        try:
            from xlii.shellgate import classify_command

            cls = classify_command(cmd, Path(cwd) if cwd else None)
        except Exception:
            return f"branch {bid}: could not classify shell command"
        if _always_asks(cls):
            return f"branch {bid} classified as {cls}"
    return ""


def _taskplus_branch_error(
    trailer: Optional[dict[str, Any]],
    outs: dict[str, str],
) -> str:
    """Return a detail string when verdict routing fails; \"\" when ok."""
    if not trailer:
        return "missing TASK+ trailer (branch required)"
    branch = trailer.get("branch")
    if not isinstance(branch, str) or not branch.strip():
        return "TASK+ trailer missing branch"
    key = branch.strip()
    if key not in outs:
        return f"TASK+ branch {key!r} unmatched"
    return ""


def _jev_route_branch(
    route: dict[str, Any],
    carry: str,
    outs: dict[str, str],
) -> tuple[Optional[str], str]:
    """Derive a branch key from a Jev typed verdict — no writer in the loop.

    ``route`` is the step's ``[step.route]`` map (already validated by the parser).
    ``carry`` is the plugin step's raw output (Jev's JSON body). Returns
    ``(branch_key, "")`` on success or ``(None, detail)`` on any routing failure —
    the caller fails closed (a routing failure never falls through linearly).

    Verdict → branch:
      * ``choice`` → the chosen key IS the branch (edges named to match);
        ``min_confidence`` fails closed below it.
      * ``noul`` / ``score`` → ``threshold`` picks ``above`` vs ``below``.
    """
    answer_name = str(route.get("answer") or "").strip()
    try:
        data = json.loads(carry)
    except (json.JSONDecodeError, TypeError):
        return None, "route: step output is not JSON (expected a jev.* verdict)"
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, dict):
        return None, "route: verdict has no 'answers' map"
    ans = answers.get(answer_name)
    if not isinstance(ans, dict):
        return None, f"route: no answer named {answer_name!r} in the verdict"

    if "threshold" in route:
        # noul / score → numeric threshold. noul carries its value in ``noul``;
        # score in ``score``. Read whichever the answer provides.
        val = ans.get("noul", ans.get("score"))
        try:
            fval = float(val)
        except (TypeError, ValueError):
            return None, f"route: answer {answer_name!r} has no numeric noul/score"
        side = "above" if fval >= float(route["threshold"]) else "below"
        key = str(route.get(side) or "").strip()
        if key not in outs:
            return None, f"route: {side} branch {key!r} has no matching edge"
        return key, ""

    # choice → the chosen key is the branch.
    choice = ans.get("choice")
    if not isinstance(choice, str) or not choice.strip():
        return None, f"route: answer {answer_name!r} is not a choice verdict"
    if "min_confidence" in route:
        try:
            conf = float(ans.get("confidence"))
        except (TypeError, ValueError):
            conf = 0.0
        if conf < float(route["min_confidence"]):
            return None, (
                f"route: choice {choice!r} confidence {conf:.2f} below "
                f"min_confidence {float(route['min_confidence']):.2f}"
            )
    key = choice.strip()
    if key not in outs:
        return None, f"route: choice {key!r} has no matching edge (edges: {sorted(outs)})"
    return key, ""


def _resolve_next_index(
    i: int,
    step: Step,
    ok: bool,
    *,
    id_to_index: dict[str, int],
    n_steps: int,
    keep_going: bool,
) -> Optional[int]:
    """0-based index of the next step, or ``None`` to stop the run."""
    if step.kind == KIND_SHELL:
        if ok and step.on_success:
            return id_to_index[step.on_success]
        if not ok and step.on_failure:
            return id_to_index[step.on_failure]
    if ok or keep_going or step.continue_on_error:
        nxt = i + 1
        return nxt if nxt < n_steps else n_steps
    return None


def _arm_bindings(carries: dict[str, str]) -> dict[str, str]:
    return {f"arm.{bid}": carry for bid, carry in carries.items()}


def _join_digest(order: list[str], carries: dict[str, str], oks: dict[str, bool]) -> str:
    parts: list[str] = []
    for bid in order:
        status = "ok" if oks.get(bid) else "fail"
        parts.append(f"### arm {bid} ({status})\n{carries.get(bid, '')}".rstrip())
    return "\n\n".join(parts)


def _resolve_split_branches(
    step: Step, steps: list[Step], id_to_index: dict[str, int],
    inject: str, task_args: dict[str, str],
) -> list[tuple[str, str]]:
    """Resolve each branch's shell command ONCE (with the carry substituted), so the
    gate shows exactly what will run and there is no resolve-after-confirm gap."""
    return [
        (bid, substitute(steps[id_to_index[bid]].body,
                         {"prev": inject, **task_args}, kind=KIND_SHELL))
        for bid in step.split
    ]


def _run_split_shell(
    bid: str, cmd: str, inject: str, cwd: Optional[str], *,
    cancel_event: Optional[threading.Event] = None,
    procs: Optional[dict[str, subprocess.Popen]] = None,
    procs_lock: Optional[threading.Lock] = None,
    watch: Any = None,
) -> tuple[str, str, int, str]:
    if cancel_event is not None and cancel_event.is_set():
        return bid, "", 1, "cancelled"
    try:
        proc = subprocess.Popen(
            cmd, shell=True, cwd=cwd,
            stdin=subprocess.PIPE if inject else None,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace",
            **(watch.popen_kwargs() if watch is not None else {}),
        )
    except OSError as e:
        return bid, "", 1, f"shell error: {e}"
    if watch is not None:
        watch.started(proc.pid)
    try:
        return _await_split_shell(bid, proc, inject, cancel_event, procs, procs_lock)
    finally:
        if watch is not None:
            watch.finished(proc.pid)


def _await_split_shell(
    bid: str, proc: subprocess.Popen, inject: str,
    cancel_event: Optional[threading.Event],
    procs: Optional[dict[str, subprocess.Popen]],
    procs_lock: Optional[threading.Lock],
) -> tuple[str, str, int, str]:
    if procs is not None and procs_lock is not None:
        with procs_lock:
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                proc.communicate()
                return bid, "", 1, "cancelled"
            procs[bid] = proc
    out, err = proc.communicate(input=inject or None)
    return bid, out or "", proc.returncode, err or ""


def _run_split(
    step: Step,
    resolved_branches: list[tuple[str, str]],
    id_to_index: dict[str, int],
    inject: str,
    cwd: Optional[str],
    cap: int,
    watch: Any = None,
    done: Optional[dict[str, str]] = None,
    signals: Optional[dict[str, Any]] = None,
    on_branch_done: Optional[Callable[[str, str], None]] = None,
    held: Optional[set[str]] = None,
) -> tuple[bool, str, dict[str, str], list[StepOutcome], str]:
    """Run the branches not already in ``done`` (id → carry of a branch that
    finished ok on an earlier attempt, reused and never re-run). A failed
    branch's "try later" (:func:`xlii.failure_class.shell_signal`) lands in
    ``signals`` when given. ``on_branch_done(id, carry)`` is called on this
    thread as each branch finishes ok, so a durable run records it at once.
    A branch in ``held`` (a durable job's gate is waiting on the owner for it)
    does not run; it counts as not ok, with the detail "waiting on the owner"."""
    import concurrent.futures

    from xlii.failure_class import shell_signal

    done = dict(done or {})
    held = set(held or ()) - set(done)
    branches = [bid for bid, _cmd in resolved_branches]
    cmd_of = dict(resolved_branches)
    to_run = [b for b in branches if b not in done and b not in held]
    workers = max(1, min(cap, len(to_run) or 1))
    cancel_event = threading.Event() if step.policy == "first_ok" else None
    procs: dict[str, subprocess.Popen] = {}
    procs_lock = threading.Lock()
    winner: Optional[str] = next((b for b in branches if b in done), None) if step.policy == "first_ok" else None
    winner_lock = threading.Lock()
    if winner is not None:
        to_run = []

    def _one(bid: str) -> tuple[str, str, int, str]:
        return _run_split_shell(
            bid, cmd_of[bid], inject, cwd,
            cancel_event=cancel_event, procs=procs, procs_lock=procs_lock, watch=watch,
        )

    raw: dict[str, tuple[str, int, str]] = {b: (done[b], 0, "") for b in branches if b in done}
    raw.update({b: ("", 1, "held") for b in held})
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        futs = [ex.submit(_one, b) for b in to_run]
        for fut in concurrent.futures.as_completed(futs):
            bid, out, rc, err = fut.result()
            raw[bid] = (out, rc, err)
            if rc == 0 and on_branch_done is not None:
                on_branch_done(bid, out)
            if step.policy == "first_ok" and rc == 0:
                with winner_lock:
                    if winner is None:
                        winner = bid
                        if cancel_event is not None:
                            cancel_event.set()
                            with procs_lock:
                                for other, proc in list(procs.items()):
                                    if other != bid:
                                        try:
                                            proc.kill()
                                        except OSError:
                                            # The sibling already exited -- the split is being torn down anyway.
                                            pass
                break
    finally:
        ex.shutdown(wait=(step.policy != "first_ok"), cancel_futures=(step.policy == "first_ok"))

    carries: dict[str, str] = {}
    oks: dict[str, bool] = {}
    outcomes: list[StepOutcome] = []
    for bid in branches:
        out, rc, err = raw.get(bid, ("", 1, "cancelled"))
        ok = rc == 0
        carry = out
        detail = "cancelled" if err == "cancelled" else ("" if ok else f"exit {rc}")
        if bid in done:
            detail = "finished earlier"
        elif bid in held:
            detail = "waiting on the owner"
        elif not ok and err != "cancelled" and signals is not None:
            sig = shell_signal(rc, out, err)
            if sig is not None:
                signals[bid] = (sig, _last_text_line(err) or _last_text_line(out))
        if not ok and err and err not in ("cancelled", "held"):
            carry = (out + ("\n" if out else "") + "[stderr] " + err.strip()).strip()
        carries[bid] = carry
        oks[bid] = ok
        outcomes.append(StepOutcome(
            id_to_index[bid] + 1, KIND_SHELL, cmd_of[bid], carry, ok, detail=detail,
        ))

    split_ok = all(oks.values()) if step.policy == "all" else any(oks.values())
    if step.policy == "first_ok" and split_ok and winner is not None:
        merged = carries[winner]
    else:
        merged = _join_digest(branches, carries, oks)
    detail = "" if split_ok else f"split policy '{step.policy}' not met"
    return split_ok, merged, carries, outcomes, detail


def _last_text_line(text: str) -> str:
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip()[:300]
    return ""


def _retry_wait(sid: str, decl: dict, sig: Any, error: str) -> dict:
    """The PipelineOutcome.retry a durable runner turns into a wait."""
    return {"step": sid, "class": sig.cls, "after": sig.after, "error": error,
            "every": decl.get("every", ""), "for": decl.get("for", "")}


def run_pipeline(
    pipeline: Pipeline,
    ctx: dict[str, Any],
    *,
    carry0: str = "",
    start_index: int = 0,
    keep_going: bool = False,
    yes: bool = False,
    confirm_shell: bool = True,
    carry_max_chars: Optional[int] = DEFAULT_CARRY_MAX_CHARS,
    emit: Optional[Emitter] = None,
    run: Optional[TaskRun] = None,
    xli_dir: Optional[Path] = None,
    args: Optional[dict[str, str]] = None,
    on_checkpoint: Optional[Callable[[TaskRun], None]] = None,
) -> PipelineOutcome:
    """Execute a pipeline sequentially, threading the carry.

    Security: a carry that has passed through an **agent** step is treated as
    untrusted; the first shell/slash step downstream then prompts even under
    ``yes`` — unless ``confirm_shell`` is False (the explicit opt-out).

    Outcome semantics:
      - ``PipelineOutcome.ok`` indicates the run was not stopped by a
        non-continue failure/block.
      - ``PipelineOutcome.had_errors`` indicates at least one step failed.
      - With ``keep_going=True`` or ``continue_on_error=True``, it is valid to
        return ``ok=True`` and ``had_errors=True`` in the same outcome.

    Checkpoints: every cursor move hands ``run`` to ``on_checkpoint`` when one is
    given (a durable job record, :mod:`xlii.job_runs`), else writes it under
    ``xli_dir`` (``/tasks resume``). An exception raised by ``on_checkpoint``
    stops the run there and propagates — the durable runner's fencing.
    """
    depth = getattr(_PIPELINE_DEPTH, "n", 0)
    _PIPELINE_DEPTH.n = depth + 1
    try:
        return _run_pipeline_body(
            pipeline, ctx,
            carry0=carry0, start_index=start_index, keep_going=keep_going,
            yes=yes, confirm_shell=confirm_shell, carry_max_chars=carry_max_chars,
            emit=emit, run=run, xli_dir=xli_dir, args=args,
            on_checkpoint=on_checkpoint,
        )
    finally:
        _PIPELINE_DEPTH.n = depth


def _run_pipeline_body(
    pipeline: Pipeline,
    ctx: dict[str, Any],
    *,
    carry0: str = "",
    start_index: int = 0,
    keep_going: bool = False,
    yes: bool = False,
    confirm_shell: bool = True,
    carry_max_chars: Optional[int] = DEFAULT_CARRY_MAX_CHARS,
    emit: Optional[Emitter] = None,
    run: Optional[TaskRun] = None,
    xli_dir: Optional[Path] = None,
    args: Optional[dict[str, str]] = None,
    on_checkpoint: Optional[Callable[[TaskRun], None]] = None,
    scope: Optional[dict[str, Any]] = None,
) -> PipelineOutcome:
    """The runner's body. ``scope`` (J5b) is set when this pipeline is an each
    block's body running one item: ``bindings`` (the item's ``{{scene.*}}``,
    ``{{each.prev.<id>.output}}`` and every level around it), ``taint`` (whose
    words each of those is) and ``keep_all`` (keep every body step's output)."""
    emit = emit or _noop
    saver = _checkpoint_saver(on_checkpoint, xli_dir)
    console = ctx.get("console")
    agent = ctx.get("agent") or getattr(ctx.get("state"), "agent", None)
    cwd = _resolve_cwd(ctx)

    carry = carry0
    outcomes: list[StepOutcome] = []
    # Restore the untrusted-carry flag on resume: if the original run blocked a
    # routed shell/slash arm because the carry had passed through an agent step,
    # a fresh run must re-assert that gate rather than silently execute the arm.
    untrusted_pending = bool(run.untrusted_pending) if run is not None else False
    # J1: a durable runner (ctx["durable"]) waits on a step that asks to be tried
    # later with a class its retry lists; elsewhere that step fails as before.
    durable = bool(ctx.get("durable"))
    retry_wait: Optional[dict] = None
    # J3: in a durable job a gate that would prompt asks the owner instead
    # (ctx["owner_gate"]); the run stops at that step and waits on the owner.
    owner_gate = ctx.get("owner_gate") if durable else None
    owner_wait: Optional[dict] = None
    # J5: a wait step whose look did not say one of its words yet.
    poll_wait: Optional[dict] = None
    ok_all = True
    had_errors = False
    failed_index: Optional[int] = None
    # Every step index we have entered this run — the loop bound. A back-edge
    # (on_failure/on_success or a verdict edge) that revisits an already-run step
    # is an unbounded cycle: no bounded-retry feature exists, so we fail closed on
    # the first revisit (proposals/task+plus.md — "caps are mandatory").
    visited: set[int] = set()
    entered: list[int] = []   # the order steps were entered, so a loop can forget its body (J5)

    steps = pipeline.steps
    id_to_index, step_ids = step_index_maps(pipeline)
    if run is not None and run.cursor_id:
        cid = run.cursor_id.strip()
        if cid in id_to_index:
            start_index = id_to_index[cid]
    branch_edges = edges_by_from(pipeline)
    verdict_routed_to = run.verdict_routed_to if run is not None else None
    # Declared param bindings (arg #1..n; {{prev}} stays the carry). Explicit args
    # win; else restore from the saved run so a resumed pipe still resolves {{name}}.
    task_args = dict(args) if args is not None else (dict(run.args) if run is not None else {})
    split_carries = dict(run.split_carries) if run is not None else {}
    split_env = _arm_bindings(split_carries)
    # J5: bounded loops (an edge with max) and {{steps.<id>.output}}.
    loop_max = {(e.from_id, e.branch): edge_max(e, task_args) for e in loop_edges(pipeline)}
    loop_spans = [(id_to_index[e.to_id], id_to_index[e.from_id], loop_key(e))
                  for e in loop_edges(pipeline)]
    loops: dict[str, int] = dict(run.loops) if run is not None else {}
    loop_passes: dict[str, int] = dict(run.loop_passes) if run is not None else {}
    outputs: dict[str, str] = dict(run.outputs) if run is not None else {}
    wanted_outputs = _referenced_outputs(pipeline)
    scope_b: dict[str, str] = dict((scope or {}).get("bindings") or {})
    scope_t: dict[str, str] = dict((scope or {}).get("taint") or {})
    if (scope or {}).get("keep_all"):
        wanted_outputs |= set(step_ids)
    # J5 review (H2): whose words an output is. A seat's, an agent's or an
    # untrusted look's output stays marked (step id -> who), and so does the
    # carry it became: any shell, slash or split step that reads it is gated
    # every time, a seat or a look that reads it gets it fenced.
    tainted: dict[str, str] = dict(run.untrusted_outputs) if run is not None else {}
    carry_taint: str = (run.carry_untrusted or "") if run is not None else ""

    def _iteration(at: int) -> int:
        """How many loop passes enclose step ``at`` so far: an approval inside
        a loop is bound to its pass (a money line asks again every time). The
        passes only grow (``loop_passes``), even when an inner loop's budget
        is given back by an outer one."""
        return sum(loop_passes.get(key, 0) for lo, hi, key in loop_spans if lo <= at <= hi)

    def _steps_env() -> dict[str, str]:
        # a named step that has no output (not run yet, or failed on this pass)
        # reads as empty, never as its literal token (L3)
        env = {f"steps.{sid}.output": "" for sid in wanted_outputs}
        env.update({f"steps.{sid}.output": text for sid, text in outputs.items()})
        return env

    def _taint_of(name: str) -> str:
        """Who a binding's words are, or "" (trusted)."""
        if name == "prev":
            return carry_taint
        if name.startswith("steps.") and name.endswith(".output"):
            who = tainted.get(name[len("steps."):-len(".output")], "")
            if who:
                return who
        return scope_t.get(name, "")

    def _tainted_refs(template: str) -> list[tuple[str, bool, str]]:
        """``(name, raw, who)`` for each untrusted binding *template* reads."""
        out: list[tuple[str, bool, str]] = []
        for m in _TOKEN_RE.finditer(template or ""):
            who = _taint_of(m.group(1))
            if who:
                out.append((m.group(1), bool(m.group(2)), who))
        return out

    # J5b review (M2): an each item's values a wait step's look takes as they
    # are — one shell-quoted token of a pinned observe action (an id, a
    # folder); the fence would become the value. The look's answer is then
    # marked as their words.
    item_data = set((scope or {}).get("data") or ())

    def _fenced(bindings: dict[str, str], template: str, *, keep: "set[str]" = frozenset()) -> dict[str, str]:
        """*bindings* with every untrusted value *template* reads inside the
        nonce fence — what a seat's ask or a look's line gets (H2) — except
        the names in *keep*."""
        from xlii.seat_caps import fence_untrusted

        out = dict(bindings)
        for name, _raw, who in _tainted_refs(template):
            if name in out and name not in keep:
                out[name] = fence_untrusted(who, str(out[name]))
        return out
    branch_indices = {id_to_index[b] for b in split_branch_ids(pipeline)}
    _cfg = ctx.get("cfg") or getattr(ctx.get("state"), "cfg", None)
    _max_workers = max(1, int(getattr(_cfg, "max_parallel_workers", None) or 4))

    def _skip_branches(n: Optional[int]) -> Optional[int]:
        while n is not None and n < len(steps) and n in branch_indices:
            n += 1
        return n

    i = _skip_branches(start_index)  # never begin *on* a branch step
    while i is not None and i < len(steps):
        step = steps[i]
        visited.add(i)
        entered.append(i)
        taken_edge: Optional[tuple[str, str]] = None   # (from id, branch) of a verdict edge taken here
        idx = i + 1
        incoming = carry  # the carry that FEEDS this step (preserved on failure)
        inject = truncate_for_inject(incoming, carry_max_chars)

        # ------------------------------------------------------------------ #
        #  T+P3 — split node: fan out to shell branches, join to one carry.
        # ------------------------------------------------------------------ #
        if step.is_split():
            # Resolve the branch commands ONCE so the gate shows exactly what runs
            # (an untrusted-carry review must see the real command, not "split[…]").
            resolved_branches = _resolve_split_branches(step, steps, id_to_index, inject,
                                                        {**task_args, **_steps_env(), **scope_b})
            branch_taint = {bid: _tainted_refs(steps[id_to_index[bid]].body) for bid in step.split}
            raw_branch = next(((bid, r) for bid, refs in branch_taint.items() for r in refs if r[1]), None)
            resolved = "split:\n" + "\n".join(f"  [{bid}] {cmd}" for bid, cmd in resolved_branches)
            emit("step_begin", index=idx, total=len(steps), kind="split", resolved=resolved)
            # J1: in a durable job, branches that finished ok on an earlier attempt
            # keep their carries and never run again.
            sid = step_ids[i]
            finished = list(run.split_done.get(sid, [])) if (run is not None and durable) else []
            done_before = {b: split_carries.get(b, "") for b in finished}
            # A split is a shell action — gate it once, the same way as a shell step:
            # a branch classified network/system/irreversible always confirms (refused when
            # confirm_shell is off); otherwise untrusted carry, or non-yes.
            # In a durable job (J3) each branch is gated on its own: a branch the
            # gate stops waits on the owner while the others run.
            held: dict[str, dict] = {}
            if raw_branch is not None:
                reason = (f"branch {raw_branch[0]}: raw stranger text in a command "
                          f"({{{{{raw_branch[1][0]}:raw}}}} is {raw_branch[1][2]}'s words)")
            elif owner_gate is not None and confirm_shell:
                for bid, cmd in resolved_branches:
                    if bid in done_before:
                        continue
                    why = _classify_one(cmd, cwd)
                    if not why and branch_taint.get(bid):
                        why = _untrusted_reason(branch_taint[bid])
                    if not why and untrusted_pending:
                        why = "carry passed through an agent step (untrusted)"
                    elif not why and not yes:
                        why = "split step"
                    if why:
                        ask = owner_gate.ask(bid, "split branch", cmd, why, split=sid,
                                             iteration=_iteration(i))
                        if ask is not None and ask.get("refused"):
                            # Never ask about what cannot be shown as it runs.
                            reason = f"branch {bid}: {ask['refused']}"
                            held = {}
                            break
                        if ask is not None:
                            held[bid] = ask
                else:
                    reason = ""
            else:
                reason = _classify_branches(
                    [(b, c) for b, c in resolved_branches if b not in done_before], cwd)
            if not reason and confirm_shell and owner_gate is None:
                tainted_refs = [r for refs in branch_taint.values() for r in refs]
                if tainted_refs:
                    reason = _untrusted_reason(tainted_refs)
                elif untrusted_pending:
                    reason = "carry passed through an agent step (untrusted)"
                elif not yes:
                    reason = "split step"
            if reason:
                if raw_branch is not None or owner_gate is not None or not (
                        confirm_shell and _confirm_step(console, _gate_prompt("split", resolved, reason))):
                    outcomes.append(StepOutcome(idx, "split", resolved, incoming, False,
                                                detail=f"blocked: {reason}", blocked=True))
                    emit("blocked", index=idx, reason=reason)
                    ok_all = False
                    had_errors = True
                    failed_index = i
                    _checkpoint(run, saver, cursor=i, status="failed", carry=incoming,
                                error=f"step {idx} blocked: {reason}",
                                untrusted_pending=untrusted_pending, split_carries=split_carries)
                    break
            untrusted_pending = False  # the gate (if any) has been cleared
            _split_cap = min(_max_workers, len(step.split))
            signals: dict[str, Any] = {}
            branch_done = None
            if run is not None and durable:
                def branch_done(bid: str, out: str, *, _sid: str = sid, _i: int = i,
                                _incoming: str = incoming) -> None:
                    # Record a finished branch the moment it finishes (fenced like
                    # any checkpoint): a crash mid-split never runs it again.
                    finished_ids = run.split_done.setdefault(_sid, [])
                    if bid not in finished_ids:
                        finished_ids.append(bid)
                    split_carries[bid] = out
                    _checkpoint(run, saver, cursor=_i, status="active", carry=_incoming, error="",
                                untrusted_pending=untrusted_pending, split_carries=split_carries)
            ok, step_carry, branch_carries, branch_outs, detail = _run_split(
                step, resolved_branches, id_to_index, inject, cwd, _split_cap,
                watch=ctx.get("step_watch"), done=done_before, signals=signals,
                on_branch_done=branch_done, held=set(held))
            branch_ok = {bid: o.ok for bid, o in zip(step.split, branch_outs)}
            if not ok:
                failed = [b for b in step.split if not branch_ok.get(b)]
                if failed and all(
                    b in signals and signals[b][0].cls in (steps[id_to_index[b]].retry.get("on") or [])
                    for b in failed
                ):
                    first_sig, line = signals[failed[0]]
                    after = max((signals[b][0].after or 0.0) for b in failed) or None
                    sig = RetrySignal(first_sig.cls, after)
                    if durable:
                        retry_wait = _retry_wait(sid, steps[id_to_index[failed[0]]].retry, sig, line)
                        detail = f"{detail}; branch {failed[0]} asked to retry on {sig.cls}"
                    else:
                        detail = f"{detail} — would retry on {sig.cls} (retry needs --durable)"
                if held:
                    # A held branch can still make the policy: under "all" only
                    # when every other failed branch asked to be tried later (they
                    # run again with it); under "first_ok" it may yet win.
                    unheld = [b for b in failed if b not in held]
                    if step.policy != "all" or all(
                        b in signals and signals[b][0].cls in (steps[id_to_index[b]].retry.get("on") or [])
                        for b in unheld
                    ):
                        first = next(b for b in step.split if b in held)
                        owner_wait = {**held[first],
                                      "also_waiting": [b for b in step.split if b in held and b != first]}
                        retryable = [b for b in unheld if b in signals]
                        if retryable:
                            # keep the siblings' backoff: they run again with the
                            # approved branch, not before their own wait is over
                            sib_sig, sib_line = signals[retryable[0]]
                            after = max((signals[b][0].after or 0.0) for b in retryable) or None
                            owner_wait["retry"] = _retry_wait(
                                sid, steps[id_to_index[retryable[0]]].retry,
                                RetrySignal(sib_sig.cls, after), sib_line)
                        retry_wait = None
                        detail = f"{detail}; branch {first} waits on the owner ({owner_wait.get('reason')})"
            if run is not None and durable:
                if ok:
                    run.split_done.pop(sid, None)
                else:
                    run.split_done[sid] = [b for b in step.split if branch_ok.get(b)]
            step_taint = ""   # a split's join is its shell branches' output
            outcomes.extend(branch_outs)
            outcomes.append(StepOutcome(idx, "split", resolved, step_carry, ok, detail=detail))
            emit("step_end", index=idx, kind="split", ok=ok, carry_len=len(step_carry), detail=detail)
            split_carries.update(branch_carries)
            split_env.update(_arm_bindings(branch_carries))
            # Proceed to the join, or fail closed (like a shell step) if the policy
            # failed — set continue_on_error / --keep-going to triage on failure.
            next_i = id_to_index[step.join] if (ok or keep_going or step.continue_on_error) else None
            if retry_wait is not None or owner_wait is not None:
                next_i = None  # a durable job waits here; nothing downstream runs
        elif step.kind == KIND_EACH:
            # J5b: the body once per item, in order; the cursor stays here
            # until every item is done (run.each holds the item and its run).
            from .each import run_each

            sid = step_ids[i]
            emit("step_begin", index=idx, total=len(steps), kind="each", resolved=step.raw)
            env = {**task_args, **split_env, **_steps_env(), **scope_b, "prev": incoming}
            env_taint = {name: who for name in env if (who := _taint_of(name))}
            res = run_each(
                pipeline=pipeline, step=step, step_ids=step_ids, sid=sid, run=run,
                checkpoint=partial(_each_checkpoint, run, saver, i, incoming,
                                   untrusted_pending, split_carries),
                ctx=ctx, incoming=incoming, env=env, env_taint=env_taint,
                outer_pass=_iteration(i), task_args=task_args,
                untrusted_pending=untrusted_pending, carry_taint=carry_taint, cwd=cwd,
                keep_going=keep_going, yes=yes, confirm_shell=confirm_shell,
                carry_max_chars=carry_max_chars, emit=emit,
            )
            step_carry, ok, detail, step_taint = res.carry, res.ok, res.detail, res.taint
            retry_wait, owner_wait, poll_wait = res.retry, res.owner, res.poll
            if retry_wait is None and owner_wait is None and poll_wait is None:
                untrusted_pending = res.untrusted_pending
            if res.stop:
                next_i = None   # waiting on a body step, or the list cannot be read
            elif verdict_routed_to == i and (ok or keep_going or step.continue_on_error):
                next_i = len(steps)        # a verdict arm runs, then the run stops
                verdict_routed_to = None
            else:
                next_i = _resolve_next_index(i, step, ok, id_to_index=id_to_index,
                                             n_steps=len(steps), keep_going=keep_going)
            if not res.stop:
                # every item ran (a failed one recorded under continue_on_error):
                # the list stands, with null for an item that failed
                if res.completed and sid in wanted_outputs:
                    outputs[sid] = step_carry
                elif not res.completed:
                    outputs.pop(sid, None)
                if res.completed and step_taint:
                    tainted[sid] = step_taint
                else:
                    tainted.pop(sid, None)
                if run is not None:
                    run.outputs = dict(outputs)
                    run.untrusted_outputs = dict(tainted)
            outcomes.append(StepOutcome(idx, KIND_EACH, step.raw, step_carry, ok, detail=detail,
                                        blocked=bool(owner_wait)))
            emit("step_end", index=idx, kind=KIND_EACH, ok=ok, carry_len=len(step_carry), detail=detail)
        else:
            branch_jump: Optional[int] = None
            branch_required_failed = False  # a required verdict could not be resolved
            step_taint = ""                 # whose words this step's output is (H2)
            bindings = {"prev": inject, **task_args, **split_env, **_steps_env(), **scope_b}
            if step.kind == KIND_SHELL:
                resolved = substitute(step.body, bindings, kind=KIND_SHELL)
            elif step.kind == KIND_SLASH:
                # a /play line takes each value as one token (shell-quoted, as
                # its parser reads it): a value never adds a word or a step (J5b H1)
                resolved = substitute(step.body, bindings,
                                      kind=KIND_SHELL if _is_play(step.body) else KIND_SLASH)
            elif step.kind == KIND_SEAT:
                # the seat receives exactly this text (a shell step's closing
                # newline is not part of a sentence); a stranger's words fenced
                resolved = substitute(step.body, _fenced({**bindings, "prev": inject.rstrip("\n")}, step.body),
                                      kind=step.kind)
            elif step.kind == KIND_OWNER:
                # the owner reads exactly this question
                resolved = substitute(step.body, {**bindings, "prev": inject.rstrip("\n")}, kind=step.kind)
            elif step.kind == KIND_WAIT:
                # a value fills one token of the /play line (shell-quoted), never a step
                resolved = substitute(step.body, _fenced(bindings, step.body, keep=item_data),
                                      kind=KIND_SHELL)
            else:
                # a look's answer that is the carry reaches the agent fenced, by
                # {{prev}} or piped (antigravity A3 review); a seat's or an
                # agent's reply stays as it reads today
                piped = inject
                if inject and carry_taint.startswith("look "):
                    from xlii.seat_caps import fence_untrusted

                    piped = fence_untrusted(carry_taint, inject)
                resolved = _agent_prompt(step.body, piped,
                                         _fenced({**task_args, **split_env, **_steps_env(), **scope_b},
                                                 step.body))

            emit("step_begin", index=idx, total=len(steps), kind=step.kind, resolved=resolved)

            # --- once: a recorded output is reused; a started step never runs twice ---
            once_key = step_ids[i] if (step.once and run is not None) else ""
            once_settled = _once_settled(run, once_key, incoming) if once_key else None
            if once_settled is not None and not once_settled[1]:
                branch_required_failed = True  # its effect is unknown: stop even under --keep-going

            # --- security gate (shell/slash only) ---
            # `yes` skips the ordinary "this is a shell step" nag, not
            # network/system/irreversible classification — those always confirm (or refuse
            # when confirm_shell is off).
            refs = _tainted_refs(step.body) if step.kind in (KIND_SHELL, KIND_SLASH) else []
            commandlike = step.kind == KIND_SHELL or (step.kind == KIND_SLASH and _is_play(step.body))
            raw_refs = [r for r in refs if r[1]] if commandlike else []
            # grok-film G3: a durable job's /play step plays through the instrument
            # door, headless. It never takes the carry (only through {{prev}},
            # which refs sees), so a seat's reply upstream does not gate it; a
            # stranger's value gates it unless it fills only a data param.
            durable_play = durable and step.kind == KIND_SLASH and _is_play(step.body)
            play_plans: list[str] = []
            play_verdict = ""
            gate_refs = refs
            if durable_play:
                from xlii.job_steps import play_data_param

                gate_refs = [r for r in refs if r[1] or not play_data_param(step.body, r[0])]
            play_why = (_play_fill_refusal(step.body, resolved, card_choices(pipeline.params))
                        if step.kind == KIND_SLASH and _is_play(step.body) else "")
            if (not play_why and not durable and step.kind == KIND_SLASH and _is_play(step.body)
                    and getattr(pipeline, "name", "") == "quentin-reel"):
                # its daily caps and its film's ledger are kept on the durable
                # door only (the plan gate and the play below): a console or
                # background run would play its paid lines past both (#65)
                play_why = ("quentin-reel runs as a durable job, where its daily caps are checked and its "
                            "film's ledger written: /tasks --durable quentin-reel …")
            if (raw_refs or play_why) and once_settled is None:
                # never asked about: the owner cannot read a command whose words
                # a stranger chose unquoted (H2), nor a /play line a value
                # turned into another line (J5b H1)
                why = play_why or (f"raw stranger text in a command ({{{{{raw_refs[0][0]}:raw}}}} is "
                                   f"{raw_refs[0][2]}'s words)")
                outcomes.append(StepOutcome(idx, step.kind, resolved, incoming, False,
                                            detail=f"blocked: {why}", blocked=True))
                emit("blocked", index=idx, reason=why)
                ok_all = False
                had_errors = True
                failed_index = i
                _checkpoint(run, saver, cursor=i, status="failed", carry=incoming,
                            error=f"step {idx} blocked: {why}",
                            untrusted_pending=untrusted_pending, split_carries=split_carries)
                break
            if step.kind in (KIND_SHELL, KIND_SLASH) and once_settled is None:
                reason = ""
                if step.kind == KIND_SHELL:
                    try:
                        from xlii.shellgate import classify_command

                        cls = classify_command(resolved, Path(cwd) if cwd else None)
                        if _always_asks(cls):
                            reason = f"classified as {cls}"
                    except Exception:
                        reason = "could not classify shell command"
                else:
                    try:
                        from xlii.instrument_run import owner_line_steps

                        plans = owner_line_steps(resolved)
                    except Exception:  # noqa: BLE001 — not a /play line: the usual gate
                        plans = []
                    if plans:
                        # a plan step (a paid render) is the owner's line: asked every time
                        reason = f"the owner's line ({', '.join(plans)}) — asked every time"
                        play_plans = plans
                if confirm_shell:
                    taint = ""
                    if gate_refs:
                        taint = _untrusted_reason(gate_refs)    # every time, cleared or not (H2)
                    elif untrusted_pending and not durable_play:
                        taint = "carry passed through an agent step (untrusted)"
                    if not reason:
                        reason = taint or ("" if yes else f"{step.kind} step")
                    elif taint:
                        # a class that always asks AND untrusted words in it: say both, so
                        # the untrusted rail stays visible (security audit 2026-11 rank 10)
                        reason = f"{reason}; {taint}"
                if reason and durable_play and play_plans and confirm_shell and owner_gate is not None:
                    # G3: the owner's line in a job — the exact filled line and its
                    # code-rendered preview (the price); yes plays it, no is an answer.
                    # One yes plays it once (review H1): a stamp says this pass was
                    # started; one with no result is asked again, never replayed.
                    from xlii.instrument_run import proposal_preview, proposal_price, replay_note

                    cap_blocked = ""
                    if getattr(pipeline, "name", "") == "quentin-reel":
                        from xlii.config import GlobalConfig
                        from xlii.quentin_spend import CapRefusal, check_line_cap

                        try:
                            check_line_cap(GlobalConfig.load(), resolved, seat="quentin")
                        except CapRefusal as e:
                            cap_blocked = str(e)
                    if cap_blocked:
                        reason = cap_blocked
                        owner_wait = None
                        play_verdict = "refused"
                    else:
                        play_key = f"{step_ids[i]}@{_iteration(i)}"
                        stamp = (run.plays.get(play_key) if run is not None else None) or {}
                        again = int(stamp.get("again") or 0) + 1 if stamp.get("state") == "started" else 0
                        if again:
                            from xlii import job_steps as _js

                            reason = (f"this paid line may already have been sent before the runner stopped "
                                      f"(started {stamp.get('at_iso', '?')}, no result recorded) — look at what "
                                      "the folder holds; approve to send it again")
                            note = replay_note(resolved, _js.desk_for(ctx), float(stamp.get("at") or 0))
                        else:
                            note = ""
                        play_verdict, owner_wait = owner_gate.plan(step_ids[i], resolved, reason,
                                                                   proposal_preview(resolved),
                                                                   iteration=_iteration(i), again=again,
                                                                   usd=proposal_price(resolved), replay=note)
                        if play_verdict == "yes" and run is not None:
                            # stamped (and written, fenced) before anything is sent
                            now = datetime.now(timezone.utc)
                            run.plays[play_key] = {"state": "started", "again": again, "at": now.timestamp(),
                                                   "at_iso": now.isoformat(timespec="seconds")}
                            _checkpoint(run, saver, cursor=i, status="active", carry=incoming, error="",
                                        untrusted_pending=untrusted_pending, split_carries=split_carries)
                        if owner_wait is not None and owner_wait.get("refused"):
                            reason = owner_wait["refused"]
                            owner_wait = None
                            play_verdict = "refused"
                        if play_verdict in ("yes", "no"):
                            reason = ""        # answered: the step plays, or takes its no
                if reason:
                    allowed = False
                    if play_verdict == "refused":
                        pass               # what cannot be shown faithfully is never asked
                    elif owner_wait is not None:
                        pass               # a plan line waits on the owner (above)
                    elif confirm_shell and owner_gate is not None:
                        # J3: no prompt in a durable job — the owner's recorded
                        # yes for this exact command, or the job waits on the owner.
                        owner_wait = owner_gate.ask(step_ids[i], step.kind, resolved, reason,
                                                    iteration=_iteration(i))
                        allowed = owner_wait is None
                        if owner_wait is not None and owner_wait.get("refused"):
                            reason = owner_wait["refused"]   # never ask about what cannot be shown
                            owner_wait = None
                    elif confirm_shell and _confirm_step(
                        console, _gate_prompt(step.kind, resolved, reason)
                    ):
                        allowed = True
                    if not allowed and owner_wait is not None:
                        detail = f"waiting on the owner: {reason}"
                        outcomes.append(StepOutcome(idx, step.kind, resolved, incoming, False,
                                                    detail=detail, blocked=True))
                        emit("blocked", index=idx, reason=detail)
                        ok_all = False
                        had_errors = True
                        failed_index = i
                        # Nothing of the step ran: the run stays active at it.
                        _checkpoint(run, saver, cursor=i, status="active", carry=incoming,
                                    error=detail, untrusted_pending=untrusted_pending,
                                    split_carries=split_carries)
                        break
                    if not allowed:
                        outcomes.append(StepOutcome(idx, step.kind, resolved, incoming, False,
                                                    detail=f"blocked: {reason}", blocked=True))
                        emit("blocked", index=idx, reason=reason)
                        ok_all = False
                        had_errors = True
                        failed_index = i
                        _checkpoint(run, saver, cursor=i, status="failed", carry=incoming,
                                    error=f"step {idx} blocked: {reason}",
                                    untrusted_pending=untrusted_pending, split_carries=split_carries)
                        break

            if untrusted_pending and step.kind in (KIND_SHELL, KIND_SLASH) and once_settled is None \
                    and not durable_play:
                untrusted_pending = False  # the gate (if any) has been cleared

            if once_key and once_settled is None:
                # Stamp before running: a kill mid-step leaves "started" with no output.
                run.once[once_key] = {"started": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                _checkpoint(run, saver, cursor=i, status="active", carry=incoming, error="",
                            untrusted_pending=untrusted_pending, split_carries=split_carries)

            # --- execute ---
            if once_settled is not None:
                step_carry, ok, detail = once_settled
                if ok and step.kind == KIND_AGENT:
                    untrusted_pending = True
            elif step.kind == KIND_SHELL:
                out, rc, err = _run_shell_step(resolved, inject, cwd, ctx.get("step_watch"))
                # The step is now "the last shell command" — /shum, /sh --transform,
                # /replay and ?> must read THIS output, not a previous command's.
                _record_shell_capture(ctx.get("state"), resolved, out, err, rc, cwd)
                ok = rc == 0
                step_carry = out
                detail = "" if ok else f"exit {rc}"
                if not ok and err:
                    detail = f"exit {rc}: {err.strip()[:300]}"
                    # --keep-going carries the (stderr-tagged) output onward.
                    if keep_going or step.continue_on_error:
                        step_carry = (out + ("\n" if out else "") + "[stderr] " + err.strip()).strip()
                if not ok and step.retry:
                    sig = shell_signal(rc, out, err)
                    if sig is not None and sig.cls in step.retry.get("on", []):
                        if durable:
                            retry_wait = _retry_wait(step_ids[i], step.retry, sig,
                                                     _last_text_line(err) or _last_text_line(out))
                            branch_required_failed = True  # wait here even under --keep-going
                        else:
                            detail = f"{detail} — would retry on {sig.cls} (retry needs --durable)"
            elif step.kind == KIND_SEAT:
                step_carry, ok, detail, sig = _run_seat_step(step, resolved, task_args, cwd, ctx)
                if ok:
                    untrusted_pending = True   # a brain's words, like an agent step's
                    step_taint = f"seat {_seat_name(step, task_args)}"
                    outs = branch_edges.get(step_ids[i])
                    if outs:
                        # a seat routes like an agent (H1): its reply ends with a
                        # TASK+ trailer naming an edge, or the run fails closed
                        step_carry, trailer = split_taskplus_trailer(step_carry)
                        route_err = _taskplus_branch_error(trailer, outs)
                        if route_err:
                            ok = False
                            detail = route_err
                            branch_required_failed = True
                        elif trailer.get("continue") is False:
                            branch_jump = len(steps)
                        else:
                            key = str(trailer["branch"]).strip()
                            branch_jump = id_to_index[outs[key]]
                            verdict_routed_to = branch_jump
                            taken_edge = (step_ids[i], key)
                elif sig is not None:
                    decl = _seat_retry(step)
                    if sig.cls in decl.get("on", []):
                        if durable:
                            retry_wait = _retry_wait(step_ids[i], decl, sig, detail)
                        else:
                            detail = f"{detail} — would retry on {sig.cls} (retry needs --durable)"
                if retry_wait is not None:
                    branch_required_failed = True   # wait here even under --keep-going
            elif step.kind == KIND_OWNER:
                show = substitute(step.owner.get("show", ""), bindings, kind=KIND_OWNER)
                if owner_gate is None:
                    step_carry, ok = incoming, False
                    detail = "an owner step waits on the owner: post the task with --durable"
                    branch_required_failed = True
                else:
                    verdict, question = owner_gate.question(step_ids[i], resolved, show,
                                                            iteration=_iteration(i))
                    if verdict is None:
                        owner_wait = question
                        detail = f"waiting on the owner: {resolved}"
                        outcomes.append(StepOutcome(idx, step.kind, resolved, incoming, False,
                                                    detail=detail, blocked=True))
                        emit("blocked", index=idx, reason=detail)
                        ok_all = False
                        had_errors = True
                        failed_index = i
                        _checkpoint(run, saver, cursor=i, status="active", carry=incoming,
                                    error=detail, untrusted_pending=untrusted_pending,
                                    split_carries=split_carries)
                        break
                    step_carry, ok, detail = verdict, True, ""
                    if verdict_routed_to == i:
                        verdict_routed_to = None   # an owner step routes itself
                    outs = branch_edges.get(step_ids[i]) or {}
                    if verdict in outs:
                        # an arm like an agent verdict's: it runs, then the run
                        # stops — unless the edge is a loop (the tail clears it)
                        branch_jump = id_to_index[outs[verdict]]
                        verdict_routed_to = branch_jump
                        taken_edge = (step_ids[i], verdict)
                    elif verdict == "no":
                        ok = False
                        detail = f"the owner said no: {resolved}"
                        branch_required_failed = True
            elif step.kind == KIND_WAIT:
                step_carry, ok, detail, word, answer = _run_wait_step(
                    step, resolved, ctx, tainted={n: w for n, _r, w in _tainted_refs(step.body)})
                if ok and word in (step.wait.get("until") or []):
                    if verdict_routed_to == i:
                        verdict_routed_to = None   # a wait step routes itself
                    outs = branch_edges.get(step_ids[i]) or {}
                    if word in outs:
                        branch_jump = id_to_index[outs[word]]
                        verdict_routed_to = branch_jump
                        taken_edge = (step_ids[i], word)
                    if _untrusted_look(step_carry):
                        untrusted_pending = True
                        step_taint = f"look {step.body.split()[1] if len(step.body.split()) > 1 else ''}"
                    data_refs = [r for r in _tainted_refs(step.body) if r[0] in item_data]
                    if data_refs and not step_taint:
                        # it took a stranger's value unfenced: its answer may echo it (M2)
                        untrusted_pending = True
                        step_taint = data_refs[0][2]
                elif ok:
                    ok = False
                    branch_required_failed = True
                    if durable:
                        poll_wait = {"step": step_ids[i], "poll": resolved, "answer": answer,
                                     "every": step.wait.get("every", ""), "for": step.wait.get("for", "")}
                        detail = f"waiting: {_shown(resolved)} answered {_quoted(answer)}"
                    else:
                        detail = (f"{_shown(resolved)} answered {_quoted(answer)}, not one of "
                                  f"{', '.join(step.wait.get('until') or [])} (park-and-poll needs --durable)")
                else:
                    branch_required_failed = True
            elif step.kind == KIND_AGENT:
                step_carry, ok, detail = _run_agent_step(agent, resolved)
                if ok:
                    untrusted_pending = True
                    step_taint = "an agent step"
                    sid = step_ids[i]
                    outs = branch_edges.get(sid)
                    if outs:
                        step_carry, trailer = split_taskplus_trailer(step_carry)
                        route_err = _taskplus_branch_error(trailer, outs)
                        if route_err:
                            ok = False
                            detail = route_err
                            branch_required_failed = True
                        elif trailer.get("continue") is False:
                            branch_jump = len(steps)
                        else:
                            branch_jump = id_to_index[outs[str(trailer["branch"]).strip()]]
                            verdict_routed_to = branch_jump
                            taken_edge = (step_ids[i], str(trailer["branch"]).strip())
            elif durable_play and play_verdict == "no":
                # the owner said no to a plan line: an answer, not a failure (G3)
                step_carry, ok, detail = "no", True, ""
                outs = branch_edges.get(step_ids[i]) or {}
                if verdict_routed_to == i:
                    verdict_routed_to = None
                if "no" in outs:
                    branch_jump = id_to_index[outs["no"]]
                    verdict_routed_to = branch_jump
                    taken_edge = (step_ids[i], "no")
                else:
                    ok = False
                    detail = f"the owner said no: {_shown(resolved)}"
                    branch_required_failed = True
            elif durable_play:
                step_carry, ok, detail, step_taint = _run_play_step(
                    step, resolved, ctx, owner=bool(play_plans) and play_verdict == "yes",
                    read=[r[2] for r in refs], tainted={r[0]: r[2] for r in refs})
                if step_taint:
                    untrusted_pending = True
                if ok and play_plans and play_verdict == "yes" and getattr(pipeline, "name", "") == "quentin-reel":
                    from xlii.quentin_spend import record_play_spend

                    record_play_spend(
                        resolved,
                        film=str((task_args or {}).get("name") or ""),
                        seat="quentin",
                        step=step_ids[i],
                    )
                if play_plans and run is not None:
                    stamp = run.plays.get(f"{step_ids[i]}@{_iteration(i)}")
                    if isinstance(stamp, dict):
                        stamp["state"] = "ran"   # written with this step's own checkpoint
            else:
                step_carry, ok, detail = _scrape_slash_output_step(resolved, ctx)
                if ok and _is_play(step.body):
                    # a session's look at strangers' words (untrusted_output: a
                    # mailbox, a calendar, a transcript) is marked as theirs, as
                    # the durable door's is (job_steps.run_play): a seat or an
                    # agent step that reads it gets it fenced, a command that
                    # reads it is asked about (antigravity A3 review)
                    from xlii.job_steps import untrusted_look

                    step_taint = untrusted_look(step.body)
                # T+P5 typed-verdict routing: a jev.* slash step with a route +
                # edges picks a branch off its typed output — no writer in the
                # loop. Fail-closed on any unresolvable verdict, exactly like the
                # agent TASK+ trailer path above.
                if ok and step.has_route():
                    outs = branch_edges.get(step_ids[i])
                    if outs:
                        key, route_err = _jev_route_branch(step.route, step_carry, outs)
                        if route_err:
                            ok = False
                            detail = route_err
                            branch_required_failed = True
                        else:
                            branch_jump = id_to_index[outs[key]]
                            verdict_routed_to = branch_jump
                            taken_edge = (step_ids[i], key)

            if once_key and once_settled is None:
                # Recorded before the advance checkpoint, which persists it.
                if retry_wait is not None:
                    run.once.pop(once_key, None)  # it asked to be tried later: not a spent once
                elif ok:
                    run.once[once_key]["output"] = step_carry
                else:
                    run.once[once_key]["error"] = detail or "failed"

            if not step.keep_output:
                # the step's words are not the run's (porter's tell, M2): the carry
                # stays what fed it, and nothing of the reply is kept
                step_carry, step_taint = incoming, carry_taint
            elif ok and step_ids[i] in wanted_outputs:
                outputs[step_ids[i]] = step_carry
            elif not ok:
                outputs.pop(step_ids[i], None)   # a failed pass leaves no stale output (L3)
            if step.keep_output:
                if ok and step_taint:
                    tainted[step_ids[i]] = step_taint
                else:
                    tainted.pop(step_ids[i], None)
            if run is not None:
                run.outputs = dict(outputs)
                run.untrusted_outputs = dict(tainted)
            outcomes.append(StepOutcome(idx, step.kind, resolved, step_carry, ok, detail=detail))
            emit("step_end", index=idx, kind=step.kind, ok=ok, carry_len=len(step_carry), detail=detail)

            stop_after_current = verdict_routed_to == i
            if branch_required_failed:
                # A required verdict could not be resolved (missing/unmatched TASK+
                # trailer). This is a ROUTING failure, not an ordinary step error, so
                # it must fail closed even under --keep-going / continue_on_error —
                # otherwise control falls through linearly and runs EVERY branch arm.
                # (Guarantee: this module's docstring + proposals/task+plus.md —
                # "fail closed when the trailer is missing or unmatched … don't guess".)
                next_i = None
            elif stop_after_current and (ok or keep_going or step.continue_on_error):
                next_i = len(steps)
                verdict_routed_to = None
            elif branch_jump is not None:
                next_i = branch_jump
            else:
                next_i = _resolve_next_index(
                    i, step, ok, id_to_index=id_to_index, n_steps=len(steps), keep_going=keep_going,
                )
                if stop_after_current and next_i is not None:
                    verdict_routed_to = None

        # ------------------------------------------------------------------ #
        #  Shared tail — stop / loop-guard / checkpoint / advance.
        # ------------------------------------------------------------------ #
        if next_i is None:
            had_errors = True
            ok_all = False
            failed_index = i
            # A step waiting to be tried again keeps the run active at its cursor.
            _checkpoint(run, saver, cursor=i,
                        status="active" if (retry_wait or owner_wait or poll_wait) else "failed",
                        carry=incoming, error=detail,
                        untrusted_pending=untrusted_pending, split_carries=split_carries)
            break

        next_i = _skip_branches(next_i)  # a branch step runs only via its split

        if taken_edge is not None and taken_edge in loop_max:
            # J5: a bounded loop. Count the pass; past its max the run fails by
            # name. The steps from the target on run again (and are routed in
            # order from there, not as a verdict arm that stops).
            key = f"{taken_edge[0]}>{taken_edge[1]}"
            if loops.get(key, 0) >= loop_max[taken_edge]:
                had_errors = True
                ok_all = False
                failed_index = i
                detail = (f"looped {taken_edge[0]}→{step_ids[next_i]} {loop_max[taken_edge]} times; "
                          f"the last branch was {taken_edge[1]!r}")
                _checkpoint(run, saver, cursor=i, status="failed", carry=incoming, error=detail,
                            untrusted_pending=untrusted_pending, split_carries=split_carries)
                break
            loops[key] = loops.get(key, 0) + 1
            loop_passes[key] = loop_passes.get(key, 0) + 1
            # a loop inside this one gets its whole budget again on each pass of
            # this one (L2): its count is per entry of the enclosing loop
            lo, hi = id_to_index[step_ids[next_i]], i
            for e in loop_edges(pipeline):
                k = loop_key(e)
                if k != key and lo <= id_to_index[e.to_id] and id_to_index[e.from_id] <= hi:
                    loops[k] = 0
            if run is not None:
                run.loops = dict(loops)
                run.loop_passes = dict(loop_passes)
            # the loop's body — its target through this step, and whatever was
            # entered since the target (a resumed run entered less) — runs again
            if next_i in entered:
                pos = len(entered) - 1 - entered[::-1].index(next_i)
                for k in entered[pos:]:
                    visited.discard(k)
                del entered[pos:]
            for k in range(next_i, i + 1):
                visited.discard(k)
                if run is not None and steps[k].kind == KIND_EACH:
                    run.each.pop(step_ids[k], None)   # an each block looped into starts again
            verdict_routed_to = None

        if next_i in visited:
            # A back-edge to an already-run step — an unbounded cycle (a self-loop
            # ``next_i == i`` is just its length-1 case). Fail closed rather than
            # spin: there is no bounded-retry primitive yet (that stays ``/loop``).
            had_errors = True
            ok_all = False
            failed_index = i
            detail = f"branch loop: step {idx} routes back to an already-run step"
            _checkpoint(run, saver, cursor=i, status="failed", carry=incoming, error=detail,
                        untrusted_pending=untrusted_pending, split_carries=split_carries)
            break

        if not ok:
            had_errors = True

        carry = step_carry
        carry_taint = step_taint
        if run is not None:
            run.carry_untrusted = carry_taint
        _checkpoint(run, saver, cursor=next_i, status="active", carry=carry,
                    error=("" if ok else detail), verdict_routed_to=verdict_routed_to,
                    untrusted_pending=untrusted_pending, split_carries=split_carries)
        if next_i >= len(steps):
            break
        i = next_i

    if failed_index is None:
        _checkpoint(run, saver, cursor=len(steps), status="done", carry=carry, error="",
                    verdict_routed_to=None)

    emit("done", ok=ok_all, carry=carry, had_errors=had_errors)
    return PipelineOutcome(steps=outcomes, carry=carry, ok=ok_all,
                           had_errors=had_errors, failed_index=failed_index, retry=retry_wait,
                           owner=owner_wait, poll=poll_wait)


def _is_play(template: str) -> bool:
    return str(template or "").lstrip().startswith("/play ")


def _play_fill_refusal(template: str, resolved: str, choices: Optional[dict[str, list[str]]] = None) -> str:
    """Why a filled ``/play`` line may not run ("" when it may): it must still
    parse, name the same card and the same steps as the line as written (a
    value never adds one), and keep a previewed plan step alone on its line
    (grok-film G1 H1, checked again once filled). A card param's line
    (``/play {{c}} …``, a run that was not posted) must be filled with one of
    the param's enum (*choices*), and is then held to that card (G1 review L1)."""
    from xlii.instrument_run import parse_play_line, single_plan_refusal
    from xlii.tasks.parse import fill_card_refusal

    template, why = fill_card_refusal(template, resolved, choices or {})
    if why:
        return why
    try:
        t_card, t_steps = parse_play_line(template.strip()[len("/play "):])
    except ValueError:
        t_card, t_steps = "", []
    try:
        card, steps = parse_play_line(resolved.strip()[len("/play "):])
    except ValueError as e:
        return f"the filled /play line does not parse: {e}"
    if t_card and (card != t_card or [a for a, _p in steps] != [a for a, _p in t_steps]):
        return "a value changed the /play line's card or steps (one value is one token)"
    try:
        from xlii.plugin import Plugin

        manifest = Plugin(id=card).manifest()
    except Exception:  # noqa: BLE001 — no card here: /play itself refuses the line
        manifest = None
    if manifest is not None and getattr(manifest, "is_instrument", False):
        return single_plan_refusal(card, manifest, steps)
    return ""


def _each_checkpoint(run: Optional[TaskRun], saver: Any, i: int, incoming: str,
                     untrusted_pending: bool, split_carries: dict, status: str, error: str) -> None:
    """An each block's checkpoint (J5b): the parent run at the block, its
    ``each`` state (the item and the item's run) written with it. A failed
    body step is written as a failed checkpoint, so a stopping runner does not
    record it (J2)."""
    _checkpoint(run, saver, cursor=i, status=status, carry=incoming, error=error,
                untrusted_pending=untrusted_pending, split_carries=split_carries)


def _once_settled(run: TaskRun, key: str, incoming: str) -> Optional[tuple[str, bool, str]]:
    """A ``once`` step's fate from its record: ``(carry, ok, detail)`` when it
    must not run — its recorded output reused, or a failure by name when it
    started and never recorded one — else ``None`` (run it)."""
    rec = run.once.get(key)
    if not isinstance(rec, dict):
        return None
    if "output" in rec:
        return str(rec["output"]), True, "once: recorded output reused"
    if rec.get("started"):
        note = rec.get("error") or "interrupted"
        return incoming, False, f"once step {key!r} already started ({note}); a once step never runs twice"
    return None


def _referenced_outputs(pipeline: Pipeline) -> set[str]:
    """Step ids whose output a template reads as ``{{steps.<id>.output}}`` —
    only those are kept on the run (J5)."""
    texts: list[str] = []

    def _collect(steps: list[Step]) -> None:
        for st in steps:
            texts.append(st.body or "")
            texts.extend(str(v) for v in (st.owner or {}).values())
            texts.extend(str(v) for v in (st.wait or {}).values() if isinstance(v, str))
            if st.kind == KIND_EACH:
                # J5b: an each block's list and its body read the levels around it
                texts.append(str((st.each or {}).get("over") or ""))
                texts.append(str((st.each or {}).get("sha") or ""))
                _collect(st.each_steps)

    _collect(pipeline.steps)
    out: set[str] = set()
    for text in texts:
        for m in _TOKEN_RE.finditer(text):
            name = m.group(1)
            if name.startswith("steps.") and name.endswith(".output"):
                out.add(name[len("steps."):-len(".output")])
    return out


def _seat_retry(step: Step) -> dict:
    """A seat step's retry: its own, else the auth wait — except a step that
    may fail (``continue_on_error``), which gets one try (porter's tell, M1)."""
    from xlii.job_steps import SEAT_STEP_RETRY

    if step.retry:
        return dict(step.retry)
    return {} if step.continue_on_error else dict(SEAT_STEP_RETRY)


def _seat_name(step: Step, task_args: dict[str, str]) -> str:
    return substitute(step.seat, dict(task_args), kind=KIND_SEAT).strip()


def _untrusted_reason(refs: list) -> str:
    """The gate's reason for a step that reads untrusted words (H2)."""
    names = ", ".join(dict.fromkeys(f"{{{{{n}}}}}" for n, _raw, _who in refs))
    who = ", ".join(dict.fromkeys(w for _n, _raw, w in refs))
    return f"reads {who}'s words (untrusted): {names}"


def _run_seat_step(step: Step, ask: str, task_args: dict[str, str], cwd: Optional[str],
                   ctx: dict[str, Any]) -> tuple[str, bool, str, Optional[RetrySignal]]:
    """A seat step (J5): the ask on that seat, in its own process. Returns
    ``(output, ok, detail, retry signal)``; a seat that reads documents
    answers inside the untrusted fence."""
    from xlii import job_steps

    seat = _seat_name(step, task_args)
    why = job_steps.seat_refusal(seat)
    if why:
        return "", False, f"seat step refused: {why}", None
    ans = job_steps.run_seat_process(seat, ask, cwd, ctx.get("step_watch"))
    if not ans.ok:
        sig = RetrySignal(ans.cls, ans.after) if ans.cls else None
        return "", False, ans.detail, sig
    # the reply is kept as it is, and marked untrusted (H2): fenced where
    # another brain or a look reads it, shown as it is to the owner
    return ans.reply, True, "", None


_LOOK_FENCE = "<<<UNTRUSTED "


def _untrusted_look(text: str) -> bool:
    return str(text or "").startswith(_LOOK_FENCE)


def _shown(text: str) -> str:
    from xlii.job_asks import printable

    return printable(" ".join(str(text or "").split()))[:200]


def _quoted(text: str, limit: int = 120) -> str:
    """A look's answer as it is quoted in a status line: one line, escaped, capped."""
    from xlii.job_asks import printable

    one = printable(" ".join(str(text or "").split()))
    return "'" + (one if len(one) <= limit else one[: limit - 1] + "…") + "'"


def _run_wait_step(step: Step, resolved: str, ctx: dict[str, Any],
                   tainted: Optional[dict[str, str]] = None) -> tuple[str, bool, str, str, str]:
    """Look once (J5): ``(output, ok, detail, word, answer)``. ``ok`` means the look
    ran; ``word`` is its answer's first word. An action whose answer is
    strangers' words reaches the carry inside the untrusted fence (the word is
    still read from the answer: it can only pick one of the task's own words).
    *tainted* (binding → whose words) names the values a seat or a stranger
    supplied: a path among them is checked as theirs (seal review M3)."""
    from xlii import job_steps

    ans = job_steps.run_poll(step.body, resolved, job_steps.desk_for(ctx), tainted=tainted)
    if ans.refused:
        return "", False, f"wait step refused: {ans.refused}", "", ""
    output = ans.answer
    if ans.untrusted:
        from xlii.seat_caps import fence_untrusted

        output = fence_untrusted(job_steps.parse_poll(resolved)[0], ans.answer)
    return output, True, "", ans.word, ans.answer


def _run_play_step(step: Step, resolved: str, ctx: dict[str, Any], *, owner: bool,
                   read: list[str], tainted: Optional[dict[str, str]] = None) -> tuple[str, bool, str, str]:
    """A durable job's ``/play`` step (grok-film G3): ``(output, ok, detail,
    taint)``. *owner* is the owner's recorded yes to this exact line (a plan
    action plays only with it). The output is the answer, marked as the words
    of whoever's values the line took (*read*) — it may echo them — or the
    card's ``task_output`` token, which is code's."""
    from xlii import job_steps

    ans = job_steps.run_play(step.body, resolved, job_steps.desk_for(ctx), owner=owner,
                             watch=ctx.get("step_watch"), tainted=tainted)
    if not ans.ok:
        return "", False, ans.detail, ""
    if ans.kept:
        return ans.output, True, "", ""
    taint = ans.fenced_by or (read[0] if read else "")
    return ans.output, True, "", taint


def _scrape_slash_output_step(slash_line: str, ctx: dict[str, Any]) -> tuple[str, bool, str]:
    state = ctx.get("state")
    if state is None or not hasattr(state, "as_context_dict"):
        return "", False, "slash steps need a live session"
    text, handled = _scrape_slash_output(state, slash_line)
    return text, handled, ("" if handled else "slash command not handled")


def _gate_prompt(kind: str, resolved: str, reason: str) -> str:
    return f"[tasks] {reason} — about to run this {kind} step:\n  {resolved}"


def _checkpoint_saver(
    on_checkpoint: Optional[Callable[[TaskRun], None]],
    xli_dir: Optional[Path],
) -> Optional[Callable[[TaskRun], Any]]:
    """Where a checkpoint goes: the caller's hook, else the project's run file."""
    if on_checkpoint is not None:
        return on_checkpoint
    if xli_dir is not None:
        return partial(save_run, xli_dir)
    return None


def _checkpoint(
    run: Optional[TaskRun],
    saver: Optional[Callable[[TaskRun], Any]],
    *,
    cursor: int,
    status: str,
    carry: str,
    error: str,
    verdict_routed_to: Any = _CHECKPOINT_UNSET,
    untrusted_pending: Any = _CHECKPOINT_UNSET,
    split_carries: Any = _CHECKPOINT_UNSET,
) -> None:
    if run is None or saver is None:
        return
    run.cursor = cursor
    if run.steps and 0 <= cursor < len(run.steps):
        sid = str(run.steps[cursor].get("id", "") or "").strip()
        run.cursor_id = sid or str(cursor + 1)
    elif cursor >= len(run.steps):
        run.cursor_id = ""
    run.status = status
    run.carry = carry
    run.last_error = error
    if verdict_routed_to is not _CHECKPOINT_UNSET:
        run.verdict_routed_to = verdict_routed_to
    if untrusted_pending is not _CHECKPOINT_UNSET:
        run.untrusted_pending = untrusted_pending
    if split_carries is not _CHECKPOINT_UNSET:
        run.split_carries = dict(split_carries)
    saver(run)


