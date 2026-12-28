"""Biff, the office seat — finance first (proposals/biff.md M0).

Gate: Biff is a stock seat with his desk, a finance plugin loadout and the
standard brain; `@biff …` reaches him; the ledger names his turns. The live
half of the gate (a real AAPL quote and 10-Q from plugin calls) is the
owner's to run on a keyed desk; this pins everything code can.
"""

from __future__ import annotations

import re

import pytest


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "personas")
    return tmp_path


def _persona_plugins(md: str) -> list[str]:
    m = re.search(r"^plugins:\s*\[(.*)\]\s*$", md, re.M)
    return [p.strip() for p in m.group(1).split(",") if p.strip()] if m else []


def test_biff_is_an_optional_stock_seat_with_desk_and_doors():
    """source: shape"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    assert "biff" in STOCK_SEATS and "biff" not in CORE_SEATS     # installed on purpose, never seeded
    b = STOCK_SEATS["biff"]
    assert b.plugins and b.agent_desk
    assert (b.hire, b.cap, b.brain) == ("read", "worker", "pool")  # the standard brain
    assert b.role.startswith("You are Biff, the office seat")
    for phrase in ("never place a trade", "plugin_call yahoo-finance quote {symbol}", "sec-edgar",
                   "~/.xlii/agents/biff/desk/", "never plugin_search or plugin_get first",
                   "radar op=add subject=<ticker>"):
        assert phrase in b.role, phrase
    assert b.live is False and STOCK_SEATS["scribe"].live is False     # no stock seat ships live (speak-easy #58)
    assert "office" not in STOCK_SEATS                               # the name stays biff


def test_biffs_loadout_names_real_cards_and_no_wildcard():
    """source: spec proposals/biff.md M0 (Biff, the office seat, finance first)"""
    from xlii.plugin import Plugin
    from xlii.stock_seats import STOCK_SEATS

    ids = _persona_plugins(STOCK_SEATS["biff"].persona_md)
    # gdrive joined 2026-10-28 (proposals antigravity-google-parity.md A3: a Sheet read as CSV)
    assert ids == ["alpha-vantage", "yahoo-finance", "coingecko", "sec-edgar", "gdelt", "gemini-sandbox",
                   "google-news", "sqlite3", "gdrive"]
    assert "all" not in ids and "libreoffice" not in ids            # the office tools come with M3
    for pid in ids:
        assert Plugin(id=pid).exists(), pid
    assert set(STOCK_SEATS["biff"].needs) == {"alpha-vantage.ALPHA_VANTAGE_KEY", "sec-edgar.SEC_EDGAR_USER_AGENT"}


def test_install_is_idempotent_and_carries_the_flags(cfg_env, tmp_path):
    """source: spec proposals/biff.md M0 (Biff, the office seat, finance first)"""
    from xlii.roster import Roster, load_roster, save_roster
    from xlii.stock_seats import install_stock_seat

    save_roster(Roster(seats={}))
    ok, note = install_stock_seat("biff")
    assert ok and "seat added" in note
    seat = load_roster().seats["biff"]
    assert seat.plugins is True and seat.agent_desk is True and seat.hire == "read"
    assert seat.live is False
    assert (tmp_path / "personas" / "biff.md").exists()
    ok2, note2 = install_stock_seat("biff")
    assert not ok2 and "kept" in note2


def test_at_biff_is_a_direct_ask_and_a_cc(cfg_env):
    """source: shape"""
    from xlii.cc_watch import cc_mentions
    from xlii.roster import direct_ask_line

    seats = ["biff", "scribe"]
    assert direct_ask_line("@biff what is AAPL trading at and what changed in its latest 10-Q", seats=seats) == \
        "/seat run biff what is AAPL trading at and what changed in its latest 10-Q"
    assert cc_mentions("tell @biff about the SpaceX stock.", seats=seats) == ["biff"]


def test_no_stock_or_core_seat_ships_live():
    """source: owner 2026-12-15 "b for the live switch only" (speak-easy #58: no stock or core seat ships with live on; the owner turns it on explicitly)"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    live_by_default = [name for name, spec in {**CORE_SEATS, **STOCK_SEATS}.items() if spec.live]
    assert live_by_default == [], f"stock/core seats must not ship live: {live_by_default}"


def test_biff_has_a_procedure_and_a_line_mark():
    """source: shape"""
    from pathlib import Path

    from xlii.opening_shop import PROCEDURES

    assert "biff" in PROCEDURES and "Never place a trade" in PROCEDURES["biff"]
    # the exact calls, so a price is one tool step (the first live ask spent two on lookups)
    proc = PROCEDURES["biff"]
    for call in ("plugin_call yahoo-finance quote {symbol}", "plugin_call sec-edgar search {q}",
                 "plugin_call google-news search {q}", "plugin_call coingecko price {ids, vs_currencies}"):
        assert call in proc, call
    assert "do not spend turns on plugin_search or plugin_get" in proc
    marks = (Path(__file__).resolve().parents[1] / "xlii/face_assets/js/seat_marks.js").read_text()
    block = marks.split("const SEAT_ICONS = {", 1)[1].split("\n};", 1)[0]
    assert "\n  biff: _SVG(" in block


def test_biffs_role_names_the_radar_door_he_has():
    """source: shape
    E1: the radar is Biff's door; the role says how, and never to claim an
    add the tool did not confirm. (The store read is still E4.)"""
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["biff"].role
    assert "radar op=add subject=<ticker>" in role and "Never claim an add the tool did not confirm" in role
    assert "xlii watch add" not in role
