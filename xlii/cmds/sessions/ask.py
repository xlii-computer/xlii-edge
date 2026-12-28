"""`xlii ask` one-shot command (+ opt-in session continuity, xmpp-next X1)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Callable

from xlii.agent import Agent, SessionState
from xlii.client import MissingCredentials
from xlii.config import GlobalConfig, ProjectConfig
from xlii.turn_store import SESSION_SEED_TURNS, ask_session_turns_dir, session_key

from .resolve import _resolve_project_target

# The public surface. The underscore names are imported by name from other
# modules (a package façade, a mixin, a test) — cross-module API in a private
# spelling. Listing them here says so; CodeQL reads __all__.
__all__ = [
    "_session_key",
    "_session_turns_dir",
    "cmd_ask",
    "PersonaProjectError",
    "run_persona_oneshot",
]

# Façade re-exports — the session-dir helpers live in the kernel
# (xlii/turn_store.py, godzilla-mothra B1); these keep the old import paths
# (serve_ws.py, tests) working.
_session_key = session_key
_session_turns_dir = ask_session_turns_dir


def cmd_ask(args: argparse.Namespace) -> int:
    """``xlii ask``; under ``--approval-mode fabric`` (the XMPP daemon's turns)
    a gated action becomes a pending approval the phone answers with
    ``/approve <id>`` instead of a silent deny (proposals/xmpp-next.md X3)."""
    if (getattr(args, "approval_mode", None) or "") != "fabric":
        return _cmd_ask(args)
    from xlii import tools
    from xlii.fabric_approvals import FabricConfirm

    hook = FabricConfirm(
        session=(getattr(args, "session", None) or "").strip(),
        workspace=(getattr(args, "workspace", None) or "").strip(),
        persona=(getattr(args, "persona", None) or "").strip(),
        grant=(getattr(args, "approval", None) or "").strip(),
    )
    with tools.confirm_override(hook):
        rc = _cmd_ask(args)
    for line in hook.lines():
        print(line)
    return rc


def _cmd_ask(args: argparse.Namespace) -> int:
    """One-shot: run a single agent turn and print the reply to stdout.

    Headless and capture-friendly — the live UI (streaming, tool previews) goes
    to stderr; only the final reply text reaches stdout, so callers (scripts, the
    XMPP daemon's agent fallback) can capture it cleanly.

    Stateless by default: the turn is not persisted and nothing is synced.
    ``--session <id>`` opts into a persistent conversation keyed by the
    caller-chosen id: the last turns seed this turn's context, and the new turn
    is written back — the multi-turn primitive for the daemon's per-JID
    sessions and any future serve head. ``--new-session`` resets it first.
    """
    from rich.console import Console as _Console

    # --persona routes the turn through the persona (mojo read, fabric F2): the
    # turn runs AS the persona, over the persona's own Collection-backed project,
    # so it recalls the persona's long-term memory (search_project) and wears its
    # identity (system prompt). This is what makes every surface the SAME Mojo.
    # Read-only recall here — memory accrual/write is a later fabric phase.
    persona_name = (getattr(args, "persona", None) or "").strip()
    if persona_name:
        return _cmd_ask_persona(args, persona_name)

    target = _resolve_project_target(getattr(args, "workspace", None))
    if target is None:
        print("ask: could not resolve workspace", file=sys.stderr)
        return 1
    project = ProjectConfig.load(target.resolve())
    if not project:
        print(f"ask: not an xlii project: {target}", file=sys.stderr)
        return 1

    session_id = (getattr(args, "session", None) or "").strip()
    turns_dir: Path | None = None
    if session_id:
        turns_dir = _session_turns_dir(project, session_id)
        if getattr(args, "new_session", False):
            from xlii.transcript import clear_turns
            clear_turns(turns_dir)
    elif getattr(args, "new_session", False):
        print("ask: --new-session requires --session <id>", file=sys.stderr)
        return 1

    cfg = GlobalConfig.load()
    from xlii.chat_backend import ForeignHomeBootError
    from xlii.session_boot import attach_session_clients, boot_session_pool

    try:
        boot = boot_session_pool(cfg)
    except (ForeignHomeBootError, MissingCredentials) as e:
        print(f"ask: {e}", file=sys.stderr)
        return 1

    # Live output streams to stderr; stdout carries only the final reply.
    ui = _Console(stderr=True)
    agent = Agent(pool=boot.pool, project=project, cfg=cfg, console=ui,
                  chat_backend=boot.chat_backend,
                  session=SessionState.from_flat(yolo=getattr(args, "yolo", False),
                                                 outbox_dir=_outbox_dir(args)))
    attach_session_clients(agent, boot)
    from xlii.child_env import guest_turn

    is_guest = guest_turn()
    if turns_dir is not None and not is_guest:
        # Seed the conversation so-far after the system prompt; run_turn appends
        # this turn's user message after it (the existing transcript machinery:
        # bounded, chronological, tool noise excluded by design).
        from xlii.turn_store import seed_history
        seed_history(agent, turns_dir, SESSION_SEED_TURNS)
    heard: list[str] = []
    prompt, attachments = _resolve_voice(
        args.prompt, getattr(args, "attach", None), cfg=cfg, pool=boot.pool, ui=ui,
        heard=heard)
    try:
        text, _dirty, _stats = agent.run_turn(prompt, attachments=attachments)
    except Exception as e:
        print(f"ask: agent error: {type(e).__name__}: {e}", file=sys.stderr)
        _name_failure(e, cfg)
        return 1
    if not text:
        from xlii.turn_store import final_reply_from_history
        text = final_reply_from_history(agent.history)
    if turns_dir is not None and not is_guest:
        from xlii.action_claims import record_sections
        from xlii.turn_store import persist_turn
        persist_turn(turns_dir, prompt, text, **record_sections(agent.history))
    print(_voice_echo(heard, text or ""))
    return 0


def _cmd_ask_persona(args: argparse.Namespace, persona_name: str) -> int:
    """One-shot turn AS a persona — the `/mojo` / daemon path (fabric F2 read + F3
    write).

    Runs over the persona's own project (so `search_project` recalls the
    persona's long-term memory) seeded with its system prompt and recent turns,
    then **persists the turn to the persona's memory** so texting it is a
    *continuing* conversation and its memory grows (journal-local-first). On a
    body that holds the management key (the center) the turn is then **drained
    to the persona's shared remote Collection**, so every other surface recalls
    it; a keyless node keeps it local until the center pulls it. Reuses the
    chat-session assembly headlessly. Reply → stdout, live UI → stderr."""
    from rich.console import Console as _Console

    from xlii.cmds.sessions.resolve import _lookup_persona

    ui = _Console(stderr=True)

    persona = _lookup_persona(persona_name)
    if persona is None:
        print(f"ask: no such persona: {persona_name}", file=sys.stderr)
        return 1

    cfg = GlobalConfig.load()
    from xlii.chat_backend import ForeignHomeBootError
    from xlii.session_boot import boot_session_pool

    try:
        boot = boot_session_pool(cfg)
    except (ForeignHomeBootError, MissingCredentials) as e:
        # no key for the first brain: the next brain on the list answers (K6)
        accrue = not getattr(args, "no_accrue", False)
        text, _why = _next_brain(e, cfg, lambda c, b, prompt_, attachments_: run_persona_oneshot(
            persona, prompt_, pool=b.pool, cfg=c, console=ui, persist=accrue, drain=accrue,
            yolo=getattr(args, "yolo", False), no_sync=getattr(args, "no_sync", False),
            attachments=attachments_, outbox_dir=_outbox_dir(args),
            chat_backend=b.chat_backend, xai_clients=b.xai_clients),
            args.prompt, getattr(args, "attach", None), ui=ui, force_no_key=True)
        if text is not None:
            print(text)
            return 0
        print(f"ask: {e}", file=sys.stderr)
        _name_failure(e, cfg)
        return 1
    pool = boot.pool

    # Voice-in: an audio attachment is the user TALKING — transcribe it and let
    # the transcript be the turn's message (and what accrues to memory below).
    heard: list[str] = []
    prompt, attachments = _resolve_voice(
        args.prompt, getattr(args, "attach", None), cfg=cfg, pool=pool, ui=ui,
        heard=heard)
    # The CLI/daemon path DRAINS to the shared Collection (the center's F3 write);
    # both persist and drain are gated by --no-accrue, exactly as before.
    accrue = not getattr(args, "no_accrue", False)

    def _turn(c, b, prompt_, attachments_):
        return run_persona_oneshot(
            persona, prompt_, pool=b.pool, cfg=c, console=ui,
            persist=accrue, drain=accrue,
            yolo=getattr(args, "yolo", False),
            no_sync=getattr(args, "no_sync", False),
            attachments=attachments_, outbox_dir=_outbox_dir(args),
            chat_backend=b.chat_backend, xai_clients=b.xai_clients)

    try:
        try:
            text = _turn(cfg, boot, prompt, attachments)
        except PersonaProjectError:
            raise
        except Exception as first:
            # throttled: the same brain once more after its wait; out of
            # credit, key refused, no key: the next brain on the list (K6)
            text, _why = _next_brain(first, cfg, _turn, prompt, attachments, ui=ui, same=boot)
            if text is None:
                raise first
    except PersonaProjectError:
        print(f"ask: could not open persona project for {persona_name}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"ask: agent error: {type(e).__name__}: {e}", file=sys.stderr)
        _name_failure(e, cfg)
        return 1

    print(_voice_echo(heard, text or ""))
    return 0


class PersonaProjectError(RuntimeError):
    """The persona's project could not be opened (init failed) — the caller maps
    it to its own surface's error (CLI exit 1, REPL message)."""


def _report_stats(on_stats: Callable[[Any], None] | None, stats: Any) -> None:
    """Hand a finished turn's stats to the caller's meter (the face records
    talk turns into its session). A meter failure never costs the reply."""
    if on_stats is None or stats is None:
        return
    try:
        on_stats(stats)
    except Exception:  # noqa: BLE001 — the meter is a readout, not the turn
        pass


THROTTLE_WAIT_MAX_S = 15.0
_FALLS = {"out of credit or at limit": "refused: out of credit or at limit",
          "key refused": "refused the key", "no key": "has no key on this node"}


def answered_by_line(first: str, cls: str, second: str) -> str:
    """The one line above a reply the second brain gave: who answered, and
    why the first did not."""
    from xlii.refusal import _display

    return f"[answered by {_display(second)} · {_display(first)} {_FALLS.get(cls, 'did not answer')}]"


def _next_brain(exc: BaseException, cfg, turn, prompt, attachments, *, ui=None, same=None,
                force_no_key: bool = False, sleep=None):
    """A one-off turn its brain refused (proposals/mojo-knows-its-house.md
    K6). ``(reply, why)``, or ``(None, "")`` when nothing else may answer —
    the caller then reports *exc* as before (K5's sentence).

    * ``throttled`` waits what the provider asked (at most
      ``THROTTLE_WAIT_MAX_S``) and asks the SAME brain once more.
    * ``out of credit or at limit``, ``key refused`` and ``no key`` fall to
      the next brain in ``home.then``, in order; the reply is headed by one
      line naming who answered and why (:func:`answered_by_line`). The first
      brain's turn was not persisted, so the next runs it from the start.
    * any other failure (a bug, an unreachable provider) is nobody's to
      retry: a second brain would hide it.
    """
    from xlii import brain_test as B
    from xlii.chat_backend import home_provider_name
    from xlii.home_brain import as_home, home_then
    from xlii.session_boot import boot_session_pool

    cls = B.NO_KEY if force_no_key else B.classify(exc)[0]
    if cls == B.THROTTLED and same is not None:
        import time as _time

        from xlii.seat_run import failure_class_of

        wait = failure_class_of(exc)[1]
        (sleep or _time.sleep)(min(float(wait) if wait else 5.0, THROTTLE_WAIT_MAX_S))
        try:
            return turn(cfg, same, prompt, attachments), "retried"
        except Exception as again:  # noqa: BLE001 — its class decides what happens next
            exc, cls = again, B.classify(again)[0]
    if cls not in _FALLS:
        return None, ""
    first = home_provider_name(cfg)
    for name in home_then(cfg):
        try:
            other = as_home(cfg, name)
            boot = boot_session_pool(other)
            reply = turn(other, boot, prompt, attachments)
        except Exception as e:  # noqa: BLE001 — this brain could not answer either; the next is tried
            if ui is not None:
                try:
                    ui.print(f"ask: {name} could not answer either ({type(e).__name__})")
                except Exception:
                    pass  # the note is a courtesy on stderr
            continue
        return f"{answered_by_line(first, cls, name)}\n{reply or ''}", cls
    return None, ""


def _name_failure(exc: BaseException, cfg) -> None:
    """One more stderr line for the caller that relays this turn (the daemon):
    the failure's class, so the phone is told a sentence and never the raw
    error (xlii/refusal.py, mojo-knows-its-house K5). Nothing when the
    failure has no class."""
    try:
        from xlii.refusal import marker_line

        line = marker_line(exc, cfg)
        if line:
            print(line, file=sys.stderr)
    except Exception:
        pass  # the raw line above already says what failed


def run_persona_oneshot(
    persona, prompt: str, *, pool, cfg, console,
    ambient_context: str = "", persist: bool = True, drain: bool = False,
    yolo: bool = False, no_sync: bool = False, attachments=None, outbox_dir=None,
    on_agent=None, cancelled: Callable[[], bool] | None = None,
    desk_xli_dir=None,
    desk_project=None,
    chat_tier: str | None = None,
    chat_backend=None,
    xai_clients=None,
    hire: str = "read",
    surface: str = "repl",
    seat_role: str = "",
    local_only: bool | None = None,
    auto_pull: bool = True,
    on_stats: Callable[[Any], None] | None = None,
    thread: Any = None,
    lean: str = "",
) -> str:
    """One-shot turn AS a persona over its OWN memory — the shared engine behind
    `xlii ask --persona` (CLI + daemon) and the REPL `/mojo` verb.

    The caller has already resolved `persona` and loaded `pool`/`cfg`. Runs a
    single turn over the persona's project (so `search_project` recalls its
    long-term memory), seeded with its system prompt + recent turns.

    `desk_xli_dir`, when set, is this folder's ``.xlii`` — talk / ``/mojo``
    union its ``plugins.txt`` with the persona project's so the Plugins pane
    dots match what the agent can call.

    `hire` is the worker-dispatch flag (mojo-keeper K1): ``"read"`` (default)
    advertises ``dispatch_subagent``; ``"write"`` also lets ``role=lab`` run
    against the caller's ``lab_project``; ``"none"`` is talk-only.

    `surface` is the bearings/sidecar label (desk face · phone glass ·
    xmpp door · repl). Written to ``turns/.last_turn.json`` after persist.

    `ambient_context`, when set, is prepended to the message the MODEL sees
    (`ambient_context + separator + prompt`) — the fusion seam: `/mojo` injects
    the project journal + wiki here so Mojo grounds in the project record
    WITHOUT a second identity. Crucially, memory persistence records the RAW
    `prompt` (not the augmented message), so the injected dump never pollutes the
    persona's turn store. `persist` accrues the turn locally (immediate
    continuity); `drain` additionally pushes it to the shared remote Collection
    (the center's mgmt-key write — a no-op on a keyless node). Returns the reply.
    Raises `PersonaProjectError` if the persona project can't be opened.

    `thread` (a ``talk_thread.TalkThread``, the face's per-seat talk thread):
    on a backend that takes the rail, the turn runs on that thread instead of
    a fresh seed — seeded once, append-only — the message is the RAW prompt
    and the ambient's named parts (``turn_prompt.AmbientText``) ride as tail
    sections (the ``recall`` section capped, ``talk_thread.cap_sections``),
    and the history mark follows the provider row's ``cache_ttl``. On any
    other backend the thread is ignored: today's bytes (face talk turns,
    2026-10-10)."""
    from xlii.chat_backend import home_is_xai, resolve_home_backend
    from xlii.child_env import guest_turn
    from xlii.profile import chat_profile
    from xlii.session_boot import ensure_persona_project, seed_chat_history, try_xai_clients
    from xlii.turn_store import CHAT_RECENT_TURNS, final_reply_from_history

    is_guest = guest_turn()

    # Self-heal a missing persona prompt before it is read. A hand-edited roster
    # (or a deleted .md) can point a valid seat at a persona whose
    # ~/.config/xlii/personas/<name>.md does not exist — the read below would
    # otherwise raise a raw FileNotFoundError (the 2026-09-20 newton house-job
    # bug). Create it from the default template so the turn runs. This lives here,
    # at the actual read site, so callers that inject/mock this function never
    # trigger a disk write. Best-effort: a creation failure falls through to the
    # original error path, masking nothing.
    try:
        from xlii.persona import create_persona
        if not persona.exists():
            create_persona(persona.name)
    except Exception:
        pass  # persona creation is a repair attempt; the original error path reports the real failure

    # A seat's own brain: talking AS a gig seat speaks through that provider,
    # never the home model behind the seat's name (a missing key raises
    # GigError — the caller shows it, the same failure the seat's job gives).
    # A tier on one message to a seat (brains B3): ``>>expert …`` runs this
    # answer on that tier. Stripped here so the turn store sees the question.
    from xlii import seat_tier as _seat_tier
    from xlii.roster import seat_brain_spec as _seat_brain_spec

    _seat_name = getattr(persona, "name", "")
    _is_seat = _seat_brain_spec(_seat_name, cfg) is not None
    asked_tier = None
    if _is_seat:
        asked_tier, prompt = _seat_tier.split_seat_tier(prompt, cfg)

    # A ``model:`` brain (a ``pool`` seat's standard brain is one) pins the
    # xAI model over the owner's chat tier — brains B1.
    seat_model = None
    if chat_backend is None:
        from xlii.roster import seat_brain_backend, seat_brain_model

        chat_backend = seat_brain_backend(getattr(persona, "name", ""), cfg)
        if chat_backend is None:
            seat_model = seat_brain_model(getattr(persona, "name", ""), cfg)
            from xlii.roster import seat_named_model

            named = seat_named_model(getattr(persona, "name", ""), cfg=cfg)
            if named:
                # the seat named an xAI model: that pool, or a refusal naming it
                # (a GigError: the face and the REPL say it plainly, as for a gig seat)
                from xlii.chat_backend import GigError
                from xlii.seat_run import SeatRunError, model_brain_pool

                try:
                    pool = model_brain_pool(cfg, getattr(persona, "name", ""), named, pool)
                except SeatRunError as e:
                    raise GigError(str(e)) from e
    if chat_backend is None and not home_is_xai(cfg) and not (seat_model and pool is not None):
        chat_backend = resolve_home_backend(cfg)
        seat_model = None
    if xai_clients is None and not home_is_xai(cfg):
        xai_clients = try_xai_clients(cfg)
    # Face talk turns (talk_thread.py): a seat's thread for the sitting, on a
    # backend that takes the rail only. Same brain → the thread's own backend
    # instance (its replay store holds an open round's thinking).
    from xlii.talk_thread import cap_sections, takes_thread, turn_names
    from xlii.turn_prompt import TurnAmbient

    use_thread = thread is not None and not is_guest and takes_thread(chat_backend)
    if use_thread:
        chat_backend = thread.adopt_backend(chat_backend)

    # Open an existing persona project as-is (its collection_id drives the shared
    # recall). When one must be *created* without a management key, make it
    # local-only so the turn still runs (persona identity + local memory) — the
    # shared remote Collection is layered in by the center that owns the mgmt key.
    # A gig-only limb has no xAI pool; the named jobs.gig is still Mojo's mouth.
    no_mgmt = not (getattr(cfg, "management_api_key", None) or "") or pool is None
    # ``local_only=None`` is today's path (no-mgmt ⇒ local). SeatRunner passes
    # True to force, ignoring management-key presence — never mint a Collection.
    use_local = no_mgmt if local_only is None else bool(local_only)
    if pool is None:
        from types import SimpleNamespace as _NS

        pool = _NS(primary=lambda: _NS(label="gig", chat=None, xai=None))
    project = ensure_persona_project(
        persona, pool, console=console, local_only=use_local, cfg=cfg,
    )
    if project is None:
        raise PersonaProjectError(persona.name)

    # Throne auto-pull: due-gated, so most turns no-op. Face talk and /mojo
    # share this oneshot — that's how the desktop diary stays current without
    # a cron. Failures stay quiet; the turn still runs on whatever is local.
    # SeatRunner passes auto_pull=False (blank-traffic).
    if auto_pull and not is_guest:
        try:
            from xlii.fabric import maybe_auto_pull

            maybe_auto_pull(cfg, console=console)
        except Exception as e:
            console.print(f"[yellow]warn:[/yellow] auto-pull skipped: {type(e).__name__}: {e}")

    # persona system prompt + recent turns → the agent's seed history (RP1), the
    # same pre-built history the interactive chat session captures as its base.
    if lean:
        # A narrow run (proposals/radio.md R4, the request line): one short
        # directive and the ask — no replayed turns, no role hat, no ledger,
        # no bearings. Live 2026-10-25: a four-hand request sent ~40k tokens
        # (the full charter, 20 turns, the house ledger) and took two minutes.
        from xlii.seat_run import narrow_palette_prompt

        profile = None
        history = [{"role": "system", "content": narrow_palette_prompt(lean, getattr(persona, "name", ""))}]
    elif is_guest:
        # Guest turns (speak-easy #88): never load earlier turns and never
        # save this turn into the agent's memory.
        profile = None
        history = [{"role": "system", "content": persona.system_prompt()}]
    else:
        profile = chat_profile(persona, project, seed_limit=CHAT_RECENT_TURNS)
        history, _total, _recent = seed_chat_history(profile, persona)
    if cancelled is not None and cancelled():
        return "(turn cancelled)"

    from xlii.persona import (
        GUEST_FOOTER,
        apply_hire_to_system_prompt,
        identity_addendum,
        limb_addendum,
        repair_stale_mojo_prompt,
        strip_known_system_footers,
    )

    repair_stale_mojo_prompt(persona)
    limb = limb_addendum(cfg)
    who = identity_addendum(persona, cfg)
    if history and history[0].get("role") == "system" and not lean:
        content = (strip_known_system_footers(history[0]["content"]) if is_guest
                   else apply_hire_to_system_prompt(history[0]["content"], hire))
        if who:
            content = content.rstrip() + "\n\n" + who
        if limb:
            content = content.rstrip() + "\n\n" + limb
        # A seat's ``role`` (roster.json) is the job hat layered on the base
        # persona voice — appended to the SYSTEM prompt (identity), not the user
        # message. This is what makes "seat = brain + palette + role" real: the
        # roster role finally shapes the turn instead of being dead metadata.
        role_hat = (seat_role or "").strip()
        if role_hat:
            content = content.rstrip() + "\n\n---\n\n" + role_hat
        if is_guest:
            content = content.rstrip() + GUEST_FOOTER      # last: over what the role says it holds
        history[0]["content"] = content

    turns_dir = getattr(getattr(profile, "memory", None), "turns_dir", None)
    if use_thread and history and history[0].get("role") == "system":
        # Seeded once from this same window; append-only after (a fresh
        # system message each turn: same bytes unless the persona changed).
        history = [history[0], *thread.prepare(history[1:], turns_dir)]
    else:
        use_thread = False

    extra = (desk_xli_dir,) if desk_xli_dir is not None else ()
    # Copy the desk's /tier pick. A fresh SessionState defaults to ``auto``,
    # which routes short [M] turns onto the economy/build model and ignores
    # the Face chrome the user just set.
    agent = Agent(pool=pool, project=project, cfg=cfg, console=console, history=history,
                  chat_backend=chat_backend,
                  session=SessionState.from_flat(
                      yolo=yolo, conversational=True, outbox_dir=outbox_dir,
                      plugin_xli_dirs=extra, chat_tier=chat_tier, hire=hire))
    if lean and getattr(agent, "session", None) is not None:
        agent.session.lean = True      # a narrow run mounts no tool guidance (tool-guidance T0)
    if use_thread:
        # the thread's replay store (P2b-2): its kept rounds' thinking rides
        # back on every talk turn, whatever backend instance speaks
        agent.thinking_replay = thread.replay
    if seat_model:
        agent.model_override = seat_model
    if asked_tier:
        _seat_tier.apply_seat_tier(agent, cfg, asked_tier)
    # Subscribe the persona loadout's ``plugins:`` — a seat driving a plugin
    # (Newton → jev) declares it in its persona loadout, but a fresh house/one-
    # shot session has no plugins.txt so live_subscriptions would find none. Feed
    # them in directly so plugin_call can actually reach them.
    try:
        from xlii.seat_room import parse_loadout_plugins

        _loadout = persona.loadout() if hasattr(persona, "loadout") else {}
        _ids = parse_loadout_plugins(_loadout)
        if _ids:
            agent.session.extra_subscriptions = _ids
    except Exception:
        pass  # a malformed loadout or a seat without one leaves extra_subscriptions unset — the reply still runs
    # The ambient as named parts: fused into the message on a fresh one-shot
    # (byte-for-byte as before), tail sections on a talk thread.
    ambient = TurnAmbient.of("" if lean else ambient_context)
    # Live plugin-auth bearings ride the ambient (never the turn store): a
    # seat's seeded history can carry a stale "blocked — key unset" verdict
    # past the store that fixed it (the 2026-09-20 newton loop). The check of
    # NOW must outrank the memory of THEN. Loadout-subscribed plugins only —
    # the desk/plugins.txt path has its own pane for this.
    _card_key_states: dict[str, str] = {}
    try:
        from xlii.plugin_form import auth_bearings_with_states

        _bearings, _card_key_states = auth_bearings_with_states(
            [] if is_guest else list(getattr(agent.session, "extra_subscriptions", None) or [])
        )
        if not lean:
            ambient.add("plugin auth", _bearings)
    except Exception:
        pass  # auth bearings are ambient decoration; an unreadable key slot must not cost the reply
    if xai_clients is not None:
        agent.xai_clients = xai_clients
    if _is_seat and not str(getattr(agent.session, "seat_name", "") or ""):
        # A roster seat's one-shot (`xlii ask --persona`, the daemon, face talk,
        # a remote door) is that seat's hands: its tools and the instrument door
        # read seat_name (seat_caps.turn_seat) — left blank, it would play as the
        # owner and open every seat's area (seal review 2026-10-16, H2).
        from xlii.roster import _seat_for

        _seat = _seat_for(_seat_name, None)
        if _seat is not None:
            agent.session.seat_name = _seat.name
    if on_agent is not None:
        # Hand the transient agent to the caller BEFORE the turn — a live
        # surface (the face server) routes its cancel button here, since this
        # agent exists only for the duration of this call.
        on_agent(agent)
    # Opening shop (xlii.opening_shop): a SEAT run — a front-door handoff or a
    # house ticket, both carry ``seat_role`` — starts from the house ledger
    # (roster · gig providers · key state · allow · the seat's procedure),
    # re-derived from disk every run. Ambient, so the turn store never sees
    # it and /forget cannot lose it. Ground for the model, never a tool call.
    try:
        from xlii.opening_shop import ambient_for_seat_run

        if not lean:
            _extra = {"card_key_states": _card_key_states} if _card_key_states else {}
            ambient.add("house ledger", ambient_for_seat_run(
                seat_role,
                getattr(getattr(agent, "session", None), "seat_name", "") or getattr(persona, "name", ""),
                cfg,
                "",
                **_extra,
            ))
    except Exception:
        pass  # the ledger is ambient ground; an unreadable house must not cost the reply

    # The MODEL sees ambient + prompt; the turn store (below) sees only prompt.
    # ``tier_text`` keeps the chat-tier router honest too: it must classify the
    # RAW prompt, never the injected ambient (whose journal/wiki URLs read as a
    # fresh-data ask and mis-routed even a greeting into a heavy deep search).
    if use_thread:
        # The human message is what the owner typed; the ambient is tail
        # sections, recall capped (each one stays in the thread). The
        # history mark lasts as long as the row's cache_ttl.
        message = prompt
        agent.turn_ambient = cap_sections(ambient.sections())
        agent.history_ttl = getattr(chat_backend, "cache_ttl", None)
    else:
        fused = ambient.text()
        message = f"{fused}\n\n---\n\n{prompt}" if fused else prompt
    try:
        text, _dirty, _stats = agent.run_turn(message, attachments=attachments,
                                              tier_text=prompt, cancelled=cancelled)
    except Exception:
        if use_thread:
            thread.keep(agent.history)   # rolled back by the agent: the thread as it was
        raise
    except BaseException:
        if use_thread:
            thread.reset()               # an interrupt mid-turn: seed again next time
        raise
    _report_stats(on_stats, _stats)
    if not text:
        text = final_reply_from_history(agent.history)
    # The help seat steps up: a turn that ran out of tool steps before
    # answering continues once on the expert tier (chip + ledger: expert (auto)).
    if (_seat_tier.steps_up(_seat_name) and seat_model
            and not (cancelled is not None and cancelled())):
        def _rerun(msg: str) -> str:
            again, _d, _s = agent.run_turn(msg, attachments=None, tier_text=prompt,
                                           cancelled=cancelled)
            _report_stats(on_stats, _s)
            return again or final_reply_from_history(agent.history)

        text = _seat_tier.maybe_step_up(agent, cfg, text, _rerun)
    if use_thread:
        thread.keep(agent.history)

    # F3 (the mojo write, journal-local-first): accrue the turn into the persona's
    # own memory so the next text recalls it — `recent_turns()` reads turn files
    # directly, so continuity is immediate with no index rebuild. Best-effort: a
    # persist failure must never swallow a reply the user already earned.
    if persist and not is_guest and profile is not None:
        before = turn_names(turns_dir) if use_thread else None
        try:
            dirty = profile.memory.persist(agent.history, prompt, set())
        except Exception as e:
            console.print(f"ask: (memory not saved: {type(e).__name__}: {e})")
            dirty = set()
        if use_thread:
            thread.note_written(turns_dir, before)   # its own turn: never folded in again

        # The HOLE's own tape (tape-coherency, 2026-09-20): also write the turn to
        # the desk's ``<project>/.xlii/turns/`` when talking INSIDE a real project
        # desk, so that project's face tape is coherent on the next visit — the
        # persona persist above stays the searchable cross-project MEMORY (Mojo's
        # search_project), this is the per-project VIEW. A ``chat/<name>`` persona
        # island is its own store already (desk == persona), so skip it there.
        _persist_desk_turn(desk_project, prompt, text, agent=agent)

        # F3, the CENTER's half ("drain from the throne"): archive the accrued
        # turn to the persona's SHARED remote Collection, so every OTHER surface
        # recalls it (the mojo travels). Fires ONLY on a body that holds a mgmt
        # key: `ensure_persona_project` opened a Collection-backed project exactly
        # then, so `end_of_turn_sync` reconciles on the center and no-ops on a
        # keyless node. `/mojo` in the REPL passes drain=False — accrue locally,
        # let the persona project's normal sync lifecycle push it.
        if drain:
            from types import SimpleNamespace

            from xlii.sync import end_of_turn_sync
            end_of_turn_sync(
                SimpleNamespace(project=project, cfg=cfg, pool=pool, console=console,
                                no_sync=no_sync),
                dirty,
            )

        try:
            from xlii.bearings import stamp_last_turn

            stamp_last_turn(
                profile.memory.turns_dir,
                cfg=cfg,
                surface=surface,
                desk=getattr(agent, "lab_project", None),
            )
        except Exception:
            pass  # the last-turn stamp is bookkeeping; the reply already reached the owner

    return text or ""


def _persist_desk_turn(desk_project, prompt: str, text: str, *, agent=None) -> None:
    """Write the talk turn to the DESK's own hole tape (``hole_tape_dir``) — the
    per-project VIEW — when talking inside a real project.

    The persona-MEMORY persist (search_project recall across every hole) already
    happened above; this is the coherent view for the next visit to THIS hole.

    If the turn SWITCHED projects mid-flight (Mojo called join_project), the reply
    is the "sticky note" that belongs on the ARRIVAL tape — so prefer the agent's
    LIVE desk after the turn (``agent.lab_project``) over the pre-turn
    ``desk_project``. That lands "switched — what next?" on the project you're now
    in, where the face reseeds from, instead of the one you left.

    ``hole_tape_dir`` returns None for a persona island / unbound desk (nothing
    extra to write). Best-effort: a failure here never costs the reply.
    """
    try:
        from xlii.project_paths import hole_tape_dir
        from xlii.transcript import write_turn

        arrival = getattr(agent, "lab_project", None) if agent is not None else None
        tape = hole_tape_dir(arrival) or hole_tape_dir(desk_project)
        if tape is None:
            return
        from xlii.action_claims import record_sections

        write_turn(tape, prompt, text,
                   **record_sections(getattr(agent, "history", None) or []))
    except Exception:
        pass  # the desk tape write is best-effort; the reply already reached the owner


def _outbox_dir(args) -> Path | None:
    """The --outbox delivery dir as a Path (created if missing), else None.

    Creating it here is caller-friendliness for scripts; the daemon always
    hands over a dir it already made (and owns the cleanup)."""
    raw = (getattr(args, "outbox", None) or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"ask: --outbox unusable ({e}); continuing without delivery", file=sys.stderr)
        return None
    return p


def _resolve_voice(prompt: str, attachments, *, cfg, pool, ui, heard: list | None = None):
    """Voice-in: transcribe audio attachments; the transcript becomes the message.

    A voice note isn't an attachment to look at — it IS the user talking. Each
    audio attachment is transcribed by ``xlii/stt.py`` (xAI, Gemini or a local
    Whisper — ``stt.engine``, auto by default): with
    no real caption (empty, or the media-in default "look at it" prompt) the
    transcript REPLACES the prompt; with a caption it is appended as a labeled
    block. Transcribed audio is dropped from the attachment list (it would only
    add a useless ``[attachment]`` note); an audio file that fails to transcribe
    stays attached and the turn proceeds — never sink a reply over STT.
    Non-audio attachments and plain text turns pass through byte-identical.

    ``heard`` (optional) collects one line per audio attachment — the transcript,
    or why it failed — for :func:`_voice_echo` to put above the reply."""
    if not attachments:
        return prompt, attachments
    from xlii import stt
    audio = [a for a in attachments if stt.is_audio(a)]
    if not audio:
        return prompt, attachments
    rest = [a for a in attachments if not stt.is_audio(a)]

    # The xAI key when the house has one; with none, stt's auto engine goes on
    # to the Gemini key or a local Whisper (antigravity-google-parity §3.1).
    try:
        xai_key = _raw_api_key(cfg, pool)
    except Exception:  # noqa: BLE001 — no xAI key: another engine may be ready
        xai_key = ""
    opts = stt.settings(cfg)
    transcripts: list[str] = []
    for a in audio:
        try:
            transcripts.append(
                stt.transcribe(a, api_key=xai_key, base_url=cfg.api_base_url(),
                               engine=opts["engine"], model=opts["model"],
                               whisper_model=opts["whisper_model"]))
            ui.print(f"[dim]voice note transcribed ({len(transcripts[-1])} chars)[/dim]")
            if heard is not None:
                heard.append(f'heard: "{transcripts[-1].strip()}"')
        except Exception as e:
            ui.print(f"[yellow]voice note not transcribed ({e}) — attached as a file[/yellow]")
            if heard is not None:
                heard.append(f"voice note not transcribed: {str(e).splitlines()[0][:160]}")
            rest.append(a)
    if not transcripts:
        return prompt, (rest or None)

    from xlii.media_in import DEFAULT_MEDIA_PROMPT
    voice = "\n".join(transcripts)
    stripped = (prompt or "").strip()
    # The [voice note] marker is load-bearing: without it the model has no idea
    # the text arrived as speech and may claim it "can't receive voice" — the
    # live failure mode of the first phone test. Marked, the persona knows it
    # HEARD this (and the marker persists honestly into memory).
    if not stripped or stripped == DEFAULT_MEDIA_PROMPT:
        prompt = f"[voice note] {voice}"                # the voice note IS the message
    else:
        prompt = f"{prompt}\n\n[voice note]\n{voice}"   # caption + spoken content
    return prompt, (rest or None)


def _voice_echo(heard: list, text: str) -> str:
    """The reply as the phone sees it: what was heard first, then the answer.

    A voice note leaves no text on the sender's screen, so the owner can't tell
    what the house understood unless it says so — every time, and when it failed."""
    if not heard:
        return text
    return "\n".join(heard) + "\n\n" + (text or "")


def _raw_api_key(cfg, pool) -> str:
    """The raw inference key for direct REST calls (the imagine-path precedent:
    the pool's primary chat client, else the first configured key pair)."""
    try:
        return pool.primary().chat.api_key
    except Exception:
        # No primary chat client in the pool -- fall through to the first configured key pair below.
        pass
    pairs = cfg.key_pairs()
    if pairs:
        return pairs[0].api_key
    raise RuntimeError("no xAI API key configured — run xlii setup")
