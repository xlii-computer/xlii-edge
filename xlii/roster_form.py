"""The roster as a wall of seat cards (proposals/face-panels-modern.md F0).

Owner 2026-11-01: "its one thing to see 'howie'.. but it should show what
howie has in his head real quick too … lets make it webby interactive instead
of dull" and "does it have a jid, etc?".

One card per seat: its look, its name and the first line of its role, pills
for its brain, hire and hands, a phone strip (address, presence, lane,
contact QR, lend), and what's in its head (F1: prompt, role, voice, skills,
docs, cards, desk, router lanes). A closed ``srcdoc`` form like the catalog form: every
button **prefills** the line (DESIGN 3.1), except the voice preset, which
applies in place from a closed list (``RosterPane.apply_value``). A lane still opens through
``/seat lane on`` and its typed phrase; nothing here writes the roster. The
TUI keeps ``RosterPane``'s row list: it never reads ``Rendered.form``.
"""

from __future__ import annotations

import base64
import hashlib
import html as _h
import json
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Optional

REV = "roster3"
_ROLE_MAX = 140
_ICON_MAX = 128
_PROMPT_LINES = 6
_PROMPT_MAX = 520
_TEXT_MAX = 280

# The hands a seat wears, in the order the pills show them (Seat field, label).
HANDS = (
    ("images", "images"), ("plugins", "cards"), ("conductor", "conductor"),
    ("traffic", "traffic"), ("live", "live"), ("agent_desk", "desk"),
    ("doctor", "doctor"), ("seatbuilder", "seat builder"), ("packauthor", "pack author"),
)


@dataclass(frozen=True)
class SeatCard:
    name: str
    role: str = ""
    brain: str = "pool"
    hire: str = "read"
    hands: tuple[str, ...] = ()
    system: bool = False
    icon: str = ""                       # data: URI, or "" for the mark
    jid: str = ""
    presence: str = ""                   # free · busy · benched · the house is dark
    lane: bool = False
    lane_cap: float = 0.0
    lend: bool = False
    qr: str = ""                         # contact QR, PNG base64
    qr_why: str = ""                     # why there is no QR yet
    # what's in its head (F1)
    persona: str = ""
    prompt: str = ""                     # the persona prompt's first lines
    role_full: str = ""
    voice: str = ""                      # code_overlay.VOICE_PRESETS key, or ""
    skills: tuple[str, ...] = ()
    docs: tuple[str, ...] = ()
    cards: tuple[str, ...] = ()          # plugin cards its persona's loadout holds
    desk: str = ""
    router: str = ""                     # a conductor's router: "on · lanes …", "off", or ""
    # the work strip (F3): what runs it when nobody is talking to it
    watching: str = ""                   # "5 subjects · news every 30m, quote every 15m"
    triggers: tuple[str, ...] = ()       # armed triggers it owns: "AAPL → brief"
    job: str = ""                        # the claimed ticket it is on right now
    receipts: tuple[tuple[str, str, str, str], ...] = ()   # (when, status, model, spend)


@dataclass(frozen=True)
class Wall:
    cards: tuple[SeatCard, ...]
    meter: str = "LIVE"
    extra: dict = field(default_factory=dict)


def _first_line(text: str) -> str:
    line = " ".join((text or "").strip().split())
    for stop in (". ", "! ", "? "):
        i = line.find(stop)
        if 0 < i < _ROLE_MAX:
            return line[: i + 1]
    return line if len(line) <= _ROLE_MAX else line[: _ROLE_MAX - 1].rstrip() + "…"


@lru_cache(maxsize=64)
def _icon_uri(path: str, mtime_ns: int) -> str:
    """A small PNG data URI for a card (the cut size, else shrunk in memory)."""
    del mtime_ns                                 # part of the cache key only
    try:
        import io

        from PIL import Image

        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail((_ICON_MAX, _ICON_MAX))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001 — an unreadable icon is the mark
        return ""


