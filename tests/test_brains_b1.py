"""brains B1 — the brain spec, ``latest``, and system agents' standard brain.

Gate (proposals/brains.md): changing Howie's row to ``model:grok-4.7`` makes
his next turn run on it while the owner's tier is ``expert``; the chip names
it. A fresh install's orchestrator and system agents resolve ``latest`` to the
newest flagship in the live list and its worker to the newest grok-build;
with the list unreachable both use the baked fallback and say so.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import brains
from xlii.config import GlobalConfig
from xlii.roster import (
    Roster, RosterError, Seat, load_roster, save_roster, seat_brain_model, validate,
)

# Recorded from the owner's live /v1/models (2026-10-03), trimmed.
LIVE = (
    "grok-4.20", "grok-4.20-0309-reasoning", "grok-4.20-reasoning",
    "grok-4.20-multi-agent", "grok-4.3", "grok-4.3-latest", "grok-4.5",
    "grok-4.6", "grok-4.7", "grok-build-0.1", "grok-build-latest",
    "grok-code-fast-1", "grok-imagine-image", "grok-imagine-image-2.0",
)


@pytest.fixture
def live(monkeypatch):
    ids = list(LIVE)
    monkeypatch.setattr(brains, "live_model_ids", lambda: tuple(ids))
    return ids


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(brains, "live_model_ids", lambda: ())


def _roster(**seats):
    return Roster(seats={n: Seat(name=n, persona=n, role="r", brain=b) for n, b in seats.items()})


# ------------------------------------------------------------- the grammar

def test_parse_brain_is_the_one_reader():
    """source: spec proposals/brains.md B1 (the brain spec, latest, the standard brain)"""
    assert brains.parse_brain("model:grok-4.7") == brains.Brain("model", "grok-4.7")
    assert brains.parse_brain("model:latest").spec == "model:latest"
    assert brains.parse_brain("gig:meta-muse") == brains.Brain("gig", "meta-muse")
    assert brains.parse_brain("home").kind == "home"
    assert brains.parse_brain("pool").kind == "pool"
    for bad in ("", "model:", "gig:", "grok-4.7", "model: x"):
        with pytest.raises(brains.BrainError):
            brains.parse_brain(bad)


def test_roster_lint_accepts_model_brains():
    """source: spec proposals/brains.md B1 (the brain spec, latest, the standard brain)"""
    base = {"v": 1, "seats": {"howie": {"persona": "howie", "role": "r", "brain": "model:grok-4.7"}}}
    assert validate(base).seats["howie"].brain == "model:grok-4.7"
    base["seats"]["howie"]["brain"] = "model:"
    with pytest.raises(RosterError, match="model:<id>"):
        validate(base)


# ------------------------------------------------------------- latest

def test_newest_flagship_and_build_from_the_recorded_list():
    # 4.20 is 4.2 — older than 4.7; reasoning / dated / multi-agent variants
    # and image models are never "the flagship".
    """source: shape"""
    assert brains.newest_flagship(LIVE) == "grok-4.7"
    assert brains.newest_build(LIVE) == "grok-build-0.1"
    assert brains.newest_flagship(LIVE + ("grok-5",)) == "grok-5"
    assert brains.newest_build(LIVE + ("grok-build-0.2",)) == "grok-build-0.2"


def test_fresh_install_resolves_latest_from_the_live_list(live):
    """source: shape"""
    live.append("grok-4.9")
    cfg = GlobalConfig()
    assert cfg.orchestrator() == "grok-4.9"
    assert cfg.chat() == "grok-4.9"
    assert cfg.help() == "grok-build-0.1"
    cfg.worker_model = "latest-build"
    assert cfg.worker() == "grok-build-0.1"
    assert brains.describe_model("latest") == "latest → grok-4.9"
    # A concrete id passes through untouched.
    cfg.orchestrator_model = "grok-4.6"
    assert cfg.orchestrator() == "grok-4.6"


def test_unreachable_list_uses_the_baked_ids_and_says_so(offline):
    """source: shape"""
    cfg = GlobalConfig()
    assert cfg.orchestrator() == brains.BAKED_LATEST
    assert brains.resolve_alias("latest-build") == (brains.BAKED_LATEST_BUILD, "baked")
    assert "baked" in brains.describe_model("latest")


def test_no_build_family_falls_back_to_latest():
    """source: spec proposals/brains.md B1 (the brain spec, latest, the standard brain)"""
    ids = ("grok-4.7", "grok-4.6")
    assert brains.resolve_alias("latest-build", ids) == ("grok-4.7", "live")


# ------------------------------------------------------------- seats

def test_pool_seats_run_on_the_standard_brain(live):
    """source: spec proposals/brains.md B1 (the brain spec, latest, the standard brain)"""
    r = _roster(howie="pool", iris="model:grok-4.6", scribe="gig:meta-muse")
    cfg = SimpleNamespace(system_brain="")
    assert seat_brain_model("howie", cfg, roster=r) == "grok-4.7"     # model:latest
    assert seat_brain_model("iris", cfg, roster=r) == "grok-4.6"      # own override
    assert seat_brain_model("scribe", cfg, roster=r) is None          # gig: a backend, not a model
    assert seat_brain_model("mojo", cfg, roster=r) is None            # not a seat
    cfg.system_brain = "model:grok-4.5"                               # the owner changes the default
    assert seat_brain_model("howie", cfg, roster=r) == "grok-4.5"
    assert seat_brain_model("iris", cfg, roster=r) == "grok-4.6"


def test_gate_howie_row_beats_the_owner_tier(live):
    """source: spec proposals/brains.md B1 (the brain spec, latest, the standard brain)
    Howie's row → model:grok-4.7 while the owner's tier is expert: his
    turn runs on grok-4.7, not the expert profile's reasoning model."""
    from xlii.agent import resolve_orchestrator_model
    from xlii.chat_tiers import resolve_tier_model

    cfg = GlobalConfig(model="grok-4.7", chat_model="grok-4.3")
    r = _roster(howie="model:grok-4.7")
    pin = seat_brain_model("howie", cfg, roster=r)
    assert resolve_tier_model(cfg, "expert") != "grok-4.7"
    model, role = resolve_orchestrator_model(
        cfg=cfg, model_override=pin, conversational=True, chat_tier="expert")
    assert (model, role) == ("grok-4.7", "chat")
    assert brains.chip_label("model:grok-4.7") == "grok-4.7"
    assert brains.chip_label("model:latest") == "grok-4.7"   # the resolved id, not "latest"


