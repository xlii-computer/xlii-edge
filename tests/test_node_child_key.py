"""A node's capped xAI child (proposals/node-install.md N1.5): the throne mints
it, shows it once, keeps only its id; the node seals it with `xlii keys add`;
prune protects it; `--revoke-xai` takes it back. Against a fake xAI."""

from __future__ import annotations

import argparse
import json

import pytest
from cryptography.fernet import Fernet

from xlii import bootstrap, config as C, node_keys
from xlii.cmds import nodes
from xlii.cmds.provision import keys as keys_cmd
from xlii.config import GlobalConfig

# Synthetic: the xai-SECRET-* shape is allowlisted in .gitleaks.toml.
SECRET = "xai-SECRET-child-0a1b2c"


@pytest.fixture
def pinned(monkeypatch, tmp_path):
    """Config + vault in a tmp dir, pinned at the module-attr level (the
    2026-07-20 rule: never let a frozen GLOBAL_CONFIG_FILE reach the real one)."""
    import xlii.vault as V

    cdir = tmp_path / "xlii-config"
    cdir.mkdir()
    cfg_file = cdir / "config.json"
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cdir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_file)
    monkeypatch.setattr(bootstrap, "GLOBAL_CONFIG_FILE", cfg_file, raising=False)
    monkeypatch.setattr(V, "VAULT_FILE", cdir / "vault.enc")
    monkeypatch.setattr(V, "KEY_FILE", cdir / ".vault-key")
    monkeypatch.setenv(V.ENV_VAR, Fernet.generate_key().decode())
    cfg_file.write_text(json.dumps({"keys": [], "team_id": "team-1"}))
    return cfg_file


def _cfg(mgmt="mgmt"):
    cfg = GlobalConfig.load()
    if mgmt:
        cfg.management_api_key = mgmt
    return cfg


def _fake_create(calls):
    def _create(mgmt, team_id, name, **kw):
        calls.append({"mgmt": mgmt, "team_id": team_id, "name": name, **kw})
        return {"api_key": SECRET, "apiKeyId": "kid-child-1", "expireTime": "2027-02-13T00:00:00Z"}
    return _create


def _arm(monkeypatch, calls=None):
    """A fake xAI: the create answers, the management-key check passes without the wire."""
    monkeypatch.setattr(node_keys, "create_api_key", _fake_create([] if calls is None else calls))
    monkeypatch.setattr(node_keys, "check_management_key", lambda cfg: "mgmt")


def test_mint_names_caps_records_the_id_and_never_keeps_the_secret(pinned, monkeypatch):
    """source: owner 2026-11-15 "you have me putting a mgmt key on aws?" — the throne mints the node's capped child; the secret is shown once and recorded nowhere"""
    calls = []
    _arm(monkeypatch, calls)
    child = node_keys.mint_child(_cfg(), "node1")
    assert calls == [{"mgmt": "mgmt", "team_id": "team-1", "name": "xlii-node-node1",
                      "qps": 5, "qpm": 300, "expire_days": 90}]
    assert child.secret == SECRET and child.api_key_id == "kid-child-1"
    assert SECRET not in repr(child)
    disk = pinned.read_text()
    assert SECRET not in disk
    rec = json.loads(disk)["node_children"]["node1"]
    assert rec["name"] == "xlii-node-node1" and rec["api_key_id"] == "kid-child-1"
    assert rec["expire_time"].startswith("2027-02-13") and rec["qps"] == 5
    assert json.loads(disk)["keys"] == []      # the child is not the throne's pool


def test_a_second_mint_is_refused_until_the_child_is_revoked(pinned, monkeypatch):
    """source: invariant one child per node — a second mint names --revoke-xai and calls xAI zero times"""
    calls = []
    _arm(monkeypatch, calls)
    node_keys.mint_child(_cfg(), "node1")
    with pytest.raises(node_keys.ChildKeyError, match="--revoke-xai"):
        node_keys.mint_child(_cfg(), "node1")
    assert len(calls) == 1


