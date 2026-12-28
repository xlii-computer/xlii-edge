"""``RadarPane`` — the watch engine's radar over ``radar://`` (watch-engine E1).

What is watched, one row per subject (label · kind · owner · when it
fades · why it is there), then the triggers (armed / tripped) and the last
trips. Actions **prefill** ``/watch`` lines — pin, drop, drop a trigger,
tick — so nothing writes the radar from this pane (the Commander Panel
law); a subject row opens ``radar://<SUBJECT>`` in the viewer.
"""

from __future__ import annotations

import time
from typing import Optional

from xlii.addressing import Address, Node
from xlii.addressing.builtins.radar import radar_address
from xlii.panes import NAVIGATE, PREFILL, Action, Outcome, Rendered, RenderedRow, Selection
from xlii.panes.select import select_target

_EMPTY_HINTS = (
    "(the radar is empty)",
    "Mention a name to a live seat (Biff) and it goes on; or /watch add NVDA --label Nvidia.",
    "Mail and socials: /live courier shows what Courier's cards watch, and turns them live.",
    "The watchers fetch quotes and headlines for what is here, on a timer, with no model.",
)


# A seat's live sheet: what each watcher is called on it, and the subject that
# turns it live (blank = the owner names one: a handle, a feed).
_SHEET_LABELS = {
    "bsky_dms": "Bluesky DMs", "bsky_mentions": "Bluesky mentions", "bsky_posts": "Bluesky feeds",
    "x_posts": "X timelines", "mail_inbox": "Gmail inbox", "rss_feed": "RSS feeds", "yt_videos": "YouTube",
    "news": "News", "quote": "Quotes", "filings": "Filings", "x_mentions": "X mentions",
}
_SHEET_SUBJECTS = {
    "bsky_dms": "dm:bsky", "mail_inbox": "mail:gmail", "bsky_mentions": "mention:", "x_mentions": "mention:x",
}


class RadarPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="radar")
        self._seat = ""                                  # radar://seat/<name>: that seat's live sheet
        self._sheet: list[dict] = []
        self._on_demand: list[str] = []
        self._social_on = True
        self._entries: list[dict] = []
        self._triggers: list[dict] = []
        self._trips: list[dict] = []
        self._leaves: list[tuple[str, str]] = []     # (kind, id) in row order: ("entry", NVDA) · ("trigger", t-…)
        self._sel: int = 0
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        target = str(self._address.target or "")
        self._seat = target[5:].strip() if target.startswith("seat/") else ""
        self._reload()
        self._sel = 0
        anchor = ""
        if select:
            try:
                anchor = Address.parse(str(select)).anchor if "://" in str(select) else ""
            except Exception:  # noqa: BLE001
                anchor = ""
        target = select_target(select, self._address)
        if anchor:
            for i, (kind, ident) in enumerate(self._leaves):
                if kind == "trigger" and ident == anchor:
                    self._sel = i
                    return
        if target:
            for i, (_kind, ident) in enumerate(self._leaves):
                if ident == target or ident == target.upper():
                    self._sel = i
                    break

    def _reload(self) -> None:
        if self._seat:
            self._reload_sheet()
            return
        from xlii.watch_engine import load_radar
        from xlii.watch_triggers import list_trips, load_triggers

        self._entries = sorted(load_radar(), key=lambda e: str(e.get("subject") or ""))
        self._triggers = load_triggers()
        self._trips = list_trips(since=time.time() - 7 * 86400)[-5:]
        self._leaves = ([("entry", str(e["subject"])) for e in self._entries]
                        + [("trigger", str(t["id"])) for t in self._triggers])
        self._sel = min(self._sel, max(0, len(self._leaves) - 1))
        try:
            from xlii.watch_calendar import events, render_lines

            now = time.time()
            self._calendar = render_lines(events(now=now, back_days=0, ahead_days=60), now=now, limit=6)
        except Exception:  # noqa: BLE001 — the calendar rows are a courtesy
            self._calendar = []

    def _reload_sheet(self) -> None:
        """A seat's live sheet (2026-11-08, Courier): one row per watcher its
        cards can run — what it watches, how often, when it last looked, today's
        count against its cap, or why it is not live — then the cards it only
        reads on demand. Rows fill /watch lines; nothing here writes the radar."""
        from xlii.watch_engine import (
            SOURCES, allowed_kinds, keyed_missing, load_radar, load_stamp, source_settings,
        )
        from xlii.watch_triggers import load_triggers

        try:
            from xlii.persona import Persona
            from xlii.seat_room import parse_loadout_plugins

            cards = list(parse_loadout_plugins(Persona(self._seat).loadout()))
        except Exception:  # noqa: BLE001 — an unreadable persona shows no cards, never a crash
            cards = []
        try:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001
            cfg = None
        self._social_on = "social" in allowed_kinds(cfg)
        radar = load_radar()
        triggers = load_triggers()
        watched_cards = set()
        sheet = []
        for src in SOURCES.values():
            if src.plugin not in cards:
                continue
            watched_cards.add(src.plugin)
            enabled, every, cap = source_settings(cfg, src)
            subjects = [e for e in radar
                        if e.get("kind") == src.kind and (src.accepts is None or src.accepts(e))]
            mine = [e for e in subjects if e.get("owner") == self._seat
                    or any(t.get("owner") == self._seat and t.get("subject") == e.get("subject") for t in triggers)]
            stamp = load_stamp(src.name)
            sheet.append({
                "source": src.name, "card": src.plugin, "every": every, "cap": cap, "enabled": enabled,
                "subjects": [str(e.get("subject")) for e in mine], "missing": keyed_missing(src),
                "last": float(stamp.get("epoch") or 0), "count": int(stamp.get("count") or 0),
                "day": str(stamp.get("day") or ""),
            })
        self._sheet = sheet
        self._on_demand = [c for c in cards if c not in watched_cards]
        self._leaves = [("source", row["source"]) for row in sheet]
        self._sel = min(self._sel, max(0, len(self._leaves) - 1))

    def _render_sheet(self) -> Rendered:
        self._reload_sheet()
        live = sum(1 for r in self._sheet if r["subjects"] and r["enabled"])
        title = f"radar://seat/{self._seat} — live sheet · {live} live of {len(self._sheet)} watchers"
        rows: list[RenderedRow] = []
        if not self._social_on:
            rows.append(RenderedRow(text="social watching is off on this box — add \"social\" to config "
                                         "watch.kinds (e.g. [\"market\", \"social\"]) and these can go live",
                                    address="", kind="caption", tone="system"))
        if not self._sheet:
            rows.append(RenderedRow(text=f"(no watcher runs on {self._seat}'s cards)", address="", kind="caption"))
        today = time.strftime("%Y-%m-%d")
        for i, r in enumerate(self._sheet):
            label = _SHEET_LABELS.get(r["source"], r["source"])
            every = f"every {r['every'] // 60} min" if r["every"] < 3600 else f"every {r['every'] // 3600} h"
            if not r["enabled"]:
                state = "off in config (watch.sources)"
            elif r["missing"]:
                state = f"waits: key not stored ({', '.join(r['missing'])})"
            elif r["subjects"]:
                last = time.strftime("%H:%M", time.localtime(r["last"])) if r["last"] else "not yet"
                count = r["count"] if r["day"] == today else 0
                state = f"LIVE {every} · last {last} · {count}/{r['cap']} today · {', '.join(r['subjects'])}"
            else:
                state = f"not live ({every} once on) — on demand until then"
            rows.append(RenderedRow(text=f"{label:<18} {r['card']:<13} {state}",
                                    address=f"radar://seat/{self._seat}#{r['source']}", kind="leaf",
                                    selected=(i == self._sel),
                                    tone="" if r["subjects"] and r["enabled"] and not r["missing"] else "system"))
        if self._on_demand:
            rows.append(RenderedRow(text="── on demand (read when asked) ──", address="", kind="caption"))
            rows.append(RenderedRow(text=", ".join(self._on_demand), address="", kind="caption"))
        return Rendered(title=title, rows=tuple(rows), empty=False)

    def _sheet_actions(self) -> list[Action]:
        addr = f"radar://seat/{self._seat}"
        tick = Action("tick", "Check now", Outcome(PREFILL, addr, text="/watch tick --force"))
        cur = self._current()
        if cur is None:
            return [tick]
        row = next((r for r in self._sheet if r["source"] == cur[1]), None)
        if row is None:
            return [tick]
        acts: list[Action] = []
        if row["subjects"]:
            for subj in row["subjects"]:
                acts.append(Action(f"off:{subj}", f"Turn off {subj}",
                                   Outcome(PREFILL, addr, text=f"/watch rm {subj} --kind social")))
        else:
            subject = _SHEET_SUBJECTS.get(row["source"], "")
            line = f"/watch trigger add {subject} --kind social --post --repeat --owner {self._seat}"
            acts.append(Action("live", "Turn live", Outcome(PREFILL, addr, text=line)))
            acts.append(Action("live-phone", "Turn live + phone", Outcome(PREFILL, addr, text=line + " --xmpp")))
        acts.append(tick)
        return acts

    def render(self) -> Rendered:
        if self._seat:
            return self._render_sheet()
        from xlii.addressing.builtins.radar import fades
        from xlii.watch_triggers import describe

        self._reload()
        now = time.time()
        armed = sum(1 for t in self._triggers if t.get("armed", True))
        title = f"radar:// — {len(self._entries)} watched · {armed} trigger(s) armed"
        if not self._leaves:
            rows = tuple(RenderedRow(text=line, address="", kind="caption") for line in _EMPTY_HINTS)
            return Rendered(title=title, rows=rows, empty=True)
        rows: list[RenderedRow] = []
        i = 0
        for e in self._entries:
            label = f" · {e['label']}" if e.get("label") else ""
            why = f"  — {e['provenance']}" if e.get("provenance") else ""
            rows.append(RenderedRow(
                text=f"{e['subject']:<8}{label}  {e.get('kind')} · {e.get('owner')} · {fades(e, now)}{why}",
                address=radar_address(e["subject"]), kind="leaf", selected=(i == self._sel)))
            i += 1
        if self._triggers:
            rows.append(RenderedRow(text="── triggers ──", address="", kind="caption"))
        for t in self._triggers:
            state = "armed" if t.get("armed", True) else f"tripped ×{len(t.get('fired') or [])}"
            rows.append(RenderedRow(
                text=f"{t['id']}  {describe(t)}  {t.get('owner')} · {state}",
                address=radar_address(t.get("subject")) + f"#{t['id']}", kind="leaf", selected=(i == self._sel),
                tone="" if t.get("armed", True) else "system"))
            i += 1
        if getattr(self, "_calendar", None):
            rows.append(RenderedRow(text="── calendar (60d) ──", address="", kind="caption"))
            for line in self._calendar:
                rows.append(RenderedRow(text=line, address="", kind="caption"))
        if self._trips:
            rows.append(RenderedRow(text="── trips (7d) ──", address="", kind="caption"))
            for tr in self._trips:
                when = str((tr.get("row") or {}).get("fetched_at") or "")[:16]
                done = (" · task " + ("ok" if (tr.get("task") or {}).get("ok") else "failed")) if tr.get("task") else ""
                job = f" · jobs://{tr['ticket'][:8]}" if tr.get("ticket") else ""
                rows.append(RenderedRow(text=f"{when}  {tr.get('subject')}  {tr.get('note')}{done}{job}",
                                        address="", kind="caption"))
        return Rendered(title=title, rows=tuple(rows), empty=False)

    def _current(self) -> Optional[tuple[str, str]]:
        return self._leaves[self._sel] if self._leaves else None

    def selection(self) -> Selection:
        cur = self._current()
        if cur is None:
            return Selection(node=None)
        if self._seat:
            return Selection(node=Node(address=f"radar://seat/{self._seat}#{cur[1]}", name=cur[1], kind="leaf",
                                       extra={"type": "radar", "row": "source"}))
        kind, ident = cur
        subject = ident if kind == "entry" else next(
            (str(t.get("subject")) for t in self._triggers if t["id"] == ident), "")
        address = radar_address(subject) if kind == "entry" else radar_address(subject) + f"#{ident}"
        return Selection(node=Node(address=address, name=ident, kind="leaf",
                                   extra={"type": "radar", "row": kind}))

    def actions(self) -> list[Action]:
        """The selection's own verb comes first — both hosts run actions()[0]
        on Enter: Open for a subject, Drop trigger for a trigger."""
        if self._seat:
            return self._sheet_actions()
        tick = Action("tick", "Tick now", Outcome(PREFILL, "radar://", text="/watch tick --force"))
        add = Action("add", "+ watch", Outcome(PREFILL, "radar://", text="/watch add "))
        cur = self._current()
        if cur is None:
            return [add, tick]
        kind, ident = cur
        acts: list[Action] = []
        if kind == "entry":
            e = next((x for x in self._entries if x["subject"] == ident), {})
            addr = radar_address(ident)
            ekind = str(e.get("kind") or "market")
            kind_flag = "" if ekind == "market" else f" --kind {ekind}"
            acts.append(Action("open", "Open", Outcome(NAVIGATE, address=addr)))
            if not e.get("pinned"):
                acts.append(Action("pin", "Pin", Outcome(PREFILL, addr, text=f"/watch add {ident}{kind_flag} --pin")))
            if ekind == "market":
                acts.append(Action("trigger", "+ trigger",
                                   Outcome(PREFILL, addr, text=f"/watch trigger add {ident} --cross ")))
                acts.append(Action("chart", "Chart", Outcome(PREFILL, addr, text=f"/watch chart {ident}")))
            acts.append(Action("drop", "Drop", Outcome(PREFILL, addr, text=f"/watch rm {ident}{kind_flag}")))
        else:
            subject = next((str(t.get("subject")) for t in self._triggers if t["id"] == ident), "")
            acts.append(Action("drop", "Drop trigger",
                               Outcome(PREFILL, radar_address(subject) + f"#{ident}", text=f"/watch trigger rm {ident}")))
            if subject:
                acts.append(Action("open", "Open subject", Outcome(NAVIGATE, address=radar_address(subject))))
        acts.extend([add, tick])
        return acts

    def handle(self, key: str) -> bool:
        if not self._leaves:
            return False
        if key == "down":
            self._sel = min(self._sel + 1, len(self._leaves) - 1)
            return True
        if key == "up":
            self._sel = max(self._sel - 1, 0)
            return True
        if key == "home":
            self._sel = 0
            return True
        if key == "end":
            self._sel = len(self._leaves) - 1
            return True
        return False

    def select_index(self, i: int) -> bool:
        if 0 <= i < len(self._leaves):
            self._sel = i
            return True
        return False
