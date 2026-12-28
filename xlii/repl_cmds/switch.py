"""Live `/code` <-> `/chat` in-session profile switch (RP2, detach in RP7).

Swaps the ACTIVE Profile on the live agent+state IN PLACE — same process, same
Agent — rather than relaunching. This is the `/tui` in-place pattern
(repl_cmds/code.py), NOT the old `/persona` `pending_persona_switch` restart.

**Detachment (RP7).** A switch does NOT carry the conversation across surfaces.
Each surface owns its own context: entering one parks the leaving surface's
conversation and restores (or freshly seeds, from that surface's OWN turn store)
the target's. This is the whole design — a chat persona must stay *oblivious* to
the code (and to other personas): the only way code content reaches a chat, or a
chat idea reaches code, is the deliberate one-way `/recall <persona>:<mark>`
(RP6). Carrying the live history was the RP2 footgun that let the codebase bleed
into chat.

What a switch mutates (see `_live_switch`): the agent's project + base system
prompt + per-surface conversation, the live `state.profile`/`persona`/
`command_scope`, the memory TurnStore, the loadout, the **project journal**
(rebuilt so per-project ``code_auto`` takes effect — was missing and left the
old scratch journal dead after ``/project switch``), scratch/no_sync flags when
leaving scratch into a real code project, and it clears mode-incompatible state
(rail/plan) on entering a surface that lacks those affordances.

Scope notes:
- Swapping `agent.project` IS intended: a chat persona is a real project-backed
  surface (its own Collection/turns). The first post-swap turn is a prompt-cache
  miss (new conversation_id) — expected.
- Attachments follow the target project's session.json (reloaded on switch, RP5);
  the conversation follows the per-surface stash below.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.commands import REPLCommand, register_repl_command


def _stash_displaced(state) -> None:
    """Remember the Profile we're leaving, keyed by its mode, so the reverse
    command can restore it. CLI args that resolved the code project are consumed
    at launch — nothing else remembers the prior surface."""
    prior = getattr(state, "profile", None)
    if prior is None:
        return
    if getattr(state, "_profile_stash", None) is None:
        state._profile_stash = {}
    state._profile_stash[prior.mode] = prior


_HOME_BRAIN_UNSET = object()


def _model_seat_refusal(name: str, agent) -> str:
    """Why *name*'s room cannot open in this session, '' when it can: the seat
    names a ``model:`` brain and the session's pool has no xAI chat client."""
    from xlii.roster import seat_named_model

    from xlii.config import GlobalConfig

    try:
        cfg = GlobalConfig.load()
    except Exception:  # noqa: BLE001 — no config: the seat's pin stands as written
        cfg = None
    spec = seat_named_model(name, cfg=cfg)
    if not spec:
        return ""
    try:
        primary = agent.pool.primary() if agent is not None else None
    except Exception:  # noqa: BLE001 — an unreadable pool is no xAI client
        primary = None
    if getattr(primary, "chat", None) is not None:
        return ""
    return (f"names {spec}, and this session has no xAI chat client "
            f"(home.workers is home, or keys[] is empty) — run it as a job (`xlii seat run {name} …`), "
            "or give the seat another brain")


def _apply_seat_brain(state, agent, persona) -> None:
    from xlii.chat_backend import GigError
    from xlii.roster import seat_brain_backend

    home = getattr(state, "_home_chat_backend", _HOME_BRAIN_UNSET)
    if home is _HOME_BRAIN_UNSET:
        home = getattr(agent, "chat_backend", None)
        state._home_chat_backend = home
    backend = None
    cfg = getattr(state, "cfg", None)
    if persona is not None:
        try:
            backend = seat_brain_backend(getattr(persona, "name", ""), cfg)
        except GigError:
            backend = None   # switch_to_persona refuses before this; a stale key stays home
    agent.chat_backend = backend if backend is not None else home
    if persona is not None and backend is None:
        from xlii.roster import seat_named_model

        if seat_named_model(getattr(persona, "name", ""), cfg=cfg):
            # a seat that names an xAI model speaks on the xAI plane: a home
            # backend's own model would replace the pin below on every turn
            agent.chat_backend = None
        # brains B1: a model: brain (a pool seat's standard one) pins the
        # model over the owner's tier; when brain posture moves the room
        # (point 4, F2), seat_brain_model returns None and the seat's pin clears.
        from xlii.roster import seat_brain_model

        model = seat_brain_model(getattr(persona, "name", ""), cfg)
        if model:
            agent.model_override = model
        else:
            _drop_seat_pin(agent, persona, cfg)
    elif persona is not None:
        _drop_seat_pin(agent, persona, cfg)


