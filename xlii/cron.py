"""Owner timers — Phase 1 (C1) of ``/cron`` (proposals/cron-timers.md, speak-easy #36).

Per-machine timer records under ``<config>/cron/``, never in a repository.
C1 covers owner-set timers only (seat-set free-look timers are C2):

- **Three schedule shapes:** ``once_at`` (ISO-8601 UTC), ``every`` (interval in
  minutes, floor :data:`MIN_EVERY_MINUTES`), and ``daily_at`` (``HH:MM`` UTC).
- **Payload:** a stock task whose every step is a durable step kind
  (:func:`xlii.job_runs._unsupported_steps` is empty — never free text), with
  the task file's SHA-256 pinned at add time. A changed task file stops the
  timer at fire time until the owner re-adds it. Tasks in :data:`REFUSED_TASKS`
  (``deploy-status``, ``publish``, ``redeploy``, ``unpublish``), tasks with
  ``owner`` approval steps, tasks with paid ``/play`` steps, and tasks whose
  shell step invokes a REPL slash command (such as ``dj-morning``) are refused
  at ``cron add`` and at fire time.
- **Caps:** never empty. Every owner timer carries a positive ``spend_cap``
  (enforced against cumulative ledger spend via :func:`xlii.job_runs.spend`),
  a positive ``daily_cap``, and at least one of ``max_firings`` or ``until``.
- **Fail-closed confirm (Option A):** :func:`confirm_cron_add` shows the task's
  rendered steps (via :func:`xlii.tasks.render_plan`) along with schedule and
  caps, refuses inside agent, seat, task, durable-job, background, and
  non-interactive/piped contexts, and demands an explicit ``y``/``yes`` from
  the foreground owner. That yes stands for the owner's yes on ordinary steps
  (``yes=True``, ``confirm_shell=True``, ``block_on_ask=True``), as
  ``/tasks --durable`` does; anything that still asks (network/system/irreversible
  shell commands, paid card lines, owner steps, or untrusted words in a command)
  ends ``blocked`` rather than parking via J3.
- **Daemon watch pass posts, job runners execute:** :func:`tick` is called from
  the daemon's watch pass alone (not :func:`xlii.job_runner.run_pass`). It
  checks DARK itself before doing anything: under DARK nothing is posted, due
  timers are marked ``missed while off/DARK`` and never replayed in a burst when
  LIVE returns. When due, :func:`tick` posts the durable job immediately
  (recording its ``cron_due`` and grace window on the job) without running
  steps inline inside the watch pass; any of the durable-job runners
  (the daemon's ``_jobs_loop``, ``xlii job runner``, or the face's idle pass)
  executes the queued job under ``confirm_shell=True``, ``block_on_ask=True``,
  and the DARK gate. Once-timer jobs that sit queued past
  :data:`MISSED_ONCE_GRACE_S` (e.g. across a DARK period) are marked missed by
  the runner and never executed late.
  The pass holds :data:`TICK_LOCK_FILE` across the pass and releases
  :data:`LOCK_FILE` while posting so ``/cron add`` and ``/cron stop`` never
  block.
- **Reboot and missed times:** a ``once_at`` past :data:`MISSED_ONCE_GRACE_S`
  is marked missed and never fired late; a recurring timer missed across N
  periods catches up at most once, then advances past ``now``.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import shlex
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from xlii.atomicio import write_text_atomic

SCHEMA_VERSION = 1

# States (§2.1)
ARMED = "armed"
FIRING = "firing"
DONE = "done"
EXPIRED = "expired"
STOPPED = "stopped"
STATES = (ARMED, FIRING, DONE, EXPIRED, STOPPED)

# Schedule kinds (§2.1)
KIND_ONCE = "once_at"
KIND_EVERY = "every"
KIND_DAILY = "daily_at"
SCHEDULE_KINDS = (KIND_ONCE, KIND_EVERY, KIND_DAILY)

# Payload kinds: C1 owner stock tasks vs C2 secretary message-only reminders (#67)
PAYLOAD_TASK = "task"
PAYLOAD_REMINDER = "reminder"
REMINDER_SEATS: frozenset[str] = frozenset({"secretary"})
MAX_REMINDER_HORIZON_S = 30 * 86400.0
MAX_ARMED_REMINDERS = 20
REMINDER_TEXT_MAX = 240

# Stricter proposal defaults (§2.1, §5, §7.1, §7.2)
MIN_EVERY_MINUTES = 15
MISSED_ONCE_GRACE_S = 300.0
DEFAULT_SPEND_CAP = 1.0
DEFAULT_DAILY_CAP = 1

RESULT_CHARS = 200       # the most of a job's own words a timer's last_result keeps

# Remote/deploy stock tasks refused at cron add and fire time (speak-easy #36).
REFUSED_TASKS: frozenset[str] = frozenset({"deploy-status", "publish", "redeploy", "unpublish"})

LOCK_FILE = ".cron.lock"
TICK_LOCK_FILE = ".cron.tick.lock"
_ID_RE = re.compile(r"^c-[0-9a-f]{8,16}$")
_TASK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SEAT_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_DAILY_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_REPL_SLASH_RE = re.compile(r"^/[a-z][a-z0-9_-]*$")
_ANSI_ESC_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_MARKUP_TAG_RE = re.compile(r"<[^>]*>")
# How a slot skipped behind a job that is still going is recorded; that job's
# own end replaces the line when it comes (:func:`_sync_last_job`).
_SKIPPED_SLOT = "skipped: previous job "


class CronError(Exception):
    """Refused timer operation (validation, confirm, or store error)."""


def cron_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "cron"


def is_timer_id(timer_id: str) -> bool:
    return bool(_ID_RE.match((timer_id or "").strip()))


def _timer_path(timer_id: str) -> Path:
    tid = (timer_id or "").strip()
    if not is_timer_id(tid):
        raise CronError(f"invalid timer id: {timer_id!r}")
    return cron_dir() / f"{tid}.json"


def _iso(epoch: Optional[float] = None) -> str:
    ts = time.time() if epoch is None else float(epoch)
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(raw: str) -> float:
    text = (raw or "").strip()
    if not text:
        raise CronError("timestamp is empty")
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as e:
        raise CronError(f"invalid ISO-8601 timestamp {raw!r}: {e}") from None
    if dt.tzinfo is None:
        raise CronError(f"timestamp {raw!r} must include a timezone (use 'Z' for UTC)")
    return dt.astimezone(timezone.utc).timestamp()


def _utc_day(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d")


def is_reminder(rec: dict[str, Any]) -> bool:
    """True for a C2 message-only reminder record (``payload.kind == 'reminder'``)."""
    return str((rec.get("payload") or {}).get("kind") or "") == PAYLOAD_REMINDER


def clean_reminder_text(text: Any) -> str:
    """Strip ANSI escapes, HTML/XML markup, and control/bidi/format bytes from
    reminder text before storing or sending to the owner's phone (speak-easy #67)."""
    raw = str(text or "")
    s = _ANSI_ESC_RE.sub(" ", raw)
    s = _MARKUP_TAG_RE.sub(" ", s)
    chars: list[str] = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat == "Cc":
            chars.append(" ")
        elif cat in ("Cf", "Cs"):
            continue
        else:
            chars.append(ch)
    return " ".join("".join(chars).split())[:REMINDER_TEXT_MAX]


def _reminder_creator_label(rec: dict[str, Any]) -> str:
    """Safe, code-derived seat label for a C2 reminder record.

    Always resolves to a non-owner seat label (falling back to ``'seat'`` if
    ``created_by`` is missing, ``'owner'``, or invalid) so no C2 reminder can
    ever arrive on the phone rail without a code-set seat mark (speak-easy #67).
    """
    raw = str(rec.get("created_by") or "").strip().lower()
    if raw and raw != "owner" and _SEAT_LABEL_RE.match(raw):
        return raw
    return "seat"


