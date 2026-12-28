"""anthropic_native streaming (anthropic-parity P0) — real SSE bytes through the
official SDK over an httpx2 MockTransport, so each test pins the wire AND the
adapter: event → OpenAI-shaped chunk, usage → ledger, stop reasons, errors,
thinking replay, and streamed chat + plan turns through the real turn loop.
The one live test is skipped unless a key AND XLII_LIVE_ANTHROPIC=1 are set."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import httpx2
import pytest

from xlii import brain_ledger as BL
from xlii.anthropic_native import AnthropicNativeBackend, sdk_base_url
from xlii.chat_backend import GigError, resolve_home_backend
from xlii.mode_controller import PlanController
from tests.helpers import make_agent

KEY = "sk-ant-test-key-0000"


# --------------------------------------------------------------------------- #
#  SSE fixtures
# --------------------------------------------------------------------------- #

def _sse(events: list[tuple[str, dict]]) -> bytes:
    return "".join(
        f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events
    ).encode("utf-8")


def _start(usage: dict | None = None) -> tuple[str, dict]:
    return ("message_start", {
        "type": "message_start",
        "message": {
            "id": "msg_01", "type": "message", "role": "assistant",
            "model": "claude-opus-5", "content": [], "stop_reason": None,
            "stop_sequence": None,
            "usage": usage or {"input_tokens": 12, "output_tokens": 1},
        },
    })


def _block_start(index: int, block: dict) -> tuple[str, dict]:
    return ("content_block_start",
            {"type": "content_block_start", "index": index, "content_block": block})


def _delta(index: int, delta: dict) -> tuple[str, dict]:
    return ("content_block_delta",
            {"type": "content_block_delta", "index": index, "delta": delta})


def _text(index: int, text: str) -> tuple[str, dict]:
    return _delta(index, {"type": "text_delta", "text": text})


def _json(index: int, partial: str) -> tuple[str, dict]:
    return _delta(index, {"type": "input_json_delta", "partial_json": partial})


def _block_stop(index: int) -> tuple[str, dict]:
    return ("content_block_stop", {"type": "content_block_stop", "index": index})


def _end(stop_reason: str, usage: dict | None = None,
         stop_details: dict | None = None) -> list[tuple[str, dict]]:
    delta: dict = {"stop_reason": stop_reason, "stop_sequence": None}
    if stop_details is not None:
        delta["stop_details"] = stop_details
    return [
        ("message_delta", {"type": "message_delta", "delta": delta,
                           "usage": usage or {"output_tokens": 7}}),
        ("message_stop", {"type": "message_stop"}),
    ]


def _text_reply(*parts: str, usage: dict | None = None,
                start_usage: dict | None = None) -> list[tuple[str, dict]]:
    ev = [_start(start_usage), _block_start(0, {"type": "text", "text": ""}),
          ("ping", {"type": "ping"})]
    ev += [_text(0, p) for p in parts]
    ev += [_block_stop(0)] + _end("end_turn", usage)
    return ev


class _Wire:
    """A MockTransport that answers each POST with the next scripted SSE body
    (or a (status, json) error) and keeps every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        nxt = self.responses.pop(0)
        if isinstance(nxt, tuple):
            status, body = nxt
            return httpx2.Response(status, json=body)
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=_sse(nxt)
        )

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)


def _backend(wire: _Wire, **kw) -> AnthropicNativeBackend:
    return AnthropicNativeBackend(
        label="claude", model="claude-opus-5", api_key=KEY,
        base_url="https://api.anthropic.com/v1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(wire)), **kw,
    )


def _stream(backend, messages=None, **kw):
    return list(backend.create(
        model=kw.pop("model", "claude-opus-5"),
        messages=messages or [{"role": "system", "content": "SYS"},
                              {"role": "user", "content": "hi"}],
        stream=True, stream_options={"include_usage": True},
        extra_headers={"x-grok-conv-id": "drop-me"}, temperature=0.3, **kw,
    ))


def _texts(chunks) -> list[str]:
    return [c.choices[0].delta.content for c in chunks
            if c.choices and c.choices[0].delta.content]


