"""Click-path identity — dock generation vs the first-open overlay window.

The skins picker is a client-only occupant of a visual slot. The server never
mounts it. First click mousedown on that slot sends ``focus_slot`` against an
empty server occupant; the reply is ``pane_focus: ""`` (the close-dock signal).
That mismatch is ``STALE_OVERLAY_WINDOW``.

A separate family: ``ensure_pane`` rebuilds the Dock for a new sticky extra
(new pane objects) and skips rebuild when the pane is already packed. A
``pane_action`` captured against the pre-rebuild instance must not run on the
post-rebuild instance — ``STALE_DOCK_GEN_WINDOW``.
"""

from __future__ import annotations

from typing import Any, Optional

STALE_OVERLAY_WINDOW = "stale-overlay-vs-empty-slot-focus"
STALE_DOCK_GEN_WINDOW = "stale-dock-gen-vs-rebuilt-pane-instance"


def pane_action_is_stale(
    send_dock_gen: Any,
    live_dock_gen: Any,
    send_pane_iid: Any = "",
    live_pane_iid: Any = "",
) -> bool:
    """True when the click was sent against a different dock generation or pane instance."""
    if send_dock_gen is None or send_dock_gen == "":
        return False
    try:
        sg = int(send_dock_gen)
        lg = int(live_dock_gen)
    except (TypeError, ValueError):
        return False
    if sg != lg:
        return True
    send_iid = str(send_pane_iid or "")
    live_iid = str(live_pane_iid or "")
    if send_iid and live_iid and send_iid != live_iid:
        return True
    return False


def overlay_focus_is_stale(
    *,
    local_id: str,
    local_slot: str,
    server_slots: dict[str, str],
    resolve_pane: str,
) -> bool:
    """True when pane_focus occupancy does not name the client-only overlay.

    First-open skins: local_id=skins, local_slot=b, server b empty, resolve_pane="".
    """
    if not local_id:
        return False
    occupied = str((server_slots or {}).get(local_slot) or "")
    if occupied and occupied != local_id:
        return False
    return str(resolve_pane or "") != local_id


def overlay_visible_coupled_to_open_pane(
    local: Optional[dict[str, Any]], open_pane: Optional[str]
) -> bool:
    """The old client predicate. Empty pane_focus nulls open_pane → overlay gone."""
    return bool(local and open_pane == (local.get("id") if isinstance(local, dict) else getattr(local, "id", None)))


def overlay_is_open(local: Any) -> bool:
    """Overlay identity is the local panel itself, not the last server pane_focus."""
    if local is None:
        return False
    if isinstance(local, dict):
        return bool(local.get("id"))
    return bool(getattr(local, "id", None))
