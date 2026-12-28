"""The house map (proposals/house-map.md M0–M1).

Owner, 2026-11-03: "an internal 'map'" — after Mojo explained the ``yt-study``
task wrong twice: no tool read a task (``plugin_get`` errors on one, and
``plugin_search`` cut its description), so Mojo guessed that gemini-sandbox
"builds the study" when the file has scribe write it and a quiz.

The map is code, never a model: every roster seat (what it is, its brain and
hire, the cards and skills its loadout holds, the task steps that name it),
every stock, desk and project task (its params and each step in order: a card
action, a seat's ask, a question for the owner, a paid step, and the paths the
steps name), and every card a seat holds (its actions, which spend, its key).

Names (proposals/mojo-knows-its-house.md K1; owner, 2026-11-30: "it doesnt
even know what it, itself, is"): the map also holds this machine (its
hostname, the job node it posts as, throne or node) and every roster node with
what it is and every name it goes by — the owner's ``aliases`` on the node's
``fabric_nodes`` entry, then the names its remote already has (the connection
name, the first label of its host). :func:`nodes_line` is Mojo's prompt line;
:func:`node_note` is the line code puts under an ask that names a node.

- :func:`build` reads the house; never raises (an unreadable file is skipped).
- :func:`digest` is a hash of the built map: it moves only when the house does.
- :func:`compact` is the form in Mojo's first system prompt. It is rendered
  from the map alone, so an unchanged house gives byte-identical text and the
  provider's prompt cache stays warm.
- :func:`entry` is the full form of one seat, task or card — the ``house_map``
  tool's answer.
- :func:`current` is the map a turn uses: rebuilt only when a file it reads
  changes (a stat walk), and then ``<config>/house/map.json`` and ``map.md``
  are rewritten for the owner when the digest moved (:func:`refresh` forces
  a build).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

KINDS = ("seat", "task", "card")
COMPACT_DESC = 90                      # a task's first clause in the compact form
_PATH = re.compile(r"(?<![\w/:.])(?:~/|(?:[\w.-]|\{\{[a-z_]+\}\})+/)(?:[\w.-]|\{\{[a-z_]+\}\}|/)+")
_SLASH_CARD = re.compile(r"^/(?:play|plugin\s+call)\s+([A-Za-z0-9][A-Za-z0-9_.-]*|\{\{[a-z_]+\}\})\s*([\w-]*)")
_SENTENCE = re.compile(r"(?<=[.!?])\s")


@dataclass
class StepLine:
    """One step: ``kind`` ∈ card · seat · owner · wait · shell · agent · each."""
    id: str
    kind: str
    what: str                                   # one line: the action, the ask's first sentence
    seat: str = ""
    card: str = ""
    action: str = ""
    paid: bool = False
    paths: list[str] = field(default_factory=list)


@dataclass
class TaskEntry:
    name: str
    origin: str                                 # stock · desk
    description: str
    run_line: str
    params: list[tuple[str, bool, str]] = field(default_factory=list)   # (name, required, help)
    steps: list[StepLine] = field(default_factory=list)

    def seats(self) -> list[str]:
        return list(dict.fromkeys(s.seat for s in self.steps if s.seat))

    def cards(self) -> list[str]:
        return list(dict.fromkeys(s.card for s in self.steps if s.card))


@dataclass
class SeatEntry:
    name: str
    what: str
    brain: str
    hire: str
    flags: list[str] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)      # "<task>/<step>" that ask this seat


@dataclass
class CardEntry:
    id: str
    seats: list[str]
    key: str                                    # set · unset · no key · unknown (this process)
    actions: list[str] = field(default_factory=list)
    paid: list[str] = field(default_factory=list)
    about: str = ""                             # the card's own description line
    action_lines: list[str] = field(default_factory=list)   # "id — what it does · params: …"


@dataclass
class HostEntry:
    """This machine."""
    hostname: str = ""
    body: str = ""                              # the job node name it posts as
    throne: bool = False
    node: bool = False                          # a node of a house (bearings.is_node): named, or its daemon records a throne


@dataclass
class NodeEntry:
    """A roster node: one machine, every name it goes by."""
    name: str
    what: str = ""
    aliases: list[str] = field(default_factory=list)    # the owner's, then the remote's own names
    remote: str = ""


@dataclass
class HouseMap:
    seats: list[SeatEntry] = field(default_factory=list)
    tasks: list[TaskEntry] = field(default_factory=list)
    cards: list[CardEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    host: HostEntry = field(default_factory=HostEntry)
    nodes: list[NodeEntry] = field(default_factory=list)
    brain_posture: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------- build


def _one_line(text: str, cap: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= cap else text[: cap - 1].rstrip() + "…"


def _first_sentence(text: str, cap: int = 140) -> str:
    text = " ".join(str(text or "").split())
    return _one_line(_SENTENCE.split(text, maxsplit=1)[0] if text else "", cap)


def _paths(text: str) -> list[str]:
    out = []
    for m in _PATH.findall(str(text or "")):
        p = m.rstrip(".,;:)")
        if "/" in p.rstrip("/") and not p.startswith(("http", "www.")) and p.count("/") >= 1:
            out.append(p)
    return list(dict.fromkeys(out))


def _paid_set(card: str) -> set[str]:
    try:
        from xlii.house_view import paid_actions

        return {a.split(" ", 1)[1] for a in paid_actions(card) if " " in a}
    except Exception:  # noqa: BLE001
        return set()


def _step_line(label: str, step: Any) -> StepLine:
    from xlii.tasks import model as M

    kind = getattr(step, "kind", "")
    body = str(getattr(step, "body", "") or "")
    if kind == M.KIND_SLASH:
        m = _SLASH_CARD.match(body.strip())
        if m:
            card, action = m.group(1), m.group(2)
            return StepLine(id=label, kind="card", what=_one_line(body, 160), card=card, action=action,
                            paid=action in _paid_set(card), paths=_paths(body))
        return StepLine(id=label, kind="slash", what=_one_line(body, 160), paths=_paths(body))
    if kind == M.KIND_SEAT:
        return StepLine(id=label, kind="seat", what=_first_sentence(body), seat=str(step.seat or ""),
                        paths=_paths(body))
    if kind == M.KIND_OWNER:
        return StepLine(id=label, kind="owner", what=_first_sentence(body))
    if kind == M.KIND_WAIT:
        return StepLine(id=label, kind="wait", what=_one_line(body, 160))
    if kind == M.KIND_EACH:
        each = getattr(step, "each", {}) or {}
        return StepLine(id=label, kind="each", what=f"for each {each.get('as', 'item')} in {each.get('over', '?')}")
    # a shell step's words are a script: its "paths" are variables, not places
    return StepLine(id=label, kind=kind or "step", what=_first_sentence(body))


def _tasks(xli_dir: Optional[Path], notes: list[str]) -> list[TaskEntry]:
    try:
        from xlii.house_view import task_run_line
        from xlii.tasks.parse import walk_steps
        from xlii.tasks.store import list_pipeline_entries, load_pipeline, load_stock_pipeline, stock_tasks_dir

        if xli_dir is not None:
            entries = list_pipeline_entries(xli_dir)
        else:
            entries = [(p.stem, "stock") for p in sorted(stock_tasks_dir().glob("*.toml"))]
    except Exception as e:  # noqa: BLE001
        notes.append(f"tasks unreadable ({type(e).__name__})")
        return []
    out = []
    for name, origin in entries:
        try:
            pipe = load_pipeline(xli_dir, name) if xli_dir is not None else load_stock_pipeline(name)
        except Exception:  # noqa: BLE001 — a task that does not load is not on the map
            notes.append(f"task {name} does not load")
            continue
        steps = [_step_line(label, s) for label, s in walk_steps(pipe.steps, by_id=True)]
        params = [(p.name, bool(p.required), _one_line(p.help or "", 200)) for p in (pipe.params or [])]
        out.append(TaskEntry(name=name, origin="desk" if origin == "project" else "stock",
                             description=" ".join((pipe.description or "").split()),
                             run_line=task_run_line(pipe), params=params, steps=steps))
    return out


def _seats(tasks: list[TaskEntry], notes: list[str]) -> list[SeatEntry]:
    try:
        from xlii.opening_shop import seat_one_liner
        from xlii.persona import Persona
        from xlii.roster import load_roster
        from xlii.seat_room import parse_loadout_plugins

        seats = load_roster().seats
    except Exception as e:  # noqa: BLE001
        notes.append(f"roster unreadable ({type(e).__name__})")
        return []
    asked: dict[str, list[str]] = {}
    for t in tasks:
        for s in t.steps:
            if s.seat:
                asked.setdefault(s.seat, []).append(f"{t.name}/{s.id}")
    out = []
    for name, seat in sorted(seats.items()):
        cards: list[str] = []
        skills: list[str] = []
        try:
            lo = Persona(getattr(seat, "persona", "") or name).loadout()
            cards = parse_loadout_plugins(lo)
            raw = (lo or {}).get("skills") if isinstance(lo, dict) else None
            skills = [str(x) for x in raw] if isinstance(raw, list) else []
        except Exception:  # noqa: BLE001 — an unreadable persona holds nothing
            pass
        flags = [f for f, on in (("live", getattr(seat, "live", False)),
                                 ("plugins", getattr(seat, "plugins", False)),
                                 ("desk", getattr(seat, "agent_desk", False)),
                                 ("writes", (getattr(seat, "hire", "read") or "read") == "write")) if on]
        out.append(SeatEntry(name=name, what=seat_one_liner(seat), brain=str(getattr(seat, "brain", "") or "pool"),
                             hire=str(getattr(seat, "hire", "") or "read"), flags=flags, cards=cards,
                             skills=skills, steps=asked.get(name, [])))
    return out


CARD_ABOUT = 400       # the card's description, as its frontmatter says it
ACTION_ABOUT = 200     # one action's description


def _card_about(text: str) -> str:
    """The card's own ``description:`` line — what the card says it does, so
    an entry read before describing the card has the card's words to use."""
    from xlii.plugin_manifest import load_frontmatter_yaml

    parts = (text or "").split("---", 2)
    if len(parts) < 3:
        return ""
    try:
        meta = load_frontmatter_yaml(parts[1])
    except Exception:  # noqa: BLE001 — a card whose header won't parse says nothing
        return ""
    return _one_line(meta.get("description") if isinstance(meta, dict) else "", CARD_ABOUT)


