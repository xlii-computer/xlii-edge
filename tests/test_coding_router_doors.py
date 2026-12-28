"""The coding router's two doors and its lanes strip (proposals/coding-router.md
R3): a conductor proposes a routing change as a line the owner approves; the
pane writes through the same writer as ``/seat edit``; the face's strip shows
each lane while the router is on. No CLI is launched, no brain is called."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import coding_router as CR
from xlii.coding_router import LaneStatus


class _Cfg(SimpleNamespace):
    """A GlobalConfig stand-in: the router's section, and a save that counts."""

    def save(self):
        self.saves = getattr(self, "saves", 0) + 1


def _cfg(**router):
    return _Cfg(coding_router=dict(router), onboard={}, gigwork={}, pricing={}, saves=0)


def _ctx(tmp_path, cfg, *, seat="sarah", emit=None):
    return SimpleNamespace(
        cfg=cfg, seat_name=seat, seat_room="", console=None, yolo=False, owner_absent="", emit_door=emit,
        project=SimpleNamespace(project_root=tmp_path, xli_dir=tmp_path / ".xlii"),
    )


@pytest.fixture(autouse=True)
def _router_state(tmp_path, monkeypatch):
    """The cool-down table and the step log in this test's own dir; a roster with sarah, a conductor."""
    state = tmp_path / "router-state"
    monkeypatch.setattr(CR, "router_dir", lambda: state)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "config"))
    path = tmp_path / "config" / "roster.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"v": 1, "max_open_house_jobs": 4, "seats": {
        "sarah": {"persona": "sarah", "conductor": True}, "newton": {"persona": "newton"}}}))
    with CR._LOCK:
        CR._RUNS.clear()
        CR._KEPT.clear()
        CR._WORKING.clear()
    yield


@pytest.fixture
def live(monkeypatch):
    """The sitting's live config, as the pane and a proposal's preview read it."""
    from xlii import active_session as A

    def use(cfg):
        monkeypatch.setattr(A, "_ACTIVE", SimpleNamespace(cfg=cfg))
        return cfg

    return use


def _statuses(**states):
    """Lane statuses by name: 'in' signed in, 'found', 'out' signed out, 'gone' missing, or a
    cooling-until epoch."""
    def fake(cfg, rc=None, *, now=None):
        rc = rc if rc is not None else CR.load_config(cfg)
        out = []
        for lane in rc.all_lanes():
            s = states.get(lane, "in")
            if s == "in":
                out.append(LaneStatus(lane, True, True, None, "", "/bin/" + lane))
            elif s == "found":
                out.append(LaneStatus(lane, True, None, None, "", "/bin/" + lane))
            elif s == "out":
                out.append(LaneStatus(lane, True, False, None, "", "no key: X_KEY"))
            elif s == "gone":
                out.append(LaneStatus(lane, False, None, None, "", "not on PATH; install it"))
            else:
                out.append(LaneStatus(lane, True, True, float(s), CR.QUOTA, "/bin/" + lane))
        return out
    return fake


# ------------------------------------------------------- door one: talking to sarah


def test_a_routing_ask_comes_back_as_a_line_and_nothing_changes(tmp_path):
    """source: spec proposals/coding-router.md decision 6 "sarah proposes the change as a line the owner approves (the proposal row); she never changes her own routing silently"
    "use Codex for tests from now on": the conductor's proposal is the exact
    /seat edit line on the seats' propose: door (a prefer row brings fine-tune,
    the mode that reads it); the settings and config.json are untouched."""
    from xlii.tool_handlers.delegate import t_propose_routing

    cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"])
    before = json.dumps(cfg.coding_router, sort_keys=True)
    doors: list[dict] = []
    res = t_propose_routing(_ctx(tmp_path, cfg, emit=doors.append),
                            {"prefer": {"tests": ["Codex"]}, "reasons": "use Codex for tests from now on"})
    assert not res.is_error, res.content
    line = "/seat edit sarah --router-mode fine-tune --router-prefer tests=codex"
    assert doors == [{"action": f"propose:{line}", "seat": "sarah", "name": "coding router"}]
    assert line in res.content and "nothing changes until they approve it" in res.content
    assert "tests steps: no row → codex" in res.content and "mode: availability → fine-tune" in res.content
    assert json.dumps(cfg.coding_router, sort_keys=True) == before and cfg.saves == 0


