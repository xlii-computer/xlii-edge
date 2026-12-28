"""The coding router — a conductor seat's steps across the owner's lanes.

proposals/coding-router.md R0–R2. Off until the owner names the seat
(``/seat edit sarah --router on``): while it is off, ``delegate_harness`` and
the conductor's palette are exactly what they were. On, each
``delegate_harness`` call is one **step** of a **kind** (plan, edit, tests,
review, or a kind the owner named) and runs on a **lane** — an agent CLI the
owner signed in to (``xlii/harness/``: the ACP sessions and the headless
one-shots) or ``api:<gig provider>``, a plain brain call through the gig's
backend. The mode picks the lane:

- ``availability`` — the first usable lane in the owner's order;
- ``auto`` — among usable lanes, the best record on this kind of step (this
  module's step log), then the owner's order;
- ``fine-tune`` — the owner's ``prefer`` row for the kind first, auto for the
  rest.

A lane is usable when it is found (its CLI on PATH, its gig configured), not
known to be signed out, and not cooling. A lane that answers quota, throttled
or signed out (:mod:`xlii.failure_class` ``auth``: a refused key, a CLI's lost
login) cools until its retry-after or a default, and the step moves to the
next lane with a brief: the ask, what is done (the files changed since the
step began), what is left. Running out and signing out are learned, never
forecast. A lane is kept for its whole step: one call is one
step, and calls naming the same ``step`` keep its lane — for the house run, or
for the ``/chat`` room's turn, and only while the routing settings are the
ones it was chosen under. Limits: past ``api_usd_per_day`` (the brain ledger's
router lines today) no ``api:`` lane runs; ``ask_before_api`` asks the owner
before one does (yolo answers for them under the cap, never past it).

Every step leaves a receipt — ``edit → cursor (preferred) → codex (cursor ran
out 14:20)`` — on its tool result, with the reason for each lane; a house
run's steps ride its ``JobResult.route``.

State: the ``coding_router`` section of config.json (every door writes it
through :func:`apply_change`); the cool-down table and the step log under
``~/.xlii/coding-router/``.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

from xlii.failure_class import AUTH, MAX_WAIT_S, QUOTA, THROTTLED, looks_like_quota

ROUTER_FIELD = "coding_router"
ROUTER_SURFACE = "router"          # the brain ledger's surface for an api lane's call

AVAILABILITY = "availability"
AUTO = "auto"
FINE_TUNE = "fine-tune"
MODES = (AVAILABILITY, AUTO, FINE_TUNE)
_MODE_ALIASES = {"finetune": FINE_TUNE, "fine_tune": FINE_TUNE, "fine": FINE_TUNE}

STOCK_KINDS = ("plan", "edit", "tests", "review")
# A step's mode when the conductor names none: a plan is read-only, a review
# reads; an edit or a test step writes the tree.
KIND_MODES = {"plan": "plan", "review": "ask"}
STEP_MODES = ("ask", "plan", "agent")

API_PREFIX = "api:"
# xlii's own worker on the xAI key pool (``keys[]``), as a lane (coding-router
# R4, owner 2026-12-06: "we should use it as workers. the original swarm idea.
# give sarah a fleet of em"). The name is the roster's word for that brain.
POOL_LANE = "pool"
UNAVAILABLE = "unavailable"
HAND_ON = (QUOTA, THROTTLED, AUTH, UNAVAILABLE)
# How long a lane cools when its answer named no wait: a spent allowance is
# done for a while, a throttle passes quickly. The first step after the wait
# tries the lane again; if it is still out, it cools again.
# A signed-out lane is skipped for an hour, or until the owner clears it (the
# pane's "try it now", --router-clear) once it is signed in again.
COOL_DEFAULT_S = {QUOTA: 3600.0, THROTTLED: 120.0, AUTH: 3600.0, UNAVAILABLE: 600.0}
# How a receipt says a lane handed its step on: the route line's word, the
# why's and the brief's.
_HANDED_ON = {QUOTA: ("ran out", "ran out"), THROTTLED: ("throttled", "was throttled"),
              AUTH: ("signed out", "answered signed out"),
              UNAVAILABLE: ("could not start", "could not start")}
RECORD_DAYS = 30
RECORD_MAX_LINES = 4000
API_MAX_TOKENS = 32000
TREE_DIFF_CHARS = 12000
TREE_LIST_MAX = 40
GIT_TIMEOUT_S = 10.0
_KEPT_MAX = 256

# The onboarding interview's ``subscriptions`` answer → the lane it brings, and
# the order a fresh switch seeds the found CLIs in.
SUBSCRIPTION_LANES = (("cursor", "cursor"), ("claude", "claude"), ("chatgpt", "codex"),
                      ("gemini", "gemini"), ("supergrok", "grok"), ("bedrock", "kiro"))
SEED_ORDER = ("cursor", "claude", "codex", "gemini", "grok", "agy", "kimi", "kiro", "meta-muse")

_KIND_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_HARNESS_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")
_API_RE = re.compile(r"^api:([A-Za-z0-9][A-Za-z0-9_.-]{0,63})$")


class RouterConfigError(ValueError):
    """A routing change refused; the message names the fix."""


# --------------------------------------------------------------------- config

@dataclass
class RouterConfig:
    """``coding_router`` in config.json. ``seats`` names the conductor seats the
    router is on for; empty is off, the default."""

    seats: list[str] = field(default_factory=list)
    mode: str = AVAILABILITY
    lanes: list[str] = field(default_factory=list)
    prefer: dict[str, list[str]] = field(default_factory=dict)
    api_usd_per_day: Optional[float] = None
    ask_before_api: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "seats": list(self.seats),
            "mode": self.mode,
            "lanes": list(self.lanes),
            "prefer": {k: list(v) for k, v in self.prefer.items()},
            "limits": {"api_usd_per_day": self.api_usd_per_day,
                       "ask_before_api": bool(self.ask_before_api)},
        }

    def all_lanes(self) -> list[str]:
        """The owner's lanes in order, then any lane only a prefer row names."""
        out = list(self.lanes)
        for row in self.prefer.values():
            for lane in row:
                if lane not in out:
                    out.append(lane)
        return out

    def kinds(self) -> list[str]:
        """The stock kinds, then the ones the owner's rows name."""
        return list(STOCK_KINDS) + [k for k in self.prefer if k not in STOCK_KINDS]


def is_api_lane(lane: str) -> bool:
    return str(lane or "").startswith(API_PREFIX)


def is_pool_lane(lane: str) -> bool:
    return str(lane or "") == POOL_LANE


def spends_api(lane: str) -> bool:
    """Whether *lane* bills an API key by the call (the day's cap and
    ask-before-API are about these): an ``api:`` lane, or the pool."""
    return is_api_lane(lane) or is_pool_lane(lane)


def _lane(raw: Any) -> str:
    """One lane as written: an agent CLI's name (lowercase) or ``api:<gig>``;
    '' when it is neither shape."""
    s = str(raw or "").strip()
    if s.lower().startswith(API_PREFIX):
        s = API_PREFIX + s[len(API_PREFIX):]
        return s if _API_RE.match(s) else ""
    s = s.lower()
    return s if _HARNESS_RE.match(s) else ""