def _action_line(a: Any) -> str:
    """``id — what it does · params: name (required), name=default`` — the
    names a ``/play`` line takes, as the card spells them. A ``const`` param
    is the card's own and a ``secret`` one is never typed by a brain: neither
    is listed."""
    params = []
    for name, spec in (getattr(a, "params", None) or {}).items():
        if getattr(spec, "const", None) is not None or getattr(spec, "secret", False):
            continue
        if getattr(spec, "required", False):
            params.append(f"{name} (required)")
        elif getattr(spec, "default", None) not in (None, ""):
            params.append(f"{name}={_one_line(spec.default, 30)}")
        else:
            params.append(name)
    line = f"{a.id} — {_one_line(getattr(a, 'description', ''), ACTION_ABOUT) or '(no description)'}"
    return line + (" · params: " + ", ".join(params) if params else "")


def _cards(seats: list[SeatEntry]) -> list[CardEntry]:
    held: dict[str, list[str]] = {}
    for s in seats:
        for c in s.cards:
            held.setdefault(c, []).append(s.name)
    out = []
    for cid in sorted(held):
        actions: list[str] = []
        about, lines = "", []
        key = "unknown"
        try:
            from xlii.opening_shop import _plugin_key_state
            from xlii.plugin import Plugin, stock_markdown
            from xlii.plugin_manifest import parse_manifest

            plugin = Plugin(id=cid)
            text = plugin.read_raw() if plugin.path.exists() else stock_markdown(cid)
            manifest = parse_manifest(text) if text else None
            actions = [a.id for a in (manifest.actions if manifest else [])]
            about = _card_about(text)
            lines = [_action_line(a) for a in (manifest.actions if manifest else [])]
            key = _plugin_key_state(plugin) or "no key"
        except Exception:  # noqa: BLE001 — an unreadable card is listed by id
            pass
        out.append(CardEntry(id=cid, seats=held[cid], key=key, actions=actions, paid=sorted(_paid_set(cid)),
                             about=about, action_lines=lines))
    return out


