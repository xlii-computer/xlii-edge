#!/usr/bin/env python3
"""Desk-wide FIFO lock for heavy jobs (gates, full test runs, mobile builds).

Any repo on the desk can wrap a heavy job in this command so only one heavy job
runs at a time, in strict arrival order (first come, first served), with no
stale locks left behind if a holder or waiter crashes or is killed.

How it works:
  - ``run.lock`` is a kernel ``flock(LOCK_EX)`` held by the active ``desk-line``
    process for the lifetime of its wrapped command (never inherited by child
    processes, so background daemons such as GradleDaemon cannot pin the lock).
    If the holder exits or receives ``SIGKILL``, the kernel drops ``run.lock``
    immediately.
  - ``tickets/<seq>.json`` holds one file per waiting process, each locked with
    its own kernel ``flock(LOCK_EX)`` by the waiter. Dead waiters' tickets lose
    their kernel locks immediately and are pruned automatically — immune to
    PID reuse and PID-namespace differences.
  - ``queue.lock`` is a short-lived mutex (<1 ms) guarding sequence minting,
    ticket creation, dead-ticket pruning, and promotion. Only the oldest live
    waiter (position #1) ever attempts to acquire ``run.lock``, so later
    arrivals cannot jump ahead of earlier waiters.
  - Re-entrancy: if a wrapped command invokes ``desk-line`` again against the
    same lock directory while its ancestor still holds ``run.lock``, the inner
    call runs directly instead of deadlocking.

Usage:
  desk-line [--dir DIR] [--status-fd N] [--quiet] <label> -- <command...>
  desk-line [--dir DIR] status [--json]
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import json
import os
import pwd
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ENV_DIR = "DESK_LINE_DIR"
ENV_HELD = "DESK_LINE_HELD"
DEFAULT_POLL_S = 0.25
_PR_SET_PDEATHSIG = 1
_LOCK_DIR_README = (
    "Active desk-wide lock directory managed by desk-line (xlii-lab).\n"
    "Do NOT delete while jobs are running — kernel locks release automatically on exit.\n"
)


class _UsageError(Exception):
    """Raised on bad CLI usage or invalid descriptors (exits 64, no traceback)."""


class _Terminated(BaseException):
    """Raised by the SIGTERM/SIGHUP handler to unwind locks cleanly."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"signal {signum}")
        self.signum = signum


def default_lock_dir() -> Path:
    """Resolve the desk-wide lock directory (outside any git worktree).

    Uses the OS account's passwd home directory by default so every window
    running as the same user shares one line even when an IDE or tool sets a
    per-window ``XDG_CACHE_HOME`` or ``HOME``. Set ``DESK_LINE_DIR`` (or pass
    ``--dir``) to select a different line explicitly.
    """
    override = os.environ.get(ENV_DIR, "").strip()
    if override:
        return Path(override)
    try:
        pw_home = pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        pw_home = ""
    home = pw_home or os.environ.get("HOME", "").strip() or os.path.expanduser("~")
    return Path(home) / ".cache" / "xlii-desk-line"


def _ensure_layout(lock_dir: Path) -> Path:
    tickets_dir = lock_dir / "tickets"
    tickets_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(lock_dir, 0o700)
    except OSError:
        pass
    readme = lock_dir / "README.txt"
    if not readme.exists():
        try:
            readme.write_text(_LOCK_DIR_README, encoding="utf-8")
        except OSError:
            pass
    return tickets_dir


def _now_ts() -> float:
    return time.time()


def _format_local_time(ts: float | None) -> str:
    if ts is None:
        return "?"
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%H:%M:%S")


def _format_local_datetime(ts: float | None) -> str:
    if ts is None:
        return "?"
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _format_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs}h{mins:02d}m{rem:02d}s"
    if mins:
        return f"{mins}m{rem:02d}s"
    return f"{rem}s"


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    payload = json.dumps(data, sort_keys=True) + "\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _open_lock_file(path: Path) -> int:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.set_inheritable(fd, False)
    return fd


def _flock_blocking(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_EX)


