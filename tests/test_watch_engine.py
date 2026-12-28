"""The watch engine, E0 (proposals/watch-engine.md).

Gate: with NVDA on the radar, a run fetches quotes and headlines into the
store with sources and times. A second run inside the cadence fetches
nothing. DARK stops it. The ledger shows zero model lines.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from urllib.parse import urlparse
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from xlii import brain_ledger as BL
from xlii import watch_engine as WE

NY = ZoneInfo("America/New_York")
OPEN = datetime(2026, 10, 6, 10, 0, tzinfo=NY).timestamp()      # a Tuesday, mid-session
CLOSED = datetime(2026, 10, 10, 10, 0, tzinfo=NY).timestamp()   # a Saturday


@pytest.fixture
def root(tmp_path, monkeypatch):
    d = tmp_path / "watch"
    monkeypatch.setattr(WE, "watch_dir", lambda: d)
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    return d


def _cfg(**watch):
    return SimpleNamespace(watch=watch)


class _Fetch:
    """A fake fetcher: records calls, answers per source."""

    def __init__(self):
        self.calls: list = []

    def __call__(self, source, entry):
        self.calls.append((source.name, entry["subject"]))
        if source.name == "quote":
            return WE.Fetched(rows=[{"subject": entry["subject"], "kind": "quote", "price": 181.2,
                                     "prev_close": 179.0, "currency": "USD"}])
        return WE.Fetched(rows=[
            {"subject": entry["subject"], "kind": "news", "title": "Nvidia downgraded at X",
             "link": "https://example.com/a", "key": "a1"},
            {"subject": entry["subject"], "kind": "news", "title": "Supply deal",
             "link": "https://example.com/b", "key": "b2"},
        ])


def test_gate_nvda_on_the_radar(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    WE.add_subject("nvda", label="Nvidia", provenance="test", now=OPEN)
    f = _Fetch()
    rep = WE.tick(_cfg(), now=OPEN, fetch=f, runner="test")
    assert not rep.dark and not rep.skipped
    assert sorted(rep.due) == ["news", "quote"]
    assert sorted(f.calls) == [("news", "NVDA"), ("quote", "NVDA")]
    assert rep.observations == 3
    rows = WE.read_observations("NVDA")
    assert {r["source"] for r in rows} == {"news", "quote"}
    assert all(r["ts"] == round(OPEN, 3) and r["fetched_at"] and r["runner"] == "test" for r in rows)
    quote = next(r for r in rows if r["kind"] == "quote")
    assert quote["price"] == 181.2 and quote["subject"] == "NVDA"
    # a second run inside the cadence fetches nothing
    rep2 = WE.tick(_cfg(), now=OPEN + 60, fetch=f, runner="test")
    assert rep2.due == [] and len(f.calls) == 2 and rep2.observations == 0
    # zero model lines, before and after
    assert BL.read_lines() == []


def test_dark_stops_a_tick_before_it_reads_anything(root, monkeypatch):
    """source: invariant dark stops a tick before it reads anything"""
    WE.add_subject("NVDA", now=OPEN)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    f = _Fetch()
    rep = WE.tick(_cfg(), now=OPEN, fetch=f)
    assert rep.dark and f.calls == [] and WE.load_stamp("news") == {}


def test_cadence_and_market_hours(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    WE.add_subject("NVDA", now=OPEN)
    f = _Fetch()
    WE.tick(_cfg(), now=OPEN, fetch=f)
    # quotes every 15 min, news every 30: at +16 min only quote is due
    rep = WE.tick(_cfg(), now=OPEN + 16 * 60, fetch=f)
    assert rep.due == ["quote"]
    rep = WE.tick(_cfg(), now=OPEN + 31 * 60, fetch=f)
    assert sorted(rep.due) == ["news", "quote"]
    # Saturday: news still runs, quotes wait for the session; --force ignores both
    g = _Fetch()
    rep = WE.tick(_cfg(), now=CLOSED, fetch=g)
    assert rep.due == ["news"]
    rep = WE.tick(_cfg(), now=CLOSED + 10, fetch=g, force=True)
    assert sorted(rep.due) == ["news", "quote"]
    assert WE.market_open(OPEN) and not WE.market_open(CLOSED)
    assert not WE.market_open(datetime(2026, 10, 6, 8, 0, tzinfo=NY).timestamp())


def test_daily_caps_hold_per_source(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    WE.add_subject("NVDA", now=OPEN)
    WE.add_subject("AAPL", now=OPEN)
    f = _Fetch()
    rep = WE.tick(_cfg(sources={"news": {"daily_cap": 1}}), now=OPEN, fetch=f)
    news_calls = [c for c in f.calls if c[0] == "news"]
    assert len(news_calls) == 1 and any("daily cap 1" in e for e in rep.errors)
    assert WE.load_stamp("news")["count"] == 1
    # the next day the count resets
    rep = WE.tick(_cfg(sources={"news": {"daily_cap": 1}}), now=OPEN + 86400, fetch=f)
    assert "news" in rep.due
    # a disabled source and a kind that is off never run
    g = _Fetch()
    rep = WE.tick(_cfg(sources={"quote": {"enabled": False}}), now=OPEN + 2 * 86400, fetch=g)
    assert "quote" not in rep.due
    rep = WE.tick(_cfg(kinds=["folder"]), now=OPEN + 3 * 86400, fetch=g)
    assert rep.due == []


def test_transient_failures_do_not_burn_the_cap_and_quota_ends_the_day(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    WE.add_subject("NVDA", now=OPEN)

    def flaky(source, entry):
        return WE.Fetched(error=f"{source.name}: network error: timed out", transient=True)

    rep = WE.tick(_cfg(), now=OPEN, fetch=flaky)
    assert rep.errors and rep.observations == 0
    assert WE.load_stamp("news")["count"] == 0 and WE.load_stamp("news")["epoch"] == OPEN
    # the stamp still advanced: no hot loop on a dead network
    assert WE.tick(_cfg(), now=OPEN + 60, fetch=flaky).due == []

    def quota(source, entry):
        return WE.Fetched(error=f"{source.name}: HTTP 429", quota=True)

    WE.tick(_cfg(), now=OPEN + 3600, fetch=quota)
    assert WE.load_stamp("news")["count"] == 200          # done for the day
    assert WE.tick(_cfg(), now=OPEN + 7200, fetch=quota, force=True).due == []


def test_a_headline_is_one_observation_ever(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    WE.add_subject("NVDA", now=OPEN)
    f = _Fetch()
    WE.tick(_cfg(), now=OPEN, fetch=f, force=True)
    WE.tick(_cfg(), now=OPEN + 60, fetch=f, force=True)
    news = WE.read_observations("NVDA", source="news")
    assert [r["key"] for r in news] == ["a1", "b2"]
    quotes = WE.read_observations("NVDA", source="quote")
    assert len(quotes) == 2                                 # quotes are not deduped


def test_radar_fades_renews_and_pins(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    e = WE.add_subject("nvda", now=OPEN)
    assert e["subject"] == "NVDA" and e["expires"] == OPEN + 14 * 86400
    WE.add_subject("NVDA", now=OPEN + 86400)                # mentioned again: renewed
    assert WE.load_radar()[0]["expires"] == OPEN + 15 * 86400
    WE.add_subject("AAPL", now=OPEN, pinned=True)
    live = WE.prune_radar(OPEN + 20 * 86400)
    assert [r["subject"] for r in live] == ["AAPL"]         # NVDA faded, AAPL pinned
    assert WE.remove_subject("aapl") and WE.load_radar() == []
    assert not WE.remove_subject("AAPL")


def test_a_second_runner_skips_while_the_lock_is_held(root):
    """source: shape"""
    WE.add_subject("NVDA", now=OPEN)
    f = _Fetch()
    with WE.tick_lock() as held:
        assert held
        rep = WE.tick(_cfg(), now=OPEN, fetch=f)
    assert rep.skipped and f.calls == []
    assert not WE.tick(_cfg(), now=OPEN, fetch=f).skipped


RSS = b"""<?xml version="1.0"?><rss><channel><title>x</title>
<item><title>Nvidia downgraded at X - Reuters</title><link>https://news.google.com/rss/articles/abc</link>
<pubDate>Tue, 06 Oct 2026 13:00:00 GMT</pubDate><source url="https://reuters.com">Reuters</source></item>
<item><title>Nvidia supply deal - Bloomberg</title><link>https://news.google.com/rss/articles/def</link>
<pubDate>Tue, 06 Oct 2026 12:00:00 GMT</pubDate><source url="https://bloomberg.com">Bloomberg</source></item>
</channel></rss>"""

CHART = json.dumps({"chart": {"result": [{"meta": {
    "symbol": "NVDA", "shortName": "NVIDIA Corporation", "regularMarketPrice": 181.2,
    "chartPreviousClose": 179.0, "currency": "USD", "fullExchangeName": "NasdaqGS",
    "marketState": "REGULAR"}}]}}).encode()


def test_the_real_plugin_path_with_the_transport_faked(root, monkeypatch):
    """source: spec proposals/watch-engine.md E0–E1
    The stock cards parse and transform exactly as a plugin_call would."""
    def fake_http(action, params, **kw):
        host = urlparse(action.url).hostname or ""
        body = RSS if host == "news.google.com" else CHART
        return 200, body.decode("utf-8"), ""

    monkeypatch.setattr("xlii.plugin_call.execute_http_action", fake_http)
    monkeypatch.setattr("xlii.plugin_call.validate_url_host", lambda *a, **k: None)
    entry = {"subject": "NVDA", "label": "Nvidia", "kind": "market"}
    news = WE.plugin_fetch(WE.SOURCES["news"], entry, _cfg())
    assert news.error == "" and [r["title"] for r in news.rows][:1] == ["Nvidia downgraded at X"]
    assert news.rows[0]["publisher"] == "Reuters" and news.rows[0]["key"]
    quote = WE.plugin_fetch(WE.SOURCES["quote"], entry, _cfg())
    assert quote.error == "" and quote.rows == [{
        "subject": "NVDA", "kind": "quote", "symbol": "NVDA", "name": "NVIDIA Corporation",
        "price": 181.2, "prev_close": 179.0, "currency": "USD", "exchange": "NasdaqGS",
        "market_state": "REGULAR"}]


def test_failures_are_classified(root, monkeypatch):
    """source: spec proposals/watch-engine.md E0–E1"""
    entry = {"subject": "NVDA", "kind": "market"}
    monkeypatch.setattr("xlii.plugin_call.execute_http_action",
                        lambda action, params, **kw: (0, "", "network error: could not resolve host"))
    monkeypatch.setattr("xlii.plugin_call.validate_url_host", lambda *a, **k: None)
    got = WE.plugin_fetch(WE.SOURCES["quote"], entry, _cfg())
    assert got.transient and not got.quota and "network error" in got.error
    monkeypatch.setattr("xlii.plugin_call.execute_http_action",
                        lambda action, params, **kw: (429, "", "HTTP 429"))
    got = WE.plugin_fetch(WE.SOURCES["quote"], entry, _cfg())
    assert got.throttled and not got.quota and not got.transient


def test_the_face_runner_ticks_on_a_thread_and_honors_dark(tmp_path, root, monkeypatch):
    """source: invariant the face runner ticks on a thread and honors dark"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    state.cfg = _cfg()
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = lambda obj: None
    seen: list = []
    done = threading.Event()

    def fake_tick(cfg, **kw):
        seen.append(kw.get("runner"))
        done.set()
        return WE.TickReport()

    monkeypatch.setattr("xlii.watch_engine.tick", fake_tick)
    server._watch_last = 0.0
    server._watch_tick()
    assert done.wait(5) and seen == ["face"]
    for t in threading.enumerate():
        if t.name == "face-watch":
            t.join(5)
    assert server._watch_busy is False
    # throttled: a second call inside the minute does nothing
    server._watch_tick()
    assert seen == ["face"]
    # DARK: no thread at all
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    server._watch_last = 0.0
    server._watch_tick()
    assert seen == ["face"] and server._watch_busy is False


