"""The QR gallery — every code the phone may scan, one card each (``/qr``).

proposals/xlii-mojo.md §QR gallery brief. The Remote & phone panel showed two
kinds of QR that look alike — the daemon's pairing QR and the seats' contact
QRs — and its repaint dropped the pairing one, so the owner read "the QR shows
dj". The gallery is a card over the tape that keeps its state until closed:

1. **Pair this phone** — first: a fresh pairing window, its code, its expiry.
2. **Add <seat>** — one card per seat with its own address.

This module only gathers; the face draws (``face_assets/js/qr.js``). Opening
the gallery mints a pairing window, exactly as the panel's Pair button and
``xlii daemon pair`` do — the gallery is only where the codes are shown.
"""
from __future__ import annotations

from typing import Any


def gallery_state() -> dict[str, Any]:
    """``{type: qr_gallery, pairing: {...}, seats: [...]}`` — the pairing card
    (or its error, when no window could be minted) and the seat cards."""
    from xlii.daemon_lifecycle import mint_pairing_qr
    from xlii.daemon_setup_form import seat_contacts

    try:
        pairing, err = mint_pairing_qr()
    except Exception as e:  # noqa: BLE001 — the seat cards still show
        pairing, err = None, f"pairing QR failed ({type(e).__name__})"
    if pairing is None:
        pairing_card: dict[str, Any] = {"error": err or "no pairing window"}
    else:
        pairing_card = {
            "jid": pairing.get("jid") or "",
            "code": pairing.get("code_grouped") or pairing.get("code") or "",
            "qr_b64": pairing.get("qr_b64") or "",
            "expires_s": int(pairing.get("expires_s") or 0),
        }

    seats = []
    for c in seat_contacts():
        seats.append({
            "seat": str(c.get("seat") or ""),
            "jid": str(c.get("jid") or ""),
            "qr_b64": str(c.get("qr_b64") or ""),
            "why": "" if c.get("qr_b64") else str(c.get("why") or c.get("uri") or ""),
        })
    return {"type": "qr_gallery", "pairing": pairing_card, "seats": seats}


__all__ = ["gallery_state"]