def test_without_a_management_key_nothing_is_minted(pinned, monkeypatch):
    """source: spec proposals/node-install.md N1.5 — the mint needs the throne's management key and says where it lives"""
    calls = []
    monkeypatch.setattr(node_keys, "create_api_key", _fake_create(calls))     # the real check runs: no key → refused before xAI
    monkeypatch.delenv("XAI_MANAGEMENT_API_KEY", raising=False)
    with pytest.raises(bootstrap.BootstrapError):
        node_keys.mint_child(_cfg(mgmt=None), "node1")
    assert calls == [] and "node_children" not in json.loads(pinned.read_text())


def test_revoke_deletes_the_child_on_xai_and_forgets_it(pinned, monkeypatch):
    """source: owner 2026-11-08 "the throne should be able to make em 'go dark'" — revoke deletes by id and drops the record"""
    deleted = []
    _arm(monkeypatch)
    monkeypatch.setattr(node_keys, "delete_api_key", lambda mgmt, team, kid: deleted.append((mgmt, team, kid)))
    node_keys.mint_child(_cfg(), "node1")
    dropped = node_keys.revoke_child(_cfg(), "node1")
    assert deleted == [("mgmt", "team-1", "kid-child-1")] and dropped["name"] == "xlii-node-node1"
    assert json.loads(pinned.read_text())["node_children"] == {}
    with pytest.raises(node_keys.ChildKeyError, match="nothing to revoke"):
        node_keys.revoke_child(_cfg(), "node1")


def test_prune_protects_a_nodes_child_like_the_pool(pinned, monkeypatch):
    """source: invariant `xlii keys prune` never deletes a child the throne minted for a node"""
    _arm(monkeypatch)
    node_keys.mint_child(_cfg(), "node1")
    server = [
        {"name": "xlii-node-node1", "apiKeyId": "kid-child-1", "createTime": "2026-01-01T00:00:00Z"},
        {"name": "xlii-worker-9", "apiKeyId": "kid-orphan", "createTime": "2026-01-01T00:00:00Z"},
    ]
    monkeypatch.setattr(bootstrap, "list_api_keys", lambda mgmt, team: server)
    plan = bootstrap.plan_prune(_cfg(), "team-1")
    assert [k["name"] for k in plan.candidates] == ["xlii-worker-9"]
    assert plan.protected == 1


def _args(**kw):
    base = {"mint_xai": False, "revoke_xai": False, "xai_expire_days": 0}
    base.update(kw)
    return argparse.Namespace(**base)


def test_the_mint_flag_refuses_anyone_but_the_owner_at_the_desk(pinned, monkeypatch, capsys):
    """source: spec proposals/node-install.md — a key is minted by a person at a terminal, never a seat, a job or the phone"""
    calls = []
    _arm(monkeypatch, calls)
    monkeypatch.setattr(nodes, "owner_present", lambda console: False)
    assert nodes._child_key(_cfg(), "node1", _args(mint_xai=True)) == 1
    assert calls == [] and "at the desk" in capsys.readouterr().out


def test_the_mint_flag_shows_the_secret_once_with_the_nodes_line(pinned, monkeypatch, capsys):
    """source: owner 2026-11-15 "build the mint-xai door" — the owner reads the key once and the two lines to type on the node"""
    _arm(monkeypatch)
    monkeypatch.setattr(nodes, "owner_present", lambda console: True)
    assert nodes._child_key(_cfg(), "node1", _args(mint_xai=True)) == 0
    out = capsys.readouterr().out
    assert out.count(SECRET) == 1
    assert "xlii keys add node-node1 --replace-all" in out
    assert "xlii node setup node1 --revoke-xai" in out
    assert "xlii-node-node1" in out and "5 qps" in out


