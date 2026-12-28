"""Seat runs finish what they start (owner, 2026-10-26: dj said what it would
do next and stopped, twice; a second ask became a second run; a saved
setlist held folders the station cannot play)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from tests.test_seat_run import _cfg, _roster, _ticket
from xlii.job_board import JobBoard
from xlii.seat_run import announces_more, note_running_seat, post_house_seat, run_seat_ticket

@pytest.fixture
def seat_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


DJ_STOPS = ("No hip hop or rock setlist yet — only Sunday and Alabama 3. I'll look through the library "
            "and the station.")
DJ_STOPS_2 = "Folder entries won't play as tracks. I'll rebuild both lists from the files themselves."


def _scripted(replies, seen):
    replies = list(replies)

    def oneshot(persona, task, **kw):
        seen.append(task)
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        if kw.get("on_agent") is not None:
            kw["on_agent"](agent)
        seen_sessions.append(agent.session)
        return replies.pop(0) if replies else "done."

    seen_sessions: list = []
    oneshot.sessions = seen_sessions
    return oneshot


def _setup(tmp_path):
    _roster({"dj": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="dj", task="build two playlists, then start the radio")
    board.post(ticket)
    return cfg, board, ticket


def test_a_reply_that_announces_more_is_told_apart_from_a_finished_one():
    """source: live dj's two stopping replies, 2026-10-26 (tickets 144f1798, 4955f287), against replies that finished or ask"""
    assert announces_more(DJ_STOPS) and announces_more(DJ_STOPS_2)
    assert announces_more("Got the list. Let me start the station now.")
    for done in ("Radio on — rock and roll, 28 tracks · tune in at http://box:8740/",
                 "Both lists saved; the station is playing hip hop.",
                 "Done. Want me to start the hip hop list next?", ""):
        assert not announces_more(done), done


def test_an_offer_that_waits_on_the_owner_is_a_finished_reply():
    """source: live 2026-12-12 23:50 and 2026-12-13 01:12 (scribe and turner each answered a hello with an offer — "Tell me what to write … and I'll do it and report exactly what file I kept and where.", "State the machine/control and the macro or program question, and I'll pull the shelf pages before answering." — were told to continue twice, and the run was filed "stopped before finishing, after 3 tries")"""
    for waits in ("I'm the scribe. Tell me what to write (a topic, an outline to extend, numbers to turn into a study) "
                  "and I'll do it and report exactly what file I kept and where.",
                  "No action taken, none due. State the machine/control and the macro or program question, and I'll "
                  "pull the shelf pages before answering.",
                  "If you send the program, I will read it against the manual.",
                  "I'll look it up once you name the control.",
                  "Please give me the setlist's name and then I'll start it."):
        assert not announces_more(waits), waits
    for pending in ("Got the list. Let me start the station now.", "I'll rebuild both lists and start the radio.",
                    "The first half is written. Next, I'll add the tool table.",
                    "You asked for both, and I'll do the second one now."):
        assert announces_more(pending), pending


