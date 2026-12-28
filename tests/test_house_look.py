"""Mojo's own look at the house (proposals/mojo-knows-its-house.md K3)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from tests.test_seat_run import _cfg, _roster
from xlii import house_look as L
from xlii import house_map as H
from xlii import xai_mgmt as mgmt
from xlii.farm import JobResult, Ticket
from xlii.job_board import JobBoard
from xlii.node_install import Probe

NODES = {"cloudbox": {"remote": "cloudbox", "aliases": ["xlii-node"], "what": "the always-on AWS box"},
         "node1": {"remote": "laptop"}, "bare": {}}

# representative xAI management API fields (prepaid credit reported as negative)
LIVE_PREPAID = -123.45
LIVE_LIMITS = {"hardSlAuto": {"val": "0"}, "effectiveHardSl": {"val": "0"}, "effectiveSl": {"val": "0"},
               "limitSource": "SPENDING_LIMIT_SOURCE_PREPAID_BALANCE"}
LIVE_PREVIEW = {"coreInvoice": {"prepaidCredits": {"val": "-12345"}, "prepaidCreditsUsed": {"val": "0"}},
                "effectiveSpendingLimit": "0"}


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setattr(H, "_hostname", lambda: "deskbox")
    monkeypatch.setattr(H, "_config", lambda: SimpleNamespace(
        management_api_key="mgmt", jobs={}, fabric_nodes=NODES,
        ftp_connections={"cloudbox": {"host": "app-box.tail0000.ts.net"}}))
    H._CACHE.clear()
    # the look tests this machine's brain when none was kept (K4): never a real provider here
    monkeypatch.setattr("xlii.brain_test._send_home", lambda cfg, model: None)
    monkeypatch.setattr("xlii.brain_test._home_names", lambda cfg: ("xai", "grok-test"))
    _roster({"doctor": {"cap": "worker", "hire": "read", "brain": "pool"}})
    yield tmp_path
    H._CACHE.clear()


def _patch_account(monkeypatch, *, prepaid=LIVE_PREPAID, limits=LIVE_LIMITS, preview=LIVE_PREVIEW, used=42.10):
    monkeypatch.setattr(mgmt, "resolve_active_team", lambda k, p=None: "team-1")
    monkeypatch.setattr(mgmt, "prepaid_total_usd", lambda k, t: prepaid)
    monkeypatch.setattr(mgmt, "spending_limits", lambda k, t: limits)
    monkeypatch.setattr(mgmt, "invoice_preview", lambda k, t: preview)
    monkeypatch.setattr(mgmt, "usage_by_description", lambda k, t, **kw: [("API grok", used)])
    monkeypatch.setattr(mgmt, "team_status", lambda k, t: {"name": "Team", "blockedReasons": []})


def test_the_nodes_view_says_which_machines_answer_and_what_they_run(house):
    """source: owner 2026-11-30 "mojo should be able to look at its own house\""""
    def probe(remote, timeout):
        if remote == "laptop":
            raise OSError("[Errno 113] No route to `host`")
        return Probe(units=[("xlii-daemon.service", "active", "/home/user/xlii-venv/bin/xlii"),
                            ("xlii-serve.service", "failed", "/home/user/xlii-venv/bin/xlii")],
                     service_path="/home/user/xlii-venv/bin/xlii", service_xlii="0.26276.7050")

    lines = L.nodes_lines(probe=probe)
    assert lines[0].startswith('this machine: deskbox — the throne (it posts jobs as "throne") · xlii ')
    assert lines[1] == "  brain ok (xai · grok-test) · tested just now"
    text = "\n".join(lines)
    assert ("node cloudbox — the always-on AWS box (also called xlii-node, app-box): answers over remote "
            "cloudbox · xlii 0.26276.7050 from /home/user/xlii-venv/bin/xlii under systemd (2 units, 1 active)"
            in text)
    assert "  units: xlii-daemon active · xlii-serve failed" in text
    assert "node node1 (also called laptop): does not answer over remote laptop — [Errno 113] No route to 'host'" in text
    assert "node bare: no remote recorded, so it cannot be reached from here" in text


