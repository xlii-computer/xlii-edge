"""What models a provider lists — one way for every brain kind (2026-10-19,
owner: "for these first class providers, only x lists models?").

:func:`list_models` asks one configured gig row (``chat_backend.GigProvider``)
for its model list; :func:`home_models` asks the xAI home the same question
through bootstrap's one ``/v1/models`` fetch (the path ``xlii models list``
has always used). Per kind:

* ``openai_compat`` — ``GET {base_url}/models`` with ``Authorization: Bearer``
  (Kimi, DeepSeek, OpenRouter, Groq, Ollama, …). A key-optional row (Ollama)
  sends no auth header when it has no key; an Anthropic-style ``has_more`` /
  ``last_id`` answer is followed with ``after_id``.
* ``gemini_native`` — ``GET {base}/models?pageSize=1000`` with
  ``x-goog-api-key``, following ``nextPageToken``; the base is
  ``gemini_native.api_base`` (a loopback ``XLII_GEMINI_BASE`` moves it).
  ``inputTokenLimit`` / ``outputTokenLimit`` / ``supportedGenerationMethods``
  / ``thinking`` are read; only ``generateContent`` models are chat models.
* ``anthropic_native`` — the SDK's ``models.list()`` on the client
  ``AnthropicNativeBackend`` builds (``x-api-key`` + ``anthropic-version``,
  ``after_id`` / ``has_more`` pages), over an ``httpx2`` client of our own:
  short timeout, no retries, no redirects.

Shared: the house meter is honoured (``power.assert_live``); GETs only, a
10-second timeout, redirects never followed (a 3xx is a named refusal), plain
``http`` only to a loopback host when a key would travel; every error is a
:class:`ModelListError` whose ``reason`` names the cause (``key`` ·
``network`` · ``no_endpoint`` · ``dark`` · ``refused`` · ``answer``) and whose
text has the key scrubbed (``key_scrub``). Lists are cached in memory per
(provider, kind, base URL) for :data:`CACHE_TTL_S`; the key is never part of
the cache.

:func:`caps_marks` compares a native row's live list with its caps table
(``gemini_caps`` / ``anthropic_caps``): ✓, ``≠ caps says X, <vendor> says Y``,
``not in caps``, ``caps only``. List endpoints carry no prices, so prices are
never checked here.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from xlii.chat_backend import GigError, resolve_gig_key
from xlii.key_scrub import scrub

CACHE_TTL_S = 600.0
TIMEOUT_S = 10.0
PICK_TIMEOUT_S = 5.0
_MAX_PAGES = 50
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
GENERATE = "generateContent"
NATIVE_KINDS = ("gemini_native", "anthropic_native", "openai_native", "bedrock_native")
PRICES_NOTE = "prices not checked (list endpoints carry no prices)"
VENDOR = {
    "gemini_native": "Google",
    "anthropic_native": "Anthropic",
    "openai_native": "OpenAI",
    "bedrock_native": "AWS Bedrock",
}

# reasons
KEY = "key"
NETWORK = "network"
NO_ENDPOINT = "no_endpoint"
DARK = "dark"
REFUSED = "refused"
ANSWER = "answer"


@dataclass(frozen=True)
class ModelInfo:
    """One model a provider lists. Limits are None where the provider does
    not say them."""

    id: str
    display_name: str = ""
    input_limit: Optional[int] = None
    output_limit: Optional[int] = None
    methods: tuple[str, ...] = ()       # gemini: supportedGenerationMethods
    thinking: Optional[bool] = None     # gemini: the model thinks
    note: str = ""                      # e.g. "deprecated"

    @property
    def chats(self) -> bool:
        """A chat model: no method list (every kind but gemini) or one that
        has ``generateContent``."""
        return not self.methods or GENERATE in self.methods


class ModelListError(GigError):
    """A list request that failed; ``reason`` names the cause and the text
    carries no key."""

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


# --------------------------------------------------------------------------- #
#  Cache
# --------------------------------------------------------------------------- #

_cache: dict[tuple[str, str, str], tuple[float, tuple[ModelInfo, ...]]] = {}


def forget_cache() -> None:
    """Drop every cached list."""
    _cache.clear()


def _cache_key(provider: Any) -> tuple[str, str, str]:
    return (str(provider.name), str(provider.kind), str(provider.base_url).rstrip("/"))


def cached_models(provider: Any) -> Optional[list[ModelInfo]]:
    """The cached list for ``provider`` while fresh, else None (no request)."""
    hit = _cache.get(_cache_key(provider))
    if hit is None or time.monotonic() - hit[0] >= CACHE_TTL_S:
        return None
    return list(hit[1])


# --------------------------------------------------------------------------- #
#  Listing
# --------------------------------------------------------------------------- #


def list_models(
    provider: Any,
    *,
    chat_only: bool = True,
    fresh: bool = False,
    http_client: Any = None,
    timeout_s: float = TIMEOUT_S,
) -> list[ModelInfo]:
    """The models ``provider`` (a ``GigProvider``) lists, sorted by id.
    ``chat_only`` drops models that cannot chat (gemini: no
    ``generateContent``). Raises :class:`ModelListError`."""
    _assert_live(provider)
    models = None if fresh else cached_models(provider)
    if models is None:
        key = resolve_gig_key(provider.name, provider.api_key_env)
        if not key and not provider.key_optional:
            raise ModelListError(
                f"{provider.name}: no key — store {provider.api_key_env} on the keys:// "
                "pane (vault) or export it",
                reason=KEY,
            )
        if provider.kind == "gemini_native":
            fetched = _gemini_models(provider, key, http_client, timeout_s)
        elif provider.kind == "anthropic_native":
            fetched = _anthropic_models(provider, key, http_client, timeout_s)
        elif provider.kind == "bedrock_native":
            fetched = _bedrock_models(provider, key, http_client, timeout_s)
        else:
            fetched = _compat_models(provider, key, http_client, timeout_s)
        models = sorted(fetched, key=lambda m: m.id)
        _cache[_cache_key(provider)] = (time.monotonic(), tuple(models))
    return [m for m in models if m.chats] if chat_only else list(models)


def check_key(provider: Any, key: str, *, http_client: Any = None,
              timeout_s: float = PICK_TIMEOUT_S) -> tuple[str, str]:
    """Whether ``provider`` answers its model list for ``key`` itself — a key
    not stored anywhere yet (`xlii auth set`). ``("", "")`` when it answered;
    else the failed request's ``(reason, text)``, the text carrying no key.
    Nothing is cached and nothing is read from the vault. Never raises."""
    key = (key or "").strip()
    try:
        _assert_live(provider)
        if provider.kind == "gemini_native":
            _gemini_models(provider, key, http_client, timeout_s)
        elif provider.kind == "anthropic_native":
            _anthropic_models(provider, key, http_client, timeout_s)
        elif provider.kind == "bedrock_native":
            _bedrock_models(provider, key, http_client, timeout_s)
        else:
            _compat_models(provider, key, http_client, timeout_s)
    except ModelListError as e:
        return e.reason, scrub(str(e), [key])
    except Exception as e:  # noqa: BLE001 — a check that cannot run is "not checked", never a crash
        return ANSWER, scrub(f"{provider.name}: {type(e).__name__}: {e}", [key])[:300]
    return "", ""


def home_models(cfg: Any, *, fresh: bool = False) -> list[ModelInfo]:
    """The xAI home's models — bootstrap's ``/v1/models`` fetch (every chat
    key, then the management key: what ``xlii models list`` has always
    used), parsed like any ``openai_compat`` answer."""
    from types import SimpleNamespace

    from xlii.bootstrap import _request_models_json

    home = SimpleNamespace(name="xai", kind="xai", base_url=cfg.api_base_url())
    _assert_live(home)
    if not fresh:
        hit = cached_models(home)
        if hit is not None:
            return hit
    try:
        keys = [kp.api_key for kp in cfg.key_pairs() if kp.api_key]
    except RuntimeError as e:
        raise ModelListError(f"xai: could not unlock chat keys — {e}", reason=KEY) from None
    mgmt = str(getattr(cfg, "management_api_key", "") or "")
    if not keys and not mgmt:
        raise ModelListError(
            "xai: no chat keys and no management key — `xlii setup`, or "
            "`xlii auth mgmt set`",
            reason=KEY,
        )
    data, err = _request_models_json(keys, mgmt)
    if data is None:
        text = scrub(str(err or "no answer"), [*keys, mgmt])
        status = _leading_status(text)
        raise ModelListError(_status_message("xai", status, text) if status
                             else f"xai: network trouble — {text[:300]}",
                             reason=_status_reason(status) if status else NETWORK)
    models = sorted(_compat_items(data), key=lambda m: m.id)
    _cache[_cache_key(home)] = (time.monotonic(), tuple(models))
    return models


def _assert_live(provider: Any) -> None:
    """``power.assert_live`` for a list request, as a named ModelListError."""
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=f"{provider.name} model list")
    except HouseDark as e:
        raise ModelListError(f"{provider.name}: {e}", reason=DARK) from None


# ------------------------------------------------------------------ wire (httpx)


def _transport_errors() -> tuple[type, ...]:
    out: list[type] = []
    for name in ("httpx", "httpx2"):
        try:
            mod = __import__(name)
        except ImportError:  # pragma: no cover - httpx2 rides the anthropic SDK
            continue
        out.append(mod.TransportError)
    return tuple(out)


def _check_base(name: str, base: str, *, sends_key: bool) -> str:
    raw = (base or "").strip().rstrip("/")
    u = urllib.parse.urlsplit(raw)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.query or u.fragment:
        raise ModelListError(f"{name}: base_url {raw[:80]!r} is not a plain http(s) URL — not sent",
                             reason=REFUSED)
    if sends_key and u.scheme == "http" and u.hostname not in _LOOPBACK_HOSTS:
        raise ModelListError(
            f"{name}: base_url {raw[:80]!r} is plain http to a remote host — the key "
            "would travel in the clear; not sent",
            reason=REFUSED,
        )
    return raw


def _get_json(name: str, url: str, headers: dict[str, str], params: dict[str, Any],
              http_client: Any, timeout_s: float, secret: str) -> Any:
    """One GET, its JSON. Every failure is a named ModelListError, scrubbed."""
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=f"{name} model list")       # every request, not only the first
    except HouseDark as e:
        raise ModelListError(f"{name}: {e}", reason=DARK) from None
    own = http_client is None
    client = http_client
    if own:
        import httpx

        client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=5.0),
                              follow_redirects=False)
    try:
        try:
            resp = client.get(url, headers=headers, params=params or None)
        except _transport_errors() as e:
            raise ModelListError(
                scrub(f"{name}: network trouble ({type(e).__name__}) — {e}", [secret])[:400],
                reason=NETWORK,
            ) from None
        status = int(resp.status_code)
        if 300 <= status < 400:
            where = resp.headers.get("location", "")
            host = urllib.parse.urlsplit(where).hostname or "?"
            raise ModelListError(
                f"{name}: the list answered a redirect ({status}) to {host} — not followed",
                reason=REFUSED,
            )
        if status >= 400:
            text = scrub(resp.text[:300], [secret])
            reason = _status_reason(status)
            if status == 400 and "API_KEY_INVALID" in text:
                reason = KEY
            raise ModelListError(_status_message(name, status, text, reason=reason),
                                 reason=reason)
        try:
            return resp.json()
        except ValueError:
            raise ModelListError(f"{name}: unreadable list answer (not JSON)",
                                 reason=ANSWER) from None
    finally:
        if own:
            client.close()


def _status_reason(status: int) -> str:
    if status in (401, 403):
        return KEY
    if status == 404:
        return NO_ENDPOINT
    return ANSWER


def _status_message(name: str, status: int, text: str, *, reason: str = "") -> str:
    reason = reason or _status_reason(status)
    if reason == KEY:
        lead = f"the key was refused ({status})"
    elif reason == NO_ENDPOINT:
        lead = "this provider has no model list endpoint (404)"
    else:
        lead = f"HTTP {status}"
    return f"{name}: {lead} — {text[:300]}".rstrip(" —")


def _leading_status(text: str) -> Optional[int]:
    m = re.match(r"\s*(\d{3}):", text)
    return int(m.group(1)) if m else None


def _int(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _first_int(item: dict, keys: Iterable[str]) -> Optional[int]:
    for k in keys:
        n = _int(item.get(k))
        if n is not None:
            return n
    return None


_INPUT_KEYS = ("context_length", "context_window", "max_context_length",
               "max_model_len", "n_ctx", "max_input_tokens", "input_token_limit")
_OUTPUT_KEYS = ("max_completion_tokens", "max_output_tokens", "output_token_limit")


def _compat_items(data: Any) -> list[ModelInfo]:
    """ModelInfo from an OpenAI-style list (``data`` / ``models`` / a bare
    list; aggregator fields such as OpenRouter's ``top_provider`` read)."""
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("data") or data.get("models") or data.get("items") or []
    else:
        items = []
    out: list[ModelInfo] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, str):
            out.append(ModelInfo(id=item))
            continue
        if not isinstance(item, dict):
            continue
        mid = item.get("id") or item.get("name") or item.get("model")
        if not isinstance(mid, str) or not mid:
            continue
        display = item.get("display_name") or (item.get("name") if item.get("id") else "")
        top = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
        out.append(ModelInfo(
            id=mid,
            display_name=str(display) if display and display != mid else "",
            input_limit=_first_int(item, _INPUT_KEYS) or _int(top.get("context_length")),
            output_limit=_first_int(item, _OUTPUT_KEYS) or _int(top.get("max_completion_tokens")),
        ))
    return out


