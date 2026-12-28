"""The ``prowlarr`` card's verbs: porter's torrent search (proposals/porter.md W2).

``python -m xlii.instrument_scripts.prowlarr <verb> [args]`` speaks the
owner's Prowlarr API itself — the API key read from the vault in this
process, never on a command line:

* ``search --query <text> [--category music|movies|tv|books|software|any]
  [--limit 20]`` — Prowlarr's ``GET /api/v1/search``; the torrent results
  are stored in porter's private state as ``r1``…``rN`` of one search
  (``s<n>``), and printed one line each: r-id, title, size, seeders,
  leechers, indexer and the info-hash's first 8 hex — never a magnet, a
  tracker or a download URL.
* ``results`` — the live search's lines again (nothing sent).

Search is a look; Transmission downloads. ``transmission add result=<rN>``
resolves an r-id IN CODE through :func:`result_source` and adds it under
every W0/W1 rule.

**The API** (pinned 2026-10-16 from Prowlarr's own OpenAPI document,
``src/Prowlarr.Api.V1/openapi.json`` at commit b8d04898 on ``develop``,
https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/openapi.json):
``GET /api/v1/search`` takes ``query``, ``type``, ``indexerIds``,
``categories`` (int32 array), ``limit``, ``offset`` and answers an array of
``ReleaseResource``: ``guid``, ``title``, ``size`` (int64), ``seeders``,
``leechers``, ``indexer``, ``indexerId``, ``infoHash``, ``magnetUrl``,
``downloadUrl``, ``publishDate``, ``protocol`` (``unknown`` | ``usenet`` |
``torrent``) …; the key goes in the ``X-Api-Key`` header (securitySchemes).
In ``SearchController.MapReleases`` both ``downloadUrl`` and ``magnetUrl``
come back as Prowlarr's own proxy link
(``DownloadMappingService.ConvertToProxyLink``:
``{server}{urlBase}/{indexerId}/download?apikey=<key>&link=<protected>&file=<title>``),
and that route (``NewznabController.GetDownload``) answers the ``.torrent``'s
bytes, or a 301 to a ``magnet:`` (or to the indexer's own URL when the
indexer is set to redirect).

The guard, in code:

* **Loopback only.** :class:`Api` connects to ``127.0.0.1``, ``::1`` or
  ``localhost`` (``prowlarr_host``, port ``prowlarr_port``, default 9696);
  anything else is refused by name, even from the config. No redirect is
  followed, no proxy used; every answer is size-capped.
* **Never a URL to the brain.** Titles are cleaned (control and format
  characters dropped) and any URL or magnet inside one is replaced; the card
  is ``untrusted_output: true`` and a traffic card, so its answer reaches a
  brain only inside the nonce fence.
* **The results are porter's code's alone.** ``~/.xlii/agents/porter/
  results.json`` (0600, beside the ledger, behind ``seat_caps.refuse_path``,
  the file tools, the walkers, the door's seal and the command denylist) is
  pinned by its sha256 in a ``search`` ledger line: a results file whose
  hash is not the last search line's is ignored (a forged file needs a
  forged ledger too, which is behind the same walls). A Prowlarr link is
  stored without its ``apikey`` and only as a path on Prowlarr's own
  loopback address; it is fetched only by the owner's approved add (a grab,
  capped by ``porter_grabs_per_day``), checked (the bounded bdecoder, the
  search's info-hash) and only then kept in ``~/.xlii/agents/porter/fetched/``
  (the bytes pinned by a ``result-fetched`` ledger line). A look or a
  proposal never asks Prowlarr for a result.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import io
import json
import math
import os
import re
import socket
import stat
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Sequence
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from xlii.instrument_scripts import Parser, Refusal, play
from xlii.instrument_scripts import transmission as tx

__all__ = ["CATEGORIES", "SOURCES", "Api", "fetched_dir", "load_results", "main", "other_source", "pick",
           "result_source", "results_path", "rid_named", "shown_title", "source_of", "store_results",
           "unresolved_text"]

VAULT_NS = "prowlarr"
KEY_VAR = "PROWLARR_API_KEY"
SEARCH_PATH = "/api/v1/search"
TIMEOUT_S = 75.0                       # Prowlarr asks every indexer; the slow ones take a while
MAX_RESPONSE_BYTES = 8 * 1024 * 1024   # a search answer
MAX_RELEASES = 2000                    # releases read from one answer
LIMIT_DEFAULT, LIMIT_MAX = 20, 50
RESULTS_TTL_S = 24 * 3600              # an r-id lives a day
MAX_RESULTS_FILE = 4 * 1024 * 1024
MAX_LINK = 8192
TITLE_MAX = 160
INDEXER_MAX = 60

# Newznab's standard top-level categories, as Prowlarr maps them.
CATEGORIES: dict[str, list[int]] = {"music": [3000], "movies": [2000], "tv": [5000], "books": [7000],
                                    "software": [4000], "any": []}

_DEFAULTS = {"host": "127.0.0.1", "port": 9696, "url_base": ""}
_SECRETS: set[str] = set()
_RID = re.compile(r"^r([1-9][0-9]{0,2})$")
_SID = re.compile(r"^s[1-9][0-9]{0,8}$")
_URL_BASE = re.compile(r"^(/[A-Za-z0-9._~-]+)*$")
# Prowlarr's own proxy route, under any urlBase: /<indexer id>/download or /api/v1/indexer/<id>/download
_PROXY_PATH = re.compile(r"^(?:/[A-Za-z0-9._~-]+)*?/(?:api/v1/indexer/)?[0-9]{1,9}/download$")
# a URL, a magnet or a link-shaped word inside a stranger's title — never shown
# to a brain (review L2): any scheme://…, a known scheme with a bare colon
# (javascript:, data:, file:, magnet: …), a www. name (spaced or bracketed
# dots too) and a domain.tld/path. A title's own dots (Album.Name.2020.FLAC)
# stay: a bare name without a path is not a link.
_SCHEMES = ("javascript", "vbscript", "data", "file", "blob", "about", "magnet", "mailto", "http", "https", "hxxp",
            "hxxps", "ftp", "ftps", "sftp", "ssh", "smb", "nfs", "ws", "wss", "udp", "tcp", "irc", "ircs", "ed2k",
            "tg", "chrome", "res", "jar", "view-source", "intent", "sms", "tel")
_DOT = r"\s*(?:\.|\[\.\]|\(\.\)|\[dot\]|\(dot\))\s*"
_LINKISH = re.compile(
    r"(?i)(?:\b[a-z][a-z0-9+.-]{0,30}\s*:\s*/\s*/\S*"
    rf"|\b(?:{'|'.join(re.escape(x) for x in _SCHEMES)})\s*:\S+"
    rf"|\bwww(?:{_DOT}[\w-]+)+\S*"
    rf"|\b[\w-]+(?:{_DOT}[\w-]+)*\.[a-z]{{2,24}}/\S*)")


# --------------------------------------------------------------------------- #
#  settings, the key, the client
# --------------------------------------------------------------------------- #

def settings() -> dict[str, Any]:
    """Prowlarr's address from the GLOBAL config (``prowlarr_host``,
    ``prowlarr_port``, ``prowlarr_url_base``) — a file no seat may write. A
    value of the wrong type falls back to its default; the host is checked
    where it is used."""
    import warnings

    from xlii.config import GlobalConfig, global_config_dir

    out = dict(_DEFAULTS)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            cfg = GlobalConfig.load(global_config_dir() / "config.json")
    except Exception:  # noqa: BLE001 — an unreadable config means the defaults
        return out
    port = getattr(cfg, "prowlarr_port", None)
    if isinstance(port, int) and not isinstance(port, bool):
        out["port"] = port
    host = getattr(cfg, "prowlarr_host", None)
    if isinstance(host, str) and host.strip():
        out["host"] = host.strip()
    base = getattr(cfg, "prowlarr_url_base", None)
    if isinstance(base, str):
        out["url_base"] = base.strip().rstrip("/")
    return out


def api_key() -> str:
    """The API key from the vault (ns ``prowlarr``), read in this process —
    never from argv or the environment. Empty when unset."""
    try:
        from xlii.vault import Vault

        slot = Vault.unlock(create_if_missing=False).get(VAULT_NS)
    except Exception:  # noqa: BLE001 — no vault: no key; the refusal says how to store one
        return ""
    raw = str(slot.get(KEY_VAR, "") or "")
    _remember(raw)
    return raw.strip()


def _remember(key: str) -> None:
    """The key, as stored and stripped, joins what :func:`scrub` removes."""
    for v in (key, key.strip()):
        if len(v) >= 4:
            _SECRETS.add(v)


def key_problem(key: str) -> str:
    """'' for a key that can ride a header, else why (never the key itself)."""
    if not key:
        return (f"no Prowlarr API key in the vault — `xlii auth set {VAULT_NS} {KEY_VAR}` "
                "(Prowlarr: Settings → General → API Key)")
    if any(not c.isprintable() or c.isspace() for c in key):
        return (f"the Prowlarr API key in the vault holds a space or a control character — store it again with "
                f"`xlii auth set {VAULT_NS} {KEY_VAR}`")
    return ""


def scrub(text: str) -> str:
    """*text* without the API key — as stored, stripped, and escaped the way
    a ``repr`` writes it — and transmission's own scrub."""
    for s in sorted(_SECRETS, key=len, reverse=True):
        for form in {s, s.strip(), repr(s)[1:-1], repr(s.encode())[2:-1]}:
            if len(form) >= 4:
                text = text.replace(form, "[secret]")
    return tx.scrub(text)


