"""``/buglog`` — the owner's typed door onto the book (proposals/buglog.md B0).

    /buglog <text>            file a bug
    /buglog gripe <text>      file a gripe
    /buglog note <text>       file a note
    /buglog                   list the open rows (kept, then drafts)
    /buglog close <id> [why]  close a row
    /buglog keep <id>         keep a draft
    /buglog graduate <id> --guidance [--project | --seat <name>]   a closed row as one line of tool guidance
    /buglog export <id>       print one row as an issue body (secrets redacted)
    /buglog file <id>         that report and a link that files it on xlii-reports
    /buglog file <id> --with <path>…   the same, with your change to those files riding it

The same words on the REPL and the face; the REPL has this door whether or
not the face is open. A row the owner types is kept; the report mark on the
face files a draft. ``close`` / ``keep`` / ``export`` are verbs only when an
id in ``b<N>`` form follows; ``/buglog close 2 windows`` is a bug about
closing. A bare verb or kind word answers with the usage and files nothing.
"""

from __future__ import annotations

import re
from typing import Any

from rich.markup import escape

from xlii.commands import REPLCommand, register_repl_command

_KIND_WORDS = ("gripe", "note", "bug")
_ID_VERBS = ("close", "keep", "export", "file", "fix", "graduate", "goal", "link")
_ROW_ID = re.compile(r"^b\d+$", re.IGNORECASE)
_LIST_SHOWN = 20
_USAGE = ("/buglog <text> · gripe <text> · note <text> · close <id> [why] · keep <id> · fix <id> · "
          "goal <id> · link <id> <url> · graduate <id> [--docs | --guidance [--project | --seat <name>]] · export <id> · file <id> [--with <path>…] · "
          "bare /buglog lists")


def _project_name(ctx: dict[str, Any]) -> str:
    project = ctx.get("project") or getattr(ctx.get("state"), "project", None)
    return str(getattr(project, "name", "") or "")


def buglog_line(line: str, *, project: str = "", desk_root: Any = None) -> tuple[bool, str]:
    """Run one ``/buglog`` line against the book. Returns (ok, plain text)."""
    from xlii import buglog as B

    tail = line.strip().split(None, 1)
    rest = tail[1].strip() if len(tail) > 1 else ""
    if not rest or rest.lower() in ("list", "ls"):
        rows = B.list_rows()
        c = B.count()
        head = f"buglog: {c['open']} kept · {c['drafts']} drafts · {c['closed']} closed"
        if not rows:
            return True, head + "\n(no open rows — /buglog <text> files one)"
        lines = [head] + [B.row_line(r) for r in rows[:_LIST_SHOWN]]
        if len(rows) > _LIST_SHOWN:
            lines.append(f"… {len(rows) - _LIST_SHOWN} more on buglog://")
        return True, "\n".join(lines)
    if rest.lower() in ("help", "-h", "--help"):
        return True, "usage: " + _USAGE
    word, _, after = rest.partition(" ")
    verb = word.lower()
    if verb in _ID_VERBS + _KIND_WORDS and not after.strip():
        return False, "usage: " + _USAGE          # a bare verb or kind files nothing
    if verb in _ID_VERBS:
        arg, _, why = after.strip().partition(" ")
        # a verb only before an id in b<N> form: "close 2 windows …" is a bug
        rid = B.normalize_id(arg) if _ROW_ID.match(arg) else ""
        if rid:
            if rid in B.lost_ids():
                return False, f"buglog: {rid} was lost — its write did not finish, so there is no row to {verb}"
            if verb in ("export", "file"):
                changes, err = _with_changes(why)
                if err:
                    return False, err
                if verb == "export":
                    got = B.export_counted(rid)
                    if got is None:
                        return False, f"buglog: no row {rid}"
                    return True, _export_text(got, changes)
                rep = B.report_for(rid, changes=changes)
                if rep is None:
                    return False, f"buglog: no row {rid}"
                return True, (rep["report"].rstrip()
                              + f"\n\nredacted: {rep['spans']} spans" + (" · cut to fit the link" if rep["cut"] else "")
                              + f"\n\nThis is the whole report. To file it on {rep['repo']}, open the link and "
                              "press Submit — it goes under your own GitHub account; xlii sends nothing. "
                              f"Then /buglog link {rid} <the issue's URL> keeps where it went:\n{rep['url']}")
            if verb == "fix":
                return _fix_row(B, rid)
            if verb in ("goal", "link"):
                from xlii import buglog_road

                if verb == "goal":
                    return buglog_road.enqueue_goal(rid)
                return buglog_road.link(rid, why.strip())
            if verb == "graduate":
                from xlii.buglog_graduate import graduate
                from xlii.buglog_squad import checkout_root

                flags = why.split()
                if "--guidance" in flags:
                    # tool-guidance T1: the closed row as one line of tool guidance
                    from xlii.buglog_graduate import graduate_guidance
                    from xlii.repl_cmds.guidance import _target

                    layer, seat, other, err = _target([f for f in flags if f != "--guidance"])
                    if err or other:
                        return False, ("usage: /buglog graduate <id> --guidance [--project | --seat <name>]"
                                       + (f" — {err}" if err else ""))
                    return graduate_guidance(rid, layer=layer, seat=seat, desk_root=desk_root)
                return graduate(rid, docs=why.strip() == "--docs", checkout=checkout_root())
            if verb == "keep":
                r = B.keep(rid)
                if r is None:
                    return False, f"buglog: no row {rid}"
                return True, (f"buglog: {rid} kept" if r.get("status") == "kept"
                              else f"buglog: {rid} is {r.get('status')}, not a draft")
            before = B.get(rid)
            r = B.close(rid, outcome=why.strip())
            if r is None:
                return False, f"buglog: no row {rid}"
            if before is not None and before.get("status") == "closed":
                return True, f"buglog: {rid} was already closed"
            return True, f"buglog: {rid} closed" + (f" — {r['outcome']}" if r.get("outcome") else "")
    kind = "bug"
    text = rest
    if verb in _KIND_WORDS and after.strip():
        kind, text = verb, after.strip()
    try:
        r = B.add(text, kind=kind, filer="owner", project=project)
    except ValueError as e:
        return False, f"buglog: {e}"
    if int(r.get("count") or 1) > 1:
        return True, f"buglog: {r['id']} again · seen ×{int(r['count'])} ({r['kind']}, {r['status']})"
    return True, f"buglog: filed {r['id']} · {r['kind']} · {r['status']}" + (
        f" · {r['project']}" if r.get("project") else "")


