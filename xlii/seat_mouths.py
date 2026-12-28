"""Seat mouths (proposals/seat-jids.md S1, house-team v2-C): each roster seat
with its own house address is logged in by the daemon on its own XMPP
session. One process, one session per seat JID, all on the daemon's loop;
never a process per seat.

Presence is the seat's state, read again every tick:

* unavailable: the house is DARK (every seat), or the seat is benched;
* busy (``dnd``): a ticket of the seat's is claimed on the job board, from
  any process;
* available: otherwise.

S2 is the work door (:func:`handle_dm`): a DM from someone on the daemon's
allowlist runs the seat in its own process and the reply goes back from the
seat's address. A seat whose password is not in the vault is named in the log
and skipped; one seat's failure never stops the daemon. slixmpp is
imported only where a session is made, so this module loads on a base
install (``/seat bench`` reads it).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

PRESENCE_TICK_S = 15.0
SEAT_ASK_TIMEOUT_S = 900.0   # a DM's run; past it the address is freed and the asker told
# A message the server held while the seat's address was offline never runs
# (owner 2026-11-09: "That's the car bomb idea. We need to not have old DMs
# backlogs"): a delay stamp older than this, or anything in the burst right
# after login (Prosody's offline dump may carry no stamp — the face's rule).
HELD_AFTER_S = 120.0
LIVE_GRACE_S = 3.0
HELD_ANSWER_S = 3.0          # the whole held burst gets one answer, this long after its first
HELD_LISTED = 10             # messages listed in that answer, the rest counted
QUEUE_MAX = 3                # live asks waiting behind a run; past it the address says busy

UNAVAILABLE = "unavailable"
BUSY = "dnd"
AVAILABLE = ""


@dataclass(frozen=True)
class SeatAccount:
    seat: str
    jid: str
    localpart: str
    benched: bool = False


def seat_accounts(cfg: Any) -> list[SeatAccount]:
    """The ledger's seat accounts, in localpart order."""
    from xlii.jid_house import accounts

    out = []
    for local, row in sorted(accounts(cfg).items()):
        if row.get("role") == "seat" and row.get("jid"):
            out.append(SeatAccount(seat=str(row.get("seat") or local), jid=str(row["jid"]),
                                   localpart=local, benched=bool(row.get("bench"))))
    return out


def presence_for(*, dark: bool, benched: bool, busy: bool) -> tuple[str, str]:
    """``(show, status)`` for one seat: DARK first, then the bench, then work."""
    if dark:
        return UNAVAILABLE, "the house is dark"
    if benched:
        return UNAVAILABLE, "benched"
    if busy:
        return BUSY, "busy"
    return AVAILABLE, "free"


def busy_seats(cfg: Any) -> set[str]:
    """The seats with a claimed ticket on the job board."""
    try:
        from xlii.farm import job_board_root
        from xlii.job_board import JobBoard

        return {str(t.assignee) for t in JobBoard(job_board_root(cfg)).list_claimed() if t.assignee}
    except Exception:  # noqa: BLE001 — an unreadable board reads as no work
        return set()


def states(cfg: Any) -> dict[str, tuple[str, str]]:
    """Each seat account's presence now, by localpart."""
    try:
        from xlii.power import house_is_dark

        dark = house_is_dark()
    except Exception:  # noqa: BLE001 — a meter that will not read is not DARK
        dark = False
    busy = busy_seats(cfg)
    return {a.localpart: presence_for(dark=dark, benched=a.benched, busy=a.seat in busy)
            for a in seat_accounts(cfg)}


