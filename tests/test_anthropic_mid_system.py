"""anthropic-parity P2b-1 — the mid-conversation system channel.

On a model that takes ``role: "system"`` messages (CAP_MID_SYSTEM: Opus 5 and
5.5, Opus 4.8, Fable 5 and 5.1, Mythos 5 and 5.1), the system blocks carry the
frozen rail only and each turn's tail rides as a system message after the
human message that opened the turn, so a tail change leaves the history ahead
of it a stable cached prefix. Earlier tails stay where they were sent
(append-only). Models without the bit keep P1's layout; xAI and compat bytes
are pinned in tests/test_anthropic_rail.py. Tool results that are errors carry
``is_error``; the ledger line gains ``cache_write``."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from tests.test_anthropic_rail import _anthropic, _cfg, _key, _staged_agent
from tests.test_anthropic_stream import (
    _Wire,
    _block_start,
    _block_stop,
    _end,
    _json,
    _ledger_lines,
    _start,
    _text_reply,
    _thinking_tool_reply,
)
from xlii.anthropic_native import check_breakpoints
from xlii.turn_prompt import TAIL_COMPLETE_HEAD, TAIL_HEAD

_MARK = {"type": "ephemeral"}


def _unmarked(x):
    """``x`` with every cache_control mark removed: a moving mark is not an
    invalidator (prompt-caching.md, "Finding the invalidator")."""
    if isinstance(x, dict):
        return {k: _unmarked(v) for k, v in x.items() if k != "cache_control"}
    if isinstance(x, list):
        return [_unmarked(v) for v in x]
    return x


def _message_marks(body) -> list[tuple[int, int]]:
    return [(k, j) for k, m in enumerate(body["messages"]) if isinstance(m["content"], list)
            for j, b in enumerate(m["content"]) if "cache_control" in b]


def _assert_placement(body) -> None:
    """The API's rules for a mid-conversation system message: never
    messages[0]; right after a user message; last, or followed by an
    assistant turn; text only, no cache mark. And ≤ 4 marks, 1h before 5m."""
    msgs = body["messages"]
    assert msgs[0]["role"] == "user"
    for k, m in enumerate(msgs):
        if m["role"] != "system":
            continue
        assert isinstance(m["content"], str) and "cache_control" not in m
        assert msgs[k - 1]["role"] == "user"
        assert k == len(msgs) - 1 or msgs[k + 1]["role"] == "assistant"
    check_breakpoints(body)


def _usage(fresh: int, written: int, read: int) -> dict:
    return {"input_tokens": fresh, "output_tokens": 1,
            "cache_creation_input_tokens": written, "cache_read_input_tokens": read}


def _orch(tmp_path) -> list[dict]:
    return [ln for ln in _ledger_lines(tmp_path) if ln["role"] == "orch"]


# --------------------------------------------------------------------------- #
#  The gate: a tail change every turn leaves the history cache intact
# --------------------------------------------------------------------------- #

def test_a_tail_that_changes_every_turn_leaves_the_history_a_stable_cached_prefix(
        tmp_path, monkeypatch):
    """source: live 2026-10-10 owner ledger, claude-opus-4-8: cached 6,205 of ~12k per turn — history re-billed
    Three turns, the budget note (a tail section) different on each: the rail
    is the whole system and never moves, turn 3 carries turn 2's request as
    its byte-identical prefix with the mark at the end of the history before
    the tail, and the scripted read lands in the ledger with the writes."""
    agent = _staged_agent(tmp_path, monkeypatch)
    _prompt, rail = agent._system_prompt_parts()
    wire = _Wire(_text_reply("one", start_usage=_usage(50, 3000, 0)),
                 _text_reply("two", start_usage=_usage(40, 200, 3000)),
                 _text_reply("three", start_usage=_usage(45, 180, 3200)))
    agent.chat_backend = _anthropic(wire, model="claude-opus-4-8")
    for n, ask in enumerate(("first", "second", "third"), 1):
        agent.session.budget_note = f"Budget note {n}."
        agent.run_turn(ask)

    bodies = [wire.body(i) for i in range(3)]
    rail_block = {"type": "text", "text": rail, "cache_control": _MARK}
    assert all(b["system"] == [rail_block] for b in bodies)
    assert json.dumps(bodies[0]["tools"]) == json.dumps(bodies[2]["tools"])
    for n, body in enumerate(bodies, 1):
        tail = body["messages"][-1]
        assert tail["role"] == "system" and tail["content"].startswith(TAIL_HEAD)
        assert f"[section: budget]\n[BUDGET] Budget note {n}." in tail["content"]
        # the attached doc rides the first update only: it never changed
        assert ("[section: doc rules.md]" in tail["content"]) == (n == 1)
        # the one message mark: the human turn right before this turn's tail
        assert _message_marks(body) == [(len(body["messages"]) - 2, 0)]
        _assert_placement(body)
    one, two, three = (b["messages"] for b in bodies)
    assert json.dumps(_unmarked(three[:len(two)])) == json.dumps(_unmarked(two))
    assert json.dumps(_unmarked(two[:len(one)])) == json.dumps(_unmarked(one))
    assert [m["role"] for m in three] == [
        "user", "system", "assistant", "user", "system", "assistant", "user", "system"]

    lines = _orch(tmp_path)
    assert [ln["cached"] for ln in lines] == [0, 3000, 3200]
    assert [ln["cache_write"] for ln in lines] == [3000, 200, 180]
    assert lines[2]["in"] == 45 + 180 + 3200


# --------------------------------------------------------------------------- #
#  Tool rounds, the open round and thinking replay
# --------------------------------------------------------------------------- #

def test_the_tail_stays_after_the_human_turn_through_tool_rounds_and_an_open_round(
        tmp_path, monkeypatch):
    """source: spec claude-api skill prompt-caching.md § Mid-conversation system messages
    (must follow a user message and be last or followed by an assistant turn;
    deleting earlier ones invalidates later thinking on Fable 5.1). The tail is
    placed once per turn after the human message and the tool rounds append
    after it; the next turn keeps it byte for byte, and the open round still
    goes back with its thinking."""
    (tmp_path / "a.py").write_text("print(1)\n")
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_thinking_tool_reply("toolu_1"), _thinking_tool_reply("toolu_2"),
                 _text_reply("next"))
    agent.chat_backend = _anthropic(wire, model="claude-fable-5-1")
    agent.session.budget_note = "Budget note 1."
    text, _d, _s = agent.run_turn("read a.py", cancelled=lambda: len(wire.requests) >= 2)
    assert "cancelled" in text
    agent.session.budget_note = "Budget note 2."
    agent.run_turn("go on")

    first, loop, after = (wire.body(i) for i in range(3))
    for body in (first, loop, after):
        _assert_placement(body)
    assert [m["role"] for m in loop["messages"]] == ["user", "system", "assistant", "user"]
    assert loop["messages"][:2] == first["messages"][:2]      # the tail never moved
    assert loop["messages"][2]["content"][0] == {
        "type": "thinking", "thinking": "", "signature": "SIG-toolu_1"}
    assert len(_message_marks(loop)) == 2                       # human turn + newest tool_result

    msgs = after["messages"]
    assert [m["role"] for m in msgs] == [
        "user", "system", "assistant", "user", "assistant", "user", "user", "system"]
    assert msgs[1] == first["messages"][1]                      # turn one's tail, kept as sent
    assert "Budget note 2." in msgs[-1]["content"] and "Budget note 1." in msgs[1]["content"]
    assert msgs[4]["content"][0] == {                            # the open round's thinking
        "type": "thinking", "thinking": "", "signature": "SIG-toolu_2"}
    assert msgs[5]["content"][0]["is_error"] is True             # cancelled before it ran
    assert after["system"] == first["system"]


def test_an_unchanged_tail_is_not_resent_and_a_cleared_one_says_so(tmp_path, monkeypatch):
    """source: invariant earlier tails stay in the transcript as sent (append-only); a new tail message is sent only when the tail changed, and a section that went away is named as removed"""
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_text_reply("one"), _text_reply("two"), _text_reply("three"))
    agent.chat_backend = _anthropic(wire, model="claude-opus-5")
    agent.run_turn("first")
    agent.run_turn("second")                       # same budget note, same doc
    agent.session.budget_note = None
    agent.attached_docs = []
    agent.run_turn("third")                        # the tail is now empty

    two, three = wire.body(1)["messages"], wire.body(2)["messages"]
    assert [m["role"] for m in two] == ["user", "system", "assistant", "user"]
    assert two[-1]["content"][-1]["cache_control"] == _MARK
    assert three[-1] == {"role": "system", "content": (
        f"{TAIL_HEAD}\n\n[section: budget] removed\n[section: doc rules.md] removed")}
    assert json.dumps(_unmarked(three[:len(two)])) == json.dumps(_unmarked(two))
    _assert_placement(wire.body(1))
    _assert_placement(wire.body(2))


# --------------------------------------------------------------------------- #
#  Models without the bit, the model list, the row knob
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model,kw", [
    ("claude-sonnet-5", {}), ("claude-haiku-4-5", {}), ("claude-opus-4-1", {}),
    ("claude-opus-4-8", {"mid_system": False}),
])
def test_without_the_bit_the_tail_folds_into_the_system_blocks_as_in_p1(
        tmp_path, monkeypatch, model, kw):
    """source: spec claude-api skill prompt-caching.md § Mid-conversation system messages (not available on Claude Sonnet 5 — use top-level system there)"""
    agent = _staged_agent(tmp_path, monkeypatch)
    _prompt, rail = agent._system_prompt_parts()
    wire = _Wire(_text_reply("one"), _text_reply("two"))
    agent.chat_backend = _anthropic(wire, model=model, **kw)
    agent.run_turn("first")
    agent.session.budget_note = "Budget note 2."
    agent.run_turn("second")

    body = wire.body(1)
    assert body["system"] == [{"type": "text", "text": rail, "cache_control": _MARK},
                              {"type": "text", "text": agent.history[0]["content"][len(rail):]}]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][-1]["content"][-1]["cache_control"] == _MARK
    check_breakpoints(body)


def test_the_mid_system_model_list():
    """source: spec claude-api skill prompt-caching.md § Mid-conversation system messages + platform-availability.md (Opus 5, Opus 5.5, Opus 4.8, Fable 5 and 5.1, Mythos 5 and 5.1; not Sonnet 5)"""
    from xlii.chat_backend import CAP_MID_SYSTEM, model_takes_mid_system

    for yes in ("claude-opus-5", "claude-opus-5-5", "claude-opus-4-8", "claude-fable-5",
                "claude-fable-5-1", "claude-mythos-5", "claude-mythos-5-1",
                "claude-opus-4-8[1m]", "CLAUDE-OPUS-5", "claude-opus-4-8@20260101",
                "us.anthropic.claude-opus-4-8-v1:0"):
        assert model_takes_mid_system(yes), yes
    for no in ("claude-sonnet-5", "claude-sonnet-4-6", "claude-haiku-4-5", "claude-opus-4-7",
               "claude-opus-4-1", "claude-opus-50", "claude-mythos-preview", "grok-4.7", ""):
        assert not model_takes_mid_system(no), no
    assert CAP_MID_SYSTEM in _anthropic(lambda r: None, model="claude-opus-4-8").model_capabilities()
    assert CAP_MID_SYSTEM not in _anthropic(lambda r: None, model="claude-sonnet-5").model_capabilities()


def test_a_mid_system_row_knob_overrides_the_model_list(monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-1 (an optional mid_system: true|false on the provider row overrides the model list; anthropic_native rows only)"""
    from xlii.chat_backend import GigError, gig_providers, resolve_gig_backend

    monkeypatch.setenv("ANTHROPIC_RAIL_TEST_KEY", _key())
    assert gig_providers(_cfg())["claude"].mid_system is None
    assert resolve_gig_backend(_cfg(), "claude").takes_mid_system()           # opus 5: the list
    assert not resolve_gig_backend(_cfg(mid_system=False), "claude").takes_mid_system()
    on = resolve_gig_backend(_cfg(model="claude-sonnet-5", mid_system=True), "claude")
    assert on.takes_mid_system() and on.takes_mid_system("claude-haiku-4-5")
    for bad in ("yes", 1, "true"):
        with pytest.raises(GigError, match="mid_system must be true or false"):
            gig_providers(_cfg(mid_system=bad))
    compat = _cfg(mid_system=True)
    compat.gigwork["providers"]["claude"]["kind"] = "openai_compat"
    with pytest.raises(GigError, match="mid_system is honored by kind anthropic_native only"):
        gig_providers(compat)


