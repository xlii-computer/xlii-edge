"""``xlii mojo-box`` — Mojo one key away (proposals/mojo-at-hand.md Q1)."""

from __future__ import annotations

import argparse

from xlii.ui import console


def cmd_mojo_box(args: argparse.Namespace) -> int:
    from rich.markup import escape

    from xlii.mojo_box import DEFAULT_HOTKEY, BoxError, install, launch, uninstall

    try:
        if args.uninstall:
            for line in uninstall():
                console.print(escape(line))
            return 0
        if args.install:
            for line in install(autostart=args.autostart, autostart_face=args.autostart_face,
                                 hotkey=args.hotkey or DEFAULT_HOTKEY):
                console.print(escape(line))
            if args.autostart:
                console.print("[dim]start the tray now: xlii mojo-box --tray &[/dim]")
            return 0
        return launch(tray=args.tray)
    except BoxError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return 1


def register(sub) -> None:
    p = sub.add_parser("mojo-box", help="Ask Mojo one line from anywhere — your open xlii (green) or a one-off (blue).")
    p.add_argument("--tray", action="store_true",
                   help="Keep Mojo's icon in the tray: green when an xlii is open, blue when not")
    p.add_argument("--install", action="store_true",
                   help="Add the launcher and the hotkey (MATE/GNOME; others get the line to set)")
    p.add_argument("--autostart", action="store_true", help="With --install: start the tray icon at login")
    p.add_argument("--autostart-face", action="store_true", dest="autostart_face",
                   help="With --install: start xlii at login on your home desk, its window hidden in the tray")
    p.add_argument("--hotkey", default="", help="With --install: the key (default <Super>space)")
    p.add_argument("--uninstall", action="store_true", help="Remove the launcher and the autostart entries")
    p.set_defaults(func=cmd_mojo_box)
