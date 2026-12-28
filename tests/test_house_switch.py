"""The house switch reaches the nodes, and the cut (proposals/mojo-everywhere.md H0b, H1)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole
from xlii import house_door, house_switch as hs
from xlii.daemon_gate import DaemonConfig, classify_dispatch, house_lane, throne_lane
from xlii.power import HouseDark, house_meter, set_meter

THRONE = "throne@home.example"
AWS = "aws@home.example"
OWNER = "me@home.example"


@pytest.fixture
def meter(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    hs.forget_addresses()
    return tmp_path


def _house(**over) -> SimpleNamespace:
    """A throne's config: three roster nodes — one with a daemon address on
    its roster entry, one named on the ledger, one with no address."""
    cfg = SimpleNamespace(
        fabric_nodes={
            "aws": {"remote": "aws", "daemon": AWS, "aliases": ["app-box"]},
            "node2": {"remote": "n2"},
            "shed": {"remote": "shed"},
        },
        xmpp={"domain": "home.example", "admin_remote": "aws", "accounts": {
            "me": {"jid": OWNER, "role": "me"},
            "throne": {"jid": THRONE, "role": "throne"},
            "node2": {"jid": "node2@home.example", "role": "node", "node": "node2"},
            "node2desk": {"jid": "node2desk@home.example", "role": "face", "node": "node2"},
            "awsface": {"jid": "awsface@home.example", "role": "face", "node": "aws"},
        }},
        node_children={"aws": {"name": "xlii-node-aws", "api_key_id": "kid-aws",
                               "previous": {"api_key_id": "kid-aws-old"}}},
        node_key_ids={"aws": {"anthropic": "apikey_01AwsBoxKey"}},
        saves=0,
    )
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


class _Host:
    """The daemon, as run_meter sees it."""

    def __init__(self, cfg, *, node_name="throne", answers=None, elevated=True, armed=True):
        self.cfg = SimpleNamespace(node_name=node_name)
        self.gcfg = cfg
        self.answers = dict(answers or {})      # address -> what that node's daemon says
        self.elevated, self.armed = elevated, armed
        self.sent: list[tuple[str, str]] = []
        self.audit: list[tuple[str, str, str]] = []
        self.pending: dict = {}
        self.spent: list[str] = []

    def _house_config(self):
        return self.gcfg

    def _audit(self, sender, body, status):
        self.audit.append((sender, body or "", status))

    def _elevated_or_refuse(self, sender, verb):
        if not self.armed:
            return f"[daemon] /{verb} needs TOTP elevation and it is not armed"
        if not self.elevated:
            return "[daemon] elevation required"
        self.spent.append(verb)
        return None

    async def _send(self, address, body):
        self.sent.append((address, body))
        if address in self.answers:
            asyncio.get_running_loop().call_soon(hs.node_answered, self.pending, address, self.answers[address])

    async def _order_nodes(self, orders):
        return await hs.order_nodes(orders, send=self._send, pending=self.pending, audit=self._audit, wait_s=0.05)


def _decide(body: str, admin: bool = True):
    return classify_dispatch(body, verbs_dir=Path("/nonexistent"), fallback_enabled=True, grammar="slash",
                             is_admin=admin)


def _run(host: _Host, body: str, sender: str = OWNER) -> str:
    return asyncio.run(hs.run_meter(host, sender, _decide(body)))


_DARK = "[daemon] [aws] house meter → DARK (was live): no model calls, no turns."


# ---------------------------------------------------------------- H0b: the order

def test_a_nodes_address_is_its_roster_entry_then_the_ledger():
    """source: spec proposals/mojo-everywhere.md H0 (the throne orders every rostered node: cfg.fabric_nodes → each node's daemon address)
    """
    cfg = _house()
    assert hs.node_addresses(cfg) == {"aws": AWS, "node2": "node2@home.example", "shed": ""}
    assert hs.known_addresses(cfg) == frozenset({AWS, "node2@home.example"})
    assert hs.resolve_node(cfg, "APP-BOX") == "aws" and hs.resolve_node(cfg, "nowhere") == ""


def test_the_throne_setting_is_read_from_the_nodes_daemon_config(tmp_path):
    """source: spec proposals/mojo-everywhere.md H0a (H0b needs the throne's address listed on each node's daemon)
    """
    path = tmp_path / "daemon.toml"
    path.write_text('[daemon]\njid = "aws@home.example"\n[whitelist]\nallowed_jids = ["me@home.example"]\n')
    assert DaemonConfig.load(path).throne_jid == ""
    path.write_text(path.read_text() + '[house]\nthrone = " Throne@Home.Example "\n')
    assert DaemonConfig.load(path).throne_jid == THRONE


def test_the_thrones_address_may_send_dark_and_nothing_else():
    """source: invariant a stolen throne account can stop a node and do nothing more: the throne's lane takes /dark alone
    """
    assert throne_lane("/dark") and throne_lane("  /DARK ")
    for body in ("/live", "/dark aws", "/dark --cut", "dark", "/webcode", "/kill", "hey", ""):
        assert not throne_lane(body)


def test_who_is_on_a_house_lane():
    """source: invariant two daemons never answer each other's refusals: a node's address on a throne and the throne's address on a node are read on their own lanes, never dispatched
    """
    node_cfg = SimpleNamespace(allowed_jids=[OWNER], throne_jid=THRONE)
    assert house_lane(node_cfg, THRONE + "/daemon") == "throne"
    assert house_lane(node_cfg, OWNER) == "" and house_lane(node_cfg, "stranger@x.example") == ""
    listed = SimpleNamespace(allowed_jids=[OWNER, THRONE], throne_jid=THRONE)
    assert house_lane(listed, THRONE) == ""            # the whitelist's own rule
    throne_cfg = SimpleNamespace(allowed_jids=[OWNER, AWS], throne_jid="")
    assert house_lane(throne_cfg, AWS, {AWS}) == "node"   # even when it is also whitelisted
    assert house_lane(throne_cfg, AWS, ()) == ""


def test_dark_takes_a_node_and_cut_and_nothing_else():
    """source: spec proposals/mojo-everywhere.md H0/H1 (/dark · /dark <node> · /dark <node> --cut)
    """
    d = _decide("/dark aws --cut")
    assert (d.kind, d.meter_state, d.meter_target, d.meter_cut) == ("meter", "dark", "aws", True)
    d = _decide("/dark aws")
    assert (d.kind, d.meter_target, d.meter_cut) == ("meter", "aws", False)
    for body in ("/dark --cut", "/dark a b", "/dark aws --now", "/live aws --cut"):
        bad = _decide(body)
        assert bad.kind == "unknown" and "usage: /dark" in bad.reply
    guest = _decide("/dark aws --cut", admin=False)
    assert guest.kind == "unknown" and "not permitted" in guest.reply


def test_the_thrones_dark_darkens_itself_and_lists_each_node_confirmed_or_silent(meter):
    """source: spec proposals/mojo-everywhere.md H0 gate (the throne's /dark lists each node confirmed or silent)
    """
    host = _Host(_house(), answers={AWS: _DARK})
    reply = _run(host, "/dark")

    assert house_meter() == "dark"
    assert host.sent == [(AWS, "/dark"), ("node2@home.example", "/dark")]
    first, nodes = reply.split("\n")
    assert first.startswith("[daemon] [throne] house meter → DARK (was live)")
    assert nodes == ("[daemon] nodes: aws confirmed dark · node2 did not answer · shed has no daemon address "
                     "(xlii fabric add-node shed --remote <remote> --daemon <jid>)")
    assert host.pending == {}
    assert (AWS, "/dark", "house order sent to aws") in host.audit


def test_a_node_that_answers_something_else_is_not_reported_dark(meter):
    """source: invariant a node is reported dark only on its own meter's line; any other answer is shown as it was said
    """
    host = _Host(_house(), answers={AWS: "[daemon] not permitted."})
    assert "aws answered, not dark: [daemon] not permitted." in _run(host, "/dark")


def test_dark_on_a_machine_with_no_roster_is_the_one_line_it_was(meter):
    """source: invariant a node's own /dark answer is unchanged: the throne reads that line as the confirmation
    """
    host = _Host(SimpleNamespace(fabric_nodes={}, xmpp={}), node_name="aws")
    reply = _run(host, "/dark", sender=THRONE)
    assert reply == _DARK + " Waking it needs /admin <code>, then /live."
    assert hs.read_answer(reply)[0] == hs.CONFIRMED and host.sent == []


def test_dark_one_node_leaves_this_machine_as_it_is(meter):
    """source: spec proposals/mojo-everywhere.md H0 (/dark <node> does one)
    """
    host = _Host(_house(), answers={AWS: _DARK})
    reply = _run(host, "/dark app-box")
    assert house_meter() == "live"
    assert host.sent == [(AWS, "/dark")] and reply == "[daemon] nodes: aws confirmed dark"
    refused = _run(host, "/dark garage")
    assert "no roster node is called 'garage'" in refused and "aws, node2, shed" in refused
    assert host.sent == [(AWS, "/dark")]


def test_live_is_never_passed_on_to_a_node(meter):
    """source: spec proposals/mojo-everywhere.md H0 gate (nothing on a node can relight it from its own chat; /live needs the node's own elevation)
    """
    set_meter("dark", actor="test")
    host = _Host(_house(), answers={AWS: _DARK})
    reply = _run(host, "/live aws")
    assert host.sent == [] and house_meter() == "dark" and host.spent == []
    assert f"Wake aws at {AWS}: /admin <code> there, then /live." in reply


def test_live_without_an_elevation_leaves_the_throne_dark(meter):
    """source: spec proposals/mojo-everywhere.md H0 gate (/live without elevation is refused and the meter stays dark)
    """
    set_meter("dark", actor="test")
    assert "stays DARK" in _run(_Host(_house(), elevated=False), "/live") and house_meter() == "dark"
    assert _run(_Host(_house()), "/live").endswith("→ LIVE (was dark).") and house_meter() == "live"


def test_a_node_message_with_no_order_open_is_not_an_answer():
    """source: invariant a node's message is read only as the answer to an order the throne has out
    """
    async def body():
        pending: dict = {}
        assert hs.node_answered(pending, AWS, _DARK) is False
        fut = asyncio.get_running_loop().create_future()
        pending[AWS] = fut
        assert hs.node_answered(pending, AWS, _DARK) is True and fut.result() == _DARK
        assert hs.node_answered(pending, AWS, "again") is False

    asyncio.run(body())


def test_one_nodes_failed_send_does_not_stop_the_others_orders():
    """source: invariant every roster node is ordered; one node's wire never stops another's order
    """
    async def body():
        pending: dict = {}

        async def send(address, text):
            if address == AWS:
                raise OSError("no route")
            asyncio.get_running_loop().call_soon(hs.node_answered, pending, address, _DARK)

        orders = await hs.order_nodes(hs.plan(_house()), send=send, pending=pending, wait_s=0.05)
        return {o.node: o.outcome for o in orders}, pending

    outcomes, pending = asyncio.run(body())
    assert outcomes == {"aws": hs.NOT_SENT, "node2": hs.CONFIRMED, "shed": hs.NO_ADDRESS} and pending == {}


# ------------------------------------------------------------------- H1: the cut

def _fake_xai(monkeypatch, *, fail: bool = False) -> list:
    """The xAI management API's delete, recorded: (key id, ran under dark_ok)."""
    from xlii import node_keys

    deleted: list = []

    def delete(mgmt, team, kid, **kw):
        if fail:
            from xlii.bootstrap import BootstrapError

            raise BootstrapError("DELETE … → 401\ninvalid bearer")
        deleted.append((kid, bool(kw.get("dark_ok"))))

    monkeypatch.setattr(node_keys, "check_management_key", lambda cfg: "mgmt")
    monkeypatch.setattr(node_keys, "discover_team_id", lambda cfg: "team")
    monkeypatch.setattr(node_keys, "delete_api_key", delete)
    return deleted


def _fake_anthropic(seen: list, *, status: int = 200):
    """A fake Anthropic Admin API behind the SDK's own transport."""
    import httpx2

    def handler(request):
        seen.append((request.method, request.url.path, json.loads(request.content or b"{}"),
                     request.headers.get("x-api-key") or request.headers.get("authorization")))
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "no"}})
        return httpx2.Response(200, json={
            "id": request.url.path.rsplit("/", 1)[-1], "type": "api_key", "name": "aws box",
            "status": "inactive", "created_at": "2026-11-16T05:02:32Z", "partial_key_hint": "sk-ant-…abcd",
            "created_by": {"id": "user_1", "type": "user"}, "workspace_id": None,
            "scope": {"type": "organization"},
        })

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return lambda admin, kid: hs.deactivate_anthropic_key(admin, kid, http_client=client)


