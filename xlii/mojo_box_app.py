"""The Mojo box's window and tray icon — proposals/mojo-at-hand.md Q1.

Run by ``xlii mojo-box`` (``xlii/mojo_box.py``), on whichever Python has GTK 3
(PyGObject). This file imports nothing from xlii, only the standard library
and, inside :func:`run`, ``gi``, so it runs as a script on the system Python
while xlii itself lives in its own venv. The launcher passes what it knows:
the face's door, the ``xlii`` executable, the home desk.

* **Live** (a face holds the door, ``xlii door``): the dot is green, the line
  runs as a turn in that open xlii, with its seats and tools.
* **One-off** (no face): the dot is blue, the line is ``xlii ask --persona
  mojo``, without seats.

``--tray`` keeps an icon in the panel's tray, green or blue the same way, with
**Ask Mojo**, **Show xlii**, **Quit xlii** (while one is open) and **Quit Mojo
box**. One instance: a second launch (the hotkey) opens the box of the running
one.

Q2, the face in the tray: **Show xlii** asks an open face to show its window
through the door (``{"show": true}``, which reaches a window hidden in the
tray), and starts one on the home desk when none is open (``--tray``: its
window's close hides it again; a second click while it boots waits for it
instead of starting another); **Quit xlii** sends
``{"quit": true}``: the face saves and closes, and the dot turns blue.

The operator hand (proposals/mojo-operator-hand.md O0, O2, O3). The box never
answers a prompt: when a command needs the owner's yes the face raises its own
approval window, and the box says one is waiting. A checkbox beside Send
pre-approves project and network commands for that one request (it unchecks
itself after every send). While Mojo works the box shows what is running and a
**Stop** button; Esc and Close hide the box and keep the thread, **Clear**
wipes it. With no face open the box stays one-off; **Wake xlii** starts a face
hidden in the tray and the box turns live.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import threading
from html import escape as _html_escape
from pathlib import Path
from typing import Callable, Iterator, Optional

APP_ID = "computer.xlii.MojoBox"
POLL_S = 4
LIVE_COLOR = "#4ade80"       # green: an open xlii
ONEOFF_COLOR = "#60a5fa"     # blue: one-off
ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
<path d="M12 10h40a8 8 0 0 1 8 8v22a8 8 0 0 1-8 8H28l-12 10v-10h-4a8 8 0 0 1-8-8V18a8 8 0 0 1 8-8z" fill="{color}"/>
<circle cx="22" cy="29" r="4" fill="#0b1410"/><circle cx="32" cy="29" r="4" fill="#0b1410"/><circle cx="42" cy="29" r="4" fill="#0b1410"/>
{daemon}
</svg>"""
# Q3: the daemon's corner dot — lit while it runs, hollow when it is off.
DAEMON_ON = '<circle cx="53" cy="12" r="9" fill="#0b1410"/><circle cx="53" cy="12" r="6" fill="#fbbf24"/>'
DAEMON_OFF = '<circle cx="53" cy="12" r="9" fill="#0b1410"/><circle cx="53" cy="12" r="5" fill="none" stroke="#9ca3af" stroke-width="2.5"/>'


# --------------------------------------------------------------------------- #
#  the pieces with no GTK in them (tests run these)
# --------------------------------------------------------------------------- #

def door_request(path: Optional[str], obj: dict, *, timeout: float = 900.0) -> Iterator[dict]:
    """One request to the face's door; each answer line. OSError when no face."""
    if not path or not os.path.exists(path):
        raise OSError("no xlii face is open")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
        sock.sendall((json.dumps(obj) + "\n").encode("utf-8"))
        buf = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    yield json.loads(line.decode("utf-8"))
    finally:
        sock.close()


def door_state(path: Optional[str]) -> dict:
    """``{"live": True, "project": …}`` when a face holds the door, else ``{"live": False}``."""
    try:
        for out in door_request(path, {"state": True}, timeout=3.0):
            return out if isinstance(out, dict) else {"live": False}
    except (OSError, ValueError):
        pass
    return {"live": False}


def door_say(path: Optional[str], obj: dict, *, timeout: float = 10.0) -> bool:
    """A one-answer request (``show``, ``quit``): True when the face said ok."""
    try:
        for out in door_request(path, obj, timeout=timeout):
            if isinstance(out, dict) and out.get("done"):
                return bool(out.get("ok"))
    except (OSError, ValueError):
        pass
    return False


START_WAIT_S = 60.0      # a face the box started gets this long to open its door


