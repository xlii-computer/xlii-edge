"""Meta Muse as an ACP agent — xlii's own bridge (2026-10-21).

The other ACP harnesses are external agent CLIs xlii spawns
(``cursor-agent acp``, ``grok agent stdio``, ``claude-code-acp``). Meta Muse
Spark ships no such CLI — it is an API model — so xlii ships the agent
half itself: this module speaks ACP (newline-delimited JSON-RPC 2.0 over
stdio, the inverse of :mod:`xlii.acp_client`) and drives the
``meta-muse`` gig backend (:mod:`xlii.chat_backend`) as its brain.

Run it with ``python -m xlii.muse_acp`` (what
:func:`xlii.harness.acp_session.resolve_acp_argv` spawns). Stdout is the
protocol — every human message goes to stderr.

The agent's hands are the ACP client's own callbacks, exactly as with
Cursor: ``read_file`` rides ``fs/read_text_file`` and ``write_file``
asks ``session/request_permission`` first, then rides
``fs/write_text_file`` — so the client's mode/permission policy
(ask/plan read-only, reject, workspace jail in ``AcpClient._safe_path``)
is the write gate, not this module's say-so. In ask/plan mode the write
tool is not offered at all. A turn runs at most ``MAX_TOOL_ROUNDS``
model rounds, then stops.
"""

from __future__ import annotations

import json
import sys
import uuid
from typing import Any, Optional

PROVIDER = "meta-muse"
DEFAULT_MODEL = "muse-spark-1.3"
MAX_TOOL_ROUNDS = 8

_TOOLS_AGENT = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file in the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a text file in the workspace (asks permission first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
]
_TOOLS_READONLY = _TOOLS_AGENT[:1]

_MODE_PREFIX = {
    "ask": "Ask mode: read-only investigation; do not propose edits.\n\n",
    "plan": "Plan mode: propose steps and diffs only; do not edit files.\n\n",
}


class MuseAcpError(RuntimeError):
    """A bridge failure whose message names the fix."""


def make_backend(model: Optional[str] = None):
    """The Muse brain for this bridge: the configured ``meta-muse`` gig
    row when one exists (its model/base URL win), else the preset itself
    keyed straight from the vault/environment. Raises MuseAcpError
    naming the key when neither has one."""
    from xlii.chat_backend import GIG_PRESETS, OpenAICompatBackend, resolve_gig_key

    preset = GIG_PRESETS[PROVIDER]
    cfg = None
    try:
        from xlii.config import GlobalConfig

        cfg = GlobalConfig.load()
        from xlii.chat_backend import gig_providers, resolve_gig_backend

        if PROVIDER in gig_providers(cfg):
            from xlii.brain_posture import is_moved

            backend = resolve_gig_backend(cfg, PROVIDER)
            if model and not is_moved(backend):
                backend.model = model
            return backend
    except Exception:
        cfg = None  # no usable config: the preset below is the provider
    from xlii.brain_posture import apply_posture

    # minted here and not in resolve_gig_backend: through the same layer,
    # asked before the preset is minted (or its key looked for)
    picked = apply_posture(cfg, f"gig:{PROVIDER}")
    if picked is not None:
        return picked
    api_key = resolve_gig_key(PROVIDER, preset["api_key_env"])
    if not api_key:
        raise MuseAcpError(
            f"meta-muse: no key — store {preset['api_key_env']} on the keys:// "
            "pane (vault) or export it in the environment"
        )
    return OpenAICompatBackend(
        label=PROVIDER,
        model=model or preset["model"],
        api_key=api_key,
        base_url=preset["base_url"],
    )


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class _Session:
    def __init__(self, cwd: str) -> None:
        self.cwd = cwd
        self.mode = "agent"
        self.model = DEFAULT_MODEL
        self.messages: list[dict[str, Any]] = []


