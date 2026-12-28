"""provider_models — `xlii models list` for any configured provider (owner
2026-10-19: "for these first class providers, only x lists models?" … "yes").

Every wire is faked: httpx MockTransports for openai_compat and gemini_native
(the gemini base is a per-test loopback via XLII_GEMINI_BASE), an httpx2
MockTransport under the anthropic SDK for anthropic_native. Nothing leaves
the process.
"""

from __future__ import annotations

import argparse
import io

import httpx
import httpx2
import pytest
from rich.console import Console

import xlii.provider_models as PM
from xlii.chat_backend import GigProvider

SECRET = "sk-TEST-a1b2c3d4e5f6g7h8i9j0-SECRET"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    PM.forget_cache()
    monkeypatch.setenv("XLII_HOUSE_METER", "live")
    monkeypatch.setattr(PM, "resolve_gig_key", lambda name, env: SECRET)
    yield
    PM.forget_cache()


def _row(kind="openai_compat", name="kimi", base="https://api.kimi.com/coding/v1",
         model="k3", **kw):
    return GigProvider(name=name, kind=kind, base_url=base, api_key_env="X_API_KEY",
                       model=model, **kw)


class Wire:
    """A recording handler for httpx / httpx2 MockTransports."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list = []

    def __call__(self, request):
        self.requests.append(request)
        status, body = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        mod = httpx2 if isinstance(request, httpx2.Request) else httpx
        if isinstance(body, dict) and "_headers" in body:
            return mod.Response(status, headers=body["_headers"])
        if isinstance(body, str):
            return mod.Response(status, text=body)
        return mod.Response(status, json=body)

    def httpx(self):
        return httpx.Client(transport=httpx.MockTransport(self))

    def httpx2(self):
        return httpx2.Client(transport=httpx2.MockTransport(self))


# --------------------------------------------------------------------------- #
#  request shapes
# --------------------------------------------------------------------------- #


def test_openai_compat_lists_with_bearer_auth_and_reads_limits():
    """source: spec the build brief 2026-10-19 (openai_compat: GET {base_url}/models with Bearer auth)"""
    wire = Wire((200, {"data": [
        {"id": "kimi-k3", "context_length": 262144, "display_name": "Kimi K3"},
        {"id": "router/x", "top_provider": {"context_length": 128000, "max_completion_tokens": 16384}},
        {"id": "plain"},
    ]}))
    models = PM.list_models(_row(), http_client=wire.httpx())
    req = wire.requests[0]
    assert req.method == "GET"
    assert str(req.url) == "https://api.kimi.com/coding/v1/models"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    by_id = {m.id: m for m in models}
    assert by_id["kimi-k3"].input_limit == 262144 and by_id["kimi-k3"].display_name == "Kimi K3"
    assert by_id["router/x"].input_limit == 128000 and by_id["router/x"].output_limit == 16384
    assert by_id["plain"].input_limit is None


def test_openai_compat_follows_anthropic_style_pages():
    """source: spec the build brief 2026-10-19 (each kind's pagination)"""
    wire = Wire((200, {"data": [{"id": "a"}], "has_more": True, "last_id": "a"}),
                (200, {"data": [{"id": "b"}], "has_more": False, "last_id": "b"}))
    models = PM.list_models(_row(), http_client=wire.httpx())
    assert [m.id for m in models] == ["a", "b"]
    assert wire.requests[1].url.params["after_id"] == "a"


def test_ollama_lists_with_no_key_and_no_auth_header(monkeypatch):
    """source: spec the build brief 2026-10-19 (Ollama is key-optional; local endpoints are allowed)"""
    monkeypatch.setattr(PM, "resolve_gig_key", lambda name, env: "")
    wire = Wire((200, {"object": "list", "data": [{"id": "llama3.2:latest"}]}))
    row = _row(name="ollama", base="http://127.0.0.1:11434/v1", key_optional=True)
    models = PM.list_models(row, http_client=wire.httpx())
    assert [m.id for m in models] == ["llama3.2:latest"]
    assert "authorization" not in wire.requests[0].headers
    assert str(wire.requests[0].url) == "http://127.0.0.1:11434/v1/models"


def test_a_keyed_row_on_plain_http_to_a_remote_host_is_not_sent():
    """source: invariant a key never travels in the clear to a remote host"""
    wire = Wire((200, {"data": []}))
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(_row(base="http://llm.example.com/v1"), http_client=wire.httpx())
    assert e.value.reason == PM.REFUSED and wire.requests == []


def test_a_keyless_row_that_needs_a_key_names_it_and_sends_nothing(monkeypatch):
    """source: spec the build brief 2026-10-19 (errors are named, never a traceback)"""
    monkeypatch.setattr(PM, "resolve_gig_key", lambda name, env: "")
    wire = Wire((200, {"data": []}))
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(_row(), http_client=wire.httpx())
    assert e.value.reason == PM.KEY and "X_API_KEY" in str(e.value) and wire.requests == []


def test_gemini_lists_with_the_goog_key_header_and_page_tokens(monkeypatch):
    """source: spec the build brief 2026-10-19 (gemini_native: GET {base}/models, pageToken, x-goog-api-key)"""
    monkeypatch.setenv("XLII_GEMINI_BASE", "http://127.0.0.1:47111")
    wire = Wire(
        (200, {"models": [{"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash",
                           "inputTokenLimit": 1048576, "outputTokenLimit": 65536,
                           "supportedGenerationMethods": ["generateContent", "countTokens"],
                           "thinking": True}],
               "nextPageToken": "p2"}),
        (200, {"models": [{"name": "models/gemini-2.5-pro", "inputTokenLimit": 1048576,
                           "outputTokenLimit": 65536,
                           "supportedGenerationMethods": ["generateContent"]}]}),
    )
    row = _row(kind="gemini_native", name="gemini",
               base="https://generativelanguage.googleapis.com/v1beta", model="gemini-2.5-flash")
    models = PM.list_models(row, http_client=wire.httpx())
    first, second = wire.requests
    assert first.url.host == "127.0.0.1" and first.url.port == 47111
    assert first.url.path == "/v1beta/models"
    assert first.headers["x-goog-api-key"] == SECRET
    assert "authorization" not in first.headers
    assert "pageToken" not in first.url.params and second.url.params["pageToken"] == "p2"
    flash = next(m for m in models if m.id == "gemini-2.5-flash")
    assert (flash.input_limit, flash.output_limit, flash.thinking) == (1048576, 65536, True)
    assert flash.display_name == "Gemini 2.5 Flash"


def test_gemini_keeps_generatecontent_models_unless_asked_for_all(monkeypatch):
    """source: spec the build brief 2026-10-19 (keep only generateContent models by default; all shows the rest)"""
    monkeypatch.setenv("XLII_GEMINI_BASE", "http://127.0.0.1:47112")
    wire = Wire((200, {"models": [
        {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
    ]}))
    row = _row(kind="gemini_native", name="gemini",
               base="https://generativelanguage.googleapis.com/v1beta")
    chat = PM.list_models(row, http_client=wire.httpx())
    assert [m.id for m in chat] == ["gemini-2.5-flash"]
    every = PM.list_models(row, chat_only=False, http_client=wire.httpx())
    assert [m.id for m in every] == ["gemini-2.5-flash", "gemini-embedding-001"]


def test_anthropic_lists_through_the_sdk_with_its_headers_and_after_id_pages():
    """source: spec the build brief 2026-10-19 (anthropic_native: GET /v1/models, after_id/has_more, x-api-key + anthropic-version)"""
    wire = Wire(
        (200, {"data": [{"type": "model", "id": "claude-opus-4-8", "display_name": "Claude Opus 4.8",
                         "created_at": "2026-01-01T00:00:00Z", "lifecycle": "active",
                         "max_input_tokens": 1000000, "max_tokens": 128000}],
               "has_more": True, "first_id": "claude-opus-4-8", "last_id": "claude-opus-4-8"}),
        (200, {"data": [{"type": "model", "id": "claude-sonnet-4-5-20250929",
                         "display_name": "Claude Sonnet 4.5", "created_at": "2025-09-29T00:00:00Z",
                         "lifecycle": "deprecated"}],
               "has_more": False, "first_id": "x", "last_id": "claude-sonnet-4-5-20250929"}),
    )
    row = _row(kind="anthropic_native", name="anthropic", base="https://api.anthropic.com/v1",
               model="claude-opus-4-8")
    models = PM.list_models(row, http_client=wire.httpx2())
    first, second = wire.requests
    assert first.method == "GET" and first.url.path == "/v1/models"
    assert first.headers["x-api-key"] == SECRET
    assert first.headers["anthropic-version"]
    assert second.url.params["after_id"] == "claude-opus-4-8"
    opus = next(m for m in models if m.id == "claude-opus-4-8")
    assert (opus.input_limit, opus.output_limit, opus.display_name) == (1000000, 128000, "Claude Opus 4.8")
    sonnet = next(m for m in models if m.id.startswith("claude-sonnet"))
    assert sonnet.note == "deprecated" and sonnet.output_limit is None


# --------------------------------------------------------------------------- #
#  errors, DARK, cache
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("status,reason", [(401, PM.KEY), (403, PM.KEY), (404, PM.NO_ENDPOINT),
                                           (500, PM.ANSWER)])
def test_status_errors_are_named_and_carry_no_key(status, reason):
    """source: spec the build brief 2026-10-19 (401/403 = the key, 404 = no list endpoint; key scrubbed)"""
    wire = Wire((status, {"error": f"bad key {SECRET} ({SECRET.lower()})"}))
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(_row(), http_client=wire.httpx())
    assert e.value.reason == reason
    text = str(e.value)
    assert SECRET not in text and SECRET.lower() not in text and "a1b2c3d4" not in text
    if reason == PM.NO_ENDPOINT:
        assert "no model list endpoint" in text


def test_check_key_asks_with_the_key_it_is_given_and_reads_nothing_stored(monkeypatch):
    """source: invariant a key is checked before it is stored, so the check sends the pasted value and never the vault's"""
    monkeypatch.setattr(PM, "resolve_gig_key", lambda name, env: pytest.fail("the stored key must not be read"))
    pasted = "sk-PASTED-9z8y7x6w5v4u3t2s1r0q"
    wire = Wire((200, {"data": [{"id": "k3"}]}))
    assert PM.check_key(_row(), pasted, http_client=wire.httpx()) == ("", "")
    assert wire.requests[0].headers["authorization"] == f"Bearer {pasted}"
    assert PM.cached_models(_row()) is None                      # a check fills no cache
    refused = Wire((401, {"error": f"bad key {pasted}"}))
    reason, text = PM.check_key(_row(), pasted, http_client=refused.httpx())
    assert reason == PM.KEY and "key was refused" in text and pasted not in text
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    silent = Wire((200, {"data": []}))
    assert PM.check_key(_row(), pasted, http_client=silent.httpx())[0] == PM.DARK and not silent.requests


def test_googles_invalid_key_400_reads_as_the_key(monkeypatch):
    """source: live Google answers a bad key with 400 API_KEY_INVALID, not 401"""
    monkeypatch.setenv("XLII_GEMINI_BASE", "http://127.0.0.1:47113")
    wire = Wire((400, {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                 "details": [{"reason": "API_KEY_INVALID"}]}}))
    row = _row(kind="gemini_native", name="gemini",
               base="https://generativelanguage.googleapis.com/v1beta")
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(row, http_client=wire.httpx())
    assert e.value.reason == PM.KEY and "key was refused" in str(e.value)


def test_network_trouble_is_named_with_the_key_scrubbed():
    """source: spec the build brief 2026-10-19 (network trouble means the network)"""
    def boom(request):
        raise httpx.ConnectError(f"could not reach host with {SECRET}")

    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(_row(), http_client=httpx.Client(transport=httpx.MockTransport(boom)))
    assert e.value.reason == PM.NETWORK and SECRET not in str(e.value)
    assert "network trouble" in str(e.value)


def test_a_redirect_is_never_followed():
    """source: spec the build brief 2026-10-19 (no redirects off-host)"""
    wire = Wire((302, {"_headers": {"location": "https://evil.example.net/models"}}))
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(_row(), http_client=wire.httpx())
    assert e.value.reason == PM.REFUSED and "evil.example.net" in str(e.value)
    assert len(wire.requests) == 1


def test_anthropic_errors_are_named_and_scrubbed_on_the_sdk_path():
    """source: spec the build brief 2026-10-19 (errors named, key scrubbed — on the SDK path too)"""
    row = _row(kind="anthropic_native", name="anthropic", base="https://api.anthropic.com/v1")
    wire = Wire((401, {"type": "error", "error": {"type": "authentication_error",
                                                  "message": f"invalid x-api-key {SECRET}"}}))
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(row, http_client=wire.httpx2())
    assert e.value.reason == PM.KEY and SECRET not in str(e.value)

    def boom(request):
        raise httpx2.ConnectError("no route")

    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(row, http_client=httpx2.Client(transport=httpx2.MockTransport(boom)))
    assert e.value.reason == PM.NETWORK
    assert len(wire.requests) == 1                       # no retries on a list

    moved = Wire((302, {"_headers": {"location": "https://evil.example.net/v1/models"}}))
    with pytest.raises(PM.ModelListError) as e:
        PM.list_models(row, http_client=moved.httpx2())
    assert e.value.reason == PM.REFUSED and len(moved.requests) == 1


def test_dark_house_refuses_before_any_request(monkeypatch):
    """source: invariant the DARK meter refuses every model HTTP, a model list included"""
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    wire = Wire((200, {"data": [{"id": "a"}]}))
    for row in (_row(), _row(kind="anthropic_native", name="anthropic",
                             base="https://api.anthropic.com/v1")):
        with pytest.raises(PM.ModelListError) as e:
            PM.list_models(row, http_client=wire.httpx())
        assert e.value.reason == PM.DARK
    assert wire.requests == []


def test_lists_are_cached_per_provider_for_ten_minutes_without_the_key(monkeypatch):
    """source: spec the build brief 2026-10-19 (cache per provider ~10 minutes; don't cache keys)"""
    clock = [1000.0]
    monkeypatch.setattr(PM.time, "monotonic", lambda: clock[0])
    wire = Wire((200, {"data": [{"id": "a"}]}))
    row = _row()
    PM.list_models(row, http_client=wire.httpx())
    PM.list_models(row, http_client=wire.httpx())
    assert len(wire.requests) == 1
    assert SECRET not in repr(PM._cache)
    PM.list_models(row, fresh=True, http_client=wire.httpx())
    assert len(wire.requests) == 2
    clock[0] += PM.CACHE_TTL_S + 1
    PM.list_models(row, http_client=wire.httpx())
    assert len(wire.requests) == 3
    PM.list_models(_row(name="other"), http_client=wire.httpx())
    assert len(wire.requests) == 4                       # per provider


# --------------------------------------------------------------------------- #
#  caps check
# --------------------------------------------------------------------------- #


def test_gemini_caps_marks_match_mismatch_not_in_caps_and_caps_only():
    """source: spec the build brief 2026-10-19 (caps marks ✓ / ≠ caps says X, Google says Y / not in caps / caps only)"""
    M = PM.ModelInfo
    live = [
        M("gemini-2.5-flash", input_limit=1_048_576, output_limit=65_536, thinking=True,
          methods=("generateContent",)),
        M("gemini-2.5-pro", input_limit=1_048_576, output_limit=32_768,
          methods=("generateContent",)),
        M("gemini-9-ultra", methods=("generateContent",)),
        M("gemini-embedding-001", methods=("embedContent",)),
    ]
    marks = {m.model: m for m in PM.caps_marks("gemini_native", live)}
    assert marks["gemini-2.5-flash"].kind == PM.MATCH and marks["gemini-2.5-flash"].text == "✓"
    assert marks["gemini-2.5-pro"].kind == PM.DIFFERS
    assert marks["gemini-2.5-pro"].text == "≠ caps says 65,536 out, Google says 32,768 out"
    assert marks["gemini-9-ultra"].text == "not in caps"
    assert "gemini-embedding-001" not in marks           # not a chat model
    assert marks["gemini-3-pro-preview"].kind == PM.CAPS_ONLY
    assert marks["gemini-3-pro-preview"].text == "caps only"
    assert "gemini-2.5-flash" in marks and marks["gemini-2.5-flash"].kind != PM.CAPS_ONLY


def test_anthropic_caps_marks_compare_the_output_cap():
    """source: spec the build brief 2026-10-19 (caps check for anthropic_native rows)"""
    M = PM.ModelInfo
    live = [M("claude-opus-4-8", output_limit=128_000), M("claude-sonnet-5", output_limit=64_000),
            M("claude-haiku-4-5-20251001", output_limit=64_000), M("claude-nova-9")]
    marks = {m.model: m for m in PM.caps_marks("anthropic_native", live)}
    assert marks["claude-opus-4-8"].text == "✓"
    assert marks["claude-sonnet-5"].text == "≠ caps says 128,000 out, Anthropic says 64,000 out"
    assert marks["claude-haiku-4-5-20251001"].kind == PM.MATCH
    assert marks["claude-nova-9"].text == "not in caps"
    assert marks["claude-fable-5-1"].kind == PM.CAPS_ONLY
    assert PM.caps_marks("openai_compat", live) == []


def _cfg(**providers):
    from types import SimpleNamespace

    return SimpleNamespace(gigwork={"providers": providers}, home={},
                           key_pairs=lambda: [], management_api_key="")


_GEM = {"kind": "gemini_native", "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_key_env": "GEMINI_API_KEY", "model": "gemini-2.5-flash"}
_KIMI = {"kind": "openai_compat", "base_url": "https://api.kimi.com/coding/v1",
         "api_key_env": "KIMI_API_KEY", "model": "k3"}


def _gem_live():
    M = PM.ModelInfo
    return [M("gemini-2.5-flash", input_limit=1_048_576, output_limit=65_536,
              methods=("generateContent",)),
            M("gemini-2.5-pro", input_limit=2_000_000, output_limit=65_536,
              methods=("generateContent",))]


def test_check_prints_only_the_disagreements_and_says_prices_are_not_checked(monkeypatch):
    """source: spec the build brief 2026-10-19 (--check prints only the disagreements; prices not checked)"""
    asked = []

    def fake(provider, **kw):
        asked.append(provider.name)
        return [m for m in _gem_live() if m.chats or not kw.get("chat_only", True)]

    monkeypatch.setattr(PM, "list_models", fake)
    lines, code = PM.report(_cfg(gemini=_GEM, kimi=_KIMI), check=True)
    text = "\n".join(lines)
    assert code == 0 and asked == ["gemini"]             # native rows only
    assert "≠ caps says 1,048,576 in, Google says 2,000,000 in" in text
    assert "gemini-2.5-flash " not in text and "✓" not in text
    assert "caps only" in text and "gemini-3-pro-preview" in text
    assert PM.PRICES_NOTE in text


def test_cli_models_list_check_for_one_provider(monkeypatch):
    """source: spec the build brief 2026-10-19 (xlii models list --provider <row> --check)"""
    from xlii.cmds.provision import models as models_mod

    buf = io.StringIO()
    monkeypatch.setattr(models_mod, "console", Console(file=buf, width=200, color_system=None))
    monkeypatch.setattr(models_mod.GlobalConfig, "load", classmethod(lambda cls, *a, **k: _cfg(gemini=_GEM)))
    monkeypatch.setattr(PM, "list_models", lambda provider, **kw: _gem_live())
    rc = models_mod.cmd_models(argparse.Namespace(action="list", provider="gemini", every=False,
                                                  check=True, all_models=False))
    out = buf.getvalue()
    assert rc == 0 and "Google says 2,000,000 in" in out and PM.PRICES_NOTE in out


def test_cli_models_list_provider_prints_one_line_per_model(monkeypatch):
    """source: spec the build brief 2026-10-19 (one line per model: id, display name if different, then limits)"""
    from xlii.cmds.provision import models as models_mod

    buf = io.StringIO()
    monkeypatch.setattr(models_mod, "console", Console(file=buf, width=200, color_system=None))
    monkeypatch.setattr(models_mod.GlobalConfig, "load",
                        classmethod(lambda cls, *a, **k: _cfg(kimi=_KIMI)))
    wire = Wire((200, {"data": [{"id": "k3", "display_name": "Kimi K3", "context_length": 262144}]}))
    real = PM.list_models
    monkeypatch.setattr(PM, "list_models",
                        lambda provider, **kw: real(provider, **{**kw, "http_client": wire.httpx()}))
    rc = models_mod.cmd_models(argparse.Namespace(action="list", provider="kimi", every=False,
                                                  check=False, all_models=False))
    out = buf.getvalue()
    assert rc == 0
    assert "kimi (openai_compat · api.kimi.com) — 1 model(s)" in out
    assert "· k3  Kimi K3  · 262,144 in  ←  row model" in out

    buf.truncate(0)
    rc = models_mod.cmd_models(argparse.Namespace(action="list", provider="nosuch", every=False,
                                                  check=False, all_models=False))
    assert rc == 1 and "unknown provider 'nosuch'" in buf.getvalue()


def test_bare_models_list_keeps_the_xai_path(monkeypatch):
    """source: spec the build brief 2026-10-19 (xlii models list with no flags keeps today's output for home)"""
    from xlii.bootstrap import BootstrapError
    from xlii.cmds.provision import models as models_mod

    called = []
    monkeypatch.setattr(models_mod, "_models_list_providers",
                        lambda cfg, args: called.append(args) or 0)
    monkeypatch.setattr(models_mod, "require_management_key",
                        lambda cfg: (_ for _ in ()).throw(BootstrapError("no management key")))
    buf = io.StringIO()
    monkeypatch.setattr(models_mod, "console", Console(file=buf, width=200, color_system=None))
    for ns in (argparse.Namespace(action="list"),
               argparse.Namespace(action="list", provider="", every=False, check=False, all_models=False),
               argparse.Namespace(action="list", provider="xai", every=False, check=False, all_models=False)):
        assert models_mod.cmd_models(ns) == 1
    assert called == [] and "no management key" in buf.getvalue()


def test_bare_models_list_output_is_unchanged_on_an_xai_home(monkeypatch):
    """source: spec the build brief 2026-10-19 (the xAI path unchanged)"""
    from types import SimpleNamespace

    from xlii.cmds.provision import models as models_mod

    cfg = SimpleNamespace(management_api_key="m", home={},
                          get_model_for_role=lambda r: {"orchestrator": "grok-4"}.get(r, ""))
    monkeypatch.setattr(models_mod, "discover_team_id", lambda c: "team")
    monkeypatch.setattr(models_mod, "discover_models", lambda mk, team, chat_keys: ["grok-4", "grok-3"])
    buf = io.StringIO()
    monkeypatch.setattr(models_mod, "console", Console(file=buf, width=200, color_system=None))
    assert models_mod._models_list(cfg, []) == 0
    assert buf.getvalue() == ("2 model(s) available:\n"
                              "  · grok-3\n"
                              "  · grok-4  ←  orch\n")


def test_home_models_reads_xai_through_bootstraps_one_fetch(monkeypatch):
    """source: spec the build brief 2026-10-19 (xAI home: keep today's path, routed through the same module)"""
    from types import SimpleNamespace

    import xlii.bootstrap as B

    seen = []

    def fetch(keys, mgmt):
        seen.append((keys, mgmt))
        return {"data": [{"id": "grok-4", "context_length": 256000}, {"id": "grok-3"}]}, None

    monkeypatch.setattr(B, "_request_models_json", fetch)
    cfg = SimpleNamespace(api_base_url=lambda: "https://api.x.ai/v1", api_host=lambda: "api.x.ai",
                          key_pairs=lambda: [SimpleNamespace(api_key="xai-k")],
                          management_api_key="")
    models = PM.home_models(cfg)
    assert seen == [(["xai-k"], "")]
    assert [(m.id, m.input_limit) for m in models] == [("grok-3", None), ("grok-4", 256000)]

    monkeypatch.setattr(B, "_request_models_json", lambda keys, mgmt: (None, "401: bad xai-k"))
    with pytest.raises(PM.ModelListError) as e:
        PM.home_models(cfg, fresh=True)
    assert e.value.reason == PM.KEY


# --------------------------------------------------------------------------- #
#  pickers
# --------------------------------------------------------------------------- #


def test_pick_note_warns_when_the_live_list_lacks_the_model_and_never_raises(monkeypatch):
    """source: spec the build brief 2026-10-19 (validate the model against the live list: warn, never block)"""
    wire = Wire((200, {"data": [{"id": "claude-sonnet-4-5-20250929"}, {"id": "llama3.2:latest"}]}))
    row = _row()
    warn, text = PM.pick_note(row, "k9", http_client=wire.httpx())
    assert warn and "'k9' is not in kimi's live list (2 models)" in text
    assert PM.pick_note(row, "claude-sonnet-4-5", http_client=wire.httpx())[0] is False
    assert PM.pick_note(row, "llama3.2", http_client=wire.httpx())[0] is False

    PM.forget_cache()
    bad = Wire((401, {"error": "no"}))
    warn, text = PM.pick_note(row, "k9", http_client=bad.httpx())
    assert not warn and "not checked" in text

    monkeypatch.setattr(PM, "resolve_gig_key", lambda name, env: "")
    assert PM.pick_note(row, "k9", http_client=wire.httpx()) is None    # no key: nothing to ask


def test_gigwork_add_with_a_model_warns_when_it_is_not_listed(tmp_path, monkeypatch):
    """source: spec the build brief 2026-10-19 (/gigwork add <name> --model warns, never blocks)"""
    import xlii.config as C
    from tests.helpers import make_agent
    from xlii.chat_backend import gig_providers
    from xlii.repl_cmds.gigwork import _gigwork_handler

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "config.json")
    C.GlobalConfig().save()
    agent = make_agent(tmp_path)
    agent.cfg = C.GlobalConfig.load()
    monkeypatch.setattr(PM, "list_models", lambda provider, **kw: [PM.ModelInfo("deepseek-chat")])
    buf = io.StringIO()
    con = Console(file=buf, width=200, color_system=None)
    assert _gigwork_handler("/gigwork add deepseek --model deepseek-v9",
                            {"console": con, "agent": agent, "state": None})
    out = buf.getvalue()
    assert "added" in out and "'deepseek-v9' is not in deepseek's live list" in out
    assert gig_providers(C.GlobalConfig.load())["deepseek"].model == "deepseek-v9"   # kept


