"""Job board, task pills, and task-maker save.

Mixin extracted from :mod:`xlii.serve_face.server`.
"""
from __future__ import annotations

import time

# How often the face looks for durable jobs waiting on the owner (J3).
OWNER_ASKS_EVERY_S = 5.0


def owner_ask_event(rec: dict, *, answerable: bool = True) -> dict:
    """The ``job_ask`` wire event for a durable job waiting on the owner: the
    ask verbatim, and the exact ``/jobs`` lines Approve and Deny send (Yes and
    No for an owner step's question, with the text it shows).
    ``answerable`` is False for a client that may only look (a remote glass
    or phone sitting): it draws the row without buttons."""
    from xlii import job_runs

    ask = rec.get("ask") or {}
    return {
        "answerable": bool(answerable),
        "type": "job_ask",
        "id": rec.get("id"),
        "name": rec.get("name"),
        "request": ask.get("request"),
        "step": ask.get("step"),
        "kind": ask.get("kind"),
        "split": ask.get("split") or "",
        "command": ask.get("command"),
        # an owner step's question (durable jobs J5): the shown text verbatim
        # (escaped at the source), answered Yes / No with the same /jobs lines
        "question": ask.get("kind") == job_runs.QUESTION,
        "show": ask.get("show") or "",
        # a paid /play line in a job (grok-film G3): the card's own preview — the price
        "preview": ask.get("preview") or "",
        # the runner stopped after this paid step started (review H1): it may already be sent
        "replay": (ask.get("replay") or "may already have been sent") if ask.get("again") else "",
        "reason": ask.get("reason"),
        "text": job_runs.ask_line(rec),
        "approve": job_runs.approve_line(rec),
        "deny": job_runs.deny_line(rec),
    }


