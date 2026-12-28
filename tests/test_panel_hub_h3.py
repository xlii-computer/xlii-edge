"""panel-hub H3 — TUI parity + hidable chrome (proposals/panel-hub.md).

1. TUI: a row chosen from the F2 hub opens OVER the transcript; the next
   input (an ask also folds → H1's ↩ row) or a collapse brings the tape back.
2. The top menu is optional chrome on both surfaces (Options → Top menu, the
   config pane's row, ≡ in the hub); the hub key / swipe never depend on it.
3. Every hub row IS a command: the audit pins HOME_CATALOG against the
   `/panel` vocabulary on both surfaces.

Gate: hidden-menu mode still reaches the hub; every hub row maps to a command."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


from tests.test_dock_surface_app import _app, _tree
from tests.test_face_panes import _deck
from tests.test_serve_face import _fake_state
from xlii.face_panes import STREAM_VIEW
from xlii.face_panes.views import pane_for_panel_command
from xlii.home_catalog import HOME_CATALOG, HomeEntry, entry_for_address
from xlii.panel_views import is_panel_turn
from xlii.panes import NAVIGATE, RETARGET_SLOT, ENQUEUE_TURN, Outcome
from xlii.transcript import load_recent_turns

ASSETS = Path(__file__).resolve().parents[1] / "xlii" / "face_assets"

# The hub words the TUI's /panel does not accept yet (its _PANEL_TARGETS table).
# A word leaving this set (fixed) or entering it (a new bypass) fails the audit
# so the drift is seen, not silent. Recorded in proposals/panel-hub.md H3.
TUI_PANEL_GAPS = frozenset({"canvas", "config", "install", "jidmake", "plugins"})


# --- 3. the audit: every hub row maps to a command ------------------------------------


def test_every_hub_row_has_a_command_that_the_face_panel_command_accepts():
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    for e in HOME_CATALOG:
        cmd = e.command_line()
        assert cmd.startswith("/panel "), (e.label, cmd)
        if e.pane == STREAM_VIEW:
            assert cmd == "/panel off"
            continue
        assert pane_for_panel_command(cmd) == e.pane, (e.label, cmd)


def test_the_panel_command_is_registered():
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    from xlii.commands import find_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    assert find_repl_command("/panel", "code") is not None


def test_tui_panel_vocabulary_gaps_are_pinned():
    """source: shape"""
    from xlii.repl_cmds.file_tab import _PANEL_TARGETS

    words = {e.command_line().split()[1] for e in HOME_CATALOG if e.pane != STREAM_VIEW}
    assert words - set(_PANEL_TARGETS) == set(TUI_PANEL_GAPS)


def test_command_line_rules():
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    assert HomeEntry("x", "x", "stream", pane="stream").command_line() == "/panel off"
    assert HomeEntry("x", "files", "file://.", pane="explorer").command_line() == "/panel files"
    assert HomeEntry("x", "git", "git://", pane="git").command_line() == "/panel git"
    assert HomeEntry("x", "y", "y://", pane="y", command="/switch").command_line() == "/switch"
    assert HomeEntry("x", "y", "y://").command_line() == ""


def test_entry_for_address_by_target_scheme_and_alias():
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    assert entry_for_address("git://").pane == "git"
    assert entry_for_address("file:///tmp/x").pane == "local"     # Files became Local (this box)
    assert entry_for_address("remote://").label == "Network / nodes"
    assert entry_for_address("mark://").pane == "bookmarks"
    assert entry_for_address("nosuch://") is None and entry_for_address("") is None


def test_pane_for_panel_command_uses_the_alias_tables_and_refuses_the_rest():
    """source: invariant pane for panel command uses the alias tables and refuses the rest"""
    assert pane_for_panel_command("/panel files") == "explorer"
    assert pane_for_panel_command("/panel grid") == "evalgrid"
    assert pane_for_panel_command("/panel off") == ""
    assert pane_for_panel_command("/switch") == "" and pane_for_panel_command("") == ""


def _armed(tmp_path, posture="chat"):
    deck, server, state = _deck(tmp_path)
    server.posture = posture
    server.folds: list[str] = []
    server.panel_fold_back = lambda address: server.folds.append(address) or True
    return deck, server, state


def test_face_hub_rows_carry_their_command_and_open_through_it(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    deck, server, _ = _armed(tmp_path)
    rows = deck.hub_catalog()
    assert all(r["command"].startswith("/panel") for r in rows)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_from_hub("local://") is True          # `/panel local` → this box
    assert deck.slot_tuple()[0] == "local"
    deck.restore_tape()
    # The resolver is the only door: a command that resolves to nothing opens nothing.
    monkeypatch.setattr("xlii.face_panes.views.pane_for_panel_command", lambda cmd: "")
    assert deck.open_from_hub("git://") is False and deck._takeover is None


# --- 2. the top menu is optional chrome; the hub is not -------------------------------


def test_chrome_state_carries_the_menubar_pref():
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    from xlii.turn_events import ChromeState

    assert ChromeState().face_menubar is True


def test_server_routes_set_face_menubar_and_persists_it(tmp_path):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    saved: list[int] = []
    server.state.cfg = SimpleNamespace(face_menubar=True, save=lambda: saved.append(1))
    server._dispatch_client_message("set_face_menubar", {"type": "set_face_menubar", "visible": False},
                                    conn_glass=False, mode="full")
    assert server.state.cfg.face_menubar is False and saved


def test_config_pane_row_flips_the_pref_and_reaches_the_live_bar(tmp_path):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    applied: list[bool] = []
    cfg = SimpleNamespace(face_menubar=True, save=lambda: None)
    st = SimpleNamespace(cfg=cfg, project=None, agent=SimpleNamespace(session=None),
                         _apply_face_menubar=lambda on: applied.append(on))
    prev = active_session.set_active_session(st)
    try:
        pane = FaceConfigPane()
        pane.mount("faceconfig://")
        labels = [r.text for r in pane.render().rows]
        assert any(t.startswith("tui top menu · visible") for t in labels)
        pane._cycle("menubar")
        assert cfg.face_menubar is False and applied == [False]
        assert pane._choices_for("cycle:menubar")[1] == "hidden"
        pane._set("menubar", "visible")
        assert cfg.face_menubar is True and applied == [False, True]
    finally:
        active_session.set_active_session(prev)


def test_tui_options_row_and_f2_survive_a_hidden_menu(tmp_path):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)
    The gate: hidden-menu mode still reaches the hub. F2 is dispatched on the
    app, never through the bar, so hiding the bar changes nothing for it."""
    app, st = _app(_tree(tmp_path))
    st.cfg = SimpleNamespace(face_menubar=False, save=lambda: None)
    rows = {i[0]: i[1] for i in app._menu_items("Options")}
    assert rows["opt:menubar"] == "  Top menu: hidden"
    opened: list[int] = []
    app.action_home_panel = lambda: opened.append(1)
    app._handle_fkey("f2")
    assert opened == [1]


