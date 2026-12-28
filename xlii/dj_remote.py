"""dj's remote (proposals/dj-remote.md): the dj widget in Mojo, answered by
the dj seat over the widget's own chat thread.

Mojo (xlii-mojo, ``widgets/dj/``) ships a WebXDC app: a page with no
network, opened from a message in the dj chat. Its only way in or out is
chat messages — XEP-0491 status updates, ``<x xmlns="urn:xmpp:webxdc:0">``
with a JSON payload, on the ``<thread>`` the widget's send created. This
module is dj's half: :func:`update_of` reads a press, :func:`run` runs the
radio card's own verb for it (``xlii/instrument_scripts/radio.py``: next,
stop, start, play, like; ``ask`` is the request line's narrow dj), and
:func:`send_update` answers the station's whole state on the same thread,
with a ``summary`` the chat row prints. :func:`tick` pushes the state to
every remembered thread when the track or the air changes.

The seat's mouth (:mod:`xlii.seat_mouths`) calls in from its DM door: a
press is taken only from a sender the house allowlists, never from another
seat, through the house rate limiter, and audited. Cheogram sends these
updates unencrypted (the payload rides beside OMEMO, not inside it), so the
channel carries the radio's state and nothing private, and the verbs are
the reversible desk actions the 2026-11-08 design left unsigned.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional
from xml.etree import ElementTree as ET

log = logging.getLogger(__name__)

NS_WEBXDC = "urn:xmpp:webxdc:0"
NS_JSON = "urn:xmpp:json:0"
NS_HINTS = "urn:xmpp:hints"
PROTO = 1                                   # the payload's ``dj`` field
REMOTE_SEATS = frozenset({"dj"})            # the seats whose mouth takes widget presses
VERBS = ("now", "next", "stop", "start", "play", "like", "ask", "live_dj", "break", "station")
ASK_MAX = 300                               # chars of a request line
ITEM_MAX = 200                              # chars of a setlist name or folder
UPNEXT_SHOWN = 3
REMOTES_MAX = 20                            # threads remembered for pushes
PUSH_FRESH_S = 12 * 3600                    # a thread is pushed to for this long after its last press
GREET_FRESH_S = 15 * 60                     # … and a widget that arrived and has not spoken dj's wire yet, this long
GAP_TICKS = 3                               # presence ticks (15 s) "between tracks" before that is pushed
SETLISTS_MAX = 24                           # dj's setlists the app offers as Start buttons
# Live-DJ fields safe for the unencrypted WebXDC channel (spoken break text like
# last_line is deliberately excluded: it may mention weather/location or play habits).
LIVE_DJ_WIRE_KEYS = (
    "enabled", "songs", "length", "vibe", "max_per_hour", "shuffle_on_loop",
    "until_break", "break_queued", "breaks_this_hour", "total_breaks",
)
# Station face fields safe for the unencrypted WebXDC channel (no private inbox/address data).
STATION_WIRE_KEYS = ("name", "default", "news", "weather", "on_the")
STATION_NOT_YET_KEYS = ("news", "weather")
STATUS_RETRY_DELAY_S = 0.25                  # brief pause before one retry on a slow /status
_last_push: dict[str, str] = {}             # the state fingerprint last pushed


# --------------------------------------------------------------------------- #
#  reading a press
# --------------------------------------------------------------------------- #

def thread_of(stanza: Any) -> str:
    """The message's ``<thread>`` text, or ``""``."""
    xml = getattr(stanza, "xml", None)
    if xml is None:
        return ""
    for tag in ("{jabber:client}thread", "thread"):
        el = xml.find(tag)
        if el is not None:
            return (el.text or "").strip()
    return ""


def has_webxdc_mark(stanza: Any) -> bool:
    """True when *stanza* carries any XEP-0491 WebXDC element
    (``urn:xmpp:webxdc:0`` — e.g. ``<x>``, ``<data>``, ``<summary>``,
    ``<document>``). A message carrying a widget update mark is never a
    seat's turn and never the owner's ask (speak-easy #69)."""
    xml = getattr(stanza, "xml", None)
    if xml is None:
        return False
    prefix = f"{{{NS_WEBXDC}}}"
    return any(isinstance(el.tag, str) and el.tag.startswith(prefix) for el in xml.iter())


