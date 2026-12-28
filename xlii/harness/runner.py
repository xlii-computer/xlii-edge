"""Dispatch harness ask runs."""

from __future__ import annotations

from xlii.harness.base import HarnessResult
from xlii.harness.brief import HarnessBrief
from xlii.harness.detect import harness_meta, resolve_harness


def run_ask(
    name: str,
    brief: HarnessBrief,
    *,
    model: str | None = None,
    timeout_s: int = 600,
    mode: str = "ask",
    permission: str = "allow",
) -> HarnessResult:
    try:
        adapter = resolve_harness(name)
    except ValueError as e:
        return HarnessResult(
            text="",
            model=model or "",
            harness=name,
            tier=brief.tier or "",
            error=str(e),
        )
    if not brief.tier:
        brief.tier = harness_meta(name)["tier"]
    # A harness CLI spends model tokens: a DARK house refuses it before it
    # starts (security audit 2026-11 rank 9).
    from xlii.power import HouseDark, assert_live

    try:
        assert_live(what=f"the {name} harness")
    except HouseDark as e:
        return HarnessResult(text="", model=model or "", harness=name, tier=brief.tier or "",
                             error=f"{e} — nothing was sent")
    # Every adapter shares the HarnessAdapter signature (model/timeout_s/mode/
    # permission); unsupported flags are ignored by the adapter, so a single
    # uniform call works for built-in and community harnesses alike.
    return adapter.run_ask(
        brief, model=model, timeout_s=timeout_s, mode=mode, permission=permission
    )