def _mouth_class() -> type:
    from slixmpp import ClientXMPP

    class SeatMouth(ClientXMPP):
        """One seat's session: its own JID, its own OMEMO device."""

        def __init__(self, account: SeatAccount, password: str, house: Any = None) -> None:
            super().__init__(account.jid, password)
            self.account = account
            self.house = house                 # the daemon: its allowlist, rate limit, audit, trust
            self.running = False
            self.started_at = 0.0              # this session's start: the offline dump arrives right after
            self.stopping = False              # set by stop_mouths: a drop then stays dropped
            self.shown: Optional[tuple[str, str]] = None
            self.add_event_handler("session_start", self._on_start)
            if house is not None:
                self.add_event_handler("message", self._on_message)
                # slixmpp raises "message" only for a stanza that has a <body>.
                # A widget press is a WebXDC update with none, so it never
                # reached the door (2026-12-08, the dj remote's first live
                # press); it gets a matcher of its own.
                from slixmpp.xmlstream.handler import CoroutineCallback
                from slixmpp.xmlstream.matcher import MatchXPath

                from xlii import dj_remote

                if account.seat in dj_remote.REMOTE_SEATS:
                    self.register_handler(CoroutineCallback(
                        "SeatWidgetPress",
                        MatchXPath(f"{{{self.default_ns}}}message/{{{dj_remote.NS_WEBXDC}}}x"),
                        self._on_press))

        async def _on_press(self, stanza: Any) -> None:
            """A body-less WebXDC update that is a widget press. One with a
            body already came in as "message"; any other body-less update
            (another app's, a realtime frame) is not ours and gets no answer."""
            from xlii import dj_remote

            if stanza.xml.find(f"{{{self.default_ns}}}body") is not None:
                return
            if dj_remote.update_of(stanza) is None:
                return
            await self._on_message(stanza)

        async def _on_message(self, stanza: Any) -> None:
            from xlii.config import GlobalConfig

            try:
                await handle_dm(self, stanza, cfg_load=GlobalConfig.load)
            except Exception:  # noqa: BLE001 — one DM never takes the seat's session down
                log.exception("seat %s: a DM failed", self.account.seat)

        async def _on_start(self, _event: Any) -> None:
            self.started_at = time.time()
            # first, before any presence goes out: the bound address is a new
            # one, and what the seat serves has to be said under it
            await say_widgets_bound(self, self.account.seat)
            try:
                await self.get_roster()
            except Exception:  # noqa: BLE001 — presence still goes out without a roster
                pass
            self.shown = None          # a new session shows its state again
            await self._publish_avatar()
            if self.house is not None:
                from xlii.config import GlobalConfig

                # a strong ref: asyncio holds tasks weakly
                self._room_task = asyncio.ensure_future(join_room(self, self.house, GlobalConfig.load))

        async def _publish_avatar(self) -> None:
            """The seat's look icon as its roster photo (none without an icon)."""
            from xlii.daemon_avatar import publish_daemon_avatar, seat_avatar

            avatar = seat_avatar(self.account.seat)
            if avatar is None:
                return
            try:
                status = await publish_daemon_avatar(self, avatar=avatar)
                log.info("seat %s: xmpp avatar %s", self.account.seat, status)
            except Exception as e:  # noqa: BLE001 — a photo never takes the seat's session down
                log.warning("seat %s: avatar publish failed: %s: %s", self.account.seat, type(e).__name__, e)

        def show(self, state: tuple[str, str]) -> None:
            if state == self.shown:
                return
            pshow, status = state
            if pshow == UNAVAILABLE:
                self.send_presence(ptype="unavailable", pstatus=status)
            else:
                self.send_presence(pshow=pshow or None, pstatus=status)
            self.shown = state

    return SeatMouth


def make_mouth(account: SeatAccount, password: str, *, state_dir: Path, blind_trust: bool,
               house: Any = None) -> Any:
    """A seat's session with the daemon's plugins: OMEMO on its own store."""
    import sys

    from xlii import daemon

    mouth = _mouth_class()(account, password, house)
    for plugin in ("xep_0030", "xep_0199", "xep_0363", "xep_0380", "xep_0045",
                   "xep_0060", "xep_0163", "xep_0054", "xep_0153", "xep_0084"):  # + HTTP upload & avatars, as the daemon
        mouth.register_plugin(plugin)
    mouth.register_plugin("xep_0384",
                          {"json_file_path": str(state_dir / f"omemo-seat-{account.localpart}.json"),
                           "blind_trust": blind_trust},
                          module=sys.modules[daemon.__name__])
    say_widgets(mouth, account.seat)
    from xlii.xmpp_redial import stay_connected

    stay_connected(mouth, stopping=lambda: mouth.stopping, name=f"seat {account.seat}",
                   login=f"{account.jid}'s password from the vault (xlii:xmpp {account.localpart})")
    return mouth


def say_widgets(mouth: Any, seat: str) -> list[str]:
    """Put what the seat serves into its service discovery (speak-easy #28):
    that it is a seat, and a feature for each widget, so Mojo offers a widget
    only in its own seat's chat. The features ride the seat's presence as
    entity capabilities (XEP-0115), which the phone already reads. Returns
    what was said; a session that cannot say it still logs in.

    This runs before login and is not enough by itself: the features said
    here are kept under the address the session has then, and login gives it
    another (:func:`say_widgets_bound`)."""
    from xlii import widget_wire

    said = widget_wire.features_of(seat)
    try:
        for feature in said:
            mouth["xep_0030"].add_feature(feature)
        mouth.register_plugin("xep_0115")
    except Exception as e:  # noqa: BLE001 — a seat without its features is still a seat
        log.warning("seat %s: its widgets are not in service discovery (%s)", seat, type(e).__name__)
        return []
    return said


