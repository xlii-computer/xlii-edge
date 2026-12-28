"""Foreign home larynx (open-home P2 / brief F step 7) + setup/doctor/status (P3 / F-8)."""

from __future__ import annotations

import argparse
import functools
import json
import os
import stat
from types import SimpleNamespace

import pytest

import xlii.config as C
from xlii.chat_backend import (
    ForeignHomeBootError,
    home_has_media_extra,
    home_is_xai,
    home_status_suffixes,
    home_workers_mode,
    resolve_home_backend,
)
from xlii.cmds.provision.setup import cmd_setup
from xlii.doctor import collect_doctor_findings
from xlii.session_boot import boot_session_pool, build_code_session
from xlii.session_meter import format_session_cost_line
from tests.helpers import FakeConsole


def _kimi_cfg(tmp_path, *, workers: str | None = None, keys=None):
    os.environ["XLII_CONFIG_DIR"] = str(tmp_path / "cfg")
    cfg = C.GlobalConfig()
    cfg.gigwork = {
        "providers": {
            "kimi": {
                "kind": "openai_compat",
                "base_url": "https://api.kimi.test/v1",
                "api_key_env": "KIMI_TEST_KEY",
                "model": "k3",
            }
        }
    }
    block = {"provider": "kimi"}
    if workers is not None:
        block["workers"] = workers
    cfg.home = block
    cfg.keys = keys or []
    cfg.save()
    return C.GlobalConfig.load()


def _local_project(root):
    xli = root / ".xlii"
    xli.mkdir(parents=True)
    (xli / "project.json").write_text(json.dumps({
        "name": "desk",
        "collection_id": "",
        "created_at": "t",
        "local_only": True,
        "kind": "code",
        "conversation_id": "c",
        "root": str(root.resolve()),
    }))
    return root


@pytest.fixture(autouse=True)
def _kimi_key(monkeypatch):
    monkeypatch.setenv("KIMI_TEST_KEY", "sk-kimi-test")


def test_home_helpers_defaults():
    """source: shape"""
    cfg = C.GlobalConfig()
    assert home_is_xai(cfg)
    assert home_workers_mode(cfg) == "pool"
    assert resolve_home_backend(cfg) is None


def test_foreign_home_workers_mode():
    """source: shape"""
    cfg = SimpleNamespace(home={"provider": "kimi"})
    assert home_workers_mode(cfg) == "home"


