"""The QR gallery (xlii/qr_gallery.py, /qr on the face): every scannable code
as one card, the pairing code first, held until closed."""
from __future__ import annotations

from pathlib import Path

from xlii import qr_gallery

PAIRING = {"jid": "throne@home.example", "device_id": 1000002, "fingerprint": "ab",
           "uri": "xmpp:throne@home.example?omemo", "code": "F35K8H2E",
           "code_grouped": "F35K-8H2E", "qr_b64": "UE5H", "expires_s": 600}
DJ = {"seat": "dj", "jid": "dj@home.example", "uri": "xmpp:dj@home.example", "qr_b64": "REo="}


def _wire(monkeypatch, pairing=PAIRING, err="", seats=(DJ,)):
    monkeypatch.setattr("xlii.daemon_lifecycle.mint_pairing_qr", lambda: (pairing, err))
    monkeypatch.setattr("xlii.daemon_setup_form.seat_contacts", lambda: list(seats))


def test_the_pairing_card_comes_first_with_its_code_and_expiry(monkeypatch):
    """source: spec proposals/xlii-mojo.md §QR gallery brief (Pair this phone — first and largest: the pairing QR, the code, a countdown to expiry)"""
    _wire(monkeypatch)
    st = qr_gallery.gallery_state()
    assert st["type"] == "qr_gallery"
    assert st["pairing"] == {"jid": "throne@home.example", "code": "F35K-8H2E",
                             "qr_b64": "UE5H", "expires_s": 600}


def test_each_seat_with_an_address_gets_its_own_card(monkeypatch):
    """source: owner 2026-11-08 — "it still shows dj only … at least labels it as dj" (the seat card is labelled Add dj, apart from the pairing card)"""
    no_qr = {"seat": "sarah", "why": "no address yet"}
    _wire(monkeypatch, seats=(DJ, no_qr))
    seats = qr_gallery.gallery_state()["seats"]
    assert seats == [
        {"seat": "dj", "jid": "dj@home.example", "qr_b64": "REo=", "why": ""},
        {"seat": "sarah", "jid": "", "qr_b64": "", "why": "no address yet"},
    ]


def test_a_pairing_failure_is_said_and_the_seat_cards_still_show(monkeypatch):
    """source: spec proposals/xlii-mojo.md §QR gallery brief — a missing daemon identity must not blank the gallery"""
    _wire(monkeypatch, pairing=None, err="OMEMO identity missing")
    st = qr_gallery.gallery_state()
    assert st["pairing"] == {"error": "OMEMO identity missing"} and st["seats"][0]["seat"] == "dj"


def test_the_face_sends_the_gallery_and_refuses_it_on_the_glass(monkeypatch, tmp_path):
    """source: spec proposals/xlii-mojo.md §QR gallery brief — opening it mints a pairing window, so pairing opens at the desk, never on the glass"""
    from tests.test_image_preview import _server

    _wire(monkeypatch)
    server, sent = _server(tmp_path)
    server.handle_qr_gallery({}, glass=True)
    assert [m["type"] for m in sent] == ["meta_message"] and "desk" in sent[0]["text"]
    sent.clear()
    server.handle_qr_gallery({})
    assert sent and sent[-1]["type"] == "qr_gallery" and sent[-1]["pairing"]["code"] == "F35K-8H2E"


def test_slash_qr_opens_the_gallery_on_the_face(monkeypatch, tmp_path):
    """source: spec proposals/xlii-mojo.md §QR gallery brief (/qr opens the popup)"""
    from tests.test_image_preview import _server

    _wire(monkeypatch)
    server, sent = _server(tmp_path)
    assert server._try_face_qr_command("/qr") is True
    assert sent[-1]["type"] == "qr_gallery"
    assert server._try_face_qr_command("/qrx") is False and server._try_face_qr_command("/qr now") is False


def test_the_panels_pair_button_opens_the_gallery(monkeypatch, tmp_path):
    """source: owner 2026-11-08 — the panel's pairing QR was wiped by the next repaint; its button now opens the gallery that holds it"""
    from tests.test_image_preview import _server
    from xlii.daemon_setup_form import render_form_html, form_spec

    _wire(monkeypatch)
    html = render_form_html(form_spec({"daemon_running": False}, None, seats=[]))
    assert 'data-act="qr">Show pairing QR' in html
    server, sent = _server(tmp_path)
    server.handle_daemon_action({"verb": "qr"})
    assert sent[-1]["type"] == "qr_gallery"


def test_the_card_and_its_module_are_on_the_page():
    """source: spec proposals/xlii-mojo.md §QR gallery brief (a face overlay like the preview card)"""
    root = Path(qr_gallery.__file__).parent / "face_assets"
    html = (root / "index.html").read_text(encoding="utf-8")
    app = (root / "js" / "app.js").read_text(encoding="utf-8")
    assert 'id="qr"' in html and 'id="qr-list"' in html and 'id="qr-new"' in html
    assert './qr.js' in app and 'case "qr_gallery"' in app and "qrOnGlass(" in app
