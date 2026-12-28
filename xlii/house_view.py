"""The house view — what the whole house can do, for the router's capability
lookups (2026-10-18).

The failure this answers: the owner asked Mojo for a short video ("some of the
agents in our roster do that, and we have a task for it now"). Mojo called
``plugin_search`` once, saw only the home desk's own subscriptions (slopcannon,
a paid service) and answered that no other video maker was on the box. The
``grok-video`` card was on Iris's loadout, ``cutlist`` on dj's, and the stock
``film`` task was one line away. Mojo routes; "what can the house do" is
answered from the house — every roster seat's loadout and the stock and desk
tasks — never from the router's own subscriptions alone.

``house_cards`` lists each card a roster seat's persona loadout holds, with the
seats that hold it and whether a copy sits in the owner's plugin dir.
``search_house_cards`` scores them against an intent the way ``plugin_search``
scores the owner's own (``plugin.search_plugins``). ``search_tasks`` scores the
stock and desk tasks on their name, description, params and the cards their
steps play, and ``task_run_line`` is the line that posts one (``/tasks
--durable`` when a step waits on the owner or polls). ``house_search_lines``
renders both sections for ``tool_handlers/plugins.t_plugin_search`` on a turn
that holds ``assign_seat`` (``ToolContext.house_view``).

A paid render is the owner's (2026-10-18: Mojo read "grok-video held by iris —
route with assign_seat" and handed Iris a four-scene film as a background ticket,
where no owner could say yes). ``paid_actions`` names a card's paid actions — a
plan action on an external-write card — and such a card is listed as the
owner's ``/play`` line, never as one to route; a task whose steps play one is
"the owner's door for paid renders" and leads the answer.

Every source is guarded: an unreadable roster, persona or task file is skipped,
never raised — a capability lookup must not fail on one bad file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "HouseCard",
    "TaskHit",
    "house_cards",
    "house_search_lines",
    "metered_actions",
    "paid_actions",
    "search_house_cards",
    "search_tasks",
    "task_run_line",
]

INSTALL_LINE = "xlii plugin --install-stock"


@dataclass
class HouseCard:
    id: str
    seats: list[str] = field(default_factory=list)   # the roster seats whose loadout holds it
    installed: bool = False   # a copy in the owner's plugin dir
    stock: bool = False       # shipped in the package (so --install-stock adds it)


@dataclass
class TaskHit:
    name: str
    origin: str          # "stock" | "desk"
    description: str
    run_line: str
    score: float
    paid: list[str] = field(default_factory=list)   # the paid card actions its steps play


def paid_actions(pid: str) -> list[str]:
    """The actions of card *pid* that spend on a remote service, as
    ``<card> <action>``: a plan action (the owner's ``/play`` line, never a
    seat's) on an external-write card — grok-video's ``start``. The installed
    copy is read, else the packaged one; a card with neither has none."""
    try:
        from xlii.plugin import Plugin, stock_markdown
        from xlii.plugin_manifest import EFFECT_EXTERNAL_WRITE, parse_manifest

        plugin = Plugin(id=pid)
        text = plugin.read_raw() if plugin.path.exists() else stock_markdown(pid)
        manifest = parse_manifest(text) if text else None
    except Exception:  # noqa: BLE001 — an unreadable card is not offered as paid or free
        return []
    if manifest is None or manifest.effect != EFFECT_EXTERNAL_WRITE:
        return []
    from xlii.instrument_run import spending_action

    return [f"{pid} {a.id}" for a in manifest.actions if manifest.needs_plan(a) or spending_action(manifest, a)]


def metered_actions(pid: str) -> list[str]:
    """The paid actions of card *pid* that a seat plays itself while the owner
    is present (``instrument_run.spending_action``: gemini-sandbox ``exec``,
    ``ground``) — on a background ticket they too need a spend grant."""
    try:
        from xlii.instrument_run import spending_action
        from xlii.plugin import Plugin, stock_markdown
        from xlii.plugin_manifest import parse_manifest

        plugin = Plugin(id=pid)
        text = plugin.read_raw() if plugin.path.exists() else stock_markdown(pid)
        manifest = parse_manifest(text) if text else None
    except Exception:  # noqa: BLE001
        return []
    if manifest is None:
        return []
    return [f"{pid} {a.id}" for a in manifest.actions if spending_action(manifest, a)]


def house_cards(exclude: Any = ()) -> list[HouseCard]:
    """Every card on a roster seat's persona loadout, by id, with the seats that
    hold it — minus the ids in *exclude* (the caller's own cards). Sorted by id;
    never raises."""
    skip = {str(x) for x in (exclude or ())}
    held: dict[str, list[str]] = {}
    try:
        from xlii.persona import Persona
        from xlii.roster import load_roster
        from xlii.seat_room import parse_loadout_plugins

        seats = load_roster().seats
    except Exception:  # noqa: BLE001 — no roster: the house holds no cards
        return []
    for name, seat in sorted(seats.items()):
        try:
            persona = Persona(getattr(seat, "persona", "") or name)
            ids = parse_loadout_plugins(persona.loadout() if hasattr(persona, "loadout") else {})
        except Exception:  # noqa: BLE001 — an unreadable persona holds nothing
            continue
        for pid in ids:
            if pid in skip:
                continue
            held.setdefault(pid, [])
            if name not in held[pid]:
                held[pid].append(name)
    if not held:
        return []
    from xlii.plugin import Plugin, stock_markdown

    out: list[HouseCard] = []
    for pid in sorted(held):
        try:
            installed = Plugin(id=pid).path.exists()
        except Exception:  # noqa: BLE001 — an id that is no file name is not installed
            installed = False
        out.append(HouseCard(id=pid, seats=held[pid], installed=installed,
                             stock=bool(stock_markdown(pid))))
    return out


def search_house_cards(intent: str, cards: list[HouseCard], limit: int = 5) -> list[tuple[Any, float, HouseCard]]:
    """``(plugin, score, card)`` for the house cards that fit *intent*, best
    first. A stock card with no copy installed is scored on its packaged text;
    a card with neither scores on its id alone."""
    if not cards:
        return []
    from xlii.plugin import Plugin, search_plugins

    by_id = {c.id: c for c in cards}
    hits = search_plugins(intent, [Plugin(id=c.id) for c in cards], limit=limit)
    return [(p, score, by_id[p.id]) for p, score in hits if p.id in by_id]


_PLAYED = re.compile(r"(?:/play|/plugin\s+call|plugin_call)\s+([A-Za-z0-9][A-Za-z0-9_.-]*)")
_PLAYED_PARAM = re.compile(r"/play\s+\{\{([a-z][a-z0-9_-]*)\}\}")


def _played_cards(path: Path, pipe: Any = None) -> list[str]:
    """The cards a task's steps play (``/play <card>``, ``/plugin call <card>``)
    — and, for a ``/play {{param}}`` line (the film's engine), every card the
    param's enum names."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    found = [m.split(".", 1)[0] for m in _PLAYED.findall(text)]
    enums = {p.name: list(p.enum or []) for p in (getattr(pipe, "params", None) or [])}
    for name in _PLAYED_PARAM.findall(text):
        found.extend(enums.get(name, []))
    return list(dict.fromkeys(found))


def task_run_line(pipeline: Any) -> str:
    """The line that posts *pipeline*: ``/tasks --durable <name>`` when a step
    waits on the owner or polls (a session cannot hold those), else ``/tasks
    run <name>``; each required param as ``name=…``, and each ``one_of`` group
    as ``(track=… or length=…)``. The ``…`` marks a value to fill, never one to
    post: a placeholder is refused when the task is posted (2026-10-18)."""
    durable = False
    try:
        from xlii.tasks.model import KIND_OWNER, KIND_WAIT
        from xlii.tasks.parse import walk_steps

        durable = any(s.kind in (KIND_OWNER, KIND_WAIT)
                      for _label, s in walk_steps(pipeline.steps, by_id=True))
    except Exception:  # noqa: BLE001
        durable = False
    head = f"/tasks --durable {pipeline.name}" if durable else f"/tasks run {pipeline.name}"
    req = [f"{p.name}=…" for p in (getattr(pipeline, "params", None) or []) if getattr(p, "required", False)]
    groups = ["(" + " or ".join(f"{n}=…" for n in g) + ")" for g in (getattr(pipeline, "one_of", None) or [])]
    return " ".join([head, *req, *groups])


def search_tasks(intent: str, xli_dir: Optional[Path], limit: int = 3) -> tuple[list[TaskHit], int]:
    """The stock and desk tasks that fit *intent*, best first, and how many
    tasks were searched. A task is scored on its name, the cards its steps
    play and their categories, its description and its params."""
    from xlii.plugin import Plugin, intent_tokens

    tokens = intent_tokens(intent)
    try:
        from xlii.tasks.store import list_pipeline_entries, load_pipeline, pipeline_file

        entries = list_pipeline_entries(xli_dir) if xli_dir is not None else []
        if xli_dir is None:
            from xlii.tasks.store import stock_tasks_dir

            entries = [(p.stem, "stock") for p in sorted(stock_tasks_dir().glob("*.toml"))]
    except Exception:  # noqa: BLE001
        return [], 0
    if not tokens:
        return [], len(entries)
    hits: list[TaskHit] = []
    for name, origin in entries:
        try:
            pipe = load_pipeline(xli_dir, name) if xli_dir is not None else _load_stock(name)
            path = pipeline_file(xli_dir, name) if xli_dir is not None else _stock_path(name)
        except Exception:  # noqa: BLE001 — a task that does not load is not offered
            continue
        played = _played_cards(path, pipe)
        cats: list[str] = []
        for pid in played:
            try:
                cats.extend(str(c) for c in (Plugin(id=pid).metadata().get("categories") or []))
            except Exception:  # noqa: BLE001
                continue
        name_l = name.lower()
        played_l = " ".join(played).lower()
        cats_l = " ".join(cats).lower()
        desc_l = (pipe.description or "").lower()
        params_l = " ".join(
            " ".join([p.name, p.help or "", " ".join(p.enum or [])]) for p in (pipe.params or [])
        ).lower()
        score = 0.0
        for tok in tokens:
            if tok in name_l:
                score += 3.0
            elif tok in played_l:
                score += 2.5
            elif tok in cats_l:
                score += 2.0
            elif tok in desc_l:
                score += 1.0
            elif tok in params_l:
                score += 0.5
        if score > 0:
            hits.append(TaskHit(
                name=name, origin="desk" if origin == "project" else "stock",
                description=" ".join((pipe.description or "").split()),
                run_line=task_run_line(pipe), score=score,
                paid=[a for pid in played for a in paid_actions(pid)],
            ))
    # best fit first; on a tie, the task that drives a paid render (the owner's door for it)
    hits.sort(key=lambda h: (h.score, bool(h.paid)), reverse=True)
    return hits[:limit], len(entries)


def _stock_path(name: str) -> Path:
    from xlii.tasks.store import stock_tasks_dir

    return stock_tasks_dir() / f"{name}.toml"


def _load_stock(name: str) -> Any:
    from xlii.tasks.store import load_stock_pipeline

    return load_stock_pipeline(name)


def _card_state(card: HouseCard) -> str:
    who = ", ".join(card.seats)
    if card.installed:
        paid = paid_actions(card.id)
        metered = metered_actions(card.id)
        if metered:
            grants = ", ".join(a.replace(" ", ":") for a in paid)
            own = ", ".join(metered)
            owners = " · ".join(f"`/play {a} …`" for a in paid if a not in metered)
            return (f"held by {who} — it spends on the owner's key: asked with the owner present (an @seat ask, "
                    f"/chat <seat>) the seat plays {own} itself; an assign_seat ticket runs with no owner present "
                    "and spends only under a spend grant the owner approves (assign_seat … spend_cap_usd=… "
                    f"spend_on=[{grants}])" + (f"; {owners} is the owner's line or a grant" if owners else ""))
        if paid:
            lines = " · ".join(f"`/play {a} …`" for a in paid)
            grantable = [a for a in paid if _grantable(card.seats, a)]
            if not grantable:
                # x reply / post (2026-11-17): no price code, so no spend grant
                # can carry it — offering one sent Mojo into a refused
                # assign_seat and then a /play line with a handle for a post id
                return (f"held by {who} — the owner's line every time: their {lines} line, with "
                        "every value real (a seat may read first to find one); no spend grant "
                        "or ticket plays it")
            grants = ", ".join(a.replace(" ", ":") for a in grantable)
            return (f"held by {who} — a paid render, the owner's: their {lines} line, "
                    "or a task below that renders; assign_seat it only with a spend grant the owner "
                    f"approves (spend_cap_usd=… spend_on=[{grants}])")
        return f"held by {who} — route with assign_seat"
    if card.stock:
        return f"on {who}'s loadout, not installed — `{INSTALL_LINE}`"
    return f"on {who}'s loadout, not installed — no such card on this box"


def _grantable(seats: Any, action: str) -> bool:
    """Whether a spend grant can carry *action* (``<card> <action>``) for one
    of *seats* — the same check ``assign_seat … spend_on=`` meets."""
    try:
        from xlii.spend_grants import _card_scope_problem

        key = action.replace(" ", ":", 1)
        return any(not _card_scope_problem(seat, key) for seat in seats)
    except Exception:  # noqa: BLE001 — unsure is not grantable: the owner's line still works
        return False


def _short(text: str, cap: int = 220) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= cap else one[: cap - 1].rstrip() + "…"


PAID_TASKS_HEAD = (
    "Tasks — the owner's door for paid renders (every render in one waits on the owner's yes, "
    "with its price; a seat's ticket has no owner to say yes, so it spends only under a spend "
    "grant the owner approves — assign_seat … spend_cap_usd=… spend_on=[…]). Hand "
    "the owner the run line with a real value in place of every … — a name, the owner's words, a "
    "file that is on this box; ask the owner for any you do not have. A placeholder is refused:"
)
TASKS_HEAD = (
    "Tasks (stock and desk; post the run line with a real value in place of every … — "
    "a name, the owner's words, a file that is on this box; ask the owner for any you do not "
    "have. A placeholder is refused):"
)


def house_search_lines(intent: str, *, own: Any = (),
                       xli_dir: Optional[Path] = None) -> tuple[list[str], int, int, int, bool]:
    """``(lines, cards searched, seats holding them, tasks searched, lead)`` —
    the house half of a router's ``plugin_search``: the roster seats' cards
    that fit (each with the seat that holds it, or why it cannot be played)
    and the tasks that fit, with their run line. *own* is the caller's own
    card ids (listed by the caller, never twice). Empty lines when nothing in
    the house fits. When the best task drives a paid render the tasks come
    first and ``lead`` is True: the caller puts these lines ahead of its own."""
    cards = house_cards(own)
    holders = {s for c in cards for s in c.seats}
    card_lines: list[str] = []
    for p, score, card in search_house_cards(intent, cards):
        try:
            cats = ", ".join(p.categories()) or "—"
            effect, trust = p.effect_trust()
            desc = p.description() or "(no description)"
            title = p.name()
        except Exception:  # noqa: BLE001 — a card with no text still names its seat
            cats, effect, trust, desc, title = "—", "?", "?", "(no card text on this box)", card.id
        if not card_lines:
            card_lines.append("Held by roster seats (not yours to call — route the work to the seat):")
        card_lines.append(
            f"- [{card.id}] {_card_state(card)} (score={score:.1f}, {effect} · {trust}, categories={cats})\n"
            f"    {title}: {_short(desc)}"
        )
    tasks, n_tasks = search_tasks(intent, xli_dir)
    lead = bool(tasks and tasks[0].paid)
    task_lines: list[str] = []
    if tasks:
        task_lines.append(PAID_TASKS_HEAD if lead else TASKS_HEAD)
        for t in tasks:
            paid = (" — the owner's door for paid renders (" + ", ".join(t.paid) + ")") if t.paid else ""
            task_lines.append(f"- {t.name} ({t.origin}, score={t.score:.1f}){paid}: {t.run_line}\n"
                              f"    {_short(t.description)}")
    lines = task_lines + card_lines if lead else card_lines + task_lines
    return lines, len(cards), len(holders), n_tasks, lead
