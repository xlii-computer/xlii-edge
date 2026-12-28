"""The evaluator pass — relevance and materiality for what the watchers fetched (E3).

proposals/watch-engine.md E3: new headlines are scored through the evaluator
seam (``xlii/evaluator.py``: state + typed questions in, calibrated numbers
out) so a frontier brain wakes for the one item in a hundred that matters —
the token governor. Two questions per headline, batched per subject:

    relevance    noul  — is this about the subject itself, not a namesake?
    materiality  score — listicle · routine · notable · material

Code owns the thresholds (``MATERIAL_AT``); the evaluator only scores. With
no evaluator configured (``watch.evaluator`` unset) the **keyword fallback**
runs — a word list, no model, nothing breaks. Either way the verdicts land
in the store as ``score`` rows beside the headline they grade (one per
headline key, deduped across sources by title), and the ``material``
trigger condition reads them. Evaluator spend lands in the brain ledger
under ``agent: watch``.

Laws: verdicts go to code, never to a writer model; a day's scoring is capped
(``watch.score_cap``); the pass runs after the tick, never on a model's turn.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from xlii.evaluator import MAX_RANK_ITEMS
from xlii.watch_engine import _day, _load_json, _root, _save_json, append_observations, read_observations

MATERIAL_AT = 0.67            # materiality (0–1) at or above which a headline is "material"
RELEVANT_AT = 0.5             # relevance (0–1) below which a headline is a namesake, not scored material
BATCH = 24                    # headlines per evaluator call (two questions each; MAX_RANK_ITEMS is the wire's cap)
DEFAULT_DAILY_CAP = 200       # headlines scored per local day across every subject; 0 = no judge calls at all
assert BATCH * 2 <= MAX_RANK_ITEMS, "a batch's two questions per headline must fit the wire's per-call cap"
LEVELS = [
    "a listicle, a rerun, a price-target roundup or promotional copy",
    "routine coverage: an ordinary move, a product note, an analyst reiterating",
    "notable but expected: scheduled earnings, a known launch, guidance in line",
    (
        "material: a deal, a downgrade or upgrade, guidance changed, a filing, a lawsuit, "
        "an outage, a recall, a probe, a leadership change — it moves the thesis"
    ),
]

# the keyword fallback: words that make a headline material, and words that
# make it noise — no model, deterministic, visible in the row (backend: keyword)
_MATERIAL_WORDS = (
    "downgrade", "upgrade", "guidance", "earnings", "beats", "misses", "miss ", "beat ", "lawsuit",
    "sues", "settlement", "recall", "outage", "breach", "hack", "acqui", "merger", "takeover", "buyout",
    "layoff", "cuts jobs", "probe", "investigation", "subpoena", "sec ", "doj", "ftc", "antitrust",
    "bankrupt", "chapter 11", "delist", "s-1", "ipo", "files for", "dividend", "buyback", "split",
    "ceo", "cfo", "resigns", "steps down", "appoints", "halted", "fda", "approval", "rejects", "tariff",
    "export ban", "sanction", "strike", "shortage", "contract", "deal", "partnership", "spin-off", "spinoff",
)
_NOISE_WORDS = (
    "stocks to buy", "top 10", "top 5", "best stocks", "should you buy", "is it time", "vs.", " vs ",
    "price prediction", "what to know", "here's why", "heres why", "motley fool", "zacks", "3 reasons",
    "5 things", "why shares", "could soar", "millionaire", "retire", "dividend stocks to",
)
_WORD = re.compile(r"[a-z0-9]+")


def scores_dir(base: Optional[Path]) -> Path:
    return _root(base) / "scores"


def _stamp(base: Optional[Path]) -> dict:
    s = _load_json(scores_dir(base) / "stamp.json", {})
    return s if isinstance(s, dict) else {}


def _save_stamp(stamp: dict, base: Optional[Path]) -> bool:
    return _save_json(scores_dir(base) / "stamp.json", stamp)


@contextmanager
def score_lock(base: Optional[Path] = None) -> Iterator[bool]:
    """Non-blocking, the tick lock's idiom: the daemon and the face both run
    a scoring pass a minute; a second runner mid-pass gets False and skips,
    so one headline is judged (and paid for) once."""
    d = scores_dir(base)
    try:
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(d / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield False
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def evaluator_name(cfg: Any) -> str:
    """``watch.evaluator``: a registered backend name (jev/typesafe, clef, …)
    or '' — the keyword fallback. The owner chooses to spend."""
    raw = (getattr(cfg, "watch", None) or {}).get("evaluator") if cfg is not None else None
    name = str(raw or "").strip().lower()
    if name in ("", "keyword", "none", "off"):
        return ""
    from xlii.brain_posture import PARANOID, brain_posture

    if brain_posture() == PARANOID:
        # paranoid skips background model work to other providers (owner, 2026-12-13,
        # answer 5): the keyword fallback scores, and nothing is sent (F1b). Under
        # one-brain the named judge moves to the designated provider (evaluator.get_backend).
        return ""
    return name


def daily_cap(cfg: Any) -> int:
    raw = (getattr(cfg, "watch", None) or {}).get("score_cap") if cfg is not None else None
    try:
        return max(0, int(raw)) if raw is not None else DEFAULT_DAILY_CAP
    except (TypeError, ValueError):
        return DEFAULT_DAILY_CAP


def title_key(title: str) -> str:
    """The same story from two sources: the first eight words, lower-cased,
    punctuation out — one key."""
    words = _WORD.findall(str(title or "").lower())
    return " ".join(words[:8])


# ----------------------------------------------------------------- the keyword fallback

def keyword_score(title: str, subject: str, label: str = "") -> tuple[float, float]:
    """``(relevance, materiality)`` from word lists alone."""
    low = " " + " ".join(str(title or "").lower().split()) + " "
    names = [n.lower() for n in (subject, label) if n]
    relevance = 1.0 if any(f" {n} " in low or n in low.replace("'s", "") for n in names) else 0.3
    if any(w in low for w in _NOISE_WORDS):
        return relevance, 0.1
    hits = sum(1 for w in _MATERIAL_WORDS if w in low)
    materiality = 0.25 if hits == 0 else (0.72 if hits == 1 else 0.9)
    return relevance, materiality


# ----------------------------------------------------------------- the evaluator pass

def _questions(entry: dict, rows: list[dict]) -> dict:
    subj = str(entry.get("subject") or "")
    name = str(entry.get("label") or subj)
    q: dict = {}
    for i, _ in enumerate(rows):
        q[f"rel{i}"] = {
            "type": "noul",
            "instructions": f"Headline {i} of the state. Is it about {name} ({subj}) itself — the company "
                            "or security — rather than a namesake, a different company, or a passing mention?",
            "criteria": {"about_the_subject": "the story's subject is this company or security"},
        }
        q[f"mat{i}"] = {
            "type": "score",
            "instructions": f"Headline {i} of the state. How material is it to someone holding {name}? "
                            "Grade the headline alone; do not guess beyond it.",
            "criteria": LEVELS,
        }
    return q


def _state(entry: dict, rows: list[dict]) -> dict:
    return {
        "subject": entry.get("subject"), "label": entry.get("label") or "",
        "headlines": [{"i": i, "title": str(r.get("title") or "")[:300], "publisher": str(r.get("publisher") or "")[:80],
                       "published": str(r.get("published") or "")[:40]} for i, r in enumerate(rows)],
    }


def _spend_lines(out: dict, backend: str, now: float) -> list[dict]:
    """The evaluator's usage as brain-ledger lines (agent: watch). The wire's
    usage keys vary by vendor; every known spelling is read, none assumed."""
    usage = out.get("usage") if isinstance(out, dict) else None
    if not isinstance(usage, dict):
        return []
    tin = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    tout = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    if tin + tout <= 0 and usage.get("total_tokens"):
        tin = int(usage.get("total_tokens") or 0)
    cost = usage.get("cost_usd", usage.get("cost"))
    try:
        usd = None if cost is None else round(float(cost), 6)
    except (TypeError, ValueError):
        usd = None
    if tin + tout <= 0 and usd is None:
        return []
    return [{"ts": round(now, 3), "surface": "watch", "agent": "watch", "brain": f"evaluator:{backend}",
             "model": str(out.get("model") or usage.get("model") or ""), "role": "judges",
             "in": tin, "cached": int(usage.get("cached_tokens") or 0), "out": tout, "usd": usd}]


def _verdicts(out: dict, n: int) -> list[tuple[float, float]]:
    """``[(relevance, materiality)]`` from a verdict blob; a missing or
    malformed answer reads as unknown (0.5, 0.5) — never a crash."""
    answers = out.get("answers") if isinstance(out, dict) else None
    answers = answers if isinstance(answers, dict) else {}
    res = []
    for i in range(n):
        rel = answers.get(f"rel{i}") or {}
        mat = answers.get(f"mat{i}") or {}
        try:
            r = float(rel.get("noul"))
        except (TypeError, ValueError, AttributeError):
            r = 0.5
        try:
            s = float(mat.get("score"))
            m = max(0.0, min(1.0, s / (len(LEVELS) - 1)))
        except (TypeError, ValueError, AttributeError):
            m = 0.5
        res.append((max(0.0, min(1.0, r)), m))
    return res


def score_new(cfg: Any, *, now: Optional[float] = None, base: Optional[Path] = None,
              evaluate: Any = None) -> dict:
    """Score the headlines the watchers appended since the last pass: one
    ``score`` row per headline key (deduped across sources by title), through
    the configured evaluator or the keyword fallback. Returns a small report.
    Never raises; runs after the tick in every runner."""
    t = time.time() if now is None else now
    rep: dict = {"scored": 0, "material": 0, "duplicates": 0, "backend": evaluator_name(cfg) or "keyword",
                 "errors": [], "capped": False, "skipped": False}
    with score_lock(base) as held:
        if not held:
            rep["skipped"] = True                     # another runner is mid-pass: its stamp will cover these rows
            return rep
        _score_new_locked(cfg, rep, t, base, evaluate)
    return rep


def _score_new_locked(cfg: Any, rep: dict, t: float, base: Optional[Path], evaluate: Any) -> None:
    try:
        stamp = _stamp(base)
        since = float(stamp.get("ts") or 0)
        day = _day(t)
        count = int(stamp.get("count") or 0) if stamp.get("day") == day else 0
        cap = daily_cap(cfg)
        news = [r for r in read_observations(since=since, kind="news", base=base) if float(r.get("ts") or 0) > since]
        if not news:
            return
        from xlii.watch_engine import load_radar

        radar = {str(e.get("subject") or ""): e for e in load_radar(base)}
        scored_keys = {r.get("key") for r in read_observations(since=t - 14 * 86400, kind="score", base=base)}
        seen_titles: dict[tuple[str, str], str] = {}
        by_subject: dict[str, list[dict]] = {}
        out_rows: list[dict] = []
        newest = since
        for r in sorted(news, key=lambda x: float(x.get("ts") or 0)):
            newest = max(newest, float(r.get("ts") or 0))
            subj = str(r.get("subject") or "")
            key = str(r.get("key") or hashlib.sha1(f"{subj}\n{r.get('title')}".encode("utf-8")).hexdigest()[:16])
            if f"score:{key}" in scored_keys:
                continue
            tk = (subj, title_key(str(r.get("title") or "")))
            if tk in seen_titles:
                out_rows.append({"subject": subj, "kind": "score", "key": f"score:{key}", "news_key": key,
                                 "title": str(r.get("title") or "")[:200], "dup_of": seen_titles[tk],
                                 "relevance": None, "materiality": None, "material": False, "backend": "dedupe"})
                rep["duplicates"] += 1
                continue
            seen_titles[tk] = key
            by_subject.setdefault(subj, []).append({**r, "_key": key})
        backend = evaluator_name(cfg)
        if backend and cap == 0:
            # score_cap 0 is the owner's "spend nothing": the word list scores everything
            rep["capped"] = True
            rep["backend"] = "keyword"
            backend = ""
        left_behind: list[float] = []          # rows the cap left for tomorrow: the stamp stays before them
        for subj, rows in by_subject.items():
            entry = radar.get(subj) or {"subject": subj, "label": ""}
            i = 0
            while i < len(rows):
                if cap and count >= cap:
                    rep["capped"] = True
                    left_behind.extend(float(r.get("ts") or 0) for r in rows[i:])
                    break
                room = len(rows) - i if not cap else min(BATCH, len(rows) - i, cap - count)
                batch = rows[i:i + max(1, min(BATCH, room))]
                verdicts: list[tuple[float, float]]
                used = "keyword"
                if backend:
                    try:
                        fn = evaluate
                        if fn is None:
                            from xlii.evaluator import evaluate as _ev

                            fn = lambda state, questions, **kw: _ev(state, questions, backend=backend, cfg=cfg)  # noqa: E731
                        out = fn(_state(entry, batch), _questions(entry, batch))
                        verdicts = _verdicts(out, len(batch))
                        used = backend
                        lines = _spend_lines(out, backend, t)
                        if lines:
                            from xlii.brain_ledger import append_lines

                            append_lines(lines)
                    except Exception as e:  # noqa: BLE001 — the judge is down: the word list stands in, and says so
                        rep["errors"].append(f"{backend}: {type(e).__name__}: {e}")
                        verdicts = [keyword_score(str(r.get("title") or ""), subj, str(entry.get("label") or "")) for r in batch]
                else:
                    verdicts = [keyword_score(str(r.get("title") or ""), subj, str(entry.get("label") or "")) for r in batch]
                for r, (rel, mat) in zip(batch, verdicts):
                    material = rel >= RELEVANT_AT and mat >= MATERIAL_AT
                    out_rows.append({"subject": subj, "kind": "score", "key": f"score:{r['_key']}", "news_key": r["_key"],
                                     "title": str(r.get("title") or "")[:200], "link": str(r.get("link") or ""),
                                     "relevance": round(rel, 3), "materiality": round(mat, 3), "material": material,
                                     "backend": used})
                    rep["scored"] += 1
                    rep["material"] += int(material)
                    count += 1
                i += len(batch)
        if out_rows:
            append_observations(out_rows, source="score", runner="score", now=t, base=base)
        if left_behind:
            newest = min(newest, min(left_behind) - 0.001)
        if not _save_stamp({"ts": newest, "day": day, "count": count}, base):
            rep["errors"].append("scores/stamp.json not written — the next pass re-reads from the last stamp")
    except Exception as e:  # noqa: BLE001 — a scoring pass never raises into a runner
        rep["errors"].append(f"score pass: {type(e).__name__}: {e}")


def material_rows(subject: str, *, since: float = 0.0, base: Optional[Path] = None) -> list[dict]:
    """The material scores for *subject* since *since*, newest last."""
    return [r for r in read_observations(subject, since=since, kind="score", base=base) if r.get("material")]
