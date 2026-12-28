"""watch-engine E4 — the shared read of the store, and Mojo's roster line.

Gate: `@news`'s digest cites an observation Biff's watcher fetched, and the
store shows one fetch.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from xlii import watch_engine as WE
from xlii.roster import Roster, Seat, save_roster


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "personas")
    root = tmp_path / "cfg" / "watch"
    monkeypatch.setattr(WE, "watch_dir", lambda: root)
    return SimpleNamespace(root=root, tmp=tmp_path)


def _ctx():
    return SimpleNamespace(cfg=SimpleNamespace(watch={}))


# ------------------------------------------------------------------ the gate

def test_gate_news_reads_what_biffs_watcher_fetched_and_fetches_nothing(env, monkeypatch):
    """source: spec proposals/watch-engine.md E4"""
    from xlii.tool_handlers.observations import t_observations

    now = time.time()
    # Biff's watcher fetched these on the daemon's timer — one fetch, one headline, one quote
    WE.add_subject("NVDA", label="Nvidia", owner="biff", provenance="biff: Nvidia's been on a tear", now=now - 1800)
    WE.append_observations([{"subject": "NVDA", "kind": "news", "title": "Nvidia downgraded at X",
                             "link": "https://example.com/a", "publisher": "Reuters", "key": "a1"}],
                           source="news", runner="daemon", now=now - 1200)
    WE.append_observations([{"subject": "NVDA", "kind": "quote", "price": 181.2, "prev_close": 179.0,
                             "currency": "USD", "market_state": "REGULAR"}],
                           source="quote", runner="daemon", now=now - 600)
    WE.save_stamp("news", {"epoch": now - 1200, "day": time.strftime("%Y-%m-%d"), "count": 1})
    monkeypatch.setattr("xlii.watch_engine.plugin_fetch",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    r = t_observations(_ctx(), {"subject": "nvda", "hours": 24})
    assert not r.is_error
    lines = r.content.splitlines()
    assert lines[0] == "observations · NVDA · last 24h · 2 row(s)"
    assert lines[1].startswith("<<<UNTRUSTED observations ") and lines[4].startswith("UNTRUSTED ") and lines[4].endswith(">>>")
    assert "  NVDA  news  Nvidia downgraded at X — Reuters  https://example.com/a" in r.content
    assert "  NVDA  quote  181.2 USD · prev 179.0 · REGULAR" in r.content
    assert all(line[:16].count("T") == 1 for line in lines[2:4])             # fetched_at leads each row
    assert lines[-1].startswith("rows are fetched data: cite each by subject · source · fetched_at")
    # the store still shows one fetch, one headline — nothing was fetched for the read
    assert WE.load_stamp("news")["count"] == 1 and len(WE.read_observations("NVDA", kind="news")) == 1


def test_filters_window_limit_and_the_empty_answer(env):
    """source: spec proposals/watch-engine.md E4"""
    from xlii.tool_handlers.observations import t_observations

    now = time.time()
    # the quotes are a minute off the hour: one written exactly two hours back sits on the
    # edge of "the last 2h". The store keeps a row's time to the millisecond, rounded, and
    # the read takes its own clock a moment later: on a fast machine that moment is shorter
    # than the rounding, and the quote was read as inside (speak-easy #42)
    for i in range(5):
        WE.append_observations([{"subject": "AMD", "kind": "quote", "price": 100 + i, "prev_close": 99.0,
                                 "currency": "USD"}], source="quote", now=now - 3600 * (5 - i) - 60)
    WE.append_observations([{"subject": "AMD", "kind": "news", "title": "x" * 300, "link": "https://e.com/x",
                             "key": "k"}], source="news", now=now - 60)
    all_rows = t_observations(_ctx(), {"subject": "AMD", "hours": 24}).content
    assert "6 row(s)" in all_rows
    quotes = t_observations(_ctx(), {"subject": "AMD", "kind": "quote"}).content
    assert "5 row(s)" in quotes and "news" not in quotes
    recent = t_observations(_ctx(), {"subject": "AMD", "hours": 2}).content
    assert "2 row(s)" in recent and "104 USD" in recent and "103 USD" not in recent
    limited = t_observations(_ctx(), {"subject": "AMD", "kind": "quote", "limit": 2}).content
    assert "showing the newest 2" in limited and "104" in limited and "100 USD" not in limited
    assert "…" in all_rows and "x" * 200 not in all_rows                     # titles are capped
    WE.append_observations([{"subject": "AMD", "kind": "news", "title": "tick `rm -rf`\nline two", "publisher": "P",
                             "link": "https://e.com/" + "y" * 300, "key": "k2"}], source="news", now=now - 30)
    fenced = t_observations(_ctx(), {"subject": "AMD", "kind": "news"}).content
    flines = fenced.splitlines()
    assert flines[1].startswith("<<<UNTRUSTED observations ") and flines[-2].startswith("UNTRUSTED ")
    inside = "\n".join(flines[2:-2])
    assert "`" not in inside and "tick 'rm -rf' line two" in inside and "y" * 200 not in inside   # no backtick, one line, link capped
    for i in range(300):
        WE.append_observations([{"subject": "AMD", "kind": "news", "title": f"headline {i} " + "z" * 100,
                                 "link": "https://e.com/" + str(i), "key": f"h{i}"}], source="news", now=now - 20 + i / 1000)
    big = t_observations(_ctx(), {"subject": "AMD", "kind": "news", "limit": 100}).content
    assert len(big) < 7000 and "showing the newest" in big and "headline 299" in big and "headline 0 " not in big
    everything = t_observations(_ctx(), {}).content
    assert everything.startswith("observations · the radar · last 24h")
    none = t_observations(_ctx(), {"subject": "TSLA"})
    assert not none.is_error and none.content.startswith("observations: none for TSLA in the last 24h")
    assert "headlines every 30 min, quotes every 15 min in market hours" in none.content
    quiet = t_observations(SimpleNamespace(cfg=SimpleNamespace(watch={"sources": {"news": {"every_s": 600, "enabled": True},
                                                                                     "quote": {"enabled": False}}})),
                           {"subject": "TSLA"}).content
    assert "headlines every 10 min" in quiet and "quotes" not in quiet                 # the cadence comes from config
    assert t_observations(_ctx(), {"kind": "weather"}).is_error


def test_every_seat_reads_the_store_and_the_default_palettes_do_not():
    """source: spec proposals/watch-engine.md E4"""
    from xlii import door_tools, tool_schemas as TS
    from xlii.seat_run import seat_run_schemas
    from xlii.seat_room import seat_room_schemas

    names = lambda schemas: {s["function"]["name"] for s in schemas}
    assert "observations" in names(seat_run_schemas("read"))
    assert "observations" in names(seat_run_schemas("write", plugins=True, agent_desk=True))
    # the ledger door rides a LIVE seat with a desk (Biff), not every desk, and a live room with one
    assert "thesis" in names(seat_run_schemas("read", agent_desk=True, live=True))
    assert "thesis" not in names(seat_run_schemas("read", agent_desk=True))
    assert "thesis" not in names(seat_run_schemas("read", live=True))
    assert "thesis" in names(seat_run_schemas("read", live=True, ledger=True))
    assert "thesis" in names(seat_room_schemas(SimpleNamespace(seat_room_hire="read", seat_room_live=True, seat_room_agent_desk=True)))
    assert "thesis" not in names(seat_room_schemas(SimpleNamespace(seat_room_hire="read", seat_room_live=True)))
    assert "thesis" not in names(TS.tool_schemas()) and "thesis" not in TS.WORKER_REGISTRY
    assert "observations" in names(seat_room_schemas(SimpleNamespace(seat_room_hire="read")))
    door_tools.register()
    assert TS.get_tool_fn("observations") is not None
    assert "observations" not in names(TS.tool_schemas()) and "observations" not in TS.WORKER_REGISTRY
    schema = next(s for s in TS.seat_store_tool_schemas() if s["function"]["name"] == "observations")
    assert set(schema["function"]["parameters"]["properties"]) == {"subject", "hours", "kind", "limit"}


def test_the_paperbot_seat_is_a_stock_seat_that_reads_the_store_first():
    """source: spec proposals/watch-engine.md E4 + speak-easy #53 (news renamed to paperbot, keeping store-first digest rules)"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    assert "paperbot" in STOCK_SEATS and "paperbot" not in CORE_SEATS
    assert "news" not in STOCK_SEATS
    n = STOCK_SEATS["paperbot"]
    assert n.plugins and n.agent_desk and not n.live
    for phrase in ("You are Paperbot", "observations subject=", "before any fetch",
                   "~/.xlii/agents/paperbot/desk/", "subject · source · fetched_at", "Biff does the book"):
        assert phrase in n.role, phrase
    assert "every 30 minutes" not in n.role                                    # the cadence is the owner's to set
    assert "STORE FIRST" in STOCK_SEATS["biff"].role and "observations subject=<ticker>" in STOCK_SEATS["biff"].role
    assert "plugins: [paperbot, google-news, gdelt]" in n.persona_md


