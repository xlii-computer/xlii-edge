"""Instruments P1 — playing them (proposals/instruments.md).

An instrument card (``style: instrument``) names a transport; this module
drives it. Nothing here interprets a shell: ``argv`` transports run a list
(each ``${param}`` fills exactly one element, so a value with spaces or a
semicolon stays one argument), ``ipc-socket`` transports keep one process per
instrument per sitting and talk JSON lines over its unix socket (mpv),
``tcp`` line transports send text lines to a local port (VLC's rc). P2
(2026-10-02) adds GIMP's framed Script-Fu protocol on ``tcp`` (``protocol:
script-fu``). OBS's websocket is still refused by name. ``${XLII_PYTHON}`` in
any line is xlii's own interpreter (``sys.executable``), so the shipped
Pillow / pypdf cards (P4.0) never rely on a bare ``python`` on PATH.

A Script-Fu instrument is the owner's own window, so its session is never
killed by the sitting: if a server already answers on the card's port (the
owner started it in GIMP: Filters ▸ Development ▸ Script-Fu ▸ Start Server)
xlii attaches; if GIMP is not running, xlii opens it with the server on, in
front of the owner; if GIMP is open without the server, the refusal says
where to switch it on. The FreeCAD window (``protocol: freecad``,
proposals/freecad.md F1) is the same shape: attach to ``127.0.0.1`` on the
card's port, or open FreeCAD on the shipped macro, and never close it. The
line is JSON. The macro's verbs are fixed. ``PYTHONPATH``, ``PYTHONSTARTUP``
and ``PYTHONHOME`` are dropped from a FreeCAD xlii itself starts.

A launched player outlives the sitting (owner, 2026-10-10: "if xlii crashes.
why should any program it opened crash with it?"). It starts in its own
session (``start_new_session``, no parent-death signal — a /chat turn runs on
a short-lived thread, and Linux's "parent" is that thread), its door and a
ledger (pid, program, socket or port, started_at) live under
``~/.xlii/instruments/`` (:func:`xlii.project_paths.instrument_state_root`),
and the next sitting attaches to a live ledgered player instead of starting a
second. :func:`close` is the stop: it kills the player and clears its ledger.
:func:`close_all` (face teardown, ``atexit``) closes a player that is not
playing — never started (the 2026-09-27 rule against a set starting after the
desk closed), stopped, or paused; one that is playing is left to play. A crash
leaves everything as is.
``argv`` transports are one-shot. An argv action marked ``detach: true``
opens a program for the owner (xwax on crates, REAPER on a project) the same
detached way, without a ledger: never waited on, reaped by a daemon thread,
answered "opened <program> (pid N)". An optional param (not required,
default ``""``) left unset drops its argv element and the flag before it.

Risk: a ``capture``-class action only runs from a card whose trust is
``always-confirm`` (the lint enforces it at authoring; this re-checks at the
door). Everything else rides the plugin's own consent — a subscription.

Paths: a param declared ``kind: folder|file|path`` that names a local path
must exist before anything is sent — mpv takes ``loadfile`` of a folder that
is not there, answers ``success``, and the DJ hears silence (2026-09-28). The
refusal names the nearest real name so the seat can fix a typo itself.
"""

from __future__ import annotations

import atexit
import contextlib
import contextvars
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

__all__ = [
    "InstrumentError",
    "Session",
    "close",
    "close_all",
    "format_play_line",
    "live_send",
    "owner_line_steps",
    "paid_play_steps",
    "parse_play_line",
    "run_instrument_action",
    "proposal_price",
    "replay_note",
    "script_data_params",
    "sessions",
    "spending_action",
    "step_watched",
    "substitute",
    "task_output",
]

_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_WHOLE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
SOCK_VAR = "XLII_INSTRUMENT_SOCK"
PORT_VAR = "XLII_INSTRUMENT_PORT"
MACRO_VAR = "XLII_INSTRUMENT_MACRO"    # the shipped FreeCAD listener (freecad_live.py)
DESK_VAR = "XLII_DESK"                  # the desk root: where a save lands, what a relative path means
SEAT_VAR = "XLII_SEAT"                  # the seat playing (``owner`` from the command line)
PYTHON_VAR = "XLII_PYTHON"              # xlii's own interpreter (sys.executable) — never a bare python on PATH
_SAVE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$")
_LAUNCH_WAIT_S = 6.0
_FRAMED = {"websocket"}                  # framed protocols not played yet, refused by name
SCRIPT_FU = "script-fu"
FREECAD_LIVE = "freecad"                 # the open window's line protocol (proposals/freecad.md F1)
_FREECAD_VERBS = {"version", "look", "export", "box"}
_FREECAD_KEYS = {
    "version": (),
    "look": (),
    "box": ("length", "width", "height"),
    "export": ("format", "dest", "object"),
}
_SCRIPT_FU_LAUNCH_WAIT_S = 90.0          # a GUI GIMP takes its time to load
_FREECAD_LAUNCH_WAIT_S = 60.0            # FreeCAD's window, then the macro binds
_SCRIPT_FU_MAX = 65535                   # the length field is two bytes
_FREECAD_LINE_MAX = 65536
_DROPPED_PYTHON = ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME")
_UNIX_PATH_MAX = 107                     # sun_path is 108 bytes with its NUL
_EXIT_QUERY_S = 1.0                      # the clean-exit idle question, per player


class InstrumentError(RuntimeError):
    """A transport could not be played; the message is the reason."""


# --------------------------------------------------------------------------- #
#  substitution — values, never shell
# --------------------------------------------------------------------------- #

def substitute(template: Any, values: dict[str, Any]) -> Any:
    """Fill ``${name}`` from *values*, recursively through dicts and lists.

    A string that is exactly one placeholder takes the value's own type (a
    number stays a number for mpv's ``set_property volume``); a placeholder
    inside a longer string is spliced as text. Unknown names are left as
    written so a missing value is visible, not silently blank."""
    if isinstance(template, str):
        whole = _WHOLE.match(template)
        if whole and whole.group(1) in values:
            v = values[whole.group(1)]
            return v if isinstance(v, (int, float, bool)) or v is None else str(v)
        return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), template)
    if isinstance(template, list):
        return [substitute(t, values) for t in template]
    if isinstance(template, dict):
        return {k: substitute(v, values) for k, v in template.items()}
    return template


def _unfilled(template: Any, values: dict[str, Any]) -> list[str]:
    """The ``${name}`` placeholders the TEMPLATE names that *values* leave
    unfilled. Only the card's own text is read: a value that holds ``${word}``
    (a stranger's prompt) fills its element as text and never fails the line
    (grok-film G3 review L3)."""
    text = json.dumps(template) if not isinstance(template, str) else template
    names = set(_PLACEHOLDER.findall(text)) - {SOCK_VAR, PORT_VAR, DESK_VAR, SEAT_VAR, PYTHON_VAR}
    return sorted(n for n in names if values.get(n) is None)


def _desk_root(desk: Optional[str]) -> str:
    """The desk an instrument plays from: the caller's, else the env, else
    the active session's project, else the cwd."""
    if desk:
        return os.path.abspath(os.path.expanduser(str(desk)))
    env = os.environ.get(DESK_VAR)
    if env:
        return os.path.abspath(os.path.expanduser(env))
    try:
        from xlii.active_session import active_xli_dir

        xli = active_xli_dir()
        if xli:
            return os.path.abspath(str(xli.parent))
    except Exception:  # noqa: BLE001 — no active session: the cwd is the desk
        pass
    return os.getcwd()


def _make_own_folders(action: Any, merged: dict[str, Any], desk_root: str, seat: str) -> None:
    """A ``dest`` whose folder is missing and lies inside the playing seat's
    own area on the desk — ``<desk>/.xlii/agents/<seat>/`` — gets that folder
    made (the DJ's ``clips/`` the first time it cuts, 2026-10-11). Anywhere
    else a missing folder stays the door's refusal."""
    from xlii.seat_look import valid_seat_name

    if not seat or seat == "owner" or not valid_seat_name(seat):
        return
    own = os.path.normpath(os.path.join(desk_root, ".xlii", "agents", seat))
    for name, spec in (action.params or {}).items():
        if (getattr(spec, "kind", "") or "") != "dest" or not isinstance(merged.get(name), str):
            continue
        dest = merged[name]
        if "://" in dest or not os.path.isabs(dest):
            continue
        folder = os.path.dirname(os.path.normpath(dest))
        if os.path.isdir(folder) or os.path.commonpath([own, folder]) != own:
            continue
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            pass  # the door's own check names the missing folder


def _absolutize_paths(action: Any, merged: dict[str, Any], desk_root: str) -> None:
    """A ``kind`` path given relative to the desk becomes absolute before it
    is sent — the program's cwd is xlii's instrument dir, so it would not find
    ``.xlii/agents/dj/setlist/friday.m3u`` on its own. URLs pass."""
    for name, spec in (action.params or {}).items():
        kind = getattr(spec, "kind", "") or ""
        if not kind or kind == "number" or name not in merged:
            continue
        v = merged[name]
        if isinstance(v, str) and v.lower().startswith("file://"):
            # P4.1: a file:// spelling is a local path and is checked as one — a program
            # that takes URLs would otherwise read it past the door's path rules
            from urllib.parse import unquote, urlsplit

            v = merged[name] = unquote(urlsplit(v).path) or v
        if not isinstance(v, str) or not v.strip() or "://" in v:
            continue
        if kind in ("folder", "path", "dest"):
            from xlii.user_places import is_place_name

            if is_place_name(v):
                continue                          # a named place: the door resolves it (node-network N5)
        v = os.path.expanduser(v)
        if not os.path.isabs(v):
            v = os.path.join(desk_root, v)
        merged[name] = os.path.normpath(v)


def _format_saved(data: Any, fmt: str) -> tuple[str, int]:
    """Render a property for the file: m3u (mpv's playlist → #EXTM3U with the
    titles it knows), json, or text (one entry per line)."""
    fmt = (fmt or "m3u").lower()
    if fmt == "json":
        return json.dumps(data, indent=2) + "\n", (len(data) if isinstance(data, list) else 1)
    entries = data if isinstance(data, list) else [data]
    lines: list[str] = ["#EXTM3U"] if fmt == "m3u" else []
    n = 0
    for e in entries:
        if isinstance(e, dict):
            path = str(e.get("filename") or e.get("path") or "")
            title = str(e.get("title") or "")
        else:
            path, title = str(e), ""
        if not path:
            continue
        tracks = _m3u_tracks(path) if fmt == "m3u" else [path]
        for i, track in enumerate(tracks):
            if fmt == "m3u" and title and i == 0 and track == path:
                lines.append(f"#EXTINF:-1,{title}")
            lines.append(track)
            n += 1
    return "\n".join(lines) + "\n", n


def _m3u_tracks(path: str) -> list[str]:
    """What a setlist line becomes (owner, 2026-10-26: dj saved folders, which
    the station cannot play): a folder → its playable files in order; a track
    (an audio suffix) or a URL as it is, even on a share that is offline right
    now; anything else (a non-audio file, a folder that cannot be read) left
    out."""
    if "://" in path:
        return [path]
    from pathlib import Path

    from xlii import radio

    p = Path(os.path.expanduser(path))
    if p.is_dir():
        return [str(t) for t in radio.tracks_from_folder(p)]
    return [path] if p.suffix.lower() in radio.AUDIO_SUFFIXES else []


