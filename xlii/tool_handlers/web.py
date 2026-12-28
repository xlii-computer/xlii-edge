"""Server-backed and browser tool handlers."""

from __future__ import annotations

from typing import Any, Callable

from xlii.tool_context import (
    ToolContext,
    ToolResult,
)

from ._common import _cap_output


def _server_tool(
    tool_name: str,
    field_name: str,
    value: str,
    ctx: ToolContext,
    server_fn: Callable[..., str],
    **call_kwargs: Any,
) -> ToolResult:
    """Shared skeleton for the xAI server-backed tools (web_search / x_search /
    code_execute): require the primary argument, run the one-shot Responses call
    with `ctx` as the usage sink, and uniformly truncate output / wrap errors."""
    if not value:
        return ToolResult(f"{tool_name}: '{field_name}' is required", is_error=True)
    try:
        text = server_fn(ctx.clients, ctx.cfg, value, sink=ctx, **call_kwargs)
    except Exception as e:
        return ToolResult(f"{tool_name} failed: {type(e).__name__}: {e}", is_error=True)
    return ToolResult(_cap_output(ctx, text))


def _anthropic_tool(tool_name: str, field_name: str, value: str, ctx: ToolContext,
                    fn: Callable[..., str], **call_kwargs: Any) -> ToolResult:
    """The same skeleton on an Anthropic brain: the sub-call runs on the
    brain's own client and Anthropic's server tool (anthropic-parity P3)."""
    if not value:
        return ToolResult(f"{tool_name}: '{field_name}' is required", is_error=True)
    try:
        text = fn(ctx.brain, value, sink=ctx, **call_kwargs)
    except Exception as e:
        return ToolResult(f"{tool_name} failed: {type(e).__name__}: {e}", is_error=True)
    return ToolResult(_cap_output(ctx, text))


def _on_anthropic(ctx: ToolContext) -> bool:
    from xlii.anthropic_server_tools import is_anthropic

    return is_anthropic(getattr(ctx, "brain", None))


def _on_gemini(ctx: ToolContext) -> bool:
    from xlii.gemini_server_tools import is_gemini

    return is_gemini(getattr(ctx, "brain", None))


def _on_openai(ctx: ToolContext) -> bool:
    from xlii.openai_server_tools import is_openai

    return is_openai(getattr(ctx, "brain", None))


