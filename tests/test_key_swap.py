"""Doctor's key lane (proposals/mojo-knows-its-house.md K8): a node's key is
swapped with the owner's yes and the secret is shown to no one."""

from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import pytest

from tests.helpers import make_tool_ctx
from xlii import brain_test as B
from xlii import node_keys as NK

CANARY = "xai-CANARY0SECRET0f9e8d7c6b5a4"        # a fake key shape (allowlisted pattern: SYNTHETIC-style test value)
OLD = {"name": "xlii-node-cloudbox", "api_key_id": "old-id", "expire_time": "2027-02-14T00:00:00Z",
       "minted": "2026-11-16T05:02:32+00:00"}


class Cfg(SimpleNamespace):
    def save(self):
        self.saved = json.dumps(self.node_children, sort_keys=True)


class Node:
    """The node's SSH exec: records every command and every stdin, answers the key hand-over and its own test."""

    def __init__(self, *, takes_key=True, node_class="ok"):
        self.calls: list = []
        self.takes_key, self.node_class = takes_key, node_class

    def run(self, command, stdin=b"", timeout=None):
        self.calls.append((command, stdin))
        if " keys add " in command:
            return (NK.ADDED if self.takes_key else NK.NOT_ADDED).encode()
        if " keys test " in command:
            return json.dumps({"class": self.node_class, "provider": "xai", "model": "grok", "at": B._now_iso()}).encode()
        return b""


@pytest.fixture
def xai(monkeypatch):
    """xAI's management plane: what was created and what was deleted."""
    log = SimpleNamespace(created=[], deleted=[])
    monkeypatch.setattr(NK, "check_management_key", lambda cfg: "mgmt-key")
    monkeypatch.setattr(NK, "discover_team_id", lambda cfg: "team-1")

    def create(mgmt, team, name, **kw):
        log.created.append(name)
        return {"apiKey": CANARY, "apiKeyId": "new-id", "name": name}

    monkeypatch.setattr(NK, "create_api_key", create)
    monkeypatch.setattr(NK, "parse_create_response",
                        lambda resp, label: {"api_key": resp["apiKey"], "api_key_id": resp["apiKeyId"],
                                             "expire_time": "2027-03-01T00:00:00Z"})
    monkeypatch.setattr(NK, "extract_api_key_id", lambda resp: resp["apiKeyId"])
    monkeypatch.setattr(NK, "delete_api_key", lambda mgmt, team, kid: log.deleted.append(kid))
    return log


def _cfg(old=OLD):
    return Cfg(node_children={"cloudbox": dict(old)} if old else {}, fabric_nodes={"cloudbox": {"remote": "cloudbox"}})


def _ok(secret):
    return B.BrainResult(B.OK, "xai", "grok", B._now_iso())


def test_the_node_answers_on_the_new_key_before_the_old_one_is_revoked(xai):
    """source: spec proposals/mojo-knows-its-house.md K8 gate (the node answers ok on the new key before the old one is revoked)"""
    cfg, node = _cfg(), Node()
    order: list = []
    real_run = node.run

    def run(command, stdin=b"", timeout=None):
        order.append("add" if " keys add " in command else "test")
        return real_run(command, stdin=stdin, timeout=timeout)

    import xlii.node_keys as mod

    deleted_before = mod.delete_api_key
    mod.delete_api_key = lambda mgmt, team, kid: (order.append(f"delete {kid}"), deleted_before(mgmt, team, kid))
    try:
        done = NK.swap_child(cfg, "cloudbox", run=run, service_path="/home/user/xlii-venv/bin/xlii", test_new=_ok)
    finally:
        mod.delete_api_key = deleted_before
    assert order == ["add", "test", "delete old-id"]
    assert done.revoked_old and done.node_class == "ok" and done.last4 == CANARY[-4:]
    assert xai.deleted == ["old-id"] and xai.created == ["xlii-node-cloudbox"]
    add_cmd, add_stdin = node.calls[0]
    assert add_cmd.startswith("/home/user/xlii-venv/bin/xlii keys add node-cloudbox --replace-all --stdin")
    assert add_stdin == (CANARY + "\n").encode() and CANARY not in add_cmd      # on stdin, never an argument
    assert cfg.node_children["cloudbox"]["api_key_id"] == "new-id" and "previous" not in cfg.node_children["cloudbox"]