def _drop_seat_pin(agent, persona, cfg) -> None:
    """Point 4 (speak-easy #32): while the posture moves a seat that names an
    xAI model, the pin that seat's own brain set at the door goes, so the
    label stops naming a model that is not answering. That pin and no other:
    one set by anything else (the persona's loadout, ``/model``) is not the
    seat's brain's, and a re-seat after ``/brain`` or ``/home`` leaves it."""
    from xlii.brains import brain_model
    from xlii.roster import seat_brain_spec

    own = brain_model(seat_brain_spec(getattr(persona, "name", ""), cfg) or "")
    if own and agent.model_override == own:
        agent.model_override = None


def reseat_after_rebind(state, agent) -> None:
    """After ``rebind_session`` (``/brain``, ``/home``) typed inside a seat's
    room: the rebind put the home's brain on the agent, and the seat with a
    brain of its own would answer on it under its own name until its room
    was entered again (speak-easy #32, review 2026-12-14 15:00 CST). The
    room's brain is picked again, through the same layer, so the posture
    now in force decides it."""
    persona = getattr(state, "persona", None) if state is not None else None
    if persona is not None and agent is not None:
        _apply_seat_brain(state, agent, persona)


def _surface_key(profile, persona) -> str:
    """Stable per-surface key for the conversation stash. Each chat persona and
    each code project is its own thread — switching never crosses them."""
    if getattr(profile, "mode", None) == "chat":
        name = (getattr(persona, "name", None)
                or getattr(getattr(profile, "identity", None), "name", None) or "?")
        return f"chat:{name}"
    return f"code:{getattr(getattr(profile, 'project', None), 'name', '?')}"


def _stash_history(state, key: str, conversation: list) -> None:
    stash = getattr(state, "_history_stash", None)
    if stash is None:
        stash = {}
        state._history_stash = stash
    stash[key] = conversation


def _stash_pending_input(state, key: str) -> None:
    stash = getattr(state, "_pending_input_stash", None)
    if stash is None:
        stash = {}
        state._pending_input_stash = stash
    stash[key] = getattr(state, "pending_input", "") or ""
    state.pending_input = ""


def _restore_pending_input(state, key: str) -> None:
    parked = (getattr(state, "_pending_input_stash", None) or {}).get(key)
    state.pending_input = parked if parked is not None else ""


def _restore_or_seed(state, profile, persona) -> list:
    """The target surface's conversation: its parked thread if we've been here
    this session, else a fresh seed from its OWN turn store (chat → the persona's
    turns; code → the project's). NEVER the surface we're leaving."""
    key = _surface_key(profile, persona)
    parked = (getattr(state, "_history_stash", None) or {}).get(key)
    if parked is not None:
        return parked
    from xlii.transcript import turns_to_history
    return turns_to_history(profile.memory.recent_turns())


def _pause_loop_for_switch(state, new_profile) -> None:
    """Keep an active code loop pinned to its original project when switching away."""
    ctrl = getattr(state, "loop", None)
    if ctrl is None or not getattr(ctrl, "is_active", False):
        return
    if getattr(ctrl, "xli_dir", None) == getattr(new_profile.project, "xli_dir", None):
        return
    ctrl.pause()
    state.loop = None
    console = getattr(state, "console", None)
    if console is not None:
        console.print("[dim][loop] paused for surface switch — /code then /loop resume to continue[/dim]")


def _flush_journal_best_effort(state) -> None:
    """Archive any buffered journal entries for the surface we're leaving."""
    jrnl = getattr(state, "journal", None)
    if jrnl is None:
        return
    try:
        if getattr(jrnl, "is_recording", lambda: False)() or getattr(jrnl, "buffer", None):
            jrnl.flush()
    except Exception as exc:
        # Best-effort by design: journal flush failures must not block profile switching.
        console = getattr(state, "console", None)
        if console is not None:
            console.print(f"[dim][journal] flush skipped during switch: {exc}[/dim]")


