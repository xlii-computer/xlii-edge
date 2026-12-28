"""brains B0 — Config shows the model that runs, not only the configured id.

Gate (proposals/brains.md): with tier ``expert``, Config names the reasoning
profile's model on the chat row; with no tier, the configured id alone. The
search fallback has its own row.
"""

from __future__ import annotations

from xlii.config import GlobalConfig
from tests.test_serve_face import _fake_state


def _rows(tmp_path, cfg, tier):
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    state = _fake_state(tmp_path)
    state.cfg = cfg
    state.agent.cfg = cfg
    state.agent.session.chat_tier = tier
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        return {r.address.rsplit("/", 1)[-1]: r.text for r in pane.render().rows}
    finally:
        active_session.set_active_session(prev)


def _cfg():
    return GlobalConfig(model="grok-4.7", chat_model="grok-4.7")


def test_expert_tier_names_the_model_that_answers(tmp_path):
    """source: spec proposals/brains.md B0"""
    from xlii.chat_tiers import resolve_tier_model

    cfg = _cfg()
    reason = resolve_tier_model(cfg, "expert")
    assert reason and reason != "grok-4.7"
    rows = _rows(tmp_path, cfg, "expert")
    assert rows["chatm"] == f"chat · grok-4.7 → {reason} (expert tier)"
    assert rows["tier"] == f"chat tier · expert → {reason}"


def test_no_tier_shows_the_configured_id_alone(tmp_path):
    """source: shape"""
    rows = _rows(tmp_path, _cfg(), None)
    assert rows["chatm"] == "chat · grok-4.7"
    assert rows["tier"] == "chat tier · off"


def test_heavy_and_auto_say_what_they_do(tmp_path):
    """source: spec proposals/brains.md B0"""
    from xlii.chat_tiers import tier_model_caption

    cfg = _cfg()
    # J3: heavy is the 4× jam, and its caption names each pass and the merge
    assert tier_model_caption(cfg, "heavy").startswith("heavy → jam: 4 × xai · ")
    auto = tier_model_caption(cfg, "auto")
    assert auto.startswith("auto (per message: fast → ") and "expert → " in auto
    rows = _rows(tmp_path, cfg, "auto")
    assert rows["chatm"] == "chat · grok-4.7 → per message (auto tier)"


def test_search_row_names_the_fallback(tmp_path):
    """source: spec proposals/brains.md B0"""
    from xlii.server_tools import SERVER_TOOL_FALLBACK_MODEL

    rows = _rows(tmp_path, _cfg(), None)
    assert rows["searchm"].startswith(f"web / X search · {SERVER_TOOL_FALLBACK_MODEL} (fallback")
    rows = _rows(tmp_path, GlobalConfig(model="grok-4.20-reasoning"), None)
    assert rows["searchm"] == "web / X search · grok-4.20-reasoning"