def show_or_start(door: Optional[str], *, started_at: float, now: float,
                  say: Optional[Callable[[Optional[str], dict], bool]] = None,
                  sleep: Optional[Callable[[float], None]] = None,
                  clock: Optional[Callable[[], float]] = None) -> str:
    """Show xlii's decision: ``shown`` (the open face is in front),
    ``waited`` (a face the box just started opened its door and was shown),
    ``slow`` (that face never opened its door in time — nothing started again),
    or ``start`` (no face, none coming: start one). Two clicks while a face
    boots start one face, never two (live 2026-11-23: the second was refused,
    "face already running", and left a dead window)."""
    import time as _time

    say = say or door_say
    sleep = sleep or _time.sleep
    clock = clock or _time.monotonic
    if say(door, {"show": True}):
        return "shown"
    if started_at and now - started_at < START_WAIT_S:
        deadline = started_at + START_WAIT_S
        while clock() < deadline:
            sleep(1.0)
            if say(door, {"show": True}):
                return "waited"
        return "slow"
    return "start"


def mode_line(st: dict) -> tuple[str, str]:
    """(dot color, the line under the title) for a door state."""
    if st.get("live"):
        where = st.get("project") or "xlii"
        tail = " · DARK" if st.get("dark") else (" · working" if st.get("busy") else "")
        return LIVE_COLOR, f"live · your open xlii ({where}){tail}"
    return ONEOFF_COLOR, "one-off · no seats — open xlii to hand work to them"


def to_markup(text: str) -> str:
    """A little Markdown → Pango markup: **bold**, `code`, bullets, headings."""
    out = []
    for raw in (text or "").strip().splitlines():
        line = _html_escape(raw, quote=False)
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        line = re.sub(r"`([^`]+)`", r"<tt>\1</tt>", line)
        m = re.match(r"^(\s*)[-*] (.*)$", line)
        if m:
            line = f"{m.group(1)}• {m.group(2)}"
        m = re.match(r"^#{1,6} (.*)$", line)
        if m:
            line = f"<b>{m.group(1)}</b>"
        out.append(line)
    return "\n".join(out)


def ask_one_off(xlii: str, line: str, *, err_log: str) -> tuple[bool, str]:
    """``xlii ask --persona mojo`` — the one-off turn, no seats."""
    with open(err_log, "w") as err:
        res = subprocess.run([xlii, "ask", "--persona", "mojo", "--no-sync", line],
                             stdout=subprocess.PIPE, stderr=err, text=True, timeout=900)
    out = (res.stdout or "").strip()
    if res.returncode == 0 and out:
        return True, out
    why = ""
    try:
        lines = [x for x in Path(err_log).read_text().splitlines() if "rror" in x]
        why = lines[-1][:300] if lines else ""
    except OSError:
        pass
    return False, why or f"exit {res.returncode} — see {err_log}"


PRE_APPROVE_LABEL = "run project and network commands for this request without asking"
ACTIVITY_CHARS = 60          # the widest the activity line asks the box to be


def ask_request(line: str, *, pre_approve: bool = False) -> dict:
    """The door request for one line; the checkbox rides it as a hint the
    face honours for that one turn, the two lower tiers only."""
    req: dict = {"ask": line}
    if pre_approve:
        req["pre_approve"] = True
    return req


def ask_live(door: str, line: str, on_line: Callable[[dict], None], *,
             pre_approve: bool = False) -> tuple[bool, str]:
    """The line through the door: a turn in the open xlii. ``on_line`` sees
    ``queued`` / ``working`` and what the turn is doing as it comes."""
    last = {"ok": False, "text": "the face said nothing"}
    for out in door_request(door, ask_request(line, pre_approve=pre_approve)):
        on_line(out)
        if out.get("done"):
            last = out
    return bool(last.get("ok")), str(last.get("text") or "")


def progress(out: dict) -> Optional[dict]:
    """What one line of the ask stream means for the box, or None:
    ``{"text": the activity line, "waiting": a prompt is open, "note": a line
    for the thread}``. The box only shows a waiting prompt — the face's own
    window answers it."""
    if out.get("queued"):
        return {"text": "xlii is working — your line waits…"}
    if out.get("working"):
        got: dict = {"text": "Mojo is thinking…"}
        notes = [str(out[k]) for k in ("pre_approved", "note") if out.get(k)]
        if notes:
            got["note"] = " · ".join(notes)
        return got
    w = out.get("confirm_waiting")
    if isinstance(w, dict):
        what = " ".join(x for x in (str(w.get("intent") or ""), str(w.get("command") or "")) if x)
        where = str(w.get("where") or "xlii")
        return {"text": f"Waiting for your approval in {where}" + (f" — {what}" if what else ""),
                "waiting": True, "card": bool(w.get("card"))}
    if "confirm_closed" in out:
        return {"text": "Mojo is working…", "waiting": False}
    t = out.get("tool_start")
    if isinstance(t, dict):
        name, preview = str(t.get("name") or "a tool"), str(t.get("preview") or "")
        return {"text": f"Running: {preview}" if name == "bash" and preview
                else f"Running: {name}" + (f" {preview}" if preview else "")}
    s = out.get("shell_ran")
    if isinstance(s, dict):
        code = s.get("exit_code")
        tail = "" if code in (None, 0) else f" (exit {code})"
        return {"text": f"Ran: {s.get('command') or ''}{tail}"}
    return None


