"""``keys://`` + ``keyform://`` — credential sockets and their store forms."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


class _FormishProvider:
    scheme = ""
    _name = ""

    def resolve(self, address: Address) -> Resolution:
        return Resolution(ok=True, address=address, kind=self.scheme)

    def stat(self, address: Address) -> Node:
        return Node(
            address=f"{self.scheme}://",
            name=self._name,
            kind="container",
            extra={"type": self.scheme},
        )

    def exists(self, address: Address) -> bool:
        return True

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        raise IsADirectoryError(f"{self.scheme}://: open as a panel")

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")


class KeysProvider(_FormishProvider):
    scheme = "keys"
    _name = "credential sockets"


class KeyFormProvider(_FormishProvider):
    scheme = "keyform"
    _name = "store a key"

    def stat(self, address: Address) -> Node:
        # Preserve the target (ns/ENV) — the dock mounts the pane at the
        # STAT'd node address, and a bare root loses the slot.
        target = address.target.strip().strip("/")
        return Node(
            address=f"keyform://{target}" if target else "keyform://",
            name=target or "store a key",
            kind="container",
            extra={"type": "keyform"},
        )
