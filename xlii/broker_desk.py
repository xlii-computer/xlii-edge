"""The ``market`` seat's market connectors and phone widget wire (speak-easy #63;
``proposals/broker-seat.md``; xlii-mojo ``docs/widgets/broker.md``).

``market`` is the house's seat that plugs into markets for rooms and
transactions (renamed cleanly from ``broker`` on 2026-12-17). This first build
is strictly **read only**, boards first, against ``market.xlii.work`` (with a
loopback stand-in override via ``XLII_MARKET_BASE`` for offline tests):

* Phone widget wire (:mod:`xlii.widget_wire`, wire key ``broker``, manifest
  widget name ``market`` advertised as ``urn:xlii:widget:market`` only for the
  ``market`` seat — never a seat turn). Keeping the wire mark ``{"broker": 1}``
  avoids colliding with the ``"market"`` connector-id field on ``boards`` asks::

      {"broker": 1, "cmd": "hello"}
      {"broker": 1, "cmd": "boards", "id": "b1", "board": "<optional>", "q": "<optional>", "market": "<optional>"}
      {"broker": 1, "cmd": "deals", "id": "d1"}

* Read-only enforced in code: no verb that posts a listing, makes or accepts
  an offer, joins a deal room, signs, or spends exists here.
* Strangers' words (titles, bodies, poster aliases, deal descriptions) are
  hygiene-stripped and length-bounded; ``by`` and ``with`` are market aliases
  and never raw addresses/JIDs (falling back to ``"member"``); links are
  strictly ``https://`` only (any other scheme is dropped) and lead back to
  the market's own site, never to another host.
* Outbound market reads fail closed under DARK (``power.house_is_dark``),
  follow no redirects, enforce SSRF host checks on non-loopback hosts, and
  enforce both wall-time deadlines and a hard response-byte cap.
* Audit words carry counts only — never a query, title, alias, or link.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from xlii.text_hygiene import strip_text

PROTO = 1
SEATS = frozenset({"market"})               # clean cut (speak-easy #63): market seat only
WIDGET_NAME = "market"                      # service-discovery manifest name (urn:xlii:widget:market); wire key stays "broker"
CAN = ["boards", "deals"]

DEFAULT_MARKET_ID = "xlii"
DEFAULT_MARKET_NAME = "market.xlii.work"
DEFAULT_MARKET_SITE = "https://market.xlii.work"
DEFAULT_API_BASE = "https://market.xlii.work/functions/v1"
API_BASE_ENV = "XLII_MARKET_BASE"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

MARKETS_MAX = 8
BOARDS_MAX = 20
ITEMS_MAX = 50
TITLE_MAX = 160
TEXT_MAX = 2000
ALIAS_MAX = 64
LINE_MAX = 160
LINK_MAX = 500
QUERY_MAX = 120
DEALS_FILE_MAX = 256 * 1024

MAX_RESPONSE_BYTES = 512 * 1024
HTTP_TIMEOUT_S = 15.0
USER_AGENT = "xlii/1.0 (https://xlii.computer)"

XLII_BOARDS: tuple[dict[str, str], ...] = (
    {"id": "hire", "name": "Hire"},
    {"id": "for-hire", "name": "For hire"},
    {"id": "gigs", "name": "Gigs"},
    {"id": "tools", "name": "Tools"},
    {"id": "collab", "name": "Collab"},
)
XLII_BOARD_IDS = frozenset(b["id"] for b in XLII_BOARDS)

DEAL_STATES = frozenset({"offered", "accepted", "running", "done", "cancelled", "refused"})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MARKET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_BOARD_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class MarketUnavailable(RuntimeError):
    """Raised when a market connector cannot answer (offline, HTTP error, DARK)."""

    def __init__(self, line: str, *, code: str = "unavailable") -> None:
        super().__init__(line)
        self.line = line
        self.code = code


@dataclass(frozen=True)
class MarketConnector:
    """One read-only market connector available to broker."""

    id: str
    name: str
    site_url: str
    plugin_id: str
    boards: tuple[dict[str, str], ...]
    fetch_listings: Callable[[str, str, int], list[dict[str, Any]]]
    fetch_listing: Optional[Callable[[str], Optional[dict[str, Any]]]] = None


# --------------------------------------------------------------------------- #
#  text, alias, timestamp, and https-only link hygiene
# --------------------------------------------------------------------------- #

def _text(value: Any, limit: int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    cleaned, _ = strip_text(str(value))
    plain = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in cleaned)
    return " ".join(plain.split())[:limit]


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _parse_ts(value: Any) -> int:
    """Parse unix seconds or an ISO-8601 timestamp into integer unix seconds."""
    n = _num(value)
    if n is not None and n >= 0:
        return int(n)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return 0
        if s.isdigit():
            return int(s)
        try:
            iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
            dt = datetime.datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return max(0, int(dt.timestamp()))
        except ValueError:
            return 0
    return 0


def safe_alias(raw: Any) -> str:
    """Public poster/counterparty alias; never a raw JID or email address."""
    s = _text(raw, ALIAS_MAX)
    if not s or "@" in s or "://" in s or "/" in s:
        return "member"
    return s


def safe_https_link(raw: Any) -> str:
    """Strictly ``https://`` web links only (docs/widgets/broker.md)."""
    s = _text(raw, LINK_MAX)
    if not s or any(ch.isspace() for ch in s):
        return ""
    parsed = urllib.parse.urlsplit(s)
    if parsed.scheme.lower() != "https" or not parsed.netloc or parsed.username or parsed.password:
        return ""
    return s


