"""Onboarding discovery — what this machine already has, and the doors to it.

The keys vector shipped the sockets (keys:// pane), the gig allow-list, and
the stock cast. This is the walk over them: at first run, probe what's
actually present — ACP harness binaries on PATH, gig presets, key slots,
installable stock agents — and report it with the offer, pointing at the
door that acts. **Read-only:** discovery never allows a gig, stores a key,
or installs a seat; it names what you could do and where. The doors
(``/gigwork allow``, the keyform, the stock-agent install) stay the single
mutating paths, so onboarding can't do anything you couldn't undo.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Discovery:
    harnesses: list[dict[str, Any]] = field(default_factory=list)   # ACP agents on PATH
    gigs: list[dict[str, Any]] = field(default_factory=list)        # presets + key state
    stock_agents: list[dict[str, Any]] = field(default_factory=list)  # installable cast
    keys_set: int = 0
    keys_total: int = 0

    @property
    def anything(self) -> bool:
        return bool(self.harnesses or self.gigs or self.stock_agents)


# ACP harnesses xlii can drive — probe the binary the driver would spawn
# (the same binaries xlii/harness/detect.py's HARNESS_SPECS name).
_HARNESS_BINARIES: dict[str, str] = {
    "cursor": "cursor-agent",
    "claude": "claude",
    "grok": "grok",
    "codex": "codex",
    "gemini": "gemini",
    "agy": "agy",
}


def _probe_harnesses() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for name, binary in _HARNESS_BINARIES.items():
        path = shutil.which(binary)
        if path:
            found.append({"name": name, "binary": binary, "path": path})
    return found


def _probe_gigs(cfg: Any) -> list[dict[str, Any]]:
    """Gig presets, each with whether its key is already reachable (vault or
    env) and whether it's on the allow-list. The offer is per-preset."""
    try:
        from xlii.chat_backend import (
            GIG_PRESETS,
            GIG_VAULT_NS,
            gig_allowlist,
            resolve_gig_key,
        )
    except Exception:  # noqa: BLE001 — no gig support: no gig discovery
        return []
    try:
        allowed = gig_allowlist(cfg)
    except Exception:  # noqa: BLE001
        allowed = set()
    out: list[dict[str, Any]] = []
    for name, preset in sorted(GIG_PRESETS.items()):
        env = str(preset.get("api_key_env") or "")
        key_optional = bool(preset.get("key_optional"))
        has_key = key_optional or (bool(resolve_gig_key(name, env)) if env else False)
        out.append({
            "name": name,
            "key_env": env,
            "has_key": has_key,
            "key_optional": key_optional,
            "allowed": name in allowed,
            "key_door": f"keyform://{GIG_VAULT_NS}/{env}" if env else "",
        })
    return out


def _probe_stock_agents() -> list[dict[str, Any]]:
    """The stock cast, each with whether it's already installed and what key
    slot (if any) it wants — so onboarding can pair 'you have this key' with
    'want the agent that uses it?'"""
    try:
        from xlii.roster import load_roster
        from xlii.stock_seats import STOCK_SEATS
    except Exception:  # noqa: BLE001
        return []
    try:
        installed = set(load_roster().seats)
    except Exception:  # noqa: BLE001
        installed = set()
    return [
        {
            "name": name,
            "tagline": spec.tagline,
            "installed": name in installed,
            "needs": list(spec.needs),
        }
        for name, spec in sorted(STOCK_SEATS.items())
    ]


def discover(cfg: Optional[Any] = None) -> Discovery:
    """Probe the machine. cfg optional — loaded if absent."""
    if cfg is None:
        try:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001
            cfg = None
    keys_set = keys_total = 0
    try:
        from xlii.key_slots import key_slots

        slots = key_slots(cfg)
        keys_total = len(slots)
        keys_set = sum(1 for s in slots if s.get("set"))
    except Exception:  # noqa: BLE001
        pass
    return Discovery(
        harnesses=_probe_harnesses(),
        gigs=_probe_gigs(cfg),
        stock_agents=_probe_stock_agents(),
        keys_set=keys_set,
        keys_total=keys_total,
    )


def discovery_lines(d: Discovery) -> list[str]:
    """Human report — what's here and the door to it. The offers are prose;
    the acting verbs (allow / keyform / install) are named, never auto-run."""
    lines: list[str] = []
    if d.harnesses:
        names = ", ".join(h["name"] for h in d.harnesses)
        lines.append(f"ACP harnesses on PATH: {names}")
        lines.append("  → a conductor agent can drive these; /gigwork allow "
                     "<name> to let agents hire them")
        if any(h["name"] == "agy" for h in d.harnesses):
            from xlii.harness.agy_login import LANE_LINE, lane_refusal

            if lane_refusal():  # speak-easy #18: never on a personal Google login
                lines.append(f"  → agy: {LANE_LINE}")
    ready_gigs = [g for g in d.gigs if g["has_key"] and not g["allowed"]]
    if ready_gigs:
        names = ", ".join(g["name"] for g in ready_gigs)
        lines.append(f"gig providers with a key, not yet allowed: {names}")
        lines.append("  → /gigwork allow <name> to hire them as worker brains")
    keyless_gigs = [g for g in d.gigs
                    if not g["has_key"] and not g["key_optional"]]
    if keyless_gigs:
        names = ", ".join(g["name"] for g in keyless_gigs[:6])
        lines.append(f"gig providers you could add a key for: {names}")
        lines.append("  → the keys pane (/panel keys) stores each in the vault")
    uninstalled = [a for a in d.stock_agents if not a["installed"]]
    if uninstalled:
        names = ", ".join(a["name"] for a in uninstalled)
        lines.append(f"stock agents you can install: {names}")
        lines.append("  → the + agent form (roster pane) installs any, keys "
                     "plugged in after")
    if d.keys_total:
        lines.append(f"keys: {d.keys_set}/{d.keys_total} sockets filled "
                     "(/panel keys)")
    if not lines:
        lines.append("no ACP harnesses, gig keys, or uninstalled agents found "
                     "yet — add them anytime via /panel keys and the + agent form")
    return lines
