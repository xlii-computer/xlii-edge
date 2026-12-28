"""Google Antigravity in-process — the ``google-antigravity`` SDK as an agy driver.

proposals/antigravity-google-parity.md §1.5.3. ``/agy`` and ``delegate_harness``
drive Antigravity through the ``agy`` CLI over xlii's ACP bridge
(:mod:`xlii.agy_acp`) — the default, and the only path unless the owner sets
``"agy_driver": "sdk"`` in config.json. With it set, an agy session runs in
this process on the SDK (``google.antigravity.Agent``) instead: no ``agy``
subprocess, no ACP pipe.

:class:`AgySdkClient` is an :class:`~xlii.acp_client.AcpClient` — the same
``start`` · ``new_session`` · ``prompt`` · ``close`` face — so
:class:`~xlii.harness.acp_session.AcpHarnessSession` and
:class:`~xlii.harness.session.PersistentHarnessSession` hold either one. Every
SDK chunk goes through ``AcpClient._handle_notification`` as the ACP
``session/update`` the bridge would have sent (``agent_message_chunk``,
``agent_thought_chunk``, ``tool_call``, ``tool_call_update``), so the result
it builds and the events the relay renders are the ACP path's own.

What maps to what:

* prompt — sent as is; an ``ask`` turn opens with the bridge's own
  :data:`~xlii.agy_acp.ASK_MODE_PREFIX`.
* model — an agy id (``gemini-4-argon-high``; a friendly name like
  ``gemini-4-argon`` resolves through :data:`~xlii.agy_acp.AGY_AVAILABLE_MODELS`
  first) → a ``ModelTarget`` named ``gemini-4-argon`` whose Gemini endpoint
  carries ``thinking_level=high``: the id's suffix *is* the effort. The SDK
  serves Gemini models only (Gemini API / Vertex endpoints); a Claude or
  gpt-oss id stays on the agy CLI.
* working directory — the session's ``cwd`` is the SDK's one workspace; the
  harness keeps file tools inside it.
* continuity — one live ``Agent`` per session keeps the conversation across
  turns; when the posture changes between turns it reopens on the same
  ``conversation_id`` (``SessionContinuationMode.RESUME``), the way the bridge
  respawns ``agy --conversation <id>``.
* a turn past its timeout — the harness gets ``halt_request`` and the
  timeout is reported once it is idle again, so nothing runs on after it and
  the next turn starts clean; a harness that does not go idle is closed, and
  the next turn resumes the conversation on a fresh one.
* usage — the SDK's ``UsageMetadata`` → the ledger's shape (in · cached ·
  out · thoughts; thinking bills as output, as on gemini_native), carried on
  ``AcpResult.usage`` in the ACP draft shape the CLI bridge uses, plus one dry
  note a turn.

Safety: the posture is the bridge's. ``plan`` and ``ask`` turns are read-only;
an ``agent`` turn asks the same ``session/request_permission`` question the
bridge asks (:func:`~xlii.agy_acp.agent_mode_permission_request`), answered by
the same ``AcpClient._handle_permission`` — ``--reject`` reads only. A read
turn enables :data:`READ_TOOLS` alone (no write tool, no command, no MCP
server, no subagent, no web); a work turn adds :data:`WORK_TOOLS`' file writes
and ``run_command`` — what ``agy --mode auto --dangerously-skip-permissions``
does today, nothing wider. Both run under an explicit policy:
``policy.deny_all()`` plus ``policy.allow(tool)`` for each enabled tool, so a
tool outside the list (an MCP tool the harness found on its own included) is
refused at the harness. ``policy.allow_all()`` is never used — it would also
turn off the workspace containment the SDK applies to file tools.

The key: the SDK talks to the Gemini API with an API key — it does not use the
``agy`` CLI's sign-in. The key is the one the gigwork ``gemini`` brain reads:
the vault's ``gig`` slot first, ``GEMINI_API_KEY`` in the environment second
(:func:`xlii.chat_backend.resolve_gig_key`). It goes into the SDK's config and
nowhere else: never into a note, an error or a log line.

The house meter: the key is spent only while the house is LIVE, as on every
other Gemini caller (``power.assert_live``). A session is not opened while it
is DARK, and a turn of an open session refuses with an AcpError naming DARK.

Fallback: knob unset → nothing here runs (the CLI path is untouched). Knob set
but the SDK does not import, the model is not a Gemini model, the house is
DARK, no key is stored, or the ``Agent`` fails to start → the agy CLI runs,
with one line (:func:`fallback_line`) saying why.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import itertools
import re
import shutil
import tempfile
import threading
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from xlii.acp_client import ALLOW, DEFAULT_REQUEST_TIMEOUT, AcpClient, AcpError, AcpResult, EventCallback
from xlii.agy_acp import (
    AGY_AVAILABLE_MODELS,
    ASK_MODE_PREFIX,
    DEFAULT_AGY_MODEL,
    _extract_tool_path,
    _tool_kind,
    _tool_title,
    agent_mode_allowed,
    agent_mode_permission_request,
)

SDK_MODULE = "google.antigravity"
SDK_DIST = "google-antigravity"

DRIVER_CLI = "cli"
DRIVER_SDK = "sdk"
DRIVERS = (DRIVER_CLI, DRIVER_SDK)

# The gigwork gemini preset's key (chat_backend's gemini provider): vault ns
# ``gig`` keyed by the env name first, the environment second.
KEY_PROVIDER = "gemini"
KEY_ENV = "GEMINI_API_KEY"
KEY_HINT = f"xlii auth set gig {KEY_ENV}"

READ = "read"
WORK = "work"

# BuiltinTools values (google/antigravity/types.py). LIST_DIR, SEARCH_DIR and
# FIND_FILE are the SDK's "deprecated" trio — off unless named, and counted as
# read-only by Agent's own write-tool guard; without them a read turn could
# only open files it already knew the names of.
READ_TOOLS: tuple[str, ...] = ("view_file", "list_directory", "search_directory", "find_file", "finish")
WORK_TOOLS: tuple[str, ...] = READ_TOOLS + ("create_file", "edit_file", "run_command")

_TOOL_KIND = {
    "view_file": "read",
    "list_directory": "read",
    "search_directory": "read",
    "find_file": "read",
    "create_file": "write",
    "edit_file": "write",
    "run_command": "execute",
}

_LEVEL_SUFFIX = re.compile(r"^(?P<name>.+)-(?P<level>minimal|low|medium|high|xhigh)$")
_SDK_LEVEL = {"xhigh": "extra_high"}
# AgentConfig's own conversation_id rule (connections/connection.py).
_RESUMABLE_ID = re.compile(r"^[a-zA-Z0-9-]{32,}$")

_SESSION_SEQ = itertools.count(1)
_OPEN_TIMEOUT_S = 120.0
_CLOSE_TIMEOUT_S = 30.0
# Each of a timed-out turn's two halt steps (send halt_request · wait for idle).
_HALT_TIMEOUT_S = 10.0


# --------------------------------------------------------------------------- #
#  the knob, the SDK, the key
# --------------------------------------------------------------------------- #

def driver_setting() -> str:
    """The owner's agy driver from config.json's ``agy_driver``: ``sdk`` or
    ``cli`` (anything else, or an unreadable config, reads as ``cli``)."""
    try:
        from xlii.config import GlobalConfig

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # GlobalConfig.load's own notices belong to its other callers
            raw = getattr(GlobalConfig.load(), "agy_driver", DRIVER_CLI)
    except Exception:  # noqa: BLE001 — a broken config never breaks the default CLI path
        return DRIVER_CLI
    value = str(raw or "").strip().lower()
    return value if value in DRIVERS else DRIVER_CLI


@dataclass(frozen=True)
class Sdk:
    """The three ``google.antigravity`` modules the driver reads."""

    root: Any    # google.antigravity — Agent, LocalAgentConfig, CapabilitiesConfig, …
    policy: Any  # google.antigravity.policy — deny_all, allow
    types: Any   # google.antigravity.types — Thought, Text, ToolCall, StepStatus, …


def load_sdk() -> Sdk:
    """Import the SDK. Raises ImportError when ``google-antigravity`` is not
    installed (or anything its import raises)."""
    return Sdk(
        root=importlib.import_module(SDK_MODULE),
        policy=importlib.import_module(f"{SDK_MODULE}.policy"),
        types=importlib.import_module(f"{SDK_MODULE}.types"),
    )


def sdk_version(sdk: Optional[Sdk] = None) -> str:
    try:
        from importlib import metadata

        return metadata.version(SDK_DIST)
    except Exception:  # noqa: BLE001 — an unpackaged import still has a version attr, or not
        return str(getattr(getattr(sdk, "root", None), "__version__", "") or "?")


def gemini_key() -> str:
    """The Gemini API key: the vault's ``gig`` slot first, the environment
    second — the gigwork gemini brain's own read. '' when neither has one."""
    try:
        from xlii.chat_backend import resolve_gig_key

        return str(resolve_gig_key(KEY_PROVIDER, KEY_ENV) or "").strip()
    except Exception:  # noqa: BLE001 — an unreadable vault is "no key"; the CLI runs
        return ""