def _split(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [p.strip() for p in raw.split(",") if p.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(p).strip() for p in raw if str(p).strip()]
    return []


def _lane_list(raw: Any) -> list[str]:
    out: list[str] = []
    for item in _split(raw):
        lane = _lane(item)
        if lane and lane not in out:
            out.append(lane)
    return out


def norm_kind(raw: Any) -> str:
    """A step kind: lowercase, a word of letters, digits, ``-`` and ``_``; ''
    when *raw* is not one."""
    s = re.sub(r"\s+", "-", str(raw or "").strip().lower())
    return s if _KIND_RE.match(s) else ""


def _usd(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v >= 0 else None


def parse_config(raw: Any) -> RouterConfig:
    """The section as config.json holds it, read leniently: a malformed entry is
    left out, never raised — a turn never fails on the owner's file. A change
    is checked strictly (:func:`apply_change`)."""
    if not isinstance(raw, dict):
        return RouterConfig()
    seats: list[str] = []
    for s in raw.get("seats") if isinstance(raw.get("seats"), list) else []:
        name = str(s or "").strip()
        if name and name not in seats:
            seats.append(name)
    mode = str(raw.get("mode") or "").strip().lower()
    mode = _MODE_ALIASES.get(mode, mode)
    prefer: dict[str, list[str]] = {}
    rows = raw.get("prefer")
    if isinstance(rows, dict):
        for k, v in rows.items():
            kind, row = norm_kind(k), _lane_list(v)
            if kind and row:
                prefer[kind] = row
    limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
    return RouterConfig(
        seats=seats,
        mode=mode if mode in MODES else AVAILABILITY,
        lanes=_lane_list(raw.get("lanes")),
        prefer=prefer,
        api_usd_per_day=_usd(limits.get("api_usd_per_day")),
        ask_before_api=limits.get("ask_before_api") is True,
    )


def load_config(cfg: Any) -> RouterConfig:
    """The router's settings from a GlobalConfig (or anything with the field)."""
    return parse_config(getattr(cfg, ROUTER_FIELD, None) if cfg is not None else None)


def save_config(cfg: Any, rc: RouterConfig) -> None:
    """Write *rc* into *cfg* and save config.json — the one writer both doors use."""
    setattr(cfg, ROUTER_FIELD, rc.to_dict())
    cfg.save()


def router_on(cfg: Any, seat: str) -> bool:
    """Whether the owner switched the router on for *seat*. Never raises."""
    try:
        name = str(seat or "").strip()
        return bool(name) and name in load_config(cfg).seats
    except Exception:  # noqa: BLE001 — an unreadable section is the router off
        return False


def router_on_anywhere(cfg: Any) -> bool:
    """Whether any seat has the router on (a face's lanes strip shows only then)."""
    try:
        return bool(load_config(cfg).seats)
    except Exception:  # noqa: BLE001
        return False


def _turn_seat(ctx: Any) -> str:
    from xlii.seat_caps import turn_seat

    return turn_seat(ctx)


def router_on_for_turn(ctx: Any) -> bool:
    """Whether this tool call's seat has the router on. A context with no config
    or no seat (the owner's own turn, a bare test double) is off."""
    try:
        return router_on(getattr(ctx, "cfg", None), _turn_seat(ctx))
    except Exception:  # noqa: BLE001
        return False


def harness_lane_names() -> list[str]:
    from xlii.harness.detect import list_harness_names

    return list_harness_names()


def check_lane(raw: Any) -> str:
    """A lane the owner named, checked: an agent CLI xlii drives,
    ``api:<gig provider>``, or ``pool`` (xlii's own worker on the xAI key
    pool). Raises :class:`RouterConfigError` naming them."""
    names = harness_lane_names()
    lane = _lane(raw)
    if not lane or (not is_api_lane(lane) and not is_pool_lane(lane) and lane not in names):
        raise RouterConfigError(
            f"{str(raw).strip()!r} is not a lane — an agent CLI ({', '.join(names)}), api:<gig provider>, "
            f"or {POOL_LANE} (xlii's own worker on the xAI key pool)")
    return lane


def _check_mode(raw: Any) -> str:
    mode = str(raw or "").strip().lower()
    mode = _MODE_ALIASES.get(mode, mode)
    if mode not in MODES:
        raise RouterConfigError(f"mode must be {', '.join(MODES)}; got {str(raw)!r}")
    return mode


def conductor_refusal(seat: str) -> str:
    """Why *seat* cannot take the router ('' when it can): it must be a roster
    seat flagged conductor — the router is a mode of the conductor's hands."""
    from xlii.roster import RosterError, load_roster

    try:
        found = load_roster().seats.get(str(seat or "").strip())
    except RosterError as e:
        return str(e)
    if found is None:
        return f"no seat {seat!r}"
    if not getattr(found, "conductor", False):
        return f"seat {seat!r} is not a conductor — the coding router is a mode of a conductor seat's delegate_harness"
    return ""


def harness_found(name: str) -> bool:
    from xlii.harness.detect import HARNESS_SPECS, resolve_binary

    spec = HARNESS_SPECS.get(name)
    return spec is not None and bool(resolve_binary(spec))


def seed_lanes(cfg: Any) -> list[str]:
    """Lanes for a first switch-on: the agent CLIs on this machine, the ones the
    onboarding interview's subscriptions bring first. No api lane — spending on
    the API is the owner's own choice."""
    meta = getattr(cfg, "onboard", None) or {}
    subs = meta.get("subscriptions") if isinstance(meta, dict) else None
    subs = subs if isinstance(subs, list) else []
    held = [lane for sub, lane in SUBSCRIPTION_LANES if sub in subs]
    order = held + [lane for lane in SEED_ORDER if lane not in held]
    return [lane for lane in order if harness_found(lane) and not _seed_refused(lane)]


def _seed_refused(lane: str) -> bool:
    """A found lane xlii will not seed: agy where it would run on a personal
    Google login (speak-easy #18)."""
    if lane != "agy":
        return False
    from xlii.harness.agy_login import lane_refusal

    return bool(lane_refusal())


def apply_change(cfg: Any, change: dict[str, Any]) -> tuple[RouterConfig, list[str]]:
    """Apply one routing change and save it — the one writer for every door
    (the owner's ``/seat edit`` line, typed or a seat's proposal the owner
    approved, and the pane). See :func:`plan_change` for *change*."""
    rc, notes = plan_change(cfg, change)
    save_config(cfg, rc)
    return rc, notes


def plan_change(cfg: Any, change: dict[str, Any]) -> tuple[RouterConfig, list[str]]:
    """The settings one routing change would leave, and one note per change —
    nothing saved (:func:`apply_change` saves; a proposal's preview reads it).

    *change* may hold ``mode``; ``lanes`` (a list or a comma string; ``[]`` for
    none); ``prefer`` ({kind: lanes}, an empty row removes the kind's row);
    ``limits`` ({``api_usd_per_day``: dollars or None, ``ask_before_api``:
    bool}); ``seat`` with ``on`` (a conductor seat switched on or off — on, with
    no lanes yet, seeds the CLIs found here). Checked strictly: any refused part
    raises :class:`RouterConfigError`."""
    rc = load_config(cfg)
    notes: list[str] = []
    if "mode" in change:
        rc.mode = _check_mode(change["mode"])
        notes.append(f"mode {rc.mode}")
    if "lanes" in change:
        lanes: list[str] = []
        for item in _split(change["lanes"]):
            if item.lower() == "none":
                continue
            lane = check_lane(item)
            if lane not in lanes:
                lanes.append(lane)
        rc.lanes = lanes
        notes.append("lanes " + (", ".join(lanes) if lanes else "none"))
    if "prefer" in change:
        rows = change["prefer"]
        if not isinstance(rows, dict):
            raise RouterConfigError("prefer is kind=lane,lane rows")
        for k, v in rows.items():
            kind = norm_kind(k)
            if not kind:
                raise RouterConfigError(f"{str(k)!r} is not a step kind (a word: plan, edit, tests, review, …)")
            row: list[str] = []
            for item in _split(v):
                lane = check_lane(item)
                if lane not in row:
                    row.append(lane)
            if row:
                rc.prefer[kind] = row
                notes.append(f"prefer {kind} → {', '.join(row)}")
            else:
                rc.prefer.pop(kind, None)
                notes.append(f"prefer {kind}: no row (the mode decides)")
    if "limits" in change:
        lim = change["limits"] if isinstance(change["limits"], dict) else {}
        if "api_usd_per_day" in lim:
            raw = lim["api_usd_per_day"]
            cap = None if raw is None else _usd(raw)
            if raw is not None and cap is None:
                raise RouterConfigError(f"the API cap is dollars a day (3.00), or off; got {str(raw)!r}")
            rc.api_usd_per_day = cap
            notes.append(f"API cap ${cap:.2f}/day" if cap is not None else "API cap off")
        if "ask_before_api" in lim:
            ask = lim["ask_before_api"]
            if not isinstance(ask, bool):
                raise RouterConfigError("ask before API is on or off")
            rc.ask_before_api = ask
            notes.append("ask before an API lane: " + ("yes" if ask else "no"))
    if "on" in change:
        seat = str(change.get("seat") or "").strip()
        if not seat:
            raise RouterConfigError("the switch names a seat")
        if change["on"]:
            why = conductor_refusal(seat)
            if why:
                raise RouterConfigError(why)
            if seat not in rc.seats:
                rc.seats.append(seat)
            notes.insert(0, f"router on for {seat} · mode {rc.mode}")
            if not rc.all_lanes() and "lanes" not in change:
                rc.lanes = seed_lanes(cfg)
                notes.append("lanes " + (", ".join(rc.lanes) + " (the agent CLIs found here)"
                                         if rc.lanes else "none found here — name them with --router-lanes"))
        else:
            rc.seats = [s for s in rc.seats if s != seat]
            notes.insert(0, f"router off for {seat} — delegate_harness drives the harness it names")
    return rc, notes


ROUTER_FLAGS = ("router", "router_mode", "router_lanes", "router_prefer", "router_cap",
                "router_ask", "router_clear")


def _on_off(raw: Any, what: str) -> bool:
    v = str(raw or "").strip().lower()
    if v in ("on", "yes", "true", "1"):
        return True
    if v in ("off", "no", "false", "0"):
        return False
    raise RouterConfigError(f"{what} is on or off; got {str(raw)!r}")


def flags_change(flags: dict[str, str]) -> dict[str, Any]:
    """``/seat edit <seat> --router-…`` flags as a change for
    :func:`apply_change` (``clear`` is the cool-down table's, not the config's)."""
    unknown = [k for k in flags if k not in ROUTER_FLAGS]
    if unknown:
        known = ", ".join("--" + k.replace("_", "-") for k in ROUTER_FLAGS)
        raise RouterConfigError(f"unknown router flag --{unknown[0].replace('_', '-')} (known: {known})")
    change: dict[str, Any] = {}
    if "router" in flags:
        change["on"] = _on_off(flags["router"], "--router")
    if "router_mode" in flags:
        change["mode"] = flags["router_mode"]
    if "router_lanes" in flags:
        change["lanes"] = flags["router_lanes"]
    if "router_prefer" in flags:
        rows: dict[str, str] = {}
        for part in str(flags["router_prefer"]).split(";"):
            if not part.strip():
                continue
            if "=" not in part:
                raise RouterConfigError(f"a prefer row is kind=lane,lane (tests=codex); got {part.strip()!r}")
            k, v = part.split("=", 1)
            rows[k.strip()] = v.strip()
        change["prefer"] = rows
    limits: dict[str, Any] = {}
    if "router_cap" in flags:
        raw = str(flags["router_cap"]).strip().lstrip("$")
        limits["api_usd_per_day"] = None if raw.lower() in ("off", "none", "") else raw
    if "router_ask" in flags:
        limits["ask_before_api"] = _on_off(flags["router_ask"], "--router-ask")
    if limits:
        change["limits"] = limits
    if "router_clear" in flags:
        change["clear"] = str(flags["router_clear"]).strip()
    return change


def apply_flags(cfg: Any, seat: str, flags: dict[str, str]) -> tuple[RouterConfig, list[str]]:
    """The ``/seat edit`` door: *flags* checked and applied for *seat*."""
    change = flags_change(flags)
    notes: list[str] = []
    clear = change.pop("clear", None)
    if clear is not None:
        lane = "" if clear.lower() in ("all", "") else check_lane(clear)
        gone = clear_cooling(lane)
        notes.append(("cleared the cool-down of " + ", ".join(gone)) if gone else "no lane was cooling")
    if "on" in change:
        change["seat"] = seat
    if change:
        rc, more = apply_change(cfg, change)
        notes.extend(more)
    else:
        rc = load_config(cfg)
    if "on" not in change and change and seat not in rc.seats:
        notes.append(f"the router is off for {seat}: /seat edit {seat} --router on")
    return rc, notes


# ---------------------------------------------------------------------- lanes

def _hhmm(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def handed_on(cls: str, *, verb: bool = False) -> str:
    """How a lane that answered *cls* is said: ``ran out`` · ``throttled`` ·
    ``signed out`` on the route line; with *verb*, the why's and brief's
    (``was throttled``, ``answered signed out``)."""
    words = _HANDED_ON.get(cls, (cls, cls))
    return words[1] if verb else words[0]


def cool_reason(cls: str) -> str:
    """A cool-down's class in the owner's words (``auth`` is ``signed out``)."""
    return "signed out" if cls == AUTH else cls


@dataclass(frozen=True)
class LaneStatus:
    """One lane as the router sees it now: found, signed in where that can be
    told (None = cannot tell), cooling until when."""

    lane: str
    found: bool
    signed_in: Optional[bool] = None
    cooling_until: Optional[float] = None
    cooling_class: str = ""
    detail: str = ""

    @property
    def cooling(self) -> bool:
        return self.cooling_until is not None

    @property
    def usable(self) -> bool:
        return self.found and self.signed_in is not False and not self.cooling

    @property
    def state(self) -> str:
        if not self.found:
            return "missing"
        if self.signed_in is False:
            return "signed out"
        if self.cooling:
            return "cooling"
        return "ready"

    def why(self) -> str:
        """Why it is not usable ('' when it is)."""
        st = self.state
        if st == "cooling":
            return f"cooling until {_hhmm(self.cooling_until or 0)} ({cool_reason(self.cooling_class)})"
        if st in ("missing", "signed out"):
            return f"{st} ({self.detail})" if self.detail else st
        return ""

    def mark(self) -> str:
        st = self.state
        if st == "cooling":
            return f"{self.lane} cooling until {_hhmm(self.cooling_until or 0)}"
        if st == "ready" and self.signed_in:
            return f"{self.lane} signed in"
        return f"{self.lane} {st}"

    def to_dict(self) -> dict[str, Any]:
        return {"lane": self.lane, "state": self.state, "found": self.found, "signed_in": self.signed_in,
                "cooling_until": self.cooling_until, "cooling_class": self.cooling_class,
                "detail": self.detail}


# Evidence an agent CLI is signed in: a key in the environment, or the file the
# CLI keeps its login in. No evidence is "cannot tell" (a login can live in an
# OS keychain), never "signed out" — a lane is only skipped on what is known.
_SIGNIN_ENV = {
    "claude": ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"),
    "codex": ("OPENAI_API_KEY", "CODEX_API_KEY"),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "grok": ("XAI_API_KEY",),
    "cursor": ("CURSOR_API_KEY",),
    "kimi": ("KIMI_API_KEY",),
    "kiro": ("AWS_BEARER_TOKEN_BEDROCK",),
}
_SIGNIN_FILES = {
    "claude": (".claude/.credentials.json",),
    "codex": (".codex/auth.json",),
    "gemini": (".gemini/oauth_creds.json",),
}


def _signed_in(name: str) -> Optional[bool]:
    if name == "meta-muse":
        # xlii's own bridge: it runs on the gig slot's key or the env, and nothing else
        from xlii.chat_backend import resolve_gig_key

        return bool(resolve_gig_key("", "META_MUSE_API_KEY"))
    if any(os.environ.get(k, "").strip() for k in _SIGNIN_ENV.get(name, ())):
        return True
    from xlii.project_paths import user_home

    home = user_home()
    files = [home / rel for rel in _SIGNIN_FILES.get(name, ())]
    if name == "codex" and os.environ.get("CODEX_HOME", "").strip():
        files.append(Path(os.environ["CODEX_HOME"]) / "auth.json")
    try:
        if any(p.is_file() for p in files):
            return True
    except OSError:
        pass
    return None


def lane_status(lane: str, cfg: Any, *, cooling: Optional[dict] = None,
                now: Optional[float] = None, gigs: Any = None) -> LaneStatus:
    """*lane*'s status now. *cooling* is :func:`read_cooling`'s table (read when
    not given); *gigs* the gig providers (read from *cfg* when not given)."""
    t = time.time() if now is None else now
    table = read_cooling(now=t) if cooling is None else cooling
    cool = table.get(lane) or {}
    until = cool.get("until") if isinstance(cool.get("until"), (int, float)) and cool["until"] > t else None
    cls = str(cool.get("cls") or "") if until is not None else ""
    if is_api_lane(lane):
        name = lane[len(API_PREFIX):]
        if gigs is None:
            try:
                from xlii.chat_backend import gig_providers

                gigs = gig_providers(cfg)
            except Exception as e:  # noqa: BLE001 — a broken gigwork block: every api lane missing, said why
                return LaneStatus(lane, False, None, until, cls, f"gigwork config: {e}"[:160])
        prov = gigs.get(name) if isinstance(gigs, dict) else None
        if prov is None:
            return LaneStatus(lane, False, None, until, cls, f"no gig provider {name!r}")
        try:
            keyed = bool(prov.key_set)
        except Exception:  # noqa: BLE001
            keyed = False
        detail = str(getattr(prov, "model", "") or "") if keyed else f"no key: {getattr(prov, 'api_key_env', '')}"
        return LaneStatus(lane, True, keyed, until, cls, detail)
    if is_pool_lane(lane):
        n = pool_key_count(cfg)
        if not n:
            return LaneStatus(lane, True, False, until, cls, "no xAI key in keys[] — `xlii keys add`")
        return LaneStatus(lane, True, True, until, cls,
                          f"{n} xAI key{'s' if n != 1 else ''} · {pool_model(cfg)}")
    from xlii.harness.detect import HARNESS_SPECS, resolve_binary

    spec = HARNESS_SPECS.get(lane)
    if spec is None:
        return LaneStatus(lane, False, None, until, cls, "not an agent CLI xlii drives here")
    path = resolve_binary(spec)
    if not path:
        return LaneStatus(lane, False, None, until, cls, f"not on PATH; {spec.auth_hint}")
    if lane == "agy":
        # Never on a personal Google login (speak-easy #18): the lane runs on
        # the SDK driver's API key, or on a CLI login known not to be one.
        from xlii.harness.agy_login import LANE_LINE, lane_refusal

        if lane_refusal():
            return LaneStatus(lane, True, False, until, cls, LANE_LINE)
    return LaneStatus(lane, True, _signed_in(lane), until, cls, str(path))


def pool_key_count(cfg: Any) -> int:
    """How many entries ``keys[]`` names — counted, never opened: the status
    strip reads this every few seconds, and resolving a key unlocks the vault.
    A key that turns out dead is found by the step that uses it (the lane
    cools as signed out)."""
    keys = getattr(cfg, "keys", None)
    return len(keys) if isinstance(keys, (list, tuple)) else 0


def pool_model(cfg: Any) -> str:
    """The model the pool lane's worker runs: the config's worker model."""
    try:
        return str(cfg.get_model_for_role("worker") or "")
    except Exception:  # noqa: BLE001
        return ""


def lanes_status(cfg: Any, rc: Optional[RouterConfig] = None, *,
                 now: Optional[float] = None) -> list[LaneStatus]:
    """Every lane the settings name, in order — the status the pane and the
    face's lanes strip read."""
    rc = rc if rc is not None else load_config(cfg)
    t = time.time() if now is None else now
    table = read_cooling(now=t)
    gigs: Any = None
    if any(is_api_lane(lane) for lane in rc.all_lanes()):
        try:
            from xlii.chat_backend import gig_providers

            gigs = gig_providers(cfg)
        except Exception:  # noqa: BLE001 — lane_status says why per lane
            gigs = None
    return [lane_status(lane, cfg, cooling=table, now=t, gigs=gigs) for lane in rc.all_lanes()]


# ------------------------------------------------------------------- cooling

_LOCK = threading.Lock()


def router_dir() -> Path:
    from xlii.project_paths import xlii_user_root

    return xlii_user_root() / "coding-router"


def _cool_path() -> Path:
    return router_dir() / "cooling.json"


def _read_table() -> dict[str, dict]:
    try:
        data = json.loads(_cool_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    lanes = data.get("lanes") if isinstance(data, dict) else None
    return {str(k): v for k, v in lanes.items() if isinstance(v, dict)} if isinstance(lanes, dict) else {}


def _write_table(table: dict[str, dict]) -> None:
    from xlii.atomicio import write_text_atomic

    try:
        write_text_atomic(_cool_path(), json.dumps({"lanes": table}, indent=2))
    except OSError:
        pass  # a lost cool-down costs one more try of a spent lane, never the step


def read_cooling(*, now: Optional[float] = None) -> dict[str, dict]:
    """The lanes cooling now: ``{lane: {"until", "cls", "at", "note"}}``."""
    t = time.time() if now is None else now
    with _LOCK:
        table = _read_table()
    return {k: v for k, v in table.items()
            if isinstance(v.get("until"), (int, float)) and v["until"] > t}


def cool_lane(lane: str, cls: str, retry_after: Optional[float] = None, *,
              now: Optional[float] = None, note: str = "") -> float:
    """*lane* answered *cls*: it is skipped until its *retry_after* (seconds) or
    the class's default. Returns the time it is usable again."""
    t = time.time() if now is None else now
    wait = retry_after if isinstance(retry_after, (int, float)) and retry_after > 0 else None
    if wait is None:
        wait = COOL_DEFAULT_S.get(cls, COOL_DEFAULT_S[THROTTLED])
    until = t + min(float(wait), MAX_WAIT_S)
    with _LOCK:
        table = {k: v for k, v in _read_table().items()
                 if isinstance(v.get("until"), (int, float)) and v["until"] > t}
        table[lane] = {"until": round(until, 3), "cls": cls, "at": round(t, 3),
                       "note": " ".join(str(note or "").split())[:200]}
        _write_table(table)
    return until


def clear_cooling(lane: str = "") -> list[str]:
    """The owner's word that *lane* (every lane when '') is worth a try now.
    Returns the lanes taken off the table."""
    with _LOCK:
        table = _read_table()
        gone = [k for k in table if not lane or k == lane]
        for k in gone:
            table.pop(k, None)
        if gone:
            _write_table(table)
    return gone


# ------------------------------------------------------------------ failures

# An agent CLI says it ran out in its own words (claude: "usage limit
# reached|<epoch>", "5-hour limit reached ∙ resets 3pm"; codex: "You've hit your
# usage limit … try again in 2 hours 13 minutes"; gemini: "RESOURCE_EXHAUSTED …
# Quota exceeded … retry in 22.9s"). A quota word wins over a throttle word: a
# spent allowance often arrives as a 429. A bare "limit reached" is not one — a
# context window says it too.
_QUOTA_RE = re.compile(
    r"usage limit|hit your (?:usage )?limit|out of (?:credits|usage|quota)|resource[_ ]exhausted"
    r"|quota|insufficient[_ ]credits|credit balance|(?:daily|weekly|monthly|session|plan|\d+-hour) limit", re.I)
_THROTTLE_RE = re.compile(r"rate[- _]?limit|too many requests|\b429\b|overloaded|slow down", re.I)
# A CLI or provider saying it is signed out: a statement, never the hint
# xlii adds to a start failure ("is the harness logged in?"), a CLI's install
# hint ("sign in on first launch"), a bare 401 (a line number) or git's
# "Authentication failed" from a push the agent ran.
_AUTH_RE = re.compile(
    r"not (?:logged|signed) in|(?:log|sign)[- ]?in (?:is )?required|please (?:log|sign)[- ]?in\b"
    r"|authentication required|authentication_error|unauthori[sz]ed|\(401\)|\b(?:http|status|code)\s*:?\s*401\b"
    r"|invalid (?:api[_ -]?key|x-api-key|credentials)|api[_ ]key[_ ]invalid|api key not valid"
    r"|(?:oauth|access|session) token (?:has )?expired|(?:login|credentials) (?:has |have )?expired", re.I)
# A harness that failed to launch or initialize before any turn work — every
# phrase is bound to the harness launch (live: b23 claude "timeout/no response
# for initialize — unknown command \"acp\""; grok "xlii-deep-contexts MCP spawn
# error"; missing CLI binary).
_UNAVAILABLE_RE = re.compile(
    r"no response for initialize"
    r"|\binitialize\b[^\n]*(?:timed?\s*out|timeout|failed)"
    r"|(?:timed?\s*out|timeout|failed)[^\n]*\binitialize\b"
    r"|\bunknown command\b[^\n]*\b(?:acp|initialize)\b|\bharness\b[^\n]*\bunknown command\b"
    r"|\bcli not found\b"
    r"|\bfailed to launch\b"
    r"|\bmcp\b[^\n]*\bspawn\b|\bspawn\b[^\n]*\bmcp\b"
    r"|\b(?:harness|cli)\b[^\n]*\b(?:could not|failed to) start\b"
    r"|\b(?:could not|failed to) start\b[^\n]*\b(?:harness|cli)\b",
    re.I,
)
_EPOCH_RE = re.compile(r"\|(\d{10})(\d{3})?\b")
_WAIT_RE = re.compile(
    r"(?:try again|retry|resets?|available)\s+(?:in|after)\s+"
    r"((?:\d+(?:\.\d+)?\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b[\s,]*(?:and\s+)?)+)", re.I)
_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", re.I)
_UNIT_S = {"d": 86400.0, "h": 3600.0, "m": 60.0, "s": 1.0}


def _wait_in(text: str, now: float) -> Optional[float]:
    m = _EPOCH_RE.search(text)
    if m:
        wait = float(m.group(1)) - now
        if 0 < wait <= MAX_WAIT_S:
            return wait
    m = _WAIT_RE.search(text)
    if m:
        total = sum(float(n) * _UNIT_S[u[0].lower()] for n, u in _PART_RE.findall(m.group(1)))
        if total > 0:
            return min(total, MAX_WAIT_S)
    return None


def classify_failure(text: str, *, now: Optional[float] = None) -> tuple[str, Optional[float]]:
    """A lane's failure text as a :mod:`xlii.failure_class` or router class —
    ``quota``, ``throttled``, ``auth`` (signed out), ``unavailable`` (failed to
    start), or '' for anything else — and the wait it named, if any. Running out
    wins over the others: a spent allowance often arrives as a 429, or beside a
    sign-in word."""
    s = str(text or "")
    if looks_like_quota(s) or _QUOTA_RE.search(s):
        cls = QUOTA
    elif _THROTTLE_RE.search(s):
        cls = THROTTLED
    elif _AUTH_RE.search(s):
        cls = AUTH
    elif _UNAVAILABLE_RE.search(s):
        cls = UNAVAILABLE
    else:
        return "", None
    return cls, _wait_in(s, time.time() if now is None else now)


def exception_class(exc: BaseException) -> tuple[str, Optional[float]]:
    """An api lane's exception: a provider's typed error names its class and its
    ``retry_after`` (``chat_backend.GigQuota`` / ``GigThrottled``), read along
    the causes; else its text is classified."""
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        cls = getattr(cur, "failure_class", "")
        if cls:
            after = getattr(cur, "retry_after", None)
            return str(cls), after if isinstance(after, (int, float)) else None
        cur = cur.__cause__ or cur.__context__
    return classify_failure(str(exc))


# -------------------------------------------------------------------- record

def _log_path() -> Path:
    return router_dir() / "steps.jsonl"


def log_attempt(*, seat: str, kind: str, lane: str, outcome: str, secs: float = 0.0,
                usd: Optional[float] = None, now: Optional[float] = None) -> None:
    """One attempt on the step log: auto's record per kind reads it. Never raises."""
    row = {"ts": round(time.time() if now is None else now, 3), "seat": seat, "kind": kind, "lane": lane,
           "outcome": outcome, "s": round(max(0.0, secs), 1)}
    if usd is not None:
        row["usd"] = round(float(usd), 6)
    try:
        path = _log_path()
        with _LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
    except OSError:
        pass


def lane_record(kind: str, *, now: Optional[float] = None) -> dict[str, tuple[int, int]]:
    """``{lane: (done, tries)}`` on *kind* steps in the last :data:`RECORD_DAYS`
    days. A lane that ran out did no worse at the work, so a quota, a throttle
    or a sign-out is not a try."""
    since = (time.time() if now is None else now) - RECORD_DAYS * 86400
    try:
        lines = _log_path().read_text(encoding="utf-8").splitlines()[-RECORD_MAX_LINES:]
    except OSError:
        return {}
    out: dict[str, list[int]] = {}
    for raw in lines:
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("kind") != kind or float(row.get("ts") or 0) < since:
            continue
        outcome = row.get("outcome")
        if outcome not in ("done", "failed"):
            continue
        rec = out.setdefault(str(row.get("lane") or ""), [0, 0])
        rec[1] += 1
        if outcome == "done":
            rec[0] += 1
    return {k: (v[0], v[1]) for k, v in out.items() if k}


def key_brains(cfg: Any, rc: Optional[RouterConfig]) -> set[str]:
    """The ``gig:<row>`` brains that bill a key an api lane bills. The cap is
    the key's, not the lane's: the conductor's own turns on a row with the same
    key spend the same balance (2026-10-29, one prepaid key for sarah and her
    api lane). A gig worker's line names its model, not its row, so it is not
    here."""
    if cfg is None or rc is None:
        return set()
    try:
        from xlii.chat_backend import gig_providers

        gigs = gig_providers(cfg)
    except Exception:  # noqa: BLE001 — a broken gigwork block: the router's own lines only
        return set()
    envs = {gigs[lane[len(API_PREFIX):]].api_key_env for lane in rc.all_lanes()
            if is_api_lane(lane) and lane[len(API_PREFIX):] in gigs}
    return {f"gig:{name}" for name, prov in gigs.items() if prov.api_key_env in envs}


def api_spent_today(*, now: Optional[float] = None, cfg: Any = None,
                    rc: Optional[RouterConfig] = None) -> float:
    """Dollars the router's api lanes spent today (local midnight on), from the
    brain ledger — and, given *cfg* and *rc*, every other turn on a row that
    bills the same key (:func:`key_brains`). An unpriced call adds nothing — a
    dollar is never invented."""
    try:
        from xlii.brain_ledger import read_lines, window_start

        lines = read_lines(window_start("today", now=now), nodes=False)
    except Exception:  # noqa: BLE001 — an unreadable ledger is no spend known
        return 0.0
    brains = key_brains(cfg, rc)
    total = 0.0
    for r in lines:
        counted = r.get("surface") == ROUTER_SURFACE or r.get("brain") in brains
        if counted and r.get("usd") is not None:
            try:
                total += float(r["usd"])
            except (TypeError, ValueError):
                continue
    return total


# -------------------------------------------------------------------- choose

@dataclass
class Choice:
    """A step's lanes in the order they will be tried, the reason for each, a
    short tag for the receipt line, and the lanes left out with why."""

    lanes: list[str]
    reasons: dict[str, str] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def choose(kind: str, rc: RouterConfig, statuses: list[LaneStatus], *, step_mode: str = "agent",
           record: Optional[dict[str, tuple[int, int]]] = None, api_spent: float = 0.0,
           kept: str = "") -> Choice:
    """The lanes for one *kind* step, from usable lanes only.

    *kept* is the lane this step already runs on (it stays while usable). Then
    by mode: availability — the owner's order; auto — the best record on *kind*
    steps (done+1 over tries+2, so a lane with no record sits at an even half),
    the owner's order breaking ties; fine-tune — the owner's row for *kind*
    first, auto for the rest. An ``api:`` lane answers in text, so a step in
    mode ``agent`` never gets one; past the day's API cap none either, nor the
    pool (:func:`spends_api`), unless the owner is to be asked
    (``ask_before_api``)."""
    by = {s.lane: s for s in statuses}
    rec = record or {}
    cap = rc.api_usd_per_day
    over = cap is not None and api_spent >= cap
    usable: list[str] = []
    skipped: list[tuple[str, str]] = []
    for lane in rc.all_lanes():
        st = by.get(lane)
        if st is None or not st.usable:
            skipped.append((lane, st.why() if st is not None else "no status"))
            continue
        if is_api_lane(lane) and step_mode == "agent":
            skipped.append((lane, "an API lane answers in text; this step edits the tree (mode agent)"))
            continue
        if spends_api(lane) and over and not rc.ask_before_api:
            skipped.append((lane, f"past today's API cap (${api_spent:.2f} of ${cap:.2f})"))
            continue
        usable.append(lane)
    out = Choice(lanes=[], skipped=skipped)

    def take(lane: str, reason: str, tag: str = "") -> None:
        if lane in usable and lane not in out.lanes:
            out.lanes.append(lane)
            out.reasons[lane] = reason
            if tag:
                out.tags[lane] = tag

    if kept:
        take(kept, "kept for this step", "kept")
    if rc.mode == FINE_TUNE:
        for lane in rc.prefer.get(kind, []):
            take(lane, f"your row for {kind} steps", "preferred")
    rest = [lane for lane in usable if lane not in out.lanes]
    if rc.mode in (AUTO, FINE_TUNE):
        def score(lane: str) -> float:
            done, tries = rec.get(lane, (0, 0))
            return (done + 1) / (tries + 2)

        for lane in sorted(rest, key=lambda ln: (-score(ln), usable.index(ln))):
            done, tries = rec.get(lane, (0, 0))
            if tries:
                take(lane, f"record on {kind} steps: {done} of {tries} done", f"record {done}/{tries}")
            else:
                take(lane, f"no record on {kind} steps yet; your order")
    else:
        for lane in rest:
            take(lane, "next usable lane in your order" if out.lanes else "first usable lane in your order")
    return out


# ---------------------------------------------------------------- the brief

def _git(root: Path, *args: str) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


@dataclass
class TreeMark:
    """The work tree when a step began: per-file line counts against the last
    commit, and the untracked files."""

    git: bool
    numstat: dict[str, str] = field(default_factory=dict)
    untracked: set[str] = field(default_factory=set)


def _numstat(root: Path) -> dict[str, str]:
    out = _git(root, "diff", "--numstat", "HEAD")
    if out is None:
        out = _git(root, "diff", "--numstat") or ""
    rows: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            rows[parts[2]] = f"{parts[0]}\t{parts[1]}"
    return rows


def _untracked(root: Path) -> set[str]:
    out = _git(root, "ls-files", "--others", "--exclude-standard") or ""
    return {line for line in out.splitlines() if line.strip()}


def tree_mark(root: Path) -> TreeMark:
    inside = _git(root, "rev-parse", "--is-inside-work-tree")
    if not inside or inside.strip() != "true":
        return TreeMark(git=False)
    return TreeMark(git=True, numstat=_numstat(root), untracked=_untracked(root))


def tree_done(root: Path, start: TreeMark) -> str:
    """The files changed since *start*, one line each (counts against the last
    commit); '' when none or not a git tree."""
    if not start.git:
        return ""
    now_stat, now_new = _numstat(root), _untracked(root)
    lines: list[str] = []
    for path, ad in sorted(now_stat.items()):
        if start.numstat.get(path) != ad:
            added, deleted = ad.split("\t")
            lines.append(f"  {path}  +{added} -{deleted}")
    for path in sorted(set(start.numstat) - set(now_stat)):
        lines.append(f"  {path}  (back as the last commit has it)")
    for path in sorted(now_new - start.untracked):
        lines.append(f"  {path}  (new file)")
    if len(lines) > TREE_LIST_MAX:
        lines = lines[:TREE_LIST_MAX] + [f"  (and {len(lines) - TREE_LIST_MAX} more)"]
    return "\n".join(lines)


def handoff_brief(task: str, kind: str, *, start: TreeMark, done: str, from_lane: str,
                  cls: str, at: float) -> str:
    """What the next lane is handed when *from_lane* ran out (or answered
    signed out) mid-step: the ask, what is done, what is left (decision 4: the
    work lives in the tree)."""
    how = handed_on(cls, verb=True)
    lines = [f"This {kind} step began on {from_lane}, which {how} at {_hhmm(at)}; the step is yours now. "
             "Pick up where it stopped; do not start over.", "", "The ask:", task.strip(), ""]
    if not start.git:
        lines.append("What is done: the work tree is not a git repository, so the changes so far are not "
                     "listed. Read the files the ask names before you change them.")
    elif done:
        lines += ["What is done (files changed since the step began; counts against the last commit):", done]
    else:
        lines.append("What is done: no file has changed since the step began.")
    lines += ["", "What is left: whatever of the ask the changes above do not do yet. Read the changed files "
              "first, keep what is right, then finish the step."]
    return "\n".join(lines)


def tree_context(root: Path) -> str:
    """The work tree for an api lane, which cannot read it: the short status and
    the diff against the last commit, cut at :data:`TREE_DIFF_CHARS`."""
    status = _git(root, "status", "--short")
    if status is None:
        return ""
    rows = status.splitlines()
    head = "\n".join(rows[:80]) + (f"\n(and {len(rows) - 80} more)" if len(rows) > 80 else "")
    diff = _git(root, "diff", "HEAD") or ""
    if len(diff) > TREE_DIFF_CHARS:
        diff = diff[:TREE_DIFF_CHARS] + f"\n… (diff cut at {TREE_DIFF_CHARS} characters)"
    parts = ["git status --short:", head or "(clean)"]
    if diff.strip():
        parts += ["", "git diff HEAD:", diff]
    return "\n".join(parts)


# ------------------------------------------------------------------ receipts

@dataclass
class Attempt:
    lane: str
    outcome: str               # done · failed · quota · throttled · auth
    at: float
    until: Optional[float] = None
    usd: Optional[float] = None
    detail: str = ""


def _usd_label(usd: Optional[float]) -> str:
    if usd is None:
        return "unpriced"
    if 0 < usd < 0.01:
        return "<$0.01"
    return f"${usd:.2f}"


@dataclass
class StepReceipt:
    """Who did one step, in order, and why — the line and the why the result carries."""

    kind: str
    mode: str = "agent"
    step: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    reasons: dict[str, str] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    named: str = ""
    none_left: bool = False

    def line(self) -> str:
        """``edit → cursor (preferred) → codex (cursor ran out 14:20)``."""
        parts: list[str] = []
        prev: Optional[Attempt] = None
        for i, a in enumerate(self.attempts):
            notes: list[str] = []
            if i == 0 and self.tags.get(a.lane):
                notes.append(self.tags[a.lane])
            if prev is not None and prev.outcome in HAND_ON:
                notes.append(f"{prev.lane} {handed_on(prev.outcome)} {_hhmm(prev.at)}")
            if is_api_lane(a.lane) and a.outcome in ("done", "failed"):
                notes.append(_usd_label(a.usd))
            if a.outcome == "failed":
                notes.append("failed")
            parts.append(a.lane + (f" ({'; '.join(notes)})" if notes else ""))
            prev = a
        if self.none_left:
            if prev is not None and prev.outcome in HAND_ON:
                parts.append(f"none left ({prev.lane} {handed_on(prev.outcome)} {_hhmm(prev.at)})")
            else:
                parts.append("none left" if parts else "no usable lane")
        return f"{self.kind} → " + " → ".join(parts)

    def why(self) -> str:
        """``why: cursor — your row for edit steps; cursor ran out 14:20, cooling
        until 15:20; codex — record on edit steps: 3 of 3 done · skipped: …``."""
        bits: list[str] = []
        for a in self.attempts:
            reason = self.reasons.get(a.lane, "")
            bits.append(f"{a.lane} — {reason}" if reason else a.lane)
            if a.outcome in HAND_ON and a.until is not None:
                bits.append(f"{a.lane} {handed_on(a.outcome, verb=True)} {_hhmm(a.at)}, "
                            f"cooling until {_hhmm(a.until)}")
        out = "why: " + ("; ".join(bits) if bits else "no lane could take it")
        if self.skipped:
            out += " · skipped: " + "; ".join(f"{lane} {why}" for lane, why in self.skipped)
        if self.named:
            out += f" · {self.named} was named; the router picks the lane while it is on"
        return out


_RUNS: dict[str, list[str]] = {}
# A step's kept lane: (seat, step) → (lane, the settings it was chosen under,
# what it lives for — see _keep_scope).
_KEPT: dict[tuple[str, str], tuple[str, str, object]] = {}
_RUN_SCOPE = "run"
# The lanes a step is running on in this process right now (the face's strip
# lights them): a token per running step → (lane, kind).
_WORKING: dict[object, tuple[str, str]] = {}


def _working_begin(lane: str, kind: str) -> object:
    token = object()
    with _LOCK:
        _WORKING[token] = (lane, kind)
    return token


def _working_end(token: object) -> None:
    with _LOCK:
        _WORKING.pop(token, None)


def working_lanes() -> dict[str, str]:
    """``{lane: kind}`` for every step running in this process now."""
    with _LOCK:
        return {lane: kind for lane, kind in _WORKING.values()}


def begin_run(seat: str) -> None:
    """A house run of *seat* starts: its steps' receipt lines collect for the
    run's JobResult (one seat, one run — seat_run's rule)."""
    with _LOCK:
        _RUNS[str(seat or "")] = []


def note_step(seat: str, line: str) -> None:
    with _LOCK:
        lines = _RUNS.get(str(seat or ""))
        if lines is not None and line:
            lines.append(line)


def end_run(seat: str) -> str:
    """The run's route — every step's line, ``·``-joined; '' when the router ran
    no step. The run's kept lanes go with it."""
    with _LOCK:
        lines = _RUNS.pop(str(seat or ""), None) or []
        for key in [k for k in _KEPT if k[0] == seat]:
            _KEPT.pop(key, None)
    return " · ".join(lines)


def _settings_mark(rc: RouterConfig) -> str:
    """The routing settings a kept lane was chosen under: a change to the mode,
    the lanes, a prefer row or the limits lets the next call choose afresh."""
    d = rc.to_dict()
    d.pop("seats", None)
    return json.dumps(d, sort_keys=True)


def _keep_scope(ctx: Any, seat: str) -> object:
    """What a kept lane lives for: the house run while one is open for *seat*
    (:func:`begin_run` … :func:`end_run`); otherwise this turn — a ``/chat``
    room's turn ends with its tool context, and its kept lanes with it."""
    with _LOCK:
        if str(seat or "") in _RUNS:
            return _RUN_SCOPE
    token = getattr(ctx, "_router_turn", None)
    if token is None:
        token = object()
        try:
            ctx._router_turn = token
        except Exception:  # noqa: BLE001 — a context that takes no attribute keeps per object
            token = ("ctx", id(ctx))
    return token


def _kept_lane(seat: str, step: str, *, mark: str = "", scope: object = _RUN_SCOPE) -> str:
    if not step:
        return ""
    with _LOCK:
        kept = _KEPT.get((seat, step))
    if kept is None or kept[1] != mark or kept[2] != scope:
        return ""
    return kept[0]


def _keep_lane(seat: str, step: str, lane: str, *, mark: str = "", scope: object = _RUN_SCOPE) -> None:
    if not step:
        return
    with _LOCK:
        for key in [k for k, v in _KEPT.items() if k[0] == seat and v[2] != scope]:
            _KEPT.pop(key, None)       # an ended turn's keeps
        _KEPT[(seat, step)] = (lane, mark, scope)
        while len(_KEPT) > _KEPT_MAX:
            _KEPT.pop(next(iter(_KEPT)))


# ----------------------------------------------------------------------- run

@dataclass
class LaneOutcome:
    """One lane's run of a step: its answer, or its error and the class the
    error names."""

    text: str = ""
    error: str = ""
    files_touched: list[str] = field(default_factory=list)
    cls: str = ""
    retry_after: Optional[float] = None
    usd: Optional[float] = None
    model: str = ""


LaneRunner = Callable[..., LaneOutcome]


def run_harness_lane(lane: str, task: str, *, mode: str, timeout_s: float, root: Path,
                     xli_dir: Path, permission: str = "allow", **_: Any) -> LaneOutcome:
    """An agent CLI's run of a step — the same ``run_delegate`` the conductor's
    harness call drives (an ACP session, or a headless one-shot for codex and
    gemini). Its own tools are not mediated by xlii; :func:`run_step` gates
    agent mode before a lane is chosen."""
    from xlii.harness.delegate import run_delegate

    res = run_delegate(lane, task, mode=mode, permission=permission, project_root=root,
                       xli_dir=xli_dir, timeout_s=timeout_s)
    error = str(getattr(res, "error", "") or "")
    if error:
        cls, after = classify_failure(" ".join([error, *[str(n) for n in getattr(res, "notes", []) or []]]))
        return LaneOutcome(error=error,
                           files_touched=list(getattr(res, "files_touched", None) or []),
                           cls=cls,
                           retry_after=after,
                           model=str(getattr(res, "model", "") or ""))
    return LaneOutcome(text=str(getattr(res, "text", "") or ""),
                       files_touched=list(getattr(res, "files_touched", None) or []),
                       model=str(getattr(res, "model", "") or ""))


def _api_system(mode: str) -> str:
    lead = ("You are one step of a coding task, answering through an API: you see only this message. "
            "You cannot open files, run commands or change the work tree; answer in text. ")
    if mode == "plan":
        return lead + "Give the plan: the steps in order, the files each one touches, and how to check it is done."
    return lead + "Answer the ask. For a review, name each problem with its file and line, the most serious first."


def _api_needs_stream(backend: Any, model: str, max_tokens: int) -> bool:
    cap_attr = getattr(backend, "nonstreaming_cap", None)
    if callable(cap_attr):
        try:
            raw_cap = cap_attr(model)
        except TypeError:
            raw_cap = cap_attr()
        if raw_cap is not None:
            return max_tokens > int(raw_cap)
        return False
    if isinstance(cap_attr, (int, float)):
        return max_tokens > int(cap_attr)
    return False


def run_api_lane(lane: str, task: str, *, cfg: Any, mode: str, root: Path, seat: str = "",
                 kind: str = "", **_: Any) -> LaneOutcome:
    """An ``api:<gig>`` lane's run of a step: one plain call to the gig
    provider's brain with the task and the work tree's status and diff. Its
    spend goes on the brain ledger (surface ``router``), which the day's API
    cap reads."""
    from xlii.chat_backend import CUT_OFF_FINISH, GigError, resolve_gig_backend

    name = lane[len(API_PREFIX):]
    try:
        backend = resolve_gig_backend(cfg, name)
    except GigError as e:
        cls, after = exception_class(e)
        return LaneOutcome(error=str(e), cls=cls, retry_after=after)
    model = str(getattr(backend, "model", "") or "")
    max_tokens = int(getattr(backend, "max_tokens", None) or API_MAX_TOKENS)
    tree = tree_context(root)
    messages = [{"role": "system", "content": _api_system(mode)},
                {"role": "user", "content": task + (f"\n\nThe work tree:\n{tree}" if tree else "")}]
    try:
        if _api_needs_stream(backend, model, max_tokens):
            chunks = backend.create(model=model, messages=messages, max_tokens=max_tokens, stream=True)
            parts: list[str] = []
            finish_reason = ""
            cut_off = ""
            usage = None
            for chunk in chunks:
                if getattr(chunk, "usage", None) is not None:
                    usage = chunk.usage
                for ch in getattr(chunk, "choices", None) or []:
                    delta = getattr(ch, "delta", None)
                    piece = getattr(delta, "content", None) if delta is not None else None
                    if piece:
                        parts.append(str(piece))
                    fr = getattr(ch, "finish_reason", None)
                    if fr:
                        finish_reason = str(fr)
                    co = getattr(ch, "cut_off", None)
                    if co:
                        cut_off = str(co)
            text = "".join(parts)
        else:
            resp = backend.create(model=model, messages=messages, max_tokens=max_tokens)
            choices = getattr(resp, "choices", None) or []
            choice = choices[0] if choices else None
            msg = getattr(choice, "message", None) if choice is not None else None
            text = str(getattr(msg, "content", "") or "")
            finish_reason = str(getattr(choice, "finish_reason", "") or "") if choice is not None else ""
            cut_off = str(getattr(choice, "cut_off", "") or "") if choice is not None else ""
            usage = getattr(resp, "usage", None)
    except Exception as e:  # noqa: BLE001 — the class decides: hand on, or fail the step with it
        cls, after = exception_class(e)
        return LaneOutcome(error=f"{type(e).__name__}: {e}"[:500], cls=cls, retry_after=after, model=model)
    if finish_reason in CUT_OFF_FINISH or cut_off:
        cut_line = f"cut at {max_tokens} tokens"
        text = f"{text}\n{cut_line}" if text else cut_line
    stats = _lane_stats(usage, model, cfg, backend)
    from xlii.brain_ledger import append_lines, turn_lines

    # The agent loop's own ledger line for the call (in · cached · cache_write ·
    # out · thoughts · usd), as the lane's role on the step's kind.
    lines = turn_lines(SimpleNamespace(orch=stats), surface=ROUTER_SURFACE, agent=seat or "conductor",
                       brain=f"gig:{name}")
    for line in lines:
        line.update(role="lane", step=kind)
    append_lines(lines)
    return LaneOutcome(text=text, usd=stats.cost_usd, model=model)


def _lane_stats(usage: Any, model: str, cfg: Any, backend: Any) -> Any:
    """An api lane call's usage priced the way the agent loop prices a call
    (``CallStats.absorb_usage``): the cache-served share of the prompt at the
    cached rate, cache writes at the write rate, and the storage of an explicit
    context cache the call claimed (gemini_native's
    ``xlii_cache_storage_token_hours``) at the storage rate. A model the
    pricing does not know is unpriced (``cost_usd`` None), never invented."""
    from xlii.agent_stats import CallStats

    stats = CallStats(model=model)
    if usage is None:
        return stats
    try:
        from xlii.cost import effective_pricing

        table = effective_pricing(getattr(cfg, "pricing", None) or {}, model, getattr(backend, "pricing", None))
        stats.absorb_usage(usage, model, table)
    except Exception:  # noqa: BLE001 — an odd usage shape or pricing row: its tokens, unpriced
        stats = CallStats(model=model)
        for attr in ("prompt_tokens", "completion_tokens"):
            try:
                setattr(stats, attr, max(0, int(getattr(usage, attr, 0) or 0)))
            except (TypeError, ValueError):
                pass
    return stats


POOL_READ_NOTE = ("This step reads only: answer in text (a plan, a review, findings). "
                  "You hold no write tool on it; change nothing.")


def _pool(cfg: Any) -> Any:
    """The xAI key pool, booted from ``keys[]`` (no management key needed)."""
    from xlii.pool import ClientPool

    return ClientPool.from_config(cfg, require_management=False)


def run_pool_lane(lane: str, task: str, *, cfg: Any, mode: str, root: Path, timeout_s: float = 600.0,
                  seat: str = "", kind: str = "", permission: str = "allow", pool: Any = None,
                  clock: Callable[[], float] = time.monotonic, **_: Any) -> LaneOutcome:
    """The pool lane's run of a step: one of xlii's own workers on an xAI key
    from ``keys[]``, in the step's work tree. A step in mode ``agent`` with its
    writes allowed gets a writer (``write_file`` / ``edit_file`` jailed to
    *root*, the shell behind shellgate) — every tool call passes xlii's own
    gates, under the seat's guard, so unlike a harness lane it needs no owner
    watching and no harness grant. Any other step gets a read-only worker.
    Its spend goes on the brain ledger (surface ``router``, brain ``pool``),
    which the day's API cap reads."""
    from xlii.pool import is_auth_failure
    from xlii.worker_agent import CANCELLED_SENTINEL, STARVED_SENTINEL, WorkerAgent, is_brake_stopped

    writer = mode == "agent" and permission == "allow"
    model = pool_model(cfg)
    try:
        pool = pool if pool is not None else _pool(cfg)
        clients = pool.acquire()
    except Exception as e:  # noqa: BLE001 — no key, a locked vault: the lane is signed out, the step moves on
        return LaneOutcome(error=f"{type(e).__name__}: {e}"[:500], cls=AUTH, model=model)
    from xlii.config import ProjectConfig

    project = ProjectConfig.load(root) or ProjectConfig(
        project_root=Path(root), name=Path(root).name, collection_id="", created_at="",
        local_only=True, conversation_id=f"router-{POOL_LANE}")
    worker = WorkerAgent(clients=clients, project=project, cfg=cfg, worker_writes=writer,
                         role="general", seat_name=seat, seat_guard=bool(seat))
    start = tree_mark(Path(root))
    deadline = clock() + max(1.0, float(timeout_s))
    try:
        text, call = worker.run(task if writer else f"{task}\n\n{POOL_READ_NOTE}",
                                should_stop=lambda: clock() >= deadline)
    except Exception as e:  # noqa: BLE001 — the class decides: hand on, or fail the step with it
        if is_auth_failure(e):
            pool.report_auth_failure(clients)
        cls, after = exception_class(e)
        return LaneOutcome(error=f"{type(e).__name__}: {e}"[:500], cls=cls, retry_after=after, model=model)
    pool.report_success(clients)
    model = str(getattr(call, "model", "") or model)
    try:
        from xlii.brain_ledger import append_lines, turn_lines

        lines = turn_lines(SimpleNamespace(orch=call), surface=ROUTER_SURFACE, agent=seat or "conductor",
                           brain=POOL_LANE)
        for line in lines:
            line.update(role="lane", step=kind)
        append_lines(lines)
    except Exception:  # noqa: BLE001 — the step stands; only its ledger line is lost
        pass
    usd = getattr(call, "cost_usd", None)
    touched = _touched(Path(root), start)
    if text == CANCELLED_SENTINEL:
        return LaneOutcome(error=f"the pool worker ran past {int(timeout_s)} s and was stopped",
                           files_touched=touched, usd=usd, model=model)
    if is_brake_stopped(text):
        return LaneOutcome(error="the pool worker was stopped: the house was flipped to paranoid",
                           files_touched=touched, usd=usd, model=model)
    if text == STARVED_SENTINEL:
        return LaneOutcome(error="the pool worker used all its tool rounds without finishing "
                                 "(split the step smaller)", files_touched=touched, usd=usd, model=model)
    if writer and not touched and not str(text or "").strip():
        return LaneOutcome(error="the pool worker answered nothing and changed nothing",
                           usd=usd, model=model)
    return LaneOutcome(text=str(text or ""), files_touched=touched, usd=usd, model=model)


def _touched(root: Path, start: TreeMark) -> list[str]:
    """The files changed since *start* (a git tree only), by name."""
    if not start.git:
        return []
    now_stat, now_new = _numstat(root), _untracked(root)
    changed = {p for p, ad in now_stat.items() if start.numstat.get(p) != ad}
    changed |= set(start.numstat) - set(now_stat)
    changed |= now_new - start.untracked
    return sorted(changed)


def run_lane(lane: str, task: str, **kw: Any) -> LaneOutcome:
    if is_api_lane(lane):
        return run_api_lane(lane, task, **kw)
    if is_pool_lane(lane):
        return run_pool_lane(lane, task, **kw)
    return run_harness_lane(lane, task, **kw)


def _api_gate(ctx: Any, rc: RouterConfig, lane: str, kind: str, spent: float) -> str:
    """Why *lane* may not run now ('' when it may): with ``ask_before_api`` on,
    the owner says yes first (yolo is their standing yes under the day's cap,
    never past it — past the cap the owner is still asked); no owner here is a
    skip by name, never their no."""
    cap = rc.api_usd_per_day
    over = cap is not None and spent >= cap
    if not rc.ask_before_api or (getattr(ctx, "yolo", False) and not over):
        return ""
    from xlii import tools

    absent = tools.owner_absent(ctx)
    if absent:
        return f"ask before API is on and {tools.no_owner_line(absent)}"
    if getattr(ctx, "console", None) is None:
        return "ask before API is on and no console is attached"
    if over:
        spend = f"${spent:.2f} today, past the ${cap:.2f} cap"
    elif cap is not None:
        spend = f"${spent:.2f} of ${cap:.2f} today"
    else:
        spend = f"${spent:.2f} today"
    try:
        answer = str(tools._confirm(f"run the {kind} step on {lane}? (API spend: {spend}) [y/N] ") or "")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    return "" if answer.strip().lower() in ("y", "yes") else "the owner said no"


def run_step(ctx: Any, args: dict[str, Any], *, runner: Optional[LaneRunner] = None,
             clock: Callable[[], float] = time.time) -> tuple[str, bool]:
    """One ``delegate_harness`` call with the router on: the step's lane chosen,
    kept for the step, handed on when it runs out. Returns ``(content,
    is_error)`` for the tool result; the receipt line and the why ride both."""
    cfg = getattr(ctx, "cfg", None)
    seat = _turn_seat(ctx) or "conductor"
    rc = load_config(cfg)
    task = str(args.get("task", "")).strip()
    if not task:
        return "task is required", True
    mode_raw = str(args.get("mode") or "").strip()
    kind = norm_kind(args.get("kind")) or {"plan": "plan", "ask": "review"}.get(mode_raw, "edit")
    mode = mode_raw or KIND_MODES.get(kind, "agent")
    if mode not in STEP_MODES:
        return "mode must be ask, plan, or agent", True
    # the same gate the router-off call has (security-audit-2026-11 S2): an edit
    # or tests step runs a harness in agent mode, its tools unmediated by xlii
    from xlii.mode_controller import harness_agent_refusal

    from xlii.mode_controller import mediated_writer_refusal

    refusal = harness_agent_refusal(ctx)
    # an outside harness may not edit this turn; the pool's worker may, where
    # the turn's own write locks let a mediated writer run (R4)
    harness_blocked = mode == "agent" and bool(refusal)
    writer_refusal = mediated_writer_refusal(ctx) if mode == "agent" else ""
    if harness_blocked and (writer_refusal or not any(is_pool_lane(ln) for ln in rc.all_lanes())):
        from xlii.harness_grants import offer_rerun

        offer_rerun(ctx)        # a ticket with no grant: the owner gets the line that reruns it with one
        return refusal, True
    try:
        timeout_s = float(args.get("timeout_s", 600))
    except (TypeError, ValueError):
        return "timeout_s must be a number", True
    if timeout_s <= 0:
        return "timeout_s must be positive", True
    step = " ".join(str(args.get("step") or "").split())[:64]
    named = str(args.get("harness") or "").strip().lower()
    t = clock()
    statuses = lanes_status(cfg, rc, now=t)
    record = lane_record(kind, now=t) if rc.mode != AVAILABILITY else {}
    spent = api_spent_today(now=t, cfg=cfg, rc=rc) if (rc.api_usd_per_day is not None or rc.ask_before_api) else 0.0
    mark, scope = _settings_mark(rc), _keep_scope(ctx, seat)
    choice = choose(kind, rc, statuses, step_mode=mode, record=record, api_spent=spent,
                    kept=_kept_lane(seat, step, mark=mark, scope=scope))
    if harness_blocked:
        # only the pool's worker runs: every other lane is an outside harness
        choice.skipped.extend((ln, "an outside harness edits only with the owner present or under their "
                                   "harness grant") for ln in choice.lanes if not is_pool_lane(ln))
        choice.lanes = [ln for ln in choice.lanes if is_pool_lane(ln)]
    elif writer_refusal:
        choice.skipped.extend((ln, writer_refusal) for ln in choice.lanes if is_pool_lane(ln))
        choice.lanes = [ln for ln in choice.lanes if not is_pool_lane(ln)]
    receipt = StepReceipt(kind=kind, mode=mode, step=step, reasons=choice.reasons, tags=choice.tags,
                          skipped=list(choice.skipped), named=named)
    house = not str(getattr(ctx, "seat_room", "") or "")

    def _finish(content: str, is_error: bool) -> tuple[str, bool]:
        if house:
            note_step(seat, receipt.line())
        return content, is_error

    if not choice.lanes:
        receipt.none_left = True
        if harness_blocked:
            from xlii.harness_grants import offer_rerun

            offer_rerun(ctx)    # the pool cannot take it now: the grant is the way to the other lanes
            return _finish(f"{refusal}\nroute: {receipt.line()}\n{receipt.why()}", True)
        fix = "" if rc.all_lanes() else f" — the router names no lanes: /seat edit {seat} --router-lanes <lanes>"
        return _finish(f"delegate_harness: no usable lane for this {kind} step{fix}\n"
                       f"route: {receipt.line()}\n{receipt.why()}", True)
    project = getattr(ctx, "project", None)
    root = Path(getattr(project, "project_root", "."))
    xli_dir = Path(getattr(project, "xli_dir", None) or root / ".xlii")
    start = tree_mark(root)
    run = runner or run_lane
    brief = task
    for lane in choice.lanes:
        if spends_api(lane):
            refused = _api_gate(ctx, rc, lane, kind, spent)
            if refused:
                receipt.skipped.append((lane, refused))
                continue
        t0 = clock()
        token = _working_begin(lane, kind)
        if mode == "agent" and not is_pool_lane(lane):
            from xlii.harness_grants import note_step as note_granted_step

            note_granted_step(ctx, f"{kind} step on {lane}")     # no grant on the turn: nothing noted
        # a harness's writes follow the harness gate; the pool worker's follow the turn's own locks
        locked = writer_refusal if is_pool_lane(lane) else refusal
        try:
            out = run(lane, brief, cfg=cfg, kind=kind, mode=mode, timeout_s=timeout_s, root=root,
                      xli_dir=xli_dir, seat=seat, permission="reject" if locked else "allow")
        finally:
            _working_end(token)
        secs = clock() - t0
        if out.error and out.cls in HAND_ON:
            done = tree_done(root, start)
            if out.cls != UNAVAILABLE or not (done or out.files_touched):
                until = cool_lane(lane, out.cls, out.retry_after, now=t0, note=out.error)
                receipt.attempts.append(Attempt(lane, out.cls, at=t0, until=until, detail=out.error))
                log_attempt(seat=seat, kind=kind, lane=lane, outcome=out.cls, secs=secs, now=t0)
                brief = handoff_brief(task, kind, start=start, done=done, from_lane=lane,
                                      cls=out.cls, at=t0)
                continue
        if out.error:
            receipt.attempts.append(Attempt(lane, "failed", at=t0, usd=out.usd, detail=out.error))
            log_attempt(seat=seat, kind=kind, lane=lane, outcome="failed", secs=secs, usd=out.usd, now=t0)
            return _finish(f"delegate_harness[{lane}] failed: {out.error}\n"
                           f"route: {receipt.line()}\n{receipt.why()}", True)
        receipt.attempts.append(Attempt(lane, "done", at=t0, usd=out.usd))
        log_attempt(seat=seat, kind=kind, lane=lane, outcome="done", secs=secs, usd=out.usd, now=t0)
        _keep_lane(seat, step, lane, mark=mark, scope=scope)
        head = f"[{lane}"
        if is_api_lane(lane) and out.model:
            head += f" · {out.model}"
        if out.files_touched:
            head += f" · touched {len(out.files_touched)} file(s)"
        head += "]"
        return _finish(f"{head}\nroute: {receipt.line()}\n{receipt.why()}\n{out.text or '(empty response)'}",
                       False)
    receipt.none_left = True
    if harness_blocked:
        from xlii.harness_grants import offer_rerun

        offer_rerun(ctx)        # the pool could not finish it: the grant is the way to the other lanes
        return _finish(f"delegate_harness: the pool did not finish this {kind} step, and {refusal}\n"
                       f"route: {receipt.line()}\n{receipt.why()}", True)
    return _finish(f"delegate_harness: no lane left for this {kind} step\n"
                   f"route: {receipt.line()}\n{receipt.why()}", True)


# -------------------------------------------------------------------- palette

def routed_schema(rc: RouterConfig) -> dict[str, Any]:
    """``delegate_harness`` as a conductor with the router on sees it: one call
    per step with its kind; no harness to pick — the router picks."""
    kinds = ", ".join(rc.kinds())
    return {
        "type": "function",
        "function": {
            "name": "delegate_harness",
            "description": (
                "Hand one step of the work to a lane; the coding router is on for you. Split the ask "
                f"into steps and make one call per step, naming its kind ({kinds}). The router picks "
                "the lane from the owner's lanes and settings: an agent CLI the owner is signed in to, "
                "an api: brain, or the pool (xlii's own worker on the owner's xAI keys, which edits "
                "through xlii's gated tools and so runs on any ticket). It keeps the lane for the whole step, and when a lane runs out it "
                "hands the step to the next lane with a brief of what is done. An api: lane answers in "
                "text only (a plan, a review) and sees only the task and the work tree's diff, so put "
                "what it needs in the task; a step that edits runs on an agent CLI in mode agent. The "
                "result's route line names each lane and why; repeat it in your answer. When the owner "
                "asks to route differently, call propose_routing; you never change the routing yourself."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string",
                             "description": "The step's task, whole: what to do and how to tell it is done."},
                    "kind": {"type": "string", "description": f"The step's kind: {kinds}."},
                    "step": {"type": "string",
                             "description": ("Optional name for a step split over several calls; calls "
                                             "with the same name in this ask keep the step's lane.")},
                    "mode": {"type": "string", "enum": ["ask", "plan", "agent"],
                             "description": ("ask/plan = read-only; agent may edit the workspace. Default "
                                             "by kind: plan → plan, review → ask, the rest → agent.")},
                    "timeout_s": {"type": "integer", "description": "Timeout in seconds (default 600)."},
                },
                "required": ["task", "kind"],
            },
        },
    }


def routed_palette(schemas: list[dict], cfg: Any, seat: str) -> list[dict]:
    """*schemas* with ``delegate_harness`` swapped for :func:`routed_schema`
    and ``propose_routing`` added when the router is on for *seat*; the very
    list given when it is off."""
    if not router_on(cfg, seat):
        return schemas
    routed = routed_schema(load_config(cfg))
    out = [routed if s.get("function", {}).get("name") == "delegate_harness" else s for s in schemas]
    if not any(s.get("function", {}).get("name") == PROPOSE_TOOL for s in out):
        out.append(propose_schema())
    return out


def show_lines(cfg: Any, seat: str) -> list[str]:
    """The router's lines for ``/seat show <conductor>``."""
    rc = load_config(cfg)
    if seat not in rc.seats:
        return [f"  router: off  (/seat edit {seat} --router on)"]
    if rc.api_usd_per_day is not None:
        cap = f"${rc.api_usd_per_day:.2f}/day (${api_spent_today(cfg=cfg, rc=rc):.2f} today)"
    else:
        cap = "none"
    lines = [f"  router: on · mode {rc.mode} · API cap {cap} · ask before API: "
             + ("yes" if rc.ask_before_api else "no")]
    statuses = lanes_status(cfg, rc)
    lines.append("  lanes: " + (" · ".join(s.mark() for s in statuses) if statuses else "none"))
    if rc.prefer:
        lines.append("  prefer: " + " · ".join(f"{k} → {', '.join(v)}" for k, v in rc.prefer.items()))
    return lines


# --------------------------------------------------------- the two doors (R3)
#
# R3: nothing changes the routing without the owner's line or the owner's own
# hand on the pane. Talking to the conductor, a change ("use Codex for tests
# from now on") comes back as a PROPOSAL — the exact ``/seat edit`` line, on
# the tape with approve and edit (the seats' ``propose:`` door) or on the
# house job's result — and only the owner running it writes. The pane
# (``router://``) writes through the same :func:`apply_change`.

PROPOSE_TOOL = "propose_routing"
PROPOSE_DESCRIPTION = (
    "Propose a change to how the coding router routes your steps, for the owner to approve — "
    "when the owner asks for one (\"use Codex for tests from now on\", \"plan on the API\", "
    "\"try claude before cursor\", \"cap the API at $2 a day\"). Checks the change against the lanes "
    "xlii drives and puts the exact `/seat edit` line in front of the owner with approve and edit; "
    "nothing changes until the owner runs it. Name only what changes: a prefer row is a kind of step "
    "and its lanes in order (tests: [codex]; an empty list removes the row so the mode decides); "
    "lanes is the whole order; mode is availability, auto or fine-tune (prefer rows are read in "
    "fine-tune, so a row set while the mode is another adds mode fine-tune to the line); api_cap is "
    "dollars a day or off. Say in your answer that it is proposed, not done."
)
PROPOSE_PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "prefer": {
            "type": "object",
            "description": ("Kind of step → its lanes, first tried first: {\"tests\": [\"codex\"]}. Kinds: plan, "
                            "edit, tests, review, or one the owner names. [] removes the kind's row."),
            "additionalProperties": {"type": "array", "items": {"type": "string"}},
        },
        "mode": {"type": "string", "enum": list(MODES)},
        "lanes": {"type": "array", "items": {"type": "string"},
                  "description": "The whole lane order: agent CLIs (cursor, claude, codex, gemini, …), api:<gig provider>, "
                                 "or pool (xlii's own worker on the xAI key pool)."},
        "api_cap": {"type": "string", "description": "Dollars a day for API lanes (\"3.00\"), or \"off\"."},
        "ask_before_api": {"type": "boolean", "description": "Ask the owner before each API lane runs."},
        "reasons": {"type": "string", "description": "The owner's words this change answers, in one line."},
    },
}


