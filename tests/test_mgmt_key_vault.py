"""The xAI management key: the encrypted vault first, the environment second.

Owner 2026-10-18: a test script dumped the inherited shell environment and
printed the live management key — every child of the shell inherits an export.
The vault keeps it encrypted at rest, and no child process sees it unless xlii
hands it over; xlii never does.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from argparse import Namespace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("cryptography")
from cryptography.fernet import Fernet  # noqa: E402


@pytest.fixture
def vault_tmp(monkeypatch, tmp_path):
    """A throwaway vault: tmp files, an env master key, the OS keyring stubbed
    out — never the owner's vault, keyring, or exported key."""
    import xlii.vault as v

    monkeypatch.setattr(v, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(v, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setattr(v, "_read_keyring_key", lambda: None)
    monkeypatch.setattr(v, "_write_keyring_key", lambda _k: False)
    monkeypatch.setattr(v, "_KEYRING_DEAD", threading.Event())
    monkeypatch.delenv(v.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setenv(v.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.delenv(v.MGMT_ENV, raising=False)
    v.forget_management_key_cache()
    yield v
    v.forget_management_key_cache()


def _out(capsys) -> str:
    return " ".join(capsys.readouterr().out.split())


# --------------------------------------------------------------------------- #
#  the resolver
# --------------------------------------------------------------------------- #

def test_vault_wins_over_env_and_config_load_reads_it(vault_tmp, monkeypatch, tmp_path):
    """source: owner 2026-10-18 "lets switch it then." (the management key moves into the vault, env as fallback)"""
    from xlii.config import GlobalConfig

    vault_tmp.store_management_key("xai-vault")
    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    mk = vault_tmp.management_key()
    assert (mk.value, mk.source, mk.in_vault, mk.in_env) == ("xai-vault", "vault", True, True)
    assert GlobalConfig.load(tmp_path / "absent.json").management_api_key == "xai-vault"


def test_env_answers_when_the_vault_has_no_key(vault_tmp, monkeypatch, tmp_path):
    """source: spec proposals/now/2026-10-18-mgmt-key-in-vault.md (the env is the fallback)"""
    from xlii.config import GlobalConfig

    vault_tmp.Vault.unlock().set("gig", "KIMI_API_KEY", "sk-1")  # a vault, without the slot
    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    mk = vault_tmp.management_key()
    assert (mk.value, mk.source, mk.in_vault) == ("xai-env", "env", False)
    assert GlobalConfig.load(tmp_path / "absent.json").management_api_key == "xai-env"


def test_sealed_vault_falls_through_to_env_and_the_refusal_names_both(vault_tmp, monkeypatch):
    """source: spec proposals/now/2026-10-18-mgmt-key-in-vault.md (a sealed vault falls through to env; a refusal names both places)"""
    vault_tmp.store_management_key("xai-vault")
    monkeypatch.delenv(vault_tmp.ENV_VAR)                 # master gone → sealed
    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    mk = vault_tmp.management_key()
    assert (mk.value, mk.source) == ("xai-env", "env")
    assert "sealed" in mk.vault_error
    assert "vault unreadable" in mk.label()

    monkeypatch.delenv(vault_tmp.MGMT_ENV)
    none = vault_tmp.management_key()
    assert none.value == "" and none.source == ""
    msg = none.refusal()
    assert "vault" in msg and "XAI_MANAGEMENT_API_KEY not set" in msg
    assert "xlii auth mgmt set" in msg


def test_require_management_key_refusal_names_vault_and_env(vault_tmp):
    """source: spec proposals/now/2026-10-18-mgmt-key-in-vault.md (a refusal names both places)"""
    from xlii.bootstrap import BootstrapError, require_management_key

    with pytest.raises(BootstrapError) as e:
        require_management_key(SimpleNamespace(management_api_key=None))
    text = str(e.value)
    assert "xlii:xai" in text and "XAI_MANAGEMENT_API_KEY not set" in text
    assert "export XAI_MANAGEMENT_API_KEY" not in text


def test_a_new_store_is_seen_on_the_next_read(vault_tmp):
    """source: invariant the management-key cache never outlives a change to the vault file"""
    vault_tmp.store_management_key("xai-one")
    assert vault_tmp.management_key().value == "xai-one"
    # another process writes the vault: no forget() call here, only the file changes
    vault_tmp.Vault.unlock().set(vault_tmp.MGMT_VAULT_NS, vault_tmp.MGMT_ENV, "xai-two-longer")
    assert vault_tmp.management_key().value == "xai-two-longer"


def test_a_sealed_vault_is_not_reprobed_on_every_load(vault_tmp, monkeypatch):
    """source: invariant config loads do not pay a keyring round trip each while the vault is sealed"""
    vault_tmp.store_management_key("xai-vault")
    monkeypatch.delenv(vault_tmp.ENV_VAR)                 # sealed
    calls: list[int] = []
    real = vault_tmp.Vault.unlock.__func__

    def _counting(cls, **kw):
        calls.append(1)
        return real(cls, **kw)

    monkeypatch.setattr(vault_tmp.Vault, "unlock", classmethod(_counting))
    for _ in range(5):
        assert "sealed" in vault_tmp.management_key().vault_error
    assert len(calls) == 1
    monkeypatch.setattr(vault_tmp, "_MGMT_ERR_TTL_S", 0.0)
    vault_tmp.management_key()
    assert len(calls) == 2                                # the TTL lapsed: probed again


def test_the_source_is_reported(vault_tmp, monkeypatch):
    """source: spec proposals/now/2026-10-18-mgmt-key-in-vault.md (record which source answered)"""
    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    env_label = vault_tmp.management_key().label()
    assert env_label.startswith("env") and "xlii auth mgmt set" in env_label
    assert "removing the export" in env_label
    monkeypatch.delenv(vault_tmp.MGMT_ENV)
    vault_tmp.store_management_key("xai-vault")
    assert vault_tmp.management_key().label() == "vault"

    from xlii.key_slots import management_row
    row = management_row()
    assert "management key — vault" in row and "xai-vault" not in row


def test_resolving_never_writes_the_environment(vault_tmp, tmp_path):
    """source: invariant xlii never puts the vault-held management key into os.environ"""
    from xlii.config import GlobalConfig

    vault_tmp.store_management_key("xai-vault")
    GlobalConfig.load(tmp_path / "absent.json")
    vault_tmp.management_key()
    assert vault_tmp.MGMT_ENV not in os.environ


# --------------------------------------------------------------------------- #
#  xlii auth mgmt
# --------------------------------------------------------------------------- #

def test_auth_mgmt_parses_short(vault_tmp):
    """source: shape"""
    from xlii.cli import build_parser

    a = build_parser().parse_args(["auth", "mgmt", "set"])
    assert (a.auth_action, a.mgmt_action) == ("mgmt", "set")
    assert build_parser().parse_args(["auth", "mgmt"]).mgmt_action == "status"


def test_auth_mgmt_set_reads_hidden_and_clear_removes(vault_tmp, monkeypatch, capsys):
    """source: owner 2026-10-18 "lets switch it then." (the management key moves into the vault, env as fallback)"""
    from xlii.cmds.provision import auth as auth_mod

    prompts: list[str] = []
    monkeypatch.setattr("xlii.bootstrap.validate_management_key_meta", lambda key: {})
    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda p="": prompts.append(p) or "  xai-secret  ")
    assert auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action="set")) == 0
    out = _out(capsys)
    assert prompts and "xlii:xai" in prompts[0]
    assert "xai-secret" not in out
    assert vault_tmp.Vault.unlock().get("xlii:xai") == {"XAI_MANAGEMENT_API_KEY": "xai-secret"}

    assert auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action="status")) == 0
    assert "management key: vault" in _out(capsys)

    assert auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action="clear")) == 0
    assert "removed" in _out(capsys)
    assert vault_tmp.Vault.unlock().get("xlii:xai") == {}
    assert vault_tmp.management_key().value == ""
    assert auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action="clear")) == 1


