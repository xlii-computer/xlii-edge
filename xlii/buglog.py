"""The buglog — one local book of bugs, gripes and notes (proposals/buglog.md B0).

Machine-wide, under ``<config>/buglog/`` (``global_config_dir()``, the watch
store's neighbour; ``XLII_CONFIG_DIR`` isolates all of it):

    index.json            {"next": N, "rows": {id: {month, kind, filer, status, signature, count}}}
    rows/YYYY-MM.jsonl    the rows themselves, one JSON object per line
    shots/<id>.png        a report's window layer, when that switch was on (B1)
    .lock                 every write is one at a time (REPL, face, a seat's tool)

A row: ``id`` (``b<N>``) · ``kind`` (bug | gripe | note) · ``filer`` (owner |
self) · ``status`` (draft | kept | closed) · ``project`` (where it happened) ·
``text`` · ``signature`` (dedupe: the same open signature again is a count,
not a second row) · ``count`` · ``attachments`` (a dict by layer) ·
``created`` · ``closed`` · ``outcome``.

Every write holds the flock and replaces the month file and the index with
``write_text_atomic``, so a reader never sees half a row. Doctor holds the
book; Howie reads it; the owner and the program are the only writers. A row
the program files is a draft, and nothing acts on a draft until the owner or
Doctor keeps it. The book never leaves the box: :func:`export_issue` formats
one row for the owner to paste, with the secret redactor run over every text
layer.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

BUGLOG_DIR = "buglog"
KINDS = ("bug", "gripe", "note")
FILERS = ("owner", "self")
STATUSES = ("draft", "kept", "closed")
DESK_SEAT = "doctor"            # the book's holder; buglog.md lands on his desk
TEXT_MAX = 2000
_ID = re.compile(r"^#?b?(\d{1,9})$", re.IGNORECASE)


# ----------------------------------------------------------------- paths

def buglog_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / BUGLOG_DIR


def _root(base: Optional[Path]) -> Path:
    return base or buglog_dir()


def _month(t: float) -> str:
    return time.strftime("%Y-%m", time.localtime(t))


def _month_path(root: Path, month: str) -> Path:
    return root / "rows" / f"{month}.jsonl"


def shot_path(row_id: str, base: Optional[Path] = None) -> Path:
    """Where a report's window layer is kept for *row_id*."""
    return _root(base) / "shots" / f"{row_id}.png"


@contextmanager
def _lock(base: Optional[Path]) -> Iterator[None]:
    """Blocking flock around one read-modify-write of the book."""
    root = _root(base)
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


# ----------------------------------------------------------------- files

def _id_num(rid: Any) -> int:
    m = _ID.match(str(rid or ""))
    return int(m.group(1)) if m else 0


def _month_files(root: Path) -> list[Path]:
    try:
        return sorted((root / "rows").glob("*.jsonl"))
    except OSError:
        return []


def _disk_rows(root: Path) -> tuple[dict[str, dict], int]:
    """Every row on disk as its index summary, and the highest id number."""
    rows: dict[str, dict] = {}
    top = 0
    for f in _month_files(root):
        for r in _read_month(root, f.stem):
            rows[str(r["id"])] = _summary(r, f.stem)
            top = max(top, _id_num(r["id"]))
    return rows, top


def _load_index(root: Path) -> dict:
    """The index, reconciled with the month files: the rows are the rows ON
    DISK (so a count is the book, never an id whose write did not finish);
    ``index.json`` keeps ``next`` — never below the highest id on disk or
    ever reserved — and ``lost``, the ids reserved by a write that died
    before its row landed. A missing or corrupt index rebuilds from the
    month files, never resets the ids to b1."""
    try:
        raw = json.loads((root / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    raw = raw if isinstance(raw, dict) else {}
    rows, top = _disk_rows(root)
    listed = raw.get("rows") if isinstance(raw.get("rows"), dict) else {}
    lost = {str(x) for x in (raw.get("lost") or []) if isinstance(x, str)}
    lost |= {str(k) for k in listed if str(k) not in rows}
    try:
        nxt = max(1, int(raw.get("next") or 1))
    except (TypeError, ValueError):
        nxt = 1
    top = max([top] + [_id_num(k) for k in listed] + [_id_num(k) for k in lost])
    return {"next": max(nxt, top + 1), "rows": rows, "lost": sorted(lost, key=_id_num)}


def _next_id(root: Path, index: dict, month: str) -> int:
    """The next free number (``_load_index`` already holds it past every id
    on disk, listed, or lost)."""
    del root, month
    top = max([_id_num(k) for k in index["rows"]] + [_id_num(k) for k in index.get("lost", [])] + [0])
    return max(int(index["next"]), top + 1)


def lost_ids(base: Optional[Path] = None) -> list[str]:
    """Ids reserved by a write that died before its row was written."""
    return list(_load_index(_root(base)).get("lost") or [])


def _save_index(root: Path, index: dict) -> None:
    from xlii.atomicio import write_text_atomic

    write_text_atomic(root / "index.json", json.dumps(index, indent=1, sort_keys=True) + "\n")


def _read_month(root: Path, month: str) -> list[dict]:
    out: list[dict] = []
    try:
        fh = _month_path(root, month).open(encoding="utf-8")
    except OSError:
        return out
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("id"):
                out.append(row)
    return out


def _write_month(root: Path, month: str, rows: list[dict]) -> None:
    from xlii.atomicio import write_text_atomic

    path = _month_path(root, month)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, separators=(",", ":"), sort_keys=True, default=str) + "\n" for r in rows)
    write_text_atomic(path, text)


