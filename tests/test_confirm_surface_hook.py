"""A surface's confirm hook (the face's approve card, the TUI's modal) and the
background-job overlay (``jobs._noninteractive_confirm``) compose. A job that
started before the surface installed its hook must never put back the hook it
saw first.

2026-10-31: the face booted while a background job (the watch pass) was
running. The job's shim had captured ``stdin_confirm``; the face then put its
card hook on top; the job ended and restored ``stdin_confirm``. Mojo's
spend-grant ask then read the face process's stdin (the launcher's pipe,
already read by the face's own watcher) and the turn hung for good (py-spy:
``face-chat-turn`` in ``stdin_confirm``, buglog b18).
"""

from __future__ import annotations

import threading

import pytest

from xlii import jobs, tools


@pytest.fixture(autouse=True)
def _clean_hook(monkeypatch):
    monkeypatch.setattr(tools, "_confirm", tools.stdin_confirm)
    monkeypatch.setattr(jobs, "_confirm_depth", 0)
    monkeypatch.setattr(jobs, "_confirm_prev", None)
    yield


def _on_other_thread(fn):
    out = []
    t = threading.Thread(target=lambda: out.append(fn()))
    t.start()
    t.join(5)
    return out[0]


def test_a_job_that_started_first_never_puts_stdin_back_over_the_faces_hook():
    """source: live face 2026-10-31 "its stuck on a simple tas" — py-spy: face-chat-turn in stdin_confirm under assign_seat's grant ask
    The job enters first (it captures stdin_confirm), the face installs its
    card hook, the job ends: the face's hook is still the one in place, and a
    turn's ask reaches it, not stdin."""
    card: list[str] = []

    def face(prompt: str = "") -> str:
        card.append(prompt)
        return "y"

    with jobs._noninteractive_confirm():
        prev = jobs.install_surface_confirm(face)
        assert prev is tools.stdin_confirm
        assert _on_other_thread(lambda: tools._confirm("grant $2 to iris?")) == "y"
    assert tools._confirm is face
    assert tools._confirm("spend?") == "y" and card == ["grant $2 to iris?", "spend?"]


def test_a_background_jobs_own_ask_still_fails_closed_under_the_surface_hook():
    """source: invariant a prompt raised on a background job thread never waits on a human"""
    asked: list[str] = []
    jobs.install_surface_confirm(lambda p="": asked.append(p) or "y")
    with jobs._noninteractive_confirm():

        def bg() -> str:
            jobs._BG.active = True
            try:
                return tools._confirm("run it?")
            finally:
                jobs._BG.active = False

        assert _on_other_thread(bg) == "n" and asked == []


def test_restoring_the_surface_hook_while_a_job_runs_lands_after_the_job_ends():
    """source: invariant the face's teardown restores the hook it found, whichever order the job ends in"""
    def face(p: str = "") -> str:
        return "y"

    prev = jobs.install_surface_confirm(face)
    with jobs._noninteractive_confirm():
        assert jobs.install_surface_confirm(prev) is face
    assert tools._confirm is tools.stdin_confirm


def test_a_job_never_overwrites_a_hook_assigned_straight_over_its_shim():
    """source: invariant a job ends by removing only its own shim, never another body's hook"""
    def other(p: str = "") -> str:
        return "y"

    with jobs._noninteractive_confirm():
        tools._confirm = other            # a body that still assigns the global by hand
    assert tools._confirm is other
