"""The routing check (proposals/house-map.md M2–M3).

Owner, 2026-11-03: "it should have a jev/clef/cloudflare evaluation toggle is
agent routing. on basically every query it could be used" — then "the hint …
the toggle in the config page of it being local vs vender1,2,3,etc. all the
eval apis are dirt cheap anyways".

Beside each of Mojo's turns, one question: *Mojo answers it*, or *seat X* for
each seat on the house map. When the pick differs from what Mojo did and is
sure enough (:data:`FLOOR`), the owner gets one dismissable hint whose line
asks that seat. It never hands anything off by itself: the reflex keeps stage
1 and Mojo keeps the conversation.

``cfg.routing_evaluator`` picks the judge: ``""``/``off``; ``local`` — code,
the map's own overlap score, free and offline; or any evaluator backend
(``typesafe`` = Jev, ``clef``, ``gemini``, a ``register_backend`` name). A
vendor call that fails or is slow says nothing: today's turn, unchanged.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any, Optional

FLOOR = 0.6                    # proposals/house-map.md Open: the owner tunes it after a week of hints
OWN = 2.0                      # local: the least a seat's own word weighs (name, card, task); its description's weigh 1.0
SPAN = 10                      # local: the counted words of an ask one seat word carries
LOCAL = "local"
MOJO = "mojo"
TIMEOUT_S = 20
JOIN_S = 3.0                   # after the reply, how long the hint may still take
BACKEND_LABELS = {"typesafe": "Jev (TypeSafe)", "clef": "Clef (Cloudflare)", "gemini": "Gemini"}


@dataclass(frozen=True)
class Pick:
    seat: str
    confidence: float
    by: str                    # local · the backend's name


def choice_of(cfg: Any) -> str:
    """The configured judge, lowercased; '' when the check is off."""
    v = str(getattr(cfg, "routing_evaluator", "") or "").strip().lower()
    return "" if v in ("", "off", "none") else v


def label_of(name: str) -> str:
    return "local" if name == LOCAL else BACKEND_LABELS.get(name, name)


def key_state(name: str) -> str:
    """``key set`` · ``no key`` for a vendor judge, '' when it needs none or
    this process cannot tell without raising the keyring (the vault is read
    only when its master key is already in the environment)."""
    import os

    from xlii.evaluator import _BACKENDS

    env = str(getattr(_BACKENDS.get(name), "key_env", "") or "")
    if not env:
        return ""
    if os.environ.get(env, "").strip():
        return "key set"
    if not (os.environ.get("XLII_VAULT_KEY", "").strip() or os.environ.get("XLI_VAULT_KEY", "").strip()):
        return ""
    try:
        from xlii.vault import Vault

        ns = str(getattr(_BACKENDS[name], "vault_ns", "") or "")
        got = Vault.unlock(create_if_missing=False).get(ns).get(env)
        return "key set" if got and str(got).strip() else "no key"
    except Exception:  # noqa: BLE001 — an unreadable vault says nothing on the row
        return ""


def options() -> list[tuple[str, str]]:
    """``(value, label)`` for the Config row: off, local, then every
    registered evaluator backend, each with its key state when known."""
    from xlii.evaluator import _BACKENDS

    out = [("off", "off"), (LOCAL, "local — code, free, offline")]
    for name in sorted(_BACKENDS):
        state = key_state(name)
        out.append((name, BACKEND_LABELS.get(name, name) + (f" · {state}" if state else "")))
    return out


def set_choice(cfg: Any, value: str) -> bool:
    """Write the Config row's pick; False for a value no option has."""
    v = str(value or "").strip().lower()
    if v not in {k for k, _ in options()}:
        return False
    cfg.routing_evaluator = "" if v == "off" else v
    return True


# ------------------------------------------------------------------ the judges


