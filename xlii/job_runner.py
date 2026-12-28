"""The durable-jobs runner (J2): one pass at a time per config dir.

Three runners call :func:`run_pass`: ``xlii job runner`` (a headless foreground
loop, what the user service starts), the XMPP daemon's tick and the face's idle
pass (both on a worker thread, off their loops). A pass takes a non-blocking
flock on ``<config>/jobs/runs/.pass.lock``; a runner that finds it held skips
its turn rather than waiting, so exactly one pass runs at a time on a config
dir. ``xlii job run-due`` takes the same lock; ``run-due --id`` (the runner
``/tasks --durable`` spawns for the job it just posted) does not — the lease
alone fences one job.

A pass is :func:`xlii.job_runs.due_pass` and nothing else: no watch-engine tick,
no XMPP. The background runners skip a pass while the house is DARK, as the
watch tick does. After a pass that held the lock the runner writes
``<config>/jobs/runs/.runner.json`` (when, which runner, what it did), which
``xlii job runner status`` reads. (proposals/durable-jobs.md J2)

The same pass also returns stale **house** tickets on the configured job board
(``jobs.board``) from ``claimed/`` to ``open/`` (J3, decision 9): a claimant
gone from this host is stale at once, so a crashed house job is back in
``open/`` at the next pass — a minute, inside one lease; a claimant that is
alive is never touched (:mod:`xlii.job_board`).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from xlii import job_runs
from xlii.atomicio import write_text_atomic

EVERY_S = 60.0              # a pass a minute, like the watch tick
PASS_LOCK = ".pass.lock"
STATE_FILE = ".runner.json"

SKIP_BUSY = "busy"          # another runner holds the pass lock
SKIP_DARK = "dark"          # the house meter is DARK
SKIP_EMPTY = "no jobs"      # no durable job was ever posted here
SKIP_STALE = "stale code"   # xlii's code changed on disk after this process started

_IMPORTED_AT = time.time()
_STALE: list[str] = []      # the first changed file, once found (a process never un-stales)


@dataclass
class PassReport:
    runner: str
    skipped: str = ""
    reaped: list[str] = field(default_factory=list)
    woke: list[str] = field(default_factory=list)
    ran: list[dict] = field(default_factory=list)
    reopened: list[str] = field(default_factory=list)   # stale house tickets back in open/ (J3)

    def did_something(self) -> bool:
        return bool(self.reaped or self.woke or self.ran or self.reopened)

    def line(self) -> str:
        """One log line: what the pass did."""
        parts = [f"{rec.get('id')} {rec.get('state')}" for rec in self.ran]
        if self.woke:
            parts.append(f"woke {', '.join(self.woke)}")
        if self.reaped:
            parts.append(f"requeued {', '.join(self.reaped)}")
        if self.reopened:
            parts.append(f"reopened house tickets {', '.join(self.reopened)}")
        return f"{self.runner} pass: " + ("; ".join(parts) if parts else "nothing due")


def state_path() -> Path:
    return job_runs.runs_root() / STATE_FILE


@contextlib.contextmanager
def pass_lock() -> Iterator[bool]:
    """Non-blocking: True while this process holds the pass lock, False when
    another runner does (it skips its turn)."""
    root = job_runs.runs_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(root / PASS_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield False
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _dark() -> bool:
    try:
        from xlii.power import house_is_dark

        return house_is_dark()
    except Exception:  # noqa: BLE001 — an unreadable meter fails closed, as the watch tick does
        return True


def _save_state(rep: PassReport, at: float) -> None:
    data = {
        "last_pass_at": job_runs._iso(at),
        "last_pass_epoch": at,
        "runner": rep.runner,
        "pid": os.getpid(),
        "ran": [{"id": r.get("id"), "state": r.get("state")} for r in rep.ran],
        "woke": rep.woke,
        "reaped": rep.reaped,
        "reopened": rep.reopened,
    }
    with contextlib.suppress(OSError):
        write_text_atomic(state_path(), json.dumps(data, indent=2) + "\n")


def last_pass() -> Optional[dict]:
    """The last pass any runner made on this config dir, or None."""
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def expire_house_tickets(cfg: Any = None, now: Optional[float] = None) -> list[str]:
    """Stale house tickets on the configured board back to ``open/`` (decision
    9). A board with no ``claimed/`` is left alone (nothing is created). Never
    raises: an unreadable board is the next pass's to try."""
    try:
        from datetime import datetime, timezone

        from xlii.farm import KIND_HOUSE, job_board_root
        from xlii.job_board import JobBoard

        board = JobBoard(job_board_root(cfg))
        if not board.claimed_dir.is_dir():
            return []
        when = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
        return board.expire_stale(when, kinds={KIND_HOUSE})
    except Exception:  # noqa: BLE001
        return []


def _process_started_at() -> float:
    """When this process started (Linux ``/proc``), else when this module was
    imported — a process imports it before it can run a pass."""
    try:
        ticks = os.sysconf("SC_CLK_TCK")
        with open("/proc/self/stat", encoding="ascii") as fh:
            start_ticks = int(fh.read().rsplit(")", 1)[1].split()[19])
        with open("/proc/stat", encoding="ascii") as fh:
            btime = next(int(ln.split()[1]) for ln in fh if ln.startswith("btime "))
        return btime + start_ticks / ticks
    except (OSError, ValueError, IndexError, StopIteration):
        return _IMPORTED_AT


