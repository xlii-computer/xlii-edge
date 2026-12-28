"""agy never runs on a personal Google login (speak-easy #18, xlii/harness/agy_login.py)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import coding_router as CR
from xlii.acp_client import AcpError
from xlii.harness import agy_login, agy_sdk
from xlii.harness.acp_session import resolve_acp_argv
from xlii.harness.brief import HarnessBrief
from xlii.harness.detect import HARNESS_SPECS


def _token(tmp_path: Path, monkeypatch, method: str | None) -> Path:
    """agy's sign-in file with *method* as its auth_method (None = no file)."""
    path = tmp_path / agy_login.TOKEN_NAME
    if method is not None:
        path.write_text(json.dumps({"token": {}, "auth_method": method, "id_token_email": "x"}),
                        encoding="utf-8")
    monkeypatch.setattr(agy_login, "token_path", lambda: path)
    return path


def _agy_bin(tmp_path: Path, monkeypatch) -> Path:
    b = tmp_path / "agy"
    b.write_text("")
    monkeypatch.setenv("XLII_AGY_BIN", str(b))
    return b


def _driver(tmp_path: Path, monkeypatch, driver: str) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"agy_driver": driver}))
    monkeypatch.setattr("xlii.config.GLOBAL_CONFIG_FILE", cfg)


def test_a_consumer_login_is_refused_and_the_refusal_names_the_key_route(tmp_path, monkeypatch):
    """source: live desk agy 1.5.14 sign-in file, auth_method "consumer" on the owner's personal login, 2026-11-25"""
    _token(tmp_path, monkeypatch, "consumer")
    assert agy_login.login_method() == "consumer"
    refusal = agy_login.cli_refusal()
    assert "personal Google account" in refusal
    assert "§6" in refusal
    assert '"agy_driver": "sdk"' in refusal and "xlii auth set gig GEMINI_API_KEY" in refusal


@pytest.mark.parametrize("content", [None, "not json", json.dumps(["x"]), json.dumps({"auth_method": 3})])
def test_no_readable_login_is_refused_too(tmp_path, monkeypatch, content):
    """source: invariant xlii does not find out which Google login agy would use by running agy"""
    path = _token(tmp_path, monkeypatch, None)
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert agy_login.login_method() == ""
    assert "cannot tell which Google login" in agy_login.cli_refusal()


def test_a_login_known_not_to_be_consumer_runs(tmp_path, monkeypatch):
    """source: spec speak-easy #18 "Any call on oauth-personal: turn it off" — only the consumer login is barred"""
    _token(tmp_path, monkeypatch, "API_Key")
    assert agy_login.login_method() == "api_key"
    assert agy_login.cli_refusal() == ""


def test_the_acp_bridge_argv_is_refused_on_a_personal_login(tmp_path, monkeypatch):
    """source: owner 2026-11-25 "it would terrible to lose the subscription over someting like this. so id rather be compliant\""""
    _token(tmp_path, monkeypatch, "consumer")
    _agy_bin(tmp_path, monkeypatch)
    with pytest.raises(AcpError, match="agy CLI refused"):
        resolve_acp_argv("agy")


def test_the_bridge_spawns_no_agy_on_a_personal_login(tmp_path, monkeypatch):
    """source: invariant python -m xlii.agy_acp run on its own still never starts agy on a personal login"""
    from xlii.agy_acp import AgyAcpAgent, _AgySession

    _token(tmp_path, monkeypatch, "consumer")
    spawned: list = []
    agent = AgyAcpAgent(cli_path="agy", popen=lambda *a, **k: spawned.append(a))
    sess = _AgySession(session_id="s", cwd=str(tmp_path), mode="agent", model="gemini-4-neon-xhigh")
    with pytest.raises(RuntimeError, match="agy CLI refused"):
        agent._ensure_proc(sess, "auto")
    assert spawned == []


def test_agy_print_mode_spawns_nothing_on_a_personal_login(tmp_path, monkeypatch):
    """source: invariant the one-shot agy -p harness never starts agy on a personal login"""
    from xlii.harness import agy as agy_harness

    _token(tmp_path, monkeypatch, "consumer")
    _agy_bin(tmp_path, monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("agy spawned"))
    res = agy_harness.run_ask(HarnessBrief(question="t", project_root=tmp_path))
    assert res.text == "" and "agy CLI refused" in (res.error or "")


