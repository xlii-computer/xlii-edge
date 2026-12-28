"""JobsProvider provider."""
from __future__ import annotations


from xlii.addressing import (
    Address,
    Node,
    Resolution,
    ShellExport,
)


class JobsProvider:
    """``jobs://`` — the session's background jobs as a browseable list (the live ``[jobs N]`` chip's
    Pane-2 destination).

    ``jobs://`` lists every job in dispatch order (glyph · id · status · label); ``jobs://<id>`` reads
    that job's detail (kind, status, elapsed, sub-status, and result or error). Read-only: jobs are
    spawned by tasks / the Conductor and cancelled via ``/jobs``. Reaches the live registry through the
    ambient session (:mod:`xlii.active_session`). Durable task runs (:mod:`xlii.job_runs`, ids
    ``d-…``) are listed from their records after the session's jobs, with or without a session, and
    ``jobs://d-<id>`` reads the record; newest first, every state, a failed one with its error line
    (:func:`xlii.job_runs.board_extra`). The ``[jobs N]`` chip's *count* comes from the session
    registry (see ``xlii.tui.status._jobs_doorway``); this provider is what clicking it opens. Nodes
    carry ``type=job``. A durable job waiting on the owner (J3) comes first: a "waiting on you" row.
    """

    scheme = "jobs"

    def resolve(self, address: Address) -> Resolution:
        jid = address.key.strip()
        if not jid:
            return Resolution(ok=True, address=address, kind="jobs")  # the browseable root
        if _durable(jid):
            found = _durable_record(jid) is not None
            return Resolution(ok=found, address=address, kind="jobs",
                              reason="" if found else f"no job {jid!r}")
        job = self._job(jid)
        return Resolution(ok=job is not None, address=address, kind="jobs",
                          reason="" if job is not None else f"no job {jid!r}")

    def stat(self, address: Address) -> Node:
        jid = address.key.strip()
        return Node(address=str(address), name=jid or "jobs",
                    kind="container" if not jid else "leaf", extra={"type": "job"})

    def list(self, address: Address) -> "list[Node]":
        if address.key.strip():
            return []
        from xlii.active_session import active_registry

        reg = active_registry()
        out: list[Node] = []
        from xlii import job_runs

        out += [Node(address=f"jobs://{rec['id']}", name=job_runs.ask_line(rec), kind="leaf",
                     extra=job_runs.ask_extra(rec)) for rec in job_runs.owner_asks()]
        for j in (reg.jobs() if reg is not None else []):
            label = j.name or j.kind
            out.append(Node(
                address=f"jobs://{j.job_id}",
                name=f"{j.glyph} {j.job_id}  {label}  ·  {j.status}",
                kind="leaf",
                extra={"type": "job", "status": j.status, "job_kind": j.kind},
            ))
        # newest first; one waiting on the owner is its "waiting on you" row above (2026-10-18)
        out += [Node(address=f"jobs://{rec['id']}", name=job_runs.row(rec), kind="leaf",
                     extra=job_runs.board_extra(rec))
                for rec in reversed(job_runs.list_records()) if not job_runs.waiting_on_owner(rec)]
        return out

    def read(self, address: Address) -> bytes:
        jid = address.key.strip()
        if not jid:
            raise IsADirectoryError("jobs://: a jobs root — use ls")
        if _durable(jid):
            rec = _durable_record(jid)
            if rec is None:
                raise FileNotFoundError(f"jobs://{jid}: no such job")
            from xlii.job_runs import render_record

            return render_record(rec).encode()
        job = self._job(jid)
        if job is None:
            raise FileNotFoundError(f"jobs://{jid}: no such job")
        return _render_job(job).encode()

    def exists(self, address: Address) -> bool:
        jid = address.key.strip()
        if _durable(jid):
            return _durable_record(jid) is not None
        return True if not jid else self._job(jid) is not None

    def shell_export(self, address: Address) -> ShellExport:
        if not address.key.strip():
            return ShellExport(kind="address")  # the jobs root — a live registry, no file behind it
        # A job lives in the session registry — a subprocess can't re-resolve the
        # address, so snapshot the rendered report (a freeze-frame, not a live view).
        return ShellExport(kind="content", content=self.read(address), suffix=".md")

    @staticmethod
    def _job(jid: str):
        from xlii.active_session import active_registry

        reg = active_registry()
        return reg.get(jid) if reg is not None else None


def _durable(jid: str) -> bool:
    from xlii.job_runs import is_durable_id

    return is_durable_id(jid)


def _durable_record(jid: str):
    from xlii.job_runs import load

    return load(jid)


