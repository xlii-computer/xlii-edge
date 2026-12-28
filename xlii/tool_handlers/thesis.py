"""``thesis`` — a seat's door onto the forecast ledger (biff.md M4).

``add`` writes a thesis in the seat's name: a subject, a checkable condition,
a horizon and a stated probability. Code grades it when the horizon passes,
from the store's quotes; the seat never grades its own. ``list`` shows the
seat's theses (open and graded) and ``calibration`` its table — the record
the owner reads to decide how far to trust the seat. ``drop`` takes an OPEN
thesis of the seat's own off; a graded one stays. The owner's ask this turn
is stamped as provenance by code.
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

_OPS = ("add", "drop", "list", "calibration")
_MAX_PROVENANCE = 160


def _seat_of(ctx: ToolContext) -> str:
    return (str(getattr(ctx, "seat_name", "") or "").strip()
            or str(getattr(ctx, "live_seat", "") or "").strip())


def t_thesis(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    op = str(args.get("op") or "").strip().lower()
    if op not in _OPS:
        return ToolResult(f"op must be one of {', '.join(_OPS)}", is_error=True)
    seat = _seat_of(ctx)
    if not seat:
        return ToolResult("thesis is a seat's ledger; this turn has no seat", is_error=True)
    try:
        from xlii.forecast_ledger import (
            add_thesis, calibration, describe, load_theses, remove_thesis, render_calibration,
        )
    except Exception as e:  # noqa: BLE001
        return ToolResult(f"forecast ledger unavailable: {type(e).__name__}: {e}", is_error=True)

    if op == "list":
        mine = [t for t in load_theses() if t.get("owner") == seat]
        if not mine:
            return ToolResult(f"theses ({seat}): none yet")
        return ToolResult(f"theses ({seat}):\n" + "\n".join(f"{t['id']} · {describe(t)}" for t in mine))
    if op == "calibration":
        return ToolResult(f"calibration ({seat}):\n" + render_calibration(calibration(seat)))
    if op == "drop":
        tid = str(args.get("id") or "").strip()
        if not tid:
            return ToolResult("need the thesis id (thesis op=list shows them)", is_error=True)
        ok, why = remove_thesis(tid, owner=seat)
        return ToolResult(f"thesis {tid} dropped" if ok else f"thesis {tid}: {why}", is_error=not ok)

    subject = str(args.get("subject") or "").strip()
    if not subject:
        return ToolResult("need a subject", is_error=True)
    given = [k for k in ("above", "below", "move", "beats") if args.get(k) not in (None, "")]
    if len(given) > 1:
        return ToolResult(f"one condition, not {len(given)} ({', '.join(given)}) — a thesis is graded on one thing",
                          is_error=True)
    if args.get("above") is not None:
        cond: dict = {"type": "above", "level": args.get("above")}
    elif args.get("below") is not None:
        cond = {"type": "below", "level": args.get("below")}
    elif args.get("move") is not None:
        cond = {"type": "return", "pct": args.get("move"), "direction": str(args.get("direction") or "up")}
    elif args.get("beats"):
        cond = {"type": "outperform", "margin": args.get("margin") or 0}
    else:
        return ToolResult("need one condition: above=<level>, below=<level>, move=<percent> "
                          "(direction up|down), or beats=<benchmark ticker> (margin=<percent>)", is_error=True)
    q = " ".join(str(getattr(ctx, "turn_question", "") or "").split())
    if len(q) > _MAX_PROVENANCE:
        q = q[:_MAX_PROVENANCE - 1] + "…"
    try:
        rec = add_thesis(subject, owner=seat, cond=cond, prob=args.get("prob"),
                         horizon_days=args.get("days"), claim=str(args.get("claim") or ""),
                         benchmark=str(args.get("beats") or ""),
                         provenance=f"{seat}: {q}" if q else seat)
    except ValueError as e:
        return ToolResult(str(e), is_error=True)
    base = rec.get("base")
    from_line = (f" from {base['price']:.2f}" if base and rec["cond"]["type"] in ("return", "outperform")
                 else ("" if base or rec["cond"]["type"] in ("above", "below")
                       else " (no quote yet — the first one after today is the baseline)"))
    return ToolResult(f"thesis {rec['id']}: {describe(rec)}{from_line}. Code grades it when the horizon "
                      "passes; your calibration table counts it.")
