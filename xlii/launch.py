"""Default launch dispatch — bare ``xlii`` runs the onboarded surface."""

from __future__ import annotations

import argparse
import sys
from typing import Any, Optional

from xlii.config import GlobalConfig

SESSION_SCRATCH = "scratch"
SESSION_CHAT = "chat"
SESSION_CODE = "code"

FACE_REPL = "repl"
FACE_TUI = "tui"
FACE_TAURI = "tauri"
FACE_SERVE = "serve"

VALID_SESSIONS = frozenset({SESSION_SCRATCH, SESSION_CHAT, SESSION_CODE})
VALID_FACES = frozenset({FACE_REPL, FACE_TUI, FACE_TAURI, FACE_SERVE})

DEFAULT_LAUNCH = {
    "session": SESSION_SCRATCH,
    "face": FACE_TAURI,
    "scratch_target": "home",
    "chat_persona": "",
}


def launch_spec(cfg: Optional[GlobalConfig] = None) -> dict[str, Any]:
    """Resolved launch preferences from config (with defaults)."""
    cfg = cfg or GlobalConfig.load()
    raw = dict((cfg.onboard or {}).get("launch") or {})
    out = dict(DEFAULT_LAUNCH)
    session = str(raw.get("session") or out["session"]).strip().lower()
    face = str(raw.get("face") or out["face"]).strip().lower()
    if session in VALID_SESSIONS:
        out["session"] = session
    if face in VALID_FACES:
        out["face"] = face
    out["scratch_target"] = str(raw.get("scratch_target") or out["scratch_target"]).strip() or "home"
    out["chat_persona"] = str(raw.get("chat_persona") or "").strip()
    return out


def onboard_completed(cfg: Optional[GlobalConfig] = None) -> bool:
    cfg = cfg or GlobalConfig.load()
    return bool((cfg.onboard or {}).get("completed_at"))


def normalize_launch(raw: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    spec = dict(DEFAULT_LAUNCH)
    if raw:
        spec.update({k: v for k, v in raw.items() if v is not None})
    session = str(spec.get("session") or SESSION_SCRATCH).strip().lower()
    face = str(spec.get("face") or FACE_TAURI).strip().lower()
    if session not in VALID_SESSIONS:
        raise ValueError(f"invalid launch session {session!r}")
    if face not in VALID_FACES:
        raise ValueError(f"invalid launch face {face!r}")
    return {
        "session": session,
        "face": face,
        "scratch_target": str(spec.get("scratch_target") or "home").strip() or "home",
        "chat_persona": str(spec.get("chat_persona") or "").strip(),
    }


def launch_argv(spec: dict[str, Any]) -> list[str]:
    """Human-readable equivalent command (for dry-run / leave inventory)."""
    session = spec["session"]
    face = spec["face"]
    flags: list[str] = []
    if face == FACE_TUI:
        flags.append("--tui")
    elif face == FACE_TAURI:
        flags.append("--tauri")
    elif face == FACE_SERVE:
        flags.append("--serve")
    if session == SESSION_SCRATCH:
        target = spec.get("scratch_target") or "home"
        name = "" if target == "home" else target
        parts = ["xlii", "scratch"]
        if name:
            parts.append(name)
        parts.extend(flags)
        return parts
    if session == SESSION_CHAT:
        parts = ["xlii", "chat"]
        persona = (spec.get("chat_persona") or "").strip()
        if persona:
            parts.append(persona)
        parts.extend(flags)
        return parts
    parts = ["xlii", "code"]
    parts.extend(flags)
    return parts


def run_launch(spec: Optional[dict[str, Any]] = None, *, cfg: Optional[GlobalConfig] = None) -> int:
    """Execute the onboarded default surface."""
    cfg = cfg or GlobalConfig.load()
    resolved = normalize_launch(spec or launch_spec(cfg))
    session = resolved["session"]
    face = resolved["face"]
    use_tui = face == FACE_TUI
    use_tauri = face == FACE_TAURI

    if session == SESSION_SCRATCH:
        from xlii.cmds.project.scratch import cmd_scratch

        target = resolved["scratch_target"]
        name = "" if target == "home" else target
        return cmd_scratch(
            argparse.Namespace(
                name=name,
                no_chat=False,
                tui=use_tui,
                tauri=use_tauri,
                face_resume=False,
                face_replace=False,
                yolo=False,
                force=False,
            )
        )

    if session == SESSION_CHAT:
        from xlii.cmds.sessions.chat import cmd_chat

        persona = (resolved.get("chat_persona") or "").strip()
        ns = argparse.Namespace(
            name=persona,
            new=False,
            list=False,
            edit=None,
            delete=None,
            tui=use_tui,
            yolo=False,
            force=False,
        )
        return cmd_chat(ns)

    from xlii.cmds.sessions.code import cmd_code

    ns = argparse.Namespace(
        target=".",
        init=False,
        keep_session=False,
        tui=use_tui,
        tauri=use_tauri,
        face_resume=False,
        face_replace=False,
        preview=False,
        launch=True,
        yolo=False,
        force=False,
        no_sync=False,
        rail=False,
        discovery=False,
        ops=False,
        plan=False,
    )
    return cmd_code(ns)


def cmd_default_launch() -> int:
    """Bare ``xlii`` with no subcommand."""
    from xlii.ui import console

    cfg = GlobalConfig.load()
    if not onboard_completed(cfg):
        console.print(
            "[yellow]xlii is not onboarded yet.[/yellow]\n"
            "[dim]Run[/dim] [cyan]xlii onboard[/cyan] [dim]to choose brain, memory, and your default surface.[/dim]"
        )
        return 1
    spec = launch_spec(cfg)
    equiv = " ".join(launch_argv(spec))
    console.print(f"[dim]launch[/dim] [cyan]{equiv}[/cyan]")
    return run_launch(spec, cfg=cfg)


def should_dispatch_bare(argv: Optional[list[str]] = None) -> bool:
    """True when argv is empty (bare ``xlii``)."""
    args = list(argv if argv is not None else sys.argv[1:])
    return len(args) == 0