def test_setup_with_provider_model_warns_when_it_is_not_listed(tmp_path, monkeypatch):
    """source: spec the build brief 2026-10-19 (xlii setup --provider X --model warns, never blocks)"""
    import xlii.config as C
    from xlii.cmds.provision import setup as setup_mod

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("XAI_MANAGEMENT_API_KEY", raising=False)
    monkeypatch.setattr(setup_mod, "_install_companion_persona", lambda console_, **_: "mojo")
    monkeypatch.setattr("xlii.interactive.installed_defaults", lambda: [])
    monkeypatch.setattr(PM, "list_models", lambda provider, **kw: [PM.ModelInfo("k3")])
    buf = io.StringIO()
    monkeypatch.setattr(setup_mod, "console", Console(file=buf, width=200, color_system=None))
    rc = setup_mod.cmd_setup(argparse.Namespace(provider="kimi", model="k9", workers=8,
                                                expire_days=180, force=False, journal=""))
    assert rc == 0
    assert "'k9' is not in kimi's live list" in buf.getvalue()
    assert C.GlobalConfig.load().gigwork["providers"]["kimi"]["model"] == "k9"


# --------------------------------------------------------------------------- #
#  REPL and doctor
# --------------------------------------------------------------------------- #


def test_slash_model_list_provider_mirrors_the_cli(monkeypatch):
    """source: spec the build brief 2026-10-19 (mirror it on the REPL's /models)"""
    from types import SimpleNamespace

    from xlii.repl_cmds.code import _model_handler

    monkeypatch.setattr(PM, "list_models", lambda provider, **kw: _gem_live())
    buf = io.StringIO()
    con = Console(file=buf, width=200, color_system=None)
    agent = SimpleNamespace(cfg=_cfg(gemini=_GEM))
    assert _model_handler("/models --list --provider gemini --check", {"agent": agent, "console": con})
    out = buf.getvalue()
    assert "Google says 2,000,000 in" in out and PM.PRICES_NOTE in out