def propose_schema() -> dict[str, Any]:
    return {"type": "function",
            "function": {"name": PROPOSE_TOOL, "description": PROPOSE_DESCRIPTION, "parameters": PROPOSE_PARAMETERS}}


def _cap_label(cap: Optional[float]) -> str:
    return f"${cap:.2f}/day" if cap is not None else "none"


def _row_label(row: list[str]) -> str:
    return ", ".join(row) if row else "no row"


def describe_diff(before: RouterConfig, after: RouterConfig) -> list[str]:
    """What changes from *before* to *after*, one item per setting."""
    out: list[str] = []
    for seat in sorted(set(before.seats) | set(after.seats)):
        if (seat in before.seats) != (seat in after.seats):
            out.append(f"router for {seat}: " + ("off → on" if seat in after.seats else "on → off"))
    if before.mode != after.mode:
        out.append(f"mode: {before.mode} → {after.mode}")
    if before.lanes != after.lanes:
        out.append(f"lanes: {', '.join(before.lanes) or 'none'} → {', '.join(after.lanes) or 'none'}")
    kinds = list(STOCK_KINDS) + sorted(k for k in set(before.prefer) | set(after.prefer) if k not in STOCK_KINDS)
    for kind in kinds:
        b, a = before.prefer.get(kind, []), after.prefer.get(kind, [])
        if b != a:
            out.append(f"{kind} steps: {_row_label(b)} → {_row_label(a)}")
    if before.api_usd_per_day != after.api_usd_per_day:
        out.append(f"API cap: {_cap_label(before.api_usd_per_day)} → {_cap_label(after.api_usd_per_day)}")
    if before.ask_before_api != after.ask_before_api:
        yn = {True: "yes", False: "no"}
        out.append(f"ask before an API lane: {yn[before.ask_before_api]} → {yn[after.ask_before_api]}")
    return out


