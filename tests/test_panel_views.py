"""panel-hub H0 — panel state per hole (proposals/panel-hub.md).

A panel reopens where it was most recently left: one saved view per panel
address per hole, persisted beside the hole tape. Gates: save/restore round
trip, per-hole isolation, a missing/corrupt store opens the panel fresh
(never raises), and navigating WITHIN a panel never restores."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from xlii.panel_views import (
    MAX_VIEWS,
    PanelView,
    PanelViewStore,
    bind_dock,
    capture_view,
    panel_views_path,
)
from xlii.panes import NAVIGATE, Outcome
from xlii.panes.dock import Dock
from xlii.panes.explorer import ExplorerPane


def _proj(root, name="proj"):
    return SimpleNamespace(name=name, project_root=str(root))


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "deep.txt").write_text("deep")
    (root / "a.txt").write_text("a")
    (root / "b.txt").write_text("b")
    return root


@pytest.fixture
def other(tmp_path):
    root = tmp_path / "other"
    root.mkdir()
    (root / "o.txt").write_text("o")
    return root


def _addr(p) -> str:
    return f"file://{p}"


def _at(pane) -> str:
    return str(pane.address).rstrip("/")


# --- the store -----------------------------------------------------------------


def test_store_sits_beside_the_hole_tape(tmp_path):
    """source: shape"""
    root = tmp_path / "p"
    assert panel_views_path(_proj(root)) == (root / ".xlii" / "panel_views.json").resolve()


def test_no_hole_means_memory_only():
    """source: shape"""
    store = PanelViewStore.for_project(None)
    assert not store.persistent and store.path is None
    assert store.put("git://", PanelView(address="git://", select="git://x")) is False
    assert store.get("git://").select == "git://x"


def test_round_trip_persists_every_field(tmp_path):
    """source: spec proposals/panel-hub.md H0 (panel state per hole)"""
    path = tmp_path / "pv.json"
    PanelViewStore(path).put(
        "lint://", PanelView(address="lint://packs", select="lint://packs/a", filter="f", scroll=3)
    )
    v = PanelViewStore(path).get("lint://")
    assert (v.address, v.select, v.filter, v.scroll) == ("lint://packs", "lint://packs/a", "f", 3)
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_per_hole_isolation(tmp_path):
    """source: spec proposals/panel-hub.md H0 (panel state per hole)"""
    a = PanelViewStore.for_project(_proj(tmp_path / "a"))
    b = PanelViewStore.for_project(_proj(tmp_path / "b"))
    a.put("roster://", PanelView(address="roster://", select="roster://howie"))
    assert b.get("roster://") is None
    assert PanelViewStore.for_project(_proj(tmp_path / "a")).get("roster://").select == "roster://howie"


@pytest.mark.parametrize(
    "garbage",
    ["", "not json", "[]", '{"views": 7}', '{"views": {"x": "nope", "y": {"address": 3}, "": {"address": "z://"}}}'],
)
def test_corrupt_store_opens_fresh_and_heals_on_next_write(tmp_path, garbage):
    """source: shape"""
    path = tmp_path / "pv.json"
    path.write_text(garbage)
    store = PanelViewStore(path)
    assert store.get("x") is None and store.keys() == []
    store.put("x", PanelView(address="x://"))
    assert json.loads(path.read_text())["views"]["x"]["address"] == "x://"


def test_missing_store_is_not_created_by_reads(tmp_path):
    """source: shape"""
    path = tmp_path / "nope" / "pv.json"
    store = PanelViewStore(path)
    assert store.get("x") is None
    assert not path.parent.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
def test_unwritable_store_never_raises_and_still_remembers(tmp_path):
    """source: shape"""
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o500)
    try:
        store = PanelViewStore(ro / "pv.json")
        assert store.put("x", PanelView(address="x://")) is False
        assert store.get("x").address == "x://"
    finally:
        ro.chmod(0o700)


def test_store_bounds_its_size_by_recency(tmp_path):
    """source: shape"""
    store = PanelViewStore(tmp_path / "pv.json")
    for i in range(MAX_VIEWS + 10):
        store.put(f"k{i}://", PanelView(address=f"k{i}://", at=float(i)))
    assert len(store.keys()) == MAX_VIEWS
    assert store.get("k0://") is None
    assert store.get(f"k{MAX_VIEWS + 9}://") is not None


def test_forget_drops_and_persists(tmp_path):
    """source: shape"""
    path = tmp_path / "pv.json"
    store = PanelViewStore(path)
    store.put("x", PanelView(address="x://"))
    assert store.forget("x") is True
    assert store.forget("x") is False
    assert PanelViewStore(path).get("x") is None


def test_capture_view_reads_selection_and_optional_extras(tree):
    """source: shape"""
    pane = ExplorerPane()
    pane.mount(_addr(tree), select=_addr(tree / "b.txt"))
    v = capture_view(pane)
    assert _at(v) == _addr(tree) and v.select.endswith("b.txt") and (v.filter, v.scroll) == ("", 0)

    class _Filtering:
        address = "lint://"

        def selection(self):
            return SimpleNamespace(address="lint://packs/a")

        def view_state(self):
            return {"filter": "recipe", "scroll": 7}

    v = capture_view(_Filtering())
    assert (v.select, v.filter, v.scroll) == ("lint://packs/a", "recipe", 7)
    assert capture_view(SimpleNamespace(address="")) is None


# --- the Dock: save on leave, restore on open -----------------------------------


def test_dock_without_a_store_is_todays_behaviour(tree, other):
    """source: shape"""
    d = Dock()
    d.open_address(_addr(tree), slot="A")
    d.dispatch(Outcome(NAVIGATE, address=_addr(tree / "sub")), from_slot="A")
    d.open_address(_addr(other), slot="A")
    pane = d.open_address(_addr(tree), slot="A")
    assert _at(pane) == _addr(tree)
    assert d.view_store is None and d.save_views() == 0


def test_panel_reopens_where_it_was_left(tree, other, tmp_path):
    """source: spec proposals/panel-hub.md H0 (panel state per hole)"""
    store = PanelViewStore(tmp_path / "pv.json")
    d = Dock()
    d.set_view_store(store)
    d.open_address(_addr(tree), slot="A")
    key = d._slot_keys["A"]  # the normalized entry address is the store key
    d.dispatch(Outcome(NAVIGATE, address=_addr(tree / "sub")), from_slot="A")
    # Another panel enters the slot → the files panel leaves → its view is saved.
    d.open_address(_addr(other), slot="A")
    assert _at(store.get(key)) == _addr(tree / "sub")
    # Entering the files panel again lands in sub/, not at the root.
    pane = d.open_address(_addr(tree), slot="A")
    assert isinstance(pane, ExplorerPane) and _at(pane) == _addr(tree / "sub")


def test_selection_survives_leave_and_reopen(tree, other, tmp_path):
    """source: invariant selection survives leave and reopen"""
    d = Dock()
    d.set_view_store(PanelViewStore(tmp_path / "pv.json"))
    pane = d.open_address(_addr(tree), slot="A")
    pane.mount(pane.address, select=_addr(tree / "b.txt"))
    d.open_address(_addr(other), slot="A")
    again = d.open_address(_addr(tree), slot="A")
    assert again.selection().address.endswith("b.txt")


def test_navigating_within_a_panel_never_restores(tree, other, tmp_path):
    """source: shape
    Stepping back to the parent is navigation, not a reopen — it must not spring
    the pane back into the folder it just left (the loop H0 has to avoid)."""
    d = Dock()
    d.set_view_store(PanelViewStore(tmp_path / "pv.json"))
    d.open_address(_addr(tree), slot="A")
    d.dispatch(Outcome(NAVIGATE, address=_addr(tree / "sub")), from_slot="A")
    up = d.open_address(_addr(tree), slot="A")  # the TUI's _step_back shape
    assert _at(up) == _addr(tree)
    # And the latest view (the root) is what a later reopen gets — not sub/.
    d.open_address(_addr(other), slot="A")
    assert _at(d.open_address(_addr(tree), slot="A")) == _addr(tree)


def test_stale_view_is_forgotten_and_opens_fresh(tree, tmp_path):
    """source: shape"""
    store = PanelViewStore(tmp_path / "pv.json")
    key = _addr(tree)
    store.put(key, PanelView(address=_addr(tree / "gone"), select=""))
    d = Dock()
    d.set_view_store(store)
    pane = d.open_address(key, slot="A")
    assert _at(pane) == _addr(tree)
    assert store.get(key) is None  # forgotten, not retried


def test_view_that_crossed_schemes_is_refused(tree, tmp_path):
    """source: shape"""
    store = PanelViewStore(tmp_path / "pv.json")
    d = Dock()
    d.set_view_store(store)
    first = d.open_address(_addr(tree), slot="A")
    key = d._slot_keys["A"]
    store.put(key, PanelView(address="home://", select=""))
    d.open_address("home://", slot="A")
    pane = d.open_address(_addr(tree), slot="A")
    assert isinstance(pane, ExplorerPane) and _at(pane) == _addr(tree)
    assert first is not pane


def test_save_views_flushes_mounted_panes(tree, tmp_path):
    """source: spec proposals/panel-hub.md H0 (panel state per hole)"""
    store = PanelViewStore(tmp_path / "pv.json")
    d = Dock()
    d.set_view_store(store)
    d.open_address(_addr(tree), slot="A")
    d.dispatch(Outcome(NAVIGATE, address=_addr(tree / "sub")), from_slot="A")
    assert d.save_views() == 1
    assert _at(store.get(d._slot_keys["A"])) == _addr(tree / "sub")


def test_place_saves_the_outgoing_pane_and_has_no_key_of_its_own(tree, other, tmp_path):
    """source: shape"""
    store = PanelViewStore(tmp_path / "pv.json")
    d = Dock()
    d.set_view_store(store)
    d.open_address(_addr(tree), slot="A")
    key = d._slot_keys["A"]
    d.dispatch(Outcome(NAVIGATE, address=_addr(tree / "sub")), from_slot="A")
    built = ExplorerPane()
    built.mount(_addr(other))
    d.place("A", built)
    assert _at(store.get(key)) == _addr(tree / "sub")
    assert "A" not in d._slot_keys and d.save_views() == 0


def test_view_persists_across_docks_the_reconnect_story(tree, other, tmp_path):
    """source: spec proposals/panel-hub.md H0 (panel state per hole)"""
    path = tmp_path / "pv.json"
    d1 = Dock()
    d1.set_view_store(PanelViewStore(path))
    d1.open_address(_addr(tree), slot="A")
    d1.dispatch(Outcome(NAVIGATE, address=_addr(tree / "sub")), from_slot="A")
    d1.save_views()  # the surface going away
    d2 = Dock()
    d2.set_view_store(PanelViewStore(path))
    assert _at(d2.open_address(_addr(tree), slot="A")) == _addr(tree / "sub")


def test_bind_dock_picks_the_hole_store(tree, tmp_path):
    """source: spec proposals/panel-hub.md H0 (panel state per hole)"""
    d = Dock()
    store = bind_dock(d, _proj(tree))
    assert store is d.view_store and store.path == (tree / ".xlii" / "panel_views.json").resolve()
    d2 = Dock()
    assert bind_dock(d2, None).path is None
    assert bind_dock(SimpleNamespace(), _proj(tree)) is None  # no set_view_store → untouched
