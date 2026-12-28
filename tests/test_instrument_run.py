"""Instruments P1 (proposals/instruments.md): playing a card's transport.

argv runs a list (a value fills one element, never a shell); ipc-socket keeps
one child per instrument per sitting and speaks JSON lines; tcp speaks lines;
the framed protocols are refused by name until P2; capture-class actions need
an always-confirm card; a launched player outlives the sitting (2026-10-10):
close() stops it, close_all() closes only one that never started playing."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import textwrap
import threading
import time
from types import SimpleNamespace

import pytest

from xlii import instrument_run as ir
from xlii import plugin as plugin_mod
from xlii.plugin_manifest import parse_manifest

IPC_SERVER = textwrap.dedent('''
    import json, os, socket, sys
    path = sys.argv[1]
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path); srv.listen(4)
    loaded = False                                                    # mpv's idle-active: nothing loaded yet
    paused = False
    while True:
        conn, _ = srv.accept()
        try:                                   # a door probe connects and closes at once
            with conn:
                conn.sendall(b'{"event": "file-loaded"}\\n')          # an event first — must be skipped
                buf = b""
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\\n" in buf:
                        line, buf = buf.split(b"\\n", 1)
                        req = json.loads(line)
                        cmd = req.get("command") or []
                        if cmd[:1] in (["loadfile"], ["loadlist"]):
                            loaded = True
                        elif cmd[:1] == ["stop"]:
                            loaded = paused = False                   # mpv's stop clears the playlist: idle
                        elif cmd[:2] == ["set_property", "pause"]:
                            paused = bool(cmd[2])
                        if cmd[:2] == ["get_property", "idle-active"]:
                            reply = {"error": "success", "data": not loaded, "request_id": req.get("request_id")}
                        elif cmd[:2] == ["get_property", "pause"]:
                            reply = {"error": "success", "data": paused, "request_id": req.get("request_id")}
                        elif cmd[:2] == ["get_property", "playlist"]:
                            reply = {"error": "success", "request_id": req.get("request_id"), "data": [
                                {"filename": "/mnt/sample_share/Audio/Grateful Dead/Dick's Picks Vol. 8/01 Intro.flac", "current": True, "playing": True, "title": "Intro"},
                                {"filename": "/mnt/sample_share/Audio/Grateful Dead/Dick's Picks Vol. 8/02 Jam.flac"}]}
                        elif cmd[:1] == ["get_property"]:
                            reply = {"error": "success", "data": "Blue in Green", "request_id": req.get("request_id")}
                        elif cmd[:1] == ["boom"]:
                            reply = {"error": "property not found", "request_id": req.get("request_id")}
                        else:
                            reply = {"error": "success", "data": cmd, "request_id": req.get("request_id")}
                        conn.sendall((json.dumps(reply) + "\\n").encode())
        except OSError:
            pass
''')

TCP_SERVER = textwrap.dedent('''
    import socket, sys
    port = int(sys.argv[1])
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port)); srv.listen(4)
    while True:
        conn, _ = srv.accept()
        try:                                   # a readiness probe connects and closes at once
            with conn:
                conn.sendall(b"VLC media player\\n> ")
                data = conn.recv(65536)
                if data:
                    conn.sendall(b"ok: " + data.strip().upper() + b"\\n")
        except OSError:
            pass
''')


def _card(kind: str, launch: list[str], *, protocol: str = "", risk: str = "act", trust: str = "subscription", extra_actions: str = ""):
    proto = f"  protocol: {protocol}\n" if protocol else ""
    launch_yaml = json.dumps(launch)
    return f"""---
id: fake-{kind}
name: Fake {kind}
style: instrument
description: a test instrument
categories: [test]
effect: local-system
trust: {trust}
risk: {risk}
probe:
  binary: python3
transport:
  kind: {kind}
{proto}  launch: {launch_yaml}
actions:
  - id: play
    description: play a path
    risk: act
    send: {{command: ["loadfile", "${{path}}"]}}
    params:
      path: {{required: true}}
  - id: volume
    description: set volume
    risk: act
    send: {{command: ["set_property", "volume", "${{level}}"]}}
    params:
      level: {{required: true}}
  - id: now
    description: what plays
    risk: observe
    send: {{command: ["get_property", "media-title"]}}
    output: raw
  - id: boom
    description: a failing property
    send: {{command: ["boom"]}}
  - id: line
    description: a text line
    send: "add ${{path}}"
    params:
      path: {{required: true}}
  - id: record
    description: a capture-class action
    risk: capture
    send: {{command: ["record"]}}
{extra_actions}---
"""


def _ledger(instrument: str) -> dict:
    with open(ir._ledger_path(instrument), encoding="utf-8") as fh:
        return json.load(fh)


def _stop_everything() -> None:
    for name in list(ir.sessions):
        ir.close(name)


@pytest.fixture(autouse=True)
def _clean_sessions(monkeypatch):
    # a short private dir for the ledger and the socket (pytest's tmp_path can
    # pass the AF_UNIX length limit); every player is stopped explicitly, since
    # close_all() leaves a playing one running by design
    state = tempfile.mkdtemp(prefix="xlii-ins-")
    monkeypatch.setattr("xlii.project_paths.instrument_state_root", lambda: __import__("pathlib").Path(state))
    _stop_everything()
    yield
    _stop_everything()
    for f in os.listdir(state):
        if f.endswith(".json"):
            ir.close(f[:-5])                       # a player only the ledger still knows
    shutil.rmtree(state, ignore_errors=True)


# --- substitution: values, never shell -----------------------------------------------


def test_substitute_fills_values_and_keeps_types():
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    assert ir.substitute("${path}", {"path": "a b; rm -rf /"}) == "a b; rm -rf /"
    assert ir.substitute("${level}", {"level": 80}) == 80                 # a whole placeholder keeps the type
    assert ir.substitute("vol ${level}", {"level": 80}) == "vol 80"
    assert ir.substitute(["x", "${p}", {"k": "${p}"}], {"p": "v"}) == ["x", "v", {"k": "v"}]
    assert ir.substitute("${missing}", {}) == "${missing}"                  # visible, not blank
    assert ir._unfilled(["a", "${b}", {"c": "${d}"}], {}) == ["b", "d"]
    assert ir._unfilled(["${b}"], {"b": "${evil}"}) == []      # a value is never read as a placeholder


# --- argv --------------------------------------------------------------------------------


def test_argv_transport_runs_a_list_and_a_value_is_one_element(tmp_path, monkeypatch):
    """source: shape"""
    card = f"""---