def update_of(stanza: Any) -> Optional[tuple[str, dict[str, Any]]]:
    """``(thread, payload)`` when *stanza* is a WebXDC update for the dj
    remote — a JSON payload with ``"dj": 1`` on a thread — else None. A
    realtime ``<data>``, a bare summary, another app's payload, or an update
    with no thread is not ours."""
    xml = getattr(stanza, "xml", None)
    if xml is None:
        return None
    x = xml.find(f"{{{NS_WEBXDC}}}x")
    if x is None:
        return None
    thread = thread_of(stanza)
    if not thread:
        return None
    j = x.find(f"{{{NS_JSON}}}json")
    if j is None or not (j.text or "").strip():
        return None
    try:
        payload = json.loads(j.text)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("dj") != PROTO:
        return None
    return thread, payload


def widget_file(body: str) -> bool:
    """True when a DM's body is the shared-file link of a WebXDC app (``.xdc``):
    the widget itself arriving in the chat, which starts its thread."""
    text = (body or "").strip()
    if not text:
        return False
    first = text.split()[0]
    if not first.startswith(("aesgcm://", "https://", "http://")):
        return False
    path = first.split("#", 1)[0].split("?", 1)[0]
    return path.lower().endswith(".xdc")


# --------------------------------------------------------------------------- #
#  the station's state, as the app shows it
# --------------------------------------------------------------------------- #

def setlists() -> list[str]:
    """dj's setlists by name, for the app's Start buttons (owner 2026-12-08:
    nobody types a setlist's name on a phone). The names ``start`` takes.
    The ones dj was given or made by name come first, by name; then the ones
    the phone's Like kept (``like-<track>``), the newest first. Each Like
    keeps one and nothing removes them, so by name alone a few dozen of them
    fill the :data:`SETLISTS_MAX` buttons and ``night-shift`` and ``sunday``
    are gone from the phone."""
    from xlii.instrument_scripts.radio import LIKE_PREFIX

    lists = Path(_desk()) / ".xlii" / "agents" / "dj" / "setlist"
    own: list[str] = []
    liked: list[tuple[float, str]] = []
    try:
        for p in lists.glob("*.m3u"):
            if p.is_symlink():
                continue
            if p.stem.casefold().startswith(LIKE_PREFIX):
                liked.append((p.stat().st_mtime, p.stem))
            else:
                own.append(p.stem)
    except OSError:
        return []
    own.sort(key=str.casefold)
    liked.sort(key=lambda row: (-row[0], row[1].casefold()))
    return [n[:ITEM_MAX] for n in own + [name for _, name in liked]][:SETLISTS_MAX]


