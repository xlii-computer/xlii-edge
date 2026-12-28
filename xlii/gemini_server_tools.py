"""Gemini-native server tools (``web_search``, ``code_execute``).

Wait-free parity with ``xlii/anthropic_server_tools.py`` and ``xlii/server_tools.py``:
when a seat or the home brain runs on ``gemini_native``, the built-in
``web_search`` and ``code_execute`` tools route to Google's server-side
grounding (``google_search``) and Python sandbox (``code_execution``) on the
turn's own ``GeminiNativeBackend``, while ``x_search`` is refused by name.

Zero changes to ``xlii/tool_schemas.py`` — xAI and Anthropic tool palettes and
wire bytes remain untouched.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from xlii.chat_backend import GigError

SOURCES_MAX = 20
_WEB_URI_RE = re.compile(r"^https?://[^\s/?#]+", re.I)

UNMAPPED_REFUSAL: dict[str, str] = {
    "x_search": (
        "x_search: search on X is an xAI server tool; this seat's brain "
        "is Gemini, which has no X index. Use web_search, or dispatch to an xAI seat."
    ),
}


def is_gemini(backend: Any) -> bool:
    """True when *backend* is a Gemini-native chat backend."""
    return (
        getattr(backend, "kind", "") == "gemini_native"
        or type(backend).__name__ == "GeminiNativeBackend"
    )


def _get(d: Any, *keys: str) -> Any:
    if not isinstance(d, dict):
        return None
    for k in keys:
        if k in d:
            return d[k]
    return None


def _clean_line(val: Any, limit: int) -> str:
    text = " ".join(str(val or "").split())
    return text[:limit]


def _record_usage(sink: Any, model: str, payload: dict[str, Any]) -> None:
    if sink is None or not hasattr(sink, "record_server_usage"):
        return
    usage = payload.get("usageMetadata")
    if not isinstance(usage, dict):
        return
    in_tok = int(usage.get("promptTokenCount") or 0)
    out_tok = int(usage.get("candidatesTokenCount") or 0) + int(
        usage.get("thoughtsTokenCount") or 0
    )
    if in_tok or out_tok:
        sink.record_server_usage(model, in_tok, out_tok)


def _call_generate(backend: Any, body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Send *body* through *backend* as a single non-streamed ``generateContent``
    request and return ``(model, payload)``."""
    model = str(getattr(backend, "model", None) or "gemini-3.8-flash")
    if hasattr(backend, "_send"):
        resp = backend._send(model, body, stream=False)
        try:
            raw = resp.read().decode("utf-8", "replace")
            payload = json.loads(raw)
        except ValueError as e:
            scrub = getattr(backend, "scrub", lambda s: s)
            raise GigError(scrub(f"gemini_native {model}: unreadable server-tool answer — {e}")[:500]) from None
        finally:
            resp.close()
    elif hasattr(backend, "generate"):
        payload = backend.generate(model, body)
    else:
        raise GigError(f"gemini_native {model}: backend cannot send generateContent")

    if not isinstance(payload, dict):
        raise GigError(f"gemini_native {model}: server tool returned a non-JSON-object body")
    if isinstance(payload.get("error"), dict):
        err = payload["error"]
        msg = str(err.get("message") or err.get("status") or "error")
        scrub = getattr(backend, "scrub", lambda s: s)
        raise GigError(scrub(f"gemini_native {model}: server tool error — {msg}")[:500])
    block = (payload.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise GigError(f"gemini_native {model}: prompt was blocked (blockReason {block})")
    return model, payload


def _extract_grounding_sources(cand: dict[str, Any]) -> list[dict[str, str]]:
    """Extract deduplicated ``[{"title", "uri"}]`` web sources from
    ``groundingMetadata.groundingChunks``."""
    meta = _get(cand, "groundingMetadata", "grounding_metadata")
    chunks = _get(meta, "groundingChunks", "grounding_chunks")
    if not isinstance(chunks, list):
        return []
    sources: list[dict[str, str]] = []
    seen_uris: set[str] = set()
    for ch in chunks:
        web = _get(ch, "web")
        if not isinstance(web, dict):
            continue
        uri = _clean_line(web.get("uri") or "", 500)
        if not uri or not _WEB_URI_RE.match(uri) or uri in seen_uris:
            continue
        seen_uris.add(uri)
        title = _clean_line(web.get("title") or "", 200)
        sources.append({"title": title, "uri": uri})
        if len(sources) >= SOURCES_MAX:
            break
    return sources


def _candidate_parts(payload: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cands = payload.get("candidates")
    if not isinstance(cands, list) or not cands or not isinstance(cands[0], dict):
        return {}, []
    cand = cands[0]
    parts = ((cand.get("content") or {}).get("parts") or [])
    return cand, [p for p in parts if isinstance(p, dict)]


def web_search_with_sources(
    backend: Any,
    query: str,
    *,
    allowed_domains: Optional[list[str]] = None,
    excluded_domains: Optional[list[str]] = None,
    sink: Any = None,
) -> tuple[str, list[dict[str, str]]]:
    """Run a grounded Google Search turn on *backend* and return
    ``(formatted_text, sources)``."""
    prompt = f"Search the web and answer concisely with sources: {query}"
    filters: list[str] = []
    if allowed_domains:
        clean_allowed = [_clean_line(d, 120) for d in allowed_domains[:20] if str(d).strip()]
        if clean_allowed:
            filters.append("only from domains: " + ", ".join(clean_allowed))
    if excluded_domains:
        clean_excluded = [_clean_line(d, 120) for d in excluded_domains[:20] if str(d).strip()]
        if clean_excluded:
            filters.append("excluding domains: " + ", ".join(clean_excluded))
    if filters:
        prompt += f" ({'; '.join(filters)})"

    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
    }
    model, payload = _call_generate(backend, body)
    _record_usage(sink, model, payload)

    cand, parts = _candidate_parts(payload)
    texts = [
        str(p["text"])
        for p in parts
        if isinstance(p.get("text"), str) and p["text"] and not p.get("thought")
    ]
    sources = _extract_grounding_sources(cand)
    out = "\n".join(texts).strip()
    if sources:
        lines = [
            f"- {s['title']} — {s['uri']}" if s.get("title") else f"- {s['uri']}"
            for s in sources
        ]
        out = f"{out}\n\nSources:\n" + "\n".join(lines) if out else "Sources:\n" + "\n".join(lines)
    return (out or "(no search results)"), sources


def web_search(
    backend: Any,
    query: str,
    *,
    allowed_domains: Optional[list[str]] = None,
    excluded_domains: Optional[list[str]] = None,
    sink: Any = None,
) -> str:
    """Run a grounded Google Search turn on *backend* and return the formatted text."""
    text, _sources = web_search_with_sources(
        backend,
        query,
        allowed_domains=allowed_domains,
        excluded_domains=excluded_domains,
        sink=sink,
    )
    return text


def code_execute(backend: Any, task: str, *, sink: Any = None) -> str:
    """Run *task* using Gemini's server-side Python ``code_execution`` sandbox."""
    prompt = (
        "Run code in the sandbox to solve this task and report the result:\n\n"
        f"{task}"
    )
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "tools": [{"code_execution": {}}],
    }
    model, payload = _call_generate(backend, body)
    _record_usage(sink, model, payload)

    _cand, parts = _candidate_parts(payload)
    runs: list[str] = []
    texts: list[str] = []
    for p in parts:
        if p.get("thought"):
            continue
        code_obj = _get(p, "executableCode", "executable_code")
        if isinstance(code_obj, dict):
            code_str = str(code_obj.get("code") or "").strip()
            if code_str:
                runs.append(f"code:\n{code_str}")
        res_obj = _get(p, "codeExecutionResult", "code_execution_result")
        if isinstance(res_obj, dict):
            stdout = str(res_obj.get("output") or "")
            outcome = str(res_obj.get("outcome") or "OUTCOME_UNSPECIFIED")
            if stdout:
                runs.append(f"stdout:\n{stdout.rstrip()}")
            runs.append(f"outcome: {outcome}")
        text = p.get("text")
        if isinstance(text, str) and text.strip():
            texts.append(text.strip())
    out = "\n\n".join(runs + texts).strip()
    return out or "(code execution returned no output)"
