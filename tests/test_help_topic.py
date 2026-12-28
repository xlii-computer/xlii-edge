"""help_topic + a web-free /howto (2026-09-24). Live-fire: asked how to
build a plugin, /howto web-searched four times for xlii's own format while
the guide sat on disk; 159s for a local answer."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.tool_handlers.help_topic import t_help_topic

CTX = SimpleNamespace()


def test_no_topic_lists_guides_and_skills():
    """source: shape"""
    out = t_help_topic(CTX, {}).content
    assert "plugins" in out and "author-plugin" in out


def test_reads_the_plugins_guide_with_its_format():
    """source: shape"""
    r = t_help_topic(CTX, {"topic": "plugins"})
    assert not r.is_error
    assert r.content.startswith("[topic plugins")
    assert "frontmatter" in r.content.lower()


def test_reads_a_stock_skill():
    """source: shape"""
    r = t_help_topic(CTX, {"topic": "author-plugin"})
    assert not r.is_error and r.content.startswith("[skill author-plugin]")


def test_unknown_guide_names_what_exists():
    """source: spec proposals/done/howto-help-corpus.md (help_topic, the web-free /howto)"""
    r = t_help_topic(CTX, {"topic": "frobnicate"})
    assert r.is_error and "plugins" in r.content and "author-plugin" in r.content


def test_a_guide_missing_locally_comes_from_xliis_own_repo(monkeypatch):
    """source: shape"""
    calls = []

    def load(manifest, tid, *, xli_dir=None, allow_remote=True):
        calls.append(allow_remote)
        if not allow_remote:
            raise FileNotFoundError(tid)
        return "# Plugins\nfrom the repo", "github"
    monkeypatch.setattr("xlii.help_corpus.load_topic_body", load)
    r = t_help_topic(CTX, {"topic": "plugins"})
    assert calls == [False, True]                   # local first, always
    assert "[topic plugins · github]" in r.content


def test_offline_says_how_to_get_every_guide(monkeypatch):
    """source: shape"""
    def load(*a, **k):
        raise OSError("network unreachable")
    monkeypatch.setattr("xlii.help_corpus.load_topic_body", load)
    r = t_help_topic(CTX, {"topic": "plugins"})
    assert r.is_error and "/howto latest" in r.content


def test_howto_answers_from_xlii_not_the_web():
    """source: spec proposals/done/howto-help-corpus.md (help_topic, the web-free /howto)"""
    from xlii.mode_contract import HOWTO_TOOLS, howto_tools_policy

    policy = howto_tools_policy()
    assert policy.permits("help_topic") and policy.permits("command_help")
    for web in ("web_search", "x_search", "request_deep_search"):
        assert web not in HOWTO_TOOLS
    assert policy.permits("provider_docs")               # xAI's API stays a real subject


@pytest.mark.parametrize("hire", ["read", "write"])
def test_seats_can_read_the_guides_too(hire):
    """source: shape"""
    from xlii.seat_run import seat_run_schemas

    names = {s["function"]["name"] for s in seat_run_schemas(hire)}
    assert "help_topic" in names                    # howie reads his own manual
