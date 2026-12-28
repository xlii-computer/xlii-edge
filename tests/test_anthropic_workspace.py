"""The anthropic-workspace-id header: an organization-level Anthropic key (made
outside any workspace) is refused on every request without it (2026-10-22).
One value, ANTHROPIC_WORKSPACE_ID — vault first, environment second, as the
key — rides every Anthropic path, and doctor names both refusals."""

from __future__ import annotations

import json

import httpx2
import pytest

import xlii.chat_backend as CB
import xlii.config as C
import xlii.secondary_ai as SA
from xlii.anthropic_native import AnthropicNativeBackend
from xlii.chat_backend import GigError, gig_providers, resolve_gig_backend

_NOT_SCOPED = ("This API key is not scoped to a workspace, so this request must include the "
               "anthropic-workspace-id header with the ID of the workspace to use. Add the "
               "header, or use an API key that is scoped to a workspace.")


@pytest.fixture(autouse=True)
def _no_vault(monkeypatch):
    """Gig keys from the environment only, unless a test stocks the vault."""
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {})
    monkeypatch.delenv("ANTHROPIC_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("ANTHROPIC_CUSTOM_HEADERS", raising=False)


def _wire(seen: list, status: int = 200, body: dict | None = None):
    """An httpx2 client that records each request and answers ``body``."""

    def handler(request):
        seen.append({k.lower(): v for k, v in request.headers.items()})
        if status != 200:
            return httpx2.Response(status, json={
                "type": "error", "error": {"type": "invalid_request_error", "message": _NOT_SCOPED}})
        return httpx2.Response(200, json=body or {
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-4-8",
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1}})

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def _native(seen: list, workspace_id: str = "", **kw) -> AnthropicNativeBackend:
    return AnthropicNativeBackend(label="claude", model="claude-opus-4-8", api_key="test-key",
                                  base_url="https://api.anthropic.com/v1",
                                  workspace_id=workspace_id, http_client=_wire(seen, **kw))


def _cfg() -> C.GlobalConfig:
    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {
        "claude": {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
                   "api_key_env": "ANTHROPIC_TEST_KEY", "model": "claude-opus-4-8"},
        "compat": {"base_url": "https://api.anthropic.com/v1/",
                   "api_key_env": "ANTHROPIC_TEST_KEY", "model": "claude-sonnet-5"},
        "kimi": {"base_url": "https://api.moonshot.ai/v1",
                 "api_key_env": "KIMI_TEST_KEY", "model": "kimi-latest"},
    }}
    return cfg


def test_a_workspace_id_rides_every_native_request_and_none_sends_no_header():
    """source: owner 2026-10-22 "add the workspace header support to xlii" — after an org-level key was refused with "must include the anthropic-workspace-id header\""""
    seen: list = []
    _native(seen, "wrkspc_01abc").create(messages=[{"role": "user", "content": "hi"}])
    _native(seen).create(messages=[{"role": "user", "content": "hi"}])
    assert seen[0]["anthropic-workspace-id"] == "wrkspc_01abc"
    assert "anthropic-workspace-id" not in seen[1]


def test_the_workspace_comes_from_the_vault_before_the_environment(monkeypatch):
    """source: invariant ANTHROPIC_WORKSPACE_ID resolves as the gig keys do — the vault's gig slot first, the environment second"""
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_env")
    assert CB.anthropic_workspace_id() == "wrkspc_env"
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {"ANTHROPIC_WORKSPACE_ID": "wrkspc_vault"})
    assert CB.anthropic_workspace_id() == "wrkspc_vault"
    assert CB.anthropic_workspace_headers() == {"anthropic-workspace-id": "wrkspc_vault"}


def test_anthropic_rows_get_the_workspace_and_other_endpoints_never_see_it(monkeypatch):
    """source: invariant the workspace header goes to Anthropic's API only (native kind or the compat layer on api.anthropic.com), never to another provider"""
    monkeypatch.setenv("ANTHROPIC_TEST_KEY", "test-key")
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_01abc")
    cfg = _cfg()
    assert resolve_gig_backend(cfg, "claude").workspace_id == "wrkspc_01abc"
    compat = resolve_gig_backend(cfg, "compat")._chat.default_headers
    assert compat.get("anthropic-workspace-id") == "wrkspc_01abc"
    assert "anthropic-workspace-id" not in resolve_gig_backend(cfg, "kimi")._chat.default_headers
    providers = gig_providers(cfg)
    assert providers["claude"].is_anthropic and providers["compat"].is_anthropic
    assert not providers["kimi"].is_anthropic


