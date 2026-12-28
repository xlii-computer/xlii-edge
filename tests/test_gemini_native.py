"""google-ecosphere G4 — Gemini as a first-class brain (``gemini_native``).

Every request goes through the adapter over a fake ``generateContent`` /
``streamGenerateContent`` transport, on httpx AND httpx2 (a client of either
may be handed in; CI and the desk once ran different HTTP stacks, #866), so
each test pins the wire bytes. No network: ``XLII_GEMINI_BASE`` stays the
dead loopback port ``tests/conftest.py`` pins, and the fakes answer before
anything would leave. The Gemini API facts pinned here (thought signatures,
``thinkingConfig``, ``usageMetadata``, error bodies) are as the author knew
Google's docs in late 2025 — the first live run verifies them."""

from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import httpx
import httpx2
import pytest

from xlii import chat_backend as CB
from xlii import chat_tiers as CT
from xlii.chat_backend import (
    GIG_PRESETS,
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    OpenAICompatBackend,
    ThinkingReplay,
    add_provider_to_config,
    gig_providers,
    resolve_gig_backend,
    resolve_home_backend,
)
from xlii.gemini_caps import MODEL_CAPS, SKIP_SIGNATURE, known_id, list_rates, model_caps
from xlii.gemini_native import GeminiNativeBackend, api_base, usage_to_openai

LIBS = ("httpx", "httpx2")
_ENV = "GEMINI_G4_TEST_KEY"


def _key() -> str:
    return "".join(("AIza", "G4unit", "TestKey", "0123456789", "abcdefgh"))   # never a literal credential


@pytest.fixture(autouse=True)
def _no_vault(monkeypatch):
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {})
    CB.forget_gig_vault_cache()
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    yield
    CB.forget_gig_vault_cache()


# --------------------------------------------------------------------------- #
#  the fake wire
# --------------------------------------------------------------------------- #

def _sse(*events: dict) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events)


def _event(parts=None, *, finish=None, usage=None, **extra) -> dict:
    cand: dict = {"content": {"role": "model", "parts": parts or []}}
    if finish:
        cand["finishReason"] = finish
    out: dict = {"candidates": [cand], **extra}
    if usage:
        out["usageMetadata"] = usage
    return out


_USAGE = {"promptTokenCount": 120, "candidatesTokenCount": 8, "totalTokenCount": 128}


