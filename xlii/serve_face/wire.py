"""Wire helpers, constants, and the confirm/file/renderer types.

Extracted from the former ``xlii/serve_face.py`` god-file. Method and helper
bodies are verbatim; ``default_assets_dir`` walks one extra parent because
this module now lives in ``xlii/serve_face/``.
"""
from __future__ import annotations

import re
import secrets
import sys as _sys
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from xlii import turn_owner as _turn_owner
from xlii.turn_events import ConfirmRequest
from xlii.ws_protocol import serialize_event

# The public surface. The underscore names are imported by name from other
# modules (a package façade, a mixin, a test) — cross-module API in a private
# spelling. Listing them here says so; CodeQL reads __all__.
__all__ = [
    "_IMAGE_SUFFIXES",
    "_LOOPBACK",
    "_UNAVAILABLE_SLASH",
    "classify_user_kind",
    "CONFIRM_TIMEOUT_S",
    "default_assets_dir",
    "infer_meta_level",
    "MAX_INLINE_IMAGE_BYTES",
    "MAX_UPLOAD_BYTES",
    "WireRenderer",
]

# Package-level names (re-exported by ``xlii.serve_face``). Tests monkeypatch
# CONFIRM_TIMEOUT_S / MAX_UPLOAD_BYTES on the package; live lookup sees that.
_sf = _sys.modules["xlii.serve_face"]

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Decoded caps for files riding the wire, both directions — comfortably inside
# the 8 MiB frame ceiling after base64's 4/3 growth.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_INLINE_IMAGE_BYTES = 5 * 1024 * 1024
CONFIRM_TIMEOUT_S = 120.0
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
# productions P2: a take plays on its card — the suffixes a browser plays, and the
# type the /media/ route serves each as (a .mov is QuickTime, often H.264 inside)
VIDEO_MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
# Surface-bound commands that would grab a screen/tty this process doesn't
# have. Everything else goes straight through the real dispatcher.
_UNAVAILABLE_SLASH = {"/tui", "/terminal"}


def default_assets_dir() -> Path:
    """The bundled face frontend (V2 ships it as xlii package data)."""
    return Path(__file__).resolve().parent.parent / "face_assets"


def _is_scratch_desk_root(root: Path) -> bool:
    """True when *root* lives under ``~/.xlii/scratch/`` (home/named desks)."""
    try:
        from xlii.project_paths import scratch_store_root

        desk = scratch_store_root()
        return root.expanduser().resolve().is_relative_to(desk)
    except (OSError, ValueError, AttributeError):
        return False


_RICH_TAG = re.compile(r"\[/?[^\]]+\]")


def classify_user_kind(text: str, *, posture: str = "code", overlay: str = "") -> str:
    """``slash`` / ``shell`` / ``talk`` — what the face paints on the you-line."""
    t = (text or "").lstrip()
    if t.startswith("/"):
        return "slash"
    if t.startswith("!") or t.startswith("?>"):
        return "shell"
    try:
        from xlii.desk import is_desk_nav

        if is_desk_nav(t):
            return "shell"
    except Exception:
        # xlii.desk is optional here — fall through to the posture checks below.
        pass
    if posture == "chat" or (overlay or "").strip():
        return "talk"
    return "shell"


def infer_meta_level(text: str) -> str:
    """Pick a meta color from command output (Rich tags already stripped)."""
    plain = _RICH_TAG.sub("", text or "")
    low = plain.strip().lower()
    if not low:
        return "info"
    if low.startswith("✓") or (plain.lstrip().startswith("✓")):
        return "success"
    if any(p in low for p in ("wasn't on", "not in ", "(not in ")):
        return "info"
    if "mode on" in low or low.startswith("howto mode") or low.startswith("ops mode"):
        return "mode"
    if "mode off" in low or low.startswith("left ") or "back to the base" in low:
        return "success"
    return "info"


class StreamGate:
    """The live stream between trace lines (2026-10-24, the owner's goofy
    stream: "Checking the station…The station answered…" run together on the
    glass). A turn's tool trace reaches the wire as printed lines, never as a
    tool_started event, so nothing closed the stream between model rounds:
    every round's narration piled into one bubble — and printed again as its
    own trace line. Streamed text opens the gate; the next printed line closes
    it with a ``stream_break`` first (the tape drops what streamed: that
    narration is in the trace already, and the reply lands whole)."""

    def __init__(self, send: Callable[[dict[str, Any]], None]) -> None:
        self._send = send
        self.open = False

    def chunk(self, text: str) -> None:
        if text:
            self.open = True
        self._send({"type": "assistant_chunk", "text": text})

    def before_trace(self) -> None:
        if self.open:
            self.open = False
            self._send({"type": "stream_break"})


class _WireFile:
    """File-like sink for the session console: each flushed print becomes one
    ``meta_message`` on the wire. One print = one block (not one gray line
    per newline), so a howto banner or /shum summary stays a unit."""

    def __init__(self, send: Callable[[dict[str, Any]], None], gate: Optional["StreamGate"] = None) -> None:
        self._send = send
        self._gate = gate
        self._buf = ""

    def write(self, text: str) -> int:
        self._buf += text
        return len(text)

    def flush(self) -> None:
        if self._buf.strip():
            text = self._buf.rstrip()
            if self._gate is not None:
                self._gate.before_trace()
            self._send({"type": "meta_message", "text": text,
                        "level": infer_meta_level(text)})
        self._buf = ""


