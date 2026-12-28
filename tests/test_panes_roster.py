"""RosterPane + roster:// provider — the Panel "Roster" doorway.

Lists house seats; actions seed /seat show|edit|rm. Hire navigates to seatmake:// in-slot.
Never writes roster.json. Isolated via XLII_CONFIG_DIR.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from xlii import active_session
from xlii.roster import seat_add


@pytest.fixture(autouse=True)
def _ambient_session():
    """Face deck tests set the ambient session via ``test_face_panes._deck``; restore after each test."""
    prev = active_session.set_active_session(None)
    yield
    active_session.set_active_session(prev)


@pytest.fixture
def isolated_roster(monkeypatch, tmp_path):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _add(name: str, **kwargs):
    with patch("xlii.roster.create_persona"):
        seat_add(name, **kwargs)


# --- provider ---------------------------------------------------------------

def test_roster_provider_empty(isolated_roster):
    """source: spec proposals/seat-roster-panel.md"""
    from xlii.addressing import resolve, vfs_list, vfs_read

    assert resolve("roster://").ok
    assert vfs_list("roster://") == []
    body = vfs_read("roster://").decode()
    assert "no seats" in body


def test_roster_provider_lists_seats_sorted(isolated_roster):
    """source: shape"""
    _add("sample_seat", role="research scout", hire="read")
    _add("foo", role="code janitor", hire="write")
    from xlii.addressing import resolve, vfs_list, vfs_read

    nodes = vfs_list("roster://")
    names = [n.name for n in nodes]
    assert names == ["foo", "sample_seat"]
    assert all(n.kind == "leaf" and n.extra["type"] == "seat" for n in nodes)
    assert resolve("roster://sample_seat").ok
    show = vfs_read("roster://sample_seat").decode()
    assert "seat sample_seat" in show
    assert "role: research scout" in show
    assert resolve("roster://ghost").ok is False


# --- pane -------------------------------------------------------------------

def test_roster_pane_empty_hints(isolated_roster):
    """source: shape"""
    from xlii.panes import NAVIGATE
    from xlii.panes.roster import RosterPane

    p = RosterPane("roster://")
    r = p.render()
    assert r.empty
    texts = [row.text for row in r.rows]
    assert "(no seats — empty roster)" in texts
    assert any("+ seat" in t or "seat add" in t for t in texts)
    assert any("assign_seat" in t for t in texts)
    assert all(row.kind == "caption" for row in r.rows)
    assert "0 seat(s)" in r.title
    assert "LIVE" in r.title
    acts = p.actions()
    assert [a.name for a in acts] == ["hire"]
    assert acts[0].outcome.kind == NAVIGATE
    assert acts[0].outcome.address == "seatmake://"
    assert p.selection().node is None


def test_roster_pane_two_seats_order_and_meter(isolated_roster):
    """source: shape"""
    _add("sample_seat", role="research scout", hire="read", brain="pool", cap="worker")
    _add("foo", role="code janitor", hire="write", brain="pool", cap="worker")
    from xlii.panes.roster import RosterPane

    r = RosterPane("roster://").render()
    leaves = [row for row in r.rows if row.kind == "leaf"]
    assert [row.address for row in leaves] == ["roster://foo", "roster://sample_seat"]
    assert "2 seat(s)" in r.title
    assert "house LIVE" in r.title
    foo = leaves[0].text
    assert foo.startswith("foo")
    assert "idle" in foo
    assert "code janitor" in foo
    assert "write" in foo
    assert "pool" in foo
    assert "worker" in foo
    sample_seat = leaves[1].text
    assert "research scout" in sample_seat
    assert "read" in sample_seat


def test_roster_pane_dark_meter(isolated_roster):
    """source: invariant roster pane dark meter"""
    (isolated_roster / "power").write_text("dark\n", encoding="utf-8")
    _add("sample_seat", role="scout")
    from xlii.panes.roster import RosterPane

    title = RosterPane("roster://").render().title
    assert "house DARK" in title


def test_roster_pane_actions_prefill(isolated_roster):
    """source: shape"""
    _add("sample_seat", role="scout")
    from xlii.panes import NAVIGATE, PREFILL
    from xlii.panes.roster import RosterPane

    acts = {a.name: a for a in RosterPane("roster://").actions()}
    assert acts["hire"].outcome.kind == NAVIGATE
    assert acts["hire"].outcome.address == "seatmake://"
    assert acts["show"].outcome.kind == PREFILL
    assert acts["show"].outcome.text == "/seat show sample_seat"
    assert acts["edit"].outcome.kind == PREFILL
    assert acts["edit"].outcome.text == "/seat edit sample_seat "
    assert acts["rm"].outcome.kind == PREFILL
    assert acts["rm"].outcome.text == "/seat rm sample_seat"


def test_roster_pane_nav_and_click(isolated_roster):
    """source: shape"""
    _add("a", role="x")
    _add("b", role="y")
    _add("c", role="z")
    from xlii.panes.roster import RosterPane

    p = RosterPane("roster://")
    assert p._names == ["a", "b", "c"]
    assert p.handle("down") and p.selection().node.name == "b"
    assert p.select_index(p._names.index("c")) and p.selection().node.name == "c"
    assert p.select_index(0) and p.selection().node.name == "a"
    assert p.select_index(len(p._names)) is False
    assert p.handle("enter") is False


def test_roster_pane_mount_selects_addressed_seat(isolated_roster):
    """source: property roster pane mount selects addressed seat"""
    _add("a", role="x")
    _add("b", role="y")
    from xlii.panes.roster import RosterPane

    assert RosterPane("roster://b").selection().node.name == "b"


def test_dock_routes_roster_scheme(isolated_roster):
    """source: spec proposals/seat-roster-panel.md"""
    _add("sample_seat", role="scout")
    from xlii.panes.dock import Dock
    from xlii.panes.roster import RosterPane

    dock = Dock()
    assert isinstance(dock.open_address("roster://"), RosterPane)
    assert isinstance(dock.open_address("roster://sample_seat"), RosterPane)


def test_face_labels_include_roster_hire_hidden():
    """source: shape"""
    from xlii.face_panes.views import (
        FACE_PANE_LABELS,
        _HTML_SLOT_PANES,
        _SCHEME_TO_PANE,
        _VIEW_TO_PANE,
        _root_addresses,
    )

    assert FACE_PANE_LABELS["roster"] == "Agents"  # the friendly word (2026-09-21)
    assert "seatmake" not in FACE_PANE_LABELS
    assert "seatmake" in _HTML_SLOT_PANES
    assert "roster" not in _HTML_SLOT_PANES
    assert _SCHEME_TO_PANE["roster"] == "roster"
    assert "seatmake" not in _SCHEME_TO_PANE
    assert _VIEW_TO_PANE["roster"] == "roster"
    assert "seatmake" not in _VIEW_TO_PANE
    roots = _root_addresses(None)
    assert roots["roster"] == "roster://"
    assert roots["seatmake"] == "seatmake://"
    from xlii.repl_cmds.file_tab import _PANEL_TARGETS
    from xlii.workbench import BUILTIN_WORKBENCHES, pack_pane_ids

    assert _PANEL_TARGETS["roster"] == ("door", "roster")
    assert "roster" in pack_pane_ids(BUILTIN_WORKBENCHES["code"])
    assert "roster" in pack_pane_ids(BUILTIN_WORKBENCHES["home"])
    assert "roster" in pack_pane_ids(BUILTIN_WORKBENCHES["chat"])
    assert "seatmake" not in pack_pane_ids(BUILTIN_WORKBENCHES["code"])
    assert "seatmake" not in pack_pane_ids(BUILTIN_WORKBENCHES["home"])
    assert "seatmake" not in pack_pane_ids(BUILTIN_WORKBENCHES["chat"])


def _face_roster(tmp_path):
    from tests.test_face_panes import _deck, _pane

    deck, server, _state = _deck(tmp_path)
    assert deck.open_pane("roster")
    return deck, server, _pane


def test_face_hire_stays_in_the_roster_slot(isolated_roster, tmp_path):
    """source: invariant face hire stays in the roster slot
    +hire is same-slot navigation: form replaces the list, other slot untouched."""
    from xlii.panes.seat_make import SeatMakePane

    deck, server, _pane = _face_roster(tmp_path)
    before = deck.slot_tuple()
    assert before[:2] == ("stream", "roster")
    deck.handle({"pane": "roster", "op": "action", "name": "hire"})
    assert deck.slot_tuple()[:2] == before[:2]
    assert "seatmake" not in deck.slot_tuple()
    assert isinstance(deck._dock.slots.get("roster"), SeatMakePane)
    assert "seatmake" not in [r["id"] for r in deck.slot_catalog()]
    painted = _pane(server.events("pane_deck")[-1], "roster")
    assert painted.get("form") and painted["form"]["plugin"] == "seat"
    assert "on staff" not in (painted["form"].get("html") or "").lower()
    assert 'name="role" required' in (painted["form"].get("html") or "")


def test_face_hire_does_not_evict_the_other_pane(isolated_roster, tmp_path):
    """source: shape"""
    from xlii.panes.seat_make import SeatMakePane

    deck, _server, _pane = _face_roster(tmp_path)
    assert deck.set_slot("a", "git")
    assert set(deck.slot_tuple()[:2]) == {"git", "roster"}
    deck.handle({"pane": "roster", "op": "action", "name": "hire"})
    assert set(deck.slot_tuple()[:2]) == {"git", "roster"}
    assert "seatmake" not in deck.slot_tuple()
    assert isinstance(deck._dock.slots.get("roster"), SeatMakePane)


def test_face_hire_back_returns_to_roster_not_home(isolated_roster, tmp_path):
    """source: shape
    Face chrome ▸ back on the form is cancel, not a trip to the home hub."""
    from xlii.panes.roster import RosterPane

    deck, server, _pane = _face_roster(tmp_path)
    deck.handle({"pane": "roster", "op": "action", "name": "hire"})
    deck.handle({"pane": "roster", "op": "key", "key": "back"})
    assert deck.slot_tuple()[:2] == ("stream", "roster")
    assert deck._hire_return_slot is None
    assert isinstance(deck._dock.slots.get("roster"), RosterPane)
    painted = _pane(server.events("pane_deck")[-1], "roster")
    assert (painted.get("form") or {}).get("plugin") in (None, "roster")   # the roster's cards, not the seat maker
    assert "seat(s)" in painted["title"]


def test_face_hire_cancel_open_pane_returns_to_roster(isolated_roster, tmp_path):
    """source: shape"""
    from xlii.panes.roster import RosterPane

    deck, server, _pane = _face_roster(tmp_path)
    deck.handle({"pane": "roster", "op": "action", "name": "hire"})
    assert deck.open_pane("roster")
    assert deck.slot_tuple()[:2] == ("stream", "roster")
    assert isinstance(deck._dock.slots.get("roster"), RosterPane)
    painted = _pane(server.events("pane_deck")[-1], "roster")
    assert (painted.get("form") or {}).get("plugin") in (None, "roster")   # the roster's cards, not the seat maker


def test_face_successful_hire_returns_to_roster_with_seat(isolated_roster, tmp_path):
    """source: shape"""
    from xlii.panes.roster import RosterPane

    deck, server, _pane = _face_roster(tmp_path)
    deck.handle({"pane": "roster", "op": "action", "name": "hire"})
    with patch("xlii.roster.create_persona"):
        _add("scout", role="looks around")
    deck.note_submitted_command('/seat add scout --role "looks around"')
    deck.finish_hire_flow_if_pending(True)
    deck.send_snapshot()
    assert deck.slot_tuple()[:2] == ("stream", "roster")
    assert isinstance(deck._dock.slots.get("roster"), RosterPane)
    painted = _pane(server.events("pane_deck")[-1], "roster")
    assert (painted.get("form") or {}).get("plugin") in (None, "roster")   # the roster's cards, not the seat maker
    leaves = [r["text"] for r in painted["rows"] if r.get("kind") == "leaf"]
    assert any(t.startswith("scout") for t in leaves)