def _seat_icon(name: str) -> str:
    try:
        from xlii.seat_look import _icon_files

        icon, _derived, sizes = _icon_files(name)
    except Exception:  # noqa: BLE001 — no look is the mark
        return ""
    fits = sorted(n for n in sizes if n <= _ICON_MAX)
    path = sizes[fits[-1]] if fits else icon
    if path is None:
        return ""
    try:
        return _icon_uri(str(path), path.stat().st_mtime_ns)
    except OSError:
        return ""


@lru_cache(maxsize=64)
def _qr_png(uri: str) -> str:
    from xlii.pairing_gate import qr_png_b64

    return qr_png_b64(uri) or ""


def _brain_pill(spec: str, cfg: Any, brain_label: Any) -> str:
    """What the brain pill says: the model that actually answers. A ``pool``
    seat rides the house's standard brain, so it reads ``pool → <model>``."""
    if brain_label is None:
        return spec or "pool"
    try:
        from xlii.brains import KIND_POOL, effective_seat_brain

        raw = (spec or "").strip() or KIND_POOL
        label = brain_label(effective_seat_brain(raw, cfg), cfg)
        if raw == KIND_POOL:
            return f"pool → {label.split('→')[-1].strip()}"
        return label
    except Exception:  # noqa: BLE001 — the spec as written
        return spec or "pool"


def _prompt_excerpt(persona: str) -> str:
    """The persona prompt's first lines, after its front matter."""
    try:
        from xlii.persona import Persona

        text = Persona(persona).prompt_path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001 — no prompt file: nothing to show
        return ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        text = text[end + 4:] if end > 0 else text
    lines = [ln.rstrip() for ln in text.strip().splitlines() if ln.strip()][:_PROMPT_LINES]
    out = "\n".join(lines)
    return out if len(out) <= _PROMPT_MAX else out[: _PROMPT_MAX - 1].rstrip() + "…"


def _held_cards(persona: str) -> tuple[str, ...]:
    try:
        from xlii.persona import Persona
        from xlii.seat_room import parse_loadout_plugins

        return tuple(parse_loadout_plugins(Persona(persona).loadout()))
    except Exception:  # noqa: BLE001 — an unreadable loadout holds no cards
        return ()


def _router_line(name: str, conductor: bool, cfg: Any) -> str:
    if not conductor or cfg is None:
        return ""
    try:
        from xlii.coding_router import load_config

        rc = load_config(cfg)
    except Exception:  # noqa: BLE001
        return ""
    if name not in rc.seats:
        return "off"
    return "on" + (f" · lanes {', '.join(rc.lanes)}" if rc.lanes else "")


def _clip(text: str, n: int = _TEXT_MAX) -> str:
    t = (text or "").strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


_RECEIPTS_PER_SEAT = 3
_RECEIPT_SCAN = 400


def _every(seconds: int) -> str:
    s = int(seconds or 0)
    if s and s % 3600 == 0:
        return f"{s // 3600}h"
    if s and s % 60 == 0:
        return f"{s // 60}m"
    return f"{s}s"


def _watching_by_seat() -> dict[str, str]:
    """Radar subjects each seat owns, with how often their sources check."""
    try:
        from xlii.watch_engine import SOURCES, load_radar

        radar = load_radar()
    except Exception:  # noqa: BLE001 — no radar: nothing watched
        return {}
    by: dict[str, dict[str, Any]] = {}
    for entry in radar:
        owner = str(entry.get("owner") or "").strip()
        if not owner:
            continue
        slot = by.setdefault(owner, {"n": 0, "kinds": set()})
        slot["n"] += 1
        slot["kinds"].add(str(entry.get("kind") or ""))
    out: dict[str, str] = {}
    for owner, slot in by.items():
        cadence = [f"{src.name} every {_every(src.every_s)}" for src in SOURCES.values() if src.kind in slot["kinds"]]
        out[owner] = f"{slot['n']} subject{'s' if slot['n'] != 1 else ''}" + (f" · {', '.join(cadence)}" if cadence else "")
    return out


