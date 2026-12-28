"""One click back to Mojo (owner, 2026-10-18).

"i have no way to get back to 'mojo' once i get in a chat with an agent.
except for typing off.. which is a weird way to end a chat. its not a natural
thing you wanna type. so i was thinking possibly mojo gets a faux listing in
the roster so a user can select him that way and/or.."

Mojo is pinned at the top of the agent strip (the house, not a seat — never
in the roster data) and the footer's ``chat · <seat>`` gains ``← mojo``. Both
send ``switch_seat`` with ``house: true``; the server runs the bare ``/chat``,
the quiet switch a seat click runs, to the house's own talk persona."""

from __future__ import annotations

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state


def _server(tmp_path):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append  # type: ignore[method-assign]
    return server, sent


def test_the_mojo_entry_runs_the_bare_chat_switch_quietly(tmp_path, monkeypatch):
    """source: owner 2026-10-18 "i have no way to get back to 'mojo' once i get in a chat with an agent. except for typing off.. which is a weird way to end a chat." """
    from xlii.serve_face.seat_turns import QuietLine

    server, sent = _server(tmp_path)
    monkeypatch.setattr("xlii.glass.face_may_accept", lambda text: (True, ""))
    lines: list = []
    server.submit = lambda text: lines.append(text) or True  # type: ignore[method-assign]
    server._dispatch_client_message("switch_seat", {"type": "switch_seat", "house": True},
                                    conn_glass=False, mode="full")
    server._dispatch_client_message("switch_seat", {"type": "switch_seat", "seat": "sarah"},
                                    conn_glass=False, mode="full")
    assert lines == ["/chat", "/chat sarah"]
    assert all(isinstance(t, QuietLine) for t in lines)   # no user row on the tape
    assert not [e for e in sent if e.get("type") == "error"]
    # a truthy non-bool is not the house flag: a seat name is still required
    server._dispatch_client_message("switch_seat", {"type": "switch_seat", "house": "yes"},
                                    conn_glass=False, mode="full")
    assert sent[-1]["type"] == "error" and lines == ["/chat", "/chat sarah"]


def test_the_bare_chat_lands_on_the_house_persona(monkeypatch):
    """source: invariant bare /chat sits with the journal (factory_persona_id), the persona the strip's pinned entry names as the house"""
    from xlii.persona import factory_persona_id
    from xlii.repl_cmds import switch

    asked: list = []
    monkeypatch.setattr("xlii.cmds.sessions._resolve_persona_to_load",
                        lambda name: asked.append(name) or None)
    cfg = SimpleNamespace(fallback_persona="")
    ctx = {"console": SimpleNamespace(print=lambda *a, **k: None),
           "state": SimpleNamespace(cfg=cfg, profile=None, persona=None)}
    assert switch.h_chat("/chat", ctx) is True
    assert asked == [factory_persona_id(cfg)] == ["mojo"]


def test_mojo_is_the_house_never_a_roster_seat(tmp_path):
    """source: owner 2026-10-18 "possibly mojo gets a faux listing in the roster so a user can select him that way" — faux: the strip shows him, the roster data never holds him"""
    from xlii.roster import load_roster

    server, _sent = _server(tmp_path)
    ev = server.chrome_state()
    assert ev["house"] == "mojo"
    assert "mojo" not in [s["name"] for s in ev["seats"]]
    assert "mojo" not in load_roster().seats


