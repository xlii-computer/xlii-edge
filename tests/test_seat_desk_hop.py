"""Hopping seat to seat keeps the owner's desk (2026-10-03).

/chat howie then /chat scribe made scribe's desk "chat/howie" — the session
stood on howie's island, and "the desk you walked in from" was read from
there. Scribe set up shop in howie's space. The desk is now the owner's own
desk from when they first entered a seat; another seat's island never is."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.repl_cmds.switch import _seat_origin_desk


def _p(name):
    return SimpleNamespace(name=name)


def test_entering_from_a_real_desk_remembers_it():
    """source: shape"""
    home = _p("scratch/home")
    state = SimpleNamespace(project=home)
    assert _seat_origin_desk(state) is home
    assert state._seat_origin_desk is home


def test_a_hop_from_another_seats_island_reuses_the_owners_desk():
    """source: shape"""
    home = _p("scratch/home")
    state = SimpleNamespace(project=home)
    _seat_origin_desk(state)                         # /chat howie, from Home
    state.project = _p("chat/howie")                 # now standing on howie's island
    assert _seat_origin_desk(state) is home          # /chat scribe → the owner's desk


def test_with_nothing_remembered_the_code_surface_is_the_desk():
    """source: shape"""
    lab = _p("iXaac-lab")
    state = SimpleNamespace(project=_p("chat/howie"),
                            _profile_stash={"code": SimpleNamespace(project=lab)})
    assert _seat_origin_desk(state) is lab


def test_an_island_is_never_a_desk():
    """source: invariant an island is never a desk"""
    state = SimpleNamespace(project=_p("chat/howie"), _seat_origin_desk=_p("chat/sarah"))
    assert _seat_origin_desk(state) is None
