"""Budget hints — soft caps that speak up, never stop (proposals/brains.md B5).

``cfg.brain_budgets`` maps a target to caps in USD per window:

    {"agent:iris": {"day": 3}, "brain:gig:meta-muse": {"month": 20}}

After a ledger append, every cap a new line touches is summed over its
window (local day · calendar month). The first time a window's total reaches
its cap, one hint is queued — ``<config>/ledger/hints-pending.jsonl`` — and
the window is marked in ``hints-shown.json`` so it is never raised again
until the next window. The face's idle tick and the REPL's turn end drain
the queue onto the tape. Nothing here can stop a brain, pause an agent, or
fail a turn: unpriced lines (no ``pricing`` entry) never count toward a cap.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

WINDOWS = {"day": "today", "month": "month"}
CREDITS_DAY_KEY = "credits_day"
# Only seats listed here may carry a hard-stopping cap in cfg.brain_budgets
# (proposals/quentin-seat.md §4): every other seat's figures remain soft hints
# that speak up and never stop.
STOP_SEATS = frozenset({"quentin"})
_PENDING = "hints-pending.jsonl"
_SHOWN = "hints-shown.json"


@dataclass(frozen=True)
class SeatStopCaps:
    """Hard daily spend caps for a stopping seat (``quentin`` only)."""

    seat: str
    day_usd: Optional[float] = None
    credits_day: Optional[int] = None
    stop: bool = True


def _dir(base: Optional[Path]) -> Path:
    from xlii.brain_ledger import ledger_dir

    return base or ledger_dir()


def parse_budgets(cfg: Any) -> list[tuple[str, str, str, float]]:
    """``[(kind, name, window, usd)]`` from ``cfg.brain_budgets``; bad rows dropped."""
    raw = getattr(cfg, "brain_budgets", None) or {}
    out: list[tuple[str, str, str, float]] = []
    if not isinstance(raw, dict):
        return out
    for target, caps in raw.items():
        kind, _, name = str(target).partition(":")
        if kind not in ("agent", "brain") or not name or not isinstance(caps, dict):
            continue
        for window, usd in caps.items():
            if window not in WINDOWS:
                continue
            try:
                cap = float(usd)
            except (TypeError, ValueError):
                continue
            if cap > 0:
                out.append((kind, name, window, cap))
    return out


def seat_stop_caps(cfg: Any, seat: str = "quentin") -> Optional[SeatStopCaps]:
    """Read *seat*'s hard daily stopping caps from ``cfg.brain_budgets``, or None.

    Only seats in :data:`STOP_SEATS` (``quentin``) with explicit ``stop: True``
    on ``agent:<seat>`` ever stop. Every other seat's entry remains a soft hint.
    """
    who = str(seat or "").strip().lower()
    if who not in STOP_SEATS:
        return None
    raw = getattr(cfg, "brain_budgets", None) or {}
    if not isinstance(raw, dict):
        return None
    row = raw.get(f"agent:{who}")
    if not isinstance(row, dict) or row.get("stop") is not True:
        return None
    day_usd: Optional[float] = None
    if "day" in row and not isinstance(row["day"], bool):
        try:
            val = float(row["day"])
            if val > 0:
                day_usd = round(val, 4)
        except (TypeError, ValueError):
            pass
    credits_day: Optional[int] = None
    if CREDITS_DAY_KEY in row and not isinstance(row[CREDITS_DAY_KEY], bool):
        try:
            cval = int(row[CREDITS_DAY_KEY])
            if cval > 0:
                credits_day = cval
        except (TypeError, ValueError):
            pass
    if day_usd is None and credits_day is None:
        return None
    return SeatStopCaps(seat=who, day_usd=day_usd, credits_day=credits_day, stop=True)


def set_seat_stop_caps(
    cfg: Any,
    seat: str,
    *,
    day_usd: Optional[float] = None,
    credits_day: Optional[int] = None,
    stop: Optional[bool] = None,
    save: bool = True,
) -> dict[str, Any]:
    """Update ``cfg.brain_budgets['agent:<seat>']`` for a stopping seat.

    Raises :class:`ValueError` if *seat* is not in :data:`STOP_SEATS` or a cap
    value is invalid. When *save* is True and *cfg* has ``save()``, persists
    ``config.json``.
    """
    who = str(seat or "").strip().lower()
    if who not in STOP_SEATS:
        allowed = ", ".join(sorted(STOP_SEATS))
        raise ValueError(f"stopping daily caps are only supported for {allowed} (got {seat!r})")
    raw = getattr(cfg, "brain_budgets", None)
    budgets = dict(raw) if isinstance(raw, dict) else {}
    key = f"agent:{who}"
    row = dict(budgets.get(key)) if isinstance(budgets.get(key), dict) else {}
    if day_usd is not None:
        if isinstance(day_usd, bool) or float(day_usd) < 0:
            raise ValueError("daily dollar cap must be >= 0 (0 clears it)")
        if float(day_usd) == 0:
            row.pop("day", None)
        else:
            row["day"] = round(float(day_usd), 4)
    if credits_day is not None:
        if isinstance(credits_day, bool) or int(credits_day) < 0:
            raise ValueError("daily Cannon Credits cap must be >= 0 (0 clears it)")
        if int(credits_day) == 0:
            row.pop(CREDITS_DAY_KEY, None)
        else:
            row[CREDITS_DAY_KEY] = int(credits_day)
    if stop is False:
        row["stop"] = False
    elif stop is True or (day_usd is not None and float(day_usd) > 0) or (credits_day is not None and int(credits_day) > 0):
        row["stop"] = True
    budgets[key] = row
    cfg.brain_budgets = budgets
    if save and callable(getattr(cfg, "save", None)):
        cfg.save()
    return row


def _period_id(window: str, now: float) -> str:
    return time.strftime("%Y-%m-%d" if window == "day" else "%Y-%m", time.localtime(now))


def _load_shown(base: Optional[Path]) -> dict:
    try:
        data = json.loads((_dir(base) / _SHOWN).read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_shown(shown: dict, base: Optional[Path]) -> None:
    from xlii.atomicio import write_text_atomic

    try:
        write_text_atomic(_dir(base) / _SHOWN, json.dumps(shown, indent=1) + "\n")
    except OSError:
        pass  # worst case the same hint is raised once more


def crossed(cfg: Any, new_lines: Iterable[dict], *, now: Optional[float] = None,
            base: Optional[Path] = None) -> list[dict]:
    """Caps the *new_lines* pushed to or past their cap this window, each
    once per window. Marks them shown. Returns hint dicts."""
    from xlii.brain_ledger import read_lines, window_start

    budgets = parse_budgets(cfg)
    lines = list(new_lines)
    if not budgets or not lines:
        return []
    t = time.time() if now is None else now
    touched = {("agent", str(r.get("agent") or "")) for r in lines}
    touched |= {("brain", str(r.get("brain") or "")) for r in lines}
    shown = _load_shown(base)
    hints: list[dict] = []
    cache: dict[str, list[dict]] = {}
    for kind, name, window, cap in budgets:
        if (kind, name) not in touched:
            continue
        key = f"{kind}:{name}|{window}|{_period_id(window, t)}"
        if key in shown:
            continue
        if window not in cache:
            # This body's lines only: a cap is a local hint, and the throne's
            # copies of node ledgers are not this body's spending.
            cache[window] = read_lines(window_start(WINDOWS[window], now=t), base=base, nodes=False)
        spent = sum(float(r["usd"]) for r in cache[window]
                    if r.get("usd") is not None and str(r.get(kind) or "") == name)
        if spent + 1e-9 < cap:
            continue
        shown[key] = round(t, 3)
        when = "today" if window == "day" else "this month"
        who = name if kind == "agent" else f"brain {name}"
        hints.append({
            "ts": round(t, 3), "key": key,
            "text": f"budget · {who} spent ${spent:.2f} {when} "
                    f"(soft cap ${cap:.2f}) · nothing was stopped",
        })
    if hints:
        _save_shown(shown, base)
    return hints


def queue(hints: Iterable[dict], *, base: Optional[Path] = None) -> None:
    rows = list(hints)
    if not rows:
        return
    path = _dir(base) / _PENDING
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(h) + "\n" for h in rows))
    except OSError:
        pass  # budget hints are best-effort; a full disk must not break the turn


def drain(*, base: Optional[Path] = None) -> list[dict]:
    """Take every queued hint (oldest first) and clear the queue."""
    path = _dir(base) / _PENDING
    try:
        text = path.read_text(encoding="utf-8")
        path.unlink()
    except OSError:
        return []
    out: list[dict] = []
    for raw in text.splitlines():
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("text"):
            out.append(row)
    return out


def check_after_append(agent: Any, lines: list[dict]) -> list[dict]:
    """The ledger's hook: queue any newly crossed cap. Never raises."""
    try:
        hints = crossed(getattr(agent, "cfg", None), lines)
        queue(hints)
        return hints
    except Exception:
        return []
