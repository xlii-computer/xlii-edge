"""A seat's own private project area (proposals/agent-desk.md).

An ``agent_desk`` seat (scribe) gets ~/.xlii/agents/<seat>/desk/ as BOTH its
read desk and its only write scope: it reads (search/list/glob/grep) and writes
(write_file/edit_file) there and nowhere else outside projects. Durable across
runs, independent of the ticket workplace, local-only, snapshot-indexed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.project_paths.user_home", lambda: tmp_path)
    return tmp_path


def test_agent_home_and_desk_are_stable_and_slugged(tmp_path):
    """source: spec proposals/agent-desk.md"""
    from xlii.project_paths import agent_home
    from xlii.agent_desk import agent_desk_root
    assert agent_home("scribe") == (tmp_path / ".xlii" / "agents" / "scribe").resolve()
    assert agent_desk_root("scribe") == (tmp_path / ".xlii" / "agents" / "scribe" / "desk").resolve()
    # a name with spaces/case is slugged, never escapes the agents dir
    assert agent_home("Story Teller!") == (tmp_path / ".xlii" / "agents" / "story-teller-").resolve()
    assert agent_home("../evil") == (tmp_path / ".xlii" / "agents" / "---evil").resolve()
    assert agent_home("") == (tmp_path / ".xlii" / "agents" / "agent").resolve()


def test_ensure_agent_desk_mints_a_local_project_once(tmp_path):
    """source: invariant ensure agent desk mints a local project once"""
    from xlii.agent_desk import ensure_agent_desk, agent_desk_root
    cfg = ensure_agent_desk("scribe")
    root = agent_desk_root("scribe")
    assert cfg.project_root.resolve() == root and (root / ".xlii" / "project.json").is_file()
    assert cfg.local_only is True and cfg.collection_id == ""      # nothing uploaded
    # idempotent — a second call loads, does not re-init
    again = ensure_agent_desk("scribe")
    assert again.project_root.resolve() == root


def test_the_write_gate_confines_the_scribe_to_its_area(tmp_path):
    """source: spec proposals/agent-desk.md"""
    from xlii.agent_desk import ensure_agent_desk
    from xlii.tool_handlers.files import _resolve_write_target
    cfg = ensure_agent_desk("scribe")
    ctx = SimpleNamespace(project=cfg, write_allow=[str(cfg.project_root)], write_deny=())
    # inside the area: fine, and a sub-folder is created on write
    inside = _resolve_write_target(ctx, "notepads/dune-arc.md")
    assert inside == (cfg.project_root / "notepads" / "dune-arc.md").resolve()
    # a project, another seat's area, an absolute escape: all refused
    for bad in ("../../proj/x.py", str(tmp_path / "proj" / "x.py"),
                str(tmp_path / ".xlii" / "agents" / "dj" / "setlist" / "x.m3u"),
                "../../../etc/passwd"):
        with pytest.raises(ValueError):
            _resolve_write_target(ctx, bad)


def test_scribe_is_a_stock_seat_with_the_agent_desk_capability():
    """source: spec proposals/agent-desk.md"""
    from xlii.stock_seats import STOCK_SEATS, CORE_SEATS
    assert "scribe" in STOCK_SEATS and "scribe" not in CORE_SEATS   # optional pick, not seeded
    s = STOCK_SEATS["scribe"]
    assert s.agent_desk is True and s.hire == "read"                 # read hire + one gated door
    assert "office" not in STOCK_SEATS and "office" not in CORE_SEATS
    assert "study" in s.role and "write NOWHERE else" in s.role and "search_project" in s.role


def test_the_agent_desk_palette_adds_the_scoped_writer_only():
    """source: invariant the agent desk palette adds the scoped writer only"""
    from xlii.seat_run import seat_run_schemas
    names = {x["function"]["name"] for x in seat_run_schemas("read", agent_desk=True)}
    assert {"write_file", "edit_file"} <= names               # the scoped writer
    assert {"search_project", "read_file", "list_dir", "glob", "grep"} <= names
    assert "bash" not in names                                 # never a shell — hire stays read
    # a plain read seat has neither writer
    plain = {x["function"]["name"] for x in seat_run_schemas("read")}
    assert "write_file" not in plain and "edit_file" not in plain


def test_the_flag_round_trips_through_the_roster():
    """source: spec proposals/agent-desk.md"""
    from xlii.roster import Seat, validate
    s = Seat(name="scribe", agent_desk=True, brain="gig:meta-muse", hire="read")
    assert s.to_dict()["agent_desk"] is True
    r = validate({"v": 1, "seats": {"scribe": s.to_dict()}, "max_open_house_jobs": 4})
    assert r.seats["scribe"].agent_desk is True
    plain = Seat(name="plain", brain="pool", hire="read")
    assert "agent_desk" not in plain.to_dict()
    r2 = validate({"v": 1, "seats": {"plain": plain.to_dict()}, "max_open_house_jobs": 4})
    assert r2.seats["plain"].agent_desk is False