def test_approving_the_proposed_line_is_what_writes_it(tmp_path):
    """source: spec proposals/coding-router.md R3 gate "Nothing changes the routing without the owner's line"
    The proposed line, run as the owner's input (the face's approve sends it so),
    is the /seat edit door: it writes the change, and only then."""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.tool_handlers.delegate import t_propose_routing

    cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex", "claude"])
    doors: list[dict] = []
    t_propose_routing(_ctx(tmp_path, cfg, emit=doors.append),
                      {"prefer": {"tests": ["codex"], "plan": ["claude", "cursor"]}, "lanes": ["claude", "cursor", "codex"],
                       "api_cap": "2.5", "ask_before_api": True})
    line = doors[0]["action"].split(":", 1)[1]
    assert line == ('/seat edit sarah --router-mode fine-tune --router-lanes claude,cursor,codex '
                    '--router-prefer "tests=codex;plan=claude,cursor" --router-cap 2.50 --router-ask on')
    assert cfg.saves == 0
    _seat_handler(line, {"console": FakeConsole(), "state": SimpleNamespace(cfg=cfg)})
    assert cfg.saves == 1
    assert cfg.coding_router == {
        "seats": ["sarah"], "mode": "fine-tune", "lanes": ["claude", "cursor", "codex"],
        "prefer": {"plan": ["claude", "cursor"], "tests": ["codex"]},
        "limits": {"api_usd_per_day": 2.5, "ask_before_api": True}}


def test_a_proposal_off_the_router_or_off_the_lanes_is_refused(tmp_path):
    """source: spec proposals/coding-router.md decision 1 "sarah only, a switch … Other seats keep their one brain"
    With the router off for the seat there is nothing to propose; a lane xlii
    does not drive is refused by name; a change the settings already hold
    proposes nothing. No door opens in any of them."""
    from xlii.tool_handlers.delegate import t_propose_routing

    doors: list[dict] = []
    off = t_propose_routing(_ctx(tmp_path, _cfg(), emit=doors.append), {"prefer": {"tests": ["codex"]}})
    assert off.is_error and "router is off for sarah" in off.content
    on = _cfg(seats=["sarah"], mode="fine-tune", lanes=["codex"], prefer={"tests": ["codex"]})
    bad = t_propose_routing(_ctx(tmp_path, on, emit=doors.append), {"prefer": {"tests": ["notacli"]}})
    assert bad.is_error and "'notacli' is not a lane" in bad.content
    same = t_propose_routing(_ctx(tmp_path, on, emit=doors.append), {"prefer": {"tests": ["codex"]}})
    assert not same.is_error and "nothing to propose" in same.content
    empty = t_propose_routing(_ctx(tmp_path, on, emit=doors.append), {})
    assert empty.is_error and doors == [] and on.saves == 0


def test_no_door_hands_the_owner_the_line_to_run(tmp_path):
    """source: shape"""
    cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"], mode="fine-tune")
    content, err = CR.propose_routing(_ctx(tmp_path, cfg), {"mode": "auto"})
    assert not err and "the owner runs this line to make it" in content
    assert "/seat edit sarah --router-mode auto" in content and cfg.saves == 0


def test_the_proposal_row_shows_what_the_line_changes_read_by_code(tmp_path, live):
    """source: spec proposals/coding-router.md R3 gate "Nothing changes the routing without the owner's line"
    The face's proposal row carries a preview the router reads from the line and
    the settings now — never the seat's words; any other line has none."""
    from xlii.instrument_run import proposal_preview

    live(_cfg(seats=["sarah"], lanes=["cursor", "codex"]))
    got = proposal_preview("/seat edit sarah --router-mode fine-tune --router-prefer tests=codex")
    assert got == "routing: mode: availability → fine-tune; tests steps: no row → codex"
    assert proposal_preview("/seat edit sarah --router-prefer tests=nope").startswith("routing: refused as it stands")
    assert proposal_preview("/seat edit sarah --hire write") == ""
    assert proposal_preview('/seat add scout --role "look"') == ""


