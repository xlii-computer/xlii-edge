"""The edge mint (proposals/xlii-edge.md E1): ``<version>+edge.<sign>`` on the
stripped tree only, read once with its sign once."""

from __future__ import annotations

import datetime
import importlib.util
import subprocess
from pathlib import Path

import pytest

import xlii

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("stamp_version", ROOT / "scripts" / "stamp_version.py")
SV = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SV)

EDGE = "0.26306.11481+edge.scorpio"


def test_an_edge_label_keeps_the_stamps_date_and_count():
    """source: spec proposals/xlii-edge.md (E1 gate: version_stamp returns the same date and test count as for the bare version)"""
    assert xlii.version_stamp(EDGE) == xlii.version_stamp("0.26306.11481") == (0, datetime.date(2026, 11, 2), 11481)
    assert xlii.version_label(EDGE) == "edge.scorpio" and xlii.version_label("0.26306.11481") == ""
    assert xlii.version_sign(EDGE) == "scorpio"
    assert xlii.version_stamp("0.26306.11481+") is None and xlii.version_stamp("0.26306.11481+Edge") is None


def test_xlii_version_reads_the_version_once_and_its_sign_once(monkeypatch, capsys):
    """source: spec proposals/xlii-edge.md (E1 gate: xlii --version on that snapshot reads the version once with its sign once)"""
    import xlii.cli as cli

    monkeypatch.setattr(xlii, "__version__", EDGE)
    monkeypatch.setattr(cli, "__version__", EDGE)
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--version"])
    out = capsys.readouterr().out.strip()
    assert out == f"xlii {EDGE} year of the horse"
    assert out.count("scorpio") == 1
    assert xlii.version_season_line("0.26306.11481") == "scorpio · year of the horse"   # a release keeps its sign


def test_the_mint_reads_the_sign_from_the_stamps_own_date():
    """source: owner 2026-11-01 "if someone has the +edge.scorpio or +edge.aquarius version.. and the public is the same.. they will know it" """
    from packaging.version import Version

    v, sign = SV.edge_version(0, datetime.date(2026, 11, 2), 11481)
    assert (v, sign) == (EDGE, "scorpio")
    assert Version(v).local == "edge.scorpio" and Version(v).public == "0.26306.11481"
    assert SV.edge_version(0, datetime.date(2026, 11, 23), 11600) == ("0.26327.11600+edge.sagittarius", "sagittarius")
    assert SV.edge_title("scorpio", datetime.date(2026, 11, 2)) == "edge · scorpio 2026"


def _fake_tree(tmp_path: Path) -> Path:
    init = tmp_path / "xlii" / "__init__.py"
    init.parent.mkdir()
    init.write_text('"""x"""\n\n__version__ = "0.26276.7050"\n')
    (tmp_path / "xlii" / "help").mkdir()
    (tmp_path / "xlii" / "help" / "manifest.yaml").write_text("version: 1\nref: main\n")
    return init


def test_a_red_suite_mints_nothing_and_tells_ci_nothing(monkeypatch, tmp_path, capsys):
    """source: spec proposals/xlii-edge.md (E1 gate: a red suite on the snapshot leaves no tag)"""
    init = _fake_tree(tmp_path)
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(SV, "INIT", init)
    monkeypatch.setattr(SV, "run_suite", lambda: (1, 11480))
    monkeypatch.setattr("sys.argv", ["stamp_version.py", "--edge"])
    assert SV.main() == 1
    assert '__version__ = "0.26276.7050"' in init.read_text() and not out.exists()
    assert "REFUSED" in capsys.readouterr().err


