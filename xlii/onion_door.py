"""The onion-fronted door, made conscious (proposals/onion-rung.md O4).

Tor forwarding to a loopback port looks to xlii like an innocent loopback
bind — the one place this rung could slip past the ``--expose``
consciousness. So the face says out loud when an onion fronts it:

- :func:`verify` asks the local tor (``tor.fronting``) whether a published,
  bootstrapped onion forwards to this port; ``serve --face --onion-fronted``
  refuses to start otherwise (no silent "I thought I was private").
- :func:`set_fronted` marks this process; ``/status`` and the startup line
  say **onion**, never loopback-only.
- :func:`device_refusal`: an onion carries no per-connection identity, so a
  sitting bound to one device (``/remote-control open --for <device>``)
  cannot be enforced on this door and is refused by name, never opened and
  silently not enforced. Grant and sitting gates run unchanged.
"""

from __future__ import annotations

from typing import Optional

_FRONTED: Optional[tuple[str, int]] = None        # (onion host, the loopback port it fronts)


def verify(port: int) -> tuple[Optional[str], str]:
    """``(onion host, '')`` when a live onion fronts *port*, else ``(None, why)``."""
    if not port:
        return None, ("--onion-fronted needs the port the onion forwards to (--port N, the "
                      "port in `xlii tor setup --door N`), not an ephemeral one")
    from xlii.tor import daemon_status, fronting

    host = fronting(port)
    if host:
        return host, ""
    st = daemon_status()
    if st is None:
        return None, "no tor answers on this box — start xlii's tor (tor -f ~/.local/share/xlii/tor/torrc)"
    if st.bootstrap < 100:
        return None, f"tor is {st.bootstrap}% bootstrapped — the onion is not reachable yet"
    return None, (f"tor publishes no onion that forwards to 127.0.0.1:{port} "
                  f"(`xlii tor setup --door {port}`, then restart tor)")


def set_fronted(host: Optional[str], port: int = 0) -> None:
    global _FRONTED
    _FRONTED = (host, int(port)) if host else None


def fronted() -> Optional[tuple[str, int]]:
    """``(onion host, port)`` when this process's face is onion-fronted."""
    return _FRONTED


def transport_word() -> str:
    """What fronts this face, for status and the audit: ``onion`` or ``loopback``."""
    return "onion" if _FRONTED else "loopback"


def link_lines(token: str, *, qr: bool = True) -> list[str]:
    """What the face prints at startup when an onion fronts it (owner
    2026-11-03: "make the face print its onion link and qr"): the link with
    the token, a QR of it for the phone's camera, and how to open it. Empty
    when no onion fronts this face."""
    if not _FRONTED or not token:
        return []
    url = f"http://{_FRONTED[0]}/?token={token}"
    out = ["serve-face: onion link — open it in Tor Browser on the phone (Firefox and Chrome refuse .onion):",
           f"serve-face: {url}"]
    if qr:
        try:
            from xlii.pairing_gate import qr_ansi

            code = qr_ansi(url)
        except Exception:  # noqa: BLE001 — the link stands without its picture
            code = ""
        if code:
            out.append(code)
    out.append("serve-face: this link opens your face — keep it to yourself; never paste it into a chat. "
               "A restart makes a new one.")
    return out


def device_refusal(device: str) -> str:
    """Why a sitting bound to *device* cannot open on an onion-fronted door;
    '' when it may (no device named, or no onion in front)."""
    if not _FRONTED or not str(device or "").strip():
        return ""
    return ("this face's door is onion-fronted: an onion carries no per-connection identity, so a "
            "sitting cannot be bound to one device — open it without --for (the grant and the "
            "sitting still gate it), or use the tailnet door, which knows the device")
