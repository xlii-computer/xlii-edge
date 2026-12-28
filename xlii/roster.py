"""House roster — seats on this install (~/.config/xlii/roster.json).

Missing file or empty seats = no roster = today's product (no chrome).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from xlii.atomicio import write_text_atomic
from xlii.code_overlay import VOICE_PRESETS
from xlii.config import global_config_dir
from xlii.persona import create_persona, is_valid_name


ROSTER_VERSION = 1
OVERLAY_MAX_CHARS = 600  # panel-hub §7.4 — OPERATOR DECIDES; enforced at save

ROSTER_FILE = "roster.json"
DEFAULT_MAX_OPEN_HOUSE_JOBS = 4

# ``owner`` and ``house`` are the two callers the seat-area rule exempts, and
# ``unnamed`` the door's name for a caller that named no seat
# (seat_caps.seat_area_refusal): no roster seat may wear one. A roster written
# before 2026-10-16 that holds one loads it as ``<name>-seat`` (validate).
SEAL_RESERVED_SEAT_NAMES = frozenset({"owner", "house", "unnamed"})
RESERVED_SEAT_NAMES = frozenset({"default", "mojo", "home", "cos"}) | SEAL_RESERVED_SEAT_NAMES
VALID_CAPS = frozenset({"worker", "operator"})
VALID_HIRE = frozenset({"read", "write"})
VALID_BRAINS = frozenset({"pool", "home"})
VALID_DESK = frozenset({"session", "home"})

_FORBIDDEN_KEYS = frozenset({"api_key", "api_key_env", "password"})
_GIG_BRAIN_RE = re.compile(r"^gig:(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]{0,63})$")


class RosterError(ValueError):
    """Malformed or refused roster document."""


@dataclass
class Seat:
    name: str
    persona: str = ""
    # panel-hub H4: the seat's VOICE when attached to code mode as an overlay
    # (xlii/code_overlay.py). A closed voice preset, never free-form instructions.
    overlay: str = ""
    role: str = ""
    skills: list[str] = field(default_factory=list)
    loadout: str = ""
    docs: list[str] = field(default_factory=list)
    schedule: Any = None
    cap: str = "worker"
    brain: str = "pool"
    hire: str = "read"
    desk: str = "session"
    lend: bool = False
    # A lane (proposals/seat-lanes.md L0): the seat answers the owner's phone
    # at its own address. Off by default; opened only at the desk with a typed
    # phrase (``/seat lane on``); ``lane_cap_usd`` is its daily spend cap (L2).
    lane: bool = False
    lane_cap_usd: float = 0.0
    # A conductor seat gets the ``delegate_harness`` tool: it takes charge of the
    # ACP agent harnesses (cursor/claude/grok) rather than editing directly. A
    # capability flag, name-independent — any seat can wear it.
    conductor: bool = False
    # A plugins seat gets ``plugin_call`` — the only way a dispatched seat can
    # invoke a plugin action (e.g. Newton driving the jev decider). Off by
    # default: plugin_call does side-effecting HTTP and is withheld from workers.
    plugins: bool = False
    # An images seat gets ``generate_image`` + ``edit_image`` + ``send_file``
    # — paid xAI imagery plus delivery. Off by default for the same reason
    # plugin_call is: paid + side-effecting stays a declared capability,
    # never ambient.
    images: bool = False
    # A packauthor seat gets ``write_file`` + ``edit_file`` SCOPED to
    # .xlii/packs/drafts/ (lint L5) — the ONLY write a hire=read seat may make.
    # Not hire=write: that is the general writer palette + bash over the whole
    # tree, which is how a draft would overwrite a live pack or edit the
    # domain's own files. This is a narrow, path-gated door.
    packauthor: bool = False
    # A seatbuilder seat (stork) gets ``propose_seat`` — it DRAFTS a seat and
    # loads the ``/seat add`` line into the owner's input. It never writes the
    # roster: the owner presses enter. Cannot add, edit, or remove seats.
    seatbuilder: bool = False
    # A doctor seat gets ``health_check`` — xlii's own health (install + house
    # roster), read-only; it names fixes, never applies them.
    doctor: bool = False
    # A selfdesk seat (howie) works on xlii's OWN install, wherever it lives —
    # never the owner's current project — and gets ``command_help``.
    selfdesk: bool = False
    # An agent_desk seat (e.g. scribe) gets its OWN private project area — ~/.xlii/agents/
    # <seat>/desk/ — as its desk: it reads (search/list/glob/grep) and writes
    # (write_file + edit_file) there and NOWHERE else outside projects. Its
    # own agent-project sandbox, for curating notepads and building stories
    # from what it kept. hire stays read; this is the one path-gated door,
    # like packauthor's drafts dir but the whole area, and durable across runs
    # (proposals/agent-desk.md).
    agent_desk: bool = False
    # A live seat (proposals/watch-engine.md E1): it gets the `radar` door and
    # the engine may wake it. Opt-in, default off — the owner makes a seat
    # live on purpose, so the house never fills with bots doing things.
    live: bool = False
    # A document reader (proposals/agent-discourse.md, owner 2026-10-11): a
    # document card's text (pypdf, tesseract, poppler — files on this box)
    # reaches this seat as data instead of a receipt, but only while the seat
    # is a compartment on a house run — its own agent desk, read hire, not
    # live, no images or conductor (xlii/seat_caps.py document_compartment).
    reads_documents: bool = False
    # A traffic seat (proposals/porter.md guard 1): the only seat that may hold
    # a traffic card (``categories: [traffic]`` — Transmission). Its hire stays
    # read and it is never live or a conductor (guard 7); the roster refuses
    # the swing at every save (``_validate_seat``).
    traffic: bool = False
    # A cards-only plugins seat (G-sandbox review M2, 2026-10-18): its
    # plugin_call reaches its persona loadout's cards and nothing the desk
    # subscribes, and its plugin add-on is plugin_call + propose_play — no
    # draft_reply, no share_ls. Sarah and Howie hold one card; an agent_desk
    # seat is loadout-only already.
    loadout_only: bool = False
    # Keeping restock (#58): SHA-256 of the normalized stock role last
    # installed or accepted from stock (proves an older stock role vs an
    # owner edit), and the newest stock role digest the owner already saw
    # (so choosing keep/both silences the startup notice until stock changes).
    stock_role_sha: str = ""
    stock_role_seen_sha: str = ""

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "persona": self.persona or self.name,
            "cap": self.cap,
            "brain": self.brain,
            "hire": self.hire,
            "desk": self.desk,
            "lend": bool(self.lend),
        }
        if self.lane:
            d["lane"] = True
        if self.lane_cap_usd:
            d["lane_cap_usd"] = self.lane_cap_usd
        if self.conductor:
            d["conductor"] = True
        if self.plugins:
            d["plugins"] = True
        if self.images:
            d["images"] = True
        if self.packauthor:
            d["packauthor"] = True
        if self.seatbuilder:
            d["seatbuilder"] = True
        if self.doctor:
            d["doctor"] = True
        if self.selfdesk:
            d["selfdesk"] = True
        if self.agent_desk:
            d["agent_desk"] = True
        if self.live:
            d["live"] = True
        if self.reads_documents:
            d["reads_documents"] = True
        if self.traffic:
            d["traffic"] = True
        if self.loadout_only:
            d["loadout_only"] = True
        if self.role:
            d["role"] = self.role
        if self.overlay:
            d["overlay"] = self.overlay
        if self.skills:
            d["skills"] = list(self.skills)
        if self.loadout:
            d["loadout"] = self.loadout
        if self.docs:
            d["docs"] = list(self.docs)
        if self.schedule is not None:
            d["schedule"] = self.schedule
        if self.stock_role_sha:
            d["stock_role_sha"] = self.stock_role_sha
        if self.stock_role_seen_sha:
            d["stock_role_seen_sha"] = self.stock_role_seen_sha
        return d


@dataclass
class Roster:
    v: int = ROSTER_VERSION
    seats: dict[str, Seat] = field(default_factory=dict)
    max_open_house_jobs: int = DEFAULT_MAX_OPEN_HOUSE_JOBS

    @property
    def nonempty(self) -> bool:
        return bool(self.seats)

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.v,
            "seats": {name: seat.to_dict() for name, seat in sorted(self.seats.items())},
            "max_open_house_jobs": self.max_open_house_jobs,
        }


def roster_path() -> Path:
    return global_config_dir() / ROSTER_FILE


def _scan_forbidden_keys(obj: Any, path: str = "") -> None:
    if isinstance(obj, dict):
        for key, val in obj.items():
            key_s = str(key)
            if key_s in _FORBIDDEN_KEYS:
                raise RosterError(
                    f"roster refuses secret key {key_s!r} at {path or 'root'}"
                )
            _scan_forbidden_keys(val, f"{path}.{key_s}" if path else key_s)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _scan_forbidden_keys(item, f"{path}[{i}]")


def _reserved_seat_name(name: str) -> bool:
    low = (name or "").strip().lower()
    if low in RESERVED_SEAT_NAMES:
        return True
    return low.endswith("__lend")


def _parse_brain(brain: str) -> None:
    from xlii.brains import BrainError, parse_brain

    try:
        parse_brain(brain)
    except BrainError as e:
        raise RosterError(str(e)) from None


_FLAG_ON = ("1", "true", "on", "yes")
_FLAG_OFF = ("", "0", "false", "off", "no")


def _flag(name: str, key: str, raw: dict) -> bool:
    """A seat flag from JSON (bool) or from `/seat edit --plugins off` (a
    string). A word that is neither on nor off is refused: ``bool("false")``
    is True, and `/seat edit news --plugins false` turned cards ON (2026-11-20)."""
    v = raw.get(key)
    if isinstance(v, str):
        word = v.strip().lower()
        if word in _FLAG_ON:
            return True
        if word in _FLAG_OFF:
            return False
        raise RosterError(f"seat {name!r}: {key} must be on or off, not {v!r}")
    return bool(v)


def _validate_seat(name: str, raw: Any) -> Seat:
    if not is_valid_name(name):
        raise RosterError(f"invalid seat name {name!r}")
    if _reserved_seat_name(name):
        raise RosterError(f"seat name {name!r} is reserved")
    if not isinstance(raw, dict):
        raise RosterError(f"seat {name!r} must be an object")
    persona = str(raw.get("persona") or name).strip() or name
    if not is_valid_name(persona):
        raise RosterError(f"seat {name!r}: invalid persona {persona!r}")
    cap = str(raw.get("cap") or "worker").strip() or "worker"
    overlay = str(raw.get("overlay") or "")
    if len(overlay) > OVERLAY_MAX_CHARS:
        # panel-hub §7.4: an overlay that tries to be a system prompt is refused
        # at save, never truncated into one.
        raise RosterError(
            f"seat {name!r}: overlay is {len(overlay)} chars — the cap is "
            f"{OVERLAY_MAX_CHARS} (a voice, not a system prompt)"
        )
    overlay = overlay.strip()
    if overlay and overlay not in VOICE_PRESETS:
        raise RosterError(
            f"seat {name!r}: overlay must be a voice preset: {', '.join(VOICE_PRESETS)}"
        )
    if cap == "owner":
        raise RosterError(f"seat {name!r}: cap 'owner' is refused")
    if cap not in VALID_CAPS:
        raise RosterError(f"seat {name!r}: cap must be worker or operator")
    hire = str(raw.get("hire") or "read").strip() or "read"
    if hire not in VALID_HIRE:
        raise RosterError(f"seat {name!r}: hire must be read or write")
    brain = str(raw.get("brain") or "pool").strip() or "pool"
    if brain not in VALID_BRAINS:
        _parse_brain(brain)
    desk = str(raw.get("desk") or "session").strip() or "session"
    if desk not in VALID_DESK and not desk.startswith("/"):
        raise RosterError(f"seat {name!r}: desk must be session, home, or a path")
    lend = _flag(name, "lend", raw)
    if lend and (hire == "write" or cap == "operator"):
        raise RosterError(
            f"seat {name!r}: lend cannot be true on write or operator seats"
        )
    lane = _flag(name, "lane", raw)
    try:
        lane_cap_usd = float(raw.get("lane_cap_usd") or 0)
    except (TypeError, ValueError):
        raise RosterError(f"seat {name!r}: lane_cap_usd must be a number") from None
    if lane_cap_usd < 0:
        raise RosterError(f"seat {name!r}: lane_cap_usd cannot be negative")
    skills_raw = raw.get("skills") or []
    if isinstance(skills_raw, str):
        skills_raw = [skills_raw]
    skills = [str(x).strip() for x in skills_raw if str(x).strip()]
    docs_raw = raw.get("docs") or []
    if isinstance(docs_raw, str):
        docs_raw = [docs_raw]
    docs = [str(x).strip() for x in docs_raw if str(x).strip()]
    traffic = _flag(name, "traffic", raw)
    live = _flag(name, "live", raw)
    conductor = _flag(name, "conductor", raw)
    if traffic:
        # porter guard 7: a seat that holds strangers' files keeps a narrow
        # palette — no shell (hire read), no radar door, no harness
        if hire != "read":
            raise RosterError(f"seat {name!r} carries traffic: its hire stays read (no shell beside a downloader)")
        if live:
            raise RosterError(f"seat {name!r} carries traffic: it is never live")
        if conductor:
            raise RosterError(f"seat {name!r} carries traffic: it is never a conductor")
    return Seat(
        name=name,
        persona=persona,
        overlay=overlay,
        role=str(raw.get("role") or "").strip(),
        skills=skills,
        loadout=str(raw.get("loadout") or "").strip(),
        docs=docs,
        schedule=raw.get("schedule"),
        cap=cap,
        brain=brain,
        hire=hire,
        desk=desk,
        lend=lend,
        lane=lane,
        lane_cap_usd=lane_cap_usd,
        conductor=conductor,
        images=_flag(name, "images", raw),
        packauthor=_flag(name, "packauthor", raw),
        seatbuilder=_flag(name, "seatbuilder", raw),
        doctor=_flag(name, "doctor", raw),
        selfdesk=_flag(name, "selfdesk", raw),
        agent_desk=_flag(name, "agent_desk", raw),
        plugins=_flag(name, "plugins", raw),
        live=live,
        reads_documents=_flag(name, "reads_documents", raw),
        traffic=traffic,
        loadout_only=_flag(name, "loadout_only", raw),
        stock_role_sha=str(raw.get("stock_role_sha") or "").strip(),
        stock_role_seen_sha=str(raw.get("stock_role_seen_sha") or "").strip(),
    )


def validate(data: Any) -> Roster:
    """Parse and validate a roster document. Raises :class:`RosterError`."""
    if not isinstance(data, dict):
        raise RosterError("roster must be a JSON object")
    _scan_forbidden_keys(data)
    try:
        version = int(data.get("v", 0))
    except (TypeError, ValueError):
        raise RosterError("roster v must be an integer") from None
    if version != ROSTER_VERSION:
        raise RosterError(f"unsupported roster version {version!r}")
    seats_raw = data.get("seats")
    if seats_raw is None:
        seats_raw = {}
    if not isinstance(seats_raw, dict):
        raise RosterError("roster seats must be an object")
    seats: dict[str, Seat] = {}
    personas_seen: dict[str, str] = {}
    for name, raw in seats_raw.items():
        name = str(name).strip()
        if name.lower() in SEAL_RESERVED_SEAT_NAMES:
            # a seat saved before the name was reserved: never fail the roster
            # over it — load it renamed (its persona kept), and say so
            import warnings

            renamed = f"{name.lower()}-seat"
            if renamed in seats_raw or renamed in seats or not isinstance(raw, dict):
                warnings.warn(f"roster: seat {name!r} wears a reserved name and {renamed!r} is taken — "
                              "skipped; rename it in roster.json", stacklevel=2)
                continue
            warnings.warn(f"roster: seat {name!r} wears a reserved name ({name} is never sealed as a seat) — "
                          f"loaded as {renamed!r}; the next save keeps that name", stacklevel=2)
            raw = {**raw, "persona": str(raw.get("persona") or name).strip() or name}
            name = renamed
        seat = _validate_seat(name, raw)
        if seat.name in seats:
            raise RosterError(f"duplicate seat {seat.name!r}")
        if seat.persona in personas_seen:
            other = personas_seen[seat.persona]
            raise RosterError(
                f"persona {seat.persona!r} already bound to seat {other!r}"
            )
        personas_seen[seat.persona] = seat.name
        seats[seat.name] = seat
    try:
        max_open = int(data.get("max_open_house_jobs", DEFAULT_MAX_OPEN_HOUSE_JOBS))
    except (TypeError, ValueError):
        max_open = DEFAULT_MAX_OPEN_HOUSE_JOBS
    return Roster(v=version, seats=seats, max_open_house_jobs=max(1, max_open))


def load_roster(path: Optional[Path] = None) -> Roster:
    """Load roster from disk. Missing file → empty roster."""
    p = path or roster_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Roster()
    except (OSError, json.JSONDecodeError) as e:
        raise RosterError(f"could not read roster: {e}") from e
    return validate(raw)


def save_roster(roster: Roster, path: Optional[Path] = None) -> None:
    p = path or roster_path()
    data = roster.to_dict()
    validate(data)
    text = json.dumps(data, indent=2) + "\n"
    write_text_atomic(p, text)


def gig_brain_name(brain: str) -> Optional[str]:
    m = _GIG_BRAIN_RE.match(brain or "")
    return m.group("name") if m else None


def _seat_for(persona_name: str, roster: Optional[Roster]) -> Optional[Seat]:
    name = (persona_name or "").strip()
    if not name:
        return None
    try:
        roster = roster if roster is not None else load_roster()
    except Exception:  # noqa: BLE001 — no roster → the caller's default brain
        return None
    return roster.seats.get(name) or next(
        (s for s in roster.seats.values() if s.persona == name), None)


def seat_brain_spec(persona_name: str, cfg: Any, *, roster: Optional[Roster] = None) -> Optional[str]:
    """The brain a seat's turn runs on — its own, or for ``pool`` the system
    agents' standard brain (``cfg.system_brain``, brains B1). ``None`` when
    *persona_name* is not a seat (Mojo, a plain persona)."""
    seat = _seat_for(persona_name, roster)
    if seat is None:
        return None
    from xlii.brains import effective_seat_brain

    return effective_seat_brain(seat.brain, cfg)


def seat_named_model(persona_name: str, *, roster: Optional[Roster] = None,
                     cfg: Any = None) -> Optional[str]:
    """The ``model:<id>`` spec a seat names on its own roster entry, else
    ``None`` — a ``pool`` seat following the standard brain is not one. Such a
    seat runs on the xAI pool or refuses; it never answers on the home brain.
    While the brain posture moves it (*cfg* given), ``None``: the pin is set
    aside, the deliberate exception of proposals/one-provider.md decision 4."""
    seat = _seat_for(persona_name, roster)
    raw = str(getattr(seat, "brain", "") or "").strip() if seat is not None else ""
    if not raw.startswith("model:"):
        return None
    if cfg is not None:
        from xlii.brain_posture import moves

        if moves(cfg, raw):
            return None
    return raw


def seat_brain_backend(persona_name: str, cfg: Any, *, roster: Optional[Roster] = None) -> Any:
    """The chat backend a seat's brain names, for a turn spoken AS that
    seat's persona: ``gig:<name>`` → that gigwork provider (raises
    :class:`xlii.chat_backend.GigError` when its key is missing — the same
    failure the seat's job gives), ``home`` → the home brain, anything else
    (``model:``, no seat) → ``None``, the caller's default. A talk turn on the
    face as a gig seat used to run on the home model silently while the badge
    named the seat's model (2026-10-03)."""
    spec = seat_brain_spec(persona_name, cfg, roster=roster)
    if spec is None:
        return None
    from xlii.brain_posture import apply_posture

    if not gig_brain_name(spec) and spec != "home":
        # model:<id> runs on xAI's plane, which no resolver sees: the
        # posture is asked here, and a pick it moves comes back as a backend
        picked = apply_posture(cfg, spec)
        if picked is not None:
            return picked
    gig = gig_brain_name(spec)
    if gig:
        from xlii.chat_backend import resolve_gig_backend

        return resolve_gig_backend(cfg, gig)
    if spec == "home":
        from xlii.chat_backend import resolve_home_backend

        return resolve_home_backend(cfg)
    return None