def _summary(row: dict, month: str) -> dict:
    return {"month": month, "kind": row["kind"], "filer": row["filer"], "status": row["status"],
            "signature": row.get("signature", ""), "count": int(row.get("count") or 1)}


class CapReached(ValueError):
    """A capped filer reached its limit; nothing was written."""


# ----------------------------------------------------------------- ids + signatures

def normalize_id(raw: Any) -> str:
    """``b12`` from ``b12`` · ``B12`` · ``12`` · ``#12``; '' when it is not an id."""
    m = _ID.match(str(raw or "").strip())
    return f"b{int(m.group(1))}" if m else ""


def _norm_text(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def signature_for(kind: str, text: str, *, project: str = "", surface: str = "") -> str:
    """The dedupe key: kind, surface, project, and the text's first line, folded."""
    first = _norm_text(str(text or "").strip().splitlines()[0] if str(text or "").strip() else "")
    blob = "|".join((kind, surface, project, first))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


# ----------------------------------------------------------------- the API

def add(text: str, *, kind: str = "bug", filer: str = "owner", status: str = "",
        project: str = "", signature: str = "", attachments: Optional[dict] = None,
        dedupe: bool = True, now: Optional[float] = None, base: Optional[Path] = None,
        extra: Optional[dict] = None, cap: Optional[tuple[str, int, float]] = None) -> dict:
    """File one row and return it. A row whose signature matches an open row
    (draft or kept) is that row again: its ``count`` goes up and nothing new is
    written. ``status`` defaults to ``kept`` for the owner's typed door and
    ``draft`` for the program. *extra* adds fields a filer owns (a report's
    ``source`` and ``layers``); it never overrides the row's own. Raises
    ValueError on an empty text or an unknown kind / filer / status.
    *cap* ``(source, limit, window_s)`` is checked INSIDE the lock: when that
    many rows of that ``source`` were filed in the window, :class:`CapReached`
    is raised and nothing is written (two filers cannot both slip under it)."""
    body = str(text or "").strip()
    if not body:
        raise ValueError("a row needs text")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if filer not in FILERS:
        raise ValueError(f"filer must be one of {', '.join(FILERS)}")
    st = status or ("kept" if filer == "owner" else "draft")
    if st not in ("draft", "kept"):
        raise ValueError("a new row is a draft or kept")
    if len(body) > TEXT_MAX:
        body = body[:TEXT_MAX - 1] + "…"
    t = time.time() if now is None else now
    sig = signature or signature_for(kind, body, project=project)
    root = _root(base)
    with _lock(base):
        if cap is not None:
            source, limit, window_s = cap
            recent = count_since(t - window_s, source=source, base=base)
            if recent >= limit:
                raise CapReached(f"{recent} {source}s in the last {int(window_s)} s; the cap is {limit}")
        index = _load_index(root)
        row = _repeat(root, index, sig, t) if dedupe else None
        if row is not None:
            _save_index(root, index)
        else:
            month = _month(t)
            num = _next_id(root, index, month)
            rid = f"b{num}"
            row = {"id": rid, "kind": kind, "filer": filer, "status": st, "project": str(project or ""),
                   "text": body, "signature": sig, "count": 1, "attachments": dict(attachments or {}),
                   "created": round(t, 3), "closed": None, "outcome": ""}
            for k, v in (extra or {}).items():
                row.setdefault(str(k), v)
            # the id is reserved in the index BEFORE the row is written: a crash
            # between the two leaves an id that resolves to nothing, never one
            # handed out twice
            index["next"] = num + 1
            index["rows"][rid] = _summary(row, month)
            _save_index(root, index)
            rows = _read_month(root, month)
            rows.append(row)
            _write_month(root, month, rows)
        _write_desk_page(base)
    return dict(row)


def _repeat(root: Path, index: dict, sig: str, t: float) -> Optional[dict]:
    """The open row carrying *sig*, counted once more (month file rewritten,
    the index entry updated in place); None when no open row has it."""
    for rid, s in index["rows"].items():
        if not isinstance(s, dict) or s.get("signature") != sig or s.get("status") == "closed":
            continue
        month = str(s.get("month") or "")
        rows = _read_month(root, month)
        for r in rows:
            if r.get("id") == rid:
                r["count"] = int(r.get("count") or 1) + 1
                r["last_seen"] = round(t, 3)
                _write_month(root, month, rows)
                index["rows"][rid] = _summary(r, month)
                return r
    return None


def _update(row_id: str, change, *, base: Optional[Path]) -> Optional[dict]:
    rid = normalize_id(row_id)
    if not rid:
        return None
    root = _root(base)
    with _lock(base):
        index = _load_index(root)
        s = index["rows"].get(rid)
        if not isinstance(s, dict):
            return None
        month = str(s.get("month") or "")
        rows = _read_month(root, month)
        for r in rows:
            if r.get("id") == rid:
                if not change(r):
                    return dict(r)
                _write_month(root, month, rows)
                index["rows"][rid] = _summary(r, month)
                _save_index(root, index)
                out = dict(r)
                break
        else:
            return None
        _write_desk_page(base)
    return out


def close(row_id: str, *, outcome: str = "", now: Optional[float] = None,
          base: Optional[Path] = None) -> Optional[dict]:
    """Close a row (with an optional one-line outcome). None when there is no
    such row; a row already closed comes back unchanged."""
    t = time.time() if now is None else now

    def change(r: dict) -> bool:
        if r.get("status") == "closed":
            return False
        r["status"] = "closed"
        r["closed"] = round(t, 3)
        r["outcome"] = " ".join(str(outcome or "").split())[:300]
        return True

    return _update(row_id, change, base=base)


def keep(row_id: str, *, base: Optional[Path] = None) -> Optional[dict]:
    """A draft becomes kept (the owner's or Doctor's word). None: no such row."""
    def change(r: dict) -> bool:
        if r.get("status") != "draft":
            return False
        r["status"] = "kept"
        return True

    return _update(row_id, change, base=base)


def attach(row_id: str, name: str, value: Any, *, layer: str = "",
           base: Optional[Path] = None) -> Optional[dict]:
    """Add one attachment to a row (and *layer* to its ``layers``). None: no such row."""
    def change(r: dict) -> bool:
        atts = dict(r.get("attachments") or {})
        atts[name] = value
        r["attachments"] = atts
        if layer:
            layers = list(r.get("layers") or [])
            if layer not in layers:
                layers.append(layer)
            r["layers"] = layers
        return True

    return _update(row_id, change, base=base)


_OWN_FIELDS = frozenset({"id", "kind", "filer", "status", "project", "text", "signature", "count",
                         "attachments", "created", "closed", "outcome"})


def set_fields(row_id: str, fields: dict, *, base: Optional[Path] = None) -> Optional[dict]:
    """Set filer-owned fields on a row (never the row's own). None: no such row."""
    def change(r: dict) -> bool:
        for k, v in fields.items():
            if k not in _OWN_FIELDS:
                r[k] = v
        return True

    return _update(row_id, change, base=base)


def get(row_id: str, *, base: Optional[Path] = None) -> Optional[dict]:
    rid = normalize_id(row_id)
    if not rid:
        return None
    root = _root(base)
    s = _load_index(root)["rows"].get(rid)
    if not isinstance(s, dict):
        return None
    for r in _read_month(root, str(s.get("month") or "")):
        if r.get("id") == rid:
            return r
    return None


def list_rows(*, status: str = "", kind: str = "", include_closed: bool = False,
              base: Optional[Path] = None) -> list[dict]:
    """Rows newest first. Closed rows only when asked (or ``status='closed'``)."""
    root = _root(base)
    index = _load_index(root)
    want: dict[str, list[str]] = {}
    for rid, s in index["rows"].items():
        if not isinstance(s, dict):
            continue
        st = s.get("status")
        if status and st != status:
            continue
        if not status and st == "closed" and not include_closed:
            continue
        if kind and s.get("kind") != kind:
            continue
        want.setdefault(str(s.get("month") or ""), []).append(rid)
    out: list[dict] = []
    for month, ids in want.items():
        keep_ids = set(ids)
        out.extend(r for r in _read_month(root, month) if r.get("id") in keep_ids)
    out.sort(key=lambda r: (float(r.get("created") or 0), int(str(r["id"])[1:] or 0)), reverse=True)
    return out


def count_since(since: float, *, source: str = "", base: Optional[Path] = None) -> int:
    """Rows created at or after *since* (optionally of one ``source``, e.g.
    ``report``), read from the month files that can hold them."""
    root = _root(base)
    floor = _month(since)
    n = 0
    for f in _month_files(root):
        if f.stem < floor:
            continue
        for r in _read_month(root, f.stem):
            if float(r.get("created") or 0) >= since and (not source or r.get("source") == source):
                n += 1
    return n


def count(*, kind: str = "", base: Optional[Path] = None) -> dict[str, int]:
    """``{"open": kept, "drafts": draft, "closed": closed}`` from the index alone."""
    out = {"open": 0, "drafts": 0, "closed": 0}
    for s in _load_index(_root(base))["rows"].values():
        if not isinstance(s, dict) or (kind and s.get("kind") != kind):
            continue
        st = s.get("status")
        if st == "kept":
            out["open"] += 1
        elif st == "draft":
            out["drafts"] += 1
        elif st == "closed":
            out["closed"] += 1
    return out


def house_line(base: Optional[Path] = None) -> str:
    """The ``[house]`` ledger's line: ``bugs: N open, M drafts``."""
    c = count(kind="bug", base=base)
    return f"bugs: {c['open']} open, {c['drafts']} drafts"


# ----------------------------------------------------------------- rendering

def _when(t: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(t)))
    except (TypeError, ValueError):
        return ""


