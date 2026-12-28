"""``xlii serve --faux-phone`` — the faux-phone's door (proposals/faux-phone.md F0).

Loopback bind only, like ``--public``; ``tailscale serve`` fronts it on the
node's tailnet name with TLS from tailscaled and stamps each request with
the caller's tailnet login, which :mod:`xlii.faux_phone` checks against
WhoIs before a byte of the page goes out."""

from __future__ import annotations

import argparse
import sys


def banner_lines(host: str, port: int) -> list[str]:
    from xlii.faux_phone_door import socket_path

    return [
        f"faux-phone on http://{host}:{port}/ — loopback only.",
        "Front it on the tailnet: "
        f"tailscale serve --bg --https=8443 http://{host}:{port}",
        "Admits the owner's own tailnet devices (WhoIs, no tags); refuses everything else.",
        f"Talks through the daemon's door at {socket_path()} (opened by `xlii daemon` "
        "when [faux_phone] logins names the caller).",
    ]


def cmd_serve_faux_phone(args: argparse.Namespace) -> int:
    from rich.console import Console

    from xlii.bind_posture import is_loopback

    err = Console(stderr=True, highlight=False)
    host = str(getattr(args, "host", "") or "127.0.0.1")
    if not is_loopback(host):
        err.print(
            f"[red]✗[/red] serve --faux-phone: refusing non-loopback bind {host!r} — "
            "the faux-phone binds 127.0.0.1; tailscale serve owns the tailnet side"
        )
        return 1
    try:
        import aiohttp  # noqa: F401 — the [web] extra brings it
    except ImportError:
        err.print("[red]✗[/red] serve --faux-phone requires the optional [bold]web[/bold] extra.")
        err.print("  [cyan]pip install \"xlii\\[web]\"[/cyan]")
        return 1
    port = int(getattr(args, "port", 0) or 0)
    if not port:
        from xlii.faux_phone import DEFAULT_PORT

        port = DEFAULT_PORT
    for line in banner_lines("127.0.0.1", port):
        print(line, file=sys.stderr)
    from xlii.faux_phone import say_through_door, serve

    try:
        serve("127.0.0.1", port, say=say_through_door)
    except KeyboardInterrupt:
        print("\nserve --faux-phone: stopped", file=sys.stderr)
    return 0
