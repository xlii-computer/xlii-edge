"""Offline tests for the broker -> market clean cut, keeping-restock migration,
and settlement of the three naming/wire/address clashes (speak-easy #63).

Zero real market accounts, zero network calls.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xlii import broker_desk as BD
from xlii import farm, seat_caps as SC, widget_wire as WW
from xlii.stock_seats import (
    RENAMED_STOCK_SEATS,
    STOCK_SEATS,
    install_stock_seat,
)


@pytest.fixture
def house(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import xlii.config as C
    import xlii.persona as P
    import xlii.plugin as PL
    import xlii.roster as R
    from xlii.seat_restock import reset_startup_notice_state

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("XLII_POWER_FILE", str(tmp_path / "power"))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(P, "PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setattr(PL, "PLUGINS_DIR", cfg_dir / "plugins")
    monkeypatch.setattr(R, "ROSTER_FILE", cfg_dir / "roster.json")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    reset_startup_notice_state()
    yield cfg_dir
    reset_startup_notice_state()


def _seed_installed_broker(
    house: Path,
    *,
    role: str = "You are broker, plugging into markets.",
    stock_role_sha: str = "",
) -> dict[str, Path]:
    from xlii.config import GlobalConfig
    from xlii.project_paths import agent_home
    from xlii.roster import Roster, Seat, save_roster
    from xlii.tool_guidance import seat_path
    from xlii.watch_engine import save_radar
    from xlii.watch_triggers import save_triggers

    personas_dir = house / "personas"
    personas_dir.mkdir(parents=True, exist_ok=True)
    pfile = personas_dir / "broker.md"
    pfile.write_text(
        "---\nid: broker\nplugins: [xlii-market, sample-extra-card]\n---\n"
        "My custom market voice.\n",
        encoding="utf-8",
    )

    save_roster(Roster(seats={
        "broker": Seat(
            name="broker",
            persona="broker",
            role=role,
            brain="gig:claude",
            lane=True,
            lane_cap_usd=3.5,
            overlay="brief",
            plugins=True,
            agent_desk=True,
            loadout_only=True,
            live=False,
            stock_role_sha=stock_role_sha,
        )
    }))

    # Desk data under ~/.xlii/agents/broker/desk/deals.json
    deals_file = agent_home("broker") / "desk" / "deals.json"
    deals_file.parent.mkdir(parents=True, exist_ok=True)
    deals_file.write_text(json.dumps({"buying": [{"id": "d-1", "what": "sample room"}], "selling": []}), encoding="utf-8")

    # Radar/triggers with kind="market" owned by biff MUST NOT be confused with the market seat
    save_radar([
        {"subject": "SAMPLE", "kind": "market", "owner": "biff", "label": "Sample Ticker", "added": 1.0, "seen": 1.0, "expires": None, "pinned": True},
    ])
    save_triggers([
        {"id": "t-1", "subject": "SAMPLE", "owner": "biff", "kind": "market", "cond": {"type": "move", "pct": 5}},
    ])

    cfg = GlobalConfig.load()
    cfg.xmpp = {
        "domain": "home.example",
        "accounts": {
            "broker": {"jid": "broker@home.example", "role": "seat", "seat": "broker"},
        },
    }
    cfg.brain_budgets = {"agent:broker": 2.25}
    cfg.mode_seats = {"shop": "broker"}
    cfg.save()

    omemo_file = house / "omemo-seat-broker.json"
    omemo_file.write_text('{"device_id": 77}', encoding="utf-8")

    guidance_file = seat_path("broker")
    guidance_file.parent.mkdir(parents=True, exist_ok=True)
    guidance_file.write_text("Keep board answers concise.\n", encoding="utf-8")

    return {"persona": pfile, "deals": deals_file, "omemo": omemo_file, "guidance": guidance_file}


def test_stock_seat_clean_cut_market_present_and_broker_points_to_market(house: Path):
    """source: owner 2026-12-17 (speak-easy #63: stock seat broker is renamed cleanly to market; old name answers with pointer to restock or add market)"""
    assert "market" in STOCK_SEATS
    assert "broker" not in STOCK_SEATS
    assert RENAMED_STOCK_SEATS["broker"] == "market"

    spec = STOCK_SEATS["market"]
    assert spec.live is False
    assert "rooms" in spec.role.lower() and "transactions" in spec.role.lower()

    ok, msg = install_stock_seat("broker")
    assert ok is False
    assert "renamed to 'market'" in msg
    assert "/seat restock broker" in msg
    assert "xlii seat add market --stock" in msg


def test_keeping_restock_migrates_broker_to_market_keeping_brain_lane_voice_and_assets(house: Path):
    """source: owner 2026-12-17 (speak-easy #63: seat restock broker migrates installed broker to market keeping brain, lane, voice, extra cards, desk, hub address, budget, guidance, and never touches biff's kind='market' radar)"""
    from xlii.config import GlobalConfig
    from xlii.jid_house import seat_jid
    from xlii.project_paths import agent_home
    from xlii.roster import load_roster
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat, role_digest
    from xlii.tool_guidance import seat_path
    from xlii.watch_engine import load_radar
    from xlii.watch_triggers import load_triggers

    old_stock_role = "You are broker, old shipped role."
    _seed_installed_broker(house, role=old_stock_role, stock_role_sha=role_digest(old_stock_role))

    diff = diff_stock_seat("broker")
    assert diff is not None
    assert diff.installed is True
    assert diff.renamed_from == "broker"
    assert diff.name == "market"
    assert diff.rename_collision is False
    assert diff.desk_to_move is True
    assert diff.hub_jid_to_update == "broker@home.example"
    assert diff.guidance_to_move is True

    ok, note = apply_keeping_restock("broker")
    assert ok is True
    assert "renamed broker -> market" in note

    roster = load_roster()
    assert "broker" not in roster.seats
    assert "market" in roster.seats
    seat = roster.seats["market"]
    assert seat.brain == "gig:claude"
    assert seat.lane is True
    assert seat.lane_cap_usd == 3.5
    assert seat.overlay == "brief"
    assert seat.live is False
    assert seat.role == STOCK_SEATS["market"].role

    # Persona migrated with id updated and owner's voice + extra card kept
    new_persona = house / "personas" / "market.md"
    assert new_persona.is_file()
    assert not (house / "personas" / "broker.md").exists()
    ptext = new_persona.read_text(encoding="utf-8")
    assert "id: market" in ptext
    assert "My custom market voice." in ptext
    assert "sample-extra-card" in ptext
    assert "xlii-market" in ptext

    # Desk moved to agents/market/desk/deals.json
    assert (agent_home("market") / "desk" / "deals.json").is_file()
    assert not (agent_home("broker") / "desk" / "deals.json").exists()

    # Hub address kept (OMEMO intact) and rebound to seat "market"
    cfg = GlobalConfig.load()
    assert seat_jid(cfg, "market") == "broker@home.example"
    assert seat_jid(cfg, "broker") == ""
    assert (house / "omemo-seat-broker.json").is_file()

    # Budget, mode binding, and tool guidance followed the rename
    assert cfg.brain_budgets.get("agent:market") == 2.25
    assert "agent:broker" not in cfg.brain_budgets
    assert cfg.mode_seats.get("shop") == "market"
    assert seat_path("market").is_file()
    assert not seat_path("broker").exists()

    # Clash #2 check: biff's watch kind="market" radar & triggers were NOT touched
    radar = load_radar()
    assert radar[0]["kind"] == "market" and radar[0]["owner"] == "biff"
    triggers = load_triggers()
    assert triggers[0]["kind"] == "market" and triggers[0]["owner"] == "biff"


def test_keeping_restock_blocks_collision_when_both_broker_and_market_exist(house: Path):
    """source: invariant speak-easy #63 (restock refuses silently overwriting an existing market seat when both broker and market are on the roster)"""
    from xlii.roster import Seat, load_roster, save_roster
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat

    _seed_installed_broker(house)
    roster = load_roster()
    roster.seats["market"] = Seat(name="market", persona="market", role="Existing market seat.")
    save_roster(roster)

    diff = diff_stock_seat("broker")
    assert diff is not None and diff.rename_collision is True
    ok, msg = apply_keeping_restock("broker")
    assert ok is False and "both 'broker' and 'market' exist" in msg


def test_wire_clash_option_b_and_namespace_separation(house: Path):
    """source: spec speak-easy #63 (Option B keeps wire key 'broker' beside the 'market' connector-id field while advertising urn:xlii:widget:market; seat name 'market' never clashes with card category, farm kind, or xlii-market plugin id)"""
    assert BD.SEATS == frozenset({"market"})
    assert BD.WIDGET_NAME == "market"
    assert WW.widgets_of("market") == ["market"]
    assert WW.features_of("market") == ["urn:xlii:seat:0", "urn:xlii:widget:market"]
    assert WW.widgets_of("broker") == []

    # Wire mark {"broker": 1} with "market": "xlii" resolves unambiguously to wire "broker"
    ask = {"broker": 1, "cmd": "boards", "id": "b1", "market": "xlii"}
    assert WW.ask_of(json.dumps(ask)) == ("broker", ask)
    # Plain JSON mentioning "market": "xlii" without a wire mark is NOT a wire message
    assert WW.ask_of(json.dumps({"market": "xlii", "cmd": "boards"})) is None

    # Card category, farm kind, and plugin id stay distinct from the seat name
    assert SC.MARKET_CATEGORY == "market"
    assert farm.KIND_MARKET == "market"
    assert SC.is_market_card("xlii-market") is True
    assert SC.is_market_seat_turn(type("S", (), {"seat_name": "market", "seat_room": ""})()) is True
    assert SC.is_market_seat_turn(type("S", (), {"seat_name": "broker", "seat_room": ""})()) is False


def test_keeping_restock_keep_renames_a_lower_case_self_introduction(house: Path):
    """source: invariant speak-easy #63 (broker's role names its seat in lower case, "You are broker"; an owner-edited role kept through the rename must name the seat market, as paperbot's "You are News" became "You are Paperbot")"""
    from xlii.roster import load_roster
    from xlii.seat_restock import apply_keeping_restock

    custom_role = (
        "You are broker, my own market reader. Keep notes in "
        "~/.xlii/agents/broker/desk/notes.md. Keep it short."
    )
    _seed_installed_broker(house, role=custom_role, stock_role_sha="")

    ok, note = apply_keeping_restock("broker", role_choice="keep")
    assert ok is True
    assert "seat name 'Broker' -> 'Market' [1x]" in note
    assert "desk path 'agents/broker/' -> 'agents/market/' [1x]" in note
    assert load_roster().seats["market"].role == (
        "You are market, my own market reader. Keep notes in "
        "~/.xlii/agents/market/desk/notes.md. Keep it short."
    )


def test_market_persona_claims_no_room_reading_its_role_forbids():
    """source: invariant speak-easy #63 (the persona body is part of the seat's system prompt beside its role; the role says it never joins a deal room, so the persona must not say it reads rooms)"""
    import re

    from xlii.stock_seats import STOCK_SEATS

    spec = STOCK_SEATS["market"]
    assert "join a deal room" in spec.role
    voice = spec.persona_md.split("---", 2)[2]
    assert re.search(r"\breads?\b[^.]*\brooms?\b", voice) is None
    assert "never joins a room" in voice
