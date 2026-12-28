"""ArtifactsProvider — ``artifacts://``, the gallery of what xlii MADE.

The disk-backed sibling of ``locker://`` and its deliberate opposite (the crux
of tui-media-delivery P2): the **Tray** (locker) is files you *staged to send*
(session state, ``attached_files``); **Artifacts** is things *xlii generated*
(``.xlii/artifacts/`` on disk — /imagine renders, generate_image output, edits).
Do not conflate them again.

``artifacts://`` lists the store's media files newest-first; ``artifacts://<name>``
reads one. One place to look (owner, 2026-10-11: "i want the collapsed to one
spot feel"): the gallery also reads each seat's own area on the desk,
``.xlii/agents/<seat>/…`` (the DJ's clips), in place — nothing is copied or
linked — as ``artifacts://<seat>/<path>``, labelled by the seat that made it.
A seat's ``look/`` is its portrait, not something it made, and is left out. Reaches the project through the ambient session and degrades to an
empty container when there is none — a bare seat never crashes the address space.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from xlii.addressing import (
    Address,
    Node,
    Resolution,
    ShellExport,
)

# Media the gallery lists; bookkeeping files (last-session.json, video-*.json)
# never render as rows.
_AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac"}
_MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".webm", ".pdf"} | _AUDIO_SUFFIXES
_SEAT_SKIP = {"look"}          # a seat's own portrait, not something it made
_SEAT_FILES_MAX = 2000


def seat_files(agents: "Path | None") -> "list[tuple[str, Path, str]]":
    """``(seat/relpath, path, seat)`` for each media file under *agents*
    (``<desk>/.xlii/agents``), read in place; a seat's look/ is left out."""
    if agents is None or not agents.is_dir():
        return []
    out: list[tuple[str, Path, str]] = []
    try:
        seats = sorted(d for d in agents.iterdir() if d.is_dir() and not d.is_symlink())
    except OSError:
        return []
    for seat_dir in seats:
        for p in sorted(seat_dir.rglob("*")):
            if len(out) >= _SEAT_FILES_MAX:
                return out
            try:
                rel = p.relative_to(seat_dir)
            except ValueError:
                continue
            if (not p.is_file() or p.is_symlink() or p.suffix.lower() not in _MEDIA_SUFFIXES
                    or rel.parts[0] in _SEAT_SKIP):
                continue
            out.append((f"{seat_dir.name}/{rel.as_posix()}", p, seat_dir.name))
    return out


def seat_label(key: str) -> str:
    """A seat-area gallery key as its row reads: ``dj/clips/a.mp3`` →
    ``dj · clips/a.mp3``; a store name stays as it is."""
    seat, sep, rel = str(key).partition("/")
    return f"{seat} · {rel}" if sep and seat and rel else str(key)


def made_label(path: "Path | str", project_root: "Path | str | None" = None) -> str:
    """How a made file is named on a card, the way the gallery names it: a
    seat's own file as ``dj · clips/a.mp3`` (the desk's
    ``.xlii/agents/<seat>/`` or the seat's home ``~/.xlii/agents/<seat>/``),
    the store's as ``.xlii/artifacts/a.png``, anything else by its short path."""
    p = Path(str(path))
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p
    roots: list[Path] = []
    if project_root:
        roots.append(Path(str(project_root)) / ".xlii" / "agents")
    from xlii.project_paths import xlii_user_root

    roots.append(xlii_user_root() / "agents")
    for root in roots:
        try:
            rel = resolved.relative_to(root.resolve())
        except (ValueError, OSError):
            continue
        if len(rel.parts) >= 2:
            return seat_label(rel.as_posix())
    if project_root:
        try:
            return resolved.relative_to(Path(str(project_root)).resolve()).as_posix()
        except (ValueError, OSError):
            pass  # outside the desk: the short path below
    from xlii.user_places import short_path

    return short_path(str(resolved))


def _kind_for(path: Path) -> str:
    suf = path.suffix.lower()
    if suf in _AUDIO_SUFFIXES:
        return "audio"
    if suf in (".mp4", ".webm"):
        return "video"
    if suf == ".pdf":
        return "pdf"
    return "image"