def ollama_context_window(
    model: str,
    *,
    base_url: str = "http://127.0.0.1:11434",
    http_client: Any = None,
    timeout_s: float = 2.0,
) -> Optional[int]:
    """Query a local Ollama server's ``/api/show`` for *model*'s context length.

    Only contacts loopback hosts. Returns ``None`` on any network or format error.
    """
    m = (model or "").strip()
    if not m:
        return None
    root = (base_url or "http://127.0.0.1:11434").rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    host = (urllib.parse.urlsplit(root).hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        return None
    from xlii.power import assert_live

    assert_live(what="ollama show")
    url = f"{root}/api/show"
    own = http_client is None
    if own:
        import httpx

        client = httpx.Client(timeout=timeout_s, follow_redirects=False)
    else:
        client = http_client
    try:
        resp = client.post(url, json={"name": m})
        if int(resp.status_code) >= 400:
            return None
        doc = resp.json()
    except Exception:  # noqa: BLE001
        return None
    finally:
        if own:
            client.close()
    if not isinstance(doc, dict):
        return None
    # Check parameters string for `num_ctx <N>` first (explicit modelfile override)
    params = str(doc.get("parameters") or "")
    hit = re.search(r"\bnum_ctx\s+(\d+)", params)
    if hit:
        val = _int(hit.group(1))
        if val:
            return val
    # Otherwise inspect model_info for `<arch>.context_length`
    info = doc.get("model_info")
    if isinstance(info, dict):
        for k, v in info.items():
            if str(k).endswith(".context_length") or k == "context_length":
                val = _int(v)
                if val:
                    return val
    return None


def _compat_models(provider: Any, key: str, http_client: Any, timeout_s: float) -> list[ModelInfo]:
    base = _check_base(provider.name, provider.base_url, sends_key=bool(key))
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if getattr(provider, "is_anthropic", False):  # Anthropic's compat layer
        from xlii.chat_backend import anthropic_workspace_headers

        headers.update(anthropic_workspace_headers(provider))
    out: list[ModelInfo] = []
    params: dict[str, Any] = {}
    seen: set[str] = set()
    for _ in range(_MAX_PAGES):
        data = _get_json(provider.name, f"{base}/models", headers, params,
                         http_client, timeout_s, key)
        out += _compat_items(data)
        last = data.get("last_id") if isinstance(data, dict) else None
        if not (isinstance(data, dict) and data.get("has_more") is True
                and isinstance(last, str) and last and last not in seen):
            break
        seen.add(last)
        params = {"after_id": last}
    return out


def _gemini_models(provider: Any, key: str, http_client: Any, timeout_s: float) -> list[ModelInfo]:
    from xlii.gemini_native import KEY_HEADER, api_base

    try:
        base = api_base(provider.base_url)
    except GigError as e:
        raise ModelListError(f"{provider.name}: {e}", reason=REFUSED) from None
    out: list[ModelInfo] = []
    token = ""
    seen: set[str] = set()
    for _ in range(_MAX_PAGES):
        params: dict[str, Any] = {"pageSize": 1000}
        if token:
            params["pageToken"] = token
        data = _get_json(provider.name, f"{base}/models", {KEY_HEADER: key}, params,
                         http_client, timeout_s, key)
        items = data.get("models") if isinstance(data, dict) else None
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            mid = name[len("models/"):] if name.startswith("models/") else name
            if not mid:
                continue
            methods = item.get("supportedGenerationMethods")
            thinking = item.get("thinking")
            display = str(item.get("displayName") or "")
            out.append(ModelInfo(
                id=mid,
                display_name=display if display != mid else "",
                input_limit=_int(item.get("inputTokenLimit")),
                output_limit=_int(item.get("outputTokenLimit")),
                methods=tuple(str(m) for m in methods) if isinstance(methods, list) else (),
                thinking=thinking if isinstance(thinking, bool) else None,
            ))
        token = data.get("nextPageToken") if isinstance(data, dict) else ""
        if not isinstance(token, str) or not token or token in seen:
            break
        seen.add(token)
    return out


def _bedrock_models(provider: Any, key: str, http_client: Any, timeout_s: float) -> list[ModelInfo]:
    """List models via Bedrock's regional Mantle ``/v1/models`` endpoint
    (honoring loopback ``XLII_BEDROCK_BASE`` / loopback ``base_url``)."""
    from xlii.bedrock_native import api_base, compat_base_url

    raw = (provider.base_url or "").strip().rstrip("/")
    u = urllib.parse.urlsplit(raw)
    if u.hostname in _LOOPBACK_HOSTS:
        target = raw if raw.endswith("/v1") else f"{raw}/v1"
    else:
        target = compat_base_url(raw)
    try:
        base = api_base(target)
    except GigError as e:
        raise ModelListError(f"{provider.name}: {e}", reason=REFUSED) from None
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    data = _get_json(provider.name, f"{base}/models", headers, {}, http_client, timeout_s, key)
    return _compat_items(data)


# ------------------------------------------------------------------ wire (SDK)


def _anthropic_models(provider: Any, key: str, http_client: Any, timeout_s: float) -> list[ModelInfo]:
    import anthropic

    from xlii.anthropic_native import AnthropicNativeBackend
    from xlii.chat_backend import anthropic_workspace_id

    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=f"{provider.name} model list")
    except HouseDark as e:
        raise ModelListError(f"{provider.name}: {e}", reason=DARK) from None
    own = http_client is None
    if own:
        import httpx2

        http_client = httpx2.Client(timeout=httpx2.Timeout(timeout_s, connect=5.0),
                                    follow_redirects=False)
    name = provider.name
    try:
        _check_base(name, provider.base_url, sends_key=True)
        backend = AnthropicNativeBackend(label=name, model=provider.model, api_key=key,
                                         base_url=provider.base_url,
                                         workspace_id=anthropic_workspace_id(provider),
                                         http_client=http_client)
        client = backend.client.with_options(max_retries=0)
        out: list[ModelInfo] = []
        page = client.models.list(limit=1000)
        for _ in range(_MAX_PAGES):
            for m in page.data:
                lifecycle = str(getattr(m, "lifecycle", "") or "")
                display = str(getattr(m, "display_name", "") or "")
                out.append(ModelInfo(
                    id=m.id,
                    display_name=display if display != m.id else "",
                    input_limit=_int(getattr(m, "max_input_tokens", None)),
                    output_limit=_int(getattr(m, "max_tokens", None)),
                    note=lifecycle if lifecycle and lifecycle != "active" else "",
                ))
            if not page.has_next_page():
                break
            page = page.get_next_page()
        return out
    except anthropic.APIStatusError as e:
        status = int(getattr(e, "status_code", 0) or 0)
        text = scrub(str(getattr(e, "message", "") or e), [key])
        if 300 <= status < 400:
            raise ModelListError(f"{name}: the list answered a redirect ({status}) — not followed",
                                 reason=REFUSED) from None
        raise ModelListError(_status_message(name, status, text), reason=_status_reason(status)) from None
    except anthropic.APIConnectionError as e:   # APITimeoutError included
        raise ModelListError(scrub(f"{name}: network trouble ({type(e).__name__}) — {e}", [key])[:400],
                             reason=NETWORK) from None
    except anthropic.APIError as e:
        raise ModelListError(scrub(f"{name}: unreadable list answer — {e}", [key])[:400],
                             reason=ANSWER) from None
    finally:
        if own:
            http_client.close()


