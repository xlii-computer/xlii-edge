"""The forecast ledger — theses written when made, graded by code (biff.md M4).

An idea becomes a **thesis** with something checkable in it: a subject, a
condition, a horizon and a stated probability ("NVDA above 200 in 90 days,
60%"). It is written when made and graded when the horizon passes, from the
quotes the watch engine already holds — a **resolver** in code, no model. The
**calibration table** (stated probability against how often it happened) is
the seat's track record and how the owner decides how far to trust it.

Layout: ``<config>/watch/theses.json`` (one list; the owner seat on each
record). The resolver runs after the trigger check in every runner and from
``xlii watch thesis resolve``; it also writes a code-rendered ``theses.md`` on
the owner seat's desk (``~/.xlii/agents/<seat>/desk/``) when that desk exists,
so the seat's own read tools see its record.

Conditions, all graded from quote rows in the store:

    above / below   the price at the horizon against a level
    return          the move from the price when made, up or down, in percent
    outperform      that move minus a benchmark's over the same window

A thesis resolves ``yes`` or ``no`` on the first quote at or after its
horizon; it waits while that quote is missing and is ``void`` when none
arrives within ``VOID_AFTER_DAYS`` of the horizon. Grading never fires twice.
"""

from __future__ import annotations

import fcntl
import math
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

import json

from xlii.watch_engine import _load_json, _root, _save_json, read_observations

COND_TYPES = ("above", "below", "return", "outperform")
STATUSES = ("open", "yes", "no", "void")
BASE_WINDOW_S = 3 * 86400      # a baseline quote this close BEFORE "made" counts
VOID_AFTER_DAYS = 14           # no quotes this long after the horizon → void
BUCKETS = tuple((i / 10, (i + 1) / 10) for i in range(10))


# ----------------------------------------------------------------- files

def _path(base: Optional[Path]) -> Path:
    return _root(base) / "theses.json"


@contextmanager
def _theses_lock(base: Optional[Path]) -> Iterator[None]:
    """Blocking flock around every read-modify-write of theses.json — a seat's
    door, the CLI and the per-minute resolver never lose each other's record
    (the radar's and the triggers' rule)."""
    root = _root(base)
    try:
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(root / ".theses.lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def load_theses(base: Optional[Path] = None, *, strict: bool = False) -> list[dict]:
    """The records. ``strict`` tells an unreadable file (present, not JSON)
    from an absent one by raising ValueError — a writer must not turn a
    truncated ledger into a one-record one."""
    path = _path(base)
    if strict and path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"theses.json unreadable ({type(e).__name__}); not writing") from None
    else:
        raw = _load_json(path, [])
    return [t for t in raw if isinstance(t, dict) and t.get("id")] if isinstance(raw, list) else []


def save_theses(theses: list[dict], base: Optional[Path] = None) -> bool:
    return _save_json(_path(base), theses)


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


# ----------------------------------------------------------------- quotes

def _quotes(subject: str, base: Optional[Path], *, since: float = 0.0) -> list[tuple[float, float]]:
    """``[(ts, price)]`` ascending for *subject*, from the store."""
    out = []
    for r in read_observations(subject, since=since, kind="quote", base=base):
        p, ts = _num(r.get("price")), _num(r.get("ts"))
        if p is not None and ts is not None:
            out.append((ts, p))
    out.sort()
    return out


def _baseline(quotes: list[tuple[float, float]], made_at: float,
              resolves_at: Optional[float] = None) -> Optional[tuple[float, float]]:
    """The price the thesis starts from: the newest quote at or before
    ``made_at`` within the window, else the first one after it — and strictly
    before the horizon, so the baseline and the grading quote are never the
    same row (an empty window would grade a return thesis "no" by construction)."""
    before = [q for q in quotes if q[0] <= made_at and made_at - q[0] <= BASE_WINDOW_S]
    if before:
        return before[-1]
    after = [q for q in quotes if q[0] > made_at and (resolves_at is None or q[0] < resolves_at)]
    return after[0] if after else None


def _horizon_quote(quotes: list[tuple[float, float]], resolves_at: float,
                   now: float, void_after: Optional[float] = None) -> Optional[tuple[float, float]]:
    """The quote that grades the thesis: the first one at or after the
    horizon (the next session, when the horizon falls on a weekend) and
    inside the void window — a quote that arrives weeks later grades
    nothing. None while there is none."""
    limit = now if void_after is None else min(now, void_after)
    for ts, price in quotes:
        if resolves_at <= ts <= limit:
            return ts, price
    return None


# ----------------------------------------------------------------- records

