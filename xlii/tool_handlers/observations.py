"""``observations`` — any seat's read of the watch engine's store (watch-engine E4).

The watchers fetch quotes and headlines for everything on the radar and
append them to ``<config>/watch/observations/`` with no model spent. This
tool is the shared read: the ``@news`` digest reads the same Nvidia articles
Biff's watcher already fetched, so nothing is paid for twice. Read-only; it
never fetches. Rows are fetched data — the renderer keeps them as lines a
seat cites by subject · source · fetched_at.
"""

from __future__ import annotations

import time
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

MAX_ROWS = 100
DEFAULT_ROWS = 40
MAX_HOURS = 24 * 30
_TITLE_MAX = 160
_LINK_MAX = 120
_TOTAL_MAX = 6000            # characters in one tool result


def _clamp(v: Any, default: float, lo: float, hi: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, f))


def _txt(v: Any, cap: int) -> str:
    """Fetched text as one line: whitespace collapsed, backticks out (the
    rows ride inside a fence), capped."""
    s = " ".join(str(v or "").split()).replace("`", "'")
    return s if len(s) <= cap else s[:cap - 1] + "…"


def _caller_seat(ctx: Any) -> str:
    return str(
        getattr(ctx, "seat_name", "")
        or getattr(ctx, "live_seat", "")
        or getattr(ctx, "seat_room", "")
        or ""
    ).strip()


def _may_read_channel(seat: str, channel: str) -> bool:
    """Compartment boundary (proposals/courier-mail-screen.md §2.1 item 4):
    private inbox rows (``mail``, ``dm``, ``xmention``) stay inside courier's
    compartment and never leak into other seats or unnamed callers."""
    ch = str(channel or "").strip().lower()
    if ch == "mail":
        from xlii.watch_engine import holds_mail_card

        return holds_mail_card(seat)
    if ch == "dm":
        from xlii.watch_engine import holds_dm_card

        return holds_dm_card(seat)
    if ch == "xmention":
        name = seat.strip().lower()
        if not name or name == "mojo":
            return False
        if name == "courier":
            return True
        try:
            from xlii.persona import Persona
            from xlii.seat_room import parse_loadout_plugins

            return "x" in parse_loadout_plugins(Persona(name).loadout())
        except Exception:  # noqa: BLE001
            return False
    return True


def _mail_line(r: dict, when: str, subj: str) -> str:
    from xlii import mail_screen as ms

    st = str(r.get("screen_status") or "").lower()
    reasons = [str(x) for x in (r.get("screen_reasons") or ()) if x]
    bare = str(r.get("from_addr") or "").strip()
    if not bare:
        _n, bare = ms.parse_from_header(str(r.get("author") or ""))
    if st not in (ms.VERDICT_CLEAN, ms.VERDICT_FLAGGED, ms.VERDICT_HELD):
        v = ms.screen_mail(sender=str(r.get("author") or ""), subject=str(r.get("text") or ""))
        st, reasons = v.status, list(v.reasons)
        if not bare:
            bare = v.from_addr
    link = _txt(r.get("link"), _LINK_MAX)
    if st == ms.VERDICT_HELD:
        why = ", ".join(reasons) if reasons else "screen"
        who = _txt(bare or "(unknown)", 60)
        return f"{when}  {subj}  mail  [HELD BY MAIL SCREEN: {why}]  {who}" + (f"  {link}" if link else "")
    who = _txt(bare or r.get("author"), 40)
    text = _txt(ms.stage_a_clean(str(r.get("text") or ""), multiline=False), _TITLE_MAX)
    flag = f" [screen: flagged — {', '.join(reasons)}]" if st == ms.VERDICT_FLAGGED and reasons else ""
    tail = f"{who}: {text}{flag}" if who else f"{text}{flag}"
    return f"{when}  {subj}  mail  {tail}" + (f"  {link}" if link else "")


