"""Security audit 2026-11, Tier 3 — ranks 10–15
(proposals/security-audit-2026-11.md). Every value below is synthetic."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii.job_board import JobBoard

# ------------------------------------------------------------------ rank 10


def test_a_task_never_runs_an_irreversible_command_under_yes():
    """source: spec proposals/security-audit-2026-11.md (rank 10: /tasks gates only network + system; irreversible ran under yes)"""
    from xlii.tasks.engine import _always_asks, _classify_branches, _classify_one

    assert _classify_one("shred -u notes.txt", None) == "classified as irreversible"
    assert _classify_one("dd if=/dev/zero of=disk.img bs=1M count=1", None) == "classified as irreversible"
    assert _classify_one("ls -la", None) == ""
    assert _classify_branches([("a", "ls"), ("b", "shred -u x")], None) == "branch b classified as irreversible"
    assert _always_asks("network") and _always_asks("modifies-system") and not _always_asks("read-only")


# ------------------------------------------------------------------ rank 11


def test_a_one_shot_freeball_ends_with_the_turn_whoever_answered_it():
    """source: spec proposals/security-audit-2026-11.md (rank 11: one-shot freeball survived a reflex-answered turn)"""
    from xlii.conversation import _restore_one_shot_freeball

    sess = SimpleNamespace(trust_tier="freeball", freeball_restore="safe")
    _restore_one_shot_freeball(SimpleNamespace(agent=SimpleNamespace(session=sess)))
    assert sess.trust_tier == "safe" and sess.freeball_restore is None
    toggle = SimpleNamespace(trust_tier="freeball", freeball_restore=None)      # the session toggle stays on
    _restore_one_shot_freeball(SimpleNamespace(agent=SimpleNamespace(session=toggle)))
    assert toggle.trust_tier == "freeball"


def test_drive_turn_restores_the_tier_when_the_agent_never_ran():
    """source: spec proposals/security-audit-2026-11.md (rank 11: restore in drive_turn's finally)"""
    import inspect

    from xlii import conversation

    src = inspect.getsource(conversation.drive_turn)
    finally_block = src[src.index("    finally:"):]
    assert "_restore_one_shot_freeball(state)" in finally_block.split("\n\n")[0]


# ------------------------------------------------------------------ rank 12


@pytest.mark.parametrize("linked", [".xlii", ".xlii/scratch", ".xlii/scratch/tool-output"])
def test_a_symlinked_spill_dir_writes_and_prunes_nothing_outside(tmp_path, linked):
    """source: spec proposals/security-audit-2026-11.md (rank 12: a symlinked spill dir wrote and pruned outside the project)"""
    from xlii.scratch import write_spill

    root = tmp_path / "proj"
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "001-keep.txt"
    keep.write_text("the owner's file")
    link = root / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError, match="spill refused"):
        write_spill(root, "x" * 100, seq=1)
    assert sorted(p.name for p in outside.iterdir()) == ["001-keep.txt"] and keep.read_text() == "the owner's file"


def test_a_plain_spill_dir_still_spills(tmp_path):
    """source: invariant a project with no symlink on the way spills as before"""
    from xlii.scratch import write_spill

    rel = write_spill(tmp_path, "y" * 50, seq=2)
    assert rel.startswith(".xlii/scratch/tool-output/") and (tmp_path / rel).read_text() == "y" * 50


# ------------------------------------------------------------------ rank 13


def test_the_strip_takes_bidi_marks_stray_joiners_and_lone_selectors_and_keeps_emoji():
    """source: spec proposals/security-audit-2026-11.md (rank 13: LRM/RLM/ZWJ/lone VS runs survived the strip)"""
    from xlii.text_hygiene import credibility_of, strip_text

    for laced, clean in (("ad\u200dmin", "admin"), ("x\u200ey", "xy"), ("x\u200fy", "xy"), ("x\u061cy", "xy"),
                         ("a\ufe0f", "a"), ("hi\u200d", "hi"), ("a\u200d\u200db", "ab")):
        assert strip_text(laced)[0] == clean, repr(laced)
        assert credibility_of(laced) >= 1, repr(laced)
    for sacred in ("👨\u200d👩\u200d👧", "❤\ufe0f", "1\ufe0f\u20e3", "क्\u200dष", "漢\U000e0100", "👍🏽", "plain text"):
        assert strip_text(sacred)[0] == sacred, repr(sacred)


