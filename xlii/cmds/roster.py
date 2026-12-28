"""`xlii roster` / `xlii seat` — headless house seat CRUD."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from xlii.roster import (
    RosterError,
    format_roster_list,
    format_seat_show,
    load_roster,
    seat_add,
    seat_edit,
    seat_rm,
    seat_show,
)



def cmd_roster_list(_args: argparse.Namespace) -> int:
    print(format_roster_list(load_roster()))
    return 0


def cmd_seat_add(args: argparse.Namespace) -> int:
    if getattr(args, "stock", False):
        # the stock seat as shipped — persona + flags (plugins, desk, live), not a bare role copy
        from xlii.stock_seats import install_stock_seat

        installed, note = install_stock_seat(args.name.strip(), refresh=bool(getattr(args, "refresh", False)))
        print(f"seat add --stock {args.name.strip()}: {note}")
        return 0 if installed or "kept" in note else 1
    try:
        seat = seat_add(
            args.name.strip(),
            role=(args.role or "").strip(),
            persona=(args.persona or "").strip(),
            hire=(args.hire or "read").strip(),
            brain=(args.brain or "pool").strip(),
            cap=(args.cap or "worker").strip(),
        )
    except (RosterError, ValueError, FileExistsError) as e:
        print(f"seat add: {e}", file=sys.stderr)
        return 1
    print(f"added seat {seat.name}")
    return 0


def cmd_seat_show(args: argparse.Namespace) -> int:
    try:
        seat = seat_show(args.name.strip())
    except RosterError as e:
        print(f"seat show: {e}", file=sys.stderr)
        return 1
    print(format_seat_show(seat))
    return 0


def cmd_seat_qr(args: argparse.Namespace) -> int:
    """Print a seat's phone-contact QR (no name: every seat with an address)."""
    from xlii.config import GlobalConfig
    from xlii.jid_house import seat_contact, seat_state_dir, seats_with_addresses
    from xlii.pairing_gate import qr_ansi

    cfg = GlobalConfig.load()
    name = (args.name or "").strip()
    names = [name] if name else seats_with_addresses(cfg)
    if not names:
        print("seat qr: no seat has an address yet — `/seat jid <name>` mints one", file=sys.stderr)
        return 1
    state_dir = seat_state_dir()
    rc = 0
    for n in names:
        contact, why = seat_contact(cfg, n, state_dir=state_dir)
        if contact is None:
            print(f"seat qr: {why}", file=sys.stderr)
            rc = 1
            continue
        print(f"{n} — {contact['jid']}")
        qr = qr_ansi(contact["uri"])
        if qr:
            print(qr)
        print(f"  {contact['uri']}")
        print("  Scan in Conversations (add contact → scan) to add and verify it.\n")
    return rc


def cmd_seat_edit(args: argparse.Namespace) -> int:
    updates: dict[str, str] = {}
    if args.role is not None:
        updates["role"] = args.role
    if args.persona is not None:
        updates["persona"] = args.persona
    if args.hire is not None:
        updates["hire"] = args.hire
    if args.brain is not None:
        updates["brain"] = args.brain
    if args.cap is not None:
        updates["cap"] = args.cap
    if not updates:
        print("seat edit: no fields to update", file=sys.stderr)
        return 1
    try:
        seat = seat_edit(args.name.strip(), updates)
    except RosterError as e:
        print(f"seat edit: {e}", file=sys.stderr)
        return 1
    print(f"updated seat {seat.name}")
    return 0


def cmd_seat_rm(args: argparse.Namespace) -> int:
    target = args.name.strip()
    owned_before = 0
    try:
        from xlii import appster_desk

        owned_before = appster_desk.count_seat_apps(target)
    except Exception:  # noqa: BLE001
        owned_before = 0
    try:
        seat = seat_rm(target)
    except RosterError as e:
        print(f"seat rm: {e}", file=sys.stderr)
        return 1
    extra = f"; withdrew {owned_before} appster app{'s' if owned_before != 1 else ''}" if owned_before else ""
    print(f"removed seat {seat.name} (tape kept — xlii forget is the tape verb{extra})")
    return 0