def _flock_try(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
            return False
        raise


def _funlock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def _is_run_locked(lock_dir: Path) -> bool:
    run_path = lock_dir / "run.lock"
    if not run_path.exists():
        return False
    fd = _open_lock_file(run_path)
    try:
        if _flock_try(fd):
            _funlock(fd)
            return False
        return True
    finally:
        os.close(fd)


def _read_live_holder(lock_dir: Path) -> tuple[bool, dict | None]:
    """Return ``(is_held, holder_meta)``. Never trusts ``holder.json`` unless
    the kernel confirms ``run.lock`` is currently locked."""
    if not _is_run_locked(lock_dir):
        return False, None
    return True, _read_json(lock_dir / "holder.json")


def _parse_ticket_seq(name: str) -> int | None:
    if not name.endswith(".json"):
        return None
    stem = name[:-5]
    if not stem.isdigit():
        return None
    return int(stem)


def _scan_live_tickets(
    tickets_dir: Path,
    *,
    own_name: str | None = None,
    own_meta: dict | None = None,
) -> list[dict]:
    """Return live tickets in ascending sequence order, pruning any dead ones.

    MUST be called while holding ``queue.lock``.
    """
    entries: list[tuple[int, Path]] = []
    try:
        for entry in os.scandir(tickets_dir):
            seq = _parse_ticket_seq(entry.name)
            if seq is not None:
                entries.append((seq, Path(entry.path)))
    except FileNotFoundError:
        return []

    entries.sort(key=lambda item: item[0])
    live: list[dict] = []
    for seq, path in entries:
        if own_name is not None and path.name == own_name:
            if own_meta is not None:
                live.append(own_meta)
            continue
        try:
            fd = os.open(path, os.O_RDWR)
        except FileNotFoundError:
            continue
        try:
            if _flock_try(fd):
                # Kernel confirmed the ticket owner is dead — prune it.
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                _funlock(fd)
                continue
        finally:
            os.close(fd)
        meta = _read_json(path)
        if meta is None:
            meta = {"seq": seq, "label": "?", "pid": None, "queued_at": None}
        live.append(meta)
    return live


def _mint_ticket(
    lock_dir: Path,
    tickets_dir: Path,
    *,
    label: str,
    cmd: list[str],
) -> tuple[int, Path, int, dict]:
    """Allocate the next monotonic ticket and acquire its kernel lock.

    MUST be called while holding ``queue.lock``.
    """
    seq_path = lock_dir / "seq"
    saved = 0
    try:
        saved = int(seq_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        saved = 0

    max_existing = 0
    try:
        for entry in os.scandir(tickets_dir):
            s = _parse_ticket_seq(entry.name)
            if s is not None and s > max_existing:
                max_existing = s
    except FileNotFoundError:
        pass

    seq = max(saved, max_existing) + 1
    seq_path.write_text(f"{seq}\n", encoding="utf-8")

    ticket_path = tickets_dir / f"{seq:012d}.json"
    ticket_fd = _open_lock_file(ticket_path)
    if not _flock_try(ticket_fd):
        os.close(ticket_fd)
        raise RuntimeError(f"unexpected contention on freshly minted ticket {ticket_path}")

    meta = {
        "seq": seq,
        "pid": os.getpid(),
        "label": label,
        "cwd": os.getcwd(),
        "queued_at": _now_ts(),
        "cmd": cmd,
    }
    payload = (json.dumps(meta, sort_keys=True) + "\n").encode("utf-8")
    os.ftruncate(ticket_fd, 0)
    os.lseek(ticket_fd, 0, os.SEEK_SET)
    os.write(ticket_fd, payload)
    return seq, ticket_path, ticket_fd, meta


def _is_reentrant(lock_dir: Path) -> bool:
    """True iff an ancestor in this process tree currently holds ``run.lock``
    for the exact same resolved ``lock_dir``."""
    raw = os.environ.get(ENV_HELD, "").strip()
    if not raw:
        return False
    try:
        info = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(info, dict):
        return False
    if info.get("dir") != os.path.realpath(lock_dir):
        return False
    held, holder = _read_live_holder(lock_dir)
    if not held or not isinstance(holder, dict):
        return False
    return holder.get("pid") == info.get("pid") and holder.get("seq") == info.get("seq")


class _StatusWriter:
    def __init__(self, *, fd: int | None, quiet: bool) -> None:
        self._quiet = quiet
        self._fd: int | None = None
        if not quiet and fd is not None:
            # Duplicate so closing our handle never disturbs the caller's fd,
            # and keep it non-inheritable so the wrapped command never sees it.
            try:
                dup = os.dup(fd)
            except OverflowError as exc:
                # a number too large to be a descriptor at all
                raise _UsageError(f"--status-fd {fd}: Bad file descriptor") from exc
            except OSError as exc:
                msg = exc.strerror or str(exc)
                raise _UsageError(f"--status-fd {fd}: {msg}") from exc
            os.set_inheritable(dup, False)
            self._fd = dup

    def write(self, line: str) -> None:
        if self._quiet:
            return
        text = (line.rstrip("\n") + "\n").encode("utf-8")
        if self._fd is not None:
            try:
                os.write(self._fd, text)
            except OSError:
                pass
        else:
            sys.stderr.write(line.rstrip("\n") + "\n")
            sys.stderr.flush()

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


def _format_holder_brief(holder: dict | None) -> str:
    if not holder:
        return "another job"
    label = holder.get("label") or "?"
    since = _format_local_time(holder.get("acquired_at"))
    pid = holder.get("pid")
    if pid is not None:
        return f"{label} since {since} (pid {pid})"
    return f"{label} since {since}"


def _format_wait_line(pos: int, live_tickets: list[dict], holder: dict | None) -> str:
    held_desc = _format_holder_brief(holder)
    if pos == 1:
        return f"desk-line: waiting (#1 in line, next up) — held by {held_desc}"
    ahead = live_tickets[pos - 2].get("label") or "?"
    return f"desk-line: waiting (#{pos} in line, behind {ahead}) — held by {held_desc}"


def _make_pdeathsig_preexec(parent_pid: int):
    """On Linux, ask the kernel to send SIGTERM to the wrapped command if the
    ``desk-line`` wrapper itself dies (e.g. ``kill -9``), so the command's own
    process cannot keep running alongside the next job in line. Not inherited
    across fork(): whatever the command started itself is not signalled. That
    spares a detached background daemon (e.g. GradleDaemon), and it equally
    leaves the workers of a job that is a script running beside the next job."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
    except OSError:
        return None

    def _preexec() -> None:
        try:
            libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
        except OSError:
            return
        if os.getppid() != parent_pid:
            os.kill(os.getpid(), signal.SIGTERM)

    return _preexec


def _run_child(cmd: list[str], env: dict[str, str]) -> int:
    preexec = _make_pdeathsig_preexec(os.getpid())
    try:
        proc = subprocess.Popen(cmd, env=env, close_fds=True, preexec_fn=preexec)
    except FileNotFoundError:
        sys.stderr.write(f"desk-line: {cmd[0]}: command not found\n")
        return 127
    except PermissionError:
        sys.stderr.write(f"desk-line: {cmd[0]}: permission denied\n")
        return 126
    except OSError as exc:
        msg = exc.strerror or str(exc)
        sys.stderr.write(f"desk-line: {cmd[0]}: {msg}\n")
        return 126
    try:
        while True:
            try:
                rc = proc.wait()
                return rc if rc >= 0 else 128 + (-rc)
            except _Terminated as term:
                try:
                    proc.send_signal(term.signum)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                return 128 + term.signum
            except KeyboardInterrupt:
                try:
                    proc.send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                return 130
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait()
                except Exception:
                    pass


def _lock_dir_error(lock_dir: Path, exc: OSError) -> int:
    msg = exc.strerror or str(exc)
    sys.stderr.write(
        f"desk-line: cannot access lock dir {str(lock_dir)!r}: {msg} "
        f"(set {ENV_DIR} to a shared writable folder or check permissions)\n"
    )
    return 73


def cmd_run(
    lock_dir: Path,
    *,
    label: str,
    cmd: list[str],
    status_fd: int | None = None,
    quiet: bool = False,
    poll_s: float = DEFAULT_POLL_S,
) -> int:
    """Queue in FIFO order, acquire ``run.lock``, run ``cmd``, and release."""
    try:
        status = _StatusWriter(fd=status_fd, quiet=quiet)
    except _UsageError as exc:
        sys.stderr.write(f"desk-line: {exc}\n")
        return 64

    try:
        tickets_dir = _ensure_layout(lock_dir)
        real_dir = os.path.realpath(lock_dir)
        if _is_reentrant(lock_dir):
            status.close()
            return _run_child(cmd, dict(os.environ))
        q_fd = _open_lock_file(lock_dir / "queue.lock")
        try:
            run_fd = _open_lock_file(lock_dir / "run.lock")
        except OSError:
            os.close(q_fd)
            raise
    except OSError as exc:
        status.close()
        return _lock_dir_error(lock_dir, exc)

    def _on_signal(signum: int, _frame) -> None:
        raise _Terminated(signum)

    is_main = threading.current_thread() is threading.main_thread()
    # A signal the caller chose to ignore (nohup's SIGHUP) stays ignored: a handler
    # set here would end the job on it, and would hand the wrapped command the
    # default in place of the ignore it was started with.
    caught = [
        sig
        for sig in (signal.SIGTERM, signal.SIGHUP)
        if is_main and signal.getsignal(sig) != signal.SIG_IGN
    ]
    previous = {sig: signal.signal(sig, _on_signal) for sig in caught}

    ticket_path: Path | None = None
    ticket_fd: int | None = None
    has_run_lock = False
    holder_path = lock_dir / "holder.json"

    try:
        # Step 1: mint and lock our own ticket under queue.lock.
        _flock_blocking(q_fd)
        try:
            my_seq, ticket_path, ticket_fd, my_meta = _mint_ticket(
                lock_dir, tickets_dir, label=label, cmd=cmd
            )
        finally:
            _funlock(q_fd)

        # Step 2: wait in strict FIFO order until our ticket is #1 and we hold run.lock.
        waited = False
        last_announcement: tuple | None = None

        while True:
            _flock_blocking(q_fd)
            try:
                live = _scan_live_tickets(
                    tickets_dir,
                    own_name=ticket_path.name,
                    own_meta=my_meta,
                )
                pos = 1
                for idx, item in enumerate(live, start=1):
                    if item.get("seq") == my_seq:
                        pos = idx
                        break

                if pos == 1 and _flock_try(run_fd):
                    has_run_lock = True
                    holder_meta = {
                        "seq": my_seq,
                        "pid": os.getpid(),
                        "label": label,
                        "cwd": my_meta["cwd"],
                        "queued_at": my_meta["queued_at"],
                        "acquired_at": _now_ts(),
                        "cmd": cmd,
                    }
                    _write_json_atomic(holder_path, holder_meta)
                    try:
                        ticket_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    _funlock(ticket_fd)
                    os.close(ticket_fd)
                    ticket_fd = None
                    ticket_path = None
                    break

                holder_snap = _read_json(holder_path)
            finally:
                _funlock(q_fd)

            waited = True
            ahead_label = live[pos - 2].get("label") if pos > 1 else None
            ann = (
                pos,
                ahead_label,
                holder_snap.get("label") if holder_snap else None,
                holder_snap.get("pid") if holder_snap else None,
            )
            if ann != last_announcement:
                status.write(_format_wait_line(pos, live, holder_snap))
                last_announcement = ann

            if pos == 1:
                # Head of line: block in the kernel on run.lock (zero busy-wait).
                # Only pos == 1 ever blocks on run.lock, preserving strict FIFO.
                _flock_blocking(run_fd)
                has_run_lock = True
                holder_meta = {
                    "seq": my_seq,
                    "pid": os.getpid(),
                    "label": label,
                    "cwd": my_meta["cwd"],
                    "queued_at": my_meta["queued_at"],
                    "acquired_at": _now_ts(),
                    "cmd": cmd,
                }
                _write_json_atomic(holder_path, holder_meta)
                # Lock order: run.lock -> queue.lock (acyclic; queue.lock only does NB on run.lock).
                _flock_blocking(q_fd)
                try:
                    try:
                        ticket_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    _funlock(ticket_fd)
                    os.close(ticket_fd)
                    ticket_fd = None
                    ticket_path = None
                finally:
                    _funlock(q_fd)
                break

            time.sleep(poll_s)

        if waited:
            status.write(f"desk-line: acquired ({label})")

        # Close status fd before spawning child so child never inherits it.
        status.close()

        child_env = dict(os.environ)
        child_env[ENV_HELD] = json.dumps({"dir": real_dir, "pid": os.getpid(), "seq": my_seq})
        return _run_child(cmd, child_env)

    except _Terminated as term:
        return 128 + term.signum
    except KeyboardInterrupt:
        return 130
    finally:
        status.close()
        if ticket_fd is not None:
            try:
                _flock_blocking(q_fd)
                try:
                    if ticket_path is not None:
                        ticket_path.unlink(missing_ok=True)
                finally:
                    _funlock(q_fd)
            except OSError:
                pass
            _funlock(ticket_fd)
            try:
                os.close(ticket_fd)
            except OSError:
                pass
        if has_run_lock:
            try:
                holder_path.unlink(missing_ok=True)
            except OSError:
                pass
            _funlock(run_fd)
        try:
            os.close(run_fd)
        except OSError:
            pass
        try:
            os.close(q_fd)
        except OSError:
            pass
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def read_status(lock_dir: Path) -> dict:
    """Inspect current holder and ordered waiting line, pruning dead tickets."""
    tickets_dir = _ensure_layout(lock_dir)
    q_fd = _open_lock_file(lock_dir / "queue.lock")
    try:
        _flock_blocking(q_fd)
        try:
            held, holder = _read_live_holder(lock_dir)
            waiting = _scan_live_tickets(tickets_dir)
            if held and isinstance(holder, dict) and holder.get("seq") is not None:
                hseq = holder.get("seq")
                waiting = [item for item in waiting if item.get("seq") != hseq]
        finally:
            _funlock(q_fd)
    finally:
        os.close(q_fd)
    return {
        "dir": os.path.realpath(lock_dir),
        "held": held,
        "holder": holder,
        "waiting": waiting,
    }


def cmd_status(lock_dir: Path, *, as_json: bool = False) -> int:
    try:
        snap = read_status(lock_dir)
    except OSError as exc:
        return _lock_dir_error(lock_dir, exc)
    if as_json:
        print(json.dumps(snap, indent=2, sort_keys=True))
        return 0

    now = _now_ts()
    held = snap["held"]
    holder = snap["holder"]
    waiting = snap["waiting"]

    if not held and not waiting:
        print("desk-line: idle")
        return 0

    if held:
        if holder:
            label = holder.get("label") or "?"
            pid = holder.get("pid")
            acq = holder.get("acquired_at")
            since = _format_local_datetime(acq)
            elapsed = _format_duration(now - acq) if isinstance(acq, (int, float)) else "?"
            cwd = holder.get("cwd") or ""
            details = f"pid {pid}, {elapsed}" + (f", cwd {cwd}" if cwd else "")
            print(f"desk-line: held by {label} since {since} ({details})")
        else:
            print("desk-line: held (transitioning)")
    else:
        print("desk-line: idle (handoff in progress)")

    if not waiting:
        print("waiting: none")
    else:
        print(f"waiting ({len(waiting)}):")
        for idx, item in enumerate(waiting, start=1):
            wlabel = item.get("label") or "?"
            wpid = item.get("pid")
            q_at = item.get("queued_at")
            w_dur = _format_duration(now - q_at) if isinstance(q_at, (int, float)) else "?"
            print(f"  {idx}. {wlabel} — waiting {w_dur} (pid {wpid})")
    return 0


def _usage() -> str:
    return (
        "usage:\n"
        "  desk-line [--dir DIR] [--status-fd N] [--quiet] <label> -- <command...>\n"
        "  desk-line [--dir DIR] status [--json]\n"
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    lock_dir: Path | None = None
    status_fd: int | None = None
    quiet = False

    i = 0
    while i < len(args):
        tok = args[i]
        if tok in ("-h", "--help"):
            sys.stdout.write(_usage())
            return 0
        if tok == "--dir":
            if i + 1 >= len(args):
                sys.stderr.write("desk-line: --dir requires a path\n")
                return 64
            lock_dir = Path(args[i + 1])
            i += 2
            continue
        if tok.startswith("--dir="):
            lock_dir = Path(tok.split("=", 1)[1])
            i += 1
            continue
        if tok == "--status-fd":
            if i + 1 >= len(args) or not args[i + 1].isdigit():
                sys.stderr.write("desk-line: --status-fd requires a non-negative integer fd\n")
                return 64
            status_fd = int(args[i + 1])
            i += 2
            continue
        if tok.startswith("--status-fd="):
            val = tok.split("=", 1)[1]
            if not val.isdigit():
                sys.stderr.write("desk-line: --status-fd requires a non-negative integer fd\n")
                return 64
            status_fd = int(val)
            i += 1
            continue
        if tok in ("-q", "--quiet"):
            quiet = True
            i += 1
            continue
        break

    rest = args[i:]
    if not rest:
        sys.stderr.write(_usage())
        return 64

    resolved_dir = lock_dir if lock_dir is not None else default_lock_dir()

    if rest[0] == "status" and "--" not in rest:
        as_json = False
        for flag in rest[1:]:
            if flag == "--json":
                as_json = True
            elif flag in ("-h", "--help"):
                sys.stdout.write(_usage())
                return 0
            else:
                sys.stderr.write(f"desk-line: unknown status option: {flag}\n")
                return 64
        return cmd_status(resolved_dir, as_json=as_json)

    if "--" not in rest:
        sys.stderr.write("desk-line: expected `<label> -- <command...>`\n" + _usage())
        return 64

    sep = rest.index("--")
    label_parts = rest[:sep]
    cmd = rest[sep + 1 :]
    if len(label_parts) != 1 or not label_parts[0].strip():
        sys.stderr.write("desk-line: provide exactly one non-empty <label> before `--`\n")
        return 64
    if not cmd:
        sys.stderr.write("desk-line: missing command after `--`\n")
        return 64

    return cmd_run(
        resolved_dir,
        label=label_parts[0].strip(),
        cmd=cmd,
        status_fd=status_fd,
        quiet=quiet,
    )


if __name__ == "__main__":
    raise SystemExit(main())