# --------------------------------------------------------------------------- #
#  Caps check
# --------------------------------------------------------------------------- #

MATCH = "match"
DIFFERS = "differs"
NOT_IN_CAPS = "not_in_caps"
CAPS_ONLY = "caps_only"


@dataclass(frozen=True)
class CapsMark:
    """One row of the caps check: a live model, or a table row no live model
    names (``caps_only``)."""

    model: str
    kind: str      # MATCH | DIFFERS | NOT_IN_CAPS | CAPS_ONLY
    text: str


def _num(n: Optional[int]) -> str:
    return f"{n:,}" if n is not None else "?"


def caps_marks(kind: str, models: Iterable[ModelInfo]) -> list[CapsMark]:
    """Each chat model in ``models`` against ``kind``'s caps table, then each
    table row no live model names. Empty for a kind with no table."""
    if kind not in NATIVE_KINDS:
        return []
    vendor = VENDOR[kind]
    live = [m for m in models if m.chats]
    marks: list[CapsMark] = []
    named: set[str] = set()
    for m in live:
        family, diffs = _compare(kind, m)
        if family is None:
            marks.append(CapsMark(m.id, NOT_IN_CAPS, "not in caps"))
            continue
        named.add(family)
        if diffs:
            text = "; ".join(f"≠ caps says {c}, {vendor} says {v}" for c, v in diffs)
            marks.append(CapsMark(m.id, DIFFERS, text))
        else:
            marks.append(CapsMark(m.id, MATCH, "✓"))
    for family in _families(kind):
        if family not in named:
            marks.append(CapsMark(family, CAPS_ONLY, "caps only"))
    return marks