def _seat_words(seat: Any, tasks: list) -> dict[str, float]:
    """What a seat answers to, with weights: its name, its cards, the tasks
    whose steps ask it, the words of what it is."""
    from xlii.plugin import intent_tokens

    w: dict[str, float] = {}

    def add(text: str, weight: float) -> None:
        for tok in intent_tokens(text.replace("-", " ").replace("_", " ")):
            w[tok] = max(w.get(tok, 0.0), weight)

    add(seat.name, 3.0)
    for c in seat.cards:
        add(c, 2.5)
    for t in tasks:
        if seat.name in t.seats():
            add(t.name, OWN)
    add(seat.what, 1.0)
    return w


_ABOUT = re.compile(r"\b(?:explain|what(?:'s|\s+is|\s+are|\s+does|\s+do)|how\s+(?:do|does|would|can|should)\s+i|"
                    r"how\s+to\s+use|tell\s+me\s+about|which\s+(?:seat|agent|task|card))\b", re.IGNORECASE)


def local_pick(ask: str, m: Any) -> Optional[Pick]:
    """Code's pick: the seat whose words overlap the ask most. ``None`` when no
    seat's words appear at all, or when the ask is a question about the house
    itself — what a task is, how to use it — which is Mojo's to answer from the
    map (2026-11-03: "explain the yt-study task" was sent on to scribe).

    The confidence is two things multiplied: how far the seat is ahead of the
    runner-up, and how much of the ask its words cover (:data:`SPAN`). A pick
    also needs one word from the seat's name, a card or a task
    (:data:`OWN`): the words of a seat's description are ordinary talk and
    only add to it. 2026-12-06: a 34-word answer about CNC setups was offered
    to stack at 1.0 for "other", a word of stack's description that no second
    seat had."""
    from xlii.plugin import intent_tokens

    if _ABOUT.search(str(ask or "")):
        return None
    toks = set(intent_tokens(ask))
    if not toks or not m.seats:
        return None
    scores = []
    for s in m.seats:
        words = _seat_words(s, m.tasks)
        hits = [words[t] for t in toks if t in words]
        scores.append((sum(hits), s.name, hits))
    scores.sort(reverse=True)
    best, name, hits = scores[0]
    if best <= 0 or max(hits) < OWN:
        return None
    second = scores[1][0] if len(scores) > 1 else 0.0
    ahead = best / (best + second)
    covered = min(1.0, len(hits) * SPAN / len(toks))
    return Pick(seat=name, confidence=round(ahead * covered, 3), by=LOCAL)


def vendor_pick(ask: str, m: Any, backend: str, cfg: Any = None) -> Optional[Pick]:
    """One evaluator ``choice`` over Mojo and the map's seats."""
    from xlii.evaluator import evaluate
    from xlii.house_map import compact

    criteria = {MOJO: "Mojo answers it itself: conversation, a plain question, or more than one seat's work"}
    for s in m.seats:
        criteria[s.name] = s.what or s.name
    questions = {"route": {
        "type": "choice",
        "instructions": ("Which one should take the owner's ask? Pick the seat whose cards and tasks (in the "
                         "house map) do this work; pick mojo when no one seat's hands fit, when it is "
                         "conversation, or when it is a question about the house itself — what a task, seat or "
                         "card is or how to use it, which Mojo answers from the map."),
        "criteria": criteria,
    }}
    blob = evaluate({"ask": ask, "house": compact(m)}, questions, backend=backend, cfg=cfg, timeout=TIMEOUT_S)
    _ledger(backend, blob)
    ans = ((blob or {}).get("answers") or {}).get("route") or {}
    choice = ans.get("choice")
    if not isinstance(choice, str) or choice not in criteria:
        return None
    try:
        conf = float(ans.get("confidence"))
    except (TypeError, ValueError):
        conf = 0.0
    return Pick(seat=choice, confidence=round(conf, 3), by=backend)


