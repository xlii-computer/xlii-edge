"""The public snapshot export and its private-marker guard (proposals/xlii-edge.md E0)."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "export_public.py"

pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="lab-only: the export script is not in a public snapshot")


def _mod():
    spec = importlib.util.spec_from_file_location("_export_public", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _lab(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "lab"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    return root


def _lists(tmp_path: Path, allow: str, markers: str) -> tuple[Path, Path]:
    a, m = tmp_path / "allow.txt", tmp_path / "markers.txt"
    a.write_text(allow, encoding="utf-8")
    m.write_text(markers, encoding="utf-8")
    return a, m


def test_a_planted_marker_in_a_copied_file_fails_the_export_naming_it(tmp_path, capsys):
    """source: spec proposals/xlii-edge.md (E0 gate: a planted marker in a copied file fails the export naming it)"""
    E = _mod()
    root = _lab(tmp_path, {"xlii/a.py": "x = 1\nHOST = 'deskbox.PLANTED-HOST-7Q.ts.net'\n", "xlii/b.py": "y = 2\n"})
    allow, markers = _lists(tmp_path, "xlii/\n", "# a box\nplanted-host-7q\n")
    code = E.main(["--to", str(tmp_path / "out"), "--root", str(root), "--allowlist", str(allow),
                   "--markers", str(markers)])
    err = capsys.readouterr().err
    assert code == 1 and "xlii/a.py:2: private marker 'planted-host-7q'" in err and "do not publish" in err
    assert "xlii/b.py" not in err


def test_only_the_allowlist_crosses_and_only_from_head(tmp_path):
    """source: spec proposals/xlii-edge.md (design 1: an allowlist, not a strip — a new private folder never ships by accident)"""
    E = _mod()
    root = _lab(tmp_path, {"xlii/a.py": "x = 1\n", "proposals/plan.md": "secret plan\n",
                           "newprivate/notes.md": "mine\n", "README.md": "# xlii\n",
                           "xlii/help/manifest.yaml": "version: 1\nrepo: xlii-computer/xlii-lab\ntopics: []\n",
                           "docs/help/manifest.yaml": "version: 1\nrepo: xlii-computer/xlii-lab\ntopics: []\n"})
    (root / "xlii" / "draft.py").write_text("not committed\n", encoding="utf-8")
    allow, markers = _lists(tmp_path, "xlii/\nREADME.md\ndocs/help/\n", "nothing-here\n")
    out = tmp_path / "out"
    count, hits = E.export(out, root=root, allowlist=allow, markers=markers, repo="xlii-computer/xlii-edge")
    got = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert got == ["README.md", "docs/help/manifest.yaml", "xlii/a.py", "xlii/help/manifest.yaml"]
    assert count == 4 and hits == []
    for rel in ("docs/help/manifest.yaml", "xlii/help/manifest.yaml"):    # source + bundle stay equal
        assert "repo: xlii-computer/xlii-edge\n" in (out / rel).read_text()


def test_an_allowlisted_path_that_is_gone_stops_the_export(tmp_path):
    """source: invariant a renamed file never drops out of the snapshot silently"""
    E = _mod()
    root = _lab(tmp_path, {"xlii/a.py": "x = 1\n"})
    allow, markers = _lists(tmp_path, "xlii/\nLICENSE\n", "x\n")
    with pytest.raises(SystemExit, match="LICENSE"):
        E.export(tmp_path / "out", root=root, allowlist=allow, markers=markers)
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "keep.txt").write_text("x")
    with pytest.raises(SystemExit, match="not empty"):
        E.export(tmp_path / "full", root=root, allowlist=_lists(tmp_path, "xlii/\n", "x\n")[0], markers=markers)


def test_the_lab_allowlist_keeps_its_private_folders_home():
    """source: spec proposals/xlii-edge.md (design 1: proposals/, deploy/, lab/, site/, THREE-PROJECTS.md, CLAUDE.md and the lab's workflows stay home) disputed: compose kit ships, test.yml too"""
    E = _mod()
    allow = E.read_list(E.ALLOWLIST)
    for private in ("proposals/", "deploy/caddy/", "deploy/config/", "deploy/systemd/", "lab/", "site/",
                    "docs/deploy/", ".github/workflows/weekly-main.yml", ".github/workflows/publish-pypi.yml",
                    ".github/workflows/edge-export.yml", "CLAUDE.md", "THREE-PROJECTS.md",
                    "scripts/public_markers.txt", "scripts/export_public.py", "scripts/push_edge.py"):
        assert not any(private == a or private.startswith(a) or a.startswith(private) for a in allow), private
    assert "xlii/" in allow and "tests/" in allow


def test_the_lab_allowlisted_files_hold_no_private_markers():
    """source: live 2026-12-13 (speak-easy #37, #45, #46: dev's public export tripped its own private-word guard, and the public tree must hold none of the owner's personal markers)"""
    E = _mod()
    allow = E.read_list(E.ALLOWLIST)
    compiled = E.compile_markers(E.read_list(E.MARKERS))
    tracked = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        capture_output=True, check=True,
    ).stdout.decode().split("\0")
    selected = sorted({
        f for f in tracked if f
        and (any(f.startswith(a) if a.endswith("/") else f == a for a in allow)
             or f == E.EDGE_WORKFLOW[0])     # not on the allowlist, but an edge snapshot carries it (review, #45)
    })
    assert E.EDGE_WORKFLOW[0] not in tracked or E.EDGE_WORKFLOW[0] in selected
    hits: list[str] = []
    for rel in selected:
        p = ROOT / rel
        if not p.is_file() or p.is_symlink():
            continue
        data = p.read_bytes()
        if b"\0" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        for f_rel, n, raw in E.scan_text(rel, text, compiled):
            hits.append(f"{f_rel}:{n}: {raw!r}")
        for f_rel, n, raw in E.scan_handles(rel, text):
            hits.append(f"{f_rel}:{n}: {raw!r}")
    assert hits == [], "private markers or non-sample handles in allowlisted files:\n" + "\n".join(hits)


