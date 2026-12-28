"""What a child process inherits from xlii (proposals/security-audit-2026-11.md S3).

Every process xlii starts for someone else — an agent's bash, a harness CLI, an
ACP agent, an instrument's program, a daemon verb or agent turn — used to get
``dict(os.environ)``: every secret this shell exports. :func:`scrub_child_env`
is the one filter those spawns run the inherited environment through. It drops
xlii's own secrets (the vault key, the xAI management key, the daemon launch
key, the TOTP secret, XMPP and any other ``*_PASSWORD``, and the env names the
daemon's config points at). Provider API keys stay: the harnesses need them.

Order at a spawn: scrub what is inherited, then add what the vault hands this
one child (a card's declared key), so a vault-injected ``SOULSEEK_PASSWORD``
reaches the card that declared it and nothing else.

Not a sandbox: a child running as the same user can still read
``~/.config/xlii/.vault-key``; only a separate user or an OS sandbox closes
that (the audit's rank-3 caveat).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Iterable, Mapping, Optional

# The vault's master key (xlii.vault ENV_VAR / ENV_VAR_LEGACY).
VAULT_KEY_NAMES = ("XLII_VAULT_KEY", "XLI_VAULT_KEY")

# xlii's own secrets: never inherited by a child.
SCRUBBED_NAMES = frozenset({
    "XAI_MANAGEMENT_API_KEY",       # xlii.vault.MGMT_ENV — mints and revokes keys
    *VAULT_KEY_NAMES,
    "XLII_DAEMON_KEY",              # xlii.daemon_gate.KEY_ENV — the daemon launch key
    "XLII_DAEMON_TOTP_SECRET",      # the default [trust] totp_secret_env
})

# Any env name ending so is a password (XMPP_DAEMON_PASSWORD, XMPP_THRONE_PASSWORD, …).
PASSWORD_SUFFIX = "_PASSWORD"

# Set on a seat's process when the one asking is not the owner (speak-easy #87).
# Only ever added at a spawn, never taken off: what a guest's turn starts is a
# guest's too.
GUEST_ENV = "XLII_GUEST_TURN"


def guest_turn() -> bool:
    """Whether this process answers someone who is not the owner."""
    return bool((os.environ.get(GUEST_ENV) or "").strip())


_cache: dict[str, tuple[Optional[int], frozenset[str]]] = {}


def _toml_names(path: Path, picks: tuple[tuple[str, str], ...]) -> frozenset[str]:
    """The env names *path*'s ``[section] key`` entries hold, cached by mtime;
    nothing when the file is absent or unreadable."""
    try:
        stamp: Optional[int] = path.stat().st_mtime_ns
    except OSError:
        return frozenset()
    key = str(path)
    hit = _cache.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    names: set[str] = set()
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
        for section, field in picks:
            sec = data.get(section)
            value = sec.get(field) if isinstance(sec, dict) else None
            if isinstance(value, str) and value.strip():
                names.add(value.strip())
    except (OSError, ValueError):
        pass  # an unreadable config names nothing; the fixed names still go
    out = frozenset(names)
    _cache[key] = (stamp, out)
    return out


def configured_secret_names() -> frozenset[str]:
    """The env names the daemon and notify configs point at: ``[trust]
    totp_secret_env`` and the ``password_env`` entries, when those files are
    in reach."""
    try:
        from xlii import daemon_gate
    except Exception:  # noqa: BLE001 — no daemon config module: no configured names
        return frozenset()
    return (
        _toml_names(Path(daemon_gate.DEFAULT_CONFIG_PATH),
                    (("trust", "totp_secret_env"), ("daemon", "password_env")))
        | _toml_names(Path(daemon_gate.DEFAULT_NOTIFY_CONFIG), (("notify", "password_env"),))
    )


def scrub_child_env(env: Optional[Mapping[str, str]] = None, *,
                    extra: Iterable[str] = ()) -> dict[str, str]:
    """A copy of *env* (``os.environ`` when None) without xlii's secrets.

    *extra* names more env vars to drop at one call site (the daemon passes its
    own ``totp_secret_env`` and ``password_env``)."""
    src = os.environ if env is None else env
    drop = set(SCRUBBED_NAMES) | configured_secret_names() | {str(n) for n in extra if n}
    return {
        k: v for k, v in src.items()
        if k not in drop and not k.upper().endswith(PASSWORD_SUFFIX)
    }


def blank_secrets(env: Optional[Mapping[str, str]] = None, *,
                  extra: Iterable[str] = ()) -> dict[str, str]:
    """``{name: ""}`` for each secret *env* holds — for a launcher that always
    merges ``os.environ`` under the overlay it is given (the antigravity SDK):
    the name stays, its value is empty, which every reader treats as unset."""
    src = os.environ if env is None else env
    kept = scrub_child_env(src, extra=extra)
    return {k: "" for k in src if k not in kept}


def vault_key_env(env: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    """The vault key names *env* holds, for the one child that is xlii itself
    and opens the vault (the daemon's ``xlii ask``, xlii's own instrument
    scripts). Passed explicitly at that call site, never inherited."""
    src = os.environ if env is None else env
    return {n: src[n] for n in VAULT_KEY_NAMES if str(src.get(n) or "").strip()}


def daemon_child_env(cfg: object = None, *, vault_key: bool = False) -> dict[str, str]:
    """The env the XMPP daemon starts a verb or an ``xlii ask`` turn with: its
    own scrubbed, plus the names its config holds (*cfg*'s ``totp_secret_env``
    and ``password_env``). *vault_key* hands the vault key on — only for the
    ``xlii ask`` child, which is xlii and opens the vault for the turn."""
    extra = [str(getattr(cfg, n, "") or "") for n in ("totp_secret_env", "password_env")]
    env = scrub_child_env(extra=extra)
    if vault_key:
        env.update(vault_key_env())
    return env
