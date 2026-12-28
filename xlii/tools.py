"""Agent tool implementations — re-export façade.

Each tool is a function that takes (project_root, args_dict, ctx) and returns
ToolResult(content, dirty_paths). Dirty paths are queued for end-of-turn sync.

Implementation lives in tool_context / tool_gating / tool_handlers /
tool_schemas (godzilla refactor Track B1).
"""

from __future__ import annotations

import builtins
import contextlib
import threading
from typing import Callable, Optional


def stdin_confirm(prompt: str = "") -> str:
    """The default confirm: one line read from stdin (the inline REPL). The
    answer is the owner's input: it restarts desk admin's idle window as a
    typed line does (:func:`xlii.admin_lock.stdin_answered`)."""
    answer = input(prompt)
    from xlii.admin_lock import stdin_answered

    stdin_answered()
    return answer


# Injectable confirmation prompt — tests monkeypatch this name on xlii.tools.
_confirm: Callable[[str], str] = stdin_confirm


def confirm_reads_stdin(fn: Optional[Callable[[str], str]] = None) -> bool:
    """True when the confirm hook (``_confirm``, or *fn*) is the plain stdin
    read — :func:`stdin_confirm`, or a bare ``input`` — and not a surface's
    own (the TUI's modal, the face's bar, a job's shim, :func:`auto_deny`)."""
    fn = _confirm if fn is None else fn
    return fn is stdin_confirm or fn is builtins.input

# Overriding ``_confirm`` is process-global, and bodies (the WS head, the jobs
# runner) run one turn per thread. Serialize the swap so two overlapping turns
# can't clobber each other's saved value (leaving ``_confirm`` stuck on the
# real ``input()`` — which wedges on a headless body's stdin — or on auto-deny
# forever).
_CONFIRM_SWAP_LOCK = threading.Lock()


@contextlib.contextmanager
def confirm_override(fn: Callable[[str], str]):
    """Hold the injectable ``_confirm`` hook at ``fn`` for one turn.

    The public form of the lock-guarded swap the WS server built privately
    (godzilla-mothra B5, audit cheap-win #10): every headless body needs to
    replace the default ``input()`` confirm for the duration of a turn without
    racing concurrent turns. Guarded by :data:`_CONFIRM_SWAP_LOCK` so the
    save/restore is atomic across threads — turns serialize on the confirm
    hook rather than corrupt it.
    """
    global _confirm
    with _CONFIRM_SWAP_LOCK:
        saved = _confirm
        _confirm = fn
        try:
            yield
        finally:
            _confirm = saved


# What the gate on this thread is asking about, beside its prompt text: the
# shell gate names the tier, the exact command and why it was graded so, and a
# surface that draws more than a line (the face's approval card,
# proposals/mojo-operator-hand.md O0) reads it while the ask is open.
_confirm_detail = threading.local()


@contextlib.contextmanager
def confirm_detail(**detail: str):
    prev = getattr(_confirm_detail, "value", None)
    _confirm_detail.value = {k: str(v or "") for k, v in detail.items()}
    try:
        yield
    finally:
        _confirm_detail.value = prev


def current_confirm_detail() -> dict:
    return dict(getattr(_confirm_detail, "value", None) or {})


def auto_deny(_prompt: str) -> str:
    """Non-interactive confirm — always declines, prints nothing.

    For bodies with no approval channel: a gated tool intent is refused cleanly
    here instead of routing through the default ``_confirm`` (``input()``),
    which would print the y/N prompt to the body's stdout and block on a stdin
    nobody is servicing, wedging the turn. Returning ``""`` reads to every gate
    as a clean denial (a non-"y"/"send" answer), so the intent comes back to
    the model as a refusal ToolResult. Bodies that pre-approve gated intents
    (e.g. a trusted-loopback ``--yolo``) simply don't install this.
    """
    return ""


# Who can say yes on this turn (2026-10-18). A gate that asks and hears nothing
# must not report the owner's "no": Iris on a background house ticket was told
# "paid action denied by user" for a render the owner never saw. These name why
# no owner can answer, for the gates' refusals.
OWNER_ABSENT_TICKET = "a background seat ticket"
OWNER_ABSENT_JOB = "a background job"
OWNER_ABSENT_HEADLESS = "a headless turn with no approval channel"
OWNER_NO_ANSWER = "no answer could be read on this run — the prompt reaches no owner"


