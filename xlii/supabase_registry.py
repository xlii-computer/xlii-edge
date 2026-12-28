"""Operator identity registry — Supabase scaffolding (NOT LIVE).

Hide-until-configured: zero behavior without env. Secrets via vault/process
env on the brain box — never ``config.json``. No network I/O in this slice.
"""

from __future__ import annotations

import os
from typing import Any, Optional

ENV_URL = "SUPABASE_URL"
ENV_ANON_KEY = "SUPABASE_ANON_KEY"
ENV_SERVICE_ROLE_KEY = "SUPABASE_SERVICE_ROLE_KEY"

_REQUIRED = (ENV_URL, ENV_ANON_KEY, ENV_SERVICE_ROLE_KEY)


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def is_configured() -> bool:
    """True when all three Supabase env vars are set and non-empty."""
    return all(_env(name) for name in _REQUIRED)


def public_client_config() -> Optional[dict[str, str]]:
    """Read-only client knobs for the control panel, or None if not configured."""
    if not is_configured():
        return None
    return {"url": _env(ENV_URL), "anon_key": _env(ENV_ANON_KEY)}


def registry_status() -> dict[str, Any]:
    """Summary for diagnostics — never includes secrets."""
    return {
        "configured": is_configured(),
        "url_set": bool(_env(ENV_URL)),
        "anon_key_set": bool(_env(ENV_ANON_KEY)),
        "service_role_set": bool(_env(ENV_SERVICE_ROLE_KEY)),
    }