def on_market_site(link: str, site_url: str) -> bool:
    """Is *link* on the market's own site: the same host and port as *site_url*?"""
    try:
        a, b = urllib.parse.urlsplit(link), urllib.parse.urlsplit(site_url)
        return bool(a.hostname) and a.hostname.lower() == (b.hostname or "").lower() and (a.port or 443) == (b.port or 443)
    except ValueError:  # a port that is no number
        return False


def _listing_link(site_url: str, listing_id: str, raw_link: Any = "") -> str:
    """A listing's link back to its market. The row's own link is a stranger's
    word: it is kept only when it is on the market's own site, else the page is
    built from the id — the phone shows this link as the market's, and broker
    hands it to the owner to act on."""
    base = safe_https_link(site_url).rstrip("/")
    direct = safe_https_link(raw_link)
    if direct and base and on_market_site(direct, base):
        return direct
    lid = _text(listing_id, 64)
    if base and lid and _SAFE_ID_RE.fullmatch(lid):
        return f"{base}/l/{urllib.parse.quote(lid, safe='')}/"
    return ""


def _is_dark() -> bool:
    """Fail-closed DARK check: an unreadable house meter is DARK."""
    try:
        from xlii import power

        return bool(power.house_is_dark())
    except Exception:  # noqa: BLE001 — handbrake fails closed
        return True


def _normalize_listing(raw: dict[str, Any], *, market_id: str, site_url: str) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    lid = _text(raw.get("id"), 64)
    title = _text(raw.get("title"), TITLE_MAX)
    if not lid or not title:
        return None
    board = _text(raw.get("board"), 32).lower()
    # Read only public alias fields — never jid / poster_jid / email / user_id
    by = safe_alias(raw.get("poster_name") or raw.get("poster_alias") or raw.get("by"))
    at = _parse_ts(raw.get("at") if raw.get("at") is not None else raw.get("created_at"))
    text = _text(raw.get("text") if raw.get("text") is not None else raw.get("body"), TEXT_MAX)
    link = _listing_link(site_url, lid, raw.get("link"))
    item: dict[str, Any] = {
        "id": lid,
        "board": board,
        "title": title,
        "by": by,
        "at": at,
        "text": text,
        "market": market_id,
    }
    if link:
        item["link"] = link
    return item


# --------------------------------------------------------------------------- #
#  HTTP transport for market.xlii.work (stand-in loopback override for tests)
# --------------------------------------------------------------------------- #

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.URLError(f"redirect ({code}) refused")


def xlii_api_base() -> tuple[str, bool]:
    """Return ``(api_root, is_loopback_override)``.

    Honors ``XLII_MARKET_BASE`` ONLY when it points at loopback
    (``127.0.0.1``, ``localhost``, ``::1``) for offline stand-in testing.
    """
    override = os.environ.get(API_BASE_ENV, "").strip().rstrip("/")
    if override:
        u = urllib.parse.urlsplit(override)
        if u.scheme in ("http", "https") and (u.hostname or "").lower() in _LOOPBACK_HOSTS:
            return override, True
    return DEFAULT_API_BASE, False