def _drop(run_log: list):
    from xlii.jid_house import remove_account

    return lambda cfg, local: remove_account(cfg, local, exec_fn=lambda cmd: run_log.append(cmd) or b"")


def test_the_cut_revokes_exactly_the_recorded_ids_and_drops_the_accounts(meter, monkeypatch):
    """source: spec proposals/mojo-everywhere.md H1 gate (--cut revokes exactly the recorded ids, against fake vendor servers, and drops the account)
    """
    cfg = _house()
    deleted, seen, ran = _fake_xai(monkeypatch), [], []
    result = hs.cut_node(cfg, "app-box", actor="daemon:me@home.example", admin_key=lambda: "sk-ant-admin-x",
                         deactivate=_fake_anthropic(seen), drop_account=_drop(ran))

    assert result.ok and result.node == "aws"
    assert deleted == [("kid-aws", True), ("kid-aws-old", True)]
    assert [(m, p, b) for m, p, b, _k in seen] == [
        ("POST", "/v1/organizations/api_keys/apikey_01AwsBoxKey", {"status": "inactive"})]
    assert "sk-ant-admin-x" in str(seen[0][3])
    assert ran == ["sudo -n prosodyctl deluser aws@home.example", "sudo -n prosodyctl deluser awsface@home.example"]
    # forgotten on the throne; the other nodes untouched
    assert cfg.node_children == {} and cfg.node_key_ids == {}
    assert sorted(cfg.xmpp["accounts"]) == ["me", "node2", "node2desk", "throne"]
    # the machine is still on the roster with its remote; the dropped address is gone
    assert cfg.fabric_nodes["aws"] == {"remote": "aws", "aliases": ["app-box"]}
    assert result.lines()[0] == "cut aws: done" and len(result.lines()) == 5
    audit = [json.loads(line) for line in (meter / ".xlii" / "house-audit.jsonl").read_text().splitlines()]
    assert audit[-1]["actor"] == "daemon:me@home.example"
    assert audit[-1]["decision"] == "cut aws: xai ok, anthropic ok, xmpp ok, xmpp ok"