def test_a_model_that_refuses_role_system_names_the_row_knob():
    """source: spec claude-api skill prompt-caching.md § Mid-conversation system messages (unsupported models return a 400 "role 'system' is not supported on this model")"""
    from xlii.chat_backend import GigError

    wire = _Wire((400, {"type": "error", "error": {
        "type": "invalid_request_error",
        "message": "role 'system' is not supported on this model"}}))
    backend = _anthropic(wire, model="claude-sonnet-5", mid_system=True)
    with pytest.raises(GigError, match="set mid_system: false on the provider row"):
        list(backend.create(messages=[{"role": "system", "content": "RAIL\n\nTAIL"},
                                      {"role": "user", "content": "hi"}],
                            system_rail="RAIL", stream=True,
                            system_tails={"tail": "\n\nTAIL", "sent": {1: "UPDATE"}}))
    assert wire.body(0)["messages"][-1] == {"role": "system", "content": "UPDATE"}


def test_named_tails_that_are_not_this_prompts_fall_back_to_p1():
    """source: invariant the tail the model reads is the tail of this turn's system prompt — a mismatch or an unplaceable newest tail sends P1's layout, never a stale tail"""
    from xlii.anthropic_native import openai_messages_to_anthropic

    history = [{"role": "system", "content": "RAIL\n\nTAIL NOW"},
               {"role": "user", "content": "u1"}, {"role": "assistant", "content": "a1"},
               {"role": "user", "content": ""}]                 # nothing to send at [3]
    for tails in ({"tail": "\n\nTAIL BEFORE", "sent": {1: "U1"}},
                  {"tail": "\n\nTAIL NOW", "sent": {1: "U1", 3: "U3"}}):
        system, msgs = openai_messages_to_anthropic(
            history, cache_marks=True, system_rail="RAIL", system_tails=tails)
        assert system == [{"type": "text", "text": "RAIL", "cache_control": _MARK},
                          {"type": "text", "text": "\n\nTAIL NOW"}]
        assert [m["role"] for m in msgs] == ["user", "assistant"]   # no partial layout
    system, msgs = openai_messages_to_anthropic(
        history, cache_marks=True, system_rail="RAIL",
        system_tails={"tail": "\n\nTAIL NOW", "sent": {1: "U1"}})
    assert system == [{"type": "text", "text": "RAIL", "cache_control": _MARK}]
    assert msgs[1] == {"role": "system", "content": "U1"}


