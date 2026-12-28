"""The home brain on the line — one kernel verb every door calls.

``set_home`` changes who answers the orchestrator (``cfg.home``) by MERGING
into the ``home`` block — never replacing it — so ``workers``, ``cache_ttl``
and any later key survive a switch, and ``set_home(cfg, "xai")`` is the round
trip back (proposals/brain-on-the-line.md H0). ``xlii setup --provider``,
``xlii onboard --switch`` and ``/home`` all call it; it validates, mutates
``cfg`` in memory and returns the diff. The caller persists (``cfg.save()``).

A switch to a provider whose key is unset is refused here, by name, instead of
failing at the first turn (H1). A keyless provider (``key_optional``, e.g.
ollama) passes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from xlii.chat_backend import (
    RESERVED_HOME,
    GigError,
    check_cache_ttl,
    gig_providers,
    home_model,
    home_provider_name,
)

WORKERS_MODES = ("pool", "home")
THEN_MAX = 3            # brains after the first; a short list, not a routing table


def home_then(cfg: Any) -> list[str]:
    """The brains after the home brain, in order (``home.then``; proposals/
    mojo-knows-its-house.md K6): who answers a one-off turn when the brain
    before refuses it — out of credit, key refused, no key. Names only, each
    once, never the home itself; anything else in the block is ignored.
    While the brain posture forces a provider the list is empty: a fallback
    to another brain would silently undo the flip (decision 7)."""
    from xlii.brain_posture import forced_home_name

    if forced_home_name(cfg):
        return []
    block = getattr(cfg, "home", None) or {}
    raw = block.get("then") if isinstance(block, dict) else None
    home = home_provider_name(cfg).lower()
    out: list[str] = []
    for item in raw if isinstance(raw, (list, tuple)) else ():
        name = str(item or "").strip()
        if name and name.lower() != home and name.lower() not in (x.lower() for x in out):
            out.append(name)
    return out[:THEN_MAX]


def set_then(cfg: Any, names: list[str]) -> list[str]:
    """Record the brains that answer after the home brain (an empty list
    removes them). Each must be ``xai`` with keys, or a gigwork provider with
    its key set; never the home brain itself. Raises ``GigError`` with the
    reason; on error ``cfg`` is untouched. The caller persists."""
    home = home_provider_name(cfg, raw=True).lower()
    wanted: list[str] = []
    providers = gig_providers(cfg)
    for item in names:
        name = str(item or "").strip()
        if not name or name.lower() in (x.lower() for x in wanted):
            continue
        if name.lower() == home:
            raise GigError(f"home --then: {name} is the home brain already; name the brain that answers after it")
        if name.lower() == RESERVED_HOME:
            if not _xai_keys(cfg):
                raise GigError("home --then xai: no xAI keys in keys[]; nothing was changed")
            wanted.append(RESERVED_HOME)
            continue
        gig = providers.get(name)
        if gig is None:
            known = ", ".join(sorted(providers)) or "none yet"
            raise GigError(f"home --then: no gigwork provider {name!r} (configured: {known}) — "
                           f"add it first: /gigwork add {name}")
        if not gig.key_optional and not gig.key_set:
            raise GigError(f"home --then: ${gig.api_key_env} is not set for {name} — store it on keys:// "
                           "(or export it); nothing was changed")
        wanted.append(name)
    if len(wanted) > THEN_MAX:
        raise GigError(f"home --then: at most {THEN_MAX} brains after the first")
    block = dict(getattr(cfg, "home", None) or {})
    if wanted:
        block["then"] = wanted
    else:
        block.pop("then", None)
    cfg.home = block
    return wanted


def as_home(cfg: Any, provider: str) -> Any:
    """A copy of *cfg* whose home brain is *provider* for one turn — its
    workers on that brain too, since the brain before it is refusing. Never
    saved; ``cfg`` itself is untouched."""
    import copy

    other = copy.copy(cfg)
    other.home = dict(getattr(cfg, "home", None) or {})
    other.home.pop("cache_ttl", None)        # the first brain's cache setting is not the second's
    set_home(other, provider, workers="home")
    return other


@dataclass
class HomeDiff:
    """What a switch changed: ``(key, before, after)`` rows plus notes the
    caller prints (a dropped value, the brain line). Empty ``changes`` = the
    request matched what was already set."""

    before: str
    after: str
    changes: list[tuple[str, Any, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.changes)


def _xai_keys(cfg: Any) -> bool:
    try:
        return bool(cfg.key_pairs())
    except Exception:  # noqa: BLE001 — a config without keys[] has none
        return False


def brain_label(cfg: Any) -> str:
    """``provider · model`` for the brain that answers now (``xai`` alone on
    an xAI home, whose model is the role model the turn resolves)."""
    name = home_provider_name(cfg)
    model = home_model(cfg)
    return f"{name} · {model}" if model else name


def set_home(
    cfg: Any,
    provider: str,
    *,
    model: Optional[str] = None,
    workers: Optional[str] = None,
    cache_ttl: Optional[str] = None,
    require_key: bool = True,
) -> HomeDiff:
    """Point the home brain at ``provider`` (a gigwork row, or ``xai``), merging
    into ``cfg.home``. ``model`` re-points the provider row's model (foreign
    homes only — an xAI home's model is ``/model``'s). Raises ``GigError`` with
    the reason and the fix; on error ``cfg`` is untouched."""
    name = (provider or "").strip()
    if not name:
        raise GigError("home: name a brain — xai, or a gigwork provider (/gigwork ls)")
    before = brain_label(cfg)
    old_block = dict(getattr(cfg, "home", None) or {})
    block = dict(old_block)
    notes: list[str] = []
    gig = None

    if name.lower() == RESERVED_HOME:
        if model:
            raise GigError("home xai: the xAI home's model is set with /model, not --model")
        if require_key and not _xai_keys(cfg):
            raise GigError(
                "home xai: no xAI keys in keys[] — run `xlii onboard --switch --intent xai`; "
                "nothing was changed"
            )
        block.pop("provider", None)
        ttl = cache_ttl if cache_ttl is not None else block.get("cache_ttl")
        if ttl not in (None, "5m"):
            # The xAI home has no 1h cache; keeping the value would refuse
            # every turn (resolve_home_backend). Said, never silent.
            block.pop("cache_ttl", None)
            notes.append(f"cache_ttl {ttl} dropped: the xAI home has the 5m cache only")
            cache_ttl = None
    else:
        providers = gig_providers(cfg)
        gig = providers.get(name)
        if gig is None:
            known = ", ".join(sorted(providers)) or "none yet"
            raise GigError(
                f"home: no gigwork provider {name!r} (configured: {known}) — "
                f"add it first: /gigwork add {name}"
            )
        if require_key and not gig.key_optional and not gig.key_set:
            raise GigError(
                f"home: ${gig.api_key_env} is not set for {name} — store it on keys:// "
                f"(or export it), then switch; nothing was changed"
            )
        block["provider"] = name

    if workers is not None:
        w = workers.strip().lower()
        if w not in WORKERS_MODES:
            raise GigError(f'home: workers must be "pool" or "home"; got {workers!r}')
        block["workers"] = w
    if cache_ttl is not None:
        block["cache_ttl"] = check_cache_ttl(cache_ttl, "home")
        if gig is not None and block["cache_ttl"] != "5m" and gig.kind not in ("anthropic_native", "bedrock_native"):
            raise GigError(
                f"home: cache_ttl {block['cache_ttl']} is honored by kind anthropic_native "
                f"or bedrock_native only; {name} is {gig.kind}"
            )

    model_change: Optional[tuple[Any, Any]] = None
    if model and gig is not None and model != gig.model:
        model_change = (gig.model, model)

    changes = [
        (k, old_block.get(k), block.get(k))
        for k in sorted(set(old_block) | set(block))
        if old_block.get(k) != block.get(k)
    ]
    if model_change is not None:
        changes.append((f"gigwork.{name}.model", *model_change))

    cfg.home = block
    if model_change is not None:
        gw = dict(getattr(cfg, "gigwork", None) or {})
        rows = dict(gw.get("providers") or {})
        row = dict(rows.get(name) or {})
        row["model"] = model
        rows[name] = row
        gw["providers"] = rows
        cfg.gigwork = gw
    return HomeDiff(before=before, after=brain_label(cfg), changes=changes, notes=notes)


def switch_line(diff: HomeDiff) -> str:
    """The one dim tape line a switch leaves: ``brain: claude · … (was …)``."""
    return f"brain: {diff.after} (was {diff.before})"


# `/home` alone, and these words after it, are the home hub panel's (`/panel
# home …`) — kept as they were. Any other first word is a brain request.
PANEL_WORDS = frozenset({
    "off", "close", "hide", "?", "help", "list", "--help", "-h",
    "--left", "--right", "--set", "--side", "--dock", "left", "right",
})

HOME_USAGE = (
    "/home                      the home hub panel\n"
    "/home brain                who answers: brain · model · kind · workers · cache_ttl · key\n"
    "/home <provider>           switch the home brain (xai, or a /gigwork row)\n"
    "     [--model m] [--workers pool|home] [--ttl 5m|1h] [--dry-run] [--yes]\n"
    "/home --then <p[,p]|none>  the brains that answer a one-off turn the brain before refuses"
)


def is_brain_request(rest: str) -> bool:
    """True when ``/home <rest>`` asks about the brain rather than the hub."""
    words = (rest or "").split()
    return bool(words) and words[0].lower() not in PANEL_WORDS


@dataclass
class HomeRequest:
    provider: str = ""
    model: Optional[str] = None
    workers: Optional[str] = None
    cache_ttl: Optional[str] = None
    dry_run: bool = False
    yes: bool = False
    show: bool = False
    then: Optional[list[str]] = None        # --then a,b (or none): the brains after the first


def parse_home_args(rest: str) -> HomeRequest:
    """``/home`` brain arguments → a request; ``GigError`` names a bad word."""
    req = HomeRequest()
    words = (rest or "").split()
    i = 0
    while i < len(words):
        w = words[i]
        if w in ("--model", "--workers", "--ttl", "--then"):
            if i + 1 >= len(words):
                raise GigError(f"/home: {w} needs a value")
            val = words[i + 1]
            if w == "--model":
                req.model = val
            elif w == "--workers":
                req.workers = val
            elif w == "--then":
                req.then = [] if val.lower() == "none" else [n for n in val.split(",") if n.strip()]
            else:
                req.cache_ttl = val
            i += 2
            continue
        if w == "--dry-run":
            req.dry_run = True
        elif w in ("--yes", "-y"):
            req.yes = True
        elif w.startswith("-"):
            raise GigError(f"/home: unknown flag {w!r}")
        elif w.lower() in ("brain", "status") and not req.provider:
            req.show = True
        elif not req.provider:
            req.provider = w
        else:
            raise GigError(f"/home: one brain at a time — {req.provider!r} and {w!r}")
        i += 1
    if not req.provider and not req.show and req.then is None:
        req.show = True
    return req


def brain_status(cfg: Any) -> list[str]:
    """``/home brain``: who answers, on what, and whether it can be paid."""
    from xlii.chat_backend import home_workers_mode

    name = home_provider_name(cfg)
    block = dict(getattr(cfg, "home", None) or {})
    ttl = block.get("cache_ttl") or "5m"
    lines = [f"brain:    {brain_label(cfg)}"]
    if name == RESERVED_HOME:
        lines.append("kind:     xai")
        lines.append(f"key:      {'xAI keys set' if _xai_keys(cfg) else 'no xAI keys — xlii onboard'}")
    else:
        try:
            gig = gig_providers(cfg).get(name)
        except GigError as e:
            gig = None
            lines.append(f"row:      {e}")
        if gig is not None:
            lines.append(f"kind:     {gig.kind} · {gig.base_url}")
            key = ("no key needed" if gig.key_optional
                   else "key set" if gig.key_set else f"${gig.api_key_env} unset")
            lines.append(f"key:      {key}")
    then = home_then(cfg)
    lines.append("then:     " + (", ".join(then) + " (answers a one-off turn when the brain before refuses: "
                                 "out of credit, key refused, no key)" if then else "none (/home --then <provider>)"))
    lines.append(f"workers:  {home_workers_mode(cfg)}")
    lines.append(f"cache:    {ttl}")
    lines.append("change:   /home <provider> · /gigwork add <preset> [--native|--compat]")
    return lines


def rebind_session(agent: Any, cfg: Any, state: Any = None) -> None:
    """Point a live session at the brain ``cfg.home`` now names — the same
    boot step a new session runs — so the switch takes effect next turn with
    no restart. Raises what the boot raises; the caller reports it."""
    from xlii.session_boot import attach_session_clients, boot_session_pool

    boot = boot_session_pool(cfg)
    agent.cfg = cfg
    agent.pool = boot.pool
    agent.chat_backend = boot.chat_backend
    attach_session_clients(agent, boot)
    from xlii.brain_posture import note_session_bound

    note_session_bound(agent, cfg)
    if state is not None:
        if hasattr(state, "pool"):
            state.pool = boot.pool
        if hasattr(state, "cfg"):
            state.cfg = cfg
        if hasattr(state, "_home_chat_backend"):
            # the seat switch remembers the session's own brain, to hand it back on leaving
            # a seat's room (repl_cmds/switch.py): that brain is the new one now
            state._home_chat_backend = boot.chat_backend


@dataclass(frozen=True)
class HomeChoice:
    """One of onboarding's three questions, said plainly (brain-on-the-line
    H2): what it decides, the honest trade, and the command that changes it
    later. Onboarding prints these; docs/help/topics/home.md carries the same
    words (a test keeps the two together)."""

    key: str
    title: str
    decides: str
    trade: str
    change_later: str


HOME_CHOICES: tuple[HomeChoice, ...] = (
    HomeChoice(
        key="brain",
        title="Brain",
        decides="who answers your turns",
        trade=("Grok (xAI), Claude (Anthropic), Gemini (Google), OpenAI, Bedrock, Kimi, Meta Muse, "
               "and local models (Ollama, vLLM, llama.cpp, LM Studio) all run as home "
               "brains. Native adapters bring prompt caching, reasoning controls, ladders "
               "and server tools; workers stay on a pool or follow the home."),
        change_later="/home <provider>",
    ),
    HomeChoice(
        key="scale",
        title="Scale",
        decides="how workers get credentials",
        trade=("a pool of worker keys minted by your xAI management key is simple on "
               "one desk; workers can instead run on the home brain itself. "
               "Per-box identities (no keys at all) come later, once a second box "
               "runs a brain."),
        change_later="/home <provider> --workers pool|home",
    ),
    HomeChoice(
        key="memory",
        title="Memory",
        decides="where search_project looks",
        trade=("your local files are always the truth; the remote store is a "
               "searchable mirror, and you choose whose: xAI Collections, Pinecone, "
               "or local only (no extra keys)."),
        change_later="xlii onboard --switch --storage collections|pinecone|local",
    ),
)


def choice_lines(key: str) -> list[str]:
    """The lines onboarding prints before a question (plain text, no markup)."""
    c = next(c for c in HOME_CHOICES if c.key == key)
    return [f"{c.title} — {c.decides}", f"  {c.trade}", f"  change later: {c.change_later}"]
