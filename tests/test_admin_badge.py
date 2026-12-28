"""Desk admin's idle auto-lock and the admin badge (owner 2026-10-28).

`/admin unlock` used to hold until `/admin lock` or the end of the session.
Now it lapses after `admin_idle_minutes` (15 by default; 0 = never) with no
owner input, says so once on the tape, and a badge in the corner of the face's
status bar and the TUI's status row shows locked / unlocked + the time left.

Every clock here is fake (xlii.admin_lock._clock), every vault a tmp one.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from xlii import admin_lock

ASSETS = Path(__file__).resolve().parent.parent / "xlii" / "face_assets"

LAPSE_LINE = "admin locked — 15 min idle"


class FakeConsole:
    def __init__(self):
        self.lines: list[str] = []

    def print(self, *args, **kwargs):
        self.lines.append(" ".join(str(a) for a in args))

    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def clock(monkeypatch):
    """A fake monotonic clock for the window: ``clock.t`` is now."""
    c = NS(t=10_000.0)
    monkeypatch.setattr(admin_lock, "_clock", lambda: c.t)
    return c


def _repl_state(minutes=15):
    from xlii.repl_state import REPLState

    return REPLState(
        console=FakeConsole(),
        agent=NS(session=NS()),
        project=NS(),
        cfg=NS(admin_idle_minutes=minutes),
        pool=None,
    )


# --------------------------------------------------------------------------- #
#  The window — kernel (xlii/admin_lock.py, REPLState.elevated)
# --------------------------------------------------------------------------- #


def test_admin_locks_itself_after_the_idle_window(clock):
    """source: owner 2026-10-28 "unlocking does time out already, no? i could swear its turned itself off already" """
    st = _repl_state()
    st.elevated = True
    st._admin_launch_key = "s3cret"
    clock.t += 899
    assert getattr(st, "elevated", False) is True          # one second short: still unlocked
    clock.t += 1
    assert getattr(st, "elevated", False) is False         # every getattr reader sees the lapse
    assert not hasattr(st, "_admin_launch_key")            # the launch key goes with it, as /admin lock drops it
    assert admin_lock.take_notice(st) == LAPSE_LINE        # said once
    assert admin_lock.take_notice(st) == ""


def test_owner_input_restarts_the_window(clock):
    """source: invariant the idle window counts from the owner's last input, not from the unlock"""
    st = _repl_state()
    st.elevated = True
    clock.t += 600
    assert admin_lock.touch(st) == ""
    clock.t += 800                                          # 1400 since the unlock, 800 since the input
    assert st.elevated is True
    assert admin_lock.seconds_left(st) == 100
    clock.t += 100
    assert st.elevated is False


def test_input_after_the_window_passed_does_not_revive_it(clock):
    """source: invariant a lapsed window locks before the input that found it — the input never revives it"""
    st = _repl_state()
    st.elevated = True
    clock.t += 20 * 60
    assert admin_lock.touch(st) == LAPSE_LINE              # the lapse is said first
    assert st.elevated is False
    assert admin_lock.touch(st) == ""                       # and only once


def test_zero_minutes_never_auto_locks(clock):
    """source: invariant admin_idle_minutes = 0 never auto-locks; /admin lock still ends it"""
    st = _repl_state(minutes=0)
    st.elevated = True
    clock.t += 10 * 3600
    assert st.elevated is True
    snap = admin_lock.snapshot(st)
    assert snap == {"elevated": True, "left_s": None, "idle_s": 0, "refused": 0}
    assert admin_lock.badge_text(snap) == "admin 🔓"


def test_a_new_session_starts_locked_and_elevated_is_no_field(clock):
    """source: invariant elevation is never persisted or passed in — a new session starts locked"""
    import dataclasses

    from xlii.repl_state import REPLState

    st = _repl_state()
    assert st.elevated is False
    assert "elevated" not in {f.name for f in dataclasses.fields(REPLState)}


def test_snapshot_counts_down_and_formats_the_badge(clock):
    """source: owner 2026-10-28 "a little admin with a lock unlock symbol or something showing in a corner" """
    st = _repl_state()
    assert admin_lock.badge_text(admin_lock.snapshot(st)) == "admin 🔒"
    st.elevated = True
    clock.t += 900 - 724
    snap = admin_lock.snapshot(st)
    assert snap["elevated"] is True and snap["left_s"] == 724 and snap["idle_s"] == 900
    assert admin_lock.badge_text(snap) == "admin 🔓 12:04"
    assert admin_lock.clock_label(3900) == "1:05:00"


