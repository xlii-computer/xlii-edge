"""Codex CLI harness — headless ``codex exec``."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

from xlii.harness.base import HarnessResult, normalize_token_usage, parse_json_stdout
from xlii.harness.brief import HarnessBrief
from xlii.job_asks import agent_env

name = "codex"
tier = "cross_org"
default_model = "gpt-5.3-codex"
DEFAULT_TIMEOUT_S = 600


def resolve_codex_cli() -> str | None:
    override = os.environ.get("XLII_CODEX_BIN")
    if override:
        return override if os.path.exists(override) else None
    return shutil.which("codex")


def available() -> tuple[bool, str]:
    cli = resolve_codex_cli()
    if cli:
        return True, cli
    return False, "ChatGPT plan sign-in or OPENAI_API_KEY"


def _parse_codex_jsonl(stdout: str) -> tuple[str, dict[str, Any], str | None]:
    """Parse ``codex exec --json`` JSONL events for agent text + token usage."""
    texts: list[str] = []
    usage: dict[str, Any] = {}
    err: str | None = None
    saw_event = False
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        etype = str(ev.get("type") or "")
        if etype:
            saw_event = True
        if etype in ("item.completed", "item.updated"):
            item = ev.get("item")
            if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                t = item.get("text") or item.get("content")
                if isinstance(t, str) and t.strip():
                    texts.append(t)
        elif etype == "turn.completed":
            u = ev.get("usage")
            if isinstance(u, dict):
                usage = u
        elif etype in ("error", "turn.failed"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") if isinstance(ev.get("error"), dict) else ev.get("message")
            if msg:
                err = str(msg)
    if not saw_event:
        return "", {}, None
    return ("\n\n".join(texts).strip(), usage, err)


def _sandbox_for_mode(mode: str, *, permission: str = "allow") -> str:
    if mode in ("ask", "plan") or permission == "reject":
        return "read-only"
    return "workspace-write"


def _mode_prefix(mode: str) -> str:
    if mode == "plan":
        return (
            "You are in PLAN mode. Propose a detailed plan only — do not edit files "
            "or run destructive commands.\n\n"
        )
    if mode == "ask":
        return "You are in ASK mode. Answer from the codebase; do not edit files.\n\n"
    return ""


def run_ask(
    brief: HarnessBrief,
    *,
    model: str | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    mode: str = "ask",
    permission: str = "allow",
) -> HarnessResult:
    model = model or default_model
    cli = resolve_codex_cli()
    if cli is None:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error="codex CLI not found (install: npm i -g @openai/codex)",
        )

    prompt = _mode_prefix(mode) + brief.render_prompt()
    cmd = [
        cli,
        "--ask-for-approval",
        "never",
        "exec",
        "--json",
        "--sandbox",
        _sandbox_for_mode(mode, permission=permission),
        "--ephemeral",
        "--model",
        model,
        "-",
    ]
    cwd = str(brief.project_root) if brief.project_root else None

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
            env=agent_env("codex"),   # a harness is never the owner (durable-jobs J3)
        )
    except subprocess.TimeoutExpired:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"codex harness timed out after {timeout_s}s",
        )
    except OSError as e:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"codex harness failed to launch: {type(e).__name__}",
            raw=str(e),
        )

    raw = (proc.stdout or "") + (proc.stderr or "")
    text, usage, err = _parse_codex_jsonl(proc.stdout or "")
    if not text and not usage and err is None:
        text, usage, err = parse_json_stdout(proc.stdout, proc.stderr, proc.returncode)
    if err is None and not text.strip() and proc.stdout:
        text = proc.stdout.strip()
    if err is not None:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"codex harness unavailable: {err}",
            raw=raw,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or text.strip() or f"exit {proc.returncode}"
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"codex harness failed: {detail[:200]}",
            raw=raw,
        )
    tokens_in, tokens_out = normalize_token_usage(usage)
    return HarnessResult(
        text=text,
        model=model,
        harness=name,
        tier=brief.tier or tier,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        raw=raw,
    )
