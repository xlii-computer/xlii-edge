"""Meta Muse over ACP (xlii/muse_acp.py): xlii ships the ACP agent half.

The bridge is driven in-process with a scripted backend — no network,
no Meta key. The one subprocess test proves the real AcpHarnessSession
path spawns ``python -m xlii.muse_acp`` and surfaces the no-key error
by name.
"""

from __future__ import annotations

import io
import json
import sys
from types import SimpleNamespace

from xlii.harness.acp_session import AcpHarnessSession, acp_harness_names, resolve_acp_argv
from xlii.harness.detect import detect_all, harness_meta, list_harness_names
from xlii.muse_acp import MuseAcpAgent


def _msg(content=None, tool_calls=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls))],
        usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0),
    )


def _call(cid, name, arguments):
    return SimpleNamespace(
        id=cid,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


class _ScriptedBackend:
    """First create() asks to read a file; later ones answer from it."""

    label = "meta-muse"
    model = "muse-spark-1.3"

    def create(self, **kw):
        tool_msgs = [m for m in kw["messages"] if m.get("role") == "tool"]
        if tool_msgs:
            return _msg(f"saw: {tool_msgs[-1]['content']}")
        return _msg(None, [_call("c1", "read_file", {"path": "note.txt"})])


def _agent(backend, client_lines=()):
    stdin = io.StringIO("".join(json.dumps(x) + "\n" for x in client_lines))
    stdout = io.StringIO()
    agent = MuseAcpAgent(backend, stdin=stdin, stdout=stdout)
    return agent, stdout


def _sent(stdout):
    return [json.loads(x) for x in stdout.getvalue().splitlines() if x.strip()]


def _open_session(agent, stdout):
    agent._handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    agent._handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
    return _sent(stdout)[1]["result"]["sessionId"]


def test_meta_muse_is_a_builtin_acp_harness():
    """source: owner 2026-10-21 "add it" (Meta Muse through the ACP, after the gig preset)"""
    assert "meta-muse" in list_harness_names()
    assert "meta-muse" in acp_harness_names()
    assert resolve_acp_argv("meta-muse") == [sys.executable, "-m", "xlii.muse_acp"]
    assert harness_meta("meta-muse")["default_model"] == "muse-spark-1.3"
    rows = {n: (ok, hint) for n, ok, hint in detect_all()}
    assert rows["meta-muse"][0] is True  # the bridge is xlii's own module


def test_bridge_turn_reads_a_file_through_the_client():
    """source: owner 2026-10-21 "add it" (Meta Muse through the ACP, after the gig preset)"""
    # The client's fs/read_text_file response is the next stdin line the
    # bridge reads while it awaits that callback during the prompt.
    agent, stdout = _agent(_ScriptedBackend(), [
        {"jsonrpc": "2.0", "id": 9001, "result": {"content": "file body"}},
    ])
    sid = _open_session(agent, stdout)
    agent._handle({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
                   "params": {"sessionId": sid,
                              "prompt": [{"type": "text", "text": "read it"}]}})
    out = _sent(stdout)
    assert "fs/read_text_file" in [m.get("method") for m in out]
    texts = [
        (m.get("params") or {}).get("update", {}).get("content", {}).get("text", "")
        for m in out if m.get("method") == "session/update"
    ]
    assert any("file body" in t for t in texts)
    prompt_result = [m for m in out if m.get("id") == 3][0]
    assert prompt_result["result"]["stopReason"] == "end_turn"


def test_bridge_refuses_a_write_in_ask_mode():
    """source: owner 2026-10-21 "add it" (Meta Muse through the ACP, after the gig preset)"""

    class WriteBackend:
        label = "meta-muse"
        model = "muse-spark-1.3"

        def create(self, **kw):
            if any(m.get("role") == "tool" for m in kw["messages"]):
                return _msg("done")
            return _msg(None, [_call("c9", "write_file", {"path": "x.txt", "content": "y"})])

    agent, stdout = _agent(WriteBackend())
    sid = _open_session(agent, stdout)
    agent._handle({"jsonrpc": "2.0", "id": 4, "method": "session/set_mode",
                   "params": {"sessionId": sid, "modeId": "ask"}})
    agent._handle({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
                   "params": {"sessionId": sid,
                              "prompt": [{"type": "text", "text": "write it"}]}})
    out = _sent(stdout)
    assert all(m.get("method") != "fs/write_text_file" for m in out)
    assert all(m.get("method") != "session/request_permission" for m in out)


def test_bridge_write_asks_permission_then_writes_through_the_client():
    """source: owner 2026-10-21 "add it" (Meta Muse through the ACP, after the gig preset)"""

    class WriteBackend:
        label = "meta-muse"
        model = "muse-spark-1.3"

        def create(self, **kw):
            if any(m.get("role") == "tool" for m in kw["messages"]):
                return _msg("done")
            return _msg(None, [_call("c9", "write_file", {"path": "x.txt", "content": "y"})])

    agent, stdout = _agent(WriteBackend(), [
        {"jsonrpc": "2.0", "id": 9001,
         "result": {"outcome": {"outcome": "selected", "optionId": "allow-1"}}},
        {"jsonrpc": "2.0", "id": 9002, "result": {}},
    ])
    sid = _open_session(agent, stdout)
    agent._handle({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
                   "params": {"sessionId": sid,
                              "prompt": [{"type": "text", "text": "write it"}]}})
    out = _sent(stdout)
    methods = [m.get("method") for m in out]
    assert methods.index("session/request_permission") < methods.index("fs/write_text_file")
    write = [m for m in out if m.get("method") == "fs/write_text_file"][0]
    assert write["params"]["path"] == "x.txt" and write["params"]["content"] == "y"


def test_acp_session_spawns_the_bridge_and_names_the_missing_key(tmp_path, monkeypatch):
    """source: owner 2026-10-21 "add it" (Meta Muse through the ACP, after the gig preset)"""
    monkeypatch.delenv("META_MUSE_API_KEY", raising=False)
    session = AcpHarnessSession("meta-muse", project_root=tmp_path, mode="ask", timeout_s=60.0)
    result = session.run("hello")
    assert result.error is not None
    assert "META_MUSE_API_KEY" in result.error
