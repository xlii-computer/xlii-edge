"""``xlii onboard`` — install wizard kernel + CLI."""

from __future__ import annotations

import argparse
import json
from unittest.mock import MagicMock

import xlii.config as config_mod
import pytest

from xlii.cmds.provision import onboard as onboard_face
from xlii.cmds.provision.onboard import OnboardExit, _prompt_choice
from xlii.onboard import (
    INTENT_FOREIGN,
    INTENT_LOCAL,
    INTENT_XAI,
    MODE_LEAVE,
    MODE_SWITCH,
    MODE_UPDATE,
    STORAGE_LOCAL,
    STORAGE_PINECONE,
    OnboardExecutor,
    build_leave_inventory,
    execute_onboard,
    plan_leave,
    plan_onboard,
    plan_update,
    snapshot_install_state,
)

GlobalConfig = config_mod.GlobalConfig


def test_default_project_storage_from_onboard():
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg = GlobalConfig()
    cfg.onboard = {"default_project_storage": "pinecone"}
    assert cfg.default_project_storage() == "pinecone"


def test_default_project_storage_foreign_home():
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg = GlobalConfig()
    cfg.home = {"provider": "kimi"}
    assert cfg.default_project_storage() == "local"


def test_plan_foreign_local_memory(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    plan = plan_onboard(
        intent=INTENT_FOREIGN,
        provider="kimi",
        storage=STORAGE_LOCAL,
        env={"KIMI_API_KEY": "k"},
    )
    kinds = [s.kind for s in plan.steps]
    assert "setup_provider" in kinds
    assert "write_memory_blocks" not in kinds
    assert plan.default_project_storage == STORAGE_LOCAL
    assert plan.intent == INTENT_FOREIGN


def test_plan_foreign_pinecone_writes_memory_blocks(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    plan = plan_onboard(
        intent=INTENT_FOREIGN,
        provider="kimi",
        storage=STORAGE_PINECONE,
        env={},
    )
    kinds = [s.kind for s in plan.steps]
    assert "write_memory_blocks" in kinds
    assert plan.doctor_online is True
    assert "PINECONE_API_KEY" in "".join(plan.env_hints)


def test_plan_xai_includes_team_and_pool():
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg = GlobalConfig()
    plan = plan_onboard(
        intent=INTENT_XAI,
        cfg=cfg,
        env={"XAI_MANAGEMENT_API_KEY": "mgmt"},
        clear_keys=True,
    )
    kinds = [s.kind for s in plan.steps]
    assert kinds.index("team_discover") < kinds.index("setup_pool")
    assert "companion" in kinds
    assert plan.doctor_online is True


def test_plan_local_ollama():
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    plan = plan_onboard(intent=INTENT_LOCAL, env={})
    assert any(s.kind == "check_ollama" for s in plan.steps)
    assert plan.default_project_storage == STORAGE_LOCAL


def test_execute_dry_run_no_writes(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    plan = plan_onboard(intent=INTENT_LOCAL, env={})
    result = execute_onboard(plan, dry_run=True)
    assert result.exit_code == 0
    assert cfg_file.read_text() == "{}"


def test_execute_foreign_calls_executor(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)

    ex = OnboardExecutor()
    ex.ensure_config = MagicMock(return_value=GlobalConfig.load())
    ex.setup_provider = MagicMock(return_value=0)
    ex.save_onboard_meta = MagicMock()
    ex.doctor = MagicMock(return_value=0)

    plan = plan_onboard(intent=INTENT_FOREIGN, provider="kimi", storage=STORAGE_LOCAL, env={})
    result = execute_onboard(plan, executor=ex)
    assert result.exit_code == 0
    ex.setup_provider.assert_called_once()
    ex.save_onboard_meta.assert_called_once()
    ex.doctor.assert_called_once()


def test_cmd_onboard_dry_run_json(monkeypatch, tmp_path, capsys):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    monkeypatch.setattr(onboard_face, "GLOBAL_CONFIG_FILE", cfg_file)

    rc = onboard_face.cmd_onboard(
        argparse.Namespace(
            repair=False,
            switch=False,
            leave=False,
            update=False,
            mode=None,
            dry_run=True,
            json=True,
            intent=INTENT_FOREIGN,
            provider="kimi",
            storage=STORAGE_LOCAL,
            model="",
            workers=8,
            clear_keys=False,
            journal="",
            launch_session="",
            launch_face="",
            resync_project=[],
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["intent"] == INTENT_FOREIGN
    assert data["default_project_storage"] == STORAGE_LOCAL


def test_plan_to_dict_serializable():
    """source: property plan to dict serializable"""
    plan = plan_onboard(intent=INTENT_LOCAL, env={})
    payload = plan.to_dict()
    assert payload["intent"] == INTENT_LOCAL
    assert isinstance(payload["steps"], list)


def test_plan_leave_inventory():
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    plan = plan_leave()
    assert plan.mode == MODE_LEAVE
    kinds = [s.kind for s in plan.steps]
    assert kinds == ["leave_print"]
    assert plan.leave_inventory.get("layers")


def test_plan_update_includes_doctor():
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    plan = plan_update()
    assert plan.mode == MODE_UPDATE
    kinds = [s.kind for s in plan.steps]
    assert "update_check" in kinds
    assert "doctor" in kinds


def test_plan_switch_memory_only(monkeypatch, tmp_path):
    """source: invariant plan switch memory only"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        '{"onboard": {"completed_at": "2026-01-01", "intent": "foreign", '
        '"default_project_storage": "local"}, '
        '"home": {"provider": "kimi"}}'
    )
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    plan = plan_onboard(
        mode=MODE_SWITCH,
        intent=INTENT_FOREIGN,
        storage=STORAGE_PINECONE,
        switch_brain=False,
        switch_memory=True,
        switch_launch=False,
        env={},
    )
    kinds = [s.kind for s in plan.steps]
    assert "setup_provider" not in kinds
    assert "write_memory_blocks" in kinds
    assert plan.mode == MODE_SWITCH


def test_merge_onboard_meta_preserves_launch(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        '{"onboard": {"launch": {"session": "chat", "face": "repl"}, '
        '"default_project_storage": "local"}}'
    )
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)

    ex = OnboardExecutor()
    ex.save_onboard_meta = MagicMock()
    plan = plan_onboard(
        intent=INTENT_LOCAL,
        env={},
        launch={"session": "scratch", "face": "tauri"},
    )
    execute_onboard(plan, executor=ex)
    meta = ex.save_onboard_meta.call_args[0][0]
    assert meta["launch"]["session"] == "scratch"
    assert meta["launch"]["face"] == "tauri"


def test_snapshot_install_state(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text('{"onboard": {"completed_at": "t", "intent": "local"}}')
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    cfg = GlobalConfig.load()
    state = snapshot_install_state(cfg)
    assert "brain" in state
    assert "launch" in state
    inv = build_leave_inventory(cfg)
    assert inv.get("default_launch_argv")


def _onboard_args(**overrides):
    base = {
        "repair": False,
        "switch": False,
        "leave": False,
        "update": False,
        "mode": None,
        "dry_run": False,
        "json": False,
        "intent": None,
        "provider": "",
        "storage": "",
        "model": "",
        "workers": 8,
        "clear_keys": False,
        "journal": "",
        "launch_session": "",
        "launch_face": "",
        "resync_project": [],
        "housekeep": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_cmd_onboard_lifecycle_menu_done(monkeypatch, tmp_path):
    """source: spec proposals/install-wizard.md (xlii onboard: the wizard kernel and CLI)"""
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    monkeypatch.setattr(onboard_face, "GLOBAL_CONFIG_FILE", cfg_file)
    import sys

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(onboard_face.console, "input", lambda _: "0")

    assert onboard_face.cmd_onboard(_onboard_args()) == 0


def test_prompt_choice_zero_raises_onboard_exit(monkeypatch):
    """source: shape"""
    monkeypatch.setattr(onboard_face, "prompt", lambda _: "0")
    with pytest.raises(OnboardExit):
        _prompt_choice("pick one", [("a", "alpha"), ("b", "beta")])


# --- admin-secret offer (install-time bootstrap of the elevation gate) ------

def _admin_args(**kw):
    import argparse
    base = {"dry_run": False, "json": False}
    base.update(kw)
    return argparse.Namespace(**base)


def test_admin_offer_sets_secret(monkeypatch, capsys):
    """source: shape"""
    from xlii.cmds.provision import onboard as ob
    import xlii.vault as vault

    stored: list[str] = []
    monkeypatch.setattr(vault, "admin_secret_is_set", lambda: False)
    monkeypatch.setattr(vault, "set_admin_secret", stored.append)
    monkeypatch.setattr(ob, "_is_interactive", lambda: True)
    monkeypatch.setattr(ob, "_prompt_yes_no", lambda *a, **k: True)
    import getpass
    answers = iter(["s3cret", "s3cret"])
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: next(answers))
    ob._maybe_offer_admin_secret(ob.MODE_INSTALL, _admin_args())
    assert stored == ["s3cret"]
    assert "admin secret set" in capsys.readouterr().out


def test_admin_offer_mismatch_skips(monkeypatch, capsys):
    """source: shape"""
    from xlii.cmds.provision import onboard as ob
    import xlii.vault as vault

    stored: list[str] = []
    monkeypatch.setattr(vault, "admin_secret_is_set", lambda: False)
    monkeypatch.setattr(vault, "set_admin_secret", stored.append)
    monkeypatch.setattr(ob, "_is_interactive", lambda: True)
    monkeypatch.setattr(ob, "_prompt_yes_no", lambda *a, **k: True)
    import getpass
    answers = iter(["one", "two"])
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: next(answers))
    ob._maybe_offer_admin_secret(ob.MODE_INSTALL, _admin_args())
    assert stored == []
    assert "didn't match" in capsys.readouterr().out


def test_admin_offer_decline_points_at_set_key(monkeypatch, capsys):
    """source: shape"""
    from xlii.cmds.provision import onboard as ob
    import xlii.vault as vault

    monkeypatch.setattr(vault, "admin_secret_is_set", lambda: False)
    monkeypatch.setattr(vault, "set_admin_secret", lambda s: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(ob, "_is_interactive", lambda: True)
    monkeypatch.setattr(ob, "_prompt_yes_no", lambda *a, **k: False)
    ob._maybe_offer_admin_secret(ob.MODE_INSTALL, _admin_args())
    assert "/admin set-key" in capsys.readouterr().out


def test_admin_offer_noninteractive_hint_only(monkeypatch, capsys):
    """source: invariant admin offer noninteractive hint only"""
    from xlii.cmds.provision import onboard as ob
    import xlii.vault as vault

    monkeypatch.setattr(vault, "admin_secret_is_set", lambda: False)
    monkeypatch.setattr(ob, "_is_interactive", lambda: False)
    ob._maybe_offer_admin_secret(ob.MODE_INSTALL, _admin_args())
    out = capsys.readouterr().out
    assert "/admin set-key" in out
    # --json stays machine-clean: no prose hint.
    ob._maybe_offer_admin_secret(ob.MODE_INSTALL, _admin_args(json=True))
    assert "/admin set-key" not in capsys.readouterr().out


def test_admin_offer_skips_when_set_or_not_install(monkeypatch, capsys):
    """source: shape"""
    from xlii.cmds.provision import onboard as ob
    import xlii.vault as vault

    monkeypatch.setattr(vault, "admin_secret_is_set", lambda: True)
    monkeypatch.setattr(ob, "_is_interactive", lambda: True)
    ob._maybe_offer_admin_secret(ob.MODE_INSTALL, _admin_args())
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(vault, "admin_secret_is_set", lambda: False)
    ob._maybe_offer_admin_secret("switch", _admin_args())
    assert capsys.readouterr().out == ""


# --------------------------------------------------------------------------- #
#  2026-11-15: a dead management key must not empty the pool
# --------------------------------------------------------------------------- #

def _pin_vault(monkeypatch, tmp_path):
    import xlii.vault as V
    from cryptography.fernet import Fernet

    monkeypatch.setattr(V, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(V, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(V.ENV_VAR, Fernet.generate_key().decode())


def _rejected(_key):
    from xlii.bootstrap import BootstrapError

    raise BootstrapError('GET https://management-api.x.ai/auth/management-keys/validation → 401\n'
                         '{"code":16, "message":"Invalid bearer token. Please ensure you use a valid management key."}')


def test_repair_with_a_rejected_management_key_stops_before_the_pool_is_cleared(monkeypatch, tmp_path):
    """source: owner 2026-11-15 "we need to fix the onboarding also" — Replace all? → 401 over an empty pool; now the key is checked first and the pool stays"""
    import xlii.bootstrap as B
    from xlii.onboard import MODE_REPAIR

    _pin_vault(monkeypatch, tmp_path)
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"team_id": "team-1",
                                    "keys": [{"label": "primary", "api_key": "xai-SECRET-dead-0001"},
                                             {"label": "worker-1", "api_key": "xai-SECRET-dead-0002"}]}))
    monkeypatch.setattr(config_mod, "GLOBAL_CONFIG_FILE", cfg_file)
    monkeypatch.setenv("XAI_MANAGEMENT_API_KEY", "mgmt-dead")
    monkeypatch.setattr(B, "validate_management_key_meta", _rejected)
    cleared = []
    monkeypatch.setattr(B, "run_setup", lambda *a, **k: cleared.append("setup") or 0)

    plan = plan_onboard(mode=MODE_REPAIR, intent=INTENT_XAI, env={"XAI_MANAGEMENT_API_KEY": "mgmt-dead"},
                        clear_keys=True, repair=True)
    kinds = [s.kind for s in plan.steps]
    assert kinds.index("require_mgmt_key") < kinds.index("clear_keys") < kinds.index("setup_pool")

    result = execute_onboard(plan)
    assert result.exit_code == 1 and result.blocked_on == "management_key"
    assert "rejected" in result.messages[0] and "xlii auth mgmt set" in result.messages[0]
    assert "XAI_MANAGEMENT_API_KEY" in result.messages[0]          # where the dead key lives
    assert len(json.loads(cfg_file.read_text())["keys"]) == 2       # the pool survived
    assert cleared == []


def test_a_live_management_key_passes_the_check_and_a_dead_one_names_the_vault(monkeypatch, tmp_path):
    """source: invariant the wizard's key step asks xAI once; a 401 is said in words, never a raw body"""
    import xlii.bootstrap as B

    _pin_vault(monkeypatch, tmp_path)
    cfg = GlobalConfig()
    cfg.management_api_key = "mgmt-live"
    monkeypatch.setattr(B, "validate_management_key_meta", lambda _k: {"scopeId": "team-1"})
    OnboardExecutor().require_mgmt_key(cfg)                         # no raise
    monkeypatch.setattr(B, "validate_management_key_meta", _rejected)
    with pytest.raises(B.ManagementKeyRejected) as ei:
        OnboardExecutor().require_mgmt_key(cfg)
    assert "Invalid bearer" not in str(ei.value) and "console.x.ai" in str(ei.value)


def test_at_a_terminal_the_wizard_offers_a_new_management_key_and_runs_again(monkeypatch):
    """source: owner 2026-11-15 "we need to fix the onboarding also" — the fix is the next line, not a dead end"""
    import xlii.cmds.provision.auth as auth_mod
    import xlii.vault as V
    from xlii.cmds.provision import onboard as ob
    from xlii.onboard import OnboardPlan, OnboardResult

    plan = OnboardPlan(intent=INTENT_XAI, default_project_storage="local", mode="repair", steps=[])
    blocked = OnboardResult(exit_code=1, plan=plan, messages=["xAI rejected the management key …"],
                            blocked_on="management_key")
    stored, runs = [], []
    monkeypatch.setattr(ob, "_is_interactive", lambda: True)
    monkeypatch.setattr(ob, "_prompt_yes_no", lambda *a, **k: True)
    monkeypatch.setattr(auth_mod, "_read_hidden", lambda prompt, **kw: "xai-SECRET-mgmt-0a1b")
    monkeypatch.setattr(V, "store_management_key", lambda v: stored.append(v))
    monkeypatch.setattr(ob, "execute_onboard", lambda p: runs.append(p) or OnboardResult(exit_code=0, plan=p))
    # 2026-12-01: the wizard asks xAI about the value before it stores it
    monkeypatch.setattr("xlii.bootstrap.validate_management_key_meta", lambda key: {})
    out = ob._recover_management_key(blocked, plan)
    assert stored == ["xai-SECRET-mgmt-0a1b"] and runs == [plan] and out.exit_code == 0

    # declined: the message was said once, nothing stored, the plan does not run again
    monkeypatch.setattr(ob, "_prompt_yes_no", lambda *a, **k: False)
    out = ob._recover_management_key(blocked, plan)
    assert out.exit_code == 1 and out.messages == [] and len(stored) == 1 and len(runs) == 1

    # not a terminal: untouched, the caller prints the message
    monkeypatch.setattr(ob, "_is_interactive", lambda: False)
    assert ob._recover_management_key(blocked, plan) is blocked
