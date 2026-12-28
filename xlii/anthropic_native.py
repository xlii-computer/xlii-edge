"""Anthropic Messages API backend — the one file that speaks Anthropic.

Translates the agent loop's OpenAI-shaped chat-completions request to the
Messages API through the official ``anthropic`` SDK and adapts the answer back,
so the turn loop, WorkerAgent and ``/plan --with`` read it like any other
brain. Two shapes come back:

* ``create(stream=False)`` — one OpenAI-shaped response object (workers).
* ``create(stream=True)`` — an iterator of OpenAI-shaped stream chunks, the
  exact shape ``Agent._stream_orchestrator_iteration`` reads: text deltas as
  ``delta.content``, tool_use blocks and their ``input_json_delta`` fragments
  as indexed ``delta.tool_calls``, thinking as ``delta.reasoning_content``, a
  ``finish_reason`` chunk, then a final usage chunk with empty ``choices``
  (anthropic-parity P0 — this is what lets ``home.provider`` and plan turns run
  on Anthropic).

Usage maps onto the OpenAI fields the ledger reads: ``prompt_tokens`` is the
whole prompt (Anthropic's ``input_tokens`` is the uncached remainder only, so
cache reads and writes are added back) and
``prompt_tokens_details.cached_tokens`` is ``cache_read_input_tokens``.

Nothing is dropped silently: a ``refusal`` stop, a ``pause_turn``, a tool call
cut off by ``max_tokens``, an ``error`` event mid-stream, a stream that ends
without ``message_stop``, a response block type the loop cannot carry and a
request content part with no Messages API form each raise :class:`GigError`
naming what happened (OpenAI ``image_url`` parts map to image blocks); a
text answer cut off by ``max_tokens`` keeps its text, and the finish chunk
(or the response's choice) carries ``cut_off``, a ``(cut off: …)`` note the
loop shows the owner — never part of the reply the model reads back.

Thinking blocks (on by default on the current models) cannot ride the loop's
OpenAI-shaped history, so the assistant content of each tool-calling response
is kept in the thread's replay store (``chat_backend.ThinkingReplay``, passed
as ``thinking_replay=``; the backend's own store when none is) and replayed
verbatim — thinking, signature and all. On a model with the mid-conversation
channel every kept round goes back with its thinking, so the whole history
stays byte-stable; elsewhere the turn in flight and the open tool round do, as
the API requires (P0). A round is replayed only while the request prefix
ahead of it — system, tools and every earlier message, thinking and cache
marks aside — is the one that produced it (``prefix_digest``): a history edit
(compaction, ``/forget``, a trimmed front, an image placeholder) sends the
rounds after it plain rather than send stale thinking — the open round
included, or an enforced account would 400 on every later turn. A request
on another brain (model, base URL) drops the store: thinking is bound to the
model that wrote it (anthropic-parity P2b-2).

Request knobs (P2b-2), from the provider row or a tier row and checked against
the one per-model table (``anthropic_caps``) before sending: ``thinking``
(adaptive is sent explicitly wherever the model has it — Opus 4.8 runs without
thinking when the field is omitted), ``effort`` (``output_config.effort``,
unsent unless set), ``thinking_display``, ``max_tokens`` and the row's
``temperature`` (sent only to a model that takes sampling; refused by name on
one that does not). A combination the model refuses is a GigError naming the
knob, never a 400 and never a silent drop. Forced ``tool_choice`` is never
sent: ``required`` and a named tool become ``auto`` plus a short instruction
naming the tool(s) — ``any`` / ``tool`` are a 400 on Fable 5.1, Mythos 5.1 and
Opus 5.5.

Prompt caching (anthropic-parity P1). The turn loop names the system prompt's
frozen RAIL (``system_rail=``, a prefix of the system message); the adapter
sends it as its own block with a breakpoint and the rest — the TAIL: mode
directive, budget note, attached docs, writable domain — as an unmarked block
after it, so a tail change between turns still reads tools + rail from cache.
Breakpoints, the four allowed, in render order: the last tool and the rail at
the provider's ``cache_ttl`` (``5m`` | ``1h``), the last human message at 5m
(at 1h on a face talk thread whose row is 1h: ``TurnMessage.history_ttl``),
and inside a tool loop the newest tool_result at 5m — a 1h entry never
follows a 5m one, as the API requires. A prefix
shorter than the model's minimum (512 tokens on Opus 5 / Fable 5.x, up to 4096
on older models) is not cached at all: no error, ``cache_creation`` stays 0.
Usage carries the cache writes per TTL (``xlii_cache_writes``) so the cost
code bills them at the write rate.

The mid-conversation channel (anthropic-parity P2b-1). On a model that takes
``role: "system"`` messages (``chat_backend.model_takes_mid_system``, or the
row's ``mid_system``), and when the turn loop names the turn tails
(``system_tails=``), the system blocks carry the rail ONLY and each tail
update (the sections that changed, rendered by the agent) rides as a system
message right after the human message that opened its turn (after that
message's run of user turns): the history ahead of it stays one stable cached
prefix, and an update never moves once sent — earlier ones stay in place,
append-only, so a thinking block's prefix is never edited. The message mark
sits on the newest human message, the end of the history BEFORE the update.
Without the bit, or without ``system_tails``, P1's layout stands.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from typing import Any, Iterator, NoReturn, Optional

from xlii.anthropic_caps import knob_problem, thinking_param
from xlii.chat_backend import (
    ANTHROPIC_WORKSPACE_HEADER,
    CAP_MID_SYSTEM,
    GIG_CAPABILITIES,
    ChatBackend,
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    ThinkingReplay,
    anthropic_workspace_fix,
    model_takes_mid_system,
)
from xlii.failure_class import looks_like_quota

# Non-streaming stays under the SDK's ten-minute guard (it refuses a
# non-streaming max_tokens it estimates past that, see nonstreaming_cap); a
# stream has no such limit, and thinking tokens count against the cap, so
# turns get more room. 16,000 non-streamed is the skill's guidance.
_DEFAULT_MAX_TOKENS = 16000
_DEFAULT_STREAM_MAX_TOKENS = 32000
_MAX_RETRIES = 2  # the SDK default, explicit: the agent loop never retries a call
_CACHE_EPHEMERAL = {"type": "ephemeral"}
_MAX_BREAKPOINTS = 4  # the Messages API's cap on cache_control marks per request
# Per-image caps, base64-encoded (vision docs, "Request limits": 10 MB on the
# Claude API directly, 5 MB on Amazon Bedrock and Google Cloud). Decimal
# megabytes: refusing a hair early is the safe side of an undocumented unit.
# Any base_url that is not api.anthropic.com (a proxy, another platform) gets
# the smaller cap.
_IMAGE_CAP_CLAUDE_API = 10_000_000
_IMAGE_CAP_OTHER = 5_000_000
_CLAUDE_API_HOST = "api.anthropic.com"

_FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "refusal": "content_filter",
}


class AnthropicNativeBackend(ChatBackend):
    """Gig brain that speaks Anthropic's native Messages API."""

    capabilities = GIG_CAPABILITIES
    takes_system_rail = True
    takes_thinking_replay = True  # the turn loop passes its thread's ThinkingReplay

    def allows_tool(self, name: str) -> bool:
        """web_search and code_execute run on Anthropic's own server tools
        (``xlii.anthropic_server_tools``, anthropic-parity P3); x_search has no
        Anthropic counterpart and stays off the schema."""
        if name in ("web_search", "code_execute"):
            return True
        return super().allows_tool(name)

    def __init__(
        self,
        *,
        label: str,
        model: str,
        api_key: str,
        base_url: str,
        temperature: Optional[float] = None,
        cache_marks: bool = True,
        cache_ttl: str = "5m",
        mid_system: Optional[bool] = None,
        thinking: Optional[str] = None,
        effort: Optional[str] = None,
        thinking_display: Optional[str] = None,
        max_tokens: Optional[int] = None,
        workspace_id: str = "",
        http_client: Any = None,
    ) -> None:
        self.label = label
        self.model = model
        self._api_key = api_key
        # sent as anthropic-workspace-id: an organization-level key is refused
        # without it ('' = a key made inside a workspace, no header)
        self.workspace_id = workspace_id
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.cache_marks = cache_marks
        self.cache_ttl = cache_ttl  # validated on the provider row (chat_backend)
        self.mid_system = mid_system  # the row's override; None = the model list
        # P2b-2 knobs (provider row, overridden by a tier row): checked
        # against the model again before every request (anthropic_caps).
        self.thinking = thinking
        self.effort = effort
        self.thinking_display = thinking_display
        self.max_tokens = max_tokens
        self.last_effort: Optional[str] = None  # what the last request sent (ledger)
        host = self.base_url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        self.image_cap = _IMAGE_CAP_CLAUDE_API if host == _CLAUDE_API_HOST else _IMAGE_CAP_OTHER
        # Tests pass an httpx2 client over a MockTransport; None = SDK default.
        self.http_client = http_client
        self._client: Any = None
        # The store a caller with no thread of its own uses (workers, jobs).
        self._replay = ThinkingReplay()

    def takes_mid_system(self, model: Optional[str] = None) -> bool:
        """``CAP_MID_SYSTEM`` for ``model`` (default: the row's): the row's
        ``mid_system`` when set; else off for a base URL that is not
        api.anthropic.com (Microsoft Foundry has no mid-conversation system
        messages and Bedrock only through InvokeModel passthrough —
        platform-availability.md); else the one model list."""
        if self.mid_system is not None:
            return bool(self.mid_system)
        if self.image_cap != _IMAGE_CAP_CLAUDE_API:  # the host is not api.anthropic.com
            return False
        return model_takes_mid_system(model or self.model)

    def model_capabilities(self, model: Optional[str] = None) -> frozenset:
        """The capability set for one model: the gig set, plus
        ``CAP_MID_SYSTEM`` where the model takes it."""
        if self.takes_mid_system(model):
            return self.capabilities | {CAP_MID_SYSTEM}
        return self.capabilities

    def sees_images(self) -> Optional[bool]:
        """Claude models read images (the Messages API image block); the
        adapter maps OpenAI ``image_url`` parts onto it."""
        return True

    def context_window(self, model: str = "") -> Optional[int]:
        from xlii.session_meter import context_window as meter_window

        return meter_window(model or self.model)

    def nonstreaming_cap(self, model: str = "") -> Optional[int]:
        return nonstreaming_cap(model or self.model)

    # ------------------------------------------------------------------ client

    @property
    def client(self) -> Any:
        """The SDK client, built on first use with this provider's key and URL."""
        if self._client is None:
            import anthropic

            kwargs: dict[str, Any] = {
                "api_key": self._api_key,
                "base_url": sdk_base_url(self.base_url),
                "max_retries": _MAX_RETRIES,
            }
            if self.http_client is not None:
                kwargs["http_client"] = self.http_client
            ambient = env_header_names()
            headers: dict[str, Any] = {}
            if ambient:
                headers = _ambient_override(anthropic, kwargs, ambient)
            if self.workspace_id:
                # the configured workspace wins over ANTHROPIC_CUSTOM_HEADERS,
                # as the key does — under whatever spelling the variable used
                for name in [n for n in headers if n.lower() == ANTHROPIC_WORKSPACE_HEADER]:
                    headers[name] = self.workspace_id
                headers[ANTHROPIC_WORKSPACE_HEADER] = self.workspace_id
            if headers:
                kwargs["default_headers"] = headers
            client = anthropic.Anthropic(**kwargs)
            if ambient:
                _verify_no_ambient(client, headers, ambient)
            self._client = client
        return self._client

    # ------------------------------------------------------------------ create

    def create(self, **kwargs: Any) -> Any:
        from xlii.power import assert_live

        assert_live(what="anthropic messages")
        stream = bool(kwargs.pop("stream", False))
        store = kwargs.pop("thinking_replay", None)
        store = store if isinstance(store, ThinkingReplay) else self._replay
        payload = self._payload(kwargs, stream=stream, store=store)
        digest = prefix_digest(payload)
        if stream:
            return self._open_stream(payload, store, digest)
        try:
            message = self.client.messages.create(**payload)
        except Exception as e:  # noqa: BLE001 — mapped by type, re-raised otherwise
            self._raise_mapped(e, payload["model"])
        body = message.to_dict() if hasattr(message, "to_dict") else dict(message)
        _remember(store, body.get("content") or [], digest)
        return anthropic_response_to_openai(
            body, label=self.label, max_tokens=payload["max_tokens"], cache_ttl=self.cache_ttl
        )

    def _max_tokens(self, asked: Any, *, stream: bool, model: str = "") -> int:
        """The caller's ``max_tokens``, else the knob, else the default
        (32,000 streamed, 16,000 not — never past the SDK's non-streaming
        guard for the model). A knob over that guard on a non-streamed call
        (a worker pass) is refused by name, never clamped."""
        if asked is not None:
            return int(asked)
        if stream:
            return int(self.max_tokens or _DEFAULT_STREAM_MAX_TOKENS)
        cap = nonstreaming_cap(model or self.model)
        if self.max_tokens is None:
            return min(_DEFAULT_MAX_TOKENS, cap)
        if self.max_tokens > cap:
            raise GigError(
                f"anthropic_native {self.label}/{model or self.model}: max_tokens: "
                f"{self.max_tokens} is over the SDK's non-streaming limit of {cap:,} "
                "for a non-streamed pass (a worker) — lower max_tokens on the row "
                "or the tier; not sent"
            )
        return int(self.max_tokens)

    def _payload(
        self, kwargs: dict[str, Any], *, stream: bool, store: Optional[ThinkingReplay] = None,
    ) -> dict[str, Any]:
        # xAI cache headers and stream_options are home-plane plumbing; the
        # caller's temperature is dropped (the row's is the knob, checked
        # against the model below; else the model's default).
        kwargs.pop("extra_headers", None)
        kwargs.pop("stream_options", None)
        kwargs.pop("temperature", None)
        kwargs.pop("thinking_replay", None)

        model = kwargs.pop("model", None) or self.model
        messages = kwargs.pop("messages", None) or []
        tools = kwargs.pop("tools", None)
        tool_choice = kwargs.pop("tool_choice", None)
        max_tokens = self._max_tokens(kwargs.pop("max_tokens", None), stream=stream, model=model)
        system_rail = kwargs.pop("system_rail", None)
        system_tails = kwargs.pop("system_tails", None)
        if not self.takes_mid_system(model):
            system_tails = None  # P1's layout: the tail folds into the system blocks

        # P2b-2: the knobs against the one table, before anything is built.
        problem = knob_problem(
            model, thinking=self.thinking, effort=self.effort,
            thinking_display=self.thinking_display, max_tokens=max_tokens,
            temperature=self.temperature,
        )
        if problem:
            raise GigError(f"anthropic_native {self.label}/{model}: {problem} — not sent")

        store = store if store is not None else self._replay
        store.bind((model, self.base_url))     # another brain: its thinking is not ours
        replayed: list[tuple[dict[str, Any], list[dict[str, Any]], Optional[str], bool]] = []
        system, anthropic_messages = openai_messages_to_anthropic(
            messages, cache_marks=self.cache_marks, replay=store,
            system_rail=system_rail, cache_ttl=self.cache_ttl, image_cap=self.image_cap,
            system_tails=system_tails, cross_turn=self.takes_mid_system(model),
            replayed=replayed,
        )
        anthropic_tools = openai_tools_to_anthropic(
            tools, cache_marks=self.cache_marks, cache_ttl=self.cache_ttl
        )
        check_replayed(system, anthropic_tools, anthropic_messages, replayed)

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": anthropic_messages,
        }
        if system is not None:
            payload["system"] = system
        if anthropic_tools:
            payload["tools"] = anthropic_tools
            if tool_choice is not None:
                choice, instruction = tool_choice_to_anthropic(tool_choice, anthropic_tools)
                payload["tool_choice"] = choice
                if instruction:
                    _append_instruction(anthropic_messages, instruction)
        thinking = thinking_param(model, self.thinking, self.thinking_display,
                                  temperature=self.temperature)
        if thinking is not None:
            payload["thinking"] = thinking
        self.last_effort = self.effort or None
        if self.effort:
            payload["output_config"] = {"effort": self.effort}
        if self.temperature is not None:
            # The SDK (1.x) takes no sampling keywords; the API still honours
            # them on the models that accept sampling (the check above
            # refused the rest), so the row's pin rides the request body.
            payload["extra_body"] = {"temperature": self.temperature}
        check_breakpoints(payload, label=self.label)
        return payload

    # ------------------------------------------------------------------ stream

    def _open_stream(
        self, payload: dict[str, Any], store: ThinkingReplay, digest: str,
    ) -> Iterator[SimpleNamespace]:
        """Open the SSE stream now (an HTTP error raises here, at the call),
        then hand back the chunk iterator."""
        manager = self.client.messages.stream(**payload)
        try:
            sdk_stream = manager.__enter__()
        except Exception as e:  # noqa: BLE001 — mapped by type, re-raised otherwise
            self._raise_mapped(e, payload["model"])
        return self._chunks(manager, sdk_stream, payload, store, digest)

    def _chunks(
        self, manager: Any, sdk_stream: Any, payload: dict[str, Any],
        store: ThinkingReplay, digest: str,
    ) -> Iterator[SimpleNamespace]:
        model = payload["model"]
        tool_index: dict[int, int] = {}  # content-block index -> tool_calls index
        args_sent: dict[int, bool] = {}
        stopped = False
        try:
            try:
                for event in sdk_stream:
                    etype = getattr(event, "type", "")
                    if etype == "content_block_start":
                        block = event.content_block
                        _require_known_block(getattr(block, "type", ""), self.label, model)
                        if getattr(block, "type", "") == "tool_use":
                            idx = len(tool_index)
                            tool_index[event.index] = idx
                            args_sent[event.index] = False
                            yield _tool_chunk(idx, id=block.id, name=block.name, arguments="")
                    elif etype == "content_block_delta":
                        delta = event.delta
                        dtype = getattr(delta, "type", "")
                        if dtype == "text_delta" and delta.text:
                            yield _delta_chunk(content=delta.text)
                        elif dtype == "input_json_delta" and event.index in tool_index:
                            if delta.partial_json:
                                args_sent[event.index] = True
                                yield _tool_chunk(
                                    tool_index[event.index], arguments=delta.partial_json
                                )
                        elif dtype == "thinking_delta" and delta.thinking:
                            yield _delta_chunk(reasoning_content=delta.thinking)
                    elif etype == "content_block_stop":
                        if event.index in tool_index and not args_sent[event.index]:
                            # a tool with no arguments streams no fragments
                            args_sent[event.index] = True
                            yield _tool_chunk(tool_index[event.index], arguments="{}")
                    elif etype == "message_stop":
                        stopped = True
                snapshot = sdk_stream.current_message_snapshot if stopped else None
            except Exception as e:  # noqa: BLE001 — mapped by type, re-raised otherwise
                self._raise_mapped(e, model)
            if snapshot is None:
                raise GigError(
                    f"anthropic_native {self.label}/{model}: the stream ended "
                    "before message_stop — the reply is incomplete"
                )
            body = snapshot.to_dict()
            content = body.get("content") or []
            finish, note = _finish(
                body.get("stop_reason"),
                body.get("stop_details"),
                has_tool_use=bool(tool_index),
                label=self.label,
                model=model,
                max_tokens=payload["max_tokens"],
            )
            _remember(store, content, digest)
            yield _delta_chunk(finish_reason=finish, cut_off=note or None)
            yield SimpleNamespace(
                choices=[], usage=usage_to_openai(body.get("usage") or {}, cache_ttl=self.cache_ttl)
            )
        finally:
            manager.__exit__(None, None, None)

    # ------------------------------------------------------------------ errors

    def _raise_mapped(self, e: Exception, model: str) -> NoReturn:
        """Raise ``e`` as its GigError, or unchanged when it is not the SDK's."""
        mapped = self._gig_error(e, model)
        if mapped is e:
            raise e
        raise mapped from e

    def _gig_error(self, e: Exception, model: str) -> Exception:
        """The SDK's typed errors, most specific first, as one dry GigError.
        Anything that is not an SDK or parse error passes through unchanged."""
        import anthropic

        where = f"anthropic_native {self.label}/{model}"
        if isinstance(e, anthropic.APIStatusError):
            kind, detail = _error_parts(e)
            status = getattr(e, "status_code", None)
            rid = getattr(e, "request_id", None)
            rid_note = f" (request {rid})" if rid else ""
            tail = ""
            if isinstance(e, anthropic.AuthenticationError):
                lead = "the key was refused (401)"
            elif isinstance(e, anthropic.PermissionDeniedError):
                lead = "the key lacks permission (403)"
            elif isinstance(e, anthropic.NotFoundError):
                lead = f"model or endpoint not found (404) — model {model!r}"
            elif isinstance(e, anthropic.RateLimitError):
                lead = f"rate limited (429) after {_MAX_RETRIES} retries"
            elif isinstance(e, anthropic.RequestTooLargeError):
                lead = "request too large (413)"
            elif isinstance(e, anthropic.BadRequestError):
                lead = "request refused (400)"
                if "role 'system'" in detail or 'role "system"' in detail:
                    detail += (" — this model takes no mid-conversation system "
                               "message; set mid_system: false on the provider row")
                elif fix := anthropic_workspace_fix(detail):
                    tail = f" — {fix}"  # after the cut: the refusal's own text is long
            elif isinstance(e, anthropic.OverloadedError):
                lead = f"API overloaded (529) after {_MAX_RETRIES} retries"
            elif isinstance(e, anthropic.InternalServerError):
                lead = f"server error ({status}) after {_MAX_RETRIES} retries"
            elif status == 200:
                lead = "error event mid-stream"
            else:
                lead = f"HTTP {status}"
            text = f"{kind}: {detail}" if kind else detail
            message = f"{where}: {lead} — {text[:400]}{tail}{rid_note}"
            # Typed for the failure vocabulary (xlii.failure_class): the same
            # message, plus the class and the wait the response headers asked for.
            if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
                return GigAuth(message, retry_after=_retry_after(e))
            if isinstance(e, anthropic.RateLimitError):
                if looks_like_quota(text, kind):
                    return GigQuota(message, retry_after=_retry_after(e))
                return GigThrottled(message, retry_after=_retry_after(e))
            # A spent prepaid balance is a 400, not a 429 ("Your credit balance
            # is too low…"): quota, so a durable seat step waits and the router
            # cools the lane, instead of a hard failure with no class.
            if isinstance(e, anthropic.BadRequestError) and looks_like_quota(text, kind):
                return GigQuota(message, retry_after=_retry_after(e))
            return GigError(message)
        if isinstance(e, anthropic.APITimeoutError):
            return GigError(f"{where}: timed out after {_MAX_RETRIES} retries")
        if isinstance(e, anthropic.APIConnectionError):
            return GigError(f"{where}: network error — {e}")
        if isinstance(e, anthropic.APIError):
            return GigError(f"{where}: {e}"[:500])
        if isinstance(e, ValueError):
            text = str(e)
            if text.startswith("Unable to parse tool parameter JSON"):
                # the SDK's tool-argument parser could not read the model's JSON
                return GigError(f"{where}: unreadable tool arguments — {text[:300]}")
            # any other ValueError is the SDK refusing the call before sending
            # it (e.g. a non-streaming max_tokens past its ten-minute guard)
            return GigError(f"{where}: the SDK refused the call — {text[:300]}")
        return e


