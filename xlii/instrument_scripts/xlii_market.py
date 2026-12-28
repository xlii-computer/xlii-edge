"""Read-only connector verbs for ``market.xlii.work`` — the ``xlii-market``
stock card (``xlii/stock_plugins/xlii-market.md``, speak-easy #63).

Verbs: ``boards``, ``listings``, ``listing``. Strictly read only: no verb
posts a listing, makes or accepts an offer, joins a deal room, signs, or
spends. Only the ``market`` seat (and the owner at the desk) may invoke it;
any other seat is refused by name.

Honors ``XLII_MARKET_BASE`` only on loopback for stand-in tests, respects
fail-closed DARK, follows no redirects, and enforces bounded reads via
:mod:`xlii.broker_desk`.
"""

from __future__ import annotations

import argparse
import sys
from typing import Optional

from xlii.instrument_scripts import Parser, Refusal, play


def _caller(seat: str) -> None:
    from xlii import broker_desk as bd
    from xlii.project_paths import seat_slug

    name = seat_slug(str(seat or ""))
    if name not in bd.SEATS and name not in ("owner", "house"):
        raise Refusal("xlii-market is the market seat's connector: ask the market seat")


def v_boards(a: argparse.Namespace) -> str:
    from xlii import broker_desk as bd

    _caller(a.seat)
    lines = [f"{bd.DEFAULT_MARKET_NAME} boards:"]
    for b in bd.XLII_BOARDS:
        lines.append(f"- {b['id']}: {b['name']}")
    return "\n".join(lines)


def v_listings(a: argparse.Namespace) -> str:
    from xlii import broker_desk as bd

    _caller(a.seat)
    raw_limit = str(getattr(a, "limit", "") or "20").strip()
    try:
        limit = int(raw_limit)
    except ValueError:
        raise Refusal(f"limit must be an integer between 1 and {bd.ITEMS_MAX}") from None
    if limit < 1 or limit > bd.ITEMS_MAX:
        raise Refusal(f"limit must be between 1 and {bd.ITEMS_MAX}")

    board = str(getattr(a, "board", "") or "").strip().lower()
    q = str(getattr(a, "q", "") or "").strip()
    try:
        items = bd.fetch_xlii_market_listings(board=board, q=q, limit=limit)
    except ValueError as e:
        raise Refusal(str(e)) from None
    except bd.MarketUnavailable as e:
        raise Refusal(e.line) from None

    if not items:
        scope = f" on {board}" if board else ""
        return f"{bd.DEFAULT_MARKET_NAME}: no active listings{scope}"

    lines = [f"{bd.DEFAULT_MARKET_NAME}: {len(items)} listing{'s' if len(items) != 1 else ''}, newest first"]
    for it in items:
        snippet = it["text"][:180]
        if len(it["text"]) > 180:
            snippet += "…"
        link_bit = f" · {it['link']}" if it.get("link") else ""
        lines.append(f"- [{it['board']}] {it['title']} (id={it['id']}, by {it['by']}){link_bit}")
        if snippet:
            lines.append(f"  {snippet}")
    return "\n".join(lines)


def v_listing(a: argparse.Namespace) -> str:
    from xlii import broker_desk as bd

    _caller(a.seat)
    lid = str(getattr(a, "id", "") or "").strip()
    if not lid:
        raise Refusal("listing id is required")
    try:
        item = bd.fetch_xlii_market_listing(lid)
    except ValueError as e:
        raise Refusal(str(e)) from None
    except bd.MarketUnavailable as e:
        raise Refusal(e.line) from None

    if item is None:
        return f"{bd.DEFAULT_MARKET_NAME}: listing {lid!r} not found"

    lines = [
        f"[{item['board']}] {item['title']}",
        f"id: {item['id']} · by: {item['by']} · at: {item['at']}",
    ]
    if item.get("link"):
        lines.append(f"link: {item['link']}")
    if item.get("text"):
        lines.append(item["text"])
    return "\n".join(lines)


def build_parser() -> Parser:
    p = Parser(
        prog="python -m xlii.instrument_scripts.xlii_market",
        description="Read-only market.xlii.work connector for the market seat (boards, listings, listing).",
    )
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    s_boards = sub.add_parser("boards", help="List available market boards")
    s_boards.add_argument("--seat", required=True)
    s_boards.add_argument("--desk", default="")
    s_boards.set_defaults(verb_fn=v_boards)

    s_list = sub.add_parser("listings", help="List active listings on a board or across all boards")
    s_list.add_argument("--seat", required=True)
    s_list.add_argument("--desk", default="")
    s_list.add_argument("--board", default="")
    s_list.add_argument("--q", default="")
    s_list.add_argument("--limit", default="20")
    s_list.set_defaults(verb_fn=v_listings)

    s_one = sub.add_parser("listing", help="Read one active listing by id")
    s_one.add_argument("--seat", required=True)
    s_one.add_argument("--desk", default="")
    s_one.add_argument("--id", required=True)
    s_one.set_defaults(verb_fn=v_listing)

    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


__all__ = ["build_parser", "main"]

if __name__ == "__main__":
    sys.exit(main())
