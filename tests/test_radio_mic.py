"""The radio's mic (proposals/radio.md R5): the station's own https page with
the tailnet's certificate; a recorded clip becomes words and runs as a
request; over plain http the mic says why it is not there."""

from __future__ import annotations

import datetime
import json
import socket
import ssl
import threading
import time
from types import SimpleNamespace as NS

import pytest

from tests.test_radio import STATUS
from xlii import radio


def _self_signed(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "box.tail.ts.net")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("box.tail.ts.net")]), critical=False)
            .sign(key, hashes.SHA256()))
    crt, k = tmp_path / "box.crt", tmp_path / "box.key"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(crt), str(k))
    return ctx


def _station(tmp_path, **kw):
    st = radio.Station([tmp_path / "a.mp3"], radio.Settings(port=0), source="t", status=lambda: STATUS,
                       binds=["127.0.0.1"], **kw)
    st.open()
    threading.Thread(target=lambda: [st._accept(sk, True) for sk in st.tls_socks[:1]], daemon=True).start()
    threading.Thread(target=lambda: [st._accept(sk) for sk in st.socks[:1]], daemon=True).start()
    return st


def _https(port, raw: bytes) -> tuple[str, bytes]:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s, ctx.wrap_socket(s) as c:
        c.sendall(raw)
        data = b""
        while True:
            got = c.recv(65536)
            if not got:
                break
            data += got
    head, _, body = data.partition(b"\r\n\r\n")
    return head.split(b"\r\n", 1)[0].decode(), body


def _http(port, raw: bytes) -> tuple[str, bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
        c.sendall(raw)
        data = b""
        while True:
            got = c.recv(65536)
            if not got:
                break
            data += got
    head, _, body = data.partition(b"\r\n\r\n")
    return head.split(b"\r\n", 1)[0].decode(), body


def _voice(clip: bytes, ctype="audio/webm") -> bytes:
    return (f"POST /voice HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Radio-Page: 1\r\nContent-Type: {ctype}\r\n"
            f"Content-Length: {len(clip)}\r\n\r\n").encode() + clip


def test_the_page_answers_over_https_with_the_stations_own_certificate(tmp_path):
    """source: spec proposals/radio.md R5 gate (the page served over HTTPS with the tailnet certificate; the who-gets-in check still sees the caller's tailnet address)"""
    st = _station(tmp_path, tls=_self_signed(tmp_path), hear=lambda clip: "x", ask_dj=lambda t, w: "ok")
    assert st.tls_port and st.tls_socks
    status, body = _https(st.tls_port, b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert status.endswith("200 OK") and b'id="mic"' in body
    status, body = _https(st.tls_port, b"GET /now HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    now = json.loads(body)
    assert now["mic"] is True and now["https"] == f"https://box.tail.ts.net:{st.tls_port}/"
    assert now["owner"] is True                                          # the caller's own address was read
    st.stop()


def test_a_clip_from_the_mic_becomes_words_and_runs_as_a_request(tmp_path):
    """source: spec proposals/radio.md R5 gate (records and sends a clip from a phone; the transcript is shown with dj's answer)"""
    heard: list = []
    asked: list = []
    st = _station(tmp_path, tls=_self_signed(tmp_path),
                  hear=lambda clip: heard.append((clip.suffix, clip.read_bytes())) or "put on pastel blues",
                  ask_dj=lambda text, who: asked.append(text) or "Pastel Blues is up next.")
    status, body = _https(st.tls_port, _voice(b"OPUSBYTES"))
    assert status.endswith("202 Accepted") and json.loads(body) == {"asked": "put on pastel blues"}
    assert heard == [(".webm", b"OPUSBYTES")]
    deadline = time.time() + 5
    while time.time() < deadline and (st.replies.get("this box") or {}).get("state") == "asking":
        time.sleep(0.02)
    reply = st.replies["this box"]
    assert reply == {**reply, "ask": "put on pastel blues", "line": "Pastel Blues is up next.", "heard": True}
    assert asked == ["put on pastel blues"]
    st.stop()


def test_over_plain_http_the_mic_says_why_and_a_clip_is_refused(tmp_path):
    """source: spec proposals/radio.md R5 gate (over plain HTTP the mic button says why it is not offered)"""
    st = _station(tmp_path, tls=_self_signed(tmp_path), hear=lambda clip: pytest.fail("heard over http"),
                  ask_dj=lambda t, w: "ok")
    status, body = _http(st.port, _voice(b"x"))
    assert status.endswith("403 Forbidden") and b"the mic works on the station's https page only" in body
    _status, page = _http(st.port, b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert b"Talk to dj on the https page: " in page
    assert b"Talking needs the station's https page" in page
    plain = _station(tmp_path, ask_dj=lambda t, w: "ok")
    assert plain.tls_port == 0 and plain.https_url(STATUS) == ""
    st.stop()
    plain.stop()


def test_a_clip_is_remuxed_to_ogg_and_heard_on_the_xai_key(tmp_path, monkeypatch):
    """source: spec proposals/radio.md R5 (becomes text through the voice-note path xlii already has) — Chrome records webm, the speech-to-text door takes ogg"""
    clip = tmp_path / "clip.webm"
    clip.write_bytes(b"webm")
    ran: list = []

    def run(argv, **kw):
        ran.append(argv)
        (tmp_path / "clip.ogg").write_bytes(b"ogg")
        return NS(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr("xlii.config.GlobalConfig.load", classmethod(lambda cls: NS(
        key_pairs=lambda: [NS(api_key="k")], api_base_url=lambda: "https://api.x.ai/v1")))
    got = radio.hear_clip(clip, run=run, transcribe=lambda p, **kw: f"{p.suffix}:{kw['api_key']}")
    assert got == ".ogg:k" and ran[0][ran[0].index("-c:a") + 1] == "copy"


def test_the_https_action_says_the_one_command_when_tailscale_refuses_the_user(tmp_path, monkeypatch):
    """source: live desk 2026-10-25 (tailscale has no operator user here, so `tailscale cert` refuses a normal user)"""
    from xlii import tailnet
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as card

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(tailnet, "self_status", lambda: STATUS)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/tailscale")
    monkeypatch.setattr(radio, "read_state", lambda: None)
    monkeypatch.setattr(card.subprocess, "run", lambda argv, **kw: NS(
        returncode=1, stdout="", stderr="Access denied: cert access denied"))
    with pytest.raises(Refusal, match="sudo tailscale set --operator=\\$USER"):
        card.v_https(NS(desk=""))

    def ok(argv, **kw):
        for flag in ("--cert-file", "--key-file"):
            radio.Path(argv[argv.index(flag) + 1]).write_text("pem")
        return NS(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(card.subprocess, "run", ok)
    line = card.v_https(NS(desk=""))
    crt, key = radio.tls_paths("box.tail.ts.net")
    assert line.startswith("https certificate for box.tail.ts.net") and "https://box.tail.ts.net:8743/" in line
    assert (crt.stat().st_mode & 0o777) == 0o600 and (key.stat().st_mode & 0o777) == 0o600


def test_the_tune_in_answer_names_the_https_page_once_there_is_one():
    """source: spec proposals/radio.md R5 (a mic button on the page) — the page to open is the one that can record"""
    st = {"port": 8740, "https_port": 8743, "binds": ["127.0.0.1"], "tailnet_name": "box.tail.ts.net"}
    assert radio.page_url(st) == "https://box.tail.ts.net:8743/"
    assert radio.page_url({**st, "https_port": 0}) == "http://box.tail.ts.net:8740/"
