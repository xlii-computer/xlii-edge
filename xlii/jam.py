"""Jams — named multi-brain presets over the gigwork seam (Phase B, G3).

A **jam** is a named preset, not a graph: *who* (members = backend + kit) +
*how many* (max_parallel cap) + *merge policy* + *budget* (the cap itself;
unbounded fan-out is refused). ``write`` is always false — members are
read-only ``WorkerAgent`` passes, in parallel, then one merge step combines
the answers.

Member backends (proposals/jam-brains.md J0):

* ``home`` — the home brain, whatever it is: the xAI plane on an xAI home,
  the home provider's backend on a foreign one.
* ``xai`` — xAI, and only xAI (the xAI pool / clients). On a foreign home
  with no xAI key it is unreachable, and the jam says so.
* anything else — a configured gig provider (``gig`` = the default gig).

Every member and the merge are resolved before the first paid pass; one
that cannot be reached fails the jam by name — never a jam that quietly
runs with fewer brains than it names.

``/jam`` is the only command (nested: ``/gigwork jam``). Config key is
``gigwork.jams``.

Merge policies:

* ``synth_conflicts`` — one home-brain chat call that surfaces agreements,
  conflicts, and a short verdict. The synthesis must not invent content.
* ``concat_digest`` — no model call; answers formatted under member headers.

Stock jams ship as data (config can override or add under
``gigwork.jams``). The ``"gig"`` backend slot means "the default gig":
the first provider in ``gigwork.defaults.allow``, else the sole/first
configured provider — so ``/jam second-opinion`` works the moment one
provider exists, with no extra config.

Not swarm (no writers, no worktrees), not fleet (no job kind), no nesting —
jam members never dispatch further workers.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from xlii.chat_backend import (
    GigError,
    gig_allowlist,
    gig_providers,
    home_is_xai,
    home_provider_name,
    resolve_gig_backend,
    resolve_home_backend,
)
from xlii.ladders import RUNGS

_VALID_KITS = frozenset({"explore", "research", "bash", "general"})
_VALID_MERGES = frozenset({"synth_conflicts", "concat_digest"})
_HOME_NAME = "home"
_XAI_NAME = "xai"
_HOME_NAMES = frozenset({_XAI_NAME, _HOME_NAME})
_DEFAULT_GIG_SLOT = "gig"

# Hard ceiling regardless of config — a jam is a handful of brains, not a fleet.
MAX_MEMBERS = 6
HEAVY_MEMBERS = 4   # owner 2026-11-20: "i think 4x is best approach"

# Stock presets (proposals/gigwork.md Phase B). Pure data; "gig" binds at
# resolve time to the default gig provider, "home" to the home brain
# (jam-brains J0). write is locked false.
STOCK_JAMS: dict[str, dict[str, Any]] = {
    "second-opinion": {
        "members": [
            {"backend": "home", "kit": "explore"},
            {"backend": "gig", "kit": "explore"},
        ],
        "merge": "synth_conflicts",
        "max_parallel": 2,
        "write": False,
    },
    "debate": {
        "members": [
            {"backend": "gig", "kit": "explore"},
            {"backend": "home", "kit": "explore"},
        ],
        "merge": "synth_conflicts",
        "max_parallel": 2,
        "write": False,
    },
    # J2: the tiers of the same names are these jams — one home member on
    # the rung (a single member is the owner's full turn when /tier names it).
    # Shadow one in gigwork.jams to move the tier (e.g. fast → kimi@fast).
    "fast": {
        "members": [{"backend": "home", "rung": "fast", "kit": "explore"}],
        "merge": "synth_conflicts",
        "max_parallel": 1,
        "write": False,
    },
    "expert": {
        "members": [{"backend": "home", "rung": "expert", "kit": "explore"}],
        "merge": "synth_conflicts",
        "max_parallel": 1,
        "write": False,
    },
    # J3: heavy as 4× — four home members on the expert rung, each working the
    # whole question with the live web (the provider's own search), merged on
    # the top rung. The faux Grok Heavy, on any brain.
    "heavy": {
        "members": [{"backend": "home", "rung": "expert", "kit": "research"}
                    for _ in range(HEAVY_MEMBERS)],
        "merge": "synth_conflicts",
        "merge_rung": "top",
        "max_parallel": HEAVY_MEMBERS,
        "write": False,
    },
    "scout": {
        "members": [
            {"backend": "gig", "kit": "explore"},
            {"backend": "gig", "kit": "explore"},
        ],
        "merge": "concat_digest",
        "max_parallel": 3,
        "write": False,
    },
}

_SYNTH_PROMPT = (
    "You are merging {n} independent answers to the same question. Each was "
    "produced on its own, with no knowledge of the others.\n\n"
    "Question:\n{question}\n\n{answers}\n"
    "Write a synthesis with exactly these sections:\n"
    "## Agreements — claims the answers share (state them once, plainly).\n"
    "## Conflicts — where they disagree or one covers ground the other missed; "
    "be specific about which member said what.\n"
    "## Verdict — a short judgment of which claims to trust and what remains "
    "uncertain.\n"
    "Use only content from the answers; do not add new claims of your own. "
    "Keep each source an answer cites (a URL) beside the claim it supports, and "
    "when any answer cited one, end with ## Sources — every cited URL, once."
)


@dataclass(frozen=True)
class JamMember:
    backend: str          # "home" (the home brain), "xai" (xAI only) or a gig provider
    kit: str = "explore"  # tool palette — the agent-tool API calls this `role`
    model: str = ""       # per-member override; "" = the backend's own model
    # jam-brains J2: a rung of the member's brain's ladder (fast | expert |
    # top, xlii/ladders.py); "" = the brain's own model. Never with ``model``.
    rung: str = ""

    @property
    def is_home(self) -> bool:
        """Not a gig: ``home`` or ``xai`` — no gig binding, no allowlist."""
        return self.backend in _HOME_NAMES

    @property
    def label(self) -> str:
        base = f"{self.backend}({self.kit})"
        pick = self.model or self.rung
        return f"{base}@{pick}" if pick else base

    @property
    def token(self) -> str:
        """The member as ``backend[:kit][@model]`` — the /jam add syntax, so
        a configured jam can round-trip into an editable command line."""
        out = self.backend
        if self.kit != "explore":
            out += f":{self.kit}"
        if self.model or self.rung:
            out += f"@{self.model or self.rung}"
        return out


@dataclass(frozen=True)
class JamSpec:
    name: str
    members: tuple[JamMember, ...]
    merge: str
    max_parallel: int  # mandatory cap (the budget): how many brains at once
    write: bool = False  # v1 lock: True is refused at validate time
    # jam-brains J2: the rung the synth merge runs on — of the jam's brain
    # when every member shares one, else of the home brain.
    merge_rung: str = "top"


@dataclass
class MemberResult:
    member: JamMember
    text: str = ""
    error: str = ""
    model: str = ""
    brain: str = ""       # the provider that answered: "xai", "anthropic", a gig
    iterations: int = 0
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def ok(self) -> bool:
        return not self.error


class FanOut:
    """A jam run's one deep-research fan-out (jam-brains J3b; owner
    2026-11-21: "with one fan out per run"). The first research member to
    call deep_research takes it; every other is told who did."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.taken_by = ""
        self.searches = 0   # sub-queries the fan-out ran, for the receipt

    def take(self, who: str) -> bool:
        with self._lock:
            if self.taken_by:
                return False
            self.taken_by = who or "a member"
            return True


