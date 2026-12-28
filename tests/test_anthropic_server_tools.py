"""web_search / code_execute on an Anthropic brain run on Anthropic's server
tools; x_search is refused by name (proposals/anthropic-parity.md P3)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from xlii import anthropic_server_tools as ast


class _Client:
    def __init__(self, *responses):
        self.calls, self._responses = [], list(responses)
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self._responses.pop(0)


class AnthropicNativeBackend:      # the class name is what is_anthropic reads
    def __init__(self, client, model="claude-sonnet-5"):
        self.client, self.model = client, model


def _resp(*blocks, stop="end_turn"):
    return NS(content=list(blocks), stop_reason=stop, usage=NS(input_tokens=10, output_tokens=5))


SEARCH_HIT = NS(type="web_search_tool_result", content=[
    NS(type="web_search_result", url="https://a.example/1", title="A"),
    NS(type="web_search_result", url="https://b.example/2", title="B"),
])


def test_web_search_returns_the_answer_and_its_sources():
    """source: spec proposals/anthropic-parity.md P3 gate (web_search from a seat on an Anthropic brain returns results in the same tool-result shape the loop reads today)"""
    client = _Client(_resp(NS(type="server_tool_use", name="web_search"), SEARCH_HIT,
                           NS(type="text", text="It rained in Lisbon.")))
    out = ast.web_search(AnthropicNativeBackend(client), "weather lisbon")
    assert out.startswith("It rained in Lisbon.")
    assert "Sources:\n- https://a.example/1\n- https://b.example/2" in out
    [call] = client.calls
    assert call["tools"] == [{"type": "web_search_20260209", "name": "web_search", "max_uses": 5}]
    assert call["model"] == "claude-sonnet-5"


def test_an_older_model_gets_the_basic_search_tool():
    """source: shape"""
    assert ast.web_search_type("claude-haiku-4-5") == "web_search_20250305"
    assert ast.web_search_type("claude-opus-4-8") == "web_search_20260209"


def test_a_server_tool_error_is_named_not_swallowed():
    """source: invariant a server-tool error arrives as a result block with an error object (HTTP 200) and is raised by its error_code"""
    err = NS(type="web_search_tool_result", content=NS(type="web_search_tool_result_error",
                                                       error_code="max_uses_exceeded"))
    with pytest.raises(Exception, match="max_uses_exceeded"):
        ast.web_search(AnthropicNativeBackend(_Client(_resp(err))), "q")


def test_pause_turn_is_resent_until_the_server_finishes():
    """source: invariant a pause_turn from the server tool loop is resent with the paused content, bounded by MAX_PAUSES"""
    client = _Client(_resp(NS(type="server_tool_use", name="web_search"), stop="pause_turn"),
                     _resp(SEARCH_HIT, NS(type="text", text="done")))
    assert ast.web_search(AnthropicNativeBackend(client), "q").startswith("done")
    assert client.calls[1]["messages"][-1]["role"] == "assistant"


def test_code_execute_reports_each_run_verbatim():
    """source: spec proposals/anthropic-parity.md P3 (the xAI server tools map inside to Anthropic's code execution)"""
    run = NS(type="bash_code_execution_tool_result",
             content=NS(stdout="4\n", stderr="", return_code=0))
    client = _Client(_resp(run, NS(type="text", text="2+2 is 4.")))
    out = ast.code_execute(AnthropicNativeBackend(client), "add 2 and 2")
    assert out == "stdout:\n4\n\nreturn code: 0\n\n2+2 is 4."
    assert client.calls[0]["tools"] == [{"type": "code_execution_20260521", "name": "code_execution"}]


def _ctx(brain):
    return NS(brain=brain, clients=None, cfg=NS(), record_server_usage=lambda *a: None,
              tool_output_cap=None)


def test_the_handlers_route_by_the_turns_brain(monkeypatch):
    """source: spec proposals/anthropic-parity.md P3 gate (web_search from a seat on an Anthropic brain returns results)"""
    from xlii.tool_handlers import web

    monkeypatch.setattr(web, "_cap_output", lambda ctx, text: text)
    client = _Client(_resp(SEARCH_HIT, NS(type="text", text="answer")))
    res = web.t_web_search(_ctx(AnthropicNativeBackend(client)), {"query": "q"})
    assert not res.is_error and res.content.startswith("answer")

    monkeypatch.setattr("xlii.server_tools.web_search", lambda clients, cfg, q, sink=None, **k: "xai said")
    assert web.t_web_search(_ctx(None), {"query": "q"}).content == "xai said"


def test_x_search_on_an_anthropic_brain_is_refused_by_name():
    """source: spec proposals/anthropic-parity.md P3 gate (a request for an unmapped tool returns the named refusal)"""
    from xlii.tool_handlers import web

    res = web.t_x_search(_ctx(AnthropicNativeBackend(_Client())), {"query": "q"})
    assert res.is_error and "search on X is an xAI server tool" in res.content


def test_the_anthropic_backend_advertises_web_search_and_code_execute_not_x_search():
    """source: spec proposals/anthropic-parity.md P3 (an Anthropic backend gets its own capability set, not the gig set)"""
    pytest.importorskip("anthropic")
    from xlii.anthropic_native import AnthropicNativeBackend as Real

    b = Real.__new__(Real)
    assert b.allows_tool("web_search") and b.allows_tool("code_execute")
    assert not b.allows_tool("x_search")
    assert b.allows_tool("search_project")


def test_a_judge_bound_to_a_native_anthropic_row_speaks_through_the_backend(monkeypatch):
    """source: spec proposals/anthropic-parity.md P4 (judges move behind the same seam writers use, so a swarm can run judges on Anthropic)"""
    from xlii import secondary_ai
    from xlii.chat_backend import add_provider_to_config
    from xlii.config import GlobalConfig

    cfg = GlobalConfig()
    add_provider_to_config(cfg, "anthropic", preset="anthropic",
                           base_url="https://api.anthropic.com/v1")
    cfg.gigwork["providers"]["anthropic"]["kind"] = "anthropic_native"
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    seen = {}

    class _Backend:
        model = "claude-sonnet-5"

        def create(self, **kw):
            seen.update(kw)
            return NS(choices=[NS(message=NS(content="PASS — tests cover it"))],
                      usage=NS(prompt_tokens=120, completion_tokens=8))

    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda cfg, name: _Backend())

    def no_http(*a, **k):
        raise AssertionError("a native judge must not take the compat HTTP path")

    monkeypatch.setattr(secondary_ai.urllib.request, "urlopen", no_http)
    out = secondary_ai.query_verdict("brief", profile={"gig": "anthropic"}, mode="verify")
    assert out.text == "PASS — tests cover it" and out.provider == "gigwork[anthropic]"
    assert seen["messages"][0]["role"] == "system" and seen["messages"][-1]["content"] == "brief"
    assert (out.prompt_tokens, out.completion_tokens) == (120, 8)