id: fake-argv
name: Fake argv
style: instrument
description: t
effect: local-system
trust: subscription
risk: act
probe: {{binary: python3}}
transport: {{kind: argv}}
actions:
  - id: echo
    description: echo args
    risk: observe
    argv: ["{sys.executable}", "-c", "import sys, json; print(json.dumps(sys.argv[1:]))", "${{one}}", "${{two}}"]
    params:
      one: {{required: true}}
      two: {{required: true}}
    output: raw
  - id: fail
    description: exits 3
    argv: ["{sys.executable}", "-c", "import sys; sys.stderr.write('nope'); sys.exit(3)"]
  - id: gone
    description: missing program
    argv: ["no-such-program-xyz", "${{one}}"]
    params:
      one: {{required: true}}
---
"""
    m = parse_manifest(card)
    code, body, err = ir.run_instrument_action(m, m.get_action("echo"), {"one": "a b", "two": "c; $(id) | cat"})
    assert code == 0 and err == "" and json.loads(body) == ["a b", "c; $(id) | cat"]
    code, body, err = ir.run_instrument_action(m, m.get_action("fail"), {})
    assert code == 3 and err.startswith("exit 3") and "nope" in err
    code, body, err = ir.run_instrument_action(m, m.get_action("gone"), {"one": "x"})
    assert code == 1 and "not on PATH" in err
    code, body, err = ir.run_instrument_action(m, m.get_action("echo"), {"one": "only"})
    assert code == 1 and "two" in err                                        # required param missing


# --- ipc-socket ----------------------------------------------------------------------------


def test_ipc_socket_transport_launches_once_speaks_json_lines_and_skips_events(tmp_path):
    """source: invariant ipc socket transport launches once speaks json lines and skips events"""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    code, body, err = ir.run_instrument_action(m, m.get_action("play"), {"path": "/music/a b.flac"})
    assert (code, err) == (0, "") and json.loads(body) == ["loadfile", "/music/a b.flac"]
    sess = ir.sessions["fake-ipc-socket"]
    pid = sess.proc.pid
    assert sess.alive() and sess.sock_path.endswith("fake-ipc-socket.sock")
    code, body, err = ir.run_instrument_action(m, m.get_action("volume"), {"level": 80})
    assert json.loads(body) == ["set_property", "volume", 80]               # number stayed a number
    code, body, err = ir.run_instrument_action(m, m.get_action("now"), {})
    assert json.loads(body) == "Blue in Green"
    code, body, err = ir.run_instrument_action(m, m.get_action("boom"), {})
    assert code == 1 and err == "property not found"
    assert ir.sessions["fake-ipc-socket"].proc.pid == pid                    # one child, reused
    closed = ir.close("fake-ipc-socket")
    assert closed is True
    assert "fake-ipc-socket" not in ir.sessions and not os.path.exists(sess.sock_path)


def test_ipc_socket_launch_that_dies_or_never_opens_is_reported(tmp_path, monkeypatch):
    """source: invariant ipc socket launch that dies or never opens is reported"""
    m = parse_manifest(_card("ipc-socket", [sys.executable, "-c", "import sys; sys.exit(7)"]))
    code, body, err = ir.run_instrument_action(m, m.get_action("play"), {"path": "x"})
    assert code == 1 and "exited during launch (code 7)" in err
    monkeypatch.setattr(ir, "_LAUNCH_WAIT_S", 0.3)
    m2 = parse_manifest(_card("ipc-socket", [sys.executable, "-c", "import time; time.sleep(30)"]))
    code, body, err = ir.run_instrument_action(m2, m2.get_action("play"), {"path": "x"})
    assert code == 1 and "no ipc-socket door" in err
    assert not any(s.alive() for s in ir.sessions.values())                 # the sleeper was terminated


# --- tcp lines ---------------------------------------------------------------------------


def test_tcp_line_transport_sends_a_line_and_reads_the_answer(tmp_path):
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    script = tmp_path / "tcp.py"
    script.write_text(TCP_SERVER)
    m = parse_manifest(_card("tcp", [sys.executable, str(script), "${XLII_INSTRUMENT_PORT}"], protocol="line"))
    code, body, err = ir.run_instrument_action(m, m.get_action("line"), {"path": "/music/x.mp3"})
    assert (code, err) == (0, "") and "ok: ADD /MUSIC/X.MP3" in body
    assert ir.sessions["fake-tcp"].port > 0


# --- refusals ----------------------------------------------------------------------------


def test_websocket_is_still_refused_by_name(tmp_path):
    # Script-Fu is played since P2 (tests/test_instruments_p2.py); OBS's
    # websocket is the framed protocol still refused by name.
    """source: invariant websocket is still refused by name"""
    m = parse_manifest(_card("tcp", [sys.executable, "-c", "pass"], protocol="websocket"))
    code, body, err = ir.run_instrument_action(m, m.get_action("play"), {"path": "x"})
    assert code == 1 and "websocket" in err
    assert not ir.sessions                                                    # nothing was launched


def test_capture_needs_an_always_confirm_card_at_the_door_and_in_the_lint(tmp_path):
    """source: shape"""
    m = parse_manifest(_card("ipc-socket", [sys.executable, "-c", "pass"]))
    code, body, err = ir.run_instrument_action(m, m.get_action("record"), {})
    assert code == 1 and "capture-class" in err and "always-confirm" in err

    raw = _card("ipc-socket", [sys.executable, "-c", "pass"])
    orig = (plugin_mod.list_stock_plugins, plugin_mod.list_plugins)
    plugin_mod.list_stock_plugins, plugin_mod.list_plugins = (lambda: [("fake-ipc-socket", raw)]), (lambda: [])
    try:
        problems = plugin_mod.lint_plugins()[0].problems
    finally:
        plugin_mod.list_stock_plugins, plugin_mod.list_plugins = orig
    assert any("capture-class instrument" in p and "always-confirm" in p for p in problems)


def test_close_all_closes_an_idle_player_and_leaves_a_playing_one(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    The clean exit (face teardown, atexit) keeps the 2026-09-27 rule for a
    player that never started playing — mpv says idle-active — and leaves one
    that is playing, ledger and all, for the next sitting."""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    raw = _card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"])
    playing = parse_manifest(raw)
    idle = parse_manifest(raw.replace("id: fake-ipc-socket", "id: fake-idle", 1))
    assert ir.run_instrument_action(playing, playing.get_action("play"), {"path": "/music/a.flac"})[0] == 0
    assert ir.run_instrument_action(idle, idle.get_action("now"), {})[0] == 0      # a look, never a play
    p_play, p_idle = ir.sessions["fake-ipc-socket"].proc, ir.sessions["fake-idle"].proc
    assert ir.close_all() == 1
    assert p_idle.wait(timeout=3) is not None and not os.path.exists(ir._ledger_path("fake-idle"))
    assert p_play.poll() is None and os.path.exists(ir._ledger_path("fake-ipc-socket"))
    assert ir.sessions == {}
    assert ir.close_all() == 0                                                # idempotent
    assert ir.close("fake-ipc-socket") is True                                # the explicit stop still stops it
    assert p_play.wait(timeout=3) is not None