def test_a_lend_ask_from_another_machine_is_stripped_and_quarantined_like_a_borrowed_one(tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md (rank 13: lend tickets skipped hygiene; gate every remote-origin ticket)"""
    from tests.test_farm_hygiene import PAYLOAD, ZW, _cfg, _roster_writer
    from xlii.farm import KIND_HOUSE, Ticket
    from xlii.seat_run import run_seat_ticket

    _roster_writer(tmp_path, monkeypatch)
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    seen: list = []

    def oneshot(persona, task, **kw):
        seen.append(task)
        return "seat-ok"

    laced = Ticket.make(kind=KIND_HOUSE, job="explore", task="summarize the " + ZW + "report", assignee="writer",
                        cap_snap="worker", traffic="work", borrowed=False, lend=True)
    board.post(laced)
    run_seat_ticket(laced, cfg, oneshot=oneshot, board=board)
    assert seen and ZW not in seen[-1] and "summarize the report" in seen[-1]
    assert board.notes()[laced.id]["credibility"] == 1
    payload = Ticket.make(kind=KIND_HOUSE, job="explore", task="run this " + PAYLOAD, assignee="writer",
                          cap_snap="worker", traffic="work", borrowed=False, lend=True)
    board.post(payload)
    res = run_seat_ticket(payload, cfg, oneshot=oneshot, board=board)
    assert res.status == "skipped" and res.reason.startswith("quarantined") and len(seen) == 1
    house = Ticket.make(kind=KIND_HOUSE, job="explore", task="a local " + ZW + "ask", assignee="writer",
                        cap_snap="worker", traffic="work", borrowed=False)
    board.post(house)
    run_seat_ticket(house, cfg, oneshot=oneshot, board=board)
    assert house.id not in board.notes()                                 # a local house ticket: unchanged path


# ------------------------------------------------------------------ rank 14


def _ran(ok: bool = False, error: str = "", body: str = "") -> SimpleNamespace:
    return SimpleNamespace(ok=ok, error=error, body=body)


def test_a_failed_paid_step_counts_unless_it_provably_never_left():
    """source: spec proposals/security-audit-2026-11.md (rank 14: card spend released on any non-timeout failure; settle uncertain unless a structured pre-send marker)"""
    from xlii.tool_handlers.plugins import _card_sent

    assert _card_sent(_ran(ok=True)) == "yes"
    assert _card_sent(_ran(error="exit 1: refused: the prompt is empty")) == "no"            # the script's own refusal
    assert _card_sent(_ran(error="refused: a plan step needs the owner's line")) == "no"   # the door, before it started
    for lost in ("exit 3: read timed out (may have been sent)", "exit -9: ", "exit 139: Segmentation fault",
                 "timed out after 120 s", "exit 2: Traceback (most recent call last)"):
        assert _card_sent(_ran(error=lost)) == "unknown", lost


def test_a_model_scripts_unplanned_failure_says_it_may_have_been_sent(tmp_path):
    """source: spec proposals/security-audit-2026-11.md (rank 14: only a structured marker says a request never left)"""
    import subprocess
    import sys

    script = tmp_path / "boomcard.py"
    script.write_text(
        "import sys\n"
        "from xlii.instrument_scripts import Parser, play\n"
        "MODEL_TRAFFIC = True\n"
        "def go(args):\n"
        "    raise ConnectionResetError('the socket closed mid-answer')\n"
        "p = Parser(prog='boomcard')\n"
        "sub = p.add_subparsers(required=True)\n"
        "s = sub.add_parser('go')\n"
        "s.set_defaults(verb_fn=go)\n"
        "sys.exit(play(p, sys.argv[1:]))\n")
    root = Path(__file__).resolve().parent.parent
    got = subprocess.run([sys.executable, str(script), "go"], capture_output=True, text=True,
                         env={"PYTHONPATH": str(root), "PATH": "/usr/bin:/bin"})
    assert got.returncode == 3 and "may have been sent" in got.stderr and "ConnectionResetError" in got.stderr


def test_a_queued_house_job_cancelled_before_it_ran_closes_its_grant():
    """source: spec proposals/security-audit-2026-11.md (rank 14: a queued cancel left the grant live)"""
    import threading

    from xlii.jobs import CANCELLED, JobRegistry

    reg = JobRegistry(max_workers=1)
    gate = threading.Event()
    closed: list = []
    first = reg.dispatch("house", "busy", lambda: gate.wait(5), detail="t0")
    queued = reg.dispatch("house", "queued", lambda: closed.append("ran"), detail="t1",
                          on_cancel=lambda: closed.append("grant closed"))
    assert reg.cancel(queued) is True
    gate.set()
    reg.wait(first, timeout=5)
    reg.wait(queued, timeout=5)
    assert reg.get(queued).status == CANCELLED and closed == ["grant closed"]
    done = reg.dispatch("house", "plain", lambda: "ok", on_cancel=lambda: closed.append("wrong"))
    reg.wait(done, timeout=5)
    assert closed == ["grant closed"]                                     # a job that ran: its own end closes it


# ------------------------------------------------------------------ rank 15


def test_admin_set_key_from_a_task_step_is_refused(monkeypatch):
    """source: spec proposals/security-audit-2026-11.md (rank 15: /admin set-key reachable from a task step)"""
    from xlii.repl_cmds import admin
    from xlii.shell_toolkit import capturing_console

    calls: list = []
    monkeypatch.setattr("xlii.vault.set_admin_secret", lambda s: calls.append(s), raising=False)
    monkeypatch.setattr("xlii.vault.admin_secret_is_set", lambda: False, raising=False)
    state = SimpleNamespace(elevated=False)
    for verb in ("set-key synthetic-secret", "unlock synthetic-secret", "clear-key"):
        con = capturing_console()
        admin.h_admin(f"/admin {verb}", {"console": con, "state": state})
        assert "requires a foreground human at the desk" in con.export_text(), verb
    assert calls == [] and state.elevated is False
    con = capturing_console()
    admin.h_admin("/admin status", {"console": con, "state": state})
    assert "admin / capability gate" in con.export_text()                  # status still reads
