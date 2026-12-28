"""Paperbot instrument verbs — read-only daemon pool reader and RSS feed curation (speak-easy #53).

Reads ONLY the house's isolated public pool (:mod:`xlii.radio_news` headlines
and :mod:`xlii.pool_sources` card readings). Never fetches over the network in
``pool``, never opens the vault, and never reads ``watch/observations/`` or
courier's private mailboxes. Feed curation (``news-feeds``) stays behind
``plan: true`` on ``paperbot.md`` (the owner's line every time).
"""

from __future__ import annotations

import datetime
import math
import sys
import time
from typing import Any, Optional
from urllib.parse import urlsplit

from xlii.instrument_scripts import Parser, Refusal, play

_HOURS_DEFAULT = 24.0
_HOURS_MAX = 24.0 * 30.0
_LIMIT_DEFAULT = 25
_LIMIT_MAX = 50


def _clean(raw: Any, cap: int) -> str:
    s = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in str(raw or ""))
    return " ".join(s.split())[:cap]


def _safe_link(raw: Any) -> str:
    s = _clean(raw, 500)
    if not s or any(ch.isspace() for ch in s):
        return ""
    if not s.lower().startswith(("https://", "http://")):
        return ""
    return s


def _parse_hours(raw: Any) -> float:
    s = str(raw or "").strip()
    if not s:
        return _HOURS_DEFAULT
    try:
        val = float(s)
    except ValueError:
        raise Refusal(f"hours must be a number between 1 and {int(_HOURS_MAX)}") from None
    if not math.isfinite(val) or val < 1.0 or val > _HOURS_MAX:
        raise Refusal(f"hours must be between 1 and {int(_HOURS_MAX)}")
    return val


def _parse_limit(raw: Any) -> int:
    s = str(raw or "").strip()
    if not s:
        return _LIMIT_DEFAULT
    try:
        val = int(s)
    except ValueError:
        raise Refusal(f"limit must be an integer between 1 and {_LIMIT_MAX}") from None
    if val < 1 or val > _LIMIT_MAX:
        raise Refusal(f"limit must be between 1 and {_LIMIT_MAX}")
    return val


def _fmt_ts(ts: float) -> str:
    if ts <= 0:
        return ""
    try:
        return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    except (OSError, OverflowError, ValueError):
        return ""