def _scrub(text: str, secret: str, limit: int = 160) -> str:
    """One line of *text*, *secret* masked, at most *limit* characters."""
    out = " ".join(str(text or "").split())
    if secret:
        out = out.replace(secret, "***")
    return out[:limit]


# --------------------------------------------------------------------------- #
#  agy id → SDK model target · config
# --------------------------------------------------------------------------- #

def sdk_model(model_id: Optional[str]) -> tuple[str, Optional[str]]:
    """An agy model id → ``(Gemini model name, thinking level or None)``.

    ``gemini-4-argon-high`` → ``("gemini-4-argon", "high")``; a friendly name
    resolves through AGY_AVAILABLE_MODELS first (``gemini-3.8-flash`` →
    ``gemini-3.8-flash-high``); an id with no level suffix keeps the model's
    own default."""
    mid = (model_id or DEFAULT_AGY_MODEL).strip()
    for row in AGY_AVAILABLE_MODELS:
        if row["name"] == mid:
            mid = row["modelId"]
            break
    m = _LEVEL_SUFFIX.match(mid)
    if m:
        return m.group("name"), m.group("level")
    return mid, None


def resolved_model_id(model_id: Optional[str]) -> str:
    """The agy id the session wears (a friendly name resolved), as the CLI's
    ``AcpClient._resolve_model_id`` would pin it."""
    name, level = sdk_model(model_id)
    return f"{name}-{level}" if level else name