def test_the_sdk_fallback_says_the_cli_is_refused_not_that_it_runs(tmp_path, monkeypatch):
    """source: invariant the SDK driver's fallback note never promises the agy CLI where its login is refused"""
    _token(tmp_path, monkeypatch, "consumer")
    line = agy_sdk.fallback_line("no Gemini API key")
    assert "the agy CLI is refused too" in line and "runs on the agy CLI" not in line


def test_the_router_lane_is_signed_out_and_skipped_on_a_personal_login(tmp_path, monkeypatch):
    """source: spec speak-easy #18 "sarah's agy lane out of the router until step 3 is done\""""
    _token(tmp_path, monkeypatch, "consumer")
    _agy_bin(tmp_path, monkeypatch)
    _driver(tmp_path, monkeypatch, "cli")
    st = CR.lane_status("agy", SimpleNamespace(), cooling={})
    assert st.found and st.signed_in is False and not st.usable
    assert st.detail == agy_login.LANE_LINE
    rc = CR.RouterConfig(seats=["sarah"], lanes=["agy", "grok"])
    grok = CR.LaneStatus("grok", True, True)
    choice = CR.choose("edit", rc, [st, grok])
    assert choice.lanes == ["grok"]
    assert [lane for lane, _ in choice.skipped] == ["agy"]


def test_the_router_lane_runs_on_the_sdk_driver_with_a_key_even_on_a_personal_login(tmp_path, monkeypatch):
    """source: spec speak-easy #18 "Move it to GEMINI_API_KEY (Google AI Studio)" — the SDK driver's key route"""
    _token(tmp_path, monkeypatch, "consumer")
    _agy_bin(tmp_path, monkeypatch)
    monkeypatch.setattr(agy_login, "sdk_ready", lambda: "")
    st = CR.lane_status("agy", SimpleNamespace(), cooling={})
    assert st.usable and st.signed_in is not False


def test_sdk_ready_needs_the_knob_the_sdk_and_a_key(tmp_path, monkeypatch):
    """source: invariant the agy lane counts as the SDK's only when the SDK driver would open the session"""
    _driver(tmp_path, monkeypatch, "cli")
    assert "agy_driver" in agy_login.sdk_ready()
    _driver(tmp_path, monkeypatch, "sdk")
    monkeypatch.setattr(agy_login.importlib.util, "find_spec", lambda name: None)
    assert "not installed" in agy_login.sdk_ready()
    monkeypatch.setattr(agy_login.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(agy_sdk, "gemini_key", lambda: "")
    assert "no Gemini API key" in agy_login.sdk_ready()
    monkeypatch.setattr(agy_sdk, "gemini_key", lambda: "k")
    assert agy_login.sdk_ready() == ""


def test_a_first_switch_on_does_not_seed_agy_on_a_personal_login(tmp_path, monkeypatch):
    """source: invariant the router never offers itself a lane xlii refuses to run"""
    _token(tmp_path, monkeypatch, "consumer")
    monkeypatch.setattr(agy_login, "sdk_ready", lambda: "agy_driver is not \"sdk\"")
    monkeypatch.setattr(CR, "harness_found", lambda name: name in ("agy", "grok"))
    assert CR.seed_lanes(SimpleNamespace(onboard={})) == ["grok"]
    monkeypatch.setattr(agy_login, "sdk_ready", lambda: "")
    assert CR.seed_lanes(SimpleNamespace(onboard={})) == ["grok", "agy"]


def test_setup_names_the_key_route_wherever_agy_is_offered(tmp_path, monkeypatch):
    """source: spec speak-easy #18 "its setup should require the API-key or Cloud route and say why\""""
    from xlii.onboard_discover import Discovery, discovery_lines

    assert HARNESS_SPECS["agy"].auth_hint == agy_login.AUTH_HINT
    assert "GEMINI_API_KEY" in agy_login.AUTH_HINT and "personal Google login" in agy_login.AUTH_HINT
    _token(tmp_path, monkeypatch, "consumer")
    monkeypatch.setattr(agy_login, "sdk_ready", lambda: "agy_driver is not \"sdk\"")
    lines = discovery_lines(Discovery(harnesses=[{"name": "agy", "binary": "agy", "path": "/x/agy"}]))
    assert f"  → agy: {agy_login.LANE_LINE}" in lines
    monkeypatch.setattr(agy_login, "sdk_ready", lambda: "")
    lines = discovery_lines(Discovery(harnesses=[{"name": "agy", "binary": "agy", "path": "/x/agy"}]))
    assert not any(line.startswith("  → agy:") for line in lines)