ALIAS_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
WHAT_MAX = 120
_ADDRESS = re.compile(r"^(?:[0-9.]+|\[?[0-9a-f]*:[0-9a-f:.]*\]?)$", re.IGNORECASE)


def _hostname() -> str:
    """This machine's short host name ('' when it has none)."""
    try:
        import socket

        return socket.gethostname().split(".")[0].strip()
    except OSError:
        return ""


def host_label(host: str) -> str:
    """The first label of a remote's host name — ``app-box`` of
    ``app-box.example.ts.net`` — and '' for a bare address."""
    h = str(host or "").strip()
    if not h or _ADDRESS.match(h):
        return ""
    return h.split(".")[0]


def node_aliases(name: str, spec: Any, conns: Any) -> list[str]:
    """Every other name a node goes by, in order: the owner's ``aliases``,
    then its remote's connection name and the first label of that remote's
    host. Each once, never the node's own name, only name-shaped words."""
    spec = spec if isinstance(spec, dict) else {}
    out: list[str] = []

    def add(word: Any) -> None:
        w = str(word or "").strip()
        if w and ALIAS_RX.match(w) and w.lower() != name.lower() and w.lower() not in (x.lower() for x in out):
            out.append(w)

    recorded = spec.get("aliases")
    for word in recorded if isinstance(recorded, (list, tuple)) else ():
        add(word)
    remote = str(spec.get("remote") or "").strip()
    add(remote)
    conn = (conns or {}).get(remote) if isinstance(conns, dict) else None
    add(host_label(str((conn or {}).get("host") or "") if isinstance(conn, dict) else ""))
    return out