def serves_model(model_id: Optional[str]) -> bool:
    """True for the Gemini models the SDK's Gemini endpoint serves. agy's
    orchestrators (``gemini-pro-orchestrator*``) are agy's own, not the
    Gemini API's: they run on the CLI."""
    name = sdk_model(model_id)[0]
    return name.startswith("gemini-") and not name.startswith("gemini-pro-orchestrator")


def posture_tools(posture: str) -> tuple[str, ...]:
    return WORK_TOOLS if posture == WORK else READ_TOOLS


def build_config(
    sdk: Sdk,
    *,
    cwd: str | Path,
    model: Optional[str],
    posture: str,
    api_key: str,
    save_dir: Optional[str] = None,
    conversation_id: Optional[str] = None,
) -> Any:
    """The ``LocalAgentConfig`` for one session in *posture* (READ or WORK)."""
    from xlii.child_env import blank_secrets
    from xlii.job_asks import AGENT_VAR

    T = sdk.root
    name, level = sdk_model(model)
    # agy says xhigh; the SDK's ThinkingLevel calls it extra_high.
    options = T.GeminiModelOptions(thinking_level=T.ThinkingLevel(_SDK_LEVEL.get(level, level))) if level else None
    target = T.ModelTarget(
        name=name,
        types=[T.ModelType.TEXT],
        endpoint=T.GeminiAPIEndpoint(api_key=api_key, options=options),
    )
    tools = posture_tools(posture)
    kwargs: dict[str, Any] = {
        "model": target,
        # The shorthand key also reaches the SDK's default image target, which
        # the harness validates even though generate_image is not enabled.
        "api_key": api_key,
        "capabilities": T.CapabilitiesConfig(
            enabled_tools=[T.BuiltinTools(t) for t in tools],
            enable_subagents=False,
        ),
        "policies": [sdk.policy.deny_all(), *(sdk.policy.allow(t) for t in tools)],
        "workspaces": [str(cwd)],
        # An agent's process, never the owner's (durable-jobs J3) — agent_env("agy").
        # The SDK merges os.environ under this overlay, so xlii's secrets are
        # blanked here rather than dropped (security-audit-2026-11 S3).
        "env": {**blank_secrets(), AGENT_VAR: "agy"},
    }
    if save_dir:
        kwargs["save_dir"] = save_dir
    if conversation_id:
        kwargs["conversation_id"] = conversation_id
        kwargs["session_continuation_mode"] = sdk.types.SessionContinuationMode.RESUME
    return T.LocalAgentConfig(**kwargs)