def _flag_value(v: str) -> str:
    """A flag value as the line carries it: bare when shlex reads it whole, else
    in double quotes (lanes and kinds hold no quote or backslash)."""
    return v if v and re.fullmatch(r"[\w@%+=:,./-]+", v) else f'"{v}"'


def change_line(seat: str, change: dict[str, Any]) -> str:
    """The ``/seat edit`` line that makes *change* — what a seat proposes and
    the owner runs. Parts in a fixed order: mode, lanes, prefer rows, cap, ask."""
    parts = ["/seat", "edit", seat]
    if "mode" in change:
        parts += ["--router-mode", str(change["mode"])]
    if "lanes" in change:
        parts += ["--router-lanes", ",".join(change["lanes"]) or "none"]
    if change.get("prefer"):
        rows = ";".join(f"{k}={','.join(v)}" for k, v in change["prefer"].items())
        parts += ["--router-prefer", _flag_value(rows)]
    lim = change.get("limits") or {}
    if "api_usd_per_day" in lim:
        cap = lim["api_usd_per_day"]
        parts += ["--router-cap", "off" if cap is None else f"{float(cap):.2f}"]
    if "ask_before_api" in lim:
        parts += ["--router-ask", "on" if lim["ask_before_api"] else "off"]
    return " ".join(parts)


