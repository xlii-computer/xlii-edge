"""Named model profiles — reasoning-efficiency presets (model-routing R1).

A profile is orchestrator / worker / chat / help model ids. Built-ins ship
with xlii; operators can extend or override via ``model_profiles`` in
config.json.
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.brains import LATEST, LATEST_BUILD, resolve_model
from xlii.config import GlobalConfig

_PROFILE_KEYS = ("orchestrator", "worker", "chat", "help")

# Built-in presets — user ``model_profiles`` entries merge on top (override per key).
# ``latest`` / ``latest-build`` are aliases (xlii.brains): the newest flagship and
# the newest grok-build in the live model list, so the presets never go stale.
BUILTIN_MODEL_PROFILES: dict[str, dict[str, str]] = {
    "build": {
        "orchestrator": LATEST_BUILD,
        "worker": LATEST_BUILD,
        "chat": LATEST,
        "help": LATEST_BUILD,
    },
    "reason": {
        "orchestrator": "grok-4.20-reasoning",
        "worker": LATEST_BUILD,
        "chat": "grok-4.20-reasoning",
        "help": LATEST_BUILD,
    },
    "economy": {
        "orchestrator": LATEST_BUILD,
        "worker": LATEST_BUILD,
        "chat": LATEST_BUILD,
        "help": LATEST_BUILD,
    },
    "vision": {
        "orchestrator": LATEST,
        "worker": LATEST_BUILD,
        "chat": LATEST,
        "help": LATEST_BUILD,
    },
}


def effective_model_profiles(cfg: Any) -> dict[str, dict[str, str]]:
    """Built-in presets merged with user-defined ``model_profiles`` from config."""
    out: dict[str, dict[str, str]] = {
        name: dict(spec) for name, spec in BUILTIN_MODEL_PROFILES.items()
    }
    user = getattr(cfg, "model_profiles", None) or {}
    if not isinstance(user, dict):
        return out
    for name, spec in user.items():
        if not isinstance(name, str) or not isinstance(spec, dict):
            continue
        merged = dict(out.get(name, {}))
        for key in _PROFILE_KEYS:
            val = spec.get(key)
            if isinstance(val, str) and val.strip():
                merged[key] = val.strip()
        if merged:
            out[name.strip()] = merged
    return out


def get_model_profile(cfg: Any, name: str) -> dict[str, str]:
    profiles = effective_model_profiles(cfg)
    key = name.strip()
    if key not in profiles:
        raise KeyError(key)
    return profiles[key]


def apply_model_profile(
    cfg: GlobalConfig,
    name: str,
    *,
    persist: bool = True,
) -> dict[str, str]:
    """Apply a named profile to ``cfg`` (all role slots). Optionally save."""
    prof = get_model_profile(cfg, name)
    if prof.get("orchestrator"):
        cfg.orchestrator_model = prof["orchestrator"]
    if prof.get("worker"):
        cfg.worker_model = prof["worker"]
    if prof.get("chat"):
        cfg.chat_model = prof["chat"]
    if prof.get("help"):
        cfg.help_model = prof["help"]
    if persist:
        cfg.save()
    return prof


def snapshot_cfg_models(cfg: Any) -> dict[str, Optional[str]]:
    """Capture role model fields for session-scoped restore."""
    return {
        "orchestrator_model": getattr(cfg, "orchestrator_model", None),
        "worker_model": getattr(cfg, "worker_model", None),
        "chat_model": getattr(cfg, "chat_model", None),
        "help_model": getattr(cfg, "help_model", None),
    }


def restore_cfg_models(cfg: Any, snap: dict[str, Optional[str]]) -> None:
    for key in ("orchestrator_model", "worker_model", "chat_model", "help_model"):
        if key in snap:
            setattr(cfg, key, snap[key])


def profile_matches_cfg(cfg: Any, name: str) -> bool:
    try:
        prof = get_model_profile(cfg, name)
    except KeyError:
        return False
    def _want(key: str) -> str:
        return resolve_model(prof.get(key) or "")

    if (
        cfg.get_model_for_role("orchestrator") != _want("orchestrator")
        or cfg.get_model_for_role("worker") != _want("worker")
        or cfg.get_model_for_role("chat") != _want("chat")
    ):
        return False
    # Older user profiles may omit help — only enforce when the profile sets it.
    if "help" in prof and cfg.get_model_for_role("help") != _want("help"):
        return False
    return True


def format_profile_line(name: str, prof: dict[str, str], *, active: bool = False) -> str:
    tag = " [cyan]← active[/cyan]" if active else ""
    help_bit = f"  help={prof.get('help', '?')}" if prof.get("help") else ""
    return (
        f"  · [bold]{name}[/bold]  "
        f"orch={prof.get('orchestrator', '?')}  "
        f"worker={prof.get('worker', '?')}  "
        f"chat={prof.get('chat', '?')}{help_bit}{tag}"
    )