def door_cancel(door: Optional[str]) -> bool:
    """The Stop button: the face stops the box's turn and denies its prompts."""
    return door_say(door, {"cancel": True}, timeout=10.0)


def wake_argv(xlii: str, desk: str) -> list[str]:
    """Wake xlii: a face on the home desk, started hidden in the tray."""
    return [xlii, "code", desk, "--tauri", "--hidden"]


def wait_for_door(door: Optional[str], *, timeout: float = 60.0,
                  state: Optional[Callable[[Optional[str]], dict]] = None,
                  sleep: Optional[Callable[[float], None]] = None,
                  clock: Optional[Callable[[], float]] = None) -> dict:
    """The door's state once a face holds it, or ``{"live": False}`` when
    none opened it in *timeout* seconds."""
    import time as _time

    state = state or door_state
    sleep = sleep or _time.sleep
    clock = clock or _time.monotonic
    deadline = clock() + timeout
    while True:
        st = state(door)
        if st.get("live"):
            return st
        if clock() >= deadline:
            return {"live": False}
        sleep(1.0)


def icon_files(cache: Path) -> dict[str, str]:
    """The tray icons, written once: green live / blue one-off, each with the
    daemon's corner dot hollow (``live``, ``oneoff``) or lit (``live-daemon``,
    ``oneoff-daemon``)."""
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for mode, color in (("live", LIVE_COLOR), ("oneoff", ONEOFF_COLOR)):
        for suffix, dot in (("", DAEMON_OFF), ("-daemon", DAEMON_ON)):
            name = mode + suffix
            p = cache / f"xlii-mojo-{name}.svg"
            body = ICON_SVG.format(color=color, daemon=dot)
            if not p.exists() or p.read_text() != body:
                p.write_text(body)
            out[name] = str(p)
    return out


def icon_name(st: dict, daemon: dict) -> str:
    return ("live" if st.get("live") else "oneoff") + ("-daemon" if daemon.get("running") else "")


# --------------------------------------------------------------------------- #
#  Q3: the daemon (the XMPP mouth your phone talks to)
# --------------------------------------------------------------------------- #

def daemon_state(pidfile: str, log: str) -> dict:
    """``{"running", "pid", "xmpp"}`` from the daemon's pidfile and log tail —
    the same reading as ``xlii.daemon_lifecycle`` (is_running /
    daemon_xmpp_status), without importing xlii."""
    pid = None
    try:
        pid = int(Path(pidfile).read_text().strip().split()[0])
    except (OSError, ValueError, IndexError):
        pid = None
    running = False
    if pid and pid > 0:
        try:
            os.kill(pid, 0)
            running = True
        except PermissionError:
            running = True
        except OSError:
            running = False
    if not running:
        return {"running": False, "pid": None, "xmpp": "stopped"}
    tail = ""
    try:
        with open(log, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4000))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        tail = ""
    xmpp = "unknown"
    if "xmpp online:" in tail and tail.rfind("xmpp online:") > tail.rfind("Authentication failed"):
        xmpp = "online"
    elif "Authentication failed" in tail or "not-authorized" in tail:
        xmpp = "auth_failed"
    elif "disconnected unexpectedly" in tail:
        xmpp = "connecting"
    return {"running": True, "pid": pid, "xmpp": xmpp}


def daemon_line(d: dict) -> str:
    if not d.get("running"):
        return "daemon off"
    return {"online": "daemon on · xmpp connected", "auth_failed": "daemon on · xmpp login failed",
            "connecting": "daemon on · xmpp reconnecting"}.get(str(d.get("xmpp")), "daemon on")


