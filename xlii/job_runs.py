"""Durable task runs — the J0 job record (not ``job_run.py``, the farm ticket runner).

A task posted with ``/tasks --durable`` lives at ``<config>/jobs/runs/<id>.json``:
the task, its :class:`~xlii.tasks.TaskRun` cursor, a state, a lease and
progress. A runner (``xlii job run-due``) claims a ``queued`` record, holds a
lease it renews from a heartbeat thread and at every checkpoint, and runs the
steps headless. A runner that dies (kill -9, a reboot) stops renewing; the next
runner finds the lease expired and requeues the record **at its cursor**, so the
step that was in flight runs again. That is at-least-once: a step is idempotent,
or declares ``once = true`` (its recorded output is reused; a step that started
and recorded nothing fails by name instead of running twice).

States: ``queued`` → ``running`` → ``done`` | ``failed`` | ``cancelled``; an
expired lease takes ``running`` back to ``queued``. A step that asks to be tried
later with a class its ``retry`` lists (J1) takes ``running`` to ``waiting``
until ``until``; the next pass after that queues it again at the same step.
The waits are capped by the step's ``for``, measured from its first failure.

The owner in the loop (J3, decision 8): a gate that would prompt — the shell
gate on a shell step or a split branch (network, system, unclassifiable, or a
plain shell step when the job was posted without ``yes``) — never prompts and
never auto-denies here. Nothing of the step runs; the job goes ``waiting`` with
reason ``owner`` and an ``ask`` (the step, the command verbatim but redacted,
the gate's reason, a request id). :func:`approve` records the owner's yes,
bound to that step and the sha256 of that exact command, and queues the job at
the same step: the gate is met again and this time passes. A different command
at that step asks again. :func:`deny` fails the job by name ("the owner denied:
<command>"). A split branch waits alone: the others run, and are recorded as
finished. Nobody but the owner answers: :func:`owner_refusal` refuses inside a
step (``XLII_JOB_ID``), an agent's shell (``XLII_AGENT``), a seat's instrument
(``XLII_SEAT``), a task step, a background job thread and a tool context. The
time spent waiting on the owner never counts against a step's retry ``for``. A
job may carry ``owner_wait_s`` (``jobs.owner_wait`` in the config, e.g.
``"48h"``): past it the job fails by name; without it the job waits until the
owner answers.

Not a job-board ticket kind: the board's lease cannot renew, tickets can leave
the box, and the board lives under the home dir. Every write is the board's
flock read-modify-write (``job_board.JobBoard.note``) with an atomic replace.

Step environment: every step a durable runner starts sees ``XLII_JOB_ID`` (this
job's id) and ``XLII_PYTHON`` (xlii's own interpreter) — porter's ``fetch-for``
(proposals/porter.md W1) runs the shipped script with it and proves its
hand-off against this job's record.

Step processes: each shell step runs in its own process group, recorded in the
lease. On this host, a runner that requeues a dead runner's job first stops that
group (SIGTERM, then SIGKILL), so the step's group never runs twice at once; a
step forked from the runner's main thread also dies with the runner
(``PR_SET_PDEATHSIG``). A process that left the group (``setsid``, a double
fork) is not in it: ``xlii job runner`` is a child subreaper and sweeps such
descendants when it stops (J2); a face or daemon runner, or a runner killed
outside its systemd unit, leaves them running.
A lease held on another host expires only by its TTL. Durable jobs assume one
machine per config dir. (proposals/durable-jobs.md J0)

Stopping a runner (J2): ``run_due(stop=…)`` is read before each claim and while
a job runs. Once it is set no new step or split branch starts; a step that
finishes within ``grace_s`` keeps its result and the job is queued again at the
next step; a step still running after the grace has its process groups stopped
(SIGTERM, then SIGKILL; one that starts later is killed at once) and the job is
queued again at that step — unless the step's own process handles the SIGTERM
and exits 0, which keeps its result. Either way the record is ``queued`` with no lease
when the runner exits, so the next runner starts at once instead of waiting
out a TTL. A step that fails while the runner is stopping is presumed the
stop's doing: nothing about it is written, and it runs again.
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Optional

from xlii.atomicio import write_text_atomic
from xlii.job_asks import AGENT_VAR, printable

SCHEMA_VERSION = 1
KIND_TASK = "task"

QUEUED = "queued"
RUNNING = "running"
WAITING = "waiting"      # a step asked to be tried later (J1), or waits on the owner (J3)
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
TERMINAL = (DONE, FAILED, CANCELLED)

DEFAULT_LEASE_S = 300          # proposals/durable-jobs.md decision 2: five minutes
DEFAULT_GRACE_S = 20.0         # how long a stopping runner lets the current step finish (J2)
HISTORY_CAP = 50
PRUNE_AFTER_S = 30 * 86400     # finished records older than this are removed by run_due

J0_STEP_KINDS_NOTE = ("durable jobs run shell, split, seat, owner, wait and each steps "
                      "and one-action /play lines of an argv card "
                      "(an each block's body too); "
                      "agent steps and other slash steps need a session")
PREVIEW_CHARS = 1500     # what an ask keeps of a plan line's preview (grok-film G3)

# Set on every step a durable runner starts (porter W1): the job's own id, and
# xlii's interpreter, so a step runs xlii's scripts as ``"$XLII_PYTHON" -P -m …``.
JOB_ID_VAR = "XLII_JOB_ID"
PYTHON_VAR = "XLII_PYTHON"

GLYPH = {QUEUED: "◦", RUNNING: "⠹", WAITING: "…", DONE: "✓", FAILED: "✗", CANCELLED: "⊘"}

OWNER = "owner"          # the waiting reason of a job that needs the owner's yes (J3)
POLL = "poll"            # the waiting reason of a wait step between looks (J5)
QUESTION = "question"    # an ask's kind when an owner step asks yes or no (J5)

# AGENT_VAR (``XLII_AGENT``, from xlii.job_asks) is set on every bash an agent
# runs and on every agent harness: an agent is never the owner (J3).

_ID_RE = re.compile(r"^d-[0-9a-f]{12}$")


class JobRunError(Exception):
    """A durable job record is missing or unusable."""


class LeaseLost(JobRunError):
    """This runner no longer holds the record's lease; it must stop without writing."""


class JobCancelled(JobRunError):
    """Cancellation was requested; the runner stops at the checkpoint."""


class RunnerStopped(JobRunError):
    """The runner is stopping (J2); the job goes back to ``queued`` at its cursor."""


# --------------------------------------------------------------------------- #
#  Storage
# --------------------------------------------------------------------------- #

def runs_root() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "jobs" / "runs"


def is_durable_id(job_id: str) -> bool:
    return bool(_ID_RE.match((job_id or "").strip()))


def _path(job_id: str) -> Path:
    if not is_durable_id(job_id):
        raise JobRunError(f"not a durable job id: {job_id!r}")
    return runs_root() / f"{job_id}.json"


def log_path(job_id: str) -> Path:
    return _path(job_id).with_suffix(".log")


def _iso(t: Optional[float] = None) -> str:
    value = time.time() if t is None else t
    try:
        when = datetime.fromtimestamp(value, timezone.utc)
    except (OverflowError, ValueError, OSError):
        # out of datetime's range (or not a number): the nearest end, never a crash
        edge = datetime.max if value > 0 else datetime.min
        when = edge.replace(tzinfo=timezone.utc)
    return when.isoformat(timespec="seconds")