def test_word_markers_catch_personal_names_without_false_positives_and_strip_guard_works(tmp_path):
    """source: owner 2026-12-15 "yes to all" (speak-easy #46: every marker in public_markers.txt fails an export if planted, word: boundaries avoid substring false positives, and public_markers.txt stays out of the snapshot)"""
    E = _mod()
    markers = E.read_list(E.MARKERS)
    compiled = E.compile_markers(markers)

    # word: boundary matching catches standalone and delimited forms, never embedded substrings
    word_compiled = E.compile_markers(["word:boxname"])
    assert E.scan_text("xlii/ok.py", "class MyBoxnameRecord:\n    cls = 'subboxname'\n", word_compiled) == []
    assert E.scan_text("xlii/bad.py", "node = 'boxname'\n", word_compiled) == [("xlii/bad.py", 1, "word:boxname")]
    assert E.scan_text("xlii/bad.py", "id = 'OID-BOXNAME'\n", word_compiled) == [("xlii/bad.py", 1, "word:boxname")]
    assert E.scan_text("xlii/bad.py", "key = 'id_ed25519_xlii_boxname'\n", word_compiled) == [("xlii/bad.py", 1, "word:boxname")]

    # Planting EVERY marker from public_markers.txt into a text file triggers the guard
    assert len(markers) >= 30
    for raw in markers:
        sample = raw[5:].strip() if raw.lower().startswith("word:") else raw
        hits = E.scan_text("xlii/planted.py", f"v = {sample!r}\n", compiled)
        assert hits, f"marker guard missed {raw!r}"

    # A snapshot built from a mini lab containing public_markers.txt never ships public_markers.txt
    root = _lab(tmp_path, {
        "xlii/a.py": "x = 1\n",
        "scripts/public_markers.txt": "planted-marker-1\n",
    })
    allow, mfile = _lists(tmp_path, "xlii/\n", "\n".join(markers) + "\n")
    out = tmp_path / "snap"
    count, hits = E.export(out, root=root, allowlist=allow, markers=mfile)
    assert count == 1 and hits == []
    assert not (out / "scripts" / "public_markers.txt").exists()


def test_a_word_marker_is_caught_beside_a_digit():
    """source: live 2026-12-15 (speak-easy #46: the tree held a node's name as `2<name>` in tests/test_jid_house.py, a form the word: guard let through)"""
    E = _mod()
    compiled = E.compile_markers(["word:boxname"])
    assert E.scan_text("tests/t.py", "face_localpart('2boxname')\n", compiled) == [("tests/t.py", 1, "word:boxname")]
    assert E.scan_text("tests/t.py", "node = 'boxname2'\n", compiled) == [("tests/t.py", 1, "word:boxname")]
    assert E.scan_text("xlii/ok.py", "class MyBoxnameRecord:\n    cls = 'subboxname'\n", compiled) == []