def test_the_secret_is_in_no_result_record_message_or_command(xai):
    """source: spec proposals/mojo-knows-its-house.md K8 gate (the secret is in no tape, ticket, log or prompt: a test greps a canary)"""
    cfg, node = _cfg(), Node()
    done = NK.swap_child(cfg, "cloudbox", run=node.run, test_new=_ok)
    everywhere = [repr(done), "\n".join(done.steps), cfg.saved, json.dumps(cfg.node_children),
                  *[cmd for cmd, _stdin in node.calls]]
    assert all(CANARY not in text for text in everywhere)
    assert sum(CANARY.encode() in stdin for _cmd, stdin in node.calls) == 1      # one place only: the hand-over's stdin
    assert CANARY not in repr(NK.ChildKey("n", "x", "id", None, 1, 1, secret=CANARY))
    # every way it can stop, the error is clean too
    for kwargs, node_ in (({"test_new": lambda s: B.BrainResult(B.OUT_OF_CREDIT)}, Node()),
                          ({"test_new": lambda s: (_ for _ in ()).throw(RuntimeError(f"boom {s}"))}, Node()),
                          ({"test_new": _ok}, Node(takes_key=False))):
        with pytest.raises(NK.ChildKeyError) as err:
            NK.swap_child(_cfg(), "cloudbox", run=node_.run, **kwargs)
        assert CANARY not in str(err.value)


def test_a_billing_refusal_stops_the_swap_and_says_a_new_key_will_not_help(xai):
    """source: live the owner's box 2026-11-29 — two days went on a new key while xAI was refusing the team on billing (402); a revoke and mint would have deleted a working key"""
    cfg, node = _cfg(), Node()
    with pytest.raises(NK.ChildKeyError, match="a new key will not help: xAI refuses this team on billing"):
        NK.swap_child(cfg, "cloudbox", run=node.run, test_new=lambda s: B.BrainResult(B.OUT_OF_CREDIT))
    assert node.calls == []                                     # the node was never touched
    assert xai.deleted == ["new-id"]                            # the new key is gone; the old one was not revoked
    assert cfg.node_children["cloudbox"] == OLD and not hasattr(cfg, "saved")


def test_a_node_that_will_not_take_the_key_keeps_the_one_it_had(xai):
    """source: invariant the node is never keyless: a step that fails before the key is sealed leaves the node as it was and deletes the new key"""
    cfg, node = _cfg(), Node(takes_key=False)
    with pytest.raises(NK.ChildKeyError, match="would not seal the key in its vault"):
        NK.swap_child(cfg, "cloudbox", run=node.run, test_new=_ok)
    assert xai.deleted == ["new-id"] and cfg.node_children["cloudbox"] == OLD
    assert len(node.calls) == 1                                 # no test was asked of a key it does not hold

    def dead(command, stdin=b"", timeout=None):
        raise OSError("connection reset")

    with pytest.raises(NK.ChildKeyError, match="did not answer the key hand-over"):
        NK.swap_child(_cfg(), "cloudbox", run=dead, test_new=_ok)


def test_when_the_nodes_own_test_fails_the_old_key_is_not_revoked(xai):
    """source: spec proposals/mojo-knows-its-house.md K8 (the old child is revoked only when the node answers ok)"""
    cfg, node = _cfg(), Node(node_class="unreachable")
    done = NK.swap_child(cfg, "cloudbox", run=node.run, test_new=_ok)
    assert not done.revoked_old and done.node_class == "unreachable" and xai.deleted == []
    rec = cfg.node_children["cloudbox"]
    assert rec["api_key_id"] == "new-id" and rec["previous"]["api_key_id"] == "old-id"
    assert "the old child was NOT revoked and is still live on xAI" in done.steps[-1]
    NK.revoke_child(cfg, "cloudbox")                              # the owner's revoke takes both back
    assert sorted(xai.deleted) == ["new-id", "old-id"] and "cloudbox" not in cfg.node_children


def test_a_first_key_is_delivered_the_same_way(xai):
    """source: shape"""
    cfg, node = _cfg(old=None), Node()
    done = NK.swap_child(cfg, "cloudbox", run=node.run, test_new=_ok)
    assert done.node_class == "ok" and not done.revoked_old and xai.deleted == []
    assert node.calls[0][0].startswith('PATH="$HOME/.local/bin:$PATH" xlii keys add node-cloudbox')   # no service: PATH
    assert NK._node_xlii("/tmp/x; rm -rf ~/xlii") == NK._XLII_ON_PATH                               # never an unchecked path


def _doctor(tmp_path, monkeypatch, *, answer="y", absent=""):
    from xlii.tool_handlers import nodes as N

    asked: list = []
    swapped: list = []
    cfg = _cfg()
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: cfg))
    monkeypatch.setattr("xlii.tools.owner_absent", lambda where=None: absent)
    monkeypatch.setattr("xlii.tools._confirm", lambda prompt: (asked.append(prompt), answer)[1])

    def swap(cfg_, name, **kw):
        swapped.append(name)
        return NK.SwapResult(node=name, name="xlii-node-cloudbox", last4=CANARY[-4:], node_class="ok",
                             revoked_old=True, steps=["minted a second child", "revoked the old child"])

    monkeypatch.setattr("xlii.cmds.nodes.swap_over_remote", swap)
    return N.t_node_key_swap, make_tool_ctx(tmp_path), asked, swapped


