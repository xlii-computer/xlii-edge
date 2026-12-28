"""Desk admin's idle auto-lock, and what the admin badge shows.

`/admin unlock` elevates a session (``state.elevated``, read by the capability
gate in ``commands.dispatch_repl_command`` and the high-risk plugin gate in
``plugin.can_subscribe``). Owner 2026-10-28: "unlocking does time out already,
no?" — it did not. Now it does: elevation lapses after ``admin_idle_minutes``
(config.json, 15 by default; 0 = never) with no owner input.

The window lives on the session as an :class:`AdminWindow` (``_admin_window``),
never persisted. ``REPLState.elevated`` is a property over it, so every reader —
``getattr(state, "elevated", False)`` anywhere — sees a lapsed window as locked,
lazily, on the read. A surface with a clock of its own (the face server's idle
loop, the TUI's interval) calls :func:`check` so the lapse is said on the tape
when it happens; the inline REPL says it at the next line typed (:func:`touch`).

A duck-typed state (a test double, a headless context) keeps a plain
``elevated`` attribute; the same functions lapse it by setting that attribute
False once the window has been seen to pass.

The badge (face status bar, TUI status row) reads :func:`snapshot`: elevated,
seconds left, the window, and a refusal counter — :func:`note_refusal` bumps it
when a command or plugin is refused for lack of elevation, and a surface pulses
the badge when it moves.

The owner's input is more than the lines typed at the prompt: an answer to a
confirm or a prompt counts too. The face hears those as client messages, the
TUI as its modals' answers; the inline REPL reads them from stdin, mid-turn,
in code that knows no session — so the loop names its owner for its life
(:func:`owner_at_stdin`) and the stdin readers (``tools.stdin_confirm``,
``console_prompt.request_line``) call :func:`stdin_answered`. Nothing else
reads this process's stdin, so no seat, job or background turn ever touches
the window this way.
"""

from __future__ import annotations

import contextlib
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

DEFAULT_IDLE_MINUTES = 15
# The face Config pane's ring for the knob (0 = never auto-lock).
IDLE_RING = (0, 5, 15, 30, 60)

# The clock the window runs on; tests swap it for a fake.
_clock: Callable[[], float] = time.monotonic
_LOCK = threading.RLock()


@dataclass
class AdminWindow:
    """One session's elevation window. ``on`` is the truth for a REPLState
    (its ``elevated`` property reads it); a duck-typed state keeps its own
    ``elevated`` attribute and uses only the rest."""
    on: bool = False
    last_input: Optional[float] = None   # clock time of the owner's last input while elevated
    refused: int = 0                     # refusals for lack of elevation, this session
    notice: str = ""                     # the one tape line owed after a lapse


def _now(now: Optional[float]) -> float:
    return float(_clock() if now is None else now)


def _window(state: Any) -> Optional[AdminWindow]:
    if state is None:
        return None
    w = getattr(state, "_admin_window", None)
    if isinstance(w, AdminWindow):
        return w
    w = AdminWindow()
    try:
        setattr(state, "_admin_window", w)
    except (AttributeError, TypeError):
        return None   # a slotted / frozen double: no window, no lapse
    return w


def _property_backed(state: Any) -> bool:
    """True for a REPLState: ``elevated`` is the property over the window."""
    return isinstance(getattr(type(state), "elevated", None), property)


def _stored_on(state: Any, w: AdminWindow) -> bool:
    if _property_backed(state):
        return w.on
    return bool(getattr(state, "elevated", False))


def idle_window_s(state: Any) -> float:
    """The auto-lock window in seconds from ``cfg.admin_idle_minutes``; 0 = never."""
    cfg = getattr(state, "cfg", None)
    raw = getattr(cfg, "admin_idle_minutes", DEFAULT_IDLE_MINUTES) if cfg is not None else DEFAULT_IDLE_MINUTES
    try:
        minutes = float(raw)
    except (TypeError, ValueError):
        minutes = float(DEFAULT_IDLE_MINUTES)
    if not math.isfinite(minutes) or minutes <= 0:   # off (or nonsense)
        return 0.0
    return minutes * 60.0


def span_label(window_s: float) -> str:
    """``15 min`` / ``90 s`` — the window in the words the tape line uses."""
    if window_s >= 60 and abs(window_s / 60 - round(window_s / 60)) < 1e-9:
        return f"{int(round(window_s / 60))} min"
    return f"{int(round(window_s))} s"


def clock_label(seconds: int) -> str:
    """``12:04`` (m:ss), ``1:05:00`` past an hour."""
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _lapsed(state: Any, w: AdminWindow, now: float) -> bool:
    window = idle_window_s(state)
    if window <= 0:
        return False
    if w.last_input is None:
        w.last_input = now   # first sight of this elevation: the window starts here
        return False
    return now - w.last_input >= window


def _lapse(state: Any, w: AdminWindow) -> None:
    """Lock now and owe the tape one line. The launch key goes with it, as
    ``/admin lock`` drops it."""
    window = idle_window_s(state)
    w.on = False
    w.last_input = None
    w.notice = f"admin locked — {span_label(window)} idle"
    if not _property_backed(state):
        try:
            state.elevated = False
        except (AttributeError, TypeError):
            pass   # a read-only double: the window still reads as locked
    if hasattr(state, "_admin_launch_key"):
        try:
            del state._admin_launch_key
        except AttributeError:
            pass   # another thread dropped it first


