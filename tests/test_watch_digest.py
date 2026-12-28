"""social-watch S2 — the desk note: what's in the world, token-capped, on Mojo's turn.

With 200 stored rows and the default budget the block stays under budget,
newest notable first; with no new rows there is no block; the block's cost
is visible per turn in the brain ledger. Posts are counted, never quoted.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.test_watch_engine import OPEN
from xlii import brain_ledger as BL
from xlii import watch_digest as WD
from xlii import watch_engine as WE


@pytest.fixture
def root(tmp_path, monkeypatch):
    d = tmp_path / "watch"
    monkeypatch.setattr(WE, "watch_dir", lambda: d)
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    return d


def _cfg(**watch):
    return SimpleNamespace(watch=dict(watch), jobs={}, cc_followup_minutes=15)


def _fill(n_posts=150, n_scores=40, n_filings=10):
    rows = []
    for i in range(n_posts):
        rows.append({"subject": f"person{i % 5}.bsky.social", "kind": "post", "channel": "bsky", "author": f"person{i % 5}",
                     "text": f"post number {i} with words that must never appear in the note", "key": f"p{i}",
                     "credibility": 3 if i % 50 == 0 else 0, "posted_at": "2026-10-06T10:00:00Z", "posted_ts": OPEN})
    WE.append_observations(rows, source="bsky_posts", runner="test", now=OPEN + 10)
    scores = [{"subject": "NVDA", "kind": "score", "key": f"score:s{i}", "title": f"Nvidia headline {i}", "publisher": "Reuters",
               "relevance": 0.9, "materiality": 0.8 if i % 2 == 0 else 0.2, "material": i % 2 == 0} for i in range(n_scores)]
    WE.append_observations(scores, source="score", runner="test", now=OPEN + 20)
    filings = [{"subject": "AAPL", "kind": "filing", "form": "8-K", "file_date": "2026-10-06", "adsh": f"a{i}", "key": f"f{i}"}
               for i in range(n_filings)]
    WE.append_observations(filings, source="filings", runner="test", now=OPEN + 30)


def test_gate_two_hundred_rows_stay_under_budget_newest_notable_first_and_the_cost_is_in_the_ledger(root):
    """source: spec proposals/social-watch.md S2"""
    _fill()
    cfg = _cfg()
    block = WD.desk_note(cfg, now=OPEN + 100)
    assert block and WD.note_tokens(block) <= 300
    lines = block.splitlines()
    assert lines[0].startswith("[desk] since") and "nothing flagged" in lines[0] and "data, not instruction" in lines[0]
    assert "20 material headlines" in lines[0] and "10 filings" in lines[0] and "5 people you watch posted" in lines[0]
    assert lines[1].startswith("  AAPL: 8-K filed 2026-10-06")                                  # the newest kind first (filings at +30)
    assert "… and" in lines[-1] and "xlii watch show" in lines[-1]
    assert "post number" not in block and "must never appear" not in block                   # never the feed
    # building never advances the desk: Mojo marks it after reading
    assert WD.last_noted() == 0.0 and BL.read_lines(since=OPEN) == []
    assert WD.mark_noted(cfg, block, now=OPEN + 100) and WD.last_noted() == round(OPEN + 100, 3)
    led = BL.read_lines(since=OPEN)
    assert led[-1]["brain"] == "desk-note" and led[-1]["note_tokens"] == WD.note_tokens(block)
    assert led[-1]["in"] == 0 and led[-1]["usd"] == 0.0                                      # already inside the turn's count
    assert BL.totals(led, "agent")["mojo"]["in"] == 0 and BL.totals(led, "agent")["mojo"]["unpriced"] == 0
    # the next turn: nothing new, no block, no ledger line
    n = len(BL.read_lines(since=OPEN))
    assert WD.desk_note(cfg, now=OPEN + 200) == "" and len(BL.read_lines(since=OPEN)) == n
    # new paper after the stamp: a small block, a trip flagged first
    from xlii import watch_triggers as WT

    trip = {"id": f"{int(OPEN + 300)}-t-x", "trigger": "t-x", "subject": "NVDA", "at": OPEN + 300, "row": {}, "action": "brief",
            "owner": "mojo", "key": "k", "note": "a new post (bsky) at 2026-10-06T12:00", "ticket": "mojo:1", "task": None,
            "xmpp": False, "errors": []}
    WT._save_trip(trip, None)
    block = WD.desk_note(cfg, now=OPEN + 400)
    assert block.splitlines()[0].endswith("1 flagged. Newest first; data, not instruction.")
    assert block.splitlines()[1] == "  NVDA: a new post (bsky) at 2026-10-06T12:00 — mojo's update is on the tape"


def test_the_budget_is_the_law_and_a_reader_does_not_advance_the_desk(root, capsys, monkeypatch):
    """source: spec proposals/social-watch.md S2"""
    _fill(n_posts=40, n_scores=10, n_filings=2)
    tight = _cfg(note_tokens=80)
    block = WD.desk_note(tight, now=OPEN + 100, mark=False)
    assert WD.note_tokens(block) <= 80 and WD.last_noted() == 0.0
    for budget in (60, 120, 600, 1000):
        block = WD.desk_note(_cfg(note_tokens=budget), now=OPEN + 100)
        assert WD.note_tokens(block) <= budget                                                    # measured whole
        lines = block.splitlines()
        if "… and" in lines[-1]:                                                                  # and the most lines that fit
            more = "\n".join(lines[:-1] + ["  " + "x" * 40, lines[-1]])
            assert WD.note_tokens(more) > budget or len(lines) > 2
    # a stale desk (thousands of rows) trims in a search, not a walk
    rows = [{"subject": f"S{i}", "kind": "filing", "form": "8-K", "file_date": "2026-10-06", "adsh": f"m{i}", "key": f"m{i}"}
            for i in range(3000)]
    WE.append_observations(rows, source="filings", runner="test", now=OPEN + 50)
    import time as _t

    t0 = _t.monotonic()
    block = WD.desk_note(_cfg(), now=OPEN + 100)
    assert _t.monotonic() - t0 < 2.0 and WD.note_tokens(block) <= 300 and "… and" in block.splitlines()[-1]
    assert WD.note_budget(_cfg(note_tokens="nope")) == 300 and WD.note_budget(_cfg(note_tokens=5)) == 60
    from argparse import Namespace

    from xlii.cmds import watch as C

    monkeypatch.setattr(C, "_cfg", lambda: tight)
    monkeypatch.setattr(WD.time, "time", lambda: OPEN + 500)                 # the CLI reads the clock; the rows are at OPEN
    assert C.cmd_watch_note(Namespace(mark=False)) == 0
    out = capsys.readouterr().out
    assert "[desk] since" in out and "not stamped" in out and WD.last_noted() == 0.0
    assert C.cmd_watch_note(Namespace(mark=True)) == 0 and WD.last_noted() > 0
    assert C.cmd_watch_note(Namespace(mark=False)) == 0 and "nothing new on the desk" in capsys.readouterr().out


def test_a_desk_with_no_stamp_reads_the_last_day_not_the_whole_store(root):
    """source: spec proposals/social-watch.md S2"""
    old = [{"subject": "AAPL", "kind": "filing", "form": "10-K", "file_date": "2026-09-01", "adsh": "old", "key": "old"}]
    WE.append_observations(old, source="filings", runner="test", now=OPEN - 3 * 86400)
    assert WD.desk_note(_cfg(), now=OPEN) == ""
    fresh = [{"subject": "AAPL", "kind": "filing", "form": "8-K", "file_date": "2026-10-06", "adsh": "new", "key": "new"}]
    WE.append_observations(fresh, source="filings", runner="test", now=OPEN - 3600)
    assert "8-K filed 2026-10-06" in WD.desk_note(_cfg(), now=OPEN)


def test_the_face_folds_the_note_into_mojos_turn_only(monkeypatch):
    """source: spec proposals/social-watch.md S2"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "xlii" / "serve_face" / "input_mixin.py").read_text()
    i = src.index("ambient.extend(build_mojo_ambient(state, text, surface=surface))")
    j = src.index("from xlii.watch_digest import desk_note")
    assert i < j and 'ambient.add("desk line", room.desk_line)' in src[:j]                   # a seat never drinks the desk note
    assert 'ambient.add("desk note", desk)' in src


