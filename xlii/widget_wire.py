"""The wire: a widget Mojo ships talks to the seat of its chat (xlii-mojo
``docs/widgets/wire.md``; speak-easy #27, #28, #30, #47).

A wire message is one line of JSON as the body of an OMEMO-encrypted chat
message on the widget's ``<thread>``, carrying the widget's own name as a key
with the integer 1: ``{"maps": 1, "cmd": "hello"}``, ``{"scribe": 1, "cmd":
"note", …}``. It is for what is private — where the phone is, a note, a
shift — and so it is never a WebXDC update, which Cheogram sends in the
clear.

This module is what every wire seat shares. :data:`WIRES` names each widget
with the seats that serve it and the function that answers it;
:func:`ask_of` reads a decrypted body; :func:`handle` answers one ask by
code, off the loop — never a seat turn, so no brain is handed what was sent
and no job record keeps it; :func:`dress` readies the encrypted answer (the
thread put back, ``<no-store/>``). The seat's mouth
(:mod:`xlii.seat_mouths`) calls in after the house's gate: OMEMO, a trusted
device, the allowlist, the rate limit.

The rules that hold for every wire seat:

* only the owner is answered: anyone else on the allowlist is a guest, who
  may type in the seat's chat but is refused at its page, with nothing run
  (:func:`refuse`; speak-easy #88);
* a wire message is never a seat turn — not at the seat that serves the
  widget, and not at one that does not (a page opened in the wrong chat says
  ``hello`` and hears nothing; its JSON is not handed to a brain);
* the audit says what happened and never what was said;
* a widget file that arrives is not greeted: its link does not name the
  widget. The page says ``hello``;
* an ask the server held is answered ``stale`` and runs nothing.

A seat says which widgets it serves through service discovery
(:func:`features_of`; speak-easy #28), so Mojo offers a widget only in its
own seat's chat.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from xml.etree import ElementTree as ET

log = logging.getLogger(__name__)

NS_HINTS = "urn:xmpp:hints"
NS_SEAT = "urn:xlii:seat:0"                 # "this address is a seat, and says which widgets it serves"
NS_WIDGET = "urn:xlii:widget:"              # + the widget's manifest name
ASK_MAX = 66_000                            # bytes of a body; Mojo sends at most 16,384 characters
ANSWER_MAX = 40_000                         # bytes of an answer's body
CMD_MAX = 20
ID_MAX = 40
WAIT_S = 25.0                               # an answer is promised inside 30 s


@dataclass(frozen=True)
class Wire:
    """One widget's wire: its manifest name (the message key), the seats that
    serve it, and ``run(seat, ask, thread) → (answer, audit words)``. *typed*
    is the one line a seat that takes no turns answers typed text with;
    empty, typed text is the seat's ordinary turn. *told* takes a body
    that is no wire message and yet is the seat's by code (a location shared
    at the maps seat): ``(reply, audit words)`` or None. *digest* gives the lines
    the seat is told at the start of its own run about what this widget
    filed on its desk (:mod:`xlii.desk_digest`)."""

    name: str
    seats: frozenset
    run: Callable[[str, dict, str], tuple[dict, str]]
    typed: str = ""
    wait_s: float = WAIT_S
    digest: Optional[Callable[[str], list]] = None
    told: Optional[Callable[[str], Optional[tuple]]] = None
    widget: str = ""                 # manifest name in service discovery when it differs from wire key (paper -> paperbot)
    file_for: Optional[Callable[[str, dict, dict], Optional[Path]]] = None


def wires() -> dict[str, Wire]:
    """Every wire this box speaks, by widget name."""
    from xlii import appster_desk, atlas_runs, broker_desk, courier_desk, lyria_wire, maps_remote, mechanic_desk, paperbot_desk, scribe_inbox, toolroom_ledger

    return {
        "maps": Wire("maps", maps_remote.MAPS_SEATS, lambda seat, ask, thread: maps_remote.run(seat, ask),
                     wait_s=maps_remote.PLAN_WAIT_S, digest=maps_remote.digest, told=maps_remote.told),
        "runs": Wire("runs", atlas_runs.RUNS_SEATS, atlas_runs.run, digest=atlas_runs.digest),
        "scribe": Wire("scribe", scribe_inbox.SEATS, scribe_inbox.run, digest=scribe_inbox.digest),
        "toolroom": Wire("toolroom", toolroom_ledger.SEATS, toolroom_ledger.run, digest=toolroom_ledger.digest),
        "courier": Wire("courier", courier_desk.SEATS, courier_desk.run),
        "paper": Wire("paper", paperbot_desk.SEATS, paperbot_desk.run, widget=paperbot_desk.WIDGET_NAME),
        "appster": Wire("appster", appster_desk.SEATS, appster_desk.run, digest=appster_desk.digest,
                        file_for=appster_desk.file_for),
        "made": Wire("made", appster_desk.made_seats(), appster_desk.run_made,
                     file_for=appster_desk.made_file_for),
        "broker": Wire("broker", broker_desk.SEATS, broker_desk.run, widget=broker_desk.WIDGET_NAME),
        "dash": Wire("dash", mechanic_desk.SEATS, mechanic_desk.run_dash),
        "garage": Wire("garage", mechanic_desk.SEATS, mechanic_desk.run_garage, digest=mechanic_desk.digest),
        "lyria": Wire("lyria", lyria_wire.SEATS, lyria_wire.run, wait_s=lyria_wire.MAKE_WAIT_S),
    }


def wires_of(seat: str) -> list[Wire]:
    """The wires a seat serves."""
    return [w for w in wires().values() if seat in w.seats]


def widgets_of(seat: str) -> list[str]:
    """The widgets a seat serves, by manifest name: its wires, and dj's
    remote (a WebXDC widget, not a wire)."""
    from xlii import dj_remote

    names = [w.widget or w.name for w in wires_of(seat)]
    if seat in dj_remote.REMOTE_SEATS:
        names.append("dj")
    return sorted(names)


def features_of(seat: str) -> list[str]:
    """What a seat's address says in service discovery (speak-easy #28):
    that it is a seat, and a feature for each widget it serves. A seat with
    no widget says only the first, and Mojo then offers none in its chat."""
    return [NS_SEAT, *(NS_WIDGET + name for name in widgets_of(seat))]


# --------------------------------------------------------------------------- #
#  reading an ask
# --------------------------------------------------------------------------- #

def ask_of(body: str, *, thread: Optional[str] = None) -> Optional[tuple[str, dict[str, Any]]]:
    """``(widget, ask)`` when a decrypted *body* carries a wire ask's marks,
    else None (speak-easy #69; xlii-mojo ``docs/widgets/wire.md``).

    A wire ask carries two marks together:

    1. a non-empty outer ``<thread>`` (enforced whenever *thread* is passed),
       and
    2. a JSON object with a single widget name as a key whose value is the
       integer ``1`` (and no other widget name so).

    Returns ``("", doc)`` when two known widgets are marked ``1`` or an unknown
    widget name is marked ``1`` alongside a ``cmd`` string (nobody's: never
    handed to a seat brain on that thread). A body without those marks is never
    read as a widget's ask."""
    if thread is not None and not (thread or "").strip():
        return None
    text = (body or "").strip()
    if not text.startswith("{") or len(text.encode("utf-8", "replace")) > ASK_MAX:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    known = [k for k in doc if k in wires() and type(doc[k]) is int and doc[k] == 1]
    if len(known) == 1:
        return known[0], doc
    looks = isinstance(doc.get("cmd"), str) and any(type(v) is int and v == 1 for k, v in doc.items() if k != "cmd")
    return ("", doc) if known or looks else None


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())[:limit]


