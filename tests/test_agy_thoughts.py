"""antigravity A0 — agy's thinking and token usage over the ACP bridge.

``xlii/agy_acp.py`` forwards the model's thinking as ``agent_thought_chunk``
notifications (never as answer text) and keeps each turn's token usage — on
the session's totals and notes, and on the ``session/prompt`` answer in the
ACP draft shape — instead of dropping them. ``xlii/acp_client.py`` keeps the
thoughts apart from the answer and turns the usage into a note; the REPL
relay folds a run of thoughts to one dim mark. A scripted fake agy process
stands in for the CLI; nothing leaves the machine."""

from __future__ import annotations

import io
import sys

import pytest
from rich.console import Console

from tests.test_agy_acp import _FakeAgyProc, _sent
from xlii.acp_client import AcpClient, AcpResult, prompt_usage, usage_line
from xlii.agy_acp import AgyAcpAgent, acp_usage, usage_counts
from xlii.harness.acp_session import AcpHarnessSession
from xlii.repl_cmds.delegate import HarnessStreamRelay

# The CLI bridge runs only off a personal Google login (speak-easy #18).
pytestmark = pytest.mark.usefixtures("agy_cli_login")


def _step(**kw) -> dict:
    return {"event": "step_update", "step_update": {"conversation_id": "conv-123", **kw}}


def _result(response: str = "", **extra) -> dict:
    return {"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS",
                                          "response": response, **extra}}


def _run(turns: list[list[dict]], prompts=("think about it",)):
    """Drive the bridge in plan mode (no permission round-trip) over scripted
    agy turns; the ACP lines it wrote."""
    stdout = io.StringIO()

    def fake_popen(argv, **kw):
        del kw
        return _FakeAgyProc(argv, list(turns))

    agent = AgyAcpAgent(cli_path="/fake/agy", stdin=io.StringIO(""), stdout=stdout, popen=fake_popen)
    agent._handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    agent._handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
    sid = _sent(stdout)[1]["result"]["sessionId"]
    agent._handle({"jsonrpc": "2.0", "id": 3, "method": "session/set_mode",
                   "params": {"sessionId": sid, "modeId": "plan"}})
    for n, text in enumerate(prompts, 10):
        agent._handle({"jsonrpc": "2.0", "id": n, "method": "session/prompt",
                       "params": {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}})
    return agent, sid, _sent(stdout)


def _updates(out: list[dict], kind: str) -> list[str]:
    return [m["params"]["update"]["content"]["text"] for m in out
            if m.get("method") == "session/update" and m["params"]["update"]["sessionUpdate"] == kind]


def test_thinking_deltas_are_thought_chunks_and_never_answer_text():
    """source: spec proposals/antigravity-google-parity.md §1.5.2 (forward thinking / thought stream events as ACP agent_thought_chunk notifications)"""
    turn = [
        _step(step_index=1, state="ACTIVE", step_type="agent_response", thinking_delta="Reading the "),
        _step(step_index=1, state="ACTIVE", step_type="agent_response", thinking_delta="module first."),
        _step(step_index=1, state="DONE", step_type="agent_response", text_delta="It is sound."),
        _result("It is sound."),
    ]
    _agent, _sid, out = _run([turn])
    assert _updates(out, "agent_thought_chunk") == ["Reading the ", "module first."]
    assert _updates(out, "agent_message_chunk") == ["It is sound."]


def test_a_cumulative_thinking_field_sends_only_what_it_adds():
    """source: invariant a step's thinking reaches the client once: a field that repeats the step's whole thinking so far forwards only the new text"""
    turn = [
        _step(step_index=4, state="ACTIVE", step_type="agent_response", thinking="Plan: read"),
        _step(step_index=4, state="ACTIVE", step_type="agent_response", thinking="Plan: read, then test."),
        _step(step_index=4, state="ACTIVE", step_type="agent_response", thinking="Plan: read, then test."),
        _step(step_index=5, state="ACTIVE", step_type="agent_response", thinking="Second step."),
        _result("done"),
    ]
    _agent, _sid, out = _run([turn])
    assert _updates(out, "agent_thought_chunk") == ["Plan: read", ", then test.", "Second step."]


def test_a_thinking_steps_text_is_a_thought_and_the_result_still_answers():
    """source: spec proposals/antigravity-google-parity.md §1.5.2 (thought events forwarded as thoughts, not dropped and not shown as the answer)"""
    turn = [_step(step_index=1, state="DONE", step_type="thinking", text_delta="weighing two options"),
            _result("Option B.")]
    _agent, _sid, out = _run([turn])
    assert _updates(out, "agent_thought_chunk") == ["weighing two options"]
    assert _updates(out, "agent_message_chunk") == ["Option B."]      # the result's response, as before


def test_usage_rides_the_prompt_answer_and_the_session_keeps_it():
    """source: spec proposals/antigravity-google-parity.md §1.5.2 (capture token usage into session notes instead of dropping it); shape agentclientprotocol.com/rfds/end-turn-token-usage (draft)"""
    one = [_step(step_index=1, state="DONE", step_type="agent_response", text_delta="a"),
           _result("a", usage={"input_tokens": 1200, "output_tokens": 300, "cache_read_tokens": 800,
                               "total_tokens": 2300, "thinking_tokens": 90})]
    two = [_step(step_index=1, state="DONE", step_type="agent_response", text_delta="b"),
           _result("b", usage={"input_tokens": 100, "output_tokens": 20})]
    agent, sid, out = _run([one, two], prompts=("first", "second"))
    answers = {m["id"]: m["result"] for m in out if m.get("id") in (10, 11)}
    assert answers[10] == {"stopReason": "end_turn", "usage": {
        "totalTokens": 2300, "inputTokens": 1200, "outputTokens": 300,
        "thoughtTokens": 90, "cachedReadTokens": 800}}
    assert answers[11]["usage"] == {"totalTokens": 120, "inputTokens": 100, "outputTokens": 20}
    sess = agent._sessions[sid]
    assert sess.usage == {"input": 1300, "output": 320, "cached": 800, "thoughts": 90, "total": 2420}
    assert sess.notes == ["agy usage: 1,200 in · 300 out · 800 cached · 90 thinking",
                          "agy usage: 100 in · 20 out"]


