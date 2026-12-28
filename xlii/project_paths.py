"""Shared project-path resolution + jail.

One jail, multiple sinks: `/edit --file` and `/browse` both resolve user-supplied
paths through here so a single rule decides what counts as "inside the project"
(edit-command.md Phase 2 / project-browser.md path conventions). Relative paths
resolve against the live shell cwd when it is inside the project, else against the
project root; the result is always confined to the root.

`/upload` and `/locker` are deliberately NOT routed here — they are the OS-wide
producers for arbitrary files (a screenshot on the Desktop), which by design are
not jailed to a project.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


class PathOutsideProject(ValueError):
    """Raised when a resolved path escapes the project root."""

    def __init__(self, raw: str, root: Path):
        super().__init__(f"path escapes project root: {raw!r}")
        self.raw = raw
        self.root = root


def scratch_store_root() -> Path:
    """User-level scratch desk store: ``~/.xlii/scratch`` (home/named desks).

    Distinct from per-project ``.xlii/scratch/tool-output/``. Path.home() lives
    here (the designated path seam) so callers do not open a path_home contract
    violation.
    """
    return (xlii_user_root() / "scratch").resolve()


def user_home() -> Path:
    """The user's home directory (``~``).

    Kernel code must not call :func:`pathlib.Path.home` directly — route through
    this seam so ``scripts/check_contracts.py`` can enforce the ratchet.
    """
    return Path.home().resolve()


def agent_home(seat: str) -> Path:
    """A seat's own private area: ``~/.xlii/agents/<seat>/``. Stable across
    runs and independent of the ticket's workplace (which, for a Home-desk
    house job, is a throwaway temp dir). Where a seat keeps what is its own —
    the DJ's setlists, the office seat's notepads — read and, for an
    agent_desk seat, written, and nowhere else (proposals/agent-desk.md)."""
    return (xlii_user_root() / "agents" / (seat_slug(seat or "agent") or "agent")).resolve()


def seat_slug(seat: str) -> str:
    """A seat's name as its area folders spell it: lowercase, every character
    but a letter, a digit, ``-`` and ``_`` a ``-`` ('' for no name). One rule
    for ``~/.xlii/agents/<seat>/`` and for comparing an area's folder with the
    seat that opens it (``seat_caps.seat_area_refusal``)."""
    return "".join(c if (c.isalnum() or c in "-_") else "-" for c in (seat or "").strip().lower())


def instrument_state_root() -> Path:
    """Where a launched instrument's door and ledger live: ``~/.xlii/instruments``
    (``<id>.sock`` and ``<id>.json``). Durable, not /tmp (tmpfs here, wiped
    on reboot), so the next sitting finds a player the last one left playing
    and attaches to it instead of starting a second (proposals/instruments.md,
    owner 2026-10-10)."""
    return (xlii_user_root() / "instruments").resolve()


def xlii_user_root() -> Path:
    """User-level xlii state root: ``~/.xlii`` (browser profiles, chat, etc.)."""
    return (user_home() / ".xlii").resolve()


def is_home_desk_project(project) -> bool:
    """True when *project* is the durable 7am home desk (``scratch/home``).

    That desk holds config under ``~/.xlii/scratch/home``; the shell roams
    :func:`Path.home`, not the config directory.
    """
    if project is None:
        return False
    name = (getattr(project, "name", "") or "").strip().lower()
    if name == "scratch/home":
        return True
    root = getattr(project, "project_root", None)
    if root is None:
        return False
    try:
        return Path(root).resolve() == (scratch_store_root() / "home").resolve()
    except OSError:
        return False


def hole_tape_dir(project) -> Optional[Path]:
    """The single source of truth for a project's OWN talk tape ("the hole").

    Tape coherency (2026-09-20): the FACE talk tape is per-project — each project
    you go down (a "hole") owns its conversation view. Seed, persist, and reset
    all resolve the tape location through HERE so the view you see, what gets
    written, and what ``/reset`` clears always agree.

    Returns ``<project_root>/.xlii/turns`` for a real project. Returns ``None``
    for a ``chat/<name>`` persona ISLAND (its project_root IS the persona store,
    so callers use the persona's own ``turns_dir``) and for the Home/scratch
    unbound desk (no project hole to own a tape). The persona MEMORY store
    (``search_project``) is a separate, cross-project concern — never this.
    """
    if project is None:
        return None
    # Persona island: the persona's own store is the tape — signal fallback.
    try:
        from xlii.persona import persona_id_from_project_name

        if persona_id_from_project_name(getattr(project, "name", "") or ""):
            return None
    except Exception:
        pass  # a persona layer that will not import means no island check; the project rule below decides
    # Home/scratch is the unbound trunk desk, not a hole.
    if is_home_desk_project(project):
        return None
    # howie's stand-in desk for a non-project install (site-packages): never
    # a hole — nothing may mint .xlii/ inside an install tree.
    if getattr(project, "self_desk", False):
        return None
    root = getattr(project, "project_root", None)
    if root is None:
        return None
    try:
        return (Path(root) / ".xlii" / "turns").resolve()
    except OSError:
        return None


def scratch_home_roam_cwd(project) -> Optional[Path]:
    """Shell cwd for the home desk: ``~`` (config stays under the desk).

    Named desks (``scratch/<other>``) return ``None`` — keep cwd at the desk.
    """
    if not is_home_desk_project(project):
        return None
    try:
        return user_home()
    except OSError:
        return None


def within_root(root: Path, cand: Path) -> bool:
    """Is `cand` inside `root`? Resolves BOTH sides so a symlinked or
    un-normalized root (git worktrees, macOS /tmp) can neither defeat the jail nor
    wrongly trip it for a legitimate in-tree path."""
    try:
        cand.resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def resolve_project_path(raw: str, root: Path, *, cwd: Optional[Path] = None) -> Path:
    """Resolve `raw` to an absolute path jailed to `root`.

    Absolute paths are taken as-is (then jailed). Relative paths resolve against
    `cwd` when `cwd` is inside `root`, else against `root`. Raises
    :class:`PathOutsideProject` if the resolved path escapes the root.
    """
    root = Path(root)
    p = Path(raw).expanduser()
    if p.is_absolute():
        cand = p.resolve()
    else:
        base = root
        if cwd is not None and within_root(root, Path(cwd)):
            base = Path(cwd)
        cand = (base / p).resolve()
    if not within_root(root, cand):
        raise PathOutsideProject(raw, root)
    return cand


def expand_shell_path(raw: str) -> Path:
    """``expanduser`` + ``expandvars`` for paths crossing tool boundaries.

    Refuses when ``$`` remains so callers never ``mkdir`` a literal ``$HOME/…``
    segment under the desk home.
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty path")
    expanded = os.path.expandvars(os.path.expanduser(text))
    if "$" in expanded:
        raise ValueError(
            f"path has an unexpanded variable: {raw!r} "
            "(use ~ or an absolute path)"
        )
    return Path(expanded)


def resolve_adopt_path(
    raw: str,
    *,
    shell_cwd: "Path | str | None" = None,
    selected: "Path | str | None" = None,
) -> "tuple[Optional[Path], str]":
    """Resolve a folder to *adopt* as an xlii project.

    Existing directory only — this is not ``mkdir``. Relative names resolve
    against the desk's ``shell_cwd`` (Home roams ``~``), never the process
    cwd. Bare ``.`` / empty uses *selected* (Files focus) then ``shell_cwd``.
    Refuses ``~`` and the Home desk store. Returns ``(path, "")`` or
    ``(None, reason)``.
    """
    text = (raw or "").strip()
    if text.startswith("file://"):
        text = text[7:]
    if text in ("", ".", "./"):
        cand = Path(selected).expanduser() if selected else None
        if cand is None or not cand.exists():
            cand = Path(str(shell_cwd)).expanduser() if shell_cwd else None
        if cand is None:
            return None, "need a folder — select one in Files, or type ~/path"
    else:
        try:
            p = expand_shell_path(text)
        except ValueError as e:
            return None, str(e)
        if not p.is_absolute():
            base = Path(str(shell_cwd)).expanduser() if shell_cwd else user_home()
            p = base / p
        cand = p
    try:
        cand = cand.resolve()
    except OSError as e:
        return None, f"can't resolve {text or raw!r}: {e}"
    if cand.is_file():
        cand = cand.parent
    if not cand.is_dir():
        return None, f"no folder at {cand} — adopt an existing directory"
    try:
        home = user_home()
        if cand == home:
            return None, "won't adopt your home directory — pick the project folder"
        desk = (scratch_store_root() / "home").resolve()
        if cand == desk:
            return None, "that's the Home desk itself — pick another folder"
    except OSError:
        # Can't stat home or the desk root — skip these two "don't adopt this"
        # guards rather than block an otherwise legitimate adopt.
        pass
    return cand, ""


def xdg_data_home() -> Path:
    """``$XDG_DATA_HOME`` or ``~/.local/share`` — desktop entries, GVFS, app data."""
    raw = os.environ.get("XDG_DATA_HOME", "").strip()
    return Path(raw) if raw else Path.home() / ".local" / "share"


def xdg_config_home() -> Path:
    """``$XDG_CONFIG_HOME`` or ``~/.config`` — the file manager's bookmarks live here."""
    raw = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return Path(raw) if raw else Path.home() / ".config"


def systemd_user_unit_dir() -> Path:
    """Where systemd looks for a user's own units: ``$XDG_CONFIG_HOME/systemd/user``
    (``xlii job runner install``, proposals/durable-jobs.md J2)."""
    return xdg_config_home() / "systemd" / "user"


def launch_agents_dir() -> Path:
    """A macOS user's launchd agents: ``~/Library/LaunchAgents``."""
    return user_home() / "Library" / "LaunchAgents"


def gemini_config_dir() -> Path:
    """Antigravity's user config, ``~/.gemini/config`` — its ``skills/`` and
    ``plugins/<name>/skills/`` (the App and IDE; antigravity.google/docs/skills,
    /docs/plugins), read by xlii/skills.py as imports."""
    return Path.home() / ".gemini" / "config"


def antigravity_cli_dir() -> Path:
    """The Antigravity CLI's (``agy``) own user dir, ``~/.gemini/antigravity-cli``
    — its ``skills/`` and ``plugins/<name>/skills/`` (antigravity.google/docs/skills)."""
    return Path.home() / ".gemini" / "antigravity-cli"