def row_line(r: dict) -> str:
    """One row as a list line: id · kind · status · filer · project · ×count · head."""
    head = str(r.get("text") or "").strip().splitlines()[0] if str(r.get("text") or "").strip() else ""
    if len(head) > 90:
        head = head[:89] + "…"
    bits = [str(r.get("id")), str(r.get("kind")), str(r.get("status")), str(r.get("filer"))]
    if r.get("project"):
        bits.append(str(r["project"]))
    if int(r.get("count") or 1) > 1:
        bits.append(f"×{int(r['count'])}")
    if r.get("layers"):
        bits.append("+" + ",".join(r["layers"]))
    elif r.get("attachments"):
        bits.append("+" + ",".join(sorted(r["attachments"])))
    return " · ".join(bits) + f" — {head}"


def render_row(r: dict) -> str:
    """One row's page (the pane's viewer, ``buglog://<id>``)."""
    lines = [f"{r.get('id')} · {r.get('kind')} · {r.get('status')} · filed by {r.get('filer')}",
             f"project {r.get('project') or '—'} · filed {_when(r.get('created'))}"
             + (f" · seen ×{int(r['count'])}" if int(r.get("count") or 1) > 1 else "")]
    if r.get("closed"):
        lines.append(f"closed {_when(r.get('closed'))}" + (f" — {r['outcome']}" if r.get("outcome") else ""))
    lines += ["", str(r.get("text") or "")]
    f = r.get("finding") if isinstance(r.get("finding"), dict) else None
    if f:
        lines += ["", f"finding ({f.get('by')}): {f.get('verdict')} — {f.get('node')} [{f.get('class')}]"
                  + (f" — {f['why']}" if f.get("why") else "")]
    for key, label in (("issue", "filed"), ("goal", "queued for a writer"), ("pr", "pull request"),
                       ("no_pr", "no pull request")):
        if r.get(key):
            lines.append(f"{label}: {r[key]}")
    if r.get("layers"):
        lines += ["", "layers: " + ", ".join(r["layers"])]
    for layer, why in sorted((r.get("refused") or {}).items()):
        lines.append(f"{layer}: not attached — {why}")
    atts = r.get("attachments") or {}
    if atts:
        lines += ["", "attached: " + ", ".join(sorted(atts))]
        for layer in sorted(atts):
            lines += ["", f"── {layer} ──", layer_text(atts[layer])]
    return "\n".join(lines)