def cmd_seat_look(args: argparse.Namespace) -> int:
    """seat-look L4: the seat's image from a file (the drop page's writer)."""
    from xlii.seat_look import clear_look, look_owner, look_state, save_look_file

    owner = look_owner(args.name)
    if owner is None:
        print(f"seat look: no seat named {args.name.strip()!r} on the roster (throne or mojo names the house's own chat)",
              file=sys.stderr)
        return 1
    seat, label = owner                       # a roster seat, or the throne (speak-easy #79)
    if getattr(args, "clear", None):
        from xlii.seat_look import seat_look

        if seat_look(seat)[args.clear] is None:
            from xlii.repl_cmds.roster import _none_of_its_own

            print(_none_of_its_own(seat, args.clear))
            return 0
        ok, why = clear_look(seat, args.clear)
        print(f"cleared {label}'s {args.clear}" if ok else f"seat look: {why}", file=None if ok else sys.stderr)
        return 0 if ok else 1
    if not args.role:
        from xlii.repl_cmds.roster import _look_have

        st = look_state(seat)
        have = _look_have(st)
        print(f"{label}'s look: " + (" · ".join(have) if have else "no images yet") + f"  ({st['dir']})")
        return 0
    if not args.file:
        print("seat look: an image file is required with a role", file=sys.stderr)
        return 1
    name, why = save_look_file(seat, args.role, args.file)
    if why:
        print(f"seat look: {why}", file=sys.stderr)
        return 1
    print(f"set {label}'s {args.role} from {args.file} ({name})")
    if seat != label:
        print("the daemon wears it from its next start")
    return 0


def cmd_seat_lane(args: argparse.Namespace) -> int:
    """``xlii seat lane on|off <name> [--cap N]`` — the terminal twin of
    ``/seat lane`` (the same human-at-the-desk and typed-phrase gate on ``on``)."""
    from xlii.repl_cmds.roster import _seat_lane
    from xlii.ui import console

    rest = [args.action, args.name] + (["--cap", str(args.cap)] if args.cap is not None else [])
    _seat_lane(rest, {"console": console})
    from xlii.roster import load_roster

    seat = load_roster().seats.get(args.name)
    return 0 if seat is not None and bool(seat.lane) == (args.action == "on") else 1


def cmd_seat_lend(args: argparse.Namespace) -> int:
    """``xlii seat lend on|off <name>`` — the terminal twin of ``/seat lend``
    (the same human-at-the-desk and typed-phrase gate on ``on``)."""
    from xlii.repl_cmds.roster import _seat_lend
    from xlii.ui import console

    _seat_lend([args.action, args.name], {"console": console})
    from xlii.roster import load_roster

    seat = load_roster().seats.get(args.name)
    return 0 if seat is not None and bool(seat.lend) == (args.action == "on") else 1


def cmd_seat_restock(args: argparse.Namespace) -> int:
    """``xlii seat restock <name> [--apply] [--role keep|stock|both] [--replace]`` —
    the terminal twin of ``/seat restock`` (#58)."""
    from xlii.repl_cmds.roster import _seat_restock
    from xlii.seat_restock import diff_stock_seat
    from xlii.ui import console

    name = args.name.strip()
    rest: list[str] = [name]
    if getattr(args, "replace", False):
        rest.append("--replace")
    if getattr(args, "apply", False):
        rest.append("--apply")
    role = getattr(args, "role", None)
    if role:
        rest.extend(["--role", role])
    # --apply on a role that needs the owner's choice, with no --role and nobody
    # to ask: the restock is refused and nothing changes. That is not a success.
    refused = False
    if not getattr(args, "replace", False):
        before = diff_stock_seat(name)
        if before is not None and before.rename_collision:
            refused = True
        elif getattr(args, "apply", False) and not role:
            from xlii.console_prompt import can_prompt

            refused = bool(before is not None and before.installed and before.has_stock_updates
                           and before.needs_role_choice and not can_prompt(console))
    _seat_restock(rest, console, cmd_prefix="xlii seat restock")
    if getattr(args, "replace", False):
        from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

        key = name.lower()
        return 0 if (key in STOCK_SEATS or key in CORE_SEATS) else 1
    diff = diff_stock_seat(name)
    return 0 if (diff is not None and diff.installed and not diff.rename_collision and not refused) else 1


