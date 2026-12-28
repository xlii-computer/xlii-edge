"""alt-version V0 gate: fixture dist-info trees in tmp_path — no network, no
real install touched."""

from __future__ import annotations

import json
from importlib.metadata import Distribution

import pytest

from xlii import alt_version as av

_FILES = {
    "xlii/__init__.py": b'__version__ = "0.1"\n',
    "xlii/agent.py": b"def run():\n    return 1\n",
    "xlii/sub/tool.py": b"X = 2\n",
}


def _site(tmp_path, *, files=_FILES, direct_url=None, record=True):
    site = tmp_path / "site"
    for rel, data in files.items():
        p = site / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    # Interpreter litter — excluded on both sides.
    cache = site / "xlii" / "__pycache__"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "agent.cpython-313.pyc").write_bytes(b"\x00junk")
    info = site / "xlii-0.1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: xlii\nVersion: 0.1\n")
    if record:
        lines = [f"{rel},sha256={av._record_digest(data)},{len(data)}"
                 for rel, data in files.items()]
        lines += ["xlii/__pycache__/agent.cpython-313.pyc,,",
                  "xlii-0.1.dist-info/RECORD,,",
                  "../../../bin/xlii,sha256=abc,3"]
        (info / "RECORD").write_text("\n".join(lines) + "\n")
    if direct_url is not None:
        (info / "direct_url.json").write_text(json.dumps(direct_url))
    return site, Distribution.at(info)


def test_stock_verifies_clean(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    _site_, dist = _site(tmp_path)
    div = av.compute(dist)
    assert div == av.Divergence(av.STOCK)
    assert av.alt_version_str(div, "0.1") == "0.1"


def test_one_edited_file_flips_to_alt(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    site, dist = _site(tmp_path)
    (site / "xlii" / "agent.py").write_bytes(b"def run():\n    return 2\n")
    div = av.compute(dist)
    assert div.state == av.ALT
    assert div.files == (av.Drift("xlii/agent.py", "changed"),)
    assert len(div.short_hash) == 6
    assert av.alt_version_str(div, "0.1") == f"0.1+alt.{div.short_hash}"


def test_added_file_flags(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    site, dist = _site(tmp_path)
    (site / "xlii" / "sub" / "mine.py").write_bytes(b"pass\n")
    div = av.compute(dist)
    assert div.state == av.ALT
    assert div.files == (av.Drift("xlii/sub/mine.py", "added"),)


def test_missing_file_flags(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    site, dist = _site(tmp_path)
    (site / "xlii" / "sub" / "tool.py").unlink()
    div = av.compute(dist)
    assert div.files == (av.Drift("xlii/sub/tool.py", "missing"),)


def test_pycache_and_outside_package_never_count(tmp_path):
    """source: invariant pycache and outside package never count"""
    site, dist = _site(tmp_path)
    (site / "xlii" / "__pycache__" / "new.cpython-313.pyc").write_bytes(b"x")
    (site / "xlii" / "__pycache__" / "stray.py").write_bytes(b"x")
    (site / "other_pkg.py").write_bytes(b"x")          # user-space, not core
    assert av.compute(dist).state == av.STOCK


def test_same_mutation_same_hash_different_mutation_differs(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    site, dist = _site(tmp_path)
    target = site / "xlii" / "agent.py"
    target.write_bytes(b"edit one\n")
    a = av.compute(dist).short_hash
    assert av.compute(dist).short_hash == a
    target.write_bytes(b"edit two\n")
    assert av.compute(dist).short_hash != a


def test_editable_marker_yields_dev(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    site, dist = _site(tmp_path, direct_url={"url": "file:///src",
                                             "dir_info": {"editable": True}})
    (site / "xlii" / "agent.py").write_bytes(b"hacked\n")
    div = av.compute(dist)
    assert div == av.Divergence(av.DEV)
    assert av.alt_version_str(div, "0.1") == "0.1+dev"


def test_running_package_elsewhere_yields_dev(tmp_path):
    """source: shape"""
    _site_, dist = _site(tmp_path)
    checkout = tmp_path / "checkout" / "xlii"
    checkout.mkdir(parents=True)
    assert av.compute(dist, package_dir=checkout).state == av.DEV


def test_matching_package_dir_still_compares(tmp_path):
    """source: shape"""
    site, dist = _site(tmp_path)
    assert av.compute(dist, package_dir=site / "xlii").state == av.STOCK


def test_missing_record_yields_unknown(tmp_path):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    _site_, dist = _site(tmp_path, record=False)
    div = av.compute(dist)
    assert div == av.Divergence(av.UNKNOWN)
    assert av.alt_version_str(div, "0.1") == "0.1"


def test_divergence_is_cached_once_per_process(monkeypatch):
    """source: invariant divergence is cached once per process"""
    calls = []
    monkeypatch.setattr(av, "_CACHED", None)
    monkeypatch.setattr(av, "_live", lambda: calls.append(1) or av.Divergence(av.STOCK))
    assert av.divergence().state == av.STOCK
    av.divergence()
    assert calls == [1]


def test_live_never_raises(monkeypatch):
    """source: invariant live never raises"""
    def boom(_name):
        raise RuntimeError("broken metadata")
    monkeypatch.setattr("importlib.metadata.distribution", boom)
    assert av._live() == av.Divergence(av.UNKNOWN)


@pytest.mark.parametrize("state,expect", [
    (av.STOCK, "9.9"), (av.UNKNOWN, "9.9"), (av.DEV, "9.9+dev"),
])
def test_alt_version_str_forms(state, expect):
    """source: spec proposals/done/alt-version.md V0 (the gate: dist-info fixtures)"""
    assert av.alt_version_str(av.Divergence(state), "9.9") == expect
