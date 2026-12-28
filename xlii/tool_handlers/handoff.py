"""``hand_to`` — a seat points the owner at another seat (owner 2026-10-25).

Iris answered "that is a howie job" and the owner had to switch to Howie and
paste her whole refusal by hand. A seat that means another seat's hands fit
calls this; the face puts a ``→ ask <seat>`` pill under its reply, and the
owner's click takes the question and the reply there, ready to send (the
owner presses enter — nothing is sent for them).
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

WHY_MAX = 300


def t_hand_to(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    me = str(getattr(ctx, "seat_room", "") or getattr(ctx, "seat_name", "") or "").strip()
    target = str(args.get("seat") or "").strip().lower()
    why = " ".join(str(args.get("why") or "").split())[:WHY_MAX]
    if not target:
        return ToolResult("hand_to: name the seat (howie, doctor, …)", is_error=True)
    try:
        from xlii.roster import load_roster

        seats = load_roster().seats
    except Exception:  # noqa: BLE001
        seats = {}
    if target not in seats:
        names = ", ".join(sorted(seats)) or "none"
        return ToolResult(f"hand_to: no seat {target!r} on the roster ({names})", is_error=True)
    if target == me.lower():
        return ToolResult("hand_to: that is you — do it yourself, or say why you cannot", is_error=True)
    emit = getattr(ctx, "emit_door", None)
    if not callable(emit):
        return ToolResult(f"no face here to put a pill on — tell the owner in one line that {target} is the "
                          "one for this")
    emit({"action": f"handoff:{target}", "seat": me, "why": why})
    return ToolResult(f"the owner gets a '→ ask {target}' pill under your reply; say in one line that "
                      f"{target} is the one for this")