# --------------------------------------------------------------------------- #
#  answering
# --------------------------------------------------------------------------- #

def no(widget: str, ack: str, rid: str, code: str, line: str) -> dict[str, Any]:
    """An ask that was not done: a short code the page branches on, and the
    sentence for the owner."""
    doc: dict[str, Any] = {widget: 1, "ack": ack}
    if rid:
        doc["id"] = rid
    doc.update(no=code, line=line)
    return doc


def body_of(doc: dict[str, Any]) -> str:
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False)


def size_of(doc: dict[str, Any]) -> int:
    return len(body_of(doc).encode("utf-8"))


def dress(stanza: Any, thread: str) -> None:
    """An encrypted answer, made ready to send: the widget's ``<thread>`` put
    back (the OMEMO plugin sends the bare minimum and drops it), and the
    server told to keep no copy — an answer is for the page that is waiting,
    not for the archive or a later catch-up."""
    xml = stanza.xml
    for el in list(xml):
        if el.tag in (f"{{{NS_HINTS}}}store", "{jabber:client}thread", "thread"):
            xml.remove(el)
    if thread:
        ET.SubElement(xml, "{jabber:client}thread").text = thread
    ET.SubElement(xml, f"{{{NS_HINTS}}}no-store")


async def _send(send: Callable[..., Any], mouth: Any, to: str, thread: str, doc: dict[str, Any]) -> None:
    await send(mouth, to, body_of(doc), dress=lambda stanza: dress(stanza, thread))


