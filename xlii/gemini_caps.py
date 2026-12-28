"""What each Gemini model accepts — the one table (google-ecosphere G4).

The sibling of :mod:`xlii.anthropic_caps` for a ``gemini_native`` brain: the
request knobs a provider row or a tier row may set — ``thinking``,
``effort``, ``thinking_display``, ``max_tokens`` — and the row's
``temperature``, checked against the model before anything is sent, plus the
model's limits and Google's list price.

Two kinds of thinking control exist on the Gemini API (``generationConfig.
thinkingConfig``):

* **budget** (the 2.5 models): ``thinkingBudget`` in tokens; ``0`` turns
  thinking off where the model allows it, ``-1`` is dynamic (the model
  decides). ``effort`` maps to a budget — ``low`` 1,024, ``medium`` 8,192,
  ``high`` the model's largest — the same steps Google's OpenAI-compatible
  endpoint uses for ``reasoning_effort``.
* **level** (the 3.x and 4 models): ``thinkingLevel``; ``effort`` is sent as
  the level when the model has it. Thinking cannot be turned off.

``thinking_display: "summarized"`` sends ``includeThoughts: true`` — Google
returns thought summaries, which the adapter streams as ``reasoning_content``;
unset or ``"omitted"`` sends nothing and the adapter drops any thought text.
``max_tokens`` is ``maxOutputTokens``; thinking counts against it.

Facts are from Google's Gemini API docs (models, thinking, pricing pages) as
this table's author knew them in late 2025 — **not re-read on that build (no
network)**: every row says ``verify against live docs`` until the first live
run checks it (:data:`SOURCE`, :data:`READ`). The ``gemini-3.8-flash`` and
``gemini-4-argon`` rows, every row's long-context tier, cache storage rate and
explicit-cache minimum were read from the live models, thinking, caching and
pricing pages on 2026-10-28 (antigravity A0/A1, :data:`READ_LIVE`) — through a
summarising fetch, so they keep the ``verify`` mark too. Prices are USD per
million tokens at the list rate. The 2.5 Pro and 3 Pro rates step up for a
prompt past 200k tokens (the long-context tier: ``long_*`` on the row,
billed by ``cost.estimate_cost``), and the 3.8 Flash and 4 Argon list prices
change on a date (``price_steps``: :func:`list_rates` names the rate of the
day it is asked).

Ids map to a row by FAMILY (:func:`known_id`, review M2): ``gemini-2.5-`` or
``gemini-3-`` then ``pro`` / ``flash`` / ``flash-lite``, ``gemini-3.8-flash``
or ``gemini-4-`` then ``argon`` / ``carbon`` / ``neon`` / ``hydrogen``, then any suffix — a version (``-001``), a preview date
(``-preview-09-2025``), ``-latest``, the ``agy`` CLI's effort suffix
(``-high`` / ``-medium`` / ``-low``, xlii/agy_acp.py), an optional
``models/`` prefix. ``flash`` never stands for ``flash-lite``, and a suffix
naming another modality (``-image``, ``-tts``, ``-audio``, ``-live``,
``-embedding``) is no chat row. An id with no recognisable family
(``gemini-flash-latest``, a future ``gemini-3.5-pro``, ``gemini-4-`` with a
tier the table has no row for) is not guessed at: ``effort`` and ``thinking: off`` are
refused by name (budget or level is the family's, and a wrong guess is a 400
or a silent mis-setting); ``thinking: adaptive`` sends nothing,
``thinking_display`` and ``max_tokens`` go as written.

Explicit context caching (``cachedContents``, opt-in on the row, xlii/
gemini_cache.py) is offered only where Google's caching page names the model
and the table has its row (``explicit_cache_min`` > 0: 2.5 Pro, 2.5 Flash,
3.8 Flash); 4 Argon caches implicitly only. The page (read 2026-10-28) also
names 3.6 Flash and 3.1 Pro Preview, which have no row of their own here
(the ``gemini-3-pro-preview`` row carries 3.1 Pro Preview's prices, but its
id is not the page's, so it is not offered a cache until a live run checks
it). ``context_cache`` on any other model is refused by name
(:func:`explicit_cache_problem`).

Nothing here imports the rest of the kernel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from xlii.brain_knobs import knob_value_problem

SOURCE = "https://ai.google.dev/gemini-api/docs (models, thinking, pricing)"
READ = "2025-12, from the author's knowledge; not re-read on this build (no network) — verify against live docs"
READ_LIVE = ("2026-10-28, ai.google.dev/gemini-api/docs/{models,pricing,generate-content/thinking,"
             "generate-content/caching} through a summarising fetch — verify against live docs")
# The Gemini 4 Carbon / Neon / Hydrogen rows (jam-brains ladders, 2026-11-21).
# Read through a fetch of aistudio.google.com/docs/{models,pricing,thinking};
# the thinking page shows Gemini 4's thinking_level in Interactions API
# samples only, so the generateContent thinkingLevel mapping is the Argon
# row's, unchecked against a live call.
READ_LIVE_4 = ("2026-11-21, aistudio.google.com/docs/{models,pricing,thinking} through a "
               "summarising fetch — verify against live docs")

# Thinking control kinds.
BUDGET = "budget"
LEVEL = "level"

# effort → thinkingBudget on a budget model (Google's OpenAI-compat mapping
# of reasoning_effort; ``high`` is the model's largest budget).
_BUDGET_STEPS = {"low": 1_024, "medium": 8_192}

# The signature Google documents for a function call whose thought signature
# was lost (history from another model, a rebuilt round): the Gemini 3 models
# refuse a current-turn function call without one. Verify against live docs.
SKIP_SIGNATURE = "skip_thought_signature_validator"


@dataclass(frozen=True)
class ModelCaps:
    """One Gemini model's request surface, limits and list price."""

    family: str
    input_limit: int               # context window, tokens
    output_limit: int              # maxOutputTokens cap; thinking counts against it
    control: str                   # BUDGET | LEVEL
    can_disable: bool              # thinking off accepted
    thinking_default: str          # what omitting thinkingConfig runs ("dynamic" | "off" | "high" | "medium")
    budget_range: tuple[int, int] = (0, 0)   # BUDGET: the accepted thinkingBudget range (besides -1, and 0 when can_disable)
    levels: tuple[str, ...] = ()   # LEVEL: accepted thinkingLevel values that are xlii effort levels
    signatures_required: bool = False  # a current-turn function call needs its thought signature
    input_per_million: float = 0.0
    output_per_million: float = 0.0     # thinking tokens bill here too
    cached_per_million: float = 0.0
    # The long-context tier: a prompt past ``long_context_tokens`` bills every
    # token of the request (input, cached, output) at the ``long_*`` rates.
    # 0 = one rate whatever the prompt.
    long_context_tokens: int = 0
    long_input_per_million: float = 0.0
    long_output_per_million: float = 0.0
    long_cached_per_million: float = 0.0
    # Explicit context caching: storage per million cached tokens per hour of
    # TTL, and the smallest cache Google accepts (0 = no explicit caching).
    storage_per_million_hour: float = 0.0
    explicit_cache_min: int = 0
    no_cache_why: str = ""         # why there is no explicit cache, for the refusal text
    # A list price that changes on a date: (first day, ISO, input, output,
    # cached, storage) — the rate from that day on.
    price_steps: tuple[tuple[str, float, float, float, float], ...] = ()
    price_note: str = ""
    note: str = ""                 # why a mode is refused, for the refusal text
    verify: str = "verify against live docs"

    @property
    def efforts(self) -> tuple[str, ...]:
        """The xlii effort levels this model takes."""
        if self.control == LEVEL:
            return self.levels
        return ("low", "medium", "high")

    def effort_budget(self, effort: str) -> int:
        """``thinkingBudget`` for ``effort`` on a budget model."""
        if effort == "high":
            return self.budget_range[1]
        return max(self.budget_range[0], _BUDGET_STEPS[effort])

    def rates(self, today: Optional[str] = None) -> dict[str, float]:
        """The list price as a ``cost.clean_rates`` entry, on ``today``
        (ISO date; default the local date) — a dated step applies from its
        first day on. The long-context tier and the cache storage rate ride
        along where the row has them."""
        inp, out, cached, storage = (self.input_per_million, self.output_per_million,
                                     self.cached_per_million, self.storage_per_million_hour)
        day = today or date.today().isoformat()
        for first, s_in, s_out, s_cached, s_storage in self.price_steps:
            if day >= first:
                inp, out, cached, storage = s_in, s_out, s_cached, s_storage
        entry = {
            "input_per_million": inp,
            "output_per_million": out,
            "cached_input_per_million": cached,
        }
        if self.long_context_tokens:
            entry.update({
                "long_context_tokens": float(self.long_context_tokens),
                "long_input_per_million": self.long_input_per_million,
                "long_output_per_million": self.long_output_per_million,
                "long_cached_input_per_million": self.long_cached_per_million,
            })
        if storage:
            entry["cache_storage_per_million_hour"] = storage
        return entry


