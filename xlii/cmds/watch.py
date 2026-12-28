"""``xlii watch`` — the watch engine's door by hand (proposals/watch-engine.md E0).

The engine runs on its own (the daemon, or the face's idle tick). This command
is for the owner: put a subject on the radar, see what is watched and when each
source last fetched, run one pass now, and read what came in. No model is
involved anywhere here.
"""
from __future__ import annotations

import argparse
import time

from rich.markup import escape

from xlii.ui import console


def _cfg():
    from xlii.config import GlobalConfig

    return GlobalConfig.load()


def _age(epoch: float, now: float) -> str:
    if not epoch:
        return "never"
    s = int(now - epoch)
    if s < 90:
        return f"{s}s ago"
    if s < 5400:
        return f"{s // 60}m ago"
    return f"{s // 3600}h ago"


def cmd_watch_list(_args: argparse.Namespace) -> int:
    from xlii.watch_engine import status

    now = time.time()
    st = status(_cfg(), now=now)
    console.print(f"[bold]kinds:[/bold] {', '.join(st['kinds'])}")
    console.print("[bold]radar[/bold]")
    if not st["radar"]:
        console.print("  (empty — `xlii watch add NVDA`)")
    for e in st["radar"]:
        exp = "pinned" if e.get("pinned") else (
            f"expires in {max(0, int((float(e.get('expires') or 0) - now) // 86400))}d")
        label = f" · {e['label']}" if e.get("label") else ""
        console.print(f"  {escape(str(e['subject']))}{escape(label)}  [dim]{e.get('kind')} · {e.get('owner')} · {exp}[/dim]")
    from xlii.watch_triggers import describe, load_triggers

    trigs = load_triggers()
    if trigs:
        console.print("[bold]triggers[/bold]")
        for tr in trigs:
            state = "armed" if tr.get("armed", True) else f"tripped ×{len(tr.get('fired') or [])}"
            console.print(f"  {escape(tr['id'])}  {escape(describe(tr))}  [dim]{tr.get('owner')} · {state}[/dim]")
    console.print("[bold]sources[/bold]")
    for s in st["sources"]:
        state = "on" if s["enabled"] else "off"
        hours = " · market hours" if s["market_hours"] else ""
        key = f" · [yellow]{escape(s['key'])}[/yellow]" if s.get("key") else ""
        if s.get("auth"):
            key += f" · [yellow]{escape(s['auth'])}[/yellow]"
        console.print(
            f"  {s['name']}  [dim]{s['plugin']} · every {s['every_s'] // 60}m · "
            f"today {s['today']}/{s['daily_cap']} · last {_age(s['last'], now)} · {state}{hours}[/dim]{key}"
        )
    return 0


def cmd_watch_add(args: argparse.Namespace) -> int:
    from xlii.watch_engine import add_subject, allowed_kinds, resolve_social

    cfg = _cfg()
    if args.kind != "market" and args.kind not in allowed_kinds(cfg):
        console.print(f"[yellow]watch kind {escape(str(args.kind))!s} is not enabled on this box "
                      f"(config watch.kinds); nothing added[/yellow]")
        return 1
    try:
        e = add_subject(args.subject, kind=args.kind, label=args.label or "", owner=args.owner,
                        provenance="xlii watch add", pinned=bool(args.pin),
                        ttl_days=max(1, int(args.days)))
    except ValueError as err:
        console.print(f"[red]{escape(str(err))}[/red]")
        return 1
    tail = "pinned" if e.get("pinned") else f"for {args.days} days unless mentioned again"
    console.print(f"[green]✓[/green] watching {escape(str(e['subject']))} ({e['kind']}, {e['owner']}) — {tail}")
    if e.get("kind") == "social":
        ok, note = resolve_social(e["subject"], cfg)
        if note:
            # an unresolved X handle is on the radar and waiting: the add succeeded
            console.print(("[green]✓[/green] " if ok else "[yellow]on the radar, waiting:[/yellow] ") + escape(note))
    return 0


def cmd_watch_rm(args: argparse.Namespace) -> int:
    from xlii.watch_engine import remove_subject

    if remove_subject(args.subject, kind=args.kind):
        console.print(f"[green]✓[/green] {args.subject.upper() if args.kind == 'market' else args.subject} off the radar")
        return 0
    console.print(f"[yellow]not on the radar:[/yellow] {args.subject}")
    return 1


