"""The watch engine — xlii keeps watching while the agents sleep (E0).

proposals/watch-engine.md. Code-only **watchers** fetch plugin actions on a
cadence for every subject on the **radar**, into a shared append-only
**observation store**. No model is ever called here: a tick is plugin HTTP
plus files, so a quiet day costs nothing and the brain ledger gains no lines.

Layout under ``<config>/watch/`` (``global_config_dir()``, the brain ledger's
neighbour; one env var, ``XLII_CONFIG_DIR``, isolates all of it):

    radar.json                  what is watched: subject · kind · owner · expiry
    observations/YYYY-MM.jsonl  one row per observation, append-only
    stamps/<source>.json        {"epoch", "day", "count"} — the due gate + the daily cap
    seen/<source>.json          dedupe keys (a headline is one observation per subject, ever)
    .radar.lock                 radar writes are one at a time (CLI, seat door, prune)
    .lock                       one tick at a time across the daemon and the face

Two runners may be up at once (the daemon, and the face's idle tick). The
rule is fabric's: the stamp is written BEFORE the wire, under a non-blocking
lock, so a racing runner skips instead of fetching twice. DARK (the house
meter) stops a tick before it reads anything.

A **source** is a plugin action plus a cadence and a daily cap. Adding a
source is a table row; a plugin not built yet joins the same way.
"""

from __future__ import annotations

import fcntl
import hashlib
import re
from urllib.parse import urlsplit, urlunsplit
import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

WATCH_DIR = "watch"
DEFAULT_KINDS = ("market",)
DEFAULT_TTL_DAYS = 14
TICK_EVERY_S = 60            # how often a runner asks "is anything due?"
MAX_SEEN = 5000              # dedupe keys kept per source
_TRANSIENT = ("network error", "timeout", "could not resolve")

_lock = threading.Lock()


# ----------------------------------------------------------------- paths

def watch_dir() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / WATCH_DIR


def _root(base: Optional[Path]) -> Path:
    return base or watch_dir()


def _day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, data: Any) -> bool:
    from xlii.atomicio import write_text_atomic

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(data, indent=1) + "\n")
        return True
    except OSError:
        return False


# ----------------------------------------------------------------- sources

@dataclass(frozen=True)
class Source:
    """One watcher: a plugin action, how often, how much per day."""

    name: str
    kind: str
    plugin: str
    action: str
    every_s: int
    daily_cap: int
    params: Callable[[dict], dict]            # radar entry → action params
    rows: Callable[[dict, Any], list]         # (radar entry, parsed body) → observation rows
    market_hours: bool = False                # only inside the exchange's day
    accepts: Optional[Callable[[dict], bool]] = None   # which entries of the kind this source serves (None = all)
    ready: Optional[Callable[[dict], str]] = None      # a reason an entry cannot be fetched yet ('' = ready)
    keyless: bool = False                     # its action needs no key, whatever else the card holds (yt_videos)


def _news_params(entry: dict) -> dict:
    q = str(entry.get("label") or entry.get("subject") or "").strip()
    return {"q": f"{q} when:2d"}


def _news_rows(entry: dict, parsed: Any) -> list:
    items = (parsed or {}).get("items") if isinstance(parsed, dict) else None
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        link = str(it.get("link") or "").strip()
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        out.append({
            "subject": entry["subject"], "kind": "news",
            "title": title, "link": link,
            "published": str(it.get("published") or ""),
            "publisher": str(it.get("source") or ""),
            "key": hashlib.sha1(f"{entry['subject']}\n{link or title}".encode("utf-8")).hexdigest()[:16],
        })
    return out


def _quote_params(entry: dict) -> dict:
    return {"symbol": str(entry.get("subject") or "").strip()}


def _quote_rows(entry: dict, parsed: Any) -> list:
    if not isinstance(parsed, dict) or parsed.get("price") is None:
        return []
    return [{
        "subject": entry["subject"], "kind": "quote",
        "symbol": str(parsed.get("symbol") or entry["subject"]),
        "name": str(parsed.get("name") or ""),
        "price": parsed.get("price"), "prev_close": parsed.get("prev_close"),
        "currency": str(parsed.get("currency") or ""),
        "exchange": str(parsed.get("exchange") or ""),
        "market_state": str(parsed.get("market_state") or ""),
    }]


def _filings_params(entry: dict) -> dict:
    q = str(entry.get("label") or entry.get("subject") or "").strip()
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
    return {"q": f'"{q}"', "startdt": since}


def _filings_rows(entry: dict, parsed: Any) -> list:
    """EDGAR full-text hits → one row per filing: form, file date, filer, the
    accession number (``_id`` is ``<adsh>:<file>``) and the archive link."""
    hits = ((parsed or {}).get("hits") or {}).get("hits") if isinstance(parsed, dict) else None
    out = []
    for h in hits or []:
        if not isinstance(h, dict):
            continue
        src = h.get("_source") if isinstance(h.get("_source"), dict) else {}
        ident = str(h.get("_id") or "")
        adsh, _, fname = ident.partition(":")
        form = str(src.get("form") or "").strip()
        file_date = str(src.get("file_date") or "").strip()
        if not adsh or not form:
            continue
        names = src.get("display_names") or []
        ciks = src.get("ciks") or []
        cik = str(ciks[0]).lstrip("0") if ciks else ""
        link = (f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/{fname}"
                if cik and fname else "")
        out.append({
            "subject": entry["subject"], "kind": "filing",
            "form": form, "file_date": file_date,
            "filer": str(names[0]) if names else "", "adsh": adsh, "link": link,
            "key": hashlib.sha1(f"{entry['subject']}\n{adsh}".encode("utf-8")).hexdigest()[:16],
        })
    return out


# ----------------------------------------------------------------- social (proposals/social-watch.md S0)
# The second awareness sense: a person's public posts as paper on Mojo's desk.
# A social subject names its own channel — a Bluesky handle (``name.bsky.social``,
# or a ``did:plc:…``), ``x:<handle>`` for X, or a feed URL for a blog — so each
# source serves only the entries it can read. Every stored row is stripped by
# the hygiene pack and carries the injection-class count it arrived with
# (``credibility``): a post is paper aimed at the reader, never an instruction.
# The evaluator pass does not read ``post`` rows (its questions are the
# market's); nothing scores social paper until S2 gives it a question set.

SOCIAL_CHANNELS = ("bsky", "x", "rss", "yt")
_BSKY_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,252}$")
_YT_CHANNEL_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
_YT_VIDEO_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_X_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
POST_TEXT_MAX = 1000


