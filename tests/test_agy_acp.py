"""Google Antigravity CLI (agy) over ACP (xlii/agy_acp.py & xlii/harness/agy.py).

Offline/no-network unit tests driving AgyAcpAgent with a scripted fake agy
stream-json process, plus subprocess integration via AcpHarnessSession and
headless run_ask.
"""

from __future__ import annotations

import io
import json
import sys
from types import SimpleNamespace

import pytest

from xlii.acp_client import AcpError
from xlii.agy_acp import AgyAcpAgent, build_agy_stream_argv
from xlii.harness import agy as agy_mod
from xlii.harness.acp_session import AcpHarnessSession, acp_harness_names, resolve_acp_argv
from xlii.harness.brief import HarnessBrief
from xlii.harness.detect import detect_all, harness_meta, harness_model_selectable, list_harness_names, resolve_harness
from xlii.harness.mcp_context import ensure_deep_context

# The CLI bridge runs only off a personal Google login (speak-easy #18).
pytestmark = pytest.mark.usefixtures("agy_cli_login")


class _FakeAgyProc:
    """Fake ``agy --input-format stream-json --output-format stream-json`` process."""

    def __init__(self, argv: list[str], turns: list[list[dict]], *, cid: str = "conv-123"):
        self.argv = list(argv)
        self._turns = list(turns)
        self.cid = cid
        self.written: list[dict] = []
        self._stdout_lines: list[str] = [
            json.dumps({"event": "init", "conversation_id": cid, "init": {"permission_mode": "default"}}) + "\n"
        ]
        self._closed = False
        self.stdin = self
        self.stdout = self
        self.stderr = io.StringIO("")

    def write(self, data: str) -> int:
        for line in data.splitlines():
            if line.strip():
                self.written.append(json.loads(line))
        turn_events = self._turns.pop(0) if self._turns else [
            {"event": "result", "result": {"conversation_id": self.cid, "status": "SUCCESS", "response": "ok"}}
        ]
        for ev in turn_events:
            self._stdout_lines.append(json.dumps(ev) + "\n")
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self._closed = True

    def readline(self) -> str:
        if self._stdout_lines:
            return self._stdout_lines.pop(0)
        return ""

    def poll(self) -> int | None:
        return 0 if self._closed else None

    def terminate(self) -> None:
        self._closed = True

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return 0

    def kill(self) -> None:
        self._closed = True


def _sent(stdout: io.StringIO) -> list[dict]:
    return [json.loads(x) for x in stdout.getvalue().splitlines() if x.strip()]


def test_agy_is_a_builtin_acp_harness(monkeypatch):
    """source: owner 2026-10-21 "can you make this agy work as an acp, the same way cursor, claude, and grok do, in this program" """
    assert "agy" in list_harness_names()
    assert "agy" in acp_harness_names()
    assert harness_meta("agy")["default_model"] == "gemini-4-neon-xhigh"
    assert harness_model_selectable("agy") is True
    assert resolve_harness("agy") is agy_mod

    monkeypatch.setattr(
        "xlii.harness.acp_session.resolve_binary",
        lambda spec: "/usr/local/bin/agy" if spec.name == "agy" else None,
    )
    assert resolve_acp_argv("agy") == [
        sys.executable,
        "-m",
        "xlii.agy_acp",
        "--cli",
        "/usr/local/bin/agy",
    ]


def test_resolve_acp_argv_agy_missing_raises(monkeypatch):
    """source: invariant resolve_acp_argv raises AcpError when agy binary is not on PATH"""
    monkeypatch.setattr("xlii.harness.acp_session.resolve_binary", lambda spec: None)
    with pytest.raises(AcpError, match="agy CLI not found"):
        resolve_acp_argv("agy")


def test_build_agy_stream_argv_never_passes_short_p():
    """source: live agy 1.4.4 2026-10-21 (-p consumes the next flag token in stream-json mode)"""
    argv_plan = build_agy_stream_argv(
        "/bin/agy",
        agy_mode="plan",
        model="gemini-4-argon-high",
        conversation_id="c-1",
    )
    assert "-p" not in argv_plan
    assert "--print" not in argv_plan
    assert argv_plan == [
        "/bin/agy",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--mode",
        "plan",
        "--model",
        "gemini-4-argon-high",
        "--conversation",
        "c-1",
    ]

    argv_auto = build_agy_stream_argv(
        "/bin/agy",
        agy_mode="auto",
        model="claude-sonnet-5-5-high",
    )
    assert "--dangerously-skip-permissions" in argv_auto
    assert argv_auto[argv_auto.index("--mode") + 1] == "auto"


