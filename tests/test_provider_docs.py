"""provider_docs — DNA read of the four providers' hosted docs MCP servers
(was provider_docs, xAI only, until 2026-11-09).

The house brain looks up how the brains it drives actually run. Not a
marketplace, not xlii's wiki. All mocked HTTP; no live docs server in CI.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from tests.helpers import make_agent, make_tool_ctx
from xlii.chat_backend import XAI_SERVER_TOOL_NAMES
from xlii.mcp.doc_client import MCPError
from xlii.mode_contract import CHAT_BLIND_TOOLS, READ_ONLY_TOOLS
from xlii.provider_docs import SERVERS, shape_google, shape_openai
from xlii.tool_handlers import t_provider_docs
from xlii.tool_schemas import (
    BUILTIN_TOOLS,
    apply_provider_docs_gate,
    tool_schemas,
    worker_tool_schemas,
)
from xlii.tools import t_provider_docs as tools_t_provider_docs


def test_reexport_is_the_handler():
    """source: shape"""
    assert tools_t_provider_docs is t_provider_docs


def test_handler_imports_doc_client_not_package():
    """source: shape"""
    src = inspect.getsource(t_provider_docs)
    assert "xlii.mcp.doc_client" in src
    assert "from xlii.mcp import" not in src
    assert "context_server" not in src


def test_registered_as_read_palette():
    """source: shape"""
    tool = next(t for t in BUILTIN_TOOLS if t.name == "provider_docs")
    assert tool.plan_mode_safe and tool.worker_safe and tool.parallel_safe
    assert tool.source == "builtin"
    assert "provider_docs" in READ_ONLY_TOOLS
    assert "provider_docs" in CHAT_BLIND_TOOLS
    assert "provider_docs" not in XAI_SERVER_TOOL_NAMES
    advertised = {s["function"]["name"] for s in tool_schemas()}
    assert "provider_docs" in advertised
    explore = {s["function"]["name"] for s in worker_tool_schemas(role="explore")}
    assert "provider_docs" in explore
    bash_role = {s["function"]["name"] for s in worker_tool_schemas(role="bash")}
    assert "provider_docs" not in bash_role


def _call(tmp_path, monkeypatch, args, *, result="HITS", error=None, cfg=None):
    seen: dict = {}

    def fake(url, name, arguments, timeout=30):
        seen.update(url=url, name=name, arguments=arguments, timeout=timeout)
        if error is not None:
            raise error
        return result

    monkeypatch.setattr("xlii.mcp.doc_client.call_tool", fake)
    ctx = make_tool_ctx(tmp_path)
    if cfg is not None:
        ctx.cfg = cfg
    return t_provider_docs(ctx, args), seen


def test_search_maps_to_search_docs(tmp_path, monkeypatch):
    """source: shape"""
    r, seen = _call(
        tmp_path, monkeypatch,
        {"action": "search", "query": "responses api", "max_results": 3},
    )
    assert not r.is_error and r.content == "HITS"
    assert seen["url"] == SERVERS["xai"].url
    assert seen["name"] == "search_docs"
    assert seen["arguments"] == {"query": "responses api", "max_results": 3}


def test_search_inferred_from_query(tmp_path, monkeypatch):
    """source: shape"""
    r, seen = _call(tmp_path, monkeypatch, {"query": "imagine"})
    assert not r.is_error
    assert seen["name"] == "search_docs"
    assert seen["arguments"] == {"query": "imagine"}


def test_get_maps_to_get_doc_page(tmp_path, monkeypatch):
    """source: shape"""
    r, seen = _call(
        tmp_path, monkeypatch,
        {"action": "get", "slug": "/developers/models"},
        result="# Models",
    )
    assert not r.is_error and r.content == "# Models"
    assert seen["name"] == "get_doc_page"
    assert seen["arguments"] == {"slug": "developers/models"}


def test_list_maps_to_list_doc_pages(tmp_path, monkeypatch):
    """source: shape"""
    r, seen = _call(tmp_path, monkeypatch, {"action": "list"}, result="developers/…")
    assert not r.is_error
    assert seen["name"] == "list_doc_pages"
    assert seen["arguments"] == {}


def test_missing_query_and_slug_and_unknown_action(tmp_path, monkeypatch):
    """source: shape"""
    r, seen = _call(tmp_path, monkeypatch, {"action": "search"})
    assert r.is_error and "query" in r.content
    assert seen == {}
    r, _ = _call(tmp_path, monkeypatch, {"action": "get"})
    assert r.is_error and "slug" in r.content
    r, _ = _call(tmp_path, monkeypatch, {"action": "crawl"})
    assert r.is_error and "search, get, or list" in r.content
    r, _ = _call(tmp_path, monkeypatch, {})
    assert r.is_error and "action required" in r.content


def test_mcp_error_is_tool_error(tmp_path, monkeypatch):
    """source: shape"""
    r, _ = _call(
        tmp_path, monkeypatch,
        {"action": "search", "query": "x"},
        error=MCPError("HTTP 406 from https://docs.x.ai/api/mcp: nope"),
    )
    assert r.is_error
    assert "provider_docs failed (xAI (Grok)):" in r.content
    assert "HTTP 406" in r.content


def test_kill_switch_handler_and_gate(tmp_path, monkeypatch):
    """source: shape"""
    r, seen = _call(
        tmp_path, monkeypatch,
        {"action": "search", "query": "x"},
        cfg=SimpleNamespace(provider_docs=False),
    )
    assert r.is_error and "provider_docs is off" in r.content
    assert seen == {}

    schemas = [
        {"function": {"name": "web_search"}},
        {"function": {"name": "provider_docs"}},
    ]
    kept = apply_provider_docs_gate(schemas, SimpleNamespace(provider_docs=True))
    assert {s["function"]["name"] for s in kept} == {"web_search", "provider_docs"}
    stripped = apply_provider_docs_gate(schemas, SimpleNamespace(provider_docs=False))
    assert {s["function"]["name"] for s in stripped} == {"web_search"}
    # missing field / None cfg = default on
    assert apply_provider_docs_gate(schemas, None) == schemas


def test_chat_palette_offers_provider_docs(tmp_path):
    """source: shape"""
    agent = make_agent(tmp_path)
    agent.session.conversational = True
    captured = {}

    def fake(*args, **kwargs):
        captured.update(kwargs)
        from tests.helpers import make_msg
        return (make_msg("ok", None), None, False)

    agent._stream_orchestrator_iteration = fake
    agent.run_turn("hello")
    names = {s["function"]["name"] for s in captured["schemas"]}
    assert "provider_docs" in names

    agent.cfg.provider_docs = False
    captured.clear()
    agent.run_turn("hello")
    names_off = {s["function"]["name"] for s in captured["schemas"]}
    assert "provider_docs" not in names_off
    assert "web_search" in names_off


# --------------------------------------------------------------------------- #
#  the four providers (owner 2026-11-09)
# --------------------------------------------------------------------------- #

def test_each_provider_maps_search_get_and_list_to_its_own_server(tmp_path, monkeypatch):
    """source: live the four docs MCP servers' tools/list, 2026-11-09 — each provider's search, page and index map to that server's own tool names"""
    cases = [
        ("anthropic", {"action": "search", "query": "prompt caching", "max_results": 3},
         "https://platform.claude.com/docs/mcp", "search_docs", {"query": "prompt caching", "limit": 3}),
        ("claude", {"action": "get", "page": "/docs/en/build-with-claude/prompt-caching"},
         "https://platform.claude.com/docs/mcp", "get_doc",
         {"path": "/docs/en/build-with-claude/prompt-caching", "sdk_languages": ["python"]}),
        ("anthropic", {"action": "list"}, "https://platform.claude.com/docs/mcp", "get_navigation",
         {"format": "markdown"}),
        ("openai", {"query": "streaming"}, "https://developers.openai.com/mcp", "search_openai_docs",
         {"query": "streaming"}),
        ("openai", {"page": "https://developers.openai.com/api/docs/guides/streaming-responses"},
         "https://developers.openai.com/mcp", "fetch_openai_doc",
         {"url": "https://developers.openai.com/api/docs/guides/streaming-responses"}),
        ("gemini", {"action": "search", "query": "function calling", "max_results": 99},
         "https://gemini-api-docs-mcp.dev", "gemini_search_docs", {"query": "function calling", "limit": 20}),
        ("google", {"action": "get", "page": "gemini-api-guides/function-calling.md#x"},
         "https://gemini-api-docs-mcp.dev", "gemini_get_doc", {"chunk_id": "gemini-api-guides/function-calling.md#x"}),
        (None, {"action": "list"}, "https://docs.x.ai/api/mcp", "list_doc_pages", {}),
    ]
    for provider, args, url, name, arguments in cases:
        if provider is not None:
            args = {**args, "provider": provider}
        r, seen = _call(tmp_path, monkeypatch, args)
        assert not r.is_error, (provider, r.content)
        assert (seen["url"], seen["name"], seen["arguments"]) == (url, name, arguments), provider


