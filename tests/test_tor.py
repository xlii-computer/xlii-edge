"""xlii/tor.py — the local tor's control port (proposals/onion-rung.md O1).

A fake control port on a unix socket serves canned replies and speaks real
SAFECOOKIE, the tailnet.py test discipline: no tor needs to be installed."""

from __future__ import annotations

import hashlib
import hmac
import socket
import threading
from pathlib import Path

import pytest

from xlii import tor

ONION_A = "a" * 56 + ".onion"
ONION_B = "b" * 56 + ".onion"
ONION_C = "c" * 56 + ".onion"


class FakeTor:
    """A control port: PROTOCOLINFO, AUTHCHALLENGE, AUTHENTICATE, GETINFO,
    GETCONF, SIGNAL. *knows_cookie* False answers the challenge with a wrong
    hash (a port that is not this tor)."""

    def __init__(self, path: Path, cookie_file: Path, *, methods: str = "COOKIE,SAFECOOKIE",
                 knows_cookie: bool = True, hs_dirs: tuple[str, ...] = (), hs_port: str = "80 127.0.0.1:8780",
                 bootstrap: int = 100) -> None:
        self.path, self.cookie_file, self.methods = path, cookie_file, methods
        self.knows_cookie, self.hs_dirs, self.hs_port, self.bootstrap = knows_cookie, hs_dirs, hs_port, bootstrap
        self.seen: list[str] = []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(4)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        buf = b""
        nonce = b""
        authed = False
        with conn:
            while True:
                while b"\r\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                line, buf = buf.split(b"\r\n", 1)
                cmd = line.decode()
                self.seen.append(cmd)
                conn.sendall(self._reply(cmd, nonce_box := [nonce], authed).encode())
                nonce = nonce_box[0]
                if cmd.startswith("AUTHENTICATE"):
                    authed = True

    def _reply(self, cmd: str, nonce_box: list, authed: bool) -> str:
        cookie = self.cookie_file.read_bytes()
        if cmd == "PROTOCOLINFO 1":
            return (f'250-PROTOCOLINFO 1\r\n250-AUTH METHODS={self.methods} COOKIEFILE="{self.cookie_file}"\r\n'
                    '250-VERSION Tor="0.4.9.12"\r\n250 OK\r\n')
        if cmd.startswith("AUTHCHALLENGE SAFECOOKIE "):
            client_nonce = bytes.fromhex(cmd.split()[-1])
            server_nonce = b"\x07" * 32
            key = cookie if self.knows_cookie else b"\x00" * 32
            msg = key + client_nonce + server_nonce
            server_hash = hmac.new(tor._SERVER_KEY, msg, hashlib.sha256).hexdigest()
            nonce_box[0] = client_nonce + server_nonce
            return f"250 AUTHCHALLENGE SERVERHASH={server_hash} SERVERNONCE={server_nonce.hex()}\r\n"
        if cmd.startswith("AUTHENTICATE"):
            want = hmac.new(tor._CLIENT_KEY, cookie + nonce_box[0], hashlib.sha256).hexdigest()
            ok = cmd == "AUTHENTICATE" and "NULL" in self.methods or cmd.split()[-1] == want
            return "250 OK\r\n" if ok else "515 Authentication failed\r\n"
        if not authed:
            return "514 Authentication required.\r\n"
        if cmd == "GETINFO version":
            return "250-version=0.4.9.12 (git-abc)\r\n250 OK\r\n"
        if cmd == "GETINFO status/bootstrap-phase":
            return (f'250-status/bootstrap-phase=NOTICE BOOTSTRAP PROGRESS={self.bootstrap} TAG=done '
                    'SUMMARY="Done"\r\n250 OK\r\n')
        if cmd == "GETINFO onions/current":
            return f"250+onions/current=\r\n{ONION_A[:-6]}\r\n.\r\n250 OK\r\n"
        if cmd == "GETINFO onions/detached":
            return f"250-onions/detached={ONION_B[:-6]}\r\n250 OK\r\n"
        if cmd == "GETCONF HiddenServiceDir":
            if not self.hs_dirs:
                return "250 HiddenServiceDir\r\n"
            return "".join(f"250-HiddenServiceDir={d}\r\n" for d in self.hs_dirs[:-1]) + \
                f"250 HiddenServiceDir={self.hs_dirs[-1]}\r\n"
        if cmd == "GETCONF HiddenServiceOptions":
            lines = []
            for d in self.hs_dirs:
                lines += [f"HiddenServiceDir={d}", f"HiddenServicePort={self.hs_port}"]
            if not lines:
                return "250 HiddenServiceOptions\r\n"
            return "".join(f"250-{ln}\r\n" for ln in lines[:-1]) + f"250 {lines[-1]}\r\n"
        if cmd == "GETCONF ClientOnionAuthDir":
            return "250 ClientOnionAuthDir=/home/user/.tor/auth\r\n"
        if cmd == "SIGNAL RELOAD":
            return "250 OK\r\n"
        return "510 Unrecognized command\r\n"

    def close(self) -> None:
        self.srv.close()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    cookie = tmp_path / "control.authcookie"
    cookie.write_bytes(b"\x42" * 32)
    made: list[FakeTor] = []

    def start(**kw) -> FakeTor:
        sock = Path(tempfile_dir()) / f"c{len(made)}.sock"
        f = FakeTor(sock, cookie, **kw)
        made.append(f)
        monkeypatch.setenv(tor.ENV_CONTROL, f"unix:{sock}")
        return f

    yield start
    for f in made:
        f.close()