def describe(th: dict) -> str:
    cond = th.get("cond") or {}
    ctype = cond.get("type")
    days = int(th.get("horizon_days") or 0)
    if ctype in ("above", "below"):
        what = f"{ctype} {float(cond.get('level') or 0):.2f}"
    elif ctype == "return":
        pct = float(cond.get("pct") or 0)
        what = f"{'down' if cond.get('direction') == 'down' else 'up'} {pct:g}% or more"
    elif ctype == "outperform":
        what = f"beats {th.get('benchmark')} by {float(cond.get('margin') or 0):g}%"
    else:
        what = str(ctype or "?")
    status = str(th.get("status") or "open")
    tail = f"resolves {_day(float(th.get('resolves_at') or 0))}" if status == "open" else status
    if status in ("yes", "no") and th.get("result"):
        tail += f" ({th['result'].get('note', '')})"
    return f"{th.get('subject')} · {what} in {days}d · p={float(th.get('prob') or 0):.2f} · {tail}"


def add_thesis(subject: str, *, owner: str, cond: dict, prob: Any, horizon_days: Any,
               claim: str = "", benchmark: str = "", provenance: str = "",
               now: Optional[float] = None, base: Optional[Path] = None) -> dict:
    """Write a thesis. Raises ValueError on a spec that cannot be graded."""
    t = time.time() if now is None else now
    subj = subject.strip().upper()
    if not subj:
        raise ValueError("need a subject")
    if not (owner or "").strip():
        raise ValueError("a thesis has an owner seat")
    p = _num(prob)
    if p is None:
        raise ValueError("need a probability")
    if p > 1.0:
        p = p / 100.0                      # 60 reads as 60%
    if not 0.01 <= p <= 0.99:
        raise ValueError("probability must be between 0.01 and 0.99 (1% and 99%)")
    try:
        days = int(horizon_days)
    except (TypeError, ValueError):
        raise ValueError("need a horizon in days") from None
    if not 1 <= days <= 365:
        raise ValueError("horizon must be 1 to 365 days")
    ctype = str((cond or {}).get("type") or "")
    if ctype not in COND_TYPES:
        raise ValueError(f"condition must be one of {', '.join(COND_TYPES)}")
    clean: dict = {"type": ctype}
    bench = benchmark.strip().upper()
    if ctype in ("above", "below"):
        level = _num(cond.get("level"))
        if level is None:
            raise ValueError(f"{ctype} needs a level")
        clean["level"] = level
    elif ctype == "return":
        pct = _num(cond.get("pct"))
        if pct is None or pct <= 0:
            raise ValueError("return needs a percent above zero")
        clean["pct"] = pct
        clean["direction"] = "down" if str(cond.get("direction") or "up") == "down" else "up"
    else:
        if not bench:
            raise ValueError("outperform needs a benchmark ticker")
        if bench == subj:
            raise ValueError("the benchmark is the subject")
        margin = _num(cond.get("margin"))
        clean["margin"] = max(0.0, margin if margin is not None else 0.0)
    resolves_at = t + days * 86400
    quotes = _quotes(subj, base, since=t - BASE_WINDOW_S)
    b = _baseline(quotes, t, resolves_at)
    bb = (_baseline(_quotes(bench, base, since=t - BASE_WINDOW_S), t, resolves_at)
          if (ctype == "outperform" and bench) else None)
    rec = {
        "id": f"th-{os.urandom(4).hex()}",
        "owner": owner.strip(), "subject": subj, "benchmark": bench if ctype == "outperform" else "",
        "claim": " ".join(claim.split())[:240], "cond": clean, "prob": round(p, 4),
        "made_at": t, "horizon_days": days, "resolves_at": resolves_at,
        "base": {"ts": b[0], "price": b[1]} if b else None,
        "bench_base": {"ts": bb[0], "price": bb[1]} if bb else None,
        "status": "open", "resolved_at": None, "result": None,
        "provenance": provenance[:200],
    }
    with _theses_lock(base):
        theses = load_theses(base, strict=True)
        theses.append(rec)
        if not save_theses(theses, base):
            raise ValueError("theses.json unwritable")
    write_desk_table(rec["owner"], base=base)
    return rec


def remove_thesis(thesis_id: str, *, owner: str = "", now: Optional[float] = None,
                  base: Optional[Path] = None) -> tuple[bool, str]:
    """Drop an OPEN thesis before its horizon. Past the horizon the outcome
    is already in the store, so the record stays for code to grade; a graded
    thesis stays on the record."""
    t = time.time() if now is None else now
    with _theses_lock(base):
        try:
            theses = load_theses(base, strict=True)
        except ValueError as e:
            return False, str(e)
        hit = next((th for th in theses if th.get("id") == thesis_id), None)
        if hit is None:
            return False, "no such thesis"
        if owner and str(hit.get("owner") or "") != owner:
            return False, f"that thesis is {hit.get('owner')}'s"
        if hit.get("status") != "open":
            return False, "a graded thesis stays on the record"
        if t >= float(hit.get("resolves_at") or 0):
            return False, "past the horizon; code grades it"
        save_theses([th for th in theses if th is not hit], base)
    write_desk_table(str(hit.get("owner") or ""), base=base)
    return True, ""