def test_a_question_or_choice_prompt_to_the_owner_ends_the_turn(seat_env, tmp_path):
    """source: live 2026-12-15 speak-easy #54 (atlas listed two matches and ended "Say which, and I'll give the route." — the continue nudge fired on it and sent a second muddled turn; any reply asking the owner something must end the turn while real mid-task stops still nudge)"""
    atlas_reply = (
        'More than one place fits "sample":\n'
        "- Sample Street (road)\n"
        "- Sample Park (park)\n"
        "Say which, and I'll give the route."
    )
    for asks_owner in (
        atlas_reply,
        "Two matches — say which, and I'll give the route.",
        "Two matches: pick one, and I'll give the route.",
        "**Say which**, and I'll give the route.",
        "Which one do you mean — Sample Street or Sample Park? I'll give the route from there.",
        "Which one did you want?\n- Sample Street\n- Sample Park\nI'll calculate the route right away.",
        "Share your current location or name a place to start from. I'll give the route.",
        "Pick one of those two. I'll route it.",
        "Which one did you mean? Let me know.",
        "Just let me know which one.",
        "Confirm which one and I'll run it.",
        "Reply with the town, and I'll give the route.",
        "I'll wait for your reply.",
        "I'll hold off until you say which.",
        "I'll give the route for whichever you pick.",
        "I need your location first, then I'll route it.",
    ):
        assert not announces_more(asks_owner), asks_owner

    # Replies that genuinely stopped mid-task still trigger the nudge.
    for still_pending in (
        "Found two tracks:\n- Track A\n- Track B\nI'll build the playlist now.",
        "Checked http://box:8740/status?full=1. I'll start the station next.",
        'You asked "where is the list?" I\'ll search the desk now.',
        "State is clean. I'll run the build next.",
        "I'll say which route is faster after checking.",
    ):
        assert announces_more(still_pending), still_pending

    # End-to-end: atlas's choice reply completes in one turn with no Continue nudge.
    _roster({"atlas": {"cap": "worker", "hire": "read", "brain": "pool"}})
    cfg = _cfg(tmp_path)
    board = JobBoard(tmp_path / "board-atlas")
    board.ensure()
    ticket = _ticket(assignee="atlas", task="route to the cafe from 123 sample")
    board.post(ticket)
    seen: list = []
    result = run_seat_ticket(ticket, cfg, board=board, oneshot=_scripted([atlas_reply], seen))
    assert result.status == "done" and len(seen) == 1
    assert "Say which, and I'll give the route." in result.text


def test_the_seats_own_next_steps_are_not_taken_for_an_ask_of_the_owner():
    """source: spec speak-easy #54 (dispatch, 2026-12-15 17:39 CST: "keep the test for the case the nudge was made for"): a seat that stops on its own next steps, said as a list or after "just" or "first", is asked to go on; the same verbs said to the owner still end the turn"""
    for own_steps in (
        "I'll check the config, confirm the port, and restart the scan.",
        "Let me pull the pages, pick the relevant ones, and summarise.",
        "I'll look it up, send the result to scribe, and file the note.",
        "I'm going to read the three files, describe the differences, and propose a fix.",
        "I'll open the ledger, name the three biggest entries, and add them up.",
        "I'll just confirm that the service is up.",
        "Let me first confirm the path, then I'll run it.",
        "Let me just paste the output here.",
        "I'll check the config, confirm the port, and restart the scan. Then I'll report back.",
        "I'll read the setlist first, pick the opener, and start the station.",
        "I'll read the page first, share the summary with scribe, then file it.",
    ):
        assert announces_more(own_steps), own_steps
    for asks_owner in (
        "Say which, and I'll give the route.",
        "Confirm the port, and I'll restart the scan.",
        "I'll give the route, just say which.",
        "I'll route it — just say which.",
        "I'll run it; please confirm the path first.",
        "Two matches: pick one, and I'll give the route.",
        "Just let me know which one.",
        "Okay, confirm the port, and I'll restart the scan.",
        "I'll run it, but first, confirm the path.",
        "I'll set it up, but first, pick one of the two lists, and say which town.",
        "I'll look at it first, tell me if that is wrong.",
    ):
        assert not announces_more(asks_owner), asks_owner


def test_a_reply_that_ends_on_the_list_of_what_it_will_do_is_asked_to_go_on():
    """source: spec speak-easy #54 (dispatch, 2026-12-15 17:39 CST: "keep the test for the case the nudge was made for"): the lines of a reply are kept apart so a list above a closing ask is not glued onto it; a reply that ends on the list, or the command, it said it would do is still asked to go on"""
    for stopped_on_its_list in (
        "I'll do the following:\n- read the file\n- run the tests",
        "Let me check three things:\n\n- the config\n- the port\n- the log",
        "Here is the plan. I'll:\n1. check the config\n2. restart the scan",
        "I'll run this next:\n```\nmake test\n```",
        "Status:\n- config checked\n- I'll restart the scan next",
    ):
        assert announces_more(stopped_on_its_list), stopped_on_its_list
    for finished_or_asks in (
        "Here are the two tracks:\n- Track A\n- Track B",
        "Pick one:\n- Sample Street\n- Sample Park",
        "Pick one, and I'll route it:\n- Sample Street\n- Sample Park",
        "Let me know which of these you want:\n- Sample Street\n- Sample Park",
        'More than one place fits "sample":\n- Sample Street (road)\n- Sample Park (park)\nSay which, and I\'ll give the route.',
        "The command was:\n```\nmake test\n```",
    ):
        assert not announces_more(finished_or_asks), finished_or_asks


