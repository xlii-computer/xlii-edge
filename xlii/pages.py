"""Onion pages OP0 — the page store (proposals/onion-pages.md).

Owner, 2026-11-03: "publish pages similar to how Claude publishes artifacts,
but using Onion instead … share it on a private self-hosted page."

A page is a folder (or one file) copied, as a **snapshot**, into
``<data>/xlii/pages/<slug>/v<N>/``. Each version gets ``v<N>.manifest.json``
— every file's path, size and sha256 — and the hash of that manifest is the
version's **fingerprint**: later steps (feedback, an accept, a signature) name
the version by it. ``current`` names the version a bare link shows.

- The slug is 128 random bits: nobody can guess a page; a link is the key.
- Only regular files are copied: a symlink, a device or a socket in the
  source refuses the publish by name; nothing a page holds points outside it.
- Hidden entries (``.git``, ``.env``, any dot-name) are left out — the server
  never serves them — and in a git work tree so is whatever ``.gitignore``
  excludes (``node_modules/``, caches). The left-out tops are reported.
- :func:`preflight` also lists what will break on the onion: a ``/``-rooted
  link (the page lives under ``/<slug>/``) and a script, style, font, image or
  frame from outside (the page's policy blocks it). Warnings, never refusals.
- Before anything is copied, paranoid mode's identity scan
  (``redact.build(cfg)``) reads every text file; a page naming the owner's
  home path, user, host, JIDs or ``redact_also`` stops, naming each hit,
  unless the owner says yes (``allow_identity``).
- Caps: :data:`MAX_FILES` files, :data:`MAX_BYTES` in all.
- OP1 deals: :func:`add_client` mints a client's own link (``/c/<token>/``);
  a page with one is a deal, reachable only through its clients' links.
"""

from __future__ import annotations

import hashlib
import html.parser
import json
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

MAX_FILES = 2000
MAX_BYTES = 50_000_000
_SLUG = re.compile(r"^[A-Za-z0-9_-]{22}$")
_VERSION = re.compile(r"^v([1-9][0-9]{0,5})$")


class PageError(Exception):
    """A refusal, said in one line (or a list of hits)."""


@dataclass(frozen=True)
class Published:
    slug: str
    version: int
    fingerprint: str
    files: int
    skipped: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Preflight:
    files: tuple[tuple[str, Path], ...]
    total: int                      # bytes
    skipped: tuple[str, ...]        # the left-out tops: "node_modules/", ".env"
    warnings: tuple[str, ...]       # what will break on the onion
    hits: tuple[str, ...]           # identity hits (empty when not scanned)


def store_dir() -> Path:
    from xlii.project_paths import xdg_data_home

    return xdg_data_home() / "xlii" / "pages"


def is_slug(slug: str) -> bool:
    return bool(_SLUG.match(str(slug or "")))


def new_slug() -> str:
    return secrets.token_urlsafe(16)               # 16 bytes → 22 url-safe characters


