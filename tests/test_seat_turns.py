"""Switching seats while one works (owner, 2026-10-10).

"when i am in '/chat <anyagent>' mode, i cannot switch agents and talk to
another one and let the previous one work in the bg and just get the reply
when it comes … to not be able to switch agents while one works is bad."

One talk turn per seat on the face (``serve_face/seat_turns.py``): the strip
switches without a line on the tape, /chat passes the busy gate, a second seat
runs beside the first, a reply that finishes off screen lands under its own
seat's name, Stop halts the seat on screen, and an agent's own move keeps the
arrival rule while an owner's switch drops it."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from tests.test_serve_face import _fake_state
from xlii.serve_face import FaceServer
from xlii.serve_face.seat_turns import QuietLine


class _Seats:
    """A fake persona oneshot per seat: each blocks on its own gate, streams
    one chunk through the console it was handed, and answers by name."""

    def __init__(self):
        self.gates: dict[str, threading.Event] = {}
        self.started: dict[str, threading.Event] = {}
        self.calls: dict[str, dict] = {}
        self.agents: dict[str, SimpleNamespace] = {}
        self.doors: dict[str, str] = {}
        self.during: dict[str, object] = {}   # seat → fn(kw), run inside its turn after the gate

    def gate(self, seat):
        self.gates.setdefault(seat, threading.Event())
        self.started.setdefault(seat, threading.Event())
        return self.gates[seat]

    def wait_started(self, seat):
        self.gate(seat)
        return self.started[seat].wait(10)

    def __call__(self, persona, prompt, **kw):
        seat = persona.name
        self.gate(seat)
        self.calls[seat] = kw
        cancelled = []
        agent = SimpleNamespace(session=SimpleNamespace(), last_turn_model="",
                                request_cancel=lambda: cancelled.append(True),
                                cancels=cancelled)
        self.agents[seat] = agent
        kw["on_agent"](agent)
        self.started[seat].set()
        assert self.gates[seat].wait(10), seat
        if seat in self.during:
            self.during[seat](kw)
        if seat in self.doors:
            agent.session.emit_door({"action": f"land:{self.doors[seat]}"})
        kw["console"].on_content_chunk(f"{seat}-chunk")
        return f"{seat} answers {prompt}"


@pytest.fixture
def face(tmp_path, monkeypatch):
    monkeypatch.delenv("XLII_FG_TURNS", raising=False)
    seats = _Seats()
    monkeypatch.setattr("xlii.cmds.sessions.ask.run_persona_oneshot", seats)
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona",
                        lambda pid: SimpleNamespace(name=pid))
    monkeypatch.setattr("xlii.repl_cmds.mojo.build_mojo_ambient", lambda state, q, **k: "")
    monkeypatch.setattr("xlii.handoff.face_front_door", lambda *a, **k: (None, ""))
    monkeypatch.setattr("xlii.watch_digest.desk_note", lambda *a, **k: "")

    def fake_repl(state, text):
        if not text.startswith("/"):
            return None, False             # a bare line: an agent ask
        arg = text.split(None, 1)[1].strip() if " " in text.strip() else ""
        state.persona = SimpleNamespace(name=arg) if arg else None
        return None, True

    monkeypatch.setattr("xlii.repl.process_repl_input", fake_repl)
    state = _fake_state(tmp_path)
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list[dict] = []
    server.send = sent.append  # type: ignore[method-assign]
    state.console.on_content_chunk = lambda t: sent.append({"type": "assistant_chunk", "text": t})
    finished: list[tuple[bool, bool]] = []
    done = threading.Event()
    real_finish = server._finish_unit

    def finish(ok, **kw):
        real_finish(ok, **kw)
        finished.append((ok, kw.get("done", True)))
        done.set()

    server._finish_unit = finish  # type: ignore[method-assign]

    def run(line):
        """What the worker does with one queued line (posture chat)."""
        assert server.submit(line), line
        text = server._inputs.get_nowait()
        result = server._run_chat_input(text)
        if result != "bg":
            real_finish(bool(result))
        return text

    def wait_landed(seat):
        """Release ``seat``'s turn and wait for its unit to finish."""
        seats.gate(seat).set()
        assert done.wait(10), f"{seat}'s turn never ended"
        done.clear()
        assert seat not in server._seat_turns

    return SimpleNamespace(server=server, state=state, sent=sent, seats=seats, run=run,
                           wait_landed=wait_landed, finished=finished)


