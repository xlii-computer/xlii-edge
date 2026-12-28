"""xlii's own tor and its onion door (proposals/onion-rung.md O2–O3).

A user-run tor — no root, and never the machine-wide routing Parrot's
anonsurf ``torrc`` sets up — that publishes one onion service in front of a
loopback port and does nothing else: no SOCKS proxy, no transparent proxy,
no DNS. Provider traffic never rides it (the egress law).

- :func:`write_torrc` writes ``<instance>/torrc`` for a door port; the owner
  starts it (``tor -f <instance>/torrc``) — nothing here starts tor.
- :func:`new_client` mints one x25519 client-auth key (O3): the public half
  goes into the service's ``authorized_clients/`` (with any file there, tor
  serves only key holders), the private half is returned once as the line a
  client (Orbot, a desktop tor) takes. It is never written on this box.
- :func:`revoke` deletes a client's file and asks tor to reload.
"""

from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from xlii.tor import instance_dir

SERVICE = "door"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_ONION = re.compile(r"^[a-z2-7]{56}\.onion$")


class OnionError(Exception):
    """A refusal, said in one line."""


def torrc_path() -> Path:
    return instance_dir() / "torrc"


def service_dir(service: str = SERVICE) -> Path:
    return instance_dir() / "hs" / service


def clients_dir(service: str = SERVICE) -> Path:
    return service_dir(service) / "authorized_clients"


PAGES = "pages"                 # onion pages OP0: a second onion, never the door


def _port(port: int, what: str) -> int:
    if not 1 <= int(port) <= 65535:
        raise OnionError(f"the {what} port is 1–65535, not {port}")
    return int(port)


def torrc_text(door_port: int, *, service: str = SERVICE, pages_port: Optional[int] = None) -> str:
    """The instance's whole config: one onion in front of ``127.0.0.1:<door>``,
    and with *pages_port* a second onion for pages (proposals/onion-pages.md
    OP0) — its own address, so a shared page never names the door."""
    door = _port(door_port, "door")
    pages = _port(pages_port, "pages") if pages_port is not None else None
    if pages == door:
        raise OnionError("the pages port must differ from the door's")
    inst = instance_dir()
    text = (
        "# xlii's own tor (proposals/onion-rung.md) — written by `xlii tor setup`.\n"
        "# It publishes its onions in front of loopback ports and nothing else:\n"
        "# no SOCKS proxy, no transparent proxy, no DNS. Provider traffic never rides it.\n"
        f'DataDirectory "{inst / "data"}"\n'
        f'ControlSocket "{inst / "control.sock"}"\n'
        "CookieAuthentication 1\n"
        f'CookieAuthFile "{inst / "control.authcookie"}"\n'
        "SocksPort 0\n"
        f'HiddenServiceDir "{service_dir(service)}"\n'
        f"HiddenServicePort 80 127.0.0.1:{door}\n"
    )
    if pages is not None:
        text += (
            "# onion pages (proposals/onion-pages.md): a second address, read-only pages\n"
            "# and one form; tor's proof-of-work defense makes a flood of posts costly\n"
            f'HiddenServiceDir "{service_dir(PAGES)}"\n'
            f"HiddenServicePort 80 127.0.0.1:{pages}\n"
            "HiddenServicePoWDefensesEnabled 1\n"
        )
    return text


def write_torrc(door_port: int, *, force: bool = False, service: str = SERVICE,
                pages_port: Optional[int] = None) -> Path:
    """Write the config and the folders tor wants private (0700). Refuses to
    replace an existing config unless *force*."""
    path = torrc_path()
    if path.exists() and not force:
        raise OnionError(f"{path} exists — --force replaces it")
    text = torrc_text(door_port, service=service, pages_port=pages_port)
    dirs = [instance_dir(), instance_dir() / "data", instance_dir() / "hs", service_dir(service)]
    if pages_port is not None:
        dirs.append(service_dir(PAGES))
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
    from xlii.atomicio import write_text_atomic

    write_text_atomic(path, text, mode=0o600)
    return path


def hostname(service: str = SERVICE) -> Optional[str]:
    """The service's ``.onion`` once tor has published it (tor writes the
    ``hostname`` file on its first start); ``None`` before."""
    try:
        host = (service_dir(service) / "hostname").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return host if _ONION.match(host) else None


def _b32(raw: bytes) -> str:
    return base64.b32encode(raw).decode("ascii").rstrip("=")