def test_the_cut_runs_whether_or_not_the_node_answers(meter, monkeypatch):
    """source: spec proposals/mojo-everywhere.md H1 gate (works whether or not the node answers)
    """
    cut: list = []
    monkeypatch.setattr(hs, "cut_node", lambda cfg, node, *, actor: cut.append((node, actor)) or hs.CutResult(
        node, [hs.CutStep("xai", True, "xAI: xlii-node-aws deleted (id kid-aws)")]))
    host = _Host(_house())                      # no node answers
    reply = _run(host, "/dark aws --cut")

    assert house_meter() == "live" and host.sent == [(AWS, "/dark")]
    assert "nodes: aws did not answer" in reply and "cut aws: done" in reply
    assert cut == [("aws", "daemon:me@home.example")] and host.spent == ["dark --cut"]


def test_the_cut_from_the_phone_needs_an_elevation_and_the_order_still_goes(meter, monkeypatch):
    """source: invariant stopping is free and destroying is not: the dark order needs no code, revoking a node's keys needs /admin
    """
    cut: list = []
    monkeypatch.setattr(hs, "cut_node", lambda *a, **k: cut.append(a))
    host = _Host(_house(), answers={AWS: _DARK}, elevated=False)
    reply = _run(host, "/dark aws --cut")
    assert "aws confirmed dark" in reply and cut == []
    assert "aws is NOT cut: elevation required — /admin <code>, then /dark aws --cut again" in reply
    unarmed = _run(_Host(_house(), armed=False), "/dark aws --cut")
    assert "aws is NOT cut: /dark --cut needs TOTP elevation and it is not armed" in unarmed and cut == []