class MuseAcpAgent:
    """One stdio ACP agent process. ``backend`` is injectable for tests."""

    def __init__(self, backend: Any = None, *, stdin=None, stdout=None) -> None:
        self._backend = backend
        self._in = stdin if stdin is not None else sys.stdin
        self._out = stdout if stdout is not None else sys.stdout
        self._sessions: dict[str, _Session] = {}
        self._next_req = 9000

    # -- transport ---------------------------------------------------------
    def _send(self, obj: dict[str, Any]) -> None:
        self._out.write(json.dumps(obj) + "\n")
        self._out.flush()

    def _read(self) -> Optional[dict[str, Any]]:
        line = self._in.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            return self._read()
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return {}
        return msg if isinstance(msg, dict) else {}

    def _client_request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Ask the ACP client (fs / permission) and await its response."""
        self._next_req += 1
        rid = self._next_req
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            msg = self._read()
            if msg is None:
                raise MuseAcpError("ACP client closed the connection")
            if msg.get("id") == rid and ("result" in msg or "error" in msg):
                if "error" in msg:
                    err = msg.get("error") or {}
                    raise MuseAcpError(str(err.get("message") or "client request failed"))
                return msg.get("result") or {}
            # A request/notification from the client mid-turn: not expected
            # from AcpClient; answer unknown requests so it never hangs.
            if "method" in msg and "id" in msg:
                self._send({"jsonrpc": "2.0", "id": msg["id"],
                            "error": {"code": -32601, "message": "method not handled"}})

    def _update(self, sid: str, update: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": "session/update",
                    "params": {"sessionId": sid, "update": update}})

    # -- protocol ----------------------------------------------------------
    def serve(self) -> int:
        while True:
            msg = self._read()
            if msg is None:
                return 0
            if "method" in msg:
                self._handle(msg)

    def _handle(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        try:
            if method == "initialize":
                result = {
                    "protocolVersion": 1,
                    "agentCapabilities": {"loadSession": False},
                    "authMethods": [{"id": "meta_muse_api_key",
                                     "name": "Meta Muse API key (META_MUSE_API_KEY)"}],
                }
            elif method == "session/new":
                sid = uuid.uuid4().hex[:12]
                self._sessions[sid] = _Session(str(params.get("cwd") or ""))
                result = {
                    "sessionId": sid,
                    "modes": {"currentModeId": "agent", "availableModes": [
                        {"id": "agent", "name": "Agent"},
                        {"id": "ask", "name": "Ask"},
                        {"id": "plan", "name": "Plan"}]},
                    "models": {"currentModelId": DEFAULT_MODEL, "availableModels": [
                        {"modelId": DEFAULT_MODEL, "name": DEFAULT_MODEL}]},
                }
            elif method == "session/set_mode":
                sess = self._session(params)
                sess.mode = str(params.get("modeId") or sess.mode)
                result = {}
            elif method == "session/set_model":
                sess = self._session(params)
                sess.model = str(params.get("modelId") or sess.model)
                result = {}
            elif method == "session/prompt":
                result = {"stopReason": self._prompt(params)}
            elif rid is None:
                return  # a notification we do not consume
            else:
                raise MuseAcpError(f"method not found: {method}")
        except MuseAcpError as e:
            if rid is not None:
                self._send({"jsonrpc": "2.0", "id": rid,
                            "error": {"code": -32603, "message": str(e)}})
            return
        except Exception as e:  # a backend failure must answer, never hang the client
            if rid is not None:
                self._send({"jsonrpc": "2.0", "id": rid,
                            "error": {"code": -32603,
                                      "message": f"meta-muse turn failed: {e}"[:300]}})
            return
        if rid is not None:
            self._send({"jsonrpc": "2.0", "id": rid, "result": result})

    def _session(self, params: dict[str, Any]) -> _Session:
        sess = self._sessions.get(str(params.get("sessionId") or ""))
        if sess is None:
            raise MuseAcpError("unknown session")
        return sess

    # -- one turn ------------------------------------------------------------
    def _backend_or_raise(self, model: str):
        if self._backend is not None:
            return self._backend
        return make_backend(model)

    def _prompt(self, params: dict[str, Any]) -> str:
        sess = self._session(params)
        sid = str(params.get("sessionId"))
        text = "".join(
            str(b.get("text") or "")
            for b in (params.get("prompt") or [])
            if isinstance(b, dict) and b.get("type") == "text"
        )
        if not sess.messages:
            sess.messages.append({
                "role": "system",
                "content": "You are Meta Muse working through xlii's ACP bridge. "
                           "Use read_file/write_file for the workspace; be concise.",
            })
        sess.messages.append({"role": "user",
                              "content": _MODE_PREFIX.get(sess.mode, "") + text})
        backend = self._backend_or_raise(sess.model)
        tools = _TOOLS_AGENT if sess.mode == "agent" else _TOOLS_READONLY
        for _round in range(MAX_TOOL_ROUNDS):
            resp = backend.create(model=sess.model, messages=sess.messages, tools=tools)
            msg = _get((_get(resp, "choices") or [{}])[0], "message")
            content = _get(msg, "content") or ""
            calls = _get(msg, "tool_calls") or []
            if content:
                self._update(sid, {"sessionUpdate": "agent_message_chunk",
                                   "content": {"type": "text", "text": str(content)}})
            if not calls:
                sess.messages.append({"role": "assistant", "content": str(content)})
                return "end_turn"
            sess.messages.append({
                "role": "assistant", "content": str(content) or None,
                "tool_calls": [self._call_wire(c) for c in calls],
            })
            for c in calls:
                out = self._run_tool(sess, sid, c)
                sess.messages.append({"role": "tool",
                                      "tool_call_id": str(_get(c, "id") or ""),
                                      "content": out})
        return "max_tokens"

    @staticmethod
    def _call_wire(c: Any) -> dict[str, Any]:
        fn = _get(c, "function") or {}
        return {"id": str(_get(c, "id") or ""), "type": "function",
                "function": {"name": str(_get(fn, "name") or ""),
                             "arguments": str(_get(fn, "arguments") or "{}")}}

    def _run_tool(self, sess: _Session, sid: str, c: Any) -> str:
        fn = _get(c, "function") or {}
        name = str(_get(fn, "name") or "")
        try:
            args = json.loads(str(_get(fn, "arguments") or "{}"))
        except json.JSONDecodeError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        tcid = str(_get(c, "id") or uuid.uuid4().hex[:8])
        kind = "edit" if name == "write_file" else "read"
        self._update(sid, {"sessionUpdate": "tool_call", "toolCallId": tcid,
                           "title": name, "kind": kind, "status": "pending",
                           "rawInput": args})
        try:
            if name == "read_file":
                res = self._client_request("fs/read_text_file", {
                    "sessionId": sid, "path": str(args.get("path") or "")})
                out = str(res.get("content") or "")
            elif name == "write_file":
                if sess.mode != "agent":
                    raise MuseAcpError(f"write_file refused in {sess.mode} mode")
                perm = self._client_request("session/request_permission", {
                    "sessionId": sid, "toolCall": {"toolCallId": tcid},
                    "options": [
                        {"optionId": "allow-1", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "rej-1", "name": "Reject", "kind": "reject_once"}]})
                outcome = (perm.get("outcome") or {})
                if outcome.get("outcome") != "selected" or outcome.get("optionId") != "allow-1":
                    raise MuseAcpError("write not permitted by the client")
                self._client_request("fs/write_text_file", {
                    "sessionId": sid, "path": str(args.get("path") or ""),
                    "content": str(args.get("content") or "")})
                out = "written"
            else:
                raise MuseAcpError(f"unknown tool {name!r}")
        except MuseAcpError as e:
            self._update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": tcid,
                               "status": "failed"})
            return f"error: {e}"
        self._update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": tcid,
                           "status": "completed"})
        return out


def main() -> int:
    MuseAcpAgent().serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
