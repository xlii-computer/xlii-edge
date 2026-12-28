"""/roster and /seat — house seat CRUD (no runner in v1)."""

from __future__ import annotations

import os
import shlex
from typing import Any

from xlii.commands import REPLCommand, escape_markup, register_repl_command
from xlii.roster import (
    RosterError,
    format_roster_list,
    format_seat_show,
    is_dark,
    load_roster,
    seat_add,
    seat_edit,
    seat_rm,
    seat_show,
)




def _parse_flags(parts: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    i = 0
    while i < len(parts):
        item = parts[i]
        if item.startswith("--") and i + 1 < len(parts):
            out[item[2:].replace("-", "_")] = parts[i + 1]
            i += 2
        else:
            i += 1
    return out


def _split_line(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:
        return line.split()


def _roster_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    roster = load_roster()
    console.print(format_roster_list(roster))
    if is_dark() and roster.seats:
        console.print("[dim]house is DARK[/dim]")
    console.print("[dim]panel: roster://[/dim]")
    return True


def _seat_look(rest: list[str], console: Any, state: Any = None) -> bool:
    from xlii.seat_look import LOOK_ROLES, clear_look, look_owner, look_state, save_look_file

    if not rest:
        console.print("[red]seat look needs a seat name[/red]")
        return True
    owner = look_owner(rest[0])
    if owner is None:
        console.print(f"[red]no seat named {rest[0]!r} on the roster[/red] [dim](throne or mojo names the house's own chat)[/dim]")
        return True
    seat, label = owner                       # a roster seat, or the throne (speak-easy #79)
    if len(rest) >= 3 and rest[1] == "--clear":
        from xlii.seat_look import seat_look

        role = rest[2]
        if role in LOOK_ROLES and seat_look(seat)[role] is None:
            console.print(f"[dim]{_none_of_its_own(seat, role)}[/dim]")
            return True
        ok, why = clear_look(seat, role)
        console.print(f"[green]cleared[/green] {label}'s {role}" if ok else f"[red]{why}[/red]")
        return True
    if len(rest) == 1:
        st = look_state(seat)
        have = _look_have(st)
        console.print(f"{label}'s look: " + (" · ".join(have) if have else "no images yet") + f"  [dim]{st['dir']}[/dim]")
        return True
    if len(rest) < 3 or rest[1] not in LOOK_ROLES:
        console.print("[red]usage: /seat look <name> icon|talk|lab <image file>[/red]")
        return True
    role, path = rest[1], " ".join(rest[2:])
    if not os.path.isabs(os.path.expanduser(path)):
        # the owner's word, anchored where they stand: a relative name is the desk's
        # shell cwd (after a /cd), else the project root — never the process's cwd.
        # A seat's pictures land in the desk's .xlii/artifacts/ (2026-10-11: Iris's
        # dj-dial-tone.png was there and `/seat look dj icon dj-dial-tone.png` missed it)
        from xlii.save_copy import owner_file_bases

        tried = [os.path.join(str(b), path) for b in owner_file_bases(state)]
        found = next((t for t in tried if os.path.isfile(t)), None)
        if found is None and tried:
            console.print(f"[red]no such file: {path}[/red] [dim](looked in "
                          + ", ".join(os.path.dirname(t) for t in dict.fromkeys(tried)) + ")[/dim]")
            return True
        path = found or path
    name, why = save_look_file(seat, role, path)
    if why:
        console.print(f"[red]{why}[/red]")
        return True
    console.print(f"[green]set[/green] {label}'s {role} from {path} [dim]({name})[/dim]")
    if seat != label:
        console.print("[dim]the daemon wears it from its next start[/dim]")
    return True


def _look_have(st: dict) -> list[str]:
    """``role: file`` per image the seat has; an icon cut from the talk image
    (no file of its own) says so."""
    from xlii.seat_look import LOOK_ROLES

    return [f"{role}: {st[role]['file']}" if st[role]["file"] else f"{role}: cut from {st['talk']['file']}"
            for role in LOOK_ROLES if st[role]["file"] or st[role].get("derived")]


def _none_of_its_own(seat: str, role: str) -> str:
    """``--clear`` on a role the seat has no file for — an icon it wears cut
    from the talk image is named, so the owner knows what to clear."""
    from xlii.seat_look import seat_icon, seat_look

    if role == "icon" and seat_icon(seat)[1]:
        talk = seat_look(seat)["talk"]
        if talk is not None:
            return f"{seat} has no icon of its own — it wears one cut from {talk.name} (clear talk to drop it)"
    return f"{seat} has no {role}"


def _seat_address(name: str) -> str:
    try:
        from xlii.config import GlobalConfig
        from xlii.jid_house import seat_jid

        return seat_jid(GlobalConfig.load(), name)
    except Exception:  # noqa: BLE001 — no house, no address
        return ""


def _seat_jid(rest: list[str], console: Any) -> bool:
    """``/seat jid <name> [localpart]`` — the seat's own address on the house
    domain (proposals/seat-jids.md S0): minted on Prosody through the admin
    remote, else the command printed; the password goes to the vault."""
    if not rest:
        console.print("[red]seat jid needs a seat's name[/red] [dim](/seat jid <name> [localpart])[/dim]")
        return True
    from xlii.config import GlobalConfig
    from xlii.jid_house import JidError, add_account, seat_jid

    cfg = GlobalConfig.load()
    name = rest[0]
    have = seat_jid(cfg, name)
    if have and len(rest) == 1:
        console.print(f"{name}: {have}", markup=False)
        return True
    try:
        mint = add_account(cfg, rest[1] if len(rest) > 1 else name.lower(), role="seat", seat=name)
    except JidError as e:
        console.print(f"seat jid: {e}", markup=False, style="red")
        return True
    how = "registered" if mint.registered else "on the ledger — register it on the XMPP host once"
    console.print(f"{name}: {mint.jid} ({how})", markup=False)
    if not mint.registered:
        # the tape is kept: the password never goes on it
        from xlii.jid_house import register_command

        console.print("  " + register_command(mint.localpart, mint.domain, "PASSWORD")
                      + f"   (PASSWORD: `xlii jid show {mint.localpart} --reveal` in a terminal)", markup=False)
    if not mint.password_stored:
        console.print("the vault did not take the password — `xlii jid rm` it and mint again once the vault opens",
                      markup=False, style="yellow")
    return True


def _seat_lend(rest: list[str], ctx: dict[str, Any]) -> bool:
    """``/seat lend on|off <name>`` (house-team v2-B, seat-jids S3a): a lent
    seat is offered to the house's other bodies in the job room. On needs a
    human at the desk and the typed phrase ``lend <name>``; off needs neither.
    Only a read-hire worker seat can be lent (the roster refuses the rest)."""
    console = ctx["console"]
    if len(rest) < 2 or rest[0].lower() not in ("on", "off"):
        console.print("seat lend: /seat lend on|off <name>", markup=False)
        return True
    on, name = rest[0].lower() == "on", rest[1]
    from xlii.roster import RosterError, seat_edit

    if on:
        from xlii.human_gate import confirm_typed_phrase, is_foreground_console

        if not is_foreground_console(console):
            console.print("seat lend on needs a human at the desk", markup=False)
            return True
        phrase = f"lend {name}"
        if not confirm_typed_phrase(console, phrase, prompt=f"Lending {name} offers it to your other machines' "
                                                           f"job room. Type {phrase!r} to confirm"):
            console.print(f"{name} not lent (the phrase did not match)", markup=False)
            return True
    try:
        seat_edit(name, {"lend": on}, ceremony=True)
    except RosterError as e:
        console.print(f"seat lend: {e}", markup=False)
        return True
    console.print(f"{name} lent: offered in the job room while this machine is live" if on
                  else f"{name} no longer lent", markup=False)
    return True


def _seat_lane(rest: list[str], ctx: dict[str, Any]) -> bool:
    """``/seat lane on|off <name> [--cap N]`` (proposals/seat-lanes.md L0): an
    open lane lets the seat answer the owner's phone at its own address. On
    needs a human at the desk and the typed phrase ``lane <name>``; off needs
    neither. ``--cap`` is the lane's daily spend cap in dollars (spent from L2)."""
    console = ctx["console"]
    if len(rest) < 2 or rest[0].lower() not in ("on", "off"):
        console.print("seat lane: /seat lane on|off <name> [--cap N]", markup=False)
        return True
    on, name = rest[0].lower() == "on", rest[1]
    updates: dict[str, Any] = {"lane": on}
    if on:
        flags = _parse_flags(rest[2:])
        if "cap" in flags:
            updates["lane_cap_usd"] = flags["cap"]
        from xlii.human_gate import confirm_typed_phrase, is_foreground_console

        if not is_foreground_console(console):
            console.print("seat lane on needs a human at the desk", markup=False)
            return True
        phrase = f"lane {name}"
        if not confirm_typed_phrase(console, phrase, prompt=f"An open lane lets {name} answer your phone at its "
                                                           f"own address. Type {phrase!r} to confirm"):
            console.print(f"{name}'s lane stays closed (the phrase did not match)", markup=False)
            return True
    from xlii.roster import RosterError, seat_edit

    try:
        seat = seat_edit(name, updates, ceremony=True)
    except RosterError as e:
        console.print(f"seat lane: {e}", markup=False)
        return True
    if on:
        cap = f", cap ${seat.lane_cap_usd:g}/day" if seat.lane_cap_usd else ""
        console.print(f"{name}'s lane is open: it answers your phone at its own address{cap}", markup=False)
    else:
        console.print(f"{name}'s lane is closed", markup=False)
    return True


def _seat_bench(rest: list[str], console: Any) -> bool:
    """``/seat bench <name> [off]`` — the seat's address shows unavailable
    (seat-jids S1); the house keeps working. Not a second DARK."""
    if not rest:
        console.print("[red]seat bench needs a seat's name[/red] [dim](/seat bench <name> [off])[/dim]")
        return True
    from xlii.config import GlobalConfig
    from xlii.jid_house import set_bench

    on = not (len(rest) > 1 and rest[1].lower() in ("off", "no", "false"))
    jid = set_bench(GlobalConfig.load(), rest[0], on)
    if not jid:
        console.print(f"{rest[0]} has no address — `/seat jid {rest[0]}` gives it one", markup=False)
    elif on:
        console.print(f"{rest[0]} benched: {jid} shows unavailable until `/seat bench {rest[0]} off`", markup=False)
    else:
        console.print(f"{rest[0]} back: {jid} shows free or busy again", markup=False)
    return True


def _state_cfg(state: Any) -> Any:
    """The sitting's live config (so a change shows at once), else config.json."""
    cfg = getattr(state, "cfg", None) if state is not None else None
    if cfg is None:
        from xlii.config import GlobalConfig

        cfg = GlobalConfig.load()
    return cfg


def _seat_router(name: str, flags: dict[str, str], console: Any, state: Any) -> bool:
    """``/seat edit <conductor> --router on|off`` and the ``--router-…``
    settings. False when refused (the reason is printed). A seat the router is
    already on for always takes the flags — so a seat since removed, or no
    longer a conductor, can still be switched off; switching on checks the
    conductor again (plan_change)."""
    from rich.markup import escape

    from xlii.coding_router import RouterConfigError, apply_flags, conductor_refusal, load_config

    cfg = _state_cfg(state)
    if name not in load_config(cfg).seats:
        why = conductor_refusal(name)
        if why:
            console.print(f"[red]{escape(why)}[/red]")
            return False
    try:
        _rc, notes = apply_flags(cfg, name, flags)
    except RouterConfigError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return False
    console.print(f"[green]updated[/green] {name}'s coding router")
    for note in notes:
        console.print(f"[dim]  {escape(note)}[/dim]")
    return True


def _router_drop(name: str, state: Any, console: Any) -> None:
    """A removed seat leaves the coding router's seats (proposals/coding-router.md
    decision 1: the router is a mode of a conductor seat); nothing is written
    when the router was not on for it."""
    try:
        from xlii.coding_router import apply_change, load_config

        cfg = _state_cfg(state)
        if name in load_config(cfg).seats:
            apply_change(cfg, {"seat": name, "on": False})
            console.print(f"[dim]  the coding router is off for {name}[/dim]")
    except Exception:  # noqa: BLE001 — the seat is gone either way; /seat edit --router off is the door
        pass


def _router_show(name: str, state: Any) -> list[str]:
    """The coding router's lines under ``/seat show`` of a conductor seat."""
    try:
        from xlii.coding_router import show_lines

        return show_lines(_state_cfg(state), name)
    except Exception:  # noqa: BLE001 — a status that can't be read is left off the card
        return []


def _parse_restock_args(rest: list[str]) -> tuple[str, bool, str, bool, str]:
    """Parse ``/seat restock <name> [--apply|-y|--yes] [--role keep|stock|both] [--replace]``.

    Returns ``(name, apply, role_choice, replace, error)``.
    """
    if not rest:
        return "", False, "auto", False, ""
    name = rest[0]
    apply = False
    replace = False
    role_choice = "auto"
    i = 1
    while i < len(rest):
        tok = rest[i]
        if tok in ("--apply", "--yes", "-y"):
            apply = True
            i += 1
        elif tok == "--replace":
            replace = True
            i += 1
        elif tok == "--role":
            if i + 1 >= len(rest):
                return name, apply, role_choice, replace, "--role needs keep, stock, or both"
            role_choice = rest[i + 1].strip().lower()
            if role_choice not in ("keep", "stock", "both"):
                return name, apply, role_choice, replace, f"unknown --role {rest[i + 1]!r} — use keep, stock, or both"
            i += 2
        elif tok.startswith("--role="):
            role_choice = tok.split("=", 1)[1].strip().lower()
            if role_choice not in ("keep", "stock", "both"):
                return name, apply, role_choice, replace, f"unknown --role {role_choice!r} — use keep, stock, or both"
            i += 1
        else:
            return name, apply, role_choice, replace, f"unknown option {tok!r}"
    return name, apply, role_choice, replace, ""


def _prompt_role_choice(console: Any, name: str) -> str:
    """Ask the foreground owner how to handle an edited role. Returns
    ``'keep'``, ``'stock'``, ``'both'``, or ``''`` on cancel."""
    from xlii.console_prompt import request_line

    ans = request_line(
        console,
        f"Apply restock to {name}? Role: [k]eep mine / [s]tock / [b]oth / [n]o (cancel)",
    )
    word = (ans or "").strip().lower()
    if word in ("k", "keep"):
        return "keep"
    if word in ("s", "stock"):
        return "stock"
    if word in ("b", "both"):
        return "both"
    return ""


def _seat_restock(rest: list[str], console: Any, *, cmd_prefix: str = "/seat restock") -> bool:
    """Keeping seat restock (#58): show diff first, keep owner choices (brain,
    phone lane, voice), add missing stock cards, never turn a lane off.
    ``--replace`` keeps the old full-replace behavior."""
    if not rest:
        console.print(
            "[red]seat restock needs a stock seat's name (iris, biff, dj, …)[/red] "
            "[dim](every missing stock card, for every seat: xlii plugin --install-stock)[/dim]"
        )
        return True
    name, apply, role_choice, replace, err = _parse_restock_args(rest)
    if err:
        console.print(f"[red]seat restock: {err}[/red]")
        return True

    if replace:
        from xlii.stock_seats import install_stock_seat

        done, note = install_stock_seat(name, refresh=True)
        console.print(
            f"[green]restocked[/green] {name} (full replace): {note}" if done else f"[red]{note}[/red]"
        )
        return True

    from xlii.console_prompt import can_prompt, request_line
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat, format_restock_diff
    from xlii.stock_seats import stock_seat_names

    diff = diff_stock_seat(name)
    if diff is None:
        known = ", ".join(stock_seat_names())
        console.print(f"[red]no stock agent {name!r} — stock: {known}[/red]")
        return True
    if not diff.installed:
        console.print(
            f"[red]seat {diff.name!r} is not installed[/red] "
            f"[dim](add it with: xlii seat add {diff.name} --stock)[/dim]"
        )
        return True
    if diff.rename_collision:
        console.print(format_restock_diff(diff), markup=False)
        console.print("[red]restock blocked — reconcile both seats before migrating (no changes made).[/red]")
        return True

    # Show first whenever previewing or when an edited role still needs a choice.
    if not apply or (diff.needs_role_choice and role_choice == "auto"):
        console.print(format_restock_diff(diff), markup=False)

    if not diff.has_stock_updates:
        console.print(f"[dim]{diff.name} is already up to date with stock (nothing to change).[/dim]")
        return True

    cmd_target = diff.renamed_from or diff.name
    chosen_role = role_choice
    if not apply:
        if can_prompt(console):
            if diff.needs_role_choice and chosen_role == "auto":
                chosen_role = _prompt_role_choice(console, diff.name)
                if not chosen_role:
                    console.print("[dim]restock cancelled — no changes made.[/dim]")
                    return True
            else:
                ans = request_line(console, f"Apply restock to {diff.name}? [y/N]")
                if (ans or "").strip().lower() not in ("y", "yes"):
                    console.print("[dim]restock cancelled — no changes made.[/dim]")
                    return True
        else:
            role_hint = " --role keep|stock|both" if diff.needs_role_choice else ""
            replace_hint = "" if diff.renamed_from else f"  (full replace: {cmd_prefix} {diff.name} --replace)"
            console.print(
                f"[dim]no changes made. Apply with: {cmd_prefix} {cmd_target} --apply{role_hint}{replace_hint}[/dim]"
            )
            return True
    elif diff.needs_role_choice and chosen_role == "auto":
        if can_prompt(console):
            chosen_role = _prompt_role_choice(console, diff.name)
            if not chosen_role:
                console.print("[dim]restock cancelled — no changes made.[/dim]")
                return True
        else:
            console.print(
                f"[yellow]{diff.name}'s role differs from stock — pass --role keep, --role stock, "
                "or --role both (no changes made).[/yellow]"
            )
            return True

    done, note = apply_keeping_restock(cmd_target, role_choice=chosen_role)
    label = f"{diff.renamed_from} -> {diff.name}" if diff.renamed_from else diff.name
    console.print(f"[green]restocked[/green] {label}: {note}" if done else f"[red]{note}[/red]")
    return True


def _seat_cap(rest: list[str], console: Any, state: Any = None) -> bool:
    """``/seat cap quentin [day=<usd>] [credits=<n>] [off]`` — show or set
    quentin's stopping daily caps (dollars and Cannon Credits; speak-easy #65)."""
    from xlii.brain_budget import STOP_SEATS, set_seat_stop_caps
    from xlii.quentin_spend import format_cap_status

    if not rest:
        console.print(
            "usage: /seat cap quentin [day=<usd>] [credits=<n>] [off]",
            markup=False,
        )
        return True
    name = rest[0].strip().lower()
    if name not in STOP_SEATS:
        allowed = ", ".join(sorted(STOP_SEATS))
        console.print(f"seat cap: stopping daily caps are only on {allowed} (got {name!r})", markup=False)
        return True
    cfg = _state_cfg(state)
    args = rest[1:]
    if not args:
        console.print(format_cap_status(cfg, seat=name), markup=False)
        return True
    day_usd = None
    credits_day = None
    stop_flag = None
    for tok in args:
        low = tok.lower()
        if low in ("off", "--off"):
            stop_flag = False
        elif low in ("on", "--on"):
            stop_flag = True
        elif low.startswith("day="):
            try:
                day_usd = float(tok.split("=", 1)[1])
            except ValueError:
                console.print(f"seat cap: bad day value {tok!r} (use a USD number, e.g. day=3.0)", markup=False)
                return True
        elif low.startswith(("credits=", "credits_day=")):
            try:
                credits_day = int(tok.split("=", 1)[1])
            except ValueError:
                console.print(f"seat cap: bad credits value {tok!r} (use a whole number, e.g. credits=500)", markup=False)
                return True
        else:
            console.print(
                f"seat cap: unknown option {tok!r} — use day=<usd>, credits=<n>, or off",
                markup=False,
            )
            return True
    try:
        set_seat_stop_caps(cfg, name, day_usd=day_usd, credits_day=credits_day, stop=stop_flag, save=True)
    except ValueError as e:
        console.print(f"seat cap: {e}", markup=False)
        return True
    console.print(format_cap_status(cfg, seat=name), markup=False)
    return True


def _seat_handler(line: str, ctx: dict[str, Any]) -> bool:
    console = ctx["console"]
    parts = _split_line(line)
    if len(parts) < 2:
        console.print(
            "[dim]usage:[/dim] /seat add <name> [--role R --persona P --hire read|write "
            "--brain pool|home|gig:name --cap worker|operator]\n"
            "[dim]       /seat show|edit|rm <name>[/dim]\n"
            "[dim]       /seat edit <conductor> --router on|off [--router-mode availability|auto|fine-tune "
            "--router-lanes a,b --router-prefer kind=a,b --router-cap 3.00|off --router-ask on|off "
            "--router-clear <lane>|all]  (the coding router)[/dim]\n"
            "[dim]       /seat jid <name> [localpart]   (the seat's own address on the house)[/dim]\n"
            "[dim]       /seat bench <name> [off]   (its address shows unavailable; the house keeps working)[/dim]\n"
            "[dim]       /seat lend on|off <name>   (offer a read seat to your other machines' job room)[/dim]\n"
            "[dim]       /seat lane on|off <name> [--cap N]   (the seat answers your phone at its own address)[/dim]\n"
            "[dim]       /seat run <name> <task>[/dim]\n"
            "[dim]       /seat rerun <ticket> [--harness] [--at <project folder>]   (a finished ticket's task again; "
            "--harness asks you to approve an unwatched harness for it)[/dim]\n"
            "[dim]       /seat overlay <name> [--text brief|warm|dry|formal] [--off]  (voice preset)[/dim]\n"
            "[dim]       /seat look <name> [icon|talk|lab <image file> | --clear icon|talk|lab]  (seat-look L4)[/dim]\n"
            "[dim]       /seat restock <name> [--apply] [--role keep|stock|both] [--replace]   (preview diff first; keeps brain, lane, voice; adds missing stock cards; --replace = full reset)[/dim]\n"
            "[dim]       /seat cap quentin [day=<usd>] [credits=<n>] [off]   (show or set quentin's stopping daily caps)[/dim]"
        )
        return True
    sub = parts[1].lower()
    rest = parts[2:]

    if sub == "cap":
        return _seat_cap(rest, console, ctx.get("state"))

    if sub == "look":
        # seat-look L4: the seat's image from a file the owner already has — the
        # same writer as the drop page; a proposal row (Iris's propose_look) runs
        # this exact line on approve, so the owner's word sets the look
        return _seat_look(rest, console, ctx.get("state"))

    if sub == "restock":
        return _seat_restock(rest, console)

    if sub == "add":
        if not rest:
            console.print("[red]seat add needs a name[/red]")
            return True
        name = rest[0]
        flags = _parse_flags(rest[1:])
        try:
            seat = seat_add(
                name,
                role=flags.get("role", ""),
                persona=flags.get("persona", ""),
                hire=flags.get("hire", "read"),
                brain=flags.get("brain", "pool"),
                cap=flags.get("cap", "worker"),
            )
        except (RosterError, ValueError, FileExistsError) as e:
            console.print(f"[red]{e}[/red]")
            return True
        console.print(f"[green]added[/green] seat {seat.name}")
        return True

    if sub in ("show", "info"):
        if not rest:
            console.print("[red]seat show needs a name[/red]")
            return True
        try:
            seat = seat_show(rest[0])
        except RosterError as e:
            console.print(f"[red]{e}[/red]")
            return True
        console.print(format_seat_show(seat))
        if seat.conductor:
            for row in _router_show(seat.name, ctx.get("state")):
                console.print(row, markup=False)
        jid = _seat_address(seat.name)
        if jid:
            console.print(f"jid: {jid}", markup=False)
        return True

    if sub == "jid":
        return _seat_jid(rest, console)

    if sub == "bench":
        return _seat_bench(rest, console)

    if sub == "edit":
        if len(rest) < 2:
            console.print("[red]seat edit needs <name> and --field value[/red]")
            return True
        name = rest[0]
        flags = _parse_flags(rest[1:])
        if not flags:
            console.print("[red]seat edit needs at least one --field value[/red]")
            return True
        router = {k: v for k, v in flags.items() if k == "router" or k.startswith("router_")}
        if router:
            # the coding router's switch and settings (proposals/coding-router.md):
            # config.json's coding_router section, a conductor seat's only
            if not _seat_router(name, router, console, ctx.get("state")):
                return True
            flags = {k: v for k, v in flags.items() if k not in router}
            if not flags:
                return True
        try:
            seat = seat_edit(name, flags)
        except RosterError as e:
            console.print(f"[red]{e}[/red]")
            return True
        console.print(f"[green]updated[/green] seat {seat.name}")
        return True

    if sub == "overlay":
        # panel-hub H4: attach a seat's VOICE to code mode (or detach it).
        # Binding lives in cfg.mode_seats["code"]; the voice is seat.overlay
        # (≤ OVERLAY_MAX_CHARS, enforced at save). Hire / cap / palette untouched.
        from xlii.code_overlay import VOICE_PRESETS, bind_resident, code_overlay_seat

        if not rest:
            console.print("[red]seat overlay needs <name>[/red]")
            return True
        name = rest[0]
        flags = _parse_flags(rest[1:])
        want_off = "--off" in rest[1:]
        state = ctx.get("state")
        cfg = getattr(state, "cfg", None) if state is not None else None
        if cfg is None:
            console.print("[red]no config on this session — cannot bind an overlay[/red]")
            return True
        if want_off:
            if code_overlay_seat(cfg) == name:
                bind_resident(cfg, "code", "")
                console.print(f"[green]detached[/green] {name} — code mode is nameless again")
            else:
                console.print(f"[dim]{name} is not the code overlay[/dim]")
            return True
        try:
            seat = seat_show(name)
        except RosterError as e:
            console.print(f"[red]{e}[/red]")
            return True
        if "text" in flags:
            try:
                seat = seat_edit(name, {"overlay": flags["text"]})
            except RosterError as e:
                console.print(f"[red]{e}[/red]")
                return True
        if not seat.overlay:
            console.print(
                f"[yellow]{name} has no voice yet[/yellow] — choose a preset "
                f"({', '.join(VOICE_PRESETS)}): /seat overlay {name} --text warm"
            )
            return True
        if code_overlay_seat(cfg) == name and "text" not in flags:
            bind_resident(cfg, "code", "")
            console.print(f"[green]detached[/green] {name} — code mode is nameless again")
            return True
        bind_resident(cfg, "code", name)
        console.print(
            f"[green]attached[/green] {name} as the code overlay — voice only; the rail wins. "
            f"[dim]/seat overlay {name} --off to detach[/dim]"
        )
        return True

    if sub in ("rm", "remove", "del"):
        if not rest:
            console.print("[red]seat rm needs a name[/red]")
            return True
        owned_before = 0
        try:
            from xlii import appster_desk

            owned_before = appster_desk.count_seat_apps(rest[0])
        except Exception:  # noqa: BLE001
            owned_before = 0
        try:
            seat = seat_rm(rest[0])
        except RosterError as e:
            console.print(f"[red]{e}[/red]")
            return True
        from xlii.code_overlay import bind_resident

        cfg = getattr(ctx.get("state"), "cfg", None)
        bindings = getattr(cfg, "mode_seats", None)
        if isinstance(bindings, dict):
            for mode, resident in list(bindings.items()):
                if resident == seat.name:
                    bind_resident(cfg, mode, "")
        extra = f"; withdrew {owned_before} appster app{'s' if owned_before != 1 else ''}" if owned_before else ""
        console.print(
            f"[green]removed[/green] seat {seat.name} "
            f"[dim](tape kept — /forget is the tape verb{extra})[/dim]"
        )
        _router_drop(seat.name, ctx.get("state"), console)
        jid = _seat_address(seat.name)
        if jid:
            console.print(f"its address {jid} is still on the house — `xlii jid rm {jid}` removes it", markup=False)
        return True

    if sub == "lend":
        return _seat_lend(rest, ctx)

    if sub == "lane":
        return _seat_lane(rest, ctx)

    if sub == "rerun":
        return _seat_rerun(line, ctx)

    if sub == "run":
        if len(rest) < 2:
            console.print("[red]seat run needs <name> <task>[/red]")
            return True
        name = rest[0]
        task = " ".join(rest[1:]).strip()
        try:
            from xlii.config import GlobalConfig
            from xlii.jobs import get_registry
            from xlii.seat_run import post_house_seat

            cfg = getattr(ctx.get("state"), "cfg", None) or GlobalConfig.load()
            state = ctx.get("state")
            registry = get_registry(state) if state is not None else None
            session_project = getattr(getattr(state, "project", None), "project_root", None)
            agent = getattr(state, "agent", None)
            ticket, dispatched = post_house_seat(
                name, task, cfg,
                registry=registry,
                session_project=session_project,
                pool=getattr(state, "pool", None),
                xai_clients=getattr(agent, "xai_clients", None) if agent is not None else None,
            )
        except Exception as e:
            console.print(f"[red]{escape_markup(e)}[/red]")
            return True
        if registry is not None:
            console.print(f"[green]assigned[/green] {name} → {ticket.id} (open)  jobs {dispatched}")
        else:
            result = dispatched
            console.print(
                f"[green]assigned[/green] {name} → {ticket.id} ({getattr(result, 'status', 'done')})"
            )
        return True

    if sub == "cap":
        console.print("[red]/seat cap is human_only[/red]")
        return True

    console.print(f"[yellow]unknown /seat subcommand: {escape_markup(sub)}[/yellow]")
    return True


def _seat_rerun(line: str, ctx: dict[str, Any]) -> bool:
    """``/seat rerun <ticket> [--harness] [--at <project folder>]`` — post a
    finished house ticket's task again for the same seat. With ``--harness``
    the owner is asked, on this line of their own, to approve an unwatched
    harness for the new ticket (proposals/harness-grants.md G0b): the row a
    refused build leaves on the tape runs exactly this line. ``--at`` names
    the project folder the ticket works in; without it, the desk that is open."""
    from pathlib import Path

    from rich.markup import escape

    from xlii.harness_grants import OPEN_PROJECT, NotGranted, ask_and_mint, parse_request, parse_rerun

    console = ctx["console"]
    tid, harness, folder = parse_rerun(line)
    if not tid:
        console.print(f"[red]{escape(folder)}[/red] [dim]usage: /seat rerun <ticket> [--harness] "
                      "[--at <project folder>][/dim]")
        return True
    try:
        from xlii.config import GlobalConfig
        from xlii.farm import KIND_HOUSE, job_board_root
        from xlii.job_board import JobBoard
        from xlii.jobs import get_registry
        from xlii.seat_run import post_house_seat, seat_work_folder

        state = ctx.get("state")
        cfg = getattr(state, "cfg", None) or GlobalConfig.load()
        found = JobBoard(job_board_root(cfg)).get(tid)
        if found is None:
            console.print(f"[red]no ticket {escape(tid)}[/red] [dim](/jobs lists them)[/dim]")
            return True
        lane, old, _result = found
        if lane in ("open", "claimed"):
            console.print(f"[yellow]{escape(tid)} is still running — rerun it once it lands[/yellow]")
            return True
        seat = str(getattr(old, "assignee", "") or "")
        if old.kind != KIND_HOUSE or not seat:
            console.print(f"[red]{escape(tid)} is not a house seat's ticket[/red]")
            return True
        rec = load_roster().seats.get(seat)
        if rec is None:
            console.print(f"[red]{escape(seat)} is not on this machine's roster[/red]")
            return True
        registry = get_registry(state) if state is not None else None
        session_project = (Path(folder).expanduser() if folder
                           else getattr(getattr(state, "project", None), "project_root", None))
        before_post = None
        held: list = []
        if harness:
            from xlii.tools import no_owner_line, owner_absent

            absent = owner_absent()
            if absent:
                console.print(f"[red]no harness grant: a grant is the owner's yes, and "
                              f"{escape(no_owner_line(absent))} — nothing was posted[/red]")
                return True
            work = seat_work_folder(rec, cfg, session_project=session_project)
            if work is None:
                where = escape(str(session_project)) if session_project else "this desk"
                console.print(f"[red]no harness grant: {where} is not a project folder {escape(seat)}'s ticket "
                              f"would work in — {escape(OPEN_PROJECT)}; nothing was posted[/red]")
                return True
            req, why = parse_request(seat, work, old.task)
            if req is None:
                console.print(f"[red]no harness grant: {escape(why)} — nothing was posted[/red]")
                return True

            def before_post(ticket: Any) -> None:
                held.append(ask_and_mint(req, ticket.id))

        agent = getattr(state, "agent", None)
        try:
            ticket, dispatched = post_house_seat(
                seat, old.task, cfg,
                registry=registry,
                session_project=session_project,
                context=str(getattr(old, "context", "") or ""),
                pool=getattr(state, "pool", None),
                xai_clients=getattr(agent, "xai_clients", None) if agent is not None else None,
                before_post=before_post,
            )
        except NotGranted as e:
            console.print(f"[yellow]no harness grant: {escape(str(e))} and nothing was posted[/yellow]")
            return True
    except Exception as e:  # noqa: BLE001 — said, never raised into the REPL
        console.print(f"[red]{escape(str(e))}[/red]")
        return True
    grant = f" with your harness grant {held[0].id} (unwatched, starting in {held[0].folder})" if held else ""
    state_word = "open" if registry is not None else str(getattr(dispatched, "status", "done"))
    console.print(f"[green]assigned[/green] {escape(seat)} → {ticket.id} ({state_word}){escape(grant)}")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="roster",
            handler=_roster_handler,
            description="List house seats (empty roster = no-op).",
            usage="/roster",
            category="general",
            repls=["code", "chat"],
        )
    )
    register_repl_command(
        REPLCommand(
            name="seat",
            handler=_seat_handler,
            description="Add, show, edit, or remove a house seat; set its look (icon, talk, lab images).",
            usage="/seat add|show|edit|rm|run|rerun|overlay|look|restock|cap|jid|bench|lend <name> [flags]",
            category="general",
            repls=["code", "chat"],
        )
    )
