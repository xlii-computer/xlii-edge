"""Per-turn cost estimation.

xAI pricing varies by model and changes over time, so XLI does not ship
hardcoded rates. Instead, fill in the per-model rates in your config:

    {
      "pricing": {
        "grok-4-1-fast-reasoning":     {
            "input_per_million":         0.50,
            "cached_input_per_million":  0.05,
            "output_per_million":        2.00,
        },
        "grok-4-1-fast-non-reasoning": {
            "input_per_million":         0.10,
            "cached_input_per_million":  0.01,
            "output_per_million":        0.40,
        }
      }
    }

(Values above are placeholders — verify against your xAI dashboard.)

`cached_input_per_million` is the rate for tokens served from xAI's
prompt cache. If omitted, defaults to 10% of `input_per_million` —
matching the standard OpenAI-compatible prompt-cache discount and a
reasonable approximation for xAI. Long agent turns frequently hit
80-95% cache, so leaving this off can over-state real cost by 4×+.

`estimate_cost` returns USD as a float, or None if no pricing data is
configured for the model in question. Callers should treat None as
"unknown — don't display a number."

`cache_write_input_per_million` is the rate for tokens WRITTEN to a 5-minute
prompt-cache entry, `cache_write_1h_input_per_million` the rate for a 1-hour
one (Anthropic bills a write above plain input). Both are optional and only
matter where a backend reports cache writes — today the anthropic_native
adapter, whose usage names how many tokens went to each TTL. Absent, writes
bill at Anthropic's published multiples of the input rate: 1.25× (5m), 2×
(1h); a 5m rate given alone prices 1h at that rate × 1.6 (2 / 1.25). Every
other path reports no writes and bills exactly as before.

A gigwork provider can carry its own rates in the same entry shape
(``gigwork.providers.<name>.pricing``); a turn on that provider bills against
them first and falls back to the model's row here (``effective_pricing``).

The long-context tier (antigravity A1, Google's pricing page 2026-10-28):
``long_context_tokens`` names a prompt size past which the whole call bills at
``long_input_per_million`` / ``long_output_per_million`` /
``long_cached_input_per_million`` — Gemini 2.5 Pro and 3 Pro charge every
token of a prompt over 200k at the higher rate, not just the tokens past it.
A long rate the entry leaves out bills at its plain rate. An entry without
``long_context_tokens`` bills exactly as before.

``cache_storage_per_million_hour`` prices an explicit context cache's storage
(Gemini ``cachedContents``: billed for the cached tokens over the TTL asked
for). Only a call that reports ``storage_token_hours`` pays it — today the
gemini_native adapter, on the first call on that brain to complete after the
cache was made (normally the call that made it; gemini_cache.claim_storage).
"""

from __future__ import annotations

import math
from typing import Any, Optional

_RATE_KEYS = ("input_per_million", "output_per_million", "cached_input_per_million",
              "cache_write_input_per_million", "cache_write_1h_input_per_million",
              "long_context_tokens", "long_input_per_million", "long_output_per_million",
              "long_cached_input_per_million", "cache_storage_per_million_hour")

# Anthropic's cache-write price as a multiple of the input rate, per TTL
# (prompt caching: "1.25× for 5-minute TTL, 2× for 1-hour TTL").
CACHE_WRITE_MULTIPLIER = {"5m": 1.25, "1h": 2.0}