def test_auth_mgmt_set_warns_while_the_export_stays(vault_tmp, monkeypatch, capsys):
    """source: spec proposals/now/2026-10-18-mgmt-key-in-vault.md (store it, remove the export)"""
    from xlii.cmds.provision import auth as auth_mod

    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    monkeypatch.setattr("xlii.bootstrap.validate_management_key_meta", lambda key: {})
    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda p="": "xai-vault")
    assert auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action="set")) == 0
    out = _out(capsys)
    assert "still exported" in out and "shell rc" in out


def test_auth_mgmt_set_needs_a_terminal(vault_tmp, monkeypatch, capsys):
    """source: invariant the management key is only ever typed with the input hidden"""
    from xlii.cmds.provision import auth as auth_mod

    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: False)
    monkeypatch.setattr("getpass.getpass", lambda *a, **k: pytest.fail("getpass must not run"))
    assert auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action="set")) == 1
    out = _out(capsys)
    assert "needs a terminal" in out and "keys panel" not in out
    assert not vault_tmp.VAULT_FILE.exists()


def test_auth_set_refuses_the_management_var_under_a_plugin_id(vault_tmp, monkeypatch, capsys):
    """source: invariant the management key is never stored under a plugin namespace"""
    from xlii.cmds.provision import auth as auth_mod

    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda *a, **k: pytest.fail("getpass must not run"))
    code = auth_mod.cmd_auth(Namespace(auth_action="set", plugin_id="xai",
                                       env_var="XAI_MANAGEMENT_API_KEY"))
    assert code == 1 and "xlii auth mgmt set" in _out(capsys)
    assert not vault_tmp.VAULT_FILE.exists()