def _triggers_by_seat() -> dict[str, list[str]]:
    try:
        from xlii.watch_triggers import load_triggers

        triggers = load_triggers()
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, list[str]] = {}
    for t in triggers:
        if not t.get("armed"):
            continue
        owner = str(t.get("owner") or "").strip()
        if owner:
            out.setdefault(owner, []).append(f"{t.get('subject') or '?'} → {t.get('action') or '?'}")
    return out


def _board(cfg: Any) -> Any:
    from xlii.farm import job_board_root
    from xlii.job_board import JobBoard

    return JobBoard(job_board_root(cfg))


def _jobs_by_seat(cfg: Any) -> dict[str, str]:
    try:
        claimed = _board(cfg).list_claimed()
    except Exception:  # noqa: BLE001 — an unreadable board is no work
        return {}
    return {str(t.assignee): _first_line(t.task) for t in claimed if getattr(t, "assignee", "")}


def _when(iso: str) -> str:
    try:
        from datetime import datetime

        return datetime.fromisoformat(iso).astimezone().strftime("%b %d %H:%M")
    except (TypeError, ValueError):
        return ""


def _receipts_by_seat(cfg: Any) -> dict[str, list[tuple[str, str, str, str]]]:
    """Each seat's newest receipts from the board's done lane: when, status,
    the model that served, what it spent (blank when unpriced)."""
    try:
        done = _board(cfg).done_dir
        files = sorted(done.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:_RECEIPT_SCAN]
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, list[tuple[str, str, str, str]]] = {}
    for f in files:
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        seat = str((doc.get("ticket") or {}).get("assignee") or "")
        if not seat or len(out.get(seat, [])) >= _RECEIPTS_PER_SEAT:
            continue
        brain = doc.get("brain") or {}
        usd = doc.get("spent_usd")
        out.setdefault(seat, []).append((
            _when(str(doc.get("finished_at") or "")), str(doc.get("status") or ""),
            str(brain.get("model") or "") if isinstance(brain, dict) else "",
            f"${float(usd):.2f}" if isinstance(usd, (int, float)) else "",
        ))
    return out


def build_wall(roster: Any = None, cfg: Any = None) -> Wall:
    """Read everything a card shows. Each source fails soft: a missing ledger,
    look or presence leaves that part of the card blank, never the wall."""
    from xlii.roster import is_dark, load_roster
    from xlii.stock_seats import is_core_seat

    roster = roster or load_roster()
    if cfg is None:
        try:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001 — no config: no addresses, no presence
            cfg = None
    try:
        from xlii.brains import brain_label
    except Exception:  # noqa: BLE001
        brain_label = None  # type: ignore[assignment]
    presence: dict[str, tuple[str, str]] = {}
    state_dir = None
    if cfg is not None:
        try:
            from xlii.seat_mouths import states

            presence = states(cfg)
        except Exception:  # noqa: BLE001 — presence is a nicety
            presence = {}
        try:
            from xlii.jid_house import seat_state_dir

            state_dir = seat_state_dir()
        except Exception:  # noqa: BLE001
            state_dir = None
    hired = sorted(n for n in roster.seats if not is_core_seat(n))
    system = sorted(n for n in roster.seats if is_core_seat(n))
    watching = _watching_by_seat()
    triggers = _triggers_by_seat()
    jobs = _jobs_by_seat(cfg) if cfg is not None else {}
    receipts = _receipts_by_seat(cfg) if cfg is not None else {}
    cards: list[SeatCard] = []
    for name in hired + system:
        s = roster.seats[name]
        jid = qr = qr_why = pres = ""
        if cfg is not None:
            try:
                from xlii.jid_house import seat_contact, seat_jid, seat_localpart

                jid = seat_jid(cfg, name)
                if jid:
                    pres = presence.get(seat_localpart(cfg, name), ("", ""))[1]
                    contact, qr_why = seat_contact(cfg, name, state_dir=state_dir)
                    if contact is not None:
                        qr = _qr_png(contact["uri"])
            except Exception:  # noqa: BLE001 — the phone strip is blank, not broken
                jid = jid or ""
        label = _brain_pill(s.brain, cfg, brain_label)
        cards.append(SeatCard(
            name=name, role=_first_line(s.role), brain=label or "pool", hire=s.hire,
            hands=tuple(lbl for fld, lbl in HANDS if getattr(s, fld, False)),
            system=name in system, icon=_seat_icon(name), jid=jid, presence=pres,
            lane=bool(getattr(s, "lane", False)), lane_cap=float(getattr(s, "lane_cap_usd", 0) or 0),
            lend=bool(s.lend), qr=qr, qr_why=qr_why,
            persona=s.persona or name, prompt=_prompt_excerpt(s.persona or name),
            role_full=_clip(s.role), voice=s.overlay or "", skills=tuple(s.skills), docs=tuple(s.docs),
            cards=_held_cards(s.persona or name), desk=s.desk,
            router=_router_line(name, bool(s.conductor), cfg),
            watching=watching.get(name, ""), triggers=tuple(triggers.get(name, ())),
            job=jobs.get(name, ""), receipts=tuple(receipts.get(name, ())),
        ))
    return Wall(cards=tuple(cards), meter="DARK" if is_dark() else "LIVE")


