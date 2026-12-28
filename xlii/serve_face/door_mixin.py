"""The face's door on this machine (proposals/mojo-at-hand.md Q0): the box
and ``xlii door`` reach the open face through :mod:`xlii.face_door`.

The worker's idle loop calls :meth:`FaceDoorMixin._door_tick`, which opens the
door once and keeps it open while the face serves. Only the real face opens it
(``_door_enabled``, set by ``serve_face`` for its own boot): a test that builds
a ``FaceServer`` never binds a socket in the owner's runtime directory.

A door ``ask`` runs like the phone glass's turn (``server._glass_turn``): it
waits behind a turn already running (saying ``queued`` once), holds
``_agent_running`` while Mojo works, and paints the turn on the face, marked
``box``, through :func:`xlii.face_remote.ingest_local_turn`.

Q2, the face in the tray: ``{"show": true}`` brings the desktop window back —
the face says ``{"host": "show"}`` on the stdout the desktop app read the
handshake from (``_host_out``, set by ``serve_face --handshake`` for its own
boot), and the app shows, raises and focuses its window. ``{"quit": true}``
ends the session the way the menu's Exit does (``_request_session_end``); the
face process then ends, and an app started ``--hidden`` ends with it.

The operator hand (proposals/mojo-operator-hand.md O0, O2). A door turn runs on
its own thread and the ``ask`` stream says what it is doing: ``confirm_waiting``
/ ``confirm_closed`` when a gate opens and closes, ``tool_start`` / ``shell_ran``
as tools run. A gate is answered only in a window the face owns — the full
Face, or the approval card (:mod:`xlii.approve_card`) this mixin raises for a
gate that opens during a box turn. The door carries no verb that answers one;
``{"confirm": …}`` is refused. ``{"cancel": true}`` stops the box's turn and
denies its open gates, as the Face's Stop does. ``"pre_approve": true`` on an
``ask`` waives the prompt for the two lower tiers on that one turn, and only
when the caller is the running tray box. A caller that descends from this face
(an agent's shell, a worker, a harness) is refused everything but ``state``.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from typing import Any, Iterator, Optional, TextIO

_log = logging.getLogger(__name__)
QUEUE_WAIT_S = 600.0           # how long a door line waits behind a running turn
PRE_APPROVED_LINE = "pre-approved for this request: project and network commands"
_USAGE = ("the door takes {\"state\": true}, {\"ask\": \"<line>\"}, {\"cancel\": true}, "
          "{\"show\": true}, {\"quit\": true} or {\"daemon\": \"start|restart|stop\"}")
_PREVIEW = 160                 # characters of a command or a tool's arguments the box is told


class _DoorTurn:
    """One box line while it runs: what the ``ask`` stream still has to say."""

    def __init__(self, *, pre_approve: bool = False) -> None:
        self.events: "queue.Queue[dict]" = queue.Queue()
        self.pre_approve = pre_approve
        self.gates: set[str] = set()        # the confirm ids open during this turn
        self._lock = threading.Lock()

    def take(self, cid: str) -> bool:
        """Drop one open gate; True for the one caller that dropped it (the
        turn's own close and the box leaving can both reach for it)."""
        with self._lock:
            if cid in self.gates:
                self.gates.discard(cid)
                return True
            return False

    def open_gates(self) -> list[str]:
        with self._lock:
            return list(self.gates)


def _clip(text: Any, limit: int = _PREVIEW) -> str:
    one = " ".join(str(text or "").split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


class FaceDoorMixin:
    _door: Any = None
    _door_enabled: bool = False
    _door_note: str = ""
    _host_out: Optional[TextIO] = None          # the desktop app's handshake stdout (Q2)
    _host_lock = threading.Lock()
    _door_turn: Optional[_DoorTurn] = None      # the box line running now
    _card: Any = None                           # the approval card (xlii.approve_card)

    def _door_tick(self) -> None:
        if not getattr(self, "_door_enabled", False):
            return
        door = getattr(self, "_door", None)
        if door is not None and door.running:
            return
        if door is not None and getattr(self, "_door_note", ""):
            return                               # taken / refused once: said, not retried every tick
        from xlii.face_door import DoorError, FaceDoor

        door = FaceDoor(self._door_handle)
        self._door = door
        try:
            where = door.start()
            self._door_note = ""
            _log.info("face door open at %s", where)
        except DoorError as e:
            self._door_note = str(e)
            _log.warning("face door: %s", e)
            return
        # the card is made now, hidden, so a gate is on screen at once
        card = self._approval_card()
        if card is not None and not card.start():
            _log.info("approval card: %s — a box turn's gate is answered in the face", card.note)

    def _door_close(self) -> None:
        door, self._door = getattr(self, "_door", None), None
        if door is not None:
            door.stop()
        card, self._card = getattr(self, "_card", None), None
        if card is not None:
            card.stop()

    # -- the approval card and the box's view of its turn (O0, O2) -------------
    def _approval_card(self) -> Any:
        """This face's card, made on first use. Only the real face has one
        (``_door_enabled``): a test's server never starts a window."""
        card = getattr(self, "_card", None)
        if card is None and getattr(self, "_door_enabled", False):
            from xlii.approve_card import ApprovalCard

            card = ApprovalCard(self._card_answer, lambda: self._host_say("show"))
            self._card = card
        return card

    def _card_answer(self, cid: str, approve: bool) -> None:
        """A click on the card: the same resolve the full Face's answer takes."""
        self.confirm.resolve(cid, approve)

    def _door_tap(self, obj: dict) -> None:
        """Every frame the face is sent, while a box line runs: a gate opening
        raises the card and tells the box one is waiting; its close dismisses
        both; a tool starting or a shell line ending is the box's activity
        line. Display only — nothing here answers anything."""
        turn = getattr(self, "_door_turn", None)
        if turn is None:
            return
        kind = obj.get("type")
        if kind == "confirm_request":
            cid = str(obj.get("id") or "")
            if not cid:
                return
            from xlii.tools import current_confirm_detail

            detail = current_confirm_detail()
            info = {"id": cid, "prompt": str(obj.get("prompt") or ""),
                    "intent": detail.get("intent", ""), "command": detail.get("command", ""),
                    "reason": detail.get("reason", "")}
            card = self._approval_card()
            shown = bool(card is not None and card.show(info))
            with turn._lock:
                turn.gates.add(cid)
            turn.events.put({"confirm_waiting": {
                "intent": info["intent"], "command": _clip(info["command"], 400),
                "card": shown,
                "where": ("the approval window" if shown
                          else "xlii's own window — this xlii could not raise the approval window"),
            }})
        elif kind == "confirm_closed":
            cid = str(obj.get("id") or "")
            if turn.take(cid):
                card = getattr(self, "_card", None)
                if card is not None:
                    card.close(cid)
                turn.events.put({"confirm_closed": {}})
        elif kind == "tool_started":
            turn.events.put({"tool_start": {"name": str(obj.get("name") or ""),
                                            "preview": _clip(obj.get("args_preview"))}})
        elif kind == "shell_ran":
            turn.events.put({"shell_ran": {"command": _clip(obj.get("command")),
                                           "exit_code": obj.get("returncode")}})

    def _door_cancel(self) -> dict:
        """The box's Stop: halt the box's turn and deny its open gates — the
        unowned work, as the Face's Stop reaches a lab turn. A seat working on
        its own turn is left alone."""
        if getattr(self, "_door_turn", None) is None:
            return {"done": True, "ok": False, "text": "no box turn is running"}
        self._turn_cancelled.set()
        self._pending_door_land = None
        self.confirm.deny_all(None)
        self.prompt.cancel_all(None)
        try:
            from xlii.shell_run import kill_live_shell

            kill_live_shell(owner=None)
        except Exception:
            pass  # no live shell to kill
        agent = getattr(self, "_oneshot_agent", None)
        if agent is not None:
            try:
                agent.request_cancel()
            except Exception:
                pass  # the agent is already finishing; the cancel flag is set
        return {"done": True, "ok": True, "text": "stopped"}

    def _door_pre_approve(self, req: dict) -> tuple[bool, str]:
        """``(honoured, why not)`` for an ask's pre-approve hint: only the
        running tray box's (the pid that owns its name on the session bus)."""
        if req.get("pre_approve") is not True:
            return False, ""
        from xlii.face_door import box_owner_pid, current_peer

        box = box_owner_pid()
        peer = current_peer()
        if box and peer and peer == box:
            return True, ""
        return False, "the pre-approval was not from the Mojo box — every command will ask"

    # -- the handler ---------------------------------------------------------
    def _door_state(self) -> dict:
        from xlii.power import house_is_dark

        project = getattr(getattr(self, "state", None), "project", None)
        running = getattr(self, "_agent_running", None)
        busy = getattr(self, "_busy", None)
        return {
            "live": True,
            "project": str(getattr(project, "name", "") or ""),
            "busy": bool((running is not None and running.is_set()) or (busy is not None and busy.is_set())),
            "dark": bool(house_is_dark()),
            "window": getattr(self, "_host_out", None) is not None,
        }

    def _host_say(self, word: str) -> bool:
        """One ``{"host": word}`` line to the desktop app; False when this face
        has no app (a browser face, a test)."""
        out = getattr(self, "_host_out", None)
        if out is None:
            return False
        try:
            with self._host_lock:
                out.write(json.dumps({"host": word}) + "\n")
                out.flush()
        except (OSError, ValueError):
            return False
        return True

    def _door_show(self) -> dict:
        if self._host_say("show"):
            return {"done": True, "ok": True, "text": "xlii is in front"}
        return {"done": True, "ok": False,
                "text": "this xlii has no desktop window (a browser face) — switch to its tab"}

    def _door_daemon(self, verb: str) -> dict:
        """Q3: the daemon from the box. ``start`` uses this face's unlocked
        session key (``/admin unlock``) when it has one, so the box never
        holds the secret; ``needs_key`` says the box should ask for it."""
        from xlii.cmds.daemon import needs_key

        verb = verb.strip().lower()
        key_fn = getattr(self, "_session_launch_key", None)
        session_key = (key_fn() if callable(key_fn) else "") or None
        try:
            if verb == "start":
                from xlii.daemon_lifecycle import start_daemon

                ok, text = start_daemon(session_key=session_key)
                out = {"done": True, "ok": ok, "text": text,
                       "needs_key": (not ok) and needs_key(session_key=session_key)}
            elif verb == "restart":
                from xlii.daemon_lifecycle import restart_daemon

                ok, text = restart_daemon(session_key=session_key)
                out = {"done": True, "ok": ok, "text": text,
                       "needs_key": (not ok) and needs_key(session_key=session_key)}
            elif verb == "stop":
                from xlii.daemon_lifecycle import stop_daemon

                ok, text = stop_daemon()
                out = {"done": True, "ok": ok, "text": text}
            else:
                return {"done": True, "ok": False,
                        "text": f"the door's daemon takes start, restart or stop, not {verb!r}"}
        except Exception as e:  # noqa: BLE001 — said to the box
            return {"done": True, "ok": False, "text": f"{type(e).__name__}: {e}"}
        refresh = getattr(self, "_refresh_daemon_setup_pane", None)
        if callable(refresh):
            try:
                refresh()                                # the face's daemon panel repaints
            except Exception:
                pass  # a panel that is not open has nothing to repaint
        return out

    def _door_quit(self) -> dict:
        threading.Thread(target=self._request_session_end, kwargs={"reason": "box"},
                         name="face-door-quit", daemon=True).start()
        return {"done": True, "ok": True, "text": "xlii is saving and closing"}

    def _door_handle(self, req: dict) -> Iterator[dict]:
        if req.get("state"):
            yield self._door_state()
            return
        from xlii.face_door import current_peer, is_descendant

        peer = current_peer()
        if peer and is_descendant(peer, os.getpid()):
            # an agent's shell, a worker, a harness this face started: the door
            # is the owner's, not a tool call's
            yield {"done": True, "ok": False,
                   "text": "refused: this caller was started by the open xlii itself — "
                           "the door is for the owner's own programs"}
            return
        if "confirm" in req:
            yield {"done": True, "ok": False,
                   "text": "refused: the door approves nothing — a prompt is answered in the "
                           "approval window or in xlii's own window"}
            return
        if req.get("cancel"):
            yield self._door_cancel()
            return
        if req.get("show"):
            yield self._door_show()
            return
        if req.get("quit"):
            yield self._door_quit()
            return
        if req.get("daemon"):
            yield self._door_daemon(str(req.get("daemon")))
            return
        line = str(req.get("ask") or "").strip()
        if not line:
            yield {"done": True, "ok": False, "text": _USAGE}
            return
        pre, why_not = self._door_pre_approve(req)
        yield from self._door_ask(line, pre_approve=pre, note=why_not)

    def _door_ask(self, line: str, *, pre_approve: bool = False, note: str = "") -> Iterator[dict]:
        running: threading.Event = self._agent_running
        busy = getattr(self, "_busy", None)

        def _taken() -> bool:
            return running.is_set() or (busy is not None and busy.is_set())

        if _taken():
            yield {"queued": True, "text": "xlii is working — your line waits for that turn"}
            deadline = time.monotonic() + QUEUE_WAIT_S
            while _taken():
                if time.monotonic() > deadline:
                    yield {"done": True, "ok": False,
                           "text": f"xlii was still working after {int(QUEUE_WAIT_S // 60)} min — try again"}
                    return
                time.sleep(0.25)
        running.set()
        cancelled = getattr(self, "_turn_cancelled", None)
        if cancelled is not None:
            cancelled.clear()                    # a Stop from an earlier turn is not this one's
        try:
            self._send_busy_state(hard=False, agent=True)
        except Exception:
            pass  # no client on the page: the turn still runs
        working: dict = {"working": True}
        if pre_approve:
            working["pre_approved"] = PRE_APPROVED_LINE
        if note:
            working["note"] = note
        yield working
        turn = _DoorTurn(pre_approve=pre_approve)
        result: dict = {"ok": True, "reply": ""}

        def _run() -> None:
            try:
                from xlii.face_remote import ingest_local_turn

                kwargs = {"pre_approve": True} if pre_approve else {}
                reply = ingest_local_turn(self, line, surface="box", **kwargs)
                if isinstance(reply, str) and reply.startswith("[face]"):
                    result["ok"], reply = False, reply[len("[face]"):].strip()
                result["reply"] = reply or ""
            except Exception as e:  # noqa: BLE001 — said to the box, never a dead socket
                result["ok"], result["reply"] = False, f"{type(e).__name__}: {e}"
            finally:
                turn.events.put({"_end": True})

        self._door_turn = turn
        worker = threading.Thread(target=_run, name="face-door-turn", daemon=True)
        ended = False
        try:
            if pre_approve:
                try:
                    self.send({"type": "meta_message", "level": "info", "text": PRE_APPROVED_LINE})
                except Exception:
                    pass  # the tape's note; the box has said it too
            worker.start()
            while True:
                out = turn.events.get()
                if out.get("_end"):
                    ended = True
                    break
                yield out
        finally:
            # The box leaving mid-turn (its process ended, its socket closed)
            # lands here with the turn still running. It fails closed (rule 3):
            # the turn is stopped as Stop stops it, a gate still open is denied
            # and leaves the card, and the face stays held until the turn has
            # really ended — no second turn starts beside an orphan.
            card = getattr(self, "_card", None)
            if not ended and worker.is_alive():
                try:
                    self._door_cancel()
                except Exception:
                    pass  # a face double without the stop pieces: the gates below still close
            for cid in turn.open_gates():
                try:
                    self.confirm.resolve(cid, False)
                except Exception:
                    pass  # already settled
                if turn.take(cid) and card is not None:
                    card.close(cid)
            if not ended and worker.is_alive():
                worker.join(QUEUE_WAIT_S)
            self._door_turn = None
            ok = bool(result["ok"])
            running.clear()
            for step in (lambda: self._send_busy_state(hard=False, agent=False),
                         self._flush_deferred_door_land, self.drain_outbox_to_wire,
                         lambda: self.send({"type": "turn_done", "ok": ok, "exit_code": 0 if ok else 1})):
                try:
                    step()
                except Exception:
                    pass  # page-side cleanup is best-effort; the box has its answer
        yield {"done": True, "ok": bool(result["ok"]), "text": result["reply"]}