_AMBIENT_ENV = "ANTHROPIC_CUSTOM_HEADERS"


def _ambient_override(anthropic: Any, kwargs: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """``default_headers`` that keep every header ANTHROPIC_CUSTOM_HEADERS
    names off the wire with the env's value.

    The SDK folds that variable into its custom-header layer, which is
    merged LAST — over the key, the API version and every header the SDK
    sets itself — on every client, ``with_options()`` and ``copy()``
    included, since each re-runs ``__init__``. Explicit ``default_headers``
    win over the env layer there, so each named header gets what the SDK
    itself would have sent: read from a probe client (same key and URL) with
    its custom layer emptied. A header the SDK does not send is the SDK's
    public ``omit`` sentinel. An environment variable never replaces the
    configured key or the API version."""
    probe = anthropic.Anthropic(**{k: v for k, v in kwargs.items() if k != "http_client"})
    if not hasattr(probe, "_custom_headers"):
        raise GigError(
            f"anthropic_native: {_AMBIENT_ENV} is set and this anthropic SDK hides "
            "its header layers — refusing to build a client the variable could "
            "rewrite; unset it"
        )
    probe._custom_headers = {}
    own = {str(k).lower(): v for k, v in probe.default_headers.items()
           if isinstance(v, str)}
    probe.close()
    return {name: own.get(name.lower(), anthropic.omit) for name in names}


def _verify_no_ambient(client: Any, override: dict[str, Any], names: list[str]) -> None:
    """Refuse — before any request — a client whose headers still carry an
    env value for a named header (an SDK whose merge order changed)."""
    sent = {str(k).lower(): v for k, v in client.default_headers.items()}
    for name in names:
        want = override[name]
        got = sent.get(name.lower())
        ok = got == want if isinstance(want, str) else not isinstance(got, str)
        if not ok:
            raise GigError(
                f"anthropic_native: {_AMBIENT_ENV} sets {name!r} and the SDK "
                "would send the environment's value instead of the configured "
                "one — refused; unset the variable"
            )


def env_header_names() -> list[str]:
    """Header names ANTHROPIC_CUSTOM_HEADERS sets, parsed the way the SDK
    parses it (one ``Name: value`` per line)."""
    import os

    raw = os.environ.get("ANTHROPIC_CUSTOM_HEADERS")
    if raw is None:
        return []
    names: list[str] = []
    for line in raw.split("\n"):
        colon = line.find(":")
        if colon < 0:
            continue
        name = line[:colon].strip()
        if name and name not in names:
            names.append(name)
    return names


def sdk_base_url(base_url: str) -> str:
    """Config URLs carry the API version (``https://api.anthropic.com/v1``);
    the SDK adds ``/v1/messages`` itself, so a trailing ``/v1`` is dropped."""
    url = (base_url or "").rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    return url or "https://api.anthropic.com"


def _retry_after(e: Any) -> Optional[float]:
    """The wait an SDK status error's response headers asked for (None = none)."""
    from xlii.failure_class import retry_after

    return retry_after(getattr(getattr(e, "response", None), "headers", None))


def _error_parts(e: Any) -> tuple[str, str]:
    """(error type, message) from an SDK status error's body — the HTTP body
    ``{"type": "error", "error": {...}}`` or an SSE ``error`` event's data."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        kind = str(err.get("type") or "")
        msg = str(err.get("message") or "")
        if kind == "error":
            kind = ""
        if msg:
            return kind, msg
    return "", str(getattr(e, "message", "") or e)


_GUARD_SECONDS = 600      # the SDK's non-streaming guard: ten minutes …
_GUARD_HOUR_TOKENS = 128_000  # … at 128K tokens an hour (_calculate_nonstreaming_timeout)


def nonstreaming_cap(model: str) -> int:
    """The largest ``max_tokens`` the installed SDK sends without streaming
    for ``model``: its ten-minute estimate (128K tokens an hour → 21,333),
    or the per-model limit it lists (8,192 on Opus 4.0 / 4.1), whichever is
    lower. Pinned against the SDK's own check by test."""
    cap = int(_GUARD_HOUR_TOKENS * _GUARD_SECONDS / 3600)
    try:
        from anthropic._constants import MODEL_NONSTREAMING_TOKENS
    except ImportError:  # pragma: no cover - an SDK that moved it
        return cap
    per_model = MODEL_NONSTREAMING_TOKENS.get(str(model or ""))
    return min(cap, int(per_model)) if per_model else cap


def _delta_chunk(
    *,
    content: Optional[str] = None,
    reasoning_content: Optional[str] = None,
    finish_reason: Optional[str] = None,
    cut_off: Optional[str] = None,
) -> SimpleNamespace:
    delta = SimpleNamespace(
        role="assistant",
        content=content,
        reasoning_content=reasoning_content,
        tool_calls=None,
    )
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=finish_reason)
    if cut_off:
        choice.cut_off = cut_off   # the owner's note; never the model's words
    return SimpleNamespace(choices=[choice], usage=None)


