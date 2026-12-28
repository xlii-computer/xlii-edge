"""Approvals over the fabric — the phone says yes to one gated action
(proposals/xmpp-next.md X3)."""

from __future__ import annotations

import argparse
import asyncio
from types import SimpleNamespace

import pytest

from xlii import fabric_approvals as fa
from xlii.daemon_gate import ask_command_line, classify_dispatch

NOW = 1_000_000.0
ASK = "run `git push origin main`? [y/N]"


@pytest.fixture(autouse=True)
def _state(monkeypatch, tmp_path):
    monkeypatch.setenv("XLII_STATE_DIR", str(tmp_path))


def test_an_approved_ask_runs_once_and_only_that_ask():
    """source: spec proposals/xmpp-next.md X3 (approvals are single-use; approve re-runs with that one approval granted)"""
    rec = fa.request(ASK, session="xmpp:me@x", now=NOW)
    got, why = fa.decide(rec.id, "approve", now=NOW + 5)
    assert got is not None and why == ""
    assert not fa.take_grant(rec.id, "run `rm -rf /`? [y/N]", now=NOW + 6)
    assert fa.take_grant(rec.id, ASK, now=NOW + 7)
    assert not fa.take_grant(rec.id, ASK, now=NOW + 8)            # used up


def test_an_ask_left_unanswered_expires_to_deny():
    """source: spec proposals/xmpp-next.md X3 (expiry 10 minutes → auto-deny)"""
    rec = fa.request(ASK, now=NOW)
    got, why = fa.decide(rec.id, "approve", now=NOW + fa.APPROVAL_TTL_S + 1)
    assert got is None and why == "expired"


def test_a_decided_ask_cannot_be_decided_again():
    """source: spec proposals/xmpp-next.md X3 (approvals are single-use)"""
    rec = fa.request(ASK, now=NOW)
    fa.decide(rec.id, "deny", now=NOW + 1)
    got, why = fa.decide(rec.id, "approve", now=NOW + 2)
    assert got is None and why == "denied"
    assert not fa.take_grant(rec.id, ASK, now=NOW + 3)


def test_the_hook_records_and_denies_every_ask_it_was_not_granted():
    """source: spec proposals/xmpp-next.md X3 (the ask writes a pending record, prints the ask as its reply, and the action does not run)"""
    hook = fa.FabricConfirm(session="xmpp:me@x")
    assert hook(ASK) == ""
    [line] = hook.lines()
    rid = hook.asks[0].id
    assert line.startswith(f"[approval {rid}] agent wants to: run `git push origin main`?")
    assert f"/approve {rid}" in line and f"/deny {rid}" in line and "expires in 10m" in line


def test_the_hook_passes_the_granted_ask_once():
    """source: spec proposals/xmpp-next.md X3 (approve re-invokes the session with the approval token; the gated action runs)"""
    rec = fa.request(ASK)
    fa.decide(rec.id, "approve")
    hook = fa.FabricConfirm(grant=rec.id)
    assert hook(ASK) == "y"
    assert hook("run `git push` again? [y/N]") == ""            # a second ask still asks
    assert len(hook.asks) == 1


def test_ask_in_fabric_mode_ends_its_reply_with_the_approval_line(monkeypatch, capsys):
    """source: spec proposals/xmpp-next.md X3 (`xlii ask --approval-mode fabric` prints the ask as its reply instead of a silent deny)"""
    from xlii import tools
    from xlii.cmds.sessions import ask

    def turn(args):
        allowed = tools._confirm(ASK)
        print("pushed" if allowed == "y" else "I could not push — it needs your yes.")
        return 0

    monkeypatch.setattr(ask, "_cmd_ask", turn)
    args = argparse.Namespace(approval_mode="fabric", approval=None, session="xmpp:me@x",
                              workspace="", persona="")
    assert ask.cmd_ask(args) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "I could not push — it needs your yes."
    rid = out[1].split("]")[0].removeprefix("[approval ")
    fa.decide(rid, "approve")
    args.approval = rid
    ask.cmd_ask(args)
    assert capsys.readouterr().out.strip() == "pushed"


def test_the_daemon_always_spawns_fabric_mode_and_passes_the_grant():
    """source: spec proposals/xmpp-next.md X3 (no path yolos the fabric: every daemon turn asks through fabric approvals)"""
    cmd = ask_command_line("hi", session="xmpp:me@x")
    assert cmd[-3:] == ["--approval-mode", "fabric", "hi"]
    assert "--yolo" not in cmd
    cmd = ask_command_line("go", persona="mojo", approval="a3f2c1")
    assert cmd[-5:] == ["--approval-mode", "fabric", "--approval", "a3f2c1", "go"]


