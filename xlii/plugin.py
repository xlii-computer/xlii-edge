"""Plugin management — markdown files describing external APIs/services.

A plugin is a markdown file with YAML frontmatter at
`~/.config/xlii/plugins/<id>.md`. The frontmatter holds machine-readable
metadata (id, name, description, categories, effect, trust, auth, actions).
A file without ``actions:`` is not a plugin.

Subscription is per-project (or per-persona): `<project>/.xlii/plugins.txt`
lists active plugin IDs, one per line. The agent only sees subscribed
plugins via `plugin_search` and `plugin_get` — keeps the active set
bounded as the catalog grows.

This module ships the plugin catalog, subscription file, and lint. Invocation
is ``plugin_call`` (HTTP + form + vault). A file without ``actions:`` is not a plugin.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Optional

from xlii.config import GLOBAL_CONFIG_DIR
from xlii.frontmatter import parse_frontmatter  # noqa: F401  (re-exported for callers)

PLUGINS_DIR = GLOBAL_CONFIG_DIR / "plugins"

# Per-project / per-persona subscription file lives at:
#   <project_root>/.xlii/plugins.txt
# One plugin id per line; comment lines start with #.
SUBSCRIPTION_FILENAME = "plugins.txt"

# Validation — plugin IDs go on disk as filenames; keep them tame.
_VALID_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


# Vault namespaces that are not cards (G-sandbox review, 2026-10-18): a card's
# own namespace is its id, so a user card named ``gig`` would be handed every
# gig brain's key (``vault.env_for_plugins`` reads ``vault.get(<id>)``). These
# ids are refused at create, by the lint and when a card is loaded. (``xlii:*``
# and ``__xlii_admin__`` are no valid id already: no ``:``, no leading ``_``.)
# ``elevenlabs`` holds the voice engine's key (``voices.ELEVENLABS_VAULT_NS``,
# speak-easy #70): a card of that name would be handed it the same way.
RESERVED_IDS = frozenset({"gig", "xlii", "elevenlabs"})


def is_reserved_id(name: str) -> bool:
    text = str(name or "").strip().lower()
    return text in RESERVED_IDS or text.startswith("xlii:")


def is_valid_id(name: str) -> bool:
    return bool(_VALID_ID.match(name)) and not is_reserved_id(name)


# Default risk levels — see proposal for semantics.
RISK_LOW = "low"        # read-only public APIs
RISK_MEDIUM = "medium"  # credentialed reads, rate-limited writes
RISK_HIGH = "high"      # public-facing writes (post tweet, send DM, etc.)
VALID_RISKS = {RISK_LOW, RISK_MEDIUM, RISK_HIGH}


# Starter template — opens in $EDITOR when the user runs `xlii plugin --new`.
# The example is a real-ish weather API so the user sees the expected shape.
DEFAULT_PLUGIN_TEMPLATE = """---
id: <fill-in>
name: <Display Name>
description: <one-line summary of what this API does>
categories: [misc]
effect: read-only
trust: subscription
auth_type: none
auth_env_vars: []
actions:
  - id: ping
    description: Stub GET — replace url and params
    method: GET
    url: https://example.com/
    params: {}
    output: interpret
---

# <Display Name>

<Prose description: what this API does.>

## Auth

Secrets go through a form action (``secret: true`` + ``store: true``).
Never put keys in this file. Never ask the agent to paste a password.

## Usage