class FaceJobsMixin:
    """Job board, task pills, and task-maker save."""

    # Job ids whose result has already been laid on the tape (fire-once guard).
    _noted_tape_jobs: set

    def _owner_answers_here(self) -> bool:
        """Only the owner-local face answers: not a remote glass sitting, not a
        phone dress."""
        return not (getattr(self, "_client_glass", False)
                    or getattr(self, "view_posture", "desk") == "phone")

    def _answer_guard(self) -> str:
        """The process's answer guard while this face serves (job_runs)."""
        if getattr(self, "_client_glass", False):
            return "a remote glass sitting cannot answer a durable job — answer at the desk"
        return ""

    def _on_job_answered(self, **event) -> None:
        """Every ``/jobs approve|deny`` answer, refused or not: the face settles
        (or un-settles) the row from this, never from the click."""
        try:
            self.send({"type": "job_answered", "id": event.get("job_id"),
                       "request": event.get("request"), "verdict": event.get("verdict"),
                       "ok": bool(event.get("ok")), "text": str(event.get("text") or "")})
        except Exception:  # noqa: BLE001 — a lost notice never changes the answer
            pass

    def _owner_asks_tick(self, *, force: bool = False) -> int:
        """Durable jobs waiting on the owner (durable-jobs J3): each open
        request lands once as a ``job_ask`` tape row (Approve / Deny). Looked
        for every few seconds from the idle loop, whichever runner parked the
        job. A preview grant gets nothing; a remote glass or phone sitting gets
        the row without buttons. Returns how many rows it sent; never raises."""
        try:
            if getattr(self, "_client_glass", False) and \
                    str(getattr(self, "glass_grant_mode", "full")) == "preview":
                return 0
            now = time.monotonic()
            if not force and now < float(getattr(self, "_asks_next", 0.0) or 0.0):
                return 0
            self._asks_next = now + OWNER_ASKS_EVERY_S
            from xlii import job_runs

            if not job_runs.runs_root().is_dir():
                return 0
            sent = getattr(self, "_asks_sent", None)
            if sent is None:
                sent = self._asks_sent = set()
            n = 0
            answerable = self._owner_answers_here()
            for rec in job_runs.owner_asks():
                event = owner_ask_event(rec, answerable=answerable)
                if event["request"] in sent:
                    continue
                sent.add(event["request"])
                self._send_ask_clips(rec, event)
                self.send(event)
                n += 1
            return n
        except Exception:  # noqa: BLE001 — the next look tries again
            return 0

    def _send_ask_clips(self, rec: dict, event: dict) -> int:
        """productions P2: a question that shows a take (a video the job made
        in its project) lands with that take's card first, so the owner
        watches it before keep or reroll. A file card of any other kind, a
        file outside the project, and a terminal face are unchanged — the
        question still shows the path. Never raises."""
        try:
            from xlii import job_runs
            from xlii.serve_face.wire import VIDEO_MIME

            card = getattr(self, "_file_card", None)
            if not callable(card) or not event.get("question"):
                return 0
            n = 0
            for path in job_runs.named_files(rec, str(event.get("show") or "")):
                if path.suffix.lower() in VIDEO_MIME:
                    ev, _key = card(path)
                    self.send(ev)
                    n += 1
            return n
        except Exception:  # noqa: BLE001 — the question lands either way
            return 0

    def _durable_board_tick(self, *, force: bool = False) -> bool:
        """The jobs pane follows the durable records: when one is posted,
        claimed, answered, failed or finished (a ``d-*.json`` changed), an open
        jobs pane is projected again. Durable jobs run in another process and
        fire no session listener, so a pane opened before a job failed showed
        the board as it was (2026-10-18: a job that failed in its first second
        was not in the pane). Looked for every few seconds from the idle loop;
        True when it re-sent the deck; never raises."""
        try:
            now = time.monotonic()
            if not force and now < float(getattr(self, "_board_next", 0.0) or 0.0):
                return False
            self._board_next = now + OWNER_ASKS_EVERY_S
            from xlii import job_runs

            root = job_runs.runs_root()
            sig: list = []
            if root.is_dir():
                for path in root.glob("d-*.json"):
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    sig.append((path.name, st.st_mtime_ns, st.st_size))
            sig_t = tuple(sorted(sig))
            if sig_t == getattr(self, "_board_sig", None):
                return False
            self._board_sig = sig_t
            deck = getattr(self, "deck", None)
            dock = getattr(deck, "_dock", None) if deck is not None else None
            if dock is None or dock.slots.get("jobs") is None:
                return False
            deck.send_snapshot()
            return True
        except Exception:  # noqa: BLE001 — the next look tries again
            return False

    def _durable_done_tick(self, *, force: bool = False) -> int:
        """Durable jobs that finished while this face is up (productions P3):
        each lands once as a tape note — its last line, or its error — and
        any file that line names inside the project lands as its own card (a
        film's receipt names the film). Jobs already finished when the face
        first looked are the board's, not the tape's. Runs with the asks'
        look; returns how many notes it sent; never raises."""
        try:
            if getattr(self, "_client_glass", False) and \
                    str(getattr(self, "glass_grant_mode", "full")) == "preview":
                return 0
            now = time.monotonic()
            if not force and now < float(getattr(self, "_done_next", 0.0) or 0.0):
                return 0
            self._done_next = now + OWNER_ASKS_EVERY_S
            from xlii import job_runs

            have = job_runs.runs_root().is_dir()
            done = [r for r in job_runs.list_records() if r.get("state") in job_runs.TERMINAL] if have else []
            seen = getattr(self, "_done_seen", None)
            if seen is None:
                self._done_seen = {str(r.get("id")) for r in done}
                return 0
            n = 0
            for rec in done:
                rid = str(rec.get("id"))
                if rid in seen:
                    continue
                seen.add(rid)
                level = {job_runs.DONE: "success", job_runs.FAILED: "error"}.get(str(rec.get("state")), "info")
                self.send({"type": "meta_message", "text": job_runs.done_note(rec), "level": level})
                n += 1
                if rec.get("state") == job_runs.DONE:
                    for path in job_runs.named_files(rec):
                        self.note_made_file(path)
            return n
        except Exception:  # noqa: BLE001 — the next look tries again
            return 0

    def _replay_owner_asks(self) -> None:
        """A client (re)connected: the open asks land again on its tape."""
        self._asks_sent = set()
        self._asks_next = 0.0

    def _bind_job_listener(self) -> None:
        """Job state changes must refresh the strip (task pills, not only journal).
        The durable-jobs answers (J3) are heard here too, and a remote glass
        sitting may not answer."""
        try:
            from xlii.jobs import set_job_listener

            set_job_listener(self._on_job_change)
        except Exception:  # noqa: BLE001
            pass
        try:
            # this face lands a seat's reply as a bubble (_land_job_reply), so
            # the completion notice does not print it a second time
            self.state.job_replies_land = True
        except Exception:  # noqa: BLE001 — a state double without the slot prints it in the notice
            pass
        try:
            from xlii import job_runs

            job_runs.set_answer_listener(self._on_job_answered)
            job_runs.set_answer_guard(self._answer_guard)
        except Exception:  # noqa: BLE001
            pass

    def _on_job_change(self) -> None:
        try:
            from xlii.jobs import _peek_registry

            deck = getattr(self, "deck", None)
            note = getattr(deck, "note_finished_jobs", None) if deck is not None else None
            if callable(note):
                reg = _peek_registry(self.state)
                ids = [j.job_id for j in (reg.unseen_done() if reg is not None else [])]
                prev = int(getattr(deck, "_stream_replies", 0) or 0)
                n = int(note(ids) or 0)
                if n > prev:
                    self.send({"type": "stream_replies", "stream_replies": n})
        except Exception:
            # Reply-pill miss must not kill a job or the chrome refresh below.
            pass
        try:
            from xlii.jobs import _peek_registry

            reg = _peek_registry(self.state)
            if reg is not None:
                self._stream_finished_job_notes(reg)
        except Exception:
            # A sticky-note miss must not kill a job or the chrome refresh below.
            pass
        try:
            self.send(self.chrome_state())
        except Exception:  # noqa: BLE001 — a strip miss must not kill a job
            pass

    def _stream_finished_job_notes(self, reg) -> None:
        """Lay each newly-finished house job's result on the tape (sticky note).

        A seat has no tape of its own — without this, its finding lives only
        behind the reply pill (a counter, not content). Full result inline,
        once per job, in ADDITION to the pill bump: the jobs board keeps its
        record; this is delivery, not a move."""
        from xlii.jobs import DONE

        noted = getattr(self, "_noted_tape_jobs", None)
        if noted is None:
            noted = self._noted_tape_jobs = set()
        for job in reg.jobs(kind="house", active=False):
            if job.job_id in noted:
                continue
            noted.add(job.job_id)
            result = getattr(job, "result", None)
            if job.status == DONE and result is not None and self._land_job_reply(job, result):
                pass
            else:
                level = "success" if job.status == DONE else (
                    "error" if job.error else "info"
                )
                self.send({"type": "meta_message",
                           "text": self._render_job_note(job), "level": level})
            result = getattr(job, "result", None)
            from xlii.farm import brain_line

            served = brain_line(result)
            if served:
                # the receipt's brain: which provider and model did the work
                self.send({"type": "meta_message", "text": served, "level": "info"})
            from xlii.farm import route_line

            route = route_line(result)
            if route:
                # the coding router's steps: which lane did each, and who ran out
                self.send({"type": "meta_message", "text": route, "level": "info"})
            note = str(getattr(result, "spend_note", "") or "")
            if note:
                # what the ticket's spend grant spent, closed with the ticket
                self.send({"type": "meta_message", "text": note, "level": "info"})
            # The seat's proposals (stork's /seat add line) land as approve /
            # edit rows right under the note — the job ran with no live door.
            for line in (getattr(result, "proposals", None) or []):
                line = str(line).strip()
                if line:
                    from xlii.instrument_run import proposal_preview

                    event = {"type": "proposal", "line": line, "by": str(job.name or ""), "name": ""}
                    if event["by"].strip().lower() == "quentin" and line.startswith("/play "):
                        try:
                            from xlii.quentin_spend import register_proposal

                            register_proposal(line)
                        except Exception:  # noqa: BLE001
                            pass
                    preview = proposal_preview(line)
                    if preview:
                        event["preview"] = preview     # what a traffic line brings in, read by code
                    self.send(event)

    def _land_job_reply(self, job, result) -> bool:
        """A finished seat job lands the way any answer lands: the captured
        turn as ONE collapsed tool row (summary: seat · verb · time · jobs://),
        then the reply as an answer bubble under the seat's own chip, and on
        the talk tape so a reconnect replays it the same way. A seat's result
        used to arrive as a system note in another voice, told apart from
        Mojo only by its tool marks (owner, 2026-10-04). False when there is
        nothing to say, so the caller falls back to the note."""
        from xlii.addressing.builtins.jobs import fold_turn, split_trace
        from xlii.turn_events import AssistantAnswer
        from xlii.ws_protocol import serialize_event

        text = str(getattr(result, "text", "") or "")
        turn, reply = split_trace(text)
        reason = str(getattr(result, "reason", "") or "").strip()
        if reason:
            reply = f"{reply}\n\n_{reason}_" if reply else f"_{reason}_"
        if not reply.strip():
            return False
        seat = str(job.name or "").strip() or "seat"
        verb = (str(getattr(result, "job", "") or job.kind)).strip()
        foot = f"{job.elapsed():.0f}s · jobs://{job.job_id}"
        spent = getattr(result, "spent_usd", None)
        if spent is not None:
            foot += f" · ${spent:.2f}"
        # The receipt row always lands — it carries the jobs:// link and the
        # spend; its body is the folded turn, or nothing when none was captured.
        self.send({"type": "tool_finished", "name": f"{seat} · {verb}",
                   "args_preview": foot, "is_error": False, "duration_s": None,
                   "content": fold_turn(turn) if turn else ""})
        self.send(serialize_event(AssistantAnswer(
            markdown=reply, streamed=True, mode="chat", mode_color="magenta", role=seat)))
        append = getattr(self, "_append_talk_turn", None)
        if callable(append):
            try:
                append("assistant", reply, who=seat)
            except Exception:  # noqa: BLE001 — the bubble is already on screen
                pass
        return True

    def _render_job_note(self, job) -> str:
        """One tape note: seat · verb head, the rendered result, jobs:// foot."""
        from xlii.addressing.builtins.jobs import _format_job_result, fold_trace
        from xlii.jobs import DONE

        result = getattr(job, "result", None)
        verb = (getattr(result, "job", "") or job.kind).strip()
        head = f"── {job.name} · {verb} ──"
        if job.status == DONE and result is not None:
            # the reply in full; the captured turn folded to its tool marks
            body = fold_trace("\n".join(_format_job_result(result)).strip())
        else:
            head = f"── {job.name} · {verb} · {job.status} ──"
            body = (job.error or "").strip()
        if not body:
            body = "(no output)"
        foot = f"jobs://{job.job_id} · {job.elapsed():.0f}s"
        spent = getattr(result, "spent_usd", None)
        if spent is not None:
            foot += f" · ${spent:.2f}"
        return f"{head}\n\n{body}\n\n{foot}"

    def jobs_open(self, job_id: str = "") -> bool:
        """Open the jobs board; mark a finished pill seen when *job_id* is given."""
        jid = (job_id or "").strip()
        if jid:
            try:
                from xlii.jobs import _peek_registry

                reg = _peek_registry(self.state)
                if reg is not None:
                    reg.mark_seen(jid)
            except Exception:
                # Best-effort — a registry miss must not block the jobs board.
                pass
        self._prefer_home_pack()
        if jid:
            try:
                self.deck.ensure_pane("jobs")
                self.deck.open_scheme("jobs")
                pane = None
                dock = getattr(self.deck, "_dock", None)
                if dock is not None:
                    pane = dock.slots.get("jobs")
                if pane is not None and hasattr(pane, "mount"):
                    pane.mount(f"jobs://{jid}")
            except Exception:
                # Pane mount is best-effort — the board still opens below.
                pass
        ok = bool(self.deck.open_panel("jobs"))
        try:
            self.send(self.chrome_state())
        except Exception:
            # Chrome refresh is best-effort.
            pass
        return ok

    def write_task(self, spec: dict, *, run: bool = False) -> bool:
        """Task maker Save — write ``.xlii/tasks/<name>.toml`` from the step list."""
        from xlii import tasks as T

        project = getattr(self.state, "project", None)
        xli = getattr(project, "xli_dir", None) if project is not None else None
        if xli is None:
            self.send({"type": "meta_message", "level": "warn",
                       "text": "no project — land a folder before saving a task"})
            return False
        try:
            path = T.write_pipeline_spec(xli, spec or {})
        except T.TaskError as e:
            self.send({"type": "meta_message", "level": "warn", "text": str(e)})
            return False
        except Exception as e:
            self.send({"type": "meta_message", "level": "error",
                       "text": f"could not write task: {type(e).__name__}: {e}"})
            return False
        name = str((spec or {}).get("name") or path.stem)
        self.send({"type": "meta_message", "level": "success",
                   "text": f"wrote {path} — /tasks run {name}"})
        try:
            self.deck._taskmake_address = f"taskmake://{name}"
            self.deck.send_snapshot()
        except Exception:
            # Best-effort UI sync — the save already succeeded.
            pass
        if run:
            self.send({"type": "prefill", "text": f"/tasks run {name}"})
        return True

    def jobs_clear(self) -> int:
        """Drop finished jobs (and their pills). Live work stays."""
        n = 0
        try:
            from xlii.jobs import _peek_registry

            reg = _peek_registry(self.state)
            if reg is not None:
                n = reg.clear_finished()
        except Exception:
            n = 0
        try:
            self.send(self.chrome_state())
            self.deck.send_snapshot()
        except Exception:
            # Best-effort UI refresh — the registry is already cleared.
            pass
        self.send({"type": "meta_message",
                   "text": f"cleared {n} finished job{'' if n == 1 else 's'}",
                   "level": "info"})
        return n
