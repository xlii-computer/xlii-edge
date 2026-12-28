"""``house_map`` — one seat, task or card from the house map, as written
(proposals/house-map.md M1).

Live 2026-11-03: asked to explain the ``yt-study`` task, Mojo had a cut
description from ``plugin_search`` and an error from ``plugin_get`` (a task
is not a card), and guessed the steps wrong twice. This is the read: the
entry is rendered by code from the files (``xlii.house_map``), so nothing is
paraphrased between the task file and the answer.
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def t_house_map(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.house_map import KINDS, current, entry

    kind = str(args.get("kind") or "").strip().lower()
    name = str(args.get("name") or "").strip()
    if kind not in KINDS or not name:
        return ToolResult(f"house_map: kind ({' | '.join(KINDS)}) and name are required", is_error=True)
    xli_dir = getattr(getattr(ctx, "project", None), "xli_dir", None)
    found, text = entry(current(xli_dir), kind, name)
    return ToolResult(_cap_output(ctx, text), is_error=not found)