def _epoch(stamp: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except (TypeError, ValueError):
        return None


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """One blocking flock over the runs root: every read-modify-write holds it."""
    root = runs_root()
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _well_formed(rec: Any) -> bool:
    """The shape every reader relies on; anything else is treated as unreadable."""
    if not isinstance(rec, dict) or not is_durable_id(str(rec.get("id", ""))):
        return False
    if not isinstance(rec.get("state"), str):
        return False
    run = rec.get("run")
    if not isinstance(run, dict):
        return False
    steps = run.get("steps")
    if not isinstance(steps, list) or not all(isinstance(st, dict) for st in steps):
        return False
    cursor = run.get("cursor", 0)
    if isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 0:
        return False
    for key, kind in (("options", dict), ("lease", dict), ("progress", dict), ("history", list)):
        if rec.get(key) is not None and not isinstance(rec[key], kind):
            return False
    if rec.get("retry") is not None and not isinstance(rec["retry"], dict):
        return False
    if rec.get("ask") is not None and not isinstance(rec["ask"], dict):
        return False
    if rec.get("approvals") is not None and not isinstance(rec["approvals"], list):
        return False
    if rec.get("poll") is not None and not isinstance(rec["poll"], dict):
        return False
    until = rec.get("until")
    if until is not None and (isinstance(until, bool) or not isinstance(until, (int, float))):
        return False
    lease = rec.get("lease")
    return lease is None or isinstance(lease.get("steps", []), list)


_WARNED_MALFORMED: set[str] = set()


def _read_file(path: Path) -> Optional[dict]:
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not _well_formed(rec):
        if str(path) not in _WARNED_MALFORMED:   # once per record per process, not every pass
            _WARNED_MALFORMED.add(str(path))
            print(f"xlii: skipping malformed durable job record {path}", file=sys.stderr, flush=True)
        return None
    return rec


def _write(rec: dict) -> None:
    rec["updated_at"] = _iso()
    write_text_atomic(_path(rec["id"]), json.dumps(rec, indent=2) + "\n")


def _mutate(job_id: str, fn: Callable[[dict], bool]) -> dict:
    """Read the record under the lock, apply ``fn`` (it edits in place and returns
    whether to write), write it atomically. An exception from ``fn`` writes nothing."""
    path = _path(job_id)
    with _locked():
        rec = _read_file(path)
        if rec is None:
            raise JobRunError(f"no durable job {job_id}")
        if fn(rec):
            _write(rec)
        return rec


def load(job_id: str) -> Optional[dict]:
    try:
        return _read_file(_path(job_id))
    except JobRunError:
        return None


def list_records() -> list[dict]:
    """Every readable record, oldest first."""
    root = runs_root()
    if not root.is_dir():
        return []
    out = [rec for p in root.glob("d-*.json") if (rec := _read_file(p)) is not None]
    out.sort(key=lambda r: (str(r.get("created_at", "")), str(r.get("id", ""))))
    return out


# The owner's asks and answers are the provenance an approval is checked
# against (J3): they outlive the history's rolling window, up to this many.
_PINNED = ("asked", "approved", "denied")
PINNED_CAP = 200


def _history(rec: dict, event: str, note: str = "", **extra: Any) -> None:
    hist = list(rec.get("history") or [])
    hist.append({"at": _iso(), "event": event, "cursor_id": _cursor_id(rec),
                 "note": printable(note), **extra})
    head = [h for h in hist[:-HISTORY_CAP] if isinstance(h, dict) and h.get("event") in _PINNED]
    rec["history"] = head[-PINNED_CAP:] + hist[-HISTORY_CAP:]


def _cursor_id(rec: dict) -> str:
    """The step the job is at; inside an each block ``<block>.<item>.<body
    step>`` (J5b), so a step's retry and look windows close when it moves on."""
    from xlii.tasks.each import cursor_label

    return cursor_label(rec.get("run") or {})


def _units(step: dict) -> int:
    """How much of a job's progress one step is: a split counts its branches,
    every other step one (a branch is counted with its split, never alone)."""
    branches = step.get("split") or []
    return len(branches) if isinstance(branches, list) and branches else 1


def _progress(run_dict: dict) -> dict:
    """``{done, total, step}`` for a run (decision 7). A split counts each of its
    branches, so a long fan-out moves as its branches finish; a step the run
    jumped past counts as done."""
    steps = [st for st in (run_dict.get("steps") or []) if isinstance(st, dict)]
    branch_ids = {str(b) for st in steps for b in (st.get("split") or []) if isinstance(st.get("split"), list)}
    counted = [(i, st) for i, st in enumerate(steps) if str(st.get("id") or "") not in branch_ids]
    total = sum(_units(st) for _i, st in counted)
    cursor = int(run_dict.get("cursor") or 0)
    done = sum(_units(st) for i, st in counted if i < cursor)
    if cursor < len(steps):
        at = steps[cursor]
        if at.get("split"):
            finished = (run_dict.get("split_done") or {}).get(str(at.get("id") or ""), [])
            done += len([b for b in finished if b in (at.get("split") or [])])
    from xlii.tasks.each import cursor_label, each_progress

    step = cursor_label(run_dict) if cursor < len(steps) else ""
    out = {"done": min(done, total), "total": total, "step": step}
    items = each_progress(run_dict)
    if items:
        out["items"] = items   # J5b: inside an each block, its items and body steps
    return out


def _last_line(text: str, limit: int = 200) -> str:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    last = lines[-1].strip() if lines else ""
    return last if len(last) <= limit else last[: limit - 1] + "…"


# --------------------------------------------------------------------------- #
#  Post
# --------------------------------------------------------------------------- #

def post(
    pipeline: Any,
    args: Optional[dict[str, str]],
    *,
    project_root: Path | str,
    xli_dir: Optional[Path | str],
    options: Optional[dict[str, Any]] = None,
    lease_s: float = DEFAULT_LEASE_S,
    carry0: str = "",
    posted_by: str = "",
) -> dict:
    """Write a ``queued`` record for ``pipeline`` and return it. Nothing runs here.
    A seat step whose seat (with ``args`` bound) is not on the roster, or is a
    traffic seat, is refused here (J5). So is a value that is a placeholder, a
    ``kind = "file"`` param that names no readable file (read from
    *project_root* when relative; it runs as that full path), and a
    ``one_of`` group not given exactly one value (2026-10-18:
    ``track=<silent.wav>`` was posted, claimed, and failed at step 1)."""
    from xlii import tasks as T
    from xlii.job_steps import seat_step_refusals
    from xlii.tasks.parse import post_refusals

    bad_values, args = post_refusals(pipeline, dict(args or {}), base=str(project_root))
    if bad_values:
        raise JobRunError("; ".join(bad_values))
    refused = seat_step_refusals(pipeline, dict(args or {}))
    if refused:
        raise JobRunError("; ".join(refused))
    from xlii.tasks.parse import loop_max_refusals

    bad = loop_max_refusals(pipeline, dict(args or {}))
    if bad:
        raise JobRunError("; ".join(bad))
    from xlii.job_steps import posted_play_refusals

    bad = posted_play_refusals(pipeline, dict(args or {}))
    if bad:
        raise JobRunError("; ".join(bad))
    opts = dict(options or {})
    owner_wait_s = _owner_wait_s(opts.get("owner_wait"))
    try:
        run = T.new_run(pipeline, carry0=carry0, keep_going=bool(opts.get("keep_going")), args=args)
    except T.TaskError as e:
        raise JobRunError(str(e)) from None          # a card param off its enum (G1)
    steps = run.steps
    first = (str(steps[0].get("id") or "") or "1") if steps else ""
    progress = _progress(run.to_dict())
    rec: dict[str, Any] = {
        "v": SCHEMA_VERSION,
        "id": f"d-{uuid.uuid4().hex[:12]}",
        "kind": KIND_TASK,
        "name": pipeline.name or "inline",
        "state": QUEUED,
        "created_at": _iso(),
        "updated_at": _iso(),
        "posted_by": posted_by or socket.gethostname(),
        "project_root": str(project_root),
        "xli_dir": str(xli_dir) if xli_dir else None,
        "options": {
            "yes": bool(opts.get("yes", False)),
            "confirm_shell": bool(opts.get("confirm_shell", True)),
            "keep_going": bool(opts.get("keep_going", False)),
            "carry_max_chars": opts.get("carry_max_chars", T.DEFAULT_CARRY_MAX_CHARS),
            "lease_s": float(lease_s),
            "owner_wait_s": owner_wait_s,
            "block_on_ask": bool(opts.get("block_on_ask", False)),
            **({"cron_id": str(opts["cron_id"])} if opts.get("cron_id") else {}),
            **({"cron_due": str(opts["cron_due"])} if opts.get("cron_due") else {}),
            **({"cron_kind": str(opts["cron_kind"])} if opts.get("cron_kind") else {}),
            **({"cron_grace_s": float(opts["cron_grace_s"])} if opts.get("cron_grace_s") is not None else {}),
        },
        **({"cron_id": str(opts["cron_id"])} if opts.get("cron_id") else {}),
        "run": run.to_dict(),
        "lease": None,
        "attempts": 0,
        "requeues": 0,
        "progress": {"done": 0, "total": progress["total"], "step": first},
        "last": "",
        "error": "",
        "cancel_requested": False,
        "until": None,
        "reason": None,
        "ask": None,          # what the owner is asked to approve (J3)
        "approvals": [],      # the owner's recorded answers: {request, step, sha, iter, verdict, …} (J3, J5)
        "poll": None,         # a wait step's looks so far: {step, first_polled_at, polls, last} (J5)
        "history": [],
    }
    _history(rec, "posted")
    with _locked():
        _write(rec)
    return rec


def _owner_wait_s(raw: Any) -> Optional[float]:
    """The owner-wait cap in seconds from ``"48h"`` / a number; None when unset.
    A malformed value is refused at post time, not swallowed."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
    else:
        from xlii.failure_class import parse_duration

        try:
            value = parse_duration(raw)
        except ValueError as e:
            raise JobRunError(f"owner_wait: {e}") from e
    if not math.isfinite(value) or value <= 0:
        raise JobRunError(f"owner_wait must be a positive duration, not {raw!r}")
    return value


# --------------------------------------------------------------------------- #
#  The lease
# --------------------------------------------------------------------------- #

def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def new_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by another user
    except OSError:
        return False
    return True


def _proc_stat(pid: int) -> tuple[str, str]:
    """``(state, start time)`` of a process from ``/proc``; empty where unknown."""
    try:
        data = Path(f"/proc/{int(pid)}/stat").read_text()
    except (OSError, ValueError):
        return "", ""
    fields = data.rsplit(")", 1)[-1].split()
    # After the command name: field 3 (state) is index 0, field 22 (starttime) index 19.
    return (fields[0] if fields else ""), (fields[19] if len(fields) > 19 else "")


def _same_machine(lease: dict) -> bool:
    """The lease was taken on this host in this boot (a pid in it means something here)."""
    boot = _boot_id()
    return (lease.get("host") == socket.gethostname()
            and bool(boot) and str(lease.get("boot_id") or "") == boot)


def lease_expired(lease: Optional[dict], now: float) -> bool:
    """Whether a lease no longer holds. On this host and boot the holder's process
    decides: alive with its recorded start time is held whatever the wall clock
    says (a suspended laptop), gone or reused is expired now. On this host after
    a reboot it is expired. Elsewhere, ``expires_at`` decides."""
    if not lease:
        return True
    if lease.get("host") == socket.gethostname():
        boot = _boot_id()
        held = str(lease.get("boot_id") or "")
        if boot and held and held != boot:
            return True
        if boot and held:
            try:
                pid = int(lease.get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            if pid:
                state, start = _proc_stat(pid)
                if not _pid_alive(pid) or state == "Z":
                    return True
                recorded = str(lease.get("pid_start") or "")
                if recorded:
                    return start != recorded
    try:
        return float(lease.get("expires_at") or 0) < now
    except (TypeError, ValueError):
        return True


def _ttl(rec: dict) -> float:
    lease = rec.get("lease") or {}
    try:
        return float(lease.get("ttl_s") or (rec.get("options") or {}).get("lease_s") or DEFAULT_LEASE_S)
    except (TypeError, ValueError):
        return float(DEFAULT_LEASE_S)


def _stop_group(pgid: int, start: str, *, grace_s: float = 2.0) -> None:
    """SIGTERM a step's process group, SIGKILL it after ``grace_s``, and wait until
    it is gone. A group whose leader id now belongs to another process is left alone."""
    _state, current = _proc_stat(pgid)
    if current and start and current != start:
        return
    for sig, wait_s in ((signal.SIGTERM, grace_s), (signal.SIGKILL, 5.0)):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            return
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            if _SUBREAPER:
                reap_orphans()   # a dead orphan of the group is our zombie: kill(0) would still see it
            try:
                os.killpg(pgid, 0)
            except (ProcessLookupError, PermissionError):
                return
            time.sleep(0.05)


def _stop_orphaned_steps(lease: Optional[dict]) -> None:
    """Stop the step processes a dead runner on this machine left behind."""
    if not lease or not _same_machine(lease):
        return
    for group in lease.get("steps") or []:
        try:
            pgid = int(group.get("pgid") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if pgid > 1:
            _stop_group(pgid, str(group.get("start") or ""))


def _requeue(rec: dict) -> None:
    _stop_orphaned_steps(rec.get("lease"))
    rec["state"] = QUEUED
    rec["lease"] = None
    rec["requeues"] = int(rec.get("requeues") or 0) + 1
    _history(rec, "requeued", f"lease expired; requeued at {_cursor_id(rec)}")


def _check_owner(rec: dict, owner: str) -> None:
    lease = rec.get("lease") or {}
    if rec.get("state") != RUNNING or lease.get("owner") != owner:
        raise LeaseLost(f"{rec.get('id')}: lease is not held by this runner")


def reap_expired(now: Optional[float] = None) -> list[str]:
    """Requeue every ``running`` record whose lease has expired; return their ids."""
    now = time.time() if now is None else now
    root = runs_root()
    out: list[str] = []
    with _locked():
        for path in sorted(root.glob("d-*.json")):
            rec = _read_file(path)
            if rec is None or rec.get("state") != RUNNING:
                continue
            if lease_expired(rec.get("lease"), now):
                _requeue(rec)
                _write(rec)
                out.append(rec["id"])
    return out


def claim(job_id: str, owner: str, now: Optional[float] = None) -> Optional[dict]:
    """Take a ``queued`` record (requeueing it first when its lease expired, in the
    same locked write). Returns the record when this owner now holds it."""
    now = time.time() if now is None else now

    def fn(rec: dict) -> bool:
        changed = False
        if rec.get("state") == RUNNING and lease_expired(rec.get("lease"), now):
            _requeue(rec)
            changed = True
        if rec.get("state") != QUEUED:
            return changed
        if rec.get("cancel_requested"):
            rec["state"] = CANCELLED
            _history(rec, "cancelled", "cancelled before it ran")
            return True
        ttl = _ttl(rec)
        rec["state"] = RUNNING
        rec["attempts"] = int(rec.get("attempts") or 0) + 1
        rec["lease"] = {
            "owner": owner,
            "host": socket.gethostname(),
            "pid": os.getpid(),
            "pid_start": _proc_stat(os.getpid())[1],
            "boot_id": _boot_id(),
            "ttl_s": ttl,
            "acquired_at": now,
            "expires_at": now + ttl,
            "steps": [],   # step process groups: {pgid, start}
        }
        _history(rec, "claimed", f"attempt {rec['attempts']}")
        return True

    try:
        rec = _mutate(job_id, fn)
    except JobRunError:
        return None
    lease = rec.get("lease") or {}
    return rec if rec.get("state") == RUNNING and lease.get("owner") == owner else None


def renew(job_id: str, owner: str, now: Optional[float] = None) -> dict:
    """Push the lease out one TTL. Raises :class:`LeaseLost` when another runner
    holds it (or none does)."""

    def fn(rec: dict) -> bool:
        _check_owner(rec, owner)
        t = time.time() if now is None else now
        rec["lease"]["expires_at"] = t + _ttl(rec)
        return True

    return _mutate(job_id, fn)


def finish(job_id: str, state: str, error: str = "", *, owner: Optional[str] = None) -> dict:
    """Move the record to a final state. With ``owner``, only while that runner
    still holds the lease (else :class:`LeaseLost`)."""
    if state not in TERMINAL:
        raise JobRunError(f"not a final state: {state!r}")

    def fn(rec: dict) -> bool:
        if owner is not None:
            _check_owner(rec, owner)
        rec["state"] = state
        rec["lease"] = None
        rec["error"] = error
        rec["until"] = None
        rec["reason"] = None
        rec["ask"] = None
        _history(rec, state, error[:200])
        return True

    return _mutate(job_id, fn)


def cancel(job_id: str) -> dict:
    """Cancel a queued record now; ask a running one to stop at its next checkpoint."""

    def fn(rec: dict) -> bool:
        state = rec.get("state")
        if state in TERMINAL:
            return False
        if state == RUNNING:
            if rec.get("cancel_requested"):
                return False
            rec["cancel_requested"] = True
            _history(rec, "cancel requested", "stops at the next checkpoint")
            return True
        rec["state"] = CANCELLED
        rec["lease"] = None
        rec["until"] = None
        rec["reason"] = None
        rec["ask"] = None
        _history(rec, "cancelled", f"cancelled while {state}")
        return True

    return _mutate(job_id, fn)


def prune(now: Optional[float] = None, *, older_than_s: float = PRUNE_AFTER_S) -> list[str]:
    """Remove finished records (and their logs) not touched for ``older_than_s``."""
    now = time.time() if now is None else now
    root = runs_root()
    if not root.is_dir():
        return []
    removed: list[str] = []
    with _locked():
        for path in sorted(root.glob("d-*.json")):
            rec = _read_file(path)
            if rec is None or rec.get("state") not in TERMINAL:
                continue
            stamp = _epoch(rec.get("updated_at"))
            if stamp is None or now - stamp < older_than_s:
                continue
            for p in (path, path.with_suffix(".log")):
                with contextlib.suppress(OSError):
                    p.unlink()
            removed.append(rec["id"])
    return removed


# --------------------------------------------------------------------------- #
#  The runner
# --------------------------------------------------------------------------- #

class _Heartbeat(threading.Thread):
    """Renews the lease every fifth of its TTL while a step runs. A lost lease
    stops it; the next checkpoint raises :class:`LeaseLost` before writing."""

    def __init__(self, job_id: str, owner: str, ttl_s: float) -> None:
        super().__init__(name=f"xlii-lease-{job_id}", daemon=True)
        self.job_id = job_id
        self.owner = owner
        self.interval = max(0.05, float(ttl_s) / 5)
        self.lost = False
        self.renewals = 0
        self._halt = threading.Event()

    def run(self) -> None:
        while not self._halt.wait(self.interval):
            try:
                renew(self.job_id, self.owner)
            except LeaseLost:
                self.lost = True
                return
            except (OSError, JobRunError):
                continue  # a missed renewal is retried next beat; the TTL covers four more
            self.renewals += 1

    def stop(self) -> None:
        self._halt.set()
        if self.is_alive():
            self.join(timeout=5)


def _checkpointer(job_id: str, owner: str, stopper: Optional["_Stopper"] = None) -> Callable[[Any], None]:
    """The engine's ``on_checkpoint``: fence on the lease, honour a cancel, then
    store the run, renew the lease and refresh progress, all in one write.

    While ``stopper`` says the runner is stopping: a failure is not written (the
    stop presumably caused it; the step runs again), and a step that finished
    cleanly — within the grace, or after the kill when it handles SIGTERM and
    exits 0 — is written and then the run stops (:class:`RunnerStopped`)."""

    def save(run: Any) -> None:
        run.updated_at = _iso()
        stop_after = False

        def fn(rec: dict) -> bool:
            nonlocal stop_after
            _check_owner(rec, owner)
            # A cancel stops the run between steps; once the last step has
            # finished the run is done, not cancelled.
            if rec.get("cancel_requested") and run.status != "done" and run.cursor < len(run.steps):
                raise JobCancelled(job_id)
            if stopper is not None and stopper.stopping():
                # moved: the cursor — inside an each block, the item's body step — advanced
                moved = _cursor_id({"run": run.to_dict()}) != _cursor_id(rec)
                failed = run.status == "failed" or (moved and bool(run.last_error))
                # After the kill a step that still finished cleanly (a TERM trap
                # that completes and exits 0) keeps its result; any error does not.
                if failed or (stopper.killed and bool(run.last_error)):
                    raise RunnerStopped(job_id)
                finished = run.status == "done" or run.cursor >= len(run.steps)
                stop_after = moved and not finished
            before = _cursor_id(rec)
            rec["run"] = run.to_dict()
            rec["lease"]["expires_at"] = time.time() + _ttl(rec)
            rec["progress"] = _progress(rec["run"])
            rec["last"] = _last_line(run.carry)
            if _cursor_id(rec) != before:
                _history(rec, "checkpoint", run.status)
                retry = rec.get("retry")
                if retry and retry.get("step") != _cursor_id(rec):
                    rec["retry"] = None   # the waiting step got past: its window closes
                poll = rec.get("poll")
                if poll and poll.get("step") != _cursor_id(rec):
                    rec["poll"] = None    # the wait step answered: its window closes
            return True

        _mutate(job_id, fn)
        if stop_after:
            raise RunnerStopped(job_id)

    return save


_PRCTL: Any = None


def _prctl() -> Any:
    """libc ``prctl``, loaded in the parent so the forked child only calls it."""
    global _PRCTL
    if _PRCTL is None:
        import ctypes

        _PRCTL = ctypes.CDLL(None, use_errno=True).prctl
    return _PRCTL


class _StepGroups:
    """The engine's ``step_watch``: each shell step in its own process group,
    recorded in the lease while it runs, so the next runner can stop it."""

    PR_SET_PDEATHSIG = 1

    def __init__(self, job_id: str, owner: str) -> None:
        self.job_id = job_id
        self.owner = owner
        self._live: dict[int, str] = {}     # this runner's running step groups: pgid → start
        self._live_lock = threading.Lock()
        self.closed = False                 # stop_all ran: a group that starts now is stopped at once
        self.refuse: Optional[Callable[[], bool]] = None   # the runner is stopping: start nothing new

    def popen_kwargs(self) -> dict[str, Any]:
        # Called inside the engine's ``try: Popen(...)``: the OSError makes the
        # step (or split branch) fail without starting, and a failure while the
        # runner stops is never recorded — it runs on the next runner.
        if self.closed or (self.refuse is not None and self.refuse()):
            raise OSError("the runner is stopping; not started")
        # Every step knows which job it runs in and xlii's own interpreter —
        # never a bare python on PATH (porter's fetch-for proves its hand-off
        # against this job's record and the add's ledger line). Its env is
        # scrubbed of xlii's secrets (the management key, the daemon key and
        # TOTP secret, XMPP passwords: security audit 2026-11 S3 follow-up);
        # the vault key stays, handed on by name, because a step is xlii's own
        # command and opens the vault for its card (as the daemon's xlii ask).
        from xlii.child_env import scrub_child_env, vault_key_env

        kw: dict[str, Any] = {"process_group": 0,
                              "env": {**scrub_child_env(), **vault_key_env(),
                                      JOB_ID_VAR: self.job_id, PYTHON_VAR: sys.executable}}
        # PDEATHSIG follows the thread that forked: only the main thread lives as
        # long as the runner. Split branches fork from pool threads and rely on
        # the recorded group instead.
        if sys.platform.startswith("linux") and threading.current_thread() is threading.main_thread():
            try:
                prctl = _prctl()
            except (OSError, AttributeError):
                return kw
            parent = os.getpid()

            def _die_with_runner() -> None:
                prctl(self.PR_SET_PDEATHSIG, signal.SIGKILL)
                if os.getppid() != parent:   # the runner died before prctl took
                    os.kill(os.getpid(), signal.SIGKILL)

            kw["preexec_fn"] = _die_with_runner
        return kw

    def _edit(self, change: Callable[[list], list]) -> None:
        def fn(rec: dict) -> bool:
            _check_owner(rec, self.owner)
            rec["lease"]["steps"] = change(list(rec["lease"].get("steps") or []))
            return True

        try:
            _mutate(self.job_id, fn)
        except JobRunError:
            pass  # a lost lease surfaces at the next checkpoint

    def started(self, pid: int) -> None:
        start = _proc_stat(pid)[1]
        with _LEADERS_LOCK:
            _STEP_LEADERS.add(pid)
        with self._live_lock:
            self._live[pid] = start
            late = self.closed
        if late:   # it slipped past popen_kwargs while stop_all ran: stop it now, no wait
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)
        self._edit(lambda groups: groups + [{"pgid": pid, "start": start}])

    def finished(self, pid: int) -> None:
        """The step's own process has exited: nothing it started outlives it
        (J3 review). Its process group is stopped (SIGTERM, then SIGKILL) — a
        ``cmd &`` or ``nohup`` left in it dies here — and in a subreaper runner
        (``xlii job runner``) every descendant outside a still-running step's
        group is swept too, which catches one that left the group. So a step
        cannot leave a process behind to answer a later gate. A face or daemon
        runner cannot see a process that left the group (it is reparented to
        init)."""
        with self._live_lock:
            self._live.pop(pid, None)
            keep = set(self._live)
        with _LEADERS_LOCK:
            _STEP_LEADERS.discard(pid)
        if pid > 1:
            _stop_group(pid, "", grace_s=1.0)
        if _SUBREAPER:
            sweep_descendants(keep_pgids=keep)
        self._edit(lambda groups: [g for g in groups if g.get("pgid") != pid])

    def stop_all(self) -> None:
        """Stop every step group this runner still has running (SIGTERM, then
        SIGKILL), refuse any that would start after, and — in a subreaper runner
        (``xlii job runner``) — every descendant that left its group."""
        with self._live_lock:
            self.closed = True
            live = list(self._live.items())
        for pgid, start in live:
            if pgid > 1:
                _stop_group(pgid, start)
        if _SUBREAPER:
            sweep_descendants()


# ---- the runner as a subreaper (J2 review, M3) ----------------------------- #
# A step that double-forks into a new session leaves its process group, and its
# orphan would be reparented to init, out of reach. ``xlii job runner`` makes
# itself a child subreaper, so those orphans become its children; at a stop it
# sweeps every descendant. Only that process does this: a face or a daemon has
# other children of its own (players, instruments) that a sweep must not touch.

PR_SET_CHILD_SUBREAPER = 36
_SUBREAPER = False
_STEP_LEADERS: set[int] = set()     # step processes Popen still waits for: never reaped here
_LEADERS_LOCK = threading.Lock()


def become_subreaper() -> bool:
    """Make this process the child subreaper (Linux). True when it took."""
    global _SUBREAPER
    if not sys.platform.startswith("linux"):
        return False
    try:
        rc = _prctl()(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    except (OSError, AttributeError):
        return False
    _SUBREAPER = rc == 0
    return _SUBREAPER


def _descendants(root: int) -> list[tuple[int, int, str]]:
    """``(pid, pgid, state)`` of every process below ``root``, from ``/proc``."""
    kids: dict[int, list[tuple[int, int, str]]] = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    for name in names:
        if not name.isdigit():
            continue
        try:
            data = Path(f"/proc/{name}/stat").read_text()
        except OSError:
            continue
        fields = data.rsplit(")", 1)[-1].split()
        if len(fields) < 3:
            continue
        try:
            kids.setdefault(int(fields[1]), []).append((int(name), int(fields[2]), fields[0]))
        except ValueError:
            continue
    out: list[tuple[int, int, str]] = []
    todo = [root]
    while todo:
        for child in kids.get(todo.pop(), []):
            out.append(child)
            todo.append(child[0])
    return out


def reap_orphans() -> list[int]:
    """Reap zombie children that are not a running step's own process (Popen
    waits for those) — orphans a subreaper inherited. Returns the pids reaped."""
    me = os.getpid()
    with _LEADERS_LOCK:
        leaders = set(_STEP_LEADERS)
    out: list[int] = []
    for pid, _pgid, state in _descendants(me):
        if state != "Z" or pid in leaders:
            continue
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                out.append(pid)
        except ChildProcessError:
            continue   # not our child (a grandchild's zombie), or already reaped
    return out


def sweep_descendants(grace_s: float = 1.0, *, keep_pgids: Optional[set[int]] = None) -> None:
    """SIGTERM, then SIGKILL, every live descendant of this process (by its group
    when that is not ours), reaping the orphans as they die. Processes in
    ``keep_pgids`` (a step still running) and running step leaders are spared."""
    me = os.getpid()
    own = os.getpgid(0)
    keep = set(keep_pgids or ())

    def alive() -> list[tuple[int, int, str]]:
        with _LEADERS_LOCK:
            leaders = set(_STEP_LEADERS)
        return [d for d in _descendants(me)
                if d[2] != "Z" and d[1] not in keep and d[0] not in leaders]

    for sig, wait_s in ((signal.SIGTERM, grace_s), (signal.SIGKILL, 3.0)):
        procs = alive()
        if not procs:
            break
        for pid, pgid, _state in procs:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                if pgid > 1 and pgid != own:
                    os.killpg(pgid, sig)
                else:
                    os.kill(pid, sig)
        end = time.monotonic() + wait_s
        while time.monotonic() < end and alive():
            reap_orphans()
            time.sleep(0.05)
    reap_orphans()


class _Stopper(threading.Thread):
    """Watches the runner's ``stop`` while a job runs. Once it is set the current
    step has ``grace_s`` to finish (the checkpoint then stops the run); after
    that its process groups are stopped. ``killed`` is set before any signal is
    sent, so the checkpoint that follows the step's death never records it."""

    def __init__(self, stop: Callable[[], bool], grace_s: float, groups: _StepGroups) -> None:
        super().__init__(name="xlii-job-stopper", daemon=True)
        self.stop = stop
        self.grace_s = max(0.0, float(grace_s))
        self.groups = groups
        self.requested = False
        self.killed = False
        self._done = threading.Event()

    def _asked(self) -> bool:
        try:
            return bool(self.stop())
        except Exception:  # noqa: BLE001 — an unreadable flag never stops a job
            return False

    def stopping(self) -> bool:
        """Read at each checkpoint: the flag itself, not only this thread's last
        look at it, so a step that dies right after the stop is never recorded."""
        if not self.requested and self._asked():
            self.requested = True
        return self.requested

    def run(self) -> None:
        while not self._asked():
            if self._done.wait(0.1):
                return
        self.requested = True
        if self._done.wait(self.grace_s):
            return
        self.killed = True
        self.groups.stop_all()

    def finish(self) -> None:
        self._done.set()
        if self.is_alive():
            self.join(timeout=15)