def _rebind_journal_for_surface(state, new_profile) -> None:
    """Rebuild or clear ``state.journal`` for the target surface.

    ``cmd_code`` only calls ``build_project_journal`` at process launch. Live
    ``/project switch`` (and scratch → real project) used to keep the *old*
    ProjectJournal object — still pointed at the previous root, still
    ``code_on=False`` from scratch — so a project with ``code_auto: true`` never
    started recording after an in-session open. Chat has no project journal.
    """
    _flush_journal_best_effort(state)
    if getattr(new_profile, "mode", None) != "code":
        state.journal = None
        return
    try:
        from xlii.journal import build_project_journal, dispatch_catchup
        state.journal = build_project_journal(state)
        # A live switch is a session open for the target project: heal any tail
        # a previous fast exit deferred there, as a background job.
        dispatch_catchup(state)
    except Exception:
        state.journal = None


def _leave_scratch_if_entering_real_code(state, new_profile) -> None:
    """Scratch is a base surface. Teleporting into a registered code project must
    drop the scratch/no-sync overlay so the target project's normal session
    contract (sync + journal auto) applies — unless the target is still a
    local-only scratch-named project."""
    if getattr(new_profile, "mode", None) != "code":
        return
    if not getattr(state, "scratch", False) and not getattr(state, "no_sync", False):
        return
    project = getattr(new_profile, "project", None)
    if project is None:
        return
    name = (getattr(project, "name", "") or "").lower()
    # Named/home scratch stores use scratch/…; local_only alone is not enough
    # (real projects can be local-only too) — only keep scratch chrome when the
    # name still says scratch OR we never left a scratch-flagged session into
    # something that still looks like one.
    still_scratch = name.startswith("scratch/") or name == "scratch"
    if still_scratch:
        return
    state.scratch = False
    # Only clear no_sync that was implied by scratch; explicit --no-sync on the
    # switch command is re-applied by the caller after switch_to_code_project.
    state.no_sync = False


