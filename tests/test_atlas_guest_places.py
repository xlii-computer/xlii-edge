"""Offline tests: atlas refuses guests "here" and the owner's named places (speak-easy #88).

source: xlii/atlas_hands.py, xlii/maps_remote.py, xlii/instrument_scripts/geo.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from xlii import atlas_hands as AH
from xlii import maps_places as MP
from xlii import maps_remote as MR
from xlii import maps_route as ROUTE
from xlii.child_env import GUEST_ENV

SAMPLE_HERE = (12.340, -56.780)
SAMPLE_HOME = (12.345, -56.785)
SAMPLE_NORTH = (12.400, -56.700)
SAMPLE_SOUTH = (12.420, -56.680)
SAMPLE_EAST = (12.410, -56.660)


def _sample_route(pts: list[tuple[float, float]] | None = None) -> dict:
    pts = pts or [SAMPLE_NORTH, (12.410, -56.690), SAMPLE_SOUTH]
    return {
        "m": 3200.0,
        "s": 360.0,
        "via": "Sample Ave",
        "line": ROUTE.encode_line(pts),
        "steps": [
            {"m": 1600, "s": 180, "say": "Head south on Sample Rd"},
            {"m": 1600, "s": 180, "say": "Turn left onto Sample Ave"},
        ],
    }


def _public_index(query: str, _near: tuple[float, float], _limit: int) -> list[dict]:
    q = query.strip().casefold()
    catalog = {
        "sample north": [{"name": "Sample North", "lat": SAMPLE_NORTH[0], "lon": SAMPLE_NORTH[1]}],
        "sample south": [{"name": "Sample South", "lat": SAMPLE_SOUTH[0], "lon": SAMPLE_SOUTH[1]}],
        "sample east": [{"name": "Sample East", "lat": SAMPLE_EAST[0], "lon": SAMPLE_EAST[1]}],
        "sample diner": [{"name": "Sample Diner", "lat": 12.405, "lon": -56.695}],
        "sample twin": [
            {"name": "Sample Twin A", "lat": SAMPLE_NORTH[0], "lon": SAMPLE_NORTH[1]},
            {"name": "Sample Twin B", "lat": SAMPLE_SOUTH[0], "lon": SAMPLE_SOUTH[1]},
        ],
    }
    return list(catalog.get(q, []))


@pytest.fixture
def atlas_env(tmp_path: Path, monkeypatch):
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.delenv(GUEST_ENV, raising=False)
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "places.json")
    AH.forget()
    MR.set_place("Sample Home", SAMPLE_HOME)
    AH.set_here(SAMPLE_HERE, shared=True)
    monkeypatch.setattr(ROUTE, "find_places", _public_index)
    monkeypatch.setattr(ROUTE, "route_plan", lambda a, b, _p: _sample_route([a, b]))
    monkeypatch.setattr(ROUTE, "drive_table", lambda _a, bs, _p: [(300, 2500) for _ in bs])
    monkeypatch.setattr(
        ROUTE,
        "best_order",
        lambda pts, _p: {
            "order": list(range(len(pts))),
            "legs": [(300, 2500) for _ in range(len(pts) - 1)],
            "s": 300 * (len(pts) - 1),
            "m": 2500 * (len(pts) - 1),
        },
    )
    monkeypatch.setattr(
        MP,
        "find_kind",
        lambda _k, _ref, _rad, _lim: [
            {"name": "Sample Fuel", "lat": SAMPLE_NORTH[0] + 0.001, "lon": SAMPLE_NORTH[1], "m": 150.0}
        ],
    )
    return tmp_path


@pytest.mark.parametrize("word", sorted(AH.HERE_WORDS))
def test_guest_is_refused_here_across_all_verbs(atlas_env, monkeypatch, word):
    """source: spec speak-easy #88 (guest asks using 'here' or default frm='here' are refused
    in every atlas verb without calling the routing engine with the owner's point)."""
    monkeypatch.setenv(GUEST_ENV, "1")
    engine_calls: list[str] = []
    monkeypatch.setattr(ROUTE, "route_plan", lambda *_a: engine_calls.append("route") or _sample_route())
    monkeypatch.setattr(ROUTE, "drive_table", lambda *_a: engine_calls.append("table") or [])
    monkeypatch.setattr(ROUTE, "best_order", lambda *_a: engine_calls.append("order") or {})
    monkeypatch.setattr(MP, "find_kind", lambda *_a: engine_calls.append("kind") or [])

    replies = [
        AH.route(word, "Sample North"),
        AH.route("Sample North", word),
        AH.route("", "Sample North"),
        AH.find(near=word, kind="fuel"),
        AH.find(kind="fuel"),
        AH.nearest(word, "Sample North; Sample South"),
        AH.nearest("Sample North", f"{word}; Sample South"),
        AH.order(word, "Sample North; Sample South"),
        AH.order("Sample North", "Sample South", end=word),
        AH.within(word, 15, "fuel"),
        AH.along(word, "Sample North", "fuel"),
        AH.along("Sample North", word, "fuel"),
    ]
    assert not engine_calls
    for reply in replies:
        assert "not available to guests" in reply.casefold()
        assert AH.no_numbers(reply)