class ArtifactsProvider:
    scheme = "artifacts"

    def resolve(self, address: Address) -> Resolution:
        name = address.target.strip()
        if not name:
            return Resolution(ok=True, address=address, kind="artifacts")
        ok = self._file(name) is not None
        return Resolution(ok=ok, address=address, kind="artifacts",
                          reason="" if ok else f"no artifact {name!r}")

    def stat(self, address: Address) -> Node:
        name = address.target.strip()
        if not name:
            return Node(address="artifacts://", name="artifacts", kind="container")
        p = self._file(name)
        extra = {}
        if p is not None:
            st = p.stat()
            extra = {"type": _kind_for(p), "path": str(p),
                     "bytes": st.st_size, "mtime": st.st_mtime}
        return Node(address=str(address), name=name, kind="leaf", extra=extra)

    def list(self, address: Address) -> "list[Node]":
        if address.target.strip():
            return []
        out: list[tuple[float, Node]] = []
        for key, p, maker in self._entries():
            st = p.stat()
            extra = {"type": _kind_for(p), "path": str(p), "bytes": st.st_size, "mtime": st.st_mtime}
            if maker:
                extra["maker"] = maker
            out.append((st.st_mtime, Node(address=f"artifacts://{key}", name=key, kind="leaf", extra=extra)))
        return [n for _m, n in sorted(out, key=lambda t: t[0], reverse=True)]

    def read(self, address: Address) -> bytes:
        name = address.target.strip()
        if not name:
            raise IsADirectoryError("artifacts://: the gallery root — use ls")
        p = self._file(name)
        if p is None:
            raise FileNotFoundError(f"artifacts://{name}: no such artifact")
        return p.read_bytes()

    def exists(self, address: Address) -> bool:
        name = address.target.strip()
        return True if not name else self._file(name) is not None

    def shell_export(self, address: Address) -> ShellExport:
        name = address.target.strip()
        if not name:
            root = self._root()
            if root is None or not root.is_dir():
                return ShellExport(kind="address")
            return ShellExport(kind="path", path=root)
        p = self._file(name)
        if p is None:
            raise FileNotFoundError(f"artifacts://{name}: no such artifact")
        return ShellExport(kind="path", path=p)

    # ---- the store ---- #

    @staticmethod
    def _root() -> Optional[Path]:
        """The live project's artifacts dir, via the ambient session; None on a
        bare seat (no session / no project) — callers degrade to empty."""
        from xlii.active_session import active_session

        sess = active_session()
        root = getattr(getattr(sess, "project", None), "project_root", None)
        if root is None:
            return None
        from xlii.artifacts import artifacts_dir
        return artifacts_dir(Path(root))

    @classmethod
    def _files(cls) -> "list[Path]":
        root = cls._root()
        if root is None or not root.is_dir():
            return []
        try:
            files = [p for p in root.iterdir()
                     if p.is_file() and p.suffix.lower() in _MEDIA_SUFFIXES]
        except OSError:
            return []
        return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)

    @staticmethod
    def _agents_root() -> Optional[Path]:
        """``<desk>/.xlii/agents`` — the seats' own areas on the live desk."""
        from xlii.active_session import active_session

        root = getattr(getattr(active_session(), "project", None), "project_root", None)
        return None if root is None else Path(root) / ".xlii" / "agents"

    @classmethod
    def _seat_files(cls) -> "list[tuple[str, Path, str]]":
        """``(seat/relpath, path, seat)`` for each media file a seat made in its
        own area, read in place; a seat's look/ is left out."""
        return seat_files(cls._agents_root())

    @classmethod
    def _entries(cls) -> "list[tuple[str, Path, str]]":
        """Every gallery entry: the store's files, then the seats' own."""
        return [(p.name, p, "") for p in cls._files()] + cls._seat_files()

    @classmethod
    def _file(cls, name: str) -> Optional[Path]:
        # Containment: a name that escapes the store or a seat's area resolves to nothing.
        if ".." in name.split("/") or name.startswith("/") or "\\" in name:
            return None
        if "/" in name:
            return next((p for key, p, _m in cls._seat_files() if key == name), None)
        return next((p for p in cls._files() if p.name == name), None)
