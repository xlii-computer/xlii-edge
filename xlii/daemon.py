"""XMPP command daemon — Phase 2 of the xlii multi-machine fabric.

Listens for OMEMO-encrypted DMs from a JID whitelist and dispatches messages.
Under the default slash grammar (`[policy] grammar = "slash"`), bare text is a
chat/agent turn and commands wear the REPL's own sigil:
- Built-in `/kill` shuts the daemon down cleanly; `/webcode` mints a pairing
  code; `/remote-control` opens sitting (admin-gated via `[trust] owner_jids`;
  empty = the first allowlisted JID is the owner). `/kill`, `/webcode` and a
  phone `/remote-control` need `/admin <code>` (the TOTP elevation; refused
  while TOTP is not armed) unless Face already opened sitting.
  Both idle out after 5 minutes.
- Verb scripts in `~/.config/xlii/verbs/<name>.sh` run as `/name` (owner
  tier only); stdout becomes the OMEMO-encrypted reply
- Anything else falls back to `xlii ask <workspace> <prompt>`, which runs a
  one-shot xlii agent turn in the named (or most-recently-active) workspace
(`[policy] grammar = "bare"` restores the legacy first-word-verb routing.)

A workspace prefix `[alias] <message>` overrides the agent fallback target so
"[isaac2] grep me the auth module" runs the agent in that specific workspace.

Designed as a long-lived process. Tailscale-only substrate is assumed (Prosody
binds to the tailnet IP in `/etc/prosody/prosody.cfg.lua`). Every inbound
message is audit-logged in append-only JSONL.

This module mirrors the OMEMO setup in `xlii/xmpp_send.py` but
runs its own dedicated state file (`daemon-omemo-state.json`) — daemon and
sender JIDs are different identities and must not share OMEMO state.
"""
from __future__ import annotations

import asyncio
import contextvars
import io
import json
import logging
import os
import signal
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.atomicio import write_text_atomic
from xlii.daemon_avatar import publish_daemon_avatar, throne_avatar
from xlii.daemon_gate import (  # noqa: F401  (DEFAULT_* re-exported for cmds/daemon.py)
    DEFAULT_AUDIT_LOG,
    DEFAULT_CONFIG_PATH,
    DEFAULT_OMEMO_STATE,
    DEFAULT_VERBS_DIR,
    KEY_ENV,
    DaemonConfig,
    RateLimiter,
    WebcodeMintLimiter,
    append_revoke,
    approval_needs_elevation,
    audit_body,
    ask_command_line,
    chunk_reply,
    daemon_agent_persona,
    answer_to_pending,
    apply_meter,
    xmpp_styling,
    bare_answer,
    classify_dispatch,
    daemon_state_dir,
    deal_door_allows_decrypt,
    evaluate_daemon_launch,
    elevate_reply,
    elevation_refreshes,
    elevation_refusal,
    format_sessions_ls,
    house_lane,
    is_admin_jid,
    list_verbs,
    mint_webcode_to_spool,
    omemo_device_pinned,
    omemo_device_trusted,
    read_sessions_mirror,
    throne_lane,
)

# The public surface, including the re-export façade (the godzilla split kept
# `from xlii.daemon import <name>` working for external callers and string-based
# test patches). A name listed here is exported on purpose even when this
# module never reads it — CodeQL reads __all__; a lint-suppression comment it does not.
__all__ = [
    "AGENT_TIMEOUT_S",
    "append_revoke",
    "ask_command_line",
    "chunk_reply",
    "classify_dispatch",
    "CommandDaemon",
    "daemon_agent_persona",
    "daemon_state_dir",
    "DaemonConfig",
    "DEFAULT_AUDIT_LOG",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_OMEMO_STATE",
    "DEFAULT_VERBS_DIR",
    "evaluate_daemon_launch",
    "format_sessions_ls",
    "is_admin_jid",
    "JsonStorage",
    "KEY_ENV",
    "list_verbs",
    "MAX_REPLY_CHARS",
    "mint_webcode_to_spool",
    "omemo_device_trusted",
    "RateLimiter",
    "read_sessions_mirror",
    "run",
    "set_manual_trust",
    "VERB_TIMEOUT_S",
    "WebcodeMintLimiter",
    "XEP_0384Impl",
    "send_encrypted",
]
from xlii.omemo_payload import sealed_recipient_keys
from xlii.serve_spool import spool_path

# OMEMO / slixmpp deps come from the optional `[daemon]` extra
# (`pip install "xlii[daemon]"`). They are imported at module level, so this
# whole module only loads when the extra is installed — `xlii daemon`
# (xlii/cmds/daemon.py) imports it lazily and prints a friendly install hint on
# ImportError, exactly like `xlii mcp deep-contexts`.
from omemo.storage import Just, Maybe, Nothing, Storage
from omemo.types import JSONType
from slixmpp.clientxmpp import ClientXMPP
from slixmpp.jid import JID
from slixmpp.plugins import register_plugin
from slixmpp.stanza import Message
from slixmpp_omemo import TrustLevel, XEP_0384


# --------------------------------------------------------------------------- #
#  Defaults & limits
# --------------------------------------------------------------------------- #

MAX_REPLY_CHARS = 1500       # Conversations renders more, but huge replies are unwieldy
VERB_TIMEOUT_S = 30          # Per-verb hard timeout
AGENT_TIMEOUT_S = 300        # Agent-fallback hard timeout (5 min)


# this turn's hand-off spool, read where the turn's process is started (one
# message's dispatch is one task, so a turn never sees another's)
_HANDOFF_SPOOL: contextvars.ContextVar[str] = contextvars.ContextVar("xlii_handoff_spool", default="")
# The OMEMO device that wrote the message a turn answers. The address alone does
# not say which of the owner's devices asked, and a handed ask's answer has to be
# readable on that one (the owner, 2026-12-14, speak-easy #35).
_ASKING_DEVICE: contextvars.ContextVar[str] = contextvars.ContextVar("xlii_asking_device", default="")


def _with_handoff(env: dict, spool: str) -> dict:
    """The turn's env, told where to leave a seat's hand-off (xlii.phone_handoff)."""
    from xlii.phone_handoff import with_spool

    return with_spool(env, spool)

# Defaults until V3's [serve.public] accessors land (getattr-with-default).
_DEFAULT_CODE_TTL_S = 300
_DEFAULT_BASE_URL = ""


def _tailnet_identity_names(st) -> frozenset[str]:
    names: set[str] = set()
    for raw in (st.dns_name, st.node_name, st.ipv4):
        s = (raw or "").strip().rstrip(".").lower()
        if not s:
            continue
        names.add(s)
        if "." in s:
            names.add(s.split(".", 1)[0])
    return frozenset(names)


def _tailnet_glass_base_url() -> str:
    """Derive ``http://<magic-dns>:<live-face-port>`` for tailnet-glass webcode."""
    from xlii.face_instance import discover_live
    from xlii.tailnet import self_status

    st = self_status()
    rec = discover_live()
    if st is None or not st.up or rec is None or rec.port <= 0:
        return ""
    name = (st.dns_name or st.node_name or st.ipv4 or "").strip().rstrip(".")
    if not name:
        return ""
    return f"http://{name}:{rec.port}"


def _sync_base_url_port_with_live_face(base_url: str) -> str:
    """When ``base_url`` names this tailnet node, pin port to the live Face."""
    from urllib.parse import urlparse, urlunparse

    from xlii.face_instance import discover_live
    from xlii.tailnet import self_status

    url = (base_url or "").strip()
    if not url:
        return url
    st = self_status()
    rec = discover_live()
    if st is None or rec is None or rec.port <= 0:
        return url
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return url
    identities = _tailnet_identity_names(st)
    short = host.split(".", 1)[0]
    if host not in identities and short not in identities:
        return url
    if parsed.port == rec.port:
        return url
    hostpart = parsed.hostname or host
    return urlunparse((
        parsed.scheme,
        f"{hostpart}:{rec.port}",
        parsed.path,
        parsed.params,
        parsed.query,
        parsed.fragment,
    ))


# --------------------------------------------------------------------------- #
#  OMEMO storage (mirrors xmpp_send.py)
# --------------------------------------------------------------------------- #

class JsonStorage(Storage):
    def __init__(self, path: Path, *, holder: str = "daemon") -> None:
        from xlii.daemon_gate import OmemoStoreLock

        super().__init__()
        self._path = path
        self._store_lock = OmemoStoreLock(path, holder=holder)
        self._data: dict[str, JSONType] = {}
        if path.exists():
            try:
                self._data = json.loads(path.read_text("utf8"))
            except (json.JSONDecodeError, OSError, TypeError):
                # Corrupt or unreadable ledger — start with empty state
                pass

    def close(self) -> None:
        self._store_lock.release()

    async def _load(self, key: str) -> Maybe[JSONType]:
        if key in self._data:
            return Just(self._data[key])
        return Nothing()

    async def _store(self, key: str, value: JSONType) -> None:
        self._data[key] = value
        # Atomic + fsync: a crash mid-write must never corrupt the OMEMO ledger.
        write_text_atomic(self._path, json.dumps(self._data))

    async def _delete(self, key: str) -> None:
        self._data.pop(key, None)
        write_text_atomic(self._path, json.dumps(self._data))


class XEP_0384Impl(XEP_0384):
    default_config = {
        "json_file_path": None,
        "fallback_message": "This message is OMEMO encrypted.",
        # Blind-trust-before-verification. OFF by default (secure): an unknown
        # device is NOT trusted. Wired from DaemonConfig.blind_trust in run().
        "blind_trust": False,
        "lock_holder": "daemon",
    }

    def plugin_init(self) -> None:
        self._json_storage = JsonStorage(Path(self.json_file_path), holder=str(self.lock_holder or "daemon"))
        super().plugin_init()

    @property
    def storage(self) -> Storage:
        return self._json_storage

    @property
    def _btbv_enabled(self) -> bool:
        # Default-secure: only blind-trust when the operator explicitly opts in
        # via `[trust] blind_trust = true` (run() warns loudly when they do).
        return bool(self.blind_trust)

    async def _devices_blindly_trusted(self, blindly_trusted, identifier):
        for d in blindly_trusted:
            logging.info(f"BTBV trusted device: {d.bare_jid}/{d.device_id}")

    async def _prompt_manual_trust(self, manually_trusted, identifier):
        # BTBV routes a device here (rather than blindly trusting it) once the
        # JID already has a trusted device. For note-to-self (me@ -> me@) that
        # anchor is the sender's OWN device, so this fires on the very first
        # message to a second device of the same account. We must not block on
        # stdin in a long-running daemon, so the decision is config-driven:
        # when the operator opted into blind_trust, honor it here too (trusting
        # new devices is exactly what blind_trust means) — distrusting would
        # silently defeat it.
        #
        # The secure default (blind_trust off) leaves the new device out of this
        # one encryption, and that is ALL it decides: python-omemo needs a
        # verdict before it encrypts, so the device is set DISTRUSTED and
        # remembered, and send_encrypted puts it back to UNDECIDED as soon as the
        # reply is sealed (release_held_back). A stored DISTRUSTED would make
        # every later message from that device fail decryption, so a phone that
        # texted before pairing could never send its pairing code (2026-11-08,
        # twice: Cheogram, then xlii-mojo).
        level = TrustLevel.TRUSTED if self.blind_trust else TrustLevel.DISTRUSTED
        sm = await self.get_session_manager()
        held = self.__dict__.setdefault("_held_back", set())
        for d in manually_trusted:
            await sm.set_trust(d.bare_jid, d.identity_key, level.value)
            if not self.blind_trust:
                held.add((d.bare_jid, bytes(d.identity_key)))

    async def release_held_back(self) -> None:
        """Return the devices left out of the last encryption to UNDECIDED —
        unless their trust changed meanwhile (an owner pin or an explicit
        `xlii daemon trust --distrust` is never undone here)."""
        held = self.__dict__.get("_held_back")
        if not held:
            return
        self._held_back = set()
        sm = await self.get_session_manager()
        for bare_jid, identity_key in held:
            try:
                devices = await sm.get_device_information(bare_jid)
            except Exception:
                logging.exception("held-back release: device lookup failed for %s", bare_jid)
                continue
            for d in devices:
                if bytes(d.identity_key) == identity_key and \
                        d.trust_level_name == TrustLevel.DISTRUSTED.value:
                    await sm.set_trust(bare_jid, identity_key, TrustLevel.UNDECIDED.value)


register_plugin(XEP_0384Impl)


# --------------------------------------------------------------------------- #
#  webcode helpers — config lookup (V3 accessors when present)
# --------------------------------------------------------------------------- #