def form_spec(wall: Optional[Wall] = None) -> dict[str, Any]:
    """The ``Rendered.form`` the face paints. ``rev`` follows what the cards
    show (pictures by digest), so a seat that changes repaints and a quiet
    snapshot tick keeps the live frame."""
    wall = wall or build_wall()
    rows = [[c.name, c.role, c.brain, c.hire, list(c.hands), c.system, c.jid, c.presence, c.lane,
             c.lane_cap, c.lend, c.qr_why, hashlib.sha1(c.icon.encode()).hexdigest()[:8],
             hashlib.sha1(c.qr.encode()).hexdigest()[:8], c.persona, c.prompt, c.role_full, c.voice,
             list(c.skills), list(c.docs), list(c.cards), c.desk, c.router, c.watching, list(c.triggers),
             c.job, [list(r) for r in c.receipts]] for c in wall.cards]
    digest = hashlib.sha1(json.dumps([REV, wall.meter, rows]).encode()).hexdigest()[:12]
    return {"plugin": "roster", "action": "cards", "pane": "roster", "title": "Roster",
            "rev": f"{REV}-{digest}", "html": render_html(wall)}


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
html, body { margin: 0; }
body { font: 13px/1.45 system-ui, sans-serif; color: CanvasText; background: transparent; padding: 10px 12px 18px; }
.bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 0 0 10px; }
#filter { flex: 1 1 12rem; font: 13px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent); border-radius: 8px; padding: 7px 10px; }
.meter { font-size: 11px; opacity: .65; }
button { font: 12px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 9%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 24%, transparent); border-radius: 7px; padding: 5px 10px; }
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
h2 { font-size: 11px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; opacity: .55; margin: 18px 0 8px; }
.wall { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; align-items: start; }
.card { display: flex; flex-direction: column; gap: 8px; padding: 12px; border-radius: 12px;
  background: color-mix(in srgb, CanvasText 4%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 13%, transparent); }
.card:hover { border-color: color-mix(in srgb, CanvasText 26%, transparent); }
.card[hidden] { display: none; }
.card.system { opacity: .82; }
.card.add { align-items: center; justify-content: center; min-height: 150px; cursor: pointer;
  border-style: dashed; font-size: 14px; }
.top { display: flex; gap: 10px; align-items: center; }
.face { width: 48px; height: 48px; flex: 0 0 48px; border-radius: 10px; object-fit: cover;
  background: color-mix(in srgb, CanvasText 10%, transparent); }
.mark { display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 18px; opacity: .7; }
.name { font-size: 15px; font-weight: 650; }
.role { font-size: 12px; opacity: .75; margin-top: 2px; }
.pills { display: flex; flex-wrap: wrap; gap: 5px; }
.pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; white-space: nowrap;
  border: 1px solid color-mix(in srgb, CanvasText 20%, transparent); }
