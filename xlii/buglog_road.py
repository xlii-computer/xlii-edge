"""The code road (proposals/buglog.md B5, code half).

A red test the squad read is either the owner's edit or a bug. When Howie
answers "a bug", the answer goes on the row (``record_finding``: his verdict,
the test node, and the test's class read from its source line by code, never
taken from the seat). On the owner's word, ``enqueue_goal`` turns that row into
an inbox goal on this checkout, carrying the row id and the packet. A hired
writer drains it, opens the pull request, and ``link`` writes the link back to
the row.

What refuses:
- a row without Howie's finding, or whose finding is "your edit";
- a shape test (it pins the old shape; red is the edit's echo, not a bug);
- no checkout of xlii, which means no pull request. The row says so.

Nothing here runs a fix or drains the inbox. The goal waits for
``xlii loop --drain-inbox``, the owner's own command.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Optional

VERDICTS = ("bug", "your edit")
_PR_URL = re.compile(r"^https?://\S+$")
_ISSUE_URL = re.compile(r"/issues/\d+(?:[/#?]|$)")
_NO_CHECKOUT = "no checkout of xlii here — no pull request"


def _open_row(B: Any, rid: str, base: Optional[Path]) -> tuple[Optional[dict], str]:
    row = B.get(rid, base=base)
    if row is None:
        return None, f"buglog: no row {rid}"
    if row.get("status") == "closed":
        return None, f"buglog: {rid} is closed"
    return row, ""


def record_finding(row_id: str, *, verdict: str, node: str, why: str = "", seat: str = "howie",
                   base: Optional[Path] = None, root: Optional[Path] = None) -> tuple[bool, str]:
    """Put a squad reader's verdict on an open row. The class is the test's
    own source line, read here, so a seat cannot call a shape test a claim."""
    from xlii import buglog as B
    from xlii.buglog_squad import _row_for, checkout_root

    rid = B.normalize_id(row_id)
    row, err = _open_row(B, rid, base)
    if row is None:
        return False, err
    v = " ".join(str(verdict or "").lower().split())
    if v not in VERDICTS:
        return False, f"verdict must be one of: {', '.join(VERDICTS)}"
    root = root or checkout_root()
    if root is None:
        return False, f"buglog: {_NO_CHECKOUT} — the squad reads a source tree"
    card = _row_for(str(node or "").strip(), root)
    if not card.found:
        return False, f"buglog: {node!r} is not a test in this tree (tests/test_x.py::test_name)"
    finding = {"verdict": v, "node": card.node, "class": card.klass or "unsourced",
               "source": card.source, "why": " ".join(str(why or "").split())[:400],
               "by": seat, "t": round(time.time(), 3)}
    B.set_fields(rid, {"finding": finding}, base=base)
    return True, f"buglog: {rid} — {seat}'s finding: {v} ({card.node} [{finding['class']}])"


def goal_body(row: dict, finding: dict, packet: str) -> str:
    from xlii.buglog import redact_secrets

    rid = str(row.get("id"))
    first = redact_secrets(" ".join(str(row.get("text") or "").split()))[:120]
    node = finding["node"]
    return (
        "---\n"
        # plain `key: value` (xlii.frontmatter, not YAML): both values open
        # with fixed text, so a row starting `[` or `>` stays a string
        f"goal: fix buglog {rid} — {first}\n"
        "judge: tests\n"
        f"test: .venv/bin/python -m pytest -q {node}\n"
        "---\n"
        f"Buglog row {rid}. Howie read the red test and found a bug: the code breaks the claim "
        f"its source line names.\n\n"
        f"- row: {first}\n"
        f"- test: {node} [{finding['class']}]\n"
        f"- source: {finding.get('source') or '(none)'}\n"
        f"- Howie: {redact_secrets(finding.get('why') or '')}\n\n"
        "The packet (code, no model):\n\n"
        f"```\n{packet}\n```\n\n"
        "Fix the code, not the test: the test pins a claim. Work on a branch named "
        f"`buglog/{rid}`, never main. Run `scripts/pr_gate.sh` until it is green, open the pull "
        f"request, then write its link back to the row: `xlii buglog link {rid} <url>`.\n"
    )


def enqueue_goal(row_id: str, *, base: Optional[Path] = None,
                 root: Optional[Path] = None) -> tuple[bool, str]:
    """The owner's word: a row with Howie's "bug" on a claim test becomes an
    inbox goal on this checkout."""
    from xlii import buglog as B
    from xlii.buglog_squad import card, checkout_root, render
    from xlii.inbox import enqueue_inbox_atomic

    rid = B.normalize_id(row_id)
    row, err = _open_row(B, rid, base)
    if row is None:
        return False, err
    finding = row.get("finding") if isinstance(row.get("finding"), dict) else None
    if not finding:
        return False, (f"buglog: Howie's finding is not on {rid} yet — ask Howie to read the red test "
                       f"and put his answer on the row")
    if finding.get("verdict") != "bug":
        return False, f"buglog: Howie found {finding.get('verdict')!r} on {rid}, not a bug — nothing for a writer"
    if finding.get("class") == "shape":
        return False, (f"buglog: {finding.get('node')} is a shape test — it pins the old shape, so red is "
                       "the edit's echo, not a bug; update the test with the change")
    if finding.get("class") == "unsourced":
        return False, f"buglog: {finding.get('node')} has no source line — no claim to hold the code to"
    if row.get("goal"):
        return True, f"buglog: {rid} is already queued — {row['goal']}"
    root = root or checkout_root()
    if root is None:
        B.set_fields(rid, {"no_pr": _NO_CHECKOUT}, base=base)
        return False, f"buglog: {rid} — {_NO_CHECKOUT}; the row says so"
    try:
        packet = render("card", card([finding["node"]], root=root))
    except (OSError, FileNotFoundError) as e:
        packet = f"(card unavailable: {e})"
    dest = enqueue_inbox_atomic(Path(root) / ".xlii", goal_body(row, finding, packet), stem=f"buglog-{rid}")
    B.set_fields(rid, {"goal": str(dest)}, base=base)
    return True, (f"buglog: {rid} queued for a writer — {dest}\n"
                  "it runs when you drain the inbox: xlii loop --drain-inbox")


def link(row_id: str, url: str, *, base: Optional[Path] = None) -> tuple[bool, str]:
    """Write the pull request's link back to the row, or the issue's when the
    row was filed on xlii-reports (an ``/issues/<n>`` URL). The row stays
    open; it closes when the owner says what settled it."""
    from xlii import buglog as B

    rid = B.normalize_id(row_id)
    row, err = _open_row(B, rid, base)
    if row is None:
        return False, err
    u = str(url or "").strip()
    if not _PR_URL.match(u):
        return False, "buglog: the link is a URL (https://…)"
    key = "issue" if _ISSUE_URL.search(u) else "pr"
    B.set_fields(rid, {key: u}, base=base)
    return True, f"buglog: {rid} → {u}" + (" (the issue)" if key == "issue" else "")
