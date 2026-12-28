"""Google Antigravity CLI (``agy``) ACP bridge — JSON-RPC 2.0 over stdio.

``cursor-agent``, ``claude``, and ``grok`` expose native ACP servers on stdio;
``agy`` instead exposes a multi-turn NDJSON streaming protocol via
``agy --input-format stream-json --output-format stream-json``. This module is
the ACP agent half spawned by :func:`xlii.harness.acp_session.resolve_acp_argv`
as ``python -m xlii.agy_acp --cli <agy>``:

- Speaks newline-delimited JSON-RPC 2.0 ACP on stdin/stdout (the inverse of
  :mod:`xlii.acp_client`).
- Manages a persistent ``agy --input-format stream-json --output-format
  stream-json`` child process per ACP session so multi-turn ``@name`` sessions
  and foreground ``/agy on`` mode keep live conversation state across turns.
- When ``session/set_mode`` or ``session/set_model`` changes the session's mode
  or model between turns, respawns ``agy`` with ``--conversation <id>`` so the
  same conversation continues under the new flags.
- Maps ``agy`` ``step_update`` events (``agent_response`` text deltas and
  ``tool`` lifecycle updates) to ACP ``session/update`` notifications
  (``agent_message_chunk``, ``tool_call``, ``tool_call_update`` with touched
  file paths).
- Forwards the model's thinking as ``agent_thought_chunk`` notifications
  (antigravity A0) — never as answer text: a step's ``thinking_delta``, its
  ``thinking`` text (only what extends what this step already sent, so a
  cumulative field is not repeated), and the ``text_delta`` of a step whose
  ``step_type`` is ``thinking`` / ``thought``. The field names are agy's own
  ``StepUpdate`` (``GetThinking`` / ``GetThinkingDelta`` beside
  ``GetTextDelta`` in the agy build of 2026-10-28); the first live run
  verifies the stream-json spelling.
- Keeps the turn's token usage instead of dropping it: the ``result`` event's
  ``usage`` (``input_tokens``, ``output_tokens``, ``cache_read_tokens``,
  ``total_tokens``, ``thinking_tokens`` where sent — agy's changelog names
  ``cache_read_tokens`` on the json / stream-json usage object) is added to
  the session's totals and notes, and rides the ``session/prompt`` answer as
  ``usage`` in the ACP draft shape (``totalTokens``, ``inputTokens``,
  ``outputTokens``, ``thoughtTokens``, ``cachedReadTokens``;
  agentclientprotocol.com/rfds/end-turn-token-usage, a draft — a client that
  does not know it ignores it).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, TextIO

from xlii import __version__
from xlii.acp_client import ACP_PROTOCOL_VERSION
from xlii.job_asks import agent_env

# Google's top tier (owner 2026-11-22: the conductor's agy lane runs "its top
# tier models"; Google's own table puts gemini-4-neon-xhigh at the top).
DEFAULT_AGY_MODEL = "gemini-4-neon-xhigh"

# Models advertised by `agy models` (read live 2026-11-22, agy on the desk),
# with friendly base aliases so `--model gemini-4-neon` or
# `--model claude-sonnet-5-5` resolves cleanly through
# AcpClient._resolve_model_id: the family's top level wears the base name
# (xhigh for Neon and Hydrogen, high for the rest).
AGY_AVAILABLE_MODELS: tuple[dict[str, str], ...] = (
    {"modelId": "gemini-4-neon-xhigh", "name": "gemini-4-neon"},
    {"modelId": "gemini-4-neon-high", "name": "gemini-4-neon-high"},
    {"modelId": "gemini-4-neon-medium", "name": "gemini-4-neon-medium"},
    {"modelId": "gemini-4-neon-low", "name": "gemini-4-neon-low"},
    {"modelId": "gemini-4-carbon-high", "name": "gemini-4-carbon"},
    {"modelId": "gemini-4-carbon-medium", "name": "gemini-4-carbon-medium"},
    {"modelId": "gemini-4-carbon-low", "name": "gemini-4-carbon-low"},
    {"modelId": "gemini-4-argon-high", "name": "gemini-4-argon"},
    {"modelId": "gemini-4-argon-medium", "name": "gemini-4-argon-medium"},
    {"modelId": "gemini-4-argon-low", "name": "gemini-4-argon-low"},
    {"modelId": "gemini-4-hydrogen-xhigh", "name": "gemini-4-hydrogen"},
    {"modelId": "gemini-4-hydrogen-high", "name": "gemini-4-hydrogen-high"},
    {"modelId": "gemini-4-hydrogen-medium", "name": "gemini-4-hydrogen-medium"},
    {"modelId": "gemini-4-hydrogen-low", "name": "gemini-4-hydrogen-low"},
    {"modelId": "gemini-pro-orchestrator-neon", "name": "gemini-pro-orchestrator-neon"},
    {"modelId": "gemini-pro-orchestrator", "name": "gemini-pro-orchestrator"},
    {"modelId": "gemini-pro-orchestrator-argon", "name": "gemini-pro-orchestrator-argon"},
    {"modelId": "gemini-3.8-flash-high", "name": "gemini-3.8-flash"},
    {"modelId": "gemini-3.8-flash-medium", "name": "gemini-3.8-flash-medium"},
    {"modelId": "gemini-3.8-flash-low", "name": "gemini-3.8-flash-low"},
    {"modelId": "claude-opus-5-5-high", "name": "claude-opus-5-5"},
    {"modelId": "claude-opus-5-5-medium", "name": "claude-opus-5-5-medium"},
    {"modelId": "claude-opus-5-5-low", "name": "claude-opus-5-5-low"},
    {"modelId": "claude-sonnet-5-5-high", "name": "claude-sonnet-5-5"},
    {"modelId": "claude-sonnet-5-5-medium", "name": "claude-sonnet-5-5-medium"},
    {"modelId": "claude-sonnet-5-5-low", "name": "claude-sonnet-5-5-low"},
    {"modelId": "gpt-oss-120b-medium", "name": "gpt-oss-120b"},
)

# An ``ask``-mode turn opens with this line, on either driver (the CLI bridge
# here, the in-process SDK driver in xlii.harness.agy_sdk).
ASK_MODE_PREFIX = "Ask mode: read-only investigation; do not edit files.\n\n"

_WRITE_TOOLS = frozenset({
    "write_file",
    "write_to_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
    "sed_file",
    "create_file",
})

_READ_TOOLS = frozenset({
    "read_file",
    "view_file_outline",
    "view_code_item",
    "find_by_name",
    "grep_search",
    "list_dir",
})

_EXEC_TOOLS = frozenset({
    "run_command",
    "bash",
    "send_command_input",
})

# A step whose whole text is the model's thinking, not its answer.
_THOUGHT_STEP_TYPES = frozenset({"thinking", "thought"})
# agy's usage object → (our name, its spellings), first one present wins.
_USAGE_FIELDS = (
    ("input", ("input_tokens", "inputTokens", "prompt_tokens")),
    ("output", ("output_tokens", "outputTokens", "completion_tokens")),
    ("cached", ("cache_read_tokens", "cached_tokens", "cachedReadTokens")),
    ("thoughts", ("thinking_tokens", "thoughts_tokens", "thoughtTokens")),
    ("total", ("total_tokens", "totalTokens")),
)


def resolve_agy_cli(override: str | None = None) -> str | None:
    """Resolve the ``agy`` executable from explicit arg, ``XLII_AGY_BIN``, or PATH."""
    if override:
        return override if os.path.exists(override) else None
    env_bin = os.environ.get("XLII_AGY_BIN")
    if env_bin:
        return env_bin if os.path.exists(env_bin) else None
    return shutil.which("agy")


def _tool_kind(tool_name: str) -> str:
    low = (tool_name or "").lower()
    if low in _WRITE_TOOLS or "write" in low or "edit" in low or "replace" in low:
        return "write"
    if low in _READ_TOOLS or "read" in low or "grep" in low or "find" in low or "list" in low:
        return "read"
    if low in _EXEC_TOOLS or "command" in low or "bash" in low:
        return "execute"
    return "other"


def _extract_tool_path(params: dict[str, Any]) -> str | None:
    for key in ("Path", "TargetFile", "path", "file_path", "target_file", "DirectoryPath"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _tool_title(tool_name: str, params: dict[str, Any]) -> str:
    path = _extract_tool_path(params)
    if path:
        return f"{tool_name} {path}"
    cmd = params.get("CommandLine") or params.get("command")
    if isinstance(cmd, str) and cmd.strip():
        snippet = cmd.strip().splitlines()[0][:60]
        return f"{tool_name}: {snippet}"
    return tool_name or "tool"


def usage_counts(raw: Any) -> dict[str, int]:
    """agy's usage object → ``{input, output, cached, thoughts, total}`` (the
    counts it carries; ``total`` filled from input + output when absent), or
    ``{}`` for no usage."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for name, keys in _USAGE_FIELDS:
        for key in keys:
            val = raw.get(key)
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                continue
            out[name] = max(0, int(val))
            break
    if not out:
        return {}
    out.setdefault("total", out.get("input", 0) + out.get("output", 0))
    return out