def cmd_watch_tick(args: argparse.Namespace) -> int:
    from xlii.watch_engine import tick
    from xlii.watch_triggers import check_triggers

    rep = tick(_cfg(), runner="cli", force=bool(args.force))
    if rep.dark:
        console.print("[dim]house is DARK — nothing fetched[/dim]")
        return 0
    if rep.skipped:
        console.print("[dim]another runner holds the lock — skipped[/dim]")
        return 0
    if not rep.due:
        console.print("[dim]nothing due (add --force to fetch now; caps still hold)[/dim]")
    for source, subject in rep.fetched:
        console.print(f"  fetched {source} · {subject}")
    for source, why in rep.skipped_sources:
        console.print(f"  [dim]{escape(source)} skipped — {escape(why)}[/dim]")
    console.print(f"[bold]{rep.observations}[/bold] new observation(s)")
    for err in rep.errors:
        console.print(f"  [yellow]{escape(str(err))}[/yellow]")
    from xlii.watch_score import score_new

    sc = score_new(_cfg())
    if sc["scored"] or sc["duplicates"] or sc["errors"]:
        console.print(f"  scored {sc['scored']} headline(s) · {sc['material']} material · "
                      f"{sc['duplicates']} duplicate(s) · {sc['backend']}" + (" · day capped" if sc["capped"] else ""))
        for err in sc["errors"]:
            console.print(f"  [yellow]{escape(str(err))}[/yellow]")
    _print_check(check_triggers(_cfg(), runner="cli"))
    from xlii.forecast_ledger import describe as _describe, resolve_theses

    for th in resolve_theses():
        console.print(f"  [bold]graded[/bold] {escape(_describe(th))}")
    return 0


def _print_check(chk) -> None:
    for trip in chk.trips:
        done = " · task " + ("ok" if (trip.get("task") or {}).get("ok") else "failed") if trip.get("task") else ""
        job = f" · job {trip['ticket'][:8]}" if trip.get("ticket") else ""
        console.print(f"  [bold]tripped[/bold] {escape(str(trip.get('subject')))}: {escape(str(trip.get('note')))}{done}{job}")
    for tid, why in chk.deferred:
        console.print(f"  [yellow]{escape(tid)}: deferred — {escape(why)}[/yellow]")
    for err in chk.errors:
        console.print(f"  [yellow]{escape(str(err))}[/yellow]")


def _default_owner(cond: dict, subject: str) -> str:
    """biff for the market; mojo for a post; the courier for the owner's own
    inbox (social-watch S3) — a seat that must be on the roster to brief, and
    never mojo: the inbox reaches the seat that holds the card, no other."""
    if cond.get("type") != "post":
        return "biff"
    if str(subject or "").strip().lower().startswith(("dm:", "mention:", "mail:")):
        return "courier"                        # the inbox, mentions and mail are the courier's; never mojo
    return "mojo"


def cmd_watch_trigger_add(args: argparse.Namespace) -> int:
    from xlii.watch_engine import allowed_kinds
    from xlii.watch_triggers import add_trigger, describe

    cfg = _cfg()
    if args.kind not in allowed_kinds(cfg):
        console.print(f"[red]watch kind {args.kind!r} is not enabled (config watch.kinds)[/red]")
        return 1
    if args.cross is not None:
        cond = {"type": "cross", "level": args.cross, "direction": args.direction}
    elif args.move is not None:
        cond = {"type": "move", "pct": args.move}
    elif args.filing is not None:
        cond = {"type": "filing", "forms": args.filing}
    elif args.material is not None:
        cond = {"type": "material", "min": args.material}
    elif getattr(args, "post", None) is not None:
        cond = {"type": "post", "match": args.post}
    else:
        console.print("[red]need --cross LEVEL, --move PERCENT, --filing [FORMS], --material [MIN] or --post [REGEX][/red]")
        return 1
    owner = args.owner or _default_owner(cond, args.subject)
    task = {"name": args.task, "project": args.project, "args": args.task_args} if args.task else None
    try:
        rec = add_trigger(args.subject, cond=cond, owner=owner, action=args.action, task=task,
                          xmpp=bool(args.xmpp), repeat=bool(args.repeat), set_by="owner",
                          provenance="xlii watch trigger add", kind=args.kind, label=args.label or "")
    except ValueError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return 1
    tail = "stays armed after a trip" if rec["repeat"] else "trips once"
    console.print(f"[green]✓[/green] {escape(rec['id'])}  {escape(describe(rec))} — {tail}")
    return 0


