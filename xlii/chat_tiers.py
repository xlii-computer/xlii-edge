"""Chat tiers — a per-turn reasoning-depth selector for chat mode (chat-tiers R1).

A chat tier overlays the ``chat`` model role with a reasoning-depth choice —
``fast`` / ``expert`` / ``heavy`` — plus ``auto`` (a router picks one). Each
concrete tier maps to a model profile (reusing :mod:`xlii.model_profiles`) and a
turn *strategy*.

Unlike a :class:`~xlii.mode_controller.ModeController`, a tier never gates
write-scope or the tool palette — it only steers (1) which model the chat slot
resolves to and (2), for ``heavy``, which turn executor runs. That makes it the
same lightweight session-overlay family as ``conversational`` / ``howto_mode``,
which :func:`xlii.agent.resolve_orchestrator_model` already keys off.

``chat_tier is None`` reproduces today's behavior exactly (plain ``chat`` role),
so the machinery is a no-op until a user opts in via ``/tier``.

Vector boundaries (see ``proposals/chat-tiers.md``): this module is Vector A. The
``auto`` router is Vector B (it replaces :func:`_route_auto` here) and the
``deep-search`` executor is Vector C (it consumes :data:`STRATEGY_DEEP_SEARCH`).
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Any, Optional

# Turn strategies — how the tier's turn actually runs.
STRATEGY_SINGLE = "single"          # one normal agent turn
STRATEGY_DEEP_SEARCH = "deep-search"  # coordinator → fan-out → synthesize (Vector C)
STRATEGY_JAM = "jam"                # several members' passes + the merge, as the reply (jam-brains J2)

AUTO = "auto"


@dataclass(frozen=True)
class ChatTier:
    """One concrete chat tier — a model profile + a turn strategy + display."""

    name: str
    profile: str      # xlii.model_profiles key supplying the chat model
    strategy: str     # STRATEGY_SINGLE | STRATEGY_DEEP_SEARCH
    label: str        # short display label (with glyph)
    blurb: str        # one-line description for /tier listing
    # brains B2: a table row may name a brain instead of a profile —
    # ``model:<id>`` / ``gig:<provider>`` / ``home``. '' = the profile route.
    brain: str = ""
    # anthropic-parity P2b-2: request knobs for an anthropic_native brain
    # (and a gemini_native one, google-ecosphere G4)
    # (``effort: xhigh`` on a coding tier), over the provider row's own;
    # checked against the model when the row is read. None = the row's.
    effort: Optional[str] = None
    thinking: Optional[str] = None
    thinking_display: Optional[str] = None
    max_tokens: Optional[int] = None
    # jam-brains J1: the rung of the answering brain's ladder a built-in tier
    # stands on (xlii/ladders.py) — the home's ladder on a foreign home, the
    # xAI profiles' on an xAI home. '' = no rung (a table row names a brain).
    rung: str = ""
    # jam-brains J2: the jam this tier names ('' = none). A one-member jam is a
    # full turn on that member's brain and rung (``brain`` / ``rung`` /
    # ``member_model`` above); several members run as STRATEGY_JAM.
    jam: str = ""
    member_model: str = ""   # a one-member jam's ``@model`` on its gig / home brain

    def knobs(self) -> dict[str, Any]:
        """The knobs this row sets (None-valued ones left out)."""
        return {k: getattr(self, k) for k in TIER_KNOBS if getattr(self, k) is not None}


TIER_KNOBS = ("effort", "thinking", "thinking_display", "max_tokens")


# The three concrete tiers. ``auto`` is deliberately NOT here — it is resolved by
# the router (:func:`_route_auto`) to one of these before model resolution runs.
CONCRETE_TIERS: dict[str, ChatTier] = {
    "fast": ChatTier(
        "fast", "economy", STRATEGY_SINGLE,
        "⚡ fast", "quick answers on the cheap fast model", rung="fast",
    ),
    "expert": ChatTier(
        "expert", "reason", STRATEGY_SINGLE,
        "🎓 expert", "deeper reasoning on the reasoning model", rung="expert",
    ),
    # jam-brains J3: heavy is the stock heavy jam on every home — four expert
    # passes on the live web, merged on the top rung (xlii/jam.py STOCK_JAMS)
    "heavy": ChatTier(
        "heavy", "reason", STRATEGY_JAM,
        "🐘 heavy", "4 × expert on the live web, merged on the top rung — cites sources",
        jam="heavy",
    ),
}

# Everything a user may type at ``/tier`` (``auto`` included).
VALID_TIERS: tuple[str, ...] = tuple(CONCRETE_TIERS) + (AUTO,)

# Per-message tier sigil (Vector D): ``>>heavy what's new in …`` steers ONE
# message without touching the sticky ``/tier`` pick. ``>>`` joins the existing
# sigil vocabulary (``!`` shell · ``?`` ask · ``?>`` post-process) — it reads as
# "crank it up" and collides with nothing the input routers dispatch on.
TIER_SIGIL = ">>"

# One-letter shorthands: ``>>f`` ``>>e`` ``>>h`` ``>>a``.
_SIGIL_SHORTHAND = {"f": "fast", "e": "expert", "h": "heavy", "a": "auto"}


def split_tier_sigil(text: str, *, cfg: Any = None) -> tuple[Optional[str], str]:
    """Split a leading ``>>tier`` sigil off a chat message.

    Returns ``(tier, remainder)`` when *text* opens with ``>>`` + a tier name
    (full or one-letter shorthand, whitespace after ``>>`` tolerated) followed
    by a non-empty message. Anything else — including a bare ``>>heavy`` with
    no message (the sigil is one-shot steering, not a ``/tier`` synonym) and a
    ``>>`` that isn't a tier (``>>file.txt``) — returns ``(None, text)``
    untouched, so a false positive can never eat a user's words.
    """
    if not text.startswith(TIER_SIGIL):
        return None, text
    parts = text[len(TIER_SIGIL):].split(None, 1)
    if len(parts) < 2:
        return None, text
    key = _SIGIL_SHORTHAND.get(parts[0].lower(), parts[0].lower())
    if normalize_tier(key, cfg=cfg) is None:
        return None, text
    remainder = parts[1].strip()
    if not remainder:
        return None, text
    return key, remainder


def session_chat_tier(state: Any) -> Optional[str]:
    """The sticky ``/tier`` pick on a live desk (agent.session or state)."""
    if state is None:
        return None
    for obj in (state, getattr(state, "agent", None)):
        if obj is None:
            continue
        sess = getattr(obj, "session", None)
        if sess is not None:
            t = getattr(sess, "chat_tier", None)
            if t is not None:
                return t
        t = getattr(obj, "chat_tier", None)
        if t is not None:
            return t
    return None


def normalize_tier(name: Optional[str], *, cfg: Any = None) -> Optional[str]:
    """Lower/strip a tier name; return it if valid, else ``None``.

    ``None`` in → ``None`` out (no tier set). An unknown string → ``None`` so
    callers fall back to the plain ``chat`` role rather than crash. With
    *cfg*, the owner's table rows (``brain_tiers``) are valid too.
    """
    if name is None:
        return None
    key = name.strip().lower()
    if key in VALID_TIERS:
        return key
    if cfg is not None and key in effective_tiers(cfg):
        return key
    return None


_TIER_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")


def _table_rows(cfg: Any) -> tuple[dict[str, ChatTier], list[str]]:
    """The owner's ``brain_tiers`` rows as ChatTiers, plus what was refused."""
    from xlii.brains import BrainError, parse_brain

    raw = getattr(cfg, "brain_tiers", None) or {}
    rows: dict[str, ChatTier] = {}
    problems: list[str] = []
    if not isinstance(raw, dict):
        return rows, ["brain_tiers must be an object"]
    for name, spec in raw.items():
        key = str(name).strip().lower()
        if not _TIER_NAME.match(key) or key in (AUTO, "off", "none", "clear"):
            problems.append(f"tier {name!r}: not a usable name")
            continue
        if not isinstance(spec, dict):
            problems.append(f"tier {key}: expected an object")
            continue
        if spec.get("jam") is not None:
            # J2: a row may name a jam — the tier is that jam under this name
            try:
                row = jam_tier(cfg, str(spec.get("jam") or "").strip(), name=key)
            except ValueError as e:
                problems.append(f"tier {key}: {e}")
                continue
            label = str(spec.get("label") or key).strip()[:24] or key
            rows[key] = dataclasses.replace(row, label=label)
            continue
        try:
            brain = parse_brain(spec.get("brain"))
        except BrainError as e:
            problems.append(f"tier {key}: {e}")
            continue
        if brain.kind == "pool":
            problems.append(f"tier {key}: pool is not a brain a tier can name")
            continue
        strategy = str(spec.get("strategy") or STRATEGY_SINGLE).strip()
        if strategy not in (STRATEGY_SINGLE, STRATEGY_DEEP_SEARCH):
            problems.append(f"tier {key}: strategy must be single or deep-search")
            continue
        if strategy == STRATEGY_DEEP_SEARCH and brain.kind != "model":
            # Deep search is built on xAI's server-side search tools.
            problems.append(f"tier {key}: deep-search runs on xAI models only, not {brain.spec}")
            continue
        try:
            knobs = _tier_knobs(cfg, key, brain, spec)
        except ValueError as e:
            problems.append(str(e))
            continue
        label = str(spec.get("label") or key).strip()[:24] or key
        blurb = str(spec.get("blurb") or f"runs on {brain.spec}").strip()[:80]
        rows[key] = ChatTier(key, "", strategy, label, blurb, brain=brain.spec, **knobs)
    return rows, problems