def _ledger(backend: str, blob: Any) -> None:
    """One token-ledger line for a vendor check (``surface=routing``). The
    price is unknown here, so ``usd`` stays empty, as for any unpriced model."""
    try:
        import time

        from xlii.brain_ledger import append_lines

        usage = (blob or {}).get("usage") or {}
        judge = (blob or {}).get("judge") or {}
        if judge.get("provider"):              # the brain posture moved the judge: name who answered
            backend = f"{backend}→{judge['provider']}"
        tin, tout = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
        if tin + tout <= 0:
            return
        append_lines([{"ts": round(time.time(), 3), "surface": "routing", "agent": "routing-check",
                       "brain": f"evaluator:{backend}", "model": backend, "role": "judges",
                       "in": tin, "cached": 0, "cache_write": 0, "out": tout, "usd": None}])
    except Exception:  # noqa: BLE001 — a lost ledger line never costs the hint
        pass


def check(ask: str, m: Any, judge: str, cfg: Any = None) -> Optional[Pick]:
    """The configured judge's pick. Never raises: a failure is no pick."""
    try:
        if judge == LOCAL:
            return local_pick(ask, m)
        from xlii.brain_posture import PARANOID, brain_posture

        if brain_posture() == PARANOID:
            # paranoid: the map's own overlap score, code, offline; no second model
            # call beside every one of Mojo's turns (F1b; under one-brain the vendor
            # judge moves to the designated provider in evaluator.get_backend)
            return local_pick(ask, m)
        return vendor_pick(ask, m, judge, cfg)
    except Exception:  # noqa: BLE001 — the check is a hint; a failure says nothing
        return None


def hint(pick: Optional[Pick], handed: list[str], ask: str, *, floor: float = FLOOR) -> Optional[tuple[str, str]]:
    """``(by, line)`` for the hint row, or ``None``: no pick, below the floor,
    the same seat Mojo handed it to, or Mojo itself (Mojo already answered)."""
    if pick is None or pick.confidence < floor or pick.seat == MOJO:
        return None
    if pick.seat in handed:
        return None
    by = f"{label_of(pick.by)} would hand this to {pick.seat}"
    return by, f"@{pick.seat} {' '.join(str(ask).split())}"


# ------------------------------------------------------------------ the run


class Running:
    """The check on its own thread, started with the turn and read after it."""

    def __init__(self, ask: str, judge: str, cfg: Any = None, xli_dir: Any = None) -> None:
        self._pick: Optional[Pick] = None
        self._thread = threading.Thread(target=self._run, args=(ask, judge, cfg, xli_dir),
                                        name="routing-check", daemon=True)
        self._thread.start()

    def _run(self, ask: str, judge: str, cfg: Any, xli_dir: Any) -> None:
        try:
            from xlii.house_map import current

            self._pick = check(ask, current(xli_dir), judge, cfg)
        except Exception:  # noqa: BLE001
            self._pick = None

    def result(self, timeout: float = JOIN_S) -> Optional[Pick]:
        self._thread.join(timeout)
        return None if self._thread.is_alive() else self._pick


def start(ask: str, cfg: Any = None, xli_dir: Any = None) -> Optional[Running]:
    """The check for this turn, when one is configured; else ``None``."""
    judge = choice_of(cfg)
    if not judge or not str(ask or "").strip():
        return None
    return Running(ask, judge, cfg, xli_dir)


def handed_this_turn(history: list) -> list[str]:
    """The seats Mojo posted to with assign_seat after the last owner message
    (the turn's own; a turn may trim older history, never that one)."""
    import json

    start = 0
    for i in range(len(history) - 1, -1, -1):
        if isinstance(history[i], dict) and history[i].get("role") == "user":
            start = i
            break
    out: list[str] = []
    for msg in history[start:]:
        for call in (msg.get("tool_calls") or []) if isinstance(msg, dict) else []:
            fn = (call.get("function") or {}) if isinstance(call, dict) else {}
            if fn.get("name") != "assign_seat":
                continue
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                continue
            seat = str((args or {}).get("seat") or "").strip().lower()
            if seat:
                out.append(seat)
    return out
