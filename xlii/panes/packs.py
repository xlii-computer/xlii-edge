"""``PacksPane`` — every lint pack you can see, over ``packs://``.

Sections: the stock packs that ship with xlii, the current desk's active
packs (``.xlii/packs/``), drafts waiting for ``/promote``
(``.xlii/packs/drafts/``), and the shipped samples. Read from disk on every
render, so what's in the works is visible session to session. Open shows
the pack file; Promote (on a draft) prefills ``/promote <name>``. Nothing
here writes a pack.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.addressing import Address, Node
from xlii.panes import (
    NAVIGATE,
    PREFILL,
    RETARGET_SLOT,
    Action,
    Outcome,
    Rendered,
    RenderedRow,
    Selection,
)

_SECTIONS = (
    ("stock", "stock — ships with xlii"),
    ("project", "this desk — active"),
    ("drafts", "drafts — inactive until /promote"),
    ("samples", "samples — try one: lint sample:<name>"),
)
_EMPTY = {
    "project": "(no packs on this desk — /promote a draft, or /chat mason)",
    "drafts": "(no drafts — mason writes them to .xlii/packs/drafts/)",
}


def _desk_root() -> Any:
    """The owner's desk: the room's work desk first (a seat room keeps
    state.project on the island), else the sitting project."""
    try:
        from xlii.active_session import active_session

        state = active_session()
    except Exception:
        return None
    if state is None:
        return None
    desk = (getattr(getattr(state, "agent", None), "lab_project", None)
            or getattr(state, "project", None))
    return getattr(desk, "project_root", None)


class PacksPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="packs")
        self._items: list[dict[str, Any]] = []   # leaf rows, in render order
        self._inv: dict[str, list[dict[str, Any]]] = {}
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
        self._sel = 0

    def _reload(self) -> None:
        from xlii.lint import pack_inventory

        try:
            self._inv = pack_inventory(_desk_root())
        except Exception:
            self._inv = {}
        self._items = [row for key, _ in _SECTIONS for row in self._inv.get(key, [])]
        if self._items:
            self._sel = min(self._sel, len(self._items) - 1)
        else:
            self._sel = 0

    def render(self) -> Rendered:
        self._reload()
        inv = self._inv
        n_draft = len(inv.get("drafts", []))
        title = (f"packs:// — {len(inv.get('stock', []))} stock · "
                 f"{len(inv.get('project', []))} active · {n_draft} draft(s)")
        rows: list[RenderedRow] = []
        i = 0
        for key, caption in _SECTIONS:
            rows.append(RenderedRow(text=f"── {caption} ──", address="", kind="caption"))
            section = inv.get(key, [])
            if not section and key in _EMPTY:
                rows.append(RenderedRow(text=_EMPTY[key], address="", kind="caption"))
            for row in section:
                kind = row.get("kind", "")
                text = f"{row['id']:<28} {kind}".rstrip()
                rows.append(RenderedRow(
                    text=text, address=f"file://{row['path']}", kind="leaf",
                    selected=(i == self._sel),
                    tone="" if row.get("ok", True) else "removed",
                ))
                i += 1
        return Rendered(title=title, rows=tuple(rows), empty=not self._items)

    def _current(self) -> Optional[dict[str, Any]]:
        if not self._items:
            return None
        return self._items[self._sel]

    def selection(self) -> Selection:
        row = self._current()
        if row is None:
            return Selection(node=None)
        return Selection(node=Node(address=f"file://{row['path']}", name=row["id"],
                                   kind="leaf", extra={"type": "pack"}))

    def actions(self) -> list[Action]:
        acts: list[Action] = [
            Action("form", "Lint form", Outcome(NAVIGATE, address="lint://")),
        ]
        row = self._current()
        if row is None:
            return acts
        addr = f"file://{row['path']}"
        acts.insert(0, Action("open", "Open", Outcome(RETARGET_SLOT, addr)))
        if row.get("where") == "draft":
            acts.insert(1, Action("promote", "Promote",
                                  Outcome(PREFILL, addr, text=f"/promote {row['id']}")))
        return acts

    def handle(self, key: str) -> bool:
        if not self._items:
            return False
        if key == "down":
            self._sel = min(self._sel + 1, len(self._items) - 1)
            return True
        if key == "up":
            self._sel = max(self._sel - 1, 0)
            return True
        if key == "home":
            self._sel = 0
            return True
        if key == "end":
            self._sel = len(self._items) - 1
            return True
        return False

    def select_index(self, i: int) -> bool:
        """Select the pack at leaf ordinal ``i``. Returns True if in range."""
        if 0 <= i < len(self._items):
            self._sel = i
            return True
        return False
