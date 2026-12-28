"""Whose turn a piece of work belongs to (owner, 2026-10-10).

The face runs one talk turn per seat at once. An approval a tool raises, a
prompt it asks, a shell it starts — each belongs to the turn that raised it, so
Stop on one seat halts that seat's gates and shells and never another's. The
owner is whatever object the surface uses for a turn (the face's
``seat_turns.SeatTurn``); ``None`` is unowned work (a lab turn, a shell line the
owner typed), which keeps the old process-wide behaviour.

A context variable, so it follows the turn into the tool pool:
``agent_dispatch`` submits each parallel tool through :func:`bound`.
"""
from __future__ import annotations

import contextlib
import contextvars
from typing import Any, Callable, Iterator

_OWNER: contextvars.ContextVar[Any] = contextvars.ContextVar("xlii_turn_owner", default=None)

# ``owner=`` default for the bulk verbs: every entry, owned or not.
ANY = object()


def current_owner() -> Any:
    """The turn this code runs for, or None."""
    return _OWNER.get()


@contextlib.contextmanager
def owned_by(owner: Any) -> Iterator[None]:
    """Run the block as ``owner``'s work."""
    token = _OWNER.set(owner)
    try:
        yield
    finally:
        _OWNER.reset(token)


def bound(fn: Callable[..., Any]) -> Callable[..., Any]:
    """``fn`` wrapped to run in a copy of this context (a pool thread keeps the
    turn it was submitted for)."""
    ctx = contextvars.copy_context()

    def _run(*args: Any, **kwargs: Any) -> Any:
        return ctx.run(fn, *args, **kwargs)

    return _run


def matches(entry_owner: Any, owner: Any) -> bool:
    """True when an entry owned by ``entry_owner`` is in ``owner``'s reach.
    ``owner`` is :data:`ANY`, one owner, or a tuple of owners."""
    if owner is ANY:
        return True
    if isinstance(owner, tuple):
        return any(entry_owner is o for o in owner)
    return entry_owner is owner