# ----------------------------------------------------------------- the resolver

def _grade(th: dict, price: float, bench_price: Optional[float]) -> tuple[Optional[bool], str]:
    """``(outcome, note)``; outcome None when a figure is still missing."""
    cond = th.get("cond") or {}
    ctype = cond.get("type")
    if ctype == "above":
        lvl = float(cond["level"])
        return price >= lvl, f"{price:.2f} vs {lvl:.2f}"
    if ctype == "below":
        lvl = float(cond["level"])
        return price <= lvl, f"{price:.2f} vs {lvl:.2f}"
    base = (th.get("base") or {}).get("price")
    if not base:
        return None, "no baseline price"
    ret = (price / float(base) - 1.0) * 100.0
    if ctype == "return":
        pct = float(cond["pct"])
        hit = ret <= -pct if cond.get("direction") == "down" else ret >= pct
        return hit, f"{ret:+.1f}% ({float(base):.2f} → {price:.2f})"
    if ctype == "outperform":
        bbase = (th.get("bench_base") or {}).get("price")
        if bench_price is None or not bbase:
            return None, "no benchmark price"
        bret = (bench_price / float(bbase) - 1.0) * 100.0
        margin = float(cond.get("margin") or 0)
        return (ret - bret) >= margin, f"{ret:+.1f}% vs {th.get('benchmark')} {bret:+.1f}%"
    return None, "unknown condition"


def resolve_theses(*, now: Optional[float] = None, base: Optional[Path] = None) -> list[dict]:
    """Grade every open thesis whose horizon has passed. Returns the ones that
    changed this pass. A thesis whose baseline was missing when made takes
    the first quote after it; one with no quotes at all is void
    ``VOID_AFTER_DAYS`` after the horizon. Never raises."""
    t = time.time() if now is None else now
    changed: list[dict] = []
    touched: set[str] = set()
    with _theses_lock(base):
        try:
            theses = load_theses(base, strict=True)
        except ValueError:
            return []
        dirty = False
        cache: dict[str, list[tuple[float, float]]] = {}

        def quotes_for(subject: str, since: float) -> list[tuple[float, float]]:
            # one read per subject per pass, floored at the earliest baseline window
            if subject not in cache:
                cache[subject] = _quotes(subject, base, since=since)
            return cache[subject]

        opens = [th for th in theses if th.get("status") == "open"]
        floor = {}
        for th in opens:
            for subj in (str(th.get("subject") or ""), str(th.get("benchmark") or "")):
                if subj:
                    floor[subj] = min(floor.get(subj, float("inf")), float(th.get("made_at") or 0) - BASE_WINDOW_S)
        for th in opens:
            made, resolves = float(th.get("made_at") or 0), float(th.get("resolves_at") or 0)
            bench = str(th.get("benchmark") or "")
            needs_base = th.get("base") is None or (bench and th.get("bench_base") is None)
            if t < resolves and not needs_base:
                continue                      # nothing can change; the store is not read
            subj = str(th.get("subject") or "")
            quotes = quotes_for(subj, floor.get(subj, 0.0))
            bquotes = quotes_for(bench, floor.get(bench, 0.0)) if bench else []
            if th.get("base") is None:
                b = _baseline(quotes, made, resolves)
                if b is not None:
                    th["base"] = {"ts": b[0], "price": b[1]}
                    dirty = True
                    touched.add(str(th.get("owner") or ""))
            if bench and th.get("bench_base") is None:
                bb = _baseline(bquotes, made, resolves)
                if bb is not None:
                    th["bench_base"] = {"ts": bb[0], "price": bb[1]}
                    dirty = True
                    touched.add(str(th.get("owner") or ""))
            if t < resolves:
                continue
            void_after = resolves + VOID_AFTER_DAYS * 86400
            ctype = (th.get("cond") or {}).get("type")
            if ctype in ("return", "outperform") and th.get("base") is None:
                outcome, note, hq, bq = None, "no baseline before the horizon", None, None
            else:
                hq = _horizon_quote(quotes, resolves, t, void_after)
                bq = _horizon_quote(bquotes, resolves, t, void_after) if bench else None
                outcome, note = ((None, "no quote at the horizon") if hq is None
                                 else _grade(th, hq[1], bq[1] if bq else None))
            if outcome is None:
                if t >= void_after:
                    th.update(status="void", resolved_at=t, result={"note": note})
                    changed.append(th)
                    dirty = True
                continue
            th.update(status="yes" if outcome else "no", resolved_at=t,
                      result={"price": hq[1], "at": hq[0], "note": note,
                              **({"bench_price": bq[1]} if bq else {})})
            changed.append(th)
            dirty = True
        if dirty:
            save_theses(theses, base)
    for owner in touched | {str(c.get("owner") or "") for c in changed}:
        write_desk_table(owner, base=base)
    return changed


