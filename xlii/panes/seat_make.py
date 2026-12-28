"""``SeatMakePane`` — Tools → New-seat form."""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection


class SeatMakePane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="seatmake")
        self._rows: list[tuple[str, str]] = []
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
        from xlii.seat_form import form_spec

        spec = form_spec()
        self._spec = spec
        self._captions = ["add runs /seat add — lands in the transcript"]
        rows: list[tuple[str, str]] = [("seed /seat add", "/seat add ")]
        try:
            from xlii.stock_seats import STOCK_SEATS

            for n, sp in sorted(STOCK_SEATS.items()):
                quoted = sp.role.replace('"', "'")
                rows.append((f"stock: {n} — {sp.tagline}",
                             f'/seat add {n} --role "{quoted}"'))
        except Exception:
            pass  # a stock cast that will not import leaves the seed row alone; the pane still works
        self._rows = rows
        self._sel = min(self._sel, max(0, len(self._rows) - 1))

    def render(self) -> Rendered:
        self._reload()
        painted = [
            RenderedRow(text=line, address="", kind="caption")
            for line in self._captions
        ]
        painted.extend(
            RenderedRow(
                text=label,
                address=f"seatmake://{i}",
                kind="leaf",
                selected=(i == self._sel),
            )
            for i, (label, _seed) in enumerate(self._rows)
        )
        return Rendered(
            title="seatmake:// — new seat",
            rows=tuple(painted),
            empty=False,
            form=getattr(self, "_spec", None),
        )

    def selection(self) -> Selection:
        return Selection(node=Node(
            address="seatmake://",
            name="new seat",
            kind="container",
            extra={"type": "seatmake"},
        ))

    def actions(self) -> list[Action]:
        seed = self._rows[self._sel][1] if self._rows else "/seat add "
        return [
            Action("seed", "Seed", Outcome(PREFILL, "seatmake://", text=seed)),
            Action("back", "Back to roster", Outcome(NAVIGATE, address="roster://")),
        ]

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
