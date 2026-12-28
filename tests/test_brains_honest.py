"""The brain the glass names is the brain that answers (owner 2026-10-25:
"the pill didnt match when i was using howto or other things. it always
showed claude. but then i checked the config.. and i was like '' nothing
matches ''")."""

from __future__ import annotations

from types import SimpleNamespace as NS

from xlii import xai_pricing as XP


def _claude_home(tmp_path, monkeypatch):
    from xlii import config as C

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {"claude": {
        "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
        "api_key_env": "ANTHROPIC_HONEST_TEST_KEY", "model": "claude-opus-4-8"}}}
    cfg.home = {"provider": "claude", "workers": "pool"}
    cfg.worker_model = "grok-4.7"
    return cfg


def test_a_pool_seat_on_the_glass_names_the_standard_brain_it_runs_on(monkeypatch):
    """source: live owner's ledger 2026-10-25 (dj, howie, iris, porter answered on grok-4.7 — brain model:grok-4.7 — while the pill named the home's claude-opus-4-8)"""
    from xlii.serve_face.catalogs_mixin import persona_display_model

    roster = NS(seats={"howie": NS(brain="pool"), "sarah": NS(brain="model:grok-4.20-reasoning")})
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: roster)
    cfg = NS(system_brain="model:grok-4.7")
    assert persona_display_model("howie", cfg, "claude-opus-4-8") == "grok-4.7"
    assert persona_display_model("sarah", cfg, "claude-opus-4-8") == "grok-4.20-reasoning"
    assert persona_display_model("mojo", cfg, "claude-opus-4-8") == "claude-opus-4-8"


def test_the_pill_follows_the_seat_that_has_the_mouth(tmp_path, monkeypatch):
    """source: owner 2026-10-25 "the pill didnt match when i was using howto … it always showed claude" (a front-door answer: Howie spoke on Mojo's tape)"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer
    from xlii.serve_face import catalogs_mixin as CM

    seen: list[str] = []
    monkeypatch.setattr(CM, "persona_display_model", lambda p, cfg, fb: seen.append(p) or fb)
    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    server._mouth_seat = "howie"
    monkeypatch.setattr(server, "_named_chat_persona", lambda: "")
    server.chrome_state()
    assert seen and seen[-1] == "howie"


def test_on_a_claude_home_the_tiers_and_rows_name_the_home_brain(tmp_path, monkeypatch):
    """source: live owner's Config pane 2026-10-25 (a Claude home listed "fast → grok-build-0.1", "expert → grok-4.20-reasoning" — models its turns never call)"""
    from xlii.chat_tiers import tier_model_caption
    from xlii.panes.face_config import _chat_runs_on

    # jam-brains J1: a built-in tier now names the home row's rung (the stock
    # Anthropic ladder), still never an xAI model
    cfg = _claude_home(tmp_path, monkeypatch)
    for tier in ("fast", "expert", "heavy", "auto"):
        cap = tier_model_caption(cfg, tier)
        assert "claude-" in cap and "grok" not in cap, cap
    assert _chat_runs_on(cfg, "grok-4.7", "off") == "claude-opus-4-8 (your home brain)"
    assert _chat_runs_on(cfg, "grok-4.7", "fast") == (
        "claude-opus-4-8 (your home brain) → claude-haiku-5-5 (fast tier)")


def test_on_an_xai_home_the_tiers_still_name_their_models(tmp_path, monkeypatch):
    """source: invariant on an xAI home a tier still names the model it puts in the chat slot"""
    from xlii import config as C
    from xlii.chat_tiers import tier_model_caption

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    cap = tier_model_caption(C.GlobalConfig(), "expert")
    assert cap.startswith("expert → ") and "home brain" not in cap


GROK = {"id": "grok-4.7", "aliases": ["grok-latest"], "prompt_text_token_price": 20000,
        "cached_prompt_text_token_price": 5000, "completion_text_token_price": 60000}
BUILD = {"id": "grok-build-0.1", "prompt_text_token_price": 10000,
         "cached_prompt_text_token_price": 2000, "completion_text_token_price": 20000}


