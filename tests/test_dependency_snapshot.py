"""scripts/uv_lock_snapshot.py — the lock as a dependency-graph snapshot."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location("uv_lock_snapshot", ROOT / "scripts" / "uv_lock_snapshot.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_snapshot_reflects_the_lock_pins_and_is_valid_json(tmp_path):
    """source: property snapshot reflects the lock pins and is valid json"""
    snap = _mod().build(sha="a" * 40, ref="refs/heads/main", job_id="t", now=1_800_000_000)
    assert snap["sha"] == "a" * 40 and snap["job"]["correlator"] == "uv-lock-submission"
    resolved = snap["manifests"]["uv.lock"]["resolved"]
    assert resolved and all(k.startswith("pkg:pypi/") and "@" in k for k in resolved)
    assert all(v["relationship"] in ("direct", "indirect") for v in resolved.values())
    # dependencies point at keys in the same manifest
    assert all(d in resolved for v in resolved.values() for d in v["dependencies"])
    # the three pins the stale graph got wrong are the lock's, not the old ones
    by = {k.split("@")[0]: k.split("@")[1] for k in resolved}
    assert by["pkg:pypi/pyjwt"] >= "2.14" and by["pkg:pypi/urllib3"] >= "2.8" and by["pkg:pypi/pypdf"] >= "6.19"
    assert resolved["pkg:pypi/pypdf@" + by["pkg:pypi/pypdf"]]["relationship"] == "direct"
    json.dumps(snap)