def loopback_host(host: Any) -> str:
    h = str(host or "").strip()
    h = h[1:-1] if h.startswith("[") and h.endswith("]") else h
    if h.lower() not in tx.LOOPBACK:
        raise Refusal(f"refused: Prowlarr host {tx.clean(h, 80)!r} is not loopback — porter speaks to "
                      "127.0.0.1, ::1 or localhost only (prowlarr_host)")
    return tx.LOOPBACK[h.lower()]


def _port(port: Any) -> int:
    try:
        p = int(port)
    except (TypeError, ValueError):
        raise Refusal(f"refused: prowlarr_port is a port number, got {tx.clean(port, 40)!r}") from None
    if not 1 <= p <= 65535:
        raise Refusal(f"refused: prowlarr_port {p} is not a port")
    return p


class Api:
    """The owner's Prowlarr on loopback: ``get`` sends one GET with the key
    in ``X-Api-Key`` and returns ``(status, location, body)`` — no redirect
    followed, the body cut at *limit* (over it is a refusal)."""

    def __init__(self, host: Any = "127.0.0.1", port: Any = 9696, *, key: str = "", url_base: str = "",
                 timeout: float = TIMEOUT_S) -> None:
        self.host = loopback_host(host)
        self.port = _port(port)
        base = str(url_base or "").rstrip("/")
        if not _URL_BASE.match(base):
            raise Refusal(f"refused: prowlarr_url_base {tx.clean(base, 60)!r} is a path like /prowlarr")
        self.url_base = base
        self.timeout = float(timeout)
        self._key = key
        _remember(key)

    @property
    def where(self) -> str:
        return f"{self.host}:{self.port}" if ":" not in self.host else f"[{self.host}]:{self.port}"

    def get(self, path_query: str, *, limit: Optional[int] = None) -> tuple[int, str, bytes]:
        limit = MAX_RESPONSE_BYTES if limit is None else limit
        headers = {"Accept": "application/json, application/x-bittorrent", "X-Api-Key": self._key}
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("GET", path_query, headers=headers)
            resp = conn.getresponse()
            data = resp.read(limit + 1)
            if len(data) > limit:
                raise Refusal(f"Prowlarr's answer is larger than {limit // (1024 * 1024)} MB — refused")
            return resp.status, str(resp.getheader("Location") or "").strip(), data
        except ConnectionRefusedError:
            raise Refusal(f"nothing answers on {self.where} — is Prowlarr running (prowlarr_port)?") from None
        except (socket.timeout, TimeoutError):
            raise Refusal(f"Prowlarr on {self.where} did not answer within {self.timeout:.0f} s") from None
        except http.client.HTTPException as e:
            raise Refusal(f"Prowlarr on {self.where} did not speak HTTP ({type(e).__name__})") from None
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as e:
            raise Refusal(f"Prowlarr on {self.where} dropped the connection ({type(e).__name__})") from None
        except OSError as e:
            raise Refusal(f"the connection to Prowlarr on {self.where} failed ({type(e).__name__}"
                          f"{', errno ' + str(e.errno) if e.errno else ''})") from None
        except ValueError as e:                 # a header or URL http.client will not send (InvalidURL too)
            raise Refusal(scrub(f"the request to Prowlarr could not be sent ({type(e).__name__})")) from None
        finally:
            conn.close()