DURABLE_KINDS = ("shell", "seat", "owner", "wait", "each")


def _unsupported_steps(pipeline: Any) -> list[str]:
    """Steps a durable job cannot run: agent steps and slash steps need a
    session — an each block's body too (``scenes/render``) — except one
    ``/play <card> <action> …`` line (grok-film G3: the durable /play door,
    :func:`xlii.job_steps.play_step_refusal`). A seat step is not an agent
    step — it runs on its own seat (J5)."""
    from xlii.job_steps import play_step_refusal
    from xlii.tasks.parse import card_choices, card_variants, walk_steps

    choices = card_choices(getattr(pipeline, "params", None) or [])
    out: list[str] = []
    for label, s in walk_steps(pipeline.steps, by_id=True):
        if s.is_split() or s.kind in DURABLE_KINDS:
            continue
        if s.kind == "slash" and str(s.body or "").lstrip().startswith("/play "):
            # a card param's line (the film's /play {{engine}} …): each card it may name
            variants, why = card_variants(s.body, choices)
            why = why or next((w for w in (play_step_refusal(v) for v in variants) if w), "")
            if not why:
                continue
            out.append(f"{label} ({why})")
            continue
        out.append(label)
    return out


def _stderr_is(path: Path) -> bool:
    try:
        a, b = os.fstat(sys.stderr.fileno()), os.stat(path)
    except (OSError, ValueError, AttributeError, io.UnsupportedOperation):
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _log(job_id: str, text: str) -> None:
    """A runner progress line on stderr, and in the job's own log
    (``<id>.log``) whichever runner ran it — ``spawn_runner``'s stderr already
    is that file, so it is written once."""
    line = f"[{_iso()}] {job_id} {text}"
    print(line, file=sys.stderr, flush=True)
    try:
        path = log_path(job_id)
        if not _stderr_is(path):
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except (OSError, JobRunError):
        pass