def cmd_seat_run(args: argparse.Namespace) -> int:
    from xlii.config import GlobalConfig
    from xlii.seat_run import SeatRunError, post_house_seat, run_seat_json

    task = " ".join(args.task or []).strip()
    shared_point = None
    shared_until = None
    if getattr(args, "shared_point_stdin", False):
        if task or not getattr(args, "json", False):
            print("seat run: --shared-point-stdin requires --json and stdin JSON only", file=sys.stderr)
            return 1
        import json
        import math

        try:
            doc = json.loads(sys.stdin.read())
            lat = float(doc["lat"])
            lon = float(doc["lon"])
            task = str(doc.get("task") or "").strip()
            raw_until = doc.get("until")
            shared_until = (
                float(raw_until)
                if raw_until is not None and not isinstance(raw_until, bool)
                and isinstance(raw_until, (int, float)) and math.isfinite(raw_until)
                else None
            )
            if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("invalid shared point")
            shared_point = (lat, lon)
        except Exception:
            print("seat run: invalid shared-point payload on stdin", file=sys.stderr)
            return 1
    elif getattr(args, "stdin", False):
        if task:
            print("seat run: give the task as words or on --stdin, not both", file=sys.stderr)
            return 1
        task = sys.stdin.read().strip()
    if not task:
        print("seat run: task is required", file=sys.stderr)
        return 1
    palette = str(getattr(args, "palette", "") or "")
    if palette:
        from xlii.seat_run import force_palette

        try:
            force_palette(palette)        # this process's one ticket offers exactly that palette
        except ValueError as e:
            print(f"seat run: {e}", file=sys.stderr)
            return 1
    cfg = GlobalConfig.load()
    session_project = None
    cwd = Path.cwd()
    if (cwd / ".xlii" / "project.json").is_file():
        session_project = cwd
    if getattr(args, "json", False):
        # one JSON line: what a durable job's seat step reads (durable jobs J5)
        import json

        out = run_seat_json(
            args.name.strip(),
            task,
            cfg,
            session_project=session_project,
            shared_point=shared_point,
            shared_until=shared_until,
        )
        print(json.dumps(out, ensure_ascii=True))   # one line, whatever the reply holds
        return 0 if out.get("status") == "done" else 1
    try:
        ticket, result = post_house_seat(args.name.strip(), task, cfg, session_project=session_project)
    except (RosterError, SeatRunError, ValueError) as e:
        print(f"seat run: {e}", file=sys.stderr)
        return 1
    status = getattr(result, "status", "done")
    print(f"assigned {args.name.strip()} → {ticket.id} ({status})")
    return 0 if status in ("done", "cancelled", "skipped") else 1


def cmd_seat_cap(args: argparse.Namespace) -> int:
    from xlii.brain_budget import set_seat_stop_caps
    from xlii.config import GlobalConfig
    from xlii.quentin_spend import format_cap_status

    cfg = GlobalConfig.load()
    name = args.name.strip().lower()
    day = getattr(args, "day", None)
    credits = getattr(args, "credits", None)
    off = bool(getattr(args, "off", False))
    if day is None and credits is None and not off:
        print(format_cap_status(cfg, seat=name))
        return 0
    try:
        set_seat_stop_caps(cfg, name, day_usd=day, credits_day=credits, stop=(False if off else True), save=True)
    except ValueError as e:
        print(f"seat cap: {e}", file=sys.stderr)
        return 1
    print(format_cap_status(cfg, seat=name))
    return 0