def _cli_json(xlii: str, argv: list[str], *, stdin: str = "", timeout: float = 60.0) -> dict:
    try:
        res = subprocess.run([xlii, *argv, "--json"], input=stdin, capture_output=True,
                             text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "text": str(e)}
    for line in reversed((res.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    err = (res.stderr or "").strip().splitlines()
    return {"ok": False, "text": err[-1][:300] if err else f"exit {res.returncode}"}


def daemon_start(door: Optional[str], xlii: str, *, ask_key: Callable[[str], Optional[str]],
                 request: Optional[Callable[[Optional[str], dict], Iterator[dict]]] = None,
                 cli: Optional[Callable[..., dict]] = None, verb: str = "start") -> dict:
    """Start the daemon (owner 2026-11-23: "do both"): through the open face
    first — its ``/admin unlock`` key, so the box never holds the secret —
    else ``xlii daemon start``; when either says the keyed launch has no key,
    ``ask_key`` (the password box) gets one, and it goes to ``xlii daemon start
    --key-stdin`` on stdin, never argv, never stored. ``ask_key`` returning
    None (Cancel) ends it. ``verb="restart"`` walks the same path with
    ``restart``: the old daemon stops only once the new one may start."""
    request = request or door_request
    cli = cli or _cli_json
    out: dict = {}
    try:
        for line in request(door, {"daemon": verb}):
            if isinstance(line, dict) and line.get("done"):
                out = line
                break
    except (OSError, ValueError):
        out = {}
    if not out:
        out = cli(xlii, ["daemon", verb])
    if out.get("ok") or not out.get("needs_key"):
        return out
    why = f"xlii is not unlocked — the daemon needs your admin secret to {verb}"
    while True:
        key = ask_key(why)
        if key is None:
            return {"ok": False, "text": "not started"}
        out = cli(xlii, ["daemon", verb, "--key-stdin"], stdin=key + "\n")
        key = ""
        if out.get("ok") or not out.get("needs_key"):
            return out
        why = "that secret did not match — try again"


def daemon_restart(door: Optional[str], xlii: str, *, ask_key: Callable[[str], Optional[str]],
                   request: Optional[Callable[[Optional[str], dict], Iterator[dict]]] = None,
                   cli: Optional[Callable[..., dict]] = None) -> dict:
    """Restart: the old daemon exits and a new one reads today's password and env."""
    return daemon_start(door, xlii, ask_key=ask_key, request=request, cli=cli, verb="restart")


def daemon_stop(xlii: str, *, cli: Optional[Callable[..., dict]] = None) -> dict:
    return (cli or _cli_json)(xlii, ["daemon", "stop"])


CSS = """
window.mojo { background-color: transparent; }
.card { background-color: #17181d; border: 1px solid #2c2e36; border-radius: 14px;
        padding: 14px 16px 12px 16px; }
.title { color: #e8e6e3; font-weight: 700; font-size: 15px; }
.subtitle { color: #7d8090; font-size: 11px; }
.dot { font-size: 15px; }
entry.ask { background-color: #22242b; color: #e8e6e3; border: 1px solid #343743;
            border-radius: 10px; padding: 8px 12px; font-size: 14px; box-shadow: none; }
entry.ask:focus { border-color: #4ade80; }
.you { color: #a9acbb; background-color: #1f2128; border-radius: 10px; padding: 6px 10px; font-size: 13px; }
.mojo-reply { color: #e8e6e3; background-color: #1c2a22; border-left: 3px solid #4ade80;
              border-radius: 10px; padding: 8px 12px; font-size: 13.5px; }
.mojo-reply.oneoff { background-color: #1b2333; border-left-color: #60a5fa; }
.err { color: #f87171; font-size: 12.5px; }
.thinking { color: #7d8090; font-size: 12px; }
button.flat-btn { background-image: none; background-color: #22242b; color: #c9cbd6;
                  border: 1px solid #343743; border-radius: 8px; padding: 4px 12px; box-shadow: none; }
button.flat-btn:hover { background-color: #2a2d36; }
button.go { background-image: none; background-color: #4ade80; color: #0b1410; border: none;
            border-radius: 10px; padding: 6px 14px; font-weight: 700; box-shadow: none; }
button.go:hover { background-color: #6ee7a0; }
button.go:disabled { background-color: #2a3a30; color: #5b6b60; }
button.stop { background-image: none; background-color: #3a2326; color: #fca5a5; border: 1px solid #5b2d32;
              border-radius: 8px; padding: 2px 12px; box-shadow: none; }
button.stop:hover { background-color: #4a2a2e; }
checkbutton.pre { color: #7d8090; font-size: 11.5px; }
checkbutton.pre:checked { color: #c9cbd6; }
.note { color: #7d8090; font-size: 11.5px; }
.waiting { color: #fbbf24; font-size: 12px; }
scrolledwindow, viewport { background-color: transparent; border: none; }
"""


# --------------------------------------------------------------------------- #
#  the window and the tray (GTK)
# --------------------------------------------------------------------------- #

def run(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="xlii mojo-box")
    ap.add_argument("--door", default="")
    ap.add_argument("--xlii", default="xlii")
    ap.add_argument("--desk", default="")
    ap.add_argument("--cache", default=os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.join(os.environ.get("HOME") or "/tmp", ".cache"), "xlii"))
    ap.add_argument("--tray", action="store_true")
    ap.add_argument("--daemon-pid", default="", dest="daemon_pid")
    ap.add_argument("--daemon-log", default="", dest="daemon_log")
    args = ap.parse_args(argv)

    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango

    err_log = os.path.join(args.cache, "mojo-box.err")
    os.makedirs(args.cache, exist_ok=True)

    class Box(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Mojo")
            self.app = app
            self.get_style_context().add_class("mojo")
            self.set_decorated(False)
            self.set_keep_above(True)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_default_size(580, -1)
            self.set_resizable(False)
            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)
            self.set_app_paintable(True)
            self.busy = False

            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            card.get_style_context().add_class("card")
            self.add(card)
            head_ev = Gtk.EventBox()
            head_ev.connect("button-press-event", self._drag)
            head = Gtk.Box(spacing=8)
            self.dot = Gtk.Label()
            self.dot.get_style_context().add_class("dot")
            title = Gtk.Label(label="Mojo")
            title.get_style_context().add_class("title")
            self.sub = Gtk.Label()
            self.sub.get_style_context().add_class("subtitle")
            self.sub.set_ellipsize(Pango.EllipsizeMode.END)
            for w in (self.dot, title):
                head.pack_start(w, False, False, 0)
            head.pack_start(self.sub, False, False, 4)
            head_ev.add(head)
            card.pack_start(head_ev, False, False, 0)

            self.thread = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.scroll = Gtk.ScrolledWindow()
            self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.scroll.set_propagate_natural_height(True)
            self.scroll.set_max_content_height(440)
            self.scroll.add(self.thread)
            self.scroll.set_no_show_all(True)
            card.pack_start(self.scroll, True, True, 0)

            self.think = Gtk.Box(spacing=8)
            self.spinner = Gtk.Spinner()
            self.think_lbl = Gtk.Label(label="Mojo is thinking…")
            self.think_lbl.get_style_context().add_class("thinking")
            self.think_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            # An ellipsized label still ASKS for its whole text's width, and a
            # window that cannot be resized takes the width its children ask
            # for: one long command made the box as wide as the screen (live
            # 2026-12-06). The cap is what it asks for; the tooltip has the rest.
            self.think_lbl.set_max_width_chars(ACTIVITY_CHARS)
            self.think_lbl.set_xalign(0)
            self.stop_btn = Gtk.Button(label="Stop")
            self.stop_btn.get_style_context().add_class("stop")
            self.stop_btn.connect("clicked", self._stop)
            self.stop_btn.set_no_show_all(True)
            self.think.pack_start(self.spinner, False, False, 0)
            self.think.pack_start(self.think_lbl, True, True, 0)
            self.think.pack_end(self.stop_btn, False, False, 0)
            self.think.set_no_show_all(True)
            card.pack_start(self.think, False, False, 0)

            row = Gtk.Box(spacing=8)
            self.entry = Gtk.Entry()
            self.entry.get_style_context().add_class("ask")
            self.entry.set_placeholder_text("Ask Mojo…")
            self.entry.connect("activate", self._send)
            self.go = Gtk.Button(label="Send")
            self.go.get_style_context().add_class("go")
            self.go.connect("clicked", self._send)
            row.pack_start(self.entry, True, True, 0)
            row.pack_start(self.go, False, False, 0)
            card.pack_start(row, False, False, 0)

            # O0: the one-request pre-approval — checked by hand before Send,
            # unchecked again after every send; live mode only.
            self.pre = Gtk.CheckButton(label=PRE_APPROVE_LABEL)
            self.pre.get_style_context().add_class("pre")
            self.pre.set_no_show_all(True)
            card.pack_start(self.pre, False, False, 0)

            self.actions = Gtk.Box(spacing=8)
            open_btn = Gtk.Button(label="Open in xlii")
            open_btn.get_style_context().add_class("flat-btn")
            open_btn.connect("clicked", lambda *_: (self.app.show_xlii(), self.hide()))
            close_btn = Gtk.Button(label="Close")
            close_btn.get_style_context().add_class("flat-btn")
            close_btn.connect("clicked", lambda *_: self.hide())
            clear_btn = Gtk.Button(label="Clear")
            clear_btn.get_style_context().add_class("flat-btn")
            clear_btn.connect("clicked", self._clear)
            # O3: no face open — the box stays one-off until the owner asks for one
            self.wake_btn = Gtk.Button(label="Wake xlii")
            self.wake_btn.get_style_context().add_class("flat-btn")
            self.wake_btn.connect("clicked", self._wake)
            self.wake_btn.set_no_show_all(True)
            self.actions.pack_start(self.wake_btn, False, False, 0)
            self.actions.pack_end(close_btn, False, False, 0)
            self.actions.pack_end(open_btn, False, False, 0)
            self.actions.pack_end(clear_btn, False, False, 0)
            card.pack_start(self.actions, False, False, 0)

            self.connect("key-press-event", self._keys)
            # Esc, Close and the window manager's close hide the box: the
            # thread is still there at the next hotkey press (O2).
            self.connect("delete-event", lambda *_: (self.hide(), True)[1])
            self.show_all()
            self.paint_mode(app.state)
            self.entry.grab_focus()

        @staticmethod
        def _reveal(w):
            w.set_no_show_all(False)        # show_all() skips a no_show_all widget
            w.show_all()

        def paint_mode(self, st):
            color, text = mode_line(st)
            self.dot.set_markup(f'<span foreground="{color}">●</span>')
            self.sub.set_text(text + " · Enter to send · Esc to hide")
            live = bool(st.get("live"))
            self.pre.set_visible(live)
            if not live:
                self.pre.set_active(False)
            self.wake_btn.set_visible(not live)

        def _drag(self, _w, ev):
            if ev.button == 1:
                self.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time)
            return True

        def _keys(self, _w, ev):
            if ev.keyval == Gdk.KEY_Escape:
                self.hide()
                return True
            return False

        def _clear(self, *_):
            for child in self.thread.get_children():
                self.thread.remove(child)
            self.scroll.hide()
            self.entry.set_placeholder_text("Ask Mojo…")
            self.entry.grab_focus()

        def _stop(self, *_):
            self.stop_btn.set_sensitive(False)
            self.think_lbl.set_text("Stopping…")
            threading.Thread(target=door_cancel, args=(args.door,), daemon=True).start()

        def _wake(self, *_):
            if self.busy:
                return
            self.wake_btn.set_sensitive(False)
            self.wake_btn.set_label("Waking xlii…")
            self.app.wake_xlii(self._woke)

        def _woke(self, st):
            self.wake_btn.set_sensitive(True)
            self.wake_btn.set_label("Wake xlii")
            if not st.get("live"):
                self._bubble("xlii did not open its door in a minute — try Show xlii from the tray", "err")
            return False

        def _note(self, text):
            self._bubble(text, "note")
            return False

        def _bubble(self, text, cls, markup=False, extra=""):
            lbl = Gtk.Label()
            lbl.set_markup(text) if markup else lbl.set_text(text)
            lbl.set_line_wrap(True)
            lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            lbl.set_xalign(0)
            lbl.set_selectable(True)
            lbl.set_max_width_chars(70)
            lbl.get_style_context().add_class(cls)
            if extra:
                lbl.get_style_context().add_class(extra)
            self.thread.pack_start(lbl, False, False, 0)
            self._reveal(self.scroll)
            GLib.idle_add(self._to_bottom)

        def _to_bottom(self):
            adj = self.scroll.get_vadjustment()
            adj.set_value(adj.get_upper())
            return False

        def _set_busy(self, busy, text="Mojo is thinking…", stop=False, waiting=False):
            self.busy = busy
            self.entry.set_sensitive(not busy)
            self.go.set_sensitive(not busy)
            self.pre.set_sensitive(not busy)
            self.think_lbl.set_text(text)
            self.think_lbl.set_tooltip_text(text)
            ctx = self.think_lbl.get_style_context()
            (ctx.add_class if waiting else ctx.remove_class)("waiting")
            if busy:
                self._reveal(self.think)
                self.stop_btn.set_visible(stop)        # live turns only: the door stops them
                self.stop_btn.set_sensitive(True)
                self.spinner.start()
            else:
                self.spinner.stop()
                self.think.hide()
                self.entry.grab_focus()
            return False

        def _send(self, *_):
            line = self.entry.get_text().strip()
            if not line or self.busy:
                return
            pre = bool(self.pre.get_active())
            self.pre.set_active(False)                 # one request: unchecked after every send
            self.entry.set_text("")
            self.entry.set_placeholder_text("Reply to Mojo…")
            self._bubble(line, "you")
            self._set_busy(True)
            threading.Thread(target=self._ask, args=(line, pre), daemon=True).start()

        def _ask(self, line, pre=False):
            st = door_state(args.door)
            GLib.idle_add(self.app.set_state, st)
            try:
                if st.get("live"):
                    def _progress(out):
                        got = progress(out)
                        if got is None:
                            return
                        if got.get("note"):
                            GLib.idle_add(self._note, got["note"])
                        GLib.idle_add(self._set_busy, True, got["text"], True, bool(got.get("waiting")))
                    ok, text = ask_live(args.door, line, _progress, pre_approve=pre)
                    live = True
                else:
                    ok, text = ask_one_off(args.xlii, line, err_log=err_log)
                    live = False
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                ok, text, live = False, str(e), False
            GLib.idle_add(self._answered, ok, text, live)

        def _answered(self, ok, text, live):
            if ok:
                self._bubble(to_markup(text), "mojo-reply", markup=True, extra="" if live else "oneoff")
            else:
                self._bubble(f"Mojo couldn't answer: {text}", "err")
            self._set_busy(False)
            return False

    class App(Gtk.Application):
        def __init__(self):
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.win = None
            self.state = {"live": False}
            self.indicator = None
            self.icons = {}
            self.resident = False
            self.quit_item = None
            self.started_at = 0.0                        # when the box last started a face
            self.wake_hidden = False                     # Wake xlii: the next face starts hidden
            self.daemon = {"running": False}
            self.daemon_item = None
            self.restart_item = None
            self._show_lock = threading.Lock()

        def do_startup(self):
            Gtk.Application.do_startup(self)
            prov = Gtk.CssProvider()
            prov.load_from_data(CSS.encode())
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.state = door_state(args.door)

        def do_command_line(self, cmd):
            argv = cmd.get_arguments()[1:]
            if "--tray" in argv and not self.resident:
                self.start_tray()
            else:
                self.open_box()
            return 0

        def open_box(self):
            if self.win is None:
                self.win = Box(self)
                self.win.connect("destroy", lambda *_: setattr(self, "win", None))
            self.win.show()                              # hidden by Esc: the thread is still on it
            self.win.present()
            self.win.entry.grab_focus()

        def wake_xlii(self, done):
            """O3: start a face hidden in the tray, wait for its door, turn live."""
            import time

            def _go():
                st = door_state(args.door)
                if not st.get("live"):
                    with self._show_lock:
                        if not (self.started_at and time.monotonic() - self.started_at < START_WAIT_S):
                            self.started_at = time.monotonic()
                            self.wake_hidden = True
                            try:
                                self._start_face()
                            finally:
                                self.wake_hidden = False
                    st = wait_for_door(args.door, timeout=START_WAIT_S)
                GLib.idle_add(self.set_state, st)
                GLib.idle_add(done, st)
            threading.Thread(target=_go, daemon=True).start()

        def show_xlii(self):
            self.hold()                                  # the box may close first: finish this
            threading.Thread(target=self._show_xlii, daemon=True).start()

        def _show_xlii(self):
            import time

            try:
                with self._show_lock:                    # a second click waits for the first
                    what = show_or_start(args.door, started_at=self.started_at, now=time.monotonic())
                    if what == "start":
                        self.started_at = time.monotonic()
                        self._start_face()
            finally:
                GLib.idle_add(self.release)

        def _start_face(self):
            desk = args.desk or os.getcwd()
            try:
                with open(err_log + ".open", "w") as err:      # the child keeps its own copy of the fd
                    # --tray: its window's close hides it here instead of quitting;
                    # Wake xlii (self.wake_hidden) starts it hidden: the tray is its only sign
                    argv = [args.xlii, "code", desk, "--tauri", "--tray"]
                    if self.wake_hidden:
                        argv = wake_argv(args.xlii, desk)
                    proc = subprocess.Popen(argv,
                                            cwd=desk if os.path.isdir(desk) else None,
                                            start_new_session=True, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=err)
                threading.Thread(target=proc.wait, daemon=True).start()   # reaped, never a zombie
            except OSError:
                self.started_at = 0.0

        def set_state(self, st):
            changed = bool(st.get("live")) != bool(self.state.get("live")) or st.get("project") != self.state.get("project")
            self.state = st
            if self.win is not None:
                self.win.paint_mode(st)
            if changed:
                self.paint_icon()
            return False

        # -- the tray -------------------------------------------------------
        def start_tray(self):
            self.resident = True
            self.hold()                                  # stays when the box closes
            self.icons = icon_files(Path(args.cache))
            menu = Gtk.Menu()
            for label, fn in (("Ask Mojo", self.open_box), ("Show xlii", self.show_xlii),
                              ("Quit xlii", self.quit_xlii), (None, None),
                              ("Start daemon", self.toggle_daemon),
                              ("Restart daemon", self.restart_daemon), (None, None),
                              ("Quit Mojo box", self.quit_tray)):
                if label is None:
                    menu.append(Gtk.SeparatorMenuItem())
                    continue
                item = Gtk.MenuItem(label=label)
                item.connect("activate", lambda _i, f=fn: f())
                menu.append(item)
                if fn == self.quit_xlii:
                    self.quit_item = item
                if fn == self.toggle_daemon:
                    self.daemon_item = item
                if fn == self.restart_daemon:
                    self.restart_item = item
            menu.show_all()
            try:
                gi.require_version("AyatanaAppIndicator3", "0.1")
                from gi.repository import AyatanaAppIndicator3 as AI
            except (ValueError, ImportError):
                AI = None
            if AI is not None:
                ind = AI.Indicator.new("xlii-mojo", self.icons["oneoff"],
                                       AI.IndicatorCategory.APPLICATION_STATUS)
                ind.set_status(AI.IndicatorStatus.ACTIVE)
                ind.set_menu(menu)
                ind.set_secondary_activate_target(menu.get_children()[0])
                self.indicator = ("ayatana", ind)
            else:
                icon = Gtk.StatusIcon()
                icon.connect("activate", lambda *_: self.open_box())
                icon.connect("popup-menu", lambda i, b, t: menu.popup(None, None, Gtk.StatusIcon.position_menu, i, b, t))
                self.indicator = ("statusicon", icon)
            self.paint_icon()
            threading.Thread(target=self._poll, daemon=True).start()

        def paint_icon(self):
            if not self.indicator:
                return
            kind, ind = self.indicator
            live = bool(self.state.get("live"))
            if self.quit_item is not None:
                self.quit_item.set_visible(live)
            if self.daemon_item is not None:
                on = bool(self.daemon.get("running"))
                self.daemon_item.set_label(f"Stop daemon ({daemon_line(self.daemon)})" if on else "Start daemon")
            if self.restart_item is not None:
                self.restart_item.set_visible(bool(self.daemon.get("running")))
            path = self.icons[icon_name(self.state, self.daemon)]
            tip = mode_line(self.state)[1] + " · " + daemon_line(self.daemon)
            if kind == "ayatana":
                ind.set_icon_full(path, tip)
                ind.set_title(f"Mojo — {tip}")
            else:
                ind.set_from_file(path)
                ind.set_tooltip_text(f"Mojo — {tip}")

        def _poll(self):
            import time

            while self.resident:
                GLib.idle_add(self.set_state, door_state(args.door))
                if args.daemon_pid:
                    GLib.idle_add(self.set_daemon, daemon_state(args.daemon_pid, args.daemon_log))
                time.sleep(POLL_S)

        def set_daemon(self, d):
            changed = (bool(d.get("running")), d.get("xmpp")) != (bool(self.daemon.get("running")), self.daemon.get("xmpp"))
            self.daemon = d
            if changed:
                self.paint_icon()
            return False

        # -- Q3: the daemon --------------------------------------------------
        def toggle_daemon(self):
            if self.daemon.get("running"):
                threading.Thread(target=self._daemon_done, args=(lambda: daemon_stop(args.xlii),),
                                 daemon=True).start()
            else:
                threading.Thread(target=self._daemon_done, args=(lambda: daemon_start(
                    args.door, args.xlii, ask_key=self._ask_key_blocking),), daemon=True).start()

        def restart_daemon(self):
            threading.Thread(target=self._daemon_done, args=(lambda: daemon_restart(
                args.door, args.xlii, ask_key=self._ask_key_blocking),), daemon=True).start()

        def _daemon_done(self, fn):
            out = fn()
            if args.daemon_pid:
                GLib.idle_add(self.set_daemon, daemon_state(args.daemon_pid, args.daemon_log))
            if not out.get("ok") and out.get("text") != "not started":
                GLib.idle_add(self._tell, "Mojo — the daemon", str(out.get("text") or "it did not answer"))

        def _tell(self, title, text):
            dlg = Gtk.MessageDialog(message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK,
                                    text=title)
            dlg.format_secondary_text(text[:600])
            dlg.set_keep_above(True)
            dlg.run()
            dlg.destroy()
            return False

        def _ask_key_blocking(self, why):
            """From the worker thread: the password box on the GTK thread, its answer back."""
            box = {"done": threading.Event(), "key": None}

            def _ask():
                dlg = Gtk.Dialog(title="Start the daemon", flags=Gtk.DialogFlags.MODAL)
                dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Start", Gtk.ResponseType.OK)
                dlg.set_default_response(Gtk.ResponseType.OK)
                dlg.set_keep_above(True)
                area = dlg.get_content_area()
                area.set_spacing(8)
                area.set_border_width(12)
                area.add(Gtk.Label(label=why, xalign=0))
                entry = Gtk.Entry(visibility=False, activates_default=True,
                                  placeholder_text="admin secret")
                entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
                area.add(entry)
                area.add(Gtk.Label(label="Used once to start it; never saved.", xalign=0))
                dlg.show_all()
                if dlg.run() == Gtk.ResponseType.OK and entry.get_text():
                    box["key"] = entry.get_text()
                entry.set_text("")
                dlg.destroy()
                box["done"].set()
                return False

            GLib.idle_add(_ask)
            box["done"].wait()
            key, box["key"] = box["key"], None
            return key

        def quit_xlii(self):
            def _go():
                if door_say(args.door, {"quit": True}):
                    GLib.idle_add(self.set_state, {"live": False})
            threading.Thread(target=_go, daemon=True).start()

        def quit_tray(self):
            self.resident = False
            self.release()
            if self.win is not None:
                self.win.destroy()
            self.quit()

    app = App()
    return app.run(["mojo-box"] + (["--tray"] if args.tray else []))


if __name__ == "__main__":
    raise SystemExit(run())