def test_a_vendor_that_refuses_does_not_stop_the_other_cuts(meter, monkeypatch):
    """source: invariant each vendor is cut on its own; a step that could not run says why and what to do by hand
    """
    cfg = _house()
    _fake_xai(monkeypatch, fail=True)
    seen, ran = [], []
    result = hs.cut_node(cfg, "aws", actor="cli", admin_key=lambda: "sk-ant-admin-x",
                         deactivate=_fake_anthropic(seen, status=404), drop_account=_drop(ran))
    text = "\n".join(result.lines())
    assert not result.ok and text.startswith("cut aws: NOT complete")
    assert "xAI: xlii-node-aws NOT deleted" in text and "Delete id kid-aws on console.x.ai" in text
    assert "Anthropic: apikey_01AwsBoxKey NOT set inactive — Anthropic has no key apikey_01AwsBoxKey" in text
    assert len(ran) == 2 and "XMPP: aws@home.example dropped on the house server" in text
    # what was not revoked stays on record, to be cut again
    assert cfg.node_children["aws"]["api_key_id"] == "kid-aws"
    assert cfg.node_key_ids == {"aws": {"anthropic": "apikey_01AwsBoxKey"}}


def test_with_no_admin_key_or_no_admin_remote_the_cut_says_what_to_run(meter, monkeypatch):
    """source: invariant a step the throne cannot run names the command or the place that does it
    """
    from xlii.jid_house import remove_account

    cfg = _house(node_children={})
    cfg.xmpp["admin_remote"] = ""
    monkeypatch.setattr(hs, "anthropic_admin_key", lambda: "")
    result = hs.cut_node(cfg, "aws", actor="cli", drop_account=lambda c, local: remove_account(c, local))
    text = "\n".join(result.lines())
    assert not result.ok
    assert f"no admin key ({hs.ANTHROPIC_ADMIN_STORE_CMD})" in text
    assert "NOT dropped — no admin remote. Run on the XMPP host: sudo -n prosodyctl deluser aws@home.example" in text