def test_a_nodes_empty_roster_is_said_as_a_nodes_not_as_a_missing_one(house, monkeypatch):
    """source: live the box 2026-12-07 — cloudbox's look printed "nodes: none recorded (xlii fabric add-node)" and Mojo told the owner "Fabric nodes: none recorded" as a thing in its way"""
    monkeypatch.setattr(H, "_config", lambda: SimpleNamespace(
        management_api_key="", jobs={"node": "limb"}, fabric_nodes={}, ftp_connections={}))
    H._CACHE.clear()
    lines = L.nodes_lines()
    assert lines[0].startswith('this machine: deskbox — a node, not the throne (it posts jobs as "limb")')
    assert lines[-1] == ("nodes: none recorded on this machine, as on any node: the throne keeps the roster "
                         "and reads its nodes from its side")
    assert "add-node" not in "\n".join(lines)
    assert "nodes: none recorded here (a node keeps no roster; the throne does). " in H.nodes_line(H.current())
    # the throne with no roster is still told how to record one; so is a machine that is no one's node
    for key in ("mgmt", ""):
        monkeypatch.setattr(H, "_config", lambda key=key: SimpleNamespace(
            management_api_key=key, jobs={}, fabric_nodes={}, ftp_connections={}))
        H._CACHE.clear()
        assert L.nodes_lines()[-1] == "nodes: none recorded (xlii fabric add-node)"
        assert "nodes: none recorded. " in H.nodes_line(H.current())


def test_a_node_that_takes_too_long_is_said_not_waited_for(house, monkeypatch):
    """source: invariant a look at the house returns; a node that does not answer in time is reported as such"""
    monkeypatch.setattr(H, "_config", lambda: SimpleNamespace(
        management_api_key="mgmt", jobs={}, fabric_nodes={"slow": {"remote": "slow"}}, ftp_connections={}))
    H._CACHE.clear()
    t0 = time.monotonic()
    lines = L.nodes_lines(probe=lambda remote, timeout: time.sleep(5), timeout=0.2)
    assert time.monotonic() - t0 < 4.5
    assert any(ln == "node slow: no answer over remote slow in 0 s" for ln in lines)


def _board(tmp_path):
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    return cfg, board


def _t(task, seat="doctor"):
    return Ticket.make(kind="house", job="explore", task=task, assignee=seat, cap_snap="worker",
                       traffic="work", borrowed=False)


def test_the_board_view_lists_open_tickets_and_what_the_last_closed_said(house, tmp_path):
    """source: spec proposals/mojo-knows-its-house.md K3 gate ("how's the house?" lists the open tickets with no seat run)"""
    cfg, board = _board(tmp_path)
    waiting, running, done, broke = _t("is the box up"), _t("read the daemon log"), _t("check the key"), _t("mint")
    for t in (waiting, running, done, broke):
        board.post(t)
    board.claim(running.id, "test-node")
    board.complete(done, JobResult(id=done.id, status="done", node="n", job="explore",
                                   text="--- turn ---\n✓ node_check\n\n--- reply ---\nThe key was accepted.\nMore."))
    board.complete(broke, JobResult(id=broke.id, status="error", node="n", job="explore",
                                    reason="GigQuota: quota spent (402)"))
    lines = L.board_lines(cfg)
    assert lines[0] == "board: 2 open (1 running, 1 waiting)"
    text = "\n".join(lines)
    assert f'  {running.id} doctor · running · posted just now · "read the daemon log"' in text
    assert f'  {waiting.id} doctor · waiting · posted just now · "is the box up"' in text
    assert f'{done.id} doctor · just now · asked "check the key" · said: "The key was accepted."' in text
    assert f'{broke.id} doctor · just now · asked "mint" · error: GigQuota: quota spent (402)' in text
    assert "node_check" not in text                         # the reply, not the captured turn