def register(sub) -> None:
    p_roster = sub.add_parser("roster", help="List house seats.")
    p_roster.set_defaults(func=cmd_roster_list)

    p_seat = sub.add_parser("seat", help="House seat CRUD.")
    seat_sub = p_seat.add_subparsers(dest="seat_action", required=True)

    p_add = seat_sub.add_parser("add", help="Add a seat.")
    p_add.add_argument("name")
    p_add.add_argument("--role", default="")
    p_add.add_argument("--persona", default="")
    p_add.add_argument("--hire", choices=["read", "write"], default="read")
    p_add.add_argument("--brain", default="pool")
    p_add.add_argument("--cap", choices=["worker", "operator"], default="worker")
    p_add.add_argument("--stock", action="store_true",
                       help="Install the stock seat of that name as shipped (biff, news, dj, …): persona and flags.")
    p_add.add_argument("--refresh", action="store_true",
                       help="With --stock: an installed stock seat back to the shipped set (loadout, charter, flags); your edits go with it.")
    p_add.set_defaults(func=cmd_seat_add)

    p_show = seat_sub.add_parser("show", help="Show one seat.")
    p_show.add_argument("name")
    p_show.set_defaults(func=cmd_seat_show)

    p_edit = seat_sub.add_parser("edit", help="Edit seat fields.")
    p_edit.add_argument("name")
    p_edit.add_argument("--role", default=None)
    p_edit.add_argument("--persona", default=None)
    p_edit.add_argument("--hire", choices=["read", "write"], default=None)
    p_edit.add_argument("--brain", default=None)
    p_edit.add_argument("--cap", choices=["worker", "operator"], default=None)
    p_edit.set_defaults(func=cmd_seat_edit)

    p_rm = seat_sub.add_parser("rm", help="Remove a seat from the roster.")
    p_rm.add_argument("name")
    p_rm.set_defaults(func=cmd_seat_rm)

    p_lend = seat_sub.add_parser("lend", help="Offer a read seat to the house's other machines (on asks for a typed phrase).")
    p_lend.add_argument("action", choices=["on", "off"])
    p_lend.add_argument("name")
    p_lend.set_defaults(func=cmd_seat_lend)

    p_lane = seat_sub.add_parser("lane", help="Let a seat answer your phone at its own address (on asks for a typed phrase).")
    p_lane.add_argument("action", choices=["on", "off"])
    p_lane.add_argument("name")
    p_lane.add_argument("--cap", type=float, default=None, help="Daily spend cap in dollars for the lane.")
    p_lane.set_defaults(func=cmd_seat_lane)

    p_look = seat_sub.add_parser("look", help="A seat's images: set icon, talk or lab from a file, show them, or clear one (seat-look L4); throne or mojo names the daemon's own photo.")
    p_look.add_argument("name")
    # default=None, never "": argparse checks a STRING default against choices, so the
    # bare form and --clear would fail in the parser before the handler ran
    p_look.add_argument("role", nargs="?", choices=["icon", "talk", "lab"], default=None)
    p_look.add_argument("file", nargs="?", default="")
    p_look.add_argument("--clear", choices=["icon", "talk", "lab"], default=None, help="Forget that image.")
    p_look.set_defaults(func=cmd_seat_look)

    p_qr = seat_sub.add_parser("qr", help="Show a seat's phone-contact QR (address + OMEMO key); no name = every seat with an address.")
    p_qr.add_argument("name", nargs="?", default="")
    p_qr.set_defaults(func=cmd_seat_qr)

    p_restock = seat_sub.add_parser(
        "restock",
        help="Show how a stock seat differs from stock, then apply keeping restock (keeps brain, lane, voice; --replace = full reset).",
    )
    p_restock.add_argument("name")
    p_restock.add_argument("--apply", "--yes", "-y", action="store_true",
                           help="Apply the keeping restock without prompting.")
    p_restock.add_argument("--role", choices=["keep", "stock", "both"], default=None,
                           help="When your role differs from stock: keep mine, take stock, or add stock's new paragraphs beside mine.")
    p_restock.add_argument("--replace", action="store_true",
                           help="Full-replace restock (overwrites persona, role, brain and voice with stock; an open phone lane stays open, a switch that is off stays off).")
    p_restock.set_defaults(func=cmd_seat_restock)

    p_cap = seat_sub.add_parser(
        "cap",
        help="Show or set quentin's stopping daily caps (dollars and Cannon Credits).",
    )
    p_cap.add_argument("name")
    p_cap.add_argument("--day", type=float, default=None, help="Daily dollar cap (0 clears it).")
    p_cap.add_argument("--credits", type=int, default=None, help="Daily Cannon Credits cap (0 clears it).")
    p_cap.add_argument("--off", action="store_true", help="Turn off hard stop for this seat.")
    p_cap.set_defaults(func=cmd_seat_cap)

    from xlii.seat_run import NARROW_PALETTES

    p_run = seat_sub.add_parser("run", help="Post a house ticket and run the named seat.")
    p_run.add_argument("name")
    p_run.add_argument("task", nargs="*")
    p_run.add_argument("--json", action="store_true",
                       help="Print one JSON line: status, ticket, the seat's reply, reason, failure class.")
    p_run.add_argument("--stdin", action="store_true", help="Read the task from stdin.")
    p_run.add_argument("--shared-point-stdin", action="store_true", help=argparse.SUPPRESS)
    p_run.add_argument("--palette", default="", choices=["", *NARROW_PALETTES],
                       help="Offer exactly this narrow palette (radio: request line; interlude: live-dj lookup).")
    p_run.set_defaults(func=cmd_seat_run)