def _source_label(entry: dict[str, str]) -> str:
    lbl = _clean(entry.get("label"), 48)
    if lbl:
        return lbl
    host = (urlsplit(entry.get("url") or "").hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return _clean(host or "feed", 48)


def v_pool(a: Any) -> str:
    """Read fresh public headlines and/or daemon pool readings (strictly read-only;
    never fetches past the pool and never touches the vault)."""
    from xlii import pool_sources as ps
    from xlii import radio_news as rn

    what = str(getattr(a, "what", "") or "all").strip().lower()
    if what not in ("all", "headlines", "readings"):
        raise Refusal("what must be one of: all, headlines, readings")
    category = _clean(getattr(a, "category", ""), 32).lower()
    kind = _clean(getattr(a, "kind", ""), 32).lower()
    hours = _parse_hours(getattr(a, "hours", ""))
    limit = _parse_limit(getattr(a, "limit", ""))

    t = time.time()
    want_headlines = (what in ("all", "headlines")) and (not kind or kind in rn.VALID_FEED_KINDS)
    want_readings = (what in ("all", "readings")) and (not kind or kind not in rn.VALID_FEED_KINDS or what == "readings")

    sections: list[str] = []

    if want_headlines:
        h_kind = kind if kind in rn.VALID_FEED_KINDS else ""
        feeds = rn.read_feeds(kind=h_kind)
        if not feeds:
            sections.append("HEADLINES: no public RSS feeds configured yet.")
        else:
            by_url = {e["url"]: e for e in feeds}
            fresh = rn.fresh_headlines(
                now=t,
                kind=h_kind,
                category=category,
                ttl_s=max(rn.POOL_TTL_S, hours * 3600.0),
            )
            cutoff = t - hours * 3600.0
            rows: list[tuple[float, str, str]] = []
            for row in fresh:
                pub_ts = float(row.get("published_ts") or 0.0)
                fetch_ts = float(row.get("fetched_at") or 0.0)
                ref_ts = pub_ts if pub_ts > 0 else fetch_ts
                if ref_ts < cutoff:
                    continue
                title = _clean(row.get("title"), 220)
                if not title:
                    continue
                feed_meta = by_url.get(str(row.get("feed") or "")) or {}
                src = _clean(row.get("source"), 48) or _source_label(feed_meta)
                rk = _clean(row.get("kind") or feed_meta.get("kind") or "news", 16)
                rc = _clean(row.get("category") or feed_meta.get("category") or rn.DEFAULT_CATEGORY, 32)
                when = _fmt_ts(ref_ts)
                link = _safe_link(row.get("link"))
                bits = [f"- [{rk}/{rc}] {title}", src]
                if when:
                    bits.append(when)
                if link:
                    bits.append(link)
                rows.append((ref_ts, _clean(row.get("id"), 40), " · ".join(bits)))
            rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
            shown = rows[:limit]
            if not shown:
                if not fresh and not category:
                    sections.append(f"HEADLINES: {rn.WAITING_ON_HEADLINES_REASON}")
                else:
                    cat_note = f" in category '{category}'" if category else ""
                    sections.append(f"HEADLINES: none in the last {hours:g}h{cat_note}.")
            else:
                hdr = f"HEADLINES ({len(shown)} of {len(rows)} in last {hours:g}h"
                if category:
                    hdr += f", category={category}"
                if h_kind:
                    hdr += f", kind={h_kind}"
                hdr += "):"
                sections.append("\n".join([hdr, *[r[2] for r in shown]]))

    if want_readings:
        r_kind = kind if (kind and kind not in rn.VALID_FEED_KINDS) else (kind if what == "readings" else "")
        readings = ps.fresh_readings(kind=r_kind, category=category, now=t)
        if readings:
            lines = [f"READINGS ({len(readings)} fresh):"]
            for row in readings:
                rk = _clean(row.get("kind") or "reading", 32)
                rc = _clean(row.get("category") or "general", 32)
                pid = _clean(row.get("plugin_id"), 40)
                fetched_at = float(row.get("fetched_at") or 0.0)
                age_min = max(0, int((t - fetched_at) // 60)) if fetched_at > 0 else 0
                if rk == "weather":
                    body = ps.format_dj_weather_line(row) or _clean(row.get("summary"), 200)
                else:
                    body = _clean(row.get("summary"), 200)
                tag = f"{rk}/{rc}"
                prefix = f"{pid}: " if (pid and rk != "weather") else ""
                lines.append(f"- [{tag}] {prefix}{body} ({age_min}m ago)")
            sections.append("\n".join(lines))
        else:
            if r_kind in ("", "weather") and (not category or category == "weather"):
                why = ps.weather_not_yet_reason(now=t)
                if why:
                    sections.append(f"READINGS: {why}")
                else:
                    sections.append("READINGS: no fresh pool readings.")
            else:
                flt = "/".join(x for x in (r_kind, category) if x)
                sections.append(f"READINGS: no fresh pool readings{f' for {flt}' if flt else ''}.")

    return "\n\n".join(sections) if sections else "pool is empty."


def v_news_feeds(a: Any) -> str:
    """List, add, remove, replace, clear, or refresh public RSS news/podcast
    feeds for the daemon's isolated pool (speak-easy #49, #53)."""
    from xlii import radio_news as rn

    op = str(getattr(a, "op", "") or "list").strip().lower()
    if op not in ("list", "add", "remove", "set", "clear", "refresh"):
        raise Refusal("op must be one of: list, add, remove, set, clear, refresh")

    if op == "list":
        summary = rn.pool_summary()
        feeds = summary["feeds"]
        if not feeds:
            return (
                "no public RSS feeds configured yet (0 news, 0 podcast) — "
                "add one with paperbot news-feeds op=add url=https://... kind=news|podcast category=<word>"
            )
        lines = [
            f"{len(feeds)} feed{'s' if len(feeds) != 1 else ''} "
            f"({summary['news_feeds']} news, {summary['podcast_feeds']} podcast) · "
            f"{summary['fresh_news_count']} fresh headlines · {summary['fresh_podcast_count']} fresh podcast episodes:"
        ]
        st_map = summary["feed_status"]
        for e in feeds:
            meta = st_map.get(e["url"]) or {}
            err = f" · error: {meta['error']}" if meta.get("error") else ""
            lbl = f" ({e['label']})" if e.get("label") else ""
            lines.append(f"- [{e['kind']}/{e['category']}] {e['url']}{lbl}{err}")
        return "\n".join(lines)

    if op == "add":
        url = str(getattr(a, "url", "") or "").strip()
        if not url:
            raise Refusal("url is required for op=add")
        try:
            feeds, changed = rn.add_feed(
                url,
                kind=str(getattr(a, "kind", "") or rn.DEFAULT_FEED_KIND),
                category=str(getattr(a, "category", "") or rn.DEFAULT_CATEGORY),
                label=str(getattr(a, "label", "") or ""),
            )
        except ValueError as e:
            raise Refusal(str(e)) from None
        verb = "saved" if changed else "unchanged"
        return f"feed {verb} ({len(feeds)} configured): {url}"

    if op == "remove":
        url = str(getattr(a, "url", "") or "").strip()
        if not url:
            raise Refusal("url is required for op=remove")
        feeds, removed = rn.remove_feed(url)
        if not removed:
            raise Refusal(f"feed not found in list: {url}")
        return f"removed {url} ({len(feeds)} remaining)"

    if op == "clear":
        rn.write_feeds([])
        return "cleared all station RSS feeds (0 configured)"

    if op == "set":
        raw_urls = str(getattr(a, "urls", "") or "").strip()
        if not raw_urls:
            raise Refusal("urls is required for op=set (comma-separated URLs, or use op=clear)")
        kind = str(getattr(a, "kind", "") or rn.DEFAULT_FEED_KIND)
        category = str(getattr(a, "category", "") or rn.DEFAULT_CATEGORY)
        entries = [{"url": part.strip(), "kind": kind, "category": category}
                   for part in raw_urls.split(",") if part.strip()]
        try:
            feeds = rn.write_feeds(entries)
        except ValueError as e:
            raise Refusal(str(e)) from None
        return f"saved {len(feeds)} feed{'s' if len(feeds) != 1 else ''} ({kind}/{category})"

    # op == "refresh"
    rep = rn.refresh_pool(force=True)
    if rep.dark:
        raise Refusal(f"cannot refresh news pool: {rep.reason}")
    if rep.skipped:
        return f"news pool skipped: {rep.reason}"
    extra = f" · {len(rep.errors)} error(s): {'; '.join(rep.errors[:3])}" if rep.errors else ""
    deferred = f" · {rep.feeds_deferred} deferred to next tick" if rep.feeds_deferred else ""
    return (
        f"refreshed {rep.feeds_checked} feed{'s' if rep.feeds_checked != 1 else ''} · "
        f"{rep.items_stored} items in pool{deferred}{extra}"
    )


def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.paperbot", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)

    sp = sub.add_parser("pool")
    sp.add_argument("--desk", default="")
    sp.add_argument("--what", default="all")
    sp.add_argument("--category", default="")
    sp.add_argument("--kind", default="")
    sp.add_argument("--hours", default="24")
    sp.add_argument("--limit", default="25")
    sp.set_defaults(verb_fn=v_pool)

    sf = sub.add_parser("news-feeds")
    sf.add_argument("--desk", default="")
    sf.add_argument("--op", default="list")
    sf.add_argument("--url", default="")
    sf.add_argument("--urls", default="")
    sf.add_argument("--kind", default="news")
    sf.add_argument("--category", default="general")
    sf.add_argument("--label", default="")
    sf.set_defaults(verb_fn=v_news_feeds)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


__all__ = ["build_parser", "main", "v_news_feeds", "v_pool"]

if __name__ == "__main__":
    sys.exit(main())