def estimate_cost(
    pricing_table: dict,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    cache_writes: Optional[dict] = None,
    storage_token_hours: float = 0.0,
) -> Optional[float]:
    """Compute USD cost for a single completion call, accounting for prompt
    caching.

    `cached_tokens` is the subset of `prompt_tokens` that the provider
    reported as served from prompt cache (xAI: usage.prompt_tokens_details
    .cached_tokens). It is billed at the lower `cached_input_per_million`
    rate; the remainder is billed at full `input_per_million`. If
    `cached_input_per_million` is missing from pricing_table, we default to
    10% of `input_per_million` (a sensible approximation that matches the
    OpenAI-compatible prompt-cache discount convention).

    `cache_writes` maps a TTL (``"5m"`` / ``"1h"``) to the tokens of
    `prompt_tokens` written to cache at it (anthropic-parity P1). Those tokens
    move off the plain input rate onto the TTL's write rate
    (:func:`cache_write_rate`) — never billed twice. None or empty bills
    exactly as before.

    A prompt past the entry's ``long_context_tokens`` bills the whole call at
    the long-context rates (:func:`tier_entry`). ``storage_token_hours`` —
    cached tokens × hours of an explicit cache this call created — bills at
    ``cache_storage_per_million_hour`` (0 when the entry has none).

    Returns None when the model isn't in pricing_table — that's the signal
    to the caller that we don't know the price and shouldn't fabricate one.
    """
    entry = pricing_table.get(model)
    if not entry:
        return None
    entry = tier_entry(entry, prompt_tokens)
    in_rate = float(entry.get("input_per_million", 0.0))
    out_rate = float(entry.get("output_per_million", 0.0))
    # Default cached rate to 10% of the input rate when not configured. The
    # explicit value should always win when present, including 0.0 (some
    # providers offer free cache reads).
    if "cached_input_per_million" in entry:
        cached_rate = float(entry["cached_input_per_million"])
    else:
        cached_rate = in_rate * 0.1

    # Defensive clamps — provider could in theory report cached > prompt;
    # treat that as "all cached" rather than negative uncached billing.
    cached_tokens = max(0, min(int(cached_tokens), int(prompt_tokens)))
    fresh_tokens = int(prompt_tokens) - cached_tokens

    write_cost = 0.0
    if cache_writes:
        for ttl, n in sorted(cache_writes.items()):
            # Writes are a share of the uncached remainder; clamp like reads.
            n = max(0, min(int(n or 0), fresh_tokens))
            if not n:
                continue
            rate = cache_write_rate(entry, str(ttl))
            fresh_tokens -= n
            write_cost += (n / 1_000_000.0) * rate

    # write_cost is 0.0 with no writes: (a + b) + 0.0 == a + b exactly, so a
    # path that reports none bills to the same float as before.
    total = (
        (fresh_tokens / 1_000_000.0) * in_rate
        + (cached_tokens / 1_000_000.0) * cached_rate
        + write_cost
        + (completion_tokens / 1_000_000.0) * out_rate
    )
    if storage_token_hours and storage_token_hours > 0:
        total += (float(storage_token_hours) / 1_000_000.0) * float(
            entry.get("cache_storage_per_million_hour", 0.0))
    return total


def tier_entry(entry: dict, prompt_tokens: int) -> dict:
    """``entry`` as it bills a call of ``prompt_tokens``: past its
    ``long_context_tokens`` the ``long_*`` rates replace input, output and
    cached (each one the entry names); else ``entry`` itself."""
    try:
        threshold = float(entry.get("long_context_tokens") or 0)
    except (TypeError, ValueError):
        return entry
    if threshold <= 0 or int(prompt_tokens) <= threshold:
        return entry
    out = dict(entry)
    for plain, long in (("input_per_million", "long_input_per_million"),
                        ("output_per_million", "long_output_per_million"),
                        ("cached_input_per_million", "long_cached_input_per_million")):
        if long in entry:
            out[plain] = entry[long]
    return out


def cache_write_rate(entry: dict, ttl: str) -> float:
    """USD per million tokens written to a ``ttl`` cache entry: the entry's
    own rate for that TTL; for 1h with only a 5m rate, that rate × 1.6 (the
    API's 2 / 1.25); else input × 1.25 (5m) / × 2 (1h)."""
    in_rate = float(entry.get("input_per_million", 0.0))
    five = entry.get("cache_write_input_per_million")
    if ttl == "1h":
        hour = entry.get("cache_write_1h_input_per_million")
        if hour is not None:
            return float(hour)
        if five is not None:
            return float(five) * CACHE_WRITE_MULTIPLIER["1h"] / CACHE_WRITE_MULTIPLIER["5m"]
        return in_rate * CACHE_WRITE_MULTIPLIER["1h"]
    if five is not None:
        return float(five)
    return in_rate * CACHE_WRITE_MULTIPLIER["5m"]


