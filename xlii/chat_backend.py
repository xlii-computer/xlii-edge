"""Chat backends — which API brain drives a worker pass (gigwork G0/G1).

The worker loop's tools, gating, and read-only contract are xlii's; the *brain*
behind ``chat.completions.create`` is swappable. Home is the xAI plane
(``Clients.chat``, today's path, untouched when no backend is passed). A **gig**
is a named OpenAI-compatible endpoint (Kimi, DeepSeek, OpenRouter, Ollama, …)
hired for one bounded pass — never promoted to orchestrator.

Capabilities are enforced at schema-filter time, not prompt theater:
``CAP_MEMORY`` (``search_project`` — local ``StorageBackend`` recall),
``CAP_XAI_SERVER`` (``web_search`` / ``x_search`` / ``code_execute``), and
``CAP_MEDIA`` (``generate_image``). Gigs keep memory; server and media stay
home-plane (proposals/gigwork.md §4, open-home P0).

Provider registry (G1) lives in ``config.json``::

    "gigwork": {
      "providers": {
        "kimi": {"kind": "openai_compat",
                 "base_url": "https://api.moonshot.cn/v1",
                 "api_key_env": "KIMI_API_KEY",
                 "model": "moonshot-v1-128k",
                 "pricing": {"input_per_million": 0.6,      # optional; USD
                             "output_per_million": 2.5}}    # per million tok
      },
      "defaults": {
        "allow": ["kimi"],
        "investigate_gig": "kimi"   # or investigate_jam, not both
      }
    }

Keys come ONLY from the environment (``api_key_env``) — an inline ``api_key``
in config is refused outright, so an exported config can never carry a secret.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from xlii.cost import clean_rates

# Capability atoms — memory (local StorageBackend), xAI Responses plane, media.
CAP_CHAT = "chat"
CAP_TOOLS = "tools"
CAP_MEMORY = "memory"
CAP_XAI_SERVER = "xai_server"
CAP_MEDIA = "media"
# anthropic-parity P2b-1: the model takes mid-conversation ``role: "system"``
# messages. Decided per MODEL, not per provider (model_takes_mid_system); a
# provider row's ``mid_system: true|false`` overrides the list.
CAP_MID_SYSTEM = "mid_system"

# The one list of models that take mid-conversation system messages (claude-api
# skill, prompt-caching.md § Mid-conversation system messages and
# platform-availability.md: Opus 5, Opus 5.5, Opus 4.8, Fable 5 and 5.1, Mythos
# 5 and 5.1; NOT Sonnet 5, Haiku or older Opus — those 400 with "role 'system'
# is not supported on this model"). KNOWN ids only (anthropic_caps.known_id):
# an exact id, or one with a snapshot / version / ``[1m]`` suffix — a future
# ``claude-opus-5-8`` is not on the list until it is added here.
MID_SYSTEM_MODELS = ("claude-opus-5", "claude-opus-5-5", "claude-opus-4-8",
                     "claude-sonnet-5-5", "claude-haiku-5-5",
                     "claude-fable-5", "claude-fable-5-1",
                     "claude-mythos-5", "claude-mythos-5-1")


def model_takes_mid_system(model: str) -> bool:
    """True when ``model`` names an id in :data:`MID_SYSTEM_MODELS` (see
    ``anthropic_caps.known_id``). A platform prefix before ``claude-`` is
    ignored."""
    from xlii.anthropic_caps import known_id

    return known_id(model, MID_SYSTEM_MODELS) is not None


class ToolResultMessage(dict):
    """An OpenAI-shaped ``role: "tool"`` message that knows it reports an
    error. The flag is an attribute, never a key: every OpenAI-shaped client
    serializes the dict's keys only, so the xAI and compat bytes are what they
    were; the Anthropic adapter reads it as ``is_error`` on the tool_result
    (anthropic-parity P2b-1). A copy through ``dict()`` drops the flag — the
    safe side (an error reads as an ordinary result, as before)."""

    is_error: bool = False
    # The call did not do what it was asked (an instrument that failed WITH a
    # body still reads is_error False to the model): the turn record's
    # outcome (action_claims.tool_lines). An attribute, never a key.
    failed: bool = False


class TurnMessage(dict):
    """The ``role: "user"`` message that opened a turn, carrying that turn's
    tail record (anthropic-parity P2b-1) as attributes, never keys — so the
    record travels with its history thread (a parked ``/chat`` thread keeps
    it) and every OpenAI-shaped path sends the plain message.

    ``tail_record``: ``{"sections": [(name, text), …] the tail's section
    state at this turn, "sent": the update sent after this message, or
    None}``. ``tail_untracked``: this thread's earlier tails cannot be
    rebuilt (a resumed episode saved without them), so it keeps P1's
    layout.

    ``history_ttl``: the TTL of this message's history mark when it is not
    the default 5m — ``"1h"`` on a face talk thread whose provider row sets
    ``cache_ttl: "1h"`` (talk_thread.py), so an owner who replies 5–60
    minutes apart still reads the history. The adapter honours it only when
    its own ``cache_ttl`` is 1h too: tools, rail and history at one TTL keep
    the longer-before-shorter order."""

    tail_record: Optional[dict] = None
    tail_untracked: bool = False
    # action_claims: the turn's ``## harness`` lines when the re-ask ran.
    harness_record: Optional[list] = None
    history_ttl: Optional[str] = None


# Why a reply stopped (anthropic-parity P2b-2): a finish_reason that means
# the token cap cut it off, on any provider ("length" is the OpenAI-shaped
# name every backend reports; "max_tokens" is Anthropic's raw one). The turn
# loop shows the owner CUT_OFF_LINE (or the Anthropic adapter's ``cut_off``
# note, which names the cap) and keeps it out of the history.
CUT_OFF_FINISH = frozenset({"length", "max_tokens"})
CUT_OFF_LINE = "(cut off: max_tokens reached)"

REPLAY_KEEP = 256  # tool rounds whose thinking a thread keeps for replay


class ThinkingReplay:
    """One conversation thread's kept tool rounds, for replaying their
    thinking (anthropic-parity P2b-2).

    Owned by the thread — the agent's history, a face talk thread — not by a
    backend, so it outlives a tier row that mints a backend per turn. Each
    round is keyed by its tool_use ids and holds the response's blocks
    exactly as they came back plus a digest of the request prefix that
    produced them (``anthropic_native.prefix_digest``); the adapter replays a
    round only while the prefix ahead of it is unchanged.

    Thinking is bound to the model that wrote it: the store is bound to one
    brain identity (model, base URL), and a request on another brain drops
    every round (:meth:`bind`). Bounded at ``keep`` rounds, dropped oldest
    first and half at a time — dropping the oldest thinking is the one
    removal the history check allows (a leading run)."""

    def __init__(self, keep: int = REPLAY_KEEP) -> None:
        from collections import OrderedDict

        self.keep = keep
        self.evictions = 0  # batches dropped (each one cache rewrite)
        self.brain: Optional[tuple] = None
        self._rounds: "OrderedDict[tuple[str, ...], tuple[list[dict], str]]" = OrderedDict()

    def bind(self, brain: tuple) -> None:
        """Requests now run on ``brain``; a different one drops the store."""
        if self.brain != brain:
            self._rounds.clear()
            self.brain = brain

    def put(self, key: tuple[str, ...], blocks: list[dict], digest: str) -> None:
        """Keep one round. Past ``keep`` the oldest HALF goes at once: each
        eviction rewrites the cache from the first dropped round on, so one
        drop per batch costs one rewrite where one drop per round would
        rewrite nearly the whole history on every request."""
        self._rounds[key] = (blocks, digest)
        self._rounds.move_to_end(key)
        if len(self._rounds) > self.keep:
            self.evictions += 1
            while len(self._rounds) > self.keep // 2:
                self._rounds.popitem(last=False)

    def get(self, key: tuple[str, ...]) -> Optional[tuple[list[dict], str]]:
        return self._rounds.get(key)

    def clear(self) -> None:
        self._rounds.clear()

    def __len__(self) -> int:
        return len(self._rounds)


def tool_message(tool_call_id: Any, content: Any, *, is_error: bool = False,
                 failed: bool = False) -> dict:
    """The loop's tool-result history entry, keys in the order every path
    has always sent: role, tool_call_id, content."""
    msg = ToolResultMessage(role="tool", tool_call_id=tool_call_id, content=content)
    if is_error:
        msg.is_error = True
    if failed or is_error:
        msg.failed = True
    return msg

HOME_CAPABILITIES = frozenset({
    CAP_CHAT, CAP_TOOLS, CAP_MEMORY, CAP_XAI_SERVER, CAP_MEDIA,
})
GIG_CAPABILITIES = frozenset({CAP_CHAT, CAP_TOOLS, CAP_MEMORY})

MEMORY_TOOL_NAMES = frozenset({"search_project"})
# ``provider_docs`` is NOT in these sets — outbound HTTP to the providers' docs servers, not Responses.
XAI_SERVER_TOOL_NAMES = frozenset({"web_search", "x_search", "code_execute"})
MEDIA_TOOL_NAMES = frozenset({"generate_image", "edit_image"})

_VALID_KINDS = frozenset({"anthropic_native", "gemini_native", "openai_native", "bedrock_native", "openai_compat"})
# The kinds whose request knobs (thinking / effort / thinking_display /
# max_tokens) xlii maps, each against its own per-model table: Claude's
# (anthropic_caps), Gemini's (gemini_caps), OpenAI's (openai_caps), and
# Amazon Bedrock's (bedrock_caps). ``max_tokens`` is also accepted on ``openai_compat``.
KNOB_KINDS = ("anthropic_native", "gemini_native", "openai_native", "bedrock_native")


class ChatBackend:
    """One chat brain: ``create(**kwargs)`` plus identity + capability flags.

    ``model`` is the backend's fixed model ("" = caller resolves per role, the
    home behavior). Subclasses implement :meth:`create` with the OpenAI
    chat-completions call signature (messages / tools / temperature / …).
    """

    label: str = "?"
    model: str = ""
    capabilities: frozenset = GIG_CAPABILITIES
    # The gig provider's own rates (``cost.clean_rates`` shape); None = bill
    # against cfg.pricing[model] like the home plane.
    pricing: Optional[dict] = None
    # anthropic-parity P1: True on a backend that caches the system prompt's
    # frozen rail. The turn loop passes ``system_rail=<prefix>`` to such a
    # backend only; every other backend pops the key unseen.
    takes_system_rail: bool = False
    # provider-neutrality P1/P3: True on a backend whose provider performs
    # server-side automatic prefix caching (xAI, OpenAI, DeepSeek, Kimi, …).
    supports_prefix_cache: bool = False
    # provider-neutrality P1: True on OpenAI-compat thinking endpoints (Kimi,
    # DeepSeek) that require ``reasoning_content`` echoed on assistant tool-call
    # messages within a tool loop.
    replays_reasoning_content: bool = False

    def create(self, **kwargs: Any) -> Any:  # pragma: no cover - interface
        raise NotImplementedError

    def sees_images(self) -> Optional[bool]:
        """Does this brain read image parts? None = unknown, and the turn's
        vision gate falls back to its model-name heuristic."""
        return None

    def context_window(self, model: str = "") -> Optional[int]:
        """Known context window in tokens for *model* (or this backend's model),
        or None to fall back to ``session_meter.context_window``."""
        _ = model
        return None

    def nonstreaming_cap(self, model: str = "") -> Optional[int]:
        """Maximum output tokens allowed on a non-streaming call, or None."""
        _ = model
        return None

    def allows_tool(self, name: str) -> bool:
        """Schema-filter hook: memory / server / media caps gate tool names."""
        if name in MEMORY_TOOL_NAMES:
            return CAP_MEMORY in self.capabilities
        if name in XAI_SERVER_TOOL_NAMES:
            return CAP_XAI_SERVER in self.capabilities
        if name in MEDIA_TOOL_NAMES:
            return CAP_MEDIA in self.capabilities
        return True


def _uses_max_completion_tokens(model: str) -> bool:
    """OpenAI o-series (o1/o3/o4) and gpt-5* models require
    ``max_completion_tokens`` instead of ``max_tokens``."""
    m = (model or "").strip().lower()
    if "/" in m:
        m = m.rsplit("/", 1)[-1]
    return (
        m.startswith("gpt-5")
        or m in ("o1", "o3", "o4")
        or m.startswith(("o1-", "o3-", "o4-"))
    )


def _strip_reasoning_content(messages: Any) -> Any:
    """Return *messages* with any ``reasoning_content`` keys removed (shallow
    copy only when at least one message carries it)."""
    if not isinstance(messages, list):
        return messages
    if not any(isinstance(m, dict) and "reasoning_content" in m for m in messages):
        return messages
    out = []
    for m in messages:
        if isinstance(m, dict) and "reasoning_content" in m:
            cleaned = {k: v for k, v in m.items() if k != "reasoning_content"}
            out.append(cleaned)
        else:
            out.append(m)
    return out


class HomeBackend(ChatBackend):
    """Today's path as a backend: wraps ``Clients.chat`` (used by jams/tests;
    a ``WorkerAgent`` with no backend still calls the clients directly)."""

    capabilities = HOME_CAPABILITIES
    supports_prefix_cache = True

    def __init__(self, clients: Any) -> None:
        self._clients = clients
        self.label = getattr(clients, "label", "primary")
        self.model = ""  # per-role resolution stays with the caller

    def create(self, **kwargs: Any) -> Any:
        from xlii.power import assert_live

        assert_live(what="chat completion")
        kwargs.pop("system_rail", None)  # Anthropic-only boundary; never on the wire
        kwargs.pop("system_tails", None)  # Anthropic-only (P2b-1); never on the wire
        kwargs.pop("thinking_replay", None)  # Anthropic/Gemini-only (P2b-2); never on the wire
        if "messages" in kwargs:
            kwargs["messages"] = _strip_reasoning_content(kwargs["messages"])
        try:
            return self._clients.chat.chat.completions.create(**kwargs)
        except Exception as e:
            typed = _openai_typed_error(e, f"{self.label}/{kwargs.get('model') or self.model or 'xai'}")
            if typed is None:
                raise
            raise typed from e


_NO_STREAM_OPTIONS_HOSTS = frozenset({"api.kimi.com", "api.moonshot.cn", "api.moonshot.ai"})


class OpenAICompatBackend(ChatBackend):
    """A gig: any OpenAI-compatible chat endpoint, keyed from the environment."""

    capabilities = GIG_CAPABILITIES
    supports_stream_options: bool = True
    _supports_vision: Optional[bool] = None
    _context_window: Optional[int] = None

    def __init__(self, *, label: str, model: str, api_key: str, base_url: str,
                 temperature: Optional[float] = None,
                 cache_marks: bool = False,
                 default_headers: Optional[dict[str, str]] = None,
                 supports_stream_options: Optional[bool] = None,
                 supports_vision: Optional[bool] = None,
                 context_window: Optional[int] = None,
                 replays_reasoning_content: bool = False,
                 effort: Optional[str] = None,
                 max_tokens: Optional[int] = None) -> None:
        from openai import OpenAI

        self.label = label
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.cache_marks = cache_marks
        if supports_stream_options is None:
            _host = base_url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
            self.supports_stream_options = _host not in _NO_STREAM_OPTIONS_HOSTS
        else:
            self.supports_stream_options = supports_stream_options
        self._supports_vision = supports_vision
        self._context_window = context_window
        self.replays_reasoning_content = replays_reasoning_content
        self.effort = effort
        self.max_tokens = max_tokens
        self.supports_prefix_cache = True
        extra = {"default_headers": default_headers} if default_headers else {}
        self._chat = OpenAI(api_key=api_key, base_url=base_url, **extra)

    def sees_images(self) -> Optional[bool]:
        override = getattr(self, "_supports_vision", None)
        if override is not None:
            return override
        from xlii.multimodal import model_supports_vision

        return model_supports_vision(self.model)

    def context_window(self, model: str = "") -> Optional[int]:
        override = getattr(self, "_context_window", None)
        if override is not None:
            return override
        from xlii.session_meter import context_window as meter_window

        return meter_window(model or self.model)

    def create(self, **kwargs: Any) -> Any:
        # xAI prompt-cache headers are home-plane plumbing — never send them to
        # a foreign endpoint. stream_options={"include_usage": True} IS standard
        # OpenAI Chat Completions and is required for streaming usage; only drop
        # it on endpoints known to reject it (e.g. Kimi).
        kwargs.pop("extra_headers", None)
        if not self.supports_stream_options:
            kwargs.pop("stream_options", None)
        # The rail boundary is native-only metadata; the OpenAI SDK rejects
        # unknown kwargs, and the string is unchanged.
        kwargs.pop("system_rail", None)
        kwargs.pop("system_tails", None)  # likewise (P2b-1)
        kwargs.pop("thinking_replay", None)  # likewise (P2b-2)
        # Foreign brains have their own parameter rules (Kimi K2 allows ONLY
        # temperature=1; others reject sampling knobs the home plane accepts).
        # The caller's temperature is ALWAYS dropped: a provider that pins one
        # sends that, otherwise the endpoint's own default applies.
        kwargs.pop("temperature", None)
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if self.effort and "reasoning_effort" not in kwargs:
            kwargs["reasoning_effort"] = self.effort
        if self.max_tokens is not None and "max_tokens" not in kwargs and "max_completion_tokens" not in kwargs:
            kwargs["max_tokens"] = self.max_tokens
        target_model = str(kwargs.get("model") or self.model)
        if ("max_tokens" in kwargs
                and "max_completion_tokens" not in kwargs
                and _uses_max_completion_tokens(target_model)):
            kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")
        if "messages" in kwargs and not self.replays_reasoning_content:
            kwargs["messages"] = _strip_reasoning_content(kwargs["messages"])
        if self.cache_marks:
            msgs = kwargs.get("messages")
            if isinstance(msgs, list):
                kwargs["messages"] = _with_cache_marks(msgs)
        from xlii.power import assert_live

        assert_live(what="chat completion")
        try:
            return self._chat.chat.completions.create(**kwargs)
        except Exception as e:
            typed = _openai_typed_error(e, f"{self.label}/{target_model}")
            if typed is None:
                raise
            raise typed from e


def _openai_typed_error(e: Exception, where: str) -> Optional[GigRetryable]:
    """An OpenAI SDK status error as its typed GigError (429 · 401 · 403), else None."""
    try:
        import openai
    except ImportError:  # pragma: no cover - openai is a core dependency
        return None
    if not isinstance(e, openai.APIStatusError):
        return None
    response = getattr(e, "response", None)
    text = str(e)
    body = getattr(e, "body", None)
    if body and str(body) not in text:
        text = f"{text} {str(body)[:300]}"
    code = getattr(e, "code", None) or ""
    if not code and isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        code = str(err.get("code") or err.get("type") or "")
    return gig_status_error(where, getattr(e, "status_code", None), text,
                            getattr(response, "headers", None), code=str(code))


def _markable(msg: Any) -> bool:
    """A message whose content can carry a cache_control part: a dict with a
    non-empty string content, or a parts list holding at least one text part.
    Assistant tool-call turns (content None / SDK objects) are never touched."""
    if not isinstance(msg, dict):
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return bool(content)
    if isinstance(content, list):
        return any(isinstance(p, dict) and "text" in p for p in content)
    return False


def _marked(msg: "dict[str, Any]") -> "dict[str, Any]":
    """A copy of ``msg`` with ``cache_control: ephemeral`` on its last text
    part (string content converts to parts form). Pure — the worker loop
    reuses its messages list across iterations, so nothing is mutated."""
    out = dict(msg)
    content = out["content"]
    if isinstance(content, str):
        out["content"] = [{"type": "text", "text": content,
                           "cache_control": {"type": "ephemeral"}}]
        return out
    parts = list(content)
    for i in range(len(parts) - 1, -1, -1):
        if isinstance(parts[i], dict) and "text" in parts[i]:
            parts[i] = {**parts[i], "cache_control": {"type": "ephemeral"}}
            break
    out["content"] = parts
    return out


def _with_cache_marks(messages: "list[Any]") -> "list[Any]":
    """Copy of ``messages`` with anthropic-style cache breakpoints on the last
    system message and the last user message.

    Anthropic (and aggregators that front it, e.g. OpenRouter) cache the prefix
    up to a marked block — automatic server-side caching (DeepSeek, OpenAI,
    Gemini) needs none of this. Marking system covers the tools+system harness
    prefix (the bulk of a worker pass's tokens); marking the last user message
    extends the cached prefix over the task, so a multi-iteration tool loop
    re-reads it instead of re-buying it. Roles stay system/user only — tool
    and assistant messages keep their wire shape."""
    sys_i = user_i = -1
    for i, m in enumerate(messages):
        if not _markable(m):
            continue
        role = m.get("role")
        if role == "system":
            sys_i = i
        elif role == "user":
            user_i = i
    out = list(messages)
    for i in {sys_i, user_i} - {-1}:
        out[i] = _marked(out[i])
    return out


# --------------------------------------------------------------------------- #
#  Preset catalog — known OpenAI-compatible endpoints, one `/gigwork add` away
# --------------------------------------------------------------------------- #
#
# Conventions only: base_url + the conventional key env + a sane default model.
# The model lands in YOUR config where you can edit it (`--model` overrides at
# add time); slugs drift faster than endpoints, so treat them as suggestions.
# Nothing here is contacted until you hire — presets are inert strings.

GIG_PRESETS: dict[str, dict[str, Any]] = {
    "kimi": {
        "base_url": "https://api.kimi.com/coding/v1",
        "api_key_env": "KIMI_API_KEY",
        "model": "k3",
        "supports_stream_options": False,
        "replays_reasoning_content": True,
        "note": "Kimi For Coding (coding subscription — NOT the Moonshot chat platform)",
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",
        "replays_reasoning_content": True,
        "note": "DeepSeek V3 chat (deepseek-reasoner for R1)",
    },
    "anthropic": {
        # brain-on-the-line decision 2: a new `anthropic` row is native — the
        # compat layer loses prompt caching and thinking. `--compat` picks the
        # OpenAI-compatible layer; a row already in a config keeps its kind.
        "kind": "anthropic_native",
        "base_url": "https://api.anthropic.com/v1",
        "api_key_env": "ANTHROPIC_API_KEY",
        "model": "claude-sonnet-5",
        "note": "Claude, native API (caching, thinking; same key as /consult) — --compat for the OpenAI-compat layer",
    },
    "gemini": {
        # google-ecosphere G4: Gemini's native API (gemini_native.py) — thinking
        # knobs, thought signatures across tool rounds, cached and thinking
        # tokens in the ledger. A row already in a config with kind
        # openai_compat (the compat endpoint, …/v1beta/openai/) keeps running
        # as it was: the kind is the row's, never rewritten.
        "kind": "gemini_native",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_key_env": "GEMINI_API_KEY",
        "model": "gemini-3.8-flash",
        "note": "Google Gemini, native API (thinking knobs, thought signatures)",
    },
    "meta-muse": {
        "base_url": "https://api.meta.ai/v1",
        "api_key_env": "META_MUSE_API_KEY",
        "model": "muse-spark-1.3",
        "note": "Meta Muse Spark (OpenAI-compatible) — the scribe seat's brain",
    },
    "huggingface": {
        "base_url": "https://router.huggingface.co/v1",
        "api_key_env": "HF_TOKEN",
        "model": "meta-llama/Llama-3.3-70B-Instruct",
        "note": "HF Inference Providers router — any hosted slug, one token",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "model": "openrouter/auto",
        "note": "aggregator — one key, many models",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key_env": "GROQ_API_KEY",
        "model": "llama-3.3-70b-versatile",
        "note": "very fast open-weights inference",
    },
    "together": {
        "base_url": "https://api.together.xyz/v1",
        "api_key_env": "TOGETHER_API_KEY",
        "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "note": "open-weights catalog",
    },
    "mistral": {
        "base_url": "https://api.mistral.ai/v1",
        "api_key_env": "MISTRAL_API_KEY",
        "model": "mistral-large-latest",
        "note": "Mistral platform",
    },
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key_env": "NVIDIA_API_KEY",
        "model": "meta/llama-3.3-70b-instruct",
        # build.nvidia.com's hosted catalog (owner, 2026-10-27): no charge, rate
        # limited (about 40 requests a minute), for trial and evaluation — not
        # production (NVIDIA API Trial Terms of Service)
        "note": "NVIDIA build catalog — free trial, rate-limited, evaluation use only",
    },
    "fireworks": {
        "base_url": "https://api.fireworks.ai/inference/v1",
        "api_key_env": "FIREWORKS_API_KEY",
        "model": "accounts/fireworks/models/llama-v3p3-70b-instruct",
        "note": "open-weights serving",
    },
    "openai": {
        "kind": "openai_native",
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "model": "gpt-5",
        "note": "OpenAI native API (reasoning_effort, max_completion_tokens, Responses server tools) — --compat for openai_compat",
    },
    "bedrock": {
        "kind": "bedrock_native",
        "base_url": "https://bedrock-runtime.us-east-1.amazonaws.com",
        "api_key_env": "AWS_BEARER_TOKEN_BEDROCK",
        "model": "global.amazon.ergo-1.0",
        "note": "Amazon Bedrock native Converse API (Ergo-1.0, Nova, Claude; prompt caching) — --compat for Mantle OpenAI-compat, --region <aws-region>",
    },
    "ollama": {
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key_env": "OLLAMA_API_KEY",
        "model": "qwen2.5-coder:14b",
        "note": "local Ollama — no key needed; model = whatever chat model you've pulled",
        "key_optional": True,
    },
    "vllm": {
        "base_url": "http://127.0.0.1:8000/v1",
        "api_key_env": "VLLM_API_KEY",
        "model": "default",
        "note": "local vLLM OpenAI-compatible server — no key needed by default",
        "key_optional": True,
    },
    "llama-cpp": {
        "base_url": "http://127.0.0.1:8080/v1",
        "api_key_env": "LLAMA_CPP_API_KEY",
        "model": "default",
        "note": "local llama.cpp llama-server — no key needed by default",
        "key_optional": True,
    },
    "lmstudio": {
        "base_url": "http://127.0.0.1:1234/v1",
        "api_key_env": "LMSTUDIO_API_KEY",
        "model": "default",
        "note": "local LM Studio OpenAI-compatible server — no key needed",
        "key_optional": True,
    },
}


# --------------------------------------------------------------------------- #
#  Provider registry (G1) — parse config, mint backends, friendly errors
# --------------------------------------------------------------------------- #


class GigError(RuntimeError):
    """Configuration/lookup problem a user can act on (message is the fix)."""


class PostureRefusal(GigError):
    """The brain posture refuses this pick (xlii/brain_posture.py): forced
    with nothing designated. A ``GigError``, so every caller that already
    says a gig's refusal in one line says this one too."""


class GigRetryable(GigError):
    """A provider failure that names its class (:mod:`xlii.failure_class`) and,
    when the response said, how long to wait (``retry_after``, seconds). Still a
    GigError, so every ``except GigError`` keeps catching it."""

    failure_class = ""

    def __init__(self, message: str, *, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GigQuota(GigRetryable):
    """The provider's allowance is spent (a quota or billing 429)."""

    failure_class = "quota"


class GigThrottled(GigRetryable):
    """Too many requests too fast (a plain 429)."""

    failure_class = "throttled"


class GigAuth(GigRetryable):
    """The key was refused (401) or lacks permission (403)."""

    failure_class = "auth"


def gig_status_error(where: str, status: Optional[int], text: str,
                     headers: Any = None, code: str = "") -> Optional[GigRetryable]:
    """The typed GigError for an HTTP status a provider answered with: 429 is
    quota when the body says so (else throttled), 401/403 is auth; None for any
    other status. ``code`` is the provider's error code or type, when it sent one.
    ``retry_after`` comes from the response headers."""
    from xlii.failure_class import looks_like_quota, retry_after

    after = retry_after(headers)
    if status == 429:
        if looks_like_quota(text, code):
            return GigQuota(f"{where}: quota spent (429) — {text}"[:500], retry_after=after)
        return GigThrottled(f"{where}: rate limited (429) — {text}"[:500], retry_after=after)
    if status == 402:
        return GigQuota(f"{where}: quota spent (402) — {text}"[:500], retry_after=after)
    if status == 400 and looks_like_quota(text, code):
        return GigQuota(f"{where}: quota spent (400) — {text}"[:500], retry_after=after)
    if status in (401, 403):
        lead = "the key was refused (401)" if status == 401 else "the key lacks permission (403)"
        return GigAuth(f"{where}: {lead} — {text}"[:500], retry_after=after)
    return None


# Hosts whose "auto" cache setting means "send cache_control marks".
_ANTHROPIC_CACHE_HOSTS = frozenset({"api.anthropic.com"})


@dataclass(frozen=True)
class GigProvider:
    name: str
    kind: str
    base_url: str
    api_key_env: str
    model: str
    # Local endpoints (Ollama) authenticate with nothing; the OpenAI client
    # still wants a string, so resolve sends a placeholder when the env is
    # absent instead of refusing.
    key_optional: bool = False
    # Foreign brains have their own parameter rules (Kimi K2 allows ONLY
    # temperature=1). None = omit the parameter and let the endpoint use its
    # own default; a number pins it for this provider.
    temperature: Optional[float] = None
    # Prompt-cache marks ("auto" | "on" | "off"; config: "auto" | true | false).
    # Anthropic-style endpoints cache nothing without explicit cache_control
    # breakpoints; auto turns them on for api.anthropic.com only — providers
    # that cache server-side (DeepSeek, OpenAI, Gemini) need no marks, and
    # "on" opts in an aggregator/proxy that honors them (e.g. OpenRouter).
    cache: str = "auto"
    # Per-provider USD rates (``pricing`` block, the cfg.pricing entry shape).
    # None = unpriced here; a turn falls back to cfg.pricing[model].
    pricing: Optional[dict] = field(default=None, hash=False)
    # Prompt-cache TTL for the rail and tool breakpoints (anthropic-parity P1):
    # "5m" (default) | "1h". Honored by kind anthropic_native only.
    cache_ttl: str = "5m"
    # Paranoid mode P1 (proposals/paranoid-mode.md): this brain gets a redacted
    # copy of every turn — the box's identity strings swapped for placeholders,
    # the map kept at home (xlii/redact.py). Config: "redact": true.
    redact: bool = False
    # Mid-conversation system messages (anthropic-parity P2b-1): None = the
    # model decides (MID_SYSTEM_MODELS); True/False overrides the list.
    # Honored by kind anthropic_native only.
    mid_system: Optional[bool] = None
    # The workspace an Anthropic row's requests name (2026-10-31: a second key,
    # made inside a workspace, was refused 404 under the org key's global
    # ANTHROPIC_WORKSPACE_ID). None = that global slot; "" = no header (a key
    # made inside a workspace needs none); a NAME = that vault/env slot.
    workspace_env: Optional[str] = None
    # Request knobs (anthropic-parity P2b-2), checked against the model in
    # anthropic_caps: None = the default (adaptive thinking sent wherever the
    # model has it; effort unsent; display the API's "omitted"; max_tokens
    # 32000 streamed / 8192 not). Honored by kind anthropic_native only.
    thinking: Optional[str] = None
    effort: Optional[str] = None
    thinking_display: Optional[str] = None
    max_tokens: Optional[int] = None
    # Explicit context caching (antigravity A1, gemini_cache.CacheSettings):
    # None = off, the default. Honored by kind gemini_native only.
    context_cache: Any = field(default=None, hash=False)
    # The row's own ladder (jam-brains J1, xlii/ladders.py): {rung: {"model":
    # …, <knob>: …}} for the rungs it declares; the rest come from the stock
    # ladder for its kind, else the row's model (ladders.provider_ladder).
    rungs: Optional[dict] = field(default=None, hash=False)
    # provider-neutrality P1: per-row opt-outs/overrides for OpenAI-compat
    # endpoints (defaults stay safe for standard OpenAI/DeepSeek/Meta/Ollama).
    supports_stream_options: bool = True
    supports_vision: Optional[bool] = None
    context_window: Optional[int] = None
    replays_reasoning_content: bool = False

    @property
    def key_set(self) -> bool:
        # the SAME lookup the turn uses (vault first, environment second) — an
        # env-only check told Doctor and /status "unset, export it" for a key
        # sitting in the vault (2026-10-03)
        return self.key_optional or bool(resolve_gig_key(self.name, self.api_key_env))

    @property
    def host(self) -> str:
        return self.base_url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0]

    @property
    def is_local(self) -> bool:
        return self.host in {"127.0.0.1", "localhost", "::1"}

    @property
    def is_anthropic(self) -> bool:
        """Anthropic's API: the native kind, or the OpenAI-compat layer on
        api.anthropic.com — the rows that send the workspace header."""
        return self.kind == "anthropic_native" or self.host in _ANTHROPIC_CACHE_HOSTS

    @property
    def cache_effective(self) -> bool:
        if self.cache == "on":
            return True
        if self.cache == "off":
            return False
        if self.kind in ("anthropic_native", "bedrock_native"):
            return True
        return self.host in _ANTHROPIC_CACHE_HOSTS


def _redact_flag(name: str, raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    raise GigError(f"gigwork.providers.{name}: redact must be true or false; got {raw!r}")


def gig_providers(cfg: Any) -> dict[str, GigProvider]:
    """Validated ``gigwork.providers`` map from config. Bad entries raise
    :class:`GigError` naming the entry and the fix — never silently dropped
    (a typo'd provider that vanishes would read as "gigwork is broken")."""
    block = getattr(cfg, "gigwork", None) or {}
    raw = block.get("providers") if isinstance(block, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict[str, GigProvider] = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            raise GigError(f"gigwork.providers.{name}: expected an object")
        if "api_key" in entry:
            raise GigError(
                f"gigwork.providers.{name}: inline api_key is refused — "
                "put the key in the environment and reference it via api_key_env"
            )
        kind = str(entry.get("kind", "openai_compat"))
        if kind not in _VALID_KINDS:
            raise GigError(
                f"gigwork.providers.{name}: unknown kind {kind!r} "
                f"(supported: {', '.join(sorted(_VALID_KINDS))})"
            )
        base_url = str(entry.get("base_url", "")).strip()
        api_key_env = str(entry.get("api_key_env", "")).strip()
        model = str(entry.get("model", "")).strip()
        missing = [k for k, v in
                   (("base_url", base_url), ("api_key_env", api_key_env), ("model", model))
                   if not v]
        if missing:
            raise GigError(
                f"gigwork.providers.{name}: missing {', '.join(missing)}"
            )
        if kind == "gemini_native" and base_url.rstrip("/").endswith("/openai"):
            raise GigError(
                f"gigwork.providers.{name}: kind gemini_native on Google's OpenAI-compatible "
                f"base URL ({base_url}) — the native API is …/v1beta; /gigwork rm {name}, "
                "then /gigwork add gemini"
            )
        if kind == "bedrock_native" and (
            base_url.rstrip("/").endswith("/openai/v1")
            or "bedrock-mantle." in base_url.lower()
        ):
            raise GigError(
                f"gigwork.providers.{name}: kind bedrock_native on Bedrock's OpenAI-compatible "
                f"Mantle URL ({base_url}) — the native Converse API is "
                "https://bedrock-runtime.<region>.amazonaws.com; "
                f"use /gigwork add bedrock --compat (or --native)"
            )
        temperature = entry.get("temperature")
        if temperature is not None:
            try:
                temperature = float(temperature)
            except (TypeError, ValueError):
                raise GigError(
                    f"gigwork.providers.{name}: temperature must be a number; "
                    f"got {temperature!r}"
                ) from None
        cache = entry.get("cache", "auto")
        if cache is True:
            cache = "on"
        elif cache is False:
            cache = "off"
        elif cache != "auto":
            raise GigError(
                f'gigwork.providers.{name}: cache must be true, false, or '
                f'"auto"; got {cache!r}'
            )
        cache_ttl = check_cache_ttl(
            entry.get("cache_ttl", "5m"), f"gigwork.providers.{name}"
        )
        if cache_ttl != "5m" and kind not in ("anthropic_native", "bedrock_native"):
            raise GigError(
                f"gigwork.providers.{name}: cache_ttl is honored by kind "
                f"anthropic_native or bedrock_native only; this row is {kind}"
            )
        workspace_env = entry.get("workspace_env")
        if workspace_env is not None:
            if not isinstance(workspace_env, str) or (
                    workspace_env and not re.fullmatch(r"[A-Z_][A-Z0-9_]*", workspace_env)):
                raise GigError(
                    f"gigwork.providers.{name}: workspace_env is an env/vault slot NAME "
                    f'(ANTHROPIC_WORKSPACE_ID) or "" for no workspace header; got {workspace_env!r}'
                )
        mid_system = entry.get("mid_system")
        if mid_system is not None:
            if not isinstance(mid_system, bool):
                raise GigError(
                    f"gigwork.providers.{name}: mid_system must be true or false; "
                    f"got {mid_system!r}"
                )
            if kind != "anthropic_native":
                raise GigError(
                    f"gigwork.providers.{name}: mid_system is honored by kind "
                    f"anthropic_native only; this row is {kind}"
                )
        knobs = check_brain_knobs(
            entry, where=f"gigwork.providers.{name}", kind=kind, model=model,
            temperature=temperature,
        )
        context_cache = None
        if entry.get("context_cache") not in (None, False):
            if kind != "gemini_native":
                raise GigError(
                    f"gigwork.providers.{name}: context_cache is honored by kind "
                    f"gemini_native only; this row is {kind}"
                )
            from xlii.gemini_cache import settings_from_row
            from xlii.gemini_caps import explicit_cache_problem

            try:
                context_cache = settings_from_row(entry.get("context_cache"))
            except ValueError as e:
                raise GigError(f"gigwork.providers.{name}: {e}") from None
            # a model with no explicit caching would send every request plain
            # under a row that asked for a cache: refused by name instead
            problem = explicit_cache_problem(model) if context_cache is not None else None
            if problem:
                raise GigError(f"gigwork.providers.{name}: {problem}")
        rungs = _row_rungs(entry, name=str(name), kind=kind, model=model,
                           temperature=temperature, base=knobs)
        supports_stream_options = entry.get("supports_stream_options")
        if supports_stream_options is None:
            # Known Kimi/Moonshot endpoints reject stream_options on streaming calls.
            _host = base_url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
            supports_stream_options = _host not in {"api.kimi.com", "api.moonshot.cn", "api.moonshot.ai"}
        elif not isinstance(supports_stream_options, bool):
            raise GigError(
                f"gigwork.providers.{name}: supports_stream_options must be true or false; "
                f"got {supports_stream_options!r}"
            )
        supports_vision = entry.get("supports_vision")
        if supports_vision is not None and not isinstance(supports_vision, bool):
            raise GigError(
                f"gigwork.providers.{name}: supports_vision must be true or false; "
                f"got {supports_vision!r}"
            )
        ctx_window = entry.get("context_window")
        if ctx_window is not None:
            if isinstance(ctx_window, bool) or not isinstance(ctx_window, int) or ctx_window <= 0:
                raise GigError(
                    f"gigwork.providers.{name}: context_window must be a positive integer; "
                    f"got {ctx_window!r}"
                )
        replays_reasoning = entry.get("replays_reasoning_content")
        if replays_reasoning is None:
            _host = base_url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
            replays_reasoning = _host in {"api.kimi.com", "api.moonshot.cn", "api.moonshot.ai", "api.deepseek.com"}
        elif not isinstance(replays_reasoning, bool):
            raise GigError(
                f"gigwork.providers.{name}: replays_reasoning_content must be true or false; "
                f"got {replays_reasoning!r}"
            )
        # Rates are accounting, not wiring: a malformed block leaves the
        # provider usable and unpriced (/gigwork ls shows "unpriced").
        out[str(name)] = GigProvider(
            redact=_redact_flag(name, entry.get("redact", False)),
            name=str(name), kind=kind, base_url=base_url,
            api_key_env=api_key_env, model=model,
            key_optional=bool(entry.get("key_optional", False)),
            temperature=temperature,
            cache=cache,
            pricing=clean_rates(entry.get("pricing")),
            cache_ttl=cache_ttl,
            mid_system=mid_system,
            workspace_env=workspace_env,
            context_cache=context_cache,
            rungs=rungs or None,
            supports_stream_options=supports_stream_options,
            supports_vision=supports_vision,
            context_window=ctx_window,
            replays_reasoning_content=replays_reasoning,
            **knobs,
        )
    return out


def _row_rungs(entry: dict, *, name: str, kind: str, model: str,
               temperature: Optional[float], base: dict) -> dict:
    """A row's ``rungs`` block, each rung's knobs checked against the rung's
    model over the row's own knobs (as a tier row's are). GigError names the
    rung and the knob."""
    from xlii.ladders import parse_rungs

    where = f"gigwork.providers.{name}.rungs"
    try:
        rungs = parse_rungs(entry.get("rungs"), where=where)
    except ValueError as e:
        raise GigError(str(e)) from None
    for rung, spec in rungs.items():
        check_brain_knobs(spec, where=f"{where}.{rung}", kind=kind,
                          model=spec.get("model") or model, temperature=temperature,
                          base=base)
    return rungs


def provider_at_rung(provider: "GigProvider", rung: str) -> "GigProvider":
    """``provider`` as its ladder's ``rung`` (jam-brains J1): the rung's model,
    and its knobs over the row's. The row's own rates are for the row's model:
    a rung on another model bills at ``cfg.pricing[model]`` (or Google's list
    rate), never the row's. A combination the rung's model refuses is a
    GigError naming the provider and the rung — never sent, never dropped."""
    import dataclasses

    from xlii.ladders import RUNGS, provider_ladder

    key = (rung or "").strip().lower()
    if key not in RUNGS:
        raise GigError(f"{provider.name}: {rung!r} is not a rung — the rungs are {', '.join(RUNGS)}")
    r = provider_ladder(provider)[key]
    if r.model == provider.model and not r.knobs:
        return provider
    base = provider_knobs(provider)
    knobs = check_brain_knobs(r.knobs, where=f"{provider.name} rung {key}", kind=provider.kind,
                              model=r.model, temperature=provider.temperature, base=base)
    same_model = r.model == provider.model
    context_cache = provider.context_cache
    if context_cache is not None and not same_model:
        from xlii.gemini_caps import explicit_cache_problem

        if explicit_cache_problem(r.model):
            context_cache = None
    return dataclasses.replace(
        provider, model=r.model, pricing=provider.pricing if same_model else None,
        context_cache=context_cache, **{**base, **knobs},
    )


def check_brain_knobs(
    entry: dict, *, where: str, kind: str, model: str,
    temperature: Optional[float] = None, base: Optional[dict] = None,
) -> dict[str, Any]:
    """The P2b-2 request knobs ``entry`` sets (``thinking``, ``effort``,
    ``thinking_display``, ``max_tokens``), checked for their values, for the
    brain's kind (``KNOB_KINDS``: anthropic_native, gemini_native) and
    against ``model`` in that kind's table (``anthropic_caps`` /
    ``gemini_caps``, google-ecosphere G4) — the row's ``temperature`` with
    them. A refusal is a GigError naming ``where`` and the knob. ``base`` is
    the provider row's own knobs, which a tier row's override (the
    combination is what is checked)."""
    from xlii.brain_knobs import KNOBS, knob_value_problem

    knobs: dict[str, Any] = {}
    for knob in KNOBS:
        if knob not in entry or entry[knob] is None:
            continue
        value = entry[knob]
        problem = knob_value_problem(knob, value)
        if problem:
            raise GigError(f"{where}: {problem}")
        if kind not in KNOB_KINDS and not (kind == "openai_compat" and knob == "max_tokens"):
            raise GigError(
                f"{where}: {knob} is honored by kind {' or '.join(KNOB_KINDS)} only; "
                f"this brain is {kind}"
            )
        knobs[knob] = value
    combined = {**(base or {}), **knobs}
    if kind == "anthropic_native":
        from xlii.anthropic_caps import knob_problem
    elif kind == "gemini_native":
        from xlii.gemini_caps import knob_problem
    elif kind == "openai_native":
        from xlii.openai_caps import knob_problem
    elif kind == "bedrock_native":
        from xlii.bedrock_caps import knob_problem
    else:
        return knobs
    problem = knob_problem(model, temperature=temperature, **combined)
    if problem:
        raise GigError(f"{where}: {problem}")
    return knobs


def provider_knobs(provider: "GigProvider") -> dict[str, Any]:
    """The knobs a provider row set (None-valued ones left out)."""
    return {k: getattr(provider, k) for k in ("thinking", "effort", "thinking_display",
                                              "max_tokens")
            if getattr(provider, k, None) is not None}


CACHE_TTLS = ("5m", "1h")


def check_cache_ttl(raw: Any, where: str) -> str:
    """A valid prompt-cache TTL (``"5m"`` | ``"1h"``) or a GigError naming
    ``where`` and the two accepted values."""
    if isinstance(raw, str) and raw in CACHE_TTLS:
        return raw
    raise GigError(f'{where}: cache_ttl must be "5m" or "1h"; got {raw!r}')


def _consult_gig_name(cfg: Any) -> str:
    """Name of the gigwork provider currently bound as the /consult judge, or ''
    when consult is unset, inline, or not gig-bound. Best-effort: a config with
    no consult profile (e.g. a bare SimpleNamespace in tests) yields ''."""
    fn = getattr(cfg, "consult_profile", None)
    if not callable(fn):
        return ""
    try:
        prof = fn() or {}
    except Exception:
        return ""
    return str(prof.get("gig") or "").strip()


def home_status_suffixes(cfg: Any) -> list[str]:
    """Extra /status lines for the orchestrator larynx when home is foreign.

    Distinct from ``gigwork_status_suffixes`` (a hire) and ``PLAN·gigwork`` (a
    hired planner). xAI home returns [] — byte-identical chrome."""
    if home_is_xai(cfg):
        return []
    name = home_provider_name(cfg)
    try:
        providers = gig_providers(cfg)
    except GigError:
        return [f"  home[{name}]:  [yellow]config error (see /gigwork ls)[/yellow]"]
    p = providers.get(name)
    if p is None:
        return [f"  home[{name}]:  [red]not configured in gigwork.providers[/red]"]
    if p.key_optional:
        key = "[green]no key needed[/green]"
    elif p.key_set:
        key = "[green]key set[/green]"
    else:
        key = f"[red]${p.api_key_env} unset[/red]"
    return [f"  home[{name}]:  {p.model} · {key}"]


def gigwork_status_suffixes(cfg: Any) -> list[str]:
    """Extra /status lines for configured gigwork providers (gig/<name>):
    model, endpoint, and whether the referenced env key is present. Mirrors
    ``harness_status_suffixes`` — the two blocks sit side by side in /status.
    Every gigwork model qualifies as a judge, so the one currently bound to
    /consult is marked here (``· consult judge``) rather than in a row of its
    own — see ``consult_status_line``."""
    lines: list[str] = []
    try:
        providers = gig_providers(cfg)
    except GigError:
        return ["  gigwork:  [yellow]config error in gigwork.providers (see /gigwork ls)[/yellow]"]
    allow = set(gig_allowlist(cfg))
    consult_name = _consult_gig_name(cfg)
    for p in sorted(providers.values(), key=lambda p: p.name):
        if p.key_optional:
            key = "[green]no key needed[/green]"
        elif p.key_set:
            key = "[green]key set[/green]"
        else:
            key = f"[red]${p.api_key_env} unset[/red]"
        judge = " · [cyan]consult judge[/cyan]" if p.name == consult_name else ""
        agent = " · agent-allowed" if p.name in allow else ""
        lines.append(f"  gig/{p.name}:  {p.model} · {p.base_url} · {key}{judge}{agent}")
    return lines


RESERVED_HOME = "xai"


def home_provider_name(cfg: Any, *, raw: bool = False) -> str:
    """Who is home: under one-brain or paranoid the designated provider
    (brain posture F1: a flip does to a running session what ``/home``
    does, without the config write); else ``home.provider`` (``xai`` when
    unset). ``raw`` reads the config alone: for ``/home`` itself, the brain
    test and the doctor, which must see the house as configured."""
    if not raw:
        from xlii.brain_posture import forced_home_name

        name = forced_home_name(cfg)
        if name:
            return name
    block = getattr(cfg, "home", None) or {}
    name = (block.get("provider") if isinstance(block, dict) else None) or RESERVED_HOME
    return str(name).strip() or RESERVED_HOME


def home_is_xai(cfg: Any, *, raw: bool = False) -> bool:
    return home_provider_name(cfg, raw=raw) == RESERVED_HOME


def home_model(cfg: Any, resolved: str = "", *, raw: bool = False) -> str:
    """The model the orchestrator actually runs on. On an xAI home that is
    ``resolved`` (the tier / override / role model the caller already
    worked out); on a foreign home it is the home provider row's ``model``,
    so the HUD chip, ``/status`` and the context cap name the brain that
    answers, not an xAI role model the turn never calls. Under a brain
    posture, the designated provider's (or its pin); ``raw``: as configured."""
    pinned = "" if raw else _posture_pin(cfg)
    if pinned:
        return pinned
    if home_is_xai(cfg, raw=raw):
        return resolved
    try:
        provider = gig_providers(cfg).get(home_provider_name(cfg, raw=raw))
    except GigError:
        return resolved
    return (provider.model if provider is not None and provider.model else "") or resolved


def _posture_pin(cfg: Any) -> str:
    """The one model a forcing designation pins, else ''."""
    from xlii.brain_posture import brain_posture, current

    position = brain_posture()
    d = current(cfg, position) if position != "multi" else None
    return d.model if d is not None else ""


def home_has_media_extra(cfg: Any) -> bool:
    """Orchestrator home exposes ``CAP_MEDIA`` (/imagine, ``generate_image``).

    Foreign larynx backends carry ``GIG_CAPABILITIES`` only; xAI home (absent
    block or ``home.provider=xai``) keeps today's media extras."""
    return home_is_xai(cfg)


def home_workers_mode(cfg: Any) -> str:
    """omit + xAI → pool; omit + foreign → home; explicit wins. While the
    brain posture forces a provider other than xAI, the workers are on it
    too: the pool is xAI's."""
    from xlii.brain_posture import forced_home_name

    name = forced_home_name(cfg)
    if name and name != RESERVED_HOME:
        return "home"
    block = getattr(cfg, "home", None) or {}
    raw = (block.get("workers") if isinstance(block, dict) else None) or ""
    raw = str(raw).strip().lower()
    if raw in {"pool", "home"}:
        return raw
    return "pool" if home_is_xai(cfg) else "home"


def resolve_home_backend(
    cfg: Any, *, clients: Any = None, for_orchestrator: bool = False, rung: str = "",
) -> Optional[ChatBackend]:
    """None means today's Clients.chat path (xAI). A ChatBackend is a foreign
    larynx — either kind, since ``anthropic_native`` streams (anthropic-parity P0).

    ``for_orchestrator`` marks the sitting's own larynx (session boot, a WS
    turn, a home tier row): only that backend takes ``home.cache_ttl``. Home
    workers, the journal, seat and job runs resolve with the provider row's
    ``cache_ttl`` — their passes have no owner gaps to bridge, and a 1h write
    costs 2× input. The value is validated on every call, whatever the home.

    ``rung`` (jam-brains J1) mints the home row at that rung of its ladder;
    an xAI home has no row (the rung is a model id there: ladders.xai_ladder)."""
    from xlii.brain_posture import forced_home_name

    block = getattr(cfg, "home", None) or {}
    home_ttl: Optional[str] = None
    if isinstance(block, dict) and "cache_ttl" in block:
        home_ttl = check_cache_ttl(block["cache_ttl"], "home")
    forced_name = forced_home_name(cfg)
    configured = home_provider_name(cfg, raw=True)
    if forced_name and forced_name != configured:
        home_ttl = None                  # the configured home's cache setting is not another provider's
    if home_is_xai(cfg):
        if home_ttl not in (None, "5m"):
            raise GigError(
                "home: cache_ttl is honored by kind anthropic_native only; "
                "the home brain is xai"
            )
        return None
    name = home_provider_name(cfg)
    backend = (resolve_gig_backend(cfg, name, rung=rung) if rung
               else resolve_gig_backend(cfg, name))
    if forced_name and forced_name != configured:
        # the pick was made under the designated provider's name, and the mark says that name was
        # asked for. What was asked for is the home: a receipt of the run names it (F2, decision 4)
        info = getattr(backend, "posture_forced", None)
        if isinstance(info, dict):
            info["asked"] = configured if configured == RESERVED_HOME else f"gig:{configured}"
    if home_ttl is not None:
        if not hasattr(backend, "cache_ttl"):
            if home_ttl != "5m":
                raise GigError(
                    f"home: cache_ttl is honored by kind anthropic_native only; "
                    f"{home_provider_name(cfg)!r} is not"
                )
        elif for_orchestrator:
            backend.cache_ttl = home_ttl
    return backend                       # picked through the layer once, in resolve_gig_backend


class ForeignHomeBootError(RuntimeError):
    """Foreign home boot refused — message names the fix (home.workers / keys[])."""


def gig_allowlist(cfg: Any) -> list[str]:
    """Providers the ORCHESTRATOR may hire via dispatch (G2). The slash command
    is the human and may hire any configured provider; the model only gets the
    explicit allow list (empty = the agent can hire nothing)."""
    block = getattr(cfg, "gigwork", None) or {}
    defaults = block.get("defaults") if isinstance(block, dict) else None
    allow = defaults.get("allow") if isinstance(defaults, dict) else None
    if not isinstance(allow, list):
        return []
    return [str(a) for a in allow if isinstance(a, str) and a.strip()]


def gigwork_investigate_defaults(cfg: Any) -> tuple[str, str]:
    """``(investigate_gig, investigate_jam)`` from ``gigwork.defaults``.

    Empty strings mean unset. Both set is a config error — callers fail closed
    rather than picking one (G4).
    """
    block = getattr(cfg, "gigwork", None) or {}
    defaults = block.get("defaults") if isinstance(block, dict) else None
    if not isinstance(defaults, dict):
        return "", ""

    def _one(key: str) -> str:
        raw = defaults.get(key)
        return raw.strip() if isinstance(raw, str) else ""

    return _one("investigate_gig"), _one("investigate_jam")


GIG_VAULT_NS = "gig"


_GIG_VAULT_TTL_S = 30.0
_gig_vault_cache: dict[str, Any] = {"at": 0.0, "keys": None}


def _gig_vault_keys() -> dict:
    """The vault's ``gig`` namespace, read at most once per TTL — a panel that
    lists every provider's key state opens the vault once, not once a row."""
    import time

    now = time.monotonic()
    if _gig_vault_cache["keys"] is not None and now - _gig_vault_cache["at"] < _GIG_VAULT_TTL_S:
        return _gig_vault_cache["keys"]
    keys: dict = {}
    try:
        from xlii.vault import Vault

        keys = dict(Vault.unlock(create_if_missing=False).get(GIG_VAULT_NS) or {})
    except Exception:  # noqa: BLE001 — sealed/absent vault falls to env
        keys = {}
    _gig_vault_cache.update(at=now, keys=keys)
    return keys


def forget_gig_vault_cache() -> None:
    """Drop the cached read — a key was just stored or removed."""
    _gig_vault_cache.update(at=0.0, keys=None)


def resolve_gig_key(name: str, api_key_env: str) -> str:
    """A gig provider's key: VAULT first (the keys:// face form's store,
    ns ``gig``, keyed by the provider's api_key_env), environment second —
    an exported var keeps working. '' when neither has it."""
    key = _gig_vault_keys().get(api_key_env)
    if key and str(key).strip():
        return str(key).strip()
    return os.environ.get(api_key_env, "").strip()


# An organization-level Anthropic key (made outside any workspace) is refused
# with a 400 unless each request names the workspace to bill (2026-10-22: a
# key minted at the org level, every turn refused). The variable is the SDK's
# own name for the id (anthropic.lib.credentials); stored like a key.
ANTHROPIC_WORKSPACE_ENV = "ANTHROPIC_WORKSPACE_ID"
ANTHROPIC_WORKSPACE_HEADER = "anthropic-workspace-id"
_NO_WORKSPACE = "not scoped to a workspace"
_BAD_WORKSPACE = "must be a valid workspace ID"


def anthropic_workspace_id(provider: Any = None) -> str:
    """The workspace an organization-level Anthropic key bills: the vault's
    ``gig`` slot first, the environment second (as the key). '' = none — a
    key made inside a workspace needs none. A *provider* row's own
    ``workspace_env`` names another slot, or "" for none."""
    env = getattr(provider, "workspace_env", None) if provider is not None else None
    if env is None:
        env = ANTHROPIC_WORKSPACE_ENV
    return resolve_gig_key("", env) if env else ""


def anthropic_workspace_headers(provider: Any = None) -> dict[str, str]:
    """``{anthropic-workspace-id: <id>}`` when one is set, else {}."""
    ws = anthropic_workspace_id(provider)
    return {ANTHROPIC_WORKSPACE_HEADER: ws} if ws else {}


def anthropic_workspace_fix(detail: str) -> str:
    """The fix for Anthropic's two workspace refusals, '' for any other text."""
    store = f"xlii auth set gig {ANTHROPIC_WORKSPACE_ENV}"
    if _NO_WORKSPACE in detail:
        return (f"this key belongs to the organization, not a workspace — store the "
                f"workspace's ID (wrkspc_…): `{store}`, or use a key made inside a workspace")
    if _BAD_WORKSPACE in detail:
        return (f"{ANTHROPIC_WORKSPACE_ENV} is not a workspace ID this key reaches — "
                f"store the wrkspc_… ID: `{store}`")
    return ""


def resolve_gig_backend(cfg: Any, name: str, *, rung: str = "") -> ChatBackend:
    """The backend for provider ``name``, through the brain posture: the
    layer is asked first (``brain_posture.apply_posture``), and under
    one-brain or paranoid it hands back the designated provider's backend
    at the same rung, so the provider asked for is never minted. Else
    :func:`mint_gig_backend`. Every backend that leaves while the house is
    forced is marked (``posture_forced``). Raises :class:`GigError` (a
    :class:`PostureRefusal` when forced with nothing designated, or when
    the designated provider cannot be minted, whether the pick was moved to
    it or named it itself)."""
    from xlii.brain_posture import apply_posture, forced, lost, mark

    asked = f"gig:{name}"
    picked = apply_posture(cfg, asked, rung=rung)
    if picked is not None:
        return picked
    d = forced(cfg)
    try:
        backend = mint_gig_backend(cfg, name, rung=rung)
    except PostureRefusal:
        raise
    except GigError as e:
        if d is None:
            raise                        # multi-brain: the provider's own sentence, as before the posture
        # a pick that stands under a forced house names the designated provider itself
        # (the home's own pick, a seat on it): it refuses as a moved pick does
        raise lost(d, e) from e
    return mark(backend, d, asked) if d is not None else backend


def mint_gig_backend(cfg: Any, name: str, *, rung: str = "") -> ChatBackend:
    """Mint the backend for provider ``name``, past the brain posture, or
    raise a :class:`GigError` whose message IS the fix (unknown name → list
    what exists; no key → name the variable and both doors). Never falls
    back to the home plane pretending to be the gig. ``rung`` mints it at
    that rung of its ladder (:func:`provider_at_rung`). ``xai`` (reserved)
    is the home plane as a backend: only the posture layer asks for it,
    when xAI is the designated provider. Callers outside the layer use
    :func:`resolve_gig_backend`; the brain test and the doctor call this,
    by name, to see each provider as it is."""
    if name == RESERVED_HOME:
        return _xai_plane_backend(cfg, rung)
    providers = gig_providers(cfg)
    provider = providers.get(name)
    if provider is None:
        known = ", ".join(sorted(providers)) or "(none configured)"
        raise GigError(
            f"unknown gig provider {name!r} — configured: {known}. "
            "Add it under gigwork.providers in ~/.config/xlii/config.json"
        )
    if rung:
        provider = provider_at_rung(provider, rung)
    api_key = resolve_gig_key(name, provider.api_key_env)
    if not api_key:
        if not provider.key_optional:
            raise GigError(
                f"gig provider {name!r}: no key — store "
                f"{provider.api_key_env} on the keys:// pane (vault) or "
                "export it in the environment"
            )
        api_key = "unused"  # local endpoints (Ollama) ignore it; client wants a string
    backend: ChatBackend
    if provider.kind == "gemini_native":
        from xlii.gemini_caps import list_rates
        from xlii.gemini_native import GeminiNativeBackend

        backend = GeminiNativeBackend(
            label=provider.name,
            model=provider.model,
            api_key=api_key,
            base_url=provider.base_url,
            temperature=provider.temperature,
            context_cache=provider.context_cache,
            **provider_knobs(provider),
        )
        # the row's own rates first; else Google's list price for a known
        # model (gemini_caps — an estimate, dated there), never a guess
        rates = provider.pricing or list_rates(provider.model)
        backend.pricing = dict(rates) if rates else None
        backend.redact = provider.redact
        return backend
    if provider.kind == "openai_native":
        from xlii.openai_caps import list_rates as openai_list_rates
        from xlii.openai_native import OpenAINativeBackend

        backend = OpenAINativeBackend(
            label=provider.name,
            model=provider.model,
            api_key=api_key,
            base_url=provider.base_url,
            temperature=provider.temperature,
            **provider_knobs(provider),
        )
        rates = provider.pricing or openai_list_rates(provider.model)
        backend.pricing = dict(rates) if rates else None
        backend.redact = provider.redact
        return backend
    if provider.kind == "bedrock_native":
        from xlii.bedrock_caps import list_rates as bedrock_list_rates
        from xlii.bedrock_native import BedrockNativeBackend

        backend = BedrockNativeBackend(
            label=provider.name,
            model=provider.model,
            api_key=api_key,
            base_url=provider.base_url,
            temperature=provider.temperature,
            cache_marks=provider.cache_effective,
            cache_ttl=provider.cache_ttl,
            **provider_knobs(provider),
        )
        rates = provider.pricing or bedrock_list_rates(provider.model)
        backend.pricing = dict(rates) if rates else None
        backend.redact = provider.redact
        return backend
    if provider.kind == "anthropic_native":
        from xlii.anthropic_native import AnthropicNativeBackend

        backend = AnthropicNativeBackend(
            label=provider.name,
            model=provider.model,
            api_key=api_key,
            base_url=provider.base_url,
            temperature=provider.temperature,
            cache_marks=provider.cache_effective,
            cache_ttl=provider.cache_ttl,
            mid_system=provider.mid_system,
            workspace_id=anthropic_workspace_id(provider),
            **provider_knobs(provider),
        )
    else:
        backend = OpenAICompatBackend(
            label=provider.name,
            model=provider.model,
            api_key=api_key,
            base_url=provider.base_url,
            temperature=provider.temperature,
            cache_marks=provider.cache_effective,
            default_headers=anthropic_workspace_headers(provider) if provider.is_anthropic else None,
            supports_stream_options=provider.supports_stream_options,
            supports_vision=provider.supports_vision,
            context_window=provider.context_window,
            replays_reasoning_content=provider.replays_reasoning_content,
            effort=provider.effort,
            max_tokens=provider.max_tokens,
        )
    backend.pricing = dict(provider.pricing) if provider.pricing else None
    backend.redact = provider.redact                 # paranoid P1: the agent redacts this brain's turns
    return backend


def _xai_plane_backend(cfg: Any, rung: str = "") -> ChatBackend:
    """xAI's plane as a backend, for a pick the posture moves onto a
    designated xAI: the pool's primary key, the model of the rung asked for
    (the xAI ladder), else the chat role's model."""
    from xlii.client import Clients

    # a chat turn needs the chat key alone: `xlii brain designate` accepts and
    # tests an xAI key with no management key (that one is for Collections)
    backend = HomeBackend(Clients.from_config(cfg, require_management=False))
    model = ""
    if rung:
        from xlii.ladders import xai_ladder

        step = xai_ladder(cfg).get(rung)
        model = step.model if step is not None else ""
    backend.model = model or cfg.get_model_for_role("chat")
    return backend


# The two wire forms of a preset whose vendor has a native adapter:
# (kind, base_url). `/gigwork add <preset> --native | --compat` picks one by
# name and writes both fields, over a re-add too; a preset not listed here has
# only the compat form, and `--native` on it is refused by name.
PRESET_FORMS: dict[str, dict[str, tuple[str, str]]] = {
    "anthropic": {
        "native": ("anthropic_native", "https://api.anthropic.com/v1"),
        "compat": ("openai_compat", "https://api.anthropic.com/v1/"),
    },
    "gemini": {
        "native": ("gemini_native", "https://generativelanguage.googleapis.com/v1beta"),
        "compat": ("openai_compat", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    },
    "openai": {
        "native": ("openai_native", "https://api.openai.com/v1"),
        "compat": ("openai_compat", "https://api.openai.com/v1"),
    },
    "bedrock": {
        "native": ("bedrock_native", "https://bedrock-runtime.us-east-1.amazonaws.com"),
        "compat": ("openai_compat", "https://bedrock-mantle.us-east-1.api.aws/v1"),
    },
}


def add_provider_to_config(
    cfg: Any,
    name: str,
    *,
    preset: "str | None" = None,
    base_url: str = "",
    api_key_env: str = "",
    model: str = "",
    pricing: "dict | None" = None,
    form: str = "",
    cache_ttl: str = "",
    workspace_env: Optional[str] = None,
    region: str = "",
) -> GigProvider:
    """Write one provider block into ``cfg.gigwork`` (caller persists via
    ``cfg.save()``). From a preset, explicit fields override its suggestions;
    custom entries must supply all three. Never touches keys — the env var is
    a NAME here, the secret stays in the environment. ``pricing`` sets the
    provider's rates; without it a re-add keeps the rates already there.

    Re-adding over a row that exists keeps that row — its ``kind``, its
    ``base_url`` and every other field (``temperature``, knobs, pricing) — and
    takes only what is passed explicitly, the preset filling just the keys the
    row lacks (google-ecosphere G4 review L6: ``/gigwork add gemini`` over a
    working compat row must not turn it into a native row on the compat
    URL). Only a fresh row takes the preset's kind. To move a row to another
    kind, name the form: ``form="native" | "compat"`` (``--native`` /
    ``--compat``) writes the preset's kind and base URL for that form, re-add
    included (brain-on-the-line H0). ``cache_ttl`` (``--ttl``) sets the row's
    prompt-cache TTL."""
    if str(name).strip().lower() == RESERVED_HOME:
        raise GigError(
            f'"{RESERVED_HOME}" is the reserved home builtin, not a gigwork provider'
        )
    suggested: dict[str, Any] = {}
    if preset is not None:
        p = GIG_PRESETS.get(preset)
        if p is None:
            known = ", ".join(sorted(GIG_PRESETS))
            raise GigError(f"unknown preset {preset!r} — presets: {known}")
        suggested = {
            k: p[k]
            for k in (
                "kind", "base_url", "api_key_env", "model",
                "supports_stream_options", "replays_reasoning_content",
            )
            if k in p
        }
        if p.get("key_optional"):
            suggested["key_optional"] = True

    block = dict(getattr(cfg, "gigwork", None) or {})
    providers = dict(block.get("providers") or {})
    prior = providers.get(name)
    if isinstance(prior, dict):
        entry = dict(prior)
        for k, v in suggested.items():
            entry.setdefault(k, v)
    else:
        entry = dict(suggested)
    if form:
        forms = PRESET_FORMS.get(preset or "", {})
        if form not in ("native", "compat"):
            raise GigError(f'form must be "native" or "compat"; got {form!r}')
        if form not in forms:
            if form == "compat" and preset is not None:
                forms = {"compat": ("openai_compat", entry.get("base_url", ""))}
            else:
                raise GigError(
                    f"--{form}: preset {preset or name!r} has no {form} form "
                    f"(native adapters: {', '.join(sorted(PRESET_FORMS))})"
                )
        entry["kind"], form_url = forms[form]
        if form_url:
            entry["base_url"] = form_url
    if base_url:
        entry["base_url"] = base_url
    elif region:
        from xlii.bedrock_caps import is_valid_region, mantle_base_url, runtime_base_url

        reg = region.strip().lower()
        if not is_valid_region(reg):
            raise GigError(
                f"gigwork.providers.{name}: invalid AWS region {region!r} "
                "(expected e.g. us-east-1, us-west-2, eu-west-1)"
            )
        eff_kind = entry.get("kind", "openai_compat")
        if eff_kind == "bedrock_native":
            entry["base_url"] = runtime_base_url(reg)
        elif preset == "bedrock" or "bedrock-" in str(entry.get("base_url") or "").lower():
            entry["base_url"] = mantle_base_url(reg)
        else:
            raise GigError(
                f"gigwork.providers.{name}: --region is for Amazon Bedrock rows only"
            )
    if api_key_env:
        entry["api_key_env"] = api_key_env
    if model:
        entry["model"] = model
    if cache_ttl:
        entry["cache_ttl"] = check_cache_ttl(cache_ttl, f"gigwork.providers.{name}")
    if workspace_env is not None:
        entry["workspace_env"] = workspace_env
    entry.setdefault("kind", "openai_compat")
    if pricing:
        entry["pricing"] = dict(pricing)
    providers[name] = entry
    block["providers"] = providers
    block.setdefault("defaults", {"allow": []})
    cfg.gigwork = block
    # Validate the whole map through the one parser so a bad add is refused
    # with the same message a bad hand-edit would get.
    return gig_providers(cfg)[name]


def remove_provider_from_config(cfg: Any, name: str) -> bool:
    """Drop one provider block (caller persists). True if it existed."""
    block = dict(getattr(cfg, "gigwork", None) or {})
    providers = dict(block.get("providers") or {})
    existed = name in providers
    providers.pop(name, None)
    block["providers"] = providers
    allow = (block.get("defaults") or {}).get("allow")
    if isinstance(allow, list) and name in allow:
        block["defaults"] = {**block["defaults"], "allow": [a for a in allow if a != name]}
    cfg.gigwork = block
    return existed


def set_provider_allowed(cfg: Any, name: str, allowed: bool) -> "list[str]":
    """Toggle ``name`` on ``gigwork.defaults.allow`` — what the ORCHESTRATOR
    may hire via ``dispatch_subagent(gig=)`` (caller persists). The provider
    must be configured: an allow entry for a ghost would surface as a broken
    dispatch later instead of a typo now. Returns the new allow list."""
    providers = gig_providers(cfg)
    if name not in providers:
        known = ", ".join(sorted(providers)) or "(none configured)"
        raise GigError(f"unknown gig provider {name!r} — configured: {known}")
    block = dict(getattr(cfg, "gigwork", None) or {})
    defaults = dict(block.get("defaults") or {})
    raw = defaults.get("allow")
    allow = [a for a in raw if isinstance(a, str) and a.strip()] if isinstance(raw, list) else []
    if allowed and name not in allow:
        allow.append(name)
    elif not allowed:
        allow = [a for a in allow if a != name]
    defaults["allow"] = allow
    block["defaults"] = defaults
    cfg.gigwork = block
    return allow