def _serve_public_settings() -> tuple[str, int]:
    """``(base_url, code_ttl_s)`` from GlobalConfig when V3 accessors exist.

    When ``serve.public.base_url`` is unset, derive tailnet glass from the live
    Face port (Tauri handshake uses ephemeral binds). When it is set to this
    node's MagicDNS but a stale port (e.g. 8042), sync to the live Face port.
    """
    try:
        from xlii.config import GlobalConfig
        g = GlobalConfig.load()
        base = getattr(g, "serve_public_base_url", None) or _DEFAULT_BASE_URL
        base = str(base).strip() if base else ""
        if not base:
            base = _tailnet_glass_base_url()
        else:
            base = _sync_base_url_port_with_live_face(base)
        ttl = int(getattr(g, "serve_public_code_ttl_s", _DEFAULT_CODE_TTL_S) or _DEFAULT_CODE_TTL_S)
        if ttl <= 0:
            ttl = _DEFAULT_CODE_TTL_S
        return (base, ttl)
    except Exception:
        base = _tailnet_glass_base_url() or _DEFAULT_BASE_URL
        return (base, _DEFAULT_CODE_TTL_S)


# --------------------------------------------------------------------------- #
#  The daemon
# --------------------------------------------------------------------------- #


def _task_idle(task: Any) -> bool:
    """True when there is no such background task, or it has finished."""
    return task is None or bool(getattr(task, "done", lambda: True)())


async def send_encrypted(client: Any, to_jid: str, body: str, *,
                         dress: Optional[Callable[[Any], None]] = None,
                         must_reach: str = "") -> bool:
    """An OMEMO reply from *client* — the house's own session or a seat's
    (proposals/seat-jids.md S2). Never plaintext: a reply that will not
    encrypt is dropped and logged. *dress* is handed the encrypted stanza
    just before it is sent (the OMEMO plugin keeps only the ciphertext and a
    store hint): the maps seat puts its widget's thread back there. True when
    the reply was sent, False when it was dropped: a caller that has another
    place to say it (a handed ask's answer, xlii.phone_handoff) needs to know.
    *must_reach* is the one OMEMO device the reply has to be readable on (the
    device that asked, for a handed ask): a reply not sealed for it is dropped."""
    xep_0384: XEP_0384 = client["xep_0384"]
    recipient = JID(to_jid)
    try:
        await xep_0384.refresh_device_lists({recipient}, force_download=True)
    except Exception:
        # OMEMO device list refresh is best-effort
        logging.exception("device list refresh failed")

    msg = client.make_message(mto=recipient, mtype="chat")
    msg["body"] = body
    msg.set_to(recipient)
    msg.set_from(client.boundjid)
    try:
        # slixmpp-omemo >= 2: ONE ready-to-send stanza (or None), plus a
        # non-critical error set — not the old per-namespace dict.
        encrypted, errors = await xep_0384.encrypt_message(msg, {recipient})
    except Exception:
        # Encryption failure — drop reply rather than send plaintext
        logging.exception("encrypt_message failed; reply dropped")
        return False
    finally:
        # A device left out of this reply was left out of THIS reply only.
        release = getattr(xep_0384, "release_held_back", None)
        if release is not None:
            try:
                await release()
            except Exception:
                logging.exception("held-back trust release failed")
    if errors:
        logging.warning("OMEMO encryption warnings: %s", errors)
    if encrypted is None:
        logging.error("OMEMO produced no sendable payload; reply dropped")
        return False
    try:
        rids = sealed_recipient_keys(encrypted)
    except Exception:
        logging.exception("OMEMO payload introspection failed; reply dropped")
        return False
    if not rids:
        logging.error(
            "OMEMO sealed no recipient keys; undecryptable reply dropped")
        return False
    if not await _sealed_for(xep_0384, recipient, rids):
        # sealed only for another device (the sender's own, or a second one the
        # session trusts), none of the asking address's: it cannot read it there
        # (the owner, 2026-12-14, speak-easy #35: counts as not sent)
        logging.error("OMEMO sealed for none of the recipient's devices; reply dropped")
        return False
    if must_reach and str(must_reach) not in {str(rid) for rid, _kind in rids}:
        # sealed for the address, and not for the device that asked: only for a
        # second device of the owner's that this session trusts, or for an install
        # that is gone. The phone that asked cannot read it (the owner, 2026-12-14,
        # speak-easy #35: counts as not sent)
        logging.error("OMEMO did not seal for the device that asked; reply dropped")
        return False
    if dress is not None:
        dress(encrypted)
    encrypted.send()
    return True


async def _sealed_for(xep_0384: Any, recipient: Any, rids: list) -> bool:
    """Whether the stanza is sealed for one of *recipient*'s own devices.
    True when the device list cannot be read: only a known miss drops a reply."""
    try:
        sm = await xep_0384.get_session_manager()
        theirs = {str(d.device_id) for d in await sm.get_device_information(str(getattr(recipient, "bare", recipient)))}
    except Exception:  # noqa: BLE001 — no list to hold the reply against
        return True
    if not theirs:
        return True
    return any(str(rid) in theirs for rid, _kind in rids)


class _DaemonProbe:
    """The live state :func:`xlii.daemon_commands.run_command` reads: the house
    meter and whether a remote sitting is open. Read fresh on every press."""

    def dark(self) -> bool:
        from xlii.roster import is_dark

        return bool(is_dark())

    def sitting_open(self) -> bool:
        try:
            from xlii.occupancy_store import load_live

            return bool(load_live(now=time.time()).remote_lab.open)
        except Exception:
            return False  # no occupancy record readable: report closed, never fail the press