def test_a_node_with_nothing_on_record_is_not_called_cut(meter):
    """source: invariant the cut never says done for a node it revoked nothing on
    """
    result = hs.cut_node(_house(), "shed", actor="cli")
    assert result.steps == [] and "nothing was revoked" in result.lines()[0]
    assert hs.cut_plan(_house(), "shed") == []
    assert hs.cut_plan(_house(), "aws") == [
        "xAI: delete xlii-node-aws (id kid-aws)", "xAI: delete the key a swap left behind (id kid-aws-old)",
        "Anthropic: set apikey_01AwsBoxKey inactive", "XMPP: drop the account aws@home.example",
        "XMPP: drop the account awsface@home.example"]


def test_a_key_delete_for_the_cut_runs_under_a_dark_meter(meter, monkeypatch):
    """source: invariant stopping is never held up by the switch: the throne can be DARK and still take a node's key away
    """
    from xlii import bootstrap

    calls: list = []
    monkeypatch.setattr(bootstrap.httpx, "request", lambda method, url, **kw: calls.append((method, url))
                        or SimpleNamespace(status_code=200, content=b"", text=""))
    set_meter("dark", actor="test")
    with pytest.raises(HouseDark):
        bootstrap.delete_api_key("mgmt", "team", "kid-1")
    assert calls == []
    bootstrap.delete_api_key("mgmt", "team", "kid-1", dark_ok=True)
    assert calls == [("DELETE", f"{bootstrap.MANAGEMENT_HOST}/auth/api-keys/kid-1")]