def _emitter(job_id: str) -> Callable[..., None]:
    def emit(event: str, **d: Any) -> None:
        if event == "step_begin":
            resolved = printable(" ".join(str(d.get("resolved", "")).split())[:200])
            _log(job_id, f"step {d.get('index')}/{d.get('total')} {d.get('kind')}: {resolved}")
        elif event == "step_end":
            tail = f" · {d['detail']}" if d.get("detail") else ""
            _log(job_id, f"step {d.get('index')} {'ok' if d.get('ok') else 'fail'}{tail}")
        elif event == "blocked":
            _log(job_id, f"step {d.get('index')} blocked: {d.get('reason')}")

    return emit


def _finish_fenced(job_id: str, state: str, error: str, owner: str) -> dict:
    try:
        rec = finish(job_id, state, error, owner=owner)
    except LeaseLost:
        _log(job_id, f"lease lost before it could finish {state}")
        return load(job_id) or {"id": job_id}
    _log(job_id, f"{state}{': ' + error if error else ''}")
    return rec


def _wait_or_fail(job_id: str, owner: str, retry: dict, now: Optional[float]) -> dict:
    """A step asked to be tried later: ``waiting`` until ``now + max(every,
    retry-after)`` but never past the step's first failure plus ``for``, or
    ``failed`` by name once that bound is reached. The lease is released either way."""
    from xlii.failure_class import parse_duration

    t = time.time() if now is None else now
    cls = str(retry.get("class") or "")
    line = str(retry.get("error") or "")
    every_s = parse_duration(retry.get("every"))
    for_s = parse_duration(retry.get("for"))

    def fn(rec: dict) -> bool:
        _check_owner(rec, owner)
        st = dict(rec.get("retry") or {})
        if st.get("step") != retry.get("step"):
            st = {"step": retry.get("step"), "first_failed_at": t, "attempts": 0}
        st["attempts"] = int(st.get("attempts") or 0) + 1
        st["class"] = cls
        st["last_error"] = line
        rec["retry"] = st
        rec["lease"] = None
        rec["progress"] = {**(rec.get("progress") or {}), "attempt": st["attempts"]}
        cap = float(st.get("first_failed_at") or t) + for_s
        if t >= cap:
            rec["state"] = FAILED
            rec["until"] = None
            rec["reason"] = None
            rec["error"] = f"waited {retry.get('for')} on {cls}; last error: {line}"
            _history(rec, FAILED, rec["error"][:200])
            return True
        try:
            after = float(retry.get("after") or 0.0)
        except (TypeError, ValueError):
            after = 0.0
        if not math.isfinite(after) or after < 0:
            after = 0.0
        until = min(t + max(every_s, after), cap)
        rec["state"] = WAITING
        rec["until"] = until
        rec["reason"] = cls
        rec["error"] = ""
        _history(rec, "waiting", f"retry {st['attempts']}: {cls} until {_iso(until)}; last error: {line}"[:200])
        return True

    try:
        rec = _mutate(job_id, fn)
    except LeaseLost:
        _log(job_id, "lease lost before it could wait")
        return load(job_id) or {"id": job_id}
    if rec.get("state") == WAITING:
        _log(job_id, waiting_note(rec))
    else:
        _log(job_id, f"failed: {rec.get('error')}")
    return rec


def command_sha(command: str) -> str:
    """What an approval is bound to: the sha256 of the exact command text."""
    import hashlib

    return hashlib.sha256(str(command or "").encode("utf-8", "surrogatepass")).hexdigest()


