"""``LintPane`` — Tools → Lint (the two-pointer fact-checker).

The face paints the closed HTML form (``xlii.lint_form``); the TUI shows the
captions and a seed line (the engine — the ``lint`` builtin tool — works from
any surface; the form is the desk's visual skin over it).
"""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection


class LintPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="lint")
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
        from xlii.lint import comparisons
        from xlii.lint_form import form_spec

        self._spec = form_spec()
        self._captions = [
            "two pointers: the artifact + the check (blank = inferred)",
            "closed rules first; the evaluator judges only the residue",
            "checks: " + ", ".join(comparisons()),
        ]
        self._rows = [
            ("seed a lint call", "/lint "),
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
                address=f"lint://{i}",
                kind="leaf",
                selected=(i == self._sel),
            )
            for i, (label, _seed) in enumerate(self._rows)
        )
        return Rendered(
            title="lint:// — fact-check an artifact",
            rows=tuple(painted),
            empty=False,
            form=getattr(self, "_spec", None),
        )

    def selection(self) -> Selection:
        return Selection(node=Node(
            address="lint://",
            name="lint",
            kind="container",
            extra={"type": "lint"},
        ))

    def actions(self) -> list[Action]:
        seed = self._rows[self._sel][1] if self._rows else ""
        return [
            Action("seed", "Seed", Outcome(PREFILL, "lint://", text=seed)),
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
