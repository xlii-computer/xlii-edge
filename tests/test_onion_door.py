"""The conscious onion door, status and Doctor (proposals/onion-rung.md O4–O5)."""

from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from tests.test_tor import fake  # noqa: F401 — the fake control port fixture
from xlii import onion_door, tor

HOST = "d" * 56 + ".onion"


@pytest.fixture(autouse=True)
def _not_fronted():
    onion_door.set_fronted(None)
    yield
    onion_door.set_fronted(None)


def _hs(tmp_path):
    d = tmp_path / "hs"
    d.mkdir(exist_ok=True)
    (d / "hostname").write_text(HOST + "\n")
    return str(d)


def test_the_door_starts_only_when_a_live_onion_fronts_its_port(fake, tmp_path, monkeypatch):  # noqa: F811
    """source: spec proposals/onion-rung.md (O4 gate: the flag refuses without tor / without a published onion)"""
    assert onion_door.verify(0)[1].startswith("--onion-fronted needs the port")
    monkeypatch.setenv(tor.ENV_CONTROL, f"unix:{tmp_path / 'none.sock'}")
    assert onion_door.verify(8780) == (None, onion_door.verify(8780)[1]) and "no tor answers" in onion_door.verify(8780)[1]
    fake(hs_dirs=(_hs(tmp_path),), hs_port="80 127.0.0.1:8780")
    assert onion_door.verify(8780) == (HOST, "")
    host, why = onion_door.verify(9999)
    assert host is None and "publishes no onion that forwards to 127.0.0.1:9999" in why


def test_a_half_bootstrapped_tor_is_not_a_door_yet(fake, tmp_path):  # noqa: F811
    """source: spec proposals/onion-rung.md (O4: no silent "I thought I was private")"""
    fake(hs_dirs=(_hs(tmp_path),), bootstrap=40)
    assert tor.fronting(8780) is None
    assert "40% bootstrapped" in onion_door.verify(8780)[1]


def test_serve_face_refuses_an_onion_it_cannot_see(tmp_path, monkeypatch, capsys):
    """source: spec proposals/onion-rung.md (O4: asserts via O1 that a live onion fronts this port, refuses otherwise)"""
    from xlii.serve_face.http import serve_face

    monkeypatch.setenv(tor.ENV_CONTROL, f"unix:{tmp_path / 'none.sock'}")
    assert serve_face(tmp_path, port=8780, onion_fronted=True, boot=SimpleNamespace()) == 1
    assert "--onion-fronted refused: no tor answers" in capsys.readouterr().err
    assert serve_face(tmp_path, host="192.0.2.5", expose=True, port=8780, onion_fronted=True,
                      boot=SimpleNamespace()) == 1
    assert "binds loopback only" in capsys.readouterr().err
    assert onion_door.fronted() is None


def test_an_onion_door_refuses_a_sitting_bound_to_one_device():
    """source: spec proposals/onion-rung.md (O4: --for <device> sittings refuse to open, rather than silently not enforcing)"""
    from xlii.repl_cmds.remote_lab import h_remote_control

    said: list = []
    console = SimpleNamespace(print=lambda t, *a, **k: said.append(str(t)))
    onion_door.set_fronted(HOST, 8780)
    assert onion_door.transport_word() == "onion"
    assert h_remote_control("/remote-control open --for phone", {"console": console}) is True
    assert said and "onion-fronted" in said[-1] and "per-connection identity" in said[-1]
    assert onion_door.device_refusal("") == ""
    onion_door.set_fronted(None)
    assert onion_door.device_refusal("phone") == "" and onion_door.transport_word() == "loopback"