def _config() -> Any:
    from xlii.config import GlobalConfig

    return GlobalConfig.load()


def _host_and_nodes(notes: list[str]) -> tuple[HostEntry, list[NodeEntry]]:
    host = HostEntry(hostname=_hostname())
    try:
        cfg = _config()
    except Exception as e:  # noqa: BLE001 — an unreadable config is a note; the map stands
        notes.append(f"nodes unreadable ({type(e).__name__})")
        return host, []
    try:
        from xlii.bearings import _body_ids, _is_throne, is_node

        host.throne = _is_throne(cfg)
        host.body = _body_ids(cfg)[0]
        host.node = is_node(cfg)
    except Exception:  # noqa: BLE001 — the host line says less
        pass
    roster = getattr(cfg, "fabric_nodes", None) or {}
    conns = getattr(cfg, "ftp_connections", None) or {}
    nodes: list[NodeEntry] = []
    for name in sorted(roster):
        spec = roster[name] if isinstance(roster[name], dict) else {}
        nodes.append(NodeEntry(name=str(name), what=_one_line(str(spec.get("what") or ""), WHAT_MAX),
                               aliases=node_aliases(str(name), spec, conns),
                               remote=str(spec.get("remote") or "").strip()))
    # one name, one machine: an alias that is another node's name, or that an
    # earlier node already holds, names neither — it is dropped and noted
    names = {n.name.lower() for n in nodes}
    held: dict[str, str] = {}
    for n in nodes:
        kept = []
        for alias in n.aliases:
            key = alias.lower()
            if key in names or key in held:
                notes.append(f"node alias {alias!r} on {n.name} also names {held.get(key) or alias}: ignored")
                continue
            held[key] = n.name
            kept.append(alias)
        n.aliases = kept
    return host, nodes


def _brain_posture_summary(cfg: Any = None) -> str:
    """Short forced-posture description for Mojo's house map and seat runs
    (``""`` under multi-brain so everyday prompts stay byte-identical; F2)."""
    try:
        from xlii import brain_posture as bp
        from xlii.config import GlobalConfig

        pos = bp.brain_posture()
        if pos == bp.MULTI:
            return ""
        use_cfg = cfg if cfg is not None else GlobalConfig.load()
        label = bp.posture_label(use_cfg)
        d = bp.current(use_cfg, pos)
        if d is None:
            return label
        bits = ["strict" if d.strict else "lenient"]
        single = bp._single_model_note(use_cfg, d)
        if single:
            bits.append(single)
        return f"{label} ({'; '.join(bits)})"
    except Exception:  # noqa: BLE001 — map build never fails on posture read
        return ""


def posture_note(cfg: Any = None) -> str:
    """``[house] brain posture is …`` for a seat run's ask when forced, else ``""``."""
    summary = _brain_posture_summary(cfg)
    return f"[house] brain posture is {summary}." if summary else ""