def _families(kind: str) -> list[str]:
    if kind == "gemini_native":
        from xlii.gemini_caps import MODEL_CAPS
    elif kind == "openai_native":
        from xlii.openai_caps import MODEL_CAPS
    elif kind == "bedrock_native":
        from xlii.bedrock_caps import MODEL_CAPS
    else:
        from xlii.anthropic_caps import MODEL_CAPS
    return [c.family for c in MODEL_CAPS]


def _compare(kind: str, m: ModelInfo) -> tuple[Optional[str], list[tuple[str, str]]]:
    """(the table row ``m`` belongs to or None, the (caps, live) pairs that
    disagree). A limit the provider does not say is not compared."""
    diffs: list[tuple[str, str]] = []
    if kind == "gemini_native":
        from xlii.gemini_caps import known_id, model_caps

        family = known_id(m.id)
        caps = model_caps(m.id)
        if family is None or caps is None:
            return None, []
        if m.input_limit is not None and m.input_limit != caps.input_limit:
            diffs.append((f"{_num(caps.input_limit)} in", f"{_num(m.input_limit)} in"))
        if m.output_limit is not None and m.output_limit != caps.output_limit:
            diffs.append((f"{_num(caps.output_limit)} out", f"{_num(m.output_limit)} out"))
        if m.thinking is False:
            diffs.append(("thinking", "no thinking"))
        return family, diffs
    if kind == "openai_native":
        from xlii.openai_caps import known_id, model_caps

        family = known_id(m.id)
        caps = model_caps(m.id)
        if family is None or caps is None:
            return None, []
        if m.input_limit is not None and m.input_limit != caps.input_limit:
            diffs.append((f"{_num(caps.input_limit)} in", f"{_num(m.input_limit)} in"))
        if m.output_limit is not None and m.output_limit != caps.max_output:
            diffs.append((f"{_num(caps.max_output)} out", f"{_num(m.output_limit)} out"))
        return family, diffs
    if kind == "bedrock_native":
        from xlii.bedrock_caps import model_caps

        caps = model_caps(m.id)
        if caps is None:
            return None, []
        if m.input_limit is not None and m.input_limit != caps.input_limit:
            diffs.append((f"{_num(caps.input_limit)} in", f"{_num(m.input_limit)} in"))
        if m.output_limit is not None and m.output_limit != caps.output_limit:
            diffs.append((f"{_num(caps.output_limit)} out", f"{_num(m.output_limit)} out"))
        return caps.family, diffs
    from xlii.anthropic_caps import MODEL_CAPS, known_id

    family = known_id(m.id, [c.family for c in MODEL_CAPS])
    if family is None:
        return None, []
    caps = next(c for c in MODEL_CAPS if c.family == family)
    if m.output_limit is not None and caps.max_output is not None and m.output_limit != caps.max_output:
        diffs.append((f"{_num(caps.max_output)} out", f"{_num(m.output_limit)} out"))
    return family, diffs