async def say_widgets_bound(mouth: Any, seat: str) -> list[str]:
    """Say what the seat serves under the address its session was just given,
    and put it in the capabilities its presence carries.

    slixmpp keeps service-discovery features by full address. Before login
    that is the bare address; after it, ``seat@host/resource`` — a new entry
    holding only what plugins add when the session binds. So features said
    before login never reached the phone (speak-easy #28, read from the
    phone's capability cache 2026-12-13: five seat sessions, none with a
    ``urn:xlii:`` feature). Every login is a new address, so this runs at the
    start of every session, before its first presence. Returns what was said;
    a session that cannot say it stays logged in.

    The capabilities are made here and not sent: left to itself
    ``update_caps`` broadcasts a presence once the session has started, the
    last one shown, or a plain "available" when the session has shown none
    yet, whatever the seat's state is. Presence is the tick's
    (:func:`tick`); the capabilities ride the next one it shows."""
    from xlii import widget_wire

    said = widget_wire.features_of(seat)
    try:
        plugins = getattr(mouth, "plugin", mouth)
        for feature in said:
            added = plugins["xep_0030"].add_feature(feature)
            if inspect.isawaitable(added):
                await added
        await plugins["xep_0115"].update_caps(broadcast=False)
        mouth._advertised_features = set(said)
    except Exception as e:  # noqa: BLE001 — a seat without its features is still a seat
        log.warning("seat %s: its widgets are not in its capabilities (%s)", seat, type(e).__name__)
        return []
    return said


async def sync_widgets(mouth: Any, seat: str) -> bool:
    """Refresh *mouth*'s advertised XEP-0030/0115 widget features when a seat's
    dynamic widget set changes (e.g. gaining or losing owned ``made`` apps,
    proposals/appster.md §6). Returns True when caps were updated."""
    from xlii import widget_wire

    prev = getattr(mouth, "_advertised_features", None)
    if prev is None:
        return False
    want = set(widget_wire.features_of(seat))
    if want == prev:
        return False
    try:
        plugins = getattr(mouth, "plugin", mouth)
        disco = plugins["xep_0030"]
        for feat in sorted(want - prev):
            res = disco.add_feature(feat)
            if inspect.isawaitable(res):
                await res
        del_feat = getattr(disco, "del_feature", None)
        if callable(del_feat):
            for feat in sorted(prev - want):
                res = del_feat(feature=feat)
                if inspect.isawaitable(res):
                    await res
        await plugins["xep_0115"].update_caps(broadcast=True)
        mouth._advertised_features = want
        return True
    except Exception as e:  # noqa: BLE001 — next tick tries again
        log.debug("seat %s: widget caps sync skipped (%s)", seat, type(e).__name__)
        return False


def start_mouths(cfg: Any, *, state_dir: Path, blind_trust: bool = False, house: Any = None,
                 password_for: Optional[Callable[[str], str]] = None,
                 factory: Optional[Callable[..., Any]] = None) -> list[Any]:
    """Log every seat account in. A seat with no password in the vault is
    named and skipped; a seat that will not start is named and skipped."""
    if password_for is None:
        from xlii.jid_house import password_for
    make = factory or make_mouth
    mouths = []
    for account in seat_accounts(cfg):
        password = password_for(account.localpart)
        if not password:
            log.warning("seat %s (%s): no password in the vault (xlii:xmpp %s) — not logged in",
                        account.seat, account.jid, account.localpart)
            continue
        try:
            mouth = make(account, password, state_dir=state_dir, blind_trust=blind_trust, house=house)
            mouth.connect()
        except Exception as e:  # noqa: BLE001 — one seat never stops the daemon
            log.warning("seat %s (%s): not logged in (%s: %s)", account.seat, account.jid, type(e).__name__, e)
            continue
        log.info("seat %s speaks as %s", account.seat, account.jid)
        mouths.append(mouth)
    return mouths


def tick(mouths: list[Any], cfg: Any) -> None:
    """Show each mouth's state now (only a change goes on the wire)."""
    now = states(cfg)
    for mouth in mouths:
        state = now.get(mouth.account.localpart)
        if state is None:          # the account left the ledger: off the air
            state = (UNAVAILABLE, "removed")
        try:
            mouth.show(state)
        except Exception as e:  # noqa: BLE001 — a closed stream shows again on reconnect
            log.debug("seat %s: presence not sent (%s)", mouth.account.seat, e)


async def presence_loop(mouths: list[Any], cfg_load: Callable[[], Any], *,
                        every: float = PRESENCE_TICK_S) -> None:
    while True:
        try:
            cfg = await asyncio.to_thread(cfg_load)
            tick(mouths, cfg)
            for m in mouths:
                await sync_widgets(m, m.account.seat)
            from xlii import dj_remote

            due = await asyncio.to_thread(dj_remote.pending_push, mouths)   # the station read, off the loop
            if due is not None:
                dj_remote.push(mouths, *due)                                # the sends, on it
        except Exception as e:  # noqa: BLE001 — the next tick tries again
            log.debug("seat presence tick: %s", e)
        await asyncio.sleep(every)


