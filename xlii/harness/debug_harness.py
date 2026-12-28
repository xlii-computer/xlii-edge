"""Debug-mode harness config and context collection."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from xlii.atomicio import write_text_atomic
from xlii.tool_context import MAX_OUTPUT_BYTES

DEFAULT_DEBUG_HARNESS: dict[str, Any] = {
    "analyze": {"via": "auto", "model": ""},
    "fix": {"via": "auto", "mode": "agent", "model": ""},
}


def _resolve_auto_harness(defaults: dict[str, Any]) -> dict[str, Any]:
    """Fill any ``via: "auto"`` slot from the first installed harness so debug
    mode never hardcodes a single vendor."""
    resolved = {k: dict(v) for k, v in defaults.items()}
    if not any(v.get("via") == "auto" for v in resolved.values()):
        return resolved
    try:
        from xlii.harness.detect import HARNESS_SPECS, detect_all

        avail = [name for name, ok, _detail in detect_all() if ok]
    except Exception:  # noqa: BLE001
        avail = []
        HARNESS_SPECS = {}
    if avail:
        first = avail[0]
        second = avail[1] if len(avail) > 1 else first
        for slot, pick in (("analyze", first), ("fix", second)):
            if resolved.get(slot, {}).get("via") == "auto":
                spec = HARNESS_SPECS.get(pick)
                resolved[slot]["via"] = pick
                if not resolved[slot].get("model") and spec is not None:
                    resolved[slot]["model"] = spec.default_model
    return resolved


def harness_config_path(xli_dir: Path) -> Path:
    return Path(xli_dir) / "debug" / "harness.json"


def load_debug_harness_config(xli_dir: Path) -> dict[str, Any]:
    path = harness_config_path(xli_dir)
    if not path.exists():
        return _resolve_auto_harness(DEFAULT_DEBUG_HARNESS)
    try:
        data = json.loads(path.read_text(errors="replace"))
    except (json.JSONDecodeError, OSError):
        return _resolve_auto_harness(DEFAULT_DEBUG_HARNESS)
    if not isinstance(data, dict):
        return _resolve_auto_harness(DEFAULT_DEBUG_HARNESS)
    merged = _resolve_auto_harness(DEFAULT_DEBUG_HARNESS)
    for key, default in merged.items():
        if key not in data:
            continue
        val = data[key]
        if isinstance(val, dict):
            merged[key] = {**default, **val}
    return merged


def save_debug_harness_config(xli_dir: Path, data: dict[str, Any]) -> None:
    path = harness_config_path(xli_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(data, indent=2) + "\n")


def _read_text_capped(path: Path, *, max_bytes: int = MAX_OUTPUT_BYTES) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if len(raw) <= max_bytes:
        return raw.decode("utf-8", errors="replace")
    return (
        raw[:max_bytes].decode("utf-8", errors="replace")
        + f"\n…[truncated {len(raw) - max_bytes} bytes]"
    )


def collect_debug_context(xli_dir: Path) -> str:
    """Gather debug session artifacts for harness consult/delegate."""
    parts: list[str] = []
    debug_dir = Path(xli_dir) / "debug"
    session = debug_dir / "session.json"
    if session.exists():
        text = _read_text_capped(session)
        if text.strip():
            parts.append(f"[debug session]\n{text}")
    if debug_dir.is_dir():
        for fp in sorted(debug_dir.glob("*.log")):
            text = _read_text_capped(fp)
            if text.strip():
                parts.append(f"[{fp.name}]\n{text}")
    return "\n\n".join(parts)
