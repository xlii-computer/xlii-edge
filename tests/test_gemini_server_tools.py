"""web_search / code_execute on a Gemini brain run on Google's server tools
(google_search / code_execution); x_search is refused by name; judges bound to
gemini_native speak through GeminiNativeBackend."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import httpx
import httpx2
import pytest

from xlii import gemini_server_tools as gst
from xlii.chat_backend import GigError
from xlii.gemini_native import GeminiNativeBackend

LIBS = ("httpx", "httpx2")


def _key() -> str:
    return "".join(("AIza", "SrvTl", "TestKey", "0123456789", "abcdefgh"))


@pytest.fixture(autouse=True)
def _live_house(monkeypatch):
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)


class _Wire:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.requests: list = []

    def __call__(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        status, body, headers = reply if isinstance(reply, tuple) else (200, reply, {})
        mod = httpx2 if type(request).__module__.startswith("httpx2") else httpx
        return mod.Response(status, json=body, headers=headers)

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)

    def client(self, lib: str = "httpx"):
        mod = httpx2 if lib == "httpx2" else httpx
        return mod.Client(transport=mod.MockTransport(self))


def _backend(wire: _Wire, lib: str = "httpx", model: str = "gemini-2.5-flash") -> GeminiNativeBackend:
    b = GeminiNativeBackend(label="gemini", model=model, api_key=_key(), http_client=wire.client(lib))
    b._sleep = lambda s: None
    return b


@pytest.mark.parametrize("lib", LIBS)
def test_web_search_runs_google_search_and_extracts_sources(lib):
    """source: spec proposals/antigravity-google-parity.md (web_search on a Gemini brain routes to google_search grounding and extracts sources)"""
    payload = {
        "candidates": [{
            "content": {
                "role": "model",
                "parts": [
                    {"text": "hidden thought", "thought": True},
                    {"text": "Lisbon had 14mm of rain today."},
                ],
            },
            "finishReason": "STOP",
            "groundingMetadata": {
                "webSearchQueries": ["weather lisbon today"],
                "groundingChunks": [
                    {"web": {"uri": "https://ipma.pt/lisboa", "title": "IPMA Lisboa"}},
                    {"web": {"uri": "https://ipma.pt/lisboa", "title": "Duplicate URI"}},
                    {"web": {"uri": "https://meteo.example/rain", "title": "Meteo"}},
                ],
            },
        }],
        "usageMetadata": {"promptTokenCount": 42, "candidatesTokenCount": 15, "thoughtsTokenCount": 5},
    }
    wire = _Wire(payload)
    recorded: list[tuple[str, int, int]] = []
    sink = NS(record_server_usage=lambda m, i, o: recorded.append((m, i, o)))

    text, sources = gst.web_search_with_sources(
        _backend(wire, lib),
        "weather lisbon",
        allowed_domains=["ipma.pt"],
        excluded_domains=["spam.example"],
        sink=sink,
    )
    assert text.startswith("Lisbon had 14mm of rain today.")
    assert "hidden thought" not in text
    assert "- IPMA Lisboa — https://ipma.pt/lisboa" in text
    assert "- Meteo — https://meteo.example/rain" in text
    assert sources == [
        {"title": "IPMA Lisboa", "uri": "https://ipma.pt/lisboa"},
        {"title": "Meteo", "uri": "https://meteo.example/rain"},
    ]
    assert recorded == [("gemini-2.5-flash", 42, 20)]
    sent = wire.body()
    assert sent["tools"] == [{"google_search": {}}]
    prompt_text = sent["contents"][0]["parts"][0]["text"]
    assert "only from domains: ipma.pt" in prompt_text
    assert "excluding domains: spam.example" in prompt_text


@pytest.mark.parametrize("lib", LIBS)
def test_code_execute_runs_gemini_sandbox_and_formats_output(lib):
    """source: spec proposals/antigravity-google-parity.md (code_execute on a Gemini brain routes to Gemini's code_execution sandbox)"""
    payload = {
        "candidates": [{
            "content": {
                "role": "model",
                "parts": [
                    {"text": "thinking about math", "thought": True},
                    {"executableCode": {"language": "PYTHON", "code": "print(6 * 7)"}},
                    {"codeExecutionResult": {"outcome": "OUTCOME_OK", "output": "42\n"}},
                    {"text": "6 times 7 is 42."},
                ],
            },
            "finishReason": "STOP",
        }],
        "usageMetadata": {"promptTokenCount": 25, "candidatesTokenCount": 18},
    }
    wire = _Wire(payload)
    recorded: list[tuple[str, int, int]] = []
    sink = NS(record_server_usage=lambda m, i, o: recorded.append((m, i, o)))

    out = gst.code_execute(_backend(wire, lib), "compute 6 * 7", sink=sink)
    assert "code:\nprint(6 * 7)" in out
    assert "stdout:\n42" in out
    assert "outcome: OUTCOME_OK" in out
    assert "6 times 7 is 42." in out
    assert "thinking about math" not in out
    assert recorded == [("gemini-2.5-flash", 25, 18)]
    assert wire.body()["tools"] == [{"code_execution": {}}]


def test_blocked_prompt_raises_named_error():
    """source: invariant a blocked server-tool prompt raises a named GigError rather than returning empty text"""
    wire = _Wire({"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(GigError, match="blockReason SAFETY"):
        gst.web_search(_backend(wire), "blocked query")


def _ctx(brain):
    return NS(
        brain=brain,
        clients=None,
        cfg=NS(),
        record_server_usage=lambda *a: None,
        tool_output_cap=None,
    )


def test_tool_handlers_route_gemini_brain_and_attach_sources(monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (t_web_search and t_code_execute dispatch to gemini_server_tools and populate ToolResult.sources)"""
    from xlii.tool_handlers import web

    monkeypatch.setattr(web, "_cap_output", lambda ctx, text: text)
    payload = {
        "candidates": [{
            "content": {"role": "model", "parts": [{"text": "Grounded answer."}]},
            "finishReason": "STOP",
            "groundingMetadata": {
                "groundingChunks": [{"web": {"uri": "https://a.example/doc", "title": "Doc A"}}],
            },
        }],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
    }
    b = _backend(_Wire(payload))
    res = web.t_web_search(_ctx(b), {"query": "test query"})
    assert not res.is_error
    assert res.content.startswith("Grounded answer.")
    assert res.sources == [{"title": "Doc A", "uri": "https://a.example/doc"}]

    code_payload = {
        "candidates": [{
            "content": {
                "role": "model",
                "parts": [
                    {"codeExecutionResult": {"outcome": "OUTCOME_OK", "output": "99\n"}},
                    {"text": "Result is 99."},
                ],
            },
            "finishReason": "STOP",
        }],
    }
    b_code = _backend(_Wire(code_payload))
    res_code = web.t_code_execute(_ctx(b_code), {"task": "print 99"})
    assert not res_code.is_error
    assert "stdout:\n99" in res_code.content


def test_x_search_on_a_gemini_brain_is_refused_by_name():
    """source: invariant x_search on a Gemini brain returns a named refusal explaining X is xAI-only"""
    from xlii.tool_handlers import web

    b = _backend(_Wire())
    res = web.t_x_search(_ctx(b), {"query": "latest posts"})
    assert res.is_error
    assert "search on X is an xAI server tool" in res.content
    assert "Gemini" in res.content


def test_gemini_native_backend_advertises_web_search_and_code_execute_not_x_search():
    """source: spec proposals/antigravity-google-parity.md (GeminiNativeBackend.allows_tool allows web_search and code_execute, refuses x_search)"""
    b = _backend(_Wire())
    assert b.allows_tool("web_search")
    assert b.allows_tool("code_execute")
    assert not b.allows_tool("x_search")
    assert b.allows_tool("search_project")


def test_a_judge_bound_to_a_native_gemini_row_speaks_through_the_backend(monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (a judge bound to gemini_native speaks through resolve_gig_backend, not the compat HTTP path)"""
    from xlii import secondary_ai
    from xlii.chat_backend import add_provider_to_config
    from xlii.config import GlobalConfig

    cfg = GlobalConfig()
    add_provider_to_config(cfg, "gemini", preset="gemini")
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setenv("GEMINI_API_KEY", _key())
    seen: dict = {}

    class _Backend:
        model = "gemini-3.8-flash"

        def create(self, **kw):
            seen.update(kw)
            return NS(
                choices=[NS(message=NS(content="PASS — verified on Gemini native"))],
                usage=NS(prompt_tokens=1000, completion_tokens=100),
            )

    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda cfg, name: _Backend())

    def no_http(*a, **k):
        raise AssertionError("a native Gemini judge must not take the compat HTTP path")

    monkeypatch.setattr(secondary_ai.urllib.request, "urlopen", no_http)
    out = secondary_ai.query_verdict("check this diff", profile={"gig": "gemini"}, mode="verify")
    assert out.text == "PASS — verified on Gemini native"
    assert out.provider == "gigwork[gemini]"
    assert seen["messages"][0]["role"] == "system" and seen["messages"][-1]["content"] == "check this diff"
    assert (out.prompt_tokens, out.completion_tokens) == (1000, 100)
    from xlii.gemini_caps import list_rates
    rates = list_rates("gemini-3.8-flash")    # the preset's model, priced on today's list (it steps 2027-01-01)
    assert out.cost_usd == pytest.approx((1000 * rates["input_per_million"] + 100 * rates["output_per_million"]) / 1e6)