def test_the_projects_view_lists_projects_not_islands_or_seat_desks(house, tmp_path, monkeypatch):
    """source: owner 2026-11-30 "mojo should be aware of projects\""""
    from xlii.farm import WORKPLACE_LOCAL, Workplace
    from xlii.registry import Registry, RegistryEntry

    cfg, board = _board(tmp_path)
    old, new = tmp_path / "old", tmp_path / "new"
    for root, age in ((old, 9 * 86400), (new, 120)):
        (root / ".xlii" / "turns").mkdir(parents=True)
        import os

        stamp = time.time() - age
        os.utime(root / ".xlii" / "turns", (stamp, stamp))

    def row(name, path, **kw):
        return RegistryEntry(path=str(path), collection_id="", name=name, created_at="", **kw)

    monkeypatch.setattr(Registry, "load", classmethod(lambda cls: Registry(entries=[
        row("old", old), row("new", new), row("gone", tmp_path / "gone"), row("far", "/srv/far", node="cloudbox"),
        row("chat/mojo", tmp_path), row("agent/stack", tmp_path), row("scratch/home", tmp_path)])))
    monkeypatch.setattr("xlii.farm.project_error", lambda *a, **k: None, raising=False)
    board.post(Ticket.make(kind="advisory", job="explore", task="look at new",
                           workplace=Workplace(mode=WORKPLACE_LOCAL, project="new")))
    lines = L.projects_lines(cfg, desk="old")
    assert lines[0] == "projects: 4 registered"
    assert lines[1] == f"  new · {new} · last talked in 2 min ago · 1 open ticket"
    assert lines[2] == f"  old (this desk) · {old} · last talked in 9 d ago"
    rest = "\n".join(lines[3:])
    assert "far · /srv/far · on node cloudbox" in rest and f"gone · {tmp_path / 'gone'} · folder missing" in rest
    assert "chat/mojo" not in rest and "agent/stack" not in rest and "scratch/home" not in rest