def test_strip_switch_paints_no_user_row(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    The agent strip's switch_seat runs /chat <seat> with no user row; a /chat
    the owner types by hand still shows what they typed."""
    srv = face.server
    srv._dispatch_client_message("switch_seat", {"type": "switch_seat", "seat": "sarah"},
                                 conn_glass=False, mode="full")
    line = srv._inputs.get_nowait()
    assert isinstance(line, QuietLine) and line == "/chat sarah"
    assert srv._run_chat_input(line) is True
    assert face.state.persona.name == "sarah"
    assert not [e for e in face.sent if e.get("type") == "user_turn"]
    face.run("/chat sample_seat")
    assert [e["text"] for e in face.sent if e.get("type") == "user_turn"] == ["/chat sample_seat"]
    # a name only — never a command line on the switch wire
    srv._dispatch_client_message("switch_seat", {"type": "switch_seat", "seat": "x; /reset"},
                                 conn_glass=False, mode="full")
    assert srv._inputs.empty() and face.sent[-1]["type"] == "error"


def test_switch_seats_mid_turn_and_the_reply_lands_under_its_own_seat(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    sarah works while the owner switches to sample_seat and talks to him; sarah's reply
    lands under her name when it comes, never streamed onto sample_seat's glass; one
    turn per seat."""
    srv, sent, seats = face.server, face.sent, face.seats
    face.run("/chat sarah")
    face.run("hello sarah")
    assert seats.wait_started("sarah")
    assert srv._agent_busy_here()
    # the same busy seat is not asked twice: refused at the gate and in the turn path
    assert srv.submit("again sarah") is False
    n = len(sent)
    assert srv._run_chat_input("again sarah") is True
    assert "sarah's turn is already running" in sent[-1]["text"] and len(sent) == n + 1
    # /chat passes the gate while sarah works; the strip's switch too
    assert srv._allowed_while_agent("/chat sample_seat")
    srv._dispatch_client_message("switch_seat", {"type": "switch_seat", "seat": "sample_seat"},
                                 conn_glass=False, mode="full")
    assert srv._run_chat_input(srv._inputs.get_nowait()) is True
    assert {"type": "seat_switch", "seat": "sample_seat", "working": False} in sent
    assert sent[-1] == {"type": "busy_state", "hard": True, "agent": False}
    assert not srv._agent_busy_here()
    # sample_seat's turn runs beside sarah's
    face.run("hello sample_seat")
    assert seats.wait_started("sample_seat")
    assert set(srv._seat_turns) == {"sarah", "sample_seat"}
    # sarah finishes off screen: a receipt, then her bubble under her own name
    dones = [e for e in sent if e.get("type") == "turn_done"]
    face.wait_landed("sarah")
    receipt = [e for e in sent if e.get("type") == "tool_finished"]
    assert receipt and receipt[-1]["name"] == "sarah · talk" and receipt[-1]["content"] == "hello sarah"
    answers = [e for e in sent if e.get("type") == "assistant_answer"]
    assert [(a["role"], a["landed"]) for a in answers] == [("sarah", True)]
    assert answers[0]["markdown"] == "sarah answers hello sarah"
    assert {"type": "assistant_chunk", "text": "sarah-chunk"} not in sent     # never streamed onto sample_seat's glass
    assert face.finished[-1] == (True, False)                                # no turn_done for an off-screen land
    assert [e for e in sent if e.get("type") == "turn_done"] == dones
    assert seats.calls["sarah"]["persist"] is True                            # her memory keeps the turn
    rows = [(t["role"], t["text"], t.get("who", "")) for t in srv.stream_turns()]
    assert ("user", "hello sarah", "") in rows and ("assistant", "sarah answers hello sarah", "sarah") in rows
    assert ("user", "hello sample_seat", "") in [(r, t, w) for r, t, w in rows]       # sample_seat's line still in flight
    assert srv._agent_busy_here()                                             # sample_seat, on screen, still works
    # sample_seat finishes on screen: his stream and his answer, then turn_done
    face.wait_landed("sample_seat")
    assert {"type": "assistant_chunk", "text": "sample_seat-chunk"} in sent
    answers = [e for e in sent if e.get("type") == "assistant_answer"]
    assert (answers[-1]["role"], answers[-1]["landed"]) == ("sample_seat", False)
    assert sent[-1]["type"] == "turn_done" and not srv._agent_running.is_set()


def test_switching_back_shows_the_seat_still_working(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    Back on a seat that is mid-turn: the face says it is working, the busy
    chrome is that seat's, and its stream and reply paint there again."""
    srv, sent, seats = face.server, face.sent, face.seats
    face.run("/chat sarah")
    face.run("look into the logs please")
    assert seats.wait_started("sarah")
    face.run("/chat sample_seat")
    face.run("/chat sarah")
    assert {"type": "seat_switch", "seat": "sarah", "working": True} in sent
    assert any(e.get("text") == "sarah · still working on: look into the logs please" for e in sent)
    assert [e for e in sent if e.get("type") == "busy_state"][-1] == {"type": "busy_state", "hard": True, "agent": True}
    assert srv.submit("another") is False                                    # sarah is busy again on screen
    face.wait_landed("sarah")
    answers = [e for e in sent if e.get("type") == "assistant_answer"]
    assert (answers[-1]["role"], answers[-1]["landed"]) == ("sarah", False)   # back on screen: lands in place
    assert {"type": "assistant_chunk", "text": "sarah-chunk"} in sent        # streaming resumed


def test_stop_halts_only_the_seat_on_screen(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    Stop cancels the turn of the seat on screen; the seat working off screen
    keeps working."""
    srv, seats = face.server, face.seats
    face.run("/chat sarah")
    face.run("hello sarah")
    assert seats.wait_started("sarah")
    face.run("/chat sample_seat")
    face.run("hello sample_seat")
    assert seats.wait_started("sample_seat")
    sarah, sample_seat = srv._seat_turns["sarah"], srv._seat_turns["sample_seat"]
    srv.cancel()
    assert sample_seat.cancelled.is_set() and seats.agents["sample_seat"].cancels == [True]
    assert not sarah.cancelled.is_set() and seats.agents["sarah"].cancels == []
    assert seats.calls["sarah"]["cancelled"]() is False and seats.calls["sample_seat"]["cancelled"]() is True
    face.wait_landed("sample_seat")
    face.wait_landed("sarah")


def test_door_land_follows_the_agent_but_not_after_an_owner_switch(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    An agent-driven land (desk_switch from the turn) keeps the arrival rule;
    after an owner seat switch mid-turn it is dropped, never applied over the
    seat the owner moved to."""
    srv, sent, seats = face.server, face.sent, face.seats
    lands: list[str] = []
    stuck: list[str] = []
    srv._apply_door_land = lands.append  # type: ignore[method-assign]
    srv._stick_switch_reply_on_arrival = stuck.append  # type: ignore[method-assign]
    # an agent's move: no owner switch during the turn → applied after it, reply on arrival
    face.run("/chat sarah")
    seats.doors["sarah"] = "mcTesty"
    face.run("take me to mcTesty")
    face.wait_landed("sarah")
    assert lands == ["mcTesty"] and stuck == ["sarah answers take me to mcTesty"]
    # the owner moved during the turn → the land is dropped, said once
    seats.gates.clear()
    seats.started.clear()
    seats.doors["sarah"] = "otherproj"
    face.run("now otherproj")
    assert seats.wait_started("sarah")
    face.run("/chat sample_seat")
    face.wait_landed("sarah")
    assert lands == ["mcTesty"] and stuck == ["sarah answers take me to mcTesty"]
    assert any(e.get("text") == "sarah asked to switch to otherproj — not applied: "
                                "you switched seats during the turn" for e in sent)
    assert srv._pending_door_land is None


def test_a_lab_turn_still_holds_the_switch(tmp_path):
    """source: invariant /chat rewrites the live agent's thread, so it waits for a lab turn
    A lab turn on the session's own agent still refuses /chat; only seat turns
    let it through."""
    srv = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    srv._agent_running.set()                 # a turn on the session's own agent ([$] lab)
    assert srv._lab_turn_running() and srv._agent_busy_here()
    assert not srv._allowed_while_agent("/chat sample_seat")
    assert srv.submit("/chat sample_seat") is False


def test_the_browser_switches_silently_and_keeps_queued_lines_with_their_seat():
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    The browser lets /chat through while a seat works, keeps a queued line with
    the seat it was typed to, drops the other seat's stream on a switch, and
    lands an off-screen reply above the live stream."""
    from tests.test_face_assets import ASSETS

    input_js = (ASSETS / "js/input.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    tape = (ASSETS / "js/transcript.js").read_text()
    allowed = input_js.split("_allowedWhileAgent(text) {", 1)[1].split("\n  }\n", 1)[0]
    assert '|| token === "chat"' in allowed
    assert "this._queue.push({ id: ++this._qid, text: line, seat: this._typingSeat() });" in input_js
    drain = input_js.split("drainQueue() {", 1)[1].split("\n  }\n", 1)[0]
    assert "this._queue.findIndex((q) => this._queuedHere(q))" in drain
    assert 'case "seat_switch":' in app and "bar.setSeat(ev.seat);" in app and "bar.setSeat(ev.persona);" in app
    assert "_on_seat_switch(_ev) {" in tape and "const live = ev.landed ? this._stream : null;" in tape
    assert "this.root.insertBefore(el, live);" in tape



def _wait_for(pred, what):
    import time

    deadline = time.monotonic() + 10
    while not pred():
        assert time.monotonic() < deadline, what
        time.sleep(0.01)


def test_stop_on_one_seat_leaves_another_seats_approval(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    sarah's approval raised off screen names her, and Stop on idle sample_seat does
    not answer it; Stop back on sarah's seat denies it."""
    from xlii.serve_face.wire import _ConfirmBridge

    srv, sent, seats = face.server, face.sent, face.seats
    srv.confirm = _ConfirmBridge(srv.send)
    answers: list = []
    seats.during["sarah"] = lambda kw: answers.append(srv.confirm.ask("rm -rf build/ — allow?"))
    face.run("/chat sarah")
    face.run("clean the build dir")
    assert seats.wait_started("sarah")
    face.run("/chat sample_seat")                     # the owner moves to sample_seat, sample_seat idle
    seats.gate("sarah").set()                 # sarah reaches her gate off screen
    _wait_for(lambda: any(e.get("type") == "confirm_request" for e in sent), "no gate")
    req = [e for e in sent if e.get("type") == "confirm_request"][-1]
    assert req["seat"] == "sarah" and req["prompt"] == "rm -rf build/ — allow?"
    srv.cancel()                              # Stop on sample_seat
    assert answers == [] and srv.confirm._pending
    assert not srv._seat_turns["sarah"].cancelled.is_set()
    assert not srv._turn_cancelled.is_set()   # no face-wide flag to drop a later land
    face.run("/chat sarah")
    srv.cancel()                              # Stop on sarah: her gate and her turn
    _wait_for(lambda: answers, "sarah's gate never answered")
    assert answers == [""]
    face.wait_landed("sarah")


def test_kill_live_shell_reaches_only_its_owners_shells(tmp_path):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    A shell a turn starts is that turn's — also from the tool pool (bound) —
    and Stop on another owner, or on unowned work, leaves it running."""
    from concurrent.futures import ThreadPoolExecutor

    from xlii.shell_run import capture, kill_live_shell, live_shell_running
    from xlii.turn_owner import bound, owned_by

    sarah, sample_seat = object(), object()
    done: dict = {}

    def run(owner, name):
        with owned_by(owner):
            with ThreadPoolExecutor(max_workers=1) as ex:   # the agent's tool pool
                done[name] = ex.submit(bound(capture), "sleep 20", tmp_path).result()

    threads = [threading.Thread(target=run, args=(o, n)) for o, n in ((sarah, "sarah"), (sample_seat, "sample_seat"))]
    for t in threads:
        t.start()
    try:
        _wait_for(lambda: live_shell_running(), "no shell started")
        import time

        time.sleep(0.3)                                      # both groups up
        assert kill_live_shell(owner=None) is False          # unowned only: none here
        assert kill_live_shell(owner=sample_seat) is True
        threads[1].join(10)
        assert done["sample_seat"].cancelled and "sarah" not in done
        assert live_shell_running()
    finally:
        kill_live_shell()
        for t in threads:
            t.join(10)
    assert done["sarah"].cancelled


def test_a_cc_posts_against_the_desk_the_turn_started_on(face, tmp_path, monkeypatch):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    Mojo's CC fallback posts the house job against the turn's own desk, not
    the island the owner switched to mid-turn."""
    srv, seats = face.server, face.seats
    desk = face.state.project
    posted: list = []
    monkeypatch.setattr("xlii.cc_watch.cc_mentions", lambda text: ["sarah"])
    monkeypatch.setattr("xlii.cc_watch.cc_note", lambda s: "")
    monkeypatch.setattr("xlii.cc_watch.add_watch", lambda *a, **k: None)
    monkeypatch.setattr(type(srv), "_cc_snapshot", lambda self: (None, set()))
    monkeypatch.setattr("xlii.seat_run.post_house_seat",
                        lambda seat, ask, cfg, **k: posted.append(k["session_project"])
                        or (SimpleNamespace(id="j1"), True))

    def island_repl(state, text):          # /chat <name> stands the session on that seat's island
        arg = text.split(None, 1)[1].strip()
        state.persona = SimpleNamespace(name=arg)
        state.project = SimpleNamespace(project_root=tmp_path / arg, name=f"chat/{arg}",
                                        local_only=True, xli_dir=tmp_path / arg)
        return None, True

    monkeypatch.setattr("xlii.repl.process_repl_input", island_repl)
    face.run("can you have @sarah look at the logs")
    mojo = next(iter(srv._seat_turns))
    assert seats.wait_started(mojo)
    face.run("/chat sample_seat")
    assert face.state.project is not desk
    face.wait_landed(mojo)
    assert posted == [desk.project_root]


def test_once_pins_are_spent_by_the_turn_they_rode(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    A --once pin rides the turn it was pinned for and is spent when that turn
    starts, on its own desk — an owner switch mid-turn cannot keep it alive."""
    seats, state = face.seats, face.state
    state.attached_files = [{"path": "/tmp/notes.txt", "once": True, "enabled": True}]
    spent: list = []

    def consume():
        for e in state.attached_files:
            if e.get("once") and e.get("enabled"):
                e["enabled"] = False
                spent.append(e["path"])

    state.consume_once_attachments = consume
    state.live_attachment_paths = lambda: [e["path"] for e in state.attached_files if e.get("enabled")]
    face.run("/chat sarah")
    face.run("read my notes")
    assert seats.wait_started("sarah")
    assert seats.calls["sarah"]["attachments"] == ["/tmp/notes.txt"]
    assert spent == ["/tmp/notes.txt"]                 # spent before any switch
    face.run("/chat sample_seat")
    face.run("/chat sarah")
    face.wait_landed("sarah")
    assert spent == ["/tmp/notes.txt"]


def test_lab_posture_is_free_beside_a_seat_turn(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    In lab posture only a lab turn is busy: a seat working in talk leaves
    the lab free, Stop there halts nothing of the seat's, and a lab ask is
    refused by the seat's name."""
    srv, sent, seats = face.server, face.sent, face.seats
    face.run("/chat sarah")
    face.run("hello sarah")
    assert seats.wait_started("sarah")
    srv.posture = "code"
    assert not srv._agent_busy_here()
    srv.cancel()
    assert not srv._seat_turns["sarah"].cancelled.is_set() and not srv._turn_cancelled.is_set()
    assert srv._run_code_input("refactor the parser") is True
    assert sent[-1]["text"] == "sarah working in talk — a lab turn waits for it"
    srv.posture = "chat"
    face.wait_landed("sarah")


def test_the_input_bar_keeps_lines_with_their_seat_and_gate(tmp_path):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    In the browser: a line typed after clicking a seat goes to that seat, one
    queued before stays with the first; another seat's gate is labelled with
    its name and holds back only that seat's lines; Stop leaves it alone."""
    import json
    import shutil
    import subprocess

    from tests.test_face_assets import ASSETS

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "bar.mjs"
    script.write_text(
        "import { InputBar } from " + json.dumps(str((ASSETS / "js/input.js").resolve())) + ";\n"
        + r"""
const sent = [];
const bar = Object.create(InputBar.prototype);
Object.assign(bar, {
  wire: { send: (m) => { sent.push(m); return true; } },
  els: { input: { value: "", focus() {} }, confirmPrompt: { textContent: "" }, confirmbar: { hidden: true },
         approve: { focus() {} } },
  busy: false, agentBusy: true, seat: "sarah", _seatAsked: "", _queue: [], _qid: 0,
  _confirmId: null, _confirmSeat: "", _confirms: new Map(), posture: "chat",
});
for (const k of ["_pushHistory", "_autosize", "_compHide", "_paintQueue", "_paintBusy", "_hbTick"]) bar[k] = () => {};
bar._enqueue("for sarah");                 // sarah busy: queued for her
bar.noteSwitch("sample_seat");                     // the strip click, before the server answers
bar._enqueue("for sample_seat");
const seats = bar._queue.map((q) => q.seat).join(",");
if (seats !== "sarah,sample_seat") { console.log("tags " + seats); process.exit(2); }
bar.setSeat("sample_seat");                        // the server: sample_seat on screen, idle
bar.agentBusy = false;
bar.showConfirm({ id: "g1", prompt: "allow rm -rf build/?", seat: "sarah" });
if (bar.els.confirmPrompt.textContent !== "sarah · allow rm -rf build/?") process.exit(3);
bar.drainQueue();                          // sample_seat's line goes; sarah's gate holds only hers
if (sent.length !== 1 || sent[0].text !== "for sample_seat") { console.log(JSON.stringify(sent)); process.exit(4); }
bar.busy = false;
bar.drainQueue();                          // sarah's line waits for sarah's seat
if (sent.length !== 1) process.exit(5);
if (bar._confirmHere()) process.exit(6);   // Stop on sample_seat does not answer sarah's gate
bar.setSeat("sarah");
if (!bar._confirmHere() || !bar._gateHolds(bar._queue[0])) process.exit(7);
console.log("ok");
""",
        encoding="utf-8",
    )
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout


def _pool_gate(srv, answers, name):
    """A tool raising its gate from the agent's tool pool, as agent_dispatch does."""
    from concurrent.futures import ThreadPoolExecutor

    from xlii.turn_owner import bound

    def during(kw):
        with ThreadPoolExecutor(max_workers=1) as ex:
            answers[name] = ex.submit(bound(lambda: srv.confirm.ask(f"{name}: allow curl?"))).result()

    return during


def test_two_seats_approvals_are_both_answered(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    sarah's and sample_seat's approvals open at once: answering sample_seat's shows sarah's
    again, a switch to sarah asks hers again under the same id, and both are
    answered — neither is lost to the other or to the timeout."""
    from xlii.serve_face.wire import _ConfirmBridge

    srv, sent, seats = face.server, face.sent, face.seats
    srv.confirm = _ConfirmBridge(srv.send)
    answers: dict = {}
    seats.during["sarah"] = _pool_gate(srv, answers, "sarah")
    seats.during["sample_seat"] = _pool_gate(srv, answers, "sample_seat")
    face.run("/chat sarah")
    face.run("fetch the page")
    assert seats.wait_started("sarah")
    face.run("/chat sample_seat")
    face.run("fetch the other page")
    assert seats.wait_started("sample_seat")

    def requests():
        return [e for e in sent if e.get("type") == "confirm_request"]

    seats.gate("sarah").set()
    _wait_for(lambda: len(requests()) == 1, "sarah's gate never asked")
    seats.gate("sample_seat").set()
    _wait_for(lambda: len(requests()) == 2, "sample_seat's gate never asked")
    sarah_id, sample_seat_id = requests()[0]["id"], requests()[1]["id"]
    assert [r["seat"] for r in requests()] == ["sarah", "sample_seat"]
    srv.confirm.resolve(sample_seat_id, True)
    _wait_for(lambda: "sample_seat" in answers, "sample_seat's gate never answered")
    assert {"type": "confirm_closed", "id": sample_seat_id} in sent     # the client drops it, shows sarah's
    assert "sarah" not in answers and list(srv.confirm._pending) == [sarah_id]
    n = len(requests())
    face.run("/chat sarah")                                     # asked again on the switch
    again = requests()[n:]
    assert [r["id"] for r in again] == [sarah_id] and again[0]["seat"] == "sarah"
    srv.confirm.resolve(sarah_id, True)
    _wait_for(lambda: "sarah" in answers, "sarah's gate never answered")
    assert answers == {"sample_seat": "y", "sarah": "y"}
    _wait_for(lambda: len(face.finished) == 2 and not srv._seat_turns, "the turns never ended")


def test_a_pending_approval_is_asked_again_on_connect(tmp_path):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    A gate raised with no client on the wire (or mid-handshake, when sends
    drop) is asked again, under its own id, when a client connects."""
    from tests.test_serve_face import _LIVE_SERVERS, _connect, _recv_until, _start_server

    state = _fake_state(tmp_path)
    port, _t = _start_server(state)
    srv = _LIVE_SERVERS[-1][0]
    answer: list = []
    gate = threading.Thread(target=lambda: answer.append(srv.confirm.ask("allow curl?")), daemon=True)
    gate.start()
    _wait_for(lambda: srv.confirm._pending, "the gate never opened")
    (cid,) = list(srv.confirm._pending)
    conn = _connect(port)
    try:
        ev, _seen = _recv_until(conn, "confirm_request", limit=80)
        assert ev["id"] == cid and ev["prompt"] == "allow curl?"
        srv.confirm.resolve(cid, True)
        gate.join(10)
        assert answer == ["y"]
    finally:
        conn.close()


def test_resending_a_gate_keeps_one_entry_per_id(tmp_path):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    Asking a pending gate again sends the same request (same id) — and the
    browser's gate queue replaces it, never shows it twice."""
    import json
    import shutil
    import subprocess

    from tests.test_face_assets import ASSETS
    from xlii.serve_face.wire import _ConfirmBridge

    sent: list = []
    bridge = _ConfirmBridge(sent.append)
    t = threading.Thread(target=lambda: bridge.ask("allow rm?"), daemon=True)
    t.start()
    _wait_for(lambda: bridge._pending, "the gate never opened")
    assert bridge.resend_pending() == 1 and sent[0] == sent[1]
    bridge.deny_all()
    t.join(10)
    assert sent[-1] == {"type": "confirm_closed", "id": sent[0]["id"]}
    assert bridge.resend_pending() == 0

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "gates.mjs"
    script.write_text(
        "import { InputBar } from " + json.dumps(str((ASSETS / "js/input.js").resolve())) + ";\n"
        + r"""
const sent = [];
const bar = Object.create(InputBar.prototype);
Object.assign(bar, {
  wire: { send: (m) => { sent.push(m); return true; } },
  els: { input: { value: "", focus() {} }, confirmPrompt: { textContent: "" }, confirmbar: { hidden: true },
         approve: { focus() {} } },
  busy: false, agentBusy: false, seat: "sample_seat", _seatAsked: "", _queue: [], _qid: 0,
  _confirmId: null, _confirmSeat: "", _confirms: new Map(), posture: "chat",
});
for (const k of ["_paintQueue", "_paintBusy", "_hbTick"]) bar[k] = () => {};
const fail = (n, why) => { console.log(why); process.exit(n); };
bar.showConfirm({ id: "s1", prompt: "allow curl?", seat: "sarah" });
if (bar._confirmId !== "s1" || bar.els.confirmPrompt.textContent !== "sarah · allow curl?") fail(2, "first");
bar.showConfirm({ id: "b1", prompt: "allow rm?", seat: "sample_seat" });
if (bar._confirmId !== "b1") fail(3, "the on-screen seat's gate shows first");
if (bar.els.confirmPrompt.textContent !== "allow rm?  (+1 more)") fail(4, bar.els.confirmPrompt.textContent);
bar.showConfirm({ id: "s1", prompt: "allow curl?", seat: "sarah" });   // asked again: same id
if (bar._confirms.size !== 2) fail(5, "duplicated");
bar._answerConfirm(true);                                           // sample_seat's answered
if (sent.length !== 1 || sent[0].id !== "b1" || bar._confirmId !== "s1") fail(6, JSON.stringify(sent));
bar.closeConfirm("b1");                                              // the server's close of an answered one
bar.closeConfirm("nope");                                            // a stale id is a no-op
if (bar._confirmId !== "s1" || bar.els.confirmbar.hidden) fail(7, "stale close wedged the bar");
bar.closeConfirm("s1");                                              // sarah's timed out server-side
if (bar._confirmId !== null || !bar.els.confirmbar.hidden || bar._confirms.size) fail(8, "not cleared");
bar._answerConfirm(true);                                            // nothing open: nothing sent
if (sent.length !== 1) fail(9, "answered an empty bar");
bar.showConfirm({ id: "s2", prompt: "allow curl?", seat: "sarah" });
bar.showConfirm({ id: "x1", prompt: "allow ls?", seat: "" });       // unowned: on screen
if (bar._confirmId !== "x1") fail(10, "unowned first");
bar.setSeat("sarah");                                                // sarah on screen: hers, oldest, unlabelled
if (bar._confirmId !== "s2" || bar.els.confirmPrompt.textContent !== "allow curl?  (+1 more)") fail(11, bar.els.confirmPrompt.textContent);
bar.closeConfirm("s2");
if (bar._confirmId !== "x1") fail(12, "the next one shows");
console.log("ok");
""",
        encoding="utf-8",
    )
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout


def test_lab_commands_that_would_disturb_a_seat_turn_wait(face):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    Beside a running seat turn the lab is free, except what moves its desk,
    rewrites the config it reads its brain from, or wipes the tape it writes
    to: those wait, naming the seat."""
    srv, sent, seats = face.server, face.sent, face.seats
    face.run("/chat sarah")
    face.run("hello sarah")
    assert seats.wait_started("sarah")
    srv.posture = "code"
    for line in ("/project switch other", "/model grok-4", "/model --profile fast", "/reset", "/forget"):
        n = len(sent)
        assert srv._run_code_input(line) is True
        assert sent[n:] == [{"type": "meta_message", "level": "warn",
                             "text": f"sarah working — {line.split()[0]} waits for that turn"}], line
    for line in ("/model", "/model --list", "/jobs"):
        assert srv._seat_turn_refusal(line) == "", line
    srv.posture = "chat"
    assert srv._seat_turn_refusal("/reset") == ""        # talk: it acts on the seat on screen
    assert srv._seat_turn_refusal("/project list") != ""
    face.wait_landed("sarah")
    assert srv._seat_turn_refusal("/project switch other") == ""
