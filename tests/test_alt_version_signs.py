"""Alt-version V1 — the third zodiac on About, the surgery notes in doctor.

The divergence itself (V0) is tested in test_alt_version.py; here a fixture
``Divergence`` is patched in so no real install is inspected."""

from __future__ import annotations

from datetime import date

import pytest

import xlii.alt_version as av
from xlii import version_mutation_sign
from xlii.about import ALT_FOOTER, about_lines, about_payload, about_receipt


def _alt(n: int, short_hash: str = "9c3e2f") -> av.Divergence:
    files = tuple(av.Drift(f"xlii/m{i}.py", "changed") for i in range(n))
    return av.Divergence(av.ALT, files, short_hash)


@pytest.fixture
def install(monkeypatch):
    """Pin the process divergence to a fixture value."""
    def _set(div: av.Divergence) -> None:
        monkeypatch.setattr(av, "_CACHED", div)
    return _set


@pytest.mark.parametrize("n, sign", [
    (1, "shop raccoon"), (3, "shop raccoon"),
    (4, "feral"), (10, "feral"),
    (11, "cryptid"), (40, "cryptid"),
])
def test_alt_sign_by_drift_scale(n, sign):
    """source: spec proposals/done/alt-version.md V1 (the third zodiac on About, the surgery notes)"""
    assert version_mutation_sign(_alt(n)) == sign


def test_non_alt_signs():
    """source: spec proposals/done/alt-version.md V1 (the third zodiac on About, the surgery notes)"""
    assert version_mutation_sign(av.Divergence(av.STOCK)) == ""
    assert version_mutation_sign(av.Divergence(av.DEV)) == "staff build"
    assert version_mutation_sign(av.Divergence(av.UNKNOWN)) == "mystery meat"


def test_same_hash_same_sign_across_runs():
    """source: spec proposals/done/alt-version.md V1 (the third zodiac on About, the surgery notes)"""
    a, b = _alt(5, "abc123"), _alt(5, "abc123")
    assert a == b and version_mutation_sign(a) == version_mutation_sign(b)


@pytest.mark.parametrize("div", [av.Divergence(av.STOCK), av.Divergence(av.DEV), av.Divergence(av.UNKNOWN)])
def test_non_alt_about_is_unchanged(install, div, monkeypatch):
    # Baseline = About with the mutation seam returning nothing (today's shape).
    """source: spec proposals/done/alt-version.md V1 (the third zodiac on About, the surgery notes)"""
    monkeypatch.setattr("xlii.about._mutation", lambda: "")
    before = about_lines(when=date(2026, 9, 25))
    monkeypatch.undo()
    install(div)
    after = about_lines(when=date(2026, 9, 25))
    assert after == before
    assert ALT_FOOTER not in after
    assert about_receipt()["mutation"] == ""


def test_feral_about_snapshot(install):
    """source: spec proposals/done/alt-version.md V1 (the third zodiac on About, the surgery notes)"""
    install(_alt(6))
    receipt = about_receipt(version="0.26268.6556")
    assert receipt["mutation"] == "feral"
    assert receipt["signs"] == "libra · year of the horse · feral"
    lines = about_lines(when=date(2026, 9, 25))
    signs_at = next(i for i, ln in enumerate(lines) if ln.endswith(" · feral"))
    assert lines[signs_at + 1] == ALT_FOOTER
    assert lines[-1] != ALT_FOOTER          # the tagline still closes About


def test_face_payload_inherits_the_third_sign(install):
    """source: spec proposals/done/alt-version.md V1 (the third zodiac on About, the surgery notes)"""
    install(_alt(2))
    assert about_payload()["signs"].endswith(" · shop raccoon")


def _finding_texts(tmp_path) -> list[str]:
    from xlii.doctor import collect_doctor_findings

    report = collect_doctor_findings(
        tmp_path, config_file=tmp_path / "none.json", include_project=False)
    return [f.message for f in report.findings]


def test_doctor_prints_the_manifest(install, tmp_path):
    """source: shape"""
    div = av.Divergence(av.ALT, (av.Drift("xlii/agent.py", "changed"),
                           av.Drift("xlii/extra.py", "added")), "9c3e2f")
    install(div)
    texts = _finding_texts(tmp_path)
    head = next(t for t in texts if t.startswith("install: "))
    assert head == ("install: shop raccoon — 2 files differ from the shipped "
                    "wheel (+alt.9c3e2f)")
    assert "  changed: xlii/agent.py" in texts
    assert "  added: xlii/extra.py" in texts


def test_doctor_caps_a_long_manifest(install, tmp_path):
    """source: shape"""
    install(_alt(25))
    texts = _finding_texts(tmp_path)
    assert sum(t.startswith("  changed: ") for t in texts) == 20
    assert "  … and 5 more" in texts


def test_doctor_names_dev_and_stock(install, tmp_path):
    """source: shape"""
    install(av.Divergence(av.DEV))
    assert any(t.startswith("install: staff build") for t in _finding_texts(tmp_path))
    install(av.Divergence(av.STOCK))
    assert "install: stock — matches the shipped wheel" in _finding_texts(tmp_path)
