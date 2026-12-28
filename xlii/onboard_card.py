"""The interview as cards — the terminal's onboarding (owner, 2026-11-08).

"make it seem like a tui textual feel. clear the screen.. show a question..
proper spacing. make it readable. not intimidating. welcoming. simple.
clear. very clear. clear screen next question. repeat." And: "this is the
golden hour. this is what gets ya there."

:class:`CardRunner` draws the interview (:mod:`xlii.onboard_interview`, whose
steps and answers are unchanged) one card at a time on a cleared screen:

    xlii · getting set up                                    2 of 9

    What I found
      ✓  claude and codex are installed

    Which brain should be your home?
    the one Mojo and the house speak with

      1   xAI (Grok)
      2   Anthropic (Claude)      ready

    ›

    type a number   ·   later   ·   stop

What a step says is held until its question and shown on that question's
card; a step that says something and asks nothing (the welcome, a result)
gets a card of its own with "Enter to go on". A number answers an option on
every surface (:func:`xlii.onboard_interview.read_answer`); the word still
works.
"""

from __future__ import annotations

import re
import textwrap
from typing import Any, Callable, Optional

from xlii.onboard_interview import LATER, Question, Runner, Stopped, read_answer

TITLE = "xlii · getting set up"
MAX_WIDTH = 74          # the card's text column, at most
_INDENT = "   "
_PAREN_TAIL = re.compile(r"^(?P<head>.*?\S)\s*\((?P<note>[^()]*)\)\s*$")


# Asides that only restate how to type an answer: the hint line says that.
_TYPING_NOTE = re.compile(r"^(any|all|some)?[, ]*(comma-separated|or none|all, or none)", re.IGNORECASE)


def split_question(text: str) -> tuple[str, str]:
    """``(question, quiet note)``: a trailing parenthetical, whatever follows
    the first ``?``, or (for a long statement) whatever follows its first
    sentence moves to the note line — the bold line stays short. An aside
    that only says how to type ("comma-separated, or none") is dropped: the
    hint line says it. ``"Which brain? (the one Mojo uses)"`` →
    ``("Which brain?", "the one Mojo uses")``."""
    text = " ".join((text or "").split())
    notes: list[str] = []
    m = _PAREN_TAIL.match(text)
    if m:
        text, note = m.group("head"), m.group("note").strip()
        if note:
            notes.append(note)
    if "? " in text:
        head, rest = text.split("? ", 1)
        text = head + "?"
        notes.insert(0, rest.strip())
    elif len(text) > 60 and ". " in text:
        head, rest = text.split(". ", 1)
        text = head + "."
        notes.insert(0, rest.strip())
    return text, " · ".join(n for n in notes if n and not _TYPING_NOTE.match(n))


def option_rows(q: Question) -> list[tuple[str, str, str]]:
    """``(number, label, status)`` per option: a label's ``" — ready"``-style
    tail, or its trailing parenthetical, becomes the status column."""
    rows = []
    for i, (_value, label) in enumerate(q.options, 1):
        name, _, status = str(label).partition(" — ")
        m = _PAREN_TAIL.match(name.strip())
        if m and not status and len(name) > 40:        # a long label's aside: "… (one short paid call)"
            name, status = m.group("head"), m.group("note")
        rows.append((str(i), name.strip(), status.strip()))
    return rows


def hint_line(q: Optional[Question]) -> str:
    if q is None:
        return "Enter to go on   ·   stop"
    if q.secret:
        bits = ["paste it (it won't show)"]
    elif q.options:
        bits = ["numbers, comma-separated" if q.multi else "type a number"]
    else:
        bits = ["type your answer"]
    if q.later:
        bits.append("Enter for later")
    bits.append("stop")
    return "   ·   ".join(bits)


