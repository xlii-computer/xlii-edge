"""ask_seat — a live seat hands an ask to another seat, one hop.

Owner (2026-10-04): "have @biff get with @scribe and get some notes taken" —
Biff had no door to Scribe and read files until the tool cap. Now a live
seat posts a house job for the other seat, with its note; the answer lands
on the owner's tape under that seat's chip; Mojo's watch covers it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.roster import Roster, Seat, save_roster


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    save_roster(Roster(seats={
        "biff": Seat(name="biff", persona="biff", role="r", live=True),
        "scribe": Seat(name="scribe", persona="scribe", role="r", agent_desk=True),
    }))
    return tmp_path


def _ctx(tmp_path, *, live_seat="biff", question="have @biff get with @scribe and take notes",
         registry="REG", sitting=None):
    return SimpleNamespace(
        live_seat=live_seat, turn_question=question, job_registry=registry, sitting=sitting,
        cfg=SimpleNamespace(jobs={"board": str(tmp_path / "jobs")}, cc_followup_minutes=15),
        project=SimpleNamespace(project_root=tmp_path / "proj"), pool="POOL", clients="CLIENTS",
    )


def test_a_live_seat_hands_an_ask_with_only_what_the_other_needs(cfg_env, tmp_path, monkeypatch):
    """source: invariant a live seat hands an ask with only what the other needs"""
    from xlii.cc_watch import load_watches
    from xlii.tool_handlers.seats import t_ask_seat

    posted: dict = {}

    def fake_post(seat, task, cfg, **kw):
        posted.update(seat=seat, task=task, **kw)
        return SimpleNamespace(id="a" * 32), "h7"

    monkeypatch.setattr("xlii.seat_run.post_house_seat", fake_post)
    r = t_ask_seat(_ctx(tmp_path), {"seat": "scribe", "ask": "keep notes on the supply-chain radar",
                                   "context": "names: TSM, ASML, SpaceX (private)"})
    assert not r.is_error and r.content.startswith("handed to scribe → " + "a" * 32)
    assert posted["seat"] == "scribe" and posted["task"] == "keep notes on the supply-chain radar"
    assert posted["registry"] == "REG" and posted["wait"] is False
    assert posted["pool"] == "POOL" and posted["xai_clients"] == "CLIENTS"
    assert posted["session_project"] == tmp_path / "proj"
    ctx_text = posted["context"]
    assert ctx_text.startswith("biff, a house seat, handed you this")
    assert "«have @biff get with @scribe and take notes»" in ctx_text          # the owner's ask
    assert "biff's note: names: TSM, ASML, SpaceX (private)" in ctx_text       # only what Biff chose
    assert "lands on the owner's tape under your own name" in ctx_text
    # Mojo's watch covers it like a CC
    (w,) = load_watches(_ctx(tmp_path).cfg)
    assert w["seat"] == "scribe" and w["id"] == "a" * 32 and w["ask"].startswith("@scribe (from biff):")


def test_refusals_keep_the_house_quiet(cfg_env, tmp_path, monkeypatch):
    """source: spec proposals/watch-engine.md E1 (ask_seat: a live seat hands an ask to another seat, one hop)"""
    from xlii.tool_handlers.seats import t_ask_seat

    calls: list = []
    monkeypatch.setattr("xlii.seat_run.post_house_seat",
                        lambda seat, task, cfg, **kw: calls.append(seat) or (SimpleNamespace(id="b" * 32), "h"))
    ok = {"seat": "scribe", "ask": "notes"}
    assert "not live" in t_ask_seat(_ctx(tmp_path, live_seat=""), ok).content           # not a live seat
    assert "that is you" in t_ask_seat(_ctx(tmp_path), {"seat": "biff", "ask": "x"}).content
    assert "unknown seat" in t_ask_seat(_ctx(tmp_path), {"seat": "ghost", "ask": "x"}).content
    assert t_ask_seat(_ctx(tmp_path), {"seat": "scribe"}).is_error                       # no ask
    assert "no seat runner" in t_ask_seat(_ctx(tmp_path, registry=None), ok).content      # nothing to run it
    monkeypatch.setattr("xlii.seat_run.count_open_house_jobs", lambda board: 4)
    assert "at cap (4)" in t_ask_seat(_ctx(tmp_path), ok).content
    assert calls == []                                                                     # nothing posted
    # a face room: the registry comes from the sitting
    monkeypatch.setattr("xlii.seat_run.count_open_house_jobs", lambda board: 0)
    sitting = SimpleNamespace(job_registry="FROM-SITTING")
    r = t_ask_seat(_ctx(tmp_path, registry=None, sitting=sitting), ok)
    assert not r.is_error and calls == ["scribe"]


def test_only_live_seats_see_ask_seat_and_it_never_leaks():
    """source: invariant only live seats see ask seat and it never leaks"""
    from xlii import door_tools, tool_schemas as TS
    from xlii.seat_run import seat_run_schemas

    names = lambda schemas: {s["function"]["name"] for s in schemas}
    assert {"radar", "ask_seat"} <= names(seat_run_schemas("read", live=True))
    assert "ask_seat" not in names(seat_run_schemas("read", plugins=True, agent_desk=True, doctor=True))
    door_tools.register()
    assert TS.get_tool_fn("ask_seat") is not None
    assert "ask_seat" not in names(TS.tool_schemas()) and "ask_seat" not in TS.WORKER_REGISTRY


def test_a_house_run_carries_the_registry_to_its_seat(cfg_env, tmp_path):
    """source: spec proposals/watch-engine.md E1 (ask_seat: a live seat hands an ask to another seat, one hop)
    post_house_seat → run_seat_ticket → the seat's session holds the
    registry, so ask_seat inside a job can post a job."""
    from xlii.seat_run import post_house_seat
    from tests.helpers import make_cfg

    cfg = make_cfg()
    cfg.jobs = {"board": str(tmp_path / "board"), "node": "test-node"}
    seen: dict = {}

    def oneshot(persona, task, **kw):
        agent = SimpleNamespace(session=SimpleNamespace(), project=None, lab_project=None)
        kw["on_agent"](agent)
        seen["agent"] = agent
        return "ok"

    class _Reg:
        def dispatch(self, kind, name, fn, detail="", **_kw):
            fn()
            return "job-1"

        def note_tool(self, *a):
            pass

        def get(self, jid):
            return None

    reg = _Reg()
    post_house_seat("biff", "say hi", cfg, registry=reg, oneshot=oneshot, wait=False)
    assert seen["agent"].session.job_registry is reg
    assert seen["agent"].session.seat_live is True
