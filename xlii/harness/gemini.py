"""Gemini CLI harness — headless ``gemini`` (cross-org delegate, google-ecosphere G4).

The prompt rides stdin (never argv): the CLI runs non-interactively when its
input is piped. ``--output-format json`` answers one object —
``{"response": …, "stats": {"models": {<id>: {"tokens": {…}}}}, "error": …}``
— read whole (it is pretty-printed over many lines), with the last-JSON-line
reader as the fallback. Ask and plan runs keep the CLI's default approval
mode, which in a headless run offers no tool that needs a yes (edits, shell);
an agent run with permission ``allow`` passes ``--approval-mode yolo`` (the
owner's own ``/delegate``, as claude's and codex's agent runs). The CLI's yolo
mode may start its container sandbox, which wants docker or podman; a run
that fails for want of one says so (:data:`SANDBOX_NOTE`). The CLI's own
switch to run yolo without the sandbox is the owner's choice — xlii never
passes it. Flags as the author knew the CLI in late 2025 — verify against
``gemini --help`` on the first live run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

from xlii.harness.base import HarnessResult, normalize_token_usage, parse_json_stdout
from xlii.harness.brief import HarnessBrief
from xlii.job_asks import agent_env

name = "gemini"
tier = "cross_org"
default_model = "gemini-3.8-flash"
DEFAULT_TIMEOUT_S = 600
INSTALL_HINT = "npm install -g @google/gemini-cli"
AUTH_HINT = "GEMINI_API_KEY or gemini login (Google sign-in)"
SANDBOX_NOTE = ("the gemini CLI's yolo (agent) mode may want docker or podman for its "
                "sandbox — install one, or run without the sandbox by your own choice "
                "(see the GUIDE's gemini harness note); xlii does not turn it off")
_SANDBOX_WORDS = ("sandbox", "docker", "podman")


def resolve_gemini_cli() -> str | None:
    override = os.environ.get("XLII_GEMINI_BIN")
    if override:
        return override if os.path.exists(override) else None
    return shutil.which("gemini")


def available() -> tuple[bool, str]:
    cli = resolve_gemini_cli()
    if cli:
        return True, cli
    return False, AUTH_HINT


def _mode_prefix(mode: str) -> str:
    if mode == "plan":
        return "Plan mode: propose steps and diffs only; do not edit files.\n\n"
    if mode == "ask":
        return "Ask mode: read-only investigation; do not edit files.\n\n"
    return ""


def command(cli: str, model: str, *, mode: str, permission: str) -> list[str]:
    """The argv for one headless run (the prompt is NOT in it)."""
    cmd = [cli, "--output-format", "json", "-m", model]
    if mode == "agent" and permission != "reject":
        cmd += ["--approval-mode", "yolo"]
    return cmd


def parse_output(stdout: str, stderr: str, returncode: int) -> tuple[str, dict[str, Any], str | None]:
    """``(text, usage, error)`` from the CLI's JSON answer."""
    out = (stdout or "").strip()
    start = out.find("{")
    if start >= 0:
        try:
            obj = json.loads(out[start:])
        except ValueError:
            obj = None
        if isinstance(obj, dict) and ("response" in obj or "error" in obj):
            err = obj.get("error")
            if err:
                detail = err.get("message") if isinstance(err, dict) else err
                return "", {}, str(detail or "error")[:200]
            return str(obj.get("response") or ""), _usage(obj.get("stats")), None
    return parse_json_stdout(stdout, stderr, returncode)


def _usage(stats: Any) -> dict[str, int]:
    """Prompt and output tokens summed over the models the run used
    (thinking counts as output)."""
    tin = tout = 0
    models = (stats or {}).get("models") if isinstance(stats, dict) else None
    for entry in (models or {}).values():
        tokens = entry.get("tokens") if isinstance(entry, dict) else None
        if not isinstance(tokens, dict):
            continue
        try:
            tin += int(tokens.get("prompt") or 0)
            tout += int(tokens.get("candidates") or 0) + int(tokens.get("thoughts") or 0)
        except (TypeError, ValueError):
            continue
    return {"input_tokens": tin, "output_tokens": tout}


def run_ask(
    brief: HarnessBrief,
    *,
    model: str | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    mode: str = "ask",
    permission: str = "allow",
) -> HarnessResult:
    model = model or default_model
    cli = resolve_gemini_cli()
    if cli is None:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"gemini CLI not found (install: {INSTALL_HINT})",
        )

    prompt = _mode_prefix(mode) + brief.render_prompt()
    cwd = str(brief.project_root) if brief.project_root else None
    try:
        proc = subprocess.run(
            command(cli, model, mode=mode, permission=permission),
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
            env=agent_env("gemini"),   # a harness is never the owner (durable-jobs J3)
        )
    except subprocess.TimeoutExpired:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"gemini harness timed out after {timeout_s}s",
        )
    except OSError as e:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"gemini harness failed to launch: {type(e).__name__}",
            raw=str(e),
        )

    raw = (proc.stdout or "") + (proc.stderr or "")
    text, usage, err = parse_output(proc.stdout, proc.stderr, proc.returncode)
    if err is not None:
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"gemini harness unavailable: {err}"
                  + (f" — {SANDBOX_NOTE}" if any(w in raw.lower() for w in _SANDBOX_WORDS) else ""),
            raw=raw,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or text.strip() or f"exit {proc.returncode}"
        note = ""
        if any(w in raw.lower() for w in _SANDBOX_WORDS):
            note = f" — {SANDBOX_NOTE}"
        return HarnessResult(
            text="",
            model=model,
            harness=name,
            tier=brief.tier or tier,
            error=f"gemini harness failed: {detail[:200]}{note}",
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
