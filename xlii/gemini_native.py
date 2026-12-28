"""Gemini API backend — the one file that speaks Google's native Gemini API
(google-ecosphere G4).

Translates the agent loop's OpenAI-shaped chat-completions request to
``generateContent`` / ``streamGenerateContent`` (``v1beta``) over plain
``httpx`` — no Google SDK — and adapts the answer back, so the turn loop,
WorkerAgent, the journal and ``/plan --with`` read it like any other brain:

* ``create(stream=False)`` — one OpenAI-shaped response object (workers).
* ``create(stream=True)`` — an iterator of OpenAI-shaped chunks, the shape
  ``Agent._stream_orchestrator_iteration`` reads: text as ``delta.content``,
  each function call whole as an indexed ``delta.tool_calls`` entry, thought
  summaries as ``delta.reasoning_content`` (only when ``thinking_display`` is
  ``summarized``), a ``finish_reason`` chunk, then a usage chunk with empty
  ``choices``.

The request. System messages → ``systemInstruction``; user → ``role: user``
(OpenAI ``image_url`` data URLs → ``inlineData``); assistant → ``role:
model`` with its text and ``functionCall`` parts; tool results →
``functionResponse`` parts (``{"output": …}``, or ``{"error": …}`` for a
:class:`~xlii.chat_backend.ToolResultMessage` that reports one) in a ``user``
turn — consecutive turns of one role merged, so a parallel round's answers
travel together. Tools → one ``functionDeclarations`` list with each schema as
``parametersJsonSchema`` (full JSON Schema, no OpenAPI subset to squeeze into);
``tool_choice`` → ``toolConfig.functionCallingConfig`` (``none`` → NONE,
``required`` → ANY, a named tool → ANY with ``allowedFunctionNames``).

Thought signatures. A thinking model returns ``thoughtSignature`` on parts of
its answer, and a tool round must go back with them (the Gemini 3 models
refuse a current-turn function call without one). The loop's history cannot
carry them, so every tool-calling answer that carries a signature is kept in
the thread's replay store (``chat_backend.ThinkingReplay``, passed as
``thinking_replay=``; the backend's own store when none is) keyed by its tool
call ids, and the assistant message with those ids goes back as the parts
Google sent, verbatim — only when every kept call has the history's name AND
arguments (Google may reuse an id across rounds; a round that does not match
is rebuilt). Signatures are bound to the model that wrote them: a
request on another brain (model, base URL) drops the store. A round with no
kept parts on a model that requires signatures gets Google's documented skip
value on its first call (``gemini_caps.SKIP_SIGNATURE``). Thought TEXT is
never shown unless ``thinking_display`` is ``summarized`` — only then is
``includeThoughts`` asked for, and any thought part that arrives otherwise is
dropped from what the owner sees (it stays in the kept round).

Tool call ids: Google's ``functionCall.id`` when it sends one, else
``xlii_call_<hex>``; a made-up id never goes back on the wire.

The rail and a face talk thread (antigravity A1, talk_thread.py). The backend
takes the frozen rail (``takes_system_rail``), so a face talk seat on a Gemini
brain keeps one append-only thread for the sitting and its thread's thinking
replay store. Gemini has one ``systemInstruction`` and no mid-conversation
system message, so on a talk thread's turn (``system_tails`` marked
``thread``, whose ambient — bearings, recall, the desk note — changes every
turn) the ``systemInstruction`` is the rail alone and each turn's tail update
(the sections that changed, rendered by the agent under ``[TURN CONTEXT]``)
rides as a text part right after the human message that opened its turn, in
that user turn, where it stays: the request is then one stable prefix —
rail, tools, the history — that Google's prefix cache reads on the next turn,
and every kept tool round goes back with its signatures as it came. A tail
that is not the system message's, or an update with no human message to
follow, folds the whole system message back into ``systemInstruction`` (the
model sees every update or none). Every other request — the REPL, a one-shot,
a worker — sends the system message whole, as before.

Explicit context caching (opt-in, the row's ``context_cache``;
xlii/gemini_cache.py): a stable prefix over the threshold is held as a
``cachedContents`` entry and named by each request that starts with it; any
cache error sends the plain request once. The storage of a cache rides the
usage of the first call on that brain that completes after it was made —
normally the call that made it (``xlii_cache_storage_token_hours``,
``gemini_cache.claim_storage``). ``cache_notice`` is what the last request's
cache step did that the owner should see (made, refused, failed), which the
turn loop shows as a note; ``cache_note`` is what it did, quiet steps too.

Knobs, from the provider row or a tier row and checked against the one table
(``gemini_caps``) before every request: ``thinking`` (``off`` →
``thinkingBudget: 0`` where the model may stop thinking; ``adaptive`` →
dynamic on a budget model), ``effort`` (a budget on 2.5, ``thinkingLevel`` on
3.x), ``thinking_display`` (``includeThoughts``), ``max_tokens``
(``maxOutputTokens``) and the row's ``temperature``. The caller's temperature
is dropped, as on every gig. A combination the model refuses is a GigError
naming the knob, never a 400.

Usage → the OpenAI fields the ledger reads: ``prompt_tokens`` =
``promptTokenCount`` (+ ``toolUsePromptTokenCount``), ``cached_tokens`` =
``cachedContentTokenCount`` (a share of the prompt, as on every path),
``completion_tokens`` = ``candidatesTokenCount`` + ``thoughtsTokenCount``
(thinking bills as output), and ``xlii_thoughts_tokens`` the thinking share,
which the ledger records as ``thoughts``.

Nothing is dropped silently: a safety / recitation / blocked stop, a blocked
prompt, a malformed function call, a function call cut off by the token cap,
a stream that ends without a ``finishReason``, a response part the loop
cannot carry (``executableCode``, ``inlineData``, …) and a request part with
no Gemini form each raise GigError naming what happened; a text answer cut
off by ``maxOutputTokens`` keeps its text and the finish carries ``cut_off``.

Errors: 401/403 and a 400 whose reason is ``API_KEY_INVALID`` → GigAuth; 429
→ GigQuota only on a per-day quota id or words naming a daily or billing
limit, else GigThrottled (retry later fails safe), with Google's
``RetryInfo`` delay as ``retry_after``; a 500/502/503/504 answer and a
connect-phase failure are retried twice, then a GigError — a read timeout or
a dropped connection is never retried (the request may have been billed; a
paid request is sent once, #866). A broken body after a 200 is a GigError
too. The key is sent only as the ``x-goog-api-key`` header — never in the URL
— and is scrubbed (every 8-character piece of it and of its base64, any
case, ``xlii.key_scrub``) from every message. No redirect is followed.

The host. The provider row's ``base_url`` (``https://generativelanguage.
googleapis.com/v1beta``; ``http`` only to a loopback host). ``XLII_GEMINI_BASE``
— the gemini-sandbox card's override, pinned by ``tests/conftest.py`` to a
dead port — replaces the origin when, and only when, it names a loopback host.

The house DARK meter refuses before anything is built (``power.assert_live``).
"""

