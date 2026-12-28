"""CC'ing a seat in a message to Mojo, and Mojo on watch (owner, 2026-09-29).

"can you have @sarah find out about program xyz" → Sarah gets the ask in the
owner's words, Mojo acknowledges in one line and watches the job: a follow-up
row when it lands, one nudge if it hasn't after cc_followup_minutes (config,
15 by default). Accountability is code — no model turn."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import cc_watch as W
from xlii.farm import KIND_HOUSE, JobResult, Ticket
from xlii.job_board import JobBoard

SEATS = ["sarah", "dj", "music.dj", "scribe"]


def test_mentions_start_a_word_and_match_a_seat():
    """source: spec proposals/watch-engine.md (CC'ing a seat in a message to Mojo, and Mojo on watch, 2026-09-29)"""
    assert W.cc_mentions("can you have @sarah find out about program xyz", seats=SEATS) == ["sarah"]
    assert W.cc_mentions("@sarah and @DJ, then @sarah again", seats=SEATS) == ["sarah", "dj"]
    assert W.cc_mentions("mail sample_user@dj.example about it", seats=SEATS) == []          # an address, not a CC
    assert W.cc_mentions("ask @nobody", seats=SEATS) == []
    assert W.cc_mentions("path/@dj/x", seats=SEATS) == []
    assert W.cc_mentions("(@scribe) keep a note", seats=SEATS) == ["scribe"]
    assert W.cc_mentions("ask @music.dj to play", seats=SEATS) == ["music.dj"]
    assert W.cc_mentions("hand this task to @scribe. And then", seats=SEATS) == ["scribe"]
    assert W.cc_mentions("over to @music.dj.", seats=SEATS) == ["music.dj"]


@pytest.fixture
def cfg(tmp_path):
    return SimpleNamespace(jobs={"board": str(tmp_path / "jobs")}, cc_followup_minutes=15)


def _post(board, task="find out about program xyz"):
    t = Ticket.make(job="explore", task=task, kind=KIND_HOUSE)
    board.ensure()
    board.post(t)
    return t


def test_a_finished_job_reports_its_reply_and_leaves_the_watch(cfg):
    """source: spec proposals/watch-engine.md (CC'ing a seat in a message to Mojo, and Mojo on watch, 2026-09-29)"""
    board = JobBoard(W.watch_path(cfg).parent)
    t = _post(board)
    W.add_watch(cfg, job_id=t.id, seat="sarah", ask="can you have @sarah find out about program xyz", now=1000)
    assert W.check_watches(cfg, board=board, now=1001) == []                   # still running, not late
    board.complete(t, JobResult(id=t.id, status="done", node="throne", job="explore",
                                text="--- turn ---\nlooking\n\n--- reply ---\nxyz is a CNC post-processor.\n"))
    ev = W.check_watches(cfg, board=board, now=1002)
    assert [e["kind"] for e in ev] == ["done"]
    assert ev[0]["text"].startswith("↳ @sarah finished your CC'd ask") and ev[0]["text"].endswith("xyz is a CNC post-processor.")
    assert W.load_watches(cfg) == []


def test_late_nudges_once_and_a_later_finish_still_reports(cfg):
    """source: invariant late nudges once and a later finish still reports"""
    board = JobBoard(W.watch_path(cfg).parent)
    t = _post(board)
    W.add_watch(cfg, job_id=t.id, seat="sarah", ask="find out about program xyz", now=0)
    assert W.check_watches(cfg, board=board, minutes=15, now=14 * 60) == []
    late = W.check_watches(cfg, board=board, minutes=15, now=15 * 60)
    assert [e["kind"] for e in late] == ["late"] and "after 15 min" in late[0]["text"]
    assert W.check_watches(cfg, board=board, minutes=15, now=40 * 60) == []    # once
    board.complete(t, JobResult(id=t.id, status="error", node="throne", job="explore", reason="cap"))
    ev = W.check_watches(cfg, board=board, minutes=15, now=41 * 60)
    assert [e["kind"] for e in ev] == ["failed"] and "did not finish" in ev[0]["text"]


def test_zero_minutes_never_nudges(cfg):
    """source: invariant zero minutes never nudges"""
    board = JobBoard(W.watch_path(cfg).parent)
    t = _post(board)
    W.add_watch(cfg, job_id=t.id, seat="dj", ask="play", now=0)
    assert W.check_watches(cfg, board=board, minutes=0, now=10 ** 6) == []


def test_cancelled_and_missing_jobs_report_and_drop(cfg):
    """source: shape"""
    board = JobBoard(W.watch_path(cfg).parent)
    t = _post(board)
    W.add_watch(cfg, job_id=t.id, seat="dj", ask="play", now=0)
    board.cancel(t.id)
    assert [e["kind"] for e in W.check_watches(cfg, board=board, now=1)] == ["cancelled"]
    W.add_watch(cfg, job_id="0" * 32, seat="dj", ask="play", now=0)
    assert [e["kind"] for e in W.check_watches(cfg, board=board, now=1)] == ["gone"]
    assert W.load_watches(cfg) == []


def test_the_config_row(tmp_path):
    """source: spec proposals/watch-engine.md (CC'ing a seat in a message to Mojo, and Mojo on watch, 2026-09-29)"""
    from tests.test_serve_face import _fake_state
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(cc_followup_minutes=15, save=lambda: None)
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        row = next(r for r in pane.render().rows if r.address.endswith("/ccfollow"))
        assert row.text.split(" · ")[0] == "cc follow-up after"     # the face's label is the text before " · "
        choices, cur = pane._choices_for("cycle:ccfollow")
        assert cur == "15" and ("0", "off") in choices and ("30", "30 min") in choices
        pane.apply_value("faceconfig://ccfollow", "30")
        assert cfg.cc_followup_minutes == 30
        pane.apply_value("faceconfig://ccfollow", "0")
        assert cfg.cc_followup_minutes == 0
    finally:
        active_session.set_active_session(prev)


# --- the gap, 2026-10-03: "hand this task to @scribe … and you inform scribe
# what we talked about with the money" — scribe got the sentence only, found
# nothing in its desk, and Mojo never read what scribe said back.

def _cc_face(tmp_path, monkeypatch, *, mojo_assigns: bool):
    """A face whose Mojo turn is faked: it either hands the ask over with its
    own brief (a ticket on the board, as assign_seat posts) or does not."""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    monkeypatch.setenv("XLII_FG_TURNS", "1")
    state = _fake_state(tmp_path)
    state.cfg = SimpleNamespace(jobs={"board": str(tmp_path / "jobs")}, cc_followup_minutes=15)
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list = []
    server.send = sent.append
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: SimpleNamespace(seats={"scribe": object()}))
    monkeypatch.setattr("xlii.repl_cmds.mojo.build_mojo_ambient", lambda *a, **k: "")
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona",
                        lambda pid: SimpleNamespace(name="mojo", loadout=lambda: {}))
    monkeypatch.setattr("xlii.handoff.face_front_door",
                        lambda *a, **k: pytest.fail("a CC is Mojo's to read, not the reflex's"))
    seen: dict = {}

    def fake_oneshot(persona, prompt, **kw):
        seen["prompt"], seen["ambient"] = prompt, kw.get("ambient_context", "")
        if mojo_assigns:
            board = JobBoard(W.watch_path(state.cfg).parent)
            board.ensure()
            t = Ticket.make(job="explore", task=prompt, kind=KIND_HOUSE, assignee="scribe",
                            context="Owner plans $40k into index funds, 70/30 VTI/VXUS.")
            board.post(t)
            seen["ticket"] = t.id
            return "Handed to @scribe with the money plan: $40k, 70/30 VTI/VXUS."
        return "Noted."

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", fake_oneshot)
    posted: list = []
    monkeypatch.setattr("xlii.seat_run.post_house_seat",
                        lambda seat, task, cfg, **kw: posted.append((seat, task)) or (SimpleNamespace(id="c" * 32), "h"))
    monkeypatch.setattr("xlii.jobs.get_registry", lambda st: None)
    return server, state, sent, seen, posted