def _tool_chunk(
    index: int, *, id: Optional[str] = None, name: Optional[str] = None, arguments: str = ""
) -> SimpleNamespace:
    call = SimpleNamespace(
        index=index,
        id=id,
        type="function" if id else None,
        function=SimpleNamespace(name=name, arguments=arguments),
    )
    delta = SimpleNamespace(
        role="assistant", content=None, reasoning_content=None, tool_calls=[call]
    )
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=None)
    return SimpleNamespace(choices=[choice], usage=None)


def _finish(
    stop_reason: Any,
    stop_details: Any,
    *,
    has_tool_use: bool,
    label: str,
    model: str,
    max_tokens: int,
) -> tuple[str, str]:
    """``(finish_reason, note)`` for a stop reason, or raise GigError for the
    stops the loop cannot carry. ``note`` names a cut-off for the owner (the
    loop shows it; it never joins the reply the model reads back)."""
    where = f"anthropic_native {label}/{model}"
    reason = str(stop_reason or "")
    if reason == "refusal":
        details = stop_details if isinstance(stop_details, dict) else {}
        category = details.get("category")
        explanation = details.get("explanation")
        bits = ["stop_reason refusal"]
        if category:
            bits.append(f"category {category}")
        note = f": {explanation}" if explanation else ""
        raise GigError(f"{where}: the model refused ({', '.join(bits)}){note}")
    if reason == "pause_turn":
        raise GigError(
            f"{where}: stop_reason pause_turn — a server-tool pause this adapter "
            "does not resume"
        )
    if reason in ("max_tokens", "model_context_window_exceeded"):
        if has_tool_use:
            raise GigError(
                f"{where}: stop_reason {reason} cut a tool call short "
                f"(max_tokens {max_tokens}) — not run"
            )
        limit = f"max_tokens {max_tokens}" if reason == "max_tokens" else "context window"
        return _FINISH[reason], f"(cut off: {limit} reached)"
    if reason in _FINISH:
        return _FINISH[reason], ""
    raise GigError(f"{where}: unknown stop_reason {reason!r} — the reply may be incomplete")


