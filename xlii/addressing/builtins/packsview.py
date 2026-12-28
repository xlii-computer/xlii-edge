"""``packs://`` — every lint pack you can see (stock, desk, drafts, samples)."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


class PacksProvider:
    scheme = "packs"

    def resolve(self, address: Address) -> Resolution:
        return Resolution(ok=True, address=address, kind="packs")

    def stat(self, address: Address) -> Node:
        return Node(
            address="packs://",
            name="lint packs",
            kind="container",
            extra={"type": "packs"},
        )

    def exists(self, address: Address) -> bool:
        return True

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError("packs://: open as a panel")

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