@dataclass
class JamResult:
    spec: JamSpec
    results: list[MemberResult] = field(default_factory=list)
    merged: str = ""
    synth_model: str = ""
    synth_brain: str = ""  # the provider the merge ran on
    fanout_by: str = ""    # the member that took the run's fan-out (J3b), '' = none
    fanout_searches: int = 0

    @property
    def synth_label(self) -> str:
        """``anthropic · claude-sonnet-5`` — the merge's brain and model."""
        if not self.synth_model:
            return ""
        return f"{self.synth_brain} · {self.synth_model}" if self.synth_brain else self.synth_model

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.ok)


def _default_gig(cfg: Any) -> str:
    """The provider the ``"gig"`` slot binds to: first allowlisted, else the
    sole/first configured. No provider → GigError whose message is the fix.

    On a foreign home the home's own row is a configured provider too; the
    slot skips it while another exists — a second opinion is another brain,
    not the home asked twice (jam-brains J0)."""
    providers = gig_providers(cfg)
    home = "" if home_is_xai(cfg) else home_provider_name(cfg)
    others = {n: p for n, p in providers.items() if n != home} or providers
    for name in gig_allowlist(cfg):
        if name in others:
            return name
    if others:
        return sorted(others)[0]
    raise GigError(
        "no gig provider configured — a stock jam needs one foreign brain. "
        "Add one first: /gigwork add <preset>  (see /gigwork presets)"
    )