# --------------------------------------------------------------------------- #
#  Per-section updates; the thread's records survive a /chat round trip and a
#  resumed episode
# --------------------------------------------------------------------------- #

def _section_names(update: str) -> list[str]:
    import re

    return re.findall(r"(?m)^\[section: ([^\]]+)\]", update)


def test_a_big_doc_rides_once_while_plan_mode_toggles_three_times(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-1 review (each update carries only the sections that changed, each under its own name; leaving a mode says mode none)"""
    from xlii.mode_controller import PlanController

    agent = _staged_agent(tmp_path, monkeypatch)
    big = "BIG-DOC-START " + "doc line " * 18000             # ~40k tokens' worth of text
    agent.attached_docs = [("big.md", big)]
    wire = _Wire(*(_text_reply(f"r{i}") for i in range(4)))
    agent.chat_backend = _anthropic(wire, model="claude-opus-4-8")
    agent.run_turn("read the doc")
    for mode in (PlanController(), None, PlanController()):
        agent.set_mode(mode)
        agent.run_turn("go on")

    last = wire.body(3)
    _assert_placement(last)
    assert json.dumps(last).count("BIG-DOC-START") == 1              # the doc rides once
    updates = [m["content"] for m in last["messages"] if m["role"] == "system"]
    assert len(updates) == 4
    assert "[section: doc big.md]" in updates[0]
    for u in updates:
        assert u.startswith(TAIL_HEAD)
        names = _section_names(u)
        assert len(names) == len(set(names))                         # one name, one section
    for u in updates[1:]:
        assert len(u) < 3000 and "doc big.md" not in u               # small mode updates
    assert _section_names(updates[1]) == ["mode", "writable domain"]
    assert "[section: mode]\nnone" in updates[2]                     # leaving says so
    assert "[section: writable domain] removed" in updates[2]
    assert "plan mode may call:" in updates[3]
    for n in range(1, 4):                                             # append-only throughout
        prev = wire.body(n - 1)["messages"]
        assert json.dumps(_unmarked(wire.body(n)["messages"][:len(prev)])) == json.dumps(
            _unmarked(prev))


def _switch(agent, state, leaving: str, target: str) -> None:
    """What repl_cmds.switch._live_switch does to the conversation: park
    history[1:] under the leaving surface's key, rebuild from the target's
    parked thread (or nothing)."""
    from xlii.repl_cmds.switch import _stash_history

    _stash_history(state, leaving, list(agent.history[1:]))
    parked = (state._history_stash or {}).get(target) or []
    agent.history = [{"role": "system", "content": agent.base_system_prompt}] + parked


def test_a_chat_round_trip_keeps_the_threads_tail_updates_byte_identical(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-1 review (two turns on A, one on B, back to A: A's earlier tail messages vanished — a history edit at position 1)"""
    agent = _staged_agent(tmp_path, monkeypatch)
    state = SimpleNamespace(_history_stash=None)
    wire = _Wire(*(_text_reply(f"r{i}") for i in range(4)))
    agent.chat_backend = _anthropic(wire, model="claude-fable-5-1")
    agent.run_turn("a one")
    agent.session.budget_note = "Budget note A2."
    agent.run_turn("a two")
    _switch(agent, state, "chat:a", "chat:b")
    agent.run_turn("b one")
    _switch(agent, state, "chat:b", "chat:a")
    agent.run_turn("a three")

    before, b_turn, after = wire.body(1), wire.body(2), wire.body(3)
    assert json.dumps(_unmarked(after["messages"][:len(before["messages"])])) == json.dumps(
        _unmarked(before["messages"]))
    assert after["system"] == before["system"]
    assert [m["role"] for m in after["messages"]][:5] == [
        "user", "system", "assistant", "user", "system"]
    # B is its own thread: its first update carries every section
    assert "[section: doc rules.md]" in b_turn["messages"][-1]["content"]
    _assert_placement(after)


def _episode_state(agent, tmp_path):
    return SimpleNamespace(agent=agent, project=agent.project, episode_id="ep-1",
                           cfg=SimpleNamespace(orchestrator_model="m"))


def test_a_resumed_episode_keeps_its_tail_updates_or_falls_back_to_p1(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-1 review (resume_episode rebuilds history from JSON; keep the thread's layout, or fall back to P1 — never a partial edit)"""
    from xlii import episode as EP

    def session(saved_tails: bool):
        root = tmp_path / ("kept" if saved_tails else "lost")
        root.mkdir()
        agent = _staged_agent(root, monkeypatch)
        state = _episode_state(agent, root)
        wire = _Wire(*(_text_reply(f"r{i}") for i in range(3)))
        agent.chat_backend = _anthropic(wire, model="claude-opus-5")
        agent.run_turn("one")
        agent.session.budget_note = "Budget note 2."
        agent.run_turn("two")
        EP.update_episode(state, started=True)
        path = EP._record_path(agent.project.xli_dir, "ep-1")
        if not saved_tails:                     # an episode saved before P2b-1
            rec = json.loads(path.read_text())
            del rec["turn_tails"]
            path.write_text(json.dumps(rec))
        agent.history = [agent.history[0]]      # a fresh process: nothing in memory
        assert EP.resume_episode(state, "ep-1") is not None
        agent.run_turn("three")
        return wire

    kept = session(True)
    two, three = kept.body(1), kept.body(2)
    assert json.dumps(_unmarked(three["messages"][:len(two["messages"])])) == json.dumps(
        _unmarked(two["messages"]))
    _assert_placement(three)

    lost = session(False)
    three = lost.body(2)
    assert [m["role"] for m in three["messages"]] == [
        "user", "assistant", "user", "assistant", "user"]         # P1: no updates at all
    assert len(three["system"]) == 2 and "cache_control" not in three["system"][1]


def test_a_trimmed_front_resends_every_section_rather_than_leaning_on_a_lost_one():
    """source: invariant the model holds a section only while the update that carried it is still in the thread"""
    from xlii.chat_backend import TurnMessage
    from xlii.turn_prompt import thread_tail_state

    def turn(seq, full, sections):
        m = TurnMessage(role="user", content=f"u{seq}")
        m.tail_record = {"sections": sections, "sent": "x", "seq": seq, "full": full}
        return m

    s1 = [("doc a.md", "A"), ("mode", "plan")]
    s2 = [("doc a.md", "A")]
    whole = [turn(0, True, s1), {"role": "assistant", "content": "r"}, turn(1, False, s2)]
    assert thread_tail_state(whole) == (s2, 2, True, ["doc a.md", "mode"])
    # the doc's carrier is gone: unproven, and the names the survivors carried
    assert thread_tail_state(whole[2:]) == ([], 2, False, ["doc a.md"])
    assert thread_tail_state(whole[:1] + whole[2:3])[:3] == (s2, 2, True)


def _compact(agent, keep_from: int) -> None:
    """What a keep-tail compaction leaves: a summary, then the kept turns as
    the same message objects."""
    agent.history = ([agent.history[0], {"role": "user", "content": "SUMMARY"},
                      {"role": "assistant", "content": "summary noted"}]
                     + agent.history[keep_from:])


def _human_at(agent, text: str) -> int:
    return next(i for i, m in enumerate(agent.history)
                if m.get("role") == "user" and m.get("content") == text)


def test_a_mode_left_after_compaction_never_stands(tmp_path, monkeypatch):
    """source: invariant a mode the owner left never stands after compaction
    Plan mode on at turn 3, compaction keeps turns 3-4 (turn 1's update is
    gone), the owner leaves plan mode: the next update is complete, says
    mode none and supersedes the surviving plan update. Before the gap a
    turn sends only what changed."""
    from xlii.mode_controller import PlanController

    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(*(_text_reply(f"r{i}") for i in range(5)))
    agent.chat_backend = _anthropic(wire, model="claude-opus-4-8")
    agent.run_turn("t1")
    agent.run_turn("t2")
    agent.set_mode(PlanController())
    agent.run_turn("t3")
    agent.run_turn("t4")
    third, fourth = wire.body(2)["messages"], wire.body(3)["messages"]
    assert third[-1]["content"].startswith(TAIL_HEAD)              # no gap: only what changed
    assert _section_names(third[-1]["content"]) == ["mode", "writable domain"]
    assert fourth[-1]["role"] == "user"                           # nothing changed: nothing sent
    _compact(agent, _human_at(agent, "t3"))
    agent.set_mode(None)
    agent.run_turn("t5")

    msgs = wire.body(4)["messages"]
    _assert_placement(wire.body(4))
    updates = [(k, m["content"]) for k, m in enumerate(msgs) if m["role"] == "system"]
    k_last, last = updates[-1]
    assert k_last == len(msgs) - 1 and last.startswith(TAIL_COMPLETE_HEAD)
    assert "[section: mode]\nnone" in last
    assert "[section: writable domain] removed" in last
    assert "[section: doc rules.md]" in last and "[section: budget]" in last
    assert all(k < k_last for k, u in updates if "plan mode may call:" in u)
    # the turn after the complete update is a plain delta again
    agent.session.budget_note = "Budget note C."
    wire.responses.append(_text_reply("r5"))
    agent.run_turn("t6")
    assert wire.body(5)["messages"][-1]["content"] == (
        f"{TAIL_HEAD}\n\n[section: budget]\n[BUDGET] Budget note C. Factor this into any "
        "costly action you propose (large swarms, loops, big context). You cannot change "
        "the account.")


def test_a_doc_undone_after_compaction_never_stands(tmp_path, monkeypatch):
    """source: invariant a mode the owner left never stands after compaction
    The same gap for an /undoc: a doc attached at turn 3 survives compaction
    in turn 3's update; after /undoc the complete update names it removed."""
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(*(_text_reply(f"r{i}") for i in range(5)))
    agent.chat_backend = _anthropic(wire, model="claude-opus-4-8")
    agent.run_turn("t1")
    agent.run_turn("t2")
    agent.attached_docs = agent.attached_docs + [("spec.md", "SPEC BODY")]
    agent.run_turn("t3")
    agent.run_turn("t4")
    _compact(agent, _human_at(agent, "t3"))
    agent.attached_docs = [d for d in agent.attached_docs if d[0] != "spec.md"]
    agent.run_turn("t5")

    msgs = wire.body(4)["messages"]
    _assert_placement(wire.body(4))
    last = msgs[-1]["content"]
    assert last.startswith(TAIL_COMPLETE_HEAD)
    assert "[section: doc spec.md] removed" in last
    assert "SPEC BODY" not in last and "[section: doc rules.md]" in last
    assert "[section: mode]\nnone" in last
    assert any("SPEC BODY" in m["content"] for m in msgs[:-1] if m["role"] == "system")


def test_a_non_anthropic_base_url_defaults_the_channel_off(monkeypatch):
    """source: spec claude-api skill platform-availability.md (mid-conversation system messages: not on Microsoft Foundry; Bedrock only through InvokeModel passthrough)"""
    from xlii.chat_backend import resolve_gig_backend

    monkeypatch.setenv("ANTHROPIC_RAIL_TEST_KEY", _key())
    proxy = "https://llm-proxy.example.internal/v1"
    off = resolve_gig_backend(_cfg(model="claude-opus-4-8", base_url=proxy), "claude")
    assert not off.takes_mid_system()
    on = resolve_gig_backend(_cfg(model="claude-opus-4-8", base_url=proxy, mid_system=True),
                             "claude")
    assert on.takes_mid_system()
    assert resolve_gig_backend(_cfg(model="claude-opus-4-8"), "claude").takes_mid_system()


# --------------------------------------------------------------------------- #
#  is_error on tool results
# --------------------------------------------------------------------------- #

def _tools_reply(*calls: tuple[str, str, str]):
    ev = [_start()]
    for i, (tool_id, name, args) in enumerate(calls):
        ev += [_block_start(i, {"type": "tool_use", "id": tool_id, "name": name, "input": {}}),
               _json(i, args), _block_stop(i)]
    return ev + _end("tool_use")


def test_refused_and_failed_tool_results_carry_is_error_on_anthropic_only(
        tmp_path, monkeypatch):
    """source: spec claude-api skill tool-use-concepts.md (when a tool execution fails, set "is_error": true and provide an informative error message)
    Plan mode refuses a writer at dispatch (P2a), a read of a missing file
    fails in its handler, a read of a real file succeeds: only the first two
    say is_error, and the OpenAI-shaped history carries no such key."""
    from xlii.mode_controller import PlanController

    (tmp_path / "a.py").write_text("print(1)\n")
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_tools_reply(("toolu_w", "write_file", '{"path": "b.py", "content": "x"}'),
                              ("toolu_r", "read_file", '{"path": "a.py"}'),
                              ("toolu_m", "read_file", '{"path": "missing.py"}')),
                 _text_reply("done"))
    agent.chat_backend = _anthropic(wire, model="claude-opus-5")
    agent.set_mode(PlanController())
    agent.run_turn("plan it")

    results = {b["tool_use_id"]: b for b in wire.body(1)["messages"][-1]["content"]}
    assert results["toolu_w"]["is_error"] is True and "plan mode" in results["toolu_w"]["content"]
    assert results["toolu_m"]["is_error"] is True
    assert "is_error" not in results["toolu_r"]
    assert not (tmp_path / "b.py").exists()
    tool_msgs = [m for m in agent.history if m.get("role") == "tool"]
    assert len(tool_msgs) == 3
    assert "is_error" not in json.dumps(agent.history)          # xAI / compat bytes: no key
    assert all(set(m) == {"role", "tool_call_id", "content"} for m in tool_msgs)


def test_a_refused_or_failed_dispatch_is_an_error_result_and_a_finished_pass_is_not():
    """source: invariant a dispatch_subagent that was refused or whose gig / jam pass raised reports an error; a worker's answer never does"""
    from xlii.agent_dispatch import worker_result_is_error

    for err in ("dispatch_subagent: 'task' is required",
                "dispatch_subagent: gig 'kimi' is not in gigwork.defaults.allow — hireable: x",
                "gigwork[claude] failed: GigError: anthropic_native claude/m: request refused (400)",
                "jam[pair] failed: GigError: boom"):
        assert worker_result_is_error(err), err
    for ok in ("--- worker[primary] · grok · 2 iter · 1.2k ---\ndispatch_subagent: quoted",
               "--- gigwork[claude] · m · 1 iter · 900 ---\ngigwork[x] failed: in the answer",
               "posted ad t-1 to pool p (job=explore budget max_usd=1)", ""):
        assert not worker_result_is_error(ok), ok


# --------------------------------------------------------------------------- #
#  The ledger's cache_write column
# --------------------------------------------------------------------------- #

def test_the_ledger_line_carries_cache_write_and_older_lines_still_read(tmp_path):
    """source: spec proposals/anthropic-parity.md P1 notes (the ledger has no column for cache writes — they are in the dollars, not in the line)"""
    from xlii import brain_ledger as BL
    from xlii.agent_stats import CallStats

    stats = SimpleNamespace(
        orch=CallStats(model="claude-opus-4-8", prompt_tokens=3425, completion_tokens=5,
                       cached_tokens=3200, cache_write_tokens=180, cost_usd=0.01),
        workers=CallStats(model="grok-4.7", prompt_tokens=100, completion_tokens=5),
        judges=None)
    lines = BL.turn_lines(stats, surface="repl", agent="code", brain="gig:claude", ts=1.0e9)
    assert list(lines[0])[6:9] == ["in", "cached", "cache_write"]
    assert lines[0]["cache_write"] == 180 and lines[1]["cache_write"] == 0
    old = {"ts": 1.0e9, "surface": "repl", "agent": "code", "brain": "gig:claude",
           "model": "claude-opus-4-8", "role": "orch", "in": 900, "cached": 600,
           "out": 3, "usd": 0.001}
    BL.append_lines([old] + lines, base=tmp_path)
    read = BL.read_lines(0.0, base=tmp_path, nodes=False)
    assert len(read) == 3
    sums = BL.totals(read, "brain")["gig:claude"]
    assert sums["cached"] == 3800 and sums["cache_write"] == 180


# --------------------------------------------------------------------------- #
#  Live (keyed, opt-in, never in CI)
# --------------------------------------------------------------------------- #

_LIVE = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get(
    "XLII_LIVE_ANTHROPIC", "").strip() == "1"


@pytest.mark.skipif(not _LIVE, reason="set ANTHROPIC_API_KEY and XLII_LIVE_ANTHROPIC=1 for three live turns")
def test_live_turn_three_reads_the_history_not_just_the_rail(tmp_path, monkeypatch):
    """source: live api.anthropic.com claude-opus-4-8 three turns, a changed tail each turn (opt-in; owner approves spend)"""
    import copy

    from xlii.anthropic_native import AnthropicNativeBackend
    from xlii.turn_prompt import build_code_system_prompt
    from tests.helpers import make_agent

    from xlii import brain_ledger as BL

    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    agent = make_agent(tmp_path)
    agent.base_system_prompt = build_code_system_prompt(agent.project)
    agent.history = [{"role": "system", "content": agent.base_system_prompt}]
    backend = AnthropicNativeBackend(
        label="live", model="claude-opus-4-8", api_key=os.environ["ANTHROPIC_API_KEY"],
        base_url="https://api.anthropic.com/v1",
    )
    sent: list[dict] = []
    real_create = backend.create

    def spy(**kw):
        sent.append(copy.deepcopy(kw))
        return real_create(**kw)

    backend.create = spy
    agent.chat_backend = backend
    for n in (1, 2, 3):
        agent.session.budget_note = f"Budget note {n}: answer in one word."
        agent.run_turn("Reply with the single word: ok")

    first = sent[0]
    reply = next(m for m in agent.history if m.get("role") == "assistant")
    body = backend._payload({
        "messages": first["messages"] + [reply, {"role": "user", "content": "x"}],
        "tools": first["tools"], "system_rail": first["system_rail"],
        "system_tails": first["system_tails"]}, stream=False)
    body = _unmarked(body)

    def count(**kw):
        return backend.client.messages.count_tokens(model="claude-opus-4-8", **kw).input_tokens

    floor = count(system=body["system"], tools=body["tools"], messages=body["messages"]) - count(
        messages=[{"role": "user", "content": "x"}])
    third = _orch(tmp_path)[2]
    assert third["cached"] >= floor, (third, floor)
    assert third["cache_write"] > 0
