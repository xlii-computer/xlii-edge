"""Security audit 2026-11, rank 9 and the S3 follow-ups
(proposals/security-audit-2026-11.md).

Rank 9: DARK was not a boundary — plugin HTTP to a model API, every harness,
ACP agents, the agy SDK's CLI fallback and instruments went on running. Now a
DARK house refuses model traffic on each of those paths before anything is
sent or started. The S3 follow-ups: a durable job's step runs on a scrubbed
env, and the farm room's ad reads the XMPP password from the owner's env file
instead of an inherited secret. Every value below is synthetic.
"""

from __future__ import annotations

import subprocess

import pytest


@pytest.fixture
def dark(monkeypatch):
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")


@pytest.fixture
def no_spawn(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a process was started while the house is DARK")

    monkeypatch.setattr(subprocess, "Popen", boom)


def test_a_model_api_is_known_by_its_host_never_a_lookalike():
    """source: spec proposals/security-audit-2026-11.md (rank 9: execute_http_action refuses model cards on DARK)"""
    from xlii.power import is_model_url

    for url in ("https://api.x.ai/v1/chat/completions", "https://api.openai.com/v1/responses",
                "https://eu.api.openai.com/v1/x", "https://generativelanguage.googleapis.com/v1beta/models",
                "https://integrate.api.nvidia.com/v1/chat", "https://router.huggingface.co/v1/x",
                "https://api.cloudflare.com/client/v4/accounts/abc/ai/run/@cf/x"):
        assert is_model_url(url), url
    for url in ("https://export.arxiv.org/api/query", "https://api.cloudflare.com/client/v4/zones",
                "https://api.x.ai.attacker.example/v1", "https://notapi.openai.com.evil.example/x", "", "nonsense"):
        assert not is_model_url(url), url


def test_a_dark_house_sends_no_card_request_to_a_model_api(dark, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md (rank 9: plugin HTTP to a model API on DARK)"""
    from xlii import plugin_call
    from xlii.plugin_manifest import ActionSpec

    sent: list = []
    monkeypatch.setattr(plugin_call, "_open_plugin_url", lambda req, timeout, check_host=True: sent.append(req.full_url))
    model = ActionSpec(id="chat", description="", method="GET", url="https://api.openai.com/v1/models")
    code, body, err = plugin_call.execute_http_action(model, {})
    assert "house is DARK" in err and "nothing was sent" in err and sent == []
    plain = ActionSpec(id="q", description="", method="GET", url="https://export.arxiv.org/api/query")
    try:
        plugin_call.execute_http_action(plain, {})
    except Exception:  # noqa: BLE001 — the fake opener returns no response; reaching it is the point
        pass
    assert sent == ["https://export.arxiv.org/api/query"]          # not model traffic: DARK lets it go


MODEL_SCRIPTS = ("gemini_image", "gemini_music", "gemini_sandbox", "gemini_speech", "gemini_study",
                 "gemini_video", "grok_video", "hosted_ai", "muse_image", "slopcannon", "mugshots")


def test_every_model_script_says_so_and_a_local_one_does_not():
    """source: invariant every shipped instrument script that calls a model API declares MODEL_TRAFFIC, so the runner's one check covers it"""
    import importlib

    for m in MODEL_SCRIPTS:
        assert getattr(importlib.import_module(f"xlii.instrument_scripts.{m}"), "MODEL_TRAFFIC", False) is True, m
    for m in ("pillow", "ytdlp", "media_meta", "radio"):
        assert not getattr(importlib.import_module(f"xlii.instrument_scripts.{m}"), "MODEL_TRAFFIC", False), m


def test_a_dark_house_starts_no_model_instrument_and_still_runs_a_local_one(dark):
    """source: spec proposals/security-audit-2026-11.md (rank 9: assert_live in instrument_run)"""
    from xlii.instrument_run import dark_refusal
    from xlii.plugin import stock_markdown
    from xlii.plugin_manifest import parse_manifest

    hosted = parse_manifest(stock_markdown("hosted-image"))
    by_id = {a.id: a for a in hosted.actions}
    refusal = dark_refusal(hosted, by_id["generate"])
    assert "house is DARK" in refusal and "hosted-image.generate" in refusal
    assert dark_refusal(hosted, by_id["set-key"]) == ""             # the local key form sends nothing
    pillow = parse_manifest(stock_markdown("pillow"))
    assert all(dark_refusal(pillow, a) == "" for a in pillow.actions)


def test_a_dark_house_runs_no_harness_and_starts_no_acp_agent(dark, no_spawn, tmp_path):
    """source: spec proposals/security-audit-2026-11.md (rank 9: assert_live in run_delegate, run_ask, AcpClient start; the agy CLI fallback refuses on DARK)"""
    from xlii.acp_client import AcpClient, AcpError
    from xlii.harness.brief import HarnessBrief
    from xlii.harness.delegate import run_delegate
    from xlii.harness.runner import run_ask

    asked = run_ask("codex", HarnessBrief(question="hi"))
    assert "house is DARK" in (asked.error or "")
    delegated = run_delegate("codex", "hi", project_root=tmp_path)
    assert "house is DARK" in (delegated.error or "")
    with pytest.raises(AcpError, match="house is DARK"):
        AcpClient(argv=["agy", "acp"], cwd=str(tmp_path)).start()


def test_a_job_step_runs_without_xlii_secrets_and_keeps_the_vault_key(monkeypatch):
    """source: live 2026-11-01 security audit close: "job_runs popen_kwargs env not scrubbed" (S3 follow-up)"""
    from xlii.job_runs import _StepGroups

    for name, val in (("XAI_MANAGEMENT_API_KEY", "synthetic-mgmt"), ("XMPP_THRONE_PASSWORD", "synthetic-pw"),
                      ("XLII_DAEMON_TOTP_SECRET", "synthetic-totp"), ("XLII_VAULT_KEY", "synthetic-vault"),
                      ("XAI_API_KEY", "synthetic-provider")):
        monkeypatch.setenv(name, val)
    env = _StepGroups("job-1", "owner").popen_kwargs()["env"]
    assert not env.get("XAI_MANAGEMENT_API_KEY") and not env.get("XMPP_THRONE_PASSWORD")
    assert not env.get("XLII_DAEMON_TOTP_SECRET")
    assert env["XLII_VAULT_KEY"] == "synthetic-vault" and env["XAI_API_KEY"] == "synthetic-provider"


def test_the_farm_ad_reads_its_password_from_the_owners_env_file(monkeypatch, tmp_path):
    """source: live 2026-11-01 security audit close: "`xlii ask` child lost XMPP_THRONE_PASSWORD (farm MUC ad)" """
    from xlii import daemon_lifecycle, farm_xmpp

    monkeypatch.delenv("XMPP_THRONE_PASSWORD", raising=False)
    env_file = tmp_path / "fabric.env"
    env_file.write_text("export XMPP_THRONE_PASSWORD='synthetic-from-file'\n")
    monkeypatch.setattr(daemon_lifecycle, "env_file_candidates", lambda: (env_file, tmp_path / "daemon.env"))
    assert farm_xmpp._password("XMPP_THRONE_PASSWORD") == "synthetic-from-file"
    monkeypatch.setenv("XMPP_THRONE_PASSWORD", "synthetic-from-env")
    assert farm_xmpp._password("XMPP_THRONE_PASSWORD") == "synthetic-from-env"     # the env still wins
    assert farm_xmpp._password("NOT_SET_ANYWHERE_PW") == ""