def _spec_from_raw(name: str, raw: Any) -> JamSpec:
    """Validate one raw jam block into a :class:`JamSpec` (the shared
    path for config-loaded and ``/jam add``-built jams — one validator,
    identical messages)."""
    if not isinstance(raw, dict):
        raise GigError(f"gigwork.jams.{name}: expected an object")
    raw_members = raw.get("members")
    if not isinstance(raw_members, list) or not raw_members:
        raise GigError(f"gigwork.jams.{name}: members must be a non-empty list")
    if len(raw_members) > MAX_MEMBERS:
        raise GigError(
            f"gigwork.jams.{name}: {len(raw_members)} members exceeds the "
            f"cap of {MAX_MEMBERS} — a jam is a handful of brains, not a fleet"
        )
    members: list[JamMember] = []
    for i, m in enumerate(raw_members):
        if not isinstance(m, dict):
            raise GigError(f"gigwork.jams.{name}: members[{i}] must be an object")
        backend = str(m.get("backend", "")).strip()
        if "role" in m and "kit" not in m:
            raise GigError(
                f"gigwork.jams.{name}: members[{i}] key 'role' was renamed "
                "to 'kit' (explore|research|bash|general) — 'role' means persona "
                "loadouts elsewhere in xlii"
            )
        kit = str(m.get("kit", "explore")).strip().lower() or "explore"
        if not backend:
            raise GigError(f"gigwork.jams.{name}: members[{i}] needs a backend")
        if kit not in _VALID_KITS:
            raise GigError(
                f"gigwork.jams.{name}: members[{i}] kit {kit!r} "
                f"(valid: {', '.join(sorted(_VALID_KITS))})"
            )
        model = str(m.get("model", "")).strip()
        rung = str(m.get("rung", "") or "").strip().lower()
        if model.lower() in RUNGS:
            # ``home@fast``: the @ slot names a rung as readily as a model
            if rung:
                raise GigError(f"gigwork.jams.{name}: members[{i}] names two rungs")
            model, rung = "", model.lower()
        if rung and rung not in RUNGS:
            raise GigError(
                f"gigwork.jams.{name}: members[{i}] rung {rung!r} "
                f"(valid: {', '.join(RUNGS)})"
            )
        if rung and model:
            raise GigError(
                f"gigwork.jams.{name}: members[{i}] names a model and a rung — one or the other"
            )
        members.append(JamMember(backend=backend, kit=kit, model=model, rung=rung))
    merge = str(raw.get("merge", "synth_conflicts"))
    if merge not in _VALID_MERGES:
        raise GigError(
            f"gigwork.jams.{name}: merge {merge!r} "
            f"(valid: {', '.join(sorted(_VALID_MERGES))})"
        )
    merge_rung = str(raw.get("merge_rung", "top") or "top").strip().lower()
    if merge_rung not in RUNGS:
        raise GigError(
            f"gigwork.jams.{name}: merge_rung {merge_rung!r} (valid: {', '.join(RUNGS)})"
        )
    max_parallel = raw.get("max_parallel", 2)
    if not isinstance(max_parallel, int) or isinstance(max_parallel, bool) or max_parallel < 1:
        raise GigError(f"gigwork.jams.{name}: max_parallel must be a positive int")
    write = raw.get("write", False)
    if write is True:
        raise GigError(
            f"gigwork.jams.{name}: write: true is refused — jams are "
            "read-only (write: false)"
        )
    if write not in (False, None):
        raise GigError(f"gigwork.jams.{name}: write must be false")
    return JamSpec(
        name=name, members=tuple(members), merge=merge,
        max_parallel=min(max_parallel, MAX_MEMBERS),
        write=False, merge_rung=merge_rung,
    )


def _user_jams(cfg: Any) -> dict[str, Any]:
    """Configured crews from ``gigwork.jams``."""
    block = getattr(cfg, "gigwork", None) or {}
    if not isinstance(block, dict):
        return {}
    out: dict[str, Any] = {}
    new = block.get("jams")
    if isinstance(new, dict):
        out.update({str(k): v for k, v in new.items()})
    return out


def jam_specs(cfg: Any) -> dict[str, JamSpec]:
    """Stock + config jams (config wins on name), validated. The ``"gig"``
    slot stays symbolic here; it binds to a provider at run time."""
    merged: dict[str, dict[str, Any]] = dict(STOCK_JAMS)
    merged.update(_user_jams(cfg))
    return {name: _spec_from_raw(name, raw) for name, raw in merged.items()}