def _calls(chunks) -> dict[int, dict]:
    """Fold tool-call deltas exactly the way Agent._stream_orchestrator_iteration does."""
    buf: dict[int, dict] = {}
    for c in chunks:
        if not c.choices:
            continue
        for tcd in c.choices[0].delta.tool_calls or []:
            b = buf.setdefault(tcd.index, {"id": "", "name": "", "arguments": ""})
            if tcd.id:
                b["id"] = tcd.id
            if tcd.function.name:
                b["name"] += tcd.function.name
            if tcd.function.arguments:
                b["arguments"] += tcd.function.arguments
    return buf


def _usage(chunks):
    found = [c.usage for c in chunks if getattr(c, "usage", None) is not None]
    assert len(found) == 1
    return found[0]


def _finish(chunks) -> list[str]:
    return [c.choices[0].finish_reason for c in chunks
            if c.choices and c.choices[0].finish_reason]


# --------------------------------------------------------------------------- #
#  The SSE parse
# --------------------------------------------------------------------------- #

def test_text_deltas_become_content_chunks_in_order():
    """source: spec proposals/anthropic-parity.md P0"""
    wire = _Wire(_text_reply("Hel", "lo, ", "world"))
    chunks = _stream(_backend(wire))
    assert _texts(chunks) == ["Hel", "lo, ", "world"]
    assert _finish(chunks) == ["stop"]
    # the request: native endpoint, SDK streaming, key header, home-plane
    # plumbing stripped, the caller's temperature dropped
    req = wire.requests[0]
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == KEY
    assert "x-grok-conv-id" not in req.headers
    body = wire.body()
    assert body["stream"] is True and "temperature" not in body
    assert "stream_options" not in body and body["max_tokens"] == 32000


def test_tool_arguments_split_across_input_json_deltas_reassemble():
    """source: spec proposals/anthropic-parity.md P0"""
    ev = [_start(), _block_start(0, {"type": "text", "text": ""}), _text(0, "Looking."),
          _block_stop(0),
          _block_start(1, {"type": "tool_use", "id": "toolu_A", "name": "grep", "input": {}}),
          _json(1, ""), _json(1, '{"pat'), _json(1, 'tern": "def '), _json(1, 'main"}'),
          _block_stop(1)] + _end("tool_use")
    chunks = _stream(_backend(_Wire(ev)))
    calls = _calls(chunks)
    assert list(calls) == [0]                       # tool index, not content-block index
    assert calls[0]["id"] == "toolu_A" and calls[0]["name"] == "grep"
    assert json.loads(calls[0]["arguments"]) == {"pattern": "def main"}
    assert _texts(chunks) == ["Looking."]
    assert _finish(chunks) == ["tool_calls"]


def test_two_parallel_tool_calls_keep_their_ids_and_indexes():
    """source: spec proposals/anthropic-parity.md P0"""
    ev = [_start(),
          _block_start(0, {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}}),
          _json(0, '{"path": '), _json(0, '"a.py"}'), _block_stop(0),
          _block_start(1, {"type": "tool_use", "id": "toolu_2", "name": "list_dir", "input": {}}),
          _block_stop(1)] + _end("tool_use")
    calls = _calls(_stream(_backend(_Wire(ev))))
    assert calls[0] == {"id": "toolu_1", "name": "read_file", "arguments": '{"path": "a.py"}'}
    # a tool with no arguments streams no fragments; the loop still gets valid JSON
    assert calls[1] == {"id": "toolu_2", "name": "list_dir", "arguments": "{}"}


def test_usage_from_message_start_and_final_delta_maps_cache_fields():
    """source: spec proposals/anthropic-parity.md P0
    Anthropic's input_tokens is the uncached remainder (shared/prompt-caching.md),
    so the OpenAI prompt total adds cache reads and writes back; cached = reads."""
    ev = _text_reply(
        "ok",
        start_usage={"input_tokens": 40, "output_tokens": 1,
                     "cache_read_input_tokens": 1500,
                     "cache_creation_input_tokens": 300},
        usage={"output_tokens": 25},
    )
    u = _usage(_stream(_backend(_Wire(ev))))
    assert u.prompt_tokens == 40 + 1500 + 300
    assert u.completion_tokens == 25                 # the final message_delta count
    assert u.prompt_tokens_details.cached_tokens == 1500
    assert (u.input_tokens, u.cache_read_input_tokens, u.cache_creation_input_tokens) == (
        40, 1500, 300)