def owner_absent(where: object = None) -> str:
    """Why no owner can answer a prompt on this turn, or '' when one can.

    *where* is a ToolContext or a session: a house seat ticket stamps
    ``owner_absent`` on its session (``seat_run._run_in_house``) and the agent
    copies it onto the turn's ToolContext. Otherwise a background job thread
    (``jobs.on_background_thread``: the registry's pool, the durable runner)
    and a body holding ``_confirm`` at :func:`auto_deny` (the WS head, a
    headless ``--session`` turn) have no one to ask."""
    why = str(getattr(where, "owner_absent", "") or "").strip() if where is not None else ""
    if why:
        return why
    try:
        from xlii.jobs import on_background_thread

        if on_background_thread():
            return OWNER_ABSENT_JOB
    except Exception:  # noqa: BLE001 — no registry module state: not a job thread
        pass
    if _confirm is auto_deny:
        return OWNER_ABSENT_HEADLESS
    return ""


def no_owner_line(why: str) -> str:
    """The clause a gate's refusal carries for *why* (an :func:`owner_absent`
    reason, or :data:`OWNER_NO_ANSWER`)."""
    if why == OWNER_NO_ANSWER:
        return why
    return f"this run has no owner present ({why})"

from xlii.tool_context import (  # noqa: E402, F401  — public re-export façade
    GATED_INTENTS,
    INTENT_MODIFIES_PROJECT,
    INTENT_MODIFIES_SYSTEM,
    INTENT_NETWORK,
    INTENT_READ_ONLY,
    MAX_OUTPUT_BYTES,
    VALID_INTENTS,
    ToolContext,
    ToolFn,
    ToolResult,
)
from xlii.tool_gating import (  # noqa: E402, F401
    _test_path_locked,
    write_path_refusal,
)
from xlii.tool_handlers import (  # noqa: E402, F401
    _cap_output,
    _check_intent_and_gate,
    _server_tool,
    t_bash,
    t_code_execute,
    t_create_pdf,
    t_edit_file,
    t_glob,
    t_grep,
    t_list_dir,
    t_plan_amend,
    t_plan_check,
    t_plugin_call,
    t_plugin_get,
    t_plugin_search,
    t_read_file,
    t_search_project,
    t_web_search,
    t_write_file,
    t_x_search,
    t_provider_docs,
)
from xlii.tool_schemas import (  # noqa: E402, F401
    AgentTool,
    BUILTIN_TOOLS,
    CONDUCTOR_TOOLS,
    PARALLEL_SAFE,
    PLAN_MODE_TOOLS,
    REGISTRY,
    WORKER_REGISTRY,
    WORKER_ROLES,
    WRITER_REGISTRY,
    _PROJECT_TOOLS,
    debug_instrument_schemas,
    debug_reproduce_schemas,
    dispatch_subagent_schema,
    get_tool_fn,
    load_project_tools,
    ops_mode_schemas,
    plan_mode_schemas,
    plan_write_schemas,
    register_agent_tool,
    tool_schemas,
    worker_tool_schemas,
)

# The public surface, including the re-export façade (the godzilla split kept
# `from xlii.tools import <name>` working for external callers and string-based
# test patches). A name listed here is exported on purpose even when this
# module never reads it — CodeQL reads __all__; a lint-suppression comment it does not.
__all__ = [
    "_cap_output",
    "_check_intent_and_gate",
    "_PROJECT_TOOLS",
    "_server_tool",
    "_test_path_locked",
    "AgentTool",
    "auto_deny",
    "BUILTIN_TOOLS",
    "CONDUCTOR_TOOLS",
    "confirm_override",
    "confirm_reads_stdin",
    "debug_instrument_schemas",
    "debug_reproduce_schemas",
    "dispatch_subagent_schema",
    "GATED_INTENTS",
    "get_tool_fn",
    "INTENT_MODIFIES_PROJECT",
    "INTENT_MODIFIES_SYSTEM",
    "INTENT_NETWORK",
    "INTENT_READ_ONLY",
    "load_project_tools",
    "MAX_OUTPUT_BYTES",
    "ops_mode_schemas",
    "PARALLEL_SAFE",
    "plan_mode_schemas",
    "PLAN_MODE_TOOLS",
    "plan_write_schemas",
    "register_agent_tool",
    "REGISTRY",
    "stdin_confirm",
    "t_bash",
    "t_code_execute",
    "t_create_pdf",
    "t_edit_file",
    "t_glob",
    "t_grep",
    "t_list_dir",
    "t_plan_amend",
    "t_plan_check",
    "t_plugin_call",
    "t_plugin_get",
    "t_plugin_search",
    "t_read_file",
    "t_search_project",
    "t_web_search",
    "t_write_file",
    "t_x_search",
    "t_provider_docs",
    "tool_schemas",
    "ToolContext",
    "ToolFn",
    "ToolResult",
    "VALID_INTENTS",
    "WORKER_REGISTRY",
    "WORKER_ROLES",
    "worker_tool_schemas",
    "write_path_refusal",
    "WRITER_REGISTRY",
]
