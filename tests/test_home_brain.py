"""The home brain on the line — set_home merges, the kind is kept, /home
switches (proposals/brain-on-the-line.md H0–H1)."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from xlii.chat_backend import GigError, add_provider_to_config, gig_providers, home_provider_name
from xlii.config import GlobalConfig
from xlii.home_brain import (
    brain_status,
    is_brain_request,
    parse_home_args,
    rebind_session,
    set_home,
    switch_line,
)


def _cfg(**home) -> GlobalConfig:
    cfg = GlobalConfig()
    cfg.home = dict(home)
    add_provider_to_config(cfg, "anthropic", preset="anthropic")
    add_provider_to_config(cfg, "kimi", preset="kimi")
    return cfg


def test_switch_and_back_keeps_every_other_home_key(monkeypatch):
    """source: spec proposals/brain-on-the-line.md H0 gate (a switch to a foreign home and back leaves every other home key and the provider row byte-identical)"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg(workers="pool", cache_ttl="5m", later_key="kept")
    cfg.keys = ["xai-test"]
    before_home = dict(cfg.home)
    before_row = dict(cfg.gigwork["providers"]["anthropic"])

    set_home(cfg, "anthropic")
    assert cfg.home == {**before_home, "provider": "anthropic"}
    set_home(cfg, "xai")
    assert cfg.home == before_home
    assert cfg.gigwork["providers"]["anthropic"] == before_row


def test_owner_hand_edit_is_two_commands(monkeypatch):
    """source: owner 2026-10-10 "command line changability for this is imperitive. a must have." (H0 gate: the 2026-10-10 hand-edit reproduced by two commands)"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = GlobalConfig()
    add_provider_to_config(cfg, "anthropic", preset="anthropic")   # /gigwork add anthropic
    set_home(cfg, "anthropic")                                     # /home anthropic
    assert home_provider_name(cfg) == "anthropic"
    assert gig_providers(cfg)["anthropic"].kind == "anthropic_native"


def test_a_new_anthropic_row_is_native_and_compat_is_a_flag():
    """source: spec proposals/brain-on-the-line.md decision 2 (anthropic presets default to native; --compat picks the OpenAI-compat layer)"""
    cfg = GlobalConfig()
    assert add_provider_to_config(cfg, "anthropic", preset="anthropic").kind == "anthropic_native"
    row = add_provider_to_config(cfg, "anthropic", preset="anthropic", form="compat")
    assert row.kind == "openai_compat"
    assert row.base_url == "https://api.anthropic.com/v1/"


def test_a_re_add_keeps_the_kind_and_ttl_unless_a_flag_names_one():
    """source: spec proposals/brain-on-the-line.md H0 gate (re-adding anthropic keeps kind: anthropic_native, and cache_ttl)"""
    cfg = GlobalConfig()
    add_provider_to_config(cfg, "anthropic", preset="anthropic", cache_ttl="1h")
    row = add_provider_to_config(cfg, "anthropic", preset="anthropic", model="claude-opus-5")
    assert row.kind == "anthropic_native"
    assert cfg.gigwork["providers"]["anthropic"]["cache_ttl"] == "1h"
    assert row.model == "claude-opus-5"


def test_native_on_a_preset_with_no_native_adapter_is_refused_by_name():
    """source: spec proposals/brain-on-the-line.md decision 2 (--native is refused, by name, on a preset whose vendor has no native adapter)"""
    cfg = GlobalConfig()
    with pytest.raises(GigError, match="kimi.*no native form"):
        add_provider_to_config(cfg, "kimi", preset="kimi", form="native")


def test_switch_to_a_brain_with_no_key_is_refused_and_writes_nothing(monkeypatch):
    """source: spec proposals/brain-on-the-line.md H1 gate (/home claude with the key unset is refused by name and writes nothing)"""
    monkeypatch.delenv("MOONSHOT_API_KEY", raising=False)
    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    cfg = _cfg(workers="pool")
    with pytest.raises(GigError, match=r"\$\w+ is not set for kimi"):
        set_home(cfg, "kimi")
    assert cfg.home == {"workers": "pool"}


def test_back_to_xai_drops_a_1h_cache_out_loud(monkeypatch):
    """source: invariant a home cache_ttl the xAI home cannot honor is dropped with a note, never kept to refuse every turn"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg(provider="anthropic", cache_ttl="1h")
    cfg.keys = ["xai-test"]
    diff = set_home(cfg, "xai")
    assert "cache_ttl" not in cfg.home
    assert any("1h dropped" in n for n in diff.notes)


def test_xai_with_no_keys_is_refused():
    """source: invariant a switch to xai with an empty keys[] is refused at the switch, not at the first turn"""
    cfg = _cfg(provider="anthropic")
    cfg.keys = []
    with pytest.raises(GigError, match="no xAI keys"):
        set_home(cfg, "xai")
    assert cfg.home == {"provider": "anthropic"}


