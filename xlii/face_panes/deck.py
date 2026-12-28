from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Any, Optional

from xlii.turn_events import PaneAction, PaneDeck, PaneRow, PaneState

from .sinks import (
    _FailedPane,
    _FaceInputSink,
    _FaceJobSink,
    _FaceMediaSink,
    _FaceSessionSink,
    _FaceTurnSink,
)
from .click_identity import STALE_DOCK_GEN_WINDOW, pane_action_is_stale
from .views import (
    FACE_PANE_LABELS,
    STREAM_VIEW,
    _CAPTION,
    _HTML_SLOT_PANES,
    _MAX_INLINE_IMAGE_BYTES,
    _MAX_ROWS,
    _SCHEME_TO_PANE,
    _ordered_view_ids,
    _parent_address,
    _refresh,
    _root_addresses,
    is_stream_view,
)

_FACE_HIDDEN_ACTIONS = frozenset({"open-other"})


class FaceDeck:
    """The face's pane deck: one Dock, two *visual* slots.

    Dock slots are mounted pane types (wiki, files, …). Visual slots ``a``/``b``
    are what the workspace shows: ``stream`` or a pane id, or empty. Same view
    cannot occupy both (no mirrors). At least one slot stays occupied — closing
    the last one puts ``stream`` there (blank desk is not a layout).
    """

    def __init__(self, server: Any) -> None:
        self._server = server  # FaceServer — state, send, submit
        self._dock: Any = None
        self._mounted_for: Optional[tuple] = None  # the pane set the dock serves
        self._dock_gen: int = 0  # bumps when _ensure_dock constructs a new Dock
        self._slot_gen: int = 0  # bumps on every occupancy emit
        self._click_trace: list[dict[str, Any]] = []
        self._sent_deck = False  # a non-empty deck is on the client's screen
        self._slot_a: Optional[str] = STREAM_VIEW
        self._slot_b: Optional[str] = None
        self._slot_focus: str = "a"
        self._viewer_address: Optional[str] = None  # last PDF opened in the sticky viewer
        self._form_address: Optional[str] = None  # pluginform://plugin/action
        self._form_seed: dict = {}
        self._taskmake_address: Optional[str] = None
        self._pluginmake_address: Optional[str] = None
        self._hire_return_slot: Optional[str] = None
        self._hire_pending = False
        # panel-hub H2: the slot the tape lent to a panel opened from the hub.
        self._takeover: Optional[dict[str, str]] = None
        self._slot_pin: dict[str, bool] = {"a": False, "b": False}
        self._slot_touch: dict[str, float] = {"a": 0.0, "b": 0.0}
        self._stream_replies: int = 0
        self._counted_job_ids: set[str] = set()
        # V6 pane-open spans: click / server-recv / mounted / snapshot-built.
        # Attached once on the pane_deck that finishes the open; tests read
        # last_open_span. pane_ms is diagnostic (which slot paid during build).
        self._open_span: Optional[dict[str, Any]] = None
        self.last_open_span: Optional[dict[str, Any]] = None
        self._span_nests = 0

    # ---------------------------------------------------------------- state

    @property
    def _state(self) -> Any:
        return self._server.state

    @staticmethod
    def _epoch_ms() -> int:
        return time.time_ns() // 1_000_000

    @staticmethod
    def _span_click_ms(value: Any) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            return 0
        # Date.now() epoch-ms. Reject seconds / garbage.
        if n < 1_000_000_000_000 or n > 9_999_999_999_999:
            return 0
        return n

    def _begin_open_span(
        self, pane_id: str, *, span_id: str = "", t_click: Any = 0,
    ) -> None:
        pid = (pane_id or "").strip()
        if not pid:
            return
        self._open_span = {
            "pane": pid,
            "span_id": str(span_id or ""),
            "t_click": self._span_click_ms(t_click),
            "t_recv": self._epoch_ms(),
            "t_mounted": 0,
            "t_built": 0,
            "pane_ms": {},
        }

    def _mark_span_mounted(self) -> None:
        span = self._open_span
        if span and not span.get("t_mounted"):
            span["t_mounted"] = self._epoch_ms()

    def _drop_open_span(self) -> None:
        self._open_span = None

    def _finish_open_span(
        self, payload: dict[str, Any], *, consume: bool = True,
    ) -> dict[str, Any]:
        span = self._open_span
        if not span:
            return payload
        span["t_built"] = self._epoch_ms()
        if not span.get("t_mounted"):
            span["t_mounted"] = span["t_built"]
        out = dict(span)
        if isinstance(span.get("pane_ms"), dict):
            out["pane_ms"] = dict(span["pane_ms"])
        self.last_open_span = out
        if consume:
            self._open_span = None
        payload = dict(payload)
        payload["open_span"] = out
        return payload

    def _is_home_surface(self) -> bool:
        st = self._state
        if getattr(st, "scratch", False):
            return True
        name = getattr(getattr(st, "project", None), "name", "") or ""
        return str(name).startswith("scratch/")

    def _declared_view_ids(self) -> list[str]:
        """Views this pack offers: declared panes + QL ``pane:`` doors + extras.

        Scratch/home always keeps ``projects`` / ``home`` so the switch door
        still mounts when the active pack is chat. ``/panel`` extras stay
        sticky until the next pack switch.
        """
        from xlii.workbench import pack_pane_ids

        ids = list(pack_pane_ids(getattr(self._state, "workbench", None)))
        if self._is_home_surface():
            for must in ("projects", "home"):
                if must not in ids:
                    ids.append(must)
        for extra in getattr(self, "_sticky_panes", ()) or ():
            if extra and extra not in ids:
                ids.append(extra)
        allow = self._phone_allow()
        if allow is not None:
            for must in allow:
                if must not in ids:
                    ids.append(must)
            ids = [pid for pid in ids if pid in allow]
        return ids

    def _workbench_panes(self) -> tuple:
        """Active pack views the dock mounts (catalog minus sticky viewers).

        PDF / makers / off-pack canvas attach after mount so adding them
        does not rebuild (and reset) explorer/git/…
        """
        from xlii.workbench import pack_pane_ids

        pack = set(pack_pane_ids(getattr(self._state, "workbench", None)))
        out = []
        for pid in self._declared_view_ids():
            if pid == "pdf" or pid in _HTML_SLOT_PANES:
                continue
            if pid == "canvas" and pid not in pack:
                continue
            out.append(pid)
        return tuple(out)

    def _roots(self) -> dict[str, str]:
        return _root_addresses(self._state)

    def sync_pack(self, *, force: bool = False) -> bool:
        """If the active pack name changed, drop sticky extras and evict slots.

        First bind only records the pack — ``ensure_pane`` extras (config,
        history, ``/panel``) must survive that. A later switch, or
        ``force=True`` from set_workbench / home / land, evicts. Returns True
        when slots/catalog should refresh.
        """
        pack = getattr(getattr(self._state, "workbench", None), "name", "") or ""
        prev = getattr(self, "_pack_key", None)
        if not force and prev == pack:
            return False
        changed = prev is not None and prev != pack
        self._pack_key = pack
        if not force and not changed:
            return False
        self._sticky_panes = []
        self._viewer_address = None
        self._form_address = None
        self._mounted_for = None
        self.constrain_slots_to_pack()
        return True

    def _phone_allow(self) -> Optional[frozenset[str]]:
        """None on the desk. On the phone glass, the D2 pane cut."""
        if getattr(self._server, "view_posture", "desk") != "phone":
            return None
        from xlii.serve_face.glass import phone_pane_allow

        preview = getattr(self._server, "glass_grant_mode", "full") == "preview"
        return phone_pane_allow(preview=preview)

    def available(self) -> bool:
        """True when the active workbench type mounts any panes at all."""
        roots = self._roots()
        return any(name in roots for name in self._workbench_panes())

    def ensure_pane(self, pane_id: str) -> bool:
        """Force *pane_id* into the next dock mount (Home join / open_pane)."""
        pid = (pane_id or "").strip()
        if pid == "pdf":
            if not self._viewer_address:
                return False
            sticky = getattr(self, "_sticky_panes", None)
            if sticky is None:
                sticky = []
                self._sticky_panes = sticky
            if "pdf" not in sticky:
                sticky.append("pdf")
            self._ensure_dock()
            return True
        if pid in _HTML_SLOT_PANES:
            sticky = getattr(self, "_sticky_panes", None)
            if sticky is None:
                sticky = []
                self._sticky_panes = sticky
            if pid not in sticky:
                sticky.append(pid)
            self._ensure_dock()
            return True
        if pid == "canvas":
            sticky = getattr(self, "_sticky_panes", None)
            if sticky is None:
                sticky = []
                self._sticky_panes = sticky
            if "canvas" not in sticky:
                sticky.append("canvas")
            self._ensure_dock()
            self._attach_canvas()
            return True
        if not pid or pid not in self._roots():
            return False
        # Invalidate mount key so _ensure_dock rebuilds with the extra slot.
        extra = list(self._workbench_panes())
        if pid not in extra:
            # Sticky extras for this face session (join even if pack is chat).
            sticky = getattr(self, "_sticky_panes", None)
            if sticky is None:
                sticky = []
                self._sticky_panes = sticky
            if pid not in sticky:
                sticky.append(pid)
                # New slot — dock must remount. Already-packed panes (home,
                # files, git, …) must not rebuild git status / vfs on every
                # /panel click.
                self._mounted_for = None
        return True

    def slot_tuple(self) -> tuple[str, str, str]:
        """``(slot_a, slot_b, focus)`` — empty string means closed."""
        return (self._slot_a or "", self._slot_b or "", self._slot_focus or "a")

    def slot_catalog(self) -> list[dict[str, str]]:
        """Dropdown: live stream + other open project tapes + Home Hub + panes.

        Home is not a stream. Open folders stay listed until that tape is closed.
        """
        self.sync_pack()
        live_label = "Home Stream"
        live_id = ""
        opener = getattr(self._server, "live_stream_row", None)
        try:
            row = opener() if callable(opener) else None
        except Exception:
            row = None
        if row:
            live_label = str(row.get("label") or row.get("name") or "stream")
            live_id = str(row.get("id") or "")
        rows = [
            {"id": STREAM_VIEW, "label": live_label},
        ]
        seen = {STREAM_VIEW}
        extra = getattr(self._server, "open_streams", None)
        try:
            others = list(extra()) if callable(extra) else []
        except Exception:
            others = []
        for s in others:
            sid = str(s.get("id") or "")
            if not sid or sid == live_id:
                continue
            vid = f"stream:{sid}"
            if vid in seen:
                continue
            rows.append({"id": vid, "label": str(s.get("label") or s.get("name") or sid)})
            seen.add(vid)
        # panel-hub H6: no "Home Hub" row — the hub is the sidebar (F2), never
        # a slot view. Picking it here was one of the roads to a third panel.
        seen.add("home")
        roots = self._roots()
        skip_engine = {"artifacts"}  # pile is Attachments; not a user door
        for pid in _ordered_view_ids(self._declared_view_ids()):
            if pid in seen or pid in skip_engine:
                continue
            if pid not in FACE_PANE_LABELS and pid not in roots:
                continue
            rows.append({"id": pid, "label": FACE_PANE_LABELS.get(pid, pid)})
            seen.add(pid)
        return rows

    def pane_catalog(self) -> list[dict[str, str]]:
        """Keep menu — talk-side tray, not stream tapes.

        Home Stream / Home Hub live on Xlii. Project switch lives on Project.
        Lab doors (files/git/plans) live on Project; jobs/tasks/skills on Tools.
        """
        skip = {STREAM_VIEW, "home", "projects"}
        return [
            r for r in self.slot_catalog()
            if r["id"] not in skip and not str(r["id"]).startswith("stream:")
        ]

    def constrain_slots_to_pack(self) -> None:
        """Drop slot occupants the new pack does not offer. Last slot → stream."""
        allowed = {r["id"] for r in self.slot_catalog()}
        changed = False
        for slot in ("a", "b"):
            view = self._slot_get(slot)
            if view and view not in allowed and not str(view).startswith("stream:"):
                self._slot_put(slot, None)
                changed = True
        a, b = self._slot_a, self._slot_b
        if not a and not b:
            self._slot_a = STREAM_VIEW
            self._slot_focus = "a"
            changed = True
        elif not a and b:
            self._slot_focus = "b"
        elif a and not b:
            self._slot_focus = "a"
        if changed:
            self._emit_slots()

    def _slot_get(self, slot: str) -> Optional[str]:
        return self._slot_a if slot == "a" else self._slot_b

    def _slot_put(self, slot: str, view: Optional[str]) -> None:
        if view == "home":
            view = None  # H6: the Home pane never occupies a face slot
        if not view:
            # A vacated slot cannot stay pinned — the pin binds to the CONTENT
            # being kept there. A stale pin on an empty slot made placement
            # refuse "both pinned" with one side visibly blank.
            self._slot_pin[slot] = False
        if slot == "a":
            self._slot_a = view
        else:
            self._slot_b = view

    def _emit_slots(self) -> None:
        a, b, focus = self.slot_tuple()
        pane = ""
        if focus == "b" and b and not is_stream_view(b):
            pane = b
        elif a and not is_stream_view(a):
            pane = a
        elif b and not is_stream_view(b):
            pane = b
        self._open_pane_id = pane or None
        self._slot_gen += 1
        try:
            hub = self.hub_catalog()
        except Exception:  # noqa: BLE001 — the hub rows are advisory chrome
            hub = []
        try:
            self._server.send({
                "type": "slot_state",
                "a": a, "b": b, "focus": focus,
                "pin_a": bool(self._slot_pin.get("a")),
                "pin_b": bool(self._slot_pin.get("b")),
                "slot_gen": self._slot_gen,
                "dock_gen": self._dock_gen,
                "hub": hub,  # panel-hub H2: the one door to browse, same HOME_CATALOG
            })
            self._server.send({"type": "pane_focus", "pane": pane})
            self._server.send(self._server.chrome_state())
        except Exception:  # noqa: BLE001
            pass

    def _norm_stream(self, view: str) -> str:
        """``stream:<live-id>`` is the live tape — same occupant as ``stream``."""
        v = (view or "").strip()
        if not v.startswith("stream:"):
            return v
        live = ""
        fn = getattr(self._server, "live_stream_id", None)
        try:
            live = str(fn() or "") if callable(fn) else ""
        except Exception:
            live = ""
        if live and v == f"stream:{live}":
            return STREAM_VIEW
        return v

    def remap_streams(self, prev_id: str, new_id: str) -> None:
        """Clicking a peeked tape enters it. Menu switch does not move slots.

        The peeked slot becomes live ``stream``. The other live tape parks as
        ``stream:<prev>``. Leaving Home (no prev stream) leaves that other
        slot empty (H6: the hub is the sidebar, not a filler pane).
        """
        prev_id = (prev_id or "").strip()
        new_id = (new_id or "").strip()
        if not new_id or prev_id == new_id:
            return
        incoming = f"stream:{new_id}"
        target = None
        for slot in ("a", "b"):
            if (self._slot_get(slot) or "") == incoming:
                target = slot
                break
        if target is None:
            return
        for slot in ("a", "b"):
            v = self._slot_get(slot) or ""
            if slot == target:
                self._slot_put(slot, STREAM_VIEW)
            elif v == STREAM_VIEW:
                # Leaving Home with no previous tape: the slot goes EMPTY.
                # It used to fill with the Home pane — panel-hub H6: the hub
                # is the sidebar, never a slot's filler (the third panel).
                self._slot_put(slot, f"stream:{prev_id}" if prev_id else None)
        self._slot_focus = target
        self._emit_slots()

    def _touch_slot(self, slot: str) -> None:
        slot = "b" if str(slot).strip().lower() == "b" else "a"
        self._slot_touch[slot] = time.monotonic()

    def toggle_slot_pin(self, slot: str) -> bool:
        slot = "b" if str(slot).strip().lower() == "b" else "a"
        if not self._slot_pin.get(slot) and not self._slot_get(slot):
            # Nothing there to keep — pinning an empty slot would be the same
            # stale-pin trap as closing a pinned one.
            self._emit_slots()
            return False
        self._slot_pin[slot] = not self._slot_pin.get(slot, False)
        self._emit_slots()
        return True

    def stream_mounted(self) -> bool:
        return is_stream_view(self._slot_a or "") or is_stream_view(self._slot_b or "")

    def note_submitted_command(self, text: str) -> None:
        if (text or "").strip().startswith("/seat add"):
            self._hire_pending = True
        # panel-hub H1: asking while a panel is open folds it back — one
        # ``↩ <panel>`` row lands on the tape BEFORE the user turn. Commands
        # (slash / shell) act; only an ask folds.
        if self._is_ask(text):
            self._fold_back_focused_panel()
        elif self._is_lookup(text):
            # A lookup's ↩ row goes AFTER its answer (owner, 2026-10-01): read
            # it, then one click back to the panel. The input loop flushes it
            # once the command has written its output.
            self._lookup_fold = self._focused_panel_view()
        # panel-hub H2: whatever was typed, the tape comes back so the answer
        # (or the command's output) is visible — a question is never answered
        # behind a panel. The ↩ row above is the only trace an ask leaves.
        if (text or "").strip():
            self.restore_tape()

    # ------------------------------------------------ panel-hub H2: takeover

    def hub_catalog(self) -> list[dict[str, Any]]:
        """The hub's rows for the sidebar / drawer — HOME_CATALOG, cut to the
        phone glass when on it, each flagged ``open`` when a slot shows it."""
        from xlii.home_catalog import HOME_CATALOG

        allow = self._phone_allow()
        a, b, _focus = self.slot_tuple()
        rows: list[dict[str, Any]] = []
        for e in HOME_CATALOG:
            pane = str(getattr(e, "pane", "") or "")
            if allow is not None and pane != STREAM_VIEW and pane not in allow:
                continue
            if pane == STREAM_VIEW:
                is_open = is_stream_view(a) or is_stream_view(b)
            else:
                is_open = bool(pane) and pane in (a, b)
            rows.append({
                "label": str(e.label), "slug": str(e.slug), "address": str(e.target),
                "section": str(getattr(e, "section", "") or ""),
                "hint": str(getattr(e, "hint", "") or ""),
                "pane": pane, "open": is_open,
                "command": e.command_line(),  # H3: the row IS its command
            })
        return rows

    def _stream_slot(self) -> Optional[str]:
        for s in ("a", "b"):
            if self._slot_get(s) == STREAM_VIEW:
                return s
        return None

    def open_from_hub(self, address: str) -> bool:
        """A hub row: resolve the address through the same alias tables
        ``/panel <word>`` uses (H3 — the row IS its command), then take over
        the tape (``open_panel``). A stream row gives the tape back."""
        from xlii.face_panes.views import pane_for_panel_command
        from xlii.home_catalog import entry_for_address

        addr = (address or "").strip()
        if addr in (STREAM_VIEW, "home://stream") or addr.startswith("stream://"):
            return self.restore_tape() or self.reveal_stream_evicting_unpinned()
        entry = entry_for_address(addr) if addr else None
        pid = pane_for_panel_command(entry.command_line()) if entry is not None else ""
        if not pid or pid in (STREAM_VIEW, "home"):
            return False
        return self.open_panel(pid)

    def open_panel(self, pid: str, *, span_id: str = "", t_click: Any = 0) -> bool:
        """The road into a panel — the owner's (``/panel``, the menus, F-keys,
        chips, pills) and an agent door's alike (panel-hub H2 → H6): the panel
        TAKES OVER the tape's slot, temporarily. Opening writes nothing to the
        tape. The tape comes back on the next submitted input (``restore_tape``,
        with H1's ↩ row when it was an ask), on a collapse, or on ◂ back at the
        panel's root. No visible unpinned tape (both slots panes, or the tape
        pinned) → today's placement beside it (``open_pane``). Internal
        listing + form flows keep their own placement and never come here."""
        pid = (pid or "").strip()
        if not pid or pid == STREAM_VIEW:
            return self.restore_tape() or self.reveal_stream_evicting_unpinned()
        if pid == "home":
            return self.open_pane(pid, span_id=span_id, t_click=t_click)   # the hub (H6)
        allow = self._phone_allow()
        if allow is not None and pid not in allow:
            try:
                self._server.send({"type": "error",
                                   "message": f"pane {pid!r} is not on the phone glass"})
            except Exception:  # noqa: BLE001
                pass
            return False
        slot = self._stream_slot()
        if slot is not None and self._slot_pin.get(slot):
            # the owner pinned the tape — "keep this here": the panel goes beside it
            return self.open_pane(pid, span_id=span_id, t_click=t_click)
        if slot is None:
            # No tape on screen. A panel already holds the tape's slot (a
            # takeover in progress): the next panel REPLACES it there, and the
            # takeover carries on — never a second column beside it (themes →
            # config → install node made three columns with the hub,
            # 2026-09-28). No takeover either (the owner closed the tape):
            # the focused unpinned pane is replaced. Both slots pinned → the
            # old placement, which refuses.
            slot = self._takeover_slot() or self._replace_slot()
            if slot is None:
                return self.open_pane(pid, span_id=span_id, t_click=t_click)
        other = "b" if slot == "a" else "a"
        if self._slot_get(other) == pid:
            self._slot_focus = other  # already up beside the tape: just look at it
            self._emit_slots()
            return True
        if self._slot_get(slot) == pid:
            self._slot_focus = slot   # already the panel on show
            self._emit_slots()
            return True
        if not self.ensure_pane(pid):
            self._emit_slots()
            return False
        self._ensure_dock()
        if self._dock is None:
            return False
        tk = getattr(self, "_takeover", None)
        if self._slot_get(slot) == STREAM_VIEW or (tk and tk.get("slot") == slot):
            self._takeover = {"slot": slot, "pane": pid}   # the tape still comes back here
        self._slot_put(slot, pid)
        self._slot_focus = slot
        self._emit_slots()
        self.send_snapshot()
        return True

    def _takeover_slot(self) -> Optional[str]:
        """The slot a live takeover holds — its pane still there, not pinned."""
        tk = getattr(self, "_takeover", None)
        if not tk:
            return None
        slot = tk.get("slot", "")
        if slot in ("a", "b") and self._slot_get(slot) == tk.get("pane") and not self._slot_pin.get(slot):
            return slot
        return None

    def _replace_slot(self) -> Optional[str]:
        """With no tape and no takeover: the focused unpinned pane's slot,
        else any unpinned pane's slot — a panel replaces a panel, it does not
        add a column."""
        order = [self._slot_focus] if self._slot_focus in ("a", "b") else []
        order += [s for s in ("a", "b") if s not in order]
        for s in order:
            if self._slot_get(s) and not self._slot_pin.get(s):
                return s
        return None

    def restore_tape(self) -> bool:
        """Give the tape its slot back after a hub takeover. ``False`` when
        there was no takeover, or the user already moved that slot on."""
        tk = getattr(self, "_takeover", None)
        if not tk:
            return False
        self._takeover = None
        slot, pid = tk.get("slot", ""), tk.get("pane", "")
        if slot not in ("a", "b") or self._slot_get(slot) != pid:
            return False
        if self.stream_mounted():
            self._slot_put(slot, None)  # the tape is already showing next door
            self._slot_focus = self._stream_slot() or ("b" if slot == "a" else "a")
        else:
            self._slot_put(slot, STREAM_VIEW)
            self._slot_focus = slot
        self._emit_slots()
        return True

    # ------------------------------------------------ panel-hub H1: fold-back

    def _is_ask(self, text: str) -> bool:
        t = (text or "").lstrip()
        if not t or t.startswith("/") or t.startswith("!") or t.startswith("?>"):
            return False
        if t.startswith("?"):
            return True  # a question to the code agent, either posture
        return getattr(self._server, "posture", "code") == "chat"  # bare talk

    # read-only lookups are a question in command form: like an ask, they
    # leave the ↩ row so the panel they came from is one click away
    # (Commands → Describe, owner 2026-09-30)
    _LOOKUP_VERBS = frozenset({"/describe", "/man"})

    def _is_lookup(self, text: str) -> bool:
        t = (text or "").strip()
        return bool(t) and t.split(maxsplit=1)[0].lower() in self._LOOKUP_VERBS

    def _panel_view_open(self, slot: str) -> str:
        """The pane id a visual slot shows, or ``""`` for stream / peek / hub / empty."""
        v = self._slot_get(slot) or ""
        if not v or is_stream_view(v) or v == "home":
            return ""
        return v

    def _panel_address(self, pane_id: str) -> str:
        """The address the hub opens *pane_id* at — a pointer H0 can reopen."""
        try:
            from xlii.home_catalog import HOME_CATALOG

            for entry in HOME_CATALOG:
                if getattr(entry, "pane", "") == pane_id and getattr(entry, "target", ""):
                    return str(entry.target)
        except Exception:  # noqa: BLE001
            pass
        root = (self._roots() or {}).get(pane_id)
        return str(root) if root else f"{pane_id}://"

    def _fold_back_view(self, view: str) -> bool:
        pid = (view or "").strip()
        if not pid or is_stream_view(pid) or pid == "home":
            return False
        fold = getattr(self._server, "panel_fold_back", None)
        if not callable(fold):
            return False
        try:
            return bool(fold(self._panel_address(pid)))
        except Exception:  # noqa: BLE001 — the tape row never blocks the action
            return False

    def _focused_panel_view(self) -> str:
        slot = self._slot_focus if self._slot_focus in ("a", "b") else "b"
        pid = self._panel_view_open(slot)
        if not pid:
            other = "b" if slot == "a" else "a"
            pid = self._panel_view_open(other)
        return pid

    def _fold_back_focused_panel(self) -> bool:
        pid = self._focused_panel_view()
        return self._fold_back_view(pid) if pid else False

    def flush_lookup_fold(self) -> bool:
        """Write the ↩ row a lookup held back, now that its answer is on the
        tape. No held lookup → nothing."""
        pid = getattr(self, "_lookup_fold", "") or ""
        self._lookup_fold = ""
        return self._fold_back_view(pid) if pid else False

    def finish_hire_flow_if_pending(self, ok: bool) -> None:
        if not self._hire_pending:
            return
        self._hire_pending = False
        if not ok:
            return
        slot = self._hire_return_slot
        if not slot:
            return
        from xlii.panes.dock import NAVIGATE, Outcome

        self._dispatch(slot, Outcome(NAVIGATE, address="roster://"))
        self._hire_return_slot = None

    def bump_stream_reply_if_needed(self, ok: bool) -> int:
        if not ok or self.stream_mounted():
            return self._stream_replies
        self._stream_replies += 1
        return self._stream_replies

    def note_finished_jobs(self, job_ids: Any) -> int:
        """Count newly finished jobs on the same pill as turn_done replies."""
        if self.stream_mounted():
            return self._stream_replies
        counted = self._counted_job_ids
        for jid in job_ids or ():
            key = str(jid or "").strip()
            if not key or key in counted:
                continue
            counted.add(key)
            self._stream_replies += 1
        return self._stream_replies

    def clear_stream_replies(self) -> None:
        self._stream_replies = 0

    def _refuse_both_pinned(self) -> None:
        try:
            self._server.send({
                "type": "meta_message",
                "level": "warn",
                "text": "both panes pinned — unpin one",
            })
        except Exception:  # noqa: BLE001
            pass
        self._emit_slots()

    def reveal_stream_evicting_unpinned(self) -> bool:
        if self.stream_mounted():
            self.clear_stream_replies()
            return True
        unpinned = self._unpinned_pane_slots()
        if not unpinned:
            self._refuse_both_pinned()
            return False
        self.set_slot(unpinned[0][1], STREAM_VIEW)
        self.clear_stream_replies()
        return True

    def _unpinned_pane_slots(
        self, *, avoid: str = "", exclude_view: str = ""
    ) -> list[tuple[float, str]]:
        avoid = (avoid or "").strip().lower()
        exclude_view = (exclude_view or "").strip()
        candidates: list[tuple[float, str]] = []
        for s in ("a", "b"):
            if s == avoid or self._slot_pin.get(s):
                continue
            v = self._slot_get(s) or ""
            if exclude_view and v == exclude_view:
                continue
            if v and not is_stream_view(v):
                candidates.append((self._slot_touch.get(s, 0.0), s))
        candidates.sort()
        return candidates

    def _pick_unpinned_slot(self, *, avoid: str = "") -> Optional[str]:
        candidates = self._unpinned_pane_slots(avoid=avoid)
        return candidates[0][1] if candidates else None

    def set_slot(
        self, slot: str, view: str, *, span_id: str = "", t_click: Any = 0,
    ) -> bool:
        """Assign *view* (``stream`` / ``stream:<id>`` / pane id / ``""``) to a|b."""
        slot = "b" if str(slot).strip().lower() == "b" else "a"
        self._touch_slot(slot)
        view = self._norm_stream((view or "").strip())
        if not view:
            return self.close_slot(slot)
        if view == "home":
            # H6: home is the hub, not a slot view — same as open_pane("home").
            return self.open_pane(view, span_id=span_id, t_click=t_click)
        peek_id = view[7:] if view.startswith("stream:") else ""
        # D2: phone glass must cut panes server-side even for hand-rolled
        # set_slot (open_pane already checks; this closes the bypass).
        allow = self._phone_allow()
        if allow is not None and not peek_id and view != STREAM_VIEW and view not in allow:
            self._server.send({
                "type": "error",
                "message": f"pane {view!r} is not on the phone glass",
            })
            self._emit_slots()
            return False
        if peek_id:
            pass  # occupancy only — peek tapes need no pane mount
        elif view != STREAM_VIEW:
            if self._open_span is None:
                self._begin_open_span(view, span_id=span_id, t_click=t_click)
            if not self.ensure_pane(view):
                if self._open_span and self._open_span.get("pane") == view:
                    self._drop_open_span()
                self._emit_slots()
                return False
            self._mark_span_mounted()
            self.send_slot_diff(view)
        other_slot = "b" if slot == "a" else "a"
        other = self._norm_stream(self._slot_get(other_slot) or "")
        if other and view == other:
            self._emit_slots()
            return False  # no mirrors (including live stream vs stream:<same>)
        # Solo slot picking a *new* view opens the empty side (stream stays,
        # or files|wiki). Replace only when both slots are already occupied.
        cur = self._slot_get(slot)
        if not other and cur and cur != view:
            if self._slot_pin.get(slot) and not self._slot_pin.get(other_slot):
                slot = other_slot
            elif self._slot_pin.get(slot) and self._slot_pin.get(other_slot):
                self._refuse_both_pinned()
                return False
            else:
                slot = other_slot
        # Live slot dropdown → enter that tape here. The other slot keeps
        # its peek (or parks the old live if it would become a mirror).
        if peek_id and cur == STREAM_VIEW:
            if self._enter_stream_in_slot(slot, peek_id):
                return True
        self._slot_put(slot, view)
        self._coerce_live_peeks()
        # A foreign project tape is a look. Focus stays on the live room so
        # typing does not jump. Click the peek slot to enter it.
        if not peek_id:
            self._slot_focus = slot
        self._emit_slots()
        peek_now = (self._slot_get(slot) or "")
        if peek_now.startswith("stream:"):
            emit = getattr(self._server, "emit_stream_peek", None)
            if callable(emit):
                emit(slot, peek_now.split(":", 1)[1])
        if view == "home" or self._slot_a == "home" or self._slot_b == "home":
            self.send_snapshot()
        if self.stream_mounted():
            self.clear_stream_replies()
        return True

    def _enter_stream_in_slot(self, slot: str, sid: str) -> bool:
        """Make ``sid`` the live tape in *slot*. Other slot keeps its peek."""
        prev = ""
        fn = getattr(self._server, "live_stream_id", None)
        try:
            prev = str(fn() or "") if callable(fn) else ""
        except Exception:
            prev = ""
        enter = getattr(self._server, "enter_open_stream", None)
        if not callable(enter):
            return False
        # Park as a peek first so remap promotes THIS slot, not the other.
        self._slot_put(slot, f"stream:{sid}")
        if not enter(sid):
            self._slot_put(slot, STREAM_VIEW)
            return False
        self.remap_streams(prev, sid)
        self._coerce_live_peeks()
        self._slot_focus = slot
        other = "b" if slot == "a" else "a"
        ov = self._slot_get(other) or ""
        if ov.startswith("stream:"):
            emit = getattr(self._server, "emit_stream_peek", None)
            if callable(emit):
                emit(other, ov.split(":", 1)[1])
        self._emit_slots()
        return True

    def _coerce_live_peeks(self) -> None:
        """``stream:<live-id>`` is the live tape — never a second copy of it."""
        live = ""
        fn = getattr(self._server, "live_stream_id", None)
        try:
            live = str(fn() or "") if callable(fn) else ""
        except Exception:
            live = ""
        if not live:
            return
        live_peek = f"stream:{live}"
        for s in ("a", "b"):
            if (self._slot_get(s) or "") == live_peek:
                self._slot_put(s, STREAM_VIEW)
        if (self._slot_a == STREAM_VIEW and self._slot_b == STREAM_VIEW):
            keep = self._slot_focus if self._slot_focus in ("a", "b") else "a"
            other = "b" if keep == "a" else "a"
            self._slot_put(other, None)

    def swap_slots(self) -> bool:
        """Exchange slot a and b. No-op when a side is empty."""
        a, b = self._slot_a, self._slot_b
        if not a or not b:
            return False
        self._slot_a, self._slot_b = b, a
        self._slot_focus = "b" if self._slot_focus == "a" else "a"
        self._emit_slots()
        return True

    def focus_slot(self, slot: str) -> bool:
        """Click a slot. A peek tape becomes the live project (change stream)."""
        slot = "b" if str(slot).strip().lower() == "b" else "a"
        view = self._slot_get(slot) or ""
        if view.startswith("stream:"):
            sid = view.split(":", 1)[1]
            enter = getattr(self._server, "enter_open_stream", None)
            if callable(enter) and enter(sid):
                return True
        self._touch_slot(slot)
        self._slot_focus = slot
        self._emit_slots()
        return True

    def close_slot(self, slot: str) -> bool:
        """Empty a visual slot. Last occupant becomes stream (no blank desk).

        A PINNED slot refuses — pin means "keep this here", and close is the
        strongest eviction there is. Unpin first."""
        slot = "b" if str(slot).strip().lower() == "b" else "a"
        if self._slot_pin.get(slot):
            try:
                self._server.send({
                    "type": "meta_message",
                    "level": "warn",
                    "text": "pane is pinned — unpin to close",
                })
            except Exception:  # noqa: BLE001
                pass
            self._emit_slots()
            return False
        view = self._slot_get(slot) or ""
        if view.startswith("stream:"):
            drop = getattr(self._server, "forget_open_stream", None)
            if callable(drop):
                drop(view.split(":", 1)[1])
        # panel-hub H1: collapsing a panel folds it back — one ``↩`` row.
        self._fold_back_view(view)
        # panel-hub H2: collapsing the panel that took the tape's slot gives
        # the slot back to the tape (never to nothing).
        tk = getattr(self, "_takeover", None)
        if tk and tk.get("slot") == slot and view == tk.get("pane"):
            return self.restore_tape()
        other = self._slot_get("b" if slot == "a" else "a")
        if not other:
            self._slot_put(slot, STREAM_VIEW)
            self._slot_focus = slot
            self._emit_slots()
            return True
        self._slot_put(slot, None)
        self._slot_focus = "b" if slot == "a" else "a"
        self._emit_slots()
        return True

    def open_pane(
        self, pane_id: str, *, span_id: str = "", t_click: Any = 0,
    ) -> bool:
        """Mount + snapshot + put the pane in a visual slot (empty first)."""
        pid = (pane_id or "").strip()
        self._begin_open_span(pid, span_id=span_id, t_click=t_click)
        self._span_nests += 1
        try:
            return self._open_pane_inner(pid)
        finally:
            self._span_nests = max(0, self._span_nests - 1)
            if self._span_nests == 0 and self._open_span:
                self.last_open_span = dict(self._open_span)
                self._open_span = None

    def _open_pane_inner(self, pid: str) -> bool:
        if pid == "roster" and self._hire_return_slot:
            from xlii.panes.dock import NAVIGATE, Outcome

            slot = self._hire_return_slot
            self._hire_return_slot = None
            self._dispatch(slot, Outcome(NAVIGATE, address="roster://"))
            self.send_snapshot()
            return True
        if pid == "home":
            # panel-hub H6: on the face the hub IS the sidebar / drawer (H2). The
            # Home PANE in a slot was the pre-hub door and duplicated it; every
            # road to "home" now opens the hub. The TUI keeps its Home pane.
            self._drop_open_span()
            try:
                self._server.send({"type": "open_hub"})
            except Exception:
                pass  # a closed socket cannot open the hub; the next connect re-reads the state
            return True
        allow = self._phone_allow()
        if allow is not None and pid and pid not in allow:
            try:
                self._server.send({
                    "type": "error",
                    "message": f"pane {pid!r} is not on the phone glass",
                })
            except Exception:
                pass  # the refusal is a courtesy to a client that may already be gone; the pane stays cut either way
            self._drop_open_span()
            self._emit_slots()
            return False
        if pid == "taskmake":
            self._taskmake_address = "taskmake://"
        if pid == "pluginmake":
            self._pluginmake_address = "pluginmake://"
        if pid in _HTML_SLOT_PANES:
            return self._open_html_slot(pid)
        if not self.ensure_pane(pid):
            self._drop_open_span()
            self._emit_slots()
            return False
        # Same-slot navigation can leave a slot holding a FOREIGN pane
        # (keys → pluginform → back → plugins strands the keys slot showing
        # the catalog). Reopening a pane BY ID means the root: remount it
        # when the mounted scheme wandered off the slot's own.
        try:
            root = (self._roots() or {}).get(pid, "")
            mounted = self._dock.slots.get(pid) if self._dock is not None else None
            cur = getattr(getattr(mounted, "address", None), "scheme", "")
            if (root and mounted is not None and cur
                    and not str(root).startswith(cur + ":")):
                self._dock.open_address(root, slot=pid)
        except Exception:  # noqa: BLE001 — heal is best-effort; reveal still runs
            pass
        self._mark_span_mounted()
        if self._slot_a == pid:
            self.send_slot_diff(pid)
            self._slot_focus = "a"
            self._emit_slots()
            return True
        if self._slot_b == pid:
            self.send_slot_diff(pid)
            self._slot_focus = "b"
            self._emit_slots()
            return True
        if not self._slot_b:
            return self.set_slot("b", pid)
        if not self._slot_a:
            return self.set_slot("a", pid)
        target = self._slot_focus if self._slot_focus in ("a", "b") else "b"
        if self._slot_get(target) == STREAM_VIEW:
            target = "b" if target == "a" else "a"
        if self._slot_pin.get(target):
            alt = self._pick_unpinned_slot(avoid=target)
            if alt:
                target = alt
            else:
                self._refuse_both_pinned()
                return False
        return self.set_slot(target, pid)

    def close_pane(self) -> bool:
        """Close a pane-occupied visual slot (not stream). Pinned slots are
        skipped — close the closable one; all-pinned refuses via close_slot."""
        pinned_candidate = ""
        for s in (self._slot_focus, "b", "a"):
            v = self._slot_get(s)
            if v and v != STREAM_VIEW:
                if self._slot_pin.get(s):
                    pinned_candidate = pinned_candidate or s
                    continue
                return self.close_slot(s)
        if pinned_candidate:
            return self.close_slot(pinned_candidate)  # emits the refusal
        return True

    def open_scheme(self, scheme: str) -> bool:
        """Open ``scheme://`` root as a face pane (TUI doorway parity)."""
        sch = (scheme or "").strip().lower().rstrip(":/")
        pid = _SCHEME_TO_PANE.get(sch)
        if not pid:
            # Unknown scheme — try same name as slot if we have a root address.
            pid = sch if sch in self._roots() else ""
        if not pid:
            return False
        return self.open_pane(pid)

    def _ensure_dock(self) -> None:
        """(Re)build the dock when the workbench's pane set — or the address a
        slot mounts at (the explorer's root follows ``shell_cwd``) — changed."""
        self.sync_pack()
        wanted = self._workbench_panes()
        roots = self._roots()
        mountable = [n for n in wanted if n in roots]
        key = tuple((n, roots[n]) for n in mountable)
        if self._dock is not None and self._mounted_for == key:
            self._attach_pdf_viewer()
            self._attach_canvas()
            self._attach_html_panes()
            return
        from xlii.panel_views import bind_dock
        from xlii.panes.dock import Dock

        if self._dock is not None:
            # panel-hub H0: the panes about to be discarded save where they were.
            try:
                self._dock.save_views()
            except Exception:  # noqa: BLE001
                pass
        self._dock = Dock(slots=tuple(mountable) or ("_",))
        bind_dock(self._dock, getattr(self._state, "project", None))
        self._dock.set_turn_sink(_FaceTurnSink(self._server))
        self._dock.set_input_sink(_FaceInputSink(self._server))
        self._dock.set_media_sink(_FaceMediaSink(self._server))
        self._dock.set_session_sink(_FaceSessionSink(self._state, self._server))
        self._dock.set_job_sink(_FaceJobSink(self._state, self._server))
        for name in mountable:
            try:
                self._dock.open_address(roots[name], slot=name)
            except Exception as e:  # noqa: BLE001 — one bad mount must not kill the deck
                self._dock.place(name, _FailedPane(name, str(e)))
        self._dock_gen += 1
        self._mounted_for = key
        self._attach_pdf_viewer()
        self._attach_canvas()
        self._attach_html_panes()

    def save_views(self) -> int:
        """panel-hub H0: every mounted pane saves where it was (server close)."""
        dock = self._dock
        if dock is None:
            return 0
        try:
            return int(dock.save_views())
        except Exception:  # noqa: BLE001 — teardown never raises
            return 0

    def _attach_pdf_viewer(self) -> None:
        """Keep the sticky PDF slot on the dock without remounting the pack.

        Re-opens only when the slot is empty or the address changed — a
        same-file remount would reset the page.
        """
        addr = (self._viewer_address or "").strip()
        if not addr or self._dock is None:
            return
        if "pdf" not in self._dock.slot_ids:
            self._dock.add_slot("pdf")
        pane = self._dock.slots.get("pdf")
        if pane is not None and not isinstance(pane, _FailedPane):
            from xlii.addressing import Address

            try:
                want = Address.parse(addr)
                have = pane.address if hasattr(pane.address, "target") else Address.parse(str(pane.address))
                if want.scheme == have.scheme and want.target == have.target:
                    return
            except Exception:
                if str(getattr(pane, "address", "")) == addr:
                    return
        try:
            self._dock.open_address(addr, slot="pdf")
        except Exception as e:  # noqa: BLE001
            self._dock.place("pdf", _FailedPane("pdf", str(e)))

    def _attach_html_panes(self) -> None:
        """Keep sticky maker slots on the dock without remounting the pack."""
        if self._dock is None:
            return
        sticky = set(getattr(self, "_sticky_panes", ()) or ())
        roots = self._roots()
        for pid in _HTML_SLOT_PANES:
            if pid not in sticky:
                continue
            addr = roots.get(pid)
            if pid == "pluginform":
                addr = (self._form_address or "").strip()
                if not addr:
                    continue
            if pid == "taskmake":
                addr = (self._taskmake_address or "").strip() or addr
            if pid == "pluginmake":
                addr = (self._pluginmake_address or "").strip() or addr
            if pid == "keyform":
                addr = (getattr(self, "_keyform_address", "") or "").strip() or addr
            if not addr:
                continue
            if pid not in self._dock.slot_ids:
                self._dock.add_slot(pid)
            pane = self._dock.slots.get(pid)
            if pane is not None and not isinstance(pane, _FailedPane):
                if pid == "pluginform":
                    have = str(getattr(pane, "address", "") or "")
                    if have.rstrip("/") == addr.rstrip("/"):
                        if hasattr(pane, "set_seed"):
                            pane.set_seed(getattr(self, "_form_seed", None))
                        continue
                elif pid in ("taskmake", "pluginmake", "keyform"):
                    have = str(getattr(pane, "address", "") or "")
                    if have.rstrip("/") == str(addr).rstrip("/"):
                        continue
                    if hasattr(pane, "mount"):
                        try:
                            pane.mount(addr)
                            continue
                        except Exception:
                            # Mount failed — fall through to open_address,
                            # which places a _FailedPane on error.
                            pass
                else:
                    continue
            try:
                self._dock.open_address(addr, slot=pid)
            except Exception as e:  # noqa: BLE001
                self._dock.place(pid, _FailedPane(pid, str(e)))
                continue
            if pid == "pluginform":
                pane = self._dock.slots.get(pid)
                seed = getattr(self, "_form_seed", None)
                if pane is not None and hasattr(pane, "set_seed"):
                    pane.set_seed(seed)

    def _attach_canvas(self, *, select: Optional[str] = None) -> None:
        """Keep the canvas slot on the dock without remounting the pack."""
        from xlii.workbench import pack_pane_ids

        pack = set(pack_pane_ids(getattr(self._state, "workbench", None)))
        sticky = getattr(self, "_sticky_panes", ()) or ()
        if "canvas" not in pack and "canvas" not in sticky:
            return
        if self._dock is None:
            return
        if "canvas" not in self._dock.slot_ids:
            self._dock.add_slot("canvas")
        pane = self._dock.slots.get("canvas")
        if pane is None or isinstance(pane, _FailedPane):
            try:
                self._dock.open_address("canvas://", slot="canvas")
            except Exception as e:  # noqa: BLE001
                self._dock.place("canvas", _FailedPane("canvas", str(e)))
                return
            pane = self._dock.slots.get("canvas")
        if pane is None or not hasattr(pane, "mount"):
            return
        # Remount only when picking a make (reveal) or first bind. A
        # snapshot remount would reset the work to the latest make.
        if select is None and not isinstance(pane, _FailedPane):
            return
        dest = f"canvas://{select}" if select else "canvas://"
        try:
            pane.mount(dest)
        except Exception:
            # A pane that refuses the mount just leaves the canvas unattached.
            pass

    def reveal_canvas(self, path: str = "", *, keep_view: str = "") -> bool:
        """Show the canvas slot with *path* as the work (latest if empty)."""
        name = Path(path).name if path else None
        self._ensure_dock()
        if name and not self._canvas_can_show(name):
            return False                              # image-preview K3: no empty pad — nothing changed
        sticky = getattr(self, "_sticky_panes", None)
        if sticky is None:
            sticky = []
            self._sticky_panes = sticky
        if "canvas" not in sticky:
            sticky.append("canvas")
        self._attach_canvas(select=name)
        if not name:
            pane = self._dock.slots.get("canvas") if self._dock is not None else None
            node = None
            if pane is not None and hasattr(pane, "selection"):
                try:
                    node = pane.selection().node
                except Exception:
                    node = None
            name = getattr(node, "name", None)
        if name:
            self._pin_canvas_work(str(name))
        # A panel holds the tape's slot (Artifacts → On canvas): the canvas
        # replaces it there and the takeover carries on, so the tape still
        # comes back in that slot. Beside the panel it made three — panel,
        # canvas, and the tape waiting (owner, 2026-09-30). With the tape on
        # screen the canvas keeps its place beside it.
        held = self._takeover_slot()
        if held is not None and self._slot_get(held) != "canvas":
            self._takeover = {"slot": held, "pane": "canvas"}
            self._slot_put(held, "canvas")
            self._slot_focus = held
            self._emit_slots()
        else:
            self._reveal_view("canvas", keep_view=keep_view)
        self.send_snapshot()
        return True

    def _canvas_can_show(self, name: str) -> bool:
        """Whether the pad would hold *name*: a throwaway pad from the dock's
        own registry (the one seam the face has into the panes) resolves it
        the way the real one does — the desk's store, then the attachments —
        and touches nothing: the mounted pad keeps what the owner put there."""
        try:
            make = self._dock.pane_factory("canvas") if self._dock is not None else None
            if make is None:
                return True
            probe = make()
            probe.mount(f"canvas://{name}")
            return probe.selection().node is not None
        except Exception:  # noqa: BLE001 — a pad that cannot say is opened as before
            return True

    def _pin_canvas_work(self, name: str) -> None:
        """Chip + locker: the canvas make is a held attachment, not just a picture."""
        name = (name or "").strip()
        if not name:
            return
        addr = name if "://" in name else f"canvas://{name}"
        pin = getattr(self._server, "pin_canvas_work", None)
        if callable(pin):
            try:
                pin(addr)
                return
            except Exception:
                # Direct pin unavailable — fall through to the hook path below.
                pass
        hf = getattr(self._server, "handle_focus", None)
        if callable(hf):
            try:
                hf({"address": addr, "once": False, "quiet": True})
            except Exception:
                # Both pin paths failed — the work item stays unpinned.
                pass

    # ---------------------------------------------------------------- wire out

    def snapshot(self) -> PaneDeck:
        """The whole strip as one wire event (re-projection = refresh)."""
        self._ensure_dock()
        wb = getattr(self._state, "workbench", None)
        panes: list[PaneState] = []
        pane_ms: dict[str, int] = {}
        time_slots = self._open_span is not None
        for slot_id, pane in self._dock.slots.items():
            if pane is None:
                continue
            if time_slots:
                t0 = time.perf_counter()
                panes.append(self._project(slot_id, pane))
                pane_ms[slot_id] = int((time.perf_counter() - t0) * 1000)
            else:
                panes.append(self._project(slot_id, pane))
        if time_slots and self._open_span is not None:
            self._open_span["pane_ms"] = pane_ms
        posture = getattr(self._server, "view_posture", "desk") or "desk"
        allow = self._phone_allow()
        if allow is not None:
            panes = [p for p in panes if p.id in allow]
            panes = [self._phone_ro(p) for p in panes]
        return PaneDeck(
            workbench=getattr(wb, "name", "chat"), panes=panes, posture=posture,
            dock_gen=self._dock_gen,
        )

    def _phone_ro(self, pane: PaneState) -> PaneState:
        if pane.id != "git":
            return pane
        from xlii.serve_face.glass import GIT_RO_ACTIONS

        acts = [a for a in (pane.actions or []) if a.name in GIT_RO_ACTIONS]
        return PaneState(
            id=pane.id, title=pane.title, rows=pane.rows, actions=acts,
            empty=pane.empty, note=pane.note,
            image_b64=pane.image_b64, image_alt=pane.image_alt, form=pane.form,
            pane_iid=pane.pane_iid,
        )

    def _project(self, slot_id: str, pane: Any) -> PaneState:
        if isinstance(pane, _FailedPane):
            return PaneState(
                id=slot_id, title=slot_id, empty=True, note=pane.note,
                pane_iid=str(id(pane)),
            )
        try:
            _refresh(pane)
            if hasattr(pane, "set_block"):
                other = self._other_visual_view() if slot_id == "home" else ""
                pane.set_block(other)
            rendered = pane.render()
            rows = [
                PaneRow(
                    text=r.text, address=r.address, kind=r.kind,
                    selected=r.selected, accent=r.accent, tone=r.tone,
                    choices=[
                        {"value": str(c[0]), "label": str(c[1] if len(c) > 1 else c[0])}
                        for c in (getattr(r, "choices", ()) or ())
                    ],
                    value=str(getattr(r, "value", "") or ""),
                )
                for r in rendered.rows[:_MAX_ROWS]
            ]
            # "Open in other pane" is the two-column desk's verb; on the face a
            # panel sits over the tape and a second column is the confusion the
            # takeover model removed (punch-list item 9). The TUI keeps it.
            actions = [PaneAction(name=a.name, label=a.label) for a in pane.actions()
                       if a.name not in _FACE_HIDDEN_ACTIONS]
            image_b64 = ""
            image_alt = ""
            media = getattr(rendered, "media", None)
            if media is not None:
                raw_b64 = getattr(media, "b64", "") or ""
                if raw_b64 and len(raw_b64) <= (_MAX_INLINE_IMAGE_BYTES * 4) // 3 + 8:
                    image_b64 = raw_b64
                    image_alt = getattr(media, "caption", "") or ""
            form = getattr(rendered, "form", None)
            if form is not None and not isinstance(form, dict):
                form = None
            return PaneState(id=slot_id, title=rendered.title, rows=rows,
                             actions=actions, empty=rendered.empty,
                             image_b64=image_b64, image_alt=image_alt,
                             form=form, pane_iid=str(id(pane)))
        except Exception as e:  # noqa: BLE001 — a render hiccup degrades one pane
            return PaneState(id=slot_id, title=slot_id, empty=True,
                             note=f"{type(e).__name__}: {e}",
                             pane_iid=str(id(pane)))

    def send_slots(self) -> None:
        """The slot occupancy + the hub's rows, for a fresh client.

        ``slot_state`` (and the hub rows riding it, panel-hub H2) otherwise
        goes out only on a slot CHANGE — a face that connected and pressed F2
        before any change opened an empty sidebar (2026-09-27). Connect sends
        it once; the client handles same-occupancy state idempotently."""
        self._emit_slots()

    def send_snapshot(self) -> None:
        """Project the deck onto the wire.

        A workbench with no panes normally sends nothing (a plain ``chat``
        session is byte-identical to today), but once a deck HAS been shown
        the client must be told to clear it — switching back to ``chat``
        otherwise leaves the previous workbench's strip on screen forever.
        So: empty deck exactly once, on the transition."""
        from xlii.ws_protocol import serialize_event

        consume = self._span_nests == 0
        if not self.available():
            # Switching to a pane-less type (/workbench chat) must TAKE the strip
            # down: send one empty deck, but only when a deck is up — a face that
            # connects on a chat workbench stays byte-identical to the pre-B1 one.
            if not self._sent_deck:
                return
            self._sent_deck = False
            self._dock = None
            self._mounted_for = None
            wb = getattr(self._state, "workbench", None)
            try:
                payload = serialize_event(
                    PaneDeck(workbench=getattr(wb, "name", "chat"), panes=[]))
                self._server.send(self._finish_open_span(payload, consume=consume))
            except Exception:  # noqa: BLE001 — chrome must never kill a turn/connect
                self._drop_open_span()
            return
        try:
            payload = serialize_event(self.snapshot())
            self._server.send(self._finish_open_span(payload, consume=consume))
            self._sent_deck = True
        except Exception:  # noqa: BLE001 — chrome must never kill a turn/connect
            self._drop_open_span()

    def send_slot_diff(self, pane_id: str) -> None:
        """Project one pane onto the wire. Untouched slots are not rebuilt.

        Additive ``diff: true`` on ``pane_deck`` (not a new event type). The
        client merges the row and skips re-rendering the other slot. Falls
        back to a full snapshot when the dock has no such pane.
        """
        from xlii.ws_protocol import serialize_event

        pid = (pane_id or "").strip()
        if not pid:
            self.send_snapshot()
            return
        raw = None if self._dock is None else self._dock.slots.get(pid)
        if raw is None:
            self._ensure_dock()
            raw = None if self._dock is None else self._dock.slots.get(pid)
        if raw is None:
            self.send_snapshot()
            return
        t0 = time.perf_counter()
        pane = self._project(pid, raw)
        if self._open_span is not None:
            self._open_span["pane_ms"] = {
                pid: int((time.perf_counter() - t0) * 1000),
            }
        wb = getattr(self._state, "workbench", None)
        posture = getattr(self._server, "view_posture", "desk") or "desk"
        allow = self._phone_allow()
        if allow is not None:
            if pid not in allow:
                self.send_snapshot()
                return
            pane = self._phone_ro(pane)
        try:
            payload = serialize_event(PaneDeck(
                workbench=getattr(wb, "name", "chat"), panes=[pane],
                posture=posture,
            ))
            payload["diff"] = True
            consume = self._span_nests == 0
            self._server.send(self._finish_open_span(payload, consume=consume))
            self._sent_deck = True
        except Exception:  # noqa: BLE001 — chrome must never kill a turn/connect
            self._drop_open_span()

    # ---------------------------------------------------------------- wire in

    def handle(self, msg: dict[str, Any]) -> None:
        """One inbound ``pane_action``: {pane, op: select|key|action, …}."""
        if not self.available():
            self._server.send({"type": "error",
                               "message": "the active workbench has no panes"})
            return
        self._ensure_dock()
        slot = str(msg.get("pane") or "")
        op = str(msg.get("op") or "")
        allow = self._phone_allow()
        if allow is not None and slot not in allow:
            self._server.send({"type": "error",
                               "message": f"pane {slot!r} is not on the phone glass"})
            return
        if allow is not None and slot == "git" and op == "action":
            from xlii.serve_face.glass import GIT_RO_ACTIONS

            name = str(msg.get("name") or "")
            if name not in GIT_RO_ACTIONS:
                self._server.send({
                    "type": "error",
                    "message": "git is read-only on the phone glass",
                })
                return
        pane = self._dock.slots.get(slot)
        live_iid = "" if pane is None else str(id(pane))
        if pane_action_is_stale(
            msg.get("dock_gen"), self._dock_gen, msg.get("pane_iid"), live_iid,
        ):
            self._click_trace.append({
                "window": STALE_DOCK_GEN_WINDOW,
                "send_dock_gen": msg.get("dock_gen"),
                "live_dock_gen": self._dock_gen,
                "send_pane_iid": str(msg.get("pane_iid") or ""),
                "live_pane_iid": live_iid,
                "pane": slot,
                "op": op,
            })
            self._click_trace = self._click_trace[-24:]
            # Click was aimed at a previous Dock instance. Re-project; do not
            # run select/enter against the freshly-mounted pane (empty
            # selection → default outcome that reads as close).
            self.send_snapshot()
            return
        if pane is None:
            self._server.send({"type": "error", "message": f"no pane {slot!r}"})
            return
        if hasattr(pane, "_on_async_update"):
            pane._on_async_update = self.send_snapshot
        try:
            if op == "select":
                self._op_select(pane, msg)
            elif op == "key":
                self._op_key(slot, pane, str(msg.get("key") or ""))
            elif op == "action":
                self._op_action(slot, pane, str(msg.get("name") or ""))
            elif op == "set":
                fn = getattr(pane, "apply_value", None)
                if callable(fn):
                    fn(str(msg.get("address") or ""), str(msg.get("value") or ""))
            else:
                self._server.send({"type": "error",
                                   "message": "pane_action op must be select|key|action|set"})
                return
        except NotImplementedError as e:
            self._server.send({"type": "meta_message", "level": "warn",
                               "text": f"not on the face yet: {e}"})
        except Exception as e:  # noqa: BLE001 — a bad op degrades to a meta note
            self._server.send({"type": "meta_message", "level": "error",
                               "text": f"pane {slot}: {type(e).__name__}: {e}"})
        pop = getattr(pane, "pop_wire", None)
        if callable(pop):
            ev = pop()
            if ev:
                try:
                    self._server.send(ev)
                except Exception:
                    # Best-effort — the snapshot below refreshes the client.
                    pass
        self.send_snapshot()
        # Config cycle (side/width) is often Enter, not the Cycle button.
        # Push chrome after every pane op so the dock actually moves.
        self._push_chrome()

    def _push_chrome(self) -> None:
        try:
            send = getattr(self._server, "send", None)
            chrome = getattr(self._server, "chrome_state", None)
            if callable(send) and callable(chrome):
                send(chrome())
        except Exception:
            # Chrome push is advisory: a detached client re-reads the state
            # when it reconnects.
            pass

    def _op_select(self, pane: Any, msg: dict[str, Any]) -> None:
        idx = msg.get("index")
        select_index = getattr(pane, "select_index", None)
        if select_index is not None and idx is not None:
            # `index` is the RENDERED row, but select_index() counts only
            # SELECTABLE rows — panes interleave caption dividers ("─ Staged
            # (2)"), so the raw index would pick the wrong file. Translate by
            # skipping captions, and ignore a click on a caption itself.
            rows = pane.render().rows
            i = int(idx)
            if not (0 <= i < len(rows)) or rows[i].kind == _CAPTION:
                return
            select_index(sum(1 for r in rows[:i] if r.kind != _CAPTION))
            return
        address = str(msg.get("address") or "")
        if not address and idx is not None:
            # Pane without select_index: map the row index through the
            # projection (pane-agnostic), then use the reconstruct hook.
            rows = pane.render().rows
            if 0 <= int(idx) < len(rows):
                address = rows[int(idx)].address
        if address:
            # The reconstruct hook: same mount, new selection (state-ownership).
            pane.mount(pane.address, select=address)

    def _op_key(self, slot: str, pane: Any, key: str) -> None:
        """Local nav; an Enter the pane declines runs its primary action.

        The Dock surface's rule (``tui/dock_surface.py`` ``_route``): Enter on a leaf
        is not local navigation, so it falls through to ``actions()[0]`` — otherwise
        double-clicking a file only selects it and never opens/views it."""
        if pane.handle(key):
            return
        if (
            key == "back"
            and slot == "roster"
            and getattr(getattr(pane, "address", None), "scheme", "") == "seatmake"
        ):
            # Same-slot hire stuffs the form into the roster dock slot.
            # Face chrome ▸ back must remount the list, not walk to home.
            from xlii.panes.dock import NAVIGATE, Outcome

            self._dispatch(slot, Outcome(NAVIGATE, address="roster://"))
            return
        if (
            key == "back"
            and slot == "keys"
            and getattr(getattr(pane, "address", None), "scheme", "")
            in ("keyform", "pluginform")
        ):
            # Same-slot door: keys → a store form. Back returns to the slot
            # list — never the form's OWN parent (pluginform walks to the
            # plugins catalog and strands the slot; 2026-09-21).
            from xlii.panes.dock import NAVIGATE, Outcome

            self._dispatch(slot, Outcome(NAVIGATE, address="keys://"))
            return
        if key == "back" and self._close_viewer_slot(slot):
            return
        if key == "back":
            parent = _parent_address(pane.address)
            if parent is not None:
                self._dock.open_address(str(parent), slot=slot, focus=True)
                return
            # Scheme root → the TAPE (panel-hub H6). Back used to walk to the
            # Home pane, a second copy of the hub beside the sidebar. Bottoming
            # out now collapses the panel: a takeover gives the tape its slot
            # back, a side panel closes — either way H1's ↩ row is the trace.
            vis = "a" if self._slot_a == slot else "b" if self._slot_b == slot else ""
            if vis:
                self.close_slot(vis)
            else:
                self._emit_slots()
            return
        if key == "enter":
            actions = pane.actions()
            if actions:
                self._dispatch(slot, actions[0].outcome)

    def _op_action(self, slot: str, pane: Any, name: str) -> None:
        if name == "apply":
            apply = getattr(pane, "apply_selection", None)
            if callable(apply) and apply():
                # Chrome is pushed once at the end of handle().
                return
        if name == "clear":
            clearer = getattr(pane, "clear_typed", None)
            if callable(clearer):
                clearer()
                send = getattr(self._server, "send", None)
                if callable(send):
                    send({"type": "clear_input_history"})
                return
        for action in pane.actions():
            if action.name == name:
                self._dispatch(slot, action.outcome)
                return
        if name == "view" and self._view_selection(slot, pane):
            return
        self._server.send({"type": "error",
                           "message": f"pane {slot}: no action {name!r} "
                                      "(selection changed?)"})

    def _view_selection(self, slot: str, pane: Any) -> bool:
        """F3: view the selected leaf even when the pane has no ``view`` action."""
        sel = pane.selection() if hasattr(pane, "selection") else None
        node = getattr(sel, "node", None) if sel is not None else None
        addr = str(getattr(node, "address", "") or "")
        if not addr:
            return False
        return self._project_leaf_to_feed(addr, keep_view=slot)

    def _other_visual_view(self) -> str:
        """The pane id (or stream) occupying the slot that is not Home."""
        if self._slot_a == "home":
            v = self._slot_b or ""
        elif self._slot_b == "home":
            v = self._slot_a or ""
        else:
            return ""
        return v

    def _open_home_here(self, address: str) -> bool:
        """Morph the visual slot that is showing Home into the hub target."""
        from xlii.home_catalog import pane_id_for_address

        addr = (address or "").strip()
        pid = pane_id_for_address(addr) if addr else ""
        if addr == STREAM_VIEW or pid == STREAM_VIEW:
            pid = STREAM_VIEW
        if not pid or pid == "home":
            return False
        if pid != STREAM_VIEW and not self.ensure_pane(pid):
            return False
        if pid != STREAM_VIEW:
            self.send_snapshot()
        for s in ("a", "b"):
            if self._slot_get(s) != "home":
                continue
            other = self._slot_get("b" if s == "a" else "a")
            if other == pid:
                return True
            self._slot_put(s, pid)
            self._slot_focus = s
            self._emit_slots()
            return True
        self._reveal_view(pid)
        self.send_snapshot()
        return True

    def _open_home_target(self, address: str) -> bool:
        """Open a hub row in the other visual slot. Home stays the launcher."""
        from xlii.home_catalog import pane_id_for_address

        addr = (address or "").strip()
        pid = pane_id_for_address(addr) if addr else ""
        if addr == STREAM_VIEW or pid == STREAM_VIEW:
            pid = STREAM_VIEW
        if not pid or pid == "home":
            return False
        if self._other_visual_view() == pid:
            return True
        if pid in _HTML_SLOT_PANES:
            return self._open_html_slot(pid, keep_view="home")
        if pid != STREAM_VIEW and not self.ensure_pane(pid):
            return False
        self._reveal_view(pid, keep_view="home")
        self.send_snapshot()
        return True

    def _dispatch(self, slot: str, outcome: Any) -> None:
        from xlii.panes.dock import NAVIGATE, PREFILL, RETARGET_SLOT

        if slot == "home" and outcome.kind == NAVIGATE:
            addr = str(getattr(outcome, "address", "") or "")
            if addr and self._open_home_here(addr):
                return
        if slot == "home" and outcome.kind == RETARGET_SLOT:
            addr = str(getattr(outcome, "address", "") or "")
            if addr and self._open_home_target(addr):
                return
        if outcome.kind == NAVIGATE:
            addr = str(getattr(outcome, "address", "") or "")
            pane = self._dock.slots.get(slot) if self._dock else None
            scheme = getattr(getattr(pane, "address", None), "scheme", "")
            if addr.startswith("seatmake://") and scheme == "roster":
                self._hire_return_slot = slot
            if addr.startswith("roster://") and slot == self._hire_return_slot:
                self._hire_return_slot = None
        if outcome.kind == RETARGET_SLOT:
            # Canvas-worthy open → the canvas slot (the work, focused).
            # PDF → other slot (listing | PDF). Makers → other slot (listing | form).
            # Other leaves still project into the transcript feed. Containers
            # morph the side dock (browse in place).
            addr = str(getattr(outcome, "address", "") or "")
            if addr.startswith("canvas://"):
                key = addr.split("://", 1)[-1].strip()
                if not self.reveal_canvas(key, keep_view=slot):
                    self._canvas_refused(key)
                return
            if addr and self._open_pdf_if(addr, keep_view=slot):
                return
            if addr and self._open_html_if(addr, keep_view=slot):
                return
            if addr and self._project_leaf_to_feed(addr, keep_view=slot):
                return
            # Container / non-leaf: morph THIS slot (one panel per tab).
            self._dock.open_address(outcome.address, slot=slot)
            return
        if outcome.kind == PREFILL:
            addr = str(getattr(outcome, "address", "") or "")
            if addr.startswith(("canvas://", "artifacts://")):
                key = addr.split("://", 1)[-1].strip()
                if key and not self.reveal_canvas(key, keep_view=slot):
                    self._canvas_refused(key)
        self._dock.dispatch(outcome, from_slot=slot)

    def _canvas_refused(self, key: str) -> None:
        """A pane's canvas road that the pad cannot show (a file gone from
        disk, a made picture pruned): say so, as the open_pane door does."""
        try:
            self._server.send({"type": "meta_message", "level": "warn",
                               "text": f"canvas: {Path(key).name} is not in this desk's store or "
                                       "attachments — preview it from its card"})
        except Exception:  # noqa: BLE001 — a server without a wire
            pass

    def _reveal_stream(self, keep_view: str = "") -> None:
        """Make the stream occupy a visible slot so a feed_view can be seen.

        View/source is an explicit “show this in the feed” — not a talk turn.
        Prefer an empty slot. If both slots are panes, replace an unpinned
        slot that is not *keep_view* (the pane they viewed from).
        """
        if self.stream_mounted():
            return
        # A panel is covering the tape (a takeover): showing something on the
        # tape gives the tape its slot back, with the ↩ row that reopens the
        # panel where it was left — never the tape beside the panel. Viewing a
        # file from Network / nodes put hub + panel + tape side by side
        # (2026-09-29). A pinned takeover slot keeps the old placement.
        held = self._takeover_slot()
        if held is not None:
            self._fold_back_view(self._slot_get(held) or "")
            self.restore_tape()
            return
        if not self._slot_a:
            self.set_slot("a", STREAM_VIEW)
            return
        if not self._slot_b:
            self.set_slot("b", STREAM_VIEW)
            return
        keep = (keep_view or "").strip()
        unpinned = self._unpinned_pane_slots(exclude_view=keep)
        if not unpinned:
            self.reveal_stream_evicting_unpinned()
            return
        self.set_slot(unpinned[0][1], STREAM_VIEW)

    def _is_pdf_address(self, address: str) -> bool:
        try:
            from xlii.addressing import classify, vfs_stat

            return classify(vfs_stat(address)) == "pdf"
        except Exception:
            return str(address).lower().split("?", 1)[0].split("#", 1)[0].endswith(".pdf")

    def _open_pdf_if(self, address: str, *, keep_view: str = "") -> bool:
        if not address or not self._is_pdf_address(address):
            return False
        return self._open_pdf_slot(address, keep_view=keep_view)

    def _open_pdf_slot(self, address: str, *, keep_view: str = "") -> bool:
        """Mount the PDF in a sticky viewer slot; show it opposite the listing."""
        self._viewer_address = address
        sticky = getattr(self, "_sticky_panes", None)
        if sticky is None:
            sticky = []
            self._sticky_panes = sticky
        if "pdf" not in sticky:
            sticky.append("pdf")
        self._ensure_dock()
        if self._dock is None:
            return False
        self._attach_pdf_viewer()
        self._reveal_view("pdf", keep_view)
        return True

    def open_plugin_form(
        self, plugin_id: str, action_id: str, *, seed: Optional[dict] = None
    ) -> bool:
        """Open ``pluginform://plugin/action`` in the other visual slot."""
        pid = (plugin_id or "").strip()
        aid = (action_id or "").strip()
        if not pid or not aid:
            return False
        addr = f"pluginform://{pid}/{aid}"
        already = (
            self._form_address == addr
            and (self._slot_a == "pluginform" or self._slot_b == "pluginform")
        )
        self._form_address = addr
        if seed is not None:
            self._form_seed = dict(seed)
        else:
            self._form_seed = {}
        if already:
            if seed is not None:
                return self._open_html_slot("pluginform")
            return True
        return self._open_html_slot("pluginform")

    def close_plugin_form(self) -> bool:
        """Success: drop the form slot. Stream keeps the receipt."""
        self._form_address = None
        self._form_seed = {}
        if not self._close_viewer_slot("pluginform"):
            return False
        self.send_snapshot()
        return True

    def _open_html_if(self, address: str, *, keep_view: str = "") -> bool:
        addr = (address or "").strip()
        if addr.startswith("taskmake://"):
            self._taskmake_address = addr
            return self._open_html_slot("taskmake", keep_view=keep_view)
        if addr.startswith("pluginmake://"):
            self._pluginmake_address = addr
            return self._open_html_slot("pluginmake", keep_view=keep_view)
        if addr.startswith("pluginform://"):
            self._form_address = addr
            return self._open_html_slot("pluginform", keep_view=keep_view)
        if addr.startswith("bindmake://"):
            return self._open_html_slot("bindmake", keep_view=keep_view)
        if addr.startswith("gigmake://"):
            return self._open_html_slot("gigmake", keep_view=keep_view)
        if addr.startswith("seatmake://"):
            return self._open_html_slot("seatmake", keep_view=keep_view)
        if addr.startswith("evalgrid://"):
            return self._open_html_slot("evalgrid", keep_view=keep_view)
        if addr.startswith("lint://"):
            return self._open_html_slot("lint", keep_view=keep_view)
        if addr.startswith("keyform://"):
            self._keyform_address = addr
            return self._open_html_slot("keyform", keep_view=keep_view)
        if addr.startswith("remotemake://"):
            return self._open_html_slot("remotemake", keep_view=keep_view)
        if addr.startswith("jidmake://"):
            return self._open_html_slot("jidmake", keep_view=keep_view)
        if addr.startswith("install://"):
            return self._open_html_slot("install", keep_view=keep_view)
        if addr.startswith("daemonsetup://"):
            return self._open_html_slot("daemonsetup", keep_view=keep_view)
        return False

    def _open_html_slot(self, pane_id: str, keep_view: str = "") -> bool:
        """Mount a closed-HTML pane in the other visual slot.

        Solo stream → maker takes the large slot, stream parks skinny.
        Listing open → listing | form (stream consumed), same as PDF.
        """
        pid = (pane_id or "").strip()
        if pid not in _HTML_SLOT_PANES:
            self._drop_open_span()
            return False
        if not self.ensure_pane(pid):
            self._drop_open_span()
            return False
        self._ensure_dock()
        if self._dock is None:
            self._drop_open_span()
            return False
        self._mark_span_mounted()
        if self._slot_a == pid or self._slot_b == pid:
            self._reveal_view(pid, keep_view)
            self.send_slot_diff(pid)
            return True
        a, b = self._slot_a, self._slot_b
        solo_stream = (a == STREAM_VIEW or not a) and not b
        if solo_stream:
            self._slot_a = pid
            self._slot_b = STREAM_VIEW
            self._slot_focus = "a"
            self._emit_slots()
            self.send_slot_diff(pid)
            return True
        self._reveal_view(pid, keep_view)
        self.send_slot_diff(pid)
        return True

    def _reveal_view(self, pane_id: str, keep_view: str = "") -> None:
        """Show *pane_id* in a visual slot. Prefer empty, then stream, then other.

        Pinned slots are never evicted. Both pinned and no empty slot → refuse.
        """
        if self._slot_a == pane_id:
            self._slot_focus = "a"
            self._emit_slots()
            return
        if self._slot_b == pane_id:
            self._slot_focus = "b"
            self._emit_slots()
            return
        if not self._slot_a:
            self.set_slot("a", pane_id)
            return
        if not self._slot_b:
            self.set_slot("b", pane_id)
            return
        keep = (keep_view or "").strip()
        candidates: list[tuple[int, float, str]] = []
        for s in ("a", "b"):
            if self._slot_pin.get(s):
                continue
            v = self._slot_get(s) or ""
            if keep and v == keep:
                continue
            pri = 0 if is_stream_view(v) or not v else 1
            candidates.append((pri, self._slot_touch.get(s, 0.0), s))
        if not candidates:
            for s in ("a", "b"):
                if self._slot_pin.get(s):
                    continue
                v = self._slot_get(s) or ""
                if keep and v == keep:
                    candidates.append((2, self._slot_touch.get(s, 0.0), s))
        if not candidates:
            self._refuse_both_pinned()
            return
        candidates.sort()
        self.set_slot(candidates[0][2], pane_id)

    def _close_viewer_slot(self, dock_slot: str) -> bool:
        """Back on PDF / maker restores stream in that visual slot."""
        if dock_slot != "pdf" and dock_slot not in _HTML_SLOT_PANES:
            return False
        for s in ("a", "b"):
            if self._slot_get(s) != dock_slot:
                continue
            other = self._slot_get("b" if s == "a" else "a")
            if other and other != STREAM_VIEW:
                self.set_slot(s, STREAM_VIEW)
            else:
                self.close_slot(s)
            return True
        return False

    def _project_leaf_to_feed(self, address: str, *, keep_view: str = "") -> bool:
        """If *address* is a readable leaf, emit ``feed_view`` on the wire.

        Returns True when projected (caller should not morph the side dock).
        Caps body size for the wire; sets ``truncated`` when clipped.
        PDF leaves open the other-slot viewer instead.
        """
        from xlii.addressing import Address, vfs_read, vfs_stat

        if self._open_pdf_if(address, keep_view=keep_view):
            return True
        try:
            node = vfs_stat(address)
        except Exception:
            return False
        if getattr(node, "kind", None) != "leaf":
            return False
        try:
            raw = vfs_read(address)
        except Exception as e:  # noqa: BLE001
            self._server.send({
                "type": "meta_message", "level": "warn",
                "text": f"view failed: {type(e).__name__}: {e}",
            })
            return True  # consumed — don't morph dock into an error view
        title = getattr(node, "name", None) or Address.parse(address).target or address
        suffix = Path(str(title)).suffix.lower()
        if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
            b64 = ""
            if 0 < len(raw) <= _MAX_INLINE_IMAGE_BYTES:
                b64 = base64.b64encode(raw).decode("ascii")
            self._server.send({
                "type": "feed_view",
                "kind": "image",
                "address": address,
                "title": str(title),
                "text": "",
                "b64": b64,
                "truncated": False,
                "lines": 0,
            })
            self._reveal_stream(keep_view)
            return True
        # Binary / huge: still offer a short notice rather than dump garbage.
        text = raw.decode("utf-8", errors="replace")
        if "\x00" in text[:4096]:
            self._server.send({
                "type": "meta_message", "level": "info",
                "text": f"binary leaf {address} — not shown in feed",
            })
            return True
        max_chars = 120_000
        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars] + "\n… [truncated]"
        scheme = ""
        try:
            scheme = Address.parse(address).scheme
        except Exception:
            scheme = ""
        kind = "task" if scheme == "tasks" else (
            "skill" if scheme == "skills" else (
                "plugin" if scheme == "plugins" else (
                    "doc" if scheme in ("docs", "wiki", "xwiki") else "file"
                )
            )
        )
        self._server.send({
            "type": "feed_view",
            "kind": kind,
            "address": address,
            "title": str(title),
            "text": text,
            "truncated": truncated,
            "lines": text.count("\n") + (1 if text and not text.endswith("\n") else 0),
        })
        self._reveal_stream(keep_view)
        return True
