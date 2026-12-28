"""FTP / FTPS handler — the stdlib :mod:`ftplib` wire (zero extra deps).

Bodies moved verbatim from the pre-seam ``RemoteFsConnection`` (the-fold's
remote-fs build): the shared/cPanel hosting case. ``ftps`` is the same wire with
a TLS control channel (certs verified unless the connection says ``insecure``)
plus ``PROT P`` for the data channel.
"""

from __future__ import annotations

import io
from typing import Optional


class FtpHandler:
    """One live ftplib session for a connection whose protocol is ftp/ftps."""

    def __init__(self, conn) -> None:
        self._c = conn
        self._ftp = None  # ftplib.FTP | FTP_TLS

    # ---- lifecycle ---- #

    @property
    def connected(self) -> bool:
        return self._ftp is not None

    def connect(self) -> None:
        import ftplib

        c = self._c
        if c.protocol == "ftps":
            import ssl

            # Verify certs by default; a per-connection `insecure: true` is the
            # escape hatch for the many cheap hosts with imperfect certs.
            ctx = ssl.create_default_context()
            if c.insecure:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            ftp = ftplib.FTP_TLS(context=ctx, timeout=c._timeout)
        else:
            ftp = ftplib.FTP(timeout=c._timeout)
        ftp.connect(c.host, c.port)
        ftp.login(c.user or "anonymous", c._secret or "")
        if c.protocol == "ftps":
            ftp.prot_p()  # encrypt the data channel too, not just the control channel
        self._ftp = ftp

    def close(self) -> None:
        ftp, self._ftp = self._ftp, None
        if ftp is not None:
            try:
                ftp.close()
            except (OSError, EOFError):
                # The reference is already cleared; a dead control connection needs no close.
                pass

    # ---- primitives ---- #

    def listdir(self, path: str = "") -> "list[tuple[str, bool, Optional[int]]]":
        ftp = self._ftp
        try:
            return [
                (name, facts.get("type") in ("dir", "cdir", "pdir"),
                 int(facts["size"]) if facts.get("size") else None)
                for name, facts in ftp.mlsd(path or ".", facts=["type", "size"])
                if name not in (".", "..")
            ]
        except Exception:
            return self._listdir_fallback(path)

    def _listdir_fallback(self, path: str) -> "list[tuple[str, bool, Optional[int]]]":
        """NLST-based listing for servers without MLSD: a SIZE probe separates files
        (answer) from directories (550). A 550 on the NLST itself means the directory
        doesn't exist — surfaced as FileNotFoundError so callers see one OSError family
        regardless of protocol."""
        import ftplib

        from xlii.remotefs import _join

        ftp = self._ftp
        try:
            entries = ftp.nlst(path or ".")
        except ftplib.error_perm as e:
            raise FileNotFoundError(f"{self._c.name}:{path}: {e}") from e
        out: "list[tuple[str, bool, Optional[int]]]" = []
        for entry in entries:
            name = entry.rsplit("/", 1)[-1]
            if name in (".", ".."):
                continue
            try:
                ftp.voidcmd("TYPE I")  # SIZE is only reliable in binary mode
                size = ftp.size(_join(path, name))
                out.append((name, False, size))
            except ftplib.error_perm:
                out.append((name, True, None))
        return out

    def read(self, path: str) -> bytes:
        import ftplib

        buf = io.BytesIO()
        try:
            self._ftp.retrbinary(f"RETR {path}", buf.write)
        except ftplib.error_perm as e:
            raise FileNotFoundError(f"{self._c.name}:{path}: {e}") from e
        return buf.getvalue()

    def write(self, path: str, data: bytes) -> None:
        import ftplib

        try:
            self._ftp.storbinary(f"STOR {path}", io.BytesIO(data))
        except ftplib.error_perm as e:
            raise OSError(f"{self._c.name}:{path}: {e}") from e

    def read_into(self, path: str, open_sink, limit: int) -> "tuple[int, int]":
        """Stream one file (porter W4): ``SIZE`` in binary mode first — a
        folder or a name the server will not size is refused, a size it will
        not say is refused — then ``RETR``, bounded by *limit* and that size.
        A transfer stopped mid-way drops the session (its data channel was
        abandoned)."""
        import ftplib

        from xlii.remote_handlers import CHUNK, NotAFile, OverLimit

        ftp = self._ftp
        try:
            ftp.voidcmd("TYPE I")
            size = ftp.size(path)
        except ftplib.error_perm as e:
            raise NotAFile(f"{self._c.name}:{path}: not a file the server will size ({e})") from e
        if size is None or size < 0:
            raise OSError(f"{self._c.name}:{path}: the server does not say its size")
        sink = open_sink(int(size))
        got = [0]

        def take(chunk: bytes) -> None:
            got[0] += len(chunk)
            if got[0] > limit or got[0] > size:
                raise OverLimit(got[0], f"{self._c.name}:{path}: more bytes arrived than "
                                        f"{'the cap allows' if got[0] > limit else 'the server said it holds'}")
            sink(chunk)

        try:
            ftp.retrbinary(f"RETR {path}", take, blocksize=CHUNK)
        except ftplib.error_perm as e:
            raise FileNotFoundError(f"{self._c.name}:{path}: {e}") from e
        except BaseException:
            self.close()
            raise
        return int(size), got[0]

    def name_free(self, path: str) -> bool:
        """Is *path* free on the server — asked of the exact name, never read
        off a listing (review M3: a listing can leave a name out — a
        recursion cap, a case-folding server)? ``MLST <path>``, then
        ``SIZE``, ``CWD`` and ``NLST`` of it: free only when every probe the
        server answers says the name is not there (550); an answer that it
        exists, or one that says neither, is not free."""
        import ftplib

        ftp = self._ftp
        try:
            ftp.sendcmd(f"MLST {path}")
            return False                                  # 250: it is there
        except ftplib.error_perm as e:
            if not str(e).startswith(("550", "500", "501", "502", "504")):
                return False
        except (ftplib.Error, EOFError):
            return False
        try:
            ftp.voidcmd("TYPE I")
            ftp.size(path)
            return False                                  # 213: a file is there
        except ftplib.error_perm as e:
            if not str(e).startswith(("550", "500", "501", "502", "504")):
                return False
        except (ftplib.Error, EOFError):
            return False
        try:
            here = ftp.pwd()
        except (ftplib.Error, EOFError):
            return False
        try:
            ftp.cwd(path)
        except ftplib.error_perm as e:
            if not str(e).startswith("550"):
                return False
        except (ftplib.Error, EOFError):
            return False
        else:
            try:
                ftp.cwd(here)
            except (ftplib.Error, EOFError):
                pass  # the session is closed with the push
            return False                                  # a folder is there
        try:
            found = ftp.nlst(path)
        except ftplib.error_perm as e:
            return str(e).startswith(("550", "450"))
        except ftplib.error_temp as e:
            return str(e).startswith("450")
        except (ftplib.Error, EOFError):
            return False
        return not found                                  # any entry: the name is there

    def write_exclusive(self, path: str, chunks) -> int:
        """FTP has no exclusive create (``STOR`` replaces; ``STOU`` picks its
        own name). So: the exact name is probed (:meth:`name_free`); the bytes
        go to a fresh hidden temporary name beside it (``.xlii-push-<hex>.part``,
        itself probed free); the name is probed again and, only while it is
        still free, the temporary is renamed onto it (``RNFR``/``RNTO``). The
        residual race: a file another client creates at the name between that
        second probe and ``RNTO`` is replaced on a server whose ``RNTO``
        overwrites (most do). Any failure deletes the temporary (ours); one
        that cannot be deleted (a dropped session) is named on the exception
        (``leftover``), and the caller names it in its refusal."""
        import ftplib
        import secrets

        from xlii.remotefs import _join

        parent, _, _base = path.rpartition("/")
        if not self.name_free(path):
            raise FileExistsError(f"{self._c.name}:{path}: exists (or the server would not say it is free)")
        tmp = ""
        for _ in range(8):
            cand = _join(parent, f".xlii-push-{secrets.token_hex(8)}.part")
            if self.name_free(cand):
                tmp = cand
                break
        if not tmp:
            raise OSError(f"{self._c.name}:{parent}: no free temporary name")

        class _Feed:
            def __init__(self, it) -> None:
                self._it = iter(it)
                self.n = 0

            def read(self, _size: int = -1) -> bytes:
                chunk = next(self._it, b"")
                self.n += len(chunk)
                return chunk

        feed = _Feed(chunks)
        try:
            try:
                self._ftp.storbinary(f"STOR {tmp}", feed)
            except ftplib.error_perm as e:
                raise OSError(f"{self._c.name}:{path}: {e}") from e
            except BaseException:
                # the local side stopped mid-STOR: read the server's answer to the
                # cut transfer so the session can still delete the temporary
                try:
                    self._ftp.voidresp()
                except (ftplib.Error, OSError, EOFError):
                    pass  # a 426 is that answer
                raise
            if not self.name_free(path):
                raise FileExistsError(f"{self._c.name}:{path}: appeared while the file was sent")
            try:
                self._ftp.rename(tmp, path)
            except ftplib.error_perm as e:
                raise OSError(f"{self._c.name}:{path}: {e}") from e
        except BaseException as e:
            try:
                self._ftp.delete(tmp)
            except (ftplib.Error, OSError, EOFError, AttributeError):
                e.leftover = tmp  # type: ignore[attr-defined] — the caller names it
            raise
        return feed.n

    def delete(self, path: str) -> None:
        import ftplib

        try:
            self._ftp.delete(path)
        except ftplib.error_perm as e:
            raise FileNotFoundError(f"{self._c.name}:{path}: {e}") from e

    def rmdir(self, path: str) -> None:
        import ftplib

        try:
            self._ftp.rmd(path)
        except ftplib.error_perm as e:
            raise OSError(f"{self._c.name}:{path}: {e}") from e

    def mkdir(self, path: str) -> None:
        import ftplib

        try:
            self._ftp.mkd(path)
        except ftplib.error_perm as e:
            raise OSError(f"{self._c.name}:{path}: {e}") from e


HANDLER = FtpHandler