def cmd_watch_trigger_rm(args: argparse.Namespace) -> int:
    from xlii.watch_triggers import remove_trigger

    ok, why = remove_trigger(args.id)
    if ok:
        console.print(f"[green]✓[/green] {escape(args.id)} dropped")
        return 0
    console.print(f"[yellow]{escape(args.id)}: {escape(why)}[/yellow]")
    return 1


def cmd_watch_trigger_list(_args: argparse.Namespace) -> int:
    from xlii.watch_triggers import describe, load_triggers

    trigs = load_triggers()
    if not trigs:
        console.print("  (no triggers — `xlii watch trigger add NVDA --cross 180 --direction above`)")
        return 0
    for tr in trigs:
        fired = tr.get("fired") or []
        state = "armed" if tr.get("armed", True) else "tripped"
        last = f" · last {str(fired[-1].get('trip', ''))[:10]}" if fired else ""
        flags = "".join(f" · {f}" for f in ("xmpp", "repeat") if tr.get(f))
        console.print(f"  {escape(tr['id'])}  {escape(describe(tr))}  "
                      f"[dim]{tr.get('owner')} · {state}{flags}{escape(last)}[/dim]")
    return 0


def cmd_watch_trips(args: argparse.Namespace) -> int:
    from xlii.watch_triggers import list_trips

    trips = list_trips(since=time.time() - float(args.hours) * 3600)
    if not trips:
        console.print("[dim]no trips in that window[/dim]")
        return 0
    for tr in trips[-int(args.limit):]:
        when = str((tr.get("row") or {}).get("fetched_at") or "")[:16]
        task = tr.get("task") or {}
        bits = [f"job {tr['ticket'][:8]}" if tr.get("ticket") else "",
                ("task ok" if task.get("ok") else f"task failed: {task.get('detail', '')}") if task else "",
                "xmpp" if tr.get("xmpp") else "",
                f"chart {tr['chart']}" if tr.get("chart") else ""]
        tail = " · ".join(b for b in bits if b)
        console.print(f"  {escape(when)}  {escape(str(tr.get('subject')))}  {escape(str(tr.get('note')))}"
                      f"  [dim]{escape(tail)}[/dim]")
        for err in tr.get("errors") or []:
            console.print(f"      [yellow]{escape(str(err))}[/yellow]")
    console.print(f"[dim]{len(trips)} in the last {args.hours}h[/dim]")
    return 0


def cmd_watch_thesis_add(args: argparse.Namespace) -> int:
    from xlii.forecast_ledger import add_thesis, describe

    if args.above is not None:
        cond = {"type": "above", "level": args.above}
    elif args.below is not None:
        cond = {"type": "below", "level": args.below}
    elif args.move is not None:
        cond = {"type": "return", "pct": args.move, "direction": "down" if args.down else "up"}
    elif args.beats:
        cond = {"type": "outperform", "margin": args.margin}
    else:
        console.print("[red]need --above L | --below L | --move PCT [--down] | --beats TICKER [--margin PCT][/red]")
        return 1
    from xlii.roster import load_roster

    if args.owner not in load_roster().seats:
        console.print(f"[red]--owner {args.owner!r} is not a seat on the roster — a thesis is a seat's record[/red]")
        return 1
    try:
        rec = add_thesis(args.subject, owner=args.owner, cond=cond, prob=args.prob, horizon_days=args.days,
                         claim=args.claim or "", benchmark=args.beats or "", provenance="xlii watch thesis add")
    except ValueError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return 1
    console.print(f"[green]✓[/green] {escape(rec['id'])}  {escape(describe(rec))}")
    return 0


def cmd_watch_thesis_rm(args: argparse.Namespace) -> int:
    from xlii.forecast_ledger import remove_thesis

    ok, why = remove_thesis(args.id)
    if ok:
        console.print(f"[green]✓[/green] {escape(args.id)} dropped")
        return 0
    console.print(f"[yellow]{escape(args.id)}: {escape(why)}[/yellow]")
    return 1


def cmd_watch_thesis_list(args: argparse.Namespace) -> int:
    from xlii.forecast_ledger import describe, load_theses

    rows = [t for t in load_theses() if not args.owner or t.get("owner") == args.owner]
    if not rows:
        console.print("  (no theses — `xlii watch thesis add NVDA --above 200 --days 90 --prob 0.6`)")
        return 0
    for t in rows:
        console.print(f"  {escape(t['id'])}  {escape(describe(t))}  [dim]{t.get('owner')}[/dim]")
    return 0