def test_the_window_comes_from_config_and_defaults_to_fifteen_minutes(tmp_path):
    """source: invariant the window is config.json admin_idle_minutes, 15 when unset or nonsense"""
    from xlii.config import GlobalConfig

    assert GlobalConfig().admin_idle_minutes == 15
    f = tmp_path / "config.json"
    f.write_text(json.dumps({"admin_idle_minutes": 30}))
    assert GlobalConfig.load(f).admin_idle_minutes == 30
    assert admin_lock.idle_window_s(NS(cfg=None)) == 900.0          # no config: the default
    assert admin_lock.idle_window_s(NS(cfg=NS(admin_idle_minutes="x"))) == 900.0
    assert admin_lock.idle_window_s(NS(cfg=NS(admin_idle_minutes=float("inf")))) == 0.0


def test_a_duck_typed_state_lapses_too(clock):
    """source: invariant the face's and the TUI's test doubles keep a plain elevated attribute; the window lapses it the same"""
    st = NS(elevated=True, cfg=None)
    assert admin_lock.check(st) is False                    # first sight: the window starts
    clock.t += 900
    assert admin_lock.check(st) is True
    assert st.elevated is False
    assert admin_lock.take_notice(st) == LAPSE_LINE


# --------------------------------------------------------------------------- #
#  /admin lock · /admin status · the gates see the lapse
# --------------------------------------------------------------------------- #


