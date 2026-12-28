"""Provider ladders — each brain's mode equivalences (proposals/jam-brains.md J1).

A ladder names the model (and request knobs) a provider means by each rung:
``fast`` (quick and cheap), ``expert`` (deeper reasoning), ``top`` (the
provider's best). The built-in chat tiers stand on a rung — ``fast`` on
``fast``, ``expert`` and (until J3) ``heavy`` on ``expert`` — so ``/tier fast``
on a Claude home runs Claude's fast model, not an xAI one.

Where a rung comes from, in order:

- ``row``   — the provider row's own ``rungs`` block in config
  (``gigwork.providers.<name>.rungs.<rung>``), parsed and checked by
  :func:`xlii.chat_backend.gig_providers`;
- ``stock`` — the stock ladder for the row's kind (:data:`STOCK_LADDERS`:
  ``anthropic_native``, ``gemini_native``);
- ``model`` — neither: the rung is the row's own ``model``, and every view
  that shows the ladder says so. Shown, never silent.

xAI is not a provider row: its ladder is the ``economy`` / ``reason`` model
profiles (``xlii.model_profiles``, owner overrides included), re-expressed —
``fast`` = economy's chat model, ``expert`` = reason's chat model, ``top`` =
reason's orchestrator model (source ``profile``).

Nothing here mints a backend; :func:`xlii.chat_backend.resolve_gig_backend`
takes a ``rung=`` and does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

RUNGS: tuple[str, ...] = ("fast", "expert", "top")

# Where a rung came from (see the module docstring).
FROM_ROW = "row"
FROM_STOCK = "stock"
FROM_MODEL = "model"
FROM_PROFILE = "profile"

# The stock ladders, by provider kind. A rung is a model plus the knobs a tier
# row carries (effort / thinking / thinking_display / max_tokens), checked
# against the model's caps table row (anthropic_caps / gemini_caps) when a
# backend is minted for it — over the provider row's own knobs, as a tier
# row's are.
#
# Anthropic: the current generation (claude-api skill, model table cached
# 2026-11-03) — Haiku 5.5 · Sonnet 5.5 at high effort · Opus 5.5 at xhigh.
# Gemini: the Gemini 4 family (gemini_caps READ_LIVE_4, 2026-11-21), on
# Google's own tier guidance (agy, relayed by the owner 2026-11-21: Fast
# hydrogen-low · Expert carbon-high · Heavy lead neon-xhigh) — Hydrogen at
# low · Carbon at high · Neon at xhigh. So heavy (J3: 4 × expert, merged on
# top) is four Carbon passes under a Neon lead, agy's Heavy pattern.
# agy's Workhorse tier (argon-high) has no rung; a row may declare it.
STOCK_LADDERS: dict[str, dict[str, dict[str, Any]]] = {
    "anthropic_native": {
        "fast": {"model": "claude-haiku-5-5"},
        "expert": {"model": "claude-sonnet-5-5", "effort": "high"},
        "top": {"model": "claude-opus-5-5", "effort": "xhigh"},
    },
    "gemini_native": {
        "fast": {"model": "gemini-4-hydrogen", "effort": "low"},
        "expert": {"model": "gemini-4-carbon", "effort": "high"},
        "top": {"model": "gemini-4-neon", "effort": "xhigh"},
    },
    "openai_native": {
        "fast": {"model": "gpt-5-mini", "effort": "low"},
        "expert": {"model": "gpt-5", "effort": "high"},
        "top": {"model": "gpt-5.3", "effort": "xhigh"},
    },
    "bedrock_native": {
        "fast": {"model": "us.amazon.nova-lite-v1:0"},
        "expert": {"model": "global.amazon.ergo-1.0"},
        "top": {"model": "global.amazon.ergo-1.0", "effort": "high"},
    },
}

# The xAI ladder: (profile, role slot) per rung.
XAI_LADDER: dict[str, tuple[str, str]] = {
    "fast": ("economy", "chat"),
    "expert": ("reason", "chat"),
    "top": ("reason", "orchestrator"),
}

RUNG_KNOBS = ("thinking", "effort", "thinking_display", "max_tokens")


@dataclass(frozen=True)
class Rung:
    """One rung of one provider's ladder."""

    name: str                 # fast | expert | top
    model: str
    source: str               # row | stock | model | profile
    knobs: dict = field(default_factory=dict, hash=False)

    def describe(self) -> str:
        """``claude-haiku-5-5`` / ``claude-sonnet-5-5 (effort high)`` /
        ``claude-sonnet-5 — the row's model``."""
        out = self.model or "?"
        if self.knobs:
            out += " (" + ", ".join(f"{k} {v}" for k, v in self.knobs.items()) + ")"
        if self.source == FROM_MODEL:
            out += " — the row's model"
        return out


