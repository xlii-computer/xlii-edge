"""A tier on one message to a seat — and Howie stepping up (proposals/brains.md B3).

A seat runs on its own brain and ignores the owner's sticky tier. One message
can still ask for more: ``@howie >>expert how do tiers work`` runs that answer
on the expert tier's model (the tier table, ``brain_tiers``) with a raised
tool budget and, for the help seat, a brief to read help and xlii's source
first and cite file:line. ``>>expert @howie …`` means the same.

For the help seat two more ways in, both on the same tape:

* a thin or hedging answer gets one proposal row with that ``>>expert``
  line — approve runs it, ignoring it lets it scroll away, never shown twice
  for one question;
* a turn that runs out of tool steps before answering continues once on the
  expert tier; the chip and the ledger say ``expert (auto)``.
"""

from __future__ import annotations

import re
from typing import Any, Optional

# The seat that steps up on its own and offers the hint. Howie is the utility.
STEP_UP_SEATS = ("howie",)
STEP_UP_TIER = "expert"
MIN_ITERATIONS = 40

READ_FIRST_BRIEF = (
    "This question gets the full pass. Read xlii's help (help_topic) and its "
    "source before answering, and cite file:line for every claim about how "
    "xlii works. Use web search only when the question is about something "
    "outside xlii. Say plainly what you checked and what you could not find."
)

# A normal answer this short, or one that hedges, earns the hint.
_THIN_CHARS = 320
_HEDGES = re.compile(
    r"\b(not sure|i don'?t know|couldn'?t find|could not find|unclear|"
    r"i'?m not certain|no idea|can'?t tell|unable to (find|determine))\b",
    re.IGNORECASE,
)

_shown: set[tuple[str, str]] = set()


def steps_up(seat: str) -> bool:
    return (seat or "").strip().lower() in STEP_UP_SEATS


def split_seat_tier(text: str, cfg: Any) -> tuple[Optional[str], str]:
    """``">>expert how do tiers work"`` → ``("expert", "how do tiers work")``.
    Any row of the tier table counts (``auto`` does not: a seat message names
    what it wants)."""
    from xlii.chat_tiers import AUTO, split_tier_sigil

    tier, rest = split_tier_sigil((text or "").lstrip(), cfg=cfg)
    if tier is None or tier == AUTO:
        return None, text
    return tier, rest


def apply_seat_tier(agent: Any, cfg: Any, tier: str, *, auto: bool = False) -> None:
    """Run a seat agent's next turn on *tier*: its model (or its gig / home
    brain), a raised tool budget unless it is ``fast``, and for the help seat
    the read-first brief. A gig row with no key raises GigError."""
    from xlii.chat_backend import home_is_xai
    from xlii.chat_tiers import effective_tiers, resolve_tier_model, tier_backend

    row = effective_tiers(cfg).get(tier)
    if row is not None and row.rung and not row.brain and not home_is_xai(cfg):
        # jam-brains J1: on a foreign home a built-in tier is a rung of the
        # home's ladder — a backend, never an xAI model id in the slot. A seat
        # on its own gig keeps its brain (as for a table row, Agent._tier_backend_for).
        from xlii.brains import backend_brain

        if not backend_brain(getattr(agent, "chat_backend", None), cfg).startswith("gig:"):
            agent.model_override = None
            agent.chat_backend = tier_backend(cfg, row)
        model = None
    else:
        model = resolve_tier_model(cfg, tier)
    if model:
        agent.model_override = model
    elif row is not None and row.brain:
        backend = tier_backend(cfg, row)
        if backend is not None:
            agent.model_override = None
            agent.chat_backend = backend
    sess = agent.session
    sess.seat_tier = tier
    sess.seat_tier_auto = bool(auto)
    if tier != "fast":
        sess.tool_iteration_floor = MIN_ITERATIONS
    seat = str(getattr(sess, "seat_name", "") or "") or _island_seat(agent)
    hist = getattr(agent, "history", None) or []
    if steps_up(seat) and tier != "fast" and hist and hist[0].get("role") == "system" \
            and READ_FIRST_BRIEF not in hist[0]["content"]:
        hist[0]["content"] = hist[0]["content"].rstrip() + "\n\n---\n\n" + READ_FIRST_BRIEF


def _island_seat(agent: Any) -> str:
    name = str(getattr(getattr(agent, "project", None), "name", "") or "")
    return name.split("/", 1)[1] if name.startswith("chat/") else ""


def turn_label(agent: Any) -> str:
    """'' / 'expert' / 'expert (auto)' — for the chip and the ledger."""
    sess = getattr(agent, "session", None)
    tier = str(getattr(sess, "seat_tier", "") or "")
    if not tier:
        return ""
    return f"{tier} (auto)" if getattr(sess, "seat_tier_auto", False) else tier


def is_thin(reply: str) -> bool:
    text = (reply or "").strip()
    if not text:
        return False
    return len(text) < _THIN_CHARS or bool(_HEDGES.search(text))


def go_deeper_line(seat: str, question: str) -> Optional[str]:
    """The hint's line for a thin answer, once per (seat, question)."""
    q = " ".join((question or "").split())
    if not q or not steps_up(seat):
        return None
    key = (seat.lower(), q.lower())
    if key in _shown:
        return None
    _shown.add(key)
    return f"@{seat} >>{STEP_UP_TIER} {q}"


def maybe_step_up(agent: Any, cfg: Any, text: str, rerun: Any) -> str:
    """A turn that ran out of tool steps before answering continues once on
    the expert tier, on the same agent (so the same tape). *rerun* runs one
    more turn with a message and returns its reply."""
    from xlii.handoff import capped_only

    if getattr(getattr(agent, "session", None), "seat_tier", "") or not capped_only(text):
        return text
    apply_seat_tier(agent, cfg, STEP_UP_TIER, auto=True)
    return rerun("Continue — answer the question above.") or text