def test_waiting_on_a_thing_is_the_seats_own_step_and_waiting_on_the_owner_ends_the_turn():
    """source: spec speak-easy #54 (dispatch, 2026-12-15 17:39 CST: "keep the test for the case the nudge was made for"): "I'll wait for your reply" waits on the owner; "I'll wait for the scan to finish" and "I'll pause the station" are what the seat said it would do next"""
    for own_step in (
        "I'll pause the station and reload the list.",
        "I'll wait for the scan to finish, then report the count.",
        "I'll wait until the build is done and then run the tests.",
        "I'll wait for it to finish, then send the count.",
        "I will pause the stream, swap the list, and start it again.",
        # the owner's word is already given, or the wait is on a thing: the seat's own next step
        "Based on your go-ahead, I'll restart the scan now.",
        "Per your go-ahead, I'll restart the scan now.",
        "Thanks for your reply. I'll restart it now.",
        "Waiting on the scan; then I'll report the count.",
    ):
        assert announces_more(own_step), own_step
    for waits_on_owner in (
        "I'll wait for your reply.",
        "I'll wait.",
        "I'll wait for a reply.",
        "I'll wait for the go-ahead.",
        "I'll pause here until you're ready.",
        "I'll hold off on the restart.",
        "I'll hold off until you say which.",
        "I'll stand by.",
        "I'll wait for the owner's go-ahead.",
        "I'll wait for the owner to confirm, then restart it.",
        "I'll wait until the user answers.",
        # "your go-ahead" and "your word" name the owner as "the owner's go-ahead" does (xlii-desk on #54, 2026-12-15 22:05 CST)
        "Waiting on your go-ahead; then I'll restart the scan.",
        "Ready when you are. I'll start the set on your word.",
        "I'll start the set on your word.",
        "Ready when you are. I'll start the set.",
        "Waiting for the owner's go-ahead, then I'll restart it.",
        "I'll restart the scan on your signal.",
    ):
        assert not announces_more(waits_on_owner), waits_on_owner


def test_a_question_the_seat_asks_itself_and_answers_with_its_own_next_step_is_asked_to_go_on():
    """source: spec speak-easy #54 (xlii-desk, 2026-12-15 22:05 CST: "an ask ends the turn only when it is the reply's last sentence, or introduces a closing list"; "When the seat's own step comes after the question, the step decides")"""
    for stopped_plan in (
        "Why is it failing? Let me look at the logs.",
        "Is the station up? I'll check.",
        "The build failed. What changed? I'll diff the two trees next.",
        "You asked whether the port is open? I'll check now.",
        "What changed?\n- the port\n- the config\nI'll diff the two next.",
    ):
        assert announces_more(stopped_plan), stopped_plan
    for ends_the_turn in (
        "The build failed. Why is it failing?",                          # the question is the last sentence
        "I'll look at the logs. Is the station meant to be up?",
        "I'll restart it now, okay?",                                    # … even when it holds the seat's own "I'll"
        "What could it be?\n- the port\n- the config",                    # the question introduces the closing list
        "I'll check these two, right?\n- the port\n- the config",
        "Should I restart it? I'll wait for your word.",                 # the step after it waits on the owner
        "Is the port open? Tell me, and I'll go on.",                    # the step after it asks the owner
        # put to the owner: the seat's "I'll" after it is what it will do with the answer
        "Which one do you mean, the street or the park? I'll give the route from there.",
        "Do you want the short way or the fast way? I'll give the route for the one you pick.",
        "Which of these two?\n- Sample Street\n- Sample Park\nI'll calculate the route right away.",
        "Should I restart the station? I'll do it right away.",
        "Want me to restart it? I'll do it now.",
    ):
        assert not announces_more(ends_the_turn), ends_the_turn


