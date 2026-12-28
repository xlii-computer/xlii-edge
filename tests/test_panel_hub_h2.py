"""panel-hub H2 — a panel takes over the tape, temporarily (proposals/panel-hub.md
§1–§2). Opening a hub row swaps the tape's slot to the panel; the next input
(with H1's ↩ row when it was an ask) or a collapse swaps the tape back. The
hub itself is a sidebar on the desk and an edge drawer on the phone, fed by
the same HOME_CATALOG on every slot_state.

Gate: a question submitted with a panel open lands on the tape with the answer
visible; the drawer gesture opens the hub at phone width."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from tests.test_face_panes import _deck
from tests.test_serve_face import _fake_state
from xlii.face_panes import STREAM_VIEW

ASSETS = Path(__file__).resolve().parents[1] / "xlii" / "face_assets"


def _armed(tmp_path, posture="chat"):
    deck, server, state = _deck(tmp_path)
    server.posture = posture
    server.folds: list[str] = []
    server.panel_fold_back = lambda address: server.folds.append(address) or True
    return deck, server, state


def _last_slots(server):
    return [e for e in server.sent if e.get("type") == "slot_state"][-1]


# --- takeover -----------------------------------------------------------------------


def test_hub_row_takes_over_the_tapes_slot_and_writes_nothing(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_from_hub("git://") is True
    assert deck.slot_tuple() == ("git", "", "a")
    assert deck._takeover == {"slot": "a", "pane": "git"}
    assert server.folds == []                      # opening never folds
    assert server.events("pane_deck")               # the panel was projected
    hub = _last_slots(server)["hub"]
    assert next(r for r in hub if r["pane"] == "git")["open"] is True
    assert next(r for r in hub if r["pane"] == STREAM_VIEW)["open"] is False


def test_question_while_taken_over_lands_on_the_tape_with_the_row_before_it(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    The gate: ask with a panel open → the tape is back (answer visible) and
    exactly one ↩ row was written, before the user turn."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    deck.open_from_hub("git://")
    deck.note_submitted_command("what changed?")
    assert deck.slot_tuple()[0] == STREAM_VIEW and deck.stream_mounted()
    assert deck._takeover is None
    assert server.folds == ["git://"]


def test_a_command_brings_the_tape_back_without_a_row(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    deck.open_from_hub("git://")
    deck.note_submitted_command("/panel roster")
    assert deck.stream_mounted() and server.folds == []


def test_collapse_gives_the_slot_back_to_the_tape(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "explorer", "a"
    deck.open_from_hub("git://")
    assert deck.slot_tuple()[:2] == ("git", "explorer")
    deck.close_slot("a")
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "explorer")   # never to nothing
    assert server.folds == ["git://"]


def test_restore_closes_the_panel_when_the_tape_already_shows_next_door(tmp_path):
    """source: shape"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "explorer", "a"
    deck.open_from_hub("git://")
    deck._slot_b = STREAM_VIEW                     # the user put the tape in b meanwhile
    deck.note_submitted_command("hello")
    assert deck.slot_tuple()[:2] == ("", STREAM_VIEW)


