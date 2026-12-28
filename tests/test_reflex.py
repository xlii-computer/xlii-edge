"""The reflex — Mojo's stage-1 front door (2026-09-23). Pure rules: a plain
xlii question goes to a system agent; the bar is high, desk-aware, and a
project conversation is never seized."""

from __future__ import annotations

import pytest

from xlii.reflex import MAX_REFLEX_CHARS, classify, handoff_framing

CMDS = ["seat", "howto", "chat", "promote", "remote"]


@pytest.mark.parametrize("msg,on_project,mid_thread,want", [
    # howie — how to use/change xlii
    ("how do I connect ssh to a project", False, False, "howie"),
    ("how do I use /remote with my desk", True, False, "howie"),
    ("ask howie about tiers", True, False, "howie"),
    # the project owns the subject — no reflex on a project desk without xlii
    ("how do I connect ssh to a project", True, False, None),
    ("how do I reverse a list in python", False, False, None),
    # doctor — xlii's own operation only
    ("my xlii keys aren't working", True, False, "doctor"),
    ("login is broken, getting 401", False, False, "doctor"),
    ("the build is broken", True, False, None),
    ("my tests are failing in xlii", True, False, None),   # a code bug is never doctor's
    # stork — a new house agent, never a bot in someone's codebase
    ("make me a bot that checks my email", False, False, "stork"),
    ("add a seat that watches CI", True, False, "stork"),
    ("build a bot that posts to slack", True, False, None),
    ("how do I make an agent", False, False, "stork"),     # how-to + new agent → stork
    # mid-thread: a follow-up stays with its conversation
    ("still broken", False, True, None),
    ("still broken, xlii says 401", False, True, "doctor"),
])
def test_classify(msg, on_project, mid_thread, want):
    """source: spec proposals/mojo-plus.md (the reflex, Mojo's stage-1 front door, 2026-09-23)"""
    r = classify(msg, on_project=on_project, mid_thread=mid_thread, known_commands=CMDS)
    assert (r.seat if r else None) == want


def test_an_unknown_slash_word_is_not_an_xlii_signal():
    """source: spec proposals/mojo-plus.md (the reflex, Mojo's stage-1 front door, 2026-09-23)"""
    assert classify("how do I use /frobnicate here", on_project=True,
                    known_commands=CMDS) is None


def test_long_messages_are_for_thinking_not_reflex():
    """source: shape"""
    msg = "how do I set up a remote? " + "x" * MAX_REFLEX_CHARS
    assert classify(msg, on_project=False) is None


def test_two_named_agents_is_no_reflex():
    """source: shape"""
    assert classify("should howie or doctor look at this", on_project=False) is None


def test_framing_preloads_the_lens_and_the_release_valve():
    """source: shape"""
    r = classify("how do I connect ssh to a project", on_project=False)
    brief = handoff_framing(r, "how do I connect ssh to a project")
    assert "Mojo is handing this to you (howie)" in brief
    assert "hand_back" in brief and brief.endswith("how do I connect ssh to a project")


# The owner's line from 2026-11-17 18:58, mid-thread after a YouTube talk with Mojo.
_MENTION = ("well. what do you think? whats most efficient in the long run? this wont "
            "be the last time I ask you something like this. do we build a plugin to do "
            "this since we have most of the parts? do we get sarah or howie to build"
            "something like this?")


def test_a_mentioned_agent_does_not_seize_the_thread():
    """source: live 2026-11-17 18:58 desk face — "do we get sarah or howie" handed howie a fragment"""
    assert classify(_MENTION, on_project=False, mid_thread=True) is None


@pytest.mark.parametrize("msg", [
    "howie, what do you think of that",
    "hey howie can you take this one",
    "ask howie whether that is the right plan",
    "what do you think @howie",
])
def test_an_addressed_agent_still_takes_the_thread(msg):
    """source: invariant mid-thread, a system agent the owner talks TO still takes the question"""
    r = classify(msg, on_project=False, mid_thread=True)
    assert r is not None and r.seat == "howie"


def test_framing_carries_the_thread_it_came_out_of():
    """source: live 2026-11-17 19:01 — howie answered an 11-09 OBS thread, not the YouTube one"""
    r = classify("ask howie about tiers", on_project=False)
    thread = [("can dj stream youtube?", "no card streams youtube directly"),
              ("then what?", "porter can fetch it first " + "x" * 2000)]
    brief = handoff_framing(r, "howie, what do you think?", thread)
    assert "owner: can dj stream youtube?" in brief
    assert "mojo: no card streams youtube directly" in brief
    assert brief.index("can dj stream youtube") < brief.index("The owner asked:")
    assert brief.endswith("howie, what do you think?")
    assert len(brief) < 2500                       # a long reply is clipped, not pasted whole


def test_framing_without_a_thread_is_unchanged():
    """source: shape"""
    r = classify("ask howie about tiers", on_project=False)
    assert "conversation this came out of" not in handoff_framing(r, "q", [])