_STRIP_HARNESS = r"""
const noop = () => {};
function node(tag) {
  const n = { tag, children: [], attrs: {}, dataset: {}, style: {}, _on: {}, className: "",
    classList: { add(c) { n.className += " " + c; }, remove: noop, toggle: noop, contains: () => false },
    setAttribute(k, v) { n.attrs[k] = String(v); }, getAttribute(k) { return n.attrs[k]; },
    appendChild(c) { n.children.push(c); return c; }, addEventListener(t, f) { n._on[t] = f; },
    querySelector: () => null, querySelectorAll: () => [] };
  Object.defineProperty(n, "textContent", { set(v) { if (v === "") n.children = []; n._text = v; },
                                            get() { return n._text || ""; } });
  return n;
}
const strip = node("nav");
globalThis.document = { documentElement: node("html"), body: node("body"), head: node("head"),
  getElementById: (id) => (id === "agent-strip" ? strip : null),
  querySelector: () => null, querySelectorAll: () => [], createElement: node, addEventListener: noop };
globalThis.window = globalThis;
globalThis.localStorage = { getItem: () => null, setItem: noop };
globalThis.matchMedia = () => ({ matches: false, addEventListener: noop });
const { PaneDeckView } = await import(PANES);
const { InputBar } = await import(INPUT);
const sent = [];
const deck = Object.create(PaneDeckView.prototype);
Object.assign(deck, { wire: { send: (m) => sent.push(m) }, agentSeats: [{ name: "sarah", hint: "" }],
                      agentPersona: "sarah", agentHouse: "mojo", agentLooks: {} });
deck.renderAgentStrip();
const out = {};
const label = (c) => c.className.includes("strip-house") ? "house:" + c.attrs["aria-pressed"]
  : c.className.includes("strip-rule") ? "rule" : c.className.includes("strip-expand") ? "expand"
  : c.className.includes("strip-gap") ? "gap" : "seat:" + c.attrs["aria-label"];
out.order = strip.children.map(label);
out.face = strip.children[0].children[0].src;
strip.children[0]._on.click();
out.sent = sent.slice();
deck.agentPersona = "mojo";
deck.renderAgentStrip();
out.lit = label(strip.children[0]);
deck.agentHouse = ""; deck.agentSeats = [];
deck.renderAgentStrip();
out.noHouse = strip.children.map(label);
// the footer's "← mojo": shown beside chat · <seat>, gone in Mojo's own talk
const bar = Object.create(InputBar.prototype);
const span = () => ({ textContent: "", dataset: {}, classList: { toggle: noop } });
bar.els = { modeChip: span(), hint: span(), exitHint: span(), input: { placeholder: "" }, backHouse: { hidden: true } };
bar._paintFlip = noop; bar._onInputValue = noop;
bar.applyModeState({ mode: "chat", posture: "chat", persona: "sarah" });
out.backInSeat = bar.els.backHouse.hidden;
out.chip = bar.els.modeChip.textContent;
bar.applyModeState({ mode: "chat", posture: "chat", persona: "" });
out.backInHouse = bar.els.backHouse.hidden;
console.log(JSON.stringify(out));
"""