def test_only_a_key_id_is_recorded_never_a_key():
    """source: spec proposals/mojo-everywhere.md H1 (the throne records each node's key ids; Anthropic keys are made in the Console, never by API)
    """
    cfg = _house(node_key_ids={})
    with pytest.raises(hs.HouseSwitchError, match="the key itself"):
        hs.record_anthropic_key(cfg, "aws", "sk-ant-api03-secret")
    with pytest.raises(hs.HouseSwitchError, match="not an Anthropic key id"):
        hs.record_anthropic_key(cfg, "aws", "kid-123")
    assert cfg.node_key_ids == {} and cfg.saves == 0
    assert hs.record_anthropic_key(cfg, "aws", "apikey_01AwsBoxKey") == "apikey_01AwsBoxKey"
    assert hs.anthropic_key_ids(cfg) == {"aws": "apikey_01AwsBoxKey"}
    assert hs.record_anthropic_key(cfg, "aws", "") == "" and cfg.node_key_ids == {}


def test_the_admin_key_is_read_from_its_own_vault_slot_then_the_environment(tmp_path, monkeypatch):
    """source: invariant the Anthropic admin key lives in a reserved vault slot no card can read; an exported one is read when the vault has none
    """
    pytest.importorskip("cryptography")
    import threading

    import xlii.vault as vault

    monkeypatch.setattr(vault, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.delenv(vault.ENV_VAR, raising=False)
    monkeypatch.delenv(vault.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setattr(vault, "_KEYRING_DEAD", threading.Event())
    monkeypatch.setattr(vault, "_read_keyring_key", lambda: None)

    assert hs.anthropic_admin_key({}) == ""
    assert hs.anthropic_admin_key({hs.ANTHROPIC_ADMIN_ENV: " sk-ant-admin-env "}) == "sk-ant-admin-env"
    vault.Vault.unlock(create_if_missing=True).set(hs.ANTHROPIC_VAULT_NS, hs.ANTHROPIC_ADMIN_ENV, "sk-ant-admin-vault")
    assert vault._is_reserved_ns(hs.ANTHROPIC_VAULT_NS)
    assert hs.anthropic_admin_key({hs.ANTHROPIC_ADMIN_ENV: "sk-ant-admin-env"}) == "sk-ant-admin-vault"
    assert hs.ANTHROPIC_ADMIN_STORE_CMD == "xlii auth set xlii:anthropic ANTHROPIC_ADMIN_API_KEY"


def test_xlii_dark_still_darkens_here_when_the_nodes_half_breaks(meter, monkeypatch):
    """source: invariant the handbrake on this machine never waits on, or fails with, the nodes' half
    """
    cmd, console, _asked = _cli(monkeypatch, _house())
    monkeypatch.setattr(hs, "order_from_desk", lambda c, target="": 1 / 0)
    assert cmd.cmd_dark(argparse.Namespace(node="", cut=False)) == 1
    assert house_meter() == "dark" and "nodes NOT ordered: ZeroDivisionError" in console.text


# --------------------------------------------------------------------- the desk

class _DoorDaemon:
    def __init__(self, cfg, answers):
        self.host = _Host(cfg, answers=answers)
        self.host.pending = self.pending = {}
        self._audit, self._house_config, self._order_nodes = (
            self.host._audit, self.host._house_config, self.host._order_nodes)


def test_the_desks_dark_reaches_the_nodes_through_the_daemons_door(tmp_path):
    """source: owner 2026-11-08 "so the live/dark can get turned on/off via the daemon"
    """
    sock = tmp_path / "house.sock"
    daemon = _DoorDaemon(_house(), {AWS: _DARK})
    out: dict = {}

    async def body():
        server = await house_door.serve_door(daemon, path=sock)
        out["mode"] = sock.stat().st_mode & 0o777
        try:
            out["all"] = await asyncio.to_thread(house_door.order_dark, "", path=sock, timeout=5)
            out["one"] = await asyncio.to_thread(house_door.order_dark, "aws", path=sock, timeout=5)
            out["bad"] = await asyncio.to_thread(house_door.order_dark, "garage", path=sock, timeout=5)
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(body())
    assert out["mode"] == 0o600
    assert out["all"]["line"].startswith("nodes: aws confirmed dark · node2 did not answer · shed has no")
    assert [o["outcome"] for o in out["all"]["orders"]] == [hs.CONFIRMED, hs.SILENT, hs.NO_ADDRESS]
    assert out["one"]["line"] == "nodes: aws confirmed dark"
    assert "no roster node is called 'garage'" in out["bad"]["error"]
    assert any(a[0] == house_door.DESK_SENDER for a in daemon.host.audit)


def test_with_the_daemon_not_running_the_desk_says_the_nodes_were_not_ordered(tmp_path):
    """source: invariant the desk never reports a node dark that was not ordered
    """
    assert house_door.order_dark("", path=tmp_path / "none.sock") == {"error": house_door.DOOR_CLOSED}
    line = hs.order_from_desk(_house(), ask=lambda target: {"error": house_door.DOOR_CLOSED})
    assert line.startswith("nodes NOT ordered (aws, node2, shed): the daemon is not running")
    # no roster: nothing to say; no node with an address: said without asking the daemon
    assert hs.order_from_desk(SimpleNamespace(fabric_nodes={}, xmpp={}), ask=lambda t: 1 / 0) == ""
    bare = SimpleNamespace(fabric_nodes={"shed": {"remote": "shed"}}, xmpp={})
    assert "shed has no daemon address" in hs.order_from_desk(bare, ask=lambda t: 1 / 0)
    with pytest.raises(hs.HouseSwitchError):
        hs.order_from_desk(_house(), "garage", ask=lambda t: 1 / 0)


def _cli(monkeypatch, cfg, *, line="nodes: aws confirmed dark"):
    from xlii.cmds import power as cmd
    from xlii.config import GlobalConfig

    console = FakeConsole()
    asked: list = []
    monkeypatch.setattr(cmd, "console", console)
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr(hs, "order_from_desk", lambda c, target="": asked.append(target) or line)
    return cmd, console, asked


def test_xlii_dark_darkens_here_and_reports_the_nodes(meter, monkeypatch):
    """source: spec proposals/mojo-everywhere.md H0 (the throne's /dark darkens the throne and orders every rostered node dark)
    """
    cmd, console, asked = _cli(monkeypatch, _house())
    assert cmd.cmd_dark(argparse.Namespace(node="", cut=False)) == 0
    assert house_meter() == "dark" and asked == [""]
    assert console.lines == ["dark", "nodes: aws confirmed dark"]

    set_meter("live", actor="test")
    assert cmd.cmd_dark(argparse.Namespace(node="aws", cut=False)) == 0
    assert house_meter() == "live" and asked == ["", "aws"]


def test_a_cut_at_the_desk_is_the_owners_yes_at_a_terminal(meter, monkeypatch):
    """source: invariant the owner's yes is the owner's: a node is cut by a person at the desk, never by a seat, a job or a flag
    """
    from xlii import node_install

    cmd, console, _asked = _cli(monkeypatch, _house())
    cut: list = []
    monkeypatch.setattr(hs, "cut_node", lambda cfg, node, *, actor: cut.append(node) or hs.CutResult(
        node, [hs.CutStep("xai", True, "xAI: deleted")]))

    assert cmd.cmd_dark(argparse.Namespace(node="", cut=True)) == 1                 # which node?
    assert cmd.cmd_dark(argparse.Namespace(node="aws", cut=True)) == 1 and cut == []   # not a terminal
    assert "at the desk (a terminal)" in console.text

    monkeypatch.setattr(node_install, "owner_present", lambda c: True)
    monkeypatch.setattr("xlii.ui.confirm", lambda prompt: False)
    assert cmd.cmd_dark(argparse.Namespace(node="aws", cut=True)) == 0 and cut == []
    assert "Anthropic: set apikey_01AwsBoxKey inactive" in console.text and "cancelled" in console.text

    monkeypatch.setattr("xlii.ui.confirm", lambda prompt: True)
    assert cmd.cmd_dark(argparse.Namespace(node="app-box", cut=True)) == 0 and cut == ["aws"]
    assert "cut aws: done" in console.text


def test_dark_in_a_session_orders_the_nodes_and_points_the_cut_at_a_terminal(meter, monkeypatch):
    """source: spec proposals/mojo-everywhere.md H0 (the house means the throne plus its nodes)
    """
    from xlii.config import GlobalConfig
    from xlii.repl_cmds.dark import h_dark

    asked: list = []
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls, *a, **k: _house()))
    monkeypatch.setattr(hs, "order_from_desk", lambda c, target="": asked.append(target) or "nodes: aws confirmed dark")
    console = FakeConsole()

    assert h_dark("/dark aws", {"console": console}) is True
    assert house_meter() == "live" and asked == ["aws"]
    assert h_dark("/dark aws --cut", {"console": console}) is True
    assert asked == ["aws"] and "xlii dark aws --cut" in console.text
    assert h_dark("/dark", {"console": console}) is True
    assert house_meter() == "dark" and asked == ["aws", ""]


