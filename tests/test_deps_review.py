"""Lock-diff reviewer (proposals/supply-chain.md S0). Pure fixtures, no git, no network."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone

import pytest

from xlii.doctor import _deps_findings, collect_doctor_findings, review_lock_texts
from xlii.findings import Finding

PYPROJECT = """\
[project]
name = "demo"
dependencies = ["Left_Pad>=1"]

[project.optional-dependencies]
dev = ["pytest>=8"]

[dependency-groups]
test = ["cov"]
"""

_NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)
_FRESH = "2026-10-31T00:00:00Z"


def _q(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _pkg(
    name: str,
    version: str,
    *,
    deps: tuple[str, ...] = (),
    sdist_hash: str = "sha256:sdist",
    wheel_hashes: tuple[str, ...] = ("sha256:wheel",),
    registry: str = "https://pypi.org/simple",
    upload: str = "2020-01-01T00:00:00Z",
) -> str:
    """One real ``[[package]]`` table."""
    sdist_url = _q("https://example.invalid/p.tar.gz")
    wheel_url = _q("https://example.invalid/p.whl")
    lines = [
        "[[package]]",
        f"name = {_q(name)}",
        f"version = {_q(version)}",
        f"source = {{ registry = {_q(registry)} }}",
    ]
    if deps:
        lines.append("dependencies = [")
        lines.extend(f"    {{ name = {_q(dep)} }}," for dep in deps)
        lines.append("]")
    stamped = f"size = 1, upload-time = {_q(upload)}"
    lines.append(f"sdist = {{ url = {sdist_url}, hash = {_q(sdist_hash)}, {stamped} }}")
    lines.append("wheels = [")
    for wheel_hash in wheel_hashes:
        row = f"{{ url = {wheel_url}, hash = {_q(wheel_hash)}, {stamped} }},"
        lines.append(f"    {row}")
    lines.append("]")
    return "\n".join([*lines, ""])


def _lock(*pkgs: str) -> str:
    body = "\n".join(pkg.strip() for pkg in pkgs)
    return f"version = 1\nrequires-python = {_q('>=3.11')}\n{body}\n"


def test_major_bump_is_warn():
    """source: spec proposals/supply-chain.md S0 (a major bump is one warn)"""
    findings = review_lock_texts(
        _lock(_pkg("leftpad", "12.3")),
        _lock(_pkg("leftpad", "13.0")),
        PYPROJECT,
    )
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].subject == "leftpad"
    assert findings[0].source == "deps review"
    assert findings[0].message == "leftpad 12.3 → 13.0 is a major bump"


def test_surprise_transitive_names_the_puller():
    """source: spec proposals/supply-chain.md S0 (a surprise transitive names its puller)"""
    base = _lock(_pkg("leftpad", "1.0.0"))
    head = _lock(
        _pkg("leftpad", "1.0.0", deps=("sneaky",)),
        _pkg("sneaky", "0.1.0"),
    )
    findings = review_lock_texts(base, head, PYPROJECT)
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert "sneaky" in findings[0].message
    assert "leftpad" in findings[0].message
    assert findings[0].message == (
        "sneaky 0.1.0 is new and in no pyproject.toml dependency list; pulled by leftpad"
    )

    optional = PYPROJECT.replace('dev = ["pytest>=8"]', 'dev = ["pytest>=8", "sneaky"]')
    assert review_lock_texts(base, head, optional) == []
    groups = PYPROJECT.replace(
        'test = ["cov"]',
        'test = ["sneaky", {include-group = "dev"}]',
    )
    assert review_lock_texts(base, head, groups) == []
    # Left_Pad in dependencies normalizes to left-pad, so a new left-pad is not a surprise.
    assert review_lock_texts(_lock(), _lock(_pkg("left-pad", "1.0.0")), PYPROJECT) == []


def test_moved_source_is_warn():
    """source: spec proposals/supply-chain.md S0 (a moved source is one warn)"""
    findings = review_lock_texts(
        _lock(_pkg("leftpad", "1.2.3")),
        _lock(_pkg("leftpad", "1.2.3", registry="https://evil.example/simple")),
        PYPROJECT,
    )
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].message == (
        "leftpad source moved from https://pypi.org/simple to https://evil.example/simple"
    )


def test_same_version_hash_change_is_bad():
    """source: spec proposals/supply-chain.md S0 (a same-version hash change is the only finding)"""
    findings = review_lock_texts(
        _lock(_pkg("leftpad", "1.2.3", upload=_FRESH)),
        _lock(_pkg("leftpad", "1.2.3", wheel_hashes=("sha256:other",), upload=_FRESH)),
        PYPROJECT,
        now=_NOW,
    )
    assert len(findings) == 1
    assert findings[0].severity == "bad"
    assert findings[0].message == "leftpad 1.2.3 hash changed with no version change"


def test_fresh_upload_is_note():
    """source: spec proposals/supply-chain.md S0 (a fresh upload on a patch bump is a note)"""
    findings = review_lock_texts(
        _lock(_pkg("leftpad", "1.2.3")),
        _lock(_pkg("leftpad", "1.2.4", upload=_FRESH)),
        PYPROJECT,
        now=_NOW,
    )
    assert len(findings) == 1
    assert findings[0].severity == "note"
    assert findings[0].message == "leftpad 1.2.4 uploaded within 72 hours"


def test_patch_and_minor_bumps_are_quiet():
    """source: spec proposals/supply-chain.md S0 (patch and minor bumps are quiet)"""
    assert review_lock_texts(
        _lock(_pkg("left-pad", "1.2.3")),
        _lock(_pkg("left-pad", "1.2.4")),
        PYPROJECT,
    ) == []
    assert review_lock_texts(
        _lock(_pkg("left-pad", "1.2.3")),
        _lock(_pkg("left-pad", "1.3.0")),
        PYPROJECT,
    ) == []


def test_findings_sort_worst_first():
    """source: spec proposals/supply-chain.md S0 (findings sort worst first)"""
    base = _lock(
        _pkg("m", "1.0.0", wheel_hashes=("sha256:old",)),
        _pkg("a", "1.2.3"),
        _pkg("z", "1.0.0"),
    )
    head = _lock(
        _pkg("m", "1.0.0", wheel_hashes=("sha256:new",), upload=_FRESH),
        _pkg("a", "2.0.0"),
        _pkg("b", "9.0.0"),
        _pkg("z", "1.0.1", upload=_FRESH),
    )
    findings = review_lock_texts(base, head, PYPROJECT, now=_NOW)
    assert [found.severity for found in findings] == ["bad", "warn", "warn", "note"]
    assert [found.subject for found in findings] == ["m", "a", "b", "z"]


def test_finding_rejects_unknown_severity():
    """source: invariant an unknown severity is refused"""
    with pytest.raises(ValueError):
        Finding("x", "loud", "m", "s")


def test_cli_review_always_exits_zero(monkeypatch, capsys):
    """source: spec proposals/supply-chain.md S0 (deps review always exits 0)"""
    from xlii.cmds.deps import cmd_deps_review

    assert _deps_findings.__name__ == "_deps_findings"

    def listed(base: str = "origin/main", root=None, *, now=None):
        return [
            Finding("m", "bad", "m hash changed", "deps review"),
            Finding("z", "note", "z fresh", "deps review"),
        ]

    monkeypatch.setattr("xlii.doctor._deps_findings", listed)
    code = cmd_deps_review(argparse.Namespace(base=None))
    out = capsys.readouterr().out
    assert code == 0
    bad_at = out.find("bad: m hash changed")
    note_at = out.find("note: z fresh")
    assert bad_at != -1 and note_at != -1 and bad_at < note_at

    monkeypatch.setattr("xlii.doctor._deps_findings", lambda *args, **kwargs: [])
    code = cmd_deps_review(argparse.Namespace(base=None))
    assert code == 0
    assert capsys.readouterr().out == "no findings\n"


def test_doctor_section_does_not_fail_without_git(tmp_path, monkeypatch):
    """source: invariant a git-less tree adds no doctor-bad from the dependencies section"""
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    events: list[tuple[str, object]] = []
    report = collect_doctor_findings(
        tmp_path,
        include_project=False,
        config_file=tmp_path / "config.json",
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    assert ("header", "dependencies") in events
    notes = [payload for kind, payload in events if kind == "note"]
    assert any("uv.lock" in str(payload) for payload in notes)
    assert not any(
        finding.severity == "bad" and "uv.lock" in finding.message
        for finding in report.findings
    )