.pill.brain { background: color-mix(in srgb, #58a6ff 20%, transparent); }
.pill.write { background: color-mix(in srgb, #d29922 24%, transparent); }
.pill.hand { background: color-mix(in srgb, CanvasText 8%, transparent); }
.phone { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; font-size: 12px;
  padding: 8px 10px; border-radius: 9px; background: color-mix(in srgb, CanvasText 5%, transparent); }
.phone .k { opacity: .6; }
.phone .v { word-break: break-all; }
.dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; vertical-align: 1px;
  background: color-mix(in srgb, CanvasText 35%, transparent); }
.dot.free { background: #3fb950; } .dot.busy { background: #d29922; } .dot.off { background: #f85149; }
.acts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: auto; }
details.qr summary { cursor: pointer; font-size: 12px; opacity: .8; }
details.qr img { display: block; width: 168px; height: 168px; margin: 8px auto 2px; image-rendering: pixelated;
  background: #fff; padding: 6px; border-radius: 8px; }
.note { font-size: 11px; opacity: .6; }
.work { display: grid; grid-template-columns: 4.6rem 1fr; gap: 3px 10px; font-size: 12px;
  padding: 8px 10px; border-radius: 9px; background: color-mix(in srgb, #3fb950 7%, transparent);
  border: 1px solid color-mix(in srgb, #3fb950 22%, transparent); }
.work .k { opacity: .6; }
.work .v { min-width: 0; word-break: break-word; }
.work .rc { display: block; font: 11px ui-monospace, monospace; opacity: .85; }
.work .busy { color: #d29922; font-weight: 600; }
details.head { border-top: 1px solid color-mix(in srgb, CanvasText 10%, transparent); padding-top: 6px; }
details.head > summary { cursor: pointer; font-size: 12px; font-weight: 600; opacity: .85; }
.mind { display: grid; grid-template-columns: 4.6rem 1fr; gap: 6px 10px; margin-top: 8px; font-size: 12px; }
.mind .k { opacity: .6; padding-top: 2px; }
.mind .v { min-width: 0; }
.mind pre { margin: 0; white-space: pre-wrap; word-break: break-word; font: 11.5px/1.45 ui-monospace, monospace;
  padding: 7px 9px; border-radius: 8px; background: color-mix(in srgb, CanvasText 6%, transparent); }
.mind .chips { display: flex; flex-wrap: wrap; gap: 4px; }
.mind .chip { font-size: 11px; padding: 1px 7px; border-radius: 6px; background: color-mix(in srgb, CanvasText 8%, transparent); }
.mind .edit { background: none; border: 0; padding: 0 0 0 6px; font-size: 11px; opacity: .7; text-decoration: underline; }
.mind .edit:hover { opacity: 1; background: none; }
.mind select { font: 12px inherit; color: inherit; background: color-mix(in srgb, CanvasText 8%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent); border-radius: 6px; padding: 3px 6px; }
.empty { opacity: .7; }
"""

_JS = """
(function () {
  function post(msg) { window.parent.postMessage(msg, "*"); }
  document.addEventListener("click", function (e) {
    var s = e.target.closest("[data-seed]");
    if (s) { post({ type: "xlii-prefill", text: s.getAttribute("data-seed") }); return; }
    var p = e.target.closest("[data-pane]");
    if (p) { post({ type: "xlii-open-pane", pane: p.getAttribute("data-pane") }); }
  });
  document.addEventListener("change", function (e) {
    var v = e.target.closest("select[data-set]");
    if (v) { post({ type: "xlii-catalog-set", pane: "roster", address: v.getAttribute("data-set"), value: v.value }); }
  });
  var filter = document.getElementById("filter");
  filter.addEventListener("input", function () {
    var q = (filter.value || "").trim().toLowerCase();
    Array.prototype.forEach.call(document.querySelectorAll(".card[data-text]"), function (c) {
      c.hidden = !!q && c.getAttribute("data-text").indexOf(q) < 0;
    });
  });
})();
"""


def _esc(s: Any) -> str:
    return _h.escape("" if s is None else str(s), quote=True)


def _presence_dot(p: str) -> str:
    cls = "free" if p == "free" else "busy" if p == "busy" else "off" if p else ""
    return f'<span class="dot {cls}"></span>'


def _chips(items: tuple[str, ...], empty: str) -> str:
    if not items:
        return f'<span class="note">{_esc(empty)}</span>'
    return '<span class="chips">' + "".join(f'<span class="chip">{_esc(i)}</span>' for i in items) + "</span>"


def _edit(seed: str, label: str = "edit") -> str:
    return f'<button type="button" class="edit" data-seed="{_esc(seed)}">{_esc(label)}</button>'


def _head(c: SeatCard) -> str:
    """What's in its head (F1): every Edit prefills the line, except the voice
    preset, which applies in place from a closed list (OPERATOR DECIDES,
    proposals/face-panels-modern.md)."""
    import shlex

    from xlii.code_overlay import VOICE_PRESETS

    n = c.name
    role_seed = (f"/seat edit {n} --role {shlex.quote(c.role_full)}"
                 if c.role_full and "\n" not in c.role_full and not c.role_full.endswith("…")
                 else f"/seat edit {n} --role ")
    opts = ['<option value=""' + ("" if c.voice else " selected") + ">none</option>"]
    opts += [f'<option value="{_esc(k)}"' + (" selected" if c.voice == k else "") + f">{_esc(k)}</option>"
             for k in VOICE_PRESETS]
    rows = [
        ("prompt", (f"<pre>{_esc(c.prompt)}</pre>" if c.prompt else '<span class="note">no prompt file</span>')
         + _edit(f"/edit --id {c.persona}", "open prompt")),
        ("role", (_esc(c.role_full) or '<span class="note">none</span>') + _edit(role_seed)),
        ("voice", f'<select data-set="roster://{_esc(n)}/voice" aria-label="voice preset">{"".join(opts)}</select>'),
        ("skills", _chips(c.skills, "none") + _edit(f"/seat edit {n} --skills ")),
        ("docs", _chips(c.docs, "none") + _edit(f"/seat edit {n} --docs ")),
        ("cards", _chips(c.cards, "none") + _edit(f"/edit --id {c.persona}", "loadout")),
        ("desk", _esc(c.desk or "session") + _edit(f"/seat edit {n} --desk ")),
        ("live", ("on" + _edit(f"/seat edit {n} --live off", "turn off"))
         if "live" in c.hands
         else ('<span class="note">off</span>' + _edit(f"/seat edit {n} --live on", "turn on"))),
    ]
    if c.router:
        rows.append(("router", _esc(c.router) + _edit(f"/seat edit {n} --router-lanes ")))
    body = "".join(f'<span class="k">{_esc(k)}</span><span class="v">{v}</span>' for k, v in rows)
    return f'<details class="head"><summary>What\'s in its head</summary><div class="mind">{body}</div></details>'


def _work(c: SeatCard) -> str:
    """The work strip (F3): only the rows a source has something for. No
    webhook row: nothing routes a webhook to a seat yet (the door feeds the
    coding loop's inbox)."""
    rows: list[tuple[str, str]] = []
    if c.job:
        rows.append(("working on", f'<span class="busy">{_esc(c.job)}</span>'))
    if c.watching:
        rows.append(("watching", _esc(c.watching)))
    if c.triggers:
        rows.append(("triggers", "<br>".join(_esc(t) for t in c.triggers[:4])
                     + (f' <span class="note">+{len(c.triggers) - 4}</span>' if len(c.triggers) > 4 else "")))
    if c.receipts:
        rows.append(("recent", "".join(
            f'<span class="rc">{_esc(" · ".join(x for x in r if x))}</span>' for r in c.receipts)))
    if not rows:
        return ""
    return '<div class="work">' + "".join(
        f'<span class="k">{_esc(k)}</span><span class="v">{v}</span>' for k, v in rows) + "</div>"


def _card(c: SeatCard) -> str:
    n = _esc(c.name)
    face = (f'<img class="face" alt="" src="{_esc(c.icon)}">' if c.icon.startswith("data:image/")
            else f'<div class="face mark">{_esc(c.name[:1].upper())}</div>')
    pills = [f'<span class="pill brain" title="brain">{_esc(c.brain)}</span>',
             f'<span class="pill {"write" if c.hire == "write" else ""}" title="hire">{_esc(c.hire)}</span>']
    pills += [f'<span class="pill hand">{_esc(h)}</span>' for h in c.hands]
    if c.jid:
        lane = (f'open{f" · ${c.lane_cap:g}/day" if c.lane_cap else ""}' if c.lane else "closed")
        lane_btn = (f'<button type="button" data-seed="/seat lane off {n}">Close lane</button>' if c.lane
                    else f'<button type="button" data-seed="/seat lane on {n}">Open lane…</button>')
        phone = (f'<div class="phone"><span class="k">address</span><span class="v">{_esc(c.jid)}</span>'
                 f'<span class="k">presence</span><span class="v">{_presence_dot(c.presence)}{_esc(c.presence or "—")}</span>'
                 f'<span class="k">lane</span><span class="v">{_esc(lane)}</span>'
                 f'<span class="k">lend</span><span class="v">{"offered" if c.lend else "no"}</span></div>')
        qr = (f'<details class="qr"><summary>Show QR</summary><img alt="{n} contact QR" '
              f'src="data:image/png;base64,{_esc(c.qr)}"><div class="note">Scan in Conversations to add {n}.</div>'
              '</details>' if c.qr else f'<div class="note">{_esc(c.qr_why)}</div>' if c.qr_why else "")
        phone_acts = lane_btn
    else:
        phone = ('<div class="phone"><span class="k">address</span><span class="v">none yet</span>'
                 f'<span class="k">lend</span><span class="v">{"offered" if c.lend else "no"}</span></div>')
        qr = ""
        phone_acts = f'<button type="button" data-seed="/seat jid {n}">Give it an address</button>'
    acts = [f'<button type="button" data-seed="/chat {n}">Chat</button>',
            f'<button type="button" data-seed="/seat show {n}">Show</button>',
            f'<button type="button" data-seed="/seat edit {n} ">Edit</button>',
            phone_acts]
    if not c.system:
        acts.append(f'<button type="button" data-seed="/seat rm {n}">Remove</button>')
    text = " ".join([c.name, c.role, c.brain, c.hire, " ".join(c.hands), c.jid,
                    " ".join(c.skills), " ".join(c.cards), c.voice]).lower()
    return (f'<div class="card{" system" if c.system else ""}" data-text="{_esc(text)}">'
            f'<div class="top">{face}<div><div class="name">{n}</div>'
            f'<div class="role">{_esc(c.role) or "<span class=note>no role yet</span>"}</div></div></div>'
            f'<div class="pills">{"".join(pills)}</div>{phone}{qr}{_work(c)}{_head(c)}'
            f'<div class="acts">{"".join(acts)}</div></div>')


def render_html(wall: Wall) -> str:
    hired = [c for c in wall.cards if not c.system]
    system = [c for c in wall.cards if c.system]
    parts = [f'<!doctype html><html><head><meta charset="utf-8"><style>{_CSS}</style></head><body>',
             '<div class="bar"><input id="filter" type="search" placeholder="filter seats" autocomplete="off">',
             f'<span class="meter">{len(wall.cards)} seat(s) · house {_esc(wall.meter)}</span></div>',
             '<h2>Your seats</h2><div class="wall">',
             '<div class="card add" data-pane="seatmake" role="button" title="describe a job and stork drafts the seat">'
             '+ agent</div>']
    parts += [_card(c) for c in hired]
    parts.append("</div>")
    if not hired:
        parts.append('<p class="empty note">No hired seats yet: + agent, or /chat stork and describe the job.</p>')
    if system:
        parts.append('<h2>System agents</h2><div class="wall">')
        parts += [_card(c) for c in system]
        parts.append("</div>")
    parts.append(f"<script>{_JS}</script></body></html>")
    return "".join(parts)