def _run_save(manifest: Any, action: Any, sess: Session, values: dict[str, Any], *,
              desk_root: str, timeout: float) -> tuple[int, str, str]:
    """``save:`` — read one property off the socket and write it under the desk.
    The card fixes the place (``to`` starts with ${XLII_DESK}/); the seat's
    value fills a NAME and must look like one; the resolved path must still be
    under the desk after normalisation. xlii writes the file, never the model."""
    save = action.save or {}
    prop = str(save.get("property") or "")
    to_tpl = str(save.get("to") or "")
    for name, spec in (action.params or {}).items():
        if f"${{{name}}}" in to_tpl:
            v = values.get(name)
            if not isinstance(v, str) or not _SAVE_NAME.match(v):
                return 1, "", (f"{manifest.plugin_id}.{action.id}: {name}={v!r} is not a file name — "
                               "letters, digits, space, dot, dash, underscore; no slashes")
    to = os.path.normpath(os.path.expanduser(str(substitute(to_tpl, values))))
    missing = _unfilled(to_tpl, values)
    if missing:
        return 1, "", f"{manifest.plugin_id}.{action.id}: missing params: {', '.join(missing)}"
    root = os.path.normpath(desk_root)
    if not (to == root or to.startswith(root + os.sep)):
        return 1, "", f"{manifest.plugin_id}.{action.id}: {to} is not under the desk {root}"
    code, body, err = _send_json_line(sess, {"command": ["get_property", prop]}, timeout)
    if code != 0:
        return code, "", err or f"{manifest.plugin_id}: {prop} unavailable"
    try:
        data = json.loads(body) if body else []
    except ValueError:
        data = body
    text, n = _format_saved(data, str(save.get("format") or "m3u"))
    try:
        os.makedirs(os.path.dirname(to), exist_ok=True)
        with open(to, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as e:
        return 1, "", f"{manifest.plugin_id}.{action.id}: could not write {to}: {e}"
    return 0, f"saved {n} entr{'y' if n == 1 else 'ies'} → {to}", ""


# --------------------------------------------------------------------------- #
#  sessions — one process per instrument per sitting
# --------------------------------------------------------------------------- #

@dataclass
class Session:
    instrument: str
    kind: str                       # ipc-socket | tcp
    proc: Optional[subprocess.Popen] = None
    sock_path: str = ""
    host: str = "127.0.0.1"
    port: int = 0
    workdir: str = ""               # a fallback socket dir (a home path too long for AF_UNIX)
    owned: bool = True              # False: the owner's window — attach, never kill
    pid: int = 0                    # the player's pid; a reattached one has no proc
    program: str = ""               # argv[0] of the launch line — what /proc must show
    played: bool = False            # a non-observe action went down this door
    last_verb: str = ""             # the last non-observe action sent this sitting
    pause_run: int = 0              # pauses sent in a row since another verb (VLC's pause toggles)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _next_id: int = 0

    def alive(self) -> bool:
        if not self.owned:
            return _port_open(self.host, self.port)
        if self.proc is not None:
            return self.proc.poll() is None
        return bool(self.pid) and _pid_is(self.pid, self.program, _door_mark(self))

    def next_request_id(self) -> int:
        self._next_id += 1
        return self._next_id


sessions: dict[str, Session] = {}
_registry_lock = threading.Lock()
_atexit_state = {"armed": False}


def _arm_atexit() -> None:
    if not _atexit_state["armed"]:
        atexit.register(close_all)
        _atexit_state["armed"] = True


def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _program_running(names: tuple[str, ...]) -> bool:
    """Is a program of one of these executable names running for this user?
    /proc only; False when it cannot tell."""
    try:
        me = os.getuid()
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid != me:
                    continue
                with open(f"/proc/{pid}/comm", encoding="utf-8") as fh:
                    comm = fh.read().strip()
            except OSError:
                continue
            if comm in names:
                return True
    except OSError:
        return False
    return False


# --------------------------------------------------------------------------- #
#  the ledger — a player that outlives the sitting is found by the next one
# --------------------------------------------------------------------------- #

def _state_dir() -> str:
    from xlii import project_paths

    return str(project_paths.instrument_state_root())


def _ledger_path(instrument: str) -> str:
    return os.path.join(_state_dir(), f"{instrument}.json")


@contextlib.contextmanager
def _player_lock(instrument: str):
    """One reattach-or-launch at a time per instrument, across processes: a
    ``flock`` on ``<instrument>.lock`` beside the ledger. ``_registry_lock`` is
    one process's; two seat runs are two processes, and on 2026-11-09 two dj
    runs launched two mpv players in one second — the second took the socket,
    the first played on where nothing could reach it. Without ``fcntl`` (or a
    state dir) the lock is a no-op and this process's lock is all there is."""
    try:
        import fcntl
    except ImportError:          # not POSIX
        yield
        return
    try:
        os.makedirs(_state_dir(), exist_ok=True)
        fd = os.open(os.path.join(_state_dir(), f"{instrument}.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)             # closing the descriptor drops the lock


def _door_holders(mark: str, keep: int = 0) -> list[int]:
    """This user's processes with *mark* (a player's socket path under the
    state dir) on their command line, other than *keep* and this process.
    /proc only; [] when it cannot tell."""
    if not mark or not os.path.isdir("/proc"):
        return []
    me, out = os.getuid(), []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in (keep, os.getpid()):
            continue
        try:
            if os.stat(f"/proc/{name}").st_uid != me:
                continue
            with open(f"/proc/{name}/cmdline", "rb") as fh:
                argv = [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
        except OSError:
            continue
        # the mark as a flag's value (--input-ipc-server=<path>), never inside a
        # longer string: a shell line that only mentions the path is not a player
        if any(a == mark or (a.startswith("-") and a.endswith("=" + mark)) for a in argv[1:]):
            out.append(int(name))
    return out


def _stop_orphans(instrument: str, sess: Optional["Session"] = None) -> int:
    """Stop players of this instrument that nothing can reach any more: a
    process still carrying the instrument's socket path (the one the ledger
    would name) after its own player was stopped. Returns how many. The
    owner's own window never carries xlii's socket path, so it is never
    among them."""
    marks = {os.path.join(_state_dir(), f"{instrument}.sock")}   # never _socket_path: it may make a temp dir
    if sess is not None and sess.kind == "ipc-socket" and sess.sock_path:
        marks.add(sess.sock_path)
    n = 0
    for mark in marks:
        for pid in _door_holders(mark):
            try:
                with open(f"/proc/{pid}/comm", encoding="utf-8") as fh:
                    program = fh.read().strip()
            except OSError:
                continue
            _kill_pid(pid, program, mark)
            n += 1
    return n


def _socket_path(instrument: str) -> tuple[str, str]:
    """``(socket path, fallback dir)``: the socket beside the ledger, or — when
    that path is past the AF_UNIX limit — in a private temp dir (still named
    in the ledger, so the next sitting finds it until a reboot)."""
    path = os.path.join(_state_dir(), f"{instrument}.sock")
    if len(os.fsencode(path)) <= _UNIX_PATH_MAX:
        return path, ""
    workdir = tempfile.mkdtemp(prefix="xlii-instr-")
    return os.path.join(workdir, f"{instrument}.sock"), workdir


def _door_mark(sess: Session) -> str:
    """The text the player's own command line carries for its door — the
    socket path or the port — so a reused pid is never taken for the player."""
    if sess.kind == "ipc-socket":
        return sess.sock_path
    return str(sess.port) if sess.port else ""


def _pid_is(pid: int, program: str, door: str) -> bool:
    """Is *pid* alive, this user's, the launch line's program (/proc comm or
    argv[0]), with *door* on its command line? Without /proc, alive is all
    it can tell — the door check decides."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    except OSError:
        return False
    if not os.path.isdir("/proc"):
        return True
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            argv = [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
    except OSError:
        return False
    if not argv:
        return False                                   # a zombie: exited, not reaped yet
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8") as fh:
            comm = fh.read().strip()
    except OSError:
        comm = ""
    name = os.path.basename(program or "")
    if not name or (os.path.basename(argv[0]) != name and comm != name[:15]):
        return False
    return not door or any(door in a for a in argv)


def _door_answers(sess: Session) -> bool:
    if sess.kind == "ipc-socket":
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                s.connect(sess.sock_path)
            return True
        except OSError:
            return False
    return _port_open(sess.host, sess.port)


def _read_ledger(instrument: str) -> Optional[dict[str, Any]]:
    try:
        with open(_ledger_path(instrument), encoding="utf-8") as fh:
            entry = json.load(fh)
    except (OSError, ValueError):
        return None
    return entry if isinstance(entry, dict) else None


def _ledger_pid(entry: dict[str, Any]) -> int:
    try:
        return int(entry.get("pid") or 0)
    except (TypeError, ValueError):
        return 0


def _write_ledger(sess: Session) -> None:
    entry = {
        "plugin": sess.instrument, "pid": sess.pid, "program": sess.program, "kind": sess.kind,
        "socket": sess.sock_path, "host": sess.host, "port": sess.port,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    path = _ledger_path(sess.instrument)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(entry, fh)
        os.replace(tmp, path)
    except OSError:
        pass  # no ledger: the player still plays this sitting; the next one starts its own


def _unlink_socket(path: str) -> None:
    """Remove a door's socket file — only ever a socket, whatever a ledger says."""
    import stat

    try:
        if path and stat.S_ISSOCK(os.lstat(path).st_mode):
            os.unlink(path)
    except OSError:
        pass  # already gone


def _forget(sess: Session) -> None:
    """Drop a stopped or dead player's ledger and door. Another sitting's newer
    ledger (a different pid) is left alone."""
    if not sess.owned:
        return
    entry = _read_ledger(sess.instrument)
    if entry is None or _ledger_pid(entry) == sess.pid:
        try:
            os.unlink(_ledger_path(sess.instrument))
        except OSError:
            pass  # no ledger was written
        _unlink_socket(sess.sock_path)
    if sess.workdir:
        shutil.rmtree(sess.workdir, ignore_errors=True)


def _session_from_ledger(instrument: str) -> Optional[Session]:
    entry = _read_ledger(instrument)
    if entry is None:
        return None
    raw_port = str(entry.get("port") or "")
    return Session(instrument=instrument, kind=str(entry.get("kind") or ""),
                   sock_path=str(entry.get("socket") or ""), host=str(entry.get("host") or "127.0.0.1"),
                   port=int(raw_port) if raw_port.isdigit() else 0, pid=_ledger_pid(entry),
                   program=str(entry.get("program") or ""), played=True)


def _reattach(manifest: Any, kind: str) -> Optional[Session]:
    """The player a previous sitting left: attach when its pid is alive, is
    the card's program with this door on its command line, and the door
    answers. A dead or mismatched entry is cleared (a player that is ours but
    deaf is stopped first); None means launch a fresh one."""
    sess = _session_from_ledger(manifest.plugin_id)
    if sess is None:
        return None
    ours = sess.kind == kind and sess.pid > 0 and _pid_is(sess.pid, sess.program, _door_mark(sess))
    if ours and _door_answers(sess):
        _arm_atexit()
        return sess
    if ours:
        _kill_pid(sess.pid, sess.program, _door_mark(sess))
    _forget(sess)
    return None


def _kill_pid(pid: int, program: str, door: str) -> None:
    """Stop a player this process did not start (no Popen to wait on)."""
    import signal

    for sig, wait in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 1.0)):
        try:
            os.kill(pid, sig)
        except OSError:
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not _pid_is(pid, program, door):
                return
            time.sleep(0.05)


def _script_fu_session(manifest: Any, env: Optional[dict[str, str]]) -> Session:
    """Attach to the owner's GIMP, or open one with the server on. Never owned
    by the sitting: the window holds the owner's work."""
    transport = manifest.transport or {}
    host = str(transport.get("host") or "127.0.0.1")
    raw_port = str(transport.get("port") or "").strip()
    port = int(raw_port) if raw_port.isdigit() else 10008
    sess = Session(instrument=manifest.plugin_id, kind="tcp", host=host, port=port, owned=False)
    if _port_open(host, port):
        return sess                                   # the owner's server: attach
    probe = manifest.probe if isinstance(getattr(manifest, "probe", None), dict) else {}
    names = tuple(str(n) for n in (transport.get("process_names") or [probe.get("binary") or ""]) if n)
    if names and _program_running(names):
        raise InstrumentError(
            f"{manifest.plugin_id} is open without its Script-Fu server — in GIMP: "
            f"Filters ▸ Development ▸ Script-Fu ▸ Start Server…, port {port}, then ask again")
    launch = transport.get("launch")
    if not isinstance(launch, list) or not launch:
        raise InstrumentError(f"{manifest.plugin_id}: no Script-Fu server on port {port} and no launch line")
    argv = [str(a) for a in substitute(launch, {PORT_VAR: port})]
    if shutil.which(argv[0]) is None:
        raise InstrumentError(f"{manifest.plugin_id}: {argv[0]!r} is not on PATH")
    try:
        # not a child that dies with the sitting: start it in its own session
        subprocess.Popen(  # noqa: S603 — a list, no shell; the card's own launch line
            argv, env=_play_env(argv, {}, env), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError as e:
        raise InstrumentError(f"{manifest.plugin_id}: could not start: {e}") from e
    deadline = time.monotonic() + _SCRIPT_FU_LAUNCH_WAIT_S
    while time.monotonic() < deadline:
        if _port_open(host, port):
            return sess
        time.sleep(0.25)
    raise InstrumentError(f"{manifest.plugin_id}: opened, but no Script-Fu server on port {port} "
                          f"after {_SCRIPT_FU_LAUNCH_WAIT_S:.0f}s")


def _freecad_macro() -> str:
    return os.path.join(os.path.dirname(__file__), "instrument_scripts", "freecad_live.py")


# The other launch, as whole tokens. No flag: the card cannot add
# --filesystem or --command. The macro path is placed here, not spliced.
_FREECAD_FLATPAK = ["flatpak", "run", "org.freecad.FreeCAD", "${XLII_INSTRUMENT_MACRO}"]


def _freecad_flatpak_argv(transport: dict, macro: str) -> list[str]:
    """``flatpak run org.freecad.FreeCAD <macro>``, or empty when the card
    names anything else."""
    raw = transport.get("flatpak")
    if not isinstance(raw, list):
        return []
    if [str(item) for item in raw] != _FREECAD_FLATPAK:
        return []
    return ["flatpak", "run", "org.freecad.FreeCAD", macro]


def _desktop_exported(app_id: str) -> bool:
    """True when an applications dir exports ``<app_id>.desktop``. Nothing runs."""
    from xlii.instruments import desktop_dirs

    if not app_id or "/" in app_id or app_id.startswith("."):
        return False
    name = app_id if app_id.endswith(".desktop") else app_id + ".desktop"
    for folder in desktop_dirs():
        try:
            if (folder / name).is_file():
                return True
        except OSError:
            continue
    return False


def _cmdline_has(token: str) -> bool:
    """Is *token* one whole argument of a process this user owns? /proc only."""
    if not token or any(c in token for c in "\x00 \n/"):
        return False
    needle = token.encode()
    try:
        me = os.getuid()
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid != me:
                    continue
                with open(f"/proc/{pid}/cmdline", "rb") as fh:
                    args = fh.read().split(b"\x00")
            except OSError:
                continue
            if needle in args:
                return True
    except OSError:
        return False
    return False


def _freecad_session(manifest: Any, env: Optional[dict[str, str]]) -> Session:
    """Attach to the owner's FreeCAD, or open one with the listener on.
    Never owned by the sitting: the window holds the owner's work."""
    transport = manifest.transport or {}
    host = str(transport.get("host") or "")
    if host != "127.0.0.1":
        raise InstrumentError(f"{manifest.plugin_id}: the FreeCAD listener is 127.0.0.1 only")
    raw_port = str(transport.get("port") or "").strip()
    if not raw_port.isdigit():
        raise InstrumentError(f"{manifest.plugin_id}: the FreeCAD listener needs a fixed port")
    port = int(raw_port)
    sess = Session(instrument=manifest.plugin_id, kind="tcp", host=host, port=port, owned=False)
    if _port_open(host, port):
        return sess
    probe = manifest.probe if isinstance(getattr(manifest, "probe", None), dict) else {}
    names = tuple(str(n) for n in (transport.get("process_names") or [probe.get("binary") or ""]) if n)
    macro = _freecad_macro()
    flatpak_argv = _freecad_flatpak_argv(transport, macro)
    app_id = flatpak_argv[2] if flatpak_argv else ""
    if (names and _program_running(names)) or (app_id and _cmdline_has(app_id)):
        raise InstrumentError(
            f"{manifest.plugin_id} is open without its listener — in FreeCAD: Macro ▸ Macros… ▸ "
            f"Execute, choose {macro}, then ask again (port {port})")
    launch = transport.get("launch")
    if not isinstance(launch, list) or not launch:
        raise InstrumentError(f"{manifest.plugin_id}: no listener on port {port} and no launch line")
    if not os.path.isfile(macro):
        raise InstrumentError(f"{manifest.plugin_id}: the shipped macro is missing ({os.path.basename(macro)})")
    argv = [str(a) for a in substitute(launch, {PORT_VAR: port, MACRO_VAR: macro})]
    if shutil.which(argv[0]) is None:
        # freecad on PATH is the launch. The Flatpak is the other one, and
        # only when its desktop entry says the app is installed.
        if not flatpak_argv or shutil.which(flatpak_argv[0]) is None:
            also = f" and {flatpak_argv[0]!r} is not on PATH" if flatpak_argv else ""
            raise InstrumentError(f"{manifest.plugin_id}: {argv[0]!r} is not on PATH{also}")
        if not _desktop_exported(app_id):
            raise InstrumentError(
                f"{manifest.plugin_id}: {argv[0]!r} is not on PATH and {app_id} is not installed")
        argv = flatpak_argv
    run_env = _play_env(argv, {}, env)
    for key in _DROPPED_PYTHON:
        run_env.pop(key, None)
    try:
        subprocess.Popen(  # noqa: S603 — a list, no shell; the card's own launch line
            argv, env=run_env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError as e:
        raise InstrumentError(f"{manifest.plugin_id}: could not start: {e}") from e
    deadline = time.monotonic() + _FREECAD_LAUNCH_WAIT_S
    while time.monotonic() < deadline:
        if _port_open(host, port):
            return sess
        time.sleep(0.25)
    raise InstrumentError(f"{manifest.plugin_id}: opened, but no listener on port {port} "
                          f"after {_FREECAD_LAUNCH_WAIT_S:.0f}s")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _launch(manifest: Any, kind: str, env: Optional[dict[str, str]]) -> Session:
    """Start the card's player detached: its own session, no parent-death
    signal — a /chat turn's thread ending, or xlii itself, never takes the
    music with it (owner, 2026-10-10). The ledger names it for the next sitting."""
    transport = manifest.transport or {}
    launch = transport.get("launch")
    if not isinstance(launch, list) or not launch:
        raise InstrumentError(f"{manifest.plugin_id}: transport {kind} has no launch line to start it")
    state = _state_dir()
    try:
        os.makedirs(state, exist_ok=True)
    except OSError as e:
        raise InstrumentError(f"{manifest.plugin_id}: could not make {state}: {e}") from e
    sess = Session(instrument=manifest.plugin_id, kind=kind)
    fill: dict[str, Any] = {PYTHON_VAR: sys.executable}
    if kind == "ipc-socket":
        sess.sock_path, sess.workdir = _socket_path(manifest.plugin_id)
        _unlink_socket(sess.sock_path)      # a dead player's socket file would read as an open door
        fill[SOCK_VAR] = sess.sock_path
    else:
        sess.port = int(transport.get("port") or 0) if str(transport.get("port") or "").isdigit() else _free_port()
        sess.host = str(transport.get("host") or "127.0.0.1")
        fill[PORT_VAR] = sess.port
    argv = [str(a) for a in substitute(launch, fill)]
    if shutil.which(argv[0]) is None:
        _forget(sess)
        raise InstrumentError(f"{manifest.plugin_id}: {argv[0]!r} is not on PATH")
    sess.program = argv[0]
    run_env = {**_play_env(argv, {}, env), SOCK_VAR: sess.sock_path, PORT_VAR: str(sess.port)}
    try:
        sess.proc = subprocess.Popen(  # noqa: S603 — a list, no shell; the card's own launch line
            argv, env=run_env, cwd=state, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError as e:
        _forget(sess)
        raise InstrumentError(f"{manifest.plugin_id}: could not start: {e}") from e
    sess.pid = sess.proc.pid
    deadline = time.monotonic() + _LAUNCH_WAIT_S
    while time.monotonic() < deadline:
        if not sess.alive():
            code = sess.proc.returncode if sess.proc else "?"
            _forget(sess)
            raise InstrumentError(f"{manifest.plugin_id}: exited during launch (code {code})")
        if kind == "ipc-socket" and os.path.exists(sess.sock_path):
            break
        if kind == "tcp":
            try:
                with socket.create_connection((sess.host, sess.port), timeout=0.2):
                    break
            except OSError:
                # Door not open yet — keep polling until launch timeout.
                pass
        time.sleep(0.05)
    else:
        _terminate(sess)
        raise InstrumentError(f"{manifest.plugin_id}: no {kind} door after {_LAUNCH_WAIT_S:.0f}s")
    _write_ledger(sess)
    _arm_atexit()
    return sess


def _peek_session(manifest: Any, kind: str) -> Session:
    """A look's session (durable jobs J5, a wait step's poll): the one this
    sitting holds, else the ledgered player when it is the card's program and
    its door answers. Never a launch, never registered, never killed — a look
    from a job runner must not start the owner's player, or close it at exit."""
    with _registry_lock:
        sess = sessions.get(manifest.plugin_id)
        if sess is not None and sess.alive():
            return sess
    protocol = str((manifest.transport or {}).get("protocol") or "").lower()
    found = None if protocol in (SCRIPT_FU, FREECAD_LIVE) else _session_from_ledger(manifest.plugin_id)
    if (found is None or found.kind != kind or found.pid <= 0
            or not _pid_is(found.pid, found.program, _door_mark(found)) or not _door_answers(found)):
        raise InstrumentError(f"{manifest.plugin_id} is not running (a look never starts it)")
    return found


def live_send(instrument: str, payload: dict, timeout: float = 1.0) -> Optional[tuple[int, str, str]]:
    """One JSON command to an ipc-socket player that is already running —
    this sitting's, or the one a previous sitting left (its ledger: the
    card's program, this door on its command line, the door answering).
    None when no such player runs: never a launch, never registered, never
    waits on a turn (the transport buttons, 2026-10-25)."""
    with _registry_lock:
        sess = sessions.get(instrument)
    if sess is None or not sess.alive():
        sess = _session_from_ledger(instrument)
        if (sess is None or sess.kind != "ipc-socket" or sess.pid <= 0
                or not _pid_is(sess.pid, sess.program, _door_mark(sess)) or not _door_answers(sess)):
            return None
    if sess.kind != "ipc-socket":
        return None
    return _send_json_line(sess, payload, timeout)


def ensure_session(manifest: Any, kind: str, env: Optional[dict[str, str]] = None) -> Session:
    """This sitting's session for the card: the one it holds, else the player
    a previous sitting left (the ledger), else a fresh launch."""
    with _registry_lock:
        sess = sessions.get(manifest.plugin_id)
        if sess is not None and sess.alive():
            return sess
        if sess is not None:
            _forget(sess)
        protocol = str((manifest.transport or {}).get("protocol") or "").lower()
        if protocol == SCRIPT_FU:
            sess = _script_fu_session(manifest, env)
        elif protocol == FREECAD_LIVE:
            sess = _freecad_session(manifest, env)
        else:
            with _player_lock(manifest.plugin_id):    # another process may be launching it right now
                sess = _reattach(manifest, kind) or _launch(manifest, kind, env)
        sessions[manifest.plugin_id] = sess
        return sess


def _terminate(sess: Session) -> None:
    """Stop the player and drop its ledger — the explicit stop."""
    if not sess.owned:
        return                     # the owner's window: never killed by xlii
    proc = sess.proc
    if proc is not None:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:  # noqa: BLE001
                    pass  # already gone
    elif sess.pid and _pid_is(sess.pid, sess.program, _door_mark(sess)):
        _kill_pid(sess.pid, sess.program, _door_mark(sess))
    _forget(sess)


def _not_playing(sess: Session) -> bool:
    """Is this player silent — never started, stopped, or paused? A player
    that is playing is left to play (owner, 2026-10-10: music stops when you
    or the seat say stop). mpv answers over its socket: ``idle-active`` true,
    or loaded with ``pause`` true. A door that cannot say (VLC's rc) is read
    from this sitting's verbs: none sent, the last one ``stop``, or an odd run
    of ``pause`` (a toggle: pause, pause is playing again — an even run is
    read as playing, so a resumed set is never cut off)."""
    if sess.kind == "ipc-socket":
        code, body, _err = _send_json_line(sess, {"command": ["get_property", "idle-active"]}, _EXIT_QUERY_S)
        if code == 0 and body == "true":
            return True
        if code == 0 and body == "false":
            code, body, _err = _send_json_line(sess, {"command": ["get_property", "pause"]}, _EXIT_QUERY_S)
            return code == 0 and body == "true"
    if not sess.played or sess.last_verb == "stop":
        return True
    return sess.last_verb == "pause" and sess.pause_run % 2 == 1


def close(instrument: str) -> bool:
    """Stop one instrument's player and clear its ledger — this sitting's, or
    one a previous sitting left playing. True when something was running."""
    with _registry_lock:
        sess = sessions.pop(instrument, None)
    with _player_lock(instrument):
        if sess is None:
            sess = _session_from_ledger(instrument)
        was = False
        if sess is not None:
            was = sess.alive()
            _terminate(sess)
        if sess is None or sess.owned:
            was = _stop_orphans(instrument, sess) > 0 or was   # one the ledger lost track of
    return was


def close_all() -> int:
    """The sitting is over (face teardown, ``atexit``). A player that is not
    playing — never started (no set starts after the desk closed, 2026-09-27),
    stopped, or paused — is closed; one that is playing is left to play, its
    ledger kept for the next sitting (owner, 2026-10-10). The owner's own
    window is never touched. Returns how many were closed."""
    with _registry_lock:
        items = list(sessions.items())
        sessions.clear()
    n = 0
    for _name, sess in items:
        if not sess.owned:
            continue
        if not sess.alive():
            _forget(sess)
            continue
        if _not_playing(sess):
            _terminate(sess)
            n += 1
    return n


# --------------------------------------------------------------------------- #
#  the wires
# --------------------------------------------------------------------------- #

def _send_json_line(sess: Session, payload: dict, timeout: float) -> tuple[int, str, str]:
    """mpv-style JSON IPC: one request line, replies carry ``request_id``;
    event lines are skipped until ours arrives."""
    with sess.lock:
        rid = sess.next_request_id()
        msg = dict(payload)
        msg["request_id"] = rid
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(sess.sock_path)
                s.sendall((json.dumps(msg) + "\n").encode("utf-8"))
                buf = b""
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            reply = json.loads(line.decode("utf-8", "replace"))
                        except ValueError:
                            continue
                        if reply.get("request_id") != rid:
                            continue        # an event, or someone else's answer
                        err = str(reply.get("error") or "success")
                        data = reply.get("data")
                        body = json.dumps(data) if data is not None else ""
                        return (0 if err == "success" else 1), body, ("" if err == "success" else err)
        except OSError as e:
            return 1, "", f"{sess.instrument}: socket: {e}"
    return 1, "", f"{sess.instrument}: no reply within {timeout:.0f}s"


def _send_tcp_line(sess: Session, line: str, timeout: float) -> tuple[int, str, str]:
    """Line protocols (VLC's rc): send one line, return what came back before
    the connection went quiet."""
    with sess.lock:
        try:
            with socket.create_connection((sess.host, sess.port), timeout=timeout) as s:
                s.settimeout(0.5)
                try:
                    s.recv(65536)          # a banner, if the door prints one
                except OSError:
                    # No banner (or peer closed early) — still send the command line.
                    pass
                s.sendall((line.rstrip("\n") + "\n").encode("utf-8"))
                out = b""
                deadline = time.monotonic() + min(timeout, 2.0)
                while time.monotonic() < deadline:
                    try:
                        chunk = s.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk
                return 0, out.decode("utf-8", "replace").strip(), ""
        except OSError as e:
            return 1, "", f"{sess.instrument}: tcp: {e}"


def _send_script_fu(sess: Session, script: str, timeout: float) -> tuple[int, str, str]:
    """GIMP's Script-Fu server: request ``G`` + u16 length + script; reply
    ``G`` + error flag + u16 length + body (verified against GIMP 3.0.4)."""
    data = script.encode("utf-8")
    if len(data) > _SCRIPT_FU_MAX:
        return 1, "", f"{sess.instrument}: script too long for the Script-Fu server"
    with sess.lock:
        try:
            with socket.create_connection((sess.host, sess.port), timeout=timeout) as s:
                s.settimeout(timeout)
                s.sendall(b"G" + len(data).to_bytes(2, "big") + data)
                head = b""
                while len(head) < 4:
                    chunk = s.recv(4 - len(head))
                    if not chunk:
                        return 1, "", f"{sess.instrument}: the Script-Fu server closed the connection"
                    head += chunk
                if head[:1] != b"G":
                    return 1, "", f"{sess.instrument}: not a Script-Fu reply"
                failed, n = head[1], int.from_bytes(head[2:4], "big")
                body = b""
                while len(body) < n:
                    chunk = s.recv(n - len(body))
                    if not chunk:
                        break
                    body += chunk
        except socket.timeout:
            return 1, "", f"{sess.instrument}: no reply within {timeout:.0f}s"
        except OSError as e:
            return 1, "", f"{sess.instrument}: script-fu: {e}"
    text = body.decode("utf-8", "replace").strip()
    if failed:
        return 1, "", f"{sess.instrument}: {text or 'script error'}"
    return 0, text, ""


def _send_freecad(sess: Session, payload: dict, timeout: float) -> tuple[int, str, str]:
    """One JSON line to the FreeCAD listener, one JSON line back. The verb
    is one of the four the macro knows; any other key is not sent."""
    if sess.host != "127.0.0.1":
        return 1, "", f"{sess.instrument}: the FreeCAD listener is 127.0.0.1 only"
    verb = payload.get("verb")
    if verb not in _FREECAD_VERBS:
        return 1, "", f"{sess.instrument}: refused: unknown verb"
    body: dict[str, Any] = {"verb": verb}
    for key in _FREECAD_KEYS[verb]:
        if key in payload:
            body[key] = payload[key]
    with sess.lock:
        body["id"] = sess.next_request_id()
        data = (json.dumps(body, ensure_ascii=True) + "\n").encode("utf-8")
        if len(data) > _FREECAD_LINE_MAX:
            return 1, "", f"{sess.instrument}: the line is too long"
        try:
            with socket.create_connection((sess.host, sess.port), timeout=timeout) as s:
                s.settimeout(timeout)
                s.sendall(data)
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > 1 << 20:
                        return 1, "", f"{sess.instrument}: the reply is too long"
        except socket.timeout:
            return 1, "", f"{sess.instrument}: no reply within {timeout:.0f}s"
        except OSError as e:
            return 1, "", f"{sess.instrument}: freecad: {e}"
    line = buf.split(b"\n", 1)[0].decode("utf-8", "replace")
    try:
        reply = json.loads(line) if line else None
    except json.JSONDecodeError:
        reply = None
    if not isinstance(reply, dict) or reply.get("id") != body["id"]:
        return 1, "", f"{sess.instrument}: refused: FreeCAD returned no answer"
    if reply.get("ok") is not True:
        reason = reply.get("reason")
        text = reason.strip() if isinstance(reason, str) else ""
        return 1, "", (text or f"{sess.instrument}: refused: FreeCAD returned no answer")[:400]
    lines = reply.get("lines")
    if not isinstance(lines, list) or not lines or not all(isinstance(item, str) and item for item in lines):
        return 1, "", f"{sess.instrument}: refused: FreeCAD returned no answer"
    return 0, "\n".join(lines), ""


_FOLDER_GLOB = re.compile(r"^\$\{(\w+)\}/\*$")


def _expand_folders(manifest: Any, action: Any, merged: dict[str, Any]) -> tuple[list[Any], str]:
    """P4.1: an argv element ``${folder}/*`` is expanded by xlii, never by the
    program — the folder's regular files in name order, only those with a
    suffix the card's transport ``accept``s (and, under ``sniff``, whose
    header matches), each its own argv element. A program's own glob would
    read everything in the folder (a text file becomes a page on a montage)
    and an unmatched pattern is its error. Returns the template, or a reason."""
    transport = manifest.transport or {}
    accept = tuple(str(x).lower() for x in (transport.get("accept") or []) if str(x).strip())
    sniff = str(transport.get("sniff") or "").strip().lower()
    out: list[Any] = []
    for element in (action.argv or []):
        m = _FOLDER_GLOB.match(str(element))
        if not m:
            out.append(element)
            continue
        name = m.group(1)
        spec = (action.params or {}).get(name)
        folder = merged.get(name)
        if (getattr(spec, "kind", "") or "") != "folder" or not isinstance(folder, str) or not os.path.isdir(folder):
            return [], f"{manifest.plugin_id}.{action.id}: {name} is not a folder"
        picked = []
        for entry in sorted(os.listdir(folder)):
            path = os.path.join(folder, entry)
            if not os.path.isfile(path) or entry.startswith("."):
                continue
            if accept and not entry.lower().endswith(accept):
                continue
            if sniff and _sniff_kind(path) != sniff:
                continue
            picked.append(path)
        if not picked:
            what = ", ".join(a.lstrip(".") for a in accept) or "file"
            return [], f"{manifest.plugin_id}.{action.id}: no {what} in {folder}"
        out.extend(picked)
    return out, ""


def _bound_program(manifest: Any) -> str:
    """The first of the card's probe names on PATH — what the scan bound."""
    try:
        from xlii.instruments import probe_binaries

        for name in probe_binaries(manifest.probe or {}):
            if shutil.which(name):
                return name
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _unset_optional(action: Any, merged: dict[str, Any]) -> set[str]:
    """The optional params left unset: not required, default ``""``, and no
    value given (xwax's second crate, a tag the owner did not name)."""
    out = set()
    for name, spec in (action.params or {}).items():
        if spec.required or spec.default != "" or getattr(spec, "const", None) is not None:
            continue
        v = merged.get(name, "")
        if isinstance(v, str) and not v.strip():
            out.add(name)
    return out


def _drop_unset(template: list[Any], unset: set[str]) -> list[Any]:
    """An argv element whose only placeholder is an unset optional param is
    dropped; when the element is exactly that placeholder, the literal flag
    right before it goes too (``-l ${crate2}`` and ``--title=${title}`` leave
    nothing behind). Nothing else changes, so a card without optional params
    plays exactly as written."""
    if not unset:
        return list(template)
    out: list[Any] = []
    for element in template:
        text = str(element)
        names = set(_PLACEHOLDER.findall(text))
        if names and names <= unset:
            whole = _WHOLE.match(text)
            if whole and out and str(out[-1]).startswith("-") and not _PLACEHOLDER.search(str(out[-1])):
                out.pop()
            continue
        out.append(element)
    return out


def _play_env(argv: list[str], card_env: dict[str, str], env: Optional[dict[str, str]],
              base: Optional[dict[str, str]] = None) -> dict[str, str]:
    """A card program's environment (proposals/security-audit-2026-11.md S3):
    the inherited env (*base*, else ``os.environ``) scrubbed of xlii's secrets,
    then the card's own ``transport.env``, then *env* — what the vault hands
    this card. In that order, so a card's vault-held ``*_PASSWORD`` still
    reaches it. xlii's own instrument scripts (``${XLII_PYTHON} -m
    xlii.instrument_scripts.…``) open the vault themselves, so they are handed
    the vault key explicitly; no other program is."""
    from xlii.child_env import scrub_child_env, vault_key_env

    out = scrub_child_env(os.environ if base is None else base)
    if _is_xlii_script(argv):
        out.update(vault_key_env(os.environ if base is None else base))
    out.update(card_env)
    out.update(env or {})
    return out


def _is_xlii_script(argv: list[str]) -> bool:
    """True for ``<xlii's python> [-P] -m xlii.instrument_scripts.<name> …``."""
    if not argv or argv[0] != sys.executable:
        return False
    rest = argv[1:]
    if rest[:1] == ["-P"]:
        rest = rest[1:]
    return len(rest) >= 2 and rest[0] == "-m" and rest[1].startswith("xlii.instrument_scripts.")


def _run_detached(manifest: Any, action: Any, argv: list[str], env: dict[str, str]) -> tuple[int, str, str]:
    """``detach: true`` — open a program for the owner (a deck player, a DAW):
    its own session, its streams on /dev/null, never waited on; a daemon
    thread reaps it when it exits, so no zombie is left behind. The answer is
    one line naming the program and its pid."""
    try:
        proc = subprocess.Popen(  # noqa: S603 — a list, no shell; values fill single elements
            argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError as e:
        return 1, "", f"{manifest.plugin_id}.{action.id}: could not start {argv[0]}: {e}"
    threading.Thread(target=proc.wait, name=f"xlii-reap-{manifest.plugin_id}", daemon=True).start()
    return 0, f"opened {os.path.basename(argv[0])} (pid {proc.pid})", ""


def _run_argv(manifest: Any, action: Any, merged: dict[str, Any], *, env: Optional[dict[str, str]],
              timeout: float) -> tuple[int, str, str]:
    template_in, why = _expand_folders(manifest, action, merged)
    if why:
        return 1, "", why
    template_in = _drop_unset(template_in, _unset_optional(action, merged))
    argv = [str(a) for a in substitute(template_in, merged)]
    if not argv:
        return 1, "", f"{manifest.plugin_id}.{action.id}: empty argv"
    template = [str(a) for a in (action.argv or [])]
    if template and template[0] == "${" + PYTHON_VAR + "}" and argv[1:2] != ["-P"]:
        # xlii's own interpreter: never the working folder on its import path, so a
        # PIL/ or pypdf.py dropped beside a project cannot stand in for the library
        argv.insert(1, "-P")
    missing = _unfilled(_drop_unset([str(a) for a in (action.argv or [])], _unset_optional(action, merged)), merged)
    if missing:
        return 1, "", f"{manifest.plugin_id}.{action.id}: missing params: {', '.join(missing)}"
    transport = manifest.transport or {}
    via = str(transport.get("via") or "").strip()
    if via and template and template[0] != "${" + PYTHON_VAR + "}":
        # P4.1: a card's transport may name a `via` — ImageMagick 7 ships one `magick`
        # entry point where v6 has `identify` / `convert` / …. What the scan bound is
        # what plays: bound to the via, every tool name runs under it, even where a
        # same-named program of another make is on PATH; bound to a v6 name, the tool
        # runs as itself when present and under the via when not
        if _bound_program(manifest) == via and argv[0] != via:
            argv = [via, *argv]
        elif shutil.which(argv[0]) is None:
            if shutil.which(via) is not None:
                argv = [via, *argv]
            else:
                return 1, "", f"{manifest.plugin_id}: {argv[0]!r} is not on PATH (nor {via!r})"
    if shutil.which(argv[0]) is None:
        return 1, "", f"{manifest.plugin_id}: {argv[0]!r} is not on PATH"
    card_env = {str(k): str(v) for k, v in (transport.get("env") or {}).items()} if isinstance(transport.get("env"), dict) else {}
    if getattr(action, "detach", False):
        return _run_detached(manifest, action, argv, _play_env(argv, card_env, env))
    feed: Optional[str] = None
    if getattr(action, "stdin", ""):
        # the param's value on the program's stdin, never in its argv (G3 review L2)
        feed = str(merged.get(action.stdin) or "")
    watch = _STEP_WATCH.get()
    if watch is not None:
        return _run_argv_watched(manifest, action, argv, card_env, env, timeout, watch, feed)
    try:
        stdio: dict[str, Any] = {"input": feed} if feed is not None else {"stdin": subprocess.DEVNULL}
        cp = subprocess.run(  # noqa: S603 — a list, no shell; values fill single elements
            argv, capture_output=True, text=True, timeout=timeout,
            env=_play_env(argv, card_env, env), **stdio,
        )
    except subprocess.TimeoutExpired as e:
        # what it had said before the kill (a tags edit names its backup before it writes)
        said = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        said = " ".join(said.split())[-400:]
        return 1, "", (f"{manifest.plugin_id}.{action.id}: timed out after {timeout:.0f}s"
                       + (f" — before that it said: {said}" if said else ""))
    except OSError as e:
        return 1, "", f"{manifest.plugin_id}.{action.id}: {e}"
    # a program that succeeds quietly often still chatters on stderr (Inkscape's
    # GTK module warnings) — that is not its answer; on failure it is the reason
    body = cp.stdout if cp.stdout.strip() else ("" if cp.returncode == 0 else cp.stderr)
    err = "" if cp.returncode == 0 else f"exit {cp.returncode}: {cp.stderr.strip()[:300]}"
    return cp.returncode, body, err


# A durable job's step process seam (grok-film G3): while a job's ``/play``
# step plays, its program runs the way a shell step does — its own process
# group recorded in the lease, ``XLII_JOB_ID`` / ``XLII_PYTHON`` in its env,
# stopped with the runner, and nothing it starts outlives it.
_STEP_WATCH: "contextvars.ContextVar[Any]" = contextvars.ContextVar("xlii_instrument_step_watch", default=None)


@contextlib.contextmanager
def step_watched(watch: Any):
    """Run the argv programs played inside this block under *watch* (a durable
    runner's ``step_watch``: ``popen_kwargs`` / ``started`` / ``finished``)."""
    token = _STEP_WATCH.set(watch)
    try:
        yield
    finally:
        _STEP_WATCH.reset(token)


def _run_argv_watched(manifest: Any, action: Any, argv: list[str], card_env: dict[str, str],
                      env: Optional[dict[str, str]], timeout: float, watch: Any,
                      feed: Optional[str] = None) -> tuple[int, str, str]:
    """``_run_argv``'s program under a durable step's watch: its own process
    group (recorded in the lease), the job's env, the card's deadline, and the
    group stopped when the program ends."""
    try:
        kw = watch.popen_kwargs()        # refuses (OSError) once the runner is stopping
        base = dict(kw.pop("env", None) or os.environ)
        proc = subprocess.Popen(  # noqa: S603 — a list, no shell; values fill single elements
            argv, stdin=subprocess.PIPE if feed is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace", env=_play_env(argv, card_env, env, base), **kw,
        )
    except OSError as e:
        return 1, "", f"{manifest.plugin_id}.{action.id}: {e}"
    watch.started(proc.pid)
    try:
        try:
            out, err = proc.communicate(input=feed, timeout=timeout)
        except subprocess.TimeoutExpired:
            import signal

            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            out, _err = proc.communicate()
            said = " ".join((out or "").split())[-400:]
            return 1, "", (f"{manifest.plugin_id}.{action.id}: timed out after {timeout:.0f}s"
                           + (f" — before that it said: {said}" if said else ""))
    finally:
        watch.finished(proc.pid)
    body = out if (out or "").strip() else ("" if proc.returncode == 0 else (err or ""))
    err_line = "" if proc.returncode == 0 else f"exit {proc.returncode}: {(err or '').strip()[:300]}"
    return proc.returncode, body or "", err_line


def script_data_params(action: Any) -> frozenset:
    """The params a card's SHIPPED script declares as data for *action* — its
    ``DATA_PARAMS = {"<action>": ("<param>", …)}`` (grok-film G3 review L1).
    The card's ``data: true`` counts only where the script agrees; a found
    program declares nothing."""
    argv = [str(a) for a in (getattr(action, "argv", None) or [])]
    if len(argv) < 3 or argv[0] != "${" + PYTHON_VAR + "}" or argv[1] != "-m" or not _SCRIPT_MODULE.match(argv[2]):
        return frozenset()
    try:
        import importlib

        table = getattr(importlib.import_module(argv[2]), "DATA_PARAMS", None)
    except Exception:  # noqa: BLE001 — a script that does not import declares nothing
        return frozenset()
    names = table.get(getattr(action, "id", "")) if isinstance(table, dict) else None
    return frozenset(str(n) for n in (names or ()) if isinstance(n, str))


def spending_action(manifest: Any, action: Any) -> bool:
    """A non-plan action that spends on the owner's key: its card's SHIPPED
    script names it in ``SPENDING_ACTIONS`` and prices it (``price_usd``) —
    gemini-sandbox's ``exec`` and ``ground``. A seat plays it itself with the
    owner present; on a turn no owner can answer only under a spend grant
    (``tool_handlers.plugins``, proposals/spend-grants.md)."""
    if manifest is None or not getattr(manifest, "is_instrument", False) or manifest.needs_plan(action):
        return False
    argv = [str(a) for a in (getattr(action, "argv", None) or [])]
    if len(argv) < 3 or argv[0] != "${" + PYTHON_VAR + "}" or argv[1] != "-m" or not _SCRIPT_MODULE.match(argv[2]):
        return False
    try:
        import importlib

        names = getattr(importlib.import_module(argv[2]), "SPENDING_ACTIONS", None)
    except Exception:  # noqa: BLE001 — a script that does not import spends nothing it can price
        return False
    return (isinstance(names, (tuple, list, frozenset, set)) and getattr(action, "id", "") in names
            and _script_hook(action, "price_usd") is not None)


def model_traffic(action: Any) -> bool:
    """An action whose SHIPPED script sends model traffic: the script module
    says ``MODEL_TRAFFIC = True`` (gemini-*, grok-video, hosted-*, muse-image,
    slopcannon, mugshots)."""
    argv = [str(a) for a in (getattr(action, "argv", None) or [])]
    if len(argv) < 3 or argv[0] != "${" + PYTHON_VAR + "}" or argv[1] != "-m" or not _SCRIPT_MODULE.match(argv[2]):
        return False
    try:
        import importlib

        return bool(getattr(importlib.import_module(argv[2]), "MODEL_TRAFFIC", False))
    except Exception:  # noqa: BLE001 — a script that does not import cannot run either
        return False


def dark_refusal(manifest: Any, action: Any) -> str:
    """The refusal for a model-traffic action while the house is DARK (security
    audit 2026-11 rank 9): one check here, before any script starts, whatever
    the script itself checks. '' when the action may run."""
    if not model_traffic(action):
        return ""
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=f"{getattr(manifest, 'plugin_id', 'a card')}.{getattr(action, 'id', '')}")
    except HouseDark as e:
        return f"{e} — nothing was sent (`xlii live` turns the house back on)"
    return ""


def _declared_data(action: Any, name: str) -> bool:
    """A param is data only when the card says ``data: true`` AND its script
    declares it (L1)."""
    spec = (getattr(action, "params", None) or {}).get(name)
    return bool(spec is not None and getattr(spec, "data", False) and not getattr(spec, "kind", "")
                and name in script_data_params(action))


def _line_step(line: str) -> tuple[Any, Any, dict]:
    """``(manifest, action, params)`` for a one-step ``/play`` line, or Nones."""
    text = str(line or "").strip()
    if not text.startswith("/play "):
        return None, None, {}
    try:
        instrument, steps = parse_play_line(text[len("/play "):])
        if len(steps) != 1:
            return None, None, {}
        from xlii.plugin import Plugin

        manifest = Plugin(id=instrument).manifest()
        action = manifest.get_action(steps[0][0]) if manifest is not None else None
    except Exception:  # noqa: BLE001
        return None, None, {}
    return manifest, action, dict(steps[0][1])


def proposal_price(line: str) -> Optional[float]:
    """What a proposed one-step ``/play`` line spends in US dollars, from the
    card script's ``price_usd(action_id, params)`` — a number, never parsed out
    of the preview's words (grok-film G3 review L6). None when the card says
    nothing."""
    _manifest, action, params = _line_step(line)
    hook = _script_hook(action, "price_usd") if action is not None else None
    if hook is None:
        return None
    try:
        usd = hook(action.id, params)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not (0 <= float(usd) < 1e6):
        return None
    return round(float(usd), 4)


def replay_note(line: str, desk: Optional[str], since: float) -> str:
    """What the card's script can say about a paid step that may already have
    been sent (its ``replay_note(action_id, params, desk, since)``: grok-video
    lists the request records and intents in the folder from around then).
    '' when it has nothing to say (grok-film G3 review H1)."""
    _manifest, action, params = _line_step(line)
    hook = _script_hook(action, "replay_note") if action is not None else None
    if hook is None:
        return ""
    try:
        return str(hook(action.id, params, _desk_root(desk), float(since)) or "")
    except Exception:  # noqa: BLE001
        return ""


# A value a task step keeps from a card's answer (``task_output``): one token —
# an id, a name, a path inside the card's folder — never a sentence.
TASK_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/,:+-]{0,255}")


def task_output(action: Any, answer: str) -> Optional[tuple[str, str]]:
    """What a task step keeps of *action*'s answer, read by the card's own
    script (its ``task_output(action_id, answer)`` hook: grok-video's ``start``
    keeps the request id, ``last-frame`` the new picture's path in the folder).
    None when the script has no hook or keeps the whole answer for this
    action; else ``(value, '')`` — a :data:`TASK_VALUE` token, code's words —
    or ``('', why)`` when the answer holds no such value."""
    hook = _script_hook(action, "task_output")
    if hook is None:
        return None
    try:
        value = hook(action.id, str(answer or ""))
    except Exception as e:  # noqa: BLE001 — a hook that breaks keeps nothing
        return "", f"its task_output hook failed: {type(e).__name__}"
    if value is None:
        return None
    value = str(value)
    if not TASK_VALUE.fullmatch(value) or ".." in value.split("/"):
        return "", "its answer holds no value a task step keeps"
    return value, ""


# --------------------------------------------------------------------------- #
#  the door
# --------------------------------------------------------------------------- #

_KIND_CHECK = {
    "folder": (os.path.isdir, "folder"),
    "file": (os.path.isfile, "file"),
    "path": (os.path.exists, "path"),
    # a file to WRITE (an export): it need not exist, its folder must
    "dest": (lambda p: os.path.isdir(os.path.dirname(p) or "."), "dest"),
}


def _check_param_paths(manifest: Any, action: Any, merged: dict[str, Any], *,
                       desk_root: Optional[str] = None, seat: str = "owner") -> str:
    """A ``kind: folder|file|path`` param that names a LOCAL path must exist
    before the program is asked for it — a player accepts any string and
    reports success, and the miss comes back as silence. URLs pass through;
    a relative name is checked as given (the program's cwd is xlii's
    instrument dir, so it would not find it either). The message carries the nearest
    name so the seat can correct a typo itself."""
    from xlii.instruments import nearest_path_hint
    from xlii.user_places import PLACES, is_place_name, place_path, user_places

    pid = f"{manifest.plugin_id}.{action.id}"
    for name, spec in (action.params or {}).items():
        # the seal first, for every string param of every card, whatever its
        # kind and whatever scheme it is wrapped in (porter W1 review, H1)
        kind = getattr(spec, "kind", "") or ""
        value = merged.get(name)
        if getattr(spec, "data", False) and _declared_data(action, name):
            # a stranger's words as data (G3 review L5): a shipped script parses
            # it and never opens it as a path — a reply that names one is text
            continue
        if kind != "number" and isinstance(value, str) and value.strip():
            sealed = _seal_refusal(value, kind, desk_root=desk_root, seat=seat)
            if sealed:
                return f"{pid}: {name}: {sealed}"
    for name, spec in (action.params or {}).items():
        kind = getattr(spec, "kind", "") or ""
        if kind not in _KIND_CHECK or name not in merged:
            continue
        value = merged[name]
        if not isinstance(value, str):
            return f"{manifest.plugin_id}.{action.id}: {name} must be a path, got {type(value).__name__}"
        if not value.strip():
            if not spec.required and spec.default == "":
                continue                      # an optional param left unset (its argv element is dropped)
            return f"{manifest.plugin_id}.{action.id}: {name} is empty"
        accept = tuple(getattr(spec, "accept", ()) or ())
        if accept and kind in ("file", "path"):
            # a program that runs what it is handed (REAPER runs a .lua / .eel / .py as a
            # ReaScript) opens only the suffixes the card names — never a URL
            if "://" in value:
                return f"{manifest.plugin_id}.{action.id}: {name}: a URL is not a file this card opens ({' '.join(accept)})"
            if not os.path.basename(value).lower().endswith(accept):
                return (f"{manifest.plugin_id}.{action.id}: {name} is not a file this card opens "
                        f"({' '.join(accept)}): {value}")
        if "://" in value and kind in ("folder", "dest"):
            return f"{manifest.plugin_id}.{action.id}: {name}: a URL is not a {kind}"
        if kind in ("folder", "path", "dest") and is_place_name(value):
            # node-network N5: a named place, not a path — "play something from
            # my music" resolves through the OS's own map; a missing place is
            # refused by name, never silence
            resolved = place_path(value)
            if resolved is None:
                have = ", ".join(r["label"] for r in user_places()) or "none found"
                return (f"{manifest.plugin_id}.{action.id}: no place named {value!r} on this box "
                        f"(places: {have}; the names are {', '.join(k for k, _, _ in PLACES)})")
            sealed = _seal_refusal(str(resolved), kind, desk_root=desk_root, seat=seat)
            if sealed:                        # a place can resolve to a folder that holds the inbox
                return f"{pid}: {name}: {sealed}"
            merged[name] = resolved
            continue
        if "://" in value:
            continue
        check, noun = _KIND_CHECK[kind]
        target = os.path.expanduser(value)
        if check(target):
            continue
        if noun == "dest":
            return (f"{manifest.plugin_id}.{action.id}: no such folder to write into: "
                    f"{os.path.dirname(target) or value}")
        what = "no such " + ("folder" if noun == "folder" else "file" if noun == "file" else "path")
        if noun != "path" and os.path.exists(target):
            what = f"not a {noun}"
        hint = nearest_path_hint(target)
        return f"{manifest.plugin_id}.{action.id}: {what}: {value}" + (f" — {hint}" if hint else "")
    # P4.1: a program on PATH writes over its input without a word; a card's
    # output is a NEW file beside an untouched input (the shipped scripts refuse
    # it by name; the door refuses it for every argv card the same way)
    transport = manifest.transport or {}
    template = [str(x) for x in (action.argv or [])]
    if str(transport.get("kind") or "").lower() != "argv" or (template and template[0] == "${" + PYTHON_VAR + "}"):
        # the found programs' door (P4.1); a shipped script card keeps its own, identical
        # rules and its own one-line reasons (xlii/instrument_scripts: dest_file, _open)
        return ""
    pid = f"{manifest.plugin_id}.{action.id}"
    sniff = str(transport.get("sniff") or "").strip().lower()
    files: list[str] = []
    folders: list[str] = []
    for n, spec in (action.params or {}).items():
        kind = getattr(spec, "kind", "") or ""
        v = merged.get(n)
        if not isinstance(v, str) or not v.strip() or "://" in v:
            continue
        p = os.path.expanduser(v)
        if kind == "file":
            files.append(p)
            if sniff and _sniff_kind(p) != sniff:
                # the program picks a decoder from the file's CONTENT (an EPS named .png
                # goes to Ghostscript): the door reads the header and admits only what the card names
                what = "a raster image (png, jpeg, gif, webp, bmp, tiff)" if sniff == "raster" else "a PDF"
                return f"{pid}: {n} is not {what} this card reads: {v}"
        elif kind == "folder":
            folders.append(p)
    for name, spec in (action.params or {}).items():
        if (getattr(spec, "kind", "") or "") != "dest" or not isinstance(merged.get(name), str):
            continue
        dest = os.path.expanduser(merged[name])
        real = os.path.realpath(dest)
        for src in files:
            if _same_file(dest, src):
                return f"{pid}: {name} is the input — a card never writes over the input; write a new file beside it"
        for folder in folders:
            if real == os.path.realpath(folder) or real.startswith(os.path.realpath(folder) + os.sep):
                return (f"{pid}: {name} is inside {os.path.basename(folder.rstrip(os.sep)) or folder}, the folder "
                        "the action reads — write it beside the folder, not in it")
        if os.path.islink(dest) or os.path.lexists(dest):
            return f"{pid}: {name} already exists, pick a new name: {merged[name]}"
    # a folder the action writes INTO (an argv element `${folder}/<prefix>`): an earlier
    # run's files there would be written over, so the folder must not hold that prefix yet
    for element in (action.argv or []):
        m = _FOLDER_PREFIX.match(str(element))
        if not m:
            continue
        name, prefix = m.group(1), m.group(2)
        folder = merged.get(name)
        if (getattr((action.params or {}).get(name), "kind", "") or "") != "folder" or not isinstance(folder, str):
            continue
        try:
            held = sorted(e for e in os.listdir(os.path.expanduser(folder)) if e.startswith(prefix))
        except OSError:
            held = []
        if held:
            return (f"{pid}: {name} already holds {held[0]}" + (f" (+{len(held) - 1})" if len(held) > 1 else "")
                    + " — a run never writes over an earlier one; pick an empty folder")
    return ""


# Any chain of protocol prefixes a player or an encoder takes before a path:
# mpv's file:// appending:// edl:// memory:// …, ffmpeg's file: cache: async:
# subfile, concat: crypto: … (``<scheme>:`` or ``<scheme>://``).
_SCHEME_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:(?://)?")
_EDL_LEN = re.compile(r"^%\d+%")                    # mpv EDL's %<length>%<name> quoting
_PLAYLIST_SUFFIXES = (".m3u", ".m3u8", ".pls", ".edl", ".cue")
_PLAYLIST_HEADS = (b"#EXTM3U", b"[playlist]", b"# mpv EDL")
_PLAYLIST_MAX = 1 << 20
_PLAYLIST_DEPTH = 3


def _unquote_all(text: str) -> str:
    from urllib.parse import unquote

    for _ in range(4):
        once = unquote(text)
        if once == text:
            break
        text = once
    return text


def _seal_candidates(text: str) -> list[str]:
    """Every local path an (already unquoted) value may make a program open:
    split on ``;`` (an edl:// list), ``|`` (a concat: list) and line breaks;
    each piece with its chain of scheme prefixes stripped one at a time (every
    step kept), an edl ``%len%`` dropped, the part before an edl ``,start,len``,
    the part after a protocol's last ``:`` option, and the part from its first
    ``/`` (``file://localhost/…``)."""
    out: list[str] = []
    for piece in re.split(r"[;|\n\r]", text):
        p = piece.strip()
        if not p or p[0] in "!#":
            continue                                   # an edl header, a comment
        forms = [p]
        for _ in range(16):
            m = _SCHEME_PREFIX.match(p)
            if not m:
                break
            p = p[m.end():]
            forms.append(p)
        more: list[str] = []
        for f in forms:
            f = _EDL_LEN.sub("", f)
            more.append(f)
            if "," in f:
                more.append(f.split(",", 1)[0])
            if ":" in f:
                more.append(f.rsplit(":", 1)[1])
            if "/" in f and not f.startswith("/"):
                more.append(f[f.index("/"):])
        out.extend(x for x in more if x)
    return list(dict.fromkeys(out))


def _seal_refusal(value: str, kind: str, *, desk_root: Optional[str] = None, seat: str = "owner",
                  depth: int = 0) -> str:
    """'' when *value* opens nothing sealed, else the refusal. porter's inbox
    and ledger, for every card and every caller (the owner's /play included):
    nothing in them is played, cut, opened or written — a file leaves only
    through the hand-off check (proposals/porter.md guards 3, 4). The value is
    URL-unquoted and read through any scheme chain, edl and concat list; a
    folder that holds the inbox is refused (a player walks it), and a playlist
    is read for its entries. A seat (any caller but the owner and the house) is
    also refused another seat's own area — ``~/.xlii/agents/<other>/`` and
    ``<any desk>/.xlii/agents/<other>/``, links resolved, and a folder that
    holds one (``seat_caps.seat_area_refusal``; W1 review L5, 2026-10-16)."""
    from pathlib import Path

    from xlii.seat_caps import porter_private, porter_quarantine, refuse_quarantine, seat_area_refusal

    inbox, ledger, _lock = porter_quarantine()
    sealed_msg = f"refused: {inbox} is porter's quarantine — nothing there is opened, listed or searched"
    marks = {str(inbox), str(ledger), os.path.realpath(inbox), os.path.realpath(ledger)}
    marks |= {m for p in porter_private() for m in (str(p), os.path.realpath(p))}
    text = _unquote_all(str(value))
    cands = _seal_candidates(text)
    for blob in [text, *cands]:
        b = os.path.expanduser(blob)
        if any(m in b for m in marks):
            return sealed_msg
    from xlii.quentin_spend import command_names_ledger, ledger_dir, ledger_refusal
    from xlii.spend_grants import command_names_grants, grants_dir, grants_refusal

    if command_names_grants(text):
        return grants_refusal(grants_dir()) or "refused: the spend grants are the owner's"
    if command_names_ledger(text):
        return ledger_refusal(ledger_dir()) or "refused: quentin's spend ledger is house-owned"
    for c in cands:
        c = os.path.expanduser(c)
        paths = [c] if os.path.isabs(c) else [os.path.join(desk_root, c)] if desk_root else []
        for path in paths:
            hit = refuse_quarantine(path) or grants_refusal(path) or ledger_refusal(path)
            if hit:
                return hit
            real = os.path.realpath(path)
            try:
                if inbox.exists() and os.path.isdir(real) and inbox.resolve().is_relative_to(Path(real)):
                    return f"refused: {path} holds porter's quarantine ({inbox}) — name a folder beside it"
            except (OSError, RuntimeError, ValueError):
                return sealed_msg
            other = seat_area_refusal(path, seat, holds=kind != "dest", desk_root=desk_root)
            if other:
                return other
            if kind != "dest" and depth < _PLAYLIST_DEPTH:
                why = _playlist_refusal(real, desk_root=desk_root, seat=seat, depth=depth)
                if why:
                    return why
    return ""


def _playlist_refusal(path: str, *, desk_root: Optional[str], seat: str, depth: int) -> str:
    """A playlist (by suffix or by its first bytes — mpv reads one by either)
    is opened by the player entry by entry: each entry passes the same seal."""
    try:
        if not os.path.isfile(path):
            return ""
        with open(path, "rb") as fh:
            head = fh.read(16)
            if not (path.lower().endswith(_PLAYLIST_SUFFIXES) or head.lstrip(b"\xef\xbb\xbf").startswith(_PLAYLIST_HEADS)):
                return ""
            data = head + fh.read(_PLAYLIST_MAX)
    except OSError:
        return ""
    base = os.path.dirname(path)
    for line in data.decode("utf-8", "replace").splitlines():
        entry = line.strip()
        if not entry or entry.startswith(("#", "[")):
            continue
        m = re.match(r"^File\d+\s*=\s*(.+)$", entry, re.I)
        if m:
            entry = m.group(1)
        elif re.match(r"^(Title|Length|NumberOfEntries|Version)\d*\s*=", entry, re.I):
            continue
        why = _seal_refusal(entry, "path", desk_root=base, seat=seat, depth=depth + 1)
        if why:
            return f"{why} (an entry of the playlist {path})"
    return ""


_FOLDER_PREFIX = re.compile(r"^\$\{(\w+)\}/([^$*/]+)$")
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "raster"), (b"\xff\xd8\xff", "raster"), (b"GIF87a", "raster"), (b"GIF89a", "raster"),
    (b"BM", "raster"), (b"II*\x00", "raster"), (b"MM\x00*", "raster"), (b"%PDF-", "pdf"),
)


def _sniff_kind(path: str) -> str:
    """``raster`` · ``pdf`` · '' from the file's first bytes — never its name."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return ""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "raster"
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return kind
    return ""


def _same_file(a: str, b: str) -> bool:
    """One file under two spellings: a relative path, a symlink, a hard link."""
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.realpath(a) == os.path.realpath(b)

_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def _check_param_numbers(manifest: Any, action: Any, merged: dict[str, Any]) -> str:
    """A ``kind: number`` param is placed raw in the program's language, so it
    must BE a number — anything else is refused before it is sent."""
    for name, spec in (action.params or {}).items():
        if (getattr(spec, "kind", "") or "") != "number" or name not in merged:
            continue
        value = merged[name]
        if (not getattr(spec, "required", False) and spec.default == "" and isinstance(value, str)
                and not value.strip()):
            continue              # an optional number left unset is left out of the argv (_drop_unset)
        if isinstance(value, bool) or not _NUMBER.match(str(value).strip()):
            return f"{manifest.plugin_id}.{action.id}: {name} must be a number, got {value!r}"
        merged[name] = str(value).strip()
        # P4.1: a program on PATH has no pixel or page cap of its own; the card's
        # transport names a ceiling per number (`limits: {width: 16000, dpi: 600}`)
        limits = (manifest.transport or {}).get("limits")
        cap = limits.get(name) if isinstance(limits, dict) else None
        try:
            if cap is not None and float(merged[name]) > float(cap):
                return f"{manifest.plugin_id}.{action.id}: {name} is at most {cap}, got {merged[name]}"
        except (TypeError, ValueError):
            pass
    return ""


def _scheme_escape(values: dict[str, Any], action: Any) -> dict[str, Any]:
    """Script-Fu: every non-number value becomes the inside of a Scheme
    string literal (backslash and quote escaped), so a path with a quote in
    it stays a path and never becomes code."""
    numbers = {n for n, spec in (action.params or {}).items() if (getattr(spec, "kind", "") or "") == "number"}
    out: dict[str, Any] = {}
    for k, v in values.items():
        if k in numbers:
            out[k] = v
        else:
            out[k] = str(v).replace("\\", "\\\\").replace('"', '\\"')
    return out


_SCRIPT_MODULE = re.compile(r"^xlii\.instrument_scripts\.[a-z][a-z0-9_]{0,40}$")
NO_SEAT = "house"          # ${XLII_SEAT} when no seat is named: never the owner


def _script_check(action: Any, params: dict[str, Any]) -> str:
    """A shipped script's own check of a step's params (its ``check_params``,
    e.g. transmission's magnet rule), '' when it has none or they pass."""
    check = _script_hook(action, "check_params")
    return str(check(action.id, dict(params)) or "") if check else ""


def play_line(instrument: str, action: Any, params: dict[str, Any]) -> tuple[str, str]:
    """``(line, '')`` — the exact ``/play`` line for one step, built only from
    the action's declared params as ``resolve_params`` reads them (an unknown
    key never reaches it), checked by the card's own script and shell-quoted —
    or ``('', why)``."""
    given = {k: v for k, v in (params or {}).items() if k in (action.params or {}) and v not in (None, "")}
    merged, errors = action.resolve_params(given)
    if errors:
        return "", "; ".join(errors)
    why = _script_check(action, given)
    if why:
        return "", why
    return format_play_line(instrument, [(action.id, {k: merged[k] for k in action.params if k in given})]), ""


def _script_hook(action: Any, name: str) -> Any:
    argv = [str(a) for a in (action.argv or [])]
    if len(argv) < 3 or argv[0] != "${" + PYTHON_VAR + "}" or argv[1] != "-m" or not _SCRIPT_MODULE.match(argv[2]):
        return None
    try:
        import importlib

        hook = getattr(importlib.import_module(argv[2]), name, None)
    except Exception:  # noqa: BLE001 — no hook
        return None
    return hook if callable(hook) else None


def owner_line_steps(line: str) -> list[str]:
    """``card.action`` for each plan step a ``/play`` line names — the
    owner's line: a task's slash step that would run one asks the owner every
    time, even under ``--yes`` (grok-film G1 review L5). [] for any other line."""
    text = str(line or "").strip()
    if not text.startswith("/play "):
        return []
    try:
        instrument, steps = parse_play_line(text[len("/play "):])
        from xlii.plugin import Plugin

        manifest = Plugin(id=instrument).manifest()
    except Exception:  # noqa: BLE001 — a line that does not parse runs nothing (/play refuses it)
        return []
    if manifest is None or not manifest.is_instrument:
        return []
    out = []
    for action_id, _params in steps:
        action = manifest.get_action(action_id)
        if action is not None and manifest.needs_plan(action):
            out.append(f"{instrument}.{action_id}")
    return out


def paid_play_steps(line: str) -> list[str]:
    """``card.action`` for every step in a ``/play`` line that spends on the
    owner's key: either a plan step (:func:`owner_line_steps`, i.e.
    ``manifest.needs_plan(action)``) or a metered spending action
    (:func:`spending_action`, e.g. ``gemini-sandbox exec`` / ``ground``)."""
    text = str(line or "").strip()
    if not text.startswith("/play "):
        return []
    try:
        instrument, steps = parse_play_line(text[len("/play "):])
        from xlii.plugin import Plugin

        manifest = Plugin(id=instrument).manifest()
    except Exception:  # noqa: BLE001 — a line that does not parse runs nothing
        return []
    if manifest is None or not manifest.is_instrument:
        return []
    out: list[str] = []
    for action_id, _params in steps:
        action = manifest.get_action(action_id)
        if action is not None and (manifest.needs_plan(action) or spending_action(manifest, action)):
            out.append(f"{instrument}.{action_id}")
    return out


def single_plan_refusal(instrument: str, manifest: Any, steps: "list[tuple[str, Any]]") -> str:
    """'' unless a line puts a previewed plan step beside another step. A
    card whose script renders a preview for its plan action (``preview_line``:
    a paid render, an intake) takes that step ALONE on its line — the face
    shows a preview only for a line of one step, and the owner approves what
    the preview showed (grok-film G1 review H1: one render per line)."""
    for action_id, _params in steps:
        action = manifest.get_action(action_id)
        if action is None or not manifest.needs_plan(action) or _script_hook(action, "preview_line") is None:
            continue
        if len(steps) > 1:
            return (f"{instrument}.{action_id} goes alone on its line — one {action_id} per line, so its preview "
                    "(what it spends or brings in) shows before the owner's approve")
    return ""


def proposal_preview(line: str) -> str:
    """What a proposed ``/play`` line brings in, rendered by the card's own
    script (its ``preview_line``) from the line alone — the face shows it under
    the line, so the owner approves facts code read, never a seat's words.
    '' when the card has no preview or the line is not one step. A coding
    router line (``/seat edit <seat> --router…``, a conductor's proposal) is
    previewed by the router: the settings as they are → as the line leaves
    them (proposals/coding-router.md R3)."""
    text = str(line or "").strip()
    if text.startswith("/seat rerun "):
        try:
            from xlii.harness_grants import rerun_preview

            return rerun_preview(text)     # a refused build's rerun, with the harness grant asked
        except Exception:  # noqa: BLE001 — a preview that cannot be read is not shown
            return ""
    if text.startswith("/seat edit "):
        try:
            from xlii.coding_router import line_preview

            return line_preview(text)
        except Exception:  # noqa: BLE001 — a preview that cannot be read is not shown
            return ""
    if not text.startswith("/play "):
        return ""
    try:
        instrument, steps = parse_play_line(text[len("/play "):])
        if len(steps) != 1:
            return ""
        from xlii.plugin import Plugin

        manifest = Plugin(id=instrument).manifest()
        action = manifest.get_action(steps[0][0]) if manifest is not None else None
        hook = _script_hook(action, "preview_line") if action is not None else None
        return str(hook(action.id, dict(steps[0][1])) or "") if hook else ""
    except Exception:  # noqa: BLE001 — a preview that cannot be read is not shown
        return ""


def plan_refusal(instrument: str, manifest: Any, action: Any, params: dict[str, Any]) -> str:
    """'' when *action* may run outside the owner's ``/play``; else the line
    every other door answers with — a plan action is the owner's line."""
    if not manifest.needs_plan(action):
        return ""
    line, why = play_line(instrument, action, params)
    if line:
        return f"{instrument}.{action.id} is the owner's line: {line}"
    return f"{instrument}.{action.id} is the owner's line (/play {instrument} {action.id} …), and these params are refused: {why}"


def run_instrument_action(manifest: Any, action: Any, params: dict[str, Any], *,
                          env: Optional[dict[str, str]] = None,
                          timeout: float = 30.0,
                          desk: Optional[str] = None,
                          seat: str = "",
                          owner_approved: bool = False,
                          attach_only: bool = False) -> tuple[int, str, str]:
    """Play one action. Returns ``(code, body, err)`` like the HTTP path so the
    plugin's output modes apply unchanged. *desk* is the project root the
    action plays from (relative ``kind`` paths, ``save:`` destinations);
    *seat* names who is playing (``${XLII_SEAT}`` in a card; ``owner`` only
    when a caller says so — a missing seat is :data:`NO_SEAT`, never the owner;
    for the door's path checks a missing seat is ``seat_caps.UNNAMED_SEAT``,
    sealed — the job runner passes ``NO_SEAT`` by name).

    A plan action (``manifest.needs_plan``) runs only with *owner_approved*,
    which only the owner's ``/play`` sets (typed, or a proposal approved on the
    face, which arrives as that line); every other door gets the line back.

    ``attach_only`` is a look (a durable job's wait step, J5): an observe
    action only, played on a player that is already running — never a launch,
    a detached program or a save."""
    from xlii.plugin_manifest import RISK_CAPTURE, RISK_OBSERVE, TRUST_ALWAYS_CONFIRM

    if attach_only:
        if (action.risk or manifest.risk or "").lower() != RISK_OBSERVE or manifest.needs_plan(action):
            return 1, "", f"{manifest.plugin_id}.{action.id} is not an observe action; a look only reads"
        if getattr(action, "detach", False) or getattr(action, "save", None):
            return 1, "", f"{manifest.plugin_id}.{action.id} opens or writes; a look only reads"

    dark = dark_refusal(manifest, action)
    if dark:
        return 1, "", dark
    if not owner_approved:
        refusal = plan_refusal(manifest.plugin_id, manifest, action, params or {})
        if refusal:
            return 1, "", refusal
    risk = (action.risk or manifest.risk or "").lower()
    if risk == RISK_CAPTURE and manifest.trust != TRUST_ALWAYS_CONFIRM:
        return 1, "", (f"{manifest.plugin_id}.{action.id} is capture-class; its card must be "
                       "trust: always-confirm before it can run")
    if getattr(action, "timeout", 0):
        # the card's own wait (a folder of tag edits) — never shorter than the caller's
        timeout = max(float(timeout), float(action.timeout))
    merged, errors = action.resolve_params(params or {})
    if errors:
        return 1, "", "; ".join(errors)
    # resolve_params string-coerces scalars for query strings; an instrument
    # wants a number to stay a number (mpv's volume) — keep the caller's type
    # for the values it passed as numbers/bools.
    for k, v in (params or {}).items():
        if k in merged and isinstance(v, (int, float, bool)) and not isinstance(v, str):
            merged[k] = v
    desk_root = _desk_root(desk)
    _absolutize_paths(action, merged, desk_root)
    _make_own_folders(action, merged, desk_root, seat)
    # a caller that names no seat is sealed (UNNAMED_SEAT: no area of its own) — the
    # house and the owner are named by their callers; ${XLII_SEAT} still reads house
    from xlii.seat_caps import UNNAMED_SEAT

    bad_path = _check_param_paths(manifest, action, merged, desk_root=desk_root, seat=seat or UNNAMED_SEAT)
    if bad_path:
        return 1, "", bad_path
    bad_number = _check_param_numbers(manifest, action, merged)
    if bad_number:
        return 1, "", bad_number
    values = {**merged, DESK_VAR: desk_root, SEAT_VAR: (seat or NO_SEAT), PYTHON_VAR: sys.executable}
    transport = manifest.transport or {}
    kind = str(transport.get("kind") or "").lower()
    protocol = str(transport.get("protocol") or "").lower()
    if protocol in _FRAMED:
        return 1, "", f"{manifest.plugin_id}: the {protocol} protocol lands in P2 — not played yet"
    if kind == "argv":
        return _run_argv(manifest, action, values, env=env, timeout=timeout)
    if kind in ("ipc-socket", "tcp"):
        if action.save and kind == "ipc-socket":
            try:
                sess = (_peek_session(manifest, kind) if attach_only else ensure_session(manifest, kind, env))
            except InstrumentError as e:
                return 1, "", str(e)
            return _run_save(manifest, action, sess, values, desk_root=desk_root, timeout=timeout)
        if protocol == FREECAD_LIVE:
            from xlii.instrument_scripts.freecad_live import check_params as _freecad_check

            why = _freecad_check(action.id, merged)
            if why:
                return 1, "", why
        payload = substitute(action.send, _scheme_escape(values, action) if protocol == SCRIPT_FU else values)
        missing = _unfilled(action.send, values)
        if missing:
            return 1, "", f"{manifest.plugin_id}.{action.id}: missing params: {', '.join(missing)}"
        try:
            sess = (_peek_session(manifest, kind) if attach_only else ensure_session(manifest, kind, env))
        except InstrumentError as e:
            return 1, "", str(e)
        if kind == "ipc-socket":
            if not isinstance(payload, dict):
                return 1, "", f"{manifest.plugin_id}.{action.id}: an ipc-socket send is a JSON object"
            result = _send_json_line(sess, payload, timeout)
        elif protocol == SCRIPT_FU:
            result = _send_script_fu(sess, str(payload), timeout)
        elif protocol == FREECAD_LIVE:
            if not isinstance(payload, dict):
                return 1, "", f"{manifest.plugin_id}.{action.id}: freecad send is a JSON object"
            result = _send_freecad(sess, payload, timeout)
        else:
            result = _send_tcp_line(sess, str(payload), timeout)
        if result[0] == 0 and risk != RISK_OBSERVE:
            # close_all's reading when the door cannot say whether it plays
            sess.pause_run = sess.pause_run + 1 if action.id == "pause" else 0
            sess.played, sess.last_verb = True, action.id
        return result
    return 1, "", f"{manifest.plugin_id}: transport {kind or '?'} lands in P2 — not played yet"


# --------------------------------------------------------------------------- #
#  a plan as one line — /play <instrument> <step> [k=v …] ; <step> …
# --------------------------------------------------------------------------- #

_PLAY_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def format_play_line(instrument: str, steps: list[tuple[str, dict[str, Any]]]) -> str:
    """The exact line a proposal shows and the owner's approve runs:
    ``/play gimp auto-levels ; crop-selection ; export path=/home/me/out.jpg``.
    Values are shell-quoted so a space or a ``;`` stays inside its value."""
    import shlex

    parts = []
    for action, params in steps:
        bits = [action] + [f"{k}={shlex.quote(str(v))}" for k, v in (params or {}).items()]
        parts.append(" ".join(bits))
    return f"/play {instrument} " + " ; ".join(parts)


def parse_play_line(rest: str) -> tuple[str, list[tuple[str, dict[str, str]]]]:
    """``<instrument> <step> [k=v …] ; <step> …`` (the text after ``/play``)
    → ``(instrument, [(action, params), …])``. Raises ValueError with the
    usage when it does not parse."""
    import shlex

    try:
        tokens = shlex.split(rest)
    except ValueError as e:
        raise ValueError(f"/play: {e}") from e
    if len(tokens) < 2:
        raise ValueError("usage: /play <instrument> <action> [k=v …] ; <action> [k=v …] …")
    instrument, tokens = tokens[0], tokens[1:]
    if not _PLAY_ID.match(instrument):
        raise ValueError(f"/play: not an instrument name: {instrument!r}")
    steps: list[tuple[str, dict[str, str]]] = []
    current: list[str] = []
    for tok in tokens + [";"]:
        if tok == ";":
            if current:
                action, params = current[0], {}
                for kv in current[1:]:
                    if "=" not in kv:
                        raise ValueError(f"/play: {kv!r} is not key=value (in step {action!r})")
                    k, v = kv.split("=", 1)
                    params[k.strip()] = v
                steps.append((action, params))
                current = []
            continue
        current.append(tok)
    if not steps:
        raise ValueError("usage: /play <instrument> <action> [k=v …] ; <action> [k=v …] …")
    return instrument, steps
