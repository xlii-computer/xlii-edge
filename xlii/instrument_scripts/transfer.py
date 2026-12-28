"""The ``transfer`` card's verbs: porter's file moves over sftp and ftp (proposals/porter.md W4).

``python -m xlii.instrument_scripts.transfer <verb> [args]`` moves ONE file
across a remote connection the owner configured (``xlii remote add`` — the
spec in ``GlobalConfig.ftp_connections``, its one secret in the vault ns
``xlii:ftp``), over the existing handlers (:mod:`xlii.remote_handlers`):

* ``ls --address <scheme>://<connection>/<folder>`` and ``stat --address …`` —
  looks. A remote name is a stranger's word: one with a control, format or
  separator character is never shown (counted), links in a name are replaced
  (``prowlarr.shown_title``), and the answer reaches a brain fenced.
* ``pull --from <address> --by owner [--for <seat>]`` — the owner's approve,
  an intake: one regular file into a fresh quarantine folder
  ``~/.xlii/agents/porter/inbox/<id>/`` (never a seat's folder), as one plain
  file created ``O_EXCL|O_NOFOLLOW`` 0600 under the folder's own descriptor
  (written as ``<name>.incomplete``, linked to its name when whole). The size
  the server says is checked against ``porter_gb_per_add`` before a byte is
  read, and the bytes while they arrive; the day cap ``porter_adds_per_day`` is
  the one Transmission's adds and Soulseek's gets count (``transmission.adds_today``).
  ``for=<seat>`` posts the stock durable task ``fetch-for-remote``, whose step
  runs ``handoff --by job`` — W1's coded check, unchanged.
* ``push --file <path> --to <address> --by owner`` — the owner's approve: one
  local file (:func:`push_source` — the rule below) to a remote name that does
  not exist; a name that exists is refused, never written over. sftp creates
  it with ``O_EXCL`` (``r+x``; no check-then-write race); ftp uploads under a
  temporary name and renames it into place while a probe of the exact name
  says it is still free (its residual race is named in
  ``remote_handlers/ftp.py`` and porter.md).
* ``handoff --id <inbox id> --to <seat> --by owner|job`` — guard 4 over a
  finished pull's inbox folder (``transmission.handoff_entries``).

**ssh is file moves only.** Every verb reaches the remote through
:class:`FilesOnly`, which has no ``run`` (the via:// hop's ssh exec): no verb
opens an exec channel or a shell — the SFTP subsystem only.

**The push rule** (:func:`push_source`, review M1). One regular file, one
name (no hard link), opened component by component below its allowed root
with ``O_NOFOLLOW`` (no link on its path), no hidden part below that root,
never the config dir (the vault, its key, ``known_hosts``, ``config.json``)
or porter's area, at most ``porter_gb_per_add``. The root depends on who
asked (the line's ``asker=``, set by porter's proposal from the ticket's
code-set ``asked_by``): a seat → that seat's own
``~/.xlii/agents/<seat>/downloads/`` or ``desk/``, or ``porter_push_from``;
``house`` (no seat asked) → ``porter_push_from`` only; no ``asker=`` (a line
the owner typed) → any seat's own area, ``porter_push_from`` or a plain path
under the owner's home. A refused file answers one line whether or not it
exists. A remote destination never has a hidden part
(``.ssh/authorized_keys``, ``.bashrc``, ``.htaccess`` are never created).

Credentials: the connection's secret is read from the vault in this process,
never argv or env, and scrubbed from every line printed and every ledger line.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

from xlii.instrument_scripts import Parser, Refusal, play
from xlii.instrument_scripts import transmission as tx

__all__ = ["FETCH_TASK", "SCHEMES", "FilesOnly", "Where", "check_params", "connection", "main", "parse_address",
           "preview_line", "push_source", "scrub"]

PORTER = "porter"
SOURCE = "remote"
FETCH_TASK = "fetch-for-remote"       # the stock durable task a pull for=<seat> posts
SCHEMES = {"sftp": ("sftp",), "ftp": ("ftp", "ftps")}   # the honest scheme → the wires porter moves files over
LS_MAX = 500
PATH_MAX = 1024
NAME_MAX_BYTES = 255
CHUNK = 1 << 20
INCOMPLETE = ".incomplete"
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
_CONN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_LOOKERS = ("porter", "owner")

# The connection's secret, once read — scrubbed from everything printed.
_SECRETS: set[str] = set()


# --------------------------------------------------------------------------- #
#  strangers' names, the scrub
# --------------------------------------------------------------------------- #

def _odd(text: str) -> bool:
    """A control, format, separator or lone-surrogate character."""
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def _remember(secret: Optional[str]) -> None:
    import json

    if secret and len(secret) >= 4:
        _SECRETS.add(secret)
        for form in (secret, json.dumps(secret, ensure_ascii=False)[1:-1]):
            if form not in tx._SECRETS:
                tx._SECRETS.append(form)        # the ledger's own scrub, as stored and as JSON writes it


def scrub(text: str) -> str:
    """*text* without the connection's secret (as stored and ``repr``-escaped)."""
    for s in sorted(_SECRETS, key=len, reverse=True):
        for form in {s, repr(s)[1:-1]}:
            if len(form) >= 4:
                text = text.replace(form, "[secret]")
    return tx.scrub(text)