def _tier_knobs(cfg: Any, key: str, brain: Any, spec: dict) -> dict[str, Any]:
    """The P2b-2 knobs a tier row sets, checked the way a provider row's are:
    the brain must be an ``anthropic_native`` or ``gemini_native`` provider
    (``gig:<name>``, or ``home`` on such a home) and the model must take the combination
    (the row's own knobs and temperature with the tier's on top). Raises
    ValueError naming the tier and the knob."""
    if not any(spec.get(k) is not None for k in TIER_KNOBS):
        return {}
    from xlii.chat_backend import (
        GigError,
        check_brain_knobs,
        gig_providers,
        home_is_xai,
        home_provider_name,
        provider_knobs,
    )

    where = f"tier {key}"
    provider = None
    if brain.kind == "gig":
        name = brain.arg
    elif brain.kind == "home" and not home_is_xai(cfg):
        name = home_provider_name(cfg)
    else:
        name = ""
    if name:
        try:
            provider = gig_providers(cfg).get(name)
        except GigError as e:
            raise ValueError(f"{where}: {e}") from None
    if provider is None:
        from xlii.chat_backend import KNOB_KINDS

        set_knob = next(k for k in TIER_KNOBS if spec.get(k) is not None)
        raise ValueError(
            f"{where}: {set_knob} is honored on a {' / '.join(KNOB_KINDS)} "
            f"brain only; {brain.spec} is not one"
        )
    try:
        return check_brain_knobs(
            {k: spec.get(k) for k in TIER_KNOBS}, where=where, kind=provider.kind,
            model=provider.model, temperature=provider.temperature,
            base=provider_knobs(provider),
        )
    except GigError as e:
        raise ValueError(str(e)) from None


