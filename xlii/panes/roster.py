"""``RosterPane`` — a read-only list of house seats over ``roster://``.

One row per seat: the owner's hired agents first, then the SYSTEM AGENTS
(stork, doctor, howie — core seats that ship with every install) grouped at
the bottom in the lighter ``system`` tone. Actions **prefill**
``/seat show|edit|rm`` (no Remove on a system agent); + agent opens
``seatmake://``. Nothing writes ``roster.json`` from this pane. The face
paints the same seats as cards (``xlii/roster_form.py``); the TUI keeps rows.
"""

from __future__ import annotations

from typing import Optional

from xlii.addressing import Address, Node
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection
from xlii.panes.select import select_target
from xlii.roster import is_dark, load_roster
from xlii.stock_seats import is_core_seat


_NO_HIRED_HINT = (
    "(no hired agents yet — + agent here, or /chat stork and describe the job)"
)

_EMPTY_HINTS = (
    "(no seats — empty roster)",
    'Add your first agent: + agent here, or /seat add <name> --role "..." — '
    'it starts working when you chat with it or Mojo assigns it',
    "Seats give Mojo staff to delegate to (assign_seat opens when the roster is non-empty).",
)


def _cards() -> Optional[dict]:
    """The face's wall of seat cards (``roster_form``, face-panels-modern F0).
    The TUI ignores ``Rendered.form`` and keeps the rows above; a card wall
    that fails to build leaves the face on the rows too."""
    try:
        from xlii.roster_form import form_spec

        return form_spec()
    except Exception:  # noqa: BLE001 — the rows still paint
        return None


class RosterPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="roster")
        self._names: list[str] = []
        self._roles: dict[str, str] = {}
        self._hire: dict[str, str] = {}
        self._brain: dict[str, str] = {}
        self._cap: dict[str, str] = {}
        self._meter: str = "LIVE"
        self._system: set[str] = set()
        self._sel: int = 0
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        self._address = address if isinstance(address, Address) else Address.parse(address)
        self._reload()
        self._sel = 0
        target = select_target(select, self._address)
        if target:
            for i, name in enumerate(self._names):
                if name == target or select == f"roster://{name}":
                    self._sel = i
                    break

    def _reload(self) -> None:
        roster = load_roster()
        hired = sorted(n for n in roster.seats if not is_core_seat(n))
        system = sorted(n for n in roster.seats if is_core_seat(n))
        self._names = hired + system  # leaf order == row order (select_index)
        self._system = set(system)
        self._roles = {n: roster.seats[n].role for n in self._names}
        self._hire = {n: roster.seats[n].hire for n in self._names}
        self._brain = {n: roster.seats[n].brain for n in self._names}
        self._cap = {n: roster.seats[n].cap for n in self._names}
        self._meter = "DARK" if is_dark() else "LIVE"
        if self._names:
            self._sel = min(self._sel, len(self._names) - 1)
        else:
            self._sel = 0

    def render(self) -> Rendered:
        self._reload()
        n = len(self._names)
        n_sys = len(self._system)
        sys_part = f" ({n_sys} system)" if n_sys else ""
        title = f"roster:// — {n} seat(s){sys_part} · house {self._meter}"
        if not self._names:
            rows = tuple(
                RenderedRow(text=line, address="", kind="caption")
                for line in _EMPTY_HINTS
            )
            return Rendered(title=title, rows=rows, empty=True, form=_cards())
        rows = []
        if not (set(self._names) - self._system):
            rows.append(RenderedRow(text=_NO_HIRED_HINT, address="", kind="caption"))
        for i, name in enumerate(self._names):
            if name in self._system and (i == 0 or self._names[i - 1] not in self._system):
                rows.append(RenderedRow(text="── system agents ──", address="",
                                        kind="caption"))
            role = self._roles.get(name, "")
            text = (
                f"{name:<12} idle  {role}  "
                f"{self._hire.get(name, 'read')} {self._brain.get(name, 'pool')} "
                f"{self._cap.get(name, 'worker')}"
            )
            rows.append(
                RenderedRow(
                    text=text,
                    address=f"roster://{name}",
                    kind="leaf",
                    selected=(i == self._sel),
                    tone="system" if name in self._system else "",
                )
            )
        return Rendered(title=title, rows=tuple(rows), empty=False, form=_cards())

    def selection(self) -> Selection:
        if not self._names:
            return Selection(node=None)
        name = self._names[self._sel]
        return Selection(
            node=Node(
                address=f"roster://{name}",
                name=name,
                kind="leaf",
                extra={"type": "seat"},
            )
        )

    def actions(self) -> list[Action]:
        acts: list[Action] = [
            Action(
                "hire",
                "+ agent",
                Outcome(NAVIGATE, address="seatmake://"),
            ),
        ]
        if not self._names:
            return acts
        name = self._names[self._sel]
        addr = f"roster://{name}"
        acts.extend([
            Action("show", "Show", Outcome(PREFILL, addr, text=f"/seat show {name}")),
            Action("edit", "Edit", Outcome(PREFILL, addr, text=f"/seat edit {name} ")),
            # panel-hub H4 (§6): attach / detach this seat's voice on the code rail.
            Action("overlay", "Code overlay", Outcome(PREFILL, addr, text=f"/seat overlay {name}")),
        ])
        if name not in self._system:  # system agents ship with xlii
            acts.append(Action("rm", "Remove", Outcome(PREFILL, addr, text=f"/seat rm {name}")))
        return acts

    def handle(self, key: str) -> bool:
        if not self._names:
            return False
        if key == "down":
            self._sel = min(self._sel + 1, len(self._names) - 1)
            return True
        if key == "up":
            self._sel = max(self._sel - 1, 0)
            return True
        if key == "home":
            self._sel = 0
            return True
        if key == "end":
            self._sel = len(self._names) - 1
            return True
        return False

    def apply_value(self, address: str, value: str) -> bool:
        """The cards' one in-place change (face-panels-modern F1): a seat's voice
        preset, ``roster://<name>/voice`` → one of ``code_overlay.VOICE_PRESETS``
        or ``""`` (none). Anything else — another field, a free-form value, a
        ceremony field — is refused here and stays a prefill on the line."""
        from xlii.code_overlay import VOICE_PRESETS
        from xlii.roster import RosterError, seat_edit

        rest = str(address or "").removeprefix("roster://").strip("/")
        name, _, field = rest.partition("/")
        value = (value or "").strip()
        if field != "voice" or not name or (value and value not in VOICE_PRESETS):
            return False
        try:
            seat_edit(name, {"overlay": value})
        except RosterError:
            return False
        return True

    def select_index(self, i: int) -> bool:
        """Select the seat at leaf ordinal ``i``. Returns True if in range."""
        if 0 <= i < len(self._names):
            self._sel = i
            return True
        return False
