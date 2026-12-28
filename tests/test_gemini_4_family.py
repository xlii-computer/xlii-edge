"""The Gemini 4 Carbon / Neon / Hydrogen rows and the stock Gemini ladder
(gemini_caps READ_LIVE_4; proposals/jam-brains.md J1 ladders)."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize("model, family", [
    ("gemini-4-carbon", "gemini-4-carbon"),
    ("models/gemini-4-neon", "gemini-4-neon"),
    ("gemini-4-hydrogen-high", "gemini-4-hydrogen"),
    ("gemini-4-hydrogen-tts", None),
    ("gemini-4-krypton", None),
])
def test_the_gemini_4_family_ids_find_their_rows(model, family):
    """source: live aistudio.google.com/docs/models read 2026-11-21 (ids gemini-4-carbon, gemini-4-neon, gemini-4-hydrogen)"""
    from xlii.gemini_caps import known_id

    assert known_id(model) == family


def test_neon_and_hydrogen_take_xhigh_carbon_does_not_and_none_turns_off():
    """source: live aistudio.google.com/docs/thinking read 2026-11-21 (Carbon low/medium/high; Neon and Hydrogen low/medium/high/xhigh; minimal not supported on Gemini 4)"""
    from xlii.gemini_caps import knob_problem

    assert knob_problem("gemini-4-neon", effort="xhigh") is None
    assert knob_problem("gemini-4-hydrogen", effort="xhigh") is None
    assert "refused by gemini-4-carbon" in (knob_problem("gemini-4-carbon", effort="xhigh") or "")
    for model in ("gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen"):
        assert "thinking: off is refused" in (knob_problem(model, thinking="off") or "")


def test_carbon_steps_up_in_price_on_december_first():
    """source: live aistudio.google.com/docs/pricing read 2026-11-21 ("$2.00 through November 30, 2026. $4.00 starting December 1, 2026.")"""
    from xlii.gemini_caps import model_caps

    carbon = model_caps("gemini-4-carbon")
    assert carbon.rates("2026-11-30")["input_per_million"] == 2.00
    assert carbon.rates("2026-12-01")["output_per_million"] == 20.00
    assert model_caps("gemini-4-hydrogen").rates("2027-06-01")["input_per_million"] == 1.50


def test_the_stock_gemini_ladder_is_hydrogen_carbon_neon():
    """source: owner 2026-11-21 "from google themselves.. (i asked agy)" (Fast gemini-4-hydrogen-low · Expert gemini-4-carbon-high · Heavy lead gemini-4-neon-xhigh)"""
    from types import SimpleNamespace as NS

    from xlii.gemini_caps import knob_problem
    from xlii.ladders import provider_ladder

    ladder = provider_ladder(NS(kind="gemini_native", model="gemini-3.8-flash", rungs=None))
    assert [(r.model, r.knobs.get("effort")) for r in ladder.values()] == [
        ("gemini-4-hydrogen", "low"), ("gemini-4-carbon", "high"), ("gemini-4-neon", "xhigh")]
    for rung in ladder.values():           # every stock rung is a combination its model takes
        assert knob_problem(rung.model, **rung.knobs) is None