def apply_tier_knobs(backend: Any, tier: Optional[ChatTier]) -> Any:
    """``backend`` with the tier row's knobs over the provider row's (a
    backend minted for this tier alone, so nothing else sees them). A
    backend the brain posture moved keeps its own: the row's knobs are for
    the brain the row names."""
    from xlii.brain_posture import is_moved

    if backend is not None and tier is not None and not is_moved(backend):
        for knob, value in tier.knobs().items():
            setattr(backend, knob, value)
    return backend


def jam_tier(cfg: Any, jam: str, *, name: str = "") -> ChatTier:
    """The tier a jam is (jam-brains J2). One member → a full turn on its brain
    and rung; several → STRATEGY_JAM (passes in parallel, then the merge, as
    the reply). ValueError names the jam and why it cannot be a tier."""
    from xlii.chat_backend import GigError
    from xlii.jam import resolve_jam

    try:
        spec = resolve_jam(cfg, jam)
    except GigError as e:
        raise ValueError(str(e)) from None
    name = name or spec.name
    members = " + ".join(m.label for m in spec.members)
    if len(spec.members) > 1:
        return ChatTier(name, "", STRATEGY_JAM, name, f"jam: {members}", jam=spec.name)
    m = spec.members[0]
    from xlii.chat_backend import home_is_xai

    rung, member_model = m.rung, m.model
    if m.backend == "xai" or (m.backend == "home" and home_is_xai(cfg)):
        # the xAI plane takes a model id in the chat slot: the member's, else
        # its rung of the xAI ladder (else, for xai, the chat role's model)
        from xlii.ladders import xai_ladder

        model = m.model or (xai_ladder(cfg)[m.rung].model if m.rung else "")
        if not model and m.backend == "xai":
            model = cfg.get_model_for_role("chat")
        brain = f"model:{model}" if model else ""
        rung = member_model = ""
    elif m.backend == "home":
        # a foreign home: its rung through the built-in path, or the row
        # (with the member's model) through a home row
        brain = "" if (m.rung and not m.model) else "home"
    else:
        brain = f"gig:{m.backend}"
    return ChatTier(name, "", STRATEGY_SINGLE, name, f"jam: {members}", brain=brain,
                    rung=rung, jam=spec.name, member_model=member_model)