def resolve_jam(cfg: Any, name: str) -> JamSpec:
    """One spec with the ``"gig"`` slots bound to a real provider. Unknown
    names and unbindable slots raise GigError with the fix in the message."""
    specs = jam_specs(cfg)
    spec = specs.get(name)
    if spec is None:
        known = ", ".join(sorted(specs)) or "(none)"
        raise GigError(f"unknown jam {name!r} — available: {known}")

    providers = gig_providers(cfg)
    bound: list[JamMember] = []
    for m in spec.members:
        if m.is_home:
            bound.append(m)
        elif m.backend == _DEFAULT_GIG_SLOT:
            bound.append(JamMember(backend=_default_gig(cfg), kit=m.kit, model=m.model,
                                   rung=m.rung))
        elif m.backend in providers:
            bound.append(m)
        else:
            known = ", ".join(sorted(providers)) or "(none configured)"
            raise GigError(
                f"jam {name!r}: member backend {m.backend!r} is not a "
                f"configured gig provider — configured: {known}"
            )
    return JamSpec(
        name=spec.name, members=tuple(bound),
        merge=spec.merge, max_parallel=spec.max_parallel, write=False,
        merge_rung=spec.merge_rung,
    )


def orchestrator_may_run_jam(cfg: Any, name: str) -> JamSpec:
    """Resolve ``name`` and check that every foreign member is on
    ``gigwork.defaults.allow``. The slash command (a human) may hire any
    configured provider; the orchestrator may not. Raises :class:`GigError`
    with the fix in the message. Write stays locked false."""
    spec = resolve_jam(cfg, name)
    allow = set(gig_allowlist(cfg))
    for m in spec.members:
        if m.is_home:
            continue
        if m.backend not in allow:
            allowed = ", ".join(sorted(allow)) or "(none — gigwork.defaults.allow is empty)"
            raise GigError(
                f"jam {name!r} member {m.backend!r} is not in "
                f"gigwork.defaults.allow — hireable: {allowed}"
            )
    return spec


# --------------------------------------------------------------------------- #
#  Authoring — /jam add|rm write through here (caller persists cfg)
# --------------------------------------------------------------------------- #

# Verbs of the /jam command — a jam by one of these names could never be
# invoked, so the add is refused instead of writing a dead entry.
_RESERVED_JAM_NAMES = frozenset({"ls", "add", "rm"})


def parse_member_token(token: str) -> dict[str, Any]:
    """``backend[:kit][@model]`` → a raw member dict (the config shape).

    The first ``@`` splits off the model — models may themselves contain ``:``
    (ollama tags like ``llama3:8b``) — then the left side's first ``:`` splits
    backend from kit. Omitted parts are omitted from the dict, so config
    entries stay as terse as hand-written ones.
    """
    spec, _at, model = token.partition("@")
    backend, _colon, kit = spec.partition(":")
    if not backend.strip():
        raise GigError(f"member {token!r}: needs a backend — backend[:kit][@model]")
    out: dict[str, Any] = {"backend": backend.strip()}
    if kit.strip():
        out["kit"] = kit.strip().lower()
    if model.strip():
        out["model"] = model.strip()
    return out


def add_jam_to_config(
    cfg: Any,
    name: str,
    member_tokens: "list[str]",
    *,
    merge: str = "synth_conflicts",
    max_parallel: int = 0,
) -> JamSpec:
    """Build, validate, and write one jam under ``cfg.gigwork['jams']``
    (caller persists via ``cfg.save()``). Members are ``backend[:kit][@model]``
    tokens; ``max_parallel`` 0 means all members at once. Backends must exist
    now — home, the symbolic ``gig`` slot, or a configured provider — so a
    typo is refused at add time, not at first run. Adding under a stock name
    shadows the stock preset (config wins on name)."""
    name = name.strip()
    if not name:
        raise GigError("a jam needs a name")
    if name in _RESERVED_JAM_NAMES:
        raise GigError(f"{name!r} is a /jam verb — pick another name")
    raw: dict[str, Any] = {
        "members": [parse_member_token(t) for t in member_tokens],
        "merge": merge,
        "max_parallel": max_parallel or min(len(member_tokens), MAX_MEMBERS),
        "write": False,
    }
    spec = _spec_from_raw(name, raw)
    providers = gig_providers(cfg)
    for m in spec.members:
        if m.is_home or m.backend == _DEFAULT_GIG_SLOT or m.backend in providers:
            continue
        known = ", ".join(sorted(providers)) or "(none configured)"
        raise GigError(
            f"member backend {m.backend!r} is not a configured gig provider — "
            f"configured: {known}. Add it first: /gigwork add {m.backend}"
        )
    block = dict(getattr(cfg, "gigwork", None) or {})
    jams = _user_jams(cfg)
    jams[name] = raw
    block["jams"] = jams
    cfg.gigwork = block
    return spec


