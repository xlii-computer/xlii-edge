"""A seat's phone-contact QR: its own address plus its OMEMO key."""

from __future__ import annotations

import argparse
from types import SimpleNamespace

from xlii import jid_house, pairing_gate

_CFG = SimpleNamespace(xmpp={"accounts": {
    "iris": {"jid": "iris@home.example", "role": "seat", "seat": "iris"},
    "dj": {"jid": "dj@home.example", "role": "seat", "seat": "dj"},
    "throne": {"jid": "throne@home.example", "role": "throne"},
}})


def _keys(monkeypatch, known: dict[str, tuple[int, str]]):
    def fake(path):
        for local, ident in known.items():
            if str(path).endswith(f"omemo-seat-{local}.json"):
                return ident
        return None
    monkeypatch.setattr(pairing_gate, "load_own_identity", fake)


def test_a_seat_with_an_address_and_a_key_gets_a_verified_contact_link(tmp_path, monkeypatch):
    """source: owner 2026-11-01 "i also need a way to see the pair qr codes to add different agents jid's as contacts to a phone" """
    _keys(monkeypatch, {"iris": (4242, "ab" * 32)})
    contact, why = jid_house.seat_contact(_CFG, "iris", state_dir=tmp_path)
    assert why == "" and contact["jid"] == "iris@home.example"
    assert contact["uri"] == "xmpp:iris@home.example?omemo-sid-4242=" + "ab" * 32


def test_a_seat_without_an_address_or_key_names_the_missing_step(tmp_path, monkeypatch):
    """source: spec the seat contact names the step that is missing, never a guessed key"""
    _keys(monkeypatch, {})
    none, why = jid_house.seat_contact(_CFG, "sarah", state_dir=tmp_path)
    assert none is None and "`/seat jid sarah`" in why
    none, why = jid_house.seat_contact(_CFG, "dj", state_dir=tmp_path)
    assert none is None and "restart" in why and "daemon" in why


def test_seats_with_addresses_lists_only_seat_rows(tmp_path):
    """source: shape"""
    assert jid_house.seats_with_addresses(_CFG) == ["iris", "dj"]


def test_seat_qr_prints_every_seat_and_flags_the_one_not_ready(tmp_path, monkeypatch, capsys):
    """source: owner 2026-11-01 "this way i can just ask iris for pictures. or just talk to dj to launch the radio" """
    from xlii.cmds import roster as cmd
    from xlii.config import GlobalConfig

    _keys(monkeypatch, {"iris": (7, "cd" * 32)})
    monkeypatch.setattr(GlobalConfig, "load", classmethod(lambda cls, *a, **k: _CFG))
    monkeypatch.setattr(jid_house, "seat_state_dir", lambda: tmp_path)
    monkeypatch.setattr(pairing_gate, "qr_ansi", lambda uri: f"[QR {uri}]")
    rc = cmd.cmd_seat_qr(argparse.Namespace(name=""))
    cap = capsys.readouterr()
    assert rc == 1
    assert "[QR xmpp:iris@home.example?omemo-sid-7=" in cap.out
    assert "dj's address has no OMEMO key yet" in cap.err


def test_the_setup_pane_points_at_the_qr_gallery_instead_of_painting_seat_qrs():
    """source: owner 2026-11-01 "i also need a way to see the pair qr codes to add different agents jid's as contacts to a phone" — met by the QR gallery since 2026-11-08 ("its just weird that 'dj' is the default shown when no button is pressed")"""
    from xlii.daemon_setup_form import form_spec

    snap = {"daemon_running": True, "jid": "throne@home.example"}
    html = form_spec(snap)["html"]
    assert 'data-act="qr">QR codes' in html and 'data-act="qr">Show pairing QR' in html
    assert "contact QR" not in html and "Seat contacts" not in html