def test_a_seat_that_stops_on_an_announcement_is_asked_to_go_on(seat_env, tmp_path):
    """source: owner 2026-10-26 "yes" — a seat run that ends on what it will do next is asked to continue, bounded, and is filed done only when it finishes"""
    cfg, board, ticket = _setup(tmp_path)
    seen: list = []
    result = run_seat_ticket(ticket, cfg, board=board,
                             oneshot=_scripted([DJ_STOPS, "Radio on — hip hop, 41 tracks."], seen))
    assert result.status == "done" and "Radio on" in result.text
    assert len(seen) == 2 and seen[1].startswith("Continue: you stopped after saying what you would do next")
    assert ticket.task in seen[1]


def test_a_seat_that_keeps_stopping_is_filed_as_not_finished(seat_env, tmp_path):
    """source: owner 2026-10-26 (both dj tickets were filed done with half the work) — after the bounded continues, the ticket says it stopped before finishing"""
    cfg, board, ticket = _setup(tmp_path)
    seen: list = []
    result = run_seat_ticket(ticket, cfg, board=board, oneshot=_scripted([DJ_STOPS, DJ_STOPS_2, DJ_STOPS_2], seen))
    assert result.status == "error" and len(seen) == 3
    assert result.reason.startswith("stopped before finishing, after 3 tries:") and "rebuild both lists" in result.reason


def test_a_second_ask_joins_the_running_seat_instead_of_a_second_run(seat_env, tmp_path):
    """source: owner 2026-10-26 — "have it start with this hip hop.." became a second dj run beside the first; an ask for a working seat joins its run as a note"""
    cfg, board, ticket = _setup(tmp_path)
    inside = threading.Event()
    release = threading.Event()
    seen: list = []

    def slow(persona, task, **kw):
        seen.append(task)
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        slow.session = agent.session
        if len(seen) == 1:
            inside.set()
            release.wait(5)
        return "Radio on — hip hop."

    worker = threading.Thread(target=run_seat_ticket, args=(ticket, cfg), kwargs={"board": board, "oneshot": slow})
    worker.start()
    assert inside.wait(5)
    joined, how = post_house_seat("dj", "start with the hip hop list", cfg, board=board, wait=False,
                                  join_running=True)
    assert how == "noted" and joined.id == ticket.id
    assert slow.session.btw_inbox == ["start with the hip hop list"]           # drained at its next tool step
    release.set()
    worker.join(5)
    assert note_running_seat("dj", "later") == ""                             # the run ended: new runs again
    fresh, _ = post_house_seat("dj", "a new ask", cfg, board=board, wait=False, join_running=True,
                               oneshot=lambda *a, **k: "ok")
    assert fresh.id != ticket.id


def test_a_note_that_arrives_after_the_last_tool_step_gets_one_more_pass(seat_env, tmp_path):
    """source: invariant an ask that joined a running seat after its last tool step is answered in one more pass, never dropped"""
    cfg, board, ticket = _setup(tmp_path)
    seen: list = []

    def late(persona, task, **kw):
        seen.append(task)
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        if len(seen) == 1:
            note_running_seat("dj", "switch to rock and roll")                # lands after the turn's last tool
        return "Radio on."

    result = run_seat_ticket(ticket, cfg, board=board, oneshot=late)
    assert result.status == "done" and len(seen) == 2
    assert seen[1].startswith("The owner added while you worked:\n- switch to rock and roll")