def _arg_bool(raw: Any, what: str) -> bool:
    if isinstance(raw, bool):
        return raw
    return _on_off(raw, what)


def proposal_change(args: dict[str, Any]) -> dict[str, Any]:
    """A ``propose_routing`` call's arguments as a change for
    :func:`plan_change` (still unchecked)."""
    change: dict[str, Any] = {}
    if str(args.get("mode") or "").strip():
        change["mode"] = str(args["mode"])
    if args.get("lanes") is not None:
        change["lanes"] = _split(args["lanes"])
    prefer = args.get("prefer")
    if isinstance(prefer, dict):
        if prefer:
            change["prefer"] = {str(k): _split(v) for k, v in prefer.items()}
    elif isinstance(prefer, str) and prefer.strip():
        # the flag's own spelling, "tests=codex;plan=api:anthropic"
        change["prefer"] = flags_change({"router_prefer": prefer})["prefer"]
    elif prefer not in (None, ""):
        raise RouterConfigError('prefer is {kind: [lanes]} — {"tests": ["codex"]}')
    limits: dict[str, Any] = {}
    cap = str(args.get("api_cap") if args.get("api_cap") is not None else "").strip().lstrip("$")
    if cap:
        limits["api_usd_per_day"] = None if cap.lower() in ("off", "none") else cap
    if args.get("ask_before_api") is not None:
        limits["ask_before_api"] = _arg_bool(args["ask_before_api"], "ask_before_api")
    if limits:
        change["limits"] = limits
    return change


