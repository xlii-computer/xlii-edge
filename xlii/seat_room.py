"""The seat ROOM contract — one constructor, consumed by both bodies.

A room is a house job you can talk to. The resident's palette is built
ADDITIVELY from its roster seat + loadout (``seat_run_schemas`` — the same
builder house tickets use), its workers stand at the owner's desk, and its
ambient is one desk line. Nothing arrives by default, so there is nothing
to strip — the 2026-09-20/21 live-fire class (platform self-doc door, desk
steering, Mojo's journal/wiki fusion, island-rooted workers) cannot recur
by omission.

Two bodies consume this contract:
* the REPL thread — ``/chat <seat>`` marks the LIVE agent
  (:func:`xlii.repl_cmds.switch._point_seat_room_at_desk`);
* the face — every ``[M]`` text turn is a TRANSIENT oneshot, so
  ``_run_chat_input`` re-resolves the room and marks each transient's
  session (the wheel-spin root: room state on the live agent never executes
  there).

``_live_switch`` calls :func:`clear_session` so no room state survives a
surface change. All room state is namespaced ``seat_room_*`` — one clear
point wipes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


def parse_loadout_plugins(loadout: Any) -> list[str]:
    """Tolerant ``plugins:`` reader — a real YAML list, a comment-tailed or
    unbracketed string (the lightweight frontmatter parser leaves ``[jev] # x``
    raw), or the ``all`` sentinel (every installed plugin)."""
    lo = loadout if isinstance(loadout, dict) else {}
    raw = lo.get("plugins")
    ids: list[str] = []
    if isinstance(raw, list):
        ids = [str(p).strip() for p in raw]
    elif isinstance(raw, str):
        s = raw.split("#", 1)[0].strip().strip("[]")
        ids = [p.strip() for p in s.split(",")]
    ids = [p for p in ids if p]
    if any(p.lower() == "all" for p in ids):
        from xlii.plugin import list_plugins

        ids = [pl.id for pl in list_plugins()]
    return ids


@dataclass(frozen=True)
class SeatRoom:
    seat: str
    role: str
    hire: str
    conductor: bool
    images: bool
    plugins: list[str]
    packauthor: bool = False   # scoped write to .xlii/packs/drafts/ (lint L5)
    seatbuilder: bool = False  # propose_seat — drafts a /seat add line (stork)
    doctor: bool = False       # health_check — xlii's own health (doctor)
    selfdesk: bool = False     # desk = xlii's own install (howie)
    live: bool = False         # radar — the watch engine's door (watch-engine E1)
    agent_desk: bool = False   # the seat keeps a desk; in a room that opens the ledger door only
    loadout_only: bool = False  # its cards are its loadout's alone; no draft_reply / share_ls
    traffic: bool = False      # porter: its room drops seat_caps.TRAFFIC_DROP and holds no traffic card
    desk: Any = None       # the owner's ProjectConfig, or None (no desk carried)
    desk_line: str = ""    # the DESK OVERRIDE line; '' when no desk


def resolve_seat_room(
    persona_name: str, *, desk: Any = None, island: Any = None,
    loadout: Any = None,
) -> Optional[SeatRoom]:
    """The room for *persona_name*, or ``None`` when it is not a roster seat.

    ``desk`` is the project the owner walked in from; it is dropped when it
    IS the island (re-entering from the seat's own project carries nothing).
    """
    name = (persona_name or "").strip()
    if not name:
        return None
    try:
        from xlii.roster import load_roster

        seat = load_roster().seats.get(name)
    except Exception:
        return None
    if seat is None:
        return None
    use_desk = desk
    self_desk = bool(getattr(seat, "selfdesk", False))
    if self_desk:
        # howie: the desk is xlii itself, wherever it's installed — never the
        # owner's current project ("this project" means xlii for this seat).
        use_desk = xlii_self_desk()
    if use_desk is not None and island is not None:
        try:
            if use_desk.project_root.resolve() == island.project_root.resolve():
                use_desk = None
        except Exception:
            use_desk = None
    line = ""
    if use_desk is not None and self_desk:
        line = (
            f"DESK OVERRIDE — the desk is xlii's OWN install at "
            f"{use_desk.project_root}; “this project”, “the code”, and “you” "
            "mean xlii itself. Your island (chat/…) is memory only. Read the "
            "source to answer; cite file:line. Verify with fresh tool calls, "
            "never from remembered turns."
        )
    elif use_desk is not None:
        line = (
            f"DESK OVERRIDE — the desk is {use_desk.name} at "
            f"{use_desk.project_root}; “this project” means that desk, and "
            "your workers stand there. Your island (chat/…) is memory only. "
            "Verify desk claims with fresh tool calls, never from "
            "remembered turns."
        )
    return SeatRoom(
        seat=name,
        role=(getattr(seat, "role", "") or "").strip(),
        hire=(getattr(seat, "hire", "read") or "read"),
        conductor=bool(getattr(seat, "conductor", False)),
        images=bool(getattr(seat, "images", False)),
        packauthor=bool(getattr(seat, "packauthor", False)),
        seatbuilder=bool(getattr(seat, "seatbuilder", False)),
        doctor=bool(getattr(seat, "doctor", False)),
        selfdesk=self_desk,
        live=bool(getattr(seat, "live", False)),
        agent_desk=bool(getattr(seat, "agent_desk", False)),
        traffic=bool(getattr(seat, "traffic", False)),
        loadout_only=bool(getattr(seat, "loadout_only", False)),
        plugins=parse_loadout_plugins(loadout),
        desk=use_desk,
        desk_line=line,
    )


def mark_session(session: Any, room: SeatRoom) -> None:
    """Stamp the room onto a session (live or transient). Advertise reads
    these to build the ADDITIVE room palette. ``seat_name`` is who is
    speaking — the tool context's seat, ``${XLII_SEAT}`` on an instrument
    card (the DJ's setlists landed under ``agents/owner/`` from /chat dj,
    2026-10-10)."""
    session.seat_room = room.seat
    session.seat_name = room.seat
    session.seat_room_hire = room.hire
    session.seat_room_conductor = room.conductor
    session.seat_room_images = room.images
    session.seat_room_packauthor = room.packauthor
    session.seat_room_seatbuilder = room.seatbuilder
    session.seat_room_doctor = room.doctor
    session.seat_room_selfdesk = room.selfdesk
    session.seat_room_live = room.live
    session.seat_room_agent_desk = room.agent_desk
    session.seat_room_traffic = room.traffic
    session.seat_room_loadout_only = room.loadout_only
    session.seat_room_plugins = bool(room.plugins)


def clear_session(session: Any) -> None:
    """Wipe every room mark — called by ``_live_switch`` on any surface
    change so no room state outlives the room."""
    try:
        if getattr(session, "seat_name", "") and session.seat_name == getattr(session, "seat_room", ""):
            session.seat_name = ""        # the room's name, not a house run's
    except Exception:
        pass  # a session double without the field has no name to drop
    for attr, empty in (
        ("seat_room", ""),
        ("seat_room_hire", ""),
        ("seat_room_conductor", False),
        ("seat_room_images", False),
        ("seat_room_packauthor", False),
        ("seat_room_seatbuilder", False),
        ("seat_room_doctor", False),
        ("seat_room_selfdesk", False),
        ("seat_room_live", False),
        ("seat_room_agent_desk", False),
        ("seat_room_traffic", False),
        ("seat_room_loadout_only", False),
        ("seat_room_plugins", False),
    ):
        try:
            setattr(session, attr, empty)
        except Exception:
            pass  # a session double missing this attribute has nothing to reset


def seat_room_schemas(session: Any) -> list[dict]:
    """The room palette — additive, never subtractive.

    ``seat_run_schemas`` (the house builder: worker tools by hire, no doors,
    no assigner, conductor/plugins only as declared add-ons) plus the
    reader's fan-out hand: an interactive planner's verify-first pattern
    rides ``dispatch_subagent`` workers."""
    from xlii.seat_run import seat_run_schemas
    from xlii.tool_schemas import dispatch_subagent_schema

    hire = str(getattr(session, "seat_room_hire", "") or "read")
    schemas = seat_run_schemas(
        hire,
        conductor=bool(getattr(session, "seat_room_conductor", False)),
        plugins=bool(getattr(session, "seat_room_plugins", False)),
        images=bool(getattr(session, "seat_room_images", False)),
        packauthor=bool(getattr(session, "seat_room_packauthor", False)),
        seatbuilder=bool(getattr(session, "seat_room_seatbuilder", False)),
        doctor=bool(getattr(session, "seat_room_doctor", False)),
        selfdesk=bool(getattr(session, "seat_room_selfdesk", False)),
        live=bool(getattr(session, "seat_room_live", False)),
        ledger=bool(getattr(session, "seat_room_live", False)) and bool(getattr(session, "seat_room_agent_desk", False)),
        cards_only=bool(getattr(session, "seat_room_loadout_only", False)),
        seat_name=str(getattr(session, "seat_room", "") or ""),
    )
    if hire != "none":
        schemas = schemas + [dispatch_subagent_schema()]
    return schemas


def seat_room_write_allow(session: Any, project_root: Any) -> Optional[tuple]:
    """The write scope a packauthor room grants: ONLY
    ``<project_root>/.xlii/packs/drafts/``. ``None`` for any other room, so a
    non-packauthor seat has no write scope at all (the additive default).

    Enforced downstream by _resolve_write_target (ctx.write_allow) — the same
    path-gate plan mode uses. The seat stays hire=read; this is the one narrow
    door, and it is a DRAFT dir: a promote verb, never the seat, activates a
    pack."""
    if not getattr(session, "seat_room_packauthor", False):
        return None
    return drafts_write_allow(project_root)


def drafts_write_allow(project_root: Any) -> Optional[tuple]:
    """``<project_root>/.xlii/packs/drafts/`` as a write_allow scope — the one
    packauthor door, shared by rooms and house tickets. ``None`` on no root."""
    try:
        from pathlib import Path

        drafts = (Path(project_root) / ".xlii" / "packs" / "drafts").resolve()
        return (str(drafts),)
    except Exception:  # noqa: BLE001 — no root ⇒ no scope, writes refuse
        return None


def xlii_install_root():
    """Where xlii lives on this machine. An editable/source install is the
    repo root (pyproject names xlii — docs, proposals, tests in reach); a
    wheel install is the package directory itself (never all of
    site-packages)."""
    from pathlib import Path

    import xlii

    pkg = Path(xlii.__file__).resolve().parent
    repo = pkg.parent
    try:
        py = (repo / "pyproject.toml").read_text(encoding="utf-8")
        if 'name = "xlii"' in py:
            return repo
    except OSError:
        pass  # no readable pyproject beside the package → not a source checkout; fall back to the install root
    return pkg


def xlii_self_desk() -> Any:
    """A desk for xlii's own install: the real project when the tree is one
    (a source checkout the owner also works in), else a read-only stand-in
    that is never saved (no .xlii/ is minted in an install tree)."""
    from xlii.config import ProjectConfig

    root = xlii_install_root()
    try:
        loaded = ProjectConfig.load(root)
        if loaded is not None and loaded.project_root.resolve() == root:
            return loaded
    except Exception:
        pass  # an unreadable or foreign ProjectConfig at the install root → howie's stand-in desk instead
    from datetime import datetime, timezone

    desk = ProjectConfig(
        project_root=root,
        name="xlii (self)",
        collection_id="",
        created_at=datetime.now(timezone.utc).isoformat(),
        local_only=True,
        conversation_id="xlii-self",
    )
    desk.self_desk = True  # hole_tape_dir: never a tape in an install tree
    return desk
