"""`xlii job` — post / list / watch named advisory farm jobs.

Cancel rungs: ``cancel`` (withdraw, cooperative), ``bench`` (pickup→observe,
cooperative), ``evict`` (XEP-0045 membership revoke, enforced). ``kill``
remains the process rung.

Durable task runs (``d-…`` ids, :mod:`xlii.job_runs`) share ``ls``, ``show``
and ``cancel``; ``run-due`` is one pass of their runner, ``runner`` the loop
(:mod:`xlii.job_runner`) and ``runner install|uninstall|status`` its user
service (:mod:`xlii.runner_service`). ``approve`` / ``deny`` answer a durable
job waiting on the owner (J3).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from xlii.config import GlobalConfig
from xlii.job_board import JobBoard
from xlii.farm import (
    KIND_ADVISORY,
    KIND_MARKET,
    Budget,
    JobError,
    Ticket,
    Workplace,
    WORKPLACE_BRIEF,
    WORKPLACE_LOCAL,
    job_board_root,
    job_muc_room,
    job_node_name,
    job_offers,
)


def _board(cfg: GlobalConfig) -> JobBoard:
    board = JobBoard(job_board_root(cfg))
    board.ensure()
    return board


def _read_context(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if text == "-":
        return sys.stdin.read()
    path = Path(text).expanduser()
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return raw


def cmd_job_post(args: argparse.Namespace) -> int:
    from xlii.farm_market import is_deal_room

    cfg = GlobalConfig.load()
    job = (args.job or "").strip()
    task = (args.task or "").strip()
    room = (getattr(args, "room", "") or "").strip()
    kind = str(getattr(args, "kind", "") or KIND_ADVISORY)
    if is_deal_room(room):
        # The other house reads a deal room: what goes there is a market ticket
        # (classifieds M6: no context, read-only jobs), and its answer is foreign.
        kind = KIND_MARKET
    if args.project:
        workplace = Workplace(
            mode=WORKPLACE_LOCAL,
            project=args.project.strip(),
            rev=(args.rev or "").strip(),
        )
    else:
        workplace = Workplace(mode=WORKPLACE_BRIEF)
    try:
        budget = Budget(
            max_usd=float(args.budget) if args.budget is not None else None,
            max_iters=int(args.max_iters),
        )
        ticket = Ticket.make(
            job=job,
            task=task,
            context=_read_context(getattr(args, "context", "") or ""),
            accept=(args.accept or "").strip(),
            workplace=workplace,
            budget=budget,
            posted_by=job_node_name(cfg) if job_node_name(cfg) != "node" else "throne",
            kind=kind,
        )
    except JobError as e:
        print(f"job post: {e}", file=sys.stderr)
        return 1
    board = _board(cfg)
    board.post(ticket)
    print(ticket.id)
    if room or job_muc_room(cfg):
        try:
            from xlii.farm_xmpp import publish_ad
            if publish_ad(cfg, ticket, room=room) != 0:
                print("job post: on file board; MUC publish failed", file=sys.stderr)
        except ImportError:
            print(
                "job post: on file board; MUC needs xlii[daemon] extra",
                file=sys.stderr,
            )
        except Exception as e:
            print(f"job post: on file board; MUC failed: {e}", file=sys.stderr)
    return 0


def _durable_rows() -> list[str]:
    from xlii import job_runs

    out = []
    for rec in job_runs.list_records():
        prog = rec.get("progress") or {}
        state = str(rec.get("state") or "")
        at = f"  · step {prog.get('step')}" if prog.get("step") and state not in job_runs.TERMINAL else ""
        wait = f"  · {job_runs.waiting_note(rec)}" if state == job_runs.WAITING else ""
        out.append(f"{rec['id']}  {state:9}  {rec.get('kind', 'task'):6}  {rec.get('name')}"
                   f"  {prog.get('done', 0)}/{prog.get('total', 0)}{at}{wait}")
        if job_runs.waiting_on_owner(rec):
            for line in job_runs.show_excerpt(rec):   # an owner step's text, never answered blind
                out.append(f"    │ {line}")
            yes_no = " (yes · no)" if job_runs.is_question(rec) else ""
            out.append(f"    waiting on you{yes_no} — xlii job approve {rec['id']} · "
                       f"xlii job deny {rec['id']} [reason]")
    return out


def cmd_job_ls(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    durable = _durable_rows()
    board = _board(cfg)
    rows: list[tuple[str, Ticket]] = []
    for t in board.list_open():
        rows.append(("open", t))
    for t in board.list_claimed():
        rows.append(("claimed", t))
    if board.done_dir.is_dir():
        for path in sorted(board.done_dir.glob("*.json")):
            try:
                found = board.get(path.stem)
            except JobError:
                continue
            if found:
                rows.append(("done", found[1]))
    if not rows and not durable:
        print("(no jobs)")
        return 0
    if durable:
        print("durable")
        for line in durable:
            print(f"  {line}")
        if not rows:
            return 0
        print("board")
    notes = board.notes()
    for lane, t in rows:
        task = " ".join(t.task.split())
        if len(task) > 60:
            task = task[:57] + "…"
        who = t.claimed_by or t.posted_by
        n = notes.get(t.id) or {}
        tail = f"  · take note · credibility {n['credibility']}" if n.get("credibility") else ""
        if n.get("looks_like"):
            tail += f"  · near-match: looks like {n['looks_like']}"
        print(f"{t.id}  {lane:7}  {t.kind:8}  {t.job:8}  {who:12}  {task}{tail}")
    return 0


def cmd_job_show(args: argparse.Namespace) -> int:
    from xlii import job_runs

    if job_runs.is_durable_id(args.id):
        rec = job_runs.load(args.id)
        if rec is None:
            print(f"job show: no such job {args.id}", file=sys.stderr)
            return 1
        print(job_runs.render_record(rec), end="")
        return 0
    cfg = GlobalConfig.load()
    found = _board(cfg).get(args.id)
    if found is None:
        print(f"job show: no such job {args.id}", file=sys.stderr)
        return 1
    lane, ticket, result = found
    print(f"# {lane}")
    print(ticket.dump(), end="")
    if result is not None:
        print("# result")
        print(result.dump(), end="")
    return 0


def cmd_job_result(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    found = _board(cfg).get(args.id)
    if found is None:
        print(f"job result: no such job {args.id}", file=sys.stderr)
        return 1
    _lane, _ticket, result = found
    if result is None:
        print(f"job result: {args.id} is {_lane} (no result yet)", file=sys.stderr)
        return 1
    if args.json:
        print(result.dump(), end="")
        return 0
    if result.status != "done":
        print(f"{result.status}: {result.reason or result.text}", file=sys.stderr)
        return 1
    print(result.text)
    return 0


def cmd_job_cancel(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    job_id = (args.id or "").strip()
    if not job_id:
        print("job cancel: id is required", file=sys.stderr)
        return 1
    from xlii import job_runs

    if job_runs.is_durable_id(job_id):
        before = job_runs.load(job_id)
        if before is None:
            print(f"job cancel: no such job {job_id}", file=sys.stderr)
            return 1
        if before.get("state") in job_runs.TERMINAL:
            print(f"job cancel: {job_id} is already {before.get('state')}", file=sys.stderr)
            return 1
        try:
            rec = job_runs.cancel(job_id)
        except job_runs.JobRunError as e:
            print(f"job cancel: {e}", file=sys.stderr)
            return 1
        state = rec.get("state")
        if state == job_runs.CANCELLED:
            print(job_id)
            return 0
        if state == job_runs.RUNNING and rec.get("cancel_requested"):
            print(f"{job_id}  cancel requested — stops at the next checkpoint")
            return 0
        print(f"job cancel: {job_id} is already {state}", file=sys.stderr)
        return 1
    board = _board(cfg)
    found = board.get(job_id)
    if found is None:
        print(f"job cancel: no such job {job_id}", file=sys.stderr)
        return 1
    lane, _ticket, _result = found
    if lane == "done":
        print(f"job cancel: {job_id} is already done", file=sys.stderr)
        return 1
    if not board.cancel(job_id):
        print(f"job cancel: could not cancel {job_id}", file=sys.stderr)
        return 1
    print(job_id)
    if job_muc_room(cfg):
        try:
            from xlii.farm_xmpp import publish_cancel
            if publish_cancel(cfg, job_id, by=job_node_name(cfg)) != 0:
                print("job cancel: on file board; MUC publish failed", file=sys.stderr)
        except ImportError:
            print(
                "job cancel: on file board; MUC needs xlii[daemon] extra",
                file=sys.stderr,
            )
        except Exception as e:
            print(f"job cancel: on file board; MUC failed: {e}", file=sys.stderr)
    return 0


def cmd_job_bench(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    node = (args.node or "").strip()
    if not node:
        print("job bench: node is required", file=sys.stderr)
        return 1
    until = (getattr(args, "until", "") or "").strip()
    if not job_muc_room(cfg):
        print(
            "job bench: jobs.muc is empty — bench is a cooperative room op",
            file=sys.stderr,
        )
        return 1
    try:
        from xlii.farm_xmpp import publish_bench
    except ImportError:
        print("job bench: MUC needs xlii[daemon] extra (slixmpp)", file=sys.stderr)
        return 1
    try:
        rc = publish_bench(cfg, node, by=job_node_name(cfg), until=until)
    except Exception as e:
        print(f"job bench: {e}", file=sys.stderr)
        return 1
    if rc == 0:
        print(node)
    return rc


def cmd_job_evict(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    node = (args.node or "").strip()
    if not node:
        print("job evict: node is required", file=sys.stderr)
        return 1
    if not job_muc_room(cfg):
        print(
            "job evict: jobs.muc is empty — evict is a MUC admin act (XEP-0045)",
            file=sys.stderr,
        )
        return 1
    try:
        from xlii.farm_xmpp import evict_node
    except ImportError:
        print(
            "job evict: needs xlii[daemon] extra (slixmpp) and MUC owner affiliation",
            file=sys.stderr,
        )
        return 1
    try:
        return evict_node(cfg, node)
    except Exception as e:
        print(f"job evict: {e}", file=sys.stderr)
        return 1


def cmd_job_accept(args: argparse.Namespace) -> int:
    """Poster accept of a quarantined foreign result — bumps rep, does not fuse."""
    from xlii.farm_market import RepStore, accept_quarantined, rep_path

    cfg = GlobalConfig.load()
    job_id = (args.id or "").strip()
    fp = (getattr(args, "fp", "") or "").strip()
    if not job_id:
        print("job accept: id is required", file=sys.stderr)
        return 1
    if not fp:
        print("job accept: --fp <fingerprint> is required", file=sys.stderr)
        return 1
    board = _board(cfg)
    try:
        counts = accept_quarantined(
            board, job_id, fingerprint=fp, rep=RepStore(rep_path(board.root)),
        )
    except JobError as e:
        print(f"job accept: {e}", file=sys.stderr)
        return 1
    print(f"{fp}  accepted={counts['accepted']} disputed={counts['disputed']} "
          f"abandoned={counts['abandoned']}")
    return 0


def cmd_job_close_deal(args: argparse.Namespace) -> int:
    """Close an open deal room by hand (#51 point 3)."""
    from xlii.farm_market import close_deal_room, is_deal_room

    cfg = GlobalConfig.load()
    room = (getattr(args, "room", "") or "").strip()
    if not room or not is_deal_room(room):
        print(f"job close-deal: {room or '(empty)'} is not a deal room", file=sys.stderr)
        return 1
    board = _board(cfg)
    if not close_deal_room(board.root, room, reason="closed by owner"):
        print(f"job close-deal: no open deal room {room}", file=sys.stderr)
        return 1
    print(f"closed deal room {room}")
    return 0


def cmd_job_invite(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    fp = (args.fp or "").strip()
    if not fp:
        print("job invite: fingerprint is required", file=sys.stderr)
        return 1
    venue = (getattr(args, "venue", "") or "").strip() or job_muc_room(cfg)
    if not venue:
        print(
            "job invite: jobs.muc is empty — pass --venue host or set jobs.muc",
            file=sys.stderr,
        )
        return 1
    try:
        from xlii.farm_xmpp import _creds
        from xlii.farm_market import create_deal_room
    except ImportError:
        print("job invite: needs xlii[daemon] extra (slixmpp)", file=sys.stderr)
        return 1
    try:
        dcfg, password = _creds()
    except Exception as e:
        print(f"job invite: {e}", file=sys.stderr)
        return 1

    async def _go() -> int:
        import asyncio
        from slixmpp import ClientXMPP

        xmpp = ClientXMPP(dcfg.jid, password)
        xmpp.register_plugin("xep_0030")
        xmpp.register_plugin("xep_0045")
        done = asyncio.Event()
        rc = 1
        room_out = ""

        async def _start(_e=None) -> None:
            nonlocal rc, room_out
            try:
                xmpp.send_presence()
                room_out = await create_deal_room(
                    xmpp, venue, fp, nick=job_node_name(cfg, dcfg.node_name),
                    state_file=dcfg.state_file,
                    blind_trust=bool(getattr(dcfg, "blind_trust", False)),
                    board_root=job_board_root(cfg),
                )
                rc = 0
            except Exception as e:
                print(f"job invite: {type(e).__name__}: {e}", file=sys.stderr)
                rc = 1
            finally:
                xmpp.disconnect()
                done.set()

        xmpp.add_event_handler("session_start", _start)
        xmpp.connect()
        await done.wait()
        if rc == 0:
            print(room_out)
        return rc

    import asyncio
    return asyncio.run(_go())


def cmd_job_approve(args: argparse.Namespace) -> int:
    """The owner's yes to a durable job waiting on them: it is queued at the
    same step with the approval recorded, and a runner is started for it."""
    from xlii import job_runs

    job_id = (args.id or "").strip()
    if not job_runs.is_durable_id(job_id):
        print(f"job approve: {job_id!r} is not a durable job id (d-…)", file=sys.stderr)
        return 1
    try:
        rec = job_runs.approve(job_id, (getattr(args, "request", "") or "").strip() or None)
    except job_runs.JobRunError as e:
        print(f"job approve: {e}", file=sys.stderr)
        return 1
    what = rec.get("approved") or {}
    print(f"{job_id}  approved {what.get('request')} — step {what.get('step')}: {what.get('command')}")
    if rec.get("state") == job_runs.WAITING:
        print(f"  {job_runs.waiting_note(rec)} (a sibling branch's retry)")
        return 0
    if getattr(args, "no_run", False):
        print("  queued; the next runner pass runs it")
        return 0
    try:
        job_runs.spawn_runner(job_id)
    except OSError as e:
        print(f"  queued; runner did not start: {e} (xlii job run-due --id {job_id})")
        return 0
    print("  running it now")
    return 0


def cmd_job_deny(args: argparse.Namespace) -> int:
    """The owner's no: a gated durable job fails by name; an owner step's
    question (J5) is answered no, queued at that step, and a runner started."""
    from xlii import job_runs

    job_id = (args.id or "").strip()
    if not job_runs.is_durable_id(job_id):
        print(f"job deny: {job_id!r} is not a durable job id (d-…)", file=sys.stderr)
        return 1
    try:
        rec = job_runs.deny(job_id, (getattr(args, "request", "") or "").strip() or None,
                            reason=" ".join(getattr(args, "reason", None) or []))
    except job_runs.JobRunError as e:
        print(f"job deny: {e}", file=sys.stderr)
        return 1
    if rec.get("state") != job_runs.QUEUED:
        print(f"{job_id}  failed — {rec.get('error')}")
        return 0
    # an owner step's question (J5): no is an answer, and the job goes on
    what = rec.get("answered") or {}
    print(f"{job_id}  answered no {what.get('request')} — step {what.get('step')}: {what.get('command')}")
    if getattr(args, "no_run", False):
        print("  queued; the next runner pass runs it")
        return 0
    try:
        job_runs.spawn_runner(job_id)
    except OSError as e:
        print(f"  queued; runner did not start: {e} (xlii job run-due --id {job_id})")
        return 0
    print("  running it now")
    return 0


def cmd_job_run_due(args: argparse.Namespace) -> int:
    """One runner pass over durable task runs (``--id`` for one record)."""
    from xlii import job_runs

    only = (getattr(args, "id", "") or "").strip() or None
    if only and job_runs.load(only) is None:
        print(f"job run-due: no such job {only}", file=sys.stderr)
        return 1
    if only:
        # The runner /tasks --durable spawns for the job it just posted: the
        # lease fences that one job, so it never waits behind another pass.
        ran = job_runs.run_due(GlobalConfig.load(), only_id=only)
    else:
        from xlii.job_runner import SKIP_BUSY, run_pass

        rep = run_pass(GlobalConfig.load(), runner="run-due", dark_gate=False)
        if rep.skipped == SKIP_BUSY:
            print("job run-due: another runner is mid-pass; skipped", file=sys.stderr)
            return 0
        ran = rep.ran
    if not ran:
        print("job run-due: nothing due", file=sys.stderr)
        return 0
    for rec in ran:
        err = f"  ({rec.get('error')})" if rec.get("error") else ""
        print(f"{rec.get('id')}  {rec.get('state')}{err}")
    return 0 if all(r.get("state") == job_runs.DONE for r in ran) else 1


def cmd_job_runner(args: argparse.Namespace) -> int:
    """``xlii job runner``: durable jobs, a pass a minute, in the foreground."""
    import signal

    from xlii.job_runner import StopFlag, run_forever
    from xlii.job_runs import become_subreaper

    # A step that double-forks out of its process group is reparented here,
    # not to init, so a stop can still find it (Linux).
    become_subreaper()
    stop = StopFlag()
    signal.signal(signal.SIGTERM, stop.set)
    signal.signal(signal.SIGINT, stop.set)
    return run_forever(stop, every_s=float(args.every), grace_s=float(args.grace))


def _print_result(res) -> int:
    stream = sys.stdout if res.rc == 0 else sys.stderr
    for line in res.lines:
        print(line, file=stream)
    return res.rc


def cmd_job_runner_install(args: argparse.Namespace) -> int:
    from xlii.runner_service import install

    return _print_result(install(force=bool(args.force)))


def cmd_job_runner_uninstall(args: argparse.Namespace) -> int:
    from xlii.runner_service import uninstall

    return _print_result(uninstall())


def cmd_job_runner_status(args: argparse.Namespace) -> int:
    from xlii.runner_service import status

    return _print_result(status())


def cmd_job_watch(args: argparse.Namespace) -> int:
    cfg = GlobalConfig.load()
    offers = job_offers(cfg)
    room = (getattr(args, "room", "") or "").strip()
    muc = room or job_muc_room(cfg)
    if not offers and not muc:
        print(
            "job watch: jobs.offers is empty — this box will not pick up work",
            file=sys.stderr,
        )
        return 1
    if muc:
        try:
            from xlii.farm_xmpp import run_watch
        except ImportError:
            print(
                "job watch: MUC needs xlii[daemon] extra (slixmpp)",
                file=sys.stderr,
            )
            return 1
        try:
            return run_watch(cfg, once=bool(getattr(args, "once", False)), room=room)
        except Exception as e:
            print(f"job watch: MUC failed: {e}", file=sys.stderr)
            return 1

    board = _board(cfg)
    from xlii.job_run import pick_and_run

    poll = max(0.5, float(getattr(args, "poll", 2.0) or 2.0))
    once = bool(getattr(args, "once", False))
    while True:
        result = pick_and_run(cfg, board)
        if result is not None:
            print(
                f"{result.status} {result.id} {result.job} "
                f"({result.reason or 'ok'})",
                file=sys.stderr,
            )
            if once:
                return 0 if result.status == "done" else 1
        elif once:
            print("job watch: nothing eligible", file=sys.stderr)
            return 0
        if once:
            break
        time.sleep(poll)
    return 0


def register(sub) -> None:
    p = sub.add_parser(
        "job",
        help="Named advisory farm jobs: post an ad, watch as a node, read results.",
    )
    jsub = p.add_subparsers(dest="job_cmd", required=True)

    p_post = jsub.add_parser("post", help="Post an advisory job ad (throne).")
    p_post.add_argument("--job", default="explore", help="Named job (v0: explore)")
    p_post.add_argument("--task", required=True, help="What the node should answer")
    p_post.add_argument(
        "--context", default="",
        help="Pasted snippets, a file path, or - for stdin (brief workplace)",
    )
    p_post.add_argument("--accept", default="", help="What 'done' looks like")
    p_post.add_argument(
        "--project", default="",
        help="local-project name (must exist in the node's jobs.projects)",
    )
    p_post.add_argument("--rev", default="", help="Optional git rev hint")
    p_post.add_argument("--budget", type=float, default=None, help="Soft USD cap")
    p_post.add_argument("--max-iters", type=int, default=8, dest="max_iters")
    p_post.add_argument(
        "--kind", default=KIND_ADVISORY,
        help="advisory (house) or market (cross-throne; refuses context / stage / lab)",
    )
    p_post.add_argument("--room", default="",
                        help="Post into this room (a deal room, deal-…@host: its ticket is a market one) instead of jobs.muc")
    p_post.set_defaults(func=cmd_job_post)

    p_ls = jsub.add_parser("ls", help="List durable task runs and open / claimed / done jobs.")
    p_ls.set_defaults(func=cmd_job_ls)

    p_due = jsub.add_parser(
        "run-due",
        help="Run queued durable task runs (requeues any whose lease expired).",
    )
    p_due.add_argument("--id", default="", help="Only this durable job (d-…)")
    p_due.set_defaults(func=cmd_job_run_due)

    from xlii.job_runs import DEFAULT_GRACE_S

    p_runner = jsub.add_parser(
        "runner",
        help="Run durable task runs in the foreground, a pass a minute (install: a user service).",
    )
    p_runner.add_argument("--every", type=float, default=60.0,
                          help="Seconds between passes (default 60)")
    p_runner.add_argument("--grace", type=float, default=DEFAULT_GRACE_S,
                          help="On SIGTERM, seconds the running step gets to finish "
                               f"before it is stopped (default {DEFAULT_GRACE_S:g})")
    p_runner.set_defaults(func=cmd_job_runner)
    rsub = p_runner.add_subparsers(dest="runner_cmd")
    p_inst = rsub.add_parser(
        "install",
        help="Write and start a user service that runs `xlii job runner` and restarts it "
             "(systemd user unit; launchd agent on macOS).",
    )
    p_inst.add_argument("--user", action="store_true",
                        help="A user service (the default and the only kind)")
    p_inst.add_argument("--force", action="store_true",
                        help="Rewrite a unit that differs from what install would write")
    p_inst.set_defaults(func=cmd_job_runner_install)
    p_uninst = rsub.add_parser("uninstall", help="Stop, disable and remove the runner's user service.")
    p_uninst.add_argument("--user", action="store_true", help="A user service (the default)")
    p_uninst.set_defaults(func=cmd_job_runner_uninstall)
    p_stat = rsub.add_parser(
        "status", help="Whether the runner's service is installed and active, and the last pass.")
    p_stat.set_defaults(func=cmd_job_runner_status)

    p_appr = jsub.add_parser(
        "approve",
        help="The owner's yes to a durable job waiting on you: it runs the step it asked about.",
    )
    p_appr.add_argument("id", help="Durable job id (d-…)")
    p_appr.add_argument("--request", default="",
                        help="The request id it asked with (r-…); refused when it no longer matches")
    p_appr.add_argument("--no-run", action="store_true", dest="no_run",
                        help="Only queue it; the next runner pass runs it")
    p_appr.set_defaults(func=cmd_job_approve)
    p_deny = jsub.add_parser(
        "deny", help="The owner's no to a durable job waiting on you: a gate fails it by name; "
                     "an owner step's question takes its no branch.")
    p_deny.add_argument("id", help="Durable job id (d-…)")
    p_deny.add_argument("--request", default="", help="The request id it asked with (r-…)")
    p_deny.add_argument("--no-run", action="store_true", dest="no_run",
                        help="An owner step's no: only queue it; the next runner pass runs it")
    p_deny.add_argument("reason", nargs="*", help="Why (kept in the job's error or history)")
    p_deny.set_defaults(func=cmd_job_deny)

    p_show = jsub.add_parser("show", help="Print one ticket (and result if done) or durable run.")
    p_show.add_argument("id")
    p_show.set_defaults(func=cmd_job_show)

    p_res = jsub.add_parser("result", help="Print a done job's text.")
    p_res.add_argument("id")
    p_res.add_argument("--json", action="store_true")
    p_res.set_defaults(func=cmd_job_result)

    p_watch = jsub.add_parser(
        "watch",
        help="Node loop: claim the next eligible ad and run it (explore, no bash).",
    )
    p_watch.add_argument("--once", action="store_true", help="One pick or idle, then exit")
    p_watch.add_argument("--poll", type=float, default=2.0, help="Seconds between scans")
    p_watch.add_argument("--room", default="",
                         help="Watch this room alone (a deal room) instead of jobs.muc and the deal rooms joined")
    p_watch.set_defaults(func=cmd_job_watch)

    p_cancel = jsub.add_parser(
        "cancel",
        help="Withdraw a ticket (cooperative). Running node aborts within one iteration.",
    )
    p_cancel.add_argument("id", help="Ticket id or durable job id (d-…)")
    p_cancel.set_defaults(func=cmd_job_cancel)

    p_bench = jsub.add_parser(
        "bench",
        help="Flip a node pickup → observe (cooperative). Daemon stays up.",
    )
    p_bench.add_argument("node", help="Node nick to bench")
    p_bench.add_argument("--until", default="", help="Optional until stamp (informational)")
    p_bench.set_defaults(func=cmd_job_bench)

    p_evict = jsub.add_parser(
        "evict",
        help="Kick / revoke MUC membership (enforced, XEP-0045). Requires owner affiliation.",
    )
    p_evict.add_argument("node", help="Node nick to evict")
    p_evict.set_defaults(func=cmd_job_evict)

    p_accept = jsub.add_parser(
        "accept",
        help="Accept a quarantined market result (bumps fingerprint rep; never auto-fuses).",
    )
    p_accept.add_argument("id", help="Ticket id")
    p_accept.add_argument("--fp", required=True, help="OMEMO fingerprint to credit")
    p_accept.set_defaults(func=cmd_job_accept)

    p_invite = jsub.add_parser(
        "invite",
        help="Open a deal room and invite a market badge (fingerprint). Terms first.",
    )
    p_invite.add_argument("fp", help="Invitee's OMEMO fingerprint")
    p_invite.add_argument("--venue", default="", help="Venue host or room JID")
    p_invite.set_defaults(func=cmd_job_invite)

    p_close_deal = jsub.add_parser(
        "close-deal",
        help="Close an open deal room so the daemon's deal door shuts to that peer.",
    )
    p_close_deal.add_argument("room", help="Deal room address (deal-…@host)")
    p_close_deal.set_defaults(func=cmd_job_close_deal)