def test_doctor_online_hints_caps_disagreements_for_native_rows(monkeypatch):
    """source: spec the build brief 2026-10-19 (doctor --online runs the caps check for configured native rows, as a hint)"""
    from xlii.doctor import _caps_check_notes

    monkeypatch.setattr(PM, "list_models", lambda provider, **kw: _gem_live())
    lines = _caps_check_notes(_row(kind="gemini_native", name="gemini"))
    text = "\n".join(lines)
    assert "disagreement(s)" in text and "Google says 2,000,000 in" in text
    assert PM.PRICES_NOTE in text
    assert _caps_check_notes(_row()) == []                # openai_compat: no table

    def dark(provider, **kw):
        raise PM.ModelListError("gemini: house is DARK", reason=PM.DARK)

    monkeypatch.setattr(PM, "list_models", dark)
    assert "house is DARK" in "\n".join(_caps_check_notes(_row(kind="gemini_native", name="gemini")))


def test_models_list_parser_takes_the_provider_flags():
    """source: shape"""
    from xlii.cli import build_parser

    ns = build_parser().parse_args(["models", "list", "--provider", "kimi", "--check", "--all-models"])
    assert (ns.provider, ns.check, ns.all_models, ns.every) == ("kimi", True, True, False)
    assert build_parser().parse_args(["models", "list", "--all"]).every is True


def test_all_lists_every_configured_provider_and_names_each_failure(monkeypatch):
    """source: spec the build brief 2026-10-19 (--all lists every configured provider)"""
    from types import SimpleNamespace

    def fake(provider, **kw):
        if provider.name == "gemini":
            raise PM.ModelListError("gemini: the key was refused (401)", reason=PM.KEY)
        return [PM.ModelInfo("k3")]

    monkeypatch.setattr(PM, "list_models", fake)
    monkeypatch.setattr(PM, "home_models", lambda cfg, **kw: [PM.ModelInfo("grok-4")])
    cfg = _cfg(gemini=_GEM, kimi=_KIMI)
    lines, code = PM.report(cfg, every=True)
    text = "\n".join(lines)
    assert code == 0
    assert "kimi" in text and "· k3" in text and "gemini: the key was refused (401)" in text
    assert "xai" not in text                              # the home has no keys here

    cfg.key_pairs = lambda: [SimpleNamespace(api_key="xai-k")]
    cfg.api_host = lambda: "api.x.ai"
    lines, _ = PM.report(cfg, every=True)
    assert lines[0].startswith("[bold]xai[/bold]") and "· grok-4" in "\n".join(lines)