def posture_line(m: HouseMap) -> str:
    """Mojo's own turn-prompt line for the active brain posture (proposals/one-provider.md,
    F2 / posture section D). Empty under multi-brain so everyday prompts stay unchanged."""
    summary = str(getattr(m, "brain_posture", "") or "").strip()
    if not summary:
        return ""
    if summary.startswith("paranoid"):
        pos_word = "paranoid"
    elif summary.startswith("one-brain"):
        pos_word = "one-brain"
    else:
        return f"Brain posture: {summary}."
    if "→ undesignated" in summary:
        return f"Brain posture: {pos_word}, undesignated — every brain turn is refused until designated or flipped back."
    rest = summary.split("→", 1)[1].strip() if "→" in summary else ""
    prov_part, _, paren = rest.partition("(")
    provider = prov_part.split("·", 1)[0].strip()
    details = paren.rstrip(")").strip()
    detail_tag = f" ({details})" if details else ""
    line = (
        f"Brain posture: {pos_word}, designated to {provider}{detail_tag}. "
        f"Every seat's brain goes to {provider} while it holds, so routing work to a seat "
        "does not change which provider thinks."
    )
    if pos_word == "paranoid":
        line += (
            " Some things cannot move to it yet (pictures, voices, xAI's own web search) "
            "and still go to their own vendors."
        )
    return line


def build(xli_dir: Optional[Path] = None) -> HouseMap:
    """The house as it is on disk now. Never raises."""
    m = HouseMap()
    m.tasks = _tasks(xli_dir, m.notes)
    m.seats = _seats(m.tasks, m.notes)
    m.cards = _cards(m.seats)
    m.host, m.nodes = _host_and_nodes(m.notes)
    m.brain_posture = _brain_posture_summary()
    return m


_CACHE: dict[str, tuple[tuple, HouseMap]] = {}


def _signature(xli_dir: Optional[Path]) -> tuple:
    """Every file the map reads, with its mtime and size: a cheap stat walk,
    so a turn reuses the map until one of them changes."""
    try:
        from xlii.persona import PERSONAS_DIR
        from xlii.plugin import PLUGINS_DIR
        from xlii.roster import roster_path
        from xlii.tasks.store import stock_tasks_dir, tasks_dir

        from xlii import brain_posture as _bp_mod
        from xlii import config as _config_mod

        # the config file holds the nodes and the remotes that reach them;
        # the brain_posture file flips Mojo's house picture immediately
        places = [roster_path(), PERSONAS_DIR, PLUGINS_DIR, stock_tasks_dir(),
                  _config_mod.GLOBAL_CONFIG_FILE, _bp_mod._posture_path()]
        if xli_dir is not None:
            places.append(tasks_dir(xli_dir))
    except Exception:  # noqa: BLE001 — no signature: build every time
        return (object(),)
    import os as _os

    sig: list = [("env:XLII_BRAIN_POSTURE", _os.environ.get("XLII_BRAIN_POSTURE", ""))]
    for place in places:
        p = Path(place)
        files = sorted(p.rglob("*")) if p.is_dir() else [p]
        for f in files:
            try:
                st = f.stat()
            except OSError:
                continue
            if f.is_file():
                sig.append((str(f), st.st_mtime_ns, st.st_size))
    return tuple(sig)


def current(xli_dir: Optional[Path] = None) -> HouseMap:
    """The map, rebuilt only when a file it reads has changed."""
    key = str(xli_dir or "")
    sig = _signature(xli_dir)
    hit = _CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    m = build(xli_dir)
    _CACHE[key] = (sig, m)
    if xli_dir is None:
        _keep_page(m)                    # the owner's page follows the house map
    return m


def digest(m: HouseMap) -> str:
    """A hash of the map: it moves only when the house does. A card's key
    state is left out — it depends on this process's environment, not on the
    house — and so is the compact form, which never shows it."""
    d = m.to_dict()
    for c in d["cards"]:
        c.pop("key", None)
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode("utf-8")).hexdigest()[:16]


# -------------------------------------------------------------------- render