# ----------------------------------------------------------------- calibration

def calibration(owner: str = "", base: Optional[Path] = None) -> dict:
    """Stated probability against how often it happened, by decile, plus the
    Brier score — over graded theses (void ones do not count)."""
    theses = [t for t in load_theses(base) if (not owner or t.get("owner") == owner)]
    graded = [t for t in theses if t.get("status") in ("yes", "no")]
    buckets = []
    for lo, hi in BUCKETS:
        inb = [t for t in graded if lo <= float(t.get("prob") or 0) < hi or (hi == 1.0 and float(t.get("prob") or 0) == 1.0)]
        hits = sum(1 for t in inb if t.get("status") == "yes")
        buckets.append({
            "lo": lo, "hi": hi, "n": len(inb), "hits": hits,
            "rate": (hits / len(inb)) if inb else None,
            "stated": (sum(float(t.get("prob") or 0) for t in inb) / len(inb)) if inb else None,
        })
    brier = (sum((float(t.get("prob") or 0) - (1.0 if t.get("status") == "yes" else 0.0)) ** 2 for t in graded)
             / len(graded)) if graded else None
    return {"owner": owner, "n": len(theses), "open": sum(1 for t in theses if t.get("status") == "open"),
            "graded": len(graded), "hits": sum(1 for t in graded if t.get("status") == "yes"),
            "void": sum(1 for t in theses if t.get("status") == "void"), "brier": brier, "buckets": buckets}


def render_calibration(cal: dict) -> str:
    lines = [f"graded {cal['graded']} · hits {cal['hits']} · open {cal['open']} · void {cal['void']}"
             + (f" · Brier {cal['brier']:.3f}" if cal.get("brier") is not None else "")]
    rows = [b for b in cal["buckets"] if b["n"]]
    if not rows:
        lines.append("(no graded theses yet)")
        return "\n".join(lines)
    lines.append("| stated | n | happened | rate |")
    lines.append("|---|---|---|---|")
    for b in rows:
        lines.append(f"| {int(b['lo'] * 100)}–{int(b['hi'] * 100)}% (mean {b['stated']:.2f}) | {b['n']} | "
                     f"{b['hits']} | {b['rate']:.0%} |")
    return "\n".join(lines)


def render_ledger(owner: str = "", base: Optional[Path] = None) -> str:
    """The seat's record as a page: open theses, graded ones, the table."""
    theses = [t for t in load_theses(base) if (not owner or t.get("owner") == owner)]
    out = [f"# Forecast ledger{' — ' + owner if owner else ''}", ""]
    opens = [t for t in theses if t.get("status") == "open"]
    done = [t for t in theses if t.get("status") != "open"]
    out.append("## Open")
    out.extend(f"- {t['id']} · {describe(t)} · made {_day(float(t.get('made_at') or 0))}"
               + (f" — {t['claim']}" if t.get("claim") else "") for t in opens)
    if not opens:
        out.append("(none)")
    out += ["", "## Graded"]
    out.extend(f"- {t['id']} · {describe(t)} · made {_day(float(t.get('made_at') or 0))}"
               + (f" — {t['claim']}" if t.get("claim") else "") for t in done)
    if not done:
        out.append("(none)")
    out += ["", "## Calibration", render_calibration(calibration(owner, base=base))]
    return "\n".join(out) + "\n"


def write_desk_table(owner: str, *, base: Optional[Path] = None) -> Optional[Path]:
    """``theses.md`` on the owner seat's desk, when that desk exists (the
    seat's own read tools see its record). Code-rendered; never raises."""
    if not owner:
        return None
    try:
        from xlii.agent_desk import agent_desk_root

        desk = agent_desk_root(owner)
        if not desk.is_dir():
            return None
        from xlii.atomicio import write_text_atomic

        path = desk / "theses.md"
        write_text_atomic(path, render_ledger(owner, base=base))
        return path
    except Exception:  # noqa: BLE001 — the page is a courtesy; the ledger is the file
        return None