class _OwnerGate:
    """The engine's ``ctx["owner_gate"]`` in a durable run (J3): a gate that
    would prompt asks here. ``ask`` returns None when the owner already said yes
    to this step and this exact command, else the request to record — or one
    carrying ``refused`` when the command cannot be shown faithfully
    (:func:`xlii.job_asks.shown_command`), and the step fails by name.

    An approval counts only with its provenance: the record's history holds an
    ``asked`` entry for its request id with the same step and sha, and an
    ``approved`` entry for that request id. A hand-written ``{step, sha}`` is
    ignored (``ignored``). That raises the bar; it is not unforgeable — a
    process running as the owner can write the history too (see
    :mod:`xlii.job_asks`). Nothing is written here."""

    def __init__(self, approvals: Any, history: Any = None) -> None:
        hist = [h for h in (history or []) if isinstance(h, dict)]
        asked = {(h.get("request"), str(h.get("step") or ""), h.get("sha"), _iter_of(h))
                 for h in hist if h.get("event") == "asked"}
        said = {"yes": {h.get("request") for h in hist if h.get("event") == "approved"},
                "no": {h.get("request") for h in hist if h.get("event") == "denied"}}
        self.approvals: list[dict] = []
        self.ignored: list[dict] = []
        for a in approvals or []:
            if not isinstance(a, dict):
                continue
            key = (a.get("request"), str(a.get("step") or ""), a.get("sha"), _iter_of(a))
            verdict = _verdict_of(a)
            if a.get("request") and key in asked and a.get("request") in said.get(verdict, ()):
                self.approvals.append(a)
            else:
                self.ignored.append(a)

    def _answer(self, step: str, sha: str, iteration: int) -> Optional[str]:
        for a in reversed(self.approvals):
            if str(a.get("step") or "") == str(step) and a.get("sha") == sha and _iter_of(a) == iteration:
                return _verdict_of(a)
        return None

    def ask(self, step: str, kind: str, command: str, reason: str, *, split: str = "",
            iteration: int = 0) -> Optional[dict]:
        """A gate: None when the owner said yes to this step, this exact command
        and — inside a loop — this pass of the loop (J5: a money line in a loop
        is the owner's line every time); else the request to record."""
        from xlii.job_asks import shown_command

        sha = command_sha(command)
        if self._answer(step, sha, iteration) == "yes":
            return None
        shown, refused = shown_command(command)
        out = {"step": str(step), "kind": kind, "split": split,
               "command": shown, "sha": sha, "reason": reason}
        if iteration:
            out["iter"] = iteration
        if refused:
            out["refused"] = refused
        return out

    def plan(self, step: str, command: str, reason: str, preview: str, *,
             iteration: int = 0, again: int = 0, usd: Optional[float] = None,
             replay: str = "") -> tuple[Optional[str], Optional[dict]]:
        """A durable ``/play`` of a plan action (grok-film G3, a paid render):
        ``("yes" | "no", None)`` when the owner answered this exact line at this
        step on this pass, else ``(None, the request to record)`` — the line as
        it runs and the card's code-rendered ``preview`` (the price). The
        owner's no is an answer: the step takes its ``no`` edge, or the job
        ends by name.

        ``again`` (review H1): the approval is single-use. A paid step that
        was started and recorded no result (a runner died after it sent) is
        asked again — a new binding (``again`` mixed into the sha), with
        ``replay``, what the card can say about what may already have been
        sent. The line is shown whole: nothing in a paid line is redacted
        (L4); ``usd`` is the card's own price (L6)."""
        from xlii.job_asks import printable, shown_plan_line

        sha = command_sha(command if not again else f"{command}\x00again {int(again)}")
        verdict = self._answer(step, sha, iteration)
        if verdict is not None:
            return verdict, None
        shown, refused = shown_plan_line(command)
        out = {"step": str(step), "kind": "slash", "split": "", "command": shown, "sha": sha,
               "reason": reason, "plan": True,
               "preview": printable(" ".join(str(preview or "").split()))[:PREVIEW_CHARS]}
        if usd is not None:
            out["usd"] = usd
        if again:
            out["again"] = int(again)
            out["replay"] = printable_lines(str(replay or ""))[:PREVIEW_CHARS]
        if iteration:
            out["iter"] = iteration
        if refused:
            out["refused"] = refused
        return None, out

    def question(self, step: str, ask: str, show: str, *,
                 iteration: int = 0) -> tuple[Optional[str], Optional[dict]]:
        """An owner step (J5): ``("yes" | "no", None)`` when the owner answered
        this question about this shown text on this pass, else ``(None, the
        request to record)``. The shown text is part of what is answered: a new
        draft asks again."""
        from xlii.job_asks import printable, shown_text

        sha = command_sha(f"{ask}\x00{show}")
        verdict = self._answer(step, sha, iteration)
        if verdict is not None:
            return verdict, None
        out = {"step": str(step), "kind": QUESTION, "split": "",
               "command": printable(" ".join(str(ask or "").split())),
               "show": shown_text(show), "sha": sha, "reason": "an owner step asks yes or no"}
        if iteration:
            out["iter"] = iteration
        return None, out


def _iter_of(entry: dict) -> int:
    """The loop pass an ask or an answer is bound to (0 outside a loop)."""
    try:
        return int(entry.get("iter") or 0)
    except (TypeError, ValueError):
        return -1


def _verdict_of(entry: dict) -> str:
    return "no" if entry.get("verdict") == "no" else "yes"


def _wait_on_owner(job_id: str, owner: str, ask: dict, now: Optional[float]) -> dict:
    """The run stopped at a gate: ``waiting`` on the owner with the request
    recorded, the lease released. Nothing of the step ran."""
    t = time.time() if now is None else now
    stored = {k: v for k, v in ask.items() if k != "retry"}
    sibling = ask.get("retry")
    if isinstance(sibling, dict):
        # A sibling branch asked to be tried later too: keep its backoff, so an
        # approval that comes sooner waits it out (it runs again with the
        # approved branch).
        from xlii.failure_class import parse_duration

        try:
            every_s = parse_duration(sibling.get("every"))
        except ValueError:
            every_s = 0.0
        try:
            after = float(sibling.get("after") or 0.0)
        except (TypeError, ValueError):
            after = 0.0
        if not math.isfinite(after) or after < 0:
            after = 0.0
        stored["not_before"] = t + max(every_s, after)
        stored["retry_class"] = str(sibling.get("class") or "")

    def fn(rec: dict) -> bool:
        _check_owner(rec, owner)
        cap = (rec.get("options") or {}).get("owner_wait_s")
        request = f"r-{uuid.uuid4().hex[:8]}"
        rec["ask"] = {**stored, "request": request, "asked_at": t}
        rec["state"] = WAITING
        rec["reason"] = OWNER
        rec["until"] = (t + float(cap)) if cap else None
        rec["lease"] = None
        rec["error"] = ""
        extra = {"iter": stored["iter"]} if stored.get("iter") else {}
        if stored.get("plan"):
            _count_plan(rec, "asked", {**stored, "request": request})
        _history(rec, "asked", f"{request}: {stored.get('step')}",
                 request=request, step=stored.get("step"), sha=stored.get("sha"), **extra)
        _history(rec, "waiting", f"on the owner ({request}): {stored.get('reason')}: {stored.get('command')}"[:200])
        return True

    try:
        rec = _mutate(job_id, fn)
    except LeaseLost:
        _log(job_id, "lease lost before it could wait on the owner")
        return load(job_id) or {"id": job_id}
    _log(job_id, waiting_note(rec))
    return rec


def _wait_on_poll(job_id: str, owner: str, poll: dict, now: Optional[float]) -> dict:
    """A wait step's look did not say one of its words (J5): ``waiting`` until
    ``now + every`` but never past the step's first look plus ``for``, or
    ``failed`` by name once that bound is reached ("waited 6h for <poll>: last
    answer '…'"). The lease is released either way — nothing holds a thread or
    the pass lock between looks."""
    from xlii.failure_class import parse_duration

    t = time.time() if now is None else now
    every_s = parse_duration(poll.get("every"))
    for_s = parse_duration(poll.get("for"))
    shown = printable(" ".join(str(poll.get("poll") or "").split()))[:200]
    answer = printable(" ".join(str(poll.get("answer") or "").split()))
    answer = answer if len(answer) <= 120 else answer[:119] + "…"

    def fn(rec: dict) -> bool:
        _check_owner(rec, owner)
        st = dict(rec.get("poll") or {})
        if st.get("step") != poll.get("step"):
            st = {"step": poll.get("step"), "first_polled_at": t, "polls": 0}
        st["polls"] = int(st.get("polls") or 0) + 1
        st["line"] = shown
        st["last"] = answer
        rec["poll"] = st
        rec["lease"] = None
        cap = float(st.get("first_polled_at") or t) + for_s
        if t >= cap:
            rec["state"] = FAILED
            rec["until"] = None
            rec["reason"] = None
            rec["error"] = f"waited {poll.get('for')} for {shown}: last answer '{answer}'"
            _history(rec, FAILED, rec["error"][:200])
            return True
        until = min(t + every_s, cap)
        rec["state"] = WAITING
        rec["until"] = until
        rec["reason"] = POLL
        rec["error"] = ""
        _history(rec, "waiting", f"look {st['polls']}: {shown} said '{answer}'; again at {_iso(until)}"[:200])
        return True

    try:
        rec = _mutate(job_id, fn)
    except LeaseLost:
        _log(job_id, "lease lost before it could wait for the next look")
        return load(job_id) or {"id": job_id}
    if rec.get("state") == WAITING:
        _log(job_id, waiting_note(rec))
    else:
        _log(job_id, f"failed: {rec.get('error')}")
    return rec


def wake_due(now: Optional[float] = None) -> list[str]:
    """Queue every ``waiting`` record whose ``until`` has passed; return their ids."""
    t = time.time() if now is None else now
    root = runs_root()
    out: list[str] = []
    if not root.is_dir():
        return out
    with _locked():
        for path in sorted(root.glob("d-*.json")):
            rec = _read_file(path)
            if rec is None or rec.get("state") != WAITING:
                continue
            until = rec.get("until")
            if rec.get("reason") == OWNER:
                # Only the owner's answer wakes it; its own cap, when it has one,
                # fails it by name (J3).
                if until is None or float(until) > t:
                    continue
                ask = rec.get("ask") or {}
                cap = (rec.get("options") or {}).get("owner_wait_s")
                rec["state"] = FAILED
                rec["until"] = None
                rec["reason"] = None
                rec["ask"] = None
                rec["error"] = (f"waited {_span(cap)} on the owner; not approved: "
                                f"{ask.get('command', '')}")
                _history(rec, FAILED, rec["error"][:200])
                _write(rec)
                continue
            if until is not None and float(until) > t:
                continue
            rec["state"] = QUEUED
            rec["until"] = None
            rec["reason"] = None
            _history(rec, "queued", f"wait over; runs {_cursor_id(rec)} again")
            _write(rec)
            out.append(rec["id"])
    return out


def _yield_job(job_id: str, owner: str) -> dict:
    """The runner is stopping: back to ``queued`` at the cursor, the lease released,
    so the next runner takes it at once."""

    def fn(rec: dict) -> bool:
        _check_owner(rec, owner)
        rec["state"] = QUEUED
        rec["lease"] = None
        rec["requeues"] = int(rec.get("requeues") or 0) + 1
        _history(rec, "requeued", f"runner stopped; requeued at {_cursor_id(rec)}")
        return True

    try:
        rec = _mutate(job_id, fn)
    except JobRunError:
        _log(job_id, "lease lost before the runner could requeue it")
        return load(job_id) or {"id": job_id}
    _log(job_id, f"runner stopped; requeued at {_cursor_id(rec)}")
    return rec