def remove_jam_from_config(cfg: Any, name: str) -> "tuple[bool, bool]":
    """Drop one configured jam (caller persists). Returns ``(existed,
    uncovers_stock)`` — the second is True when the removed entry was shadowing
    a stock preset, which now resurfaces. A stock name with no config entry is
    refused: stock presets are code, not removable."""
    block = dict(getattr(cfg, "gigwork", None) or {})
    jams = _user_jams(cfg)
    if name not in jams:
        if name in STOCK_JAMS:
            raise GigError(
                f"{name!r} is a stock preset (code, not config) — it can't be "
                f"removed, only shadowed: /jam add {name} …"
            )
        return (False, False)
    jams.pop(name)
    block["jams"] = jams
    cfg.gigwork = block
    return (True, name in STOCK_JAMS)


@dataclass
class _Plane:
    """Where one member (or the merge) will run, resolved before any pass.

    ``backend`` None = the xAI chat client in ``clients``; else a foreign
    backend (``clients`` is then whatever the caller holds — a WorkerAgent
    wants one, and a gig never calls it)."""

    brain: str
    clients: Any
    backend: Any = None
    pooled: bool = False
    # an xAI plane's rung model (ladders.xai_ladder); a foreign backend
    # carries its rung's model itself
    model: str = ""


def _has_chat(clients: Any) -> bool:
    return clients is not None and getattr(clients, "chat", None) is not None


def _xai_plane(who: str, *, clients: Any, pool: Any, use_pool: bool) -> _Plane:
    """The xAI chat client: a pooled worker key when the pool has one, else the
    caller's clients. Neither → GigError naming *who* and the fix."""
    if use_pool and pool is not None:
        leased = pool.acquire()
        if _has_chat(leased):
            return _Plane(brain="xai", clients=leased, pooled=True)
    if _has_chat(clients):
        return _Plane(brain="xai", clients=clients)
    primary = getattr(pool, "primary", None)
    if callable(primary):
        try:
            lead = primary()
        except Exception:
            lead = None
        if _has_chat(lead):
            return _Plane(brain="xai", clients=lead)
    raise GigError(
        f"{who} runs on xAI, and there is no xAI chat client here "
        "(keys[] is empty, or home.workers is home on a foreign home) — "
        "add an xAI key to keys[], or name the member home"
    )


def _xai_rung(cfg: Any, rung: str) -> str:
    if not rung:
        return ""
    from xlii.ladders import xai_ladder

    return xai_ladder(cfg)[rung].model


def _home_plane(who: str, *, cfg: Any, clients: Any, pool: Any, use_pool: bool,
                rung: str = "") -> _Plane:
    """The home brain, whatever it is (jam-brains J0), at ``rung`` of its
    ladder when one is named (J2)."""
    if home_is_xai(cfg):
        plane = _xai_plane(who, clients=clients, pool=pool, use_pool=use_pool)
        plane.model = _xai_rung(cfg, rung)
        return plane
    name = home_provider_name(cfg)
    try:
        backend = (resolve_home_backend(cfg, clients=clients, rung=rung) if rung
                   else resolve_home_backend(cfg, clients=clients))
    except GigError as e:
        raise GigError(f"{who} runs on the home brain ({name}): {e}") from e
    if backend is None:  # pragma: no cover - a foreign home always has a backend
        raise GigError(f"{who} runs on the home brain ({name}), which did not resolve")
    return _Plane(brain=name, clients=clients, backend=backend)


def _member_plane(member: JamMember, *, cfg: Any, clients: Any, pool: Any) -> _Plane:
    who = f"member {member.label}"
    if member.backend == _HOME_NAME:
        return _home_plane(who, cfg=cfg, clients=clients, pool=pool, use_pool=True,
                           rung=member.rung)
    if member.backend == _XAI_NAME:
        from xlii.brain_posture import apply_posture

        try:
            picked = apply_posture(cfg, _XAI_NAME, rung=member.rung)
        except GigError as e:
            raise GigError(f"{who}: {e}") from e
        if picked is not None:           # the brain posture moved the xAI member
            return _Plane(brain=picked.label, clients=clients, backend=picked)
        plane = _xai_plane(who, clients=clients, pool=pool, use_pool=True)
        plane.model = _xai_rung(cfg, member.rung)
        return plane
    return _gig_plane(who, member.backend, cfg=cfg, clients=clients, rung=member.rung)


def _gig_plane(who: str, name: str, *, cfg: Any, clients: Any, rung: str = "") -> _Plane:
    try:
        backend = (resolve_gig_backend(cfg, name, rung=rung) if rung
                   else resolve_gig_backend(cfg, name))
    except GigError as e:
        raise GigError(f"{who}: {e}") from e
    return _Plane(brain=name, clients=clients, backend=backend)


