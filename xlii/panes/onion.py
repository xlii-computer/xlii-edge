"""``OnionPane`` — xlii's tor and its onion pages over ``onion://``
(proposals/onion-pages.md, the face panel).

``onion://``: one line for tor (running or not, both onions, the page server),
then every published page. ``onion://<slug>``: the page's versions, its
clients (with or without a pinned key), its answers (who, which choice, which
version, flags — never the text) and its payment block.

Actions **prefill** ``/page`` lines — a client link, a revoke, the answer read
in full, a key pin, the payment block, unpublish — so nothing writes from this
pane (the Commander Panel law). A client's link and an answer's text are shown
only by the command the owner runs.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.addressing import Address, Node
from xlii.addressing.builtins.onion import answer_line, detail, onion_address, overview, page_line, tor_line
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection
from xlii.panes.select import select_target

_EMPTY_HINTS = (
    "no pages yet: /page publish <a folder with an index.html>",
    "then /page deal <slug> --client <name> gives that client their own link",
)


class OnionPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="onion")
        self._head: list[str] = []
        self._leaves: list[dict[str, Any]] = []
        self._sel: int = 0
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    @property
    def slug(self) -> str:
        return self._address.key.strip()

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        self._reload()
        self._sel = 0
        target = select_target(select, self._address)
        if target:
            for i, leaf in enumerate(self._leaves):
                if leaf.get("key") == target:
                    self._sel = i
                    break

    def _reload(self) -> None:
        """Captions (``("caption", text)``) and selectable leaves, in order."""
        rows: list[dict[str, Any]] = []
        if not self.slug:
            ov = overview()
            rows.append({"caption": tor_line(ov)})
            if ov["pages"]:
                rows.append({"caption": "── pages ──"})
            rows += [{"kind": "page", "key": p["slug"], "text": page_line(p), "page": p} for p in ov["pages"]]
        else:
            d = detail(self.slug)
            if d is None:
                rows.append({"caption": f"onion://{self.slug}: no such page (unpublished?)"})
            else:
                rows.append({"caption": "── versions ──"})
                rows += [{"caption": f"v{v}{'  (current)' if v == d['current'] else ''}  sha256 {fp}"}
                         for v, fp in d["versions"]]
                rows.append({"caption": "── clients ──"})
                if d["clients"] is None:
                    rows.append({"caption": "not a deal yet — + client gives someone their own link"})
                for name, since in (d["clients"] or {}).items():
                    key = d["keys"].get(name)
                    rows.append({"kind": "client", "key": name, "detail": d,
                                 "text": f"{name} · since {since} · " + (f"key {key}" if key else "no key pinned")})
                if d["answers"]:
                    rows.append({"caption": "── answers (read one to see its text) ──"})
                rows += [{"kind": "answer", "key": a["id"], "answer": a, "text": answer_line(a)}
                         for a in reversed(d["answers"])]
                if d["payment"]:
                    pay = d["payment"]
                    rows.append({"caption": "── payment ──"})
                    rows.append({"kind": "payment", "key": "payment",
                                 "text": f"{pay['amount']} to {pay['address']} · ref {pay['reference']} · v{pay['version']}"})
        self._head = [r["caption"] for r in rows if "caption" in r]
        self._rows = rows
        self._leaves = [r for r in rows if "kind" in r]
        self._sel = min(self._sel, max(0, len(self._leaves) - 1))

    def render(self) -> Rendered:
        self._reload()
        title = "onion:// — tor and your onion pages" if not self.slug else f"onion://{self.slug[:8]}… — a page"
        if not self._leaves and not self.slug and len(self._rows) <= 1:
            rows = tuple(RenderedRow(text=t, address="", kind="caption")
                         for t in [*(r["caption"] for r in self._rows), *_EMPTY_HINTS])
            return Rendered(title=title, rows=rows, empty=True)
        out: list[RenderedRow] = []
        i = 0
        for r in self._rows:
            if "caption" in r:
                out.append(RenderedRow(text=r["caption"], address="", kind="caption"))
                continue
            addr = onion_address(r["key"]) if r["kind"] == "page" else onion_address(self.slug)
            out.append(RenderedRow(text=r["text"], address=addr, kind="leaf", selected=(i == self._sel),
                                   tone="system" if r["kind"] == "answer" and r["answer"].get("quarantined") else ""))
            i += 1
        return Rendered(title=title, rows=tuple(out), empty=False)

    def _current(self) -> Optional[dict[str, Any]]:
        return self._leaves[self._sel] if self._leaves else None

    def selection(self) -> Selection:
        cur = self._current()
        if cur is None:
            return Selection(node=None)
        addr = onion_address(cur["key"]) if cur["kind"] == "page" else onion_address(self.slug)
        return Selection(node=Node(address=addr, name=str(cur["key"]), kind="leaf",
                                   extra={"type": "onion", "row": cur["kind"]}))

    def actions(self) -> list[Action]:
        """The selection's own verb first — both hosts run actions()[0] on Enter."""
        here = onion_address(self.slug)
        publish = Action("publish", "+ page", Outcome(PREFILL, here, text="/page publish "))
        cur = self._current()
        if not self.slug:
            if cur is None:
                return [publish]
            s = cur["key"]
            return [
                Action("open", "Open", Outcome(NAVIGATE, address=onion_address(s))),
                Action("client", "+ client", Outcome(PREFILL, here, text=f"/page deal {s} --client ")),
                Action("links", "Client links", Outcome(PREFILL, here, text=f"/page deal {s}")),
                Action("answers", "Answers", Outcome(PREFILL, here, text=f"/page inbox {s}")),
                Action("update", "New version", Outcome(PREFILL, here, text=f"/page publish --update {s} ")),
                Action("unpublish", "Unpublish", Outcome(PREFILL, here, text=f"/page unpublish {s}")),
                publish,
            ]
        s = self.slug
        back = Action("back", "All pages", Outcome(NAVIGATE, address=onion_address()))
        add = Action("client", "+ client", Outcome(PREFILL, here, text=f"/page deal {s} --client "))
        if cur is None:
            return [add, back]
        if cur["kind"] == "client":
            name = cur["key"]
            acts = [Action("links", "Show link", Outcome(PREFILL, here, text=f"/page deal {s}")),
                    Action("revoke", "Revoke", Outcome(PREFILL, here, text=f"/page deal {s} --revoke {name}"))]
            if not cur["detail"]["keys"].get(name):
                acts.append(Action("pin", "Pin key", Outcome(PREFILL, here, text=f"/page key {s} {name} ")))
            return [*acts, add, back]
        if cur["kind"] == "answer":
            a = cur["answer"]
            acts = [Action("read", "Read", Outcome(PREFILL, here, text=f"/page inbox --show {a['id']}"))]
            if a.get("offered_key"):
                acts.append(Action("pin", "Pin offered key", Outcome(
                    PREFILL, here, text=f"/page key {s} {a['client']} --from-answer {a['id']}")))
            if a.get("choice") == "accept":
                acts.append(Action("pay", "Payment block", Outcome(
                    PREFILL, here, text=f"/page pay {s} --amount  --address ")))
            return [*acts, back]
        if cur["kind"] == "payment":
            return [Action("clear", "Clear payment", Outcome(PREFILL, here, text=f"/page pay {s} --clear")), back]
        return [back]

    def handle(self, key: str) -> bool:
        n = len(self._leaves)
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
        if 0 <= i < len(self._leaves):
            self._sel = i
            return True
        return False