def test_repl_switch_pins_the_seat_model(live, monkeypatch):
    """source: shape"""
    from xlii.repl_cmds import switch

    r = _roster(howie="pool")
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: r)
    agent = SimpleNamespace(chat_backend=None, model_override=None)
    state = SimpleNamespace(cfg=SimpleNamespace(system_brain="model:grok-4.6"))
    switch._apply_seat_brain(state, agent, SimpleNamespace(name="howie"))
    assert agent.model_override == "grok-4.6"


# ------------------------------------------------------------- onboarding

def test_onboarding_asks_once_for_the_standard_brain(tmp_path):
    """source: invariant onboarding asks once for the standard brain"""
    from xlii.onboard import plan_onboard

    cfg = GlobalConfig()
    plan = plan_onboard(intent="local", cfg=cfg, env={}, system_brain="model:latest")
    steps = [s for s in plan.steps if s.kind == "set_system_brain"]
    assert [s.payload for s in steps] == [{"brain": "model:latest"}]
    with pytest.raises(ValueError, match="must be pool"):
        plan_onboard(intent="local", cfg=cfg, env={}, system_brain="grok-4.7")
    plan = plan_onboard(intent="local", cfg=cfg, env={})
    assert not [s for s in plan.steps if s.kind == "set_system_brain"]


def test_system_brain_default_and_garbage():
    """source: shape"""
    assert brains.system_brain(SimpleNamespace()) == "model:latest"
    assert brains.system_brain(SimpleNamespace(system_brain="nonsense")) == "model:latest"
    assert brains.system_brain(SimpleNamespace(system_brain="gig:kimi")) == "gig:kimi"


# ------------------------------------------------------------- Config

def test_config_lists_system_agents_and_edits_a_row(tmp_path, live, monkeypatch):
    """source: shape"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane
    from tests.test_serve_face import _fake_state

    path = tmp_path / "roster.json"
    save_roster(_roster(howie="pool", scribe="gig:meta-muse"), path)
    real_load, real_save = load_roster, save_roster
    monkeypatch.setattr("xlii.roster.load_roster", lambda p=None: real_load(path))
    monkeypatch.setattr("xlii.roster.save_roster", lambda roster, p=None: real_save(roster, path))

    cfg = GlobalConfig(model="grok-4.7")
    cfg.save = lambda: None
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r for r in pane.render().rows}
        assert rows["sysbrain"].text == "standard brain · latest → grok-4.7"
        assert rows["seat:howie"].text == "howie · standard · grok-4.7"
        assert rows["seat:scribe"].text.startswith("scribe · meta-muse")
        values = [v for v, _ in rows["seat:howie"].choices]
        assert values[0] == "pool" and "model:grok-4.7" in values and "home" in values
        assert pane.apply_value("faceconfig://seat:howie", "model:grok-4.6")
        assert real_load(path).seats["howie"].brain == "model:grok-4.6"
        assert pane.apply_value("faceconfig://sysbrain", "model:grok-4.5")
        assert cfg.system_brain == "model:grok-4.5"
        rows = {r.address.rsplit("/", 1)[-1]: r for r in pane.render().rows}
        assert rows["seat:howie"].text == "howie · grok-4.6"
        assert rows["orch"].text == "orchestrator · grok-4.7"
    finally:
        active_session.set_active_session(prev)


def test_the_face_chip_names_the_brain():
    """source: shape"""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "xlii/face_assets/js/transcript.js").read_text()
    assert '[ev.mode, ev.role, ev.model].filter(Boolean).join(" · ")' in js
