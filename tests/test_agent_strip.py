"""The agent strip (owner, 2026-10-03).

Hired seats stand on the edge opposite the hub. Each stock seat wears a
line mark; any other hire wears its initial. The seat you are chatting as
is lit. A click switches to it (``switch_seat``: the /chat switch with no
line on the tape, 2026-10-10). Expand opens the roster. Config
off removes the rail. The phone hides it."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state


def test_config_defaults_and_chrome_state():
    """source: spec proposals/agent-strip.md"""
    from xlii.config import GlobalConfig
    from xlii.turn_events import ChromeState

    assert GlobalConfig().face_agent_strip is True
    assert ChromeState().face_agent_strip is True


def test_chrome_state_carries_the_agent_strip(tmp_path):
    """source: spec proposals/agent-strip.md"""
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    server.state.cfg = SimpleNamespace(face_agent_strip=False)
    ev = server.chrome_state()
    assert ev["face_agent_strip"] is False


def test_the_config_row(tmp_path):
    """source: spec proposals/agent-strip.md"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    cfg = SimpleNamespace(face_agent_strip=True, save=lambda: None)
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r.text for r in pane.render().rows}
        assert rows["agentstrip"].split(" · ")[0] == "agent icon strip"
        assert pane._choices_for("cycle:agentstrip") == ((("off", "off"), ("on", "on")), "on")
        pane.apply_value("faceconfig://agentstrip", "off")
        assert cfg.face_agent_strip is False
    finally:
        active_session.set_active_session(prev)


def test_the_strip_markup_and_client():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    css = (ASSETS / "css/face.css").read_text()
    panes = (ASSETS / "js/panes.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    assert html.index('id="hub"') < html.index('id="hub-strip"') < html.index('id="main-col"')
    assert html.index('id="main-col"') < html.index('id="agent-strip"')
    assert 'html[data-view="phone"] #agent-strip { display: none !important; }' in css
    right = css.split('html[data-hub-side="right"] #agent-strip {', 1)[1].split("}", 1)[0]
    assert "order: -1" in right
    assert 'html[data-hub-side="left"] #agent-strip' not in css
    base = css.split("#agent-strip {", 1)[1].split("}", 1)[0]
    assert "order: 8" in base
    sync = panes.split("_syncAgentStrip() {", 1)[1].split("\n  }\n", 1)[0]
    assert "const show = !this._isPhone() && this.agentStripOn;" in sync
    render = panes.split("renderAgentStrip() {", 1)[1].split("\n  }\n", 1)[0]
    assert render.index('pane: "roster"') < render.index("if (!seats.length) return;")
    assert 'includes("__")' in render
    assert "name === persona" in render
    assert "aria-pressed" in render
    assert 'send({ type: "switch_seat", seat: name })' in render   # the click paints no user row (2026-10-10)
    assert "/chat ${name}" not in render
    assert "seatMark(name, this.agentLooks)" in render
    marks = (ASSETS / "js/seat_marks.js").read_text()
    assert "SEAT_ICONS[alt.toLowerCase()]" in marks and 'from "./seat_marks.js' in panes
    assert "b.textContent = drawn.letter;" in render
    assert "<img" not in render
    assert "window.__xliiDeck.setAgentStrip(" in app


def test_every_stock_seat_wears_a_line_mark():
    """source: shape"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    marks = (ASSETS / "js/seat_marks.js").read_text()
    block = marks.split("const SEAT_ICONS = {", 1)[1].split("\n};", 1)[0]
    for name in [*STOCK_SEATS, *CORE_SEATS]:
        assert f"\n  {name}: _SVG(" in block, name
    assert "<img" not in block