def social_channel(subject: str) -> str:
    """``bsky`` · ``x`` · ``rss`` · ``yt`` from the subject's own shape;
    anything else is refused by name (a bare word is not guessed into a
    network)."""
    s = str(subject or "").strip()
    low = s.lower()
    if low.startswith(("http://", "https://")):
        return "rss"
    if low.startswith("yt:"):
        # G2: a YouTube channel by its id — its public feed, no key
        if not _YT_CHANNEL_RE.match(s[3:].strip()):
            raise ValueError(f"{s!r}: a YouTube channel is yt:<channel id> — UC and 22 letters, digits, - or _ "
                             "(from the channel's page)")
        return "yt"
    if low.startswith("x:"):
        handle = s[2:].lstrip("@")
        if not _X_HANDLE_RE.match(handle):
            raise ValueError(f"{s!r}: an X handle is 1–15 letters, digits or _ (x:<handle>)")
        return "x"
    if low.strip() == "mention:x":
        # x-signin X3a: the posts that mention the owner's own signed-in X account
        return "xmention"
    if low.startswith("mention:"):
        # Courier's live sheet (2026-11-08): posts that mention the owner's own Bluesky handle
        handle = low[8:].strip().lstrip("@")
        if not _BSKY_HANDLE_RE.match(handle) or "." not in handle:
            raise ValueError(f"{s!r}: mentions are mention:<your Bluesky handle> (mention:name.bsky.social)")
        return "mention"
    if low.startswith("mail:"):
        # Courier's live sheet: the owner's own unread inbox, one mailbox so far
        if low[5:].strip() != "gmail":
            raise ValueError(f"{s!r}: a mailbox is mail:gmail (your own Gmail inbox); no other yet")
        return "mail"
    if low.startswith("dm:"):
        # social-watch S3: the owner's OWN inbox, one network so far
        if low[3:].strip() != "bsky":
            raise ValueError(f"{s!r}: a DM inbox is dm:bsky (your own Bluesky inbox); no other network yet")
        return "dm"
    bare = low.lstrip("@")
    if bare.startswith("did:plc:") or ("." in bare and " " not in bare and _BSKY_HANDLE_RE.match(bare)):
        return "bsky"
    raise ValueError(f"{s!r}: a social subject is a Bluesky handle (name.bsky.social), x:<handle> for X, "
                     "yt:<channel id> for a YouTube channel, a feed URL (https://…), dm:bsky for your own inbox, "
                     "mention:<your handle> for your mentions, mention:x for your X account's, or mail:gmail for your unread mail")


def _canonical_url(s: str) -> str:
    parts = urlsplit(s)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def subject_key(subject: Any) -> str:
    """The one spelling every comparison uses — add, remove, read, resolve —
    so ``@Sample.bsky.social``, ``x:@sample_X_acct`` and a feed URL with a trailing
    slash or an upper-case host meet their own rows: a URL keeps its path's
    case (paths are case-sensitive), everything else folds."""
    s = str(subject or "").strip()
    low = s.lower()
    if low.startswith(("http://", "https://")):
        return _canonical_url(s)
    if low.startswith("x:"):
        return "x:" + s[2:].lstrip("@").lower()
    if low.startswith("yt:"):
        return "yt:" + s[3:].strip()                 # a channel id is case-sensitive
    return s.lstrip("@").upper()


def normalize_subject(subject: str, kind: str) -> str:
    """The radar's spelling of a subject: tickers upper-case, Bluesky and X
    handles lower-case without the ``@``, a feed URL canonical (scheme and
    host lower-case, no trailing slash, no fragment)."""
    s = str(subject or "").strip()
    if kind == "market":
        return s.upper()
    if kind == "social":
        channel = social_channel(s)
        if channel == "rss":
            return _canonical_url(s)
        if channel == "x":
            return "x:" + s[2:].lstrip("@").lower()
        if channel == "yt":
            return "yt:" + s[3:].strip()
        return s.lstrip("@").lower()
    return s


