"""The Google cards on the stock cast (proposals antigravity-google-parity.md
§4.1, gate A3): gmail and gcal on courier, gdrive on courier, biff and scribe —
and a compartment not signed in on this install adds nothing to a seat's
prompt (no ledger line, no note, no hand on Mojo's line).

Everything reads the compartment markers in a throwaway config dir; no vault,
no keyring, no network."""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "personas")
    return tmp_path


def _connect(name: str) -> None:
    """Write the non-secret marker a finished sign-in leaves (google_oauth._write_marker)."""
    from xlii import google_oauth as go

    path = go.marker_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"connected": True, "scope": " ".join(go.compartment(name).scopes), "at": 1}))


def _no_vault(monkeypatch):
    from xlii.vault import Vault

    def refuse(*a, **k):
        raise AssertionError("the vault was opened")

    monkeypatch.setattr(Vault, "unlock", classmethod(lambda cls, *a, **k: refuse()))


def test_the_shipped_loadouts_carry_the_google_cards_the_spec_names():
    """source: spec proposals/antigravity-google-parity.md §4.1 + proposals/secretary-seat.md #67 (gcal moved from courier to secretary; gmail to courier; gdrive to courier, biff and scribe)"""
    from xlii.seat_caps import document_cards_only
    from xlii.stock_seats import STOCK_SEATS, stock_loadout

    courier, secretary, biff, scribe = (
        stock_loadout(STOCK_SEATS[n]) for n in ("courier", "secretary", "biff", "scribe")
    )
    assert courier == ["bluesky_chat", "bluesky", "bluesky_login", "x", "xtwitter", "gmail", "gdrive"]
    assert secretary == ["gcal"]
    assert biff[-1] == "gdrive" and "sqlite3" in biff and "gmail" not in biff
    assert scribe == ["pypdf", "poppler", "gdrive", "gemini-study"] and document_cards_only(scribe)   # still a document compartment
    gmail_holders = {n for n, s in STOCK_SEATS.items() if "gmail" in stock_loadout(s)}
    gcal_holders = {n for n, s in STOCK_SEATS.items() if "gcal" in stock_loadout(s)}
    assert gmail_holders == {"courier"}
    assert gcal_holders == {"secretary"}                                            # calendar: one holder (secretary)


