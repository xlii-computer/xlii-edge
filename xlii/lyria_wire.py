"""The Lyria novelty/tool widget's wire (proposals/quentin-seat.md §3, §6; speak-easy #65).

Lyria is a tool of its own with a widget of its own in ``quentin``'s chat
(never a radio playlist add; nothing made ever joins a playlist by itself).

Wire protocol (:mod:`xlii.widget_wire`, key ``"lyria": 1``, seat ``quentin`` only):

- ``{"lyria": 1, "cmd": "hello"}``
  → ``{"lyria": 1, "ack": "hello", "seat": "quentin", "can": ["preview", "make", "caps"], "caps": {...}}``
- ``{"lyria": 1, "cmd": "caps", "id": "…"}``
  → current daily USD & Cannon Credit caps and today's spend (read-only).
- ``{"lyria": 1, "cmd": "preview", "id": "…", "kind": "clip"|"track", "prompt": "…", "model": "", "image": ""}``
  → checks DARK and Quentin's daily dollar cap, renders the exact card-code price
    and preview (``gemini_music.price_usd`` / ``preview_line``), mints a single-use
    token bound to that exact ``/play`` line, and returns ``{token, usd, preview, line}``.
- ``{"lyria": 1, "cmd": "make", "id": "…", "token": "<token from preview>"}``
  → consumes the single-use preview token (proving the owner saw the card's price
    and said yes), re-checks DARK and Quentin's daily cap BEFORE sending, runs
    ``gemini-music`` into a NEW ``.mp3`` on ``quentin``'s desk (``music/``), and
    records the spend in ``<config>/quentin/ledger/_widget.jsonl`` (film ``""``).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Optional

from xlii.widget_wire import no

PROTO = 1
SEATS = frozenset({"quentin"})
CAN = ["preview", "make", "caps"]
MAKE_WAIT_S = 160.0
PREVIEW_TTL_S = 600.0
MAX_PENDING = 64
PROMPT_MAX = 4000
ID_MAX = 40
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_PENDING_FILE = "lyria_pending.json"
_PENDING_LOCK = ".lyria_pending.lock"


def _pending_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "quentin" / _PENDING_FILE


@contextlib.contextmanager
def _pending_lock():
    path = _pending_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    fd = os.open(path.parent / _PENDING_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield path
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _load_pending(path: Path, now: float) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        k: v
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, dict) and float(v.get("exp") or 0.0) > now
    }


def _save_pending(path: Path, data: dict[str, dict[str, Any]]) -> None:
    from xlii.atomicio import write_text_atomic

    items = sorted(data.items(), key=lambda kv: float(kv[1].get("exp") or 0.0))[-MAX_PENDING:]
    write_text_atomic(path, json.dumps(dict(items), indent=1) + "\n")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())[:limit]


def _music_dest(prompt: str, kind: str, now: float) -> Path:
    from xlii.agent_desk import agent_desk_root

    music_dir = agent_desk_root("quentin") / "music"
    music_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    slug = _SLUG_RE.sub("-", prompt.lower()).strip("-")[:32] or kind
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    suffix = secrets.token_hex(3)
    return music_dir / f"{slug}-{stamp}-{suffix}.mp3"


def _caps_payload(cfg: Any) -> dict[str, Any]:
    from xlii.brain_budget import seat_stop_caps
    from xlii.quentin_spend import daily_spend

    caps = seat_stop_caps(cfg, "quentin")
    spent = daily_spend("quentin")
    return {
        "day": spent.day,
        "spent_usd": spent.total_usd,
        "spent_credits": spent.credits,
        "cap_usd": caps.day_usd if caps else None,
        "cap_credits": caps.credits_day if caps else None,
        "stop": bool(caps is not None),
    }


def _play_gemini_music(action_id: str, params: dict[str, Any]) -> tuple[bool, str]:
    from xlii.plugin import Plugin
    from xlii.plugin_call import invoke_action

    plugin = Plugin(id="gemini-music")
    try:
        from xlii.vault import env_for_plugins

        env = env_for_plugins([plugin]) or None
    except Exception:  # noqa: BLE001
        env = None
    result = invoke_action(
        "gemini-music",
        plugin.read_raw(),
        action_id,
        params,
        seat="owner",
        env=env,
        owner_approved=True,
    )
    body = (result.body or "").strip()
    if result.error:
        return False, body or str(result.error)
    return True, body


def run(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """Answer one Lyria widget wire ask by code (never a seat model turn)."""
    from xlii.config import GlobalConfig
    from xlii.instrument_run import format_play_line
    from xlii.instrument_scripts import gemini_music as gm
    from xlii.power import house_is_dark
    from xlii.quentin_spend import CapRefusal, check_daily_cap, record_play_spend

    cmd = _text(ask.get("cmd"), 20).lower()
    rid = _text(ask.get("id"), ID_MAX)
    if seat not in SEATS:
        return no("lyria", cmd, rid, "wrong-seat", "Lyria widget runs only in quentin's chat."), "wrong-seat"
    if ask.get("lyria") != PROTO:
        return no("lyria", cmd, rid, "bad-proto", "Unsupported lyria wire version."), "bad-proto"

    cfg = GlobalConfig.load()

    if cmd == "hello":
        doc: dict[str, Any] = {
            "lyria": PROTO,
            "ack": "hello",
            "seat": seat,
            "can": list(CAN),
            "caps": _caps_payload(cfg),
        }
        if rid:
            doc["id"] = rid
        return doc, "hello"

    if cmd == "caps":
        doc = {"lyria": PROTO, "ack": "caps", "caps": _caps_payload(cfg)}
        if rid:
            doc["id"] = rid
        return doc, "caps"

    if cmd == "preview":
        if house_is_dark():
            return no("lyria", cmd, rid, "dark", "House is DARK — Lyria music is paused."), "preview dark"
        kind = _text(ask.get("kind"), 12).lower() or "clip"
        if kind not in ("clip", "track"):
            return no("lyria", cmd, rid, "bad-kind", "kind must be 'clip' or 'track'."), "preview bad-kind"
        prompt = _text(ask.get("prompt"), PROMPT_MAX)
        if not prompt:
            return no("lyria", cmd, rid, "bad-prompt", "prompt is required."), "preview bad-prompt"
        model = _text(ask.get("model"), 64)
        image = _text(ask.get("image"), 260)
        action_id = "generate-clip" if kind == "clip" else "generate-track"
        now = time.time()
        dest = _music_dest(prompt, kind, now)
        params: dict[str, Any] = {"prompt": prompt, "output": str(dest)}
        if model:
            params["model"] = model
        if image:
            params["image"] = image
        why = gm.check_params(action_id, params)
        if why:
            return no("lyria", cmd, rid, "invalid", why), "preview invalid"
        usd = gm.price_usd(action_id, params)
        if usd is None:
            return no("lyria", cmd, rid, "unpriced", "Could not price this Lyria request."), "preview unpriced"
        try:
            check_daily_cap(cfg, add_usd=usd, seat="quentin", now=now)
        except CapRefusal as e:
            return no("lyria", cmd, rid, "capped", str(e)), "preview capped"
        preview = gm.preview_line(action_id, params)
        line = format_play_line("gemini-music", [(action_id, params)])
        token = secrets.token_urlsafe(18)
        with _pending_lock() as path:
            pending = _load_pending(path, now)
            pending[token] = {
                "action_id": action_id,
                "params": params,
                "usd": usd,
                "line": line,
                "thread": str(thread or ""),
                "exp": round(now + PREVIEW_TTL_S, 3),
            }
            _save_pending(path, pending)
        doc = {
            "lyria": PROTO,
            "ack": "preview",
            "token": token,
            "usd": usd,
            "preview": preview,
            "line": line,
            "caps": _caps_payload(cfg),
        }
        if rid:
            doc["id"] = rid
        return doc, f"preview {kind} ${usd:.2f}"

    if cmd == "make":
        token = _text(ask.get("token"), 80)
        if not token:
            return no(
                "lyria",
                cmd,
                rid,
                "needs-preview",
                "Preview the price first and confirm with its token before making a track.",
            ), "make missing-token"
        if house_is_dark():
            return no("lyria", cmd, rid, "dark", "House is DARK — Lyria music is paused."), "make dark"
        now = time.time()
        entry: Optional[dict[str, Any]] = None
        with _pending_lock() as path:
            pending = _load_pending(path, now)
            entry = pending.pop(token, None)
            _save_pending(path, pending)
        if entry is None:
            return no(
                "lyria",
                cmd,
                rid,
                "expired",
                "That preview expired or was already used — preview again to confirm.",
            ), "make expired"
        usd = float(entry.get("usd") or 0.0)
        action_id = str(entry.get("action_id") or "")
        params = dict(entry.get("params") or {})
        line = str(entry.get("line") or "")
        try:
            check_daily_cap(cfg, add_usd=usd, seat="quentin", now=now)
        except CapRefusal as e:
            return no("lyria", cmd, rid, "capped", str(e)), "make capped"
        ok, answer = _play_gemini_music(action_id, params)
        if not ok:
            return no("lyria", cmd, rid, "failed", answer[:300]), "make failed"
        record_play_spend(line, film="", seat="quentin", step="lyria-widget", usd=usd, credits=0, now=now)
        doc = {
            "lyria": PROTO,
            "ack": "make",
            "usd": usd,
            "path": str(params.get("output") or ""),
            "line": answer[:600],
            "caps": _caps_payload(cfg),
        }
        if rid:
            doc["id"] = rid
        return doc, f"make {action_id} ${usd:.2f}"

    return no("lyria", cmd, rid, "unknown-cmd", f"Unknown lyria command {cmd!r}."), f"unknown {cmd or 'ask'}"


__all__ = ["CAN", "MAKE_WAIT_S", "PROTO", "SEATS", "run"]