def usage_to_openai(usage_raw: Any, *, cache_ttl: str = "5m") -> SimpleNamespace:
    """Anthropic usage → the OpenAI usage shape ``CallStats.absorb_usage`` reads.

    ``input_tokens`` is the uncached remainder only; the prompt was
    ``input + cache_read + cache_creation`` tokens, of which ``cache_read``
    were served from cache — the OpenAI convention (cached ⊂ prompt) the cost
    and ledger code already use. The raw Anthropic counts ride along.

    ``xlii_cache_writes`` splits ``cache_creation`` by TTL for billing: from
    the API's ``cache_creation`` breakdown when present, the remainder at
    ``cache_ttl`` (the rail's TTL — the larger write price, never an
    under-count)."""
    u = usage_raw if isinstance(usage_raw, dict) else {}

    def _n(key: str) -> int:
        try:
            return int(u.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    fresh = _n("input_tokens")
    read = _n("cache_read_input_tokens")
    written = _n("cache_creation_input_tokens")
    out = _n("output_tokens")
    prompt = fresh + read + written
    writes: dict[str, int] = {}
    if written:
        detail = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}

        def _d(key: str) -> int:
            try:
                return max(0, int(detail.get(key) or 0))
            except (TypeError, ValueError):
                return 0

        m5 = min(_d("ephemeral_5m_input_tokens"), written)
        h1 = min(_d("ephemeral_1h_input_tokens"), written - m5)
        rest = written - m5 - h1
        for ttl, n in (("5m", m5), ("1h", h1)):
            if n:
                writes[ttl] = n
        if rest:
            writes[cache_ttl] = writes.get(cache_ttl, 0) + rest
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=out,
        total_tokens=prompt + out,
        prompt_tokens_details=SimpleNamespace(cached_tokens=read),
        input_tokens=fresh,
        output_tokens=out,
        cache_read_input_tokens=read,
        cache_creation_input_tokens=written,
        xlii_cache_writes=writes,
    )


