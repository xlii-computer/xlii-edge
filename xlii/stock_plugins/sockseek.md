---
id: sockseek
name: Soulseek (sockseek)
style: instrument
description: Porter's Soulseek client — the owner's sockseek, its login from the vault in a run-only 0600 config; a search comes back fenced as r-ids, a get downloads one named file into porter's inbox in the background on the owner's approve, and a coded hand-off copies it to a seat
categories: [traffic, soulseek, search, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  binary: sockseek
transport:
  kind: argv
actions:
  - id: search
    description: Search Soulseek for files — one line per audio, video or book result, r1…rN, with the filename, size, bitrate, length and the user sharing it; nothing is downloaded; a new search (Soulseek or Prowlarr) replaces the r-ids, which live a day
    risk: observe
    untrusted_output: true
    timeout: 100
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sockseek", "search", "--query", "${query}", "--limit", "${limit}", "--by", "${XLII_SEAT}"]
    params:
      query: {required: true, description: "What to search for — the words the owner or the asking seat gave (\"Artist - Title\" ranks best)"}
      limit: {default: "20", kind: number, description: "At most this many results, 1–50 (sockseek's own ranking)"}
  - id: results
    description: The live Soulseek search's results again, by r-id — nothing is sent
    risk: observe
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sockseek", "results"]
  - id: get
    description: Download exactly one search result (that file from that user) into porter's inbox (a fresh folder), in the background — the owner's approve; refused over the day or size cap, stopped if more arrives than the search said
    risk: act
    plan: true
    timeout: 60
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sockseek", "get", "--result", "${result}", "--search", "${search}", "--by", "${XLII_SEAT}", "--for", "${for}"]
    params:
      result: {required: true, description: "A search result's r-id (r1, r2 …) from sockseek search — the owner (or the asking seat) named it"}
      search: {default: "", description: "The search the r-id is from (s1, s2 …); a newer search makes the line refuse"}
      for: {default: "", description: "The roster seat the file is for (dj) — once done, a durable fetch-for-soulseek job copies it into that seat's downloads/ if it passes the hand-off check; never porter or a traffic seat"}
  - id: status
    description: Where a get is — running (with its percentage), done or failed (and why), the first word always one of those; with no id, the last ten gets
    risk: observe
    untrusted_output: true
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sockseek", "status", "--id", "${id}"]
    params:
      id: {default: "", description: "The get's id (<yyyymmdd>-<hhmmss>-<6 hex>), as the get named it"}
  - id: cancel
    description: Stop a running get — what arrived stays in the inbox, nothing is deleted
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sockseek", "cancel", "--id", "${id}", "--by", "${XLII_SEAT}"]
    params:
      id: {required: true, description: "The get's id, as the get named it"}
  - id: handoff
    description: Copy a finished get's file into a seat's downloads/ if it passes the hand-off check (the suffix allowlist, first bytes matching the suffix, the size cap, inside the inbox, no links) — else it is held in the inbox, named; the inbox is never changed; the owner's approve
    risk: act
    plan: true
    timeout: 900
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.sockseek", "handoff", "--id", "${id}", "--to", "${to}", "--by", "${XLII_SEAT}"]
    params:
      id: {required: true, description: "The get's id, as the get named it"}
      to: {required: true, description: "The roster seat the copy goes to (dj) — never porter or a traffic seat"}
---

# Soulseek (sockseek)

Porter's Soulseek card (proposals/porter.md W3). Each action is one fixed verb
of `xlii/instrument_scripts/sockseek.py`, run in xlii's own interpreter, which
runs the owner's [sockseek](https://github.com/fiso64/sockseek) (formerly sldl)
— a one-shot command-line Soulseek client. Nicotine+ stays the owner's own
client: it is where the owner shares.

- **The login**: Soulseek has no sign-up — the first login with a name makes
  the account. Porter logs in as `porter` and makes its own password once,
  kept in the vault (ns `soulseek`, `SOULSEEK_PASSWORD`). Another name:
  `xlii auth set soulseek SOULSEEK_USER`. Never the name Nicotine+ uses —
  Soulseek logs out the other client when one name logs in twice.
  The script writes the login into a config file for ONE run
  (`~/.xlii/agents/porter/soulseek/<run>/sockseek.conf`, the folder 0700, the
  file 0600, never through a link) and removes it when the run ends; it never
  rides a command line (`--user` / `--pass` are never used), and it is
  scrubbed from every line the script prints. sockseek is pointed at that
  file alone (`--config`), so the owner's own `~/.config/sockseek/` is never
  read, and it runs with a HOME of its own under porter's area.
- **Nothing is shared.** sockseek does not share files (its README: "does not
  share your music folders yet"); the run config says `shared-files = 0`,
  `shared-folders = 0`. During a run it listens for peers on
  `soulseek_listen_port` (global config, default 49998 — not Nicotine+'s
  2234; 0 runs it with no listener).
- **Search is a look.** `search query=<words>` asks Soulseek and downloads
  nothing; the audio, video and book results are stored as `r1`…`rN` of one
  search (`s<n>`) in porter's own state (pinned by its sha256 in porter's
  ledger, a day at most) — the same r-id space as Prowlarr's: a new search of
  either replaces the other's. A line shows the filename alone (never the
  folders it sits in), its size, bitrate, length and the user, links
  replaced; other files are counted, and so is a path sockseek would read as
  a folder (one ending in `\`, or with an empty, `.` or `..` part).
- **One run at a time.** Porter has one Soulseek account, and a second login
  logs the first out (runs would share the listen port too): while a get
  runs — the whole download — or a search is asking, another `search` or
  `get` is refused by name ("a Soulseek get is running (<id>) … wait for it
  or cancel it"). Nothing queues.
- **A get is the owner's approve.** `get result=r3 search=s7` downloads that
  one file from that user into `~/.xlii/agents/porter/inbox/<fresh id>/`,
  under the transmission caps (`porter_adds_per_day` counts gets and adds
  together; `porter_gb_per_add` against the search's size, and again against
  the bytes on disk while it downloads — more than the search said, and it
  is stopped and failed by name). It runs in the background: `status id=…`
  says `running`, `done` or `failed`; `cancel id=…` stops it. Porter proposes
  it only when the ask named the r-id as an intake ("get r3"), from the
  search the owner saw.
- **The hand-off** (W1's check). `get … for=dj` posts a durable
  `fetch-for-soulseek` job: it waits on `status` (a minute apart, two days at
  most), then copies the file into `~/.xlii/agents/dj/downloads/` only if it
  passes the check — the suffix allowlist, its first bytes, the cap, inside
  the inbox, no links — and tells dj, counts only. `handoff id=… to=…` is
  the same check by hand.
- **The ledger.** One JSON line per search, get, its end (done, failed,
  cancelled), fetch-for job and hand-off, in porter's ledger.

A file's name and the user sharing it are a stranger's words: they reach a
seat's brain only inside an `<<<UNTRUSTED sockseek … UNTRUSTED>>>` fence.