# --------------------------------------------------------------------------- #
#  usage · stop reason · lines
# --------------------------------------------------------------------------- #

def usage_from_metadata(meta: Any) -> dict[str, int]:
    """The SDK's ``UsageMetadata`` → the ledger's shape: ``in`` (prompt),
    ``cached`` (its cache-read share), ``out`` (candidates + thoughts —
    thinking bills as output) and ``thoughts`` (the thinking share). Empty
    when the turn reported nothing."""
    if meta is None:
        return {}

    def _n(attr: str) -> int:
        try:
            return max(0, int(getattr(meta, attr, 0) or 0))
        except (TypeError, ValueError):
            return 0

    prompt = _n("prompt_token_count")
    thoughts = _n("thoughts_token_count")
    out = _n("candidates_token_count") + thoughts
    if prompt + out <= 0:
        return {}
    return {
        "in": prompt,
        "cached": min(_n("cached_content_token_count"), prompt),
        "out": out,
        "thoughts": thoughts,
    }


def acp_usage_of(counts: dict[str, int]) -> dict[str, int]:
    """Ledger-shaped counts → the ACP draft ``usage`` shape ``AcpResult.usage``
    carries on both agy drivers (xlii.acp_client.prompt_usage)."""
    return {
        "totalTokens": counts.get("in", 0) + counts.get("out", 0),
        "inputTokens": counts.get("in", 0),
        "outputTokens": counts.get("out", 0),
        "thoughtTokens": counts.get("thoughts", 0),
        "cachedReadTokens": counts.get("cached", 0),
    }


def usage_line(usage: dict[str, int]) -> str:
    """One dry line for a turn's tokens (a note under the answer)."""
    return (
        f"agy sdk · in {usage.get('in', 0):,} · cached {usage.get('cached', 0):,} · "
        f"out {usage.get('out', 0):,} · thoughts {usage.get('thoughts', 0):,}"
    )


def fallback_line(reason: str) -> str:
    """The note when the SDK cannot run a session. The CLI the caller falls
    back to is itself refused on a personal Google login (speak-easy #18), and
    the note says so, not "runs on the CLI"."""
    from xlii.harness.agy_login import cli_refusal

    if cli_refusal():
        return f"agy sdk driver not used — {reason}; the agy CLI is refused too (personal Google login)"
    return f"agy sdk driver not used — {reason}; this runs on the agy CLI"


DARK_REASON = "house is DARK (it spends the Gemini API key)"


def _assert_live(what: str) -> None:
    """``power.assert_live`` — a DARK house is an AcpError carrying the
    meter's own line, prefixed like every other error of this driver."""
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=what)
    except HouseDark as e:
        raise AcpError(f"agy sdk: {e}") from None


MCP_LINE = "agy sdk driver: MCP tools are refused — --context's DeepContext server rides the agy CLI driver"


def _stop_reason(value: Any) -> str:
    raw = str(getattr(value, "value", value) or "").strip().lower()
    return "end_turn" if raw in ("", "unspecified") else raw


def _tool_name(call: Any) -> str:
    name = getattr(call, "name", "") or ""
    return str(getattr(name, "value", name) or "tool")


def _tool_kind_of(name: str) -> str:
    return _TOOL_KIND.get(name) or _tool_kind(name)


def _tool_args(call: Any) -> dict[str, Any]:
    args = getattr(call, "args", None)
    return args if isinstance(args, dict) else {}


# --------------------------------------------------------------------------- #
#  the client
# --------------------------------------------------------------------------- #

