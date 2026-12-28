"""What each Claude model accepts — the one table (anthropic-parity P2b-2).

The request knobs a provider row or a tier row may set for an
``anthropic_native`` brain — ``thinking``, ``effort``, ``thinking_display``,
``max_tokens`` — and the row's ``temperature``, checked against the model
before anything is sent. Taken from the claude-api skill (SKILL.md § Thinking
& Effort, the per-model table; ``shared/models.md`` for the output caps;
``shared/model-migration.md`` for forced ``tool_choice`` and
``thinking.display``). Ids match KNOWN ids only (:func:`known_id`, shared
with ``chat_backend.MID_SYSTEM_MODELS``): a row's exact id, or that id with a
dated snapshot (``-20251101``, Vertex ``@20251101``), a Bedrock version
(``-v1:0``) or the ``[1m]`` context tag — so ``claude-opus-5`` never stands
for a future ``claude-opus-5-8``, which is unknown until it gets a row.

A model with no row is not guessed at: knobs the owner set are sent as
written, nothing is added by default, and nothing is refused.

Nothing here imports the SDK or the rest of the kernel; the provider-row
parser (``chat_backend``), the tier table (``chat_tiers``) and the adapter
(``anthropic_native``) all read this table, so a refusal names the same knob
in all three places.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from xlii.brain_knobs import (
    EFFORT_LEVELS as EFFORT_LEVELS,
)
from xlii.brain_knobs import (
    KNOBS as KNOBS,
)
from xlii.brain_knobs import (
    THINKING_DISPLAYS as THINKING_DISPLAYS,
)
from xlii.brain_knobs import (
    THINKING_MODES as THINKING_MODES,
)
from xlii.brain_knobs import (
    knob_value_problem as knob_value_problem,
)

_ALL = EFFORT_LEVELS
_NO_XHIGH = ("low", "medium", "high", "max")   # xhigh arrived with Opus 4.7


@dataclass(frozen=True)
class ModelCaps:
    """One model family's request surface."""

    family: str
    thinking: tuple[str, ...]      # modes a row may set ("adaptive", "off")
    thinking_default: str          # what omitting ``thinking`` runs
    effort: tuple[str, ...]        # accepted ``output_config.effort`` levels; () = none
    effort_default: str            # the API's default level ("" = no effort)
    sampling: bool                 # temperature / top_p / top_k accepted
    forced_tool_choice: bool       # tool_choice any / tool accepted (xlii never sends it)
    display: bool                  # ``thinking.display`` accepted
    max_output: Optional[int]      # the output cap; thinking counts against it
    # Opus 5: thinking off is accepted only at this effort or below.
    off_max_effort: str = ""
    note: str = ""                 # why a mode is refused, for the refusal text


def _row(family: str, **kw: Any) -> ModelCaps:
    return ModelCaps(family=family, **kw)


_FABLE_51 = dict(thinking=("adaptive",), thinking_default="adaptive", effort=_ALL,
                 effort_default="high", sampling=False, forced_tool_choice=False,
                 display=True, max_output=128_000,
                 note="thinking is always on; lower effort instead")
_FABLE_5 = {**_FABLE_51, "forced_tool_choice": True}
_OPUS_48 = dict(thinking=("adaptive", "off"), thinking_default="off", effort=_ALL,
                effort_default="high", sampling=False, forced_tool_choice=True,
                display=True, max_output=128_000)
_GEN_46 = dict(thinking=("adaptive", "off"), thinking_default="off", effort=_NO_XHIGH,
               effort_default="high", sampling=True, forced_tool_choice=True,
               display=False, max_output=128_000)
_BUDGET_ONLY = dict(thinking=("off",), thinking_default="off", effort=(),
                    effort_default="", sampling=True, forced_tool_choice=True,
                    display=False, max_output=None,
                    note="this model thinks only with budget_tokens, which xlii does not send")

