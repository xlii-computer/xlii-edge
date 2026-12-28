"""Onion pages OP4 (proposals/onion-pages.md): the payment block — shown on
an accepted version, never a form, never a key."""

from __future__ import annotations

import http.client
import threading
from urllib.parse import urlencode

import pytest

from xlii import pages, pages_inbox
from xlii.pages_inbox import RateLimit, Refused
from xlii.pages_serve import make_server, qr_svg

ADDRESS = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"


@pytest.fixture
def deal(tmp_path):
    src = tmp_path / "proposal"
    src.mkdir()
    (src / "index.html").write_text("<html><body><h1>The plan</h1></body></html>")
    store = tmp_path / "store"
    pub = pages.publish(src, base=store, allow_identity=True)
    token = pages.add_client(pub.slug, "sample-org", store)
    srv = make_server(0, base=store)
    srv.RequestHandlerClass.rate = RateLimit(gap=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"src": src, "store": store, "slug": pub.slug, "token": token, "fp": pub.fingerprint,
           "port": srv.server_address[1]}
    srv.shutdown()
    srv.server_close()


def _get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", path)
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def _accept(d, fp=None):
    body = urlencode({"choice": "accept", "fingerprint": fp or d["fp"]}).encode()
    return pages_inbox.receive(d["slug"], "sample-org", body, base=d["store"])


def test_the_block_renders_only_on_an_accepted_version_and_belongs_to_it(deal):
    """source: spec proposals/onion-pages.md (OP4 gate: the block renders only on a deal with an accept; the address belongs to the version's record)"""
    d = deal
    with pytest.raises(pages.PageError, match="no client accepted v1"):
        pages.set_payment(d["slug"], amount="0.015 BTC", address=ADDRESS, base=d["store"])
    assert _get(d["port"], f"/c/{d['token']}/pay")[0] == 404
    _accept(d)
    block = pages.set_payment(d["slug"], amount="0.015 BTC", address=ADDRESS, base=d["store"])
    assert block["version"] == 1 and block["fingerprint"] == d["fp"]
    assert block["reference"] == f"{pages_inbox.deal_id(d['slug'])}-v1"
    status, page = _get(d["port"], f"/c/{d['token']}/")
    assert f'/c/{d["token"]}/pay?v=1"'.encode() in page and b">payment</a>" in page
    status, pay = _get(d["port"], f"/c/{d['token']}/pay")
    assert status == 200 and ADDRESS.encode() in pay and b"0.015 BTC" in pay and d["fp"].encode() in pay
    (d["src"] / "index.html").write_text("<html><body><h1>The plan, revised</h1></body></html>")
    pages.publish(d["src"], update=d["slug"], base=d["store"], allow_identity=True)
    assert _get(d["port"], f"/c/{d['token']}/pay")[0] == 404                       # v2 has no block
    assert b">payment</a>" not in _get(d["port"], f"/c/{d['token']}/")[1]
    assert _get(d["port"], f"/c/{d['token']}/pay?v=1")[0] == 200                   # v1's stays v1's
    assert _get(d["port"], f"/{d['slug']}/pay")[0] == 404 and _get(d["port"], "/c/" + "A" * 22 + "/pay")[0] == 404


def test_the_qr_is_the_address_text_and_nothing_else(deal):
    """source: spec proposals/onion-pages.md (OP4 gate: the QR decodes to exactly the address text) — no decoder on the desk or the runner, so: the page's SVG is exactly the QR of the address, and not of an address one character off"""
    d = deal
    _accept(d)
    pages.set_payment(d["slug"], amount="120 USDC", address=ADDRESS, base=d["store"])
    pay = _get(d["port"], f"/c/{d['token']}/pay")[1].decode()
    svg = qr_svg(ADDRESS)
    assert svg.startswith("<svg") and svg in pay
    assert qr_svg(ADDRESS[:-1] + "x") != svg
    import qrcode

    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(ADDRESS)
    qr.make(fit=True)
    assert [seg.data for seg in qr.data_list] == [ADDRESS.encode()]                 # the payload, byte for byte


def test_no_field_anywhere_takes_payment_details_and_no_key_is_an_address(deal):
    """source: spec proposals/onion-pages.md (OP4 gate: no field anywhere on a page accepts payment details; never a key, a seed, a card number)"""
    d = deal
    _accept(d)
    pages.set_payment(d["slug"], amount="0.015 BTC", address=ADDRESS, base=d["store"])
    pay = _get(d["port"], f"/c/{d['token']}/pay")[1]
    for tag in (b"<form", b"<input", b"<textarea", b"<select"):
        assert tag not in pay
    assert b"takes no payment details" in pay
    form = _get(d["port"], f"/c/{d['token']}/respond")[1].decode()
    import re

    assert set(re.findall(r'<(?:input|textarea|select)[^>]*\bname="([a-z]+)"', form)) == {"choice", "fingerprint", "text", "signature", "key"}
    for card in ("4111 1111 1111 1111", "my card is 5500-0000-0000-0004 thanks"):
        with pytest.raises(Refused, match="card number"):
            pages_inbox.receive(d["slug"], "sample-org", urlencode({"choice": "comment", "fingerprint": d["fp"],
                                                              "text": card}).encode(), base=d["store"])
    assert not pages_inbox.card_number_in("order 1234567890123 shipped")                # not Luhn
    for key in ("xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5kejMRNNU3TGtRBeJgk33yuGBxrMPHi",
                "5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ", "0x" + "ab" * 32,
                "abandon ability able about above absent absorb abstract absurd abuse access accident"):
        with pytest.raises(pages.PageError, match="private key or a seed phrase"):
            pages.set_payment(d["slug"], amount="1 BTC", address=key, base=d["store"])
    for bad_amount in ("<script>", "1" * 41):
        with pytest.raises(pages.PageError, match="amount"):
            pages.set_payment(d["slug"], amount=bad_amount, address=ADDRESS, base=d["store"])
    assert not pages.clear_payment("../../etc") and pages.clear_payment(d["slug"], d["store"])