class AgySdkClient(AcpClient):
    """One agy session driven in-process by the SDK, wearing AcpClient's face.

    The SDK is async; the client keeps a private event loop on a daemon thread
    so one ``Agent`` (and the harness process it runs) lives across turns, as
    the bridge keeps one ``agy`` process per session."""

    def __init__(
        self,
        *,
        cwd: str | Path,
        sdk: Sdk,
        api_key: str,
        mode: str = "agent",
        model: Optional[str] = None,
        permission: str = ALLOW,
        on_event: Optional[EventCallback] = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        super().__init__(
            cwd=cwd,
            argv=[SDK_MODULE],  # nothing is spawned from it; AcpClient wants one
            mode=mode,
            model=resolved_model_id(model),
            permission=permission,
            on_event=on_event,
            request_timeout=request_timeout,
            login_hint=KEY_HINT,
        )
        self._sdk = sdk
        self._api_key = api_key
        self._sid = f"agy-sdk-{next(_SESSION_SEQ)}"
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._agent: Any = None
        self._posture: Optional[str] = None
        self._posture_fresh = False
        self._save_dir: Optional[str] = None
        self.conversation_id: Optional[str] = None

    # --- lifecycle ----------------------------------------------------------

    def start(self) -> "AgySdkClient":
        """Open the ``Agent`` (idempotent — ``with`` after a start reuses it).
        A failure closes everything and raises."""
        if self._agent is not None:
            return self
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="xlii-agy-sdk", daemon=True)
        self._thread.start()
        self._save_dir = tempfile.mkdtemp(prefix="xlii-agy-sdk-")
        try:
            posture = self._ask_posture()
            self._open(posture, conversation_id=None)
            # The first turn rides this answer; later turns ask again, as the
            # bridge asks once a turn.
            self._posture_fresh = True
        except BaseException:
            self.close()
            raise
        return self

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        agent, self._agent = self._agent, None
        if agent is not None and self._loop is not None:
            with contextlib.suppress(Exception):
                self._call(agent.__aexit__(None, None, None), _CLOSE_TIMEOUT_S)
        loop, self._loop = self._loop, None
        if loop is not None:
            loop.call_soon_threadsafe(loop.stop)
            if self._thread is not None:
                self._thread.join(timeout=5)
            with contextlib.suppress(Exception):
                loop.close()
        if self._save_dir:
            shutil.rmtree(self._save_dir, ignore_errors=True)
            self._save_dir = None

    @property
    def posture(self) -> Optional[str]:
        """READ or WORK — the tools the live Agent was opened with."""
        return self._posture

    # --- protocol steps -----------------------------------------------------

    def new_session(self, mcp_servers: list[dict[str, Any]] | None = None) -> str:
        del mcp_servers  # the posture enables no MCP server
        if self._agent is None:
            raise AcpError("agy sdk session not started")
        self.session_id = self._sid
        self.current_mode_id = self.mode
        self.current_model_id = self.model
        return self.session_id

    def set_mode(self, mode_id: str) -> None:
        self.current_mode_id = mode_id
        self.mode = mode_id

    def prompt(self, text: str, timeout: float | None = None) -> AcpResult:
        # Every turn spends the Gemini API key: the house meter is read each
        # turn, as every other Gemini caller reads it each request.
        _assert_live("Gemini API turn")
        if not self.session_id:
            raise AcpError("no active session; call new_session() first")
        posture = self._posture if self._posture_fresh else self._ask_posture()
        self._posture_fresh = False
        # None: a reopen that failed last turn, or a harness _halt closed.
        if self._agent is None or posture != self._posture:
            self._reopen(posture)
        if self.mode == "ask":
            text = ASK_MODE_PREFIX + text
        self._result = AcpResult()
        try:
            stop = self._call(self._turn(text), timeout if timeout is not None else self.request_timeout)
        finally:
            res = self._result
            self._result = None
        res.stop_reason = stop
        return res

    # --- internals ------------------------------------------------------------

    def _ask_posture(self) -> str:
        """READ for plan/ask; for agent, the bridge's permission question,
        answered by AcpClient's own policy (``--reject`` → READ)."""
        if self.mode in ("plan", "ask"):
            return READ
        perm = self._handle_permission(agent_mode_permission_request(self._sid))
        return WORK if agent_mode_allowed(perm) else READ

    def _call(self, coro: Any, timeout: float) -> Any:
        loop = self._loop
        if loop is None:
            coro.close()
            raise AcpError("agy sdk session is closed")
        settled = threading.Event()

        async def _run() -> Any:
            try:
                return await coro
            finally:
                settled.set()

        fut = asyncio.run_coroutine_threadsafe(_run(), loop)
        try:
            return fut.result(timeout=timeout)
        except TimeoutError as e:
            fut.cancel()
            # A cancelled turn halts the harness on its way out (_halt); the
            # timeout is reported once that is done, so the session's next
            # turn never races the cleanup of this one.
            settled.wait(2 * _HALT_TIMEOUT_S + _CLOSE_TIMEOUT_S + 5.0)
            raise AcpError(f"agy sdk turn timed out after {timeout:.0f}s") from e
        except AcpError:
            raise
        except Exception as e:  # SDK errors come back as the turn's error, key masked
            raise AcpError(f"agy sdk: {type(e).__name__}: {_scrub(str(e), self._api_key, 300)}") from None

    def _open(self, posture: str, *, conversation_id: Optional[str]) -> None:
        cfg = build_config(
            self._sdk,
            cwd=self.cwd,
            model=self.model,
            posture=posture,
            api_key=self._api_key,
            save_dir=self._save_dir,
            conversation_id=conversation_id,
        )
        agent = self._sdk.root.Agent(cfg)
        self._call(agent.__aenter__(), _OPEN_TIMEOUT_S)
        self._agent = agent
        self._posture = posture

    def _reopen(self, posture: str) -> None:
        cid = self._live_conversation_id()
        old, self._agent = self._agent, None
        if old is not None:
            with contextlib.suppress(Exception):
                self._call(old.__aexit__(None, None, None), _CLOSE_TIMEOUT_S)
        self._open(posture, conversation_id=cid if cid and _RESUMABLE_ID.match(cid) else None)

    def _live_conversation_id(self) -> Optional[str]:
        agent = self._agent
        cid = getattr(agent, "conversation_id", None) if agent is not None else None
        return str(cid) if cid else self.conversation_id

    def _emit(self, update: dict[str, Any]) -> None:
        self._handle_notification({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": self.session_id, "update": update},
        })

    def _emit_text(self, kind: str, text: str) -> None:
        if text:
            self._emit({"sessionUpdate": kind, "content": {"type": "text", "text": text}})

    async def _turn(self, text: str) -> str:
        T = self._sdk.types
        agent = self._agent
        start = len(agent.conversation.history)
        calls: dict[str, Any] = {}
        try:
            # A cancel can land in chat() too: its send() drains a turn the
            # harness is still running before it sends this one.
            response = await agent.chat(text)
            async for chunk in response.chunks:
                if isinstance(chunk, T.Thought):
                    self._emit_text("agent_thought_chunk", chunk.text)
                elif isinstance(chunk, T.Text):
                    self._emit_text("agent_message_chunk", chunk.text)
                elif isinstance(chunk, T.ToolCall):
                    tc_id = str(chunk.id or chunk.step_id or f"sdk-tool-{len(calls) + 1}")
                    if tc_id in calls:
                        continue
                    calls[tc_id] = chunk
                    name = _tool_name(chunk)
                    self._emit({
                        "sessionUpdate": "tool_call",
                        "toolCallId": tc_id,
                        "title": _tool_title(name, _tool_args(chunk)),
                        "kind": _tool_kind_of(name),
                        "status": "in_progress",
                    })
        except asyncio.CancelledError:
            await self._halt(agent)
            raise

        failed = _failed_calls(T, agent.conversation.history[start:])
        for tc_id, call in calls.items():
            name = _tool_name(call)
            ok = tc_id not in failed
            update: dict[str, Any] = {
                "sessionUpdate": "tool_call_update",
                "toolCallId": tc_id,
                "status": "completed" if ok else "failed",
            }
            if ok and _tool_kind_of(name) == "write":
                path = getattr(call, "canonical_path", None) or _extract_tool_path(_tool_args(call))
                if path:
                    update["content"] = [{"path": str(path)}]
            self._emit(update)

        if self._result is not None:
            counts = usage_from_metadata(response.usage_metadata)
            if counts:
                # AcpResult.usage is the ACP draft shape the CLI bridge reports
                # too (xlii.acp_client.prompt_usage); the note is this driver's
                self._result.usage = acp_usage_of(counts)
                self._result.notes.append(usage_line(counts))
        cid = agent.conversation_id
        if cid:
            self.conversation_id = str(cid)
        return _stop_reason(response.stop_reason)

    async def _halt(self, agent: Any) -> None:
        """Stop the turn xlii stopped waiting for.

        ``ChatResponse.cancel()`` cannot: the cancelled stream marks itself
        done before re-raising (google/antigravity/types.py), and ``cancel()``
        does nothing once done. So the halt goes to the conversation —
        ``Conversation.cancel`` → ``LocalConnection.cancel`` sends the harness
        ``halt_request`` — then waits for it to go idle, so the next turn's
        ``send()`` does not drain this one (and raise its
        ``AntigravityCancelledError``). A harness that does not go idle is
        closed — its process, and any command it was running, ends — and the
        next turn reopens on the same conversation."""
        try:
            conversation = agent.conversation
            await asyncio.wait_for(conversation.cancel(), _HALT_TIMEOUT_S)
            await asyncio.wait_for(conversation.wait_for_idle(), _HALT_TIMEOUT_S)
            return
        except Exception:  # noqa: BLE001 — a halt that did not land closes the harness instead
            pass
        if self._agent is agent:
            self._agent = None
        with contextlib.suppress(Exception):
            await asyncio.wait_for(agent.__aexit__(None, None, None), _CLOSE_TIMEOUT_S)