def _fake_get(models, status=200):
    def get(url, headers=None, timeout=None):
        assert url.endswith("/language-models") and headers["Authorization"].startswith("Bearer ")
        return NS(status_code=status, json=lambda: {"models": models})
    return get


def test_xais_list_prices_are_its_own_unit_read_as_usd_per_million():
    """source: live xAI GET /v1/language-models 2026-10-25 (grok-build-0.1 lists 10000 / 20000 — the owner's own $1.00 / $2.00 per million)"""
    assert XP.rates_from_entry(BUILD) == {"input_per_million": 1.0, "cached_input_per_million": 0.2,
                                          "output_per_million": 2.0}
    assert XP.rates_from_entry({"id": "x"}) is None


def test_prices_fill_only_the_models_this_box_uses(tmp_path, monkeypatch):
    """source: spec the owner's pricing table is theirs — /model --prices writes xAI's own rates for the models in use and nothing it does not use"""
    cfg = _claude_home(tmp_path, monkeypatch)
    cfg.key_pairs = lambda: [NS(api_key="xai-test")]
    cfg.pricing = {"grok-build-0.1": {"input_per_million": 1.0, "output_per_million": 2.0}}
    other = {"id": "grok-unused", "prompt_text_token_price": 1, "completion_text_token_price": 1}
    rows, why = XP.pull(cfg, [{"model": "grok-4.7"}, {"model": "clef"}], http_get=_fake_get([GROK, BUILD, other]))
    assert not why
    assert cfg.pricing["grok-4.7"] == {"input_per_million": 2.0, "cached_input_per_million": 0.5,
                                       "output_per_million": 6.0}
    assert "grok-unused" not in cfg.pricing and "clef" not in cfg.pricing
    assert any(r.startswith("grok-4.7: in $2") and r.endswith("set") for r in rows)


def test_no_key_or_a_refusal_writes_nothing_and_says_why(tmp_path, monkeypatch):
    """source: invariant a dollar is never invented — no answer from xAI leaves the pricing table as it was"""
    cfg = _claude_home(tmp_path, monkeypatch)
    cfg.pricing = {}
    cfg.key_pairs = lambda: []
    assert XP.pull(cfg) == ([], "no xAI key on this box")
    cfg.key_pairs = lambda: [NS(api_key="dead")]
    assert XP.pull(cfg, http_get=_fake_get([], status=401)) == ([], "HTTP 401")
    assert cfg.pricing == {}


def test_the_spend_rows_name_every_unpriced_model_and_count_calls_not_turns():
    """source: live owner's Config pane 2026-10-25 ("all · 5 turns · 939.2k tok · 15 unpriced" — five turns, fifteen calls)"""
    from xlii.panes.face_config import _spend_cell, _unpriced_rows

    lines = [{"model": "grok-4.7", "usd": None}] * 3 + [{"model": "clef", "usd": None},
                                                       {"model": "grok-build-0.1", "usd": 0.01}]
    rows = [r[1] for r in _unpriced_rows(lines)]
    assert rows[1:3] == ["grok-4.7 · 3 calls", "clef · 1 call"]
    assert any("/model --prices" in r for r in rows)
    b = {"turns": 5, "in": 1000, "cached": 0, "cache_write": 0, "out": 0, "usd": 0.0, "unpriced": 15, "notes": 0}
    assert _spend_cell(b) == "5 turns · 1.0k tok · 15 calls unpriced"


def test_the_model_rows_name_what_runs_on_a_foreign_home(tmp_path, monkeypatch):
    """source: live owner's Config pane 2026-10-25 (orchestrator · grok-4.7 on a home whose turns answer on claude-opus-4-8; workers on the xAI pool with nothing saying so)"""
    from tests.test_serve_face import _fake_state
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    cfg = _claude_home(tmp_path, monkeypatch)
    cfg.save = lambda: None
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        rows = {r.address.rsplit("/", 1)[-1]: r.text for r in FaceConfigPane("faceconfig://").render().rows}
    finally:
        active_session.set_active_session(prev)
    assert rows["orch"] == "orchestrator · claude-opus-4-8 (your home brain)"
    assert rows["workerm"] == "worker · grok-4.7 (the xAI pool — home.workers = pool)"
