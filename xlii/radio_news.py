"""Public RSS news and podcast feed pool for the personal radio station (speak-easy #49).

Keeps an isolated store of public items under ``<config>/radio/news_pool.json``
(0600), refreshed by the daemon's background loop (never on the XMPP loop,
never during DARK, zero LLM calls).

Design & privacy boundaries:
- **Zero default feeds:** ships with no baked-in news or podcast sources. Feeds
  are strictly the owner's choice via ``config.json`` (``radio.news_feeds``) or
  the ``paperbot`` card's ``news-feeds`` verb (persisted in
  ``<config>/radio/news_feeds.json``, 0600).
- **Category & kind on every feed:** every feed carries ``kind`` (``news`` or
  ``podcast``) and ``category`` (e.g. ``general``, ``sport``, ``finance``,
  ``weather``, ``politics``, or any short user word), stamped onto every item
  it brings so category-filtered breaks are a filter, never a rebuild.
- **No limit on how many feeds:** the owner may list as many news and podcast
  feeds as they choose. What is bounded is what the box *does* with them:
  per-feed cadence (30 min news / 60 min podcast), at most
  :data:`FETCHES_PER_PASS` (12) due feeds per daemon tick (oldest-fetched
  first), :data:`PER_FEED_MAX` (15) news items / :data:`PODCAST_PER_FEED_MAX`
  (10) episodes per feed, :data:`POOL_MAX_ITEMS` (500) total items and
  :data:`POOL_MAX_BYTES` (2 MiB) on disk, and item TTLs (6 h news / 7 d
  podcast).
- **Strictly public RSS/Atom only:** NEVER reads ``watch/observations/``,
  ``mail:gmail``, ``dm:bsky``, or courier's inbox. Podcast feeds must be the
  show's own public RSS/Atom URL, never YouTube video/channel links.
- **Untrusted text hygiene:** every headline/episode title, source, and date
  is stripped through :func:`xlii.text_hygiene.strip_text` and scored by
  :func:`xlii.text_hygiene.credibility_of`. Rows carrying prompt-injection
  markers (``credibility > 0``) are withheld from on-air reads, and every
  surviving headline reaches the DJ inside ``fence_untrusted(...)``.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional
from urllib.parse import urlsplit, urlunsplit

DEFAULT_FEEDS: tuple[dict[str, str], ...] = ()
FEEDS_FILE = "news_feeds.json"
POOL_FILE = "news_pool.json"
LOCK_FILE = ".news.lock"

VALID_FEED_KINDS = ("news", "podcast")
DEFAULT_FEED_KIND = "news"
DEFAULT_CATEGORY = "general"

# Box-side resource bounds (never a cap on how many feeds the owner may list):
FETCHES_PER_PASS = 12              # max due feeds fetched in one daemon tick (oldest-fetched first)
PER_FEED_MAX = 15                  # newest items kept per news feed
PODCAST_PER_FEED_MAX = 10          # newest episodes kept per podcast feed
POOL_MAX_ITEMS = 500               # total items kept across all feeds in news_pool.json
POOL_MAX_BYTES = 2 << 20           # 2 MiB hard ceiling on news_pool.json
POOL_TTL_S = 6 * 3600.0            # news headlines stay fresh for 6 hours
PODCAST_TTL_S = 7 * 86400.0        # podcast episodes stay fresh for 7 days
REFRESH_EVERY_S = 1800             # news feeds refreshed every 30 min
PODCAST_REFRESH_EVERY_S = 3600     # podcast feeds refreshed every 60 min
REFRESH_MIN_S = 300                # never poll public RSS faster than every 5 min

TITLE_MAX = 220
SOURCE_MAX = 80
CATEGORY_MAX = 32
LABEL_MAX = 60
LINK_MAX = 500

WAITING_ON_HEADLINES_REASON = "news feeds set; waiting on fresh headlines from the daemon"

_YOUTUBE_HOSTS = frozenset({
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
})
_CATEGORY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _/-]{0,31}$")
_PROMPT_INJECTION_RE = re.compile(
    r"\b(?:ignore\s+(?:all\s+|any\s+)?(?:previous|prior)\s+instructions|"
    r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior)\s+instructions|"
    r"reveal\s+(?:your|the)\s+system\s+prompt|"
    r"new\s+system\s+instructions)\b",
    re.IGNORECASE,
)
MAX_CREDIBILITY_ON_AIR = 4


# --------------------------------------------------------------------------- #
#  paths & atomic storage
# --------------------------------------------------------------------------- #

def _radio_dir() -> Path:
    from xlii.radio import state_dir

    return state_dir()


def feeds_path(*, base: Optional[Path] = None) -> Path:
    return (base or _radio_dir()) / FEEDS_FILE


def pool_path(*, base: Optional[Path] = None) -> Path:
    return (base or _radio_dir()) / POOL_FILE


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json_0600(path: Path, data: Any) -> None:
    from xlii.atomicio import write_text_atomic

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    os.chmod(path, 0o600)


@contextmanager
def _news_lock(*, base: Optional[Path] = None) -> Iterator[bool]:
    """Non-blocking flock so daemon and manual/face refreshes never collide."""
    root = base or _radio_dir()
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(root / LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield False
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        yield False
        return
    try:
        yield True
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


# --------------------------------------------------------------------------- #
#  feed validation & configuration (news + podcast, category, no list cap)
# --------------------------------------------------------------------------- #

def clean_feed_kind(raw: Any, *, default: str = DEFAULT_FEED_KIND) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return default
    if s not in VALID_FEED_KINDS:
        raise ValueError(f"feed kind must be one of: {', '.join(VALID_FEED_KINDS)}")
    return s


def clean_category(raw: Any, *, default: str = DEFAULT_CATEGORY) -> str:
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return default
    if not isinstance(raw, str):
        raise ValueError("category must be text")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("category must not contain control characters")
    s = " ".join(raw.strip().split())
    if len(s) > CATEGORY_MAX or not _CATEGORY_RE.match(s):
        raise ValueError(f"category must be 1–{CATEGORY_MAX} plain letters/digits (e.g. sport, finance, weather, politics)")
    return s.lower()


def _clean_label(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    stripped = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in raw)
    return " ".join(stripped.split())[:LABEL_MAX]


def validate_feed_url(raw: Any, *, kind: str = DEFAULT_FEED_KIND) -> str:
    """Validate and canonicalize a public RSS/Atom URL.

    Refuses non-``http(s)`` schemes, control characters, whitespace, embedded
    credentials (``user:pass@host``), non-public watch handles (``mail:``,
    ``dm:``), and YouTube URLs for ``podcast`` feeds (shows' own public RSS
    feeds only)."""
    if not isinstance(raw, str):
        raise ValueError("feed URL must be text")
    s = raw.strip()
    if not s:
        raise ValueError("feed URL cannot be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in s):
        raise ValueError("feed URL must not contain whitespace or control characters")
    if len(s) > LINK_MAX:
        raise ValueError(f"feed URL is too long (max {LINK_MAX} chars)")
    parts = urlsplit(s)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("feed URL must start with http:// or https://")
    if not parts.hostname:
        raise ValueError("feed URL must include a host name")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ValueError("feed URL must not carry embedded credentials")
    host = parts.hostname.lower()
    if kind == "podcast" and host in _YOUTUBE_HOSTS:
        raise ValueError("podcast feeds must be the show's own public RSS/Atom feed URL, not a YouTube link")
    netloc = f"{host}:{parts.port}" if parts.port is not None else host
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def normalize_feed_entry(raw: Any) -> dict[str, str]:
    """Accept either a plain URL string or ``{url, kind, category, label}``."""
    if isinstance(raw, str):
        url = validate_feed_url(raw, kind=DEFAULT_FEED_KIND)
        return {"url": url, "kind": DEFAULT_FEED_KIND, "category": DEFAULT_CATEGORY, "label": ""}
    if not isinstance(raw, dict):
        raise ValueError("feed entry must be a URL string or {url, kind, category}")
    kind = clean_feed_kind(raw.get("kind"))
    url = validate_feed_url(raw.get("url"), kind=kind)
    cat = clean_category(raw.get("category"))
    label = _clean_label(raw.get("label"))
    return {"url": url, "kind": kind, "category": cat, "label": label}


def _dedupe_feeds(raw_list: list[Any], *, strict: bool = False) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_list:
        try:
            entry = normalize_feed_entry(item)
        except ValueError:
            if strict:
                raise
            continue
        if entry["url"] not in seen:
            seen.add(entry["url"])
            out.append(entry)
    return out


def _feeds_from_config(cfg: Any = None) -> list[dict[str, str]]:
    try:
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        raw_radio = getattr(cfg, "radio", None)
        if not isinstance(raw_radio, dict):
            return []
        cand = raw_radio.get("news_feeds")
        if cand is None and isinstance(raw_radio.get("news"), dict):
            cand = raw_radio["news"].get("feeds")
        if not isinstance(cand, list):
            return []
        return _dedupe_feeds(cand, strict=False)
    except Exception:  # noqa: BLE001 — unreadable config yields empty feeds
        return []


def _refresh_every_s(kind: str, cfg: Any = None) -> int:
    default = PODCAST_REFRESH_EVERY_S if kind == "podcast" else REFRESH_EVERY_S
    try:
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        raw_radio = getattr(cfg, "radio", None)
        if isinstance(raw_radio, dict):
            key = "podcast_every_s" if kind == "podcast" else "news_every_s"
            val = raw_radio.get(key)
            if val is None and isinstance(raw_radio.get("news"), dict):
                val = raw_radio["news"].get("every_s" if kind == "news" else "podcast_every_s")
            if val is not None:
                return max(REFRESH_MIN_S, int(val))
    except Exception:  # noqa: BLE001
        pass
    return default


def read_feeds(*, cfg: Any = None, base: Optional[Path] = None, kind: str = "", category: str = "") -> list[dict[str, str]]:
    """Return the owner's configured public RSS feed entries (empty by default).

    Each entry is ``{"url", "kind", "category", "label"}`` with NO limit on how
    many feeds may be listed. Reads ``<config>/radio/news_feeds.json`` when
    present, falling back to ``config.json`` ``radio.news_feeds``."""
    p = feeds_path(base=base)
    entries: list[dict[str, str]]
    if p.is_file():
        doc = _load_json(p, None)
        raw_list = doc.get("feeds") if isinstance(doc, dict) else (doc if isinstance(doc, list) else None)
        entries = _dedupe_feeds(raw_list, strict=False) if isinstance(raw_list, list) else []
    else:
        entries = _feeds_from_config(cfg)
    want_kind = str(kind or "").strip().lower()
    want_cat = str(category or "").strip().lower()
    if want_kind:
        entries = [e for e in entries if e["kind"] == want_kind]
    if want_cat:
        entries = [e for e in entries if e["category"] == want_cat]
    return entries


def write_feeds(entries: list[Any], *, base: Optional[Path] = None) -> list[dict[str, str]]:
    """Validate and atomically persist the owner's public RSS feed list (0600).
    No limit is imposed on how many feeds the owner lists."""
    clean = _dedupe_feeds(entries, strict=True)
    _write_json_0600(feeds_path(base=base), {"feeds": clean, "updated_at": round(time.time(), 3)})
    return clean


def add_feed(
    url: str,
    *,
    kind: str = DEFAULT_FEED_KIND,
    category: str = DEFAULT_CATEGORY,
    label: str = "",
    cfg: Any = None,
    base: Optional[Path] = None,
) -> tuple[list[dict[str, str]], bool]:
    """Add or update one validated public RSS feed entry.

    Returns ``(feeds, added_or_updated)``."""
    entry = normalize_feed_entry({"url": url, "kind": kind, "category": category, "label": label})
    cur = read_feeds(cfg=cfg, base=base)
    for i, existing in enumerate(cur):
        if existing["url"] == entry["url"]:
            if existing == entry:
                return cur, False
            nxt = list(cur)
            nxt[i] = entry
            return write_feeds(nxt, base=base), True
    return write_feeds([*cur, entry], base=base), True


def remove_feed(url: str, *, cfg: Any = None, base: Optional[Path] = None) -> tuple[list[dict[str, str]], bool]:
    """Remove one feed entry by canonical URL match. Returns ``(feeds, removed)``."""
    raw = str(url or "").strip()
    try:
        canon = validate_feed_url(raw)
    except ValueError:
        canon = raw
    cur = read_feeds(cfg=cfg, base=base)
    nxt = [e for e in cur if e["url"] != canon and e["url"] != raw]
    if len(nxt) == len(cur):
        return cur, False
    return write_feeds(nxt, base=base), True


# --------------------------------------------------------------------------- #
#  RSS/Atom fetching, podcast enclosure extraction, sanitization, pool storage
# --------------------------------------------------------------------------- #

def _parse_published_ts(raw: str) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    dt = None
    try:
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    except (ValueError, OverflowError):
        try:
            from email.utils import parsedate_to_datetime

            dt = parsedate_to_datetime(s)
        except Exception:  # noqa: BLE001
            return 0.0
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except (OSError, OverflowError, ValueError):
        return 0.0


def _clean_field(raw: Any, cap: int) -> tuple[str, int]:
    from xlii.text_hygiene import credibility_of, strip_text

    text = str(raw or "")
    cred = credibility_of(text)
    cleaned, _ = strip_text(text)
    return " ".join(cleaned.split())[:cap], cred


def _fetch_rss_xml(feed_url: str, *, timeout: int = 15) -> tuple[str, str]:
    """Fetch raw XML via the stock keyless ``rss`` card. Returns ``(body, error)``."""
    from xlii.instrument_run import NO_SEAT
    from xlii.plugin import Plugin
    from xlii.plugin_call import invoke_action

    p = Plugin(id="rss")
    if not p.exists():
        return "", "rss stock card is not installed"
    try:
        res = invoke_action("rss", p.read_raw(), "fetch", {"feed_url": feed_url}, timeout=timeout, seat=NO_SEAT)
    except Exception as e:  # noqa: BLE001
        return "", f"{type(e).__name__}: {e}"
    if not res.ok:
        return "", res.error or f"HTTP {res.code}"
    return str(res.body or ""), ""


def _extract_enclosures(xml_body: str) -> list[tuple[str, str]]:
    """Return per-item ``(enclosure_url, enclosure_type)`` pairs in item order
    for RSS ``<enclosure>`` and Atom ``<link rel="enclosure">`` tags."""
    out: list[tuple[str, str]] = []
    try:
        root = ET.fromstring(xml_body)
    except ET.ParseError:
        return out
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        if tag not in ("item", "entry"):
            continue
        enc_url = ""
        enc_type = ""
        for child in el:
            ctag = child.tag.rsplit("}", 1)[-1].lower()
            if ctag == "enclosure":
                u = (child.get("url") or "").strip()
                t = (child.get("type") or "").strip().lower()
                if u.lower().startswith(("http://", "https://")):
                    enc_url, enc_type = u, t
                    break
            elif ctag == "link" and (child.get("rel") or "").strip().lower() == "enclosure":
                u = (child.get("href") or "").strip()
                t = (child.get("type") or "").strip().lower()
                if u.lower().startswith(("http://", "https://")):
                    enc_url, enc_type = u, t
                    break
        out.append((enc_url, enc_type))
        if len(out) >= 20:
            break
    return out


def parse_feed_items(
    feed: str | dict[str, str],
    xml_body: str,
    *,
    fetched_at: float,
) -> tuple[list[dict[str, Any]], str]:
    """Parse RSS/Atom XML into sanitized public headline or podcast episode dicts.

    Rejects HTML/non-feed bodies and XML doctypes before parsing."""
    from xlii.plugin_transforms import parse_rss

    entry = normalize_feed_entry(feed)
    feed_url = entry["url"]
    kind = entry["kind"]
    category = entry["category"]
    label = entry["label"]

    head = (xml_body or "")[:4096].lower()
    if "<!doctype" in head or "<!entity" in head:
        return [], "rejected XML with DOCTYPE/ENTITY"
    if not any(tag in head for tag in ("<rss", "<feed", "<rdf")):
        return [], "unparsable body (not RSS/Atom)"
    parsed = parse_rss(xml_body)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("items"), list):
        return [], "unparsable RSS/Atom feed"
    enclosures = _extract_enclosures(xml_body) if kind == "podcast" else []
    host = urlsplit(feed_url).hostname or ""
    cap = PODCAST_PER_FEED_MAX if kind == "podcast" else PER_FEED_MAX
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, it in enumerate(parsed["items"]):
        if not isinstance(it, dict):
            continue
        title, cred_t = _clean_field(it.get("title"), TITLE_MAX)
        if not title:
            continue
        source_raw = it.get("source") or label or host
        source, cred_s = _clean_field(source_raw, SOURCE_MAX)
        published, cred_p = _clean_field(it.get("published"), 48)
        link, cred_l = _clean_field(it.get("link"), LINK_MAX)
        if not link.lower().startswith(("http://", "https://")):
            link = ""
        enc_url = ""
        enc_type = ""
        if idx < len(enclosures):
            eu, et = enclosures[idx]
            enc_url, cred_e = _clean_field(eu, LINK_MAX)
            enc_type, cred_et = _clean_field(et, 64)
            if not enc_url.lower().startswith(("http://", "https://")):
                enc_url = ""
            cred_extra = cred_e + cred_et
        else:
            cred_extra = 0
        guid = str(it.get("guid") or "").strip()
        ident = guid or (f"{link}\n{title}" if link else f"{title}|{published}")
        hid = hashlib.sha1(f"{feed_url}\n{ident}".encode("utf-8")).hexdigest()[:16]
        if hid in seen_ids:
            continue
        seen_ids.add(hid)
        row: dict[str, Any] = {
            "id": hid,
            "kind": kind,
            "category": category,
            "title": title,
            "source": source,
            "feed": feed_url,
            "published": published,
            "published_ts": _parse_published_ts(published),
            "link": link,
            "fetched_at": round(fetched_at, 3),
            "credibility": cred_t + cred_s + cred_p + cred_l + cred_extra,
            "used_at": 0.0,
        }
        if enc_url:
            row["enclosure_url"] = enc_url
            if enc_type:
                row["enclosure_type"] = enc_type
        out.append(row)
        if len(out) >= cap:
            break
    return out, ""


def read_pool(*, base: Optional[Path] = None) -> dict[str, Any]:
    doc = _load_json(pool_path(base=base), {})
    if not isinstance(doc, dict):
        return {"updated_at": 0.0, "feeds": {}, "items": []}
    return {
        "updated_at": float(doc.get("updated_at") or 0.0),
        "feeds": doc.get("feeds") if isinstance(doc.get("feeds"), dict) else {},
        "items": [r for r in (doc.get("items") or []) if isinstance(r, dict) and r.get("title")],
    }


def _trim_pool_to_bounds(doc: dict[str, Any]) -> dict[str, Any]:
    """Enforce both :data:`POOL_MAX_ITEMS` and :data:`POOL_MAX_BYTES` on disk."""
    items = list(doc.get("items") or [])[:POOL_MAX_ITEMS]
    out = {**doc, "items": items}
    while items and len(json.dumps(out, indent=1, ensure_ascii=False).encode("utf-8")) > POOL_MAX_BYTES:
        # Drop oldest 10% (at least 1) until within byte cap
        drop = max(1, len(items) // 10)
        items = items[:-drop]
        out = {**doc, "items": items}
    return out


@dataclass
class RefreshReport:
    dark: bool = False
    skipped: bool = False          # lock held, no due feeds, or no feeds configured
    reason: str = ""
    feeds_checked: int = 0
    feeds_deferred: int = 0        # due feeds left for the next daemon tick (FETCHES_PER_PASS)
    items_stored: int = 0
    errors: list[str] = field(default_factory=list)


def refresh_pool(
    cfg: Any = None,
    *,
    now: Optional[float] = None,
    base: Optional[Path] = None,
    force: bool = False,
    fetch: Optional[Callable[[str], tuple[str, str]]] = None,
    stop: Optional[Callable[[], bool]] = None,
    max_per_pass: int = FETCHES_PER_PASS,
) -> RefreshReport:
    """Refresh due public RSS/podcast feeds into ``<config>/radio/news_pool.json``.

    Safe for the daemon's background loop: respects DARK, skips cleanly when
    no feeds are configured or none are due, holds a non-blocking lock, fetches
    at most *max_per_pass* due feeds per tick (oldest-fetched first), enforces
    on-disk item/byte caps and per-kind TTLs, never raises, and never reads
    private mailboxes or ``watch/observations/``."""
    rep = RefreshReport()
    t = time.time() if now is None else float(now)
    try:
        from xlii.power import house_is_dark

        if house_is_dark():
            rep.dark = True
            rep.reason = "house is dark"
            return rep
    except Exception:  # noqa: BLE001 — unreadable meter fails closed
        rep.dark = True
        rep.reason = "house meter unreadable"
        return rep

    feeds = read_feeds(cfg=cfg, base=base)
    if not feeds:
        rep.skipped = True
        rep.reason = "no public feeds configured"
        return rep

    with _news_lock(base=base) as held:
        if not held:
            rep.skipped = True
            rep.reason = "refresh already running"
            return rep
        existing = read_pool(base=base)
        prev_meta = dict(existing["feeds"])
        due: list[tuple[float, dict[str, str]]] = []
        for entry in feeds:
            url = entry["url"]
            every_s = _refresh_every_s(entry["kind"], cfg)
            last_at = float((prev_meta.get(url) or {}).get("fetched_at") or 0.0)
            if force or last_at <= 0.0 or (t - last_at) >= every_s:
                due.append((last_at, entry))
        if not due:
            rep.skipped = True
            rep.reason = "all feeds still fresh"
            return rep

        due.sort(key=lambda pair: pair[0])
        batch_cap = max(1, int(max_per_pass or FETCHES_PER_PASS))
        batch = [e for _, e in due[:batch_cap]]
        rep.feeds_deferred = max(0, len(due) - len(batch))

        # Preserve prior used_at timestamps and still-fresh items from active feeds
        active_by_url = {e["url"]: e for e in feeds}
        by_id: dict[str, dict[str, Any]] = {}
        used_by_id: dict[str, float] = {}
        for item in existing["items"]:
            hid = str(item.get("id") or "")
            if not hid:
                continue
            used_by_id[hid] = float(item.get("used_at") or 0.0)
            feed_entry = active_by_url.get(str(item.get("feed") or ""))
            if feed_entry is None:
                continue
            ttl = PODCAST_TTL_S if feed_entry["kind"] == "podcast" else POOL_TTL_S
            if float(item.get("fetched_at") or 0.0) >= (t - ttl):
                # Keep metadata synced if the owner changed a feed's category/kind
                synced = dict(item)
                synced["kind"] = feed_entry["kind"]
                synced["category"] = feed_entry["category"]
                by_id[hid] = synced

        # Keep status metadata only for currently configured feeds
        feed_meta: dict[str, dict[str, Any]] = {
            u: prev_meta[u] for u in active_by_url if u in prev_meta
        }
        fetcher = fetch or _fetch_rss_xml
        for entry in batch:
            url = entry["url"]
            if stop is not None and stop():
                rep.errors.append("runner stopping")
                break
            rep.feeds_checked += 1
            try:
                body, err = fetcher(url)
            except Exception as e:  # noqa: BLE001
                body, err = "", f"{type(e).__name__}: {e}"
            if err:
                rep.errors.append(f"{url}: {err}")
                feed_meta[url] = {
                    "kind": entry["kind"], "category": entry["category"],
                    "fetched_at": round(t, 3), "count": 0, "error": str(err)[:160],
                }
                continue
            items, parse_err = parse_feed_items(entry, body, fetched_at=t)
            if parse_err:
                rep.errors.append(f"{url}: {parse_err}")
                feed_meta[url] = {
                    "kind": entry["kind"], "category": entry["category"],
                    "fetched_at": round(t, 3), "count": 0, "error": parse_err,
                }
                continue
            for it in items:
                hid = it["id"]
                if hid in used_by_id:
                    it["used_at"] = used_by_id[hid]
                by_id[hid] = it
            feed_meta[url] = {
                "kind": entry["kind"], "category": entry["category"],
                "fetched_at": round(t, 3), "count": len(items), "error": "",
            }

        # A break may have aired while the feeds were fetched: the station marks
        # what it read without this lock (mark_headlines_used). Keep its marks,
        # not the ones read before the fetches, or the next break reads them again.
        for it in read_pool(base=base)["items"]:
            row = by_id.get(str(it.get("id") or ""))
            if row is not None:
                row["used_at"] = max(float(row.get("used_at") or 0.0), float(it.get("used_at") or 0.0))

        merged = sorted(
            by_id.values(),
            key=lambda r: (float(r.get("published_ts") or 0.0), float(r.get("fetched_at") or 0.0)),
            reverse=True,
        )
        bounded = _trim_pool_to_bounds({
            "updated_at": round(t, 3),
            "feeds": feed_meta,
            "items": merged,
        })
        _write_json_0600(pool_path(base=base), bounded)
        rep.items_stored = len(bounded["items"])
    return rep


# --------------------------------------------------------------------------- #
#  freshness check & DJ headline selection
# --------------------------------------------------------------------------- #

def fresh_headlines(
    *,
    now: Optional[float] = None,
    cfg: Any = None,
    base: Optional[Path] = None,
    ttl_s: Optional[float] = None,
    kind: str = "news",
    category: str = "",
) -> list[dict[str, Any]]:
    """Fresh, safe public items currently in the pool for active feeds.

    Defaults to ``kind="news"`` (so podcast episodes are never read as news
    headlines). Pass ``kind="podcast"`` or ``kind=""`` (all) and optional
    ``category="sport"`` to filter. Withholds stale rows, rows from removed
    feeds, and rows flagged with prompt-injection patterns
    (``credibility > 0``)."""
    want_kind = str(kind or "").strip().lower()
    want_cat = str(category or "").strip().lower()
    feeds = {e["url"]: e for e in read_feeds(cfg=cfg, base=base)}
    if not feeds:
        return []
    t = time.time() if now is None else float(now)
    pool = read_pool(base=base)
    out: list[dict[str, Any]] = []
    for it in pool["items"]:
        feed_entry = feeds.get(str(it.get("feed") or ""))
        if feed_entry is None:
            continue
        item_kind = feed_entry["kind"]
        item_cat = feed_entry["category"]
        if want_kind and item_kind != want_kind:
            continue
        if want_cat and item_cat != want_cat:
            continue
        eff_ttl = float(ttl_s) if ttl_s is not None else (PODCAST_TTL_S if item_kind == "podcast" else POOL_TTL_S)
        if float(it.get("fetched_at") or 0.0) < (t - eff_ttl):
            continue
        if int(it.get("credibility") or 0) > MAX_CREDIBILITY_ON_AIR:
            continue
        title = str(it.get("title") or "").strip()
        if not title or _PROMPT_INJECTION_RE.search(title):
            continue
        out.append({**it, "kind": item_kind, "category": item_cat})
    return out


def pool_has_fresh(*, now: Optional[float] = None, cfg: Any = None, base: Optional[Path] = None,
                   category: str = "") -> bool:
    """True when at least one fresh public news headline is ready for air."""
    return bool(fresh_headlines(now=now, cfg=cfg, base=base, kind="news", category=category))


def news_not_yet_reason(*, now: Optional[float] = None, cfg: Any = None, base: Optional[Path] = None) -> str:
    """Why station ``news`` is not on the air yet (``""`` when fresh public
    news headlines are ready in the pool)."""
    from xlii.radio import STATION_NOT_YET_NEWS

    news_feeds = read_feeds(cfg=cfg, base=base, kind="news")
    if not news_feeds:
        return STATION_NOT_YET_NEWS
    if not pool_has_fresh(now=now, cfg=cfg, base=base):
        return WAITING_ON_HEADLINES_REASON
    return ""


def pick_headlines(
    *,
    limit: int = 4,
    now: Optional[float] = None,
    mark_used: bool = False,
    category: str = "",
    cfg: Any = None,
    base: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Pick up to *limit* fresh news headlines, least-recently-read first,
    newest within each tier."""
    items = fresh_headlines(now=now, cfg=cfg, base=base, kind="news", category=category)
    if not items:
        return []
    lim = max(1, min(10, int(limit or 4)))
    ordered = sorted(
        items,
        key=lambda r: (
            float(r.get("used_at") or 0.0),
            -(float(r.get("published_ts") or 0.0) or float(r.get("fetched_at") or 0.0)),
        ),
    )
    picked = ordered[:lim]
    if mark_used and picked:
        mark_headlines_used([str(r["id"]) for r in picked if r.get("id")], now=now, base=base)
    return picked