def test_already_open_beside_the_tape_just_focuses(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "git", "a"
    assert deck.open_from_hub("git://") is True
    assert deck.slot_tuple() == (STREAM_VIEW, "git", "b") and deck._takeover is None


def test_no_visible_tape_replaces_the_focused_pane_never_adds_a_column(tmp_path):
    """source: invariant no visible tape replaces the focused pane never adds a column"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = "explorer", "git", "b"
    deck.open_from_hub("tasks://")
    assert deck.slot_tuple() == ("explorer", "tasks", "b") and deck._takeover is None
    deck._slot_pin["b"] = True                          # the focused one is pinned → the other pane goes
    assert deck.open_panel("roster") is True
    assert deck.slot_tuple() == ("roster", "tasks", "a") and deck._takeover is None


def test_pinned_tape_is_not_taken_over(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    deck._slot_pin["a"] = True
    deck.open_from_hub("git://")
    assert deck._takeover is None and STREAM_VIEW in deck.slot_tuple()[:2]


def test_stream_row_and_hub_row_are_not_takeovers(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_from_hub("home://") is False
    deck.open_from_hub("git://")
    assert deck.open_from_hub("stream") is True    # "Home Stream" = give the tape back
    assert deck.slot_tuple()[0] == STREAM_VIEW and deck._takeover is None


def test_html_slot_pane_takes_over_too(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    A closed-HTML pane on the hub (Install node) takes the slot like a list pane."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_from_hub("install://") is True
    assert deck.slot_tuple()[0] == "install"
    deck.note_submitted_command("what does stamping a limb do?")
    assert deck.slot_tuple()[0] == STREAM_VIEW and server.folds == ["install://"]


def test_an_address_the_hub_does_not_list_is_refused(tmp_path):
    """source: invariant an address the hub does not list is refused"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_from_hub("nosuch://") is False and deck._takeover is None


def test_restore_is_quiet_without_a_takeover_or_after_the_user_moved_on(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    assert deck.restore_tape() is False
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    deck.open_from_hub("git://")
    deck._slot_a = "tasks"                          # dropdown moved the slot on
    assert deck.restore_tape() is False and deck._takeover is None


# --- the hub rows ---------------------------------------------------------------------


def test_hub_catalog_is_home_catalog_with_open_flags(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    from xlii.home_catalog import HOME_CATALOG

    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "git", "a"
    rows = deck.hub_catalog()
    assert [r["address"] for r in rows] == [e.target for e in HOME_CATALOG]
    assert rows[0]["pane"] == STREAM_VIEW and rows[0]["open"] is True
    git = next(r for r in rows if r["pane"] == "git")
    assert git["open"] is True and git["label"] == "Git" and git["section"] == "project"
    assert all(r["hint"] is not None and r["slug"] for r in rows)


def test_hub_catalog_is_cut_to_the_phone_glass(tmp_path):
    """source: shape"""
    from xlii.serve_face.glass import phone_pane_allow

    deck, server, _ = _armed(tmp_path)
    desk = deck.hub_catalog()
    server.view_posture = "phone"
    phone = deck.hub_catalog()
    allow = phone_pane_allow(preview=False)
    assert 0 < len(phone) < len(desk)
    assert all(r["pane"] == STREAM_VIEW or r["pane"] in allow for r in phone)
    assert deck.open_from_hub("install://") is False   # not on the glass → refused, said so
    assert any(e.get("type") == "error" for e in server.sent)


def test_hub_rides_every_slot_state(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck.set_slot("b", "git")
    ev = _last_slots(server)
    assert isinstance(ev["hub"], list) and ev["hub"]


# --- the wire ------------------------------------------------------------------------------


def test_hub_open_is_a_glass_verb():
    """source: shape"""
    from xlii.serve_face.glass import GLASS_FULL_VERBS, GLASS_PREVIEW_VERBS

    assert "hub_open" in GLASS_FULL_VERBS and "hub_open" in GLASS_PREVIEW_VERBS


def test_server_routes_hub_open_to_the_deck(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = lambda obj: sent.append(obj)
    server._prefer_home_pack = lambda: None
    calls: list[str] = []
    server._deck = SimpleNamespace(open_from_hub=lambda address: calls.append(address) or address == "git://")
    server._dispatch_client_message("hub_open", {"type": "hub_open", "address": "git://"}, conn_glass=False, mode="full")
    server._dispatch_client_message("hub_open", {"type": "hub_open", "address": "nope://"}, conn_glass=False, mode="full")
    assert calls == ["git://", "nope://"]
    assert any(e.get("type") == "meta_message" and "nope://" in e.get("text", "") for e in sent)


# --- the glass: sidebar on the desk, edge drawer on the phone ------------------------------


def test_face_has_the_hub_sidebar_drawer_and_gesture():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    assert 'id="hub"' in html and 'id="hub-rows"' in html and 'id="hub-scrim"' in html
    js = (ASSETS / "js" / "panes.js").read_text()
    for needle in ("renderHub()", "toggleHub()", "openHub()", "closeHub()",
                   '{ type: "hub_open", address: r.address }', "Array.isArray(ev.hub)",
                   '"touchstart"', '"touchmove"', "t.clientX <= 24", "dx >= 48",
                   'e.key === "Escape"'):
        assert needle in js, needle
    app = (ASSETS / "js" / "app.js").read_text()
    assert "deck.toggleHub()" in app                      # F2 is the hub
    css = (ASSETS / "css" / "face.css").read_text()
    assert 'html[data-view="phone"] #hub.open' in css and "#hub-scrim" in css
    assert "#hub {" in css and "translateX(-102%)" in css


# --- the two 2026-09-27 empty-sidebar bugs ---------------------------------------------


def test_connect_sends_the_hub_rows_before_any_slot_change(tmp_path):
    """source: shape
    slot_state (and the hub rows riding it) went out only on a slot CHANGE, so
    a fresh client that pressed F2 first opened an empty sidebar. The connect
    path now calls ``send_slots`` right after the deck snapshot."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    server.sent.clear()
    deck.send_slots()
    ev = _last_slots(server)
    assert ev["a"] == STREAM_VIEW and ev["focus"] == "a"
    labels = [r["label"] for r in ev["hub"]]
    assert labels[0] == "Home Stream" and len(labels) >= 20
    assert ev["hub"][0]["open"] is True            # the stream row is flagged open
    http_src = (Path(__file__).resolve().parents[1] / "xlii" / "serve_face" / "http.py").read_text()
    assert "server.deck.send_slots()" in http_src   # wired at connect, after send_snapshot


def test_face_dispatcher_forwards_the_hub_rows_to_the_deck():
    """source: shape
    The second half of the same symptom: app.js forwarded a fixed field set
    from slot_state into deck.applySlots and dropped ``hub``, so even a slot
    change never filled the sidebar. Pinned as source text (no JS runtime)."""
    app_js = (ASSETS / "js" / "app.js").read_text()
    panes_js = (ASSETS / "js" / "panes.js").read_text()
    block = app_js.split('case "slot_state":', 1)[1].split("break;", 1)[0]
    assert "hub: ev.hub" in block
    assert "if (Array.isArray(ev.hub)) {" in panes_js and "this.renderHub();" in panes_js


# --- H6 (2026-09-27): back bottoms out on the tape; home = the hub; the hub has a side ------


def test_back_at_a_scheme_root_gives_the_tape_back_not_the_home_pane(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    ◂ back used to walk a scheme-root panel to home:// — a second copy of the
    hub beside the sidebar. A takeover bottoms out on the tape with the ↩ row."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_from_hub("git://") is True
    assert deck.slot_tuple()[:2] == ("git", "")
    deck.handle({"pane": "git", "op": "key", "key": "back"})
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "")
    assert "home" not in deck.slot_tuple()[:2]
    assert server.folds == ["git://"]


def test_back_at_a_scheme_root_closes_a_side_panel(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "git", "b"
    deck.handle({"pane": "git", "op": "key", "key": "back"})
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "")
    assert server.folds == ["git://"]


def test_chrome_state_carries_the_hub_side(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    from xlii.turn_events import ChromeState

    assert ChromeState().hub_side == "left"


def test_face_sources_carry_the_hub_side_and_the_drag_handle():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    app_js = (ASSETS / "js" / "app.js").read_text()
    panes_js = (ASSETS / "js" / "panes.js").read_text()
    resize_js = (ASSETS / "js" / "pane_resize.js").read_text()
    css = (ASSETS / "css" / "face.css").read_text()
    assert 'id="hub-resize"' in html
    assert 'case "open_hub":' in app_js and "applyHubSide(ev.hub_side)" in app_js
    assert "export function applyHubSide" in resize_js and 'data-hub-side' in resize_js
    assert "_armHubResize" in panes_js and 'localStorage.getItem("xlii.face.hubw")' in panes_js
    assert 'html[data-hub-side="right"] #hub' in css and "#hub-resize" in css
    assert 'html[data-view="phone"][data-hub-side="right"] #hub' in css
    # Item 12: the hub is its own full-height rail beside #main-col, so the
    # workspace already excludes it — the split takes the workspace's width
    # as is (subtracting the hub again, the H6 math, would leave a hub-wide
    # gap). The hub still re-clamps the split on open/close/drag.
    assert "function hubWidth()" not in resize_js and "full - hubWidth()" not in resize_js
    assert "return Math.max(MIN * 2, full);" in resize_js
    assert "export function reflowSplit()" in resize_js and "window.__xliiReflowSplit = reflowSplit" in resize_js
    assert panes_js.count("this._reflowSplit()") >= 4
    ws_rule = css.split("#workspace {", 1)[1].split("}", 1)[0]
    assert "overflow: hidden;" in ws_rule and "min-width: 0;" in ws_rule


def test_a_pane_picked_from_the_tapes_dropdown_takes_the_tape_over(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    The slot header's dropdown on the tape used to evict the tape for good
    (two panes + the hub, no tape). It is now the same road as every other:
    the pane takes the tape's slot over, temporarily, and the tape comes back
    on the next input or a collapse."""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list = []
    server.send = sent.append  # type: ignore[method-assign]
    deck = server.deck
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "git", "a"
    server._dispatch_client_message("set_slot", {"type": "set_slot", "slot": "a", "view": "explorer"},
                                    conn_glass=False, mode="full")
    assert deck.slot_tuple()[:2] == ("explorer", "git") and deck._takeover == {"slot": "a", "pane": "explorer"}
    assert deck.restore_tape() is True and deck.slot_tuple()[:2] == (STREAM_VIEW, "git")
    # the pane slot's own dropdown still swaps panes (a tape retarget through
    # set_slot is a project join on a real server — covered in test_face_panes)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "git", "b"
    server._dispatch_client_message("set_slot", {"type": "set_slot", "slot": "b", "view": "explorer"},
                                    conn_glass=False, mode="full")
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "explorer")


# --- every road into a panel is the takeover (the owner's "still a third panel", 2026-09-27) ---


def _server(tmp_path):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.sent = []
    server.send = server.sent.append  # type: ignore[method-assign]
    server.folds = []
    server.panel_fold_back = lambda address: server.folds.append(address) or True
    server.deck._slot_a, server.deck._slot_b, server.deck._slot_focus = STREAM_VIEW, "", "a"
    return server


def test_slash_panel_takes_the_tape_over_and_an_ask_brings_it_back(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    server = _server(tmp_path)
    assert server._try_face_panel_command("/panel git") is True
    assert server.deck.slot_tuple()[:2] == ("git", "") and server.deck._takeover == {"slot": "a", "pane": "git"}
    server.deck.note_submitted_command("what changed?")          # an ask → tape back with the ↩ row
    assert server.deck.slot_tuple()[:2] == (STREAM_VIEW, "") and server.folds == ["git://"]


def test_the_open_pane_wire_and_an_agent_door_take_the_tape_over(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    server = _server(tmp_path)
    server._dispatch_client_message("open_pane", {"type": "open_pane", "pane": "git"},
                                    conn_glass=False, mode="full")
    assert server.deck.slot_tuple()[:2] == ("git", "") and server.deck._takeover["pane"] == "git"
    server.deck.close_slot("a")                                   # collapse → tape back, ↩ row
    assert server.deck.slot_tuple()[:2] == (STREAM_VIEW, "") and server.folds == ["git://"]
    server._emit_door({"action": "pane:explorer"})              # an agent's door
    assert server.deck.slot_tuple()[:2] == ("explorer", "") and server.deck._takeover["pane"] == "explorer"


def test_a_pinned_tape_keeps_the_panel_beside_it_and_no_tape_means_replace(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)"""
    server = _server(tmp_path)
    server.deck._slot_pin["a"] = True
    assert server.deck.open_panel("git") is True
    assert server.deck.slot_tuple()[:2] == (STREAM_VIEW, "git") and server.deck._takeover is None
    server.deck._slot_pin["a"] = False
    server.deck._slot_a, server.deck._slot_b, server.deck._slot_focus = "explorer", "git", "a"   # no tape on screen
    assert server.deck.open_panel("roster") is True
    assert server.deck.slot_tuple() == ("roster", "git", "a") and server.deck._takeover is None


def test_the_next_panel_replaces_the_one_holding_the_tapes_slot(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    Themes → Config → Install node → Projects from the menus and the hub
    opened a SECOND column beside the panel that held the tape's slot (three
    with the hub, 2026-09-28): open_panel found no tape on screen and fell
    back to "beside". A takeover in progress is the slot the next panel takes;
    the tape still comes back there on the next ask or a collapse."""
    server = _server(tmp_path)
    for pid in ("install", "config", "projects", "tasks"):
        server._dispatch_client_message("open_pane", {"type": "open_pane", "pane": pid},
                                        conn_glass=False, mode="full")
        assert server.deck.slot_tuple() == (pid, "", "a"), pid
        assert server.deck._takeover == {"slot": "a", "pane": pid}
    assert server.deck.open_from_hub("git://") is True                      # a hub row, same road
    assert server.deck.slot_tuple() == ("git", "", "a") and server.deck._takeover["pane"] == "git"
    assert server.deck.open_panel("git") is True                            # again: just looks at it
    assert server.deck.slot_tuple() == ("git", "", "a")
    server.deck.note_submitted_command("what changed?")                     # an ask → the tape, ↩ for the last panel
    assert server.deck.slot_tuple()[:2] == (STREAM_VIEW, "") and server.folds == ["git://"]
    # a takeover whose slot the owner pinned is "keep this here": the next panel goes beside it
    server.deck.open_panel("config")
    server.deck._slot_pin["a"] = True
    server.deck.open_panel("roster")
    assert server.deck.slot_tuple()[:2] == ("config", "roster")


def test_dropdown_pick_during_a_solo_takeover_replaces_in_place_not_a_third_panel(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    The 'still 3 panels from the dropdown' bug (2026-09-28): a panel already
    covers the tape (solo takeover), and picking ANOTHER pane from that slot's
    dropdown must REPLACE it in place — set_slot's own 'open the empty side'
    rule would have dropped the new pane in the empty slot → three-way."""
    server = _server(tmp_path)
    server._dispatch_client_message("set_slot", {"type": "set_slot", "slot": "a", "view": "git"},
                                    conn_glass=False, mode="code")
    assert server.deck.slot_tuple()[:2] == ("git", "") and server.deck._takeover["pane"] == "git"
    server._dispatch_client_message("set_slot", {"type": "set_slot", "slot": "a", "view": "roster"},
                                    conn_glass=False, mode="code")
    assert server.deck.slot_tuple()[:2] == ("roster", "") and server.deck._takeover["pane"] == "roster"
    # a genuine two-pane desk still replaces the pane in the PICKED slot (not a takeover)
    server.deck._slot_a, server.deck._slot_b, server.deck._slot_focus = "stream", "git", "b"
    server.deck._takeover = None
    server._dispatch_client_message("set_slot", {"type": "set_slot", "slot": "b", "view": "roster"},
                                    conn_glass=False, mode="code")
    assert server.deck.slot_tuple() == ("stream", "roster", "b") and server.deck._takeover is None


def test_viewing_a_file_from_a_panel_returns_to_the_tape_not_a_third_column(tmp_path):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    Network / nodes → a folder → View an image put hub + panel + tape side by
    side (2026-09-29): the feed projection revealed the tape in the OTHER slot.
    With a panel covering the tape, showing something on the tape gives the tape
    its slot back with the ↩ row that reopens the panel where it was left."""
    import base64

    from xlii.panes import RETARGET_SLOT, Outcome

    png = tmp_path / "04.png"
    png.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="))
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    deck.open_panel("local")
    server.sent.clear()
    deck._dispatch("local", Outcome(RETARGET_SLOT, address=f"file://{png}"))
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "") and deck._takeover is None
    assert server.folds == ["local://"]
    assert sum(1 for e in server.sent if e.get("type") == "feed_view") == 1
    # with no takeover, a panel beside the tape keeps today's placement
    deck._slot_a, deck._slot_b = "git", ""
    deck._reveal_stream(keep_view="git")
    assert deck.slot_tuple()[:2] == ("git", STREAM_VIEW)


def test_the_face_drops_open_in_other_pane_but_the_pane_still_offers_it(tmp_path):
    """source: shape
    Item 9: "Open in other pane" is the two-column desk's verb — hidden on the
    face (a panel sits over the tape), kept for the TUI's dock."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    deck.open_panel("local")
    deck.send_snapshot()
    snap = [e for e in server.sent if e.get("type") == "pane_deck"][-1]
    pane = next(p for p in snap["panes"] if p["id"] == "local")
    names = [a["name"] for a in pane.get("actions") or []]
    assert "open-other" not in names and "open" in names
    raw = deck._dock.slots["local"]
    assert "open-other" in [a.name for a in raw.actions()]


def _parent_ids(html: str) -> dict:
    """{element id: [ancestor ids, nearest first]} — enough structure to say
    what sits inside what, without a DOM."""
    from html.parser import HTMLParser

    void = {"input", "img", "br", "link", "meta", "hr", "source"}
    out: dict = {}

    class P(HTMLParser):
        stack: list = []

        def handle_starttag(self, tag, attrs):
            el = dict(attrs).get("id") or ""
            if el:
                out[el] = [x for x in reversed(self.stack) if x]
            if tag not in void:
                self.stack.append(el)

        def handle_endtag(self, tag):
            if tag not in void and self.stack:
                self.stack.pop()

    P().feed(html)
    return out


def test_the_hub_is_a_full_height_rail_beside_the_input():
    """source: shape
    Item 12 (owner, 2026-09-29): the hub runs from under the menu down the
    side of the tape and the input — opening it pushes the input over. The
    F-key bar and the footer stay FULL WIDTH under that row (owner,
    2026-09-30: beside the hub their buttons and words got squeezed)."""
    html = (ASSETS / "index.html").read_text()
    css = (ASSETS / "css" / "face.css").read_text()
    par = _parent_ids(html)
    assert par["hub"][0] == "body-row" and par["main-col"][0] == "body-row"
    assert par["hub-strip"][0] == "body-row"
    for inner in ("workspace", "inputbar"):
        assert "main-col" in par[inner], inner
    for full in ("fkeybar", "statusbar"):
        assert par[full][0] == "shell" and "body-row" not in par[full], full
    assert html.index('id="body-row"') < html.index('id="fkeybar"') < html.index('id="statusbar"')
    assert "hub" not in par["workspace"]              # no longer a column of the workspace
    row = css.split("#body-row {", 1)[1].split("}", 1)[0]
    assert "flex-direction: row;" in row and "min-height: 0;" in row
    col = css.split("#main-col {", 1)[1].split("}", 1)[0]
    assert "flex-direction: column;" in col and "order: 5;" in col


def test_artifacts_on_canvas_replaces_the_panel_not_a_third_column(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    Owner, 2026-09-30: an image opened from Artifacts ("On canvas") landed
    in the empty slot beside the Artifacts panel while that panel held the
    tape's slot — panel + canvas + the tape waiting = three. The canvas now
    replaces the panel in the tape's slot; the takeover carries on, so the
    tape still comes back there."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    assert deck.open_panel("artifacts") is True
    assert deck.slot_tuple() == ("artifacts", "", "a")
    monkeypatch.setattr(deck, "_attach_canvas", lambda select=None: None)
    monkeypatch.setattr(deck, "_pin_canvas_work", lambda name: None)
    monkeypatch.setattr(deck, "_canvas_can_show", lambda name: True)      # the stand-in pad shows the name
    assert deck.reveal_canvas("shot.png", keep_view="artifacts") is True
    assert deck.slot_tuple() == ("canvas", "", "a")
    assert deck._takeover == {"slot": "a", "pane": "canvas"}
    deck.restore_tape()
    assert deck.slot_tuple()[0] == STREAM_VIEW and deck.slot_tuple()[1] == ""


def test_the_canvas_beside_a_visible_tape_keeps_its_place(tmp_path, monkeypatch):
    """source: spec proposals/panel-hub.md H2 (a panel takes over the tape)
    No takeover (the tape is on screen): the canvas still opens beside the
    tape, as the agent's image tools expect."""
    deck, server, _ = _armed(tmp_path)
    deck._slot_a, deck._slot_b, deck._slot_focus = STREAM_VIEW, "", "a"
    monkeypatch.setattr(deck, "_attach_canvas", lambda select=None: None)
    monkeypatch.setattr(deck, "_pin_canvas_work", lambda name: None)
    monkeypatch.setattr(deck, "_canvas_can_show", lambda name: True)
    assert deck.reveal_canvas("shot.png") is True
    assert deck.slot_tuple()[:2] == (STREAM_VIEW, "canvas")
