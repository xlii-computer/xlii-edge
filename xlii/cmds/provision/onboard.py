"""Interactive install wizard (`xlii onboard`)."""

from __future__ import annotations

import argparse
import os

from xlii.chat_backend import GIG_PRESETS, home_is_xai
from xlii.config import GLOBAL_CONFIG_FILE, GlobalConfig
from xlii.launch import (
    DEFAULT_LAUNCH,
    FACE_TAURI,
    FACE_TUI,
    SESSION_CHAT,
    SESSION_CODE,
    SESSION_SCRATCH,
    launch_argv,
    launch_spec,
    normalize_launch,
)
from xlii.onboard import (
    INTENT_FOREIGN,
    INTENT_LOCAL,
    INTENT_XAI,
    MODE_INSTALL,
    MODE_LEAVE,
    MODE_REPAIR,
    MODE_SWITCH,
    MODE_UPDATE,
    STORAGE_LOCAL,
    STORAGE_PINECONE,
    OnboardResult,
    execute_onboard,
    plan_leave,
    plan_onboard,
    plan_to_json,
    plan_update,
    snapshot_install_state,
)
from xlii.ui import confirm, console, prompt

from rich.console import Console


class OnboardExit(Exception):
    """Rider chose done — exit without executing a plan."""


MODE_HOUSEKEEP = "housekeep"


def _recover_management_key(result: OnboardResult, plan) -> OnboardResult:
    """The plan stopped on an absent or rejected management key. At a terminal,
    say so, offer to store a new one now (input hidden, into the vault) and run
    the plan again once; anywhere else the message speaks for itself."""
    if result.blocked_on != "management_key" or not _is_interactive():
        return result
    for msg in result.messages:
        console.print(f"[red]{msg}[/red]")
    quiet = OnboardResult(exit_code=result.exit_code, plan=plan, messages=[], blocked_on=result.blocked_on)
    try:
        if not _prompt_yes_no("Store a new management key now (input hidden)?", default_no=True):
            return quiet
    except OnboardExit:
        return quiet
    from xlii.bootstrap import store_management_key_checked
    from xlii.cmds.provision.auth import _read_hidden, _say_store
    from xlii.vault import MGMT_VAULT_NS

    value = _read_hidden(f"xAI management key (stored in vault {MGMT_VAULT_NS}): ", face_door=False)
    if not value:
        return quiet
    try:
        stored, lines = store_management_key_checked(value)
    except Exception as e:  # noqa: BLE001 — the vault's own error, said plainly
        return OnboardResult(exit_code=1, plan=plan, messages=[f"could not store the management key: {e}"],
                             blocked_on=result.blocked_on)
    _say_store(stored, lines)
    if not stored:
        return quiet
    console.print("[dim]running the plan again[/dim]")
    return execute_onboard(plan)


def _is_interactive() -> bool:
    from xlii.console_prompt import stdio_is_tty

    return stdio_is_tty()


def _skip_confirm(args: argparse.Namespace) -> bool:
    return bool(args.dry_run or args.json)


def _explicit_mode(args: argparse.Namespace) -> str | None:
    """Mode from flags, or None when the lifecycle menu should ask."""
    if getattr(args, "leave", False):
        return MODE_LEAVE
    if getattr(args, "update", False):
        return MODE_UPDATE
    if getattr(args, "repair", False):
        return MODE_REPAIR
    if getattr(args, "switch", False):
        return MODE_SWITCH
    raw = (getattr(args, "mode", None) or "").strip().lower()
    if raw:
        return raw
    if getattr(args, "intent", None) and not getattr(args, "switch", False):
        # Non-interactive / CI path — bare --intent implies install.
        return MODE_INSTALL
    return None


def _wants_lifecycle_menu(args: argparse.Namespace) -> bool:
    if args.dry_run or args.json:
        return False
    if not _is_interactive():
        return False
    return _explicit_mode(args) is None


# The menu's first-time setup (owner, 2026-10-27: "the '/onboard' and cli
# onboard are different"): the interview, as /onboard runs it. The older
# install flow stays on its flags (--intent, --provider, …) for scripts.
MODE_INTERVIEW = "interview"


