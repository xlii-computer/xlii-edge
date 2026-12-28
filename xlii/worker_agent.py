"""Read-only (or writer-swarm) subagent dispatched by the main agent."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from xlii.agent_stats import CallStats, _cache_headers
from xlii.chat_backend import CUT_OFF_FINISH, CUT_OFF_LINE, tool_message
from xlii.client import Clients
from xlii.config import GlobalConfig, ProjectConfig
from xlii.cost import effective_pricing
from xlii.tools import (
    WORKER_REGISTRY,
    WRITER_REGISTRY,
    ToolContext,
    worker_tool_schemas,
)
from xlii.turn_prompt import WORKER_SYSTEM_PROMPT, WRITER_SYSTEM_PROMPT

# Returned verbatim as the worker's whole answer when the iteration allowance
# runs out mid-task. loop_verdict.parse_verdict keys on this exact string to
# emit an honest "inconclusive" verdict instead of a FAIL (the 2026-07-10 loop
# postmortem: a starved verifier read as a code failure and killed the loop).
STARVED_SENTINEL = "(worker hit max_worker_iterations without finishing)"
CANCELLED_SENTINEL = "(job cancelled)"
# Prefix returned when the paranoid kernel brake stops a worker (speak-easy #32).
# Kept distinct from a worker's own answer so every caller (agent_dispatch,
# seat_run, job_run, coding_router, loop_verdict, jam) treats it as stopped,
# never as a completed reply.
BRAKE_STOPPED_PREFIX = "(worker stopped — the house was flipped to paranoid"


def brake_stopped_sentinel(provider: str) -> str:
    return f"{BRAKE_STOPPED_PREFIX}; the next turn goes to {provider})"


def is_brake_stopped(text: Optional[str]) -> bool:
    return str(text or "").startswith(BRAKE_STOPPED_PREFIX)


def brake_stopped_provider(text: Optional[str]) -> str:
    s = str(text or "")
    marker = "; the next turn goes to "
    if s.startswith(BRAKE_STOPPED_PREFIX) and marker in s:
        return s.split(marker, 1)[1].rstrip(")").strip() or "undesignated"
    return "undesignated"


@dataclass
class WorkerAgent:
    clients: Clients
    project: ProjectConfig
    cfg: GlobalConfig
    # Inherits parent's plugin subscriptions so workers can plugin_search too.
    subscribed_plugins: list[str] = field(default_factory=list)
    # Writer-swarm: write palette jailed to project_root (typically a worktree).
    worker_writes: bool = False
    loop_lock_tests: bool = False
    # Subagent role (A3): "explore" (no shell) | "bash" (read+shell) | "general".
    # Narrows the read-only worker's tool palette; ignored for writer workers.
    role: str = "general"
    yolo: bool = False
    # Optional model override (e.g. loop judges resolving a non-worker config role).
    model: Optional[str] = None
    # Gigwork (G0): a swappable chat brain for this pass. None = today's home
    # path (clients.chat), byte-identical. Gigs keep CAP_MEMORY (search_project);
    # CAP_XAI_SERVER (web_search / x_search / code_execute) and CAP_MEDIA
    # (generate_image) are stripped — capability flags, not prompt theater.
    # ``provider_docs`` stays: outbound HTTP to the providers' docs, not the Responses plane.
    chat_backend: Optional[Any] = None
    # SeatRunner borrowed path: drop these advertised names (search_project).
    omit_tools: tuple[str, ...] = ()
    # Seat cap denylist (prefix refuse in bash/write). Off by default.
    seat_guard: bool = False
    seat_borrowed: bool = False
    seat_name: str = ""
    # jam-brains J3b: a research member's share of its jam run's one fan-out
    # (jam.FanOut) and its name; None = no deep_research tool.
    fanout: Any = None
    fanout_who: str = ""

    def run(self, task: str, context: Optional[str] = None,
            system_prompt_override: Optional[str] = None,
            max_iterations: Optional[int] = None,
            should_stop: Optional[Callable[[], bool]] = None,
            extra_messages: Optional[list[dict]] = None) -> tuple[str, CallStats]:
        """*max_iterations* overrides ``cfg.max_worker_iterations`` for callers
        whose task can't fit the default allowance (loop judges walking a real
        multi-file diff starve at the default and return :data:`STARVED_SENTINEL`).

        *should_stop*, if given, is checked at the start of each iteration
        (farm cancel hook). Returns a cancelled sentinel so the caller can
        distinguish abort from a finished answer.

        *extra_messages*, if given, is inserted after the system message and
        before the task user message. Default ``None`` is today's
        ``[system, user(task)]`` shape exactly.
        """
        call = CallStats()
        if system_prompt_override is None and self.worker_writes:
            system_prompt_override = WRITER_SYSTEM_PROMPT
        system_prompt = system_prompt_override or WORKER_SYSTEM_PROMPT
        files_hint = ""
        try:
            from xlii.desk_files import files_mount_prompt_addendum

            files_hint = files_mount_prompt_addendum(self.project)
        except Exception:
            # Optional [FILES] enrichment — a pointer-desk hint must not
            # abort the worker if desk_files cannot be imported or resolved.
            files_hint = ""
        if files_hint and files_hint not in system_prompt:
            system_prompt = system_prompt.rstrip() + "\n\n" + files_hint
        try:
            # tool-guidance T0: the accepted project file first, then the desk
            # file, in the worker's smaller share. No seat layer.
            from xlii.tool_guidance import worker_guidance

            guidance = worker_guidance(desk_root=getattr(self.project, "project_root", None))
        except Exception:
            guidance = ""  # the owner's notes are optional; an unreadable file costs no pass
        if guidance and guidance not in system_prompt:
            system_prompt = system_prompt.rstrip() + "\n\n" + guidance
        history: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]
        if extra_messages:
            history.extend(extra_messages)
        user_msg = f"Task:\n{task}"
        if context:
            user_msg += f"\n\nContext supplied by parent:\n{context}"
        history.append({"role": "user", "content": user_msg})

        ctx = ToolContext(
            project=self.project,
            clients=self.clients,
            cfg=self.cfg,
            pool=None,    # workers don't get a pool — no nested dispatch
            brain=self.chat_backend,
            is_worker=True,
            worker_writes=self.worker_writes,
            loop_lock_tests=self.loop_lock_tests,
            yolo=self.yolo,
            subscribed_plugins=list(self.subscribed_plugins),
            seat_guard=self.seat_guard,
            seat_borrowed=self.seat_borrowed,
            seat_name=self.seat_name,
            fanout=self.fanout,
            fanout_who=self.fanout_who,
        )
        schemas = worker_tool_schemas(writer=self.worker_writes, role=self.role)
        if self.omit_tools:
            skip = set(self.omit_tools)
            schemas = [s for s in schemas if s["function"]["name"] not in skip]
        registry = WRITER_REGISTRY if self.worker_writes else WORKER_REGISTRY
        if not self.subscribed_plugins:
            schemas = [
                s for s in schemas
                if s["function"]["name"] not in {"plugin_search", "plugin_get"}
            ]
        from xlii.tool_schemas import apply_email_account_gate, apply_provider_docs_gate
        schemas = apply_email_account_gate(schemas, self.cfg)
        schemas = apply_provider_docs_gate(schemas, self.cfg)
        backend = self.chat_backend
        if backend is not None:
            schemas = [
                s for s in schemas if backend.allows_tool(s["function"]["name"])
            ]
        if self.fanout is not None and self.role == "research" and not self.worker_writes:
            # J3b: the member that may take its run's one fan-out
            from xlii.tool_handlers.web import t_deep_research
            from xlii.tool_schemas import deep_research_schema

            schemas = schemas + [deep_research_schema()]
            registry = {**registry, "deep_research": t_deep_research}
        # Tool-layer enforcement of the role: anything not advertised for this role
        # is refused even if the registry could run it (e.g. bash for an explore
        # worker), so the role is a real boundary, not just a prompt hint.
        allowed_tool_names = {s["function"]["name"] for s in schemas}

        get_worker_model = getattr(self.cfg, "get_model_for_worker_role", None)
        if self.model:
            model = self.model
        elif backend is not None and getattr(backend, "model", ""):
            model = backend.model
        elif callable(get_worker_model):
            model = get_worker_model(self.role)
        else:
            model = self.cfg.get_model_for_role("worker")
        call.model = model
        # A gig bills at its provider's own rates first, cfg.pricing second.
        pricing = effective_pricing(
            self.cfg.pricing, model, getattr(backend, "pricing", None))
        cache_hdrs = _cache_headers(self.project.conversation_id, suffix="workers")
        temperature = self.cfg.worker_temp()
        for _ in range(max_iterations or self.cfg.max_worker_iterations):
            if should_stop is not None and should_stop():
                return (CANCELLED_SENTINEL, call)
            from xlii import brain_posture as _bp

            _brake_to = _bp.brake(self, backend=backend, cfg=self.cfg)
            if _brake_to:
                return (brake_stopped_sentinel(_brake_to), call)
            call.iterations += 1
            kwargs = dict(
                model=model,
                messages=history,
                tools=schemas,
                tool_choice="auto",
                temperature=temperature,
            )
            if cache_hdrs:
                kwargs["extra_headers"] = cache_hdrs
            from xlii.power import assert_live

            assert_live(what="worker completion")
            if backend is not None:
                resp = backend.create(**kwargs)
            else:
                resp = self.clients.chat.chat.completions.create(**kwargs)
            call.absorb_usage(resp.usage, model, pricing)
            msg = resp.choices[0].message
            entry: dict[str, Any] = {"role": "assistant"}
            if msg.content:
                entry["content"] = msg.content
            if msg.tool_calls:
                _rc = getattr(msg, "reasoning_content", None)
                if _rc and getattr(backend, "replays_reasoning_content", False):
                    entry["reasoning_content"] = _rc
                entry["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ]
            history.append(entry)

            if not msg.tool_calls:
                text = msg.content or ""
                # P2b-2, no silent fail on any provider: a pass cut by its
                # token cap says so in the report the orchestrator receives
                # (a worker's result, not the orchestrator's own words; the
                # worker's history is dropped with the pass)
                finish = getattr(resp.choices[0], "finish_reason", None)
                if isinstance(finish, str) and finish in CUT_OFF_FINISH:
                    note = getattr(resp.choices[0], "cut_off", None)
                    note = note if isinstance(note, str) else CUT_OFF_LINE
                    text = text.rstrip() + "\n\n" + note
                return (text, call)

            _brake_to = _bp.brake(self, backend=backend, cfg=self.cfg)
            if _brake_to:
                return (brake_stopped_sentinel(_brake_to), call)

            for tc in msg.tool_calls:
                name = tc.function.name
                is_error = True  # every branch but a handler's own result refuses or fails
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError as e:
                    result_text = f"invalid JSON arguments: {e}"
                else:
                    if name not in allowed_tool_names:
                        result_text = (
                            f"tool '{name}' is not available to a '{self.role}' subagent "
                            "(role-restricted); re-dispatch with role 'bash' or 'general' "
                            "if the task needs it"
                        )
                    else:
                        fn = registry.get(name)
                        if fn is None:
                            from xlii.tools import _PROJECT_TOOLS
                            t = _PROJECT_TOOLS.get(name)
                            if t is not None and (t.worker_safe or (self.worker_writes and name in {"write_file", "edit_file"})):
                                fn = t.handler
                        if fn is None:
                            result_text = f"tool not available to workers: {name}"
                        else:
                            try:
                                r = fn(ctx, args)
                                result_text = r.content
                                is_error = bool(getattr(r, "is_error", False))
                            except Exception as e:
                                result_text = f"tool raised: {type(e).__name__}: {e}"
                # P2b-1: is_error on Anthropic; no key, so other bytes stand
                history.append(tool_message(tc.id, result_text, is_error=is_error))

            # Drain server-tool sub-call usage from this iteration's tools.
            in_t, out_t, cost, _ = ctx.drain_server_usage()
            if in_t or out_t or cost:
                call.absorb_server_tool(in_t, out_t, cost)

        return (STARVED_SENTINEL, call)
