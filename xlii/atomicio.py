"""Atomic file writes: write a temp sibling, fsync, then os.replace.

A crash (or kill -9) mid-write must never leave a half-written file the reader
chokes on. `os.replace` is atomic on POSIX, and the fsync makes the bytes
durable before the rename — important for state xlii reads back, especially the
daemon's OMEMO crypto ledger, where a truncated file can drop you to an
unrecoverable session (ROADMAP principle 3).

Dependency-free on purpose so it's unit-testable without the [daemon] extra.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

def _open_tmp_sibling(path: Path, mode: int) -> tuple[int, Path]:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.fchmod(fd, mode)
    return fd, Path(tmp_name)


def _fsync_dir(dirpath: Path) -> None:
    """Make the rename itself durable — fsync the directory entry.

    ``os.replace`` is atomic but lives in directory metadata; a hard power cut
    before the journal commits it silently rolls the file back to its previous
    version (the 2026-09-20 vault-key loss). Best-effort: platforms that can't
    open a directory (Windows) skip it — the temp-file fsync still holds."""
    try:
        fd = os.open(dirpath, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # fsync is refused on some filesystems (tmpfs, network); rename already landed, but crash-durability is weaker
    finally:
        os.close(fd)


def write_text_atomic(path, text: str, *, mode: int = 0o600, encoding: str = "utf-8") -> None:
    """Atomically write `text` to `path` (0600 by default).

    Writes to a unique `<path>` sibling, flushes + fsyncs it, then renames over
    `path`. On any failure the original `path` is left untouched and the temp file
    is removed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = _open_tmp_sibling(path, mode)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            # The replace already failed; a leftover temp file must not mask that error.
            pass
        raise


def write_bytes_atomic(path, data: bytes, *, mode: int = 0o600) -> None:
    """Atomically write ``data`` to ``path`` and set ``mode`` on the result."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = _open_tmp_sibling(path, mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            # The replace already failed; a leftover temp file must not mask that error.
            pass
        raise
