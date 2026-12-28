"""Divergence stamp — has this install been under the knife? (alt-version V0)

Compares the installed ``xlii/**/*.py`` against the wheel's own ``RECORD``
manifest (PEP 427: pip writes a sha256 for every file it installs). No
network, no startup cost: computed lazily, once per process, when About or
doctor asks. A label, never a lock — nothing here refuses, repairs, or nags.

States:

* ``stock``   — every shipped ``.py`` matches RECORD, nothing added.
* ``alt``     — changed, added, or missing files under the package tree.
* ``dev``     — an editable install (``direct_url.json`` says so) or the
  running package isn't the one RECORD describes (a source checkout on
  ``PYTHONPATH`` shadowing an install). Developers are staff, not mutants.
* ``unknown`` — no dist-info / RECORD to compare against (plain source
  checkout, some distro packages). Honesty over guessing.

``short_hash`` (first 6 hex of a sha256 over the sorted drift manifest) is the
deterministic seed V1's third zodiac sign derives from: the same mutation
always yields the same sign. User-space curation (personas, plugins, config)
lives outside the package tree and never counts.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

STOCK = "stock"
ALT = "alt"
DEV = "dev"
UNKNOWN = "unknown"

PACKAGE = "xlii"

# Paths skipped on BOTH sides of the compare, each named for why:
# * ``__pycache__`` — bytecode the interpreter writes at import time; RECORD
#   lists it hashless (or not at all), so it can never match or mismatch.
# Stamp-written files (``xlii/__init__.py``'s ``__version__`` line and
# ``xlii/help/manifest.yaml``, both by scripts/stamp_version.py) need no
# exclusion: the stamp runs before the wheel is built, so RECORD already
# hashes the stamped bytes — and manifest.yaml isn't ``.py`` anyway.
EXCLUDED_DIRS = frozenset({"__pycache__"})


@dataclass(frozen=True)
class Drift:
    """One drifted file: ``kind`` ∈ {changed, added, missing}; ``path`` is
    relative to the install root (``xlii/agent.py``)."""
    path: str
    kind: str


@dataclass(frozen=True)
class Divergence:
    state: str
    files: tuple[Drift, ...] = ()
    short_hash: str = ""


def _record_digest(data: bytes) -> str:
    """RECORD's hash encoding: urlsafe base64 of the raw sha256, unpadded."""
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _in_scope(rel: str) -> bool:
    parts = Path(rel).parts
    return (
        len(parts) >= 2
        and parts[0] == PACKAGE
        and rel.endswith(".py")
        and not any(p in EXCLUDED_DIRS for p in parts)
    )


def _record_entries(dist: Any) -> dict[str, str]:
    """``{path: sha256}`` straight from RECORD. Not ``dist.files``: on 3.12+
    that silently drops entries whose file is gone, hiding exactly the
    ``missing`` drift this module exists to see. Hashless or non-sha256 rows
    (RECORD itself, bytecode) are skipped."""
    import csv

    try:
        raw = dist.read_text("RECORD")
    except Exception:  # noqa: BLE001
        raw = None
    out: dict[str, str] = {}
    for row in csv.reader((raw or "").splitlines()):
        if len(row) < 2 or not row[1].startswith("sha256="):
            continue
        out[Path(row[0]).as_posix()] = row[1][len("sha256="):]
    return out


def _is_editable(dist: Any) -> bool:
    try:
        raw = dist.read_text("direct_url.json")
        return bool(raw and json.loads(raw).get("dir_info", {}).get("editable"))
    except Exception:  # noqa: BLE001 — unreadable marker ⇒ not provably editable
        return False


def _manifest_hash(files: tuple[Drift, ...], digests: dict[str, str]) -> str:
    """sha256 over the sorted manifest. Each line carries the file's current
    digest, so two different edits to the same file get different hashes."""
    lines = sorted(f"{d.kind} {d.path} {digests.get(d.path, '')}" for d in files)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:6]


def compute(dist: Any, package_dir: Optional[Path] = None) -> Divergence:
    """Divergence of *dist* (an ``importlib.metadata`` Distribution). When
    *package_dir* is given and isn't the package RECORD describes, the running
    code is someone else's tree → ``dev``."""
    if _is_editable(dist):
        return Divergence(DEV)
    entries = _record_entries(dist)
    if not entries:
        return Divergence(UNKNOWN)
    root = Path(dist.locate_file(""))
    installed_pkg = (root / PACKAGE).resolve()
    if package_dir is not None and Path(package_dir).resolve() != installed_pkg:
        return Divergence(DEV)

    expected = {rel: want for rel, want in entries.items() if _in_scope(rel)}

    drift: list[Drift] = []
    digests: dict[str, str] = {}
    for rel, want in expected.items():
        try:
            got = _record_digest((root / rel).read_bytes())
        except FileNotFoundError:
            drift.append(Drift(rel, "missing"))
            continue
        except OSError:
            got = ""   # unreadable counts as changed — can't vouch for it
        if got != want:
            drift.append(Drift(rel, "changed"))
            digests[rel] = got
    if installed_pkg.is_dir():
        for f in installed_pkg.rglob("*.py"):
            rel = f.relative_to(root).as_posix()
            if _in_scope(rel) and rel not in expected:
                drift.append(Drift(rel, "added"))
                try:
                    digests[rel] = _record_digest(f.read_bytes())
                except OSError:
                    digests[rel] = ""

    files = tuple(sorted(drift, key=lambda d: (d.path, d.kind)))
    if not files:
        return Divergence(STOCK)
    return Divergence(ALT, files, _manifest_hash(files, digests))


_CACHED: Optional[Divergence] = None


def divergence() -> Divergence:
    """This process's install, computed once and cached (never at startup —
    the first caller pays)."""
    global _CACHED
    if _CACHED is None:
        _CACHED = _live()
    return _CACHED


def _live() -> Divergence:
    try:
        from importlib.metadata import PackageNotFoundError, distribution

        import xlii

        try:
            dist = distribution(PACKAGE)
        except PackageNotFoundError:
            return Divergence(UNKNOWN)
        return compute(dist, Path(xlii.__file__).parent)
    except Exception:  # noqa: BLE001 — a label must never break the caller
        return Divergence(UNKNOWN)


def alt_version_str(div: Optional[Divergence] = None, version: Optional[str] = None) -> str:
    """The version with a PEP 440 local segment for bug-report-shaped output:
    ``0.26249.5831+alt.9c3e2f`` · ``0.26249.5831+dev`` · plain for stock (and
    for unknown — there's no manifest to claim a mutation against). An edge
    build already carries a label, so the segment joins it with a dot."""
    if version is None:
        import xlii
        version = xlii.__version__
    div = divergence() if div is None else div
    sep = "." if "+" in version else "+"     # an edge build's label grows: +edge.scorpio.alt.9c3e2f
    if div.state == ALT:
        return f"{version}{sep}alt.{div.short_hash}"
    if div.state == DEV:
        return f"{version}{sep}dev"
    return version
