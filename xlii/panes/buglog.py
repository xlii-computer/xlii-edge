"""``BuglogPane`` — the book over ``buglog://`` (proposals/buglog.md B0).

Kept rows, then drafts, then the newest closed ones, one line each (id ·
kind · status · filer · project · count · head). Actions **prefill**
``/buglog`` lines — keep, close, export, a new row — so nothing writes the
book from this pane (the Commander Panel law); a row opens
``buglog://<id>`` in the viewer.
"""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.addressing.builtins.buglog import buglog_address
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection
from xlii.panes.select import select_target

_EMPTY_HINTS = (
    "(the buglog is empty)",
    "/buglog <text> files a bug; /buglog gripe <text> and /buglog note <text> the other kinds.",
    "The report mark at the end of the face's footer files a draft with the look and your last actions.",
)
_CLOSED_SHOWN = 10


class BuglogPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="buglog")
        self._rows: list[dict] = []
        self._closed: list[dict] = []
        self._sel: int = 0
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        self._reload()
        self._sel = 0
        target = select_target(select, self._address)
        if target:
            for i, r in enumerate(self._leaves()):
                if r["id"] == target.lower():
                    self._sel = i
                    break

    def _reload(self) -> None:
        from xlii.buglog import list_rows

        rows = list_rows()
        self._rows = ([r for r in rows if r.get("status") == "kept"]
                      + [r for r in rows if r.get("status") == "draft"])
        self._closed = list_rows(status="closed")[:_CLOSED_SHOWN]
        self._sel = min(self._sel, max(0, len(self._leaves()) - 1))

    def _leaves(self) -> list[dict]:
        return self._rows + self._closed

    def render(self) -> Rendered:
        from xlii.buglog import count, row_line

        self._reload()
        c = count()
        title = f"buglog:// — {c['open']} kept · {c['drafts']} drafts · {c['closed']} closed"
        leaves = self._leaves()
        if not leaves:
            rows = tuple(RenderedRow(text=line, address="", kind="caption") for line in _EMPTY_HINTS)
            return Rendered(title=title, rows=rows, empty=True)
        out: list[RenderedRow] = []
        i = 0
        for heading, part in (("kept", [r for r in self._rows if r.get("status") == "kept"]),
                              ("drafts", [r for r in self._rows if r.get("status") == "draft"]),
                              (f"closed (newest {_CLOSED_SHOWN})", self._closed)):
            if not part:
                continue
            out.append(RenderedRow(text=f"── {heading} ──", address="", kind="caption"))
            for r in part:
                out.append(RenderedRow(text=row_line(r), address=buglog_address(r["id"]), kind="leaf",
                                       selected=(i == self._sel),
                                       tone="system" if r.get("status") != "kept" else ""))
                i += 1
        return Rendered(title=title, rows=tuple(out), empty=False)

    def _current(self) -> Optional[dict]:
        leaves = self._leaves()
        return leaves[self._sel] if leaves else None

    def selection(self) -> Selection:
        cur = self._current()
        if cur is None:
            return Selection(node=None)
        return Selection(node=Node(address=buglog_address(cur["id"]), name=cur["id"], kind="leaf",
                                   extra={"type": "buglog", "status": cur.get("status")}))

    def actions(self) -> list[Action]:
        """The selection's own verb first — both hosts run actions()[0] on Enter."""
        new = Action("add", "+ bug", Outcome(PREFILL, "buglog://", text="/buglog "))
        cur = self._current()
        if cur is None:
            return [new]
        rid = cur["id"]
        addr = buglog_address(rid)
        acts = [Action("open", "Open", Outcome(NAVIGATE, address=addr))]
        if cur.get("status") == "draft":
            acts.append(Action("keep", "Keep", Outcome(PREFILL, addr, text=f"/buglog keep {rid}")))
        if cur.get("status") != "closed":
            acts.append(Action("close", "Close", Outcome(PREFILL, addr, text=f"/buglog close {rid}")))
        acts.append(Action("export", "Export", Outcome(PREFILL, addr, text=f"/buglog export {rid}")))
        acts.append(new)
        return acts

    def handle(self, key: str) -> bool:
        n = len(self._leaves())
        if not n:
            return False
        if key == "down":
            self._sel = min(self._sel + 1, n - 1)
            return True
        if key == "up":
            self._sel = max(self._sel - 1, 0)
            return True
        if key == "home":
            self._sel = 0
            return True
        if key == "end":
            self._sel = n - 1
            return True
        return False

    def select_index(self, i: int) -> bool:
        if 0 <= i < len(self._leaves()):
            self._sel = i
            return True
        return False