from __future__ import annotations

import copy
import json
import os
import re
import time
import urllib.parse
import uuid
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Optional

from xlii.chat_backend import (
    GIG_CAPABILITIES,
    ChatBackend,
    GigAuth,
    GigError,
    GigQuota,
    GigRetryable,
    GigThrottled,
    ThinkingReplay,
)
from xlii.gemini_caps import (
    SKIP_SIGNATURE,
    knob_problem,
    model_caps,
    thinking_config,
)

DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta"
BASE_OVERRIDE_VAR = "XLII_GEMINI_BASE"
KEY_HEADER = "x-goog-api-key"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
_RETRY_STATUSES = frozenset({500, 502, 503, 504})
_MAX_RETRIES = 2
_ERROR_SHOWN = 400
# Google's per-request payload cap (inline data included): 20 MB.
_IMAGE_CAP = 20_000_000
_SYNTH_PREFIX = "xlii_call_"
# A 429 whose words name a daily or billing limit (quota spent, not a rate).
_SPENT_WORDS = re.compile(
    r"per[ _-]?day|daily|billing (?:limit|account|is not enabled|not enabled)|"
    r"insufficient[ _](?:quota|funds|balance)|credit balance|prepay", re.I)
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

_REFUSED_STOPS = {
    "SAFETY": "safety filter",
    "RECITATION": "recitation filter",
    "BLOCKLIST": "blocklist",
    "PROHIBITED_CONTENT": "prohibited content",
    "SPII": "sensitive personal information",
    "IMAGE_SAFETY": "image safety filter",
    "LANGUAGE": "unsupported language",
}
_TOOL_STOPS = frozenset({"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL",
                         "TOO_MANY_TOOL_CALLS"})
# Response part fields the loop cannot carry: refused by name, never dropped.
_FOREIGN_PARTS = ("executableCode", "codeExecutionResult", "inlineData", "fileData",
                  "functionResponse")


def _transport_errors() -> tuple[tuple[type, ...], tuple[type, ...], tuple[type, ...]]:
    """(connect-phase, timeout, transport) error classes of httpx and httpx2 —
    a test (or a future dependency) may hand either client in. Connect-phase
    failures (``ConnectError``, ``ConnectTimeout``, ``PoolTimeout``) mean the
    request never reached Google; any other transport failure may come after
    it did."""
    connect: list[type] = []
    timeouts: list[type] = []
    transport: list[type] = []
    for name in ("httpx", "httpx2"):
        try:
            mod = __import__(name)
        except ImportError:  # pragma: no cover - httpx2 rides the anthropic SDK
            continue
        connect += [mod.ConnectError, mod.ConnectTimeout, mod.PoolTimeout]
        timeouts.append(mod.TimeoutException)
        transport.append(mod.TransportError)
    return tuple(connect), tuple(timeouts), tuple(transport)


def api_base(base_url: str) -> str:
    """The base requests go to: the row's ``base_url`` (``https``, or
    ``http`` to a loopback host), with a loopback ``XLII_GEMINI_BASE``
    replacing its origin. Raises GigError for a base the key must not
    travel to."""
    raw = (base_url or DEFAULT_BASE).strip().rstrip("/")
    u = urllib.parse.urlsplit(raw)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.query or u.fragment:
        raise GigError(f"gemini_native: base_url {raw[:80]!r} is not a plain http(s) URL — not sent")
    if u.scheme == "http" and u.hostname not in _LOOPBACK_HOSTS:
        raise GigError(
            f"gemini_native: base_url {raw[:80]!r} is plain http to a remote host — "
            "the key would travel in the clear; use https — not sent"
        )
    path = u.path.rstrip("/")
    override = os.environ.get(BASE_OVERRIDE_VAR, "").strip()
    if override:
        try:
            o = urllib.parse.urlsplit(override)
            host, port = o.hostname, o.port
        except ValueError:          # "http://[::1", a port that is no port: ignored
            return f"{u.scheme}://{u.netloc}{path}"
        if (o.scheme in ("http", "https") and host in _LOOPBACK_HOSTS and "@" not in o.netloc
                and o.path in ("", "/") and not o.query and not o.fragment
                and (port is None or 0 < port < 65536)):
            return override.rstrip("/") + path
    return f"{u.scheme}://{u.netloc}{path}"


def compat_base_url(base_url: str) -> str:
    """Google's OpenAI-compatible endpoint under the same base (``…/v1beta/
    openai``) — for callers that speak chat completions only (a ``/consult``
    judge bound to this provider)."""
    return (base_url or DEFAULT_BASE).rstrip("/") + "/openai"