def test_resolve_home_backend_mints_native(monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 (the factory refusal of home.provider = anthropic_native goes)"""
    cfg = SimpleNamespace(
        home={"provider": "claude"},
        gigwork={
            "providers": {
                "claude": {
                    "kind": "anthropic_native",
                    "base_url": "https://api.anthropic.com",
                    "api_key_env": "ANTHROPIC_API_KEY",
                    "model": "claude-sonnet",
                }
            }
        },
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    from xlii.anthropic_native import AnthropicNativeBackend

    backend = resolve_home_backend(cfg)
    assert isinstance(backend, AnthropicNativeBackend)
    assert backend.label == "claude" and backend.model == "claude-sonnet"


def test_boot_foreign_home_no_from_config(tmp_path, monkeypatch):
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)"""
    cfg = _kimi_cfg(tmp_path)
    called = {"pool": False}

    def _boom(*a, **k):
        called["pool"] = True
        raise AssertionError("ClientPool.from_config must not run for foreign larynx")

    monkeypatch.setattr("xlii.pool.ClientPool.from_config", _boom)
    boot = boot_session_pool(cfg)
    assert called["pool"] is False
    assert boot.foreign_home
    assert boot.chat_backend is not None
    assert boot.xai_clients is None


def test_boot_foreign_pool_empty_keys_errors(tmp_path):
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)"""
    cfg = _kimi_cfg(tmp_path, workers="pool", keys=[])
    with pytest.raises(ForeignHomeBootError, match="home.workers"):
        boot_session_pool(cfg)


def test_code_boot_foreign_home(monkeypatch, tmp_path):
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)"""
    root = _local_project(tmp_path / "desk")
    cfg = _kimi_cfg(tmp_path)
    called = {"pool": False, "xai_client": False}

    monkeypatch.setattr(
        "xlii.pool.ClientPool.from_config",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no pool")),
    )

    class _XAI:
        def __init__(self, *a, **k):
            called["xai_client"] = True

    monkeypatch.setattr("xai_sdk.Client", _XAI)
    monkeypatch.setattr("xlii.session_boot.nested_session_guard", lambda *a, **k: True)
    monkeypatch.setattr("xlii.session_boot.mark_session_active", lambda *a, **k: None)
    monkeypatch.setattr("xlii.session_boot.apply_episode_continuity", lambda *a, **k: None)
    monkeypatch.setattr("xlii.loop.LoopController.load", lambda *a, **k: None)
    monkeypatch.setattr("xlii.session_boot.apply_startup_task", lambda *a, **k: None)
    monkeypatch.setattr("xlii.session_boot._apply_default_role", lambda *a, **k: None)
    monkeypatch.setattr("xlii.conversation.ensure_conversation", lambda s: None)
    monkeypatch.setattr("xlii.workbench.resolve_active", lambda d: None)
    monkeypatch.setattr("xlii.journal.build_project_journal", lambda s: None)
    monkeypatch.setattr("xlii.journal.dispatch_catchup", lambda s: None)

    captured = {}

    class _Agent:
        def __init__(self, **kw):
            captured.update(kw)
            self.rail = None
            self.discovery_mode = False
            self.ops_mode = False
            self.xai_clients = None

    monkeypatch.setattr("xlii.session_boot.Agent", _Agent)
    monkeypatch.setattr(
        "xlii.session_boot.code_profile",
        lambda project, seed_limit=0: SimpleNamespace(
            memory=SimpleNamespace(seed_into=lambda agent: 0, count=lambda: 0),
            loadout=SimpleNamespace(apply=lambda *a, **k: None),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.REPLState",
        functools.partial(
            SimpleNamespace,
            command_scope="", workbench=None, journal=None, loop=None,
            no_sync=False, shell_cwd=root, profile=None,
        ),
    )
    monkeypatch.setattr("xlii.session_boot.CodeSession", SimpleNamespace)

    backend = SimpleNamespace(
        label="kimi", model="k3", allows_tool=lambda n: True,
        create=lambda **k: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
        ),
    )
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda cfg, name: backend)

    outcome = build_code_session(
        root, cfg=cfg, console=FakeConsole(), launch=True, force=True,
    )
    assert outcome.status == "ok"
    assert captured.get("chat_backend") is backend
    assert called["xai_client"] is False


def test_session_cost_unknown_foreign_home():
    """source: shape"""
    from xlii.session_state import SessionState

    sess = SessionState.from_flat()
    sess.session_cost_unknown = True
    sess.session_tokens = 1200
    line = format_session_cost_line(sess)
    assert "?" in line


def test_orchestrator_create_hits_fake_larynx(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.worker_agent import WorkerAgent
    from tests.test_gigwork import FakeBackend, _fake_clients, _resp, make_msg

    cfg = _kimi_cfg(tmp_path)
    backend = FakeBackend([_resp(make_msg("via kimi", None))], label="kimi", model="k3")
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda c, n: backend)
    w = WorkerAgent(
        clients=_fake_clients([]), project=SimpleNamespace(
            project_root=tmp_path, xli_dir=tmp_path / ".xlii", extra_ignores=[],
            local_only=True, name="t", conversation_id="c",
        ),
        cfg=cfg, role="explore", chat_backend=backend,
    )
    w.cfg.max_worker_iterations = 1
    text, _ = w.run("hi")
    assert text == "via kimi"
    assert len(backend.calls) == 1