def test_the_account_view_says_the_credit_and_the_zero_limit_in_words(house, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K3 (xAI reports prepaid credit as a negative total alongside effectiveHardSl 0 under a prepaid balance limitSource)"""
    _patch_account(monkeypatch)
    lines = L.account_lines(SimpleNamespace(management_api_key="mgmt", team_id=None))
    assert lines[0] == "account: xAI (this machine's management key)"
    assert "  prepaid credit: $123.45 · $0.00 of credit used this billing cycle" in lines
    assert '  spending limit: $0.00, set by "prepaid balance"' in lines
    assert "  used this month: $42.10" in lines
    assert f"  {mgmt.ZERO_LIMIT_WORDS}" in lines
    assert not any("$-" in ln for ln in lines)


def test_the_zero_limit_sentence_says_what_was_seen_and_only_under_the_prepaid_balance(house, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K3 (a $0.00 limit set by prepaid balance does not stop calls while additional usage is on)"""
    assert "does not stop calls" in mgmt.ZERO_LIMIT_WORDS and "additional usage is on" in mgmt.ZERO_LIMIT_WORDS
    assert "grok.com/dashboard/billing" in mgmt.ZERO_LIMIT_WORDS and "refuses any usage" not in mgmt.ZERO_LIMIT_WORDS
    assert mgmt.zero_limit_words(0.0, "prepaid balance") == mgmt.ZERO_LIMIT_WORDS
    # the source the provider names carries a word before these two: the sentence still comes
    assert mgmt.limit_source_words("SPENDING_LIMIT_SOURCE_PARTNER_PREPAID_BALANCE") == "partner prepaid balance"
    assert mgmt.zero_limit_words(0.0, "partner prepaid balance") == mgmt.ZERO_LIMIT_WORDS
    assert mgmt.zero_limit_words(0.0, "") == "" and mgmt.zero_limit_words(0.0, "team admin") == ""
    assert mgmt.zero_limit_words(25.0, "prepaid balance") == "" and mgmt.zero_limit_words(None, "") == ""
    _patch_account(monkeypatch, limits={"effectiveHardSl": {"val": "0"}})
    lines = L.account_lines(SimpleNamespace(management_api_key="mgmt", team_id=None))
    assert "  spending limit: $0.00" in lines and not any("additional usage" in ln for ln in lines)


def test_a_limit_above_zero_gets_no_warning_and_a_refused_read_is_named(house, monkeypatch):
    """source: shape"""
    def refused(k, t):
        raise mgmt.AccountError("403")

    _patch_account(monkeypatch, prepaid=0.0, limits={"effectiveHardSl": {"val": "300000"}})
    monkeypatch.setattr(mgmt, "invoice_preview", refused)
    lines = L.account_lines(SimpleNamespace(management_api_key="mgmt", team_id=None))
    assert "  prepaid credit: $0.00" in lines and "  spending limit: $3,000.00" in lines
    assert not any("additional usage" in ln for ln in lines)
    assert "  not read (xAI refused the read): invoice preview" in lines
    no_key = L.account_lines(SimpleNamespace(management_api_key="", team_id=None))
    assert len(no_key) == 1 and "holds no xAI management key" in no_key[0]


def test_account_status_prints_the_credit_as_a_credit(house, monkeypatch, capsys):
    """source: spec proposals/mojo-knows-its-house.md K3 (xlii account status prints prepaid credit as a positive amount, never $-...)"""
    from xlii.cmds import account as acct

    monkeypatch.setattr(acct, "require_management_key", lambda cfg: "mgmt")
    monkeypatch.setattr(acct.GlobalConfig, "load", classmethod(lambda cls: SimpleNamespace(team_id=None)))
    _patch_account(monkeypatch, used=0.004)
    monkeypatch.setattr(mgmt, "list_keys", lambda k, t: [])
    monkeypatch.setattr(mgmt, "invoice_preview_usd", lambda k, t: None)
    assert acct.cmd_account(SimpleNamespace(what="status")) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "prepaid credit $123.45" in out and "$-" not in out
    assert "hard limit $0.00 (set by prepaid balance)" in out
    assert "remaining $0.00 of $0.00" in out
    assert "does not stop calls" in out and "refuses any usage" not in out


def test_the_look_changes_nothing_and_never_raises(house, tmp_path, monkeypatch):
    """source: invariant Mojo's look is read-only: it writes no ticket, no config and no file on the board"""
    from xlii.tool_handlers.house_look import t_house_look
    from tests.helpers import make_tool_ctx

    cfg, board = _board(tmp_path)
    board.post(_t("is the box up"))
    before = sorted(str(p.relative_to(tmp_path)) for p in (tmp_path / "board").rglob("*"))
    monkeypatch.setattr(L, "_probe_node", lambda remote, timeout: (_ for _ in ()).throw(OSError("down")))
    _patch_account(monkeypatch)
    ctx = make_tool_ctx(tmp_path)
    ctx.cfg = SimpleNamespace(management_api_key="mgmt", team_id=None, jobs=cfg.jobs)
    out = t_house_look(ctx, {})
    assert not out.is_error
    for head in ("this machine: deskbox", "board: 1 open", "projects:", "account: xAI"):
        assert head in out.content
    assert sorted(str(p.relative_to(tmp_path)) for p in (tmp_path / "board").rglob("*")) == before
    assert t_house_look(ctx, {"view": "keys"}).is_error
    # every source broken: each view says why, none raises
    monkeypatch.setattr("xlii.house_map.current", lambda *a, **k: 1 / 0)
    monkeypatch.setattr("xlii.registry.Registry.load", classmethod(lambda cls: 1 / 0))
    monkeypatch.setattr(mgmt, "resolve_active_team", lambda k, p=None: 1 / 0)
    broken = L.look("all", SimpleNamespace(management_api_key="mgmt", team_id=None, jobs={"board": "/proc/nope/x"}))
    assert "could not be read" in broken


def test_mojo_holds_the_look_and_is_told_to_use_it_for_reads():
    """source: spec proposals/mojo-knows-its-house.md K3 (one read-only tool on Mojo's talk surface; changes stay with seats)"""
    from xlii.tool_schemas import HOUSE_SEAT_DOORS, house_seat_door_schemas
    from xlii.turn_prompt import HOUSE_ASSIGNER_ADDENDUM

    assert "house_look" in HOUSE_SEAT_DOORS
    schema = next(s for s in house_seat_door_schemas() if s["function"]["name"] == "house_look")
    assert schema["function"]["parameters"]["properties"]["view"]["enum"] == [
        "all", "nodes", "board", "projects", "account"]
    assert "look yourself with house_look; it changes nothing and needs no seat" in HOUSE_ASSIGNER_ADDENDUM
    assert "A change (a key, an install, the config) is a seat's." in HOUSE_ASSIGNER_ADDENDUM