def test_the_faces_dark_switch_orders_the_nodes_and_its_live_does_not(meter, monkeypatch):
    """source: spec proposals/mojo-everywhere.md H0b (the desk's /dark, the face's and the TUI's Dark among them, orders the nodes too) — review 2026-12-15 (speak-easy #32): the brain pill's handler was written into the middle of the face's switch and took the order to the nodes with it
    """
    import threading

    from xlii.config import GlobalConfig
    from xlii.serve_face.input_mixin import FaceInputMixin

    asked: list = []
    told = threading.Event()
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls, *a, **k: _house()))
    monkeypatch.setattr(hs, "order_from_desk", lambda c, target="": asked.append(target) or "nodes: aws confirmed dark")

    class Face(FaceInputMixin):
        state = None                                    # the session's state, as the pill's handler reads it

        def __init__(self) -> None:
            self.said: list = []

        def send(self, msg) -> None:
            if msg.get("type") == "meta_message":
                self.said.append(msg["text"])
                if msg["text"].startswith("nodes:"):
                    told.set()

        def chrome_state(self) -> dict:
            return {"type": "chrome_state"}

    face = Face()
    face.dark()
    assert house_meter() == "dark" and face.said[0] == "house dark"
    assert told.wait(10), "the face went dark and the roster's nodes were never ordered"   # off the socket's thread
    assert asked == [""] and face.said[-1] == "nodes: aws confirmed dark"

    face.live()
    assert house_meter() == "live" and asked == [""]    # /live is never passed on