MODEL_CAPS: tuple[ModelCaps, ...] = (
    _row("claude-fable-5-1", **_FABLE_51),
    _row("claude-mythos-5-1", **_FABLE_51),
    _row("claude-fable-5", **_FABLE_5),
    _row("claude-mythos-5", **_FABLE_5),
    _row("claude-opus-5-5", **{**_FABLE_51, "effort_default": "medium"}),
    _row("claude-opus-5", thinking=("adaptive", "off"), thinking_default="adaptive",
         effort=_ALL, effort_default="high", sampling=False, forced_tool_choice=True,
         display=True, max_output=128_000, off_max_effort="high"),
    _row("claude-opus-4-8", **_OPUS_48),
    _row("claude-opus-4-7", **_OPUS_48),
    # jam-brains J1 (claude-api skill, model table cached 2026-11-03): the
    # rungs of the stock Anthropic ladder. Sonnet 5.5 refuses thinking
    # disabled (off is ``between_tools``, which xlii does not send); Haiku 5.5
    # takes off at effort high or below and defaults to medium effort.
    _row("claude-sonnet-5-5", **{**_FABLE_51, "note":
         "thinking off is between_tools on this model, which xlii does not send; "
         "lower effort instead"}),
    _row("claude-haiku-5-5", thinking=("adaptive", "off"), thinking_default="adaptive",
         effort=_ALL, effort_default="medium", sampling=False, forced_tool_choice=True,
         display=True, max_output=128_000, off_max_effort="high"),
    _row("claude-sonnet-5", **{**_OPUS_48, "thinking_default": "adaptive"}),
    _row("claude-opus-4-6", **_GEN_46),
    _row("claude-sonnet-4-6", **_GEN_46),
    _row("claude-opus-4-5", **{**_BUDGET_ONLY, "effort": ("low", "medium", "high"),
                               "effort_default": "high"}),
    _row("claude-haiku-4-5", **{**_BUDGET_ONLY, "max_output": 64_000}),
    _row("claude-sonnet-4-5", **_BUDGET_ONLY),
    _row("claude-opus-4-1", **_BUDGET_ONLY),
    _row("claude-opus-4-0", **_BUDGET_ONLY),
    _row("claude-sonnet-4-0", **_BUDGET_ONLY),
    _row("claude-opus-4-20250514", **_BUDGET_ONLY),
    _row("claude-sonnet-4-20250514", **_BUDGET_ONLY),
    _row("claude-3-haiku-20240307", **_BUDGET_ONLY),
)

# What may follow a known id: a dated snapshot (``-20251101`` / Vertex
# ``@20251101``), a Bedrock version (``-v1:0``), the ``[1m]`` context tag.
_ID_SUFFIX = re.compile(r"(?:[-@]\d{8})?(?:-v\d+(?::\d+)?)?(?:\[1m\])?")


def known_id(model: str, ids: Any) -> Optional[str]:
    """The entry of ``ids`` that ``model`` names — its exact id, or the id
    plus a snapshot / version / context suffix — or None. A platform prefix
    before ``claude-`` (``anthropic.``, ``us.anthropic.``) is ignored. A
    guessed future id (``claude-opus-5-8``) names nothing."""
    m = str(model or "").strip().lower()
    at = m.find("claude-")
    if at < 0:
        return None
    m = m[at:]
    for known in ids:
        if m.startswith(known) and _ID_SUFFIX.fullmatch(m[len(known):]):
            return known
    return None


_BY_FAMILY = {c.family: c for c in MODEL_CAPS}


def model_caps(model: str) -> Optional[ModelCaps]:
    """The row for ``model`` (see :func:`known_id`), or None for a model the
    table does not know."""
    family = known_id(model, _BY_FAMILY)
    return _BY_FAMILY.get(family) if family else None


def _effort_rank(level: str) -> int:
    return EFFORT_LEVELS.index(level) if level in EFFORT_LEVELS else -1


def effective_thinking(
    model: str, thinking: Optional[str], temperature: Optional[float] = None,
) -> Optional[str]:
    """The thinking mode a request runs: the knob when set; else off when the
    row pins a sampling parameter (thinking does not take one — a Sonnet 4.6
    row with ``temperature`` keeps running as it did); else adaptive wherever
    the model has it (sent explicitly — Opus 4.8 / 4.7 / 4.6 run without
    thinking when the field is omitted); else off. None for a model the table
    does not know and no knob."""
    if thinking:
        return thinking
    caps = model_caps(model)
    if caps is None:
        return None
    if temperature is not None and "off" in caps.thinking:
        return "off"
    return "adaptive" if "adaptive" in caps.thinking else "off"