def _jam_rows(cfg: Any) -> tuple[dict[str, ChatTier], list[str]]:
    """Every jam as a tier (J2), but a stock jam named like a built-in tier —
    the built-in is that jam already."""
    from xlii.chat_backend import GigError
    from xlii.jam import STOCK_JAMS, _user_jams, jam_specs

    rows: dict[str, ChatTier] = {}
    problems: list[str] = []
    try:
        specs = jam_specs(cfg)
        user = _user_jams(cfg)
    except GigError as e:
        return rows, [f"jams: {e}"]
    for jam in specs:
        key = jam.lower()
        if not _TIER_NAME.match(key) or key in (AUTO, "off", "none", "clear"):
            continue
        if key in CONCRETE_TIERS and jam in STOCK_JAMS and jam not in user:
            continue
        try:
            rows[key] = jam_tier(cfg, jam, name=key)
        except ValueError as e:
            problems.append(f"jam {jam}: {e}")
    return rows, problems


def effective_tiers(cfg: Any) -> dict[str, ChatTier]:
    """The built-in tiers, then every jam (J2: a config jam named ``fast``
    moves the fast tier), then the owner's table rows on top (a row may
    replace a built-in's brain, e.g. ``expert`` → ``model:grok-4.7``)."""
    out = dict(CONCRETE_TIERS)
    if cfg is not None:
        out.update(_jam_rows(cfg)[0])
        out.update(_table_rows(cfg)[0])
    return out


def lint_tiers(cfg: Any) -> list[str]:
    """Rows in ``brain_tiers`` that were refused, and why; jams that cannot
    be a tier (a ``gig`` slot with no provider) are listed too."""
    if cfg is None:
        return []
    return _table_rows(cfg)[1] + _jam_rows(cfg)[1]


def tier_backend(cfg: Any, tier: Optional[ChatTier]) -> Any:
    """The chat backend a gig / home tier row speaks through, or a built-in
    tier's rung of a foreign home's ladder (jam-brains J1), else ``None`` (an
    xAI home takes a built-in tier's model in the chat slot). Raises
    :class:`xlii.chat_backend.GigError` when the gig's key is missing or the
    rung's model refuses the row's knobs."""
    if tier is None:
        return None
    if not tier.brain:
        if not tier.rung or cfg is None:
            return None
        from xlii.chat_backend import home_is_xai, resolve_home_backend

        if home_is_xai(cfg):
            return None
        return apply_tier_knobs(
            resolve_home_backend(cfg, for_orchestrator=True, rung=tier.rung), tier)
    from xlii.brains import parse_brain

    b = parse_brain(tier.brain)
    if b.kind == "gig":
        from xlii.chat_backend import resolve_gig_backend

        backend = (resolve_gig_backend(cfg, b.arg, rung=tier.rung) if tier.rung
                   else resolve_gig_backend(cfg, b.arg))
        return _member_model(apply_tier_knobs(backend, tier), tier)
    if b.kind == "home":
        from xlii.chat_backend import resolve_home_backend

        # a tier row speaks for the orchestrator turn (brains B2)
        backend = (resolve_home_backend(cfg, for_orchestrator=True, rung=tier.rung)
                   if tier.rung else resolve_home_backend(cfg, for_orchestrator=True))
        return _member_model(apply_tier_knobs(backend, tier), tier)
    if cfg is not None:
        # a model:<id> row runs on xAI's plane, which no resolver sees: the
        # brain posture is asked here, and a row it moves gets a backend
        from xlii.brain_posture import apply_posture

        return apply_posture(cfg, tier.brain, rung=tier.rung)
    return None