_1M = 1_048_576
_64K = 65_536
_200K = 200_000
_OVER_200K = "prompts past 200k tokens bill every token at the long-context tier"

MODEL_CAPS: tuple[ModelCaps, ...] = (
    ModelCaps("gemini-2.5-pro", _1M, _64K, BUDGET, can_disable=False,
              thinking_default="dynamic", budget_range=(128, 32_768),
              input_per_million=1.25, output_per_million=10.00, cached_per_million=0.125,
              long_context_tokens=_200K, long_input_per_million=2.50,
              long_output_per_million=15.00, long_cached_per_million=0.25,
              storage_per_million_hour=4.50, explicit_cache_min=2_048,
              price_note=_OVER_200K + " ($2.50 in / $15.00 out / $0.25 cached)",
              note="2.5 Pro always thinks (budget 128 or more); lower effort instead"),
    ModelCaps("gemini-2.5-flash", _1M, _64K, BUDGET, can_disable=True,
              thinking_default="dynamic", budget_range=(0, 24_576),
              input_per_million=0.30, output_per_million=2.50, cached_per_million=0.03,
              storage_per_million_hour=1.00, explicit_cache_min=2_048,
              price_note="text/image/video input; audio input is $1.00"),
    ModelCaps("gemini-2.5-flash-lite", _1M, _64K, BUDGET, can_disable=True,
              thinking_default="off", budget_range=(512, 24_576),
              input_per_million=0.10, output_per_million=0.40, cached_per_million=0.01,
              price_note="text/image/video input; audio input is $0.30"),
    ModelCaps("gemini-3-pro-preview", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="high", levels=("low", "high"), signatures_required=True,
              input_per_million=2.00, output_per_million=12.00, cached_per_million=0.20,
              long_context_tokens=_200K, long_input_per_million=4.00,
              long_output_per_million=18.00, long_cached_per_million=0.40,
              price_note=_OVER_200K + " ($4.00 in / $18.00 out / $0.40 cached)",
              note="Gemini 3 always thinks; lower effort instead"),
    ModelCaps("gemini-3-flash-preview", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="high", levels=("low", "medium", "high"),
              signatures_required=True,
              input_per_million=0.50, output_per_million=3.00, cached_per_million=0.05,
              price_note="text/image/video input",
              note="Gemini 3 always thinks (its lowest level, minimal, is not off); lower effort instead"),
    # antigravity A0 (read live 2026-10-28, READ_LIVE): the families agy's
    # model list names (xlii/agy_acp.py AGY_AVAILABLE_MODELS).
    ModelCaps("gemini-3.8-flash", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="medium", levels=("low", "medium", "high"),
              signatures_required=True,
              input_per_million=0.75, output_per_million=3.75, cached_per_million=0.075,
              storage_per_million_hour=0.50, explicit_cache_min=4_096,
              price_steps=(("2027-01-01", 1.50, 7.50, 0.15, 1.00),),
              price_note="list price through 2026-12-31; $1.50 in / $7.50 out / $0.15 cached from 2027-01-01",
              note="Gemini 3.8 Flash always thinks (minimal is refused); lower effort instead"),
    ModelCaps("gemini-4-argon", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="medium", levels=("low", "medium", "high"),
              signatures_required=True,
              input_per_million=2.00, output_per_million=10.00, cached_per_million=0.10,
              price_steps=(("2026-12-01", 4.00, 20.00, 0.20, 0.0),),
              price_note=("list price through 2026-11-30; $4.00 in / $20.00 out / $0.20 cached "
                          "from 2026-12-01; implicit caching only"),
              note="Gemini 4 always thinks (minimal is refused); lower effort instead",
              no_cache_why="Google caches 4 Argon implicitly only"),
    # READ_LIVE_4. Carbon: "our strongest reasoning model"; a non-streamed call
    # stops at 32,768 output tokens (65,536 streamed), as on Argon.
    ModelCaps("gemini-4-carbon", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="medium", levels=("low", "medium", "high"),
              signatures_required=True,
              input_per_million=2.00, output_per_million=10.00, cached_per_million=0.10,
              price_steps=(("2026-12-01", 4.00, 20.00, 0.20, 0.0),),
              price_note=("list price through 2026-11-30; $4.00 in / $20.00 out / $0.20 cached "
                          "from 2026-12-01; implicit caching only"),
              note="Gemini 4 always thinks (minimal is refused); lower effort instead",
              no_cache_why="Google caches 4 Carbon implicitly only"),
    # Neon: "frontier-level intelligence with fast end-to-end task completion";
    # takes xhigh, defaults to high.
    ModelCaps("gemini-4-neon", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="high", levels=("low", "medium", "high", "xhigh"),
              signatures_required=True,
              input_per_million=3.00, output_per_million=15.00, cached_per_million=0.15,
              price_note="implicit caching only",
              note="Gemini 4 always thinks (minimal is refused); lower effort instead",
              no_cache_why="Google caches 4 Neon implicitly only"),
    # Hydrogen: what the docs point new projects to; free tier on Standard;
    # takes xhigh, defaults to high.
    ModelCaps("gemini-4-hydrogen", _1M, _64K, LEVEL, can_disable=False,
              thinking_default="high", levels=("low", "medium", "high", "xhigh"),
              signatures_required=True,
              input_per_million=1.50, output_per_million=7.50, cached_per_million=0.075,
              price_note="implicit caching only; a free tier exists (its prompts train Google's models)",
              note="Gemini 4 always thinks (minimal is refused); lower effort instead",
              no_cache_why="Google caches 4 Hydrogen implicitly only"),
)

