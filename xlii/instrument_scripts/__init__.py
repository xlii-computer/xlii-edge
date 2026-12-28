"""xlii-owned scripts behind the shipped instrument cards (proposals/instruments.md P4).

A Python library is not a program on PATH, so Doctor cannot discover Pillow
the way it discovers mpv; the library is shipped as a dependency and its
stock card plays fixed verbs through the ``argv`` transport:
``${XLII_PYTHON} -m xlii.instrument_scripts.<card> <verb> [args]`` —
``instrument_run`` fills the placeholder with ``sys.executable`` and adds
``-P`` (no cwd on the import path), so a card never relies on a bare
``python`` and nothing in the working folder can stand in for the library.

The scripts are verbs with typed arguments: no ``eval``, no shell, an unknown
verb refused, the input must exist (refused by name), and a verb only ever
creates a NEW file — a destination that exists, is a symlink, or names an
input is refused by name, its folder must already exist, and the file is
published atomically (written beside, then linked into place without
replacing anything) so a failure leaves nothing behind. Sizes are bounded:
``MAX_PIXELS`` for anything an image verb reads or makes, ``MAX_PAGES`` for a
PDF. On success a verb prints one short plain-text result line; on any
refusal it exits 1 with a one-line reason. The library is imported inside the
verb, so a missing one is a line, not a traceback.

This module holds the shared door: :class:`Refusal`, the argparse that
refuses on one line, the input / destination checks, :func:`write_new`,
:func:`play`, :func:`run_reader` — how a READ card (mediainfo, exiftool;
P5.0) runs its found program: a fixed list, a throwaway HOME as its cwd, an
env of PATH, HOME and the locale only, no file it may write
(``RLIMIT_FSIZE`` 0), its own process group, its answer capped — and
:func:`limit_self`, the same caps on a script's own process (the sqlite3
card, which reads in-process through the stdlib module).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, NoReturn, Optional, Sequence

__all__ = ["MAX_PIXELS", "Parser", "Ran", "Refusal", "dest_file", "input_file", "input_folder", "play",
           "limit_self", "run_reader", "whole", "write_new"]

MAX_PIXELS = 25_000_000          # the same cap as the face's backdrops: an image read or made is at most 25 MP


class Refusal(Exception):
    """A verb will not run; the message is the one-line reason."""


# A paid request whose answer was lost (a timeout, a dropped connection): it
# may have been sent and charged. The script says so with this marker and
# exit code, and a spend grant's door settles on it (proposals/spend-grants.md).
MAY_HAVE_BEEN_SENT = "may have been sent"
SENT_UNKNOWN_EXIT = 3


class SentUnknown(Refusal):
    """A paid request failed after it may have left: exit 3, the line names
    :data:`MAY_HAVE_BEEN_SENT`."""


class Parser(argparse.ArgumentParser):
    """argparse that refuses on one line (exit 1) instead of a usage dump."""

    def error(self, message: str) -> NoReturn:
        raise Refusal(message)


def whole(text: str) -> int:
    """A whole number for argparse: ``32`` and ``32.0`` are 32; ``3.5`` is refused."""
    try:
        f = float(str(text).strip())
    except ValueError:
        raise argparse.ArgumentTypeError(f"whole number, got {text!r}") from None
    if f != int(f):
        raise argparse.ArgumentTypeError(f"whole number, got {text!r}")
    return int(f)


def input_file(raw: str) -> Path:
    """The input: it must exist and be a file, else refused by name."""
    p = Path(os.path.expanduser(str(raw)))
    if not p.exists():
        raise Refusal(f"no such file: {raw}")
    if not p.is_file():
        raise Refusal(f"not a file: {raw}")
    return p


def input_folder(raw: str) -> Path:
    """An input folder: it must exist and be a folder, else refused by name."""
    p = Path(os.path.expanduser(str(raw)))
    if not p.exists():
        raise Refusal(f"no such folder: {raw}")
    if not p.is_dir():
        raise Refusal(f"not a folder: {raw}")
    return p


def _same(a: Path, b: Path) -> bool:
    """One file under two spellings (a relative path, a symlink, a hard link)."""
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.realpath(a) == os.path.realpath(b)


def dest_file(raw: str, *inputs: Path) -> Path:
    """A NEW file to write: never one of *inputs* (a verb never writes over
    its input), never anything that already exists or is a symlink (a verb
    never writes over anyone's file either, and never through a link), and
    its folder must already exist."""
    p = Path(os.path.expanduser(str(raw)))
    if p.is_dir():
        raise Refusal(f"dest is a folder, not a file: {raw}")
    for src in inputs:
        if _same(p, src):
            raise Refusal(f"never writes over the input: {raw}")
    if p.is_symlink() or p.exists():
        raise Refusal(f"dest already exists, pick a new name: {raw}")
    if not p.parent.is_dir():
        raise Refusal(f"no such folder to write into: {p.parent}")
    return p


def write_new(dest: Path, writer: Callable[[BinaryIO], None]) -> None:
    """Publish *dest* as a new file: *writer* fills a temp file beside it,
    which is then linked into place — a name that appeared in the meantime,
    or a symlink, makes the link fail and nothing is replaced. A failure in
    *writer* leaves no file at *dest* and no temp file behind."""
    try:
        fd, tmp = tempfile.mkstemp(dir=str(dest.parent), prefix=f".{dest.name}.", suffix=".part")
    except OSError as e:
        raise Refusal(f"cannot write under {dest.parent}: {e}") from None
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as fh:
            writer(fh)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp_path, dest)
        except OSError as e:
            if e.errno == errno.EEXIST:
                raise Refusal(f"dest already exists, pick a new name: {dest}") from None
            # a filesystem without hard links: create exclusively, never through a link
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            try:
                out = os.open(dest, flags, 0o600)        # as mkstemp's: never wider (W1 review, L7)
            except FileExistsError:
                raise Refusal(f"dest already exists, pick a new name: {dest}") from None
            with os.fdopen(out, "wb") as dst, tmp_path.open("rb") as src:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
    except Refusal:
        raise
    except OSError as e:
        raise Refusal(f"cannot write {dest}: {e}") from None
    finally:
        with contextlib.suppress(OSError):
            tmp_path.unlink()


# --------------------------------------------------------------------------- #
#  a read card's program (P5.0): nothing written, nothing inherited, capped
# --------------------------------------------------------------------------- #

READER_MEMORY = 1 << 30          # address space a reader program may take (1 GiB)
READER_STDERR = 16 << 10         # what is kept of its stderr


@dataclass
class Ran:
    """What a reader program did: its exit code, what it printed (cut at the
    caps), its stderr's head, and whether a cap or the clock stopped it —
    ``cap`` says which cap: ``lines`` or ``bytes``."""
    code: int
    out: str
    err: str
    truncated: bool = False
    timed_out: bool = False
    cap: str = ""


def _reader_limits(cpu_s: int, fsize: int = 0, memory: int = READER_MEMORY) -> Callable[[], None]:
    def _apply() -> None:
        import resource

        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)     # a write is refused (EFBIG), not a core dump
        for which, value in ((resource.RLIMIT_FSIZE, fsize), (resource.RLIMIT_CORE, 0),
                             (resource.RLIMIT_CPU, cpu_s), (resource.RLIMIT_AS, memory)):
            with contextlib.suppress(ValueError, OSError):
                resource.setrlimit(which, (value, value))
    return _apply


def limit_self(cpu_s: int) -> None:
    """The reader's caps on THIS process (a card's script that reads
    in-process — the sqlite3 card's stdlib connection): no file it may write
    (``RLIMIT_FSIZE`` 0, ``SIGXFSZ`` ignored so a write fails EFBIG), no core
    dump, *cpu_s* seconds of CPU and :data:`READER_MEMORY` of address space.
    One way only — a process cannot raise them again — so it is called by a
    script's own entry, after its imports, never in a process that goes on."""
    _reader_limits(max(1, int(cpu_s)))()


def run_reader(argv: Sequence[str], *, stdin_text: Optional[str] = None, timeout: float = 20.0,
               max_bytes: int = 1 << 20, max_lines: int = 0, fsize: int = 0,
               memory: int = READER_MEMORY, extra_env: Optional[dict[str, str]] = None) -> Ran:
    """Run a found program that only reads (a P5.0 card's mediainfo,
    exiftool) and return what it printed.

    *argv* is a list, never a shell. The program starts in a throwaway HOME
    that is also its cwd, with an env of PATH, HOME, TMPDIR (that HOME) and a
    UTF-8 locale and nothing else — no caller ``PERL5OPT`` reaches exiftool's
    Perl, no ``~/.sqliterc`` or ``~/.ExifTool_config`` is read. It may write no
    file at all: ``RLIMIT_FSIZE`` is 0 (a write fails EFBIG), and core dumps
    are off; CPU is capped at *timeout* and memory at :data:`READER_MEMORY`.
    It is its own process group, killed whole when it outlasts *timeout*, when
    its stdout passes *max_bytes*, or when it has printed *max_lines* lines
    (0: no line cap) — the answer is what came before, ``truncated`` set.
    *stdin_text* is written to its stdin, else stdin is /dev/null.

    *fsize* is the one way a caller lets it write: each file it writes may
    grow to that many bytes and no further (the yt-dlp cards, G2: subtitles
    into a new folder, an intake into porter's inbox at porter's size cap);
    *memory* is its address-space cap. *extra_env* adds named variables to
    that env for this one program (the hf-intake card's ``HF_TOKEN`` and its
    telemetry and progress-bar switches) — never PATH, HOME or TMPDIR. The
    throwaway HOME and cwd, the process group and the clock are the same
    either way."""
    with tempfile.TemporaryDirectory(prefix="xlii-reader-") as home:
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "TMPDIR": home,
               "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
        for k, v in (extra_env or {}).items():
            if k not in ("PATH", "HOME", "TMPDIR"):
                env[str(k)] = str(v)
        try:
            proc = subprocess.Popen(  # noqa: S603 — a list, no shell; the card's fixed argv  # nosec B603
                list(argv), stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=home, env=env,
                start_new_session=True,
                preexec_fn=_reader_limits(max(1, int(timeout) + 1), max(0, int(fsize)), int(memory)),  # noqa: PLW1509
            )
        except OSError as e:
            raise Refusal(f"cannot run {os.path.basename(str(argv[0]))}: {e}") from None
        err = bytearray()
        timed_out = threading.Event()

        def _kill() -> None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)

        def _clock() -> None:
            timed_out.set()
            _kill()

        def _drain_err() -> None:
            assert proc.stderr is not None
            for chunk in iter(lambda: proc.stderr.read(4096), b""):
                if len(err) < READER_STDERR:
                    err.extend(chunk[: READER_STDERR - len(err)])

        def _feed() -> None:
            assert proc.stdin is not None
            with contextlib.suppress(OSError):
                proc.stdin.write((stdin_text or "").encode("utf-8"))
            with contextlib.suppress(OSError):
                proc.stdin.close()

        timer = threading.Timer(timeout, _clock)
        timer.daemon = True
        timer.start()
        threads = [threading.Thread(target=_drain_err, daemon=True)]
        if stdin_text is not None:
            threads.append(threading.Thread(target=_feed, daemon=True))
        for t in threads:
            t.start()
        out = bytearray()
        truncated = False
        cap = ""
        try:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    break
                out.extend(chunk)
                if len(out) > max_bytes or (max_lines and out.count(b"\n") >= max_lines):
                    truncated = True
                    cap = "lines" if max_lines and out.count(b"\n") >= max_lines else "bytes"
                    _kill()
                    break
        finally:
            started = time.monotonic()
            while proc.poll() is None and time.monotonic() - started < 5:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=0.5)
            if proc.poll() is None:
                _kill()
                proc.wait()
            timer.cancel()
            for t in threads:
                t.join(timeout=2)
            for stream in (proc.stdout, proc.stderr):
                with contextlib.suppress(OSError, ValueError):
                    stream.close()
        if truncated and max_lines:
            # keep whole lines only: the one cut mid-way is not an answer
            cut = 0
            for _ in range(max_lines):
                nl = out.find(b"\n", cut)
                if nl < 0:
                    break
                cut = nl + 1
            del out[cut or len(out):]
        elif truncated:
            del out[max_bytes:]
        return Ran(code=proc.returncode, out=out.decode("utf-8", "replace"),
                   err=err.decode("utf-8", "replace"), truncated=truncated, timed_out=timed_out.is_set(), cap=cap)


