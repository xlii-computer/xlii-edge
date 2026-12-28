"""The house map (proposals/house-map.md M0–M1): a code-built map of the
seats, tasks and cards, compact in Mojo's prompt and read in full by
``house_map``."""

from __future__ import annotations

import os

import pytest

from tests.helpers import make_agent, make_tool_ctx, script_iterations
from tests.test_chat_safe_repl import _capture_schemas, _names
from tests.test_seat_run import _roster
from xlii import house_map as H


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    H._CACHE.clear()
    _roster({"scribe": {"cap": "worker", "hire": "read", "brain": "pool"}})
    yield tmp_path
    H._CACHE.clear()


def test_the_map_says_what_yt_study_does_step_by_step(house):
    """source: live 2026-11-03 Mojo turns 0142–0143: asked twice to explain yt-study, Mojo had a cut description and guessed that gemini-sandbox "builds the study" — scribe writes it and a quiz; the Gemini check is the owner's yes and paid"""
    m = H.build()
    found, text = H.entry(m, "task", "yt-study")
    assert found
    assert "seat scribe is asked: Write a study of the YouTube video" in text
    assert "paths: study/{{name}}/study.md" in text and "paths: study/{{name}}/quiz.md" in text
    assert "~/.xlii/agents/scribe/study/{{name}}" in text
    lines = text.splitlines()
    ask = next(i for i, ln in enumerate(lines) if "asks you: Check the claims" in ln)
    paid = next(i for i, ln in enumerate(lines) if "gemini-sandbox ground — paid, on your key" in ln)
    assert ask < paid                                       # the owner says yes before anything spends
    yt = next(t for t in m.tasks if t.name == "yt-study")
    assert yt.seats() == ["scribe"] and yt.cards() == ["yt-dlp", "gemini-sandbox"]
    flow = ("yt-study — A YouTube video turned into a cited study in scribe's own area (yt-dlp info → yt-dlp "
            "transcript → scribe → you → scribe → gemini-sandbox ground ($) → scribe → you → shell)")
    assert flow in H.tasks_line(m)


def test_an_unchanged_house_renders_byte_identical_and_a_change_moves_the_digest(house):
    """source: owner 2026-11-03 "each start and/or each same change then it adjusts a first system prompt" — the prompt moves only when the house does"""
    a, b = H.build(), H.build()
    assert H.digest(a) == H.digest(b) and H.compact(a) == H.compact(b) and H.tasks_line(a) == H.tasks_line(b)
    _roster({"scribe": {"cap": "worker", "hire": "read", "brain": "pool"},
             "iris": {"cap": "worker", "hire": "read", "brain": "pool"}})
    c = H.build()
    assert H.digest(c) != H.digest(a) and "iris" in H.compact(c)
    xli = house / "desk" / ".xlii"
    (xli / "tasks").mkdir(parents=True)
    (xli / "tasks" / "my-notes.toml").write_text('name = "my-notes"\ndescription = "Sum up my notes"\n\n'
                                                '[[step]]\nseat = "scribe"\nask = "Sum up the notes."\n')
    d = H.build(xli)
    assert H.digest(d) != H.digest(c)
    desk = next(t for t in d.tasks if t.name == "my-notes")
    assert desk.origin == "desk" and desk.seats() == ["scribe"]
    assert "my-notes/1" in next(x for x in d.seats if x.name == "scribe").steps      # no step id: its place


def test_a_turn_reuses_the_map_until_a_file_it_reads_changes(house):
    """source: invariant the map is rebuilt when a file it reads changes, never per turn"""
    first = H.current()
    assert H.current() is first
    page = H.map_dir() / "map.md"
    assert page.is_file() and "task yt-study (stock)" in page.read_text()      # the owner's page follows
    from xlii.roster import roster_path

    p = roster_path()
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert H.current() is not first