def test_the_strip_paints_mojo_first_and_the_chip_offers_the_way_back(tmp_path):
    """source: owner 2026-10-18 "possibly mojo gets a faux listing in the roster so a user can select him that way and/or.." """
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "strip.mjs"
    script.write_text(
        f"const PANES = {json.dumps((ASSETS / 'js/panes.js').resolve().as_uri())};\n"
        f"const INPUT = {json.dumps((ASSETS / 'js/input.js').resolve().as_uri())};\n"
        + _STRIP_HARNESS, encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["order"] == ["house:false", "rule", "expand", "gap", "seat:sarah"]
    assert out["face"] == "img/avatar.png"
    assert out["sent"] == [{"type": "switch_seat", "house": True}]
    assert out["lit"] == "house:true"
    assert out["noHouse"] == ["expand"]
    assert out["backInSeat"] is False and out["chip"] == "chat · sarah"
    assert out["backInHouse"] is True


def test_both_doors_share_one_client_path():
    """source: shape"""
    app = (ASSETS / "js/app.js").read_text()
    html = (ASSETS / "index.html").read_text()
    panes = (ASSETS / "js/panes.js").read_text()
    door = app.split("window.__xliiBackToHouse = () => {", 1)[1].split("\n};", 1)[0]
    assert 'wire.send({ type: "switch_seat", house: true })' in door
    assert 'lastPersona === lastHouse && lastPosture === "chat"' in door
    assert 'els.backHouse.addEventListener("click", () => window.__xliiBackToHouse())' in app
    assert "house: ev.house != null ? String(ev.house) : undefined" in app
    assert html.index('id="mode-chip"') < html.index('id="back-house"') < html.index('id="hint"')
    render = panes.split("renderAgentStrip() {", 1)[1].split("\n  }\n", 1)[0]
    assert render.index("strip-house") < render.index("strip-rule") < render.index('pane: "roster"')
    assert "window.__xliiBackToHouse()" in render


_FLIP_STUB = r"""
const noop = () => {};
function node(tag) {
  const n = { tag, children: [], attrs: {}, dataset: {}, style: {}, _on: {}, className: "",
    hidden: false, value: "", title: "", src: "", srcset: "", alt: "",
    classList: { add(c) { n.className += " " + c; }, remove: noop, toggle: noop, contains: () => false },
    setAttribute(k, v) { n.attrs[k] = String(v); if (k === "src") n.src = String(v); },
    getAttribute(k) { return k === "src" ? n.src : n.attrs[k]; },
    appendChild(c) { n.children.push(c); return c; }, addEventListener(t, f) { n._on[t] = f; },
    querySelector: () => null, querySelectorAll: () => [] };
  Object.defineProperty(n, "textContent", { set(v) { if (v === "") n.children = []; n._text = v; },
                                            get() { return n._text || ""; } });
  return n;
}
globalThis.document = { documentElement: node("html"), body: node("body"), head: node("head"),
  getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
  createElement: node, addEventListener: noop };
globalThis.window = globalThis;
globalThis.window.addEventListener = noop;
globalThis.localStorage = { getItem: () => null, setItem: noop };
globalThis.matchMedia = () => ({ matches: false, addEventListener: noop });
const { InputBar } = await import(INPUT);
const sent = [];
const wire = { send: (m) => sent.push(m) };
const flip = node("button");
const mark = node("img");
mark.src = "img/stamp-steel.png?v=mark2";
flip.appendChild(mark);
const els = {
  input: node("textarea"), send: node("button"), stop: node("button"), flip, flipMark: mark,
  approve: node("button"), deny: node("button"), filepick: node("input"), shell: node("div"),
  modeChip: node("span"), hint: node("span"), exitHint: node("span"),
};
window.__xliiBackToHouse = () => wire.send({ type: "switch_seat", house: true });
const bar = new InputBar(wire, els);
bar.house = "mojo";
const click = () => flip._on.click();
const out = {};
window.__xliiSeatLooks = { doctor: { icon: "/look/doctor.png" } };
bar.applyModeState({ mode: "chat", posture: "chat", persona: "doctor" });
out.seat = flip.dataset.seat;
out.src = mark.src;
out.title = flip.title;
click();
out.sent = sent.slice();
sent.length = 0;
bar.busy = true;
click();
out.busySent = sent.slice();
sent.length = 0;
bar.busy = false;
window.__xliiSeatLooks = {};
bar.applyModeState({ mode: "chat", posture: "chat", persona: "doctor" });
out.stroke = mark.src;
bar.applyModeState({ mode: "chat", posture: "chat", persona: "" });
out.emptySeat = flip.dataset.seat || "";
out.emptySrc = mark.src;
click();
out.emptySent = sent.slice();
sent.length = 0;
bar.applyModeState({ mode: "chat", posture: "chat", persona: "doctor", overlay: "claude" });
out.overlaySeat = flip.dataset.seat || "";
click();
out.overlaySent = sent.slice();
sent.length = 0;
bar.applyModeState({ mode: "code", posture: "code" });
out.codeSeat = flip.dataset.seat || "";
out.codeSrc = mark.src;
console.log(JSON.stringify(out));
"""


def test_flip_click_returns_to_mojo_from_a_seat_tape(tmp_path):
    """source: owner — strip hidden, the flip click is the way back to Mojo"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "flip.mjs"
    script.write_text(
        f"const INPUT = {json.dumps((ASSETS / 'js/input.js').resolve().as_uri())};\n"
        + _FLIP_STUB, encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["seat"] == "doctor"
    assert out["src"] == "/look/doctor.png"
    assert out["title"] == "back to mojo"
    assert out["sent"] == [{"type": "switch_seat", "house": True}]
    assert out["busySent"] == [{"type": "switch_seat", "house": True}]
    assert out["stroke"].startswith("data:image/svg+xml,")
    assert "stamp-steel.png" not in out["stroke"]
    assert out["emptySeat"] == ""
    assert "stamp-steel.png" in out["emptySrc"] and "mirror" not in out["emptySrc"]
    assert out["emptySent"] == [{"type": "set_posture", "posture": "code"}]
    assert out["overlaySeat"] == ""
    assert out["overlaySent"] == [{"type": "exit_overlay"}]
    assert out["codeSeat"] == ""
    assert "stamp-steel-mirror.png" in out["codeSrc"]


def test_ctrl_m_stays_the_posture_flip_and_back_house_stays():
    """source: owner — strip hidden, the flip click is the way back to Mojo"""
    html = (ASSETS / "index.html").read_text()
    app = (ASSETS / "js/app.js").read_text()
    js = (ASSETS / "js/input.js").read_text()
    assert 'id="back-house"' in html
    assert 'els.backHouse.addEventListener("click", () => window.__xliiBackToHouse())' in app
    key = js.split('e.code !== "KeyM"', 1)[1].split('document.addEventListener("keyup"', 1)[0]
    assert "this._flip();" in key and "__xliiBackToHouse" not in key
    assert 'addEventListener("click", () => this._flipClick())' in js


_LAST_SEAT_STUB = r"""
function noop() {}
function node(tag) {
  const n = { tag, children: [], attrs: {}, dataset: {}, style: {}, _on: {}, className: "",
    hidden: false, value: "", title: "", src: "", srcset: "", alt: "",
    classList: { add(c) { n.className += " " + c; }, remove: noop, toggle: noop, contains: () => false },
    setAttribute(k, v) { n.attrs[k] = String(v); if (k === "src") n.src = String(v); if (k === "aria-label") n.ariaLabel = String(v); },
    getAttribute(k) { return k === "src" ? n.src : n.attrs[k]; },
    appendChild(c) { n.children.push(c); return c; }, addEventListener(t, f) { n._on[t] = f; },
    querySelector: () => null, querySelectorAll: () => [] };
  Object.defineProperty(n, "textContent", { set(v) { if (v === "") n.children = []; n._text = v; },
                                            get() { return n._text || ""; } });
  return n;
}
globalThis.document = { documentElement: node("html"), body: node("body"), head: node("head"),
  getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
  createElement: node, addEventListener: noop };
globalThis.window = globalThis;
globalThis.window.addEventListener = noop;
globalThis.localStorage = { getItem: () => null, setItem: noop };
globalThis.matchMedia = () => ({ matches: false, addEventListener: noop });
const { InputBar } = await import(INPUT);
const sent = [];
const wire = { send: (m) => sent.push(m) };
const flip = node("button");
const mark = node("img");
mark.src = "img/stamp-steel.png?v=mark2";
flip.appendChild(mark);
const els = {
  input: node("textarea"), send: node("button"), stop: node("button"), flip, flipMark: mark,
  approve: node("button"), deny: node("button"), filepick: node("input"), shell: node("div"),
  modeChip: node("span"), hint: node("span"), exitHint: node("span"),
};
window.__xliiSwitchSeat = (seat) => wire.send({ type: "switch_seat", seat });
const bar = new InputBar(wire, els);
bar.house = "mojo";
bar.returnSeat = "doctor";
const click = () => flip._on.click();
const out = {};
bar.applyModeState({ mode: "chat", posture: "chat", persona: "" });
out.title = flip.title;
out.src = mark.src;
out.seat = flip.dataset.seat || "";
click();
out.sent = sent.slice();
sent.length = 0;
bar._flip();
out.keySent = sent.slice();
sent.length = 0;
bar.applyModeState({ mode: "code", posture: "code" });
click();
out.labSent = sent.slice();
sent.length = 0;
bar.returnSeat = "";
bar.applyModeState({ mode: "chat", posture: "chat", persona: "" });
click();
out.cleared = sent.slice();
console.log(JSON.stringify(out));
"""


def test_mojo_click_returns_to_the_last_seat(tmp_path):
    """source: owner — after a seat, the flip is Mojo and that seat, not the lab"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "last-seat.mjs"
    script.write_text(
        f"const INPUT = {json.dumps((ASSETS / 'js/input.js').resolve().as_uri())};\n"
        + _LAST_SEAT_STUB, encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["title"] == "back to doctor"
    assert "stamp-steel.png" in out["src"]
    assert out["seat"] == ""
    assert out["sent"] == [{"type": "switch_seat", "seat": "doctor"}]
    assert out["keySent"] == [{"type": "set_posture", "posture": "code"}]
    assert out["labSent"] == [{"type": "set_posture", "posture": "chat"}]
    assert out["cleared"] == [{"type": "set_posture", "posture": "code"}]
    app = (ASSETS / "js/app.js").read_text()
    back = app.split("window.__xliiBackToHouse = () => {", 1)[1].split("if (els.backHouse)", 1)[0]
    assert back.index("bar.returnSeat = seat") < back.index("bar.noteSwitch(lastHouse)")
    refused = app.split('bar.noteSwitch("");', 1)[0].rsplit("if (ev.message", 1)[-1]
    assert "returnSeat" not in refused