def tempfile_dir() -> str:
    import tempfile

    return tempfile.mkdtemp(prefix="xt")          # a short path: AF_UNIX caps it near 108 bytes


def test_no_tor_reads_as_an_absent_rung(monkeypatch, tmp_path):
    """source: spec proposals/onion-rung.md (O1: every failure — no tor, no cookie, refused — returns None/absent)"""
    monkeypatch.setenv(tor.ENV_CONTROL, f"unix:{tmp_path / 'nothing.sock'}")
    assert tor.daemon_status() is None and tor.onions() == () and tor.client_auth_dirs() == ()
    assert tor.reload() is False
    monkeypatch.setenv(tor.ENV_CONTROL, "127.0.0.1:1")                # refused
    assert tor.daemon_status() is None


def test_a_safecookie_tor_reports_its_bootstrap_and_every_onion_it_publishes(fake, tmp_path, capsys):
    """source: spec proposals/onion-rung.md (O1 gate: live smoke prints bootstrap + onion list; onions/current + HiddenServiceDir fallback)"""
    hs = tmp_path / "hs"
    hs.mkdir()
    (hs / "hostname").write_text(ONION_C + "\n")
    f = fake(hs_dirs=(str(hs), str(tmp_path / "unreadable-dir")))
    st = tor.daemon_status()
    assert st is not None and st.version == "0.4.9.12" and st.bootstrap == 100 and st.summary == "Done"
    assert st.onions == (ONION_A, ONION_B, ONION_C) and st.via.startswith("unix:")
    assert any(c.startswith("AUTHCHALLENGE SAFECOOKIE ") for c in f.seen)
    assert tor.client_auth_dirs() == ("/home/user/.tor/auth",)
    assert tor.main() == 0
    out = capsys.readouterr().out
    assert "tor 0.4.9.12 · bootstrap 100% (Done)" in out and f"onion {ONION_C}" in out


def test_a_port_that_does_not_know_the_cookie_gets_nothing_derived_from_it(fake):
    """source: invariant SAFECOOKIE: a process squatting the control port while tor is off is never sent the cookie or a proof made from it"""
    f = fake(knows_cookie=False)
    assert tor.daemon_status() is None
    assert not any(c.startswith("AUTHENTICATE") for c in f.seen)
    assert (b"\x42" * 32).hex() not in " ".join(f.seen)


def test_plain_cookie_auth_is_refused(fake):
    """source: invariant xlii never sends a raw cookie: a tor that offers only COOKIE is not used"""
    f = fake(methods="COOKIE")
    assert tor.daemon_status() is None
    assert f.seen == ["PROTOCOLINFO 1"]


def test_a_tor_with_no_auth_is_read_and_reload_signals_it(fake):
    """source: spec proposals/onion-rung.md (O3 revoke: SIGNAL RELOAD over O1's control connection)"""
    f = fake(methods="NULL")
    assert tor.daemon_status() is not None
    assert tor.reload() is True and "SIGNAL RELOAD" in f.seen


def test_xliis_own_instance_is_tried_before_the_system_tor(monkeypatch):
    """source: owner 2026-11-03 "this is parrot os. we have tor" — xlii runs its own tor, never Parrot's machine-wide anonsurf config"""
    monkeypatch.delenv(tor.ENV_CONTROL, raising=False)
    targets = tor.control_targets()
    assert targets == [f"unix:{tor.own_control_socket()}", "127.0.0.1:9051"]
    assert tor.own_control_socket().parent == tor.instance_dir() and tor.instance_dir().parts[-2:] == ("xlii", "tor")
    monkeypatch.setenv(tor.ENV_CONTROL, "127.0.0.1:9151")
    assert tor.control_targets() == ["127.0.0.1:9151"]
