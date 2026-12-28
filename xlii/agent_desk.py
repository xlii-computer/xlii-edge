"""A seat's own private project area (proposals/agent-desk.md).

The DJ keeps setlists under ``~/.xlii/agents/dj/``; an ``agent_desk`` seat
gets the same place as a full, writable *project sandbox* at
``~/.xlii/agents/<seat>/desk/``. There it reads (search / list / glob / grep,
all bound to a real project root) and writes (``write_file`` / ``edit_file``
scoped to that root), and nowhere else outside projects — the write gate is
``agent.py``'s, the same one plan mode uses.

Durable across runs and independent of the ticket's workplace: a Home-desk
house job runs in a throwaway temp dir, so a seat's own things must key off a
stable root, not the ticket. Local-only (nothing uploaded) and snapshot-indexed
(``.xlii/index.txt``) so a fresh area is grep-searchable at once.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xlii.project_paths import agent_home

__all__ = ["agent_desk_root", "ensure_agent_desk"]


def agent_desk_root(seat: str) -> Path:
    """``~/.xlii/agents/<seat>/desk/`` — the seat's project sandbox root."""
    return agent_home(seat) / "desk"


def ensure_agent_desk(seat: str) -> Any:
    """Return the seat's private-area :class:`ProjectConfig`, minting it once.

    A real local project (``.xlii/`` present, snapshot-indexed) so the seat's
    read tools work in it and the registry lists it; never uploaded."""
    from xlii.config import ProjectConfig
    from xlii.sync import init_project

    root = agent_desk_root(seat)
    root.mkdir(parents=True, exist_ok=True)
    loaded = ProjectConfig.load(root)
    if loaded is not None:
        return loaded
    return init_project(
        None,
        root,
        name=f"agent/{(seat or 'agent').strip().lower()}",
        local_only=True,
        snapshot=True,
    )
