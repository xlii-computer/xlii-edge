"""Security audit 2026-11, ranks 2 and 3 (proposals/security-audit-2026-11.md S2, S3).

S2: ``delegate_harness`` agent mode — a harness running its own tools
auto-approved — is refused under a read hire, a seat's guard, or with no owner
present; ask mode still runs. S3: no child process inherits xlii's own secrets;
provider keys stay. Every value below is synthetic.
"""

from __future__ import annotations

import asyncio
import io
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import tools
from xlii.config import GlobalConfig, ProjectConfig
from xlii.tool_context import ToolContext

# The CLI bridge runs only off a personal Google login (speak-easy #18).
pytestmark = pytest.mark.usefixtures("agy_cli_login")

# ------------------------------------------------------------------- S2 ----


def _project(tmp_path: Path) -> ProjectConfig:
    return ProjectConfig(project_root=tmp_path, name="t", collection_id="c",
                         created_at="2026-11-01", local_only=True)


def _ctx(tmp_path: Path, session: SimpleNamespace, **kw) -> ToolContext:
    """A ToolContext with the agent-mode lock derived the way the agent loop does."""
    from xlii.agent import _seat_read_hire
    from xlii.mode_controller import codex_agent_refusal

    refusal = codex_agent_refusal(
        None, None,
        seat_guard=bool(getattr(session, "seat_star", False)),
        read_hire=_seat_read_hire(session))
    return ToolContext(project=_project(tmp_path), clients=None, cfg=GlobalConfig(),
                       codex_agent_refusal=refusal, **kw)


@pytest.fixture
def delegate_calls(monkeypatch):
    """run_delegate replaced by a recorder; the router off; an owner at the prompt."""
    calls: list[dict] = []

    def fake_run_delegate(name, task, **kw):
        calls.append({"name": name, "task": task, **kw})
        return SimpleNamespace(error=None, text="done", files_touched=[])

    monkeypatch.setattr("xlii.harness.delegate.run_delegate", fake_run_delegate)
    monkeypatch.setattr("xlii.coding_router.router_on_for_turn", lambda ctx: False)
    monkeypatch.setattr(tools, "_confirm", lambda prompt: "")
    return calls


def _room(hire: str) -> SimpleNamespace:
    return SimpleNamespace(seat_star=False, seat_room="sarah", seat_room_hire=hire)


def test_read_hire_conductor_agent_mode_is_refused(tmp_path, delegate_calls):
    """source: spec proposals/security-audit-2026-11.md S2 — a read-hire conductor's delegate_harness agent mode is refused and no harness runs"""
    from xlii.tool_handlers.delegate import t_delegate_harness

    res = t_delegate_harness(_ctx(tmp_path, _room("read")),
                             {"harness": "claude", "task": "edit it", "mode": "agent"})
    assert res.is_error
    assert "harness agent mode is not available" in res.content
    assert "read-only" in res.content
    assert delegate_calls == []


def test_house_seat_agent_mode_is_refused_even_with_write_hire(tmp_path, delegate_calls):
    """source: spec proposals/security-audit-2026-11.md S2 — a seat run's guard refuses harness agent mode, as it refuses a Codex agent"""
    from xlii.tool_handlers.delegate import t_delegate_harness

    session = SimpleNamespace(seat_star=True, hire="write")
    res = t_delegate_harness(_ctx(tmp_path, session),
                             {"harness": "claude", "task": "edit it", "mode": "agent"})
    assert res.is_error and "path-guarded" in res.content
    assert delegate_calls == []


def test_owner_absent_agent_mode_is_refused(tmp_path, delegate_calls):
    """source: spec proposals/security-audit-2026-11.md S2 — with no owner present (a house ticket) harness agent mode is refused"""
    from xlii.tool_handlers.delegate import t_delegate_harness

    ctx = _ctx(tmp_path, _room("write"), owner_absent=tools.OWNER_ABSENT_TICKET)
    res = t_delegate_harness(ctx, {"harness": "claude", "task": "edit it", "mode": "agent"})
    assert res.is_error
    assert "no owner present" in res.content and "unmediated by xlii" in res.content
    assert delegate_calls == []


