"""What each OpenAI model accepts — the one table (provider-neutrality P3).

The sibling of :mod:`xlii.anthropic_caps` and :mod:`xlii.gemini_caps` for an
``openai_native`` brain: context windows, output caps, ``reasoning_effort``
levels, ``max_completion_tokens`` vs ``max_tokens``, sampling-parameter rules,
vision support, and dated list pricing (USD per million tokens).

Nothing here imports the OpenAI SDK or the rest of the kernel (only
:mod:`xlii.brain_knobs`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from xlii.brain_knobs import knob_value_problem

SOURCE = "https://platform.openai.com/docs/models"
READ = "2026-11-29 — verify against live OpenAI docs/pricing"

_EFFORT_STD = ("low", "medium", "high")
_EFFORT_XHIGH = ("low", "medium", "high", "xhigh")


@dataclass(frozen=True)
class ModelCaps:
    """One OpenAI model family's request surface and limits."""

    family: str
    input_limit: int
    max_output: int
    effort: tuple[str, ...]
    effort_default: str
    sampling: bool                     # whether temperature is accepted
    uses_max_completion_tokens: bool   # True on o-series and gpt-5*
    supports_vision: bool = True
    input_per_million: float = 0.0
    output_per_million: float = 0.0
    cached_per_million: float = 0.0
    note: str = ""


MODEL_CAPS: tuple[ModelCaps, ...] = (
    ModelCaps(
        "gpt-5.3", 400_000, 128_000, _EFFORT_XHIGH, "high",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=2.00, output_per_million=12.00, cached_per_million=0.20,
    ),
    ModelCaps(
        "gpt-5.2", 400_000, 128_000, _EFFORT_XHIGH, "high",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=1.75, output_per_million=14.00, cached_per_million=0.175,
    ),
    ModelCaps(
        "gpt-5-mini", 400_000, 128_000, _EFFORT_STD, "medium",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=0.25, output_per_million=2.00, cached_per_million=0.025,
    ),
    ModelCaps(
        "gpt-5-nano", 400_000, 128_000, _EFFORT_STD, "low",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=0.05, output_per_million=0.40, cached_per_million=0.005,
    ),
    ModelCaps(
        "gpt-5", 400_000, 128_000, _EFFORT_STD, "medium",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=1.25, output_per_million=10.00, cached_per_million=0.125,
    ),
    ModelCaps(
        "o4-mini", 200_000, 100_000, _EFFORT_STD, "medium",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=1.10, output_per_million=4.40, cached_per_million=0.275,
    ),
    ModelCaps(
        "o3-pro", 200_000, 100_000, _EFFORT_STD, "high",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=20.00, output_per_million=80.00, cached_per_million=5.00,
    ),
    ModelCaps(
        "o3-mini", 200_000, 100_000, _EFFORT_STD, "medium",
        sampling=False, uses_max_completion_tokens=True, supports_vision=False,
        input_per_million=1.10, output_per_million=4.40, cached_per_million=0.55,
    ),
    ModelCaps(
        "o3", 200_000, 100_000, _EFFORT_STD, "medium",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=2.00, output_per_million=8.00, cached_per_million=0.50,
    ),
    ModelCaps(
        "o1", 200_000, 100_000, _EFFORT_STD, "medium",
        sampling=False, uses_max_completion_tokens=True, supports_vision=True,
        input_per_million=15.00, output_per_million=60.00, cached_per_million=7.50,
    ),
    ModelCaps(
        "gpt-4.1-mini", 1_047_576, 32_768, (), "",
        sampling=True, uses_max_completion_tokens=False, supports_vision=True,
        input_per_million=0.40, output_per_million=1.60, cached_per_million=0.10,
    ),
    ModelCaps(
        "gpt-4.1-nano", 1_047_576, 32_768, (), "",
        sampling=True, uses_max_completion_tokens=False, supports_vision=True,
        input_per_million=0.10, output_per_million=0.40, cached_per_million=0.025,
    ),
    ModelCaps(
        "gpt-4.1", 1_047_576, 32_768, (), "",
        sampling=True, uses_max_completion_tokens=False, supports_vision=True,
        input_per_million=2.00, output_per_million=8.00, cached_per_million=0.50,
    ),
    ModelCaps(
        "gpt-4o-mini", 128_000, 16_384, (), "",
        sampling=True, uses_max_completion_tokens=False, supports_vision=True,
        input_per_million=0.15, output_per_million=0.60, cached_per_million=0.075,
    ),
    ModelCaps(
        "gpt-4o", 128_000, 16_384, (), "",
        sampling=True, uses_max_completion_tokens=False, supports_vision=True,
        input_per_million=2.50, output_per_million=10.00, cached_per_million=1.25,
    ),
)