def _replayable_blocks(content: list[Any]) -> list[dict[str, Any]]:
    """Request-shaped copies of a response's blocks, or [] when there is
    nothing to replay (no thinking, no tool call, or a block type this adapter
    does not echo)."""
    out: list[dict[str, Any]] = []
    has_thinking = has_tool = False
    for raw in content:
        block = raw if isinstance(raw, dict) else getattr(raw, "to_dict", lambda: {})()
        btype = block.get("type")
        if btype == "thinking":
            has_thinking = True
            out.append({
                "type": "thinking",
                "thinking": block.get("thinking") or "",
                "signature": block.get("signature") or "",
            })
        elif btype == "redacted_thinking":
            has_thinking = True
            out.append({"type": "redacted_thinking", "data": block.get("data") or ""})
        elif btype == "text":
            if block.get("text"):
                out.append({"type": "text", "text": block["text"]})
        elif btype == "tool_use":
            has_tool = True
            out.append({
                "type": "tool_use",
                "id": block.get("id") or "",
                "name": block.get("name") or "",
                "input": block.get("input") if isinstance(block.get("input"), dict) else {},
            })
        else:
            return []
    return out if has_thinking and has_tool else []


def _remember(store: ThinkingReplay, content: list[Any], digest: str) -> None:
    """Keep a tool-calling response's blocks when it carries thinking, keyed
    by its tool_use ids, with the digest of the request prefix that produced
    them, so a later request can send them back unchanged."""
    blocks = _replayable_blocks(content)
    if not blocks:
        return
    key = tuple(b["id"] for b in blocks if b["type"] == "tool_use")
    store.put(key, blocks, digest)


_PREFIX_DROP = frozenset({"thinking", "redacted_thinking"})