def _canonical_change(before: RouterConfig, after: RouterConfig, raw: dict[str, Any]) -> dict[str, Any]:
    """Only what *raw* changes, in the settings' own spelling (a lane or kind
    as the file keeps it)."""
    canon: dict[str, Any] = {}
    if after.mode != before.mode:
        canon["mode"] = after.mode
    if "lanes" in raw and after.lanes != before.lanes:
        canon["lanes"] = list(after.lanes)
    rows: dict[str, list[str]] = {}
    for k in (raw.get("prefer") or {}):
        kind = norm_kind(k)
        if kind and before.prefer.get(kind, []) != after.prefer.get(kind, []):
            rows[kind] = list(after.prefer.get(kind, []))
    if rows:
        canon["prefer"] = rows
    lim: dict[str, Any] = {}
    if after.api_usd_per_day != before.api_usd_per_day:
        lim["api_usd_per_day"] = after.api_usd_per_day
    if after.ask_before_api != before.ask_before_api:
        lim["ask_before_api"] = after.ask_before_api
    if lim:
        canon["limits"] = lim
    return canon


def propose_routing(ctx: Any, args: dict[str, Any]) -> tuple[str, bool]:
    """The conductor's proposal of a routing change: checked, reduced to what
    changes, and handed to the owner as the ``/seat edit`` line — through the
    ``propose:`` door (approve / edit on the face, a house job's result), else
    returned for the owner to run. Writes nothing. ``(content, is_error)``."""
    cfg = getattr(ctx, "cfg", None)
    seat = _turn_seat(ctx)
    if not seat or not router_on(cfg, seat):
        who = seat or "this seat"
        return (f"propose_routing: the coding router is off for {who}; the owner turns it on "
                f"(/seat edit {seat or 'sarah'} --router on, or the router pane)"), True
    before = load_config(cfg)
    try:
        raw = proposal_change(args)
        if not raw:
            return ("propose_routing: name what changes — prefer rows, lanes, mode, api_cap or "
                    "ask_before_api"), True
        after, _ = plan_change(cfg, raw)
        canon = _canonical_change(before, after, raw)
        # a prefer row is read in fine-tune mode: a row set under another mode
        # brings the mode with it, so what the owner asked for takes effect
        mode_added = bool("mode" not in raw and after.mode != FINE_TUNE
                          and any(canon.get("prefer", {}).values()))
        if mode_added:
            canon["mode"] = FINE_TUNE
            after, _ = plan_change(cfg, canon)
    except RouterConfigError as e:
        return f"propose_routing: {e}", True
    if not canon:
        return "propose_routing: nothing to propose — the settings already say so", False
    line = change_line(seat, canon)
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": seat, "name": "coding router"})
            loaded = True
        except Exception:  # noqa: BLE001 — no door: the owner is handed the line instead
            loaded = False
    where = ("proposed to the owner — nothing changes until they approve it"
             if loaded else "the owner runs this line to make it; nothing changes until they do")
    out = [f"proposed a routing change ({where}):", line,
           "it changes: " + "; ".join(describe_diff(before, after))]
    if mode_added:
        out.append("prefer rows are read in fine-tune mode, so the line also sets the mode")
    reasons = " ".join(str(args.get("reasons") or "").split())[:300]
    if reasons:
        out.append(f"asked: {reasons}")
    return "\n".join(out), False