def test_the_cli_door(root, capsys):
    """source: spec proposals/watch-engine.md E0–E1"""
    from xlii.cmds import watch as C

    assert C.cmd_watch_add(SimpleNamespace(subject="nvda", kind="market", label="Nvidia",
                                           owner="biff", days=14, pin=False)) == 0
    assert WE.load_radar()[0]["provenance"] == "xlii watch add"
    C.cmd_watch_list(SimpleNamespace())
    out = capsys.readouterr().out
    assert "NVDA" in out and "news" in out and "quote" in out and "google-news.search" in out
    assert C.cmd_watch_rm(SimpleNamespace(subject="nvda", kind="market")) == 0
    assert C.cmd_watch_rm(SimpleNamespace(subject="nvda", kind="market")) == 1


# --- the review round (2026-10-04): what the skeptics confirmed ------------- #

def test_a_shared_headline_is_kept_under_each_subject(root):
    """source: spec proposals/watch-engine.md E0–E1
    Dedupe is per (source, subject): one article about two names on the
    radar is filed under both."""
    WE.add_subject("NVDA", now=OPEN)
    WE.add_subject("TSM", now=OPEN)
    row = {"kind": "news", "title": "Nvidia and TSMC sign a deal", "link": "https://example.com/deal"}
    news = WE.SOURCES["news"]
    nv = WE._news_rows({"subject": "NVDA"}, {"items": [dict(row)]})
    ts = WE._news_rows({"subject": "TSM"}, {"items": [dict(row)]})
    assert nv[0]["key"] != ts[0]["key"]
    f = lambda source, entry: WE.Fetched(rows=nv if entry["subject"] == "NVDA" else ts) if source is news else WE.Fetched()
    WE.tick(_cfg(sources={"quote": {"enabled": False}}), now=OPEN, fetch=f)
    assert len(WE.read_observations("NVDA", source="news")) == 1
    assert len(WE.read_observations("TSM", source="news")) == 1


