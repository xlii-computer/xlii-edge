"""What each Amazon Bedrock model accepts — the one table (bedrock-ecosphere B1).

The sibling of :mod:`xlii.anthropic_caps`, :mod:`xlii.gemini_caps`, and
:mod:`xlii.openai_caps` for a ``bedrock_native`` brain: context windows,
output limits, vision support, prompt-cache capabilities (``cachePoint``),
reasoning/effort rules, and dated list pricing (USD per million tokens).

Model IDs on Bedrock often carry a cross-region inference profile prefix
(``global.``, ``us.``, ``eu.``, ``apac.``, ``jp.``, ``au.``, ``us-gov.``) and
a trailing version suffix (``-v1:0``, ``-v2:0``, ``:0``). :func:`normalize_model_id`
strips the regional prefix so ``global.amazon.ergo-1.0``, ``us.amazon.ergo-1.0``,
and ``amazon.ergo-1.0`` all match the same capability row.

Facts and prices were recorded 2026-12-03 (AWS re:Invent 2026 launch of Amazon
Ergo-1.0 and published AWS Bedrock pricing) — verify against live AWS docs and
regional pricing on the first live run (:data:`SOURCE`, :data:`READ`).

Nothing here imports any SDK or the rest of the kernel (only
:mod:`xlii.brain_knobs`).
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from typing import Optional

from xlii.brain_knobs import knob_value_problem

SOURCE = "https://aws.amazon.com/bedrock/pricing/ · https://docs.aws.amazon.com/bedrock/"
READ = "2026-12-03 — verify against live AWS Bedrock docs/pricing"

DEFAULT_REGION = "us-east-1"
DEFAULT_MODEL = "global.amazon.ergo-1.0"

_REGION_RE = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d+$")
_GEO_PREFIX_RE = re.compile(r"^(?:global|us|eu|apac|jp|au|us-gov)\.", re.I)
_HOST_REGION_RE = re.compile(
    r"^bedrock-(?:runtime|mantle)\.([a-z]{2}(?:-[a-z]+)+-\d+)\.(?:amazonaws\.com|api\.aws)$",
    re.I,
)

_EFFORT_STD = ("low", "medium", "high")


def is_valid_region(region: str) -> bool:
    """True when *region* looks like an AWS region name (e.g. ``us-east-1``)."""
    return bool(_REGION_RE.fullmatch((region or "").strip().lower()))


def runtime_base_url(region: str = DEFAULT_REGION) -> str:
    """Converse / InvokeModel base URL for *region*."""
    r = (region or DEFAULT_REGION).strip().lower()
    if not is_valid_region(r):
        raise ValueError(f"invalid AWS region {region!r} (expected e.g. us-east-1, us-west-2)")
    return f"https://bedrock-runtime.{r}.amazonaws.com"


def mantle_base_url(region: str = DEFAULT_REGION) -> str:
    """Bedrock Mantle OpenAI-compatible base URL for *region*."""
    r = (region or DEFAULT_REGION).strip().lower()
    if not is_valid_region(r):
        raise ValueError(f"invalid AWS region {region!r} (expected e.g. us-east-1, us-west-2)")
    return f"https://bedrock-mantle.{r}.api.aws/v1"


def extract_region(base_url: str) -> str:
    """AWS region embedded in a Bedrock runtime/Mantle URL, or ``us-east-1``."""
    try:
        host = (urllib.parse.urlsplit((base_url or "").strip()).hostname or "").lower()
    except ValueError:
        return DEFAULT_REGION
    m = _HOST_REGION_RE.match(host)
    return m.group(1).lower() if m else DEFAULT_REGION


def normalize_model_id(model: str) -> str:
    """Strip cross-region inference prefix (``global.``, ``us.``, …) and lowercase."""
    m = (model or "").strip().lower()
    m = _GEO_PREFIX_RE.sub("", m, count=1)
    return m


@dataclass(frozen=True)
class ModelCaps:
    """One Amazon Bedrock model family's request surface, limits, and list price."""

    family: str
    input_limit: int
    output_limit: int
    supports_vision: bool = False
    supports_cache_point: bool = False
    supports_cache_ttl_1h: bool = False
    supports_reasoning: bool = False
    can_disable_thinking: bool = False
    effort: tuple[str, ...] = ()
    sampling: bool = True
    input_per_million: float = 0.0
    output_per_million: float = 0.0
    cached_per_million: float = 0.0
    cache_write_per_million: float = 0.0
    note: str = ""
    verify: str = "verify against live AWS Bedrock docs"

    def rates(self) -> dict[str, float]:
        """List pricing as a ``cost.clean_rates`` dict."""
        out: dict[str, float] = {}
        if self.input_per_million > 0:
            out["input_per_million"] = self.input_per_million
        if self.output_per_million > 0:
            out["output_per_million"] = self.output_per_million
        if self.cached_per_million > 0:
            out["cached_per_million"] = self.cached_per_million
        if self.cache_write_per_million > 0:
            out["cache_write_per_million"] = self.cache_write_per_million
        return out


