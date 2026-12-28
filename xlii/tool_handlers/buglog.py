"""``buglog`` — Doctor's and Howie's door onto the book (proposals/buglog.md B0).

Decision 1: Doctor holds the book, Howie reads it, the owner and the program
are the only writers, self-filed rows are drafts. So Howie (a selfdesk seat,
``book_role`` ``reader``) has ``list`` only. Doctor (a doctor seat,
``holder``) may ``list``, ``add`` (always filer ``self``, status draft) and
``close`` a self-filed draft; a row the owner filed or kept is the owner's to
close, and the refusal says so. Howie's one write is ``finding`` (B5): his
verdict on a red test, put on an open row. Only those two seats are advertised this
tool (seat_run), and the handler checks ``ctx.book_seat`` / ``book_role``
again, so a seat steered by ``ask_seat`` or ``@doctor`` gets no more than
its own role allows.

``guidance`` (proposals/tool-guidance.md T2) is both seats': a row whose
cause was a model driving a tool wrong, with the code working as designed, is
answered with one proposed line of tool guidance — ``/guidance add "<habit>
(<row>)"`` on the tape, through the ``propose:`` door. The handler writes no
file; the owner's approve runs the line.
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

_OPS = ("list", "add", "close", "finding", "guidance")
_GUIDANCE_LAYERS = ("desk", "project", "seat")
_LIST_SHOWN = 30


def t_buglog(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    op = str(args.get("op") or "").strip().lower()
    if op not in _OPS:
        return ToolResult(f"op must be one of {', '.join(_OPS)}", is_error=True)
    seat = str(getattr(ctx, "book_seat", "") or "").strip()
    if not seat:
        return ToolResult("buglog is Doctor's and Howie's door; this seat does not hold the book",
                          is_error=True)
    role = str(getattr(ctx, "book_role", "") or "")
    if op == "finding":
        # B5, the code road: Howie's reading of a red test goes on the row —
        # the one field a reader writes; the test's class is read by code.
        if role != "reader":
            return ToolResult("buglog: a finding is Howie's — the squad's reader puts it on the row",
                              is_error=True)
        from xlii.buglog_road import record_finding

        ok, text = record_finding(str(args.get("id") or ""), verdict=str(args.get("verdict") or ""),
                                  node=str(args.get("node") or ""), why=str(args.get("why") or ""),
                                  seat=seat)
        return ToolResult(text, is_error=not ok)
    if op == "guidance":
        return _propose_guidance(ctx, args, seat)
    if op != "list" and role != "holder":
        return ToolResult(f"buglog: {seat} reads the book; only Doctor files and closes in it (op=list)",
                          is_error=True)
    from xlii import buglog as B

    if op == "list":
        status = str(args.get("status") or "").strip().lower()
        if status and status not in B.STATUSES:
            return ToolResult(f"status must be one of {', '.join(B.STATUSES)}", is_error=True)
        rows = B.list_rows(status=status)
        c = B.count()
        head = f"buglog: {c['open']} kept · {c['drafts']} drafts · {c['closed']} closed"
        if not rows:
            return ToolResult(head + "\n(no rows)")
        lines = [head] + [B.row_line(r) for r in rows[:_LIST_SHOWN]]
        if len(rows) > _LIST_SHOWN:
            lines.append(f"… {len(rows) - _LIST_SHOWN} more")
        return ToolResult("\n".join(lines))

    if op == "close":
        rid = B.normalize_id(args.get("id"))
        if not rid:
            return ToolResult("need an id (b12)", is_error=True)
        before = B.get(rid)
        if before is None:
            if rid in B.lost_ids():
                return ToolResult(f"buglog: {rid} was lost — its write did not finish; nothing to close",
                                  is_error=True)
            return ToolResult(f"buglog: no row {rid}", is_error=True)
        if before.get("status") == "closed":
            return ToolResult(f"buglog: {rid} was already closed")
        if before.get("filer") != "self" or before.get("status") != "draft":
            who = "filed" if before.get("filer") != "self" else "kept"
            return ToolResult(f"buglog: {rid} was {who} by the owner; the owner closes it "
                              f"(/buglog close {rid})", is_error=True)
        why = " ".join(str(args.get("outcome") or "").split())
        r = B.close(rid, outcome=f"{seat}: {why}" if why else f"closed by {seat}")
        return ToolResult(f"buglog: {rid} closed" + (f" — {r['outcome']}" if r and r.get("outcome") else ""))

    kind = str(args.get("kind") or "bug").strip().lower() or "bug"
    if kind not in B.KINDS:
        return ToolResult(f"kind must be one of {', '.join(B.KINDS)}", is_error=True)
    text = " ".join(str(args.get("text") or "").split())
    if not text:
        return ToolResult("need text", is_error=True)
    project = str(getattr(getattr(ctx, "project", None), "name", "") or "")
    try:
        r = B.add(f"{text} (filed by {seat})", kind=kind, filer="self", project=project,
                  signature=B.signature_for(kind, text, project=project, surface="seat"))
    except ValueError as e:
        return ToolResult(f"buglog: {e}", is_error=True)
    if int(r.get("count") or 1) > 1:
        return ToolResult(f"buglog: {r['id']} again · seen ×{int(r['count'])}")
    return ToolResult(f"buglog: filed {r['id']} · {kind} · draft")


def guidance_proposal(row_id: str, text: str, *, layer: str = "desk", seat: str = "") -> tuple[str, str]:
    """``(the /guidance add line, problem)`` for a row whose cause was tool
    misuse: the habit in one redacted line, tagged with the row."""
    from xlii import buglog as B
    from xlii.project_paths import seat_slug

    rid = B.normalize_id(row_id)
    if not rid:
        return "", "need the row's id (b12) — the proposal cites the row it came from"
    if B.get(rid) is None:
        return "", f"no row {rid}"
    layer = (layer or "desk").strip().lower()
    if layer not in _GUIDANCE_LAYERS:
        return "", f"layer must be one of {', '.join(_GUIDANCE_LAYERS)}"
    habit = B.redact_secrets(" ".join(str(text or "").split())).lstrip("-* ").rstrip(".")
    habit = habit.replace('"', "'").replace("\\", "/")
    if not habit:
        return "", "need text: the habit in one line (what to do instead)"
    if len(habit) > 240:
        return "", f"the habit is {len(habit)} characters — one line, 240 at most"
    where = ""
    if layer == "project":
        where = " --project"
    elif layer == "seat":
        name = seat_slug(seat)
        if not name:
            return "", "layer=seat needs seat=<name>"
        where = f" --seat {name}"
    return f'/guidance add "{habit} ({rid})"{where}', ""


def _propose_guidance(ctx: ToolContext, args: dict[str, Any], seat: str) -> ToolResult:
    line, problem = guidance_proposal(str(args.get("id") or ""), str(args.get("text") or ""),
                                      layer=str(args.get("layer") or "desk"),
                                      seat=str(args.get("seat") or ""))
    if problem:
        return ToolResult(f"buglog guidance: {problem}", is_error=True)
    emit = getattr(ctx, "emit_door", None)
    loaded = False
    if callable(emit):
        try:
            emit({"action": f"propose:{line}", "seat": seat, "name": "tool guidance"})
            loaded = True
        except Exception:  # noqa: BLE001 — best-effort, like every door emit
            loaded = False
    where = ("proposed to the owner on the tape — their approve adds the line"
             if loaded else "the owner runs this line to add it")
    return ToolResult(f"proposed one line of tool guidance — {where}; nothing was written:\n{line}")


def squad_packet(task: str, params: dict[str, Any]) -> tuple[bool, str]:
    """Run one squad-* stock task the way Howie does: each ``xlii buglog …``
    step in-process (the code jobs), each ``ask`` step handed back as the
    question to answer. Any other step is refused — the squad is read-only
    and runs only xlii's own read commands (proposals/buglog.md B4)."""
    import shlex
    import tomllib

    from xlii.buglog_squad import run_job
    from xlii.tasks.store import stock_tasks_dir
    from xlii.tool_schemas import SQUAD_TASKS

    if task not in SQUAD_TASKS:
        return False, f"debug_squad: task must be one of {', '.join(SQUAD_TASKS)}"
    path = stock_tasks_dir() / f"{task}.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        return False, f"debug_squad: {task}: {e}"
    declared = data.get("params") or {}
    missing = [k for k, v in declared.items() if (v or {}).get("required") and not str(params.get(k) or "").strip()]
    if missing:
        return False, f"debug_squad: {task} needs {', '.join(missing)}"

    def fill(text: str, *, quote: bool) -> str:
        out = text
        for k in declared:
            val = str(params.get(k) or "")
            if quote and k != "nodes":
                val = shlex.quote(val)
            out = out.replace("{{" + k + "}}", val)
        return out

    parts: list[str] = []
    for step in data.get("step") or []:
        if "run" in step:
            argv = shlex.split(fill(str(step["run"]), quote=True))
            if argv[:2] != ["xlii", "buglog"]:
                return False, f"debug_squad: {task} has a step the squad will not run: {step['run']}"
            code, text = run_job(argv[2:])
            parts.append(text if code == 0 else f"(the step failed) {text}")
        elif "ask" in step:
            parts.append("Your question (from the task file — answer it):\n" + fill(str(step["ask"]), quote=False))
    return True, "\n\n".join(parts)


def t_debug_squad(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    if str(getattr(ctx, "book_role", "") or "") != "reader":
        return ToolResult("debug_squad is Howie's — this seat does not run the read squad", is_error=True)
    params = args.get("params") if isinstance(args.get("params"), dict) else {}
    ok, text = squad_packet(str(args.get("task") or ""), params)
    return ToolResult(text, is_error=not ok)