def _flow(t: TaskEntry) -> str:
    """A task's steps as one arrow line: ``yt-dlp info → scribe → you → gemini-sandbox ground ($)``."""
    parts: list[str] = []
    for s in t.steps:
        if s.kind == "card":
            piece = f"{s.card} {s.action}".strip() + (" ($)" if s.paid else "")
        elif s.kind == "seat":
            piece = s.seat or "a seat"
        elif s.kind == "owner":
            piece = "you"
        elif s.kind == "each":
            piece = "each"
        else:
            piece = s.kind
        if not parts or parts[-1] != piece:
            parts.append(piece)
    return " → ".join(parts)


def _clause(text: str) -> str:
    head = re.split(r"\s\(|:\s|;\s", text, maxsplit=1)[0]
    return _one_line(head, COMPACT_DESC)


READ_RULE = ("Before you explain or route a seat, a task or a card, read its entry: "
             "house_map kind=task|seat|card name=<name>. Answer from the entry, never from memory; "
             "a task you explain is the steps the entry lists, in that order. Read before you "
             "describe: what a card, seat or task does — to the owner, or in a draft another "
             "person will read — is what its entry says, never what its name suggests; when the "
             "entry does not say, say you don't know. A /play line you write uses the param names "
             "the entry lists.")


SEAT_READ_RULE = ("describe: read before you describe. What xlii, a seat or a card does — told "
                  "to the owner, or in a draft another person will read — is what house_map "
                  "kind=card|seat|task name=<name> says, never what its name suggests; a draft's "
                  "/play line uses the param names the entry lists. When the entry does not say, "
                  "say you don't know.")


NAMED_MIN = 4          # a shorter id (x, dj, …) is an ordinary word too often to flag
NAMED_MAX = 5
_HANDLE_OR_LINK = re.compile(r"@[\w.-]+|https?://\S+", re.IGNORECASE)


def named_in(text: str, m: Optional[HouseMap] = None) -> list[tuple[str, str]]:
    """The house's own cards, seats and tasks a stranger's text names, as
    ``(kind, name)`` — word for word, ignoring case, never inside an
    ``@handle`` or a link (``@iris`` is an account, not the seat). Code only:
    the note it feeds points the brain at the entry, it says nothing itself."""
    words = _HANDLE_OR_LINK.sub(" ", str(text or ""))
    if not words.strip():
        return []
    m = m if m is not None else current()
    out: list[tuple[str, str]] = []
    for kind, pool in (("card", m.cards), ("seat", m.seats), ("task", m.tasks)):
        for item in pool:
            name = str(getattr(item, "name", getattr(item, "id", "")) or "")
            if len(name) < NAMED_MIN or any(n == name for _k, n in out):
                continue
            if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", words, re.IGNORECASE):
                out.append((kind, name))
            if len(out) >= NAMED_MAX:
                return out
    return out


def named_note(text: str, m: Optional[HouseMap] = None) -> str:
    """One code-written line under a fence whose text names the house's own
    card, seat or task (2026-11-18: courier took a mention's "mugshots" for a
    typo of "messages" — the card is xlii's own): which, and the read."""
    try:
        hits = named_in(text, m)
    except Exception:  # noqa: BLE001 — no map, no note; the fence stands alone
        return ""
    if not hits:
        return ""
    bits = ", ".join(f"{name} ({kind}: house_map kind={kind} name={name})" for kind, name in hits)
    return (f"[house] that text names xlii's own {bits} — read the entry before you say what it is "
            "or does; never take it for a typo or a guess.")


NODE_RULE = ("Every name on a node's line means that one machine. A machine name on no line "
             "here is not one you know: say so, never guess which it is.")


def _host_piece(h: HostEntry) -> str:
    me = (h.hostname or "this machine") + (" — the throne" if h.throne else " — a node, not the throne")
    if h.body and h.body.lower() != (h.hostname or "").lower():
        me += f' (it posts jobs as "{h.body}")'
    return me


def _node_piece(n: NodeEntry) -> str:
    piece = n.name + (f" — {n.what}" if n.what else "")
    if n.aliases:
        piece += f" (also called {', '.join(n.aliases)})"
    return piece


def nodes_line(m: HouseMap) -> str:
    """Mojo's addendum line for the machines: this one, then every roster
    node with what it is and every name it goes by. Deterministic."""
    none = "none recorded here (a node keeps no roster; the throne does)" if m.host.node else "none recorded"
    return ("[HOUSE MAP] this machine: " + _host_piece(m.host) + ". nodes: "
            + (" · ".join(_node_piece(n) for n in m.nodes) or none) + ". " + NODE_RULE)


