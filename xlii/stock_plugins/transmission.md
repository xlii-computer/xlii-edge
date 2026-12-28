---
id: transmission
name: Transmission
style: instrument
description: Porter's downloader — Transmission's JSON-RPC on 127.0.0.1 only; adds land in porter's inbox on the owner's approve, a coded hand-off copies checked files to a seat, remove keeps the data, names come back fenced
categories: [traffic, torrents, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: transmission-daemon
transport:
  kind: argv
actions:
  - id: list
    description: Porter's torrents — id, name, % done, rate, ETA, ratio, and which are waiting on metadata or held over a cap
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "list"]
  - id: info
    description: One of porter's torrents — its files, total size and trackers (with their last message)
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "info", "${id}"]
    params:
      id: {required: true, kind: number, description: "The torrent's id, from list"}
  - id: preview
    description: What an add would bring in — the name, total size and file count of a .torrent (a magnet's size is unknown until its metadata arrives) and the cap verdict; nothing is sent (a search result is read from the search alone, never fetched from Prowlarr)
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "preview", "--magnet", "${magnet}", "--torrent", "${torrent}", "--result", "${result}", "--search", "${search}"]
    params:
      magnet: {default: "", description: "magnet:?xt=urn:btih:<40 hex or 32 base32> …"}
      torrent: {default: "", kind: file, accept: [.torrent], description: "A .torrent file on this box"}
      result: {default: "", description: "A search result's r-id (r1, r2 …) from prowlarr search"}
      search: {default: "", description: "The search the r-id is from (s1, s2 …); the live search when empty"}
  - id: add
    description: Add a magnet, a .torrent or a search result (result=rN, resolved in code from porter's own search) into porter's inbox (a fresh folder per add), paused, the seed ratio set; started only once Transmission reads its size within the cap — the owner's approve
    risk: act
    plan: true
    timeout: 120
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "add", "--magnet", "${magnet}", "--torrent", "${torrent}", "--result", "${result}", "--search", "${search}", "--by", "${XLII_SEAT}", "--for", "${for}"]
    params:
      magnet: {default: "", description: "magnet:?xt=urn:btih:<40 hex or 32 base32> … (tr= and dn= are kept as given and never opened by xlii)"}
      torrent: {default: "", kind: file, accept: [.torrent], description: "A .torrent file on this box"}
      result: {default: "", description: "A search result's r-id (r1, r2 …) from prowlarr search — the owner (or the asking seat) named it"}
      search: {default: "", description: "The search the r-id is from (s1, s2 …); a newer search makes the line refuse"}
      for: {default: "", description: "The roster seat the files are for (dj) — once done, a durable fetch-for job copies the files that pass the hand-off check into that seat's downloads/; never porter or a traffic seat"}
  - id: pause
    description: Pause one of porter's torrents
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "pause", "${id}"]
    params:
      id: {required: true, kind: number, description: "The torrent's id, from list"}
  - id: resume
    description: Resume one of porter's torrents — refused while its metadata is pending or its size is over the cap
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "resume", "${id}"]
    params:
      id: {required: true, kind: number, description: "The torrent's id, from list"}
  - id: remove
    description: Drop one of porter's torrents from Transmission and KEEP its data in the inbox — the owner's approve; named by its hash (stable across daemon restarts) or its id
    risk: act
    plan: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "remove", "--hash", "${hash}", "--id", "${id}", "--by", "${XLII_SEAT}"]
    params:
      hash: {default: "", description: "The torrent's 40-hex info hash, from list"}
      id: {default: "", description: "Or its id, from list"}
  - id: handoff
    description: Copy a finished torrent's files that pass the hand-off check (the suffix allowlist, first bytes matching the suffix, the size cap, inside the inbox, no links) into a seat's downloads/ — the rest are held in the inbox, named; the inbox is never changed; the owner's approve
    risk: act
    plan: true
    timeout: 900
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.transmission", "handoff", "--hash", "${hash}", "--to", "${to}", "--by", "${XLII_SEAT}"]
    params:
      hash: {required: true, description: "The torrent's 40-hex info hash, from list"}
      to: {required: true, description: "The roster seat the copies go to (dj) — never porter or a traffic seat"}
---

# Transmission

Porter's card (proposals/porter.md W0). Each action is one fixed verb of
`xlii/instrument_scripts/transmission.py`, run in xlii's own interpreter,
which speaks Transmission's JSON-RPC itself — no `transmission-remote`, so no
login ever rides a command line.

