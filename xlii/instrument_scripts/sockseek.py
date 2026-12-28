"""The ``sockseek`` card's verbs: porter's Soulseek client (proposals/porter.md W3).

``python -m xlii.instrument_scripts.sockseek <verb> [args]`` drives the
owner's ``sockseek`` (https://github.com/fiso64/sockseek, formerly sldl /
slsk-batchdl), a one-shot command-line Soulseek downloader:

* ``search --query <text> [--limit 20]`` — a look: sockseek prints the
  network's answers as JSON and downloads nothing; the media ones become
  ``r1``…``rN`` of one search (``s<n>``, the same r-id space and the same
  ledger-pinned results file as prowlarr's — a new search of either replaces
  the other's), printed ``r1 · <filename> · 9.2 MB · 320 kbps · 4:12 · <user>``.
* ``get --result <rN> [--search <sN>] --by owner [--for <seat>]`` — the
  owner's approve: exactly that file from that user, into a fresh quarantine
  folder ``inbox/<id>/``, in the background (a detached supervisor, below).
* ``status [--id <id>] [--wait]`` — ``running|done|failed`` first, then the
  figures; ``--wait`` is the fetch-for-soulseek job's poll (exit 75 while
  running).
* ``cancel --id <id>`` — stops a running get; what arrived stays in the inbox.
* ``handoff --id <id> --to <seat> --by owner|job`` — W1's guard-4 check and
  copy over the get's inbox folder.

**sockseek's CLI, pinned 2026-10-17** from its README and source at commit
ff9a3acf (master, 2026-10-15,
https://github.com/fiso64/sockseek/blob/ff9a3acfbe37f6089a81145874ecb1aed412e3ce/README.md):

* ``--print json-all`` "Print json of all results in sorted order" — search
  only, nothing downloaded (``Sockseek.Cli/Utilities/JsonPrinter.cs``,
  ``PrintTrackResultJson``): one line, an array of
  ``{"User": {"Username", "UploadSpeed", "HasFreeUploadSlot"}, "File":
  {"Filename", "Size", "Length", "Bitrate", "SampleRate", "BitDepth"}}`` —
  ``Filename`` is the peer's full share path (backslashes), ``Size`` bytes,
  ``Length`` seconds, ``Bitrate`` kbps; an empty search prints ``[]``. With
  ``--song`` a string input is a song search; ``--input-type string`` keeps a
  query that looks like a link a search.
* A direct download is a Soulseek link, ``slsk://<user>/<path with />``
  (``Printing.PrintLink``); ``Extractors/Soulseek.cs`` URL-decodes it, takes
  the user up to the first ``/`` and turns the other ``/`` into ``\\``; a
  path not ending in ``/`` is one file. ``--output-dir`` is the download
  directory; a file is written with a temporary ``.incomplete`` extension
  until it is whole.
* ``--config <path>`` "Set config file location": an explicit path is the
  only config read (``ConfigManager.ExtractConfigPath``; the owner's
  ``~/.config/sockseek/sockseek.conf`` is never read then). Its syntax is
  ``key = value`` lines, ``#`` comments, a value in double quotes kept as is
  (the first ``=`` splits, so a password may hold one); keys are the long
  option names (``username``, ``password``, ``listen-port`` …).
* ``--user``/``--pass`` exist; never used here — argv is visible in ``ps``.
* ``--listen-port <port>`` (default 49998) / ``--no-listen``;
  ``--shared-files`` / ``--shared-folders`` (default 0) are the counts it
  reports, and the README says "Sockseek does not share your music folders
  yet" — ``SoulseekClientManager.CreateClientOptions`` sets only a user-info
  resolver (no browse or upload resolver).
* ``--no-write-index``, ``--no-progress``, ``--search-timeout <ms>``
  (default 5000), ``--max-stale-time <ms>`` (default 30000).
* Exit codes (``Program.CliExitCode``): 0 success, 1 work failed, 2 usage
  error, 130 cancelled.
* The login is logged by name only ("Logging in as <user>..",
  ``SoulseekClientManager.LoginInternalAsync``); the password is written to
  no log or file; a log file exists only with ``--log-file``. "Soulseek
  server kicked this client, probably because the same account logged in
  elsewhere" — one account cannot be in Nicotine+ and sockseek at once.
* ``sockseek daemon`` (an HTTP/SignalR API on 127.0.0.1:5030) is NOT used:
  it would hold the login for its whole life and answer any local process.

**The long download** is a detached supervisor, not the daemon: ``get``
writes the run's status and its 0600 config, then starts
``supervise --inbox <id>`` in its own session (stdio on /dev/null, not
waited on) and answers "started". The supervisor runs sockseek as its child
(same process group; ``PR_SET_PDEATHSIG`` so the child dies with it), and
every tick re-reads the bytes on disk against the search's size and
``porter_gb_per_add`` (over either: stopped, failed by name), checks the
inbox folder is still there (porter's area cleaned: sockseek is killed), and
writes ``status.json``. ``status`` reads it; a supervisor that died is found
there by its pid and kernel start time, its child killed, the config
removed, the get failed by name — nothing is orphaned (every search, get
and bare ``status`` reads every get, so a dead one's config never waits for
someone to look). ``cancel`` sends the group SIGTERM.

**One run at a time** (review M3): porter has one Soulseek account, and a
second login logs the first out; runs would share the listen port too. A
search holds ``soulseek/run.lock`` (``flock``) while it runs and a get's
supervisor for the whole get (``get`` takes it and hands the descriptor
over); while it is held, ``search`` and ``get`` refuse by name — no queue.

**Credentials**: Soulseek has no sign-up — the first login with a name
makes the account. The name is ``porter`` (the owner's call 2026-10-17)
unless the vault holds ``SOULSEEK_USER``; the password is minted once and
kept in the vault (ns ``soulseek``, ``SOULSEEK_PASSWORD``) before the first
login. Both are read in this process and written only into
``~/.xlii/agents/porter/soulseek/<run>/sockseek.conf`` (the folder 0700, the
file created ``O_EXCL|O_NOFOLLOW`` at 0600, under the area's own
descriptor), which is removed when the run ends — in ``finally``, on
SIGTERM, and by ``status`` / the next search when a run died. sockseek runs
with an env of PATH, the locale and a HOME of its own
(``…/soulseek/home/``), so it reads and writes nothing of the owner's.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import io
import json
import math
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path
from typing import Any, Optional, Sequence
from urllib.parse import quote

from xlii.instrument_scripts import Parser, Refusal, play
from xlii.instrument_scripts import prowlarr as pw
from xlii.instrument_scripts import transmission as tx

__all__ = ["CONF_NAME", "FETCH_TASK", "MEDIA_SUFFIXES", "PROGRAM", "check_params", "conf_text", "credentials",
           "main", "preview_line", "read_results", "slsk_link", "soulseek_dir"]

PROGRAM = "sockseek"
VAULT_NS = "soulseek"
USER_VAR = "SOULSEEK_USER"
PASSWORD_VAR = "SOULSEEK_PASSWORD"
DEFAULT_USER = "porter"               # the owner's call 2026-10-17: Soulseek has no sign-up — a first login owns a name
LOGIN_LOCK = "login.lock"
SOURCE = "soulseek"
FETCH_TASK = "fetch-for-soulseek"     # the stock durable task a get for=<seat> posts
SUB = "soulseek"                      # porter's area: one folder per run, sockseek's own HOME
HOME_SUB = "home"
CONF_NAME = "sockseek.conf"
STATUS_NAME = "status.json"
CANCEL_NAME = "cancel"
CLAIM_NAME = "supervised"            # O_EXCL: one supervisor per get, or the sweep that failed it
LOCK_NAME = "run.lock"               # one Soulseek run at a time on porter's one account
SEARCH_TIMEOUT_S = 75.0               # the login, sockseek's own 5 s search, the answer
MAX_OUTPUT = 16 * 1024 * 1024
MAX_STATUS = 256 * 1024
MAX_ITEMS = 5000                      # answers read from one search
LIMIT_DEFAULT, LIMIT_MAX = 20, 50
USER_MAX, PATH_MAX = 100, 1024
RUN_MAX_S = 2 * 24 * 3600             # a get runs two days at most (fetch-for's `for`)
START_GRACE_S = 60                    # a get whose supervisor never reported is failed after this
TICK_S = 0.25
STATUS_EVERY_S = 1.0
KILL_WAIT_S = 5.0
WALK_MAX = 2000
RETRY_EVERY_S = 60
EX_TEMPFAIL = 75
_EXIT: list[int] = []
_SECRETS: set[str] = set()
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
_SEARCH_DIR = re.compile(r"^search-([1-9][0-9]{0,9})-([0-9]{1,20})-[0-9a-f]{8}$")   # pid, its start time

# What a search shows: the hand-off allowlist's audio, video and books — the
# rest (images, text, anything else) is counted, never listed.
MEDIA_SUFFIXES = frozenset(s for s, kind in tx.HANDOFF_ALLOW.items()
                           if kind not in ("png", "jpeg", "gif", "webp", "text"))


# --------------------------------------------------------------------------- #
#  the login, the scrub, the owner's settings
# --------------------------------------------------------------------------- #

def credentials() -> tuple[str, str]:
    """The Soulseek login, read in this process — never from argv or the
    environment. Soulseek has no sign-up: the first login with a name makes
    the account and that password owns it. So the user is the vault's
    ``SOULSEEK_USER`` or ``porter``, and a missing password is minted once
    and kept in the vault (ns ``soulseek``) before any login uses it. The
    password is always scrubbed; the user name only when the owner stored
    one (``porter`` is a public word, and every Soulseek peer sees the name).
    The password is '' when the vault cannot keep one."""
    try:
        from xlii.vault import Vault

        slot = Vault.unlock(create_if_missing=False).get(VAULT_NS)
    except Exception:  # noqa: BLE001 — no vault yet: the mint below makes it
        slot = {}
    user = str(slot.get(USER_VAR, "") or "") or DEFAULT_USER
    password = str(slot.get(PASSWORD_VAR, "") or "") or _mint_password()
    _remember(password)
    if user != DEFAULT_USER:
        _remember(user)
    return user, password


def _mint_password() -> str:
    """porter's own Soulseek password, made once: under ``login.lock`` the
    vault is read again (a run racing this one may have minted it) and a new
    one is stored only when it still holds none. '' when the vault cannot
    keep it — a password never kept would lock porter out of its own name."""
    import secrets

    try:
        base = _soulseek_fd()
    except (OSError, Refusal):
        return ""
    try:
        fd = os.open(LOGIN_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=base)
    except OSError:
        return ""
    finally:
        os.close(base)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        from xlii.vault import Vault

        vault = Vault.unlock(create_if_missing=True)
        kept = str(vault.get(VAULT_NS).get(PASSWORD_VAR, "") or "")
        if kept:
            return kept
        minted = secrets.token_urlsafe(24)
        vault.set(VAULT_NS, PASSWORD_VAR, minted)
        return minted if Vault.unlock(create_if_missing=False).get(VAULT_NS).get(PASSWORD_VAR) == minted else ""
    except Exception:  # noqa: BLE001 — a sealed or unreadable vault: the refusal says so
        return ""
    finally:
        os.close(fd)


def _remember(*values: str) -> None:
    for v in values:
        if v and len(v) >= 4:
            _SECRETS.add(v)


def login_problem(user: str, password: str) -> str:
    """'' for a login the run config can carry, else why (never the login)."""
    if not user or not password:
        return ("no Soulseek password: the vault could not keep the one porter makes for itself — check "
                f"`xlii auth list`, or store one with `xlii auth set {VAULT_NS} {PASSWORD_VAR}`")
    for what, v in (("user name", user), ("password", password)):
        if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in v):
            return (f"the Soulseek {what} in the vault holds a control character or a line break — store it again "
                    f"with `xlii auth set {VAULT_NS} {USER_VAR if what == 'user name' else PASSWORD_VAR}`")
    return ""


def scrub(text: str) -> str:
    """*text* without the Soulseek login (as stored, and ``repr``-escaped)."""
    for s in sorted(_SECRETS, key=len, reverse=True):
        for form in {s, repr(s)[1:-1]}:
            if len(form) >= 4:
                text = text.replace(form, "[secret]")
    return tx.scrub(text)


def listen_port() -> int:
    """``soulseek_listen_port`` from the GLOBAL config (no seat writes it):
    the port sockseek listens on for peers during a run; 0 = no listener."""
    import warnings

    from xlii.config import GlobalConfig, global_config_dir

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            cfg = GlobalConfig.load(global_config_dir() / "config.json")
        v = getattr(cfg, "soulseek_listen_port", 49998)
    except Exception:  # noqa: BLE001 — an unreadable config means the default
        v = 49998
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 65535:
        return 49998
    return v


def conf_text(user: str, password: str, port: int) -> str:
    """The run config: the login (each value quoted — sockseek keeps a quoted
    value as is), the listen port, nothing shared, no index written."""
    why = login_problem(user, password)
    if why:
        raise Refusal(why)
    lines = ["# written by xlii's porter for ONE run; removed when the run ends",
             f'username = "{user}"', f'password = "{password}"']
    lines.append(f"listen-port = {port}" if port else "no-listen = true")
    lines += ["shared-files = 0", "shared-folders = 0", "no-write-index = true", ""]
    return "\n".join(lines)


def program() -> str:
    exe = shutil.which(PROGRAM)
    if not exe:
        raise Refusal("sockseek is not on PATH — install its release binary (docs/HOWTO.md, Porter's Soulseek)")
    return exe


# --------------------------------------------------------------------------- #
#  porter's Soulseek folder — under the area's own descriptor, never a link
# --------------------------------------------------------------------------- #

def soulseek_dir() -> Path:
    return tx.porter_area() / SUB


def _sub_fd(parent: int, name: str, *, create: bool, where: str) -> int:
    if create:
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, 0o700, dir_fd=parent)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    except FileNotFoundError:
        raise
    except OSError:
        raise Refusal(f"refused: {where} is a link or not a folder — porter never writes or reads through one") from None
    if create:
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o700)
    return fd


def _soulseek_fd(*, create: bool = True) -> int:
    top = tx.area_dir_fd(create=create)
    try:
        return _sub_fd(top, SUB, create=create, where=str(soulseek_dir()))
    finally:
        os.close(top)


def _run_fd(name: str, *, create: bool = False) -> int:
    base = _soulseek_fd(create=create)
    try:
        return _sub_fd(base, name, create=create, where=str(soulseek_dir() / name))
    finally:
        os.close(base)


def _write_new_file(dir_fd: int, name: str, data: bytes) -> None:
    """A NEW 0600 file: ``O_EXCL|O_NOFOLLOW`` under the folder's descriptor."""
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_json(dir_fd: int, name: str, doc: dict[str, Any]) -> None:
    tmp = f".{name}.{os.getpid()}.{secrets.token_hex(4)}.part"
    _write_new_file(dir_fd, tmp, json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    try:
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dir_fd)
        raise


