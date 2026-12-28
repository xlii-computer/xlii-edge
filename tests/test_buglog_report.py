"""The buglog B1 — the quiet report (proposals/buglog.md decisions 3 and 4).

A dim `#report` mark at the end of the face's footer, a sheet with this
click's switches, and one owner draft per send: the always layer (the look as
text, the hands with their `no effect` marks, the line, the last receipt), and
the window, box and keys layers only when their switch is on. Nothing leaves
the machine; no squad runs.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state
from xlii import buglog as B
from xlii import buglog_report as R

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    # no X11 probe on the test box unless a test arms one
    monkeypatch.setattr("xlii.window_shot.pick_face_window", lambda deadline=None: (None, "not on this face yet"))
    return tmp_path


def _server(tmp_path, cfg=None):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.sent = []
    server.send = server.sent.append
    server.state.cfg = cfg
    server.state.agent.history = [{"role": "user", "content": "open the radar"},
                                  {"role": "assistant", "content": "The radar is open."}]
    return server


_RING = [
    {"ago_ms": 9000, "kind": "command", "label": "/panel radar", "effect": "reply"},
    {"ago_ms": 4000, "kind": "control", "label": "Pin", "effect": "no effect"},
]


def _click(server, **switches):
    return server.handle_report({"type": "report", "line": "the pin button did nothing",
                                 "switches": switches, "actions": _RING,
                                 "client": {"open": ["approval: run rm -rf build?"]},
                                 "keys": [{"ago_ms": 2000, "data": "pin it"},
                                          {"ago_ms": 90_000, "data": "too old"}]})


def test_a_click_with_the_defaults_files_the_always_layer_only(env):
    """source: spec proposals/buglog.md B1"""
    server = _server(env)
    row = _click(server)                               # the defaults: every switch off
    assert row["kind"] == "bug" and row["filer"] == "owner" and row["status"] == "draft"
    assert row["text"] == "the pin button did nothing" and row["layers"] == ["always"]
    atts = row["attachments"]
    assert set(atts) == {"look", "hands"}              # no picture, no box sample, no keys
    look = atts["look"]
    assert look["version"] and look["posture"] == "chat" and look["project"] == "proj"
    assert look["tape"][-2:] == ["user: open the radar", "assistant: The radar is open."]
    assert look["open"] == ["approval: run rm -rf build?"] and look["jobs_running"] == []
    assert look["seats_off_screen"] == [] and look["seat_turn_on_screen"] is None
    assert atts["hands"][1] == {"ago_s": 4.0, "kind": "control", "label": "Pin", "effect": "no effect"}
    assert not B.shot_path(row["id"]).exists()
    note = server.sent[-1]
    assert note["type"] == "meta_message" and note["text"] == f"report filed · {row['id']} · draft · always"


def test_a_switch_on_attaches_its_layer_and_the_row_says_so(env, monkeypatch):
    """source: spec proposals/buglog.md B1"""
    monkeypatch.setattr("xlii.window_shot.pick_face_window", lambda deadline=None: ("0x2a00007", ""))

    def grab(dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(PNG)
        return True, ""

    monkeypatch.setattr("xlii.window_shot.grab_face_window_only", grab)
    monkeypatch.setattr(R, "box_sample", lambda argv=False: {"mem_available_mb": 900, "argv_on": argv})
    server = _server(env, cfg=SimpleNamespace(buglog={"keys": True}))
    row = _click(server, window=True, box=True, keys=True)
    assert row["layers"] == ["always", "box", "keys", "window"]
    assert B.shot_path(row["id"]).stat().st_mode & 0o777 == 0o600
    atts = row["attachments"]
    assert atts["box"] == {"mem_available_mb": 900, "argv_on": False}      # box_argv defaults off
    assert atts["keys"] == {"seconds": 30, "typed": "pin it"}              # cut to keys_seconds here
    assert atts["window"] == str(B.shot_path(row["id"])) and B.shot_path(row["id"]).read_bytes() == PNG
    assert "+always,box,keys,window" in B.row_line(B.get(row["id"]))
    assert "layers: always, box, keys, window" in B.render_row(B.get(row["id"]))


def test_turning_a_switch_off_leaves_its_layer_absent(env, monkeypatch):
    """source: spec proposals/buglog.md B1"""
    taken: list[str] = []
    monkeypatch.setattr(R, "box_sample", lambda argv=False: taken.append("box") or {})
    server = _server(env)
    row = _click(server, window=False, box=False, keys=False)
    assert taken == [] and set(row["attachments"]) == {"look", "hands"} and "refused" not in row
    row = _click(server, keys=True)                    # Config keeps no typed seconds: nothing to attach
    assert taken == [] and set(row["attachments"]) == {"look", "hands"}
    server.state.cfg = SimpleNamespace(buglog={"keys": True})
    row = _click(server, keys=True)
    assert taken == [] and set(row["attachments"]) == {"look", "hands", "keys"}


def test_the_window_layer_off_the_desktop_face_is_named_not_faked(env):
    """source: spec proposals/buglog.md decision 4"""
    server = _server(env)
    server.send_report_sheet()
    sheet = server.sent[-1]
    assert sheet["type"] == "report_sheet" and sheet["window"] == {"ok": False, "reason": "not on this face yet"}
    assert sheet["switches"] == {"window": False, "box": False, "keys": False} and sheet["keys_seconds"] == 30
    row = _click(server, window=True)
    assert "window" not in row["attachments"] and row["refused"] == {"window": "not on this face yet"}
    assert server.sent[-1]["text"].endswith("· window: not on this face yet")
    server.send_report_sheet(glass=True)
    assert server.sent[-1]["window"]["ok"] is False


def test_nothing_leaves_the_machine_and_no_squad_runs(env, monkeypatch):
    """source: spec proposals/buglog.md B1"""
    import socket

    from xlii.jobs import JobRegistry

    calls: list[str] = []

    def refuse(name):
        def f(*a, **k):
            calls.append(name)
            raise AssertionError(f"{name} called during a report")
        return f

    monkeypatch.setattr(socket.socket, "connect", refuse("socket.connect"))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    monkeypatch.setattr("xlii.inbox.enqueue_inbox", refuse("enqueue_inbox"))
    monkeypatch.setattr("xlii.inbox.enqueue_inbox_atomic", refuse("enqueue_inbox_atomic"))
    monkeypatch.setattr("xlii.seat_run.post_house_seat", refuse("post_house_seat"))
    monkeypatch.setattr(JobRegistry, "dispatch", refuse("JobRegistry.dispatch"))
    monkeypatch.setattr(R, "box_sample", lambda argv=False: {"mem_available_mb": 1})
    server = _server(env)
    row = _click(server, window=True, box=True, keys=True)
    assert calls == [] and row["status"] == "draft"


def test_the_report_off_in_config_files_nothing(env):
    """source: spec proposals/buglog.md decision 4"""
    server = _server(env, cfg=SimpleNamespace(buglog={"report": False}))
    assert _click(server) is None and B.list_rows() == []
    assert "buglog.report" in server.sent[-1]["text"]
    server.send_report_sheet()
    assert server.sent[-1]["enabled"] is False


def test_the_wire_routes_both_frames(env):
    """source: shape"""
    server = _server(env)
    server._dispatch_client_message("report_sheet", {"type": "report_sheet"}, conn_glass=False, mode="full")
    server._report_thread.join(5)
    assert server.sent[-1]["type"] == "report_sheet"
    server._dispatch_client_message("report", {"type": "report", "line": "x"}, conn_glass=False, mode="full")
    server._report_thread.join(5)
    assert B.list_rows()[0]["text"] == "x"


def test_chrome_carries_the_report_mark(env):
    """source: shape"""
    server = _server(env, cfg=SimpleNamespace(buglog={"report": False}))
    assert server.chrome_state()["report_mark"] is False
    server.state.cfg = SimpleNamespace()
    assert server.chrome_state()["report_mark"] is True


# ------------------------------------------------------------------ the kernel half

def test_settings_default_shape():
    """source: spec proposals/buglog.md decision 4"""
    assert R.settings(None) == {"report": True, "screenshot": False, "box": False, "box_argv": False,
                                "keys": False, "keys_seconds": 30}
    cfg = SimpleNamespace(buglog={"box": True, "keys": "yes", "keys_seconds": 9999})
    got = R.settings(cfg)
    assert got["box"] is True and got["keys"] is False and got["keys_seconds"] == R.KEYS_SECONDS_MAX
    assert R.set_setting(cfg, "keys_seconds", "60") and cfg.buglog["keys_seconds"] == 60
    assert not R.set_setting(cfg, "panic", True) and not R.set_setting(cfg, "box", "on")


def test_the_server_holds_the_ring_and_the_keys_to_their_shape():
    """source: invariant the server keeps at most ten actions and only the typed seconds the switch allows"""
    ring = [{"ago_ms": i * 100, "kind": "control", "label": f"b{i}", "effect": "reply"} for i in range(15)]
    ring += [{"kind": "keystroke", "effect": "reply"}, "junk"]
    got = R.clean_actions(ring)
    assert len(got) <= R.RING_MAX and all(a["kind"] in R.ACTION_KINDS for a in got)
    assert R.clean_actions("junk") == []
    keys = [{"ago_ms": 31_000, "data": "old"}, {"ago_ms": 500, "data": "new"}, {"data": None}]
    assert R.clean_keys(keys, 30) == "new" and R.clean_keys(None, 30) == ""


def test_box_sample_is_one_shot_from_proc(tmp_path):
    """source: spec proposals/buglog.md decision 4"""
    proc = tmp_path / "proc"
    (proc).mkdir()
    (proc / "meminfo").write_text("MemTotal: 16000000 kB\nMemAvailable: 4096000 kB\n"
                                  "SwapTotal: 2048000 kB\nSwapFree: 1024000 kB\n")
    for pid, name, rss in ((10, "xlii", 900_000), (20, "chromium", 2_048_000), (30, "bash", 4_000)):
        d = proc / str(pid)
        d.mkdir()
        (d / "status").write_text(f"Name:\t{name}\nVmRSS:\t{rss} kB\n")
        (d / "cmdline").write_bytes(f"{name}\0--flag\0".encode())
    got = R.box_sample(proc=proc, self_pid=10)
    assert got == {"mem_available_mb": 4000, "mem_total_mb": 15625, "swap": "1000 MB of 2000 MB in use",
                   "hungriest": {"name": "chromium", "rss_mb": 2000, "pid": 20}}
    assert R.box_sample(proc=proc, self_pid=20, argv=True)["hungriest"] == {
        "name": "xlii", "rss_mb": 878, "pid": 10, "argv": ["xlii", "--flag"]}
    assert R.box_sample(proc=tmp_path / "none") == {"error": "no /proc on this box"}


def test_the_config_pane_shows_and_sets_the_report_switches(env):
    """source: spec proposals/buglog.md decision 4"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    saved: list[int] = []
    cfg = SimpleNamespace(buglog={}, save=lambda: saved.append(1))
    state = _fake_state(env)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r.text for r in pane.render().rows}
        assert rows["report_report"] == "report mark · on" and rows["report_box"] == "report: box sample · off"
        assert rows["report_keys_seconds"] == "report: seconds kept · 30s"
        pane.apply_value("faceconfig://report_box", "on")
        pane.apply_value("faceconfig://report_keys_seconds", "60")
        assert cfg.buglog == {"box": True, "keys_seconds": 60} and saved
    finally:
        active_session.set_active_session(prev)


