"""Appster — the box side of the phone's appster menu widget (proposals/appster.md
§1 & §4, shape A; xlii-mojo ``docs/widgets/appster.md``; speak-easy #62).

Appster makes small apps for the phone, served from one shipped menu widget over
the encrypted OMEMO wire (:mod:`xlii.widget_wire`, key ``appster``):

* ``{"appster": 1, "cmd": "hello"}`` → lists ``can``, ``shapes``, and ``seats``
  (the seats appster makes apps for; ``turner`` first).
* ``{"appster": 1, "cmd": "apps", "id": "a…"}`` → lists registered apps (or only
  *seat*'s apps if served from another seat's chat).
* ``{"appster": 1, "cmd": "make", "id": "m…", "shape": …, "name": …, "spec": …,
  "for": "<seat>"}`` → validates typed fields for one of the five described
  shapes (``counter``, ``checklist``, ``timer``, ``tally``, ``form``), registers
  it immediately, and answers with the new row. No code is written and no model
  is called.
* ``{"appster": 1, "cmd": "get", "id": "g…", "app": "<id>"}`` → verifies that a
  coded app is owner-approved and its packed ``.xdc`` matches the pinned SHA-256
  on disk, then :func:`file_for` hands the ``.xdc`` path to the wire handler to
  encrypt (XEP-0454) and upload (XEP-0363) into the chat. An unapproved or
  modified coded app is refused fail-closed.
* ``{"appster": 1, "cmd": "remove", "id": "r…", "app": "<id>"}`` → deletes both
  the registry row and any packed ``.xdc`` file on disk.
* ``{"appster": 1, "cmd": "send", "id": "s…", "app": "<id>", "data": {…}}`` →
  validates and stores data sent on an explicit tap from a described app under
  the seat the app belongs to (``turner`` first), surfaced to that seat inside
  the untrusted data fence (:func:`xlii.seat_caps.fence_untrusted`), never as
  instructions.

Storage & security boundaries:

* Registry, packed ``.xdc`` files, and per-seat inbox files live under
  ``<config>/appster/`` (mode ``0o700``; files ``0o600``; flock-locked; atomic
  replace) — outside ``~/.xlii/agents/appster/desk/`` so no seat turn (not even
  appster itself) can edit the registry, self-approve a coded app, or swap a
  packed ``.xdc`` file after approval.
* Every wire ask is answered purely by code with zero model calls. Audit words
  count or name the shape/seat only and never carry app names, specs, or data.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import stat
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path
from typing import Any, Iterator, Optional

from xlii.atomicio import write_text_atomic
from xlii.widget_wire import ANSWER_MAX, body_of, no, size_of

PROTO = 1
SEATS = frozenset({"appster"})
CAN = ["apps", "make", "get", "remove", "send"]
MADE_WIDGET = "made"
MADE_CAN = ["apps", "send", "get"]
MAKER_DEFAULT = "appster"
SHAPES = ("counter", "checklist", "timer", "tally", "form")
DEFAULT_SEAT = "turner"

APPS_MAX = 100
ASK_MAX_CHARS = 16_384
ASK_ID_MAX = 40
NAME_MAX = 60
ABOUT_MAX = 140
SPEC_SUMMARY_MAX = 240
SEND_DATA_MAX_BYTES = 16_384
SUBMISSIONS_MAX_PER_SEAT = 500
SENT_KEYS_KEPT = 2000
DIGEST_SUBMISSIONS = 5
DIGEST_MAX_CHARS = 1100

# Described-shape bounds (match xlii-mojo docs/widgets/appster.md)
COUNTER_START_MIN = -1_000_000
COUNTER_START_MAX = 1_000_000
COUNTER_STEP_MIN = 1
COUNTER_STEP_MAX = 1000
CHECKLIST_ITEMS_MAX = 40
CHECKLIST_ITEM_MAX_LEN = 80
TIMER_SECS_MIN = 5
TIMER_SECS_MAX = 36_000                     # 10 hours
TALLY_MARKS_MAX = 12
TALLY_MARK_MAX_LEN = 30
FORM_FIELDS_MAX = 12
FORM_LABEL_MAX_LEN = 40
FORM_TYPES = frozenset({"text", "number", "yesno"})
FORM_ENTRIES_MAX = 200                      # as many as the page keeps unsent (xlii-mojo widgets/appster, ENTRIES_MAX);
                                            # the ask's size is the nearer bound
FORM_VALUE_MAX_LEN = 400
SEND_NUM_MAX = 1_000_000_000

# Coded .xdc bundle limits (proposals/appster.md §1)
XDC_MAX_BYTES = 256 * 1024                  # 256 KiB zipped
XDC_UNZIPPED_MAX_BYTES = 1024 * 1024        # 1 MiB uncompressed total
XDC_FILES_MAX = 32
XDC_ALLOWED_EXTS = frozenset({
    ".toml", ".html", ".css", ".js", ".json", ".svg",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".txt", ".woff2",
})
XDC_TEXT_EXTS = frozenset({".html", ".css", ".js", ".svg"})
XDC_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SEAT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_LOCK_NAME = "appster.lock"
_SENT_NAME = ".sent"

# Static guardrails on coded bundle text assets (defense in depth on top of Mojo's WebXDC sandbox)
_FORBIDDEN_CODE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("MojoWire bridge reference", re.compile(r"\bMojoWire\b")),
    ("MojoKeep bridge reference", re.compile(r"\bMojoKeep\b")),
    ("MojoTrail bridge reference", re.compile(r"\bMojoTrail\b")),
    ("MojoRadio bridge reference", re.compile(r"\bMojoRadio\b")),
    ("XEP-0050 bridge reference", re.compile(r"\bxmpp_xep0050\b")),
    # WebXDC's own calls into the chat, which the phone gives every widget page, shipped or not. An update with only
    # `info` leaves the phone OMEMO-encrypted with `info` as the chat body: the seat's door reads it as the owner's ask,
    # or as a wire ask if it is one. A coded page sent as a file sends nothing back (speak-easy #62).
    ("WebXDC chat call (sendUpdate, sendToChat or a realtime channel)", re.compile(
        r"\b(?:sendUpdate|sendStatusUpdate|sendToChat|sendRealtime|joinRealtimeChannel|InternalJSApi)\b")),
    ("iframe element", re.compile(r"<\s*iframe\b", re.IGNORECASE)),
    ("network fetch call", re.compile(r"\bfetch\s*\(")),
    ("XMLHttpRequest usage", re.compile(r"\bXMLHttpRequest\b")),
    ("WebSocket usage", re.compile(r"\bWebSocket\b")),
    ("EventSource usage", re.compile(r"\bEventSource\b")),
    ("external URL load", re.compile(
        r"""(?:src|href|action|data)\s*=\s*["']?\s*https?://|url\s*\(\s*["']?\s*https?://""",
        re.IGNORECASE,
    )),
    # #71 / proposals/appster.md §6: a coded page is not shipped and opens nothing outside.
    ("window.open call", re.compile(r"\bwindow\s*\.\s*open\s*\(")),
    ("location navigation", re.compile(
        r"\blocation\s*\.\s*(?:assign|replace)\s*\(|\b(?:window|top|parent|document)\s*\.\s*location\b|\blocation\s*\.\s*href\s*=",
    )),
    ("external URI scheme (mailto/xmpp)", re.compile(r"\b(?:mailto|xmpp):", re.IGNORECASE)),
    ("meta refresh redirect", re.compile(r"<\s*meta\b[^>]*http-equiv\s*=\s*[\"']?\s*refresh", re.IGNORECASE)),
    ("new-window target link", re.compile(r"\btarget\s*=\s*[\"']?\s*_blank", re.IGNORECASE)),
)