def _live_switch(ctx: dict[str, Any], new_profile, *, persona) -> bool:
    """Swap the whole Profile on the live agent+state in place, DETACHING the
    conversation: park the leaving surface's thread and restore/seed the target's
    own (RP7). NEVER carries one surface's conversation into another; NEVER sets
    pending_persona_switch."""
    state = ctx.get("state")
    if state is None:
        ctx["console"].print("[red]/code and /chat need an interactive session[/red]")
        return True
    agent = state.agent

    # Park the conversation we're leaving under its surface key (history[1:] — the
    # system prompt at [0] is rebuilt per surface below), so returning resumes it.
    leaving = getattr(state, "profile", None)
    if leaving is not None and agent.history:
        _stash_history(state, _surface_key(leaving, getattr(state, "persona", None)),
                       list(agent.history[1:]))
    # pending_input is per-surface (yield/park, never clobber across /chat).
    if leaving is not None:
        _stash_pending_input(state, _surface_key(leaving, getattr(state, "persona", None)))

    _stash_displaced(state)
    _pause_loop_for_switch(state, new_profile)
    from xlii.cmds.sessions import restore_loadout_profile

    restore_loadout_profile(state)

    # Flush the CURRENT mode's session.json to its OWN project BEFORE repointing,
    # so it captures the surface we're leaving.
    try:
        state.save()
    except Exception:
        # A failed flush costs the leaving project's session.json, not the switch itself.
        pass

    # project — ToolContext is rebuilt from agent.project every turn, so file
    # roots / bash cwd / search_project collection / ignores all follow next turn.
    agent.project = new_profile.project
    state.project = new_profile.project

    # Start the target with a CLEAN attachment slate, then load its own durable
    # state. The clear is load-bearing for isolation: load() only resets
    # attachments when the target has a session.json, so switching into a
    # never-opened persona would otherwise leave the LEAVING surface's docs/refs
    # live and bleed them in (a persona-to-persona contamination leak). Clearing
    # first means a never-saved target starts empty; load() then restores the
    # target's OWN saved attachments when it does have a session.json (it
    # overwrites these fields), and the loadout (below) re-applies the target
    # persona's declared ones. Attachments are thus strictly per-surface; the
    # conversation is parked/restored per surface (the DETACH block below), not
    # carried. The trust tier is session-wide, not per-project, so preserve it —
    # both flags, so a live freeball survives load() overwriting yolo (restore
    # order matters: yolo first, then freeball re-raises the tier if it was on).
    _yolo = state.yolo
    _freeball = state.freeball
    _auto_approve = set(state.auto_approve)
    state.attached_refs = []
    state.attached_docs = []
    try:
        state.load()
    except Exception:
        # No saved session for the target -- start from the cleared state set above.
        pass
    state.yolo = _yolo
    state.freeball = _freeball
    state.auto_approve = _auto_approve

    # base system prompt for the target surface (run_turn re-derives history[0]
    # from it each turn).
    agent.base_system_prompt = new_profile.system_prompt()

    # Every switch leaves any seat room; entering one re-marks it afterwards
    # (_point_seat_room_at_desk). A stale mark would keep the room palette
    # on surfaces that own the full one.
    try:
        from xlii.seat_room import clear_session

        clear_session(agent.session)
    except Exception:
        pass  # a session double without room fields has no mark to clear
    # The seat's cards leave with the seat: /chat dj → /code kept dj's
    # loadout on the owner's code turns (extra_subscriptions outlived the
    # room, 2026-10-16). The target's loadout re-hands its own below.
    try:
        agent.session.extra_subscriptions = []
    except Exception:
        pass  # a session double without the field holds no seat cards

    # DETACH: rebuild the conversation as the TARGET surface's own — its parked
    # thread, or a fresh seed from its own turn store. This is what keeps a chat
    # persona oblivious to the code (and to other personas): the leaving surface's
    # conversation is parked, never carried in.
    agent.history = ([{"role": "system", "content": agent.base_system_prompt}]
                     + _restore_or_seed(state, new_profile, persona))

    # clear affordances the TARGET surface lacks. Follow the h_plan convention:
    # write BOTH the Agent and the REPLState flag.
    if new_profile.mode != "code":
        # Chat has no ModeController slot — park any code-only mode (plan/rail/
        # debug/discovery/ops) so the wrong directive/tools don't leak onto the
        # persona surface.
        if getattr(agent, "active_mode", None) is not None:
            agent.set_mode(None)
        state.plan_mode = False
    else:
        if "rail" not in new_profile.affordances:
            agent.rail = None
            # Debug mode is a code-only staged mode like the rail; the chat surface
            # has no debug affordance, so leaving code parks it too.
            if getattr(agent, "debug", None) is not None:
                agent.debug = None
        if "plan" not in new_profile.affordances:
            agent.plan_mode = False
            state.plan_mode = False
    # A role equip (code) / become (chat) is surface state; the equipped
    # attachments are cleared + reloaded per surface above/below, so drop the
    # active-role marker too. A chat-become re-sets it after this switch returns.
    agent.session.active_role = None
    # /howto is an overlay on the surface you were in — leaving it exits howto
    # mode. The chat model role then follows the target surface (conversational
    # for chat, build-model for code).
    agent.session.howto_mode = False
    agent.session.conversational = (new_profile.mode == "chat")

    # reset sticky loadout overrides + the one-shot /temp (they would otherwise
    # leak across the switch); the new loadout (applied below, against the NEW
    # project) may re-pin model/temperature.
    agent.model_override = None
    agent.temperature_override = None
    agent.next_turn_temp_override = None
    agent.session.next_turn_temp_chat_only = False

    # The brain follows the surface (2026-10-03): a seat with brain gig:<name>
    # speaks through that provider, every other surface through the session's
    # own. The session's brain is remembered the first time a seat replaces
    # it, and comes back on /code or a seat without its own.
    _apply_seat_brain(state, agent, persona)

    # identity/scope drivers: persona flips dispatch scope, shell-primary, title.
    state.persona = persona
    state.profile = new_profile
    state.command_scope = new_profile.command_scope()
    _restore_pending_input(state, _surface_key(new_profile, persona))

    # apply the new loadout against the NEW project (no-op for code; persona None).
    new_profile.loadout.apply(state, new_profile.project)

    # code needs a live shell_cwd (chat ignores it — _is_shell_primary short-
    # circuits on persona). Reseed from the project root (xlii.cmds.sessions parity).
    if new_profile.mode == "code":
        state.shell_cwd = new_profile.project.project_root.resolve()

    # Leaving scratch into a real project: drop scratch · no-sync chrome so
    # journal auto + sync match a normal `xlii code` launch of that project.
    _leave_scratch_if_entering_real_code(state, new_profile)

    # Journal is per-project and only built at cmd_code launch — rebind here or
    # code_auto never engages after /project find --go / switch from scratch.
    _rebind_journal_for_surface(state, new_profile)

    # keep the nested-session guard env pointed at the live project.
    from xlii.session_state import mark_session_active
    mark_session_active(new_profile.project.project_root)
    return True


def _parse_id(line: str) -> Optional[str]:
    """Pull the persona name from `/chat`, `/chat NAME`, or `/chat --id NAME`."""
    toks = line.split()[1:]  # drop "/chat"
    if not toks:
        return None
    if toks[0] in ("--id", "-i") and len(toks) > 1:
        return toks[1]
    return toks[0]