def _status_refusal(status: int, what: str) -> Refusal:
    if status == 401:
        return Refusal(f"Prowlarr refused the API key (HTTP 401) — store it with `xlii auth set {VAULT_NS} "
                       f"{KEY_VAR}` (Prowlarr: Settings → General → API Key)")
    return Refusal(f"Prowlarr answered HTTP {status} to {what} — its own log says why")


def client() -> Api:
    key = api_key()
    st = settings()
    api = Api(st["host"], st["port"], key=key, url_base=st["url_base"])
    why = key_problem(key)
    if why:
        raise Refusal(why)
    return api


# --------------------------------------------------------------------------- #
#  reading a search answer
# --------------------------------------------------------------------------- #

def shown_title(raw: Any, limit: int = TITLE_MAX) -> str:
    """A stranger's title as one printable line with no URL or magnet in it:
    NFKC-normalized first (a fullwidth ｈｔｔｐ is http), cleaned, every
    link-shaped word replaced."""
    text = tx.clean(unicodedata.normalize("NFKC", tx.clean(raw, 2000)), 2000)
    return tx.clean(_LINKISH.sub("[link removed]", text), limit) or "(no title)"


def info_hash(raw: Any) -> str:
    """A release's ``infoHash`` as 40 lower-case hex, or '' (32 base32 decoded)."""
    h = str(raw or "").strip()
    if re.fullmatch(r"[0-9A-Fa-f]{40}", h):
        return h.lower()
    if re.fullmatch(r"[A-Za-z2-7]{32}", h):
        with contextlib.suppress(Exception):
            return tx.check_magnet(f"magnet:?xt=urn:btih:{h}")["hash"]
    return ""


def _count(v: Any) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > 10**15:
        return None
    return int(v)