def layer_text(value: Any) -> str:
    """An attachment as text: a string as is, anything else as indented JSON."""
    if isinstance(value, str):
        return value
    return json.dumps(value, indent=1, ensure_ascii=False, default=str)


def render_book(base: Optional[Path] = None) -> str:
    """``buglog.md`` — the book as Doctor's desk page. Code-rendered."""
    rows = list_rows(include_closed=True, base=base)
    c = count(base=base)
    out = ["# Buglog", "",
           f"{c['open']} kept · {c['drafts']} drafts · {c['closed']} closed (all kinds)", ""]
    for title, pick in (("Kept", "kept"), ("Drafts", "draft")):
        out.append(f"## {title}")
        part = [r for r in rows if r.get("status") == pick]
        out.extend(f"- {row_line(r)}" for r in part)
        if not part:
            out.append("(none)")
        out.append("")
    closed = [r for r in rows if r.get("status") == "closed"][:20]
    out.append("## Closed (newest 20)")
    out.extend(f"- {row_line(r)}" + (f" → {r['outcome']}" if r.get("outcome") else "") for r in closed)
    if not closed:
        out.append("(none)")
    return "\n".join(out) + "\n"


def _write_desk_page(base: Optional[Path]) -> Optional[Path]:
    """``buglog.md`` on Doctor's desk, after every write, inside the book's
    lock (two writers never race the page). Never raises: the page is a
    courtesy, the book is the files."""
    try:
        from xlii.agent_desk import agent_desk_root
        from xlii.atomicio import write_text_atomic

        desk = agent_desk_root(DESK_SEAT)
        desk.mkdir(parents=True, exist_ok=True)
        path = desk / "buglog.md"
        write_text_atomic(path, render_book(base), mode=0o644)
        return path
    except Exception:  # noqa: BLE001
        return None