def t_web_search(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if _on_anthropic(ctx):
        from xlii.anthropic_server_tools import web_search as a_web_search
        return _anthropic_tool(
            "web_search", "query", (args.get("query") or "").strip(), ctx, a_web_search,
            allowed_domains=args.get("allowed_domains") or None,
            excluded_domains=args.get("excluded_domains") or None,
        )
    if _on_gemini(ctx):
        from xlii.gemini_server_tools import web_search_with_sources
        q = (args.get("query") or "").strip()
        if not q:
            return ToolResult("web_search: 'query' is required", is_error=True)
        try:
            text, sources = web_search_with_sources(
                ctx.brain,
                q,
                allowed_domains=args.get("allowed_domains") or None,
                excluded_domains=args.get("excluded_domains") or None,
                sink=ctx,
            )
        except Exception as e:
            return ToolResult(f"web_search failed: {type(e).__name__}: {e}", is_error=True)
        return ToolResult(_cap_output(ctx, text), sources=sources or None)
    if _on_openai(ctx):
        from xlii.openai_server_tools import web_search_with_sources as o_web_search
        q = (args.get("query") or "").strip()
        if not q:
            return ToolResult("web_search: 'query' is required", is_error=True)
        try:
            text, sources = o_web_search(
                ctx.brain,
                q,
                allowed_domains=args.get("allowed_domains") or None,
                excluded_domains=args.get("excluded_domains") or None,
                sink=ctx,
            )
        except Exception as e:
            return ToolResult(f"web_search failed: {type(e).__name__}: {e}", is_error=True)
        return ToolResult(_cap_output(ctx, text), sources=sources or None)
    from xlii.server_tools import web_search
    return _server_tool(
        "web_search", "query", (args.get("query") or "").strip(), ctx, web_search,
        allowed_domains=args.get("allowed_domains") or None,
        excluded_domains=args.get("excluded_domains") or None,
    )


# The four main providers' hosted docs MCP servers (xlii/provider_docs.py).
# This is DNA, not a marketplace: the house brain looking up how the brains
# it drives actually run. xlii's own wiki / howto stay the garage manual
# (docgen). Import ``xlii.mcp.doc_client`` directly — ``xlii.mcp`` pulls
# FastMCP's outbound context server.
_DOCS_ACTIONS = ("search", "get", "list")


def t_provider_docs(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Read a provider's own docs (xAI, Anthropic, OpenAI, Google) so the agent
    can look up how a brain it drives actually runs."""
    from xlii.provider_docs import SERVERS, server

    if getattr(ctx.cfg, "provider_docs", True) is False:
        return ToolResult(
            "provider_docs is off (config provider_docs=false). "
            "Turn it back on to read the providers' official docs.",
            is_error=True,
        )
    docs = server(args.get("provider"))
    if docs is None:
        return ToolResult(
            f"provider_docs: provider must be one of {', '.join(SERVERS)} "
            f"(got {args.get('provider')!r})",
            is_error=True,
        )

    page = str(args.get("page") or args.get("slug") or args.get("url") or "").strip()
    action = (args.get("action") or "").strip().lower()
    if not action:
        if (args.get("query") or "").strip():
            action = "search"
        elif page:
            action = "get"
        else:
            return ToolResult(
                "provider_docs: action required (search|get|list)",
                is_error=True,
            )
    if action not in _DOCS_ACTIONS:
        return ToolResult(
            "provider_docs: action must be search, get, or list "
            f"(got {action!r})",
            is_error=True,
        )

    shape = None
    if action == "search":
        query = (args.get("query") or "").strip()
        if not query:
            return ToolResult("provider_docs.search: 'query' is required", is_error=True)
        max_results = args.get("max_results")
        if max_results is not None:
            try:
                max_results = int(max_results)
            except (TypeError, ValueError):
                return ToolResult(
                    "provider_docs.search: max_results must be an integer",
                    is_error=True,
                )
        tool, call_args, shape = docs.search_tool, docs.search_args(query, max_results), docs.shape_search
    elif action == "get":
        if not page:
            return ToolResult(
                f"provider_docs.get: 'page' is required — {docs.page_hint}",
                is_error=True,
            )
        tool, call_args = docs.get_tool, docs.get_args(page)
    else:
        if docs.list_tool is None:
            return ToolResult(
                f"provider_docs.list: {docs.label}'s docs server has no page "
                "list — search, then get a hit's page",
                is_error=True,
            )
        tool, call_args = docs.list_tool, dict(docs.list_args)

    from xlii.mcp.doc_client import MCPError, call_tool

    try:
        text = call_tool(docs.url, tool, call_args, timeout=30)
    except MCPError as e:
        return ToolResult(f"provider_docs failed ({docs.label}): {e}", is_error=True)
    except Exception as e:
        return ToolResult(
            f"provider_docs failed ({docs.label}): {type(e).__name__}: {e}",
            is_error=True,
        )
    if shape is not None:
        text = shape(text)
    return ToolResult(_cap_output(ctx, text))


def t_browser(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Drive the process-local Chromium research browser (CDP).

    Actions: open | goto | extract | snapshot | screenshot | status | close,
    and — in a work session the owner opened — click | type | select | press |
    scroll (agent-browser-drive P2). Pair with archivebox to park URLs.
    """
    from pathlib import Path

    from xlii import agent_browser as ab

    action = (args.get("action") or "").strip().lower()
    url = (args.get("url") or "").strip()
    max_chars = args.get("max_chars")
    try:
        max_chars_i = int(max_chars) if max_chars is not None else 24_000
    except (TypeError, ValueError):
        max_chars_i = 24_000
    max_chars_i = max(500, min(max_chars_i, 80_000))

    headless = args.get("headless")
    if headless is None:
        headless_b = None  # desk default: window when DISPLAY is set
    elif isinstance(headless, bool):
        headless_b = headless
    else:
        headless_b = str(headless).strip().lower() not in ("0", "false", "no")

    if not action:
        return ToolResult(
            "browser: action required "
            "(open|goto|extract|snapshot|screenshot|status|close)",
            is_error=True,
        )

    try:
        if action == "open":
            snap = ab.open_session(url=url, headless=headless_b)
        elif action == "goto":
            if not url:
                return ToolResult("browser.goto: url is required", is_error=True)
            snap = ab.goto(url)
        elif action == "extract":
            if url:
                # convenience: open/goto then extract
                ab.open_session(url=url, headless=headless_b)
            snap = ab.extract(max_chars=max_chars_i)
        elif action == "snapshot":
            if url:
                ab.open_session(url=url, headless=headless_b)
            snap = ab.snapshot(max_chars=max_chars_i)
        elif action == "screenshot":
            dest = None
            if ctx.project is not None:
                root = getattr(ctx.project, "project_root", None) or getattr(
                    ctx.project, "root", None
                )
                if root:
                    dest = Path(root) / ".xlii" / "browser-shots" / f"shot-{int(__import__('time').time())}.png"
            snap = ab.screenshot(dest)
        elif action == "status":
            snap = ab.session_status()
        elif action == "close":
            snap = ab.close_session()
        elif action == "dump":
            # one-shot DOM dump, no session
            if not url:
                return ToolResult("browser.dump: url is required", is_error=True)
            snap = ab.dump_dom_once(url, max_chars=max_chars_i)
        elif action in ab.ACT_VERBS:
            # agent-browser-drive P2: act by ref, under the work rules; an
            # 'ask' site's button press or submit goes to the owner's confirm.
            from xlii import tools as _tools

            snap = ab.act(
                action, ref=str(args.get("ref") or "").strip(),
                text=str(args.get("text") or ""), value=str(args.get("value") or ""),
                key=str(args.get("key") or ""),
                direction=str(args.get("direction") or "down").lower(),
                submit=bool(args.get("submit")), cfg=ctx.cfg,
                confirm=lambda q: (_tools._confirm(q) or "").strip().lower() in ("y", "yes"),
            )
        else:
            return ToolResult(
                f"browser: unknown action {action!r} "
                "(open|goto|extract|snapshot|screenshot|status|close|dump|"
                "click|type|select|press|scroll)",
                is_error=True,
            )
    except Exception as e:  # noqa: BLE001
        return ToolResult(
            f"browser.{action} failed: {type(e).__name__}: {e}", is_error=True,
        )

    # Say where the window is: hidden and shown read the same from the page text.
    if snap.ok and not snap.window and action != "close":
        snap.window = ab.window_state()
    text = snap.summary(max_chars=max_chars_i)
    return ToolResult(_cap_output(ctx, text), is_error=not snap.ok)


def t_x_search(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if _on_anthropic(ctx):
        from xlii.anthropic_server_tools import UNMAPPED_REFUSAL
        return ToolResult(UNMAPPED_REFUSAL["x_search"], is_error=True)
    if _on_gemini(ctx):
        from xlii.gemini_server_tools import UNMAPPED_REFUSAL as GEMINI_REFUSAL
        return ToolResult(GEMINI_REFUSAL["x_search"], is_error=True)
    if _on_openai(ctx):
        from xlii.openai_server_tools import UNMAPPED_REFUSAL as OPENAI_REFUSAL
        return ToolResult(OPENAI_REFUSAL["x_search"], is_error=True)
    from xlii.server_tools import x_search
    return _server_tool(
        "x_search", "query", (args.get("query") or "").strip(), ctx, x_search,
        allowed_x_handles=args.get("allowed_x_handles") or None,
        excluded_x_handles=args.get("excluded_x_handles") or None,
        from_date=args.get("from_date") or None,
        to_date=args.get("to_date") or None,
        enable_image_understanding=args.get("enable_image_understanding"),
        enable_video_understanding=args.get("enable_video_understanding"),
    )


def t_code_execute(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if _on_anthropic(ctx):
        from xlii.anthropic_server_tools import code_execute as a_code_execute
        return _anthropic_tool(
            "code_execute", "task", (args.get("task") or args.get("code") or "").strip(),
            ctx, a_code_execute,
        )
    if _on_gemini(ctx):
        from xlii.gemini_server_tools import code_execute as g_code_execute
        return _anthropic_tool(
            "code_execute", "task", (args.get("task") or args.get("code") or "").strip(),
            ctx, g_code_execute,
        )
    if _on_openai(ctx):
        from xlii.openai_server_tools import code_execute as o_code_execute
        return _anthropic_tool(
            "code_execute", "task", (args.get("task") or args.get("code") or "").strip(),
            ctx, o_code_execute,
        )
    from xlii.server_tools import code_execute
    return _server_tool(
        "code_execute", "task", (args.get("task") or args.get("code") or "").strip(),
        ctx, code_execute,
    )


DEEP_RESEARCH_MAX_SUBQUERIES = 6   # one fan-out: up to 6 searches a wave
DEEP_RESEARCH_MAX_ROUNDS = 2       # wave 1 + one gap-filling wave


def t_deep_research(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """A heavy member's fan-out (jam-brains J3b): plan sub-queries on the
    member's own brain, run them on its provider's own search (the member's
    web_search / x_search handlers), and hand back the numbered findings.
    One per jam run (owner 2026-11-21: "with one fan out per run") — a second
    member is told which one took it."""
    question = (args.get("question") or "").strip()
    if not question:
        return ToolResult("deep_research: 'question' is required", is_error=True)
    budget = getattr(ctx, "fanout", None)
    if budget is None:
        return ToolResult("deep_research: runs only inside a heavy jam's member", is_error=True)
    if not budget.take(ctx.fanout_who):
        return ToolResult(
            f"deep_research: this run's one fan-out was taken by {budget.taken_by} — "
            "answer with web_search", is_error=True)
    from xlii.deep_search import Finding, findings_digest, run_deep_search, split_citations

    def _search(sq: Any) -> Finding:
        # x_search only where the brain runs it (the xAI plane); elsewhere the web
        on_x = sq.channel == "x" and ctx.brain is None
        r = (t_x_search if on_x else t_web_search)(ctx, {"query": sq.query})
        if r.is_error:
            return Finding(subquery=sq, error=r.content)
        body, cites = split_citations(r.content)
        cites += [s.get("uri", "") for s in (r.sources or []) if s.get("uri")]
        return Finding(subquery=sq, text=body, citations=cites)

    res = run_deep_search(
        question, clients=ctx.clients, cfg=ctx.cfg, backend=ctx.brain,
        search_fn=_search, investigate_fn=_search,   # no nested agents inside a member
        synthesize=False, max_subqueries=DEEP_RESEARCH_MAX_SUBQUERIES,
        max_rounds=DEEP_RESEARCH_MAX_ROUNDS,
    )
    budget.searches = len(res.findings)
    return ToolResult(_cap_output(ctx, findings_digest(res)))