def _canon(value: Any) -> Any:
    """``value`` as the history check sees it: cache marks off (moving one is
    not an edit), thinking blocks out (earlier thinking is not part of a
    block's prefix — only the messages are)."""
    if isinstance(value, list):
        return [_canon(v) for v in value
                if not (isinstance(v, dict) and v.get("type") in _PREFIX_DROP)]
    if isinstance(value, dict):
        return {k: _canon(v) for k, v in value.items() if k != "cache_control"}
    return value


def _feed(h: Any, tag: bytes, value: Any) -> None:
    h.update(tag)
    h.update(json.dumps(_canon(value), sort_keys=True, ensure_ascii=False,
                        separators=(",", ":")).encode("utf-8"))


def _digest_start(system: Any, tools: Any) -> Any:
    h = hashlib.sha256()
    _feed(h, b"S", system)
    _feed(h, b"T", tools or [])
    return h


def prefix_digest(payload: dict[str, Any]) -> str:
    """The digest of a request's prefix — ``system``, ``tools`` and every
    message, thinking blocks and cache marks aside — which a thinking block
    written by this request's response is bound to."""
    h = _digest_start(payload.get("system"), payload.get("tools"))
    for m in payload.get("messages") or []:
        _feed(h, b"M", m)
    return h.hexdigest()


def check_replayed(
    system: Any,
    tools: Any,
    messages: list[dict[str, Any]],
    replayed: list[tuple[dict[str, Any], list[dict[str, Any]], Optional[str], bool]],
) -> None:
    """Send plain every replayed round whose prefix is no longer the one that
    produced it (preserved thinking: an edit before a block invalidates it;
    the rounds after the edit fail the same check, so the fallback runs from
    the edit onward). The open round too: sending its thinking after an edit
    is a 400 on every later turn where the history check is enforced (Opus
    5.5, Fable / Mythos 5.1), a stuck thread; stripping it is the skill's
    recovery. A round kept with no digest is not checked."""
    if not replayed:
        return
    rounds = {id(rec[0]): rec for rec in replayed}
    h = _digest_start(system, tools)
    for m in messages:
        rec = rounds.get(id(m))
        if rec is not None:
            _msg, plain, digest, _is_open = rec
            if digest is not None and h.hexdigest() != digest:
                m["content"] = plain
        _feed(h, b"M", m)


def cache_mark(ttl: str = "5m") -> dict[str, Any]:
    """A ``cache_control`` mark: the bare ephemeral form for 5m (the API
    default, and P0's bytes), ``ttl`` spelled out for 1h."""
    if ttl == "1h":
        return {"type": "ephemeral", "ttl": "1h"}
    return dict(_CACHE_EPHEMERAL)


def check_breakpoints(payload: dict[str, Any], *, label: str = "anthropic") -> None:
    """Refuse — by name, before sending — a request the API would 400 on its
    cache marks: more than four, or a 1h entry after a 5m one (render order
    tools → system → messages; longer TTLs must come first)."""
    marks: list[str] = []

    def _scan(blocks: Any) -> None:
        if not isinstance(blocks, list):
            return
        for b in blocks:
            if isinstance(b, dict) and isinstance(b.get("cache_control"), dict):
                marks.append(str(b["cache_control"].get("ttl") or "5m"))

    _scan(payload.get("tools"))
    _scan(payload.get("system"))
    for m in payload.get("messages") or []:
        if isinstance(m, dict):
            _scan(m.get("content"))
    where = f"anthropic_native {label}/{payload.get('model')}"
    if len(marks) > _MAX_BREAKPOINTS:
        raise GigError(
            f"{where}: {len(marks)} cache_control breakpoints — the API allows "
            f"{_MAX_BREAKPOINTS}; not sent"
        )
    if "5m" in marks and "1h" in marks[marks.index("5m"):]:
        raise GigError(
            f"{where}: a 1h cache breakpoint follows a 5m one — the API requires "
            "longer TTLs first; not sent"
        )


def openai_tools_to_anthropic(
    tools: Any, *, cache_marks: bool = False, cache_ttl: str = "5m"
) -> list[dict[str, Any]]:
    """OpenAI ``tools`` list → Anthropic tool definitions."""
    if not tools:
        return []
    out: list[dict[str, Any]] = []
    for entry in tools:
        if not isinstance(entry, dict):
            continue
        fn = entry.get("function") if entry.get("type") == "function" else entry
        if not isinstance(fn, dict):
            continue
        name = fn.get("name")
        if not name:
            continue
        tool: dict[str, Any] = {
            "name": name,
            "description": fn.get("description") or "",
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        }
        out.append(tool)
    if cache_marks and out:
        out[-1] = {**out[-1], "cache_control": cache_mark(cache_ttl)}
    return out


# The response blocks the loop can carry (thinking rides the replay store).
_KNOWN_BLOCKS = frozenset({"text", "tool_use", "thinking", "redacted_thinking"})


def _require_known_block(btype: str, label: str, model: str) -> None:
    """A response block type this adapter has no mapping for (``server_tool_use``,
    a server tool's result, …) is refused by name — never dropped."""
    if btype not in _KNOWN_BLOCKS:
        raise GigError(
            f"anthropic_native {label}/{model}: response carried a {btype!r} content "
            "block, which the loop cannot carry — refused, not dropped"
        )


def _image_block(part: dict[str, Any], *, image_cap: int = _IMAGE_CAP_CLAUDE_API) -> dict[str, Any]:
    """An OpenAI ``image_url`` part → an Anthropic image block: a data URL
    becomes a ``base64`` source with its media type, an http(s) URL a ``url``
    source. Anything else raises — an image is never silently lost."""
    spec = part.get("image_url")
    url = spec.get("url") if isinstance(spec, dict) else spec
    url = url if isinstance(url, str) else ""
    if url.startswith("data:"):
        header, sep, data = url[len("data:"):].partition(",")
        media_type, _, encoding = header.partition(";")
        if sep and encoding == "base64" and media_type.startswith("image/") and data:
            if len(data) > image_cap:
                where = ("the Claude API" if image_cap == _IMAGE_CAP_CLAUDE_API
                         else "this endpoint (not api.anthropic.com)")
                raise GigError(
                    f"anthropic_native: image is {len(data):,} bytes base64-encoded — "
                    f"over {where}'s {image_cap:,}-byte cap per image (10 MB on the "
                    "Claude API, 5 MB on Bedrock, Google Cloud and other endpoints); "
                    "not sent"
                )
            return {
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": data},
            }
        raise GigError(
            f"anthropic_native: image data URL is not base64 image data "
            f"({header[:60]!r}) — not sent"
        )
    if url.startswith(("https://", "http://")):
        return {"type": "image", "source": {"type": "url", "url": url}}
    raise GigError(f"anthropic_native: image URL {url[:60]!r} has no Messages API form — not sent")


def _text_block(text: str, *, cache: bool = False) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "text", "text": text}
    if cache:
        block["cache_control"] = _CACHE_EPHEMERAL
    return block