def seat_brain_model(persona_name: str, cfg: Any, *, roster: Optional[Roster] = None) -> Optional[str]:
    """The xAI model a seat's ``model:`` brain runs on (``latest`` resolved),
    pinned over the owner's chat tier — a seat is a standard, not the owner's
    conversation. ``None`` for gig / home brains and non-seats."""
    spec = seat_brain_spec(persona_name, cfg, roster=roster)
    if spec is None:
        return None
    from xlii.brain_posture import moves
    from xlii.brains import brain_model

    if moves(cfg, spec):
        return None                      # the posture moved the seat: no xAI model to pin
    return brain_model(spec)


def lane_open(name: str, roster: Optional[Roster] = None) -> bool:
    """True when *name*'s lane is open (proposals/seat-lanes.md L0). Fails
    closed: an unreadable roster or an unknown seat is a closed lane."""
    try:
        seat = (roster or load_roster()).seats.get(name)
    except Exception:  # noqa: BLE001 — a roster that will not load opens nothing
        return False
    return bool(seat and seat.lane)


def lendable_seats(roster: Optional[Roster] = None) -> list[str]:
    """The seats this body offers to the house's other bodies (house-team
    v2-B, proposals/seat-jids.md S3a): ``lend`` on, read hire, worker cap
    (the roster refuses lend on anything else), in name order; none while the
    house is DARK."""
    if is_dark():
        return []
    roster = roster if roster is not None else load_roster()
    return sorted(name for name, seat in roster.seats.items()
                  if seat.lend and seat.hire == "read" and seat.cap == "worker")


