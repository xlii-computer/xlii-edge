"""Approvals over the fabric — the phone says yes to one gated action
(proposals/xmpp-next.md X3).

A daemon-spawned ``xlii ask --approval-mode fabric`` cannot prompt (its stdin
is closed), so a gated action — a shell command, a paid call, anything that
goes through ``tools._confirm`` — used to be denied silently. In fabric mode
the ask records a pending approval instead, denies the action for this turn,
and ends its reply with the ask:

    [approval a3f2c1] agent wants to: run `git push` — reply yes, or /approve
    a3f2c1 (no, or /deny a3f2c1) — expires in 10m

(the desk prompt's ``[y/N]`` is dropped: a phone has no y/N prompt; a bare
yes/no is the daemon's to map onto the one open ask — ``daemon_gate.answer_to_pending``)

``/approve <id>`` (owner only) re-runs the session with that one approval: the
first ask whose text matches the recorded one is allowed, once. Everything
else still asks. An approval expires to deny; each is single-use; every
decision is audited by the daemon. Turn resumption, not a paused process — the
daemon⇄agent boundary stays "spawn a subprocess, read stdout".
"""

from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

APPROVAL_TTL_S = 600
_FILE = "fabric-approvals.json"

PENDING = "pending"
APPROVED = "approved"
DENIED = "denied"
USED = "used"
EXPIRED = "expired"


@dataclass
class Approval:
    id: str
    ask: str
    session: str = ""
    workspace: str = ""
    persona: str = ""
    created_at: float = 0.0
    expires_at: float = 0.0
    state: str = PENDING


def approvals_path(state_dir: Optional[Path] = None) -> Path:
    from xlii.serve_spool import default_state_dir

    return Path(state_dir or default_state_dir()) / _FILE


def _load(path: Path) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict[str, dict[str, Any]]) -> None:
    from xlii.atomicio import write_text_atomic

    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(data, indent=2, sort_keys=True) + "\n", mode=0o600)


def _locked(path: Path):
    from xlii.serve_spool import _spool_lock

    return _spool_lock(path)


def _expire(data: dict[str, dict[str, Any]], now: float) -> None:
    for rec in data.values():
        if rec.get("state") in (PENDING, APPROVED) and now >= float(rec.get("expires_at", 0)):
            rec["state"] = EXPIRED


def request(ask: str, *, session: str = "", workspace: str = "", persona: str = "",
            now: Optional[float] = None, ttl_s: int = APPROVAL_TTL_S,
            state_dir: Optional[Path] = None) -> Approval:
    """Record one pending ask; return it (``id`` is what the phone types)."""
    now = time.time() if now is None else now
    path = approvals_path(state_dir)
    with _locked(path):
        data = _load(path)
        _expire(data, now)
        rid = secrets.token_hex(3)
        while rid in data:
            rid = secrets.token_hex(3)
        rec = Approval(id=rid, ask=(ask or "").strip(), session=session, workspace=workspace,
                       persona=persona, created_at=now, expires_at=now + ttl_s)
        data[rid] = asdict(rec)
        # Keep the file small: decided or expired records older than a day go.
        for k in [k for k, r in data.items()
                  if r.get("state") != PENDING and now - float(r.get("created_at", 0)) > 86400]:
            data.pop(k, None)
        _save(path, data)
    return rec


def decide(rid: str, verdict: str, *, now: Optional[float] = None,
           state_dir: Optional[Path] = None) -> tuple[Optional[Approval], str]:
    """``approve`` or ``deny`` a pending ask. Returns ``(record, "")`` on success,
    ``(None, reason)`` when it is unknown, expired or already decided."""
    if verdict not in ("approve", "deny"):
        raise ValueError(f"verdict must be approve or deny; got {verdict!r}")
    now = time.time() if now is None else now
    path = approvals_path(state_dir)
    with _locked(path):
        data = _load(path)
        _expire(data, now)
        rec = data.get((rid or "").strip().lower())
        if rec is None:
            _save(path, data)
            return None, "unknown"
        if rec.get("state") != PENDING:
            _save(path, data)
            return None, str(rec.get("state"))
        rec["state"] = APPROVED if verdict == "approve" else DENIED
        if verdict == "approve":
            # The re-run must use it within the window, once.
            rec["expires_at"] = now + APPROVAL_TTL_S
        _save(path, data)
        return Approval(**rec), ""