class GeminiNativeBackend(ChatBackend):
    """Gig brain that speaks Google's native Gemini API."""

    capabilities = GIG_CAPABILITIES
    takes_thinking_replay = True  # the turn loop passes its thread's ThinkingReplay
    # antigravity A1: the turn loop names the frozen rail and the turn tails;
    # a face talk seat on this brain runs on an append-only thread.
    takes_system_rail = True

    def __init__(
        self,
        *,
        label: str,
        model: str,
        api_key: str,
        base_url: str = DEFAULT_BASE,
        temperature: Optional[float] = None,
        thinking: Optional[str] = None,
        effort: Optional[str] = None,
        thinking_display: Optional[str] = None,
        max_tokens: Optional[int] = None,
        http_client: Any = None,
        timeout_s: float = 300.0,
        context_cache: Any = None,
    ) -> None:
        self.label = label
        self.model = model
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.thinking = thinking
        self.effort = effort
        self.thinking_display = thinking_display
        self.max_tokens = max_tokens
        self.last_effort: Optional[str] = None  # what the last request sent (ledger)
        self.http_client = http_client          # tests: an httpx / httpx2 MockTransport client
        self.timeout_s = timeout_s
        self._sleep: Callable[[float], None] = time.sleep
        self._replay = ThinkingReplay()
        # opt-in explicit caching (gemini_cache.CacheSettings; None = off)
        self.context_cache = context_cache
        self.cache_note = ""                    # what the last request did with it
        self.cache_notice = ""                  # the same, when the owner should see it

    def sees_images(self) -> Optional[bool]:
        """Gemini models read images (``inlineData``)."""
        return True

    def context_window(self, model: str = "") -> Optional[int]:
        from xlii.gemini_caps import caps_for

        caps = caps_for(model or self.model)
        if caps is not None and caps.input_limit:
            return int(caps.input_limit)
        from xlii.session_meter import context_window as meter_window

        return meter_window(model or self.model)

    def nonstreaming_cap(self, model: str = "") -> Optional[int]:
        from xlii.gemini_caps import caps_for

        caps = caps_for(model or self.model)
        if caps is not None and caps.family in ("gemini-4-argon", "gemini-4-carbon"):
            return 32_768
        return None

    # ------------------------------------------------------------------ wire

    @property
    def client(self) -> Any:
        from xlii.power import assert_live

        assert_live(what="gemini generateContent")
        if self.http_client is None:
            import httpx

            self.http_client = httpx.Client(
                timeout=httpx.Timeout(self.timeout_s, connect=15.0),
                follow_redirects=False,
            )
        return self.http_client

    def _url(self, model: str, *, stream: bool) -> str:
        name = model[len("models/"):] if model.startswith("models/") else model
        if not _MODEL_RE.fullmatch(name):
            raise GigError(f"gemini_native {self.label}: model {model[:80]!r} is not a model id — not sent")
        verb = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return f"{api_base(self.base_url)}/models/{name}:{verb}"

    def _headers(self) -> dict[str, str]:
        return {KEY_HEADER: self._api_key, "content-type": "application/json"}

    def scrub(self, text: str) -> str:
        """``text`` with the key gone (:func:`scrub`)."""
        return scrub(text, self._api_key)

    def allows_tool(self, name: str) -> bool:
        """Google's server tools handle ``web_search`` and ``code_execute``;
        ``x_search`` stays xAI-only."""
        if name in ("web_search", "code_execute"):
            return True
        if name == "x_search":
            return False
        return super().allows_tool(name)

    # ------------------------------------------------------------------ create

    def create(self, **kwargs: Any) -> Any:
        from xlii.power import assert_live

        assert_live(what="gemini generateContent")
        stream = bool(kwargs.pop("stream", False))
        store = kwargs.pop("thinking_replay", None)
        store = store if isinstance(store, ThinkingReplay) else self._replay
        model, body, max_out = self._payload(kwargs, store=store)
        prepared = self._prepare_cache(model, body)
        if stream:
            return self._open_stream(model, body, store, max_out, prepared)
        resp = self._send_prepared(model, body, prepared, stream=False)
        _connect, timeouts, transport = _transport_errors()
        where = f"gemini_native {self.label}/{model}"
        try:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        except ValueError as e:
            raise GigError(self.scrub(f"{where}: unreadable answer — {e}")[:500]) from None
        except timeouts:
            raise GigError(f"{where}: the answer timed out — the reply is incomplete") from None
        except transport as e:
            raise GigError(self.scrub(f"{where}: the answer broke ({type(e).__name__}) — "
                                      "the reply is incomplete")[:500]) from None
        finally:
            resp.close()
        _raise_stream_error(payload, self, model)
        acc = _Answer(self, model, max_out)
        acc.absorb(payload)
        msg, finish, note = acc.finish()
        acc.remember(store)
        choice = SimpleNamespace(index=0, message=msg, finish_reason=finish)
        if note:
            choice.cut_off = note
        return SimpleNamespace(choices=[choice], usage=usage_to_openai(
            acc.usage, storage_token_hours=self._claim_storage(model)))

    def _payload(
        self, kwargs: dict[str, Any], *, store: ThinkingReplay,
    ) -> tuple[str, dict[str, Any], Optional[int]]:
        for k in ("extra_headers", "stream_options", "temperature", "thinking_replay"):
            kwargs.pop(k, None)
        system_rail = kwargs.pop("system_rail", None)
        system_tails = kwargs.pop("system_tails", None)
        model = str(kwargs.pop("model", None) or self.model)
        messages = kwargs.pop("messages", None) or []
        tools = kwargs.pop("tools", None)
        tool_choice = kwargs.pop("tool_choice", None)
        asked_max = kwargs.pop("max_tokens", None)
        max_out = int(asked_max) if asked_max is not None else self.max_tokens

        problem = knob_problem(
            model, thinking=self.thinking, effort=self.effort,
            thinking_display=self.thinking_display, max_tokens=max_out,
            temperature=self.temperature,
        )
        if problem:
            raise GigError(f"gemini_native {self.label}/{model}: {problem} — not sent")

        store.bind((model, self.base_url))   # another brain: its signatures are not ours
        caps = model_caps(model)
        system, contents = openai_messages_to_gemini(
            messages, replay=store,
            signatures_required=bool(caps and caps.signatures_required),
            system_rail=system_rail, system_tails=system_tails,
        )
        if not contents:
            raise GigError(f"gemini_native {self.label}/{model}: no user message to send — not sent")
        body: dict[str, Any] = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": t} for t in system]}
        declarations = openai_tools_to_gemini(tools)
        if declarations:
            body["tools"] = [{"functionDeclarations": declarations}]
            config = tool_choice_to_gemini(tool_choice)
            if config:
                body["toolConfig"] = {"functionCallingConfig": config}
        generation: dict[str, Any] = {}
        if max_out is not None:
            generation["maxOutputTokens"] = int(max_out)
        if self.temperature is not None:
            generation["temperature"] = float(self.temperature)
        tc = thinking_config(model, thinking=self.thinking, effort=self.effort,
                             thinking_display=self.thinking_display)
        if tc:
            generation["thinkingConfig"] = tc
        if generation:
            body["generationConfig"] = generation
        self.last_effort = self.effort or None
        return model, body, max_out

    # ------------------------------------------------------------------ http

    def _send(self, model: str, body: dict[str, Any], *, stream: bool) -> Any:
        """The open response (status 200), or the mapped GigError. A 5xx
        answer or a connect-phase failure (nothing reached Google, nothing was
        generated) is retried twice. A read timeout or a dropped answer is
        NOT: the request may have reached Google and been billed, and a paid
        request is sent once (the #866 rule)."""
        from xlii.power import assert_live

        assert_live(what="gemini generateContent")
        connect, timeouts, transport = _transport_errors()
        url = self._url(model, stream=stream)
        where = f"gemini_native {self.label}/{model}"
        attempt = 0
        while True:
            try:
                req = self.client.build_request("POST", url, headers=self._headers(), json=body)
                resp = self.client.send(req, stream=True)
            except connect as e:
                if attempt < _MAX_RETRIES:
                    attempt += 1
                    self._sleep(float(attempt))
                    continue
                raise GigError(self.scrub(f"{where}: could not connect after {_MAX_RETRIES} retries — "
                                          f"{type(e).__name__}: {e}")[:500]) from None
            except timeouts:
                raise GigError(f"{where}: timed out waiting for the answer — not retried "
                               "(the request may have been billed)") from None
            except transport as e:
                raise GigError(self.scrub(f"{where}: the connection broke ({type(e).__name__}: {e}) — "
                                          "not retried (the request may have been billed)")[:500]) from None
            if resp.status_code == 200:
                return resp
            try:
                text = resp.read().decode("utf-8", "replace")
            finally:
                resp.close()
            if resp.status_code in _RETRY_STATUSES and attempt < _MAX_RETRIES:
                attempt += 1
                self._sleep(float(attempt))
                continue
            err = status_error(where, resp.status_code, text, resp.headers,
                               scrubber=self.scrub, retries=attempt)
            err.http_status = resp.status_code   # the context cache's fallback reads it
            raise err

    # ------------------------------------------------------------------ cache

    def _prepare_cache(self, model: str, body: dict[str, Any]) -> Any:
        """The request to send (gemini_cache.prepare); None when caching is
        off — the plain body goes, as it always did."""
        if self.context_cache is None:
            self.cache_note = self.cache_notice = ""
            return None
        from xlii.gemini_cache import prepare

        prepared = prepare(self, model, body, self.context_cache)
        self.cache_note = prepared.note
        self.cache_notice = prepared.note if prepared.notable else ""
        return prepared

    def _send_prepared(
        self, model: str, body: dict[str, Any], prepared: Any, *, stream: bool,
    ) -> Any:
        """The open response. A request naming a cache that Google refuses
        (400 / 403 / 404: expired, deleted, not this key's) drops the cache
        and goes again plain, once — a refused request generated nothing and
        billed nothing. The cache's storage stays on the brain until a call
        completes (:meth:`_claim_storage`): it was made and bills by its TTL
        even though it was refused."""
        if prepared is None or prepared.cache is None:
            return self._send(model, body, stream=stream)
        from xlii.gemini_cache import REFUSED_STATUSES, forget

        try:
            return self._send(model, prepared.body, stream=stream)
        except GigError as e:
            if getattr(e, "http_status", None) not in REFUSED_STATUSES:
                raise
            forget(self, model, prepared.cache)
            self.cache_note = self.cache_notice = (
                f"context cache: {prepared.cache.name} refused — sent plain")
        return self._send(model, body, stream=stream)

    def _claim_storage(self, model: str) -> float:
        """The cache storage (token-hours) this brain made that no completed
        call billed yet — the call completing now carries it on its usage.
        0.0 when none (always, with caching off on every row of the brain)."""
        from xlii.gemini_cache import claim_storage

        return claim_storage(self, model)

    def _open_stream(
        self, model: str, body: dict[str, Any], store: ThinkingReplay, max_out: Optional[int],
        prepared: Any = None,
    ) -> Iterator[SimpleNamespace]:
        """Open the SSE stream now (an HTTP error raises here, at the call),
        then hand back the chunk iterator."""
        resp = self._send_prepared(model, body, prepared, stream=True)
        return self._chunks(resp, model, store, max_out)

    def _chunks(
        self, resp: Any, model: str, store: ThinkingReplay, max_out: Optional[int],
    ) -> Iterator[SimpleNamespace]:
        _connect, timeouts, transport = _transport_errors()
        where = f"gemini_native {self.label}/{model}"
        acc = _Answer(self, model, max_out)
        try:
            try:
                for line in resp.iter_lines():
                    line = line.strip() if isinstance(line, str) else line
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:"):].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        payload = json.loads(data)
                    except ValueError:
                        raise GigError(f"{where}: unreadable stream event — the reply is incomplete") from None
                    _raise_stream_error(payload, self, model)
                    yield from acc.absorb(payload)
            except timeouts:
                raise GigError(f"{where}: the stream timed out — the reply is incomplete") from None
            except transport as e:
                raise GigError(self.scrub(f"{where}: the stream broke ({type(e).__name__}) — "
                                          "the reply is incomplete")) from None
            _msg, finish, note = acc.finish()
            acc.remember(store)
            yield _delta_chunk(finish_reason=finish, cut_off=note or None)
            # claimed only when the usage is asked for: a stream left early
            # leaves the storage for the next call that completes
            yield SimpleNamespace(choices=[], usage=usage_to_openai(
                acc.usage, storage_token_hours=self._claim_storage(model)))
        finally:
            resp.close()


