"""Quentin's per-film spend ledger & daily stopping caps (proposals/quentin-seat.md §4, #65).

Security & storage invariants:
- No seat — not even ``quentin`` — writes the spend ledger. Ledger files live
  under ``<config>/quentin/ledger/`` (mode ``0o700`` dir, ``0o600`` JSONL files,
  ``flock``-locked append), completely outside ``~/.xlii/agents/quentin/desk/``
  and outside any project ``.xlii/``, and sealed against card access via
  :func:`ledger_refusal` / :func:`command_names_ledger`.
- Ledger lines are appended ONLY by code when a paid line plays under the
  owner's yes (a film task step, a Quentin ``/play`` line, or a Lyria widget
  make). A line refused by a cap or by the owner writes nothing, and lines
  after it never play.
- Dollars and Cannon Credits stand side by side with no invented exchange rate:
  USD lines come from ``instrument_run.proposal_price`` (plus Quentin's own
  model turns from ``brain_ledger``); Cannon Credit lines come from
  ``slopcannon run``'s approved ``max_credits`` ceiling. Each cap stops on its
  own.
- Standalone Lyria widget makes (no film) append to ``_widget.jsonl`` under the
  same directory so daily caps sum them alongside films and model turns.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

LEDGER_SUBDIR = ("quentin", "ledger")
WIDGET_LEDGER = "_widget"
PROPOSALS_FILE = "proposals.json"
PROPOSALS_MAX = 200
PROPOSALS_TTL_S = 7 * 86400.0
_LOCK_NAME = ".ledger.lock"
_PROPOSALS_LOCK = ".proposals.lock"
_FILM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class CapRefusal(ValueError):
    """Raised before sending when a daily dollar or Cannon Credit cap stops paid work."""


@dataclass(frozen=True)
class DailySpend:
    day: str
    model_usd: float
    card_usd: float
    total_usd: float
    credits: int
    entries: int


def state_dir(base: Optional[Path] = None) -> Path:
    """``<config>/quentin`` — house-owned state dir (ledger, proposals, pending widget tokens)."""
    if base is not None:
        p = Path(base)
        return p.parent if p.name == LEDGER_SUBDIR[1] else p
    from xlii.config import global_config_dir

    return global_config_dir() / LEDGER_SUBDIR[0]


def ledger_dir(base: Optional[Path] = None) -> Path:
    """``<config>/quentin/ledger`` — house-owned, off every seat's desk."""
    if base is not None:
        return Path(base)
    return state_dir() / LEDGER_SUBDIR[1]


def proposals_path(base: Optional[Path] = None) -> Path:
    """``<config>/quentin/proposals.json`` — house-owned registry of paid lines quentin proposed."""
    return state_dir(base) / PROPOSALS_FILE


def normalize_film_slug(film: str) -> str:
    """Validate *film* slug (or '' for a standalone widget/direct make)."""
    s = str(film or "").strip()
    if not s:
        return ""
    if not _FILM_RE.fullmatch(s) or ".." in s:
        raise ValueError(f"invalid film name {film!r} (letters, digits, . _ -, up to 64)")
    return s


def film_ledger_path(film: str = "", *, base: Optional[Path] = None) -> Path:
    slug = normalize_film_slug(film)
    name = slug if slug else WIDGET_LEDGER
    return ledger_dir(base) / f"{name}.jsonl"


def ledger_refusal(path: str | Path) -> str:
    """'' unless *path* (as spelled, or its real target) is or lies inside
    ``<config>/quentin`` (ledger, proposal registry, pending tokens — sealed
    from cards/seats, like ``grants_refusal``)."""
    try:
        roots = (state_dir(), ledger_dir())
        spots = {
            p
            for r in roots
            for p in (os.path.abspath(str(r)), os.path.realpath(str(r)))
        }
        spelled = os.path.abspath(os.path.expanduser(str(path)))
        real = os.path.realpath(spelled)
    except (OSError, ValueError, TypeError):
        return ""
    for p in (spelled, real):
        for spot in spots:
            if p == spot or p.startswith(spot.rstrip(os.sep) + os.sep):
                return "refused: quentin's spend ledger is house-owned (no seat or card may write or open it)"
    return ""