class _Wire:
    """A fake Gemini endpoint: answers each request with the next reply and
    records what was sent."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.requests: list = []

    def __call__(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        status, body, headers = reply if isinstance(reply, tuple) else (200, reply, {})
        mod = httpx2 if type(request).__module__.startswith("httpx2") else httpx
        if isinstance(body, (dict, list)):
            return mod.Response(status, json=body, headers=headers)
        return mod.Response(status, text=body, headers={"content-type": "text/event-stream", **headers})

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)

    def client(self, lib: str):
        mod = httpx2 if lib == "httpx2" else httpx
        return mod.Client(transport=mod.MockTransport(self))


def _backend(wire: _Wire, lib: str = "httpx", model: str = "gemini-2.5-flash", **kw) -> GeminiNativeBackend:
    b = GeminiNativeBackend(label="gemini", model=model, api_key=_key(),
                            http_client=wire.client(lib), **kw)
    b._sleep = lambda s: None
    return b


def _stream(b, messages=None, **kw) -> list:
    msgs = messages or [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}]
    return list(b.create(messages=msgs, stream=True, **kw))


def _texts(chunks) -> list[str]:
    return [c.choices[0].delta.content for c in chunks
            if c.choices and getattr(c.choices[0].delta, "content", None)]


def _reasoning(chunks) -> list[str]:
    return [c.choices[0].delta.reasoning_content for c in chunks
            if c.choices and getattr(c.choices[0].delta, "reasoning_content", None)]


_TOOLS = [{"type": "function", "function": {
    "name": "read_file", "description": "Read a file.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                   "required": ["path"], "additionalProperties": False}}}]


# --------------------------------------------------------------------------- #
#  the request
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("lib", LIBS)
def test_the_request_maps_system_roles_tools_and_tool_results(lib):
    """source: spec proposals/google-ecosphere.md §5.1 + G4 (system → systemInstruction, roles user/model, functionDeclarations, functionCall / functionResponse parts)"""
    wire = _Wire(_sse(_event([{"text": "done"}], finish="STOP", usage=_USAGE)))
    b = _backend(wire, lib)
    history = [
        {"role": "system", "content": "You are xlii."},
        {"role": "user", "content": "read a.txt and b.txt"},
        {"role": "assistant", "content": "Reading both.", "tool_calls": [
            {"id": "call_a", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}},
            {"id": "xlii_call_bb", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "b.txt"}'}},
        ]},
        CB.tool_message("call_a", "AAA"),
        CB.tool_message("xlii_call_bb", "no such file", is_error=True),
        {"role": "user", "content": "and?"},
    ]
    _stream(b, history, tools=_TOOLS, tool_choice="auto", temperature=0.2,
            extra_headers={"x-grok-conv-id": "c"}, stream_options={"include_usage": True})
    req = wire.requests[0]
    assert str(req.url) == "http://127.0.0.1:9/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
    assert req.headers["x-goog-api-key"] == _key()
    assert _key() not in str(req.url)
    assert "x-grok-conv-id" not in req.headers
    body = wire.body()
    assert body["systemInstruction"] == {"parts": [{"text": "You are xlii."}]}
    assert body["contents"] == [
        {"role": "user", "parts": [{"text": "read a.txt and b.txt"}]},
        {"role": "model", "parts": [
            {"text": "Reading both."},
            {"functionCall": {"name": "read_file", "args": {"path": "a.txt"}, "id": "call_a"}},
            {"functionCall": {"name": "read_file", "args": {"path": "b.txt"}}},   # a made-up id never goes out
        ]},
        {"role": "user", "parts": [
            {"functionResponse": {"name": "read_file", "response": {"output": "AAA"}, "id": "call_a"}},
            {"functionResponse": {"name": "read_file", "response": {"error": "no such file"}}},
            {"text": "and?"},
        ]},
    ]
    assert body["tools"] == [{"functionDeclarations": [{
        "name": "read_file", "description": "Read a file.",
        "parametersJsonSchema": _TOOLS[0]["function"]["parameters"]}]}]
    assert "toolConfig" not in body                    # auto is the API's default
    assert "generationConfig" not in body              # the caller's temperature is dropped; no knobs set


def test_tool_choice_maps_to_function_calling_config():
    """source: spec Gemini API function calling docs (functionCallingConfig mode AUTO / ANY / NONE, allowedFunctionNames)"""
    from xlii.gemini_native import tool_choice_to_gemini

    assert tool_choice_to_gemini("auto") is None
    assert tool_choice_to_gemini("none") == {"mode": "NONE"}
    assert tool_choice_to_gemini("required") == {"mode": "ANY"}
    assert tool_choice_to_gemini({"type": "function", "function": {"name": "read_file"}}) == {
        "mode": "ANY", "allowedFunctionNames": ["read_file"]}


def test_images_go_inline_and_a_remote_image_url_is_refused():
    """source: invariant a content part with no Gemini form is refused by name, never dropped"""
    from xlii.gemini_native import openai_messages_to_gemini

    _sys, contents = openai_messages_to_gemini([{"role": "user", "content": [
        {"type": "text", "text": "what is this"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}])
    assert contents[0]["parts"][1] == {"inlineData": {"mimeType": "image/png", "data": "iVBORw0KGgo="}}
    with pytest.raises(GigError, match="no inline Gemini form"):
        openai_messages_to_gemini([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]}])


def test_only_a_loopback_override_moves_the_host_and_a_remote_http_base_is_refused(monkeypatch):
    """source: spec proposals/google-ecosphere.md §3.1 as built (XLII_GEMINI_BASE is honoured only on a loopback host)"""
    monkeypatch.setenv("XLII_GEMINI_BASE", "http://127.0.0.1:9")
    assert api_base("https://generativelanguage.googleapis.com/v1beta") == "http://127.0.0.1:9/v1beta"
    monkeypatch.setenv("XLII_GEMINI_BASE", "https://evil.example.com")
    assert api_base("https://generativelanguage.googleapis.com/v1beta") == \
        "https://generativelanguage.googleapis.com/v1beta"
    with pytest.raises(GigError, match="in the clear"):
        api_base("http://proxy.example.com/v1beta")


# --------------------------------------------------------------------------- #
#  streaming and the answer
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("lib", LIBS)
def test_a_streamed_answer_arrives_in_chunks_then_finish_then_usage(lib):
    """source: spec proposals/anthropic-parity.md P0 (the chunk shape the loop reads: deltas, a finish_reason chunk, a usage chunk with empty choices)"""
    wire = _Wire(_sse(
        _event([{"text": "Hello "}]),
        _event([{"text": "there."}]),
        _event([], finish="STOP", usage={**_USAGE, "cachedContentTokenCount": 100}),
    ))
    chunks = _stream(_backend(wire, lib))
    assert _texts(chunks) == ["Hello ", "there."]
    assert chunks[-2].choices[0].finish_reason == "stop"
    assert chunks[-1].choices == []
    u = chunks[-1].usage
    assert (u.prompt_tokens, u.completion_tokens, u.prompt_tokens_details.cached_tokens) == (120, 8, 100)


@pytest.mark.parametrize("lib", LIBS)
def test_a_function_call_streams_as_one_indexed_tool_call(lib):
    """source: spec proposals/anthropic-parity.md P0 (tool calls as indexed delta.tool_calls the loop accumulates)"""
    wire = _Wire(_sse(_event([{"functionCall": {"name": "read_file", "args": {"path": "a"}}}],
                             finish="STOP", usage=_USAGE)))
    chunks = _stream(_backend(wire, lib), tools=_TOOLS)
    calls = [c.choices[0].delta.tool_calls[0] for c in chunks
             if c.choices and c.choices[0].delta.tool_calls]
    assert len(calls) == 1
    assert calls[0].index == 0 and calls[0].function.name == "read_file"
    assert json.loads(calls[0].function.arguments) == {"path": "a"}
    assert calls[0].id.startswith("xlii_call_")
    assert chunks[-2].choices[0].finish_reason == "tool_calls"


def test_the_non_streamed_call_answers_one_openai_shaped_response():
    """source: spec proposals/gigwork.md (a worker pass reads resp.choices[0].message and resp.usage)"""
    wire = _Wire(_event([{"text": "worker says hi"}], finish="STOP", usage=_USAGE))
    b = _backend(wire)
    resp = b.create(model="gemini-2.5-flash", messages=[{"role": "user", "content": "hi"}], tools=_TOOLS)
    assert str(wire.requests[0].url).endswith("/models/gemini-2.5-flash:generateContent")
    assert resp.choices[0].message.content == "worker says hi"
    assert resp.choices[0].message.tool_calls is None
    assert resp.choices[0].finish_reason == "stop"
    assert resp.usage.prompt_tokens == 120


def test_a_text_answer_cut_by_the_cap_keeps_its_text_and_says_so():
    """source: spec proposals/anthropic-parity.md P2b-2 (a reply cut off by its token cap says so to the owner on every provider)"""
    wire = _Wire(_sse(_event([{"text": "partial"}], finish="MAX_TOKENS", usage=_USAGE)))
    chunks = _stream(_backend(wire, max_tokens=100))
    assert _texts(chunks) == ["partial"]
    assert chunks[-2].choices[0].finish_reason == "length"
    assert chunks[-2].choices[0].cut_off == "(cut off: max_tokens 100 reached)"
    assert wire.body()["generationConfig"] == {"maxOutputTokens": 100}


@pytest.mark.parametrize("parts,finish,match", [
    ([{"text": "x"}], "SAFETY", "finishReason SAFETY"),
    ([{"functionCall": {"name": "read_file", "args": {}}}], "MAX_TOKENS", "cut a function call short"),
    ([], "MALFORMED_FUNCTION_CALL", "MALFORMED_FUNCTION_CALL"),
    ([{"executableCode": {"code": "print(1)"}}], "STOP", "'executableCode' part"),
    ([{"text": "half"}], None, "before a finishReason"),
])
def test_stops_and_parts_the_loop_cannot_carry_are_refused_by_name(parts, finish, match):
    """source: invariant nothing is dropped silently — a stop or a part the loop cannot carry is a GigError naming it"""
    wire = _Wire(_sse(_event(parts, finish=finish, usage=_USAGE)))
    with pytest.raises(GigError, match=match):
        _stream(_backend(wire), tools=_TOOLS)


def test_a_blocked_prompt_is_named():
    """source: spec Gemini API docs (promptFeedback.blockReason with no candidates)"""
    wire = _Wire(_sse({"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": _USAGE}))
    with pytest.raises(GigError, match="blockReason SAFETY"):
        _stream(_backend(wire))


# --------------------------------------------------------------------------- #
#  thought signatures and thought text
# --------------------------------------------------------------------------- #

_SIG = "c2lnbmF0dXJlLW9uZQ=="


def _signed_round() -> str:
    return _sse(
        _event([{"text": "pondering the files", "thought": True}]),
        _event([{"functionCall": {"name": "read_file", "args": {"path": "a"}}, "thoughtSignature": _SIG}],
               finish="STOP", usage={**_USAGE, "thoughtsTokenCount": 40}),
    )


@pytest.mark.parametrize("lib", LIBS)
def test_thought_signatures_ride_back_across_the_tool_loop_and_thought_text_is_never_shown(lib):
    """source: spec proposals/google-ecosphere.md G4 (keep Gemini's thoughtSignature parts across multi-turn tool calls; never show thought text unless thinking display is on)"""
    wire = _Wire(_signed_round(), _sse(_event([{"text": "a says AAA"}], finish="STOP", usage=_USAGE)))
    b = _backend(wire, lib, model="gemini-3-pro-preview")
    store = ThinkingReplay()
    msgs = [{"role": "user", "content": "read a"}]
    first = list(b.create(messages=list(msgs), tools=_TOOLS, stream=True, thinking_replay=store))
    assert _reasoning(first) == []                               # display off: no thought text
    assert all("pondering" not in (t or "") for t in _texts(first))
    call = next(c.choices[0].delta.tool_calls[0] for c in first
                if c.choices and c.choices[0].delta.tool_calls)
    history = msgs + [
        {"role": "assistant", "content": None, "tool_calls": [{"id": call.id, "type": "function",
                                                                "function": {"name": "read_file",
                                                                             "arguments": call.function.arguments}}]},
        CB.tool_message(call.id, "AAA"),
    ]
    second = list(b.create(messages=history, tools=_TOOLS, stream=True, thinking_replay=store))
    assert _texts(second) == ["a says AAA"]
    model_turn = wire.body(1)["contents"][1]
    assert model_turn == {"role": "model", "parts": [
        {"text": "pondering the files", "thought": True},
        {"functionCall": {"name": "read_file", "args": {"path": "a"}}, "thoughtSignature": _SIG},
    ]}                                                           # the parts Google sent, verbatim
    assert wire.body(1)["contents"][2]["parts"][0]["functionResponse"]["name"] == "read_file"


def test_thought_summaries_stream_as_reasoning_only_when_display_is_summarized():
    """source: spec proposals/google-ecosphere.md §5.1 (includeThoughts) + G4 (thought text shown only with thinking display on)"""
    wire = _Wire(_signed_round())
    chunks = _stream(_backend(wire, thinking_display="summarized"), tools=_TOOLS)
    assert _reasoning(chunks) == ["pondering the files"]
    assert _texts(chunks) == []
    assert wire.body()["generationConfig"]["thinkingConfig"] == {"includeThoughts": True}


def test_a_round_without_kept_signatures_gets_the_skip_value_on_a_model_that_requires_them():
    """source: spec Gemini 3 developer guide (a current-turn function call needs its thought signature; the documented skip value for a rebuilt round) — verify live"""
    from xlii.gemini_native import openai_messages_to_gemini

    history = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "xlii_call_1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
            {"id": "xlii_call_2", "type": "function", "function": {"name": "b", "arguments": "{}"}}]},
        CB.tool_message("xlii_call_1", "1"), CB.tool_message("xlii_call_2", "2"),
    ]
    _s, three = openai_messages_to_gemini(history, replay=ThinkingReplay(), signatures_required=True)
    assert three[1]["parts"][0]["thoughtSignature"] == SKIP_SIGNATURE
    assert "thoughtSignature" not in three[1]["parts"][1]       # the first call of the step only
    _s, two = openai_messages_to_gemini(history, replay=ThinkingReplay(), signatures_required=False)
    assert all("thoughtSignature" not in p for p in two[1]["parts"])