_BY_FAMILY = {c.family: c for c in MODEL_CAPS}
# (version, tier) → the row that speaks for every id of that family.
_FAMILY_ROWS = {
    ("2.5", "pro"): "gemini-2.5-pro",
    ("2.5", "flash"): "gemini-2.5-flash",
    ("2.5", "flash-lite"): "gemini-2.5-flash-lite",
    ("3", "pro"): "gemini-3-pro-preview",
    ("3", "flash"): "gemini-3-flash-preview",
    ("3.8", "flash"): "gemini-3.8-flash",
    ("4", "argon"): "gemini-4-argon",
    ("4", "carbon"): "gemini-4-carbon",
    ("4", "neon"): "gemini-4-neon",
    ("4", "hydrogen"): "gemini-4-hydrogen",
}
_FAMILY_RE = re.compile(
    r"^gemini-(2\.5|3\.8|3|4)-(pro|flash-lite|flash|argon|carbon|neon|hydrogen)"
    r"(?:-([a-z0-9][a-z0-9.-]*))?$")
# A suffix naming another modality: no chat row speaks for it.
_OTHER_MODALITY = re.compile(r"(?:^|-)(?:image|tts|audio|live|embedding|native)(?:-|$)")


def known_id(model: str) -> Optional[str]:
    """The row ``model`` belongs to — by family, any suffix (see the module
    doc) — or None."""
    m = str(model or "").strip().lower()
    if m.startswith("models/"):
        m = m[len("models/"):]
    hit = _FAMILY_RE.match(m)
    if not hit:
        return None
    # the alternation tries flash-lite before flash, so flash never takes "-lite"
    version, tier, suffix = hit.group(1), hit.group(2), hit.group(3) or ""
    if suffix and _OTHER_MODALITY.search(suffix):
        return None
    return _FAMILY_ROWS.get((version, tier))


