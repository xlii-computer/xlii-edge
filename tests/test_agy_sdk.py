"""The google-antigravity SDK as an in-process agy driver (xlii/harness/agy_sdk.py).

proposals/antigravity-google-parity.md §1.5.3. The SDK is not installed in the
test venv nor in CI, so every test that drives it injects a fake
``google.antigravity`` (plus ``.policy`` and ``.types``) into ``sys.modules``,
shaped like the 0.1.22 source: ``Agent(config)`` as an async context manager,
``chat(prompt)`` → a ChatResponse whose ``chunks`` stream ``Thought`` /
``Text`` / ``ToolCall``, ``usage_metadata``, ``stop_reason``, and a
``cancel()`` that does nothing once a cancelled cursor marked it done;
``agent.conversation`` with ``cancel()`` (the halt_request) and
``wait_for_idle()``; ``LocalAgentConfig`` with the real keyword-only
signature; ``policy.allow`` / ``deny_all`` / ``allow_all``. No network, no
real key, no localharness.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import sys
import types as pytypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import pytest

from xlii.acp_client import AcpError
from xlii.harness import agy_sdk
from xlii.harness import session as hs
from xlii.harness.acp_session import AcpHarnessSession
from xlii.harness.detect import harness_status_suffixes

# The CLI bridge runs only off a personal Google login (speak-easy #18).
pytestmark = pytest.mark.usefixtures("agy_cli_login")

VAULT_KEY = "AIzaVaultKey-0123456789abcdef"
ENV_KEY = "AIzaEnvKey-fedcba9876543210"
CONV_ID = "c0ffee00-0000-4000-8000-00000000beef"  # 36 chars, the SDK's id rule


# --------------------------------------------------------------------------- #
#  the fake SDK
# --------------------------------------------------------------------------- #

class BuiltinTools(str, enum.Enum):
    LIST_DIR = "list_directory"
    SEARCH_DIR = "search_directory"
    FIND_FILE = "find_file"
    VIEW_FILE = "view_file"
    CREATE_FILE = "create_file"
    EDIT_FILE = "edit_file"
    RUN_COMMAND = "run_command"
    ASK_QUESTION = "ask_question"
    INVOKE_SUBAGENT = "invoke_subagent"
    RUN_WORKFLOW = "run_workflow"
    GENERATE_IMAGE = "generate_image"
    SEARCH_WEB = "search_web"
    READ_URL_CONTENT = "read_url_content"
    SCHEDULE = "schedule"
    FINISH = "finish"

    def __str__(self) -> str:
        return self.value


# types.BuiltinTools.read_only() | deprecated() — what Agent's guard counts as read-only.
_SDK_READ_ONLY = {"view_file", "read_url_content", "schedule", "finish",
                  "list_directory", "search_directory", "find_file"}


class ThinkingLevel(str, enum.Enum):
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    EXTRA_HIGH = "extra_high"


class ModelType(str, enum.Enum):
    TEXT = "text"
    IMAGE = "image"


class StepStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    DONE = "DONE"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    ERROR = "ERROR"
    CANCELED = "CANCELED"
    UNKNOWN = "UNKNOWN"


class SessionContinuationMode(str, enum.Enum):
    RESUME = "resume"
    CREATE_OR_RESUME = "create_or_resume"
    CREATE_ONLY = "create_only"


class StopReason(str, enum.Enum):
    UNSPECIFIED = "UNSPECIFIED"
    MAX_OUTPUT_TOKENS_EXCEEDED = "MAX_OUTPUT_TOKENS_EXCEEDED"


@dataclass
class GeminiModelOptions:
    thinking_level: Optional[ThinkingLevel] = None
    service_tier: Any = None
    max_output_tokens: Optional[int] = None


@dataclass
class GeminiAPIEndpoint:
    api_key: Optional[str] = None
    options: Optional[GeminiModelOptions] = None
    base_url: Optional[str] = None
    http_headers: Optional[dict] = None


@dataclass
class ModelTarget:
    name: Optional[str] = None
    types: list = field(default_factory=lambda: [ModelType.TEXT])
    endpoint: Any = None


@dataclass
class CapabilitiesConfig:
    enable_subagents: bool = True
    agent_behavior: Any = None
    enabled_tools: Optional[list] = None
    disabled_tools: Optional[list] = None


@dataclass(frozen=True)
class Thought:
    step_index: int
    text: str
    signature: Optional[bytes] = None


@dataclass(frozen=True)
class Text:
    step_index: int
    text: str


@dataclass
class ToolCall:
    name: Any
    args: dict = field(default_factory=dict)
    id: Optional[str] = None
    step_id: Optional[str] = None
    canonical_path: Optional[str] = None
    server_name: Optional[str] = None


@dataclass
class Step:
    id: str = ""
    status: StepStatus = StepStatus.UNKNOWN
    tool_calls: list = field(default_factory=list)
    error: str = ""


@dataclass
class UsageMetadata:
    prompt_token_count: Optional[int] = None
    cached_content_token_count: Optional[int] = None
    candidates_token_count: Optional[int] = None
    thoughts_token_count: Optional[int] = None
    total_token_count: Optional[int] = None


@dataclass(frozen=True)
class Policy:
    tool: str
    decision: str
    name: str = ""


def _allow(tool, *, when=None, name=""):
    del when
    return Policy(tool=str(tool), decision="APPROVE", name=name)


def _deny_all():
    return Policy(tool="*", decision="DENY", name="deny_all")


def _allow_all():
    return Policy(tool="*", decision="APPROVE", name="allow_all")


class LocalAgentConfig:
    """The real LocalAgentConfig's keyword-only signature; an unknown keyword
    is a TypeError here (stricter than pydantic, so a typo fails a test)."""

    def __init__(
        self, *, system_instructions=None, capabilities=None, tools=None, policies=None,
        hooks=None, triggers=None, mcp_servers=None, subagents=None, workspaces=None,
        env=None, conversation_id=None, session_continuation_mode=None, save_dir=None,
        app_data_dir=None, response_schema=None, skills_paths=None, inline_skills=None,
        retry_config=None, budget_config=None, compaction_config=None, model=None,
        models=None, api_key=None, vertex=None, project=None, location=None,
    ):
        self.system_instructions = system_instructions
        self.capabilities = capabilities if capabilities is not None else CapabilitiesConfig()
        self.policies = list(policies or [])
        self.mcp_servers = list(mcp_servers or [])
        self.subagents = list(subagents or [])
        self.workspaces = list(workspaces or [])
        self.env = env
        self.conversation_id = conversation_id
        self.session_continuation_mode = session_continuation_mode
        self.save_dir = save_dir
        self.model = model
        self.api_key = api_key


@dataclass
class FakeTurn:
    chunks: list
    steps: list = field(default_factory=list)
    usage: Optional[UsageMetadata] = None
    stop: StopReason = StopReason.UNSPECIFIED
    raises: Optional[Exception] = None
    delay: float = 0.0       # the harness works this long before the first chunk
    chat_delay: float = 0.0  # chat()'s send() takes this long (draining, sending)
    halts: bool = True       # False: the harness ignores halt_request and runs on


class ChatResponse:
    """types.ChatResponse's cancel contract: a cursor cancelled while it
    awaits the stream marks the response done before re-raising, and
    ``cancel()`` reaches the conversation only while it is not done — so
    after a cancelled cursor it does nothing."""

    def __init__(self, turn: FakeTurn, conversation: "_Conversation"):
        self._turn = turn
        self._conversation = conversation
        self._is_done = False

    @property
    def chunks(self):
        async def _gen():
            try:
                if self._turn.delay:
                    await asyncio.sleep(self._turn.delay)
            except asyncio.CancelledError:
                self._is_done = True
                raise
            for c in self._turn.chunks:
                yield c
            self._is_done = True
            self._conversation.running = False  # the harness finished the turn
            if self._turn.raises is not None:
                raise self._turn.raises

        return _gen()

    @property
    def usage_metadata(self):
        return self._turn.usage

    @property
    def stop_reason(self):
        return self._turn.stop

    async def cancel(self):
        if not self._is_done:
            await self._conversation.cancel()


class _Conversation:
    """conversation.Conversation over a LocalConnection, as far as one turn's
    life goes: chat() sets the harness running and the stream's end leaves it
    idle; ``cancel()`` is LocalConnection's halt_request (the harness goes
    idle unless the turn says it ignores it); ``wait_for_idle()`` blocks while
    it runs."""

    def __init__(self):
        self._steps: list = []
        self.turn: Optional[FakeTurn] = None
        self.running = False
        self.halts = 0       # halt_request events sent
        self.idle_waits = 0  # wait_for_idle() calls

    @property
    def history(self):
        return list(self._steps)

    async def cancel(self):
        self.halts += 1
        if self.turn is None or self.turn.halts:
            self.running = False

    async def wait_for_idle(self):
        self.idle_waits += 1
        while self.running:
            await asyncio.sleep(0.01)


class FakeSdkState:
    def __init__(self, turns: list[FakeTurn], *, start_error: Optional[Exception] = None):
        self.turns = list(turns)
        self.start_error = start_error
        self.agents: list = []
        self.responses: list = []


def _fake_sdk(monkeypatch, state: FakeSdkState) -> None:
    """Install google.antigravity / .policy / .types into sys.modules."""

    class Agent:
        def __init__(self, config):
            self.config = config
            self.prompts: list = []
            self.entered = False
            self.exited = False
            self.conversation = _Conversation()
            self._cid = config.conversation_id or None
            state.agents.append(self)

        async def __aenter__(self):
            if state.start_error is not None:
                raise state.start_error
            caps = self.config.capabilities
            active = {str(t) for t in (caps.enabled_tools or [])}
            # agent.py's guard: write tools or MCP servers need a policy.
            if (active - _SDK_READ_ONLY or self.config.mcp_servers) and not self.config.policies:
                raise ValueError("Write tools or MCP servers are enabled without a safety policy.")
            self.entered = True
            return self

        async def __aexit__(self, exc_type, exc, tb):
            self.exited = True
            self.conversation.running = False  # disconnect() ends the harness process
            return None

        async def chat(self, prompt):
            conversation = self.conversation
            if conversation.running:
                # The real send() drains a turn the harness still runs (and
                # raises AntigravityCancelledError for one the client cancelled
                # without waiting); either way this turn would not be its own.
                raise RuntimeError("send() found the previous turn still running")
            self.prompts.append(prompt)
            turn = state.turns.pop(0) if state.turns else FakeTurn(chunks=[Text(step_index=0, text="ok")])
            conversation.turn, conversation.running = turn, True
            if turn.chat_delay:
                await asyncio.sleep(turn.chat_delay)
            conversation._steps.extend(turn.steps)
            self._cid = self._cid or CONV_ID
            response = ChatResponse(turn, conversation)
            state.responses.append(response)
            return response

        @property
        def conversation_id(self):
            return self._cid

    root = pytypes.ModuleType("google.antigravity")
    root.__version__ = "0.1.22"
    for obj in (Agent, LocalAgentConfig, CapabilitiesConfig, GeminiAPIEndpoint, GeminiModelOptions,
                ModelTarget, ModelType, ThinkingLevel, UsageMetadata):
        setattr(root, obj.__name__, obj)
    root.BuiltinTools = BuiltinTools
    policy = pytypes.ModuleType("google.antigravity.policy")
    policy.allow, policy.deny_all, policy.allow_all = _allow, _deny_all, _allow_all
    types_mod = pytypes.ModuleType("google.antigravity.types")
    for obj in (Thought, Text, ToolCall, Step, StepStatus, SessionContinuationMode, StopReason, UsageMetadata):
        setattr(types_mod, obj.__name__, obj)
    monkeypatch.setitem(sys.modules, "google.antigravity", root)
    monkeypatch.setitem(sys.modules, "google.antigravity.policy", policy)
    monkeypatch.setitem(sys.modules, "google.antigravity.types", types_mod)


def _choose(monkeypatch, tmp_path, driver: Optional[str]) -> None:
    """config.json with ``agy_driver`` (None = the key absent), read through GlobalConfig."""
    import json

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({} if driver is None else {"agy_driver": driver}))
    monkeypatch.setattr("xlii.config.GLOBAL_CONFIG_FILE", cfg)
    monkeypatch.setenv("XLII_HOUSE_METER", "live")  # LIVE unless a test darkens it


def _keys(monkeypatch, *, vault: Optional[str] = VAULT_KEY, env: Optional[str] = None) -> None:
    monkeypatch.setattr(
        "xlii.chat_backend._gig_vault_keys",
        lambda: ({"GEMINI_API_KEY": vault} if vault else {}),
    )
    if env:
        monkeypatch.setenv("GEMINI_API_KEY", env)
    else:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def _no_cli(monkeypatch) -> list:
    """resolve_acp_argv refuses (no agy CLI) and records that it was asked."""
    asked: list = []

    def _refuse(name):
        asked.append(name)
        raise AcpError("agy CLI not found (agy (sign in on first launch))")

    monkeypatch.setattr("xlii.harness.acp_session.resolve_acp_argv", _refuse)
    return asked


def _fake_agy_cli(tmp_path, monkeypatch) -> Path:
    """A stand-in `agy` stream-json CLI on XLII_AGY_BIN (tests/test_agy_acp.py's shape)."""
    fake = tmp_path / "fake-agy"
    fake.write_text(
        "#!" + sys.executable + "\n"
        "import json, sys\n"
        "print(json.dumps({'event': 'init', 'conversation_id': 'c-live', 'init': {}}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    if not line.strip(): continue\n"
        "    text = json.loads(line).get('message', {}).get('content', '')\n"
        "    print(json.dumps({'event': 'result', 'result': {\n"
        "        'conversation_id': 'c-live', 'status': 'SUCCESS', 'response': 'cli:' + text\n"
        "    }}), flush=True)\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("XLII_AGY_BIN", str(fake))
    return fake


def _work_turn() -> FakeTurn:
    edit = ToolCall(name=BuiltinTools.EDIT_FILE, args={"TargetFile": "app.py"}, id="t1",
                    canonical_path="/proj/app.py")
    run = ToolCall(name=BuiltinTools.RUN_COMMAND, args={"CommandLine": "pytest -q"}, id="t2")
    return FakeTurn(
        chunks=[
            Thought(step_index=0, text="Reading the module first."),
            Text(step_index=1, text="Hello "),
            edit,
            run,
            edit,  # the loop re-emits a call across step transitions; one tool_call
            Text(step_index=3, text="world"),
        ],
        steps=[Step(id="s1", status=StepStatus.DONE, tool_calls=[edit]),
               Step(id="s2", status=StepStatus.ERROR, tool_calls=[run])],
        usage=UsageMetadata(prompt_token_count=1200, cached_content_token_count=900,
                            candidates_token_count=300, thoughts_token_count=120,
                            total_token_count=1620),
    )


# --------------------------------------------------------------------------- #
#  the knob unset: the CLI path, untouched
# --------------------------------------------------------------------------- #

def test_knob_unset_keeps_the_cli_path_and_never_imports_the_sdk(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §1.5.3 ("keeping the agy CLI subprocess as the default zero-extra path")"""
    _choose(monkeypatch, tmp_path, None)

    def _boom():
        raise AssertionError("the SDK was imported with the knob unset")

    monkeypatch.setattr(agy_sdk, "load_sdk", _boom)
    assert agy_sdk.driver_setting() == "cli"
    assert agy_sdk.open_sdk_client(cwd=tmp_path) == (None, [])

    asked = _no_cli(monkeypatch)
    res = AcpHarnessSession("agy", project_root=tmp_path, mode="plan").run("look")
    assert asked == ["agy"]
    assert res.error == "agy CLI not found (agy (sign in on first launch))"
    assert res.notes == []  # not one line more than before the driver existed

    # /status: the harness block carries no driver line.
    assert not any("driver sdk" in line for line in harness_status_suffixes())


def test_unknown_driver_value_reads_as_cli(tmp_path, monkeypatch):
    """source: invariant a misspelled agy_driver value never switches the driver off the CLI"""
    _choose(monkeypatch, tmp_path, "SDKK")
    assert agy_sdk.driver_setting() == "cli"
    _choose(monkeypatch, tmp_path, " SDK ")
    assert agy_sdk.driver_setting() == "sdk"


# --------------------------------------------------------------------------- #
#  opted in + SDK present: the SDK runs, in xlii's shapes
# --------------------------------------------------------------------------- #

def test_sdk_turn_streams_text_thoughts_tools_and_usage_in_acp_shapes(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §1.5.3 ("drive google.antigravity.Agent directly with response.thoughts, response.tool_calls, and response.text streaming")"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([_work_turn()])
    _fake_sdk(monkeypatch, state)
    asked = _no_cli(monkeypatch)

    events: list[tuple[str, dict]] = []
    res = AcpHarnessSession(
        "agy", project_root=tmp_path, mode="agent",
        on_event=lambda kind, update: events.append((kind, update)),
    ).run("fix the bug")

    assert asked == []  # the agy CLI was never resolved
    assert res.error is None
    assert res.text == "Hello world"
    kinds = [k for k, _ in events]
    assert kinds == ["agent_thought_chunk", "agent_message_chunk", "tool_call", "tool_call",
                     "agent_message_chunk", "tool_call_update", "tool_call_update"]
    thought = events[0][1]
    assert thought == {"sessionUpdate": "agent_thought_chunk",
                       "content": {"type": "text", "text": "Reading the module first."}}
    starts = [u for k, u in events if k == "tool_call"]
    assert [(u["toolCallId"], u["kind"], u["status"]) for u in starts] == [
        ("t1", "write", "in_progress"), ("t2", "execute", "in_progress")]
    assert starts[0]["title"] == "edit_file app.py"
    assert starts[1]["title"] == "run_command: pytest -q"
    ends = {u["toolCallId"]: u for k, u in events if k == "tool_call_update"}
    assert ends["t1"]["status"] == "completed"
    assert ends["t1"]["content"] == [{"path": "/proj/app.py"}]
    assert ends["t2"]["status"] == "failed"
    assert res.files_touched == ["/proj/app.py"]
    assert res.stop_reason == "end_turn"
    assert res.notes == ["agy sdk · in 1,200 · cached 900 · out 420 · thoughts 120"]

    (agent,) = state.agents
    assert agent.prompts == ["fix the bug"]
    assert agent.entered and agent.exited  # the session closed what it opened
    cfg = agent.config
    assert cfg.model.name == "gemini-4-neon"
    assert cfg.model.endpoint.options.thinking_level is ThinkingLevel.EXTRA_HIGH
    assert cfg.workspaces == [str(tmp_path)]
    # the agent mark, and any of xlii's secrets the shell holds blanked (security-audit S3)
    assert cfg.env["XLII_AGENT"] == "agy"
    assert all(v == "" for k, v in cfg.env.items() if k != "XLII_AGENT")
    assert cfg.save_dir and not Path(cfg.save_dir).exists()  # its temp trajectory dir is cleaned


def test_work_run_tools_mirror_agy_auto_under_an_explicit_policy(tmp_path, monkeypatch):
    """source: invariant an agent turn the client allows gets file writes and run_command only under deny_all + one allow per tool, never allow_all"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([])
    _fake_sdk(monkeypatch, state)
    client, lines = agy_sdk.open_sdk_client(cwd=tmp_path, mode="agent", permission="allow")
    try:
        assert lines == []
        assert client.posture == agy_sdk.WORK
        cfg = state.agents[0].config
        tools = [str(t) for t in cfg.capabilities.enabled_tools]
        assert tools == ["view_file", "list_directory", "search_directory", "find_file", "finish",
                         "create_file", "edit_file", "run_command"]
        assert cfg.capabilities.enable_subagents is False
        assert cfg.mcp_servers == []
        assert cfg.policies[0] == Policy(tool="*", decision="DENY", name="deny_all")
        assert {p.tool for p in cfg.policies[1:]} == set(tools)
        assert all(p.decision == "APPROVE" and p.tool != "*" for p in cfg.policies[1:])
        assert _allow_all() not in cfg.policies
    finally:
        client.close()


@pytest.mark.parametrize("mode,permission", [("plan", "allow"), ("ask", "allow"), ("agent", "reject")])
def test_read_only_runs_get_no_write_tools_and_no_mcp(tmp_path, monkeypatch, mode, permission):
    """source: spec proposals/antigravity-google-parity.md §1.5.3 (plan/ask and --reject read only, as agy --mode plan)"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="a plan")])])
    _fake_sdk(monkeypatch, state)
    _no_cli(monkeypatch)

    res = AcpHarnessSession("agy", project_root=tmp_path, mode=mode, permission=permission).run("look")
    assert res.error is None and res.text == "a plan"
    (agent,) = state.agents
    cfg = agent.config
    tools = {str(t) for t in cfg.capabilities.enabled_tools}
    assert tools == set(agy_sdk.READ_TOOLS)
    assert not tools & {"create_file", "edit_file", "run_command", "invoke_subagent", "run_workflow",
                        "generate_image", "search_web", "read_url_content", "schedule"}
    assert cfg.mcp_servers == []
    assert cfg.capabilities.enable_subagents is False
    assert {p.tool for p in cfg.policies if p.decision == "APPROVE"} == tools
    if mode == "ask":
        assert agent.prompts == ["Ask mode: read-only investigation; do not edit files.\n\nlook"]
    else:
        assert agent.prompts == ["look"]


def test_model_ids_map_to_a_gemini_target_and_a_thinking_level():
    """source: spec proposals/antigravity-google-parity.md §1.5.1 (the -high/-medium/-low agy ids are the effort)"""
    assert agy_sdk.sdk_model("gemini-4-argon-high") == ("gemini-4-argon", "high")
    assert agy_sdk.sdk_model("gemini-3.8-flash-low") == ("gemini-3.8-flash", "low")
    assert agy_sdk.sdk_model("gemini-3.8-flash") == ("gemini-3.8-flash", "high")  # friendly name → -high
    assert agy_sdk.sdk_model(None) == ("gemini-4-neon", "xhigh")
    assert agy_sdk.sdk_model("gemini-2.5-pro") == ("gemini-2.5-pro", None)
    assert agy_sdk.serves_model("gemini-4-argon-medium")
    assert not agy_sdk.serves_model("claude-opus-5-5-high")
    assert not agy_sdk.serves_model("gpt-oss-120b")


def test_the_default_is_googles_top_tier_and_orchestrators_stay_on_the_cli():
    """source: owner 2026-11-22 ("her router should have the agy acp with its top tier models"); live `agy models` 2026-11-22"""
    from xlii.agy_acp import AGY_AVAILABLE_MODELS, DEFAULT_AGY_MODEL

    ids = {m["modelId"] for m in AGY_AVAILABLE_MODELS}
    assert DEFAULT_AGY_MODEL == "gemini-4-neon-xhigh" and DEFAULT_AGY_MODEL in ids
    assert {"gemini-4-carbon-high", "gemini-4-hydrogen-xhigh", "gemini-pro-orchestrator-neon"} <= ids
    assert agy_sdk.sdk_model("gemini-4-neon") == ("gemini-4-neon", "xhigh")   # family name → its top level
    assert agy_sdk.sdk_model("gemini-4-carbon") == ("gemini-4-carbon", "high")
    assert agy_sdk.serves_model("gemini-4-hydrogen-xhigh")
    assert not agy_sdk.serves_model("gemini-pro-orchestrator-neon")


def test_usage_metadata_maps_to_the_ledger_shape():
    """source: invariant thinking bills as output and cached is a share of in, as on gemini_native (brain_ledger in · cached · out · thoughts)"""
    assert agy_sdk.usage_from_metadata(None) == {}
    assert agy_sdk.usage_from_metadata(UsageMetadata()) == {}
    assert agy_sdk.usage_from_metadata(UsageMetadata(
        prompt_token_count=100, cached_content_token_count=500,
        candidates_token_count=40, thoughts_token_count=10,
    )) == {"in": 100, "cached": 100, "out": 50, "thoughts": 10}


# --------------------------------------------------------------------------- #
#  opted in, but the SDK cannot run: the CLI, with one line
# --------------------------------------------------------------------------- #

def test_sdk_missing_falls_back_to_the_cli_with_one_line(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §1.5.3 ("Where the google-antigravity wheel is installed")"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    monkeypatch.setitem(sys.modules, "google.antigravity", None)  # not installed, as in CI
    _fake_agy_cli(tmp_path, monkeypatch)

    res = AcpHarnessSession("agy", project_root=tmp_path, mode="plan", timeout_s=30.0).run("check")
    assert res.error is None
    assert res.text == "cli:check"
    assert res.notes == [
        "agy sdk driver not used — google-antigravity is not installed "
        "(pip install google-antigravity \"xai-sdk>=1.21\"); this runs on the agy CLI"
    ]
    assert any("not importable" in line for line in harness_status_suffixes())


def test_non_gemini_model_stays_on_the_cli_without_importing(tmp_path, monkeypatch):
    """source: invariant the SDK's endpoints serve Gemini models only, so a Claude or gpt-oss agy id runs on the CLI"""
    _choose(monkeypatch, tmp_path, "sdk")
    monkeypatch.setattr(agy_sdk, "load_sdk", lambda: (_ for _ in ()).throw(AssertionError("imported")))
    client, lines = agy_sdk.open_sdk_client(cwd=tmp_path, model="claude-opus-5-5")
    assert client is None
    assert lines == ["agy sdk driver not used — it drives Gemini models only, not claude-opus-5-5-high; "
                     "this runs on the agy CLI"]


def test_start_failure_and_no_key_fall_back_with_the_key_masked(tmp_path, monkeypatch, caplog):
    """source: invariant the Gemini key goes into the SDK config only — never a note, an error or a log line"""
    caplog.set_level(logging.DEBUG)
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch, vault=None, env=None)
    _fake_sdk(monkeypatch, FakeSdkState([]))
    client, lines = agy_sdk.open_sdk_client(cwd=tmp_path)
    assert client is None
    assert lines == ["agy sdk driver not used — no Gemini API key (xlii auth set gig GEMINI_API_KEY); "
                     "this runs on the agy CLI"]

    _keys(monkeypatch)
    state = FakeSdkState([], start_error=RuntimeError(f"Failed to initialize conversation (key {VAULT_KEY})"))
    _fake_sdk(monkeypatch, state)
    client, lines = agy_sdk.open_sdk_client(cwd=tmp_path)
    assert client is None
    (line,) = lines
    assert line.startswith("agy sdk driver not used — it failed to start (RuntimeError: Failed to initialize")
    assert "***" in line and VAULT_KEY not in line
    assert VAULT_KEY not in caplog.text


# --------------------------------------------------------------------------- #
#  the house meter
# --------------------------------------------------------------------------- #

def test_a_dark_house_opens_no_sdk_session_and_reads_no_key(tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md (rank 9: the agy SDK→CLI fallback refuses on DARK) — the SDK is not opened, not imported, its key not read, and the CLI it fell back to is refused too"""
    _choose(monkeypatch, tmp_path, "sdk")
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    monkeypatch.setattr(agy_sdk, "load_sdk", lambda: (_ for _ in ()).throw(AssertionError("imported")))
    monkeypatch.setattr(agy_sdk, "gemini_key", lambda: (_ for _ in ()).throw(AssertionError("key read")))
    line = ("agy sdk driver not used — house is DARK (it spends the Gemini API key); "
            "the agy CLI is refused too")
    assert agy_sdk.open_sdk_client(cwd=tmp_path) == (None, [line])

    _fake_agy_cli(tmp_path, monkeypatch)
    res = AcpHarnessSession("agy", project_root=tmp_path, mode="plan", timeout_s=30.0).run("check")
    assert "house is DARK" in (res.error or "") and res.text == "" and res.notes == [line]


def test_an_open_session_refuses_a_turn_while_the_house_is_dark(tmp_path, monkeypatch):
    """source: invariant every agy sdk turn reads the house meter, as every other Gemini caller reads it each request; a DARK turn is an AcpError naming DARK and reaches no model"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="first")]),
                          FakeTurn(chunks=[Text(step_index=0, text="after")])])
    _fake_sdk(monkeypatch, state)
    client, _ = agy_sdk.open_sdk_client(cwd=tmp_path, mode="plan")
    try:
        client.new_session()
        assert client.prompt("one").text == "first"
        monkeypatch.setenv("XLII_HOUSE_METER", "dark")
        with pytest.raises(AcpError) as err:
            client.prompt("two")
        assert str(err.value) == "agy sdk: house is DARK — refused Gemini API turn"
        monkeypatch.setenv("XLII_HOUSE_METER", "live")
        assert client.prompt("three").text == "after"
    finally:
        client.close()
    (agent,) = state.agents
    assert agent.prompts == ["one", "three"]


# --------------------------------------------------------------------------- #
#  the key
# --------------------------------------------------------------------------- #

def test_key_is_read_vault_first_and_never_logged(tmp_path, monkeypatch, caplog):
    """source: invariant the SDK's Gemini endpoint takes the gig vault slot before GEMINI_API_KEY in the environment, and no line carries it"""
    caplog.set_level(logging.DEBUG)
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch, vault=VAULT_KEY, env=ENV_KEY)
    boom = FakeTurn(chunks=[Text(step_index=0, text="partial ")],
                    raises=RuntimeError(f"model call refused for key {VAULT_KEY}"))
    state = FakeSdkState([_work_turn(), boom])
    _fake_sdk(monkeypatch, state)
    events: list = []
    client, _ = agy_sdk.open_sdk_client(cwd=tmp_path, on_event=lambda k, u: events.append((k, u)))
    try:
        cfg = state.agents[0].config
        assert cfg.api_key == VAULT_KEY
        assert cfg.model.endpoint.api_key == VAULT_KEY
        client.new_session()
        client.prompt("one")
        with pytest.raises(AcpError) as err:
            client.prompt("two")
        assert "RuntimeError" in str(err.value) and "***" in str(err.value)
        assert VAULT_KEY not in str(err.value)
    finally:
        client.close()
    assert VAULT_KEY not in repr(events) and VAULT_KEY not in " ".join(client.notes)
    assert VAULT_KEY not in caplog.text and ENV_KEY not in caplog.text

    _keys(monkeypatch, vault=None, env=ENV_KEY)  # the environment is the second place
    assert agy_sdk.gemini_key() == ENV_KEY