def test_sample_handle_guard_rejects_person_handles_and_allows_samples(tmp_path):
    """source: owner 2026-12-15 "@sample_bluesky, etc.. it should always be that generic when this gets published" (speak-easy #46: published Bluesky and X handles must be plain samples)"""
    E = _mod()
    good = "\n".join([
        "h1 = 'sample.bsky.social'",
        "h2 = 'sample-bluesky-2.bsky.social'",
        "doc = 'name.bsky.social'",
        "u1 = 'https://bsky.app/profile/sample-bluesky.bsky.social/post/1'",
        "u2 = 'https://bsky.app/profile/did:plc:abc/post/1'",
        "x1 = 'https://x.com/sample_X_acct/status/1'",
        "x2 = 'https://x.com/xlii_computer/status/1'",
        "x3 = 'https://x.com/i/oauth2/authorize'",
        "x4 = 'https://x.com/settings/apps'",
        # other hosts that end the same are not profiles
        "a1 = 'https://api.x.com/2/users/me'",
        "a2 = 'https://api.twitter.com/2/tweets'",
        "a3 = 'https://developer.x.com/en/portal'",
        "a4 = 'https://netflix.com/title/1 and https://example-x.com/someone'",
        "a5 = 'see x.com/sample_X_acct_2 or www.x.com/xlii_computer'",
    ])
    assert E.scan_handles("tests/ok.py", good) == []

    bad_bsky = "alice" + ".bsky.social"
    bad_x = "https://x." + "com/realperson/status/1"
    bad_prof = "https://bsky.app/" + "profile/bob.example/post/1"
    bad = "\n".join([f"h = {bad_bsky!r}", f"u = {bad_x!r}", f"p = {bad_prof!r}"])
    hit_x = "handle:x." + "com/realperson"         # written in two halves: this file is published too
    assert E.scan_handles("tests/bad.py", bad) == [
        ("tests/bad.py", 1, f"handle:{bad_bsky}"),
        ("tests/bad.py", 2, hit_x),
        ("tests/bad.py", 3, "handle:bob.example"),
    ]

    # review2 2026-12-15: a handle written the way people write one, with no
    # https:// or with www. or mobile. in front, went past the guard
    written = ["follow x." + "com/realperson for news", "(twitter." + "com/realperson)", "https://www.x." + "com/realperson",
               "https://mobile.twitter." + "com/realperson/status/1", "bsky." + "app/profile/bob.example"]
    assert [E.scan_handles("docs/bad.md", line) for line in written] == [
        [("docs/bad.md", 1, hit_x)]] * 4 + [[("docs/bad.md", 1, "handle:bob.example")]]

    # Sample handles must never collide with scripts/public_markers.txt
    compiled = E.compile_markers(E.read_list(E.MARKERS))
    samples = "sample_X_acct sample_X_acct_2 sample-bluesky.bsky.social sample-org sample_user SampleUser"
    assert E.scan_text("tests/ok.py", samples, compiled) == []


def test_share_mount_marker_fails_export_on_mount_paths_and_subdirs(tmp_path):
    """source: live 2026-12-16 (speak-easy #46: a share's mount name under /mnt or in a fixture path must fail the public export)"""
    E = _mod()
    # 1. Synthetic share-mount marker catches both /mnt/<name>/... and fixture path components,
    #    while plain /mnt/sample_share/Audio passes cleanly.
    root = _lab(tmp_path, {
        "xlii/ok.py": "SHARE = '/mnt/sample_share/Audio'\n",
        "docs/bad.md": "use /mnt/planted-share-7x/Audio for audio\n",
        "tests/bad_fixture.py": "audio = tmp_path / 'PLANTED-SHARE-7X' / 'Audio'\n",
    })
    allow, markers = _lists(tmp_path, "xlii/\ndocs/\ntests/\n", "# local network share mount names\nplanted-share-7x\n")
    _count, hits = E.export(tmp_path / "out", root=root, allowlist=allow, markers=markers)
    hit_files = [(rel, line) for rel, line, _raw in hits]
    assert ("docs/bad.md", 1) in hit_files
    assert ("tests/bad_fixture.py", 1) in hit_files
    assert all(rel != "xlii/ok.py" for rel, _line, _raw in hits)

    # 2. The lab's held-back list carries the share-mount section and every entry in it
    #    trips the guard when planted under /mnt/<name>/Audio, while /mnt/sample_share/Audio passes.
    raw_lines = E.MARKERS.read_text(encoding="utf-8").splitlines()
    in_section = False
    share_entries: list[str] = []
    for ln in raw_lines:
        stripped = ln.strip()
        if stripped.startswith("#"):
            in_section = "network share mount" in stripped.lower()
            continue
        if in_section and stripped:
            share_entries.append(stripped)
    assert share_entries, "scripts/public_markers.txt must hold the local network share mount section"

    compiled = E.compile_markers(E.read_list(E.MARKERS))
    assert E.scan_text("xlii/ok.py", "p = '/mnt/sample_share/Audio'\n", compiled) == []
    for entry in share_entries:
        sample = entry[5:].strip() if entry.lower().startswith("word:") else entry
        assert E.scan_text("xlii/bad.py", f"p = '/mnt/{sample}/Audio'\n", compiled)
        assert E.scan_text("tests/bad.py", f"p = tmp_path / {sample!r} / 'Audio'\n", compiled)
