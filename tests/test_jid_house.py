"""House JID mint — the rider creates addresses, not an agent over SSH."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.jid_house import (
    JidError,
    add_account,
    face_localpart,
    house_domain,
    list_accounts,
    register_command,
    set_house,
)


def _cfg(**extra):
    box = {"xmpp": dict(extra.pop("xmpp", {})), "saves": 0}

    def save():
        box["saves"] += 1

    return SimpleNamespace(xmpp=box["xmpp"], save=save, _box=box)


def test_node_setup_refuses_hostname(monkeypatch):
    """source: invariant node setup refuses hostname"""
    from argparse import Namespace
    from xlii.cmds.nodes import cmd_node_setup

    cfg = _cfg(xmpp={"domain": "home.example"})
    cfg.fabric_nodes = {}
    monkeypatch.setattr("xlii.cmds.nodes.GlobalConfig", SimpleNamespace(load=lambda: cfg))
    rc = cmd_node_setup(Namespace(
        name="laptop", remote="", gig="", mint_xai=False, new_key=False,
    ))
    assert rc == 1


def test_next_node_name_skips_taken_limbs():
    """source: shape"""
    from xlii.jid_house import next_node_name

    cfg = _cfg(xmpp={"accounts": {
        "node1": {"jid": "node1@h", "role": "node", "node": "node1"},
    }})
    cfg.fabric_nodes = {"node2": {"remote": "node2"}}
    assert next_node_name(cfg) == "node3"
    assert next_node_name(_cfg()) == "node1"


def test_face_localpart_is_the_body_not_a_second_account():
    """source: spec proposals/house-team.md (the house JID mint: the rider creates addresses)"""
    assert face_localpart("node1") == "node1"
    assert "desk" not in face_localpart("node1")
    with pytest.raises(JidError):
        face_localpart("2laptop")


def test_register_command_is_quoted_and_noninteractive():
    """source: shape"""
    cmd = register_command("node1", "home.example", "p a'ss")
    assert cmd.startswith("sudo -n prosodyctl register ")
    assert "node1" in cmd
    assert "home.example" in cmd
    assert "in-band" not in cmd.lower()


def test_set_house_persists_domain_and_remote():
    """source: shape"""
    cfg = _cfg()
    set_house(cfg, domain="home.example", admin_remote="cloudbox")
    assert house_domain(cfg) == "home.example"
    assert cfg.xmpp["admin_remote"] == "cloudbox"
    assert cfg._box["saves"] == 1


def test_add_without_admin_remote_ledgers_and_returns_command(monkeypatch):
    """source: shape"""
    cfg = _cfg(xmpp={"domain": "home.example"})
    monkeypatch.setattr("xlii.jid_house._store_password", lambda *_a, **_k: True)
    mint = add_account(cfg, "me", role="me")
    assert mint.jid == "me@home.example"
    assert mint.registered is False
    assert "prosodyctl register" in mint.command
    assert "me" in mint.command
    assert list_accounts(cfg)[0].jid == mint.jid


def test_add_runs_exec_when_provided(monkeypatch):
    """source: shape"""
    cfg = _cfg(xmpp={"domain": "home.example", "admin_remote": "cloudbox"})
    seen = []
    monkeypatch.setattr("xlii.jid_house._store_password", lambda *_a, **_k: True)
    mint = add_account(
        cfg, "node1", role="node", node="node1",
        exec_fn=lambda cmd: seen.append(cmd) or b"ok",
    )
    assert mint.registered is True
    assert mint.node == "node1"
    assert mint.role == "node"
    assert seen and "node1" in seen[0]
    assert "desk" not in seen[0]


def test_add_duplicate_refuses():
    """source: invariant add duplicate refuses"""
    cfg = _cfg(xmpp={
        "domain": "home.example",
        "accounts": {"laptop": {"jid": "laptop@home.example", "role": "node"}},
    })
    with pytest.raises(JidError, match="already"):
        add_account(cfg, "laptop", role="node", register=False)


def test_adopt_does_not_call_exec(monkeypatch):
    """source: shape"""
    cfg = _cfg(xmpp={"domain": "home.example"})
    monkeypatch.setattr("xlii.jid_house._store_password", lambda *_a, **_k: False)
    mint = add_account(cfg, "throne", role="throne", adopt=True, exec_fn=lambda *_: (_ for _ in ()).throw(RuntimeError("no")))
    assert mint.registered is False
    assert mint.jid.endswith("@home.example")


def test_form_seed_has_no_password():
    """source: spec proposals/house-team.md (the house JID mint: the rider creates addresses)"""
    from xlii.jid_form import render_form_html

    html = render_form_html({
        "title": "XMPP addresses",
        "lead": "mint",
        "domain": "home.example",
        "admin_remote": "",
        "remotes": ["cloudbox"],
        "roles": ["me", "node", "face"],
        "accounts": [],
    })
    assert "xlii jid house" in html
    assert "xlii jid add" in html
    assert "password" not in html.lower() or "Passwords are never" in html or "never" in html
    assert "--password" not in html


def test_install_form_seeds_both_mouths():
    """source: shape"""
    from xlii.install_form import render_form_html

    html = render_form_html({
        "title": "Install node",
        "lead": "stamp",
        "domain": "home.example",
        "jids": [],
        "remotes": ["laptop"],
        "nodes": [],
    })
    assert "xlii jid add" in html
    assert "--role face" not in html
    assert "xlii node setup" in html
    assert "--journal" in html
    assert "--password" not in html


def test_face_jid_is_not_node_daemon():
    """source: spec proposals/house-team.md (the house JID mint: the rider creates addresses)"""
    from xlii.face_remote import is_node_daemon_jid

    assert is_node_daemon_jid("daemon@home.example")
    assert not is_node_daemon_jid("node1@home.example")
    assert not is_node_daemon_jid("laptop@home.example")
    assert not is_node_daemon_jid("throne@home.example")


def test_add_needs_domain():
    """source: spec proposals/house-team.md (the house JID mint: the rider creates addresses)"""
    with pytest.raises(JidError, match="domain"):
        add_account(_cfg(), "me", role="me", register=False)