# --------------------------------------------------------------------------- #
#  one answer, streamed or whole
# --------------------------------------------------------------------------- #

class _Answer:
    """The answer as it arrives: text, calls, the parts to keep, usage."""

    def __init__(self, backend: GeminiNativeBackend, model: str, max_out: Optional[int]) -> None:
        self.backend = backend
        self.model = model
        self.max_out = max_out
        self.text: list[str] = []
        self.calls: list[tuple[str, str, str]] = []   # (id, name, arguments)
        self.parts: list[dict[str, Any]] = []         # the model's parts, as Google sent them
        self.signed = False
        self.finish_reason = ""
        self.safety: list[str] = []
        self.usage: dict[str, Any] = {}
        self.show_thoughts = backend.thinking_display == "summarized"

    @property
    def where(self) -> str:
        return f"gemini_native {self.backend.label}/{self.model}"

    def absorb(self, payload: dict[str, Any]) -> list[SimpleNamespace]:
        """Take one response (a stream event or the whole answer); its chunks."""
        return list(self._absorb(payload))

    def _absorb(self, payload: dict[str, Any]) -> Iterator[SimpleNamespace]:
        if isinstance(payload.get("usageMetadata"), dict):
            self.usage = payload["usageMetadata"]
        cands = payload.get("candidates")
        if not isinstance(cands, list) or not cands:
            block = (payload.get("promptFeedback") or {}).get("blockReason")
            if block:
                raise GigError(f"{self.where}: the prompt was blocked (blockReason {block}) — nothing came back")
            return
        cand = cands[0] if isinstance(cands[0], dict) else {}
        for part in ((cand.get("content") or {}).get("parts") or []):
            if not isinstance(part, dict):
                continue
            yield from self._part(part)
        reason = cand.get("finishReason")
        if reason:
            self.finish_reason = str(reason)
            for r in cand.get("safetyRatings") or []:
                if isinstance(r, dict) and r.get("blocked"):
                    self.safety.append(str(r.get("category") or "?"))

    def _part(self, part: dict[str, Any]) -> Iterator[SimpleNamespace]:
        for field in _FOREIGN_PARTS:
            if field in part:
                raise GigError(
                    f"{self.where}: the answer carried a {field!r} part, which the loop "
                    "cannot carry — refused, not dropped"
                )
        if part.get("thoughtSignature"):
            self.signed = True
        self._keep(part)
        if "functionCall" in part:
            fc = part.get("functionCall") or {}
            gid = str(fc.get("id") or "")
            cid = gid or f"{_SYNTH_PREFIX}{uuid.uuid4().hex[:24]}"
            args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
            arguments = json.dumps(args, ensure_ascii=False)
            idx = len(self.calls)
            self.calls.append((cid, str(fc.get("name") or ""), arguments))
            yield _tool_chunk(idx, id=cid, name=str(fc.get("name") or ""), arguments=arguments)
            return
        text = part.get("text")
        if not isinstance(text, str) or not text:
            return
        if part.get("thought"):
            if self.show_thoughts:
                yield _delta_chunk(reasoning_content=text)
            return                       # thought text never reaches the owner otherwise
        self.text.append(text)
        yield _delta_chunk(content=text)

    def _keep(self, part: dict[str, Any]) -> None:
        """Keep the part for replay; a plain text piece joins the one before it
        when neither carries a signature (a stream splits text across events)."""
        last = self.parts[-1] if self.parts else None
        plain = ("text" in part and set(part) <= {"text", "thought"})
        if (plain and last is not None and set(last) <= {"text", "thought"}
                and bool(last.get("thought")) == bool(part.get("thought"))):
            last["text"] = str(last.get("text") or "") + str(part.get("text") or "")
            return
        self.parts.append(copy.deepcopy(part))

    def finish(self) -> tuple[SimpleNamespace, str, str]:
        """``(message, finish_reason, cut-off note)``, or GigError for a stop
        the loop cannot carry."""
        reason = self.finish_reason
        if not reason:
            raise GigError(f"{self.where}: the answer ended before a finishReason — the reply is incomplete")
        note = ""
        if reason == "STOP":
            finish = "tool_calls" if self.calls else "stop"
        elif reason == "MAX_TOKENS":
            cap = f"max_tokens {self.max_out}" if self.max_out else "the model's output cap"
            if self.calls:
                raise GigError(f"{self.where}: finishReason MAX_TOKENS cut a function call short ({cap}) — not run")
            finish, note = "length", f"(cut off: {cap} reached)"
        elif reason in _REFUSED_STOPS:
            cats = f", {', '.join(self.safety)}" if self.safety else ""
            raise GigError(f"{self.where}: the model stopped (finishReason {reason}: "
                           f"{_REFUSED_STOPS[reason]}{cats}) — no answer")
        elif reason in _TOOL_STOPS:
            raise GigError(f"{self.where}: finishReason {reason} — the function call was not usable; not run")
        else:
            raise GigError(f"{self.where}: finishReason {reason} — the reply may be incomplete")
        tool_calls = [
            SimpleNamespace(id=cid, type="function",
                            function=SimpleNamespace(name=name, arguments=args))
            for cid, name, args in self.calls
        ] or None
        msg = SimpleNamespace(role="assistant", content="".join(self.text) or None,
                              tool_calls=tool_calls)
        return msg, finish, note

    def remember(self, store: ThinkingReplay) -> None:
        """Keep a tool-calling answer that carries a signature, keyed by its
        call ids, so the next request sends its parts back unchanged."""
        if self.calls and self.signed:
            key = round_key([(cid, name, _call_args(args)) for cid, name, args in self.calls])
            store.put(key, copy.deepcopy(self.parts), "")


