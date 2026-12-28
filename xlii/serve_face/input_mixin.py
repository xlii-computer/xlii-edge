"""Submit path: chat/code input, cancel, and the worker loop.

Mixin extracted from :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Any

from xlii.serve_face.seat_turns import QuietLine, TurnConsole, TurnSitting
from xlii.serve_face.wire import _UNAVAILABLE_SLASH, classify_user_kind
from xlii.turn_events import AssistantAnswer, UserTurn
from xlii.turn_owner import current_owner, owned_by
from xlii.ws_protocol import serialize_event

_ALLOWED_WHILE_AGENT_SLASH_TOKENS = frozenset({
    "btw",
    "jobs",
    "exit",
    "quit",
    "clear",
    "cls",
    "clear-screen",
    # the buglog (proposals/buglog.md): filing while a seat works is the moment
    "buglog",
    # debug mode (2026-10-25): slipping in while a seat works is the point
    "xlii-debug",
    # brain posture (proposals/one-provider.md, owner 2026-12-15: flip to paranoid
    # stops the running turn; other flips let the turn finish and move the next)
    "brain",
})

_NO_PROJECT = object()   # "the live project" for the CC helpers


class FaceInputMixin:
    """Submit path: chat/code input, cancel, and the worker loop."""

    # ------------------------------------------------------------ inputs

    def submit(self, text: str) -> bool:
        """Queue an input line.

        Hard-busy (worker mid slash/shell) refuses. An in-flight **agent** turn
        (bg-default) still accepts the allow-list; everything else refuses so
        the client can show the /btw steer hint. ``/exit``·``/quit`` always
        queue — OS close / title-bar exit must not look like a silent no-op.
        A seat's turn holds only that seat: on another seat the face is free
        (owner, 2026-10-10)."""
        t = (text or "").strip()
        if t in ("/exit", "/quit"):
            self._inputs.put(text)
            return True
        if self._busy.is_set() or not self._inputs.empty():
            return False
        if self._agent_busy_here() and not self._allowed_while_agent(text):
            return False
        # Only clear cancel when starting fresh work, not when steering mid-turn.
        if not self._agent_running.is_set():
            self._turn_cancelled.clear()
        self._inputs.put(text)
        return True

    def cancel(self) -> None:
        """Halt the live turn, kill any in-flight shell, deny tool gates.

        Face copy says ``stop = deny`` while a confirm is open; without
        ``deny_all`` the gate kept blocking until CONFIRM_TIMEOUT_S even after
        cancel (the input bar felt frozen when users typed ``y``/hit stop).

        User shell (``grep -rn …``) runs on the hard-busy worker via
        :func:`xlii.shell_run.capture` — agent ``request_cancel`` alone does
        not touch it. :func:`~xlii.shell_run.kill_live_shell` kills that
        process group so Stop unblocks hung shell, not only agent turns.

        Seat turns (owner, 2026-10-10): Stop halts the turn of the seat on
        screen only — another seat working off screen keeps working.
        """
        from xlii.turn_owner import ANY

        turn = self._screen_seat_turn()
        seat_turns = bool(self._seat_turns_map())
        # Whose gates, prompts and shells this Stop reaches: the on-screen
        # seat's turn and unowned work (a shell line the owner typed); with
        # seat turns only elsewhere, the unowned work; with none, everything,
        # as before (lab and glass turns are unowned).
        owner = (turn, None) if turn is not None else (None if seat_turns else ANY)
        if turn is not None:
            turn.cancelled.set()
            turn.user_row = None        # the stuck line goes with the turn
            turn.pending_land = None    # its desk_switch never applies after a stop
        elif not seat_turns:
            # A lab / glass turn (or none). With seat turns running off screen
            # there is no face-wide turn to stop, and the flag would outlive
            # this Stop and drop the next queued land.
            self._turn_cancelled.set()
            # Drop a stuck [M] user line when stop fires during a failed oneshot.
            self._talk_in_flight = None
            # A desk_switch queued mid-turn must not apply after the user stops.
            self._pending_door_land = None
        if owner is ANY:
            self.confirm.deny_all()
            self.prompt.cancel_all()
        else:
            self.confirm.deny_all(owner)
            self.prompt.cancel_all(owner)
        try:
            from xlii.shell_run import kill_live_shell

            if kill_live_shell(owner=owner):
                try:
                    self.send({
                        "type": "meta_message",
                        "level": "warn",
                        "text": "stop — killed live shell process group",
                    })
                except Exception:
                    # The kill already happened; only the notice is lost.
                    pass
        except Exception:
            # No shell_run module, or no live shell to kill — the agent and
            # oneshot cancels below are the rest of the stop.
            pass
        if turn is not None:
            try:
                if turn.agent is not None:
                    turn.agent.request_cancel()
            except Exception:
                pass  # the seat's agent is already finishing; its cancel flag is set
            return
        try:
            self.state.agent.request_cancel()
        except Exception:
            # No agent, or one that can't be cancelled — the oneshot path below
            # still runs.
            pass
        oneshot = self._oneshot_agent
        if oneshot is not None:
            try:
                oneshot.request_cancel()
            except Exception:
                # The oneshot agent is already finishing or gone.
                pass

    def dark(self) -> None:
        """Flip the house meter to DARK. Works idle. Not Stop."""
        self._set_house_meter("dark")

    def live(self) -> None:
        """Restore the house meter to LIVE. Works idle. Not Stop."""
        self._set_house_meter("live")

    def _set_house_meter(self, state: str) -> None:
        from xlii.power import set_meter

        set_meter(state, actor="face")
        try:
            if state == "dark":
                self.send({
                    "type": "meta_message",
                    "level": "info",
                    "text": "house dark",
                })
            else:
                self.send({
                    "type": "meta_message",
                    "level": "info",
                    "text": "house live",
                })
        except Exception:
            pass  # meter notice on a closed socket; the meter itself already flipped
        try:
            self.send(self.chrome_state())
        except Exception:
            pass  # chrome push on a closed socket; the next connect re-reads the state
        if state == "dark":
            self._order_nodes_dark()

    def _cancel_all_turns(self, offending: Any = None) -> None:
        """Stop running agent turns on this face (all when *offending* is None,
        else only turns whose agent is in *offending*). Never kills a shell line
        the owner typed (speak-easy #32, posture 2026-12-15 point 3)."""
        seat_turns = list(self._seat_turns_map().values())
        face_wide = not seat_turns
        offending_ids = {id(a) for a in offending} if offending is not None else None
        for turn in seat_turns:
            turn_agent = getattr(turn, "agent", None)
            if offending_ids is not None and turn_agent is not None and id(turn_agent) not in offending_ids:
                continue
            try:
                turn.cancelled.set()
                turn.user_row = None
                turn.pending_land = None
            except Exception:  # noqa: BLE001
                pass
            if turn_agent is not None:
                try:
                    turn_agent.request_cancel()
                except Exception:  # noqa: BLE001
                    pass
            for bridge, method in ((getattr(self, "confirm", None), "deny_all"),
                                   (getattr(self, "prompt", None), "cancel_all")):
                fn = getattr(bridge, method, None)
                if callable(fn):
                    try:
                        fn(turn)
                    except Exception:  # noqa: BLE001
                        pass
        if face_wide:
            oneshot = getattr(self, "_oneshot_agent", None)
            state_agent = getattr(getattr(self, "state", None), "agent", None)
            stop_face = (
                offending_ids is None
                or (oneshot is not None and id(oneshot) in offending_ids)
                or (state_agent is not None and id(state_agent) in offending_ids)
            )
            if stop_face:
                try:
                    self._turn_cancelled.set()
                    self._talk_in_flight = None
                    self._pending_door_land = None
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self.confirm.deny_all(None)
                    self.prompt.cancel_all(None)
                except Exception:  # noqa: BLE001
                    pass
                for target in (state_agent, oneshot):
                    if target is None:
                        continue
                    if offending_ids is not None and id(target) not in offending_ids:
                        continue
                    try:
                        target.request_cancel()
                    except Exception:  # noqa: BLE001
                        pass

    def _running_turn_agents(self) -> list:
        """The agents whose turns are running on this face now: each working seat's own,
        or the transient oneshot agent when no seat works. Empty when none has its agent
        yet: the turn is then taken to be the session's."""
        agents = []
        for turn in list(self._seat_turns_map().values()):
            agent = getattr(turn, "agent", None)
            if agent is not None:
                agents.append(agent)
        if not agents:
            oneshot = getattr(self, "_oneshot_agent", None)
            if oneshot is not None:
                agents.append(oneshot)
        return agents

    def set_brain_posture(self, position: str) -> None:
        """Flip the house brain posture from the menubar ``m · 1 · p`` pill (F2)."""
        from xlii import brain_posture as bp

        state = getattr(self, "state", None)
        agent = getattr(state, "agent", None) if state is not None else None
        # Only running agent turns count as busy (never a shell line the owner typed).
        agent_ev = getattr(self, "_agent_running", None)
        busy = bool((agent_ev is not None and agent_ev.is_set()) or self._seat_turns_map())
        try:
            lines = bp.flip_session(
                position,
                agent=agent,
                state=state,
                actor="face",
                busy=busy,
                stop_turn=self._cancel_all_turns,
                running=self._running_turn_agents(),
            )
        except bp.PostureError as e:
            try:
                self.send({"type": "meta_message", "level": "warn", "text": str(e)})
                self.send(self.chrome_state())
            except Exception:
                pass
            return
        try:
            self.send({"type": "meta_message", "level": "info", "text": " — ".join(lines)})
            self.send(self.chrome_state())
        except Exception:
            pass  # chrome push on a closed socket; the next connect re-reads the state

    def _order_nodes_dark(self) -> None:
        """The house is the throne plus its nodes (mojo-everywhere H0b): after
        this machine goes dark, the running daemon orders the roster nodes.
        Off the socket's thread — a silent node takes the whole wait."""
        import threading

        def _run() -> None:
            try:
                from xlii import house_switch as hs
                from xlii.config import GlobalConfig

                note = hs.order_from_desk(GlobalConfig.load())
                if note:
                    self.send({"type": "meta_message", "level": "info", "text": note})
            except Exception:
                pass  # the meter here already flipped; the nodes' report is a courtesy

        threading.Thread(target=_run, name="house-dark-nodes", daemon=True).start()

    def _allowed_while_agent(self, text: str) -> bool:
        """Mirror TUI bg-default allow-list: shell, ?> , /btw, /jobs, /exit."""
        t = (text or "").strip()
        if not t:
            return False
        if t.startswith("!") or t.startswith("?>"):
            return True
        try:
            from xlii.desk import is_desk_nav

            if is_desk_nav(t):
                return True
        except Exception:
            # xlii.desk is optional here — fall through to the prefix checks
            # below.
            pass
        if t.startswith("?"):
            return False  # second agent ask — single-active
        if t.startswith("/"):
            token = t[1:].split(maxsplit=1)[0].lower() if len(t) > 1 else ""
            if token in _ALLOWED_WHILE_AGENT_SLASH_TOKENS:
                return True
            if token == "chat":
                # Switching seats never waits on a seat's turn (owner,
                # 2026-10-10). A lab turn on the session's own agent still
                # holds it: /chat rewrites that agent's thread.
                return not self._lab_turn_running()
            # Deterministic plugin invoke — same as /get fast path, not a turn.
            if token == "plugin" and " call " in f" {t} ":
                return True
            if token == "get":
                return True
        if self.posture == "code":
            try:
                from xlii.repl import _is_shell_primary
                return bool(_is_shell_primary(self.state))
            except Exception:
                return False
        return False  # chat bare line = another persona turn

    def _send_busy_state(self, *, hard: bool, agent: bool) -> None:
        """Face chrome: hard blocks submit; agent keeps heartbeat + free input."""
        self.send({"type": "busy_state", "hard": bool(hard), "agent": bool(agent)})

    def _turn_mutation_busy(self) -> bool:
        """True while session-mutating UI actions must wait for turn ownership."""
        return self._busy.is_set() or self._agent_running.is_set()

    def _turn_mutation_busy_message(self, action: str) -> str:
        if self._agent_running.is_set():
            return f"busy — agent turn running; {action} after the turn finishes"
        return f"busy — {action} after the turn finishes"

    # ------------------------------------------------------- seat turns
    # One talk turn per seat (seat_turns.py, owner 2026-10-10): the owner
    # switches seats while one works; the face is busy for the seat on screen.

    def _seat_turns_map(self) -> dict:
        return getattr(self, "_seat_turns", None) or {}

    def _talk_thread(self, seat: str) -> Any:
        """``seat``'s talk thread for this sitting (talk_thread.py): one per
        seat, kept across a ``/chat`` round trip, used by the persona
        one-shot only on a backend that takes the rail."""
        threads = getattr(self, "_talk_threads", None)
        if threads is None:
            from xlii.talk_thread import TalkThreads

            with self._seat_turns_lock:
                threads = getattr(self, "_talk_threads", None)
                if threads is None:
                    threads = self._talk_threads = TalkThreads()
        return threads.get(seat)

    def _screen_seat(self) -> str:
        """The seat on screen: who a bare talk line goes to right now."""
        try:
            from xlii.persona import talk_persona_id

            state = self.state
            return talk_persona_id(state=state, project=getattr(state, "project", None),
                                   cfg=getattr(state, "cfg", None))
        except Exception:  # noqa: BLE001 — no persona resolves: no seat is on screen
            return ""

    def _record_talk_stats(self, stats: Any, turn: Any) -> None:
        """A talk turn's tokens and dollars land in the session meter, like a
        lab turn's do through drive_turn. Only the seat on screen sets the
        context reading; an off-screen seat (or Mojo's ambient update, turn
        None) pays into the totals without moving the meter."""
        session = getattr(getattr(self.state, "agent", None), "session", None)
        if session is None or stats is None:
            return
        from xlii.session_meter import record_turn

        on_screen = turn is not None and self._seat_turn_on_screen(turn)
        record_turn(session, stats, set_last=on_screen)

    def _seat_turn_on_screen(self, turn: Any) -> bool:
        """True while ``turn``'s seat is the one the owner is talking to."""
        return getattr(self, "posture", "chat") == "chat" and turn.seat == self._screen_seat()

    def _screen_seat_turn(self) -> Any:
        """The running turn of the seat on screen, or None."""
        turns = self._seat_turns_map()
        if not turns or getattr(self, "posture", "chat") != "chat":
            return None
        return turns.get(self._screen_seat())

    def _current_seat_turn(self) -> Any:
        """The seat turn this code runs for (its door and cancel), or None —
        the turn owner context follows it into the tool pool."""
        from xlii.serve_face.seat_turns import SeatTurn

        owner = current_owner()
        return owner if isinstance(owner, SeatTurn) else None

    def turn_cancel_check(self) -> Any:
        """The cancel check for work done on this thread: the seat turn's own,
        else the face's (``handoff.face_front_door`` reads it)."""
        turn = self._current_seat_turn()
        if turn is not None:
            return turn.cancelled.is_set
        return self._turn_cancelled.is_set

    def _lab_turn_running(self) -> bool:
        """A turn on the session's own agent (a [$] lab turn, the phone
        glass's): the whole face waits for it. Seat turns never run beside
        one — /chat rewrites that agent's thread."""
        return self._agent_running.is_set() and not self._seat_turns_map()

    def _agent_busy_here(self) -> bool:
        """Busy for what is on screen: a lab turn holds everything; a seat's
        turn holds only that seat. In lab posture only a lab turn is busy —
        a lab ask beside a seat turn is refused by name in ``_run_code_input``."""
        if not self._agent_running.is_set():
            return False
        if self._lab_turn_running():
            return True
        if getattr(self, "posture", "chat") != "chat":
            return False   # in lab only a lab turn is busy (its agent refuses beside seats)
        return self._screen_seat_turn() is not None

    def _start_seat_turn(self, seat: str, ask: str, *, background: bool) -> Any:
        """Register a turn for ``seat``; None when that seat already has one."""
        from xlii.serve_face.seat_turns import SeatTurn

        turn = SeatTurn(seat, ask)
        turn.background = background
        with self._seat_turns_lock:
            if seat in self._seat_turns:
                return None
            self._seat_turns[seat] = turn
            if background:
                self._agent_running.set()
        return turn

    def _end_seat_turn(self, turn: Any) -> None:
        with self._seat_turns_lock:
            if self._seat_turns.get(turn.seat) is turn:
                del self._seat_turns[turn.seat]
            if turn.background and not self._seat_turns:
                self._agent_running.clear()

    def _seat_turn_refusal(self, text: str) -> str:
        """A command that would disturb a seat's running turn waits for it;
        the refusal names the seat. The seat turns run on their own oneshot
        agents, so most of the desk is free beside them, but not:

        * ``/project …`` — moves or removes the desk a seat works on;
        * ``/model`` with a target or ``--profile`` — rewrites the shared
          config a running seat reads its brain from (bare and ``--list``
          only read);
        * ``/reset`` · ``/forget`` in lab — wipe the desk's tape / Mojo's
          memory a running seat writes its turn into. In talk they act on the
          seat on screen, which is not the busy one."""
        turns = self._seat_turns_map()
        t = (text or "").strip()
        if not turns or not t.startswith("/"):
            return ""
        parts = t.split()
        verb = parts[0].lower()
        args = parts[1:]
        busy = verb == "/project"
        if verb == "/model":
            busy = "--profile" in args or any(not a.startswith("-") for a in args)
        if verb in ("/reset", "/forget") and getattr(self, "posture", "chat") != "chat":
            busy = True
        if not busy:
            return ""
        who = ", ".join(sorted(turns))
        return f"{who} working — {verb} waits for that turn"

    def _after_owner_switch(self, before: str) -> None:
        """The owner moved to another seat (strip, menu, typed /chat) while
        seat turns run: those turns stay where they started (owner_moved), the
        client drops the stream it was painting, and the busy chrome follows
        the seat now on screen — with a line when that seat is mid-turn."""
        turns = self._seat_turns_map()
        if not turns:
            return
        after = self._screen_seat()
        if after == before:
            return
        with self._seat_turns_lock:
            running = list(self._seat_turns.values())
        for t in running:
            t.owner_moved = True
        here = self._screen_seat_turn()
        self.send({"type": "seat_switch", "seat": after, "working": here is not None})
        if here is not None:
            ask = " ".join(here.ask.split())
            if len(ask) > 80:
                ask = ask[:79] + "…"
            self.send({"type": "meta_message", "level": "info",
                       "text": f"{after} · still working on: {ask}"})
        # The worker still holds this unit (hard); turn_done frees it.
        self._send_busy_state(hard=True, agent=self._agent_busy_here())
        # Every gate still open is asked again (same ids): the client puts the
        # seat now on screen first, and none is lost behind another.
        resend = getattr(getattr(self, "confirm", None), "resend_pending", None)
        if callable(resend):
            try:
                resend()
            except Exception:  # noqa: BLE001 — the gates stay pending server-side
                pass

    def _flush_seat_turn_land(self, turn: Any, ok: bool) -> None:
        """A door land the turn queued, once the turn is over. An agent move
        (no owner switch during the turn) applies and its reply sticks on the
        arrival tape; after an owner switch it is dropped — the owner's seat
        wins — and so is a land while another seat's turn still runs."""
        name, turn.pending_land = turn.pending_land, None
        reply, turn.sticky_reply = turn.sticky_reply, None
        if not name or turn.cancelled.is_set():
            return
        if turn.owner_moved or self._seat_turns_map():
            why = ("you switched seats during the turn" if turn.owner_moved
                   else "another seat's turn is running")
            self.send({"type": "meta_message", "level": "info",
                       "text": f"{turn.seat} asked to switch to {name} — not applied: {why}"})
            return
        if self._turn_mutation_busy():
            # The worker holds a unit: the face's own queue flushes it after.
            self._pending_door_land = name
            self._deferred_land_sticky_reply = reply if ok else None
            return
        self._apply_door_land(name)
        if reply and ok:
            try:
                self._stick_switch_reply_on_arrival(reply)
            except Exception:  # noqa: BLE001 — the reply is already on the departure record
                pass

    def _land_seat_reply_away(self, turn: Any, reply: str, speaker: str, *, model: str = "") -> None:
        """An off-screen seat's reply lands the way a house job's does
        (``_land_job_reply``): one receipt row (seat · talk · time, the ask as
        its body), then the bubble under the seat's own chip, and the talk
        tape so a reconnect replays it. ``landed`` keeps the live stream of
        the seat on screen intact. Its memory already holds the turn."""
        who = speaker or turn.seat
        self.send({"type": "tool_finished", "name": f"{who} · talk",
                   "args_preview": f"{turn.elapsed():.0f}s", "is_error": False,
                   "duration_s": None, "content": turn.ask})
        self.send(serialize_event(AssistantAnswer(
            markdown=reply, streamed=False, mode="chat", mode_color="magenta",
            role=who, model=model or None, landed=True)))
        self._finish_talk_turn(reply, who, turn=turn)

    def _land_turn_sources(self, sources: "list[dict]", who: str = "", *, tape: bool = True) -> None:
        """The Google Search sources a seat's grounded lookup named this turn
        (gemini-sandbox ``ground``: the card's own numbered list, read by
        ``gemini_sandbox.answer_sources``), as one row of link chips under the
        reply: a ``sources`` event on the wire and a ``sources`` row on the talk
        tape, so a reload replays it. Deduped by link, at most 20, http(s)
        only; nothing at all when no source came."""
        items: list[dict[str, str]] = []
        seen: set[str] = set()
        for src in sources or ():
            uri = str((src or {}).get("uri") or "").strip() if isinstance(src, dict) else ""
            if not uri.lower().startswith(("https://", "http://")) or uri in seen or len(items) >= 20:
                continue
            seen.add(uri)
            items.append({"title": str(src.get("title") or "")[:120], "uri": uri[:500]})
        if not items:
            return
        self.send({"type": "sources", "items": items, "who": who})
        if not tape:
            return
        try:
            self._talk_tape.append({"role": "sources", "who": who, "items": items,
                                    "text": " · ".join(i["title"] or i["uri"] for i in items)})
        except Exception:  # noqa: BLE001 — the row is already on the glass
            pass

    def _land_turn_notes(self, notes: "list[str]", *, tape: bool = True) -> None:
        """The harness's notes about a turn (action_claims: "no card ran this
        turn — nothing was done"), each its own row after the reply: a
        ``meta_message`` of kind ``turn_note`` on the wire, and a ``note`` row
        on the talk tape so a reload replays it under the reply (``tape``:
        a talk turn's; a lab turn's tape is the project's turn files)."""
        for note in notes or ():
            self.send({"type": "meta_message", "text": note, "level": "warn",
                       "kind": "turn_note"})
            if not tape:
                continue
            try:
                self._talk_tape.append({"role": "note", "text": note})
            except Exception:  # noqa: BLE001 — the row is already on the glass
                pass

    def _flush_deferred_land_and_stick_reply(self, ok: bool) -> None:
        """Apply a queued ``land:*`` and stick the switch reply on arrival."""
        pending_land = self._pending_door_land
        sticky_reply = getattr(self, "_deferred_land_sticky_reply", None)
        self._deferred_land_sticky_reply = None
        try:
            self._flush_deferred_door_land()
        except Exception:  # noqa: BLE001
            pass
        if pending_land and sticky_reply and ok:
            try:
                self._stick_switch_reply_on_arrival(sticky_reply)
            except Exception:  # noqa: BLE001
                pass

    def _finish_unit(self, ok: bool, *, done: bool = True) -> None:
        """Chrome refresh + turn_done after a completed (non-deferred) unit.

        ``done=False``: a seat's turn that landed off screen — chrome follows
        the seat on screen, but no turn_done (it would settle that seat's live
        stream and free a unit the client never sent)."""
        # Door land:* queued mid-turn — apply now that _agent_running is clear.
        self._flush_deferred_land_and_stick_reply(ok)
        try:
            sink = getattr(getattr(self.state, "console", None), "file", None)
            if sink is not None and hasattr(sink, "flush"):
                sink.flush()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.drain_outbox_to_wire()
        except Exception:  # noqa: BLE001
            pass
        # Code turns consume once-files inside drive_turn; chat does it in
        # _oneshot. Re-project the chip so a used pin disappears.
        self._emit_focus_state(even_empty=False)
        pack_changed = False
        try:
            pack_changed = self.deck.sync_pack()
        except Exception:  # noqa: BLE001
            pack_changed = False
        stream_replies = 0
        try:
            self.deck.finish_hire_flow_if_pending(ok)
            stream_replies = self.deck.bump_stream_reply_if_needed(ok)
        except Exception:  # noqa: BLE001
            stream_replies = 0
        self._apply_workbench_chrome()
        self.send(self.mode_state())
        self.send(self.chrome_state())
        self.deck.send_snapshot()
        if pack_changed:
            try:
                self.send(self.pane_catalog())
            except Exception:  # noqa: BLE001
                pass
        if not done:
            if stream_replies:
                self.send({"type": "stream_replies", "stream_replies": stream_replies})
            return
        self.send({
            "type": "turn_done",
            "ok": ok,
            "exit_code": 0 if ok else 1,
            "stream_replies": stream_replies,
        })

    def worker(self) -> None:
        """Session worker: hard work is one-at-a-time; agent turns go bg (M2.2).

        Returns ``\"bg\"`` from run_* means an agent/persona thread owns
        completion (busy_state + final turn_done)."""
        while not self._shutdown.is_set():
            try:
                text = self._inputs.get(timeout=0.25)
            except queue.Empty:
                self._cc_tick()   # CC accountability (cc_watch): lands / late
                self._watch_tick()   # the watch engine's face runner (E0)
                self._jobs_tick()    # durable jobs' face runner (durable-jobs J2)
                self._door_tick()    # the box's door on this machine (mojo-at-hand Q0)
                self._owner_asks_tick()   # durable jobs waiting on the owner (J3)
                self._durable_done_tick()   # a durable job that finished: its line and its file (P3)
                self._radio_tick()   # the radio's now-playing line (proposals/radio.md R1)
                self._stuck_tick()   # the turn on screen looks stuck: the buglog pill (2026-10-25)
                self._transport_tick()   # the transport bar: what is playing (2026-10-25)
                self._admin_tick()   # the admin badge: desk admin's lock and its idle window (2026-10-28)
                from xlii.serve_face.router_strip import router_tick

                router_tick(self)    # the coding router's lanes strip (coding-router R3)
                self._durable_board_tick()   # an open jobs pane follows the durable records
                try:
                    from xlii.glass import live_chrome
                    from xlii.face_remote import reconcile_bridge

                    reconcile_bridge(self)
                    g, m, v = live_chrome()
                    prev = getattr(self, "_glass_sig", None)
                    from xlii import xlii_debug

                    sig = (g, m, v, xlii_debug.on())    # a /xlii-debug flip repaints the chrome
                    if sig != prev:
                        self._glass_sig = sig
                        self.send(self.chrome_state())
                except Exception:
                    # Idle-tick chrome sync: a failed reconcile or a dead
                    # socket is retried on the next poll.
                    pass
                continue
            if self._agent_busy_here() and not self._allowed_while_agent(text):
                self.send({"type": "meta_message",
                           "text": "an agent turn is running — /btw <note> to steer, "
                                   "stop to halt, /jobs to watch; shell lines still run",
                           "level": "warn"})
                self.send({"type": "turn_done", "ok": True, "exit_code": 0})
                continue
            if not isinstance(text, QuietLine):   # a strip click asks nothing
                try:
                    self.deck.note_submitted_command(text)
                except Exception:  # noqa: BLE001
                    pass
            self._busy.set()
            ok = True
            deferred = False
            try:
                if self.posture == "chat":
                    result = self._run_chat_input(text)
                else:
                    result = self._run_code_input(text)
                if result == "bg":
                    deferred = True
                    ok = True
                else:
                    ok = bool(result)
            except Exception as e:  # noqa: BLE001 — surface, keep serving
                self.send({"type": "meta_message",
                           "text": f"{type(e).__name__}: {e}", "level": "error"})
                ok = False
            finally:
                try:
                    self.deck.flush_lookup_fold()   # a lookup's ↩ row, after its answer
                except Exception:  # noqa: BLE001 — the row never blocks the turn
                    pass
                self._busy.clear()
                if deferred:
                    # Free the prompt; agent thread still running.
                    self._send_busy_state(hard=False, agent=self._agent_busy_here())
                else:
                    self._finish_unit(ok)

    def _echo_input(self, text: str) -> None:
        """Paint what they typed. Slash/shell were silent — the transcript
        then looked like leftover output with no command."""
        from xlii.repl_redact import redact_repl_display
        from xlii.status import overlay_word

        display = redact_repl_display(text)
        kind = classify_user_kind(
            text, posture=self.posture, overlay=overlay_word(self.state),
        )
        self.send(serialize_event(UserTurn(display, kind=kind)))

    # ---------------------------------------------------- chat posture ([M])

    def _run_chat_input(self, text: str):
        stripped = text.lstrip()
        cc_seats: "list[str]" = []
        if stripped.startswith("/"):
            return self._run_chat_command_input(text)
        if stripped.startswith("@"):
            # `@dj play pink floyd` — a direct ask to a seat. The command path
            # echoes what the owner typed; process_repl_input turns it into
            # /seat run. Not a seat → ordinary talk below.
            from xlii.roster import direct_ask_line

            if direct_ask_line(stripped):
                return self._run_chat_command_input(text)
        if "@" in stripped:
            # "can you have @sarah find out about xyz" — a CC: the ask goes to
            # the seat in the owner's words and Mojo watches it (cc_watch).
            from xlii.cc_watch import cc_mentions

            seats = cc_mentions(stripped)
            if seats and not getattr(getattr(self.state.agent, "session", None), "seat_room", ""):
                # Mojo reads it like any message and does the handoff itself
                # (assign_seat), passing only what the ask refers to.
                cc_seats = seats
        desk = False
        try:
            from xlii.desk import is_desk_nav

            desk = is_desk_nav(stripped)
        except Exception:
            desk = False
        if stripped.startswith("!") or stripped.startswith("?>") or desk:
            return self._run_chat_command_input(text)
        if self._lab_turn_running():
            self.send({"type": "meta_message",
                       "text": "an agent turn is already running — stop to halt it",
                       "level": "warn"})
            return True

        import os

        from xlii.chat_backend import GigError
        from xlii.cmds.sessions.ask import PersonaProjectError, run_persona_oneshot
        from xlii.cmds.sessions.resolve import _lookup_persona, ensure_default_persona
        from xlii.persona import DEFAULT_PERSONA_ID, talk_persona_id
        from xlii.repl_cmds.mojo import build_mojo_ambient

        state = self.state
        persona_id = talk_persona_id(state=state, project=state.project, cfg=state.cfg)
        # One turn per seat (owner, 2026-10-10): another seat may be working;
        # this one may not be asked twice at once.
        if persona_id in self._seat_turns_map():
            self.send({"type": "meta_message",
                       "text": f"{persona_id}'s turn is already running — stop to halt it",
                       "level": "warn"})
            return True
        persona = _lookup_persona(persona_id)
        if persona is None:
            if persona_id == DEFAULT_PERSONA_ID:
                persona = ensure_default_persona()
            else:
                self.send({"type": "meta_message",
                           "text": f"persona {persona_id!r} not found "
                                   "(check the project's persona binding)",
                           "level": "error"})
                return False

        from xlii.bearings import face_surface

        surface = face_surface(self)
        # Two-project seat room, FACE half: [M] turns run a TRANSIENT oneshot —
        # the live agent /chat switched never runs here, so the room contract
        # must ride into THIS path (2026-09-21: banner said mcTesty, every
        # dispatch inspected the island). A seat also never drinks from Mojo's
        # ambient fusion — the journal/wiki blob is the desk mouth's
        # bloodstream, and it leaked platform self-doc ("Project Shadow
        # journal") into sarah's replies as "files you just pasted".
        # ``sitting`` stays the TURN-START project marker — the after-turn
        # repaint compares state.project against it to detect a mid-turn
        # switch, and pointing it at the room's desk made every seat turn
        # read as one (the 2026-09-21 "weaseled back to mojo" phantom).
        # ``work_desk`` is where the seat's workers stand.
        sitting = getattr(state, "project", None)
        work_desk = sitting
        seat_role = ""
        room = None
        if getattr(getattr(state.agent, "session", None), "seat_room", ""):
            from xlii.seat_room import resolve_seat_room

            try:
                loadout = persona.loadout() if hasattr(persona, "loadout") else {}
            except Exception:
                loadout = {}
            room = resolve_seat_room(
                str(state.agent.session.seat_room),
                desk=getattr(state.agent, "lab_project", None),
                island=sitting,
                loadout=loadout,
            )
        desk = ""
        desk_t0 = 0.0
        # The turn's ambient as named parts (turn_prompt.TurnAmbient): one
        # fused string on a fresh one-shot, as it always was; tail sections on
        # the seat's talk thread (talk_thread.py).
        from xlii.turn_prompt import TurnAmbient

        ambient = TurnAmbient()
        if room is not None:
            if room.desk is not None:
                work_desk = room.desk
            seat_role = room.role
            # A seat never drinks Mojo's journal/wiki fusion — its ambient
            # is the desk line, nothing else.
            ambient.add("desk line", room.desk_line)
        else:
            ambient.extend(build_mojo_ambient(state, text, surface=surface))
            # social-watch S2: the desk note — what crossed the desk since the last
            # one, code-built and token-capped — rides Mojo's turn only: never a
            # seat's, never another named persona's (a chat/<name> island, a bound
            # persona). Built here at desk_t0 and marked at that same time once
            # Mojo has read it, so paper landing while the turn runs is on the
            # next note, never lost between the read and the mark.
            if not self._named_chat_persona():
                try:
                    from xlii.watch_digest import desk_note

                    desk_t0 = time.time()
                    desk = desk_note(getattr(state, "cfg", None), now=desk_t0)
                except Exception:  # noqa: BLE001 — an unreadable desk is silence, never a lost turn
                    desk = ""
            ambient.add("desk note", desk)
            if cc_seats:
                from xlii.cc_watch import cc_note

                ambient.add("cc", cc_note(cc_seats))
        cc_board, cc_before = self._cc_snapshot() if cc_seats else (None, set())
        background = not os.environ.get("XLII_FG_TURNS")
        turn = self._start_seat_turn(persona_id, text, background=background)
        if turn is None:
            self.send({"type": "meta_message",
                       "text": f"{persona_id}'s turn is already running — stop to halt it",
                       "level": "warn"})
            return True
        try:
            attachments = self._chat_attachments()
            # The --once pins ride THIS turn and are spent now, on the desk
            # they were pinned on: an owner switch mid-turn flushes that desk's
            # session.json, so spending them at the end missed it (or spent the
            # other seat's).
            try:
                consume = getattr(state, "consume_once_attachments", None)
                if callable(consume):
                    consume()
            except Exception:  # noqa: BLE001 — a pin that stays is shown on the chip
                pass
            self._echo_input(text)
            self._begin_talk_turn(text, turn=turn)

            from xlii.repl_cmds.mojo import resolve_mojo_hire

            hire = resolve_mojo_hire(state)
        except BaseException:
            self._end_seat_turn(turn)
            raise
        # The turn's own console: what it prints and streams reaches the wire
        # only while its seat is on screen (owner switches seats mid-turn).
        console = (TurnConsole(state.console, lambda: self._seat_turn_on_screen(turn))
                   if state.console is not None else None)

        # action_claims: the harness's notes about this turn land after its
        # reply (the agent hands them here instead of printing them mid-stream).
        turn_notes: "list[str]" = []
        # antigravity A3: the Google Search sources a grounded lookup named this
        # turn (gemini-sandbox ground) land as chips under the reply.
        turn_sources: "list[dict]" = []
        # The routing check's hint (proposals/house-map.md M2): a proposal row
        # under the reply, its line asking the seat the check picked.
        turn_hints: "list[tuple[str, str]]" = []

        def _hold(agent: Any) -> None:
            turn.agent = agent
            agent.turn_note_sink = turn_notes.append
            agent.routing_hint_sink = lambda by, line: turn_hints.append((by, line))
            # paranoid P2: the redacted mark, a row whose button shows what left
            agent.redacted_sink = lambda by, line: turn_hints.append((by, line))
            agent.turn_sources_sink = turn_sources.extend
            # the re-ask's answer streams fresh: the claim it answers leaves the glass
            agent.stream_break_sink = (
                lambda: self._seat_turn_on_screen(turn) and self.send({"type": "stream_break"}))
            if work_desk is not None:
                agent.lab_project = work_desk
            if room is not None and room.desk is not None:
                # REPL parity (_point_seat_room_at_desk): the seat's OWN tools
                # stand at the desk too, not just its workers. Persistence rides
                # the persona profile + desk_project, never agent.project, so
                # the island tape is untouched (2026-09-23: mason/howie read
                # their island instead of the desk on the face).
                agent.project = room.desk
            if room is not None:
                from xlii.seat_room import mark_session

                try:
                    mark_session(agent.session, room)
                except Exception:
                    pass  # a session double without the room fields keeps no mark; the arrival still binds
            # The sitting as this turn's tools see it: the live session with
            # the project pinned where the turn started (assign_seat posts
            # against it; an owner switch mid-turn must not move it).
            agent.sitting = TurnSitting(state, sitting)
            try:
                agent.session.door_surface = surface
                agent.session.emit_door = lambda payload: self._emit_door(payload, turn=turn)
                # Mojo's hand arms only for the face's own window on this
                # machine: never a glass sitting, a phone dress, or a client
                # that is not on loopback (operator-hand rule 2)
                if self._client_is_local_desk():
                    agent.session.local_desk = True
            except Exception:
                pass  # a session double without door fields keeps no door; the arrival still binds

        def _oneshot() -> bool:
            # Everything this turn raises — a gate, a prompt, a shell — is
            # its own (xlii.turn_owner): Stop on another seat leaves it be.
            with owned_by(turn):
                return _oneshot_body()

        def _oneshot_body() -> bool:
            # Stage 1 of Mojo's front door (xlii.reflex): a plain xlii
            # question goes straight to a system agent. Mojo's turns only —
            # a seat room is already a specialist.
            front_reply = None
            mouth_before = str(getattr(self, "_mouth_seat", "") or "")
            if room is None and not cc_seats:
                from xlii.handoff import face_front_door

                front_reply, note = face_front_door(self, state, persona, text, work_desk)
                ambient.add("front door", note)
            # seat-look L3: the front-door seat has the mouth while its answer is
            # the last word on the tape; every other talk turn (Mojo, a CC, a
            # room, a dark house, an errored handoff) takes it back — for the
            # seat on screen only: an off-screen turn never repaints the look
            from xlii.handoff import front_door_seat

            if self._seat_turn_on_screen(turn):
                self._mouth_seat = front_door_seat(self) if front_reply is not None else ""
                if front_reply is None and self._mouth_seat != mouth_before:
                    try:
                        self.send(self.chrome_state())      # the tape snaps back before Mojo's reply streams
                    except Exception:  # noqa: BLE001 — _finish_unit re-sends chrome after the turn
                        pass
            try:
                from xlii.chat_tiers import session_chat_tier

                if front_reply is not None:
                    reply = front_reply
                else:
                    reply = run_persona_oneshot(
                        persona, text, pool=state.pool, cfg=state.cfg,
                        console=console, ambient_context=ambient.fused(),
                        thread=self._talk_thread(persona_id),
                        persist=True, drain=False, yolo=self.yolo,
                        attachments=attachments,
                        outbox_dir=getattr(state.agent.session, "outbox_dir", None),
                        on_agent=_hold,
                        cancelled=turn.cancelled.is_set,
                        desk_xli_dir=getattr(state.project, "xli_dir", None),
                        desk_project=work_desk,
                        chat_tier=session_chat_tier(state),
                        hire=hire, surface=surface, seat_role=seat_role,
                        on_stats=lambda st, _t=turn: self._record_talk_stats(st, _t))
                    if desk and not turn.cancelled.is_set():
                        # Mojo read the note: the desk advances to the time it was
                        # read, never before — and not for a turn the owner stopped
                        try:
                            from xlii.watch_digest import mark_noted

                            mark_noted(state.cfg, desk, now=desk_t0)
                        except Exception:  # noqa: BLE001 — the paper shows again next turn
                            pass
            except PersonaProjectError:
                turn.user_row = None
                self.send({"type": "meta_message",
                           "text": f"couldn't open {persona.name}'s memory",
                           "level": "error"})
                return False
            except GigError as e:
                # the seat's own brain is a gig provider it cannot reach — say
                # so plainly, never answer on the home model under its name
                turn.user_row = None
                self.send({"type": "meta_message",
                           "text": f"{persona.name}: {e}", "level": "error"})
                return False
            except Exception:
                turn.user_row = None
                raise
            finally:
                turn_model = str(getattr(turn.agent, "last_turn_model", "") or "")
                try:
                    from xlii.seat_tier import turn_label

                    turn_mode = turn_label(turn.agent)
                except Exception:  # noqa: BLE001 — a label miss must not drop the reply
                    turn_mode = ""
                turn.agent = None
            # Name the speaker on the chip: every talk turn lands on the one
            # tape, so "chat" alone can't tell mojo from sarah from howie.
            if room is not None:
                speaker = room.seat
            elif front_reply is not None:
                from xlii.handoff import front_door_seat

                speaker = front_door_seat(self) or persona.name
            else:
                speaker = persona.name
            # The chip names the brain that answered — one tape now holds
            # several (brains B1); a seat's latest shows the id it resolved to.
            chip_model = " · ".join(x for x in (turn_model, turn_mode) if x)
            # onion pages OP2: a client answered a deal — one note per answer
            # (who, which choice, which version), never the client's text
            from xlii.pages_inbox import tape_notes

            turn_notes.extend(tape_notes())
            turn.landed_here = self._seat_turn_on_screen(turn)
            if not turn.landed_here:
                # The owner moved to another seat while this one worked: the
                # reply lands the way a house job's does, under its own name,
                # and nothing here repaints the seat they are talking to.
                self._land_seat_reply_away(turn, reply or "", speaker or "",
                                           model=chip_model)
                self._land_turn_sources(turn_sources, speaker or "")
                self._land_turn_notes(turn_notes)
            else:
                if turn.pending_land:
                    # Deferred land (default Face path): persist runs before the
                    # switch can apply, so the reply sticks on arrival after it.
                    turn.sticky_reply = reply or ""
                self._finish_talk_turn(reply or "", speaker or "", turn=turn)
                # Immediate land (FG turns / not busy): state.project may already
                # differ — an agent's move, never the owner's seat switch.
                if getattr(state, "project", None) is not sitting and not turn.owner_moved:
                    try:
                        self.sync_stream()
                    except Exception:  # noqa: BLE001 — a repaint miss must not drop the reply
                        pass
                self.send(serialize_event(AssistantAnswer(
                    markdown=reply or "", streamed=True, mode="chat",
                    mode_color="magenta", role=speaker or "",
                    model=chip_model or None)))
                self._land_turn_sources(turn_sources, speaker or "")
                self._land_turn_notes(turn_notes)
                # the routing check disagreed: one row; approve asks that seat,
                # ignoring it is the end of it (never a handoff by itself)
                for by, line in turn_hints:
                    self.send({"type": "proposal", "line": line, "by": by, "name": ""})
                # hand_to (2026-10-25): the seat pointed at another — its pill
                if self._seat_turn_on_screen(turn):
                    from xlii.serve_face.seat_turns import handoff_offer

                    offer = handoff_offer(turn, speaker or "", reply or "")
                    if offer is not None:
                        self.send(offer)
                # The help seat (brains B3): a thin answer earns one row proposing
                # ``@howie >>expert <question>`` — approve reruns it on this tape;
                # ignoring it dismisses it. Never shown twice for one question.
                if not turn_mode:
                    try:
                        from xlii.seat_tier import go_deeper_line, is_thin

                        line = go_deeper_line(speaker or "", text) if is_thin(reply or "") else None
                        if line:
                            self.send({"type": "proposal", "line": line,
                                       "by": f"{speaker} · go deeper", "name": ""})
                    except Exception:  # noqa: BLE001 — a hint that can't be built is just not shown
                        pass
            if cc_seats:
                self._cc_after_turn(text, cc_seats, cc_board, cc_before, project=sitting)
            self.drain_outbox_to_wire()
            return True

        # XLII_FG_TURNS=1: old single-flight path (tests / escape hatch).
        if not background:
            ok = False
            try:
                ok = _oneshot()
            finally:
                self._end_seat_turn(turn)
            self._flush_seat_turn_land(turn, ok)
            self._flush_deferred_land_and_stick_reply(ok)
            return ok
        self._send_busy_state(hard=False, agent=True)

        def _bg() -> None:
            ok = True
            try:
                ok = _oneshot()
            except Exception as e:  # noqa: BLE001
                # off screen, the error names the seat it came from
                who = "" if self._seat_turn_on_screen(turn) else f"{turn.seat} · "
                self.send({"type": "meta_message",
                           "text": f"{who}{type(e).__name__}: {e}", "level": "error"})
                ok = False
            finally:
                self._end_seat_turn(turn)
                try:
                    self._flush_seat_turn_land(turn, ok)
                except Exception:  # noqa: BLE001 — a land miss must not keep the turn open
                    pass
                here = (turn.landed_here if turn.landed_here is not None
                        else self._seat_turn_on_screen(turn))
                self._send_busy_state(hard=False, agent=self._agent_busy_here())
                self._finish_unit(ok, done=here)

        threading.Thread(target=_bg, name="face-chat-turn", daemon=True).start()
        return "bg"

    def _cc_snapshot(self):
        """The board's job ids before a CC turn, to find what Mojo posts."""
        try:
            from xlii.farm import job_board_root
            from xlii.job_board import JobBoard
            from xlii.cc_watch import board_ids

            board = JobBoard(job_board_root(getattr(self.state, "cfg", None)))
            return board, board_ids(board)
        except Exception:  # noqa: BLE001 — no board: the fallback still hands it over
            return None, set()

    def _cc_after_turn(self, text: str, seats: "list[str]", board: Any, before: set,
                       *, project: Any = _NO_PROJECT) -> None:
        """After Mojo's CC turn: watch the ticket Mojo posted for each seat.
        A seat Mojo did not hand it to still gets the ask, verbatim — a CC is
        never dropped on the floor."""
        from xlii.cc_watch import add_watch, new_tickets_for

        cfg = getattr(self.state, "cfg", None)
        ask = text.strip()
        found = new_tickets_for(board, before, seats) if board is not None else {}
        handed: list[str] = []
        for seat, jid in found.items():
            try:
                add_watch(cfg, job_id=jid, seat=seat, ask=ask)
                handed.append(seat)
            except Exception as e:  # noqa: BLE001
                self.send({"type": "meta_message", "level": "warn", "text": f"@{seat}: {e}"})
        missed = [s for s in seats if s not in found]
        if missed:
            handed += self._post_cc_verbatim(ask, missed, project=project)
        if handed:
            mins = int(getattr(cfg, "cc_followup_minutes", 15) or 0)
            who = ", ".join(f"@{s}" for s in handed)
            tail = (f"I'll follow up if it hasn't landed in {mins} min." if mins
                    else "I'll say when it lands.")
            self.send({"type": "meta_message", "level": "info", "text": f"mojo · watching {who} — {tail}"})

    def _post_cc_verbatim(self, ask: str, seats: "list[str]", *,
                          project: Any = _NO_PROJECT) -> "list[str]":
        """The fallback: the owner's words as the task, no brief. ``project``
        is the desk the CC turn started on (the owner may have switched seats
        since); the live one when not given."""
        from xlii.cc_watch import add_watch
        from xlii.jobs import get_registry
        from xlii.seat_run import post_house_seat

        state = self.state
        cfg = getattr(state, "cfg", None)
        desk = getattr(state, "project", None) if project is _NO_PROJECT else project
        handed: list[str] = []
        for seat in seats:
            try:
                ticket, _dispatched = post_house_seat(
                    seat, ask, cfg,
                    registry=get_registry(state),
                    session_project=getattr(desk, "project_root", None),
                    pool=getattr(state, "pool", None),
                    xai_clients=getattr(getattr(state, "agent", None), "xai_clients", None),
                    context=("The owner CC'd you by name in a message to Mojo, their chief of "
                             "staff. The ask is theirs, in their words — do it; Mojo is watching "
                             "for it to land."),
                )
                add_watch(cfg, job_id=ticket.id, seat=seat, ask=ask)
                handed.append(seat)
            except Exception as e:  # noqa: BLE001 — one seat failing must not drop the others
                self.send({"type": "meta_message", "level": "warn", "text": f"@{seat}: {e}"})
        return handed

    def _mojo_reads_report(self, e: dict) -> None:
        """A CC'd job landed: its whole reply goes into Mojo's own memory as
        the end of that exchange, so Mojo's next turn knows what the seat came
        back with (no model turn is spent here). Best-effort."""
        try:
            from xlii.cmds.sessions.resolve import _lookup_persona
            from xlii.persona import talk_persona_id
            from xlii.transcript import write_turn

            state = self.state
            persona = _lookup_persona(talk_persona_id(
                state=state, project=getattr(state, "project", None), cfg=getattr(state, "cfg", None)))
            if persona is None:
                return
            from xlii.reply_home import already_home

            if already_home(persona.turns_dir, str(e.get("id") or "")):
                return    # Mojo's own assign_seat brought this reply home (reply_home.py)
            write_turn(persona.turns_dir, e.get("ask", ""),
                       f"(I handed this to @{e.get('seat')}. Their report:)\n\n{e['reply']}")
        except Exception:  # noqa: BLE001 — the tape row already shows the landing
            pass

    def _watch_tick(self) -> None:
        """The watch engine's runner while the face is open: once a minute,
        one pass on a daemon thread (a fetch on the worker thread would stall
        input). The engine's lock and stamps keep this and the daemon from
        fetching twice. Never raises — an exception here would end worker()."""
        now = time.monotonic()
        if now - getattr(self, "_watch_last", 0.0) < 60.0:
            return
        self._watch_last = now
        if getattr(self, "_watch_busy", False):
            return
        try:
            if getattr(self.state, "cfg", None) is None:
                return
            from xlii.power import house_is_dark

            if house_is_dark():
                return
            self._watch_busy = True
            threading.Thread(target=self._watch_run, name="face-watch", daemon=True).start()
        except Exception:  # noqa: BLE001 — the next minute tries again
            self._watch_busy = False

    def _jobs_tick(self) -> None:
        """Durable jobs' runner while the face is open: once a minute, one pass
        on its own thread (a step can run for hours; the watch pass and input
        never wait on it). The pass lock makes it skip while another runner is
        mid-pass. Never raises — an exception here would end worker()."""
        try:
            jobs = getattr(self, "_jobs", None)
            if jobs is None:
                from xlii.job_runner import BackgroundRunner

                jobs = self._jobs = BackgroundRunner("face", stop=self._shutdown.is_set)
            jobs.tick(getattr(self.state, "cfg", None))
        except Exception:  # noqa: BLE001 — the next minute tries again
            pass

    def close_jobs(self, timeout: float | None = None) -> bool:
        """Face teardown: stop the jobs pass and join it (the running step gets
        its grace, then the job is requeued at its cursor), so closing the face
        never leaves a job ``running`` with an orphaned step. Call it before any
        ``os._exit``. True when no pass is left running."""
        self._shutdown.set()
        jobs = getattr(self, "_jobs", None)
        if jobs is None:
            return True
        try:
            return jobs.close(timeout)
        except Exception:  # noqa: BLE001 — teardown must finish
            return False

    def _watch_run(self) -> None:
        try:
            from xlii.watch_engine import tick
            from xlii.watch_triggers import check_triggers, make_post

            cfg = getattr(self.state, "cfg", None)
            tick(cfg, runner="face", stop=lambda: self._shutdown.is_set())
            from xlii.watch_score import score_new

            score_new(cfg)   # E3: new headlines scored (evaluator or the word list) before the triggers read them
            # E2: trips. Posted through the face's registry, so a brief lands
            # under the seat's chip the way any house job does.
            from xlii.jobs import get_registry

            project = getattr(self.state, "project", None)
            agent = getattr(self.state, "agent", None)
            road = getattr(self, "_mojo_update", None)          # social-watch S1: Mojo's one-shot road
            extra = {"mojo": road} if road is not None else {}
            check_triggers(cfg, runner="face", post=make_post(
                cfg, registry=get_registry(self.state),
                session_project=getattr(project, "project_root", None),
                pool=getattr(self.state, "pool", None),
                xai_clients=getattr(agent, "xai_clients", None), **extra), **extra)
            from xlii.forecast_ledger import resolve_theses

            resolve_theses()   # M4: theses past their horizon, graded by code
        except Exception:  # noqa: BLE001 — a failed pass is the engine's to report
            pass
        finally:
            self._watch_busy = False

    def _mojo_update(self, text: str) -> str:
        """social-watch S1: a trip Mojo owns is one of Mojo's own turns — the
        ask is the brief (fenced rows as data) and the reply lands on the tape
        under Mojo's name, the way a seat's brief lands under the seat's. Runs
        on the watch thread; while the owner's own turn is in flight the
        update waits a pass (NoMojoRoad keeps it pending, never lost)."""
        from xlii.watch_triggers import NoMojoRoad

        if getattr(self, "_talk_in_flight", None) or self._seat_turns_map():
            raise NoMojoRoad("a turn is in flight; the update waits a pass")
        from xlii.cmds.sessions.ask import run_persona_oneshot
        from xlii.cmds.sessions.resolve import _lookup_persona, ensure_default_persona
        from xlii.persona import DEFAULT_PERSONA_ID

        state = self.state
        persona = _lookup_persona(DEFAULT_PERSONA_ID) or ensure_default_persona()
        reply = run_persona_oneshot(
            persona, text, pool=getattr(state, "pool", None), cfg=getattr(state, "cfg", None),
            console=getattr(state, "console", None), persist=True, drain=False,
            desk_project=getattr(state, "project", None), surface="face",
            on_stats=lambda st: self._record_talk_stats(st, None))
        reply = str(reply or "").strip()
        if not reply:
            raise RuntimeError("Mojo answered nothing")
        from xlii.turn_events import AssistantAnswer
        from xlii.ws_protocol import serialize_event

        self.send(serialize_event(AssistantAnswer(
            markdown=reply, streamed=True, mode="chat", mode_color="magenta", role="mojo")))
        append = getattr(self, "_append_talk_turn", None)
        if callable(append):
            try:
                append("assistant", reply, who="mojo")
            except Exception:  # noqa: BLE001 — the row is already on screen
                pass
        return f"mojo:{int(time.time())}"

    def _cc_tick(self) -> None:
        """Idle-loop accountability: report CC'd jobs that landed, nudge once
        about ones past cc_followup_minutes. Throttled; never raises."""
        now = time.monotonic()
        if now - getattr(self, "_cc_last", 0.0) < 5.0:
            return
        self._cc_last = now
        try:
            from xlii.cc_watch import check_watches

            cfg = getattr(self.state, "cfg", None)
            if cfg is None:
                return
            events = check_watches(cfg, minutes=int(getattr(cfg, "cc_followup_minutes", 15) or 0))
        except Exception:  # noqa: BLE001 — a watch hiccup waits for the next tick
            return
        for e in events:
            level = "info" if e.get("kind") == "done" else "warn"
            self.send({"type": "meta_message", "level": level, "text": e.get("text", "")})
            if e.get("kind") == "done" and e.get("reply"):
                self._mojo_reads_report(e)
        # brains B5: soft-cap hints queued by any turn or job, once per window.
        try:
            from xlii.brain_budget import drain

            for h in drain():
                self.send({"type": "meta_message", "level": "warn", "kind": "hint",
                           "text": h.get("text", "")})
        except Exception:  # noqa: BLE001 — the next tick tries again
            pass

    def _try_face_plugin_call(self, text: str) -> bool:
        """Face invoke: `/plugin call` and `__plugin_call__:` work in [M] and [$].

        Chat's slash allowlist denies ``/plugin`` (subscribe/remove stay off that
        surface). The pane Run button is a read of a subscribed API — same as
        the ``plugin_call`` tool. Missing required params seed the input
        instead of firing an empty call.
        """
        from xlii.plugin_call import parse_call_line

        raw = (text or "").strip()
        try:
            parsed = parse_call_line(raw)
        except ValueError as e:
            if raw.startswith("/plugin call") or raw.startswith("__plugin_call__:"):
                self.send({"type": "meta_message", "level": "error", "text": str(e)})
                return True
            return False
        if parsed is None:
            return False
        from xlii.face_panes import _FaceInputSink

        _FaceInputSink(self)._seed_or_start_plugin_call(raw)
        return True

    def _try_face_plan_gateway(self, text: str) -> bool:
        """``/plan`` from [M] is a lab door — flip to [$], then run it there.

        Plan mode writes ``.xlii/plans/`` and investigates a repo. Talk can
        be a research desk, so chat never self-starts PlanController. The
        verb stays on the chat catalog as this gateway.
        """
        raw = (text or "").strip()
        token = raw.split(maxsplit=1)[0].lower() if raw else ""
        if token != "/plan":
            return False
        if not self._enter_lab():
            return True
        flags = {t.lower() for t in raw.split()[1:]}
        from_mojo = bool(flags & {"--from-mojo", "--from-talk", "--add-context"})
        if from_mojo:
            hint = "plan · code mode — carrying recent talk"
        else:
            hint = ("plan · code mode — cold. "
                    "/plan --from-mojo to add recent Mojo talk")
        self.send({"type": "meta_message", "level": "info", "text": hint})
        return bool(self._run_code_input(raw))

    def _try_face_clear_screen(self, text: str) -> bool:
        """``/clear`` · ``/cls`` · ``/clear-screen`` — wipe the glass, keep talk."""
        raw = (text or "").strip()
        token = raw.split(maxsplit=1)[0].lower() if raw else ""
        if token in ("/clear", "/cls", "/clear-screen"):
            self._on_clear_screen()
            return True
        try:
            from xlii.repl import _is_clear_command

            if _is_clear_command(raw):
                self._on_clear_screen()
                return True
        except Exception:
            # The repl helper is optional here — treat the line as ordinary
            # input.
            pass
        return False

    def _try_face_live_command(self, text: str) -> bool:
        """``/live <seat>`` on the face: that seat's live sheet — the radar panel
        at ``radar://seat/<seat>`` (what its cards watch, how often, when last)."""
        parts = (text or "").strip().split()
        if not parts or parts[0] != "/live":
            return False
        seat = parts[1].strip().lower() if len(parts) > 1 else ""
        if not seat:
            self.send({"type": "meta_message", "level": "info",
                       "text": "live: /live <seat> — e.g. /live courier (what its cards watch, and how often)"})
            return True
        if not self.deck.open_panel("radar"):
            self.send({"type": "meta_message", "level": "warn", "text": "live: the radar panel would not open"})
            return True
        try:
            for slot in getattr(self.deck, "slot_ids", ("A", "B")):
                pane = self.deck.pane(slot)
                if pane is not None and type(pane).__name__ == "RadarPane":
                    pane.mount(f"radar://seat/{seat}")
            self.deck.send_snapshot()
        except Exception as e:  # noqa: BLE001 — a problem is a meta line
            self.send({"type": "meta_message", "level": "warn", "text": f"live: {type(e).__name__}: {e}"})
        return True

    def _try_face_stream_command(self, text: str) -> bool:
        """``/stream`` on the face: ask the page to open the stream view."""
        if (text or "").strip() != "/stream":
            return False
        self.send({"type": "stream_view", "open": True})
        return True

    def _try_face_qr_command(self, text: str) -> bool:
        """``/qr`` on the face: the QR gallery over the tape (pairing first)."""
        if (text or "").strip() != "/qr":
            return False
        self.handle_qr_gallery({})
        return True

    def _try_face_preview_command(self, text: str) -> bool:
        """``/preview [file|folder]`` on the face: the picture over the tape
        (image-preview K1) — the terminal's command draws inline instead."""
        raw = (text or "").strip()
        if not (raw == "/preview" or raw.startswith("/preview ")):
            return False
        self.handle_preview({"address": raw[len("/preview"):].strip()})
        return True

    def _try_face_panel_command(self, text: str) -> bool:
        """Handle ``/panel …`` on the face without depending on the TUI host.

        Textual installs a panel host; if that import fails or races, ``/panel``
        used to only print a --tui nudge. The face always owns a Dock — open it.
        """
        raw = (text or "").strip()
        # /home → /panel home. Token is the first word: /home/path is not this verb.
        parts = raw.split(maxsplit=1)
        if parts and parts[0].lower() == "/home":
            from xlii.home_brain import is_brain_request

            if is_brain_request(parts[1] if len(parts) > 1 else ""):
                return False                    # /home brain · /home <provider>: the REPL command
            raw = "/panel home" + (f" {parts[1]}" if len(parts) > 1 else "")
        # /router → the coding router's pane (coding-router R3); with words it
        # is the REPL command's (its usage line)
        if parts and parts[0].lower() == "/router" and len(parts) == 1:
            raw = "/panel router"
        if not (raw == "/panel" or raw.startswith("/panel ")):
            return False
        tokens = raw.split()[1:]
        want_off = False
        target = None
        for t in tokens:
            tl = t.lower()
            if tl in ("off", "close", "hide"):
                want_off = True
            elif tl in ("?", "help", "list", "--help", "-h"):
                self.send({
                    "type": "meta_message", "level": "info",
                    "text": "panel: home|projects|files|git|tasks|jobs|farm|roster|"
                            "seatmake|plan|bookmarks|wiki|docs|locker|skills|"
                            "sources|results|artifacts|menu|gigwork|grid · /panel off",
                })
                return True
            elif tl.startswith("-"):
                continue
            elif target is None:
                target = tl
        if want_off:
            self.deck.close_pane()
            self.send({"type": "meta_message", "level": "info",
                       "text": "panel closed"})
            return True
        # bare /panel → files (explorer), matching the slash command default
        word = target or "files"
        from xlii.face_panes import _SCHEME_TO_PANE, _VIEW_TO_PANE

        # Same maps as FacePanelHost / file_tab targets
        from xlii.repl_cmds.file_tab import _PANEL_TARGETS

        kind, scheme = _PANEL_TARGETS.get(word, ("", None))
        if kind == "files" or word in ("files", "file", "explorer", "vfs"):
            pid = "explorer"
        elif kind == "door" and scheme:
            pid = _SCHEME_TO_PANE.get(scheme) or scheme
        else:
            pid = _VIEW_TO_PANE.get(word) or _SCHEME_TO_PANE.get(word) or word
        self._prefer_home_pack()
        if self.deck.open_panel(pid):
            self.send({"type": "meta_message", "level": "info",
                       "text": f"panel · {pid}"})
        else:
            self.send({"type": "meta_message", "level": "warn",
                       "text": f"couldn't open panel {word!r} "
                               f"(try /panel home or the Keep menu)"})
        return True

    def _run_chat_command_input(self, text: str) -> bool:
        """Run chat-safe slash commands in [M] instead of sending them to mojo.

        The Face's chat posture is a one-shot persona surface for bare text, but
        a slash-prefixed line is still command intent. Scope it like ``xlii
        chat`` so menu-prefilled commands either run through the chat allowlist
        or produce the dispatcher’s normal "not available" note.
        """
        from xlii.repl import process_repl_input
        from xlii.shell_run import styled_events

        self._sync_command_scope()
        if self._try_face_clear_screen(text):
            return True
        refusal = self._seat_turn_refusal(text)
        if refusal:
            self.send({"type": "meta_message", "text": refusal, "level": "warn"})
            return True
        if self._try_face_plan_gateway(text):
            return True
        if not isinstance(text, QuietLine):
            self._echo_input(text)
        if self._try_face_panel_command(text):
            return True
        if self._try_face_preview_command(text):
            return True
        if self._try_face_qr_command(text):
            return True
        if self._try_face_stream_command(text):
            return True
        if self._try_face_live_command(text):
            return True
        if self._try_face_plugin_call(text):
            return True
        posture_before = self.posture
        mode_before = self._profile_mode()
        seat_before = self._screen_seat() if self._seat_turns_map() else ""
        with styled_events():
            rewritten, handled = process_repl_input(self.state, text)
        switched = text.strip().split(None, 1)[0].lower() in ("/chat", "/off", "/code")
        if switched:
            self._mouth_seat = ""                       # seat-look L3: a switch of persona or posture takes the mouth back
        self._resync_posture_after_command(mode_before, text)
        self._snap_back_after_command(text, posture_before)
        if switched:
            self._after_owner_switch(seat_before)
        if getattr(self.state, "pending_persona_switch", None):
            self.state.pending_persona_switch = None
            self.send({"type": "meta_message",
                       "text": "persona switching isn't available on this surface — "
                               "[M] talks to the default persona",
                       "level": "warn"})
        if text.strip() in ("/exit", "/quit"):
            self._request_session_end(reason=text.strip().lstrip("/"))
            return True
        if handled:
            return True
        if rewritten:
            # /get slow path: talk turn, not a lab flip.
            return self._run_chat_input(rewritten)
        # Unknown slash commands must not spend a persona turn or code-agent turn.
        self.send({"type": "meta_message",
                   "text": "slash commands in talk are limited; switch to code mode for code commands",
                   "level": "warn"})
        return True

    # ---------------------------------------------------- code posture ([$])

    def _drive_code_agent(self, prompt: str) -> bool:
        """Run one code-posture agent turn (sync). Used by fg and bg paths."""
        from xlii.conversation import drive_turn
        from xlii.shell_run import styled_events
        from xlii.status import turn_record

        state = self.state
        outcome: list[bool] = [True]

        notes: "list[str]" = []

        def _render(result: Any, _prompt: str) -> None:
            mode, color, role = turn_record(state)
            self.send(serialize_event(AssistantAnswer(
                markdown=getattr(result, "reply", "") or "", streamed=True,
                mode=mode, mode_color=color, role=role)))
            self._land_turn_notes(notes, tape=False)
            notes.clear()
            self.drain_outbox_to_wire()

        def _on_error(exc: Exception) -> None:
            outcome[0] = False
            self.send({"type": "meta_message",
                       "text": f"{type(exc).__name__}: {exc}", "level": "error"})

        agent = state.agent
        before = getattr(agent, "turn_note_sink", None)
        agent.turn_note_sink = notes.append
        try:
            with styled_events():
                drive_turn(state, prompt, state.agent.run_turn,
                           render=_render, on_error=_on_error)
        finally:
            agent.turn_note_sink = before
        return outcome[0]

    # the explicit mode verbs: the user asked for that mode, so no snap-back
    _MODE_VERBS = frozenset({"/code", "/chat", "/off"})

    def _snap_mode(self) -> str:
        cfg = getattr(self.state, "cfg", None)
        v = str(getattr(cfg, "face_snap_mode", "") or "").strip().lower() if cfg is not None else ""
        return v if v in ("chat", "code") else ""

    def _snap_allows(self, want: str) -> bool:
        """Lab only where Ctrl+M would get it: not the phone glass, not a
        seat's locked room, and past the face gate. Talk is always allowed."""
        if want != "code":
            return True
        if self._phone_glass() or self._seat_lock_name():
            return False
        try:
            from xlii.glass import face_may_accept

            return bool(face_may_accept("[$]")[0])
        except Exception:  # noqa: BLE001 — no gate, no automatic lab
            return False

    def _snap_back_after_command(self, text: str = "", before: str = "") -> None:
        """Config "mode after commands" (owner, 2026-09-30): someone who
        prefers talking to the assistant can have every command land back in
        talk — a /switch into a code project no longer drops them in the raw
        shell. Runs after the command's own posture resync. It only undoes a
        flip the COMMAND made (the posture changed while it ran): a flip the user
        made (Ctrl+M, the chip) stands, and the explicit mode verbs are left alone."""
        want = self._snap_mode()
        if not want or want == self.posture or (before and before == self.posture):
            return
        verb = (text or "").strip().split(maxsplit=1)[0].lower() if (text or "").strip() else ""
        if verb in self._MODE_VERBS or not self._snap_allows(want):
            return
        self._set_posture(want)
        try:
            self.send(self.mode_state())
            self.send(self.chrome_state())
            if getattr(self, "_deck", None) is not None:
                self._deck.send_snapshot()
        except Exception:  # noqa: BLE001 — chrome is the client's view only
            pass

    _NO_MODE = object()

    def _profile_mode(self):
        return getattr(getattr(self.state, "profile", None), "mode", None)

    def _resync_posture_after_command(self, mode_before=_NO_MODE, text: str = "") -> None:
        """A slash command can switch the SURFACE server-side (/off leaving a
        seat room via the /code door, /code, /chat). The face's posture chip
        and command scope must follow the state — otherwise the desk wedges:
        chat-scope refusals in a code-mode session while /code says "already
        in code mode" (2026-09-20).

        It follows a CHANGE the command made, not the profile as it stands: a
        code desk's profile always reads "code", so comparing against it
        dropped talk into lab after ANY command — /status, even an unknown
        one (owner, 2026-09-30: "run a command in mojo and it switches to code
        mode immediately"). The explicit verbs still move the face: /code →
        lab, /chat → talk. Called with no ``mode_before`` it keeps the old
        compare-to-the-profile rule."""
        mode = self._profile_mode()
        verb = (text or "").strip().split(maxsplit=1)[0].lower() if (text or "").strip() else ""
        if verb == "/code":
            want = "code"
        elif verb == "/chat":
            want = "chat"
        elif mode_before is self._NO_MODE or mode != mode_before:
            want = mode if mode in ("chat", "code") else None
        else:
            want = None
        if want is None or want == self.posture:
            return
        if want == "code" and self._seat_lock_name():
            return  # a seat's room has no lab; /code there is the REPL's own exit
        if want == "code" and self._phone_glass():
            return  # phone stays talk-only; the state flip is the REPL's own
        self._set_posture(want)
        try:
            self.send(self.mode_state())
            self.send(self.chrome_state())
            if getattr(self, "_deck", None) is not None:
                self._deck.send_snapshot()
        except Exception:  # noqa: BLE001 — chrome is the client's view only
            pass

    def _run_code_input(self, text: str):
        import os

        from xlii.repl import process_repl_input
        from xlii.shell_run import styled_events

        state = self.state
        if self._try_face_clear_screen(text):
            return True
        refusal = self._seat_turn_refusal(text)
        if refusal:
            self.send({"type": "meta_message", "text": refusal, "level": "warn"})
            return True
        if not isinstance(text, QuietLine):
            self._echo_input(text)
        if text.strip() in _UNAVAILABLE_SLASH:
            self.send({"type": "meta_message",
                       "text": f"{text.strip()} is not available on this surface",
                       "level": "warn"})
            return True

        if self._try_face_panel_command(text):
            return True
        if self._try_face_preview_command(text):
            return True
        if self._try_face_qr_command(text):
            return True
        if self._try_face_stream_command(text):
            return True
        if self._try_face_live_command(text):
            return True
        if self._try_face_plugin_call(text):
            return True

        posture_before = self.posture
        mode_before = self._profile_mode()
        seat_before = self._screen_seat() if self._seat_turns_map() else ""
        with styled_events():
            rewritten, handled = process_repl_input(state, text)
        self._resync_posture_after_command(mode_before, text)
        self._snap_back_after_command(text, posture_before)
        if text.strip().split(None, 1)[0].lower() in ("/chat", "/off", "/code"):
            self._after_owner_switch(seat_before)

        # A /chat switch marker can't be honored here (the face's [M] IS the
        # persona door) — consume it so it doesn't fire on a later surface.
        if getattr(state, "pending_persona_switch", None):
            state.pending_persona_switch = None
            self.send({"type": "meta_message",
                       "text": "persona chat isn't available on this surface — "
                               "[M] talks to the default persona",
                       "level": "warn"})

        if text.strip() in ("/exit", "/quit"):
            self._request_session_end(reason=text.strip().lstrip("/"))
            return True
        if handled:
            return True

        prompt = rewritten if rewritten is not None else text

        if os.environ.get("XLII_FG_TURNS"):
            return self._drive_code_agent(prompt)
        if self._agent_running.is_set():
            seats = sorted(self._seat_turns_map())
            note = ("an agent turn is already running — /btw <note> to steer it" if not seats
                    else f"{', '.join(seats)} working in talk — a lab turn waits for it")
            self.send({"type": "meta_message", "text": note, "level": "warn"})
            return True

        self._agent_running.set()
        self._send_busy_state(hard=False, agent=True)

        def _bg() -> None:
            ok = True
            try:
                ok = self._drive_code_agent(prompt)
            except Exception as e:  # noqa: BLE001
                self.send({"type": "meta_message",
                           "text": f"{type(e).__name__}: {e}", "level": "error"})
                ok = False
            finally:
                self._agent_running.clear()
                self._send_busy_state(hard=False, agent=False)
                self._finish_unit(ok)

        threading.Thread(target=_bg, name="face-code-turn", daemon=True).start()
        return "bg"
