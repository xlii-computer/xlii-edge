"""The machines in the house map (proposals/mojo-knows-its-house.md K1): this
one, and every name a roster node goes by."""

from __future__ import annotations

import argparse
import os
from types import SimpleNamespace

import pytest

from tests.test_seat_run import _cfg, _oneshot_capture, _roster
from xlii import house_map as H

NODES = {"cloudbox": {"remote": "cloudbox", "aliases": ["xlii-node"], "what": "the always-on AWS box"},
         "node1": {"remote": "laptop"}}
CONNS = {"cloudbox": {"host": "app-box.tail0000.ts.net", "protocol": "sftp"},
         "laptop": {"host": "192.0.2.10", "protocol": "sftp"}}


def _house_cfg(*, throne=True, nodes=None, conns=None):
    return SimpleNamespace(management_api_key="mgmt" if throne else "", jobs={},
                           fabric_nodes=NODES if nodes is None else nodes,
                           ftp_connections=CONNS if conns is None else conns)


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setattr(H, "_hostname", lambda: "deskbox")
    monkeypatch.setattr(H, "_config", lambda: _house_cfg())
    H._CACHE.clear()
    _roster({"doctor": {"cap": "worker", "hire": "read", "brain": "pool"}})
    yield tmp_path
    H._CACHE.clear()


def test_mojos_prompt_says_which_machine_this_is_and_every_name_a_node_goes_by(house):
    """source: owner 2026-11-30 "it doesnt even know what it, itself, is\""""
    from xlii.turn_prompt import house_assigner_addendum

    text = house_assigner_addendum()
    assert '[HOUSE MAP] this machine: deskbox — the throne (it posts jobs as "throne").' in text
    assert "cloudbox — the always-on AWS box (also called xlii-node, app-box)" in text
    assert "node1 (also called laptop)" in text
    assert H.NODE_RULE in text


def test_a_machine_that_is_not_the_throne_says_so(house, monkeypatch):
    """source: shape"""
    monkeypatch.setattr(H, "_config", lambda: _house_cfg(throne=False, nodes={}))
    line = H.nodes_line(H.build())
    assert line.startswith("[HOUSE MAP] this machine: deskbox — a node, not the throne")
    assert "nodes: none recorded." in line


def test_a_remotes_own_names_are_aliases_and_an_address_is_not(house):
    """source: spec proposals/mojo-knows-its-house.md (one record of names: the owner's aliases, then the names the remote already has)"""
    assert H.host_label("app-box.tail0000.ts.net") == "app-box"
    assert H.host_label("192.0.2.10") == "" and H.host_label("[fe80::1]") == "" and H.host_label("") == ""
    assert H.node_aliases("cloudbox", NODES["cloudbox"], CONNS) == ["xlii-node", "app-box"]
    assert H.node_aliases("node1", NODES["node1"], CONNS) == ["laptop"]          # the remote's name; no label for an address
    assert H.node_aliases("box", {"remote": "box", "aliases": ["Box", "not a name", "tail"]}, {}) == ["tail"]


def test_an_ask_that_names_a_node_by_another_name_reaches_the_seat_resolved(house, tmp_path):
    """source: spec proposals/mojo-knows-its-house.md K1 gate (a ticket that says app-box reaches doctor resolved to cloudbox)"""
    from xlii.seat_run import post_house_seat

    oneshot, cap = _oneshot_capture()
    task = "check whether the key on app-box still works"
    post_house_seat("doctor", task, _cfg(tmp_path), oneshot=oneshot)
    assert cap["task"].startswith(task + "\n\n[house] the machines this ask names: ")
    assert ("app-box = the node cloudbox (the always-on AWS box; also called xlii-node; remote cloudbox)"
            in cap["task"])
    post_house_seat("doctor", "what is your job", _cfg(tmp_path), oneshot=oneshot)
    assert cap["task"] == "what is your job"                     # an ask that names no machine is the task alone