def test_a_saved_setlist_holds_playable_tracks_only(tmp_path):
    """source: live dj's rock-and-roll.m3u, 2026-10-26: 36 entries, 8 of them folders the station skips — a folder becomes its tracks; a track on an offline share stays; a non-audio entry or an unreadable folder is left out"""
    from xlii.instrument_run import _format_saved

    album = tmp_path / "Chuck Berry"
    (album / "Cd 2").mkdir(parents=True)
    for name in ("[02] Maybellene.mp3", "[01] Roll Over Beethoven.mp3", "cover.jpg"):
        (album / name).write_bytes(b"x")
    (album / "Cd 2" / "[09] Promised Land.mp3").write_bytes(b"x")
    single = tmp_path / "Johnny B. Goode.flac"
    single.write_bytes(b"x")
    text, n = _format_saved([{"filename": str(single), "title": "Johnny B. Goode"},
                             {"filename": str(album)},
                             {"filename": str(tmp_path / "offline share" / "gone.mp3")},
                             {"filename": str(tmp_path / "offline share" / "Some Album")},
                             {"filename": str(album / "cover.jpg")},
                             {"filename": "https://radio.example/stream"}], "m3u")
    lines = text.splitlines()
    assert lines[:3] == ["#EXTM3U", "#EXTINF:-1,Johnny B. Goode", str(single)]
    assert lines[3:6] == [str(album / "[01] Roll Over Beethoven.mp3"), str(album / "[02] Maybellene.mp3"),
                          str(album / "Cd 2" / "[09] Promised Land.mp3")]
    assert lines[6] == str(tmp_path / "offline share" / "gone.mp3")           # the NAS may be asleep
    assert "Some Album" not in text and "cover.jpg" not in text and lines[-1] == "https://radio.example/stream"
    assert n == 6


def test_a_dropped_request_names_where_dj_got_to(monkeypatch):
    """source: live 2026-10-26 station.log ("dj took over 150 s — the request was dropped", twice, from the owner's phone at the laundromat) — the limit is longer, and a drop says how far dj got"""
    import subprocess

    from xlii import radio

    assert radio.ASK_TIMEOUT_S >= 300

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"], output="",
                                        stderr="tool radio_find\ntool radio_find\ntool radio_play\n")

    line = radio.ask_dj_process("play some hip hop now", "Sample Phone", runner=slow)
    assert line == "dj took over 6 minutes — the request was dropped (it got as far as: radio_find, radio_find, radio_play)"

    def silent(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"], output="", stderr=None)

    assert radio.ask_dj_process("x", "phone", runner=silent).endswith("(before its first tool)")
    many = "".join(f"tool t{i}\n" for i in range(9))
    assert radio.tool_trail(many.encode()) == "3 more, then t3, t4, t5, t6, t7, t8"


def test_seat_run_json_leaves_a_tool_trail_on_stderr_and_one_json_line_on_stdout(seat_env, tmp_path, capsys):
    """source: invariant xlii seat run --json writes each tool it starts to stderr as `tool <name>` while stdout stays the one JSON line a caller reads"""
    import json

    from xlii.job_steps import parse_seat_answer
    from xlii.seat_run import run_seat_json

    cfg, board, _ticket_ = _setup(tmp_path)

    def oneshot(persona, task, **kw):
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        agent.session.on_tool_start("radio_find")
        agent.session.on_tool_start("radio_play")
        return "Gang Starr on — Moment of Truth."

    out = run_seat_json("dj", "play some gang starr", cfg, oneshot=oneshot, board=board)
    err = capsys.readouterr().err
    assert out["status"] == "done" and out["reply"] == "Gang Starr on — Moment of Truth."
    assert "tool radio_find\ntool radio_play\n" in err
    ans = parse_seat_answer("dj", "", err + "Traceback …\nRuntimeError: boom\n", 1)
    assert ans.detail.endswith("RuntimeError: boom")                           # the tail skips the trail
    ans = parse_seat_answer("dj", json.dumps(out), err, 0)
    assert ans.ok and ans.reply == out["reply"]
