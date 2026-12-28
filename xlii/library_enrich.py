"""Collection library enrichment (proposals/collection-library.md, Phase L1).

Works through unique ``(artist, album)`` pairs from **air-marked**
(``on_air=yes``) music collections in the local SQLite catalog — never
track-by-track, never off-air collections — asking keyless public music
reference sources through the house's ``musicbrainz`` and ``wikipedia`` cards
(:func:`xlii.plugin_call.invoke_action`, inheriting the SSRF host/redirect
guard and fetch limits), while keeping its own caller-side pacer (<=1 req/s for
MusicBrainz) and fail-closed DARK check before every call.

Saves 1–3 concise, sanitized, sourced tidbits per pair into the local ``notes``
facts store (keyed by artist and album, separate from ``audit_tags`` so a
future playlist builder can feed or read it) for Live DJ.

Resumable across stops: artist lookups commit immediately (``artist_checked=1``)
before album lookups run, so a stop mid-pair never repeats the artist lookup on
resume, and an artist with multiple albums is only looked up once. Persistent
per-pair HTTP 5xx/network failures mark that row ``error`` so later pairs are
never wedged behind it (and ``retry_errors=True`` retries them). Never opens or
writes any audio file.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from xlii import library as lib
from xlii.text_hygiene import strip_text

ENRICH_LIMIT_DEFAULT = 50
ENRICH_LIMIT_MAX = 200
MAX_TIDBITS_PER_PAIR = 3
TIDBIT_CONCISE_MAX = 260
MAX_RESPONSE_BYTES = 128 * 1024
HTTP_TIMEOUT_S = 15.0
MAX_CONSECUTIVE_ERRORS = 3

USER_AGENT = "xlii/1.0 (https://xlii.computer)"

MB_MIN_INTERVAL_S = 1.05       # MusicBrainz policy: <= 1 req/s
WIKI_MIN_INTERVAL_S = 0.50     # polite Wikipedia REST pacing

VALID_SOURCES = ("musicbrainz", "wikipedia")
DEFAULT_SOURCES = ("musicbrainz", "wikipedia")

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
# Unambiguous music-entity hints checked against Wikipedia description + lead
# sentence (never bare words like "country", "rock", "record", or "pop" that
# false-positive on geography, geology, or sports pages).
_MUSIC_HINT_RE = re.compile(
    r"\b(?:"
    r"band|musician|singer|songwriter|singer-songwriter|rapper|composer|orchestra|"
    r"album|discography|guitarist|drummer|vocalist|pianist|bassist|saxophonist|"
    r"violinist|bandleader|frontman|soundtrack|multi-instrumentalist|"
    r"recording\s+artist|record\s+producer|record\s+label|"
    r"music(?:al)?\s+(?:group|duo|trio|quartet|ensemble|act|project)|"
    r"(?:rock|jazz|hip[- ]hop|country|folk|metal|punk|pop|blues|soul|funk|"
    r"reggae|electronic|indie|alternative|classical)\s+"
    r"(?:band|group|duo|trio|quartet|musician|singer|artist|album|music)"
    r")\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

# Injectable card invoker: (plugin_id, action_id, params, timeout_s) -> (status_code, body_text, error)
CardCall = Callable[[str, str, dict[str, Any], float], tuple[int, str, str]]
# Compat injectable HTTP getter for tests: (url, headers, timeout_s) -> (status_code, body_bytes)
HttpGet = Callable[[str, dict[str, str], float], tuple[int, bytes]]


@dataclass
class EnrichReport:
    collection: str
    synced: int = 0
    processed: int = 0
    done: int = 0
    skipped: int = 0
    errors: int = 0
    tidbits_added: int = 0
    remaining: int = 0
    requests_made: int = 0
    stopped_by: str = "done"   # done | limit | budget | stopped | dark | busy | rate_limited | network_error | empty
    elapsed_s: float = 0.0
    note: str = ""


class _EnrichLock:
    """Exclusive non-blocking flock beside ``catalog.sqlite`` so two catalog
    enrichment batches never run concurrently against remote rate limits."""

    def __init__(self, lock_path: Path) -> None:
        self._path = lock_path
        self._fd: Optional[int] = None
        self.acquired = False

    def __enter__(self) -> "_EnrichLock":
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(str(self._path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError:
            os.close(fd)
            self.acquired = False
            return self
        self._fd = fd
        self.acquired = True
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._fd is not None:
            try:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


def _sanitize_web(raw: Any, limit: int = TIDBIT_CONCISE_MAX) -> str:
    """Strip invisible/injection characters from web text and clamp length."""
    cleaned, _ = strip_text(str(raw or ""))
    return lib._clean_text(cleaned, limit)


def _valid_uuid(raw: Any) -> str:
    s = str(raw or "").strip()
    return s if _UUID_RE.fullmatch(s) else ""


def _parse_year(raw: Any) -> Optional[int]:
    m = lib.YEAR_RE.search(str(raw or ""))
    return int(m.group(1)) if m else None


def _parse_sources(sources: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    if sources is None:
        return DEFAULT_SOURCES
    if isinstance(sources, str):
        parts = [p.strip().lower() for p in sources.split(",") if p.strip()]
    else:
        parts = [str(p or "").strip().lower() for p in sources if str(p or "").strip()]
    if not parts:
        return DEFAULT_SOURCES
    out: list[str] = []
    for p in parts:
        if p not in VALID_SOURCES:
            raise ValueError(f"unsupported enrichment source {p!r} (supported: {', '.join(VALID_SOURCES)})")
        if p not in out:
            out.append(p)
    return tuple(out)


def _card_markdown(plugin_id: str) -> str:
    """Load the installed card markdown for *plugin_id*, falling back to stock."""
    from xlii.plugin import Plugin, stock_markdown

    p = Plugin(id=plugin_id)
    if p.exists():
        return p.read_raw()
    return stock_markdown(plugin_id)


def _default_card_call(
    plugin_id: str,
    action_id: str,
    params: dict[str, Any],
    timeout_s: float,
) -> tuple[int, str, str]:
    """Run one read-only card action through the house's plugin door
    (:func:`xlii.plugin_call.invoke_action`), inheriting SSRF host/redirect
    validation and bounded wall-clock reads."""
    from xlii.instrument_run import NO_SEAT
    from xlii.plugin_call import invoke_action

    raw_md = _card_markdown(plugin_id)
    res = invoke_action(
        plugin_id,
        raw_md,
        action_id,
        params,
        timeout=timeout_s,
        seat=NO_SEAT,
        max_bytes=MAX_RESPONSE_BYTES,
    )
    return int(res.code or 0), str(res.body or ""), str(res.error or "")


def _http_get_via_card_manifest(http_get: HttpGet) -> CardCall:
    """Adapt a test ``http_get(url, headers, timeout_s)`` callback to run
    against the real card manifests (resolving params, URL templates, and
    headers through :mod:`xlii.plugin_manifest` and :mod:`xlii.plugin_call`)."""
    from xlii.plugin_call import _build_url
    from xlii.plugin_manifest import parse_manifest

    manifests: dict[str, Any] = {}

    def _call(plugin_id: str, action_id: str, params: dict[str, Any], timeout_s: float) -> tuple[int, str, str]:
        manifest = manifests.get(plugin_id)
        if manifest is None:
            manifest = parse_manifest(_card_markdown(plugin_id))
            manifests[plugin_id] = manifest
        action = manifest.get_action(action_id) if manifest is not None else None
        if action is None:
            return 0, "", f"unknown action {action_id!r} for plugin {plugin_id!r}"
        merged, errors = action.resolve_params(params)
        if errors:
            return 0, "", "; ".join(errors)
        url, _rest = _build_url(action, merged, {}, action.keys)
        hdrs = dict(action.headers)
        hdrs.setdefault("User-Agent", USER_AGENT)
        hdrs.setdefault("Accept", "application/json")
        try:
            status, raw = http_get(url, hdrs, timeout_s)
        except (TimeoutError, OSError) as e:
            return 0, "", f"network error: {e}"
        body = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
        err = "" if 200 <= int(status) < 300 else f"HTTP {status}"
        return int(status), body, err

    return _call


class _Pacer:
    """Per-source caller-side rate limiter with injectable clock/sleep."""

    def __init__(self, *, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._clock = clock
        self._sleep = sleep
        self._last: dict[str, float] = {}

    def wait(self, source: str, min_interval_s: float) -> None:
        prev = self._last.get(source)
        now = self._clock()
        if prev is not None and min_interval_s > 0:
            rem = min_interval_s - (now - prev)
            if rem > 0:
                self._sleep(rem)
                now = self._clock()
        self._last[source] = now


def _is_dark() -> bool:
    try:
        from xlii import power

        return bool(power.house_is_dark())
    except Exception:  # noqa: BLE001 — the handbrake fails closed (xlii/power.py): a meter that cannot be read is DARK
        return True


# --------------------------------------------------------------------------- #
#  queue sync & status
# --------------------------------------------------------------------------- #

def sync_enrichment_queue(
    collection: str = "",
    *,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> int:
    """Populate ``enrichment_queue`` with unique ``(artist, album)`` pairs from
    present music items in **air-marked** (``on_air=yes``) collections only.
    Existing ``done``/``skipped`` rows are preserved; newly extracted
    MusicBrainz IDs are backfilled onto pending rows. Returns the number of
    new pairs added."""
    ts = time.time() if now is None else float(now)
    con = lib.open_catalog(db_path=db_path)
    try:
        wheres = [
            "c.on_air = 1",
            "i.status = 'present'",
            "i.kind = 'audio'",
            "i.media_class = 'music'",
        ]
        params: list[Any] = []
        if collection:
            col = con.execute("SELECT id, on_air FROM collections WHERE name = ?", (collection,)).fetchone()
            if col is None:
                raise LookupError(f"unknown collection {collection!r}")
            if not int(col["on_air"] or 0):
                raise ValueError(
                    f"collection {collection!r} is not marked for the air (on_air=yes) — "
                    "only air-marked collections are looked up"
                )
            wheres.append("i.collection_id = ?")
            params.append(int(col["id"]))

        rows = con.execute(
            f"SELECT i.collection_id, "
            f"COALESCE(NULLIF(a.album_artist, ''), NULLIF(a.artist, ''), a.path_artist_hint, '') AS eff_artist, "
            f"COALESCE(NULLIF(a.album, ''), a.path_album_hint, '') AS eff_album, "
            f"a.mb_artist_id, a.mb_release_id "
            f"FROM items i "
            f"JOIN collections c ON c.id = i.collection_id "
            f"JOIN audio_meta a ON a.item_id = i.id "
            f"WHERE {' AND '.join(wheres)}",
            params,
        ).fetchall()

        # Deduplicate in Python by (collection_id, artist_key, album_key)
        pairs: dict[tuple[int, str, str], dict[str, str]] = {}
        for r in rows:
            artist = lib._clean_text(r["eff_artist"], 160)
            if not artist:
                continue
            album = lib._clean_text(r["eff_album"], 160)
            key = (int(r["collection_id"]), artist.casefold(), album.casefold())
            mb_a = _valid_uuid(r["mb_artist_id"])
            mb_r = _valid_uuid(r["mb_release_id"])
            cur = pairs.get(key)
            if cur is None:
                pairs[key] = {"artist": artist, "album": album, "mb_artist_id": mb_a, "mb_release_id": mb_r}
            else:
                if mb_a and not cur["mb_artist_id"]:
                    cur["mb_artist_id"] = mb_a
                if mb_r and not cur["mb_release_id"]:
                    cur["mb_release_id"] = mb_r

        added = 0
        for (cid, a_key, al_key), info in sorted(pairs.items()):
            existing = con.execute(
                "SELECT id, mb_artist_id, mb_release_id, state FROM enrichment_queue "
                "WHERE collection_id = ? AND artist_key = ? AND album_key = ?",
                (cid, a_key, al_key),
            ).fetchone()
            if existing is None:
                con.execute(
                    "INSERT INTO enrichment_queue("
                    "collection_id, artist_key, album_key, artist, album, mb_artist_id, mb_release_id, "
                    "state, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                    (cid, a_key, al_key, info["artist"], info["album"],
                     info["mb_artist_id"], info["mb_release_id"], ts),
                )
                added += 1
            else:
                new_a = info["mb_artist_id"] or str(existing["mb_artist_id"] or "")
                new_r = info["mb_release_id"] or str(existing["mb_release_id"] or "")
                if (new_a != existing["mb_artist_id"] or new_r != existing["mb_release_id"]):
                    con.execute(
                        "UPDATE enrichment_queue SET mb_artist_id = ?, mb_release_id = ?, updated_at = ? WHERE id = ?",
                        (new_a, new_r, ts, int(existing["id"])),
                    )
        con.commit()
        return added
    finally:
        con.close()


def enrichment_status(
    collection: str = "",
    *,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Read local enrichment queue counts and stored tidbit totals. Zero network."""
    path = Path(db_path) if db_path is not None else lib.catalog_path()
    if not path.is_file():
        return {
            "collections": [],
            "pending": 0, "done": 0, "skipped": 0, "error": 0,
            "total_pairs": 0, "tidbits_total": 0,
        }
    con = lib.open_catalog(db_path=path)
    try:
        wheres: list[str] = []
        params: list[Any] = []
        if collection:
            wheres.append("c.name = ?")
            params.append(collection)
        w = ("WHERE " + " AND ".join(wheres)) if wheres else ""
        rows = con.execute(
            f"SELECT c.name, "
            f"SUM(CASE WHEN q.state = 'pending' THEN 1 ELSE 0 END) AS pending_n, "
            f"SUM(CASE WHEN q.state = 'done' THEN 1 ELSE 0 END) AS done_n, "
            f"SUM(CASE WHEN q.state = 'skipped' THEN 1 ELSE 0 END) AS skipped_n, "
            f"SUM(CASE WHEN q.state = 'error' THEN 1 ELSE 0 END) AS error_n, "
            f"COUNT(q.id) AS total_n "
            f"FROM collections c LEFT JOIN enrichment_queue q ON q.collection_id = c.id "
            f"{w} GROUP BY c.id ORDER BY c.name COLLATE NOCASE",
            params,
        ).fetchall()
        tidbits_total = int(con.execute("SELECT COUNT(*) FROM notes").fetchone()[0] or 0)
        cols: list[dict[str, Any]] = []
        tot_p = tot_d = tot_s = tot_e = tot_all = 0
        for r in rows:
            p_n = int(r["pending_n"] or 0)
            d_n = int(r["done_n"] or 0)
            s_n = int(r["skipped_n"] or 0)
            e_n = int(r["error_n"] or 0)
            t_n = int(r["total_n"] or 0)
            cols.append({
                "name": str(r["name"]),
                "pending": p_n, "done": d_n, "skipped": s_n, "error": e_n, "total": t_n,
            })
            tot_p += p_n
            tot_d += d_n
            tot_s += s_n
            tot_e += e_n
            tot_all += t_n
        return {
            "collections": cols,
            "pending": tot_p, "done": tot_d, "skipped": tot_s, "error": tot_e,
            "total_pairs": tot_all, "tidbits_total": tidbits_total,
        }
    finally:
        con.close()