# --------------------------------------------------------------------------- #
#  Picker check
# --------------------------------------------------------------------------- #


def model_listed(model: str, ids: Iterable[str]) -> bool:
    """``model`` names a listed id: exactly, without gemini's ``models/``,
    without Anthropic's ``[1m]`` tag or as an alias of a dated snapshot,
    or as Ollama's ``:latest`` tag."""
    want = str(model or "").strip()
    if want.startswith("models/"):
        want = want[len("models/"):]
    if want.endswith("[1m]"):
        want = want[: -len("[1m]")]
    have = set(ids)
    if want in have or f"{want}:latest" in have:
        return True
    dated = re.compile(re.escape(want) + r"-\d{8}")
    return any(dated.fullmatch(i) for i in have)


def pick_note(provider: Any, model: str, *, http_client: Any = None) -> Optional[tuple[bool, str]]:
    """What a picker says about ``model`` on ``provider``: ``(True, warning)``
    when the live list is reachable and does not name it, ``(False, note)``
    when it does or the list could not be read, None when there is no key to
    ask with. Never raises — a picker warns, it never blocks."""
    if not model:
        return None
    if not provider.key_optional and not resolve_gig_key(provider.name, provider.api_key_env):
        return None
    try:
        models = list_models(provider, chat_only=False, http_client=http_client,
                             timeout_s=PICK_TIMEOUT_S)
    except ModelListError as e:
        return (False, f"model not checked against the live list — {e}")
    except Exception as e:  # noqa: BLE001 — a picker never fails on the check
        return (False, f"model not checked against the live list — {type(e).__name__}")
    if model_listed(model, (m.id for m in models)):
        return (False, f"✓ {model} is in {provider.name}'s live list")
    return (True, f"{model!r} is not in {provider.name}'s live list ({len(models)} models) — "
                  f"kept as written; `xlii models list --provider {provider.name}` shows the ids")


