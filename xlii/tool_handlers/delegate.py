"""Cross-org task-delegation tool handlers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xlii.tool_context import (
    ToolContext,
    ToolResult,
)

from ._common import _cap_output


def t_codex_run_task(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Delegate a bounded task to OpenAI Codex CLI (cross_org harness)."""
    task = str(args.get("task", "")).strip()
    if not task:
        return ToolResult("task is required", is_error=True)
    mode = str(args.get("mode", "ask"))
    if mode not in ("ask", "plan", "agent"):
        return ToolResult("mode must be ask, plan, or agent", is_error=True)
    # A workspace-writing Codex agent runs only where the active mode already
    # writes freely (owner 2026-10-10: "fix the codex gap after p2a"). The
    # agent loop derives ctx.codex_agent_refusal from the mode every turn:
    # plan, discovery, ops, rail 0-3 and every debug phase but fix refuse it.
    # ctx.plan_mode is the older read-only flag, kept for contexts built
    # outside the agent loop.
    if mode == "agent" and ctx.codex_agent_refusal:
        return ToolResult(ctx.codex_agent_refusal, is_error=True)
    if ctx.plan_mode and mode == "agent":
        return ToolResult(
            "codex_run_task: agent mode is not available in read-only mode; use ask or plan",
            is_error=True,
        )
    model = args.get("model")
    try:
        timeout_s = int(args.get("timeout_s", 600))
    except (TypeError, ValueError):
        return ToolResult("timeout_s must be an integer", is_error=True)
    if timeout_s <= 0:
        return ToolResult("timeout_s must be a positive integer", is_error=True)
    from xlii.harness.codex_tool import run_codex_task

    text, err = run_codex_task(
        task,
        project_root=Path(ctx.project.project_root),
        mode=mode,
        model=model,
        timeout_s=timeout_s,
    )
    if err:
        return ToolResult(f"codex_run_task unavailable: {err}", is_error=True)
    return ToolResult(_cap_output(ctx, text or "(empty response)"))


def t_delegate_harness(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Take charge of an external ACP agent harness for one task.

    The conductor's hands: it reasons on its own (API) brain and dispatches
    real work to Cursor / Claude / Grok over the Agent Client Protocol.

    A harness's own tools are NOT mediated by xlii: in agent mode it runs them
    auto-approved (claude ``--dangerously-skip-permissions``, gemini
    ``--approval-mode yolo``, codex ``--ask-for-approval never``, ACP
    ``allow_once``) — no shellgate, no write gate, no seat guard sees what it
    does. So ``mode="agent"`` is gated like a Codex agent and more
    (:func:`xlii.mode_controller.harness_agent_refusal`; security-audit-2026-11
    S2): refused under a read hire, a mode that limits writes, a path-limited
    turn, the /loop test lock, a seat's guard, and on any run with no owner
    present. Ask and plan still run; under any of those locks they run with
    ``permission="reject"``, so a write the harness asks for is refused. A
    house ticket holding the owner's harness grant (proposals/harness-grants.md,
    ``assign_seat … harness_edits=true``) runs agent mode in the granted folder.

    With the coding router on for this seat (proposals/coding-router.md,
    ``/seat edit <seat> --router on``) the call is one step of a kind and the
    router picks its lane (:func:`xlii.coding_router.run_step`); off, it runs
    exactly as below.
    """
    from xlii.coding_router import router_on_for_turn
    from xlii.mode_controller import harness_agent_refusal

    if router_on_for_turn(ctx):
        from xlii.coding_router import run_step

        content, is_error = run_step(ctx, args)
        return ToolResult(_cap_output(ctx, content), is_error=is_error)

    from xlii.harness.acp_session import acp_harness_names

    harness = str(args.get("harness", "")).strip().lower()
    acp = set(acp_harness_names())
    # ACP harnesses plus headless gemini (which has no standalone tool like
    # codex_run_task); codex stays on codex_run_task when the router is off.
    allowed = acp | {"gemini"}
    if harness not in allowed:
        return ToolResult(
            f"harness must be one of {', '.join(sorted(allowed))}; got {harness!r}",
            is_error=True,
        )
    task = str(args.get("task", "")).strip()
    if not task:
        return ToolResult("task is required", is_error=True)
    mode = str(args.get("mode", "agent"))
    if mode not in ("ask", "plan", "agent"):
        return ToolResult("mode must be ask, plan, or agent", is_error=True)
    refusal = harness_agent_refusal(ctx)
    if mode == "agent" and refusal:
        from xlii.harness_grants import offer_rerun

        offer_rerun(ctx)        # a ticket with no grant: the owner gets the line that reruns it with one
        return ToolResult(refusal, is_error=True)
    model = args.get("model")
    try:
        timeout_s = float(args.get("timeout_s", 600))
    except (TypeError, ValueError):
        return ToolResult("timeout_s must be a number", is_error=True)
    if timeout_s <= 0:
        return ToolResult("timeout_s must be positive", is_error=True)

    project_root = Path(ctx.project.project_root)
    perm = "reject" if refusal else "allow"
    if mode == "agent":
        from xlii.harness_grants import note_step

        note_step(ctx, f"agent step on {harness}")     # no grant on the turn: nothing noted
    model_str = model if isinstance(model, str) and model.strip() else None
    if harness in acp:
        from xlii.harness.delegate import run_delegate

        result = run_delegate(
            harness,
            task,
            mode=mode,
            model=model_str,
            # a locked turn's ask/plan run refuses any write the harness asks for
            permission=perm,
            project_root=project_root,
            xli_dir=Path(ctx.project.xli_dir),
            timeout_s=timeout_s,
        )
    else:
        from xlii.harness.brief import HarnessBrief
        from xlii.harness.runner import run_ask

        brief = HarnessBrief(question=task, project_root=project_root)
        result = run_ask(
            harness,
            brief,
            model=model_str,
            timeout_s=int(timeout_s),
            mode=mode,
            permission=perm,
        )
    if result.error:
        return ToolResult(
            f"delegate_harness[{harness}] failed: {result.error}", is_error=True
        )
    head = f"[{harness}"
    if getattr(result, "files_touched", None):
        head += f" · touched {len(result.files_touched)} file(s)"
    head += "]"
    body = getattr(result, "text", "") or "(empty response)"
    return ToolResult(_cap_output(ctx, f"{head}\n{body}"))


def t_propose_routing(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """A conductor with the coding router on proposes a routing change
    (proposals/coding-router.md R3): the ``/seat edit`` line goes to the owner
    to approve; nothing here writes the settings."""
    from xlii.coding_router import propose_routing

    try:
        content, is_error = propose_routing(ctx, args)
    except Exception as e:  # noqa: BLE001 — a proposal that cannot be built is said, never raised
        return ToolResult(f"propose_routing failed: {type(e).__name__}: {e}", is_error=True)
    return ToolResult(content, is_error=is_error)
