"""``xlii door ask|state|cancel|show|quit`` — the open face's door on this machine
(proposals/mojo-at-hand.md Q0). The client half of :mod:`xlii.face_door`:
a line from a terminal (or the box) runs as a turn in the open face, with its
seats and tools; no face open says so."""

from __future__ import annotations

import argparse
import json

from xlii.ui import console


def cmd_door_state(args: argparse.Namespace) -> int:
    from xlii.face_door import state

    st = state()
    if getattr(args, "json", False):
        print(json.dumps(st))
        return 0 if st.get("live") else 1
    if not st.get("live"):
        console.print(f"[dim]no face — {st.get('why', 'the door is shut')}[/dim]")
        return 1
    bits = [f"project {st.get('project') or '?'}", "working" if st.get("busy") else "idle"]
    if st.get("dark"):
        bits.append("house DARK")
    console.print("face open · " + " · ".join(bits))
    return 0


def cmd_door_ask(args: argparse.Namespace) -> int:
    from rich.markup import escape

    from xlii.face_door import DoorError, ask

    def _progress(out: dict) -> None:
        if out.get("queued"):
            console.print(f"[dim]{escape(str(out.get('text') or 'queued'))}[/dim]")
        elif isinstance(out.get("confirm_waiting"), dict):
            w = out["confirm_waiting"]
            what = " ".join(x for x in (str(w.get("intent") or ""), str(w.get("command") or "")) if x)
            console.print(f"[yellow]waiting for your approval in {escape(str(w.get('where') or 'xlii'))}[/yellow]"
                          + (f" [dim]{escape(what)}[/dim]" if what else ""))
        elif out.get("note"):
            console.print(f"[dim]{escape(str(out['note']))}[/dim]")

    try:
        out = ask(args.line, on_line=_progress)
    except DoorError as e:
        console.print(f"[red]{escape(str(e))}[/red] [dim](`xlii ask --persona mojo` runs a one-off turn)[/dim]")
        return 1
    text = str(out.get("text") or "")
    if out.get("ok"):
        print(text)
        return 0
    console.print(f"[red]{escape(text)}[/red]")
    return 1


def _one_shot(req: dict) -> int:
    from rich.markup import escape

    from xlii.face_door import DoorError, request

    try:
        out: dict = {}
        for out in request(req):
            if out.get("done"):
                break
    except DoorError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return 1
    text = escape(str(out.get("text") or ""))
    console.print(f"[green]✓[/green] {text}" if out.get("ok") else f"[red]{text}[/red]")
    return 0 if out.get("ok") else 1


def cmd_door_cancel(args: argparse.Namespace) -> int:
    return _one_shot({"cancel": True})


def cmd_door_show(args: argparse.Namespace) -> int:
    return _one_shot({"show": True})


def cmd_door_quit(args: argparse.Namespace) -> int:
    return _one_shot({"quit": True})


def register(sub) -> None:
    p = sub.add_parser("door", help="Reach the open xlii face on this machine: ask a line, see its state, show or quit it.")
    door = p.add_subparsers(dest="door_cmd", required=True)
    p_ask = door.add_parser("ask", help="Run one line as a turn in the open face (its seats and tools) and print the reply.")
    p_ask.add_argument("line", help="What to ask Mojo")
    p_ask.set_defaults(func=cmd_door_ask)
    p_st = door.add_parser("state", help="Is a face open here — its project, idle or working, the house meter.")
    p_st.add_argument("--json", action="store_true", help="The door's answer as JSON (exit 1 when no face)")
    p_st.set_defaults(func=cmd_door_state)
    p_cancel = door.add_parser("cancel", help="Stop the box's running turn and deny its open prompts, as the face's Stop does.")
    p_cancel.set_defaults(func=cmd_door_cancel)
    p_show = door.add_parser("show", help="Bring the open face's desktop window forward, from the tray too.")
    p_show.set_defaults(func=cmd_door_show)
    p_quit = door.add_parser("quit", help="End the open face the way its Exit does: save, then close.")
    p_quit.set_defaults(func=cmd_door_quit)