def stale_code(root: Optional[Path] = None, started_at: Optional[float] = None) -> str:
    """The first ``xlii`` source file changed on disk after this process
    started, or ''. A runner that outlived an update runs the code it loaded,
    not the code on disk: on 2026-10-18 a job runner service up since 10-14
    claimed the owner's film job, read its owner step as a kind it did not
    know ("durable jobs run shell and split steps for now (J0)") and failed
    it. A stale process never claims a job."""
    if _STALE and root is None and started_at is None:
        return _STALE[0]
    base = Path(__file__).resolve().parent if root is None else root
    since = (_process_started_at() if started_at is None else started_at) + 1.0
    try:
        for path in base.rglob("*.py"):
            try:
                if path.stat().st_mtime > since:
                    found = path.relative_to(base.parent).as_posix()
                    if root is None and started_at is None:
                        _STALE.append(found)
                    return found
            except OSError:
                continue
    except OSError:
        return ""
    return ""


def run_pass(
    cfg: Any = None,
    *,
    runner: str,
    stop: Optional[Callable[[], bool]] = None,
    grace_s: float = job_runs.DEFAULT_GRACE_S,
    now: Optional[float] = None,
    dark_gate: bool = True,
) -> PassReport:
    """One pass under the pass lock, or a skip that says why. Never raises for
    a job's sake (``due_pass`` keeps one bad job from stopping the pass)."""
    rep = PassReport(runner=runner)
    if stale_code():
        rep.skipped = SKIP_STALE
        return rep
    if not job_runs.runs_root().is_dir():
        # No durable job was ever posted here; the board's house tickets still
        # expire (moving one back is idempotent, so no pass lock is needed, and
        # it spends nothing, so DARK does not stop it).
        rep.reopened = expire_house_tickets(cfg, now)
        rep.skipped = SKIP_EMPTY
        return rep
    if dark_gate and _dark():
        rep.reopened = expire_house_tickets(cfg, now)
        rep.skipped = SKIP_DARK
        return rep
    with pass_lock() as held:
        if not held:
            rep.skipped = SKIP_BUSY
            return rep
        rep.reopened = expire_house_tickets(cfg, now)
        done = job_runs.due_pass(cfg, now=now, stop=stop, grace_s=grace_s,
                                 may_claim=(lambda: not _dark()) if dark_gate else None)
        rep.reaped, rep.woke, rep.ran = done.reaped, done.woke, done.ran
        _save_state(rep, time.time())
    return rep


