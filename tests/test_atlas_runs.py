"""Tests for atlas kept runs — the box half of Send to atlas (speak-easy #57)."""

from __future__ import annotations

import json
import stat
from pathlib import Path

from xlii import atlas_hands, atlas_runs as AR, desk_digest, maps_places, maps_route, widget_wire as WW

# Synthetic coordinates — never a real place of the owner's (#46, #57).
_SAMPLE_POINTS = [
    (12.345600, 23.456700),
    (12.347100, 23.458200),
    (12.348900, 23.459400),
    (12.346800, 23.460100),
    (12.345650, 23.456750),
]
_SAMPLE_PATH = maps_route.encode_line(_SAMPLE_POINTS, precision=6)
_SAMPLE_TS = AR.encode_deltas([0, 240, 250, 260, 240])


def _clean_env(monkeypatch, tmp_path: Path) -> Path:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.delenv("XLII_AGENT", raising=False)
    monkeypatch.delenv("XLII_SEAT", raising=False)
    monkeypatch.delenv("XLII_JOB_ID", raising=False)
    return cfg_dir


def _sample_run(
    rid: str = "sample_run_1",
    *,
    name: str = "Sample Loop",
    kind: str = "run",
    on: int = 1_797_152_400,
    ms: int = 990,
    m: int = 2970,
    path: str = _SAMPLE_PATH,
    ts: str = _SAMPLE_TS,
) -> dict:
    return {
        "id": rid,
        "name": name,
        "kind": kind,
        "on": on,
        "off": on + ms,
        "m": m,
        "mm": m,
        "ms": ms,
        "sp": 3.6,
        "n": 297,
        "path": path,
        "ts": ts,
    }


def _build_sample_index(tmp_path: Path) -> Path:
    """Offline synthetic places.sqlite with a doorway street, a park, and a town."""
    features = [
        # A street right on the start/end point — MUST NEVER be named (#57 review2 change 3)
        {
            "type": "Feature",
            "properties": {"highway": "residential", "name": "Sample Doorway St"},
            "geometry": {"type": "Point", "coordinates": [23.456700, 12.345600]},
        },
        # A park along the route — SHOULD be named
        {
            "type": "Feature",
            "properties": {"leisure": "park", "name": "Sample Creek Park"},
            "geometry": {"type": "Point", "coordinates": [23.458200, 12.347100]},
        },
        # A town nearby — SHOULD be recorded as town
        {
            "type": "Feature",
            "properties": {"place": "town", "name": "Sampleton"},
            "geometry": {"type": "Point", "coordinates": [23.462000, 12.350000]},
        },
    ]
    idx = tmp_path / "places.sqlite"
    maps_places.build_index((json.dumps(f) for f in features), path=idx, source="synthetic")
    return idx


def test_widget_wire_discovery_and_hello(monkeypatch, tmp_path):
    """source: spec speak-easy #57 (widget_wire lists runs for atlas; hello answers can: ['keep'])"""
    _clean_env(monkeypatch, tmp_path)
    assert WW.widgets_of("atlas") == ["maps", "runs"]
    assert "urn:xlii:widget:runs" in WW.features_of("atlas")
    assert "runs" not in WW.widgets_of("scribe")

    ask = {"runs": 1, "cmd": "hello"}
    got = WW.ask_of(json.dumps(ask))
    assert got == ("runs", ask)

    doc, audit = AR.run("atlas", ask)
    assert doc == {"runs": 1, "ack": "hello", "seat": "atlas", "can": ["keep"]}
    assert audit == "hello"

    # Wrong seat, wrong version, unknown cmd all refused
    bad_seat, _ = AR.run("scribe", ask)
    assert bad_seat["no"] == "closed"
    bad_ver, _ = AR.run("atlas", {"runs": 2, "cmd": "hello"})
    assert bad_ver["no"] == "version"
    bad_cmd, _ = AR.run("atlas", {"runs": 1, "cmd": "delete", "id": "k1"})
    assert bad_cmd["no"] == "bad-cmd"