def is_dark() -> bool:
    """Best-effort read of ~/.config/xlii/power without importing power.py."""
    try:
        text = (global_config_dir() / "power").read_text(encoding="utf-8").strip().lower()
        return text == "dark"
    except OSError:
        return False


def seat_add(
    name: str,
    *,
    role: str = "",
    persona: str = "",
    hire: str = "read",
    brain: str = "pool",
    cap: str = "worker",
    desk: str = "session",
    create_persona_if_missing: bool = True,
    path: Optional[Path] = None,
) -> Seat:
    roster = load_roster(path)
    if name in roster.seats:
        raise RosterError(f"seat {name!r} already exists")
    seat = _validate_seat(
        name,
        {
            "persona": persona or name,
            "role": role,
            "hire": hire,
            "brain": brain,
            "cap": cap,
            "desk": desk,
            "lend": False,
        },
    )
    for other in roster.seats.values():
        if other.persona == seat.persona:
            raise RosterError(
                f"persona {seat.persona!r} already bound to seat {other.name!r}"
            )
    if create_persona_if_missing:
        from xlii.persona import Persona

        p = Persona(seat.persona)
        if not p.exists():
            create_persona(seat.persona)
    roster.seats[name] = seat
    save_roster(roster, path)
    return seat


def seat_show(name: str, *, path: Optional[Path] = None) -> Seat:
    roster = load_roster(path)
    seat = roster.seats.get(name)
    if seat is None:
        raise RosterError(f"no seat {name!r}")
    return seat


