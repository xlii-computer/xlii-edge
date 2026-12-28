"""``health_check`` — the doctor seat's one tool: xlii's own health, read-only.

Wraps :func:`xlii.doctor.collect_doctor_findings` with ``include_project=False``
(install + house roster only — projects are Mojo's job), plus an optional
online probe of the xAI management key (the 2026-09-23 401/403 class). It
NEVER applies a fix: findings carry the exact command, the owner runs it.
"""

from __future__ import annotations

from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def _account_probe() -> tuple[str, str, str]:
    """(severity, message, fix) for the management key. Read-only GETs."""
    from xlii.config import GlobalConfig

    cfg = GlobalConfig.load()
    key = getattr(cfg, "management_api_key", None) or ""
    if not key:
        return ("ok", "no management key in this process (account view off)", "")
    try:
        from xlii import xai_mgmt as mgmt

        team = mgmt.resolve_active_team(key, getattr(cfg, "team_id", None))
        if not team:
            return ("warn", "management key reaches no team",
                    "set team_id: `xlii team set <team-id>`")
        mgmt.list_keys(key, team)
        return ("ok", "management key accepted; team reachable", "")
    except Exception as e:  # noqa: BLE001 — a probe failure IS the finding
        text = str(e)
        if "401" in text:
            return ("bad", "management key rejected (401 — invalid or revoked)",
                    "create a Management Key at console.x.ai, store it with "
                    "`xlii auth mgmt set`, restart xlii")
        if "403" in text:
            return ("warn", f"management key refused an action: {text[:120]}", "")
        return ("warn", f"account probe failed: {text[:120]}", "")


def t_health_check(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.doctor import collect_doctor_findings, is_runnable_fix

    online = bool(args.get("online"))
    try:
        report = collect_doctor_findings(include_project=False)
    except Exception as e:  # noqa: BLE001 — never raise into the turn
        return ToolResult(f"health_check failed: {type(e).__name__}: {e}", is_error=True)

    rows = [(f.severity, f.message, f.runnable_fix or f.fix) for f in report.findings]
    book = _hold_the_book(report.findings)
    if online:
        rows.append(_account_probe())
    else:
        rows.append(("ok", "online checks skipped (pass online=true to probe the account)", ""))

    order = {"bad": 0, "warn": 1, "ok": 2}
    rows.sort(key=lambda r: order.get(r[0], 3))
    bad = sum(1 for r in rows if r[0] == "bad")
    warn = sum(1 for r in rows if r[0] == "warn")
    lines = [f"xlii health: {bad} bad · {warn} warn · {len(rows) - bad - warn} ok"]
    for sev, msg, fix in rows:
        lines.append(f"[{sev}] {msg}")
        if fix and sev != "ok":
            tag = "owner runs" if is_runnable_fix(fix) else "fix"
            lines.append(f"      {tag}: {fix}")
    lines.extend(book)
    return ToolResult(_cap_output(ctx, "\n".join(lines)))


def _hold_the_book(findings) -> list[str]:
    """buglog B3: Doctor holds the book — file a red gate run not filed yet,
    pair open rows with the findings that explain them, and list the open rows
    beside the findings. Never raises into the turn."""
    try:
        from pathlib import Path

        import xlii
        from xlii.buglog_doctor import file_red_gate, open_rows_lines, pair_rows

        checkout = Path(xlii.__file__).resolve().parent.parent
        if (checkout / ".git").exists():
            file_red_gate(checkout)
        pair_rows(findings)
        return open_rows_lines()
    except Exception as e:  # noqa: BLE001
        return [f"[book] unreadable ({type(e).__name__})"]