def pending(rid: str, *, now: Optional[float] = None,
            state_dir: Optional[Path] = None) -> Optional[Approval]:
    """The pending ask ``rid`` names, unchanged — or None when it is unknown,
    expired or already decided. Read-only: the daemon looks at what an ask
    is before ``/approve`` decides it (a destructive one needs elevation)."""
    now = time.time() if now is None else now
    data = _load(approvals_path(state_dir))
    rec = data.get((rid or "").strip().lower())
    if not rec or rec.get("state") != PENDING or now >= float(rec.get("expires_at", 0)):
        return None
    try:
        return Approval(**rec)
    except TypeError:
        return None


def take_grant(rid: str, ask: str, *, now: Optional[float] = None,
               state_dir: Optional[Path] = None) -> bool:
    """True once, when ``rid`` is approved, unexpired and its recorded ask is
    ``ask``; the grant is then used up."""
    now = time.time() if now is None else now
    path = approvals_path(state_dir)
    with _locked(path):
        data = _load(path)
        _expire(data, now)
        rec = data.get((rid or "").strip().lower())
        ok = bool(rec) and rec.get("state") == APPROVED and _same(rec.get("ask", ""), ask)
        if ok:
            rec["state"] = USED
        _save(path, data)
        return ok


def _same(a: str, b: str) -> bool:
    return " ".join((a or "").split()) == " ".join((b or "").split())


def open_ids(*, now: Optional[float] = None, state_dir: Optional[Path] = None) -> list[str]:
    """Every pending, unexpired ask's id, oldest first. Read-only: the daemon
    reads it to take a bare "yes" as the answer to the one open ask."""
    now = time.time() if now is None else now
    data = _load(approvals_path(state_dir))
    rows = [r for r in data.values()
            if r.get("state") == PENDING and now < float(r.get("expires_at", 0))]
    return [str(r.get("id", "")) for r in sorted(rows, key=lambda r: float(r.get("created_at", 0)))]


# The desk's confirm prompts end with a terminal hint ("[y/N]"); over the
# fabric the answer is /approve or a bare yes, so the hint would mislead
# (owner's phone, 2026-11-06: "y" to a "[y/N]" line started the turn over).
_TTY_HINT = re.compile(r"\s*[\[(]\s*[yY]\s*/\s*[nN]\s*[\])]\s*\??\s*$")


def ask_line(rec: Approval) -> str:
    """The line the phone reads at the end of the reply."""
    minutes = max(1, int(round((rec.expires_at - rec.created_at) / 60)))
    what = _TTY_HINT.sub("", " ".join(rec.ask.split()))
    if len(what) > 300:
        what = what[:297] + "…"
    return (f"[approval {rec.id}] agent wants to: {what} — reply yes, or /approve {rec.id} "
            f"(no, or /deny {rec.id}) — expires in {minutes}m")


@dataclass
class FabricConfirm:
    """The ``tools._confirm`` hook for a fabric-mode ask: the approved ask (if
    any) passes once; every other ask is recorded and denied for this turn."""

    session: str = ""
    workspace: str = ""
    persona: str = ""
    grant: str = ""
    state_dir: Optional[Path] = None
    asks: list[Approval] = field(default_factory=list)

    def __call__(self, prompt: str) -> str:
        text = (prompt or "").strip()
        if self.grant and take_grant(self.grant, text, state_dir=self.state_dir):
            self.grant = ""
            return "y"
        self.asks.append(request(text, session=self.session, workspace=self.workspace,
                                 persona=self.persona, state_dir=self.state_dir))
        return ""

    def lines(self) -> list[str]:
        return [ask_line(a) for a in self.asks]