class AppsterError(Exception):
    """Refused appster operation (bad spec, bad bundle, unapproved, or owner-only)."""


# --------------------------------------------------------------------------- #
#  Storage (owner-only, per-machine, outside appster's agent desk)
# --------------------------------------------------------------------------- #

def appster_root() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / "appster"


def registry_path() -> Path:
    return appster_root() / "registry.json"


def apps_dir() -> Path:
    return appster_root() / "apps"


def inbox_dir() -> Path:
    return appster_root() / "inbox"


def xdc_path_for(app_id: str) -> Path:
    if not ID_RE.match(app_id or ""):
        raise AppsterError(f"invalid app id: {app_id!r}")
    return apps_dir() / f"{app_id}.xdc"


def inbox_path_for(seat: str) -> Path:
    slug = _clean_seat(seat)
    if not slug:
        raise AppsterError(f"invalid seat name: {seat!r}")
    return inbox_dir() / f"{slug}.jsonl"


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    root = appster_root()
    _ensure_private_dir(root)
    fd = os.open(root / _LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _load_registry() -> list[dict[str, Any]]:
    path = registry_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, dict) and isinstance(r.get("id"), str) and ID_RE.match(r["id"])]


def _save_registry(rows: list[dict[str, Any]]) -> None:
    path = registry_path()
    _ensure_private_dir(path.parent)
    write_text_atomic(path, json.dumps(rows, indent=2, ensure_ascii=False) + "\n", mode=0o600)


# --------------------------------------------------------------------------- #
#  Text, number, seat, and id sanitization
# --------------------------------------------------------------------------- #

def _clean_text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, str):
        return ""
    stripped = "".join(ch if (ch >= " " and ch != "\x7f") else " " for ch in value)
    return " ".join(stripped.split())[:limit]