def _failed_calls(T: Any, steps: list[Any]) -> set[str]:
    """Ids of the tool calls whose last step in *steps* ended ERROR/CANCELED."""
    bad = {T.StepStatus.ERROR, T.StepStatus.CANCELED}
    last: dict[str, bool] = {}
    for step in steps:
        for call in getattr(step, "tool_calls", None) or []:
            cid = getattr(call, "id", None)
            if cid:
                last[str(cid)] = getattr(step, "status", None) in bad
    return {cid for cid, is_bad in last.items() if is_bad}


# --------------------------------------------------------------------------- #
#  selection — the one door both session kinds use
# --------------------------------------------------------------------------- #

def open_sdk_client(
    *,
    cwd: str | Path,
    mode: str = "agent",
    model: Optional[str] = None,
    permission: str = ALLOW,
    on_event: Optional[EventCallback] = None,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    with_context: bool = False,
) -> tuple[Optional[AgySdkClient], list[str]]:
    """The owner's agy driver for one session.

    ``(None, [])`` when ``agy_driver`` is not ``sdk`` — the caller's CLI path,
    untouched. Otherwise a started :class:`AgySdkClient` (and the one-time
    notes for it), or ``(None, [fallback line])`` when the SDK cannot run this
    session — the caller then runs the agy CLI."""
    if driver_setting() != DRIVER_SDK:
        return None, []
    model_id = resolved_model_id(model)
    if not serves_model(model_id):
        return None, [fallback_line(f"it drives Gemini models only, not {model_id}")]
    try:
        _assert_live("agy sdk driver")
    except AcpError:
        # the CLI spends model tokens too: AcpClient.start refuses it on DARK
        # (security audit 2026-11 rank 9), so the note says so, not "runs on the CLI"
        return None, [f"agy sdk driver not used — {DARK_REASON}; the agy CLI is refused too"]
    try:
        sdk = load_sdk()
    except ImportError:
        return None, [fallback_line(f"{SDK_DIST} is not installed (pip install {SDK_DIST} \"xai-sdk>=1.21\")")]
    except Exception as e:  # noqa: BLE001 — a broken install is a reason, not a crash
        return None, [fallback_line(f"{SDK_DIST} failed to import ({type(e).__name__})")]
    key = gemini_key()
    if not key:
        return None, [fallback_line(f"no Gemini API key ({KEY_HINT})")]
    client = AgySdkClient(
        cwd=cwd,
        sdk=sdk,
        api_key=key,
        mode=mode,
        model=model_id,
        permission=permission,
        on_event=on_event,
        request_timeout=request_timeout,
    )
    try:
        client.start()
    except Exception as e:  # noqa: BLE001 — start() closed what it opened
        why = _scrub(str(e).removeprefix("agy sdk: "), key)
        return None, [fallback_line(f"it failed to start ({why})")]
    return client, ([MCP_LINE] if with_context else [])


def status_line() -> str:
    """The /status line under ``harness/agy`` when the owner chose the SDK
    driver; '' when the knob is unset (the block unchanged)."""
    if driver_setting() != DRIVER_SDK:
        return ""
    try:
        sdk = load_sdk()
    except Exception:  # noqa: BLE001 — missing or broken: the CLI, when its login allows
        from xlii.harness.agy_login import cli_refusal

        then = "the agy CLI is refused too (personal Google login)" if cli_refusal() else "the agy CLI runs"
        return f"  harness/agy:  driver sdk — [yellow]{SDK_DIST} not importable[/yellow]; {then}"
    key = "Gemini key stored" if gemini_key() else f"[yellow]no Gemini API key[/yellow] ({KEY_HINT})"
    return f"  harness/agy:  driver sdk ({SDK_DIST} {sdk_version(sdk)}, in-process) · {key}"