def _render_job(job) -> str:
    """Render one :class:`~xlii.jobs.BackgroundJob` as readable markdown for the view pane.

    Captures the job's result for Story #1 — a ``PipelineOutcome`` gets a structured
    carry/ok block instead of a bare ``repr``."""
    lines = [
        f"# job {job.job_id} — {job.name or job.kind}",
        "",
        f"- kind: {job.kind}",
        f"- status: {job.glyph} {job.status}",
        f"- elapsed: {job.elapsed():.0f}s",
    ]
    if job.progress:
        done, total = job.progress
        lines.append(f"- progress: {done}/{total}")
    if job.detail:
        lines.append(f"- detail: {job.detail}")
    if job.error:
        lines += ["", "## error", "", str(job.error)]
    elif job.result is not None:
        lines += ["", "## result", ""] + _format_job_result(job.result)
    return "\n".join(lines).rstrip() + "\n"


_TRACE_MARKS = ("✓", "✗", "⇒", "→", "↳", "---", "(stopped")
FOLD_RUN = 2          # context lines kept after each tool mark
FOLD_MAX_LINES = 14   # the folded turn's ceiling before "… N more"


def split_trace(text: str) -> tuple[str, str]:
    """``(turn, reply)`` from a seat's result text; ``("", text)`` when the
    text carries no trace markers."""
    if "--- turn ---" not in text or "--- reply ---" not in text:
        return "", text.strip()
    _, _, rest = text.partition("--- turn ---")
    turn, _, reply = rest.partition("--- reply ---")
    return turn.strip("\n"), reply.strip()


def fold_turn(turn: str, *, run: int = FOLD_RUN, max_lines: int = FOLD_MAX_LINES) -> str:
    """The turn section folded to its tool marks (``✓ plugin_call …``) with
    *run* lines of context after each, then "… N more lines on jobs://"."""
    kept: list[str] = []
    since_mark = 0
    folded = 0
    for raw in turn.strip("\n").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith(_TRACE_MARKS):
            kept.append(line)
            since_mark = 0
            continue
        if since_mark < run:
            kept.append(line)
        elif since_mark == run:
            kept.append("  …")
        since_mark += 1
        if since_mark > run:
            folded += 1
    more = 0
    if len(kept) > max_lines:
        more = len(kept) - max_lines
        kept = kept[:max_lines]
    tail = f"  … {more + folded} more lines on jobs://" if (more or folded) else ""
    return "\n".join(kept + ([tail] if tail else []))


def fold_trace(text: str, *, run: int = FOLD_RUN, max_lines: int = FOLD_MAX_LINES) -> str:
    """A seat's result for the TAPE: the reply verbatim, the captured turn
    folded to its tool marks (``✓ plugin_call …``) with a couple of lines of
    context each. A Google News render of twenty headlines with full redirect
    links swamped Biff's Apple answer (owner, 2026-10-04); the full trace stays
    on ``jobs://<id>``. Text without the two markers is returned unchanged."""
    if "--- turn ---" not in text or "--- reply ---" not in text:
        return text
    head, _, rest = text.partition("--- turn ---")
    turn, _, reply = rest.partition("--- reply ---")
    return f"{head}--- turn ---\n{fold_turn(turn, run=run, max_lines=max_lines)}\n\n--- reply ---{reply}"


def _format_job_result(result: object) -> list[str]:
    """Prefer a structured dump; otherwise ``str(result)``.

    A house/seat job returns a :class:`~xlii.farm.JobResult` whose ``text`` field
    already holds the seat's rendered reply (markdown). Show that text verbatim —
    never the dataclass ``repr`` (escaped ``\\n`` + raw ``|---|`` is unreadable)."""
    # Duck-type xlii.farm.JobResult: a house/seat reply. ``.text`` is markdown.
    if (
        hasattr(result, "text")
        and hasattr(result, "status")
        and hasattr(result, "job")
        and not hasattr(result, "steps")
    ):
        text = (getattr(result, "text", "") or "").strip()
        out = [text if text else "(no output)"]
        reason = (getattr(result, "reason", "") or "").strip()
        if reason:
            out += ["", f"_{reason}_"]
        proposals = [
            str(p).strip() for p in (getattr(result, "proposals", None) or []) if str(p).strip()
        ]
        if proposals:
            out += [""] + [f"proposed — run it to accept: `{p}`" for p in proposals]
        return out
    # Duck-type xlii.tasks.PipelineOutcome without importing the module at load time.
    if (
        hasattr(result, "ok")
        and hasattr(result, "carry")
        and hasattr(result, "steps")
        and hasattr(result, "had_errors")
    ):
        out = [
            f"- ok: {bool(result.ok)}",
            f"- had_errors: {bool(result.had_errors)}",
            f"- steps: {len(getattr(result, 'steps', ()) or ())}",
        ]
        failed = getattr(result, "failed_index", None)
        if failed is not None:
            out.append(f"- failed_at_step: {int(failed) + 1}")
        carry = getattr(result, "carry", "") or ""
        out += ["", "### carry", "", carry if carry else "(empty)"]
        return out
    return [str(result)]