def is_rung(name: Optional[str]) -> bool:
    return (name or "").strip().lower() in RUNGS


def parse_rungs(raw: Any, *, where: str) -> dict[str, dict[str, Any]]:
    """A row's ``rungs`` block as ``{rung: {"model": …, <knob>: …}}``, shape
    only (the knobs are checked against the model by the caller, which knows
    the row's kind). A rung may be a model id string or an object with
    ``model`` and knobs; an object with no ``model`` keeps the row's model.
    Raises ValueError naming ``where`` and the rung."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: rungs must be an object of {', '.join(RUNGS)}")
    out: dict[str, dict[str, Any]] = {}
    for name, spec in raw.items():
        key = str(name).strip().lower()
        if key not in RUNGS:
            raise ValueError(f"{where}.{name}: not a rung — the rungs are {', '.join(RUNGS)}")
        if isinstance(spec, str):
            spec = {"model": spec}
        if not isinstance(spec, dict):
            raise ValueError(f"{where}.{key}: expected a model id or an object")
        extra = sorted(set(spec) - {"model", *RUNG_KNOBS})
        if extra:
            raise ValueError(
                f"{where}.{key}: unknown field {extra[0]!r} — a rung takes model, "
                + ", ".join(RUNG_KNOBS)
            )
        model = spec.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip()):
            raise ValueError(f"{where}.{key}: model must be a model id")
        clean = {k: v for k, v in spec.items() if v is not None}
        if model is not None:
            clean["model"] = model.strip()
        out[key] = clean
    return out


def provider_ladder(provider: Any) -> dict[str, Rung]:
    """Every rung of a provider row's ladder: the row's own, else the stock
    ladder for its kind, else the row's model."""
    declared = getattr(provider, "rungs", None) or {}
    stock = STOCK_LADDERS.get(str(getattr(provider, "kind", "") or ""), {})
    row_model = str(getattr(provider, "model", "") or "")
    out: dict[str, Rung] = {}
    for name in RUNGS:
        if name in declared:
            spec, source = declared[name], FROM_ROW
        elif name in stock:
            spec, source = stock[name], FROM_STOCK
        else:
            out[name] = Rung(name, row_model, FROM_MODEL)
            continue
        knobs = {k: spec[k] for k in RUNG_KNOBS if spec.get(k) is not None}
        out[name] = Rung(name, str(spec.get("model") or row_model), source, knobs)
    return out


def xai_ladder(cfg: Any) -> dict[str, Rung]:
    """The xAI ladder: the economy / reason profiles' models, as resolved
    today (``latest`` aliases included)."""
    from xlii.brains import resolve_model
    from xlii.model_profiles import effective_model_profiles

    profiles = effective_model_profiles(cfg)
    out: dict[str, Rung] = {}
    for name, (profile, slot) in XAI_LADDER.items():
        model = resolve_model((profiles.get(profile) or {}).get(slot) or "")
        out[name] = Rung(name, model, FROM_PROFILE)
    return out


def home_ladder(cfg: Any) -> dict[str, Rung]:
    """The home brain's ladder. Raises :class:`xlii.chat_backend.GigError`
    when a foreign home's row is missing or malformed."""
    from xlii.chat_backend import GigError, gig_providers, home_is_xai, home_provider_name

    if home_is_xai(cfg):
        return xai_ladder(cfg)
    name = home_provider_name(cfg)
    provider = gig_providers(cfg).get(name)
    if provider is None:
        raise GigError(f"home: provider {name!r} is not configured in gigwork.providers")
    return provider_ladder(provider)


def ladder_line(ladder: dict[str, Rung]) -> str:
    """``fast claude-haiku-5-5 · expert claude-sonnet-5-5 (effort high) · top …``."""
    return " · ".join(f"{name} {ladder[name].describe()}" for name in RUNGS if name in ladder)
