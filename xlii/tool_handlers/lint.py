"""``lint`` — the funnel over an artifact against a kept definition.

Read-only, same flags as ``evaluate`` (proposals/lint.md L1): a closed
fact-check, no writer in the loop. Findings come back as the generic IR
rows for code/the agent to threshold and route — this handler never
narrates a verdict as fact.
"""

from __future__ import annotations

import json
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def t_lint(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.lint import lint, stock_samples

    path = str(args.get("path") or "").strip()
    comparison = str(args.get("comparison") or "").strip()
    if path in ("samples", "sample:"):
        names = stock_samples()
        return ToolResult(json.dumps({
            "samples": names,
            "run": "lint path=sample:<name> — '-ok'/clean ones lint empty; the "
                   "others show what each starter pack catches",
        }))
    if not path:
        return ToolResult(
            "lint: 'path' is required (the artifact to check). Optional "
            "'comparison' names the check; empty = inferred from the artifact.",
            is_error=True,
        )
    if not path.startswith("sample:"):
        # an artifact in this project, for every caller (review 2026-10-13: lint
        # opened a file anywhere by path, porter's inbox included)
        from pathlib import Path

        from xlii.seat_caps import refuse_quarantine, seat_area_refusal, turn_seat

        root = Path(str(ctx.project.project_root)).resolve()
        target = (root / path).resolve()
        if target != root and root not in target.parents:
            return ToolResult(f"lint: path escapes project root: {path}", is_error=True)
        quarantined = refuse_quarantine(target) or seat_area_refusal(root / path, turn_seat(ctx), desk_root=root)
        if quarantined:
            return ToolResult(f"lint: {quarantined}", is_error=True)
        path = str(target)
    findings = lint(path, comparison=comparison)
    rows = [
        {"kind": f.kind, "locator": f.locator, "rule_id": f.rule_id,
         "evidence": f.evidence, "pack_id": f.pack_id}
        for f in findings
    ]
    payload = {"path": path, "comparison": comparison or "(inferred)",
               "count": len(rows), "findings": rows}
    return ToolResult(_cap_output(ctx, json.dumps(payload)))