def test_all_five_kinds_accepted_including_other_and_char_cap(monkeypatch, tmp_path):
    """source: spec speak-easy #57 (review2 2026-12-16: kind 'other' accepted; 16,384 cap counts characters)"""
    _clean_env(monkeypatch, tmp_path)
    no_idx = tmp_path / "missing.sqlite"

    for i, kind in enumerate(("walk", "run", "ride", "hike", "other"), start=1):
        doc, audit = AR.run(
            "atlas",
            {"runs": 1, "cmd": "keep", "id": f"k{i}", "run": _sample_run(f"r_{kind}", name=f"Sample {kind}", kind=kind)},
            index_path=no_idx,
        )
        assert doc.get("ack") == "keep" and "line" in doc and audit == "keep ok"

    bad_kind, _ = AR.run(
        "atlas",
        {"runs": 1, "cmd": "keep", "id": "kbad", "run": _sample_run("r_bad", kind="swim")},
        index_path=no_idx,
    )
    assert bad_kind["no"] == "bad-run"

    # Character cap (16,384 chars, not bytes): an ask with multi-byte Unicode whose UTF-8
    # byte length exceeds 16,384 bytes while char length <= 16,384 is accepted;
    # an ask whose char length > 16,384 is refused.
    # Build a valid 1000-fix path with ~80 multi-byte stars in name (or long path) so
    # UTF-8 bytes > 16,384 while char count <= 16,384:
    # Check both a normal Unicode ask AND a boundary ask right at <= 16,384 chars / > 16,384 bytes.
    long_pts = [(12.3456 + 0.0001 * i, 23.4567 + 0.0001 * i) for i in range(400)]
    big_path = maps_route.encode_line(long_pts, precision=6)
    big_ts = AR.encode_deltas([0] + [10] * 399)
    unicode_ask = {
        "runs": 1, "cmd": "keep", "id": "ku1",
        "run": _sample_run("r_uni", name="Sample " + ("★" * 50), path=big_path, ts=big_ts),
    }
    assert len(WW.body_of(unicode_ask)) <= AR.ASK_MAX_CHARS
    ok_uni, _ = AR.run("atlas", unicode_ask, index_path=no_idx)
    assert ok_uni.get("ack") == "keep"

    # Boundary: chars <= 16,384 while UTF-8 bytes > 16,384 -> accepted by char cap (not rejected as bytes)
    pad_stars = "★" * 50
    pad_len = AR.ASK_MAX_CHARS - len(WW.body_of({"runs": 1, "cmd": "hello", "pad": pad_stars}))
    boundary_ask = {"runs": 1, "cmd": "hello", "pad": pad_stars + ("a" * max(0, pad_len - 10))}
    raw_boundary = WW.body_of(boundary_ask)
    assert len(raw_boundary) <= AR.ASK_MAX_CHARS and len(raw_boundary.encode("utf-8")) > AR.ASK_MAX_CHARS
    ok_boundary, _ = AR.run("atlas", boundary_ask, index_path=no_idx)
    assert ok_boundary.get("ack") == "hello"

    # Exceeding 16,384 chars is refused cleanly
    over_ask = {
        "runs": 1, "cmd": "keep", "id": "kover",
        "run": _sample_run("r_over", path="?" * (AR.ASK_MAX_CHARS + 100), ts=""),
    }
    assert len(WW.body_of(over_ask)) > AR.ASK_MAX_CHARS
    refused, audit = AR.run("atlas", over_ask, index_path=no_idx)
    assert refused["no"] == "too-long" and audit == "refused too-long"