def test_final_delta_usage_overrides_message_start_counts():
    """source: property message_delta usage is cumulative, so its counts win over message_start's"""
    ev = _text_reply(
        "ok",
        start_usage={"input_tokens": 40, "output_tokens": 1, "cache_read_input_tokens": 0},
        usage={"output_tokens": 9, "input_tokens": 41, "cache_read_input_tokens": 700},
    )
    u = _usage(_stream(_backend(_Wire(ev))))
    assert u.prompt_tokens == 741 and u.prompt_tokens_details.cached_tokens == 700
    assert u.completion_tokens == 9


def test_error_event_mid_stream_raises_gig_error_with_the_api_message():
    """source: spec proposals/anthropic-parity.md P0"""
    ev = [_start(), _block_start(0, {"type": "text", "text": ""}), _text(0, "partial "),
          ("error", {"type": "error",
                     "error": {"type": "overloaded_error", "message": "Overloaded"}})]
    seen: list = []
    with pytest.raises(GigError) as exc:
        for chunk in _backend(_Wire(ev)).create(
            messages=[{"role": "user", "content": "hi"}], stream=True,
        ):
            seen.append(chunk)
    assert _texts(seen) == ["partial "]              # what arrived was delivered
    msg = str(exc.value)
    assert "error event mid-stream" in msg
    assert "overloaded_error: Overloaded" in msg and "claude/claude-opus-5" in msg


def test_refusal_stop_reason_raises_with_category_never_swallowed():
    """source: spec proposals/anthropic-parity.md P0"""
    ev = [_start(), _block_start(0, {"type": "text", "text": ""}), _text(0, "I can"),
          _block_stop(0)] + _end(
        "refusal", stop_details={"type": "refusal", "category": "cyber",
                                 "explanation": "declined by policy"})
    with pytest.raises(GigError) as exc:
        _stream(_backend(_Wire(ev)))
    msg = str(exc.value)
    assert "refused" in msg and "stop_reason refusal" in msg
    assert "category cyber" in msg and "declined by policy" in msg


def test_max_tokens_on_text_keeps_the_text_and_says_so():
    """source: invariant a reply cut off by max_tokens is never silently truncated"""
    ev = [_start(), _block_start(0, {"type": "text", "text": ""}), _text(0, "long answ"),
          _block_stop(0)] + _end("max_tokens")
    chunks = _stream(_backend(_Wire(ev)), max_tokens=64)
    # the reply keeps its text; the note rides the finish chunk for the
    # owner, never the text the model reads back (P2b-2 review)
    assert "".join(_texts(chunks)) == "long answ"
    done = [c.choices[0] for c in chunks if c.choices and c.choices[0].finish_reason]
    assert done[0].finish_reason == "length"
    assert done[0].cut_off == "(cut off: max_tokens 64 reached)"
    assert _finish(chunks) == ["length"]


def test_max_tokens_inside_a_tool_call_refuses_to_run_it():
    """source: spec skill claude-api python/streaming.md (a truncated tool input parses as a valid partial object; don't run it)"""
    ev = [_start(),
          _block_start(0, {"type": "tool_use", "id": "toolu_T", "name": "write_file", "input": {}}),
          _json(0, '{"path": "a.py", "content": "pri'), _block_stop(0)] + _end("max_tokens")
    with pytest.raises(GigError, match="cut a tool call short"):
        _stream(_backend(_Wire(ev)))


def test_stream_that_ends_without_message_stop_raises():
    """source: invariant a stream cut before message_stop is an error, not a short reply"""
    ev = [_start(), _block_start(0, {"type": "text", "text": ""}), _text(0, "half")]
    with pytest.raises(GigError, match="before message_stop"):
        _stream(_backend(_Wire(ev)))


