"""brains B2 — the tier table.

Gate (proposals/brains.md): add ``muse`` → ``gig:meta-muse``; ``>>muse hi``
answers on Meta Muse, the next line is back on the sticky tier, both chips
honest. A gig row is ``single``; a ``deep-search`` gig row is refused.
"""

from __future__ import annotations

from types import SimpleNamespace

from xlii import chat_tiers as CT
from xlii.config import GlobalConfig
from tests.helpers import make_agent, make_msg


def _cfg(**rows):
    cfg = GlobalConfig(model="grok-4.7", chat_model="grok-4.7")
    cfg.brain_tiers = rows
    return cfg


def test_table_rows_join_the_builtins():
    """source: shape"""
    cfg = _cfg(muse={"brain": "gig:meta-muse", "label": "muse"},
               expert={"brain": "model:grok-4.6"})
    tiers = CT.effective_tiers(cfg)
    assert list(tiers)[:3] == ["fast", "expert", "heavy"] and "muse" in tiers
    assert CT.resolve_tier_model(cfg, "expert") == "grok-4.6"     # a row replaced a built-in
    assert CT.resolve_tier_model(cfg, "muse") is None             # a gig row brings its own model
    assert CT.normalize_tier("muse", cfg=cfg) == "muse"
    assert CT.normalize_tier("muse") is None                      # no cfg: built-ins only
    assert CT.split_tier_sigil(">>muse hi", cfg=cfg) == ("muse", "hi")
    assert CT.split_tier_sigil(">>muse hi") == (None, ">>muse hi")


def test_lint_refuses_bad_rows():
    """source: invariant lint refuses bad rows"""
    cfg = _cfg(deep={"brain": "gig:kimi", "strategy": "deep-search"},
               auto={"brain": "model:grok-4.7"},
               p={"brain": "pool"},
               bad={"brain": "grok-4.7"},
               ok={"brain": "model:grok-4.7", "strategy": "deep-search"})
    problems = CT.lint_tiers(cfg)
    assert any("deep-search runs on xAI models only" in p for p in problems)
    assert any("'auto'" in p for p in problems)
    assert any("pool" in p for p in problems)
    assert any("must be pool, home" in p for p in problems)
    tiers = CT.effective_tiers(cfg)
    assert "deep" not in tiers and tiers["ok"].strategy == CT.STRATEGY_DEEP_SEARCH


def _gig(model="muse-spark-1.3"):
    from xlii.chat_backend import OpenAICompatBackend

    b = OpenAICompatBackend.__new__(OpenAICompatBackend)
    b.label, b.model = "meta-muse", model
    b.allows_tool = lambda name: True
    return b


def test_gate_one_message_on_a_gig_tier_then_back(tmp_path, monkeypatch):
    """source: spec proposals/brains.md B2 (the tier table)"""
    cfg = _cfg(muse={"brain": "gig:meta-muse"})
    gig = _gig()
    monkeypatch.setattr(CT, "tier_backend", lambda c, t: gig if t and t.name == "muse" else None)
    agent = make_agent(tmp_path, cfg=cfg)
    agent.chat_backend = None
    agent.session.conversational = True
    agent.session.chat_tier = "expert"
    seen: list = []

    def fake(**kw):
        seen.append((kw.get("backend"), kw.get("model")))
        return (make_msg("ok"), None, False)

    agent._stream_orchestrator_iteration = fake
    agent.run_turn(">>muse hi")
    assert seen[-1] == (gig, "muse-spark-1.3")
    assert agent.last_turn_model == "muse-spark-1.3"          # the chip names Meta Muse
    assert "hi" in agent.history[-2]["content"] and ">>muse" not in agent.history[-2]["content"]
    agent.run_turn("and now?")
    assert seen[-1] == (None, CT.resolve_tier_model(cfg, "expert"))
    assert agent.last_turn_model == CT.resolve_tier_model(cfg, "expert")


def test_a_pinned_seat_ignores_the_owner_gig_tier(tmp_path, monkeypatch):
    """source: spec proposals/brains.md B2 (the tier table)"""
    cfg = _cfg(muse={"brain": "gig:meta-muse"})
    monkeypatch.setattr(CT, "tier_backend", lambda c, t: _gig())
    agent = make_agent(tmp_path, cfg=cfg, model_override="grok-4.6")
    agent.chat_backend = None
    agent.session.conversational = True
    assert agent._tier_backend_for(CT.effective_tiers(cfg)["muse"]) is None


def test_a_missing_gig_key_runs_the_turn_on_the_default(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.chat_backend import GigError

    cfg = _cfg(muse={"brain": "gig:meta-muse"})

    def boom(c, t):
        raise GigError("META_MUSE_API_KEY unset")

    monkeypatch.setattr(CT, "tier_backend", boom)
    agent = make_agent(tmp_path, cfg=cfg)
    agent.chat_backend = None
    assert agent._tier_backend_for(CT.effective_tiers(cfg)["muse"]) is None
    assert "META_MUSE_API_KEY unset" in agent.console.text


def test_tier_command_and_config_list_the_rows(tmp_path):
    """source: shape"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane, _tier_ring
    from xlii.repl_cmds.code import _tier_handler
    from tests.helpers import FakeConsole
    from tests.test_serve_face import _fake_state

    cfg = _cfg(muse={"brain": "gig:meta-muse"}, x={"brain": "gig:kimi", "strategy": "deep-search"})
    cfg.save = lambda: None
    assert _tier_ring(cfg) == ("off", "auto", "fast", "expert", "heavy", "muse")
    con = FakeConsole()
    agent = SimpleNamespace(cfg=cfg, session=SimpleNamespace(chat_tier=None))
    _tier_handler("/tier muse", {"agent": agent, "console": con})
    assert agent.session.chat_tier == "muse"
    _tier_handler("/tier", {"agent": agent, "console": con})
    assert "muse" in con.text and "refused" in con.text

    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        rows = {r.address.rsplit("/", 1)[-1]: r.text for r in FaceConfigPane("faceconfig://").render().rows}
    finally:
        active_session.set_active_session(prev)
    assert rows["tierrow:muse"].startswith("muse → meta-muse")
    assert rows["tierbad:0"].startswith("refused · tier x: deep-search")
