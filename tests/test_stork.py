"""stork — the core seat builder (2026-09-23).

Ships with every install (seeded at boot, not an optional stock pick),
can't be removed, and its one tool DRAFTS a seat: it puts the `/seat add`
line in front of the owner as a proposal to approve (2026-09-27: a proposal
row, not a seeded input) and never writes the roster itself."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.roster import RosterError, load_roster, save_roster, seat_rm, validate


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    return cfg_dir


def _ctx(emitted=None):
    ctx = SimpleNamespace()
    if emitted is not None:
        ctx.emit_door = emitted.append
    return ctx


# --- core, not stock ------------------------------------------------------- #

def test_stork_is_core_not_an_optional_pick():
    """source: shape"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, is_core_seat

    assert "stork" in CORE_SEATS and "stork" not in STOCK_SEATS
    assert CORE_SEATS["stork"].seatbuilder is True
    assert CORE_SEATS["stork"].hire == "read"
    assert is_core_seat("Stork")


def test_ensure_core_seats_seeds_once_and_keeps_owner_edits(cfg_env):
    """source: shape"""
    from xlii.stock_seats import ensure_core_seats

    assert ensure_core_seats() == ["stork", "doctor", "howie"]
    seat = load_roster().seats["stork"]
    assert seat.seatbuilder is True and seat.hire == "read"
    # owner edits the role; a second boot must not clobber it
    r = load_roster()
    r.seats["stork"].role = "owner's own stork"
    save_roster(r)
    assert ensure_core_seats() == []
    assert load_roster().seats["stork"].role == "owner's own stork"


def test_ensure_core_seats_never_raises_on_a_bad_roster(cfg_env):
    """source: invariant ensure core seats never raises on a bad roster"""
    from xlii.stock_seats import ensure_core_seats

    (cfg_env / "roster.json").write_text("{not json")
    assert ensure_core_seats() == []


def test_core_seat_cannot_be_removed(cfg_env):
    """source: shape"""
    from xlii.stock_seats import ensure_core_seats

    ensure_core_seats()
    with pytest.raises(RosterError, match="core seat"):
        seat_rm("stork")
    assert "stork" in load_roster().seats


# --- propose_seat: drafts, never adds -------------------------------------- #

def test_propose_seat_proposes_the_line_and_leaves_the_roster_alone(cfg_env):
    """source: shape"""
    from xlii.tool_handlers.seats import t_propose_seat

    emitted: list = []
    res = t_propose_seat(_ctx(emitted), {
        "name": "mailman",
        "role": "You are Mailman. You check the inbox and report who replied.",
    })
    assert not res.is_error
    assert emitted and emitted[0]["action"].startswith("propose:/seat add mailman")
    assert emitted[0]["seat"] == "stork" and emitted[0]["name"] == "mailman"
    assert "for approval" in res.content
    assert "mailman" not in load_roster().seats   # stork never adds


def test_propose_seat_refuses_a_gig_brain_that_names_no_provider(cfg_env):
    """source: shape"""
    from xlii.tool_handlers.seats import t_propose_seat

    ctx = _ctx([])
    ctx.cfg = SimpleNamespace(gigwork={"providers": {
        "meta-muse": {"base_url": "https://api.meta.ai/v1", "api_key_env": "META_MUSE_API_KEY",
                      "model": "muse-spark-1.3", "kind": "openai_compat"}}})
    res = t_propose_seat(ctx, {"name": "muse_test", "role": "You are Muse Test.",
                               "brain": "gig:muse", "reasons": "tests the muse key"})
    assert res.is_error
    assert "'gig:muse' is not a configured gigwork provider" in res.content
    assert "configured: meta-muse" in res.content
    ok = t_propose_seat(ctx, {"name": "muse_test", "role": "You are Muse Test.",
                              "brain": "gig:meta-muse", "reasons": "tests the muse key"})
    assert not ok.is_error and "--brain gig:meta-muse" in ok.content
    # No providers at all: the refusal says what to do first.
    ctx.cfg = SimpleNamespace(gigwork={})
    none = t_propose_seat(ctx, {"name": "muse_test", "role": "r", "brain": "gig:x", "reasons": "y"})
    assert none.is_error and "/gigwork add first" in none.content


