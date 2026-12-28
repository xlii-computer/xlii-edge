"""The face's door on this machine — proposals/mojo-at-hand.md Q0.

A running face listens on a Unix socket only its own user can open
(``$XDG_RUNTIME_DIR/xlii/face.sock``: the directory 0700, the socket 0600).
Opening it is the authentication, as with any desktop session's socket: no
token in a file, no port. One face holds it (an flock beside it); a second
face is told the door is taken.

The protocol is one JSON object per line, each way:

* ``{"state": true}`` → ``{"live": true, "project": …, "busy": …, "dark": …}``
* ``{"ask": "<line>"}`` → zero or more ``{"queued": …}`` / ``{"working": true}``
  lines, then ``{"done": true, "ok": …, "text": …}``

The face supplies the handler (``FaceDoorMixin``); this module is the socket,
the lock and the client (``xlii door``, the box). Nothing here runs a model.

Who is at the door (proposals/mojo-operator-hand.md O0, best effort): the
socket's mode and ``SO_PEERCRED``'s uid say *this user*; the peer's pid, handed
to the handler through :func:`current_peer`, says a little about *which program*. The
handler refuses a caller that descends from the face itself
(:func:`is_descendant` — an agent's shell, a worker, a harness the face
started) and honours the box's pre-approval only from the running tray box
(:func:`box_owner_pid`). None of it stops a program that detaches or already
runs as the owner; it stops an agent's own tool call from reaching the door.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import stat
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

DOOR_ENV = "XLII_FACE_DOOR"          # a path to use instead, or "off"
SOCKET_NAME = "face.sock"
MAX_LINE = 64 * 1024
CLIENT_TIMEOUT_S = 900.0             # a Mojo turn with tools can take minutes

Handler = Callable[[dict], Iterable[dict]]


class DoorError(RuntimeError):
    """The door could not be opened or reached; the message says why."""


class DoorTaken(DoorError):
    """Another face on this machine already holds the door."""


def door_path() -> Optional[Path]:
    """Where the door lives, or None when it is switched off."""
    override = (os.environ.get(DOOR_ENV) or "").strip()
    if override.lower() == "off":
        return None
    if override:
        return Path(override).expanduser()
    runtime = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if runtime and Path(runtime).is_dir():
        return Path(runtime) / "xlii" / SOCKET_NAME
    from xlii.daemon_lifecycle import runtime_dir

    return runtime_dir() / SOCKET_NAME


def _private_dir(path: Path) -> None:
    """The socket's directory, made 0700 and owned by this user — refused when
    it is someone else's or open to others (a planted socket would be
    trusted)."""
    path.mkdir(parents=True, exist_ok=True)
    st = path.stat()
    if st.st_uid != os.getuid():
        raise DoorError(f"{path} belongs to another user — the door stays shut")
    if stat.S_IMODE(st.st_mode) & 0o077:
        os.chmod(path, 0o700)


class FaceDoor:
    """The server half: listen, take one request per connection, answer."""

    def __init__(self, handler: Handler, *, path: Optional[Path] = None) -> None:
        self.handler = handler
        self.path = path if path is not None else door_path()
        self._sock: Optional[socket.socket] = None
        self._lock_fd: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> Path:
        if self.path is None:
            raise DoorError(f"the face door is off (${DOOR_ENV}=off)")
        if self.running:
            return self.path
        _private_dir(self.path.parent)
        lock_fd = os.open(str(self.path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(lock_fd)
            raise DoorTaken(f"another face holds the door ({self.path})") from None
        try:
            if self.path.exists() or self.path.is_symlink():
                self.path.unlink()          # a dead face's socket; we hold the lock
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            old = os.umask(0o177)
            try:
                sock.bind(str(self.path))
            finally:
                os.umask(old)
            os.chmod(self.path, 0o600)
            sock.listen(8)
            sock.settimeout(0.5)
        except OSError as e:
            os.close(lock_fd)
            raise DoorError(f"the face door did not open: {e}") from e
        self._sock, self._lock_fd = sock, lock_fd
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="face-door", daemon=True)
        self._thread.start()
        return self.path

    def stop(self) -> None:
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self.path is not None:
            try:
                self.path.unlink()
            except OSError:
                pass
        fd, self._lock_fd = self._lock_fd, None
        if fd is not None:
            try:
                os.close(fd)                # releases the flock
            except OSError:
                pass

    def _serve(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), name="face-door-conn",
                             daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            try:
                pid, mine = _peer(conn)
                if not mine:
                    _send(conn, {"done": True, "ok": False, "text": "refused: not this user"})
                    return
                conn.settimeout(30.0)
                req = _read_line(conn)
                conn.settimeout(None)
                if not isinstance(req, dict):
                    _send(conn, {"done": True, "ok": False, "text": "a request is one JSON object"})
                    return
                _PEER.pid = pid                     # the kernel's word, never the caller's
                try:
                    for out in self.handler(req):
                        _send(conn, out)
                finally:
                    _PEER.pid = 0
            except (OSError, ValueError) as e:
                try:
                    _send(conn, {"done": True, "ok": False, "text": f"door: {e}"})
                except OSError:
                    pass                    # the client left; nothing to tell


def _peer(conn: socket.socket) -> tuple[int, bool]:
    """SO_PEERCRED: ``(the caller's pid, it runs as this user)``. The 0600
    socket already says the second; this is the second lock on the same door.
    pid 0 when the platform cannot say."""
    try:
        import struct

        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        pid, uid, _gid = struct.unpack("3i", creds)
        return int(pid), uid == os.getuid()
    except (AttributeError, OSError):
        return 0, True                      # no SO_PEERCRED here: the file mode is the lock


_PEER = threading.local()


def current_peer() -> int:
    """The pid of the program whose request this thread is answering (the
    door's own thread, while the handler runs); 0 anywhere else, or where the
    platform cannot say."""
    return int(getattr(_PEER, "pid", 0) or 0)


def parent_pid(pid: int) -> int:
    """The parent of *pid* from ``/proc/<pid>/stat`` (0 when it cannot be read)."""
    try:
        with open(f"/proc/{int(pid)}/stat", "rb") as f:
            data = f.read().decode("utf-8", "replace")
        # "pid (comm) state ppid …" — comm may hold spaces and parentheses
        return int(data.rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def is_descendant(pid: int, ancestor: int, *,
                  parent_of: Callable[[int], int] = parent_pid) -> bool:
    """Whether *pid* is *ancestor* or was started, however far down, by it."""
    seen: set[int] = set()
    pid = int(pid or 0)
    while pid > 1 and pid not in seen:
        if pid == ancestor:
            return True
        seen.add(pid)
        pid = parent_of(pid)
    return False


_DOOR_CLI = None


def command_refusal(cmd: str) -> str:
    """Why an agent's shell line may not run ('' when it may): it names the
    face's door — the socket by its path or its name, or ``xlii door`` — and
    is not graded read-only (a grep for the name reads; nothing graded
    read-only writes to a socket). The door is where the owner's own programs
    reach Mojo; a tool call that could send it a line could ask as the owner.
    Best effort, like every shell denylist: the descendant check at the door
    itself is the second lock."""
    import re

    global _DOOR_CLI
    if _DOOR_CLI is None:
        _DOOR_CLI = re.compile(r"(?:^|[\s;&|(`])(?:\S*/)?xlii(?:-dev)?\s+door(?:\s|$)")
    text = str(cmd or "")
    named = SOCKET_NAME in text
    if not named:
        try:
            where = door_path()
        except Exception:  # noqa: BLE001 — no runtime dir: no path to name
            where = None
        named = bool(where is not None and str(where.parent) in os.path.expandvars(text))
    if not (named or _DOOR_CLI.search(text)):
        return ""
    try:
        from xlii.shellgate import READ_ONLY, classify_command

        if classify_command(text) == READ_ONLY:
            return ""
    except Exception:  # noqa: BLE001 — a line the grader cannot read is not read-only
        pass
    return ("refused: the face's door is for the owner's own programs — an agent's shell "
            "does not reach Mojo through it")


BOX_BUS_NAME = "computer.xlii.MojoBox"      # mojo_box_app.APP_ID: the tray box's session-bus name


def box_owner_pid(*, run: Optional[Callable[..., Any]] = None) -> int:
    """The pid that owns the Mojo box's name on the session bus — the running
    tray box, however it was started — or 0 when no bus answers or no box
    runs. Asked of the bus through ``gdbus`` (GLib's own client), so the face
    needs no D-Bus library of its own."""
    import re
    import subprocess

    run = run or subprocess.run
    try:
        res = run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                   "--object-path", "/org/freedesktop/DBus",
                   "--method", "org.freedesktop.DBus.GetConnectionUnixProcessID", BOX_BUS_NAME],
                  capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return 0
    if getattr(res, "returncode", 1) != 0:
        return 0
    m = re.search(r"uint32\s+(\d+)", str(getattr(res, "stdout", "") or ""))
    return int(m.group(1)) if m else 0


def _send(conn: socket.socket, obj: dict) -> None:
    conn.sendall((json.dumps(obj) + "\n").encode("utf-8"))


def _read_line(conn: socket.socket) -> Any:
    buf = b""
    while b"\n" not in buf:
        chunk = conn.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > MAX_LINE:
            raise ValueError(f"request over {MAX_LINE} bytes")
    line = buf.split(b"\n", 1)[0].strip()
    return json.loads(line.decode("utf-8")) if line else None


# --------------------------------------------------------------------------- #
#  the client
# --------------------------------------------------------------------------- #

def request(obj: dict, *, path: Optional[Path] = None,
            timeout: float = CLIENT_TIMEOUT_S) -> Iterator[dict]:
    """Send one request; yield each answer line. ``DoorError`` when no face
    holds the door."""
    where = path if path is not None else door_path()
    if where is None:
        raise DoorError(f"the face door is off (${DOOR_ENV}=off)")
    if not where.exists():
        raise DoorError("no xlii face is open on this machine")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(where))
    except OSError as e:
        sock.close()
        raise DoorError("no xlii face is open on this machine"
                        if isinstance(e, (ConnectionRefusedError, FileNotFoundError))
                        else f"the face door did not answer: {e}") from e
    with sock:
        _send(sock, obj)
        buf = b""
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                raise DoorError(f"no answer from the face after {int(timeout)} s") from None
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    yield json.loads(line.decode("utf-8"))


def state(*, path: Optional[Path] = None) -> dict:
    """The open face's state, or ``{"live": False, "why": …}``."""
    try:
        for out in request({"state": True}, path=path, timeout=5.0):
            return out
    except DoorError as e:
        return {"live": False, "why": str(e)}
    return {"live": False, "why": "the face said nothing"}


def ask(line: str, *, path: Optional[Path] = None,
        on_line: Optional[Callable[[dict], None]] = None) -> dict:
    """Run *line* as a turn in the open face; the final answer line. Between
    ``working`` and ``done`` the face may say what the turn is doing:
    ``confirm_waiting`` / ``confirm_closed`` (a gate is open in the face's own
    window — the door carries no verb that answers one), ``tool_start`` and
    ``shell_ran``."""
    last: dict = {"done": True, "ok": False, "text": "the face said nothing"}
    for out in request({"ask": line}, path=path):
        if on_line is not None:
            on_line(out)
        if out.get("done"):
            last = out
    return last