def _run_claimed(
    rec: dict, owner: str, cfg: Any = None, now: Optional[float] = None,
    stop: Optional[Callable[[], bool]] = None, grace_s: float = DEFAULT_GRACE_S,
) -> dict:
    from xlii import tasks as T
    from xlii.jobs import headless_confirms

    job_id = rec["id"]
    run = T.TaskRun.from_dict(rec.get("run") or {})
    opts = rec.get("options") or {}
    if run.status == "done" or run.cursor >= len(run.steps):
        return _finish_fenced(job_id, DONE, "", owner)
    # A once-timer job posted right before DARK (or a reboot) may sit queued
    # until LIVE returns past its grace window; never start a once-timer late.
    if (
        opts.get("cron_kind") == "once_at"
        and opts.get("cron_due")
        and run.cursor == 0
        and not rec.get("poll")
        and not rec.get("retry")
    ):
        due_raw = str(opts.get("cron_due") or "").strip()
        due_norm = (due_raw[:-1] + "+00:00") if due_raw.endswith(("Z", "z")) else due_raw
        due_ep = _epoch(due_norm)
        if due_ep is not None:
            t_claim = time.time() if now is None else float(now)
            try:
                grace = float(opts.get("cron_grace_s", 300.0))
            except (TypeError, ValueError):
                grace = 300.0
            if (t_claim - due_ep) > grace:
                return _finish_fenced(
                    job_id,
                    FAILED,
                    f"missed while off/DARK: once-timer due {due_raw} past {int(grace)}s grace",
                    owner,
                )
    pipeline = run.pipeline()
    bad = _unsupported_steps(pipeline)
    if bad:
        return _finish_fenced(job_id, FAILED, f"{J0_STEP_KINDS_NOTE}: {', '.join(bad)}", owner)
    root = Path(str(rec.get("project_root") or ""))
    if not root.is_dir():
        return _finish_fenced(job_id, FAILED, f"project root is gone: {root}", owner)

    _log(job_id, f"running {rec.get('name')} from {_cursor_id(rec)} "
                 f"(attempt {rec.get('attempts')}, requeues {rec.get('requeues')})")
    groups = _StepGroups(job_id, owner)
    gate = _OwnerGate(rec.get("approvals"), rec.get("history"))
    for bad in gate.ignored:
        _log(job_id, f"ignored an approval with no ask and answer on record: "
                     f"step {printable(str(bad.get('step')))} request {printable(str(bad.get('request')))}")
    ctx: dict[str, Any] = {
        "console": None,
        "project": SimpleNamespace(project_root=root, xli_dir=None),
        "cfg": cfg,
        "step_watch": groups,
        "durable": True,   # a step's "try later" waits instead of failing (J1)
        "owner_gate": gate,   # a gate waits on the owner (J3)
    }
    stopper = _Stopper(stop, grace_s, groups) if stop is not None else None
    if stopper is not None:
        groups.refuse = stopper.stopping   # no new step or branch starts once stopping
    beat = _Heartbeat(job_id, owner, _ttl(rec))
    beat.start()
    if stopper is not None:
        stopper.start()
    try:
        with headless_confirms():
            outcome = T.run_pipeline(
                pipeline, ctx,
                carry0=run.carry if run.cursor else run.carry0,
                start_index=run.cursor,
                keep_going=bool(opts.get("keep_going")),
                yes=bool(opts.get("yes")),
                confirm_shell=bool(opts.get("confirm_shell", True)),
                carry_max_chars=opts.get("carry_max_chars", T.DEFAULT_CARRY_MAX_CHARS),
                emit=_emitter(job_id),
                run=run,
                xli_dir=None,   # durable runs stay out of prune_runs and /tasks resume
                on_checkpoint=_checkpointer(job_id, owner, stopper),
            )
    except RunnerStopped:
        groups.stop_all()   # nothing of this job keeps running once the runner goes
        return _yield_job(job_id, owner)
    except LeaseLost:
        _log(job_id, "lease lost; stopped without writing")
        return load(job_id) or {"id": job_id}
    except JobCancelled:
        return _finish_fenced(job_id, CANCELLED, "cancelled at a checkpoint", owner)
    except Exception as e:  # noqa: BLE001 — a crashed run is a failed job, not a crashed runner
        return _finish_fenced(job_id, FAILED, f"{type(e).__name__}: {e}", owner)
    finally:
        if stopper is not None:
            stopper.finish()
        beat.stop()
    if outcome.owner:
        if opts.get("block_on_ask"):
            ask = outcome.owner
            why = (
                str(ask.get("reason") or ask.get("step") or ask.get("command") or "owner confirm")
                if isinstance(ask, dict) else str(ask or "owner confirm")
            )
            why = printable(" ".join(why.split()))[:200]
            return _finish_fenced(job_id, FAILED, f"blocked: needs {why}", owner)
        return _wait_on_owner(job_id, owner, outcome.owner, now)
    if outcome.poll:
        return _wait_on_poll(job_id, owner, outcome.poll, now)
    if outcome.retry:
        return _wait_or_fail(job_id, owner, outcome.retry, now)
    if outcome.ok:
        note = ""
        if outcome.had_errors:
            # a step that may fail failed (keep_going, continue_on_error): say which
            failed = next((o for o in reversed(outcome.steps) if not o.ok), None)
            why = printable(" ".join(str(failed.detail or "").split()))[:200] if failed is not None else ""
            note = f"completed with errors: step {failed.index} {why}".rstrip() if failed is not None \
                else "completed with errors"
        return _finish_fenced(job_id, DONE, note, owner)
    return _finish_fenced(job_id, FAILED, run.last_error or "stopped", owner)


@dataclass
class DuePass:
    """What one pass did: the ids it requeued and woke, the records it ran."""

    reaped: list[str] = field(default_factory=list)
    woke: list[str] = field(default_factory=list)
    ran: list[dict] = field(default_factory=list)


def due_pass(
    cfg: Any = None,
    *,
    now: Optional[float] = None,
    only_id: Optional[str] = None,
    max_jobs: Optional[int] = None,
    stop: Optional[Callable[[], bool]] = None,
    grace_s: float = DEFAULT_GRACE_S,
    may_claim: Optional[Callable[[], bool]] = None,
) -> DuePass:
    """One runner pass: prune old finished records, requeue expired leases, queue
    waiting records whose time has come, then claim and run queued records one
    at a time. ``stop`` (J2) is read before each claim and while a job runs;
    ``may_claim`` before each claim only (a job already running finishes)."""
    t0 = time.time() if now is None else now
    prune(t0)
    reaped = reap_expired(t0)
    woke = wake_due(t0)
    owner = new_owner()
    if only_id:
        ids = [only_id]
    else:
        ids = [r["id"] for r in list_records() if r.get("state") == QUEUED]
    ran: list[dict] = []
    for job_id in ids:
        if max_jobs is not None and len(ran) >= max_jobs:
            break
        if stop is not None and stop():
            break
        if may_claim is not None and not may_claim():   # e.g. the house went DARK mid-pass
            break
        try:
            rec = claim(job_id, owner, time.time() if now is None else now)
            if rec is None:
                continue
            ran.append(_run_claimed(rec, owner, cfg, now, stop=stop, grace_s=grace_s))
        except Exception as e:  # noqa: BLE001 — one bad job never stops the pass
            _log(job_id, f"runner error: {type(e).__name__}: {e}")
            with contextlib.suppress(Exception):
                finish(job_id, FAILED, f"runner error: {type(e).__name__}: {e}", owner=owner)
    return DuePass(reaped=reaped, woke=woke, ran=ran)


def run_due(
    cfg: Any = None,
    *,
    now: Optional[float] = None,
    only_id: Optional[str] = None,
    max_jobs: Optional[int] = None,
    stop: Optional[Callable[[], bool]] = None,
    grace_s: float = DEFAULT_GRACE_S,
) -> list[dict]:
    """:func:`due_pass`, returning the records it ran."""
    return due_pass(cfg, now=now, only_id=only_id, max_jobs=max_jobs, stop=stop, grace_s=grace_s).ran


def spawn_runner(job_id: str) -> int:
    """Start ``xlii job run-due --id <id>`` detached (its own session), logging to
    ``<root>/<id>.log``. Returns the runner's pid."""
    log = log_path(job_id)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-m", "xlii", "job", "run-due", "--id", job_id],
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
            cwd=str(log.parent),
            start_new_session=True,  # detach from the terminal
        )
    # Reap it when it exits, so it never lingers as a zombie of this process.
    threading.Thread(target=proc.wait, name=f"xlii-reap-{job_id}", daemon=True).start()
    return proc.pid


# --------------------------------------------------------------------------- #
#  The owner (J3)
# --------------------------------------------------------------------------- #

_ANSWER_GUARD: Optional[Callable[[], str]] = None
_ANSWER_LISTENER: Optional[Callable[..., None]] = None


def set_answer_guard(fn: Optional[Callable[[], str]]) -> Optional[Callable[[], str]]:
    """A process-wide extra refusal (the face: "a remote sitting cannot
    answer"). Returns the previous guard."""
    global _ANSWER_GUARD
    prev, _ANSWER_GUARD = _ANSWER_GUARD, fn
    return prev


def set_answer_listener(fn: Optional[Callable[..., None]]) -> Optional[Callable[..., None]]:
    """Hears every answer the ``/jobs`` handler makes, refused or not:
    ``fn(job_id=…, request=…, verdict=…, ok=…, text=…)`` (the face settles its
    row on it). Returns the previous listener."""
    global _ANSWER_LISTENER
    prev, _ANSWER_LISTENER = _ANSWER_LISTENER, fn
    return prev


def notify_answer(**event: Any) -> None:
    cb = _ANSWER_LISTENER
    if cb is None:
        return
    try:
        cb(**event)
    except Exception:  # noqa: BLE001 — a listener never changes the answer
        pass


def owner_refusal() -> str:
    """Why the caller is not the owner ("" when it may be). Identity here is the
    process environment and thread, nothing stronger (:mod:`xlii.job_asks`):
    refused inside a durable step (``XLII_JOB_ID``), an agent's bash or harness
    (``XLII_AGENT``), a seat's instrument (``XLII_SEAT`` other than ``owner``,
    which counts only when no other marker is set), a task step, a background
    job thread, and wherever the process's answer guard says so."""
    if os.environ.get(JOB_ID_VAR):
        return f"a durable job's step cannot answer for the owner ({JOB_ID_VAR} is set)"
    if os.environ.get(AGENT_VAR):
        return f"an agent's shell cannot answer for the owner ({AGENT_VAR} is set)"
    seat = (os.environ.get("XLII_SEAT") or "").strip()
    if seat and seat != "owner":
        return f"a seat ({seat}) cannot answer for the owner"
    try:
        from xlii.tasks.engine import _PIPELINE_DEPTH

        if getattr(_PIPELINE_DEPTH, "n", 0):
            return "a task step cannot answer for the owner"
    except Exception:  # noqa: BLE001
        pass
    try:
        from xlii.jobs import _BG

        if getattr(_BG, "active", False):
            return "a background job cannot answer for the owner"
    except Exception:  # noqa: BLE001
        pass
    guard = _ANSWER_GUARD
    if guard is not None:
        try:
            why = guard()
        except Exception:  # noqa: BLE001 — a broken guard refuses
            why = "the answer guard failed"
        if why:
            return why
    return ""


def waiting_on_owner(rec: dict) -> bool:
    return rec.get("state") == WAITING and rec.get("reason") == OWNER and isinstance(rec.get("ask"), dict)


def owner_asks() -> list[dict]:
    """Every record waiting on the owner, oldest first."""
    return [rec for rec in list_records() if waiting_on_owner(rec)]