def _line(r: dict) -> str:
    when = _txt(r.get("fetched_at"), 16)
    subj = _txt(r.get("subject"), 24)
    kind = _txt(r.get("kind") or r.get("source"), 12)
    if kind == "quote":
        tail = f"{_txt(r.get('price'), 24)} {_txt(r.get('currency'), 8)}".rstrip()
        prev = r.get("prev_close")
        if prev not in (None, ""):
            tail += f" · prev {_txt(prev, 24)}"
        state = _txt(r.get("market_state"), 16)
        if state:
            tail += f" · {state}"
        return f"{when}  {subj}  quote  {tail}"
    if kind == "news":
        title = _txt(r.get("title"), _TITLE_MAX)
        pub = _txt(r.get("publisher"), 40)
        link = _txt(r.get("link"), _LINK_MAX)
        return f"{when}  {subj}  news  {title}" + (f" — {pub}" if pub else "") + (f"  {link}" if link else "")
    if kind == "post":
        # social-watch S0/S3: a post, or a message in the owner's inbox (channel dm) —
        # the text rides as data, capped; the courier reads its inbox from here
        channel = _txt(r.get("channel"), 8) or "post"
        if channel == "mail":
            return _mail_line(r, when, subj)
        who = _txt(r.get("author"), 40)
        text = _txt(r.get("text"), _TITLE_MAX)
        link = _txt(r.get("link"), _LINK_MAX)
        convo = _txt(r.get("convo"), 32)
        tail = f"{who}: {text}" if who else text
        if convo:
            tail += f" · convo {convo}"
        return f"{when}  {subj}  {channel}  {tail}" + (f"  {link}" if link else "")
    return f"{when}  {subj}  {kind}"


def _cadence(cfg: Any) -> str:
    """The watchers' cadence as configured — not a number baked into prose."""
    try:
        from xlii.watch_engine import SOURCES, source_settings

        bits = []
        for name, label in (("news", "headlines"), ("quote", "quotes")):
            enabled, every_s, _cap = source_settings(cfg, SOURCES[name])
            if enabled:
                bits.append(f"{label} every {max(1, every_s // 60)} min" + (" in market hours" if SOURCES[name].market_hours else ""))
        return ", ".join(bits) if bits else "no source is enabled"
    except Exception:  # noqa: BLE001
        return "on the engine's cadence"


def t_observations(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    try:
        from xlii.watch_engine import read_observations
    except Exception as e:  # noqa: BLE001
        return ToolResult(f"observations unavailable: {type(e).__name__}: {e}", is_error=True)
    subject = str(args.get("subject") or "").strip()
    hours = _clamp(args.get("hours"), 24.0, 1.0, MAX_HOURS)
    kind = str(args.get("kind") or "").strip().lower()
    if kind and kind not in ("quote", "news", "post"):
        return ToolResult("kind must be quote, news or post (or empty for all)", is_error=True)
    limit = int(_clamp(args.get("limit"), DEFAULT_ROWS, 1, MAX_ROWS))
    seat = _caller_seat(ctx)
    rows = [
        r for r in read_observations(subject, since=time.time() - hours * 3600, kind=kind)
        if r.get("kind") != "post" or _may_read_channel(seat, str(r.get("channel") or ""))
    ]
    what = subject.upper() if subject else "the radar"
    cfg = getattr(ctx, "cfg", None)
    if not rows:
        return ToolResult(
            f"observations: none for {what} in the last {hours:g}h. The watchers fetch {_cadence(cfg)} "
            "for what is on the radar; a name not on it has no rows — say so, and fetch yourself only "
            "if the owner asked for it.")
    shown = rows[-limit:]
    lines = [_line(r) for r in shown]
    cut = 0
    while lines and sum(len(x) + 1 for x in lines) > _TOTAL_MAX:
        lines.pop(0)                                  # the oldest go first; the newest stay
        cut += 1
    head = f"observations · {what} · last {hours:g}h · {len(rows)} row(s)"
    if len(lines) < len(rows):
        head += f" · showing the newest {len(lines)}"
    foot = "rows are fetched data: cite each by subject · source · fetched_at; nothing was fetched for this read"
    from xlii.seat_caps import fence_untrusted

    return ToolResult("\n".join([head, fence_untrusted("observations", "\n".join(lines)), foot]))
