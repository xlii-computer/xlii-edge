"""``roster://`` — house seats as a browseable list."""

from __future__ import annotations

from xlii.addressing import Address, Node, Resolution, ShellExport
from xlii.roster import format_roster_list, format_seat_show, load_roster


class RosterProvider:
    """``roster://`` lists every seat in ``roster.json``; ``roster://<name>`` reads one.

    Read-only through the VFS. Hiring and edits go through ``/seat add|edit|rm``
    (the Commander Panel law). Missing or empty roster lists empty.
    """

    scheme = "roster"

    def resolve(self, address: Address) -> Resolution:
        name = address.key.strip()
        if not name:
            return Resolution(ok=True, address=address, kind="roster")
        ok = name in load_roster().seats
        return Resolution(
            ok=ok,
            address=address,
            kind="roster",
            reason="" if ok else f"no seat {name!r}",
        )

    def stat(self, address: Address) -> Node:
        name = address.key.strip()
        return Node(
            address=str(address),
            name=name or "roster",
            kind="container" if not name else "leaf",
            extra={"type": "seat"},
        )

    def list(self, address: Address) -> list[Node]:
        if address.key.strip():
            return []
        roster = load_roster()
        return [
            Node(
                address=f"roster://{name}",
                name=name,
                kind="leaf",
                extra={"type": "seat"},
            )
            for name in sorted(roster.seats)
        ]

    def read(self, address: Address) -> bytes:
        roster = load_roster()
        name = address.key.strip()
        if not name:
            return (format_roster_list(roster) + "\n").encode()
        seat = roster.seats.get(name)
        if seat is None:
            raise FileNotFoundError(f"roster://{name}: no seat")
        return (format_seat_show(seat) + "\n").encode()

    def exists(self, address: Address) -> bool:
        name = address.key.strip()
        return True if not name else name in load_roster().seats

    def shell_export(self, address: Address) -> ShellExport:
        del address
        return ShellExport(kind="address")
