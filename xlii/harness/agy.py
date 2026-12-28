"""Google Antigravity (``agy``) harness — headless ``agy -p --output-format json``."""

from __future__ import annotations

import os
import shutil
import subprocess

from xlii.harness.agy_login import AUTH_HINT
from xlii.harness.base import HarnessResult, normalize_token_usage, parse_json_stdout
from xlii.harness.brief import HarnessBrief
from xlii.job_asks import agent_env

name = "agy"
tier = "cross_agent"
default_model = "gemini-4-neon-xhigh"
DEFAULT_TIMEOUT_S = 600


def resolve_agy_cli() -> str | None:
    override = os.environ.get("XLII_AGY_BIN")
    if override:
        return override if os.path.exists(override) else None
    return shutil.which("agy")


def available() -> tuple[bool, str]:
    cli = resolve_agy_cli()
    if cli:
        return True, cli
    return False, AUTH_HINT


def _mode_prefix(mode: str) -> str:
    if mode == "plan":
        return "Plan mode: propose a plan only; do not edit files.\n\n"
    if mode == "ask":
        return "Ask mode: read-only investigation; do not edit files.\n\n"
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
    cli = resolve_agy_cli()
    if cli is None:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error="agy CLI not found (install Google Antigravity CLI)",
        )
    from xlii.harness.agy_login import cli_refusal

    refusal = cli_refusal()  # never on a personal Google login (speak-easy #18)
    if refusal:
        return HarnessResult(text="", model=model, harness=name, tier=brief.tier or tier, error=refusal)

    prompt = _mode_prefix(mode) + brief.render_prompt()
    agy_mode = "auto" if (mode == "agent" and permission != "reject") else "plan"
    cmd = [
        cli,
        "--output-format",
        "json",
        "--mode",
        agy_mode,
        "--model",
        model,
    ]
    if agy_mode == "auto":
        cmd.append("--dangerously-skip-permissions")
    cwd = str(brief.project_root) if brief.project_root else None

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
            env=agent_env("agy"),  # a harness is never the owner (durable-jobs J3)
        )
    except subprocess.TimeoutExpired:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"agy harness timed out after {timeout_s}s",
        )
    except OSError as e:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"agy harness failed to launch: {type(e).__name__}",
            raw=str(e),
        )

    text, usage, err = parse_json_stdout(proc.stdout, proc.stderr, proc.returncode)
    tokens_in, tokens_out = normalize_token_usage(usage)
    raw = (proc.stdout or "") + (proc.stderr or "")
    if err is not None:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"agy harness unavailable: {err}",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            raw=raw,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or text.strip() or f"exit {proc.returncode}"
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"agy harness failed: {detail[:200]}",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            raw=raw,
        )
    return HarnessResult(
        text=text,
        model=model,
        harness=name,
        tier=brief.tier or tier,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        raw=raw,
    )
