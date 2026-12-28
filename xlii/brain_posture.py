"""Brain posture — multi-brain, one-brain, paranoid (proposals/one-provider.md).

The house's second posture beside LIVE/DARK (`xlii/power.py`): the meter
says whether anything thinks at all; the posture says who does the
thinking. Multi-brain is the everyday rig (every seat, tier and gig on its
own brain). One-brain forces every brain turn through the one designated
provider; paranoid does the same through its own designated provider,
strict. The designations live in config (``brain_posture``); the flip
is a state file beside the power file. This module is the reader, the
designations, the flip, and :func:`apply_posture`, the one function every
brain pick asks before anything is minted (F1).

Two reader rules, both the owner's: put as yes-or-no on speak-easy #32 and
answered yes, 2026-12-13 ("i agree. yes on all 6"):

- Fail closed (question 1): a posture file that exists but is unreadable,
  empty or garbage reads as paranoid (the strictest), never multi-brain —
  as the meter fails closed to DARK. An unknown env value is read the same
  way, by the meter's example; the owner's answer names the file.
- Env against file (question 2): the stricter position wins wherever it is
  set (paranoid > one > multi), as file-DARK beats env-LIVE for the meter.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from loguru import logger

from xlii.config import global_config_dir

MULTI = "multi"
ONE = "one"
PARANOID = "paranoid"

_STRICTNESS = {MULTI: 0, ONE: 1, PARANOID: 2}
_UNREADABLE = "\0unreadable"


def _posture_path() -> Path:
    return global_config_dir() / "brain_posture"


def _read_file_token() -> str | None:
    """The posture file's token; ``None`` only when there is NO file (a
    house that never flipped), ``_UNREADABLE`` when the file exists but
    can't be read or is empty — the caller fails that closed, exactly as
    `power.house_meter` does for the meter file."""
    path = _posture_path()
    try:
        if not path.is_file():
            return None
        token = path.read_text(encoding="utf-8").strip().lower()
        return token or _UNREADABLE
    except (OSError, UnicodeDecodeError):
        return _UNREADABLE


def brain_posture() -> str:
    """The house's brain posture: ``multi``, ``one`` or ``paranoid``.

    Read fresh on every call (the daemon is long-lived; a cached posture
    would outlive a flip). Only the absence of any setting — no env, no
    file — is multi-brain, as only the absence of any meter is LIVE."""
    env = os.environ.get("XLII_BRAIN_POSTURE", "").strip().lower()
    if env and env not in _STRICTNESS:
        logger.warning(
            "unknown XLII_BRAIN_POSTURE value {!r} — treating as paranoid", env,
        )
        return PARANOID
    token = _read_file_token()
    if token is not None and token not in _STRICTNESS:
        what = "unreadable or empty" if token == _UNREADABLE else f"unknown token {token!r}"
        logger.warning(
            "brain posture {} in {} — treating as paranoid "
            "(rewrite it as multi, one or paranoid, or delete the file for multi-brain)",
            what, _posture_path(),
        )
        return PARANOID
    candidates = [p for p in (env, token) if p]
    if not candidates:
        return MULTI
    return max(candidates, key=_STRICTNESS.__getitem__)


# ------------------------------------------------------------ designations (F1)

# While a house is forced with nothing designated for its position (a flip
# refuses that, but a fail-closed read or a designation removed afterwards
# can still get there), "who is home" answers this name. It is no provider:
# every brain path then ends in a resolver, and the resolver refuses by name.
UNDESIGNATED = "posture:undesignated"
POSITIONS = (MULTI, ONE, PARANOID)


class PostureError(ValueError):
    """A flip or a designation refused; the message is the fix."""


@dataclass(frozen=True)
class Designation:
    """The provider a position forces every brain through (config, set once
    in calm weather: ``brain_posture.<one|paranoid>``). ``model`` pins one
    model for every rung; ``strict`` is one-brain's pre-set choice
    (decision 6; paranoid is strict by definition)."""

    position: str
    provider: str
    model: str = ""
    strict: bool = True


def _block(cfg: Any) -> dict:
    raw = getattr(cfg, "brain_posture", None)
    return raw if isinstance(raw, dict) else {}


def designation(cfg: Any, position: str) -> Optional[Designation]:
    """The designation for *position* (``one`` or ``paranoid``), or None."""
    if position not in (ONE, PARANOID):
        return None
    row = _block(cfg).get(position)
    if not isinstance(row, dict):
        return None
    provider = str(row.get("provider") or "").strip()
    if not provider:
        return None
    strict = True if position == PARANOID else row.get("strict", True) is not False
    return Designation(position, provider, str(row.get("model") or "").strip(), strict)


def _usable(cfg: Any, d: Designation) -> bool:
    """The designated provider has its row in *cfg* (xAI needs none)."""
    from xlii.chat_backend import RESERVED_HOME

    if d.provider == RESERVED_HOME:
        return True
    gig = getattr(cfg, "gigwork", None)
    rows = gig.get("providers") if isinstance(gig, dict) else None
    return isinstance(rows, dict) and isinstance(rows.get(d.provider), dict)


_STAMP_UNSET = object()
_ROW_MISSING = object()
_BOUND_UNSET = object()
_WARNED_LOAD_STAMPS: set[Any] = set()


def _config_file() -> Path:
    from xlii import config as C

    return C.GLOBAL_CONFIG_FILE


def current(cfg: Any, position: str) -> Optional[Designation]:
    """The designation for *position*, kept current against ``config.json``
    (F1b + speak-easy #32 point 1).

    On every pick under ``one`` or ``paranoid``:
    - ``stat`` ``config.json`` (same cost as reading the posture file).
    - If the file's ``(st_mtime_ns, st_size, st_ino)`` is unchanged and *cfg*
      already holds a usable designation for *position*, return it with zero
      reads of ``config.json``.
    - If ``config.json`` changed on disk (or *cfg* has no usable designation),
      load it once and bring in ``brain_posture`` and the designated provider's
      row (or drop a row that was removed on disk so the caller refuses with
      :func:`lost`). Nothing else in *cfg* is touched.
    - If ``config.json`` fails to load, log once for that file stamp and keep
      what *cfg* already holds.
    """
    from xlii import config as C

    d = designation(cfg, position)
    cfg_file = _config_file()
    disk_stamp = C.config_file_stamp(cfg_file)
    prior_stamp = getattr(cfg, "_posture_config_stamp", _STAMP_UNSET)

    if prior_stamp is _STAMP_UNSET:
        prior_stamp = disk_stamp
        try:
            cfg._posture_config_stamp = disk_stamp
        except AttributeError:
            pass

    prior_existed = isinstance(prior_stamp, tuple) and len(prior_stamp) == 2 and prior_stamp[1] is not None
    disk_exists = disk_stamp[1] is not None
    file_changed = (disk_stamp != prior_stamp) and (disk_exists or prior_existed)

    if not file_changed and d is not None and _usable(cfg, d):
        return d

    try:
        disk = C.GlobalConfig.load()
    except Exception as e:  # noqa: BLE001 — unreadable/broken config.json: keep what we hold, log once
        if file_changed and disk_stamp not in _WARNED_LOAD_STAMPS:
            _WARNED_LOAD_STAMPS.add(disk_stamp)
            logger.warning(
                "brain posture: could not reload {}: {} — keeping current designation",
                cfg_file, e,
            )
        try:
            cfg._posture_config_stamp = disk_stamp
        except AttributeError:
            pass
        return d

    try:
        cfg._posture_config_stamp = disk_stamp
    except AttributeError:
        pass

    if disk is cfg:
        return d

    fresh = designation(disk, position)
    if not file_changed and (fresh is None or not _usable(disk, fresh)):
        return d

    import copy

    disk_rows = (disk.gigwork or {}).get("providers") if isinstance(getattr(disk, "gigwork", None), dict) else {}
    disk_rows = disk_rows if isinstance(disk_rows, dict) else {}

    # The rows to bring in: the one designated for this position and, when the file has
    # changed, the one designated for the other forced position too. The stamp set above says
    # the file has been seen, and it says so for both positions: left out, a row changed or
    # removed for the other one stayed as this copy held it after the house was flipped to it.
    named = [fresh] if fresh is not None else []
    if file_changed:
        other = designation(disk, PARANOID if position == ONE else ONE)
        if other is not None and (fresh is None or other.provider != fresh.provider):
            named.append(other)

    try:
        cfg.brain_posture = copy.deepcopy(getattr(disk, "brain_posture", {}) or {})
        if named:
            gig = dict(cfg.gigwork) if isinstance(getattr(cfg, "gigwork", None), dict) else {}
            rows = dict(gig.get("providers") or {})
            touched = False
            for n in named:
                if n.provider in disk_rows:
                    rows[n.provider] = copy.deepcopy(disk_rows[n.provider])
                    touched = True
                elif n.provider in rows:
                    # Designated provider's row was removed on disk: drop it from the
                    # in-memory copy so the caller refuses with brain_posture.lost().
                    del rows[n.provider]
                    touched = True
            if touched:
                gig["providers"] = rows
                cfg.gigwork = gig
    except AttributeError:
        return fresh                     # a config object that takes no attribute: use the fresh one as read
    took = getattr(cfg, "_took_from_file", None)
    if callable(took):
        # what was brought in is the file's, not this copy's change: its next save must not write it back
        took([n.provider for n in named])
    return designation(cfg, position)


def forced(cfg: Any) -> Optional[Designation]:
    """The designation the house is forced through now, or None under
    multi-brain. Raises :class:`PostureRefusal` (a ``GigError``) when the
    house is forced and nothing is designated for its position."""
    position = brain_posture()
    if position == MULTI:
        return None
    d = current(cfg, position)
    if d is None:
        raise refusal(position)
    return d


def forced_home_name(cfg: Any) -> Optional[str]:
    """Who is home while forced: the designated provider, ``UNDESIGNATED``
    when nothing is designated, None under multi-brain. Never raises: the
    config readers call it, and a status line must not fall over."""
    position = brain_posture()
    if position == MULTI:
        return None
    d = current(cfg, position)
    return d.provider if d is not None else UNDESIGNATED


def refusal(position: str) -> Exception:
    from xlii.chat_backend import PostureRefusal

    return PostureRefusal(
        f"brain posture is {position} and no {position} provider is designated — "
        f"no brain turn runs. Designate one (xlii brain designate {position} <provider>), "
        f"or flip back (/brain multi; if the posture file at {_posture_path()} is damaged, "
        "rewrite it as multi, one or paranoid, or delete it)"
    )


def lost(d: Designation, e: Exception) -> Exception:
    """The refusal for a designated provider that cannot be minted: its row
    removed, or its key lost, since it was designated. The flip stands (a
    switch thrown in a hurry must throw); the sentence names the posture, so
    the fix is not looked for in the brain asked for. Said the same whether
    the pick was moved to the provider (:func:`apply_posture`) or named it
    itself, as the home's own pick does under a forced house
    (``chat_backend.resolve_gig_backend``)."""
    from xlii.chat_backend import PostureRefusal

    return PostureRefusal(
        f"brain posture is {d.position}, designated to {d.provider}, and {d.provider} cannot be "
        f"used: {e}. Designate another (xlii brain designate {d.position} <provider>), or flip "
        "back (/brain multi)")


def provider_of(cfg: Any, asked: str) -> str:
    """The provider a brain spec names: ``gig:<p>`` → p; ``model:<id>``,
    ``xai`` and ``pool`` → xai; ``home`` → the configured home (never the forced one)."""
    spec = str(asked or "").strip()
    if spec.startswith("gig:"):
        return spec[4:]
    if spec.startswith("model:") or spec in ("xai", "pool"):
        return "xai"
    if spec == "home":
        from xlii.chat_backend import home_provider_name

        return home_provider_name(cfg, raw=True)
    return spec


def apply_posture(cfg: Any, asked: str, *, rung: str = "") -> Any:
    """The layer every brain pick asks first, before anything is minted.

    Returns None when the pick stands as asked (multi-brain, or the brain
    asked for is already the designated provider with no model pin): the
    caller mints what was asked. Otherwise returns the designated
    provider's backend at *rung*, marked forced (``posture_forced``), with
    the pinned model if one is set. Raises ``PostureRefusal`` when forced
    with nothing designated. Deciding first means a brain the posture moves
    away from is never minted, so its missing key cannot refuse the turn."""
    d = forced(cfg)
    if d is None:
        return None
    if provider_of(cfg, asked) == d.provider and not d.model:
        return None
    from xlii.chat_backend import GigError, PostureRefusal, mint_gig_backend

    try:
        backend = mint_gig_backend(cfg, d.provider, rung=rung)
    except PostureRefusal:
        raise
    except GigError as e:
        raise lost(d, e) from e
    if d.model:
        backend.model = d.model
        backend.pricing = None           # the row's rates price the row's model
    mark(backend, d, asked, moved=True)
    return backend


def moves(cfg: Any, asked: str) -> bool:
    """Whether the posture puts *asked* on another brain: forced, and the
    designated provider is not the one asked for, or a model is pinned. For
    picks that end on xAI's own plane and no resolver sees (a ``model:<id>``
    seat, a ``model:`` tier row): their xAI pin is set aside while True.
    Forced with nothing designated is True: the pick is refused where it
    is made."""
    position = brain_posture()
    if position == MULTI:
        return False
    d = current(cfg, position)
    return d is None or bool(d.model) or provider_of(cfg, asked) != d.provider


def mark(backend: Any, d: Designation, asked: str, *, moved: bool = False) -> Any:
    """Note on a backend that it left while the house was forced (the
    receipt's ``forced`` and ``asked`` read it in F2). ``moved``: the layer
    put it in place of what was asked (another provider, or a pinned
    model); code that would set the asked brain's model or knobs on a
    backend after the pick checks :func:`is_moved` first."""
    try:
        backend.posture_forced = {
            "posture": d.position,
            "provider": d.provider,
            "model": d.model,
            "asked": asked,
            "moved": moved,
        }
    except AttributeError:
        pass                             # a backend that takes no attribute is left as it is
    return backend


def _row_sig(cfg: Any, d: Optional[Designation]) -> Any:
    """Stable comparable snapshot of the designated provider's gig row."""
    if d is None or d.provider == "xai":
        return None
    gig = getattr(cfg, "gigwork", None)
    rows = gig.get("providers") if isinstance(gig, dict) else None
    row = rows.get(d.provider) if isinstance(rows, dict) else None
    if not isinstance(row, dict):
        return _ROW_MISSING
    return tuple(sorted((str(k), repr(v)) for k, v in row.items()))


def note_session_bound(agent: Any, cfg: Any, *, session: bool = True) -> None:
    """Record the posture, designation, and provider row *agent* was just bound
    under (called at boot and rebind so :func:`sync_session` can detect a later
    change on disk or an external flip without rebinding unchanged sessions,
    including an xAI home where ``chat_backend`` is None).

    ``session`` marks whether *agent* is a bound session (REPL/TUI/face) vs. an
    agent built for one run (a seat run): under way (a) (owner 2026-12-15,
    speak-easy #32), loosening back to multi-brain rebinds bound sessions and
    leaves one-run agents on the backend they were given.
    """
    position = brain_posture()
    d = current(cfg, position) if position != MULTI else None
    bound = (d.position, d.provider, d.model) if d is not None else None
    row = _row_sig(cfg, d)
    try:
        agent._posture_bound = bound
        agent._posture_row = row
        agent._posture_is_session = bool(session)
    except AttributeError:
        pass


def _held_posture(agent: Any) -> Optional[tuple[str, str, str]]:
    backend = getattr(agent, "chat_backend", None)
    if backend is not None:
        info = getattr(backend, "posture_forced", None)
        if isinstance(info, dict):
            return (
                str(info.get("posture") or ""),
                str(info.get("provider") or ""),
                str(info.get("model") or ""),
            )
        return None
    bound = getattr(agent, "_posture_bound", None)
    if isinstance(bound, tuple) and len(bound) == 3:
        return bound
    return None


def sync_session(
    agent: Any,
    cfg: Any,
    *,
    state: Any = None,
    console: Any = None,
) -> Optional[str]:
    """Ensure a running session's held backend matches the current brain
    posture and designation on disk (speak-easy #32, point 1 part 2).

    Returns the one-line notice printed when the session moved, or None when
    nothing changed. Raises ``PostureRefusal`` / ``ForeignHomeBootError`` when
    the house is forced and the current designation is missing or unusable so
    the turn never runs on a stale provider.
    """
    if agent is None or cfg is None:
        return None
    is_session = bool(getattr(agent, "_posture_is_session", False))
    target_d = forced(cfg)
    if target_d is None and not is_session:
        # Way (a) (owner 2026-12-15, speak-easy #32): an agent built for one
        # run (not bound as a session) keeps the backend it was given when
        # multi-brain comes back; the next run picks afresh. Tightening flips
        # (target_d is not None) still move it at the next pass below.
        return None
    target = (target_d.position, target_d.provider, target_d.model) if target_d is not None else None
    held = _held_posture(agent)
    if (target_d is not None and target_d.provider == "xai" and held is None
            and getattr(agent, "chat_backend", None) is None
            and getattr(agent, "_posture_bound", _BOUND_UNSET) is _BOUND_UNSET):
        # An agent nobody bound as a session (a seat's run, a talk turn: built for the turn by a
        # caller that picked its brain through the posture) holds no backend, so it speaks on
        # xAI's own plane, and that is the plane the house is forced to. There is nothing to
        # move: a rebind here booted a second key pool for every such turn and took the agent
        # off the pool its caller holds. Note what it is bound under, so a later change is seen,
        # without promoting it to a bound session (way (a)).
        note_session_bound(agent, cfg, session=False)
        return None
    target_row = _row_sig(cfg, target_d)
    held_row = getattr(agent, "_posture_row", _BOUND_UNSET)

    row_changed = (
        target_d is not None
        and (
            target_row is _ROW_MISSING
            or (held_row is not _BOUND_UNSET and target_row != held_row)
        )
    )
    if target == held and not row_changed:
        if held_row is _BOUND_UNSET and target_d is not None:
            try:
                agent._posture_row = target_row
            except AttributeError:
                pass
        return None

    from xlii.home_brain import rebind_session
    from xlii.repl_cmds.switch import reseat_after_rebind

    rebind_session(agent, cfg, state)
    reseat_after_rebind(state, agent)
    note_session_bound(agent, cfg, session=is_session)

    if target_d is None:
        msg = "brain posture: multi-brain restored; this session moved"
    elif target_d.model:
        msg = f"brain posture: {target_d.position} is now designated to {target_d.provider} ({target_d.model}); this session moved"
    else:
        msg = f"brain posture: {target_d.position} is now designated to {target_d.provider}; this session moved"

    if console is not None:
        try:
            console.print(f"[dim]{msg}[/dim]")
        except Exception:  # noqa: BLE001 — plain console / fake without markup kw
            try:
                console.print(msg)
            except Exception:
                pass
    return msg


def is_forced(backend: Any) -> bool:
    return bool(getattr(backend, "posture_forced", None))


def is_moved(backend: Any) -> bool:
    """The layer chose this backend in place of the one asked for: a tier's
    ``@model``, its knobs or a caller's model are the asked brain's and
    must not be set on it."""
    info = getattr(backend, "posture_forced", None)
    return bool(isinstance(info, dict) and info.get("moved"))


# ------------------------------------------------------------ the flip (F1)

def set_posture(position: str, cfg: Any, *, actor: str) -> str:
    """Flip the house to *position* and return the posture now in force.

    The file lives beside the power file and outlives a restart (owner,
    2026-12-14). Written atomic and 0600, with a line in the house audit,
    as the meter's. A position with nothing designated is refused by name
    (decision 7). The return is the effective posture: an environment that
    holds a stricter one still wins (stricter wins, owner 2026-12-13)."""
    from xlii.atomicio import write_text_atomic
    from xlii.power import audit

    token = str(position or "").strip().lower()
    if token not in POSITIONS:
        raise PostureError(f"brain posture is multi, one or paranoid, not {position!r}")
    if token != MULTI and designation(cfg, token) is None:
        raise PostureError(
            f"no {token} provider is designated — nothing was flipped. "
            f"Designate one first: xlii brain designate {token} <provider>"
        )
    write_text_atomic(_posture_path(), token + "\n", mode=0o600)
    audit(actor, f"brain posture {token}")
    return brain_posture()


def _backend_provider(backend: Any) -> str:
    """The provider a live *backend* speaks to: ``xai`` when None or a
    :class:`HomeBackend`, else ``backend.label`` (falling back to ``xai``)."""
    if backend is None:
        return "xai"
    try:
        from xlii.chat_backend import HomeBackend

        if isinstance(backend, HomeBackend):
            return "xai"
    except Exception:  # noqa: BLE001
        pass
    return str(getattr(backend, "label", "") or "").strip() or "xai"


def _turn_provider(agent: Any, backend: Any = None) -> str:
    """The provider a running turn of *agent* is on, read as the brain ledger reads it
    (``brain_ledger.agent_brain``): *backend* if given, else the turn's active backend
    (hired planner, tier row, or agent's own); ``xai`` when it holds none."""
    b = backend
    if b is None:
        tb = getattr(agent, "_turn_backend", None)
        b = tb() if callable(tb) else (
            getattr(agent, "_tier_turn_backend", None) or getattr(agent, "chat_backend", None)
        )
    return _backend_provider(b)


def brake(agent: Any, *, backend: Any = None, cfg: Any = None) -> Optional[str]:
    """Whether the kernel paranoid brake stops *agent*'s running turn now
    (speak-easy #32, posture 2026-12-15 18:40 CST; owner: "yes to all three").

    Returns the paranoid designation's provider name (or ``"undesignated"``
    when paranoid has no designation) when ``brain_posture()`` is ``paranoid``
    and the turn's backend is NOT on the paranoid provider; ``None`` otherwise
    (a turn already on the paranoid provider is never stopped).
    """
    if brain_posture() != PARANOID:
        return None
    use_cfg = cfg if cfg is not None else getattr(agent, "cfg", None)
    if use_cfg is None:
        try:
            from xlii.config import GlobalConfig

            use_cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001
            use_cfg = None
    d = current(use_cfg, PARANOID) if use_cfg is not None else None
    target = d.provider if d is not None else ""
    running = _turn_provider(agent, backend=backend)
    if target and running == target:
        return None
    return target or "undesignated"


def _next_provider_under_multi(cfg: Any, turn_agent: Any) -> str:
    """Resolve *turn_agent*'s own provider under multi-brain without sending
    anything (speak-easy #32, posture 2026-12-15 18:40 CST point 1)."""
    sess = getattr(turn_agent, "session", None)
    seat_name = str(getattr(sess, "seat_name", "") or "").strip()
    if seat_name:
        try:
            from xlii.roster import load_roster

            seat = load_roster().seats.get(seat_name)
            spec = str(getattr(seat, "brain", "") or "").strip() if seat is not None else ""
            if spec:
                return provider_of(cfg, spec)
        except Exception:  # noqa: BLE001
            pass
    tb = getattr(turn_agent, "_turn_backend", None)
    backend = tb() if callable(tb) else (
        getattr(turn_agent, "_tier_turn_backend", None) or getattr(turn_agent, "chat_backend", None)
    )
    pf = getattr(backend, "posture_forced", None) if backend is not None else None
    if isinstance(pf, dict) and pf.get("asked"):
        return provider_of(cfg, str(pf["asked"]))
    if backend is not None and not is_forced(backend):
        return _backend_provider(backend)
    try:
        from xlii.chat_backend import home_provider_name

        return home_provider_name(cfg, raw=True) or "multi-brain"
    except Exception:  # noqa: BLE001
        return "multi-brain"


def _invoke_stopper(stopper: Any, offenders: list[Any]) -> None:
    """Invoke *stopper* on *offenders* (passing *offenders* when the callable
    accepts an argument), else call ``request_cancel`` on each offender."""
    if callable(stopper):
        try:
            import inspect

            sig = inspect.signature(stopper)
            accepts_arg = any(
                p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
                for p in sig.parameters.values()
            )
        except (TypeError, ValueError):
            accepts_arg = False
        try:
            if accepts_arg:
                stopper(offenders)
            else:
                stopper()
            return
        except Exception:  # noqa: BLE001 — flip/designation already stands
            return
    for target in offenders:
        req = getattr(target, "request_cancel", None)
        if callable(req):
            try:
                req()
            except Exception:  # noqa: BLE001
                pass


def flip_session(
    position: str,
    *,
    agent: Any = None,
    state: Any = None,
    actor: str = "human",
    busy: bool = False,
    stop_turn: Any = None,
    running: Any = None,
) -> list[str]:
    """Flip the house to *position* and move *agent* to it when idle.

    Shared by ``/brain`` and the face's posture pill (speak-easy #32, posture
    2026-12-15 06:40 & 18:40 CST; owner: "Stop it" / "yes to all three"). Loads
    ``config.json`` fresh to validate the flip and writes the posture file via
    :func:`set_posture`. When *busy*:

    - follows the kernel brake's rule (:func:`brake`): stops each running turn
      whose backend is NOT on the paranoid provider when the house is in
      paranoid (never stopping a turn already on the paranoid provider);
    - a flip to one-brain or back to multi-brain stops nothing and leaves the
      running turn on the backend it started with (so its ledger line stays
      true). Under multi-brain, one running agent names its own next provider
      (resolved without a posture) and multiple running agents say
      ``the next turns go back to each seat's own brain``.
      *running* names the agents whose turns are running, where the caller
      knows them; left out or empty, the turn is *agent*'s.

    When idle, rebinds and reseats *agent* without copying ``brain_posture`` or
    ``gigwork`` onto the session's config: :func:`current` brings any changed
    designation and its provider row in and records them in the merge base.
    Raises :class:`PostureError` on an invalid or undesignated target.
    """
    from xlii.config import GlobalConfig

    cfg = GlobalConfig.load()
    token = str(position or "").strip().lower()
    prev_pos = brain_posture()
    now = set_posture(token, cfg, actor=actor)
    env_line = (
        f"held at {now} by $XLII_BRAIN_POSTURE in this process (the stricter wins)"
        if now != token
        else ""
    )
    if agent is None:
        return [status_lines(cfg)[0], *([env_line] if env_line else [])]
    if busy:
        label = posture_label(cfg) or _NAMES[now]
        active_agents = list(running or ()) or [agent]
        d_now = designation(cfg, now) if now != MULTI else None
        new_dest = d_now.provider if d_now is not None else "undesignated"
        offenders = [a for a in active_agents if brake(a, cfg=cfg)] if now == PARANOID else []
        if offenders:
            _invoke_stopper(stop_turn, offenders)
            stopped_noun = "the running turns" if len(offenders) > 1 else "the running turn"
            lines = [f"brain posture is now {label}. Stopped {stopped_noun}; the next goes to {new_dest}."]
        elif prev_pos == PARANOID and token == PARANOID:
            lines = [f"brain posture is already paranoid ({new_dest})"]
        else:
            # where the running turn started: the turn's own agent, never taken to be this session's
            started: list[str] = []
            try:
                for turn_agent in active_agents:
                    name = _turn_provider(turn_agent)
                    if name not in started:
                        started.append(name)
            except Exception:  # noqa: BLE001 — the flip is written; the line falls back to this session's agent
                started = [_turn_provider(agent)]
            if len(started) > 1:
                finishes = f"The turns running now finish on {' and '.join(started)}"
            elif len(active_agents) > 1:
                finishes = f"The turns running now finish on {started[0]}"
            else:
                finishes = f"The turn running now finishes on {started[0]}"
            if now == MULTI:
                if len(active_agents) > 1:
                    next_part = "the next turns go back to each seat's own brain"
                else:
                    next_part = f"the next goes to {_next_provider_under_multi(cfg, active_agents[0])}"
            else:
                next_part = f"the next goes to {new_dest}"
            lines = [f"brain posture is now {label}. {finishes}; {next_part}."]
        if env_line:
            lines.append(env_line)
        return lines
    lines = [status_lines(cfg)[0], *([env_line] if env_line else [])]
    live = getattr(agent, "cfg", None) or cfg
    try:
        from xlii.home_brain import rebind_session
        from xlii.repl_cmds.switch import reseat_after_rebind

        rebind_session(agent, live, state)
        reseat_after_rebind(state, agent)
    except Exception as e:  # noqa: BLE001 — the flip stands; the session says why it did not move
        # not "keeps its brain until restarted": the check where its next turn starts
        # (sync_session) tries the move again and refuses that turn while it cannot
        lines.append(
            f"this session has not moved ({type(e).__name__}: {e}); "
            "its next turn tries again, and is refused if it still cannot"
        )
    return lines


def designate(cfg: Any, position: str, provider: str, *, model: str = "",
              lenient: bool = False) -> Designation:
    """Set the designation for *position* in *cfg* (the caller saves it).

    The provider must be ``xai`` with keys or a gigwork provider whose key
    is set (a keyless local one passes), as ``/home`` refuses one today.
    Paranoid takes no ``lenient``. Running the brain test once on it is the
    command's job (decision 7)."""
    from xlii.chat_backend import RESERVED_HOME, gig_providers

    if position not in (ONE, PARANOID):
        raise PostureError(f"designate one or paranoid, not {position!r}")
    name = str(provider or "").strip()
    if not name:
        raise PostureError("designate: which provider?")
    if lenient and position == PARANOID:
        raise PostureError("paranoid is strict by definition; --lenient is for one-brain only")
    if name == RESERVED_HOME:
        try:
            has_keys = bool(cfg.key_pairs())
        except Exception:  # noqa: BLE001 — a config without keys[] has none
            has_keys = False
        if not has_keys:
            raise PostureError("designate xai: no xAI keys in keys[]; nothing was changed")
    else:
        row = gig_providers(cfg).get(name)
        if row is None:
            known = ", ".join(sorted(gig_providers(cfg))) or "none yet"
            raise PostureError(f"designate: no gigwork provider {name!r} (configured: {known}) — "
                               f"add it first: /gigwork add {name}")
        if not row.key_set:
            raise PostureError(f"designate: ${row.api_key_env} is not set for {name} — store it on "
                               "keys:// (or export it); nothing was changed")
    entry: dict = {"provider": name}
    if model:
        entry["model"] = model
    if position == ONE:
        entry["strict"] = not lenient
    block = dict(_block(cfg))
    block[position] = entry
    cfg.brain_posture = block
    d = designation(cfg, position)
    assert d is not None
    return d


# ------------------------------------------------------------ the words (F1)

_NAMES = {MULTI: "multi-brain", ONE: "one-brain", PARANOID: "paranoid"}
USAGE = ("usage: /brain · /brain multi|one|paranoid · "
         "xlii brain designate one|paranoid <provider> [--model <id>] [--lenient]")


def _single_model_note(cfg: Any, d: Designation) -> str:
    """When *d* resolves every rung to a single model (an explicit pin, or a
    provider whose ladder names only one model), return a short plain note
    saying so; else ``""`` (proposals/one-provider.md, F2)."""
    if d.model:
        return f"every rung: {d.model}"
    if cfg is None:
        return ""
    try:
        from xlii.chat_backend import gig_providers
        from xlii.ladders import provider_ladder, xai_ladder

        if d.provider == "xai":
            lad = xai_ladder(cfg)
        else:
            prov = gig_providers(cfg).get(d.provider)
            if prov is None:
                return ""
            lad = provider_ladder(prov)
        models = {r.model for r in lad.values() if r.model}
        if len(models) == 1:
            only = next(iter(models))
            return f"every rung: {only}"
    except Exception:  # noqa: BLE001 — status display never fails
        return ""
    return ""


def posture_label(cfg: Any = None) -> str:
    """Short status/chrome label for the active brain posture (F2).

    Empty string under multi-brain (the unmarked everyday reading, as LIVE is).
    ``one-brain → <provider>`` or ``paranoid → <provider>`` while forced (with
    `` · <model>`` when pinned, or ``→ undesignated`` when none is set).
    """
    position = brain_posture()
    if position == MULTI:
        return ""
    d = current(cfg, position) if cfg is not None else None
    if d is None:
        return f"{_NAMES[position]} → undesignated"
    return f"{_NAMES[position]} → {d.provider}" + (f" · {d.model}" if d.model else "")


def _fresh_cfg_for_display(cfg: Any = None) -> Any:
    """Return a config view fresh against ``config.json`` for UI displays
    (picker rows, menubar pill tooltip) so a designation made in a terminal
    shows up immediately even under multi-brain (speak-easy #32, C d).
    Falls back to *cfg* when ``config.json`` does not exist or cannot load."""
    try:
        from xlii.config import GLOBAL_CONFIG_FILE, GlobalConfig, config_file_stamp

        if not GLOBAL_CONFIG_FILE.exists():
            return cfg
        stamp = config_file_stamp(GLOBAL_CONFIG_FILE)
        if cfg is not None and getattr(cfg, "_posture_config_stamp", None) == stamp:
            return cfg
        return GlobalConfig.load()
    except Exception:  # noqa: BLE001 — display never fails on unreadable config
        return cfg


def chrome_fields(cfg: Any = None, *, include_providers: bool = True) -> dict[str, str]:
    """Server-computed brain-posture fields for ``ChromeState`` (F2 face pill).

    Provider names stay on the desk; pass ``include_providers=False`` for a
    phone glass so only the posture label crosses the wire. Reads fresh from
    ``config.json`` when changed so the pill's tooltip follows designations
    made in a terminal under multi-brain too (C d).
    """
    position = brain_posture()
    if not include_providers:
        return {
            "brain_posture": position,
            "brain_posture_one": "",
            "brain_posture_paranoid": "",
            "brain_posture_label": "" if position == MULTI else _NAMES[position],
        }
    view = _fresh_cfg_for_display(cfg)
    d_one = designation(view, ONE) if view is not None else None
    d_par = designation(view, PARANOID) if view is not None else None
    return {
        "brain_posture": position,
        "brain_posture_one": d_one.provider if d_one is not None else "",
        "brain_posture_paranoid": d_par.provider if d_par is not None else "",
        "brain_posture_label": posture_label(view),
    }


def receipt_fields(backend: Any = None, cfg: Any = None, *, asked: str = "") -> dict[str, str]:
    """Extra receipt keys (``forced``, ``asked``) when a run left under a forced
    brain posture (proposals/one-provider.md, decision 4 & F2).

    Read from the backend's mark, which every backend that leaves while the
    house is forced carries. A backend without one left before the flip: its
    run is not said to be forced, whatever the posture is by the time it is
    filed, and an everyday receipt keeps its exact shape. A run on xAI's own
    plane holds no backend to mark; it is forced when the house is forced to
    xAI, the one case where the layer leaves a pick on that plane. Only brain
    specs/labels are ever returned (never atlas destinations or user text).
    """
    info = getattr(backend, "posture_forced", None) if backend is not None else None
    if isinstance(info, dict) and info.get("posture"):
        pos = str(info.get("posture") or "").strip().lower()
        forced_val = "one-provider" if pos == ONE else pos
        asked_val = str(info.get("asked") or asked or "").strip()
        out = {"forced": forced_val}
        if asked_val:
            out["asked"] = asked_val
        return out
    if backend is not None:
        return {}
    position = brain_posture()
    if position == MULTI:
        return {}
    from xlii.chat_backend import RESERVED_HOME

    d = current(cfg, position) if cfg is not None else None
    if d is None or d.provider != RESERVED_HOME:
        return {}                        # xAI's plane is not where this house is forced to: the run left before
    forced_val = "one-provider" if position == ONE else position
    asked_val = str(asked or "").strip()
    out = {"forced": forced_val}
    if asked_val:
        out["asked"] = asked_val
    return out


def status_lines(cfg: Any) -> list[str]:
    """What ``/brain`` and ``xlii brain`` say: where the house stands, and
    what each position is designated to. Provider names stay on this desk
    (the phone gets the label only, F2)."""
    position = brain_posture()
    env = os.environ.get("XLII_BRAIN_POSTURE", "").strip().lower()
    d = designation(cfg, position) if position != MULTI else None
    if position == MULTI:
        head = "brain posture: multi-brain (every seat on its own brain)"
    elif d is None:
        head = (f"brain posture: {_NAMES[position]} — nothing designated, so every brain turn is refused "
                f"(xlii brain designate {position} <provider>)")
    else:
        head = f"brain posture: {_NAMES[position]} → {d.provider}" + (f" · {d.model}" if d.model else "")
    lines = [head]
    if d is not None:
        note = _single_model_note(cfg, d)
        if note:
            lines.append(f"  rungs:    {note}")
    if env:
        lines.append(f"  held by:  $XLII_BRAIN_POSTURE={env} (the stricter of it and the file wins)")
    for pos in (ONE, PARANOID):
        row = designation(cfg, pos)
        if row is None:
            lines.append(f"  {pos + ':':<9} not designated (xlii brain designate {pos} <provider>)")
            continue
        bits = [row.provider] + ([f"pinned {row.model}"] if row.model else [])
        bits.append("strict" if row.strict else "lenient")
        note = _single_model_note(cfg, row)
        if note and not row.model:
            bits.append(note)
        lines.append(f"  {pos + ':':<9} " + " · ".join(bits))
    lines.append("  flip:     /brain multi · /brain one · /brain paranoid")
    return lines