def _openai_content_to_blocks(
    content: Any, *, cache: bool = False, image_cap: int = _IMAGE_CAP_CLAUDE_API,
) -> list[dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        return [_text_block(content, cache=cache)] if content else []
    if isinstance(content, list):
        blocks: list[dict[str, Any]] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                text = part.get("text", "")
                if text:
                    blocks.append(
                        _text_block(
                            text,
                            cache=part.get("cache_control") is not None,
                        )
                    )
            elif isinstance(part, dict) and part.get("type") == "image_url":
                block = _image_block(part, image_cap=image_cap)
                if part.get("cache_control") is not None:
                    block["cache_control"] = _CACHE_EPHEMERAL
                blocks.append(block)
            elif isinstance(part, dict) and "text" in part:
                text = part.get("text", "")
                if text:
                    use_cache = part.get("cache_control") is not None
                    blocks.append(_text_block(text, cache=use_cache))
            else:
                kind = part.get("type") if isinstance(part, dict) else type(part).__name__
                raise GigError(
                    f"anthropic_native: content part {kind!r} has no Messages API "
                    "mapping — not sent"
                )
        if cache and blocks:
            blocks[-1] = {**blocks[-1], "cache_control": _CACHE_EPHEMERAL}
        return blocks
    return [_text_block(str(content), cache=cache)]


def openai_messages_to_anthropic(
    messages: list[Any],
    *,
    cache_marks: bool = False,
    replay: Optional[dict[tuple[str, ...], list[dict[str, Any]]]] = None,
    system_rail: Optional[str] = None,
    cache_ttl: str = "5m",
    image_cap: int = _IMAGE_CAP_CLAUDE_API,
    system_tails: Optional[dict[str, Any]] = None,
    cross_turn: bool = False,
    replayed: Optional[list] = None,
) -> tuple[Any, list[dict[str, Any]]]:
    """Split OpenAI-shaped ``messages`` into Anthropic ``system`` + ``messages``.

    ``replay`` (a ``ThinkingReplay``, or a plain map of tool_use ids to
    blocks) holds responses' original blocks. An assistant tool-call message
    whose ids match is sent as those blocks, thinking included, when it
    belongs to the turn in flight (after the last user message), is the OPEN
    tool round — the last assistant message, when it carries tool calls,
    whatever user text follows its results (a ``/btw`` note, the next turn
    after a cancel at a tool boundary or the iteration cap) — or, with
    ``cross_turn`` (a model with the mid-conversation channel, P2b-2), is any
    kept round. Otherwise the round goes back plain. Each replayed round is
    listed in ``replayed`` as ``(message, plain blocks, digest, is open)``
    for :func:`check_replayed`, which sends it plain when its prefix moved.

    ``system_rail`` names the frozen prefix of the first system message: with
    cache marks on, that message goes out as the rail block (marked at
    ``cache_ttl``) and the tail block (unmarked, dropped when blank). A rail
    that is not a prefix, or none, keeps P0's form: the mark on the last
    system block.

    ``system_tails`` (P2b-1, a model with ``CAP_MID_SYSTEM``) is
    ``{"tail": the full tail, "sent": {index of a turn's opening human
    message: the update sent after it}}``; ``tail`` must equal the system
    message's tail. The rail block is then the whole system, and each update
    is a ``role: "system"`` message placed after its anchor's run of user
    turns (after a user message, followed by an assistant turn or last —
    never ``messages[0]``, the API's rules). Two updates that land on one
    spot are joined in order (the older one was never followed by an
    answer). A tail that does not match, or an update with no anchor to
    follow, falls back to the P1 layout — never a partial edit."""
    system_blocks: list[dict[str, Any]] = []
    rail_marked = False
    anthropic_messages: list[dict[str, Any]] = []
    pending_tool_results: list[dict[str, Any]] = []
    tails: Optional[dict[int, str]] = None
    named_tail: Optional[str] = None
    if isinstance(system_tails, dict) and cache_marks and system_rail:
        tails = {int(k): str(v) for k, v in (system_tails.get("sent") or {}).items() if v}
        named_tail = str(system_tails.get("tail") or "")
    fold_tail: Optional[str] = None  # the P1 tail block's text, kept for a fallback
    anchors: list[tuple[dict[str, Any], str]] = []  # (converted human message, update)

    last_user_idx = -1
    last_assistant_idx = -1
    for i, m in enumerate(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            last_user_idx = i
        elif isinstance(m, dict) and m.get("role") == "assistant":
            last_assistant_idx = i

    def _flush_tool_results() -> None:
        nonlocal pending_tool_results
        if not pending_tool_results:
            return
        anthropic_messages.append(
            {"role": "user", "content": list(pending_tool_results)}
        )
        pending_tool_results = []

    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "system":
            content = msg.get("content")
            if (
                cache_marks and not system_blocks and system_rail
                and isinstance(content, str) and content.startswith(system_rail)
            ):
                system_blocks.append(
                    {"type": "text", "text": system_rail, "cache_control": cache_mark(cache_ttl)}
                )
                tail = content[len(system_rail):]
                if tails is not None and named_tail != tail:
                    tails = None  # the named tail is not this prompt's: P1
                if tails is not None:
                    fold_tail = tail
                elif tail.strip():
                    system_blocks.append({"type": "text", "text": tail})
                rail_marked = True
                continue
            system_blocks.extend(_openai_content_to_blocks(content, image_cap=image_cap))
            continue

        if role == "tool":
            result: dict[str, Any] = {
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id", ""),
                "content": str(msg.get("content", "")),
            }
            # chat_backend.ToolResultMessage: the loop's refusals, a raising
            # handler, a failed worker or gig — an attribute, never a key, so
            # the OpenAI-shaped paths send what they always sent (P2b-1).
            if getattr(msg, "is_error", False):
                result["is_error"] = True
            pending_tool_results.append(result)
            continue

        _flush_tool_results()

        if role == "user":
            cache = cache_marks and i == last_user_idx
            blocks = _openai_content_to_blocks(
                msg.get("content"), cache=cache, image_cap=image_cap
            )
            # chat_backend.TurnMessage.history_ttl: a talk thread's history at
            # the row's 1h, only when tools and rail are 1h too (order valid)
            if (cache and blocks and cache_ttl == "1h" and "cache_control" in blocks[-1]
                    and getattr(msg, "history_ttl", None) == "1h"):
                blocks[-1] = {**blocks[-1], "cache_control": cache_mark("1h")}
            if blocks:
                anthropic_messages.append({"role": "user", "content": blocks})
                if tails is not None and i in tails:
                    anchors.append((anthropic_messages[-1], tails[i]))
            continue

        if role == "assistant":
            calls = [tc for tc in msg.get("tool_calls") or [] if isinstance(tc, dict)]
            is_open = i == last_assistant_idx
            kept: Optional[tuple[list[dict[str, Any]], Optional[str]]] = None
            if replay is not None and calls and (cross_turn or i > last_user_idx or is_open):
                kept = _kept_round(replay, tuple(str(tc.get("id", "")) for tc in calls))
            blocks: list[dict[str, Any]] = []
            blocks.extend(_openai_content_to_blocks(msg.get("content"), image_cap=image_cap))
            for tc in calls:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                try:
                    inputs = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError:
                    inputs = {}
                if not isinstance(inputs, dict):
                    inputs = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.get("id", ""),
                        "name": fn.get("name", ""),
                        "input": inputs,
                    }
                )
            if kept is not None:
                out = {"role": "assistant", "content": [dict(b) for b in kept[0]]}
                anthropic_messages.append(out)
                if replayed is not None:
                    replayed.append((out, blocks, kept[1], is_open))
            elif blocks:
                anthropic_messages.append({"role": "assistant", "content": blocks})
            continue

    _flush_tool_results()

    system: Any = None
    if system_blocks:
        if cache_marks:
            if not rail_marked:
                system_blocks[-1] = {
                    **system_blocks[-1],
                    "cache_control": cache_mark(cache_ttl),
                }
            system = system_blocks
        elif len(system_blocks) == 1:
            system = system_blocks[0]["text"]
        else:
            system = system_blocks

    while anthropic_messages and anthropic_messages[0].get("role") != "user":
        anthropic_messages.pop(0)

    # The fourth breakpoint: inside a tool loop the newest message is a
    # tool_result turn (role user, but not the human message the third mark
    # sits on). A 5m mark on its last block lets iteration N read iteration
    # N-1's whole prefix instead of re-buying every earlier tool round.
    # tool_result blocks take cache_control (prompt-caching.md, API reference).
    if cache_marks and anthropic_messages:
        last = anthropic_messages[-1]
        content = last.get("content")
        if (
            last.get("role") == "user" and isinstance(content, list) and content
            and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
            and "cache_control" not in content[-1]
        ):
            content[-1] = {**content[-1], "cache_control": cache_mark("5m")}

    if tails is not None and fold_tail is not None:  # fold_tail: the rail split ran
        _place_tails(anthropic_messages, anchors, system, fold_tail, len(tails))
    return system, anthropic_messages


