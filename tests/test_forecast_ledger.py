"""biff.md M4 — the forecast ledger: theses graded by code, the calibration table.

Gate: a thesis with a short horizon in a recorded series resolves correctly
in code, and the calibration table counts it.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from xlii import forecast_ledger as FL
from xlii import watch_engine as WE

T0 = 1_791_300_000.0            # 2026-10-06 ~11:06 America/New_York
DAY = 86400.0


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(WE, "watch_dir", lambda: tmp_path / "cfg" / "watch")
    return tmp_path


def quote(subject: str, price: float, now: float) -> None:
    WE.append_observations([{"subject": subject, "kind": "quote", "price": price, "prev_close": price,
                             "currency": "USD"}], source="quote", runner="test", now=now)


# ------------------------------------------------------------------ the gate

def test_gate_a_short_horizon_thesis_resolves_in_code_and_the_table_counts_it(env):
    """source: shape"""
    quote("NVDA", 180.0, T0 - 600)
    quote("SPY", 500.0, T0 - 600)
    up = FL.add_thesis("nvda", owner="biff", cond={"type": "above", "level": 190}, prob=0.7, horizon_days=2,
                       claim="the supply deal lands", provenance="biff: Nvidia above 190 by Thursday", now=T0)
    flat = FL.add_thesis("NVDA", owner="biff", cond={"type": "return", "pct": 5}, prob=40, horizon_days=1, now=T0)
    beats = FL.add_thesis("NVDA", owner="biff", cond={"type": "outperform", "margin": 2}, benchmark="spy",
                          prob=0.6, horizon_days=2, now=T0)
    assert up["base"] == {"ts": T0 - 600, "price": 180.0} and flat["prob"] == 0.4      # 40 reads as 40%
    assert beats["benchmark"] == "SPY" and beats["bench_base"]["price"] == 500.0
    assert FL.describe(up) == "NVDA · above 190.00 in 2d · p=0.70 · resolves 2026-10-08"
    # nothing resolves before the horizon
    assert FL.resolve_theses(now=T0 + 12 * 3600) == []
    quote("NVDA", 185.0, T0 + DAY)
    quote("SPY", 505.0, T0 + DAY)
    changed = FL.resolve_theses(now=T0 + DAY + 3600)
    assert [c["id"] for c in changed] == [flat["id"]]
    assert changed[0]["status"] == "no" and changed[0]["result"]["note"] == "+2.8% (180.00 → 185.00)"
    quote("NVDA", 192.0, T0 + 2 * DAY)
    quote("SPY", 505.0, T0 + 2 * DAY)
    changed = FL.resolve_theses(now=T0 + 2 * DAY + 3600)
    by = {c["id"]: c for c in changed}
    assert by[up["id"]]["status"] == "yes" and by[up["id"]]["result"]["note"] == "192.00 vs 190.00"
    assert by[beats["id"]]["status"] == "yes" and by[beats["id"]]["result"]["note"] == "+6.7% vs SPY +1.0%"
    # graded once: a second pass changes nothing
    assert FL.resolve_theses(now=T0 + 3 * DAY) == []
    assert {t["status"] for t in FL.load_theses()} == {"yes", "no"}
    # the calibration table counts them
    cal = FL.calibration("biff")
    assert (cal["graded"], cal["hits"], cal["open"], cal["void"]) == (3, 2, 0, 0)
    assert cal["brier"] == pytest.approx(((0.7 - 1) ** 2 + (0.4 - 0) ** 2 + (0.6 - 1) ** 2) / 3)
    rows = {int(b["lo"] * 100): b for b in cal["buckets"] if b["n"]}
    assert rows[70]["hits"] == 1 and rows[70]["rate"] == 1.0 and rows[40]["rate"] == 0.0 and rows[60]["n"] == 1
    table = FL.render_calibration(cal)
    assert table.startswith("graded 3 · hits 2 · open 0 · void 0 · Brier 0.")
    assert "| 70–80% (mean 0.70) | 1 | 1 | 100% |" in table and "| 40–50% (mean 0.40) | 1 | 0 | 0% |" in table
    assert FL.describe(by[up["id"]]).endswith("· yes (192.00 vs 190.00)")


def test_the_desk_page_is_written_when_the_seat_has_a_desk(env):
    """source: spec proposals/biff.md M4 (the forecast ledger and the calibration table)"""
    desk = env / ".xlii" / "agents" / "biff" / "desk"
    quote("AMD", 100.0, T0 - 60)
    th = FL.add_thesis("AMD", owner="biff", cond={"type": "below", "level": 90}, prob=0.3, horizon_days=1, now=T0)
    quote("AMD", 95.0, T0 + DAY)
    assert FL.resolve_theses(now=T0 + DAY + 60) and not (desk / "theses.md").exists()   # no desk yet: no page
    desk.mkdir(parents=True)
    th2 = FL.add_thesis("AMD", owner="biff", cond={"type": "above", "level": 90}, prob=0.9, horizon_days=1, now=T0 + DAY)
    quote("AMD", 96.0, T0 + 2 * DAY)
    FL.resolve_theses(now=T0 + 2 * DAY + 60)
    page = (desk / "theses.md").read_text()
    assert page.startswith("# Forecast ledger — biff\n") and "## Graded" in page and "## Calibration" in page
    assert f"- {th['id']} · AMD · below 90.00 in 1d · p=0.30 · no (95.00 vs 90.00)" in page
    assert f"- {th2['id']} · AMD · above 90.00 in 1d · p=0.90 · yes (96.00 vs 90.00)" in page
    assert "(no graded theses yet)" not in page


def test_missing_quotes_wait_then_void_and_a_late_baseline_is_taken(env):
    # no quotes at all when made: the baseline is the first quote after it, before the horizon
    """source: shape"""
    th = FL.add_thesis("TSM", owner="biff", cond={"type": "return", "pct": 3}, prob=0.5, horizon_days=2, now=T0)
    assert th["base"] is None
    quote("TSM", 200.0, T0 + DAY)
    assert FL.resolve_theses(now=T0 + DAY + 1) == [] and FL.load_theses()[0]["base"]["price"] == 200.0
    # the horizon passes with only a stale quote: it waits …
    assert FL.resolve_theses(now=T0 + 6 * DAY) == [] and FL.load_theses()[0]["status"] == "open"
    # … and is void two weeks past the horizon with nothing new
    (v,) = FL.resolve_theses(now=T0 + 2 * DAY + FL.VOID_AFTER_DAYS * DAY)
    assert v["status"] == "void" and v["result"]["note"] == "no quote at the horizon"
    cal = FL.calibration("biff")
    assert cal["void"] == 1 and cal["graded"] == 0 and cal["brier"] is None
    assert FL.render_calibration(cal).endswith("(no graded theses yet)")
    # a thesis with no quotes ever: void too
    ghost = FL.add_thesis("GHOST", owner="biff", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=1, now=T0)
    assert FL.resolve_theses(now=T0 + DAY + 1) == []
    (g,) = FL.resolve_theses(now=T0 + DAY + FL.VOID_AFTER_DAYS * DAY + 1)
    assert g["id"] == ghost["id"] and g["status"] == "void"


def test_add_thesis_validates_and_a_graded_thesis_stays(env):
    """source: invariant add thesis validates and a graded thesis stays"""
    bad = [
        dict(cond={"type": "above"}, prob=0.5, horizon_days=1),
        dict(cond={"type": "above", "level": 1}, prob=0, horizon_days=1),
        dict(cond={"type": "above", "level": 1}, prob=0.5, horizon_days=0),
        dict(cond={"type": "above", "level": 1}, prob=0.5, horizon_days=400),
        dict(cond={"type": "return", "pct": -2}, prob=0.5, horizon_days=1),
        dict(cond={"type": "outperform"}, prob=0.5, horizon_days=1),
        dict(cond={"type": "outperform"}, prob=0.5, horizon_days=1, benchmark="NVDA"),
        dict(cond={"type": "fly"}, prob=0.5, horizon_days=1),
    ]
    for kw in bad:
        with pytest.raises(ValueError):
            FL.add_thesis("NVDA", owner="biff", now=T0, **kw)
    with pytest.raises(ValueError):
        FL.add_thesis("NVDA", owner="", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=1)
    assert FL.load_theses() == []
    th = FL.add_thesis("NVDA", owner="biff", cond={"type": "return", "pct": 10, "direction": "down"},
                       prob=0.25, horizon_days=30, now=T0)
    assert FL.describe(th).startswith("NVDA · down 10% or more in 30d · p=0.25 · resolves ")
    assert FL.remove_thesis(th["id"], owner="dj") == (False, "that thesis is biff's")
    assert FL.remove_thesis("th-nope") == (False, "no such thesis")
    quote("NVDA", 100.0, T0 - 60)
    quote("NVDA", 80.0, T0 + 30 * DAY)
    FL.resolve_theses(now=T0 + 30 * DAY + 60)
    assert FL.load_theses()[0]["status"] == "yes"
    assert FL.remove_thesis(th["id"], owner="biff") == (False, "a graded thesis stays on the record")
    open_one = FL.add_thesis("NVDA", owner="biff", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=1, now=T0)
    assert FL.remove_thesis(open_one["id"], owner="biff", now=T0 + DAY + 1) == (False, "past the horizon; code grades it")
    assert FL.remove_thesis(open_one["id"], owner="biff", now=T0 + 60) == (True, "")


# ------------------------------------------------------------------ the seat door

def _ctx(seat="biff", question="Nvidia above 190 by Thursday, I'd say 70%"):
    return SimpleNamespace(seat_name=seat, live_seat="", turn_question=question, cfg=SimpleNamespace(watch={}))


def test_a_seat_writes_a_thesis_in_its_own_name_and_never_grades_it(env):
    """source: spec proposals/biff.md M4 (the thesis tool writes in the seat's name and never grades; its
    clock is the real one, so the baseline quote is stamped against time.time(): a quote fixed at T0 aged out of
    BASE_WINDOW_S three days later and went red in the gate on 2026-10-09)"""
    from xlii.tool_handlers.thesis import t_thesis

    quote("NVDA", 180.0, time.time() - 60)
    r = t_thesis(_ctx(), {"op": "add", "subject": "nvda", "above": 190, "days": 2, "prob": 0.7,
                          "claim": "the supply deal lands"})
    assert not r.is_error and r.content.startswith("thesis th-") and "NVDA · above 190.00 in 2d · p=0.70 · resolves" in r.content
    assert "Code grades it when the horizon passes" in r.content
    (th,) = FL.load_theses()
    assert th["owner"] == "biff" and th["provenance"] == "biff: Nvidia above 190 by Thursday, I'd say 70%"
    r = t_thesis(_ctx(), {"op": "add", "subject": "NVDA", "move": 5, "direction": "down", "days": 10, "prob": 30})
    assert "down 5% or more in 10d · p=0.30" in r.content and "from 180.00" in r.content
    r = t_thesis(_ctx(), {"op": "add", "subject": "NVDA", "beats": "SPY", "margin": 2, "days": 30, "prob": 0.55})
    assert "beats SPY by 2% in 30d" in r.content
    listing = t_thesis(_ctx(), {"op": "list"}).content
    assert listing.startswith("theses (biff):") and listing.count("th-") == 3
    assert t_thesis(_ctx("dj"), {"op": "list"}).content == "theses (dj): none yet"
    cal = t_thesis(_ctx(), {"op": "calibration"}).content
    assert cal.startswith("calibration (biff):\ngraded 0 · hits 0 · open 3 · void 0")
    # owned: another seat cannot drop Biff's; Biff can drop an open one
    other = t_thesis(_ctx("dj"), {"op": "drop", "id": th["id"]})
    assert other.is_error and "that thesis is biff's" in other.content
    assert not t_thesis(_ctx(), {"op": "drop", "id": th["id"]}).is_error and len(FL.load_theses()) == 2


def test_the_door_refuses_what_it_should(env):
    """source: invariant the door refuses what it should"""
    from xlii.tool_handlers.thesis import t_thesis

    assert "no seat" in t_thesis(_ctx(seat=""), {"op": "add", "subject": "NVDA", "above": 1, "days": 1, "prob": 0.5}).content
    assert t_thesis(_ctx(), {"op": "add", "subject": "NVDA", "days": 1, "prob": 0.5}).is_error        # no condition
    assert t_thesis(_ctx(), {"op": "add", "above": 1, "days": 1, "prob": 0.5}).is_error                # no subject
    assert "probability" in t_thesis(_ctx(), {"op": "add", "subject": "NVDA", "above": 1, "days": 1, "prob": 120}).content
    assert "horizon" in t_thesis(_ctx(), {"op": "add", "subject": "NVDA", "above": 1, "days": 0, "prob": 0.5}).content
    assert t_thesis(_ctx(), {"op": "drop"}).is_error and t_thesis(_ctx(), {"op": "grade"}).is_error
    two = t_thesis(_ctx(), {"op": "add", "subject": "NVDA", "above": 1, "move": 5, "days": 1, "prob": 0.5})
    assert two.is_error and "one condition, not 2" in two.content
    live_only = SimpleNamespace(seat_name="", live_seat="biff", turn_question="", cfg=None)
    assert not t_thesis(live_only, {"op": "list"}).is_error                                          # a live room counts
    assert FL.load_theses() == []


# ------------------------------------------------------------------ the review's cases (2026-10-05)

def test_every_writer_takes_the_ledger_lock(env, monkeypatch):
    """source: shape"""
    taken: list = []
    real = FL._theses_lock

    def spy(base):
        taken.append(1)
        return real(base)

    monkeypatch.setattr(FL, "_theses_lock", spy)
    quote("NVDA", 100.0, T0 - 60)
    th = FL.add_thesis("NVDA", owner="biff", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=1, now=T0)
    FL.resolve_theses(now=T0 + 60)
    FL.remove_thesis(th["id"], now=T0 + 120)
    assert len(taken) == 3


def test_a_quote_weeks_after_the_void_window_grades_nothing(env):
    """source: shape"""
    quote("NVDA", 100.0, T0 - 60)
    FL.add_thesis("NVDA", owner="biff", cond={"type": "above", "level": 50}, prob=0.9, horizon_days=1, now=T0)
    quote("NVDA", 120.0, T0 + 40 * DAY)                                   # the subject came back weeks later
    (v,) = FL.resolve_theses(now=T0 + 41 * DAY)
    assert v["status"] == "void" and v["result"]["note"] == "no quote at the horizon"


def test_the_baseline_is_never_the_grading_quote(env):
    """source: invariant the baseline is never the grading quote"""
    th = FL.add_thesis("TSM", owner="biff", cond={"type": "return", "pct": 1}, prob=0.5, horizon_days=1, now=T0)
    assert th["base"] is None
    quote("TSM", 200.0, T0 + DAY + 60)                                    # the only quote is past the horizon
    assert FL.resolve_theses(now=T0 + DAY + 120) == []                    # not graded "no" on an empty window
    assert FL.load_theses()[0]["base"] is None
    (v,) = FL.resolve_theses(now=T0 + DAY + FL.VOID_AFTER_DAYS * DAY + 1)
    assert v["status"] == "void" and v["result"]["note"] == "no baseline before the horizon"
    # and a late first quote still becomes the baseline when it is before the horizon
    th2 = FL.add_thesis("AMD", owner="biff", cond={"type": "return", "pct": 1}, prob=0.5, horizon_days=10, now=T0)
    quote("AMD", 50.0, T0 + 5 * DAY)                                      # five days in: past the old 3-day window
    FL.resolve_theses(now=T0 + 5 * DAY + 60)
    assert next(t for t in FL.load_theses() if t["id"] == th2["id"])["base"]["price"] == 50.0


def test_an_unreadable_ledger_is_never_overwritten(env):
    """source: invariant an unreadable ledger is never overwritten"""
    (env / "cfg" / "watch").mkdir(parents=True, exist_ok=True)
    (env / "cfg" / "watch" / "theses.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="unreadable"):
        FL.add_thesis("NVDA", owner="biff", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=1, now=T0)
    assert FL.remove_thesis("th-x")[1].startswith("theses.json unreadable")
    assert FL.resolve_theses(now=T0) == []
    assert (env / "cfg" / "watch" / "theses.json").read_text() == "{not json"


def test_the_store_is_not_read_before_the_horizon(env, monkeypatch):
    """source: shape"""
    quote("NVDA", 100.0, T0 - 60)
    quote("SPY", 500.0, T0 - 60)
    FL.add_thesis("NVDA", owner="biff", cond={"type": "outperform", "margin": 1}, benchmark="SPY", prob=0.5, horizon_days=30, now=T0)
    FL.add_thesis("NVDA", owner="biff", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=30, now=T0)
    reads: list = []
    real = FL.read_observations
    monkeypatch.setattr(FL, "read_observations", lambda *a, **k: reads.append((a, k)) or real(*a, **k))
    assert FL.resolve_theses(now=T0 + DAY) == [] and reads == []          # baselines set, horizon ahead: no reads
    quote("NVDA", 110.0, T0 + 30 * DAY)
    quote("SPY", 505.0, T0 + 30 * DAY)
    assert len(FL.resolve_theses(now=T0 + 30 * DAY + 60)) == 2
    assert len(reads) == 2                                                 # one read per subject for the pass
    assert all(k["since"] > 0 for _, k in reads)


def test_the_desk_page_follows_add_and_drop(env):
    """source: spec proposals/biff.md M4 (the forecast ledger and the calibration table)"""
    desk = env / ".xlii" / "agents" / "biff" / "desk"
    desk.mkdir(parents=True)
    th = FL.add_thesis("NVDA", owner="biff", cond={"type": "above", "level": 1}, prob=0.5, horizon_days=3, now=T0)
    page = (desk / "theses.md").read_text()
    assert th["id"] in page and "## Open" in page
    FL.remove_thesis(th["id"], owner="biff", now=T0 + 60)
    assert th["id"] not in (desk / "theses.md").read_text()