def _parse_chat_args(line: str) -> "tuple[Optional[str], bool]":
    """(persona name or None, read_proj) for `/chat [--id NAME] [--read-proj]`.

    ``--read-proj`` (V3b) opts the session into read-only project awareness —
    the one explicit escape from chat's project-blind default."""
    read_proj = "--read-proj" in line.split()[1:]
    return _parse_id(" ".join(t for t in line.split() if t != "--read-proj")), read_proj


def _point_seat_room_at_desk(ctx: dict[str, Any], persona, origin) -> None:
    """Two-project seat room: memory on the seat's ISLAND, work on the DESK.

    "lets talk about this project" in sarah's room made her inspect her own
    empty island (2026-09-20) — a planning partner must see the owner's
    project. For ROSTER SEATS entered from a landed project: ``agent.project``
    (the work surface — ToolContext rebuilds file roots / bash cwd / search
    scope from it every turn) points at the origin desk, while
    ``state.project`` stays the island so session/tape/turn-store semantics
    are untouched. The chat palette is already read-shaped, so the desk is
    read-gated by the surface itself. /code rebuilds everything — no residue."""
    state = ctx["state"]
    from xlii.seat_room import mark_session, resolve_seat_room

    try:
        loadout = persona.loadout() if hasattr(persona, "loadout") else {}
    except Exception:
        loadout = {}
    room = resolve_seat_room(
        getattr(persona, "name", "") or "",
        desk=origin,
        island=getattr(state, "project", None),
        loadout=loadout,
    )
    agent = state.agent
    # The seat's loadout cards are its subscriptions here too (instruments P4.3):
    # the same seam a house run uses (ask.py → session.extra_subscriptions), so
    # Iris's pillow / pypdf hands work in her /chat room on the REPL — a desk's
    # plugins.txt is the owner's, the loadout is the seat's. A persona that is
    # not a seat gets none, and a previous seat's leave with it.
    try:
        from xlii.seat_room import parse_loadout_plugins

        agent.session.extra_subscriptions = parse_loadout_plugins(loadout) if room is not None else []
    except Exception:
        pass  # a session double without the field keeps the desk's subscriptions only
    if room is None:
        return
    # The room marks hold even without a desk (entering from Home): the
    # additive palette is desk-independent — explain_xlii spoke as the
    # platform from a deskless room too.
    try:
        mark_session(agent.session, room)
    except Exception:
        pass  # a session double without room fields keeps no mark; the switch still lands
    if room.desk is None:
        return
    agent.project = room.desk
    # dispatch_subagent resolves a READER's root as lab_project-first
    # (agent_dispatch K2) — repointing agent.project alone left workers on
    # the island even with a clean tape (2026-09-20 round 3). The room owns
    # both pointers.
    agent.lab_project = room.desk
    try:
        agent.session.lab_project = room.desk
    except Exception:
        pass  # a session double without lab_project keeps the agent-side pointer only
    agent.base_system_prompt = (
        (agent.base_system_prompt or "").rstrip()
        + "\n\n---\n\n" + room.desk_line
    )
    console = ctx.get("console")
    if console is not None:
        console.print(
            f"[dim]desk: {room.desk.name} — {room.seat}'s tools work there[/dim]"
        )


def _is_persona_island(project) -> bool:
    return str(getattr(project, "name", "") or "").startswith("chat/")


def _seat_origin_desk(state):
    """The desk a seat room works on: the owner's own desk when they first
    walked into a seat — never another seat's island. Hopping /chat howie →
    /chat scribe took "where the session stands now" (howie's chat/howie
    island) as scribe's desk, and scribe set up shop there (2026-10-03).
    Remembered on the way in from a real desk; a hop between seats reuses it,
    falling back to the stashed code surface."""
    cur = getattr(state, "project", None)
    if cur is not None and not _is_persona_island(cur):
        try:
            state._seat_origin_desk = cur
        except Exception:
            pass  # a state double without the slot keeps the old behavior for this hop
        return cur
    remembered = getattr(state, "_seat_origin_desk", None)
    if remembered is not None and not _is_persona_island(remembered):
        return remembered
    code = (getattr(state, "_profile_stash", None) or {}).get("code")
    proj = getattr(code, "project", None)
    return proj if proj is not None and not _is_persona_island(proj) else None


