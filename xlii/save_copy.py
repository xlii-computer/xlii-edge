"""Save a copy somewhere normal — the owner's ``/save`` and the face's Save.

Owner, 2026-10-12: a clip the DJ cut and sent sat at
``/tmp/xlii-outbox-…/delivered/…mp3`` — "strange to reach", gone when the face
closes, and they wanted it in another app. ``save_copy`` puts a COPY of a file
in one of the user's places (``user_places``: Downloads, Music, …) or a folder
they name, and returns where it landed.

- A new file, never a replaced one: the copy is created exclusively
  (``O_CREAT | O_EXCL | O_NOFOLLOW``), so a name already there — a file or a
  symlink — is never followed or overwritten; the copy takes ``name-2.ext``,
  ``name-3.ext``, … instead.
- The source must be a regular file, opened without following a link (a
  folder, a FIFO, a device, a symlink is refused).
- The copy never carries exec bits (mode & 0o666).
- Never into: home itself, a hidden folder under home (``~/.ssh``,
  ``~/.config/…``; ``~/.local/bin`` and ``~/.config/autostart`` by name), any
  ``.xlii/`` folder, xlii's config dir (``seat_caps.refuse_path``) or a seat's
  area (``<desk>/.xlii/agents/``, ``~/.xlii/agents/``).

This is the OWNER's action — a typed or approved ``/save`` line, a click on the
face — so it may write in the owner's folders. It is never a seat tool: a seat
proposes the ``/save`` line (``propose_play line=…``) and the owner approves.

``resolve_owner_file`` finds the file a bare name means: this sitting's
delivered files first (the outbox's ``delivered/`` — the bytes the owner was
shown), then the way ``/seat look`` looks (shell cwd, desk,
``.xlii/artifacts/``), then the seats' own areas (the artifacts gallery's
listing). A path is that file and nothing else.
"""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "SaveRefused",
    "owner_file_bases",
    "resolve_owner_file",
    "resolve_save_folder",
    "save_copy",
    "save_places",
]

_MAX_TRIES = 1000
DEFAULT_PLACE = "downloads"


class SaveRefused(ValueError):
    """A save that will not happen; the message is the owner's one line."""


def save_places() -> "list[dict]":
    """``[{key, label}]`` — the user's places that exist on this box, in the
    order a person looks for them (the face's Save menu)."""
    from xlii.user_places import user_places

    return [{"key": r["key"], "label": r["label"]} for r in user_places()]


def _seat_area_roots(project_root: "Path | str | None") -> "list[Path]":
    from xlii.project_paths import xlii_user_root

    roots = [xlii_user_root() / "agents"]
    if project_root:
        roots.append(Path(str(project_root)) / ".xlii" / "agents")
    return roots


def _inside(child: Path, parent: Path) -> bool:
    try:
        parent = parent.resolve()
    except OSError:
        return False
    return child == parent or child.is_relative_to(parent)


def _refused_place(resolved: Path, project_root: "Path | str | None") -> "str | None":
    """Why *resolved* is not a folder to save into, or None. Named first, so
    the reason reads: home itself, a program folder, a login folder, any
    hidden folder under home, any ``.xlii`` folder, the config dir, a seat's
    area."""
    from xlii.project_paths import user_home
    from xlii.seat_caps import refuse_path

    home = user_home()
    try:
        home = home.resolve()
    except OSError:
        pass
    if resolved == home:
        return "your home folder itself is not a place to save into — name a folder in it"
    if ".xlii" in resolved.parts:
        return "a .xlii folder is xlii's own, not a place to save into"
    if resolved.is_relative_to(home):
        rel = resolved.relative_to(home).parts
        if rel[:2] == (".local", "bin"):
            return "~/.local/bin holds programs you run — not a place to save into"
        if rel[:2] == (".config", "autostart"):
            return "~/.config/autostart runs at login — not a place to save into"
        hidden = next((part for part in rel if part.startswith(".")), None)
        if hidden is not None:
            return f"~/{hidden} is a hidden folder — not a place to save into"
    if refuse_path(resolved):
        return "xlii's config dir is not a place to save into"
    for root in _seat_area_roots(project_root):
        if _inside(resolved, root):
            return "a seat's area is not a place to save into"
    return None


