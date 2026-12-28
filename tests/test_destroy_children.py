"""destroy all cuts the children off from the throne first, the throne last;
destroy node cuts off that child only (proposals/leave-only-footprints.md P5,
the throne's half — owner 2026-10-24 "lets do the throne side now")."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from xlii import destroy


def _cfg():
    saved = []
    cfg = NS(
        xmpp={"domain": "home.example", "admin_remote": "house",
              "accounts": {"node1": {"jid": "node1@home.example", "role": "node", "node": "node1"},
                           "node1desk": {"jid": "node1desk@home.example", "role": "face",
                                         "node": "node1"},
                           "me": {"jid": "me@home.example", "role": "me", "node": ""}}},
        fabric_nodes={"node1": {"remote": "node1"}, "box2": {"remote": "box2-sftp"}},
    )
    cfg.save = lambda: saved.append(True)
    return cfg


@pytest.fixture
def house(monkeypatch, tmp_path):
    cfg = _cfg()
    ran, removed = [], []
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: cfg))
    monkeypatch.setattr("xlii.jid_house._default_exec", lambda c: ran.append)
    monkeypatch.setattr("xlii.remotefs.remove_connection", lambda name: removed.append(name) or True)
    monkeypatch.setattr(destroy, "_gate_level1", lambda console: None)
    wiped = []
    monkeypatch.setattr(destroy, "_wipe_local_tree", lambda **k: wiped.append(True))
    monkeypatch.setattr(destroy, "_remote_revoke", lambda *a, **k: True)
    monkeypatch.setattr(destroy, "load_minted", lambda: destroy.Manifest())
    monkeypatch.setattr("xlii.vault.management_key",
                        lambda: NS(value="mk", in_vault=False, in_env=False))
    monkeypatch.setattr("xlii.vault.wipe_vault_verified", lambda: NS(wiped=True, residuals=[]))
    monkeypatch.setattr("xlii.vault.clear_admin_secret", lambda: None)
    return NS(cfg=cfg, ran=ran, removed=removed, wiped=wiped, journal=tmp_path / "j.jsonl")


def test_the_children_on_paper_are_the_ledger_and_fabric_nodes(house):
    """source: spec proposals/leave-only-footprints.md P5 (throne destroy-all walks paper)"""
    assert destroy.child_nodes(house.cfg) == ["box2", "node1"]


def test_destroy_node_cuts_that_child_off_and_never_touches_the_throne(house):
    """source: invariant a node aimed at from the throne is cut off from it; the throne's own keys and files are never part of a node's destroy"""
    rep = destroy.run_destroy("node", target="node1", level=1, dry_run=False,
                              journal_path=house.journal)
    assert house.wiped == []                                   # the throne's files: untouched
    assert house.ran == ["sudo -n prosodyctl deluser node1@home.example",
                         "sudo -n prosodyctl deluser node1desk@home.example"]
    assert "node1" not in house.cfg.xmpp["accounts"] and "me" in house.cfg.xmpp["accounts"]
    assert "node1" not in house.cfg.fabric_nodes and house.removed == ["node1"]
    assert any("its own disk is untouched" in r for r in rep.residuals)


def test_destroy_all_cuts_every_child_before_the_throne(house):
    """source: spec proposals/leave-only-footprints.md (destroy all: farthest first, throne last)"""
    rep = destroy.run_destroy("all", level=1, dry_run=False, journal_path=house.journal)
    kinds = [d["kind"] for d in rep.done]
    assert kinds[:3] == ["child-fabric", "child-jid", "child-jid"]   # box2, then node1's two
    assert house.wiped == [True]                                      # the throne went last
    assert house.cfg.fabric_nodes == {}


def test_the_dry_run_plans_the_children_and_changes_nothing(house):
    """source: spec proposals/leave-only-footprints.md (dry-run changes nothing; the plan is journalled before the first child)"""
    rep = destroy.run_destroy("all", level=0, journal_path=house.journal)
    assert [p["kind"] for p in rep.planned[:3]] == ["child-fabric", "child-jid", "child-jid"]
    assert house.ran == [] and house.removed == [] and "node1" in house.cfg.fabric_nodes


def test_local_only_leaves_the_children_and_says_so(house):
    """source: invariant --local-only reaches nothing over the network; the children it did not cut are named"""
    rep = destroy.run_destroy("all", level=1, dry_run=False, local_only=True,
                              journal_path=house.journal)
    assert house.ran == [] and any("children not cut off" in r for r in rep.residuals)


def test_a_byo_server_leaves_the_deluser_command(house, monkeypatch):
    """source: spec proposals/leave-only-footprints.md (Prosody disable; a BYO server gets the exact command)"""
    monkeypatch.setattr("xlii.jid_house._default_exec", lambda c: None)
    rep = destroy.run_destroy("node", target="node1", level=1, dry_run=False,
                              journal_path=house.journal)
    assert any("run on the XMPP host: sudo -n prosodyctl deluser node1@home.example" in r
               for r in rep.residuals)
    assert "node1" not in house.cfg.xmpp["accounts"]


def test_a_node_not_on_paper_is_refused(house):
    """source: spec proposals/leave-only-footprints.md (missing paper → no-op + disclose)"""
    rep = destroy.run_destroy("node", target="stranger", level=1, dry_run=False,
                              journal_path=house.journal)
    assert rep.residuals == ["not on paper"] and house.ran == []
