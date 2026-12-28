"""``EvalGridPane`` — Tools → Evaluate grid (the calibrated spreadsheet).

The face paints the closed HTML form (``xlii.grid_form``); the TUI shows
the captions and a seed line (the grid's engine — the ``evaluate`` tool /
``/plugin call jev.rank`` — works from any surface; the grid is the desk's
visual skin over it).
"""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection


class EvalGridPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="evalgrid")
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
        from xlii.grid_form import form_spec

        self._spec = form_spec()
        self._captions = [
            "rows = items · columns = axes · cells = calibrated score + confidence",
            "one evaluator call per axis — verdicts are numbers, never prose",
        ]
        self._rows = [
            ("seed a rank call", "/plugin call jev.rank items='' axis=''"),
        ]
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
                address=f"evalgrid://{i}",
                kind="leaf",
                selected=(i == self._sel),
            )
            for i, (label, _seed) in enumerate(self._rows)
        )
        return Rendered(
            title="evalgrid:// — evaluate grid",
            rows=tuple(painted),
            empty=False,
            form=getattr(self, "_spec", None),
        )

    def selection(self) -> Selection:
        return Selection(node=Node(
            address="evalgrid://",
            name="evaluate grid",
            kind="container",
            extra={"type": "evalgrid"},
        ))

    def actions(self) -> list[Action]:
        seed = self._rows[self._sel][1] if self._rows else ""
        return [
            Action("seed", "Seed", Outcome(PREFILL, "evalgrid://", text=seed)),
            Action("back", "Back", Outcome(NAVIGATE, address="home://")),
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