def test_status_shows_each_rung_present_and_leaves_out_the_absent(monkeypatch):
    """source: spec proposals/onion-rung.md (O5 gate: status renders the rung states against faked helpers)"""
    from xlii import status, tailnet

    monkeypatch.setattr(tailnet, "self_status", lambda: None)
    monkeypatch.setattr(tor, "daemon_status", lambda: None)
    assert status.transports_line() == "transports loopback"
    monkeypatch.setattr(tailnet, "self_status", lambda: SimpleNamespace(up=True, ipv4="100.64.0.2"))
    monkeypatch.setattr(tor, "daemon_status", lambda: tor.TorStatus("0.4.9.12", 60, "x"))
    assert status.transports_line() == "transports loopback · tailnet (up, 100.64.0.2) · onion (tor 60%, none published)"
    monkeypatch.setattr(tor, "daemon_status", lambda: tor.TorStatus("0.4.9.12", 100, "Done", onions=(HOST,)))
    assert "onion (published, dddddd…dddddd.onion)" in status.transports_line()
    onion_door.set_fronted(HOST, 8780)
    assert "onion (this face, dddddd…dddddd.onion → :8780)" in status.transports_line()


def test_doctor_names_each_onion_misconfiguration_and_is_silent_without_one(tmp_path, monkeypatch):
    """source: spec proposals/onion-rung.md (O5: doctor catches bootstrap < 100%, onion dir permissions, a recipe forwarding to a port nothing listens on)"""
    from xlii import onion_setup as O

    monkeypatch.setattr(O, "instance_dir", lambda: tmp_path / "tor")
    assert O.doctor_checks() == []                                  # never set up: Doctor says nothing
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    O.write_torrc(port)
    monkeypatch.setattr(tor, "daemon_status", lambda: None)
    assert [r[0] for r in O.doctor_checks()] == ["warn"] and "not running" in O.doctor_checks()[0][1]
    (tmp_path / "tor" / "hs" / "door").chmod(0o750)
    assert O.doctor_checks()[0][0] == "bad" and "readable by others" in O.doctor_checks()[0][1]
    (tmp_path / "tor" / "hs" / "door").chmod(0o700)
    monkeypatch.setattr(tor, "daemon_status", lambda: tor.TorStatus("0.4.9.12", 30, "x"))
    msgs = " · ".join(r[1] for r in O.doctor_checks())
    assert "30% bootstrapped" in msgs and "no client keys" in msgs and "nothing listens" not in msgs
    srv.close()
    assert "nothing listens" in " · ".join(r[1] for r in O.doctor_checks())
    monkeypatch.setattr(tor, "daemon_status", lambda: tor.TorStatus("0.4.9.12", 100, "Done"))
    (tmp_path / "tor" / "hs" / "door" / "hostname").write_text(HOST + "\n")
    O.new_client("phone")
    live = socket.socket()
    live.bind(("127.0.0.1", 0))
    live.listen(1)
    O.write_torrc(live.getsockname()[1], force=True)
    try:
        rows = O.doctor_checks()
        assert rows == [("ok", "onion door published (dddddd…dddddd.onion), 1 client key(s)", "")]
    finally:
        live.close()


def test_the_face_prints_its_onion_link_and_a_qr_when_an_onion_fronts_it():
    """source: owner 2026-11-03 "make the face print its onion link and qr" — the token had to reach the phone by a hand-made script"""
    assert onion_door.link_lines("tok123") == []                      # no onion in front: nothing extra
    onion_door.set_fronted(HOST, 8780)
    lines = onion_door.link_lines("tok123", qr=False)
    assert f"serve-face: http://{HOST}/?token=tok123" in lines
    assert any("Tor Browser" in ln and "refuse .onion" in ln for ln in lines)
    assert "never paste it into a chat" in lines[-1]
    assert onion_door.link_lines("", qr=False) == []
    try:
        import qrcode  # noqa: F401
    except ImportError:
        return                                                        # CI has no qrcode extra: the link stands alone
    with_qr = onion_door.link_lines("tok123")
    assert len(with_qr) == len(lines) + 1 and "▄" in with_qr[2]


def test_serve_face_prints_the_onion_lines_after_its_own_url():
    """source: shape"""
    import inspect

    from xlii.serve_face import http

    src = inspect.getsource(http.serve_face)
    url = src.index('print(f"serve-face: http://{host}:{bound_port}/?token={auth_token}"')
    assert url < src.index("onion_door.link_lines(auth_token)")
