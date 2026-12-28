"""Throne status wire: Mojo's home-screen status strip (speak-easy #78).

The phone's home screen asks the house throne (``throne@``) over the existing
OMEMO wire on thread ``xlii-mojo-status``::

    {"status": 1, "ask": ["nodes", "voice", "weather", "agents"], "weather": "home"}

The throne answers on the same thread with ``<no-store/>``::

    {"status": 1,
     "nodes": [{"name": "desk", "online": true}, {"name": "node", "online": false}],
     "voice": {"name": "eve", "on_air": true},
     "weather": {"place": "Sampletown", "now": "41°F, Clear sky"},
     "agents": [{"name": "scribe", "jid": "scribe@example.test", "app": true, "enabled": true, "lane": "closed"}]}

Part 3 (speak-easy #78): when the owner's paired phone sends the plain chat
message ``Please enable <name> for the app.``, the throne mints the seat's
house XMPP address by code (never a model turn, owner + TOTP elevation gated,
refused under DARK) and answers in Mojo's chat that the lane waits for the
desk. It never opens a lane.

Rules:
- Pure code, never a model turn, never shown in chat.
- Owner's paired phone only (strangers and guests get nothing).
- Leave out any part the box does not know.
- Names and the house's own seat addresses only: never an IP address, host/URL,
  external JID, coordinate, API key, or credential-like voice ID.
- Always under :data:`xlii.widget_wire.ANSWER_MAX` (40 kB).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any, Callable, Optional

from xlii import widget_wire

log = logging.getLogger(__name__)

THREAD = "xlii-mojo-status"
PARTS = ("nodes", "voice", "weather", "agents")
TEXT_MAX = 40                      # phone cuts each tile's text to 40 characters
AGENTS_MAX = 64                    # phone reads at most 64 agents
NODE_TIMEOUT_S = 5.0               # per-node probe cap (all nodes run concurrently)
WAIT_S = 15.0                      # overall handler budget
STALE_AFTER_S = 300.0              # 5 minutes: older asks are dropped
ON_AIR_ENGINES = frozenset({"xai", "gemini", "elevenlabs"})

_IPV4_RE = re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)")
_IPV6_RE = re.compile(r"(?:[0-9a-fA-F]{0,4}:){2,}[0-9a-fA-F]{0,4}")
_COORD_PAIR_RE = re.compile(r"(?<!\d)-?\d{1,3}\.\d{2,}\s*[,/\s]\s*-?\d{1,3}\.\d{2,}(?!\d)")
_COORD_LABEL_RE = re.compile(r"\b(?:lat|lon|lng|latitude|longitude)\s*[:=]", re.IGNORECASE)
_ENABLE_AGENT_RE = re.compile(
    r"^\s*(?:please\s+)?enable\s+([a-zA-Z0-9][a-zA-Z0-9_-]{0,31})\s+for\s+the\s+app\.?\s*$",
    re.IGNORECASE,
)


def is_status_thread(thread: str) -> bool:
    """True when *thread* is the home-screen status wire thread."""
    return (thread or "").strip() == THREAD


def _clean_text(value: Any, cap: int = TEXT_MAX) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    raw = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in str(value))
    return " ".join(raw.split())[:cap]


def _finite_float(raw: Any) -> Optional[float]:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (ValueError, TypeError):
        return None
    return val if math.isfinite(val) else None


def _looks_like_address(text: str) -> bool:
    if not text:
        return False
    if "://" in text or "@" in text:
        return True
    if _IPV4_RE.search(text) or _IPV6_RE.search(text):
        return True
    return False


def _looks_like_coords(text: str) -> bool:
    if not text:
        return False
    return bool(_COORD_PAIR_RE.search(text) or _COORD_LABEL_RE.search(text))


def _safe_node_name(raw: Any) -> str:
    name = _clean_text(raw, TEXT_MAX)
    if not name or _looks_like_address(name):
        return ""
    return name


def _house_is_dark() -> bool:
    """Fail-closed DARK check: an unreadable power meter counts as DARK."""
    try:
        from xlii.power import house_is_dark

        return bool(house_is_dark())
    except Exception:  # noqa: BLE001 — fail closed on unreadable meter
        return True


def ask_of(body: str, *, thread: str) -> Optional[dict[str, Any]]:
    """Return the parsed status ask dict when *thread* and *body* carry both
    marks (``xlii-mojo-status`` thread + ``{"status": 1, ...}``), else None."""
    if not is_status_thread(thread):
        return None
    text = (body or "").strip()
    if not text.startswith("{") or len(text.encode("utf-8", "replace")) > widget_wire.ASK_MAX:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    if type(doc.get("status")) is not int or doc["status"] != 1:
        return None
    return doc


def _requested_parts(ask: dict[str, Any]) -> list[str]:
    raw = ask.get("ask")
    if raw is None:
        return list(PARTS)
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str):
            key = item.strip().lower()
            if key in PARTS and key not in out:
                out.append(key)
    return out


# --------------------------------------------------------------------------- #
#  part readers (each returns None when unknown so the part is left out)
# --------------------------------------------------------------------------- #

def _probe_node_no_dialog(remote: str, timeout: float) -> Any:
    """:func:`xlii.house_look._probe_node`, but never the thing that opens the vault.

    A connection with a password keeps it in the vault, and the vault may sit
    behind the OS keyring: a locked keyring answers a vault read with an unlock
    dialog on the owner's desktop. The phone asks on its own every few minutes,
    so a status ask must never raise that dialog (the house's rule for reads
    nobody at the desk started: ``opening_shop._key_state``, 2026-09-27). Unless
    the vault's master key is already in this process's environment, a node whose
    remote is vault-backed is not probed and reads as not reachable from here."""
    import os

    from xlii.remotefs import manager
    from xlii.vault import ENV_VAR, ENV_VAR_LEGACY

    spec = manager.spec(remote)
    if isinstance(spec, dict) and spec.get("vault_ref") and not any(
        os.environ.get(k, "").strip() for k in (ENV_VAR, ENV_VAR_LEGACY)
    ):
        raise RuntimeError("vault not asked")
    from xlii.house_look import _probe_node

    return _probe_node(remote, timeout)


def read_nodes(
    *,
    house_map_fn: Optional[Callable[[], Any]] = None,
    probe: Optional[Callable[[str, float], Any]] = None,
    timeout: float = NODE_TIMEOUT_S,
) -> Optional[list[dict[str, Any]]]:
    """This machine and every roster node from :mod:`xlii.house_map` with
    live reachability from :func:`xlii.house_look._probe_node` (never opening
    the vault: :func:`_probe_node_no_dialog`). Names only, never an address."""
    try:
        if house_map_fn is None:
            from xlii.house_map import current as _current

            m = _current()
        else:
            m = house_map_fn()
    except Exception:  # noqa: BLE001 — unknown house map -> omit part
        return None
    if m is None:
        return None

    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    host = getattr(m, "host", None)
    if host is not None:
        self_name = _safe_node_name(getattr(host, "body", "") or getattr(host, "hostname", ""))
        if self_name:
            seen.add(self_name.lower())
            out.append({"name": self_name, "online": True})

    nodes = list(getattr(m, "nodes", None) or [])
    if nodes:
        if probe is None:
            probe_fn = _probe_node_no_dialog
        else:
            probe_fn = probe

        pool = ThreadPoolExecutor(max_workers=min(8, len(nodes)), thread_name_prefix="mojo-status")
        try:
            futures = {
                n.name: pool.submit(probe_fn, n.remote, timeout)
                for n in nodes
                if getattr(n, "remote", "")
            }
            deadline = time.monotonic() + timeout + 1.5
            for n in nodes:
                name = _safe_node_name(getattr(n, "name", ""))
                if not name or name.lower() in seen:
                    continue
                seen.add(name.lower())
                fut = futures.get(getattr(n, "name", ""))
                online = False
                if fut is not None:
                    try:
                        fut.result(timeout=max(0.1, deadline - time.monotonic()))
                        online = True
                    except (FuturesTimeout, Exception):  # noqa: BLE001 — unreachable is online: false
                        online = False
                out.append({"name": name, "online": online})
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    return out if out else None


def read_voice(
    *,
    settings_fn: Optional[Callable[[], Any]] = None,
    state_fn: Optional[Callable[[], Any]] = None,
    dark_fn: Optional[Callable[[], bool]] = None,
    elevenlabs_cache_fn: Optional[Callable[[], Any]] = None,
) -> Optional[dict[str, Any]]:
    """The house's registered voice (``radio.voice``) and whether the radio
    station is currently running and speaking in that voice. Name only, never
    a key or credential-like ID."""
    from xlii import voices

    try:
        if settings_fn is None:
            from xlii.radio import load_settings as _load_settings

            s = _load_settings()
        else:
            s = settings_fn()
    except Exception:  # noqa: BLE001 — unreadable config -> omit part
        return None

    v = getattr(s, "voice", None) or voices.Voice()
    engine = str(getattr(v, "engine", "") or voices.DEFAULT_ENGINE).strip().lower()
    raw_voice = str(getattr(v, "voice", "") or "").strip()

    if engine == "device":
        name = "device"
    elif engine == "xai":
        if not raw_voice:
            name = voices.XAI_DEFAULT_VOICE
        elif voices._XAI_CUSTOM_VOICE_RE.fullmatch(raw_voice.lower()) or _looks_like_address(raw_voice):
            name = "xai"
        else:
            name = _clean_text(raw_voice, TEXT_MAX)
    elif engine == "gemini":
        name = _clean_text(raw_voice or voices.GEMINI_DEFAULT_VOICE, TEXT_MAX)
    elif engine == "elevenlabs":
        if not raw_voice:
            return None
        resolved = ""
        try:
            cache_fn = elevenlabs_cache_fn or voices.read_elevenlabs_voices_cache
            for entry in cache_fn() or ():
                if isinstance(entry, dict) and str(entry.get("voice_id") or "").strip() == raw_voice:
                    cand = _clean_text(entry.get("name", ""), TEXT_MAX)
                    if cand and cand != raw_voice and not _looks_like_address(cand):
                        resolved = cand
                    break
        except Exception:  # noqa: BLE001 — cache miss falls back to engine label
            resolved = ""
        name = resolved or "elevenlabs"
    else:
        return None

    if not name:
        return None

    try:
        if state_fn is None:
            from xlii.radio import read_state as _read_state

            running = _read_state() is not None
        else:
            running = state_fn() is not None
    except Exception:  # noqa: BLE001 — unreadable station state -> not on air
        running = False

    try:
        dark = bool((dark_fn or _house_is_dark)())
    except Exception:  # noqa: BLE001 — fail closed on DARK
        dark = True

    can_air = engine in ON_AIR_ENGINES and (engine != "elevenlabs" or bool(raw_voice))
    on_air = bool(running and not dark and can_air)
    return {"name": name, "on_air": on_air}


def read_weather(
    ask: dict[str, Any],
    *,
    weather_fn: Optional[Callable[[], Any]] = None,
) -> Optional[dict[str, Any]]:
    """Home weather from the daemon's pool (:func:`xlii.pool_sources.fresh_weather`).
    Coarse town name and short text only — never coordinates. Omitted when no
    town is set or no fresh reading is in the pool."""
    want_place = ask.get("weather")
    if want_place is not None:
        if not isinstance(want_place, str) or (want_place.strip() and want_place.strip().lower() != "home"):
            return None

    try:
        if weather_fn is None:
            from xlii.pool_sources import fresh_weather as _fresh_weather

            reading = _fresh_weather()
        else:
            reading = weather_fn()
    except Exception:  # noqa: BLE001
        return None

    if not isinstance(reading, dict):
        return None

    place = _clean_text(reading.get("place", ""), TEXT_MAX)
    if not place or _looks_like_coords(place) or _looks_like_address(place):
        return None

    now_text = ""
    now_block = reading.get("now")
    if isinstance(now_block, dict):
        temp = _finite_float(now_block.get("temp"))
        sky = _clean_text(now_block.get("sky", ""), TEXT_MAX)
        if temp is not None:
            bits = [f"{int(round(temp))}°F"]
            if sky and not _looks_like_coords(sky):
                bits.append(sky)
            now_text = _clean_text(", ".join(bits), TEXT_MAX)

    if not now_text:
        summary = _clean_text(reading.get("summary", ""), 200)
        prefix = f"{place}: "
        if summary.lower().startswith(prefix.lower()):
            summary = summary[len(prefix):].strip()
        if summary and not _looks_like_coords(summary):
            now_text = _clean_text(summary, TEXT_MAX)

    if not now_text or _looks_like_coords(now_text):
        return None

    return {"place": place, "now": now_text}


def read_agents(
    *,
    roster_fn: Optional[Callable[[], Any]] = None,
    cfg_fn: Optional[Callable[[], Any]] = None,
) -> Optional[list[dict[str, Any]]]:
    """Installed roster seats with their house XMPP addresses (bare, lowercase).

    On the box today, every roster seat can be given a house address
    (``/seat jid``) and opened for the phone (``/seat lane on``), so ``app`` is
    True for every roster seat and ``enabled`` is True when it already has a
    valid house-domain seat JID on the ledger. Capped at :data:`AGENTS_MAX`.
    """
    from xlii import jid_house

    try:
        if roster_fn is None:
            from xlii.roster import load_roster as _load_roster

            r = _load_roster()
        else:
            r = roster_fn()
    except Exception:  # noqa: BLE001 — unreadable roster -> omit part
        return None

    seats = getattr(r, "seats", None)
    if not isinstance(seats, dict) or not seats:
        return None

    cfg: Any = None
    try:
        if cfg_fn is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        else:
            cfg = cfg_fn()
    except Exception:  # noqa: BLE001 — unreadable config still lists roster seats as unenabled
        cfg = None

    dom = jid_house.house_domain(cfg) if cfg is not None else ""
    out: list[dict[str, Any]] = []
    for seat_name in sorted(seats):
        name = _safe_node_name(seat_name)
        if not name:
            continue
        raw_jid = jid_house.seat_jid(cfg, seat_name) if cfg is not None else ""
        jid = str(raw_jid or "").split("/", 1)[0].strip().lower()
        if not jid or not jid_house.valid_bare_jid(jid):
            jid = ""
        elif dom and jid.rsplit("@", 1)[-1] != dom:
            # House's own addresses only: never emit an external JID.
            jid = ""
        seat_obj = seats[seat_name]
        lane_state = "open" if bool(getattr(seat_obj, "lane", False)) else "closed"
        out.append({"name": name, "jid": jid, "app": True, "enabled": bool(jid), "lane": lane_state})
        if len(out) >= AGENTS_MAX:
            break

    return out if out else None


# --------------------------------------------------------------------------- #
#  part 3: plain chat invite ("Please enable <name> for the app.")
# --------------------------------------------------------------------------- #

def enable_agent_of(body: str) -> str:
    """Return the requested seat name when *body* is the phone's plain-chat
    invite (``Please enable <name> for the app.``), else ``""``."""
    m = _ENABLE_AGENT_RE.match(body or "")
    return m.group(1) if m else ""


def enable_agent_address(
    seat_name: str,
    *,
    elevate_check: Optional[Callable[[], Optional[str]]] = None,
    roster_fn: Optional[Callable[[], Any]] = None,
    cfg_fn: Optional[Callable[[], Any]] = None,
    dark_fn: Optional[Callable[[], bool]] = None,
    add_account_fn: Optional[Callable[..., Any]] = None,
) -> tuple[str, str]:
    """Mint a roster seat's house XMPP address by code — NEVER opens its lane.

    Returns ``(chat_reply, audit_outcome)``. Runs only after the daemon's
    OMEMO + trusted-device + owner (`is_admin_jid`) checks, and calls
    *elevate_check* (TOTP `/admin`) before minting a new account. Never
    touches ``roster.json`` and never leaks a password into chat or audit.
    """
    from xlii import jid_house

    want = (seat_name or "").strip()
    if not want:
        return "[daemon] enable-agent needs a seat name.", "enable-agent: empty name"

    try:
        dark = bool((dark_fn or _house_is_dark)())
    except Exception:  # noqa: BLE001 — fail closed on DARK
        dark = True
    if dark:
        return "[daemon] house is dark — cannot make a seat address right now.", "enable-agent: blocked (DARK)"

    try:
        if roster_fn is None:
            from xlii.roster import load_roster as _load_roster

            r = _load_roster()
        else:
            r = roster_fn()
    except Exception as e:  # noqa: BLE001
        return f"[daemon] could not read the roster ({type(e).__name__}).", "enable-agent: roster unreadable"

    seats = getattr(r, "seats", None) if r is not None else None
    if not isinstance(seats, dict):
        return "[daemon] no seats on the roster.", "enable-agent: roster empty"

    seat = seats.get(want)
    actual_name = want
    if seat is None:
        for k, v in seats.items():
            if k.lower() == want.lower():
                seat = v
                actual_name = k
                break
    if seat is None:
        return f"[daemon] no seat '{want}' on the roster.", f"enable-agent: unknown seat {want}"

    try:
        if cfg_fn is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        else:
            cfg = cfg_fn()
    except Exception as e:  # noqa: BLE001
        return f"[daemon] could not read house config ({type(e).__name__}).", "enable-agent: config unreadable"

    lane_open = bool(getattr(seat, "lane", False))
    existing = str(jid_house.seat_jid(cfg, actual_name) or "").split("/", 1)[0].strip().lower()
    if existing and jid_house.valid_bare_jid(existing):
        if lane_open:
            return (
                f"{actual_name} already has address {existing} and its lane is open; "
                "you can add it from the Agents list.",
                f"enable-agent: {actual_name} already enabled (lane open)",
            )
        return (
            f"{actual_name} already has address {existing}. Its lane is closed and waits for the desk "
            f"(`/seat lane on {actual_name}` at the desk approves it for the phone).",
            f"enable-agent: {actual_name} already enabled (lane closed)",
        )

    if elevate_check is not None:
        refusal = elevate_check()
        if refusal:
            return refusal, f"enable-agent: {actual_name} blocked (elevation)"

    adder = add_account_fn or jid_house.add_account
    try:
        mint = adder(cfg, actual_name.lower(), role="seat", seat=actual_name)
    except jid_house.JidError as e:
        # Never echo a raw Prosody command with a real password back into chat.
        msg = str(e).splitlines()[0]
        return f"[daemon] could not make address for {actual_name}: {msg}", f"enable-agent: {actual_name} failed"
    except Exception as e:  # noqa: BLE001
        return (
            f"[daemon] could not make address for {actual_name} ({type(e).__name__}).",
            f"enable-agent: {actual_name} error ({type(e).__name__})",
        )

    minted_jid = str(getattr(mint, "jid", "") or "").strip().lower()
    registered = bool(getattr(mint, "registered", False))
    password_stored = bool(getattr(mint, "password_stored", True))
    extra = ""
    if not registered:
        reg_cmd = jid_house.register_command(
            str(getattr(mint, "localpart", actual_name.lower())),
            str(getattr(mint, "domain", "")),
            "PASSWORD",
        )
        extra = (
            f" Register it once on your XMPP host (`{reg_cmd}`; PASSWORD: "
            f"`xlii jid show {getattr(mint, 'localpart', actual_name.lower())} --reveal` in a terminal at the desk)."
        )
    if not password_stored:
        # Asking again here only answers "already has address": the ledger row
        # stays until `xlii jid rm` takes it away (the desk's `/seat jid` says so).
        extra += (
            f" The vault did not take its password: at the desk, `xlii jid rm "
            f"{getattr(mint, 'localpart', actual_name.lower())}`, then ask again once the vault opens."
        )
    return (
        f"{actual_name} now has address {minted_jid}.{extra} "
        f"Its lane stays closed and waits for the desk (`/seat lane on {actual_name}` at the desk approves it for the phone).",
        f"enable-agent: minted {actual_name} (registered={registered}, lane=closed)",
    )


# --------------------------------------------------------------------------- #
#  answer assembly & async wire handler
# --------------------------------------------------------------------------- #

def _cap_answer(doc: dict[str, Any], *, max_bytes: int = widget_wire.ANSWER_MAX) -> dict[str, Any]:
    """Ensure the serialized wire answer never exceeds *max_bytes*."""
    if widget_wire.size_of(doc) <= max_bytes:
        return doc
    out = dict(doc)
    for list_key in ("nodes", "agents"):
        if isinstance(out.get(list_key), list):
            items = list(out[list_key])
            while items and widget_wire.size_of({**out, list_key: items}) > max_bytes:
                items.pop()
            if items:
                out[list_key] = items
            else:
                out.pop(list_key, None)
            if widget_wire.size_of(out) <= max_bytes:
                return out
    if widget_wire.size_of(out) > max_bytes:
        for key in ("weather", "voice", "agents", "nodes"):
            if key in out:
                out.pop(key, None)
                if widget_wire.size_of(out) <= max_bytes:
                    break
    return out


def build_answer(
    ask: dict[str, Any],
    *,
    house_map_fn: Optional[Callable[[], Any]] = None,
    probe: Optional[Callable[[str, float], Any]] = None,
    node_timeout: float = NODE_TIMEOUT_S,
    settings_fn: Optional[Callable[[], Any]] = None,
    state_fn: Optional[Callable[[], Any]] = None,
    dark_fn: Optional[Callable[[], bool]] = None,
    elevenlabs_cache_fn: Optional[Callable[[], Any]] = None,
    weather_fn: Optional[Callable[[], Any]] = None,
    roster_fn: Optional[Callable[[], Any]] = None,
    cfg_fn: Optional[Callable[[], Any]] = None,
    max_bytes: int = widget_wire.ANSWER_MAX,
) -> tuple[dict[str, Any], str]:
    """Build ``(answer_doc, audit_words)`` for one status ask. Pure code."""
    want = _requested_parts(ask)
    doc: dict[str, Any] = {"status": 1}
    notes: list[str] = []

    if "nodes" in want:
        nodes = read_nodes(house_map_fn=house_map_fn, probe=probe, timeout=node_timeout)
        if nodes is not None:
            doc["nodes"] = nodes
            notes.append(f"nodes={len(nodes)}")
    if "voice" in want:
        voice = read_voice(
            settings_fn=settings_fn,
            state_fn=state_fn,
            dark_fn=dark_fn,
            elevenlabs_cache_fn=elevenlabs_cache_fn,
        )
        if voice is not None:
            doc["voice"] = voice
            notes.append("voice=on_air" if voice["on_air"] else "voice=idle")
    if "weather" in want:
        weather = read_weather(ask, weather_fn=weather_fn)
        if weather is not None:
            doc["weather"] = weather
            notes.append("weather=yes")
    if "agents" in want:
        agents = read_agents(roster_fn=roster_fn, cfg_fn=cfg_fn)
        if agents is not None:
            doc["agents"] = agents
            notes.append(f"agents={len(agents)}")

    doc = _cap_answer(doc, max_bytes=max_bytes)
    words = " ".join(notes) if notes else "empty"
    return doc, words


async def handle(
    client: Any,
    sender: str,
    thread: str,
    ask: dict[str, Any],
    *,
    held: bool,
    audit: Callable[[str], None],
    send: Callable[..., Any],
    wait_s: float = WAIT_S,
    **hooks: Any,
) -> bool:
    """Answer one owner status ask on *thread* with ``<no-store/>``.

    Returns True when an answer was sent, False when dropped (stale, timeout,
    or error). Never invokes a model."""
    if held:
        audit("mojo-status: dropped stale ask")
        return False
    try:
        doc, words = await asyncio.wait_for(asyncio.to_thread(build_answer, ask, **hooks), wait_s)
    except asyncio.TimeoutError:
        audit("mojo-status: busy")
        return False
    except Exception as e:  # noqa: BLE001 — log type only, never ask content
        log.error("mojo-status: failed (%s)", type(e).__name__)
        audit("mojo-status: failed")
        return False
    audit(f"mojo-status: {words}")
    await send(client, sender, widget_wire.body_of(doc), dress=lambda stanza: widget_wire.dress(stanza, thread))
    return True


async def dispatch_incoming(
    client: Any,
    cfg: Any,
    sender: str,
    thread: str,
    body: str,
    *,
    delay_stamp: Optional[float],
    audit: Callable[[str], None],
    send: Callable[..., Any],
    now: Optional[float] = None,
    **hooks: Any,
) -> bool:
    """Handle an inbound decrypted message if it arrived on :data:`THREAD`.

    Returns ``True`` when the message was claimed by the status wire (answered
    or silently dropped — never handed to a model turn), ``False`` when the
    message is not on :data:`THREAD` and should proceed normally.
    """
    if not is_status_thread(thread):
        return False
    from xlii.daemon_gate import is_admin_jid

    if not is_admin_jid(cfg, sender):
        audit("mojo-status: rejected non-owner")
        return True
    ask = ask_of(body, thread=thread)
    if ask is None:
        audit("mojo-status: ignored malformed ask")
        return True
    t_now = time.time() if now is None else float(now)
    held = delay_stamp is not None and (t_now - delay_stamp) > STALE_AFTER_S
    await handle(client, sender, thread, ask, held=held, audit=audit, send=send, **hooks)
    return True
