"""``KeyFormPane`` — the closed store form for one key slot.

Mounts ``keyform://<ns>/<ENV_VAR>``; the face paints the srcdoc from
:func:`xlii.key_slots.key_form_spec`. The generic half of the jev.set gem.
"""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.panes import NAVIGATE, Action, Outcome, Rendered, RenderedRow, Selection


class KeyFormPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="keyform")
        self._ns: str = ""
        self._env: str = ""
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        del select
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        parts = [p for p in self._address.target.strip().split("/") if p]
        self._ns = parts[0] if parts else ""
        self._env = parts[1] if len(parts) > 1 else ""

    def render(self) -> Rendered:
        from xlii.key_slots import key_form_spec

        spec = key_form_spec(self._ns, self._env)
        rows = (RenderedRow(
            text=f"store {self._ns}.{self._env} — face form only "
                 "(keys never ride the input bar)",
            address="", kind="caption"),)
        return Rendered(title=f"keyform:// — {self._env or 'key'}",
                        rows=rows, empty=False, form=spec)

    def selection(self) -> Selection:
        return Selection(node=Node(
            address=str(self._address), name=self._env or "key",
            kind="leaf", extra={"type": "keyform"},
        ))

    def actions(self) -> list[Action]:
        return [Action("back", "Back to keys", Outcome(NAVIGATE, address="keys://"))]

    def handle(self, key: str) -> bool:
        del key
        return False