def test_a_node_is_named_by_whole_words_never_inside_a_handle_or_a_link(house):
    """source: shape"""
    m = H.build()

    def named(text):
        return [(word, n.name) for word, n in H.nodes_named(text, m)]

    assert named("is APP-BOX up?") == [("app-box", "cloudbox")]
    assert named("ssh laptop, then look at xlii-node") == [("xlii-node", "cloudbox"), ("laptop", "node1")]   # roster order
    assert named("the host is app-box.tail0000.ts.net") == [("app-box", "cloudbox")]
    assert named("cloudbox and app-box") == [("cloudbox", "cloudbox")]          # one machine, said once
    assert named("app-boxes, my-app-box, @app-box, https://app-box.example/x") == []
    assert H.node_note("nothing about machines", m) == ""
    assert H.node_note("restart cloudbox", m).startswith(
        "[house] the machines this ask names: cloudbox (the always-on AWS box; also called xlii-node, app-box; "
        "remote cloudbox).")


def test_a_name_two_nodes_share_names_neither(house, monkeypatch):
    """source: invariant one name means one machine"""
    nodes = {"alpha": {"remote": "alpha", "aliases": ["shared", "beta"]},
             "beta": {"remote": "beta", "aliases": ["shared", "mine"]}}
    monkeypatch.setattr(H, "_config", lambda: _house_cfg(nodes=nodes, conns={}))
    m = H.build()
    by = {n.name: n.aliases for n in m.nodes}
    assert by == {"alpha": ["shared"], "beta": ["mine"]}      # the first holder keeps it; a node's name is never an alias
    assert any("'beta' on alpha" in n for n in m.notes) and any("'shared' on beta" in n for n in m.notes)


def test_the_map_follows_the_config_file(house, tmp_path, monkeypatch):
    """source: invariant the map is rebuilt when a file it reads changes, never per turn"""
    cfg_file = tmp_path / "config" / "config.json"
    cfg_file.write_text("{}")
    monkeypatch.setattr("xlii.config.GLOBAL_CONFIG_FILE", cfg_file)
    first = H.current()
    assert H.current() is first
    assert "cloudbox" in H.nodes_line(first) and "## Machines" in (H.map_dir() / "map.md").read_text()
    monkeypatch.setattr(H, "_config", lambda: _house_cfg(nodes={}))
    st = cfg_file.stat()
    os.utime(cfg_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    second = H.current()
    assert second is not first and H.digest(second) != H.digest(first)
    assert "nodes: none recorded" in H.nodes_line(second)


def _add(monkeypatch, cfg, *argv_alias, name="cloudbox", what=None):
    from xlii.cmds import fabric as F

    monkeypatch.setattr(F, "_require_sftp_remote", lambda remote: None)
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: cfg))
    return F.cmd_fabric_add_node(argparse.Namespace(
        name=name, remote=name, chat_state="", persona="", alias=list(argv_alias), what=what))


def test_the_owner_records_a_nodes_other_names_and_a_re_add_keeps_them(house, monkeypatch, capsys):
    """source: spec proposals/mojo-knows-its-house.md K1 (aliases on a node)"""
    cfg = SimpleNamespace(fabric_nodes={}, save=lambda: None)
    assert _add(monkeypatch, cfg, "xlii-node", "xlii-node", what="the  always-on AWS box") == 0
    assert cfg.fabric_nodes["cloudbox"] == {"remote": "cloudbox", "aliases": ["xlii-node"],
                                          "what": "the always-on AWS box"}
    assert "also called xlii-node · the always-on AWS box" in capsys.readouterr().out
    assert _add(monkeypatch, cfg) == 0                                  # re-added with neither flag
    assert cfg.fabric_nodes["cloudbox"]["aliases"] == ["xlii-node"]
    assert cfg.fabric_nodes["cloudbox"]["what"] == "the always-on AWS box"
    assert _add(monkeypatch, cfg, "the-box") == 0                       # given: they replace
    assert cfg.fabric_nodes["cloudbox"]["aliases"] == ["the-box"]


def test_an_alias_that_names_another_node_is_refused(house, monkeypatch, capsys):
    """source: invariant one name means one machine"""
    cfg = SimpleNamespace(fabric_nodes={"node1": {"remote": "notebook", "aliases": ["laptop"]}}, save=lambda: None)
    assert _add(monkeypatch, cfg, "laptop") == 1
    assert "already names the node 'node1'" in capsys.readouterr().err
    assert _add(monkeypatch, cfg, "node1") == 1
    assert _add(monkeypatch, cfg, "not a name") == 1
    assert "is not a name" in capsys.readouterr().err
    assert "cloudbox" not in cfg.fabric_nodes