# --------------------------------------------------------------------------- #
#  S2: the work door — a DM to a seat's address runs that seat
# --------------------------------------------------------------------------- #

DROP = "drop"
REFUSE = "refuse"
RUN = "run"


def door_decision(*, sender: str, seat_senders: set, allowlisted: bool, dark: bool,
                  benched: bool, busy: bool, lane_open: bool = False, seat: str = "") -> tuple[str, str]:
    """What a DM to a seat gets, before anything is decrypted or run:
    ``(drop | refuse | run, why)``. Another seat's address is dropped (v2-C:
    seat-to-seat without a ticket is refused, never answered); anyone not on
    the daemon's allowlist is dropped in silence, as the house does. A seat
    whose lane is closed refuses the owner with the switch's name
    (proposals/seat-lanes.md L0): its address alone never opens it."""
    if sender in seat_senders:
        return DROP, "seat-to-seat without a ticket"
    if not allowlisted:
        return DROP, "not in whitelist"
    if not lane_open:
        return REFUSE, f"this seat's lane is closed — `/seat lane on {seat or '<name>'}` at the desk opens it"
    if dark:
        return REFUSE, "the house is dark; nothing runs"
    if benched:
        return REFUSE, "benched"
    if busy:
        return REFUSE, "busy with another ask; ask again when this address shows free"
    return RUN, ""


async def _house_vouches(mouth: Any, sender: str, device_info: Any) -> bool:
    """The house's own trust is the anchor: a device the daemon already trusts
    for this sender is trusted in the seat's store too, so the owner pins a
    phone once, not once per seat."""
    key = getattr(device_info, "identity_key", None)
    if key is None or mouth.house is None:
        return False
    try:
        from xlii.daemon_gate import TRUSTED_OMEMO_LEVELS

        house_sm = await mouth.house["xep_0384"].get_session_manager()
        for d in await house_sm.get_device_information(sender):
            if d.identity_key == key and d.trust_level_name in TRUSTED_OMEMO_LEVELS:
                sm = await mouth["xep_0384"].get_session_manager()
                await sm.set_trust(sender, key, "TRUSTED")
                return True
    except Exception as e:  # noqa: BLE001 — no vouch is no trust
        log.debug("seat %s: the house did not vouch for %s (%s)", mouth.account.seat, sender, e)
    return False


def _is_owner_sender(house: Any, sender: str) -> bool:
    """True when *sender* is the owner's own paired JID (never a guest). A
    house with no owner list to check says no: a route (speak-easy #82) goes
    nowhere the house cannot tell is the owner."""
    cfg = getattr(house, "cfg", None)
    if cfg is None or not hasattr(cfg, "admin_jids"):
        return False
    from xlii.daemon_gate import is_admin_jid

    return is_admin_jid(cfg, sender)


def _bare(jid: Any) -> str:
    return str(jid or "").split("/", 1)[0].strip().lower()


def held_stamp(mouth: Any, stanza: Any, *, now: Optional[float] = None) -> Optional[float]:
    """When the server took a message the seat was not there for: its delay
    stamp when older than :data:`HELD_AFTER_S`, ``0.0`` for an unstamped one
    in the burst right after login; ``None`` for a live message."""
    from xlii.face_remote import stanza_delay_stamp

    now = time.time() if now is None else now
    stamp = stanza_delay_stamp(stanza)
    if stamp is not None:
        return stamp if now - stamp > HELD_AFTER_S else None
    started = float(getattr(mouth, "started_at", 0.0) or 0.0)
    return 0.0 if started and now - started < LIVE_GRACE_S else None


def held_answer(seat: str, items: list[tuple[float, str]]) -> str:
    """The one answer to a held burst: how many, when, what — and that none
    of it ran."""
    from datetime import datetime

    stamps = sorted(s for s, _ in items if s)

    def when(stamp: float) -> str:
        dt = datetime.fromtimestamp(stamp)
        return dt.strftime("%H:%M") if dt.date() == datetime.now().date() else dt.strftime("%m-%d %H:%M")

    span = ""
    if stamps:
        span = f" ({when(stamps[0])}" + (f"–{when(stamps[-1])})" if when(stamps[-1]) != when(stamps[0]) else ")")
    n = len(items)
    lines = [f"[{seat}] {n} message{'s' if n != 1 else ''} came while this address was offline{span}. "
             "None of them ran — send again what you still want:"]
    for i, (stamp, body) in enumerate(sorted(items, key=lambda it: it[0]), 1):
        if i > HELD_LISTED:
            lines.append(f"… and {n - HELD_LISTED} more")
            break
        text = " ".join(body.split())
        lines.append(f"{i}. {when(stamp) + ' ' if stamp else ''}{text[:120]}{'…' if len(text) > 120 else ''}")
    return "\n".join(lines)