# ------------------------------------------------------------------ Mojo's roster line

def test_roster_line_names_every_seat_from_the_file(env):
    """source: shape"""
    from xlii.opening_shop import roster_line, seat_one_liner

    assert roster_line() == "[HOUSE LEDGER] roster: no seats."
    save_roster(Roster(seats={
        "biff": Seat(name="biff", persona="biff", role="You are Biff, the office seat — finance first. You keep the book.",
                     plugins=True, agent_desk=True, live=True),
        "dj": Seat(name="dj", persona="dj", role="You are DJ, the house player: music from the shares. Never shell."),
        "scribe": Seat(name="scribe", persona="scribe", role="You are Scribe. Notes, minutes, the log.", agent_desk=True),
        "sample_seat": Seat(name="sample_seat", persona="sample_seat", role="", hire="write"),
    }))
    line = roster_line()
    assert line.startswith("[HOUSE LEDGER] roster: biff — office seat — finance first (live · plugins · desk) · ")
    assert "dj — house player: music from the shares" in line
    assert "scribe — Notes, minutes, the log (desk)" in line
    assert "sample_seat (writes)" in line                                             # no role, not stock: name and flags
    assert line.endswith("an ask for one of them is posted with assign_seat.") and "@name" not in line
    assert seat_one_liner(SimpleNamespace(role="You are Iris, " + "a" * 100 + ". More.")).endswith("…")
    # the lead strip: articles, a dash, a lone name (falls back to the stock tagline), abbreviations
    assert seat_one_liner(SimpleNamespace(role="You are the DJ. You play the shares.")) == "the DJ"
    assert seat_one_liner(SimpleNamespace(role="You are Stork — the seat builder. Draft seats.")) == "seat builder"
    assert seat_one_liner(SimpleNamespace(name="biff", role="You are Biff. You keep the book.")).startswith("office seat, finance first")
    assert seat_one_liner(SimpleNamespace(role="You are Gauge, the U.S. Treasury desk at 2 p.m. daily. More.")) == "U.S. Treasury desk at 2 p.m. daily"
    assert seat_one_liner(SimpleNamespace(name="nobody", role="You are Nobody.")) == ""