def cmd_watch_thesis_resolve(_args: argparse.Namespace) -> int:
    from xlii.forecast_ledger import describe, resolve_theses

    changed = resolve_theses()
    if not changed:
        console.print("[dim]nothing to grade[/dim]")
        return 0
    for t in changed:
        console.print(f"  [bold]{t['status']}[/bold]  {escape(describe(t))}")
    return 0


def cmd_watch_calibration(args: argparse.Namespace) -> int:
    from xlii.forecast_ledger import calibration, render_calibration

    console.print(escape(render_calibration(calibration(args.owner or ""))))
    return 0


def cmd_watch_calendar(args: argparse.Namespace) -> int:
    from xlii.watch_calendar import events, render_lines, write_ics

    evs = events(ahead_days=int(args.days), back_days=int(args.back))
    if args.ics:
        path = write_ics(args.ics, evs)
        console.print(f"[green]✓[/green] {len(evs)} event(s) → {escape(str(path))}")
        return 0
    if not evs:
        console.print(f"[dim]no dated events in the window ({args.back}d back, {args.days}d ahead)[/dim]")
        return 0
    for line in render_lines(evs, limit=int(args.limit)):
        console.print("  " + escape(line))
    console.print(f"[dim]{len(evs)} event(s) · {args.back}d back · {args.days}d ahead · --ics FILE exports them[/dim]")
    return 0


def cmd_watch_note(args: argparse.Namespace) -> int:
    from xlii.watch_digest import desk_note, last_noted, note_budget, note_tokens

    cfg = _cfg()
    block = desk_note(cfg, mark=bool(args.mark))        # the face marks after Mojo's turn; --mark does it here
    if not block:
        since = last_noted()
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(since)) if since else "the last day"
        console.print(f"[dim]nothing new on the desk since {when}[/dim]")
        return 0
    for line in block.splitlines():
        console.print(escape(line))
    tail = "stamped: the next note starts here" if args.mark else "not stamped (--mark advances the desk)"
    console.print(f"[dim]{note_tokens(block)} tokens of {note_budget(cfg)} · {tail}[/dim]")
    return 0


def cmd_watch_chart(args: argparse.Namespace) -> int:
    from xlii.watch_charts import ChartError, chart_series

    try:
        path = chart_series(args.subject, days=int(args.days), out=args.out or None)
    except ChartError as e:
        console.print(f"[red]no chart: {escape(str(e))}[/red]")
        return 1
    if path is None:
        console.print(f"[yellow]no chart: the store holds fewer than two quotes for {escape(args.subject.upper())} "
                      f"in the last {args.days}d[/yellow]")
        return 1
    console.print(
        f"[green]✓[/green] {escape(str(path))}",
        no_wrap=True,
        overflow="ignore",
        crop=False,
    )
    return 0


def cmd_watch_show(args: argparse.Namespace) -> int:
    from xlii.watch_engine import read_observations

    since = time.time() - float(args.hours) * 3600
    rows = read_observations(args.subject or "", since=since, source=args.source or "")
    if not rows:
        console.print("[dim]no observations in that window[/dim]")
        return 0
    for r in rows[-int(args.limit):]:
        when = str(r.get("fetched_at") or "")[11:16]
        if r.get("kind") == "quote":
            console.print(f"  {when}  {escape(str(r.get('subject')))}  {r.get('price')} "
                          f"{escape(str(r.get('currency', '')))}  [dim]prev {r.get('prev_close')} · "
                          f"{escape(str(r.get('market_state', '')))}[/dim]")
        elif r.get("kind") == "news":
            console.print(f"  {when}  {escape(str(r.get('subject')))}  {escape(str(r.get('title')))}  "
                          f"[dim]{escape(str(r.get('publisher', '')))}[/dim]")
        elif r.get("kind") == "post":
            from xlii.mail_screen import stage_a_clean

            cred = f" · credibility {r.get('credibility')}" if r.get("credibility") else ""
            screen = ""
            if r.get("channel") == "mail" and r.get("screen_status") in ("flagged", "held"):
                why = ", ".join(str(x) for x in (r.get("screen_reasons") or ()) if x)
                screen = f" · screen {r.get('screen_status')}" + (f" ({why})" if why else "")
                if r.get("screen_status") == "held" and r.get("link"):
                    link = stage_a_clean(str(r.get("link") or ""), multiline=False)
                    if link.lower().startswith(("http://", "https://")):
                        screen += f" · {link}"
            author = stage_a_clean(str(r.get("author") or ""), multiline=False)
            text = stage_a_clean(str(r.get("text") or ""), multiline=False)[:120]
            console.print(f"  {when}  {escape(str(r.get('subject')))}  {escape(author)}: "
                          f"{escape(text)}  "
                          f"[dim]{escape(str(r.get('source', '')))} · {escape(str(r.get('channel', '')))} · "
                          f"posted {escape(str(r.get('posted_at', ''))[:16])}{cred}{escape(screen)}[/dim]")
        else:
            console.print(f"  {when}  {r.get('subject')}  {r.get('kind')}")
    console.print(f"[dim]{len(rows)} in the last {args.hours}h[/dim]")
    return 0