def _hold(mouth: Any, sender: str, stamp: float, body: str, send: Callable[[Any, str, str], Any]) -> None:
    """Keep a held message for the burst's one answer; the first schedules it."""
    held = getattr(mouth, "held", None)
    if held is None:
        held = mouth.held = {}
        mouth.held_tasks = {}
    held.setdefault(sender, []).append((stamp, body))
    if sender in mouth.held_tasks:
        return

    async def answer() -> None:
        await asyncio.sleep(HELD_ANSWER_S)
        items = held.pop(sender, [])
        mouth.held_tasks.pop(sender, None)
        if items:
            await send(mouth, sender, held_answer(mouth.account.seat, items))

    mouth.held_tasks[sender] = asyncio.ensure_future(answer())   # a strong ref: asyncio holds tasks weakly


async def handle_dm(mouth: Any, stanza: Any, *, cfg_load: Callable[[], Any],
                    run_seat: Optional[Callable[[str, str], Any]] = None,
                    send: Optional[Callable[[Any, str, str], Any]] = None,
                    send_file: Optional[Callable[[Any, str, Path], Any]] = None) -> None:
    """One DM, in its place in line. Everything that decides the line is read
    on arrival, before any await: whether the server held the message (it
    never runs), and its ticket — it runs the seat only after the one before
    it is done, one seat process at a time in the order they came, and past
    :data:`QUEUE_MAX` waiting it is told busy (2026-11-09: six dj runs started
    in one second, the busy flag set only after the config, lane and decrypt
    awaits)."""
    held = held_stamp(mouth, stanza)
    if not hasattr(mouth, "pending"):
        mouth.pending = 0
    if held is not None or mouth.pending > QUEUE_MAX:      # never in line: held, or the line is full
        async def no_turn() -> bool:
            return False

        await _handle_dm(mouth, stanza, no_turn, held, cfg_load=cfg_load, run_seat=run_seat, send=send,
                         send_file=send_file)
        return
    prev = getattr(mouth, "last_turn", None)
    mine = asyncio.get_running_loop().create_future()
    mouth.last_turn = mine
    mouth.pending += 1

    async def my_turn() -> bool:
        if prev is not None and not prev.done():
            await asyncio.shield(prev)
        return True

    try:
        await _handle_dm(mouth, stanza, my_turn, held, cfg_load=cfg_load, run_seat=run_seat, send=send,
                         send_file=send_file)
    finally:
        mouth.pending -= 1
        if prev is None or prev.done():
            mine.set_result(None)
        else:                              # done without its turn (dropped, refused): the line holds behind it
            prev.add_done_callback(lambda _f: mine.done() or mine.set_result(None))


