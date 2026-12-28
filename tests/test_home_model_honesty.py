"""The HUD, /status and the compaction cap name the brain that answers.

On a foreign home (``home.provider = claude``) the orchestrator runs on the
home provider row's model; the xAI role model the resolver works out is a
brain the turn never calls.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import xlii.config as C
from xlii.chat_backend import home_model
from xlii.context_compact import context_cap_for_agent
from xlii.session_meter import context_window


def _claude_home_cfg(tmp_path):
    os.environ["XLII_CONFIG_DIR"] = str(tmp_path / "cfg")
    cfg = C.GlobalConfig()
    cfg.gigwork = {
        "providers": {
            "claude": {
                "kind": "anthropic_native",
                "base_url": "https://api.anthropic.com/v1/",
                "api_key_env": "ANTHROPIC_API_KEY",
                "model": "claude-opus-4-8",
            }
        }
    }
    cfg.home = {"provider": "claude", "workers": "pool"}
    return cfg


def test_a_foreign_home_names_its_own_model(tmp_path):
    """source: live 2026-10-10 the face chip read grok-4.7 while the ledger showed claude-opus-4-8 answering"""
    cfg = _claude_home_cfg(tmp_path)
    assert home_model(cfg, "grok-4.7") == "claude-opus-4-8"


def test_an_xai_home_keeps_the_resolved_model(tmp_path):
    """source: invariant the xAI home's tier, override and role model resolution is unchanged"""
    os.environ["XLII_CONFIG_DIR"] = str(tmp_path / "cfg")
    cfg = C.GlobalConfig()
    assert home_model(cfg, "grok-4.7") == "grok-4.7"
    cfg.home = {"provider": "xai"}
    assert home_model(cfg, "grok-build-0.1") == "grok-build-0.1"


def test_a_home_naming_a_missing_row_falls_back_to_the_resolved_model(tmp_path):
    """source: invariant the badge is a hint, never an error path"""
    os.environ["XLII_CONFIG_DIR"] = str(tmp_path / "cfg")
    cfg = C.GlobalConfig()
    cfg.home = {"provider": "nowhere"}
    assert home_model(cfg, "grok-4.7") == "grok-4.7"


def test_claude_models_have_context_windows():
    """source: spec claude-api skill model table (cached 2026-06-24): Opus/Sonnet 4.6+, Opus 5, Fable are 1M; Haiku 4.5 and the 4.5 line are 200K"""
    assert context_window("claude-opus-4-8") == 1_000_000
    assert context_window("claude-opus-5") == 1_000_000
    assert context_window("claude-sonnet-5") == 1_000_000
    assert context_window("claude-fable-5-1") == 1_000_000
    assert context_window("claude-haiku-4-5") == 200_000
    assert context_window("claude-opus-4-5") == 200_000
    assert context_window("claude-sonnet-4-5") == 200_000
    assert context_window("grok-4.6") == 500_000


def test_compaction_sizes_a_foreign_home_against_its_own_window(tmp_path):
    """source: live 2026-10-10 a claude-opus-4-8 home was capped by grok-4.7's 500K window"""
    cfg = _claude_home_cfg(tmp_path)
    session = SimpleNamespace(model_override=None, conversational=False, howto_mode=False)
    agent = SimpleNamespace(cfg=cfg, session=session)
    assert context_cap_for_agent(agent) == 1_000_000