def test_the_proposal_door_rides_only_a_routed_palette(tmp_path):
    """source: spec proposals/coding-router.md R0 gate "With the router off, sarah runs exactly as today"
    propose_routing is on the conductor's palette (and callable) only while the
    router is on for it; off, the palette carries no such tool."""
    from tests.helpers import make_agent

    agent = make_agent(tmp_path)
    s = agent.session
    s.conversational, s.seat_star, s.seat_name, s.hire, s.conductor = True, True, "sarah", "read", True
    agent.cfg.coding_router = {}
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    assert CR.PROPOSE_TOOL not in allowed and all(x["function"]["name"] != CR.PROPOSE_TOOL for x in schemas)
    agent.cfg.coding_router = {"seats": ["sarah"], "lanes": ["cursor"]}
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    assert CR.PROPOSE_TOOL in allowed
    from xlii.tool_schemas import get_tool_fn

    assert get_tool_fn(CR.PROPOSE_TOOL) is not None


def test_the_proposal_door_is_held_back_from_the_default_palette(tmp_path):
    """source: spec proposals/coding-router.md R0 gate "With the router off, sarah runs exactly as today"
    propose_routing is registered (it dispatches) but never in the default
    tool set: the owner's own turn is sent no such tool, the router off or on."""
    from tests.helpers import make_agent
    from xlii import door_tools
    from xlii.tool_schemas import get_tool_fn, tool_schemas

    door_tools.register()
    assert get_tool_fn(CR.PROPOSE_TOOL) is not None
    assert CR.PROPOSE_TOOL not in {s["function"]["name"] for s in tool_schemas()}
    agent = make_agent(tmp_path)
    for router in ({}, {"seats": ["sarah"], "lanes": ["cursor"]}):
        agent.cfg.coding_router = router
        schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
        assert CR.PROPOSE_TOOL not in allowed
        assert all(x["function"]["name"] != CR.PROPOSE_TOOL for x in schemas)


# -------------------------------------------------------------- door two: the pane


def test_the_pane_shows_each_lane_the_mode_the_rows_and_the_limits(tmp_path, monkeypatch, live):
    """source: spec proposals/coding-router.md decision 6 "each lane as found, signed in, cooling down until when, or missing; the mode a toggle; the lane order drag-to-reorder; each kind a dropdown; the limits fields"
    The router pane's form: the switch, the three modes with the live one on,
    each lane with its mark and up/down/remove, a dropdown per kind, the cap and
    ask-before-API fields."""
    from xlii.panes.router import RouterPane

    until = time.time() + 3600
    monkeypatch.setattr(CR, "lanes_status", _statuses(cursor="in", codex=until, gemini="gone", claude="found"))
    live(_cfg(seats=["sarah"], mode="fine-tune", lanes=["cursor", "codex", "gemini", "claude"],
              prefer={"tests": ["codex"]}, limits={"api_usd_per_day": 3.0, "ask_before_api": True}))
    form = RouterPane("router://").render().form
    html = form["html"]
    assert form["pane"] == "router" and form["plugin"] == "catalog" and form["rev"].startswith("router1-")
    assert 'data-set="router://seat/sarah" data-value="off"' in html
    assert '<button type="button" class="on" data-set="router://mode" data-value="fine-tune"' in html
    assert f"cooling until {time.strftime('%H:%M', time.localtime(until))}" in html
    for mark in (">signed in<", ">found<", ">missing<"):
        assert mark in html
    assert 'data-set="router://lane/cursor" data-value="down"' in html
    assert 'data-set="router://lane/cursor" data-value="up"' not in html     # first in the order
    assert 'data-set="router://lane/codex" data-value="clear"' in html        # cooling: try it now
    assert '<select data-set="router://prefer/tests">' in html
    assert '<option value="codex" selected>codex</option>' in html
    assert 'data-set="router://cap" placeholder="no cap" value="3.00"' in html
    assert 'data-set="router://ask" checked' in html