def nodes_named(text: str, m: Optional[HouseMap] = None) -> list[tuple[str, NodeEntry]]:
    """The roster nodes a text names, as ``(the word it used, the node)`` —
    by the node's own name or any alias, whole words, ignoring case, never
    inside an ``@handle`` or a link. Each node once."""
    words = _HANDLE_OR_LINK.sub(" ", str(text or ""))
    if not words.strip():
        return []
    m = m if m is not None else current()
    out: list[tuple[str, NodeEntry]] = []
    for n in m.nodes:
        for name in (n.name, *n.aliases):
            if len(name) >= NAMED_MIN and re.search(
                    rf"(?<![\w-]){re.escape(name)}(?![\w-])", words, re.IGNORECASE):
                out.append((name, n))
                break
    return out


def node_note(text: str, m: Optional[HouseMap] = None) -> str:
    """One code-written line for an ask that names a node (2026-11-29: a
    doctor ticket said of app-box "It is not cloudbox" — they are one
    machine): which node each name is, what it is, and its other names. ''
    when the text names none. Never raises."""
    try:
        m = m if m is not None else current()
        hits = nodes_named(text, m)
    except Exception:  # noqa: BLE001 — no map, no note; the ask stands alone
        return ""
    if not hits:
        return ""
    bits = []
    for word, n in hits:
        others = [a for a in (n.name, *n.aliases) if a.lower() not in (word.lower(), n.name.lower())]
        said = n.name if word.lower() == n.name.lower() else f"{word} = the node {n.name}"
        tail = "; ".join(x for x in (n.what, f"also called {', '.join(others)}" if others else "",
                                     f"remote {n.remote}" if n.remote else "") if x)
        bits.append(said + (f" ({tail})" if tail else ""))
    return ("[house] the machines this ask names: " + " · ".join(bits)
            + ". Each is one machine under all its names; a tool that takes a node takes the node's name.")


def tasks_line(m: HouseMap) -> str:
    """Mojo's addendum line for the tasks (the seats and their cards already
    have the roster and hands lines): each task, what it is, its steps' flow,
    and the read rule."""
    bits = [f"{t.name} — {_clause(t.description)} ({_flow(t)})" for t in m.tasks]
    return "[HOUSE MAP] tasks: " + (" · ".join(bits) or "none") + ".\n" + READ_RULE


def compact(m: HouseMap) -> str:
    """Mojo's first-system-prompt form: every seat with what it is and its
    cards, every task with what it is and its steps' flow. Deterministic."""
    seat_bits = []
    for s in m.seats:
        piece = s.name + (f" — {s.what}" if s.what else "")
        if s.cards:
            piece += f" [cards: {', '.join(s.cards)}]"
        seat_bits.append(piece)
    task_bits = [f"{t.name} — {_clause(t.description)} ({_flow(t)})" for t in m.tasks]
    lines = ["[HOUSE MAP] seats: " + (" · ".join(seat_bits) or "none")]
    lines.append("tasks: " + (" · ".join(task_bits) or "none"))
    if m.brain_posture:
        lines.append(f"brain posture: {m.brain_posture}")
    lines.append(READ_RULE)
    return "\n".join(lines)


def _render_task(t: TaskEntry) -> str:
    out = [f"task {t.name} ({t.origin})", t.description, "", f"run: {t.run_line}"]
    if t.params:
        out.append("params:")
        out += [f"  {n}{' (required)' if req else ''} — {h}" for n, req, h in t.params]
    out.append("steps, in order:")
    for i, s in enumerate(t.steps, 1):
        if s.kind == "card":
            head = f"{s.card} {s.action}".strip() + (" — paid, on your key" if s.paid else "")
        elif s.kind == "seat":
            head = f"seat {s.seat} is asked: {s.what}"
        elif s.kind == "owner":
            head = f"asks you: {s.what}"
        else:
            head = f"{s.kind}: {s.what}"
        out.append(f"  {i}. [{s.id}] {head}")
        if s.kind == "card":
            out.append(f"     {s.what}")
        if s.paths:
            out.append(f"     paths: {', '.join(s.paths)}")
    who = t.seats()
    if who:
        out.append("seats: " + ", ".join(who))
    if t.cards():
        out.append("cards: " + ", ".join(t.cards()))
    return "\n".join(out)