def test_http_errors_map_to_dry_gig_errors_without_the_key():
    """source: spec proposals/anthropic-parity.md P0"""
    wire = _Wire((401, {"type": "error", "error": {"type": "authentication_error",
                                                    "message": "invalid x-api-key"}}))
    with pytest.raises(GigError) as exc:
        _backend(wire).create(messages=[{"role": "user", "content": "hi"}], stream=True)
    msg = str(exc.value)
    assert "the key was refused (401)" in msg and "invalid x-api-key" in msg
    assert KEY not in msg
    assert len(wire.requests) == 1                   # 401 is not retried

    wire = _Wire((400, {"type": "error", "error": {"type": "invalid_request_error",
                                                   "message": "max_tokens: too large"}}))
    with pytest.raises(GigError, match=r"request refused \(400\) — invalid_request_error: max_tokens"):
        _backend(wire).create(messages=[{"role": "user", "content": "hi"}])


def test_config_base_url_with_v1_reaches_the_messages_endpoint():
    """source: invariant the configured /v1 base URL and the SDK's /v1/messages path never double up"""
    assert sdk_base_url("https://api.anthropic.com/v1") == "https://api.anthropic.com"
    assert sdk_base_url("https://api.anthropic.com/v1/") == "https://api.anthropic.com"
    assert sdk_base_url("https://proxy.example/anthropic") == "https://proxy.example/anthropic"


# --------------------------------------------------------------------------- #
#  Thinking replay inside a tool round
# --------------------------------------------------------------------------- #

def _thinking_tool_reply(tool_id: str) -> list[tuple[str, dict]]:
    return [_start(),
            _block_start(0, {"type": "thinking", "thinking": "", "signature": ""}),
            _delta(0, {"type": "signature_delta", "signature": "SIG-" + tool_id}),
            _block_stop(0),
            _block_start(1, {"type": "text", "text": ""}), _text(1, "Reading."), _block_stop(1),
            _block_start(2, {"type": "tool_use", "id": tool_id, "name": "read_file", "input": {}}),
            _json(2, '{"path": "a.py"}'), _block_stop(2)] + _end("tool_use")


def test_thinking_blocks_ride_back_for_the_tool_round_in_flight_only():
    """source: spec skill claude-api shared/model-migration.md (pass thinking blocks back unchanged; a tool_use awaiting its result goes back with its thinking intact)

    On a model without the mid-conversation channel (Sonnet 5); a model with
    it replays every kept round (P2b-2, tests/test_anthropic_effort.py)."""
    wire = _Wire(_thinking_tool_reply("toolu_9"), _text_reply("done"), _text_reply("again"))
    b = _backend(wire)
    b.model = "claude-sonnet-5"
    history = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "read a.py"}]
    chunks = _stream(b, messages=list(history), model="claude-sonnet-5")
    calls = _calls(chunks)
    # the loop's OpenAI-shaped history, as Agent builds it
    history += [
        {"role": "assistant", "content": "Reading.", "tool_calls": [
            {"id": "toolu_9", "type": "function",
             "function": {"name": "read_file", "arguments": calls[0]["arguments"]}}]},
        {"role": "tool", "tool_call_id": "toolu_9", "content": "print(1)"},
    ]
    _stream(b, messages=list(history), model="claude-sonnet-5")
    sent = wire.body(1)["messages"][1]
    assert sent["role"] == "assistant"
    assert sent["content"] == [
        {"type": "thinking", "thinking": "", "signature": "SIG-toolu_9"},
        {"type": "text", "text": "Reading."},
        {"type": "tool_use", "id": "toolu_9", "name": "read_file", "input": {"path": "a.py"}},
    ]
    # next turn: a new user message closes that round; the old turn goes back plain
    history += [{"role": "assistant", "content": "done"},
                {"role": "user", "content": "again"}]
    _stream(b, messages=list(history), model="claude-sonnet-5")
    old = wire.body(2)["messages"][1]
    assert [blk["type"] for blk in old["content"]] == ["text", "tool_use"]


