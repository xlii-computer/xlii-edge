"""Keeping seat restock (#58) — show first, keep owner choices, never turn a lane off.

Compares an installed stock/core seat against the shipped spec field by field
(role, cards, brain, lane, voice), shows the diff in plain words without
changing anything, and applies a keeping restock only on the owner's word:

* **Keep by default:** brain, phone lane (``lane`` / ``lane_cap_usd`` — never
  turned off), voice (code-mode ``overlay`` preset and persona prompt voice),
  plus desk, lend, skills, docs, schedule, hire, cap, and any extra cards.
* **Role:** an unedited earlier stock role (proven by ``Seat.stock_role_sha``
  matching the SHA-256 of the normalized current role) updates to the new stock
  role automatically. If the owner edited the role — or no baseline fingerprint
  was saved yet (a seat installed before #58) — show both and let the owner
  choose: ``keep`` (keep mine), ``stock`` (take stock), or ``both`` (take
  stock's new paragraphs beside mine).
* **Cards:** add what stock has and the seat lacks (persona ``plugins: [...]``
  and missing stock card ``.md`` files); remove nothing.
* **Switches:** a restock turns none on (the owner, 2026-12-15, speak-easy
  #58: "restock should have switches should not turn switches on"). The
  switches stock has on and the seat has off (``live``, ``images``,
  ``plugins`` …) are named in the preview and left off, by the full replace
  too. ``/seat edit <name> --<switch> on`` is the owner's own way to turn one
  on.
* **Full replace:** stays available under ``--replace`` (and
  ``xlii seat add <name> --stock --refresh``), still never turning an open
  phone lane off.
* **Startup notice:** read-only one-line notice naming installed stock seats
  whose stock roles or cards differ from shipped stock, emitted once per start
  and never mutating any seat.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.atomicio import write_text_atomic

# The switches a stock seat can ship with on. A restock names the ones stock has
# on and the seat has off; it turns none on (see ``stock_switches_off``).
_STOCK_CAP_FLAGS = (
    "conductor",
    "plugins",
    "images",
    "packauthor",
    "seatbuilder",
    "doctor",
    "selfdesk",
    "agent_desk",
    "live",
    "reads_documents",
    "traffic",
    "loadout_only",
)

# Section heading boundary inside single-paragraph stock roles (e.g.
# "ONE SITTING.", "GOOGLE PICTURES.", "STORE FIRST:", "LIBRARY:").
_SECTION_SPLIT_RE = re.compile(
    r"(?<=[.!?])\s+(?=(?:[A-Z][A-Z0-9'/, -]*\s+){0,8}[A-Z]{3,}[A-Z0-9'/-]*[.:](?:\s|$))"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

# Process-local "once per startup channel" guard for the startup notice.
_NOTICE_EMITTED: set[str] = set()


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def role_digest(text: str) -> str:
    """SHA-256 hex digest of whitespace-normalized role text (empty -> '')."""
    n = _norm(text)
    if not n:
        return ""
    return hashlib.sha256(n.encode("utf-8")).hexdigest()


def _stock_spec(name: str):
    from xlii.stock_seats import CORE_SEATS, RENAMED_STOCK_SEATS, STOCK_SEATS

    key = (name or "").strip().lower()
    if key in RENAMED_STOCK_SEATS:
        key = RENAMED_STOCK_SEATS[key]
    return STOCK_SEATS.get(key) or CORE_SEATS.get(key)


def _resolve_stock_seat(name: str, roster: Any) -> tuple[Any, str, str, bool]:
    """Resolve *name* against stock/core seats and ``RENAMED_STOCK_SEATS``.

    Returns ``(spec, installed_key, renamed_from, rename_collision)``:
    - ``spec`` is the target shipped ``StockSeat`` (or ``None`` if unknown).
    - ``installed_key`` is the roster key to read (``old`` when migrating a
      renamed seat, else ``spec.name``).
    - ``renamed_from`` is the old seat name when an installed old seat will be
      migrated to ``spec.name``, else ``""``.
    - ``rename_collision`` is True when both the old name and ``spec.name`` are
      already on the roster and caller asked to restock the old name.
    """
    from xlii.stock_seats import CORE_SEATS, RENAMED_STOCK_SEATS, STOCK_SEATS

    key = (name or "").strip().lower()
    seats = getattr(roster, "seats", None) or {}
    if key in RENAMED_STOCK_SEATS:
        target = RENAMED_STOCK_SEATS[key]
        spec = STOCK_SEATS.get(target) or CORE_SEATS.get(target)
        if spec is None:
            return None, "", "", False
        if key in seats and target in seats:
            return spec, key, key, True
        if key in seats:
            return spec, key, key, False
        if target in seats:
            return spec, target, "", False
        return spec, target, "", False

    spec = STOCK_SEATS.get(key) or CORE_SEATS.get(key)
    if spec is None:
        return None, "", "", False
    if spec.name in seats:
        return spec, spec.name, "", False
    for old_name, new_name in RENAMED_STOCK_SEATS.items():
        if new_name == spec.name and old_name in seats:
            return spec, old_name, old_name, False
    return spec, spec.name, "", False


def _rewrite_persona_id(text: str, old_id: str, new_id: str) -> str:
    """Update only ``id: <old_id>`` in persona frontmatter; body untouched."""
    lines = text.splitlines()
    trailing_nl = text.endswith("\n")
    if not lines or lines[0].strip() != "---":
        return text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return text
    pat = re.compile(rf"^(\s*id:\s*){re.escape(old_id)}(\s*(?:#.*)?)$", re.IGNORECASE)
    out = list(lines)
    for i in range(1, end):
        m = pat.match(out[i])
        if m:
            out[i] = f"{m.group(1)}{new_id}{m.group(2)}"
            break
    return "\n".join(out) + ("\n" if trailing_nl else "")


def _rewrite_renamed_role(role: str, old_name: str, new_name: str) -> tuple[str, int, int]:
    """Mechanically update an owner-edited role kept through a seat rename in
    exactly two places — the seat's own name (e.g. ``News`` -> ``Paperbot``,
    without touching proper-noun titles like ``Google News``; and a lower-case
    self-introduction, ``You are broker`` -> ``You are market``, speak-easy #63)
    and its desk path (``agents/news/`` -> ``agents/paperbot/``). No other word
    is touched."""
    if not role:
        return role, 0, 0
    old_title = old_name[:1].upper() + old_name[1:]
    new_title = new_name[:1].upper() + new_name[1:]
    name_hits = 0

    def _sub_name(m: re.Match[str]) -> str:
        nonlocal name_hits
        prev = re.search(r"([A-Za-z0-9-]+)\s+$", role[: m.start()])
        if prev and prev.group(1)[0].isupper():
            return m.group(0)
        name_hits += 1
        return new_title

    text = re.sub(rf"\b{re.escape(old_title)}\b", _sub_name, role)
    text, self_hits = re.subn(rf"(\b[Yy]ou are ){re.escape(old_name)}\b", rf"\g<1>{new_name}", text)
    name_hits += self_hits
    desk_pat = re.compile(rf"(agents/){re.escape(old_name)}(?=/|\s|$|[,.;:)\]])")
    text, desk_hits = desk_pat.subn(rf"\g<1>{new_name}", text)
    return text, name_hits, desk_hits


def _project_morning_brief_copies(old_seat: str) -> list[Path]:
    """Project/home-desk copies of ``morning-brief.toml`` that still name ``seat = "<old_seat>"``."""
    from xlii.config import global_config_dir
    from xlii.project_paths import scratch_store_root

    roots: list[Path] = []
    try:
        reg_file = global_config_dir() / "projects.json"
        if reg_file.exists():
            data = json.loads(reg_file.read_text(encoding="utf-8"))
            for row in data.get("entries") or []:
                if isinstance(row, dict) and row.get("path"):
                    roots.append(Path(str(row["path"])))
    except Exception:  # noqa: BLE001 — unreadable registry never breaks restock
        pass
    try:
        roots.append(scratch_store_root() / "home")
    except Exception:  # noqa: BLE001
        pass

    seat_line_re = re.compile(rf"^\s*seat\s*=\s*(['\"]){re.escape(old_seat)}\1(?:\s*(?:#.*)?)$", re.MULTILINE)
    seen: set[Path] = set()
    matches: list[Path] = []
    for root in roots:
        cand = root / ".xlii" / "tasks" / "morning-brief.toml"
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen or not cand.is_file():
            continue
        seen.add(resolved)
        try:
            content = cand.read_text(encoding="utf-8")
        except OSError:
            continue
        if seat_line_re.search(content):
            matches.append(cand)
    return matches


def _inspect_rename_assets(old_name: str) -> tuple[bool, int, int, str, tuple[str, ...]]:
    """Read-only inventory of what follows *old_name* on a keeping rename."""
    from xlii.config import GlobalConfig
    from xlii.jid_house import seat_jid
    from xlii.project_paths import agent_home
    from xlii.watch_engine import load_radar
    from xlii.watch_triggers import load_triggers

    desk_exists = False
    try:
        desk_exists = agent_home(old_name).exists()
    except OSError:
        desk_exists = False

    radar_n = 0
    try:
        radar_n = sum(1 for e in load_radar() if str(e.get("owner") or "").strip().lower() == old_name)
    except Exception:  # noqa: BLE001
        radar_n = 0

    triggers_n = 0
    try:
        triggers_n = sum(1 for t in load_triggers() if str(t.get("owner") or "").strip().lower() == old_name)
    except Exception:  # noqa: BLE001
        triggers_n = 0

    jid = ""
    try:
        jid = seat_jid(GlobalConfig.load(), old_name)
    except Exception:  # noqa: BLE001
        jid = ""

    brief_paths = tuple(str(p) for p in _project_morning_brief_copies(old_name))
    return desk_exists, radar_n, triggers_n, jid, brief_paths


def _config_entries_naming(old_name: str) -> tuple[str, ...]:
    """The owner's config entries that name the seat: its brain budget
    (``brain_budgets["agent:<seat>"]``) and any mode bound to it
    (``mode_seats``). Read-only; an unreadable config names nothing."""
    from xlii.config import GlobalConfig

    try:
        cfg = GlobalConfig.load()
    except Exception:  # noqa: BLE001
        return ()
    out: list[str] = []
    budgets = getattr(cfg, "brain_budgets", None)
    if isinstance(budgets, dict) and f"agent:{old_name}" in budgets:
        out.append(f"brain budget agent:{old_name}")
    modes = getattr(cfg, "mode_seats", None)
    if isinstance(modes, dict):
        out += [f"mode {m}" for m in sorted(modes) if str(modes[m] or "").strip().lower() == old_name]
    return tuple(out)


def _guidance_of(old_name: str) -> bool:
    """Whether the owner wrote tool guidance for the seat
    (``<config>/tool_guidance/<seat>.md``, read by the seat's name)."""
    from xlii.tool_guidance import seat_path

    try:
        return seat_path(old_name).is_file()
    except OSError:
        return False


def _move_agent_area(old_dir: Path, new_dir: Path) -> str:
    """Move ``~/.xlii/agents/<old>/`` to ``~/.xlii/agents/<new>/`` without
    overwriting anything already in *new_dir*."""
    if not old_dir.exists():
        return ""
    if not new_dir.exists():
        new_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_dir), str(new_dir))
        return f"desk moved ({old_dir.name} -> {new_dir.name})"

    moved = 0
    skipped = 0
    for src in sorted(old_dir.rglob("*")):
        rel = src.relative_to(old_dir)
        dst = new_dir / rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        if dst.exists():
            skipped += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        moved += 1
    # Remove emptied directories under old_dir from deepest up.
    for d in sorted((p for p in old_dir.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass
    try:
        old_dir.rmdir()
    except OSError:
        pass
    if skipped:
        return f"desk merged ({moved} moved, {skipped} already present kept)"
    return f"desk merged ({moved} moved into {new_dir.name})"


def _migrate_rename_assets(old_name: str, new_name: str) -> list[str]:
    """Migrate desk folder, radar owners, trigger owners, hub address seat
    binding (keeping JID + OMEMO intact), and project morning-brief copies."""
    from xlii.config import GlobalConfig
    from xlii.jid_house import xmpp_cfg
    from xlii.project_paths import agent_home
    from xlii.watch_engine import _radar_lock, load_radar, save_radar
    from xlii.watch_triggers import _triggers_lock, load_triggers, save_triggers

    notes: list[str] = []

    # 1. Agent area (~/.xlii/agents/<old>/ -> ~/.xlii/agents/<new>/)
    try:
        desk_note = _move_agent_area(agent_home(old_name), agent_home(new_name))
        if desk_note:
            notes.append(desk_note)
    except OSError as e:
        notes.append(f"desk move skipped ({type(e).__name__})")

    # 2. Radar entries (<config>/watch/radar.json)
    try:
        with _radar_lock(None):
            entries = load_radar()
            changed = 0
            for e in entries:
                if str(e.get("owner") or "").strip().lower() == old_name:
                    e["owner"] = new_name
                    changed += 1
            if changed:
                save_radar(entries)
                notes.append(f"radar owner updated ({changed})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"radar update skipped ({type(e).__name__})")

    # 3. Watch triggers (<config>/watch/triggers.json)
    try:
        with _triggers_lock(None, blocking=True) as locked:
            if locked:
                triggers = load_triggers()
                changed = 0
                for t in triggers:
                    if str(t.get("owner") or "").strip().lower() == old_name:
                        t["owner"] = new_name
                        changed += 1
                if changed:
                    save_triggers(triggers)
                    notes.append(f"triggers owner updated ({changed})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"triggers update skipped ({type(e).__name__})")

    # 4. Hub address ledger (config.json xmpp.accounts) — keep JID + OMEMO store intact
    try:
        cfg = GlobalConfig.load()
        block = xmpp_cfg(cfg)
        raw_acc = block.get("accounts")
        if isinstance(raw_acc, dict):
            acc = dict(raw_acc)
            rebound: list[str] = []
            for local, row in list(acc.items()):
                if (
                    isinstance(row, dict)
                    and str(row.get("role") or "").strip().lower() == "seat"
                    and str(row.get("seat") or "").strip().lower() == old_name
                ):
                    updated_row = dict(row)
                    updated_row["seat"] = new_name
                    acc[local] = updated_row
                    rebound.append(str(updated_row.get("jid") or local))
            if rebound:
                block["accounts"] = acc
                cfg.xmpp = block
                cfg.save()
                notes.append(f"hub address kept ({', '.join(rebound)} -> seat {new_name})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"hub address update skipped ({type(e).__name__})")

    # 5. Project copies of morning-brief.toml
    seat_line_re = re.compile(
        rf"^(\s*seat\s*=\s*)(['\"]){re.escape(old_name)}\2(\s*(?:#.*)?)$",
        re.MULTILINE,
    )
    updated_briefs: list[str] = []
    for path in _project_morning_brief_copies(old_name):
        try:
            before = path.read_text(encoding="utf-8")
            after, count = seat_line_re.subn(rf"\g<1>\g<2>{new_name}\g<2>\g<3>", before)
            if count:
                write_text_atomic(path, after)
                updated_briefs.append(str(path))
        except OSError:
            continue
    if updated_briefs:
        notes.append(f"morning-brief copy updated ({', '.join(updated_briefs)})")

    # 6. The owner's config entries that name the seat: its brain budget
    #    (``agent:<seat>``) and a mode bound to it (``mode_seats``). An entry
    #    the new name already has is never overwritten.
    try:
        cfg = GlobalConfig.load()
        done: list[str] = []
        old_key, new_key = f"agent:{old_name}", f"agent:{new_name}"
        budgets = cfg.brain_budgets if isinstance(cfg.brain_budgets, dict) else {}
        if old_key in budgets and new_key in budgets:
            notes.append(f"brain budget {old_key} kept ({new_key} already set)")
        elif old_key in budgets:
            budgets = dict(budgets)
            budgets[new_key] = budgets.pop(old_key)
            cfg.brain_budgets = budgets
            done.append(f"brain budget {old_key} -> {new_key}")
        modes = cfg.mode_seats if isinstance(cfg.mode_seats, dict) else {}
        bound = sorted(m for m in modes if str(modes[m] or "").strip().lower() == old_name)
        if bound:
            cfg.mode_seats = {**modes, **{m: new_name for m in bound}}
            done.append(f"mode {', '.join(bound)} -> {new_name}")
        if done:
            cfg.save()
            notes.append(f"config updated ({'; '.join(done)})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"config update skipped ({type(e).__name__})")

    # 7. The owner's tool guidance for the seat (``<config>/tool_guidance/<seat>.md``),
    #    which a turn reads by the seat's name. A file the new name already
    #    has is never overwritten.
    try:
        from xlii.tool_guidance import seat_path

        old_g, new_g = seat_path(old_name), seat_path(new_name)
        if old_g.is_file():
            if new_g.exists():
                notes.append(f"tool guidance {old_g.name} kept ({new_g.name} already there)")
            else:
                old_g.rename(new_g)
                notes.append(f"tool guidance moved ({old_g.name} -> {new_g.name})")
    except OSError as e:
        notes.append(f"tool guidance move skipped ({type(e).__name__})")

    # 8. Appster owned apps (proposals/appster.md §6): ownership follows the seat's rename.
    try:
        from xlii import appster_desk

        moved_apps = appster_desk.rename_seat_owner(old_name, new_name)
        if moved_apps:
            notes.append(f"appster apps moved ({moved_apps})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"appster apps update skipped ({type(e).__name__})")

    return notes


def _split_role_paragraphs(text: str) -> list[str]:
    """Split a role into paragraphs / ALL-CAPS stock sections."""
    raw = (text or "").strip()
    if not raw:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n", raw) if b.strip()]
    out: list[str] = []
    for block in blocks:
        parts = [p.strip() for p in _SECTION_SPLIT_RE.split(block) if p.strip()]
        out.extend(parts)
    return out


def new_stock_paragraphs(owner_role: str, stock_role: str) -> list[str]:
    """Paragraphs/sections present in *stock_role* that are not already in *owner_role*."""
    owner_norm = _norm(owner_role)
    stock_clean = (stock_role or "").strip()
    stock_parts = _split_role_paragraphs(stock_clean)
    if not stock_parts:
        return []
    if not owner_norm:
        return [stock_clean]
    missing = [p for p in stock_parts if _norm(p) and _norm(p) not in owner_norm]
    # Single-block role (no blank lines and no ALL-CAPS headings): if the owner
    # already has some of its sentences, take only the new sentences rather than
    # duplicating the whole block.
    if len(stock_parts) == 1 and missing:
        sents = [s.strip() for s in _SENTENCE_SPLIT_RE.split(stock_parts[0]) if s.strip()]
        if len(sents) > 1:
            present = [s for s in sents if _norm(s) in owner_norm]
            added_sents = [s for s in sents if _norm(s) not in owner_norm]
            if present and added_sents:
                return [" ".join(added_sents)]
    # No overlap at all -> keep stock_role intact without inventing line breaks.
    if len(missing) == len(stock_parts):
        return [stock_clean]
    return missing


def merge_role_both(owner_role: str, stock_role: str) -> tuple[str, list[str]]:
    """Keep *owner_role* and append *stock_role*'s new paragraphs beside it."""
    added = new_stock_paragraphs(owner_role, stock_role)
    base = (owner_role or "").strip()
    if not added:
        return base, []
    if not base:
        return "\n\n".join(added), added
    return base + "\n\n" + "\n\n".join(added), added


def _raw_persona_plugins(text: str) -> tuple[list[str], bool]:
    """Return ``(explicit_plugin_ids, is_all_wildcard)`` from persona markdown."""
    from xlii.frontmatter import parse_frontmatter

    meta, _body = parse_frontmatter(text)
    raw = meta.get("plugins") if isinstance(meta, dict) else None
    ids: list[str] = []
    if isinstance(raw, list):
        ids = [str(p).strip() for p in raw]
    elif isinstance(raw, str):
        s = raw.split("#", 1)[0].strip().strip("[]")
        ids = [p.strip() for p in s.split(",")]
    ids = [p for p in ids if p]
    if any(p.lower() == "all" for p in ids):
        return ids, True
    return ids, False


def _merge_persona_plugins(text: str, add_cards: list[str], *, seat_id: str) -> str:
    """Append *add_cards* to ``plugins:`` in persona frontmatter, keeping
    existing cards, all other frontmatter keys, and the persona voice body."""
    current, is_all = _raw_persona_plugins(text)
    if is_all:
        return text
    to_add = [c for c in add_cards if c not in current]
    if not to_add:
        return text
    merged = current + to_add
    plugins_line = f"plugins: [{', '.join(merged)}]"

    lines = text.splitlines()
    trailing_nl = text.endswith("\n")
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            fm = list(lines[1:end])
            new_fm: list[str] = []
            replaced = False
            i = 0
            while i < len(fm):
                raw = fm[i]
                stripped = raw.lstrip()
                if not replaced and stripped.startswith("plugins:"):
                    new_fm.append(plugins_line)
                    replaced = True
                    i += 1
                    # Drop continuation items of an old multi-line `plugins:` list.
                    if not stripped.partition(":")[2].strip():
                        while i < len(fm) and (
                            not fm[i].strip() or fm[i].lstrip().startswith("- ")
                        ):
                            i += 1
                    continue
                new_fm.append(raw)
                i += 1
            if not replaced:
                new_fm.append(plugins_line)
            out_lines = [lines[0], *new_fm, *lines[end:]]
            return "\n".join(out_lines) + ("\n" if trailing_nl else "")

    # No valid frontmatter block — wrap cleanly while keeping the entire body.
    prefix = f"---\nid: {seat_id}\n{plugins_line}\n---\n"
    return prefix + text


def _missing_stock_card_files(card_ids: list[str]) -> list[str]:
    """Stock card ids from *card_ids* that ship with xlii but have no file in PLUGINS_DIR."""
    import xlii.plugin as _plugin

    try:
        stock_ids = {pid for pid, _ in _plugin.list_stock_plugins()}
    except Exception:  # noqa: BLE001
        return []
    missing: list[str] = []
    for cid in dict.fromkeys(card_ids):
        if cid in stock_ids and not (_plugin.PLUGINS_DIR / f"{cid}.md").exists():
            missing.append(cid)
    return missing


def stock_switches_off(seat: Any, spec: Any) -> list[str]:
    """The switches stock has on for *spec* and *seat* has off.

    A restock names them and turns none on (the owner, 2026-12-15, speak-easy
    #58: "restock should have switches should not turn switches on … so no
    'live bad actors' go out there"). A switch the owner turned off and one
    stock added after the seat was installed look the same on the row, so both
    stay off: no restock makes a seat live, gives it cards or paid imagery.
    ``/seat edit <name> --<switch> on`` turns one on."""
    return [flag for flag in _STOCK_CAP_FLAGS if getattr(spec, flag, False) and not getattr(seat, flag, False)]


@dataclass(frozen=True)
class SeatRestockDiff:
    name: str
    installed: bool
    role_status: str = "current"  # current | stock_old | edited | unverified
    current_role: str = ""
    stock_role: str = ""
    new_role_paragraphs: tuple[str, ...] = ()
    cards_current: tuple[str, ...] = ()
    cards_all_wildcard: bool = False
    cards_to_add: tuple[str, ...] = ()
    cards_owner_extra: tuple[str, ...] = ()
    cards_files_missing: tuple[str, ...] = ()
    brain_current: str = "pool"
    brain_stock: str = "pool"
    lane_open: bool = False
    lane_cap_usd: float = 0.0
    overlay_current: str = ""
    persona_voice_differs: bool = False
    persona_missing: bool = False
    switches_off: tuple[str, ...] = ()  # on in stock, off on this seat: named, never turned on
    renamed_from: str = ""
    rename_collision: bool = False
    desk_to_move: bool = False
    radar_to_update: int = 0
    triggers_to_update: int = 0
    hub_jid_to_update: str = ""
    task_files_to_update: tuple[str, ...] = ()
    config_to_update: tuple[str, ...] = ()
    guidance_to_move: bool = False
    appster_to_update: int = 0

    @property
    def needs_role_choice(self) -> bool:
        return self.role_status in ("edited", "unverified")

    @property
    def has_stock_updates(self) -> bool:
        return (
            bool(self.renamed_from)
            or self.role_status != "current"
            or bool(self.cards_to_add)
            or bool(self.cards_files_missing)
            or self.persona_missing
        )

    @property
    def has_any_diff(self) -> bool:
        return (
            self.has_stock_updates
            or self.brain_current != self.brain_stock
            or self.lane_open
            or bool(self.overlay_current)
            or self.persona_voice_differs
            or bool(self.cards_owner_extra)
            or bool(self.switches_off)
        )


def diff_stock_seat(name: str, *, roster: Any = None) -> Optional[SeatRestockDiff]:
    """Read-only field-by-field diff of installed seat *name* against stock.

    Returns ``None`` when *name* is not a stock or core seat (nor a renamed
    stock seat). Never writes any file.
    """
    import xlii.persona as _persona
    from xlii.frontmatter import parse_frontmatter
    from xlii.roster import load_roster
    from xlii.stock_seats import stock_loadout

    if roster is None:
        roster = load_roster()
    spec, installed_key, renamed_from, rename_collision = _resolve_stock_seat(name, roster)
    if spec is None:
        return None
    seat = roster.seats.get(installed_key)
    if seat is None:
        return SeatRestockDiff(name=spec.name, installed=False, stock_role=spec.role)

    # 1. Role status: compare against current stock and stored baseline fingerprint.
    cur_role = (seat.role or "").strip()
    stk_role = (spec.role or "").strip()
    cur_sha = role_digest(cur_role)
    stk_sha = role_digest(stk_role)
    if cur_sha == stk_sha:
        role_status = "current"
    elif not cur_role:
        role_status = "stock_old"
    elif seat.stock_role_sha:
        role_status = "stock_old" if cur_sha == seat.stock_role_sha else "edited"
    else:
        role_status = "unverified"

    new_paras = tuple(new_stock_paragraphs(cur_role, stk_role)) if role_status != "current" else ()

    # 2. Cards & persona voice.
    pfile = _persona.PERSONAS_DIR / f"{seat.persona or installed_key}.md"
    stock_cards = stock_loadout(spec)
    _, stock_body = parse_frontmatter(spec.persona_md)
    persona_missing = not pfile.exists()
    if persona_missing:
        cards_current: list[str] = []
        is_all = False
        persona_voice_differs = False
    else:
        raw_persona = pfile.read_text(encoding="utf-8")
        cards_current, is_all = _raw_persona_plugins(raw_persona)
        _, cur_body = parse_frontmatter(raw_persona)
        persona_voice_differs = _norm(cur_body) != _norm(stock_body)

    cards_to_add = [] if is_all else [c for c in stock_cards if c not in cards_current]
    cards_owner_extra = [] if is_all else [c for c in cards_current if c not in stock_cards]
    cards_files_missing = _missing_stock_card_files(stock_cards)

    switches_off = stock_switches_off(seat, spec)

    desk_to_move = False
    radar_n = 0
    triggers_n = 0
    hub_jid = ""
    brief_paths: tuple[str, ...] = ()
    config_names: tuple[str, ...] = ()
    guidance_to_move = False
    appster_n = 0
    if renamed_from:
        desk_to_move, radar_n, triggers_n, hub_jid, brief_paths = _inspect_rename_assets(renamed_from)
        config_names = _config_entries_naming(renamed_from)
        guidance_to_move = _guidance_of(renamed_from)
        try:
            from xlii import appster_desk

            appster_n = appster_desk.count_seat_apps(renamed_from)
        except Exception:  # noqa: BLE001
            appster_n = 0

    return SeatRestockDiff(
        name=spec.name,
        installed=True,
        role_status=role_status,
        current_role=cur_role,
        stock_role=stk_role,
        new_role_paragraphs=new_paras,
        cards_current=tuple(cards_current),
        cards_all_wildcard=is_all,
        cards_to_add=tuple(cards_to_add),
        cards_owner_extra=tuple(cards_owner_extra),
        cards_files_missing=tuple(cards_files_missing),
        brain_current=seat.brain,
        brain_stock=spec.brain,
        lane_open=bool(seat.lane),
        lane_cap_usd=float(seat.lane_cap_usd or 0.0),
        overlay_current=seat.overlay or "",
        persona_voice_differs=persona_voice_differs,
        persona_missing=persona_missing,
        switches_off=tuple(switches_off),
        renamed_from=renamed_from,
        rename_collision=rename_collision,
        desk_to_move=desk_to_move,
        radar_to_update=radar_n,
        triggers_to_update=triggers_n,
        hub_jid_to_update=hub_jid,
        task_files_to_update=brief_paths,
        config_to_update=config_names,
        guidance_to_move=guidance_to_move,
        appster_to_update=appster_n,
    )


def format_restock_diff(diff: SeatRestockDiff) -> str:
    """Render *diff* field by field in plain words the owner can read."""
    label = f"{diff.renamed_from} -> {diff.name}" if diff.renamed_from else diff.name
    lines = [f"restock preview for {label} (no changes made yet):"]
    if diff.rename_collision:
        lines.append(
            f"  rename: BLOCKED — both {diff.renamed_from!r} and {diff.name!r} exist on the roster "
            "(reconcile or remove one before migrating)"
        )
    elif diff.renamed_from:
        move_bits = [f"roster key {diff.renamed_from} -> {diff.name}", f"persona {diff.renamed_from}.md -> {diff.name}.md"]
        if diff.desk_to_move:
            move_bits.append(f"desk ~/.xlii/agents/{diff.renamed_from}/ -> ~/.xlii/agents/{diff.name}/")
        if diff.radar_to_update:
            move_bits.append(f"{diff.radar_to_update} radar entry owner(s)")
        if diff.triggers_to_update:
            move_bits.append(f"{diff.triggers_to_update} trigger owner(s)")
        if diff.hub_jid_to_update:
            move_bits.append(f"hub address {diff.hub_jid_to_update} kept (seat -> {diff.name})")
        if diff.task_files_to_update:
            move_bits.append(f"{len(diff.task_files_to_update)} morning-brief copy/copies")
        if diff.config_to_update:
            move_bits.append(f"config {', '.join(diff.config_to_update)}")
        if diff.guidance_to_move:
            move_bits.append(f"tool guidance {diff.renamed_from}.md -> {diff.name}.md")
        if diff.appster_to_update:
            move_bits.append(f"{diff.appster_to_update} appster app(s) re-owned")
        lines.append(f"  rename: {' · '.join(move_bits)}")
        if diff.needs_role_choice:
            old_t = diff.renamed_from[:1].upper() + diff.renamed_from[1:]
            new_t = diff.name[:1].upper() + diff.name[1:]
            lines.append(
                f"    note: choosing 'keep' or 'both' updates only the seat name ({old_t} -> {new_t}) "
                f"and desk path (agents/{diff.renamed_from}/ -> agents/{diff.name}/) in your role"
            )

    # role
    if diff.role_status == "current":
        lines.append("  role: same as stock")
    elif diff.role_status == "stock_old":
        lines.append("  role: older stock role -> will update to current stock")
        if diff.new_role_paragraphs:
            lines.append("    new in stock:")
            for p in diff.new_role_paragraphs:
                lines.append(f"      + {p}")
    else:
        if diff.role_status == "edited":
            lines.append("  role: edited by you (differs from stock)")
        else:
            lines.append(
                "  role: differs from stock (no prior stock baseline saved yet — treating as yours)"
            )
        lines.append(f"    yours: {diff.current_role}")
        lines.append(f"    stock: {diff.stock_role}")
        if diff.new_role_paragraphs and _norm("\n\n".join(diff.new_role_paragraphs)) != _norm(diff.stock_role):
            lines.append("    new stock paragraphs (for 'both'):")
            for p in diff.new_role_paragraphs:
                lines.append(f"      + {p}")
        lines.append(
            "    choices: keep (keep mine) · stock (take stock) · both (stock's new paragraphs beside mine)"
        )

    # cards
    card_bits: list[str] = []
    if diff.cards_to_add:
        card_bits.append(f"add to loadout: {', '.join(diff.cards_to_add)}")
    if diff.cards_files_missing:
        card_bits.append(f"install missing card file(s): {', '.join(diff.cards_files_missing)}")
    if diff.cards_owner_extra:
        card_bits.append(f"yours kept: {', '.join(diff.cards_owner_extra)}")
    if not card_bits:
        lines.append("  cards: same as stock (nothing removed)")
    else:
        lines.append(f"  cards: {' · '.join(card_bits)} (nothing removed)")

    # brain
    if diff.brain_current == diff.brain_stock:
        lines.append(f"  brain: {diff.brain_current} (same as stock)")
    else:
        lines.append(f"  brain: {diff.brain_current} (yours — kept; stock is {diff.brain_stock})")

    # lane
    if diff.lane_open:
        cap = f", cap ${diff.lane_cap_usd:g}/day" if diff.lane_cap_usd else ""
        lines.append(f"  lane: open{cap} (yours — kept; never turned off)")
    else:
        lines.append("  lane: closed (same as stock)")

    # voice
    voice_bits: list[str] = []
    if diff.overlay_current:
        voice_bits.append(f"code voice '{diff.overlay_current}' (yours — kept; stock has none)")
    else:
        voice_bits.append("code voice none (same as stock)")
    if diff.persona_missing:
        voice_bits.append("persona file missing (will write stock)")
    elif diff.persona_voice_differs:
        voice_bits.append("persona voice edited (yours — kept)")
    else:
        voice_bits.append("persona voice same as stock")
    lines.append(f"  voice: {' · '.join(voice_bits)}")

    if diff.switches_off:
        lines.append(
            f"  switches: {', '.join(diff.switches_off)} off here, on in stock (yours — kept off; "
            f"a restock turns no switch on · /seat edit {diff.name} --{diff.switches_off[0]} on)"
        )

    return "\n".join(lines)


def apply_keeping_restock(
    name: str,
    *,
    role_choice: str = "auto",
) -> tuple[bool, str]:
    """Apply a keeping restock to an installed stock/core seat.

    *role_choice*:
    - ``"auto"``: update an unedited earlier stock role automatically; refuse to
      guess if the role was edited or has no baseline yet.
    - ``"keep"``: keep the owner's role.
    - ``"stock"``: take the current stock role.
    - ``"both"``: keep the owner's role and append stock's new paragraphs.

    Always keeps brain, phone lane (never turns a lane off), voice (overlay and
    persona prompt body), owner cards, and all other owner settings. Turns no
    switch on: one the seat has off stays off (``stock_switches_off``).
    """
    choice = (role_choice or "auto").strip().lower()
    if choice not in ("auto", "keep", "stock", "both"):
        return False, f"unknown role choice {role_choice!r} — use keep, stock, or both"

    spec = _stock_spec(name)
    if spec is None:
        from xlii.stock_seats import stock_seat_names

        known = ", ".join(stock_seat_names())
        return False, f"no stock agent {name!r} — stock: {known}"

    from xlii.roster import load_roster, save_roster

    roster = load_roster()
    diff = diff_stock_seat(name, roster=roster)
    if diff is None:
        from xlii.stock_seats import stock_seat_names

        known = ", ".join(stock_seat_names())
        return False, f"no stock agent {name!r} — stock: {known}"
    if diff.rename_collision:
        return (
            False,
            f"both {diff.renamed_from!r} and {diff.name!r} exist on the roster — "
            "remove or reconcile one before migrating",
        )
    if not diff.installed:
        return False, f"seat {diff.name!r} is not installed — add it with `xlii seat add {diff.name} --stock`"

    if choice == "auto" and diff.needs_role_choice:
        return (
            False,
            f"{diff.name}'s role differs from stock — choose --role keep, --role stock, or --role both",
        )

    old_name = diff.renamed_from
    installed_key = old_name or diff.name
    seat = roster.seats[installed_key]
    stk_sha = role_digest(spec.role)
    notes: list[str] = []

    # 1. Role update (keeping owner's choice; mechanical 2-place update on rename).
    if diff.role_status == "current":
        seat.stock_role_sha = stk_sha
        seat.stock_role_seen_sha = ""
    elif choice == "stock" or (choice == "auto" and diff.role_status == "stock_old"):
        seat.role = spec.role
        seat.stock_role_sha = stk_sha
        seat.stock_role_seen_sha = ""
        notes.append("role updated to stock")
    elif choice == "keep":
        if old_name:
            updated_role, n_name, n_desk = _rewrite_renamed_role(seat.role, old_name, spec.name)
            seat.role = updated_role
            old_t = old_name[:1].upper() + old_name[1:]
            new_t = spec.name[:1].upper() + spec.name[1:]
            notes.append(
                f"role kept (yours; rename edits: seat name '{old_t}' -> '{new_t}' [{n_name}x], "
                f"desk path 'agents/{old_name}/' -> 'agents/{spec.name}/' [{n_desk}x])"
            )
        else:
            notes.append("role kept (yours)")
        seat.stock_role_seen_sha = stk_sha
        if seat.stock_role_sha == role_digest(seat.role):
            seat.stock_role_sha = ""
    elif choice == "both":
        base_role = seat.role
        rename_note = ""
        if old_name:
            base_role, n_name, n_desk = _rewrite_renamed_role(base_role, old_name, spec.name)
            old_t = old_name[:1].upper() + old_name[1:]
            new_t = spec.name[:1].upper() + spec.name[1:]
            rename_note = (
                f"; rename edits: seat name '{old_t}' -> '{new_t}' [{n_name}x], "
                f"desk path 'agents/{old_name}/' -> 'agents/{spec.name}/' [{n_desk}x]"
            )
        merged, added = merge_role_both(base_role, spec.role)
        seat.role = merged
        seat.stock_role_seen_sha = stk_sha
        if seat.stock_role_sha == role_digest(seat.role):
            seat.stock_role_sha = ""
        if added:
            notes.append(
                f"role merged ({len(added)} new stock paragraph{'s' if len(added) != 1 else ''} "
                f"added beside yours{rename_note})"
            )
        else:
            notes.append(f"role kept (no new stock paragraphs to add{rename_note})")

    # 2. Switches stay as the seat has them: a restock turns none on (the owner,
    #    2026-12-15). The preview names the ones stock has on and this seat has off.

    # 3. Persona file migration & loadout merge (add missing stock cards; keep voice & owner cards).
    import xlii.persona as _persona

    _persona.PERSONAS_DIR.mkdir(parents=True, exist_ok=True)
    old_persona = seat.persona or installed_key
    old_pfile = _persona.PERSONAS_DIR / f"{old_persona}.md"
    target_persona = spec.name if (old_name and old_persona in ("", old_name)) else (seat.persona or spec.name)
    new_pfile = _persona.PERSONAS_DIR / f"{target_persona}.md"

    if diff.persona_missing:
        write_text_atomic(new_pfile, spec.persona_md)
        notes.append("persona written")
    else:
        raw_persona = old_pfile.read_text(encoding="utf-8")
        updated = raw_persona
        if old_name and target_persona == spec.name:
            updated = _rewrite_persona_id(updated, old_name, spec.name)
        if diff.cards_to_add:
            updated = _merge_persona_plugins(updated, list(diff.cards_to_add), seat_id=target_persona)
        if new_pfile != old_pfile or updated != raw_persona:
            write_text_atomic(new_pfile, updated)
        if new_pfile != old_pfile and old_pfile.exists():
            try:
                old_pfile.unlink()
            except OSError:
                pass
            notes.append(f"persona moved ({old_pfile.name} -> {new_pfile.name})")
        if diff.cards_to_add:
            notes.append(f"added cards to loadout: {', '.join(diff.cards_to_add)}")

    # 4. Re-key roster seat if renamed and save roster (all owner choices intact).
    if old_name:
        roster.seats.pop(old_name, None)
        seat.name = spec.name
        if seat.persona in ("", old_name):
            seat.persona = spec.name
        roster.seats[spec.name] = seat
        notes.insert(0, f"renamed {old_name} -> {spec.name}")
    save_roster(roster)

    # 4b. Move desk folder, update radar/triggers/hub-address/morning-brief copies.
    if old_name:
        notes.extend(_migrate_rename_assets(old_name, spec.name))

    # 5. Install missing stock card .md files (never overwrite existing cards).
    from xlii.stock_seats import _install_loadout_cards

    card_note = _install_loadout_cards(spec)
    if card_note:
        notes.append(card_note)

    kept: list[str] = []
    if diff.brain_current != diff.brain_stock:
        kept.append(f"brain={diff.brain_current}")
    if diff.lane_open:
        kept.append("lane open")
    if diff.overlay_current:
        kept.append(f"voice={diff.overlay_current}")
    if diff.persona_voice_differs:
        kept.append("persona voice")
    if diff.switches_off:
        kept.append(f"{', '.join(diff.switches_off)} off")
    if kept:
        notes.append(f"kept {', '.join(kept)}")

    if not notes:
        return True, "already up to date"
    return True, " · ".join(notes)


def seats_with_stock_updates(*, roster: Any = None) -> list[str]:
    """Installed stock/core seats (and renamed stock seats not yet migrated)
    whose stock role, name, or cards differ from shipped stock. Strictly
    read-only — never modifies any seat or file."""
    from xlii.roster import load_roster
    from xlii.stock_seats import CORE_SEATS, RENAMED_STOCK_SEATS, STOCK_SEATS

    try:
        r = roster if roster is not None else load_roster()
    except Exception:  # noqa: BLE001 — unreadable roster never breaks startup
        return []
    if not r.seats:
        return []
    out: list[str] = []
    for name in sorted(r.seats):
        if name in RENAMED_STOCK_SEATS:
            target = RENAMED_STOCK_SEATS[name]
            if target not in r.seats:
                out.append(name)
            continue
        spec = STOCK_SEATS.get(name) or CORE_SEATS.get(name)
        if spec is None:
            continue
        try:
            diff = diff_stock_seat(name, roster=r)
        except Exception:  # noqa: BLE001
            continue
        if diff is None or not diff.installed:
            continue
        seat = r.seats[name]
        role_pending = (
            diff.role_status != "current"
            and seat.stock_role_seen_sha != role_digest(spec.role)
        )
        cards_pending = bool(diff.cards_to_add) or bool(diff.cards_files_missing)
        if role_pending or cards_pending:
            out.append(name)
    return out


def stock_restock_notice(*, roster: Any = None) -> str:
    """One-line startup notice naming seats with stock role or card updates, or
    ``""`` when all installed stock seats are current. Read-only."""
    names = seats_with_stock_updates(roster=roster)
    if not names:
        return ""
    if len(names) == 1:
        return (
            f"stock updates for {names[0]} — run /seat restock {names[0]} "
            "(shows changes first; nothing changed)"
        )
    return (
        f"stock updates for {', '.join(names)} — run /seat restock <seat> "
        "(shows changes first; nothing changed)"
    )


def take_startup_restock_notice(channel: str = "boot", *, roster: Any = None) -> str:
    """Return :func:`stock_restock_notice` at most once per startup *channel*."""
    if channel in _NOTICE_EMITTED:
        return ""
    _NOTICE_EMITTED.add(channel)
    return stock_restock_notice(roster=roster)


def reset_startup_notice_state() -> None:
    """Clear the process-local startup notice guard (for tests)."""
    _NOTICE_EMITTED.clear()
