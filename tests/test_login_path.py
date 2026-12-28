"""xlii/login_path.py — a desktop-started face adopts the login shell's PATH."""

from __future__ import annotations

import subprocess

from xlii import login_path as lp


def _runner(stdout: str = "", *, exc: Exception | None = None, calls: list | None = None):
    def run(argv, **kw):
        if calls is not None:
            calls.append((argv, kw))
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")
    return run


def _fenced(path: str, noise: str = "") -> str:
    return f"{noise}\n{lp._FENCE}{path}{lp._FENCE}\n"


def test_adopt_puts_login_entries_first_and_keeps_extras():
    """source: owner 2026-11-23 "do the path fix first" — a face started from the panel finds the lanes in ~/.local/bin."""
    env = {"SHELL": "/bin/bash", "PATH": "/usr/local/bin:/usr/bin:/bin:/opt/only-here"}
    changed = lp.adopt(env, run=_runner(_fenced("/h/.local/bin:/h/.kimi-code/bin:/usr/bin:/bin")))
    assert changed is True
    assert env["PATH"] == "/h/.local/bin:/h/.kimi-code/bin:/usr/bin:/bin:/usr/local/bin:/opt/only-here"
    assert env[lp.MARK] == "1"


def test_adopt_runs_once_per_process_tree():
    """source: invariant a child of an adopting process inherits the mark and never runs the shell again."""
    calls: list = []
    env = {"SHELL": "/bin/bash", "PATH": "/usr/bin", lp.MARK: "1"}
    assert lp.adopt(env, run=_runner(_fenced("/x"), calls=calls)) is False
    assert calls == []
    assert env["PATH"] == "/usr/bin"


def test_off_turns_it_off():
    """source: invariant XLII_LOGIN_PATH=off leaves PATH alone (the suite sets it to keep the gate tool-blind)."""
    calls: list = []
    env = {"SHELL": "/bin/bash", "PATH": "/usr/bin", lp.MARK: "off"}
    assert lp.adopt(env, run=_runner(_fenced("/x"), calls=calls)) is False
    assert calls == [] and env["PATH"] == "/usr/bin"


def test_chatty_bashrc_output_is_fenced_out():
    """source: property a motd or prompt hook printed by .bashrc never lands in PATH."""
    got = lp.login_path("/bin/zsh", run=_runner(_fenced("/a:/b", noise="Welcome!\nfortune says hi")))
    assert got == "/a:/b"


def test_shell_is_asked_as_interactive_login_with_stdin_closed():
    """source: shape — `$SHELL -l -i -c`, stdin /dev/null, its own session, a timeout."""
    calls: list = []
    lp.login_path("/usr/bin/bash", run=_runner(_fenced("/a"), calls=calls))
    argv, kw = calls[0]
    assert argv[:4] == ["/usr/bin/bash", "-l", "-i", "-c"]
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["start_new_session"] is True
    assert kw["timeout"] > 0


def test_unknown_failing_or_hanging_shell_leaves_path():
    """source: invariant a fish shell, a crash, a hang or no fence leave PATH exactly as it was."""
    for shell, run in [
        ("/usr/bin/fish", _runner(_fenced("/x"))),
        ("/bin/bash", _runner(exc=OSError("no such file"))),
        ("/bin/bash", _runner(exc=subprocess.TimeoutExpired("bash", 4))),
        ("/bin/bash", _runner("just noise, no fence")),
        ("/bin/bash", _runner(_fenced("   "))),
    ]:
        env = {"SHELL": shell, "PATH": "/usr/bin"}
        assert lp.adopt(env, run=run) is False
        assert env["PATH"] == "/usr/bin"


def test_merge_drops_repeats_and_empties():
    """source: property merge keeps first-seen order with no duplicate or empty entries."""
    assert lp.merge("/a::/b:/a", ":/b:/c:") == "/a:/b:/c"


def test_user_shell_falls_back_to_passwd():
    """source: shape — no $SHELL means the passwd entry's shell."""
    assert lp.user_shell({"SHELL": "/bin/zsh"}) == "/bin/zsh"
    assert isinstance(lp.user_shell({}), str)


def test_entry_points_call_adopt():
    """source: owner 2026-11-23 "do the path fix first" — the face command and the box launcher both adopt."""
    import ast
    import inspect

    from xlii import mojo_box
    from xlii.cmds import serve_face

    for fn in (serve_face.cmd_serve_face, mojo_box.launch):
        tree = ast.parse(inspect.getsource(fn).lstrip())
        names = {n.func.id for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        assert "adopt" in names, fn.__qualname__
