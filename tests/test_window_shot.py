"""Face window grab — pick the xlii window, never a terminal in this repo."""

from __future__ import annotations

import xlii.window_shot as ws

PNG_MAGIC = ws.PNG_MAGIC
is_png = ws.is_png
pick_face_id = ws.pick_face_id


def test_pick_face_id_prefers_tauri_class():
    """source: shape"""
    rows = [
        ("0x1", "kitty.kitty", "xlii — xlii-lab"),
        ("0x2", "xlii-desktop.Xlii-desktop", "xlii"),
        ("0x3", "firefox.Firefox", "xlii — Mozilla Firefox"),
    ]
    assert pick_face_id(rows) == "0x2"


def test_pick_face_id_skips_terminals_even_when_titled_xlii():
    """source: shape"""
    rows = [
        ("0x1", "kitty.kitty", "xlii"),
        ("0x2", "gnome-terminal-server.Gnome-terminal", "xlii"),
    ]
    assert pick_face_id(rows) is None


def test_pick_face_id_title_exact_when_class_unknown():
    """source: shape"""
    rows = [
        ("0x9", "unknown.Unknown", "xlii"),
        ("0x8", "unknown.Unknown", "something else"),
    ]
    assert pick_face_id(rows) == "0x9"


def test_is_png_rejects_empty_and_svg(tmp_path):
    """source: spec docs/ARCHITECTURE.md §13 (the face window grab)"""
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    assert is_png(empty) is False
    svg = tmp_path / "blank.svg"
    svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    assert is_png(svg) is False
    png = tmp_path / "ok.png"
    png.write_bytes(PNG_MAGIC + b"\x00" * 40)
    assert is_png(png) is True


def test_grab_face_window_import(tmp_path, monkeypatch):
    """source: shape"""
    dest = tmp_path / "shot.png"
    payload = PNG_MAGIC + b"\x00" * 40

    monkeypatch.setattr(ws.shutil, "which", lambda name: name in {"wmctrl", "import", "xdotool"})
    monkeypatch.setattr(ws, "_wmctrl_rows", lambda: [("0xabc", "xlii-desktop.Xlii-desktop", "xlii")])
    monkeypatch.setattr(ws, "_xdotool_ids", lambda kind, value: [])
    monkeypatch.setattr(ws, "_active_id", lambda: "")

    def fake_run(cmd, timeout=6):
        from types import SimpleNamespace
        if cmd[:2] == ["import", "-silent"]:
            dest.write_bytes(payload)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    monkeypatch.setattr(ws, "_run", fake_run)
    assert ws.grab_face_window(dest) is True
    assert dest.read_bytes()[:8] == PNG_MAGIC


def test_grab_face_window_false_when_no_tools(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setattr(ws.shutil, "which", lambda name: None)
    monkeypatch.setattr(ws, "_wmctrl_rows", lambda: [])
    monkeypatch.setattr(ws, "_xdotool_ids", lambda kind, value: [])
    monkeypatch.setattr(ws, "_active_id", lambda: "")
    assert ws.grab_face_window(tmp_path / "nope.png") is False


def test_the_tray_box_is_not_taken_for_the_face():
    """source: invariant the class token for the face is the face's own app id, not every app under computer.xlii"""
    box = ("0x5", "computer.xlii.MojoBox", "Mojo")          # mojo_box_app.APP_ID, its window's title
    assert pick_face_id([box]) is None
    assert pick_face_id([box, ("0x6", "computer.xlii.desktop", "")]) == "0x6"