# --------------------------------------------------------------------------- #
#  continuity: one Agent a session; a posture change resumes the conversation
# --------------------------------------------------------------------------- #

def test_persistent_session_keeps_one_agent_and_says_the_driver_lines_once(tmp_path, monkeypatch):
    """source: invariant a named agy session keeps one live conversation across turns, as the bridge keeps one agy process"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="first")],
                                   usage=UsageMetadata(prompt_token_count=10, candidates_token_count=5)),
                          FakeTurn(chunks=[Text(step_index=0, text="second")])])
    _fake_sdk(monkeypatch, state)
    monkeypatch.setattr(hs, "resolve_acp_argv", lambda name: (_ for _ in ()).throw(AssertionError("cli")))

    session = hs.PersistentHarnessSession("agy", "build", project_root=tmp_path, mode="plan",
                                          with_context=True)
    try:
        one = session.ask("a")
        two = session.ask("b")
    finally:
        session.close()
    assert (one.error, one.text) == (None, "first")
    assert one.notes == [agy_sdk.MCP_LINE, "agy sdk · in 10 · cached 0 · out 5 · thoughts 0"]
    assert (two.error, two.text, two.notes) == (None, "second", [])
    (agent,) = state.agents
    assert agent.prompts == ["a", "b"]
    assert session.model_id == "gemini-4-neon-xhigh"
    assert agent.exited


def test_posture_change_between_turns_resumes_the_same_conversation(tmp_path, monkeypatch):
    """source: invariant when a turn's permission answer changes the tools, the Agent reopens on the same conversation_id (RESUME), as the bridge respawns agy --conversation"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="edited")]),
                          FakeTurn(chunks=[Text(step_index=0, text="read")])])
    _fake_sdk(monkeypatch, state)
    client, _ = agy_sdk.open_sdk_client(cwd=tmp_path, mode="agent")
    try:
        client.new_session()
        assert client.prompt("edit it").text == "edited"
        assert client.posture == agy_sdk.WORK
        client.on_permission = lambda params: "reject-1"  # the next turn's answer is no
        assert client.prompt("now just look").text == "read"
        assert client.posture == agy_sdk.READ
    finally:
        client.close()
    first, second = state.agents
    assert first.exited and second.entered
    assert first.config.conversation_id is None
    assert second.config.conversation_id == CONV_ID
    assert second.config.session_continuation_mode is SessionContinuationMode.RESUME
    assert {str(t) for t in second.config.capabilities.enabled_tools} == set(agy_sdk.READ_TOOLS)
    assert second.prompts == ["now just look"]