class WireRenderer:
    """The face's renderer: serialize every typed event straight to the wire.

    REPLACES the console renderer (never wraps it — ``RendererTap`` forwards to
    the inner renderer, which would render Rich output into the wire console
    and double every event as meta text). ``console`` mirrors the agent's so
    the ``_renderer()`` freshness guard (agent.py) keeps this installed."""

    def __init__(self, agent: Any, send: Callable[[dict[str, Any]], None]) -> None:
        self._agent = agent
        self._send = send

    @property
    def console(self):
        return self._agent.console

    def emit(self, event: Any) -> None:
        try:
            self._send(serialize_event(event))
        except TypeError:
            # An event kind the wire doesn't know (a future dataclass) — drop
            # rather than kill the turn; the doc rule adds serializers first.
            pass

    def meta(self, text: str, level: str = "info") -> None:
        self._send({"type": "meta_message", "text": text, "level": level})

    def error(self, text: str) -> None:
        self._send({"type": "meta_message", "text": text, "level": "error"})


class _PromptBridge:
    """Masked/plain one-line input over the wire (``/admin unlock`` on Face)."""

    def __init__(self, send: Callable[[dict[str, Any]], None]) -> None:
        self._send = send
        self._lock = threading.Lock()
        # id → (answered, box, owner turn); see xlii.turn_owner
        self._pending: dict[str, tuple[threading.Event, list[Optional[str]], Any]] = {}

    def ask(self, prompt: str, *, secret: bool = False) -> Optional[str]:
        from xlii.turn_events import PromptRequest

        cid = secrets.token_hex(8)
        ev = threading.Event()
        box: list[Optional[str]] = [None]
        with self._lock:
            self._pending[cid] = (ev, box, _turn_owner.current_owner())
        self._send(serialize_event(PromptRequest(id=cid, prompt=prompt, secret=secret)))
        ev.wait(timeout=_sf.CONFIRM_TIMEOUT_S)
        with self._lock:
            self._pending.pop(cid, None)
        return box[0]

    def resolve(self, cid: str, text: Optional[str]) -> None:
        with self._lock:
            entry = self._pending.get(cid)
        if entry is None:
            return
        ev, box, _owner = entry
        box[0] = text
        ev.set()

    def cancel_all(self, owner: Any = _turn_owner.ANY) -> None:
        """Cancel the pending prompts — every one, or only ``owner``'s
        (``None`` = the unowned ones; see :mod:`xlii.turn_owner`)."""
        with self._lock:
            ids = [cid for cid, e in self._pending.items() if _turn_owner.matches(e[2], owner)]
            entries = [self._pending.pop(cid) for cid in ids]
        for ev, box, _owner in entries:
            box[0] = None
            ev.set()


class _ConfirmBridge:
    """The wire approve/deny channel for gated tool intents.

    A turn-thread caller blocks in ``ask`` (emitting ``confirm_request``);
    the reader thread answers via ``resolve``. Timeout and disconnect both
    deny — a face that went away must never leave a gate hanging open."""

    def __init__(self, send: Callable[[dict[str, Any]], None]) -> None:
        self._send = send
        self._lock = threading.Lock()
        # id → (answered, box, owner turn, the request as sent); see
        # xlii.turn_owner. The request is kept so a pending gate can be sent
        # again (a reconnect, an owner seat switch) — the client keys by id.
        self._pending: dict[str, tuple[threading.Event, list[bool], Any, dict]] = {}

    def ask(self, prompt: str) -> str:
        cid = secrets.token_hex(8)
        ev = threading.Event()
        box = [False]
        owner = _turn_owner.current_owner()
        # The seat whose turn asks: the owner may be on another seat's tape.
        seat = str(getattr(owner, "seat", "") or "")
        request = serialize_event(ConfirmRequest(id=cid, prompt=prompt, seat=seat))
        with self._lock:
            self._pending[cid] = (ev, box, owner, request)
        self._send(request)
        try:
            ev.wait(timeout=_sf.CONFIRM_TIMEOUT_S)
        finally:
            with self._lock:
                self._pending.pop(cid, None)
            # Answered, denied by a Stop or timed out: the client drops it and
            # shows the next pending gate.
            try:
                self._send({"type": "confirm_closed", "id": cid})
            except Exception:
                pass  # a closed socket: the reconnect re-sends only what is still pending
        return "y" if box[0] else ""

    def pending_seats(self) -> list[str]:
        """The seat of each pending gate, oldest first ('' = unowned) — the
        buglog report's look reads it; nothing is answered or re-sent."""
        with self._lock:
            requests = [e[3] for e in self._pending.values()]
        return [str(r.get("seat") or "") for r in requests if isinstance(r, dict)]

    def resend_pending(self) -> int:
        """Send every still-pending request again, oldest first (the same
        ids: the client replaces, never duplicates). Returns how many."""
        with self._lock:
            requests = [e[3] for e in self._pending.values()]
        for request in requests:
            self._send(request)
        return len(requests)

    def resolve(self, cid: str, approve: bool) -> None:
        with self._lock:
            entry = self._pending.get(cid)
        if entry is None:
            return  # unknown/expired id — ignore
        ev, box = entry[0], entry[1]
        box[0] = bool(approve)
        ev.set()

    def deny_all(self, owner: Any = _turn_owner.ANY) -> None:
        """Deny the pending gates — every one, or only ``owner``'s (``None`` =
        the unowned ones): Stop on one seat never answers another's gate."""
        with self._lock:
            ids = [cid for cid, e in self._pending.items() if _turn_owner.matches(e[2], owner)]
            entries = [self._pending.pop(cid) for cid in ids]
        for entry in entries:
            ev, box = entry[0], entry[1]
            box[0] = False
            ev.set()