def _member_model(backend: Any, tier: ChatTier) -> Any:
    """A one-member jam's ``@model`` on the backend minted for it (J2) —
    not on one the brain posture moved: that model is another provider's."""
    from xlii.brain_posture import is_moved

    if backend is not None and tier.member_model and not is_moved(backend):
        backend.model = tier.member_model
        backend.pricing = None   # the row's rates price the row's model
    return backend


def _route_auto(user_message: Optional[str], cfg: Any) -> str:
    """Resolve ``auto`` to a concrete tier name.

    Delegates to the Vector B router (:mod:`xlii.chat_router`): Layer-1
    heuristics pick a confident tier from *user_message*, and the ambiguous tail
    defaults to ``expert`` (which self-escalates to ``heavy`` when it needs fresh
    data). With no message (e.g. a status-line probe) it resolves to ``expert``.
    """
    from xlii.chat_router import route

    return route(user_message, cfg=cfg)


def resolve_tier(
    name: Optional[str],
    *,
    user_message: Optional[str] = None,
    cfg: Any = None,
) -> Optional[ChatTier]:
    """Resolve a tier name to a concrete :class:`ChatTier`.

    ``auto`` routes to a concrete tier via :func:`_route_auto`. Returns ``None``
    when no tier is set or the name is unknown — the caller keeps the existing
    plain ``chat`` role behavior.
    """
    key = normalize_tier(name, cfg=cfg)
    if key is None:
        return None
    if key == AUTO:
        key = _route_auto(user_message, cfg)
        if key == "heavy":
            # J3: auto never spends on the heavy jam (five deep calls); the
            # owner asks for it by name (>>heavy) — see auto_skipped_heavy
            key = "expert"
    tier = effective_tiers(cfg).get(key)
    if tier is not None and cfg is not None:
        from xlii.chat_backend import home_is_xai

        if not home_is_xai(cfg) and tier.strategy == STRATEGY_DEEP_SEARCH:
            tier = CONCRETE_TIERS["expert"]
    return tier


def auto_skipped_heavy(name: Optional[str], user_message: Optional[str], *,
                       cfg: Any = None) -> bool:
    """True when ``auto`` read *user_message* as heavy and ran it as expert
    instead (J3) — the turn says so, naming ``>>heavy``."""
    if normalize_tier(name, cfg=cfg) != AUTO:
        return False
    return _route_auto(user_message, cfg) == "heavy"


def resolve_tier_model(
    cfg: Any,
    name: Optional[str],
    *,
    user_message: Optional[str] = None,
) -> Optional[str]:
    """The chat-slot model id a tier resolves to: a built-in tier's rung of
    the home's ladder (jam-brains J1 — the xAI profiles on an xAI home, the
    home row's ladder on a foreign one), a ``model:`` row's id.

    Returns ``None`` when no tier is set, the name is unknown, or the tier's
    model can't be resolved — the caller falls back to
    ``cfg.get_model_for_role("chat")``.
    """
    tier = resolve_tier(name, user_message=user_message, cfg=cfg)
    if tier is None:
        return None
    if tier.brain:
        # A table row naming a brain: model:<id> is the slot's model; a gig /
        # home row brings its own (tier_backend) and leaves the slot alone.
        from xlii.brains import brain_model

        if cfg is not None:
            from xlii.brain_posture import moves

            if moves(cfg, tier.brain):
                return None              # the posture moved the row: its xAI id is not the slot's
        return brain_model(tier.brain)
    if tier.rung and cfg is not None:
        from xlii.chat_backend import GigError
        from xlii.ladders import home_ladder

        try:
            return home_ladder(cfg)[tier.rung].model or None
        except GigError:
            return None
    from xlii.model_profiles import get_model_profile

    try:
        prof = get_model_profile(cfg, tier.profile)
    except KeyError:
        return None
    from xlii.brains import resolve_model

    return resolve_model(prof.get("chat") or "") or None