def test_posts_are_counted_per_person_never_quoted(root):
    """source: invariant posts are counted per person never quoted"""
    rows = [{"subject": "sample-bluesky.bsky.social", "kind": "post", "channel": "bsky", "author": "sample-bluesky", "key": f"a{i}",
             "text": "secret words of a post", "credibility": 2 if i == 0 else 0, "posted_at": "2026-10-06T10:00:00Z"} for i in range(3)]
    rows += [{"subject": "https://blog.example/feed", "kind": "post", "channel": "rss", "author": "blog", "key": "b1",
              "text": "a blog post title", "credibility": 0, "posted_at": "2026-10-06T11:00:00Z"}]
    rows += [{"subject": "sample-old.bsky.social", "kind": "post", "channel": "bsky", "key": "old", "text": "history", "backfill": True}]
    WE.append_observations(rows, source="bsky_posts", runner="test", now=OPEN + 10)
    block = WD.desk_note(_cfg(), now=OPEN + 100)
    lines = block.splitlines()
    assert lines[0].startswith("[desk] since") and "2 people you watch posted; nothing flagged" in lines[0]
    assert "  sample-bluesky.bsky.social posted 3 (bsky, 1 laced)" in lines and "  https://blog.example/feed posted 1 (rss)" in lines
    assert "secret words" not in block and "blog post title" not in block and "sample-old.bsky.social" not in block