def test_status_line_names_the_sdk_driver_only_when_chosen(tmp_path, monkeypatch):
    """source: shape"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    _fake_sdk(monkeypatch, FakeSdkState([]))
    line = agy_sdk.status_line()
    assert line.startswith("  harness/agy:  driver sdk (google-antigravity ")
    assert line.endswith("· Gemini key stored")
    assert line in harness_status_suffixes()


# --------------------------------------------------------------------------- #
#  a turn past its timeout: the harness is halted before the timeout is said
# --------------------------------------------------------------------------- #

def test_a_timed_out_turn_halts_the_harness_before_it_is_reported(tmp_path, monkeypatch):
    """source: invariant a turn that outlives its timeout is reported only after the harness got halt_request and went idle, so a named session's next turn runs on the same Agent and nothing keeps working after the report"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="late")], delay=5.0),
                          FakeTurn(chunks=[Text(step_index=0, text="next")])])
    _fake_sdk(monkeypatch, state)
    monkeypatch.setattr(hs, "resolve_acp_argv", lambda name: (_ for _ in ()).throw(AssertionError("cli")))

    session = hs.PersistentHarnessSession("agy", "build", project_root=tmp_path, mode="agent",
                                          permission="allow")
    try:
        late = session.ask("slow", timeout_s=0.2)
        (agent,) = state.agents
        conversation = agent.conversation
        # Said once the halt landed — no polling for it afterwards.
        assert late.error == "agy sdk turn timed out after 0s"
        assert (conversation.halts, conversation.idle_waits, conversation.running) == (1, 1, False)
        # ChatResponse.cancel() would have done nothing here: the cancelled cursor marked it done.
        assert state.responses[0]._is_done
        nxt = session.ask("go on")
    finally:
        session.close()
    assert (nxt.error, nxt.text) == (None, "next")
    assert state.agents == [agent]  # the halted turn did not cost the session its Agent
    assert agent.prompts == ["slow", "go on"]
    assert agent.exited