# Ordered longest/most-specific prefix first within each vendor family.
MODEL_CAPS: tuple[ModelCaps, ...] = (
    # Amazon Frontier Model Research (FMR) — Ergo (re:Invent Dec 1, 2026)
    # 1.1T total / 55B active MoE, text-only, 1M context, 128K max output.
    # $1.00 / 1M input, $0.03 / 1M cached input, $3.00 / 1M output.
    ModelCaps(
        "amazon.ergo-1.0",
        input_limit=1_048_576,
        output_limit=131_072,
        supports_vision=False,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=True,
        can_disable_thinking=False,
        effort=_EFFORT_STD,
        sampling=True,
        input_per_million=1.00,
        output_per_million=3.00,
        cached_per_million=0.03,
        cache_write_per_million=1.00,
        note="Amazon Ergo-1.0 (text-only MoE reasoning/coding model; always reasons)",
    ),
    # Amazon Nova family
    ModelCaps(
        "amazon.nova-premier",
        input_limit=1_000_000,
        output_limit=32_000,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=True,
        can_disable_thinking=True,
        effort=_EFFORT_STD,
        sampling=True,
        input_per_million=2.50,
        output_per_million=12.50,
        cached_per_million=0.625,
        cache_write_per_million=2.50,
        note="Amazon Nova Premier",
    ),
    ModelCaps(
        "amazon.nova-pro",
        input_limit=300_000,
        output_limit=5_120,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=False,
        can_disable_thinking=False,
        effort=(),
        sampling=True,
        input_per_million=0.80,
        output_per_million=3.20,
        cached_per_million=0.20,
        cache_write_per_million=0.80,
        note="Amazon Nova Pro",
    ),
    ModelCaps(
        "amazon.nova-lite",
        input_limit=300_000,
        output_limit=5_120,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=False,
        can_disable_thinking=False,
        effort=(),
        sampling=True,
        input_per_million=0.06,
        output_per_million=0.24,
        cached_per_million=0.015,
        cache_write_per_million=0.06,
        note="Amazon Nova Lite",
    ),
    ModelCaps(
        "amazon.nova-micro",
        input_limit=128_000,
        output_limit=5_120,
        supports_vision=False,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=False,
        can_disable_thinking=False,
        effort=(),
        sampling=True,
        input_per_million=0.035,
        output_per_million=0.14,
        cached_per_million=0.00875,
        cache_write_per_million=0.035,
        note="Amazon Nova Micro (text-only)",
    ),
    # Anthropic Claude on Bedrock (supports 5m and 1h cachePoint TTL)
    ModelCaps(
        "anthropic.claude-opus-4",
        input_limit=1_000_000,
        output_limit=64_000,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=True,
        supports_reasoning=True,
        can_disable_thinking=True,
        effort=_EFFORT_STD,
        sampling=True,
        input_per_million=15.00,
        output_per_million=75.00,
        cached_per_million=1.50,
        cache_write_per_million=18.75,
        note="Claude Opus 4.x on Bedrock",
    ),
    ModelCaps(
        "anthropic.claude-sonnet-4",
        input_limit=1_000_000,
        output_limit=64_000,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=True,
        supports_reasoning=True,
        can_disable_thinking=True,
        effort=_EFFORT_STD,
        sampling=True,
        input_per_million=3.00,
        output_per_million=15.00,
        cached_per_million=0.30,
        cache_write_per_million=3.75,
        note="Claude Sonnet 4.x on Bedrock",
    ),
    ModelCaps(
        "anthropic.claude-haiku-4",
        input_limit=200_000,
        output_limit=16_384,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=True,
        supports_reasoning=True,
        can_disable_thinking=True,
        effort=_EFFORT_STD,
        sampling=True,
        input_per_million=1.00,
        output_per_million=5.00,
        cached_per_million=0.10,
        cache_write_per_million=1.25,
        note="Claude Haiku 4.x on Bedrock",
    ),
    ModelCaps(
        "anthropic.claude-3-7-sonnet",
        input_limit=200_000,
        output_limit=64_000,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=True,
        can_disable_thinking=True,
        effort=_EFFORT_STD,
        sampling=True,
        input_per_million=3.00,
        output_per_million=15.00,
        cached_per_million=0.30,
        cache_write_per_million=3.75,
        note="Claude 3.7 Sonnet on Bedrock",
    ),
    ModelCaps(
        "anthropic.claude-3-5-sonnet",
        input_limit=200_000,
        output_limit=8_192,
        supports_vision=True,
        supports_cache_point=True,
        supports_cache_ttl_1h=False,
        supports_reasoning=False,
        can_disable_thinking=False,
        effort=(),
        sampling=True,
        input_per_million=3.00,
        output_per_million=15.00,
        cached_per_million=0.30,
        cache_write_per_million=3.75,
        note="Claude 3.5 Sonnet on Bedrock",
    ),
    # Meta Llama on Bedrock
    ModelCaps(
        "meta.llama4-maverick",
        input_limit=1_000_000,
        output_limit=16_384,
        supports_vision=True,
        supports_cache_point=False,
        supports_reasoning=False,
        sampling=True,
        input_per_million=0.24,
        output_per_million=0.97,
        note="Meta Llama 4 Maverick on Bedrock",
    ),
    ModelCaps(
        "meta.llama4-scout",
        input_limit=3_500_000,
        output_limit=16_384,
        supports_vision=True,
        supports_cache_point=False,
        supports_reasoning=False,
        sampling=True,
        input_per_million=0.17,
        output_per_million=0.66,
        note="Meta Llama 4 Scout on Bedrock",
    ),
    ModelCaps(
        "meta.llama3-3-70b",
        input_limit=128_000,
        output_limit=8_192,
        supports_vision=False,
        supports_cache_point=False,
        supports_reasoning=False,
        sampling=True,
        input_per_million=0.72,
        output_per_million=0.72,
        note="Meta Llama 3.3 70B on Bedrock",
    ),
    # DeepSeek on Bedrock
    ModelCaps(
        "deepseek.r1",
        input_limit=128_000,
        output_limit=32_768,
        supports_vision=False,
        supports_cache_point=False,
        supports_reasoning=True,
        can_disable_thinking=False,
        effort=(),
        sampling=True,
        input_per_million=1.35,
        output_per_million=5.40,
        note="DeepSeek R1 on Bedrock (always reasons)",
    ),
    # Mistral on Bedrock
    ModelCaps(
        "mistral.mistral-large",
        input_limit=128_000,
        output_limit=8_192,
        supports_vision=False,
        supports_cache_point=False,
        supports_reasoning=False,
        sampling=True,
        input_per_million=2.00,
        output_per_million=6.00,
        note="Mistral Large on Bedrock",
    ),
)