class CardRunner(Runner):
    """The interview on a terminal, a card per question (see the module doc).

    *console* is a Rich console; *read* / *secret* read a line (``input`` /
    ``getpass``) so a test can drive it. ``begin_step`` and ``finish`` are the
    hooks :func:`xlii.onboard_interview.run` calls when a runner has them."""

    def __init__(self, console: Any = None, *, read: Callable[[str], str] = input,
                 secret: Optional[Callable[[str], str]] = None, clear: bool = True) -> None:
        import getpass

        if console is None:
            from rich.console import Console

            console = Console(highlight=False)
        self.console = console
        self.read, self.secret_read = read, secret or getpass.getpass
        self.clear = clear
        self.pending: list[str] = []
        self.step, self.total, self.step_id = 0, 0, ""
        self.cards = 0                      # cards drawn (a test reads it)

    # -- the engine's hooks ---------------------------------------------------
    def begin_step(self, index: int, total: int, step_id: str) -> None:
        if self.pending:                    # the last step said something and asked nothing
            self._pause()
        self.step, self.total, self.step_id = index, total, step_id

    def finish(self) -> None:
        if self.pending:
            self._pause(final=True)

    def say(self, lines: list[str]) -> None:
        self.pending.extend(lines)

    def ask(self, q: Question) -> Any:
        problem = ""
        while True:
            self._draw(q, problem)
            try:
                raw = (self.secret_read if q.secret else self.read)(f"{_INDENT}›  ")
            except (EOFError, KeyboardInterrupt):
                raise Stopped(q.id) from None
            ok, got = read_answer(q, raw)
            if ok:
                self.pending = []
                return got
            problem = (f"Pick a number from 1 to {len(q.options)}" + (", or later" if q.later else "")
                       if q.options else "That needs an answer")

    # -- drawing --------------------------------------------------------------
    def _width(self) -> int:
        try:
            return max(40, min(MAX_WIDTH, int(self.console.width) - 6))
        except (TypeError, ValueError):
            return MAX_WIDTH

    def _header(self, right: str) -> None:
        from rich.text import Text

        width = self._width()
        line = Text(_INDENT)
        line.append(TITLE, style="bold")
        pad = max(2, width - len(TITLE) - len(right))
        line.append(" " * pad + right, style="dim")
        self.console.print(line)
        self.console.print()
        self.console.print()

    def _body(self, lines: list[str], *, lists: bool = True) -> None:
        """What the step said. With *lists*, an indented line is a list row
        (a bullet, or its own ✓ · mark); a command row (``/…``) keeps its
        columns. Without (the welcome: the block letters), lines stand as
        written, long ones wrapped."""
        from rich.text import Text

        width = self._width()
        printed = False
        for raw in lines:
            if not raw.strip():
                if printed:
                    self.console.print()
                continue
            text = raw.rstrip()
            if not lists or text.strip().startswith(("/", "xlii ")):     # a command row keeps its columns
                own = text[: len(text) - len(text.lstrip())]
                for piece in textwrap.wrap(text.strip(), width - len(own)) or [""]:
                    self.console.print(Text(_INDENT + own + piece))
                printed = True
                continue
            indented = len(text) - len(text.lstrip()) >= 2
            body = text.strip()
            mark = body[:1] if body[:1] in ("✓", "·", "•") else ("•" if indented else "")
            if mark and body[:1] == mark:
                body = body[1:].strip()
            if mark:                                   # a list row: "  ✓  text", wrapped under its text
                lead, cont = _INDENT + "  " + mark + "  ", _INDENT + "     "
            else:                                      # a sentence: plain, wrapped at the column
                lead = cont = _INDENT
            for i, piece in enumerate(textwrap.wrap(body, width - len(lead) + len(_INDENT)) or [""]):
                row = Text((lead if i == 0 else cont) + piece)
                if i == 0 and mark == "✓":
                    row.stylize("green", len(_INDENT) + 2, len(_INDENT) + 3)
                self.console.print(row)
            printed = True
        if printed:
            self.console.print()
            self.console.print()

    def _start(self, right: str) -> None:
        if self.clear:
            self.console.clear()
        self.console.print()
        self.cards += 1
        self._header(right)

    def _counter(self) -> str:
        return f"{self.step} of {self.total}" if self.step and self.total else ""

    def _draw(self, q: Question, problem: str = "") -> None:
        from rich.text import Text

        self._start(self._counter())
        self._body(self.pending, lists=self.step_id != "hello")
        head, note = split_question(q.text)
        for piece in textwrap.wrap(head, self._width()):
            self.console.print(Text(_INDENT + piece, style="bold"))
        if note:
            for piece in textwrap.wrap(note, self._width()):
                self.console.print(Text(_INDENT + piece, style="dim"))
        self.console.print()
        rows = option_rows(q)
        if rows:
            name_w = min(max(len(r[1]) for r in rows), max(16, self._width() - 30))
            lead = f"{_INDENT}  {'':>2}   "
            for num, name, status in rows:
                pieces = textwrap.wrap(name, name_w) or [""]
                row = Text(f"{_INDENT}  {num:>2}   {pieces[0].ljust(name_w)}")
                if status:
                    row.append(f"   {status}", style="green" if status.endswith("ready") else "dim")
                self.console.print(row)
                for more in pieces[1:]:
                    self.console.print(Text(lead + more))
            self.console.print()
        if problem:
            self.console.print(Text(_INDENT + problem, style="yellow"))
            self.console.print()
        self.console.print(Text(_INDENT + hint_line(q), style="dim"))
        self.console.print()

    def _pause(self, *, final: bool = False) -> None:
        from rich.text import Text

        self._start("all set" if final else self._counter())
        self._body(self.pending, lists=self.step_id != "hello" or final)
        self.pending = []
        self.console.print(Text(_INDENT + ("Enter to finish" if final else hint_line(None)), style="dim"))
        self.console.print()
        try:
            raw = self.read(f"{_INDENT}›  ")
        except (EOFError, KeyboardInterrupt):
            if final:
                return
            raise Stopped(self.step_id or "card") from None
        if not final and raw.strip().lower() in ("stop", "cancel", "quit", "exit"):
            raise Stopped(self.step_id or "card")


__all__ = ["CardRunner", "TITLE", "hint_line", "option_rows", "split_question", "LATER"]