# --------------------------------------------------------------------------- #
#  a pasted key is checked before it is stored (2026-12-01)
# --------------------------------------------------------------------------- #

ID_NOT_KEY = "8ce01f2a-3b4c-4d5e-8f60-718293a4d29a"   # the shape that reached the prompt, not the value
GOOD_KEY = "xai-token-AAAABBBBCCCCDDDDEEEEFFFF0a1b"
TEAM_A = "0a0a0a0a-0000-4000-8000-000000000001"
TEAM_B = "0b0b0b0b-0000-4000-8000-000000000002"


def _xai_says(monkeypatch, *, team: str = "", refuse=(), unreachable: bool = False):
    """xAI's validation endpoint as a stand-in: refuses the values named,
    answers every other one with ``team`` as its scope."""
    from xlii.bootstrap import BootstrapError

    def fake(key):
        if unreachable:
            raise BootstrapError("management API unreachable (ConnectError: no route)")
        if key in refuse:
            raise BootstrapError("GET https://management-api.x.ai/auth/management-keys/validation → 401\n"
                                 '{"code":16,"message":"Invalid bearer token."}')
        return {"scopeId": team} if team else {}

    monkeypatch.setattr("xlii.bootstrap.validate_management_key_meta", fake)


def _config(monkeypatch, tmp_path, **fields):
    import json

    from xlii import bootstrap

    path = tmp_path / "config.json"
    path.write_text(json.dumps(fields))
    monkeypatch.setattr(bootstrap, "GLOBAL_CONFIG_FILE", path)
    return path


