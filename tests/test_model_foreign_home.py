"""/model on a foreign home (owner 2026-11-22: "when i type '/model' in xlii..
it also only shows available x models"): the home brain answers every turn,
so /model shows it and its ladder, lists its provider's models, and switches
its model through /home's own path. The xAI role slots stay, marked as the
xAI home's."""

from __future__ import annotations

from xlii.config import GlobalConfig
from xlii.repl_cmds import register_all
from xlii.repl_cmds.code import _model_handler
from tests.helpers import FakeConsole, make_agent

register_all()


def _ctx(tmp_path, monkeypatch):
    cfg = GlobalConfig()
    cfg.gigwork = {"providers": {"anthropic": {
        "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
        "api_key_env": "ANTHROPIC_FOREIGN_HOME_TEST", "model": "claude-sonnet-5"}}}
    cfg.home = {"provider": "anthropic", "workers": "home"}
    cfg_file = tmp_path / "config.json"
    monkeypatch.setattr("xlii.config.GLOBAL_CONFIG_FILE", cfg_file)
    con = FakeConsole()
    agent = make_agent(tmp_path, cfg=cfg, console=con)
    return cfg, cfg_file, con, {"agent": agent, "console": con}


def test_bare_model_names_the_home_brain_and_its_ladder(tmp_path, monkeypatch):
    """source: owner 2026-11-22 ("when i type '/model' in xlii.. it also only shows available x models")"""
    cfg, cfg_file, con, ctx = _ctx(tmp_path, monkeypatch)
    assert _model_handler("/model", ctx) is True
    text = con.text
    assert "home brain:   [cyan]anthropic · claude-sonnet-5[/cyan]" in text
    assert "fast claude-haiku-5-5" in text and "top claude-opus-5-5" in text
    assert "used only on an xAI home" in text
    assert "orchestrator:" not in text                 # the xAI status view is not the lead
    assert not cfg_file.exists()


def test_list_lists_the_home_providers_models(tmp_path, monkeypatch):
    """source: owner 2026-11-22 (the list showed only xAI models on a Claude home)"""
    cfg, _f, con, ctx = _ctx(tmp_path, monkeypatch)
    seen = {}

    def report(cfg, *, provider="", every=False, check=False, all_models=False, fresh=False):
        seen.update(provider=provider, fresh=fresh)
        return ["anthropic: claude-sonnet-5-5 · claude-opus-5-5"], 0

    monkeypatch.setattr("xlii.provider_models.report", report)
    assert _model_handler("/model --list --fresh", ctx) is True
    assert seen == {"provider": "anthropic", "fresh": True}
    assert "claude-opus-5-5" in con.text


def test_an_id_switches_the_home_model_through_home(tmp_path, monkeypatch):
    """source: invariant a foreign home's model changes on /home's path (confirmed, the live session re-pointed)"""
    cfg, _f, con, ctx = _ctx(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr("xlii.repl_cmds.file_tab._home_brain",
                        lambda rest, c: calls.append((rest, c is ctx)) or True)
    assert _model_handler("/model claude-sonnet-5-5", ctx) is True
    assert calls == [("anthropic --model claude-sonnet-5-5", True)]


def test_session_only_is_said_and_changes_nothing(tmp_path, monkeypatch):
    """source: invariant a foreign home's model is its provider row; --session is refused by name"""
    cfg, cfg_file, con, ctx = _ctx(tmp_path, monkeypatch)
    monkeypatch.setattr("xlii.repl_cmds.file_tab._home_brain",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no switch")))
    assert _model_handler("/model claude-opus-5-5 --session", ctx) is True
    assert "nothing was changed" in con.text and not cfg_file.exists()


def test_the_xai_roles_are_still_reachable_by_their_flags(tmp_path, monkeypatch):
    """source: invariant --worker/--chat/--profile keep setting the xAI roles on any home"""
    cfg, _f, con, ctx = _ctx(tmp_path, monkeypatch)
    assert _model_handler("/model grok-4.7 --worker --session", ctx) is True
    assert cfg.worker() == "grok-4.7"
