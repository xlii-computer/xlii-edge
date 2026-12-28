"""Instruments P2 — play in front of you (proposals/instruments.md, 2026-10-02).

GIMP's Script-Fu server is a framed TCP protocol (verified against GIMP 3.0.4:
request ``G`` + u16 length + script; reply ``G`` + error flag + u16 length +
body). The owner's GIMP window is never owned by the sitting: xlii attaches to
a running server, opens GIMP when it is not running, and says where to switch
the server on when GIMP is open without it. Edits are proposed as one /play
line and the owner's approve runs them; values reach Scheme as escaped
strings or checked numbers, never as code."""

from __future__ import annotations

import socket
import threading
from types import SimpleNamespace

import pytest

from xlii import instrument_run as R
from xlii.plugin import Plugin
from xlii.plugin_manifest import parse_manifest


class FakeScriptFu:
    """A Script-Fu server double: records each script, answers from a table."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.scripts: list[str] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                head = conn.recv(3)
                if len(head) < 3:
                    continue      # a bare port probe
                n = int.from_bytes(head[1:3], "big")
                body = b""
                while len(body) < n:
                    body += conn.recv(n - len(body))
                script = body.decode()
                self.scripts.append(script)
                failed, reply = 0, '("ok")'
                for needle, (f, r) in self.answers.items():
                    if needle in script:
                        failed, reply = f, r
                data = reply.encode()
                conn.sendall(b"G" + bytes([failed]) + len(data).to_bytes(2, "big") + data)

    def close(self):
        self.sock.close()


def _gimp(port: int):
    raw = Plugin(id="gimp").read_raw().replace('port: "10008"', f'port: "{port}"', 1)
    return parse_manifest(raw)


@pytest.fixture(autouse=True)
def _no_sessions():
    R.sessions.clear()
    yield
    R.sessions.clear()


def test_attach_sends_the_framed_script_and_reads_the_reply(tmp_path):
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    srv = FakeScriptFu({"gimp-drawable-levels-stretch": (0, '"levels stretched"')})
    m = _gimp(srv.port)
    code, body, err = R.run_instrument_action(m, m.get_action("auto-levels"), {}, owner_approved=True)
    assert (code, err) == (0, "") and body == '"levels stretched"'
    assert "(gimp-drawable-levels-stretch d)" in srv.scripts[-1]
    assert R.sessions["gimp"].owned is False                    # the owner's window
    srv.close()


def test_a_script_error_comes_back_as_the_error(tmp_path):
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    srv = FakeScriptFu({"gimp-selection-bounds": (1, "Error: nothing is selected in GIMP — mark a region first")})
    m = _gimp(srv.port)
    code, _body, err = R.run_instrument_action(m, m.get_action("crop-selection"), {}, owner_approved=True)
    assert code == 1 and "nothing is selected in GIMP" in err
    srv.close()


def test_values_are_scheme_strings_never_code(tmp_path):
    """source: invariant values are scheme strings never code"""
    srv = FakeScriptFu()
    m = _gimp(srv.port)
    evil = tmp_path / 'x") (gimp-quit 0) ("'
    evil.mkdir()
    out = evil / "out.jpg"
    code, _b, err = R.run_instrument_action(m, m.get_action("export"), {"path": str(out)}, owner_approved=True)
    assert code == 0, err
    sent = srv.scripts[-1]
    assert '\\") (gimp-quit 0) (\\"' in sent                     # escaped inside the string literal
    assert '"' + str(out).replace('"', '\\"') + '"' in sent
    srv.close()


def test_numbers_are_checked_and_dest_needs_its_folder(tmp_path):
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    srv = FakeScriptFu()
    m = _gimp(srv.port)
    code, _b, err = R.run_instrument_action(m, m.get_action("crop"),
                                            {"x": "1) (gimp-quit 0", "y": 0, "width": 10, "height": 10}, owner_approved=True)
    assert code == 1 and "x must be a number" in err
    code, _b, err = R.run_instrument_action(m, m.get_action("export"), {"path": str(tmp_path / "nope" / "o.jpg")}, owner_approved=True)
    assert code == 1 and "no such folder to write into" in err
    assert srv.scripts == []                                    # nothing reached GIMP
    srv.close()


def test_gimp_open_without_its_server_says_where_to_switch_it_on(monkeypatch):
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    m = _gimp(1)                       # nothing listens on port 1
    monkeypatch.setattr(R, "_program_running", lambda names: True)
    code, _b, err = R.run_instrument_action(m, m.get_action("list-images"), {})
    assert code == 1 and "Filters ▸ Development ▸ Script-Fu ▸ Start Server" in err


def test_gimp_not_running_is_opened_with_the_server_on(monkeypatch):
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    m = _gimp(1)
    launched: list = []
    monkeypatch.setattr(R, "_program_running", lambda names: False)
    monkeypatch.setattr(R.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(R.subprocess, "Popen", lambda argv, **kw: launched.append((argv, kw)))
    opened = {"n": 0}

    def port_open(host, port, timeout=0.3):
        opened["n"] += 1
        return opened["n"] > 2          # the server comes up after a moment

    monkeypatch.setattr(R, "_port_open", port_open)
    sess = R._script_fu_session(m, None)
    argv, kw = launched[0]
    assert argv[:3] == ["gimp", "--batch-interpreter=plug-in-script-fu-eval", "-b"]
    assert "#:port 1 " in argv[3]
    assert kw.get("start_new_session") is True                 # not a child that dies with the sitting
    assert sess.owned is False


def test_the_sitting_never_kills_the_owners_gimp():
    """source: invariant the sitting never kills the owners gimp"""
    sess = R.Session(instrument="gimp", kind="tcp", port=1, owned=False,
                     proc=SimpleNamespace(poll=lambda: None,
                                          terminate=lambda: (_ for _ in ()).throw(AssertionError("killed"))))
    R.sessions["gimp"] = sess
    R.close_all()                                               # no AssertionError


def test_lint_requires_quoted_or_numeric_placeholders():
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    from xlii.plugin import _lint_style

    meta = {"style": "instrument", "probe": {"binary": "gimp"}, "risk": "act",
            "transport": {"kind": "tcp", "protocol": "script-fu"},
            "actions": [{"id": "bad", "send": "(gimp-image-scale img ${w} 10)",
                         "params": {"w": {"required": True}}},
                        {"id": "good", "send": '(foo "${p}" ${n})',
                         "params": {"p": {"required": True}, "n": {"required": True, "kind": "number"}}}]}
    out = _lint_style(meta, None)
    assert any("'bad'" in o and "${w} must be quoted" in o for o in out)
    assert not any("'good'" in o for o in out)


def test_play_line_round_trips_values_with_spaces_and_semicolons():
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    line = R.format_play_line("gimp", [("auto-levels", {}),
                                       ("export", {"path": "/home/me/My Pics/a;b.jpg"})])
    assert line.startswith("/play gimp auto-levels ; export path=")
    inst, steps = R.parse_play_line(line[len("/play "):])
    assert inst == "gimp"
    assert steps == [("auto-levels", {}), ("export", {"path": "/home/me/My Pics/a;b.jpg"})]
    with pytest.raises(ValueError):
        R.parse_play_line("gimp export nokeyvalue")


def test_the_play_command_runs_steps_in_order_and_stops_at_a_failure(monkeypatch, tmp_path):
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    from xlii.repl_cmds.play import _play_handler

    ran: list = []

    def fake_invoke(pid, raw, aid, params, **kw):
        ran.append((aid, params, kw.get("seat")))
        if aid == "crop-selection":
            return SimpleNamespace(body="", error="gimp: nothing is selected in GIMP")
        return SimpleNamespace(body="ok", error="")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", fake_invoke)
    printed: list[str] = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(" ".join(str(x) for x in a)))
    ctx = {"console": console, "project": None}
    _play_handler("/play gimp auto-levels ; crop-selection ; export path=/tmp/x.jpg", ctx)
    assert [r[0] for r in ran] == ["auto-levels", "crop-selection"]          # stopped
    assert all(r[2] == "owner" for r in ran)
    assert any("1 step(s) not run" in p for p in printed)
    printed.clear()
    _play_handler("/play gimp no-such-step", ctx)
    assert any("has no action" in p for p in printed)


def test_propose_play_validates_and_puts_one_line_on_the_tape():
    """source: shape"""
    from xlii.tool_handlers.instruments import t_propose_play

    doors: list[dict] = []
    ctx = SimpleNamespace(emit_door=doors.append, seat_name="iris")
    res = t_propose_play(ctx, {"instrument": "gimp", "why": "brighter, tighter",
                               "steps": [{"action": "auto-levels"}, {"action": "crop-selection"},
                                         {"action": "export", "params": {"path": "/home/me/out.jpg"}}]})
    assert not res.is_error
    assert doors[0]["action"] == "propose:/play gimp auto-levels ; crop-selection ; export path=/home/me/out.jpg"
    assert doors[0]["seat"] == "iris"
    bad = t_propose_play(ctx, {"instrument": "gimp", "steps": [{"action": "melt"}]})
    assert bad.is_error and "no action 'melt'" in bad.content
    missing = t_propose_play(ctx, {"instrument": "gimp", "steps": [{"action": "export"}]})
    assert missing.is_error


def test_plugin_call_refuses_plan_edits_but_lets_observe_through(monkeypatch):
    """source: invariant plugin call refuses plan edits but lets observe through"""
    from xlii.tool_handlers.plugins import t_plugin_call

    ctx = SimpleNamespace(subscribed_plugins=["gimp"], seat_name="iris", project=None)
    res = t_plugin_call(ctx, {"plugin": "gimp", "action": "auto-levels", "params": {}})
    assert res.is_error and "propose_play" in res.content and "/play gimp auto-levels" in res.content
    called: list = []
    def fake(*a, **k):
        called.append(a[2])
        return SimpleNamespace(body='((1 "a" 10 10))', error="", mode="raw", model_text='((1 "a" 10 10))',
                               user_text="", receipt="", plugin_id="gimp", action_id=a[2])

    monkeypatch.setattr("xlii.plugin_call.invoke_action", fake)
    t_plugin_call(ctx, {"plugin": "gimp", "action": "list-images", "params": {}})
    assert called == ["list-images"]


def test_iris_carries_gimp_and_the_plan_habit():
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    from xlii.stock_seats import STOCK_SEATS

    iris = STOCK_SEATS["iris"]
    assert iris.plugins is True and "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in iris.persona_md     # P4.3: her hands
    assert "propose_play" in iris.role and "list-images" in iris.role
    for phrase in ("list-layers", "add-layer", "save-xcf", "export-selection",
                   "edit_image", "flatten"):
        assert phrase in iris.role, phrase


def test_inkscape_plays_as_one_shot_command_lines():
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    m = parse_manifest(Plugin(id="inkscape").read_raw())
    assert m.transport["kind"] == "argv" and m.plan is True
    assert m.get_action("export").argv == ["inkscape", "${input}", "--export-filename=${output}"]
    assert m.needs_plan(m.get_action("export")) and not m.needs_plan(m.get_action("list-actions"))


def test_play_is_allowed_from_talk_where_proposals_are_approved():
    """source: spec proposals/instruments.md P2 (play in front of you)
    The owner approves Iris's /play line from the talk tape; talk's safe
    slash surface refused it ("not available in the chat REPL") — 2026-10-02."""
    from xlii.mode_contract import CHAT_SLASH_COMMANDS, get_mode

    assert "play" in CHAT_SLASH_COMMANDS
    assert get_mode("chat").capabilities.slash_commands.permits("play")


def test_flatten_puts_the_color_in_a_string_and_defaults_to_white():
    """source: shape"""
    srv = FakeScriptFu()
    m = _gimp(srv.port)
    code, _b, err = R.run_instrument_action(m, m.get_action("flatten"), {}, owner_approved=True)
    assert code == 0, err
    assert '(gimp-context-set-background "white")' in srv.scripts[-1]
    R.run_instrument_action(m, m.get_action("flatten"), {"color": '#20a0ff") (gimp-quit 0'}, owner_approved=True)
    assert '"#20a0ff\\") (gimp-quit 0"' in srv.scripts[-1]          # still one string
    srv.close()


def test_ctrl_m_is_one_flip_per_press():
    """source: shape
    Holding Ctrl+M a split second too long auto-repeated and bounced the
    face back to the wrong mode (owner, 2026-10-02)."""
    from tests.test_face_assets import ASSETS

    js = (ASSETS / "js/input.js").read_text()
    assert "if (e.repeat || !flipArmed || Date.now() - lastFlip < 400) return;" in js
    assert 'document.addEventListener("keyup"' in js and "flipArmed = true" in js


def test_a_successful_gimp_read_reaches_the_seat_as_played(monkeypatch):
    """source: spec proposals/instruments.md P2 (play in front of you)
    2026-10-02: Iris's list-images worked (the tape showed the list) but the
    model got "[gimp.list-images no HTTP response] — failed" — the runner's
    exit-code 0 read as a missing HTTP status, and output: raw kept the body
    out of her context. She then asked the owner to approve a read."""
    from xlii.plugin_call import invoke_action

    srv = FakeScriptFu({"gimp-get-images": (0, '((1 "[duality] (imported)" 789 784))')})
    raw = Plugin(id="gimp").read_raw().replace('port: "10008"', f'port: "{srv.port}"', 1)
    res = invoke_action("gimp", raw, "list-images", {})
    assert res.ok and res.status_word == "played"
    assert "no HTTP" not in res.model_text and "failed" not in res.model_text
    assert '(1 "[duality] (imported)" 789 784)' in res.model_text      # she can read the size
    srv.close()


def test_a_failed_play_says_failed_with_the_reason():
    """source: spec proposals/instruments.md P2 (play in front of you)"""
    from xlii.plugin_call import invoke_action

    srv = FakeScriptFu({"gimp-selection-bounds": (1, "Error: nothing is selected in GIMP — mark a region first")})
    raw = Plugin(id="gimp").read_raw().replace('port: "10008"', f'port: "{srv.port}"', 1)
    res = invoke_action("gimp", raw, "crop-selection", {}, owner_approved=True)
    assert not res.ok and res.status_word == "failed"
    assert "nothing is selected in GIMP" in res.model_text
    srv.close()


def test_the_sitting_card_keeps_the_stack_and_quotes_a_layer_file(tmp_path):
    """source: spec proposals/instruments.md P2 (play in front of you)
    A second picture joins the open image. The export of one layer or of
    the marked region copies out and deletes the temporary image. save-xcf
    refuses anything that is not an .xcf, inside the script GIMP runs."""
    m = parse_manifest(Plugin(id="gimp").read_raw())
    assert m.get_action("list-layers").risk == "observe"
    assert not m.needs_plan(m.get_action("list-layers"))
    for aid in ("add-layer", "layer-hide", "export-layer", "export-selection", "save-xcf", "flatten"):
        assert m.needs_plan(m.get_action(aid)), aid
    assert "gimp-image-get-layers" in m.get_action("list-layers").send
    assert "gimp-image-insert-layer img layer 0 0" in m.get_action("add-layer").send
    assert "gimp-item-set-visible layer 0" in m.get_action("layer-hide").send
    assert "gimp-item-set-visible layer 1" in m.get_action("layer-show").send
    assert "gimp-edit-copy (vector layer)" in m.get_action("export-layer").send
    assert "(gimp-image-delete out)" in m.get_action("export-layer").send
    sel = m.get_action("export-selection").send
    assert "nothing is selected in GIMP — mark a region first" in sel
    assert "gimp-edit-copy-visible" in sel and "(gimp-image-delete out)" in sel
    assert '".xcf"' in m.get_action("save-xcf").send
    assert "gimp-image-flatten" not in m.get_action("export").send

    srv = FakeScriptFu()
    live = _gimp(srv.port)
    evil = tmp_path / 'x") (gimp-quit 0) ("y.png'
    evil.write_bytes(b"png")
    code, _b, err = R.run_instrument_action(
        live, live.get_action("add-layer"), {"path": str(evil), "name": 'a"b'}, owner_approved=True)
    assert code == 0, err
    sent = srv.scripts[-1]
    assert "gimp-file-load-layer" in sent
    assert '\\") (gimp-quit 0) (\\"' in sent
    assert 'a\\"b' in sent
    code, _b, err = R.run_instrument_action(
        live, live.get_action("layer-mode"), {"mode": "dissolve"}, owner_approved=True)
    assert code == 1 and "not in" in err and len(srv.scripts) == 1
    code, _b, err = R.run_instrument_action(
        live, live.get_action("layer-opacity"), {"opacity": "loud"}, owner_approved=True)
    assert code == 1 and "opacity must be a number" in err and len(srv.scripts) == 1
    out = tmp_path / "region.png"
    code, _b, err = R.run_instrument_action(
        live, live.get_action("export-selection"), {"path": str(out)}, owner_approved=True)
    assert code == 0, err
    assert "nothing is selected in GIMP" in srv.scripts[-1]
    srv.close()


def test_a_plan_of_only_looks_is_refused():
    """source: invariant a plan of only looks is refused"""
    from xlii.tool_handlers.instruments import t_propose_play

    res = t_propose_play(SimpleNamespace(emit_door=lambda d: None, seat_name="iris"),
                         {"instrument": "gimp", "steps": [{"action": "list-images"}]})
    assert res.is_error and "only looks" in res.content and "plugin_call" in res.content
    res = t_propose_play(SimpleNamespace(emit_door=lambda d: None, seat_name="iris"),
                         {"instrument": "gimp", "steps": [{"action": "list-layers"}]})
    assert res.is_error and "only looks" in res.content


def test_the_players_now_playing_reaches_the_seat():
    """source: spec proposals/instruments.md P2 (play in front of you)
    The DJ names what is on in one line — it has to SEE the title. mpv's and
    VLC's now-playing were output: raw (receipt only), like GIMP's list-images
    was (opened up 2026-10-02, owner)."""
    from xlii.plugin_manifest import OUTPUT_RAW

    for card in ("mpv", "vlc"):
        m = parse_manifest(Plugin(id=card).read_raw())
        assert m.get_action("now-playing").output != OUTPUT_RAW, card