# --------------------------------------------------------------------------- #
#  Rendering (rich markup lines, shared by the CLI and /model)
# --------------------------------------------------------------------------- #


def limits_text(m: ModelInfo) -> str:
    parts = []
    if m.input_limit is not None:
        parts.append(f"{m.input_limit:,} in")
    if m.output_limit is not None:
        parts.append(f"{m.output_limit:,} out")
    return " / ".join(parts)


def model_line(m: ModelInfo, mark: Optional[CapsMark] = None, *, current: str = "") -> str:
    """``  · id  display  · limits  mark`` — one model, rich markup."""
    from rich.markup import escape

    line = f"  · {escape(m.id)}"
    if m.display_name:
        line += f"  [dim]{escape(m.display_name)}[/dim]"
    lim = limits_text(m)
    if lim:
        line += f"  [dim]· {lim}[/dim]"
    if m.note:
        line += f"  [yellow]{escape(m.note)}[/yellow]"
    if mark is not None:
        colour = "green" if mark.kind == MATCH else "yellow"
        line += f"  [{colour}]{escape(mark.text)}[/{colour}]"
    if current and m.id == current:
        line += "  [cyan]←  row model[/cyan]"
    return line


def _header(provider: Any, n: int) -> str:
    from rich.markup import escape

    host = getattr(provider, "host", "") or ""
    where = f" · {host}" if host else ""
    return f"[bold]{escape(provider.name)}[/bold] [dim]({provider.kind}{where})[/dim] — {n} model(s)"


