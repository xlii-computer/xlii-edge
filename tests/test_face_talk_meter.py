"""Face talk turns pay into the session meter, as lab turns already do.

Found live 2026-10-10: on a Claude home the face's meter read ``0K`` after
several talk turns — ``run_persona_oneshot`` discarded each turn's stats, and
only ``drive_turn`` (the lab path) recorded into the session.
"""

from __future__ import annotations

import threading

from tests.test_seat_turns import face  # noqa: F401 — the shared face fixture
from xlii.agent import SessionState
from xlii.agent_stats import CallStats, TurnStats
from xlii.session_meter import record_turn


def _stats(context: int, cost: float, tokens: int = 1000) -> TurnStats:
    st = TurnStats(orch=CallStats(prompt_tokens=tokens, completion_tokens=0, cost_usd=cost))
    st.context_tokens = context
    st.cached_tokens = context // 2
    return st


def test_an_off_screen_turn_pays_into_the_totals_but_leaves_the_meter(tmp_path):
    """source: invariant a seat that finished off screen never shows its own context size on the seat the owner is looking at"""
    session = SessionState()
    shown = _stats(12_000, 0.03)
    record_turn(session, shown)
    record_turn(session, _stats(90_000, 0.10), set_last=False)
    assert session.last_turn_stats is shown
    assert round(session.session_cost, 2) == 0.13
    assert session.session_tokens == 2000


def test_concurrent_seats_sum_exactly(tmp_path):
    """source: invariant two seats can finish at once on the face; their totals must not race"""
    session = SessionState()
    threads = [threading.Thread(target=lambda: [record_turn(session, _stats(1, 0.01), set_last=False)
                                                for _ in range(200)]) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert session.session_tokens == 8 * 200 * 1000
    assert round(session.session_cost, 2) == 16.0


def test_a_face_talk_turn_on_screen_sets_the_meter(face):  # noqa: F811
    """source: live 2026-10-10 the face meter read 0K after several Claude talk turns"""
    stats = _stats(12_500, 0.04)
    face.seats.during["mojo"] = lambda kw: kw["on_stats"](stats)
    face.run("hello")
    face.wait_landed("mojo")
    session = face.state.agent.session
    assert session.last_turn_stats is stats
    assert round(session.session_cost, 2) == 0.04


def test_an_off_screen_seat_pays_but_does_not_move_the_meter(face):  # noqa: F811
    """source: invariant a seat that finished off screen never shows its own context size on the seat the owner is looking at"""
    srv, seats = face.server, face.seats
    sarah = _stats(80_000, 0.20)
    seats.during["sarah"] = lambda kw: kw["on_stats"](sarah)
    face.run("/chat sarah")
    face.run("hello sarah")
    assert seats.wait_started("sarah")
    srv._dispatch_client_message("switch_seat", {"type": "switch_seat", "seat": "sample_persona"},
                                 conn_glass=False, mode="full")
    srv._run_chat_input(srv._inputs.get_nowait())
    face.wait_landed("sarah")
    session = face.state.agent.session
    assert session.last_turn_stats is None
    assert round(session.session_cost, 2) == 0.20