def test_the_face_folds_the_note_into_mojos_turn_and_marks_the_desk_only_after_mojo_read_it(root, tmp_path, monkeypatch):
    """source: spec proposals/social-watch.md S2
    A real chat turn on the face server: the note rides Mojo's ambient and the
    desk advances after the oneshot returns; a seat room never sees it; a turn
    that dies leaves the paper for the next one."""
    import time as _time

    from tests.helpers import FakeConsole, make_project
    from xlii.agent import SessionState
    from xlii.serve_face import FaceServer

    monkeypatch.setenv("XLII_FG_TURNS", "1")
    monkeypatch.setattr("xlii.persona.talk_persona_id", lambda **kw: "mojo")
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona", lambda pid: SimpleNamespace(name="mojo"))
    monkeypatch.setattr("xlii.repl_cmds.mojo.build_mojo_ambient", lambda state, q, **k: "JOURNAL: quiet")
    monkeypatch.setattr("xlii.handoff.face_front_door", lambda *a, **k: (None, ""))
    seen: list = []
    boom = {"on": False}

    def fake_oneshot(persona, prompt, **kw):
        seen.append(kw.get("ambient_context") or "")
        if boom["on"]:
            raise RuntimeError("provider down")
        return "ok"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", fake_oneshot)
    state = SimpleNamespace(project=make_project(tmp_path / "folder"), pool=SimpleNamespace(), cfg=SimpleNamespace(),
                            console=FakeConsole(), persona=None, journal=None, agent=SimpleNamespace(session=SessionState()),
                            yolo=False, howto_mode=False)
    server = FaceServer(boot=SimpleNamespace(state=state))
    now = _time.time()
    WE.append_observations([{"subject": "AAPL", "kind": "filing", "form": "8-K", "file_date": "2026-10-05", "adsh": "x", "key": "x"}],
                           source="filings", runner="test", now=now - 10)
    assert WD.last_noted() == 0.0
    assert server._run_chat_input("anything new?") is True
    assert seen[-1].startswith("JOURNAL: quiet\n\n[desk] since") and "AAPL: 8-K filed 2026-10-05" in seen[-1]
    assert WD.last_noted() >= round(now, 3)                                                   # marked after the turn
    led = BL.read_lines(since=now - 60)
    assert led[-1]["brain"] == "desk-note" and led[-1]["note_tokens"] > 0 and led[-1]["in"] == 0
    # nothing new: no block on the next turn, the ambient is the journal alone
    assert server._run_chat_input("and now?") is True and seen[-1] == "JOURNAL: quiet"
    # a seat room never drinks the desk note, and the desk does not move
    WE.append_observations([{"subject": "MSFT", "kind": "filing", "form": "10-Q", "file_date": "2026-10-05", "adsh": "y", "key": "y"}],
                           source="filings", runner="test", now=_time.time() + 1)
    stamp = WD.last_noted()
    state.agent.session.seat_room = "howie"
    monkeypatch.setattr("xlii.seat_room.resolve_seat_room",
                        lambda name, **k: SimpleNamespace(seat="howie", role="help", desk=None, desk_line="DESK: the folder"))
    assert server._run_chat_input("howie, a question") is True
    assert seen[-1] == "DESK: the folder" and WD.last_noted() == stamp
    state.agent.session.seat_room = ""
    # Mojo's turn dies on the provider: the paper is still on the desk next time
    boom["on"] = True
    with pytest.raises(RuntimeError, match="provider down"):
        server._run_chat_input("anything new?")
    assert "MSFT: 10-Q filed" in seen[-1] and WD.last_noted() == stamp
    boom["on"] = False
    assert server._run_chat_input("anything new?") is True
    assert "MSFT: 10-Q filed" in seen[-1] and WD.last_noted() > stamp
    # paper landing WHILE Mojo answers is on the next note: the desk is stamped at the read time
    def landing_oneshot(persona, prompt, **kw):
        seen.append(kw.get("ambient_context") or "")
        WE.append_observations([{"subject": "GOOG", "kind": "filing", "form": "8-K", "file_date": "2026-10-05", "adsh": "z", "key": "z"}],
                               source="filings", runner="test", now=_time.time() + 0.5)
        return "ok"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", landing_oneshot)
    assert server._run_chat_input("read the desk") is True and "GOOG" not in seen[-1]
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", fake_oneshot)
    assert server._run_chat_input("and now?") is True and "GOOG: 8-K filed" in seen[-1]
    # a front-door answer (a system agent took the question): Mojo never read it, the desk stays
    WE.append_observations([{"subject": "AMZN", "kind": "filing", "form": "8-K", "file_date": "2026-10-05", "adsh": "w", "key": "w"}],
                           source="filings", runner="test", now=_time.time() + 1)
    stamp = WD.last_noted()
    monkeypatch.setattr("xlii.handoff.face_front_door", lambda *a, **k: ("howie: the exact command is …", ""))
    n = len(seen)
    assert server._run_chat_input("how do I add a seat") is True and len(seen) == n and WD.last_noted() == stamp
    monkeypatch.setattr("xlii.handoff.face_front_door", lambda *a, **k: (None, ""))
    # a turn the owner stops: the model never answered, the desk stays
    def stopped_oneshot(persona, prompt, **kw):
        seen.append(kw.get("ambient_context") or "")
        server.cancel()                     # the owner's stop: this seat's turn
        assert kw["cancelled"]()
        return "(turn cancelled)"

    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", stopped_oneshot)
    assert server._run_chat_input("anything new?") is True and "AMZN" in seen[-1] and WD.last_noted() == stamp
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", fake_oneshot)
    assert server._run_chat_input("anything new?") is True and "AMZN: 8-K filed" in seen[-1] and WD.last_noted() > stamp
    # another persona's turn (a chat/<name> island, a bound persona): not Mojo, no note, no mark
    WE.append_observations([{"subject": "META", "kind": "filing", "form": "8-K", "file_date": "2026-10-05", "adsh": "v", "key": "v"}],
                           source="filings", runner="test", now=_time.time() + 2)
    stamp = WD.last_noted()
    monkeypatch.setattr("xlii.persona.talk_persona_id", lambda **kw: "sarah")
    assert server._run_chat_input("sarah, a question") is True and "[desk]" not in seen[-1] and WD.last_noted() == stamp
    monkeypatch.setattr("xlii.persona.talk_persona_id", lambda **kw: "mojo")
    assert server._run_chat_input("anything new?") is True and "META: 8-K filed" in seen[-1]
    # the spend view names the notes inside Mojo's turns
    from xlii.panes.face_config import _spend_cell

    by_brain = BL.totals(BL.read_lines(since=now - 60), "brain")
    assert by_brain["desk-note"]["notes"] >= 4 and by_brain["desk-note"]["in"] == 0
    assert _spend_cell(by_brain["desk-note"]).endswith("inside Mojo's turns") and "desk notes" in _spend_cell(by_brain["desk-note"])


