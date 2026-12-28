"""Discover initialized project trees on disk and adopt them into the registry.

``xlii project scan`` and the housekeep wizard use this — it never re-inits a
tree or touches Collections; it only upserts ``projects.json`` when the rider
confirms.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from xlii.config import PROJECT_DIR_NAME, ProjectConfig
from xlii.ignore import DEFAULT_IGNORES, load_ignore_spec
from xlii.project_paths import xlii_user_root
from xlii.registry import Registry, RegistryEntry

# Hard budgets — scanning ~ must never hang.
_DEFAULT_MAX_VISITS = 25_000
_DEFAULT_MAX_DEPTH = 10

_PRUNE_DIR_NAMES = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".tox",
    "dist",
    "build",
    "target",
    ".next",
    ".cache",
})


@dataclass(frozen=True)
class DiscoveredProject:
    """An on-disk project tree not currently in ``projects.json``."""

    root: Path
    name: str
    collection_id: str
    storage: str
    local_only: bool


def _registered_paths(registry: Registry) -> set[str]:
    out: set[str] = set()
    for e in registry.entries:
        try:
            out.add(str(Path(e.path).expanduser().resolve()))
        except OSError:
            out.add(str(e.path))
    return out


def _chat_state_root() -> Path:
    """Persona memory islands — real ``.xlii/`` trees, not code desks."""
    return xlii_user_root() / "chat"


def _under_chat_island(path: Path) -> bool:
    try:
        path.resolve().relative_to(_chat_state_root().resolve())
        return True
    except (ValueError, OSError):
        return False


def _should_prune_dir(name: str, rel_parent: str, spec) -> bool:
    if name in _PRUNE_DIR_NAMES:
        return True
    rel = f"{rel_parent}/{name}/" if rel_parent else f"{name}/"
    return spec.match_file(rel) or spec.match_file(rel.rstrip("/"))


def discover_unregistered_projects(
    roots: Iterable[Path | str],
    *,
    registry: Registry | None = None,
    max_depth: int = _DEFAULT_MAX_DEPTH,
    max_visits: int = _DEFAULT_MAX_VISITS,
    include_chat_islands: bool = False,
) -> list[DiscoveredProject]:
    """Walk ``roots`` for ``<dir>/.xlii/project.json`` not already registered."""
    reg = registry or Registry.load()
    known = _registered_paths(reg)
    found: list[DiscoveredProject] = []
    seen_roots: set[str] = set()
    visits = 0

    for raw in roots:
        try:
            root = Path(raw).expanduser().resolve()
        except OSError:
            continue
        if not root.is_dir():
            continue
        spec = load_ignore_spec(root, list(DEFAULT_IGNORES))
        for dirpath, dirnames, _filenames in os.walk(root, topdown=True):
            visits += 1
            if visits > max_visits:
                return found
            current = Path(dirpath)
            try:
                depth = len(current.relative_to(root).parts)
            except ValueError:
                depth = 0
            if depth > max_depth:
                dirnames[:] = []
                continue

            rel_parent = (
                current.relative_to(root).as_posix()
                if current != root
                else ""
            )

            if PROJECT_DIR_NAME in dirnames:
                project_root = current
                key = str(project_root.resolve())
                if key not in seen_roots and key not in known:
                    if include_chat_islands or not _under_chat_island(project_root):
                        project = ProjectConfig.load(project_root)
                        if project is not None:
                            storage = (project.storage or "").strip() or (
                                "local" if project.local_only else "collections"
                            )
                            found.append(
                                DiscoveredProject(
                                    root=project_root,
                                    name=project.name,
                                    collection_id=project.collection_id or "",
                                    storage=storage,
                                    local_only=bool(project.local_only),
                                )
                            )
                            seen_roots.add(key)
                dirnames.remove(PROJECT_DIR_NAME)

            kept: list[str] = []
            for name in dirnames:
                if _should_prune_dir(name, rel_parent, spec):
                    continue
                kept.append(name)
            dirnames[:] = kept

    return found


def register_existing_project(
    project_root: Path,
    *,
    registry: Registry | None = None,
) -> RegistryEntry:
    """Upsert ``projects.json`` for an already-initialized tree."""
    project = ProjectConfig.load(project_root)
    if project is None:
        raise ValueError(f"not a loadable xlii project: {project_root}")
    reg = registry or Registry.load()
    entry = RegistryEntry(
        path=str(project.project_root.resolve()),
        collection_id=project.collection_id or "",
        name=project.name,
        created_at=project.created_at,
    )
    reg.upsert(entry)
    reg.save()
    return entry


def format_discovered_line(item: DiscoveredProject) -> str:
    coll = item.collection_id or "local-only"
    return (
        f"{item.root}  [dim]name={item.name} · {item.storage} · "
        f"collection={coll}[/dim]"
    )


def adopt_discovered_projects(
    items: list[DiscoveredProject],
    *,
    assume_yes: bool = False,
    prompt: Optional[Callable[[str], str]] = None,
) -> tuple[int, int]:
    """Interactive adopt. Returns (registered, skipped).

    Prompt answers: y/yes, n/no, a/all (register rest without asking), q/quit.
    """
    registered = 0
    skipped = 0
    adopt_all = assume_yes
    for item in items:
        if adopt_all:
            register_existing_project(item.root)
            registered += 1
            continue
        if prompt is None:
            skipped += 1
            continue
        line = format_discovered_line(item)
        answer = (prompt(
            f"\n[bold]Found xlii project[/bold]\n  {line}\n"
            "Register in projects.json? [y/N/a=all/q=quit] "
        ) or "").strip().lower()
        if answer in ("q", "quit"):
            break
        if answer in ("a", "all"):
            adopt_all = True
            register_existing_project(item.root)
            registered += 1
            continue
        if answer in ("y", "yes"):
            register_existing_project(item.root)
            registered += 1
        else:
            skipped += 1
    return registered, skipped


def default_scan_roots() -> list[Path]:
    """Sensible first pass: cwd, home, and ``~/projects`` when present."""
    from xlii.project_paths import user_home

    roots: list[Path] = []
    seen: set[str] = set()
    for raw in (Path.cwd(), user_home(), user_home() / "projects"):
        try:
            p = raw.expanduser().resolve()
        except OSError:
            continue
        key = str(p)
        if key in seen or not p.is_dir():
            continue
        seen.add(key)
        roots.append(p)
    return roots