def _rate(value: Any) -> Optional[float]:
    """A non-negative finite number, else None (bools are not rates)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        out = float(value)
    except ValueError:
        return None
    if not math.isfinite(out) or out < 0:
        return None
    return out


def clean_rates(raw: Any) -> Optional[dict]:
    """A validated pricing entry (input + output required, cached and
    cache-write optional),
    or None when ``raw`` is absent or malformed. Unknown keys are dropped."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, float] = {}
    for key in _RATE_KEYS:
        if key not in raw:
            continue
        val = _rate(raw[key])
        if val is None:
            return None
        out[key] = val
    if "input_per_million" not in out or "output_per_million" not in out:
        return None
    return out


def parse_price_arg(text: str) -> dict:
    """``IN/OUT[/CACHED]`` (USD per million tokens, e.g. ``0.6/2.5``) → a
    pricing entry. Raises ValueError naming the expected form."""
    parts = [p.strip().lstrip("$") for p in str(text or "").split("/")]
    if len(parts) not in (2, 3) or not all(parts):
        raise ValueError(
            f"--price wants IN/OUT[/CACHED] in USD per million tokens "
            f"(e.g. 0.6/2.5); got {text!r}"
        )
    raw = dict(zip(_RATE_KEYS[:2], parts[:2]))
    if len(parts) == 3:
        raw["cached_input_per_million"] = parts[2]
    rates = clean_rates(raw)
    if rates is None:
        raise ValueError(
            f"--price rates must be numbers >= 0 (e.g. 0.6/2.5); got {text!r}"
        )
    return rates


def effective_pricing(
    pricing_table: dict, model: str, rates: Optional[dict] = None,
) -> dict:
    """The table a call bills against: ``rates`` (a gig provider's own
    pricing) for ``model`` first, ``pricing_table`` otherwise. No rates →
    ``pricing_table`` itself, so the home path is untouched."""
    if not rates or not model:
        return pricing_table
    return {**(pricing_table or {}), model: dict(rates)}


def format_rates(rates: Optional[dict]) -> str:
    """'$0.6/$2.5 per M' (cached appended when set), or 'unpriced'."""
    if not rates:
        return "unpriced"
    text = f"${rates['input_per_million']:g}/${rates['output_per_million']:g} per M"
    if "cached_input_per_million" in rates:
        text += f" (cached ${rates['cached_input_per_million']:g})"
    if "cache_write_input_per_million" in rates:
        text += f" (cache write ${rates['cache_write_input_per_million']:g})"
    if "cache_write_1h_input_per_million" in rates:
        text += f" (1h cache write ${rates['cache_write_1h_input_per_million']:g})"
    if rates.get("long_context_tokens"):
        text += (f" (past {int(rates['long_context_tokens']) // 1000}k: "
                 f"${rates.get('long_input_per_million', rates['input_per_million']):g}/"
                 f"${rates.get('long_output_per_million', rates['output_per_million']):g})")
    return text


def format_cost(usd: Optional[float]) -> str:
    """Compact USD string. None when pricing unknown; '<$0.001' for tiny."""
    if usd is None:
        return "?"
    if usd == 0:
        return "$0"
    if usd < 0.001:
        return "<$0.001"
    return f"${usd:.3f}"


def format_tokens(n: int) -> str:
    """Compact token count: '847 tok', '2.1k tok', '15.4k tok'."""
    if n < 1000:
        return f"{n} tok"
    return f"{n / 1000:.1f}k tok"