def _get_json(path_and_query: str, *, allow_404: bool = False) -> Optional[dict[str, Any]]:
    """Bounded, fail-closed-DARK, no-redirect JSON GET against market.xlii.work
    (or its loopback stand-in)."""
    if _is_dark():
        raise MarketUnavailable("House is dark — market lookups paused.", code="closed")

    from xlii.url_safe import ResponseTooLargeError, deadline_http_handlers, read_bounded, validate_url_host

    base, is_loopback = xlii_api_base()
    url = f"{base}{path_and_query}"
    if not is_loopback:
        host_err = validate_url_host(url)
        if host_err:
            raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} is not answering.")

    deadline = time.monotonic() + HTTP_TIMEOUT_S
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        method="GET",
    )
    opener = urllib.request.build_opener(*deadline_http_handlers(deadline), _NoRedirect)
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_S) as resp:
            raw = read_bounded(resp, max_bytes=MAX_RESPONSE_BYTES, deadline=deadline)
    except urllib.error.HTTPError as e:
        if allow_404 and e.code == 404:
            return None
        raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} is not answering.") from None
    except (ResponseTooLargeError, TimeoutError, urllib.error.URLError, OSError):
        raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} is not answering.") from None

    try:
        doc = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} returned an unreadable answer.") from None
    if not isinstance(doc, dict) or doc.get("ok") is False:
        # the market said no, or said something that is no answer: a failure to say, never "nothing there"
        raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} returned an unreadable answer.")
    return doc


def fetch_xlii_market_listings(
    board: str = "",
    q: str = "",
    limit: int = ITEMS_MAX,
) -> list[dict[str, Any]]:
    """Read active listings from ``market.xlii.work`` (or its loopback stand-in).

    Matches ``xlii-market-site``'s ``GET /market-list-listings?board=<board>``
    contract. Returns normalized, sanitized items newest first, capped at *limit*.
    """
    clean_board = _text(board, 32).lower()
    if clean_board and clean_board not in XLII_BOARD_IDS:
        raise ValueError(f"unknown board {clean_board!r} (valid: {', '.join(sorted(XLII_BOARD_IDS))})")
    query_cf = _text(q, QUERY_MAX).casefold()
    cap = max(1, min(ITEMS_MAX, int(limit or ITEMS_MAX)))
    target_boards = (clean_board,) if clean_board else tuple(b["id"] for b in XLII_BOARDS)

    seen_ids: set[str] = set()
    items: list[dict[str, Any]] = []
    for b in target_boards:
        qs = urllib.parse.urlencode({"board": b})
        doc = _get_json(f"/market-list-listings?{qs}")
        raw_list = (doc or {}).get("listings")
        if not isinstance(raw_list, list):
            # an answer that is no list of listings is a failure to say, never an empty board
            raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} returned an unreadable answer.")
        for row in raw_list:
            norm = _normalize_listing(row, market_id=DEFAULT_MARKET_ID, site_url=DEFAULT_MARKET_SITE)
            if norm is None or norm["id"] in seen_ids:
                continue
            if not norm["board"]:
                norm["board"] = b
            if query_cf:
                hay = f"{norm['title']} {norm['text']} {norm['by']} {norm['board']}".casefold()
                if query_cf not in hay:
                    continue
            seen_ids.add(norm["id"])
            items.append(norm)
    items.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
    return items[:cap]


def fetch_xlii_market_listing(listing_id: str) -> Optional[dict[str, Any]]:
    """Read one active listing by id from ``market.xlii.work`` (or stand-in)."""
    lid = _text(listing_id, 64)
    if not lid or not _SAFE_ID_RE.fullmatch(lid):
        raise ValueError(f"invalid listing id {listing_id!r}")
    qs = urllib.parse.urlencode({"id": lid})
    doc = _get_json(f"/market-get-listing?{qs}", allow_404=True)
    if doc is None:
        return None                          # the market's own "not found" (404)
    raw = doc.get("listing")
    if not isinstance(raw, dict):
        raise MarketUnavailable(f"{DEFAULT_MARKET_NAME} returned an unreadable answer.")
    return _normalize_listing(raw, market_id=DEFAULT_MARKET_ID, site_url=DEFAULT_MARKET_SITE)


def xlii_market_connector() -> MarketConnector:
    return MarketConnector(
        id=DEFAULT_MARKET_ID,
        name=DEFAULT_MARKET_NAME,
        site_url=DEFAULT_MARKET_SITE,
        plugin_id="xlii-market",
        boards=XLII_BOARDS,
        fetch_listings=fetch_xlii_market_listings,
        fetch_listing=fetch_xlii_market_listing,
    )


