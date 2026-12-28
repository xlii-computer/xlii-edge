"""``KeysPane`` — every credential socket, one directory (keys://).

Rows are SLOTS (plugin auth vars, gig provider keys) with a set/unset dot;
Enter opens the slot's DOOR — the closed form that stores it in the vault.
Keys never ride the input bar or the tape.
"""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.panes import NAVIGATE, Action, Outcome, Rendered, RenderedRow, Selection


class KeysPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="keys")
        self._rows: list[tuple[str, str]] = []   # (label, door address)
        self._captions: list[str] = []
        self._sel: int = 0
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        del select
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        self._reload()

    def _reload(self) -> None:
        from xlii.key_slots import info_counts, key_slots, management_row

        slots = key_slots()
        n_set = sum(1 for s in slots if s["set"])
        self._captions = [
            f"{n_set}/{len(slots)} keys set — a key enters through its form, "
            "lands in the vault, never rides chat",
        ]
        rows: list[tuple[str, str]] = []
        for s in slots:
            dot = "●" if s["set"] else "○"
            where = " (env)" if s.get("env_only") else ""
            rows.append((
                f"{dot} {s['env']}{where} · {s['kind']} {s['id']}",
                str(s["door"]),
            ))
        for label, n in info_counts():
            rows.append((f"● {label}: {n} set · managed by its own door", ""))
        if not rows:
            rows.append(("no key slots yet — install plugins or configure gigwork", ""))
        rows.append((management_row(), ""))
        self._rows = rows
        self._sel = min(self._sel, max(0, len(self._rows) - 1))

    def render(self) -> Rendered:
        self._reload()
        painted = [RenderedRow(text=line, address="", kind="caption")
                   for line in self._captions]
        painted.extend(
            RenderedRow(
                text=label,
                address=door or f"keys://{i}",
                kind="leaf",
                selected=(i == self._sel),
            )
            for i, (label, door) in enumerate(self._rows)
        )
        return Rendered(title="keys:// — credential sockets",
                        rows=tuple(painted), empty=False)

    def selection(self) -> Selection:
        return Selection(node=Node(
            address="keys://", name="keys", kind="container",
            extra={"type": "keys"},
        ))

    def actions(self) -> list[Action]:
        door = self._rows[self._sel][1] if self._rows else ""
        acts: list[Action] = []
        if door:
            acts.append(Action("open", "Store…", Outcome(NAVIGATE, address=door)))
        acts.append(Action("back", "Back", Outcome(NAVIGATE, address="home://")))
        return acts

    def handle(self, key: str) -> bool:
        if key == "down" and self._rows:
            self._sel = min(self._sel + 1, len(self._rows) - 1)
            return True
        if key == "up" and self._rows:
            self._sel = max(self._sel - 1, 0)
            return True
        return False

    def select_index(self, i: int) -> bool:
        if 0 <= i < len(self._rows):
            self._sel = i
            return True
        return False
