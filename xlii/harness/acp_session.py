"""Unified ACP harness sessions — Cursor, Grok Build, Claude Code.

Claude Code speaks ACP only via Zed's adapter ``claude-code-acp`` (PATH or
``XLII_CLAUDE_ACP_BIN``); xlii never spawns ``claude acp``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os
import shutil
import sys
from typing import Any, Callable

from xlii.acp_client import AcpClient, AcpError
from xlii.harness.detect import HARNESS_SPECS, resolve_binary
from xlii.harness.mcp_context import ensure_deep_context

EventCallback = Callable[[str, dict[str, Any]], None]

ACP_HARNESSES = frozenset({"cursor", "grok", "claude", "meta-muse", "agy", "kimi", "kiro"})

CLAUDE_ACP_ADAPTER = "claude-code-acp"
CLAUDE_ACP_HINT = "claude ACP needs the Zed adapter: npm i -g @zed-industries/claude-code-acp (or set XLII_CLAUDE_ACP_BIN)"

# Community adapters may register extra ACP harnesses at runtime.
_EXTRA_ACP_SUFFIX: dict[str, tuple[str, ...]] = {}


@dataclass(frozen=True)
class AcpHarnessProfile:
    """Wire format for one harness's ACP subprocess."""

    name: str
    argv_suffix: tuple[str, ...]
    login_hint: str
    mcp_harness: str | None = None  # harness name for ensure_deep_context


ACP_PROFILES: dict[str, AcpHarnessProfile] = {
    "cursor": AcpHarnessProfile(
        name="cursor",
        argv_suffix=("acp",),
        login_hint="cursor-agent login",
        mcp_harness="cursor",
    ),
    "grok": AcpHarnessProfile(
        name="grok",
        argv_suffix=("agent", "stdio"),
        login_hint="grok login or XAI_API_KEY",
        mcp_harness="grok",
    ),
    # Claude Code: argv is the Zed adapter alone (see resolve_acp_argv); never `claude acp`.
    "claude": AcpHarnessProfile(
        name="claude",
        argv_suffix=(),
        login_hint=f"ANTHROPIC_API_KEY or claude login; {CLAUDE_ACP_HINT}",
        mcp_harness=None,
    ),
    # Meta Muse: resolve_binary returns the interpreter, so the suffix
    # is the bridge module xlii ships (xlii/muse_acp.py).
    "meta-muse": AcpHarnessProfile(
        name="meta-muse",
        argv_suffix=("-m", "xlii.muse_acp"),
        login_hint="META_MUSE_API_KEY (vault gig slot or env)",
        mcp_harness=None,
    ),
    # Google Antigravity CLI: resolve_binary checks for `agy` on PATH, then
    # resolve_acp_argv spawns `python -m xlii.agy_acp --cli <agy>`.
    "agy": AcpHarnessProfile(
        name="agy",
        argv_suffix=("-m", "xlii.agy_acp"),
        login_hint="agy (sign in on first launch)",
        mcp_harness="agy",
    ),
    "kimi": AcpHarnessProfile(
        name="kimi",
        argv_suffix=("acp",),
        login_hint="Kimi CLI authenticated (see `kimi --help`; KIMI_API_KEY for the API plane)",
        mcp_harness=None,
    ),
    "kiro": AcpHarnessProfile(
        name="kiro",
        argv_suffix=("acp",),
        login_hint="kiro-cli login (AWS Builder ID / IAM Identity Center)",
        mcp_harness=None,
    ),
}


def acp_harness_names() -> frozenset[str]:
    return frozenset({*ACP_HARNESSES, *_EXTRA_ACP_SUFFIX})


def claude_acp_adapter() -> str | None:
    """Path to Zed's ``claude-code-acp`` adapter, or None if it is not installed."""
    override = os.environ.get("XLII_CLAUDE_ACP_BIN")
    if override:
        path = override.strip()
        if path and os.path.isfile(path):
            return path
    return shutil.which(CLAUDE_ACP_ADAPTER)


def resolve_acp_argv(name: str) -> list[str]:
    """Build ``[binary, *suffix]`` for an ACP harness subprocess."""
    name = name.lower()
    spec = HARNESS_SPECS.get(name)
    if spec is None:
        raise AcpError(f"unknown ACP harness {name!r}")
    if name == "claude":
        adapter = claude_acp_adapter()
        if adapter is None:
            raise AcpError(CLAUDE_ACP_HINT)
        return [adapter]
    cli = resolve_binary(spec)
    if not cli:
        raise AcpError(f"{name} CLI not found ({spec.auth_hint})")
    if name == "agy":
        # Never on a personal Google login (speak-easy #18, xlii/harness/agy_login.py).
        from xlii.harness.agy_login import cli_refusal

        refusal = cli_refusal()
        if refusal:
            raise AcpError(refusal)
        return [sys.executable, "-m", "xlii.agy_acp", "--cli", cli]
    profile = ACP_PROFILES.get(name)
    suffix = _EXTRA_ACP_SUFFIX.get(name)
    if suffix is None and profile is not None:
        suffix = profile.argv_suffix
    if suffix is None:
        suffix = ("acp",)
    return [cli, *suffix]