def resolve_save_folder(
    where: str = "",
    *,
    base: "Path | str | None" = None,
    project_root: "Path | str | None" = None,
) -> Path:
    """The folder *where* names: a place name (``music``, ``my pictures``),
    else a folder path (``~`` expanded; a relative one is taken from *base*).
    Empty means Downloads. Raises :class:`SaveRefused`."""
    from xlii.user_places import is_place_name, place_label, place_path

    raw = str(where or "").strip() or DEFAULT_PLACE
    if is_place_name(raw):
        found = place_path(raw)
        if found is None:
            raise SaveRefused(f"no {place_label(raw)} folder on this box — name a folder instead")
        folder = Path(found)
    else:
        folder = Path(os.path.expanduser(raw))
        if not folder.is_absolute():
            if base is None:
                raise SaveRefused(f"{raw}: a relative folder needs a desk — give the full path")
            folder = Path(str(base)) / folder
    try:
        resolved = folder.resolve()
    except OSError as e:
        raise SaveRefused(f"{raw}: {e.strerror or e}") from None
    if not resolved.exists():
        raise SaveRefused(f"no such folder: {folder}")
    if not resolved.is_dir():
        raise SaveRefused(f"not a folder: {folder}")
    why = _refused_place(resolved, project_root)
    if why:
        raise SaveRefused(f"{folder}: {why}")
    return resolved


_COMPOUND = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz", ".tar.lzma", ".tar.z")


def _candidates(name: str):
    """``name``, then ``stem-2.ext``, ``stem-3.ext``…; a compound suffix
    (``.tar.gz``) stays whole and a dotfile keeps its name (``.bashrc-2``)."""
    low = name.lower()
    compound = next((c for c in _COMPOUND if low.endswith(c) and len(name) > len(c)), "")
    if compound:
        stem, suffix = name[: -len(compound)], name[-len(compound):]
    else:
        stem, suffix = Path(name).stem, Path(name).suffix   # .bashrc: stem .bashrc, no suffix
    yield name
    for n in range(2, _MAX_TRIES + 1):
        yield f"{stem}-{n}{suffix}"