def proxy_link(raw: Any, api: Api) -> str:
    """A release's ``magnetUrl`` / ``downloadUrl`` as a path + query on
    Prowlarr's own route, ``apikey`` dropped — '' when it is not Prowlarr's
    own proxy link on its loopback address (never fetched then)."""
    url = str(raw or "").strip()
    if not url or len(url) > MAX_LINK or any(c.isspace() for c in url):
        return ""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return ""
    host = (parts.hostname or "").lower()
    if host not in tx.LOOPBACK or tx.LOOPBACK[host] != api.host or (port or 80) != api.port:
        return ""
    if not _PROXY_PATH.match(parts.path) or not parts.path.startswith(api.url_base + "/"):
        return ""
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k in ("link", "file")]
    if not any(k == "link" and v for k, v in kept):
        return ""
    return f"{parts.path}?{urlencode(kept)}"


def read_releases(data: bytes, api: Api) -> tuple[list[dict[str, Any]], int]:
    """``(torrent results, releases left out)`` from a search answer: an
    array of objects, read within :data:`MAX_RELEASES`; usenet and unknown
    protocols, and a torrent with no hash, magnet or Prowlarr link, are left
    out."""
    try:
        doc = json.loads(data.decode("utf-8", "replace"))
    except RecursionError:
        raise Refusal("Prowlarr's answer is nested too deep to read") from None
    except ValueError:
        raise Refusal("Prowlarr's answer is not JSON") from None
    if not isinstance(doc, list):
        raise Refusal("Prowlarr's answer is not a list of releases")
    out: list[dict[str, Any]] = []
    left = max(len(doc) - MAX_RELEASES, 0)
    for rel in doc[:MAX_RELEASES]:
        if not isinstance(rel, dict) or str(rel.get("protocol") or "").lower() != "torrent":
            left += 1
            continue
        h = info_hash(rel.get("infoHash"))
        magnet_raw = str(rel.get("magnetUrl") or "").strip()
        magnet = ""
        if magnet_raw.lower().startswith("magnet:"):
            try:
                got = tx.check_magnet(magnet_raw)
                if not h or got["hash"] == h:
                    magnet, h = magnet_raw, got["hash"]
            except Refusal:
                magnet = ""
        link, kind = "", ""
        if not magnet:
            link, kind = proxy_link(magnet_raw, api), "magnet-link"
            if not link:
                link, kind = proxy_link(rel.get("downloadUrl"), api), "download-link"
            if not link:
                kind = ""
        if not (h or magnet or link):
            left += 1
            continue
        out.append({"title": shown_title(rel.get("title")), "size": _count(rel.get("size")),
                    "seeders": _count(rel.get("seeders")), "leechers": _count(rel.get("leechers")),
                    "indexer": tx.clean(rel.get("indexer"), INDEXER_MAX) or "?", "hash": h, "magnet": magnet,
                    "link": link, "link_kind": kind,
                    "only_download": bool(kind == "download-link" and not h and not magnet)})
    return out, left


# --------------------------------------------------------------------------- #
#  porter's results — private, pinned by the ledger
# --------------------------------------------------------------------------- #

RESULTS_NAME = "results.json"
FETCHED_SUB = "fetched"
FETCHED_KEEP_S = 7 * 24 * 3600
_FETCHED_NAME = re.compile(r"^s[1-9][0-9]{0,8}-r[1-9][0-9]{0,2}\.torrent$")


def results_path() -> Path:
    return tx.porter_area() / RESULTS_NAME


def fetched_dir() -> Path:
    return tx.porter_area() / FETCHED_SUB


def _now() -> float:
    return time.time()


