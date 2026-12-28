"""``evalgrid://`` — the evaluate-grid form (calibrated spreadsheet)."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


class EvalGridProvider:
    scheme = "evalgrid"

    def resolve(self, address: Address) -> Resolution:
        return Resolution(ok=True, address=address, kind="evalgrid")

    def stat(self, address: Address) -> Node:
        return Node(
            address="evalgrid://",
            name="evaluate grid",
            kind="container",
            extra={"type": "evalgrid"},
        )

    def exists(self, address: Address) -> bool:
        return True

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError("evalgrid://: open as a panel")

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