def test_close_all_closes_a_paused_player_and_leaves_a_playing_one(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    A paused mpv is loaded but silent — idle-active false, pause true — and
    nothing could stop it after the desk closed; "playing" is loaded and not
    paused, and only that is left running."""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    raw = _card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"], extra_actions=MPV_PAUSE)
    playing = parse_manifest(raw)
    paused = parse_manifest(raw.replace("id: fake-ipc-socket", "id: fake-paused", 1))
    for m in (playing, paused):
        assert ir.run_instrument_action(m, m.get_action("play"), {"path": "/music/a.flac"})[0] == 0
    assert ir.run_instrument_action(paused, paused.get_action("pause"), {})[0] == 0
    p_play, p_paused = ir.sessions["fake-ipc-socket"].proc, ir.sessions["fake-paused"].proc
    assert ir.close_all() == 1
    assert p_paused.wait(timeout=3) is not None and not os.path.exists(ir._ledger_path("fake-paused"))
    assert p_play.poll() is None and os.path.exists(ir._ledger_path("fake-ipc-socket"))


MPV_PAUSE = """
  - id: pause
    description: pause
    risk: act
    send: {command: ["set_property", "pause", true]}
"""


def test_the_stock_players_carry_a_stop_that_ends_the_set(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    Music stops when the owner or the DJ says stop: mpv's stop sends
    ["stop"] (playback ends, the playlist clears, the player goes idle and
    the clean exit closes it); VLC's rc takes the line "stop"; both cards
    pass the lint, and the DJ's role names the verb."""
    from xlii.instruments import _frontmatter
    from xlii.plugin import Plugin, _lint_style
    from xlii.stock_seats import STOCK_SEATS

    for card, send in (("mpv", {"command": ["stop"]}), ("vlc", "stop")):
        man = parse_manifest(Plugin(id=card).read_raw())
        assert man.get_action("stop").send == send and man.get_action("stop").risk == "act"
        assert _lint_style(_frontmatter(Plugin(id=card).read_raw()), man) == []
    assert "resume, stop, volume" in STOCK_SEATS["dj"].role
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    raw = Plugin(id="mpv").read_raw()
    launch = '["mpv", "--idle=yes", "--force-window=no", "--audio-display=no", "--input-ipc-server=${XLII_INSTRUMENT_SOCK}"]'
    assert launch in raw
    mpv = parse_manifest(raw.replace(launch, json.dumps([sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]), 1))
    assert ir.run_instrument_action(mpv, mpv.get_action("play"), {"path": "https://radio.example/stream"})[0] == 0
    code, body, err = ir.run_instrument_action(mpv, mpv.get_action("stop"), {})
    assert (code, err) == (0, "") and json.loads(body) == ["stop"]
    proc = ir.sessions["mpv"].proc
    assert ir.close_all() == 1 and proc.wait(timeout=3) is not None


def test_close_all_falls_back_to_whether_a_play_verb_was_sent(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    A door that cannot say it is idle (VLC's rc line) is judged by whether a
    non-observe action went down it this sitting."""
    script = tmp_path / "tcp.py"
    script.write_text(TCP_SERVER)
    m = parse_manifest(_card("tcp", [sys.executable, str(script), "${XLII_INSTRUMENT_PORT}"], protocol="line"))
    assert ir.run_instrument_action(m, m.get_action("now"), {})[0] == 0         # observe: not a play
    proc = ir.sessions["fake-tcp"].proc
    assert ir.close_all() == 1 and proc.wait(timeout=3) is not None
    assert ir.run_instrument_action(m, m.get_action("line"), {"path": "/music/x.mp3"})[0] == 0
    proc = ir.sessions["fake-tcp"].proc
    assert ir.close_all() == 0 and proc.poll() is None


def test_the_rc_fallback_reads_stop_and_a_pause_toggle(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    VLC's rc cannot say whether it plays. The last verb ``stop``, or an odd
    run of ``pause`` (a toggle), reads as not playing and is closed on a clean
    exit; an even run of pauses reads as playing again and is left."""
    script = tmp_path / "tcp.py"
    script.write_text(TCP_SERVER)
    m = parse_manifest(_card("tcp", [sys.executable, str(script), "${XLII_INSTRUMENT_PORT}"], protocol="line",
                             extra_actions=RC_ACTIONS))
    for verbs, closed in ((["pause"], 1), (["pause", "pause"], 0), (["pause", "stop"], 1), (["stop", "line"], 0)):
        for verb in ["line", *verbs]:                     # a set is started, then the verbs
            params = {"path": "/music/x.mp3"} if verb == "line" else {}
            assert ir.run_instrument_action(m, m.get_action(verb), params)[0] == 0
        proc = ir.sessions["fake-tcp"].proc
        assert ir.close_all() == closed, verbs
        if closed:
            assert proc.wait(timeout=3) is not None
        else:
            assert proc.poll() is None
            assert ir.close("fake-tcp") is True


RC_ACTIONS = """
  - id: pause
    description: toggle pause
    risk: act
    send: "pause"
  - id: stop
    description: stop the stream
    risk: act
    send: "stop"
"""


# --- through the plugin door ----------------------------------------------------------------


def test_invoke_action_plays_an_instrument_with_its_output_mode(tmp_path):
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    from xlii.plugin_call import invoke_action

    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    raw = _card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"])
    res = invoke_action("fake-ipc-socket", raw, "now", {})
    assert res.mode == "raw" and res.body == json.dumps("Blue in Green") and not res.error
    res = invoke_action("fake-ipc-socket", raw, "boom", {})
    assert res.error == "property not found"


def test_plugin_call_tool_plays_a_subscribed_instrument(tmp_path, monkeypatch):
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    from xlii.tool_handlers.plugins import t_plugin_call

    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "fake-ipc-socket.md").write_text(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", plugins_dir)
    ctx = SimpleNamespace(subscribed_plugins=["fake-ipc-socket"], plan_mode=False, open_plugin_form=None,
                          project=SimpleNamespace(project_root=str(tmp_path), xli_dir=str(tmp_path / ".xlii")),
                          cfg=SimpleNamespace(), sitting=None)
    res = t_plugin_call(ctx, {"plugin": "fake-ipc-socket", "action": "now", "params": {}})
    assert not res.is_error
    res = t_plugin_call(ctx, {"plugin": "fake-ipc-socket", "action": "play", "params": {"path": "/music/set"}})
    assert not res.is_error and ir.sessions["fake-ipc-socket"].alive()
    res = t_plugin_call(ctx, {"plugin": "nope", "action": "now", "params": {}})
    assert res.is_error


# --- the DJ ---------------------------------------------------------------------------------


def test_the_dj_is_a_stock_seat_with_the_mpv_card_in_its_loadout():
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    from xlii.seat_room import parse_loadout_plugins
    from xlii.stock_seats import STOCK_SEATS
    from xlii.plugin import Plugin

    dj = STOCK_SEATS["dj"]
    assert dj.plugins is True and dj.hire == "read" and dj.brain == "pool"
    assert "play-folder" in dj.role and "never move, delete or overwrite a file" in dj.role and "not under a listed share" in dj.role
    assert "A share root is not a folder" in dj.role and "one now-playing check at most" in dj.role
    assert "save-list name=<name>" in dj.role and ".xlii/agents/dj/setlist/" in dj.role
    from xlii.plugin import parse_frontmatter  # noqa: F401 — the persona md carries the loadout

    meta, _body = __import__("xlii.plugin", fromlist=["parse_frontmatter"]).parse_frontmatter(dj.persona_md)
    assert parse_loadout_plugins(meta)[:2] == ["mpv", "ffmpeg"]      # 2026-10-11: the cutter beside the player
    mpv = parse_manifest(Plugin(id="mpv").read_raw())
    assert mpv.is_instrument and mpv.get_action("play-folder") is not None and mpv.get_action("shuffle") is not None


def test_the_morning_set_is_a_stock_task_with_one_slash_step():
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    from xlii import tasks as T
    from xlii.tasks.model import KIND_SLASH

    text = (__import__("pathlib").Path(T.__file__).resolve().parents[1] / "stock_tasks" / "dj-morning.toml").read_text()
    pipeline = T.parse_toml(text) if hasattr(T, "parse_toml") else None
    if pipeline is None:
        import tomllib

        data = tomllib.loads(text)
        assert data["name"] == "dj-morning" and data["step"][0]["run"].startswith("/seat run dj ")
        assert "{{folder}}" in data["step"][0]["run"] and data["params"]["folder"]["default"] == "~/Music"
    else:
        assert pipeline.name == "dj-morning"
        assert [s.kind for s in pipeline.steps] == [KIND_SLASH]


def test_launch_starts_the_player_in_its_own_session(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    A launched player is detached: its own session, no parent-death signal
    (preexec) — a crashed or closed xlii does not take the music with it."""
    seen: dict = {}
    real_popen = ir.subprocess.Popen

    def spy(argv, **kw):
        seen["preexec_fn"] = kw.get("preexec_fn")
        seen["start_new_session"] = kw.get("start_new_session")
        seen["cwd"] = kw.get("cwd")
        return real_popen(argv, **kw)

    monkeypatch.setattr(ir.subprocess, "Popen", spy)
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    ir.run_instrument_action(m, m.get_action("now"), {})
    assert seen["start_new_session"] is True and seen["preexec_fn"] is None
    assert seen["cwd"] == ir._state_dir()
    assert not hasattr(ir, "_die_with_parent")


def test_a_player_launched_from_a_turn_thread_outlives_the_thread(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    /chat dj: each turn runs on a fresh thread, and Linux's parent-death
    signal follows the THREAD that called Popen — the music stopped when the
    turn ended and the next turn launched an empty mpv. The player stays, and
    the next turn reuses it."""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    out: dict = {}
    turn = threading.Thread(target=lambda: out.update(r=ir.run_instrument_action(m, m.get_action("play"), {"path": "/m/a.flac"})))
    turn.start()
    turn.join()
    assert out["r"][0] == 0
    proc = ir.sessions["fake-ipc-socket"].proc
    time.sleep(0.3)                                       # a parent-death SIGTERM would have landed by now
    assert proc.poll() is None
    code, body, _e = ir.run_instrument_action(m, m.get_action("now"), {})    # the next turn
    assert code == 0 and ir.sessions["fake-ipc-socket"].proc.pid == proc.pid


def test_the_next_sitting_attaches_to_the_ledgered_player_instead_of_a_second(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    The ledger (~/.xlii/instruments/<id>.json) names pid, program, door and
    start; a new sitting with a live, matching, answering player attaches."""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    assert ir.run_instrument_action(m, m.get_action("play"), {"path": "/m/a.flac"})[0] == 0
    first = ir.sessions["fake-ipc-socket"]
    entry = _ledger("fake-ipc-socket")
    assert entry["pid"] == first.proc.pid and entry["socket"] == first.sock_path
    assert entry["program"] == sys.executable and entry["plugin"] == "fake-ipc-socket" and entry["started_at"]
    assert os.path.dirname(first.sock_path) == ir._state_dir()
    ir.sessions.clear()                                   # xlii went away; the player did not
    launches: list = []
    monkeypatch.setattr(ir.subprocess, "Popen", lambda *a, **k: launches.append(a) or (_ for _ in ()).throw(AssertionError("second launch")))
    code, body, _e = ir.run_instrument_action(m, m.get_action("now"), {})
    assert code == 0 and json.loads(body) == "Blue in Green" and launches == [], (_e, launches)
    again = ir.sessions["fake-ipc-socket"]
    assert again.proc is None and again.pid == first.proc.pid and again.alive()
    assert ir.close("fake-ipc-socket") is True          # the stop reaches a player this sitting did not start
    assert first.proc.wait(timeout=3) is not None
    assert not os.path.exists(ir._ledger_path("fake-ipc-socket")) and not os.path.exists(first.sock_path)
    assert ir.close("fake-ipc-socket") is False


def test_a_dead_or_mismatched_ledger_entry_is_cleared_and_a_fresh_player_launched(tmp_path):
    """source: owner 2026-10-10 "if xlii crashes. why should any program it opened crash with it?"
    A ledger pid that is gone, or alive but some other program, is never
    attached to and never signalled: the entry is cleared and a new player starts."""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    os.makedirs(ir._state_dir(), exist_ok=True)
    gone = ir.subprocess.Popen(["true"])
    gone.wait()
    sock = os.path.join(ir._state_dir(), "fake-ipc-socket.sock")
    for pid, program in ((gone.pid, sys.executable), (os.getpid(), "mpv")):    # dead · alive but not the player
        with open(ir._ledger_path("fake-ipc-socket"), "w") as fh:
            json.dump({"plugin": "fake-ipc-socket", "pid": pid, "program": program, "kind": "ipc-socket",
                       "socket": sock, "host": "127.0.0.1", "port": 0, "started_at": "2026-10-09T00:00:00Z"}, fh)
        code, _b, err = ir.run_instrument_action(m, m.get_action("now"), {})
        assert (code, err) == (0, "")
        sess = ir.sessions["fake-ipc-socket"]
        assert sess.proc is not None and sess.proc.pid != pid                  # a fresh launch
        assert _ledger("fake-ipc-socket")["pid"] == sess.proc.pid
        _stop_everything()


def test_a_socket_path_past_the_unix_limit_falls_back_to_a_short_private_dir(monkeypatch):
    """source: invariant an AF_UNIX path is at most 107 bytes, so a long home puts the socket in a short private dir"""
    monkeypatch.setattr("xlii.project_paths.instrument_state_root", lambda: __import__("pathlib").Path("/x" * 60))
    path, workdir = ir._socket_path("mpv")
    try:
        assert workdir and path == os.path.join(workdir, "mpv.sock") and len(path.encode()) <= 107
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# --- P1.2: the door checks the ground before the player is asked -----------------------


def test_a_missing_local_folder_is_refused_before_launch_with_the_nearest_name(tmp_path):
    # 2026-09-28: the DJ played "Muzic -- A-Z/…" (the share has "Music -- A-Z");
    # mpv answered loadfile with success, the turn showed ✓, and the owner heard
    # silence. A kind: folder param that is not there now fails at the door —
    # before the session is even launched — and names the closest real folder.
    """source: invariant a missing local folder is refused before launch with the nearest name"""
    (tmp_path / "Music -- A-Z" / "O" / "Osbourne, Ozzy").mkdir(parents=True)
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"], extra_actions="""
  - id: play-folder
    description: play a folder
    risk: act
    send: {command: ["loadfile", "${path}", "replace"]}
    params:
      path: {required: true, kind: folder}
"""))
    a = m.get_action("play-folder")
    typo = str(tmp_path / "Muzic -- A-Z" / "O" / "Osbourne, Ozzy")
    code, body, err = ir.run_instrument_action(m, a, {"path": typo})
    assert code == 1 and body == ""
    assert err.startswith(f"{m.plugin_id}.play-folder: no such folder: {typo}")
    assert f"under {tmp_path} there is no 'Muzic -- A-Z'; closest: 'Music -- A-Z'" in err
    assert ir.sessions == {}                       # nothing was launched for a bad path
    # a file where a folder was asked for
    (tmp_path / "song.mp3").write_bytes(b"")
    code, _b, err = ir.run_instrument_action(m, a, {"path": str(tmp_path / "song.mp3")})
    assert code == 1 and "not a folder" in err and ir.sessions == {}
    # the real folder passes the check and is sent
    real = str(tmp_path / "Music -- A-Z" / "O" / "Osbourne, Ozzy")
    code, body, err = ir.run_instrument_action(m, a, {"path": real})
    assert code == 0 and err == "" and json.loads(body) == ["loadfile", real, "replace"]


def test_kind_path_lets_urls_through_and_kind_file_guards_argv(tmp_path):
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"], extra_actions="""
  - id: open
    description: open a path or url (the helper card's own play has no kind)
    risk: act
    send: {command: ["loadfile", "${path}"]}
    params:
      path: {required: true, kind: path}
"""))
    a = m.get_action("open")
    code, body, _e = ir.run_instrument_action(m, a, {"path": "sftp://nas/music/x.mp3"})
    assert code == 0 and json.loads(body) == ["loadfile", "sftp://nas/music/x.mp3"]
    code, _b, err = ir.run_instrument_action(m, a, {"path": str(tmp_path / "gone.mp3")})
    assert code == 1 and "no such path" in err
    # argv transport, kind: file — ffmpeg's input
    argv_card = parse_manifest(_card("argv", [], extra_actions="""
  - id: probe
    description: probe a file
    risk: observe
    argv: ["echo", "${input}"]
    params:
      input: {required: true, kind: file}
"""))
    p = argv_card.get_action("probe")
    code, _b, err = ir.run_instrument_action(argv_card, p, {"input": str(tmp_path / "clip.mkv")})
    assert code == 1 and "no such file" in err
    (tmp_path / "clip.mkv").write_bytes(b"")
    code, body, _e = ir.run_instrument_action(argv_card, p, {"input": str(tmp_path / "clip.mkv")})
    assert code == 0 and body.strip() == str(tmp_path / "clip.mkv")


def test_the_stock_cards_declare_their_kinds_and_the_lint_holds_the_vocabulary():
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    from xlii.instruments import _frontmatter
    from xlii.plugin import Plugin, _lint_style

    mpv = parse_manifest(Plugin(id="mpv").read_raw())
    assert mpv.get_action("play-folder").params["path"].kind == "folder"
    assert mpv.get_action("play").params["path"].kind == "path"
    ff = parse_manifest(Plugin(id="ffmpeg").read_raw())
    assert all(a.params["input"].kind == "file" for a in ff.actions if "input" in a.params)
    meta = _frontmatter(Plugin(id="mpv").read_raw())
    assert _lint_style(meta, mpv) == []
    bad = json.loads(json.dumps(meta))
    bad["actions"][0]["params"]["path"]["kind"] = "directory"
    assert any("invalid kind 'directory'" in f for f in _lint_style(bad, mpv))
    api = {"style": "api", "actions": [{"id": "x", "params": {"q": {"kind": "file"}}}]}
    assert any("kind is an instrument field" in f for f in _lint_style(api, None))


# --- setlists: save: reads a property off the socket and xlii writes the file ----------


SETLIST_ACTIONS = """
  - id: playlist
    description: what is queued
    risk: observe
    send: {command: ["get_property", "playlist"]}
  - id: load-list
    description: play a playlist file
    risk: act
    send: {command: ["loadlist", "${path}", "${mode}"]}
    params:
      path: {required: true, kind: file}
      mode: {default: replace, enum: [replace, append, append-play]}
  - id: save-list
    description: keep the queue
    risk: act
    save: {property: playlist, to: "${XLII_DESK}/.xlii/agents/${XLII_SEAT}/setlist/${name}.m3u", format: m3u}
    params:
      name: {required: true}
"""


def test_save_list_writes_the_live_queue_as_an_m3u_under_the_desk(tmp_path):
    """source: shape"""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    desk = tmp_path / "desk"
    desk.mkdir()
    m = parse_manifest(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"], extra_actions=SETLIST_ACTIONS))
    code, body, err = ir.run_instrument_action(m, m.get_action("save-list"), {"name": "friday night"}, desk=str(desk), seat="dj")
    out = desk / ".xlii" / "agents" / "dj" / "setlist" / "friday night.m3u"
    assert (code, err) == (0, "") and body == f"saved 2 entries → {out}"
    assert out.read_text().splitlines() == [
        "#EXTM3U",
        "#EXTINF:-1,Intro",
        "/mnt/sample_share/Audio/Grateful Dead/Dick's Picks Vol. 8/01 Intro.flac",
        "/mnt/sample_share/Audio/Grateful Dead/Dick's Picks Vol. 8/02 Jam.flac",
    ]
    # the command line (/play) saves as "owner"; a call that names no seat is never the owner
    code, body, _e = ir.run_instrument_action(m, m.get_action("save-list"), {"name": "late"}, desk=str(desk),
                                              seat="owner")
    assert code == 0 and (desk / ".xlii" / "agents" / "owner" / "setlist" / "late.m3u").exists()
    code, body, _e = ir.run_instrument_action(m, m.get_action("save-list"), {"name": "nobody"}, desk=str(desk))
    assert code == 0 and (desk / ".xlii" / "agents" / ir.NO_SEAT / "setlist" / "nobody.m3u").exists()
    assert not (desk / ".xlii" / "agents" / "owner" / "setlist" / "nobody.m3u").exists()
    # the seat names a FILE, never a path: slashes and dots-up are refused before anything is read
    for bad in ("../escape", "a/b", ".hidden", "", "x" * 70):
        code, _b, err = ir.run_instrument_action(m, m.get_action("save-list"), {"name": bad}, desk=str(desk), seat="dj")
        assert code == 1 and ("is not a file name" in err or "missing required" in err), bad
    assert not list((desk / ".xlii").rglob("escape*"))
    # the queue itself, and a desk-relative playlist path resolved against the desk for the player
    code, body, _e = ir.run_instrument_action(m, m.get_action("playlist"), {}, desk=str(desk), seat="dj")
    assert code == 0 and json.loads(body)[0]["filename"].endswith("01 Intro.flac")
    code, body, err = ir.run_instrument_action(m, m.get_action("load-list"), {"path": ".xlii/agents/dj/setlist/friday night.m3u", "mode": "append"}, desk=str(desk), seat="dj")
    assert (code, err) == (0, "") and json.loads(body) == ["loadlist", str(out), "append"]
    code, _b, err = ir.run_instrument_action(m, m.get_action("load-list"), {"path": ".xlii/agents/dj/setlist/friday nigth.m3u"}, desk=str(desk), seat="dj")
    assert code == 1 and "no such file" in err and "closest: 'friday night.m3u'" in err


def test_the_lint_holds_a_save_to_the_desk_and_the_mpv_card_ships_the_setlist_actions():
    """source: spec proposals/instruments.md P1 (playing a card's transport)"""
    from xlii.instruments import _frontmatter
    from xlii.plugin import Plugin, _lint_style

    mpv = parse_manifest(Plugin(id="mpv").read_raw())
    assert {"playlist", "load-list", "save-list"} <= set(mpv.action_ids)
    save = mpv.get_action("save-list")
    assert save.save["property"] == "playlist" and save.save["to"].startswith("${XLII_DESK}/.xlii/agents/${XLII_SEAT}/setlist/")
    assert mpv.get_action("load-list").params["path"].kind == "file"
    meta = _frontmatter(Plugin(id="mpv").read_raw())
    assert _lint_style(meta, mpv) == []
    base = json.loads(json.dumps(meta))
    bad = json.loads(json.dumps(base)); bad["actions"][-1]["save"]["to"] = "/tmp/${name}.m3u"
    assert any("must start with ${XLII_DESK}/" in f for f in _lint_style(bad, mpv))
    bad = json.loads(json.dumps(base)); bad["actions"][-1]["save"].pop("property")
    assert any("save needs property" in f for f in _lint_style(bad, mpv))
    bad = json.loads(json.dumps(base)); bad["actions"][-1]["save"]["format"] = "csv"
    assert any("save.format is m3u | json | text" in f for f in _lint_style(bad, mpv))
    bad = json.loads(json.dumps(base)); bad["transport"]["kind"] = "tcp"
    assert any("save reads a property off an ipc-socket transport" in f for f in _lint_style(bad, mpv))
    api = {"style": "api", "actions": [{"id": "x", "save": {"property": "p", "to": "${XLII_DESK}/x"}}]}
    assert any("argv/send/save are instrument fields" in f for f in _lint_style(api, None))


# --- Mojo's road: a house seat's desk + a door refusal the seat can read ---------------


def test_a_failed_interpret_call_carries_the_door_refusal_to_the_model(tmp_path):
    """source: shape
    An instrument door refusal (no such folder) has an empty body and its
    reason on err. The model-facing text folded in only the body, so the DJ saw
    a blank and retried the same bad path (2026-09-28); now it reads the reason."""
    from xlii.plugin_call import invoke_action
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    m = _card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"], extra_actions="""
  - id: play-folder
    description: play a folder
    risk: act
    send: {command: ["loadfile", "${path}", "replace"]}
    params:
      path: {required: true, kind: folder}
""")
    r = invoke_action("fake-ipc-socket", m, "play-folder", {"path": str(tmp_path / "gone")}, seat="dj")
    assert not r.ok and r.error and not r.body
    assert "no such folder" in r.model_text and r.model_text.strip() != "[fake-ipc-socket.play-folder failed]"
    assert "[fake-ipc-socket.play-folder failed]" in r.model_text
    # a good call carries its body and reads as played — an instrument is not
    # an HTTP call (2026-10-02: a success used to read "no HTTP response")
    (tmp_path / "album").mkdir()
    r = invoke_action("fake-ipc-socket", m, "play-folder", {"path": str(tmp_path / "album")}, seat="dj")
    assert r.ok and not r.error and "loadfile" in r.model_text and "played" in r.model_text


def test_house_brief_desk_routes_setlists_to_the_durable_home_desk(tmp_path, monkeypatch):
    """source: shape
    A house seat on the Home desk runs in a throwaway brief workplace
    (xlii-job-brief-*, deleted after the job). instrument_desk_root maps it to
    ~/.xlii/scratch/home so a setlist saved by Mojo's dispatch lands where the
    slash command's does — not in a temp dir that vanishes."""
    from types import SimpleNamespace
    from xlii.instruments import instrument_desk_root
    home = tmp_path / ".xlii" / "scratch" / "home"
    home.mkdir(parents=True)
    monkeypatch.setattr("xlii.project_paths.scratch_store_root", lambda: tmp_path / ".xlii" / "scratch")
    brief = SimpleNamespace(project_root=tmp_path / "xlii-job-brief-xyz", name="job-brief")
    assert instrument_desk_root(brief) == str(home.resolve())
    assert instrument_desk_root(None) == str(home.resolve())
    assert instrument_desk_root(SimpleNamespace(project_root=home, name="scratch/home")) == str(home.resolve())
    real = SimpleNamespace(project_root=tmp_path / "proj", name="proj")
    assert instrument_desk_root(real) == str(tmp_path / "proj")


# --- an instrument has no face form: a missing param is a plain error, not a secret redirect


def test_an_instrument_missing_param_is_a_plain_error_never_the_face_form(tmp_path):
    """source: invariant an instrument missing param is a plain error never the face form
    mpv's path is required, so it defaults to form=True — the secret-collection
    flag. The DJ, still resolving a folder, called play-folder with no path and
    was told "the face has to open the mpv door" (2026-09-28). An instrument has
    no secrets and no form: a missing value is an error the agent can act on.

    mpv is a stock card (read from the package), so no on-disk install needed."""
    from types import SimpleNamespace
    from xlii.tool_handlers.plugins import t_plugin_call

    ctx = SimpleNamespace(
        subscribed_plugins=["mpv"], open_plugin_form=None,
        project=SimpleNamespace(project_root=tmp_path, root=tmp_path),
        seat_name="dj", auto_approve=frozenset(), dirty_paths=set(), spill_seq=0,
    )
    r = t_plugin_call(ctx, {"plugin": "mpv", "action": "play-folder", "params": {}})
    assert r.is_error
    assert "missing: path" in r.content
    assert "no form" in r.content                        # names the truth
    assert "the face has to open" not in r.content       # never the old redirect
    assert "needs the face form" not in r.content


def test_the_player_opens_no_window_for_a_tracks_cover_art():
    """source: owner 2026-11-02 "when the song switches to the next song. it changes the focus from the input window even if you are mid-typing, and it goes to the mvp player"
    mpv shows embedded cover art as video, so --force-window=no alone still
    opened (and focused) a window on every track; --audio-display=no keeps
    music windowless. A video still gets its window."""
    from xlii.plugin import Plugin

    launch = (parse_manifest(Plugin(id="mpv").read_raw()).transport or {}).get("launch") or []
    assert "--audio-display=no" in launch and "--force-window=no" in launch
    assert "--no-video" not in launch and not any(a.startswith("--focus-on") for a in launch)   # older mpv refuses unknown options


# --- one player per instrument across processes (fix pile #3, 2026-11-09) -----------

_RACER = textwrap.dedent('''
    import os, pathlib, sys, time
    import xlii.project_paths as pp
    pp.instrument_state_root = lambda: pathlib.Path(sys.argv[1])
    from xlii import instrument_run as ir
    from xlii.plugin_manifest import parse_manifest
    m = parse_manifest(pathlib.Path(sys.argv[2]).read_text())
    go = pathlib.Path(sys.argv[3])
    while not go.exists():                     # both racers leave the line together
        time.sleep(0.005)
    sess = ir.ensure_session(m, "ipc-socket")
    code, body, err = ir.run_instrument_action(m, m.get_action("now"), {})
    print(sess.pid or sess.proc.pid, code, body, flush=True)
    os._exit(0)                                # no atexit close: the player is the test's to stop
''')


def test_two_processes_starting_one_instrument_share_one_player(tmp_path):
    """source: live 2026-11-09 00:14:48 — two dj runs launched two mpv players in one second; the second took the socket and the first played on unreachable"""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    card = tmp_path / "card.md"
    card.write_text(_card("ipc-socket", [sys.executable, str(script), "${XLII_INSTRUMENT_SOCK}"]))
    racer = tmp_path / "racer.py"
    racer.write_text(_RACER)
    go = tmp_path / "go"
    here = os.path.dirname(os.path.dirname(os.path.abspath(ir.__file__)))   # the xlii under test
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (here, os.environ.get("PYTHONPATH"))))}
    procs = [ir.subprocess.Popen([sys.executable, str(racer), ir._state_dir(), str(card), str(go)],
                                 stdout=ir.subprocess.PIPE, text=True, env=env) for _ in range(3)]
    go.write_text("")
    lines = [p.communicate(timeout=30)[0].split(maxsplit=2) for p in procs]
    pids = {line[0] for line in lines}
    assert len(pids) == 1, lines                                   # one player, every racer on it
    assert all(line[1] == "0" and line[2].strip() == '"Blue in Green"' for line in lines), lines
    sock = os.path.join(ir._state_dir(), "fake-ipc-socket.sock")
    assert ir._door_holders(sock) == [int(pids.pop())]
    assert ir.close("fake-ipc-socket") is True and ir._door_holders(sock) == []


def test_close_stops_an_orphan_holding_the_socket_and_spares_a_line_that_only_names_it(tmp_path):
    """source: spec proposals/fix-pile-2026-11-09.md #3 — a leftover orphan is stopped by the next close"""
    script = tmp_path / "ipc.py"
    script.write_text(IPC_SERVER)
    os.makedirs(ir._state_dir(), exist_ok=True)
    sock = os.path.join(ir._state_dir(), "fake-ipc-socket.sock")
    orphan = ir.subprocess.Popen([sys.executable, str(script), sock])       # no ledger names it
    bystander = ir.subprocess.Popen([sys.executable, "-c", f"import time; time.sleep(30)  # {sock}"])
    try:
        deadline = time.monotonic() + 5
        while not os.path.exists(sock) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ir._door_holders(sock) == [orphan.pid]
        assert ir.close("fake-ipc-socket") is True
        assert orphan.wait(timeout=5) is not None
        assert bystander.poll() is None                                     # it only mentions the path
        assert ir.close("fake-ipc-socket") is False
    finally:
        for p in (orphan, bystander):
            if p.poll() is None:
                p.kill()