# --- 1. TUI: hub rows open over the transcript; fold-back writes the row ----------------


def test_hub_row_target_only_for_rows_leaving_the_hub():
    """source: invariant hub row target only for rows leaving the hub"""
    from xlii.tui.dock_surface import hub_row_target

    home = SimpleNamespace(address=SimpleNamespace(scheme="home"))
    git = SimpleNamespace(address=SimpleNamespace(scheme="git"))
    assert hub_row_target(home, Outcome(NAVIGATE, "git://")) == "git://"
    assert hub_row_target(home, Outcome(RETARGET_SLOT, "tasks://")) == "tasks://"
    assert hub_row_target(home, Outcome(NAVIGATE, "home://files")) == ""
    assert hub_row_target(home, Outcome(NAVIGATE, "stream")) == ""
    assert hub_row_target(home, Outcome(ENQUEUE_TURN, "git://", text="x")) == ""
    assert hub_row_target(git, Outcome(NAVIGATE, "git://sub")) == ""
    assert hub_row_target(None, Outcome(NAVIGATE, "git://")) == ""


def test_tui_takeover_and_fold_back_write_the_row(tmp_path):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    app, st = _app(_tree(tmp_path))
    assert app._restore_tape() is False                  # nothing to restore
    app._hub_row_opened("git://")
    assert app._tape_takeover == "git://"
    assert app._restore_tape(fold=False) is True         # a command: tape back, no row
    assert not (tmp_path / ".xlii" / "turns").exists()
    app._hub_row_opened("git://")
    assert app._restore_tape(fold=True) is True          # an ask / a collapse: the ↩ row
    turns = load_recent_turns(tmp_path / ".xlii" / "turns", 5)
    assert len(turns) == 1 and is_panel_turn(turns[0])
    assert app._restore_tape(fold=True) is False         # once


