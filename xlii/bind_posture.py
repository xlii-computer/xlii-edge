"""Shared bind-address policy for networked surfaces.

Wildcard binds (0.0.0.0 / ::) are always refused. Non-loopback binds require
an explicit ``--expose`` so a tailnet/LAN listen is a conscious choice, not
the default. ``--host tailnet`` resolves via the local tailscaled (never a
CGNAT guess) and still requires ``--expose``.
"""

from __future__ import annotations

import ipaddress
import socket

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
WILDCARD = frozenset({"0.0.0.0", "::", ""})


def _address(host: str) -> "ipaddress.IPv4Address | ipaddress.IPv6Address | None":
    """*host* as an IP address, however it is spelled: brackets and an IPv6 zone
    stripped, and the short IPv4 forms the socket layer accepts (``0``,
    ``0.0``, ``0x0``, ``0177.0.0.1``) read the way ``bind`` reads them. None for
    a name such as ``localhost`` (proposals/security-audit-2026-11.md S5)."""
    h = (host or "").strip()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    h = h.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(h)
    except ValueError:
        if not h or not all(c in "0123456789abcdefABCDEFxX." for c in h):
            return None
        try:
            addr = ipaddress.IPv4Address(socket.inet_aton(h))
        except (OSError, ValueError):
            return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def normalize_host(host: str) -> str:
    """The canonical spelling of *host*: an IP literal in its compressed form
    (``[::1]`` → ``::1``, ``0`` → ``0.0.0.0``), a name stripped and unchanged."""
    addr = _address(host)
    return str(addr) if addr is not None else (host or "").strip()


def is_wildcard(host: str) -> bool:
    """True for every spelling of the all-interfaces address (``""``, ``0``,
    ``0.0.0.0``, ``::``, ``::0``, ``[::]``, ``0:0:0:0:0:0:0:0`` …)."""
    if not (host or "").strip():
        return True
    addr = _address(host)
    return addr is not None and addr.is_unspecified


def is_loopback(host: str) -> bool:
    """True for ``localhost`` and every loopback address spelling."""
    if (host or "").strip().lower() == "localhost":
        return True
    addr = _address(host)
    return addr is not None and addr.is_loopback


def resolve_bind_host(host: str) -> tuple[str, str | None]:
    """Resolve ``tailnet`` to this machine's Tailscale IPv4.

    Other hosts pass through. Refusal is a string; never fall back to a guess.
    """
    h = (host or "").strip()
    if h.lower() != "tailnet":
        return h, None
    from xlii.tailnet import self_status

    st = self_status()
    if st is None or not st.up:
        return h, "tailscale is down or logged out — cannot --host tailnet"
    if not st.ipv4:
        return h, "tailscaled has no tailnet IPv4"
    return st.ipv4, None


def bind_error(host: str, *, expose: bool, surface: str) -> str | None:
    """Return a refusal message when *host* is not an allowed bind, else None."""
    h = (host or "").strip()
    if h.lower() == "tailnet":
        h, err = resolve_bind_host(h)
        if err:
            return f"{surface}: {err}"
    if is_wildcard(h):
        return (
            f"{surface}: refusing wildcard bind {host!r} — bind 127.0.0.1 "
            "or a specific tailnet/LAN address with --expose"
        )
    if not is_loopback(h) and not expose:
        return (
            f"{surface}: refusing non-loopback bind {host!r} — "
            "pass --expose if this is a private/tailnet address"
        )
    return None


def bind_advisory(host: str) -> str | None:
    """Warn when a non-loopback bind is not actually ours on the tailnet.

    Silent when tailscaled is absent (bring-your-own; no guess).
    """
    h = (host or "").strip()
    if is_loopback(h) or is_wildcard(h) or h.lower() == "tailnet":
        return None
    from xlii.tailnet import is_tailnet_ip, self_status

    if self_status() is None:
        return None
    if is_tailnet_ip(h):
        return None
    return (
        f"bind {h!r} is not a tailnet address for this machine "
        "(hotel-wifi/LAN?) — prefer --host tailnet"
    )


def prepare_bind(host: str, *, expose: bool, surface: str) -> tuple[str, str | None]:
    """Resolve then refuse. Returns ``(resolved_host, error_or_none)``; the
    resolved host is in canonical spelling (:func:`normalize_host`), so a
    caller's own ``in LOOPBACK`` check sees ``[::1]`` as ``::1``."""
    resolved, err = resolve_bind_host(host)
    if err:
        return host, f"{surface}: {err}"
    refused = bind_error(resolved, expose=expose, surface=surface)
    resolved = normalize_host(resolved)
    if refused:
        return resolved, refused
    return resolved, None