def test_a_429_backs_the_source_off_an_hour_and_keeps_the_day(root):
    """source: shape"""
    WE.add_subject("NVDA", now=OPEN)
    calls: list = []

    def throttled(source, entry):
        calls.append(source.name)
        return WE.Fetched(error=f"{source.name}: HTTP 429", throttled=True)

    rep = WE.tick(_cfg(sources={"news": {"enabled": False}}), now=OPEN, fetch=throttled)
    assert rep.due == ["quote"] and WE.load_stamp("quote")["count"] == 0     # no cap burned
    # not due again inside the hour, even at the 15-minute cadence
    assert WE.tick(_cfg(sources={"news": {"enabled": False}}), now=OPEN + 30 * 60, fetch=throttled).due == []
    assert WE.tick(_cfg(sources={"news": {"enabled": False}}), now=OPEN + 61 * 60, fetch=throttled).due == ["quote"]
    # --force still works: it is a throttle, not the day's quota
    assert WE.tick(_cfg(sources={"news": {"enabled": False}}), now=OPEN + 62 * 60, fetch=throttled, force=True).due == ["quote"]


def test_a_200_that_is_not_rss_is_an_error_not_a_silent_success(root, monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.plugin_call.execute_http_action",
                        lambda action, params, **kw: (200, "<html>blocked</html>", ""))
    got = WE.plugin_fetch(WE.SOURCES["news"], {"subject": "NVDA", "kind": "market"}, _cfg())
    assert got.rows == [] and "not RSS" in got.error and not got.transient


