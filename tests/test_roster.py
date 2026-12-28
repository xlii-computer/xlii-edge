"""House roster load/validate and seat CRUD (house-team P1b)."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from tests.helpers import FakeConsole
from xlii.roster import (
    RosterError,
    lendable_seats,
    load_roster,
    roster_path,
    seat_add,
    seat_rm,
    seat_show,
    validate,
)
from xlii.repl_cmds.roster import _roster_handler, _seat_handler
from xlii.tool_schemas import dispatch_subagent_schema


def _schema_names() -> set[str]:
    return {dispatch_subagent_schema()["function"]["name"]}


def test_empty_roster_no_dispatch_schema_change(monkeypatch, tmp_path):
    """source: spec proposals/house-team.md P1b (the roster: load, validate, seat CRUD)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    before = _schema_names()
    load_roster()
    after = _schema_names()
    assert before == after


def test_missing_file_is_empty_roster(monkeypatch, tmp_path):
    """source: spec proposals/house-team.md P1b (the roster: load, validate, seat CRUD)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    roster = load_roster()
    assert roster.seats == {}


def test_empty_seats_object_is_empty_roster(monkeypatch, tmp_path):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    path = roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"v": 1, "seats": {}}))
    roster = load_roster()
    assert roster.seats == {}


def test_api_key_in_json_refused(monkeypatch, tmp_path):
    """source: invariant api key in json refused"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    raw = {
        "v": 1,
        "seats": {
            "writer": {
                "persona": "writer",
                "cap": "worker",
                "hire": "read",
                "brain": "pool",
                "api_key": "secret",
            }
        },
    }
    with pytest.raises(RosterError, match="api_key"):
        validate(raw)


def test_two_seats_same_persona_refused():
    """source: invariant two seats same persona refused"""
    raw = {
        "v": 1,
        "seats": {
            "writer": {"persona": "shared", "cap": "worker", "hire": "read", "brain": "pool"},
            "editor": {"persona": "shared", "cap": "worker", "hire": "read", "brain": "pool"},
        },
    }
    with pytest.raises(RosterError, match="already bound"):
        validate(raw)


def test_reserved_names_refused():
    """source: invariant reserved names refused"""
    for name in ("default", "mojo", "home", "cos", "bot__lend"):
        raw = {
            "v": 1,
            "seats": {name: {"cap": "worker", "hire": "read", "brain": "pool"}},
        }
        with pytest.raises(RosterError, match="reserved|invalid"):
            validate(raw)


def test_wright_seat_allowed():
    """source: shape"""
    raw = {
        "v": 1,
        "seats": {
            "wright": {"cap": "worker", "hire": "read", "brain": "pool"},
        },
    }
    roster = validate(raw)
    assert "wright" in roster.seats


def test_a_lent_read_seat_is_lendable_and_none_are_under_dark(monkeypatch, tmp_path):
    """source: spec proposals/house-team.md v2-B (lendable_seats returns rows once lending is wired; empty when DARK)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    raw = {
        "v": 1,
        "seats": {
            "writer": {
                "persona": "writer",
                "cap": "worker",
                "hire": "read",
                "brain": "pool",
                "lend": True,
            }
        },
    }
    path = roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw))
    roster = load_roster()
    assert roster.seats["writer"].lend is True
    assert lendable_seats(roster) == ["writer"]
    (tmp_path / "power").write_text("dark\n")
    assert lendable_seats(roster) == []


def test_lend_on_write_seat_refused():
    """source: invariant lend on write seat refused"""
    raw = {
        "v": 1,
        "seats": {
            "writer": {
                "cap": "worker",
                "hire": "write",
                "brain": "pool",
                "lend": True,
            }
        },
    }
    with pytest.raises(RosterError, match="lend cannot"):
        validate(raw)


def test_seat_add_show_rm_round_trip(monkeypatch, tmp_path):
    """source: property seat add show rm round trip"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    with patch("xlii.roster.create_persona") as cp:
        seat_add("writer", role="code-architect", hire="read", brain="pool")
        assert cp.call_count == 1
        cp.assert_called_once_with("writer")
    shown = seat_show("writer")
    assert shown.role == "code-architect"
    removed = seat_rm("writer")
    assert removed.name == "writer"
    roster = load_roster()
    assert "writer" not in roster.seats