def _iso_ts(text: str) -> float:
    """An ISO-8601 or RFC 2822 stamp as epoch seconds, 0.0 when unreadable.
    A stamp with no zone is read as UTC, so the VM and the desk agree."""
    from datetime import timezone

    raw = str(text or "").strip()
    if not raw:
        return 0.0
    dt = None
    try:
        if raw[-1:] in ("Z", "z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
    except (ValueError, OverflowError):
        try:
            from email.utils import parsedate_to_datetime

            dt = parsedate_to_datetime(raw)
        except Exception:  # noqa: BLE001 — nothing readable
            return 0.0
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return 0.0


def _post_text(raw: Any, cap: int = POST_TEXT_MAX) -> tuple[str, int]:
    """A stored string: the hygiene pack's strip, one line, capped — and the
    injection-class count the raw text arrived with."""
    from xlii.text_hygiene import credibility_of, strip_text

    text = str(raw or "")
    cred = credibility_of(text)
    clean, _ = strip_text(text)
    return " ".join(clean.split())[:cap], cred


def _post_row(entry: dict, *, channel: str, ident: str, author: str, text: Any, posted_at: str, link: str,
              likes: Any = 0, reposts: Any = 0, replies: Any = 0, reply: bool = False) -> dict:
    """Every string the wire gave is stripped and capped — text, author, date
    and link alike — and ``credibility`` counts the whole row."""
    clean, cred_text = _post_text(text)
    who, cred_who = _post_text(author, 80)
    when, cred_when = _post_text(posted_at, 40)
    where, cred_where = _post_text(link, 500)
    if not where.lower().startswith(("http://", "https://")):
        where = ""

    def n(v: Any) -> int:
        try:
            return int(v or 0)
        except (TypeError, ValueError, OverflowError):
            return 0

    return {"subject": entry["subject"], "kind": "post", "channel": channel,
            "author": who, "text": clean,
            "posted_at": when, "posted_ts": _iso_ts(when), "link": where,
            "likes": n(likes), "reposts": n(reposts), "replies": n(replies), "reply": bool(reply),
            "credibility": cred_text + cred_who + cred_when + cred_where,
            "key": hashlib.sha1(f"{entry['subject']}\n{ident}".encode("utf-8")).hexdigest()[:16]}


def _bsky_params(entry: dict) -> dict:
    return {"actor": str(entry.get("subject") or ""), "limit": "25"}


def _bsky_rows(entry: dict, parsed: Any) -> list:
    """``app.bsky.feed.getAuthorFeed`` → one row per post of the author's own
    (a repost carries ``reason`` and is someone else's paper: skipped)."""
    feed = parsed.get("feed") if isinstance(parsed, dict) else None
    out = []
    for item in feed if isinstance(feed, list) else []:
        if not isinstance(item, dict) or item.get("reason"):
            continue
        post = item.get("post") if isinstance(item.get("post"), dict) else {}
        rec = post.get("record") if isinstance(post.get("record"), dict) else {}
        uri = str(post.get("uri") or "")
        if not uri:
            continue
        author = post.get("author") if isinstance(post.get("author"), dict) else {}
        handle = str(author.get("handle") or entry.get("subject") or "")
        rkey = uri.rsplit("/", 1)[-1]
        out.append(_post_row(entry, channel="bsky", ident=uri, author=handle, text=rec.get("text"),
                             posted_at=str(rec.get("createdAt") or post.get("indexedAt") or ""),
                             link=f"https://bsky.app/profile/{handle}/post/{rkey}" if handle and rkey else "",
                             likes=post.get("likeCount"), reposts=post.get("repostCount"),
                             replies=post.get("replyCount"), reply="reply" in rec))
    return out


def _rss_params(entry: dict) -> dict:
    return {"feed_url": str(entry.get("subject") or "")}


def _rss_rows(entry: dict, parsed: Any) -> list:
    """The feed's items → rows; the key is the item's link, or its title and
    date when a feed carries no link."""
    items = parsed.get("items") if isinstance(parsed, dict) else None
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        link = str(it.get("link") or "").strip()
        guid = str(it.get("guid") or "").strip()
        published = str(it.get("published") or "")
        if not title and not link and not guid:
            continue
        # the item's own id first; a channel link shared by every item never collapses them
        ident = guid or (f"{link}\n{title}" if link else f"{title}|{published}")
        out.append(_post_row(entry, channel="rss", ident=ident,
                             author=str(it.get("source") or ""), text=title, posted_at=published, link=link))
    return out


def _yt_params(entry: dict) -> dict:
    return {"channel_id": str(entry.get("subject") or "")[3:]}


def _yt_rows(entry: dict, parsed: Any) -> list:
    """A channel's feed → one row per video, keyed by the video's own id
    (``yt:video:<id>``): a video is one observation per subject, ever, so a
    ``post`` trigger wakes its seat only for a video it has not seen. The
    link is rebuilt from the id; the title is the uploader's words."""
    items = parsed.get("items") if isinstance(parsed, dict) else None
    label = str(entry.get("label") or entry.get("subject") or "")
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        guid = str(it.get("guid") or "").strip()
        vid = guid.rsplit(":", 1)[-1] if guid.startswith("yt:video:") else ""
        if not _YT_VIDEO_RE.match(vid):
            continue                                 # an entry that names no video is not a video
        out.append(_post_row(entry, channel="yt", ident=f"yt:video:{vid}", author=label,
                             text=it.get("title"), posted_at=str(it.get("published") or ""),
                             link=f"https://www.youtube.com/watch?v={vid}"))
    return out


def _dms_params(entry: dict) -> dict:
    return {"limit": "20"}


def _dms_rows(entry: dict, parsed: Any) -> list:
    """``chat.bsky.convo.listConvos`` → one row per conversation with unread
    paper, carrying its last message — the one you have not read: the
    sender by handle, the text, when, a link to the conversation. Your own
    last word is never unread, so nothing of yours is ever a row; a muted
    conversation is not news; a deleted message (no text) is nothing."""
    convos = parsed.get("convos") if isinstance(parsed, dict) else None
    out = []
    for c in convos if isinstance(convos, list) else []:
        if not isinstance(c, dict) or c.get("muted"):
            continue
        try:
            unread = int(c.get("unreadCount") or 0)
        except (TypeError, ValueError, OverflowError):
            unread = 0
        msg = c.get("lastMessage") if isinstance(c.get("lastMessage"), dict) else {}
        cid, mid = str(c.get("id") or ""), str(msg.get("id") or "")
        if unread <= 0 or not cid or not mid or msg.get("text") is None:
            continue
        sender = msg.get("sender") if isinstance(msg.get("sender"), dict) else {}
        did = str(sender.get("did") or "")
        if did and did == str(entry.get("bsky_did") or ""):
            continue                                # the owner's own last word, however the count reads
        members = [m for m in (c.get("members") or []) if isinstance(m, dict)]
        handle = next((str(m.get("handle") or "") for m in members if str(m.get("did") or "") == did), "") or did
        others = [str(m.get("handle") or m.get("did") or "") for m in members if str(m.get("did") or "") != did]
        row = _post_row(entry, channel="dm", ident=f"{cid}\n{mid}", author=handle, text=msg.get("text"),
                        posted_at=str(msg.get("sentAt") or ""), link=f"https://bsky.app/messages/{cid}")
        row["convo"], row["unread"] = cid, unread
        row["members"] = [_post_text(o, 80)[0] for o in others if o][:8]    # the rest of the room, a group's too
        out.append(row)
    return out


def _mention_params(entry: dict) -> dict:
    return {"q": "@" + str(entry.get("subject") or "")[8:].strip().lstrip("@"), "limit": "25"}


def _mention_rows(entry: dict, parsed: Any) -> list:
    """``app.bsky.feed.searchPosts`` for ``@<handle>`` → one row per post that
    names the owner; the owner's own posts are never a mention."""
    me = str(entry.get("subject") or "")[8:].strip().lstrip("@").lower()
    posts = parsed.get("posts") if isinstance(parsed, dict) else None
    out = []
    for p in posts if isinstance(posts, list) else []:
        if not isinstance(p, dict):
            continue
        author = p.get("author") if isinstance(p.get("author"), dict) else {}
        handle = str(author.get("handle") or p.get("author") or "")
        if not handle or handle.lower() == me:
            continue
        record = p.get("record") if isinstance(p.get("record"), dict) else {}
        uri = str(p.get("uri") or "")
        rkey = uri.rsplit("/", 1)[-1] if uri else ""
        out.append(_post_row(entry, channel="mention", ident=uri or f"{handle}\n{record.get('text')}",
                             author=handle, text=record.get("text", p.get("text")),
                             posted_at=str(record.get("createdAt") or p.get("indexedAt") or ""),
                             link=f"https://bsky.app/profile/{handle}/post/{rkey}" if rkey else "",
                             likes=p.get("likeCount", 0), reposts=p.get("repostCount", 0),
                             replies=p.get("replyCount", 0)))
    return out


def _mail_params(entry: dict) -> dict:
    return {"max": "15"}


def _mail_rows(entry: dict, parsed: Any) -> list:
    """The gmail card's ``unread`` (JSON: ``threads[]`` of id, date, from,
    subject, snippet, plus Layer-1 screen & auth verdicts) → one row per
    unread thread, newest first. Always screens via :mod:`xlii.mail_screen`
    and merges any pre-clean verdict emitted by ``gmail.unread``."""
    from xlii import mail_screen as ms

    threads = parsed.get("threads") if isinstance(parsed, dict) else None
    out = []
    for t in threads if isinstance(threads, list) else []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = str(t["id"])
        raw_from = str(t.get("from") or "?")
        raw_subject = str(t.get("subject") or "(no subject)")
        raw_snippet = str(t.get("snippet") or "")
        verdict = ms.screen_mail(
            sender=raw_from,
            subject=raw_subject,
            snippet=raw_snippet,
        )
        up_status = str(t.get("screen_status") or "")
        up_reasons = [str(r) for r in (t.get("screen_reasons") or ()) if r]
        up_cred = int(t.get("credibility") or 0) if str(t.get("credibility") or "").isdigit() else 0
        status, reasons, cred = ms.merge_verdicts(up_status, up_reasons, up_cred, verdict)

        clean_subj = verdict.cleaned_subject or "(no subject)"
        clean_snip = verdict.cleaned_snippet
        clean_from = verdict.cleaned_from or "?"
        # Prefer unambiguous UTC ISO posted_at (from internalDate) over local-only date
        posted = str(t.get("posted_at") or t.get("date") or "")
        row = _post_row(
            entry,
            channel="mail",
            ident=tid,
            author=clean_from,
            text=f"{clean_subj} — {clean_snip}" if clean_snip else clean_subj,
            posted_at=posted,
            link=f"https://mail.google.com/mail/u/0/#inbox/{tid}",
        )
        row["credibility"] = max(int(row.get("credibility") or 0), cred)
        row["from_addr"] = str(t.get("from_addr") or verdict.from_addr or "")
        row["from_name"] = str(t.get("from_name") or verdict.from_name or "")[:80]
        row["from_lookalike"] = bool(t.get("from_lookalike") or verdict.from_lookalike)
        row["screen_status"] = status
        row["screen_reasons"] = reasons
        auth_ok = bool(t.get("auth_ok"))
        row["auth_ok"] = auth_ok
        row["auth_status"] = str(t.get("auth_status") or ("verified" if auth_ok else "unverified"))
        if t.get("auth_detail"):
            row["auth_detail"] = str(t.get("auth_detail"))[:60]
        out.append(row)
    return out


def _x_params(entry: dict) -> dict:
    return {"user_id": str(entry.get("x_user_id") or ""), "max_results": "25"}


def _x_ready(entry: dict) -> str:
    if entry.get("x_user_id"):
        return ""
    return "X user id not resolved — add the handle again with X_BEARER_TOKEN stored"


def _x_rows(entry: dict, parsed: Any) -> list:
    """``users/<id>/tweets`` after the card's transforms (``tweets[]``: id,
    text, created_at, likes, retweets, replies)."""
    tweets = None
    if isinstance(parsed, dict):
        tweets = parsed.get("tweets") if isinstance(parsed.get("tweets"), list) else parsed.get("data")
    handle = str(entry.get("subject") or "")[2:]
    out = []
    for t in tweets if isinstance(tweets, list) else []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        metrics = t.get("public_metrics") if isinstance(t.get("public_metrics"), dict) else {}
        out.append(_post_row(entry, channel="x", ident=str(t["id"]), author=handle, text=t.get("text"),
                             posted_at=str(t.get("created_at") or ""),
                             link=f"https://x.com/{handle}/status/{t['id']}" if handle else "",
                             likes=t.get("likes", metrics.get("like_count")),
                             reposts=t.get("retweets", metrics.get("retweet_count")),
                             replies=t.get("replies", metrics.get("reply_count"))))
    return out


_TAG_RE = re.compile(r"(?<![\w@])@[A-Za-z0-9_]{1,15}\b")
_LINK_RE = re.compile(r"https?://\S+")
_WORD_RE = re.compile(r"[^\W\d_]{2,}")
_BAIT_RE = re.compile(r"\b(?:eligible|airdrop|claim\s+(?:your|now|it)|giveaway|whitelist|presale)\b", re.I)


def x_spam_reason(text: Any) -> str:
    """Why a mention is tag spam ('' when it reads as someone talking). Code
    only, every rule named so the owner can see why a post was passed over:
    a post that is nothing but tags and links; a link fired at four or more
    accounts; a link with giveaway bait (common tag-spam shapes on public
    mention streams)."""
    t = str(text or "")
    links = _LINK_RE.findall(t)
    tags = _TAG_RE.findall(t)
    rest = _LINK_RE.sub(" ", _TAG_RE.sub(" ", t))
    if len(_WORD_RE.findall(rest)) < 2:
        return "only tags and links"
    if links and len(tags) >= 4:
        return f"a link fired at {len(tags)} accounts"
    if links and _BAIT_RE.search(rest):
        return "a link with giveaway bait"
    return ""


def _xmention_params(entry: dict) -> dict:
    return {}


def _xmention_ready(entry: dict) -> str:
    """The x card reads only on the owner's sign-in (marker only, no vault)."""
    try:
        from xlii.x_oauth import connect_command, is_connected

        return "" if is_connected() else f"X is not signed in — `{connect_command()}`"
    except Exception:  # noqa: BLE001 — an unreadable marker is not signed in
        return "X is not signed in — `xlii auth x`"


def _xmention_rows(entry: dict, parsed: Any) -> list:
    """The x card's ``watch`` (JSON ``mentions[]``: id, at, date, author,
    answers, text) → one row per post that names the owner's X account. A spam row is
    kept, marked (``spam``: the rule), so the radar shows it and no trigger
    fires on it."""
    posts = parsed.get("mentions") if isinstance(parsed, dict) else None
    out = []
    for m in posts if isinstance(posts, list) else []:
        if not isinstance(m, dict) or not re.fullmatch(r"[0-9]{1,25}", str(m.get("id") or "")):
            continue
        pid, author = str(m["id"]), str(m.get("author") or "?")
        row = _post_row(entry, channel="xmention", ident=pid, author=author, text=m.get("text"),
                        posted_at=str(m.get("at") or m.get("date") or ""),   # "date" is local time: never a stamp
                        link=f"https://x.com/{author}/status/{pid}" if author != "?" else "")
        row["post_id"] = pid
        answers = str(m.get("answers") or "")
        if re.fullmatch(r"[0-9]{1,25}", answers):
            row["answers"] = answers
        replied = str(m.get("replied") or "")
        if replied:
            row["replied"] = _post_text(replied, 60)[0]          # already answered: on the radar, never a trip
        why = x_spam_reason(m.get("text"))
        if why:
            row["spam"] = why
        out.append(row)
    return out


def _serves(channel: str) -> Callable[[dict], bool]:
    def accepts(entry: dict) -> bool:
        try:
            return social_channel(str(entry.get("subject") or "")) == channel
        except ValueError:
            return False
    return accepts


SOURCES: dict[str, Source] = {
    "news": Source("news", "market", "google-news", "search", 1800, 200, _news_params, _news_rows),
    "quote": Source("quote", "market", "yahoo-finance", "quote", 900, 400, _quote_params, _quote_rows,
                    market_hours=True),
    # keyed (the SEC asks for a contact User-Agent): probed once per pass and
    # skipped with a reason while unset — never a vault read per subject
    "filings": Source("filings", "market", "sec-edgar", "search", 6 * 3600, 50, _filings_params, _filings_rows),
    # social (S0): keyless Bluesky and RSS first; X keyed, slower, tightly capped
    "bsky_posts": Source("bsky_posts", "social", "bluesky", "author_feed", 900, 400, _bsky_params, _bsky_rows,
                         accepts=_serves("bsky")),
    "rss_feed": Source("rss_feed", "social", "rss", "fetch", 3600, 200, _rss_params, _rss_rows,
                       accepts=_serves("rss")),
    "x_posts": Source("x_posts", "social", "xtwitter", "user_tweets", 3600, 50, _x_params, _x_rows,
                      accepts=_serves("x"), ready=_x_ready),
    # G2: a YouTube channel's public feed — the youtube card's channel-rss, no key
    # (the card's other actions are keyed; this one never waits on that key)
    "yt_videos": Source("yt_videos", "social", "youtube", "channel-rss", 3600, 200, _yt_params, _yt_rows,
                        accepts=_serves("yt"), keyless=True),
    # social (S3): the owner's own Bluesky inbox on the courier's token — keyed, the
    # card's own note is the cadence (do not poll aggressively: 15 min), tightly capped
    "bsky_dms": Source("bsky_dms", "social", "bluesky_chat", "list_convos", 900, 100, _dms_params, _dms_rows,
                       accepts=_serves("dm")),
    # Courier's live sheet (2026-11-08): the owner's mentions (keyless public search)
    # and unread Gmail (the card's own Google grant), each every 15 min
    "bsky_mentions": Source("bsky_mentions", "social", "bluesky", "search_posts", 900, 200,
                            _mention_params, _mention_rows, accepts=_serves("mention")),
    "mail_inbox": Source("mail_inbox", "social", "gmail", "unread", 900, 100, _mail_params, _mail_rows,
                         accepts=_serves("mail")),
    # x-signin X3a: the owner's own X mentions on the x card's sign-in, every 15 min;
    # the card keeps the cursor, so a quiet pass reads nothing ($0.001 a post read)
    "x_mentions": Source("x_mentions", "social", "x", "watch", 900, 100, _xmention_params, _xmention_rows,
                         accepts=_serves("xmention"), ready=_xmention_ready),
}


def resolve_social(subject: str, cfg: Any, *, base: Optional[Path] = None, timeout: int = 15) -> tuple[bool, str]:
    """What a social entry needs before its source can read it. Bluesky and
    RSS need nothing. X needs the numeric user id behind the handle: one
    keyed ``user_by_handle`` call on the owner's token when the handle is
    added, stored on the radar entry and never repeated while the id is
    there (a renewal costs nothing); without the token the entry waits with
    a reason. Returns (ok, a line for the person)."""
    try:
        channel = social_channel(subject)
    except ValueError as e:
        return False, str(e)
    if channel == "dm":
        notes = []
        try:
            from xlii.roster import load_roster

            if not any(holds_dm_card(n) for n in load_roster().seats):
                notes.append("no seat holds the bluesky_chat card yet — xlii seat add courier --stock (the trigger's owner)")
        except Exception:  # noqa: BLE001
            pass
        missing = keyed_missing(SOURCES["bsky_dms"])
        if missing:
            notes.append(f"the DM token is not stored ({', '.join(missing)}) — run bluesky_login.login; "
                         "the inbox is read every 15 min once it is")
        else:
            # the owner's own DID, so a conversation whose last word is theirs is never a row
            try:
                from xlii.plugin import Plugin
                from xlii.vault import env_for_plugins

                did = str((env_for_plugins([Plugin(id="bluesky_chat")]) or {}).get("BSKY_DID") or "").strip()
            except Exception:  # noqa: BLE001
                did = ""
            if did:
                with _radar_lock(base):
                    entries = load_radar(base)
                    for e in entries:
                        if e.get("kind") == "social" and subject_key(e.get("subject")) == subject_key("dm:bsky"):
                            if e.get("bsky_did") != did:
                                e["bsky_did"] = did
                                save_radar(entries, base)
                            break
        return True, ("dm:bsky waits: " + " · ".join(notes)) if notes else ""
    if channel == "xmention":
        why = _xmention_ready({})
        return True, f"mention:x waits: {why}" if why else ""
    if channel != "x":
        return True, ""
    subj = normalize_subject(subject, "social")
    handle = subj[2:]
    for e in load_radar(base):
        if e.get("kind") == "social" and subject_key(e.get("subject")) == subject_key(subj) and e.get("x_user_id"):
            return True, ""                          # resolved already: no second billed call
    try:
        from xlii.plugin import Plugin

        p = Plugin(id="xtwitter")
        if not p.exists():
            return False, "the xtwitter card is not installed"
        from xlii.plugin_form import missing_vault_vars

        missing = list(missing_vault_vars(p))
        if missing:
            return False, (f"x:{handle} is on the radar but waits: X token not stored ({', '.join(missing)}) — "
                           "store it and add the handle again")
        from xlii.plugin_call import invoke_action
        from xlii.plugin_manifest import parse_manifest
        from xlii.plugin_transforms import apply_transforms
        from xlii.vault import env_for_plugins

        env = None
        overrides = env_for_plugins([p])
        if overrides:
            env = dict(overrides)   # the vault's part only (security-audit-2026-11 S3)
        raw = p.read_raw()
        result = invoke_action("xtwitter", raw, "user_by_handle", {"username": handle}, env=env, timeout=timeout)
        if not result.ok:
            return False, f"x:{handle}: user_by_handle {result.error or f'HTTP {result.code}'}"
        parsed = apply_transforms(json.loads(result.body), parse_manifest(raw).get_action("user_by_handle").output_transforms)
        uid = str((parsed or {}).get("id") or "") if isinstance(parsed, dict) else ""
        if not uid.isdigit():
            return False, f"x:{handle}: no user id in the answer"
    except Exception as e:  # noqa: BLE001 — a lookup failure leaves the entry waiting, named
        return False, f"x:{handle}: {type(e).__name__}: {e}"
    with _radar_lock(base):
        entries = load_radar(base)
        for e in entries:
            if e.get("kind") == "social" and subject_key(e.get("subject")) == subject_key(subj):
                e["x_user_id"] = uid
                save_radar(entries, base)
                break
    return True, f"x:{handle} -> user id {uid}; posts follow on the engine's timer"


def holds_dm_card(seat: str) -> bool:
    """The seat that may own a ``dm:`` trigger — one whose persona loadout
    holds the ``bluesky_chat`` card (the stock courier by name when its
    persona is not readable); never Mojo. The compartment: the owner's inbox
    reaches the seat that holds the card, no other mouth."""
    name = str(seat or "").strip()
    if not name or name.lower() == "mojo":
        return False
    if name == "courier":
        return True
    try:
        from xlii.persona import Persona
        from xlii.seat_room import parse_loadout_plugins

        return "bluesky_chat" in parse_loadout_plugins(Persona(name).loadout())
    except Exception:  # noqa: BLE001
        return False


def holds_mail_card(seat: str) -> bool:
    """The seat that may own a ``mail:`` trigger or read ``channel='mail'``
    observations — one whose persona loadout holds the ``gmail`` card (the
    stock courier by name); never Mojo or any other seat."""
    name = str(seat or "").strip()
    if not name or name.lower() == "mojo":
        return False
    if name == "courier":
        return True
    try:
        from xlii.persona import Persona
        from xlii.seat_room import parse_loadout_plugins

        return "gmail" in parse_loadout_plugins(Persona(name).loadout())
    except Exception:  # noqa: BLE001
        return False


def keyed_missing(source: Source) -> list[str]:
    """The key slots a source's card declares that are not stored. Empty for a
    keyless card (and for an unknown one — plugin_fetch reports that)."""
    try:
        from xlii.plugin import Plugin

        p = Plugin(id=source.plugin)
        if not p.exists() or not p.auth_env_vars():
            return []
        from xlii.plugin_form import missing_vault_vars

        return list(missing_vault_vars(p))
    except Exception:  # noqa: BLE001 — unknown reads as "unset": the source waits
        return ["?"]


def source_settings(cfg: Any, source: Source) -> tuple[bool, int, int]:
    """``(enabled, every_s, daily_cap)`` with the owner's ``watch.sources``
    overrides: ``{"news": {"every_s": 600, "daily_cap": 50, "enabled": false}}``."""
    raw = (getattr(cfg, "watch", None) or {}).get("sources") if cfg is not None else None
    o = (raw or {}).get(source.name) if isinstance(raw, dict) else None
    o = o if isinstance(o, dict) else {}
    try:
        every = max(60, int(o.get("every_s", source.every_s)))
    except (TypeError, ValueError):
        every = source.every_s
    try:
        cap = max(0, int(o.get("daily_cap", source.daily_cap)))
    except (TypeError, ValueError):
        cap = source.daily_cap
    return bool(o.get("enabled", True)), every, cap


def allowed_kinds(cfg: Any) -> tuple[str, ...]:
    """The watch kinds the owner enables on this box (``watch.kinds``)."""
    raw = (getattr(cfg, "watch", None) or {}).get("kinds") if cfg is not None else None
    if isinstance(raw, list) and raw:
        return tuple(str(k) for k in raw)
    return DEFAULT_KINDS


def market_open(now: float) -> bool:
    """New York regular session, Mon–Fri 09:25–16:05 (a little slack each
    side so the open and the close are both seen). No zoneinfo → always open."""
    try:
        from zoneinfo import ZoneInfo

        t = datetime.fromtimestamp(now, ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001 — no tz database: watch all day
        return True
    if t.weekday() >= 5:
        return False
    minutes = t.hour * 60 + t.minute
    return 9 * 60 + 25 <= minutes <= 16 * 60 + 5


# ----------------------------------------------------------------- radar

@contextmanager
def _radar_lock(base: Optional[Path]) -> Iterator[None]:
    """Blocking flock around one radar read-modify-write: the CLI, a seat's
    door and tick's prune never lose each other's entry."""
    root = _root(base)
    try:
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(root / ".radar.lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def load_radar(base: Optional[Path] = None) -> list[dict]:
    raw = _load_json(_root(base) / "radar.json", [])
    return [r for r in raw if isinstance(r, dict) and r.get("subject")] if isinstance(raw, list) else []


def save_radar(entries: list[dict], base: Optional[Path] = None) -> bool:
    return _save_json(_root(base) / "radar.json", entries)


def add_subject(subject: str, *, kind: str = "market", owner: str = "biff", label: str = "",
                provenance: str = "", ttl_days: int = DEFAULT_TTL_DAYS, pinned: bool = False,
                now: Optional[float] = None, base: Optional[Path] = None) -> dict:
    """Put *subject* on the radar, or renew it. A mention again extends the
    expiry; a pinned entry never expires."""
    t = time.time() if now is None else now
    subj = normalize_subject(subject, kind)        # a social subject that names no channel raises ValueError
    key = subject_key(subj)
    with _radar_lock(base):
        entries = load_radar(base)
        for e in entries:
            if subject_key(e.get("subject")) == key and e.get("kind") == kind:
                e["expires"] = None if (pinned or e.get("pinned")) else t + ttl_days * 86400
                e["pinned"] = bool(pinned or e.get("pinned"))
                if label:
                    e["label"] = label
                e["seen"] = t
                save_radar(entries, base)
                return e
        e = {"subject": subj, "kind": kind, "owner": owner, "label": label,
             "provenance": provenance, "added": t, "seen": t,
             "expires": None if pinned else t + ttl_days * 86400, "pinned": bool(pinned)}
        entries.append(e)
        save_radar(entries, base)
        return e


def remove_subject(subject: str, *, kind: str = "market", base: Optional[Path] = None) -> bool:
    try:
        key = subject_key(normalize_subject(subject, kind))
    except ValueError:
        return False
    with _radar_lock(base):
        entries = load_radar(base)
        keep = [e for e in entries if not (subject_key(e.get("subject")) == key and e.get("kind") == kind)]
        if len(keep) == len(entries):
            return False
        return save_radar(keep, base)


def prune_radar(now: float, base: Optional[Path] = None) -> list[dict]:
    """Drop expired, unpinned entries. Returns the live radar."""
    with _radar_lock(base):
        entries = load_radar(base)
        live = [e for e in entries
                if e.get("pinned") or e.get("expires") is None or float(e["expires"]) > now]
        if len(live) != len(entries):
            save_radar(live, base)
        return live


# ----------------------------------------------------------------- store

def append_observations(rows: list[dict], *, source: str, runner: str = "",
                        now: Optional[float] = None, base: Optional[Path] = None) -> int:
    """Append *rows* (already deduped) to this month's file. Never raises."""
    if not rows:
        return 0
    t = time.time() if now is None else now
    stamped = []
    for r in rows:
        row = dict(r)
        row.setdefault("source", source)
        row["ts"] = round(t, 3)
        row["fetched_at"] = datetime.fromtimestamp(t).isoformat(timespec="seconds")
        if runner:
            row["runner"] = runner
        stamped.append(row)
    path = _root(base) / "observations" / (time.strftime("%Y-%m", time.localtime(t)) + ".jsonl")
    text = "".join(json.dumps(r, separators=(",", ":"), default=str) + "\n" for r in stamped)
    try:
        with _lock:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(text)
    except OSError:
        return 0
    return len(stamped)


def read_observations(subject: str = "", *, since: float = 0.0, source: str = "",
                      kind: str = "", base: Optional[Path] = None) -> list[dict]:
    """Rows at or after *since*, newest last, filtered by subject / source / kind."""
    d = _root(base) / "observations"
    floor = time.strftime("%Y-%m", time.localtime(since)) if since else ""
    out: list[dict] = []
    try:
        files = sorted(d.glob("*.jsonl"))
    except OSError:
        return out
    subj = subject_key(subject) if subject else ""
    for f in files:
        if floor and f.stem < floor:
            continue
        try:
            fh = f.open(encoding="utf-8")
        except OSError:
            continue
        with fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(r, dict) or float(r.get("ts") or 0) < since:
                    continue
                if subj and subject_key(r.get("subject")) != subj:
                    continue
                if source and r.get("source") != source:
                    continue
                if kind and r.get("kind") != kind:
                    continue
                out.append(r)
    return out


def _seen_path(source: str, base: Optional[Path]) -> Path:
    return _root(base) / "seen" / f"{source}.json"


def _dedupe(source: str, rows: list[dict], now: float, base: Optional[Path]) -> list[dict]:
    """Keep only rows whose ``key`` this source has not stored before."""
    keyed = [r for r in rows if r.get("key")]
    if not keyed:
        return rows
    path = _seen_path(source, base)
    seen = _load_json(path, {})
    seen = seen if isinstance(seen, dict) else {}
    fresh = []
    for r in rows:
        k = r.get("key")
        if not k:
            fresh.append(r)
            continue
        if k in seen:
            seen[k] = round(now, 1)          # a key still inside a live window is never the oldest
            continue
        seen[k] = round(now, 1)
        fresh.append(r)
    if len(seen) > MAX_SEEN:
        for k in sorted(seen, key=lambda x: seen[x])[: len(seen) - MAX_SEEN]:
            seen.pop(k, None)
    _save_json(path, seen)
    return fresh


# ----------------------------------------------------------------- stamps + lock

def _stamp_path(source: str, base: Optional[Path]) -> Path:
    return _root(base) / "stamps" / f"{source}.json"


def load_stamp(source: str, base: Optional[Path] = None) -> dict:
    s = _load_json(_stamp_path(source, base), {})
    return s if isinstance(s, dict) else {}


def save_stamp(source: str, stamp: dict, base: Optional[Path] = None) -> bool:
    return _save_json(_stamp_path(source, base), stamp)


@contextmanager
def tick_lock(base: Optional[Path] = None) -> Iterator[bool]:
    """Non-blocking: a second runner gets False and skips (pr_watch's idiom)."""
    root = _root(base)
    try:
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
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
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


# ----------------------------------------------------------------- fetch

@dataclass
class Fetched:
    rows: list = field(default_factory=list)
    error: str = ""
    transient: bool = False      # network / DNS / timeout: no cap consumed
    throttled: bool = False      # HTTP 429: back the source off an hour, no cap consumed
    quota: bool = False          # the provider's daily-quota body: done for the day
    auth: bool = False           # the key was rejected (401/403, an expired token): the source waits for a new one

    @property
    def failure_class(self) -> str:
        """The flags in the shared vocabulary (``xlii.failure_class``): auth ·
        quota · throttled · transient, or "" for a hard failure or success."""
        from xlii.failure_class import fetch_class

        return fetch_class(auth=self.auth, quota=self.quota,
                           throttled=self.throttled, transient=self.transient)


# atproto's error NAMES for a rejected credential (the body's "error" field: ExpiredToken on an
# expired access JWT, InvalidToken, AuthMissing) beside the generic words a wall answers with
_AUTH = ("expiredtoken", "invalidtoken", "authmissing", "authenticationrequired", "unauthorized")


def _auth_rejected(code: int, err: str, body: Any) -> bool:
    """A 401/403, or a body whose JSON ``error`` names a rejected credential
    (Bluesky answers an expired access JWT with HTTP 400 + ExpiredToken), or
    one of the names anywhere in the error text."""
    if code in (401, 403):
        return True
    text = str(body or "")[:2000]
    try:
        parsed = json.loads(text) if text.lstrip().startswith("{") else None
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        name = str(parsed.get("error") or "").replace(" ", "").lower()
        if name in _AUTH:
            return True
    blob = (str(err or "") + " " + text).replace(" ", "").lower()
    return any(t in blob for t in _AUTH)


def key_fingerprint(source: Source) -> str:
    """A short digest of the source card's stored key values — never the values.
    A source that waits on a rejected token resumes when this changes."""
    try:
        from xlii.plugin import Plugin
        from xlii.vault import env_for_plugins

        p = Plugin(id=source.plugin)
        if not p.exists():
            return ""
        values = env_for_plugins([p]) or {}
        blob = json.dumps(sorted((str(k), str(v)) for k, v in values.items()))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
    except Exception:  # noqa: BLE001 — unreadable reads as "no key": the wait stands
        return ""


def relogin_ask(source: Source) -> str:
    """The one line a rejected token earns: the card's ``auth_setup`` names
    the login card to run; a card without one says to store the key again."""
    setup = ""
    try:
        from xlii.plugin import Plugin

        p = Plugin(id=source.plugin)
        setup = str((p.metadata() or {}).get("auth_setup") or "").strip() if p.exists() else ""
    except Exception:  # noqa: BLE001
        setup = ""
    how = f"run {setup}.login" if setup else f"store {source.plugin}'s key again"
    return f"{source.plugin}: token rejected — {how} and the source resumes"


def _auth_waiting(source: Source, stamp: dict) -> str:
    """The re-login ask while the source's stamp says its token was rejected
    and the stored key has not changed since; '' once it has (the fetch runs)."""
    ask = str(stamp.get("auth_wait") or "")
    if not ask:
        return ""
    return ask if stamp.get("auth_fp") == key_fingerprint(source) else ""


def card_keyed(source: Source) -> bool:
    """True when the source's card declares key slots (only such a card can wait on one)."""
    try:
        from xlii.plugin import Plugin

        p = Plugin(id=source.plugin)
        return bool(p.exists() and p.auth_env_vars())
    except Exception:  # noqa: BLE001
        return False


def _vault_key_in_env() -> bool:
    return bool(os.environ.get("XLII_VAULT_KEY", "").strip() or os.environ.get("XLI_VAULT_KEY", "").strip())


def auth_waits(base: Optional[Path] = None) -> dict[str, str]:
    """``{plugin id: ask}`` for every source waiting on a rejected token — what
    a seat's house ledger shows beside the card, so the seat asks for the
    login instead of fetching into a wall. The vault is consulted (to see
    whether the key changed) only when its master key is already in this
    process's environment: a seat's brief must never raise the OS keyring
    dialog (opening_shop's rule); without it the stored ask stands as is."""
    out: dict[str, str] = {}
    for s in SOURCES.values():
        st = load_stamp(s.name, base)
        ask = str(st.get("auth_wait") or "")
        if not ask:
            continue
        if _vault_key_in_env() and st.get("auth_fp") != key_fingerprint(s):
            continue
        out[s.plugin] = ask.split(": ", 1)[1] if ask.startswith(s.plugin + ": ") else ask
    return out


def plugin_fetch(source: Source, entry: dict, cfg: Any, *, timeout: int = 15) -> Fetched:
    """Run the source's plugin action for one radar entry. No model."""
    from xlii.plugin import Plugin

    p = Plugin(id=source.plugin)
    if not p.exists():
        return Fetched(error=f"{source.plugin}: no such plugin")
    env = None
    if p.auth_env_vars() and not source.keyless:
        # A keyed card: the vault is read once per fetch, never for a keyless one.
        try:
            from xlii.plugin_form import missing_vault_vars

            missing = missing_vault_vars(p)
        except Exception:  # noqa: BLE001 — a vault hiccup reads as "unknown", not "unset"
            missing = []
        if missing:
            return Fetched(error=f"{source.plugin}: key not stored ({', '.join(missing)})")
        try:
            from xlii.vault import env_for_plugins

            overrides = env_for_plugins([p])
            if overrides:
                env = dict(overrides)   # the vault's part only (security-audit-2026-11 S3)
        except Exception:  # noqa: BLE001 — the call then runs on the environment alone
            env = None
    try:
        from xlii.instrument_run import NO_SEAT
        from xlii.plugin_call import invoke_action

        raw = p.read_raw()
        result = invoke_action(source.plugin, raw, source.action, source.params(entry),
                               env=env, timeout=timeout, seat=NO_SEAT)   # code's watcher: the house
    except ValueError as e:
        return Fetched(error=f"{source.plugin}.{source.action}: {e}")
    except Exception as e:  # noqa: BLE001 — a watcher never raises into its runner
        return Fetched(error=f"{source.plugin}.{source.action}: {type(e).__name__}: {e}", transient=True)
    if not result.ok:
        err = result.error or f"HTTP {result.code}"
        low = err.lower()
        # the PDS answers an expired access JWT with HTTP 400 and {"error":"ExpiredToken"}
        # in the BODY (not 401): the body is read too — and only a keyed card can wait on
        # a key; a keyless feed answering 401/403 is that feed's problem, not a login
        keyed = bool(p.auth_env_vars()) and not source.keyless
        return Fetched(error=f"{source.plugin}.{source.action}: {err}",
                       transient=(result.code == 0 or any(t in low for t in _TRANSIENT)),
                       throttled=(result.code == 429),
                       auth=keyed and _auth_rejected(result.code, err, result.body))
    try:
        from xlii.plugin_manifest import parse_manifest
        from xlii.plugin_transforms import apply_transforms, parse_rss

        action = parse_manifest(raw).get_action(source.action)
        if action.body_format == "rss":
            # parse_rss turns ANY well-formed XML into a feed (an HTML block
            # page becomes an empty one), so a feed root is required first.
            head = (result.body or "")[:4096].lower()
            if not any(tag in head for tag in ("<rss", "<feed", "<rdf")):
                return Fetched(error=f"{source.plugin}.{source.action}: unparsable body (not RSS)")
            parsed = parse_rss(result.body)
            if parsed is None:
                return Fetched(error=f"{source.plugin}.{source.action}: unparsable body (not RSS)")
        else:
            parsed = json.loads(result.body)
        parsed = apply_transforms(parsed, action.output_transforms)
    except Exception as e:  # noqa: BLE001 — an unparsable body is this fetch's error
        return Fetched(error=f"{source.plugin}.{source.action}: unparsable body ({type(e).__name__})")
    if isinstance(parsed, dict) and "Information" in parsed and len(parsed) == 1:
        return Fetched(error=f"{source.plugin}: quota ({str(parsed['Information'])[:80]})", quota=True)
    try:
        rows = source.rows(entry, parsed)
    except Exception as e:  # noqa: BLE001 — a body the mapper cannot walk is this fetch's error, not a crash
        return Fetched(error=f"{source.plugin}.{source.action}: unmappable body ({type(e).__name__})")
    return Fetched(rows=rows)


# ----------------------------------------------------------------- tick

@dataclass
class TickReport:
    dark: bool = False
    skipped: bool = False                       # another runner holds the lock
    due: list = field(default_factory=list)     # sources that were due
    fetched: list = field(default_factory=list)  # (source, subject)
    observations: int = 0
    errors: list = field(default_factory=list)
    skipped_sources: list = field(default_factory=list)   # (source, why) — a keyed card whose key is unset


THROTTLE_BACKOFF_S = 3600


def tick(cfg: Any, *, now: Optional[float] = None, base: Optional[Path] = None,
         fetch: Optional[Callable] = None, runner: str = "", force: bool = False,
         stop: Optional[Callable[[], bool]] = None) -> TickReport:
    """One pass: for every due source, fetch each radar subject once, under
    the daily cap, and append what came back. Never raises. ``force`` ignores
    the cadence and market hours (the owner's ``xlii watch tick --force``);
    caps still hold. ``stop`` is the runner's shutdown flag, read between
    subjects, so a closing daemon or face is not held by a long pass."""
    rep = TickReport()
    t = time.time() if now is None else now
    try:
        from xlii.power import house_is_dark

        if house_is_dark():
            rep.dark = True
            return rep
    except Exception:  # noqa: BLE001 — an unreadable meter fails closed
        rep.dark = True
        return rep
    fetch = fetch or (lambda src, entry: plugin_fetch(src, entry, cfg))
    kinds = allowed_kinds(cfg)
    with tick_lock(base) as held:
        if not held:
            rep.skipped = True
            return rep
        radar = prune_radar(t, base)
        for source in SOURCES.values():
            if source.kind not in kinds:
                continue
            enabled, every_s, cap = source_settings(cfg, source)
            if not enabled or cap <= 0:
                continue
            subjects = [e for e in radar if e.get("kind") == source.kind
                        and (source.accepts is None or source.accepts(e))]
            if not subjects:
                continue
            stamp = load_stamp(source.name, base)
            day = _day(t)
            count = int(stamp.get("count") or 0) if stamp.get("day") == day else 0
            # which entries this source has fetched before: an entry's FIRST fetch is
            # history (``backfill``), not news — the filing trigger's lesson, carried on the row
            fetched_before = {str(k) for k in (stamp.get("subjects") or []) if isinstance(k, str)}
            fetched_before &= {subject_key(e.get("subject")) for e in subjects}
            if not force:
                if t - float(stamp.get("epoch") or 0) < every_s:
                    continue
                if source.market_hours and not market_open(t):
                    continue
            if count >= cap:
                continue
            missing = [] if source.keyless else keyed_missing(source)
            if missing:
                # a keyed card with no key: nothing to fetch, no cap burnt — and the
                # stamp is written so the probe (a vault read) waits every_s, not a minute
                rep.skipped_sources.append((source.name, f"key not stored ({', '.join(missing)})"))
                save_stamp(source.name, {"epoch": t, "day": day, "count": count, "skipped": missing,
                                         "subjects": sorted(fetched_before)}, base)
                continue
            waiting = _auth_waiting(source, stamp)
            if waiting:
                # social-watch S3: a rejected token is a desk fact, not an error to repeat
                # every pass — the source waits, named, until the stored key changes
                rep.skipped_sources.append((source.name, waiting))
                save_stamp(source.name, {**stamp, "epoch": t, "day": day, "count": count,
                                         "subjects": sorted(fetched_before)}, base)
                continue
            rep.due.append(source.name)
            # Stamp BEFORE the wire: a racing runner sees "not due" and skips.
            # An unwritable stamp means no gate and no cap, so nothing is fetched.
            if not save_stamp(source.name, {"epoch": t, "day": day, "count": count,
                                            "subjects": sorted(fetched_before)}, base):
                rep.errors.append(f"{source.name}: stamp unwritable — skipped")
                continue
            backoff = 0.0
            auth_wait = ""
            for entry in subjects:
                if stop is not None and stop():
                    rep.errors.append(f"{source.name}: runner stopping — pass cut short")
                    break
                if count >= cap:
                    rep.errors.append(f"{source.name}: daily cap {cap} reached")
                    break
                not_ready = source.ready(entry) if source.ready is not None else ""
                if not_ready:
                    rep.errors.append(f"{source.name}/{entry.get('subject')}: {not_ready}")
                    continue                     # no fetch, no count: the entry waits
                try:
                    got = fetch(source, entry)
                except Exception as e:  # noqa: BLE001 — one subject's failure never ends the pass
                    got = Fetched(error=f"{source.name}/{entry.get('subject')}: {type(e).__name__}: {e}",
                                  transient=True)
                if got.error:
                    rep.errors.append(got.error)
                    # buglog B2: a watch trip's fetch error files a self draft.
                    from xlii.buglog_self import file_self

                    file_self("watch", f"source {source.name}", got.error,
                              evidence={"source": source.name})
                    if got.auth and card_keyed(source) and not source.keyless:
                        # the token was rejected: one line, the source waits for a new key
                        auth_wait = relogin_ask(source)
                        rep.errors.append(auth_wait)
                        break
                    if got.quota:
                        count = cap
                        break
                    if got.throttled:
                        # a per-IP throttle, not a quota: step back an hour and keep the day
                        backoff = THROTTLE_BACKOFF_S
                        break
                    if got.transient:
                        continue
                count += 1
                rows = _dedupe(source.name, list(got.rows), t, base)
                ekey = subject_key(entry.get("subject"))
                if ekey not in fetched_before:
                    for r in rows:
                        r["backfill"] = True
                    fetched_before.add(ekey)
                n = append_observations(rows, source=source.name, runner=runner, now=t, base=base)
                rep.observations += n
                rep.fetched.append((source.name, entry.get("subject")))
            save_stamp(source.name, {"epoch": t + max(0.0, backoff - every_s), "day": day,
                                     "count": count, "subjects": sorted(fetched_before),
                                     **({"auth_wait": auth_wait, "auth_fp": key_fingerprint(source)} if auth_wait else {})},
                       base)
    return rep


def status(cfg: Any, *, now: Optional[float] = None, base: Optional[Path] = None) -> dict:
    """What the owner sees in ``xlii watch list``: the radar and each source's
    stamp — last fetch, today's count against its cap, next due."""
    t = time.time() if now is None else now
    kinds = allowed_kinds(cfg)
    out = {"kinds": list(kinds), "radar": load_radar(base), "sources": []}
    for s in SOURCES.values():
        enabled, every_s, cap = source_settings(cfg, s)
        st = load_stamp(s.name, base)
        last = float(st.get("epoch") or 0)
        count = int(st.get("count") or 0) if st.get("day") == _day(t) else 0
        missing = [] if s.keyless else keyed_missing(s)
        out["sources"].append({
            "name": s.name, "kind": s.kind, "plugin": f"{s.plugin}.{s.action}",
            "enabled": enabled and s.kind in kinds, "every_s": every_s, "daily_cap": cap,
            "today": count, "last": last,
            "next_in_s": max(0, int(every_s - (t - last))) if last else 0,
            "market_hours": s.market_hours,
            "key": f"key not stored ({', '.join(missing)})" if missing else "",
            "auth": _auth_waiting(s, st),
        })
    return out