def test_the_pane_and_the_seat_edit_line_write_the_same_file(tmp_path, monkeypatch, live):
    """source: spec proposals/coding-router.md R3 gate "both doors write the same file"
    The same changes made on the pane and typed as /seat edit lines leave the
    same coding_router section, both through coding_router's one save."""
    from tests.helpers import FakeConsole
    from xlii.panes.router import RouterPane
    from xlii.repl_cmds.roster import _seat_handler

    saved: list[dict] = []
    real = CR.save_config
    monkeypatch.setattr(CR, "save_config", lambda cfg, rc: (saved.append(rc.to_dict()), real(cfg, rc)))
    start = {"seats": ["sarah"], "lanes": ["cursor", "codex", "claude"]}
    pane_cfg = live(_cfg(**json.loads(json.dumps(start))))
    pane = RouterPane("router://")
    for address, value in (("router://mode", "fine-tune"), ("router://lane/codex", "up"),
                           ("router://prefer/tests", "codex"), ("router://cap", "2.50"), ("router://ask", "on"),
                           ("router://lanes/add", "gemini")):
        assert pane.apply_value(address, value), pane.pop_wire()
    note = pane.pop_wire()
    assert note["level"] == "info" and "lanes codex, cursor, claude, gemini" in note["text"]
    line_cfg = _cfg(**json.loads(json.dumps(start)))
    state = SimpleNamespace(cfg=line_cfg)
    for line in ("/seat edit sarah --router-mode fine-tune", "/seat edit sarah --router-lanes codex,cursor,claude",
                 "/seat edit sarah --router-prefer tests=codex", "/seat edit sarah --router-cap 2.50",
                 "/seat edit sarah --router-ask on", "/seat edit sarah --router-lanes codex,cursor,claude,gemini"):
        _seat_handler(line, {"console": FakeConsole(), "state": state})
    assert pane_cfg.coding_router == line_cfg.coding_router
    assert pane_cfg.saves == line_cfg.saves == 6 and len(saved) == 12
    assert pane_cfg.coding_router["prefer"] == {"tests": ["codex"]}


def test_a_refused_value_on_the_pane_saves_nothing_and_says_why(tmp_path, live):
    """source: spec proposals/coding-router.md decision 5 "The config (coding_router in config.json; both doors write it)"
    A lane xlii does not drive, a mode that is not one, a cap that is not
    dollars: refused with the reason on the tape, config.json untouched; a move
    past the end changes nothing and writes nothing."""
    from xlii.panes.router import RouterPane

    cfg = live(_cfg(seats=["sarah"], lanes=["cursor", "codex"]))
    pane = RouterPane("router://")
    for address, value in (("router://prefer/tests", "notacli"), ("router://mode", "fast"),
                           ("router://cap", "lots"), ("router://seat/sarah", "maybe")):
        assert not pane.apply_value(address, value)
        assert pane.pop_wire()["level"] == "error"
    assert pane.apply_value("router://lane/codex", "down") and pane.pop_wire() is None
    assert not pane.apply_value("faceconfig://tier", "auto")
    assert cfg.saves == 0 and cfg.coding_router == {"seats": ["sarah"], "lanes": ["cursor", "codex"]}


def test_the_pane_switches_a_conductor_and_clears_a_cool_down(tmp_path, monkeypatch, live):
    """source: spec proposals/coding-router.md decision 1 "off until the owner turns it on (/seat edit sarah --router on, or the pane)"
    The switch on the pane takes a conductor seat only; "try it now" takes a
    cooling lane off the table without touching the settings."""
    from xlii.panes.router import RouterPane

    monkeypatch.setattr(CR, "seed_lanes", lambda cfg: ["codex"])
    cfg = live(_cfg())
    pane = RouterPane("router://")
    assert not pane.apply_value("router://seat/newton", "on") and "not a conductor" in pane.pop_wire()["text"]
    assert pane.apply_value("router://seat/sarah", "on")
    assert CR.router_on(cfg, "sarah") and cfg.coding_router["lanes"] == ["codex"]
    CR.cool_lane("codex", CR.QUOTA, 600)
    saves = cfg.saves
    assert pane.apply_value("router://lane/codex", "clear")
    assert "cleared the cool-down of codex" in pane.pop_wire()["text"]
    assert CR.read_cooling() == {} and cfg.saves == saves


def test_the_router_opens_as_a_panel_on_both_faces(tmp_path, live):
    """source: spec proposals/coding-router.md decision 6 "A quick pane: the catalog form over the file"
    /panel router (and /router on the face) opens the pane; router:// reads the
    card; the dock mounts the router pane on it."""
    from xlii.addressing.builtins.router import RouterProvider
    from xlii.addressing import Address
    from xlii.face_panes.views import _root_addresses, pane_for_panel_command
    from xlii.repl_cmds.file_tab import _PANEL_TARGETS
    from xlii.serve_face.input_mixin import FaceInputMixin

    assert pane_for_panel_command("/panel router") == "router"
    assert _PANEL_TARGETS["router"] == ("door", "router")
    assert _root_addresses(SimpleNamespace(project=None))["router"] == "router://"
    live(_cfg(seats=["sarah"], lanes=[]))
    body = RouterProvider().read(Address.parse("router://")).decode()
    assert body.startswith("coding router: on for sarah · mode availability")
    opened: list[str] = []
    face = SimpleNamespace(deck=SimpleNamespace(open_panel=lambda pid: opened.append(pid) or True,
                                                close_pane=lambda: None),
                           send=lambda ev: None, _prefer_home_pack=lambda: None)
    assert FaceInputMixin._try_face_panel_command(face, "/router") is True
    assert opened == ["router"]
    assert FaceInputMixin._try_face_panel_command(face, "/router show") is False   # the REPL card's usage


