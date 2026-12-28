"""Brains — one noun for what answers a turn (proposals/brains.md, B1).

A brain is a short spec:

    model:<id>      an xAI model; ``<id>`` may be ``latest`` / ``latest-build``
    gig:<provider>  a gigwork provider (chat_backend.GIG_PRESETS / custom)
    home            the home brain (chat_backend.resolve_home_backend)
    pool            the xAI pool on the role models — on a seat, the system
                    agents' standard brain (``cfg.system_brain``)

:func:`parse_brain` is the only reader of the grammar. ``latest`` resolves
from the live model list (session_meter's catalog cache, refreshed in the
background at boot) to the newest flagship; ``latest-build`` to the newest
``grok-build``. With no live list the baked ids answer and
:func:`describe_model` says so — defaults never go stale, and never block a
turn on the network.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

LATEST = "latest"
LATEST_BUILD = "latest-build"
MODEL_ALIASES = (LATEST, LATEST_BUILD)

# The newest ids this release knew; used when the live list can't be read.
BAKED_LATEST = "grok-4.7"
BAKED_LATEST_BUILD = "grok-build-0.1"

DEFAULT_SYSTEM_BRAIN = "model:latest"

KIND_MODEL = "model"
KIND_GIG = "gig"
KIND_HOME = "home"
KIND_POOL = "pool"

_GIG_RE = re.compile(r"^gig:([A-Za-z0-9][A-Za-z0-9_.-]{0,63})$")
_MODEL_RE = re.compile(r"^model:([A-Za-z0-9][A-Za-z0-9._:-]*)$")
# Flagship: ``grok-<version>`` and nothing after — no fast / mini / vision /
# reasoning / dated variants. Versions compare as decimals (4.20 < 4.3 < 4.7),
# which is how xAI has numbered them.
_FLAGSHIP_RE = re.compile(r"^grok-(\d+(?:\.\d+)?)$")
_BUILD_RE = re.compile(r"^grok-build-(\d+(?:\.\d+)?)$")


class BrainError(ValueError):
    """A brain spec that isn't one of the four forms."""


@dataclass(frozen=True)
class Brain:
    kind: str       # model | gig | home | pool
    arg: str = ""   # the model id or provider name; '' for home / pool

    @property
    def spec(self) -> str:
        return f"{self.kind}:{self.arg}" if self.arg else self.kind


def parse_brain(spec: Any) -> Brain:
    """``"gig:meta-muse"`` → ``Brain("gig", "meta-muse")``. Raises BrainError."""
    s = str(spec or "").strip()
    if s in (KIND_POOL, KIND_HOME):
        return Brain(s)
    m = _GIG_RE.match(s)
    if m:
        return Brain(KIND_GIG, m.group(1))
    m = _MODEL_RE.match(s)
    if m:
        return Brain(KIND_MODEL, m.group(1))
    raise BrainError(
        f"brain {s!r} must be pool, home, gig:<provider>, or model:<id>"
    )


def is_brain(spec: Any) -> bool:
    try:
        parse_brain(spec)
    except BrainError:
        return False
    return True


# --------------------------------------------------------------- latest

@dataclass
class _IdsMemo:
    at: float = 0.0
    ids: tuple[str, ...] = ()


_ids_memo = _IdsMemo()
_IDS_MEMO_S = 30.0


def live_model_ids() -> tuple[str, ...]:
    """Ids in the live catalog cache, or ``()`` when it was never fetched.

    Read from session_meter's cache (``model_windows.json``) — never a network
    call here; session boot refreshes it in the background.
    """
    now = time.monotonic()
    if _ids_memo.ids and now - _ids_memo.at < _IDS_MEMO_S:
        return _ids_memo.ids
    try:
        from xlii.session_meter import _load_live_windows

        ids = tuple(sorted(_load_live_windows()))
    except Exception:
        ids = ()
    _ids_memo.at = now
    _ids_memo.ids = ids
    return ids


def forget_model_ids() -> None:
    """Test seam / after a refresh: drop the 30 s memo."""
    _ids_memo.at = 0.0
    _ids_memo.ids = ()


def _newest(ids: tuple[str, ...], pattern: re.Pattern) -> Optional[str]:
    best: Optional[tuple[Decimal, str]] = None
    for mid in ids:
        m = pattern.match(mid)
        if not m:
            continue
        try:
            v = Decimal(m.group(1))
        except InvalidOperation:
            continue
        if best is None or v > best[0]:
            best = (v, mid)
    return best[1] if best else None


