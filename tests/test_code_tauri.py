"""`xlii code --tauri` (tauri-face V3) — launcher pins.

The desktop app itself is Rust (built outside Python CI — desktop/README.md);
these pin only the Python launcher: flag parses, missing binary is a dry rc-1
message, found binary is exec'd from the project root.
"""

from __future__ import annotations

from types import SimpleNamespace

import xlii.cmds.sessions.code as code_mod

_launch_tauri = code_mod._launch_tauri
cmd_code = code_mod.cmd_code


def test_flag_registered():
    """source: spec proposals/done/tauri-shell.md V3 (xlii code --tauri)"""
    import argparse

    from xlii.cmds.sessions.register import register as register_sessions

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    register_sessions(sub)
    args = parser.parse_args(["code", "--tauri"])
    assert args.tauri is True


def test_missing_binary_falls_back_to_live_browser_face(tmp_path, monkeypatch, capsys):
    # _resolve_desktop_exe also checks repo release build + ~/.local/bin — mock
    # that, not only shutil.which, or a local cargo build will exec for real.
    """source: shape"""
    monkeypatch.setattr(code_mod, "_resolve_desktop_exe", lambda: None)
    calls = []
    monkeypatch.setattr(code_mod, "_launch_live_face_browser",
                        lambda root: calls.append(root) or 0)
    rc = _launch_tauri(tmp_path)
    assert rc == 0
    assert calls == [tmp_path.resolve()]
    out = capsys.readouterr().out
    assert "not on PATH" in out
    assert "live browser face" in out.lower() or "live face" in out.lower()


def test_resolve_desktop_prefers_newer_mtime(tmp_path, monkeypatch):
    """source: shape"""
    import os

    stale = tmp_path / "stale-desktop"
    fresh = tmp_path / "fresh-desktop"
    stale.write_bytes(b"old")
    fresh.write_bytes(b"new")
    stale.chmod(0o755)
    fresh.chmod(0o755)
    os.utime(stale, (1, 1_000))
    os.utime(fresh, (1, 2_000))
    monkeypatch.setattr(code_mod, "_desktop_exe_candidates", lambda: [stale, fresh])
    monkeypatch.setattr("shutil.which", lambda _n: None)
    assert code_mod._resolve_desktop_exe() == str(fresh)


def test_resolve_desktop_skips_older_tree_build(tmp_path, monkeypatch):
    """source: shape"""
    import os

    tree = tmp_path / "tree-desktop"
    installed = tmp_path / "installed-desktop"
    tree.write_bytes(b"tree")
    installed.write_bytes(b"install")
    tree.chmod(0o755)
    installed.chmod(0o755)
    os.utime(tree, (1, 1_000))
    os.utime(installed, (1, 9_000))
    monkeypatch.setattr(code_mod, "_desktop_exe_candidates", lambda: [tree, installed])
    monkeypatch.setattr("shutil.which", lambda _n: None)
    assert code_mod._resolve_desktop_exe() == str(installed)


def test_found_binary_execs_from_project_root(tmp_path, monkeypatch):
    """source: shape"""
    import os

    calls = {}
    monkeypatch.setattr(code_mod, "_resolve_desktop_exe",
                        lambda: "/usr/bin/xlii-desktop")
    monkeypatch.setattr(os, "chdir", lambda p: calls.setdefault("cwd", p))
    monkeypatch.setattr(os, "execvp",
                        lambda exe, argv: calls.setdefault("exec", (exe, argv)))
    _launch_tauri(tmp_path)
    assert calls["cwd"] == tmp_path
    assert calls["exec"] == ("/usr/bin/xlii-desktop", ["/usr/bin/xlii-desktop"])


def test_cmd_code_routes_tauri_before_boot(tmp_path, monkeypatch):
    """source: shape
    --tauri never boots a session in this process — the sidecar does."""
    monkeypatch.setattr(code_mod, "_resolve_project_target", lambda t: tmp_path)
    monkeypatch.setattr(code_mod, "_launch_tauri", lambda target, **k: 42)
    booted = []
    monkeypatch.setattr(code_mod, "build_code_session",
                        lambda *a, **k: booted.append(1))
    args = SimpleNamespace(target=None, tauri=True, face_replace=False)
    assert cmd_code(args) == 42
    assert not booted


def _live():
    return SimpleNamespace(pid=4242, port=8123, url="http://127.0.0.1:8123/?token=t")


def test_a_desktop_hosted_face_is_brought_forward_never_opened_in_a_browser(monkeypatch, capsys):
    """source: live 2026-11-22 (the Mojo box's "Open in xlii" resumed the desktop's face in a browser tab; the tab and the window fought over the one connection — WebSocket 1006 until the face wedged)"""
    import webbrowser

    monkeypatch.setattr(code_mod, "_desktop_hosted", lambda pid: True)
    raised = []
    monkeypatch.setattr(code_mod, "_raise_desktop_window", lambda: raised.append(1) or True)
    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(AssertionError("no browser tab")))
    assert code_mod._resume_live_face(_live()) == 0
    assert raised == [1]
    assert "already open — brought its window forward" in capsys.readouterr().out


def test_with_no_window_tool_it_says_where_the_face_is(monkeypatch, capsys):
    """source: invariant a desktop-hosted face is never opened in a browser, even when its window cannot be raised"""
    import webbrowser

    monkeypatch.setattr(code_mod, "_desktop_hosted", lambda pid: True)
    monkeypatch.setattr(code_mod, "_raise_desktop_window", lambda: False)
    monkeypatch.setattr(webbrowser, "open", lambda url: (_ for _ in ()).throw(AssertionError("no browser tab")))
    assert code_mod._resume_live_face(_live()) == 0
    assert "already open in its desktop window — switch to it" in capsys.readouterr().out


def test_a_browser_face_still_resumes_in_the_browser(monkeypatch):
    """source: invariant a face served to a browser (no desktop host) resumes by opening its URL"""
    import webbrowser

    monkeypatch.setattr(code_mod, "_desktop_hosted", lambda pid: False)
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    assert code_mod._resume_live_face(_live()) == 0
    assert opened == ["http://127.0.0.1:8123/?token=t"]


def test_desktop_hosted_reads_the_parent_process(monkeypatch):
    """source: shape"""
    import os

    assert code_mod._desktop_hosted(os.getpid()) is False          # pytest's parent is not xlii-desktop
    assert code_mod._desktop_hosted(999_999_999) is False           # no such process