def acp_usage(counts: dict[str, int]) -> dict[str, int]:
    """Counts → the ACP draft ``usage`` shape (end-turn-token-usage RFD):
    ``totalTokens``, ``inputTokens``, ``outputTokens`` always; the cached and
    thought counts only when agy named them."""
    out = {
        "totalTokens": counts.get("total", 0),
        "inputTokens": counts.get("input", 0),
        "outputTokens": counts.get("output", 0),
    }
    if "thoughts" in counts:
        out["thoughtTokens"] = counts["thoughts"]
    if "cached" in counts:
        out["cachedReadTokens"] = counts["cached"]
    return out


def usage_note(counts: dict[str, int]) -> str:
    """One dry line for a turn's usage."""
    bits = [f"{counts.get('input', 0):,} in", f"{counts.get('output', 0):,} out"]
    if "cached" in counts:
        bits.append(f"{counts['cached']:,} cached")
    if "thoughts" in counts:
        bits.append(f"{counts['thoughts']:,} thinking")
    return "agy usage: " + " · ".join(bits)


def agent_mode_permission_request(session_id: str) -> dict[str, Any]:
    """The ``session/request_permission`` params an ``agent``-mode turn asks
    with before ``agy`` may edit the workspace and run commands. The in-process
    SDK driver (:mod:`xlii.harness.agy_sdk`) asks the same question, so both
    drivers answer to one permission posture."""
    return {
        "sessionId": session_id,
        "toolCall": {
            "toolCallId": "agy-agent-mode",
            "title": "agy agent mode (workspace edits & commands)",
        },
        "options": [
            {"optionId": "allow-1", "kind": "allow_once", "name": "Allow"},
            {"optionId": "reject-1", "kind": "reject_once", "name": "Reject"},
        ],
    }


