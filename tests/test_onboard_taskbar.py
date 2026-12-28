"""Onboarding offers the Mojo box when the desktop face is picked (owner,
2026-12-06: "is any of this mojo-box tray stuff included in the onboarding if
they choose the tauri?" … "yes build that").

One question after the face choice, on a Linux desktop: a yes runs the box's
own install (launcher, hotkey, tray icon at login) and starts the tray icon
now, as nobody's child. Mojo's hand is never switched on here. Fakes only —
nothing is written to the real desktop.
"""

from __future__ import annotations

import os
import sys
import time

import pytest

from xlii import face_door as fd
from xlii import mojo_box as mb
from xlii import onboard_interview as OI



@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdgconfig"))
    for env in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    import xlii.config as C
    from xlii.config import GlobalConfig

    (tmp_path / "cfg").mkdir(exist_ok=True)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "cfg" / "config.json")
    GlobalConfig.load().save()
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    monkeypatch.setattr(OI.shutil, "which", lambda name: None)
    monkeypatch.setattr(OI, "_run_install", lambda argv: (True, ""))
    return GlobalConfig


class _Answers(OI.Runner):
    """Answers by question id (anything else: later); records what was said."""

    def __init__(self, by_id):
        self.by_id, self.said, self.asked = dict(by_id), [], []

    def say(self, lines):
        self.said += lines

    def ask(self, q):
        self.asked.append(q)
        return self.by_id.get(q.id, OI.LATER)


_BRAIN = {"subscriptions": ["none"], "home": "anthropic", "key_anthropic": "sk-ant-CARD-not-a-key"}
_DESK = dict(desktop=True, taskbar=True)
_DONE = ["launcher: /x/applications/xlii-mojo-box.desktop", "tray at login: /x/autostart/xlii-mojo-box-tray.desktop",
         "hotkey <Super>space → the box (MATE keybinding custom0)"]


@pytest.fixture
def installs(monkeypatch):
    """Every call to the box's install, and what it answers."""
    calls = []
    answer = {"out": (True, list(_DONE))}
    monkeypatch.setattr(OI, "_install_taskbar", lambda: (calls.append(1), answer["out"])[1])
    return calls, answer


def _run(cfg, answers, **look):
    r = _Answers({**_BRAIN, **answers})
    ctx = OI.run(r, cfg_load=cfg.load, seen=OI.Look(**look))
    return r, ctx


def test_picking_the_face_asks_once_and_a_yes_puts_mojo_on_the_taskbar(cfg, installs):
    """source: owner 2026-12-06 "is any of this mojo-box tray stuff included in the onboarding if they choose the tauri?" then "yes build that\""""
    calls, _answer = installs
    r, ctx = _run(cfg, {"launch_face": "tauri", "taskbar": "yes"}, **_DESK)
    ids = [q.id for q in r.asked]
    assert ids.index("taskbar") == ids.index("launch_face") + 1                  # right after the face choice
    q = next(q for q in r.asked if q.id == "taskbar")
    assert [v for v, _l in q.options] == ["yes", "no"] and "Super+Space" in q.options[0][1]
    assert calls == [1]
    assert any("Mojo is on your taskbar. Super+Space opens her box" in s for s in r.said)
    assert any("xlii mojo-box --uninstall" in s for s in r.said)
    assert "Mojo on the taskbar: tray icon at login, Super+Space" in ctx.done
    assert (cfg.load().onboard or {}).get("taskbar") is True


def test_a_no_and_a_later_install_nothing(cfg, installs):
    """source: invariant onboarding writes to the desktop only on the owner's yes"""
    calls, _answer = installs
    r, ctx = _run(cfg, {"launch_face": "tauri", "taskbar": "no"}, **_DESK)
    assert calls == [] and (cfg.load().onboard or {}).get("taskbar") is False
    assert any("xlii mojo-box --install --autostart" in s for s in r.said)
    assert not [d for d in ctx.done if "taskbar" in d]
    r, _ctx = _run(cfg, {"launch_face": "tauri"}, **_DESK)                       # "later"
    assert calls == [] and any(q.id == "taskbar" for q in r.asked)


@pytest.mark.parametrize("why,answers,look", [
    ("another way to open xlii was picked", {"launch_face": "tui", "extras": ["none"]}, _DESK),
    ("the plain terminal was picked", {"launch_face": "repl"}, _DESK),
    ("the desktop app is not installed, so the face opens in the browser", {"launch_face": "tauri"},
     dict(desktop=False, taskbar=True)),
    ("no Linux desktop session", {"launch_face": "tauri"}, dict(desktop=True, taskbar=False)),
])
def test_the_question_is_only_for_the_desktop_face_on_a_desktop(cfg, installs, why, answers, look):
    """source: owner 2026-12-06 "…if they choose the tauri?\""""
    calls, _answer = installs
    r, _ctx = _run(cfg, {**answers, "taskbar": "yes"}, **look)
    assert not any(q.id == "taskbar" for q in r.asked), why
    assert calls == []


def test_a_desktop_that_already_has_the_box_is_not_asked_again(cfg, installs, monkeypatch):
    """source: invariant a rerun of onboarding does not re-ask what is already on the machine"""
    calls, _answer = installs
    monkeypatch.setattr(mb, "installed", lambda: True)
    r, _ctx = _run(cfg, {"launch_face": "tauri", "taskbar": "yes"}, **_DESK)
    assert not any(q.id == "taskbar" for q in r.asked) and calls == []


