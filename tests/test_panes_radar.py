"""RadarPane + radar:// provider + /watch — the radar as a panel (watch-engine E1's pane).

Pin · drop · a trigger · tick are PREFILLED /watch lines; the pane never writes
the radar. A subject row opens radar://<SUBJECT> in the viewer.
"""

from __future__ import annotations

import re
import time
from types import SimpleNamespace

import pytest

from xlii import watch_engine as WE
from xlii import watch_triggers as WT
from xlii.roster import Roster, Seat, save_roster

T0 = 1_791_300_000.0


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(WE, "watch_dir", lambda: tmp_path / "cfg" / "watch")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    save_roster(Roster(seats={"biff": Seat(name="biff", persona="biff", role="r", live=True)}))
    return tmp_path


class _Clock:
    """The time module with its clock pinned: the radar page and pane read
    ``time.time()`` for their 7-day window, and the fixtures are dated T0."""

    def __init__(self, t: float) -> None:
        self._t = t

    def time(self) -> float:
        return self._t

    def __getattr__(self, name):
        return getattr(time, name)


def _pin_clock(monkeypatch, t: float) -> None:
    for mod in ("xlii.addressing.builtins.radar", "xlii.panes.radar"):
        monkeypatch.setattr(f"{mod}.time", _Clock(t))


def _seed(now=T0):
    WE.add_subject("NVDA", label="Nvidia", owner="biff", provenance="biff: Nvidia's been on a tear", now=now)
    WE.add_subject("BTC-USD", owner="biff", pinned=True, now=now)
    WE.append_observations([{"subject": "NVDA", "kind": "quote", "price": 181.2, "prev_close": 179.0,
                             "currency": "USD"}], source="quote", now=now - 60)
    return WT.add_trigger("NVDA", cond={"type": "cross", "level": 200, "direction": "above"}, owner="biff", now=now)


# ------------------------------------------------------------------ the provider

def test_radar_provider_lists_subjects_and_reads_a_page(env, monkeypatch):
    """source: shape"""
    _pin_clock(monkeypatch, T0)                    # the fixtures are dated T0; the 7-day window must not run out on the calendar
    from xlii.addressing import Address, resolve, vfs_list, vfs_read
    from xlii.addressing.builtins.register import register_builtins

    register_builtins()
    assert resolve(Address.parse("radar://")).ok
    assert vfs_list(Address.parse("radar://")) == [] and vfs_read(Address.parse("radar://")) == b"radar: (empty)\n"
    tr = _seed()
    names = [n.name for n in vfs_list(Address.parse("radar://"))]
    assert names == ["BTC-USD", "NVDA"]
    page = vfs_read(Address.parse("radar://nvda")).decode()
    assert re.match(r"NVDA · Nvidia\nkind market · owner biff · fades in \d+d\nwhy: biff: Nvidia's been on a tear", page)
    assert f"  {tr['id']} · NVDA · price crossing above 200.00 · brief · biff · armed" in page
    assert "observations (7d): 1" in page and "quote  181.2 USD  prev 179.0" in page
    assert "BTC-USD · market · biff · pinned" in vfs_read(Address.parse("radar://")).decode()
    bad = resolve(Address.parse("radar://TSLA"))
    assert not bad.ok and "TSLA is not on the radar" in bad.reason


# ------------------------------------------------------------------ the pane

def test_radar_pane_rows_actions_and_selection(env, monkeypatch):
    """source: shape"""
    _pin_clock(monkeypatch, T0)                    # the fixtures are dated T0; the 14-day fade must not run out on the calendar
    from xlii.panes import NAVIGATE, PREFILL
    from xlii.panes.radar import RadarPane

    pane = RadarPane("radar://")
    r = pane.render()
    assert r.empty and r.title.startswith("radar:// — 0 watched · 0 trigger(s) armed")
    assert [a.name for a in pane.actions()] == ["add", "tick"]
    tr = _seed()
    pane = RadarPane("radar://")
    r = pane.render()
    assert r.title == "radar:// — 2 watched · 1 trigger(s) armed"
    texts = [row.text for row in r.rows]
    assert texts[0].startswith("BTC-USD") and "pinned" in texts[0]
    assert texts[1].startswith("NVDA     · Nvidia  market · biff · fades in") and "— biff: Nvidia's been on a tear" in texts[1]
    assert texts[2] == "── triggers ──" and texts[3].startswith(f"{tr['id']}  NVDA · price crossing above 200.00 · brief  biff · armed")
    leaves = [row for row in r.rows if row.kind == "leaf"]
    assert [row.address for row in leaves] == ["radar://BTC-USD", "radar://NVDA", f"radar://NVDA#{tr['id']}"]
    # BTC-USD selected: Open · + trigger · Drop (pinned → no Pin)
    acts = {a.name: a for a in pane.actions()}
    assert set(acts) == {"tick", "open", "trigger", "chart", "drop", "add"}
    assert acts["open"].outcome.kind == NAVIGATE and acts["open"].outcome.address == "radar://BTC-USD"
    assert next(iter(acts)) == "open"                                         # Enter opens the subject
    assert acts["drop"].outcome.kind == PREFILL and acts["drop"].outcome.text == "/watch rm BTC-USD"
    assert acts["tick"].outcome.text == "/watch tick --force"
    # NVDA: Pin is offered
    assert pane.handle("down") and pane.selection().node.name == "NVDA"
    acts = {a.name: a for a in pane.actions()}
    assert acts["pin"].outcome.text == "/watch add NVDA --pin"
    assert acts["trigger"].outcome.text == "/watch trigger add NVDA --cross "
    # the trigger row: Drop trigger
    assert pane.handle("down") and pane.selection().node.name == tr["id"]
    acts = {a.name: a for a in pane.actions()}
    assert acts["drop"].outcome.text == f"/watch trigger rm {tr['id']}" and "pin" not in acts
    pane.handle("down")                                                        # clamped at the end, like roster
    assert pane.selection().node.name == tr["id"] and pane.handle("home") and pane.selection().node.name == "BTC-USD"
    assert pane.select_index(1) and not pane.select_index(9)
    pane.mount("radar://", select="radar://NVDA")
    assert pane.selection().node.name == "NVDA"