async def send_chat_file(mouth: Any, to: str, path: Path, *, send: Callable[..., Any]) -> None:
    """Encrypt (XEP-0454), upload (XEP-0363), and send a file link into the
    seat's chat as an OMEMO message (off the widget's thread so Mojo opens the
    ``.xdc`` file in the chat)."""
    from xlii import media_out

    name, mime, ciphertext, iv, key = await asyncio.to_thread(media_out.prepare_upload, path)
    url = await mouth["xep_0363"].upload_file(
        filename=name,
        size=len(ciphertext),
        content_type=mime,
        input_file=io.BytesIO(ciphertext),
        timeout=60,
    )
    ok = await send(mouth, to, media_out.aesgcm_url(url, iv, key))
    if ok is False:
        raise RuntimeError("OMEMO file link was not sent")


async def handle(wire: Wire, mouth: Any, sender: str, thread: str, ask: dict[str, Any], *, held: bool,
                 audit: Callable[[str], None], send: Callable[..., Any],
                 send_file: Optional[Callable[[Any, str, Path], Any]] = None) -> None:
    """One ask from a widget's page, answered on its thread. A held one (the
    server kept it while the seat was offline) runs nothing. The work runs
    off the loop and is given the wire's time; an answer over the size cap is
    never sent. When *wire* names a file to deliver into the chat (:attr:`Wire.file_for`),
    it is uploaded and sent before the positive ack; a delivery failure turns
    the ack into ``no: "closed"``."""
    seat = mouth.account.seat
    cmd, rid = _text(ask.get("cmd"), CMD_MAX), _text(ask.get("id"), ID_MAX)
    if held:
        audit(f"{wire.name} {cmd or 'ask'} stale")
        await _send(send, mouth, sender, thread,
                    no(wire.name, cmd, rid, "stale", "That ask came while the seat was offline; nothing ran."))
        return
    try:
        doc, words = await asyncio.wait_for(asyncio.to_thread(wire.run, seat, ask, thread), wire.wait_s)
    except asyncio.TimeoutError:
        doc, words = no(wire.name, cmd, rid, "busy", "That is taking too long; ask again."), f"{cmd or 'ask'} busy"
    except Exception as e:  # noqa: BLE001 — the page hears it failed; the log gets the type and nothing of the ask
        log.error("%s: %s failed (%s)", wire.name, cmd or "ask", type(e).__name__)
        doc, words = no(wire.name, cmd, rid, "closed", "That did not work on the box."), f"{cmd or 'ask'} failed"
    if not doc.get("no") and wire.file_for is not None:
        try:
            deliver_path = await asyncio.wait_for(asyncio.to_thread(wire.file_for, seat, ask, doc), wire.wait_s)
            if deliver_path is not None:
                if send_file is not None:
                    await send_file(mouth, sender, deliver_path)
                else:
                    await send_chat_file(mouth, sender, deliver_path, send=send)
        except Exception as e:  # noqa: BLE001 — never falsely ack a file that did not send
            log.error("%s: %s file delivery failed (%s)", wire.name, cmd or "ask", type(e).__name__)
            doc = no(wire.name, cmd, rid, "closed", "Could not deliver the app file into this chat.")
            words = f"{cmd or 'ask'} send-failed"
    if size_of(doc) > ANSWER_MAX:
        doc, words = no(wire.name, cmd, rid, "too-long", "The answer is too long to send to the phone."), f"{cmd or 'ask'} too-long"
    audit(f"{wire.name} {words}")
    await _send(send, mouth, sender, thread, doc)


async def refuse(wire: Wire, mouth: Any, sender: str, thread: str, ask: dict[str, Any], why: str, *,
                 send: Callable[..., Any]) -> None:
    """The door said no (a closed lane, DARK, the bench): the page hears why."""
    cmd, rid = _text(ask.get("cmd"), CMD_MAX), _text(ask.get("id"), ID_MAX)
    await _send(send, mouth, sender, thread, no(wire.name, cmd, rid, "closed", f"{why[:1].upper()}{why[1:]}"))
