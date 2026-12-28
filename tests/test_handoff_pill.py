"""The handoff pill (owner 2026-10-25: Iris said "If you want the card brought
up to the new contract, that is a howie job", and the owner switched to Howie
and pasted her refusal by hand — "the handoff pill, yes. that exactly what i
mean")."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from xlii.serve_face.seat_turns import SeatTurn, handoff_offer
from xlii.tool_handlers.handoff import t_hand_to

IRIS = ("The mugshot card refused the roll. mugshots.bot now answers generator version 3, and this card "
        "only draws version 1.\nIf you want the card brought up to the new contract, that is a howie job.")


@pytest.fixture
def roster(monkeypatch):
    r = NS(seats={"iris": NS(), "howie": NS(), "dj": NS()})
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: r)
    return r


def test_a_seat_points_at_another_and_the_face_gets_the_door(roster):
    """source: owner 2026-10-25 "the handoff pill, yes. that exactly what i mean" """
    sent: list[dict] = []
    ctx = NS(seat_room="iris", seat_name="", emit_door=sent.append)
    res = t_hand_to(ctx, {"seat": "Howie", "why": "the mugshots card speaks generator v1; the site is on v3"})
    assert not res.is_error and "→ ask howie" in res.content
    assert sent == [{"action": "handoff:howie", "seat": "iris",
                     "why": "the mugshots card speaks generator v1; the site is on v3"}]


def test_a_seat_not_on_the_roster_or_the_seat_itself_is_refused(roster):
    """source: invariant hand_to points only at another seat on the roster"""
    ctx = NS(seat_room="iris", seat_name="", emit_door=lambda p: pytest.fail("no door"))
    assert t_hand_to(ctx, {"seat": "nobody", "why": "x"}).is_error
    assert t_hand_to(ctx, {"seat": "iris", "why": "x"}).is_error
    assert t_hand_to(ctx, {"seat": "", "why": "x"}).is_error


def test_with_no_face_the_seat_says_it_in_a_line(roster):
    """source: invariant with no face to draw on (a ticket, a terminal) the seat names the other seat in its answer"""
    res = t_hand_to(NS(seat_room="", seat_name="iris", emit_door=None), {"seat": "howie", "why": "x"})
    assert not res.is_error and "no face here" in res.content


def test_the_offer_quotes_the_owners_question_and_the_reply():
    """source: owner screenshot 2026-10-25 (the owner pasted Iris's whole reply to Howie; the pill carries it, ready to send)"""
    turn = SeatTurn("iris", "can we look at some mugshots for dj")
    assert handoff_offer(turn, "iris", IRIS) is None                  # no hand_to: no pill
    turn.handoff = {"to": "howie", "why": "the card speaks generator v1"}
    ev = handoff_offer(turn, "iris", IRIS)
    assert (ev["type"], ev["from"], ev["to"]) == ("handoff_offer", "iris", "howie")
    assert ev["text"].startswith("iris pointed me to you — the card speaks generator v1.\n")
    assert "I asked iris: can we look at some mugshots for dj" in ev["text"]
    assert "> If you want the card brought up to the new contract, that is a howie job." in ev["text"]


def test_the_door_marks_the_turn_and_sends_nothing_mid_reply(tmp_path):
    """source: invariant the pill lands under the reply that points — never mid-stream, before the reply"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=NS(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append
    turn = SeatTurn("iris", "ask")
    server._emit_door({"action": "handoff:howie", "seat": "iris", "why": "v3"}, turn=turn)
    assert turn.handoff == {"to": "howie", "why": "v3"} and sent == []


def test_every_seat_holds_hand_to_and_no_default_palette_does():
    """source: invariant hand_to rides a seat's palette only — Mojo routes with assign_seat, a default turn never sees it"""
    from xlii.seat_run import seat_run_schemas
    from xlii.tool_schemas import tool_schemas

    names = {s["function"]["name"] for s in seat_run_schemas("read")}
    assert "hand_to" in names
    assert "hand_to" not in {s["function"]["name"] for s in tool_schemas()}