def _canonical(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _write_private(name: str, data: bytes, *, sub: str = "") -> None:
    """*data* into porter's area (or its folder *sub*) as *name*, 0600: a new
    temp file (``O_EXCL``) renamed over, every step under the area's own
    descriptor and never through a link — a link in the area's, the
    folder's or the file's place is refused (W2 review M4)."""
    tmp = f".{name}.{os.getpid()}.{time.monotonic_ns()}.part"
    fd = tx.open_in_area(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, sub=sub)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        top = tx.area_dir_fd()
        try:
            where = os.open(sub, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=top) if sub else top
            try:
                os.replace(tmp, name, src_dir_fd=where, dst_dir_fd=where)
                tmp = ""
            finally:
                if where != top:
                    os.close(where)
        finally:
            os.close(top)
    finally:
        if tmp:
            with contextlib.suppress(OSError, Refusal):
                top = tx.area_dir_fd(create=False)
                try:
                    if sub:
                        where = os.open(sub, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=top)
                        try:
                            os.unlink(tmp, dir_fd=where)
                        finally:
                            os.close(where)
                    else:
                        os.unlink(tmp, dir_fd=top)
                finally:
                    os.close(top)


def _read_private(name: str, limit: int, *, sub: str = "") -> bytes:
    try:
        fd = tx.open_in_area(name, os.O_RDONLY, sub=sub)
    except FileNotFoundError:
        raise Refusal("no search yet — search first (prowlarr search query=…)") from None
    except OSError:
        raise Refusal(f"porter's {name} is not a plain file — ignored; search again") from None
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise Refusal(f"porter's {name} is not a plain file — ignored; search again")
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise Refusal(f"porter's {name} is too large — ignored; search again")
    return data


def _last_search_line() -> Optional[dict[str, Any]]:
    return next((e for e in tx.ledger_reversed() if e.get("verb") == "search"), None)


def recent_searches(within_s: float = RESULTS_TTL_S) -> list[str]:
    """The search ids ledgered within *within_s*, newest first."""
    cutoff = _now() - within_s
    out: list[str] = []
    for e in tx.ledger_reversed():
        if e.get("verb") != "search":
            continue
        try:
            when = datetime.fromisoformat(str(e.get("time"))).timestamp()
        except (TypeError, ValueError):
            continue
        if when < cutoff:
            break
        out.append(str(e.get("search") or ""))
    return out


def load_results() -> dict[str, Any]:
    """The live search, as porter's code stored it: the results file whose
    sha256 the last ``search`` ledger line names, within the day it lives —
    anything else is refused by name (a file a seat wrote is never read as
    porter's)."""
    data = _read_private(RESULTS_NAME, MAX_RESULTS_FILE)
    line = _last_search_line()
    sha = hashlib.sha256(data).hexdigest()
    if line is None or line.get("sha256") != sha:
        raise Refusal("porter's search results do not match its ledger — ignored; search again")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Refusal("porter's search results do not read — search again") from None
    if not isinstance(doc, dict) or doc.get("search") != line.get("search") or not isinstance(doc.get("results"), list):
        raise Refusal("porter's search results do not match its ledger — ignored; search again")
    try:
        age = _now() - float(doc.get("epoch"))
    except (TypeError, ValueError):
        raise Refusal("porter's search results carry no time — search again") from None
    if age > RESULTS_TTL_S or age < -300:
        raise Refusal(f"search {doc['search']} has expired (r-ids live {RESULTS_TTL_S // 3600} h) — search again")
    doc["_sha256"] = sha
    return doc


def live_search_id() -> str:
    """The live search's id, '' when there is none (no search, expired, or a
    file the ledger does not vouch for) — what a traffic turn saw at its start."""
    try:
        return str(load_results()["search"])
    except (Refusal, OSError):
        return ""


def _next_search_id() -> str:
    line = _last_search_line()
    m = re.fullmatch(r"s([1-9][0-9]{0,8})", str((line or {}).get("search") or ""))
    return f"s{int(m.group(1)) + 1}" if m else "s1"


def _prune_fetched() -> None:
    """Every fetched .torrent belongs to a search a new one replaces, so a
    search clears them (and anything a week old) — only porter's own names,
    only plain files, through the folder's descriptor."""
    try:
        top = tx.area_dir_fd(create=False)
    except (FileNotFoundError, Refusal):
        return
    try:
        try:
            where = os.open(FETCHED_SUB, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=top)
        except OSError:
            return
        try:
            for name in os.listdir(where):
                if _FETCHED_NAME.match(name) or name.startswith("."):
                    with contextlib.suppress(OSError):
                        st = os.stat(name, dir_fd=where, follow_symlinks=False)
                        if stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
                            os.unlink(name, dir_fd=where)
        finally:
            os.close(where)
    finally:
        os.close(top)


SOURCES = ("prowlarr", "soulseek")    # who answered a search: this card, or sockseek (W3)


def source_of(doc: dict[str, Any]) -> str:
    """Which card's search *doc* is — one r-id space for both (a new search of
    either replaces the other's r-ids); a doc without one is Prowlarr's (W2)."""
    return str(doc.get("source") or "prowlarr")


def store_results(query: str, category: str, results: list[dict[str, Any]], by: str, *,
                  source: str = "prowlarr") -> dict[str, Any]:
    """Replace the live search: r1…rN of a new search id, written and
    ledgered (with its sha256) under porter's ledger lock; the replaced
    search's fetched .torrents are cleared. *source* names the card that
    searched (``prowlarr``, or ``soulseek`` for sockseek, W3): one counter,
    one live search, so ``s8 r3`` names one result whichever card found it."""
    if source not in SOURCES:
        raise Refusal(f"a search's source is one of {', '.join(SOURCES)}")
    with tx._ledger_lock():
        sid = _next_search_id()
        now = _now()
        doc = {"search": sid, "epoch": now,
               "time": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
               "query": query, "category": category, "source": source,
               "results": [{"rid": f"r{i}", **r} for i, r in enumerate(results, 1)]}
        data = _canonical(doc)
        _write_private(RESULTS_NAME, data)
        tx.ledger({"verb": "search", "search": sid, "source": source, "query": query, "category": category,
                   "results": len(results), "sha256": hashlib.sha256(data).hexdigest(), "by": by or "house"})
        _prune_fetched()
    return doc


def other_source(doc: dict[str, Any], want: str, rid: str = "") -> str:
    """'' when the live search is *want*'s, else the refusal naming the card
    whose results they are."""
    got = source_of(doc)
    if got == want:
        return ""
    what = f"{rid} of search {doc['search']}" if rid else f"search {doc['search']}"
    if got == "soulseek":
        return (f"refused: {what} is a Soulseek search (sockseek) — sockseek get result={rid or 'rN'} takes it, "
                "and its results are sockseek results")
    return (f"refused: {what} is a Prowlarr search — transmission add result={rid or 'rN'} takes it, and its "
            "results are prowlarr results")


def _size(n: Any) -> str:
    return tx.human_size(n) if isinstance(n, int) else "size ?"


def result_line(r: dict[str, Any]) -> str:
    """One result as the brain reads it: r-id, title, size, seeders,
    leechers, indexer, the info-hash's first 8 hex — never a link."""
    seeds = f"{r['seeders']} seeders" if isinstance(r.get("seeders"), int) else "seeders ?"
    leech = f" · {r['leechers']} leechers" if isinstance(r.get("leechers"), int) else ""
    h = r.get("hash") or ""
    tail = f"hash {h[:8]}…" if h else "hash: read at add (a .torrent Prowlarr serves)"
    return f"{r['rid']} · {r['title']} · {_size(r.get('size'))} · {seeds}{leech} · {r['indexer']} · {tail}"


def render(doc: dict[str, Any], *, left: int = 0, asked: int = 0) -> str:
    n = len(doc["results"])
    head = (f"search {doc['search']} · {tx.clean(doc.get('query'), 120)!r} · {doc.get('category')} · {n} result(s)"
            + (f" (of {asked} torrent results; the rest cut by limit)" if asked > n else "")
            + (f" · {left} left out (usenet, unknown or no link)" if left else "")
            + f" · r-ids live until {_until(doc)} — a new search replaces them")
    lines = [head] + [result_line(r) for r in doc["results"]]
    if not doc["results"]:
        lines.append("no torrent results")
    return "\n".join(lines)


def _until(doc: dict[str, Any]) -> str:
    try:
        return datetime.fromtimestamp(float(doc["epoch"]) + RESULTS_TTL_S).astimezone().strftime("%Y-%m-%d %H:%M")
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return "?"


# --------------------------------------------------------------------------- #
#  verbs
# --------------------------------------------------------------------------- #

def _limit(text: str) -> int:
    raw = str(text).strip()
    if not re.fullmatch(r"[0-9]{1,4}", raw) or not 1 <= int(raw) <= LIMIT_MAX:
        raise argparse.ArgumentTypeError(f"limit is a whole number from 1 to {LIMIT_MAX}, got {tx.clean(raw, 20)!r}")
    return int(raw)


def v_search(a: argparse.Namespace) -> str:
    query = tx.clean(a.query, 200)
    if not query:
        raise Refusal("give a query: search query=<words>")
    category = str(a.category or "any").strip().lower()
    if category not in CATEGORIES:
        raise Refusal(f"category is one of {', '.join(CATEGORIES)} — got {tx.clean(category, 30)!r}")
    api = client()
    params: list[tuple[str, Any]] = [("query", query), ("type", "search")]
    params += [("categories", c) for c in CATEGORIES[category]]
    params.append(("limit", a.limit))
    status, _loc, data = api.get(f"{api.url_base}{SEARCH_PATH}?{urlencode(params)}")
    if status != 200:
        raise _status_refusal(status, "the search")
    found, left = read_releases(data, api)
    found.sort(key=lambda r: -(r["seeders"] or 0))
    doc = store_results(query, category, found[:a.limit], str(a.by or "").strip())
    return render(doc, left=left, asked=len(found))


def v_results(_a: argparse.Namespace) -> str:
    doc = load_results()
    why = other_source(doc, "prowlarr")
    if why:
        raise Refusal(why)
    return render(doc)


# --------------------------------------------------------------------------- #
#  naming an r-id in an ask (W2 review M3)
# --------------------------------------------------------------------------- #

INTAKE_VERBS = ("get", "add", "grab", "download", "fetch", "want")
_NEAR_WORDS = 3
_TOKEN = re.compile(r"\S+")
_RID_WORD = re.compile(r"^r[1-9][0-9]{0,2}[.,!?]?$")
_SID_WORD = re.compile(r"^s[1-9][0-9]{0,8}[.,!?:]?$")


def _words(ask: str) -> list[str]:
    return _TOKEN.findall(unicodedata.normalize("NFKC", str(ask or "")))


def named_searches(ask: str) -> list[str]:
    """Every ``sN`` the ask names as a word of its own."""
    return [w.rstrip(".,!?:") for w in _words(ask) if _SID_WORD.match(w)]


def rid_named(ask: str, rid: str) -> bool:
    """Does the ask name *rid* as an intake? The r-id is a word of its own,
    lower case as porter prints it (``r3``, ``r3.`` / ``r3,`` / ``r3!`` /
    ``r3?``; never ``R3``, ``r2-d2`` or ``r1.5``), AND an intake verb (get,
    add, grab, download, fetch, want) stands within three words before it,
    or a search id (``s7``) within three words either side."""
    words = _words(ask)
    for i, w in enumerate(words):
        if not _RID_WORD.match(w) or w.rstrip(".,!?") != rid:
            continue
        before = [re.sub(r"[^a-z]", "", x.lower()) for x in words[max(0, i - _NEAR_WORDS):i]]
        if any(b in INTAKE_VERBS for b in before):
            return True
        near = words[max(0, i - _NEAR_WORDS):i] + words[i + 1:i + 1 + _NEAR_WORDS]
        if any(_SID_WORD.match(x) for x in near):
            return True
    return False


# --------------------------------------------------------------------------- #
#  resolving an r-id for transmission add result=<rN> (in code)
# --------------------------------------------------------------------------- #

def check_rid(rid: Any, search: Any = "") -> str:
    """'' for an ``rN`` (and an optional ``sN``) this card takes, else why."""
    if not _RID.match(str(rid or "").strip()):
        return "a result is r1, r2 … (from prowlarr search)"
    s = str(search or "").strip()
    if s and not _SID.match(s):
        return "search is the search id, s1, s2 … (from prowlarr search)"
    return ""


def pick(rid: str, search: str = "", *, source: str = "prowlarr") -> tuple[dict[str, Any], dict[str, Any]]:
    """``(the live search, its result rid)`` — refused by name when the r-id
    is unknown, the search expired or replaced, the line names another, or
    the live search is another card's (*source*: a Soulseek result is
    sockseek's to get, a torrent result transmission's to add). A line
    without ``search=`` is refused while more than one search ran in the last
    day (review L3): the owner names which."""
    why = check_rid(rid, search)
    if why:
        raise Refusal(f"refused: {why}")
    doc = load_results()
    if search and search != doc["search"]:
        raise Refusal(f"refused: {rid} was named in search {search}; the live search is {doc['search']} — "
                      "r-ids are replaced by each search; ask porter to search again")
    if not search:
        recent = recent_searches()
        if len(recent) > 1:
            raise Refusal(f"refused: name the search — {' or '.join(reversed(recent[:4]))} ran today; "
                          f"add result={rid} search={doc['search']} takes the live one")
    why = other_source(doc, source, rid)
    if why:
        raise Refusal(why)
    r = next((x for x in doc["results"] if isinstance(x, dict) and x.get("rid") == rid), None)
    if r is None:
        raise Refusal(f"refused: search {doc['search']} has no {rid} (it has r1–r{len(doc['results'])})")
    return doc, r


def _fetch_line(doc: dict[str, Any], rid: str) -> Optional[dict[str, Any]]:
    """The ``result-fetched`` line for *rid* of this very search (its id and
    its results' sha256), read from the end and no further back than the
    search's own line."""
    for e in tx.ledger_reversed():
        if e.get("verb") == "search":
            return None
        if (e.get("verb") == "result-fetched" and e.get("search") == doc["search"] and e.get("rid") == rid
                and e.get("results") == doc.get("_sha256")):
            return e
    return None


def _fetched_name(sid: str, rid: str) -> str:
    return f"{sid}-{rid}.torrent"


def _from_cache(doc: dict[str, Any], rid: str) -> Optional[tuple[str, Any]]:
    """A result an approved add fetched before: ``('magnet', uri)`` or
    ``('torrent', bytes)`` — the bytes must hash to what its line says."""
    line = _fetch_line(doc, rid)
    if line is None:
        return None
    if line.get("kind") == "magnet":
        return "magnet", str(line.get("magnet") or "")
    data = _read_private(_fetched_name(doc["search"], rid), tx.MAX_TORRENT_BYTES, sub=FETCHED_SUB)
    if hashlib.sha256(data).hexdigest() != line.get("sha256"):
        raise Refusal(f"porter's fetched .torrent for {rid} does not match its ledger — ignored")
    return "torrent", data


def _claim_grab(doc: dict[str, Any], r: dict[str, Any]) -> None:
    """A grab is intake (guard 2): counted against ``porter_grabs_per_day``
    under the ledger lock, its ``grab`` line written before Prowlarr is asked."""
    st = tx.settings()
    cap = int(st["grabs_per_day"])
    with tx._ledger_lock():
        n = tx.count_today("grab")
        if n >= cap:
            raise Refusal(f"refused: {n} grabs from Prowlarr today — the cap porter_grabs_per_day is {cap}")
        tx.ledger({"verb": "grab", "search": doc["search"], "rid": r["rid"], "by": "owner"})


def _fetch(doc: dict[str, Any], r: dict[str, Any]) -> tuple[str, Any]:
    """Ask Prowlarr for the result's link — only from the owner's approved
    add. A 200 is a .torrent (bounded), a redirect to a ``magnet:`` is that
    magnet; any other redirect is never followed. What came back is checked
    first — the bounded bdecoder, the info-hash the search named — and only
    then kept and ledgered; a refusal leaves nothing in ``fetched/`` and no
    ``result-fetched`` line."""
    api = client()
    _claim_grab(doc, r)
    status, location, data = api.get(r["link"], limit=tx.MAX_TORRENT_BYTES)
    sid, rid = doc["search"], r["rid"]
    want = r.get("hash") or ""

    def same(h: str) -> None:
        if want and h != want:
            raise Refusal(f"refused: what Prowlarr served for {rid} has info-hash {h}, not the {want} its search "
                          "named — nothing kept")

    uri = ""
    if status in (301, 302, 303, 307, 308):
        if not location.lower().startswith("magnet:"):
            raise Refusal(f"Prowlarr redirected {rid} to the indexer's own link — porter never follows a "
                          "redirect (turn that indexer's redirect off in Prowlarr)")
        uri = location
    elif status != 200:
        raise _status_refusal(status, f"{rid}'s link")
    elif data[:7].lower() == b"magnet:":
        uri = data.decode("utf-8", "replace").strip()
    if uri:
        same(tx.check_magnet(uri)["hash"])
        with tx._ledger_lock():
            tx.ledger({"verb": "result-fetched", "search": sid, "rid": rid, "results": doc.get("_sha256"),
                       "kind": "magnet", "magnet": uri})
        return "magnet", uri
    same(tx.torrent_summary(data)["hash"])          # the bounded bdecoder and the hash, before anything is kept
    with tx._ledger_lock():
        _write_private(_fetched_name(sid, rid), data, sub=FETCHED_SUB)
        tx.ledger({"verb": "result-fetched", "search": sid, "rid": rid, "results": doc.get("_sha256"),
                   "kind": "torrent", "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    return "torrent", data


def result_source(rid: str, search: str = "", *, fetch: bool = False) -> tuple[str, dict[str, Any], bytes]:
    """``(kind, what, torrent bytes)`` for an r-id — the shape of
    ``transmission.read_source``; ``what["uri"]`` is the magnet an add sends
    and ``what["result"]`` where it came from. Only the owner's approved add
    passes *fetch* (review M1: a grab is intake); without it a result that
    needs Prowlarr's link and was never fetched raises :class:`Unresolved`."""
    doc, r = pick(str(rid).strip(), str(search or "").strip())
    if r.get("magnet"):
        kind, got = "magnet", r["magnet"]
    elif r.get("link"):
        cached = _from_cache(doc, r["rid"])
        if cached is None and not fetch:
            raise Unresolved(doc, r)
        kind, got = cached if cached is not None else _fetch(doc, r)
    elif r.get("hash"):
        kind, got = "magnet", f"magnet:?xt=urn:btih:{r['hash']}&dn={quote(r['title'], safe='')}"
    else:
        raise Refusal(f"refused: {rid} has no info-hash and no link Prowlarr serves")
    if kind == "magnet":
        what, data = tx.check_magnet(got), b""
        what["uri"] = got
    else:
        what, data = tx.torrent_summary(got), got
    if r.get("hash") and what["hash"] != r["hash"]:
        raise Refusal(f"refused: what Prowlarr served for {rid} has info-hash {what['hash']}, not the "
                      f"{r['hash']} its search named")
    what["name"] = what.get("name") or r["title"]
    what["result"] = _origin(doc, r)
    return kind, what, data


class Unresolved(Refusal):
    """A result whose .torrent Prowlarr has not served yet: a look or a
    proposal never asks for it; the owner's approved add does."""

    def __init__(self, doc: dict[str, Any], r: dict[str, Any]) -> None:
        super().__init__(unresolved_text(doc, r))
        self.doc, self.r = doc, r


def _origin(doc: dict[str, Any], r: dict[str, Any]) -> dict[str, Any]:
    return {"rid": r["rid"], "search": doc["search"], "query": doc.get("query", ""), "time": doc.get("time", ""),
            "title": r["title"], "size": r.get("size"), "indexer": r.get("indexer", "?"),
            "seeders": r.get("seeders"), "hash": r.get("hash", "")}


def origin_text(o: dict[str, Any]) -> str:
    """Where an add by r-id came from, as the owner reads it in the preview."""
    return (f"result {o['rid']} of search {o['search']} ({tx.clean(o.get('query'), 80)!r}, {o.get('time')}) · "
            f"Prowlarr says {o['title']} · {_size(o.get('size'))} · {o.get('indexer')}")


def unresolved_text(doc: dict[str, Any], r: dict[str, Any]) -> str:
    h = r.get("hash") or "any"
    return (f"{origin_text(_origin(doc, r))} · a .torrent Prowlarr serves, fetched at the add (your approve — "
            f"a grab) — its info-hash must be {h}; its size and trackers are read then, before anything reaches "
            "Transmission")


def _parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.prowlarr", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    s = sub.add_parser("search")
    s.add_argument("--query", default="")
    s.add_argument("--category", default="any")
    s.add_argument("--limit", type=_limit, default=LIMIT_DEFAULT)
    s.add_argument("--by", default="")
    s.set_defaults(verb_fn=v_search)
    sub.add_parser("results").set_defaults(verb_fn=v_results)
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