def test_guest_is_refused_owner_named_place_without_revealing_existence(atlas_env, monkeypatch):
    """source: spec speak-easy #88 (a guest asking for an owner's named place gets the exact
    same refusal as for a non-existent place, across every verb)."""
    monkeypatch.setenv(GUEST_ENV, "1")
    engine_calls: list[str] = []
    monkeypatch.setattr(ROUTE, "route_plan", lambda *_a: engine_calls.append("route") or _sample_route())
    monkeypatch.setattr(ROUTE, "drive_table", lambda *_a: engine_calls.append("table") or [])
    monkeypatch.setattr(ROUTE, "best_order", lambda *_a: engine_calls.append("order") or {})
    monkeypatch.setattr(MP, "find_kind", lambda *_a: engine_calls.append("kind") or [])

    pairs = [
        (AH.route("Sample Home", "Sample North"), AH.route("Sample Nowhere", "Sample North")),
        (AH.route("Sample North", "Sample Home"), AH.route("Sample North", "Sample Nowhere")),
        (AH.find(near="Sample Home", kind="fuel"), AH.find(near="Sample Nowhere", kind="fuel")),
        (AH.nearest("Sample Home", "Sample North"), AH.nearest("Sample Nowhere", "Sample North")),
        (AH.order("Sample Home", "Sample North; Sample South"), AH.order("Sample Nowhere", "Sample North; Sample South")),
        (AH.within("Sample Home", 15, "fuel"), AH.within("Sample Nowhere", 15, "fuel")),
        (AH.along("Sample Home", "Sample North", "fuel"), AH.along("Sample Nowhere", "Sample North", "fuel")),
    ]
    assert not engine_calls
    for saved_reply, missing_reply in pairs:
        assert saved_reply.replace("Sample Home", "X") == missing_reply.replace("Sample Nowhere", "X")
        assert AH.no_numbers(saved_reply)


def test_guest_place_lookup_never_biases_or_measures_from_owner_here(atlas_env, monkeypatch):
    """source: spec speak-easy #88 (guest name lookup and disambiguation never pass or measure
    against the owner's 'here')."""
    monkeypatch.setenv(GUEST_ENV, "1")
    seen_nears: list[tuple[float, float]] = []

    def _spy_find(query: str, near: tuple[float, float], limit: int) -> list[dict]:
        seen_nears.append(near)
        return _public_index(query, near, limit)

    monkeypatch.setattr(ROUTE, "find_places", _spy_find)

    # find(words=...) with default near="here" still works for a guest and does not use SAMPLE_HERE
    out = AH.find(words="Sample Diner")
    assert "Sample Diner" in out
    assert "from here" not in out
    assert "away" not in out
    assert AH.no_numbers(out)

    # Disambiguation does not pass SAMPLE_HERE or show distances from it
    with pytest.raises(AH.Lost) as exc:
        AH.place("Sample Twin")
    msg = str(exc.value)
    assert "Sample Twin A" in msg and "Sample Twin B" in msg
    assert "away" not in msg
    assert all(pt == (0.0, 0.0) for pt in seen_nears)


