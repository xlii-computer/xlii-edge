"""Explicit context caching for a ``gemini_native`` brain — Google's
``cachedContents`` (antigravity A1, opt-in, off by default).

Google already caches a repeated prompt prefix on its own (implicit caching,
on for the 2.5 models and newer). This is the other kind: xlii asks Google to
hold a stable prefix — the system instruction, the tool list and the history
before the turn in flight — as a named cache for a bounded TTL, and each
request that starts with that prefix names the cache (``cachedContent``) and
sends only the rest. The cached tokens bill at the cached rate on every
request; the cache's storage bills for its tokens over the TTL asked for
(``cost.estimate_cost``, ``storage_token_hours``). The registry holds that
storage per brain until a call on the brain completes (:func:`claim_storage`):
normally the call that made the cache; when that call fails (a 429, a 5xx
after its retries, a broken stream), the next one that completes, so a made
cache is billed once whatever happens to the call that made it.

Off unless the provider row asks (``"context_cache": true`` or
``{"min_tokens": N, "ttl_s": S}``, xlii/chat_backend.py). When on:

* Only a model Google's caching page names for explicit caching
  (``gemini_caps.ModelCaps.explicit_cache_min`` > 0 — 2.5 Pro, 2.5 Flash,
  3.8 Flash; 4 Argon caches implicitly only) and only a known id. A provider
  row that turns it on for any other model is refused by name
  (``gemini_caps.explicit_cache_problem``, xlii/chat_backend.py).
* Only a prefix of ``min_tokens`` or more (default 32,768, never under the
  model's own minimum), estimated at four characters a token.
* The boundary sits before the newest human turn (a user turn with no
  ``functionResponse`` part): the turn in flight and its tool rounds ride the
  request, so a function call and its response never straddle the boundary.
* A cache is reused while its prefix is unchanged — the system instruction,
  tools and tool config hash the same, and its contents are still the head of
  the request's — so an append-only talk thread (talk_thread.py) reads one
  cache across turns. A larger one is made (and the one it covers deleted)
  only once the history past the cache is itself over the threshold. A cache
  with under 30 seconds left is not reused.
* The TTL is bounded, 60 s to 1 h (default 10 minutes), and never extended.
* A superseded cache is deleted, best effort (its TTL bounds it anyway); at
  most four live caches per brain, the oldest deleted first.
* Any cache error — the create refused, broken or unreadable; a request that
  names the cache refused (400 / 403 / 404) — sends the plain request, once,
  exactly as it would have gone with caching off; or, where a smaller live
  cache still covers a head of the request, the request naming that one. A
  prefix whose create failed is not tried again in this process.
* A create whose answer is lost after the request went out (a read timeout,
  a broken connection) or that answered 200 with no cache xlii can read may
  still have made a cache xlii cannot name: its storage (the prefix's
  estimated tokens over the TTL) is billed as if made, and Google drops it at
  its TTL. A create that never connected bills nothing.
* What the owner should see — a cache made, a create refused or failed, a
  cache refused — is the backend's ``cache_notice``, which the turn loop
  shows once per turn as a dim note (never in the history); a reused cache
  and a prefix under the threshold are quiet.

The registry is per process, keyed by brain (a digest of the key, the base
URL, the model), so the fresh backend of the next one-shot turn finds the
cache its predecessor made. Request and response shapes follow Google's
caching guide and API reference (ai.google.dev/gemini-api/docs/generate-
content/caching, ai.google.dev/api/caching; read 2026-10-28): ``POST
{base}/cachedContents`` with ``model`` (``models/<id>``), ``contents``,
``systemInstruction``, ``tools``, ``toolConfig``, ``ttl`` (``"600s"``) and
``displayName``; the answer's ``name`` (``cachedContents/<id>``),
``expireTime`` and ``usageMetadata.totalTokenCount``; ``DELETE
{base}/<name>``; a request using a cache may not set ``systemInstruction``,
``tools`` or ``toolConfig``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

DEFAULT_MIN_TOKENS = 32_768
DEFAULT_TTL_S = 600
TTL_RANGE = (60, 3_600)
_REUSE_MARGIN_S = 30
_MAX_PER_BRAIN = 4
_MAX_FAILED = 256          # failed prefixes remembered; past this the set starts over
# A create or delete never holds a turn for the request's own long timeout.
_CREATE_TIMEOUT_S = 30.0
_DELETE_TIMEOUT_S = 10.0
_NAME_RE = re.compile(r"^cachedContents/[A-Za-z0-9_-]{1,128}$")
# What a request that names a cache must not carry (the cache holds them).
_HEAD_KEYS = ("systemInstruction", "tools", "toolConfig")
# The answers to a request naming a cache that mean "send it plain".
REFUSED_STATUSES = frozenset({400, 403, 404})


@dataclass(frozen=True)
class CacheSettings:
    """A row's ``context_cache``: the smallest prefix worth a cache and the
    TTL each cache is made with."""

    min_tokens: int = DEFAULT_MIN_TOKENS
    ttl_s: int = DEFAULT_TTL_S


def settings_from_row(raw: Any) -> Optional[CacheSettings]:
    """``context_cache`` as written on a provider row → settings, or None
    when off. Raises ValueError naming what is wrong."""
    if raw is None or raw is False:
        return None
    if raw is True:
        return CacheSettings()
    if not isinstance(raw, dict):
        raise ValueError(f'context_cache must be true, false or {{"min_tokens": N, "ttl_s": S}}; got {raw!r}')
    unknown = sorted(set(raw) - {"min_tokens", "ttl_s"})
    if unknown:
        raise ValueError(f"context_cache: unknown key(s) {', '.join(unknown)} (min_tokens, ttl_s)")
    out = CacheSettings()
    if "min_tokens" in raw:
        n = raw["min_tokens"]
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise ValueError(f"context_cache.min_tokens must be a whole number >= 0; got {n!r}")
        out = CacheSettings(min_tokens=n, ttl_s=out.ttl_s)
    if "ttl_s" in raw:
        t = raw["ttl_s"]
        lo, hi = TTL_RANGE
        if isinstance(t, bool) or not isinstance(t, int) or not lo <= t <= hi:
            raise ValueError(f"context_cache.ttl_s must be a whole number of seconds, {lo}–{hi}; got {t!r}")
        out = CacheSettings(min_tokens=out.min_tokens, ttl_s=t)
    return out


@dataclass
class _Cache:
    name: str
    brain: tuple
    head: str            # digest of systemInstruction + tools + toolConfig
    prefix: str          # digest of the cached contents
    count: int           # how many contents it holds
    tokens: int
    expires: float       # epoch seconds


@dataclass
class Prepared:
    """What the backend sends: ``body`` (the plain one, or the one naming the
    cache), the cache it names, the storage this request's create added to
    the brain's unbilled storage (:func:`claim_storage` bills it), a dry note
    on what happened and whether the owner should see it (``notable``)."""

    body: dict
    cache: Optional[_Cache] = None
    storage_token_hours: float = 0.0
    note: str = ""
    deleted: list = field(default_factory=list)
    notable: bool = False


_LOCK = threading.Lock()
_LIVE: dict[tuple, list[_Cache]] = {}
_FAILED: set[tuple] = set()
# brain → storage token-hours of caches made (or maybe made) that no
# completed call has billed yet
_UNBILLED: dict[tuple, float] = {}


def _digest(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _brain(backend: Any, model: str) -> tuple:
    key = str(getattr(backend, "_api_key", "") or "")
    return (hashlib.sha256(key.encode("utf-8")).hexdigest()[:16],
            str(getattr(backend, "base_url", "") or ""), _model_name(model))


def _model_name(model: str) -> str:
    return model[len("models/"):] if model.startswith("models/") else model


def _is_human(content: Any) -> bool:
    """A user turn with no functionResponse part."""
    return (isinstance(content, dict) and content.get("role") == "user"
            and not any(isinstance(p, dict) and "functionResponse" in p
                        for p in content.get("parts") or []))


def _boundary(contents: list) -> int:
    """The index of the newest human turn (:func:`_is_human`; 0 when there is
    none — the cache then holds the head alone)."""
    for i in range(len(contents) - 1, -1, -1):
        if _is_human(contents[i]):
            return i
    return 0


def _estimate(head: dict, contents: list) -> int:
    """Rough tokens (chars / 4) of a head and contents."""
    return len(json.dumps({"head": head, "contents": contents}, ensure_ascii=False, default=str)) // 4


def with_cache(body: dict, name: str, count: int) -> dict:
    """``body`` naming the cache ``name``, which holds its head and its first
    ``count`` contents: the head keys dropped, the rest of the contents sent."""
    out = {k: v for k, v in body.items() if k not in _HEAD_KEYS}
    out["contents"] = list(body.get("contents") or [])[count:]
    out["cachedContent"] = name
    return out


def _expiry(raw: Any, fallback: float) -> float:
    """``expireTime`` (RFC 3339) as epoch seconds; ``fallback`` when absent
    or unreadable."""
    if not isinstance(raw, str) or not raw:
        return fallback
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    m = re.match(r"^(.*T\d\d:\d\d:\d\d)(\.\d+)?([+-]\d\d:\d\d)$", text)
    if m:                                   # fromisoformat wants at most 6 fraction digits
        frac = (m.group(2) or "")[:7]
        text = m.group(1) + frac + m.group(3)
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return fallback


def prepare(backend: Any, model: str, body: dict, settings: Optional[CacheSettings],
            *, now: Optional[float] = None) -> Prepared:
    """The request to send for ``body`` on ``model``: the plain ``body`` when
    caching is off, the model has no explicit caching, the prefix is under the
    threshold or anything about the cache fails; else ``body`` naming a live
    cache (reused, or made now). Never raises."""
    from xlii.gemini_caps import model_caps

    if settings is None:
        return Prepared(body)
    caps = model_caps(model)
    if caps is None or not caps.explicit_cache_min:
        return Prepared(body, note=f"context cache: {model} has no explicit caching — not used",
                        notable=True)
    try:
        return _prepare(backend, model, body, settings, caps.explicit_cache_min,
                        time.time() if now is None else now)
    except Exception as e:  # noqa: BLE001 — any cache trouble sends the plain request
        return Prepared(body, note=f"context cache: skipped ({type(e).__name__})", notable=True)


def _prepare(backend: Any, model: str, body: dict, settings: CacheSettings,
             model_min: int, now: float) -> Prepared:
    contents = list(body.get("contents") or [])
    head = {k: body[k] for k in _HEAD_KEYS if k in body}
    head_digest = _digest(head)
    brain = _brain(backend, model)
    k = _boundary(contents)
    need = max(int(settings.min_tokens), int(model_min))
    with _LOCK:
        live = [c for c in _LIVE.get(brain, []) if c.expires - now > _REUSE_MARGIN_S]
        _LIVE[brain] = live
        best: Optional[_Cache] = None
        for c in live:
            # the request goes on from a human turn: never a model turn, never
            # a functionResponse cut from its call across the boundary
            if (c.head == head_digest and c.count <= k and _is_human(contents[c.count])
                    and _digest(contents[:c.count]) == c.prefix
                    and (best is None or c.count > best.count)):
                best = c
    if best is not None and _estimate({}, contents[best.count:k]) < need:
        return Prepared(with_cache(body, best.name, best.count), best,
                        note=f"context cache: reused {best.name} ({best.count} contents)")
    if _estimate(head, contents[:k]) < need:
        return Prepared(body, note=f"context cache: prefix under {need:,} tokens — not used")
    prefix_digest = _digest(contents[:k])
    tried = (brain, head_digest, prefix_digest)
    if tried in _FAILED:
        # a larger cache was refused at this boundary: the smaller live one
        # still covers a head of the request (the next tool round of the
        # turn whose create failed), so it is named, as on that call
        if best is not None:
            return Prepared(with_cache(body, best.name, best.count), best,
                            note=f"context cache: reused {best.name} ({best.count} contents); "
                                 "a larger one was refused before")
        return Prepared(body, note="context cache: this prefix was refused before — not used")
    made, why, unnamed = _create(backend, model, head, contents[:k], settings, now)
    if made is None:
        # a cache Google may have made without xlii learning its name is
        # billed as made: the ledger never understates a cache's storage
        storage = unnamed * settings.ttl_s / 3600.0
        with _LOCK:
            _remember_failed(tried)
            if storage > 0:
                _UNBILLED[brain] = _UNBILLED.get(brain, 0.0) + storage
        if storage > 0:
            why += "; its storage is billed as made"
        if best is not None:
            return Prepared(with_cache(body, best.name, best.count), best, storage_token_hours=storage,
                            note=f"context cache: {why}; reused {best.name}", notable=True)
        return Prepared(body, storage_token_hours=storage,
                        note=f"context cache: {why} — sent plain", notable=True)
    made.brain, made.head, made.prefix, made.count = brain, head_digest, prefix_digest, k
    storage = made.tokens * settings.ttl_s / 3600.0
    drop: list[_Cache] = []
    with _LOCK:
        _UNBILLED[brain] = _UNBILLED.get(brain, 0.0) + storage
        live = _LIVE.setdefault(brain, [])
        for c in list(live):
            # covered by the new cache: same head, its contents a head of the new one's
            if c.head == head_digest and c.count <= k and _digest(contents[:c.count]) == c.prefix:
                live.remove(c)
                drop.append(c)
        live.append(made)
        while len(live) > _MAX_PER_BRAIN:
            drop.append(live.pop(0))
    for c in drop:
        _delete(backend, c.name)
    return Prepared(with_cache(body, made.name, k), made, storage_token_hours=storage,
                    note=f"context cache: made {made.name} ({made.tokens:,} tokens, {settings.ttl_s}s)",
                    deleted=[c.name for c in drop], notable=True)


def _remember_failed(key: tuple) -> None:
    """Mark a prefix as refused (call under the lock); bounded."""
    if len(_FAILED) >= _MAX_FAILED:
        _FAILED.clear()
    _FAILED.add(key)


def _create(backend: Any, model: str, head: dict, contents: list, settings: CacheSettings,
            now: float) -> tuple[Optional[_Cache], str, int]:
    """``POST {base}/cachedContents``: ``(the new cache, "", 0)``, or ``(None,
    why, unnamed)`` — ``unnamed`` the estimated tokens of a cache Google may
    have made that xlii cannot name (the answer lost after the request went
    out, or a 200 with no readable name), 0 when none was made."""
    from xlii.gemini_native import _transport_errors, api_base

    payload: dict[str, Any] = {"model": f"models/{_model_name(model)}", **copy.deepcopy(head)}
    if contents:
        payload["contents"] = copy.deepcopy(contents)
    payload["ttl"] = f"{int(settings.ttl_s)}s"
    payload["displayName"] = f"xlii {str(getattr(backend, 'label', '') or 'gemini')[:40]}"
    try:
        resp = backend.client.post(f"{api_base(backend.base_url)}/cachedContents",
                                   headers=backend._headers(), json=payload,
                                   timeout=_CREATE_TIMEOUT_S)
    except Exception as e:  # noqa: BLE001 — a create that never answered: plain request
        connect, timeouts, transport = _transport_errors()
        if isinstance(e, timeouts + transport) and not isinstance(e, connect):
            # past the connect phase: the request may have reached Google
            return None, f"create unanswered ({type(e).__name__})", _estimate(head, contents)
        return None, f"create failed ({type(e).__name__})", 0
    status = int(getattr(resp, "status_code", 0) or 0)
    if status != 200:
        return None, f"create refused ({status})", 0
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001 — an unreadable answer is no cache xlii can name
        return None, "create answer unreadable", _estimate(head, contents)
    name = str((data or {}).get("name") or "") if isinstance(data, dict) else ""
    if not _NAME_RE.fullmatch(name):
        return None, "create answer named no cache", _estimate(head, contents)
    try:
        tokens = int(((data.get("usageMetadata") or {}).get("totalTokenCount")) or 0)
    except (TypeError, ValueError):
        tokens = 0
    if tokens <= 0:
        tokens = _estimate(head, contents)
    expires = _expiry(data.get("expireTime"), now + settings.ttl_s)
    return _Cache(name=name, brain=(), head="", prefix="", count=0, tokens=tokens,
                  expires=min(expires, now + settings.ttl_s)), "", 0


def _delete(backend: Any, name: str) -> None:
    """``DELETE {base}/<name>``, best effort: its TTL bounds it anyway."""
    if not _NAME_RE.fullmatch(name or ""):
        return
    try:
        from xlii.gemini_native import api_base

        backend.client.delete(f"{api_base(backend.base_url)}/{name}", headers=backend._headers(),
                              timeout=_DELETE_TIMEOUT_S)
    except Exception:  # noqa: BLE001 — expiry removes it; nothing else to do
        pass


def forget(backend: Any, model: str, cache: _Cache) -> None:
    """A request naming ``cache`` was refused: drop it from the registry,
    never offer it again, and delete it (best effort)."""
    brain = _brain(backend, model)
    with _LOCK:
        live = _LIVE.get(brain, [])
        if cache in live:
            live.remove(cache)
        _remember_failed((brain, cache.head, cache.prefix))
    _delete(backend, cache.name)


def claim_storage(backend: Any, model: str) -> float:
    """The storage (token-hours) of this brain's caches that no completed
    call has billed yet, now counted as billed: the call that completes names
    it on its usage (``xlii_cache_storage_token_hours``). 0.0 when none."""
    brain = _brain(backend, model)
    with _LOCK:
        return _UNBILLED.pop(brain, 0.0)


def live_caches(backend: Any, model: str) -> list[_Cache]:
    """This brain's caches the registry holds (tests, doctor)."""
    with _LOCK:
        return list(_LIVE.get(_brain(backend, model), []))


def clear() -> None:
    """Forget every cache, failure and unbilled storage (tests). Nothing is
    deleted remotely."""
    with _LOCK:
        _LIVE.clear()
        _FAILED.clear()
        _UNBILLED.clear()