def _run_member(
    member: JamMember,
    question: str,
    *,
    plane: _Plane,
    cfg: Any,
    project: Any,
    pool: Any,
    context: Optional[str],
    subscribed_plugins: list[str],
    seat: str = "",
    fanout: Optional[FanOut] = None,
    who: str = "",
) -> MemberResult:
    from xlii.worker_agent import WorkerAgent, brake_stopped_provider, is_brake_stopped

    result = MemberResult(member=member, brain=plane.brain)
    try:
        worker = WorkerAgent(
            clients=plane.clients,
            project=project,
            cfg=cfg,
            subscribed_plugins=list(subscribed_plugins),
            role=member.kit,  # agent-tool API name for the kit
            chat_backend=plane.backend,
            worker_writes=False,  # jams never write (proposals/gigwork.md)
            # A member's @model rides the existing override seam: WorkerAgent
            # prefers self.model over backend.model over the role map.
            model=member.model or plane.model or None,
            seat_name=seat,   # a seat's jam: its members open only the seat's own area
            fanout=fanout if member.kit == "research" else None,
            fanout_who=who or member.label,
        )
        text, call = worker.run(question, context=context)
        result.model = call.model
        result.iterations = call.iterations
        result.total_tokens = call.total_tokens
        result.prompt_tokens = call.prompt_tokens
        result.completion_tokens = call.completion_tokens
        if is_brake_stopped(text):
            dest = brake_stopped_provider(text)
            result.error = f"stopped: the house was flipped to paranoid (next turn goes to {dest})"
        else:
            result.text = text
            if plane.pooled and pool is not None:
                pool.report_success(plane.clients)
    except Exception as e:
        result.error = f"{type(e).__name__}: {e}"
    return result


def _format_answers(results: list[MemberResult]) -> str:
    parts: list[str] = []
    for i, r in enumerate(results, 1):
        head = f"### Answer {i} — {r.member.label}"
        body = r.text if r.ok else f"(member failed: {r.error})"
        parts.append(f"{head}\n{body}")
    return "\n\n".join(parts) + "\n\n"


def _merge_concat(results: list[MemberResult]) -> str:
    return _format_answers(results).strip()


def _merge_synth(
    results: list[MemberResult], question: str, *, cfg: Any, plane: _Plane,
) -> tuple[str, str]:
    """One home-brain chat call over the collected answers. Returns
    ``(synthesis_text, model)``; raises on API failure (caller notes it)."""
    prompt = _SYNTH_PROMPT.format(
        n=len(results), question=question, answers=_format_answers(results),
    )
    from xlii.power import assert_live

    assert_live(what="jam merge synthesis")
    messages = [{"role": "user", "content": prompt}]
    if plane.backend is not None:
        model = plane.backend.model or cfg.get_model_for_role("worker")
        resp = plane.backend.create(
            model=model, messages=messages, temperature=cfg.worker_temp(),
        )
    else:
        model = plane.model or cfg.get_model_for_role("worker")
        resp = plane.clients.chat.chat.completions.create(
            model=model, messages=messages, temperature=cfg.worker_temp(),
        )
    return ((resp.choices[0].message.content or "").strip(), model)


def _resolve_planes(
    spec: JamSpec, *, cfg: Any, clients: Any, pool: Any,
) -> tuple[list[_Plane], Optional[_Plane]]:
    """Every member's plane and the merge's, before the first paid pass.
    One that cannot be reached → GigError naming each that failed."""
    planes: list[_Plane] = []
    unreachable: list[str] = []
    for member in spec.members:
        try:
            planes.append(_member_plane(member, cfg=cfg, clients=clients, pool=pool))
        except GigError as e:
            unreachable.append(str(e))
    merge_plane: Optional[_Plane] = None
    if spec.merge == "synth_conflicts" and len(spec.members) > 1:
        # J2: the merge runs on merge_rung of the jam's brain when every
        # member shares one gig provider, else of the home brain
        brains = {m.backend for m in spec.members}
        only = next(iter(brains)) if len(brains) == 1 else ""
        who = f"the merge ({spec.merge_rung})"
        try:
            if only and only not in _HOME_NAMES:
                merge_plane = _gig_plane(who, only, cfg=cfg, clients=clients,
                                         rung=spec.merge_rung)
            elif only == _XAI_NAME:
                from xlii.brain_posture import apply_posture

                picked = apply_posture(cfg, _XAI_NAME, rung=spec.merge_rung)
                if picked is not None:   # the brain posture moved the xAI merge
                    merge_plane = _Plane(brain=picked.label, clients=clients, backend=picked)
                else:
                    merge_plane = _xai_plane(who, clients=clients, pool=pool, use_pool=False)
                    merge_plane.model = _xai_rung(cfg, spec.merge_rung)
            else:
                merge_plane = _home_plane(
                    who, cfg=cfg, clients=clients, pool=pool, use_pool=False,
                    rung=spec.merge_rung,
                )
        except GigError as e:
            unreachable.append(str(e))
    if unreachable:
        # four identical members (heavy) fail identically: name each once, counted
        seen: dict[str, int] = {}
        for msg in unreachable:
            seen[msg] = seen.get(msg, 0) + 1
        named = [f"{msg} (×{n})" if n > 1 else msg for msg, n in seen.items()]
        raise GigError(f"jam {spec.name!r} cannot run — " + "; ".join(named))
    return planes, merge_plane