def test_compartment_status_and_linked_cards_read_the_markers_only(cfg_env, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §4.1 (gated by google_oauth.compartment_status() so unlinked compartments stay silent)"""
    from xlii import google_oauth as go

    _no_vault(monkeypatch)
    assert go.compartment_status() == {"drive": False, "gmail": False, "calendar": False, "drive_files": False}
    assert go.card_compartment("gcal") == "calendar" and go.card_compartment("gdrive") == "drive"
    assert go.card_compartment("pypdf") == ""
    ids = ["pypdf", "gmail", "gcal", "gdrive", "poppler"]
    assert go.linked_cards(ids) == ["pypdf", "poppler"]
    _connect("gmail")
    assert go.compartment_status()["gmail"] is True
    assert go.linked_cards(ids) == ["pypdf", "gmail", "poppler"]
    go.marker_path("calendar").write_text("not json")                 # an unreadable marker: not connected
    assert go.linked_cards(ids) == ["pypdf", "gmail", "poppler"]
    assert go.linked_cards(["pypdf"], status={}) == ["pypdf"]          # no Google card: nothing read at all


def test_an_unlinked_compartment_adds_no_line_to_the_seats_house_block(cfg_env, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md gate A3 (unlinked Workspace compartments emit zero nag in seat prompts)"""
    from xlii.opening_shop import LINKED_CARD_NOTES, opening_shop, seat_cards
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("courier")[0]
    assert install_stock_seat("secretary")[0]
    _no_vault(monkeypatch)
    block = opening_shop("courier")
    assert "bluesky_chat" in block
    for word in ("gmail", "gcal", "gdrive", "Google", "calendar", "Drive"):
        assert word not in block, word
    assert "gcal" not in opening_shop("secretary")
    assert [pid for pid, _s, _g in seat_cards("courier")] == ["bluesky_chat", "bluesky", "bluesky_login", "xtwitter"]
    assert seat_cards("secretary") == []
    _connect("gmail")
    cards = {pid: sigs for pid, _state, sigs in seat_cards("courier")}
    assert list(cards) == ["bluesky_chat", "bluesky", "bluesky_login", "xtwitter", "gmail"]
    assert "search {query}" in cards["gmail"] and "create-draft {to, subject, body}" in cards["gmail"]
    block = opening_shop("courier")
    assert LINKED_CARD_NOTES["gmail"] in block and "nothing ever sends" in block
    assert "gcal" not in block and "gdrive" not in block                # still not signed in: still silent
    _connect("calendar")
    _connect("drive")
    assert LINKED_CARD_NOTES["gdrive"] in opening_shop("courier")
    assert LINKED_CARD_NOTES["gcal"] in opening_shop("secretary")


def test_mojos_hands_line_names_a_google_card_only_once_it_is_signed_in(cfg_env, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §4.1 (unlinked compartments stay silent)"""
    from xlii.opening_shop import hands_line
    from xlii.stock_seats import install_stock_seat

    for name in ("courier", "scribe"):
        assert install_stock_seat(name)[0]
    _no_vault(monkeypatch)
    line = hands_line()
    assert "courier: bluesky, bluesky_chat, bluesky_login, xtwitter ·" in line and "scribe: gemini-study, poppler, pypdf." in line   # by card id
    assert "gmail" not in line and "gdrive" not in line and "gcal" not in line
    _connect("drive")
    line = hands_line()
    assert "courier: bluesky, bluesky_chat, bluesky_login, gdrive, xtwitter ·" in line and "scribe: gdrive, gemini-study, poppler, pypdf." in line
    assert "gmail" not in line


def test_an_installed_seat_is_never_rewritten_with_the_new_loadout_but_restock_brings_it(cfg_env):
    """source: invariant an existing seat or persona is never overwritten — the owner's edits outrank stock — unless /seat restock"""
    from xlii.persona import Persona
    from xlii.roster import Roster, Seat, save_roster
    from xlii.seat_room import parse_loadout_plugins
    from xlii.stock_seats import install_stock_seat

    personas = cfg_env / "personas"
    personas.mkdir()
    (personas / "courier.md").write_text("---\nid: courier\nplugins: [bluesky_chat]\n---\nmine\n")
    save_roster(Roster(seats={"courier": Seat(name="courier", persona="courier", role="my courier", plugins=True)}))
    installed, note = install_stock_seat("courier")
    assert not installed and "persona kept" in note and "seat kept" in note
    assert parse_loadout_plugins(Persona("courier").loadout()) == ["bluesky_chat"]
    installed, note = install_stock_seat("courier", refresh=True)
    assert installed and "refreshed" in note
    assert parse_loadout_plugins(Persona("courier").loadout()) == ["bluesky_chat", "bluesky", "bluesky_login", "x", "xtwitter",
                                                                     "gmail", "gdrive"]


def test_the_cards_stay_on_the_loadout_and_callable_while_unlinked(cfg_env, monkeypatch):
    """source: invariant the gate is the prompt's lines, never the hands — an unlinked card stays subscribed and its call says how to connect"""
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import google_common as gc
    from xlii.stock_seats import STOCK_SEATS, stock_loadout

    _no_vault(monkeypatch)                     # the refusal reads no token: the marker says no first
    assert "gmail" in stock_loadout(STOCK_SEATS["courier"])
    with pytest.raises(Refusal, match="Gmail is not connected — `xlii auth google gmail`"):
        gc.call("gmail", "GET", "https://gmail.googleapis.com/gmail/v1/users/me/threads?maxResults=1", "inbox")


def test_mojos_hands_line_names_the_x_card_only_once_x_is_signed_in(cfg_env, monkeypatch):
    """source: live 2026-11-17 20:03 desk face — courier reached for xtwitter's unset app token while the owner's X sign-in sat unused"""
    from xlii.opening_shop import hands_line
    from xlii.stock_seats import install_stock_seat
    from xlii.x_oauth import _write_marker

    assert install_stock_seat("courier")[0]
    _no_vault(monkeypatch)
    assert "courier: bluesky, bluesky_chat, bluesky_login, xtwitter." in hands_line()
    _write_marker(True, scopes=("tweet.read", "users.read"), who={"id": "1", "username": "xlii_computer"})
    assert "courier: bluesky, bluesky_chat, bluesky_login, x, xtwitter." in hands_line()


def test_courier_knows_x_is_the_owners_account_and_xtwitter_is_not():
    """source: owner 2026-11-17 "doesnt seem to be working. check my logs" — the lookup went to xtwitter, 401"""
    from xlii.opening_shop import LINKED_CARD_NOTES
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["courier"].role
    assert "plugin_call x me, mentions" in role and "OTHER accounts" in role
    assert "DRAFT, NEVER SEND" in role and "owner's approve posts" in role
    note = LINKED_CARD_NOTES["x"]
    assert note.startswith("x: the owner's OWN X account") and "fenced" in note and "xtwitter" in note
