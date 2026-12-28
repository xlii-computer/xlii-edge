"""The daemon restart, one password, a refused login said (proposals/mojo-at-hand.md
Q3.1). 2026-11-23: throne's password had two copies (``~/.bashrc``, ``fabric.env``);
a face-started daemon got the stale one and redialed 112 times without saying why;
a Start after the fix answered "already running" as a success and nothing restarted."""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import daemon_lifecycle as dl
from xlii import jid_house as jh
from xlii import mojo_box_app as app
from xlii.xmpp_redial import stay_connected

# --------------------------------------------------------------------------- #
#  restart: stop, wait for the process, start
# --------------------------------------------------------------------------- #


def _running(monkeypatch, pid=4242, alive=None):
    """A running daemon at ``pid``; ``alive`` = successive pid_alive answers after the stop."""
    calls: list[str] = []
    answers = iter(alive or [False])
    state = {"stopped": False}
    monkeypatch.setattr(dl, "is_running", lambda: not state["stopped"])
    monkeypatch.setattr(dl, "read_pid", lambda: pid)

    def stop():
        calls.append("stop")
        state["stopped"] = True
        return True, f"daemon stop sent (pid {pid})"

    def start(launch_key=None, session_key=None):
        calls.append(f"start:{launch_key or session_key or ''}")
        return True, "daemon started (pid 5151)"

    monkeypatch.setattr(dl, "stop_daemon", stop)
    monkeypatch.setattr(dl, "start_daemon", start)
    monkeypatch.setattr(dl, "pid_alive", lambda p: next(answers, False))
    monkeypatch.setattr(dl, "launch_decision", lambda **k: SimpleNamespace(allowed=True, reason="ok"))
    monkeypatch.setattr(dl, "_RESTART_POLL_S", 0.0)
    return calls


def test_restart_starts_only_after_the_old_process_is_gone(monkeypatch):
    """source: invariant two daemons never hold the same OMEMO state file — the start waits for the old pid to exit"""
    calls = _running(monkeypatch, alive=[True, True, False])
    ok, text = dl.restart_daemon(session_key="k")
    assert ok is True and text.startswith("restarted — ")
    assert calls == ["stop", "start:k"]


def test_a_restart_that_could_not_start_leaves_the_daemon_up(monkeypatch):
    """source: invariant the launch key is judged before the stop, so a refused restart never leaves no daemon"""
    calls = _running(monkeypatch)
    monkeypatch.setattr(dl, "launch_decision",
                        lambda **k: SimpleNamespace(allowed=False, reason="daemon is keyed — export $XLII_DAEMON_KEY"))
    ok, text = dl.restart_daemon()
    assert ok is False and calls == []
    assert "not restarted" in text and "still running" in text


def test_a_daemon_that_will_not_exit_is_not_doubled(monkeypatch):
    """source: invariant a pid still alive after the wait means no second daemon is started"""
    calls = _running(monkeypatch, alive=[True] * 10_000)
    ok, text = dl.restart_daemon(wait_s=0.0)
    assert ok is False and calls == ["stop"]
    assert "still running" in text


def test_restart_with_nothing_running_is_a_start(monkeypatch):
    """source: shape"""
    monkeypatch.setattr(dl, "is_running", lambda: False)
    monkeypatch.setattr(dl, "start_daemon", lambda **k: (True, "daemon started (pid 8)"))
    assert dl.restart_daemon() == (True, "daemon started (pid 8)")


def test_start_on_a_running_daemon_says_it_did_not_restart(monkeypatch):
    """source: live 2026-11-23 (a Start after the password fix answered "already running" as success; the stale daemon kept failing)"""
    monkeypatch.setattr(dl, "is_running", lambda: True)
    monkeypatch.setattr(dl, "read_pid", lambda: 96338)
    ok, text = dl.start_daemon()
    assert ok is True
    assert "already running (pid 96338)" in text and "not restarted" in text and "restart" in text.lower()


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
@pytest.mark.parametrize("own_child", [True, False])
def test_an_exited_unreaped_daemon_is_not_alive(monkeypatch, own_child):
    """source: invariant a stopped daemon the face has not reaped yet (a zombie) counts as gone, or restart waits forever"""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        stat = Path(f"/proc/{proc.pid}/stat").read_text()
        if stat.rpartition(")")[2].split()[0] == "Z":
            break
        time.sleep(0.02)
    else:
        pytest.fail("the child never exited")
    if not own_child:                                   # the /proc reading, as for another process's child
        def no_child(*_a):
            raise ChildProcessError
        monkeypatch.setattr(dl.os, "waitpid", no_child)
    assert dl.pid_alive(proc.pid) is False
    assert dl.pid_alive(os.getpid()) is True
    monkeypatch.undo()
    try:
        proc.wait(timeout=5)
    except ChildProcessError:
        pass  # already reaped by pid_alive


