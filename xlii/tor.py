"""Talk to a local tor over its control port (proposals/onion-rung.md O1).

The sibling of :mod:`xlii.tailnet`: stdlib only, bring your own tor, and
every failure — no tor, no cookie, a refusal, a malformed reply — is ``None``
or empty. Callers read absent as "this rung is not present", never as an
error the owner must handle.

Which tor: ``XLII_TOR_CONTROL`` (``unix:/path`` or ``host:port``), else xlii's
own instance (:func:`instance_dir`: a user-run tor with its own data folder
and control socket, publishing only the owner's onion — no root, and never
the machine-wide routing Parrot's anonsurf ``torrc`` sets up), else the
system tor's ``127.0.0.1:9051``.

Authentication is SAFECOOKIE (or none, when the tor asks for none), never
plain COOKIE: a process that grabbed port 9051 while the system tor is off
would be handed the cookie by COOKIE auth; SAFECOOKIE makes the server prove
it knows the cookie before xlii sends anything derived from it.

The egress law stands (proposals/onion-rung.md): this module reads tor's
state and the owner's own onions. Nothing here proxies provider traffic.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

ENV_CONTROL = "XLII_TOR_CONTROL"
SYSTEM_CONTROL = ("127.0.0.1", 9051)
_TIMEOUT_S = 2.0
_SERVER_KEY = b"Tor safe cookie authentication server-to-controller hash"
_CLIENT_KEY = b"Tor safe cookie authentication controller-to-server hash"
_ONION = re.compile(r"^[a-z2-7]{56}\.onion$")


@dataclass(frozen=True)
class TorStatus:
    version: str
    bootstrap: int                  # 0–100
    summary: str                    # tor's own words for the phase ("Done")
    onions: tuple[str, ...] = field(default=())
    via: str = ""                   # which control port answered


def instance_dir() -> Path:
    """xlii's own tor instance: data, hidden services, control socket."""
    from xlii.project_paths import xdg_data_home

    return xdg_data_home() / "xlii" / "tor"


def own_control_socket() -> Path:
    return instance_dir() / "control.sock"


def control_targets() -> list[str]:
    """The control ports to try, in order, as ``unix:/path`` or ``host:port``."""
    env = os.environ.get(ENV_CONTROL, "").strip()
    if env:
        return [env]
    return [f"unix:{own_control_socket()}", f"{SYSTEM_CONTROL[0]}:{SYSTEM_CONTROL[1]}"]


# ------------------------------------------------------------------ the wire


class _Control:
    """One authenticated control connection. Raises OSError on any failure;
    the public functions turn that into absent."""

    def __init__(self, target: str) -> None:
        self.target = target
        if target.startswith("unix:"):
            path = target[len("unix:"):]
            if not Path(path).exists():
                raise OSError(f"no control socket at {path}")
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(_TIMEOUT_S)
            sock.connect(path)
        else:
            host, _, port = target.rpartition(":")
            sock = socket.create_connection((host or "127.0.0.1", int(port)), timeout=_TIMEOUT_S)
            sock.settimeout(_TIMEOUT_S)
        self.sock = sock
        self.buf = b""

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _line(self) -> str:
        while b"\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("control connection closed")
            self.buf += chunk
            if len(self.buf) > 1_000_000:
                raise OSError("control reply too long")
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line.decode("utf-8", errors="replace")

    def command(self, cmd: str) -> list[str]:
        """Send *cmd*; return the reply's lines without the status prefix.
        A non-250 status raises OSError."""
        if "\r" in cmd or "\n" in cmd:
            raise OSError("a control command is one line")
        self.sock.sendall(cmd.encode("utf-8") + b"\r\n")
        out: list[str] = []
        while True:
            line = self._line()
            if len(line) < 4 or not line[:3].isdigit():
                raise OSError(f"malformed control reply: {line[:80]!r}")
            code, sep, rest = line[:3], line[3], line[4:]
            if code != "250":
                raise OSError(f"tor said {code} {rest[:120]}")
            if sep == "+":                       # a data block, ending in a line of "."
                block: list[str] = [rest] if rest else []
                while True:
                    data = self._line()
                    if data == ".":
                        break
                    block.append(data[1:] if data.startswith("..") else data)
                out.append("\n".join(block))
                continue
            out.append(rest)
            if sep == " ":
                return out

    def authenticate(self) -> None:
        info = " ".join(self.command("PROTOCOLINFO 1"))
        methods = set((_field(info, "METHODS") or "").split(","))
        if "NULL" in methods:
            self.command("AUTHENTICATE")
            return
        if "SAFECOOKIE" not in methods:
            raise OSError("this tor offers no SAFECOOKIE auth")
        path = _field(info, "COOKIEFILE")
        if not path:
            raise OSError("this tor names no cookie file")
        try:
            cookie = Path(path).read_bytes()
        except OSError as e:
            raise OSError(f"cookie file unreadable: {e}") from e
        if len(cookie) != 32:
            raise OSError("the cookie is not 32 bytes")
        client_nonce = secrets.token_bytes(32)
        reply = " ".join(self.command(f"AUTHCHALLENGE SAFECOOKIE {client_nonce.hex()}"))
        server_hash = bytes.fromhex(_field(reply, "SERVERHASH") or "")
        server_nonce = bytes.fromhex(_field(reply, "SERVERNONCE") or "")
        msg = cookie + client_nonce + server_nonce
        if not hmac.compare_digest(server_hash, hmac.new(_SERVER_KEY, msg, hashlib.sha256).digest()):
            raise OSError("the control port does not know the cookie — not this tor")
        self.command("AUTHENTICATE " + hmac.new(_CLIENT_KEY, msg, hashlib.sha256).hexdigest())

    def getinfo(self, key: str) -> str:
        lines = self.command(f"GETINFO {key}")
        for ln in lines:
            if ln.startswith(key + "="):
                return ln[len(key) + 1:]
            if ln.startswith(key + "=\n") or ln.startswith(key + "\n"):
                return ln.split("\n", 1)[1]
        joined = "\n".join(lines)
        if joined.startswith(key + "="):
            return joined[len(key) + 1:]
        return ""

    def getconf(self, key: str) -> list[str]:
        vals = []
        for ln in self.command(f"GETCONF {key}"):
            name, _, val = ln.partition("=")
            if name.strip().lower() == key.lower() and val:
                vals.append(val.strip().strip('"'))
        return vals


