"""The face's approval card — proposals/mojo-operator-hand.md O0.

A small always-on-top window the FACE starts and owns: the face runs this
file on a Python that has GTK 3 (as ``xlii mojo-box`` does for the box) and
talks to it over the pipes of that one child — its stdin and stdout, which no
other program holds. Nothing here opens a socket, and nothing reaches it
through ``face.sock``: the yes is a click in this window, read by the face
from its own child.

One JSON object per line, each way.

In (from the face):

* ``{"show": {"id", "intent", "command", "reason", "prompt"}}`` — a gate is
  waiting; the window comes up with it (a second one waits its turn)
* ``{"close": "<id>"}`` — that gate was answered elsewhere, denied or timed
  out; it leaves the window
* ``{"quit": true}`` — or the pipe closing — ends the process

Out (to the face):

* ``{"ready": true}`` once the window exists (hidden)
* ``{"answer": {"id": "<id>", "approve": true|false}}``
* ``{"open": true}`` — Open xlii was pressed (the face shows its window; the
  gate stays pending and is answered there)

This file imports nothing from xlii, only the standard library and, inside
:func:`run`, ``gi``.
"""

from __future__ import annotations

import json
import sys
import threading
from typing import Optional

TIERS = {
    "modifies-project": ("changes files", "#60a5fa"),
    "network": ("network", "#fbbf24"),
    "modifies-system": ("changes this machine", "#f97316"),
    "irreversible": ("cannot be undone", "#f87171"),
}
PROMPT_SHOWN = 1200         # characters of a prompt with no command to show
COMMAND_SHOWN = 4000


# --------------------------------------------------------------------------- #
#  the pieces with no GTK in them (tests run these)
# --------------------------------------------------------------------------- #

def pill(intent: str) -> tuple[str, str]:
    """(label, color) for a tier; an ask that is not a shell line says so."""
    intent = (intent or "").strip()
    if intent in TIERS:
        label, color = TIERS[intent]
        return f"{intent} · {label}", color
    return "approval", "#a9acbb"


def body_text(info: dict) -> tuple[str, str]:
    """(the text shown in the box, the line under it) for one waiting gate:
    the exact command and why it was graded so, or — for an ask that is not a
    shell line (a spend grant, a harness grant) — the prompt itself."""
    cmd = str(info.get("command") or "").strip()
    if cmd:
        return cmd[:COMMAND_SHOWN], str(info.get("reason") or "").strip()
    prompt = str(info.get("prompt") or "").strip()
    for tail in ("[y/N]", "(y/N):", "(y/N)", "[y/n]"):
        if prompt.endswith(tail):
            prompt = prompt[: -len(tail)].rstrip()
    return prompt[:PROMPT_SHOWN], ""


class Waiting:
    """The gates waiting on this window, oldest first."""

    def __init__(self) -> None:
        self._items: list[dict] = []

    def add(self, info: dict) -> None:
        cid = str(info.get("id") or "")
        if not cid:
            return
        self._items = [i for i in self._items if i.get("id") != cid] + [dict(info)]

    def drop(self, cid: str) -> bool:
        before = len(self._items)
        self._items = [i for i in self._items if i.get("id") != cid]
        return len(self._items) != before

    def current(self) -> Optional[dict]:
        return self._items[0] if self._items else None

    def __len__(self) -> int:
        return len(self._items)


def parse_line(line: str) -> tuple[str, object]:
    """``(verb, payload)`` for one line from the face: show / close / quit,
    or ``("", None)`` for anything else."""
    try:
        obj = json.loads(line)
    except ValueError:
        return "", None
    if not isinstance(obj, dict):
        return "", None
    if isinstance(obj.get("show"), dict) and obj["show"].get("id"):
        return "show", obj["show"]
    if isinstance(obj.get("close"), str) and obj["close"]:
        return "close", obj["close"]
    if obj.get("quit"):
        return "quit", None
    return "", None


def say(obj: dict, out=None) -> None:
    out = out or sys.stdout
    try:
        out.write(json.dumps(obj) + "\n")
        out.flush()
    except (OSError, ValueError):
        pass  # the face went away; the pipe closing ends this process too


CSS = """
window.card-win { background-color: transparent; }
.card { background-color: #17181d; border: 1px solid #3a3d48; border-radius: 14px;
        padding: 14px 16px 12px 16px; }
.title { color: #e8e6e3; font-weight: 700; font-size: 15px; }
.more { color: #7d8090; font-size: 11px; }
.pill { color: #0b1410; border-radius: 9px; padding: 2px 10px; font-weight: 700; font-size: 11.5px; }
.cmd { color: #e8e6e3; background-color: #0f1014; border: 1px solid #2c2e36; border-radius: 8px;
       padding: 8px 10px; font-family: monospace; font-size: 12.5px; }
.why { color: #a9acbb; font-size: 12px; }
button.flat-btn { background-image: none; background-color: #22242b; color: #c9cbd6;
                  border: 1px solid #343743; border-radius: 8px; padding: 5px 14px; box-shadow: none; }
button.flat-btn:hover { background-color: #2a2d36; }
button.yes { background-image: none; background-color: #4ade80; color: #0b1410; border: none;
             border-radius: 8px; padding: 5px 16px; font-weight: 700; box-shadow: none; }
button.yes:hover { background-color: #6ee7a0; }
scrolledwindow, viewport { background-color: transparent; border: none; }
"""