# Fields only a desk ceremony may change (a human at the console and a typed
# phrase): ``/seat lend on``, ``/seat lane on``. ``/seat edit``, a task step or
# a seat's own tool asking ``seat_edit`` for one of them is refused.
CEREMONY_FIELDS = frozenset({"lend", "lane", "lane_cap_usd"})


def seat_edit(name: str, updates: dict[str, Any], *, path: Optional[Path] = None,
              ceremony: bool = False) -> Seat:
    held = sorted(CEREMONY_FIELDS & set(updates))
    if held and not ceremony:
        raise RosterError(f"seat {name!r}: {', '.join(held)} changes only at the desk "
                          f"(/seat lend on|off, /seat lane on|off)")
    roster = load_roster(path)
    existing = roster.seats.get(name)
    if existing is None:
        raise RosterError(f"no seat {name!r}")
    merged = existing.to_dict()
    merged.update(updates)
    seat = _validate_seat(name, merged)
    for other_name, other in roster.seats.items():
        if other_name != name and other.persona == seat.persona:
            raise RosterError(
                f"persona {seat.persona!r} already bound to seat {other_name!r}"
            )
    roster.seats[name] = seat
    save_roster(roster, path)
    return seat


def seat_rm(name: str, *, path: Optional[Path] = None) -> Seat:
    from xlii.stock_seats import is_core_seat

    if is_core_seat(name):
        raise RosterError(
            f"seat {name!r} is a core seat — it ships with xlii and can't be "
            "removed; edit its role instead"
        )
    roster = load_roster(path)
    seat = roster.seats.pop(name, None)
    if seat is None:
        raise RosterError(f"no seat {name!r}")
    save_roster(roster, path)
    if path is None:
        # proposals/appster.md §6: a removed seat leaves its owned apps nowhere to live,
        # so withdraw them with the seat (unless re-homed beforehand).
        try:
            from xlii import appster_desk

            appster_desk.withdraw_seat_apps(seat.name)
        except Exception:  # noqa: BLE001 — an unreadable appster dir never blocks removing a seat
            pass
    return seat


