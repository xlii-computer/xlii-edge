"""The brain ledger — what each brain and agent spent (proposals/brains.md B4).

Every finished turn appends a JSON line per contributing model:

    {"ts": …, "surface": "face", "agent": "howie", "brain": "model:grok-4.7",
     "model": "grok-4.7", "role": "orch", "in": 1200, "cached": 900,
     "cache_write": 0, "out": 300, "usd": 0.0041}

``tier`` names the tier the turn ran on (a seat message's ``>>tier``, or an
owner's ``brain_tiers`` row) and ``effort`` the ``output_config.effort`` the
orchestrator brain was sent (anthropic-parity P2b-2; absent when unsent —
the model's default). Both are absent on lines that predate them and on
turns with neither; readers treat absent as none.

``cached`` is the share of ``in`` read from a prompt cache and
``cache_write`` the share written to one (Anthropic's
``cache_creation_input_tokens``, anthropic-parity P2b-1; 0 on every path that
reports no writes). Lines written before P2b-1 carry no ``cache_write`` and
read as 0.

``thoughts`` is the share of ``out`` that was thinking, on a backend that
reports it apart (gemini_native: Gemini's ``thoughtsTokenCount``,
google-ecosphere G4). Written only when above zero, so every other line is
unchanged; absent reads as 0.

``job`` names the durable job (``d-…``, :mod:`xlii.job_runs`) whose step the
turn ran in — a step's process inherits ``XLII_JOB_ID`` and every line it
writes carries it — so a job's spend is the sum of its lines (durable-jobs
decision 7, :func:`xlii.job_runs.spend`). Absent outside a job.

``usd`` is ``CallStats.cost_usd`` — the owner's ``pricing`` table priced it,
or it is ``null`` and the line carries tokens only; a dollar is never
invented. Files roll by month under ``<config>/ledger/`` (``2026-10.jsonl``)
and are never pruned — a line is ~150 bytes.

One way only (decision 10): a body writes its own lines; the throne pulls
node ledgers read-only into ``ledger/nodes/<node>/`` (:func:`pull_node_ledger`,
riding ``xlii fabric pull``) and tags them with the node. Nothing flows back,
and a node's own panel shows only its own lines. Writing never raises — a
full disk loses a ledger line, never a turn.
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

LEDGER_DIR = "ledger"
NODES_DIR = "nodes"
# Login-home-relative ledger dir on a node (its <config> is ~/.config/xlii).
DEFAULT_REMOTE_LEDGER = ".config/xlii/ledger"

_lock = threading.Lock()


def ledger_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / LEDGER_DIR


def _month_file(ts: float, base: Optional[Path] = None) -> Path:
    return (base or ledger_dir()) / (time.strftime("%Y-%m", time.localtime(ts)) + ".jsonl")


def turn_lines(stats: Any, *, surface: str, agent: str, brain: str,
               ts: Optional[float] = None) -> list[dict]:
    """The ledger lines one finished turn contributes (one per model used)."""
    now = time.time() if ts is None else ts
    out: list[dict] = []
    for role in ("orch", "workers", "judges"):
        call = getattr(stats, role, None)
        if call is None:
            continue
        tin = int(getattr(call, "prompt_tokens", 0) or 0)
        tout = int(getattr(call, "completion_tokens", 0) or 0)
        if tin + tout <= 0:
            continue
        model = str(getattr(call, "model", "") or "")
        cost = getattr(call, "cost_usd", None)
        line = {
            "ts": round(now, 3),
            "surface": surface or "",
            "agent": agent or "",
            "brain": brain if role == "orch" else (f"model:{model}" if model else brain),
            "model": model,
            "role": role,
            "in": tin,
            "cached": int(getattr(call, "cached_tokens", 0) or 0),
            "cache_write": int(getattr(call, "cache_write_tokens", 0) or 0),
            "out": tout,
            "usd": None if cost is None else round(float(cost), 6),
        }
        thoughts = int(getattr(call, "thoughts_tokens", 0) or 0)
        if thoughts > 0:
            line["thoughts"] = thoughts
        out.append(line)
    return out


def append_lines(lines: Iterable[dict], *, base: Optional[Path] = None) -> int:
    """Append *lines* to this month's file. Returns how many were written."""
    rows = list(lines)
    if not rows:
        return 0
    job = _job_id()
    if job:
        for r in rows:
            r.setdefault("job", job)
    path = _month_file(float(rows[0].get("ts") or time.time()), base)
    text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(text)
    except OSError:
        return 0  # a lost ledger line never costs the turn
    return len(rows)


