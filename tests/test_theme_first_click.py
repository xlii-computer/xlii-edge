"""V8 theme-first-click — first-open overlay identity vs rebuilt pane instances.

The named window is ``stale-overlay-vs-empty-slot-focus``: a client-only skins
overlay occupies visual slot b; the server slot is still empty. First click
mousedown sends ``focus_slot: b``; the server answers ``pane_focus: ""`` (the
close-dock signal). The old client keyed overlay visibility on
``openPane === local.id``, so that empty focus closed the picker and the theme
never applied. Second open does not send ``focus_slot`` because ``focusSlot``
is already ``b``.

A first-click debounce is paper. The fix is overlay identity independent of
server pane_focus, plus refusing ``pane_action`` aimed at a previous Dock
generation.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from xlii import active_session
from xlii.face_panes import STREAM_VIEW
from xlii.face_panes.click_identity import (
    STALE_DOCK_GEN_WINDOW,
    overlay_focus_is_stale,
    overlay_is_open,
    overlay_visible_coupled_to_open_pane,
    pane_action_is_stale,
)

from tests.test_face_assets import ASSETS
from tests.test_face_panes import _deck, _pane


@pytest.fixture(autouse=True)
def _ambient_session():
    prev = active_session.set_active_session(None)
    yield
    active_session.set_active_session(prev)


def test_overlay_identity_is_not_open_pane():
    """source: shape
    Old predicate vs new: empty pane_focus nulls openPane."""
    local = {"id": "skins"}
    assert overlay_visible_coupled_to_open_pane(local, "skins") is True
    assert overlay_visible_coupled_to_open_pane(local, None) is False
    assert overlay_is_open(local) is True
    assert overlay_is_open(None) is False


def test_first_open_focus_empty_slot_emits_empty_pane_focus(tmp_path):
    """source: shape
    Evidence: first-open mousedown on overlay slot b → pane_focus ''."""
    deck, server, _ = _deck(tmp_path)
    a, b, focus = deck.slot_tuple()
    assert a == STREAM_VIEW
    assert not b
    assert focus == "a"
    server.sent.clear()
    deck.focus_slot("b")
    focuses = [
        e for e in server.sent
        if isinstance(e, dict) and e.get("type") == "pane_focus"
    ]
    assert focuses and focuses[-1].get("pane") == ""
    assert overlay_focus_is_stale(
        local_id="skins",
        local_slot="b",
        server_slots={"a": a, "b": b or ""},
        resolve_pane=focuses[-1]["pane"],
    )
    slots = [
        e for e in server.sent
        if isinstance(e, dict) and e.get("type") == "slot_state"
    ]
    assert slots and "slot_gen" in slots[-1] and "dock_gen" in slots[-1]


def test_ensure_pane_already_packed_keeps_dock_gen(tmp_path):
    """source: shape"""
    deck, _server, _ = _deck(tmp_path, "home")
    assert deck.ensure_pane("home")
    deck.send_snapshot()
    gen = deck._dock_gen
    key = deck._mounted_for
    assert gen >= 1
    assert deck.ensure_pane("home")
    assert deck._mounted_for is key
    assert deck._dock_gen == gen


def test_ensure_pane_new_extra_bumps_dock_gen(tmp_path):
    """source: shape
    First open of a sticky extra reconstructs the Dock (new pane instances)."""
    deck, _server, _ = _deck(tmp_path, "code")
    deck.send_snapshot()
    gen = deck._dock_gen
    assert deck.ensure_pane("config")
    deck._ensure_dock()
    assert deck._dock_gen == gen + 1
    assert deck._dock.slots.get("config") is not None


def test_stale_dock_gen_does_not_run_config_enter(tmp_path):
    """source: shape
    Regression that fails on the old code: Enter from a pre-rebuild
    pane instance must not cycle the freshly-mounted config pane."""
    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        tui_panel_side="left", hub_side="left", panel_width_pct=50,
        save=lambda: None,
    )
    deck, server, state = _deck(tmp_path, "code")
    state.cfg = cfg
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    assert deck.ensure_pane("config")
    deck.send_snapshot()
    gen = deck._dock_gen
    pane = deck._dock.slots["config"]
    iid = id(pane)
    snap = server.events("pane_deck")[-1]
    assert snap["dock_gen"] == gen
    cfg_pane = _pane(snap, "config")
    assert cfg_pane.get("pane_iid")
    idx = next(
        i for i, r in enumerate(cfg_pane["rows"])
        if (r.get("address") or "").endswith("/hubside")
    )
    deck._mounted_for = None
    deck._ensure_dock()
    assert deck._dock_gen != gen
    assert id(deck._dock.slots["config"]) != iid
    deck.handle({
        "pane": "config", "op": "select", "index": idx,
        "dock_gen": gen, "pane_iid": str(iid),
    })
    deck.handle({
        "pane": "config", "op": "key", "key": "enter",
        "dock_gen": gen, "pane_iid": str(iid),
    })
    assert cfg.hub_side == "left"
    assert any(t["window"] == STALE_DOCK_GEN_WINDOW for t in deck._click_trace)
    assert pane_action_is_stale(gen, deck._dock_gen, str(iid),
                                str(id(deck._dock.slots["config"])))


def test_fresh_dock_gen_still_runs_config_enter(tmp_path):
    """source: shape"""
    cfg = SimpleNamespace(
        retrieval_mode="hybrid", fabric_pull_interval_s=900,
        orchestrator=lambda: "m", chat=lambda: "m", worker=lambda: "m",
        tui_panel_side="left", hub_side="left", panel_width_pct=50,
        save=lambda: None,
    )
    deck, server, state = _deck(tmp_path, "code")
    state.cfg = cfg
    state.agent = SimpleNamespace(
        session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None),
        cfg=cfg,
    )
    assert deck.ensure_pane("config")
    deck.send_snapshot()
    snap = server.events("pane_deck")[-1]
    cfg_pane = _pane(snap, "config")
    idx = next(
        i for i, r in enumerate(cfg_pane["rows"])
        if (r.get("address") or "").endswith("/hubside")
    )
    pane = deck._dock.slots["config"]
    deck.handle({
        "pane": "config", "op": "select", "index": idx,
        "dock_gen": deck._dock_gen, "pane_iid": str(id(pane)),
    })
    deck.handle({
        "pane": "config", "op": "key", "key": "enter",
        "dock_gen": deck._dock_gen, "pane_iid": str(id(pane)),
    })
    assert cfg.hub_side == "right"


def test_pane_identity_js_first_open_window(tmp_path):
    """source: shape
    Executable pin of the client contract. Fails if overlay visibility is
    coupled to openPane again (the old first-click close)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    ident = (ASSETS / "js/pane_identity.js").resolve()
    script = tmp_path / "theme_first_click.mjs"
    script.write_text(
        "import {\n"
        "  overlayIsOpen, overlayVisibleCoupledToOpenPane,\n"
        "  shouldSendFocusSlot, shouldApplyPaneFocus,\n"
        "  overlayFocusIsStale, paneActionIsStale, clickSendIdentity, localPanelSlot, panelOpenSlot,\n"
        "  STALE_OVERLAY_WINDOW, STALE_DOCK_GEN_WINDOW,\n"
        "} from " + json.dumps(str(ident)) + ";\n"
        + r"""
if (STALE_OVERLAY_WINDOW !== "stale-overlay-vs-empty-slot-focus") process.exit(2);
if (STALE_DOCK_GEN_WINDOW !== "stale-dock-gen-vs-rebuilt-pane-instance") process.exit(3);

const firstOpen = {
  local: { id: "skins" },
  localSlot: "b",
  localToken: 1,
  openPane: "skins",
  slots: { a: "stream", b: "" },
  focusSlot: "a",
  dockGen: 1,
  slotGen: 1,
};
const send = clickSendIdentity(firstOpen, { paneId: "skins", address: "skin:light" });
if (send.localId !== "skins" || send.localSlot !== "b") process.exit(4);
if (shouldSendFocusSlot(firstOpen, "b") !== false) process.exit(5);
if (shouldSendFocusSlot(firstOpen, "a") !== true) process.exit(6);

// Server resolves focus_slot b against empty occupancy → pane_focus "".
const resolve = { paneId: "", slots: { a: "stream", b: "" } };
if (!overlayFocusIsStale(send, resolve)) process.exit(7);

// Old client: empty focus nulls openPane → overlay gone (the close).
const afterEmptyFocus = { ...firstOpen, openPane: null };
if (overlayVisibleCoupledToOpenPane(afterEmptyFocus) !== false) process.exit(8);
if (overlayIsOpen(afterEmptyFocus) !== true) process.exit(9);
if (shouldApplyPaneFocus(afterEmptyFocus) !== false) process.exit(10);

if (paneActionIsStale(1, 2, "old", "new") !== true) process.exit(11);
if (paneActionIsStale(2, 2, "x", "x") !== false) process.exit(12);
if (paneActionIsStale(null, 2, "old", "new") !== false) process.exit(13);

// panel-hub H6 (2026-09-28): the Themes picker is a panel — it covers the tape's
// slot, or the panel already holding it, never the empty side beside them.
const pick = (slots, extra = {}) => localPanelSlot({ slots, slotPin: { a: false, b: false }, focusSlot: "a", ...extra });
// panel-hub 2026-09-28: the client-only overlay prefers an EMPTY slot first —
// its click-identity contract needs local_slot=b against a blank server slot.
// Sitting it ON the live stream made the stream read as a dismissing occupant
// (first click swallowed, cannot close). So: empty side first; cover a slot
// only when BOTH are full.
if (pick({ a: "stream", b: "" }) !== "b") process.exit(20);               // tape in a, b empty → the empty b
if (pick({ a: "config", b: "" }) !== "b") process.exit(21);              // a takeover in a, b empty → the empty b
if (pick({ a: "", b: "stream" }) !== "a") process.exit(22);              // stream in b, a empty → the empty a
if (pick({ a: "stream", b: "git" }) !== "a") process.exit(23);          // BOTH full → cover the tape's slot
if (pick({ a: "stream", b: "" }, { slotPin: { b: true } }) !== "a") process.exit(24);  // b empty but pinned → a
if (pick({ a: "explorer", b: "git" }, { focusSlot: "b" }) !== "b") process.exit(25);   // both full, no tape → focused
if (pick({ a: "explorer", b: "git" }, { focusSlot: "b", slotPin: { b: true } }) !== "a") process.exit(26);
if (pick({ a: "stream:peek", b: "" }) !== "b") process.exit(27);        // peek tape in a, b empty → the empty b

// 2026-09-29: the click-time skeleton uses the SERVER's takeover rule
// (deck.open_panel) — it painted a third column, then snapped into place.
const open = (slots, id, extra = {}) => panelOpenSlot({ slots, slotPin: { a: false, b: false }, focusSlot: "a", ...extra }, id);
if (open({ a: "stream", b: "" }, "git") !== "a") process.exit(40);            // solo tape → take it over
if (open({ a: "", b: "stream" }, "git") !== "b") process.exit(41);
if (open({ a: "stream", b: "git" }, "roster") !== "a") process.exit(42);      // tape | pane → the tape's slot
if (open({ a: "stream", b: "git" }, "git") !== "b") process.exit(43);         // already showing → there
if (open({ a: "stream", b: "" }, "git", { slotPin: { a: true } }) !== "b") process.exit(44);  // pinned tape → beside
if (open({ a: "config", b: "" }, "install") !== "a") process.exit(45);        // a takeover in progress → replace it
if (open({ a: "explorer", b: "git" }, "tasks", { focusSlot: "b" }) !== "b") process.exit(46);   // no tape → focused pane
if (open({ a: "explorer", b: "git" }, "tasks", { focusSlot: "b", slotPin: { b: true } }) !== "a") process.exit(47);
console.log("ok");
""",
        encoding="utf-8",
    )
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "ok" in r.stdout