# ----------------------------------------------------------------- export

_REDACTED = "[redacted]"
# The rule for every pattern below (the integrator's call, 2026-10-10): when in
# doubt, redact. Export is the only road off the box and the owner reads the
# body before pasting it; a false positive costs a glance, a leak costs a key.
_KEYCH = r"[A-Za-z0-9_\-]"
_DOTKEYCH = r"[A-Za-z0-9_\-\.]"
# provider prefix → the class of its key characters and their least run
_PREFIXES = (
    (r"sk-ant-", _KEYCH, 8), (r"sk-proj-", _KEYCH, 8), (r"sk-", _KEYCH, 20), (r"xai-", _KEYCH, 4),
    (r"gh[pousr]_", _KEYCH, 16), (r"github_pat_", _KEYCH, 16), (r"glpat-", _KEYCH, 16),
    (r"hf_", _KEYCH, 16), (r"(?:sk|rk|pk)_(?:live|test)_", _KEYCH, 10), (r"AIza", _KEYCH, 20),
    (r"xox[abprs]-", _KEYCH, 10), (r"ya29\.", _DOTKEYCH, 10), (r"1//", _KEYCH, 20),
    (r"npm_", _KEYCH, 20), (r"pypi-", _KEYCH, 20), (r"dop_v1_", _KEYCH, 20), (r"SG\.", _DOTKEYCH, 20),
)
_PREFIXED = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:" + "|".join(f"{pre}{ch}{{{n},}}" for pre, ch, n in _PREFIXES) + ")")
_WRAP_TAIL = re.compile(r"\r?\n(" + _KEYCH + r"{6,})(?=\s|$)")
_AKIA = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{8,}")
_AWS_NAMED = re.compile(r"(?i)(aws_?secret[A-Za-z_]*\s*[=:]\s*[\"']?)([A-Za-z0-9/+]{40})")
# A credential-shaped key name: anything ending in one of these words.
_PASSWORD_NAMES = r"password|passwd|pass|secret|credentials?|private[_\-]?key"
_TOKEN_NAMES = (r"token|api[_\-]?key|apikey|access[_\-]?key|auth|sig|signature|csrf[_\-]?token|session"
                r"|session[_\-]?id")
