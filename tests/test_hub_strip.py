"""The hub's icon strip (owner, 2026-09-30).

Closed, the desk hub folds to a thin strip instead of vanishing: an expand
button, the tape, and one icon per hub section. F2 is not the only door: the
expand button stays even with the strip turned off in Config. A picked row
leaves the hub open unless "hub close on select" is on, and then it folds back
to the strip. The phone keeps its drawer."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state


def test_config_defaults_and_chrome_state():
    """source: shape"""
    from xlii.config import GlobalConfig
    from xlii.turn_events import ChromeState

    assert GlobalConfig().face_hub_strip is True and GlobalConfig().face_hub_close_on_select is False
    assert ChromeState().face_hub_strip is True and ChromeState().face_hub_close_on_select is False


def test_chrome_state_carries_the_strip_options(tmp_path):
    """source: shape"""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    server.state.cfg = SimpleNamespace(face_hub_strip=False, face_hub_close_on_select=True)
    ev = server.chrome_state()
    assert ev["face_hub_strip"] is False and ev["face_hub_close_on_select"] is True


def test_the_config_rows(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (the hub's icon strip, 2026-09-30)"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(face_hub_strip=True, face_hub_close_on_select=False, save=lambda: None)
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r.text for r in pane.render().rows}
        assert rows["hubstrip"].split(" · ")[0] == "hub icon strip"          # the face's label
        assert rows["hubclose"].split(" · ")[0] == "hub close on select"
        assert pane._choices_for("cycle:hubstrip") == ((("off", "off"), ("on", "on")), "on")
        assert pane._choices_for("cycle:hubclose")[1] == "off"
        pane.apply_value("faceconfig://hubstrip", "off")
        pane.apply_value("faceconfig://hubclose", "on")
        assert cfg.face_hub_strip is False and cfg.face_hub_close_on_select is True
        # the on-exit rows still work through the same table
        cfg.face_clear_tape_on_exit = False
        pane.apply_value("faceconfig://exitclear", "on")
        assert cfg.face_clear_tape_on_exit is True
    finally:
        active_session.set_active_session(prev)


def test_the_strip_markup_and_client():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    css = (ASSETS / "css/face.css").read_text()
    panes = (ASSETS / "js/panes.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    # a sibling of the hub in the full-height row, before the main column
    assert html.index('id="hub"') < html.index('id="hub-strip"') < html.index('id="main-col"')
    assert 'html[data-view="phone"] #hub-strip { display: none !important; }' in css
    assert 'html[data-hub-side="right"] #hub-strip { order: 9;' in css
    # shown only for a closed hub on the desk; strip off → the expand button alone
    sync = panes.split("_syncStrip() {", 1)[1].split("\n  }\n", 1)[0]
    assert "const show = !this._isPhone() && hub.hidden;" in sync
    render = panes.split("renderStrip() {", 1)[1].split("\n  }\n", 1)[0]
    assert render.index('button("expand"') < render.index("if (!this.stripOn) return;")
    assert "this._openSection(sec, target)" in render      # a section icon: its panel + the hub at it
    for sec in ("desk", "now", "project", "saved", "tools"):
        assert f"  {sec}: _SVG(" in panes
    # close on select: phone always, desk only when configured
    assert "if (this._isPhone() || this.closeOnSelect) this.closeHub();" in panes
    assert "window.__xliiDeck.setHubOptions({ strip: !!ev.face_hub_strip" in app


def test_every_hub_section_has_its_own_icon():
    """source: shape"""
    from xlii.home_catalog import HOME_CATALOG

    panes = (ASSETS / "js/panes.js").read_text()
    for sec in {e.section for e in HOME_CATALOG if e.section}:
        assert f"  {sec}: _SVG(" in panes, f"hub section {sec!r} has no strip icon"


def test_a_section_icon_opens_its_panel_and_the_hub():
    """source: shape
    Owner, 2026-09-30: the icons only opened the hub. A section icon now
    opens that section's panel over the tape (the one last used from that
    section, else its first) and the hub at that section; with "hub close on
    select" on it is a pure quick link and the strip stays."""
    panes = (ASSETS / "js/panes.js").read_text()
    target = panes.split("_sectionTarget(sec, inSec) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'r.pane !== "stream"' in target and "panels[0]" in target
    opener = panes.split("_openSection(sec, target) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'wire.send({ type: "hub_open", address: target.address })' in opener
    assert opener.index("hub_open") < opener.index("this.openHub()")
    assert "if (this.closeOnSelect && target) return;" in opener
    # every road counts as "last used": a hub row click and a panel already open
    assert "this._noteHubPick(r);" in panes
    assert "for (const r of this.hub) if (r && r.open) this._noteHubPick(r);" in panes
