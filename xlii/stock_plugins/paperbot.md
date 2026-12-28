---
id: paperbot
name: Paperbot
style: instrument
description: Face of the daemon's isolated public pool — read fresh RSS/Atom headlines (news, sports, finance, podcasts) and enrolled pool-source readings (weather) without fetching past the pool, and curate the public RSS feed list behind the owner's approval
categories: [news, data, instrument]
effect: local-system
trust: subscription
risk: observe
plan: false
untrusted_label: public RSS headlines and pool source readings
probe:
  module: json
transport:
  kind: argv
actions:
  - id: pool
    description: Read fresh public headlines (filtered by category, kind, and hours) and/or enrolled daemon pool readings (weather, etc.) from the house's isolated public pool — strictly read-only, never fetches over the network, never reads private mail or watch observations
    risk: observe
    plan: false
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.paperbot", "pool", "--desk", "${XLII_DESK}",
           "--what=${what}", "--category=${category}", "--kind=${kind}", "--hours=${hours}", "--limit=${limit}"]
    params:
      what: {default: "all", enum: ["all", "headlines", "readings"], description: "Read headlines, card readings (weather, etc.), or both"}
      category: {default: "", description: "Optional category filter (e.g. sport, finance, weather, general, politics)"}
      kind: {default: "", description: "Optional kind filter (news, podcast, weather, or any enrolled pool source kind)"}
      hours: {default: "24", kind: number, description: "Recency window in hours for headlines (1 to 720; default 24)"}
      limit: {default: "25", kind: number, description: "Maximum number of headlines to return (1 to 50; default 25)"}
  - id: news-feeds
    description: Manage or refresh the daemon's public RSS news and podcast feed list (every feed has a kind news|podcast and a category; no limit on feed count; strictly public RSS/Atom, never private mail or YouTube links for podcasts); which feeds is the owner's choice, so it is the owner's line every time
    risk: act
    plan: true
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.paperbot", "news-feeds", "--desk", "${XLII_DESK}",
           "--op=${op}", "--url=${url}", "--urls=${urls}", "--kind=${kind}", "--category=${category}", "--label=${label}"]
    params:
      op: {default: "list", enum: ["list", "add", "remove", "set", "clear", "refresh"], description: "Operation on the public RSS feed list or pool"}
      url: {default: "", description: "One public RSS/Atom URL for op=add or op=remove"}
      urls: {default: "", description: "Comma-separated public RSS/Atom URLs for op=set"}
      kind: {default: "news", enum: ["news", "podcast"], description: "Feed kind: news (read in news breaks and paperbot pad) or podcast (show's own public RSS feed)"}
      category: {default: "general", description: "Category label kept on every item (e.g. general, sport, finance, weather, politics)"}
      label: {default: "", description: "Optional short display label for op=add"}
---

# Paperbot

Face of the house's isolated public pool (`proposals/paperbot-plan.md`, speak-easy #53).

- **`pool` (read-only):** reads fresh public headlines (`<config>/radio/news_pool.json`) and fresh readings from enrolled daemon pool sources (`<config>/radio/pool_readings.json`, such as `open-meteo` weather in °F and mph). Never fetches over the network, never opens the vault, and never reads private mailboxes or watch observations.
- **`news-feeds` (owner approval, `plan: true`):** curates `<config>/radio/news_feeds.json` (`list`, `add`, `remove`, `set`, `clear`, `refresh`). The daemon fetches every configured feed on its own cadence; the DJ and Paperbot both read the same pool.