def _lifecycle_menu(state: dict) -> str | None:
    """Top-level onboard menu. Returns mode id, or None for done."""
    _print_install_state(state)
    console.print("\n[bold]xlii onboard[/bold] [dim]— lifecycle wizard[/dim]")
    console.print("  [cyan]1[/cyan]  first-time setup — the interview (the same as /onboard)")
    console.print("  [cyan]2[/cyan]  switch brain, memory, or launch")
    console.print("  [cyan]3[/cyan]  repair keys & team")
    console.print("  [cyan]4[/cyan]  check updates & doctor")
    console.print("  [cyan]5[/cyan]  leave inventory (teardown map)")
    console.print("  [cyan]6[/cyan]  housekeep — tidy this machine")
    console.print("  [cyan]0[/cyan]  done")
    try:
        choice = (console.input("\nchoice [0-6]: ") or "").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if choice in ("0", "q", "quit", ""):
        return None
    return {
        "1": MODE_INTERVIEW,
        "2": MODE_SWITCH,
        "3": MODE_REPAIR,
        "4": MODE_UPDATE,
        "5": MODE_LEAVE,
        "6": MODE_HOUSEKEEP,
    }.get(choice)


def _prompt_choice(
    prompt_text: str,
    choices: list[tuple[str, str]],
    *,
    default: str = "",
    allow_done: bool = True,
) -> str:
    console.print(f"\n[bold]{prompt_text}[/bold]")
    if allow_done:
        console.print("  [cyan]0[/cyan]) done — exit without changes")
    for i, (_cid, label) in enumerate(choices, 1):
        console.print(f"  [cyan]{i}[/cyan]) {label}")
    default_idx = next((i for i, (cid, _) in enumerate(choices, 1) if cid == default), 0)
    hint = f" [{default_idx}]" if default_idx else ""
    while True:
        try:
            raw = prompt(f"Choice{hint}: ").strip()
        except (EOFError, KeyboardInterrupt):
            raise OnboardExit() from None
        if allow_done and raw in ("0", "q", "quit"):
            raise OnboardExit()
        if not raw and default_idx:
            return default
        if raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= len(choices):
                return choices[idx - 1][0]
        console.print("[yellow]pick a number from the list (0 = done)[/yellow]")


def _prompt_yes_no(question: str, *, default_no: bool = True) -> bool:
    suffix = " [y/N]" if default_no else " [Y/n]"
    try:
        raw = prompt(f"{question}{suffix} [dim](q = done)[/dim]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        raise OnboardExit() from None
    if raw in ("q", "quit"):
        raise OnboardExit()
    if not raw:
        return not default_no
    return raw in ("y", "yes")


def _prompt_int(question: str, *, default: int, minimum: int = 1) -> int:
    try:
        raw = prompt(f"{question} [{default}] [dim](q = done)[/dim]: ").strip()
    except (EOFError, KeyboardInterrupt):
        raise OnboardExit() from None
    if raw.lower() in ("q", "quit"):
        raise OnboardExit()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, val)