def test_place_naming_uses_parks_and_town_never_streets_and_leaks_no_coords(monkeypatch, tmp_path):
    """source: spec speak-easy #57 (review2 2026-12-16: no street among names; no coordinate or path in answer, digest, list, or audit)"""
    _clean_env(monkeypatch, tmp_path)
    idx = _build_sample_index(tmp_path)

    doc, audit = AR.run(
        "atlas",
        {"runs": 1, "cmd": "keep", "id": "k1", "run": _sample_run("r1", name="Sample Loop", kind="run", ms=990)},
        index_path=idx,
    )
    assert doc["ack"] == "keep"
    line = doc["line"]
    assert "Sample Loop" in line
    assert "Sample Creek Park" in line
    assert "Sample Doorway St" not in line
    assert "1.85 mi" in line and "16:30" in line

    # Owner-only permissions on store & parent dir
    rpath = AR.runs_path()
    assert stat.S_IMODE(rpath.stat().st_mode) == 0o600
    assert stat.S_IMODE(rpath.parent.stat().st_mode) == 0o700

    # Stored places keep park and town names only, never the street
    raw = json.loads(rpath.read_text(encoding="utf-8"))
    assert raw[0]["places"] == {"parks": ["Sample Creek Park"], "town": "Sampleton"}

    # Projected list, formatted CLI output, digest, answer line, and audit hold ZERO
    # coordinates, ZERO path/ts strings, and ZERO street names.
    projected = AR.list_runs()
    assert len(projected) == 1
    assert "path" not in projected[0] and "ts" not in projected[0]
    digest_text = "\n".join(AR.digest("atlas"))
    assert AR.digest("scribe") == []
    list_text = AR.format_runs_list(projected)

    forbidden = (
        "12.345", "12.347", "12.348", "23.456", "23.458", "23.459",
        _SAMPLE_PATH, _SAMPLE_TS, "Sample Doorway St",
    )
    for surface in (line, digest_text, list_text, audit, json.dumps(projected)):
        assert atlas_hands.no_numbers(surface), f"coord-like number in: {surface}"
        for tok in forbidden:
            assert tok not in surface, f"leaked {tok!r} in {surface!r}"
    # Audit specifically leaks no run name or place name either
    assert "Sample Loop" not in audit and "Sample Creek Park" not in audit

    # desk_digest for atlas carries kept runs summary without path or coordinates
    dd = desk_digest.desk_digest("atlas")
    assert "Sample Loop" in dd and "Sample Creek Park" in dd
    assert "Sample Doorway St" not in dd and _SAMPLE_PATH not in dd and atlas_hands.no_numbers(dd)


def test_replace_same_run_id_and_route_comparison(monkeypatch, tmp_path):
    """source: spec speak-easy #57 (same run.id replaces in place; repeat runs compare against prior best)"""
    _clean_env(monkeypatch, tmp_path)
    idx = _build_sample_index(tmp_path)

    d1, a1 = AR.run(
        "atlas",
        {"runs": 1, "cmd": "keep", "id": "k1", "run": _sample_run("r1", name="Sample Loop", ms=990)},
        index_path=idx,
    )
    assert d1["ack"] == "keep" and "Kept." in d1["line"] and a1 == "keep ok"

    # Second run on same route, 40 s faster
    d2, a2 = AR.run(
        "atlas",
        {"runs": 1, "cmd": "keep", "id": "k2", "run": _sample_run("r2", name="Sample Loop", on=1_797_238_800, ms=950)},
        index_path=idx,
    )
    assert d2["ack"] == "keep" and a2 == "keep ok"
    assert "second time here" in d2["line"] and "40 s faster" in d2["line"]

    # Re-sending r2 after renaming replaces r2 in place (count remains 2, not 3)
    d3, a3 = AR.run(
        "atlas",
        {"runs": 1, "cmd": "keep", "id": "k3", "run": _sample_run("r2", name="Sample Loop Renamed", on=1_797_238_800, ms=950)},
        index_path=idx,
    )
    assert d3["ack"] == "keep" and a3 == "keep replaced" and "Updated." in d3["line"]
    runs = AR.list_runs()
    assert len(runs) == 2
    assert {r["id"]: r["name"] for r in runs} == {"r1": "Sample Loop", "r2": "Sample Loop Renamed"}