def format_roster_list(roster: Roster) -> str:
    if not roster.seats:
        return "(no seats — empty roster)"
    lines: list[str] = []
    meter = "DARK" if is_dark() else "LIVE"
    lines.append(f"roster  {len(roster.seats)} seat(s)  house[{meter}]")
    for name in sorted(roster.seats):
        s = roster.seats[name]
        state = "idle"
        lines.append(
            f"  {name:<12} {state:<6} persona={s.persona} cap={s.cap} "
            f"hire={s.hire} brain={s.brain}"
        )
    return "\n".join(lines)


def format_seat_show(seat: Seat) -> str:
    lines = [
        f"seat {seat.name}",
        f"  persona: {seat.persona}",
        f"  cap: {seat.cap}",
        f"  hire: {seat.hire}",
        f"  brain: {seat.brain}",
        f"  desk: {seat.desk}",
        f"  lend: {seat.lend}",
        f"  lane: {'open' if seat.lane else 'closed'}"
        + (f" (cap ${seat.lane_cap_usd:g}/day)" if seat.lane and seat.lane_cap_usd else ""),
        f"  live: {'on' if seat.live else f'off (/seat edit {seat.name} --live on)'}",
        "  state: idle",
    ]
    if seat.role:
        lines.append(f"  role: {seat.role}")
    if seat.overlay:
        lines.append(f"  overlay: {seat.overlay[:72]}{'…' if len(seat.overlay) > 72 else ''}  "
                     f"({len(seat.overlay)}/{OVERLAY_MAX_CHARS} chars; /seat overlay {seat.name} to attach)")
    if seat.skills:
        lines.append(f"  skills: {', '.join(seat.skills)}")
    if seat.loadout:
        lines.append(f"  loadout: {seat.loadout}")
    if seat.schedule is not None:
        lines.append("  schedule: (stored — v2 only; never fired in v1)")
    lines.append(
        f"  island: chat/{seat.persona} (Collection only if you chat it)"
    )
    lines.append(
        "  tape: last 20 user/reply pairs on the seat palette (not tool trace)"
    )
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  @seat — a direct ask (owner, 2026-09-29)
# --------------------------------------------------------------------------- #

