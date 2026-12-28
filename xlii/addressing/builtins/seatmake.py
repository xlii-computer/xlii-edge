"""``seatmake://`` — hire-a-seat form."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


class SeatMakeProvider:
    scheme = "seatmake"

    def resolve(self, address: Address) -> Resolution:
        return Resolution(ok=True, address=address, kind="seatmake")

    def stat(self, address: Address) -> Node:
        return Node(
            address="seatmake://",
            name="hire a seat",
            kind="container",
            extra={"type": "seatmake"},
        )

    def exists(self, address: Address) -> bool:
        return True

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError("seatmake://: open as a panel")

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