# --------------------------------------------------------------------------- #
#  MusicBrainz & Wikipedia fact extractors (public facts only, sanitized)
# --------------------------------------------------------------------------- #

def _lucene_quote(s: str) -> str:
    clean = re.sub(r'["\\]', " ", str(s or "")).strip()
    return f'"{clean}"'


def _pick_mb_artist(artists: list[dict[str, Any]], want_name: str) -> Optional[dict[str, Any]]:
    want_cf = want_name.strip().casefold()
    best: Optional[dict[str, Any]] = None
    best_score = -1
    for a in artists:
        if not isinstance(a, dict):
            continue
        name = _sanitize_web(a.get("name"), 160)
        if not name:
            continue
        try:
            score = int(a.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        exact = name.casefold() == want_cf
        if not exact and score < 85:
            continue
        rank = score + (1000 if exact else 0)
        if rank > best_score:
            best_score = rank
            best = a
    return best


def _artist_tidbits_from_mb(rec: dict[str, Any]) -> list[tuple[str, str]]:
    """Return 1–2 concise ``(text, source)`` facts from a MusicBrainz artist object."""
    name = _sanitize_web(rec.get("name"), 120)
    if not name:
        return []
    mbid = _valid_uuid(rec.get("id"))
    src = f"musicbrainz ({mbid})" if mbid else "musicbrainz"

    atype = _sanitize_web(rec.get("type"), 40)
    country = _sanitize_web(rec.get("country"), 16)
    area = ""
    if isinstance(rec.get("begin-area"), dict):
        area = _sanitize_web(rec["begin-area"].get("name"), 60)
    if not area and isinstance(rec.get("area"), dict):
        area = _sanitize_web(rec["area"].get("name"), 60)
    ls = rec.get("life-span") if isinstance(rec.get("life-span"), dict) else {}
    begin = _sanitize_web(ls.get("begin"), 16)
    end = _sanitize_web(ls.get("end"), 16) if ls.get("ended") else ""
    disambig = _sanitize_web(rec.get("disambiguation"), 100)

    out: list[tuple[str, str]] = []
    bits: list[str] = []
    if atype:
        bits.append(atype.lower())
    if area and country and country.lower() not in area.lower():
        bits.append(f"from {area} ({country})")
    elif area:
        bits.append(f"from {area}")
    elif country:
        bits.append(f"from {country}")
    if begin and end:
        bits.append(f"active {begin}–{end}")
    elif begin:
        verb = "formed" if atype.lower() == "group" else "active since"
        bits.append(f"{verb} {begin}")
    if disambig and disambig.lower() not in name.lower():
        bits.append(disambig)

    if bits:
        fact = _sanitize_web(f"{name}: {', '.join(bits)}.", TIDBIT_CONCISE_MAX)
        if fact:
            out.append((fact, src))

    raw_tags = rec.get("tags") if isinstance(rec.get("tags"), list) else []
    ranked_tags: list[tuple[int, str]] = []
    for t in raw_tags:
        if not isinstance(t, dict):
            continue
        tname = _sanitize_web(t.get("name"), 40)
        if not tname:
            continue
        try:
            cnt = int(t.get("count") or 0)
        except (TypeError, ValueError):
            cnt = 0
        if cnt >= 0:
            ranked_tags.append((cnt, tname))
    ranked_tags.sort(key=lambda x: (-x[0], x[1].lower()))
    top_tags = [t for _, t in ranked_tags[:4]]
    if top_tags:
        tag_fact = _sanitize_web(f"{name} is tagged with {', '.join(top_tags)}.", TIDBIT_CONCISE_MAX)
        if tag_fact:
            out.append((tag_fact, src))

    return out[:2]


def _release_matches_artist(rec: dict[str, Any], want_artist_cf: str) -> bool:
    ac = rec.get("artist-credit") if isinstance(rec.get("artist-credit"), list) else []
    for entry in ac:
        if not isinstance(entry, dict):
            continue
        cand_names = [entry.get("name")]
        if isinstance(entry.get("artist"), dict):
            cand_names.append(entry["artist"].get("name"))
        for raw_name in cand_names:
            credited = _sanitize_web(raw_name, 120).casefold()
            if credited and (credited == want_artist_cf or want_artist_cf in credited or credited in want_artist_cf):
                return True
    return False


def _pick_mb_release(releases: list[dict[str, Any]], want_album: str, want_artist: str) -> Optional[dict[str, Any]]:
    alb_cf = want_album.strip().casefold()
    art_cf = want_artist.strip().casefold()
    best: Optional[dict[str, Any]] = None
    best_rank = -1
    for r in releases:
        if not isinstance(r, dict):
            continue
        title = _sanitize_web(r.get("title"), 160)
        if not title:
            continue
        try:
            score = int(r.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        exact_title = title.casefold() == alb_cf
        if not exact_title and score < 85:
            continue
        # Always require the release's artist credit to match the queried artist:
        # an exact album title credited to another act must never be accepted.
        if not _release_matches_artist(r, art_cf):
            continue
        rank = score + (1000 if exact_title else 0) + 500 + (50 if r.get("date") else 0)
        if rank > best_rank:
            best_rank = rank
            best = r
    return best


def _release_tidbit_from_mb(rec: dict[str, Any], artist_fallback: str) -> tuple[Optional[tuple[str, str]], Optional[int]]:
    """Return ``((text, source), year)`` from a MusicBrainz release object."""
    title = _sanitize_web(rec.get("title"), 120)
    if not title:
        return None, None
    mbid = _valid_uuid(rec.get("id"))
    src = f"musicbrainz ({mbid})" if mbid else "musicbrainz"
    ac = rec.get("artist-credit") if isinstance(rec.get("artist-credit"), list) else []
    artist = _sanitize_web(ac[0].get("name") if ac and isinstance(ac[0], dict) else "", 100) or artist_fallback
    date = _sanitize_web(rec.get("date"), 16)
    year = _parse_year(date)
    country = _sanitize_web(rec.get("country"), 16)
    label = ""
    linfo = rec.get("label-info") if isinstance(rec.get("label-info"), list) else []
    for li in linfo:
        if isinstance(li, dict) and isinstance(li.get("label"), dict):
            lbl = _sanitize_web(li["label"].get("name"), 80)
            if lbl and lbl.lower() != "[no label]":
                label = lbl
                break
    bits: list[str] = []
    if date:
        bits.append(f"released {date}")
    if label:
        bits.append(f"on {label}")
    if country:
        bits.append(f"({country})")
    if not bits:
        return None, year
    fact = _sanitize_web(f"{title} by {artist}: {' '.join(bits)}.", TIDBIT_CONCISE_MAX)
    return ((fact, src) if fact else None), year


def _tidbit_from_wikipedia(doc: dict[str, Any], want_artist: str) -> Optional[tuple[str, str]]:
    """Extract one concise music-verified lead sentence from a Wikipedia REST summary."""
    if not isinstance(doc, dict):
        return None
    if str(doc.get("type") or "").strip().lower() == "disambiguation":
        return None
    title = _sanitize_web(doc.get("title"), 120)
    desc = _sanitize_web(doc.get("description"), 160)
    extract = _sanitize_web(doc.get("extract"), 800)
    if not title or not extract:
        return None
    first_sent = _SENTENCE_SPLIT_RE.split(extract, 1)[0].strip()
    if not first_sent:
        return None
    if not _MUSIC_HINT_RE.search(f"{desc} {first_sent}"):
        return None
    # Verify the page actually relates to the requested artist
    want_cf = want_artist.strip().casefold()
    if want_cf not in title.casefold() and want_cf not in first_sent.casefold():
        return None
    fact = _sanitize_web(first_sent, TIDBIT_CONCISE_MAX)
    if not fact:
        return None
    return fact, f"wikipedia:{title}"


# --------------------------------------------------------------------------- #
#  batch runner
# --------------------------------------------------------------------------- #

class _TransientStop(Exception):
    def __init__(self, reason: str, note: str = "") -> None:
        super().__init__(note or reason)
        self.reason = reason
        self.note = note


class _PairError(Exception):
    """Per-pair HTTP 5xx or network failure — marks this row ``error`` so later
    pairs are not wedged behind it."""


def enrich_batch(
    collection: str = "",
    *,
    limit: int = ENRICH_LIMIT_DEFAULT,
    budget_s: float = 0.0,
    sources: str | list[str] | tuple[str, ...] | None = None,
    retry_errors: bool = False,
    should_stop: Optional[Callable[[], bool]] = None,
    card_call: Optional[CardCall] = None,
    http_get: Optional[HttpGet] = None,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], None]] = None,
    db_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> EnrichReport:
    """Enrich up to *limit* (<=200) pending ``(artist, album)`` pairs from
    air-marked (``on_air=yes``) music collections through the house's
    ``musicbrainz`` and ``wikipedia`` cards. Safe to stop mid-batch and resume."""
    t_clock = clock or time.monotonic
    t_sleep = sleep or time.sleep
    if card_call is not None:
        invoker = card_call
    elif http_get is not None:
        invoker = _http_get_via_card_manifest(http_get)
    else:
        invoker = _default_card_call
    src_list = _parse_sources(sources)
    lim = max(1, min(ENRICH_LIMIT_MAX, int(limit or ENRICH_LIMIT_DEFAULT)))
    t0 = t_clock()

    report = EnrichReport(collection=collection or "on-air")
    path = Path(db_path) if db_path is not None else lib.catalog_path()
    if not path.is_file():
        report.stopped_by = "empty"
        report.note = "catalog is empty — add and scan a collection first"
        report.elapsed_s = round(t_clock() - t0, 3)
        return report

    lock_path = path.parent / lib.ENRICH_LOCK
    with _EnrichLock(lock_path) as lock:
        if not lock.acquired:
            st = enrichment_status(collection, db_path=path)
            report.remaining = st["pending"]
            report.stopped_by = "busy"
            report.note = "another catalog enrichment batch is already running"
            report.elapsed_s = round(t_clock() - t0, 3)
            return report

        report.synced = sync_enrichment_queue(collection, db_path=path, now=now)
        pacer = _Pacer(clock=t_clock, sleep=t_sleep)

        def _fetch_card_json(
            plugin_id: str,
            action_id: str,
            params: dict[str, Any],
            min_interval_s: float,
        ) -> Optional[dict[str, Any]]:
            if _is_dark():
                raise _TransientStop("dark", "house is DARK — outbound catalog lookups paused")
            if should_stop is not None and should_stop():
                raise _TransientStop("stopped", "stopped on request")
            if budget_s > 0 and (t_clock() - t0) >= budget_s:
                raise _TransientStop("budget", "batch wall-time budget reached")
            pacer.wait(plugin_id, min_interval_s)
            if _is_dark():
                raise _TransientStop("dark", "house is DARK — outbound catalog lookups paused")
            if should_stop is not None and should_stop():
                raise _TransientStop("stopped", "stopped on request")
            report.requests_made += 1
            try:
                status, body_text, err = invoker(plugin_id, action_id, params, HTTP_TIMEOUT_S)
            except (TimeoutError, OSError) as e:
                raise _PairError(f"{plugin_id} unreachable: {e}") from None
            if status in (429, 503):
                raise _TransientStop("rate_limited", f"{plugin_id} asked to slow down (HTTP {status})")
            if status == 404:
                return None
            if status >= 500:
                raise _PairError(f"{plugin_id} returned HTTP {status}")
            if status == 0:
                raise _PairError(err or f"{plugin_id} lookup failed")
            if status != 200:
                return None
            try:
                doc = json.loads(body_text)
            except ValueError:
                return None
            return doc if isinstance(doc, dict) else None

        con = lib.open_catalog(db_path=path)
        try:
            if not collection:
                on_air_n = int(
                    con.execute("SELECT COUNT(*) FROM collections WHERE on_air = 1").fetchone()[0] or 0
                )
                if on_air_n == 0:
                    report.remaining = 0
                    report.stopped_by = "done"
                    report.note = "no collections marked for the air (on_air=yes)"
                    report.elapsed_s = round(t_clock() - t0, 3)
                    return report

            wheres = [
                "c.on_air = 1",
                "q.state IN ('pending', 'error')" if retry_errors else "q.state = 'pending'",
            ]
            params: list[Any] = []
            if collection:
                wheres.append("c.name = ?")
                params.append(collection)

            queue_rows = con.execute(
                f"SELECT q.* FROM enrichment_queue q "
                f"JOIN collections c ON c.id = q.collection_id "
                f"WHERE {' AND '.join(wheres)} ORDER BY q.id ASC LIMIT ?",
                [*params, lim],
            ).fetchall()

            if not queue_rows:
                report.remaining = 0
                report.stopped_by = "done"
                report.elapsed_s = round(t_clock() - t0, 3)
                return report

            # Artists already looked up in prior batches or earlier pairs in this batch
            # (never re-search the same artist for every one of their albums).
            checked_artists: set[str] = {
                str(r[0])
                for r in con.execute(
                    "SELECT DISTINCT artist_key FROM enrichment_queue WHERE artist_checked = 1"
                ).fetchall()
                if r[0]
            }
            consecutive_errors = 0

            for row in queue_rows:
                if _is_dark():
                    report.stopped_by = "dark"
                    report.note = "house is DARK — outbound catalog lookups paused"
                    break
                if should_stop is not None and should_stop():
                    report.stopped_by = "stopped"
                    report.note = "stopped cleanly mid-batch; remaining pairs stay pending"
                    break
                if budget_s > 0 and (t_clock() - t0) >= budget_s:
                    report.stopped_by = "budget"
                    report.note = "batch wall-time budget reached; run again to resume"
                    break

                qid = int(row["id"])
                artist = str(row["artist"])
                album = str(row["album"] or "")
                artist_key = str(row["artist_key"])
                mb_artist_id = _valid_uuid(row["mb_artist_id"])
                mb_release_id = _valid_uuid(row["mb_release_id"])
                row_artist_checked = bool(int(row["artist_checked"] or 0))

                try:
                    sources_used: list[str] = []
                    mb_year: Optional[int] = None
                    written = 0
                    ts_now = time.time() if now is None else float(now)

                    existing_artist_notes = int(
                        con.execute(
                            "SELECT COUNT(*) FROM notes WHERE scope = 'artist' AND scope_key = ?",
                            (artist_key,),
                        ).fetchone()[0]
                        or 0
                    )

                    # 1. Artist lookups (MusicBrainz + optional Wikipedia fallback) —
                    # run at most ONCE per artist across all albums/batches, and commit
                    # immediately so a stop during the album lookup never duplicates it.
                    if not row_artist_checked and artist_key not in checked_artists:
                        artist_tidbits: list[tuple[str, str]] = []
                        if "musicbrainz" in src_list and existing_artist_notes < 2:
                            if mb_artist_id:
                                artist_rec = _fetch_card_json(
                                    "musicbrainz",
                                    "artist",
                                    {"mbid": mb_artist_id, "inc": "tags"},
                                    MB_MIN_INTERVAL_S,
                                )
                            else:
                                mb_a_doc = _fetch_card_json(
                                    "musicbrainz",
                                    "search-artist",
                                    {"query": f"artist:{_lucene_quote(artist)}", "limit": "5"},
                                    MB_MIN_INTERVAL_S,
                                )
                                artist_rec = _pick_mb_artist(
                                    (mb_a_doc or {}).get("artists") or [], artist
                                )
                            if artist_rec:
                                for fact_text, fact_src in _artist_tidbits_from_mb(artist_rec):
                                    artist_tidbits.append((fact_text, fact_src))
                                    if "musicbrainz" not in sources_used:
                                        sources_used.append("musicbrainz")

                        if (
                            "wikipedia" in src_list
                            and (existing_artist_notes + len(artist_tidbits)) < 2
                        ):
                            wiki_doc = _fetch_card_json(
                                "wikipedia",
                                "page_summary",
                                {"title": artist.replace(" ", "_")},
                                WIKI_MIN_INTERVAL_S,
                            )
                            wiki_fact = _tidbit_from_wikipedia(wiki_doc or {}, artist)
                            if wiki_fact is not None:
                                artist_tidbits.append(wiki_fact)
                                if "wikipedia" not in sources_used:
                                    sources_used.append("wikipedia")

                        for fact_text, fact_src in artist_tidbits[:MAX_TIDBITS_PER_PAIR]:
                            saved = lib.add_tidbit(
                                "artist", artist, fact_text, label=artist, source=fact_src,
                                deduplicate=True, db_path=path, now=ts_now,
                            )
                            if not saved.get("deduplicated"):
                                written += 1
                        con.execute(
                            "UPDATE enrichment_queue SET artist_checked = 1, "
                            "tidbits_written = tidbits_written + ?, updated_at = ? WHERE id = ?",
                            (written, ts_now, qid),
                        )
                        con.commit()
                        checked_artists.add(artist_key)
                        report.tidbits_added += written
                        existing_artist_notes += written

                    # 2. Album / release lookup via MusicBrainz card
                    album_written = 0
                    if "musicbrainz" in src_list and album and written < MAX_TIDBITS_PER_PAIR:
                        if mb_release_id:
                            rel_rec = _fetch_card_json(
                                "musicbrainz",
                                "release",
                                {"mbid": mb_release_id, "inc": "labels+artists"},
                                MB_MIN_INTERVAL_S,
                            )
                        else:
                            mb_r_doc = _fetch_card_json(
                                "musicbrainz",
                                "search-release",
                                {
                                    "query": f"release:{_lucene_quote(album)} AND artist:{_lucene_quote(artist)}",
                                    "limit": "5",
                                },
                                MB_MIN_INTERVAL_S,
                            )
                            rel_rec = _pick_mb_release(
                                (mb_r_doc or {}).get("releases") or [], album, artist
                            )
                        if rel_rec:
                            rel_fact, rel_year = _release_tidbit_from_mb(rel_rec, artist)
                            if rel_year is not None:
                                mb_year = rel_year
                            if rel_fact is not None:
                                fact_text, fact_src = rel_fact
                                akey = lib.album_tidbit_key(artist, album)
                                saved = lib.add_tidbit(
                                    "album", akey, fact_text, label=f"{artist} — {album}",
                                    source=fact_src, deduplicate=True, db_path=path, now=ts_now,
                                )
                                if not saved.get("deduplicated"):
                                    album_written += 1
                                    report.tidbits_added += 1
                                if "musicbrainz" not in sources_used:
                                    sources_used.append("musicbrainz")

                except _TransientStop as stop:
                    # Leave this row 'pending' (keeping any artist_checked=1 progress
                    # already committed) and end the batch cleanly.
                    report.stopped_by = stop.reason
                    report.note = stop.note
                    break
                except _PairError as pe:
                    err_text = _sanitize_web(str(pe), 200) or "lookup failed"
                    con.execute(
                        "UPDATE enrichment_queue SET state = 'error', error = ?, updated_at = ? WHERE id = ?",
                        (err_text, time.time() if now is None else float(now), qid),
                    )
                    con.commit()
                    report.processed += 1
                    report.errors += 1
                    consecutive_errors += 1
                    if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                        report.stopped_by = "network_error"
                        report.note = err_text
                        break
                    continue

                consecutive_errors = 0
                total_written = written + album_written
                final_state = (
                    "done"
                    if (total_written > 0 or existing_artist_notes > 0 or mb_year is not None)
                    else "skipped"
                )
                con.execute(
                    "UPDATE enrichment_queue SET state = ?, artist_checked = 1, "
                    "tidbits_written = tidbits_written + ?, "
                    "mb_year = COALESCE(?, mb_year), source = ?, error = '', updated_at = ? WHERE id = ?",
                    (final_state, album_written, mb_year, ",".join(sources_used), ts_now, qid),
                )
                con.commit()

                report.processed += 1
                if final_state == "done":
                    report.done += 1
                else:
                    report.skipped += 1

            # Count remaining pending rows in air-marked collections
            rem_w = ["c.on_air = 1", "q.state = 'pending'"]
            rem_p: list[Any] = []
            if collection:
                rem_w.append("c.name = ?")
                rem_p.append(collection)
            report.remaining = int(
                con.execute(
                    f"SELECT COUNT(*) FROM enrichment_queue q "
                    f"JOIN collections c ON c.id = q.collection_id WHERE {' AND '.join(rem_w)}",
                    rem_p,
                ).fetchone()[0]
                or 0
            )
            if report.stopped_by == "done" and report.remaining > 0 and report.processed >= lim:
                report.stopped_by = "limit"
        finally:
            con.close()

    report.elapsed_s = round(t_clock() - t0, 3)
    return report
