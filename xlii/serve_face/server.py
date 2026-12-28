"""FaceServer shell — construction, wire send, client I/O.

Large method groups live in mixins composed here (same pattern as
``xlii.tui.app`` + ``app_*_mixin``):

* :mod:`xlii.serve_face.jobs_mixin` — jobs board / task-maker save
* :mod:`xlii.serve_face.catalogs_mixin` — chrome + catalogs
* :mod:`xlii.serve_face.plugins_mixin` — plugin catalog / call / maker
* :mod:`xlii.serve_face.focus_mixin` — outbox, uploads, feed focus
* :mod:`xlii.serve_face.projects_mixin` — create / join / drop / land
* :mod:`xlii.serve_face.streams_mixin` — stream catalog + sync
* :mod:`xlii.serve_face.desk_mixin` — Home, browser, skin, session-end
* :mod:`xlii.serve_face.input_mixin` — submit / cancel / worker
* :mod:`xlii.serve_face.admin_mixin` — the admin badge, desk admin's idle window

This module keeps ``__init__``, posture/deck, ``send``, and the client
reader. Public entry ``serve_face`` lives in :mod:`xlii.serve_face.http`.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import secrets
import socket
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

_log = logging.getLogger("xlii.serve_face")

from xlii.serve_face.admin_mixin import FaceAdminMixin
from xlii.serve_face.door_mixin import FaceDoorMixin
from xlii.serve_face.catalogs_mixin import FaceCatalogsMixin
from xlii.serve_face.daemon_setup_mixin import FaceDaemonSetupMixin
from xlii.serve_face.desk_mixin import FaceDeskMixin
from xlii.serve_face.focus_mixin import FaceFocusMixin
from xlii.serve_face.input_mixin import FaceInputMixin
from xlii.serve_face.jobs_mixin import FaceJobsMixin
from xlii.serve_face.plugins_mixin import FacePluginsMixin
from xlii.serve_face.projects_mixin import FaceProjectsMixin
from xlii.serve_face.radio_mixin import FaceRadioMixin
from xlii.serve_face.stuck_mixin import FaceStuckMixin
from xlii.serve_face.transport_mixin import FaceTransportMixin
from xlii.serve_face.report_mixin import FaceReportMixin
from xlii.serve_face.seat_turns import QuietLine
from xlii.serve_face.streams_mixin import FaceStreamsMixin
from xlii.serve_face.wire import _ConfirmBridge, _PromptBridge
from xlii.ws_server import _parse_client_message, _read_frame, _send_text

# A seat name on the switch_seat wire: a persona id, never a command line.
_SEAT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _is_loopback_peer(conn: Any) -> bool:
    """Whether the socket's other end is this machine (127.0.0.0/8, ::1)."""
    try:
        import ipaddress

        host = conn.getpeername()[0]
        addr = ipaddress.ip_address(str(host).split("%", 1)[0])
        mapped = getattr(addr, "ipv4_mapped", None)
        return (mapped or addr).is_loopback
    except Exception:  # noqa: BLE001 — a socket that cannot say is not local
        return False