def switch_to_persona(ctx: dict[str, Any], persona) -> bool:
    """Lazy-init `persona`'s chat project and live-switch onto it in place.

    Shared by `/chat` (raw persona switch) and `/role <name>` in chat (become).
    Returns True on success — the caller prints the surface-specific confirmation
    — or False if the project init failed (the REPL stays put, current session
    intact). The target's loadout (incl. a role's skills/docs/plugins/model) is
    materialized inside `_live_switch` via `new_profile.loadout.apply`.
    A ROSTER seat's room additionally keeps the origin desk as its work
    surface (see :func:`_point_seat_room_at_desk`)."""
    state = ctx["state"]
    console = ctx["console"]
    origin_desk = _seat_origin_desk(state)
    # A seat whose brain is a gig provider it cannot reach is not entered: its
    # room would answer on the session's brain under the seat's name.
    from xlii.chat_backend import GigError
    from xlii.roster import seat_brain_backend

    try:
        seat_brain_backend(persona.name, getattr(state, "cfg", None))
    except GigError as e:
        console.print(f"[red]{persona.name}: {e}[/red] [dim]— staying put[/dim]")
        return False
    # Nor a seat that names an xAI model, when this session holds no xAI chat
    # client (a foreign home with home.workers = "home"): its room would answer
    # on the home brain under the seat's name (news, 2026-11-19).
    refusal = _model_seat_refusal(persona.name, getattr(state, "agent", None))
    if refusal:
        console.print(f"[red]{persona.name}: {refusal}[/red] [dim]— staying put[/dim]")
        return False
    from xlii.turn_store import CHAT_RECENT_TURNS
    from xlii.config import ProjectConfig
    from xlii.profile import chat_profile

    # Lazy persona-project init (parity with _chat_run_session) — its OWN
    # try/except so a network failure ABORTS the switch and keeps the REPL alive.
    persona.project_root.mkdir(parents=True, exist_ok=True)
    project = ProjectConfig.load(persona.project_root)
    if project is None:
        from xlii.chat_backend import home_is_xai
        from xlii.session_boot import init_persona_project

        cfg = getattr(state, "cfg", None)
        init_local = cfg is not None and not home_is_xai(cfg)
        try:
            with console.status(f"[cyan]initializing persona project for {persona.name}…[/cyan]"):
                project, fallback = init_persona_project(
                    None if init_local else (lambda: state.pool.primary()),
                    persona.project_root,
                    name=f"chat/{persona.name}",
                    local_only=init_local,
                )
        except Exception as e:
            console.print(f"[red]could not init persona project: {e} — staying put[/red]")
            return False
        if fallback:
            console.print(f"[dim]{fallback}[/dim]")

    # Bind the island to its persona once — a persona project whose
    # project.json says bound_persona: null reads as an anonymous shell.
    if getattr(project, "bound_persona", None) != persona.name:
        try:
            project.bound_persona = persona.name
            project.save()
        except Exception:
            pass  # cosmetic metadata — never blocks the switch

    profile = chat_profile(persona, project, seed_limit=CHAT_RECENT_TURNS)
    persona.touch_used()
    _live_switch(ctx, profile, persona=persona)
    _point_seat_room_at_desk(ctx, persona, origin_desk)
    return True


