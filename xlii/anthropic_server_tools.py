"""xlii's server tools on an Anthropic brain (proposals/anthropic-parity.md P3).

On the xAI home, ``web_search`` and ``code_execute`` are ordinary local tools
whose handler fires a one-shot Responses-API sub-call (``xlii.server_tools``).
On an Anthropic brain the same tools fire a one-shot Messages sub-call with
Anthropic's server tool declared (web search, code execution) on the brain's
own client and model, and hand the loop back the same thing: text, with the
sources named. The loop's tool-call shape never changes; nothing about the
server tool's blocks has to ride the conversation history.

``x_search`` (search on X) has no Anthropic counterpart and is refused by
name. A server-tool error comes back as a result block holding an error
object, not an exception — it is raised here as a ``GigError`` naming it.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.chat_backend import GigError

# Server tool versions (2026-10). The `_20260209` web tools (dynamic filtering)
# need a current model; older models take the basic variant.
WEB_SEARCH_CURRENT = "web_search_20260209"
WEB_SEARCH_BASIC = "web_search_20250305"
CODE_EXECUTION = "code_execution_20260521"
_CURRENT_WEB_FAMILIES = frozenset({
    "claude-fable-5-1", "claude-mythos-5-1", "claude-fable-5", "claude-mythos-5",
    "claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7",
    "claude-opus-4-6", "claude-sonnet-5-5", "claude-sonnet-5", "claude-sonnet-4-6",
})
MAX_PAUSES = 4          # pause_turn: resend so the server can finish its tool loop
MAX_TOKENS = 16_000

UNMAPPED_REFUSAL = {
    "x_search": ("x_search: search on X is an xAI server tool; the Anthropic brain has no "
                 "equivalent — use web_search, or a seat on Grok (/home xai)"),
}


def is_anthropic(backend: Any) -> bool:
    return getattr(backend, "kind", "") == "anthropic_native" or (
        type(backend).__name__ == "AnthropicNativeBackend")


def web_search_type(model: str) -> str:
    from xlii.anthropic_caps import model_caps

    caps = model_caps(model)
    return WEB_SEARCH_CURRENT if caps is not None and caps.family in _CURRENT_WEB_FAMILIES \
        else WEB_SEARCH_BASIC


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _run(backend: Any, prompt: str, tool: dict[str, Any], *, sink: Any = None) -> list[Any]:
    """One sub-call with ``tool`` declared; resend on ``pause_turn`` (the
    server paused its own tool loop) up to MAX_PAUSES. Returns every content
    block of the finished turn."""
    from xlii.power import assert_live

    assert_live(what="anthropic server tool")
    model = backend.model
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    blocks: list[Any] = []
    for _ in range(MAX_PAUSES + 1):
        resp = backend.client.messages.create(
            model=model, max_tokens=MAX_TOKENS, tools=[tool], messages=messages,
        )
        usage = _get(resp, "usage")
        if sink is not None and usage is not None:
            sink.record_server_usage(model, int(_get(usage, "input_tokens", 0) or 0),
                                     int(_get(usage, "output_tokens", 0) or 0))
        content = list(_get(resp, "content", []) or [])
        blocks.extend(content)
        stop = _get(resp, "stop_reason")
        if stop == "refusal":
            raise GigError(f"{tool['name']}: the model declined the request")
        if stop != "pause_turn":
            return blocks
        messages = messages + [{"role": "assistant", "content": content}]
    raise GigError(f"{tool['name']}: the server tool did not finish after {MAX_PAUSES} pauses")


def _raise_tool_error(blocks: list[Any], result_type: str, name: str) -> None:
    for b in blocks:
        if _get(b, "type") == result_type:
            content = _get(b, "content")
            if not isinstance(content, list) and _get(content, "error_code"):
                raise GigError(f"{name}: server tool error {_get(content, 'error_code')}")


def _text(blocks: list[Any]) -> str:
    return "\n".join(str(_get(b, "text", "")) for b in blocks
                     if _get(b, "type") == "text" and _get(b, "text")).strip()


def web_search(backend: Any, query: str, *, allowed_domains: Optional[list[str]] = None,
               excluded_domains: Optional[list[str]] = None, sink: Any = None) -> str:
    """Search the web through Anthropic's server tool; the answer plus its sources."""
    tool: dict[str, Any] = {"type": web_search_type(backend.model), "name": "web_search",
                            "max_uses": 5}
    if allowed_domains:
        tool["allowed_domains"] = list(allowed_domains)
    elif excluded_domains:
        tool["blocked_domains"] = list(excluded_domains)
    blocks = _run(backend, f"Search the web and answer, citing sources: {query}", tool,
                  sink=sink)
    _raise_tool_error(blocks, "web_search_tool_result", "web_search")
    sources: list[str] = []
    for b in blocks:
        if _get(b, "type") != "web_search_tool_result":
            continue
        for r in _get(b, "content") or []:
            url = _get(r, "url")
            if url and url not in sources:
                sources.append(url)
    out = _text(blocks) or "(no answer text)"
    if sources:
        out += "\n\nSources:\n" + "\n".join(f"- {u}" for u in sources[:12])
    return out


def code_execute(backend: Any, task: str, *, sink: Any = None) -> str:
    """Do ``task`` (a computation in words, or code to run) in Anthropic's
    sandbox; each run's stdout, stderr and return code, verbatim, then the
    model's note — the shape the xAI code_execute returns."""
    tool = {"type": CODE_EXECUTION, "name": "code_execution"}
    blocks = _run(backend, "Use the code execution tool to do this, then report the "
                           f"result:\n\n{task}", tool, sink=sink)
    _raise_tool_error(blocks, "bash_code_execution_tool_result", "code_execute")
    runs: list[str] = []
    for b in blocks:
        if _get(b, "type") != "bash_code_execution_tool_result":
            continue
        c = _get(b, "content")
        part = []
        if _get(c, "stdout"):
            part.append(f"stdout:\n{_get(c, 'stdout')}")
        if _get(c, "stderr"):
            part.append(f"stderr:\n{_get(c, 'stderr')}")
        part.append(f"return code: {_get(c, 'return_code')}")
        runs.append("\n".join(part))
    if not runs:
        raise GigError("code_execute: the sandbox returned no run (the model did not execute)")
    note = _text(blocks)
    return "\n\n".join(runs) + (f"\n\n{note}" if note else "")