# --------------------------------------------------------------------------- #
#  the doors: CLI, face door, tray, face panel
# --------------------------------------------------------------------------- #

def test_restart_from_the_command_line_reads_the_key_from_stdin(monkeypatch, capsys):
    """source: invariant the secret arrives on stdin and is handed to restart_daemon, never printed"""
    from xlii.cli import build_parser

    seen = {}

    def restart(launch_key=None, session_key=None):
        seen["k"] = launch_key
        return True, "restarted — daemon started (pid 3)"

    monkeypatch.setattr("xlii.daemon_lifecycle.restart_daemon", restart)
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cret\n"))
    args = build_parser().parse_args(["daemon", "restart", "--key-stdin", "--json"])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert seen["k"] == "s3cret" and "s3cret" not in out
    assert json.loads(out.strip().splitlines()[-1])["ok"] is True


def test_the_door_restarts_with_the_faces_session_key(monkeypatch):
    """source: spec proposals/mojo-at-hand.md Q3.1 (the door's restart uses the face's unlocked session key, like start)"""
    from xlii.serve_face.door_mixin import FaceDoorMixin

    srv = FaceDoorMixin()
    srv._session_launch_key = lambda: "session-k"
    seen = {}

    def restart(session_key=None, launch_key=None):
        seen["k"] = session_key
        return True, "restarted — started"

    monkeypatch.setattr("xlii.daemon_lifecycle.restart_daemon", restart)
    out = list(srv._door_handle({"daemon": "restart"}))
    assert out == [{"done": True, "ok": True, "text": "restarted — started", "needs_key": False}]
    assert seen["k"] == "session-k"


def test_the_tray_restarts_through_the_face_then_the_cli_then_the_password_box():
    """source: spec proposals/mojo-at-hand.md Q3.1 (Restart walks Start's path: the face, the CLI, the password box)"""
    asked = []

    def door(_door, obj):
        asked.append(obj)
        yield {"done": True, "ok": False, "text": "daemon is keyed — export", "needs_key": True}

    calls = []

    def cli(xlii, argv, stdin=""):
        calls.append((argv, stdin))
        return {"ok": True, "text": "restarted"}

    out = app.daemon_restart("d", "xlii", ask_key=lambda why: "s3cret", request=door, cli=cli)
    assert out["ok"] is True
    assert asked == [{"daemon": "restart"}]
    assert calls == [(["daemon", "restart", "--key-stdin"], "s3cret\n")]


def test_the_face_panel_has_a_restart_button_that_restarts(monkeypatch):
    """source: live 2026-11-23 (the panel said "then Stop → Start"; one Restart button replaces the two-step)"""
    from xlii.daemon_setup_form import form_spec, render_form_html
    from xlii.serve_face.daemon_setup_mixin import FaceDaemonSetupMixin

    html = render_form_html(form_spec({"daemon_xmpp": "auth_failed"}))
    assert 'data-act="restart"' in html and "Stop → Start" not in html

    srv = FaceDaemonSetupMixin()
    srv.state = SimpleNamespace(_admin_launch_key="session-k")
    sent = []
    srv.send = sent.append
    srv._refresh_daemon_setup_pane = lambda **k: None
    srv.chrome_state = lambda: {"type": "chrome"}
    seen = {}

    def restart(session_key=None, launch_key=None):
        seen["k"] = session_key
        return True, "restarted — daemon started (pid 9)"

    monkeypatch.setattr("xlii.daemon_lifecycle.restart_daemon", restart)
    srv.handle_daemon_action({"verb": "restart"})
    assert seen["k"] == "session-k"
    assert sent[0] == {"type": "meta_message", "level": "success", "text": "restarted — daemon started (pid 9)"}


# --------------------------------------------------------------------------- #
#  one password: the vault first
# --------------------------------------------------------------------------- #

def _cfg(**accounts):
    return SimpleNamespace(xmpp={"accounts": {k: {"jid": v, "role": "throne"} for k, v in accounts.items()}})


