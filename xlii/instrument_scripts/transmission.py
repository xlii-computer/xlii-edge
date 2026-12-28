"""The ``transmission`` card's verbs: porter's downloader (proposals/porter.md W0).

``python -m xlii.instrument_scripts.transmission <verb> [args]`` speaks
Transmission's JSON-RPC itself (the bespoke protocol every daemon since 2.x
answers; 4.1's JSON-RPC 2.0 still accepts it), so no login ever rides a
command line:

* ``list`` — porter's torrents: id, name, % done, rates, ETA, ratio, state.
* ``info <id>`` — one torrent's files, total size and trackers.
* ``preview --magnet|--torrent`` — what an add would bring in; nothing sent.
* ``add --magnet <uri> | --torrent <file> --by <seat>`` — into a fresh
  quarantine folder, paused, the seed ratio set; started only once
  Transmission's own size reading is in and within the cap. The owner's
  approve only.
* ``pause <id>`` / ``resume <id>`` — resume checks the size cap first.
* ``remove --hash <h> | --id <n> --by <seat>`` — keeps the data, always; the
  owner's approve.
* ``add --result <rN> [--search <sN>]`` (W2) — a search result of porter's
  ``prowlarr`` card, resolved in code (``prowlarr.result_source``) into the
  same magnet or .torrent add.
* ``add … --for <seat>`` (W1) — the same add, which then posts the stock
  ``fetch-for`` durable job bound to the torrent's hash and that seat.
* ``done --hash <h>`` (W1) — the job's wait: 0 when complete, the retry signal
  (exit 75) while downloading, a refusal by name when gone, in local error,
  held over the cap or stalled.
* ``handoff --hash <h> --to <seat> --by owner|job`` (W1) — guard 4: each file
  of a finished torrent is checked (:data:`HANDOFF_ALLOW`, :data:`SIGNATURES`,
  :data:`HANDOFF_DENY`, the size cap, inside its inbox folder, opened without
  following a link) and COPIED into ``~/.xlii/agents/<seat>/downloads/``; the
  rest are held, named; one ledger line. ``--by job`` is proved by
  :func:`approved_continuation`.

The guard, in code (each is the proposal's numbered point):

* **8 — loopback, the vault, nothing in argv.** :class:`Rpc` connects to
  ``127.0.0.1``, ``::1`` or ``localhost`` only (anything else refused by name,
  even from the config), never follows a redirect, uses no proxy, waits 10 s
  at most, and does the ``X-Transmission-Session-Id`` 409 handshake. The login
  comes from the vault (ns ``transmission``) inside this process; the password
  goes only into the Authorization header, and every line this script prints
  is scrubbed of it (and of any ``Basic <token>``).
* **3 — quarantine.** Every add passes ``download-dir`` =
  ``~/.xlii/agents/porter/inbox/<fresh id>/`` (0700). No ``session-set``: the
  client refuses any method outside :data:`ALLOWED_METHODS`. Only porter's own
  torrents (their folder under the inbox) are shown or touched.
* **5 — nothing deleted.** ``torrent-remove`` is sent only with
  ``delete-local-data: false``; the client refuses anything else.
* **9 — caps.** ``porter_adds_per_day`` (counted from the ledger, under a
  lock with the add), ``porter_gb_per_add`` (a .torrent read by
  :func:`bdecode` before anything is sent, and EVERY add — magnet or
  .torrent — goes in paused and starts only when Transmission's own
  ``totalSize`` is known and within the cap; ``resume`` checks again, and a
  ``list`` pauses one found running over it) and ``porter_seed_ratio``
  (``seedRatioLimit`` + ``seedRatioMode: 1`` on every add; if that fails the
  torrent stays paused and the ledger says so). Over a cap is refused, the
  cap named.
* **10 — the ledger**: one JSON line per add (written as soon as
  Transmission took it), remove, seed-ratio failure, refusal over a cap,
  pause over a cap, fetch-for job posted and hand-off (copied, held and why),
  in ``~/.xlii/agents/porter/ledger.jsonl``.

Names, file lists and tracker messages are strangers' words: they are printed
with control characters stripped, and fenced as UNTRUSTED where they reach a
brain (``tool_handlers/plugins.py``, guard 6). :func:`check_params` and
:func:`preview_line` are the door's hooks (``instrument_run.play_line`` /
``proposal_preview``): a proposed line's params are checked here, and the
preview under it is read here.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import errno
import fcntl
import hashlib
import http.client
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import stat
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence
from urllib.parse import parse_qsl, urlsplit

from xlii.instrument_scripts import Parser, Refusal, input_file, play

__all__ = ["ALLOWED_METHODS", "HANDOFF_ALLOW", "HANDOFF_DENY", "SIGNATURES", "AuthRefused", "BdecodeError", "Rpc", "Unreachable",
           "approved_continuation", "bdecode", "check_magnet", "claim_job_handoff", "complete", "downloads_dir",
           "handoff_entries", "inbox_folder", "inbox_root", "ledger_path", "loopback_host", "main", "porter_area",
           "receiving_seat", "torrent_summary"]

PORTER = "porter"
RPC_PATH = "/transmission/rpc"
RPC_TIMEOUT_S = 10.0
VAULT_NS = "transmission"
USER_VAR = "TRANSMISSION_RPC_USER"
PASSWORD_VAR = "TRANSMISSION_RPC_PASSWORD"

# The only names the client will connect to, and what it connects to for each
# (``localhost`` is pinned to 127.0.0.1 so a hosts file cannot point it away).
LOOPBACK = {"127.0.0.1": "127.0.0.1", "::1": "::1", "localhost": "127.0.0.1"}

# Every method a verb sends. ``session-set`` (the daemon's own settings) is not
# here and never will be: porter tells Transmission where one add goes, never
# how the daemon runs.
ALLOWED_METHODS = frozenset({"torrent-get", "torrent-add", "torrent-set", "torrent-start",
                             "torrent-stop", "torrent-remove"})

MAX_TORRENT_BYTES = 10 * 1024 * 1024       # a .torrent read for its info dict
MAX_RESPONSE_BYTES = 16 * 1024 * 1024      # an RPC answer
MAX_DEPTH = 32                             # bencode nesting
MAX_NODES = 500_000                        # bencode values in one file
MAX_MAGNET = 8192
NAME_MAX = 200
FILES_SHOWN = 50
GB = 1_000_000_000

_DEFAULTS = {"adds_per_day": 10, "gb_per_add": 20.0, "seed_ratio": 1.0, "host": "127.0.0.1", "port": 9091,
             "grabs_per_day": 20}

# What a verb may print must never carry these (the vault password, the
# Authorization value); filled as the login is read.
_SECRETS: list[str] = []


# --------------------------------------------------------------------------- #
#  strangers' words
# --------------------------------------------------------------------------- #

def clean(text: Any, limit: int = NAME_MAX) -> str:
    """A stranger's string as one printable line: control and format
    characters (escapes, bidi overrides, zero-width) dropped, whitespace
    collapsed, at most *limit* characters."""
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp") or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


_BASIC = re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{4,}")


def scrub(text: str) -> str:
    """*text* with every known secret replaced, and any ``Basic <token>``
    whatever it holds — the last wall before a line leaves this process."""
    for s in _SECRETS:
        if s and len(s) >= 4:
            text = text.replace(s, "[secret]")
    return _BASIC.sub("Basic [secret]", text)


def human_size(n: Any) -> str:
    try:
        v = float(n)
    except (TypeError, ValueError):
        return "?"
    if v < 0:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1000 or unit == "TB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1000
    return "?"


# --------------------------------------------------------------------------- #
#  bencode — a small, bounded reader for a .torrent's info dict
# --------------------------------------------------------------------------- #

class BdecodeError(Refusal):
    """A .torrent that does not read as bencode within the bounds."""


class _Decoder:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.i = 0
        self.nodes = 0
        self.info_span: Optional[tuple[int, int]] = None

    def fail(self, why: str) -> BdecodeError:
        return BdecodeError(f"not a readable .torrent: {why} (at byte {self.i})")

    def value(self, depth: int) -> Any:
        if depth >= MAX_DEPTH:
            raise self.fail(f"nested deeper than {MAX_DEPTH}")
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise self.fail(f"more than {MAX_NODES} values")
        if self.i >= len(self.data):
            raise self.fail("ends early")
        c = self.data[self.i:self.i + 1]
        if c == b"i":
            end = self.data.find(b"e", self.i + 1, self.i + 2 + 24)
            if end < 0:
                raise self.fail("an integer without its end")
            raw = self.data[self.i + 1:end]
            if not re.fullmatch(rb"-?(0|[1-9][0-9]*)", raw) or raw == b"-0":
                raise self.fail("a malformed integer")
            self.i = end + 1
            return int(raw)
        if c.isdigit():
            colon = self.data.find(b":", self.i, self.i + 12)
            if colon < 0:
                raise self.fail("a string without its length")
            raw = self.data[self.i:colon]
            if not raw.isdigit() or (len(raw) > 1 and raw.startswith(b"0")):
                raise self.fail("a malformed string length")
            n = int(raw)
            start = colon + 1
            if start + n > len(self.data):
                raise self.fail("a string longer than the file")
            self.i = start + n
            return self.data[start:start + n]
        if c == b"l":
            self.i += 1
            out: list[Any] = []
            while True:
                if self.i >= len(self.data):
                    raise self.fail("a list without its end")
                if self.data[self.i:self.i + 1] == b"e":
                    self.i += 1
                    return out
                out.append(self.value(depth + 1))
        if c == b"d":
            self.i += 1
            d: dict[bytes, Any] = {}
            while True:
                if self.i >= len(self.data):
                    raise self.fail("a dictionary without its end")
                if self.data[self.i:self.i + 1] == b"e":
                    self.i += 1
                    return d
                key = self.value(depth + 1)
                if not isinstance(key, bytes):
                    raise self.fail("a dictionary key that is not a string")
                if key in d:
                    raise self.fail("a repeated dictionary key")
                start = self.i
                d[key] = self.value(depth + 1)
                if depth == 0 and key == b"info":
                    self.info_span = (start, self.i)
        raise self.fail(f"unexpected byte {c!r}")


def bdecode(data: bytes) -> Any:
    """Decode one bencoded value that is the whole of *data*, within
    :data:`MAX_DEPTH`, :data:`MAX_NODES` and :data:`MAX_TORRENT_BYTES`;
    anything else raises :class:`BdecodeError`."""
    if len(data) > MAX_TORRENT_BYTES:
        raise BdecodeError(f"not a readable .torrent: larger than {MAX_TORRENT_BYTES // (1024 * 1024)} MB")
    dec = _Decoder(bytes(data))
    value = dec.value(0)
    if dec.i != len(dec.data):
        raise dec.fail("bytes after the end")
    return value


def torrent_summary(data: bytes) -> dict[str, Any]:
    """A .torrent's name, total size, file count and v1 info hash, read here
    — nothing is sent anywhere to learn them."""
    dec = _Decoder(bytes(data))
    if len(data) > MAX_TORRENT_BYTES:
        raise BdecodeError(f"not a readable .torrent: larger than {MAX_TORRENT_BYTES // (1024 * 1024)} MB")
    top = dec.value(0)
    if dec.i != len(dec.data):
        raise dec.fail("bytes after the end")
    if not isinstance(top, dict) or not isinstance(top.get(b"info"), dict) or dec.info_span is None:
        raise BdecodeError("not a readable .torrent: no info dictionary")
    info = top[b"info"]
    name = clean(info.get(b"name", b"")) or "(no name)"
    files, single = info.get(b"files"), info.get(b"length")

    def _length(v: Any) -> int:
        if type(v) is not int or v < 0:          # bool is an int; a length is not
            raise BdecodeError("not a readable .torrent: a file length that is not a whole number")
        return v

    if files is not None and single is not None:
        # libtransmission falls back from one to the other; porter reads only an
        # info dict that says one thing, so the size it checks is the size it gets
        raise BdecodeError("not a readable .torrent: both a file list and a single length")
    if files is not None:
        if not isinstance(files, list) or not files:
            raise BdecodeError("not a readable .torrent: an empty or malformed file list")
        total = 0
        for f in files:
            if not isinstance(f, dict) or b"length" not in f:
                raise BdecodeError("not a readable .torrent: a file without a length")
            total += _length(f[b"length"])
        count = len(files)
    elif single is not None:
        total, count = _length(single), 1
    else:
        raise BdecodeError("not a readable .torrent: no file lengths (a v2-only torrent is not read here)")
    start, end = dec.info_span
    announce = [top.get(b"announce")] if isinstance(top.get(b"announce"), bytes) else []
    for tier in top.get(b"announce-list") or []:
        announce += [u for u in (tier if isinstance(tier, list) else []) if isinstance(u, bytes)]
    return {"name": name, "size": total, "files": count,
            "hash": hashlib.sha1(dec.data[start:end]).hexdigest(),  # noqa: S324 — BitTorrent's v1 info hash
            "hosts": list(dict.fromkeys(tracker_hosts([u.decode("utf-8", "replace") for u in announce[:20]])))}


# --------------------------------------------------------------------------- #
#  magnets
# --------------------------------------------------------------------------- #

_MAGNET = re.compile(r"^magnet:\?xt=urn:btih:([0-9A-Fa-f]{40}|[A-Za-z2-7]{32})(&[^\s]*)?$")


def check_magnet(uri: str) -> dict[str, Any]:
    """A magnet link porter will hand Transmission: it starts
    ``magnet:?xt=urn:btih:`` with a 40-hex or 32-base32 info hash, is one line
    of printable text, and is at most :data:`MAX_MAGNET` long. ``tr=`` and
    ``dn=`` are kept as given — xlii never opens them."""
    raw = str(uri or "")
    if len(raw) > MAX_MAGNET:
        raise Refusal(f"refused: a magnet is at most {MAX_MAGNET} characters")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Zs") for c in raw):
        raise Refusal("refused: a magnet is one word of printable text")
    m = _MAGNET.match(raw)
    if not m:
        raise Refusal("refused: not a magnet porter takes — it starts magnet:?xt=urn:btih: with a "
                      "40-hex or 32-base32 info hash")
    h = m.group(1)
    if len(h) == 32:
        try:
            h = binascii.hexlify(base64.b32decode(h.upper())).decode()
        except (binascii.Error, ValueError):
            raise Refusal("refused: the magnet's base32 info hash does not decode") from None
    dn = ""
    hosts: list[str] = []
    for k, v in parse_qsl(urlsplit(raw).query, keep_blank_values=True):
        if k == "dn" and v and not dn:
            dn = clean(v)
        elif k in ("tr", "ws", "as", "xs") and v:
            hosts.append(_flag_host(urlsplit(v).hostname or ""))
        elif k == "x.pe" and v:
            hosts.append(_flag_host(v.rsplit(":", 1)[0].strip("[]")))
    return {"hash": h.lower(), "name": dn, "xt": m.group(1), "hosts": [h for h in hosts if h]}


def _flag_host(host: str) -> str:
    """A tracker or peer host as the owner reads it: a private, loopback or
    link-local address (or a name for one) is flagged — a magnet can point a
    tracker announce at the owner's own network. Nothing is resolved."""
    h = clean(host, 120).lower()
    if not h:
        return ""
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        local = h == "localhost" or h.endswith((".localhost", ".local", ".lan", ".internal", ".home.arpa"))
        return f"{h} (a local name)" if local else h
    for flag, hit in (("loopback", ip.is_loopback), ("link-local", ip.is_link_local),
                      ("private", ip.is_private), ("unspecified", ip.is_unspecified)):
        if hit:
            return f"{h} ({flag})"
    return h