def shown_name(raw: str) -> str:
    from xlii.instrument_scripts import prowlarr as pw

    return pw.shown_title(raw, 200)


# --------------------------------------------------------------------------- #
#  a remote address: <scheme>://<connection>/<path under its login home>
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Where:
    scheme: str
    conn: str
    path: str                       # '' = the login home; never a leading /

    @property
    def address(self) -> str:
        return f"{self.scheme}://{self.conn}/{self.path}" if self.path else f"{self.scheme}://{self.conn}"

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def parent(self) -> str:
        return self.path.rpartition("/")[0]


def parse_address(raw: Any, *, file: bool) -> Where:
    """A remote address as porter takes it — static, nothing read or sent:
    ``sftp://<connection>/<path>`` or ``ftp://<connection>/<path>``, the path
    under the connection's login home. *file*: it must name a file (no
    trailing ``/``, not the home)."""
    text = str(raw or "").strip()
    if not text:
        raise Refusal("name a remote as sftp://<connection>/<path> or ftp://<connection>/<path>")
    if _odd(text):
        raise Refusal("a remote path with a control or format character — porter never sends one")
    m = re.fullmatch(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/]*)(?:/(.*))?", text, re.S)
    if not m:
        raise Refusal("name a remote as sftp://<connection>/<path> or ftp://<connection>/<path>")
    scheme, conn, path = m.group(1).lower(), m.group(2), m.group(3) or ""
    if scheme == "remote":
        raise Refusal("name the remote by its wire — sftp://<connection>/… or ftp://<connection>/… "
                      "(remote:// is the network's view)")
    if scheme in ("dav", "smb"):
        raise Refusal(f"porter moves files over sftp and ftp; {scheme}:// is read through remote:// (porter's "
                      "moves over it are not built)")
    if scheme not in SCHEMES:
        raise Refusal(f"{tx.clean(scheme, 16)}:// is not a remote porter moves files over (sftp, ftp)")
    if not _CONN.match(conn):
        raise Refusal(f"{tx.clean(conn, 64)!r} is not a connection name — a connection the owner configured "
                      "(xlii remote add), never user@host")
    if path.startswith("/"):
        raise Refusal("a remote path is under the connection's login home — no leading /")
    if path.startswith("~"):
        raise Refusal("a remote path is under the connection's login home — no leading ~ (another user's home)")
    if file and (not path or path.endswith("/")):
        raise Refusal("name one file on the remote (not a folder, not the login home)")
    path = path.rstrip("/")
    if len(path) > PATH_MAX:
        raise Refusal(f"a remote path is at most {PATH_MAX} characters")
    if "\\" in path:
        raise Refusal("a backslash in a remote path — some servers read it as a folder separator")
    parts = path.split("/") if path else []
    if any(p in ("", ".", "..") for p in parts):
        raise Refusal("a remote path has no empty, . or .. part — it stays under the login home")
    if any(len(p.encode("utf-8")) > NAME_MAX_BYTES for p in parts):
        raise Refusal(f"a remote name is at most {NAME_MAX_BYTES} bytes")
    return Where(scheme, conn, path)


def hidden_problem(where: Where) -> str:
    """'' unless a push destination has a hidden part (``.ssh``, ``.bashrc``)."""
    if any(p.startswith(".") for p in where.path.split("/")):
        return (f"refused: {where.address} has a hidden name on its path — porter never creates one on a remote "
                "(.ssh/authorized_keys, .bashrc, .htaccess)")
    return ""


class FilesOnly:
    """A remote connection with its file moves only. There is no ``run``:
    the via:// hop's ssh exec is not reachable from any verb, and nothing here
    opens a shell — over ssh the SFTP subsystem is the only channel."""

    __slots__ = ("_c",)

    def __init__(self, conn: Any) -> None:
        self._c = conn

    def listdir(self, path: str) -> list[tuple[str, bool, Optional[int]]]:
        return self._c.listdir(path)

    def stat(self, path: str) -> tuple[bool, Optional[int]]:
        return self._c.stat(path)

    def exists(self, path: str) -> bool:
        return self._c.exists(path)

    def read_into(self, path: str, open_sink: Any, *, limit: int) -> tuple[int, int]:
        return self._c.read_into(path, open_sink, limit=limit)

    def write_exclusive(self, path: str, chunks: Any) -> int:
        return self._c.write_exclusive(path, chunks)

    def confined(self, path: str) -> bool:
        return self._c.confined(path)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._c.close()


