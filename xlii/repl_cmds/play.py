"""``/play`` — play an instrument, one step or a whole plan (instruments P2,
2026-10-02).

``/play gimp auto-levels ; crop-selection ; export path=~/Pictures/out.jpg``
runs the steps in order against the instrument card's own transport and stops
at the first that fails, saying which. It is the line a seat PROPOSES (Iris's
``propose_play``) and the owner's approve runs — typing or approving it is the
consent, so there is no second y/N. Only instrument-style cards; the card need
not be subscribed in this project (the seat carries it in its loadout).
"""

from __future__ import annotations

from typing import Any

from xlii.commands import REPLCommand, register_repl_command


def _play_handler(line: str, ctx: "dict[str, Any]") -> bool:
    from rich.markup import escape

    from xlii.ui import console as _default_console

    console = ctx.get("console") or _default_console
    rest = line.split(maxsplit=1)[1] if len(line.split(maxsplit=1)) > 1 else ""
    from xlii.instrument_run import parse_play_line

    try:
        instrument, steps = parse_play_line(rest)
    except ValueError as e:
        console.print(f"[dim]{escape(str(e))}[/dim]")
        return True
    from xlii.plugin import Plugin

    p = Plugin(id=instrument)
    manifest = p.manifest() if p.exists() else None
    if manifest is None or not manifest.is_instrument:
        console.print(f"[red]{escape(instrument)} is not an instrument card[/red]")
        return True
    for action_id, _params in steps:
        if manifest.get_action(action_id) is None:
            console.print(f"[red]{escape(instrument)} has no action {escape(action_id)!s}[/red] — "
                          f"[dim]{escape(', '.join(manifest.action_ids))}[/dim]")
            return True
    from xlii.instrument_run import single_plan_refusal

    alone = single_plan_refusal(instrument, manifest, steps)
    if alone:
        console.print(f"[red]{escape(alone)}[/red] — nothing ran")
        return True
    from xlii.instrument_run import format_play_line
    from xlii.instruments import instrument_desk_root
    from xlii.plugin_call import invoke_action

    state = ctx.get("state")
    # the room the owner plays this line in: /chat <seat> (the face's strip
    # too) stamps it on the session (seat_room.mark_session), not the agent
    active_seat = str(
        ctx.get("seat")
        or getattr(state, "active_seat", "")
        or getattr(getattr(getattr(state, "agent", None), "session", None), "seat_name", "")
        or ""
    ).strip().lower()
    desk = instrument_desk_root(ctx.get("project"))
    raw = p.read_raw()
    # A card's auth_env_vars reach its program from the vault here too, as they
    # do through plugin_call: an approved /play line is the same call.
    try:
        from xlii.vault import env_for_plugins

        env = env_for_plugins([p]) or None
    except Exception:  # noqa: BLE001 — no vault: run without the secret
        env = None
    total = len(steps)
    for i, (action_id, params) in enumerate(steps, 1):
        action = manifest.get_action(action_id)
        is_plan_step = bool(action is not None and manifest.needs_plan(action))
        step_line = format_play_line(instrument, [(action_id, params)]) if is_plan_step else ""
        for_quentin, q_film = (False, "")
        if is_plan_step:
            from xlii.quentin_spend import play_counts_for_quentin

            for_quentin, q_film = play_counts_for_quentin(active_seat, step_line, params)
        if for_quentin:
            from xlii.config import GlobalConfig
            from xlii.quentin_spend import CapRefusal, check_line_cap

            cfg = getattr(state, "cfg", None) if state is not None else None
            try:
                check_line_cap(cfg or GlobalConfig.load(), step_line, seat="quentin")
            except CapRefusal as e:
                console.print(f"[red]{escape(str(e))}[/red]")
                return True
        try:
            # the owner's own line (typed, or a proposal approved on the face — it
            # arrives here as this line): the one door that plays a plan action
            result = invoke_action(instrument, raw, action_id, params, desk=desk, seat="owner", env=env,
                                   owner_approved=True)
        except ValueError as e:
            console.print(f"[red]{i}/{total} {escape(action_id)}: {escape(str(e))}[/red]")
            return True
        body = (result.body or "").strip()
        if result.error and not body:
            console.print(f"[red]{i}/{total} {escape(action_id)}: {escape(result.error)}[/red]")
            if i < total:
                console.print(f"[dim]stopped — {total - i} step(s) not run[/dim]")
            return True
        if for_quentin and not result.error:
            from xlii.quentin_spend import record_play_spend

            record_play_spend(step_line, film=str(ctx.get("film") or q_film), seat="quentin", step="play")
        shown = body if len(body) <= PLAY_SHOWN else body[:PLAY_SHOWN] + "…"
        console.print(f"[green]{i}/{total}[/green] {escape(action_id)}" + (f" — {escape(shown)}" if shown else ""))
    return True


# What a step's answer may show on the tape. 300 cut a ten-line credit ledger
# mid-entry (2026-10-11); a long body still ends in "…".
PLAY_SHOWN = 2000


def register() -> None:
    register_repl_command(REPLCommand(
        name="play",
        handler=_play_handler,
        description="Play an instrument — one step or a plan of steps in order (stops at the first failure)",
        usage="/play <instrument> <action> [k=v …] ; <action> [k=v …] …",
        category="knowledge",
    ))