def test_signatures_are_bound_to_the_model_that_wrote_them():
    """source: invariant thinking is bound to the model that wrote it — a request on another brain drops the kept rounds"""
    wire = _Wire(_signed_round(), _sse(_event([{"text": "ok"}], finish="STOP", usage=_USAGE)))
    b = _backend(wire, model="gemini-2.5-flash")
    store = ThinkingReplay()
    first = list(b.create(messages=[{"role": "user", "content": "go"}], tools=_TOOLS,
                          stream=True, thinking_replay=store))
    assert len(store) == 1
    call = next(c.choices[0].delta.tool_calls[0] for c in first
                if c.choices and c.choices[0].delta.tool_calls)
    history = [{"role": "user", "content": "go"},
               {"role": "assistant", "content": None, "tool_calls": [
                   {"id": call.id, "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
               CB.tool_message(call.id, "x")]
    list(b.create(model="gemini-2.5-pro", messages=history, tools=_TOOLS, stream=True,
                  thinking_replay=store))
    sent = wire.body(1)["contents"][1]["parts"]
    assert all("thoughtSignature" not in p for p in sent)       # 2.5 Pro never sees Flash's signature


# --------------------------------------------------------------------------- #
#  errors
# --------------------------------------------------------------------------- #

def _err(code: int, status: str, message: str, details=None) -> dict:
    return {"error": {"code": code, "status": status, "message": message, "details": details or []}}


@pytest.mark.parametrize("lib", LIBS)
@pytest.mark.parametrize("status,body,cls,words", [
    (401, _err(401, "UNAUTHENTICATED", "bad credentials"), GigAuth, "the key was refused (401)"),
    (403, _err(403, "PERMISSION_DENIED", "no access"), GigAuth, "lacks permission (403)"),
    (400, _err(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.",
               [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]),
     GigAuth, "the key was refused (400)"),
    (429, _err(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.", [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}]),
     GigThrottled, "rate limited (429)"),
    (429, _err(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.", [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]),
     GigQuota, "quota spent (429)"),
    (400, _err(400, "INVALID_ARGUMENT", "bad schema"), GigError, "request refused (400)"),
    (404, _err(404, "NOT_FOUND", "models/gemini-9 is not found"), GigError, "not found (404)"),
])
def test_http_errors_map_to_the_typed_gig_errors(lib, status, body, cls, words):
    """source: spec proposals/google-ecosphere.md G4 (map 400/401/403/429/5xx to GigAuth / GigQuota / GigThrottled, failure_class)"""
    wire = _Wire((status, body, {}))
    with pytest.raises(GigError) as got:
        _stream(_backend(wire, lib))
    assert type(got.value) is cls
    assert words in str(got.value)
    if cls is GigThrottled:
        assert got.value.retry_after == 37.0
        assert got.value.failure_class == "throttled"


def test_a_5xx_is_retried_twice_then_named():
    """source: shape"""
    busy = (503, _err(503, "UNAVAILABLE", "The model is overloaded."), {})
    ok = _Wire(busy, busy, _sse(_event([{"text": "fine"}], finish="STOP", usage=_USAGE)))
    assert _texts(_stream(_backend(ok))) == ["fine"]
    down = _Wire(busy, busy, busy)
    with pytest.raises(GigError, match=r"API overloaded \(503\) after 2 retries"):
        _stream(_backend(down))
    assert len(down.requests) == 3


@pytest.mark.parametrize("lib", LIBS)
def test_the_key_is_scrubbed_from_every_error_even_in_pieces(lib):
    """source: spec proposals/google-ecosphere.md G4 (errors carry no key — scrubbed from every message)"""
    key = _key()
    echo = f"API key not valid: {key} (also {key[5:17].upper()} and {key[-9:]})"
    wire = _Wire((400, _err(400, "INVALID_ARGUMENT", echo,
                            [{"reason": "API_KEY_INVALID"}]), {}))
    with pytest.raises(GigAuth) as got:
        _stream(_backend(wire, lib))
    text = str(got.value)
    assert "[secret]" in text
    for i in range(len(key) - 7):
        assert key[i:i + 8].lower() not in text.lower()


def test_an_error_event_mid_stream_is_mapped():
    """source: invariant a failure mid-stream is named, never read as a short answer"""
    wire = _Wire(_sse(_event([{"text": "par"}]),
                      _err(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.")))
    with pytest.raises(GigThrottled, match="mid-stream"):
        _stream(_backend(wire))


def test_dark_refuses_before_anything_is_sent(monkeypatch):
    """source: spec proposals/google-ecosphere.md §1 (outbound calls respect power.assert_live when the house is DARK)"""
    from xlii.power import HouseDark

    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    wire = _Wire()
    b = _backend(wire)
    with pytest.raises(HouseDark):
        b.create(messages=[{"role": "user", "content": "hi"}], stream=True)
    with pytest.raises(HouseDark):
        b.create(messages=[{"role": "user", "content": "hi"}])
    assert wire.requests == []


# --------------------------------------------------------------------------- #
#  the knobs and the caps table
# --------------------------------------------------------------------------- #

def _row(model="gemini-2.5-flash", **kw) -> dict:
    return {"kind": "gemini_native", "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key_env": _ENV, "model": model, **kw}


def _cfg(**rows) -> SimpleNamespace:
    return SimpleNamespace(gigwork={"providers": rows})


@pytest.mark.parametrize("model,knobs,sent", [
    ("gemini-2.5-flash", {"effort": "high"}, {"thinkingBudget": 24_576}),
    ("gemini-2.5-flash", {"effort": "low"}, {"thinkingBudget": 1_024}),
    ("gemini-2.5-pro", {"effort": "high"}, {"thinkingBudget": 32_768}),
    ("gemini-2.5-flash", {"thinking": "off"}, {"thinkingBudget": 0}),
    ("gemini-2.5-flash-lite", {"thinking": "adaptive"}, {"thinkingBudget": -1}),
    ("gemini-3-flash-preview", {"effort": "medium"}, {"thinkingLevel": "medium"}),
    ("gemini-3-pro-preview", {"effort": "low", "thinking_display": "summarized"},
     {"thinkingLevel": "low", "includeThoughts": True}),
])
def test_a_gemini_row_takes_thinking_effort_and_max_tokens_and_sends_them(monkeypatch, model, knobs, sent):
    """source: spec proposals/google-ecosphere.md G4 gate (a Gemini gig/home seat accepts effort = "high" and max_tokens)"""
    monkeypatch.setenv(_ENV, _key())
    cfg = _cfg(gemini=_row(model, max_tokens=4096, temperature=1.0, **knobs))
    b = resolve_gig_backend(cfg, "gemini")
    assert isinstance(b, GeminiNativeBackend)
    wire = _Wire(_sse(_event([{"text": "ok"}], finish="STOP", usage=_USAGE)))
    b.http_client = wire.client("httpx")
    _stream(b)
    gen = wire.body()["generationConfig"]
    assert gen["thinkingConfig"] == sent
    assert gen["maxOutputTokens"] == 4096 and gen["temperature"] == 1.0
    assert b.last_effort == knobs.get("effort")


@pytest.mark.parametrize("model,knobs,words", [
    ("gemini-2.5-pro", {"thinking": "off"}, "thinking: off is refused by gemini-2.5-pro"),
    ("gemini-3-pro-preview", {"thinking": "off"}, "thinking: off is refused by gemini-3-pro-preview"),
    ("gemini-3-pro-preview", {"effort": "medium"}, "effort: medium is refused by gemini-3-pro-preview — it takes low, high"),
    ("gemini-2.5-flash", {"effort": "xhigh"}, "effort: xhigh is refused by gemini-2.5-flash"),
    ("gemini-2.5-flash", {"max_tokens": 70_000}, "over gemini-2.5-flash's output cap of 65,536"),
    ("gemini-2.5-flash", {"thinking": "off", "effort": "low"}, "with thinking: off is refused"),
    ("gemini-2.5-flash", {"effort": "loud"}, "effort must be one of"),
])
def test_a_setting_the_model_does_not_take_is_refused_by_name(monkeypatch, model, knobs, words):
    """source: spec proposals/google-ecosphere.md G4 (keep the refusals precise: a setting the model doesn't support is refused by name)"""
    with pytest.raises(GigError) as got:
        gig_providers(_cfg(gemini=_row(model, **knobs)))
    assert words in str(got.value)
    assert str(got.value).startswith("gigwork.providers.gemini: ")


def test_the_adapter_checks_the_knobs_again_before_sending():
    """source: invariant a refused combination is named in the row parser, the tier table and the adapter, never sent"""
    wire = _Wire()
    b = _backend(wire, model="gemini-3-pro-preview", thinking="off")
    with pytest.raises(GigError, match="not sent"):
        _stream(b)
    assert wire.requests == []


def test_a_tier_row_over_a_gemini_brain_takes_the_knobs(monkeypatch, tmp_path):
    """source: spec proposals/anthropic-parity.md P2b-2 (tier-row knobs, refused by name the way a provider row's are), extended to gemini_native by google-ecosphere G4"""
    cfg = SimpleNamespace(
        gigwork={"providers": {"gemini": _row("gemini-2.5-pro")}},
        brain_tiers={"deep": {"brain": "gig:gemini", "effort": "high", "max_tokens": 60_000},
                     "nope": {"brain": "gig:gemini", "thinking": "off"}},
        home={},
    )
    problems = CT.lint_tiers(cfg)
    assert any(p.startswith("tier nope: thinking: off is refused by gemini-2.5-pro") for p in problems)
    tier = CT.effective_tiers(cfg)["deep"]
    assert tier.knobs() == {"effort": "high", "max_tokens": 60_000}


def test_the_caps_table_matches_known_ids_only():
    """source: spec proposals/anthropic-parity.md P2b-2 (known ids only; a guessed id has no row), mirrored for gemini_caps"""
    assert known_id("gemini-2.5-flash") == "gemini-2.5-flash"
    assert known_id("models/gemini-2.5-flash-001") == "gemini-2.5-flash"
    assert known_id("gemini-2.5-flash-lite") == "gemini-2.5-flash-lite"
    assert known_id("gemini-2.5-flash-image") is None
    assert known_id("gemini-3.5-pro") is None
    for caps in MODEL_CAPS:
        assert caps.output_limit and caps.input_limit and caps.output_per_million > caps.input_per_million
        assert caps.cached_per_million < caps.input_per_million
        assert caps.verify == "verify against live docs"
    assert model_caps("gemini-9-ultra") is None


def test_an_unknown_model_id_is_refused_effort_and_off_rather_than_guessed():
    """source: spec G4 review M2 (an id with no recognisable family: refuse effort and thinking: off by name rather than guess)"""
    wire = _Wire(_sse(_event([{"text": "ok"}], finish="STOP", usage=_USAGE)))
    with pytest.raises(GigError, match="effort is refused for gemini-4-experimental — no caps row"):
        _stream(_backend(wire, model="gemini-4-experimental", effort="xhigh"))
    with pytest.raises(GigError, match="thinking: off is refused for gemini-flash-latest"):
        gig_providers(_cfg(gemini=_row("gemini-flash-latest", thinking="off")))
    assert wire.requests == []
    _stream(_backend(wire, model="gemini-4-experimental", thinking="adaptive", max_tokens=100))
    assert wire.body()["generationConfig"] == {"maxOutputTokens": 100}   # nothing guessed


# --------------------------------------------------------------------------- #
#  the ledger
# --------------------------------------------------------------------------- #

def test_usage_metadata_maps_cached_and_thoughts_onto_the_ledger_fields():
    """source: spec proposals/google-ecosphere.md G4 (usageMetadata promptTokenCount / candidatesTokenCount / cachedContentTokenCount / thoughtsTokenCount into the ledger; cached → cached)"""
    from xlii.agent_stats import CallStats, TurnStats
    from xlii.brain_ledger import totals, turn_lines

    u = usage_to_openai({"promptTokenCount": 1000, "candidatesTokenCount": 50,
                         "cachedContentTokenCount": 800, "thoughtsTokenCount": 150,
                         "totalTokenCount": 1200})
    assert (u.prompt_tokens, u.completion_tokens, u.total_tokens) == (1000, 200, 1200)
    assert u.prompt_tokens_details.cached_tokens == 800 and u.xlii_thoughts_tokens == 150
    call = CallStats(model="gemini-2.5-flash")
    call.absorb_usage(u, "gemini-2.5-flash", {"gemini-2.5-flash": list_rates("gemini-2.5-flash")})
    # 200 fresh at $0.30, 800 cached at $0.03, 200 out (thinking included) at $2.50
    assert call.cost_usd == pytest.approx((200 * 0.30 + 800 * 0.03 + 200 * 2.50) / 1e6)
    stats = TurnStats(orch=call)
    [line] = turn_lines(stats, surface="repl", agent="mojo", brain="gig:gemini", ts=1.0)
    assert (line["in"], line["cached"], line["out"], line["thoughts"]) == (1000, 800, 200, 150)
    assert totals([line], "brain")["gig:gemini"]["thoughts"] == 150
    other = CallStats(model="grok-4.7", prompt_tokens=10, completion_tokens=2)
    [plain] = turn_lines(TurnStats(orch=other), surface="repl", agent="mojo", brain="model:grok-4.7", ts=1.0)
    assert "thoughts" not in plain                                # every other line unchanged


def test_a_home_gemini_turn_streams_and_writes_a_priced_ledger_line(tmp_path, monkeypatch):
    """source: spec proposals/google-ecosphere.md G4 gate (records cached tokens in brain_ledger.py), the home brain on gemini"""
    from tests.test_anthropic_stream import _ledger_lines, _turn_agent

    monkeypatch.setenv(_ENV, _key())
    cfg = SimpleNamespace(home={"provider": "gemini"}, gigwork={"providers": {"gemini": _row()}})
    backend = resolve_home_backend(cfg)
    assert isinstance(backend, GeminiNativeBackend)
    assert backend.pricing == list_rates("gemini-2.5-flash")
    wire = _Wire(_sse(_event([{"text": "Streamed "}]),
                      _event([{"text": "hello."}], finish="STOP",
                             usage={"promptTokenCount": 2000, "candidatesTokenCount": 4,
                                    "cachedContentTokenCount": 1500, "thoughtsTokenCount": 30})))
    backend.http_client = wire.client("httpx2")
    agent, out, tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = backend
    text, _dirty, stats = agent.run_turn("say hello")
    assert tape == ["Streamed ", "hello."]
    assert "/models/gemini-2.5-flash:streamGenerateContent" in str(wire.requests[0].url)
    assert agent.history[-1] == {"role": "assistant", "content": "Streamed hello."}
    assert wire.body()["contents"][-1] == {"role": "user", "parts": [{"text": "say hello"}]}
    [line] = [x for x in _ledger_lines(tmp_path) if x["role"] == "orch"]
    assert (line["in"], line["cached"], line["out"], line["thoughts"]) == (2000, 1500, 34, 30)
    assert line["usd"] == pytest.approx((500 * 0.30 + 1500 * 0.03 + 34 * 2.50) / 1e6, abs=1e-6)


# --------------------------------------------------------------------------- #
#  the preset, back-compat, home and seats
# --------------------------------------------------------------------------- #

def test_the_gemini_preset_is_native_and_an_old_compat_row_keeps_working(monkeypatch):
    """source: owner 2026-10-19 "you dont have gemini as a possible first class provider?" — the preset goes native, a configured compat row is never broken"""
    monkeypatch.setenv("GEMINI_API_KEY", _key())
    assert GIG_PRESETS["gemini"]["kind"] == "gemini_native"
    cfg = SimpleNamespace(gigwork={})
    p = add_provider_to_config(cfg, "gemini", preset="gemini")
    assert (p.kind, p.base_url, p.model) == (
        "gemini_native", "https://generativelanguage.googleapis.com/v1beta", "gemini-3.8-flash")
    assert isinstance(resolve_gig_backend(cfg, "gemini"), GeminiNativeBackend)
    old = SimpleNamespace(gigwork={"providers": {"gemini": {
        "kind": "openai_compat", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key_env": "GEMINI_API_KEY", "model": "gemini-2.5-flash"}}})
    backend = resolve_gig_backend(old, "gemini")
    assert type(backend) is OpenAICompatBackend
    assert backend.base_url == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert backend.pricing is None                               # a compat row bills as it did


def test_setup_with_provider_gemini_makes_a_native_home(tmp_path, monkeypatch):
    """source: spec proposals/google-ecosphere.md G4 (xlii setup --provider gemini produces the native kind; home can be gemini)"""
    import xlii.config as C
    from xlii.cmds.provision.setup import cmd_setup

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("XAI_MANAGEMENT_API_KEY", raising=False)
    monkeypatch.setattr("xlii.cmds.provision.setup._install_companion_persona", lambda console_, **_: "mojo")
    monkeypatch.setattr("xlii.interactive.installed_defaults", lambda: [])
    rc = cmd_setup(argparse.Namespace(provider="gemini", model="", workers=8, expire_days=180,
                                      force=False, journal=""))
    assert rc == 0
    cfg = C.GlobalConfig.load()
    assert cfg.home == {"provider": "gemini"}
    assert cfg.gigwork["providers"]["gemini"]["kind"] == "gemini_native"
    monkeypatch.setenv("GEMINI_API_KEY", _key())
    assert isinstance(resolve_home_backend(cfg), GeminiNativeBackend)


def test_a_seat_hired_on_gemini_speaks_through_the_native_backend(monkeypatch):
    """source: spec proposals/google-ecosphere.md G4 (a seat can hire gemini)"""
    from xlii.roster import Roster, Seat, seat_brain_backend

    monkeypatch.setenv(_ENV, _key())
    roster = Roster(seats={"scribe": Seat(name="scribe", persona="scribe", role="r", brain="gig:gemini")})
    backend = seat_brain_backend("scribe", _cfg(gemini=_row("gemini-2.5-pro")), roster=roster)
    assert isinstance(backend, GeminiNativeBackend) and backend.model == "gemini-2.5-pro"


def test_a_consult_judge_bound_to_a_native_gemini_row_uses_googles_compat_endpoint(monkeypatch):
    """source: invariant a configured provider never breaks — a /consult judge speaks chat completions, so a native row's judge goes to …/v1beta/openai"""
    from xlii import secondary_ai as S

    monkeypatch.setattr(S.GlobalConfig, "load", classmethod(lambda cls, *a, **k: _cfg(gemini=_row())))
    prof = S._profile_from_gig({"kind": "cross_vendor", "gig": "gemini"}, "gemini")
    assert prof["_gig_base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai"


# --------------------------------------------------------------------------- #
#  the harness, the embedder, doctor
# --------------------------------------------------------------------------- #

def test_the_gemini_cli_is_detected_on_path_and_runs_headless(tmp_path, monkeypatch):
    """source: spec proposals/google-ecosphere.md G4 gate (detect_harnesses() discovers gemini on PATH)"""
    from xlii.harness import detect, gemini
    from xlii.harness.brief import HarnessBrief

    fake = tmp_path / "gemini"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    monkeypatch.delenv("XLII_GEMINI_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    rows = {n: (ok, hint) for n, ok, hint in detect.detect_all()}
    assert rows["gemini"] == (True, str(fake))
    spec = detect.HARNESS_SPECS["gemini"]
    assert (spec.binaries, spec.binary_env, spec.tier) == (("gemini",), "XLII_GEMINI_BIN", "cross_org")
    assert detect.resolve_harness("gemini") is gemini

    seen: dict = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["input"] = cmd, kw["input"]
        out = json.dumps({"response": "gemini says hi", "stats": {"models": {"gemini-2.5-pro": {
            "tokens": {"prompt": 30, "candidates": 5, "thoughts": 7, "total": 42}}}}}, indent=2)
        return SimpleNamespace(stdout=out, stderr="", returncode=0)

    monkeypatch.setattr(gemini.subprocess, "run", fake_run)
    result = gemini.run_ask(HarnessBrief(question="is this safe?"), mode="ask")
    assert result.error is None and result.text == "gemini says hi"
    assert (result.tokens_in, result.tokens_out) == (30, 12)
    assert "is this safe?" in seen["input"] and not any("is this safe?" in a for a in seen["cmd"])
    assert "yolo" not in seen["cmd"]                             # an ask run edits nothing
    assert gemini.command("gemini", "m", mode="agent", permission="allow")[-2:] == ["--approval-mode", "yolo"]


def test_the_gemini_embedding_preset_fills_the_memory_block():
    """source: spec proposals/google-ecosphere.md §5.4 (a Gemini embedding preset for memory: base_url, api_key_env, model, dimension)"""
    from xlii.embedder import EmbedderError, embedding_block_from_config, resolve_embedding_block

    block = resolve_embedding_block({"preset": "gemini"})
    assert block == {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                     "api_key_env": "GEMINI_API_KEY", "model": "gemini-embedding-001",
                     "dimension": 3072}
    narrow = resolve_embedding_block({"preset": "gemini", "dimension": 768})
    assert narrow["dimension"] == 768 and narrow["request_dimensions"] == 768
    emb = embedding_block_from_config({"preset": "gemini"})
    assert (emb.model, emb.dimension) == ("gemini-embedding-001", 3072)
    with pytest.raises(EmbedderError, match="presets: bedrock, gemini, openai"):
        resolve_embedding_block({"preset": "voyage"})


def test_doctor_shows_a_native_gemini_row_with_its_caps(monkeypatch):
    """source: spec proposals/google-ecosphere.md G4 (doctor: a configured gemini provider shows like the others, with the model's caps)"""
    from xlii.doctor import _native_caps_note

    native = gig_providers(_cfg(gemini=_row("gemini-2.5-pro")))["gemini"]
    note = _native_caps_note(native)
    assert "1,048,576 in / 65,536 out" in note and "thinking budget 128–32,768" in note
    assert "$1.25/$10 per M" in note and "verify against live docs" in note
    compat = gig_providers(_cfg(g={"kind": "openai_compat", "api_key_env": _ENV, "model": "gemini-2.5-flash",
                                   "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/"}))["g"]
    assert "/gigwork rm g, then /gigwork add gemini --as g" in _native_caps_note(compat)


def test_a_gemini_3_tool_loop_in_the_agent_sends_the_signature_back(tmp_path, monkeypatch):
    """source: spec proposals/google-ecosphere.md G4 (thoughtSignature carried across a multi-turn tool call — the turn loop's own store, never shown)"""
    from tests.test_anthropic_stream import _turn_agent

    (tmp_path / "a.py").write_text("print(1)\n")
    signed = [{"text": "I should read it.", "thought": True},
              {"functionCall": {"name": "read_file", "args": {"path": "a.py"}}, "thoughtSignature": _SIG}]
    wire = _Wire(_sse(_event(signed, finish="STOP", usage=_USAGE)),
                 _sse(_event([{"text": "It prints 1."}], finish="STOP", usage=_USAGE)))
    agent, out, tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = _backend(wire, "httpx2", model="gemini-3-pro-preview")
    agent.run_turn("read a.py")
    assert len(wire.requests) == 2
    contents = wire.body(1)["contents"]
    model_turns = [c for c in contents if c["role"] == "model"]
    assert model_turns[-1]["parts"] == signed                   # verbatim, signature and all
    answer = contents[-1]["parts"][0]["functionResponse"]
    assert answer["name"] == "read_file" and "print(1)" in json.dumps(answer["response"])
    assert "I should read it." not in out.getvalue() and "I should read it." not in "".join(tape)



# --------------------------------------------------------------------------- #
#  the review fold (G4 review, 2026-10-19): each probe a regression
# --------------------------------------------------------------------------- #

def _tools_f():
    return [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}]


def test_a_reused_function_call_id_never_rewrites_an_earlier_round():
    """source: spec G4 review M1 (probe1 §I: Google reuses a functionCall id; an earlier round must keep its own args and signature)"""
    sig1, sig2 = "U0lHMQ==", "U0lHMg=="
    wire = _Wire(
        _sse(_event([{"functionCall": {"id": "fc_0", "name": "f", "args": {"q": 1}}, "thoughtSignature": sig1}], finish="STOP")),
        _sse(_event([{"functionCall": {"id": "fc_0", "name": "f", "args": {"q": 2}}, "thoughtSignature": sig2}], finish="STOP")),
        _sse(_event([{"text": "done"}], finish="STOP")))
    b = _backend(wire, model="gemini-3-pro-preview")
    store = ThinkingReplay()
    h = [{"role": "user", "content": "go"}]
    list(b.create(messages=list(h), stream=True, thinking_replay=store, tools=_tools_f()))
    h += [{"role": "assistant", "content": None, "tool_calls": [
        {"id": "fc_0", "type": "function", "function": {"name": "f", "arguments": '{"q": 1}'}}]},
        CB.tool_message("fc_0", "r1")]
    list(b.create(messages=list(h), stream=True, thinking_replay=store, tools=_tools_f()))
    h += [{"role": "assistant", "content": None, "tool_calls": [
        {"id": "fc_0", "type": "function", "function": {"name": "f", "arguments": '{"q": 2}'}}]},
        CB.tool_message("fc_0", "r2")]
    list(b.create(messages=list(h), stream=True, thinking_replay=store, tools=_tools_f()))
    rounds = [c["parts"][0] for c in wire.body(2)["contents"] if c["role"] == "model"]
    assert rounds == [
        {"functionCall": {"id": "fc_0", "name": "f", "args": {"q": 1}}, "thoughtSignature": sig1},
        {"functionCall": {"id": "fc_0", "name": "f", "args": {"q": 2}}, "thoughtSignature": sig2},
    ]


def test_kept_parts_whose_args_differ_from_the_history_are_not_replayed():
    """source: spec G4 review M1 (args that do not match → the round is rebuilt: no stored parts, the skip value only where signatures are required)"""
    from xlii.gemini_native import openai_messages_to_gemini, round_key

    store = ThinkingReplay()
    store.put(round_key([("fc_0", "f", {"q": 1})]),
              [{"functionCall": {"id": "fc_0", "name": "f", "args": {"q": 1}}, "thoughtSignature": "S"}], "")
    hist = [{"role": "user", "content": "go"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "fc_0", "type": "function", "function": {"name": "f", "arguments": '{"q": 9}'}}]},
            CB.tool_message("fc_0", "r")]
    _s, req = openai_messages_to_gemini(hist, replay=store, signatures_required=True)
    assert req[1]["parts"] == [{"functionCall": {"name": "f", "args": {"q": 9}, "id": "fc_0"},
                                "thoughtSignature": SKIP_SIGNATURE}]
    _s, req = openai_messages_to_gemini(hist, replay=store, signatures_required=False)
    assert req[1]["parts"] == [{"functionCall": {"name": "f", "args": {"q": 9}, "id": "fc_0"}}]


@pytest.mark.parametrize("model,row", [
    ("gemini-2.5-flash-preview-09-2025", "gemini-2.5-flash"),
    ("gemini-2.5-flash-lite-preview-09-2025", "gemini-2.5-flash-lite"),
    ("models/gemini-2.5-pro-latest", "gemini-2.5-pro"),
    ("gemini-3-pro", "gemini-3-pro-preview"),
    ("gemini-3-flash-preview-12-2025", "gemini-3-flash-preview"),
    ("gemini-2.5-flash-image-preview", None),
    ("gemini-2.5-flash-preview-tts", None),
    ("gemini-3-pro-image-preview", None),
    ("gemini-flash-latest", None),
    ("gemini-3.5-pro", None),
])
def test_preview_dated_and_latest_ids_map_to_their_family_row(model, row):
    """source: spec G4 review M2 (probe1 §D: Google's real ids carry preview dates and -latest; flash never matches flash-lite or -image)"""
    assert known_id(model) == row


def test_a_preview_dated_flash_id_gets_a_thinking_budget_not_a_level():
    """source: spec G4 review M2 (probe1 §D: gemini-2.5-flash-preview-09-2025 was sent thinkingLevel)"""
    for knobs, sent in (({"effort": "high"}, {"thinkingBudget": 24_576}), ({"thinking": "off"}, {"thinkingBudget": 0})):
        wire = _Wire(_sse(_event([{"text": "ok"}], finish="STOP")))
        _stream(_backend(wire, model="gemini-2.5-flash-preview-09-2025", **knobs))
        assert wire.body()["generationConfig"]["thinkingConfig"] == sent


@pytest.mark.parametrize("override", ["http://[::1", "http://localhost:99999", "http://localhost:abc",
                                      "http://127.0.0.1\t.evil.com", "http://local\nhost.evil.com"])
def test_a_malformed_base_override_falls_back_to_googles_host(monkeypatch, override):
    """source: spec G4 review L1 (probe1 §A: 'http://[::1' raised UnboundLocalError)"""
    monkeypatch.setenv("XLII_GEMINI_BASE", override)
    assert api_base("https://generativelanguage.googleapis.com/v1beta") == \
        "https://generativelanguage.googleapis.com/v1beta"


@pytest.mark.parametrize("lib", LIBS)
def test_a_broken_body_after_200_on_the_non_streamed_call_is_a_gig_error(lib):
    """source: spec G4 review L3 (probe3 §J: a raw httpx error leaked from create())"""
    mod = httpx2 if lib == "httpx2" else httpx

    class Boom(mod.SyncByteStream):
        def __iter__(self):
            yield b'{"candidates": ['
            raise mod.ReadError("connection reset")

    b = GeminiNativeBackend(label="g", model="gemini-2.5-flash", api_key=_key(),
                            http_client=mod.Client(transport=mod.MockTransport(
                                lambda req: mod.Response(200, stream=Boom()))))
    with pytest.raises(GigError, match="the answer broke"):
        b.create(messages=[{"role": "user", "content": "hi"}])


@pytest.mark.parametrize("lib", LIBS)
@pytest.mark.parametrize("err", ["ReadTimeout", "RemoteProtocolError", "ReadError"])
def test_a_failure_after_the_request_may_have_reached_google_is_sent_once(lib, err):
    """source: spec G4 review L4 (probe1 §F: retries after a read timeout can double-bill; a paid request is sent once, the #866 rule)"""
    mod = httpx2 if lib == "httpx2" else httpx
    sent: list = []

    def handler(req):
        sent.append(req)
        raise getattr(mod, err)("gone", request=req)

    b = GeminiNativeBackend(label="g", model="gemini-2.5-flash", api_key=_key(),
                            http_client=mod.Client(transport=mod.MockTransport(handler)))
    b._sleep = lambda s: None
    with pytest.raises(GigError, match="not retried"):
        b.create(messages=[{"role": "user", "content": "hi"}])
    assert len(sent) == 1


@pytest.mark.parametrize("lib", LIBS)
def test_a_connect_phase_failure_is_retried(lib):
    """source: spec G4 review L4 (connect-phase failures — nothing reached Google — are still retried)"""
    mod = httpx2 if lib == "httpx2" else httpx
    sent: list = []

    def handler(req):
        sent.append(req)
        if len(sent) < 3:
            raise mod.ConnectError("refused", request=req)
        return mod.Response(200, json=_event([{"text": "ok"}], finish="STOP"))

    b = GeminiNativeBackend(label="g", model="gemini-2.5-flash", api_key=_key(),
                            http_client=mod.Client(transport=mod.MockTransport(handler)))
    b._sleep = lambda s: None
    assert b.create(messages=[{"role": "user", "content": "hi"}]).choices[0].message.content == "ok"
    assert len(sent) == 3


def test_the_scrub_covers_the_keys_base64_like_the_sandbox_card():
    """source: spec G4 review L5 (probe3 §K: reuse the gemini-sandbox scrub — 8-gram windows in any case plus base64 standard and URL-safe at every alignment)"""
    import base64

    from xlii.gemini_native import scrub

    key = _key()
    for pad in (b"", b"x", b"xy"):
        for enc in (base64.b64encode, base64.urlsafe_b64encode):
            echo = enc(pad + key.encode()).decode()
            out = scrub(f"echo {echo} end", key)
            assert "[secret]" in out
            core = enc(pad + key.encode()).decode().rstrip("=")[4:-4]
            for i in range(len(core) - 7):
                assert core[i:i + 8].lower() not in out.lower()
    from xlii.instrument_scripts import gemini_sandbox as gs
    from xlii.key_scrub import scrub as shared

    gs._SECRETS[:] = [key]
    try:
        assert gs.scrub(f"k={key}") == shared(f"k={key}", [key]) == "k=[secret]"
    finally:
        gs._SECRETS[:] = []


def test_re_adding_a_preset_keeps_the_existing_row_and_a_native_kind_on_a_compat_base_is_refused():
    """source: spec G4 review L6 (probe3 §L: /gigwork add gemini over a compat row made a native row on the compat URL and dropped its temperature)"""
    cfg = SimpleNamespace(gigwork={"providers": {"gemini": {
        "kind": "openai_compat", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key_env": "GEMINI_API_KEY", "model": "gemini-2.5-flash", "temperature": 0.3}}})
    p = add_provider_to_config(cfg, "gemini", preset="gemini", model="gemini-2.5-pro")
    assert (p.kind, p.base_url, p.temperature, p.model) == (
        "openai_compat", "https://generativelanguage.googleapis.com/v1beta/openai/", 0.3, "gemini-2.5-pro")
    fresh = SimpleNamespace(gigwork={})
    with pytest.raises(GigError, match=r"/gigwork rm gem, then /gigwork add gemini"):
        add_provider_to_config(fresh, "gem", preset="gemini",
                               base_url="https://generativelanguage.googleapis.com/v1beta/openai/")
    with pytest.raises(GigError, match="kind gemini_native on Google's OpenAI-compatible base URL"):
        gig_providers(_cfg(g=_row(base_url="https://generativelanguage.googleapis.com/v1beta/openai")))


@pytest.mark.parametrize("message", [
    "You exceeded your current quota, please check your plan and billing details.",
    "Resource has been exhausted (e.g. check quota).",
])
def test_a_429_without_quota_ids_is_throttled_not_spent(message):
    """source: spec G4 review L7 (probe1 §G: with no quota ids a 429 is throttled — retry later fails safe; quota-spent stops a seat for the day)"""
    wire = _Wire((429, _err(429, "RESOURCE_EXHAUSTED", message), {}))
    with pytest.raises(GigThrottled):
        _stream(_backend(wire))
    spent = _Wire((429, _err(429, "RESOURCE_EXHAUSTED", "Daily limit reached for this model."), {}))
    with pytest.raises(GigQuota):
        _stream(_backend(spent))


def test_the_harness_names_the_sandbox_when_yolo_fails_for_want_of_one(monkeypatch, tmp_path):
    """source: spec G4 review L8 (the gemini CLI's yolo mode may want docker or podman for its sandbox; the refusal says so)"""
    from xlii.harness import gemini
    from xlii.harness.brief import HarnessBrief

    monkeypatch.setattr(gemini, "resolve_gemini_cli", lambda: "/fake/gemini")
    monkeypatch.setattr(gemini.subprocess, "run", lambda cmd, **kw: SimpleNamespace(
        stdout="", stderr="Sandbox image not found and docker is not installed", returncode=1))
    result = gemini.run_ask(HarnessBrief(question="fix it"), mode="agent", permission="allow")
    assert "docker or podman" in result.error and "xlii does not turn it off" in result.error


def test_a_system_message_mid_history_joins_the_system_instruction():
    """source: shape (probe1 §E: Gemini has one systemInstruction; a later system message is hoisted into it, in order)"""
    from xlii.gemini_native import openai_messages_to_gemini

    system, contents = openai_messages_to_gemini([
        {"role": "system", "content": "RAIL"}, {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"}, {"role": "system", "content": "NOTE"},
        {"role": "user", "content": "u2"}])
    assert system == ["RAIL", "NOTE"]
    assert [c["role"] for c in contents] == ["user", "model", "user"]


def test_a_history_whose_front_was_trimmed_starts_on_a_user_turn():
    """source: invariant a trimmed front never sends a dangling model turn or a nameless functionResponse (probe1 §H)"""
    from xlii.gemini_native import openai_messages_to_gemini

    _s, contents = openai_messages_to_gemini([
        {"role": "system", "content": "S"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]},
        CB.tool_message("c1", "R"), {"role": "user", "content": "next"}])
    assert contents[0]["role"] == "user"
    assert all("functionResponse" not in p or p["functionResponse"]["name"] for c in contents for p in c["parts"])


def test_every_stock_tool_name_is_a_legal_gemini_function_name():
    """source: invariant every stock tool name matches Gemini's function-name rule (probe2: [a-zA-Z_][a-zA-Z0-9_.:-]{0,63})"""
    import re

    from xlii.gemini_native import openai_tools_to_gemini
    from xlii.tool_schemas import tool_schemas

    schemas = tool_schemas()
    decls = openai_tools_to_gemini(schemas)
    assert len(decls) == len(schemas)
    legal = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.:-]{0,63}$")
    assert [d["name"] for d in decls if not legal.match(d["name"])] == []


def test_a_narrower_preset_width_is_asked_for_with_dimensions(monkeypatch):
    """source: spec G4 review L2 (a dimension override on a preset is sent as dimensions=, never silently ignored)"""
    from xlii.embedder import embedding_block_from_config

    sent: dict = {}

    class _Emb:
        def create(self, **kw):
            sent.update(kw)
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.0] * 768)])

    emb = embedding_block_from_config({"preset": "gemini", "dimension": 768})
    emb._client = SimpleNamespace(embeddings=_Emb())
    assert emb.embed(["a"]) == [[0.0] * 768]
    assert sent["dimensions"] == 768 and sent["model"] == "gemini-embedding-001"
    full = embedding_block_from_config({"preset": "gemini"})
    full._client = SimpleNamespace(embeddings=SimpleNamespace(
        create=lambda **kw: sent.clear() or sent.update(kw) or SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.0] * 3072)])))
    full.embed(["a"])
    assert "dimensions" not in sent