def test_the_export_names_a_picture_and_never_embeds_it(env):
    """source: spec proposals/buglog.md decision 4"""
    def grab(dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(PNG)
        return True, ""

    row = R.file_report("dead pin", look={"tape": ["user: key xai-" + "Zz9" * 12]}, actions=[],
                        switches={"window": True}, window=grab)
    body = B.export_issue(row["id"])
    assert "a picture of the xlii window was kept on the box; not attached" in body
    assert "Zz9Zz9" not in body and "PNG" not in body


# ------------------------------------------------------------------ the page

def test_the_mark_sits_last_in_the_footer_and_is_never_a_modal():
    """source: spec proposals/buglog.md decision 3"""
    html = (ASSETS / "index.html").read_text()
    bar = html.split('<div id="statusbar">', 1)[1].split("</div>", 1)[0]
    assert bar.index('id="conn"') < bar.index('id="report"') and bar.rstrip().endswith("</button>")
    sheet = html.split('<div id="report-sheet"', 1)[1].split("\n    </div>\n", 1)[0]
    assert sheet.lstrip().startswith("hidden") and "aria-modal" not in sheet
    css = (ASSETS / "css/face.css").read_text()
    assert "opacity: 0.55" in css.split("#report {", 1)[1].split("}", 1)[0]
    app = (ASSETS / "js/app.js").read_text()
    assert "report = installReport({ wire });" in app and "if (report) report.onFrame(ev);" in app
    assert "report.setMark(!!ev.report_mark)" in app


def test_its_name_is_report_never_panic():
    """source: spec proposals/buglog.md decision 3"""
    js = (ASSETS / "js/report.js").read_text()
    html = (ASSETS / "index.html").read_text()
    sheet = html.split('<div id="report-sheet"', 1)[1].split("\n    </div>\n", 1)[0]
    mixin = (ASSETS.parent / "serve_face" / "report_mixin.py").read_text()
    kernel = (ASSETS.parent / "buglog_report.py").read_text()
    for text in (js, sheet, mixin, kernel):
        assert not re.search(r"panic", text, re.IGNORECASE)


def _node_run(tmp_path, body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "ring.mjs"
    script.write_text("import * as R from " + json.dumps(str((ASSETS / "js/report.js").resolve())) + ";\n"
                      + body, encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def test_the_ring_marks_a_control_with_no_reply(tmp_path):
    """source: spec proposals/buglog.md decision 3"""
    out = _node_run(tmp_path, """
let t = 0;
const ring = new R.ActionRing({ now: () => t });
ring.record("command", "/panel radar");
t = 300; ring.noteEffect();                 // a frame inside two seconds: a reply
t = 1000; ring.record("control", "Pin");    // nothing follows
t = 3500; ring.record("pane", "open buglog");
t = 4000;
console.log(JSON.stringify(ring.entries()));
for (let i = 0; i < 12; i++) ring.record("control", "b" + i);
console.log(ring.entries().length);
""")
    first, size = out.strip().splitlines()
    entries = json.loads(first)
    assert [e["effect"] for e in entries] == ["reply", "no effect", "waiting"]
    assert entries[1] == {"ago_ms": 3000, "kind": "control", "label": "Pin", "effect": "no effect"}
    assert int(size) == 10


def test_the_page_records_actions_not_keystrokes_and_skips_secrets(tmp_path):
    """source: spec proposals/buglog.md B1"""
    out = _node_run(tmp_path, """
const out = {};
out.cmd = R.actionOfSend({ type: "input", text: "/buglog" });
out.secret = R.actionOfSend({ type: "input", text: "/admin unlock hunter2" });
out.pane = R.actionOfSend({ type: "open_pane", pane: "radar" });
out.ping = R.actionOfSend({ type: "ping" });
out.quiet = [R.countsAsEffect({ type: "pong" }), R.countsAsEffect({ type: "report_sheet" }),
             R.countsAsEffect({ type: "slot_state" })];
out.secretLines = ["/admin 123456", "/admin set-key k", "/admin status"].map(R.isSecretLine);
let t = 0;
const keys = new R.KeyTail({ now: () => t });
keys.record("hi"); keys.record("⏎");
t = 1000; keys.record("/admin unlock "); keys.record("hunter2"); keys.dropLine();
t = 40000; keys.record("ok");
out.keys = keys.entries(30);
out.data = [R.keyData({ inputType: "insertText", data: "a" }), R.keyData({ inputType: "deleteContentBackward" }),
            R.keyData({ inputType: "insertLineBreak" }), R.keyData({ inputType: "formatBold" })];
console.log(JSON.stringify(out));
""")
    got = json.loads(out)
    assert got["cmd"] == {"kind": "command", "label": "/buglog"}
    assert got["secret"] == {"kind": "command", "label": "(a secret line)"}
    assert got["pane"] == {"kind": "pane", "label": "open radar"} and got["ping"] is None
    assert got["quiet"] == [False, False, True] and got["secretLines"] == [True, True, False]
    assert got["keys"] == [{"ago_ms": 0, "data": "ok"}]          # older than 30 s, and the secret line, gone
    assert got["data"] == ["a", "⌫", "⏎", ""]


def test_the_page_never_keeps_an_admin_code(tmp_path):
    """source: owner 2026-10-28 "no. you can remove xsu and replace it." """
    out = _node_run(tmp_path, """
const lines = ["/admin 123456", "/admin 1", " /ADMIN 287 082", "/admin unlock", "/admin unlock s3",
               "/admin", "/admin ", "/admin s", "/admin status", "/admin lock", "/administer 1"];
console.log(JSON.stringify(lines.map(R.isSecretLine)));
console.log(JSON.stringify(R.actionOfSend({ type: "input", text: "/admin 123456" })));
""")
    secret, act = out.strip().splitlines()
    assert json.loads(secret) == [True, True, True, True, True,
                                  False, False, False, False, False, False]
    assert json.loads(act) == {"kind": "command", "label": "(a secret line)"}


def test_the_receipt_rides_only_when_the_answer_was_wrong(env):
    """source: spec proposals/buglog.md decision 4"""
    from xlii.turn_receipt import TurnReceipt

    server = _server(env)
    server.state.agent.session = SimpleNamespace(last_turn_receipt=TurnReceipt(tools=2, gate="unsubstantiated"))
    row = _click(server)
    assert "receipt" not in row["attachments"]           # the answer was not called wrong
    row = server.handle_report({"type": "report", "line": "that answer was wrong", "wrong": True})
    assert row["attachments"]["receipt"]["gate"] == "unsubstantiated" and row["layers"] == ["always"]
    assert row["wrong_answer"] is True


def _seat_world(server):
    """Two seat turns: Biff's off screen holding an approval, and one for the
    seat on screen; the face is agent-busy, as while seats work."""
    import threading

    from xlii.serve_face.seat_turns import SeatTurn

    here = server._screen_seat()
    biff = SeatTurn("biff", "pull the last three NVDA filings and tell me what changed in risk factors " * 3)
    mine = SeatTurn(here, "summarise the tape")
    server._seat_turns.update({"biff": biff, here: mine})
    server._agent_running.set()
    server.confirm._pending["c1"] = (threading.Event(), [False], biff,
                                     {"type": "confirm_request", "id": "c1", "prompt": "run curl?", "seat": "biff"})
    return here, biff, mine


def test_a_report_filed_while_another_seats_turn_runs_off_screen(env):
    """source: owner 2026-10-10 "both"
    The look names every seat whose talk turn runs off screen — its ask, how
    long, and whether it holds an approval — beside the seat on screen."""
    server = _server(env)
    here, biff, _mine = _seat_world(server)
    row = _click(server)
    look = row["attachments"]["look"]
    (off,) = look["seats_off_screen"]
    assert off["seat"] == "biff" and off["approval_pending"] is True and off["running_s"] >= 0
    assert off["ask"].startswith("pull the last three NVDA filings") and len(off["ask"]) <= 160
    assert look["seat_turn_on_screen"]["seat"] == here and look["seat_turn_on_screen"]["approval_pending"] is False
    assert "approval pending · biff" in look["open"] and look["turn_running"] is True


def test_a_report_files_while_a_seat_turn_runs_and_touches_no_turn(env):
    """source: spec proposals/buglog.md decision 3"""
    server = _server(env)
    _here, biff, mine = _seat_world(server)
    assert server._agent_busy_here()                    # the seat on screen is working
    server._dispatch_client_message("report_sheet", {"type": "report_sheet"}, conn_glass=False, mode="full")
    server._report_thread.join(5)
    assert server.sent[-1]["type"] == "report_sheet"
    server._dispatch_client_message("report", {"type": "report", "line": "biff went quiet"},
                                    conn_glass=False, mode="full")
    server._report_thread.join(5)
    assert B.list_rows()[0]["text"] == "biff went quiet"
    for turn in (biff, mine):
        assert not turn.cancelled.is_set() and not turn.owner_moved
    assert set(server._seat_turns) == {"biff", mine.seat} and server._agent_running.is_set()
    assert "c1" in server.confirm._pending and not server._busy.is_set()
    # the typed door passes the same gate on both sides
    assert server._allowed_while_agent("/buglog biff went quiet")
    js = (ASSETS / "js/input.js").read_text()
    allowed = js.split("_allowedWhileAgent(text) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'token === "buglog"' in allowed
    report_js = (ASSETS / "js/report.js").read_text()
    assert "const send = wire.send.bind(wire);" in report_js and "submit(" not in report_js


# ------------------------------------------------------------------ review 2026-10-10

def test_the_window_is_picked_by_its_pid_or_refused(monkeypatch):
    """source: invariant a report never pictures a window it cannot tell is xlii's own"""
    import os

    from xlii import window_shot as W

    monkeypatch.setattr(W, "_class_ids", lambda deadline: ["0x1"])
    assert W.pick_face_window() == ("0x1", "")
    pids = {"0x1": 4242, "0x2": os.getppid(), "0x3": 777}
    monkeypatch.setattr(W, "_window_pid", lambda wid, deadline: pids.get(wid, 0))
    monkeypatch.setattr(W, "_class_ids", lambda deadline: ["0x1", "0x2", "0x3"])
    assert W.pick_face_window() == ("0x2", "")                        # the Tauri parent's window
    monkeypatch.setattr(W, "_class_ids", lambda deadline: ["0x1", "0x3"])
    assert W.pick_face_window() == (None, W.WINDOW_AMBIGUOUS)
    monkeypatch.setattr(W, "_class_ids", lambda deadline: [])
    assert W.pick_face_window() == (None, W.WINDOW_NOT_HERE)


def test_the_whole_window_capture_is_held_to_its_budget(tmp_path, monkeypatch):
    """source: invariant the window capture stops at about eight seconds in all, not one timeout per step"""
    from xlii import window_shot as W

    clock = [1000.0]
    timeouts: list[float] = []

    def hang(cmd, timeout=6):
        timeouts.append(timeout)
        clock[0] += timeout                 # every tool hangs until it is cut off
        raise W.subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    monkeypatch.setattr(W, "_run", hang)
    monkeypatch.setattr(W.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(W, "pick_face_window", lambda deadline=None: ("0x2a", ""))
    ok, why = W.grab_face_window_only(tmp_path / "shot.png")
    assert not ok and "ran out of time" in why
    assert sum(timeouts) <= W.GRAB_BUDGET_S + 0.01


def test_a_report_never_holds_the_reader(env, monkeypatch):
    """source: invariant a report never holds the ws reader while seats work"""
    import threading

    server = _server(env)
    gate = threading.Event()
    seen: list[str] = []

    def slow(msg, glass=False):
        gate.wait(5)                         # a window grab taking its time
        seen.append(msg["line"])

    monkeypatch.setattr(server, "handle_report", slow)
    server._dispatch_client_message("report", {"type": "report", "line": "slow"}, conn_glass=False, mode="full")
    server._dispatch_client_message("ping", {"type": "ping"}, conn_glass=False, mode="full")
    assert server.sent[-1] == {"type": "pong"} and seen == []           # the reader answered at once
    gate.set()
    server._report_thread.join(5)
    assert seen == ["slow"]


def test_the_sheet_says_whether_config_keeps_typed_seconds(env):
    """source: spec proposals/buglog.md decision 4"""
    server = _server(env)
    server.send_report_sheet()
    assert server.sent[-1]["keys_on"] is False
    server.state.cfg = SimpleNamespace(buglog={"keys": True})
    server.send_report_sheet()
    assert server.sent[-1]["keys_on"] is True
    assert server.chrome_state()["report_keys"] is True


def test_the_page_keeps_no_keys_while_config_is_off_and_sees_a_secret_line(tmp_path):
    """source: spec proposals/buglog.md B1"""
    out = _node_run(tmp_path, """
function el(id, extra = {}) {
  return Object.assign({ id, hidden: true, value: "", type: "text", dataset: {}, listeners: [],
    addEventListener(type, fn, capture) { this.listeners.push({ type, fn, capture: !!capture }); },
    focus() {}, closest() { return null; } }, extra);
}
const els = {};
for (const id of ["report", "report-sheet", "report-line", "report-window", "report-box", "report-keys",
                  "report-window-why", "report-keys-seconds", "report-keys-why", "report-wrong", "input",
                  "report-close", "report-send"]) els[id] = el(id);
const doc = { getElementById: (id) => els[id] || null, addEventListener() {} };
const sent = [];
const wire = { send(obj) { sent.push(obj); return true; } };
let t = 0;
const r = R.installReport({ wire, doc, now: () => t });
const input = els.input;
const fire = (type, ev) => input.listeners.filter((l) => l.type === type).forEach((l) => l.fn(ev));
input.value = "hello"; fire("input", { inputType: "insertText", data: "hello" });
const offKept = r.keys.entries(300).length;
r.setKeysOn(true);
input.value = "hi"; fire("input", { inputType: "insertText", data: "hi" });
fire("keydown", { key: "Enter" });
input.value = "/admin unlo"; fire("input", { inputType: "insertText", data: "/admin unlo" });
input.value = "/admin unlock hunter2"; fire("input", { inputType: "insertText", data: "ck hunter2" });
fire("keydown", { key: "Enter" });
const capture = input.listeners.filter((l) => l.type === "keydown").every((l) => l.capture);
console.log(JSON.stringify({ offKept, kept: r.keys.entries(300).map((k) => k.data), capture }));
""")
    got = json.loads(out)
    assert got["offKept"] == 0
    assert got["kept"] == ["hi", "⏎"] and got["capture"] is True


def test_one_report_sheet_build_at_a_time(env, monkeypatch):
    """source: invariant at most one report sheet (its window probe) is built at a time per face"""
    import threading

    server = _server(env)
    gate = threading.Event()
    built: list[int] = []

    def slow_sheet(glass=False):
        built.append(1)
        gate.wait(5)

    monkeypatch.setattr(server, "send_report_sheet", slow_sheet)
    first = server.report_off_reader("report_sheet", {})
    assert first is not None
    assert server.report_off_reader("report_sheet", {}) is None          # dropped while one is in flight
    gate.set()
    first.join(5)
    again = server.report_off_reader("report_sheet", {})
    assert again is not None
    again.join(5)
    assert built == [1, 1]
