"""Claude ACP adapter: Zed's claude-code-acp, else headless claude -p."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.acp_client import AcpError
from xlii.harness.acp_session import (
    ACP_PROFILES,
    CLAUDE_ACP_ADAPTER,
    resolve_acp_argv,
)
from xlii.harness.delegate import run_delegate


@pytest.mark.parametrize("mode", ["agent", "plan", "ask"])
def test_run_delegate_claude_without_adapter_goes_headless(monkeypatch, tmp_path, mode):
    """source: live 2026-11-01 — the router's claude lane failed "unknown command acp"
    """
    monkeypatch.setattr("xlii.harness.acp_session.shutil.which", lambda name: None)
    monkeypatch.delenv("XLII_CLAUDE_ACP_BIN", raising=False)
    calls = []

    def fake_run_ask(name, brief, **kw):
        calls.append({"name": name, "mode": kw.get("mode"), "brief": brief})
        return SimpleNamespace(text="headless ok", error=None, model="claude-sonnet-4-6")

    monkeypatch.setattr("xlii.harness.delegate.run_ask", fake_run_ask)

    class BoomSession:
        def __init__(self, *a, **k):
            raise AssertionError("ACP spawned")

    monkeypatch.setattr("xlii.harness.delegate.AcpHarnessSession", BoomSession)
    result = run_delegate("claude", "do the thing", mode=mode, project_root=tmp_path)
    assert result.error is None
    assert result.harness == "claude"
    assert len(calls) == 1
    assert calls[0]["mode"] == mode


def test_resolve_acp_argv_claude_uses_adapter_on_path(monkeypatch):
    """source: live 2026-11-01 — the router's claude lane failed "unknown command acp"
    """
    monkeypatch.delenv("XLII_CLAUDE_ACP_BIN", raising=False)
    monkeypatch.setattr(
        "xlii.harness.acp_session.shutil.which",
        lambda name: "/opt/bin/claude-code-acp" if name == CLAUDE_ACP_ADAPTER else None,
    )
    assert resolve_acp_argv("claude") == ["/opt/bin/claude-code-acp"]


def test_claude_acp_env_override_beats_path(tmp_path, monkeypatch):
    """source: invariant XLII_CLAUDE_ACP_BIN beats PATH when the file exists"""
    adapter = tmp_path / "claude-code-acp"
    adapter.write_text("#!/bin/sh\n")
    adapter.chmod(0o755)
    other = "/opt/other/claude-code-acp"
    monkeypatch.setattr("xlii.harness.acp_session.shutil.which", lambda name: other)
    monkeypatch.setenv("XLII_CLAUDE_ACP_BIN", str(adapter))
    assert resolve_acp_argv("claude") == [str(adapter)]

    monkeypatch.setenv("XLII_CLAUDE_ACP_BIN", str(tmp_path / "missing"))
    assert resolve_acp_argv("claude") == [other]


def test_resolve_acp_argv_claude_without_adapter_names_install(monkeypatch):
    """source: live 2026-11-01 — the router's claude lane failed "unknown command acp"
    """
    monkeypatch.delenv("XLII_CLAUDE_ACP_BIN", raising=False)
    monkeypatch.setattr("xlii.harness.acp_session.shutil.which", lambda name: None)
    with pytest.raises(AcpError) as ei:
        resolve_acp_argv("claude")
    msg = str(ei.value)
    assert "claude-code-acp" in msg
    assert "\n" not in msg


def test_claude_never_resolves_to_claude_acp(monkeypatch):
    """source: invariant claude ACP argv is the adapter binary with no acp suffix"""
    monkeypatch.delenv("XLII_CLAUDE_ACP_BIN", raising=False)
    monkeypatch.setattr(
        "xlii.harness.acp_session.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )
    assert resolve_acp_argv("claude") == ["/usr/bin/claude-code-acp"]
    assert "acp" not in ACP_PROFILES["claude"].argv_suffix


def test_run_delegate_claude_with_adapter_uses_acp(tmp_path, monkeypatch):
    """source: invariant claude run_delegate uses ACP when the adapter is present"""
    adapter = tmp_path / "claude-code-acp"
    adapter.write_text("#!/bin/sh\n")
    adapter.chmod(0o755)
    monkeypatch.setenv("XLII_CLAUDE_ACP_BIN", str(adapter))
    recorded = {}

    class FakeSession:
        def __init__(self, harness, **kw):
            recorded["harness"] = harness
            recorded["kw"] = kw

        def run(self, task):
            recorded["task"] = task
            return SimpleNamespace(
                text="acp ok",
                error=None,
                files_touched=[],
                stop_reason="",
                notes=[],
            )

    monkeypatch.setattr("xlii.harness.delegate.AcpHarnessSession", FakeSession)

    def boom(*a, **k):
        raise AssertionError("run_ask called")

    monkeypatch.setattr("xlii.harness.delegate.run_ask", boom)
    result = run_delegate("claude", "do it", project_root=tmp_path)
    assert recorded["harness"] == "claude"
    assert recorded["task"] == "do it"
    assert result.error is None
    assert result.text == "acp ok"
    assert result.harness == "claude"


@pytest.mark.parametrize("permission,want", [("reject", "ask"), ("ask", "ask"), ("allow", "agent")])
def test_headless_claude_never_skips_permissions_for_a_caller_that_refuses_writes(monkeypatch, tmp_path,
                                                                                  permission, want):
    """source: invariant headless claude agent mode skips every permission, so only an allow caller gets it (goldfish review 2026-11-01)"""
    monkeypatch.setattr("xlii.harness.acp_session.shutil.which", lambda name: None)
    monkeypatch.delenv("XLII_CLAUDE_ACP_BIN", raising=False)
    seen: dict = {}

    def fake_run_ask(name, brief, **kw):
        seen["mode"] = kw.get("mode")
        return SimpleNamespace(error=None, text="ok", model="claude-sonnet-4-6")

    monkeypatch.setattr("xlii.harness.delegate.run_ask", fake_run_ask)
    run_delegate("claude", "edit", mode="agent", permission=permission, project_root=tmp_path)
    assert seen["mode"] == want