def test_setup_provider_ollama_without_mgmt_key(tmp_path, monkeypatch):
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)"""
    cfg_dir = tmp_path / "cfg"
    os.environ["XLII_CONFIG_DIR"] = str(cfg_dir)
    monkeypatch.delenv("XAI_MANAGEMENT_API_KEY", raising=False)
    monkeypatch.setattr(
        "xlii.cmds.provision.setup._install_companion_persona",
        lambda console_, **_: "mojo",
    )
    monkeypatch.setattr("xlii.interactive.installed_defaults", lambda: [])

    before = C.GlobalConfig.load()
    role_before = (
        before.orchestrator_model,
        before.worker_model,
        before.chat_model,
    )

    rc = cmd_setup(argparse.Namespace(
        provider="ollama", model="", workers=8, expire_days=180,
        force=False, journal="",
    ))
    assert rc == 0
    cfg = C.GlobalConfig.load()
    assert cfg.home == {"provider": "ollama"}
    assert "ollama" in (cfg.gigwork or {}).get("providers", {})
    # --provider must not pin the foreign model into grok role fields.
    assert (cfg.orchestrator_model, cfg.worker_model, cfg.chat_model) == role_before
    assert cfg.orchestrator_model != "llama3.2"
    assert cfg.worker_model != "llama3.2"


def test_setup_provider_refuses_xai(tmp_path, monkeypatch):
    """source: shape"""
    os.environ["XLII_CONFIG_DIR"] = str(tmp_path / "cfg")
    C.GlobalConfig.write_template()
    rc = cmd_setup(argparse.Namespace(
        provider="xai", model="", workers=8, expire_days=180,
        force=False, journal="",
    ))
    assert rc == 1


def test_doctor_empty_keys_ok_under_foreign_home(tmp_path, monkeypatch):
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)"""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    os.environ["XLII_CONFIG_DIR"] = str(cfg_dir)
    cfg_path = cfg_dir / "config.json"
    cfg_path.write_text(json.dumps({
        "keys": [],
        "home": {"provider": "ollama"},
        "gigwork": {
            "providers": {
                "ollama": {
                    "kind": "openai_compat",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key_env": "OLLAMA_API_KEY",
                    "model": "llama3.2",
                    "key_optional": True,
                }
            }
        },
    }))
    os.chmod(cfg_path, stat.S_IMODE(stat.S_IRUSR | stat.S_IWUSR))
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    import shutil
    _real_which = shutil.which
    monkeypatch.setattr(
        "shutil.which",
        lambda cmd, *a, **k: None if cmd == "xlii" else _real_which(cmd, *a, **k),
    )
    report = collect_doctor_findings(tmp_path, config_file=cfg_path)
    assert report.exit_code == 0
    assert any("no xAI chat keys — home is ollama" in f.message for f in report.findings)
    assert not any("no API keys configured" in f.message for f in report.findings)


def test_home_status_suffixes_foreign_only(monkeypatch):
    """source: shape"""
    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    cfg = SimpleNamespace(
        home={"provider": "kimi"},
        gigwork={
            "providers": {
                "kimi": {
                    "kind": "openai_compat",
                    "base_url": "https://api.kimi.test/v1",
                    "api_key_env": "KIMI_API_KEY",
                    "model": "k3",
                }
            }
        },
    )
    lines = home_status_suffixes(cfg)
    assert len(lines) == 1
    assert "home[kimi]:" in lines[0]
    assert "k3" in lines[0]
    assert home_status_suffixes(SimpleNamespace(home={})) == []


def test_search_project_schema_description():
    """source: shape"""
    from xlii.tool_schemas import BUILTIN_TOOLS

    sp = next(t for t in BUILTIN_TOOLS if t.name == "search_project")
    assert "memory backend" in sp.description.lower()
    assert "retrieval_mode" in sp.description.lower()
    mode = sp.parameters["properties"]["retrieval_mode"]
    assert "description" in mode
    assert "advisory" in mode["description"].lower()


def test_home_has_media_extra():
    """source: shape"""
    assert home_has_media_extra(C.GlobalConfig())
    cfg = SimpleNamespace(home={"provider": "kimi"})
    assert not home_has_media_extra(cfg)


def _with_fresh_registry(fn):
    """Run ``fn(register_all)`` on a clean slash registry; restore afterward."""
    import xlii.commands as cmd_mod
    import xlii.repl_cmds as rc_mod

    saved = {
        "registered": rc_mod._registered,
        "commands": list(cmd_mod._REPL_COMMANDS),
        "index": {k: list(v) for k, v in cmd_mod._INDEX.items()},
        "project_names": set(cmd_mod._PROJECT_COMMAND_NAMES),
    }
    try:
        rc_mod._registered = False
        cmd_mod._REPL_COMMANDS.clear()
        cmd_mod._INDEX.clear()
        cmd_mod._PROJECT_COMMAND_NAMES.clear()
        fn(rc_mod.register_all)
    finally:
        rc_mod._registered = saved["registered"]
        cmd_mod._REPL_COMMANDS[:] = saved["commands"]
        cmd_mod._INDEX.clear()
        cmd_mod._INDEX.update(saved["index"])
        cmd_mod._PROJECT_COMMAND_NAMES.clear()
        cmd_mod._PROJECT_COMMAND_NAMES.update(saved["project_names"])


