#!/usr/bin/env python
"""uv.lock → a GitHub dependency-graph snapshot (stdout), for the Dependency
Submission API.

Why: GitHub's own uv.lock parser stopped reading this repo's lock after uv
moved it to ``revision = 5`` (2026-10-03). The dependency graph kept the last
parse it managed, so 24 Dependabot alerts stayed open for pins that had
already been bumped (PyJWT 2.13→2.15.1, urllib3 2.7→2.8, pypdf 6.16→6.19).
Submitting a snapshot is the sanctioned door for a format GitHub cannot
parse; `.github/workflows/dependency-snapshot.yml` runs this on every push
to main that touches the lock, and Dependabot grades the submitted graph.

    python scripts/uv_lock_snapshot.py > snapshot.json
    gh api -X POST repos/<owner>/<repo>/dependency-graph/snapshots --input snapshot.json

Stdlib only (tomllib, 3.11+). Reads GITHUB_SHA / GITHUB_REF / GITHUB_RUN_ID
when present, else the checkout's HEAD and refs/heads/main.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _names(seq) -> set[str]:
    out: set[str] = set()
    for s in seq or []:
        m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", str(s))
        if m:
            out.add(m.group(1).lower().replace("_", "-"))
    return out


def build(lock_path: Path = ROOT / "uv.lock", pyproject_path: Path = ROOT / "pyproject.toml",
          *, sha: str = "", ref: str = "", job_id: str = "", now: float | None = None) -> dict:
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    py = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = py.get("project", {})
    direct = _names(project.get("dependencies"))
    for extra in (project.get("optional-dependencies") or {}).values():
        direct |= _names(extra)
    self_name = str(project.get("name", "")).lower()
    resolved: dict[str, dict] = {}
    for p in lock.get("package", []):
        name, version = str(p.get("name", "")).lower(), p.get("version")
        if not name or not version or name == self_name:
            continue
        purl = f"pkg:pypi/{name}@{version}"
        resolved[purl] = {
            "package_url": purl,
            "relationship": "direct" if name in direct else "indirect",
            "scope": "runtime",
            "dependencies": [f"pkg:pypi/{str(d.get('name', '')).lower()}"
                             for d in p.get("dependencies", []) if isinstance(d, dict)],
        }
    by_name = {k.split("@", 1)[0]: k for k in resolved}
    for r in resolved.values():
        r["dependencies"] = [by_name[d] for d in r["dependencies"] if d in by_name]
    if not sha:
        sha = os.environ.get("GITHUB_SHA") or subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    ref = ref or os.environ.get("GITHUB_REF") or "refs/heads/main"
    t = time.time() if now is None else now
    return {
        "version": 0,
        "sha": sha,
        "ref": ref,
        "job": {"correlator": "uv-lock-submission",
                "id": job_id or os.environ.get("GITHUB_RUN_ID") or f"manual-{int(t)}"},
        "detector": {"name": "xlii-uv-lock", "version": "1",
                     "url": "https://github.com/xlii-computer/xlii-lab/blob/main/scripts/uv_lock_snapshot.py"},
        "scanned": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)),
        "manifests": {"uv.lock": {"name": "uv.lock", "file": {"source_location": "uv.lock"},
                                  "resolved": resolved}},
    }


def main() -> int:
    json.dump(build(), sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
