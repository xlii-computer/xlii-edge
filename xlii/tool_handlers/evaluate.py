"""``evaluate`` — the calibrated-judgment tool over :mod:`xlii.evaluator`.

Two shapes, one tool:
* items + axis (+ levels) — the rank workhorse: a score per item.
* state + questions — the full contract: named noul/choice/score questions.

The result is the verdict blob VERBATIM (the law: verdicts go to code/the
calling agent to threshold and route — never narrated by this handler).
"""

from __future__ import annotations

import json
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def t_evaluate(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.evaluator import EvaluatorError, evaluate, rank

    items = args.get("items")
    axis = str(args.get("axis") or "").strip()
    state = args.get("state")
    questions = args.get("questions")
    model = str(args.get("model") or "").strip()
    cfg = getattr(ctx, "cfg", None)

    if isinstance(questions, str) and questions.strip():
        try:
            questions = json.loads(questions)
        except (ValueError, TypeError) as e:
            return ToolResult(f"evaluate: questions is not JSON — {e}",
                              is_error=True)
    try:
        if questions:
            out = evaluate(state, questions, model=model, cfg=cfg)
        elif items is not None or axis:
            out = rank(items, axis, levels=args.get("levels"),
                       model=model, cfg=cfg)
        else:
            return ToolResult(
                "evaluate: pass items+axis (a score per item) or "
                "state+questions (named noul/choice/score questions)",
                is_error=True,
            )
    except EvaluatorError as e:
        return ToolResult(f"evaluate: {e}", is_error=True)
    return ToolResult(_cap_output(ctx, json.dumps(out)))