def _card_market_connector(plugin_id: str) -> Optional[MarketConnector]:
    """Build a read-only :class:`MarketConnector` for an additional ``market``-
    category card in broker's loadout."""
    from xlii import plugin_call
    from xlii.plugin import Plugin

    p = Plugin(id=plugin_id)
    if not p.exists():
        return None
    try:
        meta = p.metadata() or {}
        raw_md = p.read_raw()
        manifest = p.manifest()
    except Exception:  # noqa: BLE001
        return None
    if manifest is None:
        return None

    mid = _text(meta.get("market_id") or plugin_id, 32).lower()
    if not _MARKET_ID_RE.fullmatch(mid):
        return None
    mname = _text(meta.get("name") or plugin_id, 60) or mid
    site_url = safe_https_link(meta.get("market_site") or "")

    raw_boards = meta.get("market_boards")
    boards: list[dict[str, str]] = []
    if isinstance(raw_boards, list):
        for entry in raw_boards[:BOARDS_MAX]:
            if isinstance(entry, dict):
                bid = _text(entry.get("id"), 32).lower()
                bname = _text(entry.get("name") or bid, 48)
                if bid and _BOARD_ID_RE.fullmatch(bid):
                    boards.append({"id": bid, "name": bname or bid})
            elif isinstance(entry, str):
                bid = _text(entry, 32).lower()
                if bid and _BOARD_ID_RE.fullmatch(bid):
                    boards.append({"id": bid, "name": bid.replace("-", " ").title()})
    board_tuple = tuple(boards) if boards else XLII_BOARDS
    valid_board_ids = frozenset(b["id"] for b in board_tuple)

    def _fetch(board: str = "", q: str = "", limit: int = ITEMS_MAX) -> list[dict[str, Any]]:
        if _is_dark():
            raise MarketUnavailable("House is dark — market lookups paused.", code="closed")
        clean_board = _text(board, 32).lower()
        if clean_board and clean_board not in valid_board_ids:
            raise ValueError(f"unknown board {clean_board!r}")
        act = manifest.get_action("listings")
        if (
            act is None
            or manifest.needs_plan(act)
            or (manifest.is_instrument and act.risk != "observe")
            or (not manifest.is_instrument and (
                act.method != "GET"
                or manifest.effect != "read-only"
                or (act.risk and act.risk != "observe")
            ))
        ):
            raise MarketUnavailable(f"{mname} is not answering.")
        params: dict[str, Any] = {}
        if "board" in act.params:
            params["board"] = clean_board
        if "q" in act.params:
            params["q"] = _text(q, QUERY_MAX)
        if "limit" in act.params:
            params["limit"] = str(max(1, min(ITEMS_MAX, int(limit or ITEMS_MAX))))
        res = plugin_call.invoke_action(
            plugin_id, raw_md, "listings", params,
            timeout=HTTP_TIMEOUT_S, seat="market", max_bytes=MAX_RESPONSE_BYTES,
        )
        if not res.ok:
            raise MarketUnavailable(f"{mname} is not answering.")
        try:
            doc = json.loads(res.body or "{}")
        except ValueError:
            raise MarketUnavailable(f"{mname} returned an unreadable answer.") from None
        raw_items = doc.get("listings") if isinstance(doc, dict) else doc
        if not isinstance(raw_items, list) or (isinstance(doc, dict) and doc.get("ok") is False):
            # an answer that is no list of listings is a failure to say, never an empty board
            raise MarketUnavailable(f"{mname} returned an unreadable answer.")
        query_cf = _text(q, QUERY_MAX).casefold()
        cap = max(1, min(ITEMS_MAX, int(limit or ITEMS_MAX)))
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in raw_items:
            norm = _normalize_listing(row, market_id=mid, site_url=site_url)
            if norm is None or norm["id"] in seen:
                continue
            if clean_board and norm["board"] and norm["board"] != clean_board:
                continue
            if query_cf:
                hay = f"{norm['title']} {norm['text']} {norm['by']} {norm['board']}".casefold()
                if query_cf not in hay:
                    continue
            seen.add(norm["id"])
            out.append(norm)
        out.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
        return out[:cap]

    return MarketConnector(
        id=mid,
        name=mname,
        site_url=site_url,
        plugin_id=plugin_id,
        boards=board_tuple,
        fetch_listings=_fetch,
    )