def _git_kept(src: Path) -> Optional[set[str]]:
    """The files git keeps under *src* — tracked, plus untracked that no
    ``.gitignore`` excludes — relative to *src*; ``None`` outside a work tree."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    try:
        r = subprocess.run(["git", "-C", str(src), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, timeout=30, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return {f for f in r.stdout.decode("utf-8", "surrogateescape").split("\0") if f}


def _symlink(rel: str) -> PageError:
    return PageError(f"{rel} is a symlink — a page holds its own files only (remove it, or list it in .gitignore)")


def _files(src: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    """``(relative posix path, absolute)`` for every file the snapshot takes,
    sorted, and the left-out tops (hidden, git-ignored). Refuses a symlink or
    anything that is not a regular file among the files it takes."""
    if src.is_symlink():
        raise PageError(f"{src} is a symlink — publish the real file or folder")
    if src.is_file():
        return [(src.name, src)], []
    if not src.is_dir():
        raise PageError(f"{src}: no such file or folder")
    kept = _git_kept(src)
    kept_dirs: Optional[set[str]] = None
    if kept is not None:
        kept_dirs = {"/".join(f.split("/")[:i]) for f in kept for i in range(1, f.count("/") + 1)}
    out: list[tuple[str, Path]] = []
    skipped: list[str] = []
    for dirpath, dirnames, filenames in os.walk(src):          # never follows a link
        here = Path(dirpath)
        base = here.relative_to(src).as_posix()
        base = "" if base == "." else base + "/"
        walk_on = []
        for name in sorted(dirnames):
            rel = base + name
            if name.startswith("."):
                skipped.append(rel + "/")
            elif (here / name).is_symlink():                   # a link to a folder
                if kept is not None and rel not in kept:
                    skipped.append(rel)
                else:
                    raise _symlink(rel)
            elif kept_dirs is not None and rel not in kept_dirs:
                skipped.append(rel + "/")
            else:
                walk_on.append(name)
        dirnames[:] = walk_on
        for name in sorted(filenames):
            rel, p = base + name, here / name
            if name.startswith(".") or (kept is not None and rel not in kept):
                skipped.append(rel)
            elif p.is_symlink():
                raise _symlink(rel)
            elif not p.is_file():
                raise PageError(f"{rel} is not a regular file")
            else:
                out.append((rel, p))
    if not out:
        raise PageError(f"{src} holds no files" + (f" (left out: {', '.join(skipped[:6])})" if skipped else ""))
    out.sort()
    return out, skipped


# What breaks on the onion (preflight's warnings). A page lives under
# /<slug>/, so a /-rooted link lands on the onion's root and 404s; the page's
# policy (pages_serve.CSP) loads nothing from outside. An <a> to another site
# is a link someone clicks, not a load: it is left alone.
_OUTSIDE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:)?//", re.IGNORECASE)
_CSS_URL = re.compile(r"""url\(\s*['"]?([^'")\s]+)|@import\s+['"]([^'"]+)""", re.IGNORECASE)
_URL_ATTRS = ("src", "href", "action", "formaction", "poster", "data")
_HTML = (".html", ".htm", ".xhtml")
_NOT_LOADS = {"canonical", "alternate", "me", "author", "license", "help", "search", "next", "prev",
              "preconnect", "dns-prefetch"}           # a <link> naming a place, loading nothing
_MAX_WARNINGS = 30


def _css_urls(text: str) -> list[str]:
    return [a or b for a, b in _CSS_URL.findall(text)]


class _Refs(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str]] = []           # (tag, url)
        self._style = False

    def handle_starttag(self, tag, attrs) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "link" and set(a.get("rel", "").lower().split()) & _NOT_LOADS:
            return
        self.refs +=[(tag, a[k].strip()) for k in _URL_ATTRS if a.get(k, "").strip()]
        for part in a.get("srcset", "").split(","):
            if part.strip():
                self.refs.append((tag, part.split()[0]))
        self.refs += [(tag, u) for u in _css_urls(a.get("style", ""))]
        self._style = self._style or tag == "style"

    def handle_endtag(self, tag) -> None:
        if tag == "style":
            self._style = False

    def handle_data(self, data) -> None:
        if self._style:
            self.refs += [("style", u) for u in _css_urls(data)]


def _refs(rel: str, text: str) -> list[tuple[str, str]]:
    if rel.lower().endswith(".css"):
        return [("css", u) for u in _css_urls(text)]
    parser = _Refs()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # noqa: BLE001 — a page too broken to read gets no warnings, not a crash
        pass
    return parser.refs


def page_warnings(files: list[tuple[str, Path]] | tuple[tuple[str, Path], ...]) -> list[str]:
    """One line per thing that will break on the onion — a ``/``-rooted link,
    or a host the page loads from — naming the files that hold it; at most
    :data:`_MAX_WARNINGS`, then a count."""
    out: list[str] = []
    if len(files) > 1 and "index.html" not in {rel for rel, _p in files}:
        out.append("no index.html at the top — the bare link answers 404")
    rooted: dict[str, list[str]] = {}
    outside: dict[str, list[str]] = {}
    for rel, path in files:
        if not rel.lower().endswith(_HTML + (".css",)):
            continue
        for tag, url in _refs(rel, path.read_bytes().decode("utf-8", errors="replace")):
            if _OUTSIDE.match(url):
                if tag != "a":                                  # a link someone clicks is no load
                    host = url.split("//", 1)[1].split("/", 1)[0].split("?", 1)[0] or url
                    outside.setdefault(host, []).append(rel)
            elif url.startswith("/"):
                rooted.setdefault(url.split("?", 1)[0].split("#", 1)[0], []).append(rel)

    def where(rels: list[str]) -> str:
        names = list(dict.fromkeys(rels))
        return ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")

    for url, rels in rooted.items():
        fix = (f"write {url.lstrip('/') or 'index.html'}" if all("/" not in r for r in rels)
               else "write a path relative to the file")
        out.append(f"{url} starts with / — a page lives under /<slug>/, so it 404s; {fix} ({where(rels)})")
    for host, rels in outside.items():
        out.append(f"{host} is outside the page — its policy blocks the load; copy what it serves "
                   f"into the page ({where(rels)})")
    if len(out) > _MAX_WARNINGS:
        out = out[:_MAX_WARNINGS] + [f"… and {len(out) - _MAX_WARNINGS} more"]
    return out


def preflight(src: str | Path, *, cfg: Any = None, scan_identity: bool = True) -> Preflight:
    """What a publish of *src* would take, leave out, warn about and stop on,
    copying nothing. Raises :class:`PageError` for a refusal (a symlink, no
    files, over the caps)."""
    files, skipped = _files(Path(src).expanduser())
    if len(files) > MAX_FILES:
        raise PageError(f"{len(files)} files — a page holds at most {MAX_FILES}")
    sizes = [(rel, p.stat().st_size) for rel, p in files]
    total = sum(n for _r, n in sizes)
    if total > MAX_BYTES:
        tops: dict[str, int] = {}
        for rel, n in sizes:
            top = rel.split("/", 1)[0] + ("/" if "/" in rel else "")
            tops[top] = tops.get(top, 0) + n
        heavy = sorted(tops.items(), key=lambda kv: -kv[1])[:3]
        raise PageError(f"{total // 1_000_000} MB — a page holds at most {MAX_BYTES // 1_000_000} MB "
                        f"(largest: {', '.join(f'{t} {n / 1_000_000:.0f} MB' for t, n in heavy)})")
    hits =identity_hits(files, cfg) if scan_identity else []
    return Preflight(files=tuple(files), total=total, skipped=tuple(skipped),
                     warnings=tuple(page_warnings(files)), hits=tuple(hits))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(manifest: dict) -> str:
    """The version's fingerprint: sha256 of its manifest, canonical JSON."""
    body = json.dumps(manifest["files"], sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def identity_hits(files: list[tuple[str, Path]], cfg: Any = None) -> list[str]:
    """``"<file>: <placeholder> (<real>)"`` for each identity string in a text
    file of the page — paranoid mode's scan, reused before anything leaves."""
    from xlii.redact import build

    r = build(cfg)
    real_of = {ph: real for real, ph in r.pairs}
    hits: list[str] = []
    for rel, path in files:
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            continue                                   # an image, a font: no text to name anyone
        text = data.decode("utf-8", errors="replace")
        for ph in r.leaks(text):
            hits.append(f"{rel}: {ph} ({real_of[ph]})")
    return hits


def _versions(slug_dir: Path) -> list[int]:
    out = []
    for p in slug_dir.iterdir() if slug_dir.is_dir() else ():
        m = _VERSION.match(p.name)
        if m and p.is_dir():
            out.append(int(m.group(1)))
    return sorted(out)


def publish(src: str | Path, *, update: Optional[str] = None, allow_identity: bool = False,
            cfg: Any = None, base: Optional[Path] = None) -> Published:
    """Snapshot *src* as a new page, or as the next version of *update*."""
    pre = preflight(src, cfg=cfg, scan_identity=not allow_identity)
    if pre.hits:
        raise PageError("the page names you — edit it, or publish with --yes:\n  " + "\n  ".join(pre.hits))
    files = pre.files
    root = base or store_dir()
    if update is not None:
        if not is_slug(update) or not (root / update).is_dir():
            raise PageError(f"no page {update!r} to update (xlii page ls)")
        slug = update
    else:
        slug = new_slug()
    slug_dir = root / slug
    version = (_versions(slug_dir)[-1] + 1) if _versions(slug_dir) else 1
    dest = slug_dir / f"v{version}"
    dest.mkdir(parents=True, exist_ok=False)
    os.chmod(root, 0o700)
    entries = []
    for rel, path in files:
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, out)                     # contents only: no mode, no owner, no link
        entries.append({"path": rel, "size": out.stat().st_size, "sha256": _sha256(out)})
    manifest = {"slug": slug, "version": version, "files": entries}
    fp = fingerprint(manifest)
    manifest["fingerprint"] = fp
    from xlii.atomicio import write_text_atomic

    write_text_atomic(slug_dir / f"v{version}.manifest.json", json.dumps(manifest, indent=1), mode=0o600)
    write_text_atomic(slug_dir / "current", f"v{version}\n", mode=0o600)
    return Published(slug=slug, version=version, fingerprint=fp, files=len(entries),
                     skipped=pre.skipped, warnings=pre.warnings)


def current_version(slug: str, base: Optional[Path] = None) -> Optional[int]:
    if not is_slug(slug):
        return None
    try:
        m = _VERSION.match((( base or store_dir()) / slug / "current").read_text(encoding="utf-8").strip())
    except OSError:
        return None
    return int(m.group(1)) if m else None


def manifest(slug: str, version: int, base: Optional[Path] = None) -> Optional[dict]:
    try:
        return json.loads(((base or store_dir()) / slug / f"v{version}.manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_pages(base: Optional[Path] = None) -> list[dict]:
    root = base or store_dir()
    out = []
    for d in sorted(root.iterdir()) if root.is_dir() else ():
        if not (d.is_dir() and is_slug(d.name)):
            continue
        cur = current_version(d.name, root)
        man = manifest(d.name, cur, root) if cur else None
        deal = clients(d.name, root)
        out.append({"slug": d.name, "version": cur, "versions": _versions(d),
                    "fingerprint": (man or {}).get("fingerprint", ""),
                    "files": len((man or {}).get("files", [])),
                    "clients": None if deal is None else sorted(deal)})
    return out


def unpublish(slug: str, base: Optional[Path] = None) -> bool:
    """Remove the page and every version of it. False when there is none."""
    if not is_slug(slug):
        return False
    d = (base or store_dir()) / slug
    if not d.is_dir():
        return False
    shutil.rmtree(d)
    return True


# OP1 — deals: a link per client. A page with a ``clients.json`` is a deal: its
# bare link closes and each client reaches it at ``/c/<token>/`` (128 random
# bits, the slug nowhere in it, so dropping the token leads nowhere). Revoking
# a client deletes its token; the others keep working.
_CLIENT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _clients_path(slug: str, base: Optional[Path]) -> Path:
    return (base or store_dir()) / slug / "clients.json"


def clients(slug: str, base: Optional[Path] = None) -> Optional[dict[str, dict]]:
    """``{name: {"token", "created"}}`` for a deal; ``None`` for a page that is
    not one (no client link was ever minted)."""
    if not is_slug(slug):
        return None
    try:
        data = json.loads(_clients_path(slug, base).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}                                      # unreadable: a deal with no working link
    found = data.get("clients") if isinstance(data, dict) else None
    return {k: v for k, v in found.items() if isinstance(v, dict) and isinstance(v.get("token"), str)} \
        if isinstance(found, dict) else {}


def is_deal(slug: str, base: Optional[Path] = None) -> bool:
    return clients(slug, base) is not None


def _write_clients(slug: str, found: dict[str, dict], base: Optional[Path]) -> None:
    from xlii.atomicio import write_text_atomic

    write_text_atomic(_clients_path(slug, base), json.dumps({"clients": found}, indent=1, sort_keys=True), mode=0o600)


def add_client(slug: str, name: str, base: Optional[Path] = None) -> str:
    """Mint *name*'s link token on page *slug* (making it a deal). Refuses an
    unknown page, a bad name and a name that already holds one."""
    from datetime import datetime, timezone

    root = base or store_dir()
    if not is_slug(slug) or current_version(slug, root) is None:
        raise PageError(f"no page {slug!r} (xlii page ls)")
    n = (name or "").strip().lower()
    if not _CLIENT.match(n):
        raise PageError("a client name is 1–32 of a-z 0-9 _ -, starting with a letter or digit")
    found = clients(slug, root) or {}
    if n in found:
        raise PageError(f"{n} already holds a link to this page — revoke it first")
    token = new_slug()
    found[n] = {"token": token, "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _write_clients(slug, found, root)
    return token


def revoke_client(slug: str, name: str, base: Optional[Path] = None) -> bool:
    """Delete *name*'s token: its link answers 404 from the next request. The
    page stays a deal (its bare link stays closed). False when there is none."""
    found = clients(slug, base)
    n = (name or "").strip().lower()
    if not found or n not in found:
        return False
    del found[n]
    _write_clients(slug, found, base)
    return True


def client_of(token: str, base: Optional[Path] = None) -> Optional[tuple[str, str]]:
    """``(slug, client name)`` a client token opens, or ``None``. Compares
    every token in constant time; reads the deals on each call, so a revoke is
    immediate."""
    if not is_slug(token):
        return None
    root = base or store_dir()
    hit = None
    for d in sorted(root.iterdir()) if root.is_dir() else ():
        for name, entry in (clients(d.name, root) or {}).items() if is_slug(d.name) else ():
            if secrets.compare_digest(entry["token"], token):
                hit = (d.name, name)
    return hit


def client_view(token: str, base: Optional[Path] = None) -> Optional[str]:
    """The slug a client token opens, or ``None``."""
    hit = client_of(token, base)
    return hit[0] if hit else None


# OP4 — the payment block. On a deal whose current version a client accepted,
# the owner sets what to pay, a reference and a receive address; the server
# shows it (text + QR) and takes nothing. It belongs to that version: publish a
# new one and the block stops showing until it is set again.
_AMOUNT = re.compile(r"^[0-9A-Za-z][0-9A-Za-z .,_-]{0,39}$")
_ADDRESS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{13,599}$")
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:-]{0,59}$")
_PRIVATE = (re.compile(r"^[xyzuvt]prv", re.IGNORECASE),           # an extended private key
            re.compile(r"^[5KLc9][1-9A-HJ-NP-Za-km-z]{50,51}$"),    # a WIF private key
            re.compile(r"^(0x)?[0-9a-fA-F]{64}$"))                  # a raw 32-byte key


def _payment_path(slug: str, base: Optional[Path]) -> Path:
    return (base or store_dir()) / slug / "payment.json"


def set_payment(slug: str, *, amount: str, address: str, reference: str = "",
                base: Optional[Path] = None) -> dict:
    """Set the payment block on deal *slug*'s current version. Refuses a page
    that is not a deal, a version no client accepted, and an address that is
    shaped like a key or a seed phrase rather than a receive address."""
    from datetime import datetime, timezone

    from xlii.pages_inbox import deal_id, records

    root = base or store_dir()
    if not is_deal(slug, root):
        raise PageError(f"{slug!r} is not a deal (xlii page deal {slug} --client <name>)")
    version = current_version(slug, root)
    fp = (manifest(slug, version, root) or {}).get("fingerprint", "") if version else ""
    if not any(r.get("choice") == "accept" and r.get("fingerprint") == fp for r in records(slug, root)):
        raise PageError(f"no client accepted v{version} — the payment block goes on an accepted version")
    amount, address, reference = amount.strip(), address.strip(), reference.strip()
    if not _AMOUNT.match(amount):
        raise PageError("the amount is up to 40 letters, digits, spaces and . , _ - (e.g. 0.015 BTC)")
    if any(p.match(address) for p in _PRIVATE) or " " in address:
        raise PageError("that looks like a private key or a seed phrase — give a receive address, never a key")
    if not _ADDRESS.match(address):
        raise PageError("a receive address is 14–600 letters, digits and : . _ - with no spaces")
    reference = reference or f"{deal_id(slug)}-v{version}"
    if not _REFERENCE.match(reference):
        raise PageError("the reference is up to 60 letters, digits, spaces and . _ : -")
    block = {"amount": amount, "address": address, "reference": reference, "version": version,
             "fingerprint": fp, "set": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    from xlii.atomicio import write_text_atomic

    write_text_atomic(_payment_path(slug, root), json.dumps(block, indent=1), mode=0o600)
    return block


def payment_for(slug: str, version: int, base: Optional[Path] = None) -> Optional[dict]:
    """The payment block for *version* of deal *slug*, or ``None`` — set for
    another version, or the fingerprint no longer the version's, is none."""
    root = base or store_dir()
    if not is_slug(slug) or not is_deal(slug, root):
        return None
    try:
        block = json.loads(_payment_path(slug, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    fp = (manifest(slug, version, root) or {}).get("fingerprint", "")
    if not isinstance(block, dict) or block.get("version") != version or not fp or block.get("fingerprint") != fp:
        return None
    if not (_AMOUNT.match(str(block.get("amount", ""))) and _ADDRESS.match(str(block.get("address", "")))
            and _REFERENCE.match(str(block.get("reference", "")))):
        return None                                    # a hand-edited file that fails the checks shows nothing
    return block


def clear_payment(slug: str, base: Optional[Path] = None) -> bool:
    if not is_slug(slug):
        return False
    try:
        _payment_path(slug, base).unlink()
        return True
    except (OSError, ValueError):
        return False


def client_link(token: str) -> str:
    from xlii.onion_setup import PAGES, hostname

    host = hostname(PAGES)
    return f"http://{host}/c/{token}/" if host else f"(no pages onion yet: xlii tor setup --pages <port>) /c/{token}/"


def link(slug: str, version: Optional[int] = None) -> str:
    """The page's onion link, or a note when the pages onion is not published."""
    from xlii.onion_setup import PAGES, hostname

    host = hostname(PAGES)
    tail = f"{slug}/" + (f"v{version}/" if version else "")
    return f"http://{host}/{tail}" if host else f"(no pages onion yet: xlii tor setup --pages <port>) /{tail}"
