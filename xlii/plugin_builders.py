"""Closed input-builder vocabulary — deterministic param expansion before HTTP.

The output side already has a closed vocabulary (plugin_transforms reshapes a
raw body for a deterministic renderer). This is the symmetric INPUT seam: an
action names a builder (``input_builder: jev-rank``) and plugin_call expands
the user's flat params into the wire body — the one computation a static task
template cannot express (bind-not-compute stays: the task binds args, the
builder does the loop).

The rank expansion itself lives in :mod:`xlii.evaluator` (the kernel seam —
promoted 2026-09-21); this builder is the PLUGIN skin over it. Probed live
2026-09-20: an array state under ONE question returns a single aggregate
(confidence 0.0, flat probabilities) — per-item verdicts require one named
question per item.
"""

from __future__ import annotations

from typing import Any, Callable

# Canonical values live on the evaluator seam; re-exported here because the
# builder is the plugin-facing surface (and tests/docs reference them here).
from xlii.evaluator import (  # noqa: F401 — re-exports
    DEFAULT_LEVELS,
    MAX_RANK_ITEMS,
    EvaluatorError,
    build_rank_questions,
    parse_items,
    parse_levels,
)

# The public surface, including the re-export façade (the godzilla split kept
# `from xlii.plugin_builders import <name>` working for external callers and string-based
# test patches). A name listed here is exported on purpose even when this
# module never reads it — CodeQL reads __all__; a lint-suppression comment it does not.
__all__ = [
    "build_params",
    "build_rank_questions",
    "BUILDERS",
    "DEFAULT_LEVELS",
    "EvaluatorError",
    "MAX_RANK_ITEMS",
    "parse_items",
    "parse_levels",
]


def _jev_rank(params: dict[str, Any]) -> dict[str, Any]:
    """items + axis (+ levels, model) → {state, questions, model} — one
    ``score`` question per item, h1-shape, one round trip."""
    try:
        items = parse_items(params.get("items"))
        levels = parse_levels(params.get("levels"))
        questions = build_rank_questions(items, str(params.get("axis") or ""), levels)
    except EvaluatorError as e:
        # The builder contract is ValueError (plugin_call reports it as the
        # action's error); the seam's message already names the cause.
        raise ValueError(str(e)) from e
    out: dict[str, Any] = {"state": items, "questions": questions}
    model = str(params.get("model") or "").strip()
    if model:
        out["model"] = model
    return out


BUILDERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "jev-rank": _jev_rank,
}


def build_params(name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run the named builder over *params*. ValueError on unknown builder or
    bad input — the caller reports it as the action's error, never a crash."""
    fn = BUILDERS.get((name or "").strip())
    if fn is None:
        raise ValueError(
            f"unknown input_builder {name!r}; available: {', '.join(sorted(BUILDERS))}"
        )
    return fn(dict(params or {}))