def test_a_green_suite_mints_the_snapshot_and_hands_ci_the_tag(monkeypatch, tmp_path):
    """source: spec proposals/xlii-edge.md (E1 gate: a green one tags <version>+edge.<sign>)"""
    init = _fake_tree(tmp_path)
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(SV, "INIT", init)
    monkeypatch.setattr(SV, "run_suite", lambda: (0, 11481))
    monkeypatch.setattr("sys.argv", ["stamp_version.py", "--edge"])

    class _Day(datetime.date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 2)

    monkeypatch.setattr(SV._dt, "date", _Day)
    assert SV.main() == 0
    assert f'__version__ = "{EDGE}"' in init.read_text()
    assert f"ref: v{EDGE}" in (init.parent / "help" / "manifest.yaml").read_text()
    got = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert got == {"version": EDGE, "tag": f"v{EDGE}", "sign": "scorpio", "title": "edge · scorpio 2026",
                   "passed": "11481"}


def test_an_edge_install_keeps_one_local_label():
    """source: invariant PEP 440 allows one local segment: a changed edge install joins its alt mark to the edge label"""
    from xlii.alt_version import ALT, DEV, STOCK, Divergence, alt_version_str

    assert alt_version_str(Divergence(ALT, (), "9c3e2f"), EDGE) == f"{EDGE}.alt.9c3e2f"
    assert alt_version_str(Divergence(DEV), EDGE) == f"{EDGE}.dev"
    assert alt_version_str(Divergence(STOCK), EDGE) == EDGE
    assert alt_version_str(Divergence(ALT, (), "9c3e2f"), "0.26306.11481") == "0.26306.11481+alt.9c3e2f"


def test_about_names_the_edge_channel():
    """source: spec proposals/xlii-edge.md (the three tiers: lab, edge, release)"""
    from xlii.about import about_receipt

    r = about_receipt(version=EDGE)
    assert r["version"] == f"{EDGE} · edge" and r["tests"] == 11481 and r["born"] == "2 Nov 2026"
    assert r["signs"].startswith("year of the horse")


_EXPORT = ROOT / "scripts" / "export_public.py"
_lab_only = pytest.mark.skipif(not _EXPORT.is_file(), reason="lab-only: the export script is not in a public snapshot")


@_lab_only
def test_an_edge_export_carries_the_mint_job_and_a_release_export_does_not(tmp_path):
    """source: spec proposals/xlii-edge.md (E1: the edge repo's ci.yml runs the suite and refuses to tag on red)"""
    spec = importlib.util.spec_from_file_location("_export_public", _EXPORT)
    E = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(E)
    root = tmp_path / "lab"
    (root / "xlii").mkdir(parents=True)
    (root / "xlii" / "a.py").write_text("x = 1\n")
    (root / "scripts").mkdir()
    (root / "scripts" / "edge_workflow.yml").write_text("name: edge\n")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    (tmp_path / "allow").write_text("xlii/\n")
    (tmp_path / "markers").write_text("nothing-here\n")
    kw = dict(root=root, allowlist=tmp_path / "allow", markers=tmp_path / "markers")
    count, _ = E.export(tmp_path / "edge", repo="xlii-computer/xlii-edge", **kw)
    assert (tmp_path / "edge" / ".github" / "workflows" / "edge.yml").read_text() == "name: edge\n" and count == 2
    E.export(tmp_path / "rel", repo="xlii-computer/xlii", **kw)
    assert not (tmp_path / "rel" / ".github").exists()
    assert not (tmp_path / "edge" / "scripts").exists()           # the lab's copy never ships


@_lab_only
def test_the_mint_job_tags_only_after_the_mint_step_and_never_twice():
    """source: shape"""
    import yaml

    wf = yaml.safe_load((ROOT / "scripts" / "edge_workflow.yml").read_text())
    assert wf[True]["push"]["branches"] == ["staging"]                # PyYAML reads `on:` as True
    steps = wf["jobs"]["mint"]["steps"]
    names = [s.get("name", "") for s in steps]
    mint = names.index("Mint (the full suite; red refuses)")
    assert steps[mint]["run"] == "python scripts/stamp_version.py --edge"
    commit = names.index("One squashed commit on main, tagged")
    assert mint < commit < names.index("Release")
    assert "already minted" in steps[commit]["run"] and "git commit-tree" in steps[commit]["run"]
    assert wf["jobs"]["mint"]["permissions"] == {"contents": "write"} and wf["permissions"] == {}
