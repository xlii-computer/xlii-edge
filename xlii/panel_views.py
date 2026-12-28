"""Panel views — where each panel was most recently left, per hole (panel-hub H0).

The panel hub's third rule (proposals/panel-hub.md §3): a button reopens a
panel where it was most recently left — one saved view per panel address per
hole (the project's own tape), never a snapshot of the panel's contents. This
module is the mechanic under that rule, with no UI of its own: a small store
keyed by panel address holding the panel's last VIEW (mounted address,
selection, filter, scroll), persisted beside the hole tape
(``hole_tape_dir`` → ``<project_root>/.xlii/panel_views.json``).

Who calls it: the Dock (``xlii/panes/dock.py``). A slot's view is saved when
a panel LEAVES the slot (another panel opens there, a caller-built pane is
placed over it, the dock is rebuilt, the surface unmounts) and restored when a
panel is ENTERED at the same address. Navigating within a panel — drilling a
folder, stepping back to its parent — never touches the store; only entering
and leaving do, so stepping up can't spring you back into the folder you just
left.

Laws:

* Never raises into a pane open or close. A missing, corrupt, or unwritable
  store means the panel opens fresh; a saved view whose address no longer
  resolves is forgotten, not retried.
* Islands and the Home desk have no hole (``hole_tape_dir`` is ``None``): their
  store is memory-only for the process — same behaviour, nothing on disk,
  nothing minted inside an install tree.
* Kernel module. It duck-types the pane (``address`` · ``selection()`` ·
  ``mount(address, select=)``) and never imports ``xlii.panes``. A pane that
  grows a filter or scroll position exposes ``view_state() -> dict`` and
  ``apply_view_state(dict)``; today's panes contribute selection only, and
  the two extra fields ride along for when they do.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.atomicio import write_text_atomic

STORE_NAME = "panel_views.json"
STORE_VERSION = 1
MAX_VIEWS = 64  # one hole rarely has this many panels; bound the file anyway


def panel_views_path(project: Any) -> Optional[Path]:
    """The hole's panel-view store, beside its tape — ``None`` when the desk has
    no hole (persona island, Home/scratch, howie's stand-in desk)."""
    from xlii.project_paths import hole_tape_dir

    tape = hole_tape_dir(project)
    if tape is None:
        return None
    return tape.parent / STORE_NAME


def panel_key(address: Any) -> str:
    """The store key for a panel: its entry address as a plain string."""
    return str(address or "").strip()


@dataclass(frozen=True)
class PanelView:
    """Where a panel was left: the address it had mounted, what was selected,
    and (when the pane exposes them) its filter text and scroll position."""

    address: str
    select: str = ""
    filter: str = ""
    scroll: int = 0
    at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "select": self.select,
            "filter": self.filter,
            "scroll": int(self.scroll),
            "at": float(self.at),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["PanelView"]:
        """A view from stored JSON, or ``None`` for anything malformed."""
        if not isinstance(raw, dict):
            return None
        address = raw.get("address")
        if not isinstance(address, str) or not address.strip():
            return None
        select = raw.get("select", "")
        filt = raw.get("filter", "")
        try:
            scroll = int(raw.get("scroll", 0) or 0)
        except (TypeError, ValueError):
            scroll = 0
        try:
            at = float(raw.get("at", 0.0) or 0.0)
        except (TypeError, ValueError):
            at = 0.0
        return cls(
            address=address.strip(),
            select=select if isinstance(select, str) else "",
            filter=filt if isinstance(filt, str) else "",
            scroll=max(0, scroll),
            at=at,
        )


def capture_view(pane: Any) -> Optional[PanelView]:
    """The pane's current view, or ``None`` when it has no address to remember."""
    address = panel_key(getattr(pane, "address", None))
    if not address:
        return None
    select = ""
    try:
        select = str(getattr(pane.selection(), "address", "") or "")
    except Exception:  # noqa: BLE001 — a pane without a live selection saves its address alone
        select = ""
    filt, scroll = "", 0
    getter = getattr(pane, "view_state", None)
    if callable(getter):
        try:
            extra = dict(getter() or {})
            filt = str(extra.get("filter", "") or "")
            scroll = max(0, int(extra.get("scroll", 0) or 0))
        except Exception:  # noqa: BLE001 — the optional half never blocks the save
            filt, scroll = "", 0
    return PanelView(address=address, select=select, filter=filt, scroll=scroll, at=time.time())


def apply_view_state(pane: Any, view: PanelView) -> bool:
    """Hand the optional filter/scroll half back to a pane that takes it."""
    if not (view.filter or view.scroll):
        return False
    setter = getattr(pane, "apply_view_state", None)
    if not callable(setter):
        return False
    try:
        setter({"filter": view.filter, "scroll": int(view.scroll)})
        return True
    except Exception:  # noqa: BLE001 — selection already restored; the extras are best-effort
        return False


class PanelViewStore:
    """One hole's saved panel views, keyed by panel address.

    ``path=None`` is a memory-only store (no hole to persist beside). Loads
    lazily and tolerantly; writes atomically and never raises."""

    def __init__(self, path: "Path | str | None") -> None:
        self.path: Optional[Path] = Path(path) if path else None
        self._views: Optional[dict[str, PanelView]] = None

    @classmethod
    def for_project(cls, project: Any) -> "PanelViewStore":
        return cls(panel_views_path(project))

    @property
    def persistent(self) -> bool:
        return self.path is not None

    # --- reading ---------------------------------------------------------------

    def _load(self) -> dict[str, PanelView]:
        if self._views is not None:
            return self._views
        views: dict[str, PanelView] = {}
        if self.path is not None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = None
            body = raw.get("views") if isinstance(raw, dict) else None
            if isinstance(body, dict):
                for key, item in body.items():
                    view = PanelView.from_dict(item)
                    if isinstance(key, str) and key.strip() and view is not None:
                        views[key.strip()] = view
        self._views = views
        return views

    def reload(self) -> None:
        """Drop the cache; the next read comes from disk."""
        self._views = None

    def get(self, key: Any) -> Optional[PanelView]:
        return self._load().get(panel_key(key))

    def keys(self) -> list[str]:
        return list(self._load().keys())

    # --- writing ---------------------------------------------------------------

    def put(self, key: Any, view: PanelView) -> bool:
        """Remember *view* under *key*. Returns whether it reached disk (a
        memory-only or unwritable store still remembers for the process)."""
        k = panel_key(key)
        if not k:
            return False
        views = self._load()
        views[k] = view
        if len(views) > MAX_VIEWS:
            for old in sorted(views, key=lambda kk: views[kk].at)[: len(views) - MAX_VIEWS]:
                views.pop(old, None)
        return self._flush()

    def forget(self, key: Any) -> bool:
        """Drop the view under *key* (a stale one, or a panel left at its fresh root)."""
        views = self._load()
        if views.pop(panel_key(key), None) is None:
            return False
        return self._flush()

    def _flush(self) -> bool:
        if self.path is None:
            return False
        payload = {
            "version": STORE_VERSION,
            "views": {k: v.to_dict() for k, v in sorted(self._load().items())},
        }
        try:
            write_text_atomic(self.path, json.dumps(payload, indent=1, sort_keys=True) + "\n")
            return True
        except Exception:  # noqa: BLE001 — an unwritable hole never breaks a pane open/close
            return False


def bind_dock(dock: Any, project: Any) -> Optional[PanelViewStore]:
    """Give *dock* the store for *project*'s hole (memory-only when there is none).
    Best-effort: a dock without ``set_view_store`` or a store that fails to
    build leaves the dock as it was."""
    try:
        store = PanelViewStore.for_project(project)
        dock.set_view_store(store)
        return store
    except Exception:  # noqa: BLE001
        return None


# --- panel-hub H1: the fold-back row -----------------------------------------
#
# When a panel folds back (the user asks while it is open, or collapses it),
# exactly one row lands on the tape at that point: ``↩ <label>``, a POINTER to
# the panel address (H0 reopens it where it was left), never a snapshot. On
# disk it is an empty turn carrying the system mark ``panel:<address>`` in the
# hole tape — the same files the tape is seeded from, so a replayed tape
# re-renders the row; model history and /ref never see it (transcript.py).

PANEL_MARK = "panel:"


def panel_mark(address: Any) -> str:
    return PANEL_MARK + panel_key(address)


def panel_address_from_marks(marks: Any) -> str:
    """The address of the first ``panel:`` mark, or ``""``."""
    for m in marks or ():
        m = str(m or "")
        if m.startswith(PANEL_MARK) and m[len(PANEL_MARK):].strip():
            return m[len(PANEL_MARK):].strip()
    return ""


def is_panel_turn(turn: Any) -> bool:
    """An empty turn whose only job is a ``panel:`` mark (H1's fold-back row)."""
    return (
        not str(getattr(turn, "user", "") or "").strip()
        and not str(getattr(turn, "assistant", "") or "").strip()
        and bool(panel_address_from_marks(getattr(turn, "marks", ())))
    )


def panel_label(address: Any) -> str:
    """The hub's own label for the panel behind *address* (``HOME_CATALOG``),
    else the scheme name — ``↩ Lint``, ``↩ Files``, ``↩ roster``."""
    addr = panel_key(address)
    scheme = addr.split("://", 1)[0].lower() if addr else ""
    if not scheme:
        return "panel"
    try:
        from xlii.home_catalog import HOME_CATALOG

        for entry in HOME_CATALOG:
            tsch = str(getattr(entry, "target", "") or "").split("://", 1)[0].lower()
            if tsch == scheme or getattr(entry, "pane", "") == scheme or getattr(entry, "slug", "") == scheme:
                return str(getattr(entry, "label", "") or scheme)
    except Exception:  # noqa: BLE001 — a label is cosmetic
        pass
    return {"file": "Files", "mark": "Bookmarks"}.get(scheme, scheme)


def panel_row(address: Any) -> dict[str, str]:
    """The in-memory / wire shape of the fold-back row (``role: panel``)."""
    addr = panel_key(address)
    pane = ""
    try:
        from xlii.home_catalog import pane_id_for_address

        pane = pane_id_for_address(addr) or ""
    except Exception:  # noqa: BLE001
        pane = ""
    return {"role": "panel", "address": addr, "label": panel_label(addr), "pane": pane}


def panel_row_from_turn(turn: Any) -> Optional[dict[str, str]]:
    """The tape row for a fold-back turn, or ``None`` for an ordinary turn."""
    addr = panel_address_from_marks(getattr(turn, "marks", ())) if is_panel_turn(turn) else ""
    return panel_row(addr) if addr else None


def write_panel_return(turns_dir: "Path | None", address: Any) -> Optional[Path]:
    """Persist the fold-back row beside the hole's turns. ``None`` turns_dir
    (island / Home desk) → nothing on disk, the in-memory tape keeps it."""
    if turns_dir is None or not panel_key(address):
        return None
    try:
        from xlii.transcript import write_turn

        return write_turn(Path(turns_dir), "", "", marks=[panel_mark(address)])
    except Exception:  # noqa: BLE001 — a tape row never breaks the turn it precedes
        return None


__all__ = [
    "PANEL_MARK",
    "is_panel_turn",
    "panel_address_from_marks",
    "panel_label",
    "panel_mark",
    "panel_row",
    "panel_row_from_turn",
    "write_panel_return",
    "MAX_VIEWS",
    "STORE_NAME",
    "PanelView",
    "PanelViewStore",
    "apply_view_state",
    "bind_dock",
    "capture_view",
    "panel_key",
    "panel_views_path",
]