def _route(body, *, admin=True, grammar="slash"):
    from pathlib import Path

    return classify_dispatch(body, verbs_dir=Path("/nonexistent"), fallback_enabled=True,
                             grammar=grammar, is_admin=admin, sender="me@x")


def test_approve_and_deny_are_owner_words():
    """source: spec proposals/xmpp-next.md X3 (approve <id> / deny <id> become built-in dispatch words)"""
    d = _route("/approve a3f2c1")
    assert (d.kind, d.approval_action, d.approval_id) == ("approval", "approve", "a3f2c1")
    assert _route("/deny A3F2C1").approval_id == "a3f2c1"
    assert _route("/approve a3f2c1", admin=False).reply == "[daemon] not permitted."
    assert "usage: /approve <id>" in _route("/approve").reply
    assert _route("approve a3f2c1", grammar="bare").kind == "approval"
    assert _route("deny that it rained", grammar="bare").kind == "agent"


@pytest.fixture
def daemon():
    pytest.importorskip("slixmpp")
    from xlii.daemon import CommandDaemon

    class _D(CommandDaemon):
        def __init__(self):
            self.audit, self.runs = [], []
            self.cfg = SimpleNamespace(max_agent_turns_per_day=200, admin_jids=["me@x"])

        def __del__(self):
            pass

        def _audit(self, s, b, st):
            self.audit.append(st)

        async def _run_agent(self, prompt, ws, sess, attachments=None, outbox="",
                             force_lab=False, approval="", guest=False):
            assert guest is False                    # only the owner approves, so the turn is the owner's
            self.runs.append((prompt, sess, approval))
            return "pushed"

        async def _deliver_outbox(self, to_jid, outbox):
            return 0

    return _D()


def test_approve_re_runs_the_session_with_the_grant(daemon):
    """source: spec proposals/xmpp-next.md X3 (phone approves a gated command end-to-end; the audit records ask/approve)"""
    rec = fa.request(ASK, session="xmpp:me@x")
    dec = SimpleNamespace(approval_action="approve", approval_id=rec.id)
    assert asyncio.run(daemon._run_approval("me@x", dec)) == "pushed"
    [(prompt, sess, grant)] = daemon.runs
    assert sess == "xmpp:me@x" and grant == rec.id and ASK in prompt
    assert any("approved" in a for a in daemon.audit)


def test_deny_and_unknown_ids_run_nothing_and_are_audited(daemon):
    """source: spec proposals/xmpp-next.md X3 (unapproved/expired → denied + audited)"""
    rec = fa.request(ASK)
    dec = SimpleNamespace(approval_action="deny", approval_id=rec.id)
    assert "denied" in asyncio.run(daemon._run_approval("me@x", dec))
    dec = SimpleNamespace(approval_action="approve", approval_id="ffffff")
    assert "unknown — nothing ran" in asyncio.run(daemon._run_approval("me@x", dec))
    assert daemon.runs == []
    assert any("refused (unknown)" in a for a in daemon.audit)


def test_the_daily_turn_budget_refuses_past_its_limit_and_survives_a_restart(tmp_path):
    """source: spec proposals/xmpp-next.md X4 guard (per-JID daily turn budget for agent turns; denials audit-logged)"""
    from xlii.daemon_gate import TurnBudget

    path = tmp_path / "agent-turns.json"
    budget = TurnBudget(path, 2)
    assert budget.take("me@x/phone", now=NOW) == (True, 1)
    assert TurnBudget(path, 2).take("me@x", now=NOW + 1) == (True, 2)     # same JID, new process
    assert TurnBudget(path, 2).take("me@x", now=NOW + 2) == (False, 2)
    assert TurnBudget(path, 2).take("other@x", now=NOW + 3) == (True, 1)
    assert TurnBudget(path, 2).take("me@x", now=NOW + 86400) == (True, 1)  # a new UTC day
    assert TurnBudget(path, 0).take("me@x", now=NOW) == (True, 0)          # 0 = no cap


def test_approve_with_the_budget_spent_runs_nothing_and_keeps_the_ask(daemon, monkeypatch):
    """source: invariant an approval refused by the turn budget stays pending — the owner's yes is not used up by a refusal"""
    rec = fa.request(ASK)
    monkeypatch.setattr(daemon, "_turn_budget_allows", lambda sender: False, raising=False)
    dec = SimpleNamespace(approval_action="approve", approval_id=rec.id)
    assert "budget is spent" in asyncio.run(daemon._run_approval("me@x", dec))
    assert daemon.runs == []
    got, _ = fa.decide(rec.id, "approve")
    assert got is not None