def _spec(where: Where) -> dict[str, Any]:
    """The configured connection behind *where* (config only — nothing sent),
    its wire matching the address's scheme."""
    import warnings

    from xlii import remotefs
    from xlii.config import GlobalConfig, global_config_dir

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            conns = GlobalConfig.load(global_config_dir() / "config.json").ftp_connections
    except Exception as e:  # noqa: BLE001 — an unreadable config names no connection
        raise Refusal(f"the remote connections could not be read ({type(e).__name__})") from None
    spec = conns.get(where.conn) if isinstance(conns, dict) else None
    if not isinstance(spec, dict):
        raise Refusal(f"no configured remote connection {where.conn!r} — the owner adds one with "
                      f"`xlii remote add {where.conn} --host …`")
    protocol = str(spec.get("protocol") or "ftp").lower()
    if protocol not in SCHEMES.get(where.scheme, ()):
        honest = remotefs.scheme_for_protocol(protocol)
        if honest in SCHEMES:
            raise Refusal(f"{where.conn} is a {protocol} connection — its address is {honest}://{where.conn}/…")
        raise Refusal(f"{where.conn} is a {protocol} connection — porter moves files over sftp and ftp only")
    return spec


def _wire(spec: dict[str, Any]) -> str:
    protocol = str(spec.get("protocol") or "ftp").lower()
    host = tx.clean(spec.get("host") or spec.get("base_url") or "?", 80)
    port = spec.get("port") or {"sftp": 22}.get(protocol, 21)
    user = tx.clean(spec.get("user") or "", 40)
    return f"{protocol}, {user + '@' if user else ''}{host}:{port}"


def connection(where: Where) -> FilesOnly:
    """The live connection for *where*: its secret from the vault, read here
    and remembered for the scrub; the handler's own login (paramiko or
    ftplib); file moves only."""
    from xlii import remotefs

    spec = _spec(where)
    try:
        secret = remotefs._vault_secret(spec.get("vault_ref"))
    except RuntimeError as e:
        raise Refusal(str(e)) from None
    _remember(secret)
    conn = remotefs.RemoteFsConnection(where.conn, spec, secret=secret)
    try:
        conn.connect()
    except (OSError, RuntimeError) as e:
        conn.close()
        raise Refusal(f"cannot reach {where.conn} ({_wire(spec)}): {tx.clean(scrub(str(e)), 240)}") from None
    return FilesOnly(conn)


def _looker(a: argparse.Namespace) -> None:
    by = str(getattr(a, "by", "") or "").strip()
    if by not in _LOOKERS:
        raise Refusal(f"the transfer card is porter's (the traffic seat) and the owner's — {tx.clean(by, 40) or 'a caller with no seat'} "
                      "asks porter")


def _owners_only(a: argparse.Namespace, verb: str) -> str:
    if str(getattr(a, "by", "") or "").strip() != "owner":
        raise Refusal(f"{verb} is the owner's approve — it runs from the owner's /play line only")
    return "owner"


def _confine(c: FilesOnly, where: Where, *, folder: bool) -> None:
    """The server's own reading of the path's folder stays under the login
    home (sftp ``normalize``; review L3) — a link that leads out is refused."""
    probe = (f"{where.path}/x" if where.path else "x") if folder else where.path
    if not c.confined(probe):
        raise Refusal(f"refused: {where.address} leads out of {where.conn}'s login home — porter stays under it")


def _remote_error(where: Where, e: BaseException) -> Refusal:
    if isinstance(e, FileNotFoundError):
        return Refusal(f"no such path on the remote: {where.address}")
    return Refusal(f"{where.address}: {tx.clean(scrub(str(e)), 240) or type(e).__name__}")


# --------------------------------------------------------------------------- #
#  looks
# --------------------------------------------------------------------------- #

def v_ls(a: argparse.Namespace) -> str:
    _looker(a)
    where = parse_address(a.address, file=False)
    c = connection(where)
    try:
        _confine(c, where, folder=True)
        entries = c.listdir(where.path)
    except Exception as e:  # noqa: BLE001 — refused by name
        raise _remote_error(where, e) from None
    finally:
        c.close()
    folders, files, odd, cleaned = [], [], 0, 0
    for name, is_dir, size in entries:
        name = str(name)
        if not name or _odd(name) or "/" in name or len(name.encode("utf-8", "replace")) > NAME_MAX_BYTES:
            odd += 1
            continue
        shown = shown_name(name)
        mark = ""
        if shown != name:
            cleaned += 1
            mark = " (name cleaned for showing)"
        if is_dir:
            folders.append(f"folder · {shown}/{mark}")
        else:
            files.append(f"file · {shown} · {tx.human_size(size) if isinstance(size, int) else 'size ?'}{mark}")
    rows = sorted(folders, key=str.lower) + sorted(files, key=str.lower)
    head = (f"{where.address} · {len(folders)} folder(s), {len(files)} file(s)"
            + (f" · {odd} left out (a name with a control character, or too long)" if odd else "")
            + (f" · showing the first {LS_MAX}" if len(rows) > LS_MAX else ""))
    return "\n".join([head] + rows[:LS_MAX] + ([] if rows else ["(empty)"]))