# --------------------------------------------------------------------------- #
#  the window (GTK)
# --------------------------------------------------------------------------- #

def run() -> int:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk, Pango

    waiting = Waiting()

    prov = Gtk.CssProvider()
    prov.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    win = Gtk.Window(title="xlii — approve")
    win.get_style_context().add_class("card-win")
    win.set_decorated(False)
    win.set_keep_above(True)
    win.set_skip_taskbar_hint(False)
    win.set_position(Gtk.WindowPosition.CENTER)
    win.set_default_size(600, -1)
    win.set_resizable(False)
    screen = win.get_screen()
    visual = screen.get_rgba_visual()
    if visual is not None and screen.is_composited():
        win.set_visual(visual)
    win.set_app_paintable(True)

    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    card.get_style_context().add_class("card")
    win.add(card)

    head_ev = Gtk.EventBox()
    head = Gtk.Box(spacing=8)
    title = Gtk.Label(label="Mojo asks to run")
    title.get_style_context().add_class("title")
    pill_lbl = Gtk.Label()
    pill_lbl.get_style_context().add_class("pill")
    more = Gtk.Label()
    more.get_style_context().add_class("more")
    head.pack_start(title, False, False, 0)
    head.pack_start(pill_lbl, False, False, 0)
    head.pack_end(more, False, False, 0)
    head_ev.add(head)
    head_ev.connect("button-press-event", lambda _w, ev: (
        win.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time) if ev.button == 1 else None,
        True)[1])
    card.pack_start(head_ev, False, False, 0)

    cmd_lbl = Gtk.Label()
    cmd_lbl.get_style_context().add_class("cmd")
    cmd_lbl.set_line_wrap(True)
    cmd_lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    cmd_lbl.set_xalign(0)
    cmd_lbl.set_selectable(True)
    cmd_lbl.set_max_width_chars(72)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_propagate_natural_height(True)
    scroll.set_max_content_height(260)
    scroll.add(cmd_lbl)
    card.pack_start(scroll, True, True, 0)

    why = Gtk.Label()
    why.get_style_context().add_class("why")
    why.set_line_wrap(True)
    why.set_xalign(0)
    why.set_max_width_chars(72)
    why.set_no_show_all(True)
    card.pack_start(why, False, False, 0)

    row = Gtk.Box(spacing=8)
    deny = Gtk.Button(label="Deny")
    deny.get_style_context().add_class("flat-btn")
    open_btn = Gtk.Button(label="Open xlii")
    open_btn.get_style_context().add_class("flat-btn")
    yes = Gtk.Button(label="Approve")
    yes.get_style_context().add_class("yes")
    row.pack_start(deny, False, False, 0)
    row.pack_start(open_btn, False, False, 0)
    row.pack_end(yes, False, False, 0)
    card.pack_start(row, False, False, 0)

    def paint():
        cur = waiting.current()
        if cur is None:
            win.hide()
            return False
        label, color = pill(str(cur.get("intent") or ""))
        pill_lbl.set_markup(f'<span background="{color}" foreground="#0b1410"> {GLib.markup_escape_text(label)} </span>')
        text, reason = body_text(cur)
        cmd_lbl.set_text(text)
        title.set_text("Mojo asks to run" if cur.get("command") else "Mojo asks")
        if reason:
            why.set_text(reason)
            why.set_no_show_all(False)
            why.show()
        else:
            why.hide()
        more.set_text(f"+{len(waiting) - 1} more waiting" if len(waiting) > 1 else "")
        win.show_all()
        if not reason:
            why.hide()
        win.present()
        win.set_urgency_hint(True)
        deny.grab_focus()               # Enter never approves by accident
        return False

    def answer(approve):
        cur = waiting.current()
        if cur is None:
            return
        cid = str(cur.get("id"))
        waiting.drop(cid)
        say({"answer": {"id": cid, "approve": bool(approve)}})
        paint()

    deny.connect("clicked", lambda *_: answer(False))
    yes.connect("clicked", lambda *_: answer(True))
    open_btn.connect("clicked", lambda *_: say({"open": True}))
    # A window-manager close is a no for the gate on screen, never a yes.
    win.connect("delete-event", lambda *_: (answer(False), True)[1])

    def on_line(line):
        verb, payload = parse_line(line)
        if verb == "show":
            waiting.add(payload)
            paint()
        elif verb == "close":
            if waiting.drop(str(payload)):
                paint()
        elif verb == "quit":
            Gtk.main_quit()
        return False

    def reader():
        for line in sys.stdin:
            line = line.strip()
            if line:
                GLib.idle_add(on_line, line)
        GLib.idle_add(Gtk.main_quit)        # the face closed the pipe

    threading.Thread(target=reader, daemon=True).start()
    win.realize()                            # made now, shown on the first gate
    say({"ready": True})
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
