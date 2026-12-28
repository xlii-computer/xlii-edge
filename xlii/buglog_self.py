"""The program files itself (proposals/buglog.md B2).

A failed turn, a tool error, a seat job that ended in error, a watch trip
with errors, a red gate, a ``/howto fix`` that found nothing: each files a
**draft** in the buglog, filer ``self``. The owner's dismissal of a shell
suggestion files a ``note`` — a judgment, not a failure.

- **One row per symptom.** The signature is the surface, the thing, and the
  error's first line with numbers, hex and paths folded, so the second time
  is a count on the same row, not a new one.
- **A storm is bounded.** At most ``DAILY_CAP`` self rows a day, checked
  inside the book's lock; past it, nothing is written.
- **Evidence by reference** (a job id, a gate step, a tool name), never a dump.
- **Drafts only.** Nothing acts on a draft until the owner or Doctor keeps it.
- **Never raises.** A filer that fails must not break what it was watching.
"""

from __future__ import annotations

import re
from typing import Any, Optional

DAILY_CAP = 40
_DAY = 86_400.0
_FOLD = (
    (re.compile(r"(/[\w.\-]+)+"), "<path>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b[0-9a-f]{7,}\b"), "<hash>"),
    (re.compile(r"\d+"), "N"),
)


def first_line(text: Any, limit: int = 200) -> str:
    line = next((ln.strip() for ln in str(text or "").splitlines() if ln.strip()), "")
    return line[:limit]


def fold(text: str) -> str:
    """The error's first line with what varies between occurrences folded out."""
    out = text
    for pat, rep in _FOLD:
        out = pat.sub(rep, out)
    return out


def file_self(surface: str, what: str, error: Any, *, project: str = "",
              evidence: Optional[dict] = None, kind: str = "bug") -> Optional[dict]:
    """File (or count) one self draft. Returns the row, or None when the cap
    is reached, the switch is off, or anything at all went wrong."""
    try:
        from xlii import buglog

        if not enabled():
            return None
        line = first_line(error)
        text = f"[{surface}] {what}" + (f": {line}" if line else "")
        sig = buglog.signature_for(kind, f"{surface}|{what}|{fold(line)}",
                                   project=project, surface=surface)
        row = buglog.add(
            text, kind=kind, filer="self", project=project, signature=sig,
            extra={"source": "self", "surface": surface,
                   **({"evidence": dict(evidence)} if evidence else {})},
            cap=("self", DAILY_CAP, _DAY),
        )
        from xlii import xlii_debug

        xlii_debug.filed(row)            # /xlii-debug names it at the end of the turn
        return row
    except Exception:  # noqa: BLE001 — CapReached included: a filer never breaks its host
        return None


def enabled() -> bool:
    """``buglog.self`` in config.json; on unless the owner turned it off."""
    try:
        from xlii.config import GlobalConfig

        block = getattr(GlobalConfig.load(), "buglog", None) or {}
        return bool(block.get("self", True)) if isinstance(block, dict) else True
    except Exception:  # noqa: BLE001
        return True