def _read_json(dir_fd: int, name: str) -> dict[str, Any]:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise Refusal(f"porter's {name} is not a plain file")
        data = fh.read(MAX_STATUS + 1)
    if len(data) > MAX_STATUS:
        raise Refusal(f"porter's {name} is too large")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Refusal(f"porter's {name} does not read") from None
    if not isinstance(doc, dict):
        raise Refusal(f"porter's {name} does not read")
    return doc


def _unlink(dir_fd: int, name: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(name, dir_fd=dir_fd)


def _child_env() -> dict[str, str]:
    """sockseek's env: PATH, the locale and a HOME of its own (persistent, so
    .NET's single-file cache survives) — nothing of the owner's or xlii's."""
    base = _soulseek_fd()
    try:
        home_fd = _sub_fd(base, HOME_SUB, create=True, where=str(soulseek_dir() / HOME_SUB))
        os.close(home_fd)
    finally:
        os.close(base)
    home = soulseek_dir() / HOME_SUB
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home),
           "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local" / "share"),
           "XDG_CACHE_HOME": str(home / ".cache"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "NO_COLOR": "1",
           "TERM": "dumb"}
    for k in ("LANG", "LC_ALL", "LC_CTYPE"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


# --------------------------------------------------------------------------- #
#  processes: one start time names one process; a group is stopped whole
# --------------------------------------------------------------------------- #

def _proc_stat(pid: int) -> Optional[list[str]]:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    try:
        return raw.rsplit(")", 1)[1].split()
    except IndexError:
        return None


def proc_start(pid: int) -> Optional[str]:
    """The kernel's start time of *pid* (/proc stat field 22)."""
    st = _proc_stat(pid)
    return st[19] if st and len(st) > 19 else None


def alive(pid: Any, start: Any) -> bool:
    """Is *pid* still the very process that started at *start* (a zombie is
    not alive; a recycled pid is not it)?"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    st = _proc_stat(pid)
    if st is None:
        return start is None
    if st[0] in ("Z", "X"):
        return False
    return start is None or st[19] == str(start)


def _stop(proc: subprocess.Popen) -> Optional[int]:
    """SIGTERM, then SIGKILL after :data:`KILL_WAIT_S`; the exit code."""
    if proc.poll() is not None:
        return proc.returncode
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        return proc.wait(KILL_WAIT_S)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            return proc.wait(KILL_WAIT_S)
    return proc.returncode


def _die_with_parent(parent: int):
    """sockseek's preexec: Linux's PR_SET_PDEATHSIG (SIGKILL when the
    supervisor dies), and out at once if it already has."""
    def pre() -> None:
        with contextlib.suppress(Exception):
            import ctypes

            ctypes.CDLL(None, use_errno=True).prctl(1, int(signal.SIGKILL), 0, 0, 0)
        if os.getppid() != parent:
            os._exit(1)
    return pre


class _Stopped(Refusal):
    """A signal ended the run (SIGTERM, SIGHUP, SIGINT)."""


@contextlib.contextmanager
def _signals_raise():
    """While a verb holds a run config: SIGTERM / SIGHUP / SIGINT end it
    through its ``finally`` (the config removed), never mid-air."""
    def handler(signum, _frame):
        raise _Stopped(f"stopped by {signal.Signals(signum).name} — the run config is removed")

    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        for s in old:
            signal.signal(s, handler)
    except ValueError:                      # not the main thread: the caller's own handling stands
        old = {}
    try:
        yield
    finally:
        for s, h in old.items():
            with contextlib.suppress(ValueError, TypeError):
                signal.signal(s, h)


# --------------------------------------------------------------------------- #
#  search
# --------------------------------------------------------------------------- #

def _count(v: Any) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > 10**15:
        return None
    return int(v)


def _odd(text: str) -> bool:
    """A control, format, separator or lone-surrogate character (``Cs``: a
    JSON ``\\ud800`` would not encode as UTF-8)."""
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def _basename(path: str) -> str:
    return path.rsplit("\\", 1)[-1]


def path_problem(path: str) -> bool:
    """A share path no single-file link may carry (W3 review H1): sockseek
    reads a link ending in ``/`` as a FOLDER (``Extractors/Soulseek.cs``,
    an album job whose peer-given relpaths it joins), so a path that ends in
    ``\\`` or ``/``, holds a ``/``, or has an empty, ``.`` or ``..`` part
    is never an r-id."""
    if not path or path.endswith(("\\", "/")) or "/" in path or _odd(path):
        return True
    return any(part in ("", ".", "..") for part in path.split("\\"))


def read_results(text: str) -> tuple[list[dict[str, Any]], int, int]:
    """``(media results, left out as not audio/video/book, left out as not
    nameable)`` from sockseek's ``--print json-all`` output — the last line
    that reads as a JSON array. A result is kept by its user, its full share
    path and its size (the get's key); one whose user or path a ``slsk://``
    link cannot carry (a ``/`` in the user, a ``/`` or a control character in
    the path, too long) is counted, never listed."""
    doc: Any = None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("["):
            try:
                doc = json.loads(line)
                break
            except (ValueError, RecursionError):
                continue
    if not isinstance(doc, list):
        raise Refusal("sockseek printed no results list")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    not_media = unnamed = 0
    for item in doc[:MAX_ITEMS]:
        u = item.get("User") if isinstance(item, dict) else None
        f = item.get("File") if isinstance(item, dict) else None
        if not isinstance(u, dict) or not isinstance(f, dict):
            unnamed += 1
            continue
        user, path, size = str(u.get("Username") or ""), str(f.get("Filename") or ""), _count(f.get("Size"))
        if (not user or size is None or size == 0 or len(user) > USER_MAX or len(path) > PATH_MAX
                or "/" in user or _odd(user) or path_problem(path)):
            unnamed += 1
            continue
        base = _basename(path)
        if os.path.splitext(base)[1].lower() not in MEDIA_SUFFIXES:
            not_media += 1
            continue
        key = (user, path, size)
        if key in seen:
            continue
        seen.add(key)
        speed = u.get("UploadSpeed")
        out.append({"user": user, "path": path, "size": size, "name": pw.shown_title(base),
                    "who": pw.shown_title(user, 60), "bitrate": _count(f.get("Bitrate")),
                    "length": _count(f.get("Length")), "free_slot": u.get("HasFreeUploadSlot") is True,
                    "speed": round(float(speed), 3) if isinstance(speed, (int, float)) and math.isfinite(speed)
                    and not isinstance(speed, bool) else None})
    return out, not_media + max(len(doc) - MAX_ITEMS, 0), unnamed


def _duration(sec: Any) -> str:
    if not isinstance(sec, int):
        return "length ?"
    h, rem = divmod(sec, 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60}:{rem % 60:02d}"


def result_line(r: dict[str, Any]) -> str:
    """One result as the brain reads it — the filename alone (never its
    folders), size, bitrate, length, the user; links already stripped."""
    rate = f"{r['bitrate']} kbps" if isinstance(r.get("bitrate"), int) else "bitrate ?"
    return f"{r['rid']} · {r['name']} · {tx.human_size(r['size'])} · {rate} · {_duration(r.get('length'))} · {r['who']}"


def render(doc: dict[str, Any], *, not_media: int = 0, unnamed: int = 0, asked: int = 0) -> str:
    n = len(doc["results"])
    head = (f"search {doc['search']} · {tx.clean(doc.get('query'), 120)!r} · soulseek · {n} result(s)"
            + (f" (of {asked}; the rest cut by limit)" if asked > n else "")
            + (f" · {not_media} left out (not audio, video or a book)" if not_media else "")
            + (f" · {unnamed} left out (no name a link can carry)" if unnamed else "")
            + f" · r-ids live until {pw._until(doc)} — a new search (Soulseek or Prowlarr) replaces them")
    return "\n".join([head] + [result_line(r) for r in doc["results"]] + ([] if n else ["no media results"]))


def _hint(said: str) -> str:
    low = said.lower()
    if "kicked" in low:
        return ("Soulseek logged this name out — the same name logged in elsewhere (Nicotine+?); porter needs a "
                f"name of its own: `xlii auth set {VAULT_NS} {USER_VAR}`")
    if "missing soulseek" in low or "login failed" in low or "invalidpass" in low.replace(" ", ""):
        return ("Soulseek refused the login — the first login owns a name, so this name is someone else's (or "
                f"its password is not the vault's); give porter another: `xlii auth set {VAULT_NS} {USER_VAR}` "
                "(porter keeps its own password)")
    return ""


def _sweep() -> None:
    """Runs whose process is gone (killed outright) leave their config: a
    search's folder is removed (its process named by pid AND kernel start
    time, review L3), and every get is read through :func:`live_status`, so a
    dead supervisor's config is removed and its get failed (review M1)."""
    try:
        base = _soulseek_fd()
    except (OSError, Refusal):
        return
    try:
        for name in os.listdir(base):
            m = _SEARCH_DIR.match(name)
            if m and not alive(int(m.group(1)), None if m.group(2) == "0" else m.group(2)):
                with contextlib.suppress(OSError):
                    shutil.rmtree(name, dir_fd=base)
    finally:
        os.close(base)
    for iid in _gets():
        with contextlib.suppress(OSError, Refusal, ValueError, TypeError):
            live_status(iid)


def _busy(holder: str) -> str:
    if holder.startswith("get "):
        iid = tx.clean(holder[4:], 40)
        return (f"refused: a Soulseek get is running ({iid}) — one Soulseek run at a time on porter's account (a "
                f"second login logs the first out); wait for it or cancel it (cancel id={iid})")
    return ("refused: a Soulseek search is running — one Soulseek run at a time on porter's account (a second "
            "login logs the first out); wait for it")


def take_run_lock(holder: str) -> int:
    """The porter-wide Soulseek run lock (review M3): ``flock`` on
    ``soulseek/run.lock``, never waited on — held, the run refuses by name
    (no queue). Returns the descriptor that holds it; the holder's name is
    written into the file for the refusal."""
    base = _soulseek_fd()
    try:
        fd = os.open(LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=base)
    finally:
        os.close(base)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        who = os.pread(fd, 200, 0).decode("utf-8", "replace").strip()
        os.close(fd)
        raise Refusal(_busy(who)) from None
    os.ftruncate(fd, 0)
    os.pwrite(fd, holder.encode("utf-8"), 0)
    return fd


def _set_holder(fd: int, holder: str) -> None:
    os.ftruncate(fd, 0)
    os.pwrite(fd, holder.encode("utf-8"), 0)


@contextlib.contextmanager
def _search_run(user: str, password: str):
    """A private folder for one search, its 0600 config inside; the folder
    and the config are gone when the block ends — however it ends."""
    _sweep()
    lock = take_run_lock("search")
    name = f"search-{os.getpid()}-{proc_start(os.getpid()) or 0}-{secrets.token_hex(4)}"
    try:
        base = _soulseek_fd()
        run = _sub_fd(base, name, create=True, where=str(soulseek_dir() / name))
    except BaseException:
        os.close(lock)
        raise
    box: dict[str, Any] = {"dir": soulseek_dir() / name, "proc": None}
    try:
        with _signals_raise():
            try:
                _write_new_file(run, CONF_NAME, conf_text(user, password, listen_port()).encode("utf-8"))
                yield box
            finally:
                proc = box.get("proc")
                if proc is not None and proc.poll() is None:
                    with contextlib.suppress(OSError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    with contextlib.suppress(Exception):
                        proc.wait(KILL_WAIT_S)
                _unlink(run, CONF_NAME)
    finally:
        os.close(run)
        with contextlib.suppress(OSError):
            shutil.rmtree(name, dir_fd=base)
        os.close(base)
        os.close(lock)


def _limit(text: str) -> int:
    raw = str(text).strip()
    if not re.fullmatch(r"[0-9]{1,4}", raw) or not 1 <= int(raw) <= LIMIT_MAX:
        raise argparse.ArgumentTypeError(f"limit is a whole number from 1 to {LIMIT_MAX}, got {tx.clean(raw, 20)!r}")
    return int(raw)


def query_problem(query: str) -> str:
    q = tx.clean(query, 200)
    if not q:
        return "give a query: search query=<words>"
    if q.startswith("-"):
        return "a query never starts with - (sockseek would read it as an option)"
    return ""


def v_search(a: argparse.Namespace) -> str:
    query = tx.clean(a.query, 200)
    why = query_problem(query)
    if why:
        raise Refusal(why)
    exe = program()
    user, password = credentials()
    why = login_problem(user, password)
    if why:
        raise Refusal(why)
    with _search_run(user, password) as run:
        argv = [exe, "--input", query, "--input-type", "string", "--song", "--print", "json-all", "--no-progress",
                "--config", str(run["dir"] / CONF_NAME)]
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,  # noqa: S603 — a list
                                stderr=subprocess.PIPE, env=_child_env(), cwd=str(run["dir"]),
                                start_new_session=True)
        run["proc"] = proc
        try:
            out, err = proc.communicate(timeout=SEARCH_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise Refusal(f"sockseek did not answer within {SEARCH_TIMEOUT_S:.0f} s — stopped") from None
    out_t = scrub(out.decode("utf-8", "replace")[:MAX_OUTPUT])
    err_t = scrub(err.decode("utf-8", "replace")[-4000:])
    try:
        try:
            found, not_media, unnamed = read_results(out_t)
        except Refusal:
            found, not_media, unnamed = read_results(err_t)     # a build that prints its answer on stderr
    except Refusal:
        hint = _hint(out_t + "\n" + err_t)
        tail = tx.clean(" ".join((err_t or out_t).strip().splitlines()[-2:]), 200)
        raise Refusal(f"the search failed (sockseek exit {proc.returncode})"
                      + (f" — {hint}" if hint else (f": {tail}" if tail else ""))) from None
    doc = pw.store_results(query, "any", found[:a.limit], str(a.by or "").strip(), source=SOURCE)
    return render(doc, not_media=not_media, unnamed=unnamed, asked=len(found))


def v_results(_a: argparse.Namespace) -> str:
    doc = pw.load_results()
    why = pw.other_source(doc, SOURCE)
    if why:
        raise Refusal(why)
    return render(doc)


# --------------------------------------------------------------------------- #
#  get: the owner's approve, then a detached supervisor
# --------------------------------------------------------------------------- #

def slsk_link(user: str, path: str) -> str:
    """The ``slsk://`` link sockseek downloads one file by: the user and the
    path percent-encoded (sockseek URL-decodes it, ``+`` included), the
    path's ``\\`` written as ``/``."""
    if not user or "/" in user or _odd(user) or path_problem(path):
        raise Refusal("refused: that result has no name a Soulseek link can carry (one file, never a folder)")
    return f"slsk://{quote(user, safe='')}/{quote(path.replace(chr(92), '/'), safe='/')}"


def _origin(doc: dict[str, Any], r: dict[str, Any]) -> str:
    rate = f"{r['bitrate']} kbps" if isinstance(r.get("bitrate"), int) else "bitrate ?"
    return (f"result {r['rid']} of search {doc['search']} ({tx.clean(doc.get('query'), 80)!r}, {doc.get('time')}) · "
            f"Soulseek says {r['name']} · {tx.human_size(r['size'])} · {rate} · {_duration(r.get('length'))} · "
            f"from {r['who']}")


def preview_text(doc: dict[str, Any], r: dict[str, Any], st: Optional[dict[str, Any]] = None) -> str:
    """What a get brings in, as the owner reads it before approving — read
    from porter's own search alone, nothing sent."""
    st = st or tx.settings()
    cap = int(float(st["gb_per_add"]) * tx.GB)
    verdict = (f"over the cap porter_gb_per_add of {st['gb_per_add']:g} GB — a get is refused" if r["size"] > cap
               else f"within the {st['gb_per_add']:g} GB cap; stopped if more than {tx.human_size(r['size'])} arrives")
    return (f"{_origin(doc, r)} · one file from that user only, into {tx.inbox_root()}/<a fresh id>/ in the "
            f"background (status, cancel) · {verdict} · intakes today {tx.adds_today()} of {int(st['adds_per_day'])}")


def _owners_only(a: argparse.Namespace, verb: str) -> str:
    if str(getattr(a, "by", "") or "").strip() != "owner":
        raise Refusal(f"{verb} is the owner's approve — it runs from the owner's /play line only")
    return "owner"


def _supervisor_env() -> dict[str, str]:
    """The supervisor's env: xlii's own, minus anything key-shaped and the job's id."""
    drop = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS)$|^XLII_VAULT|^XLI_VAULT|^XLII_JOB_ID$", re.I)
    return {k: v for k, v in os.environ.items() if not drop.search(k)}


def _started_line(iid: str, r: dict[str, Any], dest: Path) -> str:
    return (f"started get {iid}: {r['name']} · {tx.human_size(r['size'])} from {r['who']} → {dest}/ — downloading in "
            f"the background; status id={iid} says running, done or failed; cancel id={iid} stops it")


def v_get(a: argparse.Namespace) -> str:
    by = _owners_only(a, "get")
    for_seat = tx.receiving_seat(a.for_seat) if str(a.for_seat or "").strip() else ""
    doc, r = pw.pick(str(a.result or "").strip(), str(a.search or "").strip(), source=SOURCE)
    exe = program()
    user, password = credentials()
    why = login_problem(user, password)
    if why:
        raise Refusal(why)
    link = slsk_link(r["user"], r["path"])
    st = tx.settings()
    cap = int(float(st["gb_per_add"]) * tx.GB)
    origin = f"{doc['search']}.{r['rid']}"
    _sweep()
    lock = take_run_lock("get")
    try:
        iid, dest = _claim_get(doc, r, user, password, exe, link, cap, origin, st, by, for_seat, lock)
    except BaseException:
        os.close(lock)
        raise
    try:
        proc = subprocess.Popen(  # noqa: S603 — a list: xlii's own interpreter, a fixed verb
            [sys.executable, "-P", "-m", "xlii.instrument_scripts.sockseek", "supervise", "--inbox", iid,
             "--lock-fd", str(lock)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
            pass_fds=(lock,), start_new_session=True, env=_supervisor_env(), cwd=str(tx.porter_area()))
    except OSError as e:
        os.close(lock)
        _finish(iid, "failed", f"the supervisor could not start ({type(e).__name__})")
        raise Refusal(f"the get {iid} could not start its supervisor ({type(e).__name__}) — nothing was sent") from None
    os.close(lock)                       # the supervisor holds the run lock now, for the whole get
    # in-process (a test, a face) the supervisor is our child: reap it when it ends
    threading.Thread(target=proc.wait, name=f"xlii-reap-sockseek-{iid}", daemon=True).start()
    fetch = _post_fetch_for(iid, for_seat, by) if for_seat else ""
    return _started_line(iid, r, dest) + fetch


def _claim_get(doc: dict[str, Any], r: dict[str, Any], user: str, password: str, exe: str, link: str, cap: int,
               origin: str, st: dict[str, Any], by: str, for_seat: str, lock: int) -> tuple[str, Path]:
    """Under the ledger lock: the caps, a fresh inbox folder, the run's
    config and status, the ``get`` ledger line — ``(id, inbox folder)``."""
    with tx._ledger_lock():
        n, day_cap = tx.adds_today(), int(st["adds_per_day"])
        if n >= day_cap:
            tx.ledger({"verb": "refused-over-cap", "result": origin, "name": r["name"], "size": r["size"],
                       "cap": "porter_adds_per_day", "cap_value": day_cap, "by": by})
            raise Refusal(f"refused: {n} intakes today — the cap porter_adds_per_day is {day_cap}")
        if r["size"] > cap:
            tx.ledger({"verb": "refused-over-cap", "result": origin, "name": r["name"], "size": r["size"],
                       "cap": "porter_gb_per_add", "cap_value": st["gb_per_add"], "by": by})
            raise Refusal(f"refused: {r['name']} is {tx.human_size(r['size'])} — over the cap porter_gb_per_add of "
                          f"{st['gb_per_add']:g} GB")
        dest = tx.new_inbox_dir()
        iid = dest.name
        _set_holder(lock, f"get {iid}")
        run = _run_fd(iid, create=True)
        try:
            _write_new_file(run, CONF_NAME, conf_text(user, password, listen_port()).encode("utf-8"))
            now = time.time()
            _write_json(run, STATUS_NAME, {
                "state": "starting", "id": iid, "user": r["user"], "path": r["path"], "link": link,
                "size": r["size"], "cap": cap, "name": r["name"], "who": r["who"], "result": origin,
                "created": now, "deadline": now + RUN_MAX_S, "bytes": 0, "program": exe})
        except BaseException:
            _unlink(run, CONF_NAME)
            raise
        finally:
            os.close(run)
        entry = {"verb": "get", "inbox": iid, "result": origin, "user": r["user"], "file": r["path"],
                 "name": r["name"], "size": r["size"], "dir": str(dest), "approved": "owner", "by": by}
        if for_seat:
            entry["for"] = for_seat
        tx.ledger(entry)
    return iid, dest


def _post_fetch_for(iid: str, seat: str, by: str) -> str:
    """After an owner-approved get for=<seat>: the stock ``fetch-for-soulseek``
    durable job bound to that get's inbox id and seat, and its ledger line —
    the one a job's hand-off is later proved against."""
    try:
        from xlii import job_runs
        from xlii.tasks.store import load_stock_pipeline

        rec = job_runs.post(load_stock_pipeline(FETCH_TASK), {"inbox": iid, "seat": seat},
                            project_root=tx.porter_area(), xli_dir=None,
                            options={"yes": True, "confirm_shell": True},
                            posted_by=f"sockseek get for={seat} (the owner's approve)")
    except Exception as e:  # noqa: BLE001 — the get stands; the hand-off is the owner's by hand
        why = tx.clean(f"{type(e).__name__}: {e}", 160)
        tx.ledger({"verb": "fetch-for-failed", "inbox": iid, "for": seat, "reason": why})
        return f" · no fetch-for job ({why}); once done: /play sockseek handoff id={iid} to={seat}"
    with tx._ledger_lock():
        tx.ledger({"verb": tx.FETCH_FOR, "inbox": iid, "for": seat, "job": rec["id"], "approved": "owner",
                   "by": by, "source": SOURCE})
    return (f" · fetch-for {seat}: durable job {rec['id']} hands the file to {tx.downloads_dir(seat)}/ once it passes "
            f"the check (jobs://{rec['id']})")


# --------------------------------------------------------------------------- #
#  the supervisor
# --------------------------------------------------------------------------- #

def _inbox_bytes(folder_fd: int) -> tuple[int, int, int]:
    """``(bytes, whole files, .incomplete files)`` under one inbox folder,
    walked through descriptors without following a link (links counted as
    nothing), at most :data:`WALK_MAX` entries."""
    total = files = partial = seen = 0
    stack = [os.dup(folder_fd)]
    try:
        while stack:
            fd = stack.pop()
            try:
                with contextlib.suppress(OSError), os.scandir(fd) as it:
                    for e in it:
                        seen += 1
                        if seen > WALK_MAX:
                            return total, files, partial
                        st = e.stat(follow_symlinks=False)
                        if stat.S_ISDIR(st.st_mode):
                            with contextlib.suppress(OSError):
                                stack.append(os.open(e.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                                                     | os.O_CLOEXEC, dir_fd=fd))
                        elif stat.S_ISREG(st.st_mode):
                            total += st.st_size
                            if e.name.endswith(".incomplete"):
                                partial += 1
                            else:
                                files += 1
            finally:
                os.close(fd)
    finally:
        for fd in stack:
            os.close(fd)
    return total, files, partial


def _status_of(iid: str) -> dict[str, Any]:
    if not _ID.match(str(iid or "")):
        raise Refusal("an id is the get's <yyyymmdd>-<hhmmss>-<6 hex>, as the get named it")
    try:
        run = _run_fd(iid)
    except FileNotFoundError:
        raise Refusal(f"no Soulseek get {iid} in porter's area") from None
    try:
        return _read_json(run, STATUS_NAME)
    except FileNotFoundError:
        raise Refusal(f"no Soulseek get {iid} in porter's area") from None
    finally:
        os.close(run)


def _put_status(iid: str, doc: dict[str, Any]) -> None:
    run = _run_fd(iid)
    try:
        _write_json(run, STATUS_NAME, doc)
    finally:
        os.close(run)


def _finish(iid: str, state: str, reason: str = "", **extra: Any) -> dict[str, Any]:
    """A get's end: the run config removed, one ledger line, then the final status.

    The ledger receipt is appended under ``_ledger_lock()`` before ``status.json``
    flips to ``done``/``failed`` so any reader polling status sees the terminal
    ledger line already on disk (and racing finishers cannot double-log).
    """
    try:
        run = _run_fd(iid)
    except (OSError, Refusal):
        return {}
    try:
        _unlink(run, CONF_NAME)
        with contextlib.ExitStack() as stack:
            with contextlib.suppress(OSError, Refusal):
                stack.enter_context(tx._ledger_lock())
            try:
                doc = _read_json(run, STATUS_NAME)
            except (OSError, Refusal):
                doc = {"id": iid}
            if doc.get("state") in ("done", "failed"):
                return doc
            doc.update(state=state, reason=reason, ended=time.time(), **extra)
            with contextlib.suppress(OSError, Refusal):
                tx.ledger({"verb": f"get-{state}", "inbox": iid, "result": doc.get("result"),
                           "name": doc.get("name"), "bytes": doc.get("bytes"), "size": doc.get("size"),
                           "reason": reason})
            _write_json(run, STATUS_NAME, doc)
    finally:
        os.close(run)
    return doc


def _cancel_asked(iid: str) -> bool:
    try:
        run = _run_fd(iid)
    except (OSError, Refusal):
        return False
    try:
        os.stat(CANCEL_NAME, dir_fd=run, follow_symlinks=False)
        return True
    except OSError:
        return False
    finally:
        os.close(run)


def _same_folder(path: Path, ident: tuple[int, int]) -> bool:
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == ident


def _direct_file(folder_fd: int, size: int) -> bool:
    """Exactly one entry directly in the get's inbox folder, a regular file
    (``lstat``: no link) of the search's size, not ``.incomplete`` (review H1:
    a download that made folders is never done)."""
    try:
        with os.scandir(folder_fd) as it:
            entries = list(it)
        if len(entries) != 1 or entries[0].name.endswith(".incomplete"):
            return False
        st = entries[0].stat(follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size == size


def _claim(iid: str, by: str) -> None:
    """Claim a get's run once (``O_EXCL`` on ``supervised``): its supervisor
    at start, or the sweep that fails a get whose supervisor never started —
    whoever is second is refused, so a late supervisor never runs after the
    sweep (review L2)."""
    run = _run_fd(iid)
    try:
        doc = {"by": by, "pid": os.getpid(), "start": proc_start(os.getpid())}
        try:
            _write_new_file(run, CLAIM_NAME, json.dumps(doc).encode("utf-8"))
        except FileExistsError:
            raise Refusal(f"get {iid} is already claimed — one supervisor per get") from None
    finally:
        os.close(run)


def _claimed_by(iid: str) -> dict[str, Any]:
    try:
        run = _run_fd(iid)
    except (OSError, Refusal):
        return {}
    try:
        return _read_json(run, CLAIM_NAME)
    except (OSError, Refusal):
        return {}
    finally:
        os.close(run)


def _remember_conf(iid: str) -> None:
    """The login, read back from the run's own config, joins what
    :func:`scrub` removes in the supervisor (it never opens the vault)."""
    try:
        run = _run_fd(iid)
    except (OSError, Refusal):
        return
    try:
        fd = os.open(CONF_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=run)
        with os.fdopen(fd, "rb") as fh:
            text = fh.read(64 * 1024).decode("utf-8", "replace")
    except OSError:
        return
    finally:
        os.close(run)
    for line in text.splitlines():
        key, _, value = line.partition("=")
        value = value.strip()
        if key.strip() in ("username", "password") and len(value) >= 2 and value[0] == value[-1] == '"':
            if not (key.strip() == "username" and value[1:-1] == DEFAULT_USER):
                _remember(value[1:-1])


def _final_reason(code: Optional[int], total: int, files: int, partial: int, size: int, said: str,
                  direct: bool = True) -> str:
    """'' when the get is done, else why it failed — a fixed vocabulary
    (sizes and counts), never a stranger's words."""
    if code == 0:
        if partial or files != 1 or total != size:
            return (f"what arrived is {tx.human_size(total)} in {files} file(s)"
                    + (f" and {partial} unfinished" if partial else "")
                    + f"; the search said one file of {tx.human_size(size)}")
        if not direct:
            return "what arrived is not one plain file directly in its inbox folder — never done"
        return ""
    if code == 130:
        return "sockseek cancelled the download (exit 130)"
    hint = _hint(said)
    if hint:
        return hint
    if code == 2:
        return "sockseek refused its arguments (exit 2)"
    if code is not None and code < 0:
        return f"sockseek ended on a signal ({-code})"
    return f"the user did not send the file — sockseek gave up (exit {code})"


def v_supervise(a: argparse.Namespace) -> str:
    """The detached half of a get (never a card verb): sockseek as a child,
    the bytes on disk against the search's size and the cap, the inbox folder
    still there, the deadline; status.json kept; the config removed at the end."""
    iid = str(a.inbox or "")
    _status_of(iid)                                     # the id, and that the run exists
    _claim(iid, "supervisor")                           # review L2: one supervisor, never after a sweep
    s = _status_of(iid)
    if s.get("state") != "starting":
        raise Refusal(f"get {iid} is {s.get('state')}, not starting")
    lock = int(a.lock_fd)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # the get's own lock, handed over
    except (OSError, ValueError):
        try:
            lock = take_run_lock(f"get {iid}")
        except Refusal as e:
            _finish(iid, "failed", "another Soulseek run holds porter's account")
            raise Refusal(f"get {iid}: {e}") from None
    _remember_conf(iid)                                 # review M2: the login is scrubbed from what sockseek says
    stop: list[str] = []

    def on_signal(signum, _frame):
        stop.append(signal.Signals(signum).name)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, on_signal)
    inbox = tx.inbox_root() / iid
    run_dir = soulseek_dir() / iid
    try:
        st = os.stat(inbox, follow_symlinks=False)
        ident = (st.st_dev, st.st_ino)
        folder_fd = os.open(inbox, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        os.close(lock)
        _finish(iid, "failed", "its inbox folder is gone")
        raise Refusal(f"get {iid}: its inbox folder is gone") from None
    run_st = os.stat(run_dir, follow_symlinks=False)
    run_ident = (run_st.st_dev, run_st.st_ino)
    size, cap = int(s.get("size") or 0), int(s.get("cap") or 0)
    argv = [str(s.get("program") or program()), "--input", str(s["link"]), "--input-type", "soulseek",
            "--output-dir", str(inbox), "--no-progress", "--config", str(run_dir / CONF_NAME)]
    tail: deque[str] = deque(maxlen=12)
    try:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,  # noqa: S603 — a list
                                 stderr=subprocess.STDOUT, env=_child_env(), cwd=str(run_dir),
                                 preexec_fn=_die_with_parent(os.getpid()))  # before any thread starts
    except OSError as e:
        os.close(folder_fd)
        os.close(lock)
        _finish(iid, "failed", f"sockseek could not start ({type(e).__name__})")
        raise Refusal(f"get {iid}: sockseek could not start") from None

    def drain() -> None:
        for raw in iter(child.stdout.readline, b""):
            line = tx.clean(scrub(raw.decode("utf-8", "replace")), 300)
            if not line.lower().startswith("logging in as"):
                tail.append(line)

    threading.Thread(target=drain, daemon=True).start()
    s.update(state="running", pid=os.getpid(), pid_start=proc_start(os.getpid()), pgid=os.getpgrp(),
             child=child.pid, child_start=proc_start(child.pid), started=time.time())
    _put_status(iid, s)
    reason, code, last_put = "", None, 0.0
    total = files = partial = 0
    try:
        while True:
            if not stop and _cancel_asked(iid):
                stop.append("cancel")           # a cancel that came before this run could be signalled
            if stop:
                code = _stop(child)
                reason = "cancelled" if _cancel_asked(iid) else f"stopped by {stop[0]}"
                break
            code = child.poll()
            if code is not None:
                break
            if not _same_folder(inbox, ident) or not _same_folder(run_dir, run_ident):
                # porter's area was cleaned: nothing more is written there
                _stop(child)
                reason = "its inbox folder was removed — sockseek stopped"
                break
            total, files, partial = _inbox_bytes(folder_fd)
            if total > size:
                _stop(child)
                reason = (f"over the size: {tx.human_size(total)} on disk, the search said "
                          f"{tx.human_size(size)} — stopped")
                break
            if total > cap:
                _stop(child)
                reason = f"over the cap porter_gb_per_add ({tx.human_size(cap)}) — stopped"
                break
            if time.time() > float(s.get("deadline") or 0):
                _stop(child)
                reason = f"still not done after {RUN_MAX_S // 3600} h — stopped"
                break
            if time.monotonic() - last_put >= STATUS_EVERY_S:
                s["bytes"], s["updated"] = total, time.time()
                with contextlib.suppress(OSError, Refusal):
                    _put_status(iid, s)
                last_put = time.monotonic()
            time.sleep(TICK_S)
        if not reason and not _same_folder(inbox, ident):
            reason = "its inbox folder was removed — sockseek stopped"
        if not reason:
            total, files, partial = _inbox_bytes(folder_fd)
            reason = _final_reason(code, total, files, partial, size, "\n".join(tail),
                                   direct=_direct_file(folder_fd, size))
    finally:
        if child.poll() is None:
            _stop(child)
        os.close(folder_fd)
        with contextlib.suppress(OSError, Refusal):
            run = _run_fd(iid)
            try:
                _unlink(run, CONF_NAME)
            finally:
                os.close(run)
        os.close(lock)                                  # sockseek is gone: the next run may start
    _finish(iid, "failed" if reason else "done", reason, bytes=total, files=files, exit=code, said=list(tail))
    return f"get {iid}: {'failed: ' + reason if reason else 'done'}"


# --------------------------------------------------------------------------- #
#  status, cancel
# --------------------------------------------------------------------------- #

def live_status(iid: str) -> dict[str, Any]:
    """The get's status as it is now: a running get whose supervisor is gone
    (killed, the machine stopped) is swept here — its sockseek killed if it
    lives on, its config removed, the get failed by name."""
    s = _status_of(iid)
    state = s.get("state")
    if state not in ("starting", "running"):
        return s
    if state == "running" and alive(s.get("pid"), s.get("pid_start")):
        return s
    if state == "starting":
        if time.time() - float(s.get("created") or 0) < START_GRACE_S:
            return s
        try:
            _claim(iid, "sweep")                    # from here no late supervisor can run it
        except Refusal:
            c = _claimed_by(iid)
            if c.get("by") == "supervisor" and alive(c.get("pid"), c.get("start")):
                return s                            # claimed and still coming up
    if s.get("child") and alive(s.get("child"), s.get("child_start")):
        with contextlib.suppress(OSError):
            os.kill(int(s["child"]), signal.SIGKILL)
    why = ("its supervisor never started" if state == "starting"
           else "its supervisor stopped (xlii or the machine went down?) — sockseek was stopped too")
    return _finish(iid, "failed", why) or s


def _pct(s: dict[str, Any]) -> str:
    size, got = int(s.get("size") or 0), int(s.get("bytes") or 0)
    if not size:
        return "?%"
    v = min(got / size * 100, 99.9)
    return f"{v:.1f}%" if v >= 99 else f"{v:.0f}%"


def status_line(s: dict[str, Any], *, said: bool = True) -> str:
    """``running|done|failed`` first, then the figures — a fixed vocabulary;
    *said* adds what sockseek last printed (a stranger's words, fenced)."""
    iid, state = s.get("id"), s.get("state")
    if state in ("starting", "running"):
        return (f"running · {_pct(s)} · {tx.human_size(s.get('bytes') or 0)} of {tx.human_size(s.get('size'))} · "
                f"get {iid}")
    if state == "done":
        return f"done · {tx.human_size(s.get('bytes'))} · {s.get('files', 1)} file · get {iid} · inbox/{iid}/"
    tail = [x for x in (s.get("said") or []) if x][-2:] if said else []
    return (f"failed · {s.get('reason') or 'unknown'} · get {iid}"
            + (f" · sockseek said: {' / '.join(tail)}" if tail else ""))


def _wait(status: str) -> str:
    print(status, file=sys.stderr)
    _EXIT.append(EX_TEMPFAIL)
    return f"xlii: retry {RETRY_EVERY_S} transient"


def _gets() -> list[str]:
    try:
        base = _soulseek_fd(create=False)
    except (FileNotFoundError, Refusal):
        return []
    try:
        return sorted((n for n in os.listdir(base) if _ID.match(n)), reverse=True)
    finally:
        os.close(base)


def v_status(a: argparse.Namespace) -> str:
    iid = str(a.id or "").strip()
    if not iid:
        if a.wait:
            raise Refusal("a wait names its get: --id <id>")
        ids = _gets()
        if not ids:
            return "no Soulseek gets in porter's area"
        lines = []
        for n, i in enumerate(ids):                 # every get is read (a dead one swept, review M1); ten shown
            try:
                got = live_status(i)
            except Refusal:
                continue
            if n < 10:
                lines.append(status_line(got, said=False))
        return "\n".join(lines) + (f"\n… and {len(ids) - 10} older gets" if len(ids) > 10 else "")
    s = live_status(iid)
    if not a.wait:
        return status_line(s)
    line = status_line(s, said=False)
    if s.get("state") in ("starting", "running"):
        return _wait(line)
    if s.get("state") == "done":
        return f"done: get {iid} · {tx.human_size(s.get('bytes'))} · 1 file"
    raise Refusal(line)


def v_cancel(a: argparse.Namespace) -> str:
    iid = str(a.id or "").strip()
    s = live_status(iid)
    if s.get("state") not in ("starting", "running"):
        return f"get {iid} is not running ({s.get('state')}) — nothing to cancel"
    run = _run_fd(iid)
    try:
        with contextlib.suppress(FileExistsError):
            _write_new_file(run, CANCEL_NAME, b"cancel\n")
    finally:
        os.close(run)
    pid, start = s.get("pid"), s.get("pid_start")
    if pid and alive(pid, start):
        with contextlib.suppress(OSError):
            os.killpg(int(s.get("pgid") or pid), signal.SIGTERM)
        deadline = time.monotonic() + KILL_WAIT_S * 2
        while alive(pid, start) and time.monotonic() < deadline:
            time.sleep(0.05)
        if alive(pid, start):
            with contextlib.suppress(OSError):
                os.killpg(int(s.get("pgid") or pid), signal.SIGKILL)
    if s.get("child") and alive(s.get("child"), s.get("child_start")):
        with contextlib.suppress(OSError):
            os.kill(int(s["child"]), signal.SIGKILL)
    done = _finish(iid, "failed", "cancelled")
    with contextlib.suppress(OSError, Refusal), tx._ledger_lock():
        tx.ledger({"verb": "get-cancel", "inbox": iid, "by": str(a.by or "").strip() or "house"})
    if done.get("state") == "done":
        return f"get {iid} finished before the cancel — {status_line(done, said=False)}"
    return (f"cancelled get {iid} — {tx.human_size(done.get('bytes') or 0)} arrived and stays in "
            f"{tx.inbox_root()}/{iid}/; nothing is deleted")


# --------------------------------------------------------------------------- #
#  the hand-off (W1's check, over a get's inbox folder)
# --------------------------------------------------------------------------- #

def inbox_entries(folder: str) -> list[tuple[str, Optional[int], Any]]:
    """Every entry under a get's inbox folder as ``(name, size, why not
    complete)`` for :func:`transmission.handoff_entries` — walked without
    following a link (a link is listed, so the check holds it by name)."""
    out: list[tuple[str, Optional[int], Any]] = []

    def walk(fd: int, prefix: str, depth: int) -> None:
        with os.scandir(fd) as it:
            items = sorted(it, key=lambda e: e.name)
        for e in items:
            if len(out) >= WALK_MAX:
                return
            name = f"{prefix}{e.name}"
            st = e.stat(follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode) and depth < 8:
                sub = os.open(e.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                try:
                    walk(sub, name + "/", depth + 1)
                finally:
                    os.close(sub)
                continue
            partial = e.name.endswith(".incomplete")
            out.append((name, st.st_size if stat.S_ISREG(st.st_mode) else None,
                        (lambda: "incomplete — sockseek did not finish it") if partial else None))

    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        walk(fd, "", 0)
    finally:
        os.close(fd)
    return out


def v_handoff(a: argparse.Namespace) -> str:
    by, job_id = tx._handoff_authority(a)
    iid = str(a.id or "").strip()
    if not _ID.match(iid):
        raise Refusal("an id is the get's <yyyymmdd>-<hhmmss>-<6 hex>, as the get named it")
    seat = tx.receiving_seat(a.to)
    if by == "job":
        tx.approved_continuation(job_id, iid, seat, key="inbox", task=FETCH_TASK)
    s = live_status(iid)
    if s.get("state") != "done":
        raise Refusal(f"refused: get {iid} is not done ({s.get('state')}) — a hand-off copies a finished get only")
    folder = tx.inbox_folder(iid)
    if by == "job":
        tx.claim_job_handoff(job_id, iid, seat, key="inbox")
    st = tx.settings()
    copied, held, dest = tx.handoff_entries(folder, inbox_entries(folder), seat, int(float(st["gb_per_add"]) * tx.GB),
                                            teller="the folder")
    entry: dict[str, Any] = {"verb": "handoff", "inbox": iid, "name": s.get("name"), "seat": seat, "to": str(dest),
                             "copied": [{"file": f, "as": n} for f, n in copied],
                             "held": [{"file": f, "reason": r} for f, r in held], "approved": "owner",
                             "by": "owner" if by == "owner" else f"job {job_id}", "source": SOURCE}
    if job_id:
        entry["job"] = job_id
    with tx._ledger_lock():
        tx.ledger(entry)
    if by == "job":
        return f"handed off {len(copied)}, held {len(held)} — names in porter's ledger"
    lines = [f"held {f}: {r} — left in the inbox" for f, r in held]
    shown = ", ".join(f"downloads/{n}" for _f, n in copied[:6]) + (" …" if len(copied) > 6 else "")
    tail = f" · held {len(held)} (named above), left in the inbox" if held else ""
    lines.append(f"handed off {len(copied)} file(s) to {seat}" + (f": {shown}" if shown else "") + tail)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's check of a proposed or refused step's params ('' when fine)."""
    if action_id == "search":
        return query_problem(str(params.get("query") or ""))
    if action_id == "get":
        why = pw.check_rid(params.get("result"), params.get("search"))
        if why:
            return why
        seat = str(params.get("for") or "").strip()
        if seat:
            why = tx.seat_name_problem(seat)
            if why:
                return f"for={tx.clean(seat, 40)}: {why}"
    if action_id in ("status", "cancel", "handoff"):
        iid = str(params.get("id") or "").strip()
        if (iid or action_id != "status") and not _ID.match(iid):
            return "an id is the get's <yyyymmdd>-<hhmmss>-<6 hex>, as the get named it"
    if action_id == "handoff":
        why = tx.seat_name_problem(str(params.get("to") or "").strip())
        if why:
            return f"to=: {why}"
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """The preview the face shows under a proposed ``/play sockseek …`` line,
    read here from the line's own params and porter's own search — never the
    proposing seat's words; nothing is sent."""
    if action_id == "get":
        try:
            doc, r = pw.pick(str(params.get("result") or "").strip(), str(params.get("search") or "").strip(),
                             source=SOURCE)
        except Refusal as e:
            return f"preview refused: {e}"
        text = preview_text(doc, r)
        seat = str(params.get("for") or "").strip()
        if seat:
            text += (f" · for={tx.clean(seat, 40)}: once done, a durable fetch-for-soulseek job copies the file into "
                     f"{tx.downloads_dir(seat)}/ if it passes the hand-off check — else it is held in the inbox, named")
        return text
    if action_id == "handoff":
        seat = tx.clean(str(params.get("to") or ""), 40)
        return (f"hand off get {tx.clean(str(params.get('id') or ''), 40)} to {seat}: each file is checked (the suffix "
                "allowlist, its first bytes, the size cap, inside the inbox, no links) and COPIED to "
                f"{tx.downloads_dir(seat) if seat else '<seat>/downloads'}/; the rest are held in the inbox, named; "
                "the inbox is never changed")
    return ""


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.sockseek", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("search")
    s.add_argument("--query", default="")
    s.add_argument("--limit", type=_limit, default=LIMIT_DEFAULT)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_search)
    sub.add_parser("results").set_defaults(verb_fn=v_results)
    s = sub.add_parser("get")
    s.add_argument("--result", default="")
    s.add_argument("--search", default="")
    s.add_argument("--by", default="")
    s.add_argument("--for", dest="for_seat", default="")
    s.set_defaults(verb_fn=v_get)
    s = sub.add_parser("supervise")
    s.add_argument("--inbox", required=True)
    s.add_argument("--lock-fd", default="-1")
    s.set_defaults(verb_fn=v_supervise)
    s = sub.add_parser("status")
    s.add_argument("--id", default="")
    s.add_argument("--wait", action="store_true")
    s.set_defaults(verb_fn=v_status)
    s = sub.add_parser("cancel")
    s.add_argument("--id", required=True)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_cancel)
    s = sub.add_parser("handoff")
    s.add_argument("--id", required=True)
    s.add_argument("--to", required=True)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_handoff)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one verb; everything it prints passes :func:`scrub` first. A
    ``status --wait`` still running exits :data:`EX_TEMPFAIL`."""
    out, err = io.StringIO(), io.StringIO()
    _EXIT.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(_parser(), argv)
    sys.stdout.write(scrub(out.getvalue()))
    sys.stderr.write(scrub(err.getvalue()))
    if code == 0 and _EXIT:
        code = _EXIT[-1]
    return code


if __name__ == "__main__":
    raise SystemExit(main())