def run_jam(
    name: str,
    question: str,
    *,
    cfg: Any,
    project: Any,
    clients: Any,
    pool: Any = None,
    context: Optional[str] = None,
    subscribed_plugins: Optional[list[str]] = None,
    on_progress: Optional[Callable[[str], None]] = None,
    seat: str = "",
) -> JamResult:
    """Resolve ``name``, fan the members out (capped), merge, return everything.

    Raises :class:`GigError` for config/lookup problems and for any member
    or merge that cannot be reached (no key, no xAI client) — checked before
    the first paid pass. Member API failures during the run land in that
    member's ``error`` (the jam proceeds if any member succeeded). A
    synth-call failure falls back to the concat digest under a note naming
    the merge's brain — never a crash after paid member passes."""
    spec = resolve_jam(cfg, name)
    emit = on_progress or (lambda _msg: None)
    planes, merge_plane = _resolve_planes(spec, cfg=cfg, clients=clients, pool=pool)

    result = JamResult(spec=spec)
    fanout = FanOut() if any(m.kit == "research" for m in spec.members) else None
    workers = min(spec.max_parallel, len(spec.members))
    slots: dict[Any, int] = {}
    ordered: list[Optional[MemberResult]] = [None] * len(spec.members)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, member in enumerate(spec.members):
            fut = ex.submit(
                _run_member, member, question,
                plane=planes[i], cfg=cfg, project=project, pool=pool,
                context=context,
                subscribed_plugins=list(subscribed_plugins or []),
                seat=seat, fanout=fanout, who=f"{member.label}#{i + 1}",
            )
            slots[fut] = i
        for fut in as_completed(slots):
            i = slots[fut]
            ordered[i] = fut.result()
            r = ordered[i]
            emit(f"{r.member.label}: {'done' if r.ok else 'failed — ' + r.error}")
    result.results = [r for r in ordered if r is not None]
    if fanout is not None and fanout.taken_by:
        result.fanout_by, result.fanout_searches = fanout.taken_by, fanout.searches
        emit(f"fan-out: {fanout.taken_by} · {fanout.searches} searches")

    if result.ok_count == 0:
        errors = "; ".join(f"{r.member.label}: {r.error}" for r in result.results)
        raise GigError(f"jam {name!r}: every member failed — {errors}")

    if len(result.results) == 1:
        # one member: its answer is the jam's (J2 — nothing to merge)
        result.merged = result.results[0].text
        return result
    if spec.merge == "concat_digest" or merge_plane is None:
        result.merged = _merge_concat(result.results)
        return result

    try:
        result.merged, result.synth_model = _merge_synth(
            result.results, question, cfg=cfg, plane=merge_plane,
        )
        result.synth_brain = merge_plane.brain
    except Exception as e:
        result.merged = (
            f"(synthesis failed on {merge_plane.brain}: {type(e).__name__}: {e} "
            "— raw answers below)\n\n"
            + _merge_concat(result.results)
        )
    return result


# --------------------------------------------------------------------------- #
#  The estimate a jam states before it runs (jam-brains J3)
# --------------------------------------------------------------------------- #

# A typical pass, for the estimate only: a research member reads its tool
# results back each round, so input dwarfs output. The receipt has the real
# figure; these say what "about" means.
EST_PASS_IN = 30_000
EST_PASS_OUT = 4_000
EST_MERGE_OUT = 3_000


def _brain_model(cfg: Any, backend: str, rung: str, model: str) -> tuple[str, str, Any]:
    """``(brain, model, provider row or None)`` a member or merge would run on,
    without minting a backend."""
    from xlii.ladders import home_ladder, provider_ladder, xai_ladder

    providers = gig_providers(cfg)
    if backend == _XAI_NAME or (backend == _HOME_NAME and home_is_xai(cfg)):
        pick = model or (xai_ladder(cfg)[rung].model if rung else cfg.get_model_for_role("worker"))
        return "xai", pick, None
    name = home_provider_name(cfg) if backend == _HOME_NAME else backend
    row = providers.get(name)
    if row is None:
        return name, model, None
    if model:
        return name, model, row
    pick = (home_ladder(cfg) if backend == _HOME_NAME else provider_ladder(row))[rung].model \
        if rung else row.model
    return name, pick, row