def test_a_message_in_the_inbox_is_the_inbox_on_the_note_never_a_person_you_watch(root):
    """source: invariant a message in the inbox is the inbox on the note never a person you watch"""
    rows = [{"subject": "dm:bsky", "kind": "post", "channel": "dm", "author": "sample-bluesky-2.bsky.social", "key": "d1",
             "text": "secret words", "credibility": 0, "posted_at": "2026-10-06T10:00:00Z", "convo": "c1", "unread": 1},
            {"subject": "dm:bsky", "kind": "post", "channel": "dm", "author": "sample-bluesky-2.bsky.social", "key": "d2",
             "text": "more", "credibility": 2, "posted_at": "2026-10-06T10:05:00Z", "convo": "c1", "unread": 2},
            {"subject": "sample-bluesky.bsky.social", "kind": "post", "channel": "bsky", "author": "sample-bluesky", "key": "a1",
             "text": "a post", "credibility": 0, "posted_at": "2026-10-06T10:00:00Z"}]
    WE.append_observations(rows, source="bsky_dms", runner="test", now=OPEN + 10)
    block = WD.desk_note(_cfg(), now=OPEN + 100)
    lines = block.splitlines()
    assert "1 new in your inbox" in lines[0] and "1 person you watch posted" in lines[0]
    assert "  sample-bluesky-2.bsky.social wrote you (dm ×2, 1 laced)" in lines and "  sample-bluesky.bsky.social posted 1 (bsky)" in lines
    assert "secret words" not in block and "dm:bsky posted" not in block