class BackgroundRunner:
    """A runner living inside another program (the face, the daemon): at most
    one pass at a time, each on its own thread, so neither an event loop nor
    input ever waits on a step. :meth:`close` is the program's teardown: it
    stops the pass (the running step gets its grace, then the job is requeued
    at its cursor) and joins the thread, so closing the program never leaves a
    job ``running`` with an orphaned step."""

    def __init__(
        self, runner: str, *,
        stop: Optional[Callable[[], bool]] = None,
        every_s: float = EVERY_S,
        grace_s: float = job_runs.DEFAULT_GRACE_S,
        log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.runner = runner
        self._stop = stop
        self.every_s = float(every_s)
        self.grace_s = float(grace_s)
        self.log = log
        self.closed = False
        self._said_stale = False
        self._last: Optional[float] = None
        self._thread: Optional[Any] = None

    def stopping(self) -> bool:
        if self.closed:
            return True
        try:
            return bool(self._stop and self._stop())
        except Exception:  # noqa: BLE001 — an unreadable flag never stops a job
            return False

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def tick(self, cfg: Any = None) -> bool:
        """Start a pass on a thread when one is due and none is running; never
        blocks. True when it started one."""
        import threading

        now = time.monotonic()
        if self.closed or self.stopping() or self.busy():
            return False
        if self._last is not None and now - self._last < self.every_s:
            return False
        self._last = now
        t = threading.Thread(target=self._run, args=(cfg,), name=f"{self.runner}-jobs", daemon=True)
        self._thread = t
        t.start()
        return True

    def _run(self, cfg: Any) -> None:
        try:
            rep = run_pass(cfg, runner=self.runner, stop=self.stopping, grace_s=self.grace_s)
        except Exception as e:  # noqa: BLE001 — the next pass tries again
            if self.log is not None:
                self.log(f"durable jobs pass failed: {type(e).__name__}: {e}")
            return
        if rep.skipped == SKIP_STALE and not self._said_stale:
            self._said_stale = True
            if self.log is not None:
                self.log(f"durable jobs: this {self.runner} started before xlii changed on disk ({stale_code()}) "
                         "— it runs no job until it is restarted; the job runner service takes them meanwhile")
        if self.log is not None and rep.did_something():
            self.log(rep.line())

    def close(self, timeout: Optional[float] = None) -> bool:
        """Stop and join the running pass (default wait: the grace + 10 s).
        True when no pass is left running."""
        self.closed = True
        t = self._thread
        if t is not None and t.is_alive():
            t.join(self.grace_s + 10 if timeout is None else timeout)
        return not self.busy()


async def tick_forever(
    bg: BackgroundRunner,
    stop: Callable[[], bool],
    load_cfg: Callable[[], Any],
    *,
    every_s: Optional[float] = None,
    log: Optional[Callable[[str], None]] = None,
) -> None:
    """The daemon's clock: every ``every_s`` (default :data:`EVERY_S`) hand
    ``bg`` a tick; the pass itself runs on ``bg``'s thread. Never raises."""
    import asyncio

    while not stop():
        await asyncio.sleep(EVERY_S if every_s is None else every_s)
        if stop():
            break
        try:
            bg.tick(load_cfg())
        except Exception as e:  # noqa: BLE001 — the next tick tries again
            if log is not None:
                log(f"durable jobs tick failed: {type(e).__name__}: {e}")


def daemon_term_handler(daemon: Any, bg: Optional[BackgroundRunner] = None) -> Callable[[], None]:
    """The XMPP daemon's SIGTERM: ask it to shut down (its jobs pass reads
    ``shutdown_requested``), disconnect, and stop the loop shortly after in
    case no ``disconnected`` event comes. The caller closes ``bg`` (joins the
    pass) once the loop has stopped."""

    def on_term() -> None:
        daemon.shutdown_requested = True
        if bg is not None:
            bg.closed = True
        try:
            daemon.disconnect()
        except Exception:  # noqa: BLE001 — not connected: the timer below stops the loop
            pass
        loop = getattr(daemon, "loop", None)
        if loop is not None:
            loop.call_later(5.0, loop.stop)

    return on_term


# --------------------------------------------------------------------------- #
#  ``xlii job runner`` — the foreground loop
# --------------------------------------------------------------------------- #

class StopFlag:
    """Set from a signal handler: a plain attribute, no lock (a handler that
    took one the main thread already held would deadlock)."""

    def __init__(self) -> None:
        self.requested = False

    def set(self, *_args: Any) -> None:
        self.requested = True

    def __call__(self) -> bool:
        return self.requested


LOG_FILE = "runner.log"      # the launchd agent's stdout/stderr (journald keeps systemd's)
LOG_KEEP_BYTES = 1 << 20


def trim_log(keep: int = LOG_KEEP_BYTES) -> bool:
    """Keep the last ``keep`` bytes of ``runner.log``, in place (launchd holds it
    open for append, so it is truncated, never replaced). True when trimmed."""
    path = job_runs.runs_root() / LOG_FILE
    try:
        if path.stat().st_size <= keep:
            return False
        with open(path, "r+b") as fh:
            fh.seek(-keep, os.SEEK_END)
            tail = fh.read()
            nl = tail.find(b"\n")
            if 0 <= nl < len(tail) - 1:
                tail = tail[nl + 1:]       # start on a whole line
            fh.seek(0)
            fh.truncate()
            fh.write(tail)
    except OSError:
        return False
    return True


def _log(text: str) -> None:
    print(f"[{job_runs._iso()}] {text}", file=sys.stderr, flush=True)


def run_forever(
    stop: StopFlag,
    *,
    every_s: float = EVERY_S,
    grace_s: float = job_runs.DEFAULT_GRACE_S,
    load_cfg: Optional[Callable[[], Any]] = None,
    log: Callable[[str], None] = _log,
) -> int:
    """A pass now, then one every ``every_s`` until ``stop``. Logs one line per
    pass that did something, and one when the house goes DARK or LIVE."""
    from xlii.config import global_config_dir

    if load_cfg is None:
        from xlii.config import GlobalConfig

        load_cfg = GlobalConfig.load
    every_s = max(0.1, float(every_s))
    trim_log()
    log(f"job runner up: pid {os.getpid()}, config {global_config_dir()}, a pass every {every_s:g}s")
    was_dark = False
    while not stop():
        try:
            cfg = load_cfg()
        except Exception as e:  # noqa: BLE001 — shell steps run without it
            log(f"config unreadable ({type(e).__name__}: {e}); passing without it")
            cfg = None
        try:
            rep = run_pass(cfg, runner="runner", stop=stop, grace_s=grace_s)
        except Exception as e:  # noqa: BLE001 — the next pass tries again
            log(f"pass failed: {type(e).__name__}: {e}")
        else:
            if rep.skipped == SKIP_STALE:
                log(f"xlii changed on disk since this runner started ({stale_code()}) — exiting so the "
                    "service starts it again on the new code")
                return 0
            dark = rep.skipped == SKIP_DARK
            if dark != was_dark:
                log("house is DARK: passes skipped until it is LIVE" if dark else "house is LIVE: passes resume")
                was_dark = dark
            if rep.did_something():
                log(rep.line())
        if job_runs._SUBREAPER:
            job_runs.reap_orphans()   # orphans a step left behind and that have since exited
        end = time.monotonic() + every_s
        while not stop() and time.monotonic() < end:
            time.sleep(min(0.2, every_s))
    log("job runner stopped")
    return 0