def test_model_flag_re_points_the_row_and_shows_in_the_diff(monkeypatch):
    """source: spec proposals/brain-on-the-line.md decision 3 (/home claude --model …)"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg()
    diff = set_home(cfg, "anthropic", model="claude-opus-5")
    assert cfg.gigwork["providers"]["anthropic"]["model"] == "claude-opus-5"
    assert ("gigwork.anthropic.model", "claude-sonnet-5", "claude-opus-5") in diff.changes
    assert switch_line(diff) == "brain: anthropic · claude-opus-5 (was xai)"


def test_panel_words_stay_the_hubs_and_anything_else_is_a_brain():
    """source: invariant /home and /home off|--left|… keep opening the home hub; only other words ask about the brain"""
    assert not is_brain_request("")
    assert not is_brain_request("off")
    assert not is_brain_request("--left")
    assert is_brain_request("brain")
    assert is_brain_request("claude --dry-run")
    assert parse_home_args("brain").show
    req = parse_home_args("--dry-run claude --workers pool --ttl 1h")
    assert (req.provider, req.dry_run, req.workers, req.cache_ttl) == ("claude", True, "pool", "1h")


def test_brain_status_names_the_kind_and_the_key(monkeypatch):
    """source: shape"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg(provider="anthropic")
    text = "\n".join(brain_status(cfg))
    assert "anthropic · claude-sonnet-5" in text
    assert "anthropic_native" in text
    assert "key set" in text


def test_rebind_points_the_live_session_at_the_new_brain(monkeypatch):
    """source: spec proposals/brain-on-the-line.md H1 gate (effective next turn, no restart: the session's backend is the new brain)"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg(provider="anthropic", workers="home")
    agent = SimpleNamespace(cfg=None, pool=None, chat_backend=None, xai_clients=None)
    state = SimpleNamespace(pool=None, cfg=None)
    rebind_session(agent, cfg, state)
    assert agent.chat_backend is not None
    assert agent.chat_backend.model == "claude-sonnet-5"
    assert state.pool is agent.pool


def _run_home(line, monkeypatch, cfg):
    from xlii.repl_cmds import file_tab

    saved = []
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr(cfg, "save", lambda: saved.append(dict(cfg.home)), raising=False)
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    file_tab._cmd_home(line, {"console": console, "state": None, "agent": None})
    return buf.getvalue(), saved


def test_slash_home_refuses_an_unset_key_and_saves_nothing(monkeypatch):
    """source: spec proposals/brain-on-the-line.md H1 gate (/home claude with the key unset is refused by name and writes nothing)"""
    monkeypatch.delenv("MOONSHOT_API_KEY", raising=False)
    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    cfg = _cfg()
    out, saved = _run_home("/home kimi", monkeypatch, cfg)
    assert "is not set for kimi" in out
    assert saved == []


def test_slash_home_dry_run_prints_the_diff_and_saves_nothing(monkeypatch):
    """source: spec proposals/brain-on-the-line.md decision 3 (/home --dry-run claude prints the diff, writes nothing)"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg()
    out, saved = _run_home("/home --dry-run anthropic", monkeypatch, cfg)
    assert "provider: None → 'anthropic'" in out
    assert "--dry-run: nothing written" in out
    assert saved == []


def test_slash_home_switch_saves_and_leaves_the_brain_line(monkeypatch):
    """source: spec proposals/brain-on-the-line.md decision 4 (one dim tape line at the switch: brain: X (was Y))"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = _cfg()
    out, saved = _run_home("/home anthropic --yes", monkeypatch, cfg)
    assert saved and saved[-1]["provider"] == "anthropic"
    assert "brain: anthropic · claude-sonnet-5 (was xai)" in out


def test_onboard_switch_to_xai_moves_the_brain_back():
    """source: invariant onboard --switch --intent xai sets the home brain to xai (minting the pool alone left a foreign brain answering)"""
    from xlii.onboard import INTENT_XAI, MODE_SWITCH, plan_onboard

    plan = plan_onboard(intent=INTENT_XAI, mode=MODE_SWITCH, cfg=GlobalConfig(),
                        env={"XAI_MANAGEMENT_API_KEY": "mgmt"},
                        switch_brain=True, switch_memory=False)
    kinds = [s.kind for s in plan.steps]
    assert kinds.index("setup_pool") < kinds.index("set_home")
    assert plan.steps[kinds.index("set_home")].payload == {"provider": "xai"}


def test_each_onboarding_choice_names_its_change_later_command(monkeypatch):
    """source: spec proposals/brain-on-the-line.md H2 gate (each question shows its change-later command)"""
    from xlii.cmds.provision import onboard as onboard_cmd
    from xlii.home_brain import HOME_CHOICES

    buf = io.StringIO()
    monkeypatch.setattr(onboard_cmd, "console", Console(file=buf, force_terminal=False, width=300))
    for c in HOME_CHOICES:
        onboard_cmd._explain_choice(c.key)
    out = buf.getvalue()
    for c in HOME_CHOICES:
        assert f"change later: {c.change_later}" in out
        assert c.trade in out


def test_the_home_topic_says_what_onboarding_says():
    """source: spec proposals/brain-on-the-line.md decision 6 (the same text is docs/help/topics/home.md and /howto home)"""
    from pathlib import Path

    from xlii.home_brain import HOME_CHOICES

    doc = (Path(__file__).resolve().parent.parent / "docs/help/topics/home.md").read_text()
    for c in HOME_CHOICES:
        assert c.trade in doc
        assert f"`{c.change_later.replace('|', chr(92) + '|')}`" in doc