def test_a_timeout_inside_chat_halts_the_harness_too(tmp_path, monkeypatch):
    """source: invariant a cancel that lands while chat() is still sending, before any ChatResponse exists, still sends halt_request and waits for idle"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="late")], chat_delay=5.0),
                          FakeTurn(chunks=[Text(step_index=0, text="next")])])
    _fake_sdk(monkeypatch, state)
    client, _ = agy_sdk.open_sdk_client(cwd=tmp_path, mode="agent")
    try:
        client.new_session()
        with pytest.raises(AcpError, match="timed out after 0s"):
            client.prompt("slow", timeout=0.2)
        conversation = state.agents[0].conversation
        assert state.responses == []  # nothing to cancel on a response: the halt went to the conversation
        assert (conversation.halts, conversation.idle_waits, conversation.running) == (1, 1, False)
        assert client.prompt("go on").text == "next"
    finally:
        client.close()
    assert len(state.agents) == 1


def test_a_harness_that_ignores_the_halt_is_closed_and_the_next_turn_resumes(tmp_path, monkeypatch):
    """source: invariant a timed-out turn whose harness does not go idle after halt_request is closed (its process ends), and the next turn reopens on the same conversation_id with the same tools"""
    _choose(monkeypatch, tmp_path, "sdk")
    _keys(monkeypatch)
    monkeypatch.setattr(agy_sdk, "_HALT_TIMEOUT_S", 0.2)
    state = FakeSdkState([FakeTurn(chunks=[Text(step_index=0, text="first")]),
                          FakeTurn(chunks=[Text(step_index=0, text="late")], delay=5.0, halts=False),
                          FakeTurn(chunks=[Text(step_index=0, text="after")])])
    _fake_sdk(monkeypatch, state)
    client, _ = agy_sdk.open_sdk_client(cwd=tmp_path, mode="agent")
    try:
        client.new_session()
        assert client.prompt("one").text == "first"
        with pytest.raises(AcpError, match="timed out after 0s"):
            client.prompt("slow", timeout=0.2)
        first = state.agents[0]
        assert first.conversation.halts == 1
        assert first.exited  # closed before the timeout was said, not left running
        assert client.prompt("three").text == "after"
    finally:
        client.close()
    first, second = state.agents
    assert first.prompts == ["one", "slow"] and second.prompts == ["three"]
    assert second.config.conversation_id == CONV_ID
    assert second.config.session_continuation_mode is SessionContinuationMode.RESUME
    assert [str(t) for t in second.config.capabilities.enabled_tools] == list(agy_sdk.WORK_TOOLS)