def _answerable(rec: dict, request: Optional[str]) -> dict:
    if not waiting_on_owner(rec):
        state = rec.get("state")
        why = f"waiting on {rec.get('reason')}" if state == WAITING else str(state)
        raise JobRunError(f"{rec.get('id')} is not waiting on the owner (it is {why})")
    ask = rec["ask"]
    if request and request != ask.get("request"):
        raise JobRunError(f"{rec.get('id')}: request {request} is not the open one "
                          f"({ask.get('request')}); it asks: {ask.get('command')}")
    others = [str(b) for b in (ask.get("also_waiting") or [])]
    if not request and others:
        raise JobRunError(f"{rec.get('id')}: more than one branch waits on you "
                          f"({', '.join([str(ask.get('step'))] + others)}); name the one you mean: "
                          f"--request {ask.get('request')} answers branch {ask.get('step')}: "
                          f"{ask.get('command')}")
    return ask


def approve(job_id: str, request: Optional[str] = None, *,
            now: Optional[float] = None) -> dict:
    """The owner's yes: bound to the ask's step and the sha256 of its exact
    command, recorded on the job (with an ``approved`` history entry, the
    provenance :class:`_OwnerGate` checks), which goes back to ``queued`` at
    the same step — or ``waiting`` until a sibling branch's retry backoff is
    over. The time it waited is given back to the step's retry window. Without
    ``request`` it refuses when the split holds more than one branch. The
    record's ``approved`` holds what was approved."""
    refusal = owner_refusal()
    if refusal:
        raise JobRunError(refusal)
    t = time.time() if now is None else now

    def fn(rec: dict) -> bool:
        ask = _answerable(rec, request)
        _record_answer(rec, ask, "yes", t)
        if ask.get("plan"):
            _count_plan(rec, "approved", ask)
        retry = rec.get("retry")
        if isinstance(retry, dict) and retry.get("first_failed_at") is not None:
            try:
                waited = max(0.0, t - float(ask.get("asked_at") or t))
                retry["first_failed_at"] = float(retry["first_failed_at"]) + waited
            except (TypeError, ValueError):
                pass
        rec["approved"] = {"request": ask.get("request"), "step": ask.get("step"),
                           "command": ask.get("command")}
        not_before = ask.get("not_before")
        if isinstance(not_before, (int, float)) and not_before > t:
            rec["state"] = WAITING
            rec["until"] = float(not_before)
            rec["reason"] = str(ask.get("retry_class") or "transient")
        else:
            rec["state"] = QUEUED
            rec["until"] = None
            rec["reason"] = None
        rec["ask"] = None
        _history(rec, "approved", f"{ask.get('request')}: {ask.get('command')}"[:200],
                 request=ask.get("request"))
        return True

    return _mutate(job_id, fn)


def _record_answer(rec: dict, ask: dict, verdict: str, t: float) -> None:
    """The owner's answer on the record, bound to the ask's step, sha and loop
    pass: what :class:`_OwnerGate` honours (with the history's provenance)."""
    approvals = [a for a in (rec.get("approvals") or []) if isinstance(a, dict)]
    entry = {"request": ask.get("request"), "step": ask.get("step"),
             "kind": ask.get("kind"), "sha": ask.get("sha"),
             "command": ask.get("command"), "approved_at": _iso(t)}
    if ask.get("iter"):
        entry["iter"] = ask.get("iter")
    if verdict == "no":
        entry["verdict"] = "no"
    approvals.append(entry)
    rec["approvals"] = approvals[-HISTORY_CAP:]


_PLAN_SEEN_CAP = 400


def _count_plan(rec: dict, what: str, ask: dict) -> None:
    """The job's plan lines (grok-film G3: each paid render is the owner's
    line): how many were asked, approved and declined — each once per request
    id (review L6) — and the approved ones' dollars from the card's own price
    (``ask.usd``, the script's ``price_usd``; never parsed out of words).
    Counts and sums only, never the lines."""
    plans = rec.get("plans") if isinstance(rec.get("plans"), dict) else {}
    request = str(ask.get("request") or "")
    seen = [str(x) for x in (plans.get("seen") or []) if isinstance(x, str)]
    mark = f"{what}:{request}"
    if request and mark in seen:
        return
    plans[what] = int(plans.get(what) or 0) + 1
    usd = ask.get("usd")
    if what == "approved" and isinstance(usd, (int, float)) and not isinstance(usd, bool):
        plans["usd"] = round(float(plans.get("usd") or 0.0) + float(usd), 4)
    if request:
        plans["seen"] = (seen + [mark])[-_PLAN_SEEN_CAP:]
    rec["plans"] = plans


def plan_counts(rec: dict) -> dict:
    """``{asked, approved, declined, usd}`` — the record's plan counts without
    the request ids they were counted by."""
    plans = rec.get("plans") if isinstance(rec.get("plans"), dict) else {}
    return {k: v for k, v in plans.items() if k != "seen"}


def plans_note(rec: dict) -> str:
    """``4 asked · 3 approved (≈ $3.60) · 1 declined`` — the job's plan lines
    (paid renders), or "" when it asked none."""
    plans = rec.get("plans") if isinstance(rec.get("plans"), dict) else {}
    if not plans.get("asked"):
        return ""
    usd = f" (≈ ${float(plans['usd']):.2f})" if plans.get("usd") else ""
    out = f"{int(plans.get('asked') or 0)} asked · {int(plans.get('approved') or 0)} approved{usd}"
    if plans.get("declined"):
        out += f" · {int(plans['declined'])} declined"
    return out


def is_question(rec: dict) -> bool:
    """Whether the open ask is an owner step's yes-or-no question (J5)."""
    return (rec.get("ask") or {}).get("kind") == QUESTION


def deny(job_id: str, request: Optional[str] = None, *, reason: str = "",
         now: Optional[float] = None) -> dict:
    """The owner's no. To a gate it fails the job by name ("the owner denied:
    <command>"). To an owner step's question (J5) it is an answer, not a
    failure: recorded like a yes (bound to the step, the shown text and the
    loop pass), and the job is queued at that step, which takes its ``no``
    edge — or, with none, ends the job "the owner said no: <ask>"."""
    refusal = owner_refusal()
    if refusal:
        raise JobRunError(refusal)
    t = time.time() if now is None else now

    def fn(rec: dict) -> bool:
        ask = _answerable(rec, request)
        note = printable(" ".join(str(reason or "").split()))
        if ask.get("kind") == QUESTION or ask.get("plan"):
            # an owner step's no, or the owner's no to a plan line (G3): an
            # answer — the step takes its no edge, or ends the job by name
            if ask.get("plan"):
                _count_plan(rec, "declined", ask)
            _record_answer(rec, ask, "no", t)
            rec["answered"] = {"request": ask.get("request"), "step": ask.get("step"),
                               "command": ask.get("command"), "verdict": "no", "reason": note}
            rec["state"] = QUEUED
            rec["until"] = None
            rec["reason"] = None
            rec["ask"] = None
            rec["lease"] = None
            _history(rec, "denied", f"{ask.get('request')}: no — {ask.get('command')}"
                     + (f" — {note}" if note else ""), request=ask.get("request"))
            return True
        rec["state"] = FAILED
        rec["until"] = None
        rec["reason"] = None
        rec["ask"] = None
        rec["lease"] = None
        rec["error"] = f"the owner denied: {ask.get('command')}" + (f" — {note}" if note else "")
        _history(rec, "denied", rec["error"][:200])
        return True

    return _mutate(job_id, fn)


def spend(rec: dict) -> dict:
    """What the job spent through a brain, from the ledger lines tagged with its
    id (a step that runs ``xlii ask`` inherits ``XLII_JOB_ID``; its turn's lines
    carry ``job``). ``{"lines", "turns", "in", "out", "usd", "unpriced"}``."""
    out = {"lines": 0, "turns": 0, "in": 0, "out": 0, "usd": 0.0, "unpriced": 0}
    job_id = str(rec.get("id") or "")
    if not job_id:
        return out
    try:
        from xlii.brain_ledger import read_lines

        since = (_epoch(rec.get("created_at")) or 0.0) - 1.0
        rows = read_lines(max(0.0, since), nodes=False)
    except Exception:  # noqa: BLE001 — an unreadable ledger is no spend shown, never a crash
        return out
    for row in rows:
        if row.get("job") != job_id:
            continue
        out["lines"] += 1
        if row.get("role") == "orch":
            out["turns"] += 1
        out["in"] += int(row.get("in") or 0)
        out["out"] += int(row.get("out") or 0)
        if row.get("usd") is None:
            out["unpriced"] += 1
        else:
            out["usd"] += float(row["usd"])
    return out


def spend_note(rec: dict) -> str:
    s = spend(rec)
    if not s["lines"]:
        return "none recorded"
    priced = f"${s['usd']:.4f}"
    tail = f" ({s['unpriced']} unpriced)" if s["unpriced"] else ""
    return f"{priced} · {s['turns']} turns · {s['in']} in / {s['out']} out{tail}"


def approve_line(rec: dict) -> str:
    ask = rec.get("ask") or {}
    return f"/jobs approve {rec.get('id')} --request {ask.get('request')}"


def deny_line(rec: dict) -> str:
    ask = rec.get("ask") or {}
    return f"/jobs deny {rec.get('id')} --request {ask.get('request')}"


SHOW_LINES = 20       # what a listing shows of an owner step's text (J5 review M3)
SHOW_CHARS = 2000


def show_excerpt(rec: dict, *, lines: int = SHOW_LINES, chars: int = SHOW_CHARS) -> list[str]:
    """An owner step's shown text as a listing prints it — escaped (it was at
    the source), at most ``lines`` lines and ``chars`` characters, then
    ``N more lines — jobs://<id>``: the owner never answers blind, and the
    whole text is one address away. [] for anything but a question."""
    ask = rec.get("ask") or {}
    if ask.get("kind") != QUESTION:
        return []
    text = printable_lines(str(ask.get("show") or ""))
    if not text.strip():
        return ["(it shows nothing)"]
    all_lines = text.split("\n")
    out: list[str] = []
    used, cut = 0, False
    for line in all_lines[:lines]:
        if used + len(line) > chars:
            out.append(line[: max(0, chars - used)] + "…")
            cut = True
            break
        out.append(line)
        used += len(line) + 1
    more = len(all_lines) - len(out)
    if more > 0:
        out.append(f"{more} more line{'s' if more != 1 else ''} — jobs://{rec.get('id')}")
    elif cut:
        out.append(f"cut at {chars} characters — jobs://{rec.get('id')}")
    return out


def printable_lines(text: str) -> str:
    from xlii.job_asks import shown_text

    return shown_text(text)


def ask_extra(rec: dict) -> dict:
    """A ``jobs://`` "waiting on you" node's extra: the ask verbatim and the
    lines that answer it."""
    return {"type": "job", "status": "waiting on you", "job_kind": rec.get("kind"),
            "durable": True, "ask": dict(rec.get("ask") or {}),
            "approve": approve_line(rec), "deny": deny_line(rec)}


def ask_line(rec: dict) -> str:
    """``waiting on you: <job> wants to run: <command>`` — the one-line row; an
    owner step's: ``waiting on you: <job> asks: <question> (yes / no)``."""
    ask = rec.get("ask") or {}
    if ask.get("kind") == QUESTION:
        return (f"waiting on you: {rec.get('id')} {rec.get('name')} asks: {ask.get('command')}"
                f"  (step {ask.get('step')}; yes or no)")
    where = f"branch {ask.get('step')} of {ask.get('split')}" if ask.get("split") else f"step {ask.get('step')}"
    preview = f" — {ask.get('preview')}" if ask.get("preview") else ""
    if ask.get("again"):
        preview += " — it may already have been sent (the runner stopped mid-step): look before you approve"
    return (f"waiting on you: {rec.get('id')} {rec.get('name')} wants to run: {ask.get('command')}{preview}"
            f"  ({where}; {ask.get('reason')})")