def agent_mode_allowed(perm: dict[str, Any]) -> bool:
    """True when a ``session/request_permission`` reply picked an allow option."""
    picked = ((perm.get("outcome") or {}).get("optionId") or "").lower()
    return "allow" in picked


def build_agy_stream_argv(
    cli: str,
    *,
    agy_mode: str,
    model: str | None,
    conversation_id: str | None = None,
) -> list[str]:
    """Construct the ``agy`` argv for multi-turn ``stream-json`` mode.

    Note: ``-p`` must NOT be passed alongside ``--input-format stream-json`` —
    in ``agy``'s flag parser ``-p`` takes a string argument and would consume
    the next flag token. ``--input-format stream-json --output-format
    stream-json`` enters non-interactive multi-turn print mode on its own.
    """
    argv = [
        cli,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--mode",
        agy_mode,
    ]
    if agy_mode == "auto":
        argv.append("--dangerously-skip-permissions")
    if model:
        argv.extend(["--model", model])
    if conversation_id:
        argv.extend(["--conversation", conversation_id])
    return argv


@dataclass
class _AgySession:
    session_id: str
    cwd: str
    mode: str = "agent"
    model: str = DEFAULT_AGY_MODEL
    conversation_id: str | None = None
    proc: subprocess.Popen[str] | None = None
    spawned_agy_mode: str | None = None
    spawned_model: str | None = None
    seen_tools: set[str] = field(default_factory=set)
    # thinking text already forwarded, per step (a cumulative ``thinking``
    # field sends only what it adds)
    thought_sent: dict[str, str] = field(default_factory=dict)
    # token usage: the session's running totals, the last turn's counts, and
    # one note line per turn that reported usage
    usage: dict[str, int] = field(default_factory=dict)
    last_usage: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def close_proc(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


class AgyAcpAgent:
    """ACP JSON-RPC 2.0 stdio server bridging :class:`AcpClient` to ``agy``."""

    def __init__(
        self,
        *,
        cli_path: str | None = None,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
        popen: Callable[..., subprocess.Popen[str]] | None = None,
    ) -> None:
        self.cli_path = cli_path or resolve_agy_cli() or "agy"
        self.stdin: TextIO = stdin if stdin is not None else sys.stdin
        self.stdout: TextIO = stdout if stdout is not None else sys.stdout
        self._popen = popen or subprocess.Popen
        self._next_id = 9000
        self._seq = 0
        self._sessions: dict[str, _AgySession] = {}

    def _send(self, obj: dict[str, Any]) -> None:
        self.stdout.write(json.dumps(obj) + "\n")
        self.stdout.flush()

    def _reply(self, rid: Any, result: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "id": rid, "result": result})

    def _error(self, rid: Any, message: str, code: int = -32000) -> None:
        self._send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def _notify_update(self, session_id: str, update: dict[str, Any]) -> None:
        self._send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": session_id, "update": update},
        })

    def _call_client(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a client callback (e.g. ``session/request_permission``) and await its reply."""
        self._next_id += 1
        rid = self._next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            line = self.stdin.readline()
            if not line:
                raise RuntimeError(f"EOF on ACP stdin while awaiting {method}")
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("id") == rid:
                if "error" in msg:
                    err = msg["error"]
                    text = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                    raise RuntimeError(text)
                res = msg.get("result")
                return res if isinstance(res, dict) else {}
            self._handle(msg)

    def serve(self) -> int:
        try:
            while True:
                line = self.stdin.readline()
                if not line:
                    return 0
                line = line.strip()
                if not line:
                    continue
                self._handle(json.loads(line))
        finally:
            self.close()

    def close(self) -> None:
        for sess in self._sessions.values():
            sess.close_proc()

    def _handle(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        if method is None:
            return
        try:
            if method == "initialize":
                self._reply(rid, {
                    "protocolVersion": ACP_PROTOCOL_VERSION,
                    "agentInfo": {
                        "name": "xlii-agy-acp",
                        "title": "Google Antigravity (ACP)",
                        "version": __version__,
                    },
                    "agentCapabilities": {"loadSession": True},
                    "authMethods": [],
                })
            elif method == "authenticate":
                self._reply(rid, {})
            elif method == "session/new":
                self._seq += 1
                sid = f"agy-{self._seq}"
                cwd = str(params.get("cwd") or ".")
                self._sessions[sid] = _AgySession(
                    session_id=sid,
                    cwd=cwd,
                    mode="agent",
                    model=DEFAULT_AGY_MODEL,
                )
                self._reply(rid, {
                    "sessionId": sid,
                    "modes": {
                        "currentModeId": "agent",
                        "availableModes": [
                            {"id": "agent", "name": "Agent"},
                            {"id": "plan", "name": "Plan"},
                            {"id": "ask", "name": "Ask"},
                        ],
                    },
                    "models": {
                        "currentModelId": DEFAULT_AGY_MODEL,
                        "availableModels": list(AGY_AVAILABLE_MODELS),
                    },
                })
            elif method == "session/load":
                sid = str(params.get("sessionId") or f"agy-{self._seq + 1}")
                cwd = str(params.get("cwd") or ".")
                conv_id = str(params.get("conversationId") or "") or None
                if sid not in self._sessions:
                    self._sessions[sid] = _AgySession(
                        session_id=sid,
                        cwd=cwd,
                        mode="agent",
                        model=DEFAULT_AGY_MODEL,
                        conversation_id=conv_id,
                    )
                self._reply(rid, {"sessionId": sid})
            elif method == "session/set_mode":
                sess = self._sessions.get(str(params.get("sessionId") or ""))
                mode = str(params.get("modeId") or "")
                if sess is None or mode not in ("agent", "plan", "ask"):
                    self._error(rid, f"invalid session or mode: {mode!r}")
                    return
                sess.mode = mode
                self._reply(rid, {"currentModeId": mode})
            elif method == "session/set_model":
                sess = self._sessions.get(str(params.get("sessionId") or ""))
                model = str(params.get("modelId") or "").strip()
                if sess is None or not model:
                    self._error(rid, f"invalid session or model: {model!r}")
                    return
                sess.model = model
                self._reply(rid, {"currentModelId": model})
            elif method == "session/prompt":
                sess = self._sessions.get(str(params.get("sessionId") or ""))
                if sess is None:
                    self._error(rid, "unknown sessionId")
                    return
                blocks = params.get("prompt") or []
                text = "\n".join(
                    str(b.get("text", ""))
                    for b in blocks
                    if isinstance(b, dict) and b.get("type") == "text"
                )
                stop = self._run_prompt(sess, text)
                reply: dict[str, Any] = {"stopReason": stop}
                if sess.last_usage:
                    reply["usage"] = acp_usage(sess.last_usage)
                self._reply(rid, reply)
            elif rid is not None:
                self._error(rid, f"method not found: {method}", code=-32601)
        except Exception as e:
            if rid is not None:
                self._error(rid, str(e))

    def _effective_agy_mode(self, sess: _AgySession) -> str:
        """Determine the ``agy --mode`` flag (``auto`` vs ``plan``) for this turn.

        In ``plan`` or ``ask`` mode, ``agy`` always runs in read-only ``plan``
        mode. In ``agent`` mode, we ask the ACP client for permission so
        ``permission="reject"`` (``--reject``) downgrades the turn to ``plan``
        mode without editing files.
        """
        if sess.mode in ("plan", "ask"):
            return "plan"
        perm = self._call_client(
            "session/request_permission", agent_mode_permission_request(sess.session_id)
        )
        if agent_mode_allowed(perm):
            return "auto"
        return "plan"

    def _ensure_proc(self, sess: _AgySession, agy_mode: str) -> subprocess.Popen[str]:
        """Return a live ``agy`` stream-json process matching *(agy_mode, sess.model)*."""
        if (
            sess.proc is not None
            and sess.proc.poll() is None
            and sess.spawned_agy_mode == agy_mode
            and sess.spawned_model == sess.model
        ):
            return sess.proc

        sess.close_proc()
        # Never on a personal Google login (speak-easy #18): this bridge also
        # runs on its own (python -m xlii.agy_acp), past resolve_acp_argv's check.
        from xlii.harness.agy_login import cli_refusal

        refusal = cli_refusal()
        if refusal:
            raise RuntimeError(refusal)
        argv = build_agy_stream_argv(
            self.cli_path,
            agy_mode=agy_mode,
            model=sess.model,
            conversation_id=sess.conversation_id,
        )
        try:
            proc = self._popen(
                argv,
                cwd=sess.cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=agent_env("agy"),
            )
        except OSError as e:
            raise RuntimeError(f"agy CLI failed to launch ({self.cli_path}): {e}") from e

        sess.proc = proc
        sess.spawned_agy_mode = agy_mode
        sess.spawned_model = sess.model
        return proc

    def _run_prompt(self, sess: _AgySession, text: str) -> str:
        agy_mode = self._effective_agy_mode(sess)
        prompt_text = text
        if sess.mode == "ask":
            prompt_text = ASK_MODE_PREFIX + text

        proc = self._ensure_proc(sess, agy_mode)
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("agy subprocess missing stdio pipes")
        sess.last_usage = {}
        sess.thought_sent = {}

        msg_line = json.dumps({"event": "user", "message": {"content": prompt_text}}) + "\n"
        try:
            proc.stdin.write(msg_line)
            proc.stdin.flush()
        except OSError as e:
            sess.close_proc()
            raise RuntimeError(f"failed writing prompt to agy stdin: {e}") from e

        emitted_text = False
        while True:
            raw_line = proc.stdout.readline()
            if not raw_line:
                stderr_tail = ""
                if proc.stderr is not None:
                    try:
                        stderr_tail = (proc.stderr.read() or "").strip()[-400:]
                    except Exception:
                        stderr_tail = ""
                rc = proc.poll()
                sess.close_proc()
                detail = stderr_tail or f"exit {rc}"
                raise RuntimeError(f"agy stream ended before result ({detail})")

            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue

            kind = ev.get("event")
            if kind == "init":
                cid = ev.get("conversation_id")
                if isinstance(cid, str) and cid:
                    sess.conversation_id = cid
            elif kind == "step_update":
                step = ev.get("step_update")
                if isinstance(step, dict):
                    if self._handle_step_update(sess, step):
                        emitted_text = True
            elif kind == "result":
                res = ev.get("result")
                if not isinstance(res, dict):
                    res = {}
                cid = res.get("conversation_id")
                if isinstance(cid, str) and cid:
                    sess.conversation_id = cid
                self._note_usage(sess, res.get("usage") if "usage" in res else ev.get("usage"))
                status = str(res.get("status") or "").upper()
                err_msg = res.get("error")
                if status == "ERROR" or err_msg:
                    raise RuntimeError(str(err_msg or "agy turn returned status ERROR"))
                response_text = res.get("response")
                if not emitted_text and isinstance(response_text, str) and response_text:
                    self._notify_update(sess.session_id, {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": response_text},
                    })
                return "end_turn"

    def _note_usage(self, sess: _AgySession, raw: Any) -> None:
        """Keep a turn's usage: the session's totals, the turn's counts and a
        note line — never dropped."""
        counts = usage_counts(raw)
        if not counts:
            return
        sess.last_usage = counts
        for name, n in counts.items():
            sess.usage[name] = sess.usage.get(name, 0) + n
        sess.notes.append(usage_note(counts))

    def _thought(self, sess: _AgySession, text: str) -> None:
        self._notify_update(sess.session_id, {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": text},
        })

    def _forward_thinking(self, sess: _AgySession, step: dict[str, Any], step_key: str) -> None:
        """A step's thinking → ``agent_thought_chunk``: ``thinking_delta`` as
        it comes; ``thinking`` only past what this step already sent."""
        delta = step.get("thinking_delta")
        if isinstance(delta, str) and delta:
            self._thought(sess, delta)
            sess.thought_sent[step_key] = sess.thought_sent.get(step_key, "") + delta
            return
        whole = step.get("thinking")
        if not isinstance(whole, str) or not whole:
            return
        sent = sess.thought_sent.get(step_key, "")
        new = whole[len(sent):] if sent and whole.startswith(sent) else whole
        if whole == sent or not new:
            return
        self._thought(sess, new)
        sess.thought_sent[step_key] = whole if whole.startswith(sent) else sent + whole

    def _handle_step_update(self, sess: _AgySession, step: dict[str, Any]) -> bool:
        """Translate one ``agy`` ``step_update`` into ACP ``session/update`` events.

        Returns True when non-empty assistant text was emitted.
        """
        cid = step.get("conversation_id")
        if isinstance(cid, str) and cid:
            sess.conversation_id = cid

        step_type = str(step.get("step_type") or "")
        state = str(step.get("state") or "").upper()
        step_index = step.get("step_index")
        step_key = f"{step_index}" if step_index is not None else step_type

        self._forward_thinking(sess, step, step_key)
        emitted = False
        delta = step.get("text_delta")
        if isinstance(delta, str) and delta:
            if step_type.lower() in _THOUGHT_STEP_TYPES:
                self._thought(sess, delta)   # a thinking step's text is never the answer
            else:
                self._notify_update(sess.session_id, {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": delta},
                })
                emitted = True

        if step_type == "tool":
            tool_info = step.get("tool_info")
            if not isinstance(tool_info, dict):
                tool_info = {}
            tool_name = str(step.get("tool_name") or tool_info.get("name") or "tool")
            params = tool_info.get("parameters")
            if not isinstance(params, dict):
                params = {}
            tc_id = f"step-{step_index}" if step_index is not None else f"tool-{tool_name}"
            kind = _tool_kind(tool_name)
            title = _tool_title(tool_name, params)

            if tc_id not in sess.seen_tools:
                sess.seen_tools.add(tc_id)
                self._notify_update(sess.session_id, {
                    "sessionUpdate": "tool_call",
                    "toolCallId": tc_id,
                    "title": title,
                    "kind": kind,
                    "status": "in_progress",
                })

            if state in ("DONE", "ERROR", "FAILED", "CANCELLED"):
                update_payload: dict[str, Any] = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": tc_id,
                    "status": "completed" if state == "DONE" else "failed",
                }
                if state == "DONE" and kind == "write":
                    path = _extract_tool_path(params)
                    if path:
                        update_payload["content"] = [{"path": path}]
                self._notify_update(sess.session_id, update_payload)

        return emitted


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m xlii.agy_acp", description=__doc__)
    ap.add_argument("--cli", default=None, help="Path to the agy executable.")
    args = ap.parse_args(argv)
    return AgyAcpAgent(cli_path=args.cli).serve()


if __name__ == "__main__":
    raise SystemExit(main())