def _rates_for(cfg: Any, model: str, row: Any) -> Optional[dict]:
    """The owner's pricing first (config, then the provider row for its own
    model), else a list price (Gemini, Anthropic) — or None, unpriced."""
    from xlii.cost import clean_rates

    own = clean_rates((getattr(cfg, "pricing", None) or {}).get(model))
    if own:
        return own
    if row is not None and row.pricing and row.model == model:
        return dict(row.pricing)
    from xlii.anthropic_caps import list_rates as anthropic_list
    from xlii.gemini_caps import list_rates as gemini_list
    from xlii.openai_caps import list_rates as openai_list

    return gemini_list(model) or anthropic_list(model) or openai_list(model)


def _usd(rates: dict, tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * rates["input_per_million"]
            + tokens_out * rates["output_per_million"]) / 1_000_000


def _plan(cfg: Any, spec: JamSpec) -> tuple[list[tuple[str, str, Any]], Any, str]:
    """Each pass's ``(brain, model, row)``, the merge's (or None), and the
    ``4 × anthropic · claude-sonnet-5-5, merged on …`` line naming them."""
    passes = [_brain_model(cfg, m.backend, m.rung, m.model) for m in spec.members]
    merge = None
    if spec.merge == "synth_conflicts" and len(spec.members) > 1:
        brains = {m.backend for m in spec.members}
        only = next(iter(brains)) if len(brains) == 1 else _HOME_NAME
        merge = _brain_model(cfg, only, spec.merge_rung, "")
    counts: dict[tuple[str, str], int] = {}
    for brain, model, _row in passes:
        counts[(brain, model)] = counts.get((brain, model), 0) + 1
    who = " + ".join(f"{n} × {b} · {m}" if n > 1 else f"{b} · {m}" for (b, m), n in counts.items())
    if merge is not None:
        who += f", merged on {merge[0]} · {merge[1]} ({spec.merge_rung})"
    return passes, merge, who


def brains_line(cfg: Any, name: str) -> str:
    """Who a jam runs on, for display (the tier caption): every pass's brain
    and model and the merge's. Raises GigError as :func:`resolve_jam` does."""
    return _plan(cfg, resolve_jam(cfg, name))[2]


def estimate_line(cfg: Any, spec: JamSpec) -> str:
    """One line stating what a jam will cost before it runs (jam-brains J3):
    ``heavy: 4 × anthropic · claude-sonnet-5-5, merged on anthropic ·
    claude-opus-5-5 — about $0.98 at list price (…)``. A model with no rate is
    named instead of a number. ``spec`` is a resolved spec (gig slots bound)."""
    passes, merge, who = _plan(cfg, spec)
    total, unpriced, listed = 0.0, [], False
    for brain, model, row in passes:
        rates = _rates_for(cfg, model, row)
        if rates is None:
            unpriced.append(model)
            continue
        listed = listed or not _owner_priced(cfg, model, row)
        total += _usd(rates, EST_PASS_IN, EST_PASS_OUT)
    if merge is not None:
        rates = _rates_for(cfg, merge[1], merge[2])
        if rates is None:
            unpriced.append(merge[1])
        else:
            listed = listed or not _owner_priced(cfg, merge[1], merge[2])
            total += _usd(rates, EST_PASS_OUT * len(spec.members) + 2_000, EST_MERGE_OUT)
    tail = ""
    if any(m.kit == "research" for m in spec.members):
        # J3b: one member may fan out once — its searches are not in the figure
        from xlii.tool_handlers.web import DEEP_RESEARCH_MAX_ROUNDS, DEEP_RESEARCH_MAX_SUBQUERIES

        cap = DEEP_RESEARCH_MAX_SUBQUERIES * DEEP_RESEARCH_MAX_ROUNDS
        tail = f"; one member may fan out once, up to {cap} searches, not in the figure"
    if unpriced:
        names = ", ".join(sorted(set(unpriced)))
        return (f"{spec.name}: {who} — unpriced ({names} has no rate: pricing in "
                f"config.json, or /model --prices){tail}")
    basis = "at list price" if listed else "at your rates"
    return (f"{spec.name}: {who} — about ${total:.2f} {basis} "
            f"(~{EST_PASS_IN // 1000}k in / {EST_PASS_OUT // 1000}k out a pass; "
            f"the receipt has the real figure){tail}")


def _owner_priced(cfg: Any, model: str, row: Any) -> bool:
    """True when the rate is the owner's own (config or the provider row)."""
    from xlii.cost import clean_rates

    if clean_rates((getattr(cfg, "pricing", None) or {}).get(model)):
        return True
    return bool(row is not None and row.pricing and row.model == model)