def command_names_ledger(text: str) -> bool:
    """True when *text* mentions quentin's house-owned ledger or proposal registry."""
    raw = str(text or "")
    if not raw:
        return False
    norm = raw.replace("\\", "/")
    for root in (state_dir(), ledger_dir()):
        s = str(root)
        real = os.path.realpath(s)
        if s in raw or real in raw:
            return True
    return "quentin/ledger" in norm or "quentin/proposals.json" in norm


@contextlib.contextmanager
def _locked(base: Optional[Path] = None) -> Iterator[Path]:
    root = ledger_dir(base)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    fd = os.open(root / _LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield root
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _local_day(now: Optional[float] = None) -> str:
    t = time.time() if now is None else float(now)
    return time.strftime("%Y-%m-%d", time.localtime(t))


def line_cost(line: str) -> tuple[float, int, str, str]:
    """``(usd, credits, card, action)`` for a ``/play`` line, computed purely by code.

    - USD comes from ``instrument_run.proposal_price(line)`` (card script's
      ``price_usd`` hook).
    - Cannon Credits come from ``slopcannon run``'s approved ``max_credits``
      ceiling (known before anything is sent).
    """
    from xlii.instrument_run import parse_play_line, proposal_price

    text = str(line or "").strip()
    if not text.startswith("/play "):
        return 0.0, 0, "", ""
    try:
        card, steps = parse_play_line(text[len("/play "):])
    except ValueError:
        return 0.0, 0, "", ""
    if len(steps) != 1:
        return 0.0, 0, card, ""
    action_id, params = steps[0]
    usd_val = proposal_price(text)
    usd = round(float(usd_val), 6) if usd_val is not None and usd_val > 0 else 0.0
    credits = 0
    if card == "slopcannon" and action_id == "run":
        raw_mc = params.get("max_credits")
        try:
            mc = int(str(raw_mc or "0").strip())
        except (TypeError, ValueError):
            mc = 0
        if mc > 0:
            credits = mc
    return usd, credits, card, action_id


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def read_film_ledger(film: str = "", *, base: Optional[Path] = None) -> list[dict[str, Any]]:
    """Read-only view of one film's (or standalone widget's) recorded spend lines."""
    return _read_jsonl(film_ledger_path(film, base=base))


def read_day_entries(
    *,
    day: Optional[str] = None,
    now: Optional[float] = None,
    seat: str = "quentin",
    base: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Every recorded card spend line across all films + widget makes for *day*."""
    want_day = day or _local_day(now)
    root = ledger_dir(base)
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for p in sorted(root.glob("*.jsonl")):
        for r in _read_jsonl(p):
            if r.get("day") == want_day and str(r.get("seat") or "quentin") == seat:
                rows.append(r)
    return rows


def daily_spend(
    seat: str = "quentin",
    *,
    now: Optional[float] = None,
    base: Optional[Path] = None,
    ledger_base: Optional[Path] = None,
) -> DailySpend:
    """Today's total spend for *seat*: film/widget card lines + model turns."""
    from xlii.brain_ledger import read_lines, window_start

    t = time.time() if now is None else float(now)
    want_day = _local_day(t)
    entries = read_day_entries(day=want_day, seat=seat, base=base)
    card_usd = 0.0
    credits = 0
    for r in entries:
        try:
            u = float(r.get("usd") or 0.0)
            if u > 0:
                card_usd += u
        except (TypeError, ValueError):
            pass
        try:
            c = int(r.get("credits") or 0)
            if c > 0:
                credits += c
        except (TypeError, ValueError):
            pass
    try:
        model_lines = read_lines(window_start("today", now=t), base=ledger_base, nodes=False)
    except Exception:  # noqa: BLE001
        model_lines = []
    model_usd = 0.0
    for r in model_lines:
        if str(r.get("agent") or "") == seat and r.get("usd") is not None:
            try:
                u = float(r["usd"])
                if u > 0:
                    model_usd += u
            except (TypeError, ValueError):
                pass
    model_usd = round(model_usd, 6)
    card_usd = round(card_usd, 6)
    return DailySpend(
        day=want_day,
        model_usd=model_usd,
        card_usd=card_usd,
        total_usd=round(model_usd + card_usd, 6),
        credits=credits,
        entries=len(entries),
    )


def check_daily_cap(
    cfg: Any,
    *,
    add_usd: float = 0.0,
    add_credits: int = 0,
    seat: str = "quentin",
    now: Optional[float] = None,
    base: Optional[Path] = None,
    ledger_base: Optional[Path] = None,
) -> None:
    """Refuse BEFORE sending if *seat*'s stopping daily cap would be exceeded."""
    from xlii.brain_budget import seat_stop_caps

    caps = seat_stop_caps(cfg, seat)
    if caps is None:
        return
    spent = daily_spend(seat, now=now, base=base, ledger_base=ledger_base)
    usd_add = max(0.0, float(add_usd or 0.0))
    cred_add = max(0, int(add_credits or 0))

    if caps.day_usd is not None:
        if usd_add > 0 and (spent.total_usd + usd_add) > (caps.day_usd + 1e-9):
            raise CapRefusal(
                f"{seat} daily dollar cap reached: today ${spent.total_usd:.2f} + "
                f"this step ${usd_add:.2f} exceeds ${caps.day_usd:.2f}/day "
                f"(raise with `/seat cap {seat} day=<usd>`)"
            )
        if usd_add == 0 and cred_add == 0 and spent.total_usd + 1e-9 >= caps.day_usd:
            raise CapRefusal(
                f"{seat} daily dollar cap reached: today ${spent.total_usd:.2f} of "
                f"${caps.day_usd:.2f}/day (raise with `/seat cap {seat} day=<usd>`)"
            )
    if caps.credits_day is not None:
        if cred_add > 0 and (spent.credits + cred_add) > caps.credits_day:
            raise CapRefusal(
                f"{seat} daily Cannon Credits cap reached: today {spent.credits} + "
                f"this step {cred_add} exceeds {caps.credits_day} credits/day "
                f"(raise with `/seat cap {seat} credits=<n>`)"
            )
        if usd_add == 0 and cred_add == 0 and spent.credits >= caps.credits_day:
            raise CapRefusal(
                f"{seat} daily Cannon Credits cap reached: today {spent.credits} of "
                f"{caps.credits_day} credits/day (raise with `/seat cap {seat} credits=<n>`)"
            )


def check_line_cap(
    cfg: Any,
    line: str,
    *,
    seat: str = "quentin",
    now: Optional[float] = None,
    base: Optional[Path] = None,
    ledger_base: Optional[Path] = None,
) -> tuple[float, int]:
    """Compute ``(usd, credits)`` for *line* and enforce *seat*'s stopping daily cap."""
    usd, credits, _card, _action = line_cost(line)
    if usd > 0 or credits > 0:
        check_daily_cap(
            cfg,
            add_usd=usd,
            add_credits=credits,
            seat=seat,
            now=now,
            base=base,
            ledger_base=ledger_base,
        )
    return usd, credits


def record_play_spend(
    line: str,
    *,
    film: str = "",
    seat: str = "quentin",
    step: str = "",
    usd: Optional[float] = None,
    credits: Optional[int] = None,
    now: Optional[float] = None,
    base: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Append one spend entry to ``<config>/quentin/ledger/<film>.jsonl`` (0600, flock).

    Called ONLY by house code when a paid line plays under the owner's yes.
    Returns the recorded dict, or None if the line had zero USD and zero credits.
    """
    calc_usd, calc_credits, card, action = line_cost(line)
    final_usd = round(float(calc_usd if usd is None else usd), 6)
    final_credits = max(0, int(calc_credits if credits is None else credits))
    if final_usd <= 0 and final_credits <= 0:
        return None
    slug = normalize_film_slug(film)
    t = time.time() if now is None else float(now)
    entry: dict[str, Any] = {
        "ts": round(t, 3),
        "day": _local_day(t),
        "film": slug,
        "seat": str(seat or "quentin"),
        "step": str(step or ""),
        "card": card,
        "action": action,
        "usd": final_usd,
        "credits": final_credits,
        "line": " ".join(str(line or "").split())[:500],
    }
    with _locked(base) as root:
        path = root / f"{slug or WIDGET_LEDGER}.jsonl"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    return entry


def format_cap_status(
    cfg: Any,
    *,
    seat: str = "quentin",
    film: str = "",
    now: Optional[float] = None,
    base: Optional[Path] = None,
    ledger_base: Optional[Path] = None,
) -> str:
    """Human-readable status of *seat*'s daily caps, today's spend, and optional *film* ledger."""
    from xlii.brain_budget import seat_stop_caps

    caps = seat_stop_caps(cfg, seat)
    spent = daily_spend(seat, now=now, base=base, ledger_base=ledger_base)
    cap_parts: list[str] = []
    if caps is None:
        cap_parts.append("stop: off (no hard cap set)")
    else:
        if caps.day_usd is not None:
            cap_parts.append(f"day=${caps.day_usd:.2f}")
        if caps.credits_day is not None:
            cap_parts.append(f"credits_day={caps.credits_day}")
        cap_parts.append("stop=on")
    lines = [
        f"{seat} caps ({spent.day}): {', '.join(cap_parts)}",
        f"today: ${spent.total_usd:.2f} (cards ${spent.card_usd:.2f} + model ${spent.model_usd:.2f}) · "
        f"{spent.credits} Cannon Credits · {spent.entries} paid line(s)",
    ]
    if film:
        rows = read_film_ledger(film, base=base)
        f_usd = round(sum(float(r.get("usd") or 0.0) for r in rows), 4)
        f_cred = sum(int(r.get("credits") or 0) for r in rows)
        lines.append(f"film {film}: ${f_usd:.2f} · {f_cred} Cannon Credits · {len(rows)} paid line(s)")
        for r in rows:
            tag = f"${float(r.get('usd') or 0.0):.2f}" if r.get("usd") else f"{int(r.get('credits') or 0)} cr"
            lines.append(f"  {r.get('day', '?')} · {r.get('step') or r.get('action') or '?'} · {r.get('card') or '?'} · {tag}")
    return "\n".join(lines)


def _proposal_key(line: str) -> str:
    """Canonical SHA-256 of a ``/play`` line, independent of quoting or param order."""
    from xlii.instrument_run import parse_play_line

    text = str(line or "").strip()
    if not text:
        return ""
    if text.startswith("/play "):
        try:
            card, steps = parse_play_line(text[len("/play "):])
            canon = [
                (action_id, sorted((str(k), str(v)) for k, v in params.items() if v not in (None, "")))
                for action_id, params in steps
            ]
            blob = json.dumps({"card": card, "steps": canon}, separators=(",", ":"))
            return hashlib.sha256(blob.encode("utf-8")).hexdigest()
        except ValueError:
            pass
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


@contextlib.contextmanager
def _proposals_locked(base: Optional[Path] = None) -> Iterator[Path]:
    path = proposals_path(base)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    fd = os.open(path.parent / _PROPOSALS_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield path
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _load_proposals(path: Path, now: float) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    cutoff = now - PROPOSALS_TTL_S
    kept: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        try:
            ts = float(v.get("ts") or 0.0)
        except (TypeError, ValueError):
            continue  # a damaged row is no proposal, as an unreadable list is none
        if ts >= cutoff:
            kept[k] = v
    return kept


def register_proposal(
    line: str,
    *,
    film: str = "",
    now: Optional[float] = None,
    base: Optional[Path] = None,
) -> str:
    """Record a ``/play`` line proposed by ``quentin`` in house-owned storage so
    approving it from any other room or ticket row still meets quentin's cap & ledger."""
    from xlii.atomicio import write_text_atomic

    key = _proposal_key(line)
    if not key:
        return ""
    slug = ""
    if film:
        with contextlib.suppress(ValueError):
            slug = normalize_film_slug(film)
    t = time.time() if now is None else float(now)
    with _proposals_locked(base) as path:
        rows = _load_proposals(path, t)
        rows[key] = {"ts": round(t, 3), "film": slug}
        kept = dict(sorted(rows.items(), key=lambda kv: float(kv[1].get("ts") or 0.0))[-PROPOSALS_MAX:])
        write_text_atomic(path, json.dumps(kept, indent=1) + "\n")
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)
    return key


def lookup_proposal(
    line: str,
    *,
    now: Optional[float] = None,
    base: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Return the recorded proposal metadata if *line* was proposed by ``quentin``."""
    key = _proposal_key(line)
    if not key:
        return None
    t = time.time() if now is None else float(now)
    path = proposals_path(base)
    if not path.is_file():
        return None
    return _load_proposals(path, t).get(key)


def _param_paths(params: dict[str, Any]) -> Iterator[Path]:
    for key in ("folder", "output", "image", "file", "path"):
        val = params.get(key)
        if isinstance(val, str) and val.strip() and "://" not in val:
            try:
                yield Path(os.path.expanduser(val.strip())).resolve()
            except OSError:
                continue


def line_targets_quentin_desk(params: dict[str, Any]) -> bool:
    """True when any path param points inside ``~/.xlii/agents/quentin/desk/``."""
    from xlii.agent_desk import agent_desk_root

    desk = agent_desk_root("quentin").resolve()
    for p in _param_paths(params or {}):
        if p == desk or desk in p.parents:
            return True
    return False


def film_from_params(params: dict[str, Any]) -> str:
    """Extract the film slug when a param targets ``~/.xlii/agents/quentin/desk/films/<slug>``."""
    from xlii.agent_desk import agent_desk_root

    films_root = (agent_desk_root("quentin") / "films").resolve()
    for p in _param_paths(params or {}):
        if films_root in p.parents:
            rel = p.relative_to(films_root)
            if rel.parts:
                with contextlib.suppress(ValueError):
                    return normalize_film_slug(rel.parts[0])
    return ""


def play_counts_for_quentin(
    active_seat: str,
    step_line: str,
    params: dict[str, Any],
    *,
    now: Optional[float] = None,
    base: Optional[Path] = None,
) -> tuple[bool, str]:
    """``(applies, film_slug)`` for a paid ``/play`` step.

    Counts for ``quentin`` when:
    1. played in ``quentin``'s room (``active_seat == 'quentin'``), OR
    2. the line matches a proposal registered by ``quentin`` (even when approved
       from another seat's room or from a house ticket's approve rows), OR
    3. any path param targets ``quentin``'s own agent desk (even if the owner
       clicked edit and changed a param before running it in another room).
    """
    desk_film = film_from_params(params or {})
    if str(active_seat or "").strip().lower() == "quentin":
        return True, desk_film
    rec = lookup_proposal(step_line, now=now, base=base)
    if rec is not None:
        return True, str(rec.get("film") or desk_film)
    if line_targets_quentin_desk(params or {}):
        return True, desk_film
    return False, ""


__all__ = [
    "CapRefusal",
    "DailySpend",
    "LEDGER_SUBDIR",
    "PROPOSALS_FILE",
    "WIDGET_LEDGER",
    "check_daily_cap",
    "check_line_cap",
    "command_names_ledger",
    "daily_spend",
    "film_from_params",
    "film_ledger_path",
    "format_cap_status",
    "ledger_dir",
    "ledger_refusal",
    "line_cost",
    "line_targets_quentin_desk",
    "lookup_proposal",
    "normalize_film_slug",
    "play_counts_for_quentin",
    "proposals_path",
    "read_day_entries",
    "read_film_ledger",
    "record_play_spend",
    "register_proposal",
    "state_dir",
]