def switch_to_code_project(
    ctx: dict[str, Any],
    project,
    *,
    reset: bool = False,
    reload_surface: bool = True,
) -> bool:
    """Live-switch the current interactive session onto another code project."""
    state = ctx.get("state")
    console = ctx["console"]
    if state is None:
        console.print("[red]project switching needs an interactive session[/red]")
        return True

    from xlii.turn_store import CHAT_RECENT_TURNS
    from xlii.profile import code_profile

    current = getattr(state, "project", None)
    if current is not None and current.project_root.resolve() == project.project_root.resolve():
        console.print(f"[dim]already in project {project.name}[/dim]")
        if reset:
            state.agent.history = state.agent.history[:1]
            state.plan_mode = False
            if state.agent.rail is not None:
                state.agent.rail.reset()
            if state.agent.debug is not None:
                state.agent.debug.reset()
            console.print("[dim]forgot this chat[/dim]")
        return True

    profile = code_profile(project, seed_limit=CHAT_RECENT_TURNS)
    _live_switch(ctx, profile, persona=None)
    try:
        from xlii.workbench import resolve_active

        state.workbench = resolve_active(project.xli_dir)
    except Exception:
        # The switch already happened; workbench stays unset until the next resolve.
        pass

    if reset:
        state.agent.history = state.agent.history[:1]
        state.plan_mode = False
        if state.agent.rail is not None:
            state.agent.rail.reset()
        if state.agent.debug is not None:
            state.agent.debug.reset()

    if reload_surface:
        try:
            from xlii.commands import reload_project_commands
            reload_project_commands(project.xli_dir)
        except Exception as e:
            console.print(f"[yellow]project commands reload failed: {type(e).__name__}: {e}[/yellow]")
        try:
            from xlii.tools import load_project_tools
            load_project_tools(project.xli_dir)
        except Exception as e:
            console.print(f"[yellow]project tools reload failed: {type(e).__name__}: {e}[/yellow]")

    try:
        from xlii.recent_desks import touch_desk

        touch_desk(project)
    except Exception:
        # Recent-desk bookkeeping is cosmetic.
        pass
    where = str(project.project_root)
    try:
        from xlii.desk_files import files_address

        pointed = files_address(project)
        if pointed:
            where = pointed
    except Exception as e:
        console.print(
            f"[dim yellow]files_root lookup failed: {type(e).__name__}: {e}[/dim yellow]"
        )
    console.print(f"[cyan]switched project[/cyan] [dim]· {project.name} · {where}[/dim]")
    if reset:
        console.print("[dim]forgot this chat[/dim]")
    # Startup-task fire lives HERE, not in _live_switch, so /howto / /chat
    # detour-returns through the stashed-profile path don't re-fire.
    try:
        from xlii.session_boot import apply_startup_task

        apply_startup_task(
            state, project, console=console,
            preview=False,
            scratch=bool(getattr(state, "scratch", False)),
            no_startup=False,
            interactive=True,
        )
    except Exception as exc:
        console.print(
            f"[dim]startup task skipped — {type(exc).__name__}: {exc}[/dim]"
        )
    hook = getattr(state, "on_desk_switched", None)
    if callable(hook):
        try:
            hook(project)
        except Exception as exc:
            console.print(
                f"[dim yellow]desk land skipped: {type(exc).__name__}: {exc}[/dim yellow]"
            )
    return True


def settle_home_desk(state, project) -> None:
    """Finish a switch onto the home desk: scratch (never-sync), the shell in
    ``~``, the home pack. The switch itself keeps what the last desk had."""
    from xlii.project_paths import scratch_home_roam_cwd
    from xlii.workbench import BUILTIN_WORKBENCHES

    state.scratch = True
    state.no_sync = True
    roam = scratch_home_roam_cwd(project)
    if roam is not None:
        state.shell_cwd = roam
    state.workbench = BUILTIN_WORKBENCHES.get("home")


def leave_project(ctx: dict[str, Any]) -> bool:
    """``/project home`` — leave the bound project for the home desk: scratch
    mode, the shell in the home directory.

    On the face the server owns the landing (tape, deck, chrome), so it hands
    its own Home door in as ``state.go_home`` and that runs instead."""
    state = ctx.get("state")
    console = ctx["console"]
    if state is None:
        console.print("[red]/project home needs an interactive session[/red]")
        return True
    face_home = getattr(state, "go_home", None)
    if callable(face_home):
        face_home()
        return True

    from xlii.cmds.project.scratch import _ensure_home_desk
    from xlii.config import ProjectConfig
    from xlii.project_paths import is_home_desk_project

    current = getattr(state, "project", None)
    if is_home_desk_project(current):
        console.print("[dim]already home · scratch (no-sync) · shell in ~[/dim]")
        return True
    try:
        project = ProjectConfig.load(_ensure_home_desk())
    except Exception as e:  # noqa: BLE001 — said to the owner, the session stays where it is
        console.print(f"[red]/project home failed: {type(e).__name__}: {e}[/red]")
        return True
    if project is None:
        console.print("[red]/project home failed: the home desk is missing[/red]")
        return True
    try:
        from xlii.recent_desks import touch_desk

        touch_desk(current)
    except Exception:
        # Recent-desk bookkeeping is cosmetic.
        pass
    left = (getattr(current, "name", "") or "").strip()
    switch_to_code_project(ctx, project)
    settle_home_desk(state, project)
    console.print(
        f"[cyan]left {left or 'the project'}[/cyan] "
        "[dim]· home · scratch (no-sync) · shell in ~[/dim]"
    )
    return True


