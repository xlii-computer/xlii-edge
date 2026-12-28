"""`xlii serve --face` — CLI façade for the persistent-REPL face server.

The server lives in the kernel package ``xlii/serve_face/`` (one live code
session projected over the protocol-v2 WebSocket wire — the backend of the
desktop/browser face). This file is argparse wiring only, mirroring
``cmds/serve_ws.py``. Spec: docs/ws-event-protocol.md
"""

from __future__ import annotations

import os
import sys

from xlii.serve_face import serve_face


def cmd_serve_face(args) -> int:
    from xlii.cmds.sessions.resolve import _resolve_project_target
    from xlii.config import ProjectConfig
    from xlii.login_path import adopt

    # A face the desktop started has the panel's bare PATH; the router lanes
    # (agy, kimi, cursor-agent, grok, claude) live where .profile/.bashrc put them.
    adopt()

    target = _resolve_project_target(getattr(args, "workspace", None))
    if target is None:
        print("serve-face: could not resolve workspace", file=sys.stderr)
        return 1
    project = ProjectConfig.load(target.resolve())
    if not project and getattr(args, "workspace", None) is None:
        # The menu's xlii-desktop starts in ~ (no project there): open the home
        # desk, the one `xlii code` and the Mojo box open (mojo-at-hand Q2).
        from xlii.mojo_box import home_desk

        desk = home_desk()
        home_project = ProjectConfig.load(desk) if desk.is_dir() else None
        if home_project:
            print(f"serve-face: {target} is not an xlii project — opening the home desk {desk}",
                  file=sys.stderr)
            target, project = desk, home_project
            os.chdir(desk)  # as `xlii code --tauri` does before it starts the app
    if not project:
        print(f"serve-face: not an xlii project: {target}", file=sys.stderr)
        return 1

    port = args.port
    if getattr(args, "handshake", False):
        port = 0
    else:
        # The face defaults to an EPHEMERAL port: its URL carries the token
        # (you copy it either way), and inheriting `serve`'s memorable 8042
        # just collided with the browser-TUI server. An explicit non-default
        # --port still pins one.
        from xlii.cmds.serve_web import _DEFAULT_PORT
        if port == _DEFAULT_PORT and not getattr(args, "onion_fronted", False):
            port = 0

    return serve_face(
        target.resolve(),
        host=args.host,
        port=port,
        token=getattr(args, "token", None),
        handshake=getattr(args, "handshake", False),
        yolo=getattr(args, "yolo", False),
        force=getattr(args, "force", False),
        replace_instance=getattr(args, "face_replace", False),
        expose=bool(getattr(args, "expose", False)),
        view=str(getattr(args, "face_view", "desk") or "desk"),
        onion_fronted=bool(getattr(args, "onion_fronted", False)),
    )