def _refuse(reason: str) -> int:
    text = " ".join(str(reason).split()) or "refused"
    print(text, file=sys.stderr)
    return 1


def _extra_of(module: str) -> str:
    """The pip extra that brings *module* (Doctor's EXTRAS table) when that
    library is NOT installed, else '' — a broken import of an installed
    library is its own reason, not an install line."""
    import importlib.util

    top = str(module or "").split(".")[0]
    try:
        if importlib.util.find_spec(top) is not None:
            return ""
    except (ImportError, ValueError):
        pass
    try:
        from xlii.instruments import EXTRAS
    except Exception:  # noqa: BLE001 — the reason line falls back to the plain one
        return ""
    return next((name for name, mod, _specs, _what in EXTRAS if mod == top), "")


def play(parser: Parser, argv: Optional[Sequence[str]] = None) -> int:
    """Parse *argv*, run the chosen verb (``verb_fn`` set by its subparser)
    and print its one result line. Any refusal, a missing library, or a
    failure inside the library is one line on stderr and exit 1 — never a
    traceback, never a library's warning chatter in the way of the reason."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(errors="backslashreplace")    # a name no codec likes is still one line
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            args = parser.parse_args(list(argv) if argv is not None else None)
            fn: Callable[[argparse.Namespace], str] = args.verb_fn
            line = fn(args)
            print(" ".join(str(line).split()) if line and "\n" not in str(line) else line)
    except SentUnknown as e:
        text = " ".join(str(e).split())
        if MAY_HAVE_BEEN_SENT not in text:
            text = f"{text} ({MAY_HAVE_BEEN_SENT})"
        print(text, file=sys.stderr)
        return SENT_UNKNOWN_EXIT
    except Refusal as e:
        return _refuse(str(e))
    except KeyboardInterrupt:
        return _refuse("interrupted")
    except ImportError as e:
        name = getattr(e, "name", None) or "the library"
        extra = _extra_of(name)
        if extra:
            # an optional extra's library (mutagen for the tags card's writes): the install line, not a puzzle
            return _refuse(f"{name.split('.')[0]} is not installed — pip install 'xlii[{extra}]' (Doctor offers the line)")
        return _refuse(f"{name} is not importable in this interpreter ({sys.executable}) — {e}")
    except Exception as e:  # noqa: BLE001 — a library's failure is reported in one line, never dumped
        main = sys.modules.get("__main__")
        if getattr(main, "MODEL_TRAFFIC", False):
            # an unplanned failure in a model-traffic script may come after the
            # request left: say so, so a spend grant counts it (security audit
            # 2026-11 rank 14) — a Refusal is the only structured "never left"
            print(f"{type(e).__name__}: {' '.join(str(e).split())} ({MAY_HAVE_BEEN_SENT})", file=sys.stderr)
            return SENT_UNKNOWN_EXIT
        return _refuse(f"{type(e).__name__}: {e}")
    return 0
