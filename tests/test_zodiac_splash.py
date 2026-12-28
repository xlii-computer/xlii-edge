"""The edge build's zodiac splash (owner 2026-11-08: "one image, two text
references of the two zodiacs" — the XLII mark, the sign and the animal in
words, drawn on Cloudflare; the four stock face pictures dropped)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("zodiac_splash", ROOT / "scripts" / "zodiac_splash.py")
Z = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(Z)


def _drawer(log, ok=True):
    def draw(prompt, dest):
        log.append((prompt, dest.name))
        if ok:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"RIFF....WEBP")
            return True, "drawn"
        return False, "Cloudflare refused: daily allowance spent"
    return draw


def test_the_build_draws_its_sign_and_animal_once_and_ships_only_that(tmp_path):
    """source: owner 2026-11-08 "one image, two text references of the two zodiacs" — and my call: one picture per sign and animal, drawn once"""
    log = []
    (tmp_path / "zodiac-libra-horse.webp").write_bytes(b"old")
    code, line, pic = Z.run("0.26313.11719+edge.scorpio", out_dir=tmp_path, drawer=_drawer(log))
    assert code == 0 and pic.name == "zodiac-scorpio-horse.webp" and "drew" in line
    prompt = log[0][0]
    assert "Scorpio" in prompt and "year of the Horse" in prompt and "XLII" in prompt and "{" not in prompt
    assert sorted(p.name for p in tmp_path.iterdir()) == ["zodiac-scorpio-horse.webp"]   # the older sign is gone
    code, line, pic = Z.run("0.26320.11800+edge.scorpio", out_dir=tmp_path, drawer=_drawer(log))
    assert code == 0 and "already drawn" in line and len(log) == 1                       # not drawn twice


def test_a_failed_draw_keeps_the_release_going_and_the_old_picture(tmp_path, monkeypatch, capsys):
    """source: invariant art never blocks a release — no token or a vendor refusal leaves the previous splash and exits 0 (1 only with --strict)"""
    (tmp_path / "zodiac-libra-horse.webp").write_bytes(b"old")
    code, line, pic = Z.run("0.26313.11719+edge.scorpio", out_dir=tmp_path, drawer=_drawer([], ok=False))
    assert code == 1 and pic is None and "daily allowance" in line
    assert [p.name for p in tmp_path.iterdir()] == ["zodiac-libra-horse.webp"]
    assert Z.run("not-a-stamp", out_dir=tmp_path, drawer=_drawer([]))[0] == 0               # no stamp: skipped
    monkeypatch.setattr(Z, "run", lambda version, dry_run=False: (1, "zodiac splash: not drawn — x", None))
    assert Z.main(["--version", "0.26313.1"]) == 0 and Z.main(["--version", "0.26313.1", "--strict"]) == 1


def test_the_drawn_picture_is_named_for_the_release_step(tmp_path, monkeypatch):
    """source: shape"""
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    pic = Z.ROOT / "xlii" / "face_assets" / "img" / "splash" / "zodiac-scorpio-horse.webp"
    monkeypatch.setattr(Z, "run", lambda version, dry_run=False: (0, "drew", pic))
    assert Z.main(["--version", "0.26313.11719+edge.scorpio"]) == 0
    assert out.read_text() == "splash=xlii/face_assets/img/splash/zodiac-scorpio-horse.webp\n"


def test_the_reference_and_the_prompt_ship_and_the_workflow_runs_it_fail_soft():
    """source: owner 2026-11-08 "i want this action driven on github for when +edge releases are pushed" """
    import yaml

    assert Z.REFERENCE.is_file() and max(__import__("PIL.Image", fromlist=["Image"]).open(Z.REFERENCE).size) <= 512
    assert (ROOT / "scripts" / "zodiac_splash.py").is_file()
    assert (ROOT / "scripts" / "zodiac_splash_prompt.txt").is_file()
    allow_path = ROOT / "scripts" / "public_allowlist.txt"
    if allow_path.is_file():
        allow = allow_path.read_text().split()
        assert "scripts/zodiac_splash.py" in allow and "scripts/zodiac_splash_prompt.txt" in allow
    wf_path = ROOT / "scripts" / "edge_workflow.yml"
    if not wf_path.is_file():
        wf_path = ROOT / ".github" / "workflows" / "edge.yml"
    if not wf_path.is_file():
        pytest.skip("no edge workflow in this tree: there is no step to read, so the fail-soft half is not proved here")
    steps = yaml.safe_load(wf_path.read_text())["jobs"]["mint"]["steps"]
    names = [s.get("name") for s in steps]
    splash = steps[names.index("Zodiac splash")]
    assert names.index("Zodiac splash") == names.index("Mint (the full suite; red refuses)") + 1
    assert splash["continue-on-error"] is True and "scripts/zodiac_splash.py" in splash["run"]
    assert "xlii/face_assets/img/splash/" in steps[names.index("One squashed commit on main, tagged")]["run"]
    assert "SPLASH" in steps[names.index("Release")]["env"]


@pytest.mark.parametrize("stock", ["curtain.webp", "duality.webp", "joker.webp", "key.webp"])
def test_the_four_stock_face_pictures_are_gone(stock):
    """source: owner 2026-11-08 "yes, drop the four face images, keep the ascii" """
    assert not (ROOT / "xlii" / "face_assets" / "img" / "splash" / stock).exists()
    assert (ROOT / "xlii" / "tui" / "splash.nfo").is_file()