def _job_id() -> str:
    """The durable job this process runs in (a step's ``XLII_JOB_ID``), or ""."""
    import os

    from xlii.job_runs import JOB_ID_VAR, is_durable_id

    job = (os.environ.get(JOB_ID_VAR) or "").strip()
    return job if is_durable_id(job) else ""


def agent_name(agent: Any) -> str:
    """Who spoke: a seat / persona (its island is ``chat/<name>``), else the
    owner's own session (``mojo`` in chat, ``code`` at a project)."""
    sess = getattr(agent, "session", None)
    seat = str(getattr(sess, "seat_name", "") or "").strip()
    if seat:
        return seat
    name = str(getattr(getattr(agent, "project", None), "name", "") or "")
    if name.startswith("chat/"):
        return name.split("/", 1)[1] or "mojo"
    return "mojo" if getattr(sess, "conversational", False) else "code"


def agent_brain(agent: Any, model: str) -> str:
    """The brain spec a turn ran on, from the live agent."""
    from xlii.brains import backend_brain

    backend = getattr(agent, "_tier_turn_backend", None) or getattr(agent, "chat_backend", None)
    return backend_brain(backend, getattr(agent, "cfg", None), model)


def record_agent_turn(agent: Any, stats: Any) -> int:
    """The Agent's hook: append this turn's lines. Never raises."""
    try:
        sess = getattr(agent, "session", None)
        surface = str(getattr(sess, "door_surface", "") or "") or "repl"
        model = str(getattr(getattr(stats, "orch", None), "model", "") or "")
        spec = agent_brain(agent, model)
        backend = getattr(agent, "_tier_turn_backend", None) or getattr(agent, "chat_backend", None)
        lines = turn_lines(stats, surface=surface, agent=agent_name(agent), brain=spec)
        try:
            from xlii.brain_posture import receipt_fields

            pf = receipt_fields(backend, getattr(agent, "cfg", None))
            if pf:
                for line in lines:
                    if line.get("role") == "orch":
                        line.update(pf)
        except Exception:  # noqa: BLE001 — ledger write never fails on posture metadata
            pass
        if any(ln.get("role") == "orch" and ln.get("out", 0) > 0 for ln in lines):
            try:
                # an answered turn replaces a kept failed brain test (brain_test.turn_answered)
                from xlii.brain_test import turn_answered

                turn_answered(getattr(agent, "cfg", None), spec, model)
            except Exception:
                pass  # the kept result stands; the next test decides
        hook = getattr(sess, "on_turn_brain", None)
        if callable(hook):
            try:
                hook(spec, model)          # a seat run's receipt names what served it
            except Exception:
                pass
        from xlii.seat_tier import turn_label

        # the tier the turn ran on: a seat message's, else an owner's tier
        # row the orchestrator turn resolved to (anthropic-parity P2b-2)
        asked = turn_label(agent) or str(getattr(stats, "tier", "") or "")
        if asked:
            for line in lines:
                line["tier"] = asked
        effort = getattr(stats, "effort", None)
        if effort:
            for line in lines:
                if line.get("role") == "orch":
                    line["effort"] = str(effort)
        n = append_lines(lines)
        if n:
            try:
                from xlii.brain_budget import check_after_append

                check_after_append(agent, lines)
            except Exception:
                pass  # a hint that can't be computed is just not shown
        return n
    except Exception:
        return 0


# ------------------------------------------------------------------ reading

def _iter_file(path: Path, node: str) -> Iterator[dict]:
    try:
        fh = path.open(encoding="utf-8")
    except OSError:
        return
    with fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError:
                continue  # a torn last line from a crash mid-append
            if isinstance(row, dict):
                if node:
                    row["node"] = node
                yield row


