"""``daemonsetup://`` — remote phone + daemon setup panel."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


class DaemonSetupProvider:
    scheme = "daemonsetup"

    def resolve(self, address: Address) -> Resolution:
        return Resolution(ok=True, address=address, kind="daemonsetup")

    def stat(self, address: Address) -> Node:
        return Node(
            address="daemonsetup://",
            name="remote & phone",
            kind="container",
            extra={"type": "daemonsetup"},
        )

    def exists(self, address: Address) -> bool:
        return True

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError("daemonsetup://: open as a panel")

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