def _kept_round(
    replay: Any, key: tuple[str, ...]
) -> Optional[tuple[list[dict[str, Any]], Optional[str]]]:
    """``(blocks, digest)`` kept for one round, or None. A plain map (no
    digest) is never checked against the prefix."""
    if isinstance(replay, ThinkingReplay):
        return replay.get(key)
    blocks = replay.get(key) if isinstance(replay, dict) else None
    return (blocks, None) if blocks else None


def tail_message(text: str) -> dict[str, Any]:
    """One tail update as a mid-conversation system message (text only, as
    the API requires; it takes no cache mark — the mark sits before it)."""
    return {"role": "system", "content": text}


def _place_tails(
    messages: list[dict[str, Any]],
    anchors: list[tuple[dict[str, Any], str]],
    system: Any,
    fold_tail: str,
    named: int,
) -> None:
    """Insert each update after its anchor's run of user turns, in place.
    When any of the ``named`` updates has no anchor to follow, insert none
    and fold the current tail back into ``system`` (P1's layout): the model
    must see every update or none."""
    where = {id(m): k for k, m in enumerate(messages)}
    spots: dict[int, list[str]] = {}
    placed = 0
    for anchor, text in anchors:
        k = where.get(id(anchor))
        if k is None:
            continue
        while k + 1 < len(messages) and messages[k + 1].get("role") == "user":
            k += 1
        spots.setdefault(k + 1, []).append(text)  # anchors run oldest first
        placed += 1
    if placed < named:
        if fold_tail.strip() and isinstance(system, list):
            system.append({"type": "text", "text": fold_tail})
        return
    for k in sorted(spots, reverse=True):
        messages.insert(k, tail_message("\n\n".join(spots[k])))


def tool_choice_to_anthropic(
    tool_choice: Any, tools: list[dict[str, Any]]
) -> tuple[dict[str, Any], Optional[str]]:
    """``(tool_choice, instruction)``. Forced tool choice (``any`` / ``tool``)
    is never sent — a 400 on Fable 5.1, Mythos 5.1 and Opus 5.5 — so
    ``required`` and a named tool become ``auto`` plus a short instruction
    naming the tool(s), appended to the request's last user message (the
    skill's migration: auto, and say in the prompt which tool to call).
    ``auto`` and ``none`` map as they are."""
    if tool_choice == "none":
        return {"type": "none"}, None
    if tool_choice == "required":
        names = [str(t.get("name")) for t in tools if t.get("name")]
        if len(names) == 1:
            return {"type": "auto"}, f"Answer this with a call to the {names[0]} tool."
        listed = ", ".join(names) if len(names) <= 12 else "the tools provided"
        return {"type": "auto"}, f"Answer this with a tool call (one of: {listed})."
    if isinstance(tool_choice, dict):
        fn = tool_choice.get("function") or {}
        name = fn.get("name") or tool_choice.get("name")
        if name:
            return {"type": "auto"}, f"Answer this with a call to the {name} tool."
    return {"type": "auto"}, None


def _append_instruction(messages: list[dict[str, Any]], text: str) -> None:
    """A text block at the end of the last user message (after its cache
    mark, so the cached prefix is untouched)."""
    for m in reversed(messages):
        if m.get("role") == "user" and isinstance(m.get("content"), list):
            m["content"].append({"type": "text", "text": text})
            return


def anthropic_response_to_openai(
    resp: dict[str, Any], *, label: str = "anthropic", max_tokens: int = _DEFAULT_MAX_TOKENS,
    cache_ttl: str = "5m",
) -> SimpleNamespace:
    """Anthropic Messages response → OpenAI chat-completions shape.

    A ``stop_reason`` the loop cannot carry raises :class:`GigError` (see
    :func:`_finish`); an absent one (a hand-built body) reads as ``end_turn``."""
    content_parts: list[str] = []
    tool_calls: list[SimpleNamespace] = []
    for block in resp.get("content") or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        _require_known_block(str(btype), label, str(resp.get("model") or "?"))
        if btype == "text":
            content_parts.append(block.get("text", ""))
        elif btype == "tool_use":
            tool_calls.append(
                SimpleNamespace(
                    id=block.get("id", ""),
                    type="function",
                    function=SimpleNamespace(
                        name=block.get("name", ""),
                        arguments=json.dumps(block.get("input") or {}),
                    ),
                )
            )

    finish, note = _finish(
        resp.get("stop_reason") or "end_turn",
        resp.get("stop_details"),
        has_tool_use=bool(tool_calls),
        label=label,
        model=str(resp.get("model") or "?"),
        max_tokens=max_tokens,
    )

    message = SimpleNamespace(
        role="assistant",
        content="".join(content_parts) if content_parts else None,
        tool_calls=tool_calls or None,
    )
    choice = SimpleNamespace(index=0, message=message, finish_reason=finish)
    if note:
        choice.cut_off = note
    return SimpleNamespace(
        choices=[choice],
        usage=usage_to_openai(resp.get("usage") or {}, cache_ttl=cache_ttl),
    )