def tracker_hosts(urls: Sequence[Any]) -> list[str]:
    """Each tracker URL's host, flagged like a magnet's."""
    return [x for x in (_flag_host(urlsplit(str(u)).hostname or "") for u in urls) if x]


# --------------------------------------------------------------------------- #
#  the RPC client — loopback only
# --------------------------------------------------------------------------- #

def loopback_host(host: Any) -> str:
    """The address to connect to for *host*, or a refusal naming it."""
    h = str(host or "").strip()
    h = h[1:-1] if h.startswith("[") and h.endswith("]") else h
    if h.lower() not in LOOPBACK:
        raise Refusal(f"refused: RPC host {clean(h, 80)!r} is not loopback — porter speaks to "
                      "127.0.0.1, ::1 or localhost only (transmission_rpc_host)")
    return LOOPBACK[h.lower()]


def _port(port: Any) -> int:
    try:
        p = int(port)
    except (TypeError, ValueError):
        raise Refusal(f"refused: transmission_rpc_port is a port number, got {clean(port, 40)!r}") from None
    if not 1 <= p <= 65535:
        raise Refusal(f"refused: transmission_rpc_port {p} is not a port")
    return p


class AuthRefused(Refusal):
    """The daemon refused the login (HTTP 401) — a waiting job's ``auth``
    class: the runner may not be able to open the vault."""


class Unreachable(Refusal):
    """The daemon did not answer (not running, restarting, too slow) — a
    waiting job tries again later; every other refusal is final."""