def model_caps(model: str) -> Optional[ModelCaps]:
    """The row for ``model`` (see :func:`known_id`), or None."""
    family = known_id(model)
    return _BY_FAMILY.get(family) if family else None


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
    first (the same domains as Claude's: ``anthropic_caps``); a model the
    table does not know is refused nothing else. ``temperature`` is accepted
    by every Gemini model."""
    del temperature
    for knob, value in (("thinking", thinking), ("effort", effort),
                        ("thinking_display", thinking_display), ("max_tokens", max_tokens)):
        problem = knob_value_problem(knob, value)
        if problem:
            return problem
    if thinking == "off" and effort:
        return f"effort: {effort} with thinking: off is refused — effort is how much the model thinks"
    if thinking == "off" and thinking_display == "summarized":
        return "thinking_display: summarized needs thinking on"
    caps = model_caps(model)
    if caps is None:
        why = ("no caps row for this model id — gemini_caps knows the gemini-2.5 and "
               "gemini-3 pro / flash / flash-lite families, gemini-3.8-flash and "
               "gemini-4-argon / carbon / neon / hydrogen; name one, or drop the knob")
        if effort:
            return f"effort is refused for {model} — {why}"
        if thinking == "off":
            return f"thinking: off is refused for {model} — {why}"
        return None
    if thinking == "off" and not caps.can_disable:
        why = f" — {caps.note}" if caps.note else ""
        return f"thinking: off is refused by {model}{why}"
    if effort and effort not in caps.efforts:
        return f"effort: {effort} is refused by {model} — it takes {', '.join(caps.efforts)}"
    if max_tokens is not None and max_tokens > caps.output_limit:
        return (f"max_tokens: {max_tokens} is over {model}'s output cap of "
                f"{caps.output_limit:,} (thinking counts against it)")
    return None


def thinking_config(
    model: str,
    *,
    thinking: Optional[str] = None,
    effort: Optional[str] = None,
    thinking_display: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """``generationConfig.thinkingConfig`` for these knobs, or None to send
    none (the model's own default). Call after :func:`knob_problem` passed."""
    caps = model_caps(model)
    out: dict[str, Any] = {}
    if caps is not None:              # an unknown id: knob_problem refused effort and off
        if thinking == "off":
            out["thinkingBudget"] = 0
        elif effort:
            if caps.control == BUDGET:
                out["thinkingBudget"] = caps.effort_budget(effort)
            else:
                out["thinkingLevel"] = effort
        elif thinking == "adaptive" and caps.control == BUDGET:
            out["thinkingBudget"] = -1          # dynamic: the model decides
    if thinking_display == "summarized":
        out["includeThoughts"] = True
    return out or None


def list_rates(model: str, today: Optional[str] = None) -> Optional[dict[str, float]]:
    """Google's list price for ``model`` as a pricing entry (on ``today``,
    ISO; default the local date), or None."""
    caps = model_caps(model)
    return caps.rates(today) if caps is not None else None


def explicit_caching_families() -> tuple[str, ...]:
    """The rows that take an explicit context cache."""
    return tuple(c.family for c in MODEL_CAPS if c.explicit_cache_min)


def explicit_cache_problem(model: str) -> Optional[str]:
    """Why ``context_cache`` is refused for ``model``, or None when the model
    takes an explicit cache."""
    caps = model_caps(model)
    offered = ", ".join(explicit_caching_families())
    if caps is None:
        return (f"context_cache is refused for {model} — no caps row for this model id; "
                f"explicit caching is offered on {offered}")
    if not caps.explicit_cache_min:
        why = caps.no_cache_why or "Google's caching page does not name it for explicit caching"
        return (f"context_cache is refused by {model} — {why}; "
                f"explicit caching is offered on {offered}")
    return None


def caps_line(model: str) -> str:
    """One line for doctor and ``/gigwork ls``: limits, thinking, price."""
    caps = model_caps(model)
    if caps is None:
        return ("no caps row for this model id — effort and thinking: off are refused "
                "until it names a known family (verify the id against live docs)")
    if caps.control == BUDGET:
        lo, hi = caps.budget_range
        think = f"thinking budget {lo:,}–{hi:,}" + ("; 0 turns it off" if caps.can_disable and lo else "")
    else:
        think = f"thinking level {'/'.join(caps.levels)}"
    rates = caps.rates()
    long = ""
    if caps.long_context_tokens:
        long = (f" · past {caps.long_context_tokens // 1000}k "
                f"${caps.long_input_per_million:g}/${caps.long_output_per_million:g}")
    cache = (f" · explicit cache from {caps.explicit_cache_min:,} tokens"
             if caps.explicit_cache_min else " · no explicit cache")
    return (f"{caps.input_limit:,} in / {caps.output_limit:,} out · {think} · "
            f"${rates['input_per_million']:g}/${rates['output_per_million']:g} per M "
            f"(cached ${rates['cached_input_per_million']:g}) list{long}{cache}, {caps.verify}")