def test_cli_owner_classes_seat_caps_and_delete(monkeypatch, tmp_path, capsys):
    """source: spec speak-easy #57 (review2 2026-12-16: runs list is owner, runs rm is destroy, seat shell blocked, box delete works)"""
    _clean_env(monkeypatch, tmp_path)
    from xlii import cli, command_class as CC, seat_caps

    assert CC.COMMAND_CLASS["runs list"] == CC.OWNER
    assert CC.COMMAND_CLASS["runs rm"] == CC.DESTROY
    assert seat_caps.command_remote_write_refusal("xlii runs list") is not None
    assert seat_caps.command_remote_write_refusal("xlii runs rm r1") is not None

    no_idx = tmp_path / "missing.sqlite"
    AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k1", "run": _sample_run("r1", name="Sample Jog", kind="run")}, index_path=no_idx)
    AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k2", "run": _sample_run("r2", name="Sample Ride", kind="ride")}, index_path=no_idx)

    parser = cli.build_parser()
    # CLI list (all + filtered by kind)
    args = parser.parse_args(["runs", "list"])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "r1" in out and "Sample Jog" in out and "r2" in out and _SAMPLE_PATH not in out

    args_ride = parser.parse_args(["runs", "list", "--kind", "ride"])
    assert args_ride.func(args_ride) == 0
    out_ride = capsys.readouterr().out
    assert "r2" in out_ride and "r1" not in out_ride

    # Agent/seat context refused on delete
    monkeypatch.setenv("XLII_AGENT", "1")
    rm_args = parser.parse_args(["runs", "rm", "r1"])
    assert rm_args.func(rm_args) == 1
    monkeypatch.delenv("XLII_AGENT", raising=False)

    # Owner deletes r1 cleanly; second delete exits 1
    assert rm_args.func(rm_args) == 0
    assert "deleted kept run r1" in capsys.readouterr().out
    assert [r["id"] for r in AR.list_runs()] == ["r2"]
    assert rm_args.func(rm_args) == 1


def test_malformed_polylines_and_limits_refused(monkeypatch, tmp_path):
    """source: invariant malformed polyline6, negative ts deltas, out-of-bounds coords, and >1000 fixes are refused"""
    _clean_env(monkeypatch, tmp_path)
    no_idx = tmp_path / "missing.sqlite"

    # Bad polyline6
    d1, _ = AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k1", "run": _sample_run("r1", path="\x01\x02")}, index_path=no_idx)
    assert d1["no"] == "bad-run"

    # Out-of-bounds lat
    oob_path = maps_route.encode_line([(95.0, 10.0)], precision=6)
    d2, _ = AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k2", "run": _sample_run("r2", path=oob_path, ts=AR.encode_deltas([0]))}, index_path=no_idx)
    assert d2["no"] == "bad-run"

    # Mismatched ts length
    d3, _ = AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k3", "run": _sample_run("r3", ts=AR.encode_deltas([0, 10]))}, index_path=no_idx)
    assert d3["no"] == "bad-run"

    # Negative ts delta
    d4, _ = AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k4", "run": _sample_run("r4", ts=AR.encode_deltas([0, -5, 10, 10, 10]))}, index_path=no_idx)
    assert d4["no"] == "bad-run"

    # > 1000 fixes refused
    too_many = maps_route.encode_line([(12.0 + 0.00001 * i, 23.0) for i in range(1001)], precision=6)
    d5, _ = AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k5", "run": _sample_run("r5", path=too_many, ts="")}, index_path=no_idx)
    assert d5["no"] == "bad-run"


def test_a_kept_run_is_dated_on_the_owners_own_day(monkeypatch, tmp_path):
    """source: invariant a kept run is dated on the owner's own day, as the other wires' digests date theirs (time.localtime in scribe_inbox, toolroom_ledger, maps_remote): an evening run is not dated tomorrow"""
    import calendar
    import time

    _clean_env(monkeypatch, tmp_path)
    evening = calendar.timegm((2026, 12, 17, 1, 5, 0))      # 19:05 on 2026-12-16 in SMP (UTC-6); 01:05 the next day in UTC
    monkeypatch.setenv("TZ", "SMP6SMD,M3.2.0,M11.1.0")
    time.tzset()
    try:
        AR.run("atlas", {"runs": 1, "cmd": "keep", "id": "k1",
                         "run": _sample_run("r1", name="Sample Evening Loop", on=evening)},
               index_path=tmp_path / "missing.sqlite")
        digest_text = "\n".join(AR.digest("atlas"))
        list_text = AR.format_runs_list(AR.list_runs())
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    for surface in (digest_text, list_text):
        assert "2026-12-16" in surface and "2026-12-17" not in surface, surface