_NAME = r"[A-Za-z0-9_\-]*(?:" + _PASSWORD_NAMES + "|" + _TOKEN_NAMES + ")"
# quoted: "password": "a b c" · 'secret': '…' · password="…" — and the same
# inside a JSON-escaped layer (\"password\": \"…\")
_KV_QUOTED = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(\\?[\"']?" + _NAME + r"\\?[\"']?\s*[:=]\s*)(\\?[\"'])([^\"'\\\n]{4,})(\\?[\"'])")
_KV_BARE = re.compile(r"(?i)(?<![A-Za-z0-9_])(" + _NAME + r")(\s*[=:]\s*)([^\s\"'&,;)\]}]+)")
_PASSWORDISH = re.compile(r"(?i)(?:" + _PASSWORD_NAMES + r")$")
_QUERY = re.compile(r"(?i)([?&](?:sig|signature|token|key|code|[A-Za-z0-9_]*(?:token|key|secret|password))=)"
                    r"([^&\s#\"']+)")
_BEARER = re.compile(r"(?i)\b(bearer\s+)(\S+)")
_HEADER_LINE = re.compile(r"(?im)^(\s*(?:set-cookie|cookie|authorization|proxy-authorization)\s*:\s*)(.+)$")
_URL_CREDS = re.compile(r"(://[^/\s:@]+:)([^/\s@]+)(@)")
# the general rule: a long token mixing two of upper / lower / digit
_BLOB = re.compile(r"(?<![A-Za-z0-9_\-+/=])[A-Za-z0-9_\-+/=]{32,}(?![A-Za-z0-9_\-+/=])")
_HEX = re.compile(r"^[0-9a-fA-F]+$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_PATH_SEG = re.compile(r"^[a-z0-9._\-]*$")
_DULL_VALUES = frozenset({"true", "false", "none", "self", "null", "nil", "yes", "no"})
# path-shaped tokens are spared the long-token rule (the prefix and named
# rules still ran over them): a traceback path is evidence, not a secret
_PATH_TOKEN = re.compile(r"[^\s\"'`<>(){},;|]*[/\\][^\s\"'`<>(){},;|]*")
_PATH_ROOTED = re.compile(r"^(?:/|~/|\./|\.\./|[A-Za-z]:\\)")
_PATH_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}(?::\d+(?::\d+)?)?[.,:;]?$")
_FENCE = "`" * 3


def _mixed_classes(v: str) -> bool:
    """At least two of lower, upper, digit, symbol."""
    return sum((any(c.islower() for c in v), any(c.isupper() for c in v), any(c.isdigit() for c in v),
                any(not c.isalnum() for c in v))) >= 2


def _prefixed(text: str) -> str:
    """A prefixed key, continued across ONE line break when the next line's
    first word is 6+ key characters with a digit, ``_`` or ``-`` (the rest of
    a key the chat input wrapped — never a word like "The")."""
    out: list[str] = []
    pos = 0
    for m in _PREFIXED.finditer(text):
        if m.start() < pos:
            continue
        end = m.end()
        nxt = _WRAP_TAIL.match(text, end)
        if nxt and any(c.isdigit() or c in "_-" for c in nxt.group(1)):
            end = nxt.end()
        out.append(text[pos:m.start()])
        out.append(_REDACTED)
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _bare_kv(m: "re.Match[str]") -> str:
    name, sep, value = m.group(1), m.group(2), m.group(3)
    if value.lower() in _DULL_VALUES or _REDACTED in value or "[redacted" in value:
        return m.group(0)
    least = 4 if _PASSWORDISH.search(name) else 8
    if len(value) < least or value.isdigit():
        return m.group(0)
    return name + sep + _REDACTED


def _checkout_name() -> str:
    """The folder name of the checkout this xlii runs from (``iXaac-lab``)."""
    return Path(__file__).resolve().parent.parent.name


def _path_shaped(tok: str) -> bool:
    """A slash-separated token that reads as a path: rooted (``/``, ``~/``,
    ``./``, ``../``, ``C:\\``), ending in a file extension (with an optional
    ``:line`` or ``:line:col``), or naming this checkout's folder."""
    if _PATH_ROOTED.match(tok) or _PATH_EXT.search(tok):
        return True
    root = _checkout_name()
    return bool(root) and root in re.split(r"[/\\]", tok)


def _blob_outside_paths(text: str) -> str:
    """The long-token rule over everything but path-shaped tokens."""
    kept: list[str] = []

    def hold(m: "re.Match[str]") -> str:
        if not _path_shaped(m.group(0)):
            return m.group(0)
        kept.append(m.group(0))
        return f"\x00{len(kept) - 1}\x00"

    masked = _PATH_TOKEN.sub(hold, text)
    out = _BLOB.sub(_blob, masked)
    return re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], out)