def test_an_unknown_provider_and_googles_missing_index_are_named(tmp_path, monkeypatch):
    """source: live gemini-api-docs-mcp.dev offers search and get only, 2026-11-09 — a list there, or a provider xlii does not know, says so and calls nothing"""
    r, seen = _call(tmp_path, monkeypatch, {"provider": "mistral", "query": "x"})
    assert r.is_error and "xai, anthropic, openai, google" in r.content and seen == {}
    for provider in ("google", "openai"):
        r, seen = _call(tmp_path, monkeypatch, {"provider": provider, "action": "list"})
        assert r.is_error and "search, then get" in r.content and seen == {}
    r, _ = _call(tmp_path, monkeypatch, {"provider": "openai", "action": "get"})
    assert r.is_error and "URL" in r.content


def test_openai_and_google_json_hits_are_condensed_to_title_link_and_snippet(tmp_path, monkeypatch):
    """source: live search_openai_docs and gemini_search_docs answer raw JSON hits, 2026-11-09 — the model gets the title, what get takes, and a snippet"""
    import json

    openai_hits = json.dumps({"hits": [{
        "url": "https://developers.openai.com/api/docs/guides/streaming-responses", "content": None,
        "hierarchy": {"lvl0": "Documentation", "lvl1": "Streaming API responses | OpenAI API", "lvl2": None},
        "_highlightResult": {"hierarchy": {"lvl1": {"value": '<span class="x">Streaming</span>'}}}}]})
    shaped = shape_openai(openai_hits)
    assert shaped.startswith("1. Streaming API responses | OpenAI API")
    assert "https://developers.openai.com/api/docs/guides/streaming-responses" in shaped
    assert "_highlightResult" not in shaped and "<span" not in shaped

    google_hits = json.dumps({"hits": [{
        "chunk_id": "gemini-api-guides/function-calling.md#function-calling",
        "heading": 'Function calling  {% id="function-calling" %}',
        "breadcrumb": 'function-calling.md > Function calling  {% id="function-calling" %}',
        "snippet": "the structure of function calls has changed", "score": 0.04}]})
    shaped = shape_google(google_hits)
    assert "page: gemini-api-guides/function-calling.md#function-calling" in shaped
    assert "{%" not in shaped and "score" not in shaped
    assert shape_openai("not json") == "not json"

    r, _ = _call(tmp_path, monkeypatch, {"provider": "openai", "query": "streaming"}, result=openai_hits)
    assert not r.is_error and r.content.startswith("1. Streaming API responses")
