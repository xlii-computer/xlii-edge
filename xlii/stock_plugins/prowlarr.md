---
id: prowlarr
name: Prowlarr
style: instrument
description: Porter's torrent search — the owner's Prowlarr on 127.0.0.1 only, its API key in the vault; results come back fenced as r-ids (no links), and Transmission adds one by its r-id on the owner's approve
categories: [traffic, torrents, search, instrument]
effect: local-system
trust: subscription
risk: observe
plan: false
probe:
  binary: [Prowlarr, prowlarr]
transport:
  kind: argv
actions:
  - id: search
    description: Search the owner's Prowlarr indexers for torrents — one line per result, r1…rN, with the title, size, seeders, leechers, indexer and the info-hash's first 8 hex; a new search replaces the r-ids, which live a day
    risk: observe
    untrusted_output: true
    timeout: 90
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.prowlarr", "search", "--query", "${query}", "--category", "${category}", "--limit", "${limit}", "--by", "${XLII_SEAT}"]
    params:
      query: {required: true, description: "What to search for — the words the owner or the asking seat gave"}
      category: {default: "any", enum: [music, movies, tv, books, software, any], description: "Newznab's top-level category (music 3000, movies 2000, tv 5000, books 7000, software 4000) or any"}
      limit: {default: "20", kind: number, description: "At most this many results, 1–50 (the most seeded first)"}
  - id: results
    description: The live search's results again, by r-id — nothing is sent
    risk: observe
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.prowlarr", "results"]
---

# Prowlarr

Porter's search card (proposals/porter.md W2). Each action is one fixed verb
of `xlii/instrument_scripts/prowlarr.py`, run in xlii's own interpreter,
which speaks Prowlarr's API itself (`GET /api/v1/search`, the key in the
`X-Api-Key` header) — the key never rides a command line.

- **Loopback only.** Prowlarr's address is `prowlarr_host` in the global
  config (default `127.0.0.1`, port `prowlarr_port`, default 9696, and
  `prowlarr_url_base` when Prowlarr has a URL Base); anything but
  `127.0.0.1`, `::1` or `localhost` is refused by name. Redirects are never
  followed and no proxy is used; an answer over 8 MB is refused.
- **The key lives in the vault** (ns `prowlarr`):
  `xlii auth set prowlarr PROWLARR_API_KEY` (Prowlarr: Settings → General →
  API Key). It is scrubbed from every line the script prints.
- **Search is a look; Transmission downloads.** A search stores its torrent
  results as `r1`…`rN` of one search (`s<n>`), for a day, in porter's own
  state (`~/.xlii/agents/porter/results.json`, pinned by its sha256 in
  porter's ledger; no seat reads or writes it). A new search replaces the
  r-ids. `transmission add result=r3` (the owner's approve) resolves the
  r-id in code and adds it under every Transmission rule: paused, the size
  cap by Transmission's own reading, the quarantine inbox, the ledger,
  `for=<seat>`.
- **No links to the brain.** A result line carries its r-id, title, size,
  seeders, leechers, indexer and the info-hash's first 8 hex — never a
  magnet, a tracker or a download URL; a URL inside a title is replaced.

What a result is called and which indexer has it are strangers' words: they
reach a seat's brain only inside an `<<<UNTRUSTED prowlarr … UNTRUSTED>>>`
fence.