def test_without_gtk_nothing_is_written_and_the_owner_gets_the_line_to_install(cfg, monkeypatch):
    """source: invariant an install that cannot run says what is missing and writes nothing"""
    def no_gtk(**kw):
        raise mb.BoxError("the Mojo box needs GTK 3 for Python (PyGObject) — on Debian/Ubuntu/Pop: "
                          "sudo apt install python3-gi gir1.2-gtk-3.0")

    monkeypatch.setattr(mb, "gtk_python", no_gtk)
    monkeypatch.setattr(mb, "install", lambda **kw: pytest.fail("no install without GTK"))
    monkeypatch.setattr(mb, "start_tray_detached", lambda **kw: pytest.fail("no tray without GTK"))
    r, ctx = _run(cfg, {"launch_face": "tauri", "taskbar": "yes"}, **_DESK)
    assert any("sudo apt install python3-gi" in s for s in r.said)
    assert any("Once that is installed: xlii mojo-box --install --autostart" in s for s in r.said)
    assert "taskbar" not in (cfg.load().onboard or {}) and not [d for d in ctx.done if "taskbar" in d]


def test_the_install_is_the_boxes_own_with_the_tray_at_login_and_the_tray_started_now(cfg, monkeypatch):
    """source: spec proposals/mojo-at-hand.md Q1 (`--install` puts the box where a key and a click reach it; with `autostart` the tray icon at login)"""
    seen = {}
    monkeypatch.setattr(mb, "gtk_python", lambda **kw: "/usr/bin/python3")
    monkeypatch.setattr(mb, "install", lambda **kw: (seen.update(kw), list(_DONE))[1])
    monkeypatch.setattr(mb, "start_tray_detached", lambda **kw: seen.update(started=True))
    ok, lines = OI._install_taskbar()
    assert ok and lines == _DONE
    assert seen == {"autostart": True, "started": True}                          # never xlii itself at login


def test_a_hotkey_the_desktop_cannot_set_is_said_plainly(cfg, installs):
    """source: spec proposals/mojo-at-hand.md Q1 (MATE and GNOME custom keybindings; on other desktops the line to set)"""
    _calls, answer = installs
    answer["out"] = (True, _DONE[:2] + ["hotkey: set <Super>space to run `xlii mojo-box` in your desktop's keyboard "
                                         "settings (Xfce has no hotkey xlii sets for you)"])
    r, ctx = _run(cfg, {"launch_face": "tauri", "taskbar": "yes"}, **_DESK)
    assert any(s.startswith("hotkey: set <Super>space") for s in r.said)
    assert "Mojo on the taskbar: tray icon at login" in ctx.done                 # no hotkey claimed


def test_onboarding_never_turns_mojos_hand_on(cfg, installs):
    """source: invariant a shell for Mojo is the owner's own switch in Config; a tray icon does not carry it"""
    _run(cfg, {"launch_face": "tauri", "taskbar": "yes"}, **_DESK)
    assert cfg.load().mojo_operator_hand is False


def test_the_tray_icon_is_started_as_nobodys_child(monkeypatch, tmp_path):
    """source: invariant the face's door refuses what the open xlii itself started; a box onboarding starts from inside the face must not be the face's child"""
    out = tmp_path / "pids"
    child = ("import os, time; time.sleep(0.4); "
             f"open({str(out)!r}, 'w').write(f'{{os.getpid()}} {{os.getppid()}}')")
    monkeypatch.setattr(mb, "box_argv", lambda tray=False: [sys.executable, "-c", child])
    mb.start_tray_detached()
    for _ in range(100):
        if out.exists() and out.read_text().strip():
            break
        time.sleep(0.05)
    pid, ppid = (int(x) for x in out.read_text().split())
    assert ppid != os.getpid()
    assert not fd.is_descendant(ppid, os.getpid())       # adopted by the session, not by the process that started it


def test_the_tray_start_line_backgrounds_the_box_and_returns(monkeypatch):
    """source: shape"""
    seen = {}
    monkeypatch.setattr(mb, "box_argv", lambda tray=False: ["/usr/bin/python3", "/x/mojo_box_app.py", "--tray"])
    mb.start_tray_detached(popen=lambda argv, **kw: seen.update(argv=argv, kw=kw))
    assert seen["argv"] == ["sh", "-c", '"$@" >/dev/null 2>&1 &', "sh", "/usr/bin/python3", "/x/mojo_box_app.py", "--tray"]
    assert seen["kw"]["start_new_session"] is True


def test_the_launcher_on_disk_is_what_installed_means(cfg, monkeypatch):
    """source: shape"""
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    monkeypatch.setattr(mb, "xlii_executable", lambda: "/usr/local/bin/xlii")
    assert mb.installed() is False
    lines = mb.install(autostart=True, run=lambda *a, **k: pytest.fail("no desktop tool is run here"))
    assert mb.installed() is True and any(ln.startswith("tray at login:") for ln in lines)
    assert any(ln.startswith("hotkey: set <Super>space") for ln in lines)


def test_a_hotkey_reads_as_the_owner_says_it():
    """source: shape"""
    assert mb.hotkey_words() == "Super+Space"
    assert mb.hotkey_words("<Control><Alt>m") == "Control+Alt+M"


def test_the_look_sees_a_linux_desktop_session(monkeypatch, cfg):
    """source: invariant the look states facts: the box needs a Linux desktop session to sit in a tray"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    assert OI.look(cfg.load()).taskbar is True
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert OI.look(cfg.load()).taskbar is False
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(sys, "platform", "darwin")
    assert OI.look(cfg.load()).taskbar is False