def _blob(m: "re.Match[str]") -> str:
    tok = m.group(0)
    classes = sum((any(c.isupper() for c in tok), any(c.islower() for c in tok), any(c.isdigit() for c in tok)))
    if classes < 2 or _HEX.match(tok) or _UUID.match(tok):
        return tok
    if "/" in tok:
        segs = [x for x in tok.split("/") if x]
        if segs and all(_PATH_SEG.match(x) for x in segs) and any(x.isalpha() for x in segs):
            return tok                                   # /a/b/c with lowercase segments: a path
    return _REDACTED


def redact_counted(text: str) -> tuple[str, int]:
    """:func:`redact_secrets` and how many spans it redacted."""
    raw = str(text or "")
    out = redact_secrets(raw)
    return out, max(0, out.count(_REDACTED) - raw.count(_REDACTED))


def redact_secrets(text: str) -> str:
    """Scrub credential-shaped strings from free text for an export. When in
    doubt, redact.

    Hits: provider-prefixed keys (OpenAI, Anthropic, xAI, GitHub, GitLab,
    Hugging Face, Stripe, Google ``AIza`` / ``ya29.`` / ``1//``, Slack, npm,
    PyPI, DigitalOcean, SendGrid), a prefixed key wrapped over one line
    break, ``AKIA``/``ASIA`` ids, JWTs, a named AWS secret, quoted
    ``"password": "…"`` / ``secret='…'`` pairs (JSON-escaped too) with any
    value of 4+ characters, bare ``KEY=value`` with a credential-shaped name
    (a password-ish name at 4+ characters, a token-ish one at 8+, never
    true/false/none/self/null or all digits), query ``sig`` / ``signature``
    / ``token`` / ``key`` values, bearer tokens of 16+ mixed characters,
    cookie / authorization header lines to their end, URL credentials, and
    any token of 32+ characters mixing two of upper, lower and digit.
    Left alone: hex (git SHAs, sha256), canonical UUIDs, path-shaped tokens
    (rooted, ending in a file extension, or naming this checkout's folder —
    a key segment inside one is still caught by the prefix rules), lowercase paths,
    ``max_tokens=4096``, ``author=self``, ``sk-learn``, prose."""
    out = str(text or "")
    out = _JWT.sub(_REDACTED, out)
    out = _prefixed(out)
    out = _AKIA.sub(_REDACTED, out)
    out = _AWS_NAMED.sub(lambda m: m.group(1) + _REDACTED, out)
    out = _KV_QUOTED.sub(lambda m: m.group(1) + m.group(2) + _REDACTED + m.group(4)
                         if m.group(3).strip() and _REDACTED not in m.group(3) else m.group(0), out)
    out = _QUERY.sub(lambda m: m.group(1) + _REDACTED, out)
    out = _KV_BARE.sub(_bare_kv, out)
    out = _BEARER.sub(lambda m: m.group(1) + _REDACTED
                      if len(m.group(2)) >= 16 and _mixed_classes(m.group(2)) else m.group(0), out)
    out = _HEADER_LINE.sub(lambda m: m.group(1) + _REDACTED, out)
    out = _URL_CREDS.sub(lambda m: m.group(1) + _REDACTED + m.group(3), out)
    out = _blob_outside_paths(out)
    return out


def export_counted(row_id: str, *, base: Optional[Path] = None) -> Optional[tuple[str, int]]:
    """One row as an issue body (Markdown) the owner may paste or hand to
    ``gh issue create``, and how many spans were redacted from it. Every text
    layer goes through :func:`redact_secrets`. A picture is named, never
    embedded. None when there is no such row."""
    r = get(row_id, base=base)
    if r is None:
        return None
    from xlii.alt_version import alt_version_str

    spans = 0

    def red(text: str) -> str:
        nonlocal spans
        out, n = redact_counted(text)
        spans += n
        return out

    head = str(r.get("text") or "").strip().splitlines()[0] if str(r.get("text") or "").strip() else ""
    out = [f"<!-- title: [{r.get('kind')}] {redact_secrets(head)[:80]} -->", "",
           f"**{r.get('kind')}** {r.get('id')} · {r.get('status')} · filed by {r.get('filer')} "
           f"· {_when(r.get('created'))}" + (f" · seen ×{int(r['count'])}" if int(r.get("count") or 1) > 1 else ""),
           f"xlii {alt_version_str()}", "",
           red(str(r.get("text") or ""))]
    if r.get("layers"):
        out += ["", "layers: " + ", ".join(r["layers"])]
    if r.get("closed"):
        out += ["", f"closed {_when(r.get('closed'))}"
                + (f": {red(str(r['outcome']))}" if r.get("outcome") else "")]
    atts = r.get("attachments") or {}
    for layer in sorted(atts):
        val = atts[layer]
        out += ["", f"### {layer}", ""]
        if layer == "window":
            out.append("(a picture of the xlii window was kept on the box; not attached)")
            continue
        out += [_FENCE, red(layer_text(val)).replace(_FENCE, "'''"), _FENCE]
    return "\n".join(out) + "\n", spans