def test_the_roster_and_the_key_id_are_recorded_from_the_command_line(meter, monkeypatch, capsys):
    """source: spec proposals/mojo-everywhere.md H1 (the throne records each node's key ids at node install)
    """
    from xlii.cmds import fabric, nodes
    from xlii.config import GlobalConfig

    cfg = _house(node_key_ids={})
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls, *a, **k: cfg))
    monkeypatch.setattr(fabric, "_require_sftp_remote", lambda name: None)
    console = FakeConsole()
    monkeypatch.setattr(nodes, "console", console)

    add = dict(name="shed", remote="shed", chat_state="", persona="", alias=[], what=None)
    assert fabric.cmd_fabric_add_node(argparse.Namespace(**add, daemon_jid="not an address")) == 1
    assert fabric.cmd_fabric_add_node(argparse.Namespace(**add, daemon_jid="Shed@home.example")) == 0
    assert hs.node_address(cfg, "shed") == "shed@home.example"
    assert fabric.cmd_fabric_add_node(argparse.Namespace(**add, daemon_jid=None)) == 0     # a re-add keeps it
    assert cfg.fabric_nodes["shed"]["daemon"] == "shed@home.example"

    setup = dict(name="app-box", forget_anthropic_key=False)
    assert nodes.cmd_node_setup(argparse.Namespace(**setup, anthropic_key_id="sk-ant-api03-x")) == 1
    assert cfg.node_key_ids == {}
    assert nodes.cmd_node_setup(argparse.Namespace(**setup, anthropic_key_id="apikey_01AwsBoxKey")) == 0
    assert cfg.node_key_ids == {"aws": {"anthropic": "apikey_01AwsBoxKey"}}
    assert nodes.cmd_node_setup(argparse.Namespace(name="garage", anthropic_key_id="apikey_01AwsBoxKey",
                                                   forget_anthropic_key=False)) == 1
    assert nodes.cmd_node_setup(argparse.Namespace(name="aws", anthropic_key_id=None,
                                                   forget_anthropic_key=True)) == 0
    assert cfg.node_key_ids == {}