def register(sub) -> None:
    p = sub.add_parser(
        "watch",
        help="The watch engine: the radar, its sources, one pass now, and what came in.",
    )
    s = p.add_subparsers(dest="watch_cmd", required=True)

    p_list = s.add_parser("list", help="The radar and each source's cadence, cap and last fetch.")
    p_list.set_defaults(func=cmd_watch_list)

    p_add = s.add_parser("add", help="Put a subject on the radar (a ticker for kind market).")
    p_add.add_argument("subject")
    p_add.add_argument("--kind", default="market", help="Watch kind (default market).")
    p_add.add_argument("--label", default="", help="A name for news queries, e.g. Nvidia.")
    p_add.add_argument("--owner", default="biff", help="The seat that owns the entry.")
    p_add.add_argument("--days", type=int, default=14, help="Days until it fades unless mentioned again.")
    p_add.add_argument("--pin", action="store_true", help="Never fade.")
    p_add.set_defaults(func=cmd_watch_add)

    p_rm = s.add_parser("rm", help="Take a subject off the radar.")
    p_rm.add_argument("subject")
    p_rm.add_argument("--kind", default="market")
    p_rm.set_defaults(func=cmd_watch_rm)

    p_tick = s.add_parser("tick", help="Run one pass now (what the daemon does every minute).")
    p_tick.add_argument("--force", action="store_true", help="Ignore the cadence and market hours; caps still hold.")
    p_tick.set_defaults(func=cmd_watch_tick)

    p_trig = s.add_parser("trigger", help="Triggers: a price crossing a level or a daily move trips a brief, a task, or both.")
    ts = p_trig.add_subparsers(dest="trigger_cmd", required=True)
    p_ta = ts.add_parser("add", help="Set a trigger on a subject (it goes on the radar if it is not there).")
    p_ta.add_argument("subject")
    p_ta.add_argument("--cross", type=float, help="A price level the quote crosses.")
    p_ta.add_argument("--direction", choices=["above", "below", "either"], default="either",
                      help="Which way the cross counts (default either).")
    p_ta.add_argument("--move", type=float, help="A move of this many percent in a day, either way.")
    p_ta.add_argument("--filing", nargs="?", const="any", default=None, metavar="FORMS",
                      help="A filing appearing (EDGAR); forms as 10-K,8-K,S-1 or omitted for any.")
    p_ta.add_argument("--post", nargs="?", const="any", default=None, metavar="REGEX",
                      help="A new post on a social subject (any, or one whose text matches REGEX, code-only).")
    p_ta.add_argument("--material", nargs="?", const=0.67, default=None, type=float, metavar="MIN",
                      help="A headline scored material at MIN or more (default 0.67) by the evaluator pass.")
    p_ta.add_argument("--action", choices=["brief", "task", "both"], default="brief",
                      help="brief: the owning seat wakes and briefs · task: run your task, no model · both.")
    p_ta.add_argument("--task", default="", help="Task name (project .xlii/tasks/ or stock) for action task|both.")
    p_ta.add_argument("--project", default="", help="Project root whose task runs; {{prev}} = the trip record (JSON, also on stdin).")
    p_ta.add_argument("--args", dest="task_args", default="", help="Declared task params, name=value …")
    p_ta.add_argument("--xmpp", action="store_true", help="Also reach the phone over xmpp (the daemon).")
    p_ta.add_argument("--repeat", action="store_true", help="Stay armed after a trip (default: trip once).")
    p_ta.add_argument("--owner", default=None,
                      help="The seat that briefs (default biff; mojo for --post; the courier for dm:, mention: and mail:).")
    p_ta.add_argument("--kind", default="market")
    p_ta.add_argument("--label", default="", help="A name for news queries when the subject is new.")
    p_ta.set_defaults(func=cmd_watch_trigger_add)
    p_tr = ts.add_parser("rm", help="Drop a trigger by id.")
    p_tr.add_argument("id")
    p_tr.set_defaults(func=cmd_watch_trigger_rm)
    p_tl = ts.add_parser("list", help="The triggers, armed or tripped.")
    p_tl.set_defaults(func=cmd_watch_trigger_list)

    p_trips = s.add_parser("trips", help="What tripped, newest last, and what was done.")
    p_trips.add_argument("--hours", type=float, default=48)
    p_trips.add_argument("--limit", type=int, default=40)
    p_trips.set_defaults(func=cmd_watch_trips)

    p_th = s.add_parser("thesis", help="The forecast ledger: theses written when made, graded by code at the horizon.")
    th = p_th.add_subparsers(dest="thesis_cmd", required=True)
    p_tha = th.add_parser("add", help="Write a thesis: one condition, a horizon, a probability.")
    p_tha.add_argument("subject")
    p_tha.add_argument("--above", type=float, help="Price at the horizon at or above this.")
    p_tha.add_argument("--below", type=float, help="Price at the horizon at or below this.")
    p_tha.add_argument("--move", type=float, help="A move of this many percent from today's price.")
    p_tha.add_argument("--down", action="store_true", help="With --move: a fall, not a rise.")
    p_tha.add_argument("--beats", default="", help="A benchmark ticker to outperform (SPY).")
    p_tha.add_argument("--margin", type=float, default=0.0, help="With --beats: by at least this many percent.")
    p_tha.add_argument("--days", type=int, required=True, help="Horizon in days (1–365).")
    p_tha.add_argument("--prob", type=float, required=True, help="Probability it happens (0.01–0.99, or a percent).")
    p_tha.add_argument("--claim", default="", help="The idea in one line.")
    p_tha.add_argument("--owner", default="biff", help="The seat whose record it is (default biff).")
    p_tha.set_defaults(func=cmd_watch_thesis_add)
    p_thr = th.add_parser("rm", help="Drop an open thesis by id (a graded one stays).")
    p_thr.add_argument("id")
    p_thr.set_defaults(func=cmd_watch_thesis_rm)
    p_thl = th.add_parser("list", help="The theses, open and graded.")
    p_thl.add_argument("--owner", default="")
    p_thl.set_defaults(func=cmd_watch_thesis_list)
    p_thg = th.add_parser("resolve", help="Grade the theses past their horizon now (the runners do this each pass).")
    p_thg.set_defaults(func=cmd_watch_thesis_resolve)

    p_calendar = s.add_parser("calendar", help="Dated events from the store: thesis horizons, radar fades, filings, trips; --ics exports them.")
    p_calendar.add_argument("--days", type=int, default=60, help="Days ahead (default 60).")
    p_calendar.add_argument("--back", type=int, default=30, help="Days back (default 30).")
    p_calendar.add_argument("--limit", type=int, default=40)
    p_calendar.add_argument("--ics", default="", help="Write the events as an .ics file here.")
    p_calendar.set_defaults(func=cmd_watch_calendar)
    p_note = s.add_parser("note", help="The desk note Mojo reads: what crossed the desk since the last one, token-capped.")
    p_note.add_argument("--mark", action="store_true", help="Advance the desk (the face does this on Mojo's turn).")
    p_note.set_defaults(func=cmd_watch_note)

    p_chart = s.add_parser("chart", help="Draw a subject's stored quotes as a PNG (Pillow, no model).")
    p_chart.add_argument("subject")
    p_chart.add_argument("--days", type=int, default=30)
    p_chart.add_argument("--out", default="", help="Where to write it (default <config>/watch/charts/<SUBJECT>-<days>d.png).")
    p_chart.set_defaults(func=cmd_watch_chart)

    p_cal = s.add_parser("calibration", help="Stated probability against how often it happened, and the Brier score.")
    p_cal.add_argument("--owner", default="", help="One seat's table (default: everyone's).")
    p_cal.set_defaults(func=cmd_watch_calibration)

    p_show = s.add_parser("show", help="Observations in the store, newest last.")
    p_show.add_argument("subject", nargs="?", default="")
    p_show.add_argument("--hours", type=float, default=24)
    p_show.add_argument("--source", default="")
    p_show.add_argument("--limit", type=int, default=40)
    p_show.set_defaults(func=cmd_watch_show)