def tier_strategy(name: Optional[str], *, user_message: Optional[str] = None,
                  cfg: Any = None) -> str:
    """The turn strategy for a tier name (``single`` when unset/unknown).

    Vector C reads this to decide whether to run ``run_deep_search`` before the
    normal synthesis turn.
    """
    tier = resolve_tier(name, user_message=user_message, cfg=cfg)
    return tier.strategy if tier is not None else STRATEGY_SINGLE


def tier_model_caption(cfg: Any, name: Optional[str]) -> str:
    """What a tier runs on, for display: ``expert → grok-4.20-reasoning``.

    ``auto`` lists where it routes; ``heavy`` adds its deep search; no tier is
    ``off``. Reads the same resolver the turn uses, so the label can't drift.
    """
    key = normalize_tier(name, cfg=cfg)
    if key is None:
        return "off"
    if key == AUTO:
        parts = [f"{n} → {resolve_tier_model(cfg, n) or '?'}" for n in ("fast", "expert")]
        return "auto (per message: " + " · ".join(parts) + "; heavy only by name: >>heavy)"
    tier = resolve_tier(key, cfg=cfg)
    if tier is not None and tier.strategy == STRATEGY_JAM:
        # J2/J3: several members, merged — the reply is the merge; name the
        # brains each pass and the merge run on
        from xlii.chat_backend import GigError
        from xlii.jam import brains_line

        try:
            return f"{key} → jam: {brains_line(cfg, tier.jam)}"
        except (GigError, KeyError) as e:
            return f"{key} → jam {tier.jam} (cannot run: {e})"
    if tier is not None and tier.brain and not tier.brain.startswith("model:"):
        from xlii.brains import brain_label

        out = f"{key} → {brain_label(tier.brain, cfg)}"
        if tier.rung and tier.brain.startswith("gig:"):
            from xlii.chat_backend import GigError, gig_providers
            from xlii.ladders import provider_ladder

            gig = tier.brain.split(":", 1)[1]
            try:
                rung = provider_ladder(gig_providers(cfg)[gig])[tier.rung]
                out = f"{key} → {gig} · {rung.describe()} ({tier.rung} rung)"
            except (GigError, KeyError):
                out += f" ({tier.rung} rung)"
        elif tier.rung:
            out += f" ({tier.rung} rung)"
        elif tier.member_model:
            out += f" @ {tier.member_model}"
        return out
    if cfg is not None and tier is not None and tier.rung and not tier.brain:
        from xlii.chat_backend import GigError, home_is_xai, home_provider_name

        if not home_is_xai(cfg):
            # jam-brains J1: a foreign home answers a built-in tier on its own
            # ladder's rung (2026-10-25: never name the xAI model the slot held)
            from xlii.ladders import home_ladder

            try:
                rung = home_ladder(cfg)[tier.rung]
            except GigError as e:
                return f"{key} → ? ({e})"
            out = f"{key} → {rung.describe()} ({home_provider_name(cfg)} {tier.rung} rung)"
            if tier.name != key:
                out += f" (runs as {tier.name} on this home)"
            return out
    model = resolve_tier_model(cfg, key) or "?"
    shown = tier.name if tier is not None else key
    out = f"{key} → {model}"
    if shown != key:
        out += f" (runs as {shown} on this home)"
    elif tier is not None and tier.strategy == STRATEGY_DEEP_SEARCH:
        out += " + deep search"
    return out
