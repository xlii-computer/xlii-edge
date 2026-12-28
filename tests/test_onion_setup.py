"""xlii's own tor and the onion door's client keys (proposals/onion-rung.md O2–O3)."""

from __future__ import annotations

import base64
import stat
from argparse import Namespace

import pytest

from xlii import onion_setup as O
from xlii import tor

HOST = "q" * 56 + ".onion"


@pytest.fixture
def inst(tmp_path, monkeypatch):
    monkeypatch.setattr(tor, "instance_dir", lambda: tmp_path / "tor")
    monkeypatch.setattr(O, "instance_dir", lambda: tmp_path / "tor")
    monkeypatch.setenv(tor.ENV_CONTROL, f"unix:{tmp_path / 'no-tor.sock'}")   # no tor answers
    return tmp_path / "tor"


def _published(inst):
    d = inst / "hs" / "door"
    d.mkdir(parents=True, exist_ok=True)
    (d / "hostname").write_text(HOST + "\n")


def test_the_torrc_publishes_one_onion_and_proxies_nothing(inst):
    """source: spec proposals/onion-rung.md (the egress law: provider traffic never touches Tor; Tor owns the exposure, the bind stays loopback)"""
    path = O.write_torrc(8765)
    text = path.read_text()
    assert "SocksPort 0" in text and "HiddenServicePort 80 127.0.0.1:8765" in text
    for never in ("TransPort", "DNSPort", "SocksPort 9050", "0.0.0.0"):
        assert never not in text, never
    assert f'ControlSocket "{inst / "control.sock"}"' in text and "CookieAuthentication 1" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((inst / "hs" / "door").stat().st_mode) == 0o700     # tor refuses a looser service dir
    with pytest.raises(O.OnionError, match="exists"):
        O.write_torrc(8765)
    assert O.write_torrc(9000, force=True).read_text().count("127.0.0.1:9000") == 1
    with pytest.raises(O.OnionError, match="1–65535"):
        O.torrc_text(70000)


def test_a_client_key_puts_the_public_half_here_and_hands_out_the_private_half_once(inst):
    """source: spec proposals/onion-rung.md (O3: generates the x25519 pair, installs the public half into authorized_clients/, emits the private half)"""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    with pytest.raises(O.OnionError, match="not published yet"):
        O.new_client("phone")
    _published(inst)
    key = O.new_client("Phone")
    assert key.name == "phone" and key.auth_file == inst / "hs" / "door" / "authorized_clients" / "phone.auth"
    public = key.auth_file.read_text().strip()
    assert public.startswith("descriptor:x25519:") and len(public.split(":")[-1]) == 52
    onion, rest = key.private_line.split(":", 1)
    assert onion == HOST[:-6] and rest.startswith("descriptor:x25519:")
    priv = base64.b32decode(rest.split(":")[-1] + "====")
    derived = X25519PrivateKey.from_private_bytes(priv).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    assert public.split(":")[-1] == base64.b32encode(derived).decode().rstrip("=")      # the halves pair up
    assert rest.split(":")[-1] not in "".join(p.read_text() for p in inst.rglob("*") if p.is_file())
    assert stat.S_IMODE(key.auth_file.stat().st_mode) == 0o600
    with pytest.raises(O.OnionError, match="already holds a key"):
        O.new_client("phone")
    with pytest.raises(O.OnionError, match="a client name"):
        O.new_client("../etc")
    assert O.list_clients() == ["phone"]


def test_revoking_a_client_removes_its_key_and_says_whether_tor_reloaded(inst):
    """source: spec proposals/onion-rung.md (O3: revocation is one file, then SIGNAL RELOAD)"""
    _published(inst)
    O.new_client("laptop")
    assert O.revoke("laptop") == (True, False)            # removed; no tor answered the reload
    assert O.list_clients() == [] and O.revoke("laptop") == (False, False)


def test_the_command_writes_the_torrc_and_mints_a_key(inst, capsys):
    """source: owner 2026-11-03 "this is parrot os. we have tor" — xlii's own tor, started by the owner, no root"""
    from xlii.cmds.tor import cmd_tor_auth_ls, cmd_tor_auth_new, cmd_tor_auth_revoke, cmd_tor_setup, cmd_tor_status

    assert cmd_tor_setup(Namespace(door=8765, force=False)) == 0
    out = capsys.readouterr().out
    assert f"tor -f {inst / 'torrc'}" in out and "no root" in out and "xlii tor status" in out
    assert cmd_tor_auth_new(Namespace(name="phone", no_qr=True)) == 1
    assert "not published yet" in capsys.readouterr().err
    _published(inst)
    assert cmd_tor_auth_new(Namespace(name="phone", no_qr=True)) == 0
    out = capsys.readouterr().out
    assert "Shown once, not kept on this box" in out and f"{HOST[:-6]}:descriptor:x25519:" in out
    assert "tor reads the key on its next start" in out
    assert cmd_tor_auth_ls(Namespace()) == 0 and capsys.readouterr().out.strip() == "phone"
    assert cmd_tor_auth_revoke(Namespace(name="phone")) == 0
    assert cmd_tor_status(Namespace()) == 1 and "tor: unavailable" in capsys.readouterr().out


def test_orbot_gets_the_onion_and_the_key_as_two_fields(inst, capsys):
    """source: owner 2026-11-03 "just two text input lines.. one for .onion. and the other for a x25519 provate key in base32" """
    from xlii.cmds.tor import cmd_tor_auth_new

    _published(inst)
    assert cmd_tor_auth_new(Namespace(name="phone", no_qr=True)) == 0
    out = capsys.readouterr().out
    onion_line = next(ln for ln in out.splitlines() if ln.strip().startswith("onion:"))
    key_line = next(ln for ln in out.splitlines() if ln.strip().startswith("key:"))
    assert onion_line.split()[-1] == HOST
    key = key_line.split()[-1]
    assert len(key) == 52 and set(key) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")      # base32, no padding
    assert f"{HOST[:-6]}:descriptor:x25519:{key}" in out                              # the desktop line agrees
    assert "v3 Onion Client Authentication" in out