def test_tui_hide_panel_folds_back(tmp_path):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    app, st = _app(_tree(tmp_path))
    app._hub_row_opened("tasks://")
    app.hide_panel()
    assert app._tape_takeover == "" and is_panel_turn(load_recent_turns(tmp_path / ".xlii" / "turns", 5)[0])


def test_tui_ask_rule_matches_the_face(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)"""
    app, st = _app(_tree(tmp_path))
    assert app._is_ask_line("/panel git") is False
    assert app._is_ask_line("!ls") is False
    assert app._is_ask_line("?> explain") is False
    assert app._is_ask_line("?why is this red") is True
    monkeypatch.setattr("xlii.status.frame_mode", lambda s: ("chat", "magenta"))
    assert app._is_ask_line("what changed?") is True
    monkeypatch.setattr("xlii.status.frame_mode", lambda s: ("code", "green"))
    assert app._is_ask_line("ls -la") is False


# --- the glass -----------------------------------------------------------------------------


def test_face_menubar_toggle_and_hub_way_back_are_wired():
    """source: shape
    The face's top menu is a show-while-used menu (owner, 2026-09-30): at
    rest the chips sit where the titles were; ≡ (on the bar or in the hub)
    shows the titles for at least 10 s and while in use. The Options item
    that hid the bar is gone on the face; the TUI keeps `face_menubar`."""
    app = (ASSETS / "js" / "app.js").read_text()
    for needle in ("function applyMenubar()", "const MENU_PEEK_MS = 10000;", "function setMenuPeek(on)",
                   "window.__xliiSetMenubarVisible = setMenubarVisible",
                   "window.__xliiToggleMenuPeek = () => setMenuPeek(!menuPeeking);"):
        assert needle in app, needle
    assert "ev.face_menubar" not in app and "set_face_menubar" not in app
    check = app.split("function menuPeekCheck() {", 1)[1].split("\n}\n", 1)[0]
    assert "now - menuPeekAt < MENU_PEEK_MS" in check and "menuNavigating()" in check
    assert "now - menuTouchAt < MENU_IDLE_MS" in check
    menu = (ASSETS / "js" / "menubar.js").read_text()
    assert "opt:menubar" not in menu
    assert "window.__xliiToggleMenuPeek()" in menu
    panes = (ASSETS / "js" / "panes.js").read_text()
    assert 'hub.querySelector(".hub-menu")' in panes and "r.command" in panes
    html = (ASSETS / "index.html").read_text()
    assert 'class="hub-menu"' in html
    css = (ASSETS / "css" / "face.css").read_text()
    # at rest the titles are collapsed and the chip row shows; a peek swaps them
    assert '#menubar[data-menu="collapsed"] .menu-strip' in css
    assert '#menubar[data-menu="collapsed"] .menu-hud { display: flex; }' in css
    assert 'bar.dataset.menu = menuPeeking ? "peek" : "collapsed";' in app and "bar.hidden = false" in app
    assert '"menu-restore"' in menu
    # the trail is appended BEFORE the restore button is inserted ahead of it —
    # the reverse order throws and the switch/chips never land (caught live).
    assert menu.index("this.root.appendChild(this._trail);") < menu.index(
        "this.root.insertBefore(this._restoreEl, this._trail);")
    # F2 → the hub is dispatched on the document, not through the bar.
    assert 'if (k === "f2")' in app and "deck.toggleHub()" in app


def test_server_has_the_menubar_verb():
    """source: shape"""
    src = (Path(__file__).resolve().parents[1] / "xlii" / "serve_face" / "server.py").read_text()
    assert 'elif kind == "set_face_menubar":' in src


def test_tui_back_at_a_scheme_root_folds_the_panel_back(tmp_path):
    """source: spec proposals/panel-hub.md H3 (TUI parity, hidable chrome)
    H6 parity: ◂ back at a scheme root hides the panel (the ↩ row) instead
    of walking to home://."""
    from xlii.tui.dock_surface import back_bottoms_out

    app, st = _app(_tree(tmp_path))
    app._hub_row_opened("tasks://")
    assert back_bottoms_out(app) is True
    assert app._tape_takeover == "" and is_panel_turn(load_recent_turns(tmp_path / ".xlii" / "turns", 5)[0])
    assert back_bottoms_out(None) is False