REPORTS_REPO = "xlii-computer/xlii-reports"     # the official place for reports (owner, 2026-10-25)
REPORTS_TEMPLATE = "buglog.yml"
CHANGE_TEMPLATE = "change.yml"                 # a report with a change riding it (owner, 2026-11-02)
URL_MAX = 7000                                 # a pre-filled issue link a browser takes whole


def install_line() -> str:
    """Which xlii this is, for a report from any release: the version with
    its divergence segment (``+alt.<hash>`` / ``+dev``), the install state,
    the mutation sign, and the stamp's season (``alt_version`` V0/V1)."""
    import platform

    import xlii
    from xlii.alt_version import alt_version_str, divergence

    div = divergence()
    bits = [f"xlii {alt_version_str(div)}", f"install {div.state}"]
    sign = xlii.version_mutation_sign(div)
    if sign:
        bits.append(sign)
    season = xlii.version_season_line()
    if season:
        bits.append(season)
    bits.append(f"python {platform.python_version()} · {platform.system().lower()}")
    return " · ".join(bits)


def report_for(row_id: str, *, base: Optional[Path] = None,
               changes: Optional[list] = None) -> Optional[dict[str, Any]]:
    """The report ``/buglog file`` shows and links (owner, 2026-10-25: reports
    go to a separate repo, from any version, "stock or changed"): the
    redacted export with the install line, and a pre-filled new-issue link
    on :data:`REPORTS_REPO`. ``changes`` (``buglog_change.changes_for``) ride
    the same issue on :data:`CHANGE_TEMPLATE`, a diff per file — an issue,
    not a pull request (owner, 2026-11-02). Nothing is sent: the owner opens
    the link and submits under their own account. None when there is no such
    row."""
    import urllib.parse

    got = export_counted(row_id, base=base)
    if got is None:
        return None
    body, spans = got
    r = get(row_id, base=base) or {}
    head = str(r.get("text") or "").strip().splitlines()[0] if str(r.get("text") or "").strip() else row_id
    title = f"[{r.get('kind', 'bug')}] {redact_secrets(head)[:80]}"
    report = f"{install_line()}\n\n{body.rstrip()}\n"
    base_url = f"https://github.com/{REPORTS_REPO}/issues/new"
    fields: dict[str, str] = {}
    shown = report
    if changes:
        from xlii.buglog_change import render, section, where_lines

        spans += sum(ch.spans for ch in changes)
        fields = {"change": render(changes), "where": where_lines(changes)}
        shown = report + "\n" + section(changes)

    def link(text: str, extra: dict[str, str]) -> str:
        q = ({"template": CHANGE_TEMPLATE, "title": title, "labels": "buglog,change"} if changes else
             {"template": REPORTS_TEMPLATE, "title": title, "labels": "bug,buglog"})
        return base_url + "?" + urllib.parse.urlencode({**q, "report": text, **extra})

    cut = False
    url = link(report, fields)
    if len(url) > URL_MAX and changes:
        # a diff cut in half applies to nothing: the whole change goes, by name
        cut = True
        paths = " ".join(ch.path for ch in changes)
        fields = {**fields, "change": (f"(too long for the link — `xlii buglog export {row_id} --with {paths}` "
                                       "prints it; paste it here)")}
        url = link(report, fields)
    if len(url) > URL_MAX:
        cut = True
        note = f"\n\n(cut to fit the link — `xlii buglog export {row_id}` prints the rest)\n"
        keep = len(report)
        while keep > 200 and len(link(report[:keep] + note, fields)) > URL_MAX:
            keep = int(keep * 0.85)
        url = link(report[:keep] + note, fields)
    return {"id": row_id, "title": title, "report": shown, "spans": spans, "url": url, "cut": cut,
            "repo": REPORTS_REPO}


def export_issue(row_id: str, *, base: Optional[Path] = None) -> Optional[str]:
    """:func:`export_counted`'s body alone."""
    got = export_counted(row_id, base=base)
    return got[0] if got is not None else None