def _raise_stream_error(payload: Any, backend: GeminiNativeBackend, model: str) -> None:
    """An ``error`` object in place of an answer (mid-stream, or a 200 body)."""
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        try:
            status = int(err.get("code") or 0)
        except (TypeError, ValueError):
            status = 0
        raise status_error(f"gemini_native {backend.label}/{model}", status,
                           json.dumps(payload), None, scrubber=backend.scrub, mid_stream=True)


# --------------------------------------------------------------------------- #
#  errors
# --------------------------------------------------------------------------- #

def scrub(text: str, secret: str) -> str:
    """``text`` with ``secret`` gone — every 8-character piece of it in any
    case, and of its base64 (standard and URL-safe, every alignment): the
    gemini-sandbox card's scrub, shared (``xlii.key_scrub``)."""
    from xlii.key_scrub import scrub as _scrub

    return _scrub(text, [secret])


def _error_fields(text: str) -> tuple[str, str, list[dict[str, Any]]]:
    """(status word, message, details) from Google's error body."""
    try:
        body = json.loads(text)
    except ValueError:
        return "", text.strip(), []
    if isinstance(body, list) and body and isinstance(body[0], dict):
        body = body[0]
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return "", text.strip(), []
    details = [d for d in (err.get("details") or []) if isinstance(d, dict)]
    return str(err.get("status") or ""), str(err.get("message") or ""), details