async def _handle_dm(mouth: Any, stanza: Any, my_turn: Callable[[], Any], held: Optional[float], *,
                     cfg_load: Callable[[], Any],
                     run_seat: Optional[Callable[[str, str], Any]] = None,
                     send: Optional[Callable[[Any, str, str], Any]] = None,
                     send_file: Optional[Callable[[Any, str, Path], Any]] = None) -> None:
    """One DM to a seat's address: the house's gate (OMEMO, a trusted device,
    the allowlist, the rate limit), then the seat runs on it in its own
    process (``xlii seat run <seat> --json --stdin``: its own hire and caps,
    as a local run) and the reply goes back from the seat's address."""
    from xlii.daemon_gate import omemo_device_trusted

    if send is None:
        from xlii.daemon import send_encrypted as send      # the [daemon] extra: the real session has it
    send_encrypted = send
    if stanza["type"] not in ("chat", "normal"):
        return
    seat = mouth.account.seat
    sender = _bare(stanza["from"])
    house = mouth.house
    cfg = await asyncio.to_thread(cfg_load)
    now = states(cfg).get(mouth.account.localpart, (AVAILABLE, "free"))
    allowed = set(getattr(getattr(house, "cfg", None), "allowed_jids", None) or [])
    from xlii.roster import lane_open

    verdict, why = door_decision(
        sender=sender, seat_senders={a.jid for a in seat_accounts(cfg)}, allowlisted=sender in allowed,
        dark=now[1] == "the house is dark", benched=now[1] == "benched",
        busy=now[0] == BUSY,                   # the owner's own run; DMs to this address queue (_turn)
        lane_open=await asyncio.to_thread(lane_open, seat), seat=seat)

    def audit(status: str) -> None:
        try:
            house._audit(sender, None, f"seat {seat}: {status}")
        except Exception:  # noqa: BLE001 — the audit is a record, never a gate
            pass

    if verdict == DROP:
        audit(f"rejected: {why}")
        return
    from xlii import dj_remote

    if seat in dj_remote.REMOTE_SEATS:
        # the dj widget's presses (proposals/dj-remote.md): a WebXDC update on
        # the widget's thread, unencrypted by Cheogram's design, taken from an
        # allowlisted sender only, run as the radio card's own verb — code,
        # never a seat turn — and answered with the station's state.
        press = dj_remote.update_of(stanza)
        if press is not None:
            thread, payload = press
            ok, reason = house.rate_limiter.check(sender)
            if not ok:
                audit(f"rate-limited: {reason}")
                return
            if verdict == REFUSE and not why.startswith("busy"):     # busy is a turn's state; a press is code
                audit(f"refused: {why}")
                await dj_remote.refuse(mouth, sender, thread, why)
                return
            await dj_remote.handle(mouth, sender, thread, payload, held=held is not None, audit=audit)
            return
    if dj_remote.has_webxdc_mark(stanza):
        # speak-easy #69: any WebXDC update other than a valid dj remote press
        # is never a seat's turn, never a wire ask, and never the owner's ask.
        audit("rejected: webxdc update")
        return
    xep = mouth["xep_0384"]
    if not xep.is_encrypted(stanza):
        audit("rejected: unencrypted")
        msg = mouth.make_message(mto=sender, mtype="chat")
        msg["body"] = f"[{seat}] OMEMO required; message rejected."
        msg.send()
        return
    ok, reason = house.rate_limiter.check(sender)
    if not ok:
        audit(f"rate-limited: {reason}")
        return
    try:
        inner, device_info = await xep.decrypt_message(stanza)
        body = (inner["body"] or "").strip()
    except Exception as e:  # noqa: BLE001 — said, nothing run
        audit(f"decrypt error: {type(e).__name__}")
        await send_encrypted(mouth, sender, f"[{seat}] decryption failed: {type(e).__name__}")
        return
    if not omemo_device_trusted(device_info) and not await _house_vouches(mouth, sender, device_info):
        audit("rejected: untrusted device")
        await send_encrypted(mouth, sender, f"[{seat}] device not trusted. Message the house first "
                                            f"({getattr(house, 'boundjid', None) and house.boundjid.bare}) "
                                            "from this device, or pin it there with `xlii daemon trust`.")
        return
    if dj_remote.has_webxdc_mark(inner):
        # speak-easy #69: a decrypted stanza carrying a WebXDC update mark is
        # never a wire ask and never a seat's turn.
        audit("rejected: webxdc update")
        return
    from xlii import widget_wire

    # A widget's wire message (xlii-mojo docs/widgets/wire.md; proposals/
    # widget-wire.md; speak-easy #69): taken ONLY when it carries both marks —
    # a non-empty outer <thread> and a JSON body with the widget's name key set
    # to integer 1. Answered by code on this box — never a seat turn, at the
    # seat that serves the widget or at one that does not. Busy is a turn's
    # state; an ask is code and runs through it.
    thread = dj_remote.thread_of(stanza)
    hit = widget_wire.ask_of(body, thread=thread)
    if hit is not None:
        name, ask = hit
        wire = next((w for w in widget_wire.wires_of(seat) if w.name == name), None)
        if wire is None:
            audit("wire: a message for a widget this seat does not serve, not read")
            return
        # every page on this wire answers only the owner; a guest keeps the
        # typed chat, and dj's remote above (owner 2026-12-25, speak-easy #88)
        if not _is_owner_sender(mouth.house, sender):
            audit(f"{wire.name}: refused (not owner)")
            await widget_wire.refuse(wire, mouth, sender, thread, ask,
                                     "only the owner may use this page.", send=send_encrypted)
            return
        if verdict == REFUSE and not why.startswith("busy"):
            audit(f"{wire.name}: closed")
            await widget_wire.refuse(wire, mouth, sender, thread, ask, why, send=send_encrypted)
            return
        await widget_wire.handle(wire, mouth, sender, thread, ask, held=held is not None, audit=audit,
                                 send=send_encrypted, send_file=send_file)
        if wire.name == "maps" and held is None:
            from xlii import maps_remote

            maps_remote.remember_widget(sender, thread, cmd=str(ask.get("cmd") or ""), units=ask.get("units"))
        return
    served = widget_wire.wires_of(seat)
    if dj_remote.widget_file(body) and seat not in dj_remote.REMOTE_SEATS:
        # the widget itself arriving: its link does not say which widget it
        # is, so nothing is said back (dj greeted the maps widget,
        # 2026-12-11); the page says hello when it is opened. At a seat that
        # serves no widget it is still a file, never the seat's ask (turner
        # was handed a widget's link as a turn, 2026-12-13).
        audit(f"{served[0].name if served else 'wire'}: a widget file arrived, not greeted")
        return
    shared_point: Optional[tuple[float, float]] = None
    shared_until: Optional[float] = None
    shared_expiry = ""
    if body and held is None and verdict != REFUSE:
        for w in served:
            if w.name == "maps" and w.told is not None:
                from xlii import atlas_hands, maps_remote

                pt = maps_remote.shared_location(body)
                if pt is not None:
                    if not _is_owner_sender(mouth.house, sender):
                        audit("maps: shared location ignored (not owner)")
                        return
                    taken = w.told(body)
                    if taken is not None:
                        audit(f"{w.name}: {taken[1]}")
                        status = atlas_hands.here_status()
                        shared_point = pt
                        shared_until = status[1] if status is not None else None
                        shared_expiry = taken[0]
                    break
            # a body that is the seat's by code though it is no wire message
            taken = w.told(body) if w.told is not None else None
            if taken is not None:
                audit(f"{w.name}: {taken[1]}")
                await send_encrypted(mouth, sender, f"[{seat}] {taken[0]}")
                return
    typed = next((w for w in served if w.typed), None)
    if typed is not None:
        # a seat that takes no turns (atlas): typed text gets one line
        if body and held is None:
            audit(f"{typed.name}: typed text, not read")
            await send_encrypted(mouth, sender, f"[{seat}] {typed.typed}")
        return
    if verdict == REFUSE:
        audit(f"refused: {why}")
        await send_encrypted(mouth, sender, f"[{seat}] {why}")
        return
    if seat in dj_remote.REMOTE_SEATS and dj_remote.widget_file(body):
        # the widget itself arriving (its .xdc link): answer the state on its
        # thread at once; the file is never a seat's ask
        thread = dj_remote.thread_of(stanza)
        audit("dj remote: widget arrived" if thread else "dj remote: widget with no thread, ignored")
        if thread:
            await dj_remote.greet(mouth, sender, thread)
        return
    if not body:
        return
    if held is not None:
        audit("held: came while offline, not run")
        _hold(mouth, sender, held, body, send_encrypted)
        return
    guest = not _is_owner_sender(mouth.house, sender)
    if run_seat is None:
        from xlii.job_steps import run_seat_process

        def run_seat(name: str, ask: str) -> Any:
            if shared_point is not None:
                from xlii import maps_remote

                return run_seat_process(
                    name,
                    maps_remote.SHARED_TURN_TASK,
                    None,
                    shared_point=shared_point,
                    shared_until=shared_until,
                )
            return run_seat_process(name, ask, None, guest=guest)
        ask_body = body
    elif shared_point is not None:
        from xlii import maps_remote

        ask_body = maps_remote.shared_point_context(shared_point, shared_until)
    else:
        ask_body = body

    if not await my_turn():                    # one seat process at a time, in arrival order
        audit("refused: busy, queue full")
        await send_encrypted(mouth, sender, f"[{seat}] busy, with {QUEUE_MAX} asks waiting; "
                                            "ask again when this address shows free")
        return
    mouth.running = True
    mouth.show((BUSY, "busy"))
    audit("work")
    turn_started = time.time()
    from xlii import maps_remote

    is_maps_seat = seat in maps_remote.MAPS_SEATS
    if is_maps_seat:
        from xlii import atlas_hands

        atlas_hands.clear_last_route()
    try:
        answer = await asyncio.wait_for(asyncio.to_thread(run_seat, seat, ask_body), SEAT_ASK_TIMEOUT_S)
    except asyncio.TimeoutError:
        audit("timed out")
        if shared_expiry:
            await send_encrypted(mouth, sender, f"[{seat}] {shared_expiry}")
        else:
            await send_encrypted(mouth, sender, f"[{seat}] took over {int(SEAT_ASK_TIMEOUT_S // 60)} minutes; "
                                                "this address is free again, the run may still finish on the box")
        return
    finally:
        mouth.running = False
    if shared_expiry:
        if answer.ok and answer.reply:
            reply = maps_remote.with_expiry_line(answer.reply, shared_expiry, shared_until)
        else:
            reply = f"[{seat}] {shared_expiry}"
    else:
        reply = answer.reply if answer.ok else f"[{seat}] {answer.detail}"
    if is_maps_seat and answer.ok and reply and _is_owner_sender(mouth.house, sender):
        pushed = maps_remote.consume_chat_route(sender, since=turn_started)
        if pushed is not None:
            widget_thread, rid, push_doc, push_words = pushed
            ok = await send_encrypted(
                mouth,
                sender,
                maps_remote.body_of(push_doc),
                dress=lambda st: maps_remote.dress(st, widget_thread),
            )
            if ok is not False:
                audit(f"maps: {push_words}")
                reply = f"{reply.rstrip()}\n{maps_remote.route_link(rid)}"
            else:
                audit("maps: push route send-failed")
    elif is_maps_seat:
        from xlii import atlas_hands

        atlas_hands.clear_last_route()
    await send_encrypted(mouth, sender, reply or f"[{seat}] (no answer)")


