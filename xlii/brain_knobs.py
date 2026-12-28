"""Provider-neutral request knob vocabulary for chat brains.

Shared by ``xlii.anthropic_caps``, ``xlii.gemini_caps``, ``xlii.openai_caps``,
``xlii.chat_backend``, and ``xlii.chat_tiers`` so no provider's capability
module depends on another provider's file.

Nothing here imports any SDK or the rest of the kernel.
"""

from __future__ import annotations

from typing import Any, Optional

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
THINKING_MODES = ("adaptive", "off")
THINKING_DISPLAYS = ("summarized", "omitted")
# The knobs, in the order the help and the refusals name them.
KNOBS = ("thinking", "effort", "thinking_display", "max_tokens")


def knob_value_problem(knob: str, value: Any) -> Optional[str]:
    """Validate one knob's domain value, independent of model; None if valid."""
    if value is None:
        return None
    if knob == "thinking" and value not in THINKING_MODES:
        return f'thinking must be "adaptive" or "off"; got {value!r}'
    if knob == "effort" and value not in EFFORT_LEVELS:
        return f"effort must be one of {', '.join(EFFORT_LEVELS)}; got {value!r}"
    if knob == "thinking_display" and value not in THINKING_DISPLAYS:
        return f'thinking_display must be "summarized" or "omitted"; got {value!r}'
    if knob == "max_tokens" and (isinstance(value, bool) or not isinstance(value, int)
                                 or value < 1):
        return f"max_tokens must be a positive whole number; got {value!r}"
    return None