def format_reminder_message(rec: dict[str, Any]) -> str:
    """Plain, cleaned text sent by code to the owner when a C2 reminder fires.

    Re-cleans the stored text on send and ALWAYS stamps a code-set seat mark
    so no seat-made reminder can arrive as unmarked house text even when the
    seat omits ``from_calendar`` (speak-easy #67 follow-up).
    """
    payload = rec.get("payload") or {}
    clean = clean_reminder_text(payload.get("message") or "")
    if not clean:
        return ""
    seat = _reminder_creator_label(rec)
    if payload.get("from_calendar"):
        return f"Reminder (set by {seat}, from calendar — untrusted text): {clean}"
    return f"Reminder (set by {seat} — untrusted text): {clean}"


def parse_reminder_time(raw: str) -> float:
    """Parse a reminder timestamp: timezone-aware ISO-8601 OR a local date-time
    (``YYYY-MM-DD HH:MM`` / ``YYYY-MM-DDTHH:MM``) in the box's time zone.
    Returns UTC epoch seconds."""
    text = (raw or "").strip()
    if not text:
        raise CronError("reminder time is empty")
    if ":" not in text:
        raise CronError(
            f"reminder time {raw!r} must include a clock time (e.g. 'YYYY-MM-DD HH:MM' or ISO-8601)"
        )
    norm = (text[:-1] + "+00:00") if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as e:
        raise CronError(f"invalid reminder time {raw!r}: {e}") from None
    if dt.tzinfo is None:
        # the box's zone as it stands on that day: today's offset is an hour off
        # for a date on the far side of a daylight-saving change
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).timestamp()