def acp_login_hint(name: str) -> str:
    profile = ACP_PROFILES.get(name.lower())
    if profile:
        return profile.login_hint
    spec = HARNESS_SPECS.get(name.lower())
    return spec.auth_hint if spec else "check harness auth docs"


@dataclass
class AcpSessionResult:
    text: str = ""
    files_touched: list[str] = field(default_factory=list)
    stop_reason: str = ""
    notes: list[str] = field(default_factory=list)
    error: str | None = None


class AcpHarnessSession:
    """One ACP turn for any registered harness."""

    def __init__(
        self,
        harness: str,
        *,
        project_root: Path,
        mode: str = "agent",
        model: str | None = None,
        permission: str = "allow",
        with_context: bool = False,
        on_event: EventCallback | None = None,
        timeout_s: float = 600.0,
    ) -> None:
        self.harness = harness.lower()
        self.project_root = project_root
        self.mode = mode
        self.model = model
        self.permission = permission
        self.with_context = with_context
        self.on_event = on_event
        self.timeout_s = timeout_s

    def run(self, task: str) -> AcpSessionResult:
        notes: list[str] = []
        profile = ACP_PROFILES.get(self.harness)

        if self.with_context and profile and profile.mcp_harness:
            action, approved = ensure_deep_context(self.project_root, profile.mcp_harness)
            if action == "added":
                notes.append(f"registered xlii-deep-contexts in .{profile.mcp_harness}/mcp.json")
            if profile.mcp_harness == "cursor" and not approved:
                notes.append("run `cursor-agent mcp enable xlii-deep-contexts`")

        # agy only: the owner's `agy_driver: sdk` runs the session in-process
        # (xlii/harness/agy_sdk.py); None = the agy CLI over the ACP bridge.
        sdk_client = self._agy_sdk_client(notes) if self.harness == "agy" else None
        if sdk_client is None:
            try:
                argv = resolve_acp_argv(self.harness)
            except AcpError as e:
                return AcpSessionResult(error=str(e), notes=notes)

        client: AcpClient | None = None
        try:
            opened = sdk_client if sdk_client is not None else AcpClient(
                cwd=self.project_root,
                argv=argv,
                mode=self.mode,
                model=self.model,
                permission=self.permission,
                on_event=self.on_event,
                request_timeout=self.timeout_s,
                login_hint=acp_login_hint(self.harness),
            )
            with opened as client:
                client.new_session()
                result = client.prompt(task, timeout=self.timeout_s)
        except AcpError as e:
            if client is not None:
                notes.extend(client.notes)
            return AcpSessionResult(error=str(e), notes=notes)
        except Exception as e:
            if client is not None:
                notes.extend(client.notes)
            return AcpSessionResult(error=str(e), notes=notes)

        if client is not None:
            notes.extend(client.notes)
        notes.extend(getattr(result, "notes", None) or [])   # the turn's usage line, if any
        return AcpSessionResult(
            text=result.text,
            files_touched=list(result.files_touched),
            stop_reason=result.stop_reason or "",
            notes=notes,
        )

    def _agy_sdk_client(self, notes: list[str]) -> AcpClient | None:
        """A started in-process agy client when the owner chose the SDK
        driver and it can run; None (and, when it was chosen, the line why
        into *notes*) for the agy CLI."""
        from xlii.harness.agy_sdk import open_sdk_client

        client, lines = open_sdk_client(
            cwd=self.project_root,
            mode=self.mode,
            model=self.model,
            permission=self.permission,
            on_event=self.on_event,
            request_timeout=self.timeout_s,
            with_context=self.with_context,
        )
        notes.extend(lines)
        return client


class AcpAskAdapter:
    """Headless ask adapter for community ACP harnesses."""

    def __init__(self, harness: str) -> None:
        self.harness = harness
        self.name = harness
        spec = HARNESS_SPECS.get(harness)
        self.tier = spec.tier if spec else "cross_agent"
        self.default_model = spec.default_model if spec else harness

    def run_ask(
        self,
        brief,
        *,
        model: str | None = None,
        timeout_s: int = 600,
        mode: str = "ask",
        permission: str = "allow",
    ):
        from xlii.harness.base import HarnessResult

        # Community ACP ask runs are read-only; permission accepted for a
        # uniform adapter signature (write-gating lives in the delegate session).
        del permission
        model = model or self.default_model
        root = brief.project_root or Path.cwd()
        session = AcpHarnessSession(
            self.harness,
            project_root=root,
            mode=mode,
            model=model,
            timeout_s=float(timeout_s),
        )
        result = session.run(brief.render_prompt())
        if result.error:
            return HarnessResult(
                text="",
                model=model,
                harness=self.name,
                tier=brief.tier or self.tier,
                error=result.error,
            )
        return HarnessResult(
            text=result.text,
            model=model,
            harness=self.name,
            tier=brief.tier or self.tier,
        )