def test_a_turn_without_usage_answers_as_before():
    """source: invariant a result with no usage leaves the session/prompt answer exactly {stopReason}"""
    _agent, _sid, out = _run([[_result("ok")]])
    assert [m["result"] for m in out if m.get("id") == 10] == [{"stopReason": "end_turn"}]
    assert usage_counts(None) == {} and usage_counts({"input_tokens": True}) == {}
    assert acp_usage({"input": 5, "output": 1, "total": 6}) == {
        "totalTokens": 6, "inputTokens": 5, "outputTokens": 1}


def test_the_client_keeps_thoughts_apart_and_turns_usage_into_a_note():
    """source: spec proposals/antigravity-google-parity.md §1.5.2 (consumers receive the thought chunks and the usage rather than losing them)"""
    client = AcpClient(cwd="/tmp", argv=["unused"])
    client.session_id = "s1"

    def fake_request(method, params, timeout=None):
        del method, params, timeout
        for kind, text in (("agent_thought_chunk", "hmm "), ("agent_message_chunk", "Answer."),
                           ("agent_thought_chunk", "done")):
            client._handle_notification({"method": "session/update", "params": {
                "update": {"sessionUpdate": kind, "content": {"type": "text", "text": text}}}})
        return {"stopReason": "end_turn", "usage": {"totalTokens": 50, "inputTokens": 40,
                                                    "outputTokens": 10, "cachedReadTokens": 30}}

    client._request = fake_request
    res = client.prompt("go")
    assert (res.text, res.thoughts) == ("Answer.", "hmm done")
    assert res.usage == {"totalTokens": 50, "inputTokens": 40, "outputTokens": 10, "cachedReadTokens": 30}
    assert res.notes == ["usage: 40 in · 10 out · 30 cached"]
    assert client.notes == []                      # per turn, never the client's standing warnings
    assert prompt_usage("nope") == {} and usage_line({}) == "" and AcpResult().notes == []


def test_an_agy_session_end_to_end_returns_the_answer_without_its_thinking_and_a_usage_note(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §1.5.2 (thought chunks forwarded and usage kept, through the real bridge subprocess)"""
    fake_agy = tmp_path / "fake-agy"
    fake_agy.write_text(
        "#!" + sys.executable + "\n"
        "import json, sys\n"
        "print(json.dumps({'event': 'init', 'conversation_id': 'c-live', 'init': {}}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    if not line.strip(): continue\n"
        "    print(json.dumps({'event': 'step_update', 'step_update': {\n"
        "        'conversation_id': 'c-live', 'step_index': 1, 'state': 'ACTIVE',\n"
        "        'step_type': 'agent_response', 'thinking_delta': 'SECRET-THOUGHT'}}), flush=True)\n"
        "    print(json.dumps({'event': 'step_update', 'step_update': {\n"
        "        'conversation_id': 'c-live', 'step_index': 1, 'state': 'DONE',\n"
        "        'step_type': 'agent_response', 'text_delta': 'the answer'}}), flush=True)\n"
        "    print(json.dumps({'event': 'result', 'result': {'conversation_id': 'c-live',\n"
        "        'status': 'SUCCESS', 'response': 'the answer',\n"
        "        'usage': {'input_tokens': 70, 'output_tokens': 7, 'cache_read_tokens': 40}}}), flush=True)\n"
    )
    fake_agy.chmod(0o755)
    monkeypatch.setenv("XLII_AGY_BIN", str(fake_agy))
    seen: list[str] = []
    session = AcpHarnessSession("agy", project_root=tmp_path, mode="plan", timeout_s=30.0,
                                on_event=lambda kind, update: seen.append(kind))
    res = session.run("check it")
    assert res.error is None
    assert res.text == "the answer" and "SECRET-THOUGHT" not in res.text
    assert "agent_thought_chunk" in seen
    assert "usage: 70 in · 7 out · 40 cached" in res.notes


def test_the_relay_folds_a_run_of_thoughts_to_one_dim_mark():
    """source: invariant a harness's thinking never reaches the answer on the REPL: a run of thought chunks shows as one dim mark, the way a tool call does"""
    con = Console(file=io.StringIO(), width=80, force_terminal=False, color_system=None)
    relay = HarnessStreamRelay(con, harness="agy")
    for _ in range(3):
        relay.on_event("agent_thought_chunk", {"content": {"type": "text", "text": "SECRET "}})
    relay.on_event("agent_message_chunk", {"content": {"type": "text", "text": "Answer "}})
    relay.on_event("agent_thought_chunk", {"content": {"type": "text", "text": "SECRET"}})   # mid-answer: no mark
    relay.on_event("agent_message_chunk", {"content": {"type": "text", "text": "goes on."}})
    relay.on_event("tool_call", {"title": "read_file a.py", "kind": "read"})
    relay.on_event("agent_thought_chunk", {"content": {"type": "text", "text": "SECRET"}})
    relay.finish()
    out = con.file.getvalue()
    assert out.count("· thinking…") == 2 and "SECRET" not in out
    assert "Answer goes on." in out                                   # one panel, never split by a thought
    assert out.index("Answer goes on.") < out.index("read_file a.py") < out.rindex("· thinking…")