def test_ask_mode_still_runs_with_writes_rejected(tmp_path, delegate_calls):
    """source: spec proposals/security-audit-2026-11.md S2 — ask mode stays allowed under a read hire, with the harness's write requests rejected"""
    from xlii.tool_handlers.delegate import t_delegate_harness

    res = t_delegate_harness(_ctx(tmp_path, _room("read")),
                             {"harness": "claude", "task": "what does it do", "mode": "ask"})
    assert not res.is_error, res.content
    assert len(delegate_calls) == 1
    assert delegate_calls[0]["mode"] == "ask"
    assert delegate_calls[0]["permission"] == "reject"


def test_write_hire_room_with_owner_present_runs_agent_mode(tmp_path, delegate_calls):
    """source: spec proposals/security-audit-2026-11.md S2 — the gate is not a blanket ban: a write-hire room, owner present, free-write turn runs agent mode"""
    from xlii.tool_handlers.delegate import t_delegate_harness

    res = t_delegate_harness(_ctx(tmp_path, _room("write")),
                             {"harness": "claude", "task": "edit it", "mode": "agent"})
    assert not res.is_error, res.content
    assert delegate_calls and delegate_calls[0]["permission"] == "allow"


def test_router_edit_step_is_refused_without_an_owner(tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S2 — the coding router's agent-mode step passes the same gate before any lane runs"""
    from xlii import coding_router as CR

    ran: list[str] = []

    def runner(lane, task, **kw):
        ran.append(lane)
        raise AssertionError("no lane may run")

    ctx = SimpleNamespace(cfg=GlobalConfig(), seat_name="sarah", seat_room="", console=None,
                          yolo=False, owner_absent=tools.OWNER_ABSENT_TICKET,
                          codex_agent_refusal="", project=_project(tmp_path))
    content, is_error = CR.run_step(ctx, {"task": "add the test", "kind": "tests"}, runner=runner)
    assert is_error and "agent mode is not available" in content and "no owner present" in content
    assert ran == []


def test_router_edit_step_is_refused_under_a_read_hire(tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S2 — a read-hire seat's router edit step is refused by the shared check"""
    from xlii import coding_router as CR

    monkeypatch.setattr(tools, "_confirm", lambda prompt: "")
    ctx = _ctx(tmp_path, _room("read"))
    content, is_error = CR.run_step(ctx, {"task": "fix it", "kind": "edit"},
                                    runner=lambda *a, **k: pytest.fail("no lane may run"))
    assert is_error and "harness agent mode is not available" in content


# ------------------------------------------------------------------- S3 ----

SCRUBBED = (
    "XAI_MANAGEMENT_API_KEY", "XLII_VAULT_KEY", "XLI_VAULT_KEY", "XLII_DAEMON_KEY",
    "XLII_DAEMON_TOTP_SECRET", "XMPP_DAEMON_PASSWORD", "XMPP_THRONE_PASSWORD",
    "SOME_DB_PASSWORD", "MY_TOTP_ENV", "MY_XMPP_PW",
)
PROVIDER = "ANTHROPIC_API_KEY"


@pytest.fixture
def secrets_env(monkeypatch, tmp_path):
    """Every scrubbed name set to a synthetic value, a daemon.toml naming two
    more (its totp_secret_env and password_env), and a synthetic provider key."""
    from xlii import daemon_gate

    toml = tmp_path / "daemon.toml"
    toml.write_text('[daemon]\njid = "d@x"\npassword_env = "MY_XMPP_PW"\n'
                    '[trust]\ntotp_secret_env = "MY_TOTP_ENV"\n')
    monkeypatch.setattr(daemon_gate, "DEFAULT_CONFIG_PATH", toml)
    monkeypatch.setattr(daemon_gate, "DEFAULT_NOTIFY_CONFIG", tmp_path / "absent-notify.toml")
    for name in SCRUBBED:
        monkeypatch.setenv(name, f"synthetic-{name.lower()}")
    monkeypatch.setenv(PROVIDER, "synthetic-provider-key")
    return toml


def _assert_scrubbed(env: dict) -> None:
    leaked = [n for n in SCRUBBED if env.get(n)]
    assert leaked == [], leaked
    assert env.get(PROVIDER) == "synthetic-provider-key"


def test_scrub_child_env_drops_xlii_secrets_and_keeps_provider_keys(secrets_env):
    """source: spec proposals/security-audit-2026-11.md S3 — scrub_child_env drops the vault, mgmt, daemon, TOTP and password names and keeps provider keys"""
    from xlii.child_env import blank_secrets, scrub_child_env

    _assert_scrubbed(scrub_child_env())
    blanked = blank_secrets()
    assert set(SCRUBBED) <= set(blanked) and set(blanked.values()) == {""}
    assert PROVIDER not in blanked


def test_vault_never_inject_is_scrubbed_too():
    """source: spec proposals/security-audit-2026-11.md S3 — every name the vault never injects is also a name no child inherits"""
    from xlii.child_env import SCRUBBED_NAMES
    from xlii.vault import ENV_VAR, ENV_VAR_LEGACY, NEVER_INJECT

    assert NEVER_INJECT | {ENV_VAR, ENV_VAR_LEGACY} <= SCRUBBED_NAMES


def test_agent_env_is_scrubbed_and_vault_injection_rides_on_top(secrets_env):
    """source: spec proposals/security-audit-2026-11.md S3 — agent_env scrubs the inherited env, then adds what the vault hands this child"""
    from xlii.job_asks import AGENT_VAR, agent_env

    env = agent_env("scribe")
    _assert_scrubbed(env)
    assert env[AGENT_VAR] == "scribe"
    carded = agent_env("dj", inject={"SOULSEEK_PASSWORD": "synthetic-card-pw"})
    assert carded["SOULSEEK_PASSWORD"] == "synthetic-card-pw"
    _assert_scrubbed(carded)


def test_agent_bash_env_is_scrubbed(secrets_env, tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S3 — the agent's bash runs on a scrubbed env plus only the vault-injected values"""
    from xlii.tool_handlers import shell

    seen: dict = {}

    def fake_capture(cmd, cwd, *, timeout, env):
        seen.update(env)
        return SimpleNamespace(stdout="", stderr="", returncode=0, timed_out=False, duration_s=0.0)

    def fake_secrets(_ctx, _cmd):
        import os
        return {**os.environ, "CARD_PASSWORD": "synthetic-card"}, ("synthetic-card",)

    monkeypatch.setattr("xlii.shell_run.capture", fake_capture)
    monkeypatch.setattr(shell, "_env_with_plugin_secrets", fake_secrets)
    ctx = ToolContext(project=_project(tmp_path), clients=None, cfg=GlobalConfig(),
                      subscribed_plugins=["demo"])
    res = shell.t_bash(ctx, {"command": "ls", "intent": "read-only"})
    assert not res.is_error, res.content
    _assert_scrubbed(seen)
    assert seen["CARD_PASSWORD"] == "synthetic-card"


def test_every_harness_adapter_spawns_scrubbed(secrets_env, tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S3 — the claude, codex, gemini, agy, cursor and grok adapters spawn on a scrubbed env"""
    from xlii.harness import agy, claude, codex, cursor, gemini, grok_build
    from xlii.harness.brief import HarnessBrief

    seen: dict[str, dict] = {}

    def fake_run(cmd, **kw):
        seen[Path(cmd[0]).name] = dict(kw.get("env") or {})
        return subprocess.CompletedProcess(cmd, 1, "", "nope")

    monkeypatch.setattr(subprocess, "run", fake_run)
    brief = HarnessBrief(kind="ask", tier="t", question="q", project_root=tmp_path)
    for mod, var in ((codex, "XLII_CODEX_BIN"), (claude, "XLII_CLAUDE_BIN"),
                     (grok_build, "XLII_GROK_BIN"), (cursor, "XLII_CURSOR_AGENT_BIN"),
                     (gemini, "XLII_GEMINI_BIN"), (agy, "XLII_AGY_BIN")):
        fake = tmp_path / f"bin-{mod.__name__.rsplit('.', 1)[-1]}"
        fake.write_text("#!/bin/sh\n")
        fake.chmod(0o755)
        monkeypatch.setenv(var, str(fake))
        mod.run_ask(brief)
    assert len(seen) == 6, sorted(seen)
    for name, env in seen.items():
        _assert_scrubbed(env)


def test_acp_spawns_are_scrubbed(secrets_env, tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S3 — AcpClient and the agy ACP bridge spawn on a scrubbed env"""
    from xlii import acp_client
    from xlii.agy_acp import AgyAcpAgent, _AgySession

    spawned: list[dict] = []

    def fake_popen(argv, **kw):
        spawned.append(dict(kw.get("env") or {}))
        raise OSError("no harness here")

    monkeypatch.setattr(acp_client.subprocess, "Popen", fake_popen)
    with pytest.raises(OSError):
        acp_client.AcpClient(cwd=tmp_path, argv=["true"]).start()

    bridge = AgyAcpAgent(cli_path="agy", stdin=io.StringIO(), stdout=io.StringIO(), popen=fake_popen)
    with pytest.raises(RuntimeError):
        bridge._ensure_proc(_AgySession(session_id="s", cwd=str(tmp_path)), "plan")
    assert len(spawned) == 2
    for env in spawned:
        _assert_scrubbed(env)


def test_instrument_env_scrubs_then_adds_card_and_vault(secrets_env, tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S3 — an instrument's program gets the scrubbed env, then the card's env, then the vault's keys"""
    from xlii import instrument_run as IR

    seen: list[dict] = []

    def fake_run(argv, **kw):
        seen.append(dict(kw.get("env") or {}))
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    monkeypatch.setattr(IR.subprocess, "run", fake_run)
    action = SimpleNamespace(id="a", argv=[sys.executable, "-c", "pass"], detach=False, stdin="",
                             params={}, save=None)
    manifest = SimpleNamespace(plugin_id="demo", transport={"kind": "argv", "env": {"CARD_VAR": "c"}})
    code, _body, err = IR._run_argv(manifest, action, {}, env={"SOULSEEK_PASSWORD": "synthetic-vault"},
                                    timeout=5)
    assert code == 0, err
    (env,) = seen
    _assert_scrubbed(env)
    assert env["CARD_VAR"] == "c" and env["SOULSEEK_PASSWORD"] == "synthetic-vault"


def test_xlii_own_instrument_script_is_handed_only_the_vault_key(secrets_env):
    """source: spec proposals/security-audit-2026-11.md S3 — xlii's own instrument scripts open the vault, so the vault key (only) is passed to them explicitly"""
    from xlii import instrument_run as IR

    own = IR._play_env([sys.executable, "-P", "-m", "xlii.instrument_scripts.media_meta"], {}, None)
    other = IR._play_env([sys.executable, "-P", "/tmp/card.py"], {}, None)
    assert own["XLII_VAULT_KEY"] == "synthetic-xlii_vault_key"
    assert "XLII_DAEMON_KEY" not in own and "XAI_MANAGEMENT_API_KEY" not in own
    _assert_scrubbed(other)


def test_daemon_child_env_is_scrubbed(secrets_env):
    """source: spec proposals/security-audit-2026-11.md S3 — the daemon's verb and agent spawns drop its secrets, including the names its config holds"""
    from xlii.child_env import daemon_child_env

    cfg = SimpleNamespace(totp_secret_env="MY_TOTP_ENV", password_env="MY_XMPP_PW")
    _assert_scrubbed(daemon_child_env(cfg))
    ask = daemon_child_env(cfg, vault_key=True)
    assert ask["XLII_VAULT_KEY"] == "synthetic-xlii_vault_key"
    assert not any(ask.get(n) for n in SCRUBBED if n not in ("XLII_VAULT_KEY", "XLI_VAULT_KEY"))


def test_daemon_spawns_pass_the_scrubbed_env(secrets_env, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S3 — CommandDaemon._run_verb and _run_agent hand create_subprocess_exec a scrubbed env"""
    pytest.importorskip("omemo")
    from xlii import daemon as D

    spawned: list[dict] = []

    async def fake_exec(*argv, **kw):
        spawned.append(dict(kw.get("env") or {}))
        raise FileNotFoundError("not spawned in a test")

    monkeypatch.setattr(D.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(D, "daemon_agent_persona", lambda *a, **k: "")
    stub = SimpleNamespace(cfg=SimpleNamespace(totp_secret_env="MY_TOTP_ENV", password_env="MY_XMPP_PW"),
                           turn_handler=None)
    asyncio.run(D.CommandDaemon._run_verb(stub, Path("/nonexistent/verb"), []))
    asyncio.run(D.CommandDaemon._run_agent(stub, "ping", "main"))
    assert len(spawned) == 2
    verb, agent = spawned
    _assert_scrubbed(verb)
    assert not any(agent.get(n) for n in SCRUBBED if n not in ("XLII_VAULT_KEY", "XLI_VAULT_KEY"))
    assert agent["XLII_VAULT_KEY"] == "synthetic-xlii_vault_key"   # xlii ask opens the vault