def _detail_reasons(details: list[dict[str, Any]]) -> set[str]:
    return {str(d.get("reason") or "") for d in details if d.get("reason")}


def _quota_ids(details: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for d in details:
        for v in d.get("violations") or []:
            if isinstance(v, dict) and v.get("quotaId"):
                out.append(str(v["quotaId"]))
    return out


def _retry_delay(details: list[dict[str, Any]], headers: Any) -> Optional[float]:
    """Google's ``RetryInfo.retryDelay`` (``"37s"``), else the headers'."""
    for d in details:
        raw = d.get("retryDelay")
        if isinstance(raw, str) and raw.endswith("s"):
            try:
                secs = float(raw[:-1])
            except ValueError:
                continue
            if secs >= 0:
                from xlii.failure_class import MAX_WAIT_S

                return min(secs, float(MAX_WAIT_S))
    from xlii.failure_class import retry_after

    return retry_after(headers)


def status_error(
    where: str, status: int, text: str, headers: Any, *,
    scrubber: Callable[[str], str], retries: int = 0, mid_stream: bool = False,
) -> GigError:
    """The typed GigError for an HTTP status Google answered with, scrubbed."""
    word, message, details = _error_fields(text or "")
    shown = scrubber(f"{word}: {message}" if word else message)[:_ERROR_SHOWN]
    reasons = _detail_reasons(details)
    when = " mid-stream" if mid_stream else ""
    after = f" after {retries} retries" if retries else ""
    if status in (401, 403) or "API_KEY_INVALID" in reasons:
        lead = ("the key was refused" if status != 403 else "the key lacks permission") + f" ({status}){when}"
        return GigAuth(scrubber(f"{where}: {lead} — {shown}")[:500], retry_after=None)
    if status == 429:
        quotas = _quota_ids(details)
        wait = _retry_delay(details, headers)
        daily = any("perday" in q.lower() for q in quotas)
        cls: type[GigRetryable]
        # Quota SPENT only on a per-day quota id, or words that name a daily
        # or billing limit. Google's generic 429 text ("You exceeded your
        # current quota, please check your plan and billing details") is said
        # for a per-minute limit too: with no quota id it reads as throttled —
        # retry later fails safe; quota-spent would stop a seat for the day.
        if daily or (not quotas and _SPENT_WORDS.search(message or "")):
            cls, lead = GigQuota, "quota spent (429)"
        else:
            cls, lead = GigThrottled, "rate limited (429)"
        named = f" [{', '.join(quotas[:2])}]" if quotas else ""
        return cls(scrubber(f"{where}: {lead}{when}{named} — {shown}")[:500], retry_after=wait)
    if status == 400:
        return GigError(f"{where}: request refused (400){when} — {shown}")
    if status == 404:
        return GigError(f"{where}: model or endpoint not found (404){when} — {shown}")
    if status in _RETRY_STATUSES:
        lead = "API overloaded (503)" if status == 503 else f"server error ({status})"
        return GigError(f"{where}: {lead}{after}{when} — {shown}")
    return GigError(f"{where}: HTTP {status}{when} — {shown}")


# --------------------------------------------------------------------------- #
#  the request
# --------------------------------------------------------------------------- #

def _image_part(part: dict[str, Any]) -> dict[str, Any]:
    """An OpenAI ``image_url`` part → ``inlineData``. A data URL only: Gemini
    reads no remote image URL inline, so one is refused, never lost."""
    spec = part.get("image_url")
    url = spec.get("url") if isinstance(spec, dict) else spec
    url = url if isinstance(url, str) else ""
    if url.startswith("data:"):
        header, sep, data = url[len("data:"):].partition(",")
        media_type, _, encoding = header.partition(";")
        if sep and encoding == "base64" and media_type.startswith("image/") and data:
            if len(data) > _IMAGE_CAP:
                raise GigError(
                    f"gemini_native: image is {len(data):,} bytes base64-encoded — over the "
                    f"{_IMAGE_CAP:,}-byte request cap; not sent"
                )
            return {"inlineData": {"mimeType": media_type, "data": data}}
        raise GigError(f"gemini_native: image data URL is not base64 image data ({header[:60]!r}) — not sent")
    raise GigError(
        f"gemini_native: image URL {url[:60]!r} has no inline Gemini form (a data: URL is "
        "needed) — not sent"
    )


def _content_parts(content: Any) -> list[dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}] if content else []
    if isinstance(content, list):
        parts: list[dict[str, Any]] = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "image_url":
                parts.append(_image_part(p))
            elif isinstance(p, dict) and (p.get("type") == "text" or "text" in p):
                if p.get("text"):
                    parts.append({"text": str(p["text"])})
            else:
                kind = p.get("type") if isinstance(p, dict) else type(p).__name__
                raise GigError(f"gemini_native: content part {kind!r} has no Gemini mapping — not sent")
        return parts
    return [{"text": str(content)}]