def _field(text: str, name: str) -> Optional[str]:
    m = re.search(rf'\b{name}=("(?:[^"\\]|\\.)*"|\S+)', text)
    if not m:
        return None
    v = m.group(1)
    return v[1:-1].replace('\\"', '"').replace("\\\\", "\\") if v.startswith('"') else v


def _connect() -> Optional[_Control]:
    for target in control_targets():
        ctl = None
        try:
            ctl = _Control(target)
            ctl.authenticate()
            return ctl
        except (OSError, ValueError):
            if ctl is not None:
                ctl.close()
            continue
    return None


# ------------------------------------------------------------------ reads


_BOOT = re.compile(r"PROGRESS=(\d+)")
_SUMMARY = re.compile(r'SUMMARY="([^"]*)"')


def _onions(ctl: _Control) -> tuple[str, ...]:
    """The onion services this tor publishes: the ones added over the control
    port (current, detached), and each configured ``HiddenServiceDir`` whose
    ``hostname`` this process may read."""
    found: list[str] = []
    for key in ("onions/current", "onions/detached"):
        try:
            raw = ctl.getinfo(key)
        except OSError:
            continue
        for name in re.split(r"\s+", raw.strip()):
            if name:
                found.append(name if name.endswith(".onion") else f"{name}.onion")
    try:
        dirs = ctl.getconf("HiddenServiceDir")
    except OSError:
        dirs = []
    for d in dirs:
        try:
            host = (Path(d) / "hostname").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        found.append(host)
    return tuple(dict.fromkeys(h for h in found if _ONION.match(h)))


def daemon_status() -> Optional[TorStatus]:
    """Version, bootstrap and the published onions, or ``None`` with no tor
    this process can reach and authenticate to."""
    ctl = _connect()
    if ctl is None:
        return None
    try:
        version = ctl.getinfo("version").split(" ", 1)[0]
        phase = ctl.getinfo("status/bootstrap-phase")
        m = _BOOT.search(phase)
        s = _SUMMARY.search(phase)
        return TorStatus(version=version, bootstrap=int(m.group(1)) if m else 0,
                         summary=s.group(1) if s else "", onions=_onions(ctl), via=ctl.target)
    except OSError:
        return None
    finally:
        ctl.close()


def onions() -> tuple[str, ...]:
    st = daemon_status()
    return st.onions if st is not None else ()


_LOCAL_TARGETS = ("127.0.0.1", "localhost", "[::1]")


def _fronts(target: str, port: int) -> bool:
    host, _, p = str(target).strip().rpartition(":")
    return host in _LOCAL_TARGETS and p == str(int(port))


def fronting(port: int) -> Optional[str]:
    """The published ``.onion`` whose ``HiddenServicePort`` forwards to this
    loopback *port* (O4), or ``None``: no tor, not bootstrapped, no service
    pointing here, or its hostname not readable by this process."""
    ctl = _connect()
    if ctl is None:
        return None
    try:
        phase = ctl.getinfo("status/bootstrap-phase")
        m = _BOOT.search(phase)
        if not m or int(m.group(1)) < 100:
            return None
        current: Optional[str] = None
        for line in ctl.command("GETCONF HiddenServiceOptions"):
            name, _, val = line.partition("=")
            name, val = name.strip(), val.strip().strip('"')
            if name == "HiddenServiceDir":
                current = val
            elif name == "HiddenServicePort" and current:
                parts = val.split()
                target = parts[1] if len(parts) > 1 else f"127.0.0.1:{parts[0]}" if parts else ""
                if _fronts(target, port):
                    try:
                        host = (Path(current) / "hostname").read_text(encoding="utf-8").strip()
                    except OSError:
                        return None
                    return host if _ONION.match(host) else None
        return None
    except OSError:
        return None
    finally:
        ctl.close()


def client_auth_dirs() -> tuple[str, ...]:
    """Where this tor reads client-auth keys (``ClientOnionAuthDir``), for a
    limb or a desktop client; empty when none is set or no tor answers."""
    ctl = _connect()
    if ctl is None:
        return ()
    try:
        return tuple(ctl.getconf("ClientOnionAuthDir"))
    except OSError:
        return ()
    finally:
        ctl.close()


def reload() -> bool:
    """``SIGNAL RELOAD`` — tor rereads its config and client-auth files (O3's
    revoke). False when no tor answered or it refused."""
    ctl = _connect()
    if ctl is None:
        return False
    try:
        ctl.command("SIGNAL RELOAD")
        return True
    except OSError:
        return False
    finally:
        ctl.close()


def main() -> int:
    """Live smoke: tor's version, bootstrap and onions. Offline → 'tor: unavailable'."""
    st = daemon_status()
    if st is None:
        print("tor: unavailable")
        return 1
    print(f"tor {st.version} · bootstrap {st.bootstrap}% ({st.summary or '-'}) · via {st.via}")
    for host in st.onions:
        print(f"onion {host}")
    if not st.onions:
        print("onion (none published)")
    return 0 if st.bootstrap >= 100 else 2


if __name__ == "__main__":
    raise SystemExit(main())
