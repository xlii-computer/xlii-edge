"""Known vulnerabilities in a project's locked dependencies — the ``osv``
stock card (xlii/stock_plugins/osv.md, proposals/antigravity-google-parity.md
§4.4, phase A4).

``python -m xlii.instrument_scripts.osv <verb> …`` against Google's open
vulnerability database, OSV (https://osv.dev) — keyless, free:

* ``scan`` reads a project's lockfiles — ``uv.lock`` (PyPI) and, where there
  is one, ``package-lock.json`` (npm) — or one lockfile named outright, and
  asks OSV about every locked package and version in batches
  (``POST https://api.osv.dev/v1/querybatch``, at most :data:`BATCH` a
  request; OSV answers ids only), then reads each advisory it named
  (``GET /v1/vulns/<id>``) for its severity and the version that fixes it.
* ``query`` asks about one package and version (``POST /v1/query``).

Only packages from the public registries are sent — PyPI
(``https://pypi.org/simple``) and npm (``https://registry.npmjs.org``): a
project's own package (``editable``, ``virtual``), a path, a git checkout or
another index never leaves the box, and the report names what was held back.
The house must be LIVE (``power.assert_live``). What comes back — advisory
summaries — is strangers' words: the card marks its actions
``untrusted_output`` and the door fences them.

The wire, as OSV documents it (https://google.github.io/osv.dev/post-v1-query/,
…/post-v1-querybatch/, …/get-v1-vulns/ and the schema at
https://ossf.github.io/osv-schema/, read 2026-10-28): a query is
``{"package": {"name", "ecosystem"}, "version"}`` (``"PyPI"``, ``"npm"``); a
batch answers ``{"results": [{"vulns": [{"id", "modified"}], "next_page_token"?}]}``
in the order asked; an advisory carries ``id``, ``aliases``, ``summary``,
``severity`` (``[{"type": "CVSS_V3", "score": "<vector>"}]``),
``database_specific.severity`` (GitHub's word) and ``affected[].ranges[].events``
(``introduced`` / ``fixed`` / ``last_affected``).

The host is fixed; ``XLII_OSV_BASE`` overrides it only for a loopback address
(the test suite's dead port, tests/conftest.py). No redirect is followed.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import stat
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, input_file, play

HOST = "api.osv.dev"
BASE = f"https://{HOST}"
BASE_OVERRIDE_VAR = "XLII_OSV_BASE"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
QUERY_PATH = "/v1/query"
BATCH_PATH = "/v1/querybatch"
VULN_PATH = "/v1/vulns/{id}"

LOCKFILES = {"uv.lock": "PyPI", "package-lock.json": "npm"}
ECOSYSTEMS = ("PyPI", "npm")
PYPI_INDEX = "https://pypi.org/simple"
NPM_HOSTS = ("registry.npmjs.org", "registry.yarnpkg.com")
LOCK_MAX = 32 << 20                       # bytes of one lockfile read
PACKAGES_MAX = 10_000                     # packages one scan sends
BATCH = 500                               # queries per querybatch (OSV takes up to 1,000)
PAGES_MAX = 10                            # follow-up rounds for a query OSV paginated
DETAILS_MAX = 150                         # advisories read in full per scan
ANSWER_READ_MAX = 32 << 20                # bytes of one answer read
REQUEST_TIMEOUT = 60                      # seconds of one request
SCAN_BUDGET = 240                         # seconds a scan reads advisories for; the card's door waits 300
SUMMARY_SHOWN = 160
IDS_SHOWN = 4
FIXES_SHOWN = 4
NAME_RE = re.compile(r"[A-Za-z0-9@][A-Za-z0-9@._/+-]{0,213}")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!-]{0,127}")
VULN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.-]{0,127}")
DATA_PARAMS: dict[str, tuple[str, ...]] = {}


# --------------------------------------------------------------------------- #
#  words that leave this process
# --------------------------------------------------------------------------- #

def clean(text: Any, limit: int) -> str:
    """One printable line: control and format characters dropped, whitespace
    collapsed, at most *limit* characters."""
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp", "Co") or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def quoted(text: Any, limit: int) -> str:
    return '"' + clean(text, limit).replace("\\", "\\\\").replace('"', '\\"') + '"'


# --------------------------------------------------------------------------- #
#  the lockfiles — what is locked, and what may be sent
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Locked:
    ecosystem: str
    name: str
    version: str


@dataclass
class Lock:
    """One lockfile read: the packages to ask about, and what was held back
    (``reason → names``) — never sent."""
    path: Path
    ecosystem: str
    packages: list[Locked] = field(default_factory=list)
    held: dict[str, list[str]] = field(default_factory=dict)

    def hold(self, reason: str, name: str) -> None:
        self.held.setdefault(reason, []).append(name)


def _read_lock(path: Path) -> str:
    """A lockfile's text: a regular file, not a link, opened once, at most
    :data:`LOCK_MAX` bytes, UTF-8."""
    if path.is_symlink():
        raise Refusal(f"{clean(path, 200)} is a link — name the lockfile itself")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as e:
        raise Refusal(f"cannot read {clean(path, 200)}: {e.strerror}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refusal(f"{clean(path, 200)} is not a regular file")
        if st.st_size > LOCK_MAX:
            raise Refusal(f"{clean(path, 200)} is over {LOCK_MAX >> 20} MiB — not read")
        with os.fdopen(os.dup(fd), "rb") as fh:
            raw = fh.read(LOCK_MAX + 1)
    finally:
        os.close(fd)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal(f"{clean(path, 200)} is not UTF-8 text") from None


def _plain(name: Any, version: Any) -> bool:
    return (isinstance(name, str) and isinstance(version, str) and bool(NAME_RE.fullmatch(name))
            and bool(VERSION_RE.fullmatch(version)))


def parse_uv_lock(text: str, path: Path) -> Lock:
    """``uv.lock``'s ``[[package]]`` tables: a package from PyPI's own index
    (``source = { registry = "https://pypi.org/simple" }``) is sent; the
    project itself (``editable``, ``virtual``), a path, a git checkout, a URL
    or another index is held back by name."""
    import tomllib

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refusal(f"{clean(path, 200)} is not a uv lockfile (TOML): {clean(e, 160)}") from None
    lock = Lock(path, "PyPI")
    pkgs = data.get("package") if isinstance(data, dict) else None
    if not isinstance(pkgs, list):
        raise Refusal(f"{clean(path, 200)} has no [[package]] tables — not a uv lockfile")
    seen: set[tuple[str, str]] = set()
    for p in pkgs:
        if not isinstance(p, dict):
            continue
        name, version, source = p.get("name"), p.get("version"), p.get("source")
        shown = clean(name, 80) or "(unnamed)"
        if not isinstance(source, dict):
            lock.hold("no source", shown)
            continue
        registry = source.get("registry")
        if registry is None:
            kind = next((k for k in ("editable", "virtual", "path", "directory", "git", "url") if k in source), "other")
            lock.hold(kind, shown)
            continue
        if str(registry).rstrip("/") != PYPI_INDEX:
            lock.hold("another index", shown)
            continue
        if not _plain(name, version):
            lock.hold("no plain name and version", shown)
            continue
        if (name, version) not in seen:
            seen.add((name, version))
            lock.packages.append(Locked("PyPI", name, version))
    return lock


def _npm_public(resolved: Any) -> bool:
    if resolved in (None, ""):
        return True                                    # a version from the default registry
    try:
        u = urllib.parse.urlsplit(str(resolved))
    except ValueError:
        return False
    return u.scheme == "https" and (u.hostname or "") in NPM_HOSTS


def parse_package_lock(text: str, path: Path) -> Lock:
    """``package-lock.json``: ``packages`` (lockfile v2 and v3, keyed by
    ``node_modules/<name>`` paths) or, in a v1 file, the nested
    ``dependencies``. A package resolved from npm's registry is sent; a link,
    a file, a git checkout, another registry, or a workspace member or local
    folder (a ``packages`` key outside ``node_modules/``) is held back by
    name."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Refusal(f"{clean(path, 200)} is not JSON: {clean(e, 160)}") from None
    if not isinstance(data, dict):
        raise Refusal(f"{clean(path, 200)} is not a package-lock.json")
    lock = Lock(path, "npm")
    seen: set[tuple[str, str]] = set()

    def take(name: Any, entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        shown = clean(name, 80) or "(unnamed)"
        version = entry.get("version")
        if entry.get("link"):
            lock.hold("link", shown)
            return
        if not isinstance(version, str) or ":" in version or "/" in version:
            lock.hold("file, git or url", shown)
            return
        if not _npm_public(entry.get("resolved")):
            lock.hold("another registry", shown)
            return
        if not _plain(name, version):
            lock.hold("no plain name and version", shown)
            return
        if (name, version) not in seen:                # read_locks refuses a scan over PACKAGES_MAX
            seen.add((name, version))
            lock.packages.append(Locked("npm", name, version))

    packages = data.get("packages")
    if isinstance(packages, dict):
        for key, entry in packages.items():
            if not key:
                continue                               # "": the project itself
            named = entry.get("name") if isinstance(entry, dict) and isinstance(entry.get("name"), str) else None
            if "/node_modules/" not in f"/{key}":
                # a workspace member or a file: folder (``packages/<name>``, ``../dep``): the
                # project's own code, listed by its folder — never sent
                lock.hold("workspace or local folder", clean(named or key, 80) or "(unnamed)")
                continue
            take(named or str(key).rsplit("node_modules/", 1)[-1], entry)
        return lock
    stack = [data.get("dependencies")]                 # v1: the tree is walked whole (LOCK_MAX bounds it)
    while stack:
        deps = stack.pop()
        if not isinstance(deps, dict):
            continue
        for name, entry in deps.items():
            take(name, entry)
            if isinstance(entry, dict):
                stack.append(entry.get("dependencies"))
    return lock


def read_locks(raw: str) -> list[Lock]:
    """The lockfiles a path names: a folder's ``uv.lock`` and
    ``package-lock.json`` (either, both), or one of them named outright."""
    p = Path(os.path.expanduser(str(raw or ".")))
    if p.is_dir():
        found = [p / n for n in LOCKFILES if (p / n).exists() or (p / n).is_symlink()]
        if not found:
            raise Refusal(f"no uv.lock and no package-lock.json in {clean(p, 200)} — nothing was sent")
    else:
        if p.name not in LOCKFILES:
            raise Refusal(f"path is a project folder or a lockfile (uv.lock, package-lock.json), got "
                          f"{clean(raw, 200)}")
        found = [input_file(str(p))]
    locks = []
    for f in found:
        text = _read_lock(f)
        locks.append(parse_uv_lock(text, f) if f.name == "uv.lock" else parse_package_lock(text, f))
    if sum(len(lk.packages) for lk in locks) > PACKAGES_MAX:
        raise Refusal(f"over {PACKAGES_MAX:,} packages locked — not sent")
    return locks


# --------------------------------------------------------------------------- #
#  the house, the host
# --------------------------------------------------------------------------- #

def assert_live(what: str) -> None:
    from xlii.power import HouseDark
    from xlii.power import assert_live as _live

    try:
        _live(what=what)
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


def api_base() -> str:
    """OSV's host — or a loopback ``XLII_OSV_BASE`` (the test suite's dead
    port), never any other: http(s), a loopback host, a port that is a port,
    and nothing else."""
    raw = os.environ.get(BASE_OVERRIDE_VAR, "").strip()
    if raw:
        try:
            u = urllib.parse.urlsplit(raw)
            host, port = u.hostname, u.port
        except ValueError:
            return BASE
        plain = (u.scheme in ("http", "https") and host in _LOOPBACK_HOSTS and "@" not in u.netloc
                 and u.path in ("", "/") and not u.query and not u.fragment and "?" not in raw and "#" not in raw
                 and (port is None or 0 < port < 65536))
        if plain:
            return raw.rstrip("/")
    return BASE


def client_id() -> str:
    try:
        from xlii import __version__
    except Exception:  # noqa: BLE001
        __version__ = "unknown"
    return f"xlii/{__version__}"


class _Hold(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None                                    # a 3xx comes back as an HTTPError: refused


def _server_words(e: urllib.error.HTTPError) -> str:
    try:
        raw = e.read(4096) or b""
    except Exception:  # noqa: BLE001
        raw = b""
    try:
        said = str(json.loads(raw.decode("utf-8", "replace")).get("message") or "")
    except Exception:  # noqa: BLE001
        said = raw.decode("utf-8", "replace")
    return quoted(said, 200) if said.strip() else "(no reason given)"


def call(method: str, path: str, body: Optional[dict] = None, *, timeout: float = REQUEST_TIMEOUT) -> dict:
    """One request to OSV: no key, no redirect followed, at most
    :data:`ANSWER_READ_MAX` read; the parsed object or a refusal."""
    base = api_base()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"User-Agent": client_id(), "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    handlers: list[Any] = [_Hold()]
    if base != BASE:
        handlers.append(urllib.request.ProxyHandler({}))
    host = urllib.parse.urlsplit(base).hostname or HOST
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as resp:
            chunks, got = [], 0
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                chunks.append(chunk)
                got += len(chunk)
                if got > ANSWER_READ_MAX:
                    raise Refusal(f"{host} sent more than {ANSWER_READ_MAX >> 20} MiB — not read")
            raw = b"".join(chunks)
    except Refusal:
        raise
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise Refusal(f"{host} redirected the request ({e.code}) — not followed") from None
        raise Refusal(f"OSV answered HTTP {e.code}: {_server_words(e)}") from None
    except urllib.error.URLError as e:
        raise Refusal(f"cannot reach {host}: {clean(getattr(e, 'reason', e), 160)}") from None
    except (TimeoutError, ConnectionError, http.client.HTTPException, OSError) as e:
        raise Refusal(f"no answer from {host}: {clean(e, 160)}") from None
    try:
        payload = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except (UnicodeDecodeError, ValueError):
        raise Refusal(f"{host} answered something that is not JSON") from None
    if not isinstance(payload, dict):
        raise Refusal(f"{host} answered something that is not an object")
    return payload


# --------------------------------------------------------------------------- #
#  asking OSV
# --------------------------------------------------------------------------- #

def _query(pkg: Locked, page_token: str = "") -> dict[str, Any]:
    q: dict[str, Any] = {"package": {"name": pkg.name, "ecosystem": pkg.ecosystem}, "version": pkg.version}
    if page_token:
        q["page_token"] = page_token
    return q


def _ids_of(result: Any) -> list[str]:
    vulns = result.get("vulns") if isinstance(result, dict) else None
    out = []
    for v in vulns if isinstance(vulns, list) else []:
        vid = v.get("id") if isinstance(v, dict) else None
        if isinstance(vid, str) and VULN_ID.fullmatch(vid):
            out.append(vid)
    return out


def batch_ids(packages: list[Locked]) -> dict[Locked, list[str]]:
    """Every package's advisory ids, in batches of :data:`BATCH`, a query OSV
    paginated asked again with its token (at most :data:`PAGES_MAX` rounds)."""
    found: dict[Locked, list[str]] = {}
    for start in range(0, len(packages), BATCH):
        chunk = packages[start:start + BATCH]
        pending = [(pkg, "") for pkg in chunk]
        for _round in range(PAGES_MAX):
            if not pending:
                break
            payload = call("POST", BATCH_PATH, {"queries": [_query(pkg, tok) for pkg, tok in pending]})
            results = payload.get("results")
            if not isinstance(results, list) or len(results) != len(pending):
                raise Refusal("OSV answered a batch with a different number of results than were asked")
            nxt = []
            for (pkg, _tok), result in zip(pending, results):
                ids = _ids_of(result)
                if ids:
                    have = found.setdefault(pkg, [])
                    have.extend(i for i in ids if i not in have)
                token = result.get("next_page_token") if isinstance(result, dict) else None
                if isinstance(token, str) and token:
                    nxt.append((pkg, token))
            pending = nxt
    return found


def advisory(vid: str) -> dict[str, Any]:
    return call("GET", VULN_PATH.format(id=urllib.parse.quote(vid, safe=":_.-")))


# --------------------------------------------------------------------------- #
#  reading an advisory: severity, the fixed version
# --------------------------------------------------------------------------- #

_CVSS3 = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "C": {"H": 0.56, "L": 0.22, "N": 0.0},
    "I": {"H": 0.56, "L": 0.22, "N": 0.0},
    "A": {"H": 0.56, "L": 0.22, "N": 0.0},
}
_PR = {"U": {"N": 0.85, "L": 0.62, "H": 0.27}, "C": {"N": 0.85, "L": 0.68, "H": 0.5}}


def _roundup(x: float) -> float:
    """CVSS 3.1's Roundup: the smallest one-decimal number not below *x*."""
    n = int(round(x * 100000))
    return n / 100000.0 if n % 10000 == 0 else (math.floor(n / 10000) + 1) / 10.0


def cvss3_score(vector: str) -> Optional[float]:
    """A CVSS 3.x base score from its vector (FIRST's CVSS v3.1
    specification, §7.1), or None for a vector that is not one."""
    parts = str(vector or "").strip().split("/")
    if not parts or not parts[0].startswith("CVSS:3"):
        return None
    m = dict(p.split(":", 1) for p in parts[1:] if ":" in p)
    try:
        scope = m["S"]
        av, ac, ui = _CVSS3["AV"][m["AV"]], _CVSS3["AC"][m["AC"]], _CVSS3["UI"][m["UI"]]
        pr = _PR[scope][m["PR"]]
        c, i, a = _CVSS3["C"][m["C"]], _CVSS3["I"][m["I"]], _CVSS3["A"][m["A"]]
    except KeyError:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    impact = 6.42 * iss if scope == "U" else 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    exploit = 8.22 * av * ac * pr * ui
    if impact <= 0:
        return 0.0
    total = impact + exploit if scope == "U" else 1.08 * (impact + exploit)
    return _roundup(min(total, 10.0))


def rating(score: float) -> str:
    if score == 0:
        return "NONE"
    return "LOW" if score < 4 else "MEDIUM" if score < 7 else "HIGH" if score < 9 else "CRITICAL"


def severity_of(adv: dict[str, Any]) -> str:
    """What the advisory says of its severity: GitHub's word
    (``database_specific.severity``) and a CVSS 3 base score from its vector;
    a CVSS 4 vector is named, not scored."""
    words = []
    ds = adv.get("database_specific")
    word = ds.get("severity") if isinstance(ds, dict) else None
    if isinstance(word, str) and word.strip():
        words.append(clean(word, 20).upper())
    v4 = ""
    sev = adv.get("severity")
    for s in sev if isinstance(sev, list) else []:
        if not isinstance(s, dict):
            continue
        kind, score = str(s.get("type") or ""), str(s.get("score") or "")
        if kind == "CVSS_V3":
            n = cvss3_score(score)
            if n is not None:
                words.append(f"CVSS {n:.1f}" + ("" if words else f" {rating(n)}"))
                break
        elif kind == "CVSS_V4" and not v4:
            v4 = "CVSS 4 " + clean(score, 80)
    if v4 and len(words) < 2:
        words.append(v4)
    return " · ".join(words) if words else "severity not given"


def _norm(ecosystem: str, name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "PyPI" else name


def _vkey(v: str) -> Optional[tuple]:
    """A version's order, roughly — its release numbers, then pre-release
    before release before post-release; None when it is not numbered."""
    m = re.match(r"^v?(\d+(?:\.\d+)*)(.*)$", str(v or "").strip())
    if not m:
        return None
    nums = [int(x) for x in m.group(1).split(".")]
    nums += [0] * (8 - len(nums))
    rest = m.group(2).lower()
    if not rest:
        rank = 1
    elif re.match(r"^[-._]?(post|rev|r(?!c))\d*", rest) or rest.startswith("+"):    # rc is a pre-release
        rank = 2
    else:
        rank = 0
    return (*nums[:8], rank)


def fixed_in(adv: dict[str, Any], pkg: Locked) -> list[str]:
    """The version(s) that fix *pkg* — the range its own version falls in,
    else every fixed version the advisory names for that package."""
    mine = _vkey(pkg.version)
    hits: list[str] = []
    every: list[str] = []
    affected = adv.get("affected")
    for aff in affected if isinstance(affected, list) else []:
        p = aff.get("package") if isinstance(aff, dict) else None
        if not isinstance(p, dict) or p.get("ecosystem") != pkg.ecosystem:
            continue
        if _norm(pkg.ecosystem, str(p.get("name") or "")) != _norm(pkg.ecosystem, pkg.name):
            continue
        ranges = aff.get("ranges")
        for rng in ranges if isinstance(ranges, list) else []:
            if not isinstance(rng, dict) or rng.get("type") not in ("ECOSYSTEM", "SEMVER"):
                continue
            start: Optional[tuple] = None
            events = rng.get("events")
            for ev in events if isinstance(events, list) else []:
                if not isinstance(ev, dict):
                    continue
                if "introduced" in ev:
                    start = _vkey(str(ev["introduced"])) or (0,) * 9
                elif "fixed" in ev:
                    fix = str(ev["fixed"])
                    every.append(fix)
                    end = _vkey(fix)
                    if mine is not None and start is not None and end is not None and start <= mine < end:
                        hits.append(fix)
                    start = None
    out = hits or every
    return list(dict.fromkeys(clean(v, 40) for v in out if v))


# --------------------------------------------------------------------------- #
#  the report
# --------------------------------------------------------------------------- #

def _vuln_line(pkg: Locked, ids: list[str], details: dict[str, dict[str, Any]]) -> tuple[str, bool]:
    """One package's line and whether any of its advisories stands (not withdrawn)."""
    parts: list[str] = []
    live = False
    for vid in ids:
        adv = details.get(vid)
        if adv is None:
            parts.append(f"{vid} (not read)")
            live = True
            continue
        if adv.get("withdrawn"):
            parts.append(f"{vid} (withdrawn)")
            continue
        live = True
        raw_aliases = adv.get("aliases")
        aliases = [a for a in (raw_aliases if isinstance(raw_aliases, list) else [])
                   if isinstance(a, str) and VULN_ID.fullmatch(a)]
        name = vid + (f" ({', '.join(aliases[:IDS_SHOWN])})" if aliases else "")
        fixes = fixed_in(adv, pkg)
        fix = ("fixed in " + ", ".join(fixes[:FIXES_SHOWN])) if fixes else "no fix listed"
        summary = adv.get("summary") or (str(adv.get("details") or "").split("\n", 1)[0])
        parts.append(f"{name} · {severity_of(adv)} · {fix}" + (f" · {quoted(summary, SUMMARY_SHOWN)}" if summary else ""))
    return f"- {pkg.name} {pkg.version} — " + "; ".join(parts), live


def report(locks: list[Lock], found: dict[Locked, list[str]], details: dict[str, dict[str, Any]],
           unread: int) -> str:
    sent = [p for lk in locks for p in lk.packages]
    lines = []
    for lk in locks:
        held = "; ".join(f"{why}: {', '.join(names[:8])}" + (f" and {len(names) - 8} more" if len(names) > 8 else "")
                         for why, names in lk.held.items())
        lines.append(f"{lk.path} ({lk.ecosystem}): {len(lk.packages):,} package{'s' if len(lk.packages) != 1 else ''} "
                     "asked about" + (f" · not sent — {held}" if held else ""))
    hit_lines, live_pkgs, advisories = [], 0, set()
    for pkg in sent:
        ids = found.get(pkg) or []
        if not ids:
            continue
        line, live = _vuln_line(pkg, ids, details)
        hit_lines.append(line)
        if live:
            live_pkgs += 1
            advisories.update(ids)
    if hit_lines:
        lines.append(f"{live_pkgs} package{'s' if live_pkgs != 1 else ''} with known vulnerabilities "
                     f"({len(advisories)} advisor{'ies' if len(advisories) != 1 else 'y'}):")
        lines.extend(hit_lines)
    else:
        lines.append("no known vulnerability in any package asked about")
    clear = len(sent) - live_pkgs
    if hit_lines:
        lines.append(f"no known vulnerability: {clear:,} package{'s' if clear != 1 else ''}")
    if unread:
        lines.append(f"{unread} advisor{'ies' if unread != 1 else 'y'} not read in full (the scan's cap or clock) — "
                     "query package=… version=… reads one package's")
    lines.append(f"source: OSV.dev ({api_base()}), {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())} — "
                 "advisories are strangers' words")
    return "\n".join(lines)


def read_details(ids: list[str], budget_s: float = SCAN_BUDGET) -> tuple[dict[str, dict[str, Any]], int]:
    """Each advisory in full, at most :data:`DETAILS_MAX` and within
    *budget_s*; the rest counted, not read."""
    details: dict[str, dict[str, Any]] = {}
    stop = time.monotonic() + budget_s
    for vid in ids:
        if len(details) >= DETAILS_MAX or time.monotonic() > stop:
            break
        try:
            adv = advisory(vid)
        except Refusal:
            continue
        if adv.get("id") == vid:
            details[vid] = adv
    return details, len(ids) - len(details)


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def v_scan(a: Any) -> str:
    locks = read_locks(a.path)
    sent = [p for lk in locks for p in lk.packages]
    assert_live("OSV vulnerability queries")
    if not sent:
        return report(locks, {}, {}, 0)
    found = batch_ids(sent)
    ids = list(dict.fromkeys(i for pkg in sent for i in found.get(pkg, [])))
    details, unread = read_details(ids)
    return report(locks, found, details, unread)


def check_query(name: Any, version: Any, ecosystem: Any) -> Locked:
    eco = str(ecosystem or "PyPI").strip()
    if eco not in ECOSYSTEMS:
        raise Refusal(f"ecosystem is {' or '.join(ECOSYSTEMS)}, got {clean(eco, 40)!r}")
    n, v = str(name or "").strip(), str(version or "").strip()
    if not _plain(n, v):
        raise Refusal(f"package and version are a plain name and version, got {quoted(n, 80)} {quoted(v, 40)}")
    return Locked(eco, n, v)


def v_query(a: Any) -> str:
    pkg = check_query(a.package, a.version, a.ecosystem)
    assert_live("OSV vulnerability queries")
    payload = call("POST", QUERY_PATH, _query(pkg))
    raw_vulns = payload.get("vulns")
    vulns = [v for v in (raw_vulns if isinstance(raw_vulns, list) else [])
             if isinstance(v, dict) and isinstance(v.get("id"), str) and VULN_ID.fullmatch(v["id"])]
    if not vulns:
        return f"{pkg.name} {pkg.version} ({pkg.ecosystem}): no known vulnerability — source: OSV.dev ({api_base()})"
    details = {v["id"]: v for v in vulns}
    line, _live = _vuln_line(pkg, list(details), details)
    more = " (OSV has more pages; the first shown)" if payload.get("next_page_token") else ""
    return (f"{pkg.name} {pkg.version} ({pkg.ecosystem}): {len(vulns)} advisor{'ies' if len(vulns) != 1 else 'y'}"
            f"{more}\n{line}\nsource: OSV.dev ({api_base()}) — advisories are strangers' words")


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """A seat's line, checked before it plays: the package, version and ecosystem of a query."""
    try:
        if action_id == "query":
            check_query(params.get("package"), params.get("version"), params.get("ecosystem"))
    except Refusal as e:
        return str(e)
    return ""


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.osv",
               description="Known vulnerabilities in locked dependencies, from OSV.dev, for the osv card.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True, parser_class=Parser)
    s = sub.add_parser("scan", help="ask OSV about every package a project's lockfiles lock")
    s.add_argument("--path", default=".")
    s.set_defaults(verb_fn=v_scan)
    q = sub.add_parser("query", help="ask OSV about one package and version")
    q.add_argument("--package", required=True)
    q.add_argument("--version", required=True)
    q.add_argument("--ecosystem", default="PyPI")
    q.set_defaults(verb_fn=v_query)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
