"""Provider-parity contract test suite (proposals/provider-neutrality.md).

Pins the same core behavior across all Big 6 cloud providers (xAI, OpenAI,
Anthropic, Google Gemini, Meta Muse, Kimi) plus DeepSeek and local/open-source
servers (Ollama, vLLM, llama.cpp, LM Studio) so no provider can silently drift
into second-class behavior.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii.chat_backend import (
    GIG_PRESETS,
    PRESET_FORMS,
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    HomeBackend,
    OpenAICompatBackend,
    gig_providers,
    gig_status_error,
    resolve_gig_backend,
)
from xlii.context_compact import should_auto_compact
from xlii.ladders import STOCK_LADDERS, provider_ladder
from xlii.multimodal import IMAGE_MIME, model_supports_vision
from xlii.openai_caps import knob_problem as openai_knob_problem
from xlii.openai_caps import list_rates as openai_list_rates
from xlii.openai_caps import model_caps as openai_model_caps
from xlii.openai_native import OpenAINativeBackend
from xlii.openai_server_tools import code_execute as openai_code_execute
from xlii.openai_server_tools import web_search_with_sources as openai_web_search
from xlii.session_meter import context_window


# --------------------------------------------------------------------------- #
#  1. Streaming usage & OpenAI-compat wire parity
# --------------------------------------------------------------------------- #

def test_stream_options_kept_by_default_and_opted_out_on_kimi(monkeypatch):
    """source: spec proposals/provider-neutrality.md P1 (stream_options opt-out so OpenAI/DeepSeek/Meta/Ollama emit streaming usage)"""
    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    seen: list[dict] = []

    class _FakeOpenAI:
        def __init__(self, *, api_key, base_url, **_kw):
            def _create(**kw):
                seen.append(kw)
                return "ok"

            self.chat = SimpleNamespace(completions=SimpleNamespace(create=_create))

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    for label, url, model in (
        ("openai", "https://api.openai.com/v1", "gpt-5"),
        ("meta-muse", "https://api.meta.ai/v1", "muse-spark-1.3"),
        ("deepseek", "https://api.deepseek.com/v1", "deepseek-chat"),
        ("ollama", "http://127.0.0.1:11434/v1", "qwen2.5-coder:14b"),
    ):
        b = OpenAICompatBackend(label=label, model=model, api_key="k", base_url=url)
        b.create(messages=[], stream=True, stream_options={"include_usage": True})
        assert seen[-1].get("stream_options") == {"include_usage": True}, label

    # Kimi opts out via preset / host default so it never rejects the request
    cfg = SimpleNamespace(gigwork={"providers": {
        "kimi": {
            "kind": "openai_compat",
            "base_url": GIG_PRESETS["kimi"]["base_url"],
            "api_key_env": "KIMI_TEST_KEY",
            "model": "k3",
        },
    }})
    monkeypatch.setenv("KIMI_TEST_KEY", "sk-kimi")
    kimi = resolve_gig_backend(cfg, "kimi")
    kimi.create(messages=[], stream=True, stream_options={"include_usage": True})
    assert "stream_options" not in seen[-1]


def test_openai_max_completion_tokens_translation_compat_and_native(monkeypatch):
    """source: spec proposals/provider-neutrality.md P1/P3 (OpenAI o-series and gpt-5* require max_completion_tokens)"""
    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    seen: list[dict] = []

    class _FakeOpenAI:
        def __init__(self, **_kw):
            def _create(**kw):
                seen.append(kw)
                return "ok"

            self.chat = SimpleNamespace(completions=SimpleNamespace(create=_create))

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)

    for model in ("gpt-5", "gpt-5-mini", "gpt-5.3", "o3", "o4-mini", "o1"):
        compat = OpenAICompatBackend(label="openai", model=model, api_key="k",
                                     base_url="https://api.openai.com/v1")
        compat.create(model=model, messages=[], max_tokens=4096)
        assert "max_tokens" not in seen[-1] and seen[-1]["max_completion_tokens"] == 4096

        native = OpenAINativeBackend(label="openai", model=model, api_key="k", effort="high")
        native.create(model=model, messages=[], max_tokens=8192, stream=True)
        assert "max_tokens" not in seen[-1] and seen[-1]["max_completion_tokens"] == 8192
        assert seen[-1]["reasoning_effort"] == "high"
        assert seen[-1]["stream_options"] == {"include_usage": True}

    # Older gpt-4o keeps standard max_tokens
    compat_4o = OpenAICompatBackend(label="openai", model="gpt-4o", api_key="k",
                                    base_url="https://api.openai.com/v1")
    compat_4o.create(model="gpt-4o", messages=[], max_tokens=2048)
    assert seen[-1]["max_tokens"] == 2048 and "max_completion_tokens" not in seen[-1]


def test_reasoning_content_preserved_for_kimi_deepseek_and_stripped_elsewhere(monkeypatch):
    """source: spec proposals/provider-neutrality.md P1 (Kimi/DeepSeek keep reasoning_content across tool turns; others strip it)"""
    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    seen: list[dict] = []

    class _FakeOpenAI:
        def __init__(self, **_kw):
            def _create(**kw):
                seen.append(kw)
                return "ok"

            self.chat = SimpleNamespace(completions=SimpleNamespace(create=_create))

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "reasoning_content": "step 1", "tool_calls": [{"id": "1"}]},
    ]
    kimi = OpenAICompatBackend(label="kimi", model="k3", api_key="k",
                               base_url="https://api.kimi.com/coding/v1",
                               replays_reasoning_content=True)
    kimi.create(messages=msgs)
    assert seen[-1]["messages"][1]["reasoning_content"] == "step 1"

    other = OpenAICompatBackend(label="openai", model="gpt-5", api_key="k",
                                base_url="https://api.openai.com/v1")
    other.create(messages=msgs)
    assert "reasoning_content" not in seen[-1]["messages"][1]


# --------------------------------------------------------------------------- #
#  2. Vision gate parity across all Big 6 + local vision models
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model", [
    "grok-4.7",
    "claude-sonnet-5",
    "gemini-4-carbon",
    "gpt-5",
    "gpt-4o",
    "o3",
    "muse-spark-1.3",
    "k3",
    "llava:13b",
    "qwen2.5-vl:7b",
    "gemma3:12b",
    "pixtral-12b",
    "llama-4-scout",
])
def test_vision_supported_across_all_multimodal_families(model):
    """source: spec proposals/provider-neutrality.md P1 (multimodal models across all providers pass the vision gate)"""
    assert model_supports_vision(model) is True


@pytest.mark.parametrize("model", [
    "grok-3",
    "grok-build-0.1",
    "deepseek-chat",
    "llama3.2",
    "qwen2.5-coder:14b",
    None,
])
def test_vision_false_for_text_only_models(model):
    """source: invariant text-only models omit image attachments rather than stalling"""
    assert model_supports_vision(model) is False


def test_image_mime_includes_webp_and_gif():
    """source: spec proposals/provider-neutrality.md P1 (multimodal image types include webp and gif)"""
    assert IMAGE_MIME[".webp"] == "image/webp"
    assert IMAGE_MIME[".gif"] == "image/gif"


def test_gig_provider_supports_vision_override(monkeypatch):
    """source: spec proposals/provider-neutrality.md P1 (per-row supports_vision overrides heuristic)"""
    cfg = SimpleNamespace(gigwork={"providers": {
        "local": {
            "kind": "openai_compat",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key_env": "OLLAMA_API_KEY",
            "model": "my-custom-multimodal",
            "key_optional": True,
            "supports_vision": True,
        },
    }})
    b = resolve_gig_backend(cfg, "local")
    assert b.sees_images() is True


# --------------------------------------------------------------------------- #
#  3. Context windows & auto-compaction parity
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model,minimum", [
    ("grok-4.7", 500_000),
    ("claude-sonnet-5-5", 1_000_000),
    ("gemini-4-carbon", 1_000_000),
    ("gemini-3.8-flash", 1_000_000),
    ("gpt-5", 400_000),
    ("gpt-4o", 128_000),
    ("o3", 200_000),
    ("k3", 256_000),
    ("muse-spark-1.3", 128_000),
    ("deepseek-chat", 128_000),
])
def test_context_window_and_auto_compact_work_for_all_big_providers(model, minimum):
    """source: spec proposals/provider-neutrality.md P1 (every major provider model has a known context window so /compact auto arms)"""
    cap = context_window(model)
    assert cap is not None and cap >= minimum
    assert should_auto_compact(int(cap * 0.9), cap) is True


# --------------------------------------------------------------------------- #
#  4. Error-classification parity (402 / 400 quota, OpenAINative, HomeBackend)
# --------------------------------------------------------------------------- #

def test_http_402_and_400_quota_map_to_gig_quota():
    """source: spec proposals/provider-neutrality.md P1 (402 and 400 credit-exhausted map to GigQuota across providers)"""
    q402 = gig_status_error("openrouter/m", 402, "Insufficient credits")
    assert isinstance(q402, GigQuota) and q402.failure_class == "quota"
    q400 = gig_status_error("deepseek/r1", 400, "Your credit balance is too low")
    assert isinstance(q400, GigQuota) and q400.failure_class == "quota"


def test_openai_native_error_mapping_and_key_scrubbing(monkeypatch):
    """source: spec proposals/provider-neutrality.md P3 (openai_native maps SDK errors to typed GigError and scrubs API key)"""
    import httpx
    import openai

    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    secret = "sk-proj-SUPERSECRETKEY123456"
    b = OpenAINativeBackend(label="openai", model="gpt-5", api_key=secret)

    def _err(cls, status, msg, headers=None, body=None):
        resp = httpx.Response(status, headers=headers or {},
                              request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"))
        return cls(msg, response=resp, body=body or {"error": {"message": msg}})

    auth = b._gig_error(_err(openai.AuthenticationError, 401, f"invalid key {secret}"), "gpt-5")
    assert isinstance(auth, GigAuth) and secret not in str(auth)

    throttled = b._gig_error(_err(openai.RateLimitError, 429, "slow down", headers={"retry-after": "12"}), "gpt-5")
    assert isinstance(throttled, GigThrottled) and throttled.retry_after == 12

    quota = b._gig_error(_err(openai.RateLimitError, 429, "You exceeded your current quota",
                              body={"error": {"code": "insufficient_quota"}}), "gpt-5")
    assert isinstance(quota, GigQuota)

    timeout = b._gig_error(openai.APITimeoutError(request=httpx.Request("POST", "https://api.openai.com/v1")), "gpt-5")
    assert isinstance(timeout, GigError) and "timed out" in str(timeout)


def test_home_backend_maps_rate_limit_to_typed_gig_error(monkeypatch):
    """source: spec proposals/provider-neutrality.md P1 (HomeBackend maps 429/401/403 into failure_class GigRetryable)"""
    import httpx
    import openai

    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    resp = httpx.Response(429, headers={"retry-after": "5"},
                          request=httpx.Request("POST", "https://api.x.ai/v1/chat/completions"))
    exc = openai.RateLimitError("slow down", response=resp, body={"error": {"message": "slow down"}})

    def boom(**_kw):
        raise exc

    hb = HomeBackend(SimpleNamespace(label="primary",
                                     chat=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))))
    with pytest.raises(GigThrottled) as got:
        hb.create(model="grok-4.7", messages=[])
    assert got.value.retry_after == 5


# --------------------------------------------------------------------------- #
#  5. OpenAI native parity: caps, ladders, server tools, pricing
# --------------------------------------------------------------------------- #

def test_openai_native_caps_ladder_and_pricing(monkeypatch):
    """source: spec proposals/provider-neutrality.md P3 (openai_native has caps table, stock ladder, and list pricing)"""
    assert "openai_native" in STOCK_LADDERS
    assert "openai" in PRESET_FORMS and PRESET_FORMS["openai"]["native"][0] == "openai_native"
    assert GIG_PRESETS["openai"]["kind"] == "openai_native"
    assert GIG_PRESETS["openai"]["model"] != "gpt-4o-mini"

    assert openai_model_caps("gpt-5").input_limit == 400_000
    assert openai_list_rates("gpt-5") is not None
    assert openai_knob_problem("gpt-5", effort="high") is None
    assert openai_knob_problem("gpt-5", temperature=0.5) is not None
    assert openai_knob_problem("gpt-4o", effort="high") is not None

    cfg = SimpleNamespace(gigwork={"providers": {
        "openai": {
            "kind": "openai_native",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "OAI_TEST_KEY",
            "model": "gpt-5",
        },
    }})
    monkeypatch.setenv("OAI_TEST_KEY", "sk-oai")
    prov = gig_providers(cfg)["openai"]
    ladder = provider_ladder(prov)
    assert ladder["fast"].model == "gpt-5-mini"
    assert ladder["expert"].model == "gpt-5"
    assert ladder["top"].model == "gpt-5.3"

    backend = resolve_gig_backend(cfg, "openai")
    assert isinstance(backend, OpenAINativeBackend)
    assert backend.allows_tool("web_search") is True
    assert backend.allows_tool("code_execute") is True
    assert backend.allows_tool("x_search") is False
    assert backend.pricing is not None
    assert backend.sees_images() is True
    assert backend.context_window() == 400_000


def test_openai_server_tools_web_search_and_code_execute(monkeypatch):
    """source: spec proposals/provider-neutrality.md P3 (openai_server_tools runs Responses API web_search and code_interpreter)"""
    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    calls: list[dict] = []

    def _fake_responses_create(**kw):
        calls.append(kw)
        if kw["tools"][0]["type"] == "web_search":
            return {
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": "The answer is 42.",
                        "annotations": [{
                            "type": "url_citation",
                            "title": "Example Docs",
                            "url": "https://example.com/docs",
                        }],
                    }],
                }],
                "usage": {"input_tokens": 100, "output_tokens": 50},
            }
        return {
            "output": [
                {"type": "code_interpreter_call", "outputs": [{"logs": "42\n"}]},
                {"type": "message", "content": [{"type": "output_text", "text": "Computed 42."}]},
            ],
            "usage": {"input_tokens": 80, "output_tokens": 30},
        }

    b = OpenAINativeBackend(label="openai", model="gpt-5", api_key="sk-oai")
    b._client = SimpleNamespace(responses=SimpleNamespace(create=_fake_responses_create))
    recorded: list[tuple] = []
    sink = SimpleNamespace(record_server_usage=lambda m, i, o: recorded.append((m, i, o)))

    text, sources = openai_web_search(b, "meaning of life", allowed_domains=["example.com"], sink=sink)
    assert "42" in text
    assert sources == [{"title": "Example Docs", "url": "https://example.com/docs"}]
    assert calls[0]["tools"][0]["filters"] == {"allowed_domains": ["example.com"]}

    out = openai_code_execute(b, "print(6*7)", sink=sink)
    assert "42" in out
    assert recorded == [("gpt-5", 100, 50), ("gpt-5", 80, 30)]


# --------------------------------------------------------------------------- #
#  6. Neutral defaults, judge budget parity, and harness parity
# --------------------------------------------------------------------------- #

def test_no_hardcoded_anthropic_default_judge_and_uniform_judge_max_tokens(monkeypatch):
    """source: spec proposals/provider-neutrality.md P2 (no hardcoded Anthropic judge default; uniform JUDGE_MAX_TOKENS across providers)"""
    import xlii.secondary_ai as SA
    from xlii.config import CONFIG_TEMPLATE

    merge = CONFIG_TEMPLATE["judges"]["merge"]
    assert merge.get("provider") != "anthropic"
    assert merge.get("gig") == "auto"

    seen: dict = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }).encode()

    def _fake_urlopen(req, timeout=0):
        seen["payload"] = json.loads(req.data.decode())
        return _Resp()

    monkeypatch.setattr(SA, "GlobalConfig", SimpleNamespace(load=lambda: SimpleNamespace(pricing={})))
    monkeypatch.setattr(SA.urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setenv("OAI_JUDGE_KEY", "sk-oai")

    resp = SA.query_with_profile(
        None, "review this",
        profile={"provider": "openai", "api_key_env": "OAI_JUDGE_KEY"},
    )
    assert resp.model == "gpt-5"
    assert seen["payload"]["max_completion_tokens"] == SA.JUDGE_MAX_TOKENS
    assert "max_tokens" not in seen["payload"]


def test_harness_parity_codex_json_agy_stdin_and_permission_reject(monkeypatch):
    """source: spec proposals/provider-neutrality.md P2 (Codex --json usage, Agy stdin, claude/grok_build honor permission=reject)"""
    from xlii.harness import agy as agy_mod
    from xlii.harness import claude as claude_mod
    from xlii.harness import codex as codex_mod
    from xlii.harness import grok_build as grok_mod
    from xlii.harness.brief import HarnessBrief

    # Codex passes --ask-for-approval BEFORE exec and --json, and parses JSONL usage
    codex_seen: dict = {}
    jsonl = "\n".join([
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "fixed it"}}),
        json.dumps({"type": "turn.completed", "usage": {"input_tokens": 120, "output_tokens": 45}}),
    ])

    def _fake_codex(cmd, **kw):
        codex_seen["cmd"] = cmd
        codex_seen["input"] = kw.get("input")
        return SimpleNamespace(stdout=jsonl, stderr="", returncode=0)

    monkeypatch.setattr(codex_mod, "resolve_codex_cli", lambda: "/fake/codex")
    monkeypatch.setattr(codex_mod.subprocess, "run", _fake_codex)
    cres = codex_mod.run_ask(HarnessBrief(question="fix bug"), mode="ask")
    assert cres.error is None and cres.text == "fixed it"
    assert (cres.tokens_in, cres.tokens_out) == (120, 45)
    assert "--json" in codex_seen["cmd"]
    assert codex_seen["cmd"].index("--ask-for-approval") < codex_seen["cmd"].index("exec")

    # Agy passes prompt on stdin, never -p argv
    agy_seen: dict = {}

    def _fake_agy(cmd, **kw):
        agy_seen["cmd"] = cmd
        agy_seen["input"] = kw.get("input")
        return SimpleNamespace(stdout=json.dumps({"result": "ok"}), stderr="", returncode=0)

    monkeypatch.setattr(agy_mod, "resolve_agy_cli", lambda: "/fake/agy")
    monkeypatch.setattr("xlii.harness.agy_login.cli_refusal", lambda: "")
    monkeypatch.setattr(agy_mod.subprocess, "run", _fake_agy)
    ares = agy_mod.run_ask(HarnessBrief(question="check this"), mode="ask")
    assert ares.error is None
    assert "-p" not in agy_seen["cmd"]
    assert "check this" in (agy_seen["input"] or "")

    # Claude and grok_build both honor permission="reject" even in agent mode
    claude_cmd: list[str] = []
    monkeypatch.setattr(claude_mod, "resolve_claude_cli", lambda: "/fake/claude")
    monkeypatch.setattr(claude_mod.subprocess, "run",
                        lambda cmd, **kw: (claude_cmd.extend(cmd), SimpleNamespace(stdout='{"result":"ok"}', stderr="", returncode=0))[1])
    claude_mod.run_ask(HarnessBrief(question="q"), mode="agent", permission="reject")
    assert "--dangerously-skip-permissions" not in claude_cmd

    grok_cmd: list[str] = []
    monkeypatch.setattr(grok_mod, "resolve_grok_cli", lambda: "/fake/grok")
    monkeypatch.setattr(grok_mod.subprocess, "run",
                        lambda cmd, **kw: (grok_cmd.extend(cmd), SimpleNamespace(stdout='{"result":"ok"}', stderr="", returncode=0))[1])
    grok_mod.run_ask(HarnessBrief(question="q"), mode="agent", permission="reject")
    assert "--always-approve" not in grok_cmd


# --------------------------------------------------------------------------- #
#  7. First-class local models (vLLM, llama.cpp, LM Studio, Ollama)
# --------------------------------------------------------------------------- #

def test_local_presets_and_safe_ollama_model_filtering(monkeypatch):
    """source: spec proposals/provider-neutrality.md P4 (vLLM/llama.cpp/LM Studio presets + Ollama skips embedding models)"""
    from xlii.onboard_interview import filter_chat_models
    from xlii.provider_models import _compat_items, ollama_context_window

    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)

    for name in ("ollama", "vllm", "llama-cpp", "lmstudio"):
        assert name in GIG_PRESETS
        assert GIG_PRESETS[name].get("key_optional") is True

    # Embedding models filtered out ahead of chat models
    pulled = ["bge-m3:latest", "nomic-embed-text:latest", "qwen2.5-coder:14b"]
    assert filter_chat_models(pulled) == ["qwen2.5-coder:14b"]

    # vLLM max_model_len and llama.cpp n_ctx parsed cleanly
    items = _compat_items({"data": [
        {"id": "qwen3-32b", "max_model_len": 131072},
        {"id": "local-gguf", "n_ctx": 65536},
    ]})
    assert items[0].input_limit == 131072
    assert items[1].input_limit == 65536

    # Ollama /api/show context window parsing (mocked loopback client)
    class _FakeHttp:
        def post(self, url, json=None):
            assert url == "http://127.0.0.1:11434/api/show"
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"model_info": {"qwen2.context_length": 32768}},
            )

    assert ollama_context_window("qwen2.5-coder:14b", http_client=_FakeHttp()) == 32768
    # Non-loopback host refused
    assert ollama_context_window("m", base_url="https://remote.example.com", http_client=_FakeHttp()) is None
