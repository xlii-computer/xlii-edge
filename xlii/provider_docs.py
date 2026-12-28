"""The four main providers' own docs, read through their hosted docs MCP
servers (owner 2026-11-09: "the mcp for the 4 main providers… if thats not
already built into howie"). DNA, not a marketplace: how the brains xlii drives
actually run, from the people who run them. Every server is public and
keyless; each was checked live on 2026-11-09.

One :class:`DocsServer` per provider says which of its tools a search, a page
and a list map to, and how its answer is shaped for the model. xAI's and
Anthropic's servers answer in markdown already; OpenAI's and Google's answer
search with raw JSON hits, condensed here to title, link and snippet, and
neither has a page index worth reading, so a list there says to search. Google's
Cloud docs server (developerknowledge.googleapis.com) takes OAuth only; the
Gemini docs server is Google's own, linked from ai.google.dev's llms.txt.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

DEFAULT_PROVIDER = "xai"
MAX_RESULTS = 20


def _keep(text: str) -> str:
    return text


def _clean(text: Any) -> str:
    """One line of a hit: tags and docs markup out, whitespace folded."""
    s = re.sub(r"<[^>]+>", "", str(text or ""))
    s = re.sub(r"\{%[^%]*%\}", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _hits(text: str) -> Optional[list[dict]]:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    hits = data.get("hits") if isinstance(data, dict) else None
    return hits if isinstance(hits, list) else None


def shape_openai(text: str) -> str:
    """OpenAI's Algolia hits → ``title — url`` and a snippet; the url is what
    ``get`` takes."""
    hits = _hits(text)
    if hits is None:
        return text
    out: list[str] = []
    for n, hit in enumerate(hits, 1):
        if not isinstance(hit, dict):
            continue
        levels = hit.get("hierarchy") or {}
        title = " › ".join(_clean(levels.get(f"lvl{i}")) for i in range(1, 7) if levels.get(f"lvl{i}"))
        out.append(f"{n}. {title or '(untitled)'}\n   {hit.get('url') or ''}")
        snippet = _clean(hit.get("content"))
        if snippet:
            out.append(f"   {snippet[:300]}")
    return "\n".join(out) or "(no hits)"


def shape_google(text: str) -> str:
    """Gemini docs hits → the chunk id (what ``get`` takes), where it sits,
    and a snippet."""
    hits = _hits(text)
    if hits is None:
        return text
    out: list[str] = []
    for n, hit in enumerate(hits, 1):
        if not isinstance(hit, dict):
            continue
        out.append(f"{n}. {_clean(hit.get('breadcrumb')) or _clean(hit.get('heading'))}\n"
                   f"   page: {hit.get('chunk_id') or ''}")
        snippet = _clean(hit.get("snippet"))
        if snippet:
            out.append(f"   {snippet[:300]}")
    return "\n".join(out) or "(no hits)"


@dataclass(frozen=True)
class DocsServer:
    name: str                                  # the provider argument: anthropic
    label: str                                 # how a line names it: Anthropic (Claude)
    url: str
    search_tool: str
    search_count: str                          # the server's name for a result count
    get_tool: str
    get_key: str                               # the server's name for the page
    page_hint: str                             # what a page is here, for the schema and errors
    list_tool: Optional[str] = None
    list_args: dict = field(default_factory=dict)
    get_extra: dict = field(default_factory=dict)
    shape_search: Callable[[str], str] = _keep

    def search_args(self, query: str, max_results: Optional[int]) -> dict:
        args: dict[str, Any] = {"query": query}
        if max_results is not None:
            args[self.search_count] = max(1, min(int(max_results), MAX_RESULTS))
        return args

    def get_args(self, page: str) -> dict:
        page = page.strip()
        if self.get_key == "slug":
            page = page.lstrip("/")
        return {self.get_key: page, **self.get_extra}


SERVERS: dict[str, DocsServer] = {s.name: s for s in (
    DocsServer(
        name="xai", label="xAI (Grok)", url="https://docs.x.ai/api/mcp",
        search_tool="search_docs", search_count="max_results",
        get_tool="get_doc_page", get_key="slug", page_hint="a slug, e.g. developers/models",
        list_tool="list_doc_pages",
    ),
    DocsServer(
        name="anthropic", label="Anthropic (Claude)", url="https://platform.claude.com/docs/mcp",
        search_tool="search_docs", search_count="limit",
        get_tool="get_doc", get_key="path",
        page_hint="a path or a search result's URL, e.g. /docs/en/build-with-claude/prompt-caching",
        # every SDK's examples run a page past 150k characters; xlii is Python
        get_extra={"sdk_languages": ["python"]},
        list_tool="get_navigation", list_args={"format": "markdown"},
    ),
    DocsServer(
        name="openai", label="OpenAI", url="https://developers.openai.com/mcp",
        search_tool="search_openai_docs", search_count="limit",
        get_tool="fetch_openai_doc", get_key="url",
        page_hint="a search result's URL, e.g. https://developers.openai.com/api/docs/guides/streaming-responses",
        # no list: list_openai_docs pages through the whole site crawl, ChatGPT's help first
        shape_search=shape_openai,
    ),
    DocsServer(
        name="google", label="Google (Gemini)", url="https://gemini-api-docs-mcp.dev",
        search_tool="gemini_search_docs", search_count="limit",
        get_tool="gemini_get_doc", get_key="chunk_id",
        page_hint="a search result's page id, e.g. gemini-api-guides/function-calling.md#…",
        shape_search=shape_google,
    ),
)}

ALIASES = {"x": "xai", "grok": "xai", "claude": "anthropic", "gpt": "openai", "chatgpt": "openai",
           "gemini": "google"}


def server(name: Optional[str]) -> Optional[DocsServer]:
    """The provider's docs server; ``None`` for one xlii does not know."""
    key = (name or DEFAULT_PROVIDER).strip().lower()
    return SERVERS.get(ALIASES.get(key, key))