def test_foreign_home_hides_imagine_from_registry():
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)
    P4: /imagine omitted from slash registry when orchestrator lacks CAP_MEDIA."""
    import xlii.commands as cmd_mod

    cfg = SimpleNamespace(home={"provider": "kimi"})

    def _boot(register_all):
        register_all(cfg)
        assert cmd_mod.find_repl_command("/imagine", "code") is None
        assert cmd_mod.find_repl_command("/imagine", "chat") is None

    _with_fresh_registry(_boot)


def test_xai_home_keeps_imagine_in_registry():
    """source: spec proposals/open-home.md P2–P3 (the foreign home larynx; setup, doctor, status)"""
    import xlii.commands as cmd_mod

    def _boot(register_all):
        register_all(C.GlobalConfig())
        assert cmd_mod.find_repl_command("/imagine", "code") is not None

    _with_fresh_registry(_boot)


@pytest.mark.parametrize("backend_supplied", [False, True])
@pytest.mark.parametrize("clients_mode", ["unavailable", "resolved", "supplied"])
def test_persona_oneshot_resolves_foreign_larynx(
    tmp_path, monkeypatch, backend_supplied, clients_mode,
):
    """source: shape
    Foreign larynx and Collections clients resolve independently when omitted."""
    from xlii.cmds.sessions.ask import run_persona_oneshot
    from xlii.persona import Persona
    from xlii.session_boot import stub_pool

    cfg = _kimi_cfg(tmp_path)
    root = _local_project(tmp_path / "mojo")
    persona = Persona("mojo")
    backend = SimpleNamespace(label="kimi", model="k3", allows_tool=lambda n: True)
    captured: dict = {}
    clients = None if clients_mode == "unavailable" else object()
    client_lookups = []
    backend_lookups = []

    def resolve_clients(c):
        client_lookups.append(c)
        return clients

    def resolve_backend(c, n):
        backend_lookups.append((c, n))
        return backend

    monkeypatch.setattr("xlii.session_boot.try_xai_clients", resolve_clients)

    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", resolve_backend)
    monkeypatch.setattr(
        "xlii.session_boot.ensure_persona_project",
        lambda persona, pool, **kw: C.ProjectConfig.load(root),
    )
    monkeypatch.setattr(
        "xlii.profile.chat_profile",
        lambda persona, project, seed_limit=0: SimpleNamespace(
            memory=SimpleNamespace(seed_into=lambda agent: 0, count=lambda: 0),
        ),
    )
    monkeypatch.setattr(
        "xlii.session_boot.seed_chat_history",
        lambda profile, persona: ([{"role": "system", "content": "sys"}], 0, 0),
    )
    monkeypatch.setattr("xlii.fabric.maybe_auto_pull", lambda *a, **k: None)

    class _Agent:
        def __init__(self, **kw):
            captured.update(kw)
            captured["agent"] = self
            self.history = kw.get("history", [])
            self.session = kw["session"]

        def run_turn(self, *a, **k):
            return ("ok", set(), None)

    monkeypatch.setattr("xlii.cmds.sessions.ask.Agent", _Agent)

    text = run_persona_oneshot(
        persona, "hello", pool=stub_pool("kimi"), cfg=cfg, console=FakeConsole(),
        persist=False, drain=False,
        chat_backend=backend if backend_supplied else None,
        xai_clients=clients if clients_mode == "supplied" else None,
    )
    assert text == "ok"
    assert captured.get("chat_backend") is backend
    assert getattr(captured["agent"], "xai_clients", None) is clients
    assert client_lookups == ([] if clients_mode == "supplied" else [cfg])
    assert backend_lookups == ([] if backend_supplied else [(cfg, "kimi")])