def took_too_long() -> str:
    """What :func:`run_handed` says of a run that passed the limit. The
    hand-off files a timeout by this whole sentence (phone_handoff.deliver),
    never by a word a seat's own failure could carry."""
    return f"it took over {int(SEAT_ASK_TIMEOUT_S // 60)} minutes; the run may still finish on the box"


async def run_handed(seat: str, ask: str, *, mouth: Any = None,
                     run_seat: Optional[Callable[[str, str], Any]] = None,
                     owner: bool = False) -> tuple[bool, str, str]:
    """An ask Mojo handed this seat from the phone (proposals/mojo-knows-its-
    house.md K9): the seat runs in its own process as for a DM, in the same
    line as the DMs to its address when it has one (one run at a time, shown
    busy), under the same time limit. *owner*: the ask is the owner's own; one
    nobody vouches for runs as a guest's. ``(ok, reply, why not)``; never
    raises for a run that failed or ran out of time."""
    if run_seat is None:
        from xlii.job_steps import run_seat_process

        def run_seat(name: str, ask: str) -> Any:
            return run_seat_process(name, ask, None, guest=not owner)

    mine = None
    prev = None
    if mouth is not None:
        prev = getattr(mouth, "last_turn", None)
        mine = asyncio.get_running_loop().create_future()
        mouth.last_turn = mine
    try:
        if prev is not None and not prev.done():
            await asyncio.shield(prev)
        if mouth is not None:
            mouth.running = True
            mouth.show((BUSY, "busy"))
        try:
            answer = await asyncio.wait_for(asyncio.to_thread(run_seat, seat, ask), SEAT_ASK_TIMEOUT_S)
        except asyncio.TimeoutError:
            return False, "", took_too_long()
        finally:
            if mouth is not None:
                mouth.running = False
    finally:
        if mine is not None and not mine.done():
            mine.set_result(None)
    if not answer.ok:
        return False, "", str(answer.detail or "the seat did not answer")
    return True, str(answer.reply or ""), ""