def set_elevated(state: Any, on: bool, *, now: Optional[float] = None) -> None:
    """The REPLState ``elevated`` setter: elevation starts its window at once."""
    w = _window(state)
    if w is None:
        return
    with _LOCK:
        w.on = bool(on)
        w.last_input = _now(now) if on else None
        w.notice = ""


def _apply(state: Any, w: AdminWindow, now: float) -> tuple[bool, bool]:
    """``(elevated, locked_now)`` with the window applied. Called under _LOCK."""
    if not _stored_on(state, w):
        w.last_input = None   # seen locked: the next elevation starts a fresh window
        return False, False
    if _lapsed(state, w, now):
        _lapse(state, w)
        return False, True
    return True, False


def is_elevated(state: Any, *, now: Optional[float] = None) -> bool:
    """Elevated with the window applied — a lapsed window locks here, on the read."""
    w = _window(state)
    if w is None:
        return False if _property_backed(state) else bool(getattr(state, "elevated", False))
    with _LOCK:
        return _apply(state, w, _now(now))[0]


def check(state: Any, *, now: Optional[float] = None) -> bool:
    """Apply the window. True when this call locked the session (the caller
    then says :func:`take_notice` on its tape)."""
    w = _window(state)
    if w is None:
        return False
    with _LOCK:
        return _apply(state, w, _now(now))[1]


def touch(state: Any, *, now: Optional[float] = None) -> str:
    """The owner gave input: a window already past locks first (the input does
    not revive it), else the window restarts. Returns the lapse line owed to
    the tape, once, or ``""``."""
    w = _window(state)
    if w is None:
        return ""
    t = _now(now)
    with _LOCK:
        on, _locked = _apply(state, w, t)
        if on:
            w.last_input = t
        note, w.notice = w.notice, ""
    return note


# Who an answer read from this process's stdin belongs to: the inline REPL's
# touch for its session, set for the loop's life; None anywhere else.
_STDIN_OWNER: Optional[Callable[[], None]] = None


@contextlib.contextmanager
def owner_at_stdin(on_answer: Callable[[], None]) -> Iterator[None]:
    """While the inline REPL loop runs, an answer read from stdin calls
    *on_answer* (the loop's touch). The previous owner comes back on exit."""
    global _STDIN_OWNER
    prev, _STDIN_OWNER = _STDIN_OWNER, on_answer
    try:
        yield
    finally:
        _STDIN_OWNER = prev


def stdin_answered() -> None:
    """The owner answered a confirm or a prompt on stdin: the inline REPL's
    window restarts (or says its lapse) as a typed line does. Never raises."""
    fn = _STDIN_OWNER
    if fn is None:
        return
    try:
        fn()
    except Exception:  # noqa: BLE001 — the window is chrome; the gates read elevation themselves
        pass


def take_notice(state: Any) -> str:
    """The lapse line owed to the tape, once."""
    w = _window(state)
    if w is None:
        return ""
    with _LOCK:
        note, w.notice = w.notice, ""
    return note


def note_refusal(state: Any) -> None:
    """A command or plugin was refused for lack of elevation: the badge pulses."""
    w = _window(state)
    if w is None:
        return
    with _LOCK:
        w.refused += 1


def seconds_left(state: Any, *, now: Optional[float] = None) -> Optional[int]:
    """Whole seconds until the auto-lock; None when locked or with no window."""
    t = _now(now)
    if not is_elevated(state, now=t):
        return None
    window = idle_window_s(state)
    w = _window(state)
    if window <= 0 or w is None or w.last_input is None:
        return None
    return max(0, int(math.ceil(window - (t - w.last_input))))


def snapshot(state: Any, *, now: Optional[float] = None) -> dict[str, Any]:
    """What the badge shows: ``elevated``, ``left_s`` (None = no countdown),
    ``idle_s`` (the window; 0 = never) and ``refused`` (a counter)."""
    t = _now(now)
    on = is_elevated(state, now=t)
    w = _window(state)
    return {
        "elevated": on,
        "left_s": seconds_left(state, now=t) if on else None,
        "idle_s": int(idle_window_s(state)),
        "refused": int(w.refused) if w is not None else 0,
    }


def window_mark(state: Any, *, now: Optional[float] = None, resync_s: float = 60.0) -> tuple:
    """What a sent badge was built from — a surface resends when it changes:
    elevation, the window's length, a refusal, and the window's restart point
    to the nearest ``resync_s`` (a page that restarts its own countdown on the
    owner's input is put right at most once a ``resync_s`` of activity)."""
    on = is_elevated(state, now=now)
    w = _window(state)
    last = None
    if w is not None and on and w.last_input is not None:
        last = int(w.last_input // resync_s) if resync_s > 0 else w.last_input
    return (on, last, int(idle_window_s(state)), int(w.refused) if w is not None else 0)


def badge_text(snap: dict[str, Any]) -> str:
    """The compact mark: ``admin 🔒`` · ``admin 🔓 12:04`` · ``admin 🔓`` (no window)."""
    if not snap.get("elevated"):
        return "admin 🔒"
    left = snap.get("left_s")
    return f"admin 🔓 {clock_label(left)}" if left is not None else "admin 🔓"


__all__ = [
    "AdminWindow",
    "DEFAULT_IDLE_MINUTES",
    "IDLE_RING",
    "badge_text",
    "check",
    "clock_label",
    "idle_window_s",
    "is_elevated",
    "note_refusal",
    "owner_at_stdin",
    "seconds_left",
    "set_elevated",
    "snapshot",
    "span_label",
    "stdin_answered",
    "take_notice",
    "touch",
    "window_mark",
]