def configured_markets(seat: str = "market") -> list[MarketConnector]:
    """Discover the ``market`` seat's configured read-only market connectors
    from its loadout (``xlii-market`` first, plus any additional ``market``-category
    cards on the seat's loadout, capped at :data:`MARKETS_MAX`)."""
    from xlii.seat_caps import is_market_card

    loadout_ids: list[str] = []
    try:
        from xlii.persona import Persona
        from xlii.seat_room import parse_loadout_plugins

        p = Persona(seat)
        if p.exists():
            loadout_ids = parse_loadout_plugins(p.loadout())
    except Exception:  # noqa: BLE001
        loadout_ids = []

    if not loadout_ids and seat in SEATS:
        try:
            from xlii.stock_seats import STOCK_SEATS, stock_loadout

            spec = STOCK_SEATS.get("market")
            if spec is not None:
                loadout_ids = stock_loadout(spec)
        except Exception:  # noqa: BLE001
            loadout_ids = ["xlii-market"]

    connectors: list[MarketConnector] = []
    seen_ids: set[str] = set()
    for pid in loadout_ids:
        if len(connectors) >= MARKETS_MAX:
            break
        if pid == "xlii-market":
            c = xlii_market_connector()
        elif is_market_card(pid):
            c = _card_market_connector(pid)
            if c is None:
                continue
        else:
            continue
        if c.id in seen_ids:
            continue
        seen_ids.add(c.id)
        connectors.append(c)

    if not connectors:
        connectors.append(xlii_market_connector())
    return connectors[:MARKETS_MAX]


# --------------------------------------------------------------------------- #
#  read-only local deals reader (never touches deal rooms or quarantine)
# --------------------------------------------------------------------------- #

def deals_path(seat: str = "market") -> Path:
    """Optional local read-only deals summary on the market seat's desk:
    ``~/.xlii/agents/<seat>/desk/deals.json``."""
    from xlii.project_paths import agent_home

    return agent_home(seat) / "desk" / "deals.json"


def _normalize_deal(raw: Any, sites: tuple[str, ...] = ()) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    did = _text(raw.get("id"), 40)
    what = _text(raw.get("what"), TITLE_MAX)
    if not did or not what:
        return None
    raw_state = _text(raw.get("state"), 20).lower()
    state = raw_state if raw_state in DEAL_STATES else "offered"
    row: dict[str, Any] = {
        "id": did,
        "with": safe_alias(raw.get("with")),
        "what": what,
        "state": state,
        "at": _parse_ts(raw.get("at")),
    }
    line = _text(raw.get("line"), LINE_MAX)
    if line:
        row["line"] = line
    link = safe_https_link(raw.get("link"))
    if link and any(on_market_site(link, site) for site in sites if site):
        row["link"] = link                   # back to a market broker reads, never anywhere else
    return row