def v_stat(a: argparse.Namespace) -> str:
    _looker(a)
    where = parse_address(a.address, file=False)
    c = connection(where)
    try:
        _confine(c, where, folder=False)
        is_dir, size = c.stat(where.path)
    except Exception as e:  # noqa: BLE001 — refused by name
        raise _remote_error(where, e) from None
    finally:
        c.close()
    if is_dir:
        return f"{where.address} · a folder"
    st = tx.settings()
    cap = _cap(st)
    verdict = ("" if not isinstance(size, int) else
               f" · over the cap porter_gb_per_add of {st['gb_per_add']:g} GB — a pull is refused" if size > cap
               else f" · within the {st['gb_per_add']:g} GB cap")
    shown = f"{tx.human_size(size)} ({size} bytes)" if isinstance(size, int) else "size ?"
    return f"{where.address} · a file · {shown}{verdict}"


def _cap(st: dict[str, Any]) -> int:
    return int(float(st["gb_per_add"]) * tx.GB)


# --------------------------------------------------------------------------- #
#  pull: one file into the quarantine
# --------------------------------------------------------------------------- #

def _local_name(remote_name: str) -> str:
    """The pulled file's name in its inbox folder: the remote name cleaned,
    never hidden or an option, cut to a byte budget with its suffix kept."""
    stem, suffix = os.path.splitext(remote_name)
    if len(suffix.encode("utf-8")) > 32 or _odd(suffix):
        stem, suffix = remote_name, ""
    return tx._copy_stem(stem, suffix) + suffix


def _claim_pull(where: Where, size: int, st: dict[str, Any], by: str, for_seat: str) -> tuple[str, Path]:
    """Under the ledger lock: the caps, a fresh inbox folder, the ``pull``
    ledger line — ``(id, folder)``. Nothing has been read yet."""
    cap = _cap(st)
    with tx._ledger_lock():
        n, day_cap = tx.adds_today(), int(st["adds_per_day"])
        if n >= day_cap:
            tx.ledger({"verb": "refused-over-cap", "from": where.address, "size": size,
                       "cap": "porter_adds_per_day", "cap_value": day_cap, "by": by})
            raise Refusal(f"refused: {n} intakes today — the cap porter_adds_per_day is {day_cap}")
        if size > cap:
            tx.ledger({"verb": "refused-over-cap", "from": where.address, "size": size,
                       "cap": "porter_gb_per_add", "cap_value": st["gb_per_add"], "by": by})
            raise Refusal(f"refused: {where.address} is {tx.human_size(size)} — over the cap porter_gb_per_add of "
                          f"{st['gb_per_add']:g} GB")
        dest = tx.new_inbox_dir()
        entry = {"verb": "pull", "inbox": dest.name, "from": where.address, "size": size, "dir": str(dest),
                 "approved": "owner", "by": by, "source": SOURCE}
        if for_seat:
            entry["for"] = for_seat
        tx.ledger(entry)
    return dest.name, dest


def _inbox_fd(iid: str) -> int:
    """The pull's own inbox folder, opened from porter's area with
    ``O_NOFOLLOW`` at every level (the area, ``inbox/``, the folder): the
    file is never written through a link."""
    top = tx.area_dir_fd()
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            ifd = os.open("inbox", flags, dir_fd=top)
        except OSError:
            raise Refusal(f"refused: {tx.inbox_root()} is a link or not a folder — porter never writes through one") from None
        try:
            return os.open(iid, flags, dir_fd=ifd)
        except OSError:
            raise Refusal(f"refused: {tx.inbox_root() / iid} is a link or not a folder") from None
        finally:
            os.close(ifd)
    finally:
        os.close(top)