_BY_FAMILY: dict[str, ModelCaps] = {c.family: c for c in MODEL_CAPS}


def known_families() -> tuple[str, ...]:
    """Every model family in :data:`MODEL_CAPS`."""
    return tuple(c.family for c in MODEL_CAPS)


def model_caps(model: str) -> Optional[ModelCaps]:
    """Match *model* (with or without regional prefix or ``-v1:0`` suffix) to
    its :class:`ModelCaps`, or None when unrecognized."""
    norm = normalize_model_id(model)
    if not norm:
        return None
    if norm in _BY_FAMILY:
        return _BY_FAMILY[norm]
    # Longest matching family prefix followed by end, `-`, `_`, `:`, or `.`
    best: Optional[ModelCaps] = None
    for caps in MODEL_CAPS:
        fam = caps.family
        if norm.startswith(fam) and (
            len(norm) == len(fam) or norm[len(fam)] in ("-", "_", ":", ".")
        ):
            if best is None or len(fam) > len(best.family):
                best = caps
    return best


# Alias matching gemini_caps.caps_for
caps_for = model_caps


def list_rates(model: str) -> Optional[dict[str, float]]:
    """Dated list pricing for *model* in ``cost.clean_rates`` shape, or None."""
    caps = model_caps(model)
    if caps is None:
        return None
    rates = caps.rates()
    return rates or None


def supports_cache_point(model: str) -> bool:
    """True when *model* is known to accept Converse ``cachePoint`` blocks."""
    caps = model_caps(model)
    return bool(caps and caps.supports_cache_point)


def knob_problem(
    model: str,
    *,
    thinking: Optional[str] = None,
    effort: Optional[str] = None,
    thinking_display: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
) -> Optional[str]:
    """Validate request knobs for a ``bedrock_native`` brain; None if valid."""
    for name, val in (
        ("thinking", thinking),
        ("effort", effort),
        ("thinking_display", thinking_display),
        ("max_tokens", max_tokens),
    ):
        err = knob_value_problem(name, val)
        if err:
            return err

    caps = model_caps(model)
    if max_tokens is not None and caps is not None and max_tokens > caps.output_limit:
        return (
            f"max_tokens {max_tokens:,} exceeds {caps.family}'s limit of "
            f"{caps.output_limit:,}"
        )
    if temperature is not None and caps is not None and not caps.sampling:
        return f"temperature is not accepted by {caps.family} on Bedrock"
    if thinking == "off":
        if caps is not None and not caps.can_disable_thinking:
            why = f" ({caps.note})" if caps.note else ""
            return f"thinking 'off' is not supported by {caps.family} on Bedrock{why}"
    if effort is not None:
        if caps is not None:
            if not caps.effort:
                return f"effort is not supported by {caps.family} on Bedrock"
            if effort not in caps.effort:
                return (
                    f"effort {effort!r} is not supported by {caps.family} on Bedrock "
                    f"(accepted: {', '.join(caps.effort)})"
                )
    if thinking == "off" and effort is not None:
        return "effort cannot be combined with thinking 'off'"
    return None