def test_guest_unavailable_index_does_not_leak_named_place(atlas_env, monkeypatch):
    """source: spec speak-easy #88 (when no place index is installed, a guest asking for an
    owner's named place gets the same refusal as a nonexistent place)."""
    monkeypatch.setenv(GUEST_ENV, "1")

    def _no_index(*_a, **_kw):
        raise ROUTE.Unavailable("no index")

    monkeypatch.setattr(ROUTE, "find_places", _no_index)
    r_saved = AH.route("Sample Home", "Sample North")
    r_missing = AH.route("Sample Nowhere", "Sample North")
    assert r_saved == r_missing
    assert "owner's own names" not in r_saved


def test_guest_typed_places_and_owner_asks_keep_working(atlas_env, monkeypatch):
    """source: spec speak-easy #88 (guest directions between typed public places work;
    owner asks using 'here' and named places stay unchanged)."""
    # Guest between typed places
    monkeypatch.setenv(GUEST_ENV, "1")
    assert "Sample North to Sample South" in AH.route("Sample North", "Sample South")
    assert "Sample Fuel" in AH.find(near="Sample North", kind="fuel")
    assert "From Sample North" in AH.nearest("Sample North", "Sample South; Sample East")
    assert "Best order from Sample North" in AH.order("Sample North", "Sample South; Sample East")
    assert "fuel within 15 minutes of Sample North" in AH.within("Sample North", 15, "fuel")
    assert "fuel on the way from Sample North to Sample South" in AH.along("Sample North", "Sample South", "fuel")
    assert MR.digest("atlas") == []

    # Owner unchanged
    monkeypatch.delenv(GUEST_ENV, raising=False)
    assert "here to Sample Home" in AH.route("here", "Sample Home")
    assert "Sample Fuel" in AH.find(near="here", kind="fuel")
    assert "Sample Fuel" in AH.find(near="Sample Home", kind="fuel")
    assert any('"here"' in line for line in MR.digest("atlas"))


def test_geo_card_subprocess_enforces_guest_turn(tmp_path: Path):
    """source: spec speak-easy #88 (real python -m xlii.instrument_scripts.geo subprocess
    refuses 'here' and owner's named places when XLII_GUEST_TURN=1)."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    maps_dir = cfg_dir / "maps"
    maps_dir.mkdir(mode=0o700)
    (maps_dir / "places.json").write_text(
        '{"sample home": {"name": "Sample Home", "lat": 12.345, "lon": -56.785}}',
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["XLII_CONFIG_DIR"] = str(cfg_dir)
    env["XDG_RUNTIME_DIR"] = str(tmp_path)
    env[GUEST_ENV] = "1"

    p_here = subprocess.run(
        [sys.executable, "-m", "xlii.instrument_scripts.geo", "route", "--seat", "atlas",
         "--frm", "here", "--to", "Sample North"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert p_here.returncode == 0
    assert "not available to guests" in p_here.stdout.casefold()
    assert AH.no_numbers(p_here.stdout)

    p_saved = subprocess.run(
        [sys.executable, "-m", "xlii.instrument_scripts.geo", "route", "--seat", "atlas",
         "--frm", "Sample Home", "--to", "Sample North"],
        capture_output=True, text=True, env=env, check=False,
    )
    p_missing = subprocess.run(
        [sys.executable, "-m", "xlii.instrument_scripts.geo", "route", "--seat", "atlas",
         "--frm", "Sample Nowhere", "--to", "Sample North"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert p_saved.returncode == 0 and p_missing.returncode == 0
    assert p_saved.stdout.replace("Sample Home", "X") == p_missing.stdout.replace("Sample Nowhere", "X")
    assert AH.no_numbers(p_saved.stdout)
