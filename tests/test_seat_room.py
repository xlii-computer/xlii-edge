"""The seat-room contract module — additive palette, one constructor.

A room is a house job you can talk to: nothing arrives by default, so
nothing needs stripping (the 2026-09-20/21 leak class)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.roster import save_roster, validate
from xlii.seat_room import (
    clear_session,
    mark_session,
    parse_loadout_plugins,
    resolve_seat_room,
    seat_room_schemas,
)


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    return cfg_dir


def _seats(**seats):
    save_roster(validate({"v": 1, "seats": seats}))


def _proj(tmp_path, name):
    root = tmp_path / name.replace("/", "_")
    root.mkdir(exist_ok=True)
    return SimpleNamespace(project_root=root, name=name)


def test_parse_loadout_plugins_shapes():
    """source: spec proposals/house-team.md (the seat-room contract)"""
    assert parse_loadout_plugins({"plugins": ["jev", "rss"]}) == ["jev", "rss"]
    assert parse_loadout_plugins({"plugins": "[jev]  # comment"}) == ["jev"]
    assert parse_loadout_plugins({"plugins": "jev, rss"}) == ["jev", "rss"]
    assert parse_loadout_plugins({}) == []
    assert parse_loadout_plugins(None) == []


def test_resolve_room_only_for_roster_seats(cfg_env, tmp_path):
    """source: invariant resolve room only for roster seats"""
    _seats(sarah={"cap": "worker", "hire": "read", "brain": "pool",
                  "role": "planner"})
    desk = _proj(tmp_path, "mcTesty")
    island = _proj(tmp_path, "chat/sarah")
    room = resolve_seat_room("sarah", desk=desk, island=island)
    assert room is not None
    assert room.role == "planner" and room.hire == "read"
    assert room.desk is desk and "mcTesty" in room.desk_line
    assert resolve_seat_room("Nova", desk=desk, island=island) is None
    # own island carried in -> no desk
    room2 = resolve_seat_room("sarah", desk=island, island=island)
    assert room2 is not None and room2.desk is None and room2.desk_line == ""


def test_mark_and_clear_are_symmetric(cfg_env, tmp_path):
    """source: property mark and clear are symmetric"""
    _seats(sarah={"cap": "worker", "hire": "read", "brain": "pool"})
    room = resolve_seat_room("sarah")
    session = SimpleNamespace()
    mark_session(session, room)
    assert session.seat_room == "sarah"
    assert session.seat_room_hire == "read"
    clear_session(session)
    assert session.seat_room == ""
    assert session.seat_room_hire == ""
    assert session.seat_room_conductor is False
    assert session.seat_room_plugins is False


def test_the_room_path_names_the_seat_for_its_tools(cfg_env, tmp_path):
    """source: live /chat dj save-list wrote .xlii/agents/owner/setlist/, 2026-10-10
    /chat dj never set session.seat_name, so ctx.seat_name was empty and the
    mpv card's ${XLII_SEAT} read "owner": dj's save-list wrote
    .xlii/agents/owner/setlist/. Both room entries (the REPL switch and the
    face's turn) stamp through mark_session; clear drops only the room's name."""
    from xlii.repl_cmds.switch import _point_seat_room_at_desk

    _seats(dj={"cap": "worker", "hire": "read", "brain": "pool"})
    island = _proj(tmp_path, "chat/dj")
    session = SimpleNamespace(seat_room="")
    agent = SimpleNamespace(project=island, base_system_prompt="", lab_project=island, session=session)
    _point_seat_room_at_desk({"state": SimpleNamespace(project=island, agent=agent), "console": None},
                             SimpleNamespace(name="dj"), None)
    assert session.seat_name == "dj" and session.seat_room == "dj"
    clear_session(session)
    assert session.seat_name == "" and session.seat_room == ""
    house = SimpleNamespace(seat_name="newton", seat_room="")      # a house run's name is not the room's
    clear_session(house)
    assert house.seat_name == "newton"


def test_room_palette_is_the_house_palette_plus_fanout(cfg_env):
    """source: shape
    The additive contract: room tools == house-ticket tools + the
    reader's dispatch hand. No doors, no assigner, no platform self-doc,
    no writer tools at hire=read — because they were never added."""
    from xlii.mode_contract import CHAT_DOOR_TOOLS
    from xlii.seat_run import seat_run_schemas

    session = SimpleNamespace(seat_room="sarah", seat_room_hire="read",
                              seat_room_conductor=False,
                              seat_room_plugins=False)
    names = {s["function"]["name"] for s in seat_room_schemas(session)}
    house = {s["function"]["name"] for s in seat_run_schemas("read")}
    assert names == house | {"dispatch_subagent"}
    assert not (names & CHAT_DOOR_TOOLS)
    assert "explain_xlii" not in names
    assert "assign_seat" not in names
    assert "edit_file" not in names and "write_file" not in names


def test_room_palette_addons(cfg_env):
    """source: shape"""
    session = SimpleNamespace(seat_room="newton", seat_room_hire="read",
                              seat_room_conductor=True,
                              seat_room_plugins=True)
    names = {s["function"]["name"] for s in seat_room_schemas(session)}
    assert "delegate_harness" in names
    assert "plugin_call" in names


# --- the stock cast + the images capability -------------------------------- #


def test_stock_seat_install_is_idempotent_and_carries_flags(cfg_env, tmp_path, monkeypatch):
    """source: property stock seat install is idempotent and carries flags"""
    import xlii.persona as persona_mod

    monkeypatch.setattr(persona_mod, "PERSONAS_DIR", tmp_path / "personas")
    from xlii.roster import load_roster
    from xlii.stock_seats import install_stock_seat, stock_seat_names

    _seats()  # empty roster
    assert set(stock_seat_names()) >= {"newton", "sarah", "iris", "gauge"}

    installed, note = install_stock_seat("iris")
    assert installed and "seat added" in note
    seat = load_roster().seats["iris"]
    assert seat.images is True and seat.hire == "read"
    assert (tmp_path / "personas" / "iris.md").exists()

    installed2, note2 = install_stock_seat("iris")
    assert not installed2 and "kept" in note2, "never overwrites the owner's edits"

    installed3, _ = install_stock_seat("newton")
    assert installed3
    assert load_roster().seats["newton"].plugins is True

    ok, err = install_stock_seat("ghost")
    assert not ok and "no stock agent" in err


def test_images_capability_reaches_the_room_palette(cfg_env, tmp_path):
    """source: shape"""
    from xlii.seat_room import resolve_seat_room, seat_room_schemas

    _seats(iris={"cap": "worker", "hire": "read", "brain": "pool",
                 "images": True})
    room = resolve_seat_room("iris")
    assert room is not None and room.images is True
    session = SimpleNamespace()
    from xlii.seat_room import mark_session

    mark_session(session, room)
    names = {s["function"]["name"] for s in seat_room_schemas(session)}
    assert "generate_image" in names and "edit_image" in names and "send_file" in names
    # a non-images seat never gets them
    _seats(sarah={"cap": "worker", "hire": "read", "brain": "pool"})
    room2 = resolve_seat_room("sarah")
    session2 = SimpleNamespace()
    mark_session(session2, room2)
    names2 = {s["function"]["name"] for s in seat_room_schemas(session2)}
    assert "generate_image" not in names2 and "edit_image" not in names2


def test_newton_stock_role_knows_the_grid():
    """source: shape"""
    from xlii.stock_seats import STOCK_SEATS

    role = STOCK_SEATS["newton"].role
    assert "evaluate" in role and "grid" in role
    assert "never re-narrate" in role


# --- L5 Phase B: the packauthor write scope --------------------------------- #


def test_packauthor_room_palette_has_scoped_writers(cfg_env):
    """source: shape"""
    from xlii.seat_room import mark_session, resolve_seat_room, seat_room_schemas

    _seats(mason={"cap": "worker", "hire": "read", "brain": "pool",
                  "packauthor": True})
    room = resolve_seat_room("mason")
    assert room is not None and room.packauthor is True
    session = SimpleNamespace()
    mark_session(session, room)
    names = {s["function"]["name"] for s in seat_room_schemas(session)}
    assert "write_file" in names and "edit_file" in names
    assert "lint" in names and "evaluate" in names   # test + calibrate the draft
    # still no doors, still no assigner
    assert "desk_switch" not in names and "assign_seat" not in names


def test_non_packauthor_room_has_no_writers(cfg_env):
    """source: shape"""
    from xlii.seat_room import mark_session, resolve_seat_room, seat_room_schemas

    _seats(sarah={"cap": "worker", "hire": "read", "brain": "pool"})
    room = resolve_seat_room("sarah")
    session = SimpleNamespace()
    mark_session(session, room)
    names = {s["function"]["name"] for s in seat_room_schemas(session)}
    assert "write_file" not in names and "edit_file" not in names


def test_packauthor_write_scope_is_the_drafts_dir(cfg_env, tmp_path):
    """source: shape"""
    from xlii.seat_room import seat_room_write_allow

    session = SimpleNamespace(seat_room_packauthor=True)
    allow = seat_room_write_allow(session, tmp_path)
    assert allow == (str((tmp_path / ".xlii" / "packs" / "drafts").resolve()),)
    # non-packauthor → no scope at all
    assert seat_room_write_allow(SimpleNamespace(seat_room_packauthor=False),
                                 tmp_path) is None


def test_mason_stock_seat_is_packauthor_and_domain_blind():
    """source: shape"""
    from xlii.stock_seats import STOCK_SEATS

    mason = STOCK_SEATS["mason"]
    assert mason.packauthor is True
    role = mason.role.lower()
    assert "closed-first" in role and ".xlii/packs/drafts/" in role
    assert "promote" in role
    # names no domain of its own (the config-by-design law)
    for dom in ("shell", "python", "g-code", "gcode", "contract"):
        assert dom not in role