def test_radar_pane_shows_recent_trips(env, monkeypatch):
    """source: shape"""
    _pin_clock(monkeypatch, T0 + 1000)             # just after the trip at T0 + 901
    _seed()
    WE.append_observations([{"subject": "NVDA", "kind": "quote", "price": 201.0, "prev_close": 179.0,
                             "currency": "USD"}], source="quote", now=T0 + 900)
    WT.check_triggers(SimpleNamespace(watch={}, jobs={"board": str(env / "jobs")}, cc_followup_minutes=15),
                      now=T0 + 901, post=lambda seat, text: "a" * 32)
    from xlii.panes.radar import RadarPane

    r = RadarPane("radar://").render()
    texts = [row.text for row in r.rows]
    assert "── trips (7d) ──" in texts
    assert any("NVDA  181.20 → 201.00, crossing above 200.00 · jobs://aaaaaaaa" in t for t in texts)
    assert r.title.endswith("0 trigger(s) armed")


# ------------------------------------------------------------------ the wiring

def test_radar_is_a_door_everywhere_a_pane_is_named():
    """source: shape"""
    from xlii.face_panes import views as V
    from xlii.repl_cmds.file_tab import _PANEL_TARGETS as FILE_TAB_DOORS
    from xlii.workbench import QUICK_LAUNCH_META as WORKBENCH

    assert V.FACE_PANE_LABELS["radar"] == "Radar" and V._SCHEME_TO_PANE["radar"] == "radar"
    assert WORKBENCH["radar"] == ("radar", "pane:radar") and FILE_TAB_DOORS["radar"] == ("door", "radar")


def test_watch_slash_runs_the_cli_verbs_on_the_session_console(env):
    """source: shape"""
    from tests.helpers import FakeConsole
    from xlii.commands import dispatch_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    ctx = {"console": FakeConsole(), "state": SimpleNamespace(), "command_scope": "chat"}
    assert dispatch_repl_command("/watch", ctx) is True and "usage:" in ctx["console"].text
    assert dispatch_repl_command("/watch add nvda --label Nvidia --pin", ctx) is True
    (e,) = WE.load_radar()
    assert e["subject"] == "NVDA" and e["pinned"] and "watching NVDA" in ctx["console"].text
    ctx["console"] = FakeConsole()
    assert dispatch_repl_command("/watch list", ctx) is True
    assert "NVDA" in ctx["console"].text and "sources" in ctx["console"].text
    ctx["console"] = FakeConsole()
    assert dispatch_repl_command("/watch fly", ctx) is True and "/watch:" in ctx["console"].text
    assert WE.load_radar()[0]["subject"] == "NVDA"
    ctx["console"] = FakeConsole()
    assert dispatch_repl_command("/watch rm NVDA", ctx) is True and WE.load_radar() == []


def test_watch_slash_help_and_output_stay_on_the_session_console(env, capsys):
    """source: shape"""
    from tests.helpers import FakeConsole
    from xlii.commands import dispatch_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    ctx = {"console": FakeConsole(), "state": SimpleNamespace(), "command_scope": "chat"}
    assert dispatch_repl_command("/watch trigger add --help", ctx) is True
    assert "--cross" in ctx["console"].text and capsys.readouterr().out == ""   # argparse's help, captured
    ctx["console"] = FakeConsole()
    assert dispatch_repl_command("/watch list", ctx) is True
    assert "\x1b[" not in ctx["console"].text and "sources" in ctx["console"].text