def test_the_router_card_names_each_lane_and_the_doors(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md decision 6 "each lane as found, signed in, cooling down until when, or missing"
    /router prints who the router is on for, each lane's mark, the rows and the
    limits, and how to change them; off, it names the switch."""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.router import _router_handler

    until = time.time() + 600
    monkeypatch.setattr(CR, "lanes_status", _statuses(codex=until, gemini="gone"))
    cfg = _cfg(seats=["sarah"], mode="auto", lanes=["cursor", "codex", "gemini"], prefer={"tests": ["codex"]})
    console = FakeConsole()
    _router_handler("/router", {"console": console, "state": SimpleNamespace(cfg=cfg)})
    text = console.text
    assert "coding router: on for sarah · mode auto" in text and "cursor  signed in" in text
    assert f"codex  cooling until {time.strftime('%H:%M', time.localtime(until))}" in text
    assert "gemini  missing" in text and "tests → codex" in text and "/seat edit sarah --router-mode" in text
    console = FakeConsole()
    _router_handler("/router", {"console": console, "state": SimpleNamespace(cfg=_cfg())})
    assert "coding router: off (/seat edit sarah --router on)" in console.text


# ---------------------------------------------------------------- the lanes strip


def test_the_strip_is_hidden_with_the_router_off(tmp_path):
    """source: spec proposals/coding-router.md Open "a quiet strip of the lanes … hidden while the router is off"
    No seat on: no strip state, and a face that never showed the strip is sent
    nothing at all."""
    from xlii.serve_face.router_strip import router_tick

    assert CR.strip_state(_cfg(lanes=["cursor"])) is None
    sent: list[dict] = []
    face = SimpleNamespace(state=SimpleNamespace(cfg=_cfg(lanes=["cursor"])), _client=object(), send=sent.append)
    assert router_tick(face, force=True) is False and sent == []


def test_the_strip_shows_each_lane_state_with_the_router_on(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md Open "each a small mark (signed in · cooling until hh:mm · missing), the lane working now lit"
    On, the strip frame names every lane in order with its mark; a cooling lane
    says until when; a step running on a lane lights it."""
    from xlii.serve_face.router_strip import strip_frame

    monkeypatch.setattr(CR, "lanes_status", _statuses(claude="found", gemini="gone", api_x="out"))
    cfg = _cfg(seats=["sarah"], mode="fine-tune", lanes=["cursor", "codex", "claude", "gemini"])
    CR.cool_lane("codex", CR.QUOTA, 1200)
    hhmm = time.strftime("%H:%M", time.localtime(CR.read_cooling()["codex"]["until"]))
    token = CR._working_begin("cursor", "edit")
    try:
        frame = strip_frame(CR.strip_state(cfg))
    finally:
        CR._working_end(token)
    assert frame["type"] == "router_lanes" and frame["on"] is True and frame["mode"] == "fine-tune"
    got = [(x["lane"], x["state"], x["until"], x["working"]) for x in frame["lanes"]]
    assert got == [("cursor", "signed in", "", True), ("codex", "cooling", hhmm, False),
                   ("claude", "found", "", False), ("gemini", "missing", "", False)]
    assert frame["lanes"][0]["title"] == "cursor — signed in · working: edit step"
    assert frame["lanes"][1]["title"] == f"codex — cooling until {hhmm} (quota)"
    assert CR.working_lanes() == {}


def test_the_strip_is_sent_when_it_changes_and_once_when_it_goes_off(tmp_path, monkeypatch):
    """source: invariant the face is sent the lanes strip only when its words change, and a hidden strip stays unsent"""
    from xlii.serve_face.router_strip import router_tick

    monkeypatch.setattr(CR, "lanes_status", _statuses())
    cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"])
    sent: list[dict] = []
    face = SimpleNamespace(state=SimpleNamespace(cfg=cfg), _client=object(), send=sent.append)
    assert router_tick(face, force=True) and len(sent) == 1 and sent[0]["on"]
    assert router_tick(face, force=True) is False                       # the same words
    CR.cool_lane("codex", CR.THROTTLED, 300)
    assert router_tick(face, force=True) and sent[-1]["lanes"][1]["state"] == "cooling"
    cfg.coding_router = {"seats": [], "lanes": ["cursor", "codex"]}
    assert router_tick(face, force=True) and sent[-1] == {"type": "router_lanes", "on": False}
    assert router_tick(face, force=True) is False and len(sent) == 3
    face._router_strip_seen = None                  # a new client (attach_client clears it), router off
    assert router_tick(face, force=True) is False and len(sent) == 3
    cfg.coding_router = {"seats": ["sarah"], "lanes": ["cursor"]}
    assert router_tick(face, force=True) and sent[-1]["on"] and len(sent) == 4


def test_a_page_reloaded_before_its_handshake_still_gets_the_strip(tmp_path, monkeypatch):
    """source: invariant a look between attach and hello records nothing, so a reloaded page gets the lanes strip after its handshake
    The real send drops every frame but hello while the handshake is pending;
    the strip is never keyed on id(client), which a fresh socket can reuse."""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer
    from xlii.serve_face.router_strip import router_tick

    monkeypatch.setattr(CR, "lanes_status", _statuses())
    st = _fake_state(tmp_path)
    st.cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"])
    server = FaceServer(boot=SimpleNamespace(state=st))
    got: list[dict] = []

    def send(obj):                          # FaceServer.send's rule before the handshake
        if server._hello_pending and obj.get("type") != "hello":
            return
        got.append(obj)

    server.send = send

    class Conn:
        def close(self):
            pass

    conn = Conn()
    server._client = None
    try:
        assert server.attach_client(conn) is True
        assert router_tick(server) is False and got == []           # before hello: dropped, and not recorded
        server._hello_pending = False                               # the handshake went out
        assert router_tick(server) is True and got[-1]["on"] is True
        assert router_tick(server, force=True) is False             # the same words: nothing
        assert server.attach_client(conn) is True                   # a reload: the same socket id
        assert router_tick(server, force=True) is False and len(got) == 1
        server._hello_pending = False
        assert router_tick(server) is True and len(got) == 2         # the new page gets the strip
        assert got[-1] == got[0]
    finally:
        server._shutdown.set()


def test_a_running_step_lights_its_lane_until_it_ends(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md Open "the lane working now lit"
    While a routed step runs on a lane the router names it as working, with the
    step's kind; when the step ends (done or failed) it is dark again."""
    seen: list[dict] = []

    def runner(lane, task, **kw):
        seen.append(CR.working_lanes())
        return CR.LaneOutcome(text="done")

    monkeypatch.setattr(CR, "lanes_status", _statuses())
    cfg = _cfg(seats=["sarah"], lanes=["codex"])
    content, err = CR.run_step(_ctx(tmp_path, cfg), {"task": "add the test", "kind": "tests"}, runner=runner)
    assert not err and seen == [{"codex": "tests"}] and CR.working_lanes() == {}

    def boom(lane, task, **kw):
        raise RuntimeError("the lane fell over")

    with pytest.raises(RuntimeError):
        CR.run_step(_ctx(tmp_path, cfg), {"task": "add the test", "kind": "tests"}, runner=boom)
    assert CR.working_lanes() == {}


ASSETS = Path(__file__).resolve().parents[1] / "xlii" / "face_assets"


def test_the_face_paints_the_strip_and_hands_pane_settings_to_the_pane():
    """source: spec proposals/coding-router.md Open "a quiet strip of the lanes … hidden while the router is off"
    The status bar holds the strip's own element, hidden until a frame says the
    router is on; app.js hands router_lanes to it; the catalog bridge sends a
    pane's setting as the deck's set op."""
    html = (ASSETS / "index.html").read_text()
    app = (ASSETS / "js" / "app.js").read_text()
    forms = (ASSETS / "js" / "maker_forms.js").read_text()
    bar = html.split('<div id="statusbar">', 1)[1].split("</div>", 1)[0]
    assert '<span id="router-lanes" hidden aria-label="coding router lanes"></span>' in bar
    assert 'case "router_lanes":' in app and "lanesStrip = installLanes({ wire });" in app
    assert 'd.type === "xlii-catalog-set"' in forms and 'op: "set", address: d.address, value: d.value' in forms


def test_the_strip_marks_each_lane_and_hides_when_off(tmp_path):
    """source: spec proposals/coding-router.md Open "each a small mark (signed in · cooling until hh:mm · missing), the lane working now lit; hidden while the router is off"
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "lanes.mjs"
    script.write_text("import * as L from " + json.dumps(str((ASSETS / "js" / "lanes.js").resolve())) + ";\n" + """
console.log(JSON.stringify(L.laneMarks({on: true, lanes: [
  {lane: "cursor", state: "signed in", until: "", working: true, title: "cursor — signed in"},
  {lane: "codex", state: "cooling", until: "14:20", working: false, title: "codex — cooling until 14:20"},
  {lane: "gemini", state: "missing", until: "", working: false, title: "gemini — missing"}]})));
console.log(JSON.stringify(L.laneMarks({on: false})));
""", encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    on, off = r.stdout.strip().splitlines()
    assert json.loads(on) == [
        {"text": "cursor", "cls": "signed-in", "working": True, "title": "cursor — signed in"},
        {"text": "codex 14:20", "cls": "cooling", "working": False, "title": "codex — cooling until 14:20"},
        {"text": "gemini", "cls": "missing", "working": False, "title": "gemini — missing"}]
    assert json.loads(off) == []


def test_the_face_deck_hands_a_pane_setting_to_the_router_pane(tmp_path, monkeypatch):
    """source: spec proposals/coding-router.md R3 gate "the owner's own hand on the pane"
    On the face: the router opens as a panel, a control's set op reaches the
    pane, the pane writes config.json, the tape gets the one note, and the
    repainted form shows the new mode."""
    from tests.test_face_panes import _FakeServer, _state
    from xlii import active_session
    from xlii.face_panes import FaceDeck
    from xlii.workbench import BUILTIN_WORKBENCHES

    monkeypatch.setattr(CR, "lanes_status", _statuses())
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.cfg = _cfg(seats=["sarah"], lanes=["cursor", "codex"])
    prev = active_session.set_active_session(state)
    try:
        server = _FakeServer(state)
        deck = FaceDeck(server)
        assert deck.open_panel("router")
        deck.handle({"type": "pane_action", "pane": "router", "op": "set", "address": "router://mode", "value": "auto"})
    finally:
        active_session.set_active_session(prev)
    assert state.cfg.coding_router["mode"] == "auto" and state.cfg.saves == 1
    notes = [e for e in server.sent if e.get("type") == "meta_message"]
    assert notes[-1]["text"] == "coding router: mode auto"
    pane = next(p for p in server.events("pane_deck")[-1]["panes"] if p["id"] == "router")
    assert 'class="on" data-set="router://mode" data-value="auto"' in pane["form"]["html"]


def test_a_claimed_proposal_with_no_tool_call_is_caught():
    """source: invariant a seat's claim of an action needs the tool call that did it
    With propose_routing on the palette, "use Codex for tests from now on" is an
    ask for it, and a reply that says the change was proposed is a claim the
    harness checks against the turn's tool calls."""
    from xlii.action_claims import vocabulary

    vocab = vocabulary([CR.PROPOSE_TOOL, "delegate_harness"], [])
    assert vocab.asked("use Codex for tests from now on")
    assert vocab.claim("I proposed the change: tests go to codex.")
    assert vocabulary(["delegate_harness"], []).claim("I proposed the change.") is None


def test_a_prefer_row_in_the_flags_spelling_proposes_the_same_line(tmp_path):
    """source: shape"""
    cfg = _cfg(seats=["sarah"], mode="fine-tune", lanes=["cursor", "codex"])
    as_map, _ = CR.propose_routing(_ctx(tmp_path, cfg), {"prefer": {"tests": ["codex"], "edit": ["cursor"]}})
    as_flag, _ = CR.propose_routing(_ctx(tmp_path, cfg), {"prefer": "tests=codex;edit=cursor"})
    assert as_map == as_flag and '--router-prefer "tests=codex;edit=cursor"' in as_flag