def test_an_unwritable_stamp_skips_the_source(root, monkeypatch):
    """source: shape"""
    WE.add_subject("NVDA", now=OPEN)
    monkeypatch.setattr(WE, "save_stamp", lambda *a, **k: False)
    f = _Fetch()
    rep = WE.tick(_cfg(), now=OPEN, fetch=f)
    assert f.calls == [] and all("stamp unwritable" in e for e in rep.errors) and len(rep.errors) == 2


def test_a_stopping_runner_cuts_the_pass_short(root):
    """source: spec proposals/watch-engine.md E0–E1"""
    WE.add_subject("NVDA", now=OPEN)
    WE.add_subject("AAPL", now=OPEN)
    f = _Fetch()
    flags = iter([False, True, True, True])
    rep = WE.tick(_cfg(sources={"quote": {"enabled": False}}), now=OPEN, fetch=f, stop=lambda: next(flags))
    assert f.calls == [("news", "NVDA")] and any("runner stopping" in e for e in rep.errors)


def test_radar_writes_are_serialized_and_the_days_flag_lands(root):
    """source: shape"""
    from xlii.cmds import watch as C

    # CLI --days reaches the entry
    C.cmd_watch_add(SimpleNamespace(subject="nvda", kind="market", label="", owner="biff", days=3, pin=False))
    e = WE.load_radar()[0]
    assert e["expires"] - e["added"] == 3 * 86400
    # an add under a live tick lock still lands (the radar has its own lock)
    with WE.tick_lock():
        WE.add_subject("AAPL", now=OPEN)
    assert [r["subject"] for r in WE.load_radar()] == ["NVDA", "AAPL"]
    # prune and add do not lose each other across threads
    errors: list = []

    def adder():
        try:
            for i in range(30):
                WE.add_subject(f"S{i}", now=OPEN, pinned=True)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def pruner():
        for _ in range(30):
            WE.prune_radar(OPEN)

    ts = [threading.Thread(target=adder), threading.Thread(target=pruner)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert not errors and {f"S{i}" for i in range(30)} <= {r["subject"] for r in WE.load_radar()}


def test_the_cli_escapes_remote_strings(root, capsys):
    """source: invariant the cli escapes remote strings"""
    from xlii.cmds import watch as C

    WE.append_observations([{"subject": "NVDA", "kind": "news", "title": "[bold red]pwned[/] <b>",
                             "publisher": "[link=http://x]y[/link]"}], source="news", now=OPEN)
    C.cmd_watch_show(SimpleNamespace(subject="NVDA", hours=24 * 400, source="", limit=5))
    out = capsys.readouterr().out
    assert "[bold red]pwned[/]" in out and "[link=http://x]y[/link]" in out