def test_keys_add_seals_the_child_in_the_nodes_own_vault_without_a_management_key(pinned, monkeypatch, capsys):
    """source: spec proposals/node-install.md — "its own first-run onboarding is the step that puts its keys in its own vault": no management key, no network, no plaintext on disk"""
    pinned.write_text(json.dumps({"keys": [{"label": "primary", "api_key": "xai-SECRET-dead-0001"},
                                           {"label": "worker-1", "api_key": "xai-SECRET-dead-0002"}]}))
    monkeypatch.delenv("XAI_MANAGEMENT_API_KEY", raising=False)
    monkeypatch.setattr(keys_cmd, "_read_hidden", lambda prompt, **kw: SECRET)
    rc = keys_cmd.cmd_keys(argparse.Namespace(action="add", label="node-node1", replace_all=True))
    assert rc == 0
    raw = pinned.read_text()
    data = json.loads(raw)
    assert [e["label"] for e in data["keys"]] == ["node-node1"]
    assert data["keys"][0]["vault_ref"] and "api_key" not in data["keys"][0]
    assert SECRET not in raw and "dead" not in raw
    assert GlobalConfig.load().key_pairs()[0].api_key == SECRET
    assert "restart" in capsys.readouterr().out


def test_keys_add_refuses_a_non_xai_string_and_a_taken_label(pinned, monkeypatch):
    """source: invariant keys add stores an xAI chat key under a free label, or nothing"""
    pinned.write_text(json.dumps({"keys": [{"label": "node-node1", "api_key": "xai-SECRET-dead-0003"}]}))
    before = pinned.read_text()
    monkeypatch.setattr(keys_cmd, "_read_hidden", lambda prompt, **kw: "sk-ant-SYNTHETIC-41d2")
    assert keys_cmd.cmd_keys(argparse.Namespace(action="add", label="node-node2", replace_all=False)) == 1
    monkeypatch.setattr(keys_cmd, "_read_hidden", lambda prompt, **kw: SECRET)
    assert keys_cmd.cmd_keys(argparse.Namespace(action="add", label="node-node1", replace_all=False)) == 1
    assert pinned.read_text() == before


def _setup_args(name, **kw):
    base = {"name": name, "remote": "", "journal": "", "gig": "", "key_path": "", "new_key": False,
            "mint_xai": False, "revoke_xai": False, "xai_expire_days": 0}
    base.update(kw)
    return argparse.Namespace(**base)


def test_the_mint_flag_takes_a_rostered_node_by_its_own_name_without_the_limb_ceremony(pinned, monkeypatch, capsys):
    """source: live 2026-11-15 the AWS box is rostered as `cloudbox`, not node1 — `node setup cloudbox --mint-xai` mints its child and mints no JID"""
    pinned.write_text(json.dumps({"keys": [], "team_id": "team-1",
                                  "fabric_nodes": {"cloudbox": {"remote": "cloudbox"}}}))
    calls = []
    _arm(monkeypatch, calls)
    monkeypatch.setattr(nodes, "owner_present", lambda console: True)
    monkeypatch.setattr(nodes, "add_account", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no JID ceremony for a key door")))
    assert nodes.cmd_node_setup(_setup_args("cloudbox", mint_xai=True)) == 0
    assert [c["name"] for c in calls] == ["xlii-node-cloudbox"]
    out = capsys.readouterr().out
    assert out.count(SECRET) == 1 and "xlii keys add node-cloudbox --replace-all" in out
    assert json.loads(pinned.read_text())["node_children"]["cloudbox"]["name"] == "xlii-node-cloudbox"


def test_an_unrostered_non_limb_name_is_still_refused(pinned, monkeypatch, capsys):
    """source: invariant the key door opens for a limb or a rostered node, never for a stray name"""
    calls = []
    _arm(monkeypatch, calls)
    monkeypatch.setattr(nodes, "owner_present", lambda console: True)
    assert nodes.cmd_node_setup(_setup_args("somebox", mint_xai=True)) == 1
    assert calls == [] and "limbs are node1, node2" in capsys.readouterr().out
