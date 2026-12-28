"""watch-engine E1 — the `live` seat flag and the `radar` door.

Gate (proposals/watch-engine.md): saying "Nvidia's been on a tear" to a live
seat adds NVDA citing the turn; the same line to a seat that is not live adds
nothing; a pinned entry stays.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii import watch_engine as WE
from xlii.roster import Roster, Seat, save_roster, validate


@pytest.fixture
def radar(tmp_path, monkeypatch):
    monkeypatch.setattr(WE, "watch_dir", lambda: tmp_path / "watch")
    return tmp_path / "watch"


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", tmp_path / "personas")
    return tmp_path


def _ctx(live_seat="biff", question="", cfg=None):
    return SimpleNamespace(live_seat=live_seat, turn_question=question, cfg=cfg or SimpleNamespace(watch={}))


# ------------------------------------------------------------- the flag

def test_live_round_trips_the_roster_and_reads_strings():
    """source: spec proposals/watch-engine.md E1 (the live seat flag and the radar door)"""
    s = Seat(name="biff", persona="biff", role="r", live=True)
    assert s.to_dict()["live"] is True
    assert "live" not in Seat(name="dj", persona="dj", role="r").to_dict()       # off = absent
    back = validate({"v": 1, "seats": {"biff": s.to_dict()}})
    assert back.seats["biff"].live is True
    # `/seat edit biff --live off` arrives as a string
    for raw, want in (("off", False), ("false", False), ("on", True), ("1", True), (True, True), (None, False)):
        d = s.to_dict(); d["live"] = raw
        assert validate({"v": 1, "seats": {"biff": d}}).seats["biff"].live is want, raw


def test_live_survives_a_brain_edit(cfg_env):
    """source: invariant live survives a brain edit"""
    from xlii.roster import load_roster, seat_edit

    save_roster(Roster(seats={"biff": Seat(name="biff", persona="biff", role="r", live=True)}))
    seat_edit("biff", {"brain": "model:grok-4.7"})
    assert load_roster().seats["biff"].live is True
    seat_edit("biff", {"live": False})
    assert load_roster().seats["biff"].live is False


def test_only_a_live_seat_gets_the_radar_in_both_bodies(cfg_env):
    """source: invariant only a live seat gets the radar in both bodies"""
    from xlii.seat_room import clear_session, mark_session, resolve_seat_room, seat_room_schemas
    from xlii.seat_run import seat_run_schemas

    names = lambda schemas: {s["function"]["name"] for s in schemas}
    assert "radar" in names(seat_run_schemas("read", live=True))
    assert "radar" not in names(seat_run_schemas("read"))
    assert "radar" not in names(seat_run_schemas("read", plugins=True, agent_desk=True))   # not folded into plugins
    save_roster(Roster(seats={
        "biff": Seat(name="biff", persona="biff", role="r", live=True),
        "dj": Seat(name="dj", persona="dj", role="r"),
    }))
    sess = SimpleNamespace()
    mark_session(sess, resolve_seat_room("biff"))
    assert sess.seat_room_live is True and "radar" in names(seat_room_schemas(sess))
    clear_session(sess)
    assert sess.seat_room_live is False
    mark_session(sess, resolve_seat_room("dj"))
    assert "radar" not in names(seat_room_schemas(sess))


def test_bind_seat_agent_carries_live_and_the_context_names_the_seat():
    """source: shape"""
    from xlii.agent import _live_seat_of
    from xlii.handoff import bind_seat_agent

    agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
    bind_seat_agent(agent, Seat(name="biff", persona="biff", role="r", live=True), None)
    assert agent.session.seat_live is True and _live_seat_of(agent.session) == "biff"
    bind_seat_agent(agent, Seat(name="dj", persona="dj", role="r"), None)
    assert _live_seat_of(agent.session) == ""
    room = SimpleNamespace(seat_room="biff", seat_room_live=True)
    assert _live_seat_of(room) == "biff"


def test_radar_never_leaks_into_the_default_palettes():
    """source: invariant radar never leaks into the default palettes"""
    from xlii import door_tools, tool_schemas as TS

    door_tools.register()
    assert TS.get_tool_fn("radar") is not None
    assert "radar" not in {s["function"]["name"] for s in TS.tool_schemas()}
    assert "radar" not in TS.WORKER_REGISTRY
    assert "radar" in TS.LIVE_SEAT_TOOLS


# ------------------------------------------------------------- the door

def test_gate_a_live_seat_adds_the_name_citing_the_turn(radar):
    """source: spec proposals/watch-engine.md E1 (the live seat flag and the radar door)"""
    from xlii.tool_handlers.radar import t_radar

    ask = "Nvidia's been on a tear lately, what do you make of it?"
    r = t_radar(_ctx("biff", ask), {"op": "add", "subject": "nvda", "label": "Nvidia"})
    assert not r.is_error and "watching NVDA" in r.content
    (e,) = WE.load_radar()
    assert e["subject"] == "NVDA" and e["owner"] == "biff" and e["label"] == "Nvidia"
    assert e["provenance"] == f"biff: {ask}"                      # the turn, stamped by code
    assert e["expires"] is not None and not e["pinned"]
    # pinned stays; renewing keeps one entry
    t_radar(_ctx("biff", "pin apple"), {"op": "add", "subject": "AAPL", "pin": True})
    t_radar(_ctx("biff", "nvidia again"), {"op": "add", "subject": "NVDA"})
    entries = {e["subject"]: e for e in WE.load_radar()}
    assert set(entries) == {"NVDA", "AAPL"} and entries["AAPL"]["pinned"] and entries["AAPL"]["expires"] is None
    assert "NVDA" in t_radar(_ctx("biff"), {"op": "list"}).content
    assert "dropped" in t_radar(_ctx("biff"), {"op": "drop", "subject": "nvda"}).content
    assert [e["subject"] for e in WE.load_radar()] == ["AAPL"]


def test_gate_a_seat_that_is_not_live_adds_nothing(radar):
    """source: spec proposals/watch-engine.md E1 (the live seat flag and the radar door)"""
    from xlii.tool_handlers.radar import t_radar

    r = t_radar(_ctx(live_seat="", question="Nvidia's been on a tear"), {"op": "add", "subject": "NVDA"})
    assert r.is_error and "not live" in r.content and WE.load_radar() == []


def test_the_door_refuses_a_kind_that_is_off_and_bad_ops(radar):
    """source: invariant the door refuses a kind that is off and bad ops"""
    from xlii.tool_handlers.radar import t_radar

    r = t_radar(_ctx("biff", "watch my downloads"), {"op": "add", "subject": "Downloads", "kind": "folder"})
    assert r.is_error and "not enabled" in r.content and WE.load_radar() == []
    assert t_radar(_ctx("biff"), {"op": "fly"}).is_error
    assert t_radar(_ctx("biff"), {"op": "add"}).is_error
    long = "x" * 400
    t_radar(_ctx("biff", long), {"op": "add", "subject": "TSM"})
    assert len(WE.load_radar()[0]["provenance"]) <= 170              # provenance is capped


def test_config_row_toggles_live_per_seat(cfg_env, tmp_path):
    """source: spec proposals/watch-engine.md E1 (the live seat flag and the radar door)"""
    from xlii import active_session
    from xlii.config import GlobalConfig
    from xlii.panes.face_config import FaceConfigPane
    from xlii.roster import load_roster
    from tests.test_serve_face import _fake_state

    save_roster(Roster(seats={
        "biff": Seat(name="biff", persona="biff", role="r", live=True),
        "dj": Seat(name="dj", persona="dj", role="r"),
    }))
    cfg = GlobalConfig(model="grok-4.7")
    cfg.save = lambda: None
    state = _fake_state(tmp_path)
    state.cfg = cfg
    prev = active_session.set_active_session(state)
    try:
        pane = FaceConfigPane("faceconfig://")
        rows = {r.address.rsplit("/", 1)[-1]: r for r in pane.render().rows}
        assert rows["seatlive:biff"].text.strip() == "live · on" and rows["seatlive:dj"].text.strip() == "live · off"
        assert [v for v, _ in rows["seatlive:dj"].choices] == ["off", "on"]
        assert pane.apply_value("faceconfig://seatlive:dj", "on")
        assert load_roster().seats["dj"].live is True
        pane.apply_value("faceconfig://seatlive:biff", "off")
        assert load_roster().seats["biff"].live is False
    finally:
        active_session.set_active_session(prev)