def live_cfg() -> Any:
    """The sitting's live config, else config.json read fresh."""
    try:
        from xlii.active_session import active_session

        cfg = getattr(active_session(), "cfg", None)
        if cfg is not None:
            return cfg
        from xlii.config import GlobalConfig

        return GlobalConfig.load()
    except Exception:  # noqa: BLE001 — no config: nothing to preview against
        return None


def seat_edit_router_flags(line: str) -> Optional[tuple[str, dict[str, str]]]:
    """``(seat, router flags)`` of a ``/seat edit <seat> --router…`` line;
    None for any other line. The flags read as ``/seat edit`` reads them."""
    import shlex

    try:
        parts = shlex.split(str(line or ""))
    except ValueError:
        return None
    if len(parts) < 4 or parts[0] != "/seat" or parts[1] != "edit" or parts[2].startswith("--"):
        return None
    flags: dict[str, str] = {}
    i = 3
    while i < len(parts):
        if parts[i].startswith("--") and i + 1 < len(parts):
            flags[parts[i][2:].replace("-", "_")] = parts[i + 1]
            i += 2
        else:
            i += 1
    router = {k: v for k, v in flags.items() if k == "router" or k.startswith("router_")}
    return (parts[2], router) if router else None


def line_preview(line: str, cfg: Any = None) -> str:
    """What a proposed ``/seat edit <seat> --router…`` line changes, read by
    code from the line and the settings now — the face shows it under the
    proposal, so the owner approves facts, never a seat's words. '' for any
    other line."""
    got = seat_edit_router_flags(line)
    if got is None:
        return ""
    seat, flags = got
    cfg = cfg if cfg is not None else live_cfg()
    if cfg is None:
        return ""
    try:
        change = flags_change(flags)
        change.pop("clear", None)
        if "on" in change:
            change["seat"] = seat
        before = load_config(cfg)
        after, _ = plan_change(cfg, change)
    except RouterConfigError as e:
        return f"routing: refused as it stands — {e}"
    except Exception:  # noqa: BLE001 — a preview that cannot be read is not shown
        return ""
    diff = describe_diff(before, after)
    return "routing: " + ("; ".join(diff) if diff else "no change — the settings already say so")