def _open_round_history(extra_user: str) -> list[dict]:
    return [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "read a.py"},
        {"role": "assistant", "content": "Reading.", "tool_calls": [
            {"id": "toolu_X", "type": "function",
             "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}]},
        {"role": "tool", "tool_call_id": "toolu_X", "content": "print(1)"},
        {"role": "user", "content": extra_user},
    ]


def test_btw_note_after_tool_results_keeps_the_open_round_thinking():
    """source: spec proposals/anthropic-parity.md P0 + skill claude-api shared/model-migration.md (a tool_use awaiting its result goes back with its thinking intact)"""
    wire = _Wire(_thinking_tool_reply("toolu_X"), _text_reply("ok"))
    b = _backend(wire)
    _stream(b, messages=_open_round_history("")[:2])
    _stream(b, messages=_open_round_history(
        "[steering — the user interjected mid-turn via /btw]\n- also check b"))
    sent = wire.body(1)["messages"]
    assert sent[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "SIG-toolu_X"}
    assert sent[2]["content"][0]["type"] == "tool_result"
    assert "interjected" in sent[3]["content"][0]["text"]


def test_a_round_the_model_closed_is_not_replayed():
    """source: spec proposals/anthropic-parity.md P0 + skill claude-api shared/model-migration.md (a tool_use awaiting its result goes back with its thinking intact)

    On a model without the mid-conversation channel (Sonnet 5); with it, a
    closed round whose prefix is unchanged is replayed (P2b-2)."""
    wire = _Wire(_thinking_tool_reply("toolu_X"), _text_reply("again"))
    b = _backend(wire)
    b.model = "claude-sonnet-5"
    _stream(b, messages=_open_round_history("")[:2], model="claude-sonnet-5")
    history = _open_round_history("")[:4] + [
        {"role": "assistant", "content": "a.py prints 1."},
        {"role": "user", "content": "thanks"},
    ]
    _stream(b, messages=history, model="claude-sonnet-5")
    closed = wire.body(1)["messages"][1]
    assert [blk["type"] for blk in closed["content"]] == ["text", "tool_use"]


def _open_round_turn(tmp_path, monkeypatch, **cfg_kw):
    from tests.helpers import make_cfg

    (tmp_path / "a.py").write_text("print(1)\n")
    wire = _Wire(_thinking_tool_reply("toolu_O"), _text_reply("answer"), _text_reply("next"))
    agent, _out, _tape = _turn_agent(tmp_path, monkeypatch)
    if cfg_kw:
        agent.cfg = make_cfg(**cfg_kw)
    agent.chat_backend = _backend(wire)
    return agent, wire


def _assert_open_round_replayed(body: dict) -> None:
    msgs = body["messages"]
    tool_turns = [m for m in msgs if m["role"] == "assistant"
                  and any(blk["type"] == "tool_use" for blk in m["content"])]
    assert len(tool_turns) == 1
    assert tool_turns[0]["content"][0] == {
        "type": "thinking", "thinking": "", "signature": "SIG-toolu_O"}


def test_a_btw_note_mid_turn_keeps_the_open_round_thinking(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 + skill claude-api shared/model-migration.md (a tool_use awaiting its result goes back with its thinking intact)"""
    agent, wire = _open_round_turn(tmp_path, monkeypatch)
    agent.session.btw_inbox = []
    serve = wire.__call__

    def handler(request):                 # the user types /btw while the model streams
        if not wire.requests:
            agent.session.btw_inbox.append("also check b.py")
        return serve(request)

    agent.chat_backend.http_client = httpx2.Client(transport=httpx2.MockTransport(handler))
    agent.run_turn("read a.py")
    body = wire.body(1)
    assert "interjected" in body["messages"][-1]["content"][-1]["text"]
    _assert_open_round_replayed(body)


def test_a_cancel_at_the_tool_boundary_then_a_new_turn_keeps_the_open_round(
        tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 + skill claude-api shared/model-migration.md (a tool_use awaiting its result goes back with its thinking intact)"""
    agent, wire = _open_round_turn(tmp_path, monkeypatch)
    text, _d, _s = agent.run_turn("read a.py", cancelled=lambda: len(wire.requests) >= 1)
    assert "cancelled" in text
    assert agent.history[-1]["role"] == "tool"            # the round stays open
    agent.run_turn("go on")
    _assert_open_round_replayed(wire.body(1))


def test_the_iteration_cap_then_a_new_turn_keeps_the_open_round(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 + skill claude-api shared/model-migration.md (a tool_use awaiting its result goes back with its thinking intact)"""
    agent, wire = _open_round_turn(
        tmp_path, monkeypatch, max_tool_iterations=1, max_chat_tool_iterations=1)
    text, _d, _s = agent.run_turn("read a.py")
    assert "stopped: hit" in text
    assert agent.history[-1]["role"] == "tool"
    agent.run_turn("go on")
    _assert_open_round_replayed(wire.body(1))


# --------------------------------------------------------------------------- #
#  Nothing dropped: unknown blocks, SDK refusals, image parts
# --------------------------------------------------------------------------- #

def test_an_unknown_response_block_is_refused_by_name():
    """source: spec proposals/anthropic-parity.md (on Anthropic a feature the adapter cannot map is refused by name, never dropped)"""
    ev = [_start(),
          _block_start(0, {"type": "server_tool_use", "id": "srvtoolu_1",
                           "name": "web_search", "input": {}}),
          _json(0, '{"query": "x"}'), _block_stop(0),
          _block_start(1, {"type": "text", "text": ""}), _text(1, "answer"),
          _block_stop(1)] + _end("end_turn")
    with pytest.raises(GigError, match="'server_tool_use' content block"):
        _stream(_backend(_Wire(ev)))
    message = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5",
               "stop_reason": "end_turn", "stop_sequence": None,
               "usage": {"input_tokens": 1, "output_tokens": 1},
               "content": [{"type": "web_search_tool_result", "tool_use_id": "srvtoolu_1",
                            "content": []}]}
    with pytest.raises(GigError, match="'web_search_tool_result' content block"):
        _backend(_Wire((200, message))).create(messages=[{"role": "user", "content": "hi"}])


def test_sdk_value_errors_name_their_own_cause():
    """source: invariant only unparseable tool JSON is labelled unreadable tool arguments"""
    with pytest.raises(GigError) as exc:
        _backend(_Wire()).create(messages=[{"role": "user", "content": "hi"}], max_tokens=64000)
    msg = str(exc.value)
    assert "the SDK refused the call — Streaming is required" in msg
    assert "tool arguments" not in msg

    ev = [_start(),
          _block_start(0, {"type": "tool_use", "id": "toolu_J", "name": "grep", "input": {}}),
          _json(0, '}}{{'), _block_stop(0)] + _end("tool_use")
    with pytest.raises(GigError, match="unreadable tool arguments"):
        _stream(_backend(_Wire(ev)))


def test_image_parts_become_image_blocks_and_unsupported_parts_raise():
    """source: spec skill claude-api python/README.md (Vision: base64 and url image sources)"""
    from xlii.anthropic_native import openai_messages_to_anthropic

    _sys, out = openai_messages_to_anthropic([{"role": "user", "content": [
        {"type": "text", "text": "what are these"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo=",
                                            "detail": "high"}},
        {"type": "image_url", "image_url": {"url": "https://example.com/cat.jpg"}},
    ]}], cache_marks=True)
    blocks = out[0]["content"]
    assert blocks[1] == {"type": "image", "source": {
        "type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
    assert blocks[2] == {"type": "image", "source": {
        "type": "url", "url": "https://example.com/cat.jpg"},
        "cache_control": {"type": "ephemeral"}}
    for part in ({"type": "input_audio", "input_audio": {"data": "x", "format": "wav"}},
                 {"type": "image_url", "image_url": {"url": "file:///tmp/a.png"}},
                 {"type": "image_url", "image_url": {"url": "data:text/plain,hi"}}):
        with pytest.raises(GigError, match="not sent"):
            openai_messages_to_anthropic([{"role": "user", "content": [part]}])


def test_an_image_on_an_anthropic_home_turn_reaches_the_request(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 (no silent fail on Anthropic: an attached image is sent, not stripped by the xAI-model vision gate)"""
    import base64

    png = tmp_path / "shot.png"
    png.write_bytes(base64.b64decode("iVBORw0KGgo="))
    wire = _Wire(_text_reply("a screenshot"))
    agent, out, _tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = _backend(wire)            # the role model, orch-model, is not vision
    agent.run_turn("what is this", attachments=[png])
    assert "can't see images" not in out.getvalue()
    parts = wire.body()["messages"][-1]["content"]
    images = [blk for blk in parts if blk["type"] == "image"]
    assert images and images[0]["source"]["type"] == "base64"
    assert images[0]["source"]["media_type"] == "image/png"


def test_the_journal_summary_on_an_anthropic_home_names_the_anthropic_model(monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 (the home brain answers with its own model, never the xAI role id)"""
    import xlii.chat_backend as CB
    from xlii.journal import _journal_complete

    monkeypatch.setenv("ANTHROPIC_JOURNAL_KEY", KEY)
    cfg = SimpleNamespace(
        home={"provider": "claude"},
        gigwork={"providers": {"claude": {
            "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
            "api_key_env": "ANTHROPIC_JOURNAL_KEY", "model": "claude-opus-5"}}},
    )
    reply = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5",
             "stop_reason": "end_turn", "stop_sequence": None,
             "content": [{"type": "text", "text": "focus: the adapter"}],
             "usage": {"input_tokens": 9, "output_tokens": 4}}
    wire = _Wire((200, reply))
    real = CB.resolve_home_backend

    def resolve(cfg, **kw):
        backend = real(cfg, **kw)
        backend.http_client = httpx2.Client(transport=httpx2.MockTransport(wire))
        return backend

    monkeypatch.setattr(CB, "resolve_home_backend", resolve)
    text = _journal_complete(cfg, None, "grok-4-1-fast-non-reasoning",
                             [{"role": "user", "content": "summarize"}])
    assert text == "focus: the adapter"
    assert wire.body()["model"] == "claude-opus-5"


# --------------------------------------------------------------------------- #
#  Non-streaming create through the SDK
# --------------------------------------------------------------------------- #

def test_non_streaming_create_maps_the_message_and_refuses_a_refusal():
    """source: spec proposals/anthropic-parity.md P0"""
    message = {
        "id": "msg_2", "type": "message", "role": "assistant", "model": "claude-opus-5",
        "content": [{"type": "text", "text": "fine"}], "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 2, "cache_read_input_tokens": 50},
    }
    refused = {**message, "content": [], "stop_reason": "refusal",
               "stop_details": {"type": "refusal", "category": "bio", "explanation": None}}
    wire = _Wire((200, message), (200, refused))
    b = _backend(wire)
    resp = b.create(messages=[{"role": "user", "content": "hi"}])
    assert resp.choices[0].message.content == "fine"
    assert resp.choices[0].finish_reason == "stop"
    assert resp.usage.prompt_tokens == 55 and resp.usage.prompt_tokens_details.cached_tokens == 50
    assert wire.body(0)["max_tokens"] == 16000 and "stream" not in wire.body(0)
    with pytest.raises(GigError, match="category bio"):
        b.create(messages=[{"role": "user", "content": "hi"}])


# --------------------------------------------------------------------------- #
#  Turn level: the home brain and a hired planner stream through the real loop
# --------------------------------------------------------------------------- #

def _turn_agent(tmp_path, monkeypatch):
    from io import StringIO

    from rich.console import Console

    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    agent = make_agent(tmp_path)
    out = StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None)
    tape: list[str] = []
    console.on_content_chunk = tape.append           # the Conversation live row hook
    agent.console = console
    return agent, out, tape


def _ledger_lines(tmp_path) -> list[dict]:
    lines: list[dict] = []
    for f in sorted((tmp_path / "ledger").glob("*.jsonl")):
        lines += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
    return lines


def test_home_anthropic_native_resolves_and_streams_a_chat_turn(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 (Gate: a streamed chat turn shows chunks on the tape and the REPL)"""
    monkeypatch.setenv("ANTHROPIC_HOME_TEST_KEY", KEY)
    cfg = SimpleNamespace(
        home={"provider": "claude"},
        gigwork={"providers": {"claude": {
            "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
            "api_key_env": "ANTHROPIC_HOME_TEST_KEY", "model": "claude-opus-5"}}},
    )
    backend = resolve_home_backend(cfg)
    assert isinstance(backend, AnthropicNativeBackend)
    wire = _Wire(_text_reply("Streamed ", "hello."))
    backend.http_client = httpx2.Client(transport=httpx2.MockTransport(wire))

    agent, out, tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = backend
    text, _dirty, stats = agent.run_turn("say hello")
    assert tape == ["Streamed ", "hello."]           # the tape saw each chunk
    assert "Streamed hello." in out.getvalue()       # the REPL rendered the stream
    assert text == ""                                # streamed: not printed twice
    assert agent.history[-1] == {"role": "assistant", "content": "Streamed hello."}
    assert stats.orch.model == "claude-opus-5"
    body = wire.body()
    assert body["model"] == "claude-opus-5" and body["stream"] is True
    assert body["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert body["tools"][-1]["cache_control"] == {"type": "ephemeral"}


def test_plan_turn_on_a_hired_anthropic_planner_streams_through_a_tool_round(
        tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 (Gate: a streamed plan turn shows chunks on the tape and the REPL)"""
    (tmp_path / "a.py").write_text("print(1)\n")
    wire = _Wire(_thinking_tool_reply("toolu_P"), _text_reply("Plan: ", "edit a.py."))
    agent, out, tape = _turn_agent(tmp_path, monkeypatch)
    agent.set_mode(PlanController(chat_backend=_backend(wire)))
    agent.run_turn("plan a change to a.py")
    assert tape == ["Reading.", "Plan: ", "edit a.py."]
    assert "Plan: edit a.py." in out.getvalue()
    assert len(wire.requests) == 2
    second = wire.body(1)["messages"]
    # P2b-1: claude-opus-5 carries plan mode's tail as a system message after
    # the human turn; the tool round follows it.
    assert [m["role"] for m in second] == ["user", "system", "assistant", "user"]
    assert second[2]["content"][0]["type"] == "thinking"      # the round's thinking rode back
    assert second[3]["content"][0]["type"] == "tool_result"
    assert "print(1)" in second[3]["content"][0]["content"]


def test_second_turn_cache_read_lands_in_the_ledger_cached_column(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P0 (Gate: the ledger line carries cached above zero on the second turn of a sitting)"""
    wire = _Wire(
        _text_reply("one", start_usage={"input_tokens": 30, "output_tokens": 1,
                                        "cache_creation_input_tokens": 2000,
                                        "cache_read_input_tokens": 0}),
        _text_reply("two", start_usage={"input_tokens": 35, "output_tokens": 1,
                                        "cache_creation_input_tokens": 40,
                                        "cache_read_input_tokens": 2000}),
    )
    agent, _out, _tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = _backend(wire)
    agent.run_turn("first")
    agent.run_turn("second")
    lines = [ln for ln in _ledger_lines(tmp_path) if ln["role"] == "orch"]
    assert len(lines) == 2
    assert lines[0]["cached"] == 0 and lines[0]["in"] == 2030
    assert lines[1]["cached"] == 2000 and lines[1]["in"] == 2075
    assert lines[1]["model"] == "claude-opus-5"


# --------------------------------------------------------------------------- #
#  Live (keyed, opt-in, never in CI)
# --------------------------------------------------------------------------- #

_LIVE = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get(
    "XLII_LIVE_ANTHROPIC", "").strip() == "1"


@pytest.mark.skipif(not _LIVE, reason="set ANTHROPIC_API_KEY and XLII_LIVE_ANTHROPIC=1 for one live stream")
def test_live_stream_one_short_reply():
    """source: live api.anthropic.com claude-opus-5 one short streamed reply (opt-in; owner approves spend)"""
    b = AnthropicNativeBackend(
        label="live", model="claude-opus-5", api_key=os.environ["ANTHROPIC_API_KEY"],
        base_url="https://api.anthropic.com/v1",
    )
    chunks = list(b.create(
        messages=[{"role": "user", "content": "Reply with the single word: ok"}],
        stream=True, max_tokens=256,
    ))
    assert _texts(chunks)
    u = _usage(chunks)
    assert u.prompt_tokens > 0 and u.completion_tokens > 0