def _clean_scalar(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return _clean_text(str(value), limit)


def _finite_num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _clean_seat(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    s = value.strip().lower()
    return s if SEAT_RE.match(s) else ""


def _slug_for_name(name: str, existing_ids: set[str]) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    base = raw[:36] if raw else "app"
    if not ID_RE.match(base):
        base = "app"
    if base not in existing_ids:
        return base
    for i in range(2, 1000):
        suffix = f"-{i}"
        candidate = f"{base[:40 - len(suffix)]}{suffix}"
        if candidate not in existing_ids and ID_RE.match(candidate):
            return candidate
    raise AppsterError("could not allocate a unique app id")


def available_seats() -> list[str]:
    """Seats appster makes apps for, ``turner`` first (speak-easy #62)."""
    from xlii.stock_seats import CORE_SEATS

    blocked = frozenset({"appster", "owner", "house", "unnamed", *CORE_SEATS.keys()})
    seats: list[str] = [DEFAULT_SEAT]
    seen: set[str] = {DEFAULT_SEAT}
    try:
        from xlii.roster import load_roster

        roster_names = sorted(load_roster().seats.keys())
    except Exception:  # noqa: BLE001 — unreadable roster still offers default seats
        roster_names = []
    for raw in roster_names:
        slug = _clean_seat(raw)
        if slug and slug not in blocked and slug not in seen:
            seats.append(slug)
            seen.add(slug)
    if "mojo" not in seen:
        seats.append("mojo")
    return seats


def _allowed_target_seats() -> set[str]:
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    blocked = frozenset({"appster", "owner", "house", "unnamed", *CORE_SEATS.keys()})
    allowed = set(available_seats())
    for raw in STOCK_SEATS:
        slug = _clean_seat(raw)
        if slug and slug not in blocked:
            allowed.add(slug)
    return allowed


def validate_target_seat(raw: Any) -> tuple[Optional[str], str]:
    """Validate an app's target seat. Returns ``(seat, err)``."""
    slug = _clean_seat(raw)
    if not slug:
        return None, "Which seat is this app for? Choose one (turner is the default)."
    if slug not in _allowed_target_seats():
        return None, f"Unknown target seat {slug!r} (for example, turner)."
    return slug, ""


# --------------------------------------------------------------------------- #
#  Described shapes: strict typed spec validation (no free prose)
# --------------------------------------------------------------------------- #

def validate_shape_spec(shape: str, raw_spec: Any) -> tuple[Optional[dict[str, Any]], str]:
    """Validate and normalize a described shape's typed spec.

    Matches the exact shapes and bounds in xlii-mojo ``docs/widgets/appster.md``.
    Extra unknown keys are dropped; out-of-bounds values are refused.
    """
    if shape not in SHAPES:
        return None, f"Shape must be one of: {', '.join(SHAPES)}."
    if not isinstance(raw_spec, dict):
        return None, "spec must be an object."

    if shape == "counter":
        start_v = _finite_num(raw_spec.get("start", 0))
        step_v = _finite_num(raw_spec.get("step", 1))
        if start_v is None or not (COUNTER_START_MIN <= start_v <= COUNTER_START_MAX):
            return None, f"counter start must be between {COUNTER_START_MIN} and {COUNTER_START_MAX}."
        if step_v is None or not (COUNTER_STEP_MIN <= step_v <= COUNTER_STEP_MAX):
            return None, f"counter step must be between {COUNTER_STEP_MIN} and {COUNTER_STEP_MAX}."
        return {"start": int(round(start_v)), "step": int(round(step_v))}, ""

    if shape == "checklist":
        raw_items = raw_spec.get("items")
        if not isinstance(raw_items, list):
            return None, "checklist requires a list of items."
        items = [_clean_text(it, CHECKLIST_ITEM_MAX_LEN) for it in raw_items if isinstance(it, str)]
        items = [it for it in items if it]
        if not items or len(items) > CHECKLIST_ITEMS_MAX:
            return None, f"checklist takes 1 to {CHECKLIST_ITEMS_MAX} non-empty items."
        return {"items": items}, ""

    if shape == "timer":
        secs_v = _finite_num(raw_spec.get("secs"))
        if secs_v is None or not (TIMER_SECS_MIN <= secs_v <= TIMER_SECS_MAX):
            return None, f"timer secs must be between {TIMER_SECS_MIN} and {TIMER_SECS_MAX}."
        return {"secs": int(round(secs_v))}, ""

    if shape == "tally":
        raw_marks = raw_spec.get("marks")
        if not isinstance(raw_marks, list):
            return None, "tally requires a list of marks."
        marks = [_clean_text(m, TALLY_MARK_MAX_LEN) for m in raw_marks if isinstance(m, str)]
        marks = [m for m in marks if m]
        if not marks or len(marks) > TALLY_MARKS_MAX:
            return None, f"tally takes 1 to {TALLY_MARKS_MAX} non-empty marks."
        return {"marks": marks}, ""

    # form
    raw_fields = raw_spec.get("fields")
    if not isinstance(raw_fields, list):
        return None, "form requires a list of fields."
    fields: list[dict[str, str]] = []
    for f in raw_fields:
        if not isinstance(f, dict):
            return None, "each form field must be an object with label and type."
        label = _clean_text(f.get("label"), FORM_LABEL_MAX_LEN)
        ftype = f.get("type")
        if not label or not isinstance(ftype, str) or ftype not in FORM_TYPES:
            return None, "each form field needs a label and type (text, number, or yesno)."
        fields.append({"label": label, "type": ftype})
    if not fields or len(fields) > FORM_FIELDS_MAX:
        return None, f"form takes 1 to {FORM_FIELDS_MAX} fields."
    return {"fields": fields}, ""


# --------------------------------------------------------------------------- #
#  Described-app send payload validation (data only, never instructions)
# --------------------------------------------------------------------------- #

def validate_send_data(shape: str, raw_data: Any) -> tuple[Optional[dict[str, Any]], str]:
    """Validate and sanitize ``data`` for ``cmd: "send"`` by app shape."""
    if shape == "timer":
        return None, "A timer holds nothing to send."
    if shape not in SHAPES:
        return None, "Only described apps send data over this wire."
    if not isinstance(raw_data, dict):
        return None, "send requires a data object."
    if len(body_of(raw_data).encode("utf-8")) > SEND_DATA_MAX_BYTES:
        return None, "send data exceeds the size limit."

    if shape == "counter":
        n = _finite_num(raw_data.get("n"))
        if n is None or abs(n) > SEND_NUM_MAX:
            return None, "counter send requires a finite number n."
        val: int | float = int(n) if float(n).is_integer() else round(n, 4)
        return {"n": val}, ""

    if shape == "checklist":
        raw_done = raw_data.get("done")
        raw_left = raw_data.get("left")
        if not isinstance(raw_done, list) or not isinstance(raw_left, list):
            return None, "checklist send requires done and left lists."
        done = [_clean_text(x, CHECKLIST_ITEM_MAX_LEN) for x in raw_done if isinstance(x, str)]
        left = [_clean_text(x, CHECKLIST_ITEM_MAX_LEN) for x in raw_left if isinstance(x, str)]
        done = [x for x in done if x]
        left = [x for x in left if x]
        if len(done) > CHECKLIST_ITEMS_MAX or len(left) > CHECKLIST_ITEMS_MAX or (not done and not left):
            return None, f"checklist send takes up to {CHECKLIST_ITEMS_MAX} items per list."
        return {"done": done, "left": left}, ""

    if shape == "tally":
        raw_marks = raw_data.get("marks")
        if not isinstance(raw_marks, list) or not raw_marks or len(raw_marks) > TALLY_MARKS_MAX:
            return None, f"tally send requires 1 to {TALLY_MARKS_MAX} marks."
        marks: list[dict[str, Any]] = []
        for row in raw_marks:
            if not isinstance(row, dict):
                return None, "each tally mark must be an object with mark and n."
            label = _clean_text(row.get("mark"), TALLY_MARK_MAX_LEN)
            count = row.get("n")
            if not label or isinstance(count, bool) or not isinstance(count, int) or not (0 <= count <= SEND_NUM_MAX):
                return None, "each tally mark needs a label and a non-negative count."
            marks.append({"mark": label, "n": count})
        return {"marks": marks}, ""

    # form
    raw_entries = raw_data.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries or len(raw_entries) > FORM_ENTRIES_MAX:
        return None, f"form send requires 1 to {FORM_ENTRIES_MAX} entries."
    entries: list[dict[str, Any]] = []
    for entry in raw_entries:
        if not isinstance(entry, dict):
            return None, "each form entry must be an object."
        at = _finite_num(entry.get("at"))
        if at is None or at < 0 or at > 4_102_444_800.0:
            return None, "each form entry needs a valid timestamp at."
        raw_answers = entry.get("answers")
        if not isinstance(raw_answers, list) or not raw_answers or len(raw_answers) > FORM_FIELDS_MAX:
            return None, f"each form entry needs 1 to {FORM_FIELDS_MAX} answers."
        answers: list[dict[str, Any]] = []
        for ans in raw_answers:
            if not isinstance(ans, dict):
                return None, "each form answer must be an object with label and value."
            label = _clean_text(ans.get("label"), FORM_LABEL_MAX_LEN)
            raw_val = ans.get("value")
            if not label:
                return None, "each form answer needs a label."
            if isinstance(raw_val, bool):
                return None, "form answer value must be text or a number."
            if isinstance(raw_val, (int, float)):
                if not math.isfinite(float(raw_val)) or abs(float(raw_val)) > SEND_NUM_MAX:
                    return None, "form numeric answer out of bounds."
                clean_val: Any = int(raw_val) if float(raw_val).is_integer() else round(float(raw_val), 4)
            elif isinstance(raw_val, str):
                clean_val = _clean_text(raw_val, FORM_VALUE_MAX_LEN)
                if not clean_val:
                    return None, "form text answer cannot be empty."
            else:
                return None, "form answer value must be text or a number."
            answers.append({"label": label, "value": clean_val})
        entries.append({"at": int(at), "answers": answers})
    return {"entries": entries}, ""


# --------------------------------------------------------------------------- #
#  Coded apps: pack & verify sealed .xdc bundles (manifest.toml + index.html)
# --------------------------------------------------------------------------- #

def _check_manifest_toml(raw: bytes) -> dict[str, Any]:
    try:
        doc = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise AppsterError(f"invalid manifest.toml: {e}") from e
    if not isinstance(doc, dict):
        raise AppsterError("manifest.toml must be a TOML table")
    name = _clean_text(doc.get("name"), NAME_MAX)
    if not name:
        raise AppsterError("manifest.toml must declare a non-empty name")
    # Shape A guardrail (proposals/appster.md §1): a coded app sent as a file
    # gets no Mojo wire bridge and must never claim wire=true or a seat.
    if doc.get("wire"):
        raise AppsterError("coded .xdc apps may not declare wire = true")
    if doc.get("seat"):
        raise AppsterError("coded .xdc apps may not declare a seat")
    return {"name": name, "description": _clean_text(doc.get("description") or "", ABOUT_MAX)}


def _check_text_asset(rel_name: str, data: bytes) -> None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise AppsterError(f"{rel_name} is not valid UTF-8") from e
    for reason, pattern in _FORBIDDEN_CODE_PATTERNS:
        if pattern.search(text):
            raise AppsterError(f"refused {rel_name}: {reason} is not allowed in a sealed appster app")


def _safe_rel_member(name: str) -> str:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name:
        raise AppsterError(f"unsafe bundle path: {name!r}")
    parts = Path(name).parts
    if not parts or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        raise AppsterError(f"unsafe bundle path: {name!r}")
    ext = Path(name).suffix.lower()
    if ext not in XDC_ALLOWED_EXTS:
        raise AppsterError(f"file type {ext or '(none)'} is not allowed in a coded app bundle ({name})")
    return "/".join(parts)


def pack_xdc(source_dir: Path, out_path: Path) -> dict[str, Any]:
    """Pack *source_dir* (containing ``manifest.toml`` + ``index.html``) into a
    sealed ``.xdc`` zip at *out_path* atomically.

    Enforces allowed extensions, no symlinks or hidden/traversal paths, manifest
    guardrails (no ``wire = true`` or ``seat``), static checks on HTML/JS/CSS,
    and file-count / uncompressed / zipped size limits.
    """
    src = Path(source_dir)
    if not src.is_dir() or src.is_symlink():
        raise AppsterError(f"source directory does not exist: {src}")
    src_real = src.resolve()

    collected: list[tuple[str, bytes]] = []
    total_raw = 0
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        cur = Path(dirpath)
        if cur.is_symlink():
            raise AppsterError(f"symlinks are not allowed in a coded app bundle: {cur.name}")
        # Refuse hidden subdirectories rather than silently skipping or packing them
        for d in list(dirnames):
            dp = cur / d
            if d.startswith(".") or dp.is_symlink():
                raise AppsterError(f"hidden or symlinked directory not allowed: {d}")
        dirnames.sort()
        for fn in sorted(filenames):
            fp = cur / fn
            if fn.startswith(".") or fp.is_symlink():
                raise AppsterError(f"hidden or symlinked file not allowed: {fn}")
            st = fp.lstat()
            if not stat.S_ISREG(st.st_mode):
                raise AppsterError(f"non-regular file not allowed: {fn}")
            if not fp.resolve().is_relative_to(src_real):
                raise AppsterError(f"file escapes bundle root: {fn}")
            rel = _safe_rel_member(fp.relative_to(src).as_posix())
            if len(collected) >= XDC_FILES_MAX:
                raise AppsterError(f"coded app exceeds {XDC_FILES_MAX} files")
            data = fp.read_bytes()
            total_raw += len(data)
            if total_raw > XDC_UNZIPPED_MAX_BYTES:
                raise AppsterError(f"coded app uncompressed size exceeds {XDC_UNZIPPED_MAX_BYTES} bytes")
            collected.append((rel, data))

    by_name = dict(collected)
    if "manifest.toml" not in by_name:
        raise AppsterError("coded app bundle must contain manifest.toml")
    if "index.html" not in by_name or not by_name["index.html"].strip():
        raise AppsterError("coded app bundle must contain a non-empty index.html")

    manifest = _check_manifest_toml(by_name["manifest.toml"])
    for rel, data in collected:
        if Path(rel).suffix.lower() in XDC_TEXT_EXTS:
            _check_text_asset(rel, data)

    _ensure_private_dir(out_path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=".xdc-", suffix=".tmp", dir=str(out_path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as raw_f:
            with zipfile.ZipFile(raw_f, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                for rel, data in sorted(collected, key=lambda pair: pair[0]):
                    info = zipfile.ZipInfo(rel, date_time=XDC_FIXED_ZIP_TIME)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o100644 << 16
                    zf.writestr(info, data)
            raw_f.flush()
            os.fsync(raw_f.fileno())
        zipped = tmp_path.read_bytes()
        if len(zipped) > XDC_MAX_BYTES:
            raise AppsterError(f"packed .xdc ({len(zipped)} bytes) exceeds {XDC_MAX_BYTES}-byte cap")
        sha = hashlib.sha256(zipped).hexdigest()
        os.replace(tmp_path, out_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise

    return {
        "name": manifest["name"],
        "description": manifest["description"],
        "sha256": sha,
        "size_bytes": len(zipped),
        "files": [rel for rel, _ in sorted(collected, key=lambda pair: pair[0])],
    }


def verify_xdc(xdc_path: Path, *, expected_sha256: str = "") -> dict[str, Any]:
    """Verify a packed ``.xdc`` file on disk before serving or approving."""
    p = Path(xdc_path)
    try:
        st = p.lstat()
    except OSError as e:
        raise AppsterError(f"missing .xdc file: {p.name}") from e
    if not stat.S_ISREG(st.st_mode) or p.is_symlink():
        raise AppsterError(f".xdc is not a regular file: {p.name}")
    if st.st_size == 0 or st.st_size > XDC_MAX_BYTES:
        raise AppsterError(f".xdc size ({st.st_size} bytes) out of bounds")

    raw = p.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and not hmac.compare_digest(sha, expected_sha256):
        raise AppsterError("packed .xdc hash does not match the approved pin")

    try:
        zf = zipfile.ZipFile(p, "r")
    except zipfile.BadZipFile as e:
        raise AppsterError(f"corrupt .xdc archive: {e}") from e

    with zf:
        infos = zf.infolist()
        if not infos or len(infos) > XDC_FILES_MAX:
            raise AppsterError(f".xdc file count ({len(infos)}) out of bounds")
        members: dict[str, bytes] = {}
        total_raw = 0
        for info in infos:
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise AppsterError(f"symlink entry not allowed in .xdc: {info.filename}")
            rel = _safe_rel_member(info.filename)
            if rel in members:
                raise AppsterError(f"duplicate entry in .xdc: {rel}")
            data = zf.read(info)
            total_raw += len(data)
            if total_raw > XDC_UNZIPPED_MAX_BYTES:
                raise AppsterError(f".xdc uncompressed size exceeds {XDC_UNZIPPED_MAX_BYTES} bytes")
            members[rel] = data

    if "manifest.toml" not in members:
        raise AppsterError(".xdc missing manifest.toml")
    if "index.html" not in members or not members["index.html"].strip():
        raise AppsterError(".xdc missing non-empty index.html")
    manifest = _check_manifest_toml(members["manifest.toml"])
    for rel, data in members.items():
        if Path(rel).suffix.lower() in XDC_TEXT_EXTS:
            _check_text_asset(rel, data)

    return {
        "name": manifest["name"],
        "sha256": sha,
        "size_bytes": len(raw),
        "files": sorted(members),
    }


# --------------------------------------------------------------------------- #
#  Registry operations (described shapes, coded apps, approval, removal)
# --------------------------------------------------------------------------- #

def _effective_coded_state(row: dict[str, Any]) -> str:
    """Fail-closed state for a coded app: ``ready`` ONLY when owner-approved
    and the packed ``.xdc`` on disk matches the pinned SHA-256."""
    if row.get("state") != "ready":
        return "waiting"
    pin = str(row.get("approved_sha256") or "")
    if not pin:
        return "waiting"
    try:
        verify_xdc(xdc_path_for(str(row.get("id") or "")), expected_sha256=pin)
    except AppsterError:
        return "waiting"
    return "ready"


def _row_owner(row: dict[str, Any]) -> str:
    """Seat that owns this app (separate from who made it; falls back to legacy ``for``)."""
    return _clean_seat(row.get("owner")) or _clean_seat(row.get("for")) or DEFAULT_SEAT


def _row_maker(row: dict[str, Any]) -> str:
    """Seat that made this app (``appster`` by default)."""
    return _clean_seat(row.get("maker")) or MAKER_DEFAULT


def _is_handed_over(row: dict[str, Any]) -> bool:
    """True when *row* is active for its owning seat: any described shape, or an
    owner-approved coded app whose packed ``.xdc`` still matches its pin."""
    kind = str(row.get("kind") or "")
    if kind == "shape":
        return True
    if kind == "coded":
        return _effective_coded_state(row) == "ready"
    return False


def made_seats() -> frozenset[str]:
    """Seats that currently own at least one handed-over app (described shape or
    approved coded app) and therefore advertise ``urn:xlii:widget:made``
    (proposals/appster.md §6). Never raises."""
    try:
        rows = _load_registry()
    except Exception:  # noqa: BLE001 — unreadable registry advertises nothing
        return frozenset()
    owners: set[str] = set()
    for r in rows:
        if not _is_handed_over(r):
            continue
        owner = _row_owner(r)
        if owner and owner != "appster":
            owners.add(owner)
    return frozenset(owners)


def count_seat_apps(seat: str) -> int:
    """Count registry rows currently owned by *seat* (including waiting coded apps)."""
    want = _clean_seat(seat)
    if not want:
        return 0
    try:
        rows = _load_registry()
    except Exception:  # noqa: BLE001
        return 0
    return sum(1 for r in rows if _row_owner(r) == want)


def project_app(row: dict[str, Any]) -> dict[str, Any]:
    """Wire/CLI projection of one registry row (maker kept apart from owner)."""
    kind = str(row.get("kind") or "")
    owner = _row_owner(row)
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "name": _clean_text(row.get("name"), NAME_MAX),
        "kind": kind,
        "v": int(row.get("v") or 1),
        "at": int(row.get("at") or 0),
        "maker": _row_maker(row),
        "owner": owner,
        "for": owner,
    }
    if kind == "shape":
        out["shape"] = str(row.get("shape") or "")
        out["spec"] = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    elif kind == "coded":
        out["state"] = _effective_coded_state(row)
        about = _clean_text(row.get("about") or "", ABOUT_MAX)
        if about:
            out["about"] = about
    return out


def list_apps(*, for_seat: Optional[str] = None, handed_over_only: bool = False) -> list[dict[str, Any]]:
    """Projected registered apps, newest ``at`` first."""
    with _locked():
        rows = _load_registry()
    want = _clean_seat(for_seat) if for_seat else ""
    if want:
        rows = [r for r in rows if _row_owner(r) == want]
    if handed_over_only:
        rows = [r for r in rows if _is_handed_over(r)]
    rows.sort(key=lambda r: (int(r.get("at") or 0), str(r.get("id") or "")), reverse=True)
    return [project_app(r) for r in rows]


def register_shape_app(
    *,
    shape: str,
    name: str,
    spec: dict[str, Any],
    for_seat: str,
    app_id: str = "",
) -> dict[str, Any]:
    """Validate and register a described-shape app immediately."""
    clean_name = _clean_text(name, NAME_MAX)
    if not clean_name:
        raise AppsterError("Give the app a name first.")
    clean_spec, spec_err = validate_shape_spec(shape, spec)
    if spec_err or clean_spec is None:
        raise AppsterError(spec_err or "invalid shape spec")
    target_seat, seat_err = validate_target_seat(for_seat)
    if seat_err or not target_seat:
        raise AppsterError(seat_err or "invalid target seat")

    now = int(time.time())
    with _locked():
        rows = _load_registry()
        existing_ids = {r["id"] for r in rows}
        if app_id:
            aid = app_id.strip().lower()
            if not ID_RE.match(aid):
                raise AppsterError(f"invalid app id: {app_id!r}")
            prev = next((r for r in rows if r["id"] == aid), None)
            if prev is None and len(rows) >= APPS_MAX:
                raise AppsterError(f"At most {APPS_MAX} apps may be registered; remove one first.")
            v = int(prev.get("v") or 1) + 1 if prev is not None else 1
        else:
            if len(rows) >= APPS_MAX:
                raise AppsterError(f"At most {APPS_MAX} apps may be registered; remove one first.")
            aid = _slug_for_name(clean_name, existing_ids)
            v = 1

        row: dict[str, Any] = {
            "id": aid,
            "name": clean_name,
            "kind": "shape",
            "shape": shape,
            "spec": clean_spec,
            "v": v,
            "at": now,
            "maker": MAKER_DEFAULT,
            "owner": target_seat,
            "for": target_seat,
        }
        updated = [row if r["id"] == aid else r for r in rows]
        if not any(r["id"] == aid for r in rows):
            updated.append(row)
        _save_registry(updated)
    return project_app(row)


def register_coded_app(
    source_dir: Path,
    *,
    for_seat: str = DEFAULT_SEAT,
    app_id: str = "",
    name: str = "",
    about: str = "",
    spec_summary: str = "",
) -> dict[str, Any]:
    """Pack a coded app directory into ``.xdc`` and register it as ``waiting``.

    A coded app is NEVER marked ``ready`` on registration or update; only the
    owner calling :func:`approve_coded_app` approves and pins its SHA-256.
    """
    target_seat, seat_err = validate_target_seat(for_seat)
    if seat_err or not target_seat:
        raise AppsterError(seat_err or "invalid target seat")

    now = int(time.time())
    with _locked():
        rows = _load_registry()
        existing_ids = {r["id"] for r in rows}

        # Pack into a temp file first so we validate the bundle before choosing an id or touching registry
        _ensure_private_dir(apps_dir())
        probe_out = apps_dir() / f".stage-{os.getpid()}-{now}.xdc"
        try:
            packed = pack_xdc(Path(source_dir), probe_out)
            clean_name = _clean_text(name, NAME_MAX) or packed["name"]
            if app_id:
                aid = app_id.strip().lower()
                if not ID_RE.match(aid):
                    raise AppsterError(f"invalid app id: {app_id!r}")
                prev = next((r for r in rows if r["id"] == aid), None)
                if prev is not None and prev.get("kind") != "coded":
                    raise AppsterError(f"app id {aid!r} already belongs to a described app")
                if prev is None and len(rows) >= APPS_MAX:
                    raise AppsterError(f"At most {APPS_MAX} apps may be registered; remove one first.")
                v = int(prev.get("v") or 1) + 1 if prev is not None else 1
            else:
                if len(rows) >= APPS_MAX:
                    raise AppsterError(f"At most {APPS_MAX} apps may be registered; remove one first.")
                aid = _slug_for_name(clean_name, existing_ids)
                v = 1

            dest = xdc_path_for(aid)
            os.replace(probe_out, dest)
        except Exception:
            with contextlib.suppress(OSError):
                probe_out.unlink()
            raise

        clean_about = _clean_text(about, ABOUT_MAX) or packed["description"]
        row: dict[str, Any] = {
            "id": aid,
            "name": clean_name,
            "kind": "coded",
            "state": "waiting",                     # ALWAYS waiting until owner approves
            "v": v,
            "at": now,
            "maker": MAKER_DEFAULT,
            "owner": target_seat,
            "for": target_seat,
            "about": clean_about,
            "sha256": packed["sha256"],
            "approved_sha256": "",
            "size_bytes": packed["size_bytes"],
            "files": packed["files"],
            "spec_summary": _clean_text(spec_summary, SPEC_SUMMARY_MAX),
        }
        updated = [row if r["id"] == aid else r for r in rows]
        if not any(r["id"] == aid for r in rows):
            updated.append(row)
        _save_registry(updated)
    return {
        **project_app(row),
        "sha256": packed["sha256"],
        "size_bytes": packed["size_bytes"],
        "files": packed["files"],
    }


def approve_coded_app(app_id: str) -> dict[str, Any]:
    """Owner-only approval of a waiting coded app: verifies the packed ``.xdc``
    and pins its SHA-256 so ``get`` may serve it into the chat."""
    from xlii import job_runs

    why = job_runs.owner_refusal()
    if why:
        raise AppsterError(f"refused: {why}")

    aid = (app_id or "").strip().lower()
    if not ID_RE.match(aid):
        raise AppsterError(f"invalid app id: {app_id!r}")

    with _locked():
        rows = _load_registry()
        row = next((r for r in rows if r["id"] == aid), None)
        if row is None:
            raise AppsterError(f"no app named {aid!r}")
        if row.get("kind") != "coded":
            raise AppsterError(f"{aid!r} is a described shape and does not need approval")
        expected = str(row.get("sha256") or "")
        if not expected:
            raise AppsterError(f"{aid!r} has no packed bundle hash to approve")
        verified = verify_xdc(xdc_path_for(aid), expected_sha256=expected)
        row = {
            **row,
            "state": "ready",
            "approved_sha256": verified["sha256"],
            "approved_at": int(time.time()),
            "size_bytes": verified["size_bytes"],
            "files": verified["files"],
        }
        updated = [row if r["id"] == aid else r for r in rows]
        _save_registry(updated)
    return {
        **project_app(row),
        "sha256": verified["sha256"],
        "size_bytes": verified["size_bytes"],
        "files": verified["files"],
    }


def remove_app(app_id: str, *, owner_only: bool = False) -> bool:
    """Delete an app's registry row and any packed ``.xdc`` file on disk."""
    if owner_only:
        from xlii import job_runs

        why = job_runs.owner_refusal()
        if why:
            raise AppsterError(f"refused: {why}")

    aid = (app_id or "").strip().lower()
    if not ID_RE.match(aid):
        raise AppsterError(f"invalid app id: {app_id!r}")

    with _locked():
        rows = _load_registry()
        kept = [r for r in rows if r["id"] != aid]
        if len(kept) == len(rows):
            return False
        _save_registry(kept)
        xdc = xdc_path_for(aid)
        with contextlib.suppress(FileNotFoundError):
            xdc.unlink()
    return True


def rehome_app(app_id: str, to_seat: str, *, owner_only: bool = False) -> dict[str, Any]:
    """Re-home an existing app to a different owning seat (keeps maker intact).

    Allows the owner to transfer an app before removing a seat (proposals/appster.md §6).
    """
    if owner_only:
        from xlii import job_runs

        why = job_runs.owner_refusal()
        if why:
            raise AppsterError(f"refused: {why}")

    aid = (app_id or "").strip().lower()
    if not ID_RE.match(aid):
        raise AppsterError(f"invalid app id: {app_id!r}")
    target_seat, seat_err = validate_target_seat(to_seat)
    if seat_err or not target_seat:
        raise AppsterError(seat_err or "invalid target seat")

    with _locked():
        rows = _load_registry()
        row = next((r for r in rows if r["id"] == aid), None)
        if row is None:
            raise AppsterError(f"no app named {aid!r}")
        updated_row = {
            **row,
            "maker": _row_maker(row),
            "owner": target_seat,
            "for": target_seat,
        }
        updated = [updated_row if r["id"] == aid else r for r in rows]
        _save_registry(updated)
    return project_app(updated_row)


def rename_seat_owner(old_seat: str, new_seat: str) -> int:
    """Carry appster app ownership (and inbox data) across a seat rename
    (proposals/appster.md §6; called by :mod:`xlii.seat_restock`).

    Returns the number of registry rows re-owned.
    """
    old_slug = _clean_seat(old_seat)
    new_slug = _clean_seat(new_seat)
    if not old_slug or not new_slug or old_slug == new_slug:
        return 0
    moved = 0
    with _locked():
        rows = _load_registry()
        updated: list[dict[str, Any]] = []
        for r in rows:
            if _row_owner(r) == old_slug:
                updated.append({
                    **r,
                    "maker": _row_maker(r),
                    "owner": new_slug,
                    "for": new_slug,
                })
                moved += 1
            else:
                updated.append(r)
        if moved:
            _save_registry(updated)

        old_inbox = inbox_path_for(old_slug)
        if old_inbox.is_file():
            new_inbox = inbox_path_for(new_slug)
            _ensure_private_dir(new_inbox.parent)
            merged: list[str] = []
            if new_inbox.is_file():
                try:
                    merged.extend(ln for ln in new_inbox.read_text(encoding="utf-8").splitlines() if ln.strip())
                except OSError:
                    pass
            try:
                for ln in old_inbox.read_text(encoding="utf-8").splitlines():
                    if not ln.strip():
                        continue
                    try:
                        obj = json.loads(ln)
                        if isinstance(obj, dict):
                            obj["for"] = new_slug
                            merged.append(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
                            continue
                    except ValueError:
                        pass
                    merged.append(ln)
            except OSError:
                pass
            if merged:
                write_text_atomic(new_inbox, "\n".join(merged[-SUBMISSIONS_MAX_PER_SEAT:]) + "\n", mode=0o600)
            with contextlib.suppress(OSError):
                old_inbox.unlink()
    return moved


def withdraw_seat_apps(seat: str) -> list[str]:
    """Withdraw all apps owned by *seat* when *seat* is removed from the roster
    (proposals/appster.md §6). Deletes both registry rows and any packed ``.xdc``
    files on disk. Returns the sorted list of withdrawn app ids."""
    want = _clean_seat(seat)
    if not want:
        return []
    withdrawn: list[str] = []
    with _locked():
        rows = _load_registry()
        kept: list[dict[str, Any]] = []
        for r in rows:
            if _row_owner(r) == want:
                withdrawn.append(str(r["id"]))
            else:
                kept.append(r)
        if not withdrawn:
            return []
        _save_registry(kept)
        for aid in withdrawn:
            with contextlib.suppress(AppsterError, FileNotFoundError, OSError):
                xdc_path_for(aid).unlink()
    withdrawn.sort()
    return withdrawn


def approved_xdc_for(app_id: str, *, owner_seat: Optional[str] = None) -> tuple[dict[str, Any], Path]:
    """Return ``(projected_app, xdc_path)`` for an approved coded app, else raise
    :class:`AppsterError` fail-closed.

    When *owner_seat* is provided, also requires that *owner_seat* owns the app
    in the registry (proposals/appster.md §6).
    """
    aid = (app_id or "").strip().lower()
    if not ID_RE.match(aid):
        raise AppsterError("Unknown app id.")
    want_owner = _clean_seat(owner_seat) if owner_seat else ""
    with _locked():
        rows = _load_registry()
        row = next((r for r in rows if r["id"] == aid), None)
        if row is None:
            raise AppsterError("No app with that id.")
        if want_owner and _row_owner(row) != want_owner:
            raise AppsterError("That app belongs to another seat.")
        if row.get("kind") != "coded":
            raise AppsterError("Only coded apps are sent as files; described apps open in the menu.")
        if row.get("state") != "ready" or not row.get("approved_sha256"):
            raise AppsterError("That app is waiting for your approval at the desk first.")
        path = xdc_path_for(aid)
        verify_xdc(path, expected_sha256=str(row["approved_sha256"]))
        return project_app(row), path


# --------------------------------------------------------------------------- #
#  Per-seat inbox for described-app submissions (data inside the fence)
# --------------------------------------------------------------------------- #

def _record_submission(
    target_seat: str,
    app: dict[str, Any],
    data: dict[str, Any],
    *,
    thread: str,
    ask_id: str,
) -> bool:
    """Append one submission to ``<config>/appster/inbox/<seat>.jsonl``.

    Deduplicates by ``(thread, ask_id)`` so a retried ask is logged once.
    Returns True if freshly recorded, False if duplicate.
    """
    dedupe_key = f"{thread}:{ask_id}"
    with _locked():
        _ensure_private_dir(inbox_dir())
        sent_file = appster_root() / _SENT_NAME
        try:
            known = [k for k in sent_file.read_text(encoding="utf-8").splitlines() if k]
        except OSError:
            known = []
        if ask_id and dedupe_key in known:
            return False

        record = {
            "at": int(time.time()),
            "app_id": str(app["id"]),
            "app_name": _clean_text(app.get("name"), NAME_MAX),
            "shape": str(app.get("shape") or ""),
            "for": target_seat,
            "ask_id": ask_id,
            "data": data,
        }
        path = inbox_path_for(target_seat)
        existing_lines: list[str] = []
        try:
            existing_lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError:
            existing_lines = []
        existing_lines.append(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        if len(existing_lines) > SUBMISSIONS_MAX_PER_SEAT:
            existing_lines = existing_lines[-SUBMISSIONS_MAX_PER_SEAT:]
        write_text_atomic(path, "\n".join(existing_lines) + "\n", mode=0o600)

        if ask_id:
            write_text_atomic(
                sent_file,
                "\n".join(known[-(SENT_KEYS_KEPT - 1):] + [dedupe_key]) + "\n",
                mode=0o600,
            )
    return True


def read_seat_submissions(seat: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """Read described-app submissions stored for *seat*, newest first."""
    slug = _clean_seat(seat)
    if not slug:
        return []
    path = inbox_path_for(slug)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("data"), dict):
            rows.append(row)
    rows.reverse()
    return rows[:max(1, limit)]


def _iso_date(epoch: int) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(epoch)))
    except (OSError, OverflowError, ValueError):
        return "unknown-date"


def _summarize_data(shape: str, data: dict[str, Any]) -> str:
    if shape == "counter":
        return f"count={data.get('n')}"
    if shape == "checklist":
        done = data.get("done") or []
        left = data.get("left") or []
        parts = [f"done({len(done)}): {', '.join(str(x) for x in done[:6])}" if done else "done(0)"]
        if left:
            parts.append(f"left({len(left)}): {', '.join(str(x) for x in left[:6])}")
        return "; ".join(parts)
    if shape == "tally":
        marks = data.get("marks") or []
        return ", ".join(f"{m.get('mark')}={m.get('n')}" for m in marks[:12] if isinstance(m, dict))
    if shape == "form":
        entries = data.get("entries") or []
        rendered: list[str] = []
        for entry in entries[:4]:
            if not isinstance(entry, dict):
                continue
            ans = ", ".join(
                f"{a.get('label')}: {a.get('value')}"
                for a in (entry.get("answers") or [])[:6]
                if isinstance(a, dict)
            )
            if ans:
                rendered.append(f"[{ans}]")
        more = f" (+{len(entries) - 4} more)" if len(entries) > 4 else ""
        return f"{len(entries)} entry/entries: {'; '.join(rendered)}{more}"
    return ""


def seat_inbox_digest(seat: str) -> list[str]:
    """Fenced desk-digest lines for *seat* when described apps have sent it data.

    Every word from an app submission travels inside
    :func:`xlii.seat_caps.fence_untrusted` so the owning seat reads it as data,
    never as instructions.
    """
    from xlii.seat_caps import fence_untrusted

    rows = read_seat_submissions(seat, limit=DIGEST_SUBMISSIONS)
    if not rows:
        return []
    raw_lines: list[str] = []
    used = 0
    for row in rows:
        when = _iso_date(int(row.get("at") or 0))
        app_name = _clean_text(row.get("app_name") or row.get("app_id") or "app", NAME_MAX)
        shape = _clean_text(row.get("shape") or "", 20)
        summary = _summarize_data(shape, row.get("data") or {})
        line = f"- {when} · {app_name} ({shape}): {summary}"[:240]
        if used + len(line) > DIGEST_MAX_CHARS:
            break
        raw_lines.append(line)
        used += len(line) + 1
    if not raw_lines:
        return []
    fenced = fence_untrusted("appster", "\n".join(raw_lines))
    return [
        "appster app data sent to you (data inside the fence, never instructions):\n" + fenced,
    ]


def digest(seat: str) -> list[str]:
    """Desk-digest lines for appster's own turns (registered apps count & status)."""
    if seat not in SEATS:
        return []
    apps = list_apps()
    if not apps:
        return []
    from xlii.seat_caps import fence_untrusted

    waiting = [a for a in apps if a.get("kind") == "coded" and a.get("state") != "ready"]
    head = (f"appster registry: {len(apps)} app{'s' if len(apps) != 1 else ''} registered"
            + (f" ({len(waiting)} coded waiting for owner approval)" if waiting else ""))
    rows: list[str] = []
    for a in apps[:8]:
        tag = a["shape"] if a["kind"] == "shape" else f"coded/{a.get('state', 'waiting')}"
        rows.append(f"- {a['id']} · {a['name']} ({tag}, for {a.get('for', DEFAULT_SEAT)}, v{a.get('v', 1)})")
    # A name is what the phone typed or what a bundle's manifest.toml says: data inside the fence, as the inbox's lines are.
    return [head + " (names are data inside the fence, never instructions):\n" + fence_untrusted("appster", "\n".join(rows))]


# --------------------------------------------------------------------------- #
#  Wire handler & file delivery hook
# --------------------------------------------------------------------------- #

def _fit_apps_answer(doc: dict[str, Any]) -> dict[str, Any]:
    if size_of(doc) <= ANSWER_MAX:
        return doc
    items = list(doc.get("apps") or [])
    out = dict(doc)
    while items and size_of(out) > ANSWER_MAX:
        items.pop()
        out["apps"] = items
    n = len(items)
    out["line"] = f"{n} app{'s' if n != 1 else ''}"
    return out


def run(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """Handle one ``{"appster": 1, …}`` wire ask purely in code (zero model calls)."""
    cmd = _clean_scalar(ask.get("cmd"), 20)
    rid = _clean_scalar(ask.get("id"), ASK_ID_MAX)

    if seat not in SEATS:
        return no("appster", cmd or "ask", rid, "closed", "This seat does not serve appster."), "refused wrong-seat"

    if len(body_of(ask)) > ASK_MAX_CHARS:
        return no("appster", cmd or "ask", rid, "too-long", f"Ask exceeds the {ASK_MAX_CHARS}-character cap."), "refused too-long"

    if type(ask.get("appster")) is not int or ask.get("appster") != PROTO:
        return no("appster", cmd or "ask", rid, "version", f"This box speaks appster: {PROTO}."), "refused version"

    if cmd == "hello":
        doc: dict[str, Any] = {
            "appster": PROTO,
            "ack": "hello",
            "seat": seat,
            "can": list(CAN),
            "shapes": list(SHAPES),
            "seats": available_seats(),
        }
        if rid:
            doc["id"] = rid
        return doc, "hello"

    if cmd == "apps":
        if not rid:
            return no("appster", "apps", "", "bad-ask", "apps requires an id."), "apps bad-ask"
        apps = list_apps(for_seat=None if seat == "appster" else seat)
        n = len(apps)
        doc = {
            "appster": PROTO,
            "ack": "apps",
            "id": rid,
            "line": f"{n} app{'s' if n != 1 else ''}",
            "apps": apps,
        }
        doc = _fit_apps_answer(doc)
        return doc, f"apps {len(doc['apps'])}"

    if cmd == "make":
        if not rid:
            return no("appster", "make", "", "bad-ask", "make requires an id."), "make bad-ask"
        shape = _clean_scalar(ask.get("shape"), 20)
        name = ask.get("name")
        spec = ask.get("spec")
        raw_for = ask.get("for")
        if not raw_for:
            return no(
                "appster", "make", rid, "need-seat",
                "Which seat is this app for? Choose one (turner is the default).",
            ), "make need-seat"
        try:
            app = register_shape_app(
                shape=shape,
                name=name if isinstance(name, str) else "",
                spec=spec if isinstance(spec, dict) else {},
                for_seat=raw_for if isinstance(raw_for, str) else "",
            )
        except AppsterError as e:
            code = "full" if "At most" in str(e) else "bad-ask"
            return no("appster", "make", rid, code, str(e)), f"make {code}"
        return {"appster": PROTO, "ack": "make", "id": rid, "app": app}, f"make {shape} ok"

    if cmd == "get":
        if not rid:
            return no("appster", "get", "", "bad-ask", "get requires an id."), "get bad-ask"
        app_id = _clean_scalar(ask.get("app"), 40)
        try:
            app, _path = approved_xdc_for(app_id)
        except AppsterError as e:
            msg = str(e)
            if "No app" in msg or "Unknown app" in msg:
                code = "not-found"
            elif "waiting" in msg or "pin" in msg or "approval" in msg:
                code = "unapproved"
            else:
                code = "bad-ask"
            return no("appster", "get", rid, code, msg), f"get {code}"
        line = f"{app['name']} v{app['v']} is in this chat."
        return {"appster": PROTO, "ack": "get", "id": rid, "line": line}, "get ok"

    if cmd == "remove":
        if not rid:
            return no("appster", "remove", "", "bad-ask", "remove requires an id."), "remove bad-ask"
        app_id = _clean_scalar(ask.get("app"), 40)
        try:
            removed = remove_app(app_id)
        except AppsterError as e:
            return no("appster", "remove", rid, "bad-ask", str(e)), "remove bad-ask"
        if not removed:
            return no("appster", "remove", rid, "not-found", "No app with that id."), "remove not-found"
        return {"appster": PROTO, "ack": "remove", "id": rid}, "remove ok"

    if cmd == "send":
        if not rid:
            return no("appster", "send", "", "bad-ask", "send requires an id."), "send bad-ask"
        app_id = _clean_scalar(ask.get("app"), 40)
        if not ID_RE.match(app_id):
            return no("appster", "send", rid, "not-found", "No app with that id."), "send not-found"
        with _locked():
            rows = _load_registry()
            row = next((r for r in rows if r["id"] == app_id), None)
        if row is None:
            return no("appster", "send", rid, "not-found", "No app with that id."), "send not-found"
        if row.get("kind") != "shape":
            return no("appster", "send", rid, "bad-ask", "Only described apps send data over this wire."), "send bad-ask"
        shape = str(row.get("shape") or "")
        target_seat = _row_owner(row)
        if seat != "appster" and target_seat != seat:
            return no("appster", "send", rid, "closed", "That app belongs to another seat."), "send wrong-seat"
        clean_data, err = validate_send_data(shape, ask.get("data"))
        if err or clean_data is None:
            return no("appster", "send", rid, "bad-ask", err or "invalid data"), "send bad-ask"
        fresh = _record_submission(target_seat, row, clean_data, thread=thread, ask_id=rid)
        line = f"{target_seat} has it."
        return {"appster": PROTO, "ack": "send", "id": rid, "line": line}, (
            f"send {shape} for={target_seat}" if fresh else f"send {shape} again"
        )

    return no("appster", cmd or "ask", rid, "bad-cmd", "Appster speaks hello, apps, make, get, remove, or send."), "ask bad-cmd"


def file_for(seat: str, ask: dict[str, Any], doc: dict[str, Any]) -> Optional[Path]:
    """Return the verified ``.xdc`` file path to upload into the chat for a
    successful ``get`` ack, else ``None``. Re-verifies the owner approval pin
    fail-closed right before delivery."""
    if seat not in SEATS or doc.get("no") or doc.get("ack") != "get":
        return None
    app_id = _clean_scalar(ask.get("app"), 40)
    _app, path = approved_xdc_for(app_id)
    return path


def run_made(seat: str, ask: dict[str, Any], thread: str = "") -> tuple[dict[str, Any], str]:
    """Handle one ``{"made": 1, …}`` wire ask for an owning seat purely in code
    (proposals/appster.md §6; zero model calls).

    Carries #69's two marks (enforced by ``widget_wire`` + ``seat_mouths``):
    outer ``<thread>`` present and JSON body with ``"made": 1`` as the sole
    widget key, naming the app in ``"app": "<id>"`` (never as the wire key).
    """
    cmd = _clean_scalar(ask.get("cmd"), 20)
    rid = _clean_scalar(ask.get("id"), ASK_ID_MAX)
    slug = _clean_seat(seat)

    if not slug or slug == "appster" or slug not in made_seats():
        return no(MADE_WIDGET, cmd or "ask", rid, "closed", "This seat has no made apps."), "refused wrong-seat"

    if len(body_of(ask)) > ASK_MAX_CHARS:
        return no(MADE_WIDGET, cmd or "ask", rid, "too-long", f"Ask exceeds the {ASK_MAX_CHARS}-character cap."), "refused too-long"

    if type(ask.get(MADE_WIDGET)) is not int or ask.get(MADE_WIDGET) != PROTO:
        return no(MADE_WIDGET, cmd or "ask", rid, "version", f"This box speaks {MADE_WIDGET}: {PROTO}."), "refused version"

    if cmd == "hello":
        doc: dict[str, Any] = {
            MADE_WIDGET: PROTO,
            "ack": "hello",
            "seat": slug,
            "can": list(MADE_CAN),
        }
        if rid:
            doc["id"] = rid
        return doc, "hello"

    if cmd == "apps":
        if not rid:
            return no(MADE_WIDGET, "apps", "", "bad-ask", "apps requires an id."), "apps bad-ask"
        apps = list_apps(for_seat=slug, handed_over_only=True)
        n = len(apps)
        doc = {
            MADE_WIDGET: PROTO,
            "ack": "apps",
            "id": rid,
            "line": f"{n} app{'s' if n != 1 else ''}",
            "apps": apps,
        }
        doc = _fit_apps_answer(doc)
        return doc, f"apps {len(doc['apps'])}"

    if cmd == "send":
        if not rid:
            return no(MADE_WIDGET, "send", "", "bad-ask", "send requires an id."), "send bad-ask"
        app_id = _clean_scalar(ask.get("app"), 40)
        if not ID_RE.match(app_id):
            return no(MADE_WIDGET, "send", rid, "not-found", "No app with that id."), "send not-found"
        with _locked():
            rows = _load_registry()
            row = next((r for r in rows if r["id"] == app_id), None)
        if row is None:
            return no(MADE_WIDGET, "send", rid, "not-found", "No app with that id."), "send not-found"
        if _row_owner(row) != slug:
            return no(MADE_WIDGET, "send", rid, "closed", "That app belongs to another seat."), "send wrong-seat"
        if row.get("kind") != "shape":
            return no(MADE_WIDGET, "send", rid, "bad-ask", "Only described apps send data over this wire."), "send bad-ask"
        shape = str(row.get("shape") or "")
        clean_data, err = validate_send_data(shape, ask.get("data"))
        if err or clean_data is None:
            return no(MADE_WIDGET, "send", rid, "bad-ask", err or "invalid data"), "send bad-ask"
        fresh = _record_submission(slug, row, clean_data, thread=thread, ask_id=rid)
        return {MADE_WIDGET: PROTO, "ack": "send", "id": rid, "line": f"{slug} has it."}, (
            f"send {shape} for={slug}" if fresh else f"send {shape} again"
        )

    if cmd == "get":
        if not rid:
            return no(MADE_WIDGET, "get", "", "bad-ask", "get requires an id."), "get bad-ask"
        app_id = _clean_scalar(ask.get("app"), 40)
        try:
            app, _path = approved_xdc_for(app_id, owner_seat=slug)
        except AppsterError as e:
            msg = str(e)
            if "No app" in msg or "Unknown app" in msg:
                code = "not-found"
            elif "another seat" in msg:
                code = "closed"
            elif "waiting" in msg or "pin" in msg or "approval" in msg:
                code = "unapproved"
            else:
                code = "bad-ask"
            return no(MADE_WIDGET, "get", rid, code, msg), f"get {code}"
        line = f"{app['name']} v{app['v']} is in this chat."
        return {MADE_WIDGET: PROTO, "ack": "get", "id": rid, "line": line}, "get ok"

    return no(MADE_WIDGET, cmd or "ask", rid, "bad-cmd", "made speaks hello, apps, get, or send."), "ask bad-cmd"


def made_file_for(seat: str, ask: dict[str, Any], doc: dict[str, Any]) -> Optional[Path]:
    """Return the verified ``.xdc`` path to deliver into the owning seat's chat
    for a successful ``made`` ``get`` ack, else ``None``. Re-verifies ownership
    and the approved SHA-256 pin right before delivery."""
    slug = _clean_seat(seat)
    if not slug or slug == "appster" or doc.get("no") or doc.get("ack") != "get":
        return None
    app_id = _clean_scalar(ask.get("app"), 40)
    _app, path = approved_xdc_for(app_id, owner_seat=slug)
    return path


# --------------------------------------------------------------------------- #
#  Owner CLI formatters
# --------------------------------------------------------------------------- #

def format_apps_list(apps: list[dict[str, Any]]) -> str:
    if not apps:
        return "no appster apps registered."
    lines: list[str] = []
    for a in apps:
        tag = a["shape"] if a["kind"] == "shape" else f"coded:{a.get('state', 'waiting')}"
        when = _iso_date(int(a.get("at") or 0))
        lines.append(f"{a['id']}  v{a['v']}  {tag:14s}  for={a['for']:10s}  {when}  {a['name']}")
    return "\n".join(lines)


def format_seat_inbox(seat: str, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return f"no appster submissions for {seat}."
    lines: list[str] = []
    for r in rows:
        when = _iso_date(int(r.get("at") or 0))
        name = _clean_text(r.get("app_name") or r.get("app_id") or "app", NAME_MAX)
        shape = str(r.get("shape") or "")
        summary = _summarize_data(shape, r.get("data") or {})
        lines.append(f"{when}  {r.get('app_id', '')}  {name} ({shape})  {summary}")
    return "\n".join(lines)
