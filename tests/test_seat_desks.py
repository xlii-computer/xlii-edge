"""What the widgets file on a seat's desk, and what the seat is told of it
(proposals/widget-wire.md W3–W5): the toolroom's closed shifts in turner's
ledger, scribe's checklists, and the [desk] block a seat's run starts from."""
from __future__ import annotations

import json
import os
import stat
import time

import pytest

from xlii import desk_digest as DD
from xlii import scribe_inbox as SI
from xlii import scribe_lists as SL
from xlii import toolroom_ledger as TL
from xlii import widget_wire as WW


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    return tmp_path


def _shift(at=None, hours=10, **over):
    return {"toolroom": 1, "cmd": "close_shift", "at": int(time.time()) - 600 if at is None else at,
            "shift_hours": hours, "closed": True, "total_weight": 8.6,
            "jobs": [{"nickname": "Job A", "segments": 2, "weight": 2.1, "hours": 2.44},
                     {"nickname": "Job B", "segments": 3, "weight": 3.3, "hours": 3.84},
                     {"nickname": "Job C", "segments": 3, "weight": 3.2, "hours": 3.72}], **over}


def _ledger(home):
    folder = home / ".xlii" / "agents" / "turner" / "desk" / "shifts"
    rows = []
    for p in sorted(folder.glob("*.jsonl")) if folder.is_dir() else []:
        rows += [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
    return folder, rows


# --------------------------------------------------------------------------- #
#  the toolroom's ledger
# --------------------------------------------------------------------------- #

def test_the_toolroom_says_hello_to_the_shop_seat(home):
    """source: spec xlii-mojo docs/widgets/toolroom.md §Phase 2 wire ({"toolroom": 1, "ack": "hello", "seat": …, "can": ["close_shift"]}) + owner 2026-12-13 (the toolroom's seat is turner: he sent the widget into turner's chat and said "yes")"""
    assert TL.run("turner", {"toolroom": 1, "cmd": "hello"}) == (
        {"toolroom": 1, "ack": "hello", "seat": "turner", "can": ["close_shift"]}, "hello")
    assert [w.name for w in WW.wires_of("turner")] == ["toolroom"]
    assert TL.run("turner", {"toolroom": 2, "cmd": "hello"})[0]["no"] == "bad-ask"
    assert TL.run("turner", {"toolroom": 1, "cmd": "start"})[0]["no"] == "bad-ask"


def test_a_closed_shift_is_logged_into_the_seats_desk_and_acked(home):
    """source: spec xlii-mojo docs/widgets/toolroom.md §Phase 2 wire ({"cmd": "close_shift", "at", "shift_hours", "closed", "total_weight", "jobs": [{nickname, segments, weight, hours}]} → {"ack": "close_shift", "line": "Logged 10h shift (3 jobs)."}) + speak-easy #30 (logging closed shifts to a local ledger)"""
    at = int(time.time()) - 600
    doc, words = TL.run("turner", _shift(at), "t-clock")
    assert doc == {"toolroom": 1, "ack": "close_shift", "line": "Logged 10 h shift (3 jobs)."}
    assert words == "close_shift logged, 3 jobs"
    folder, rows = _ledger(home)
    assert len(rows) == 1 and rows[0]["at"] == at and rows[0]["shift_hours"] == 10 and rows[0]["closed"] is True
    assert rows[0]["jobs"][0] == {"nickname": "Job A", "segments": 2, "weight": 2.1, "hours": 2.44}
    assert rows[0]["total_weight"] == 8.6 and rows[0]["logged_at"] >= at
    month = folder / time.strftime("%Y-%m.jsonl", time.localtime(at))
    assert stat.S_IMODE(month.stat().st_mode) == 0o600 and stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_a_shift_sent_twice_is_logged_once(home):
    """source: spec xlii-mojo docs/widgets/toolroom.md §Storage & privacy rules 4 (60 s with no ack keeps the shift on the phone: it is sent again, and must not be logged twice; it carries no id, so a shift is known by its thread and its `at`)"""
    at = int(time.time()) - 600
    assert TL.run("turner", _shift(at), "t-clock")[1] == "close_shift logged, 3 jobs"
    doc, words = TL.run("turner", _shift(at), "t-clock")
    assert doc["ack"] == "close_shift" and "no" not in doc and words == "close_shift again"
    assert len(_ledger(home)[1]) == 1
    assert TL.run("turner", _shift(at + 3600), "t-clock")[1] == "close_shift logged, 3 jobs"      # the next shift
    assert TL.run("turner", _shift(at), "t-other-clock")[1] == "close_shift logged, 3 jobs"       # another clock
    assert len(_ledger(home)[1]) == 3


def test_a_shift_that_is_not_one_is_not_logged(home):
    """source: invariant what is logged is a shift: its hours between 0 and 24, its jobs a list of named jobs with hours; anything else is answered and nothing is written"""
    for over in ({"shift_hours": 0}, {"shift_hours": 30}, {"shift_hours": "ten"}, {"jobs": "Job A"}, {"jobs": [{}] * 201}):
        doc, words = TL.run("turner", _shift(**over), "t-clock")
        assert doc["no"] == "bad-ask" and words == "close_shift bad-ask"
    assert _ledger(home)[1] == []
    doc, words = TL.run("turner", _shift(jobs=[{"nickname": "Job A", "hours": 5}, {"nickname": "", "hours": 1},
                                             {"nickname": "Job X", "hours": "many"}, "junk"]), "t-clock")
    assert doc["line"] == "Logged 10 h shift (1 job)." and [j["nickname"] for j in _ledger(home)[1][0]["jobs"]] == ["Job A"]


# --------------------------------------------------------------------------- #
#  scribe's lists
# --------------------------------------------------------------------------- #

def _ops(name, *ops, rid=""):
    ask = {"scribe": 1, "cmd": "ops", "name": name, "ops": list(ops)}
    if rid:
        ask["id"] = rid
    return SI.run("scribe", ask, "t-pad")


def test_a_list_is_a_plain_checklist_file_in_scribes_desk(home):
    """source: owner 2026-12-13 "scribe should have a checklist, for grocieries and stuff like that. lists are right up scribes alley\""""
    doc, words = _ops("Groceries", {"op": "add", "text": "milk"}, {"op": "add", "text": "eggs"}, rid="o1")
    assert doc["ack"] == "ops" and doc["id"] == "o1" and doc["name"] == "groceries"
    assert [(i["text"], i["done"]) for i in doc["items"]] == [("milk", False), ("eggs", False)]
    assert words == "ops 2 on a list of 2"
    path = home / ".xlii" / "agents" / "scribe" / "desk" / "lists" / "groceries.md"
    assert path.read_text(encoding="utf-8") == "# Groceries\n\n- [ ] milk\n- [ ] eggs\n"
    milk = doc["items"][0]["id"]
    doc, _ = _ops("groceries", {"op": "check", "id": milk})
    assert path.read_text(encoding="utf-8") == "# Groceries\n\n- [x] milk\n- [ ] eggs\n"
    assert SI.run("scribe", {"scribe": 1, "cmd": "lists"}) == (
        {"scribe": 1, "ack": "lists", "lists": [{"name": "groceries", "open": 1, "done": 1}]}, "lists 1")
    doc, words = SI.run("scribe", {"scribe": 1, "cmd": "list", "name": "Groceries"})
    assert doc["name"] == "groceries" and [i["done"] for i in doc["items"]] == [True, False] and words == "list 2 items"
    assert SI.run("scribe", {"scribe": 1, "cmd": "list", "name": "hardware"})[0]["no"] == "bad-ask"


def test_every_change_to_a_list_can_be_sent_twice(home):
    """source: spec proposals/widget-wire.md W4 (the owner checks things off in a store with no signal and the page sends them when it is back in range, perhaps twice: an item is known by its text, so each operation changes nothing the second time)"""
    first, _ = _ops("groceries", {"op": "add", "text": "Milk"}, {"op": "add", "text": "  milk "}, {"op": "add", "text": "eggs"})
    assert [i["text"] for i in first["items"]] == ["Milk", "eggs"]                # the same text is the same item
    milk, eggs = (i["id"] for i in first["items"])
    batch = ({"op": "check", "id": milk}, {"op": "remove", "id": eggs}, {"op": "add", "text": "bread"})
    once, _ = _ops("groceries", *batch)
    twice, _ = _ops("groceries", *batch)
    assert once["items"] == twice["items"] == [{"id": milk, "text": "Milk", "done": True},
                                               {"id": SL.item_id("bread"), "text": "bread", "done": False}]
    cleared, _ = _ops("groceries", {"op": "clear_done"}, {"op": "uncheck", "id": "no-such"}, {"op": "dance"}, "junk")
    assert [i["text"] for i in cleared["items"]] == ["bread"]


def test_scribe_and_the_phone_change_the_same_file(home):
    """source: spec proposals/widget-wire.md W4 (scribe adds to a list in a turn by editing the file; what the seat wrote beside the items stays)"""
    _ops("groceries", {"op": "add", "text": "milk"})
    path = home / ".xlii" / "agents" / "scribe" / "desk" / "lists" / "groceries.md"
    path.write_text("# Groceries\n\nfor Sunday dinner\n\n- [ ] milk\n* [X] butter\n- [ ] a whole chicken\n", encoding="utf-8")
    doc, _ = _ops("groceries", {"op": "add", "text": "thyme"})
    assert [(i["text"], i["done"]) for i in doc["items"]] == [("milk", False), ("butter", True), ("a whole chicken", False),
                                                             ("thyme", False)]
    assert path.read_text(encoding="utf-8").startswith("# Groceries\n\nfor Sunday dinner\n\n- [ ] milk\n- [x] butter\n")


def test_a_lists_limits_and_names(home):
    """source: invariant a list's name is made a plain file name inside scribe's lists folder and nowhere else; a list that is not there is made only by adding to it"""
    doc, words = _ops("../../etc/passwd", {"op": "add", "text": "x"})
    assert doc["name"] == "etc-passwd" and (home / ".xlii" / "agents" / "scribe" / "desk" / "lists" / "etc-passwd.md").is_file()
    for name, ops in (("", [{"op": "add", "text": "x"}]), ("...", [{"op": "add", "text": "x"}]),
                      ("empty", [{"op": "check", "id": "abc"}]), ("groceries", "add milk")):
        doc, words = SI.run("scribe", {"scribe": 1, "cmd": "ops", "name": name, "ops": ops}, "t-pad")
        assert doc["no"] == "bad-ask" and words == "ops bad-ask"
    assert not (home / ".xlii" / "agents" / "scribe" / "desk" / "lists" / "empty.md").exists()
    doc, _ = _ops("big", *({"op": "add", "text": f"item {i}"} for i in range(SL.OPS_MAX)))
    assert len(doc["items"]) == SL.OPS_MAX
    doc, _ = _ops("big", *({"op": "add", "text": f"more {i}"} for i in range(SL.OPS_MAX)))
    assert doc["no"] == "bad-ask" and doc["line"] == f"A list holds at most {SL.ITEMS_MAX} items."
    doc, _ = _ops("big", *({"op": "add", "text": f"x {i}"} for i in range(SL.OPS_MAX + 1)))
    assert doc["no"] == "bad-ask" and "changes at a time" in doc["line"]


# --------------------------------------------------------------------------- #
#  the [desk] block
# --------------------------------------------------------------------------- #

def test_scribes_run_starts_from_what_is_newest_on_its_desk(home):
    """source: owner 2026-12-13 "when scribe is responding to a jod mobile call. youd think itd do a quick view of whats in the latest logs and entries so its not a wasted interaction\""""
    assert DD.desk_digest("scribe") == ""                                          # nothing of its own yet: no block
    now = int(time.time())
    SI.run("scribe", {"scribe": 1, "cmd": "note", "id": "n1", "bucket": "Shop", "at": now - 7200, "text": "order 3/8 end mills"}, "t")
    SI.run("scribe", {"scribe": 1, "cmd": "note", "id": "n2", "bucket": "idea", "at": now - 60,
                      "text": "a pack per trade\nwith its own cards " + "x" * 300}, "t")
    _ops("groceries", {"op": "add", "text": "milk"}, {"op": "add", "text": "eggs"})
    desk = home / ".xlii" / "agents" / "scribe" / "desk"
    (desk / "notepads").mkdir()
    (desk / "notepads" / "family-pack.md").write_text("…", encoding="utf-8")
    old = desk / "notepads" / "last-year.md"
    old.write_text("…", encoding="utf-8")
    os.utime(old, (now - 90 * 86400, now - 90 * 86400))
    (desk / ".xlii").mkdir()
    (desk / ".xlii" / "state.json").write_text("{}", encoding="utf-8")
    block = DD.desk_digest("scribe")
    lines = block.splitlines()
    assert lines[0].startswith("[desk] what is newest in your own area") and lines[-1] == "[/desk]"
    assert lines[1].startswith("notes from the owner's phone, newest first")
    assert lines[2].startswith(f"- {time.strftime('%Y-%m-%d %H:%M', time.localtime(now - 60))} · idea — a pack per trade with its own cards x")
    assert lines[2].endswith("…") and lines[3].endswith("· shop — order 3/8 end mills")
    assert "groceries 2 open" in block
    assert "- notepads/family-pack.md · just now" in block and "- lists/groceries.md · just now" in block
    assert "last-year" not in block and "state.json" not in block and "inbox/" not in block.split("changed lately")[1]


def test_turners_run_starts_from_its_last_shifts(home):
    """source: owner 2026-12-13 "should turner be able to add jobs and machines? understand the days workflow?" — the shop seat is told its last shifts at the start of a run"""
    now = int(time.time())
    for i in range(5):
        TL.run("turner", _shift(now - i * 86400, hours=10 - i), "t-clock")
    block = DD.desk_digest("turner")
    lines = block.splitlines()
    assert lines[1].startswith("shifts logged from the toolroom clock, newest first")
    assert lines[2] == f"- {time.strftime('%Y-%m-%d', time.localtime(now))} · 10 h shift · Job A 2.44 h, Job B 3.84 h, Job C 3.72 h"
    assert len([line for line in lines if " h shift · " in line]) == 3            # the last three; the ledger holds all five


def test_the_block_rides_a_seat_run_beside_the_house_ledger_and_never_breaks_one(home, monkeypatch):
    """source: invariant a seat run must not fail on its own bearings: a desk that will not read gives no block, and a seat with no desk of its own gets the house ledger as before"""
    from xlii.opening_shop import ambient_for_seat_run

    out = ambient_for_seat_run("You are Stork.", "stork", None, "")
    assert out.startswith("[house]") and out.endswith("[/house]") and "[desk]" not in out
    SI.run("scribe", {"scribe": 1, "cmd": "note", "id": "n1", "text": "call the dentist"}, "t")
    out = ambient_for_seat_run("You are the scribe.", "scribe", None, "")
    assert out.startswith("[house]") and "[/house]\n\n[desk]" in out and out.endswith("[/desk]") and "call the dentist" in out
    assert ambient_for_seat_run("", "scribe", None, "prior") == "prior"            # not a seat run: neither block
    monkeypatch.setattr(SI, "digest", lambda seat: (_ for _ in ()).throw(OSError("unreadable")))
    monkeypatch.setattr(DD, "recent_files", lambda desk, now: (_ for _ in ()).throw(OSError("unreadable")))
    assert DD.desk_digest("scribe") == "" and DD.desk_digest("") == ""
    assert ambient_for_seat_run("You are the scribe.", "scribe", None, "").endswith("[/house]")


def test_the_seats_are_told_what_the_house_files_for_them():
    """source: owner 2026-12-13 "he has a widget now and doesnt know it" + speak-easy #54 (atlas checks geo with here first)"""
    from xlii.stock_seats import STOCK_SEATS

    scribe, turner, atlas = STOCK_SEATS["scribe"].role, STOCK_SEATS["turner"].role, STOCK_SEATS["atlas"].role
    assert "LISTS." in scribe and "lists/<name>.md" in scribe and "DESK." in scribe and "do not ask him what he already sent" in scribe
    assert "THE SHIFT CLOCK." in turner and "shifts/<year>-<month>.jsonl" in turner and "[desk] block" in turner
    assert "[desk] block" in atlas and 'ask the geo card with "here" first' in atlas
    assert 'only if the card says "here" is not known' in atlas


def test_atlas_run_starts_knowing_a_shared_location_is_here_with_no_coordinates_in_the_prompt(home, tmp_path, monkeypatch):
    """source: live 2026-12-15 speak-easy #54 (owner shared a location, maps_remote.told stored here.json, and atlas's next turn did not know here existed — digest tells atlas in words with clock times only; no coordinate or geo: body may reach a prompt, tape or audit)"""
    from xlii import atlas_hands as AH
    from xlii import maps_remote as MR
    from xlii.opening_shop import ambient_for_seat_run
    from xlii.stock_seats import STOCK_SEATS

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run_dir))

    # Fixed local timestamp whose HH:MM and +15m HH:MM cannot collide with test coordinate fragments.
    t0 = time.mktime((2026, 12, 15, 17, 17, 0, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: t0)
    monkeypatch.setattr(AH.time, "time", lambda: t0)

    assert DD.desk_digest("atlas") == ""
    taken = MR.told("geo:37.819928,-122.478255;u=12.5")
    assert taken is not None
    reply, audit = taken
    until_s = time.strftime("%H:%M", time.localtime(t0 + AH.HERE_S))
    assert reply == f'That is "here" until {until_s} (fifteen minutes).'

    at_s = time.strftime("%H:%M", time.localtime(t0))
    block = DD.desk_digest("atlas")
    ambient = ambient_for_seat_run(STOCK_SEATS["atlas"].role, "atlas", None, "")
    expected = f'the owner shared a location at {at_s}; it is "here" until {until_s}. Use here.'
    assert expected in block and expected in ambient
    assert "[/house]\n\n[desk]" in ambient and ambient.endswith("[/desk]")

    # Fail if any number or fragment from the shared location reaches a prompt, reply or audit.
    for text in (reply, audit, block, ambient):
        assert AH.no_numbers(text), text
        for forbidden in ("geo:", "37.819", "37.8", "819", "928", "122.478", "-122", "122", "478", "255"):
            assert forbidden not in text, (forbidden, text)

    # Not leaked to other seats.
    assert MR.digest("scribe") == [] and "shared a location" not in DD.desk_digest("scribe")

    # Maps-page asks (shared=False) also announce "here" without coordinates.
    AH.set_here((37.819928, -122.478255), shared=False)
    page_block = DD.desk_digest("atlas")
    assert f'the maps page set "here" at {at_s}; it is "here" until {until_s}. Use here.' in page_block
    assert AH.no_numbers(page_block) and "37.819" not in page_block and "122" not in page_block

    # Expired or corrupt here.json produces no digest line.
    monkeypatch.setattr(AH.time, "time", lambda: t0 + AH.HERE_S + 5)
    assert MR.digest("atlas") == [] and DD.desk_digest("atlas") == ""
    monkeypatch.setattr(AH.time, "time", lambda: t0)
    AH.here_path().parent.mkdir(parents=True, exist_ok=True)
    AH.here_path().write_text('{"lat": 37.8, "lon": -122.4, "at": "bad"}', encoding="utf-8")
    assert MR.digest("atlas") == [] and AH.here() is None
    AH.here_path().write_text('{"lat": 37.8, "lon": -122.4, "at": 1e30}', encoding="utf-8")
    assert MR.digest("atlas") == []
    AH.forget()
    assert DD.desk_digest("atlas") == ""