@pytest.fixture
def vault(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    return vault_mod


def _run_admin(line: str, state) -> FakeConsole:
    from xlii.repl_cmds.admin import h_admin

    console = FakeConsole()
    h_admin(line, {"console": console, "state": state})
    return console


def test_admin_lock_ends_elevation_now(vault, clock):
    """source: invariant /admin lock ends elevation now and owes no lapse line"""
    vault.set_admin_secret("opensesame")
    st = _repl_state()
    _run_admin("/admin unlock opensesame", st)
    assert st.elevated is True and st._admin_launch_key == "opensesame"
    clock.t += 5
    _run_admin("/admin lock", st)
    assert st.elevated is False
    assert not hasattr(st, "_admin_launch_key")
    assert admin_lock.snapshot(st)["left_s"] is None
    assert admin_lock.take_notice(st) == ""                 # a lock by hand owes no lapse line


def test_lock_and_clear_key_say_admin_locked(vault, clock):
    """source: invariant the desk's /admin lock and clear-key replies say "admin locked", as the lapse line, the phone and the badge do"""
    vault.set_admin_secret("opensesame")
    st = _repl_state()
    _run_admin("/admin unlock opensesame", st)
    assert _run_admin("/admin lock", st).lines == ["[dim]admin locked (elevation dropped)[/dim]"]
    _run_admin("/admin unlock opensesame", st)
    assert _run_admin("/admin clear-key", st).lines == ["[dim]admin key cleared — admin locked[/dim]"]
    assert st.elevated is False


def test_the_locked_click_then_enter_asks_for_the_secret_masked(vault, clock):
    """source: invariant the locked badge's click leaves no secret slot on the line: Enter on it opens the masked prompt, so the secret is never typed into the input"""
    pytest.importorskip("textual")
    from xlii.repl_cmds.admin import h_admin
    from xlii.tui.admin_mark import click_line

    line = click_line({"elevated": False})
    assert line == "/admin unlock" == line.strip()
    vault.set_admin_secret("opensesame")
    st = _repl_state()
    asked: list[bool] = []

    class Masked(FakeConsole):
        def request_input(self, prompt, *, secret=False):
            asked.append(secret)
            return "opensesame"

    h_admin(line, {"console": Masked(), "state": st})
    assert asked == [True] and st.elevated is True


def test_unlock_and_status_name_the_window(vault, clock):
    """source: owner 2026-10-28 "unlocking does time out already, no? i could swear its turned itself off already" """
    vault.set_admin_secret("opensesame")
    st = _repl_state()
    out = _run_admin("/admin unlock opensesame", st)
    assert "locks after 15 min idle" in out.text()
    clock.t += 60
    status = _run_admin("/admin status", st).text()
    assert "auto-lock:" in status and "14:00 left" in status
    never = _repl_state(minutes=0)
    assert "no idle auto-lock" in _run_admin("/admin status", never).text()


def test_unlock_on_a_duck_typed_state_restarts_its_window(vault, clock):
    """source: invariant an unlock after a lock starts a fresh window, never the old one's stamp"""
    vault.set_admin_secret("opensesame")
    st = NS(cfg=None)
    _run_admin("/admin unlock opensesame", st)
    clock.t += 800
    _run_admin("/admin lock", st)
    clock.t += 200
    _run_admin("/admin unlock opensesame", st)
    clock.t += 60
    assert admin_lock.check(st) is False and st.elevated is True


def test_the_capability_gate_refuses_after_a_lapse_and_counts_the_refusal(clock):
    """source: owner 2026-10-28 "so that when a user attempts to use a plugin and overlooks the admin unlock note, its visible on the screen there is a lock on things still" """
    from xlii.commands import REPLCommand, dispatch_repl_command, register_repl_command, unregister_repl_command

    calls: list[int] = []
    register_repl_command(REPLCommand(name="__badge_gated", handler=lambda line, ctx: (calls.append(1), True)[1],
                                      capability="admin", repls=["code"]))
    try:
        st = _repl_state()
        st.elevated = True
        ctx = {"command_scope": "code", "console": FakeConsole(), "state": st}
        assert dispatch_repl_command("/__badge_gated", ctx) is True and calls == [1]
        clock.t += 900
        assert dispatch_repl_command("/__badge_gated", ctx) is True
        assert calls == [1]                                 # refused: the window lapsed
        assert admin_lock.snapshot(st)["refused"] == 1      # the badge's pulse signal
    finally:
        unregister_repl_command("__badge_gated")


def test_a_high_risk_subscribe_refusal_counts_too(tmp_path, monkeypatch):
    """source: owner 2026-10-28 "so that when a user attempts to use a plugin and overlooks the admin unlock note, its visible on the screen there is a lock on things still" """
    import xlii.plugin as plugin_mod

    d = tmp_path / "plugins"
    d.mkdir()
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", d)
    (d / "badge_high.md").write_text(
        "---\nid: badge_high\nname: High\neffect: destructive\ntrust: always-confirm\n"
        "actions:\n  - id: boom\n    method: GET\n    url: https://example.com/\n---\nbody\n"
    )
    st = NS()
    allowed, reason = plugin_mod.can_subscribe(st, plugin_mod.Plugin(id="badge_high"))
    assert allowed is False and "/admin unlock" in (reason or "")
    assert admin_lock.snapshot(st)["refused"] == 1


def test_the_inline_repl_says_the_lapse_at_the_next_line(clock):
    """source: invariant the inline REPL has no clock of its own: the lapse is said when the next line is typed"""
    from xlii.repl import _admin_touch

    st = _repl_state()
    st.elevated = True
    clock.t += 1000
    _admin_touch(st)
    assert st.console.lines == [f"[dim]{LAPSE_LINE}[/dim]"]
    _admin_touch(st)
    assert len(st.console.lines) == 1


def test_an_answer_at_the_terminal_restarts_the_inline_window(clock, monkeypatch):
    """source: invariant an answer to a confirm or a prompt read from the terminal is the owner's input: it restarts the inline REPL's idle window, and only while the inline loop names its owner"""
    import xlii.tui as ui
    from xlii import tools
    from xlii.console_prompt import request_line
    from xlii.repl import _admin_touch

    monkeypatch.setattr("sys.stdin", NS(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "s3cret")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "y")
    inline = NS(print=lambda *a, **k: None)                 # no request_input: the stdin path
    st = _repl_state()
    st.elevated = True
    answers = (
        lambda: tools._confirm("run it? [y/N] "),           # a gate's y/N
        lambda: request_line(inline, "name"),               # a handler's line
        lambda: request_line(inline, "secret", secret=True),
        lambda: ui.prompt("go on? [y/N] "),                 # the shared confirm()
    )
    with admin_lock.owner_at_stdin(lambda: _admin_touch(st)):
        for ask in answers:
            clock.t += 800
            assert ask()
        clock.t += 800
        assert st.elevated is True                          # 4000 s, never 900 without an answer
    assert admin_lock._STDIN_OWNER is None
    clock.t += 50
    assert tools._confirm("again? [y/N] ") == "y"           # no loop: nobody's window
    clock.t += 50
    assert st.elevated is False


def test_the_inline_loop_names_its_owner_for_its_life(tmp_path, clock):
    """source: invariant only the inline REPL loop names the owner of an answer read from stdin, and only while it runs"""
    from tests.test_always_quit import _state_with_xlii
    from xlii.repl import run_repl_loop

    seen: list = []

    class Session:
        def prompt(self, message, **kwargs):
            seen.append(admin_lock._STDIN_OWNER)
            return "/exit"

    state = _state_with_xlii(tmp_path)
    assert admin_lock._STDIN_OWNER is None
    run_repl_loop(state, session=Session(), get_prompt_prefix=lambda: "p› ",
                  run_turn=lambda *a, **k: ("", set(), None))
    assert admin_lock._STDIN_OWNER is None and callable(seen[0])
    state.elevated = True
    clock.t += 800
    seen[0]()                                               # an answer: this session's window restarts
    clock.t += 800
    assert state.elevated is True


def test_the_default_confirm_still_reads_as_the_terminal_one(monkeypatch):
    """source: invariant the inline REPL's confirm is still the plain stdin read to every check that asks (the /sh edit key, the markup prompt, the image spend refusal)"""
    from xlii import tools
    from xlii.shell_toolkit import _confirm_supports_edit

    assert tools._confirm is tools.stdin_confirm and tools.confirm_reads_stdin()
    assert _confirm_supports_edit() is True
    assert tools.confirm_reads_stdin(input) is True
    for hook in (tools.auto_deny, lambda prompt="": "y"):
        monkeypatch.setattr(tools, "_confirm", hook)
        assert tools.confirm_reads_stdin() is False and _confirm_supports_edit() is False


# --------------------------------------------------------------------------- #
#  The face server: admin_state frames, the lapse line, the hands
# --------------------------------------------------------------------------- #


def _face(tmp_path):
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    st = _fake_state(tmp_path)
    server = FaceServer(boot=NS(state=st))
    sent: list[dict] = []
    server.send = sent.append
    server._client = object()                               # a glass is attached
    return server, st, sent


def _frames(sent, kind):
    return [e for e in sent if e.get("type") == kind]


def test_the_face_gets_admin_state_with_seconds_left(tmp_path, clock):
    """source: invariant the face gets admin_state with the seconds left when what the badge shows changes, never per tick"""
    server, st, sent = _face(tmp_path)
    try:
        assert server._admin_tick() is True
        assert _frames(sent, "admin_state")[-1] == {"type": "admin_state", "elevated": False,
                                                    "left_s": None, "idle_s": 900, "refused": 0}
        assert server._admin_tick() is False                # nothing changed: nothing sent
        st.elevated = True
        assert server._admin_tick() is True
        assert _frames(sent, "admin_state")[-1]["elevated"] is True
        assert _frames(sent, "admin_state")[-1]["left_s"] == 900
        clock.t += 300
        assert server._admin_tick() is False                # the page counts down itself
    finally:
        server._shutdown.set()


def test_the_face_says_the_lapse_once_and_sends_the_lock(tmp_path, clock):
    """source: invariant a lapse is said once on the tape, in one dry line"""
    server, st, sent = _face(tmp_path)
    try:
        st.elevated = True
        server._admin_tick()
        clock.t += 900
        assert server._admin_tick() is True
        metas = [e["text"] for e in _frames(sent, "meta_message")]
        assert metas == [LAPSE_LINE]
        assert _frames(sent, "admin_state")[-1]["elevated"] is False
        assert st.elevated is False
        server._admin_tick()
        assert [e["text"] for e in _frames(sent, "meta_message")] == [LAPSE_LINE]
    finally:
        server._shutdown.set()


def test_the_owners_hands_on_the_glass_restart_the_window_and_a_ping_does_not(tmp_path, clock):
    """source: invariant every client message but the keepalive ping is the owner's hands"""
    server, st, sent = _face(tmp_path)
    try:
        st.elevated = True
        server._admin_tick()
        clock.t += 800
        server._dispatch_client_message("ping", {"type": "ping"}, conn_glass=False, mode="full")
        clock.t += 100
        server._admin_tick()
        assert st.elevated is False                         # the ping kept nothing alive
        st.elevated = True
        server._admin_tick()
        clock.t += 800
        server._dispatch_client_message("badge_test_noop", {"type": "badge_test_noop"},
                                        conn_glass=False, mode="full")
        clock.t += 800
        server._admin_tick()
        assert st.elevated is True                          # 800 s since the owner's message
        assert _frames(sent, "admin_state")[-1]["left_s"] == 100
    finally:
        server._shutdown.set()


def test_an_owner_at_work_is_not_answered_with_a_frame_per_click(tmp_path, clock):
    """source: invariant the page restarts its own count on what it sends; the server puts it right at most once a minute"""
    server, st, sent = _face(tmp_path)
    try:
        clock.t = 6000.0                                    # a minute boundary
        st.elevated = True
        server._admin_tick()
        n = len(_frames(sent, "admin_state"))
        for _ in range(5):                                  # five clicks inside the minute
            clock.t += 10
            server._dispatch_client_message("badge_test_noop", {"type": "badge_test_noop"},
                                            conn_glass=False, mode="full")
            server._admin_tick()
        assert len(_frames(sent, "admin_state")) == n
        clock.t += 20                                       # the next minute
        server._dispatch_client_message("badge_test_noop", {"type": "badge_test_noop"},
                                        conn_glass=False, mode="full")
        assert server._admin_tick() is True
        assert _frames(sent, "admin_state")[-1]["left_s"] == 900
    finally:
        server._shutdown.set()


def test_what_is_not_the_owner_at_the_desk_does_not_keep_admin_unlocked(tmp_path, clock):
    """source: invariant a preview viewer, the phone glass and an agent's door echo never restart desk admin's idle window"""
    server, st, sent = _face(tmp_path)
    noop = {"type": "badge_test_noop"}
    try:
        cases = [
            ("preview glass", dict(conn_glass=True, mode="preview"), noop, "desk"),
            ("phone glass", dict(conn_glass=True, mode="full"), noop, "phone"),
            ("door echo", dict(conn_glass=False, mode="full"),
             {"type": "badge_test_noop", "door": True}, "desk"),
        ]
        for label, how, msg, dress in cases:
            st.elevated = True
            server._admin_tick()
            server.view_posture = dress
            for _ in range(3):                              # 2400 s of these, nothing else
                clock.t += 800
                server._dispatch_client_message(msg["type"], msg, **how)
            server.view_posture = "desk"
            server._admin_tick()
            assert st.elevated is False, label
        st.elevated = True                                  # a full-grant desk glass is the desk
        server._admin_tick()
        for _ in range(3):
            clock.t += 800
            server._dispatch_client_message("badge_test_noop", noop, conn_glass=True, mode="full")
        assert st.elevated is True
    finally:
        server._shutdown.set()


def test_a_dispatch_on_a_bare_double_still_routes(tmp_path):
    """source: invariant the badge's touch never breaks a dispatch on a server double with no badge"""
    from xlii.serve_face import FaceServer

    got = []
    fake = type("S", (), {"cancel": lambda self: got.append("cancel")})()
    FaceServer._dispatch_client_message(fake, "cancel", {"type": "cancel"}, conn_glass=False, mode="full")
    assert got == ["cancel"]


def test_a_new_client_gets_the_badge_even_on_a_reused_socket_id(tmp_path, clock):
    """source: invariant a new client gets the badge after hello, never keyed on an id a fresh socket can reuse"""
    server, st, sent = _face(tmp_path)

    class Conn:
        def close(self):
            pass

    conn = Conn()
    server._client = None
    try:
        st.elevated = True
        assert server.attach_client(conn) is True
        server._hello_pending = False                       # the handshake went out
        assert server._admin_tick() is True
        assert server._admin_tick() is False
        assert server.attach_client(conn) is True           # a reload: the same id as before
        assert server._admin_tick() is False                # still before hello
        server._hello_pending = False
        assert server._admin_tick() is True
        assert _frames(sent, "admin_state")[-1]["elevated"] is True
    finally:
        server._shutdown.set()


def test_a_refusal_resends_the_badge_with_the_counter_moved(tmp_path, clock):
    """source: owner 2026-10-28 "so that when a user attempts to use a plugin and overlooks the admin unlock note, its visible on the screen there is a lock on things still" """
    from xlii.commands import REPLCommand, dispatch_repl_command, register_repl_command, unregister_repl_command

    server, st, sent = _face(tmp_path)
    register_repl_command(REPLCommand(name="__badge_gated2", handler=lambda line, ctx: True,
                                      capability="admin", repls=["code"]))
    try:
        server._admin_tick()
        dispatch_repl_command("/__badge_gated2", {"command_scope": "code", "console": FakeConsole(), "state": st})
        assert server._admin_tick() is True
        assert _frames(sent, "admin_state")[-1]["refused"] == 1
    finally:
        unregister_repl_command("__badge_gated2")
        server._shutdown.set()


def test_no_badge_before_hello_or_with_no_glass(tmp_path, clock):
    """source: invariant the first frame on a new connection stays the handshake; a lapse with no glass waits to be said"""
    server, st, sent = _face(tmp_path)
    try:
        server._hello_pending = True
        assert server._admin_tick() is False
        server._hello_pending = False
        server._client = None
        st.elevated = True
        admin_lock.check(st)
        clock.t += 900
        assert server._admin_tick() is False
        assert sent == []
        server._client = object()
        server._admin_tick()
        assert [e["text"] for e in _frames(sent, "meta_message")] == [LAPSE_LINE]
    finally:
        server._shutdown.set()


# --------------------------------------------------------------------------- #
#  The face page: markup, and the badge module under node
# --------------------------------------------------------------------------- #


def test_the_badge_sits_in_the_status_bar_beside_conn():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    bar = html.split('<div id="statusbar">', 1)[1].split("</div>", 1)[0]
    assert 'id="admin-badge"' in bar and bar.index('id="admin-badge"') < bar.index('id="conn"')
    app = (ASSETS / "js" / "app.js").read_text()
    assert 'from "./admin_badge.js?v=adm1"' in app
    assert 'case "admin_state":' in app and "adminBadge.apply(ev);" in app
    css = (ASSETS / "css" / "face.css").read_text()
    assert 'html[data-view="phone"] #admin-badge { display: none; }' in css
    assert "#admin-badge.adm-pulse" in css and "prefers-reduced-motion" in css.split("#admin-badge {", 1)[1]


def _node_run(tmp_path, body: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "badge.mjs"
    script.write_text(
        "import * as B from " + json.dumps(str((ASSETS / "js" / "admin_badge.js").resolve())) + ";\n"
        + """
function fakeEl() {
  const classes = new Set();
  const handlers = {};
  return {
    dataset: {}, innerHTML: "", title: "", attrs: {},
    classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(k, fn) { handlers[k] = fn; },
    click() { handlers.click && handlers.click(); },
  };
}
const text = (el) => el.innerHTML.replace(/<svg[\\s\\S]*?<\\/svg>/g, "[lock]").replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim();
""" + body,
        encoding="utf-8",
    )
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def test_the_page_badge_counts_down_prefills_and_pulses(tmp_path):
    """source: owner 2026-10-28 "we also need one for when admin unlock is on, and when it auto-off itself" """
    out = _node_run(tmp_path, """
let t = 0;
const el = fakeEl();
const seeded = [];
const badge = B.installAdminBadge({ el, prefill: (s) => seeded.push(s), now: () => t, timers: false });
const o = {};
o.boot = [el.dataset.admin, text(el)];
el.click();
badge.apply({ elevated: false, left_s: null, idle_s: 900, refused: 0 });
badge.apply({ elevated: true, left_s: 724, idle_s: 900, refused: 0 });
o.open = [el.dataset.admin, text(el), el.title];
t = 4000; badge.paint();
o.later = text(el);
el.click();
t = 724000; badge.paint();
o.ran_out = el.dataset.admin;
badge.apply({ elevated: false, left_s: null, idle_s: 900, refused: 1 });
o.pulse = el.classList.contains("adm-pulse");
t += B.PULSE_MS + 1; badge.paint();
o.pulse_after = el.classList.contains("adm-pulse");
badge.apply({ elevated: true, left_s: null, idle_s: 0, refused: 1 });
o.never = text(el);
o.pulse_same_count = el.classList.contains("adm-pulse");
o.seeded = seeded;
// the owner's hands restart the page's own count; a ping does not
const wire = { sent: [], send(obj) { this.sent.push(obj.type); return true; } };
const el2 = fakeEl();
const b2 = B.installAdminBadge({ el: el2, wire, now: () => t, timers: false });
t = 0;
b2.apply({ elevated: true, left_s: 724, idle_s: 900, refused: 0 });
t = 100000; b2.paint();
o.before_send = text(el2);
wire.send({ type: "input", text: "ls" });
o.after_send = text(el2);
t = 200000; wire.send({ type: "ping" }); b2.paint();
o.after_ping = text(el2);
// a view flip's hello and an agent's door echo do not restart it either (the server's set)
wire.send({ type: "hello", view: "desk" });
wire.send({ type: "open_pane", pane: "git", door: true });
o.after_hello_door = text(el2);
o.hands = [B.ownersHands({ type: "input" }), B.ownersHands({ type: "ping" }),
           B.ownersHands({ type: "hello" }), B.ownersHands({ type: "open_pane", door: true })];
o.wire_sent = wire.sent;
console.log(JSON.stringify(o));
""")
    o = json.loads(out.strip().splitlines()[-1])
    assert o["boot"] == ["locked", "admin [lock]"]                 # locked before any frame: the reminder
    assert o["open"][0] == "unlocked" and o["open"][1] == "admin [lock] 12:04"
    assert "locks after 15 min idle" in o["open"][2]
    assert o["later"] == "admin [lock] 12:00"
    assert o["ran_out"] == "locked"                                 # run out here: the lock shows before the server says so
    assert o["pulse"] is True and o["pulse_after"] is False
    assert o["never"] == "admin [lock]" and o["pulse_same_count"] is False
    assert o["seeded"] == ["/admin unlock", "/admin lock"]         # a click fills the input, never runs it
    assert o["before_send"] == "admin [lock] 10:24"
    assert o["after_send"] == "admin [lock] 15:00"                 # a message sent restarts the count
    assert o["after_ping"] == "admin [lock] 13:20"                 # a ping does not
    assert o["after_hello_door"] == "admin [lock] 13:20"           # nor a hello, nor the door's echo
    assert o["hands"] == [True, False, False, False]
    assert o["wire_sent"] == ["input", "ping", "hello", "open_pane"]  # and all still went out


def test_a_secret_line_stays_out_of_the_face_history_and_the_queue_strip(tmp_path):
    """source: invariant a line carrying the admin secret or a code is never kept in the face's input history, and a queued one is painted as the tape shows it"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "history.mjs"
    script.write_text(
        "const INPUT = " + json.dumps((ASSETS / "js" / "input.js").resolve().as_uri()) + ";\n"
        + "const REPORT = " + json.dumps((ASSETS / "js" / "report.js").resolve().as_uri()) + ";\n"
        + r"""
const noop = () => {};
function el(tag) {
  const n = { tag, children: [], hidden: false, title: "", className: "", _text: "",
    append(...c) { n.children.push(...c); }, appendChild(c) { n.children.push(c); return c; },
    addEventListener: noop };
  Object.defineProperty(n, "textContent", { set(v) { if (v === "") n.children = []; n._text = v; },
                                            get() { return n._text; } });
  return n;
}
globalThis.document = { createElement: el, documentElement: { dataset: {} } };
const store = {};
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; }, removeItem: noop };
const { InputBar } = await import(INPUT);
const R = await import(REPORT);
const bar = Object.create(InputBar.prototype);
Object.assign(bar, { _history: [], _queue: [], _qid: 0, seat: "", els: { input: { value: "" }, queue: el("div") } });
bar._autosize = noop; bar._compHide = noop; bar._typingSeat = () => "";
for (const line of ["ls", "/admin unlock hunter2", "/admin 123456", "/admin set-key k2", "/admin status"]) bar._pushHistory(line);
const out = { history: bar.history(), stored: JSON.parse(store["xlii-face-history"]) };
bar._enqueue("/admin unlock hunter2");
bar._enqueue("git status");
out.after_queue = bar.history();
out.queued = bar._queue.map((q) => q.text);
out.painted = bar.els.queue.children.map((row) => [row.children[1].textContent, row.children[1].title]);
out.redacted = ["/admin unlock", "  /ADMIN set-key  a b", "/admin 123456", "/admin lock", "hi"].map(R.redactSecretLine);
console.log(JSON.stringify(out));
""", encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["history"] == o["stored"] == ["ls", "/admin status"]
    assert o["after_queue"] == ["ls", "/admin status", "git status"]
    assert o["queued"] == ["/admin unlock hunter2", "git status"]           # still sent as typed, in turn
    assert o["painted"] == [["/admin unlock [redacted]", "/admin unlock [redacted]"], ["git status", "git status"]]
    assert o["redacted"] == ["/admin unlock", "/ADMIN set-key  [redacted]", "/admin [redacted]", "/admin lock", "hi"]


# --------------------------------------------------------------------------- #
#  The TUI's mark and the face Config knob
# --------------------------------------------------------------------------- #


def test_the_tui_mark_reads_the_same_state_and_flashes_on_a_refusal():
    """source: invariant the TUI's mark reads the same snapshot as the face's badge, and a moved refusal counter flashes it"""
    pytest.importorskip("textual")
    from xlii.tui.admin_mark import click_line, mark_renderable

    assert mark_renderable({"elevated": False}).plain == "admin 🔒"
    assert mark_renderable({"elevated": True, "left_s": 724}).plain == "admin 🔓 12:04"
    assert click_line({"elevated": False}) == "/admin unlock" and click_line({"elevated": True}) == "/admin lock"
    assert "reverse" in str(mark_renderable({"elevated": False}, pulse=True).style)


def test_the_tui_status_row_carries_the_mark_and_says_the_lapse(tmp_path, clock):
    """source: invariant the TUI's status row carries the mark, says a lapse once, and a click seeds the verb"""
    pytest.importorskip("textual")
    import asyncio

    from textual.widgets import Static

    from tests.test_tui_textual import _log_text, _state
    from xlii.tui.admin_mark import AdminMark
    from xlii.tui_textual import XliiApp

    st = _state(tmp_path)
    st.cfg = NS(admin_idle_minutes=15)
    st.elevated = True

    async def body():
        app = XliiApp(project_name="proj", agent=None, run_turn=lambda q: ("", set(), None), state=st)
        async with app.run_test() as pilot:
            await pilot.pause()
            mark = app.query_one("#admin-mark", AdminMark)
            assert mark.render().plain.startswith("admin 🔓")
            assert app.query_one("#status", Static) is not None
            assert not mark.pulsing
            admin_lock.note_refusal(st)                     # a gate refused: the mark flashes
            app._paint_admin_mark()
            assert mark.pulsing
            clock.t += 900
            app._tick_admin()
            await pilot.pause()
            assert mark.render().plain == "admin 🔒"
            assert LAPSE_LINE in _log_text(app)
            await pilot.click("#admin-mark")
            await pilot.pause()
            from xlii.tui_textual import _PromptInput

            assert app.query_one("#input", _PromptInput).text == "/admin unlock"

    asyncio.run(body())