@dataclass(frozen=True)
class ClientKey:
    name: str
    auth_file: Path          # the public half, on this box
    private_line: str        # the client's line — shown once, never stored here

    @property
    def onion(self) -> str:
        """The service's address, as a client app's first field takes it."""
        return self.private_line.split(":", 1)[0] + ".onion"

    @property
    def key(self) -> str:
        """The x25519 private key in base32 — Orbot's second field (owner
        2026-11-03: "one for .onion. and the other for a x25519 private key in
        base32")."""
        return self.private_line.rsplit(":", 1)[1]


def new_client(name: str, *, service: str = SERVICE) -> ClientKey:
    """One client-auth key for *name*. Refuses a bad or taken name, and a
    service tor has not published yet (no hostname, so no client line)."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

    n = (name or "").strip().lower()
    if not _NAME.match(n):
        raise OnionError("a client name is 1–32 of a-z 0-9 _ -, starting with a letter or digit")
    host = hostname(service)
    if host is None:
        raise OnionError(f"the {service} onion is not published yet — start xlii's tor once "
                         f"(tor -f {torrc_path()}), then try again")
    d = clients_dir(service)
    auth = d / f"{n}.auth"
    if auth.exists():
        raise OnionError(f"{n} already holds a key — revoke it first")
    key = X25519PrivateKey.generate()
    priv = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    from xlii.atomicio import write_text_atomic

    write_text_atomic(auth, f"descriptor:x25519:{_b32(pub)}\n", mode=0o600)
    return ClientKey(name=n, auth_file=auth,
                     private_line=f"{host[:-len('.onion')]}:descriptor:x25519:{_b32(priv)}")


def list_clients(service: str = SERVICE) -> list[str]:
    try:
        return sorted(p.stem for p in clients_dir(service).glob("*.auth"))
    except OSError:
        return []


def revoke(name: str, *, service: str = SERVICE) -> tuple[bool, bool]:
    """Delete *name*'s key: ``(removed, reloaded)`` — reloaded is False when no
    tor answered (it reads the folder again on its next start)."""
    n = (name or "").strip().lower()
    if not _NAME.match(n):
        return False, False
    try:
        (clients_dir(service) / f"{n}.auth").unlink()
    except FileNotFoundError:
        return False, False
    from xlii.tor import reload

    return True, reload()


_DOOR_LINE = re.compile(r"^HiddenServicePort\s+\d+\s+127\.0\.0\.1:(\d+)\s*$", re.MULTILINE)


def door_port(service: str = SERVICE) -> Optional[int]:
    """The loopback port xlii's torrc forwards the onion to, or ``None``."""
    try:
        m = _DOOR_LINE.search(torrc_path().read_text(encoding="utf-8"))
    except OSError:
        return None
    return int(m.group(1)) if m else None


def _listening(port: int) -> bool:
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def doctor_checks(service: str = SERVICE) -> list[tuple[str, str, str]]:
    """Doctor's onion rung (proposals/onion-rung.md O5): ``(severity, message,
    fix)`` rows, none at all when xlii's tor was never set up. Never raises."""
    try:
        if not torrc_path().exists():
            return []
        from xlii.tor import daemon_status

        out: list[tuple[str, str, str]] = []
        hs = service_dir(service)
        if hs.exists() and (hs.stat().st_mode & 0o077):
            out.append(("bad", f"{hs} is readable by others — tor refuses to publish from it",
                        f"chmod 700 {hs}"))
        st = daemon_status()
        if st is None:
            out.append(("warn", "xlii's tor is set up but not running (no onion door)",
                        f"start it: tor -f {torrc_path()}"))
            return out
        if st.bootstrap < 100:
            out.append(("warn", f"tor is {st.bootstrap}% bootstrapped — the onion is not reachable yet",
                        "wait, or check the box's network"))
        port = door_port(service)
        if port and not _listening(port):
            out.append(("warn", f"the onion forwards to 127.0.0.1:{port}, where nothing listens",
                        f"xlii serve --face --port {port} --onion-fronted"))
        if not list_clients(service):
            out.append(("warn", "the onion door serves anyone who has its address (no client keys) — "
                                "the phone's Tor Browser cannot use keys, so there the address and the "
                                "face's token are the lock",
                        "keep both private; for a desktop client: xlii tor auth new laptop"))
        host = hostname(service)
        if not out and host:
            out.append(("ok", f"onion door published ({host[:6]}…{host[-12:]}), {len(list_clients(service))} "
                              "client key(s)", ""))
        return out
    except Exception:  # noqa: BLE001 — a check that cannot read says nothing
        return []