def read_deals(seat: str, sites: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read local ``buying`` and ``selling`` deal rows from the market seat's desk,
    newest first, capped at :data:`ITEMS_MAX`. Never follows symlinks and never
    touches deal rooms or quarantine. A row's link is kept only when it is on
    one of *sites* (the sites of the markets this seat reads)."""
    from xlii.project_paths import agent_home

    p = deals_path(seat)
    try:
        if p.is_symlink() or p.parent.is_symlink() or not p.is_file():
            return [], []
        root = agent_home(seat).resolve()
        if not p.resolve().is_relative_to(root):
            return [], []
        if p.stat().st_size > DEALS_FILE_MAX:
            return [], []
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], []
    if not isinstance(doc, dict):
        return [], []

    def _norm_side(rows: Any) -> list[dict[str, Any]]:
        if not isinstance(rows, list):
            return []
        out = [d for r in rows if (d := _normalize_deal(r, sites)) is not None]
        out.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
        return out[:ITEMS_MAX]

    return _norm_side(doc.get("buying")), _norm_side(doc.get("selling"))


# --------------------------------------------------------------------------- #
#  wire answering (docs/widgets/broker.md)
# --------------------------------------------------------------------------- #

def _no(ack: str, rid: str, code: str, line: str) -> dict[str, Any]:
    doc: dict[str, Any] = {"broker": PROTO, "ack": ack}
    if rid:
        doc["id"] = rid
    doc.update(no=code, line=line)
    return doc


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _fit_boards_answer(doc: dict[str, Any]) -> dict[str, Any]:
    from xlii.widget_wire import ANSWER_MAX, size_of

    if size_of(doc) <= ANSWER_MAX:
        return doc
    items = list(doc.get("items") or [])
    out = dict(doc)
    while items and size_of(out) > ANSWER_MAX:
        items.pop()
        out["items"] = items
    if len(items) != len(doc.get("items") or []):
        out["line"] = f"{_count(len(items), 'listing', 'listings')}, newest first"
    return out


def _fit_deals_answer(doc: dict[str, Any]) -> dict[str, Any]:
    from xlii.widget_wire import ANSWER_MAX, size_of

    if size_of(doc) <= ANSWER_MAX:
        return doc
    buying = list(doc.get("buying") or [])
    selling = list(doc.get("selling") or [])
    out = dict(doc)
    while (buying or selling) and size_of(out) > ANSWER_MAX:
        if len(buying) >= len(selling) and buying:
            buying.pop()
        elif selling:
            selling.pop()
        out["buying"] = buying
        out["selling"] = selling
    out["line"] = (
        f"{len(buying)} bought, {len(selling)} sold"
        if (buying or selling)
        else "No deals yet."
    )
    return out


def run(
    seat: str,
    ask: dict[str, Any],
    thread: str = "",
    *,
    connectors: Optional[list[MarketConnector]] = None,
) -> tuple[dict[str, Any], str]:
    """Answer one ask from the market widget by code (never a seat turn).

    Audit words carry counts or status codes only — never a query, title,
    alias, or link.
    """
    cmd = _text(ask.get("cmd"), 20)
    rid = _text(ask.get("id"), 40)
    if type(ask.get("broker")) is not int or ask.get("broker") != PROTO:
        return _no(cmd, rid, "bad-ask", f"This seat speaks broker {PROTO}."), f"{cmd or 'ask'} bad-ask"

    market_list = list(connectors[:MARKETS_MAX]) if connectors is not None else configured_markets(seat)

    if cmd == "hello":
        doc: dict[str, Any] = {
            "broker": PROTO,
            "ack": "hello",
            "seat": seat,
            "can": list(CAN),
            "markets": [{"id": m.id, "name": m.name} for m in market_list],
        }
        if rid:
            doc["id"] = rid
        return doc, "hello"

    if cmd == "boards":
        want_market = _text(ask.get("market"), 32).lower()
        want_board = _text(ask.get("board"), 32).lower()
        want_q = _text(ask.get("q"), QUERY_MAX)

        if want_market:
            chosen = next((m for m in market_list if m.id == want_market), None)
            if chosen is None:
                return _no("boards", rid, "bad-ask", "Unknown market id."), "boards bad-ask"
        else:
            chosen = market_list[0]

        boards_wire = [{"id": b["id"], "name": b["name"]} for b in chosen.boards[:BOARDS_MAX]]
        valid_boards = {b["id"] for b in boards_wire}
        if want_board and want_board not in valid_boards:
            return _no("boards", rid, "bad-ask", "Unknown board id."), "boards bad-ask"

        try:
            items = chosen.fetch_listings(want_board, want_q, ITEMS_MAX)
        except MarketUnavailable as e:
            return _no("boards", rid, e.code, e.line), f"boards {e.code}"
        except ValueError:
            return _no("boards", rid, "bad-ask", "Invalid board query."), "boards bad-ask"

        if items:
            line = f"{_count(len(items), 'listing', 'listings')}, newest first"
        elif want_board or want_q:
            line = "No listings match."
        else:
            line = "No listings yet."

        doc = {
            "broker": PROTO,
            "ack": "boards",
            "boards": boards_wire,
            "items": items[:ITEMS_MAX],
            "line": line,
        }
        if rid:
            doc["id"] = rid
        doc = _fit_boards_answer(doc)
        return doc, f"boards {len(doc['items'])}"

    if cmd == "deals":
        buying, selling = read_deals(seat, tuple(m.site_url for m in market_list))
        line = (
            f"{len(buying)} bought, {len(selling)} sold"
            if (buying or selling)
            else "No deals yet."
        )
        doc = {
            "broker": PROTO,
            "ack": "deals",
            "buying": buying,
            "selling": selling,
            "line": line,
        }
        if rid:
            doc["id"] = rid
        doc = _fit_deals_answer(doc)
        return doc, f"deals {len(doc['buying'])}+{len(doc['selling'])}"

    return _no(cmd, rid, "bad-ask", "Market is read only: hello, boards or deals."), "ask bad-ask"