def h_chat(line: str, ctx: dict[str, Any]) -> bool:
    """/chat [--id NAME] — switch to a chat persona in place (its OWN detached
    thread; the code conversation is parked, never carried in — RP7)."""
    state = ctx.get("state")
    console = ctx["console"]
    if state is None:
        console.print("[red]/chat needs an interactive session[/red]")
        return True

    from xlii.cmds.sessions import _resolve_persona_to_load

    # Bare `/chat` sits with Mojo — xlii ships no second chat persona (owner,
    # 2026-10-01: just Mojo). An explicit name wins.
    from xlii.persona import factory_persona_id
    requested, read_proj = _parse_chat_args(line)
    if requested is None:
        requested = factory_persona_id(state.cfg if getattr(state, "cfg", None) is not None else None)
    persona = _resolve_persona_to_load(requested)
    if persona is None:
        return True  # resolver already explained why (bad name / multi-persona bail)

    if getattr(state, "profile", None) and state.profile.mode == "chat" \
            and getattr(state.persona, "name", None) == persona.name:
        # Same persona, but the awareness flag may still be changing hands.
        state.agent.session.chat_read_proj = read_proj
        console.print(f"[dim]already chatting as {persona.name}[/dim]")
        return True

    if not switch_to_persona(ctx, persona):
        return True  # init failed — current session intact, message already printed
    # V3b: the awareness flag is set on the LIVE session after the switch —
    # every plain /chat re-arms the project-blind default.
    state.agent.session.chat_read_proj = read_proj
    note = " · read-only project awareness" if read_proj else ""
    console.print(f"[magenta]now chatting as {persona.name}[/magenta] "
                  f"[dim](its own thread{note} · /code to return)[/dim]")
    return True


def h_code(line: str, ctx: dict[str, Any]) -> bool:
    """/code — switch back to the code surface in place.

    With no code surface stashed this session (started in chat, or the scratch
    case), the door runs the ONE project gate (V3a) — the same
    detect → init → resolve flow `xlii code` runs, expressed via
    ``mode_contract``'s EntryGate for code — instead of just refusing."""
    state = ctx.get("state")
    console = ctx["console"]
    if state is None:
        console.print("[red]/code needs an interactive session[/red]")
        return True
    if getattr(state, "profile", None) and state.profile.mode == "code":
        console.print("[dim]already in code mode[/dim]")
        return True
    prof = (getattr(state, "_profile_stash", None) or {}).get("code")
    if prof is not None:
        _live_switch(ctx, prof, persona=None)
        console.print(f"[cyan]back in code mode[/cyan] [dim]· {prof.project.name}[/dim]")
        return True

    # V3a: no stashed code surface — run the shared gate over the live cwd.
    from pathlib import Path

    from xlii.session_boot import gate_code_entry

    root = Path(getattr(state, "shell_cwd", None) or Path.cwd())
    from xlii.cmds.sessions.code import _prompt_launch_gate
    gate = gate_code_entry(
        root,
        interactive=True,
        ask_launch=_prompt_launch_gate,
        trust_tier=("freeball" if getattr(state, "freeball", False)
                    else "yolo" if getattr(state, "yolo", False) else "safe"),
        loop_active=getattr(state, "loop", None) is not None,
        surface="chat" if getattr(state, "persona", None) is not None else "code",
    )
    if gate.choice == "cancel":
        console.print("[yellow]cancelled.[/yellow]")
        return True
    if gate.choice == "refuse" or gate.project is None:
        reasons = "; ".join(gate.verdict.reasons) or "no project here"
        console.print(
            f"[red]cannot enter code mode: {reasons}[/red] [dim]— "
            "[cyan]xlii init[/cyan] here, or [cyan]xlii code <dir>[/cyan] "
            "from the shell, initializes a project.[/dim]"
        )
        return True
    if gate.preview_state_dir is not None:
        # An in-session preview's temp state dir dies with the process (the CLI
        # door cleans it in its own finally; the REPL outlives this switch).
        import atexit
        import shutil

        atexit.register(shutil.rmtree, gate.preview_state_dir, ignore_errors=True)
    return switch_to_code_project(ctx, gate.project)


def register() -> None:
    register_repl_command(REPLCommand(
        name="chat", handler=h_chat, usage="/chat [--id NAME] [--read-proj]",
        description="Switch to a chat persona in place (its own detached thread; --read-proj opts into read-only project awareness)",
        category="session", repls=["code", "chat"]))
    register_repl_command(REPLCommand(
        name="code", handler=h_code,
        description="Switch back to the code surface in place",
        category="session", repls=["code", "chat"]))