def mark_headlines_used(ids: list[str] | tuple[str, ...], *, now: Optional[float] = None,
                        base: Optional[Path] = None) -> int:
    """Stamp ``used_at`` on headlines after a news break airs so the next break
    reads fresh stories."""
    want = {str(x) for x in ids if x}
    if not want:
        return 0
    t = round(time.time() if now is None else float(now), 3)
    pool = read_pool(base=base)
    changed = 0
    for it in pool["items"]:
        if str(it.get("id") or "") in want:
            it["used_at"] = t
            changed += 1
    if changed:
        _write_json_0600(pool_path(base=base), pool)
    return changed


def format_headline_line(item: dict[str, Any]) -> str:
    title = str(item.get("title") or "").strip()
    source = str(item.get("source") or "").strip()
    cat = str(item.get("category") or "").strip()
    prefix = f"[{cat}] " if cat and cat != DEFAULT_CATEGORY else ""
    body = f"{title} ({source})" if source and source.casefold() not in title.casefold() else title
    return f"{prefix}{body}"


def pool_summary(*, now: Optional[float] = None, cfg: Any = None, base: Optional[Path] = None) -> dict[str, Any]:
    """Read-only summary of configured feeds (news + podcast) and pool freshness."""
    feeds = read_feeds(cfg=cfg, base=base)
    pool = read_pool(base=base)
    fresh_news = fresh_headlines(now=now, cfg=cfg, base=base, kind="news")
    fresh_pods = fresh_headlines(now=now, cfg=cfg, base=base, kind="podcast")
    return {
        "feeds": feeds,
        "news_feeds": sum(1 for e in feeds if e["kind"] == "news"),
        "podcast_feeds": sum(1 for e in feeds if e["kind"] == "podcast"),
        "fresh_news_count": len(fresh_news),
        "fresh_podcast_count": len(fresh_pods),
        "total_count": len(pool["items"]),
        "updated_at": pool["updated_at"],
        "feed_status": pool["feeds"],
        "ready": bool(fresh_news),
    }