def test_proposed_line_is_a_working_seat_add(cfg_env):
    """source: property proposed line is a working seat add"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.tool_handlers.seats import t_propose_seat

    emitted: list = []
    t_propose_seat(_ctx(emitted), {
        "name": "paperboy",
        "role": "You are Paperboy. You fetch feeds and report the top items.",
    })
    line = emitted[0]["action"].split(":", 1)[1]
    console = SimpleNamespace(lines=[], print=lambda *a, **k: console.lines.append(a))
    _seat_handler(line, {"console": console})
    seat = load_roster().seats["paperboy"]
    assert seat.hire == "read" and seat.role.startswith("You are Paperboy")


def test_propose_seat_without_a_face_returns_the_line(cfg_env):
    """source: shape"""
    from xlii.tool_handlers.seats import t_propose_seat

    res = t_propose_seat(_ctx(), {"name": "health", "role": "You are Health."})
    assert "/seat add health" in res.content and "runs this line" in res.content


def test_propose_seat_refuses_existing_and_reserved_names(cfg_env):
    """source: invariant propose seat refuses existing and reserved names"""
    from xlii.stock_seats import ensure_core_seats
    from xlii.tool_handlers.seats import t_propose_seat

    ensure_core_seats()
    assert t_propose_seat(_ctx(), {"name": "stork", "role": "x"}).is_error
    assert t_propose_seat(_ctx(), {"name": "mojo", "role": "x"}).is_error


def test_grants_beyond_least_privilege_need_reasons(cfg_env):
    """source: shape"""
    from xlii.tool_handlers.seats import t_propose_seat

    bare = t_propose_seat(_ctx(), {"name": "writer", "role": "r", "hire": "write"})
    assert bare.is_error and "reasons" in bare.content
    ok = t_propose_seat(_ctx(), {"name": "writer", "role": "r", "hire": "write",
                                 "reasons": "it saves the daily report file"})
    assert not ok.is_error and "reasons: it saves" in ok.content


# --- palette: only a seatbuilder sees it ----------------------------------- #

def test_propose_seat_is_not_in_any_default_palette():
    """source: shape"""
    from xlii.door_tools import register
    from xlii.tool_schemas import tool_schemas

    register()
    assert "propose_seat" not in {s["function"]["name"] for s in tool_schemas()}


def test_only_a_seatbuilder_room_gets_propose_seat(cfg_env):
    """source: shape"""
    from xlii.seat_room import mark_session, resolve_seat_room, seat_room_schemas
    from xlii.stock_seats import ensure_core_seats

    ensure_core_seats()
    r = load_roster()
    r.seats.update(validate({"v": 1, "seats": {
        "sarah": {"cap": "worker", "hire": "read", "brain": "pool"}}}).seats)
    save_roster(r)

    def names(seat):
        s = SimpleNamespace()
        mark_session(s, resolve_seat_room(seat))
        return {x["function"]["name"] for x in seat_room_schemas(s)}

    stork, sarah = names("stork"), names("sarah")
    assert "propose_seat" in stork and "propose_seat" not in sarah
    assert "write_file" not in stork          # stork writes nothing


def test_stork_role_is_draft_only_and_splits_talk_from_build():
    """source: shape"""
    from xlii.stock_seats import CORE_SEATS

    role = CORE_SEATS["stork"].role
    assert "TALK" in role and "BUILD" in role
    assert "never add, edit, or remove a seat" in role
    assert "LEAST PRIVILEGE" in role
    # 2026-09-27: proposes for approval (no seeded input); the [house] ledger
    # is the source for providers and seats — never a desk search.
    assert "proposal" in role and "[house]" in role and "never search the desk" in role
    assert "loads the /seat add line" not in role


def test_face_prefill_door_becomes_an_input_prefill():
    """source: shape"""
    from xlii.serve_face import server as srv

    cls = next(c for c in vars(srv).values()
               if isinstance(c, type) and hasattr(c, "_emit_door"))
    sent: list = []
    fake = SimpleNamespace(send=sent.append)
    cls._emit_door(fake, {"action": "prefill:/seat add x --role \"r\""})
    assert sent == [{"type": "prefill", "text": "/seat add x --role \"r\""}]


def test_face_propose_door_becomes_a_proposal_row():
    """source: shape"""
    from xlii.serve_face import server as srv

    cls = next(c for c in vars(srv).values()
               if isinstance(c, type) and hasattr(c, "_emit_door"))
    sent: list = []
    fake = SimpleNamespace(send=sent.append)
    cls._emit_door(fake, {"action": "propose:/seat add x --role \"r\"", "seat": "stork", "name": "x"})
    assert sent == [{"type": "proposal", "line": "/seat add x --role \"r\"", "by": "stork", "name": "x"}]
    cls._emit_door(fake, {"action": "propose:   "})   # an empty proposal is dropped
    assert len(sent) == 1
