"""Install wizard kernel — plan + execute without TTY (``xlii onboard``).

The face in ``xlii/cmds/provision/onboard.py`` collects intent and answers;
this module turns them into a structured plan and runs existing primitives
(``team discover``, ``run_setup``, ``setup --provider``, doctor) in-process.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.bootstrap import DEFAULT_EXPIRE_DAYS, BootstrapError, MultipleTeamsError, run_setup
from xlii.config import GLOBAL_CONFIG_FILE, GlobalConfig, ProjectConfig

ONBOARD_VERSION = 2

MODE_INSTALL = "install"
MODE_SWITCH = "switch"
MODE_REPAIR = "repair"
MODE_UPDATE = "update"
MODE_LEAVE = "leave"

INTENT_XAI = "xai"
INTENT_FOREIGN = "foreign"
INTENT_LOCAL = "local"

STORAGE_COLLECTIONS = "collections"
STORAGE_LOCAL = "local"
STORAGE_PINECONE = "pinecone"

VALID_INTENTS = frozenset({INTENT_XAI, INTENT_FOREIGN, INTENT_LOCAL})
VALID_STORAGE = frozenset({STORAGE_COLLECTIONS, STORAGE_LOCAL, STORAGE_PINECONE})


@dataclass
class OnboardStep:
    """One executable step in an onboard plan."""

    kind: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class OnboardPlan:
    """Structured install-wizard plan — serializable for ``--dry-run --json``."""

    intent: str
    default_project_storage: str
    mode: str = MODE_INSTALL
    steps: list[OnboardStep] = field(default_factory=list)
    env_hints: list[str] = field(default_factory=list)
    doctor_online: bool = False
    onboard_meta: dict[str, Any] = field(default_factory=dict)
    repair: bool = False
    install_state: dict[str, Any] = field(default_factory=dict)
    launch: dict[str, Any] = field(default_factory=dict)
    leave_inventory: dict[str, Any] = field(default_factory=dict)
    project_actions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "intent": self.intent,
            "default_project_storage": self.default_project_storage,
            "doctor_online": self.doctor_online,
            "repair": self.repair,
            "env_hints": list(self.env_hints),
            "onboard_meta": dict(self.onboard_meta),
            "install_state": dict(self.install_state),
            "launch": dict(self.launch),
            "leave_inventory": dict(self.leave_inventory),
            "project_actions": list(self.project_actions),
            "steps": [{"kind": s.kind, "payload": dict(s.payload)} for s in self.steps],
        }


@dataclass
class OnboardResult:
    """Outcome of executing a plan."""

    exit_code: int
    plan: OnboardPlan
    doctor_problems: int = 0
    messages: list[str] = field(default_factory=list)
    blocked_on: str = ""          # "management_key" when the plan stopped on an absent or rejected one


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _mgmt_key_present(env: dict[str, str]) -> bool:
    """The management key is reachable: the vault's slot, or ``env``'s export."""
    from xlii.vault import management_key

    return bool(management_key(env).value)


def _provider_key_present(provider: str, env: dict[str, str]) -> bool:
    from xlii.chat_backend import GIG_PRESETS, gig_providers

    if provider in GIG_PRESETS:
        key_env = GIG_PRESETS[provider].get("api_key_env") or ""
        if key_env:
            return bool((env.get(key_env) or "").strip())
        return True
    try:
        cfg = GlobalConfig.load()
        prov = gig_providers(cfg).get(provider)
        if prov is None:
            return False
        if prov.key_optional:
            return True
        return bool((env.get(prov.api_key_env) or "").strip())
    except Exception:
        return False


def snapshot_install_state(cfg: GlobalConfig) -> dict[str, Any]:
    """Current install snapshot for switch preamble / leave inventory."""
    from pathlib import Path

    from xlii.chat_backend import home_is_xai, home_provider_name
    from xlii.launch import launch_spec
    from xlii.registry import REGISTRY_FILE, Registry
    from xlii.storage_backend import project_storage_kind

    counts = {"collections": 0, "local": 0, "pinecone": 0}
    projects: list[dict[str, Any]] = []
    for entry in Registry.load().entries:
        pc = ProjectConfig.load(Path(entry.path))
        if pc is None:
            continue
        kind = project_storage_kind(pc)
        counts[kind] = counts.get(kind, 0) + 1
        projects.append({"name": entry.name, "path": entry.path, "storage": kind})

    block = cfg.onboard or {}
    return {
        "brain": home_provider_name(cfg),
        "home_is_xai": home_is_xai(cfg),
        "key_count": len(cfg.key_pairs()),
        "default_storage": cfg.default_project_storage(),
        "onboard_completed_at": block.get("completed_at"),
        "onboard_intent": block.get("intent"),
        "launch": launch_spec(cfg),
        "project_counts": counts,
        "projects": projects,
        "config_file": str(GLOBAL_CONFIG_FILE),
        "registry_file": str(REGISTRY_FILE),
    }


def build_leave_inventory(cfg: GlobalConfig) -> dict[str, Any]:
    """Plan-only teardown inventory — no mutations."""
    from xlii.config import GLOBAL_CONFIG_DIR
    from xlii.launch import launch_argv, launch_spec
    from xlii.project_paths import xlii_user_root

    state = snapshot_install_state(cfg)
    personas_dir = xlii_user_root() / "personas"
    persona_count = len(list(personas_dir.glob("*.md"))) if personas_dir.is_dir() else 0
    spec = launch_spec(cfg)
    return {
        **state,
        "persona_count": persona_count,
        "config_dir": str(GLOBAL_CONFIG_DIR),
        "default_launch_argv": launch_argv(spec),
        "layers": [
            {"layer": "pip", "command": "pip uninstall xlii", "note": "removes the CLI package only"},
            {"layer": "config", "path": str(GLOBAL_CONFIG_FILE), "note": "install prefs, keys[], home — delete manually"},
            {"layer": "body", "path": str(xlii_user_root()), "note": "personas, chat state, scratch — yours to keep or rm -rf"},
            {"layer": "collections", "command": "xlii gc --dry-run", "note": "orphan xAI Collections only"},
            {"layer": "pinecone", "command": "xlii memory gc", "note": "namespaces tagged with this install_id"},
            {"layer": "nuclear", "command": "xlii destroy-all", "note": "human-only deny ladder — dry-run default"},
        ],
    }


def _merge_onboard_meta(cfg: GlobalConfig, patch: dict[str, Any]) -> dict[str, Any]:
    merged = dict(cfg.onboard or {})
    launch = dict(merged.get("launch") or {})
    if patch.get("launch"):
        launch.update(patch.pop("launch"))
    merged.update(patch)
    if launch:
        merged["launch"] = launch
    merged["version"] = ONBOARD_VERSION
    return merged


def plan_leave(*, cfg: Optional[GlobalConfig] = None) -> OnboardPlan:
    cfg = cfg or GlobalConfig.load()
    inv = build_leave_inventory(cfg)
    return OnboardPlan(
        mode=MODE_LEAVE,
        intent=str((cfg.onboard or {}).get("intent") or ""),
        default_project_storage=cfg.default_project_storage(),
        leave_inventory=inv,
        install_state=inv,
        steps=[OnboardStep("leave_print", {"inventory": inv})],
    )


def plan_update(*, cfg: Optional[GlobalConfig] = None, env: Optional[dict[str, str]] = None) -> OnboardPlan:
    cfg = cfg or GlobalConfig.load()
    del env  # accepted for signature parity with plan_first_run; the update plan reads cfg only
    meta = _merge_onboard_meta(
        cfg,
        {
            "completed_at": (cfg.onboard or {}).get("completed_at") or _now_iso(),
            "intent": (cfg.onboard or {}).get("intent") or INTENT_XAI,
            "default_project_storage": cfg.default_project_storage(),
            "update_checked_at": _now_iso(),
        },
    )
    steps = [
        OnboardStep("ensure_config"),
        OnboardStep("update_check", {}),
        OnboardStep("doctor", {"online": False}),
        OnboardStep("save_onboard_meta", {"meta": meta}),
    ]
    return OnboardPlan(
        mode=MODE_UPDATE,
        intent=str(meta.get("intent") or ""),
        default_project_storage=str(meta.get("default_project_storage") or STORAGE_LOCAL),
        steps=steps,
        onboard_meta=meta,
        install_state=snapshot_install_state(cfg),
    )


def plan_onboard(
    *,
    mode: str = MODE_INSTALL,
    intent: str,
    cfg: Optional[GlobalConfig] = None,
    env: Optional[dict[str, str]] = None,
    provider: str = "",
    model: str = "",
    storage: str = "",
    workers: int = 8,
    clear_keys: bool = False,
    repair: bool = False,
    journal: str = "",
    pinecone_index: str = "xlii",
    embedding_base_url: str = "https://api.openai.com/v1",
    embedding_key_env: str = "OPENAI_API_KEY",
    embedding_model: str = "text-embedding-3-small",
    embedding_dimension: int = 1536,
    pinecone_key_env: str = "PINECONE_API_KEY",
    launch: Optional[dict[str, Any]] = None,
    switch_brain: bool = True,
    switch_memory: bool = True,
    switch_launch: bool = False,
    project_actions: Optional[list[dict[str, Any]]] = None,
    system_brain: str = "",
) -> OnboardPlan:
    """Build an onboard plan from intent + answers — no TTY, no network."""
    cfg = cfg or GlobalConfig.load()
    env = dict(env if env is not None else os.environ)

    if repair or mode == MODE_REPAIR:
        mode = MODE_REPAIR
        repair = True
    elif mode == MODE_LEAVE:
        return plan_leave(cfg=cfg)
    elif mode == MODE_UPDATE:
        return plan_update(cfg=cfg, env=env)

    state = snapshot_install_state(cfg) if mode == MODE_SWITCH else {}
    project_actions = list(project_actions or [])
    launch_spec: dict[str, Any] = {}
    if launch:
        from xlii.launch import normalize_launch

        launch_spec = normalize_launch(launch)

    steps: list[OnboardStep] = []
    env_hints: list[str] = []
    doctor_online = False
    default_storage = cfg.default_project_storage()

    steps.append(OnboardStep("ensure_config"))

    if repair:
        meta = _merge_onboard_meta(
            cfg,
            {
                "completed_at": _now_iso(),
                "intent": (cfg.onboard or {}).get("intent") or INTENT_XAI,
                "default_project_storage": cfg.default_project_storage(),
            },
        )
        if _mgmt_key_present(env):
            steps.append(OnboardStep("require_mgmt_key"))
            if not (cfg.team_id or "").strip():
                steps.append(OnboardStep("team_discover", {"verify": True}))
            if clear_keys:
                steps.append(OnboardStep("clear_keys"))
            if clear_keys or len(cfg.key_pairs()) == 0:
                steps.append(
                    OnboardStep(
                        "setup_pool",
                        {"workers": workers, "force": bool(clear_keys)},
                    )
                )
        steps.append(OnboardStep("save_onboard_meta", {"meta": meta}))
        from xlii.chat_backend import home_is_xai

        if home_is_xai(cfg):
            steps.append(OnboardStep("companion", {"journal": journal}))
        doctor_online = (
            home_is_xai(cfg)
            or cfg.default_project_storage() in (STORAGE_COLLECTIONS, STORAGE_PINECONE)
        )
        steps.append(OnboardStep("doctor", {"online": doctor_online}))
        return OnboardPlan(
            mode=MODE_REPAIR,
            intent=meta["intent"],
            default_project_storage=meta["default_project_storage"],
            steps=steps,
            env_hints=env_hints,
            doctor_online=doctor_online,
            onboard_meta=_merge_onboard_meta(cfg, meta),
            repair=True,
            install_state=snapshot_install_state(cfg),
        )

    run_brain = mode != MODE_SWITCH or switch_brain
    run_memory = mode != MODE_SWITCH or switch_memory

    intent = (intent or "").strip().lower()
    if run_brain:
        if intent not in VALID_INTENTS:
            raise ValueError(f"unknown onboard intent {intent!r}")

        if intent == INTENT_XAI:
            if run_memory and storage:
                storage_val = storage.strip().lower()
                if storage_val in VALID_STORAGE:
                    default_storage = storage_val
            elif run_memory:
                default_storage = STORAGE_COLLECTIONS
            if run_brain:
                steps.append(OnboardStep("require_mgmt_key"))
                steps.append(OnboardStep("team_discover", {"verify": True}))
                if clear_keys:
                    steps.append(OnboardStep("clear_keys"))
                steps.append(
                    OnboardStep(
                        "setup_pool",
                        {"workers": max(1, int(workers)), "force": bool(clear_keys)},
                    )
                )
                # The brain itself moves back to xAI: minting the pool never
                # touched home.provider, so a switch from Claude left Claude
                # answering (brain-on-the-line H0).
                steps.append(OnboardStep("set_home", {"provider": "xai"}))
                doctor_online = True

        elif intent == INTENT_FOREIGN:
            name = (provider or "").strip()
            if not name:
                raise ValueError("foreign intent requires provider")
            if run_memory:
                default_storage = (storage or cfg.default_project_storage()).strip().lower()
            elif run_brain:
                default_storage = (storage or STORAGE_LOCAL).strip().lower()
            if default_storage not in VALID_STORAGE:
                raise ValueError(f"unknown storage {default_storage!r}")
            if run_memory and default_storage == STORAGE_PINECONE:
                steps.append(
                    OnboardStep(
                        "write_memory_blocks",
                        {
                            "pinecone": {
                                "index": pinecone_index,
                                "api_key_env": pinecone_key_env,
                            },
                            "embedding": {
                                "base_url": embedding_base_url,
                                "api_key_env": embedding_key_env,
                                "model": embedding_model,
                                "dimension": embedding_dimension,
                            },
                        },
                    )
                )
                env_hints.extend([
                    f"export {pinecone_key_env}=...",
                    f"export {embedding_key_env}=...",
                ])
                doctor_online = True
            if run_brain:
                steps.append(
                    OnboardStep(
                        "setup_provider",
                        {"provider": name, "model": (model or "").strip(), "journal": journal},
                    )
                )
                from xlii.chat_backend import GIG_PRESETS

                key_env = (GIG_PRESETS.get(name) or {}).get("api_key_env") or ""
                if key_env and not _provider_key_present(name, env):
                    env_hints.append(f"export {key_env}=...")

        elif intent == INTENT_LOCAL:
            default_storage = STORAGE_LOCAL
            steps.append(OnboardStep("check_ollama"))
            steps.append(
                OnboardStep(
                    "setup_provider",
                    {"provider": "ollama", "model": (model or "").strip(), "journal": journal},
                )
            )
    elif not intent:
        intent = str((cfg.onboard or {}).get("intent") or INTENT_XAI)

    if not run_brain and run_memory:
        if storage:
            storage_val = storage.strip().lower()
            if storage_val in VALID_STORAGE:
                default_storage = storage_val
        if default_storage == STORAGE_PINECONE and intent == INTENT_FOREIGN:
            if not any(s.kind == "write_memory_blocks" for s in steps):
                steps.append(
                    OnboardStep(
                        "write_memory_blocks",
                        {
                            "pinecone": {
                                "index": pinecone_index,
                                "api_key_env": pinecone_key_env,
                            },
                            "embedding": {
                                "base_url": embedding_base_url,
                                "api_key_env": embedding_key_env,
                                "model": embedding_model,
                                "dimension": embedding_dimension,
                            },
                        },
                    )
                )
                env_hints.extend([
                    f"export {pinecone_key_env}=...",
                    f"export {embedding_key_env}=...",
                ])
            doctor_online = True

    if run_memory and storage:
        storage_val = storage.strip().lower()
        if storage_val in VALID_STORAGE:
            default_storage = storage_val
            if storage_val in (STORAGE_COLLECTIONS, STORAGE_PINECONE):
                doctor_online = True

    for action in project_actions:
        steps.append(OnboardStep("project_resync", dict(action)))

    patch: dict[str, Any] = {
        "completed_at": _now_iso(),
        "intent": intent,
        "default_project_storage": default_storage,
    }
    if mode == MODE_SWITCH:
        patch["last_switch_at"] = patch["completed_at"]
    if switch_launch and launch_spec:
        patch["launch"] = launch_spec
    elif mode == MODE_INSTALL and launch_spec:
        patch["launch"] = launch_spec

    meta = _merge_onboard_meta(cfg, patch)
    steps.append(OnboardStep("save_onboard_meta", {"meta": meta}))

    # brains B1: the one choice for every system agent (Howie, Doctor, Stork,
    # the stock seats). Asked with the brain; changeable later in Config.
    if run_brain and (system_brain or "").strip():
        from xlii.brains import BrainError, parse_brain

        try:
            spec = parse_brain(system_brain).spec
        except BrainError as e:
            raise ValueError(str(e)) from None
        steps.append(OnboardStep("set_system_brain", {"brain": spec}))

    # Fresh installs get the discovery walk: what harnesses / gig keys / stock
    # agents are already here, and the door to each. Read-only — it surfaces,
    # the doors act. Skipped on switch/update (nothing new to discover).
    if mode == MODE_INSTALL:
        steps.append(OnboardStep("discover_agents", {}))

    if run_brain and intent == INTENT_XAI:
        steps.append(OnboardStep("companion", {"journal": journal}))
    steps.append(OnboardStep("doctor", {"online": doctor_online}))

    return OnboardPlan(
        mode=mode,
        intent=intent,
        default_project_storage=default_storage,
        steps=steps,
        env_hints=env_hints,
        doctor_online=doctor_online,
        onboard_meta=meta,
        repair=False,
        install_state=state,
        launch=launch_spec or dict((cfg.onboard or {}).get("launch") or {}),
        project_actions=project_actions,
    )


def write_env_example(hints: list[str], path: Optional[Path] = None) -> Optional[Path]:
    """Write commented env hints (mode 600). Returns path or None if empty."""
    if not hints:
        return None
    from xlii.config import GLOBAL_CONFIG_DIR

    dest = path or (GLOBAL_CONFIG_DIR / "onboard.env.example")
    lines = ["# Generated by xlii onboard — secrets stay env-only.", ""]
    for hint in hints:
        lines.append(hint if hint.startswith("#") else hint)
    lines.append("")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines))
    dest.chmod(0o600)
    return dest


@dataclass
class OnboardExecutor:
    """Injectable executor for tests — defaults call real provision paths."""

    emit: Callable[[str, dict[str, Any]], None] = field(default=lambda _k, _p: None)

    def ensure_config(self) -> GlobalConfig:
        if not GLOBAL_CONFIG_FILE.exists():
            GlobalConfig.write_template()
            self.emit("config_template", {"path": str(GLOBAL_CONFIG_FILE)})
        return GlobalConfig.load()

    def require_mgmt_key(self, cfg: GlobalConfig) -> None:
        """Present AND accepted by xAI — before `clear_keys` can empty the pool
        on the word of a key the console deleted (2026-11-15)."""
        from xlii.bootstrap import check_management_key

        check_management_key(cfg)

    def team_discover(self, *, verify: bool, force: bool = False) -> int:
        from xlii.cmds.provision import team as team_mod

        return team_mod._team_discover(GlobalConfig.load(), force=force, verify=verify)

    def clear_keys(self) -> None:
        cfg = GlobalConfig.load()
        cfg.keys = []
        cfg.save()
        self.emit("keys_cleared", {})

    def setup_pool(self, *, workers: int, force: bool) -> int:
        from xlii.cmds.provision.setup import _render_setup_event

        cfg = GlobalConfig.load()
        try:
            return run_setup(
                cfg,
                workers=workers,
                expire_days=DEFAULT_EXPIRE_DAYS,
                force=force,
                on_event=_render_setup_event,
            )
        except MultipleTeamsError:
            raise
        except BootstrapError as e:
            self.emit("setup_error", {"error": str(e)})
            return 1

    def set_home(self, *, provider: str) -> list[str]:
        from xlii.home_brain import set_home

        cfg = GlobalConfig.load()
        diff = set_home(cfg, provider, require_key=False)
        if diff.changed:
            cfg.save()
        return list(diff.notes)

    def setup_provider(self, *, provider: str, model: str, journal: str = "") -> int:
        from xlii.cmds.provision.setup import _setup_with_provider

        cfg = GlobalConfig.load()
        return _setup_with_provider(cfg, provider, model=model, journal=journal)

    def write_memory_blocks(self, blocks: dict[str, Any]) -> None:
        cfg = GlobalConfig.load()
        mem = dict(cfg.memory or {})
        if blocks.get("pinecone"):
            mem["pinecone"] = dict(blocks["pinecone"])
        if blocks.get("embedding"):
            mem["embedding"] = dict(blocks["embedding"])
        cfg.memory = mem
        cfg.save()
        self.emit("memory_written", {})

    def set_system_brain(self, brain: str) -> None:
        cfg = GlobalConfig.load()
        cfg.system_brain = brain
        cfg.save()

    def save_onboard_meta(self, meta: dict[str, Any]) -> None:
        cfg = GlobalConfig.load()
        cfg.onboard = _merge_onboard_meta(cfg, dict(meta))
        cfg.save()
        self.emit("onboard_saved", cfg.onboard)

    def project_resync(self, *, path: str, target_storage: str, dry_run: bool = False) -> int:
        from xlii.client import Clients, MissingCredentials
        from xlii.storage_backend import project_needs_xai_management
        from xlii.sync import sync_project

        root = Path(path).expanduser().resolve()
        project = ProjectConfig.load(root)
        if project is None:
            self.emit("project_missing", {"path": str(root)})
            return 1
        target = (target_storage or "").strip().lower()
        if target not in VALID_STORAGE:
            self.emit("project_bad_storage", {"storage": target_storage})
            return 1
        cfg = GlobalConfig.load()
        clients = None
        if project_needs_xai_management(project) or target == STORAGE_COLLECTIONS:
            try:
                clients = Clients.from_config(cfg)
            except MissingCredentials as e:
                self.emit("project_sync_skip", {"path": str(root), "error": str(e)})
                return 1
        if target == STORAGE_LOCAL:
            if not dry_run:
                project.storage = target
                project.local_only = True
                project.save()
            self.emit("project_local", {"path": str(root)})
            return 0
        stats = sync_project(clients, project, cfg, dry_run=dry_run)
        if not dry_run:
            project.storage = target
            project.local_only = False
            project.save()
        self.emit("project_synced", {"path": str(root), "summary": stats.summary(), "dry_run": dry_run})
        return 0

    def leave_print(self, inventory: dict[str, Any]) -> int:
        from xlii.ui import console

        console.print("\n[bold]Leave / teardown inventory[/bold] [dim](plan only — nothing deleted)[/dim]")
        console.print(
            f"  brain [cyan]{inventory.get('brain')}[/cyan] · "
            f"keys {inventory.get('key_count')} · "
            f"projects {sum((inventory.get('project_counts') or {}).values())}"
        )
        console.print(
            f"  default launch: [cyan]{' '.join(inventory.get('default_launch_argv') or [])}[/cyan]"
        )
        console.print("\n[bold]Layers[/bold] [dim](run manually when you mean it)[/dim]")
        for layer in inventory.get("layers") or []:
            cmd = layer.get("command") or layer.get("path") or ""
            note = layer.get("note") or ""
            console.print(f"  [cyan]{cmd}[/cyan]  [dim]{note}[/dim]")
        console.print(
            "\n[dim]Local project trees and .xlii/turns are yours — switching setup never "
            "requires deletion.[/dim]"
        )
        return 0

    def update_check(self) -> int:
        from xlii import __version__
        from xlii.ui import console

        console.print(f"[dim]installed[/dim] xlii {__version__}")
        try:
            import urllib.request

            with urllib.request.urlopen(
                "https://pypi.org/pypi/xlii/json", timeout=4
            ) as resp:
                data = json.loads(resp.read().decode())
            latest = (data.get("info") or {}).get("version") or "?"
            if latest != __version__:
                console.print(
                    f"[yellow]PyPI[/yellow] latest {latest} — "
                    f"[dim]upgrade:[/dim] [cyan]pip install -U 'xlii[web,tui]'[/cyan]"
                )
            else:
                console.print("[green]✓[/green] matches PyPI")
        except Exception as e:
            console.print(f"[dim]PyPI check skipped ({e})[/dim]")
        block = dict((GlobalConfig.load().onboard or {}).get("launch") or {})
        face = block.get("face") or "tauri"
        if face == "tui":
            try:
                import textual  # noqa: F401
            except ImportError:
                console.print("[yellow]launch face=tui but [tui] extra not installed[/yellow]")
        return 0

    def companion(self, *, journal: str) -> int:
        from xlii.cmds.provision.setup import _setup_finish

        cfg = GlobalConfig.load()
        from xlii.chat_backend import home_is_xai

        return _setup_finish(
            cfg,
            __import__("xlii.ui", fromlist=["console"]).console,
            journal=journal,
            foreign_home=not home_is_xai(cfg),
        )

    def check_ollama(self) -> int:
        import urllib.error
        import urllib.request

        url = "http://127.0.0.1:11434/api/tags"
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                resp.read(64)
            self.emit("ollama_ok", {})
            return 0
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            self.emit("ollama_warn", {"error": str(e)})
            return 0

    def discover_agents(self) -> int:
        """Surface what this machine already has — harnesses, gig keys, stock
        agents — with the door to each. Read-only; failures never fail onboard."""
        try:
            from xlii.onboard_discover import discover, discovery_lines
            from xlii.ui import console

            d = discover()
            console.print("\n[bold]What's here[/bold] "
                          "[dim](and the door to it)[/dim]")
            for line in discovery_lines(d):
                console.print("  " + line if not line.startswith("  ") else line)
        except Exception as e:  # noqa: BLE001 — discovery is a courtesy, never a gate
            self.emit("discover_warn", {"error": str(e)})
        return 0

    def doctor(self, *, online: bool) -> int:
        import argparse

        from xlii.cmds.diag import run_doctor

        args = argparse.Namespace(online=online, migrate_legacy=False, dry_run=False)
        report = run_doctor(args)
        return report.exit_code


def execute_onboard(
    plan: OnboardPlan,
    *,
    dry_run: bool = False,
    executor: Optional[OnboardExecutor] = None,
) -> OnboardResult:
    """Run a plan. When ``dry_run``, return success without mutating."""
    if dry_run:
        return OnboardResult(exit_code=0, plan=plan)

    ex = executor or OnboardExecutor()
    messages: list[str] = []
    rc = 0

    for step in plan.steps:
        kind = step.kind
        payload = step.payload
        if kind == "ensure_config":
            ex.ensure_config()
        elif kind == "require_mgmt_key":
            try:
                ex.require_mgmt_key(GlobalConfig.load())
            except BootstrapError as e:
                messages.append(str(e))
                return OnboardResult(exit_code=1, plan=plan, messages=messages,
                                     blocked_on="management_key")
        elif kind == "team_discover":
            trc = ex.team_discover(
                verify=bool(payload.get("verify")),
                force=bool(payload.get("force")),
            )
            if trc != 0:
                return OnboardResult(exit_code=trc, plan=plan, messages=messages)
        elif kind == "clear_keys":
            ex.clear_keys()
        elif kind == "setup_pool":
            try:
                prc = ex.setup_pool(
                    workers=int(payload.get("workers", 8)),
                    force=bool(payload.get("force")),
                )
            except MultipleTeamsError:
                messages.append("multiple teams — run `xlii team set <uuid>`")
                return OnboardResult(exit_code=1, plan=plan, messages=messages)
            if prc != 0:
                return OnboardResult(exit_code=prc, plan=plan, messages=messages)
        elif kind == "set_home":
            messages.extend(ex.set_home(provider=str(payload["provider"])))
        elif kind == "setup_provider":
            prc = ex.setup_provider(
                provider=str(payload["provider"]),
                model=str(payload.get("model") or ""),
                journal=str(payload.get("journal") or ""),
            )
            if prc != 0:
                return OnboardResult(exit_code=prc, plan=plan, messages=messages)
        elif kind == "write_memory_blocks":
            ex.write_memory_blocks(payload)
        elif kind == "save_onboard_meta":
            ex.save_onboard_meta(dict(payload["meta"]))
        elif kind == "set_system_brain":
            ex.set_system_brain(str(payload.get("brain") or ""))
        elif kind == "companion":
            crc = ex.companion(journal=str(payload.get("journal") or ""))
            if crc != 0:
                rc = max(rc, crc)
        elif kind == "check_ollama":
            ex.check_ollama()
        elif kind == "discover_agents":
            ex.discover_agents()
        elif kind == "doctor":
            drc = ex.doctor(online=bool(payload.get("online")))
            if drc != 0:
                rc = max(rc, drc)
        elif kind == "project_resync":
            prc = ex.project_resync(
                path=str(payload.get("path") or ""),
                target_storage=str(payload.get("target_storage") or ""),
                dry_run=bool(payload.get("dry_run")),
            )
            if prc != 0:
                rc = max(rc, prc)
        elif kind == "leave_print":
            ex.leave_print(dict(payload.get("inventory") or {}))
        elif kind == "update_check":
            ex.update_check()
        else:
            messages.append(f"unknown step kind: {kind}")
            return OnboardResult(exit_code=1, plan=plan, messages=messages)

    if plan.env_hints:
        write_env_example(plan.env_hints)

    return OnboardResult(exit_code=rc, plan=plan, messages=messages)


def plan_to_json(plan: OnboardPlan) -> str:
    return json.dumps(plan.to_dict(), indent=2)