def v_pull(a: argparse.Namespace) -> str:
    by = _owners_only(a, "pull")
    for_seat = tx.receiving_seat(a.for_seat) if str(a.for_seat or "").strip() else ""
    where = parse_address(a.src, file=True)
    st = tx.settings()
    cap = _cap(st)
    name = _local_name(where.name)
    c = connection(where)
    state: dict[str, Any] = {}

    def open_sink(size: int) -> Any:
        iid, dest = _claim_pull(where, size, st, by, for_seat)
        state.update(iid=iid, dest=dest, size=size)
        dfd = state["dfd"] = _inbox_fd(iid)
        fd = os.open(name + INCOMPLETE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                     dir_fd=dfd)
        state["fd"] = fd

        def sink(chunk: bytes) -> None:
            view = memoryview(chunk)
            while view:
                view = view[os.write(fd, view):]
        return sink

    try:
        try:
            _confine(c, where, folder=False)
            size, got = c.read_into(where.path, open_sink, limit=cap)
            if got != size:
                raise Refusal(f"the server said {size} bytes and sent {got}")
            os.fsync(state["fd"])
        finally:
            c.close()
            if "fd" in state:
                os.close(state.pop("fd"))
        os.link(name + INCOMPLETE, name, src_dir_fd=state["dfd"], dst_dir_fd=state["dfd"], follow_symlinks=False)
        os.unlink(name + INCOMPLETE, dir_fd=state["dfd"])
    except BaseException as e:
        if "iid" not in state:
            # nothing claimed, nothing read: a refusal before the first byte
            if isinstance(e, Refusal):
                raise
            if isinstance(e, Exception):
                raise _remote_error(where, e) from None
            raise
        why = scrub(str(e)) if isinstance(e, Refusal) else tx.clean(scrub(str(e)), 240) or type(e).__name__
        tx.ledger({"verb": "pull-failed", "inbox": state["iid"], "from": where.address, "reason": why, "by": by})
        if not isinstance(e, Exception):
            raise
        raise Refusal(f"pull {state['iid']} failed: {why} — what arrived stays in {state['dest']}/ (nothing there "
                      "is opened)") from None
    finally:
        if "dfd" in state:
            os.close(state.pop("dfd"))
    iid, dest = state["iid"], state["dest"]
    with tx._ledger_lock():
        tx.ledger({"verb": "pull-done", "inbox": iid, "from": where.address, "file": name, "size": size, "by": by,
                   "source": SOURCE})
    fetch = _post_fetch_for(iid, for_seat, by) if for_seat else ""
    return (f"pulled {where.address} · {tx.human_size(size)} → {dest}/ as pull {iid} — one plain file in porter's "
            f"quarantine, never opened; it leaves only through the hand-off check (handoff id={iid} to=<seat>)"
            + fetch)


def _post_fetch_for(iid: str, seat: str, by: str) -> str:
    """After an owner-approved pull for=<seat>: the stock ``fetch-for-remote``
    durable job bound to that pull's inbox id and seat, and its ledger line —
    the one a job's hand-off is later proved against."""
    try:
        from xlii import job_runs
        from xlii.tasks.store import load_stock_pipeline

        rec = job_runs.post(load_stock_pipeline(FETCH_TASK), {"inbox": iid, "seat": seat},
                            project_root=tx.porter_area(), xli_dir=None,
                            options={"yes": True, "confirm_shell": True},
                            posted_by=f"transfer pull for={seat} (the owner's approve)")
    except Exception as e:  # noqa: BLE001 — the pull stands; the hand-off is the owner's by hand
        why = tx.clean(scrub(f"{type(e).__name__}: {e}"), 160)
        tx.ledger({"verb": "fetch-for-failed", "inbox": iid, "for": seat, "reason": why})
        return f" · no fetch-for job ({why}); /play transfer handoff id={iid} to={seat} hands it off by hand"
    with tx._ledger_lock():
        tx.ledger({"verb": tx.FETCH_FOR, "inbox": iid, "for": seat, "job": rec["id"], "approved": "owner",
                   "by": by, "source": SOURCE})
    return (f" · fetch-for {seat}: durable job {rec['id']} hands the file to {tx.downloads_dir(seat)}/ if it passes "
            f"the check (jobs://{rec['id']})")


# --------------------------------------------------------------------------- #
#  push: one local file to a remote name that does not exist
# --------------------------------------------------------------------------- #

HOUSE = "house"          # a push porter proposed for an ask no seat made (the owner's @porter, Mojo, a job)
NOT_PUSHABLE = ("is not a file porter may push — {rule}")


def push_rule(asker: str) -> str:
    """The one line a refused push source answers (review M1: the same line
    whether or not the path exists — no existence or size oracle)."""
    if asker and asker != HOUSE:
        return (f"for {asker}'s ask, only a file in {asker}'s own ~/.xlii/agents/{asker}/downloads/ or desk/, or in a "
                "folder the owner listed in porter_push_from")
    if asker == HOUSE:
        return "for an ask no seat made, only a file in a folder the owner listed in porter_push_from"
    return ("a seat's own downloads/ or desk/, a folder in porter_push_from, or a plain path under the owner's home "
            "named on the owner's own /play line — never a hidden folder, the config dir, the vault or porter's area")


def push_from() -> list[str]:
    """``porter_push_from`` from the GLOBAL config (no seat writes it): the
    folders the owner lets porter push from; absolute (``~`` expanded), or
    left out."""
    import warnings

    from xlii.config import GlobalConfig, global_config_dir

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            raw = GlobalConfig.load(global_config_dir() / "config.json").porter_push_from
    except Exception:  # noqa: BLE001 — an unreadable config lists no folder
        return []
    out = []
    for entry in raw if isinstance(raw, list) else []:
        p = os.path.expanduser(str(entry or "").strip())
        if p and os.path.isabs(p) and not _odd(p):
            out.append(os.path.normpath(p))
    return out