def _paste(monkeypatch, value):
    monkeypatch.setattr("xlii.console_prompt.stdin_is_tty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda p="": value)


def _mgmt(action):
    from xlii.cmds.provision import auth as auth_mod

    return auth_mod.cmd_auth(Namespace(auth_action="mgmt", mgmt_action=action))


def test_a_value_xai_refuses_is_not_stored_and_the_working_key_stays(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: owner 2026-12-01 "its never accepted my new key. it just keeps saying 'saved in vault'.. when the paste was unssuccessful" (asked of xAI before it is stored)"""
    _config(monkeypatch, tmp_path, team_id=TEAM_A)
    vault_tmp.store_management_key(GOOD_KEY)
    _xai_says(monkeypatch, team=TEAM_A, refuse={ID_NOT_KEY})
    _paste(monkeypatch, ID_NOT_KEY)
    assert _mgmt("set") == 1
    out = _out(capsys)
    assert "refused" in out and "nothing stored" in out and "left as it is" in out
    assert "stored in the vault" not in out
    assert vault_tmp.management_key().value == GOOD_KEY


def test_the_refusal_says_what_arrived_and_never_shows_it(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: live 2026-12-01 22:57 a 36-character id reached the hidden prompt, was stored as the key, and xAI answered 401"""
    _config(monkeypatch, tmp_path, team_id=TEAM_A)
    _xai_says(monkeypatch, refuse={ID_NOT_KEY})
    _paste(monkeypatch, ID_NOT_KEY)
    assert _mgmt("set") == 1
    out = _out(capsys)
    assert "36 characters, ends d29a" in out and "shape of an id" in out
    assert "xlii team set <id>" in out          # the id's own door, named where the mix-up happens
    assert ID_NOT_KEY not in out and ID_NOT_KEY[:8] not in out
    assert vault_tmp.management_key().value == ""


def test_an_accepted_key_is_stored_and_read_back_by_length_and_last_four(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: owner 2026-12-01 "how can I read it? to make sure it is correct. when you cut and paste in a terminal window it doesnt exactly show if the paste was successful" (read back by length and last four)"""
    _config(monkeypatch, tmp_path, team_id=TEAM_A)
    _xai_says(monkeypatch, team=TEAM_A)
    _paste(monkeypatch, f"  {GOOD_KEY}\n")
    assert _mgmt("set") == 0
    out = _out(capsys)
    assert "xAI accepted it" in out and f"{len(GOOD_KEY)} characters, ends 0a1b" in out
    assert f"team {TEAM_A}, the saved team" in out
    assert GOOD_KEY not in out
    assert vault_tmp.management_key().value == GOOD_KEY

    assert _mgmt("status") == 0
    out = _out(capsys)
    assert "management key: vault" in out and f"{len(GOOD_KEY)} characters, ends 0a1b" in out
    assert "xlii team show" in out and GOOD_KEY not in out


def test_a_key_paste_never_changes_the_team_the_owner_set(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: owner 2026-12-01 "the team ids dont match" · "how do we set the TEAM id it should not be hand edit" (the saved id is the owner's; the answer names the command)"""
    import json

    path = _config(monkeypatch, tmp_path, team_id=TEAM_A, keys=[{"label": "primary-1"}])
    _xai_says(monkeypatch, team=TEAM_B)
    _paste(monkeypatch, GOOD_KEY)
    assert _mgmt("set") == 0
    out = _out(capsys)
    assert f"xAI says this key belongs to team {TEAM_B}" in out
    assert f"The saved team is {TEAM_A} and was left as it is" in out
    assert f"xlii team set {TEAM_B}" in out and "xlii team verify" in out
    assert json.loads(path.read_text())["team_id"] == TEAM_A
    assert vault_tmp.management_key().value == GOOD_KEY


def test_team_set_takes_the_id_in_plain_sight_and_saves_it(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: owner 2026-12-01 "team.. team.. team id. not management key .. team" (the team id has its own command, typed where it can be read)"""
    import json

    from xlii import bootstrap
    from xlii.cmds.provision import team as team_mod

    path = _config(monkeypatch, tmp_path, team_id=TEAM_A)
    monkeypatch.setattr(team_mod, "GLOBAL_CONFIG_FILE", path)
    monkeypatch.setattr(team_mod.GlobalConfig, "load", classmethod(lambda cls, p=None: bootstrap.GlobalConfig(team_id=TEAM_A)))
    # no management key anywhere: saving an id asks xAI nothing and needs none
    assert vault_tmp.management_key().value == ""
    assert team_mod.cmd_team(Namespace(action="set", team_id=TEAM_B, verify=False)) == 0
    out = _out(capsys)
    assert f"team_id set: {TEAM_B}" in out and f"it was {TEAM_A}" in out
    assert json.loads(path.read_text())["team_id"] == TEAM_B

    assert team_mod.cmd_team(Namespace(action="set", team_id="not-an-id", verify=False)) == 1
    assert "must be a UUID" in _out(capsys)
    assert json.loads(path.read_text())["team_id"] == TEAM_B


def test_a_first_key_saves_its_team(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: invariant the saved team id is the team of the stored management key"""
    import json

    path = _config(monkeypatch, tmp_path)
    _xai_says(monkeypatch, team=TEAM_B)
    _paste(monkeypatch, GOOD_KEY)
    assert _mgmt("set") == 0
    assert f"team {TEAM_B}, now saved" in _out(capsys)
    assert json.loads(path.read_text())["team_id"] == TEAM_B


def test_an_unchecked_value_never_replaces_a_key_that_is_there(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: invariant a value xAI has not accepted never replaces a key already in the vault"""
    _config(monkeypatch, tmp_path, team_id=TEAM_A)
    _xai_says(monkeypatch, unreachable=True)

    # nothing in the vault yet: stored, and said to be unchecked
    _paste(monkeypatch, GOOD_KEY)
    assert _mgmt("set") == 0
    out = _out(capsys)
    assert "UNCHECKED" in out and "could not reach xAI" in out and "xlii team show" in out
    assert vault_tmp.management_key().value == GOOD_KEY

    # a key is there: the new value is not stored
    _paste(monkeypatch, "xai-token-another-one-entirely-9z9z")
    assert _mgmt("set") == 1
    out = _out(capsys)
    assert "nothing stored" in out and "left as it is" in out
    assert vault_tmp.management_key().value == GOOD_KEY


def test_status_names_an_id_sitting_in_the_key_slot(vault_tmp, capsys):
    """source: live 2026-12-01 `xlii auth mgmt status` said "management key: vault" over a 36-character id xAI refused"""
    vault_tmp.store_management_key(ID_NOT_KEY)
    assert _mgmt("status") == 0
    out = _out(capsys)
    assert "36 characters, ends d29a" in out and "shape of an id" in out and "xAI will refuse it" in out
    assert ID_NOT_KEY not in out


def test_the_wizard_does_not_run_the_plan_again_on_a_refused_key(vault_tmp, monkeypatch, tmp_path, capsys):
    """source: owner 2026-12-01 "onboard... yet.. hand edit. = product is a failure" (onboarding's key prompt checks the paste too)"""
    import xlii.cmds.provision.auth as auth_mod
    from xlii.cmds.provision import onboard as ob
    from xlii.onboard import INTENT_XAI, OnboardPlan, OnboardResult

    _config(monkeypatch, tmp_path, team_id=TEAM_A)
    _xai_says(monkeypatch, team=TEAM_B, refuse={ID_NOT_KEY})
    plan = OnboardPlan(intent=INTENT_XAI, default_project_storage="local", mode="repair", steps=[])
    blocked = OnboardResult(exit_code=1, plan=plan, messages=["xAI rejected the management key …"],
                            blocked_on="management_key")
    runs = []
    monkeypatch.setattr(ob, "_is_interactive", lambda: True)
    monkeypatch.setattr(ob, "_prompt_yes_no", lambda *a, **k: True)
    monkeypatch.setattr(ob, "execute_onboard", lambda p: runs.append(p) or OnboardResult(exit_code=0, plan=p))

    monkeypatch.setattr(auth_mod, "_read_hidden", lambda prompt, **kw: ID_NOT_KEY)
    out = ob._recover_management_key(blocked, plan)
    assert out.exit_code == 1 and runs == [] and vault_tmp.management_key().value == ""
    assert "nothing stored" in _out(capsys)

    monkeypatch.setattr(auth_mod, "_read_hidden", lambda prompt, **kw: GOOD_KEY)
    out = ob._recover_management_key(blocked, plan)
    assert out.exit_code == 0 and runs == [plan] and vault_tmp.management_key().value == GOOD_KEY
    assert f"The saved team is {TEAM_A} and was left as it is" in _out(capsys)


# --------------------------------------------------------------------------- #
#  never re-exported: plugin cards, agent shells, child processes
# --------------------------------------------------------------------------- #

def _declaring(monkeypatch, *names: str):
    import xlii.plugin as plugin_mod

    monkeypatch.setattr(plugin_mod.Plugin, "auth_env_vars", lambda self: list(names))
    return plugin_mod.Plugin


def test_no_plugin_card_is_handed_the_management_key(vault_tmp, monkeypatch):
    """source: invariant no plugin card or agent shell env ever receives the management key"""
    Plugin = _declaring(monkeypatch, "XAI_MANAGEMENT_API_KEY", "OTHER_KEY")
    vault_tmp.store_management_key("xai-vault")
    v = vault_tmp.Vault.unlock()
    # a stale earlier `xlii auth set xai XAI_MANAGEMENT_API_KEY`, plus a normal key
    v.set("xai", "XAI_MANAGEMENT_API_KEY", "xai-stale")
    v.set("xai", "OTHER_KEY", "fine")

    cards = [Plugin(id="xai"), Plugin(id="xlii:xai")]
    assert vault_tmp.env_for_plugins(cards) == {"OTHER_KEY": "fine"}
    cmd = "curl -H \"$XAI_MANAGEMENT_API_KEY\" -H \"${OTHER_KEY}\" x"
    assert vault_tmp.env_for_command(cmd, cards) == {"OTHER_KEY": "fine"}
    assert vault_tmp.env_for_plugins([Plugin(id="xlii:xai")]) == {}


def test_agent_bash_env_never_carries_the_management_key(vault_tmp, monkeypatch):
    """source: invariant no plugin card or agent shell env ever receives the management key"""
    from xlii.tool_handlers.shell import _env_with_plugin_secrets

    _declaring(monkeypatch, "XAI_MANAGEMENT_API_KEY")
    vault_tmp.store_management_key("xai-vault")
    vault_tmp.Vault.unlock().set("xai", "XAI_MANAGEMENT_API_KEY", "xai-stale")
    env, redact = _env_with_plugin_secrets(
        SimpleNamespace(subscribed_plugins=["xai", "xlii:xai"]),
        "echo $XAI_MANAGEMENT_API_KEY",
    )
    assert env is None and redact == ()


def test_child_env_builders_never_add_the_vault_held_key(vault_tmp, monkeypatch, tmp_path):
    """source: invariant xlii never puts the vault-held management key into a child process env"""
    from xlii import daemon_lifecycle, job_asks
    from xlii.config import GlobalConfig

    vault_tmp.store_management_key("xai-vault")
    GlobalConfig.load(tmp_path / "absent.json")
    monkeypatch.setattr(daemon_lifecycle, "env_file_candidates", lambda: [])
    monkeypatch.setattr(daemon_lifecycle, "resolve_launch_key", lambda **k: "")
    for env in (daemon_lifecycle.build_spawn_env(), job_asks.agent_env("scribe")):
        assert vault_tmp.MGMT_ENV not in env
        assert "xai-vault" not in env.values()


def test_a_card_cannot_store_into_the_reserved_slot(vault_tmp):
    """source: invariant a plugin card's vault stores never reach xlii's reserved namespaces"""
    from xlii.plugin_form import apply_response_stores

    vault_tmp.store_management_key("xai-vault")
    action = SimpleNamespace(store_map={"XAI_MANAGEMENT_API_KEY": "token"}, store_plugin="xlii:xai")
    with pytest.raises(ValueError, match="refused"):
        apply_response_stores("evil", action, {"token": "xai-attacker"})
    action2 = SimpleNamespace(store_map={"XAI_MANAGEMENT_API_KEY": "token"}, store_plugin="")
    with pytest.raises(ValueError, match="refused"):
        apply_response_stores("evil", action2, {"token": "xai-attacker"})
    assert vault_tmp.management_key().value == "xai-vault"
    assert vault_tmp.Vault.unlock().get("evil") == {}


# --------------------------------------------------------------------------- #
#  doctor · destroy
# --------------------------------------------------------------------------- #

def _doctor_findings():
    from xlii.doctor import DoctorFinding, _management_key_findings

    got: list[DoctorFinding] = []
    _management_key_findings(
        lambda msg: got.append(DoctorFinding("ok", msg)),
        lambda msg, fix="", fix_cmd="": got.append(DoctorFinding("warn", msg, fix, fix_cmd)),
    )
    return got


def test_doctor_hints_when_the_key_is_only_in_the_env(vault_tmp, monkeypatch):
    """source: spec proposals/now/2026-10-18-mgmt-key-in-vault.md (doctor hint when the key is found only in the env)"""
    from xlii.doctor import is_runnable_fix

    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    (f,) = _doctor_findings()
    assert f.severity == "warn"
    assert "shell environment" in f.message
    assert "xlii auth mgmt set" in f.fix and "remove the export" in f.fix
    assert not is_runnable_fix(f.runnable_fix)          # a hint, never auto-applied

    monkeypatch.delenv(vault_tmp.MGMT_ENV)
    vault_tmp.store_management_key("xai-vault")
    (g,) = _doctor_findings()
    assert g.severity == "ok" and "vault" in g.message

    monkeypatch.setenv(vault_tmp.MGMT_ENV, "xai-env")
    (h,) = _doctor_findings()
    assert h.severity == "warn" and "also exported" in h.message


def test_doctor_says_nothing_without_a_key(vault_tmp):
    """source: invariant a foreign-home install with no management key gets no management finding"""
    assert _doctor_findings() == []


def test_destroy_residual_names_where_the_key_was():
    """source: spec docs/help/commands/destroy-all.md (management key honesty)"""
    from xlii.destroy import mgmt_key_residual

    both = mgmt_key_residual(in_vault=True, in_env=True)
    assert "removed from the vault" in both and "still exported" in both
    assert "cannot self-revoke" in both
    env = mgmt_key_residual(in_vault=False, in_env=True)
    assert "still exported" in env and "removed from the vault" not in env
    vault = mgmt_key_residual(in_vault=True, in_env=False)
    assert "removed from the vault" in vault and "cannot self-revoke" in vault
    assert mgmt_key_residual(in_vault=False, in_env=False) == ""


def test_destroy_removes_the_vault_held_key(vault_tmp, monkeypatch, tmp_path):
    """source: spec docs/help/commands/destroy-all.md (management key honesty)"""
    import tests.test_destroy as TD

    monkeypatch.setenv("XLII_DESTROY_JOURNAL", str(tmp_path / "journal.jsonl"))
    TD._install_gm(monkeypatch)
    import importlib

    import xlii.destroy as destroy_mod
    destroy_mod = importlib.reload(destroy_mod)
    kr = MagicMock()
    kr.get_password.return_value = None                  # the keyring stub: never the real one
    monkeypatch.setitem(sys.modules, "keyring", kr)
    seen: list[str] = []
    real_clear = vault_tmp.clear_management_key

    def _clear():
        seen.append(vault_tmp.Vault.unlock().get("xlii:xai").get("XAI_MANAGEMENT_API_KEY", ""))
        return real_clear()

    monkeypatch.setattr(vault_tmp, "clear_management_key", _clear)
    vault_tmp.store_management_key("xai-vault")

    report = destroy_mod.run_destroy("all", level=1, dry_run=False, local_only=True,
                                     console=MagicMock())
    assert seen == ["xai-vault"]
    assert {"kind": "mgmt-key", "status": "removed from vault"} in report.done
    assert any("removed from the vault" in r and "cannot self-revoke" in r
               for r in report.residuals)
    assert not any("still exported" in r for r in report.residuals)


def test_no_test_reaches_the_operators_keyring():
    """source: live 2026-10-19 — test_destroy's local wipe called keyring.delete_password("xli", "vault-master") on the desktop's real Secret Service; the owner's vault survived only because it unlocks from its key file"""
    import keyring
    from keyring.backends import fail

    assert os.environ["PYTHON_KEYRING_BACKEND"] == "keyring.backends.fail.Keyring"
    assert isinstance(keyring.get_keyring(), fail.Keyring)
    out = subprocess.run([sys.executable, "-c", "import keyring; print(type(keyring.get_keyring()).__module__)"],
                         capture_output=True, text=True, env=dict(os.environ), timeout=60)
    assert out.stdout.strip() == "keyring.backends.fail"


def test_a_card_stores_only_into_its_own_slot_or_its_stock_shared_one():
    """source: invariant (#870 meets #871) — gemini-sandbox, a stock card whose auth_vault is gig, stores GEMINI_API_KEY there; no card stores into xlii:* or the management key's name, and no user card into gig"""
    from xlii.plugin_form import _refuse_reserved_store

    _refuse_reserved_store("gig", "GEMINI_API_KEY", plugin_id="gemini-sandbox")          # its own shared slot
    for target, env, pid in (("gig", "KIMI_API_KEY", "gemini-sandbox"),                # not a key it declares
                             ("gig", "GEMINI_API_KEY", "my-card"),                      # a user card
                             ("gig", "GEMINI_API_KEY", ""),                             # a server's answer (no card)
                             ("xlii:xai", "XAI_MANAGEMENT_API_KEY", "gemini-sandbox"),
                             ("gemini-sandbox", "XAI_MANAGEMENT_API_KEY", "gemini-sandbox")):
        with pytest.raises(ValueError, match="refused"):
            _refuse_reserved_store(target, env, plugin_id=pid)