def test_the_configured_workspace_wins_over_anthropic_custom_headers(monkeypatch):
    """source: invariant an environment variable never replaces the configured workspace, as it never replaces the key"""
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "Anthropic-Workspace-Id: wrkspc_ambient")
    seen: list = []
    _native(seen, "wrkspc_01abc").create(messages=[{"role": "user", "content": "hi"}])
    assert seen[0]["anthropic-workspace-id"] == "wrkspc_01abc"


def test_the_org_key_refusal_names_the_store_command():
    """source: live 2026-10-22 an org-level key on api.anthropic.com answered 400 "This API key is not scoped to a workspace…" on messages, count_tokens and models"""
    with pytest.raises(GigError) as err:
        _native([], status=400).create(messages=[{"role": "user", "content": "hi"}])
    text = str(err.value)
    assert "request refused (400)" in text
    assert "xlii auth set gig ANTHROPIC_WORKSPACE_ID" in text
    assert "a key made inside a workspace" in text


def test_a_bad_workspace_id_gets_its_own_fix():
    """source: live 2026-10-22 anthropic-workspace-id: default answered 400 "anthropic-workspace-id header must be a valid workspace ID.\""""
    fix = CB.anthropic_workspace_fix("anthropic-workspace-id header must be a valid workspace ID.")
    assert "is not a workspace ID this key reaches" in fix
    assert CB.anthropic_workspace_fix("some other 400") == ""


def test_consult_sends_the_workspace_and_names_the_fix(monkeypatch):
    """source: invariant /consult's raw Anthropic call sends the same workspace header the turn does"""
    monkeypatch.setattr(SA, "GlobalConfig", type("G", (), {
        "load": staticmethod(lambda: type("P", (), {"pricing": {}})())}))
    monkeypatch.setenv("ANTHROPIC_TEST_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_01abc")
    sent: list = []

    class _Resp:
        def read(self):
            return json.dumps({"content": [{"type": "text", "text": "ok"}],
                               "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _urlopen(req, timeout=0):
        sent.append({k.lower(): v for k, v in req.header_items()})
        return _Resp()

    monkeypatch.setattr(SA.urllib.request, "urlopen", _urlopen)
    SA.query_with_profile(None, "hi", profile={"provider": "anthropic", "model": "claude-x",
                                               "api_key_env": "ANTHROPIC_TEST_KEY"})
    assert sent[0]["anthropic-workspace-id"] == "wrkspc_01abc"


# --------------------------------------------------------------------------- #
#  doctor
# --------------------------------------------------------------------------- #

def _doctor(monkeypatch, *, online: bool, status: int = 200, http_status: int = 400):
    """Run doctor's Anthropic check over the test config; the SDK's wire is a mock."""
    import xlii.anthropic_native as AN
    from xlii.doctor import _anthropic_findings

    monkeypatch.setenv("ANTHROPIC_TEST_KEY", "test-key")
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    seen: list = []

    def handler(request):
        seen.append({k.lower(): v for k, v in request.headers.items()})
        if status == 200:
            return httpx2.Response(200, json={"data": [], "has_more": False,
                                              "first_id": None, "last_id": None})
        message = _NOT_SCOPED if status == 400 else "invalid x-api-key"
        kind = "invalid_request_error" if status == 400 else "authentication_error"
        return httpx2.Response(status, json={"type": "error",
                                             "error": {"type": kind, "message": message}})

    real = AN.AnthropicNativeBackend

    class _Mocked(real):
        def __init__(self, **kw):
            super().__init__(**kw, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))

    monkeypatch.setattr(AN, "AnthropicNativeBackend", _Mocked)
    out: list = []
    _anthropic_findings(gig_providers(_cfg()), online,
                        lambda m: out.append(("ok", m, "")),
                        lambda m, fix="", cmd="": out.append(("warn", m, fix)),
                        lambda m, fix="", cmd="": out.append(("bad", m, fix)))
    return out, seen


def test_doctor_online_names_an_org_level_key_and_the_fix(monkeypatch):
    """source: owner 2026-10-22 "also add something in doctor for this" — the org-level key refused every turn while doctor said key set"""
    out, seen = _doctor(monkeypatch, online=True, status=400)
    assert len(seen) == 1  # one probe per key, though two rows share it
    [(sev, msg, fix)] = out
    assert sev == "bad" and "$ANTHROPIC_TEST_KEY" in msg and "(400)" in msg
    assert "xlii auth set gig ANTHROPIC_WORKSPACE_ID" in fix


def test_doctor_online_names_a_revoked_key(monkeypatch):
    """source: live 2026-10-22 a revoked key answered 401 "invalid x-api-key" on every turn while doctor said key set"""
    out, _ = _doctor(monkeypatch, online=True, status=401)
    [(sev, msg, fix)] = out
    assert sev == "bad" and "refused (401)" in msg
    assert "xlii auth set gig ANTHROPIC_TEST_KEY" in fix


def test_doctor_online_accepts_a_key_and_sends_the_workspace(monkeypatch):
    """source: invariant doctor's probe sends the headers a turn sends, so its verdict is the turn's"""
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_01abc")
    out, seen = _doctor(monkeypatch, online=True, status=200)
    assert seen[0]["anthropic-workspace-id"] == "wrkspc_01abc"
    assert ("ok", "anthropic key $ANTHROPIC_TEST_KEY accepted · workspace wrkspc_01abc", "") in out


def test_doctor_offline_never_calls_and_flags_a_value_that_is_no_workspace_id(monkeypatch):
    """source: live 2026-10-22 the literal "default" is refused as a workspace ID; offline doctor stays offline"""
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "default")
    out, seen = _doctor(monkeypatch, online=False)
    assert seen == []
    [(sev, msg, fix)] = out
    assert sev == "warn" and "starts wrkspc_" in msg