def provider_report(
    provider: Any,
    *,
    check: bool = False,
    all_models: bool = False,
    fresh: bool = False,
    http_client: Any = None,
) -> tuple[list[str], bool]:
    """(lines, ok) for one provider: the list with caps marks on a native
    row, or with ``check`` only the disagreements. A failure is one red line."""
    from rich.markup import escape

    if check and provider.kind not in NATIVE_KINDS:
        return ([f"[dim]{escape(provider.name)}: no caps table for kind {provider.kind} — "
                 "nothing to check[/dim]"], True)
    try:
        models = list_models(provider, chat_only=not all_models, fresh=fresh,
                             http_client=http_client)
    except ModelListError as e:
        return [f"[red]{escape(str(e))}[/red]"], False
    marks = caps_marks(provider.kind, models)
    by_model = {mk.model: mk for mk in marks if mk.kind != CAPS_ONLY}
    lines = [_header(provider, len(models))]
    if check:
        bad = [mk for mk in marks if mk.kind != MATCH]
        if not bad:
            lines.append(f"  [green]✓[/green] the live list agrees with the caps table "
                         f"({sum(1 for m in models if m.chats)} chat model(s))")
        for mk in bad:
            lines.append(f"  · {escape(mk.model)}  [yellow]{escape(mk.text)}[/yellow]")
        return lines, True
    for m in models:
        lines.append(model_line(m, by_model.get(m.id), current=provider.model))
    for mk in marks:
        if mk.kind == CAPS_ONLY:
            lines.append(f"  · {escape(mk.model)}  [yellow]caps only[/yellow]")
    if not all_models and provider.kind == "gemini_native":
        lines.append("[dim]  generateContent models only — --all-models shows the rest[/dim]")
    return lines, True


