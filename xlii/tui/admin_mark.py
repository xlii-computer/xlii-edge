"""The admin mark — desk admin's lock in the status row's right corner.

The TUI's half of the admin badge (owner 2026-10-28: "a little admin with a
lock unlock symbol … so that when a user attempts to use a plugin and overlooks
the admin unlock note, its visible on the screen there is a lock on things
still"). Same state as the face's badge, from :func:`xlii.admin_lock.snapshot`:

* locked — ``admin 🔒``, dim; always there, it is the reminder;
* unlocked — ``admin 🔓 12:04`` with the time left on the idle window (no
  clock when ``admin_idle_minutes`` is 0), in the warn colour;
* a refusal for lack of elevation — the mark flashes reverse for a moment.

A click puts the verb in the input, never runs it: locked → ``/admin unlock``
(no secret after it: Enter opens the masked prompt), unlocked → ``/admin lock``. The app repaints it from its 1 s interval and after
every input (:meth:`AdminMark.paint`); :class:`AdminMarkMixin` carries the
app's half — the interval, the repaint, the click's prefill and the touch the
owner's input gives the window (a submitted line, a palette run, an answer to
a confirm or prompt modal) — so the app shell stays in its size budget.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.widgets import Static

from xlii.admin_lock import badge_text

PULSE_S = 1.6   # how long a refusal flashes the mark
_TIP_LOCKED = "admin is locked — gated commands and high-risk plugins refuse · click: /admin unlock"
_TIP_UNLOCKED = "admin is unlocked · click: /admin lock"


def mark_renderable(snap: dict[str, Any], *, pulse: bool = False) -> Text:
    """The mark for one snapshot — pure, so a test reads it without a terminal."""
    style = "yellow" if snap.get("elevated") else "dim"
    if pulse:
        style = "bold reverse red"
    return Text(badge_text(snap), style=style, no_wrap=True)


def click_line(snap: dict[str, Any]) -> str:
    """What a click puts in the input."""
    return "/admin lock" if snap.get("elevated") else "/admin unlock"


class AdminMark(Static):
    """Clickable admin mark. ``on_prefill`` receives the line a click seeds."""

    DEFAULT_CSS = """
    AdminMark {
        width: auto;
        height: 1;
        padding: 0 1;
    }
    """

    def __init__(self, on_prefill: Callable[[str], None], *,
                 clock: Callable[[], float] = time.monotonic, **kwargs: Any) -> None:
        self._snap: dict[str, Any] = {"elevated": False, "left_s": None, "idle_s": 0, "refused": 0}
        super().__init__(mark_renderable(self._snap), **kwargs)
        self._on_prefill = on_prefill
        self._clock = clock
        self._refused_seen: Optional[int] = None
        self._pulse_until = 0.0
        self._painted: Optional[tuple[str, str]] = None
        self.tooltip = _TIP_LOCKED

    def paint(self, snap: dict[str, Any]) -> None:
        """Repaint from a snapshot; a moved refusal counter starts the flash."""
        refused = int(snap.get("refused") or 0)
        now = self._clock()
        if self._refused_seen is not None and refused > self._refused_seen:
            self._pulse_until = now + PULSE_S
        self._refused_seen = refused
        self._snap = dict(snap)
        text = mark_renderable(self._snap, pulse=now < self._pulse_until)
        key = (text.plain, str(text.style))
        if key != self._painted:
            # a repaint once a second while the clock runs: a relayout only
            # when the mark's width changes (12:04 → 9:59), never per tick
            relayout = self._painted is None or cell_len(key[0]) != cell_len(self._painted[0])
            self._painted = key
            self.update(text, layout=relayout)
        tip = (_TIP_UNLOCKED if snap.get("elevated") else _TIP_LOCKED)
        if self.tooltip != tip:
            self.tooltip = tip

    @property
    def pulsing(self) -> bool:
        return self._clock() < self._pulse_until

    def on_click(self, event: "events.Click") -> None:
        event.stop()
        self._on_prefill(click_line(self._snap))


class AdminMarkMixin:
    """The app's half of the mark (composed into ``XliiApp``): it reads
    ``self._state``, ``self._transcript`` and the ``#input`` / ``#admin-mark``
    widgets the app mounts."""

    def _admin_say(self, note: str) -> None:
        if not note:
            return
        from xlii.tui import blocks
        from xlii.tui.events import MetaMessage

        self._transcript.write(blocks.meta_block(MetaMessage(note, "info")))

    def _tick_admin(self) -> None:
        """Desk admin's idle window, once a second (main thread): a lapse is
        said once on the transcript, and the mark's clock moves."""
        state = self._state
        if state is None:
            return
        try:
            from xlii.admin_lock import check, take_notice

            check(state)
            self._admin_say(take_notice(state))
        except Exception:
            pass  # the window is chrome; the gates read elevation themselves
        self._paint_admin_mark()

    def _paint_admin_mark(self) -> None:
        try:
            from xlii.admin_lock import snapshot

            self.query_one("#admin-mark", AdminMark).paint(snapshot(self._state))
        except Exception:
            pass  # not mounted yet / torn down — the next tick repaints it

    def _admin_prefill(self, line: str) -> None:
        """The admin mark's click: the verb in the input, never run."""
        try:
            from xlii.tui.input_surface import _PromptInput

            inp = self.query_one("#input", _PromptInput)
            self._set_input(inp, line)
            inp.focus()
        except Exception:
            pass  # the input is gone (teardown): nothing to seed

    def _admin_touch(self) -> None:
        """A line submitted restarts desk admin's idle window (xlii/admin_lock.py)
        — or says the lapse first, when the window already passed; the line
        never revives it."""
        if self._state is None:
            return
        try:
            from xlii.admin_lock import touch

            self._admin_say(touch(self._state))
        except Exception:
            pass  # the window is chrome; the gates read elevation themselves

    def _modal_answered(self, modal: Any) -> None:
        """A confirm or prompt modal was answered (main thread): it leaves the
        pending set, and the answer restarts desk admin's idle window as a
        submitted line does — before the waiting worker resumes. A key, Esc and
        the stop button are all the owner's hands; a modal the app's teardown
        releases never comes here (``on_unmount`` sets the waiters)."""
        self._pending_modals.discard(modal)
        self._admin_touch()


__all__ = ["AdminMark", "AdminMarkMixin", "PULSE_S", "click_line", "mark_renderable"]
