"""Register xlii DeepContext MCP servers for external harnesses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from xlii.acp_client import (
    XLII_MCP_SERVER_NAME,
    enable_cursor_mcp,
    ensure_cursor_mcp_config,
    xlii_mcp_server_spec,
)

GROK_MCP_DIR = ".grok"
GROK_MCP_FILE = "mcp.json"
AGY_MCP_DIR = ".agents"
AGY_MCP_FILE = "mcp_config.json"
AGY_PLUGIN_REL = Path(".agents") / "plugins" / "xlii"


def export_agy_plugin(
    project_root: str | Path,
    *,
    name: str = XLII_MCP_SERVER_NAME,
    spec: dict[str, Any] | None = None,
) -> Path:
    """Export xlii as a first-class Antigravity workspace plugin bundle under
    ``<project_root>/.agents/plugins/xlii/``.

    Writes:
    - ``plugin.json`` — Antigravity plugin manifest referencing ``mcp_config.json``,
      ``hooks.json``, and ``rules/AGENTS.md``
    - ``mcp_config.json`` — ``xlii-deep-contexts`` stdio MCP server registration
    - ``hooks.json`` — ``PreToolUse`` hook on ``run_command|Bash`` invoking
      ``bash scripts/pr_gate_hook.sh``
    - ``rules/AGENTS.md`` — project ``AGENTS.md`` mirrored into the plugin's
      rules directory (or a default xlii bridge rule when ``AGENTS.md`` is absent)
    """
    from xlii import __version__

    root = Path(project_root)
    plugin_dir = root / AGY_PLUGIN_REL
    rules_dir = plugin_dir / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)

    _upsert_mcp_json(plugin_dir / "mcp_config.json", name=name, spec=spec)
    ensure_agy_mcp_config(root, name=name, spec=spec)

    hooks_payload = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "run_command|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "bash scripts/pr_gate_hook.sh",
                            "timeout": 30,
                        }
                    ],
                }
            ]
        }
    }
    (plugin_dir / "hooks.json").write_text(
        json.dumps(hooks_payload, indent=2) + "\n", encoding="utf-8"
    )

    src_agents = root / "AGENTS.md"
    if src_agents.is_file():
        rules_body = src_agents.read_text(encoding="utf-8", errors="replace")
    else:
        rules_body = (
            "# xlii Workspace Rules (Antigravity Plugin)\n\n"
            "- Attach live xlii DeepContext and project memory via the "
            f"`{name}` MCP server.\n"
            "- Run `scripts/pr_gate.sh` before `git push` or `gh pr create`.\n"
        )
    (rules_dir / "AGENTS.md").write_text(rules_body, encoding="utf-8")

    manifest_payload = {
        "name": "xlii",
        "version": __version__,
        "description": (
            "xlii DeepContext MCP server, pre-push gate hook, and workspace rules "
            "for Google Antigravity"
        ),
        "mcpConfig": "mcp_config.json",
        "hooks": "hooks.json",
        "rules": ["rules/AGENTS.md"],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8"
    )
    return plugin_dir


def _upsert_mcp_json(
    cfg_path: Path,
    *,
    name: str = XLII_MCP_SERVER_NAME,
    spec: dict[str, Any] | None = None,
) -> str:
    spec = spec or xlii_mcp_server_spec()
    data: dict[str, Any] = {}
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(errors="replace"))
        except (json.JSONDecodeError, OSError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        servers = data["mcpServers"] = {}
    if servers.get(name) == spec:
        return "present"
    existed = name in servers
    servers[name] = spec
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(data, indent=2) + "\n")
    return "updated" if existed else "added"


def ensure_grok_mcp_config(
    project_root: str | Path,
    *,
    name: str = XLII_MCP_SERVER_NAME,
    spec: dict[str, Any] | None = None,
) -> str:
    """Merge xlii DeepContext into ``<project_root>/.grok/mcp.json``."""
    return _upsert_mcp_json(
        Path(project_root) / GROK_MCP_DIR / GROK_MCP_FILE,
        name=name,
        spec=spec,
    )


def ensure_agy_mcp_config(
    project_root: str | Path,
    *,
    name: str = XLII_MCP_SERVER_NAME,
    spec: dict[str, Any] | None = None,
) -> str:
    """Merge xlii DeepContext into ``<project_root>/.agents/mcp_config.json``."""
    return _upsert_mcp_json(
        Path(project_root) / AGY_MCP_DIR / AGY_MCP_FILE,
        name=name,
        spec=spec,
    )


def build_handoff_context(state: Any, *, max_doc_chars: int = 2000, max_turns: int = 6) -> str:
    """Summarize xlii's live tab manifest into a prompt block (Vector C, Tier 2).

    The `--context` flag historically only registered the DeepContext MCP server
    (cursor/grok). This *deepens* it: it forwards the live manifest — the equipped
    role, attached docs/refs, and the recent conversation — as a text block to
    prepend to the delegate/session task, so the harness starts *where xlii is*
    even when it can't reach the MCP (claude/codex). Returns '' when there is
    nothing to hand off (a fresh, attachment-free session). Pure over REPLState
    (defensive getattr), so a partial/fake state never raises."""
    if state is None:
        return ""
    parts: list[str] = []

    role = getattr(state, "active_role", None)
    if role:
        parts.append(f"Active role: {role}")

    docs = getattr(state, "attached_docs", None) or []
    doc_blocks: list[str] = []
    for entry in docs:
        try:
            name, content = entry
        except (TypeError, ValueError):
            continue
        # Skills ride attached_docs under a `skill:` prefix; they are xlii's own
        # loadout, not handoff material — skip them (mirrors seam #7's split).
        if str(name).startswith("skill:"):
            continue
        body = content or ""
        if len(body) > max_doc_chars:
            body = body[:max_doc_chars].rstrip() + "\n…(truncated)"
        doc_blocks.append(f"### {name}\n{body}")
    if doc_blocks:
        parts.append("Attached reference docs:\n\n" + "\n\n".join(doc_blocks))

    refs = getattr(state, "attached_refs", None) or []
    ref_names = [str(n) for n, *_ in refs] if refs else []
    if ref_names:
        parts.append("Attached memory refs: " + ", ".join(ref_names))

    agent = getattr(state, "agent", None)
    history = getattr(agent, "history", None) or []
    convo: list[str] = []
    for msg in history:
        if not isinstance(msg, dict):
            continue
        who = msg.get("role")
        if who not in ("user", "assistant"):
            continue
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            snippet = content.strip()
            if len(snippet) > 800:
                snippet = snippet[:800].rstrip() + "…"
            convo.append(f"[{who}] {snippet}")
    if convo:
        parts.append("Recent xlii conversation:\n" + "\n".join(convo[-max_turns:]))

    if not parts:
        return ""
    return "## Context handed off from xlii\n\n" + "\n\n".join(parts)


def ensure_deep_context(
    project_root: str | Path,
    harness: str,
    *,
    server_name: str = XLII_MCP_SERVER_NAME,
    spec: dict[str, Any] | None = None,
) -> tuple[str, bool]:
    """Register (and when possible approve) DeepContext for ``harness``.

    Returns ``(action, approval_ok)`` where ``action`` is ``present|added|updated|skipped``.
    """
    root = Path(project_root)
    if harness == "cursor":
        action = ensure_cursor_mcp_config(root, name=server_name, spec=spec)
        approved = enable_cursor_mcp(name=server_name, cwd=root)
        return action, approved
    if harness == "grok":
        action = ensure_grok_mcp_config(root, name=server_name, spec=spec)
        # Grok Build picks up .grok/mcp.json on launch; no separate enable step.
        return action, True
    if harness == "agy":
        action = ensure_agy_mcp_config(root, name=server_name, spec=spec)
        return action, True
    return "skipped", True