def newest_flagship(ids: tuple[str, ...]) -> Optional[str]:
    return _newest(ids, _FLAGSHIP_RE)


def newest_build(ids: tuple[str, ...]) -> Optional[str]:
    return _newest(ids, _BUILD_RE)


def resolve_alias(model: str, ids: Optional[tuple[str, ...]] = None) -> tuple[str, str]:
    """``(concrete id, source)`` for a model id that may be an alias.

    source: ``"live"`` / ``"baked"`` for an alias, ``""`` for a concrete id
    (returned as-is). ``model:`` is tolerated so a brain spec can be passed.
    """
    m = str(model or "").strip()
    if m.startswith("model:"):
        m = m[len("model:"):]
    if m not in MODEL_ALIASES:
        return m, ""
    ids = live_model_ids() if ids is None else ids
    if m == LATEST_BUILD:
        hit = newest_build(ids) or newest_flagship(ids)
        if hit:
            return hit, "live"
        return BAKED_LATEST_BUILD, "baked"
    hit = newest_flagship(ids)
    if hit:
        return hit, "live"
    return BAKED_LATEST, "baked"


def resolve_model(model: str) -> str:
    """The concrete id for *model* (aliases resolved; anything else as-is)."""
    return resolve_alias(model)[0]


def describe_model(raw: str) -> str:
    """For display: ``latest → grok-4.7``, with ``(baked …)`` when offline."""
    m = str(raw or "").strip()
    concrete, source = resolve_alias(m)
    if not source:
        return concrete
    shown = m[len("model:"):] if m.startswith("model:") else m
    tail = " (baked — live list not fetched yet)" if source == "baked" else ""
    return f"{shown} → {concrete}{tail}"


# --------------------------------------------------------------- seats

def system_brain(cfg: Any) -> str:
    """The system agents' standard brain — the owner's onboarding choice."""
    raw = str(getattr(cfg, "system_brain", "") or "").strip()
    return raw if is_brain(raw) and raw != KIND_POOL else DEFAULT_SYSTEM_BRAIN


def effective_seat_brain(seat_brain: str, cfg: Any) -> str:
    """A seat's own brain, with ``pool`` meaning the standard brain."""
    raw = str(seat_brain or "").strip() or KIND_POOL
    return system_brain(cfg) if raw == KIND_POOL else raw


def brain_model(spec: str) -> Optional[str]:
    """The concrete xAI id a ``model:`` brain runs on; None for other kinds."""
    try:
        b = parse_brain(spec)
    except BrainError:
        return None
    if b.kind != KIND_MODEL:
        return None
    return resolve_model(b.arg)


def brain_label(spec: str, cfg: Any = None) -> str:
    """What a turn chip / Config row names: the model, or provider · model."""
    try:
        b = parse_brain(spec)
    except BrainError:
        return str(spec or "")
    if b.kind == KIND_MODEL:
        return describe_model(b.arg)
    if b.kind == KIND_GIG:
        model = ""
        try:
            from xlii.chat_backend import gig_providers

            model = getattr(gig_providers(cfg).get(b.arg), "model", "") or ""
        except Exception:
            model = ""
        return f"{b.arg} · {model}" if model else b.arg
    if b.kind == KIND_HOME:
        return "home"
    return "pool"


def chip_label(spec: str, cfg: Any = None) -> str:
    """The turn chip's brain: the id ``latest`` resolved to this turn, or the
    gig provider · its model."""
    model = brain_model(spec)
    if model:
        return model
    return brain_label(spec, cfg)


_PICKABLE_RE = re.compile(r"^grok-(?:build-)?\d+(?:\.\d+)?(?:-reasoning)?$")


def brain_choices(cfg: Any) -> list[tuple[str, str]]:
    """``(spec, label)`` pairs for a brain picker: the aliases, the live xAI
    chat models (flagship / reasoning / build ids, newest first), the
    configured gig providers, and home."""
    out: list[tuple[str, str]] = [
        (f"model:{LATEST}", describe_model(LATEST)),
        (f"model:{LATEST_BUILD}", describe_model(LATEST_BUILD)),
    ]
    ids = [m for m in live_model_ids() if _PICKABLE_RE.match(m)]
    if not ids:
        ids = [BAKED_LATEST, BAKED_LATEST_BUILD]

    def _key(mid: str) -> tuple:
        m = re.search(r"(\d+(?:\.\d+)?)", mid)
        try:
            v = Decimal(m.group(1)) if m else Decimal(0)
        except InvalidOperation:
            v = Decimal(0)
        return ("build" in mid, -v, mid)

    out.extend((f"model:{m}", m) for m in sorted(set(ids), key=_key))
    try:
        from xlii.chat_backend import gig_providers

        gigs = gig_providers(cfg)
    except Exception:
        gigs = {}
    for name in sorted(gigs):
        out.append((f"gig:{name}", brain_label(f"gig:{name}", cfg)))
    out.append((KIND_HOME, "home"))
    return out


