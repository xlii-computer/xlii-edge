"""A dropped XMPP session dials again (xlii/xmpp_redial.py). Owner 2026-11-08:
"dj isn't answering" — the dj seat's session was reset at 19:52 and never came
back, because slixmpp has no ``auto_reconnect`` and nothing called
``connect()`` again."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.seat_mouths import stop_mouths
from xlii.xmpp_redial import MAX_WAIT_S, next_wait, stay_connected


class _Loop:
    def __init__(self) -> None:
        self.later: list[tuple[float, object]] = []

    def call_later(self, wait, fn):
        self.later.append((wait, fn))
        return object()

    def run_due(self) -> None:
        due, self.later = self.later, []
        for _wait, fn in due:
            fn()


class _Client:
    def __init__(self) -> None:
        self.loop = _Loop()
        self.handlers: dict[str, list] = {}
        self.dials = 0

    def add_event_handler(self, name, fn):
        self.handlers.setdefault(name, []).append(fn)

    def fire(self, name, arg=None):
        for fn in self.handlers.get(name, []):
            fn(arg)

    def connect(self):
        self.dials += 1


def test_a_dropped_session_dials_again():
    """source: owner 2026-11-08 "dj isn't answering" """
    client = _Client()
    stay_connected(client, stopping=lambda: False, name="seat dj")
    client.fire("disconnected", "Connection reset by peer")
    client.fire("disconnected", "again")                   # one dial pending, not two
    assert [w for w, _ in client.loop.later] == [5.0]
    client.loop.run_due()
    assert client.dials == 1


def test_a_stop_is_never_redialed():
    """source: invariant /kill and the daemon's shutdown stay down — a drop after a stop is not dialed, even one already waiting"""
    stopped = {"now": False}
    client = _Client()
    stay_connected(client, stopping=lambda: stopped["now"], name="daemon")
    client.fire("disconnected")
    stopped["now"] = True
    client.loop.run_due()
    client.fire("disconnected")
    assert client.dials == 0 and client.loop.later == []


def test_the_wait_backs_off_and_starts_over_once_a_session_is_up():
    """source: invariant a flapping server is dialed at 5 s doubling to 5 min, and one good session puts the next blip back at 5 s"""
    assert [next_wait(w) for w in (0, 5, 10, 160, 300)] == [5, 10, 20, MAX_WAIT_S, MAX_WAIT_S]
    client = _Client()
    stay_connected(client, stopping=lambda: False, name="farm")
    waits = []
    for _ in range(3):
        client.fire("disconnected")
        waits.append(client.loop.later[-1][0])
        client.loop.run_due()
    client.fire("session_start")
    client.fire("disconnected")
    assert waits == [5.0, 10.0, 20.0] and client.loop.later[-1][0] == 5.0


def test_stop_mouths_marks_each_seat_stopping_before_it_hangs_up():
    """source: invariant the daemon's shutdown takes the seat addresses down with it — a seat's hang-up is not mistaken for a drop"""
    seen = []
    mouth = SimpleNamespace(stopping=False)
    mouth.disconnect = lambda: seen.append(mouth.stopping)
    stop_mouths([mouth])
    assert seen == [True]