def _roots(asker: str) -> list[tuple[str, str, str]]:
    """``(spelled root, real root, what)`` a push from *asker* may come from,
    in the order tried. A seat's area is opened from the resolved agents
    folder with ``O_NOFOLLOW`` below it (a link at ``<seat>/`` or
    ``downloads/`` is refused, never followed); a ``porter_push_from`` folder
    is the owner's own word, so its own path may be a link."""
    from xlii.project_paths import user_home, xlii_user_root

    agents = xlii_user_root() / "agents"
    real = os.path.realpath(agents)
    out: list[tuple[str, str, str]] = []
    if asker and asker != HOUSE:
        for sub in ("downloads", "desk"):
            out.append((str(agents / asker / sub), os.path.join(real, asker, sub), f"seat:{asker}/{sub}"))
    elif not asker:
        out.append((str(agents), real, "seats"))
    for p in push_from():
        out.append((p, os.path.realpath(p), "allow"))
    if not asker:
        out.append((str(user_home()), os.path.realpath(user_home()), "home"))
    return out


def _walk_open(top: str, parts: list[str]) -> int:
    """Open *parts* under the folder *top* (opened as given), never following
    a link at any level below it; the file ``O_NONBLOCK`` (no FIFO wait)."""
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in parts[:-1]:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    finally:
        os.close(fd)