# --------------------------------------------------------------------------- #
#  S3c: a lent seat speaks for itself in the job room
# --------------------------------------------------------------------------- #

ROOM_WAIT_S = 60.0


def _jid(raw: str) -> Any:
    """slixmpp's JID when slixmpp is here (join_muc_wait wants one), else the
    string — the [daemon] extra is what makes a real session at all."""
    try:
        from slixmpp.jid import JID

        return JID(raw)
    except ImportError:
        return raw


def lent_room(account: SeatAccount, cfg: Any) -> str:
    """The job room a seat's own session joins: set only for a lent seat
    (``/seat lend on`` — the owner's typed phrase) when ``jobs.muc`` is set."""
    try:
        from xlii.farm import job_muc_room
        from xlii.roster import lendable_seats

        room = job_muc_room(cfg)
        return room if room and account.seat in lendable_seats() else ""
    except Exception:  # noqa: BLE001 — no room, no join
        return ""


async def join_room(mouth: Any, house: Any, cfg_load: Callable[[], Any], *, wait: float = ROOM_WAIT_S) -> bool:
    """A lent seat's session joins the job room as itself (nick = its
    localpart, seat-jids S3c): once the house has joined, the house — the
    room's owner — makes the seat's address a member, the seat joins, and
    the house's runtime speaks for the seat through it. Returns whether it
    joined; a failure is named in the log and the seat keeps its mouth."""
    cfg = await asyncio.to_thread(cfg_load)
    room = lent_room(mouth.account, cfg)
    if not room:
        return False
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    rt = getattr(house, "_farm_runtime", None)
    while rt is None:
        if loop.time() > deadline:
            log.warning("seat %s: the house never joined %s; not joining", mouth.account.seat, room)
            return False
        await asyncio.sleep(1.0)
        rt = getattr(house, "_farm_runtime", None)
    try:
        await house["xep_0045"].set_affiliation(room, "member", jid=mouth.account.jid)
    except Exception as e:  # noqa: BLE001 — already a member, or not the room's owner: try the join
        log.info("seat %s: membership in %s not granted (%s)", mouth.account.seat, room, e)
    nick = mouth.account.localpart
    try:
        await mouth["xep_0045"].join_muc_wait(_jid(room), nick, maxstanzas=0, timeout=30)
    except Exception as e:  # noqa: BLE001 — the machine keeps speaking for it (S3b)
        log.warning("seat %s: could not join %s as %s (%s)", mouth.account.seat, room, nick, e)
        return False
    from xlii.farm_xmpp import _send_groupchat

    rt.seat_senders[nick] = lambda body: _send_groupchat(mouth, room, body)
    rt.post_offer(force=True)
    log.info("seat %s speaks in %s as %s", mouth.account.seat, room, nick)
    return True


def stop_mouths(mouths: list[Any]) -> None:
    for mouth in mouths:
        mouth.stopping = True
        try:
            mouth.disconnect()
        except Exception:  # noqa: BLE001 — teardown: a closed stream has nothing to close
            pass
