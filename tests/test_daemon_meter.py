"""The house switch over the daemon (proposals/mojo-everywhere.md H0; owner
2026-11-08: "the throne should be able to make em 'go dark' so i just dont
have live nodes that get hacked" — "so the live/dark can get turned on/off via
the daemon")."""

from __future__ import annotations

import json

import pytest

from xlii.daemon_gate import ElevationGate, apply_meter, classify_dispatch, elevation_refusal
from xlii.power import house_meter


@pytest.fixture
def meter(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return tmp_path


def _route(body, tmp_path, admin=True):
    return classify_dispatch(body, verbs_dir=tmp_path, fallback_enabled=True, grammar="slash", is_admin=admin)


def test_dark_and_live_are_owner_commands_and_the_word_alone_is_chat(tmp_path):
    """source: invariant only an admin sender reaches the house switch; a guest's /dark is refused and plain words stay chat"""
    assert (_route("/dark", tmp_path).kind, _route("/dark", tmp_path).meter_state) == ("meter", "dark")
    assert (_route("/live", tmp_path).kind, _route("/live", tmp_path).meter_state) == ("meter", "live")
    guest = _route("/dark", tmp_path, admin=False)
    assert guest.kind == "unknown" and "not permitted" in guest.reply
    assert _route("dark", tmp_path).kind == "agent" and _route("go dark tonight", tmp_path).kind == "agent"


def test_dark_stops_the_node_at_once_and_says_who_asked(meter):
    """source: owner 2026-11-08 "the throne should be able to make em 'go dark' so i just dont have live nodes that get hacked" """
    reply = apply_meter("dark", "throne@home.example", node="aws")
    assert house_meter() == "dark" and reply.startswith("[daemon] [aws] house meter → DARK (was live)")
    assert "/admin <code>" in reply
    audit = [json.loads(line) for line in (meter / ".xlii" / "house-audit.jsonl").read_text().splitlines()]
    assert audit[-1]["actor"] == "daemon:throne@home.example" and audit[-1]["decision"] == "dark"


def test_live_without_an_elevation_leaves_the_node_dark(meter):
    """source: invariant easy to stop, hard to start — /live from the fabric needs a spent /admin elevation, so a stolen chat account cannot wake a node"""
    apply_meter("dark", "me@home.example")
    unarmed = elevation_refusal(ElevationGate(""), "me@home.example", "live", now=0.0)            # no TOTP armed
    not_elevated = elevation_refusal(ElevationGate("JBSWY3DPEHPK3PXP"), "me@home.example", "live", now=0.0)
    for refused in (unarmed, not_elevated):
        reply = apply_meter("live", "me@home.example", node="aws", elevation_refused=refused)
        assert house_meter() == "dark" and "stays DARK" in reply and "/admin <code>" in reply
    assert apply_meter("live", "me@home.example", elevation_refused=None).endswith("→ LIVE (was dark).")
    assert house_meter() == "live"


def test_a_dark_file_beats_a_live_environment(meter, monkeypatch):
    """source: invariant dark wins wherever it is set — a process started with XLII_HOUSE_METER=live still stops when /dark writes the meter file"""
    monkeypatch.setenv("XLII_HOUSE_METER", "live")
    assert house_meter() == "live"
    apply_meter("dark", "throne@home.example")
    assert house_meter() == "dark"
    with pytest.raises(ValueError):
        apply_meter("dim", "throne@home.example")