def _with_changes(tail: str) -> tuple[list, str]:
    """``--with <path>…`` after ``file`` / ``export``: the changes that ride
    the report (``buglog_change``). Anything else after the id is a typo."""
    import shlex

    tail = tail.strip()
    if not tail:
        return [], ""
    try:
        words = shlex.split(tail)
    except ValueError as e:
        return [], f"buglog: {e}"
    if words[0] != "--with" or len(words) < 2:
        return [], "usage: /buglog file <id> [--with <path>…] · /buglog export <id> [--with <path>…]"
    from xlii.buglog_change import changes_for

    return changes_for(words[1:])


def _export_text(got: tuple[str, int], changes: list) -> str:
    body, spans = got
    if changes:
        from xlii.buglog_change import section

        body = body.rstrip() + "\n\n" + section(changes)
        spans += sum(ch.spans for ch in changes)
    return body.rstrip() + f"\n\nredacted: {spans} spans"


def _fix_row(B: Any, rid: str) -> tuple[bool, str]:
    """buglog B5, the fix road: a row Doctor paired with a finding whose
    command is on the safe-repair whitelist runs on the owner's yes, and the
    row closes with the outcome. Nothing off the whitelist ever runs here."""
    from xlii.doctor import apply_doctor_fix, is_runnable_fix
    from xlii.ui import confirm

    row = B.get(rid)
    if row is None:
        return False, f"buglog: no row {rid}"
    cmd = str(row.get("command") or "").strip()
    if not cmd:
        return False, (f"buglog: {rid} has no paired fix — ask Doctor (health_check pairs a row "
                       "with the finding that explains it)")
    if not is_runnable_fix(cmd):
        return False, (f"buglog: {rid}'s fix is a step for you, not one xlii runs: {cmd} — "
                       f"then /buglog close {rid}")
    if not confirm(f"run `{cmd}` to fix {rid}? [y/N] "):
        return True, f"buglog: {rid} left open — nothing ran"
    try:
        done = apply_doctor_fix(cmd)
    except Exception as e:  # noqa: BLE001 — the row stays open, the failure is said
        return False, f"buglog: {rid}: `{cmd}` failed — {type(e).__name__}: {e}"
    B.close(rid, outcome=f"fixed by `{cmd}`" + (f" — {done}" if done else ""))
    return True, f"buglog: {rid} fixed and closed — {done or cmd}"


def _buglog_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx.get("console")
    try:
        from xlii.repl_cmds.guidance import _desk_root

        ok, text = buglog_line(line, project=_project_name(ctx), desk_root=_desk_root(ctx))
    except Exception as e:  # noqa: BLE001 — a slash never ends the session
        ok, text = False, f"buglog: {type(e).__name__}: {e}"
    if console is not None:
        console.print(escape(text) if ok else f"[red]{escape(text)}[/red]")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="buglog",
            handler=_buglog_handler,
            description="The buglog: file a bug, gripe or note in one line; list, keep, close, export.",
            usage=_USAGE,
            category="general",
            repls=["code", "chat"],
        )
    )