# --------------------------------------------------------------------------- #
#  Reads
# --------------------------------------------------------------------------- #

def _span(seconds: Any) -> str:
    try:
        s = float(seconds)
    except (TypeError, ValueError):
        return "?"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= size and s % size == 0:
            return f"{int(s // size)}{unit}"
    return f"{int(s)}s"


def waiting_note(rec: dict) -> str:
    """``waiting until <time> because <class> (retry n)`` for a waiting record, else "".
    ``retry n`` counts this step's waits; the record's ``attempts`` counts claims.
    On the owner: ``waiting until the owner answers because <gate reason>:
    <command>`` (with the cap's end when the job has one)."""
    if rec.get("state") != WAITING:
        return ""
    until = rec.get("until")
    if rec.get("reason") == OWNER:
        ask = rec.get("ask") or {}
        cap = f" (no later than {_iso(float(until))})" if until is not None else ""
        return (f"waiting until the owner answers{cap} because {ask.get('reason')}: "
                f"{ask.get('command')}")
    when = _iso(float(until)) if until is not None else "now"
    if rec.get("reason") == POLL:
        poll = rec.get("poll") or {}
        return (f"waiting until {when} because poll: {poll.get('line')} "
                f"(look {poll.get('polls', 0)}; last answer '{poll.get('last', '')}')")
    retries = (rec.get("retry") or {}).get("attempts", 0)
    return f"waiting until {when} because {rec.get('reason')} (retry {retries})"


def board_state(rec: dict) -> str:
    """The state as the owner reads it on the board: queued · running ·
    waiting on you (the owner's yes or no) · waiting (a retry or a poll) ·
    done · failed · cancelled."""
    state = str(rec.get("state") or "")
    return "waiting on you" if waiting_on_owner(rec) else state


def error_line(rec: dict) -> str:
    """A failed job's error as one printable line ("" when it has none): the
    last non-blank line, where a step's refusal or exit lands."""
    return printable(_last_line(str(rec.get("error") or "")))


_NAMED_FILE = re.compile(r"(?:^|\s)((?:\.?[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]{1,5})(?=$|[\s,;)])")


def named_files(rec: dict, text: Optional[str] = None) -> list[Path]:
    """The files *text* (a finished job's last line by default) names that
    exist inside the job's project (productions P3: the film's receipt names
    the film; P2: a take's question names its clip) — a path outside the
    project, a symlink or a missing file is never one."""
    root_raw = str(rec.get("project_root") or "").strip()
    if not root_raw:
        return []
    try:
        root = Path(root_raw).resolve()
    except OSError:
        return []
    out: list[Path] = []
    for m in _NAMED_FILE.finditer(str(rec.get("last") or "") if text is None else str(text)):
        p = root / m.group(1)
        try:
            if p.is_symlink() or not p.is_file():
                continue
            real = p.resolve()
        except OSError:
            continue
        if real.is_relative_to(root) and real not in out:
            out.append(real)
    return out


def done_note(rec: dict) -> str:
    """One tape note for a durable job that finished: its name and state, the
    last line (or the error), the owner's paid lines, and where the record is."""
    state = str(rec.get("state") or "")
    head = f"── {printable(str(rec.get('name') or ''))} · {state} ──"
    body = error_line(rec) if state == FAILED else printable(str(rec.get("last") or ""))
    foot = f"jobs://{rec.get('id')}"
    if plans_note(rec):
        foot += f" · paid lines {plans_note(rec)}"
    return f"{head}\n\n{body or '(no output)'}\n\n{foot}"


def board_extra(rec: dict) -> dict:
    """A durable job's ``jobs://`` node extra: its board state, and a failed
    job's error line. The root lists them newest first in every state — a job
    that failed in its first second too (2026-10-18: the owner was told
    "jobs://d-…" and looked for it in the jobs pane)."""
    extra = {"type": "job", "status": board_state(rec), "job_kind": rec.get("kind"), "durable": True}
    if rec.get("state") == FAILED:
        extra["error"] = error_line(rec)
    return extra


def row(rec: dict) -> str:
    """One listing line: glyph, id, name, state, progress — a failed job's
    error line, a job waiting on you its ask."""
    state = str(rec.get("state") or "")
    prog = rec.get("progress") or {}
    step = f"  ·  step {prog.get('step')}" if prog.get("step") and state not in TERMINAL else ""
    count = f" {prog.get('done', 0)}/{prog.get('total', 0)}"
    for lvl in (prog.get("items") or []) if state not in TERMINAL else []:
        if isinstance(lvl, dict):
            count += f"  ·  {lvl.get('block')} item {lvl.get('item')} of {lvl.get('total')}"
    wait = f"  ·  {waiting_note(rec)}" if state == WAITING else ""
    if waiting_on_owner(rec):
        ask = rec.get("ask") or {}
        verb = "asks you" if ask.get("kind") == QUESTION else "waiting on you"
        wait = f"  ·  {verb}: {ask.get('command')}"
        if ask.get("preview"):
            wait += f" — {ask.get('preview')}"
    plans = plans_note(rec)
    if plans:
        count += f"  ·  paid lines {plans}"
    if state == FAILED and error_line(rec):
        wait = f"  ·  {error_line(rec)}"
    return (f"{GLYPH.get(state, '?')} {rec.get('id')}  {rec.get('name')}  ·  {board_state(rec)}"
            f"{step}{count}{wait}")


def _longest_backticks(text: str) -> int:
    runs = re.findall(r"`+", text or "")
    return max((len(r) for r in runs), default=0)


def _clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


def render_record(rec: dict) -> str:
    """The record as readable markdown (``jobs://d-…``, ``xlii job show d-…``)."""
    state = str(rec.get("state") or "")
    prog = rec.get("progress") or {}
    lines = [
        f"# job {rec.get('id')} — {rec.get('name')}",
        "",
        f"- kind: {rec.get('kind')} (durable)",
        f"- state: {GLYPH.get(state, '?')} {state}",
        f"- project: {rec.get('project_root')}",
        f"- progress: {prog.get('done', 0)}/{prog.get('total', 0)}"
        + (f" · at step {prog.get('step')}" if prog.get("step") and state not in TERMINAL else ""),
        f"- attempts: {rec.get('attempts', 0)} · requeues: {rec.get('requeues', 0)}",
        f"- posted: {rec.get('created_at')} by {rec.get('posted_by')} · updated {rec.get('updated_at')}",
    ]
    for lvl in (prog.get("items") or []) if state not in TERMINAL else []:
        if isinstance(lvl, dict):   # J5b: inside an each block
            lines.append(f"- each {printable(str(lvl.get('block')))}: item {lvl.get('item')} of "
                         f"{lvl.get('total')} ({lvl.get('done')} done) · body step "
                         f"{lvl.get('body_done', 0) + 1} of {lvl.get('body_total')}")
    lease = rec.get("lease")
    if lease:
        left = float(lease.get("expires_at") or 0) - time.time()
        lines.append(f"- lease: {lease.get('host')} pid {lease.get('pid')} · "
                     + (f"expires in {_clock(left)}" if left > 0 else "expired"))
    if state == WAITING:
        lines.append(f"- {waiting_note(rec)}")
    lines.append(f"- spend: {spend_note(rec)}")
    if plans_note(rec):
        lines.append(f"- paid lines (the owner's): {plans_note(rec)}")
    retry = rec.get("retry") or {}
    if retry.get("last_error"):
        lines.append(f"- last retry error: {printable(retry['last_error'])}")
    if rec.get("cancel_requested") and state not in TERMINAL:
        lines.append("- cancel requested: stops at the next checkpoint")
    if rec.get("last"):
        lines.append(f"- last: {printable(rec['last'])}")
    loops = (rec.get("run") or {}).get("loops") or {}
    if isinstance(loops, dict) and loops:
        lines.append("- loops: " + ", ".join(f"{printable(str(k)).replace('>', ' on ')} ×{v}"
                                             for k, v in sorted(loops.items())))
    outputs = (rec.get("run") or {}).get("outputs") or {}
    if isinstance(outputs, dict) and outputs:
        lines += ["", "## step outputs", ""]
        for sid, text in outputs.items():
            one = printable(" ".join(str(text or "").split()))
            lines.append(f"- {printable(str(sid))}: {one if len(one) <= 300 else one[:299] + '…'}")
    if rec.get("error"):
        lines += ["", "## error", "", printable(str(rec["error"]))]
    if waiting_on_owner(rec) and rec["ask"].get("kind") == QUESTION:
        ask = rec["ask"]
        show = str(ask.get("show") or "")
        fence = "`" * max(3, _longest_backticks(show) + 1)
        lines += ["", "## waiting on you", "", f"step {ask.get('step')} asks you:", "",
                  str(ask.get("command") or ""), ""]
        if show:
            lines += [f"{fence}text", show, fence, ""]
        lines += [f"- request: {ask.get('request')} · asked {_iso(float(ask.get('asked_at') or 0))}",
                  f"- yes: `{approve_line(rec)}` (or `xlii job approve {rec.get('id')}`)",
                  f"- no: `{deny_line(rec)}` (or `xlii job deny {rec.get('id')}`)"]
    elif waiting_on_owner(rec):
        ask = rec["ask"]
        where = f"branch {ask.get('step')} of split {ask.get('split')}" if ask.get("split") \
            else f"step {ask.get('step')} ({ask.get('kind')})"
        lines += ["", "## waiting on you", "",
                  f"{where} wants to run:", "", "```", str(ask.get("command") or ""), "```", ""]
        if ask.get("preview"):
            lines += [f"- what it spends: {ask.get('preview')}"]
        if ask.get("again"):
            lines += ["- it may already have been sent: the runner stopped after this step started and "
                      "before it recorded a result. Look first; approve to send it again."]
            if ask.get("replay"):
                lines += ["", "```", str(ask.get("replay")), "```", ""]
        lines += [f"- why it asks: {ask.get('reason')}",
                  f"- request: {ask.get('request')} · asked {_iso(float(ask.get('asked_at') or 0))}",
                  f"- approve: `{approve_line(rec)}` (or `xlii job approve {rec.get('id')}`)",
                  f"- deny: `{deny_line(rec)} [reason]`"]
    approvals = rec.get("approvals") or []
    if approvals:
        lines += ["", "## approved by the owner", ""]
        for a in approvals[-5:]:
            lines.append(f"- {a.get('approved_at')} {a.get('request')} step {a.get('step')}: {a.get('command')}")
    hist = rec.get("history") or []
    if hist:
        lines += ["", "## history", ""]
        for h in hist[-15:]:
            note = f" — {h['note']}" if h.get("note") else ""
            lines.append(printable(f"- {h.get('at')} {h.get('event')} [{h.get('cursor_id')}]{note}"))
    try:
        log = log_path(str(rec.get("id")))
        if log.is_file():
            lines += ["", f"log: {log}"]
    except JobRunError:
        pass
    return "\n".join(lines).rstrip() + "\n"
