"""SFTP handler — the ``paramiko`` wire (optional extra: ``pip install 'xlii[remote]'``).

Bodies moved verbatim from the pre-seam ``RemoteFsConnection``. ``paramiko`` is
imported lazily inside :meth:`SftpHandler.connect` so the stdlib FTP path never
pays for it and a missing package yields a clean install hint (RuntimeError),
not an import crash. Host keys are trust-on-first-use, REMEMBERED: an unknown
host's key is recorded in ``<config>/known_hosts`` (and its fingerprint
printed) the first time; from then on that host is known, and a different key
later is paramiko's ``BadHostKeyException``, never a silent re-accept. (The
v1 ``AutoAddPolicy`` accepted every key on every connect and kept nothing —
CodeQL py/paramiko-missing-host-key-validation, closed 2026-10-04.)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Optional

_INSTALL_HINT = (
    "SFTP support needs the optional 'paramiko' package — "
    "install it with: pip install 'xlii[remote]'"
)


def known_hosts_path() -> Path:
    """xlii's own known_hosts (beside config.json), separate from ~/.ssh's."""
    from xlii.config import global_config_dir

    return global_config_dir() / "known_hosts"


def trust_on_first_use_policy(paramiko: Any) -> Any:
    """A ``MissingHostKeyPolicy`` for an UNKNOWN host only: add the key to the
    client's table, persist it to :func:`known_hosts_path`, say so on stderr.
    A known host with a different key never reaches a policy — paramiko
    raises before asking — which is the whole point of remembering."""

    class _TrustOnFirstUse(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, client: Any, hostname: str, key: Any) -> None:
            client._host_keys.add(hostname, key.get_name(), key)
            path = known_hosts_path()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                client.save_host_keys(str(path))
                os.chmod(path, 0o600)
            except OSError:
                pass  # the session still trusts the key; only the memory of it was lost
            fp = getattr(key, "fingerprint", None) or ""
            if not fp:
                try:
                    fp = key.get_fingerprint().hex()
                except Exception:  # noqa: BLE001 — a fake key in tests
                    fp = "?"
            print(f"sftp: first connect to {hostname} — {key.get_name()} {fp} recorded in {path}",
                  file=sys.stderr)

    return _TrustOnFirstUse()


class SftpHandler:
    """One live paramiko SSH transport + SFTP client for an sftp connection."""

    def __init__(self, conn) -> None:
        self._c = conn
        self._ssh = None   # paramiko.SSHClient (owns the transport)
        self._sftp = None  # paramiko.SFTPClient

    # ---- lifecycle ---- #

    @property
    def connected(self) -> bool:
        return self._sftp is not None

    def connect(self) -> None:
        try:
            import paramiko
        except ImportError as e:
            raise RuntimeError(_INSTALL_HINT) from e

        c = self._c
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        # Trust on first use, remembered: xlii's known_hosts is loaded (and
        # created empty when missing — paramiko refuses to load a file that
        # is not there), so a host seen before is checked and an unknown one
        # is recorded by the policy below.
        kh = known_hosts_path()
        try:
            kh.parent.mkdir(parents=True, exist_ok=True)
            if not kh.exists():
                kh.touch(mode=0o600)
            client.load_host_keys(str(kh))
        except OSError:
            pass  # no memory this session; the policy still records what it can
        client.set_missing_host_key_policy(trust_on_first_use_policy(paramiko))
        # The stored key_path keeps the portable literal (~/… or $VAR) so a config
        # travels between machines/users; paramiko opens the file itself and does
        # NOT expand either, so it must be resolved here or the open dies with
        # "No such file or directory: '~/…'".
        key_file = (
            os.path.expanduser(os.path.expandvars(str(c.key_path)))
            if c.key_path else None
        )
        client.connect(
            c.host,
            port=c.port,
            username=c.user or None,
            password=c._secret or None,
            key_filename=key_file,
            passphrase=c._secret if c.key_path else None,
            timeout=c._timeout,
        )
        self._ssh = client
        self._sftp = client.open_sftp()
        self._sftp.get_channel().settimeout(c._timeout)

    def close(self) -> None:
        sftp, self._sftp = self._sftp, None
        ssh, self._ssh = self._ssh, None
        for obj in (sftp, ssh):
            if obj is None:
                continue
            try:
                obj.close()
            except (OSError, EOFError):
                # A dead channel or transport needs no close -- keep tearing the rest down.
                pass

    # ---- primitives ---- #

    def run(self, command: str, stdin: bytes = b"", timeout: Optional[float] = None) -> bytes:
        """SSH exec on this SFTP session (the via:// hop). Not a shell pipeline.

        OpenSSH runs the payload with the user's shell ``-c``. Callers must
        ``shlex.quote`` any interpolated argument. *stdin* is the exec
        channel's stdin (JSON for the hop).
        """
        if self._ssh is None:
            raise OSError("sftp not connected")
        limit = float(timeout if timeout is not None else self._c._timeout)
        _in, stdout, stderr = self._ssh.exec_command(command, timeout=limit)
        chan = stdout.channel
        if stdin:
            payload = bytes(stdin) if isinstance(stdin, (bytes, bytearray)) else str(stdin).encode("utf-8")
            chan.sendall(payload)
            chan.shutdown_write()
        out = stdout.read()
        err = stderr.read()
        code = chan.recv_exit_status()
        if code != 0:
            msg = (err or out or b"").decode("utf-8", "replace").strip()
            raise OSError(f"remote exec failed ({code}): {msg[:400]}")
        return out

    def listdir(self, path: str = "") -> "list[tuple[str, bool, Optional[int]]]":
        import stat as _stat

        return [
            (a.filename, _stat.S_ISDIR(a.st_mode or 0), a.st_size)
            for a in self._sftp.listdir_attr(path or ".")
        ]

    def read(self, path: str) -> bytes:
        with self._sftp.open(path, "rb") as f:
            return f.read()

    def write(self, path: str, data: bytes) -> None:
        with self._sftp.open(path, "wb") as f:
            f.write(data)

    def read_into(self, path: str, open_sink, limit: int) -> "tuple[int, int]":
        """Stream one regular file (porter W4): the path is ``stat``-ed BEFORE
        it is opened (a FIFO or a folder is refused, never opened — review
        L5), then its size read again from the OPEN handle's own fstat — what
        is read, not what a listing said — then the bytes, bounded by *limit*
        and by that size. No exec channel: the SFTP subsystem only."""
        import stat as _stat

        from xlii.remote_handlers import CHUNK, NotAFile, OverLimit

        if not _stat.S_ISREG(self._sftp.stat(path).st_mode or 0):
            raise NotAFile(f"{self._c.name}:{path}: not a regular file")
        with self._sftp.open(path, "rb") as f:
            attrs = f.stat()
            if not _stat.S_ISREG(attrs.st_mode or 0):
                raise NotAFile(f"{self._c.name}:{path}: not a regular file")
            size = attrs.st_size
            if size is None:
                raise OSError(f"{self._c.name}:{path}: the server does not say its size")
            sink = open_sink(int(size))
            n = 0
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                n += len(chunk)
                if n > limit or n > size:
                    raise OverLimit(n, f"{self._c.name}:{path}: more bytes arrived than "
                                       f"{'the cap allows' if n > limit else 'the server said it holds'}")
                sink(chunk)
        return int(size), n

    def confined(self, path: str) -> bool:
        """Is *path*'s folder, resolved by the server (``normalize`` — the
        SFTP realpath, links followed), under the resolved login home (review
        L3)? A link inside the home that leads out of it is not."""
        home = self._sftp.normalize(".").rstrip("/")
        parent = path.rpartition("/")[0]
        where = self._sftp.normalize(parent or ".").rstrip("/")
        return where == home or where.startswith(home + "/") or (home == "" and where.startswith("/"))

    def write_exclusive(self, path: str, chunks) -> int:
        """Create *path* with ``O_EXCL``: paramiko's ``r+x`` mode is SFTP's
        READ|WRITE|CREATE|EXCL, no TRUNC (``x`` alone carries no write flag —
        real paramiko then refuses every write; review H1). The server refuses
        a name that exists, a dangling link included, so there is no
        check-then-write race; a server that ignored EXCL is caught by the
        open handle's size (not 0: refused, nothing written). A failed write
        removes the file it created (ours: nobody else's name); one it cannot
        remove is named on the exception (``leftover``)."""
        try:
            f = self._sftp.open(path, "r+x")
        except OSError as e:
            try:
                self._sftp.lstat(path)
            except OSError:
                raise e from None
            raise FileExistsError(f"{self._c.name}:{path}: exists") from None
        try:
            size = f.stat().st_size
        except OSError:
            size = None
        if size:
            f.close()
            raise FileExistsError(f"{self._c.name}:{path}: exists (the server did not honour an exclusive create)")
        n = 0
        try:
            with f:
                for chunk in chunks:
                    f.write(chunk)
                    n += len(chunk)
        except BaseException as e:
            try:
                self._sftp.remove(path)
            except OSError:
                e.leftover = path  # type: ignore[attr-defined] — the caller names it
            raise
        return n

    def delete(self, path: str) -> None:
        self._sftp.remove(path)

    def rmdir(self, path: str) -> None:
        self._sftp.rmdir(path)

    def mkdir(self, path: str) -> None:
        self._sftp.mkdir(path)


HANDLER = SftpHandler