def test_the_tui_history_never_keeps_a_secret_line():
    """source: invariant a line the tape shows redacted is never kept in the TUI's up/down history or the shared history file"""
    pytest.importorskip("textual")
    import xlii.tui.app  # noqa: F401 — the mixin reads the app module's names
    from xlii.tui.app_input_mixin import AppInputMixin

    class File:
        def __init__(self):
            self.lines: list[str] = []

        def append_string(self, text):
            self.lines.append(text)

    h = NS(_hist=[], _history=File(), _hist_pos=0, _hist_draft="", write_block=lambda block: None)
    for line in ("ls", "/admin unlock hunter2", "/admin set-key k2", "/admin 123456", "/admin unlock", "/admin status"):
        AppInputMixin._history_add(h, line)
    assert h._hist == h._history.lines == ["ls", "/admin unlock", "/admin status"]
    assert h._hist_pos == 3


def test_a_palette_run_and_an_answer_to_a_modal_restart_the_tui_window(tmp_path, clock):
    """source: invariant a palette pick and an answer to a confirm or a prompt modal are the owner's input in the TUI, as a submitted line is"""
    pytest.importorskip("textual")
    import asyncio
    import threading

    from tests.test_tui_textual import _state
    from xlii.tui.app import ConfirmModal, PromptModal, XliiApp
    from xlii.tui.discover import PaletteItem

    st = _state(tmp_path)
    st.cfg = NS(admin_idle_minutes=15)
    st.elevated = True
    ran: list[str] = []

    async def answered(app, pilot, ask, keys, modal):
        box: dict = {}
        t = threading.Thread(target=lambda: box.__setitem__("v", ask()), daemon=True)
        t.start()
        for _ in range(50):
            await pilot.pause()
            if isinstance(app.screen, modal):
                break
        assert isinstance(app.screen, modal)
        for key in keys:
            await pilot.press(key)
        for _ in range(50):
            await pilot.pause()
            if not t.is_alive():
                break
        t.join(timeout=2)
        return box.get("v")

    async def body():
        app = XliiApp(project_name="proj", agent=None, run_turn=lambda q: ("", set(), None), state=st)
        app._process = ran.append                           # the turn itself is not under test
        async with app.run_test() as pilot:
            await pilot.pause()
            admin_lock.check(st)                            # the window is seen now
            clock.t += 800
            app._popup_matches = [PaletteItem("command", "status", "", "/status")]
            app._popup_index = 0
            app._palette_run_selected()
            assert ran == ["/status"]
            clock.t += 800
            assert await answered(app, pilot, lambda: app._confirm_via_modal("approve? [y/N]"),
                                  ["y"], ConfirmModal) == "y"
            clock.t += 800
            assert await answered(app, pilot, lambda: app._prompt_via_modal("name"),
                                  ["a", "enter"], PromptModal) == "a"
            clock.t += 800
            assert admin_lock.is_elevated(st) is True       # 3200 s, never 900 without the owner's hands

    asyncio.run(body())


def test_the_face_config_pane_cycles_the_window(tmp_path):
    """source: shape"""
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane

    cfg = NS(admin_idle_minutes=15, saves=0)
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    from tests.test_serve_face import _fake_state

    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        row = next(r for r in pane.render().rows if (r.address or "").endswith("/adminidle"))
        assert row.text == "admin auto-lock · 15 min idle"
        leaves = [r.address for r in pane.render().rows if r.kind == "leaf"]
        pane.select_index(next(i for i, a in enumerate(leaves) if a.endswith("/adminidle")))
        assert pane.apply_selection() is True
        assert cfg.admin_idle_minutes == 30 and cfg.saves == 1
        choices, cur = pane._choices_for("cycle:adminidle")
        assert cur == "30" and ("0", "never") in choices
        assert pane.apply_value("faceconfig://adminidle", "0") is True
        assert cfg.admin_idle_minutes == 0
        row = next(r for r in pane.render().rows if (r.address or "").endswith("/adminidle"))
        assert row.text == "admin auto-lock · never"
    finally:
        active_session.set_active_session(prev)