def read_lines(since: float = 0.0, *, base: Optional[Path] = None,
               nodes: bool = True) -> list[dict]:
    """Every line at or after *since*: this body's, then (on the throne) each
    pulled node's, tagged ``node``. Month files older than *since* are skipped."""
    root = base or ledger_dir()
    floor = time.strftime("%Y-%m", time.localtime(since)) if since else ""
    sources: list[tuple[Path, str]] = [(root, "")]
    if nodes:
        nd = root / NODES_DIR
        try:
            sources += [(p, p.name) for p in sorted(nd.iterdir()) if p.is_dir()]
        except OSError:
            pass  # still return this body's ledger if node dirs are unreadable
    out: list[dict] = []
    for d, node in sources:
        try:
            files = sorted(d.glob("*.jsonl"))
        except OSError:
            continue
        for f in files:
            if floor and f.stem < floor:
                continue
            out.extend(r for r in _iter_file(f, node) if float(r.get("ts") or 0) >= since)
    return out


def window_start(window: str, *, now: Optional[float] = None) -> float:
    """Local midnight today · Monday this week · the 1st this month."""
    t = time.localtime(time.time() if now is None else now)
    midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    if window == "today":
        return midnight
    if window == "week":
        return midnight - t.tm_wday * 86400
    if window == "month":
        return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    raise ValueError(f"unknown window {window!r}")


def totals(lines: Iterable[dict], by: str) -> dict[str, dict]:
    """Sum *lines* per ``brain`` / ``agent`` / ``model`` / ``node``.

    Each bucket: ``turns`` (orch lines), ``in``, ``cached``, ``cache_write``
    (0 for lines that predate it), ``out``, ``thoughts`` (the thinking share
    of ``out`` where a backend reported it), ``usd``
    (the priced lines' sum), ``unpriced`` (lines with no price), and ``notes``
    / ``note_tokens`` — the desk notes (social-watch S2) that rode inside the
    turns' own counts, so their size shows without being summed twice.
    """
    acc: dict[str, dict] = defaultdict(
        lambda: {"turns": 0, "in": 0, "cached": 0, "cache_write": 0, "out": 0, "thoughts": 0,
                 "usd": 0.0, "unpriced": 0, "notes": 0, "note_tokens": 0})
    for r in lines:
        key = str(r.get(by) or ("this box" if by == "node" else "?"))
        b = acc[key]
        if r.get("role") == "orch":
            b["turns"] += 1
        if r.get("note_tokens") is not None:
            b["notes"] += 1
            b["note_tokens"] += int(r.get("note_tokens") or 0)
        b["in"] += int(r.get("in") or 0)
        b["cached"] += int(r.get("cached") or 0)
        b["cache_write"] += int(r.get("cache_write") or 0)
        b["out"] += int(r.get("out") or 0)
        b["thoughts"] += int(r.get("thoughts") or 0)
        if r.get("usd") is None:
            b["unpriced"] += 1
        else:
            b["usd"] += float(r["usd"])
    return dict(acc)


# ------------------------------------------------------------------ throne pull

def pull_node_ledger(conn: Any, remote_dir: str, node: str, *,
                     base: Optional[Path] = None, dry_run: bool = False) -> tuple[int, list[str]]:
    """Copy one node's month files down, read-only. A month file grows, so a
    copy whose size differs is replaced; an equal one is skipped. Returns
    ``(files copied, errors)``. Nothing is ever written to the node."""
    local = (base or ledger_dir()) / NODES_DIR / node
    errors: list[str] = []
    try:
        entries = conn.listdir(remote_dir)
    except FileNotFoundError:
        return 0, errors  # an older node with no ledger yet
    except OSError as e:
        return 0, [f"listdir {remote_dir}: {type(e).__name__}: {e}"]
    copied = 0
    for name, is_dir, size in entries:
        if is_dir or not name.endswith(".jsonl") or Path(name).name != name:
            continue
        target = local / name
        try:
            if target.exists() and size is not None and target.stat().st_size == int(size):
                continue
        except (OSError, TypeError, ValueError):
            pass  # stat/size mismatch → treat as stale and re-copy
        if dry_run:
            copied += 1
            continue
        try:
            data = conn.read(f"{remote_dir}/{name}")
        except OSError as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
            continue
        from xlii.atomicio import write_bytes_atomic

        try:
            write_bytes_atomic(target, data)
        except OSError as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
            continue
        copied += 1
    return copied, errors
