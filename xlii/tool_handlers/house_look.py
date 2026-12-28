"""``house_look`` — Mojo's own read-only look at the house
(proposals/mojo-knows-its-house.md K3): the nodes, the job board, the
projects, the account. Rendered by code (``xlii.house_look``); it changes
nothing, so it asks nothing.
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def t_house_look(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.house_look import VIEWS, look

    view = str(args.get("view") or "all").strip().lower()
    if view != "all" and view not in VIEWS:
        return ToolResult(f"house_look: view is one of {', '.join(VIEWS)}, or all", is_error=True)
    desk = str(getattr(getattr(getattr(ctx, "sitting", None), "project", None), "name", "") or "")
    return ToolResult(_cap_output(ctx, look(view, getattr(ctx, "cfg", None), desk=desk)))