def _system_texts(content: Any) -> list[str]:
    out: list[str] = []
    for part in _content_parts(content):
        if "text" not in part:
            raise GigError("gemini_native: a system message carries an image — not sent")
        out.append(part["text"])
    return out


def _call_args(raw: Any) -> dict[str, Any]:
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        args = {}
    return args if isinstance(args, dict) else {}


def round_key(calls: list[tuple[str, str, Any]]) -> tuple[str, ...]:
    """A kept round's key: each call's id, name and a digest of its arguments
    — so a functionCall id Google reuses in a later round never names an
    earlier round's parts (review M1)."""
    import hashlib

    out: list[str] = []
    for cid, name, args in calls:
        canon = json.dumps(args if isinstance(args, dict) else {}, sort_keys=True,
                           ensure_ascii=False, separators=(",", ":"))
        out.append(f"{cid}\x1f{name}\x1f{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:16]}")
    return tuple(out)


def _kept_parts(replay: Any, calls: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    """The parts kept for this round, when their calls are the message's
    calls (same ids, names and arguments, same order)."""
    if replay is None:
        return None
    key = round_key([(str(tc.get("id", "")), str((tc.get("function") or {}).get("name") or ""),
                      _call_args((tc.get("function") or {}).get("arguments") or "{}"))
                     for tc in calls])
    if isinstance(replay, ThinkingReplay):
        got = replay.get(key)
        parts = got[0] if got else None
    elif isinstance(replay, dict):
        parts = replay.get(key)
    else:
        parts = None
    if not parts:
        return None
    # Ids and names are not enough: Google may reuse a functionCall id across
    # rounds, and an earlier round must never go back with a later round's
    # arguments and signature. Each kept call must be the history's call.
    kept = [(str((p.get("functionCall") or {}).get("name") or ""),
             (p.get("functionCall") or {}).get("args") or {})
            for p in parts if "functionCall" in p]
    want = [(str((tc.get("function") or {}).get("name") or ""),
             _call_args((tc.get("function") or {}).get("arguments") or "{}"))
            for tc in calls]
    return copy.deepcopy(parts) if kept == want else None


def openai_messages_to_gemini(
    messages: list[Any],
    *,
    replay: Any = None,
    signatures_required: bool = False,
    system_rail: Optional[str] = None,
    system_tails: Optional[dict[str, Any]] = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """``(system texts, contents)`` for OpenAI-shaped ``messages``.

    An assistant tool round whose call ids are kept in ``replay`` goes back as
    the parts Google sent (signatures and all); otherwise it is rebuilt plain,
    and on a model that requires signatures its first call carries
    :data:`~xlii.gemini_caps.SKIP_SIGNATURE`.

    ``system_tails`` marked ``thread`` (a face talk thread's turn, antigravity
    A1) is ``{"tail": the system message's tail after ``system_rail``,
    "sent": {index of a turn's human message: the update sent after it}}``:
    the system texts are then the rail alone and each update is a text part
    right after its human message's own parts, in that user turn — where it
    was first sent, so the history stays append-only. A tail that is not the
    system message's, or an update whose message produced no user turn,
    keeps the whole system message (every update or none). Without the mark,
    the system message goes whole, as before."""
    system: list[str] = []
    contents: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    tails: Optional[dict[int, str]] = None
    named_tail = ""
    if (isinstance(system_tails, dict) and system_tails.get("thread") and system_rail
            and isinstance(system_rail, str)):
        try:
            tails = {int(k): str(v) for k, v in (system_tails.get("sent") or {}).items() if v}
        except (TypeError, ValueError):
            tails = None
        named_tail = str(system_tails.get("tail") or "")
    split: Optional[tuple[int, str]] = None   # (index in system, the whole message) once the rail split ran
    anchors: list[tuple[dict[str, Any], int, str]] = []   # (user turn, part index after the message, update)

    def _add(role: str, parts: list[dict[str, Any]]) -> None:
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})

    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "system":
            content = msg.get("content")
            if (tails is not None and split is None and not system and isinstance(content, str)
                    and content.startswith(str(system_rail))
                    and content[len(str(system_rail)):] == named_tail):
                split = (len(system), content)
                system.append(str(system_rail))
                continue
            system.extend(t for t in _system_texts(msg.get("content")) if t)
        elif role == "user":
            parts = _content_parts(msg.get("content"))
            _add("user", parts)
            if split is not None and parts and i in (tails or {}):
                anchors.append((contents[-1], len(contents[-1]["parts"]), (tails or {})[i]))
        elif role == "assistant":
            calls = [tc for tc in msg.get("tool_calls") or [] if isinstance(tc, dict)]
            for tc in calls:
                names[str(tc.get("id", ""))] = str((tc.get("function") or {}).get("name") or "")
            kept = _kept_parts(replay, calls) if calls else None
            if kept is not None:
                _add("model", kept)
                continue
            parts = _content_parts(msg.get("content"))
            first = True
            for tc in calls:
                fn = tc.get("function") or {}
                call: dict[str, Any] = {"name": str(fn.get("name") or ""),
                                        "args": _call_args(fn.get("arguments") or "{}")}
                cid = str(tc.get("id") or "")
                if cid and not cid.startswith(_SYNTH_PREFIX):
                    call["id"] = cid
                part: dict[str, Any] = {"functionCall": call}
                if first and signatures_required:
                    part["thoughtSignature"] = SKIP_SIGNATURE
                first = False
                parts.append(part)
            _add("model", parts)
        elif role == "tool":
            cid = str(msg.get("tool_call_id") or "")
            content = msg.get("content")
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
            name = names.get(cid)
            if not name:
                # its call left the history (a trimmed front): the words stay, as text
                _add("user", [{"text": f"(result of an earlier tool call)\n{text}"}])
                continue
            response = {"error": text} if getattr(msg, "is_error", False) else {"output": text}
            fr: dict[str, Any] = {"name": name, "response": response}
            if cid and not cid.startswith(_SYNTH_PREFIX):
                fr["id"] = cid
            _add("user", [{"functionResponse": fr}])
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    if split is not None:
        _place_tails(system, contents, anchors, split, len(tails or {}))
    return system, contents