_TIER_LEAD = re.compile(r"^(>>[A-Za-z][A-Za-z0-9_-]*)\s+(@.*)$", re.S)
_DIRECT_ASK = re.compile(r"^@([A-Za-z0-9][A-Za-z0-9_.-]*)[\s,:]+(\S.*)$", re.S)


def direct_ask_line(text: str, *, seats: "Optional[list[str]]" = None) -> "Optional[str]":
    """``@dj play pink floyd`` → ``/seat run dj play pink floyd``.

    A line that STARTS with ``@<seat>`` followed by an ask goes straight to
    that roster seat — the reliable /seat run path, no routing through Mojo
    (whose reflex misrouted asks the DJ then ran fine by hand). The kernel's
    one rule for it, so every surface (face, TUI, REPL) and, later, an agent
    handing work to another seat all mean the same thing by ``@name``.

    ``None`` when it isn't one: no leading ``@``, no ask after the name, or a
    name that is not a seat (an ``@`` mid-sentence, or ``@someone`` who isn't
    on the roster, stays ordinary text). Seat names match case-insensitively."""
    raw = (text or "").strip()
    # ``>>expert @howie …`` means ``@howie >>expert …`` (brains B3): a tier
    # sigil in front of a direct ask travels with the ask.
    lead = _TIER_LEAD.match(raw)
    if lead:
        m = _DIRECT_ASK.match(lead.group(2))
        if m:
            raw = f"@{m.group(1)} {lead.group(1)} {m.group(2).strip()}"
    m = _DIRECT_ASK.match(raw)
    if not m:
        return None
    try:
        names = list(seats) if seats is not None else list(load_roster().seats)
    except Exception:  # noqa: BLE001 — no roster → nothing to address
        return None
    by_lower = {n.lower(): n for n in names}
    seat = by_lower.get(m.group(1).lower())
    if not seat:
        return None
    return f"/seat run {seat} {m.group(2).strip()}"
