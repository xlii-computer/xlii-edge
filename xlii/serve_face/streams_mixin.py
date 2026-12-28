"""Open-stream catalog, peeks, and stream_sync.

Mixin extracted from :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

import re
import time


class FaceStreamsMixin:
    """Open-stream catalog, peeks, and stream_sync."""

    _STREAM_SYNC_MAX = 80  # last N user/assistant lines (not tools)
    # Reserved parked-tape key for the home desk (Home is not a stream, so it
    # has no live_stream_id — but its tape still splices, not erases).
    _HOME_TAPE_KEY = "\x00home"

    @staticmethod
    def _history_text(content) -> str:
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            bits = []
            for part in content:
                if isinstance(part, str):
                    bits.append(part)
                elif isinstance(part, dict) and part.get("type") == "text":
                    bits.append(str(part.get("text") or ""))
            return "\n".join(b for b in bits if b)
        return str(content)

    def _clear_talk_tape(self) -> None:
        """Drop in-memory [M] talk (and any in-flight line) from the glass tape."""
        self._talk_tape.clear()
        self._talk_in_flight = None

    def _park_talk_tape(self, sid: str) -> None:
        """Splice, don't erase: keep the leaving tape under its stream id.

        A project switch is a seam between two tapes. The tape we're leaving —
        including the closing "switched to X" reply that was just born on it —
        is preserved here so re-entering that stream restores it, then the live
        tape is cleared for the target. The home desk has no stream id, so it
        parks under a reserved key. Empty tapes (never talked) don't park.
        """
        key = (sid or "").strip() or self._HOME_TAPE_KEY
        turns = list(self._talk_tape)
        if self._talk_in_flight is not None:
            turns.append({
                k: v for k, v in self._talk_in_flight.items() if k != "in_flight"
            })
        if turns:
            self._parked_tapes[key] = turns[-self._STREAM_SYNC_MAX:]
        else:
            self._parked_tapes.pop(key, None)
        self._clear_talk_tape()

    def _restore_talk_tape(self, sid: str) -> bool:
        """Re-hang a parked tape as the live [M] glass (returning to a seam).

        Consumes the parked record so a later fresh turn on the same stream
        doesn't double-replay it. Returns True when a tape was restored.
        """
        key = (sid or "").strip() or self._HOME_TAPE_KEY
        parked = self._parked_tapes.pop(key, None)
        if not parked:
            return False
        self._talk_tape.clear()
        self._talk_in_flight = None
        self._talk_tape.extend(parked)
        return True

    def _ensure_talk_tape_seeded_from_disk(self) -> bool:
        """Load persona turns into the in-memory tape once when empty.

        Returns True only when this call populated an empty tape from disk.
        """
        if self._talk_tape or self._talk_in_flight is not None:
            return False
        seeded = self._seed_talk_from_disk()
        if seeded:
            self._talk_tape.extend(seeded)
            return True
        return False

    def _stream_turns_unfiltered(self) -> list[dict[str, str]]:
        """Tape lines before glass-clear filtering and the stream cap."""
        code_turns = self._code_agent_turns()
        if not (self._phone_glass() or self.posture == "chat"):
            return code_turns
        self._ensure_talk_tape_seeded_from_disk()
        talk_turns = list(self._talk_tape)
        if self._talk_in_flight is not None:
            talk_turns.append(dict(self._talk_in_flight))
        # Every seat's in-flight line: one tape holds them all, in start order.
        seat_turns = sorted((getattr(self, "_seat_turns", None) or {}).values(),
                            key=lambda t: t.started)
        for t in seat_turns:
            row = t.user_row   # one read: the turn's thread may clear it meanwhile
            if row:
                talk_turns.append(dict(row))
        return talk_turns + code_turns

    def stream_turns(self) -> list[dict[str, str]]:
        """This project's tape: user/assistant lines from the live history.

        Tools stay off the replay. Caps at ``_STREAM_SYNC_MAX`` so a long
        room doesn't flood the wire. Phone/chat posture merges the in-memory
        talk tape (and persona turns on disk when the tape is empty).
        A persisted glass-clear mark hides turns that were wiped from the UI.
        """
        merged = self._stream_turns_unfiltered()
        try:
            from xlii.face_glass_clear import filter_turns_after_clear

            merged = filter_turns_after_clear(
                merged, getattr(self.state, "project", None),
            )
        except Exception:
            pass  # an unreadable glass-clear mark hides nothing — the full tape is the safe view
        return merged[-self._STREAM_SYNC_MAX:]

    def _code_agent_turns(self) -> list[dict[str, str]]:
        from xlii.action_claims import HISTORY_TAIL, UNBACKED_LINE, is_harness_note, strip_seed_marks

        agent = getattr(self.state, "agent", None)
        hist = list(getattr(agent, "history", None) or [])
        out: list[dict[str, str]] = []
        note_due = False
        for i, msg in enumerate(hist):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            if is_harness_note(msg):
                # the harness's re-ask is never the owner's line; its outcome
                # lands as the note row under the reply that followed it
                note_due = getattr(msg, "outcome", "") == "unbacked"
                continue
            nxt = hist[i + 1] if i + 1 < len(hist) else None
            if role == "assistant" and is_harness_note(nxt):
                continue   # the claim the re-ask answered: the reply after it is the turn's
            text = self._history_text(msg.get("content")).strip()
            if role == "assistant" and text.endswith(HISTORY_TAIL):
                note_due = True                      # a settled turn's unbacked claim
            text = strip_seed_marks(text).strip()   # a re-seeded turn shows as it was said
            if not text:
                continue
            if len(text) > 8000:
                text = text[:8000] + "\n…"
            out.append({"role": role, "text": text})
            if role == "assistant" and note_due:
                out.append({"role": "note", "text": UNBACKED_LINE})
                note_due = False
        return out[-self._STREAM_SYNC_MAX:]

    # ------------------------------------------------ panel-hub H1: fold-back row

    def panel_fold_back(self, address: str) -> bool:
        """A panel folded back (asked-while-open, or collapsed): land ONE
        ``↩ <label>`` row on the tape at this point — in memory, on the wire,
        and in the hole tape on disk (an empty turn with a ``panel:`` mark, so
        a replayed tape re-renders it). Consecutive fold-backs of the same
        panel with no turn between them collapse into one row. Opening a panel
        never calls this. Code posture: the live row and the disk record land;
        the code tape itself replays from ``agent.history``, which has no room
        for a non-message row — the talk tape is the per-hole record."""
        from xlii.panel_views import panel_key, panel_row, write_panel_return

        addr = panel_key(address)
        if not addr:
            return False
        if getattr(self, "_last_panel_fold", "") == addr:
            return False
        self._last_panel_fold = addr
        row = panel_row(addr)
        self._talk_tape.append(dict(row))
        try:
            self.send({"type": "panel_return", **row})
        except Exception:  # noqa: BLE001 — a dead socket is not a lost row
            pass
        try:
            write_panel_return(self._talk_seed_turns_dir(), addr)
        except Exception:  # noqa: BLE001
            pass
        return True

    def _append_talk_turn(self, role: str, text: str, who: str = "") -> None:
        self._last_panel_fold = ""  # a turn landed — the next fold-back is a new row
        line = (text or "").strip()
        if not line:
            return
        if len(line) > 8000:
            line = line[:8000] + "\n…"
        row = {"role": role, "text": line}
        if who:
            row["who"] = who   # the speaker, so a replayed tape keeps its chip
        self._talk_tape.append(row)

    def _begin_talk_turn(self, text: str, turn=None) -> None:
        """The owner's line, in flight until its reply lands. ``turn`` (a
        seat_turns.SeatTurn) holds that seat's own line, so two seats working
        at once never overwrite each other's."""
        self._last_panel_fold = ""  # a turn landed — the next fold-back is a new row
        line = (text or "").strip()
        if not line:
            return
        if len(line) > 8000:
            line = line[:8000] + "\n…"
        row = {"role": "user", "text": line, "in_flight": True}
        if turn is not None:
            turn.user_row = row
        else:
            self._talk_in_flight = row

    def _finish_talk_turn(self, reply: str, who: str = "", turn=None) -> None:
        if turn is not None:
            row, turn.user_row = turn.user_row, None
        else:
            row, self._talk_in_flight = self._talk_in_flight, None
        if row is not None:
            self._talk_tape.append({k: v for k, v in row.items() if k != "in_flight"})
        self._append_talk_turn("assistant", reply, who)

    def _talk_seed_turns_dir(self):
        """Where the FACE talk tape seeds from — the current project's own hole
        tape (``hole_tape_dir``). ``None`` → a persona island / unbound desk,
        where the caller falls back to the persona's own ``turns_dir``. Only the
        DISPLAYED view; the persona MEMORY store (search_project) is separate."""
        from xlii.project_paths import hole_tape_dir

        return hole_tape_dir(getattr(self.state, "project", None))

    def _seed_talk_from_disk(self) -> list[dict[str, str]]:
        """Load recent talk turns when the in-memory tape is empty.

        Seeds from the current PROJECT's tape (per-project coherence) — falling
        back to the persona store only for persona-island folders."""
        try:
            from xlii.action_claims import UNBACKED_LINE
            from xlii.cmds.sessions.resolve import _lookup_persona, ensure_default_persona
            from xlii.persona import DEFAULT_PERSONA_ID, talk_persona_id
            from xlii.panel_views import panel_row_from_turn
            from xlii.reply_home import tape_row
            from xlii.transcript import load_recent_turns

            state = self.state
            turns_dir = self._talk_seed_turns_dir()
            if turns_dir is None:
                # Persona island (chat/<name>): the persona's own store.
                persona_id = talk_persona_id(
                    state=state, project=state.project, cfg=state.cfg,
                )
                persona = _lookup_persona(persona_id)
                if persona is None and persona_id == DEFAULT_PERSONA_ID:
                    persona = ensure_default_persona()
                if persona is None:
                    return []
                turns_dir = persona.turns_dir
            out: list[dict[str, str]] = []
            for t in load_recent_turns(turns_dir, 40):
                prow = panel_row_from_turn(t)
                if prow is not None:
                    out.append(prow)  # H1: a fold-back row replays as itself
                    continue
                home = tape_row(t)
                if home is not None:
                    out.append(home)  # a seat's carried reply replays under the seat's name
                    continue
                if getattr(t, "user", ""):
                    out.append({"role": "user", "text": str(t.user)[:8000]})
                if getattr(t, "assistant", ""):
                    out.append({"role": "assistant", "text": str(t.assistant)[:8000]})
                if UNBACKED_LINE in (getattr(t, "harness", None) or ()):
                    out.append({"role": "note", "text": UNBACKED_LINE})
            return out[-self._STREAM_SYNC_MAX:]
        except Exception:
            return []

    def _emit_resume_meta_from_disk(self) -> None:
        """Honest floor: disk-seeded tape after a dead backend respawn."""
        if not (self._phone_glass() or self.posture == "chat"):
            return
        if self._disk_resume_announced:
            return
        if not self._ensure_talk_tape_seeded_from_disk():
            return
        self._disk_resume_announced = True
        seeded = list(self._talk_tape)
        if not seeded:
            return
        try:
            from xlii.face_receipt import read_face_receipt

            rec = read_face_receipt()
            reason = str(rec.get("reason") or "")
            if reason not in {"stdin", "idle", "ttl", "linger", "crash", "revoke"}:
                return
            when = rec.get("at")
            age = ""
            try:
                stamp = int(time.time() - float(when))
                if stamp < 0:
                    stamp = 0
                age = f"{stamp}s ago"
            except (TypeError, ValueError):
                age = ""
            n = len(seeded)
            self.send({
                "type": "meta_message",
                "level": "info",
                "text": (
                    f"resumed from disk · {n} turns · background jobs from the "
                    f"previous session are not recoverable · last ended: "
                    f"{reason} {age}".strip()
                ),
            })
        except Exception:
            pass  # the resume note is a courtesy; a missing or odd receipt leaves the tape as seeded

    def live_stream_id(self) -> str:
        row = self.live_stream_row()
        return str((row or {}).get("id") or "")

    def live_stream_row(self) -> dict[str, str] | None:
        try:
            from xlii.project_paths import is_home_desk_project

            proj = getattr(self.state, "project", None)
            if proj is None or is_home_desk_project(proj):
                return None
        except Exception:
            proj = getattr(self.state, "project", None)
            if proj is None:
                return None
        return self._stream_row_from_project(proj)

    def open_streams(self) -> list[dict[str, str]]:
        return list(self._open_streams)

    def stream_by_id(self, sid: str) -> dict[str, str] | None:
        want = (sid or "").strip()
        for row in self._open_streams:
            if row.get("id") == want:
                return row
        return None

    def _stream_row_from_project(self, project) -> dict[str, str] | None:
        from pathlib import Path as P

        name = (getattr(project, "name", "") or "").strip()
        root = getattr(project, "project_root", None)
        if not name or root is None:
            return None
        try:
            path = str(P(root).expanduser().resolve())
        except OSError:
            path = str(root)
        sid = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")[:40] or "proj"
        taken = {r["id"] for r in self._open_streams if r.get("path") != path}
        if sid in taken:
            sid = f"{sid}-{abs(hash(path)) % 10000}"
        kind = "lab"
        try:
            from xlii.recent_desks import _kind_of

            kind = _kind_of(project)
        except Exception:
            # Kind is cosmetic — fall back to "lab".
            pass
        label = name.split("/", 1)[-1] if name.startswith("chat/") else name
        return {"id": sid, "name": name, "path": path, "label": label, "kind": kind}

    def note_open_stream(self, project) -> None:
        try:
            from xlii.project_paths import is_home_desk_project

            if is_home_desk_project(project):
                return
        except Exception:
            # Best-effort filter — a failed check still lists the stream.
            pass
        row = self._stream_row_from_project(project)
        if not row:
            return
        rest = [r for r in self._open_streams if r.get("path") != row["path"]]
        self._open_streams = [row] + rest

    def forget_open_stream(self, sid: str) -> None:
        want = (sid or "").strip()
        if not want or want == self.live_stream_id():
            return
        self._open_streams = [r for r in self._open_streams if r.get("id") != want]

    def enter_open_stream(self, sid: str) -> bool:
        row = self.stream_by_id(sid)
        if not row:
            return False
        return self.join_project_at(row["path"])

    def stream_turns_for(self, sid: str) -> list[dict[str, str]]:
        if not sid or sid == self.live_stream_id():
            return self.stream_turns()
        # A tape parked at a switch seam is the freshest [M] glass record for
        # that stream (it holds the closing "switched to X" reply). Prefer it
        # over the code-agent stash / disk seed.
        parked = self._parked_tapes.get(sid)
        if parked:
            return list(parked)
        row = self.stream_by_id(sid)
        if not row:
            return []
        name = row.get("name") or ""
        stash = getattr(self.state, "_history_stash", None) or {}
        hist = stash.get(f"code:{name}") or stash.get(f"chat:{name}")
        if hist:
            return self._msgs_to_turns(hist)
        from pathlib import Path as P

        from xlii.panel_views import panel_row_from_turn
        from xlii.transcript import load_recent_turns

        turns_dir = P(row["path"]) / ".xlii" / "turns"
        out: list[dict[str, str]] = []
        try:
            for t in load_recent_turns(turns_dir, 40):
                prow = panel_row_from_turn(t)
                if prow is not None:
                    out.append(prow)  # H1: a fold-back row replays as itself
                    continue
                if getattr(t, "user", ""):
                    out.append({"role": "user", "text": str(t.user)[:8000]})
                if getattr(t, "assistant", ""):
                    out.append({"role": "assistant", "text": str(t.assistant)[:8000]})
        except Exception:
            return []
        try:
            from xlii.face_glass_clear import filter_turns_after_clear

            out = filter_turns_after_clear(out, project_root=row.get("path"))
        except Exception:
            pass  # an unreadable glass-clear mark hides nothing — the full parked tape is the safe view
        return out[-self._STREAM_SYNC_MAX:]

    def _msgs_to_turns(self, hist) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for msg in hist or []:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            text = self._history_text(msg.get("content")).strip()
            if not text:
                continue
            if len(text) > 8000:
                text = text[:8000] + "\n…"
            out.append({"role": role, "text": text})
        return out[-self._STREAM_SYNC_MAX:]

    def emit_stream_peek(self, slot: str, sid: str) -> None:
        row = self.stream_by_id(sid) or {}
        try:
            self.send({
                "type": "stream_peek",
                "slot": slot,
                "id": sid,
                "project": row.get("name") or sid,
                "turns": self.stream_turns_for(sid),
            })
        except Exception:
            # Best-effort peek — the next snapshot repaints the slot.
            pass

    def emit_open_peeks(self) -> None:
        """Re-paint any slot that is looking at a parked tape."""
        deck = getattr(self, "_deck", None)
        if deck is None:
            return
        for slot in ("a", "b"):
            view = deck._slot_get(slot) or ""
            if view.startswith("stream:"):
                self.emit_stream_peek(slot, view.split(":", 1)[1])

    def _bind_open_stream(self, project) -> None:
        """Remember this folder as an open tape; remap if a slot was peeking it."""
        prev_id = getattr(self, "_stream_live", "") or ""
        self.note_open_stream(project)
        new_id = self.live_stream_id()
        self._stream_live = new_id
        deck = getattr(self, "_deck", None)
        if deck is not None:
            deck.remap_streams(prev_id, new_id)
        self.sync_stream()
        self.emit_open_peeks()

    def _stick_switch_reply_on_arrival(self, reply: str) -> None:
        """After a deferred ``land:*``, park+splice left the arrival tape empty.

        ``desk_switch`` queues land while ``_agent_running`` is set, so
        ``run_persona_oneshot`` persists before the switch can run — the
        assistant's "switched — what next?" line must be written onto the
        ARRIVAL hole tape and live talk tape once the land finally applies.
        """
        line = (reply or "").strip()
        if not line:
            return
        try:
            from xlii.project_paths import hole_tape_dir
            from xlii.transcript import write_turn

            tape = hole_tape_dir(getattr(self.state, "project", None))
            if tape is not None:
                write_turn(tape, "", line)
        except Exception:  # noqa: BLE001 — best-effort hole tape; must not block UI
            pass
        self._append_talk_turn("assistant", line)
        try:
            self.sync_stream()
        except Exception:  # noqa: BLE001 — stream repaint is best-effort after land
            pass

    def sync_stream(self) -> None:
        """Push the current project's history onto the Face stream.

        Stream **is** project history. Switch / Home / connect must replace
        the pixels, not keep the last room rolling.
        """
        proj = getattr(getattr(self.state, "project", None), "name", "") or ""
        try:
            self.send({
                "type": "stream_sync",
                "project": proj,
                "turns": self.stream_turns(),
            })
        except Exception:  # noqa: BLE001 — a tape miss must not kill the land
            pass
