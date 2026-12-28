"""``gdrive://<path>`` — Google Drive on the node network (read-only).

N3 of proposals/node-network.md. ``gdrive://`` is My Drive's root; a path walks
folders by name (``gdrive://Notes/2026/plan.txt``). Listing and reading go
through :mod:`xlii.gdrive` (OAuth sign-in, token refresh, Drive API v3). The
sign-in scope is ``drive.readonly``, so write / delete / mkdir refuse by name —
agents read by default; a write scope is a later owner decision. Google's own
formats (Docs, Sheets, Slides) read as their plain-text / CSV export.
"""

from __future__ import annotations

from urllib.parse import quote, unquote

from xlii.addressing import Address, Node, Resolution, ShellExport

__all__ = ["GdriveProvider"]

_READ_ONLY = "Google Drive is read-only here (signed in with drive.readonly)"


def _parts_of(address: Address) -> list[str]:
    return [unquote(part) for part in address.target.strip("/").split("/") if part]


class GdriveProvider:
    scheme = "gdrive"
    remote: bool = True

    @staticmethod
    def _g():
        from xlii import gdrive

        return gdrive

    def _addr(self, parts: list[str]) -> str:
        encoded = "/".join(quote(part, safe="") for part in parts)
        return f"gdrive://{encoded}" if parts else "gdrive://"

    def resolve(self, address: Address) -> Resolution:
        g = self._g()
        if not g.is_connected():
            return Resolution(ok=False, address=address, kind="gdrive",
                              reason="Google Drive is not connected — /remote gdrive connect")
        parts = _parts_of(address)
        if not parts:
            return Resolution(ok=True, address=address, kind="gdrive")
        try:
            g.resolve_parts(parts)
            return Resolution(ok=True, address=address, kind="gdrive")
        except (FileNotFoundError, g.GdriveError) as e:
            return Resolution(ok=False, address=address, kind="gdrive", reason=str(e))

    def stat(self, address: Address) -> Node:
        parts = _parts_of(address)
        if not parts:
            return Node(address="gdrive://", name="Google Drive", kind="container",
                        extra={"type": "cloud-drive"})
        item = self._g().resolve_parts(parts)
        return Node(address=self._addr(parts), name=item.name,
                    kind="container" if item.is_folder else "leaf", size=item.size,
                    extra={"type": "gdrive-file", "mime": item.mime})

    def list(self, address: Address) -> "list[Node]":
        g = self._g()
        parts = _parts_of(address)
        folder = "root" if not parts else g.resolve_parts(parts)
        if not isinstance(folder, str):
            if not folder.is_folder:
                raise NotADirectoryError(f"{self._addr(parts)}: a file — use cat")
            folder = folder.id
        nodes = [
            Node(address=self._addr(parts + [i.name]), name=i.name,
                 kind="container" if i.is_folder else "leaf", size=i.size,
                 extra={"type": "gdrive-file", "mime": i.mime})
            for i in g.list_folder(folder)
        ]
        return sorted(nodes, key=lambda n: (n.kind != "container", n.name.lower()))

    def read(self, address: Address) -> bytes:
        parts = _parts_of(address)
        if not parts:
            raise IsADirectoryError("gdrive://: My Drive — use ls")
        return self._g().read_parts(parts)

    def exists(self, address: Address) -> bool:
        g = self._g()
        if not g.is_connected():
            return False
        parts = _parts_of(address)
        if not parts:
            return True
        try:
            g.resolve_parts(parts)
            return True
        except (FileNotFoundError, g.GdriveError):
            return False

    def shell_export(self, address: Address) -> ShellExport:
        parts = _parts_of(address)
        if not parts:
            return ShellExport(kind="address")
        from pathlib import PurePosixPath

        path = "/".join(parts)
        return ShellExport(kind="content", content=self.read(address),
                           suffix=PurePosixPath(path).suffix or ".txt")

    def write(self, address: Address, data: bytes) -> None:
        raise PermissionError(_READ_ONLY)

    def delete(self, address: Address, recursive: bool = False) -> None:
        raise PermissionError(_READ_ONLY)

    def mkdir(self, address: Address) -> None:
        raise PermissionError(_READ_ONLY)
