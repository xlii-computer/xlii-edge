"""Tests for Amazon Ergo & AWS Bedrock integration (proposals/bedrock-ecosphere.md B0–B2)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from xlii.agent_stats import CallStats
from xlii.bedrock_caps import (
    extract_region,
    is_valid_region,
    knob_problem,
    list_rates,
    mantle_base_url,
    model_caps,
    normalize_model_id,
    runtime_base_url,
)
from xlii.bedrock_native import (
    BedrockNativeBackend,
    EventStreamDecoder,
    EventStreamError,
    api_base,
    encode_eventstream_frame,
    openai_messages_to_bedrock,
    openai_tools_to_bedrock,
    usage_to_openai,
)
from xlii.chat_backend import (
    GIG_PRESETS,
    PRESET_FORMS,
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    ThinkingReplay,
    add_provider_to_config,
    gig_providers,
    resolve_gig_backend,
    tool_message,
)


def _cfg(**extra) -> SimpleNamespace:
    base = {"gigwork": {}, "home": {}, "pricing": {}, "key_pairs": lambda: []}
    base.update(extra)
    return SimpleNamespace(**base)


def _event(event_type: str, payload: dict) -> bytes:
    return encode_eventstream_frame(
        {":message-type": "event", ":event-type": event_type, ":content-type": "application/json"},
        json.dumps(payload).encode("utf-8"),
    )


# --------------------------------------------------------------------------- #
#  B0: Preset, regional URLs, vision, context windows, Kiro ACP harness
# --------------------------------------------------------------------------- #


def test_bedrock_preset_defaults_and_region_routing():
    """source: spec proposals/bedrock-ecosphere.md B0"""
    assert "bedrock" in GIG_PRESETS
    assert GIG_PRESETS["bedrock"]["kind"] == "bedrock_native"
    assert GIG_PRESETS["bedrock"]["api_key_env"] == "AWS_BEARER_TOKEN_BEDROCK"
    assert GIG_PRESETS["bedrock"]["model"] == "global.amazon.ergo-1.0"
    assert "bedrock" in PRESET_FORMS

    cfg = _cfg()
    native = add_provider_to_config(cfg, "bedrock", preset="bedrock", region="us-west-2")
    assert native.kind == "bedrock_native"
    assert native.base_url == "https://bedrock-runtime.us-west-2.amazonaws.com"
    assert native.cache_effective is True

    compat = add_provider_to_config(cfg, "bedrock-mantle", preset="bedrock", form="compat", region="eu-west-1")
    assert compat.kind == "openai_compat"
    assert compat.base_url == "https://bedrock-mantle.eu-west-1.api.aws/v1"

    with pytest.raises(GigError, match="invalid AWS region"):
        add_provider_to_config(cfg, "bad-reg", preset="bedrock", region="not_a_region")

    with pytest.raises(GigError, match="--region is for Amazon Bedrock rows only"):
        add_provider_to_config(cfg, "openai", preset="openai", region="us-east-1")


def test_bedrock_native_refuses_mantle_compat_url():
    """source: invariant bedrock_native never silently targets Mantle OpenAI-compat URL"""
    cfg = _cfg(
        gigwork={
            "providers": {
                "bedrock": {
                    "kind": "bedrock_native",
                    "base_url": "https://bedrock-mantle.us-east-1.api.aws/v1",
                    "api_key_env": "AWS_BEARER_TOKEN_BEDROCK",
                    "model": "global.amazon.ergo-1.0",
                }
            }
        }
    )
    with pytest.raises(GigError, match="bedrock-runtime"):
        gig_providers(cfg)


def test_vision_and_context_windows_for_ergo_and_nova():
    """source: spec proposals/bedrock-ecosphere.md B0"""
    from xlii.multimodal import model_supports_vision
    from xlii.session_meter import context_window

    assert model_supports_vision("global.amazon.ergo-1.0") is False
    assert model_supports_vision("amazon.ergo-1.0") is False
    assert model_supports_vision("amazon.nova-micro-v1:0") is False
    assert model_supports_vision("us.amazon.nova-pro-v1:0") is True
    assert model_supports_vision("us.amazon.nova-lite-v1:0") is True
    assert model_supports_vision("us.amazon.nova-premier-v1:0") is True
    assert model_supports_vision("us.anthropic.claude-sonnet-4-6-v1:0") is True
    assert model_supports_vision("us.meta.llama4-maverick-17b-instruct-v1:0") is True

    assert context_window("global.amazon.ergo-1.0") == 1_048_576
    assert context_window("us.amazon.nova-premier-v1:0") == 1_000_000
    assert context_window("us.amazon.nova-pro-v1:0") == 300_000
    assert context_window("amazon.nova-micro-v1:0") == 128_000


def test_kiro_cli_acp_harness_registered(tmp_path, monkeypatch):
    """source: spec proposals/bedrock-ecosphere.md B0"""
    from xlii.coding_router import SEED_ORDER
    from xlii.harness.acp_session import ACP_HARNESSES, ACP_PROFILES, resolve_acp_argv
    from xlii.harness.detect import HARNESS_SPECS
    from xlii.tool_schemas import conductor_tool_schemas

    assert "kiro" in HARNESS_SPECS
    assert "kiro" in ACP_HARNESSES
    assert ACP_PROFILES["kiro"].argv_suffix == ("acp",)
    assert "kiro" in SEED_ORDER
    delegate_schema = next(s for s in conductor_tool_schemas() if s["function"]["name"] == "delegate_harness")
    enum_vals = delegate_schema["function"]["parameters"]["properties"]["harness"]["enum"]
    assert "kiro" in enum_vals

    fake_bin = tmp_path / "kiro-cli"
    fake_bin.write_text("#!/bin/sh\n")
    monkeypatch.setenv("XLII_KIRO_BIN", str(fake_bin))
    assert resolve_acp_argv("kiro") == [str(fake_bin), "acp"]


# --------------------------------------------------------------------------- #
#  B1: bedrock_caps + EventStream codec + BedrockNativeBackend
# --------------------------------------------------------------------------- #


def test_bedrock_caps_normalization_pricing_and_knobs():
    """source: spec proposals/bedrock-ecosphere.md B1"""
    assert is_valid_region("us-east-1")
    assert not is_valid_region("US_EAST")
    assert runtime_base_url("us-west-2") == "https://bedrock-runtime.us-west-2.amazonaws.com"
    assert mantle_base_url("us-west-2") == "https://bedrock-mantle.us-west-2.api.aws/v1"
    assert extract_region("https://bedrock-runtime.eu-west-1.amazonaws.com") == "eu-west-1"
    assert normalize_model_id("global.amazon.ergo-1.0") == "amazon.ergo-1.0"

    ergo = model_caps("global.amazon.ergo-1.0")
    assert ergo is not None
    assert ergo.input_limit == 1_048_576
    assert ergo.output_limit == 131_072
    assert ergo.supports_vision is False
    assert ergo.supports_cache_point is True

    rates = list_rates("us.amazon.ergo-1.0")
    assert rates is not None
    assert rates["input_per_million"] == 1.00
    assert rates["output_per_million"] == 3.00
    assert rates["cached_per_million"] == 0.03

    assert knob_problem("global.amazon.ergo-1.0", effort="high", max_tokens=16_384) is None
    assert knob_problem("global.amazon.ergo-1.0", thinking="off") is not None
    assert knob_problem("global.amazon.ergo-1.0", effort="xhigh") is not None
    assert knob_problem("global.amazon.ergo-1.0", max_tokens=200_000) is not None
    assert knob_problem("us.amazon.nova-lite-v1:0", effort="high") is not None
    assert knob_problem("us.anthropic.claude-sonnet-4-6-v1:0", thinking="off") is None
    assert model_caps("vendor.unknown-model-99") is None


def test_eventstream_decoder_chunked_and_crc_validation():
    """source: invariant AWS binary EventStream framing validates prelude and message CRCs"""
    f1 = _event("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "hi"}})
    f2 = _event("messageStop", {"stopReason": "end_turn"})
    raw = f1 + f2

    # Feed 1 byte at a time to verify incremental buffering
    dec = EventStreamDecoder()
    frames = []
    for i in range(len(raw)):
        frames.extend(dec.feed(raw[i : i + 1]))
    assert not dec.has_trailing_bytes
    assert len(frames) == 2
    assert frames[0][0][":event-type"] == "contentBlockDelta"
    assert json.loads(frames[0][1])["delta"]["text"] == "hi"
    assert frames[1][0][":event-type"] == "messageStop"

    # Corrupt prelude CRC
    bad_prelude = bytearray(f1)
    bad_prelude[11] ^= 0xFF
    with pytest.raises(EventStreamError, match="prelude CRC"):
        list(EventStreamDecoder().feed(bytes(bad_prelude)))

    # Corrupt message CRC
    bad_msg = bytearray(f1)
    bad_msg[-1] ^= 0xFF
    with pytest.raises(EventStreamError, match="message CRC"):
        list(EventStreamDecoder().feed(bytes(bad_msg)))


def test_bedrock_converse_nonstreaming_cache_tools_and_cost(monkeypatch):
    """source: spec proposals/bedrock-ecosphere.md B1"""
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({
            "url": str(request.url),
            "auth": request.headers.get("authorization"),
            "body": json.loads(request.content.decode("utf-8")),
        })
        return httpx.Response(
            200,
            json={
                "output": {
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"reasoningContent": {"reasoningText": {"text": "plan step", "signature": "sig1"}}},
                            {"text": "Checking files."},
                            {"toolUse": {"toolUseId": "tu_1", "name": "read_file", "input": {"path": "a.py"}}},
                        ],
                    }
                },
                "stopReason": "tool_use",
                "usage": {
                    "inputTokens": 200,
                    "cacheReadInputTokens": 1000,
                    "cacheWriteInputTokens": 100,
                    "outputTokens": 50,
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    backend = BedrockNativeBackend(
        label="bedrock",
        model="global.amazon.ergo-1.0",
        api_key="bedrock-secret-token-12345",
        base_url="https://bedrock-runtime.us-east-1.amazonaws.com",
        cache_marks=True,
        http_client=client,
    )
    assert backend.sees_images() is False
    assert backend.context_window() == 1_048_576

    replay = ThinkingReplay()
    resp = backend.create(
        messages=[
            {"role": "system", "content": "You are xlii."},
            {"role": "user", "content": "Read a.py"},
        ],
        tools=[{
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
            },
        }],
        thinking_replay=replay,
    )

    assert len(seen) == 1
    assert seen[0]["url"] == "https://bedrock-runtime.us-east-1.amazonaws.com/model/global.amazon.ergo-1.0/converse"
    assert seen[0]["auth"] == "Bearer bedrock-secret-token-12345"
    body = seen[0]["body"]
    # Explicit cachePoints on system, user message, and tools
    assert {"cachePoint": {"type": "default"}} in body["system"]
    assert {"cachePoint": {"type": "default"}} in body["messages"][-1]["content"]
    assert {"cachePoint": {"type": "default"}} in body["toolConfig"]["tools"]

    assert resp.choices[0].finish_reason == "tool_calls"
    assert resp.choices[0].message.content == "Checking files."
    assert resp.choices[0].message.tool_calls[0].id == "tu_1"
    assert not hasattr(resp.choices[0].message, "reasoning_content")  # omitted by default

    # Usage & Ergo $0.03/M cached cost calculation
    assert resp.usage.prompt_tokens == 1300
    assert resp.usage.prompt_tokens_details.cached_tokens == 1000
    assert resp.usage.xlii_cache_writes == {"5m": 100}
    stats = CallStats(model="global.amazon.ergo-1.0")
    stats.absorb_usage(resp.usage, "global.amazon.ergo-1.0", {"global.amazon.ergo-1.0": list_rates("global.amazon.ergo-1.0")})
    assert stats.cached_tokens == 1000
    assert stats.cache_write_tokens == 100
    assert stats.cost_usd is not None and stats.cost_usd > 0

    # Second turn replays reasoningContent + signature verbatim and encodes ToolResultMessage(is_error=True)
    sys_blocks, conv_msgs = openai_messages_to_bedrock(
        [
            {"role": "system", "content": "You are xlii."},
            {"role": "user", "content": "Read a.py"},
            {
                "role": "assistant",
                "content": "Checking files.",
                "tool_calls": [{
                    "id": "tu_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "a.py"}'},
                }],
            },
            tool_message("tu_1", "ENOENT", is_error=True),
        ],
        replay=replay,
        cache_marks=True,
        model="global.amazon.ergo-1.0",
    )
    assert sys_blocks[-1] == {"cachePoint": {"type": "default"}}
    assert conv_msgs[1]["role"] == "assistant"
    assert conv_msgs[1]["content"][0]["reasoningContent"]["reasoningText"]["signature"] == "sig1"
    assert conv_msgs[2]["content"][0]["toolResult"]["status"] == "error"


def test_bedrock_converse_streaming_eventstream_and_thoughts(monkeypatch):
    """source: spec proposals/bedrock-ecosphere.md B1"""
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)
    stream_bytes = b"".join([
        _event("messageStart", {"role": "assistant"}),
        _event("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"reasoningContent": {"text": "thinking..."}}}),
        _event("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"reasoningContent": {"signature": "sig_stream"}}}),
        _event("contentBlockStop", {"contentBlockIndex": 0}),
        _event("contentBlockDelta", {"contentBlockIndex": 1, "delta": {"text": "Hello "}}),
        _event("contentBlockDelta", {"contentBlockIndex": 1, "delta": {"text": "world!"}}),
        _event("contentBlockStop", {"contentBlockIndex": 1}),
        _event("contentBlockStart", {"contentBlockIndex": 2, "start": {"toolUse": {"toolUseId": "c1", "name": "ls"}}}),
        _event("contentBlockDelta", {"contentBlockIndex": 2, "delta": {"toolUse": {"input": '{"dir":'}}}),
        _event("contentBlockDelta", {"contentBlockIndex": 2, "delta": {"toolUse": {"input": '"."}'}}}),
        _event("contentBlockStop", {"contentBlockIndex": 2}),
        _event("messageStop", {"stopReason": "tool_use"}),
        _event("metadata", {"usage": {"inputTokens": 40, "outputTokens": 20, "cacheReadInputTokens": 60}}),
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/converse-stream")
        return httpx.Response(
            200,
            headers={"content-type": "application/vnd.amazon.eventstream"},
            content=stream_bytes,
        )

    replay = ThinkingReplay()
    backend = BedrockNativeBackend(
        label="bedrock",
        model="global.amazon.ergo-1.0",
        api_key="tok-1234567890",
        thinking_display="summarized",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    chunks = list(backend.create(
        stream=True,
        messages=[{"role": "user", "content": "hi"}],
        thinking_replay=replay,
    ))
    texts = [c.choices[0].delta.content for c in chunks if c.choices and c.choices[0].delta.content]
    thoughts = [c.choices[0].delta.reasoning_content for c in chunks if c.choices and c.choices[0].delta.reasoning_content]
    calls = [tc for c in chunks if c.choices and c.choices[0].delta.tool_calls for tc in c.choices[0].delta.tool_calls]
    finishes = [c.choices[0].finish_reason for c in chunks if c.choices and c.choices[0].finish_reason]
    usages = [c.usage for c in chunks if c.usage is not None]

    assert "".join(texts) == "Hello world!"
    assert "".join(thoughts) == "thinking..."
    assert len(calls) == 1 and calls[0].id == "c1" and json.loads(calls[0].function.arguments) == {"dir": "."}
    assert finishes == ["tool_calls"]
    assert usages[0].prompt_tokens == 100
    assert usages[0].prompt_tokens_details.cached_tokens == 60
    assert replay.get(("c1",)) is not None


def test_bedrock_errors_key_scrub_dark_and_host_guards(monkeypatch):
    """source: invariant Bedrock errors are typed, key-scrubbed, DARK-gated, and loopback-pinned"""
    secret = "bedrock-api-key-SUPERSECRET987654321"
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)

    # Plain HTTP to non-loopback refused
    with pytest.raises(GigError, match="plain http"):
        api_base("http://bedrock-runtime.us-east-1.amazonaws.com")

    # Non-loopback override ignored; loopback override applied
    monkeypatch.setenv("XLII_BEDROCK_BASE", "https://evil.example.com")
    assert api_base("https://bedrock-runtime.us-east-1.amazonaws.com") == "https://bedrock-runtime.us-east-1.amazonaws.com"
    monkeypatch.setenv("XLII_BEDROCK_BASE", "http://127.0.0.1:19999")
    assert api_base("https://bedrock-runtime.us-east-1.amazonaws.com") == "http://127.0.0.1:19999"
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)

    # 401 -> GigAuth with secret scrubbed
    def h401(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"Invalid key {secret}")

    b401 = BedrockNativeBackend(label="b", model="global.amazon.ergo-1.0", api_key=secret,
                                http_client=httpx.Client(transport=httpx.MockTransport(h401)))
    with pytest.raises(GigAuth) as exc_info:
        b401.create(messages=[{"role": "user", "content": "hi"}])
    assert secret not in str(exc_info.value)

    # 429 throttle vs quota
    def h429_throttle(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "7"}, text="ThrottlingException: slow down")

    b429 = BedrockNativeBackend(label="b", model="global.amazon.ergo-1.0", api_key=secret,
                                http_client=httpx.Client(transport=httpx.MockTransport(h429_throttle)))
    with pytest.raises(GigThrottled) as exc_t:
        b429.create(messages=[{"role": "user", "content": "hi"}])
    assert exc_t.value.retry_after == 7.0

    def h429_quota(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="Daily billing quota limit exceeded")

    b429q = BedrockNativeBackend(label="b", model="global.amazon.ergo-1.0", api_key=secret,
                                 http_client=httpx.Client(transport=httpx.MockTransport(h429_quota)))
    with pytest.raises(GigQuota):
        b429q.create(messages=[{"role": "user", "content": "hi"}])

    # DARK house refuses before sending
    from xlii.power import HouseDark

    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    with pytest.raises(HouseDark):
        b401.create(messages=[{"role": "user", "content": "hi"}])


def test_bedrock_images_and_tools_translation():
    """source: spec proposals/bedrock-ecosphere.md B1"""
    _sys, msgs = openai_messages_to_bedrock([
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        }
    ])
    assert msgs[0]["content"][1] == {"image": {"format": "png", "source": {"bytes": "AAAA"}}}

    with pytest.raises(GigError, match="remote image URL"):
        openai_messages_to_bedrock([
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]}
        ])

    tc = openai_tools_to_bedrock(
        [{"type": "function", "function": {"name": "ping", "description": "p", "parameters": {"type": "object"}}}],
        tool_choice={"type": "function", "function": {"name": "ping"}},
    )
    assert tc is not None and tc["toolChoice"] == {"tool": {"name": "ping"}}
    assert openai_tools_to_bedrock([], tool_choice="none") is None
    u = usage_to_openai({"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 20})
    assert u.prompt_tokens == 30 and u.completion_tokens == 5 and u.total_tokens == 35


# --------------------------------------------------------------------------- #
#  B2: Ladders, provider_models, home_brain, resolve_gig_backend, Titan V2
# --------------------------------------------------------------------------- #


def test_bedrock_ladder_home_and_provider_models(monkeypatch):
    """source: spec proposals/bedrock-ecosphere.md B2"""
    from xlii.home_brain import set_home
    from xlii.ladders import provider_ladder
    from xlii.provider_models import MATCH, NOT_IN_CAPS, caps_marks, forget_cache, list_models

    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "test-bedrock-key-123456")
    cfg = _cfg()
    prov = add_provider_to_config(cfg, "bedrock", preset="bedrock")
    backend = resolve_gig_backend(cfg, "bedrock")
    assert isinstance(backend, BedrockNativeBackend)
    assert backend.pricing == list_rates("global.amazon.ergo-1.0")

    ladder = provider_ladder(prov)
    assert ladder["fast"].model == "us.amazon.nova-lite-v1:0"
    assert ladder["expert"].model == "global.amazon.ergo-1.0"
    assert ladder["top"].model == "global.amazon.ergo-1.0"
    assert ladder["top"].knobs.get("effort") == "high"

    diff = set_home(cfg, "bedrock", cache_ttl="1h")
    assert diff.changed and cfg.home["provider"] == "bedrock" and cfg.home["cache_ttl"] == "1h"

    # provider_models.list_models + caps_marks against mocked Mantle /v1/models
    forget_cache()
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)

    def m_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v1/models")
        return httpx.Response(200, json={"data": [
            {"id": "global.amazon.ergo-1.0"},
            {"id": "vendor.custom-unlisted"},
        ]})

    models = list_models(prov, http_client=httpx.Client(transport=httpx.MockTransport(m_handler)))
    assert [m.id for m in models] == ["global.amazon.ergo-1.0", "vendor.custom-unlisted"]
    marks = {mk.model: mk.kind for mk in caps_marks("bedrock_native", models)}
    assert marks["global.amazon.ergo-1.0"] == MATCH
    assert marks["vendor.custom-unlisted"] == NOT_IN_CAPS


def test_bedrock_titan_v2_embedder(monkeypatch):
    """source: spec proposals/bedrock-ecosphere.md B2"""
    from xlii.embedder import EMBEDDING_PRESETS, EmbedderError, embedding_block_from_config

    assert "bedrock" in EMBEDDING_PRESETS
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "titan-test-key-123456")
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append({"url": str(request.url), "body": body})
        return httpx.Response(200, json={"embedding": [0.1] * body["dimensions"], "inputTextTokenCount": 4})

    emb = embedding_block_from_config({"preset": "bedrock", "dimension": 512})
    emb._http_client = httpx.Client(transport=httpx.MockTransport(handler))
    vecs = emb.embed(["hello world", "second chunk"])
    assert len(vecs) == 2 and len(vecs[0]) == 512
    assert calls[0]["url"].endswith("/model/amazon.titan-embed-text-v2%3A0/invoke")
    assert calls[0]["body"] == {"inputText": "hello world", "dimensions": 512, "normalize": True}

    bad = embedding_block_from_config({"preset": "bedrock", "dimension": 333})
    bad._http_client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(EmbedderError, match="256, 512, or 1024"):
        bad.embed(["bad dim"])


def test_bedrock_stream_exceptions_guardrail_and_max_tokens(monkeypatch):
    """source: invariant Bedrock stream exceptions, guardrail stops, and truncated tool calls never fail silently"""
    monkeypatch.delenv("XLII_BEDROCK_BASE", raising=False)

    # Mid-stream throttlingException
    thr_frame = encode_eventstream_frame(
        {":message-type": "exception", ":exception-type": "throttlingException"},
        b'{"message":"too fast"}',
    )
    b_thr = BedrockNativeBackend(
        label="b", model="global.amazon.ergo-1.0", api_key="tok-12345678",
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=thr_frame))),
    )
    with pytest.raises(GigThrottled, match="throttlingException"):
        list(b_thr.create(stream=True, messages=[{"role": "user", "content": "hi"}]))

    # Guardrail stop
    b_guard = BedrockNativeBackend(
        label="b", model="global.amazon.ergo-1.0", api_key="tok-12345678",
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={
            "output": {"message": {"role": "assistant", "content": [{"text": "blocked"}]}},
            "stopReason": "guardrail_intervened",
            "usage": {"inputTokens": 5, "outputTokens": 1},
        }))),
    )
    with pytest.raises(GigError, match="guardrail_intervened"):
        b_guard.create(messages=[{"role": "user", "content": "hi"}])

    # max_tokens on text keeps text + sets cut_off
    b_len = BedrockNativeBackend(
        label="b", model="global.amazon.ergo-1.0", api_key="tok-12345678", max_tokens=100,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={
            "output": {"message": {"role": "assistant", "content": [{"text": "partial"}]}},
            "stopReason": "max_tokens",
            "usage": {"inputTokens": 5, "outputTokens": 100},
        }))),
    )
    res = b_len.create(messages=[{"role": "user", "content": "hi"}])
    assert res.choices[0].finish_reason == "length"
    assert res.choices[0].message.content == "partial"
    assert "max_tokens" in res.cut_off


def test_bedrock_talk_thread_system_rail_and_tails():
    """source: invariant bedrock_native keeps system rail frozen and appends turn tails in-place"""
    rail = "You are Mojo."
    tail = "\n[TURN CONTEXT]\ntime: noon"
    sys_blocks, msgs = openai_messages_to_bedrock(
        [
            {"role": "system", "content": rail + tail},
            {"role": "user", "content": "hello"},
        ],
        system_rail=rail,
        system_tails={"thread": True, "tail": tail, "sent": {1: "[TURN CONTEXT]\ntime: noon"}},
        cache_marks=True,
        model="global.amazon.ergo-1.0",
    )
    assert sys_blocks[0] == {"text": rail}
    assert sys_blocks[-1] == {"cachePoint": {"type": "default"}}
    assert any("time: noon" in b.get("text", "") for b in msgs[0]["content"])