def _render_seat(s: SeatEntry) -> str:
    out = [f"seat {s.name}" + (f" — {s.what}" if s.what else ""),
           f"brain {s.brain} · hire {s.hire}" + (f" · {' · '.join(s.flags)}" if s.flags else "")]
    out.append("cards: " + (", ".join(s.cards) or "none"))
    if s.skills:
        out.append("skills: " + ", ".join(s.skills))
    out.append("task steps that ask it: " + (", ".join(s.steps) or "none"))
    return "\n".join(out)


def _render_card(c: CardEntry) -> str:
    out = [f"card {c.id} · held by {', '.join(c.seats)} · key {c.key}"]
    if c.about:
        out.append(f"what it does (the card's own words): {c.about}")
    if c.action_lines:
        out.append("actions (a /play line takes these param names, exactly):")
        out.extend(f"- {line}" for line in c.action_lines)
    else:
        out.append("actions: " + (", ".join(c.actions) or "(unreadable)"))
    if c.paid:
        out.append("paid (the owner's /play line): " + ", ".join(c.paid))
    return "\n".join(out)


def entry(m: HouseMap, kind: str, name: str) -> tuple[bool, str]:
    """The full entry for one seat, task or card: (found, text). A miss names
    what the map holds of that kind."""
    kind = (kind or "").strip().lower()
    name = (name or "").strip().lower()
    if kind not in KINDS:
        return False, f"house_map: kind is one of {', '.join(KINDS)}"
    pool: list[Any] = {"seat": m.seats, "task": m.tasks, "card": m.cards}[kind]
    for item in pool:
        if getattr(item, "name", getattr(item, "id", "")).lower() == name:
            return True, {"seat": _render_seat, "task": _render_task, "card": _render_card}[kind](item)
    known = ", ".join(getattr(i, "name", getattr(i, "id", "")) for i in pool) or "none"
    others = [k for k in KINDS if k != kind and any(
        getattr(i, "name", getattr(i, "id", "")).lower() == name
        for i in {"seat": m.seats, "task": m.tasks, "card": m.cards}[k])]
    hint = f" — {name} is a {others[0]}: house_map kind={others[0]} name={name}" if others else ""
    return False, f"house_map: no {kind} {name!r}{hint}. The {kind}s: {known}"


def render_all(m: HouseMap) -> str:
    """The whole map as a page (``<config>/house/map.md``)."""
    parts = ["# The house map", "", f"digest {digest(m)}", ""]
    parts += ["## Seats", ""] + [_render_seat(s) + "\n" for s in m.seats]
    parts += ["## Tasks", ""] + [_render_task(t) + "\n" for t in m.tasks]
    parts += ["## Cards", ""] + [_render_card(c) + "\n" for c in m.cards]
    parts += ["## Machines", "", f"this machine: {_host_piece(m.host)}", ""]
    parts += [f"node {_node_piece(n)}" + (f" · remote {n.remote}" if n.remote else "") for n in m.nodes] + [""]
    if m.notes:
        parts += ["## Notes", ""] + [f"- {n}" for n in m.notes]
    return "\n".join(parts).rstrip() + "\n"


# -------------------------------------------------------------------- refresh


def map_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "house"


def _keep_page(m: HouseMap, base: Optional[Path] = None) -> None:
    """``map.json`` + ``map.md`` under ``<config>/house/``, rewritten only
    when the digest moved. Never raises."""
    try:
        d = base or map_dir()
        stamp = d / "map.json"
        dg = digest(m)
        old = json.loads(stamp.read_text(encoding="utf-8")).get("digest") if stamp.is_file() else ""
        if old != dg:
            from xlii.atomicio import write_text_atomic

            d.mkdir(parents=True, exist_ok=True)
            write_text_atomic(stamp, json.dumps({"digest": dg, "map": m.to_dict()}, indent=1, sort_keys=True))
            write_text_atomic(d / "map.md", render_all(m))
    except Exception:  # noqa: BLE001 — the page is a courtesy; the map stands
        pass


def refresh(xli_dir: Optional[Path] = None, *, base: Optional[Path] = None) -> HouseMap:
    """Build the map now and keep its page (opening of shop). Never raises."""
    m = build(xli_dir)
    _keep_page(m, base)
    return m
