"""antigravity A1 — a face talk seat on a Gemini brain runs on a TalkThread.

``GeminiNativeBackend`` takes the frozen rail (``takes_system_rail``), so the
face keeps one append-only thread per talk seat for the sitting, as it does
for an Anthropic brain (talk_thread.py). Gemini has one ``systemInstruction``
and no mid-conversation system message: on a talk thread's turn the
instruction is the rail alone and each turn's tail update — the ambient that
changes every turn — rides as a text part right after the human message in
its user turn, where it stays. The request is then one stable prefix that
Google's prefix cache reads on the next turn; every kept tool round goes back
with its thought signatures. Every other request (the REPL, a one-shot with
no thread) sends the system message whole, as before.

The wire is a fake ``streamGenerateContent`` (tests/test_gemini_native.py);
nothing leaves the machine."""

from __future__ import annotations

import json

import pytest

from tests.test_face_talk_thread import _PERSONA_PROMPT, _ambient, _persona, talk  # noqa: F401 — the shared talk fixture
from tests.test_gemini_native import _SIG, _Wire, _backend, _event, _sse
from xlii import chat_backend as CB
from xlii.gemini_native import openai_messages_to_gemini
from xlii.talk_thread import TalkThread, takes_thread
from xlii.turn_prompt import TAIL_HEAD


@pytest.fixture(autouse=True)
def _lit(monkeypatch):
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {})


def _ledger(tmp_path):
    from tests.test_anthropic_stream import _ledger_lines

    return _ledger_lines(tmp_path)


def _texts(content: dict) -> list[str]:
    return [p["text"] for p in content["parts"] if "text" in p]


def _assert_wire_valid(body: dict) -> None:
    """Roles alternate from a user turn; every model turn with function calls
    is answered by the next user turn, one functionResponse per call."""
    roles = [c["role"] for c in body["contents"]]
    assert roles[0] == "user"
    assert all(a != b for a, b in zip(roles, roles[1:])), roles
    for i, c in enumerate(body["contents"]):
        calls = [p for p in c["parts"] if "functionCall" in p]
        if c["role"] == "model" and calls:
            answers = [p for p in body["contents"][i + 1]["parts"] if "functionResponse" in p]
            assert [a["functionResponse"]["name"] for a in answers] == [
                p["functionCall"]["name"] for p in calls]


# --------------------------------------------------------------------------- #
#  The gate
# --------------------------------------------------------------------------- #

def test_three_gemini_talk_turns_keep_one_thread_the_rail_and_the_signatures(tmp_path, talk):  # noqa: F811
    """source: spec proposals/antigravity-google-parity.md §2.1 + Gate A1 (a 3-turn talk session on gemini_native reuses one TalkThread, sends systemInstruction on the rail, preserves ThinkingReplay across turns, records cachedContentTokenCount)"""
    persona = _persona(tmp_path, turns=[("earlier ask", "earlier answer")])
    (tmp_path / "persona-project" / "a.py").write_text("print(1)\n")
    signed = [{"text": "I should read it.", "thought": True},
              {"functionCall": {"name": "read_file", "args": {"path": "a.py"}},
               "thoughtSignature": _SIG}]
    wire = _Wire(
        _sse(_event(signed, finish="STOP", usage={"promptTokenCount": 3000, "candidatesTokenCount": 9})),
        _sse(_event([{"text": "It prints 1."}], finish="STOP",
                    usage={"promptTokenCount": 3100, "candidatesTokenCount": 5,
                           "cachedContentTokenCount": 2950})),
        _sse(_event([{"text": "Nothing changed."}], finish="STOP",
                    usage={"promptTokenCount": 3300, "candidatesTokenCount": 4,
                           "cachedContentTokenCount": 3080})),
        _sse(_event([{"text": "Still nothing."}], finish="STOP",
                    usage={"promptTokenCount": 3500, "candidatesTokenCount": 3,
                           "cachedContentTokenCount": 3290})),
    )
    backend = _backend(wire, "httpx2", model="gemini-3-pro-preview")
    assert takes_thread(backend)
    thread = TalkThread("nova")
    asks = ("read a.py", "what changed?", "and now?")
    for n, ask in enumerate(asks, 1):
        talk(persona, ask, _ambient(n), backend, thread=thread)

    assert len(wire.requests) == 4
    assert thread.seeds == 1 and thread.backend is backend          # one thread, one brain instance
    bodies = [wire.body(i) for i in range(4)]
    # the rail alone, the same bytes on every request: no ambient, no tail
    rail = bodies[0]["systemInstruction"]
    assert all(b["systemInstruction"] == rail for b in bodies)
    assert len(rail["parts"]) == 1 and rail["parts"][0]["text"].startswith(_PERSONA_PROMPT)
    assert "now: 2026" not in json.dumps(rail) and "TURN CONTEXT" not in json.dumps(rail)
    # append-only: each request's contents are a byte-identical head of the next
    for a, b in zip(bodies, bodies[1:]):
        assert json.dumps(b["contents"][:len(a["contents"])]) == json.dumps(a["contents"])
    # each human message is only what the owner typed, its tail update right after it
    last = bodies[3]["contents"]
    humans = [c for c in last if c["role"] == "user" and _texts(c) and _texts(c)[0] in asks]
    assert [_texts(c)[0] for c in humans] == list(asks)
    for n, c in enumerate(humans, 1):
        update = _texts(c)[1]
        assert update.startswith(TAIL_HEAD)
        assert f"now: 2026-10-10T23:1{n}:00Z" in update
        assert f"[section: recall]\n## journal recall for question {n}" in update
    assert _texts(last[0]) == ["earlier ask"]                         # the seeded turn, as persisted
    # turn 1's signed tool round rides back verbatim on turns 2 and 3 (the thread's replay store)
    for body in bodies[1:]:
        rounds = [c["parts"] for c in body["contents"]
                  if c["role"] == "model" and any("functionCall" in p for p in c["parts"])]
        assert rounds == [signed]
        _assert_wire_valid(body)
    assert len(thread.replay) == 1
    # cachedContentTokenCount lands in the ledger, per turn
    orch = [ln for ln in _ledger(tmp_path) if ln["role"] == "orch"]
    assert [ln["cached"] for ln in orch[-3:]] == [2950, 3080, 3290]