def push_source(raw: Any, cap: int, *, asker: str = "") -> tuple[int, str, int]:
    """The file a push may send — ``(open descriptor, path, size)`` — or a
    refusal (review M1). *asker* is who the push is for: '' is the owner's
    own ``/play`` line; a seat's name is a push porter proposed for that
    seat's ask; ``house`` one it proposed for an ask no seat made. Every
    refusal before the file is known to be pushable is ONE line
    (:func:`push_rule`), whether or not the path exists; the size is named
    only once the rule passed (the cap)."""
    from xlii.config import global_config_dir
    from xlii.project_paths import agent_home, seat_slug, xlii_user_root
    from xlii.seat_caps import refuse_quarantine

    text = str(raw or "").strip()
    shown = tx.clean(text, 200) or "(no file)"
    refused = Refusal(f"refused: {shown} {NOT_PUSHABLE.format(rule=push_rule(asker))}")
    if not text or "\x00" in text or _odd(text):
        raise refused
    if asker and asker != HOUSE and (tx.seat_name_problem(asker) or seat_slug(asker) == PORTER):
        raise refused
    path = os.path.normpath(os.path.abspath(os.path.expanduser(text)))
    agents_real = os.path.realpath(xlii_user_root() / "agents")
    for top, real_top, what in _roots(asker):
        rel: Optional[tuple[str, ...]] = None
        for base in dict.fromkeys(b for b in (top, real_top) if b):
            with contextlib.suppress(ValueError):
                rel = Path(path).relative_to(base).parts
                break
        if not rel:
            continue
        opened_from = real_top or top
        if what == "seats":
            # the owner's own line: any seat's downloads/ or desk/, never porter's
            if len(rel) < 3 or rel[1] not in ("downloads", "desk") or tx.seat_name_problem(rel[0]) \
                    or seat_slug(rel[0]) == PORTER:
                continue
            opened_from = agents_real
        elif what.startswith("seat:"):
            opened_from = agents_real
            rel = (asker, what.rsplit("/", 1)[1], *rel)
        below = rel[2:] if what == "seats" or what.startswith("seat:") else rel
        if not below or any(p in ("", ".", "..") or p.startswith(".") for p in below):
            continue
        real = os.path.join(opened_from, *rel)
        spots = [global_config_dir(), agent_home(PORTER)]
        with contextlib.suppress(ImportError):
            from xlii import vault

            spots += [vault.VAULT_FILE, vault.KEY_FILE]
        if any(real == s2 or real.startswith(s2.rstrip(os.sep) + os.sep)
               for spot in spots for s2 in {os.path.abspath(spot), os.path.realpath(spot)}):
            raise refused
        if refuse_quarantine(real):
            raise refused
        if what == "allow" and asker and asker != HOUSE:
            from xlii.seat_caps import seat_area_refusal

            if seat_area_refusal(real, asker):
                raise refused                 # an allowlisted folder holding ANOTHER seat's area
        try:
            ffd = _walk_open(opened_from, list(rel))
        except OSError:
            raise refused from None
        st = os.fstat(ffd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            os.close(ffd)
            raise refused
        if st.st_size > cap:
            os.close(ffd)
            raise Refusal(f"refused: {shown} is {tx.human_size(st.st_size)} — over the cap porter_gb_per_add of "
                          f"{tx.human_size(cap)}")
        return ffd, real, st.st_size
    raise refused


def _chunks(fd: int, size: int) -> Iterator[bytes]:
    n = 0
    while True:
        chunk = os.read(fd, CHUNK)
        if not chunk:
            break
        n += len(chunk)
        if n > size:
            raise Refusal("the file grew while it was pushed")
        yield chunk
    if n != size:
        raise Refusal("the file changed while it was pushed")


def _exists_refusal(where: Where) -> Refusal:
    return Refusal(f"refused: {where.address} exists — porter never writes over a remote file; name a new one")


def v_push(a: argparse.Namespace) -> str:
    by = _owners_only(a, "push")
    where = parse_address(a.to, file=True)
    why = hidden_problem(where)
    if why:
        raise Refusal(why)
    st = tx.settings()
    asker = str(getattr(a, "asker", "") or "").strip()
    fd, path, size = push_source(a.file, _cap(st), asker=asker)
    try:
        c = connection(where)
        try:
            if not c.confined(where.path):
                raise Refusal(f"refused: {where.parent or '(the login home)'} on {where.conn} leads out of its login "
                              "home — porter writes under it only")
            try:
                is_dir, _sz = c.stat(where.parent)
            except FileNotFoundError:
                raise Refusal(f"refused: no folder {where.parent or '(the login home)'} on {where.conn} — porter "
                              "makes no remote folders") from None
            if not is_dir:
                raise Refusal(f"refused: {where.parent} on {where.conn} is not a folder")
            if c.exists(where.path):
                tx.ledger({"verb": "refused-exists", "file": path, "to": where.address, "by": by})
                raise _exists_refusal(where)
            with tx._ledger_lock():
                tx.ledger({"verb": "push", "file": path, "size": size, "to": where.address, "approved": "owner",
                           "by": by})
            try:
                sent = c.write_exclusive(where.path, _chunks(fd, size))
            except Exception as e:  # noqa: BLE001 — refused by name, ledgered
                left = str(getattr(e, "leftover", "") or "")
                tail = (f" — porter's temporary {where.scheme}://{where.conn}/{left} is left on the server; delete it "
                        "by hand" if left and left != where.path else
                        f" — the partial {where.address} is left on the server; delete it by hand" if left else "")
                err = (_exists_refusal(where) if isinstance(e, FileExistsError) else
                       e if isinstance(e, Refusal) else _remote_error(where, e))
                entry = {"verb": "push-failed", "file": path, "to": where.address,
                         "reason": "the name exists" if isinstance(e, FileExistsError) else str(err), "by": by}
                if left:
                    entry["leftover"] = left
                tx.ledger(entry)
                raise Refusal(f"{err}{tail}") from None
        finally:
            c.close()
    finally:
        os.close(fd)
    with tx._ledger_lock():
        tx.ledger({"verb": "push-done", "file": path, "size": sent, "to": where.address, "by": by})
    return (f"pushed {path} · {tx.human_size(sent)} → {where.address} — a new file; nothing on the remote was "
            "written over")


# --------------------------------------------------------------------------- #
#  the hand-off (W1's check, over a pull's inbox folder)
# --------------------------------------------------------------------------- #

def pull_done(iid: str) -> dict[str, Any]:
    """The ``pull-done`` ledger line of pull *iid*, or a refusal."""
    for e in tx.ledger_reversed():
        if e.get("inbox") != iid:
            continue
        if e.get("verb") == "pull-done" and e.get("source") == SOURCE:
            return e
        if e.get("verb") == "pull-failed":
            raise Refusal(f"refused: pull {iid} failed — nothing is handed off")
        if e.get("verb") == "pull":
            break
    raise Refusal(f"refused: pull {iid} is not a finished pull of porter's — a hand-off copies a finished pull only")


def v_handoff(a: argparse.Namespace) -> str:
    from xlii.instrument_scripts import sockseek as ss

    by, job_id = tx._handoff_authority(a)
    iid = str(a.id or "").strip()
    if not _ID.match(iid):
        raise Refusal("an id is the pull's <yyyymmdd>-<hhmmss>-<6 hex>, as the pull named it")
    seat = tx.receiving_seat(a.to)
    if by == "job":
        tx.approved_continuation(job_id, iid, seat, key="inbox", task=FETCH_TASK, intake="pull",
                                 by_hand=f"/play transfer handoff id={iid} to={seat}")
    done = pull_done(iid)
    folder = tx.inbox_folder(iid)
    if by == "job":
        tx.claim_job_handoff(job_id, iid, seat, key="inbox")
    pulled, size = str(done.get("file") or ""), done.get("size")
    entries = []
    for name, length, why in ss.inbox_entries(folder):
        if name == pulled:
            entries.append((name, size if isinstance(size, int) else length, why))
        else:
            entries.append((name, length, lambda: "not the file the pull brought in"))
    copied, held, dest = tx.handoff_entries(folder, entries, seat, _cap(tx.settings()), teller="the pull")
    entry: dict[str, Any] = {"verb": "handoff", "inbox": iid, "seat": seat, "to": str(dest),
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
    shown = ", ".join(f"downloads/{n}" for _f, n in copied[:6])
    tail = f" · held {len(held)} (named above), left in the inbox" if held else ""
    lines.append(f"handed off {len(copied)} file(s) to {seat}" + (f": {shown}" if shown else "") + tail)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's check of a proposed or refused step's params ('' when
    fine) — static: nothing is read from disk or sent."""
    try:
        if action_id in ("ls", "stat"):
            parse_address(params.get("address"), file=False)
        elif action_id == "pull":
            parse_address(params.get("from"), file=True)
            seat = str(params.get("for") or "").strip()
            if seat:
                why = tx.seat_name_problem(seat)
                if why:
                    return f"for={tx.clean(seat, 40)}: {why}"
        elif action_id == "push":
            where = parse_address(params.get("to"), file=True)
            why = hidden_problem(where)
            if why:
                return why
            if not str(params.get("file") or "").strip():
                return "name the local file to push"
            asker = str(params.get("asker") or "").strip()
            if asker and asker != HOUSE:
                why = tx.seat_name_problem(asker)
                if why:
                    return f"asker={tx.clean(asker, 40)}: {why}"
        elif action_id == "handoff":
            if not _ID.match(str(params.get("id") or "").strip()):
                return "an id is the pull's <yyyymmdd>-<hhmmss>-<6 hex>, as the pull named it"
            why = tx.seat_name_problem(str(params.get("to") or "").strip())
            if why:
                return f"to=: {why}"
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """The preview the face shows under a proposed ``/play transfer …`` line —
    read here, by code, from the line's own params and the owner's config;
    nothing is sent to the remote."""
    st = tx.settings()
    try:
        if action_id == "pull":
            where = parse_address(params.get("from"), file=True)
            spec = _spec(where)
            text = (f"pull {where.address} — connection {where.conn} ({_wire(spec)}) · one regular file into "
                    f"{tx.inbox_root()}/<a fresh id>/, never opened · refused over porter_gb_per_add of "
                    f"{st['gb_per_add']:g} GB (the server's size first, then the bytes as they arrive) · intakes "
                    f"today {tx.adds_today()} of {int(st['adds_per_day'])}")
            seat = str(params.get("for") or "").strip()
            if seat:
                text += (f" · for={tx.clean(seat, 40)}: a durable fetch-for-remote job then copies it into "
                         f"{tx.downloads_dir(seat)}/ if it passes the hand-off check — else it is held, named")
            return text
        if action_id == "push":
            where = parse_address(params.get("to"), file=True)
            why = hidden_problem(where)
            if why:
                return f"preview refused: {why}"
            spec = _spec(where)
            asker = str(params.get("asker") or "").strip()
            fd, path, size = push_source(params.get("file"), _cap(st), asker=asker)
            os.close(fd)
            how = ("created with O_EXCL" if where.scheme == "sftp"
                   else "sent under a temporary name and renamed onto it only while the name is still free")
            whose = (f" · for {tx.clean(asker, 40)}'s ask" if asker and asker != HOUSE
                     else " · for an ask no seat made" if asker else "")
            return (f"push {path} · {tx.human_size(size)} → {where.address} — connection {where.conn} "
                    f"({_wire(spec)}){whose} · only if no file has that name: {how}; porter never writes over a "
                    "remote file and makes no remote folders")
        if action_id == "handoff":
            seat = tx.clean(str(params.get("to") or ""), 40)
            return (f"hand off pull {tx.clean(str(params.get('id') or ''), 40)} to {seat}: its file is checked (the "
                    "suffix allowlist, its first bytes, the size cap, inside the inbox, no links) and COPIED to "
                    f"{tx.downloads_dir(seat) if seat else '<seat>/downloads'}/, or held in the inbox, named; the "
                    "inbox is never changed")
    except Refusal as e:
        return f"preview refused: {e}"
    return ""


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.transfer", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for name, fn in (("ls", v_ls), ("stat", v_stat)):
        s = sub.add_parser(name)
        s.add_argument("--address", default="")
        s.add_argument("--by", default="")
        s.set_defaults(verb_fn=fn)
    s = sub.add_parser("pull")
    s.add_argument("--from", dest="src", default="")
    s.add_argument("--by", default="")
    s.add_argument("--for", dest="for_seat", default="")
    s.set_defaults(verb_fn=v_pull)
    s = sub.add_parser("push")
    s.add_argument("--file", default="")
    s.add_argument("--to", default="")
    s.add_argument("--asker", default="")
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_push)
    s = sub.add_parser("handoff")
    s.add_argument("--id", required=True)
    s.add_argument("--to", required=True)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_handoff)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one verb; everything it prints passes :func:`scrub` first."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(_parser(), argv)
    sys.stdout.write(scrub(out.getvalue()))
    sys.stderr.write(scrub(err.getvalue()))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