def home_report(cfg: Any, *, fresh: bool = False) -> tuple[list[str], bool]:
    """(lines, ok) for the xAI home, in the provider report's shape."""
    from rich.markup import escape

    try:
        models = home_models(cfg, fresh=fresh)
    except ModelListError as e:
        return [f"[red]{escape(str(e))}[/red]"], False
    lines = [f"[bold]xai[/bold] [dim](home · {escape(cfg.api_host())})[/dim] — {len(models)} model(s)"]
    lines += [model_line(m) for m in models]
    return lines, True


def report(
    cfg: Any,
    *,
    provider: str = "",
    every: bool = False,
    check: bool = False,
    all_models: bool = False,
    fresh: bool = False,
) -> tuple[list[str], int]:
    """(lines, exit code) for ``xlii models list --provider/--all/--check``
    and ``/model --list --provider/--all/--check``. ``provider`` names one
    gig row; ``every`` covers every configured row (and the xAI home when it
    has keys); ``check`` alone covers every native row."""
    from rich.markup import escape

    from xlii.chat_backend import RESERVED_HOME, gig_providers

    try:
        providers = gig_providers(cfg)
    except GigError as e:
        return [f"[red]gigwork config invalid: {escape(str(e))}[/red]"], 1
    lines: list[str] = []
    if provider:
        if provider == RESERVED_HOME:
            if check:
                return ["[dim]xai: no caps table for the xAI home — nothing to check[/dim]"], 0
            out, ok = home_report(cfg, fresh=fresh)
            return out, 0 if ok else 1
        row = providers.get(provider)
        if row is None:
            known = ", ".join(sorted(providers)) or "(none configured)"
            return [f"[red]unknown provider {escape(provider)!r} — configured: {escape(known)}[/red]"], 1
        targets = [row]
    elif check and not every:
        targets = [p for _, p in sorted(providers.items()) if p.kind in NATIVE_KINDS]
        if not targets:
            return ["[dim]no gemini_native or anthropic_native rows configured — nothing to check[/dim]"], 0
    else:
        targets = [p for _, p in sorted(providers.items())]
    results: list[bool] = []
    if every and not provider and not check and _home_has_keys(cfg):
        out, ok = home_report(cfg, fresh=fresh)
        lines += out
        results.append(ok)
    for p in targets:
        out, ok = provider_report(p, check=check, all_models=all_models, fresh=fresh)
        lines += out
        results.append(ok)
    if not results:
        lines.append("[dim]no providers configured — /gigwork add <preset>[/dim]")
    if check or any(p.kind in NATIVE_KINDS for p in targets):
        lines.append(f"[dim]{PRICES_NOTE}[/dim]")
    return lines, 0 if any(results) or not results else 1


def _home_has_keys(cfg: Any) -> bool:
    try:
        if any(kp.api_key for kp in cfg.key_pairs()):
            return True
    except RuntimeError:
        return True     # sealed keys: the report names it
    return bool(getattr(cfg, "management_api_key", "") or "")