def test_a_one_shot_without_a_thread_keeps_todays_bytes_on_gemini(tmp_path, talk):  # noqa: F811
    """source: invariant a Gemini request off a talk thread (a one-shot, /mojo, a watch update) sends the system message whole and the fused ambient + "---" + prompt, as before A1"""
    persona = _persona(tmp_path, turns=[("earlier ask", "earlier answer")])
    wire = _Wire(_sse(_event([{"text": "ok"}], finish="STOP")))
    talk(persona, "hello", _ambient(1), _backend(wire, model="gemini-2.5-flash"))
    body = wire.body()
    assert len(body["systemInstruction"]["parts"]) == 1
    assert _texts(body["contents"][-1]) == [f"{_ambient(1)}\n\n---\n\nhello"]
    assert "TURN CONTEXT" not in json.dumps(body)


def test_a_repl_turn_on_a_gemini_home_keeps_the_tail_in_the_system_instruction(tmp_path, monkeypatch):
    """source: invariant the REPL's tail (attached docs, the mode directive) stays in systemInstruction on Gemini: only a talk thread moves it into the conversation"""
    from tests.test_anthropic_stream import _turn_agent

    wire = _Wire(_sse(_event([{"text": "ok"}], finish="STOP")))
    agent, _out, _tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = _backend(wire, model="gemini-2.5-flash")
    agent.attached_docs = [("notes", "DOC BODY 42")]
    agent.run_turn("hello")
    body = wire.body()
    [part] = body["systemInstruction"]["parts"]
    assert part["text"] == agent.history[0]["content"] and "DOC BODY 42" in part["text"]
    assert _texts(body["contents"][-1]) == ["hello"]
    assert "TURN CONTEXT" not in json.dumps(body["contents"])


# --------------------------------------------------------------------------- #
#  The placement, and when it folds back
# --------------------------------------------------------------------------- #

def _history():
    return [{"role": "system", "content": "RAIL\n\nTAIL"},
            {"role": "user", "content": "u1"}, {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"}]


def test_each_update_rides_right_after_its_human_message_and_the_rail_stands_alone():
    """source: spec proposals/antigravity-google-parity.md §2.1 (systemInstruction on the rail; the per-turn tail stays out of it, append-only)"""
    tails = {"tail": "\n\nTAIL", "sent": {1: "U1", 3: "U2"}, "thread": True}
    system, contents = openai_messages_to_gemini(_history(), system_rail="RAIL", system_tails=tails)
    assert system == ["RAIL"]
    assert [c["parts"] for c in contents] == [
        [{"text": "u1"}, {"text": "U1"}], [{"text": "a1"}], [{"text": "u2"}, {"text": "U2"}]]


def test_two_human_messages_in_one_run_keep_each_update_after_its_own_message():
    """source: invariant an update never moves once sent: a second human message merged into the same user turn goes after the first message's update, not before it"""
    history = [{"role": "system", "content": "RAIL\n\nTAIL"},
               {"role": "user", "content": "u1"}, {"role": "user", "content": "u2"}]
    tails = {"tail": "\n\nTAIL", "sent": {1: "U1", 2: "U2"}, "thread": True}
    _s, contents = openai_messages_to_gemini(history, system_rail="RAIL", system_tails=tails)
    assert contents == [{"role": "user", "parts": [
        {"text": "u1"}, {"text": "U1"}, {"text": "u2"}, {"text": "U2"}]}]


@pytest.mark.parametrize("tails,why", [
    ({"tail": "\n\nOTHER", "sent": {1: "U1"}, "thread": True}, "a tail that is not the system message's"),
    ({"tail": "\n\nTAIL", "sent": {1: "U1", 2: "U9"}, "thread": True}, "an update with no human message"),
    ({"tail": "\n\nTAIL", "sent": {1: "U1"}}, "a turn off a talk thread"),
])
def test_otherwise_the_whole_system_message_goes_as_before(tails, why):
    """source: invariant the model sees every tail update or none — a split that cannot place them all keeps the whole system message (P1's layout)"""
    system, contents = openai_messages_to_gemini(_history(), system_rail="RAIL", system_tails=tails)
    assert system == ["RAIL\n\nTAIL"], why
    assert [c["parts"] for c in contents] == [[{"text": "u1"}], [{"text": "a1"}], [{"text": "u2"}]]


def test_a_gemini_thread_backend_takes_the_rail_and_its_knobs_follow_the_row():
    """source: spec proposals/antigravity-google-parity.md §2.1 (takes_system_rail = True on GeminiNativeBackend); the row's context_cache edit reaches the kept instance like the other knobs"""
    from xlii.gemini_cache import CacheSettings

    wire = _Wire()
    kept = _backend(wire, model="gemini-2.5-flash")
    thread = TalkThread("nova")
    assert thread.adopt_backend(kept) is kept
    edited = _backend(wire, model="gemini-2.5-flash", effort="low",
                      context_cache=CacheSettings(min_tokens=40_000))
    assert thread.adopt_backend(edited) is kept                     # same brain: no re-seed
    assert kept.effort == "low" and kept.context_cache == CacheSettings(min_tokens=40_000)