def brain_provider(spec: str, cfg: Any = None) -> str:
    """Who serves a brain spec: ``xai`` for a ``model:`` brain, the gig
    provider for ``gig:<label>``, the home's provider for ``home``."""
    spec = str(spec or "").strip()
    if spec.startswith("model:") or spec in ("pool", ""):
        return "xai"
    if spec.startswith("gig:"):
        label = spec[4:]
        try:
            from xlii.chat_backend import gig_providers

            prov = gig_providers(cfg).get(label) if cfg is not None else None
            return str(getattr(prov, "preset", "") or getattr(prov, "name", "") or label)
        except Exception:  # noqa: BLE001 — the label is the honest fallback
            return label
    if spec == "home":
        try:
            from xlii.chat_backend import home_provider_name

            return home_provider_name(cfg) or "home"
        except Exception:  # noqa: BLE001
            return "home"
    return spec


def receipt_brain_for(
    spec: str,
    model: str,
    cfg: Any = None,
    *,
    backend: Any = None,
    asked: str = "",
) -> dict:
    """A job receipt's brain: provider, model and the spec it ran under, plus
    ``forced`` and ``asked`` when forced by the brain posture (F2)."""
    out = {"provider": brain_provider(spec, cfg), "model": str(model or ""), "spec": str(spec or "")}
    try:
        from xlii.brain_posture import receipt_fields

        out.update(receipt_fields(backend, cfg, asked=asked))
    except Exception:  # noqa: BLE001 — receipt still carries the three core keys
        pass
    return {k: v for k, v in out.items() if v}


def backend_brain(backend: Any, cfg: Any, model: str = "") -> str:
    """The brain spec a live chat backend is: ``home``, ``gig:<label>``, or
    (no backend) ``model:<model>`` on the xAI pool."""
    if backend is None:
        return f"model:{model}" if model else KIND_POOL
    from xlii.chat_backend import HomeBackend, home_provider_name

    label = str(getattr(backend, "label", "") or "")
    try:
        home = home_provider_name(cfg)
    except Exception:
        home = ""
    if isinstance(backend, HomeBackend) or (label and label == home):
        return KIND_HOME
    return f"gig:{label}" if label else KIND_HOME


def xai_reachable(cfg: Any) -> str:
    """'' when this machine holds an xAI key (``keys[]``, the vault), else why
    not — the same test ``seat_run.model_brain_pool`` boots by."""
    try:
        pairs = cfg.key_pairs()
    except RuntimeError as e:
        return f"the xAI keys cannot be read ({e})"
    except AttributeError:
        return "no xAI key here (keys[] is empty)"
    return "" if pairs else "no xAI key here (keys[] is empty)"


def brain_reach(cfg: Any, spec: str, *, _depth: int = 0) -> str:
    """'' when the brain ``spec`` can answer on this machine, else why not, in
    words (jam-brains J4 — the Doctor row and the onboarding plan's check).
    ``model:<id>`` needs an xAI key; ``gig:<name>`` a configured provider with
    its key; ``home`` the home brain's; ``pool`` the standard brain's."""
    from xlii.chat_backend import GigError, gig_providers, home_is_xai, home_provider_name

    try:
        b = parse_brain(spec)
    except BrainError as e:
        return str(e)
    if b.kind == KIND_POOL:
        standard = str(getattr(cfg, "system_brain", "") or "").strip()
        if standard and standard != KIND_POOL and _depth == 0:
            why = brain_reach(cfg, standard, _depth=1)
            return f"the standard brain {standard}: {why}" if why else ""
        return xai_reachable(cfg)
    if b.kind == "model":
        return xai_reachable(cfg)
    name = b.arg if b.kind == "gig" else ("" if home_is_xai(cfg) else home_provider_name(cfg))
    if not name:
        return xai_reachable(cfg)
    try:
        row = gig_providers(cfg).get(name)
    except GigError as e:
        return str(e)
    if row is None:
        return f"{name} is not configured in gigwork.providers"
    return "" if row.key_set else f"{name}'s key ({row.api_key_env}) is not set"