def _place_tails(
    system: list[str],
    contents: list[dict[str, Any]],
    anchors: list[tuple[dict[str, Any], int, str]],
    split: tuple[int, str],
    named: int,
) -> None:
    """Insert each tail update right after its human message's parts, in
    place. When any of the ``named`` updates has no human message to ride
    (its index names no user message, or one with nothing to send), insert
    none and put the whole system message back where the rail stands: the
    model sees every update or none."""
    live = {id(c) for c in contents}
    placed = [(turn, at, text) for turn, at, text in anchors if id(turn) in live]
    if len(placed) < named:
        system[split[0]] = split[1]
        return
    # Inserting shifts the parts after it: walk each turn's spots from the end.
    for turn, at, text in sorted(placed, key=lambda a: a[1], reverse=True):
        turn["parts"].insert(at, {"text": text})


def openai_tools_to_gemini(tools: Any) -> list[dict[str, Any]]:
    """OpenAI ``tools`` → ``functionDeclarations`` (schemas as
    ``parametersJsonSchema``)."""
    out: list[dict[str, Any]] = []
    for entry in tools or []:
        if not isinstance(entry, dict):
            continue
        fn = entry.get("function") if entry.get("type") == "function" else entry
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        decl: dict[str, Any] = {"name": str(fn["name"]), "description": str(fn.get("description") or "")}
        params = fn.get("parameters")
        if isinstance(params, dict) and params:
            decl["parametersJsonSchema"] = params
        out.append(decl)
    return out


def tool_choice_to_gemini(tool_choice: Any) -> Optional[dict[str, Any]]:
    """``functionCallingConfig`` for an OpenAI ``tool_choice`` (None = the
    API's AUTO)."""
    if tool_choice in (None, "auto"):
        return None
    if tool_choice == "none":
        return {"mode": "NONE"}
    if tool_choice == "required":
        return {"mode": "ANY"}
    if isinstance(tool_choice, dict):
        fn = tool_choice.get("function") or {}
        name = fn.get("name") or tool_choice.get("name")
        if name:
            return {"mode": "ANY", "allowedFunctionNames": [str(name)]}
    return None


# --------------------------------------------------------------------------- #
#  the answer, OpenAI-shaped
# --------------------------------------------------------------------------- #

def usage_to_openai(meta: Any, *, storage_token_hours: float = 0.0) -> SimpleNamespace:
    """``usageMetadata`` → the OpenAI usage shape ``CallStats`` reads.
    Thinking bills as output, so ``completion_tokens`` counts it; the cached
    share rides ``prompt_tokens_details.cached_tokens``; the raw counts ride
    along. A call that bills an explicit context cache's storage (the first
    on its brain to complete after the cache was made) names it
    (``xlii_cache_storage_token_hours``, cached tokens × TTL hours)."""
    u = meta if isinstance(meta, dict) else {}

    def _n(key: str) -> int:
        try:
            return max(0, int(u.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    prompt = _n("promptTokenCount") + _n("toolUsePromptTokenCount")
    cached = min(_n("cachedContentTokenCount"), prompt)
    thoughts = _n("thoughtsTokenCount")
    out = _n("candidatesTokenCount") + thoughts
    extra: dict[str, Any] = {}
    if storage_token_hours and storage_token_hours > 0:
        extra["xlii_cache_storage_token_hours"] = float(storage_token_hours)
    return SimpleNamespace(
        **extra,
        prompt_tokens=prompt,
        completion_tokens=out,
        total_tokens=prompt + out,
        prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=thoughts),
        xlii_thoughts_tokens=thoughts,
        prompt_token_count=_n("promptTokenCount"),
        candidates_token_count=_n("candidatesTokenCount"),
        cached_content_token_count=_n("cachedContentTokenCount"),
        thoughts_token_count=thoughts,
    )


def _delta_chunk(
    *,
    content: Optional[str] = None,
    reasoning_content: Optional[str] = None,
    finish_reason: Optional[str] = None,
    cut_off: Optional[str] = None,
) -> SimpleNamespace:
    delta = SimpleNamespace(role="assistant", content=content,
                            reasoning_content=reasoning_content, tool_calls=None)
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=finish_reason)
    if cut_off:
        choice.cut_off = cut_off   # the owner's note; never the model's words
    return SimpleNamespace(choices=[choice], usage=None)


def _tool_chunk(index: int, *, id: str, name: str, arguments: str) -> SimpleNamespace:
    call = SimpleNamespace(index=index, id=id, type="function",
                           function=SimpleNamespace(name=name, arguments=arguments))
    delta = SimpleNamespace(role="assistant", content=None, reasoning_content=None,
                            tool_calls=[call])
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=None)
    return SimpleNamespace(choices=[choice], usage=None)