def _wire_live_dj(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    return {k: raw[k] for k in LIVE_DJ_WIRE_KEYS if k in raw}


def _wire_station(raw: Any, *, binds: Optional[list[str]] = None) -> dict[str, Any]:
    from xlii import radio

    if isinstance(raw, dict) and all(k in raw for k in STATION_WIRE_KEYS):
        on_the = raw.get("on_the")
        if not (isinstance(on_the, int) and not isinstance(on_the, bool) and 0 <= on_the <= 9):
            on_the = radio.STATION_ON_THE_DEFAULT
        news = raw.get("news") is True
        weather = raw.get("weather") is True
        doc: dict[str, Any] = {
            "name": radio._clean_station_name(raw.get("name")),
            "default": str(raw.get("default") or radio.STATION_DEFAULT_FALLBACK)[:radio.STATION_NAME_MAX],
            "news": news,
            "weather": weather,
            "on_the": on_the,
        }
        raw_ny = raw.get("not_yet")
        if isinstance(raw_ny, dict):
            not_yet: dict[str, str] = {}
            fallbacks = {"news": radio.STATION_NOT_YET_NEWS, "weather": radio.STATION_NOT_YET_WEATHER}
            switches = {"news": news, "weather": weather}
            for k in STATION_NOT_YET_KEYS:
                if not switches[k] or k not in raw_ny:
                    continue
                val = raw_ny.get(k)
                if val is None or val is False:
                    continue
                not_yet[k] = radio._clean_not_yet_line(val, fallbacks[k])
            if not_yet:
                doc["not_yet"] = not_yet
        return doc
    return radio.station_wire(binds=binds)


def state_doc() -> dict[str, Any]:
    """What the app renders: ``{"on": False, "station": ...}`` with no station
    (and dj's setlists by name, when it has any, for the Start buttons), else
    the station's own status (loopback) with the page and stream addresses."""
    from xlii import radio

    st = radio.read_state()
    if st is None:
        station = radio.station_wire()
        names = setlists()
        return {"on": False, "station": station, "setlists": names} if names else {"on": False, "station": station}
    port = int(st.get("port") or 0)
    now = radio.station_status(port)
    if now is None:
        if STATUS_RETRY_DELAY_S > 0:
            time.sleep(STATUS_RETRY_DELAY_S)
        now = radio.station_status(port)
    urls = radio.listen_urls(st)
    if now is None:
        # Station process is live, but loopback /status did not answer even
        # after one retry (e.g. right after a Live DJ mode change; speak-easy #81).
        # Mark partial and omit live_dj / title / upnext / listening so clients
        # never mistake a slow station for one without Live DJ or a playing track.
        station = _wire_station(None, binds=st.get("binds"))
        return {
            "on": True,
            "partial": True,
            "source": str(st.get("source") or ""),
            "page": radio.page_url(st),
            "stream": urls[0] if urls else "",
            "talk_only": bool(st.get("talk_only")),
            "station": station,
            **({"setlists": names} if (names := setlists()) else {}),
        }
    listeners = now.get("listeners") or []
    live = _wire_live_dj(now.get("live_dj"))
    station = _wire_station(now.get("station"), binds=st.get("binds"))
    return {
        "on": True,
        "source": str(st.get("source") or ""),
        "title": str(now.get("title") or ""),
        "track_s": float(now.get("track_s") or 0),
        "upnext": [str(x) for x in (now.get("upnext") or [])][:UPNEXT_SHOWN],
        "listening": len(listeners) if isinstance(listeners, list) else int(listeners or 0),
        "page": radio.page_url(st),
        "stream": urls[0] if urls else "",
        "talk_only": bool(st.get("talk_only")),
        "station": station,
        **({"live_dj": live} if live is not None else {}),
        **({"setlists": names} if (names := setlists()) else {}),
    }


def summary(state: dict[str, Any]) -> str:
    """The chat row's line under the widget message."""
    if not state.get("on"):
        return "dj: off the air"
    if state.get("partial"):
        return "dj: on the air (status slow)"
    title = state.get("title") or ("talk only" if state.get("talk_only") else "between tracks")
    n = int(state.get("listening") or 0)
    return f"dj: {title}" + (f" · {n} listening" if n else "")


def fingerprint(state: dict[str, Any]) -> str:
    """What a push is for: the air and the track, not the listener count."""
    return f"{int(bool(state.get('on')))}|{state.get('source', '')}|{state.get('title', '')}"


def answer(state: dict[str, Any], *, ack: str = "", line: str = "", push: bool = False) -> dict[str, Any]:
    doc: dict[str, Any] = {"dj": PROTO, "state": state, "at": int(time.time())}
    if ack:
        doc["ack"] = ack
    if line:
        doc["line"] = line
    if push:
        doc["push"] = True
    return doc


# --------------------------------------------------------------------------- #
#  the verbs: the radio card's own
# --------------------------------------------------------------------------- #

def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _desk() -> str:
    """The station's own desk; with no station, the durable Home desk, where
    dj keeps its setlists. Not the daemon's working folder: Start looked for
    ``night-shift`` under the owner's home and an ask ran dj there (read
    2026-12-08)."""
    from xlii import radio

    st = radio.read_state() or {}
    if st.get("desk"):
        return str(st["desk"])
    from xlii.instruments import instrument_desk_root

    return instrument_desk_root(None)


def _playing() -> str:
    """What is on, as ``like`` can read it: the track's own path, as the
    station names it. The title ("Artist — Title") was given before, which
    ``like`` read as an artist of that whole name and never found (live
    2026-12-08: "nothing like the artist Tom Petty & The Heartbreakers — You
    Tell Me"). ``""`` with no station or between tracks."""
    from xlii import radio

    st = radio.read_state()
    if st is None:
        return ""
    now = radio.station_status(int(st.get("port") or 0)) or {}
    return str(now.get("track") or "")


def _like_line(said: str) -> str:
    """The card's answer to ``like`` for a phone: its first line (what it is
    like, how many tracks, the setlist's name), not the numbered rows and the
    card's own syntax; the setlist is a button on the app's Playlists card."""
    first = (said or "").split("\n", 1)[0].strip()
    return f"{first} · it is among the playlists now, a tap plays it" if first else said


def run(cmd: str, args: dict[str, Any], *, who: str) -> tuple[str, str]:
    """Run one press as the radio card would: ``(ack, line)``. Never raises;
    a refusal or a failure is the line the app shows."""
    from xlii.instrument_scripts import Refusal
    from xlii.instrument_scripts import radio as verbs

    desk = _desk()
    ns = SimpleNamespace(desk=desk, list="", folder="", shuffle="", port="", talk="", item="", query="",
                         live_dj="", songs="", length="", vibe="", mode="",
                         name="", reset_name="", news="", weather="", on_the="")
    try:
        if cmd == "now":
            return cmd, ""
        if cmd == "next":
            return cmd, verbs.v_next(ns)
        if cmd == "stop":
            return cmd, verbs.v_stop(ns)
        if cmd == "live_dj":
            ns.mode = _text(args.get("mode") if "mode" in args else args.get("live_dj"), 24)
            ns.songs = _text(args.get("songs"), 24)
            ns.length = _text(args.get("length"), 24)
            ns.vibe = _text(args.get("vibe"), 24)
            return cmd, verbs.v_live_dj(ns)
        if cmd == "break":
            return cmd, verbs.v_break_next(ns)
        if cmd == "station":
            if "name" in args:
                raw_name = args.get("name")
                if not isinstance(raw_name, str):
                    return cmd, "station name must be text"
                if not raw_name.strip():
                    ns.reset_name = "yes"
                else:
                    ns.name = raw_name
            if "news" in args:
                raw_news = args.get("news")
                if not isinstance(raw_news, bool):
                    return cmd, "news must be true or false"
                ns.news = "yes" if raw_news else "no"
            if "weather" in args:
                raw_weather = args.get("weather")
                if not isinstance(raw_weather, bool):
                    return cmd, "weather must be true or false"
                ns.weather = "yes" if raw_weather else "no"
            if "on_the" in args:
                raw_on_the = args.get("on_the")
                if not isinstance(raw_on_the, int) or isinstance(raw_on_the, bool) or not (0 <= raw_on_the <= 9):
                    return cmd, "on_the must be an integer from 0 to 9"
                ns.on_the = str(raw_on_the)
            return cmd, verbs.v_station(ns)
        if cmd in ("start", "play"):
            item = _text(args.get("item"), ITEM_MAX)
            if not item:
                return cmd, "say what to play: a setlist name or a folder"
            ns.shuffle = "yes" if args.get("shuffle") else ""
            ns.live_dj = _text(args.get("live_dj"), 24)
            ns.songs = _text(args.get("songs"), 24)
            ns.length = _text(args.get("length"), 24)
            ns.vibe = _text(args.get("vibe"), 24)
            from xlii import radio

            if cmd == "play" and radio.read_state() is not None:
                # a setlist button with the radio on: switch to it now, as the card's play does
                ns.item = item
                return cmd, verbs.v_play(ns)
            p = radio.item_path(item, desk)           # the desk's own, else below a music root find knows
            if p.is_dir():
                ns.folder = str(p)
            else:
                ns.list = item
            return cmd, verbs.v_start(ns)             # start; or play with the radio off, which turns it on
        if cmd == "like":
            seed = _text(args.get("item"), ITEM_MAX) or _playing()
            if not seed:
                return cmd, "nothing is playing to be like"
            ns.item = seed
            return cmd, _like_line(verbs.v_like(ns))
        if cmd == "ask":
            text = _text(args.get("text"), ASK_MAX)
            if not text:
                return cmd, "ask dj something"
            from xlii import radio

            return cmd, radio.ask_dj_process(text, who, desk=desk)
    except Refusal as e:
        return cmd, str(e)
    except Exception as e:  # noqa: BLE001 — the app shows the failure; the seat's session lives on
        log.exception("dj remote: %s failed", cmd)
        return cmd, f"{cmd} failed: {type(e).__name__}"
    return cmd, f"no such button: {cmd[:20]}"


# --------------------------------------------------------------------------- #
#  answering on the thread
# --------------------------------------------------------------------------- #

def send_update(mouth: Any, to_jid: str, thread: str, payload: dict[str, Any], *, summary_line: str = "") -> None:
    """One WebXDC status update from the seat's address: the payload as
    ``<x><json>``, the chat row's ``<summary>``, on *thread*, with a store
    hint so the phone's history keeps it."""
    msg = mouth.make_message(mto=to_jid, mtype="chat")
    msg["thread"] = thread
    x = ET.SubElement(msg.xml, f"{{{NS_WEBXDC}}}x")
    ET.SubElement(x, f"{{{NS_JSON}}}json").text = json.dumps(payload, separators=(",", ":"))
    if summary_line:
        ET.SubElement(x, f"{{{NS_WEBXDC}}}summary").text = summary_line
    ET.SubElement(msg.xml, f"{{{NS_HINTS}}}store")
    msg.send()


def remotes_path() -> Path:
    from xlii.radio import state_dir

    return state_dir() / "remotes.json"


def remotes() -> dict[str, dict[str, Any]]:
    try:
        got = json.loads(remotes_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def remember(thread: str, jid: str, *, spoke: bool = True) -> None:
    """Keep the thread for pushes: the newest REMOTES_MAX, one row per thread.
    *spoke* is whether the thread has sent one of dj's own updates: a widget
    file that only arrived has not, and is not known to be dj's widget (the
    link names the upload, not the widget; Mojo's maps widget is a ``.xdc``
    too). A thread that spoke once stays one that spoke."""
    from xlii.atomicio import write_text_atomic

    rows = remotes()
    before = rows.get(thread) if isinstance(rows.get(thread), dict) else None
    rows[thread] = {"jid": jid, "at": int(time.time()),
                    "spoke": spoke or bool(before and before.get("spoke", True))}
    if len(rows) > REMOTES_MAX:
        for old in sorted(rows, key=lambda k: int(rows[k].get("at") or 0))[: len(rows) - REMOTES_MAX]:
            rows.pop(old, None)
    try:
        path = remotes_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(rows, indent=1) + "\n")
    except OSError as e:
        log.debug("dj remote: remotes not kept: %s", e)


def _note(audit: Optional[Callable[[str], None]], status: str) -> None:
    if audit is not None:
        audit(status)


async def greet(mouth: Any, sender: str, thread: str) -> None:
    """The widget arrived: answer the state at once, and remember its thread
    as one that has not spoken yet (pushed to for :data:`GREET_FRESH_S`; the
    dj widget asks ``now`` when it is opened, and is then pushed to as any)."""
    remember(thread, sender, spoke=False)
    state = await asyncio.to_thread(state_doc)
    send_update(mouth, sender, thread, answer(state), summary_line=summary(state))


async def handle(mouth: Any, sender: str, thread: str, payload: dict[str, Any], *, held: bool = False,
                 audit: Optional[Callable[[str], None]] = None,
                 run_fn: Optional[Callable[..., tuple[str, str]]] = None) -> None:
    """One press: run its verb (a held one, delivered after the seat was
    offline, runs nothing) and answer the whole state on the thread."""
    cmd = str(payload.get("cmd") or "")
    remember(thread, sender)
    if cmd not in VERBS:
        ack, line = cmd[:20], f"no such button: {cmd[:20]}"
    elif held and cmd != "now":
        _note(audit, f"dj remote: held {cmd}, not run")
        ack, line = cmd, "that press came while dj was offline; nothing ran"
    else:
        _note(audit, f"dj remote: {cmd}")
        ack, line = await asyncio.to_thread(run_fn or run, cmd, payload, who=sender)
    state = await asyncio.to_thread(state_doc)
    send_update(mouth, sender, thread, answer(state, ack=ack, line=line), summary_line=summary(state))


async def refuse(mouth: Any, sender: str, thread: str, why: str) -> None:
    """The door said no (dark, benched, a closed lane): the app hears why."""
    state = await asyncio.to_thread(state_doc)
    send_update(mouth, sender, thread, answer(state, line=why), summary_line=summary(state))


def pending_push(mouths: list[Any]) -> Optional[tuple[dict[str, dict[str, Any]], dict[str, Any]]]:
    """On the seat presence tick, off the loop: the remembered threads and the
    state when the track or the air changed since the last push, else None.
    The listener count alone pushes nothing. Only a thread pressed (or
    opened: the app asks ``now``) in the last :data:`PUSH_FRESH_S` is pushed
    to — every widget ever sent is a thread, and each push is a stored
    message to the owner's phone on every track. A widget that arrived and
    never spoke dj's wire is pushed to for :data:`GREET_FRESH_S` only: it may
    not be dj's widget at all."""
    if not any(getattr(getattr(m, "account", None), "seat", "") in REMOTE_SEATS for m in mouths):
        return None
    now = time.time()
    rows = {t: r for t, r in remotes().items()
            if float(r.get("at") or 0) >= now - (PUSH_FRESH_S if r.get("spoke", True) else GREET_FRESH_S)}
    if not rows:
        return None
    state = state_doc()
    if state.get("partial"):
        # A slow /status poll must never push an incomplete state over the phone's full one (speak-easy #81).
        return None
    if state.get("on") and not state.get("title") and not state.get("talk_only"):
        # between two tracks: the next tick has the title. Pushed as it was, each track
        # change caught in the gap was two stored messages a thread, the first of them
        # "dj: between tracks" on the chat row (1,071 of 5,094 updates on the owner's
        # phone, read 2026-12-11). A gap that lasts is pushed: the station is stuck there.
        gap = int(_last_push.get("gap") or 0) + 1
        _last_push["gap"] = str(gap)
        if gap < GAP_TICKS:
            return None
    else:
        _last_push.pop("gap", None)
    fp = fingerprint(state)
    if _last_push.get("fp") == fp:
        return None
    _last_push["fp"] = fp
    return rows, state


def push(mouths: list[Any], rows: dict[str, dict[str, Any]], state: dict[str, Any]) -> None:
    """The pushes themselves, from the dj mouth, on the loop."""
    payload = answer(state, push=True)
    for m in mouths:
        if getattr(getattr(m, "account", None), "seat", "") not in REMOTE_SEATS:
            continue
        for thread, row in rows.items():
            jid = str(row.get("jid") or "")
            if not jid:
                continue
            try:
                send_update(m, jid, thread, payload, summary_line=summary(state))
            except Exception as e:  # noqa: BLE001 — a closed stream pushes again next time
                log.debug("dj remote: push to %s not sent (%s)", jid, e)


def tick(mouths: list[Any]) -> None:
    """:func:`pending_push` then :func:`push`, in one place (tests, a sync caller)."""
    due = pending_push(mouths)
    if due is not None:
        push(mouths, *due)
