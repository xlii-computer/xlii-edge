---
id: xlii-market
name: xlii Market
style: instrument
description: Read-only connector for market.xlii.work — browse boards, list active listings, and inspect a listing (market seat's card; never posts, accepts, signs, or spends)
categories: [market, reference, instrument]
effect: read-only
trust: subscription
risk: observe
plan: false
untrusted_label: market listings and poster aliases
probe:
  module: json
transport:
  kind: argv
actions:
  - id: boards
    description: List the boards on market.xlii.work (hire, for-hire, gigs, tools, collab)
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.xlii_market", "boards",
           "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}"]
  - id: listings
    description: List active listings from one board or across all boards on market.xlii.work (read only; poster alias only, never raw addresses)
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.xlii_market", "listings",
           "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}",
           "--board=${board}", "--q=${q}", "--limit=${limit}"]
    params:
      board: {default: "", enum: ["", "hire", "for-hire", "gigs", "tools", "collab"], description: "Board slug (empty lists across all boards)"}
      q: {default: "", description: "Optional search words to filter listings"}
      limit: {default: "20", description: "Max listings to return (1 to 50)"}
  - id: listing
    description: Read one active listing by id on market.xlii.work (read only)
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.xlii_market", "listing",
           "--seat", "${XLII_SEAT}", "--desk", "${XLII_DESK}",
           "--id=${id}"]
    params:
      id: {required: true, description: "Listing id from listings"}
---

# xlii Market

Read-only connector for `market.xlii.work` (`proposals/broker-seat.md`,
speak-easy #63).

- **Whose.** Only the `market` seat holds and calls market connectors — never
  Mojo and never another seat, so market listings and future sign-ins stay off
  the house's other turns.
- **Read only.** Lists boards (`hire`, `for-hire`, `gigs`, `tools`, `collab`),
  searches active listings, and reads one listing by id. No verb posts a
  listing, makes or accepts an offer, joins a deal room, signs, or spends.
- **Safety.** Respects the DARK handbrake (fails closed), follows no redirects,
  enforces response byte caps and wall-time limits, never exposes a poster's
  raw address (`member` when no public alias is set), emits `https://` web
  links only, and fences every answer as strangers' words
  (`untrusted_output: true`).