def test_bridge_streams_text_and_tracks_written_files():
    """source: owner 2026-10-21 "can you make this agy work as an acp, the same way cursor, claude, and grok do, in this program" """
    spawned: list[_FakeAgyProc] = []
    turn_events = [
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-123",
                "step_index": 1,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "write_file",
                "tool_info": {"name": "write_file", "parameters": {"Path": "src/demo.py"}},
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-123",
                "step_index": 1,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "write_file",
                "tool_info": {"name": "write_file", "parameters": {"Path": "src/demo.py"}},
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-123",
                "step_index": 2,
                "state": "DONE",
                "step_type": "agent_response",
                "text_delta": "Updated src/demo.py.",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conv-123",
                "status": "SUCCESS",
                "response": "Updated src/demo.py.",
            },
        },
    ]

    def fake_popen(argv, **kw):
        del kw
        proc = _FakeAgyProc(argv, [turn_events])
        spawned.append(proc)
        return proc

    stdin = io.StringIO(
        json.dumps({
            "jsonrpc": "2.0",
            "id": 9001,
            "result": {"outcome": {"outcome": "selected", "optionId": "allow-1"}},
        }) + "\n"
    )
    stdout = io.StringIO()
    agent = AgyAcpAgent(cli_path="/fake/agy", stdin=stdin, stdout=stdout, popen=fake_popen)
    agent._handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    agent._handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
    sid = _sent(stdout)[1]["result"]["sessionId"]

    agent._handle({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "session/prompt",
        "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "write demo"}]},
    })

    out = _sent(stdout)
    assert any(m.get("method") == "session/request_permission" for m in out)
    assert len(spawned) == 1
    assert "--dangerously-skip-permissions" in spawned[0].argv
    assert spawned[0].written == [{"event": "user", "message": {"content": "write demo"}}]

    updates = [m["params"]["update"] for m in out if m.get("method") == "session/update"]
    kinds = [u["sessionUpdate"] for u in updates]
    assert "tool_call" in kinds
    assert "tool_call_update" in kinds
    assert "agent_message_chunk" in kinds
    tc_done = [u for u in updates if u["sessionUpdate"] == "tool_call_update"][0]
    assert tc_done["content"] == [{"path": "src/demo.py"}]
    prompt_res = [m for m in out if m.get("id") == 3][0]
    assert prompt_res["result"]["stopReason"] == "end_turn"


def test_bridge_downgrades_to_plan_when_permission_rejected():
    """source: invariant permission reject downgrades agy agent turn to read-only plan mode"""
    spawned: list[_FakeAgyProc] = []

    def fake_popen(argv, **kw):
        del kw
        proc = _FakeAgyProc(argv, [[{
            "event": "result",
            "result": {"conversation_id": "conv-123", "status": "SUCCESS", "response": "planned only"},
        }]])
        spawned.append(proc)
        return proc

    stdin = io.StringIO(
        json.dumps({
            "jsonrpc": "2.0",
            "id": 9001,
            "result": {"outcome": {"outcome": "selected", "optionId": "reject-1"}},
        }) + "\n"
    )
    stdout = io.StringIO()
    agent = AgyAcpAgent(cli_path="/fake/agy", stdin=stdin, stdout=stdout, popen=fake_popen)
    agent._handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    agent._handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
    sid = _sent(stdout)[1]["result"]["sessionId"]

    agent._handle({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "session/prompt",
        "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "try edit"}]},
    })

    assert len(spawned) == 1
    assert "--dangerously-skip-permissions" not in spawned[0].argv
    assert spawned[0].argv[spawned[0].argv.index("--mode") + 1] == "plan"


def test_bridge_reuses_process_and_resumes_conversation_on_model_switch():
    """source: property multi-turn session reuses live agy process and passes --conversation on model switch"""
    spawned: list[_FakeAgyProc] = []

    def fake_popen(argv, **kw):
        del kw
        proc = _FakeAgyProc(
            argv,
            [
                [{"event": "result", "result": {"conversation_id": "conv-999", "status": "SUCCESS", "response": "turn1"}}],
                [{"event": "result", "result": {"conversation_id": "conv-999", "status": "SUCCESS", "response": "turn2"}}],
            ],
            cid="conv-999",
        )
        spawned.append(proc)
        return proc

    stdout = io.StringIO()
    agent = AgyAcpAgent(cli_path="/fake/agy", stdin=io.StringIO(), stdout=stdout, popen=fake_popen)
    agent._handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    agent._handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
    sid = _sent(stdout)[1]["result"]["sessionId"]
    agent._handle({"jsonrpc": "2.0", "id": 3, "method": "session/set_mode", "params": {"sessionId": sid, "modeId": "plan"}})

    # Two turns with the same mode/model reuse the single process.
    agent._handle({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "session/prompt",
        "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "first"}]},
    })
    agent._handle({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "session/prompt",
        "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "second"}]},
    })
    assert len(spawned) == 1
    assert len(spawned[0].written) == 2

    # Switching model respawns agy with --conversation conv-999 and the new model.
    agent._handle({
        "jsonrpc": "2.0",
        "id": 6,
        "method": "session/set_model",
        "params": {"sessionId": sid, "modelId": "claude-sonnet-5-5-high"},
    })
    agent._handle({
        "jsonrpc": "2.0",
        "id": 7,
        "method": "session/prompt",
        "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "third"}]},
    })
    assert len(spawned) == 2
    assert "--conversation" in spawned[1].argv
    assert spawned[1].argv[spawned[1].argv.index("--conversation") + 1] == "conv-999"
    assert spawned[1].argv[spawned[1].argv.index("--model") + 1] == "claude-sonnet-5-5-high"