_BY_FAMILY = {c.family: c for c in MODEL_CAPS}
_SNAPSHOT_RE = re.compile(r"(?:-\d{4}-\d{2}-\d{2}|-codex|-chat-latest|-latest|-preview)$")


def known_id(model: str, ids: Any = None) -> Optional[str]:
    """Match *model* to its family id (exact, or with snapshot/variant suffix)."""
    m = (model or "").strip().lower()
    if not m:
        return None
    if "/" in m:
        m = m.rsplit("/", 1)[-1]
    pool = _BY_FAMILY if ids is None else ids
    if m in pool:
        return m
    stripped = _SNAPSHOT_RE.sub("", m)
    if stripped in pool:
        return stripped
    # Longest family prefix match on hyphen boundary (e.g. gpt-5.3-codex-2026-01-01)
    best: Optional[str] = None
    for fam in pool:
        if m == fam or m.startswith(fam + "-"):
            if best is None or len(fam) > len(best):
                best = fam
    return best


def model_caps(model: str) -> Optional[ModelCaps]:
    fam = known_id(model)
    return _BY_FAMILY[fam] if fam else None


def uses_max_completion_tokens(model: str) -> bool:
    caps = model_caps(model)
    if caps is not None:
        return caps.uses_max_completion_tokens
    m = (model or "").strip().lower()
    if "/" in m:
        m = m.rsplit("/", 1)[-1]
    return (
        m.startswith("gpt-5")
        or m in ("o1", "o3", "o4")
        or m.startswith(("o1-", "o3-", "o4-"))
    )


def knob_problem(
    model: str,
    *,
    thinking: Optional[str] = None,
    effort: Optional[str] = None,
    thinking_display: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
) -> Optional[str]:
    """Validate request knobs for an ``openai_native`` brain; None if valid."""
    for knob, value in (
        ("thinking", thinking),
        ("effort", effort),
        ("thinking_display", thinking_display),
        ("max_tokens", max_tokens),
    ):
        problem = knob_value_problem(knob, value)
        if problem:
            return problem
    if thinking is not None:
        return (
            f"thinking is refused by openai_native ({model}) — "
            "OpenAI reasoning models use effort instead"
        )
    if thinking_display is not None:
        return (
            f"thinking_display is refused by openai_native ({model}) — "
            "not exposed on Chat Completions"
        )
    caps = model_caps(model)
    if caps is None:
        return None
    if effort:
        if not caps.effort:
            return f"effort is refused by {model} — it takes no reasoning_effort"
        if effort not in caps.effort:
            return f"effort: {effort} is refused by {model} — it takes {', '.join(caps.effort)}"
    if temperature is not None and not caps.sampling:
        return (
            f"temperature is refused by {model} — reasoning models reject sampling "
            "parameters; take temperature off the row"
        )
    if max_tokens is not None and max_tokens > caps.max_output:
        return (
            f"max_tokens: {max_tokens} is over {model}'s output cap of "
            f"{caps.max_output:,}"
        )
    return None


def list_rates(model: str) -> Optional[dict[str, float]]:
    """OpenAI's dated list price for *model*, or None if unknown."""
    caps = model_caps(model)
    if caps is None or not (caps.input_per_million or caps.output_per_million):
        return None
    out: dict[str, float] = {
        "input_per_million": caps.input_per_million,
        "output_per_million": caps.output_per_million,
    }
    if caps.cached_per_million:
        out["cached_input_per_million"] = caps.cached_per_million
    return out