ASK = "no no no.. I want you to hand this task to @scribe. And you inform scribe what we talked about with the money"


def test_mojo_reads_the_cc_and_hands_over_only_what_it_refers_to(tmp_path, monkeypatch):
    """source: invariant mojo reads the cc and hands over only what it refers to"""
    server, state, sent, seen, posted = _cc_face(tmp_path, monkeypatch, mojo_assigns=True)
    server._run_chat_input(ASK)
    assert seen["prompt"] == ASK                                   # Mojo read the owner's message
    assert "assign_seat" in seen["ambient"] and "nothing else" in seen["ambient"]
    assert posted == []                                            # Mojo did the handoff, no blind repost
    (w,) = W.load_watches(state.cfg)
    assert (w["id"], w["seat"], w["ask"]) == (seen["ticket"], "scribe", ASK)
    texts = [e.get("text", "") for e in sent if e.get("type") == "meta_message"]
    assert any(t.startswith("mojo · watching @scribe") for t in texts)


def test_a_cc_mojo_did_not_hand_over_still_reaches_the_seat(tmp_path, monkeypatch):
    """source: shape"""
    server, state, sent, seen, posted = _cc_face(tmp_path, monkeypatch, mojo_assigns=False)
    server._run_chat_input(ASK)
    assert posted == [("scribe", ASK)]                             # verbatim, never dropped
    assert [w["seat"] for w in W.load_watches(state.cfg)] == ["scribe"]


def test_the_note_keeps_the_rest_of_the_talk_with_mojo():
    """source: spec proposals/watch-engine.md (CC'ing a seat in a message to Mojo, and Mojo on watch, 2026-09-29)"""
    note = W.cc_note(["scribe", "dj"])
    assert "@scribe, @dj" in note and "only what that seat needs" in note
    assert "seat learns nothing beyond the task" in note


def test_the_whole_report_comes_back_and_mojo_keeps_it(cfg, tmp_path, monkeypatch):
    """source: shape"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer
    from xlii.transcript import load_recent_turns

    board = JobBoard(W.watch_path(cfg).parent)
    t = _post(board)
    W.add_watch(cfg, job_id=t.id, seat="scribe", ask="hand this to @scribe", now=0)
    board.complete(t, JobResult(id=t.id, status="done", node="throne", job="explore",
                                text="--- reply ---\nKept it.\n\nNotes in notepads/money.md: 70/30 VTI/VXUS.\n"))
    state = _fake_state(tmp_path)
    state.cfg = cfg
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list = []
    server.send = sent.append
    mojo = SimpleNamespace(turns_dir=tmp_path / "mojo-turns")
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona", lambda pid: mojo)
    monkeypatch.setattr("xlii.persona.talk_persona_id", lambda **kw: "mojo")
    server._cc_last = 0.0
    server._cc_tick()
    assert any("↳ @scribe finished" in e.get("text", "") for e in sent)
    (turn,) = load_recent_turns(mojo.turns_dir, 5)
    assert turn.user == "hand this to @scribe"
    assert "Their report:" in turn.assistant and "70/30 VTI/VXUS." in turn.assistant   # the whole reply