def test_the_read_answers_the_entry_and_names_the_right_kind_on_a_miss(house):
    """source: spec proposals/house-map.md (M1: the full entry is one tool call away)"""
    from xlii.tool_handlers.house_map import t_house_map

    ctx = make_tool_ctx(house)
    ok = t_house_map(ctx, {"kind": "task", "name": "yt-study"})
    assert not ok.is_error and "steps, in order:" in ok.content
    miss = t_house_map(ctx, {"kind": "card", "name": "yt-study"})
    assert miss.is_error and "yt-study is a task: house_map kind=task name=yt-study" in miss.content
    bad = t_house_map(ctx, {"kind": "plugin", "name": "x"})
    assert bad.is_error and "kind (seat | task | card)" in bad.content


def test_plugin_get_on_a_task_points_at_the_map(house):
    """source: live 2026-11-03 Mojo turn 0143: plugin_get name="yt-study" → error, then a guess"""
    from xlii.tool_handlers.plugins import t_plugin_get

    ctx = make_tool_ctx(house)
    ctx.subscribed_plugins = []
    got = t_plugin_get(ctx, {"name": "yt-study"})
    assert not got.is_error and "house_map kind=task name=yt-study" in got.content
    assert t_plugin_get(ctx, {"name": "no-such-thing"}).is_error


def test_mojo_holds_the_read_and_its_turn_runs_it(house):
    """source: spec proposals/house-map.md (M1 gate: asked to explain yt-study, Mojo calls house_map task yt-study)"""
    agent = make_agent(house)
    agent.session.conversational = True
    captured = _capture_schemas(agent)
    agent.run_turn("hello")
    assert "house_map" in _names(captured)
    assert "[HOUSE MAP] tasks: " in agent.history[0]["content"]
    agent = make_agent(house)
    agent.session.conversational = True
    script_iterations(agent, ("reading", [("house_map", {"kind": "task", "name": "yt-study"})]), ("done", None))
    agent.run_turn("can you explain the yt-study task to me?")
    tool_msgs = [m for m in agent.history if m.get("role") == "tool"]
    assert tool_msgs and "seat scribe is asked: Write a quiz" in str(tool_msgs[-1].get("content"))


def test_a_card_entry_says_what_the_card_does_and_the_param_names_it_takes(house):
    """source: live 2026-11-18 Mojo turn 0153: a public X reply said mugshots tags reference photos, and its line read `/play x reply tweet_id=…` — the entry held only action ids"""
    seats = [H.SeatEntry(name="iris", what="", brain="pool", hire="read", flags=[], cards=["mugshots"], skills=[], steps=[]),
             H.SeatEntry(name="courier", what="", brain="pool", hire="read", flags=[], cards=["x"], skills=[], steps=[])]
    m = H.HouseMap(seats=seats, cards=H._cards(seats))
    found, mug = H.entry(m, "card", "mugshots")
    assert found and "what it does (the card's own words): Seat faces from mugshots.bot" in mug
    assert "- lineup — The 100 subjects a name rolls" in mug and "params: name (required), pack=bots" in mug
    _found, x = H.entry(m, "card", "x")
    assert "- reply — Post ONE reply" in x and "params: to (required), text (required)" in x
    assert "X_CLIENT_SECRET" not in x                   # a secret param is never one a brain types


def test_mojos_read_rule_and_every_seats_house_block_say_read_before_describe(house):
    """source: owner 2026-11-18 "i say read before describe" """
    from xlii.opening_shop import opening_shop

    assert "never what its name suggests" in H.READ_RULE and "param names" in H.READ_RULE
    block = opening_shop("scribe")
    assert H.SEAT_READ_RULE in block and block.rstrip().endswith("[/house]")


def test_a_seat_holds_the_house_map_and_its_turn_runs_it(house):
    """source: live 2026-11-18 courier ticket ab04a426: asked about a mention, it took mugshots for a typo of "messages" — no seat palette held house_map"""
    from xlii.seat_run import seat_run_schemas

    assert "house_map" in {s["function"]["name"] for s in seat_run_schemas("read")}
    agent = make_agent(house)
    s = agent.session
    s.conversational, s.seat_star, s.seat_name, s.hire = True, True, "scribe", "read"
    script_iterations(agent, ("reading", [("house_map", {"kind": "task", "name": "yt-study"})]), ("done", None))
    agent.run_turn("what does yt-study do?")
    tool_msgs = [m for m in agent.history if m.get("role") == "tool"]
    assert tool_msgs and "steps, in order:" in str(tool_msgs[-1].get("content"))