def test_ensure_deep_context_agy_writes_agents_mcp_config(tmp_path):
    """source: spec docs/help/commands/agy.md (--context registers xlii-deep-contexts in .agents/mcp_config.json)"""
    action, approved = ensure_deep_context(tmp_path, "agy")
    assert action == "added"
    assert approved is True
    cfg_file = tmp_path / ".agents" / "mcp_config.json"
    assert cfg_file.is_file()
    data = json.loads(cfg_file.read_text())
    assert data["mcpServers"]["xlii-deep-contexts"] == {
        "command": "xlii",
        "args": ["mcp", "deep-contexts"],
    }
    assert ensure_deep_context(tmp_path, "agy") == ("present", True)


def test_agy_headless_run_ask_success(tmp_path, monkeypatch):
    """source: owner 2026-10-21 "can you make this agy work as an acp, the same way cursor, claude, and grok do, in this program" """
    monkeypatch.setattr(agy_mod, "resolve_agy_cli", lambda: "/fake/agy")
    captured: dict = {}

    def fake_run(cmd, **kw):
        captured["cmd"] = cmd
        captured["cwd"] = kw.get("cwd")
        payload = {
            "conversation_id": "c-1",
            "status": "SUCCESS",
            "response": "agy second opinion",
            "usage": {"input_tokens": 120, "output_tokens": 30},
        }
        return SimpleNamespace(stdout=json.dumps(payload), stderr="", returncode=0)

    monkeypatch.setattr(agy_mod.subprocess, "run", fake_run)
    res = agy_mod.run_ask(
        HarnessBrief(question="Is this sound?", project_root=tmp_path),
        model="gemini-4-argon-high",
    )
    assert res.error is None
    assert res.text == "agy second opinion"
    assert res.tokens_in == 120
    assert res.tokens_out == 30
    assert res.tier == "cross_agent"
    assert captured["cmd"][captured["cmd"].index("--mode") + 1] == "plan"
    assert captured["cmd"][captured["cmd"].index("--model") + 1] == "gemini-4-argon-high"
    assert captured["cwd"] == str(tmp_path)


def test_acp_harness_session_end_to_end_with_fake_agy_cli(tmp_path, monkeypatch):
    """source: owner 2026-10-21 "can you make this agy work as an acp, the same way cursor, claude, and grok do, in this program" """
    fake_agy = tmp_path / "fake-agy"
    fake_agy.write_text(
        "#!" + sys.executable + "\n"
        "import json, sys\n"
        "print(json.dumps({'event': 'init', 'conversation_id': 'c-live', 'init': {}}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    if not line.strip(): continue\n"
        "    msg = json.loads(line)\n"
        "    text = msg.get('message', {}).get('content', '')\n"
        "    print(json.dumps({'event': 'step_update', 'step_update': {\n"
        "        'conversation_id': 'c-live', 'step_index': 1, 'state': 'DONE',\n"
        "        'step_type': 'agent_response', 'text_delta': 'echo:' + text\n"
        "    }}), flush=True)\n"
        "    print(json.dumps({'event': 'result', 'result': {\n"
        "        'conversation_id': 'c-live', 'status': 'SUCCESS', 'response': 'echo:' + text\n"
        "    }}), flush=True)\n"
    )
    fake_agy.chmod(0o755)
    monkeypatch.setenv("XLII_AGY_BIN", str(fake_agy))

    rows = {n: (ok, hint) for n, ok, hint in detect_all()}
    assert rows["agy"] == (True, str(fake_agy))

    session = AcpHarnessSession(
        "agy",
        project_root=tmp_path,
        mode="plan",
        model="claude-sonnet-5-5",
        with_context=True,
        timeout_s=30.0,
    )
    res = session.run("check the module")
    assert res.error is None
    assert "echo:check the module" in res.text
    assert (tmp_path / ".agents" / "mcp_config.json").is_file()