def knob_problem(
    model: str,
    *,
    thinking: Optional[str] = None,
    effort: Optional[str] = None,
    thinking_display: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
) -> Optional[str]:
    """The first refusal for this combination on ``model``, naming the knob,
    or None when the model accepts it. Values are checked for their domain
    first; a model the table does not know is refused nothing else."""
    for knob, value in (("thinking", thinking), ("effort", effort),
                        ("thinking_display", thinking_display), ("max_tokens", max_tokens)):
        problem = knob_value_problem(knob, value)
        if problem:
            return problem
    if thinking == "adaptive" and temperature is not None:
        return ("temperature with thinking: adaptive is refused — thinking takes no "
                "sampling parameter; drop one of them from the row")
    caps = model_caps(model)
    if caps is None:
        return None
    if thinking and thinking not in caps.thinking:
        why = f" — {caps.note}" if caps.note else ""
        return f"thinking: {thinking} is refused by {model}{why}"
    if effort:
        if not caps.effort:
            return f"effort is refused by {model} — it takes no effort level"
        if effort not in caps.effort:
            return (f"effort: {effort} is refused by {model} — it takes "
                    f"{', '.join(caps.effort)}")
    mode = effective_thinking(model, thinking, temperature)
    if (mode == "off" and caps.off_max_effort and effort
            and _effort_rank(effort) > _effort_rank(caps.off_max_effort)):
        return (f"thinking: off with effort: {effort} is refused by {model} — "
                f"thinking can be off only at effort {caps.off_max_effort} or below")
    if thinking_display:
        if not caps.display:
            return f"thinking_display is refused by {model} — it takes no display setting"
        if mode != "adaptive":
            return "thinking_display needs thinking on (adaptive)"
    if temperature is not None and not caps.sampling:
        return (f"temperature is refused by {model} — it rejects sampling "
                "parameters (temperature, top_p, top_k); take it off the row")
    if max_tokens is not None and caps.max_output is not None and max_tokens > caps.max_output:
        return (f"max_tokens: {max_tokens} is over {model}'s output cap of "
                f"{caps.max_output:,} (thinking counts against it)")
    return None


def thinking_param(
    model: str, thinking: Optional[str], thinking_display: Optional[str] = None,
    temperature: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """The request's ``thinking`` field, or None to omit it.

    Adaptive is sent explicitly wherever the model has it, so a model whose
    omitted default is no thinking (Opus 4.8 / 4.7 / 4.6, Sonnet 4.6) thinks.
    ``off`` is ``{"type": "disabled"}`` on a model that has both modes and is
    omitted on one that only thinks with ``budget_tokens``. ``display`` rides
    only when set: unset is the API's default, ``"omitted"``, on every model
    that takes the setting."""
    mode = effective_thinking(model, thinking, temperature)
    if mode is None:
        return None
    caps = model_caps(model)
    if mode == "adaptive":
        out: dict[str, Any] = {"type": "adaptive"}
        if thinking_display:
            out["display"] = thinking_display
        return out
    if caps is None or "adaptive" in caps.thinking:
        return {"type": "disabled"}
    return None


# List prices, USD per million tokens (claude-api skill, model table cached
# 2026-11-03; cache reads at 0.1× input where the table names none). For an
# ESTIMATE before a jam runs (jam-brains J3) — the ledger bills only the
# owner's own pricing, as before. Haiku 5.5's rate steps up past 100K tokens.
LIST_RATES: dict[str, dict[str, float]] = {
    "claude-opus-5-5": {"input_per_million": 4.00, "output_per_million": 20.00,
                        "cached_input_per_million": 0.20},
    "claude-opus-5": {"input_per_million": 5.00, "output_per_million": 25.00,
                      "cached_input_per_million": 0.50},
    "claude-sonnet-5-5": {"input_per_million": 2.00, "output_per_million": 10.00,
                          "cached_input_per_million": 0.10},
    "claude-sonnet-5": {"input_per_million": 2.00, "output_per_million": 10.00,
                        "cached_input_per_million": 0.20},
    "claude-haiku-5-5": {"input_per_million": 0.10, "output_per_million": 0.50,
                         "cached_input_per_million": 0.01,
                         "long_context_tokens": 100_000.0, "long_input_per_million": 0.50,
                         "long_output_per_million": 2.50},
}
LIST_RATES_READ = "2026-11-03 (claude-api skill model table) — an estimate's rate, not a bill"


def list_rates(model: str) -> Optional[dict[str, float]]:
    """Anthropic's list price for a known model id (see :func:`known_id`), or None."""
    family = known_id(model, LIST_RATES)
    return dict(LIST_RATES[family]) if family else None

