"""``router://`` — the coding router as one page (proposals/coding-router.md R3).

``router://`` reads the router's card: who it is on for, the mode, each lane
(signed in · found · cooling until hh:mm · signed out · missing), the prefer
rows and the limits. Read-only here — the settings change through ``/seat
edit <conductor> --router…`` and the router pane, both through
:func:`xlii.coding_router.apply_change`.
"""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport


def router_lines() -> list[str]:
    """The router's card, one line each (the sitting's config, else config.json)."""
    from xlii.coding_router import live_cfg, status_lines

    return status_lines(live_cfg())


class RouterProvider:
    scheme = "router"

    def resolve(self, address: Address) -> Resolution:
        if address.key.strip() or address.subpath:
            return Resolution(ok=False, address=address, kind="router",
                              reason=f"router://{address.target}: the router is one page — router://")
        return Resolution(ok=True, address=address, kind="router")

    def stat(self, address: Address) -> Node:
        return Node(address=str(address), name="router", kind="container", extra={"type": "router"})

    def list(self, address: Address) -> list[Node]:
        del address
        return []

    def read(self, address: Address) -> bytes:
        if address.key.strip() or address.subpath:
            raise FileNotFoundError(f"router://{address.target}: no such page")
        return ("\n".join(router_lines()) + "\n").encode()

    def exists(self, address: Address) -> bool:
        return not (address.key.strip() or address.subpath)

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
