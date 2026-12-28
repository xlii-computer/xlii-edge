"""House LIVE/DARK meter — hard refuse for model HTTP when dark."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger

from xlii.atomicio import write_text_atomic
from xlii.config import global_config_dir
from xlii.project_paths import xlii_user_root

_AUDIT_MAX_BYTES = 10 * 1024 * 1024
_VALID = frozenset({"live", "dark"})
_WARNED_REFUSE = False


class HouseDark(RuntimeError):
    """House meter is DARK — no model HTTP."""


def _power_path() -> Path:
    return global_config_dir() / "power"


def _audit_path() -> Path:
    return xlii_user_root() / "house-audit.jsonl"


_UNREADABLE = "\0unreadable"


def _read_file_token() -> str | None:
    """The meter file's token; ``None`` only when there is NO file (a fresh
    install), ``_UNREADABLE`` when the file exists but can't be read or is
    empty (a torn write) — the caller fails that closed."""
    path = _power_path()
    try:
        if not path.is_file():
            return None
        token = path.read_text(encoding="utf-8").strip().lower()
        return token or _UNREADABLE
    except (OSError, UnicodeDecodeError):
        return _UNREADABLE


def house_meter() -> str:
    """LIVE or DARK. The handbrake fails CLOSED: a set-but-unknown
    ``XLII_HOUSE_METER`` or a meter file that exists but is unreadable,
    empty, or garbage reads as DARK (``xlii live`` rewrites it). Only the
    absence of any meter — no env, no file — is LIVE."""
    env = os.environ.get("XLII_HOUSE_METER", "").strip().lower()
    if env == "live" and _read_file_token() == "dark":
        # the file says DARK (a /dark at the desk or from the throne over the
        # daemon, mojo-everywhere H0): dark wins wherever it is set, so a
        # process started LIVE by its environment still stops
        return "dark"
    if env in _VALID:
        return env
    if env:
        logger.warning(
            "unknown XLII_HOUSE_METER value {!r} — treating as dark", env,
        )
        return "dark"
    token = _read_file_token()
    if token is None:
        return "live"
    if token in _VALID:
        return token
    what = "unreadable or empty" if token == _UNREADABLE else f"unknown token {token!r}"
    logger.warning(
        "house meter {} in {} — treating as dark (`xlii live` to reset)",
        what, _power_path(),
    )
    return "dark"


def house_is_dark() -> bool:
    return house_meter() == "dark"


# Model APIs by host (security audit 2026-11 rank 9: "DARK is not a
# boundary"). A card's HTTP request to one of these is model traffic whoever
# wrote the card, so a DARK house refuses it at the call (plugin_call).
MODEL_HOSTS = (
    "api.x.ai", "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com",
    "aiplatform.googleapis.com", "integrate.api.nvidia.com", "ai.api.nvidia.com", "api.nvcf.nvidia.com",
    "router.huggingface.co", "api-inference.huggingface.co", "api.moonshot.ai", "api.moonshot.cn",
    "api.groq.com", "api.mistral.ai", "api.deepseek.com", "openrouter.ai", "api.together.xyz",
    "api.fireworks.ai", "api.cohere.com", "api.cohere.ai", "api.replicate.com", "api.typesafe.ai",
    "api.meta.ai", "api.slop.cc", "api.elevenlabs.io",
)
# A host that is a model API only under one path: Cloudflare's Workers AI
# (``/accounts/<id>/ai/``) — the rest of api.cloudflare.com is not a model.
MODEL_PATHS = {"api.cloudflare.com": "/ai/"}
# The provider SDKs, by import name. Not read at run time: the second ratchet
# list (scripts/check_contracts.py, model_unmetered) reads it from this file,
# beside MODEL_HOSTS, so the meter's hosts and the checker's SDKs are one place.
MODEL_SDKS = (
    "openai", "anthropic", "xai_sdk", "groq", "mistralai", "cohere", "together", "fireworks",
    "google.genai", "google.generativeai", "vertexai", "replicate", "litellm", "ollama",
)


def is_model_url(url: str) -> bool:
    """A request to a model API: a :data:`MODEL_HOSTS` host (or a subdomain of
    one), or Cloudflare's Workers AI path (``/accounts/<id>/ai/``)."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if host in MODEL_PATHS:
        return MODEL_PATHS[host] in (parts.path or "")
    return any(host == h or host.endswith("." + h) for h in MODEL_HOSTS)


def assert_live(*, what: str = "model HTTP") -> None:
    if not house_is_dark():
        return
    global _WARNED_REFUSE
    if not _WARNED_REFUSE:
        logger.warning("house meter is DARK — refusing model HTTP")
        _WARNED_REFUSE = True
    raise HouseDark(f"house is DARK — refused {what}")


def _rotate_audit_if_needed(path: Path) -> None:
    try:
        if path.is_file() and path.stat().st_size >= _AUDIT_MAX_BYTES:
            rotated = Path(str(path) + ".1")
            if rotated.is_file():
                rotated.unlink()
            path.rename(rotated)
    except OSError:
        pass  # audit rotation is housekeeping; a failed rename appends to the old file


def _append_audit(actor: str, decision: str) -> None:
    path = _audit_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate_audit_if_needed(path)
        line = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "role": "",
            "seat": "",
            "cap": "",
            "decision": decision,
            "traffic": "",
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, sort_keys=True) + "\n")
    except OSError:
        pass  # the audit line is a record, not a gate; an unwritable log never blocks the meter


def audit(actor: str, decision: str) -> None:
    """One line in the house audit for an act that is not a meter flip (a
    node's cut, mojo-everywhere H1). A record, never a gate."""
    _append_audit(actor, " ".join(str(decision).split())[:400])


def set_meter(state: str, *, actor: str) -> None:
    token = state.strip().lower()
    if token not in _VALID:
        raise ValueError(f"house meter must be 'live' or 'dark', not {state!r}")
    # Atomic + 0600 before the rename: a torn write would read back as an
    # unknown token, and the file must never be visible world-readable.
    write_text_atomic(_power_path(), token + "\n", mode=0o600)
    _append_audit(actor, token)
