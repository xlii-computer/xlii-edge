"""xlii's server tools on an OpenAI brain (provider-neutrality P3).

Sibling of :mod:`xlii.anthropic_server_tools` and :mod:`xlii.gemini_server_tools`.
``web_search`` and ``code_execute`` fire a one-shot OpenAI Responses API call
with OpenAI's server tools (``web_search`` / ``code_interpreter``) on the
brain's own client and model, returning answer text + structured sources.

``x_search`` has no OpenAI counterpart and is refused by name.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.chat_backend import GigError

UNMAPPED_REFUSAL = {
    "x_search": (
        "x_search: search on X is an xAI server tool; the OpenAI brain has no "
        "equivalent — use web_search, or a seat on Grok (/home xai)"
    ),
}


def is_openai(backend: Any) -> bool:
    return getattr(backend, "kind", "") == "openai_native" or (
        type(backend).__name__ == "OpenAINativeBackend"
    )


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _extract_text_and_sources(resp: Any) -> tuple[str, list[dict[str, str]]]:
    """Pull answer text and URL citation sources from a Responses API payload."""
    parts: list[str] = []
    sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    output = _get(resp, "output", []) or []
    for item in output:
        itype = _get(item, "type")
        if itype == "message":
            for block in _get(item, "content", []) or []:
                btype = _get(block, "type")
                if btype in ("output_text", "text"):
                    txt = _get(block, "text")
                    if txt:
                        parts.append(str(txt))
                    for ann in _get(block, "annotations", []) or []:
                        if _get(ann, "type") == "url_citation":
                            url = str(_get(ann, "url", "") or "").strip()
                            if url and url not in seen_urls:
                                seen_urls.add(url)
                                title = str(_get(ann, "title", "") or url).strip()
                                sources.append({"title": title, "url": url})
        elif itype == "code_interpreter_call":
            for out in _get(item, "outputs", []) or []:
                logs = _get(out, "logs")
                if logs:
                    parts.append(str(logs))

    text = "\n".join(p.strip() for p in parts if p and p.strip()).strip()
    if not text:
        fallback = _get(resp, "output_text")
        if fallback:
            text = str(fallback).strip()
    return text, sources


def _record_usage(resp: Any, model: str, sink: Any) -> None:
    if sink is None:
        return
    usage = _get(resp, "usage")
    if usage is None:
        return
    inp = int(_get(usage, "input_tokens", 0) or _get(usage, "prompt_tokens", 0) or 0)
    out = int(_get(usage, "output_tokens", 0) or _get(usage, "completion_tokens", 0) or 0)
    if inp or out:
        sink.record_server_usage(model, inp, out)


def _run_response(backend: Any, prompt: str, tools: list[dict[str, Any]], *, sink: Any = None) -> Any:
    from xlii.power import assert_live

    assert_live(what="openai server tool")
    model = backend.model
    try:
        resp = backend.client.responses.create(model=model, input=prompt, tools=tools)
    except Exception as e:
        gig_err = getattr(backend, "_gig_error", None)
        if callable(gig_err):
            raise gig_err(e, model) from e
        raise GigError(f"{backend.label}/{model}: {type(e).__name__}: {e}") from e
    _record_usage(resp, model, sink)
    return resp


def web_search_with_sources(
    backend: Any,
    query: str,
    *,
    allowed_domains: Optional[list[str]] = None,
    excluded_domains: Optional[list[str]] = None,
    sink: Any = None,
) -> tuple[str, list[dict[str, str]]]:
    """Search the web through OpenAI's Responses ``web_search`` server tool."""
    tool: dict[str, Any] = {"type": "web_search"}
    if allowed_domains:
        tool["filters"] = {"allowed_domains": list(allowed_domains)}
    prompt = f"Search the web and answer, citing sources: {query}"
    if excluded_domains:
        prompt += f"\nAvoid sources from these domains: {', '.join(excluded_domains)}."
    resp = _run_response(backend, prompt, [tool], sink=sink)
    text, sources = _extract_text_and_sources(resp)
    if sources:
        cite_lines = "\n".join(f"- [{s['title']}]({s['url']})" for s in sources)
        text = f"{text}\n\nSources:\n{cite_lines}" if text else f"Sources:\n{cite_lines}"
    return text or "(no search results)", sources


def web_search(
    backend: Any,
    query: str,
    *,
    allowed_domains: Optional[list[str]] = None,
    excluded_domains: Optional[list[str]] = None,
    sink: Any = None,
) -> str:
    text, _ = web_search_with_sources(
        backend,
        query,
        allowed_domains=allowed_domains,
        excluded_domains=excluded_domains,
        sink=sink,
    )
    return text


def code_execute(backend: Any, task: str, *, sink: Any = None) -> str:
    """Run Python in OpenAI's Responses ``code_interpreter`` container."""
    tool: dict[str, Any] = {"type": "code_interpreter", "container": {"type": "auto"}}
    resp = _run_response(backend, task, [tool], sink=sink)
    text, _ = _extract_text_and_sources(resp)
    return text or "(code execution returned no output)"