def _prompt_line(question: str, *, default: str = "") -> str:
    try:
        raw = prompt(
            f"{question}{f' [{default}]' if default else ''} [dim](q = done)[/dim]: "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        raise OnboardExit() from None
    if raw.lower() in ("q", "quit"):
        raise OnboardExit()
    return raw or default


def _print_install_state(state: dict) -> None:
    counts = state.get("project_counts") or {}
    launch = state.get("launch") or {}
    console.print("\n[bold]Current install[/bold]")
    console.print(
        f"  brain     [cyan]{state.get('brain')}[/cyan] · "
        f"{state.get('key_count', 0)} chat key(s)"
    )
    console.print(
        f"  memory    default [cyan]{state.get('default_storage')}[/cyan] · "
        f"projects local={counts.get('local', 0)} "
        f"collections={counts.get('collections', 0)} "
        f"pinecone={counts.get('pinecone', 0)}"
    )
    if launch:
        console.print(f"  launch    [cyan]{' '.join(launch_argv(launch))}[/cyan]")
    try:
        from xlii.vault import admin_secret_is_set

        admin = "set" if admin_secret_is_set() else "not set · /admin set-key"
    except Exception:
        admin = "unknown"
    console.print(f"  admin     [cyan]{admin}[/cyan]")
    if state.get("onboard_completed_at"):
        console.print(
            f"  onboard   {state.get('onboard_completed_at')} · "
            f"intent {state.get('onboard_intent')}"
        )


def _maybe_offer_admin_secret(mode: str, args: argparse.Namespace) -> None:
    """Install-time bootstrap of the elevation gate (/admin).

    The secret NEVER rides the plan — plans serialize (``--json`` /
    ``--dry-run``). Offered only on a fresh interactive install; every other
    install path gets one dim pointer at ``/admin set-key`` so the privilege
    axis is named up front instead of discovered cold at first daemon launch.
    """
    if mode != MODE_INSTALL or getattr(args, "dry_run", False):
        return
    try:
        from xlii.vault import admin_secret_is_set, set_admin_secret

        if admin_secret_is_set():
            return
    except Exception:
        return
    if not _is_interactive():
        if not getattr(args, "json", False):
            console.print(
                "[dim]admin secret not set — elevated commands and daemon "
                "launch stay locked; set it with[/dim] [cyan]/admin set-key[/cyan]"
            )
        return
    console.print(
        "\n[bold]Admin secret[/bold] — one passphrase for the privilege axis: "
        "[cyan]/admin unlock[/cyan] elevates capability-gated commands, and "
        "the same secret authorizes the XMPP daemon launch."
    )
    if not _prompt_yes_no("Set the admin secret now?", default_no=False):
        console.print("[dim]later:[/dim] [cyan]/admin set-key[/cyan]")
        return
    import getpass

    secret = (getpass.getpass("admin secret: ") or "").strip()
    if not secret:
        console.print("[dim]empty — later:[/dim] [cyan]/admin set-key[/cyan]")
        return
    again = (getpass.getpass("again: ") or "").strip()
    if secret != again:
        console.print(
            "[yellow]didn't match[/yellow] — [dim]later:[/dim] [cyan]/admin set-key[/cyan]"
        )
        return
    set_admin_secret(secret)
    console.print(
        "[green]✓[/green] admin secret set — [cyan]/admin unlock[/cyan] "
        "elevates a session"
    )


def _explain_choice(key: str) -> None:
    """Print one of the three choices before its question: what it decides,
    the trade, and the command that changes it later (brain-on-the-line H2)."""
    from rich.markup import escape

    from xlii.home_brain import choice_lines

    head, trade, later = choice_lines(key)
    console.print(f"\n[bold]{escape(head)}[/bold]")
    console.print(f"[dim]{escape(trade)}[/dim]")
    console.print(f"[dim]{escape(later)}[/dim]")


def _intent_menu() -> str:
    _explain_choice("brain")
    return _prompt_choice(
        "How do you plan to use xlii?",
        [
            (INTENT_XAI, "Grok / xAI home — Collections, swarm, Live Search"),
            (INTENT_FOREIGN, "Another API as home — Claude (native), Gemini, Kimi, OpenAI, …"),
            (INTENT_LOCAL, "Local / offline — Ollama on this machine"),
        ],
        default=INTENT_XAI,
    )


def _launch_menu(*, current: dict | None = None) -> dict:
    cur = dict(current or DEFAULT_LAUNCH)
    session = _prompt_choice(
        "Default session for bare `xlii`:",
        [
            (SESSION_SCRATCH, "Home / roam (scratch)"),
            (SESSION_CHAT, "Talk (chat / mojo)"),
            (SESSION_CODE, "Lab in cwd (code)"),
        ],
        default=str(cur.get("session") or SESSION_SCRATCH),
    )
    face = _prompt_choice(
        "Default surface:",
        [
            (FACE_TAURI, "Desktop face (Tauri) — recommended"),
            (FACE_TUI, "Full-screen terminal (Textual)"),
            ("repl", "Inline terminal REPL"),
        ],
        default=str(cur.get("face") or FACE_TAURI),
    )
    spec = {"session": session, "face": face}
    if session == SESSION_SCRATCH:
        target = _prompt_line(
            "Scratch target (home / here / name)",
            default=str(cur.get("scratch_target") or "home"),
        )
        spec["scratch_target"] = target or "home"
    if session == SESSION_CHAT:
        persona = _prompt_line(
            "Chat persona (empty = MRU)",
            default=str(cur.get("chat_persona") or ""),
        )
        spec["chat_persona"] = persona
    return normalize_launch(spec)


def _foreign_provider() -> tuple[str, str]:
    presets = sorted(GIG_PRESETS)
    choices = [
        (name, f"{name} — {GIG_PRESETS[name].get('note') or GIG_PRESETS[name].get('model')}")
        for name in presets
    ]
    provider = _prompt_choice("Pick your home provider preset:", choices, default="kimi")
    model = _prompt_line("Model override (empty = preset default)", default="")
    return provider, model


def _foreign_storage() -> str:
    _explain_choice("memory")
    return _prompt_choice(
        "Memory for new projects:",
        [
            (STORAGE_LOCAL, "Local FTS only (offline floor, no extra keys)"),
            (STORAGE_PINECONE, "Pinecone (shared remote RAG)"),
        ],
        default=STORAGE_LOCAL,
    )


def _pinecone_answers() -> dict:
    console.print(
        "\n[dim]Pinecone writes structure only — secrets stay in env. "
        "Chat key ≠ embedding key.[/dim]"
    )
    return {
        "pinecone_index": _prompt_line("Pinecone index name", default="xlii"),
        "pinecone_key_env": "PINECONE_API_KEY",
        "embedding_base_url": _prompt_line(
            "Embedding API base URL (OpenAI-compat)",
            default="https://api.openai.com/v1",
        ),
        "embedding_key_env": _prompt_line("Embedding key env var", default="OPENAI_API_KEY"),
        "embedding_model": _prompt_line("Embedding model", default="text-embedding-3-small"),
        "embedding_dimension": int(_prompt_line("Embedding dimension", default="1536") or "1536"),
    }


def _collect_switch_sections(args: argparse.Namespace, state: dict) -> dict:
    if not _is_interactive():
        return {
            "switch_brain": bool(args.intent or args.provider),
            "switch_memory": bool(getattr(args, "storage", None)),
            "switch_launch": bool(
                getattr(args, "launch_session", None) or getattr(args, "launch_face", None)
            ),
        }
    _print_install_state(state)
    console.print(
        "\n[dim]Local files stay on disk — switching re-points brain/memory mirrors, "
        "not vector migration.[/dim]"
    )
    return {
        "switch_brain": _prompt_yes_no("Change brain (orchestrator home)?", default_no=True),
        "switch_memory": _prompt_yes_no("Change default memory for new projects?", default_no=True),
        "switch_launch": _prompt_yes_no("Change bare `xlii` launch surface?", default_no=True),
    }


def _system_brain_answer(args: argparse.Namespace, intent: str) -> str:
    """The system agents' standard brain — one choice for all of them."""
    flag = (getattr(args, "system_brain", None) or "").strip()
    if flag:
        return flag
    default = "model:latest" if intent == INTENT_XAI else "home"
    if not _is_interactive():
        return default
    from xlii.brains import is_brain

    while True:
        ans = _prompt_line(
            "System agents' brain (Howie, Doctor, Stork, the stock seats) — "
            "model:<id> · model:latest · gig:<provider> · home",
            default=default,
        )
        if is_brain(ans) and ans != "pool":
            return ans
        console.print(f"[red]{ans!r} is not a brain[/red]")


def _collect_answers(args: argparse.Namespace, *, forced_mode: str | None = None) -> dict:
    mode = forced_mode or _explicit_mode(args) or MODE_INSTALL

    if mode == MODE_LEAVE:
        return {"mode": MODE_LEAVE}
    if mode == MODE_UPDATE:
        return {"mode": MODE_UPDATE}

    cfg = GlobalConfig.load()
    state = snapshot_install_state(cfg)

    if mode == MODE_REPAIR:
        clear_keys = bool(args.clear_keys)
        if _is_interactive() and len(cfg.key_pairs()) > 0 and not args.clear_keys:
            clear_keys = _prompt_yes_no(
                f"Found {len(cfg.key_pairs())} cached chat key(s). Replace all?",
                default_no=True,
            )
        return {
            "mode": MODE_REPAIR,
            "intent": (cfg.onboard or {}).get("intent") or INTENT_XAI,
            "repair": True,
            "clear_keys": clear_keys,
            "workers": int(getattr(args, "workers", 8) or 8),
            "journal": str(getattr(args, "journal", "") or ""),
        }

    switch_flags = {"switch_brain": True, "switch_memory": True, "switch_launch": False}
    if mode == MODE_SWITCH:
        switch_flags = _collect_switch_sections(args, state)
        if not any(switch_flags.values()) and _is_interactive():
            console.print("[dim]nothing selected — no changes[/dim]")
            raise OnboardExit()

    intent = (getattr(args, "intent", None) or "").strip().lower()
    if switch_flags.get("switch_brain") or mode == MODE_INSTALL:
        if not intent:
            if not _is_interactive():
                console.print("[red]onboard requires a TTY or --intent[/red]")
                raise SystemExit(1)
            intent = _intent_menu()
    else:
        intent = str((cfg.onboard or {}).get("intent") or INTENT_XAI)

    answers: dict = {
        "mode": mode,
        "intent": intent,
        "repair": False,
        "workers": int(getattr(args, "workers", 8) or 8),
        "journal": str(getattr(args, "journal", "") or ""),
        "clear_keys": bool(getattr(args, "clear_keys", False)),
        **switch_flags,
        "project_actions": [],
    }

    if intent == INTENT_XAI and (mode == MODE_INSTALL or switch_flags.get("switch_brain")):
        from xlii.vault import MGMT_STORE_CMD, management_key

        if not management_key().value:
            console.print(
                "[red]no management key[/red] — not in the vault and "
                "XAI_MANAGEMENT_API_KEY is not set.\n"
                "[dim]Create a management key at console.x.ai, then store it "
                "(input hidden, encrypted at rest):[/dim]\n"
                f"  {MGMT_STORE_CMD}"
            )
            raise SystemExit(1)
        if _is_interactive() and len(cfg.key_pairs()) > 0 and not answers["clear_keys"]:
            answers["clear_keys"] = _prompt_yes_no(
                f"Found {len(cfg.key_pairs())} cached key(s). Replace all?",
                default_no=True,
            )
        if _is_interactive() and mode == MODE_INSTALL:
            _explain_choice("scale")
            answers["workers"] = _prompt_int("Worker keys to mint", default=answers["workers"])
        if _is_interactive() and (mode == MODE_INSTALL or switch_flags.get("switch_memory")):
            _explain_choice("memory")
            ok = _prompt_yes_no(
                "New projects use xAI Collections (default memory)?",
                default_no=False,
            )
            answers["storage"] = "collections" if ok else STORAGE_LOCAL

    elif intent == INTENT_FOREIGN and (mode == MODE_INSTALL or switch_flags.get("switch_brain")):
        provider = (getattr(args, "provider", None) or "").strip()
        model = (getattr(args, "model", None) or "").strip()
        if not provider:
            if not _is_interactive():
                console.print("[red]foreign intent requires --provider[/red]")
                raise SystemExit(1)
            provider, model = _foreign_provider()
        answers["provider"] = provider
        answers["model"] = model
        storage = (getattr(args, "storage", None) or "").strip().lower()
        if (mode == MODE_INSTALL or switch_flags.get("switch_memory")) and not storage:
            storage = _foreign_storage() if _is_interactive() else STORAGE_LOCAL
        if storage:
            answers["storage"] = storage
        if storage == STORAGE_PINECONE:
            if _is_interactive():
                answers.update(_pinecone_answers())
            else:
                answers.update({
                    "pinecone_index": "xlii",
                    "pinecone_key_env": "PINECONE_API_KEY",
                    "embedding_base_url": "https://api.openai.com/v1",
                    "embedding_key_env": "OPENAI_API_KEY",
                    "embedding_model": "text-embedding-3-small",
                    "embedding_dimension": 1536,
                })
        key_env = GIG_PRESETS.get(provider, {}).get("api_key_env") or ""
        if key_env and not os.environ.get(key_env, "").strip():
            # Informational hint only — stderr keeps `--json` stdout machine-parseable.
            Console(stderr=True).print(
                f"[yellow]hint[/yellow] export your chat key before sessions:\n"
                f"  export {key_env}=..."
            )

    elif intent == INTENT_LOCAL and (mode == MODE_INSTALL or switch_flags.get("switch_brain")):
        answers["provider"] = "ollama"
        model = (getattr(args, "model", None) or "").strip()
        if _is_interactive() and not model:
            model = _prompt_line("Ollama model (empty = preset default)", default="")
        answers["model"] = model
        answers["storage"] = STORAGE_LOCAL

    elif switch_flags.get("switch_memory") and not answers.get("storage"):
        storage = (getattr(args, "storage", None) or "").strip().lower()
        if not storage and _is_interactive():
            answers["storage"] = _foreign_storage()
        elif storage:
            answers["storage"] = storage

    if mode == MODE_INSTALL or switch_flags.get("switch_brain"):
        answers["system_brain"] = _system_brain_answer(args, intent)

    launch_session = (getattr(args, "launch_session", None) or "").strip().lower()
    launch_face = (getattr(args, "launch_face", None) or "").strip().lower()
    want_launch = mode == MODE_INSTALL or switch_flags.get("switch_launch")
    if want_launch:
        if launch_session or launch_face:
            spec = dict(launch_spec(cfg))
            if launch_session:
                spec["session"] = launch_session
            if launch_face:
                spec["face"] = launch_face
            answers["launch"] = normalize_launch(spec)
            answers["switch_launch"] = True
        elif _is_interactive() and mode == MODE_INSTALL:
            if _prompt_yes_no("Set bare `xlii` to open your preferred surface now?", default_no=False):
                answers["launch"] = _launch_menu(current=launch_spec(cfg))
                answers["switch_launch"] = True
        elif _is_interactive() and mode == MODE_SWITCH and switch_flags.get("switch_launch"):
            answers["launch"] = _launch_menu(current=launch_spec(cfg))
            answers["switch_launch"] = True
        elif mode == MODE_INSTALL:
            answers["launch"] = dict(DEFAULT_LAUNCH)
            answers["switch_launch"] = True

    for raw in getattr(args, "resync_project", None) or []:
        if ":" not in raw:
            console.print(f"[red]invalid --resync-project {raw!r} (want PATH:storage)[/red]")
            raise SystemExit(1)
        path, target = raw.rsplit(":", 1)
        answers["project_actions"].append({
            "path": path.strip(),
            "target_storage": target.strip().lower(),
            "dry_run": bool(args.dry_run),
        })

    return answers


def cmd_onboard(args: argparse.Namespace) -> int:
    if getattr(args, "interview", False):
        # proposals/onboard-lifecycle.md P2: the interview (owner 2026-10-25)
        from xlii.onboard_card import CardRunner
        from xlii.onboard_interview import run

        if not _is_interactive():
            console.print("onboard --interview asks questions: run it in a terminal")
            return 2
        run(CardRunner(), cfg_load=GlobalConfig.load)
        return 0
    if getattr(args, "housekeep", False):
        from xlii.cmds.housekeep import cmd_housekeep

        return cmd_housekeep(argparse.Namespace(
            menu=True,
            scan=False,
            scan_yes=False,
            include_chat=False,
            prune_registry=False,
            forget=None,
            gc_dry_run=False,
            gc_yes=False,
            leave=False,
            doctor=False,
            online=False,
            dry_run=False,
            yes=False,
        ))

    non_interactive_ok = (
        args.dry_run or args.json or args.intent or args.repair
        or args.switch or args.leave or args.update
    )
    if not args.dry_run and not args.json and not _is_interactive() and not non_interactive_ok:
        console.print(
            "[red]onboard requires a TTY or pass --intent / --switch / --dry-run[/red]"
        )
        return 1

    if not GLOBAL_CONFIG_FILE.exists() and not args.dry_run and not args.leave:
        GlobalConfig.write_template()
        console.print(f"[green]✓[/green] wrote config template at {GLOBAL_CONFIG_FILE}")

    cfg = GlobalConfig.load()
    state = snapshot_install_state(cfg)

    while True:
        forced_mode = _explicit_mode(args)
        if _wants_lifecycle_menu(args):
            forced_mode = _lifecycle_menu(state)
            if forced_mode is None:
                console.print("[dim]onboard — no changes[/dim]")
                return 0
        if forced_mode == MODE_INTERVIEW:
            from xlii.onboard_card import CardRunner
            from xlii.onboard_interview import run

            run(CardRunner(), cfg_load=GlobalConfig.load)
            return 0
        if forced_mode == MODE_HOUSEKEEP:
            from xlii.cmds.housekeep import cmd_housekeep

            cmd_housekeep(argparse.Namespace(
                menu=True,
                scan=False,
                scan_yes=False,
                include_chat=False,
                prune_registry=False,
                forget=None,
                gc_dry_run=False,
                gc_yes=False,
                leave=False,
                doctor=False,
                online=False,
                dry_run=False,
                yes=False,
            ))
            continue

        try:
            answers = _collect_answers(args, forced_mode=forced_mode)
        except OnboardExit:
            console.print("[dim]onboard — no changes[/dim]")
            return 0
        break

    mode = answers.get("mode", MODE_INSTALL)

    if mode == MODE_LEAVE:
        plan = plan_leave()
        if args.dry_run:
            console.print(plan_to_json(plan) if args.json else "[dim]dry-run[/dim] leave inventory")
            return 0
        return execute_onboard(plan).exit_code

    if mode == MODE_UPDATE:
        plan = plan_update()
        if args.dry_run:
            console.print(plan_to_json(plan) if args.json else "[dim]dry-run[/dim] update")
            return 0
        return execute_onboard(plan).exit_code

    if (
        not answers.get("repair")
        and answers.get("intent") == INTENT_FOREIGN
        and answers.get("switch_brain", True)
        and not _skip_confirm(args)
    ):
        cfg = GlobalConfig.load()
        if home_is_xai(cfg) and _is_interactive():
            if not confirm("Set a foreign home (skips xAI key mint). Continue?", assume_yes=False):
                console.print("[yellow]onboard cancelled[/yellow]")
                return 1

    try:
        plan = plan_onboard(
            mode=mode,
            intent=str(answers.get("intent") or ""),
            env=dict(os.environ),
            provider=str(answers.get("provider") or ""),
            model=str(answers.get("model") or ""),
            storage=str(answers.get("storage") or ""),
            workers=int(answers.get("workers") or 8),
            clear_keys=bool(answers.get("clear_keys")),
            repair=bool(answers.get("repair")),
            journal=str(answers.get("journal") or ""),
            pinecone_index=str(answers.get("pinecone_index") or "xlii"),
            embedding_base_url=str(answers.get("embedding_base_url") or "https://api.openai.com/v1"),
            embedding_key_env=str(answers.get("embedding_key_env") or "OPENAI_API_KEY"),
            embedding_model=str(answers.get("embedding_model") or "text-embedding-3-small"),
            embedding_dimension=int(answers.get("embedding_dimension") or 1536),
            pinecone_key_env=str(answers.get("pinecone_key_env") or "PINECONE_API_KEY"),
            launch=answers.get("launch"),
            switch_brain=bool(answers.get("switch_brain", True)),
            switch_memory=bool(answers.get("switch_memory", True)),
            switch_launch=bool(answers.get("switch_launch")),
            project_actions=list(answers.get("project_actions") or []),
            system_brain=str(answers.get("system_brain") or ""),
        )
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        return 1

    if args.dry_run:
        console.print(plan_to_json(plan) if args.json else f"[dim]dry-run[/dim] {len(plan.steps)} steps")
        return 0

    if plan.env_hints:
        console.print("\n[bold]Add to your shell profile:[/bold]")
        for line in plan.env_hints:
            console.print(f"  [cyan]{line}[/cyan]")

    result = execute_onboard(plan, dry_run=bool(args.dry_run))
    result = _recover_management_key(result, plan)
    if result.messages:
        for msg in result.messages:
            console.print(f"[red]{msg}[/red]")

    if result.exit_code == 0:
        label = mode if mode != MODE_INSTALL else "onboard"
        console.print(
            f"\n[green]{label} complete[/green] — "
            f"memory default: [cyan]{plan.default_project_storage}[/cyan]"
        )
        if plan.launch:
            console.print(
                f"[dim]bare `xlii` →[/dim] [cyan]{' '.join(launch_argv(plan.launch))}[/cyan]"
            )
        elif mode == MODE_INSTALL:
            console.print("[dim]tip:[/dim] run [cyan]xlii onboard --switch[/cyan] to set bare `xlii` launch")
        _maybe_offer_admin_secret(mode, args)

    return result.exit_code