class CommandDaemon(ClientXMPP):
    def __init__(self, cfg: DaemonConfig, password: str):
        super().__init__(cfg.jid, password)
        self.cfg = cfg
        self.rate_limiter = RateLimiter(
            cfg.max_per_minute, cfg.lockout_threshold, cfg.lockout_duration_s
        )
        self.webcode_mint_limiter = WebcodeMintLimiter()
        self.shutdown_requested = False
        # The house orders this daemon has out (mojo-everywhere H0b): a node's
        # daemon address -> the future its answer resolves.
        self._node_orders: dict[str, "asyncio.Future[str]"] = {}
        # Fabric elevation (phone /admin <code>): the TOTP secret is env-only (never a
        # file — same posture as the daemon password / management key). Absent →
        # the gate is disabled and destructive verbs keep their admin-tier gate,
        # so nothing regresses until an owner provisions a secret.
        import os as _os
        from xlii.daemon_gate import ElevationGate
        self.elevation = ElevationGate(
            _os.environ.get(getattr(cfg, "totp_secret_env", "XLII_DAEMON_TOTP_SECRET"), "")
        )
        self.add_event_handler("session_start", self._on_session_start)
        self.add_event_handler("message", self._on_message)
        self.add_event_handler("presence_subscribe", self._on_presence_subscribe)
        # Face remote-control: run the live desk instead of `xlii ask`.
        self.turn_handler = None  # Optional[Callable[..., str]]
        self.presence_priority = 0
        # Face sidecar only: discard offline/delayed stanzas (never a backlog).
        self.live_only = False
        self._live_since = 0.0
        self.config_path: Optional[Path] = None

    async def _on_session_start(self, _event: Any) -> None:
        logging.info("xmpp online: %s", getattr(self, "boundjid", self.cfg.jid))
        # an ask Mojo handed on before the daemon stopped is answered, never dropped (K9)
        if not getattr(self, "_handoff_leftovers_done", False):
            self._handoff_leftovers_done = True
            self._keep_task(self._answer_handoff_leftovers())
        # Roster first, then the 42-brain photo (XEP-0153 / XEP-0084), then
        # presence so the PHOTO hash rides the same available stanza as the
        # node_name status. A failed IQ must not keep the daemon offline.
        await self.get_roster()
        await self._publish_avatar()
        # Surface this body's fabric name in presence so the phone's roster
        # shows WHICH node it's talking to (throne, node1, …); "" = no status.
        pri = int(getattr(self, "presence_priority", 0) or 0)
        self.send_presence(
            pstatus=self.cfg.node_name or None,
            ppriority=pri,
        )
        # Directed available so the phone roster can show this contact online
        # even before a bidirectional subscribe finishes.
        for jid in self.cfg.allowed_jids:
            if jid and jid != self._bare_jid(self.cfg.jid):
                self.send_presence(
                    pto=jid,
                    pstatus=self.cfg.node_name or None,
                    ppriority=pri,
                )
        self._live_since = time.time()
        self._register_adhoc()
        logging.info(
            f"daemon online as {self.cfg.jid}; "
            f"whitelist={self.cfg.allowed_jids or '(empty — all messages will be rejected)'}"
        )
        # Allowlisted phones must be able to fetch OMEMO PEP. Auto-complete
        # presence so a brand-new Face JID isn't stuck on "error fetching omemo".
        for jid in self.cfg.allowed_jids:
            if jid and jid != self._bare_jid(self.cfg.jid):
                self.send(self.make_presence(pto=jid, ptype="subscribed"))
                self.send(self.make_presence(pto=jid, ptype="subscribe"))
        try:
            from xlii.panic_mail import check_on_wake

            r = check_on_wake()
            if r.status in ("kill", "destroy_run"):
                logging.warning("panic mail on wake: %s", r.status)
                self.shutdown_requested = True
        except Exception as e:
            logging.warning("panic wake failed: %s: %s", type(e).__name__, e)
        try:
            from xlii.config import GlobalConfig
            from xlii.farm_xmpp import attach_farm, join_deal_rooms

            gcfg = GlobalConfig.load()
            await attach_farm(self, gcfg)
            await join_deal_rooms(
                self, gcfg, self.cfg.state_file, blind_trust=bool(self.cfg.blind_trust),
            )
        except Exception as e:
            logging.warning("farm MUC join skipped: %s: %s", type(e).__name__, e)
        try:
            from xlii.persona import DEFAULT_PERSONA_ID, ensure_default_persona

            ensure_default_persona(DEFAULT_PERSONA_ID)
        except Exception as e:
            logging.warning("mojo seed skipped: %s: %s", type(e).__name__, e)
        if _task_idle(getattr(self, "_sitting_task", None)):
            self._sitting_task = asyncio.create_task(self._watch_sitting())
        # The watch engine's daemon runner (proposals/watch-engine.md E0). A
        # strong ref (asyncio holds tasks weakly), and one loop per daemon:
        # session_start fires again after a reconnect.
        if _task_idle(getattr(self, "_watch_task", None)):
            self._watch_task = asyncio.create_task(self._watch_engine_loop())
        # The durable-jobs runner (proposals/durable-jobs.md J2): its own loop,
        # so a long job never holds up the watch tick.
        if _task_idle(getattr(self, "_jobs_task", None)):
            self._jobs_task = asyncio.create_task(self._jobs_loop())
        # The brain test's daily pass (mojo-knows-its-house K4): can this
        # node's brain answer, kept where the throne's probe reads it.
        if _task_idle(getattr(self, "_brain_task", None)):
            self._brain_task = asyncio.create_task(self._brain_test_loop())
        # "here" kept on disk (speak-easy #83): dropped as its time runs out,
        # read or not
        if _task_idle(getattr(self, "_here_task", None)):
            self._here_task = asyncio.create_task(self._here_loop())
        # The faux-phone's local door (proposals/faux-phone.md F1): a same-user
        # unix socket, opened once per process and only when the node names
        # the logins it answers to; a reconnect does not open a second one.
        if getattr(self, "_faux_phone_server", None) is None:
            if self.cfg.faux_phone_logins:
                try:
                    from xlii.faux_phone_door import serve_door

                    self._faux_phone_server = await serve_door(self)
                except Exception as e:  # noqa: BLE001 — the phone's door never waits on the page's
                    logging.warning("faux-phone door not opened: %s: %s", type(e).__name__, e)
            else:
                logging.info("faux-phone door shut: [faux_phone] logins is empty")
        # The house door (proposals/mojo-everywhere.md H0b): the desk's /dark
        # asks this daemon to order the roster nodes. Opened once, and only on
        # a machine that rosters nodes with a daemon address.
        if getattr(self, "_house_door_server", None) is None and self._node_addresses():
            try:
                from xlii.house_door import serve_door as serve_house_door

                self._house_door_server = await serve_house_door(self)
            except Exception as e:  # noqa: BLE001 — the phone's /dark still orders the nodes
                logging.warning("house door not opened: %s: %s", type(e).__name__, e)

    def _on_presence_subscribe(self, presence: Any) -> None:
        sender = JID(presence["from"]).bare
        if sender not in (self.cfg.allowed_jids or []):
            return
        self.send(self.make_presence(pto=sender, ptype="subscribed"))
        self.send(self.make_presence(pto=sender, ptype="subscribe"))

    async def _publish_avatar(self) -> None:
        """The throne's photo: the house's own look when it set one (speak-easy
        #79, ``/seat look throne icon <file>``), the packaged mark otherwise.
        Read at each session start, so a new look shows from the next start."""
        try:
            mine = throne_avatar()
            status = await publish_daemon_avatar(self, avatar=mine)
            logging.info("xmpp avatar: %s (%s)", status, "house look" if mine is not None else "stock mark")
        except Exception as e:  # never let a photo IQ crash session start
            logging.warning(
                "xmpp avatar publish failed: %s: %s", type(e).__name__, e
            )

    async def _maybe_blind_trust(self, sender: str, device_info: Any) -> bool:
        """Promote an UNDECIDED sender device to TRUSTED when ``blind_trust`` is
        on (BTBV, first contact). Caller has already whitelist-checked ``sender``.
        Returns False (reject) when blind_trust is off or the promotion errors."""
        if not self.cfg.blind_trust:
            return False
        if not is_admin_jid(self.cfg, sender):
            # A guest (or an agent) never rides blind trust: it needs an explicit
            # pin — `xlii pair` or `xlii daemon trust` (co-admin slice 0).
            logging.info(f"blind-trust: refused for non-owner {sender}")
            return False
        try:
            sm = await self["xep_0384"].get_session_manager()
            await sm.set_trust(device_info.bare_jid, device_info.identity_key, TrustLevel.TRUSTED.value)
        except Exception as e:  # never let a trust write crash the message loop
            logging.warning(f"blind-trust promotion failed for {sender}: {type(e).__name__}: {e}")
            return False
        logging.info(f"blind-trust: promoted {sender}/{getattr(device_info, 'device_id', '?')} "
                     "→ TRUSTED (BTBV, first contact)")
        return True

    async def _try_pair_grant(
        self,
        sender: str,
        body: str,
        device_info: Any,
        *,
        allowlisted: bool,
    ) -> bool:
        """Bound-TOFU grant. Returns True when this stanza was consumed as a
        pairing attempt (grant *or* deny) so the caller must not dispatch the
        code as a verb. Returns False when there is no live window / the body
        is not pairing-shaped — fall through to the normal receive path."""
        from xlii.pairing_gate import PairingStore, REASON_NO_WINDOW
        from xlii.serve_gate import is_valid_format

        if not is_valid_format(body or ""):
            return False
        store = PairingStore()
        if store.get("daemon") is None:
            return False
        if device_info is None:
            # Window is open and this looks like the code, but there is no
            # identity to pin. Leave the window live; ask for an OMEMO send.
            self._audit(sender, None, "pair-need-omemo")
            return False
        device_id = str(getattr(device_info, "device_id", "") or "")
        decision = store.evaluate(
            rail="daemon",
            sender_jid=sender,
            body=body or "",
            device_id=device_id,
            allowlisted=allowlisted,
        )
        if decision.reason == REASON_NO_WINDOW:
            return False
        self._audit(sender, None, decision.reason)
        if not decision.granted:
            # Swallow pairing-shaped bodies while a window is open so a
            # Crockford-8 code never runs as a verb (trusted or not).
            if allowlisted:
                await self._encrypted_reply(
                    sender,
                    f"[daemon] pairing failed ({decision.reason}).",
                )
            return True
        try:
            sm = await self["xep_0384"].get_session_manager()
            await sm.set_trust(
                getattr(device_info, "bare_jid", sender),
                device_info.identity_key,
                TrustLevel.TRUSTED.value,
            )
        except Exception as e:
            logging.warning("pair-grant trust write failed: %s: %s", type(e).__name__, e)
            self._audit(sender, None, "pair-grant-failed")
            store.unconsume("daemon")
            return True
        if decision.enroll_jid:
            if decision.enroll_jid not in self.cfg.allowed_jids:
                self.cfg.allowed_jids.append(decision.enroll_jid)
            path = getattr(self, "config_path", None)
            if path is not None:
                from xlii.daemon_toml import whitelist_add_jid

                whitelist_add_jid(path, decision.enroll_jid)
        logging.info(
            "pair-grant: pinned %s/%s → TRUSTED (window closed)", sender, device_id,
        )
        await self._encrypted_reply(
            sender,
            f"[daemon] paired. device {device_id} pinned TRUSTED.",
        )
        return True

    def _pair_invited(self, sender: str) -> bool:
        """True when a live ``--invite`` window names ``sender``.

        Cheap, pre-decrypt gate: only an allowlisted sender or the invited JID
        is worth an OMEMO decrypt (decrypt has device/trust-store side effects
        and is unbounded work), so every other JID is dropped before any crypto
        exactly as it was before pairing existed.
        """
        from xlii.pairing_gate import PairingStore

        store = PairingStore()
        window = store.get("daemon")
        now = time.time()
        if window is None or not window.live(now):
            return False
        if (window.invite_jid or "").strip() != sender:
            return False
        return store.locked_until(sender) <= now

    async def _on_message(self, stanza: Message) -> None:
        if stanza["type"] not in ("chat", "normal"):
            return
        sender = JID(stanza["from"]).bare

        xep_0384: XEP_0384 = self["xep_0384"]
        ns = xep_0384.is_encrypted(stanza)
        try:
            plain_body = (stanza["body"] or "").strip()
        except Exception:
            plain_body = ""
        allowlisted = sender in (self.cfg.allowed_jids or [])
        # The house's own machines (mojo-everywhere H0b): on a node, the
        # throne's address ([house] throne); on a throne, a roster node's
        # daemon address. They are let in to be decrypted and are never
        # dispatched or answered with a refusal — two daemons must not talk
        # each other into a loop.
        lane = house_lane(self.cfg, sender, self._node_addresses())
        node_sender, throne_sender = lane == "node", lane == "throne"
        house_sender = bool(lane)
        let_in = allowlisted or house_sender
        # Deal door (#51, proposals/farm-room-privacy.md §5 item 3, §7):
        # opens ONLY to a pinned house in an open deal (never under blind_trust).
        deal_sender = (not let_in) and self._deal_door_open(sender)
        # Who may reach the decrypt / pairing path at all.
        pairable = let_in or deal_sender or self._pair_invited(sender)

        from xlii import dj_remote

        if not ns:
            if dj_remote.has_webxdc_mark(stanza):
                self._audit(sender, None, "rejected: webxdc update")
                return
            if not deal_sender and pairable and await self._try_pair_grant(
                sender, plain_body, None, allowlisted=allowlisted,
            ):
                return
            self._audit(sender, None, "rejected: unencrypted")
            if not house_sender and not deal_sender:  # never a refusal to another daemon: it would answer it
                self._send_plain(sender, "[daemon] OMEMO required; message rejected.")
            return

        if not pairable:
            self._audit(sender, None, "rejected: not in whitelist")
            return  # silent — an unknown JID never gets a decrypt

        if dj_remote.has_webxdc_mark(stanza):
            self._audit(sender, None, "rejected: webxdc update")
            return

        if not let_in:
            # Invited or deal peer: bound the decrypt work before opening.
            ok, reason = self.rate_limiter.check(sender)
            if not ok:
                self._audit(sender, None, f"rate-limited: {reason}")
                return

        try:
            inner, device_info = await xep_0384.decrypt_message(stanza)
            body = (inner["body"] or "").strip()
        except Exception as e:
            logging.exception("decrypt failed")
            if deal_sender:
                self._audit(sender, None, f"deal door: decrypt error: {type(e).__name__}: {e}")
                return
            if await self._try_pair_grant(
                sender, plain_body, None, allowlisted=allowlisted,
            ):
                return
            if not let_in:
                self._audit(sender, None, "rejected: not in whitelist")
                return
            self._audit(sender, None, f"decrypt error: {type(e).__name__}: {e}")
            if not house_sender:
                await self._encrypted_reply(sender, f"[daemon] decryption failed: {type(e).__name__}")
            return

        if dj_remote.has_webxdc_mark(inner):
            self._audit(sender, None, "rejected: webxdc update")
            return

        if deal_sender:
            # Narrow deal door (#51 §7): pinned TRUSTED device only (never
            # BLINDLY_TRUSTED or _maybe_blind_trust), direct deal result only,
            # never pairing, Mojo, verbs, or replies.
            if not omemo_device_pinned(device_info):
                device_id = getattr(device_info, "device_id", "?")
                trust = getattr(device_info, "trust_level_name", "unknown")
                self._audit(sender, None, f"deal door: rejected unpinned device {device_id} ({trust})")
                return
            self._deal_lane(sender, body)
            return

        if await self._try_pair_grant(
            sender, body, device_info, allowlisted=allowlisted,
        ):
            return

        if not let_in:
            self._audit(sender, None, "rejected: not in whitelist")
            return  # silent — don't ack to non-whitelisted JIDs

        ok, reason = self.rate_limiter.check(sender)
        if not ok:
            self._audit(sender, None, f"rate-limited: {reason}")
            if not house_sender:
                await self._encrypted_reply(sender, f"[daemon] {reason}")
            return

        if not omemo_device_trusted(device_info):
            device_id = getattr(device_info, "device_id", "?")
            # BTBV at the INCOMING gate. python-omemo's blind-trust callbacks
            # only resolve trust on the ENCRYPT path, but the daemon rejects
            # here (decrypt) before it ever replies — so a receive-first
            # device from an allowlisted JID would stay UNDECIDED forever and
            # blind_trust would never fire. With blind_trust on, promote it on
            # first contact (the sender was already whitelist-checked above);
            # the secure default still rejects and requires `xlii pair` /
            # `xlii daemon trust`.
            if not await self._maybe_blind_trust(sender, device_info):
                trust = getattr(device_info, "trust_level_name", "unknown")
                self._audit(sender, None, f"rejected: untrusted device {device_id} ({trust})")
                if house_sender:
                    return  # the other daemon reads "did not answer"; pin it: xlii daemon trust
                await self._encrypted_reply(
                    sender,
                    "[daemon] device not trusted. Pair with `xlii pair`, or pin: "
                    f"xlii daemon trust {sender} <omemo-fingerprint>",
                )
                return
            self._audit(sender, None, f"blind-trusted device {device_id} (first contact)")

        if node_sender:
            self._node_answered(sender, body)
            return
        if throne_sender:
            await self._throne_lane(sender, body)
            return

        from xlii import mojo_status

        thread = dj_remote.thread_of(stanza) or dj_remote.thread_of(inner)
        if mojo_status.is_status_thread(thread):
            # Home-screen status wire (speak-easy #78): owner's paired phone
            # only, pure code, never a model turn or chat message.
            from xlii.face_remote import stanza_delay_stamp

            delay = stanza_delay_stamp(stanza) or stanza_delay_stamp(inner)
            await mojo_status.dispatch_incoming(
                self,
                self.cfg,
                sender,
                thread,
                body,
                delay_stamp=delay,
                audit=lambda words: self._audit(sender, None, words),
                send=send_encrypted,
            )
            return

        from xlii import media_in

        # Media-in (#3): a photo/file arrives as an aesgcm:// URL in an XEP-0066
        # OOB <url> element — usually with an EMPTY body — not the text. Collect
        # those (from the decrypted stanza, else the raw one) so an image message
        # isn't silently dropped by the empty-body gate below.
        oob = media_in.oob_urls(inner) or media_in.oob_urls(stanza)
        media_body = "\n".join(t for t in (body, *oob) if t).strip()

        if getattr(self, "live_only", False):
            from xlii.face_remote import drop_reason_live_only, stanza_delay_stamp

            delay = stanza_delay_stamp(stanza) or stanza_delay_stamp(inner)
            reason = drop_reason_live_only(
                delay_stamp=delay,
                live_since=float(getattr(self, "_live_since", 0) or 0),
                now=time.time(),
            )
            if reason:
                self._audit(sender, media_in.redact_for_audit(body) or "(empty)",
                            f"dropped: {reason} (live-only)")
                note = (
                    "[face] discarded (was not live). "
                    "send again with sitting open."
                    if reason == "offline-delay"
                    else "[face] discarded (throne just came online). send again."
                )
                await self._encrypted_reply(sender, note)
                return

        if not media_body:
            # No text AND no recognizable attachment. Log the stanza SHAPE (tag
            # names only — never content) so an unsupported attachment form
            # (e.g. XEP-0447 stateless file sharing) shows up in the journal
            # instead of vanishing without a trace.
            try:
                tags = sorted(
                    {el.tag for el in inner.xml.iter()}
                    | {el.tag for el in stanza.xml.iter()}
                )
                logging.info("empty-body message from %s dropped; elements: %s",
                             sender, ", ".join(tags))
            except Exception as e:
                logging.debug("stanza-shape logging failed: %s", e)
            return

        self._audit(sender, audit_body(media_in.redact_for_audit(body)) or "(media)", "received")

        # Fetch + decrypt any shared-file URL (aesgcm:// or plain media https://)
        # to a temp file and hand it to the turn so Mojo SEES it. No media URL ⇒
        # body unchanged, no fetch.
        media_paths: list[str] = []
        temp_paths: list[str] = []
        try:
            body, media_paths = await asyncio.to_thread(self._materialize_media, media_body)
            temp_paths = list(media_paths)
        except Exception as e:
            logging.warning("media-in failed: %s", e)
        if media_paths:
            # muc-wire-hygiene H4: structure checks on every inbound file; a
            # guest's file at the quarantine threshold never reaches the turn
            # (it stays in temp and is cleaned below with the rest).
            media_paths = await self._screen_attachments(sender, media_paths)

        # The media inbox (tauri-face V5): persist inbound files to the
        # persona's durable media store BEFORE the turn — never unlink an
        # ear's input. The turn attaches the PERSISTED paths; the finally
        # below cleans only the temp copies (already moved on success). On a
        # persist failure the turn still runs off the temp files, exactly the
        # old lifecycle.
        if media_paths:
            try:
                media_paths = await asyncio.to_thread(
                    self._persist_media, media_paths, body, sender, media_body
                )
            except Exception as e:
                logging.warning("media persist failed (serving from temp): %s", e)

        # X2 chat states: `composing` while the dispatch runs, `active` with
        # the reply — turns dead air into "it's working" on Conversations/Monal.
        self._send_chat_state(sender, "composing")
        progress_task: Optional[asyncio.Task] = None
        if self.cfg.progress_after_s > 0:
            progress_task = asyncio.create_task(self._progress_ping(sender))
        # which of the address's devices wrote: what the turn hands on is answered to that one
        asking = _ASKING_DEVICE.set(str(getattr(device_info, "device_id", "") or ""))
        try:
            reply = await self._dispatch(sender, body, attachments=media_paths or None)
        except Exception as e:
            logging.exception("dispatch error")
            reply = f"[daemon] error: {type(e).__name__}: {e}"
            self._audit(sender, body, f"dispatch error: {e}")
        finally:
            _ASKING_DEVICE.reset(asking)
            if progress_task is not None:
                progress_task.cancel()
            self._send_chat_state(sender, "active")
            # Temp copies only: on a successful persist the files were MOVED
            # (unlink is a no-op miss); on a failed persist this is the old
            # cleanup unchanged. The persisted store is never touched here.
            for p in temp_paths:
                try:
                    os.unlink(p)
                except OSError as e:
                    logging.debug("best-effort temp file cleanup failed for %s: %s", p, e)
            for d in {os.path.dirname(p) for p in temp_paths}:
                try:
                    os.rmdir(d)
                except OSError as e:
                    logging.debug("best-effort temp dir cleanup failed for %s: %s", d, e)

        if reply:
            # Chunk, don't truncate (X2): long replies arrive as ordered
            # ` (i/n)`-suffixed messages instead of being silently cut.
            # Markdown → XMPP message styling (daemon_gate.xmpp_styling): a phone
            # renders *bold* and ```blocks```, not ** and | tables.
            for chunk in chunk_reply(xmpp_styling(reply), MAX_REPLY_CHARS):
                await self._encrypted_reply(sender, chunk)

        if self.shutdown_requested:
            await asyncio.sleep(2)  # let final reply flush
            self.disconnect()

    async def _dispatch(self, sender: str, body: str,
                        attachments: "Optional[list[str]]" = None) -> str:
        # Elevation lockout (fabric): 3 bad /admin codes in a minute locked the
        # daemon — refuse EVERYTHING (even chat) until an SSH/console restart.
        # The lock is in-memory, so the restart is the recovery.
        if self.elevation.is_locked():
            self._audit(sender, body, "rejected: daemon locked (elevation lockout)")
            return "[daemon] locked — restart required"

        now = time.time()

        # A bare yes / no from the owner answers the one open approval
        # (daemon_gate.answer_to_pending): it becomes that ask's /approve or
        # /deny and takes the same path below. Anyone else's "yes" is chat.
        if is_admin_jid(self.cfg, sender) and bare_answer(body):
            from xlii.fabric_approvals import open_ids

            body, ask_reply = answer_to_pending(body, open_ids(), grammar=self.cfg.grammar)
            if ask_reply:
                self._audit(sender, audit_body(body), "bare answer: several approvals open")
                return ask_reply

        # The routing *decision* (kill / webcode / remote-control / verb / agent /
        # unknown / elevate) is pure and lives in daemon_gate.classify_dispatch
        # (unit-tested without the [daemon] extra). This method only performs
        # the side effect.
        decision = classify_dispatch(
            body,
            verbs_dir=self.cfg.verbs_dir,
            fallback_enabled=self.cfg.fallback_enabled,
            fallback_workspace=self.cfg.fallback_workspace,
            sender=sender,
            grammar=self.cfg.grammar,
            is_admin=is_admin_jid(self.cfg, sender),
        )
        self._audit(sender, audit_body(body), decision.audit)

        # Any inbound refreshes the sender's idle window — except the bare
        # `/admin` status, which reports the time left and so must not reset it
        # (daemon_gate.elevation_refreshes, pinned without the [daemon] extra).
        if self.elevation.configured and elevation_refreshes(decision):
            self.elevation.touch(sender, now=now)

        if decision.kind == "elevate":
            return self._run_elevate(sender, decision, now=now)
        if decision.kind == "meter":
            return await self._run_meter(sender, decision)
        if decision.kind == "kill":
            refusal = self._elevated_or_refuse(sender, "kill")
            if refusal:
                return refusal
            from xlii.daemon_kill import disable_systemd_restart

            note = disable_systemd_restart()
            self._audit(sender, body, f"kill systemd: {note}")
            self.shutdown_requested = True
            return decision.reply
        if decision.kind == "webcode":
            # Minting a webcode grants a shell on the terminal — a high-risk act,
            # so the MFA unlocks the magic link (both /webcode and /kill gated).
            refusal = self._elevated_or_refuse(sender, "webcode")
            if refusal:
                return refusal
            return self._run_webcode(sender, decision)
        if decision.kind == "remote_lab":
            return self._run_remote_lab(sender, decision)
        if decision.kind == "approval":
            return await self._run_approval(sender, decision)
        if decision.kind == "verb":
            return await self._run_verb(decision.verb_path, decision.verb_args)
        if decision.kind == "node":
            return self._whoami_reply()
        if decision.kind == "braintest":
            return await asyncio.to_thread(self._brain_test_reply)
        if decision.kind == "enable_agent":
            from xlii import mojo_status

            reply, outcome = await asyncio.to_thread(
                mojo_status.enable_agent_address,
                decision.enable_seat,
                elevate_check=lambda: self._elevated_or_refuse(sender, "enable-agent"),
            )
            self._audit(sender, None, outcome)
            return reply
        if decision.kind == "command":
            from xlii.daemon_commands import help_text, status_text

            return status_text(_DaemonProbe()) if decision.command == "status" else help_text()
        if decision.kind == "unknown":
            return decision.reply
        if decision.kind == "agent":
            from xlii.glass import rider_agent_allowed

            # An open /remote-control sitting is the owner's desk: a guest talks
            # to Mojo and never rides it, keeps it open or takes the mouth.
            rider = (self._bare_jid(sender) != self._bare_jid(self.cfg.jid)
                     and is_admin_jid(self.cfg, sender))
            persona = daemon_agent_persona(self.cfg)
            allowed, kind = rider_agent_allowed(
                rider=rider, persona=persona, node=self.cfg.node_name,
            )
            if not allowed:
                self._audit(sender, body, "rejected: $ sitting closed")
                return (
                    "[daemon] $ sitting closed — desk /remote-control open "
                    "(mojo still works when a persona is bound)"
                )
            # Face remote-control: sitting means THIS window, not a lab oneshot.
            if callable(getattr(self, "turn_handler", None)):
                force_lab = False
            else:
                force_lab = kind == "dollar"
        else:
            force_lab = False
        if not self._turn_budget_allows(sender):
            limit = getattr(self.cfg, "max_agent_turns_per_day", 0)
            return (f"[daemon] daily turn budget reached ({limit}) — resets at "
                    "midnight UTC; verbs still work")
        # Media-out: every agent turn gets a fresh outbox — the delivery channel
        # send_file queues into. Whatever lands there is encrypted, uploaded
        # (XEP-0363) and sent to the SENDER as inline media, files first, text
        # reply after (how a human sends a photo with a comment).
        import shutil
        import tempfile

        outbox = Path(tempfile.mkdtemp(prefix="xlii-outbox-"))
        # Mojo hands a seat an ask (speak-easy #35, K9): the turn's own spool;
        # what it holds when the turn has answered, the daemon runs and answers
        from xlii.daemon_gate import faux_phone_login as _faux

        spool = None if _faux(sender) else Path(tempfile.mkdtemp(prefix="xlii-handoff-"))
        if spool is not None:
            from xlii.phone_handoff import note_pending

            note_pending(spool, self.cfg.state_file.parent)
        try:
            token = _HANDOFF_SPOOL.set(str(spool or ""))
            try:
                reply = await self._run_agent(decision.prompt, decision.workspace,
                                              decision.session, attachments=attachments,
                                              outbox=str(outbox), force_lab=force_lab,
                                              guest=not is_admin_jid(self.cfg, sender))
            finally:
                _HANDOFF_SPOOL.reset(token)
            self._start_handoffs(spool, sender)
            from xlii.daemon_gate import faux_phone_login

            if faux_phone_login(sender):
                # the page has no media channel (proposals/faux-phone.md F1):
                # say how many files stayed behind instead of sending them nowhere
                try:
                    left = sum(1 for p in outbox.iterdir() if p.is_file())
                except OSError:
                    left = 0
                if left:
                    from xlii.faux_phone_door import FILES_NOTE

                    reply = f"{FILES_NOTE.format(n=left)}\n{reply}"
            else:
                await self._deliver_outbox(sender, outbox)
        finally:
            shutil.rmtree(outbox, ignore_errors=True)
            if spool is not None:
                shutil.rmtree(spool, ignore_errors=True)
        return reply

    def _start_handoffs(self, spool: Optional[Path], sender: str) -> int:
        """Run each ask Mojo's turn handed on, each in its own task: the seat
        answers in its own chat, a line lands here, Mojo's memory keeps it
        (xlii.phone_handoff). Returns how many were started."""
        from xlii import phone_handoff

        recs = phone_handoff.take(spool, sender, self.cfg.state_file.parent, device=_ASKING_DEVICE.get())
        for rec in recs:
            self._audit(sender, None, f"handoff {rec['seat']}: handed")
            self._keep_task(self._deliver_handoff(rec))
        return len(recs)

    def _keep_task(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        tasks = self.__dict__.setdefault("_handoff_tasks", set())
        tasks.add(task)                      # a strong ref: asyncio holds tasks weakly
        task.add_done_callback(tasks.discard)

    async def _deliver_handoff(self, rec: dict) -> None:
        from xlii import phone_handoff, seat_mouths

        sender = rec["sender"]
        await phone_handoff.deliver(
            rec, mouths=list(getattr(self, "seat_mouths", None) or []),
            house_send=lambda to, text: send_encrypted(self, to, text),
            # send_encrypted drops what will not encrypt and raises nothing:
            # for a seat's own answer that is an error (phone_handoff.must_send),
            # and so is one the device that asked cannot read
            seat_send=phone_handoff.must_send(send_encrypted, rec["seat"], device=str(rec.get("device") or "")),
            echo=getattr(self.cfg, "handoff_echo", phone_handoff.ECHO_LINE),
            audit=lambda status: self._audit(sender, None, status),
            state_dir=self.cfg.state_file.parent,
            owner=seat_mouths._is_owner_sender(self, sender))

    async def _answer_handoff_leftovers(self) -> None:
        from xlii import phone_handoff

        try:
            await phone_handoff.answer_leftovers(
                self.cfg.state_file.parent, house_send=lambda to, text: send_encrypted(self, to, text),
                audit=lambda status: self._audit("(handoff)", None, status))
        except Exception as e:  # noqa: BLE001 — the next start tries again; the records stay
            logging.warning("handoff: leftovers not answered (%s)", type(e).__name__)

    def _turn_budget_allows(self, sender: str) -> bool:
        """Count one agent turn against the sender's daily budget; audit a
        refusal. A budget that cannot be read or written never blocks."""
        from xlii.daemon_gate import TurnBudget
        from xlii.serve_spool import default_state_dir

        limit = int(getattr(self.cfg, "max_agent_turns_per_day", 0) or 0)
        try:
            ok, used = TurnBudget(default_state_dir() / "agent-turns.json", limit).take(
                sender, now=time.time())
        except Exception:  # noqa: BLE001 — bookkeeping, not a gate on failure
            return True
        if not ok:
            self._audit(sender, None, f"agent turn refused: daily budget {limit} reached ({used})")
        return ok

    async def _run_approval(self, sender: str, decision) -> str:
        """``/approve <id>`` re-runs the asking session with that one ask
        allowed; ``/deny <id>`` closes it. Unknown, expired or already-decided
        ids are refused by name. Every decision is audited (xmpp-next X3)."""
        import shutil
        import tempfile

        from xlii.fabric_approvals import decide, pending

        verdict = decision.approval_action
        rid = decision.approval_id
        if verdict == "approve":
            # A destructive ask (a modifies-system / irreversible shell
            # command) needs the TOTP elevation, as /kill does — checked
            # before decide() so a refusal leaves it pending
            # (security-audit-2026-11 S6).
            waiting = pending(rid)
            if waiting is not None and approval_needs_elevation(waiting.ask):
                refusal = self._elevated_or_refuse(sender, "approve")
                if refusal:
                    return f"{refusal} — {rid} stays pending; nothing ran"
        if verdict == "approve" and not self._turn_budget_allows(sender):
            return (f"[daemon] the daily turn budget is spent — {rid} stays pending "
                    "until it expires; nothing ran")
        rec, reason = decide(rid, verdict)
        if rec is None:
            self._audit(sender, f"{verdict} {rid}", f"approval {rid}: refused ({reason})")
            return f"[daemon] approval {rid}: {reason} — nothing ran"
        if verdict == "deny":
            self._audit(sender, f"deny {rid}", f"approval {rid}: denied ({rec.ask})")
            return f"[daemon] denied {rid} — the agent will not run it"
        self._audit(sender, f"approve {rid}", f"approval {rid}: approved ({rec.ask})")
        outbox = Path(tempfile.mkdtemp(prefix="xlii-outbox-"))
        try:
            reply = await self._run_agent(
                f"Approved ({rid}): {rec.ask} Go ahead and continue the task.",
                rec.workspace, rec.session, outbox=str(outbox), approval=rid,
                guest=not is_admin_jid(self.cfg, sender),
            )
            await self._deliver_outbox(sender, outbox)
        finally:
            shutil.rmtree(outbox, ignore_errors=True)
        return reply

    @staticmethod
    def _bare_jid(jid: str) -> str:
        return (jid or "").split("/", 1)[0].strip().lower()

    async def _watch_engine_loop(self) -> None:
        """Every TICK_EVERY_S, one watch-engine pass off the XMPP loop
        (``to_thread``: the fetches are blocking urllib), then the trigger
        check (E2). The engine gates on DARK and its own stamps; this loop
        only keeps time and never raises."""
        from xlii.watch_engine import TICK_EVERY_S

        while not getattr(self, "shutdown_requested", False):
            await asyncio.sleep(TICK_EVERY_S)
            try:
                from xlii.config import GlobalConfig

                await asyncio.to_thread(
                    self._watch_pass, GlobalConfig.load(), asyncio.get_running_loop(),
                    lambda: bool(getattr(self, "shutdown_requested", False)))
            except Exception:  # noqa: BLE001 — the next tick tries again
                logging.warning("watch tick failed", exc_info=True)

    def _jobs_runner(self):
        """The daemon's durable-jobs runner (one pass at a time, on its own
        thread; ``shutdown_requested`` stops it)."""
        bg = getattr(self, "_jobs_bg", None)
        if bg is None:
            from xlii.job_runner import BackgroundRunner

            bg = self._jobs_bg = BackgroundRunner(
                "daemon", stop=lambda: bool(getattr(self, "shutdown_requested", False)),
                every_s=0, log=logging.info)
        return bg

    async def _jobs_loop(self) -> None:
        """Every minute, a durable-jobs tick: the pass runs on the runner's
        thread, never on the XMPP loop. The pass lock makes it skip while
        another runner (``xlii job runner``, the face) is mid-pass."""
        from xlii.config import GlobalConfig
        from xlii.job_runner import tick_forever

        await tick_forever(self._jobs_runner(),
                           lambda: bool(getattr(self, "shutdown_requested", False)),
                           GlobalConfig.load, log=logging.warning)

    def close_jobs(self) -> bool:
        """Daemon teardown: stop the jobs pass and join it (grace + 10 s)."""
        bg = getattr(self, "_jobs_bg", None)
        return True if bg is None else bg.close()

    def _owner_jid(self) -> str:
        """The first allow-listed JID that is not this body's own — the owner's
        phone, as ``_announce_sitting`` picks it."""
        own = self._bare_jid(self.cfg.jid)
        for jid in self.cfg.allowed_jids or []:
            if jid and self._bare_jid(jid) != own:
                return jid
        return ""

    def _watch_pass(self, cfg, loop, stop) -> None:
        """One engine tick, then one trigger check — on a worker thread. A
        brief runs the seat inline here (no face registry; the result waits
        on the board and the next face to open reports it through Mojo's
        watch). A trigger that asked for xmpp reaches the owner's JID over the
        slixmpp loop, never from this thread."""
        from xlii.watch_engine import tick
        from xlii.watch_triggers import check_triggers, make_post

        tick(cfg, runner="daemon", stop=stop)
        try:
            from xlii.radio_news import refresh_pool

            refresh_pool(cfg, stop=stop)
        except Exception:  # noqa: BLE001 — radio news refresh never disrupts watch/triggers
            logging.warning("radio news pool refresh failed", exc_info=True)
        try:
            from xlii.pool_sources import refresh_registered_sources

            refresh_registered_sources(cfg, stop=stop)
        except Exception:  # noqa: BLE001 — pool source refresh never disrupts watch/triggers
            logging.warning("pool source refresh failed", exc_info=True)
        from xlii.watch_score import score_new

        score_new(cfg)   # E3
        me = self._owner_jid()

        def _notify(text: str) -> None:
            if me:
                asyncio.run_coroutine_threadsafe(self._encrypted_reply(me, text), loop)

        check_triggers(cfg, runner="daemon", post=make_post(cfg), notify=_notify if me else None)
        try:
            from xlii.cron import tick as cron_tick

            cron_tick(cfg, stop=stop, notify=_notify if me else None)
        except Exception:  # noqa: BLE001 — cron tick never disrupts watch/triggers
            logging.warning("cron tick failed", exc_info=True)
        from xlii.forecast_ledger import resolve_theses

        resolve_theses()   # M4: theses past their horizon, graded by code

    async def _watch_sitting(self) -> None:
        """When Face on this box opens remote-control, ping me@ (whoami + $)."""
        from xlii.occupancy_store import load_live

        prev = False
        while not getattr(self, "shutdown_requested", False):
            await asyncio.sleep(1.2)
            try:
                occ = load_live()
                live = bool(occ.remote_lab.open and not occ.remote_lab.locked)
            except Exception:
                continue
            if live and not prev:
                try:
                    await self._announce_sitting()
                except Exception:
                    logging.warning("sitting announce failed", exc_info=True)
            prev = live

    async def _announce_sitting(self) -> None:
        from xlii.daemon_gate import daemon_agent_persona
        from xlii.repl_cmds.remote_lab import sitting_open_notice

        me = ""
        own = self._bare_jid(self.cfg.jid)
        for jid in self.cfg.allowed_jids or []:
            if jid and self._bare_jid(jid) != own:
                me = jid
                break
        if not me:
            return
        node = self.cfg.node_name or own.split("@", 1)[0]
        persona = daemon_agent_persona(self.cfg) or "mojo"
        text = sitting_open_notice(node=node, persona=persona, jid=self.cfg.jid)
        await self._encrypted_reply(me, text)

    def _persona_display(self) -> str:
        """The name the mouth speaks as, as /whoami says it."""
        from xlii.config import GlobalConfig
        from xlii.daemon_gate import daemon_agent_persona
        from xlii.persona import DEFAULT_PERSONA_DISPLAY, DEFAULT_PERSONA_ID

        # Same resolver the mouth uses — never DaemonConfig-as-GlobalConfig,
        try:
            gcfg = GlobalConfig.load()
        except Exception:
            gcfg = None
        pid = daemon_agent_persona(self.cfg, global_cfg=gcfg) or DEFAULT_PERSONA_ID
        return DEFAULT_PERSONA_DISPLAY if pid == DEFAULT_PERSONA_ID else pid

    def faux_phone_who(self) -> str:
        """What the faux-phone page shows after "answers:": the persona and
        the node, so the page never pretends (proposals/faux-phone.md)."""
        node = self.cfg.node_name or "(unnamed node)"
        return f"{self._persona_display()} · {node}"

    def _brain_test_reply(self) -> str:
        """Answer /braintest: can this node's home brain answer, as a class
        (``brain_test.verb_reply`` — the logic lives there, importable
        without the daemon's XMPP packages)."""
        from xlii.brain_test import verb_reply

        return verb_reply(self.cfg.node_name)

    async def _brain_test_loop(self) -> None:
        """Once an hour, the brain test's daily pass off the XMPP loop: it
        tests this node's brain when a day has gone by since the kept result
        (so a restart does not test again), and on a throne reads each
        node's kept result. Never raises."""
        await asyncio.sleep(300)
        while not getattr(self, "shutdown_requested", False):
            try:
                from xlii import brain_test as B

                await asyncio.to_thread(B.tick)
            except Exception:  # noqa: BLE001 — the next hour tries again
                logging.warning("brain test tick failed", exc_info=True)
            await asyncio.sleep(3600)

    async def _here_loop(self) -> None:
        """"here" is kept on disk so a restart keeps it (speak-easy #83), and
        is dropped as its fifteen minutes run out, whether or not anything
        reads it again: a pass at once, then at most a minute apart and just
        after the second it runs out. Never raises."""
        from xlii import atlas_hands

        while not getattr(self, "shutdown_requested", False):
            try:
                left = await asyncio.to_thread(atlas_hands.here_left)
            except Exception:  # noqa: BLE001 — the next pass tries again
                left = None
            await asyncio.sleep(60.0 if left is None else min(60.0, left + 1.0))

    def _whoami_reply(self) -> str:
        """Answer /whoami: which body + which persona is speaking (fabric)."""
        node = self.cfg.node_name or "(unnamed node)"
        return f"[node] {node} · persona: {self._persona_display()} · {self.cfg.jid}"

    # ---- the house switch (proposals/mojo-everywhere.md H0, H1) -------------

    def _node_addresses(self) -> frozenset:
        """The daemon addresses of this machine's roster nodes (a node, or a
        throne with no roster, has none)."""
        from xlii.house_switch import known_addresses

        return known_addresses()

    def _house_config(self) -> Any:
        try:
            from xlii.config import GlobalConfig

            return GlobalConfig.load()
        except Exception:  # noqa: BLE001 — no readable config: this machine orders no one
            return None

    def _farm_board_root(self) -> Optional[Path]:
        rt = getattr(self, "_farm_runtime", None)
        if rt is not None and getattr(rt, "board", None) is not None:
            return rt.board.root
        gcfg = self._house_config()
        if gcfg is None:
            return None
        try:
            from xlii.farm import job_board_root

            return job_board_root(gcfg)
        except Exception:  # noqa: BLE001
            return None

    def _deal_door_open(self, sender: str) -> bool:
        board_root = self._farm_board_root()
        if board_root is None:
            return False
        try:
            return deal_door_allows_decrypt(
                self.cfg, sender, board_root=board_root, state_file=self.cfg.state_file,
            )
        except Exception:  # noqa: BLE001 — fail closed
            return False

    def _deal_lane(self, sender: str, body: str) -> None:
        """Accept ONLY a 1:1 OMEMO ``xlii.farm.direct`` result for an open deal
        with *sender* (#51 P1). Everything else is silently dropped and audited."""
        from xlii.farm_market import open_deal_rooms_for_peer
        from xlii.farm_muc import parse_direct_result
        from xlii.farm_xmpp import ingest_direct_result
        from xlii.job_board import JobBoard

        board_root = self._farm_board_root()
        if board_root is None:
            self._audit(sender, None, "deal door: dropped (no farm board)")
            return
        open_rooms = open_deal_rooms_for_peer(board_root, sender)
        parsed = parse_direct_result(body)
        room = str((parsed or {}).get("room") or "").strip().lower()
        deal_rts = getattr(self, "_deal_runtimes", None) or {}
        rt = deal_rts.get(room) if room else None
        ledger = getattr(rt, "ledger", None) if rt is not None else None
        ok, detail = ingest_direct_result(
            body, sender=sender, board=JobBoard(board_root),
            deal=True, allowed_rooms=open_rooms, ledger=ledger,
        )
        self._audit(sender, None, f"deal door: {'accepted' if ok else 'dropped'}: {detail}")

    def _try_house_direct_result(self, sender: str, body: str) -> bool:
        """If *body* is a 1:1 OMEMO ``xlii.farm.direct`` result from a house
        node or throne, ingest it into the local board and return True."""
        from xlii.farm_muc import parse_direct_result
        from xlii.farm_xmpp import ingest_direct_result
        from xlii.job_board import JobBoard

        if parse_direct_result(body) is None:
            return False
        board_root = self._farm_board_root()
        if board_root is None:
            self._audit(sender, None, "house direct result dropped: no farm board")
            return True
        rt = getattr(self, "_farm_runtime", None)
        ledger = getattr(rt, "ledger", None) if rt is not None else None
        ok, detail = ingest_direct_result(
            body, sender=sender, board=JobBoard(board_root),
            deal=False, ledger=ledger,
        )
        self._audit(sender, None, f"house direct result {'accepted' if ok else 'dropped'}: {detail}")
        return True

    def _node_answered(self, sender: str, body: str) -> None:
        """A roster node's daemon said something: a 1:1 OMEMO farm result, the
        answer to an open order, or nothing this daemon acts on. Never
        dispatched, never answered."""
        if self._try_house_direct_result(sender, body):
            return
        from xlii.house_switch import node_answered

        took = node_answered(self._node_orders, sender, body)
        self._audit(sender, audit_body(body), "node answered the house order" if took
                    else "node message with no order open: not dispatched")

    async def _throne_lane(self, sender: str, body: str) -> None:
        """On a node: the throne's address ([house] throne) may send a 1:1
        OMEMO farm result or /dark, and nothing else. Anything else is dropped
        without an answer."""
        if self._try_house_direct_result(sender, body):
            return
        if not throne_lane(body):
            self._audit(sender, audit_body(body), "throne lane: only /dark is taken — dropped")
            return
        reply = apply_meter("dark", sender, node=getattr(self.cfg, "node_name", "") or "")
        self._audit(sender, "/dark", reply[:200])
        await self._encrypted_reply(sender, reply)

    async def _order_nodes(self, orders: list, *, wait_s: Optional[float] = None) -> list:
        """Send /dark to each order's address and wait once for the answers."""
        from xlii.house_switch import order_nodes

        return await order_nodes(orders, send=self._encrypted_reply, pending=self._node_orders,
                                 audit=self._audit, wait_s=wait_s)

    async def _run_meter(self, sender: str, decision: Any) -> str:
        """``/dark`` · ``/dark <node>`` · ``/dark <node> --cut`` · ``/live``
        (xlii/house_switch.py run_meter)."""
        from xlii.house_switch import run_meter

        return await run_meter(self, sender, decision)

    def _elevated_or_refuse(self, sender: str, verb: str) -> Optional[str]:
        """Gate a destructive verb on a live TOTP elevation; the refusal reply,
        or None when it may run (the elevation is then spent — one code, one
        act). Unarmed refuses with the arming hint: the admin tier alone is
        JID identity, not the second factor (daemon_gate.elevation_refusal,
        security-audit-2026-11 S6)."""
        refusal = elevation_refusal(self.elevation, sender, verb, now=time.time())
        if refusal is not None:
            why = "not elevated" if self.elevation.configured else "TOTP not armed"
            self._audit(sender, verb, f"{verb} blocked: {why}")
        return refusal

    def _sitting_live(self, *, now: float) -> bool:
        from xlii.occupancy_store import load_live
        from xlii.repl_cmds.remote_lab import sitting_live

        try:
            return sitting_live(load_live(now=now), now=now)
        except Exception:
            return False

    def _run_remote_lab(self, sender: str, decision) -> str:
        """Execute a classified ``/remote-control`` (open/lock/unlock/drop/status).

        Phone mint (open/unlock when sitting is not live) spends the ``/admin``
        elevation.
        Face already-open sitting skips the TOTP — the user is at the glass.
        """
        from xlii.repl_cmds.remote_lab import (
            apply_remote_control,
            format_daemon_sitting_reply,
        )

        action = decision.remote_lab_action
        if action is None:
            return decision.reply or (
                "[daemon] usage: /remote-control "
                "[open|lock|unlock|drop|status]"
            )
        now = time.time()
        live = self._sitting_live(now=now)
        if action in ("open", "unlock") and not live:
            refusal = self._elevated_or_refuse(sender, "remote-control")
            if refusal:
                return refusal
        from xlii.occupancy_store import load_live

        if action == "open" and live:
            return format_daemon_sitting_reply(load_live(now=now), action)
        tier, device = "door", ""
        if action == "open":
            # An open-but-idle sitting re-opens as what it was: a phone
            # re-open of an idle glass sitting used to come back as a door and
            # strand the phone Face (webcode-opens-glass-sitting 3d). A closed
            # body still opens as a door.
            prior = load_live(now=now).remote_lab
            if prior.open:
                tier, device = prior.tier or "door", prior.device
        occ = apply_remote_control(action, now=now, source="phone", device=device, tier=tier)
        return format_daemon_sitting_reply(occ, action)

    def _run_elevate(self, sender: str, decision, *, now: float) -> str:
        """Execute a classified phone ``/admin`` (admin JIDs only — classify
        already answered a guest "not permitted").

        The reply and the gate change are pure (daemon_gate.elevate_reply:
        not armed · status and the idle time left · lock · the attempt ladder),
        so CI pins them without the [daemon] extra; this is the wiring."""
        return elevate_reply(self.elevation, sender, decision, now=now)

    def _run_webcode(self, sender: str, decision) -> str:
        """Execute a classified webcode decision (mint / ls / kill).

        CLI parity for on-box operators is V3's ``xlii serve mint|sessions|revoke``
        — same spool + mirror; this is the phone/fabric arm only.
        """
        # Canned usage / unknown-sub-verb replies from classify.
        if decision.webcode_action is None:
            return decision.reply or (
                "[daemon] usage: webcode | webcode public | webcode preview | webcode ls | "
                "webcode last | webcode email | webcode kill <id>|all"
            )
        if decision.webcode_action == "kill" and not decision.webcode_kill_target:
            return decision.reply or "[daemon] usage: webcode kill <id>|all"

        action = decision.webcode_action
        state_dir = daemon_state_dir(self.cfg)
        now = time.time()

        if action in ("mint", "preview", "email"):
            return self._webcode_mint(
                sender, mode=decision.webcode_mode, now=now, state_dir=state_dir,
                email=action == "email",
                glass=self._webcode_opens_glass(decision),
            )
        if action == "ls":
            sessions = read_sessions_mirror(state_dir)
            return format_sessions_ls(sessions, now=now)
        if action == "last":
            from xlii.face_receipt import format_face_receipt, read_face_receipt

            return format_face_receipt(read_face_receipt(state_dir), now=now)
        if action == "kill":
            target = decision.webcode_kill_target
            append_revoke(state_dir, target)
            self._audit(sender, f"webcode kill {target}", f"webcode: revoke queued ({target})")
            return f"[daemon] webcode kill queued: {target}"
        return (
            "[daemon] usage: webcode | webcode public | webcode preview | webcode ls | "
            "webcode last | webcode email | webcode kill <id>|all"
        )

    @staticmethod
    def _webcode_opens_glass(decision) -> bool:
        """Bare ``webcode`` on a body with a tailnet glass (``face.toml
        [tailnet] allowed_devices``) is the glass ceremony: the mint opens the
        sitting. ``webcode public``, or a body with no glass, mints for the
        public serve page as before."""
        if getattr(decision, "webcode_public", False):
            return False
        try:
            from xlii.face_remote import load_tailnet_allowlist

            return bool(load_tailnet_allowlist())
        except Exception:  # noqa: BLE001 — no readable glass config = no glass
            return False

    def _webcode_mint(
        self,
        sender: str,
        *,
        mode: str,
        now: float,
        state_dir: Path,
        email: bool = False,
        glass: bool = False,
    ) -> str:
        ok, reason = self.webcode_mint_limiter.check(sender, now=now)
        if not ok:
            self._audit(sender, "webcode", f"webcode mint denied: {reason}")
            return f"[daemon] {reason}"

        base_url, ttl_s = _serve_public_settings()
        audience = "public"
        if glass:
            from xlii.occupancy import REMOTE_LAB_IDLE_S

            # The glass sitting idles out in 5 minutes; a code that outlives it
            # can only be refused (proposals/webcode-opens-glass-sitting.md 3c).
            ttl_s = int(min(ttl_s, REMOTE_LAB_IDLE_S))
            base_url = _tailnet_glass_base_url() or base_url
            audience = "glass"
        try:
            reply = mint_webcode_to_spool(
                state_dir, mode=mode, ttl_s=ttl_s, now=now, base_url=base_url,
                audience=audience,
            )
        except ValueError as e:
            return f"[daemon] {e}"
        except Exception as e:
            self._audit(sender, "webcode", f"webcode spool error: {e}")
            return f"[daemon] webcode spool error: {type(e).__name__}: {e}"

        self.webcode_mint_limiter.record(sender, now=now)
        spool = spool_path(state_dir)
        self._audit(
            sender,
            f"webcode {mode}",
            f"webcode minted mode={mode} audience={audience} spool={spool}",
        )
        if glass:
            # The mint IS the open: the elevation spent on this webcode buys
            # the live glass sitting too. If the open fails, the code goes
            # back — no undisclosed grant survives a refused sitting.
            from xlii.repl_cmds.remote_lab import ensure_glass_sitting
            from xlii.serve_spool import take_pending
            from xlii.webcode_mail import code_from_webcode_reply

            code = code_from_webcode_reply(reply)
            try:
                outcome = ensure_glass_sitting(now=now, source="phone")
            except Exception as e:  # noqa: BLE001 — roll the code back, then say why
                take_pending(state_dir, code, now=now)
                self._audit(sender, "webcode", f"sitting open failed, code withdrawn: {e}")
                return f"[daemon] could not open the glass sitting: {type(e).__name__}: {e}"
            self._audit(sender, "webcode", f"sitting {outcome} (glass, phone; scoped)")
        if not email:
            return reply
        from xlii.webcode_mail import code_from_webcode_reply, mint_reply_and_email

        code = code_from_webcode_reply(reply)
        mailed = mint_reply_and_email(
            code=code, base_url=base_url, ttl_s=ttl_s,
            cfg=getattr(self, "cfg", None),
        )
        # mint_reply_and_email rebuilds the same reply + a status line.
        extra = mailed[len(reply):] if mailed.startswith(reply) else mailed
        if extra.strip():
            self._audit(sender, "webcode email", extra.strip())
        return mailed

    async def _run_verb(self, path: Path, args: list[str]) -> str:
        try:
            from xlii.child_env import daemon_child_env

            proc = await asyncio.create_subprocess_exec(
                str(path), *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # never the daemon's secrets (security-audit-2026-11 S3)
                env=daemon_child_env(self.cfg),
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=VERB_TIMEOUT_S
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return f"[daemon] verb timed out after {VERB_TIMEOUT_S}s"
        except Exception as e:
            # Verb execution failure (subprocess, timeout, etc.)
            return f"[daemon] verb error: {type(e).__name__}: {e}"

        out = stdout.decode("utf-8", "replace").rstrip()
        err = stderr.decode("utf-8", "replace").rstrip()
        if proc.returncode != 0 and not out:
            return f"[verb exit {proc.returncode}] {err[:500]}" if err else f"[verb exit {proc.returncode}]"
        if err:
            out = f"{out}\n[stderr] {err[:200]}" if out else f"[stderr] {err[:500]}"
        return out or f"(verb returned no output, exit {proc.returncode})"

    def _persist_media(self, paths: "list[str]", caption: str, sender: str,
                       source_body: str) -> "list[str]":
        """(media inbox) Move fetched files into the daemon persona's durable
        media store with metadata sidecars; return the persisted paths. The
        fabric pull carries this dir to the throne, where /media surfaces it
        in a live session. Blocking I/O — call via ``asyncio.to_thread``."""
        import time as _time

        from xlii import media_in
        from xlii.persona import CHAT_STATE_DIR, DEFAULT_PERSONA_ID

        pid = daemon_agent_persona(self.cfg) or DEFAULT_PERSONA_ID
        media_dir = CHAT_STATE_DIR / pid / "media"
        persisted = media_in.persist_inbound(
            [Path(p) for p in paths],
            caption=caption,
            sender=sender,
            ts=_time.time(),
            source_redacted=media_in.redact_for_audit(source_body),
            media_dir=media_dir,
        )
        persisted_paths = [str(p) for p in persisted]
        temp_fallbacks = [p for p in paths if Path(p).exists()]
        return persisted_paths + temp_fallbacks or list(paths)

    async def _screen_attachments(self, sender: str, paths: "list[str]") -> "list[str]":
        """Scan each inbound file (attachment_hygiene); audit any finding; for a
        sender who is not an owner, withhold a file whose structure findings
        reach ``hygiene_quarantine_credibility`` and tell them so. The owner's
        own files are never withheld — their findings are audited."""
        from xlii.attachment_hygiene import scan_file, summary

        try:
            from xlii.config import GlobalConfig

            threshold = int(GlobalConfig.load().hygiene_quarantine_credibility or 3)
        except Exception:  # noqa: BLE001
            threshold = 3
        owner = is_admin_jid(self.cfg, sender)
        kept: list[str] = []
        for p in paths:
            name = os.path.basename(p)
            try:
                rep = await asyncio.to_thread(scan_file, Path(p))
            except Exception as e:  # noqa: BLE001 — an unreadable file is not withheld on a guess
                logging.warning("attachment scan failed for %s: %s", name, e)
                kept.append(p)
                continue
            if rep.credibility:
                self._audit(sender, name, f"attachment findings ({rep.credibility}): {summary(rep)}")
            if not owner and rep.credibility >= threshold:
                self._audit(sender, name, "attachment withheld (hygiene threshold)")
                await self._encrypted_reply(
                    sender, f"[daemon] withheld {name}: {summary(rep)} — not shown to the agent")
                continue
            kept.append(p)
        return kept

    def _materialize_media(self, body: str) -> "tuple[str, list[str]]":
        """(#3 media-in) Fetch + decrypt any shared-file URLs in the body into a
        fresh temp dir; return ``(caption, [paths])``. Blocking I/O — call via
        ``asyncio.to_thread``. No media URL ⇒ ``(body, [])`` and no temp dir left."""
        import tempfile

        from xlii import media_in

        tmp = Path(tempfile.mkdtemp(prefix="xlii-media-"))
        caption, paths = media_in.prepare(body, tmp)
        if not paths:
            try:
                tmp.rmdir()
            except OSError as e:
                logging.debug("best-effort empty media temp dir cleanup failed for %s: %s", tmp, e)
        return caption, [str(p) for p in paths]

    async def _run_agent(self, prompt: str, workspace_key: str, session_id: str = "",
                         attachments: "Optional[list[str]]" = None,
                         outbox: str = "", force_lab: bool = False,
                         approval: str = "", guest: bool = False) -> str:
        """Spawn `xlii ask <prompt>` and capture its reply.

        We rely on `xlii` being on PATH. When a persona is configured
        (`[agent_fallback] persona`, fabric F2) the turn runs AS that persona
        over its own memory — every surface becomes the same entity, and the
        persona is the continuity, so the per-sender `--session` is dropped.
        Otherwise `--workspace` + `--session` (X1) carry the project context and
        the per-sender conversation id. Either way the subprocess boundary — the
        fabric's audited seam — stays.
        """
        from xlii.power import house_is_dark

        if house_is_dark():
            return "[house DARK]"
        handler = getattr(self, "turn_handler", None)
        if callable(handler):
            try:
                said = await asyncio.to_thread(
                    handler, prompt,
                    workspace=workspace_key, session=session_id,
                    attachments=attachments, outbox=outbox,
                    force_lab=force_lab, guest=guest,
                )
                # None for a guest: not this window's to answer, a turn of its own below
                if said is not None or not guest:
                    return said
            except Exception as e:
                # said in a sentence when the provider refused; the raw text is
                # the audit log's, never the phone's (xlii/refusal.py, K5)
                from xlii.refusal import exception_reply

                reply, kept = exception_reply(self.cfg.node_name, e)
                self._audit("(agent)", None, kept)
                return reply
        # the sitting's lab agent is the owner's: a guest's turn is always Mojo's
        persona = daemon_agent_persona(self.cfg, force_lab=force_lab and not guest)
        cmd = ask_command_line(
            prompt,
            persona=persona,
            workspace=workspace_key,
            session=session_id,
            attachments=attachments,
            outbox=outbox,
            approval=approval,
        )
        try:
            from xlii.child_env import GUEST_ENV, daemon_child_env

            env = _with_handoff(daemon_child_env(self.cfg, vault_key=True), _HANDOFF_SPOOL.get())
            if guest:
                env[GUEST_ENV] = "1"
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                # never the daemon's own stdin (a terminal when run by hand): a
                # prompt in the turn reads an end of input, never a keypress
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # never the daemon's secrets (security-audit-2026-11 S3) — but
                # `xlii ask` is xlii itself and opens the vault for the turn's
                # provider keys, so the vault key (only) is handed on explicitly
                env=env,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=AGENT_TIMEOUT_S
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return f"[daemon] agent timed out after {AGENT_TIMEOUT_S}s"
        except FileNotFoundError:
            return "[daemon] `xlii` not on PATH; agent fallback unavailable"
        except Exception as e:
            # Agent fallback spawn failure
            return f"[daemon] agent error: {type(e).__name__}: {e}"

        out = stdout.decode("utf-8", "replace").rstrip()
        err = stderr.decode("utf-8", "replace").rstrip()
        if proc.returncode != 0:
            # Relay a provider refusal as one clean sentence (no raw tracebacks
            # or team IDs); keep the raw error in the audit log.
            from xlii.refusal import phone_reply

            reply, kept = phone_reply(self.cfg.node_name, proc.returncode, err, out)
            self._audit("(agent)", None, kept)
            return reply
        return out or "(agent returned no output)"

    async def _deliver_outbox(self, to_jid: str, outbox: Path) -> int:
        """Ship every file the turn queued (media-out, the inverse of
        ``_materialize_media``): encrypt (XEP-0454), upload to the server's
        file share (XEP-0363 — rides the same 443 path inbound photos use),
        send the ``aesgcm://`` link as an OMEMO body per file — Conversations
        renders it inline. A failed file is reported, never raised: the text
        reply must still go out."""
        from xlii import media_out

        try:
            files = sorted(p for p in outbox.iterdir() if p.is_file())
        except OSError:
            return 0
        sent = 0
        for p in files:
            try:
                name, mime, ciphertext, iv, key = await asyncio.to_thread(
                    media_out.prepare_upload, p)
                url = await self["xep_0363"].upload_file(
                    filename=name,
                    size=len(ciphertext),
                    content_type=mime,
                    input_file=io.BytesIO(ciphertext),
                    timeout=60,
                )
                await self._encrypted_reply(to_jid, media_out.aesgcm_url(url, iv, key))
                sent += 1
                self._audit(to_jid, f"(file: {name}, {len(ciphertext)} bytes)", "sent media")
            except Exception as e:
                logging.exception("media-out delivery failed for %s", p.name)
                await self._encrypted_reply(
                    to_jid, f"[daemon] couldn't deliver {p.name}: {type(e).__name__}: {e}")
        return sent

    def _send_chat_state(self, to_jid: str, state: str) -> None:
        """XEP-0085 typing indicator (X2). A standalone body-less stanza —
        chat states are metadata and ride plaintext even in OMEMO chats
        (standard client behavior). Best-effort: never blocks a dispatch."""
        try:
            msg = self.make_message(mto=to_jid, mtype="chat")
            msg["chat_state"] = state
            msg.send()
        except Exception:
            logging.debug("chat state send failed", exc_info=True)

    async def _progress_ping(self, to_jid: str) -> None:
        """One encrypted "still working…" after cfg.progress_after_s (X2).
        Cancelled when the dispatch finishes first; deliberately a single
        ping, not a stream — XMPP messages are discrete."""
        try:
            await asyncio.sleep(self.cfg.progress_after_s)
            await self._encrypted_reply(
                to_jid,
                f"[daemon] still working… ({self.cfg.progress_after_s}s and counting)",
            )
        except asyncio.CancelledError:
            # Expected when dispatch finishes before the delayed ping fires.
            pass
        except Exception:
            logging.debug("progress ping failed", exc_info=True)

    def _send_plain(self, to_jid: str, body: str) -> None:
        """Plaintext reply — only for cases where OMEMO isn't viable
        (e.g. unencrypted-rejected). Whitelisted senders always get
        encrypted replies via _encrypted_reply()."""
        msg = self.make_message(mto=JID(to_jid), mtype="chat")
        msg["body"] = body
        msg.send()

    # --- ad-hoc commands (xlii-mojo M2; proposals/xlii-mojo.md §M2 brief) --- #

    def _register_adhoc(self) -> None:
        """Offer the read-only commands of :mod:`xlii.daemon_commands` as XEP-0050
        buttons. slixmpp lists commands statically on the bound JID, so the
        commands node's disco items get our own handler: whitelisted JIDs see
        the commands, everyone else an empty list."""
        if "xep_0050" not in self.plugin or "xep_0030" not in self.plugin:
            return  # a client built without the plugin (tests, the trust helper)
        from xlii.daemon_commands import COMMANDS, COMMANDS_NODE

        me = self.boundjid.full
        for c in COMMANDS:
            self["xep_0050"].add_command(jid=me, node=c.node, name=c.name,
                                         handler=self._adhoc_start)
        self["xep_0030"].set_node_handler("get_items", jid=me, node=COMMANDS_NODE,
                                          handler=self._adhoc_items)

    def _adhoc_items(self, jid: Any, node: Any, ifrom: Any, data: Any) -> Any:
        from slixmpp.plugins.xep_0030 import DiscoItems

        from xlii.daemon_commands import commands_for

        items = DiscoItems()
        sender = str(ifrom.bare) if ifrom is not None else ""
        for c in commands_for(sender, self.cfg.allowed_jids or []):
            items.add_item(str(jid), c.node, c.name)
        return items

    def _adhoc_start(self, iq: Any, session: dict) -> dict:
        """One button press. The sender is re-checked here, never trusted from
        the list; the answer leaves on the OMEMO reply path, and the IQ result
        carries only a note that it was sent — the server sees no answer."""
        from slixmpp.exceptions import XMPPError

        from xlii.daemon_commands import CommandRefused, run_command

        sender = str(iq["from"].bare)
        node = str(session.get("node") or "")
        ok, reason = self.rate_limiter.check(sender)
        if not ok:
            self._audit(sender, f"adhoc:{node}", f"rate-limited via=adhoc: {reason}")
            raise XMPPError("resource-constraint")
        try:
            text = run_command(node, sender, self.cfg.allowed_jids or [], probe=_DaemonProbe())
        except CommandRefused:
            self._audit(sender, f"adhoc:{node}", "rejected via=adhoc")
            raise XMPPError("forbidden")
        self._audit(sender, f"adhoc:{node}", "answered via=adhoc")
        task = asyncio.ensure_future(self._encrypted_reply(sender, text))
        tasks = self.__dict__.setdefault("_adhoc_tasks", set())
        tasks.add(task)                      # a strong ref: asyncio holds tasks weakly
        task.add_done_callback(tasks.discard)
        session["payload"] = None
        session["next"] = None
        session["has_next"] = False
        session["notes"] = [("info", "answer sent to your chat")]
        return session

    async def _encrypted_reply(self, to_jid: str, body: str) -> None:
        await send_encrypted(self, to_jid, body)

    def _audit(self, sender: str, body: Optional[str], status: str) -> None:
        try:
            self.cfg.audit_log.parent.mkdir(parents=True, exist_ok=True)
            ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            line = json.dumps({
                "ts": ts,
                "from": sender,
                "body": audit_body(body)[:500],   # every caller: a secret line never lands here
                "status": status,
            })
            # Plaintext OMEMO message bodies land here, so own-only perms.
            # O_CREAT honours umask, so chmod after open to force 0o600.
            fd = os.open(
                self.cfg.audit_log,
                os.O_WRONLY | os.O_APPEND | os.O_CREAT,
                0o600,
            )
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                # The file was already opened 0o600; a filesystem that refuses fchmod keeps that mode.
                pass
            with os.fdopen(fd, "a") as f:
                f.write(line + "\n")
        except Exception:
            logging.exception("audit log write failed")


# --------------------------------------------------------------------------- #
#  Entry point — invoked by `xlii daemon`
# --------------------------------------------------------------------------- #

def run(config_path: Path = DEFAULT_CONFIG_PATH) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not config_path.exists():
        print(f"error: daemon config not found at {config_path}", file=sys.stderr)
        print("see ~/.config/xlii/daemon.toml.example for a template", file=sys.stderr)
        return 3

    try:
        cfg = DaemonConfig.load(config_path)
    except (KeyError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"error: invalid daemon config at {config_path}: {e}", file=sys.stderr)
        return 3

    from xlii.jid_house import account_password

    login = account_password(cfg.jid, cfg.password_env)
    password = login.value
    if not password:
        print(f"error: {login.missing()}", file=sys.stderr)
        return 3

    if not cfg.allowed_jids:
        print(
            "error: whitelist.allowed_jids is empty — daemon would reject all "
            "messages. Refusing to start.", file=sys.stderr,
        )
        return 3

    # Keyed launch gate (Vector E). Starting the daemon is the privileged act, so
    # the gate lives here at the function chokepoint — `xlii daemon` from the CLI
    # or cron would bypass a REPL-only check. The admin secret in the vault is the
    # key; the operator presents it out-of-band via $XLII_DAEMON_KEY. The decision
    # is pure (daemon_gate.evaluate_daemon_launch); we just wire in the vault here.
    from xlii.vault import admin_secret_is_set, verify_admin_secret

    try:
        key_is_set = admin_secret_is_set()
    except Exception:
        key_is_set = False  # fail closed — unreadable vault means no key
    launch = evaluate_daemon_launch(
        keyed=cfg.keyed,
        key_is_set=key_is_set,
        provided_key=os.environ.get(KEY_ENV),
        verify_key=verify_admin_secret,
        blind_trust=cfg.blind_trust,
        autostart=cfg.autostart,
        always_on=cfg.always_on,
    )
    for w in launch.warnings:
        logging.warning(w)
    if not launch.allowed:
        print(f"error: {launch.reason}", file=sys.stderr)
        return 3
    logging.info("launch gate: %s", launch.reason)
    try:
        from xlii.seat_restock import take_startup_restock_notice

        restock_note = take_startup_restock_notice("daemon")
        if restock_note:
            logging.info("%s", restock_note)
    except Exception:  # noqa: BLE001 — notice never blocks daemon startup
        pass
    logging.info("xmpp password for %s: %s", cfg.jid, login.where())
    if login.env_differs:
        logging.warning(
            "$%s is also set and differs from the vault — the vault's password is "
            "used; remove the stale copy (~/.bashrc, ~/.config/xlii/fabric.env)",
            cfg.password_env,
        )

    cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
    if not cfg.state_file.exists():
        cfg.state_file.touch(mode=0o600)
    cfg.audit_log.parent.mkdir(parents=True, exist_ok=True)

    xmpp = CommandDaemon(cfg, password)
    xmpp.config_path = config_path
    xmpp.register_plugin("xep_0030")
    xmpp.register_plugin("xep_0060")
    xmpp.register_plugin("xep_0163")
    xmpp.register_plugin("xep_0054")  # vCard — PHOTO for the roster
    xmpp.register_plugin("xep_0153")  # vCard-based avatars (Conversations)
    xmpp.register_plugin("xep_0084")  # PEP user avatar
    xmpp.register_plugin("xep_0199")
    try:
        from xlii.config import GlobalConfig
        from xlii.farm import job_muc_room

        if job_muc_room(GlobalConfig.load()):
            xmpp.register_plugin("xep_0045")
    except Exception:
        # No job MUC configured, or config unreadable -- the daemon runs without the MUC plugin.
        pass
    xmpp.register_plugin("xep_0085")  # chat states — typing indicator (X2)
    xmpp.register_plugin("xep_0004")  # data forms, for the ad-hoc commands
    xmpp.register_plugin("xep_0050")  # ad-hoc commands — buttons on the phone (xlii-mojo M2)
    xmpp.register_plugin("xep_0363")  # HTTP upload — media-out delivery
    xmpp.register_plugin("xep_0380")
    xmpp.register_plugin(
        "xep_0384",
        {"json_file_path": str(cfg.state_file), "blind_trust": cfg.blind_trust},
        module=sys.modules[__name__],
    )

    # Survive transient disconnects. The old handler stopped the loop on *any*
    # disconnect, so a wifi blip or server restart killed the daemon — silently,
    # with exit 0. Now we only stop on an explicit shutdown (`kill` verb sets
    # shutdown_requested → self.disconnect()); an unexpected drop dials again
    # (slixmpp has no auto_reconnect: xmpp_redial).
    from xlii.xmpp_redial import stay_connected

    stay_connected(xmpp, stopping=lambda: xmpp.shutdown_requested, name="daemon",
                   login=f"{cfg.jid}'s password from {login.where()}")

    def _on_disconnected(_event=None) -> None:
        if xmpp.shutdown_requested:
            logging.info("shutdown requested — stopping the event loop")
            xmpp.loop.stop()
        else:
            logging.warning(
                "disconnected unexpectedly — dialing again "
                "(the daemon stays up)"
            )

    xmpp.add_event_handler("disconnected", _on_disconnected)

    # slixmpp >= 1.9: connect() schedules on xmpp.loop and returns a Future —
    # there is no truthy success value to check; failures surface as
    # connection_failed/disconnected events (connect() retries a failed attempt itself).
    xmpp.connect()

    # Seat mouths (proposals/seat-jids.md S1): each seat with its own house
    # address speaks on its own session in this one process; presence shows
    # DARK · bench · busy. A seat that will not start is named and skipped.
    xmpp.seat_mouths = []
    try:
        from xlii.config import GlobalConfig
        from xlii.seat_mouths import presence_loop, start_mouths

        xmpp.seat_mouths = start_mouths(GlobalConfig.load(), state_dir=cfg.state_file.parent,
                                        blind_trust=cfg.blind_trust, house=xmpp)
        if xmpp.seat_mouths:
            # a strong ref: asyncio holds tasks weakly
            xmpp._seat_presence_task = xmpp.loop.create_task(
                presence_loop(xmpp.seat_mouths, GlobalConfig.load))
    except Exception as e:  # noqa: BLE001 — the house's own mouth never waits on a seat's
        logging.warning("seat mouths not started: %s: %s", type(e).__name__, e)

    # SIGTERM (systemd stop, kill): shut down like the `kill` verb, so the
    # durable-jobs pass yields its job instead of dying with the step orphaned.
    from xlii.job_runner import daemon_term_handler

    try:
        xmpp.loop.add_signal_handler(signal.SIGTERM, daemon_term_handler(xmpp, xmpp._jobs_runner()))
    except (NotImplementedError, RuntimeError, ValueError):
        pass   # no signal handlers on this loop: SIGTERM keeps its default

    try:
        xmpp.loop.run_forever()
    except KeyboardInterrupt:
        logging.info("interrupted; disconnecting")
        xmpp.shutdown_requested = True
        try:
            xmpp.disconnect()
        except Exception:
            # Interrupt teardown: shutdown_requested is already set, so a failed disconnect changes nothing.
            pass
    finally:
        xmpp.shutdown_requested = True
        xmpp.close_jobs()
        from xlii.seat_mouths import stop_mouths

        stop_mouths(getattr(xmpp, "seat_mouths", []))
    return 0


# --------------------------------------------------------------------------- #
#  Device-trust pinning — invoked by `xlii daemon trust <jid> <fingerprint>`
# --------------------------------------------------------------------------- #

def set_manual_trust(
    config_path: Path,
    jid: str,
    fingerprint: str,
    *,
    distrust: bool = False,
) -> int:
    """Pin (default) or un-pin (`distrust=True`) a sender device's OMEMO key.

    This is the answer to "blind_trust = false needs another way to establish
    trust" (proposals/xmpp-fabric.md F4): the operator verifies a device's
    fingerprint out-of-band, then runs `xlii daemon trust <jid> <fingerprint>`.

    EXPERIMENTAL — like the rest of the fabric, the connected OMEMO path can only
    be exercised against a live Prosody server on your tailnet; building the
    SessionManager itself publishes the daemon's bundle, so this *must* connect
    (it can't be a purely-local edit). Flow: connect as the daemon identity →
    `get_session_manager()` → `get_device_information(jid)` → match the device
    whose `format_identity_key` equals `fingerprint` (already normalized to 64
    lowercase hex) → `set_trust(...)`. Returns a process exit code:
    0 ok · 2 connect failed · 3 config/precondition · 4 no such fingerprint ·
    5 OMEMO operation error.
    """
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s"
    )

    if not config_path.exists():
        print(f"error: daemon config not found at {config_path}", file=sys.stderr)
        return 3
    try:
        cfg = DaemonConfig.load(config_path)
    except (KeyError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"error: invalid daemon config at {config_path}: {e}", file=sys.stderr)
        return 3

    from xlii.jid_house import account_password

    login = account_password(cfg.jid, cfg.password_env)
    password = login.value
    if not password:
        print(f"error: {login.missing()}", file=sys.stderr)
        return 3
    if not cfg.state_file.exists():
        print(
            f"error: OMEMO state {cfg.state_file} doesn't exist yet — the daemon "
            "must have run and received at least one message from this device "
            "before you can pin it.", file=sys.stderr,
        )
        return 3

    target = "".join(fingerprint.split()).lower()  # defensive; caller normalizes
    level = TrustLevel.DISTRUSTED.value if distrust else TrustLevel.TRUSTED.value
    outcome = {"code": 4}

    xmpp = ClientXMPP(cfg.jid, password)
    xmpp.register_plugin("xep_0030")
    xmpp.register_plugin("xep_0060")
    xmpp.register_plugin("xep_0163")
    xmpp.register_plugin("xep_0380")
    xmpp.register_plugin(
        "xep_0384",
        {"json_file_path": str(cfg.state_file), "blind_trust": cfg.blind_trust,
         "lock_holder": "daemon trust"},
        module=sys.modules[__name__],
    )

    async def _do_trust(_event: Any = None) -> None:
        try:
            xep_0384: XEP_0384 = xmpp["xep_0384"]
            sm = await xep_0384.get_session_manager()
            try:
                await xep_0384.refresh_device_lists({JID(jid)}, force_download=True)
            except Exception:
                logging.exception("device-list refresh failed; using cached state")

            devices = await sm.get_device_information(jid)
            match = next(
                (d for d in devices
                 if "".join(sm.format_identity_key(d.identity_key)) == target),
                None,
            )
            if match is None:
                known = ", ".join(
                    sorted("".join(sm.format_identity_key(d.identity_key))
                           for d in devices)
                ) or "(none — daemon has not seen a device for this JID)"
                print(
                    f"error: no device of {jid} has fingerprint\n  {target}\n"
                    f"known fingerprints: {known}", file=sys.stderr,
                )
                outcome["code"] = 4
            else:
                await sm.set_trust(jid, match.identity_key, level)
                verb = "distrusted" if distrust else "trusted"
                print(f"✓ {verb} {jid} device {match.device_id}\n  {target}")
                outcome["code"] = 0
        except Exception as e:
            logging.exception("trust operation failed")
            print(f"error: trust operation failed: {type(e).__name__}: {e}",
                  file=sys.stderr)
            outcome["code"] = 5
        finally:
            xmpp.disconnect()

    xmpp.add_event_handler("session_start", _do_trust)
    # slixmpp >= 1.9 removed XMLStream.process() and connect() has no truthy
    # return; run the loop until _do_trust disconnects, signalled by the
    # `disconnected` future. Failure events must resolve it too.
    xmpp.add_event_handler("connection_failed", lambda _e: xmpp.abort())
    xmpp.add_event_handler("failed_auth", lambda _e: xmpp.disconnect())
    xmpp.connect()
    done, _pending = xmpp.loop.run_until_complete(
        asyncio.wait({xmpp.disconnected}, timeout=90)
    )
    if not done:
        xmpp.abort()
        print("error: timed out talking to the XMPP server", file=sys.stderr)
        return 2
    return outcome["code"]


if __name__ == "__main__":
    # Direct invocation: `python3 -m xlii.daemon [config.toml]`. Normally you run
    # it via `xlii daemon` (xlii/cmds/daemon.py), which adds the friendly
    # extra-missing hint and the experimental-safety banner.
    cfg_arg = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else DEFAULT_CONFIG_PATH
    sys.exit(run(cfg_arg))