def test_the_vault_answers_before_the_env_and_a_stale_env_is_flagged(monkeypatch):
    """source: live 2026-11-23 (the vault held throne's right password; $XMPP_THRONE_PASSWORD from fabric.env was stale)"""
    monkeypatch.setattr(jh, "password_for", lambda local: "right" if local == "throne" else "")
    got = jh.account_password("throne@home.example", "XMPP_THRONE_PASSWORD",
                              cfg=_cfg(throne="throne@home.example"),
                              environ={"XMPP_THRONE_PASSWORD": "stale"})
    assert got.value == "right" and got.source == "vault" and got.env_differs is True
    assert got.where() == "the vault (xlii:xmpp throne)"
    same = jh.account_password("throne@home.example/res", "XMPP_THRONE_PASSWORD",
                               cfg=_cfg(throne="throne@home.example"),
                               environ={"XMPP_THRONE_PASSWORD": "right"})
    assert same.source == "vault" and same.env_differs is False


def test_a_localpart_on_another_server_never_borrows_the_vault(monkeypatch):
    """source: invariant the vault slot is keyed by localpart, so it answers only for the ledgered account's own JID"""
    monkeypatch.setattr(jh, "password_for", lambda local: "house-secret")
    got = jh.account_password("throne@elsewhere.example", "XMPP_THRONE_PASSWORD",
                              cfg=_cfg(throne="throne@home.example"),
                              environ={"XMPP_THRONE_PASSWORD": "theirs"})
    assert got.value == "theirs" and got.source == "env"
    none = jh.account_password("throne@elsewhere.example", "XMPP_THRONE_PASSWORD",
                               cfg=_cfg(throne="throne@home.example"), environ={})
    assert none.value == "" and none.source == ""
    assert "xlii:xmpp" in none.missing() and "$XMPP_THRONE_PASSWORD" in none.missing()


def test_env_files_are_the_last_place(monkeypatch, tmp_path):
    """source: spec xlii/farm_xmpp.py _password (env, then fabric.env / daemon.env for a scrubbed child)"""
    monkeypatch.setattr(jh, "password_for", lambda local: "")
    fab = tmp_path / "fabric.env"
    fab.write_text("export XMPP_THRONE_PASSWORD='from-file'\n")
    monkeypatch.setattr(dl, "env_file_candidates", lambda: (fab,))
    kw = dict(cfg=_cfg(throne="throne@home.example"), environ={})
    assert jh.account_password("throne@home.example", "XMPP_THRONE_PASSWORD", **kw).value == ""
    got = jh.account_password("throne@home.example", "XMPP_THRONE_PASSWORD", env_files=True, **kw)
    assert got.value == "from-file" and got.source == "env file"
    assert "from-file" not in got.where()


def test_the_farm_room_reads_the_vault_first(monkeypatch):
    """source: invariant the farm room logs in with the same password the daemon does"""
    from xlii import farm_xmpp

    seen = {}

    def account_password(jid, env, **kw):
        seen.update(jid=jid, env=env, **kw)
        return jh.AccountPassword("v", "vault", jid, "throne", env)

    monkeypatch.setattr(jh, "account_password", account_password)
    assert farm_xmpp._password("XMPP_THRONE_PASSWORD", "throne@home.example") == "v"
    assert seen == {"jid": "throne@home.example", "env": "XMPP_THRONE_PASSWORD", "env_files": True}


# --------------------------------------------------------------------------- #
#  a refused login is said, once
# --------------------------------------------------------------------------- #

class _Client:
    def __init__(self) -> None:
        self.loop = SimpleNamespace(call_later=lambda wait, fn: object())
        self.handlers: dict[str, list] = {}

    def add_event_handler(self, name, fn):
        self.handlers.setdefault(name, []).append(fn)

    def fire(self, name, arg=None):
        for fn in self.handlers.get(name, []):
            fn(arg)

    def connect(self):
        pass


def test_a_refused_login_is_said_once_and_names_where_the_password_came_from(caplog):
    """source: live 2026-11-23 (112 redials on a stale throne password, the log never said the password was refused or whose)"""
    client = _Client()
    stay_connected(client, stopping=lambda: False, name="daemon",
                   login="throne@home.example's password from $XMPP_THRONE_PASSWORD")
    with caplog.at_level(logging.ERROR, logger="xlii.xmpp_redial"):
        for _ in range(3):
            client.fire("failed_all_auth")
            client.fire("disconnected", "End of stream")
    refused = [r for r in caplog.records if "refused the login" in r.getMessage()]
    assert len(refused) == 1 and refused[0].levelno == logging.ERROR
    assert "$XMPP_THRONE_PASSWORD" in refused[0].getMessage()
    client.fire("session_start")                        # a good login resets it: the next refusal is said again
    with caplog.at_level(logging.ERROR, logger="xlii.xmpp_redial"):
        client.fire("failed_all_auth")
    assert len([r for r in caplog.records if "refused the login" in r.getMessage()]) == 2
