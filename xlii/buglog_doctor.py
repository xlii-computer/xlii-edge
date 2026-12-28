"""Doctor holds the book (proposals/buglog.md B3).

- **Pairing.** An open row whose symptom matches a finding the doctor's
  collector already has carries that finding and its exact command — a
  whitelisted repair is then one approve away (B5's fix road).
- **A red gate files itself.** ``scripts/pr_gate.sh`` leaves ``.git/pr-gate.log``;
  a failed run not seen before files one self draft naming the step and the
  first failing tests, evidence by reference (the log).
- **The house brief names the newest row**, so every seat that reads
  ``[house]`` knows what broke last.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Optional

_WORD = re.compile(r"[a-z][a-z0-9_\-]{2,}")
_STOP = frozenset({"the", "and", "for", "not", "with", "this", "that", "from", "your",
                   "was", "are", "has", "had", "but", "set", "run", "use", "xlii"})
PAIR_MIN = 0.5


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def pair_score(row_text: str, finding_message: str) -> float:
    """How much of the finding's message the row's symptom names (0..1)."""
    f = _words(finding_message)
    if not f:
        return 0.0
    return len(f & _words(row_text)) / len(f)


def pair_rows(findings: Iterable[Any], *, base: Optional[Path] = None) -> list[tuple[str, str]]:
    """Pair every open, unpaired row with the best-matching warn/bad finding
    (score ≥ PAIR_MIN); write the finding and its command on the row. Returns
    ``(row id, finding message)`` for each new pair."""
    from xlii import buglog

    live = [f for f in findings if getattr(f, "severity", "") in ("warn", "bad")]
    paired: list[tuple[str, str]] = []
    for row in buglog.list_rows(base=base):
        if row.get("paired"):
            continue
        best, score = None, 0.0
        for f in live:
            s = pair_score(str(row.get("text") or ""), str(getattr(f, "message", "")))
            if s > score:
                best, score = f, s
        if best is None or score < PAIR_MIN:
            continue
        command = getattr(best, "runnable_fix", "") or getattr(best, "fix", "") or ""
        buglog.set_fields(row["id"], {"paired": best.message, "command": command}, base=base)
        paired.append((row["id"], best.message))
    return paired


_FAILED_AT = re.compile(r"pr-gate FAILED at:\s*(\S+)")
_FAILED_TEST = re.compile(r"^FAILED (\S+)", re.MULTILINE)


def file_red_gate(repo_root: Path, *, base: Optional[Path] = None) -> Optional[dict]:
    """File a draft for a failed gate run not filed before (keyed on the log's
    mtime). None when the log is absent, green, or already filed."""
    from xlii import buglog
    from xlii.buglog_self import file_self

    log = Path(repo_root) / ".git" / "pr-gate.log"
    try:
        stamp = f"{log.stat().st_mtime:.0f}"
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _FAILED_AT.search(text)
    if not m:
        return None
    seen = buglog.buglog_dir() / "gate-seen" if base is None else Path(base) / "gate-seen"
    try:
        if seen.read_text().strip() == stamp:
            return None
    except OSError:
        pass
    failed = _FAILED_TEST.findall(text)[:5]
    step = m.group(1)
    row = file_self("gate", f"red gate at {step}",
                    failed[0] if failed else f"the {step} step failed",
                    evidence={"log": str(log), "step": step, "failed": failed})
    try:
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.write_text(stamp)
    except OSError:
        pass
    return row


def newest_line(*, base: Optional[Path] = None) -> str:
    """``newest: b12 [tool] read_file: …`` — the last open row, for [house]."""
    from xlii import buglog

    rows = buglog.list_rows(base=base)      # newest first
    if not rows:
        return ""
    r = rows[0]
    text = str(r.get("text") or "").splitlines()[0][:100]
    return f"newest: {r.get('id')} {text}"


def open_rows_lines(*, base: Optional[Path] = None, limit: int = 8) -> list[str]:
    """The open rows, one line each, a paired row with its command — for
    health_check, beside the findings."""
    from xlii import buglog

    rows = buglog.list_rows(base=base)
    out = []
    for r in rows[:limit]:
        line = f"[book] {r.get('id')} · {r.get('status')} · {str(r.get('text') or '').splitlines()[0][:120]}"
        if int(r.get("count") or 1) > 1:
            line += f" (×{int(r['count'])})"
        out.append(line)
        if r.get("command"):
            out.append(f"      paired: {r['paired']} — fix: {r['command']}")
    if len(rows) > limit:
        out.append(f"[book] … {len(rows) - limit} more (/buglog)")
    return out