def format_local_time(utc_iso: str) -> str:
    """Convert a stored UTC ISO-8601 timestamp into the box's local time zone
    for owner-facing display (never stored twice on disk)."""
    raw = (utc_iso or "").strip()
    if not raw:
        return "—"
    try:
        ep = _parse_iso(raw)
        return datetime.fromtimestamp(ep, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    except (CronError, ValueError, OSError):
        return raw


@contextlib.contextmanager
def _locked(*, blocking: bool = True, lock_file: str = LOCK_FILE) -> Iterator[bool]:
    root = cron_dir()
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root / lock_file, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _write_record(rec: dict[str, Any]) -> None:
    path = _timer_path(rec["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(rec, indent=2, sort_keys=True) + "\n", mode=0o600)


def _read_record(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not is_timer_id(str(data.get("id") or "")):
        return None
    return data


def _is_dark() -> bool:
    """Fail-closed DARK check inside the cron hook itself."""
    try:
        from xlii.power import house_is_dark

        return bool(house_is_dark())
    except Exception:  # noqa: BLE001 — unreadable meter fails closed to DARK
        return True


def _one_line(text: Any) -> str:
    """What a job or an exception said, as the timer keeps and shows it: one
    line, bounded, control characters escaped visibly — as the job's own views
    print an error (:func:`xlii.job_asks.printable`)."""
    from xlii.job_asks import printable

    return printable(" ".join(str(text or "").split()))[:RESULT_CHARS]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stock_task_path(name: str) -> Path:
    from xlii.tasks.store import stock_tasks_dir

    clean = (name or "").strip()
    if not _TASK_NAME_RE.match(clean):
        raise CronError(f"invalid stock task name: {name!r}")
    path = stock_tasks_dir() / f"{clean}.toml"
    if not path.is_file():
        raise CronError(f"no stock task named {clean!r}")
    return path


def list_durable_stock_tasks() -> list[str]:
    """Sorted stock task names whose every step is a durable step kind."""
    from xlii.job_runs import _unsupported_steps
    from xlii.tasks.store import _read_pipeline_toml, stock_tasks_dir

    out: list[str] = []
    sdir = stock_tasks_dir()
    if not sdir.is_dir():
        return out
    for p in sorted(sdir.glob("*.toml")):
        try:
            pipe = _read_pipeline_toml(p, p.stem)
        except Exception:  # noqa: BLE001
            continue
        if not _unsupported_steps(pipe):
            out.append(p.stem)
    return out


def validate_stock_task(
    name: str,
    args: Optional[dict[str, str]] = None,
    *,
    project_root: Path | str,
) -> tuple[Any, str, dict[str, str]]:
    """Validate that *name* is a durable-compatible stock task that can finish
    unattended under a timer and *args* bind cleanly. Returns
    ``(pipeline, task_sha256, normalized_args)``."""
    from xlii.instrument_run import paid_play_steps
    from xlii.job_runs import _unsupported_steps
    from xlii.job_steps import posted_play_refusals, seat_step_refusals
    from xlii.tasks.model import KIND_OWNER, KIND_SHELL, KIND_SLASH
    from xlii.tasks.parse import card_choices, card_variants, loop_max_refusals, post_refusals, walk_steps
    from xlii.tasks.store import _read_pipeline_toml

    clean = (name or "").strip()
    if clean in REFUSED_TASKS:
        raise CronError(
            f"stock task {clean!r} is refused for timers (reaches a remote host and cannot run unattended)"
        )

    path = stock_task_path(clean)
    try:
        pipeline = _read_pipeline_toml(path, path.stem)
    except Exception as e:  # noqa: BLE001
        raise CronError(f"cannot load stock task {name!r}: {e}") from None

    bad_steps = _unsupported_steps(pipeline)
    if bad_steps:
        raise CronError(
            f"stock task {name!r} has non-durable step(s) ({', '.join(bad_steps)}); "
            "a timer only runs stock tasks whose every step is a durable kind"
        )

    # Refuse tasks guaranteed to block or fail unattended under a timer:
    # owner approval steps, paid/plan /play lines (using the shared paid-line
    # check: needs_plan OR spending_action), and shell steps invoking a REPL
    # slash command such as `/seat` (e.g. dj-morning).
    choices = card_choices(pipeline.params)
    for label, step in walk_steps(pipeline.steps, by_id=True):
        if step.kind == KIND_OWNER:
            raise CronError(
                f"stock task {clean!r} has an owner approval step ({label}); "
                "a timer cannot prompt the owner"
            )
        if step.kind == KIND_SLASH and str(step.body or "").lstrip().startswith("/play "):
            variants, _why = card_variants(step.body, choices)
            paid: list[str] = []
            for variant in (variants or [step.body]):
                for hit in paid_play_steps(variant):
                    if hit not in paid:
                        paid.append(hit)
            if paid:
                raise CronError(
                    f"stock task {clean!r} has a paid/owner /play step ({', '.join(paid)}); "
                    "a timer cannot approve paid lines"
                )
        if step.kind == KIND_SHELL:
            body = str(step.body or "").strip()
            try:
                toks = shlex.split(body)
            except ValueError:
                toks = body.split()
            if toks and _REPL_SLASH_RE.match(toks[0]) and not Path(toks[0]).exists():
                raise CronError(
                    f"stock task {clean!r} has a shell step ({label}) starting with REPL command "
                    f"{toks[0]!r}, which cannot run in a durable job"
                )

    raw_args = {str(k): str(v) for k, v in (args or {}).items()}
    root = Path(str(project_root)).resolve()
    if not root.is_dir():
        raise CronError(f"project root does not exist: {root}")

    bad_values, bound = post_refusals(pipeline, raw_args, base=str(root))
    if bad_values:
        raise CronError("; ".join(bad_values))
    seat_bad = seat_step_refusals(pipeline, bound)
    if seat_bad:
        raise CronError("; ".join(seat_bad))
    loop_bad = loop_max_refusals(pipeline, bound)
    if loop_bad:
        raise CronError("; ".join(loop_bad))
    play_bad = posted_play_refusals(pipeline, bound)
    if play_bad:
        raise CronError("; ".join(play_bad))

    # Also verify TaskRun creation (catches enum / param constraints at add time).
    from xlii import tasks as T

    try:
        T.new_run(pipeline, args=bound)
    except T.TaskError as e:
        raise CronError(str(e)) from None

    return pipeline, _sha256_file(path), bound


def _has_seat_step(pipeline: Any) -> bool:
    from xlii.tasks.model import KIND_SEAT
    from xlii.tasks.parse import walk_steps

    return any(s.kind == KIND_SEAT for _label, s in walk_steps(pipeline.steps, by_id=True))


def _paranoid_block_reason(pipeline: Any, cfg: Any) -> str:
    """Under paranoid posture with no designated provider, a task containing a
    seat (brain) step cannot run."""
    if not _has_seat_step(pipeline):
        return ""
    try:
        from xlii import brain_posture as BP

        if BP.brain_posture() == BP.PARANOID:
            if cfg is None or BP.current(cfg, BP.PARANOID) is None:
                return "skipped: paranoid posture has no designated provider"
    except Exception:  # noqa: BLE001 — unreadable posture fails closed
        return "skipped: brain posture unreadable"
    return ""


# --------------------------------------------------------------------------- #
#  Schedule math
# --------------------------------------------------------------------------- #

def normalize_schedule(schedule: dict[str, Any], *, now: Optional[float] = None) -> tuple[dict[str, Any], float]:
    """Validate *schedule* and return ``(clean_schedule, first_due_epoch)``."""
    if not isinstance(schedule, dict):
        raise CronError("schedule must be a mapping")
    t0 = time.time() if now is None else float(now)
    kind = str(schedule.get("kind") or "").strip()
    if kind == KIND_ONCE:
        due = _parse_iso(str(schedule.get("at") or ""))
        if due <= t0:
            raise CronError("once_at time must be in the future")
        return {"kind": KIND_ONCE, "at": _iso(due)}, due
    if kind == KIND_EVERY:
        raw_m = schedule.get("minutes")
        if isinstance(raw_m, bool) or not isinstance(raw_m, int):
            raise CronError("every.minutes must be an integer")
        if raw_m < MIN_EVERY_MINUTES:
            raise CronError(
                f"interval {raw_m}m is below the {MIN_EVERY_MINUTES}-minute floor"
            )
        return {"kind": KIND_EVERY, "minutes": raw_m}, t0 + raw_m * 60.0
    if kind == KIND_DAILY:
        tstr = str(schedule.get("time") or "").strip()
        m = _DAILY_RE.match(tstr)
        if not m:
            raise CronError(f"daily_at time must be HH:MM (UTC, 00:00..23:59), got {tstr!r}")
        due = _next_daily_after(t0, int(m.group(1)), int(m.group(2)))
        return {"kind": KIND_DAILY, "time": tstr}, due
    raise CronError(f"unsupported schedule kind {kind!r} (expected one of {', '.join(SCHEDULE_KINDS)})")


def _next_daily_after(after_epoch: float, hour: int, minute: int) -> float:
    dt = datetime.fromtimestamp(after_epoch, tz=timezone.utc)
    cand = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cand.timestamp() <= after_epoch:
        cand = cand + timedelta(days=1)
    return cand.timestamp()


def next_due_after(schedule: dict[str, Any], after_epoch: float) -> Optional[float]:
    """Next due epoch strictly after *after_epoch* (``None`` for ``once_at``)."""
    kind = schedule.get("kind")
    if kind == KIND_ONCE:
        return None
    if kind == KIND_EVERY:
        return after_epoch + int(schedule["minutes"]) * 60.0
    if kind == KIND_DAILY:
        m = _DAILY_RE.match(str(schedule.get("time") or ""))
        if not m:
            return None
        return _next_daily_after(after_epoch, int(m.group(1)), int(m.group(2)))
    return None


def normalize_budget(budget: dict[str, Any], *, now: Optional[float] = None) -> dict[str, Any]:
    """Validate required non-empty caps (§2.1): ``spend_cap`` (> 0),
    ``daily_cap`` (>= 1), and at least one of ``max_firings`` (>= 1) or
    ``until`` (future ISO-8601 UTC timestamp)."""
    if not isinstance(budget, dict):
        raise CronError("budget caps are required and cannot be empty")
    t0 = time.time() if now is None else float(now)

    raw_spend = budget.get("spend_cap")
    if isinstance(raw_spend, bool) or not isinstance(raw_spend, (int, float)):
        raise CronError("spend_cap is required and must be a positive number")
    spend = float(raw_spend)
    if not math.isfinite(spend) or spend <= 0:
        raise CronError("spend_cap must be a finite positive number")

    raw_daily = budget.get("daily_cap")
    if isinstance(raw_daily, bool) or not isinstance(raw_daily, int) or raw_daily < 1:
        raise CronError("daily_cap is required and must be an integer >= 1")

    max_firings: Optional[int] = None
    if budget.get("max_firings") is not None:
        raw_max = budget["max_firings"]
        if isinstance(raw_max, bool) or not isinstance(raw_max, int) or raw_max < 1:
            raise CronError("max_firings must be an integer >= 1")
        max_firings = raw_max

    until_iso: Optional[str] = None
    if budget.get("until") is not None and str(budget.get("until")).strip():
        until_epoch = _parse_iso(str(budget["until"]))
        if until_epoch <= t0:
            raise CronError("until must be in the future")
        until_iso = _iso(until_epoch)

    if max_firings is None and until_iso is None:
        raise CronError("a timer must set max_firings or until (never uncapped)")

    return {
        "max_firings": max_firings,
        "until": until_iso,
        "daily_cap": raw_daily,
        "spend_cap": round(spend, 4),
    }


# --------------------------------------------------------------------------- #
#  Fail-closed owner confirmation
# --------------------------------------------------------------------------- #

def format_confirm_preview(
    pipeline: Any,
    bound_args: dict[str, str],
    schedule: dict[str, Any],
    budget: dict[str, Any],
) -> list[str]:
    """Render the task's steps, args, schedule, and caps shown before the owner
    confirms ``cron add`` (Option A: mirrors ``/tasks --durable``)."""
    from xlii import tasks as T

    lines = list(T.render_plan(pipeline))
    if bound_args:
        call = " ".join(f"{k}={v}" for k, v in sorted(bound_args.items()))
        lines.append(f"  args: {call}")
    cap_bits = [f"daily={budget['daily_cap']}", f"spend=${float(budget['spend_cap']):.2f}"]
    if budget.get("max_firings") is not None:
        cap_bits.append(f"max={budget['max_firings']}")
    if budget.get("until") is not None:
        cap_bits.append(f"until={budget['until']}")
    lines.append(f"  schedule: {_schedule_summary(schedule)} · caps: {', '.join(cap_bits)}")
    lines.append(
        "  note: confirming stands for the owner's yes on ordinary steps; "
        "network/system/irreversible commands, paid lines, owner steps, and "
        "untrusted words in commands still end blocked."
    )
    return lines


def confirm_cron_add(
    summary: str,
    *,
    plan_lines: Optional[list[str]] = None,
    console: Any = None,
    confirm_fn: Optional[Callable[[str], str]] = None,
) -> tuple[bool, str]:
    """Interactive owner confirmation for ``cron add``.

    Shows *plan_lines* (the task's steps, schedule, and caps) before asking.
    Fails closed in every agent, seat, task, durable-job, background,
    non-foreground-console, and non-TTY/piped context. Mirrors
    ``session_boot._confirm_startup_bind`` and ``job_runs.owner_refusal``.
    """
    from xlii import console_prompt, human_gate, job_runs, tools

    why = job_runs.owner_refusal()
    if why:
        return False, f"refused: {why}"

    if console is not None and not human_gate.is_foreground_console(console):
        return False, "refused: cron add requires a foreground owner console"

    prompt = f"arm timer ({summary})? [y/N] "
    plan_block = "\n".join(plan_lines or [])
    full_prompt = f"{plan_block}\n{prompt}" if plan_block else prompt

    if confirm_fn is not None:
        try:
            answer = confirm_fn(full_prompt)
        except (EOFError, KeyboardInterrupt):
            return False, "cancelled"
        except Exception:  # noqa: BLE001 — broken confirm fails closed
            return False, "cancelled"
    elif console is not None and callable(getattr(console, "request_input", None)):
        if plan_lines and callable(getattr(console, "print", None)):
            for ln in plan_lines:
                console.print(ln, markup=False)
            ask_text = prompt
        else:
            ask_text = full_prompt
        answer = console_prompt.request_line(console, ask_text, secret=False)
        if answer is None:
            return False, "cancelled"
    else:
        reads_stdin = tools.confirm_reads_stdin()
        if reads_stdin and not console_prompt.stdin_is_tty():
            return False, "refused: cron add requires an interactive terminal"
        if reads_stdin and plan_block:
            print(plan_block)
            ask_text = prompt
        else:
            ask_text = full_prompt
        try:
            answer = tools._confirm(ask_text)
        except (EOFError, KeyboardInterrupt):
            return False, "cancelled"
        except Exception:  # noqa: BLE001 — broken confirm fails closed
            return False, "cancelled"

    if (answer or "").strip().lower() in ("y", "yes"):
        return True, ""
    return False, "cancelled"


# --------------------------------------------------------------------------- #
#  CRUD: add / list / get / stop
# --------------------------------------------------------------------------- #

def _schedule_summary(schedule: dict[str, Any]) -> str:
    kind = schedule.get("kind")
    if kind == KIND_ONCE:
        return f"once at {schedule.get('at')}"
    if kind == KIND_EVERY:
        return f"every {schedule.get('minutes')}m"
    if kind == KIND_DAILY:
        return f"daily at {schedule.get('time')} UTC"
    return str(kind)


def add_timer(
    *,
    task: str,
    schedule: dict[str, Any],
    budget: dict[str, Any],
    args: Optional[dict[str, str]] = None,
    project_root: Optional[Path | str] = None,
    now: Optional[float] = None,
    console: Any = None,
    confirm_fn: Optional[Callable[[str], str]] = None,
) -> dict[str, Any]:
    """Validate, interactively confirm, and persist a new owner timer."""
    t0 = time.time() if now is None else float(now)
    root = Path(str(project_root)).resolve() if project_root is not None else Path.cwd().resolve()

    clean_sched, first_due = normalize_schedule(schedule, now=t0)
    clean_budget = normalize_budget(budget, now=t0)
    pipeline, sha, bound_args = validate_stock_task(task, args, project_root=root)

    if clean_budget["until"] is not None:
        if first_due > _parse_iso(clean_budget["until"]):
            raise CronError("first firing falls after budget.until")

    cap_bits = [f"daily={clean_budget['daily_cap']}", f"spend=${clean_budget['spend_cap']:.2f}"]
    if clean_budget["max_firings"] is not None:
        cap_bits.append(f"max={clean_budget['max_firings']}")
    if clean_budget["until"] is not None:
        cap_bits.append(f"until={clean_budget['until']}")
    summary = f"task={task} {_schedule_summary(clean_sched)} caps=({', '.join(cap_bits)})"
    plan_lines = format_confirm_preview(pipeline, bound_args, clean_sched, clean_budget)

    ok, reason = confirm_cron_add(
        summary, plan_lines=plan_lines, console=console, confirm_fn=confirm_fn
    )
    if not ok:
        raise CronError(reason or "timer not confirmed")

    rec: dict[str, Any] = {
        "v": SCHEMA_VERSION,
        "id": f"c-{uuid.uuid4().hex[:10]}",
        "owner": "owner",
        "created_by": "owner",
        "created_at": _iso(t0),
        "schedule": clean_sched,
        "payload": {
            "kind": "task",
            "task": task.strip(),
            "args": bound_args,
            "task_sha256": sha,
            "project_root": str(root),
        },
        "capsule": {
            "owner_approved_at": _iso(t0),
            "yes": True,
            "block_on_ask": True,
        },
        "budget": clean_budget,
        "state": ARMED,
        "next_due": _iso(first_due),
        "last_firing": "",
        "last_result": "",
        "last_job_id": "",
        "firings_total": 0,
        "firings_today": 0,
        "firings_day": "",
        "spend_total": 0.0,
        "spend_by_job": {},
        "unpriced_total": 0,
        "unpriced_by_job": {},
    }
    with _locked(blocking=True):
        _write_record(rec)
    return rec


def list_timers(*, state: Optional[str] = None) -> list[dict[str, Any]]:
    """All timer records sorted by ``(state != armed, next_due or '', id)``."""
    root = cron_dir()
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(root.glob("c-*.json")):
        rec = _read_record(p)
        if rec is None:
            continue
        if state and rec.get("state") != state:
            continue
        out.append(rec)
    out.sort(key=lambda r: (0 if r.get("state") == ARMED else 1, str(r.get("next_due") or "~"), str(r.get("id") or "")))
    return out


def get_timer(timer_id: str) -> Optional[dict[str, Any]]:
    path = _timer_path(timer_id)
    if not path.is_file():
        return None
    return _read_record(path)


def stop_timer(timer_id: str, *, reason: str = "stopped by owner") -> dict[str, Any]:
    """Stop a timer. Fails closed if called by a non-owner context."""
    from xlii import job_runs

    why = job_runs.owner_refusal()
    if why:
        raise CronError(f"refused: {why}")

    path = _timer_path(timer_id)
    with _locked(blocking=True):
        if not path.is_file():
            raise CronError(f"no timer named {timer_id!r}")
        rec = _read_record(path)
        if rec is None:
            raise CronError(f"timer record {timer_id!r} is unreadable")
        if rec.get("state") == STOPPED:
            return rec
        rec["state"] = STOPPED
        rec["next_due"] = None
        rec["last_result"] = reason
        _write_record(rec)
        return rec


def add_reminder(
    *,
    message: str,
    at: str,
    seat: str = "secretary",
    from_calendar: bool = False,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Arm a C2 message-only reminder in the shared timers store (speak-easy #67).

    Allowed only for seats in :data:`REMINDER_SEATS` (``secretary``). Enforces
    C2 reminder limits: ``once_at`` only, at most :data:`MAX_REMINDER_HORIZON_S`
    (30 days) ahead, at most :data:`MAX_ARMED_REMINDERS` (20) armed at once,
    gone once fired, and words cleaned of control bytes and markup. Stored in
    UTC; owner surfaces convert to the box's local time zone on display.
    """
    clean_seat = (seat or "").strip().lower()
    if clean_seat not in REMINDER_SEATS:
        raise CronError(f"seat {seat!r} is not permitted to arm message-only reminders")

    clean_msg = clean_reminder_text(message)
    if not clean_msg:
        raise CronError("reminder message is empty after cleaning")

    t0 = time.time() if now is None else float(now)
    due = parse_reminder_time(at)
    if due <= t0:
        raise CronError("reminder time must be in the future")
    if (due - t0) > MAX_REMINDER_HORIZON_S:
        raise CronError("reminder cannot be set more than 30 days ahead")

    rec: dict[str, Any] = {
        "v": SCHEMA_VERSION,
        "id": f"c-{uuid.uuid4().hex[:10]}",
        "owner": "owner",
        "created_by": clean_seat,
        "created_at": _iso(t0),
        "schedule": {"kind": KIND_ONCE, "at": _iso(due)},
        "payload": {
            "kind": PAYLOAD_REMINDER,
            "message": clean_msg,
            "from_calendar": bool(from_calendar),
        },
        "capsule": {
            "code_only": True,
            "no_seat_turn": True,
            "seat_marked": True,
        },
        "budget": {
            "max_firings": 1,
            "until": None,
            "daily_cap": 1,
            "spend_cap": 0.0,
        },
        "state": ARMED,
        "next_due": _iso(due),
        "last_firing": "",
        "last_result": "",
        "last_job_id": "",
        "firings_total": 0,
        "firings_today": 0,
        "firings_day": "",
        "spend_total": 0.0,
        "spend_by_job": {},
        "unpriced_total": 0,
        "unpriced_by_job": {},
    }
    with _locked(blocking=True, lock_file=LOCK_FILE):
        armed_reminders = sum(1 for r in list_timers(state=ARMED) if is_reminder(r))
        if armed_reminders >= MAX_ARMED_REMINDERS:
            raise CronError(
                f"at most {MAX_ARMED_REMINDERS} armed reminders allowed; stop one before adding another"
            )
        _write_record(rec)
    return rec


def stop_reminder(
    timer_id: str,
    *,
    seat: str = "secretary",
    reason: str = "",
) -> dict[str, Any]:
    """Cancel a C2 message-only reminder created by *seat*. Refuses C1 owner
    task timers and timers created by any other seat."""
    clean_seat = (seat or "").strip().lower()
    if clean_seat not in REMINDER_SEATS:
        raise CronError(f"seat {seat!r} is not permitted to stop reminders")

    path = _timer_path(timer_id)
    with _locked(blocking=True, lock_file=LOCK_FILE):
        if not path.is_file():
            raise CronError(f"no reminder named {timer_id!r}")
        rec = _read_record(path)
        if rec is None:
            raise CronError(f"timer record {timer_id!r} is unreadable")
        if not is_reminder(rec) or str(rec.get("created_by") or "").strip().lower() != clean_seat:
            raise CronError(f"refused: {timer_id} is not a reminder created by {clean_seat}")
        if rec.get("state") == STOPPED:
            return rec
        rec["state"] = STOPPED
        rec["next_due"] = None
        rec["last_result"] = _one_line(reason or f"stopped by {clean_seat}")
        _write_record(rec)
        return rec


# --------------------------------------------------------------------------- #
#  Daemon tick
# --------------------------------------------------------------------------- #

@dataclass
class TickReport:
    skipped: str = ""
    fired: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)


def _advance_recurring(rec: dict[str, Any], now_epoch: float) -> None:
    """Compute the next due time strictly after *now_epoch*, or expire the
    timer if ``max_firings`` or ``until`` has been reached."""
    budget = rec.get("budget") or {}
    max_f = budget.get("max_firings")
    if max_f is not None and int(rec.get("firings_total") or 0) >= int(max_f):
        rec["state"] = EXPIRED
        rec["next_due"] = None
        return
    nxt = next_due_after(rec.get("schedule") or {}, now_epoch)
    if nxt is None:
        rec["state"] = DONE
        rec["next_due"] = None
        return
    until = budget.get("until")
    if until and nxt > _parse_iso(str(until)):
        rec["state"] = EXPIRED
        rec["next_due"] = None
        return
    rec["state"] = ARMED
    rec["next_due"] = _iso(nxt)


def _refresh_timer_spend(
    rec: dict[str, Any],
    *,
    extra_job: Optional[dict[str, Any]] = None,
) -> float:
    """Recompute cumulative USD spent (and unpriced ledger turn count) across
    every durable job fired by *rec*.

    Reads priced ledger dollars and unpriced counts via
    :func:`xlii.job_runs.spend` for every durable job tagged with this timer's
    ``cron_id`` (plus *extra_job* when given). Keeps the highest observed
    values per job id in ``rec["spend_by_job"]`` / ``rec["unpriced_by_job"]``
    so later job pruning never erases prior spend, while jobs that finish after
    a pass returned are picked up on the next pass.
    """
    from xlii import job_runs

    tid = str(rec.get("id") or "")
    by_job: dict[str, float] = {}
    raw_map = rec.get("spend_by_job")
    if isinstance(raw_map, dict):
        for jid, val in raw_map.items():
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            if math.isfinite(fval) and fval >= 0.0:
                by_job[str(jid)] = fval

    unpriced_by_job: dict[str, int] = {}
    raw_unp = rec.get("unpriced_by_job")
    if isinstance(raw_unp, dict):
        for jid, val in raw_unp.items():
            try:
                ival = int(val)
            except (TypeError, ValueError):
                continue
            if ival >= 0:
                unpriced_by_job[str(jid)] = ival

    jobs_to_check: dict[str, dict[str, Any]] = {}
    if tid:
        try:
            for jrec in job_runs.list_records():
                j_cid = jrec.get("cron_id") or (jrec.get("options") or {}).get("cron_id")
                jid = str(jrec.get("id") or "")
                if jid and j_cid == tid:
                    jobs_to_check[jid] = jrec
        except Exception:  # noqa: BLE001 — unreadable jobs dir preserves prior tally
            pass
    last_jid = str(rec.get("last_job_id") or "")
    if last_jid and last_jid not in jobs_to_check:
        try:
            loaded = job_runs.load(last_jid)
            if isinstance(loaded, dict):
                jobs_to_check[last_jid] = loaded
        except Exception:  # noqa: BLE001
            pass
    if isinstance(extra_job, dict):
        ejid = str(extra_job.get("id") or "")
        if ejid:
            jobs_to_check[ejid] = extra_job

    for jid, jrec in jobs_to_check.items():
        try:
            info = job_runs.spend(jrec) or {}
            usd = float(info.get("usd") or 0.0)
            unp = int(info.get("unpriced") or 0)
        except Exception:  # noqa: BLE001
            continue
        if math.isfinite(usd) and usd >= 0.0:
            by_job[jid] = max(by_job.get(jid, 0.0), usd)
        if unp > 0:
            unpriced_by_job[jid] = max(unpriced_by_job.get(jid, 0), unp)

    clean_map = {k: round(v, 6) for k, v in sorted(by_job.items())}
    clean_unp = {k: v for k, v in sorted(unpriced_by_job.items()) if v > 0}
    total = round(sum(clean_map.values()), 6)
    rec["spend_by_job"] = clean_map
    rec["spend_total"] = total
    rec["unpriced_by_job"] = clean_unp
    rec["unpriced_total"] = sum(clean_unp.values())
    return total


def _format_job_result(jrec: dict[str, Any]) -> tuple[str, bool]:
    """Summarize a durable job record for ``timer['last_result']``.
    Returns ``(result_line, is_blocked)``."""
    job_id = str(jrec.get("id") or "")
    job_state = str(jrec.get("state") or "")
    job_err = _one_line(jrec.get("error"))
    if job_err.startswith("blocked:"):
        return job_err, True
    if job_err.startswith("missed while off/DARK"):
        return job_err, False
    if job_state == "done":
        return f"ok (job {job_id})" + (f" · {job_err}" if job_err else ""), False
    if job_state == "queued":
        return f"posted (job {job_id})", False
    if job_state in ("running", "waiting"):
        return f"job {job_id} is {job_state}", False
    return f"failed (job {job_id}): {job_err or job_state}", False


def _is_inflight_result(last_result: str) -> bool:
    """True while ``last_result`` still describes an unfinished job."""
    txt = (last_result or "").strip()
    if txt.startswith("posted (job "):
        return True
    if txt.startswith("job ") and (
        " is queued" in txt or " is running" in txt or " is waiting" in txt
        or "not finished in this pass" in txt
    ):
        return True
    return False


def _sync_last_job(rec: dict[str, Any]) -> tuple[bool, bool]:
    """Overlay live job status and ledger spend onto *rec* in memory.

    Returns ``(changed, newly_blocked)``. Does not write to disk.
    """
    from xlii import job_runs

    prev_spend = float(rec.get("spend_total") or 0.0)
    prev_unp = int(rec.get("unpriced_total") or 0)
    prev_res = str(rec.get("last_result") or "")

    last_jid = str(rec.get("last_job_id") or "")
    jrec: Optional[dict[str, Any]] = None
    if last_jid:
        try:
            loaded = job_runs.load(last_jid)
            if isinstance(loaded, dict):
                jrec = loaded
        except Exception:  # noqa: BLE001
            jrec = None

    _refresh_timer_spend(rec, extra_job=jrec)

    newly_blocked = False
    skipped_slot = prev_res.startswith(_SKIPPED_SLOT)
    if jrec is not None and (_is_inflight_result(prev_res) or skipped_slot):
        new_res, is_blocked = _format_job_result(jrec)
        if skipped_slot and _is_inflight_result(new_res):
            pass    # the job goes on: the skipped slot stays the newest word
        elif new_res != prev_res:
            rec["last_result"] = new_res
            newly_blocked = is_blocked

    changed = (
        abs(float(rec.get("spend_total") or 0.0) - prev_spend) > 1e-9
        or int(rec.get("unpriced_total") or 0) != prev_unp
        or str(rec.get("last_result") or "") != prev_res
    )
    return changed, newly_blocked


def _live_view(rec: dict[str, Any]) -> dict[str, Any]:
    """Read-only copy of *rec* with live status and spend from its posted job."""
    copy = json.loads(json.dumps(rec))
    try:
        _sync_last_job(copy)
    except Exception:  # noqa: BLE001 — display never crashes on unreadable jobs dir
        pass
    return copy


def _active_previous_job_state(rec: dict[str, Any]) -> str:
    """Return the active state (``queued``/``running``/``waiting``) if *rec*'s
    ``last_job_id`` is still unfinished, else ``''``."""
    from xlii import job_runs

    last_jid = str(rec.get("last_job_id") or "")
    if not last_jid:
        return ""
    try:
        jrec = job_runs.load(last_jid)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(jrec, dict):
        return ""
    st = str(jrec.get("state") or "")
    if st in (job_runs.QUEUED, job_runs.RUNNING, job_runs.WAITING):
        return st
    return ""


def _spend_cap_hit(spend_total: float, budget: dict[str, Any]) -> Optional[float]:
    """Return the cap in USD if *spend_total* has reached or exceeded it."""
    raw_cap = budget.get("spend_cap")
    if isinstance(raw_cap, bool) or not isinstance(raw_cap, (int, float)):
        return None
    cap = float(raw_cap)
    if not math.isfinite(cap) or cap <= 0.0:
        return None
    if spend_total >= cap - 1e-9:
        return cap
    return None


def _default_fire_job(
    rec: dict[str, Any],
    pipeline: Any,
    cfg: Any,
    now_epoch: float,
    stop: Optional[Callable[[], bool]],
) -> dict[str, Any]:
    """Post the durable job and return immediately; durable-job runners
    (daemon ``_jobs_loop``, ``xlii job runner``, face idle pass) execute it
    outside the daemon's watch pass."""
    from xlii import job_runs

    payload = rec["payload"]
    sched = rec.get("schedule") or {}
    opts: dict[str, Any] = {
        "yes": True,
        "confirm_shell": True,
        "block_on_ask": True,
        "cron_id": rec["id"],
        "cron_due": str(rec.get("next_due") or _iso(now_epoch)),
        "cron_kind": str(sched.get("kind") or ""),
    }
    if sched.get("kind") == KIND_ONCE:
        opts["cron_grace_s"] = MISSED_ONCE_GRACE_S
    return job_runs.post(
        pipeline,
        dict(payload.get("args") or {}),
        project_root=payload["project_root"],
        xli_dir=None,
        options=opts,
        posted_by=f"cron:{rec['id']}",
    )


def tick(
    cfg: Any = None,
    *,
    now: Optional[float] = None,
    stop: Optional[Callable[[], bool]] = None,
    fire_fn: Optional[Callable[[dict[str, Any], Any, Any, float, Optional[Callable[[], bool]]], dict[str, Any]]] = None,
    notify: Optional[Callable[[str], None]] = None,
) -> TickReport:
    """One timer pass, called from the daemon's watch pass alone.

    Checks DARK itself before doing anything: under DARK no C1 task job is
    posted, and due C1 timers are marked missed and advanced so returning to
    LIVE never replays a backlog. C2 message-only reminders call no model and
    run no task, so they still fire and send by code under DARK (within
    :data:`MISSED_ONCE_GRACE_S`). When ``now`` is omitted, reads ``time.time()``
    fresh per timer so slow passes cannot skew later timers' grace windows or
    next due times.

    Holds :data:`TICK_LOCK_FILE` across the pass (so no overlapping tick
    mistakes a live ``firing`` record for a crashed orphan) and takes
    :data:`LOCK_FILE` only around short metadata transitions — never while
    posting/firing, so ``/cron add`` and ``/cron stop`` return immediately.
    """
    clock: Callable[[], float] = (lambda: time.time()) if now is None else (lambda: float(now))
    rep = TickReport()
    root = cron_dir()
    if not root.is_dir():
        return rep

    dark = _is_dark()
    with _locked(blocking=False, lock_file=TICK_LOCK_FILE) as acquired:
        if not acquired:
            rep.skipped = "busy"
            return rep

        # Phase 0 (short store lock): orphan recovery, finished-job sync, DARK pass, candidate snapshot.
        with _locked(blocking=True, lock_file=LOCK_FILE):
            t0 = clock()
            # Recover any timer stranded in FIRING by a crashed daemon (we hold
            # TICK_LOCK_FILE, so no live firing is in progress).
            for orphan in list_timers(state=FIRING):
                # the record says firing before its job is posted, so a firing a crash
                # cut short started its job: it counts against the caps like any other
                orphan["firings_total"] = int(orphan.get("firings_total") or 0) + 1
                orphan["firings_today"] = int(orphan.get("firings_today") or 0) + 1
                spend_total = _refresh_timer_spend(orphan)
                cap_hit = _spend_cap_hit(spend_total, orphan.get("budget") or {})
                if cap_hit is not None:
                    orphan["state"] = STOPPED
                    orphan["next_due"] = None
                    orphan["last_result"] = _one_line(
                        f"stopped: spend cap (${cap_hit:.2f}) reached (${spend_total:.2f} spent) "
                        f"· interrupted while firing (recovered at {_iso(t0)})"
                    )
                    rep.stopped.append(orphan["id"])
                elif (orphan.get("schedule") or {}).get("kind") == KIND_ONCE:
                    orphan["state"] = EXPIRED
                    orphan["next_due"] = None
                    orphan["last_result"] = f"interrupted while firing (recovered at {_iso(t0)})"
                    rep.expired.append(orphan["id"])
                else:
                    _advance_recurring(orphan, t0)
                    if orphan["state"] == EXPIRED:
                        orphan["last_result"] = f"interrupted while firing (recovered at {_iso(t0)})"
                        rep.expired.append(orphan["id"])
                    else:
                        orphan["last_result"] = f"interrupted while firing (resumed at {_iso(t0)})"
                _write_record(orphan)

            # Sync completed async jobs onto timer records (result, spend, unpriced).
            for existing in list_timers():
                if existing.get("state") == FIRING or not existing.get("last_job_id"):
                    continue
                # A timer that is over, with its last job's end already recorded,
                # has nothing left to sync: reading every job record and the
                # ledger for each of them on every pass grows with all the
                # timers ever set. /cron list and /cron show read live themselves.
                settled = str(existing.get("last_result") or "")
                if (
                    existing.get("state") != ARMED
                    and not _is_inflight_result(settled)
                    and not settled.startswith(_SKIPPED_SLOT)
                ):
                    continue
                changed, newly_blocked = _sync_last_job(existing)
                if newly_blocked:
                    rep.blocked.append(existing["id"])
                if existing.get("state") == ARMED:
                    cap_hit = _spend_cap_hit(float(existing.get("spend_total") or 0.0), existing.get("budget") or {})
                    if cap_hit is not None:
                        existing["state"] = STOPPED
                        existing["next_due"] = None
                        existing["last_result"] = _one_line(
                            f"stopped: spend cap (${cap_hit:.2f}) reached "
                            f"(${float(existing.get('spend_total') or 0.0):.2f} spent)"
                        )
                        rep.stopped.append(existing["id"])
                        changed = True
                if changed:
                    _write_record(existing)

            armed = [r for r in list_timers(state=ARMED) if r.get("next_due")]
            if not armed:
                if dark:
                    rep.skipped = "dark"
                return rep

            if dark:
                rep.skipped = "dark"
                due_ids: list[str] = []
                for rec in armed:
                    t_dark = clock()
                    due = _parse_iso(str(rec["next_due"]))
                    if due > t_dark:
                        continue
                    if is_reminder(rec):
                        # C2 message-only reminders call no model and run no task:
                        # they still go out by code under DARK (speak-easy #67).
                        due_ids.append(rec["id"])
                        continue
                    rec["last_result"] = f"missed while off/DARK at {_iso(t_dark)}"
                    if (rec.get("schedule") or {}).get("kind") == KIND_ONCE:
                        rec["state"] = EXPIRED
                        rec["next_due"] = None
                    else:
                        _advance_recurring(rec, t_dark)
                    _write_record(rec)
                    rep.missed.append(rec["id"])
                if not due_ids:
                    return rep
            else:
                due_ids = [
                    r["id"] for r in armed
                    if _parse_iso(str(r["next_due"])) <= t0
                ]

        run_fire = fire_fn or _default_fire_job

        for tid in due_ids:
            if stop is not None and stop():
                break

            # Peek whether this record is a C2 reminder so DARK gates only C1 tasks.
            peek = _read_record(_timer_path(tid))
            if peek is None or peek.get("state") != ARMED or not peek.get("next_due"):
                continue
            reminder_kind = is_reminder(peek)
            if not reminder_kind and _is_dark():
                rep.skipped = "dark"
                break

            if reminder_kind:
                t_timer = clock()
                today = _utc_day(t_timer)
                wire_text = ""
                clean_msg = ""
                fire_rec_rem: Optional[dict[str, Any]] = None
                with _locked(blocking=True, lock_file=LOCK_FILE):
                    rec = _read_record(_timer_path(tid))
                    if rec is None or rec.get("state") != ARMED or not rec.get("next_due") or not is_reminder(rec):
                        continue
                    due = _parse_iso(str(rec["next_due"]))
                    if due > t_timer:
                        continue
                    if (t_timer - due) > MISSED_ONCE_GRACE_S:
                        rec["state"] = EXPIRED
                        rec["next_due"] = None
                        rec["last_result"] = f"missed while off at {_iso(t_timer)}"
                        _write_record(rec)
                        rep.missed.append(tid)
                        continue
                    clean_msg = clean_reminder_text((rec.get("payload") or {}).get("message") or "")
                    wire_text = format_reminder_message(rec)
                    if not wire_text:
                        rec["state"] = EXPIRED
                        rec["next_due"] = None
                        rec["last_result"] = "skipped: reminder text empty after cleaning"
                        _write_record(rec)
                        rep.expired.append(tid)
                        continue
                    if notify is None:
                        rec["state"] = DONE
                        rec["next_due"] = None
                        rec["last_firing"] = _iso(t_timer)
                        rec["firings_day"] = today
                        rec["firings_today"] = int(rec.get("firings_today") or 0) + 1
                        rec["firings_total"] = int(rec.get("firings_total") or 0) + 1
                        rec["last_result"] = _one_line(f"fired (no phone channel): {clean_msg}")
                        _write_record(rec)
                        rep.fired.append(tid)
                        continue
                    rec["state"] = FIRING
                    _write_record(rec)
                    fire_rec_rem = json.loads(json.dumps(rec))

                if fire_rec_rem is None:
                    continue

                rem_exc: Optional[Exception] = None
                try:
                    notify(wire_text)
                except Exception as e:  # noqa: BLE001 — one bad notify never kills the tick
                    rem_exc = e

                with _locked(blocking=True, lock_file=LOCK_FILE):
                    fresh = _read_record(_timer_path(tid)) or fire_rec_rem
                    stopped_mid = fresh.get("state") == STOPPED
                    fresh["last_firing"] = _iso(t_timer)
                    if fresh.get("firings_day") != today:
                        fresh["firings_day"] = today
                        fresh["firings_today"] = 0
                    fresh["firings_total"] = int(fresh.get("firings_total") or 0) + 1
                    fresh["firings_today"] = int(fresh.get("firings_today") or 0) + 1
                    res_line = (
                        _one_line(f"error: {type(rem_exc).__name__}: {rem_exc}")
                        if rem_exc is not None
                        else _one_line(f"sent to owner: {clean_msg}")
                    )
                    if stopped_mid:
                        fresh["state"] = STOPPED
                        fresh["next_due"] = None
                        owner_note = fresh.get("last_result") or "stopped by owner"
                        fresh["last_result"] = _one_line(f"{owner_note} (in-flight: {res_line})")
                    else:
                        fresh["state"] = DONE
                        fresh["next_due"] = None
                        fresh["last_result"] = res_line
                    _write_record(fresh)
                    rep.fired.append(tid)
                continue

            # Phase A (short store lock): read clock fresh for this timer, re-read record,
            # check caps/spend/overlap/pin/posture, mark FIRING.
            fire_rec: Optional[dict[str, Any]] = None
            pipeline: Any = None
            t_timer = clock()
            today = _utc_day(t_timer)
            with _locked(blocking=True, lock_file=LOCK_FILE):
                rec = _read_record(_timer_path(tid))
                if rec is None or rec.get("state") != ARMED or not rec.get("next_due"):
                    continue
                due = _parse_iso(str(rec["next_due"]))
                if due > t_timer:
                    continue

                budget = rec.get("budget") or {}
                sched = rec.get("schedule") or {}

                # 1. Budget expiry checks (until, max_firings, spend_cap)
                until = budget.get("until")
                if until and t_timer > _parse_iso(str(until)):
                    rec["state"] = EXPIRED
                    rec["next_due"] = None
                    rec["last_result"] = f"expired: until ({until}) passed"
                    _write_record(rec)
                    rep.expired.append(tid)
                    continue

                max_f = budget.get("max_firings")
                if max_f is not None and int(rec.get("firings_total") or 0) >= int(max_f):
                    rec["state"] = EXPIRED
                    rec["next_due"] = None
                    rec["last_result"] = f"expired: max_firings ({max_f}) reached"
                    _write_record(rec)
                    rep.expired.append(tid)
                    continue

                spend_total = _refresh_timer_spend(rec)
                cap_hit = _spend_cap_hit(spend_total, budget)
                if cap_hit is not None:
                    rec["state"] = STOPPED
                    rec["next_due"] = None
                    rec["last_result"] = _one_line(
                        f"stopped: spend cap (${cap_hit:.2f}) reached (${spend_total:.2f} spent)"
                    )
                    _write_record(rec)
                    rep.stopped.append(tid)
                    continue

                # 2. Missed once_at never fires late (§5, §7.2)
                if sched.get("kind") == KIND_ONCE and (t_timer - due) > MISSED_ONCE_GRACE_S:
                    rec["state"] = EXPIRED
                    rec["next_due"] = None
                    rec["last_result"] = f"missed while off/DARK at {_iso(t_timer)}"
                    _write_record(rec)
                    rep.missed.append(tid)
                    continue

                # 3. Overlap guard: skip posting a duplicate while the previous job is still active
                active_state = _active_previous_job_state(rec)
                if active_state:
                    prev_jid = str(rec.get("last_job_id") or "")
                    rec["last_result"] = f"{_SKIPPED_SLOT}{prev_jid} still {active_state}"
                    _advance_recurring(rec, t_timer)
                    _write_record(rec)
                    continue

                # 4. Daily cap check
                if rec.get("firings_day") != today:
                    rec["firings_day"] = today
                    rec["firings_today"] = 0
                daily_cap = int(budget.get("daily_cap") or 1)
                if int(rec.get("firings_today") or 0) >= daily_cap:
                    rec["last_result"] = f"skipped: daily cap ({daily_cap}) reached"
                    _advance_recurring(rec, t_timer)
                    _write_record(rec)
                    continue

                # 5. Pinned task SHA-256 verification (stops timer if task file changed)
                payload = rec.get("payload") or {}
                task_name = str(payload.get("task") or "")
                pinned_sha = str(payload.get("task_sha256") or "")
                try:
                    tpath = stock_task_path(task_name)
                    live_sha = _sha256_file(tpath)
                except (CronError, OSError):
                    live_sha = ""
                if not live_sha or live_sha != pinned_sha:
                    rec["state"] = STOPPED
                    rec["next_due"] = None
                    rec["last_result"] = f"stopped: task file {task_name}.toml changed — re-add to re-approve"
                    _write_record(rec)
                    rep.stopped.append(tid)
                    continue

                try:
                    pipeline, _sha, _args = validate_stock_task(
                        task_name, payload.get("args"), project_root=payload.get("project_root") or "."
                    )
                except CronError as e:
                    rec["state"] = STOPPED
                    rec["next_due"] = None
                    rec["last_result"] = f"stopped: task invalid ({e})"
                    _write_record(rec)
                    rep.stopped.append(tid)
                    continue

                # 6. Brain posture at fire time (§4)
                posture_why = _paranoid_block_reason(pipeline, cfg)
                if posture_why:
                    rec["last_result"] = posture_why
                    if sched.get("kind") == KIND_ONCE:
                        rec["state"] = EXPIRED
                        rec["next_due"] = None
                    else:
                        _advance_recurring(rec, t_timer)
                    _write_record(rec)
                    continue

                # Mark FIRING and release LOCK_FILE before posting the job.
                rec["state"] = FIRING
                _write_record(rec)
                fire_rec = json.loads(json.dumps(rec))

            if fire_rec is None:
                continue

            # Phase B (OUTSIDE LOCK_FILE): post the job so /cron add and /cron stop never block.
            job_rec: Optional[dict[str, Any]] = None
            fire_exc: Optional[Exception] = None
            try:
                job_rec = run_fire(fire_rec, pipeline, cfg, t_timer, stop)
            except Exception as e:  # noqa: BLE001 — one bad timer never kills the tick
                fire_exc = e

            # Phase C (short store lock): re-read record, preserve concurrent /cron stop,
            # update counters/spend/state using fresh clock for next_due.
            t_after = clock()
            with _locked(blocking=True, lock_file=LOCK_FILE):
                fresh = _read_record(_timer_path(tid)) or fire_rec
                stopped_mid_fire = fresh.get("state") == STOPPED
                sched = fresh.get("schedule") or {}
                budget = fresh.get("budget") or {}

                fresh["last_firing"] = _iso(t_timer)
                if fresh.get("firings_day") != today:
                    fresh["firings_day"] = today
                    fresh["firings_today"] = 0
                fresh["firings_total"] = int(fresh.get("firings_total") or 0) + 1
                fresh["firings_today"] = int(fresh.get("firings_today") or 0) + 1

                if fire_exc is not None:
                    spend_total = _refresh_timer_spend(fresh)
                    err_line = _one_line(f"error: {type(fire_exc).__name__}: {fire_exc}")
                    cap_hit = _spend_cap_hit(spend_total, budget)
                    if stopped_mid_fire:
                        fresh["state"] = STOPPED
                        fresh["next_due"] = None
                        owner_note = fresh.get("last_result") or "stopped by owner"
                        fresh["last_result"] = _one_line(f"{owner_note} (in-flight: {err_line})")
                    elif cap_hit is not None:
                        fresh["state"] = STOPPED
                        fresh["next_due"] = None
                        fresh["last_result"] = _one_line(
                            f"stopped: spend cap (${cap_hit:.2f}) reached (${spend_total:.2f} spent) · {err_line}"
                        )
                        rep.stopped.append(tid)
                    else:
                        fresh["last_result"] = err_line
                        _advance_recurring(fresh, t_after)
                    _write_record(fresh)
                    rep.fired.append(tid)
                    continue

                jrec = job_rec if isinstance(job_rec, dict) else {}
                job_id = str(jrec.get("id") or "")
                fresh["last_job_id"] = job_id
                spend_total = _refresh_timer_spend(fresh, extra_job=jrec)

                result_line, is_blocked = _format_job_result(jrec)
                if is_blocked:
                    rep.blocked.append(tid)

                cap_hit = _spend_cap_hit(spend_total, budget)
                if stopped_mid_fire:
                    fresh["state"] = STOPPED
                    fresh["next_due"] = None
                    owner_note = fresh.get("last_result") or "stopped by owner"
                    fresh["last_result"] = _one_line(f"{owner_note} (in-flight: {result_line})")
                elif cap_hit is not None:
                    fresh["state"] = STOPPED
                    fresh["next_due"] = None
                    fresh["last_result"] = _one_line(
                        f"stopped: spend cap (${cap_hit:.2f}) reached (${spend_total:.2f} spent) · {result_line}"
                    )
                    rep.stopped.append(tid)
                else:
                    fresh["last_result"] = result_line
                    if sched.get("kind") == KIND_ONCE:
                        fresh["state"] = DONE
                        fresh["next_due"] = None
                    else:
                        _advance_recurring(fresh, t_after)
                _write_record(fresh)
                rep.fired.append(tid)

    return rep


# --------------------------------------------------------------------------- #
#  Formatting for CLI & REPL
# --------------------------------------------------------------------------- #

def format_timer_list(timers: list[dict[str, Any]]) -> str:
    if not timers:
        return "no timers set."
    lines: list[str] = []
    for raw in timers:
        r = _live_view(raw)
        sched = _schedule_summary(r.get("schedule") or {})
        due = r.get("next_due") or "—"
        last = r.get("last_result") or "never fired"
        if is_reminder(r):
            msg = clean_reminder_text((r.get("payload") or {}).get("message") or "")
            preview = msg if len(msg) <= 48 else msg[:47] + "…"
            local_due = format_local_time(due) if due != "—" else "—"
            src = " [cal]" if (r.get("payload") or {}).get("from_calendar") else ""
            lines.append(
                f"{r['id']}  {r.get('state', '?'):7s}  by={r.get('created_by', '?')}  "
                f"reminder={preview!r}{src}  next={local_due}  last={last}"
            )
            continue
        task = (r.get("payload") or {}).get("task", "?")
        lines.append(
            f"{r['id']}  {r.get('state', '?'):7s}  owner={r.get('owner', '?')}  "
            f"task={task}  ({sched})  next={due}  last={last}"
        )
    return "\n".join(lines)


def format_timer_detail(raw: dict[str, Any]) -> str:
    r = _live_view(raw)
    payload = r.get("payload") or {}
    if is_reminder(r):
        msg = clean_reminder_text(payload.get("message") or "")
        due_utc = r.get("next_due") or "—"
        due_local = format_local_time(due_utc) if due_utc != "—" else "—"
        from_cal = (
            "yes (untrusted calendar text)"
            if payload.get("from_calendar")
            else "no (still sent with code-set seat mark)"
        )
        wire_preview = format_reminder_message(r)
        lines = [
            f"timer:      {r['id']} ({r.get('state')})",
            "kind:       reminder (C2 message-only · code-only send, code-set seat mark, no seat turn, fires under DARK)",
            f"owner:      {r.get('owner')} (created {r.get('created_at')} by {r.get('created_by')})",
            f"schedule:   {_schedule_summary(r.get('schedule') or {})}",
            f"due_local:  {due_local}",
            f"next_due:   {due_utc}",
            f"message:    {msg}",
            f"wire:       {wire_preview}",
            f"calendar:   {from_cal}",
            f"firings:    total={r.get('firings_total', 0)} (max 1, gone once fired)",
            f"last_fire:  {format_local_time(r.get('last_firing') or '') if r.get('last_firing') else '—'}",
            f"last_result:{' ' + r['last_result'] if r.get('last_result') else ' —'}",
        ]
        return "\n".join(lines)
    budget = r.get("budget") or {}
    capsule = r.get("capsule") or {}
    unpriced = int(r.get("unpriced_total") or 0)
    unpriced_tail = f" ({unpriced} unpriced — counted as $0)" if unpriced else ""
    lines = [
        f"timer:      {r['id']} ({r.get('state')})",
        f"owner:      {r.get('owner')} (created {r.get('created_at')} by {r.get('created_by')})",
        f"schedule:   {_schedule_summary(r.get('schedule') or {})}",
        f"next_due:   {r.get('next_due') or '—'}",
        f"task:       {payload.get('task')} (sha256 {str(payload.get('task_sha256') or '')[:12]}…)",
        f"args:       {json.dumps(payload.get('args') or {}, sort_keys=True)}",
        f"root:       {payload.get('project_root') or '—'}",
        f"capsule:    yes={bool(capsule.get('yes', True))} block_on_ask={bool(capsule.get('block_on_ask', True))} approved={capsule.get('owner_approved_at') or '—'}",
        f"budget:     max_firings={budget.get('max_firings')} until={budget.get('until')} "
        f"daily_cap={budget.get('daily_cap')} spend_cap=${float(budget.get('spend_cap') or 0):.2f}",
        f"spend:      ${float(r.get('spend_total') or 0.0):.4f} / ${float(budget.get('spend_cap') or 0):.2f}{unpriced_tail}",
        f"firings:    total={r.get('firings_total', 0)} today={r.get('firings_today', 0)} ({r.get('firings_day') or '—'})",
        f"last_fire:  {r.get('last_firing') or '—'} (job {r.get('last_job_id') or '—'})",
        f"last_result:{' ' + r['last_result'] if r.get('last_result') else ' —'}",
    ]
    return "\n".join(lines)