def test_doctor_swaps_a_key_only_on_the_owners_yes(tmp_path, monkeypatch):
    """source: owner 2026-11-30 "minting keys = doctor only" — and the owner's yes is still the owner's"""
    tool, ctx, asked, swapped = _doctor(tmp_path, monkeypatch)
    r = tool(ctx, {"name": "cloudbox"})
    assert not r.is_error and swapped == ["cloudbox"] and len(asked) == 1
    assert "doctor asks to swap cloudbox's xAI key" in asked[0] and "approve? [y/N]" in asked[0]
    assert r.content.splitlines()[0] == f"node_key_swap cloudbox: swapped — xlii-node-cloudbox (…{CANARY[-4:]})"
    assert r.content.endswith("the key itself was shown to no one") and CANARY not in r.content
    tool, ctx, asked, swapped = _doctor(tmp_path, monkeypatch, answer="n")
    r = tool(ctx, {"name": "cloudbox"})
    assert r.is_error and swapped == [] and "did not say yes — nothing was minted" in r.content
    assert tool(ctx, {"name": "app-box"}).is_error and len(asked) == 1          # an alias is not a roster name: not asked


def test_a_background_ticket_cannot_swap_a_key(tmp_path, monkeypatch):
    """source: invariant a key is minted only with the owner present: a turn with no owner is refused before anything is minted"""
    tool, ctx, asked, swapped = _doctor(tmp_path, monkeypatch, absent="a background seat ticket")
    r = tool(ctx, {"name": "cloudbox"})
    assert r.is_error and asked == [] and swapped == []
    assert "needs the owner's yes" in r.content and "xlii node setup cloudbox --swap-xai" in r.content


def test_the_node_side_doors_read_a_key_from_stdin_and_test_the_brain(tmp_path, monkeypatch, capsys):
    """source: spec proposals/mojo-knows-its-house.md K8 (the key goes straight into `xlii keys add --stdin` on the node, then the node tests it)"""
    import io

    from xlii.cmds.provision import keys as K

    sealed: list = []
    cfg = SimpleNamespace(keys=[{"label": "old"}], save=lambda: None)
    monkeypatch.setattr("xlii.bootstrap.seal_new_key_entry",
                        lambda entry: (sealed.append(entry["api_key"]), {"label": entry["label"], "vault_ref": "r"})[1])
    monkeypatch.setattr("xlii.bootstrap.append_keys_to_config", lambda entries: None)
    monkeypatch.setattr("sys.stdin", io.StringIO(CANARY + "\n"))
    monkeypatch.setattr(K, "_read_hidden", lambda *a, **k: pytest.fail("prompted with --stdin"))
    rc = K._keys_add(cfg, argparse.Namespace(label="node-cloudbox", replace_all=True, stdin=True))
    out = capsys.readouterr()
    assert rc == 0 and sealed == [CANARY] and cfg.keys == [] and CANARY not in out.out + out.err
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert K._keys_add(cfg, argparse.Namespace(label="node-x", replace_all=False, stdin=True)) == 1
    capsys.readouterr()
    monkeypatch.setattr(B, "run_test", lambda cfg: B.BrainResult(B.OUT_OF_CREDIT, "xai", "grok", "2027-01-15T08:00:00Z", "raw"))
    assert K._keys_test(cfg, argparse.Namespace(json=True)) == 1
    row = json.loads(capsys.readouterr().out)
    assert row == {"at": "2027-01-15T08:00:00Z", "class": "out of credit or at limit", "model": "grok", "provider": "xai"}
    assert B.parse_kept(row).cls == B.OUT_OF_CREDIT
    monkeypatch.setattr(B, "run_test", lambda cfg: B.BrainResult(B.OK, "xai", "grok", "2027-01-15T08:00:00Z"))
    assert K._keys_test(cfg, argparse.Namespace(json=False)) == 0


def test_the_key_lane_is_doctors_tool_and_never_mojos_command():
    """source: owner 2026-11-30 "minting keys = doctor only\""""
    from xlii import command_class as C
    from xlii.tool_schemas import DOCTOR_TOOLS, HOUSE_SEAT_DOORS, NODE_KEY_SWAP_DESCRIPTION, seat_doctor_tool_schemas

    assert "node_key_swap" in DOCTOR_TOOLS and "node_key_swap" not in HOUSE_SEAT_DOORS
    assert "node_key_swap" in {s["function"]["name"] for s in seat_doctor_tool_schemas()}
    assert "is not fixed by a new key" in NODE_KEY_SWAP_DESCRIPTION
    assert C.classify(["node", "setup", "cloudbox", "--swap-xai"]).cls == C.MINT
    assert C.classify(["keys", "add", "node-x", "--stdin"]).cls == C.MINT
    assert C.classify(["keys", "test"]).cls == C.SPEND_SMALL