def test_a_row_made_inside_a_workspace_sends_no_header_or_its_own_slot():
    """source: live 2026-10-31 — a second key made inside a workspace was refused 404 "Workspace `dc0a4bff-…` not found" under the org key's global ANTHROPIC_WORKSPACE_ID; the same key listed models with no header
    workspace_env "" sends no header; a NAME reads that slot; a row without
    the field keeps the global one; a value that is not a slot name is refused."""
    import types

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_org")
        monkeypatch.setenv("CREDITS_WS", "wrkspc_credits")
        monkeypatch.setenv("ANTHROPIC_TEST_KEY", "test-key")
        cfg = _cfg()
        rows = cfg.gigwork["providers"]
        rows["credits"] = dict(rows["claude"], workspace_env="")
        rows["named"] = dict(rows["claude"], workspace_env="CREDITS_WS")
        assert resolve_gig_backend(cfg, "credits").workspace_id == ""
        assert resolve_gig_backend(cfg, "named").workspace_id == "wrkspc_credits"
        assert resolve_gig_backend(cfg, "claude").workspace_id == "wrkspc_org"
        assert CB.anthropic_workspace_headers(gig_providers(cfg)["credits"]) == {}
        assert CB.anthropic_workspace_id(types.SimpleNamespace()) == "wrkspc_org"
        rows["bad"] = dict(rows["claude"], workspace_env="wrkspc_pasted-id")
        with pytest.raises(GigError, match="workspace_env is an env/vault slot NAME"):
            gig_providers(cfg)
    finally:
        monkeypatch.undo()


def test_gigwork_add_workspace_env_none_writes_an_empty_slot(tmp_path, monkeypatch):
    """source: live 2026-10-31 — the owner's /gigwork add of the credits rows printed the 404 for the global workspace"""
    from tests.helpers import make_agent
    from tests.test_gigwork import _global_cfg_sandbox, _run_cmd

    _global_cfg_sandbox(monkeypatch, tmp_path)
    agent = make_agent(tmp_path)
    agent.cfg = C.GlobalConfig.load()
    handled, out = _run_cmd("/gigwork add anthropic --as claude-credits --key-env CREDITS_KEY "
                            "--workspace-env none", agent)
    assert handled and "gigwork[claude-credits]" in out
    assert gig_providers(C.GlobalConfig.load())["claude-credits"].workspace_env == ""
    handled, out = _run_cmd("/gigwork add anthropic --as x --workspace-env wrkspc_01", agent)
    assert "takes a slot NAME" in out and "x" not in gig_providers(C.GlobalConfig.load())
