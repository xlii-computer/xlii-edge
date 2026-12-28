"""``lint://`` — the lint form (two-pointer fact-checker)."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


class LintProvider:
    scheme = "lint"

    def resolve(self, address: Address) -> Resolution:
        return Resolution(ok=True, address=address, kind="lint")

    def stat(self, address: Address) -> Node:
        return Node(
            address="lint://",
            name="lint",
            kind="container",
            extra={"type": "lint"},
        )

    def exists(self, address: Address) -> bool:
        return True

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError("lint://: open as a panel")

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