def conductor_seats() -> list[str]:
    """The roster's conductor seats, by name ([] when the roster cannot be read)."""
    try:
        from xlii.roster import load_roster

        return sorted(name for name, s in load_roster().seats.items() if getattr(s, "conductor", False))
    except Exception:  # noqa: BLE001
        return []


def lane_label(st: LaneStatus) -> str:
    """A lane's mark in words: signed in · found (its login cannot be told) ·
    cooling until hh:mm · signed out · missing."""
    state = st.state
    if state == "cooling":
        return f"cooling until {_hhmm(st.cooling_until or 0)}"
    if state == "ready":
        return "signed in" if st.signed_in else "found"
    return state


def _lane_title(st: LaneStatus) -> str:
    label = lane_label(st)
    if st.state == "cooling":
        return f"{st.lane} — {label} ({cool_reason(st.cooling_class)})"
    if st.state == "ready" and not st.signed_in:
        return f"{st.lane} — found; its login cannot be told"
    if st.detail and st.state != "ready":
        return f"{st.lane} — {label} ({st.detail})"
    return f"{st.lane} — {label}"


def status_lines(cfg: Any) -> list[str]:
    """The router's card for ``/router``: who it is on for, the mode, each lane,
    the prefer rows, the limits, and the doors that change them."""
    rc = load_config(cfg)
    conductors = conductor_seats()
    if rc.seats:
        head = f"coding router: on for {', '.join(rc.seats)} · mode {rc.mode}"
    elif conductors:
        head = f"coding router: off (/seat edit {conductors[0]} --router on)"
    else:
        head = "coding router: off — it is a mode of a conductor seat, and the roster has none"
    lines = [head]
    statuses = lanes_status(cfg, rc) if rc.all_lanes() else []
    if statuses:
        lines.append("lanes, in the order they are tried:")
        for st in statuses:
            note = "" if st.lane in rc.lanes else "  (only in a prefer row)"
            lines.append(f"  {st.lane}  {lane_label(st)}{note}")
    else:
        lines.append("lanes: none")
    if rc.prefer:
        lines.append("prefer rows (read in fine-tune mode): "
                     + " · ".join(f"{k} → {', '.join(v)}" for k, v in rc.prefer.items()))
    spent = f" (${api_spent_today(cfg=cfg, rc=rc):.2f} today)" if rc.api_usd_per_day is not None else ""
    lines.append(f"API cap: {_cap_label(rc.api_usd_per_day)}{spent} · ask before an API lane: "
                 + ("yes" if rc.ask_before_api else "no"))
    seat = (rc.seats or conductors or ["<conductor>"])[0]
    lines.append(f"change it: /seat edit {seat} --router-mode|--router-lanes|--router-prefer|--router-cap|"
                 "--router-ask|--router-clear · on the face, /router opens its pane")
    return lines


def strip_state(cfg: Any, *, now: Optional[float] = None,
                found: Optional[list[LaneStatus]] = None) -> Optional[dict[str, Any]]:
    """The face's lanes strip while the router is on for any seat: each lane's
    mark and whether a step runs on it now. None while it is off — the strip
    hides. *found* is an earlier :func:`lanes_status` to reuse (the strip asks
    every few seconds; a login is looked up less often): its cool-downs are
    read fresh either way."""
    rc = load_config(cfg)
    if not rc.seats:
        return None
    t = time.time() if now is None else now
    table = read_cooling(now=t)
    by = {s.lane: s for s in (found if found is not None else lanes_status(cfg, rc, now=t))}
    working = working_lanes()
    lanes: list[dict[str, Any]] = []
    for lane in rc.all_lanes():
        st = by.get(lane)
        if st is None:
            st = lane_status(lane, cfg, cooling=table, now=t)
        cool = table.get(lane) or {}
        until = cool.get("until") if isinstance(cool.get("until"), (int, float)) else None
        st = LaneStatus(st.lane, st.found, st.signed_in, until, str(cool.get("cls") or "") if until else "",
                        st.detail)
        title = _lane_title(st)
        if lane in working:
            title += f" · working: {working[lane]} step"
        lanes.append({"lane": lane, "state": "signed in" if st.state == "ready" and st.signed_in
                      else ("found" if st.state == "ready" else st.state),
                      "until": _hhmm(until) if until else "", "working": lane in working,
                      "kind": working.get(lane, ""), "title": title})
    return {"mode": rc.mode, "seats": list(rc.seats), "lanes": lanes}
