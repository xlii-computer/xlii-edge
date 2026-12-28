"""The transport buttons (owner, 2026-10-25): Next, Pause and Stop for what is
playing, as code — never a model turn.

"many times for simple next, pause, and stop stuff … the ai isnt fast enough
or could run into network error … stopping things is normally a more desired
'lets do this quicker' type thing."

Two things can be playing: the radio station (:mod:`xlii.radio`, its own
process) and dj's player on this box's speakers (the ``mpv`` card's player,
over its socket). :func:`look` says what is on, cheaply, for the face's bar;
:func:`act` runs one verb on one of them, straight through the station's
loopback door or the player's socket — it never launches anything, never
waits on a turn, never calls a model.

What each button means is fixed here, not in the page:

* ``radio`` · ``next`` and ``stop`` act on the station, for every listener.
  There is no station-wide pause (owner: "a 'mute' is more what you are
  thinking.. otherwise its a multistream problem"): a device stops hearing
  the radio with its own player's pause, which the face does in the page.
* ``player`` · ``pause``, ``resume``, ``next`` and ``stop`` act on the player
  on this box's speakers — the box IS that device, so pausing it pauses
  only it.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Optional

PLAYER = "mpv"                         # dj's player card (its socket is the door)
RADIO_VERBS = ("next", "stop")
PLAYER_VERBS = ("pause", "resume", "next", "stop")
_PLAYER_SEND = {
    "pause": ["set_property", "pause", True],
    "resume": ["set_property", "pause", False],
    "next": ["playlist-next"],
    "stop": ["stop"],
}
TITLE_MAX = 160


def _line(text: Any) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= TITLE_MAX else s[: TITLE_MAX - 1] + "…"


def _player_get(prop: str) -> Optional[Any]:
    from xlii.instrument_run import live_send

    got = live_send(PLAYER, {"command": ["get_property", prop]}, timeout=0.5)
    if got is None or got[0] != 0:
        return None
    try:
        return json.loads(got[1]) if got[1] else None
    except ValueError:
        return None


def look() -> dict[str, Any]:
    """``{"radio": {...} | None, "player": {...} | None}`` — what is playing
    now. The radio: its title, port and the phone page; the player: its
    title and whether it is paused. A player sitting idle is not playing."""
    out: dict[str, Any] = {"radio": None, "player": None}
    try:
        from xlii import radio

        st = radio.read_state()
        if st is not None:
            snap = radio.station_status(int(st.get("port") or 0)) or {}
            out["radio"] = {"title": _line(snap.get("title")), "port": int(st.get("port") or 0),
                            "page": radio.page_url(st), "listening": len(snap.get("listeners") or [])}
    except Exception:  # noqa: BLE001 — a station that cannot say is not shown
        out["radio"] = None
    try:
        idle = _player_get("idle-active")
        if idle is False:
            out["player"] = {"title": _line(_player_get("media-title")), "paused": _player_get("pause") is True}
    except Exception:  # noqa: BLE001 — a player that cannot say is not shown
        out["player"] = None
    return out


def act(target: str, verb: str) -> str:
    """Run one transport verb; the answer is one dry line. ValueError for a
    verb that is not a button; a station or player that is not running
    answers so, and nothing starts."""
    target, verb = str(target or ""), str(verb or "")
    if target == "radio":
        if verb not in RADIO_VERBS:
            raise ValueError(f"radio buttons are {', '.join(RADIO_VERBS)}")
        from xlii.instrument_scripts import Refusal
        from xlii.instrument_scripts import radio as card

        try:
            return (card.v_next if verb == "next" else card.v_stop)(SimpleNamespace(desk=""))
        except Refusal as e:
            return f"radio: {e}"
    if target == "player":
        if verb not in PLAYER_VERBS:
            raise ValueError(f"player buttons are {', '.join(PLAYER_VERBS)}")
        from xlii.instrument_run import live_send

        got = live_send(PLAYER, {"command": _PLAYER_SEND[verb]}, timeout=1.0)
        if got is None:
            return "player: nothing is playing"
        if got[0] != 0:
            return f"player: {verb} failed — {_line(got[2])}"
        return {"pause": "player paused", "resume": "player playing", "next": "player: next track",
                "stop": "player stopped"}[verb]
    raise ValueError("the transport is radio or player")


__all__ = ["PLAYER_VERBS", "RADIO_VERBS", "act", "look"]