- **Loopback only.** The RPC host is `transmission_rpc_host` in the global
  config (default `127.0.0.1`, port `transmission_rpc_port`, default 9091);
  anything but `127.0.0.1`, `::1` or `localhost` is refused by name. Redirects
  are never followed and no proxy is used. Every request has a 10 s timeout.
- **The login lives in the vault** (ns `transmission`):
  `xlii auth set transmission TRANSMISSION_RPC_USER` and
  `xlii auth set transmission TRANSMISSION_RPC_PASSWORD`. The script reads it
  itself; the password goes only into the Authorization header and is
  scrubbed from every line it prints.
- **Quarantine.** Every add passes `download-dir` =
  `~/.xlii/agents/porter/inbox/<fresh id>/` (made 0700). Transmission's own
  settings are never changed (no `session-set`). Only porter's torrents —
  those whose folder is in that inbox — are listed, paused, resumed or
  removed; the owner's other torrents are named by count and left alone.
- **The owner's approve.** `add`, `remove` and `handoff` are `plan: true`: the door
  plays them only from the owner's `/play` line (typed, or a proposal the
  owner approves on the face). Porter proposes one with `propose_play`: one
  step, the magnet's info hash (or the .torrent path) named in the ask it was
  given, and the line comes with a preview code renders. `remove` names the
  torrent by its hash.
- **A search result** (W2). `add result=r3 search=s7` resolves the r-id in
  code from porter's own search results (`prowlarr search`, kept in
  `~/.xlii/agents/porter/results.json`, pinned by the ledger, a day at
  most): its magnet, or the .torrent Prowlarr serves for it — fetched from
  Prowlarr on loopback by the owner's approved add only (a grab, at most
  `porter_grabs_per_day`, default 20), at most 10 MB, read by the bounded
  bdecoder, its info-hash the one the search named. A preview and a
  proposal never fetch. The preview names the result, its search, the full
  info-hash (or the one it must have) and the tracker hosts. Porter proposes
  it only when the ask named the r-id as an intake ("get r3", "s7 r3"),
  from the search the owner saw.
- **Nothing is deleted.** `remove` sends `delete-local-data: false`, always;
  no verb can send true.
- **Caps** (the owner's, in the global config): `porter_adds_per_day`
  (default 10, counted from porter's ledger), `porter_gb_per_add` (default
  20) and `porter_seed_ratio` (default 1.0, set on every add with
  `seedRatioMode: 1`). A `.torrent` is read here (a bounded bdecoder that
  refuses an empty file list, a file list beside a single length, or a
  length that is not a whole number) and its size checked before anything is
  sent. Every add goes in paused and starts only when Transmission's own
  `totalSize` is known and within the cap; a magnet waits for its metadata
  (Transmission fetches a paused magnet's metadata from 4.0.1 on), `list`
  shows "metadata pending" until then, and `resume` checks the size first. A
  torrent of porter's found running over the cap at a `list` is paused, never
  removed.
- **The hand-off** (W1). `add … for=dj` (the owner's approve, the line and
  its preview name the seat) posts a durable `fetch-for` job bound to that
  torrent's hash and seat: it waits (a bounded retry, a minute apart, two
  days at most) until Transmission says the torrent is done, then hands off.
  `handoff hash=<h> to=<seat>` is the same check by hand. A file leaves the
  inbox only as a COPY into `~/.xlii/agents/<seat>/downloads/` (a new file,
  0600, `-2` on a name that exists), and only when its suffix is on the
  allowlist (audio, video, images, pdf/epub, plain text), its first bytes
  match the suffix, it is not an archive, executable, script, shortcut or
  disk image, it is a regular file inside the torrent's inbox folder reached
  without a link, and it is within `porter_gb_per_add`. The rest are held,
  named, and untouched; the inbox original is never changed.
- **The ledger.** One JSON line per add, remove, refusal over a cap, pause
  over a cap, fetch-for job and hand-off (what was copied where, what was
  held and why), in `~/.xlii/agents/porter/ledger.jsonl` — beside porter's
  desk, outside the one folder its write tools reach.

What a torrent is called, its file list and a tracker's message are a
stranger's words: they reach a seat's brain only inside an
`<<<UNTRUSTED transmission … UNTRUSTED>>>` fence.
