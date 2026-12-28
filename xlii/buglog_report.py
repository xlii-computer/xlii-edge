"""The quiet report — one click files the moment into the buglog (proposals/buglog.md B1).

A face sends one ``report`` frame: the one line typed, this click's switches,
the action ring (the hands) and, when the keys switch is on, the typed
seconds. The server builds the look as text and calls :func:`file_report`,
which writes ONE draft (kind ``bug``, filer ``owner``) with the layers the
switches allowed:

    always   the look (time, version, mode, the seat on screen, the open pane
             and its address, the last 20 tape rows, any open approval or
             sheet, the seats with a turn running off screen), the hands
             (each action with ``reply`` / ``no effect`` / ``waiting``), the
             line, and the last turn receipt when one exists
    window   a picture of the xlii window only (``xlii.window_shot``), when
             this face can take one honestly; else the layer is absent and the
             row names the reason
    box      ONE sample: free memory, swap, the hungriest other process's
             name and resident size; its command line only with ``box_argv``
    keys     the last ``keys_seconds`` typed into the face's own input

A switch that is off means the row does not have that layer. Nothing here
opens a socket or starts a job: the row is a draft in the local book, and
the squad does not run. Config, machine-wide (``config.json`` → ``buglog``):
``report`` · ``screenshot`` · ``box`` · ``box_argv`` · ``keys`` ·
``keys_seconds`` (defaults in :data:`DEFAULTS`).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

DEFAULTS: dict[str, Any] = {
    "report": True,
    "screenshot": False,
    "box": False,
    "box_argv": False,
    "keys": False,
    "keys_seconds": 30,
}
KEYS_SECONDS_RING = (10, 30, 60, 120)
KEYS_SECONDS_MAX = 300
RING_MAX = 10                  # actions kept (decision 3: ten)
TAPE_ROWS = 20
TAPE_ROW_CHARS = 600
LABEL_CHARS = 200
KEYS_CHARS = 4000
LINE_CHARS = 500
ACTION_KINDS = ("command", "control", "pane")
EFFECTS = ("reply", "no effect", "waiting")
WINDOW_NOT_HERE = "not on this face yet"
RATE_CAP = 6                   # report rows a minute; the seventh is refused by name
RATE_WINDOW_S = 60


class ReportRefused(ValueError):
    """A report the book will not take (the rate cap); the text says why."""


def settings(cfg: Any) -> dict[str, Any]:
    """The report's switches from ``cfg.buglog``, with the defaults filled in
    and junk ignored."""
    raw = getattr(cfg, "buglog", None) if cfg is not None else None
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    for key in ("report", "screenshot", "box", "box_argv", "keys"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    try:
        secs = int(raw.get("keys_seconds", DEFAULTS["keys_seconds"]))
    except (TypeError, ValueError):
        secs = DEFAULTS["keys_seconds"]
    out["keys_seconds"] = max(1, min(KEYS_SECONDS_MAX, secs))
    return out


def set_setting(cfg: Any, key: str, value: Any) -> bool:
    """Write one switch into ``cfg.buglog`` (the caller saves). False on an
    unknown key or a value of the wrong shape."""
    if key not in DEFAULTS or cfg is None:
        return False
    if key == "keys_seconds":
        try:
            value = max(1, min(KEYS_SECONDS_MAX, int(value)))
        except (TypeError, ValueError):
            return False
    elif not isinstance(value, bool):
        return False
    block = getattr(cfg, "buglog", None)
    block = dict(block) if isinstance(block, dict) else {}
    block[key] = value
    cfg.buglog = block
    return True


# ----------------------------------------------------------------- the hands

def clean_actions(raw: Any) -> list[dict]:
    """The face's action ring, held to its shape: at most :data:`RING_MAX`
    entries, newest last, each ``{ago_s, kind, label, effect}``."""
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for a in raw[-RING_MAX:]:
        if not isinstance(a, dict):
            continue
        kind = str(a.get("kind") or "")
        effect = str(a.get("effect") or "")
        if kind not in ACTION_KINDS or effect not in EFFECTS:
            continue
        try:
            ago = max(0.0, float(a.get("ago_ms") or 0) / 1000.0)
        except (TypeError, ValueError):
            ago = 0.0
        label = " ".join(str(a.get("label") or "").split())[:LABEL_CHARS]
        out.append({"ago_s": round(ago, 1), "kind": kind, "label": label, "effect": effect})
    return out


def clean_keys(raw: Any, seconds: int) -> str:
    """The typed seconds: entries ``{ago_ms, data}`` inside the window, in
    order, joined, capped. The window is enforced here, not only in the page."""
    if not isinstance(raw, list):
        return ""
    parts: list[str] = []
    for k in raw:
        if not isinstance(k, dict):
            continue
        try:
            ago_ms = float(k.get("ago_ms") or 0)
        except (TypeError, ValueError):
            continue
        if ago_ms > seconds * 1000:
            continue
        parts.append(str(k.get("data") or ""))
    text = "".join(parts)
    return text[-KEYS_CHARS:]


# ----------------------------------------------------------------- the box

def _meminfo(proc: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        lines = (proc / "meminfo").read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        name, _, rest = line.partition(":")
        bits = rest.split()
        if bits and bits[0].isdigit():
            out[name.strip()] = int(bits[0])
    return out


def box_sample(*, argv: bool = False, proc: Path = Path("/proc"), self_pid: Optional[int] = None) -> dict:
    """ONE sample of the machine at the click: free memory, swap, and the
    hungriest process other than this one by resident size. Its command line
    only when *argv*. Never a watcher; ``{"error": …}`` where there is no /proc."""
    mem = _meminfo(proc)
    if not mem:
        return {"error": "no /proc on this box"}
    me = os.getpid() if self_pid is None else self_pid
    swap_total = mem.get("SwapTotal", 0)
    swap_used = max(0, swap_total - mem.get("SwapFree", 0))
    out: dict[str, Any] = {
        "mem_available_mb": mem.get("MemAvailable", mem.get("MemFree", 0)) // 1024,
        "mem_total_mb": mem.get("MemTotal", 0) // 1024,
        "swap": ("none" if not swap_total else
                 f"{swap_used // 1024} MB of {swap_total // 1024} MB in use" if swap_used else "unused"),
    }
    best: tuple[int, int, str] = (0, 0, "")
    try:
        entries = [p for p in proc.iterdir() if p.name.isdigit()]
    except OSError:
        entries = []
    for p in entries:
        pid = int(p.name)
        if pid == me:
            continue
        try:
            status = (p / "status").read_text()
        except OSError:
            continue
        rss = name = None
        for line in status.splitlines():
            if line.startswith("Name:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("VmRSS:"):
                bits = line.split()
                rss = int(bits[1]) if len(bits) > 1 and bits[1].isdigit() else 0
        if rss and rss > best[0]:
            best = (rss, pid, name or "")
    if best[1]:
        hungry: dict[str, Any] = {"name": best[2], "rss_mb": best[0] // 1024, "pid": best[1]}
        if argv:
            try:
                raw = (proc / str(best[1]) / "cmdline").read_bytes()
                hungry["argv"] = [a.decode(errors="replace") for a in raw.split(b"\0") if a][:32]
            except OSError:
                hungry["argv"] = []
        out["hungriest"] = hungry
    return out


# ----------------------------------------------------------------- filing

def file_report(line: str, *, look: dict, actions: list[dict], switches: dict, cfg: Any = None,
                project: str = "", receipt: Optional[dict] = None, keys: str = "",
                window: Any = None, now: Optional[float] = None,
                base: Optional[Path] = None) -> dict:
    """File the click as ONE owner draft. *switches* is this click's
    ``{window, box, keys}``; a layer whose switch is off is not attached and
    nothing for it is taken. *window* is a callable ``(dest) -> (ok, reason)``
    that grabs the xlii window; it is only called when that switch is on.
    *receipt* is attached only when the caller passes one — the face does
    when the owner ticked "the answer was wrong". More than
    :data:`RATE_CAP` reports in a minute raises :class:`ReportRefused`."""
    import time

    from xlii import buglog as B

    t = time.time() if now is None else now
    if B.count_since(t - RATE_WINDOW_S, source="report", base=base) >= RATE_CAP:
        # a cheap early answer; the binding check is inside the book's lock below
        raise ReportRefused(f"{RATE_CAP} reports in the last minute; the cap is {RATE_CAP}")
    conf = settings(cfg)
    text = " ".join(str(line or "").split())[:LINE_CHARS] or "(report, no line typed)"
    attachments: dict[str, Any] = {"look": look, "hands": actions}
    if receipt:
        attachments["receipt"] = receipt
    layers = ["always"]
    refused: dict[str, str] = {}
    if switches.get("box"):
        attachments["box"] = box_sample(argv=bool(conf["box_argv"]))
        layers.append("box")
    if switches.get("keys"):
        attachments["keys"] = {"seconds": conf["keys_seconds"], "typed": keys}
        layers.append("keys")
    # a report is its own moment: its own surface in the signature, never
    # merged with a typed /buglog row of the same first line, nor that row with it
    try:
        row = B.add(text, kind="bug", filer="owner", status="draft", project=project,
                    attachments=attachments, dedupe=False, now=t, base=base,
                    signature=B.signature_for("bug", text, project=project, surface=f"report:{t:.3f}"),
                    extra={"source": "report", "layers": layers, **({"wrong_answer": True} if receipt else {})},
                    cap=("report", RATE_CAP, RATE_WINDOW_S))
    except B.CapReached as e:
        raise ReportRefused(f"{RATE_CAP} reports in the last minute; the cap is {RATE_CAP}") from e
    if switches.get("window"):
        dest = B.shot_path(row["id"], base=base)
        ok, reason = (False, WINDOW_NOT_HERE) if window is None else window(dest)
        if ok:
            try:
                os.chmod(dest, 0o600)          # like the rows: the owner's only
            except OSError:
                pass
            row = B.attach(row["id"], "window", str(dest), layer="window", base=base) or row
        else:
            refused["window"] = reason or WINDOW_NOT_HERE
    if refused:
        row = B.set_fields(row["id"], {"refused": refused}, base=base) or row
    return row