def save_copy(
    src: "Path | str",
    where: str = "",
    *,
    base: "Path | str | None" = None,
    project_root: "Path | str | None" = None,
    expect: "tuple[int, str] | None" = None,
) -> Path:
    """Copy *src* into the folder *where* names (a place or a folder; empty
    is Downloads) as a NEW file and return its path. A taken name becomes
    ``name-2.ext``, ``name-3.ext``…; nothing there is ever replaced and a
    link there is never followed. The source is opened without following a
    link and must be a regular file; the copy keeps its times, never exec
    bits. With *expect* ``(size, sha256)`` the bytes must still be those, or
    the copy is removed and refused. Raises :class:`SaveRefused`."""
    source = Path(os.path.expanduser(str(src)))
    try:
        st = os.lstat(source)
    except OSError:
        raise SaveRefused(f"no such file: {source}") from None
    if stat.S_ISLNK(st.st_mode):
        raise SaveRefused(f"a link, not a file: {source}")
    if not stat.S_ISREG(st.st_mode):
        raise SaveRefused(f"not a regular file: {source}")
    folder = resolve_save_folder(where, base=base, project_root=project_root)

    try:
        in_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        raise SaveRefused(f"cannot read {source.name}: {e.strerror or e}") from None
    try:
        fst = os.fstat(in_fd)
        if not stat.S_ISREG(fst.st_mode):
            raise SaveRefused(f"not a regular file: {source}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        dest: Optional[Path] = None
        out_fd = -1
        for name in _candidates(source.name):
            cand = folder / name
            try:
                out_fd = os.open(cand, flags, 0o600)
            except FileExistsError:
                continue
            except OSError as e:
                raise SaveRefused(f"cannot write in {folder}: {e.strerror or e}") from None
            dest = cand
            break
        if dest is None:
            raise SaveRefused(f"{source.name}: {_MAX_TRIES} copies already in {folder}")
        h = hashlib.sha256()
        size = 0
        try:
            with os.fdopen(in_fd, "rb", closefd=False) as fin, os.fdopen(out_fd, "wb") as fout:
                while True:
                    chunk = fin.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    size += len(chunk)
                    fout.write(chunk)
                fout.flush()
                os.fchmod(fout.fileno(), stat.S_IMODE(fst.st_mode) & 0o666)
                os.utime(fout.fileno(), ns=(fst.st_atime_ns, fst.st_mtime_ns))
            if expect is not None and (size, h.hexdigest()) != tuple(expect):
                raise SaveRefused(f"{source.name} changed since it was sent — not saved")
        except (OSError, SaveRefused) as e:
            try:
                os.unlink(dest)                       # the half copy is ours: we created it
            except OSError:
                pass
            if isinstance(e, SaveRefused):
                raise
            raise SaveRefused(f"cannot write {dest}: {e.strerror or e}") from None
        return dest
    finally:
        os.close(in_fd)


# --------------------------------------------------------------------------- #
# what a bare name means
# --------------------------------------------------------------------------- #


def owner_file_bases(state: Any) -> "list[Path]":
    """Where the owner's bare file name is looked for, in order: the desk's
    shell cwd (after a ``/cd``), the project root, the desk's
    ``.xlii/artifacts/`` — never the process's cwd (``/seat look``'s rule)."""
    project = getattr(state, "project", None)
    bases = [getattr(state, "shell_cwd", None), getattr(project, "project_root", None)]
    xli = getattr(project, "xli_dir", None)
    if xli:
        bases.append(Path(str(xli)) / "artifacts")
    return [Path(str(b)) for b in bases if b]


def _delivered_dir(state: Any) -> Optional[Path]:
    sess = getattr(getattr(state, "agent", None), "session", None)
    outbox = getattr(sess, "outbox_dir", None)
    return Path(str(outbox)) / "delivered" if outbox else None


def _regular(p: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(p).st_mode)
    except OSError:
        return False


def resolve_owner_file(name: str, state: Any) -> "tuple[Optional[Path], list[str], bool]":
    """``(path, looked_in, shadowed)`` for the file *name* means. A path
    (absolute or ``~``) is that file and nothing else. A bare name is looked
    for in this sitting's delivered files FIRST (the bytes the owner was
    shown), then :func:`owner_file_bases`, then the seats' own areas
    (``dj/clips/a.mp3``, ``clips/a.mp3`` or ``a.mp3``). *shadowed* is True
    when a delivered file won over a file of the same name elsewhere.
    *looked_in* names where a miss looked."""
    raw = str(name or "").strip()
    if not raw:
        return None, [], False
    expanded = os.path.expanduser(raw)
    if os.path.isabs(expanded):
        p = Path(expanded)
        return (p if p.is_file() else None), [str(p.parent)], False
    looked: list[str] = []
    elsewhere = [b / expanded for b in owner_file_bases(state)]
    done = _delivered_dir(state)
    if done is not None and "/" not in expanded:
        looked.append("this sitting's delivered files")
        cand = done / expanded
        if _regular(cand):
            return cand, looked, any(e.is_file() for e in elsewhere) or bool(_seat_hits(expanded, state))
    for cand in elsewhere:
        looked.append(str(cand.parent))
        if cand.is_file():
            return cand, looked, False
    root = getattr(getattr(state, "project", None), "project_root", None)
    if root:
        looked.append("the seats' areas")
        hits = _seat_hits(expanded, state)
        if len(hits) == 1:
            return hits[0], looked, False
        if len(hits) > 1:
            from xlii.addressing.builtins.artifacts import made_label

            raise SaveRefused(f"{raw} names {len(hits)} files — say which: "
                              + ", ".join(made_label(h, root) for h in hits[:5]))
    return None, list(dict.fromkeys(looked)), False


def _seat_hits(name: str, state: Any) -> "list[Path]":
    root = getattr(getattr(state, "project", None), "project_root", None)
    if not root:
        return []
    from xlii.addressing.builtins.artifacts import seat_files

    rows = seat_files(Path(str(root)) / ".xlii" / "agents")
    want = name.strip("/")
    if "/" in want:                                   # dj/clips/a.mp3, or clips/a.mp3 in any seat's area
        hits = [p for key, p, _seat in rows if key == want]
        if not hits:
            hits = [p for key, p, _seat in rows if key.split("/", 1)[1] == want]
        return hits
    return [p for _key, p, _seat in rows if p.name == want]   # a bare name: every seat's file of that name