class Rpc:
    """One daemon's RPC on loopback. ``call`` sends one method (from
    :data:`ALLOWED_METHODS`) and returns its ``arguments``, or raises a
    :class:`Refusal` whose line never carries the login."""

    def __init__(self, host: Any = "127.0.0.1", port: Any = 9091, *, user: str = "", password: str = "",
                 timeout: float = RPC_TIMEOUT_S) -> None:
        self.host = loopback_host(host)
        self.port = _port(port)
        self.timeout = float(timeout)
        self.session_id = ""
        self._auth = ""
        if user or password:
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            self._auth = f"Basic {token}"
            _SECRETS.extend(s for s in (password, token) if s)

    def call(self, method: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if method not in ALLOWED_METHODS:
            raise Refusal(f"refused: {method} is not a porter verb's method")
        args = dict(arguments or {})
        if method == "torrent-remove" and args.get("delete-local-data") is not False:
            raise Refusal("refused: a remove keeps the data — delete-local-data is always false")
        body = json.dumps({"method": method, "arguments": args}).encode()
        status, sid, data = self._post(body)
        if status == 409:
            # CSRF handshake: the daemon names the session id; send again with it
            if not sid or len(sid) > 256 or not sid.isprintable():
                raise Refusal("the RPC answered 409 without a usable session id")
            self.session_id = sid
            status, sid, data = self._post(body)
            if status == 409:
                raise Refusal("the RPC kept answering 409 (session id)")
        if status == 401:
            raise AuthRefused("the RPC refused the login (HTTP 401) — store it with "
                          f"`xlii auth set {VAULT_NS} {USER_VAR}` and `xlii auth set {VAULT_NS} {PASSWORD_VAR}`")
        if status == 403:
            raise Refusal("the RPC refused this client (HTTP 403) — Transmission's rpc-whitelist must "
                          "allow 127.0.0.1")
        if status != 200:
            raise Refusal(f"the RPC answered HTTP {status}")
        try:
            doc = json.loads(data.decode("utf-8", "replace"))
        except RecursionError:
            raise Refusal("the RPC's answer is nested too deep to read") from None
        except ValueError:
            raise Refusal("the RPC's answer is not JSON") from None
        if not isinstance(doc, dict):
            raise Refusal("the RPC's answer is not a JSON object")
        result = doc.get("result")
        if result != "success":
            raise Refusal(f"the RPC said: {clean(scrub(str(result)), 160) or 'no result'}")
        out = doc.get("arguments")
        return out if isinstance(out, dict) else {}

    def _post(self, body: bytes) -> tuple[int, str, bytes]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.session_id:
            headers["X-Transmission-Session-Id"] = self.session_id
        if self._auth:
            headers["Authorization"] = self._auth
        where = f"{self.host}:{self.port}" if ":" not in self.host else f"[{self.host}]:{self.port}"
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("POST", RPC_PATH, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise Refusal(f"the RPC's answer is larger than {MAX_RESPONSE_BYTES // (1024 * 1024)} MB")
            return resp.status, str(resp.getheader("X-Transmission-Session-Id") or "").strip(), data
        except ConnectionRefusedError:
            raise Unreachable(f"nothing answers on {where} — is transmission-daemon running with its RPC on?") from None
        except (socket.timeout, TimeoutError):
            raise Unreachable(f"the RPC on {where} did not answer within {self.timeout:.0f} s") from None
        except http.client.HTTPException as e:
            raise Refusal(f"the RPC on {where} did not speak HTTP ({type(e).__name__})") from None
        except OSError as e:
            raise Unreachable(f"the RPC on {where} could not be reached ({type(e).__name__}"
                              f"{', errno ' + str(e.errno) if e.errno else ''})") from None
        finally:
            conn.close()


# --------------------------------------------------------------------------- #
#  the owner's settings, porter's area, the ledger
# --------------------------------------------------------------------------- #

def settings() -> dict[str, Any]:
    """The owner's RPC address and caps from the GLOBAL config — a file no
    seat may write (``seat_caps.refuse_path``). A value of the wrong type
    falls back to its default; the host is checked where it is used."""
    import warnings

    from xlii.config import GlobalConfig, global_config_dir

    out = dict(_DEFAULTS)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            cfg = GlobalConfig.load(global_config_dir() / "config.json")
    except Exception:  # noqa: BLE001 — an unreadable config means the defaults
        return out
    pairs = (("adds_per_day", "porter_adds_per_day", int), ("gb_per_add", "porter_gb_per_add", float),
             ("seed_ratio", "porter_seed_ratio", float), ("port", "transmission_rpc_port", int),
             ("grabs_per_day", "porter_grabs_per_day", int))
    for key, attr, kind in pairs:
        v = getattr(cfg, attr, None)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            out[key] = kind(v)
    host = getattr(cfg, "transmission_rpc_host", None)
    if isinstance(host, str) and host.strip():
        out["host"] = host.strip()
    return out


def credentials() -> tuple[str, str]:
    """The RPC login from the vault (ns ``transmission``), read in this
    process — never from argv or the environment. Empty when unset."""
    try:
        from xlii.vault import Vault

        slot = Vault.unlock(create_if_missing=False).get(VAULT_NS)
    except Exception:  # noqa: BLE001 — no vault: no login; a 401 says how to store one
        return "", ""
    return str(slot.get(USER_VAR, "") or ""), str(slot.get(PASSWORD_VAR, "") or "")


def client() -> tuple[Rpc, dict[str, Any]]:
    st = settings()
    user, password = credentials()
    return Rpc(st["host"], st["port"], user=user, password=password), st


def porter_area() -> Path:
    """``~/.xlii/agents/porter/`` — porter's desk is ``desk/`` inside it, the
    only folder its write tools reach; the inbox and the ledger sit beside it."""
    from xlii.project_paths import xlii_user_root

    # not resolved: a link in porter's own place is refused by area_dir_fd,
    # never followed (W2 review M4)
    return xlii_user_root() / "agents" / PORTER


def inbox_root() -> Path:
    return porter_area() / "inbox"


def ledger_path() -> Path:
    return porter_area() / "ledger.jsonl"


def _private_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(p, 0o700)
    return p


def new_inbox_dir() -> Path:
    """A fresh folder for one add: ``inbox/<yyyymmdd-hhmmss>-<random>/``, 0700."""
    root = _private_dir(inbox_root())
    for _ in range(8):
        d = root / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            continue
        os.chmod(d, 0o700)
        return d
    raise Refusal("could not make a fresh inbox folder")


def _is_porters(t: dict[str, Any]) -> bool:
    dd = str(t.get("downloadDir") or "")
    if not dd:
        return False
    root = os.path.realpath(inbox_root())
    return os.path.realpath(dd).startswith(root + os.sep)


def area_dir_fd(*, create: bool = True) -> int:
    """Porter's area (``~/.xlii/agents/porter/``) opened as a folder, never
    through a link (W2 review M4): its ledger, lock, results and fetched
    .torrents are opened under this descriptor, so a link put in the area's
    place is refused by name, not written through. ``FileNotFoundError``
    when *create* is false and there is no area yet."""
    area = porter_area()
    if create:
        area.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            os.mkdir(area, 0o700)
    try:
        fd = os.open(area, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise
    except OSError:
        raise Refusal(f"refused: {area} is a link or not a folder — porter never writes or reads through one") from None
    if create:
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o700)
    return fd


def open_in_area(name: str, flags: int, mode: int = 0o600, *, sub: str = "") -> int:
    """Open *name* in porter's area (or its folder *sub*, made 0700), never
    following a link at the area, the folder or the file."""
    create = bool(flags & os.O_CREAT)
    top = area_dir_fd(create=create)
    try:
        where = top
        if sub:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(sub, 0o700, dir_fd=top)
            try:
                where = os.open(sub, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=top)
            except FileNotFoundError:
                raise
            except OSError:
                raise Refusal(f"refused: {porter_area() / sub} is a link or not a folder — porter never writes or "
                              "reads through one") from None
        try:
            return os.open(name, flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=where)
        except FileNotFoundError:
            raise
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.EMLINK):
                raise Refusal(f"refused: {porter_area() / sub / name} is a link — porter never follows one") from None
            raise
        finally:
            if where != top:
                os.close(where)
    finally:
        os.close(top)


def ledger(entry: dict[str, Any]) -> None:
    """Append one JSON line: the time, then *entry* (verb, hash, name, size,
    dir, approved, …). 0600, appended, never through a link (the area's
    included)."""
    line = json.dumps({"time": datetime.now().astimezone().isoformat(timespec="seconds"), **entry},
                      ensure_ascii=False, sort_keys=False)
    fd = open_in_area("ledger.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    try:
        os.write(fd, (scrub(line) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def _parse_line(raw: bytes) -> Optional[dict[str, Any]]:
    try:
        e = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return None
    return e if isinstance(e, dict) else None


def ledger_reversed(chunk: int = 65536) -> Iterator[dict[str, Any]]:
    """The ledger's lines newest first, read backwards from the end in
    chunks — a lookup of the last search or today's lines stops early instead
    of reading the whole file."""
    try:
        fd = open_in_area("ledger.jsonl", os.O_RDONLY)
    except FileNotFoundError:
        return
    try:
        pos = os.fstat(fd).st_size
        tail = b""
        while pos > 0:
            n = min(chunk, pos)
            pos -= n
            lines = (os.pread(fd, n, pos) + tail).split(b"\n")
            tail = lines[0]
            for raw in reversed(lines[1:]):
                e = _parse_line(raw) if raw.strip() else None
                if e is not None:
                    yield e
        if tail.strip():
            e = _parse_line(tail)
            if e is not None:
                yield e
    finally:
        os.close(fd)


def count_today(verb: str) -> int:
    """Ledger lines of *verb* dated today (local time), read from the end."""
    today = datetime.now().astimezone().date().isoformat()
    n = 0
    for e in ledger_reversed():
        day = str(e.get("time", ""))[:10]
        if day and day < today:
            break
        if e.get("verb") == verb and day == today:
            n += 1
    return n


INTAKE_VERBS = ("add", "get", "pull", "yt", "hf")  # a Transmission add, a Soulseek get (W3), a remote pull (W4), a
#                                              YouTube intake (G2, ytdlp_intake), a Hugging Face repo (hf_intake): one day cap


def adds_today() -> int:
    """Intakes in the ledger dated today (local time): Transmission's adds,
    sockseek's gets, the transfer card's pulls and the yt-dlp-intake card's
    YouTube intakes share ``porter_adds_per_day`` (guard 9 — W3, W4, G2)."""
    today = datetime.now().astimezone().date().isoformat()
    n = 0
    for e in ledger_reversed():
        day = str(e.get("time", ""))[:10]
        if day and day < today:
            break
        if e.get("verb") in INTAKE_VERBS and day == today:
            n += 1
    return n


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

_LIST_FIELDS = ["id", "name", "status", "percentDone", "rateDownload", "rateUpload", "eta", "uploadRatio",
                "totalSize", "metadataPercentComplete", "downloadDir", "hashString", "error", "errorString"]
_INFO_FIELDS = _LIST_FIELDS + ["files", "trackers", "trackerStats"]


def _cap_bytes(st: dict[str, Any]) -> int:
    return int(float(st["gb_per_add"]) * GB)


def _meta_done(t: dict[str, Any]) -> bool:
    try:
        return float(t.get("metadataPercentComplete", 1)) >= 1.0
    except (TypeError, ValueError):
        return False


def _size(t: dict[str, Any]) -> int:
    try:
        return max(int(t.get("totalSize") or 0), 0)
    except (TypeError, ValueError):
        return 0


def _eta(v: Any) -> str:
    try:
        s = int(v)
    except (TypeError, ValueError):
        return "?"
    if s < 0:
        return "—"
    h, rem = divmod(s, 3600)
    return f"{h}h{rem // 60:02d}m" if h else f"{rem // 60}m{rem % 60:02d}s"


def _state(t: dict[str, Any], held: bool) -> str:
    if held:
        return "held: over the size cap"
    if t.get("error"):
        return f"stalled: {clean(t.get('errorString'), 120) or 'error'}"
    if not _meta_done(t):
        return "metadata pending"
    status = t.get("status")
    try:
        done = float(t.get("percentDone", 0)) >= 1.0
    except (TypeError, ValueError):
        done = False
    if status == 0:
        return "done, paused" if done else "paused"
    if status in (5, 6):
        return "done, seeding"
    if status in (1, 2):
        return "verifying"
    if status == 3:
        return "waiting in the queue"
    if status == 4:
        return "downloading" if (t.get("rateDownload") or 0) > 0 else "stalled: nothing arriving"
    return "unknown state"


def _one(t: dict[str, Any], held: bool = False) -> str:
    try:
        pct = f"{float(t.get('percentDone', 0)) * 100:.0f}%"
    except (TypeError, ValueError):
        pct = "?%"
    try:
        ratio = f"{float(t.get('uploadRatio', 0)):.2f}"
    except (TypeError, ValueError):
        ratio = "?"
    return (f"{t.get('id')} · {clean(t.get('name')) or '(no name yet)'} · {pct} · "
            f"down {human_size(t.get('rateDownload'))}/s up {human_size(t.get('rateUpload'))}/s · "
            f"ETA {_eta(t.get('eta'))} · ratio {ratio} · {_state(t, held)} · hash {clean(t.get('hashString'), 64)}")


def _torrents(rpc: Rpc, fields: list[str], ids: Optional[list[Any]] = None) -> list[dict[str, Any]]:
    args: dict[str, Any] = {"fields": fields}
    if ids is not None:
        args["ids"] = ids
    got = rpc.call("torrent-get", args).get("torrents")
    return [t for t in got if isinstance(t, dict)] if isinstance(got, list) else []


def _hold_over_cap(rpc: Rpc, t: dict[str, Any], st: dict[str, Any]) -> bool:
    """A torrent of porter's running with a known size over the cap is
    paused (never removed) and ledgered; True when it is held."""
    size = _size(t)
    if not _meta_done(t) or size <= _cap_bytes(st):
        return False
    if t.get("status") != 0:
        rpc.call("torrent-stop", {"ids": [t.get("id")]})
        ledger({"verb": "pause-over-cap", "hash": str(t.get("hashString") or ""), "name": clean(t.get("name")),
                "size": size, "dir": str(t.get("downloadDir") or ""), "cap": "porter_gb_per_add",
                "cap_value": st["gb_per_add"], "by": "porter's code"})
    return True


def v_list(_a: argparse.Namespace) -> str:
    rpc, st = client()
    every = _torrents(rpc, _LIST_FIELDS)
    mine = [t for t in every if _is_porters(t)]
    others = len(every) - len(mine)
    tail = f" · {others} other torrent(s) are not porter's and are left alone" if others else ""
    if not mine:
        return f"no torrents in porter's inbox{tail}"
    lines = [f"porter's torrents ({len(mine)}){tail}"]
    for t in sorted(mine, key=lambda x: int(x.get("id") or 0)):
        lines.append(_one(t, held=_hold_over_cap(rpc, t, st)))
    return "\n".join(lines)


_HASH = re.compile(r"^[0-9a-f]{40}$")


def _ref(a: argparse.Namespace) -> Any:
    """The torrent a verb names: ``--hash`` (stable across daemon restarts)
    or the id."""
    h = str(getattr(a, "hash", "") or "").strip().lower()
    tid = getattr(a, "id", None)
    if h and tid is not None:
        raise Refusal("name the torrent by id or by hash, not both")
    if h:
        if not _HASH.match(h):
            raise Refusal("a hash is the torrent's 40-hex info hash (from list)")
        return h
    if tid is None:
        raise Refusal("name the torrent: id=<n> or hash=<40 hex>")
    return tid


def _mine(rpc: Rpc, ref: Any, fields: list[str]) -> dict[str, Any]:
    got = _torrents(rpc, fields, ids=[ref])
    if not got:
        raise Refusal(f"no torrent {ref} in Transmission")
    t = got[0]
    if isinstance(ref, str) and str(t.get("hashString") or "").lower() != ref:
        raise Refusal(f"no torrent {ref} in Transmission")
    if not _is_porters(t):
        raise Refusal(f"torrent {ref} is not in porter's inbox — it is the owner's own, left alone")
    return t


def v_info(a: argparse.Namespace) -> str:
    rpc, st = client()
    t = _mine(rpc, a.id, _INFO_FIELDS)
    held = _hold_over_cap(rpc, t, st)
    files = t.get("files") if isinstance(t.get("files"), list) else []
    lines = [_one(t, held), f"size {human_size(t.get('totalSize')) if _meta_done(t) else 'unknown (metadata pending)'}"
             f" · {len(files)} file(s) · in {t.get('downloadDir')}"]
    for f in files[:FILES_SHOWN]:
        if isinstance(f, dict):
            lines.append(f"  file {clean(f.get('name'))} · {human_size(f.get('length'))}")
    if len(files) > FILES_SHOWN:
        lines.append(f"  … and {len(files) - FILES_SHOWN} more")
    stats = {s.get("id"): s for s in (t.get("trackerStats") or []) if isinstance(s, dict)}
    for tr in (t.get("trackers") or [])[:20]:
        if not isinstance(tr, dict):
            continue
        said = clean((stats.get(tr.get("id")) or {}).get("lastAnnounceResult"), 160)
        lines.append(f"  tracker {clean(tr.get('announce'), 160)}" + (f" · last: {said}" if said else ""))
    return "\n".join(lines)


SOURCE_ONE = "give one of magnet=<uri>, torrent=<file> or result=<rN>"


def read_source(magnet: str = "", torrent: str = "", result: str = "", search: str = "", *,
                fetch: bool = False) -> tuple[str, dict[str, Any], bytes]:
    """``("magnet"|"torrent", summary, torrent bytes)`` for exactly one of a
    magnet, a .torrent path or a search result's r-id — checked, never sent
    to Transmission. ``summary["uri"]`` is the magnet an add sends. An r-id
    (W2) is resolved in code from porter's own search results
    (``prowlarr.result_source``); *fetch* lets that ask Prowlarr for the
    result's .torrent or magnet — a grab, so only the owner's approved add
    passes it (W2 review M1); a look or a proposal never does."""
    magnet, torrent, result = (magnet or "").strip(), (torrent or "").strip(), (result or "").strip()
    if sum(map(bool, (magnet, torrent, result))) != 1:
        raise Refusal(SOURCE_ONE)
    if (search or "").strip() and not result:
        raise Refusal("search= goes with result=<rN> only")
    if result:
        from xlii.instrument_scripts import prowlarr

        return prowlarr.result_source(result, search, fetch=fetch)
    if magnet:
        what = check_magnet(magnet)
        what["uri"] = magnet
        return "magnet", what, b""
    path = input_file(torrent)
    if not path.name.lower().endswith(".torrent"):
        raise Refusal(f"not a .torrent file: {torrent}")
    with path.open("rb") as fh:
        data = fh.read(MAX_TORRENT_BYTES + 1)
    return "torrent", torrent_summary(data), data


def _source(a: argparse.Namespace, *, fetch: bool = False) -> tuple[str, dict[str, Any], bytes]:
    return read_source(a.magnet, a.torrent, a.result, a.search, fetch=fetch)


def _check_day_cap(st: dict[str, Any], what: dict[str, Any], by: str) -> None:
    n, cap = adds_today(), int(st["adds_per_day"])
    if n >= cap:
        ledger({"verb": "refused-over-cap", "hash": what.get("hash", ""), "name": what.get("name", ""),
                "size": what.get("size"), "cap": "porter_adds_per_day", "cap_value": cap, "by": by})
        raise Refusal(f"refused: {n} adds today — the cap porter_adds_per_day is {cap}")


def _check_size_cap(st: dict[str, Any], what: dict[str, Any], by: str) -> None:
    size = what.get("size")
    claimed = (what.get("result") or {}).get("size")
    if what.get("result") and isinstance(claimed, int) and claimed > _cap_bytes(st) and not isinstance(size, int):
        # Prowlarr's figure is a stranger's claim: one over the cap refuses early;
        # one under it decides nothing (Transmission's own totalSize does)
        size = claimed
    if isinstance(size, int) and size > _cap_bytes(st):
        ledger({"verb": "refused-over-cap", "hash": what.get("hash", ""), "name": what.get("name", ""),
                "size": size, "cap": "porter_gb_per_add", "cap_value": st["gb_per_add"], "by": by})
        raise Refusal(f"refused: {what.get('name') or 'it'} is {human_size(size)} — over the cap "
                      f"porter_gb_per_add of {st['gb_per_add']:g} GB")


def preview_text(kind: str, what: dict[str, Any], st: Optional[dict[str, Any]] = None) -> str:
    """What an add brings in, as the owner reads it before approving: the
    name, the size (or "metadata pending"), the file count, the inbox it lands
    in and the tracker hosts (private, loopback and link-local ones flagged).
    Code renders this — never a seat's own words."""
    st = st or settings()
    n, cap = adds_today(), int(st["adds_per_day"])
    target = f"{inbox_root()}/<a fresh id>/"
    if what.get("result"):
        from xlii.instrument_scripts import prowlarr

        return f"{prowlarr.origin_text(what['result'])} · " + preview_text(
            kind, {k: v for k, v in what.items() if k != "result"}, st)
    hosts = what.get("hosts") or []
    trackers = f" · trackers {', '.join(hosts[:8])}" + (" …" if len(hosts) > 8 else "") if hosts else " · no trackers named"
    if kind == "magnet":
        return (f"magnet {what['hash']} · {what['name'] or '(no dn= name)'} · size: metadata pending — added paused, "
                f"started only once its size is within {st['gb_per_add']:g} GB · into {target}{trackers} · "
                f"adds today {n} of {cap}")
    size = what["size"]
    verdict = (f"over the cap porter_gb_per_add of {st['gb_per_add']:g} GB — an add is refused"
               if size > _cap_bytes(st) else f"within the {st['gb_per_add']:g} GB cap")
    return (f"torrent {what['hash']} · {what['name']} · {human_size(size)} in {what['files']} file(s) · "
            f"{verdict} · into {target}{trackers} · adds today {n} of {cap}")


def unresolved_preview(e: Refusal, st: Optional[dict[str, Any]] = None) -> str:
    """The preview of a result whose .torrent Prowlarr has not served: the
    search's own facts, the hash it must have, the rules the add keeps."""
    st = st or settings()
    return (f"{e} · added paused, started only once its size is within {st['gb_per_add']:g} GB · into "
            f"{inbox_root()}/<a fresh id>/ · adds today {adds_today()} of {int(st['adds_per_day'])}")


def v_preview(a: argparse.Namespace) -> str:
    """What an add would bring in — a look: a search result is read from the
    search alone, never fetched from Prowlarr (W2 review H1)."""
    from xlii.instrument_scripts.prowlarr import Unresolved

    try:
        kind, what, _data = _source(a)
    except Unresolved as e:
        return unresolved_preview(e)
    return preview_text(kind, what)


def _owners_only(a: argparse.Namespace, verb: str) -> str:
    by = str(getattr(a, "by", "") or "").strip()
    if by != "owner":
        raise Refusal(f"{verb} is the owner's approve — it runs from the owner's /play line only")
    return by


@contextlib.contextmanager
def _ledger_lock():
    """One add at a time: the day cap is checked, the add sent and the
    ledger written under an exclusive lock beside the ledger."""
    fd = open_in_area("ledger.lock", os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def v_add(a: argparse.Namespace) -> str:
    by = _owners_only(a, "add")
    for_seat = receiving_seat(a.for_seat) if str(a.for_seat or "").strip() else ""
    st = settings()
    if str(a.result or "").strip():
        # a result Prowlarr serves as a link is fetched here (a grab), so the
        # day cap is read before it is spent; it is checked again under the lock
        _check_day_cap(st, {"name": f"result {clean(a.result, 8)}"}, by)
    kind, what, data = _source(a, fetch=True)
    rpc = Rpc(st["host"], st["port"], **dict(zip(("user", "password"), credentials())))
    with _ledger_lock():
        _check_day_cap(st, what, by)
        _check_size_cap(st, what, by)
        dest = new_inbox_dir()
        # every add goes in paused: nothing moves until Transmission's own reading
        # of the size is in and within the cap (a .torrent's info dict can say
        # one size here and another to libtransmission)
        args: dict[str, Any] = {"download-dir": str(dest), "paused": True}
        if kind == "magnet":
            args["filename"] = str(what.get("uri") or a.magnet).strip()
        else:
            args["metainfo"] = base64.b64encode(data).decode("ascii")
        try:
            res = rpc.call("torrent-add", args)
        except Refusal:
            with contextlib.suppress(OSError):
                dest.rmdir()
            raise
        added = res.get("torrent-added")
        if not isinstance(added, dict):
            with contextlib.suppress(OSError):
                dest.rmdir()
            dup = res.get("torrent-duplicate")
            if isinstance(dup, dict):
                raise Refusal(f"already in Transmission as id {dup.get('id')} ({clean(dup.get('name'))}) — "
                              "nothing added")
            raise Refusal("the RPC did not say what it added")
        tid = added.get("id")
        name = what.get("name") or clean(added.get("name"))
        entry = {"verb": "add", "hash": str(added.get("hashString") or what.get("hash") or "").lower(), "name": name,
                 "size": what.get("size"), "files": what.get("files"), "dir": str(dest), "from": kind,
                 "approved": "owner", "by": by, "id": tid}
        if for_seat:
            entry["for"] = for_seat
        if what.get("result"):
            entry["result"] = f"{what['result']['search']}.{what['result']['rid']}"
        ledger(entry)                               # the add is on the ledger before anything else can fail
    fetch = _post_fetch_for(entry, for_seat) if for_seat else ""
    try:
        rpc.call("torrent-set", {"ids": [tid], "seedRatioLimit": float(st["seed_ratio"]), "seedRatioMode": 1})
    except Refusal as e:
        with contextlib.suppress(Refusal):
            rpc.call("torrent-stop", {"ids": [tid]})
        why = clean(str(e), 160)
        ledger({**entry, "verb": "seed-ratio-failed", "state": "paused", "reason": why})
        return (f"added {name or entry['hash']} (id {tid}) into {dest} but paused: the seed ratio could not be set "
                f"({why}){fetch}")
    return _start_if_within_cap(rpc, st, tid, name or entry["hash"], dest) + fetch


def _start_if_within_cap(rpc: Rpc, st: dict[str, Any], tid: Any, name: str, dest: Path) -> str:
    """Start a just-added torrent only when Transmission's own size is known
    and within the cap; otherwise it stays paused and the line says why."""
    got = _torrents(rpc, _LIST_FIELDS, ids=[tid])
    t = got[0] if got else {}
    ratio = f"seed ratio {st['seed_ratio']:g}"
    if not t or not _meta_done(t):
        return (f"added {name} (id {tid}) paused into {dest} — metadata pending; its size is checked against "
                f"{st['gb_per_add']:g} GB before it starts (resume) · {ratio}")
    size = _size(t)
    if size > _cap_bytes(st):
        ledger({"verb": "refused-over-cap", "hash": str(t.get("hashString") or ""), "name": clean(t.get("name")),
                "size": size, "dir": str(dest), "cap": "porter_gb_per_add", "cap_value": st["gb_per_add"],
                "by": "porter's code", "state": "paused"})
        return (f"added {name} (id {tid}) paused into {dest} — Transmission reads it as {human_size(size)}, over "
                f"the cap porter_gb_per_add of {st['gb_per_add']:g} GB; it stays paused · {ratio}")
    rpc.call("torrent-start", {"ids": [tid]})
    return f"added {name} (id {tid}) · {human_size(size)} → {dest} · started · {ratio}"


def v_pause(a: argparse.Namespace) -> str:
    rpc, _st = client()
    t = _mine(rpc, a.id, _LIST_FIELDS)
    rpc.call("torrent-stop", {"ids": [t.get("id")]})
    return f"paused {t.get('id')} · {clean(t.get('name'))}"


def v_resume(a: argparse.Namespace) -> str:
    rpc, st = client()
    t = _mine(rpc, a.id, _LIST_FIELDS)
    tid = t.get("id")
    if not _meta_done(t):
        raise Refusal(f"refused: {tid} is waiting on its metadata — its size is unknown, so the cap cannot be "
                      "checked yet (Transmission fetches a paused magnet's metadata from 4.0.1 on); look again")
    _check_size_cap(st, {"hash": str(t.get("hashString") or ""), "name": clean(t.get("name")),
                         "size": _size(t)}, "porter")
    rpc.call("torrent-start", {"ids": [tid]})
    return f"resumed {tid} · {clean(t.get('name'))} · {human_size(t.get('totalSize'))}"


def v_remove(a: argparse.Namespace) -> str:
    by = _owners_only(a, "remove")
    rpc, _st = client()
    t = _mine(rpc, _ref(a), _LIST_FIELDS)
    tid = t.get("id")
    rpc.call("torrent-remove", {"ids": [tid], "delete-local-data": False})
    ledger({"verb": "remove", "hash": str(t.get("hashString") or ""), "name": clean(t.get("name")),
            "size": t.get("totalSize"), "dir": str(t.get("downloadDir") or ""), "approved": "owner", "by": by,
            "id": tid, "data": "kept"})
    return (f"removed {tid} · {clean(t.get('name'))} ({t.get('hashString')}) from Transmission — its files stay in "
            f"{t.get('downloadDir')}")


# --------------------------------------------------------------------------- #
#  Doctor: is the daemon's RPC reachable from the LAN? (W2, read-only)
# --------------------------------------------------------------------------- #

def daemon_settings_files() -> list[Path]:
    """Where a transmission-daemon keeps its ``settings.json``: the owner's
    own (a user unit), Debian's system service, and Arch/Fedora's."""
    from xlii.project_paths import xdg_config_home

    return [xdg_config_home() / "transmission-daemon" / "settings.json",
            Path("/etc/transmission-daemon/settings.json"),
            Path("/var/lib/transmission-daemon/.config/transmission-daemon/settings.json"),
            Path("/var/lib/transmission/.config/transmission-daemon/settings.json")]


_LOOPBACK_NAMES = ("127.0.0.1", "::1", "localhost")


def rpc_exposure(paths: Optional[Sequence[Path]] = None) -> tuple[list[tuple[str, str, str]], list[str]]:
    """``([(file, level, problem)], [file it could not read])`` — each
    readable daemon ``settings.json`` read (at most 1 MB; never written, the
    daemon never asked). ``warn``: the RPC is bound beyond loopback (the
    daemon's default is 0.0.0.0) AND its whitelist is off or lets in a
    non-loopback address — the LAN can reach it — or it asks no login.
    ``note``: bound to all interfaces with a loopback-only whitelist. The
    RPC's own ``session-get`` does not report the bind address, so the file
    is the only place to read it."""
    found: list[tuple[str, str, str]] = []
    unreadable: list[str] = []
    for path in (daemon_settings_files() if paths is None else paths):
        try:
            if not path.is_file():
                continue
            with open(path, "rb") as fh:
                raw = fh.read(1_000_000)
            doc = json.loads(raw.decode("utf-8", "replace"))
        except PermissionError:
            unreadable.append(str(path))
            continue
        except (OSError, ValueError, RecursionError):
            found.append((str(path), "warn", "does not read as JSON (or is larger than 1 MB)"))
            continue
        if not isinstance(doc, dict) or doc.get("rpc-enabled") is False:
            continue
        bind = str(doc.get("rpc-bind-address") or "0.0.0.0").strip()
        if bind.lower() not in _LOOPBACK_NAMES:
            wl_on = doc.get("rpc-whitelist-enabled", True) is not False
            wl = [w.strip() for w in str(doc.get("rpc-whitelist") or "127.0.0.1,::1").split(",") if w.strip()]
            wide = [w for w in wl if w.lower() not in _LOOPBACK_NAMES]
            if not wl_on or wide:
                why = " with no whitelist" if not wl_on else f" and its whitelist lets in {clean(', '.join(wide), 80)}"
                found.append((str(path), "warn", f"the RPC listens on {clean(bind, 60)}{why} — the LAN can reach it; "
                                                 "set \"rpc-bind-address\": \"127.0.0.1\""))
            else:
                found.append((str(path), "note", f"the RPC is bound to {clean(bind, 60)} (all interfaces); the "
                                                 "whitelist keeps the LAN out — binding 127.0.0.1 is still better"))
        if doc.get("rpc-authentication-required") is not True:
            found.append((str(path), "warn", "the RPC asks no login — set \"rpc-authentication-required\": true "
                                             "with rpc-username / rpc-password (and the same login in the vault)"))
    return found, unreadable


# --------------------------------------------------------------------------- #
#  W1 — the hand-off: done, the check, the copy (proposals/porter.md guard 4)
# --------------------------------------------------------------------------- #

FETCH_FOR = "fetch-for"            # the stock durable task an add for=<seat> posts
JOB_VAR = "XLII_JOB_ID"            # set by the durable runner on every step it starts
EX_TEMPFAIL = 75                   # "try later" (xlii/failure_class.py)
RETRY_EVERY_S = 60
STALL_S = 12 * 3600                # a running torrent with no activity this long has stalled
HEAD_BYTES = 64                    # the first bytes a hand-off reads before the copy
_EXIT: list[int] = []              # a verb's own exit code (done: still waiting)

# The hand-off allowlist, in one place: a suffix (lower case) and the kind of
# first bytes it must carry. Anything not here is held.
HANDOFF_ALLOW: dict[str, str] = {
    # audio
    ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".oga": "ogg", ".opus": "ogg", ".wav": "wav", ".m4a": "mp4",
    # video
    ".mp4": "mp4", ".m4v": "mp4", ".mkv": "ebml", ".webm": "ebml",
    # images
    ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".webp": "webp",
    # documents
    ".pdf": "pdf", ".epub": "epub",
    # plain text
    ".txt": "text", ".md": "text", ".nfo": "text", ".lrc": "text", ".srt": "text",
}

# What a held file is, by its suffix — never on the allowlist, named so the
# owner reads why (an epub is a zip that passes its own check, above).
HANDOFF_DENY: dict[str, tuple[str, ...]] = {
    "an archive": (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".zst", ".lz",
                   ".lzma", ".z", ".cab", ".arj", ".lzh", ".ace", ".cpio", ".r00", ".r01", ".001"),
    "an executable": (".exe", ".dll", ".msi", ".msp", ".com", ".scr", ".pif", ".cpl", ".sys", ".bin", ".elf",
                      ".so", ".dylib", ".app", ".apk", ".jar", ".deb", ".rpm", ".appimage", ".run", ".out"),
    "a script": (".sh", ".bash", ".zsh", ".fish", ".csh", ".ksh", ".py", ".pyw", ".pl", ".rb", ".php", ".lua",
                 ".js", ".mjs", ".vbs", ".vbe", ".wsf", ".wsh", ".ps1", ".psm1", ".bat", ".cmd", ".hta", ".reg",
                 ".command", ".scpt"),
    "a shortcut": (".lnk", ".desktop", ".url", ".webloc", ".inetloc", ".scf"),
    "a disk image": (".iso", ".img", ".dmg", ".vhd", ".vhdx", ".vmdk", ".qcow2", ".vdi", ".toast", ".nrg",
                     ".cue", ".mdf", ".mds"),
}

# First bytes a hand-off names when they are not what the suffix says.
_KNOWN_HEADS: tuple[tuple[bytes, str], ...] = (
    (b"MZ", "a Windows executable (MZ)"), (b"\x7fELF", "an ELF executable"),
    (b"\xcf\xfa\xed\xfe", "a Mach-O executable"), (b"\xca\xfe\xba\xbe", "a Mach-O or Java executable"),
    (b"#!", "a script (#!)"), (b"PK\x03\x04", "a zip archive"), (b"Rar!", "a RAR archive"),
    (b"7z\xbc\xaf\x27\x1c", "a 7z archive"), (b"\x1f\x8b", "a gzip archive"), (b"BZh", "a bzip2 archive"),
    (b"\xfd7zXZ\x00", "an xz archive"), (b"\x28\xb5\x2f\xfd", "a zstd archive"),
)


def _epub_head(head: bytes) -> bool:
    """An epub's first zip entry is ``mimetype``, stored (not compressed), with
    no extra field, holding ``application/epub+zip`` (the OCF container rule)."""
    return (head[:4] == b"PK\x03\x04" and head[8:10] == b"\x00\x00" and head[26:28] == b"\x08\x00"
            and head[28:30] == b"\x00\x00" and head[30:38] == b"mimetype" and head[38:58] == b"application/epub+zip")


def _mp3_head(h: bytes) -> bool:
    """An ID3v2 tag, or a whole valid MPEG audio frame header — the 11-bit sync
    alone is not enough (review L6: ``FF FB <html>`` is not audio): a version
    that is not reserved, a layer that is not reserved, a bitrate index not 0
    (free) or 15 (bad), a sample-rate index not 3, an emphasis not 2."""
    if h[:3] == b"ID3":
        return True
    if len(h) < 4 or h[0] != 0xFF or (h[1] & 0xE0) != 0xE0:
        return False
    version, layer = (h[1] >> 3) & 3, (h[1] >> 1) & 3
    bitrate, rate = h[2] >> 4, (h[2] >> 2) & 3
    return version != 1 and layer != 0 and bitrate not in (0, 15) and rate != 3 and (h[3] & 3) != 2


SIGNATURES: dict[str, Any] = {
    "mp3": _mp3_head,
    "flac": lambda h: h[:4] == b"fLaC",
    "ogg": lambda h: h[:4] == b"OggS",
    "wav": lambda h: h[:4] == b"RIFF" and h[8:12] == b"WAVE",
    "mp4": lambda h: h[4:8] == b"ftyp",
    "ebml": lambda h: h[:4] == b"\x1a\x45\xdf\xa3",
    "png": lambda h: h[:8] == b"\x89PNG\r\n\x1a\n",
    "jpeg": lambda h: h[:3] == b"\xff\xd8\xff",
    "gif": lambda h: h[:6] in (b"GIF87a", b"GIF89a"),
    "webp": lambda h: h[:4] == b"RIFF" and h[8:12] == b"WEBP",
    "pdf": lambda h: h[:5] == b"%PDF-",
    "epub": _epub_head,                      # and every member checked (_epub_problem)
    "text": lambda h: b"\x00" not in h,      # and the whole file UTF-8 without a NUL, checked as it is copied
}

EPUB_MEMBERS_MAX = 20_000


def _what_head(head: bytes) -> str:
    for magic, what in _KNOWN_HEADS:
        if head.startswith(magic):
            return what
    return ""


def suffix_verdict(name: str) -> tuple[str, str]:
    """``(kind, '')`` for a name whose suffix is on the hand-off allowlist,
    else ``('', why it is held)``."""
    suffix = os.path.splitext(name)[1].lower()
    kind = HANDOFF_ALLOW.get(suffix, "")
    if kind:
        return kind, ""
    for what, suffixes in HANDOFF_DENY.items():
        if suffix in suffixes:
            return "", f"{what} ({suffix}) — never handed off"
    return "", f"{clean(suffix, 20) or 'no suffix'} is not on the hand-off allowlist"


def head_verdict(kind: str, suffix: str, head: bytes) -> str:
    """'' when *head* (a file's first bytes) is what *kind* starts with, else
    why it is held: a PE or ELF inside an ``.mp3`` is named as one."""
    if SIGNATURES[kind](head):
        return ""
    what = _what_head(head)
    if kind == "epub" and head[:4] == b"PK\x03\x04":
        return "a zip archive without an epub's stored mimetype entry first — held as an archive"
    if kind == "text":
        return "not plain text (a NUL byte)"
    if kind == "mp3" and not what and head[:2] and head[0] == 0xFF:
        return "its first bytes are not a valid MPEG audio frame header, not .mp3"
    return f"its first bytes are {what or 'not ' + suffix.lstrip('.') + ' data'}, not {suffix}"


def _epub_problem(fd: int) -> str:
    """'' for an epub whose members are a book's, else why it is held: a
    member that is an executable, a script (``.js`` too), a shortcut, an
    archive or a disk image, a symlink, or a path that leaves the book."""
    import zipfile

    try:
        with os.fdopen(os.dup(fd), "rb") as fh, zipfile.ZipFile(fh) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, EOFError, RuntimeError):
        return "not a readable epub (its zip does not read)"
    if len(infos) > EPUB_MEMBERS_MAX:
        return f"an epub of more than {EPUB_MEMBERS_MAX} members"
    for zi in infos:
        name = zi.filename
        parts = re.split(r"[\\/]", name)
        if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name) or ".." in parts or "\x00" in name:
            return f"an epub with a member whose path leaves the book ({clean(name, 80)})"
        if (zi.external_attr >> 16) & 0o170000 == 0o120000:
            return f"an epub holding a symlink ({clean(name, 80)})"
        suffix = os.path.splitext(name)[1].lower()
        for what, suffixes in HANDOFF_DENY.items():
            if suffix in suffixes:
                return f"an epub holding {what} ({clean(name, 80)})"
    return ""


def receiving_seat(name: Any) -> str:
    """The seat a hand-off may go to: a roster seat by its exact name, not
    porter, and not a ``traffic`` seat — refused by name otherwise."""
    seat = str(name or "").strip()
    why = seat_name_problem(seat)
    if why:
        raise Refusal(f"refused: {why}")
    try:
        from xlii.roster import load_roster

        seats = load_roster().seats
    except Exception:  # noqa: BLE001 — an unreadable roster names no seat
        seats = {}
    found = seats.get(seat)
    if found is None:
        raise Refusal(f"refused: {seat} is not a seat on the roster — a hand-off goes to a roster seat")
    if bool(getattr(found, "traffic", False)):
        raise Refusal(f"refused: {seat} is a traffic seat — files leave the traffic seats, never go to one")
    return seat


def seat_name_problem(seat: str) -> str:
    """The static check of a ``for=`` / ``to=`` seat name ('' when fine)."""
    from xlii.seat_look import valid_seat_name

    if not seat:
        return "name the seat the files go to"
    if seat.lower() == PORTER:
        return "the files go to another seat, never back to porter"
    if not valid_seat_name(seat) or seat.lower() == "owner":
        return f"{clean(seat, 40)!r} is not a seat name"
    return ""


def downloads_dir(seat: str) -> Path:
    """``~/.xlii/agents/<seat>/downloads/`` — where a hand-off copies to,
    resolved without a desk (a durable job has none)."""
    from xlii.project_paths import agent_home

    return agent_home(seat) / "downloads"


def _ready_downloads(seat: str) -> Path:
    d = downloads_dir(seat)
    d.parent.mkdir(parents=True, exist_ok=True)
    if d.is_symlink():
        raise Refusal(f"refused: {d} is a symlink — a hand-off never writes through a link")
    d.mkdir(mode=0o700, exist_ok=True)
    if not d.is_dir():
        raise Refusal(f"refused: {d} is not a folder")
    return d


def ledger_entries() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        fd = open_in_area("ledger.jsonl", os.O_RDONLY)
    except FileNotFoundError:
        return out
    with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
    return out


def _post_fetch_for(entry: dict[str, Any], seat: str) -> str:
    """After an owner-approved add for=<seat>: post the stock ``fetch-for``
    durable job bound to the torrent's hash and that seat, and ledger it — the
    one line a job's hand-off is later proved against. The tail of the add's
    answer."""
    h = str(entry.get("hash") or "")
    if not _HASH.match(h):
        ledger({"verb": "fetch-for-failed", "hash": h, "for": seat, "reason": "no 40-hex info hash"})
        return " · no fetch-for job: Transmission named no 40-hex hash; hand off by hand once done"
    try:
        from xlii import job_runs
        from xlii.tasks.store import load_stock_pipeline

        rec = job_runs.post(load_stock_pipeline(FETCH_FOR), {"hash": h, "seat": seat},
                            project_root=porter_area(), xli_dir=None,
                            options={"yes": True, "confirm_shell": True},
                            posted_by=f"transmission add for={seat} (the owner's approve)")
    except Exception as e:  # noqa: BLE001 — the add stands; the hand-off is the owner's by hand
        why = clean(f"{type(e).__name__}: {e}", 160)
        ledger({"verb": "fetch-for-failed", "hash": h, "for": seat, "reason": why})
        return (f" · no fetch-for job ({why}); once done: /play transmission handoff hash={h} to={seat}")
    with _ledger_lock():
        ledger({"verb": FETCH_FOR, "hash": h, "for": seat, "job": rec["id"], "approved": "owner",
                "by": entry.get("by")})
    return (f" · fetch-for {seat}: durable job {rec['id']} hands the files that pass the check to "
            f"{downloads_dir(seat)}/ once done (jobs://{rec['id']})")


def _wait(status: str, cls: str = "transient") -> str:
    """A ``done`` that is not done yet: the status on stderr (the job's last
    retry error — never a stranger's name), the retry signal as the last
    stdout line, exit 75."""
    print(status, file=sys.stderr)
    _EXIT.append(EX_TEMPFAIL)
    return f"xlii: retry {RETRY_EVERY_S} {cls}"


def _pct(t: dict[str, Any]) -> float:
    try:
        return float(t.get("percentDone") or 0)
    except (TypeError, ValueError):
        return 0.0


def _left(t: dict[str, Any]) -> int:
    """``leftUntilDone`` in bytes; -1 when Transmission did not say."""
    v = t.get("leftUntilDone")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return -1
    return int(v)


def complete(t: dict[str, Any]) -> bool:
    """Transmission says the torrent is done: its metadata is in, ``percentDone``
    is 1 AND ``leftUntilDone`` is 0 (a float of 0.99999 is not done)."""
    return _meta_done(t) and _pct(t) >= 1.0 and _left(t) == 0


def _pct_text(t: dict[str, Any]) -> str:
    """The percentage as the owner reads it: never 100% until it is done."""
    if complete(t):
        return "100%"
    v = min(_pct(t) * 100, 99.9)
    return f"{v:.1f}%" if v >= 99 else f"{v:.0f}%"


# A done's status in a fixed vocabulary: it lands in the job record, which is
# never given a stranger's words (review L3) — no torrent name, no tracker text.
_STATUS_WORDS = {0: "paused", 1: "waiting to verify", 2: "verifying", 3: "queued", 4: "downloading",
                 5: "waiting to seed", 6: "seeding"}

_DONE_FIELDS = _LIST_FIELDS + ["activityDate", "addedDate", "leftUntilDone", "files"]
_HANDOFF_FIELDS = _LIST_FIELDS + ["files", "fileStats", "wanted", "leftUntilDone"]


def v_done(a: argparse.Namespace) -> str:
    """The fetch-for job's wait: 0 when Transmission says the torrent is
    complete; the retry signal (exit 75) while it downloads, is queued or
    verifying, waits on its metadata or the daemon does not answer (class
    ``auth`` when the daemon refuses the login); a refusal by name when it is
    gone, in local error, held over the cap or stalled. Every line it prints
    uses a fixed vocabulary — the hash, sizes, percentages — never the
    torrent's name or Transmission's message, which are strangers' words."""
    h = str(a.hash or "").strip().lower()
    if not _HASH.match(h):
        raise Refusal("a hash is the torrent's 40-hex info hash")
    try:
        rpc, st = client()
        got = _torrents(rpc, _DONE_FIELDS, ids=[h])
    except Unreachable as e:
        return _wait(f"waiting: {e}")
    except AuthRefused:
        return _wait("waiting: Transmission refused the login (HTTP 401) — the runner can't read the vault: see "
                     f"`xlii job runner status`; the login is `xlii auth set {VAULT_NS} {USER_VAR}` / "
                     f"`{PASSWORD_VAR}`", "auth")
    t = next((x for x in got if str(x.get("hashString") or "").lower() == h), None)
    if t is None:
        raise Refusal(f"torrent {h} is no longer in Transmission — removed while the job waited; nothing to hand off")
    if not _is_porters(t):
        raise Refusal(f"torrent {h} is not in porter's inbox — it is the owner's own, left alone")
    if t.get("error") == 3:
        raise Refusal(f"stalled: Transmission reports a local error on torrent {h} (disk or permissions) — its "
                      "own message is in `/play transmission list`")
    if _meta_done(t) and _size(t) > _cap_bytes(st):
        raise Refusal(f"held: torrent {h} is {human_size(_size(t))}, over the cap porter_gb_per_add of "
                      f"{st['gb_per_add']:g} GB — it stays paused; nothing to hand off")
    files = t.get("files") if isinstance(t.get("files"), list) else []
    if complete(t):
        return f"done: torrent {h} · {human_size(_size(t))} · {len(files)} file(s)"
    status = t.get("status")
    if not _meta_done(t):
        words = "metadata pending"
    elif status == 4 and not (t.get("rateDownload") or 0):
        words = "downloading, nothing arriving"
    else:
        words = _STATUS_WORDS.get(status if isinstance(status, int) else -1, "unknown state")
    last = 0.0
    for k in ("activityDate", "addedDate"):
        try:
            last = max(last, float(t.get(k) or 0))
        except (TypeError, ValueError):
            continue
    # only a torrent that is downloading can stall; queued (3), waiting to
    # verify (1), verifying (2) and paused (0) keep waiting until `for` ends it
    if status == 4 and last > 0 and time.time() - last > STALL_S:
        raise Refusal(f"stalled: nothing arrived for {(time.time() - last) / 3600:.0f}h — torrent {h} at "
                      f"{_pct_text(t)} ({words})")
    return _wait(f"waiting: {_pct_text(t)} · {words} · ETA {_eta(t.get('eta'))} · torrent {h}")


def _handoff_authority(a: argparse.Namespace) -> tuple[str, str]:
    """``('owner', '')`` from the owner's /play line, ``('job', <id>)`` from a
    durable step (the id the runner set in its env) — anything else refused."""
    by = str(getattr(a, "by", "") or "").strip()
    if by == "owner":
        return "owner", ""
    if by == "job":
        return "job", str(os.environ.get(JOB_VAR) or "").strip()
    raise Refusal("handoff is the owner's approve — it runs from the owner's /play line, or as the fetch-for "
                  "job an owner-approved add posted")


_JOB_HANDOFF_VERBS = ("handoff", "handoff-started")


def approved_continuation(job_id: str, h: str, seat: str, *, key: str = "hash",
                          task: str = FETCH_FOR, intake: str = "", by_hand: str = "") -> dict[str, Any]:
    """Prove a durable step's hand-off is the continuation of an intake the
    owner approved: the job is a running *task* (``fetch-for``, W3's
    ``fetch-for-soulseek`` or W4's ``fetch-for-remote``) bound to exactly this
    *key* (a torrent's hash, a Soulseek get's or a pull's inbox id) and seat, the ledger (porter's code's alone)
    carries the line that intake wrote when it posted that very job, and no
    hand-off by it is ledgered yet. Returns the ledger line; refuses by name
    otherwise. (The once-only claim itself is taken under the ledger lock in
    :func:`claim_job_handoff`.)"""
    from xlii import job_runs

    what = f"job {clean(job_id, 40) or '(none)'}"
    intake, thing = ("add", "torrent") if key == "hash" else (intake or "get", intake or "get")
    if not job_runs.is_durable_id(job_id):
        raise Refusal(f"refused: {what} is not a durable job — a hand-off runs from the owner's /play line or "
                      f"the {task} job an approved {intake} posted")
    rec = job_runs.load(job_id)
    if rec is None or rec.get("kind") != job_runs.KIND_TASK or rec.get("name") != task:
        raise Refusal(f"refused: {what} is not a {task} job")
    if rec.get("state") != job_runs.RUNNING:
        raise Refusal(f"refused: {what} is {rec.get('state')}, not running — only its own step hands off")
    args = (rec.get("run") or {}).get("args") or {}
    if args != {key: h, "seat": seat}:
        raise Refusal(f"refused: {what} was posted for another {thing} or seat — it hands off only its own")
    entries = ledger_entries()
    posted = next((e for e in entries if e.get("verb") == FETCH_FOR and e.get("job") == job_id
                   and e.get(key) == h and e.get("for") == seat and e.get("approved") == "owner"), None)
    if posted is None:
        by_hand = by_hand or (f"/play transmission handoff hash={h} to={seat}" if key == "hash"
                              else f"/play sockseek handoff id={h} to={seat}")
        raise Refusal(f"refused: {what} was not posted by an owner-approved {intake} (no ledger line) — "
                      f"{by_hand} is the owner's")
    if any(e.get("verb") in _JOB_HANDOFF_VERBS and e.get("job") == job_id for e in entries):
        raise Refusal(f"refused: {what} already handed off (ledger) — a hand-off by a job never runs twice")
    return posted


def claim_job_handoff(job_id: str, h: str, seat: str, *, key: str = "hash") -> None:
    """The once-only claim (review L2): under the ledger lock, no hand-off by
    this job may be ledgered yet, and a ``handoff-started`` line is written
    before anything is copied — two runs with one job id never both copy."""
    with _ledger_lock():
        if any(e.get("verb") in _JOB_HANDOFF_VERBS and e.get("job") == job_id for e in ledger_entries()):
            raise Refusal(f"refused: job {job_id} already handed off (ledger) — a hand-off by a job runs once")
        ledger({"verb": "handoff-started", key: h, "seat": seat, "job": job_id})


_claim_job_handoff = claim_job_handoff


def _torrent_folder(t: dict[str, Any]) -> str:
    """The torrent's own inbox folder (``inbox/<id>/``, its download-dir),
    real path — or a refusal."""
    dd = str(t.get("downloadDir") or "")
    real = os.path.realpath(dd) if dd else ""
    if not real or os.path.dirname(real) != os.path.realpath(inbox_root()):
        raise Refusal("refused: its folder is not one of porter's inbox folders — nothing is handed off")
    return real


def _open_inside(folder_fd: int, parts: list[str]) -> int:
    """Open *parts* under the folder, never following a link at any level,
    never blocking on a FIFO. Raises OSError."""
    fd = os.dup(folder_fd)
    try:
        for part in parts[:-1]:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    finally:
        os.close(fd)


def _name_parts(raw: Any) -> tuple[list[str], str]:
    """A torrent file's name as path parts under its folder, or why it is held."""
    name = str(raw or "")
    if not name or "\x00" in name:
        return [], "an empty or odd name"
    if name.startswith("/") or name.startswith("\\"):
        return [], "an absolute name — it leaves the inbox"
    parts = name.split("/")
    if any(p == ".." for p in parts):
        return [], "its name climbs out of the inbox (../)"
    if any(p in ("", ".") for p in parts):
        return [], "an odd name (an empty or . part)"
    return parts, ""


# A copy's name, in bytes: the stem is cut to fit so the suffix is never lost
# (review M1), and write_new's temp name (".<name>.<8>.part", 15 bytes more)
# and a collision's "-999" stay inside the filesystem's 255.
NAME_BYTES = 200


def _copy_stem(raw_stem: str, suffix: str) -> str:
    """The stem of a copy's name: a stranger's stem cleaned (controls, bidi and
    zero-width characters dropped), never hidden or an option, cut to a UTF-8
    byte budget at a character boundary."""
    stem = clean(raw_stem, 10_000).lstrip(". -")
    budget = NAME_BYTES - len(suffix.encode("utf-8")) - len("-999")
    stem = stem.encode("utf-8")[:budget].decode("utf-8", "ignore").rstrip(" .")
    return stem or "file"


def _copy_name(dest: Path, stem: str, suffix: str) -> str:
    """A new name in *dest*: never over an existing name (``-2``, ``-3`` …)."""
    for i in range(1, 1000):
        cand = f"{stem}{suffix}" if i == 1 else f"{stem}-{i}{suffix}"
        if not os.path.lexists(dest / cand):
            return cand
    raise Refusal(f"no free name for {stem}{suffix} in {dest}")


def _copy_out(fd: int, size: int, kind: str, dest: Path, stem: str, suffix: str) -> str:
    """Copy the open file into a NEW file in *dest* (no-replace, 0600, no exec
    bits); a text file must read as UTF-8 without a NUL to the end. Returns the
    new name."""
    import codecs

    def writer(fh: Any) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        dec = codecs.getincrementaldecoder("utf-8")() if kind == "text" else None
        n = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            n += len(chunk)
            if n > size:
                raise Refusal("it grew while it was copied")
            if dec is not None:
                if b"\x00" in chunk:
                    raise Refusal("not plain text (a NUL byte)")
                try:
                    dec.decode(chunk)
                except UnicodeDecodeError:
                    raise Refusal("not plain UTF-8 text") from None
            fh.write(chunk)
        if dec is not None:
            try:
                dec.decode(b"", final=True)
            except UnicodeDecodeError:
                raise Refusal("not plain UTF-8 text") from None
        if n != size:
            raise Refusal("it changed while it was copied")

    from xlii.instrument_scripts import write_new

    for _ in range(5):
        name = _copy_name(dest, stem, suffix)
        try:
            write_new(dest / name, writer)
        except Refusal:
            if os.path.lexists(dest / name):
                continue                    # the name was taken meanwhile: the next one
            raise
        return name
    raise Refusal(f"no free name for {stem}{suffix} in {dest}")


def _whole(v: Any) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v)


def _transmission_says_complete(t: dict[str, Any], i: int, f: dict[str, Any]) -> str:
    """'' when Transmission says file *i* is wanted and every byte of it is
    in, else why it is held (review M3: an unwanted or partial file)."""
    stats = t.get("fileStats") if isinstance(t.get("fileStats"), list) else []
    fs = stats[i] if i < len(stats) and isinstance(stats[i], dict) else {}
    wanted_list = t.get("wanted") if isinstance(t.get("wanted"), list) else []
    wanted = fs.get("wanted", wanted_list[i] if i < len(wanted_list) else True)
    if wanted in (False, 0):
        return "not wanted — Transmission was told to skip it"
    length = _whole(f.get("length"))
    have = _whole(fs.get("bytesCompleted", f.get("bytesCompleted")))
    if length is None or have is None:
        return "Transmission did not say the file is complete"
    if have < length:
        return f"incomplete — Transmission has {human_size(have)} of {human_size(length)}"
    return ""


def handoff_files(t: dict[str, Any], seat: str, cap: int) -> tuple[list[tuple[str, str]], list[tuple[str, str]], Path]:
    """The check and the copy for one torrent: ``(copied [(file, new name)],
    held [(file, reason)], downloads folder)``. The inbox is only read."""
    files = t.get("files") if isinstance(t.get("files"), list) else []
    entries = []
    for i, f in enumerate(files):
        f = f if isinstance(f, dict) else {}
        entries.append((f.get("name"), _whole(f.get("length")), lambda i=i, f=f: _transmission_says_complete(t, i, f)))
    return handoff_entries(_torrent_folder(t), entries, seat, cap)


def inbox_folder(inbox_id: str) -> str:
    """One of porter's inbox folders by its id (``inbox/<id>/``, a Soulseek
    get's — W3), real path, a direct child of the inbox — or a refusal."""
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}", str(inbox_id or "")):
        raise Refusal("an inbox id is <yyyymmdd>-<hhmmss>-<6 hex>, as the get named it")
    d = inbox_root() / inbox_id
    if d.is_symlink() or not d.is_dir():
        raise Refusal(f"refused: no inbox folder {inbox_id} — nothing is handed off")
    real = os.path.realpath(d)
    if os.path.dirname(real) != os.path.realpath(inbox_root()):
        raise Refusal("refused: its folder is not one of porter's inbox folders — nothing is handed off")
    return real


def handoff_entries(folder: str, entries: list[tuple[Any, Optional[int], Any]], seat: str,
                    cap: int, *, teller: str = "Transmission") -> tuple[list[tuple[str, str]], list[tuple[str, str]], Path]:
    """Guard 4 for one inbox folder: each entry ``(name under the folder, the
    length its downloader says, a callable naming why its downloader says it
    is not complete — '' when it is)`` is checked (the name, the suffix
    allowlist, complete, opened without a link at any level, its real path
    inside, a regular file of one name, the length, the cap, its first bytes,
    an epub's members) and COPIED to the seat's downloads, or held, named.
    ``(copied [(file, new name)], held [(file, reason)], downloads folder)``.
    The inbox is only read."""
    dest = _ready_downloads(seat)
    copied: list[tuple[str, str]] = []
    held: list[tuple[str, str]] = []
    folder_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for raw, length, incomplete in entries:
            shown = clean(raw, 160) or "(no name)"
            parts, why = _name_parts(raw)
            if why:
                held.append((shown, why))
                continue
            kind, why = suffix_verdict(parts[-1])
            if why:
                held.append((shown, why))
                continue
            why = incomplete() if callable(incomplete) else ""
            if why:
                held.append((shown, why))
                continue
            try:
                fd = _open_inside(folder_fd, parts)
            except OSError as e:
                reason = {errno.ELOOP: "a symlink — never followed", errno.ENOTDIR: "a symlink on its path — never followed",
                          errno.ENOENT: "missing — not in the inbox (not downloaded)"}.get(
                    e.errno or 0, f"cannot be opened ({errno.errorcode.get(e.errno or 0, 'error')})")
                held.append((shown, reason))
                continue
            try:
                if not os.path.realpath(os.path.join(folder, *parts)).startswith(folder + os.sep):
                    held.append((shown, "its real path leaves the inbox"))
                    continue
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    held.append((shown, "not a regular file"))
                    continue
                if st.st_nlink != 1:
                    held.append((shown, f"a hard link ({st.st_nlink} names) — never handed off"))
                    continue
                if st.st_size != length:
                    held.append((shown, f"on disk it is {st.st_size} bytes, {teller} says {length}"))
                    continue
                if st.st_size > cap:
                    held.append((shown, f"{human_size(st.st_size)} — over the cap porter_gb_per_add of "
                                        f"{human_size(cap)}"))
                    continue
                suffix = os.path.splitext(parts[-1])[1]
                why = head_verdict(kind, suffix.lower(), os.pread(fd, HEAD_BYTES, 0))
                if not why and kind == "epub":
                    why = _epub_problem(fd)
                if why:
                    held.append((shown, why))
                    continue
                stem = _copy_stem(parts[-1][: len(parts[-1]) - len(suffix)], suffix)
                try:
                    copied.append((shown, _copy_out(fd, st.st_size, kind, dest, stem, suffix)))
                except Refusal as e:
                    held.append((shown, str(e)))
            finally:
                os.close(fd)
    finally:
        os.close(folder_fd)
    return copied, held, dest


def v_handoff(a: argparse.Namespace) -> str:
    """Copy one finished torrent's files that pass the check into the seat's
    downloads folder; hold the rest, named and untouched; one ledger line. A
    job's hand-off answers with counts only (its record never carries a
    stranger's file name); the owner's names each file."""
    by, job_id = _handoff_authority(a)
    h = str(a.hash or "").strip().lower()
    if not _HASH.match(h):
        raise Refusal("a hash is the torrent's 40-hex info hash (from list)")
    seat = receiving_seat(a.to)
    if by == "job":
        approved_continuation(job_id, h, seat)
    rpc, st = client()
    t = _mine(rpc, h, _HANDOFF_FIELDS)
    if not complete(t):
        raise Refusal(f"refused: torrent {h} is not done ({_pct_text(t)}) — a hand-off copies a finished torrent only")
    if by == "job":
        claim_job_handoff(job_id, h, seat)
    copied, held, dest = handoff_files(t, seat, _cap_bytes(st))
    entry: dict[str, Any] = {"verb": "handoff", "hash": h, "name": clean(t.get("name")), "seat": seat,
                             "to": str(dest), "copied": [{"file": f, "as": n} for f, n in copied],
                             "held": [{"file": f, "reason": r} for f, r in held], "approved": "owner",
                             "by": "owner" if by == "owner" else f"job {job_id}"}
    if job_id:
        entry["job"] = job_id
    with _ledger_lock():
        ledger(entry)
    if by == "job":
        return f"handed off {len(copied)}, held {len(held)} — names in porter's ledger"
    lines = [f"held {f}: {r} — left in the inbox" for f, r in held]
    shown = ", ".join(f"downloads/{n}" for _f, n in copied[:6]) + (" …" if len(copied) > 6 else "")
    tail = f" · held {len(held)} (named above), left in the inbox" if held else ""
    lines.append(f"handed off {len(copied)} file(s) to {seat}" + (f": {shown}" if shown else "") + tail)
    return "\n".join(lines)


MAX_ID = 2**31 - 1


def torrent_id(text: str) -> int:
    """A torrent id: a whole number from 1 to 2^31-1, refused cleanly otherwise."""
    raw = str(text).strip()
    if not re.fullmatch(r"[0-9]{1,10}(\.0+)?", raw):
        raise argparse.ArgumentTypeError(f"a torrent id is a whole number from 1 to {MAX_ID}, got {clean(raw, 24)!r}")
    n = int(raw.split(".")[0])
    if not 1 <= n <= MAX_ID:
        raise argparse.ArgumentTypeError(f"a torrent id is a whole number from 1 to {MAX_ID}, got {n}")
    return n


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """The door's card-specific check of a proposed or refused step's params
    (``instrument_run.play_line``): '' when they are ones this script takes,
    else the reason. Nothing is read from disk or sent."""
    if action_id in ("add", "preview"):
        magnet, torrent = str(params.get("magnet") or "").strip(), str(params.get("torrent") or "").strip()
        result, search = str(params.get("result") or "").strip(), str(params.get("search") or "").strip()
        if sum(map(bool, (magnet, torrent, result))) != 1:
            return SOURCE_ONE
        if search and not result:
            return "search= goes with result=<rN> only"
        if result:
            from xlii.instrument_scripts.prowlarr import check_rid

            why = check_rid(result, search)
            if why:
                return why
        elif magnet:
            try:
                check_magnet(magnet)
            except Refusal as e:
                return str(e)
        elif not torrent.lower().endswith(".torrent"):
            return f"not a .torrent file: {clean(torrent, 120)}"
        seat = str(params.get("for") or "").strip()
        if action_id == "add" and seat:
            why = seat_name_problem(seat)
            if why:
                return f"for={clean(seat, 40)}: {why}"
    if action_id == "handoff":
        h = str(params.get("hash") or "").strip().lower()
        if not _HASH.match(h):
            return "a hand-off names the torrent by its 40-hex info hash (from list)"
        why = seat_name_problem(str(params.get("to") or "").strip())
        if why:
            return f"to=: {why}"
    if action_id in ("info", "pause", "resume", "remove"):
        tid, h = params.get("id"), str(params.get("hash") or "").strip().lower()
        if action_id == "remove" and bool(h) == (tid not in (None, "")):
            return "name the torrent by id=<n> or hash=<40 hex>, one of them"
        if h and not _HASH.match(h):
            return "a hash is the torrent's 40-hex info hash (from list)"
        if tid not in (None, ""):
            try:
                torrent_id(str(tid))
            except argparse.ArgumentTypeError as e:
                return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """The preview the face shows under a proposed ``/play transmission …``
    line (``instrument_run.proposal_preview``): read here, from the line's own
    params — never from the proposing seat's words. Nothing is sent."""
    if action_id == "add":
        from xlii.instrument_scripts.prowlarr import Unresolved

        try:
            kind, what, _data = read_source(str(params.get("magnet") or ""), str(params.get("torrent") or ""),
                                            str(params.get("result") or ""), str(params.get("search") or ""),
                                            fetch=False)
        except Unresolved as e:
            text = unresolved_preview(e)
            kind, what = "", {}
        except Refusal as e:
            return f"preview refused: {e}"
        if what:
            text = preview_text(kind, what)
        seat = str(params.get("for") or "").strip()
        if seat:
            text += (f" · for={clean(seat, 40)}: once done, a durable fetch-for job copies the files that pass the "
                     f"hand-off check into {downloads_dir(seat)}/ — the rest are held in the inbox, named")
        return text
    if action_id == "handoff":
        seat = clean(str(params.get("to") or ""), 40)
        return (f"hand off {clean(str(params.get('hash') or ''), 64)} to {seat}: each file is checked (the suffix "
                "allowlist, its first bytes, the size cap, inside the inbox, no links) and COPIED to "
                f"{downloads_dir(seat) if seat else '<seat>/downloads'}/; the rest are held in the inbox, named; "
                "the inbox is never changed")
    if action_id == "remove":
        ref = str(params.get("hash") or "").strip() or f"id {params.get('id')}"
        return (f"remove {clean(ref, 64)} from Transmission's list — its files stay in {inbox_root()}; "
                "nothing is deleted")
    return ""


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.transmission", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    sub.add_parser("list").set_defaults(verb_fn=v_list)
    for name, fn in (("info", v_info), ("pause", v_pause), ("resume", v_resume)):
        s = sub.add_parser(name)
        s.add_argument("id", type=torrent_id)
        s.set_defaults(verb_fn=fn)
    s = sub.add_parser("remove")
    s.add_argument("--id", type=torrent_id, default=None)
    s.add_argument("--hash", default="")
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_remove)
    for name, fn in (("preview", v_preview), ("add", v_add)):
        s = sub.add_parser(name)
        s.add_argument("--magnet", default="")
        s.add_argument("--torrent", default="")
        s.add_argument("--result", default="")
        s.add_argument("--search", default="")
        if name == "add":
            s.add_argument("--by", default="")
            s.add_argument("--for", dest="for_seat", default="")
        s.set_defaults(verb_fn=fn)
    s = sub.add_parser("done")
    s.add_argument("--hash", required=True)
    s.set_defaults(verb_fn=v_done)
    s = sub.add_parser("handoff")
    s.add_argument("--hash", required=True)
    s.add_argument("--to", required=True)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_handoff)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run one verb; everything it prints passes :func:`scrub` first. A
    ``done`` that is still waiting exits :data:`EX_TEMPFAIL` (its last stdout
    line is the retry signal)."""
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