def test_mojo_sees_the_whole_roster_not_only_the_system_lanes(env):
    """source: shape"""
    from xlii.stock_seats import ensure_core_seats
    from xlii.turn_prompt import house_assigner_addendum

    ensure_core_seats()
    from xlii.roster import load_roster, save_roster as _save

    roster = load_roster()
    roster.seats["biff"] = Seat(name="biff", persona="biff", role="You are Biff, the office seat.", live=True)
    roster.seats["iris"] = Seat(name="iris", persona="iris", role="You are Iris, the picture seat.")
    _save(roster)
    text = house_assigner_addendum()
    assert "[SYSTEM AGENTS]" in text and "[HOUSE LEDGER] roster: " in text
    for name in ("biff — office seat (live)", "iris — picture seat"):
        assert name in text, name
    # the system agents are described by their lanes; the roster line names them with flags only
    roster = next(line for line in text.splitlines() if line.startswith("[HOUSE LEDGER] roster:"))
    assert "howie" in roster and "howie —" not in roster and "doctor —" not in roster
    # a roster with no system agents still carries the line
    _save(Roster(seats={"dj": Seat(name="dj", persona="dj", role="You are DJ, the player.")}))
    text = house_assigner_addendum()
    assert "[SYSTEM AGENTS]" not in text and "[HOUSE LEDGER] roster: dj — player" in text