```
/plugin subscribe <id>
/plugin call <id>.ping
```
"""


# --------------------------------------------------------------------------- #
#  Plugin
# --------------------------------------------------------------------------- #

@dataclass
class Plugin:
    """One plugin loaded from disk. Lazy: parses frontmatter on demand."""
    id: str

    @property
    def path(self) -> Path:
        return PLUGINS_DIR / f"{self.id}.md"

    def exists(self) -> bool:
        # A stock card is a real, callable plugin even when no copy sits in
        # PLUGINS_DIR (read_raw returns the packaged text). Disk-only exists()
        # made a subscribed stock plugin read as "file missing" on a box that
        # never ran --install-stock (2026-09-28). A reserved id is never a card.
        if is_reserved_id(self.id):
            return False
        return self.path.exists() or bool(stock_markdown(self.id))

    def read_raw(self) -> str:
        """Runtime text. Stock ids always come from the package — an old
        copy in ``PLUGINS_DIR`` is not a second source of truth."""
        stock = stock_markdown(self.id)
        if stock:
            return stock
        return self._raw

    @cached_property
    def _raw(self) -> str:
        if is_reserved_id(self.id):
            return ""                     # a vault namespace's name: no card loads from it
        try:
            return self.path.read_text(encoding="utf-8")
        except (FileNotFoundError, PermissionError, OSError):
            return ""
        except Exception:
            # Unexpected encoding or other I/O error — degrade gracefully
            return ""

    @cached_property
    def parsed(self) -> tuple[dict, str]:
        return parse_frontmatter(self.read_raw())

    def metadata(self) -> dict:
        """Parse frontmatter metadata. Uses YAML for plugins with actions:
        blocks (the simple parser can't handle nested dicts), falls back
        to the lightweight parser otherwise."""
        raw = self.read_raw()
        lines = raw.splitlines()
        if not lines or lines[0].strip() != "---":
            return {}
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is None:
            return {}
        fm_text = "\n".join(lines[1:end])
        # If there's an actions: block, use YAML for correct nested parsing.
        if "\nactions:" in fm_text or fm_text.startswith("actions:"):
            try:
                from xlii.plugin_manifest import load_frontmatter_yaml
                meta = load_frontmatter_yaml(fm_text)
                return meta if isinstance(meta, dict) else {}
            except Exception:
                # YAML parse failure — fall back to lightweight frontmatter parser
                pass
        return self.parsed[0]

    def manifest(self):
        """Structured action manifest, or None if this file is not a plugin."""
        from xlii.plugin_manifest import parse_manifest
        return parse_manifest(self.read_raw())

    def body(self) -> str:
        return self.parsed[1]

    def name(self) -> str:
        return self.metadata().get("name") or self.id

    def description(self) -> str:
        return self.metadata().get("description") or ""

    def categories(self) -> list[str]:
        v = self.metadata().get("categories") or []
        return v if isinstance(v, list) else [str(v)]

    def risk(self) -> str:
        """Derived display label from effect/trust. Not a frontmatter field."""
        from xlii.plugin_manifest import (
            EFFECT_DESTRUCTIVE,
            EFFECT_EXTERNAL_WRITE,
            EFFECT_LOCAL_SYSTEM,
            TRUST_ALWAYS_CONFIRM,
        )

        effect, trust = self.effect_trust()
        if effect in (EFFECT_LOCAL_SYSTEM, EFFECT_DESTRUCTIVE) or trust == TRUST_ALWAYS_CONFIRM:
            return RISK_HIGH
        if effect == EFFECT_EXTERNAL_WRITE:
            return RISK_MEDIUM
        return RISK_LOW

    def effect_trust(self) -> tuple[str, str]:
        """Resolved (effect, trust) badges. No manifest → fail closed."""
        from xlii.plugin_manifest import (
            EFFECT_DESTRUCTIVE,
            TRUST_ALWAYS_CONFIRM,
        )

        m = self.manifest()
        if m is not None:
            return m.effect, m.trust
        return EFFECT_DESTRUCTIVE, TRUST_ALWAYS_CONFIRM

    def is_high_risk(self) -> bool:
        """Does auto-attaching/subscribing this plugin require elevation? Mirrors
        role.plugin_needs_elevation but keyed on the loaded Plugin (no re-read)."""
        from xlii.plugin_manifest import effect_trust_is_high_risk

        return effect_trust_is_high_risk(*self.effect_trust())

    def auth_env_vars(self) -> list[str]:
        v = self.metadata().get("auth_env_vars") or []
        return v if isinstance(v, list) else [str(v)]

    def auth_vault(self) -> str:
        """The vault namespace this card's ``auth_env_vars`` are looked for in:
        its own id, unless its ``auth_vault:`` names a shared slot another door
        fills (gemini-sandbox's ``GEMINI_API_KEY`` is the gigwork gemini
        preset's, in ``gig``) — only a namespace on
        ``key_slots.SHARED_KEY_NS``. Presence checks read it; the env a card
        is played with never does (a card cannot pull another door's key)."""
        from xlii.key_slots import SHARED_KEY_NS

        raw = str(self.metadata().get("auth_vault") or "").strip()
        if raw not in SHARED_KEY_NS or not stock_markdown(self.id):
            return self.id                # a user card's keys are its own namespace's, always
        if not set(self.auth_env_vars() or []) <= shared_key_names():
            return self.id
        return raw

    def size_bytes(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0


def shared_key_names() -> frozenset:
    """The key names a shared ``gig`` slot holds: each gig preset's
    ``api_key_env`` (``chat_backend.GIG_PRESETS``) — the only names a stock
    card's ``auth_vault: gig`` may cover."""
    try:
        from xlii.chat_backend import GIG_PRESETS

        return frozenset(str(v.get("api_key_env") or "") for v in GIG_PRESETS.values() if v.get("api_key_env"))
    except Exception:  # noqa: BLE001
        return frozenset()


def list_plugins() -> list[Plugin]:
    """All installed plugins (the global catalog), sorted by id. A file under
    a reserved id (``gig.md``) is no card and is not listed (the lint names it)."""
    if not PLUGINS_DIR.exists():
        return []
    return [Plugin(id=p.stem) for p in sorted(PLUGINS_DIR.glob("*.md")) if not is_reserved_id(p.stem)]


def create_plugin(plugin_id: str, *, content: Optional[str] = None) -> Plugin:
    if not is_valid_id(plugin_id):
        raise ValueError(
            f"invalid plugin id: {plugin_id!r}. Use letters, digits, _ . - only "
            "(start with letter/digit; max 64 chars)."
        )
    p = Plugin(id=plugin_id)
    if p.exists():
        raise FileExistsError(f"plugin {plugin_id!r} already exists at {p.path}")
    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    text = content if content is not None else DEFAULT_PLUGIN_TEMPLATE.replace(
        "<fill-in>", plugin_id
    )
    p.path.write_text(text)
    return p


def delete_plugin(plugin_id: str) -> bool:
    p = Plugin(id=plugin_id)
    if not p.exists():
        return False
    p.path.unlink()
    return True


def open_in_editor(path: Path) -> int:
    from xlii.editor import open_for_edit

    return open_for_edit(path)


# --------------------------------------------------------------------------- #
#  Stock plugin pack — opt-in seed catalog shipped with the package
# --------------------------------------------------------------------------- #

_STOCK_TEXT: dict[str, str] | None = None


def stock_markdown(plugin_id: str, *, fresh: bool = False) -> str | None:
    """Bundled stock text for *plugin_id*, or None if it is not a stock plugin.

    Pass ``fresh=True`` to re-read the package resource directly instead of
    returning the process-lifetime cache (used by the daemon when checking
    enrolled pool sources so an in-place stock card update does not leave the
    running daemon stuck on the pre-update copy).
    """
    global _STOCK_TEXT
    if fresh:
        if not is_valid_id(plugin_id):
            return None
        from importlib.resources import files

        entry = files("xlii.stock_plugins").joinpath(f"{plugin_id}.md")
        try:
            text = entry.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError):
            if _STOCK_TEXT is not None:
                _STOCK_TEXT.pop(plugin_id, None)
            return None
        if _STOCK_TEXT is not None:
            _STOCK_TEXT[plugin_id] = text
        return text
    if _STOCK_TEXT is None:
        _STOCK_TEXT = {pid: text for pid, text in list_stock_plugins()}
    return _STOCK_TEXT.get(plugin_id)


def list_stock_plugins() -> list[tuple[str, str]]:
    """Return [(plugin_id, markdown_content)] for every stock plugin shipped
    in xli/stock_plugins/. Sorted by id for deterministic install order.

    Read via importlib.resources so this works the same in editable installs
    and in wheel installs (the .md files are declared as package data in
    pyproject.toml).
    """
    from importlib.resources import files
    out: list[tuple[str, str]] = []
    pkg = files("xlii.stock_plugins")
    for entry in sorted(pkg.iterdir(), key=lambda p: p.name):
        if entry.name.endswith(".md"):
            out.append((entry.name[:-3], entry.read_text()))
    return out


def stock_cards_not_installed() -> list[str]:
    """Stock card ids with no file in PLUGINS_DIR — shipped by an update and
    not yet in the owner's list (``xlii plugin --install-stock`` adds them,
    never over a card the owner has)."""
    if not PLUGINS_DIR.is_dir():
        return [pid for pid, _ in list_stock_plugins()]
    return sorted(pid for pid, _ in list_stock_plugins() if not (PLUGINS_DIR / f"{pid}.md").exists())


def install_stock_cards(ids: list[str]) -> list[str]:
    """Copy the stock cards named in *ids* into PLUGINS_DIR — only those with
    no file there: a card the owner has (edited or not) is never written over,
    and an id that is not a stock card is skipped. Returns the ids written, in
    the order given (``/seat restock``: a seat's loadout, 2026-10-18)."""
    stock = dict(list_stock_plugins())
    wanted = [pid for pid in dict.fromkeys(str(i).strip() for i in ids) if pid in stock]
    if not wanted:
        return []
    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for pid in wanted:
        dest = PLUGINS_DIR / f"{pid}.md"
        if dest.exists():
            continue
        dest.write_text(stock[pid])
        written.append(pid)
    return written


def install_stock_plugins(*, force: bool = False) -> tuple[list[str], list[str]]:
    """Copy stock plugins into PLUGINS_DIR. Returns (installed, skipped).

    `force=False` (default) preserves any plugin the user has already edited
    — only missing plugin ids get written. `force=True` overwrites unconditionally
    (intended for upgrading the seed pack after the user has installed an old version).
    """
    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    installed: list[str] = []
    skipped: list[str] = []
    for pid, content in list_stock_plugins():
        dest = PLUGINS_DIR / f"{pid}.md"
        if dest.exists() and not force:
            skipped.append(pid)
            continue
        dest.write_text(content)
        installed.append(pid)
    return (installed, skipped)


# --------------------------------------------------------------------------- #
#  Subscription file (per-project)
# --------------------------------------------------------------------------- #

def load_subscriptions(xli_dir: Path) -> list[str]:
    """Read subscribed plugin IDs from `<xli_dir>/plugins.txt`.
    One id per line; '#' starts a comment. Whitespace stripped.
    Returns [] if the file doesn't exist.
    """
    f = xli_dir / SUBSCRIPTION_FILENAME
    if not f.exists():
        return []
    out: list[str] = []
    seen: set[str] = set()
    try:
        for raw in f.read_text().splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or line in seen:
                continue
            if not is_valid_id(line):
                continue
            seen.add(line)
            out.append(line)
    except OSError:
        return []
    return out


def load_subscriptions_for(*xli_dirs: "Path | str | None") -> list[str]:
    """Union of ``plugins.txt`` files, first-seen order. Skips None / missing."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in xli_dirs:
        if raw is None:
            continue
        for pid in load_subscriptions(Path(raw)):
            if pid not in seen:
                seen.add(pid)
                out.append(pid)
    return out


def live_subscriptions(project: Any, session: Any = None) -> list[str]:
    """What the agent may actually call this turn.

    The pane writes the **desk** folder's ``plugins.txt``. Talk / ``/mojo``
    run on the persona's own project (memory island) — without this union
    the dots lie. Extra dirs ride ``session.plugin_xli_dirs``.

    ``session.extra_subscriptions`` is a direct id list unioned on top of the
    file-based subscriptions — the seam for subscriptions that don't live in a
    ``plugins.txt``: a persona loadout's ``plugins:`` (a seat driving jev needs
    its loadout plugins subscribed even though the fresh house session has no
    plugins.txt).
    """
    dirs: list[Any] = [getattr(project, "xli_dir", None)]
    extra = getattr(session, "plugin_xli_dirs", None) or ()
    dirs.extend(extra)
    subs = load_subscriptions_for(*dirs)
    direct = getattr(session, "extra_subscriptions", None) or ()
    for pid in direct:
        pid = str(pid).strip()
        if pid and pid not in subs:
            subs.append(pid)
    return subs


def save_subscriptions(xli_dir: Path, plugin_ids: list[str]) -> Path:
    """Persist subscribed plugin IDs. Returns the file path."""
    from xlii.seat_caps import is_market_card, is_traffic_card

    # porter guard 1 & market seat scope (#63): traffic and market connector cards are
    # never subscribed on a desk — only their owning seat's loadout holds them
    plugin_ids = [pid for pid in plugin_ids if not is_traffic_card(pid) and not is_market_card(pid)]
    xli_dir.mkdir(parents=True, exist_ok=True)
    f = xli_dir / SUBSCRIPTION_FILENAME
    header = (
        "# xlii plugin subscriptions for this project — one plugin id per line.\n"
        "# Manage with `/plugin subscribe <id>` / `/plugin unsubscribe <id>` from any REPL.\n\n"
    )
    body = "\n".join(plugin_ids) + ("\n" if plugin_ids else "")
    f.write_text(header + body)
    return f


def add_subscription(xli_dir: Path, plugin_id: str) -> bool:
    """Add `plugin_id` to subscriptions if not already there. Returns True
    if added, False if already subscribed."""
    from xlii.seat_caps import is_market_card, is_traffic_card

    current = load_subscriptions(xli_dir)
    if plugin_id in current or is_traffic_card(plugin_id) or is_market_card(plugin_id):
        return False                  # traffic/market cards belong to their owning seat, never a desk
    current.append(plugin_id)
    save_subscriptions(xli_dir, current)
    return True


def remove_subscription(xli_dir: Path, plugin_id: str) -> bool:
    """Remove `plugin_id` from subscriptions. Returns True if removed,
    False if it wasn't subscribed."""
    current = load_subscriptions(xli_dir)
    if plugin_id not in current:
        return False
    current = [p for p in current if p != plugin_id]
    save_subscriptions(xli_dir, current)
    return True


def subscribed_plugins(xli_dir: Path) -> list[Plugin]:
    """Resolve subscribed plugin IDs to Plugin objects; silently skip ones
    that no longer exist on disk (orphan subscription)."""
    out = []
    for pid in load_subscriptions(xli_dir):
        p = Plugin(id=pid)
        if p.exists():
            out.append(p)
    return out


def can_subscribe(state: Any, p: Plugin) -> tuple[bool, Optional[str]]:
    """Whether a UI may *subscribe* plugin ``p`` in this session.

    High-risk plugins (local-system / destructive / always-confirm) need an
    elevated session (``/admin unlock``) — click/menu surfaces must not be the
    easiest way past the same gate ``role.gate_loadout_plugins`` enforces for
    auto-attach. Returns ``(allowed, refusal_reason)``; unsubscribe is always
    allowed and skips this.
    """
    from xlii.seat_caps import is_market_card, is_traffic_card

    if is_traffic_card(p.id):
        return False, (f"{p.id} is a traffic card — only the traffic seat (porter) holds it, in its loadout; "
                       "never a desk's subscription (/play it yourself, or ask porter)")
    if is_market_card(p.id):
        return False, (f"{p.id} is a market connector — only the market seat holds it, in its loadout; "
                       "never a desk's subscription (ask the market seat)")
    if p.is_high_risk() and not getattr(state, "elevated", False):
        from xlii.admin_lock import note_refusal

        note_refusal(state)   # the admin badge pulses
        effect, trust = p.effect_trust()
        return False, f"{p.id} is high-risk ({effect} · {trust}) — /admin unlock to subscribe"
    return True, None


def toggle_subscription(state: Any, pid: str) -> tuple[str, str]:
    """Toggle ``pid``'s project subscription, honouring the high-risk gate on the
    subscribe direction. Returns ``(outcome, message)`` where outcome is one of
    ``subscribed`` / ``unsubscribed`` / ``gated`` / ``no-project`` — so a caller
    (face, TUI panel, or test) can react without re-deriving the decision.
    """
    project = getattr(state, "project", None)
    xli = getattr(project, "xli_dir", None) if project is not None else None
    if xli is None:
        return "no-project", "no project to subscribe into"
    if pid in set(load_subscriptions(xli)):
        remove_subscription(xli, pid)
        return "unsubscribed", f"unsubscribed {pid}"
    p = Plugin(id=pid)
    allowed, reason = can_subscribe(state, p)
    if not allowed:
        return "gated", reason or f"{pid} is gated"
    add_subscription(xli, pid)
    return "subscribed", f"subscribed {pid}"


@dataclass
class SubscriptionBatch:
    """What one :func:`apply_subscriptions` call did, id by id."""
    subscribed: list[str]
    unsubscribed: list[str]
    held: list[tuple[str, str]]     # (id, "high-risk" | "traffic") — refused by can_subscribe
    missing: list[str]              # asked for, but no such card on this box
    no_project: bool = False


_HELD_WHY = {
    "high-risk": "high-risk — /admin unlock",
    "traffic": "traffic card — the traffic seat's loadout only",
    "market": "market card — the market seat's loadout only",
}


def apply_subscriptions(state: Any, subscribe: Any = (), unsubscribe: Any = ()) -> SubscriptionBatch:
    """Subscribe and unsubscribe several cards in one call — the Plugins
    form's Apply (owner 2026-10-18: "subscibe to multiple plugins at once").

    The single path for a batch: each id goes through the same functions a
    one-card toggle uses (``can_subscribe`` → ``add_subscription``,
    ``remove_subscription``), so the high-risk and traffic-card gates hold for
    every id. A refused card is named in ``held`` and stays unsubscribed. An
    id in both lists is left alone; an id already in the asked-for state is
    not counted."""
    from xlii.seat_caps import is_market_card, is_traffic_card

    def _ids(raw: Any) -> list[str]:
        out: list[str] = []
        for pid in raw or ():
            pid = str(pid or "").strip()
            if pid and pid not in out:
                out.append(pid)
        return out

    sub, unsub = _ids(subscribe), _ids(unsubscribe)
    both = set(sub) & set(unsub)
    sub = [p for p in sub if p not in both]
    unsub = [p for p in unsub if p not in both]
    batch = SubscriptionBatch(subscribed=[], unsubscribed=[], held=[], missing=[])
    project = getattr(state, "project", None)
    xli = getattr(project, "xli_dir", None) if project is not None else None
    if xli is None:
        batch.no_project = bool(sub or unsub)
        return batch
    for pid in unsub:
        if remove_subscription(xli, pid):        # unsubscribe is never gated
            batch.unsubscribed.append(pid)
    current = set(load_subscriptions(xli))
    for pid in sub:
        if pid in current:
            continue
        p = Plugin(id=pid) if is_valid_id(pid) else None
        if p is None or not p.exists():
            batch.missing.append(pid)
            continue
        allowed, _reason = can_subscribe(state, p)
        if not allowed:
            why_tag = "traffic" if is_traffic_card(pid) else ("market" if is_market_card(pid) else "high-risk")
            batch.held.append((pid, why_tag))
            continue
        if add_subscription(xli, pid):
            batch.subscribed.append(pid)
    return batch


def subscription_batch_line(batch: SubscriptionBatch) -> str:
    """The one line Apply answers with, e.g.
    ``subscribed 3: a, b, c · unsubscribed 1: d · held 1 (high-risk — /admin unlock): e``."""
    if batch.no_project:
        return "no project to subscribe into"
    parts: list[str] = []
    if batch.subscribed:
        parts.append(f"subscribed {len(batch.subscribed)}: {', '.join(batch.subscribed)}")
    if batch.unsubscribed:
        parts.append(f"unsubscribed {len(batch.unsubscribed)}: {', '.join(batch.unsubscribed)}")
    for kind, why in _HELD_WHY.items():
        ids = [pid for pid, k in batch.held if k == kind]
        if ids:
            parts.append(f"held {len(ids)} ({why}): {', '.join(ids)}")
    if batch.missing:
        parts.append(f"not installed {len(batch.missing)}: {', '.join(batch.missing)}")
    return " · ".join(parts) or "no change"


# --------------------------------------------------------------------------- #
#  Lint (validation policy over the stock pack + installed catalog)
# --------------------------------------------------------------------------- #

@dataclass
class LintFinding:
    """One plugin's lint result; ``problems`` empty means the plugin passes."""
    plugin_id: str
    origin: str            # "stock" or "installed"
    problems: list[str]


_PROBE_MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")     # probe: {module: PIL} — one top-level import name
_PROBE_BINARY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")   # a program name on PATH, never a path
_PROBE_BINARIES_MAX = 6
_ACCEPT_EXT = re.compile(r"^\.[a-z0-9]{1,8}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


# Param names that are a file an action writes (kind: dest required).
_OUTPUT_PARAM = re.compile(r"^(output|out|dest|destination|save_as)$|_(output|dest)$")


_INSTRUMENT_ACTION_FIELDS = ("argv", "send", "save", "detach", "plan", "timeout", "stdin")


def _lint_action_flags(a: dict, aid: Any, *, kind: str, card_risk: str, dests: list[str]) -> list[str]:
    """An instrument action's own flags: ``detach`` (open a program, never
    waited on), ``plan`` (this action is proposed, not run), ``timeout`` (the
    door's wait for it, in seconds), and a param's ``accept`` (the suffixes a
    file it opens may have). The door reads the same fields
    (``PluginManifest.needs_plan``, ``instrument_run``), so a card the lint
    passes plays the way it reads."""
    from xlii.plugin_manifest import ACTION_TIMEOUT_MAX

    out: list[str] = []
    for flag in ("detach", "plan"):
        if a.get(flag) is not None and not isinstance(a.get(flag), bool):
            out.append(f"action {aid!r}: {flag} is true or false, got {a.get(flag)!r}")
    a_risk = str(a.get("risk") or card_risk or "").strip().lower()
    if a.get("detach") is True:
        if kind != "argv":
            out.append(f"action {aid!r}: detach opens a program from an argv line — argv transports only")
        if dests:
            out.append(f"action {aid!r}: detach never waits for the program, so nothing checks a file it "
                       f"writes — no dest ({', '.join(dests)}) beside detach")
    if a.get("plan") is True and a_risk == "observe":
        out.append(f"action {aid!r}: plan on an observe action — a look never needs the owner's approve")
    t = a.get("timeout")
    if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 < t <= ACTION_TIMEOUT_MAX):
        out.append(f"action {aid!r}: timeout is seconds, above 0 and at most {ACTION_TIMEOUT_MAX:.0f}, got {t!r}")
    if t is not None and a.get("detach") is True:
        out.append(f"action {aid!r}: timeout beside detach — a detached program is never waited on")
    params = a.get("params") if isinstance(a.get("params"), dict) else {}
    argv = [str(x) for x in a.get("argv")] if isinstance(a.get("argv"), list) else []
    shipped = len(argv) >= 3 and argv[0] == "${XLII_PYTHON}" and argv[1] == "-m" \
        and argv[2].startswith("xlii.instrument_scripts.")
    for pname, pspec in params.items():
        if not isinstance(pspec, dict) or pspec.get("data") is None:
            continue
        # a stranger's words as data (grok-film G3): only a shipped script parses them
        if not isinstance(pspec.get("data"), bool):
            out.append(f"action {aid!r} param {pname!r}: data is true or false, got {pspec.get('data')!r}")
        elif pspec.get("data") is True and (pspec.get("kind") or not shipped):
            out.append(f"action {aid!r} param {pname!r}: data is for a param with no kind, on a shipped "
                       "script's action (${XLII_PYTHON} -m xlii.instrument_scripts.…)")
        elif pspec.get("data") is True and a.get("plan") is True:
            out.append(f"action {aid!r} param {pname!r}: data on a plan action — the owner reads every "
                       "value of his own line")
    yaml_data = {n for n, sp in params.items() if isinstance(sp, dict) and sp.get("data") is True}
    if shipped:
        from types import SimpleNamespace

        from xlii.instrument_run import script_data_params

        script = set(script_data_params(SimpleNamespace(argv=argv, id=aid)))
        if yaml_data != script:
            out.append(f"action {aid!r}: the card's data params ({', '.join(sorted(yaml_data)) or 'none'}) are "
                       f"not its script's DATA_PARAMS ({', '.join(sorted(script)) or 'none'}) — the script "
                       "that parses a stranger's words is the one that says which")
    feed = a.get("stdin")
    if feed is not None:
        if not isinstance(feed, str) or feed not in params:
            out.append(f"action {aid!r}: stdin names one of its params, got {feed!r}")
        elif kind != "argv" or a.get("detach") is True:
            out.append(f"action {aid!r}: stdin feeds an argv program it waits for — argv transports only, no detach")
        elif any("${" + feed + "}" in str(x) for x in argv):
            out.append(f"action {aid!r}: stdin param {feed!r} also in its argv — it reaches the program once, "
                       "on stdin")
    for pname, pspec in params.items():
        if not isinstance(pspec, dict) or pspec.get("accept") is None:
            continue
        acc = pspec.get("accept")
        if str(pspec.get("kind") or "") not in ("file", "path"):
            out.append(f"action {aid!r} param {pname!r}: accept is for a kind: file or path param")
        elif not isinstance(acc, list) or not acc or not all(isinstance(x, str) and _ACCEPT_EXT.match(x) for x in acc):
            out.append(f"action {aid!r} param {pname!r}: accept is a list of suffixes (.rpp, .wav)")
    return out


# A mail card never sends (google-ecosphere G3): Google's gmail.compose grant
# can send, so the wall is the card's — no send action, and its shipped script
# names no send endpoint. Read from code, not prose: string literals that are
# not docstrings.
_SEND_ACTION = re.compile(r"(?:^|[-_.])send(?:$|[-_.])", re.IGNORECASE)
_SEND_ENDPOINT = re.compile(r"(?:^|[/:])send(?:$|[/?#\s])|(?:messages|drafts)\s*[./]\s*send\b", re.IGNORECASE)


def _script_send_literals(module: str) -> list[str]:
    """The string literals in a shipped script's source (docstrings aside)
    that name a send endpoint — ``…/send``, ``…:send``, ``drafts.send``."""
    import ast
    import importlib.util

    try:
        spec = importlib.util.find_spec(module)
        origin = getattr(spec, "origin", None) if spec is not None else None
        tree = ast.parse(Path(str(origin)).read_text(encoding="utf-8")) if origin else None
    except (ImportError, ValueError, OSError, SyntaxError):
        return []
    if tree is None:
        return []
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
                docs.add(id(first.value))
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs
                and _SEND_ENDPOINT.search(node.value)):
            out.append(node.value[:60])
    return out


def _lint_mail_no_send(meta: dict, *, stock: bool = True) -> list[str]:
    """A shipped card in the ``mail`` category has no send action, and the
    script its actions run names no send endpoint."""
    cats = meta.get("categories") if isinstance(meta.get("categories"), list) else []
    if not stock or "mail" not in [str(c).strip().lower() for c in cats]:
        return []
    out: list[str] = []
    modules: list[str] = []
    for a in (meta.get("actions") if isinstance(meta.get("actions"), list) else []):
        if not isinstance(a, dict):
            continue
        if _SEND_ACTION.search(str(a.get("id") or "")):
            out.append(f"action {a.get('id')!r}: a mail card never sends — no send action (draft it; the owner sends)")
        argv = [str(x) for x in a.get("argv")] if isinstance(a.get("argv"), list) else []
        if len(argv) >= 3 and argv[1] == "-m" and argv[2].startswith("xlii.instrument_scripts.") and argv[2] not in modules:
            modules.append(argv[2])
    for module in modules:
        for lit in _script_send_literals(module):
            out.append(f"{module} names a send endpoint ({lit!r}) — a mail card's script never sends")
    return out


# The shipped scripts that read a Google grant from the vault themselves (G3
# review L1): only their own stock cards run them. A card of the owner's own
# naming one would play the owner's Gmail, Drive or Calendar grant outside the
# card the grant was given to.
GOOGLE_SCRIPTS = frozenset({"xlii.instrument_scripts.gdrive", "xlii.instrument_scripts.gmail",
                            "xlii.instrument_scripts.gcal"})
# The x card's script reads the owner's X sign-in from the vault itself
# (proposals/x-signin.md): only the stock x card runs it.
X_SCRIPTS = frozenset({"xlii.instrument_scripts.x_account"})
# The stack script reads the house's keys (AWS, …) from the vault itself and
# takes its door (read · change) on argv (proposals/stack.md S1): a card of
# anyone else's naming it could open the change door without the owner's /play.
STACK_SCRIPTS = frozenset({"xlii.instrument_scripts.stack"})


def _lint_google_scripts(meta: dict, *, stock: bool = True) -> list[str]:
    if stock:
        return []
    out: list[str] = []
    for a in (meta.get("actions") if isinstance(meta.get("actions"), list) else []):
        argv = [str(x).strip() for x in a.get("argv")] if isinstance(a, dict) and isinstance(a.get("argv"), list) else []
        named = sorted({x for x in argv if x in GOOGLE_SCRIPTS})
        if named:
            out.append(f"action {a.get('id')!r}: {', '.join(named)} reads a Google grant — only its own stock "
                       "card runs it")
        xs = sorted({x for x in argv if x in X_SCRIPTS})
        if xs:
            out.append(f"action {a.get('id')!r}: {', '.join(xs)} reads the owner's X sign-in — only the stock "
                       "x card runs it")
        stack = sorted({x for x in argv if x in STACK_SCRIPTS})
        if stack:
            out.append(f"action {a.get('id')!r}: {', '.join(stack)} reads the house's stack keys — only its own "
                       "stock cards run it")
    return out


def _lint_auth_vault(meta: dict, *, stock: bool = True) -> list[str]:
    """``auth_vault:`` names a shared key slot (``key_slots.SHARED_KEY_NS``)
    the card's ``auth_env_vars`` live in — a shipped card only, and only for
    the key names a gig preset declares — and a ``store:`` param of the card
    that stores one of them stores it there."""
    from xlii.key_slots import SHARED_KEY_NS

    raw = meta.get("auth_vault")
    if raw is None:
        return []
    if not stock:
        return ["auth_vault is for a shipped card only — a card you write keeps its keys in its own slot"]
    ns = str(raw).strip()
    if ns not in SHARED_KEY_NS:
        return [f"auth_vault names a shared key slot ({', '.join(sorted(SHARED_KEY_NS))}), got {raw!r}"]
    declared = {str(e) for e in (meta.get("auth_env_vars") or []) if e} if isinstance(meta.get("auth_env_vars"), list) else set()
    stray = sorted(declared - shared_key_names())
    if stray:
        return [f"auth_vault {ns} holds only the gig presets' keys; {', '.join(stray)} is none of them"]
    envs = {str(e) for e in (meta.get("auth_env_vars") or []) if e} if isinstance(meta.get("auth_env_vars"), list) else set()
    if not envs:
        return ["auth_vault without auth_env_vars — it says where the card's keys live"]
    out: list[str] = []
    for a in (meta.get("actions") if isinstance(meta.get("actions"), list) else []):
        params = a.get("params") if isinstance(a, dict) and isinstance(a.get("params"), dict) else {}
        for pname, spec in params.items():
            store = spec.get("store") if isinstance(spec, dict) else None
            if store is None or store is False:
                continue
            target = pname if store is True else str(store).strip()
            env = target.partition(".")[2] if "." in target else target
            if env in envs and target != f"{ns}.{env}":
                out.append(f"action {a.get('id')!r} param {pname!r}: stores {env} as {target!r}; "
                           f"auth_vault says {ns}.{env}")
    return out


_FREECAD_VERBS = {"version", "look", "export", "box"}
_FREECAD_WHOLE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_FREECAD_BANNED = {"code", "exec", "execute", "script", "eval"}
# The other launch, whole tokens: no flag, so the line cannot add --filesystem
# or --command and widen the Flatpak. The macro placeholder stays one element.
_FREECAD_FLATPAK = ["flatpak", "run", "org.freecad.FreeCAD", "${XLII_INSTRUMENT_MACRO}"]


def _lint_freecad_transport(transport: dict) -> list[str]:
    """The open window listens on loopback, on a fixed port, and launches
    the macro that ships with xlii — never a string of Python."""
    out: list[str] = []
    if str(transport.get("host") or "") != "127.0.0.1":
        out.append("protocol freecad listens on 127.0.0.1 only")
    port = str(transport.get("port") or "")
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        out.append("protocol freecad needs a fixed port")
    launch = transport.get("launch")
    if not isinstance(launch, list) or "${XLII_INSTRUMENT_MACRO}" not in [str(item) for item in launch]:
        out.append("protocol freecad launch runs the shipped macro (${XLII_INSTRUMENT_MACRO})")
    flatpak = transport.get("flatpak")
    if flatpak is not None and (
            not isinstance(flatpak, list) or [str(item) for item in flatpak] != _FREECAD_FLATPAK):
        out.append("protocol freecad flatpak launch is: flatpak, run, org.freecad.FreeCAD, "
                   "${XLII_INSTRUMENT_MACRO} — no flags, no other program")
    return out


def _lint_freecad_send(aid: Any, send: Any) -> list[str]:
    """A send is a JSON object. A placeholder is the whole value, so a
    caller's text cannot be spliced into the line."""
    if not isinstance(send, dict):
        return [f"action {aid!r}: freecad send is a JSON object of values, never a script"]
    out: list[str] = []
    if send.get("verb") not in _FREECAD_VERBS:
        out.append(f"action {aid!r}: freecad verb is version, look, export or box")
    banned = _FREECAD_BANNED & {str(key) for key in send}
    if banned:
        out.append(f"action {aid!r}: freecad send has no {', '.join(sorted(banned))} key")

    def walk(value: Any, where: str) -> None:
        if isinstance(value, str):
            if "${" in value and _FREECAD_WHOLE.match(value) is None:
                out.append(f"action {aid!r}: {where} must be a whole ${{name}} or a literal")
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{where}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{where}[{index}]")
        elif not isinstance(value, (int, float, bool)) and value is not None:
            out.append(f"action {aid!r}: {where} is not a JSON value")

    for key, value in send.items():
        if key == "verb":
            continue
        walk(value, str(key))
    return out


def _lint_style(meta: dict, m: Any) -> list[str]:
    """The style-specific half of the lint (proposals/instruments.md): an
    instrument card names how it is found (probe) and reached (transport),
    classes its risk, and never carries a URL; an api card never carries the
    instrument fields. Pure policy — strings only."""
    from xlii.plugin_manifest import (
        PARAM_KINDS,
        STYLE_INSTRUMENT,
        TRANSPORT_KINDS,
        VALID_INSTRUMENT_RISKS,
        VALID_STYLES,
    )

    def _param_kinds(a: dict) -> list[tuple[str, Any]]:
        params = a.get("params") if isinstance(a.get("params"), dict) else {}
        return [(pn, pv.get("kind")) for pn, pv in params.items()
                if isinstance(pv, dict) and pv.get("kind") is not None]

    out: list[str] = []
    for a in (meta.get("actions") if isinstance(meta.get("actions"), list) else []):
        if isinstance(a, dict) and a.get("untrusted_output") is not None and not isinstance(a.get("untrusted_output"), bool):
            out.append(f"action {a.get('id')!r}: untrusted_output is true or false, got {a.get('untrusted_output')!r}")
    style = str(meta.get("style") or "api").strip().lower()
    if style not in VALID_STYLES:
        out.append(f"invalid style: {meta.get('style')!r} (api | instrument)")
        return out
    raw_actions = meta.get("actions") if isinstance(meta.get("actions"), list) else []
    if style != STYLE_INSTRUMENT:
        for a in raw_actions:
            if isinstance(a, dict) and any(a.get(k) is not None for k in _INSTRUMENT_ACTION_FIELDS):
                out.append(f"action {a.get('id')!r}: argv/send/save are instrument fields — set style: instrument"
                           + ("" if any(a.get(k) is not None for k in ("argv", "send", "save"))
                              else " (so are detach, plan and timeout)"))
        for key in ("probe", "transport"):
            if meta.get(key) is not None:
                out.append(f"{key} is an instrument field — set style: instrument")
        for a in raw_actions:
            if isinstance(a, dict):
                for pn, _kind in _param_kinds(a):
                    out.append(f"action {a.get('id')!r} param {pn!r}: kind is an instrument field — set style: instrument")
        return out
    probe = meta.get("probe")
    if not isinstance(probe, dict) or not (probe.get("binary") or probe.get("desktop") or probe.get("module")):
        out.append("instrument needs probe: {binary: <name>}, {desktop: <id>} or {module: <import name>}")
    elif probe.get("module") is not None and not _PROBE_MODULE.match(str(probe.get("module")).strip()):
        # the shipped libraries (P4): find_spec on ONE top-level name — a dotted
        # name would import its parent to answer, and anything else is not a name
        out.append(f"probe.module must be one top-level import name (PIL, pypdf), got {probe.get('module')!r}")
    if isinstance(probe, dict) and probe.get("binary") is not None:
        # P4.1: one program name, or the names that bind the card in order (magick, convert)
        names = probe.get("binary")
        names = [names] if isinstance(names, str) else names
        if (not isinstance(names, list) or not names or len(names) > _PROBE_BINARIES_MAX
                or not all(isinstance(n, str) and _PROBE_BINARY.match(n.strip()) for n in names)):
            out.append(f"probe.binary is one program name or a list of up to {_PROBE_BINARIES_MAX} "
                       f"(magick, convert), got {probe.get('binary')!r}")
    if isinstance(probe, dict) and probe.get("desktop") is not None:
        # one desktop id, or several in binding order (freecad, then the Flatpak id)
        names = probe.get("desktop")
        names = [names] if isinstance(names, str) else names
        if (not isinstance(names, list) or not names or len(names) > _PROBE_BINARIES_MAX
                or not all(isinstance(n, str) and _PROBE_BINARY.match(n.strip()) for n in names)):
            out.append(f"probe.desktop is one id or a list of up to {_PROBE_BINARIES_MAX} "
                       f"(freecad, org.freecad.FreeCAD), got {probe.get('desktop')!r}")
    transport = meta.get("transport")
    kind = str(transport.get("kind") or "").strip().lower() if isinstance(transport, dict) else ""
    if kind not in TRANSPORT_KINDS:
        out.append("instrument needs transport.kind: " + " | ".join(sorted(TRANSPORT_KINDS)))
    if isinstance(transport, dict) and transport.get("via") is not None:
        via = transport.get("via")
        if kind != "argv":
            out.append("transport.via runs an absent tool name under another program — argv transports only")
        elif not isinstance(via, str) or not _PROBE_BINARY.match(via.strip()):
            out.append(f"transport.via is one program name (magick), got {via!r}")
    if isinstance(transport, dict):
        # P4.1: the door's knobs for a found program — what it reads, what a folder
        # expansion admits, the ceilings on its numbers, the resource limits in its env
        sniff = transport.get("sniff")
        if sniff is not None and str(sniff).strip().lower() not in ("raster", "pdf"):
            out.append(f"transport.sniff is raster | pdf, got {sniff!r}")
        accept = transport.get("accept")
        if accept is not None and (not isinstance(accept, list) or not accept
                                   or not all(isinstance(a, str) and _ACCEPT_EXT.match(a) for a in accept)):
            out.append("transport.accept is a list of suffixes (.png, .jpg)")
        limits = transport.get("limits")
        if limits is not None and (not isinstance(limits, dict)
                                   or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in limits.values())):
            out.append("transport.limits maps a number param to its ceiling (width: 16000)")
        env = transport.get("env")
        if env is not None and (not isinstance(env, dict)
                                or not all(isinstance(k, str) and _ENV_NAME.match(k) and isinstance(v, (str, int))
                                           for k, v in env.items())):
            out.append("transport.env maps UPPER_CASE names to values (MAGICK_LIMIT_PIXELS: 25000000)")
        if str(transport.get("protocol") or "").strip().lower() == "freecad":
            out.extend(_lint_freecad_transport(transport))
    risk = str(meta.get("risk") or "").strip().lower()
    if risk not in VALID_INSTRUMENT_RISKS:
        out.append("instrument needs risk: observe | act | capture")
    capture = risk == "capture" or any(
        isinstance(a, dict) and str(a.get("risk") or "").strip().lower() == "capture" for a in raw_actions
    )
    if capture and str(meta.get("trust") or "") != "always-confirm":
        out.append("a capture-class instrument (camera, microphone, screen, sends off-box) must be trust: always-confirm")
    for a in raw_actions:
        if not isinstance(a, dict):
            continue
        aid = a.get("id")
        if a.get("url"):
            out.append(f"action {aid!r}: an instrument action has no url (it is played, not fetched)")
        a_risk = str(a.get("risk") or "").strip().lower()
        if a_risk and a_risk not in VALID_INSTRUMENT_RISKS:
            out.append(f"action {aid!r}: invalid risk {a.get('risk')!r}")
        store_only = a.get("argv") is None and a.get("send") is None and a.get("save") is None and any(
            isinstance(spec, dict) and spec.get("store") for spec in (a.get("params") or {}).values())
        if kind == "argv" and not isinstance(a.get("argv"), list) and not store_only:
            out.append(f"action {aid!r}: transport argv needs argv: [..]")
        # a card's output is a NEW file — never over a source (owner, 2026-10-11:
        # "it never overwrites the orginal source file. its always a copy … ever.
        # period."). The ffmpeg card had named its output as a plain string and run
        # `-y`, so the door's new-file rule never applied and a source was overwritten.
        params = a.get("params") if isinstance(a.get("params"), dict) else {}
        dests = []
        for pname, pspec in params.items():
            pkind = str(pspec.get("kind") or "") if isinstance(pspec, dict) else ""
            if pkind == "dest":
                dests.append(pname)
            elif pkind != "number" and _OUTPUT_PARAM.search(str(pname)):
                out.append(f"action {aid!r}: {pname} names a file it writes — declare kind: dest "
                           "so the door makes it a NEW file, never over a source")
        argv_items = [str(x) for x in a.get("argv") or []] if isinstance(a.get("argv"), list) else []
        if dests and any(x in ("-y", "--yes") for x in argv_items):
            out.append(f"action {aid!r}: argv forces an overwrite (-y) beside a dest — "
                       "a card never overwrites; drop it (ffmpeg takes -n)")
        out.extend(_lint_action_flags(a, aid, kind=kind, card_risk=risk, dests=dests))
        save = a.get("save")
        if save is not None:
            if not isinstance(save, dict) or not save.get("property") or not save.get("to"):
                out.append(f"action {aid!r}: save needs property: <name> and to: <path template>")
            elif not str(save.get("to")).startswith("${XLII_DESK}/"):
                out.append(f"action {aid!r}: save.to must start with ${{XLII_DESK}}/ — a save lands on the desk, nowhere else")
            elif kind != "ipc-socket":
                out.append(f"action {aid!r}: save reads a property off an ipc-socket transport; {kind} has none")
            elif str(save.get("format") or "m3u").lower() not in ("m3u", "json", "text"):
                out.append(f"action {aid!r}: save.format is m3u | json | text")
        elif kind in ("ipc-socket", "tcp", "dbus", "actions") and a.get("send") is None:
            out.append(f"action {aid!r}: transport {kind} needs send: …")
        for pn, pkind in _param_kinds(a):
            if str(pkind).strip().lower() not in PARAM_KINDS:
                out.append(f"action {aid!r} param {pn!r}: invalid kind {pkind!r} (path | folder | file | dest | number)")
        # Script-Fu sends are Scheme code: a value outside a string literal
        # would be code. Every placeholder that is not a number sits in quotes
        # (the runner escapes it as a Scheme string).
        protocol = str(transport.get("protocol") or "").strip().lower() if isinstance(transport, dict) else ""
        if protocol == "script-fu" and isinstance(a.get("send"), str):
            numbers = {pn for pn, pkind in _param_kinds(a) if str(pkind).strip().lower() == "number"}
            import re as _re

            for m in _re.finditer(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", a["send"]):
                name = m.group(1)
                if name in numbers or name.startswith("XLII_"):
                    continue
                before = a["send"][m.start() - 1:m.start()]
                after = a["send"][m.end():m.end() + 1]
                if before != '"' or after != '"':
                    out.append(f"action {aid!r}: script-fu placeholder ${{{name}}} must be quoted "
                               "(\"${...}\") or declared kind: number")
        if protocol == "freecad":
            out.extend(_lint_freecad_send(aid, a.get("send")))
    return out


_ENV_NAME_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _lint_env_names(meta: dict) -> list[str]:
    """Every ``${NAME}`` a card's url, headers, consts or compose steps name
    is one of its own ``auth_env_vars`` (G2 review H1): plugin_call fills a
    declared name only and leaves any other literal — so an undeclared one is
    a card that does not work, or one reaching for another's key. The
    management key is never a card's."""
    from xlii.plugin_manifest import declared_auth_env_vars
    from xlii.vault import NEVER_INJECT

    declared = set(declared_auth_env_vars(meta))
    out = [f"auth_env_vars names {n} — a card never holds it" for n in sorted(declared & set(NEVER_INJECT))]

    def strings(v: Any) -> list[str]:
        if isinstance(v, str):
            return [v]
        if isinstance(v, dict):
            return [x for item in v.values() for x in strings(item)]
        if isinstance(v, list):
            return [x for item in v for x in strings(item)]
        return []

    for a in (meta.get("actions") if isinstance(meta.get("actions"), list) else []):
        if not isinstance(a, dict):
            continue
        params = a.get("params") if isinstance(a.get("params"), dict) else {}
        places = [("url", strings(a.get("url"))), ("headers", strings(a.get("headers"))),
                  ("consts", [x for sp in params.values() if isinstance(sp, dict) and "const" in sp
                              for x in strings(sp.get("const"))]),
                  ("compose", strings(a.get("compose")))]
        for where, texts in places:
            for name in sorted({n for t in texts for n in _ENV_NAME_REF.findall(t)} - declared):
                out.append(f"action {a.get('id')!r}: ${{{name}}} in its {where} is not in auth_env_vars — a card "
                           "fills only its own declared keys; any other stays literal")
    return out


def _lint_visible(meta: dict) -> list[str]:
    """``visible: true`` shows a stored value to the agent (plugin_get): it is
    for an address, never a key, and never another card's slot."""
    out: list[str] = []
    for a in (meta.get("actions") if isinstance(meta.get("actions"), list) else []):
        params = a.get("params") if isinstance(a, dict) and isinstance(a.get("params"), dict) else {}
        for pname, spec in params.items():
            if not isinstance(spec, dict) or "visible" not in spec:
                continue
            where = f"action {a.get('id')!r} param {pname!r}"
            store = spec.get("store")
            if spec.get("visible") is not True:
                out.append(f"{where}: visible is true or absent")
            elif spec.get("secret"):
                out.append(f"{where}: a secret is never visible to the agent")
            elif store is None or store is False:
                out.append(f"{where}: visible is for a stored value (store: true)")
            elif isinstance(store, str) and "." in store:
                out.append(f"{where}: visible is for a value in the card's own slot, not {store!r}")
    return out


def _lint_pool_source(meta: dict, manifest: Any) -> list[str]:
    """Validate optional ``pool_source:`` manifest block (speak-easy #53)."""
    raw = meta.get("pool_source")
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return ["pool_source must be a mapping"]
    out: list[str] = []
    action_id = str(raw.get("action") or "").strip()
    if not action_id:
        out.append("pool_source: missing action")
    elif manifest is not None and manifest.get_action(action_id) is None:
        out.append(f"pool_source: action {action_id!r} not found in actions")
    kind = str(raw.get("kind") or "").strip().lower()
    if not kind or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", kind):
        out.append(f"pool_source: invalid kind {raw.get('kind')!r}")
    cat = str(raw.get("category") or "general").strip().lower()
    if not cat or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", cat):
        out.append(f"pool_source: invalid category {raw.get('category')!r}")
    try:
        cadence = int(raw.get("cadence_s", 1800))
    except (ValueError, TypeError):
        out.append(f"pool_source: cadence_s must be an integer, got {raw.get('cadence_s')!r}")
        cadence = 1800
    else:
        if cadence < 300 or cadence > 86400:
            out.append(f"pool_source: cadence_s {cadence} out of range (300..86400)")
    if "ttl_s" in raw:
        try:
            ttl = int(raw.get("ttl_s"))
        except (ValueError, TypeError):
            out.append(f"pool_source: ttl_s must be an integer, got {raw.get('ttl_s')!r}")
        else:
            if ttl < cadence:
                out.append(f"pool_source: ttl_s ({ttl}) must be >= cadence_s ({cadence})")
    from xlii.vault import NEVER_INJECT

    raw_vault = raw.get("params_from_vault")
    if raw_vault is not None:
        if not isinstance(raw_vault, dict):
            out.append("pool_source: params_from_vault must be a mapping")
        else:
            for k, v in raw_vault.items():
                vs = str(v or "").strip()
                if not str(k or "").strip() or not vs:
                    out.append(f"pool_source: invalid params_from_vault entry {k!r}: {v!r}")
                elif vs in NEVER_INJECT:
                    out.append(f"pool_source: params_from_vault may not reference {vs}")
    place_key = str(raw.get("place_vault_key") or "").strip()
    if place_key and place_key in NEVER_INJECT:
        out.append(f"pool_source: place_vault_key may not reference {place_key}")
    return out


def lint_plugins() -> list[LintFinding]:
    """Validate every installed plugin + the bundled stock pack.

    Checks: frontmatter parses, id matches filename, effect/trust valid,
    description present, actions parse to at least one action. Pure policy —
    returns typed findings and prints nothing; `xlii plugin --lint` renders
    them and exits 1 on any failure (wired into CI over the stock pack).
    """
    from xlii.plugin_manifest import parse_manifest

    findings: list[LintFinding] = []

    def check(pid: str, raw: str, origin: str) -> None:
        problems: list[str] = []
        meta: dict = {}
        lines = raw.splitlines()
        if lines and lines[0].strip() == "---":
            try:
                import yaml
                end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
                meta = yaml.safe_load("\n".join(lines[1:end])) or {}
            except Exception as e:
                problems.append(f"frontmatter does not parse: {e}")
        else:
            problems.append("missing frontmatter (--- block)")

        if meta:
            from xlii.plugin_manifest import VALID_EFFECTS, VALID_TRUSTS

            declared = meta.get("id")
            if declared != pid:
                problems.append(f"id {declared!r} != filename {pid!r}")
            if not meta.get("description"):
                problems.append("missing description")
            effect = meta.get("effect")
            trust = meta.get("trust")
            if effect not in VALID_EFFECTS:
                problems.append(f"invalid effect: {effect!r}")
            if trust not in VALID_TRUSTS:
                problems.append(f"invalid trust: {trust!r}")
            problems.extend(_lint_auth_vault(meta, stock=bool(stock_markdown(pid))))
            label = meta.get("untrusted_label")
            if label is not None and (not isinstance(label, str) or not label.strip() or len(label) > 80
                                      or any(not c.isprintable() for c in label)):
                problems.append("untrusted_label is one plain line of at most 80 characters (the fence's name "
                                "for the card's strangers' words)")
            m = parse_manifest(raw)
            if m is None or not m.actions:
                problems.append("missing actions (not a plugin)")
            problems.extend(_lint_style(meta, m))
            if str(meta.get("style") or "api").strip().lower() != "instrument":
                problems.extend(_lint_env_names(meta))
            problems.extend(_lint_visible(meta))
            problems.extend(_lint_pool_source(meta, m))
            problems.extend(_lint_mail_no_send(meta, stock=bool(stock_markdown(pid))))
            problems.extend(_lint_google_scripts(meta, stock=bool(stock_markdown(pid))))

        findings.append(LintFinding(plugin_id=pid, origin=origin, problems=problems))

    for pid, content in list_stock_plugins():
        check(pid, content, "stock")
    for p in list_plugins():
        try:
            check(p.id, p.read_raw(), "installed")
        except OSError as e:
            findings.append(LintFinding(
                plugin_id=p.id, origin="installed", problems=[f"unreadable: {e}"]))
    if PLUGINS_DIR.exists():
        for path in sorted(PLUGINS_DIR.glob("*.md")):
            if is_reserved_id(path.stem):
                findings.append(LintFinding(plugin_id=path.stem, origin="installed", problems=[
                    f"{path.stem!r} is a reserved id (a vault namespace, not a card) — it is never loaded; "
                    "rename the file"]))

    return findings


# --------------------------------------------------------------------------- #
#  Search (the core of /get and plugin_search)
# --------------------------------------------------------------------------- #

# Marker the agent sees in `plugin_search` results when nothing matches.
# Hard-coded so the model can be system-prompted to recognize and report it
# rather than fabricate plugin output.
NO_PLUGIN_MATCH_MARKER = "NO_PLUGIN_MATCH"


_STOPWORDS = {
    "a", "an", "and", "or", "but", "the", "to", "of", "in", "on", "at",
    "for", "from", "with", "by", "is", "are", "was", "were", "be", "been",
    "i", "me", "my", "you", "your", "we", "our", "this", "that", "these",
    "those", "it", "its", "do", "does", "did", "have", "has", "had",
    "get", "find", "send", "post", "show", "tell", "give", "make",
    "what", "where", "when", "who", "how", "why",
}


def _mash(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _edit_distance(a: str, b: str, cap: int = 2) -> int:
    """Levenshtein, aborted past *cap*. Returns cap+1 when over."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        row_min = i
        for j, cb in enumerate(b, 1):
            ins = cur[j - 1] + 1
            delete = prev[j] + 1
            sub = prev[j - 1] + (0 if ca == cb else 1)
            v = min(ins, delete, sub)
            cur.append(v)
            if v < row_min:
                row_min = v
        if row_min > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def _typo_hit(tok: str, target: str) -> bool:
    """True when *tok* is a near-miss of a compact identifier (*target*).

    Short words stay exact-only — 'get' must not match 'gdelt'. One edit is
    enough for 5–7 letters; two edits for longer ids (hackernews / haclernews).
    """
    n = _mash(tok)
    t = _mash(target)
    if not n or not t or len(n) < 5 or len(t) < 5:
        return False
    cap = 1 if min(len(n), len(t)) < 8 else 2
    return _edit_distance(n, t, cap) <= cap


def intent_tokens(intent: str) -> list[str]:
    """The words of an intent that count for a search: lowercased, three
    letters or more, stopwords dropped (``a``/``the`` match everything)."""
    return [
        t.lower() for t in re.findall(r"[a-zA-Z0-9]+", intent or "")
        if len(t) >= 3 and t.lower() not in _STOPWORDS
    ]


def search_plugins(intent: str, plugins: list[Plugin], limit: int = 5) -> list[tuple[Plugin, float]]:
    """Score subscribed plugins against an intent string and return top N.

    L1 implementation: lowercase keyword overlap weighted by category and
    description matches. Crude but works for tens of plugins. At scale (200+)
    swap for a real RAG over a per-user catalog Collection — flagged in the
    proposal under "Scale considerations."

    Tokens of length < 3 and common stopwords are dropped — otherwise "a"
    and "the" cause spurious matches against any description containing them.

    A token that is a 1–2 character typo of a plugin id or name still counts
    as an id hit (``/get haclernews`` → subscribed ``hackernews``).
    """
    if not plugins or not intent.strip():
        return []
    tokens = intent_tokens(intent)
    if not tokens:
        return []

    scored: list[tuple[Plugin, float]] = []
    for p in plugins:
        try:
            meta = p.metadata()
        except OSError:
            continue
        haystack_parts = [
            p.id.lower(),
            (meta.get("name") or "").lower(),
            (meta.get("description") or "").lower(),
            " ".join(meta.get("categories") or []).lower(),
        ]
        # Include action ids, descriptions, AND param names + descriptions
        # in the haystack. Param descriptions often contain example values
        # (e.g. "bitcoin, ethereum" in coingecko price.ids) that the
        # plugin-level description doesn't mention.
        action_text = ""
        action_ids: list[str] = []
        manifest = p.manifest()
        if manifest:
            parts = []
            for a in manifest.actions:
                parts.append(a.id)
                action_ids.append(a.id)
                parts.append(a.description)
                if a.response_shape:
                    parts.append(a.response_shape)
                for pname, pspec in a.params.items():
                    parts.append(pname)
                    if pspec.description:
                        parts.append(pspec.description)
            action_text = " ".join(parts).lower()
        haystack = " ".join(haystack_parts) + " " + action_text
        if not haystack.strip():
            continue
        # Score: count of tokens that appear, weighted by where they hit.
        score = 0.0
        for tok in tokens:
            if tok in haystack_parts[0]:  # id match
                score += 3.0
            elif tok in haystack_parts[1]:  # name match
                score += 2.5
            elif any(_typo_hit(tok, c) for c in (
                haystack_parts[0], haystack_parts[1], *action_ids,
            )):
                score += 2.75  # near-miss on id / name / action
            elif tok in haystack_parts[3]:  # category match
                score += 2.0
            elif tok in haystack_parts[2]:  # description match
                score += 1.0
            elif tok in action_text:       # action-level match
                score += 1.5
        if score > 0:
            scored.append((p, score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:limit]