def test_seat_lend_on_needs_a_human_at_the_desk(monkeypatch, tmp_path):
    """source: spec proposals/house-team.md v2-B (first /seat lend on: human_only + typed confirm; no yolo)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    console = FakeConsole()
    console.xlii_foreground = False
    _seat_handler("/seat lend on writer", {"console": console})
    assert "needs a human at the desk" in console.text


def test_seat_add_does_not_recreate_existing_persona(monkeypatch, tmp_path):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    with patch("xlii.roster.create_persona") as cp, patch(
        "xlii.persona.Persona.exists", return_value=True
    ):
        seat_add("writer")
        cp.assert_not_called()


def test_seat_add_quoted_multiword_role_round_trips(monkeypatch, tmp_path):
    """source: spec proposals/house-team.md P1b (the roster: load, validate, seat CRUD)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    console = FakeConsole()
    with patch("xlii.roster.create_persona"):
        assert _seat_handler('/seat add t1 --role "two words"', {"console": console}) is True
    assert "added" in console.text
    shown = FakeConsole()
    _seat_handler("/seat show t1", {"console": shown})
    assert "role: two words" in shown.text
    raw = json.loads((tmp_path / "roster.json").read_text())
    assert raw["seats"]["t1"]["role"] == "two words"


def test_seat_add_unbalanced_quote_does_not_crash(monkeypatch, tmp_path):
    """source: invariant seat add unbalanced quote does not crash"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    console = FakeConsole()
    with patch("xlii.roster.create_persona"):
        assert _seat_handler('/seat add t1 --role "two', {"console": console}) is True
    assert "Traceback" not in console.text


def test_roster_lists_panel_hint(monkeypatch, tmp_path):
    """source: spec proposals/house-team.md P1b (the roster: load, validate, seat CRUD)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    console = FakeConsole()
    assert _roster_handler("/roster", {"console": console}) is True
    assert "panel: roster://" in console.text


def test_save_roster_is_atomic_on_failed_write(monkeypatch, tmp_path):
    """source: shape
    A failure mid-save leaves the prior roster.json intact and no temp debris."""
    from xlii.roster import save_roster

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    path = roster_path()
    save_roster(load_roster())
    prior = path.read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("xlii.atomicio.os.replace", boom)
    with pytest.raises(OSError):
        save_roster(load_roster())
    assert path.read_bytes() == prior
    assert [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")] == []
    load_roster()  # still parses


# Every on/off hand a seat wears — the four that already read words (lane,
# traffic, live, conductor) and the ones that ran bool() on the string.
_SEAT_FLAGS = ("lend", "lane", "traffic", "live", "conductor", "images", "packauthor",
               "seatbuilder", "doctor", "selfdesk", "agent_desk", "plugins",
               "reads_documents", "loadout_only")


def test_every_seat_flag_sent_as_off_is_off():
    """source: owner 2026-11-20 "yes fix the plugins false bug"
    `/seat edit news --plugins false` stored the string "false", and the roster
    read bool("false") — True: the seat got cards. Every flag reads the words."""
    base = {"persona": "s", "role": "r"}
    for key in _SEAT_FLAGS:
        for raw, want in (("false", False), ("off", False), ("no", False), ("0", False), ("", False),
                          ("true", True), ("on", True), ("YES", True), (True, True), (False, False)):
            if want and key in ("lend", "traffic"):
                continue                     # lend / traffic carry their own guards; off is the point here
            seat = validate({"v": 1, "seats": {"s": dict(base, **{key: raw})}}).seats["s"]
            assert getattr(seat, key) is want, (key, raw)


def test_a_seat_flag_that_is_neither_on_nor_off_is_refused():
    """source: invariant a seat flag word that is neither on nor off is refused, never guessed"""
    for key in _SEAT_FLAGS:
        with pytest.raises(RosterError, match=f"{key} must be on or off"):
            validate({"v": 1, "seats": {"s": {"persona": "s", "role": "r", key: "maybe"}}})


def test_seat_edit_plugins_false_turns_cards_off(monkeypatch, tmp_path):
    """source: owner 2026-11-20 "yes fix the plugins false bug" """
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    with patch("xlii.roster.create_persona"):
        seat_add("news")
    console = FakeConsole()
    _seat_handler("/seat edit news --plugins on", {"console": console})
    assert load_roster().seats["news"].plugins is True
    _seat_handler("/seat edit news --plugins false", {"console": console})
    assert load_roster().seats["news"].plugins is False
    assert "plugins" not in json.loads((tmp_path / "roster.json").read_text())["seats"]["news"]
    _seat_handler("/seat edit news --plugins maybe", {"console": console})
    assert "plugins must be on or off" in console.text
    assert load_roster().seats["news"].plugins is False      # a refused word changes nothing


def test_conductor_off_from_seat_edit_turns_the_conductor_off():
    """source: invariant a seat flag sent as a string by /seat edit means what it says, like --live off
    `/seat edit sarah --conductor off` stores the string "off"; read back, the
    seat is not a conductor (bool("off") had made it one)."""
    base = {"persona": "sarah", "role": "r"}
    for raw, want in (("off", False), ("no", False), ("on", True), (True, True), (False, False)):
        seat = validate({"v": 1, "seats": {"sarah": dict(base, conductor=raw)}}).seats["sarah"]
        assert seat.conductor is want, raw