class FaceServer(FaceDoorMixin, FaceDaemonSetupMixin, FaceJobsMixin, FaceCatalogsMixin, FacePluginsMixin,
                 FaceFocusMixin, FaceProjectsMixin, FaceStreamsMixin,
                 FaceDeskMixin, FaceInputMixin, FaceReportMixin, FaceRadioMixin,
                 FaceStuckMixin, FaceTransportMixin, FaceAdminMixin):
    """One live session, one (current) client, one worker running inputs."""

    def __init__(self, *, boot, yolo: bool = False,
                 assets_dir: Optional[Path] = None) -> None:
        self.session = boot            # CodeSession from build_code_session
        self.state = boot.state
        self.yolo = yolo
        self.assets_dir = assets_dir
        self.posture = "chat"          # mojo-first (the locked surface model)
        self._set_posture("chat")
        self.pending_uploads: list[str] = []
        self._inputs: "queue.Queue[str]" = queue.Queue()
        self._busy = threading.Event()
        # bg-default M2.2: agent/persona turn running off the worker — input
        # stays free for the allow-list (/btw, /jobs, shell). Distinct from
        # ``_busy`` (hard: slash/shell/plugin on the worker).
        self._agent_running = threading.Event()
        # image-preview K0: pictures written mid-turn wait for the turn's end
        # (one card per file, with the outbox's); off-turn they go out now.
        self._made_files: list[Path] = []
        self._made_lock = threading.Lock()
        # save-delivered (2026-10-12): the files this server put on a card,
        # by the card's save_id — Save copies only these, glass downloads only these
        self._save_held: dict[str, tuple[Path, Optional[Path]]] = {}
        self._save_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._client_lock = threading.Lock()
        self._client: Optional[socket.socket] = None
        self._shutdown = threading.Event()
        self.confirm = _ConfirmBridge(self.send)
        self.prompt = _PromptBridge(self.send)
        self._attach_wire_prompt_console()
        self._oneshot_agent: Any = None  # live transient [M] agent, for cancel
        self._turn_cancelled = threading.Event()
        # Talk turns, one per seat (seat_turns.SeatTurn keyed by the talk
        # persona id): the owner switches seats while one works (2026-10-10).
        # ``_agent_running`` stays set while any of them runs.
        self._seat_turns: dict[str, Any] = {}
        self._seat_turns_lock = threading.Lock()
        # Each talk seat's thread for the sitting (talk_thread.py): the
        # cache-shaped history its turns run on with an Anthropic home.
        from xlii.talk_thread import TalkThreads

        self._talk_threads = TalkThreads()
        self._session_end_sent = False  # /exit → session_end once
        self._home_pack_settled = False  # one-shot chat→home migrate only
        self._deck: Any = None  # face_panes.FaceDeck, built lazily (B1)
        self._wb_posture_applied: Optional[str] = None  # B2: posture follows type
        # Feed-view / F4 focus: next-turn references (not a rewind).
        self._focus: list[dict[str, Any]] = []
        try:
            from xlii.agent_browser import on_change

            on_change(self._on_browser_change)
        except Exception:  # noqa: BLE001 — HUD chip is optional
            pass
        self._landed_root = ""
        self._desk_announce = ""
        self._open_streams: list[dict[str, str]] = []
        self._stream_live = ""
        self._bind_plugin_form_hook()
        self._bind_desk_hook()
        self._bind_daemon_setup_hook()
        self._bind_job_listener()
        if self.state is not None:
            self.state._turn_busy = lambda: self._agent_running.is_set() or bool(self._seat_turns_map())
            self.state._stop_running_turn = self._cancel_all_turns
            self.state._running_turn_agents = self._running_turn_agents
        self.view_posture = "desk"  # desk | phone — THIS connection's dress
        self.glass_grant_mode = "full"  # full | preview
        self._client_glass = False  # ACCESS (grant-backed sitting), never dress
        self._mouth_seat = ""  # seat-look L3: the front-door seat whose answer is the tape's last word
        # True from attach until hello is written — suppress chrome_state so a
        # brand-new conn never sees HUD before the handshake hello.
        self._hello_pending = False
        # Boot ``--view phone`` kiosk default when the client is silent.
        # A desk client's hello (query / hello frame) still wins.
        self._boot_view_phone = False
        self._wire_session_id = f"face-{secrets.token_hex(6)}"
        self._had_client = False
        self._restock_notice_sent = False
        self._talk_tape: deque[dict[str, str]] = deque(maxlen=80)
        self._talk_in_flight: dict[str, str] | None = None
        # Outgoing [M] tapes parked at a switch seam, keyed by their stream id.
        # A switch splices between two tapes: the leaving tape is KEPT here (its
        # closing "switched to X" reply lands on it, not the void) so returning
        # restores it, while the target mounts a fresh live tape.
        self._parked_tapes: dict[str, list[dict[str, str]]] = {}
        self._disk_resume_announced = False
        # Door land:* while a turn holds _agent_running/_busy — apply after
        # the turn clears (see _flush_deferred_door_land). None = none queued.
        self._pending_door_land: Optional[str] = None

    def _sync_command_scope(self) -> None:
        """The menu and slash dispatcher scope to the live face posture."""
        try:
            self.state.command_scope = self.posture
        except Exception:  # noqa: BLE001 — chrome scope must not block boot
            pass

    def _attach_wire_prompt_console(self) -> None:
        """Face/Tauri: masked prompts for /admin unlock (no inline secrets)."""
        console = getattr(self.state, "console", None)
        if console is None:
            return

        def request_input(prompt: str, *, secret: bool = False):
            return self.prompt.ask(prompt, secret=secret)

        console.request_input = request_input

    def _client_is_local_desk(self) -> bool:
        """The live client is the face's own window on this machine: on
        loopback, not a glass sitting, not in phone dress."""
        return (bool(getattr(self, "_client_loopback", False))
                and not getattr(self, "_client_glass", False)
                and getattr(self, "view_posture", "desk") != "phone")

    def _phone_glass(self) -> bool:
        """Phone DRESS for this connection — not glass ACCESS.

        Sitting/grant (``_client_glass``) never imply thumb chrome. Desk
        through webcode is the full face.
        """
        return getattr(self, "view_posture", "desk") == "phone"

    def _apply_door_land(self, name: str) -> None:
        """Perform one land via join_project / go_home (server owns the switch)."""
        try:
            if not name or name in {"home", "scratch/home"}:
                self.go_home()
            else:
                # join_project → _land_folder; home desk routes to go_home
                # so Home keeps scratch/no_sync.
                self.join_project(name)
        except Exception:
            # Land is best-effort; tool result already reported the switch.
            pass

    def _flush_deferred_door_land(self) -> None:
        """Apply a land queued while _agent_running/_busy held the turn."""
        if self._pending_door_land is None:
            return
        if self._turn_cancelled.is_set():
            # User stopped the turn — do not apply a switch they aborted.
            self._pending_door_land = None
            return
        name = self._pending_door_land
        self._pending_door_land = None
        if self._turn_mutation_busy():
            # Still owned — keep the queue (last land wins on re-queue).
            self._pending_door_land = name
            return
        self._apply_door_land(name)

    def _emit_door(self, payload: dict, turn: Any = None) -> None:
        """Mojo-keeper K6: pane:* now; land:* deferred while the turn is busy.

        Server owns land (app.js must not also join_project/go_home). Door
        tools fire mid-oneshot with ``_agent_running`` set, so join_project /
        go_home would refuse via ``_turn_mutation_busy`` — queue the target
        and flush after the turn clears.

        ``turn`` is the seat turn the door belongs to (bound per turn in
        ``_run_chat_input``). Its land queues on the turn, not the face; a
        turn whose seat is off screen opens no panel and seeds no input — the
        owner is talking to another seat there.
        """
        if turn is None:
            current = getattr(self, "_current_seat_turn", None)
            turn = current() if callable(current) else None
        data = dict(payload or {})
        # propose:<line> — a seat PROPOSES a command (stork's /seat add line).
        # The tape shows the exact line with approve (runs it as the owner's
        # input) and edit (loads it into the input). A proposal is visible
        # where a seeded input was easy to miss; review-before-run holds.
        action = str(data.get("action") or "")
        # handoff:<seat> — hand_to (2026-10-25): the turn points the owner at
        # another seat; the pill lands under its reply, once that has landed
        if action.startswith("handoff:"):
            target = action.split(":", 1)[1].strip()
            if turn is not None and target:
                turn.handoff = {"to": target, "why": str(data.get("why") or "")}
            return
        if action.startswith("propose:"):
            line = action.split(":", 1)[1].strip()
            if line:
                try:
                    from xlii.instrument_run import proposal_preview

                    # what the line brings in, read by code (a traffic card's
                    # preview) — never the proposing seat's own words
                    event = {"type": "proposal", "line": line,
                             "by": str(data.get("seat") or ""),
                             "name": str(data.get("name") or "")}
                    if event["by"].strip().lower() == "quentin" and line.startswith("/play "):
                        try:
                            from xlii.quentin_spend import register_proposal

                            register_proposal(line)
                        except Exception:  # noqa: BLE001
                            pass
                    preview = proposal_preview(line)
                    if preview:
                        event["preview"] = preview
                    self.send(event)
                except Exception:
                    pass  # best-effort, like every door emit
            return
        away = turn is not None and not self._seat_turn_on_screen(turn)
        # prefill:<text> — a door that loads a command into the owner's input
        # (task pills). Review-before-run: nothing executes until the owner
        # presses enter. Rides the face's existing prefill message.
        if action.startswith("prefill:"):
            if away:
                return  # the input box belongs to the seat on screen
            try:
                self.send({"type": "prefill",
                           "text": str(data["action"]).split(":", 1)[1]})
            except Exception:
                pass  # best-effort, like every door emit
            return
        if away and action.startswith("pane:"):
            return  # never pull a panel over the seat the owner moved to
        if turn is not None and action.startswith("land:"):
            name = action.split(":", 1)[1].strip()
            if self._turn_mutation_busy():
                turn.pending_land = name   # applied (or dropped) when THIS turn ends
            else:
                self._apply_door_land(name)
            try:
                self.send({**data, "type": "door"})
            except Exception:
                pass  # best-effort, like every door emit
            return
        data["type"] = "door"
        try:
            self.send(data)
        except Exception:
            # Door wire emit is best-effort; local pane/land still runs below.
            pass
        action = str(data.get("action") or "")
        if action.startswith("pane:"):
            pid = action.split(":", 1)[1].strip()
            if pid:
                try:
                    self.deck.open_panel(pid)   # an agent's door takes over the tape too (H6)
                except Exception:
                    # Local pane open is best-effort for door tools.
                    pass
        elif action.startswith("land:"):
            name = action.split(":", 1)[1].strip()
            if self._turn_mutation_busy():
                self._pending_door_land = name
            else:
                self._apply_door_land(name)

    def _set_posture(self, posture: str) -> None:
        # Phone glass is elevated Mojo (D3): talk-primary, lab hire allowed,
        # never the [$] island — even after a project land that would be code.
        if self._phone_glass():
            posture = "chat"
        self.posture = posture
        try:
            # [M] is ask-first; [$] is the live desk. `!` / `cd` / `/sh` share
            # shell_cwd only when this flag matches the flip the user sees.
            self.state.ask_primary = posture == "chat"
        except Exception:  # noqa: BLE001
            pass
        self._sync_command_scope()
        if getattr(self, "_client", None) is not None:
            try:
                self.send(self.command_catalog())
            except Exception:
                # Catalog refresh is advisory; the client re-requests it on
                # reconnect.
                pass

    def _seat_lock_name(self) -> str:
        """The roster seat whose chat thread is live, or ''.

        A seat chat is a LOCKED room (owner call 2026-09-20): the seat's own
        loadout is the palette, and [$] would wormhole to the desk's code
        brain — three brains behind one input box. The default talk persona
        is the desk's mouth, not a seat, so Home keeps its flip. /code stays
        the explicit exit."""
        persona = getattr(self.state, "persona", None)
        name = (getattr(persona, "name", "") or "").strip()
        if not name:
            return ""
        try:
            from xlii.roster import load_roster

            return name if name in load_roster().seats else ""
        except Exception:
            return ""

    def _enter_lab(self) -> bool:
        """Flip [M] → [$] if the glass will take lab. True when already in lab."""
        if self.posture == "code":
            return True
        locked = self._seat_lock_name()
        if locked:
            self.send({"type": "error",
                       "message": f"chatting with {locked} — a seat room has "
                                  "no $ lab; /code or /off to leave"})
            try:
                self.send(self.chrome_state())
            except Exception:  # noqa: BLE001
                pass
            return False
        try:
            from xlii.glass import face_may_accept

            ok, reason = face_may_accept("[$]")
        except Exception:
            self.send({"type": "error",
                       "message": "face gate unavailable — try again"})
            return False
        if not ok:
            self.send({"type": "error", "message": reason})
            try:
                self.send(self.chrome_state())
            except Exception:
                # The refusal message above already went out; chrome is cosmetic.
                pass
            return False
        self._set_posture("code")
        try:
            self.send(self.mode_state())
            self.send(self.chrome_state())
            if getattr(self, "_deck", None) is not None:
                self._deck.send_snapshot()
        except Exception:
            # The posture already flipped; these sends are only the client's
            # view of it.
            pass
        return True

    def _prefer_home_pack(self) -> None:
        """One-shot: migrate default chat pack → switch-first home pack on desks.

        Must **not** re-run after the user (or switch) picks another workbench —
        that stomped Workbench menu / ``/workbench`` back to home every chrome
        refresh (``chrome_state`` / ``_finish_unit``).
        """
        if getattr(self, "_home_pack_settled", False):
            return
        st = self.state
        name = getattr(getattr(st, "project", None), "name", "") or ""
        is_home = bool(getattr(st, "scratch", False)) or str(name).startswith("scratch/")
        if not is_home:
            self._home_pack_settled = True
            return
        wb = getattr(st, "workbench", None)
        wb_name = getattr(wb, "name", "") or ""
        # Only upgrade bare/legacy defaults — never clobber code (or an explicit pack).
        if wb_name in ("", "chat", "general"):
            try:
                from xlii.workbench import BUILTIN_WORKBENCHES

                home = BUILTIN_WORKBENCHES.get("home")
                if home is not None:
                    st.workbench = home
            except Exception:  # noqa: BLE001
                pass
        self._home_pack_settled = True

    def _apply_workbench_chrome(self) -> None:
        """Workbench switch refreshes chrome (quick-launch strip), not identity.

        three-faces.md: `/workbench` is a quick-pack verb — do **not** flip
        posture here. Manual ``[M]``/``[$]`` stays user-owned.
        """
        self._prefer_home_pack()
        wb = getattr(self.state, "workbench", None)
        name = getattr(wb, "name", None)
        if name is None or name == self._wb_posture_applied:
            return
        self._wb_posture_applied = name
        try:
            self.deck.sync_pack()
            self.send(self.chrome_state())
        except Exception:  # noqa: BLE001 — chrome refresh is best-effort only
            pass

    @property
    def deck(self) -> Any:
        """The face's pane deck (B1). None until first use; empty-workbench
        decks are a no-op inside FaceDeck (the chat type = today's face)."""
        if self._deck is None:
            from xlii.face_panes import FaceDeck

            self._deck = FaceDeck(self)
            self._install_canvas_hook()
        return self._deck

    def _install_canvas_hook(self) -> None:
        """A written artifact lands on the tape as a file card — never as a
        panel. It used to open the pad beside the tape (hub, pad, tape: the
        stray third column the owner kept seeing, 2026-10-07); now the card is
        the record and the preview is a click away (image-preview K0).
        ``made_files_to_tape`` tells generate_image / edit_image the picture
        is seen, so a seat need not send_file it a second time."""
        def _hook(path: Any) -> None:
            try:
                self.note_made_file(path)
                # The held canvas work moves on to the new make (the old hook
                # re-pinned on every reveal; an edit's "--from latest" and the
                # agent's held attachment read that pin) — only when the owner
                # already holds one, and never a slot.
                p = Path(str(path))
                held = any(str(i.get("address") or "").startswith("canvas://")
                           for i in getattr(self, "_focus", None) or ())
                if held and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
                    self.pin_canvas_work(f"canvas://{p.name}")
            except Exception:
                # The artifact is already written; the card is a convenience.
                pass
        try:
            self.state.on_artifact_written = _hook
            self.state.made_files_to_tape = True
        except Exception:
            # A state object that refuses the attribute simply gets no card
            # hook.
            pass

    # ------------------------------------------------------------------ wire

    def send(self, obj: dict[str, Any]) -> None:
        """Serialize to the CURRENT client; drop silently when none/gone (the
        session outlives any one connection — a reconnect gets fresh state)."""
        kind = obj.get("type") if isinstance(obj, dict) else None
        # The box's turn watches what the face is told while it runs (a gate
        # opening or closing, a tool starting): before the client checks — a
        # face hidden in the tray may have no page to send to.
        tap = getattr(self, "_door_tap", None)
        if tap is not None and isinstance(obj, dict):
            try:
                tap(obj)
            except Exception:
                pass  # the box's view of the turn never costs the face a frame
        # attach_glass / apply_view_posture / agent_browser on_change can emit
        # chrome_state, command_catalog, pane_deck after _client is set but
        # before hello — drop those so the first frame stays the handshake.
        if getattr(self, "_hello_pending", False) and kind != "hello":
            return
        with self._client_lock:
            conn = self._client
        if conn is None:
            return
        try:
            with self._send_lock:
                _send_text(conn, json.dumps(obj, separators=(",", ":")))
            if kind == "hello":
                self._hello_pending = False
        except OSError:
            # The peer went away mid-write; the reader thread is what detaches
            # the client, so there is nothing to do here.
            pass

    def _on_browser_change(self) -> None:
        """HUD chip follows the process-wide Chromium (face door or agent tool)."""
        # Skip while hello is pending — chrome_state() → live_chrome mutates
        # occupancy under the lock and can race mouth release on desk attach.
        if getattr(self, "_hello_pending", False):
            return
        try:
            self.send(self.chrome_state())
        except Exception:  # noqa: BLE001
            pass

    def _send_feed_view(self, obj: dict[str, Any]) -> None:
        """Emit a feed card and make sure the stream is visible to receive it."""
        try:
            reveal = getattr(self.deck, "_reveal_stream", None)
            if callable(reveal):
                reveal()
        except Exception:  # noqa: BLE001 — feed delivery must not depend on layout repair
            pass
        self.send(obj)

    # ------------------------------------------------------------ client I/O

    def apply_view_posture(
        self,
        *,
        client_view: str = "",
        viewport_w: int = 0,
        pointer: str = "",
        tauri: bool = False,
        resend: bool = False,
    ) -> str:
        """Derive dress for THIS attach from the client's hello facts.

        Dies with the socket: the next attach starts from
        ``_clear_glass_client_state`` (kiosk default only). Never inherited
        from a previous client.
        """
        from xlii.serve_face.http import derive_view_posture

        decided = derive_view_posture(
            client_view=client_view,
            viewport_w=viewport_w,
            pointer=pointer,
            tauri=tauri,
            boot_phone=bool(getattr(self, "_boot_view_phone", False)),
        )
        prev = getattr(self, "view_posture", "desk") or "desk"
        self.view_posture = decided
        self.client_tauri = bool(tauri)          # the desktop window said so; a path drop (backdrop_paths) needs it
        if decided == "phone":
            self._set_posture("chat")
            # Dual-pane during handshake is emitted by the HTTP accept loop
            # after hello. Skip here so pane_deck cannot race the handshake.
            pending = getattr(self, "_hello_pending", False)
            if (resend or prev != "phone") and not pending:
                try:
                    from xlii.serve_face.glass import phone_open_dual

                    phone_open_dual(self)
                except Exception:
                    _log.exception("phone dual-pane open failed")
        if resend:
            try:
                self.send(self.mode_state())
                self.send(self.chrome_state())
                if getattr(self, "_deck", None) is not None:
                    self.deck.send_snapshot()
                self._send_made_cards()               # K0: pictures made while no client was on the wire
            except Exception:
                pass  # resend on a socket that closed during the hello; the client re-requests on reconnect
        return decided

    def _clear_glass_client_state(self) -> bool:
        """Reset ACCESS flags and dress; return whether mouth should be released.

        Dress dies with the socket. Restores kiosk ``--view phone`` only as
        the idle default — a later desk hello still wins.
        """
        was_glass = bool(getattr(self, "_client_glass", False))
        self._client_glass = False
        self.view_posture = (
            "phone" if getattr(self, "_boot_view_phone", False) else "desk"
        )
        self.glass_grant_mode = "full"
        return was_glass

    def _release_glass_mouth_if(self, was_glass: bool) -> None:
        if not was_glass:
            return
        try:
            from xlii.occupancy_store import load_live, mutate
            from xlii.serve_face.glass import release_glass_mouth

            release_glass_mouth()
            # Fail-closed: if release was a no-op or a race re-took me@,
            # force the mouth back to desk for non-glass attach/detach.
            occ = load_live()
            if getattr(occ, "mouth", "") == "me":
                mutate(lambda o: o.take_mouth("desk"))
        except Exception:
            _log.exception("glass mouth release failed")

    def attach_client(self, conn: socket.socket) -> bool:
        """Make ``conn`` the live client. Refuse while a turn is in flight
        (the old client is mid-conversation); otherwise the newcomer wins and
        the idle old connection is closed.

        A non-glass attach always clears phone-glass state. Detach of a
        displaced phone can miss cleanup because ``self._client`` is already
        the desk — so desk attach must reset flags and release the mouth here.
        """
        with self._client_lock:
            if self._client is not None and (
                    self._busy.is_set() or self._agent_running.is_set()):
                return False
            old, self._client = self._client, conn
            self._client_loopback = _is_loopback_peer(conn)
            self._hello_pending = True
            self._transport_seen = None        # a new client gets the bar on the next look
            self._admin_seen = None            # ... and the admin badge
            self._router_strip_seen = None     # ... and the router's lanes strip
            self._router_strip_next = 0.0
            # Desk (or any non-glass) attach never inherits phone glass state.
            was_glass = self._clear_glass_client_state()
        self._release_glass_mouth_if(was_glass)
        if old is not None:
            try:
                old.close()
            except OSError:
                # The displaced client's socket is already dead.
                pass
        return True

    def attach_glass_client(self, conn: socket.socket, *, grant: Any = None) -> bool:
        """Attach a tailnet-glass WS: ACCESS (sitting/grant/mouth), never dress.

        ``view_posture`` is applied by the caller from this connection's hello
        facts. Glass is the door; the client picks desk vs phone.
        """
        if not self.attach_client(conn):
            return False
        try:
            self._client_glass = True
            mode = str(getattr(grant, "mode", "") or "full").strip().lower()
            self.glass_grant_mode = mode if mode in ("full", "preview") else "full"
            # Claim mouth LAST — chrome writers can race occupancy
            # (e.g. stale agent_browser on_change → chrome_state → mutate_bundle).
            from xlii.occupancy_store import load_live
            from xlii.serve_face.glass import take_glass_mouth

            take_glass_mouth()
            occ = load_live()
            if getattr(occ, "mouth", "") != "me":
                take_glass_mouth()
                occ = load_live()
            if getattr(occ, "mouth", "") != "me":
                raise RuntimeError(
                    "glass mouth take did not stick "
                    f"(mouth={getattr(occ, 'mouth', None)!r} "
                    f"via={getattr(occ, 'via', None)!r})"
                )
            return True
        except Exception:
            # Fail closed: roll back partial attach so desk posture and
            # occupancy are not left in phone-glass state without a reader.
            _log.exception("glass attach failed — rolling back client")
            self.detach_client(conn)
            try:
                conn.close()
            except OSError:
                pass  # the rolled-back connection may already be reset by the peer; nothing left to close
            return False

    def detach_client(self, conn: socket.socket) -> None:
        with self._client_lock:
            if self._client is conn:
                self._client = None
                was_glass = self._clear_glass_client_state()
                was_live = True
            else:
                # Displaced conn (e.g. old phone after desk attach) — glass
                # state already cleared by the newcomer.
                was_glass = False
                was_live = False
        if was_live:
            self.confirm.deny_all()
            self.prompt.cancel_all()
        self._release_glass_mouth_if(was_glass)

    def _glass_sitting_lock(self) -> None:
        """Thumb lock = sitting lock (tears the tailnet listener down)."""
        try:
            from xlii.repl_cmds.remote_lab import apply_remote_control

            apply_remote_control("lock", now=time.time())
        except Exception as e:  # noqa: BLE001
            self.send({"type": "error", "message": str(e)})
            return
        self.send({"type": "meta_message", "level": "info",
                   "text": "sitting locked — glass dies with the port"})
        self.send(self.chrome_state())

    def _glass_mark(self, name: str = "") -> None:
        """Tag the last turn. Auto-name when the thumb bar sends a bare mark."""
        label = (name or "").strip() or time.strftime("phone-%Y%m%d-%H%M%S")
        if re.search(r"\(window:\s*\d+\)\s*$", label):
            self.send({"type": "error",
                       "message": "mark name can't end with a '(window: N)' suffix"})
            return
        try:
            from xlii.repl_cmds.chat import _active_turns_dir
            from xlii.transcript import mark_last_turn

            turns_dir = _active_turns_dir(self.state)
            if turns_dir is None:
                self.send({"type": "error", "message": "mark failed: no active turn store"})
                return
            if not mark_last_turn(turns_dir, label):
                self.send({"type": "meta_message", "level": "warn",
                           "text": "no turns to mark yet — say something first"})
                return
        except Exception as e:  # noqa: BLE001
            self.send({"type": "error", "message": f"mark failed: {e}"})
            return
        try:
            from xlii.occupancy_store import mutate

            mutate(lambda o: o.record_remote_lab_agent(now=time.time()))
        except Exception:
            pass  # occupancy bookkeeping is best-effort; the mark itself already landed on the turn
        self.send({"type": "meta_message", "level": "success",
                   "text": f"marked last turn as {label}"})
        try:
            self.deck.send_snapshot()
        except Exception:
            pass  # snapshot push on a closed socket; the next connect re-reads the state

    def _glass_input(self, text: str, *, mode: str | None = None) -> None:
        """Elevated-Mojo path: talk always; /mark and sitting-lock as verbs."""
        t = (text or "").strip()
        scope = mode if mode is not None else getattr(self, "glass_grant_mode", "full")
        preview = str(scope or "full").strip().lower() == "preview"
        if t in ("[$]", "/$",) or t.startswith("[$]"):
            _log.warning("glass refuse: $ from phone input")
            self.send({"type": "error",
                       "message": "phone glass is talk-only — no $ lab"})
            self.send({"type": "turn_done", "ok": False, "exit_code": 1})
            return
        if t in ("/remote-control lock", "/remote-control lock"):
            self._glass_sitting_lock()
            return
        if t == "/mark" or t.startswith("/mark "):
            rest = t[5:].strip() if t.startswith("/mark") else ""
            self._glass_mark(rest)
            return
        if preview:
            self.send({"type": "error",
                       "message": "preview grant — read only (marks still work)"})
            self.send({"type": "turn_done", "ok": False, "exit_code": 1})
            return
        if self._agent_running.is_set() or self._busy.is_set():
            self.send({"type": "error",
                       "message": "agent working — wait for the reply"})
            return
        # Client setBusy(true) on send and waits for turn_done. Run off the
        # WS reader so pings/lock still land while Mojo thinks.
        self._agent_running.set()
        self._send_busy_state(hard=False, agent=True)

        def _bg() -> None:
            ok = True
            try:
                from xlii.face_remote import GLASS_CLOSED_HINT, ingest_face_turn

                reply = ingest_face_turn(self, t, claim_mouth=False,
                                         closed_hint=GLASS_CLOSED_HINT)
                if isinstance(reply, str) and reply.startswith("[face]"):
                    self.send({"type": "error", "message": reply})
                    ok = False
            except Exception as e:  # noqa: BLE001
                self.send({"type": "error", "message": str(e)})
                ok = False
            finally:
                self._agent_running.clear()
                try:
                    self._send_busy_state(hard=False, agent=False)
                except Exception:
                    pass  # busy-state push on a closed socket; the turn is over either way
                try:
                    self._flush_deferred_door_land()
                except Exception:
                    pass  # deferred door-land cleanup is best-effort during teardown
                try:
                    self.drain_outbox_to_wire()        # K0: a picture made before the turn failed still lands
                except Exception:
                    pass  # card delivery is best-effort; the turn is over either way
                self.send({"type": "turn_done", "ok": ok,
                           "exit_code": 0 if ok else 1})

        threading.Thread(target=_bg, name="glass-mojo-turn", daemon=True).start()

    def reader(
        self,
        conn: socket.socket,
        *,
        conn_glass: bool = False,
        grant_mode: str = "full",
    ) -> None:
        """Per-connection reader — control messages work even mid-turn."""
        mode = str(grant_mode or "full").strip().lower()
        if mode not in ("full", "preview"):
            mode = "full"
        while not self._shutdown.is_set():
            with self._client_lock:
                if self._client is not conn:
                    break
            # G1 mid-WS gate: REAL tailnet-glass (grant-backed ``_client_glass``)
            # dies with the sitting. Local ``--view phone`` never sets this flag.
            if conn_glass:
                try:
                    from xlii.face_remote import sitting_allows_remote

                    if not sitting_allows_remote():
                        break
                except Exception:
                    break
            try:
                frame = _read_frame(conn)
            except OSError:
                break
            if frame is None:
                break
            opcode, payload = frame
            if opcode == 0x8:
                break
            if opcode != 0x1:
                continue
            try:
                msg = _parse_client_message(payload.decode(errors="replace"))
            except ValueError as e:
                self.send({"type": "error", "message": str(e)})
                continue
            with self._client_lock:
                if self._client is not conn:
                    break
            kind = msg.get("type")
            # Client hello facts pick dress. Handle before the phone-program
            # verb cut so a late hello can undress a silent attach.
            if kind == "hello":
                try:
                    vw = int(msg.get("viewport_w") or 0)
                except (TypeError, ValueError):
                    vw = 0
                self.apply_view_posture(
                    client_view=str(msg.get("view") or ""),
                    viewport_w=vw,
                    pointer=str(msg.get("pointer") or ""),
                    tauri=bool(msg.get("tauri")),
                    resend=True,
                )
                continue
            phone_dress = self._phone_glass()
            preview = str(mode) == "preview"
            # Phone DRESS and preview ACCESS are fail-closed. Full grant +
            # desk dress is the desktop face (webcode is a key, not a uniform).
            if conn_glass and (phone_dress or preview):
                from xlii.serve_face.glass import glass_verb_allowed

                ok, reason = glass_verb_allowed(str(kind or ""), mode=str(mode))
                if not ok:
                    _log.warning("glass refuse: verb %s (%s)", kind, mode)
                    self.send({"type": "error", "message": reason})
                    continue
            self._dispatch_client_message(
                kind, msg, conn_glass=conn_glass, mode=mode,
            )
        self.detach_client(conn)
        try:
            conn.close()
        except OSError:
            # Already closed by the peer or by the detach above.
            pass

    def _dispatch_client_message(
        self,
        kind: Any,
        msg: dict[str, Any],
        *,
        conn_glass: bool,
        mode: str,
    ) -> None:
        """Route one already-parsed, already-gated client message to its verb.

        Split out of :meth:`reader` (the dispatch was 44 ``elif`` branches, the
        last statement in the read loop). Each branch's ``continue`` became a
        ``return`` — semantically identical, since the dispatch never fell
        through to more loop-body work and no branch broke the loop.
        """
        touch = getattr(self, "_admin_touch", None)   # a bare test double has no badge
        if callable(touch):
            touch(kind, msg, conn_glass=conn_glass, mode=mode)   # the owner's hands restart desk admin's idle window
        if kind == "ping":
            self.send({"type": "pong"})
        elif kind == "confirm":
            self.confirm.resolve(str(msg.get("id") or ""),
                                 bool(msg.get("approve")))
        elif kind == "prompt":
            # a cancelled prompt is None (console_prompt.request_line's
            # contract), never "": an asker reads "" as an answer
            self.prompt.resolve(
                str(msg.get("id") or ""),
                None if msg.get("cancel") else str(msg.get("text") or ""),
            )
        elif kind == "cancel":
            self.cancel()
        elif kind == "stuck_answer":
            self.handle_stuck_answer(msg)
        elif kind == "transport_act":
            self.handle_transport_act(msg)     # the transport bar: code, never behind a turn
        elif kind == "dark":
            self.dark()
        elif kind == "live":
            self.live()
        elif kind == "set_brain_posture":
            if self._phone_glass():
                self.send({"type": "error", "message": "brain posture flips are desk-only"})
                self.send(self.chrome_state())
                return
            self.set_brain_posture(str(msg.get("position") or ""))
        elif kind == "set_posture":
            posture = str(msg.get("posture") or "")
            if posture not in ("chat", "code"):
                self.send({"type": "error",
                           "message": "posture must be chat or code"})
                return
            # Every refusal re-sends mode_state: the face paints the flip
            # chip optimistically on click, so a silent refuse would leave
            # them showing a posture the server never took.
            if self._phone_glass() and posture == "code":
                _log.warning("glass refuse: $ flip from phone session")
                self.send({"type": "error",
                           "message": "phone glass is talk-only — no $ lab"})
                self.send(self.mode_state())
                return
            locked = self._seat_lock_name() if posture == "code" else ""
            if locked:
                self.send({"type": "error",
                           "message": f"chatting with {locked} — a seat room "
                                      "has no $ lab; /code or /off to leave"})
                self.send(self.mode_state())
                return
            if self._busy.is_set() or self._agent_running.is_set():
                self.send({"type": "error",
                           "message": "busy — flip after the turn finishes"})
                self.send(self.mode_state())
                return
            if posture == "code":
                try:
                    from xlii.glass import face_may_accept

                    ok, reason = face_may_accept("[$]")
                    if not ok:
                        self.send({"type": "error", "message": reason})
                        self.send(self.mode_state())
                        self.send(self.chrome_state())
                        return
                except Exception:
                    self.send({"type": "error",
                               "message": "face gate unavailable — try again"})
                    self.send(self.mode_state())
                    self.send(self.chrome_state())
                    return
            self._set_posture(posture)
            self.send(self.mode_state())
            self.send(self.chrome_state())
            self.deck.send_snapshot()
        elif kind == "exit_overlay":
            # Flip chip while howto/ops/… is on — same as /off, chrome path.
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "leave this mode")})
                return
            self._exit_overlay()
            self.send(self.mode_state())
            self.send(self.chrome_state())
        elif kind == "upload":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "upload")})
                return
            self.handle_upload(msg)
        elif kind == "attach_paths":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message("upload")})
                return
            self.handle_attach_paths(msg)
        elif kind == "unattach":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message("detach")})
                return
            self.handle_unattach(msg)
        elif kind == "catalog_apply":
            # The shared catalog's Apply (2026-10-25): each changed box runs the
            # pane's own tick / clear action on its row, through the deck.
            if self._turn_mutation_busy():
                self.send({"type": "error", "message": self._turn_mutation_busy_message("use panes")})
                return
            pane = str(msg.get("pane") or "")
            for key, verb in (("on", msg.get("on_verb")), ("off", msg.get("off_verb"))):
                verb = str(verb or "")
                if not verb:
                    continue
                for addr in [a for a in (msg.get(key) or []) if isinstance(a, str)][:200]:
                    self.deck.handle({"type": "pane_action", "pane": pane, "op": "select", "address": addr})
                    self.deck.handle({"type": "pane_action", "pane": pane, "op": "action", "name": verb})
        elif kind == "pane_action":
            # Pane outcomes can mutate session and Dock state; serialize them with turns.
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "use panes")})
                return
            self.deck.handle(msg)
        elif kind == "plugin_call":
            # Face Plugins menu (M2.1): same runner as /plugin call; works
            # in chat and code (no slash grammar required). Agent-running
            # is fine — this is a fetch, not a desk mutation.
            if self._busy.is_set():
                self.send({"type": "error",
                           "message": "busy — try the plugin action again after this turn"})
                return
            plugin_id = str(msg.get("plugin") or "").strip()
            action_id = str(msg.get("action") or "").strip()
            raw_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            params = {str(k): v for k, v in raw_params.items()}
            if not plugin_id or not action_id:
                self.send({"type": "error",
                           "message": "plugin_call requires plugin and action"})
                return
            if not self._start_plugin_call(plugin_id, action_id, params):
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "run plugins")})
        elif kind == "grid_run":
            # Evaluate grid (desk-only: not on the glass allowlists — paid
            # calls stay off the phone program). One evaluator call per axis.
            raw_items = msg.get("items")
            raw_axes = msg.get("axes")
            if not isinstance(raw_items, list) or not isinstance(raw_axes, list):
                self.send({"type": "grid_result",
                           "error": "grid needs items and at least one axis"})
                return
            items = [str(x).strip() for x in raw_items if str(x).strip()]
            axes = [str(x).strip() for x in raw_axes if str(x).strip()]
            levels = str(msg.get("levels") or "")
            if not items or not axes:
                self.send({"type": "grid_result",
                           "error": "grid needs items and at least one axis"})
                return
            if not self._start_grid_run(items, axes, levels):
                self.send({"type": "grid_result",
                           "error": "busy — run the grid after this turn"})
        elif kind == "lint_run":
            # Lint form (desk-only, same as grid: a lint may hit the evaluator).
            # Closed floor first; the rubric ring only spends with a key.
            path = str(msg.get("path") or "").strip()
            comparison = str(msg.get("comparison") or "").strip()
            if not path:
                self.send({"type": "lint_result",
                           "error": "point at a file to lint"})
                return
            if not self._start_lint_run(path, comparison):
                self.send({"type": "lint_result",
                           "error": "busy — run the lint after this turn"})
        elif kind == "key_store":
            # The generalized jev.set gem: a key from a closed form → the
            # vault. Namespace-allowlisted (key_slots.STORE_NS_ALLOW); the
            # value never touches the tape. Desk-only (not on glass lists).
            from xlii.key_slots import store_key

            try:
                receipt = store_key(str(msg.get("ns") or ""),
                                    str(msg.get("env") or ""),
                                    str(msg.get("value") or ""))
            except ValueError as e:
                self.send({"type": "key_stored", "error": str(e)})
                return
            except Exception as e:  # noqa: BLE001 — vault failure, named
                self.send({"type": "key_stored",
                           "error": f"vault: {type(e).__name__}: {e}"})
                return
            self.send({"type": "key_stored"})
            self.send({"type": "meta_message", "level": "success",
                       "text": receipt})
            try:
                if self._deck is not None:
                    self._deck.send_snapshot()  # keys pane dot goes green
            except Exception:  # noqa: BLE001
                pass
        elif kind == "stock_seat":
            # Install a premade agent (persona + seat + capability flags).
            # Idempotent; never overwrites the owner's edits.
            from xlii.stock_seats import install_stock_seat

            name = str(msg.get("name") or "").strip().lower()
            installed, note = install_stock_seat(name)
            self.send({"type": "meta_message",
                       "level": "success" if installed else "info",
                       "text": f"{name}: {note}" if name else note})
            try:
                self.send(self.chrome_state())  # the agents pill counts it
                if self._deck is not None:
                    self._deck.send_snapshot()
            except Exception:  # noqa: BLE001 — install already happened
                pass
        elif kind == "grid_save":
            # Persist a grid result as a research-card artifact (local write,
            # no paid calls — runs inline). Desk-only like grid_run.
            self._grid_save(msg if isinstance(msg, dict) else {})
        elif kind == "go_home":
            # Xlii → Home: leave the bound folder, keep talk/lab.
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "go home")})
                return
            self.go_home()
        elif kind == "join_project":
            # Home switch door / projects pane — live switch, no chat slash.
            # Wire kind stays join_project (compat); product verb is switch.
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "switch project")})
                return
            self.join_project(str(msg.get("name") or msg.get("project") or ""))
        elif kind == "fabric_sync_projects":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "sync fabric projects")})
                return
            self._run_off_reader(self.sync_fabric_projects,
                                 name="face-fabric-sync")
        elif kind == "fabric_new":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "create fabric project")})
                return
            node = str(msg.get("node") or "")
            name = str(msg.get("name") or msg.get("project") or "")
            self._run_off_reader(
                lambda: self.create_fabric_project(node, name),
                name="face-fabric-new",
            )
        elif kind == "swap_slots":
            if not self.deck.swap_slots():
                self.send({"type": "meta_message", "level": "warn",
                           "text": "need two slots to swap"})
        elif kind == "set_slot":
            # Dual desk: assign stream / stream:<id> / a pane / empty to a|b.
            slot = str(msg.get("slot") or "b").strip()
            view = str(msg.get("view") if "view" in msg else msg.get("pane") or "")
            is_pane = bool(view) and view != "stream" and not view.startswith("stream:")
            if is_pane:
                self._prefer_home_pack()
            # panel-hub H6/H6.1: a PANE picked from a slot dropdown always
            # rides open_panel — it takes over the tape's slot, or replaces
            # the panel already holding it, and never spills a second pane
            # beside the tape. The old test (only redirect when the PICKED
            # slot shows the stream) missed the case where a takeover already
            # held that slot: picking again on it fell to set_slot and put
            # the new pane in the empty slot → the "still 3 panels from the
            # dropdown" (2026-09-28). open_panel owns the full replace /
            # takeover / pinned logic. Internal listing + form flows still
            # place a second pane through deck.set_slot directly (not here).
            from xlii.face_panes import is_stream_view

            cur_a, cur_b, _f = self.deck.slot_tuple()
            cur = cur_b if str(slot).strip().lower() == "b" else cur_a
            if is_pane:
                tk = getattr(self.deck, "_takeover", None)
                other_slot = "b" if str(slot).strip().lower() == "a" else "a"
                other = cur_b if other_slot == "b" else cur_a
                takeover_here = bool(tk and tk.get("slot") == (
                    "b" if str(slot).strip().lower() == "b" else "a"))
                if is_stream_view(cur or "") or not cur or (takeover_here and not other):
                    # the picked slot holds the TAPE, is empty, OR is a solo
                    # takeover panel (nothing beside it): the pane takes over
                    # that slot — open_panel replaces the takeover panel in
                    # place and never spills a second pane beside the tape.
                    # This is the fix for "still 3 panels from the dropdown":
                    # set_slot's own "open the empty side" rule would have put
                    # the new pane in the empty slot → three-way (2026-09-28).
                    self.deck.open_panel(
                        view, span_id=str(msg.get("span_id") or ""),
                        t_click=msg.get("t_click") or 0,
                    )
                else:
                    # a genuine two-pane desk: replace the pane in THIS slot.
                    self.deck.set_slot(
                        slot, view, span_id=str(msg.get("span_id") or ""),
                        t_click=msg.get("t_click") or 0,
                    )
                return
            if self.deck.set_slot(
                slot, view,
                span_id=str(msg.get("span_id") or ""),
                t_click=msg.get("t_click") or 0,
            ):
                pass
            elif view:
                a, b, _focus = self.deck.slot_tuple()
                other = b if str(slot).strip().lower() != "b" else a
                mirrored = (
                    view == other
                    or (view == "stream" and str(other).startswith("stream:"))
                    or (str(view).startswith("stream:") and other == "stream")
                )
                if mirrored:
                    self.send({"type": "meta_message", "level": "warn",
                               "text": "that view is already in the other slot"})
        elif kind == "focus_slot":
            # Click a slot. A peeked project tape becomes the live stream.
            slot = str(msg.get("slot") or "a").strip()
            self.deck.focus_slot(slot)
        elif kind == "toggle_slot_pin":
            self.deck.toggle_slot_pin(str(msg.get("slot") or "a"))
        elif kind == "restore_stream":
            self.deck.reveal_stream_evicting_unpinned()
        elif kind == "hub_open":
            # panel-hub H2: a hub row (sidebar / drawer). The panel takes over
            # the tape's slot; the tape returns on the next input or collapse.
            self._prefer_home_pack()
            address = str(msg.get("address") or "").strip()
            if not self.deck.open_from_hub(address):
                self.send({"type": "meta_message", "level": "warn",
                           "text": f"hub: nothing opens at {address!r}"})
        elif kind == "navigate":
            # fix-pile 6: the `↩ <panel>` pointer with an address and no pane id
            # (transcript.js _on_panel_return). Reopen the panel where it was left;
            # an address nothing opens at is accepted in silence — never an error.
            address = str(msg.get("address") or "").strip()
            if address:
                self._prefer_home_pack()
                self.deck.open_from_hub(address)
        elif kind == "open_pane":
            # Control-plane: open/close side dock without the turn queue.
            # Empty pane = close (``/panel off`` from the client).
            pid = str(msg.get("pane") or msg.get("id") or "").strip()
            if not pid:
                self.deck.close_pane()
                self.send({"type": "meta_message", "level": "info",
                           "text": "panel closed"})
                return
            # Alias product words → pane ids here, at the ONE server door every
            # client rides ("/panel grid" arrived raw and missed evalgrid —
            # the client fast-path sends the typed word verbatim).
            try:
                from xlii.face_panes import _SCHEME_TO_PANE, _VIEW_TO_PANE

                pid = _VIEW_TO_PANE.get(pid) or _SCHEME_TO_PANE.get(pid) or pid
            except Exception:  # noqa: BLE001 — an alias miss opens the raw id
                pass
            self._prefer_home_pack()
            select = str(msg.get("select") or msg.get("address") or "").strip()
            if pid == "canvas" and select:
                if self.deck.reveal_canvas(select):
                    self.send({"type": "meta_message", "level": "info",
                               "text": f"canvas · {Path(select).name}"})
                else:
                    # image-preview K3: the pad opens only on a picture it can
                    # show — a made picture from another desk's store is not
                    # in this one's, and an empty pad beside the tape said
                    # nothing (owner's screenshot, 2026-10-07).
                    self.send({"type": "meta_message", "level": "warn",
                               "text": f"canvas: {Path(select).name} is not in this desk's "
                                       "store or attachments — preview it from its card"})
                return
            if self.deck.open_panel(
                pid,
                span_id=str(msg.get("span_id") or ""),
                t_click=msg.get("t_click") or 0,
            ):
                if pid == "daemonsetup":
                    self._refresh_daemon_setup_pane()
                self.send({"type": "meta_message", "level": "info",
                           "text": f"panel · {pid}"})
            else:
                self.send({"type": "meta_message", "level": "warn",
                           "text": f"no pane {pid!r} — try /panel home"})
        elif kind == "set_workbench":
            # Menubar Workbench pack switch (same as /workbench <name>).
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "switch workbench")})
                return
            self.set_workbench(str(msg.get("name") or msg.get("workbench") or ""))
        elif kind == "create_project":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "create project")})
                return
            self.create_project(
                str(msg.get("path") or "").strip(),
                kind=str(msg.get("kind") or "").strip(),
            )
        elif kind == "create_in_project":
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "create")})
                return
            self.create_in_project(
                str(msg.get("kind") or "file"),
                str(msg.get("name") or "").strip(),
            )
        elif kind == "save_screenshot":
            self.save_screenshot(
                str(msg.get("b64") or ""),
                name=str(msg.get("name") or ""),
                kind=str(msg.get("kind") or ""),
            )
        elif kind == "open_terminal":
            self.open_terminal(str(msg.get("run") or ""))
        elif kind == "jobs_open":
            self.jobs_open(str(msg.get("id") or msg.get("job") or ""))
        elif kind == "jobs_clear":
            self.jobs_clear()
        elif kind == "task_write":
            spec = msg.get("spec") if isinstance(msg.get("spec"), dict) else {}
            self.write_task(spec, run=bool(msg.get("run")))
        elif kind == "plugin_write":
            spec = msg.get("spec") if isinstance(msg.get("spec"), dict) else {}
            self.write_plugin(spec)
        elif kind == "daemon_action":
            self.handle_daemon_action(msg)
        elif kind == "set_terminal_cwd_path":
            self.set_terminal_cwd_path(str(msg.get("path") or msg.get("text") or ""))
        elif kind == "set_face_skin":
            self.set_face_skin(str(msg.get("skin") or msg.get("name") or ""))
        elif kind == "set_face_fkeys":
            vis = msg.get("visible")
            if vis is None:
                vis = msg.get("on")
            parsed_vis = None
            if isinstance(vis, bool):
                parsed_vis = vis
            elif isinstance(vis, (int, float)) and vis in (0, 1):
                parsed_vis = bool(vis)
            elif isinstance(vis, str):
                s = vis.strip().lower()
                if s in ("true", "1", "on", "yes"):
                    parsed_vis = True
                elif s in ("false", "0", "off", "no"):
                    parsed_vis = False
            if parsed_vis is not None:
                self.set_face_fkeys(parsed_vis)
        elif kind == "set_face_menubar":
            vis = msg.get("visible")
            if vis is None:
                vis = msg.get("on")
            parsed_vis = None
            if isinstance(vis, bool):
                parsed_vis = vis
            elif isinstance(vis, (int, float)) and vis in (0, 1):
                parsed_vis = bool(vis)
            elif isinstance(vis, str):
                s = vis.strip().lower()
                if s in ("true", "1", "on", "yes"):
                    parsed_vis = True
                elif s in ("false", "0", "off", "no"):
                    parsed_vis = False
            if parsed_vis is not None:
                self.set_face_menubar(parsed_vis)
        elif kind == "set_face_bold":
            on = msg.get("on")
            if on is None:
                on = msg.get("bold")
            parsed_on = None
            if isinstance(on, bool):
                parsed_on = on
            elif isinstance(on, (int, float)) and on in (0, 1):
                parsed_on = bool(on)
            elif isinstance(on, str):
                s = on.strip().lower()
                if s in ("true", "1", "on", "yes"):
                    parsed_on = True
                elif s in ("false", "0", "off", "no"):
                    parsed_on = False
            if parsed_on is not None:
                self.set_face_bold(parsed_on)
        elif kind in ("set_face_autosnap", "set_face_background"):
            # item 3: Options prefs that must survive a restart — the desktop
            # face gets a fresh origin every launch, so localStorage alone resets.
            on = msg.get("on")
            parsed = None
            if isinstance(on, bool):
                parsed = on
            elif isinstance(on, (int, float)) and on in (0, 1):
                parsed = bool(on)
            elif isinstance(on, str):
                s = on.strip().lower()
                parsed = True if s in ("true", "1", "on", "yes") else False if s in ("false", "0", "off", "no") else None
            if parsed is not None:
                if kind == "set_face_autosnap":
                    self.set_face_autosnap(parsed)
                else:
                    self.set_face_background(parsed)
        elif kind == "report_sheet":
            # buglog B1: the report mark's sheet — this sitting's switches and
            # whether this face can picture its own window. Never on an error.
            self.report_off_reader("report_sheet", msg, glass=bool(conn_glass))
        elif kind == "report":
            # buglog B1: one click files one owner draft; nothing leaves the box.
            # Off the reader: a window grab must not hold a seat's confirm or cancel.
            self.report_off_reader("report", msg, glass=bool(conn_glass))
        elif kind == "stream":
            # The unfiltered log stream (xlii/stream_feed.py), desk only: the
            # glass verb allowlist refuses it, and so does the handler.
            self.handle_stream(msg, glass=bool(conn_glass))
        elif kind == "glyphs":
            # The input bar's emoji/symbol picker (face_assets/js/glyphs.js): the
            # table, once per page load. Read-only.
            self.handle_glyphs(msg)
        elif kind == "qr_gallery":
            # proposals/xlii-mojo.md §QR gallery: every scannable code, one card
            # each; mints a pairing window, so the desk only (never the glass).
            self.handle_qr_gallery(msg, glass=bool(conn_glass))
        elif kind == "preview":
            # image-preview K1: a picture over the tape, nothing moved; only
            # ever on a click (the card, Tools, /preview, Artifacts → View).
            # A glass connection is held to the desk's own pictures.
            self.handle_preview(msg, glass=bool(conn_glass))
        elif kind == "backdrop_page":
            # The tape-background drop page (backdrops.py): its state on open,
            # and after every drop, adjustment or clear; with a seat, that
            # seat's look (seat_look.py).
            self._backdrop_guarded(lambda m: self.send_backdrop_page(seat=self._look_seat(m)) or True, msg)
        elif kind == "backdrop_drop":
            self._backdrop_guarded(self.handle_backdrop_drop, msg)
        elif kind == "backdrop_paths":
            self._backdrop_guarded(self.handle_backdrop_paths, msg)
        elif kind == "backdrop_set":
            self._backdrop_guarded(self.handle_backdrop_set, msg)
        elif kind == "backdrop_clear":
            self._backdrop_guarded(self.handle_backdrop_clear, msg)
        elif kind == "set_face_hub":
            # The desk hub's open state + width survive a restart (the same
            # fresh-origin reason as autosnap). Junk is ignored.
            raw_open = msg.get("open")
            open_ = raw_open if isinstance(raw_open, bool) else None
            width = None
            raw_w = msg.get("width")
            if isinstance(raw_w, (int, float)) and not isinstance(raw_w, bool) and 120 <= raw_w <= 4000:
                width = int(raw_w)
            if open_ is not None or width is not None:
                self.set_face_hub(open_=open_, width=width)
        elif kind == "set_face_split":
            raw = msg.get("pct")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 1 <= raw <= 99:
                self.set_face_split(int(round(raw)))
        elif kind == "open_browser":
            # Quick-strip browser door — visible window by default (headed).
            # Opt-in headless only when the client sends headless=true.
            self.open_browser(
                str(msg.get("url") or ""),
                headless=bool(msg.get("headless", False)),
            )
        elif kind == "focus":
            # Feed-view / F4: pin an address for the next turn (not a rewind).
            self.handle_focus(msg)
        elif kind == "save_file":
            # A file card's Save menu (owner, 2026-10-12): a copy of that card's
            # file in one of the user's places; glass downloads it instead.
            self.handle_save_file(msg, glass=bool(conn_glass))
        elif kind == "research_tool":
            # KG / canvas doors — interim real panes, not a fourth face.
            self.open_research_tool(str(msg.get("tool") or ""))
        elif kind == "plugin_subscribe":
            # Toggle subscription from the Plugins menu (mirrors panel).
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "try again")})
                return
            pid = str(msg.get("plugin") or "").strip()
            if not pid:
                self.send({"type": "error", "message": "plugin_subscribe requires plugin"})
                return
            try:
                from xlii.plugin import toggle_subscription
                outcome, message = toggle_subscription(self.state, pid)
                level = "warn" if outcome == "gated" else (
                    "error" if outcome == "no-project" else "success")
                self.send({"type": "meta_message", "text": message, "level": level})
                self.send(self.plugin_catalog())
            except Exception as e:  # noqa: BLE001
                self.send({"type": "meta_message",
                           "text": f"{type(e).__name__}: {e}", "level": "error"})
        elif kind == "plugin_subscribe_apply":
            # The Plugins form's Apply (owner 2026-10-18): every ticked and
            # unticked box in one message, one answer line, one repaint.
            if self._turn_mutation_busy():
                self.send({"type": "error",
                           "message": self._turn_mutation_busy_message(
                               "apply plugin subscriptions")})
                return
            sub = msg.get("subscribe")
            unsub = msg.get("unsubscribe")
            if not isinstance(sub, list) or not isinstance(unsub, list):
                self.send({"type": "error", "message":
                           "plugin_subscribe_apply requires subscribe and unsubscribe lists"})
                return
            self.apply_plugin_subscriptions(sub[:500], unsub[:500])
        elif kind == "lock":
            try:
                from xlii.glass import lock_face

                lock_face()
            except Exception as e:  # noqa: BLE001
                self.send({"type": "error", "message": str(e)})
                return
            self.send(self.chrome_state())
        elif kind == "unlock":
            if conn_glass and self._phone_glass():
                _log.warning("glass refuse: unlock from phone session")
                self.send({"type": "error",
                           "message": "the phone can lock, never unlock"})
                return
            code = str(msg.get("code") or "").strip()
            try:
                from xlii.glass import unlock_face

                ok, reason = unlock_face(code=code)
            except Exception as e:  # noqa: BLE001
                self.send({"type": "error", "message": str(e)})
                return
            if not ok:
                self.send({"type": "error", "message": f"unlock refused ({reason})"})
            self.send(self.chrome_state())
        elif kind == "remote_lock":
            # Public internet webcode must not lock the operator sitting.
            if not conn_glass:
                _log.warning("refuse: remote_lock from non-glass client")
                self.send({"type": "error",
                           "message": "remote_lock is glass-only"})
                return
            self._glass_sitting_lock()
        elif kind == "mark_last":
            self._glass_mark(str(msg.get("name") or ""))
        elif kind in ("input", "turn", "switch_seat"):
            quiet = kind == "switch_seat"
            if quiet:
                # The agent strip and the recent-agents menu: the same /chat
                # switch, with no user row on the tape — the owner clicked a
                # face, they typed nothing (2026-10-10).
                seat = str(msg.get("seat") or msg.get("name") or "").strip()
                if msg.get("house") is True:
                    # Back to Mojo (the strip's pinned entry, the chip's
                    # "← mojo", owner 2026-10-18): bare /chat — the house's
                    # own talk persona, by the same switch as any seat.
                    text = "/chat"
                elif not _SEAT_NAME.fullmatch(seat):
                    self.send({"type": "error", "message": "switch_seat requires a seat name"})
                    return
                else:
                    text = f"/chat {seat}"
            else:
                text = str(msg.get("text") or msg.get("prompt") or "").strip()
            if not text:
                self.send({"type": "error", "message": f"{kind} requires text"})
                return
            # Exit must not wait behind hard-busy / agent gates — OS close
            # and title-bar ✕ send /exit and expect session_end promptly.
            if text in ("/exit", "/quit"):
                self._request_session_end(reason=text.lstrip("/"))
                return
            if conn_glass and (self._phone_glass() or str(mode) == "preview"):
                self._glass_input(text, mode=mode)
                return
            try:
                from xlii.glass import face_may_accept

                ok, reason = face_may_accept(text)
                if not ok:
                    self.send({"type": "error", "message": reason})
                    self.send(self.chrome_state())
                    return
            except Exception:
                self.send({"type": "error",
                           "message": "face gate unavailable — try again"})
                self.send(self.chrome_state())
                return
            if not self.submit(QuietLine(text) if quiet else text):
                if self._agent_busy_here():
                    busy_msg = ("agent working — /btw <note> to steer, "
                                "stop to halt, /jobs to watch")
                else:
                    busy_msg = "busy — one input at a time"
                self.send({"type": "error", "message": busy_msg})
        else:
            self.send({"type": "error",
                       "message": f"unknown client message type: {kind}"})
