---
id: library
name: Collection Library
style: instrument
description: Fast local SQLite + FTS5 snapshot catalog for music and large collections — lives on the box's own disk, scans incrementally with mount-away safety, searches offline in milliseconds, builds .m3u playlists for mpv/vlc/radio, tags media classes (music/comedy/skit/commercial), keeps verified DJ tidbits, and proposes tag fixes without ever writing to collection files
categories: [media, audio, data, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
untrusted_label: collection file names, audio tags, and catalog notes
probe:
  module: _sqlite3
transport:
  kind: argv
actions:
  - id: collections
    description: List registered collections, item counts, pending tag reads, last snapshot time, and online/offline status
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "collections",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}"]
  - id: add
    description: Register or update a collection root in the local catalog (owner-approved plan action; never writes to the collection folder; off-air by default unless on_air=yes)
    risk: act
    plan: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "add",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--name=${name}", "--root=${root}", "--kind=${kind}",
           "--include=${include}", "--exclude=${exclude}", "--on-air=${on_air}"]
    params:
      name: {required: true, description: "Short collection name (e.g. music)"}
      root: {required: true, kind: folder, description: "Existing root folder of the collection"}
      kind: {default: "audio", enum: ["audio", "generic"], description: "Collection kind (audio first)"}
      include: {default: "", description: "Optional comma-separated relative subfolder prefixes to include (left out on a collection that exists: kept as they are; none clears them)"}
      exclude: {default: "", description: "Optional comma-separated relative subfolder prefixes to skip (e.g. TBS,trashbox,Ableton; left out on a collection that exists: kept as they are; none clears them)"}
      on_air: {default: "", enum: ["", "yes", "no"], description: "yes marks this collection for the air: once any collection is registered, the radio station finds and plays only files under a marked one (default off for new collections)"}
  - id: scan
    description: Take an incremental folder snapshot and/or extract pending audio tags in resumable, budgeted batches (owner-approved plan action; mount-away safe; never modifies collection files)
    risk: act
    plan: true
    output: interpret
    timeout: 1800
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "scan",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--collection=${collection}", "--mode=${mode}", "--budget=${budget}",
           "--limit=${limit}", "--allow-prune=${allow_prune}"]
    params:
      collection: {default: "", description: "Collection name (empty scans all registered collections)"}
      mode: {default: "both", enum: ["both", "snapshot", "extract"], description: "both (snapshot then extract), snapshot only, or extract pending tags only"}
      budget: {default: "", description: "Optional wall-time budget in seconds, for each collection (the tag read stops cleanly and the next run takes up the rest; a folder walk cut short starts over, so give it more than the walk needs)"}
      limit: {default: "", description: "Optional max number of pending items to extract in this run"}
      allow_prune: {default: "", enum: ["", "yes"], description: "yes allows marking >50% of a collection missing if a bulk deletion was intentional"}
  - id: scan-start
    description: Start one detached, niced, owner-approved whole-pass scan of ONE collection (walks once then reads every pending tag in resumable slices without holding a seat turn or hitting the 30-minute ceiling; exits when done — one approval per pass)
    risk: act
    plan: true
    output: interpret
    timeout: 30
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "scan-start",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--collection=${collection}", "--mode=${mode}", "--slice-s=${slice_s}",
           "--allow-prune=${allow_prune}"]
    params:
      collection: {required: true, description: "Single registered collection name (e.g. music) — one approval covers one collection's pass"}
      mode: {default: "both", enum: ["both", "extract", "snapshot"], description: "both (full walk then all pending tags in slices), extract (resume pending tags without re-walking), or snapshot only"}
      slice_s: {default: "600", description: "Seconds per extraction slice (1 to 1800; default 600 — batches commit continuously and progress updates after each slice)"}
      allow_prune: {default: "", enum: ["", "yes"], description: "yes allows marking >50% of a collection missing if a bulk deletion was intentional"}
  - id: scan-status
    description: Check where a running or completed background scan pass stands (files seen, read, pending, failed, started/finished time; reads local state only)
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "scan-status",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}"]
  - id: scan-stop
    description: Stop a running background scan pass cleanly from the face or phone (commits current batch and leaves the catalog whole; owner-approved plan action)
    risk: act
    plan: true
    output: interpret
    timeout: 30
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "scan-stop",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}"]
  - id: find
    description: Fast local FTS5 and structured filter search across the catalog (works offline; never walks the share)
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "find",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--query=${query}", "--artist=${artist}", "--album=${album}",
           "--genre=${genre}", "--year=${year}", "--year-min=${year_min}",
           "--year-max=${year_max}", "--media-class=${media_class}",
           "--collection=${collection}", "--max-duration=${max_duration}",
           "--min-duration=${min_duration}", "--limit=${limit}"]
    params:
      query: {default: "", description: "Free-text search words across title, artist, album, genre, and path"}
      artist: {default: "", description: "Filter by artist substring"}
      album: {default: "", description: "Filter by album substring"}
      genre: {default: "", description: "Filter by genre substring"}
      year: {default: "", description: "Exact 4-digit year"}
      year_min: {default: "", description: "Minimum 4-digit year"}
      year_max: {default: "", description: "Maximum 4-digit year"}
      media_class: {default: "", enum: ["", "music", "comedy", "skit", "commercial", "spoken", "other"], description: "Filter by catalog media class"}
      collection: {default: "", description: "Filter to one collection name"}
      max_duration: {default: "", description: "Maximum duration in seconds"}
      min_duration: {default: "", description: "Minimum duration in seconds"}
      limit: {default: "30", description: "Max items to return (1 to 200)"}
  - id: browse
    description: Exact counts and top entries in the local catalog by artists, albums, genres, years, media_classes, or missing_tags
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "browse",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--what=${what}", "--collection=${collection}",
           "--media-class=${media_class}", "--limit=${limit}"]
    params:
      what: {default: "artists", enum: ["artists", "albums", "genres", "years", "media_classes", "missing_tags"], description: "What to count"}
      collection: {default: "", description: "Filter to one collection name"}
      media_class: {default: "", enum: ["", "music", "comedy", "skit", "commercial", "spoken", "other"], description: "Filter by media class"}
      limit: {default: "50", description: "Max rows to return (1 to 200)"}
  - id: playlist
    description: Export matching catalog tracks as an .m3u setlist on the seat's desk — immediately playable by mpv load-list, vlc, and radio start list= (dj's setlists are the station's, so one takes only collections marked on-air)
    risk: act
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "playlist",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--name=${name}", "--query=${query}", "--artist=${artist}",
           "--album=${album}", "--genre=${genre}", "--year=${year}",
           "--year-min=${year_min}", "--year-max=${year_max}",
           "--media-class=${media_class}", "--collection=${collection}",
           "--max-duration=${max_duration}", "--min-duration=${min_duration}",
           "--limit=${limit}"]
    params:
      name: {required: true, description: "Setlist name (saved as .xlii/agents/<seat>/setlist/<name>.m3u)"}
      query: {default: "", description: "Free-text search words"}
      artist: {default: "", description: "Filter by artist"}
      album: {default: "", description: "Filter by album"}
      genre: {default: "", description: "Filter by genre"}
      year: {default: "", description: "Exact year"}
      year_min: {default: "", description: "Minimum year"}
      year_max: {default: "", description: "Maximum year"}
      media_class: {default: "", enum: ["", "music", "comedy", "skit", "commercial", "spoken", "other"], description: "Filter by media class"}
      collection: {default: "", description: "Filter to one collection"}
      max_duration: {default: "", description: "Max duration in seconds"}
      min_duration: {default: "", description: "Min duration in seconds"}
      limit: {default: "50", description: "Max tracks in playlist (1 to 200)"}
  - id: tag-class
    description: Classify matching items under a folder prefix in the catalog as music, comedy, skit, commercial, spoken, or other (catalog-only; never touches files)
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "tag-class",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--collection=${collection}", "--media-class=${media_class}",
           "--path-prefix=${path_prefix}"]
    params:
      collection: {required: true, description: "Collection name"}
      media_class: {required: true, enum: ["music", "comedy", "skit", "commercial", "spoken", "other"], description: "Catalog media class"}
      path_prefix: {default: "", description: "Relative folder prefix inside the collection (e.g. Comedy)"}
  - id: tidbits
    description: Read or store verified short knowledge notes for an artist, album, item, or collection (ordered least-recently-used for Live DJ anti-repetition)
    risk: act
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "tidbits",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--scope=${scope}", "--key=${key}", "--label=${label}",
           "--text=${text}", "--source=${source}",
           "--mark-used=${mark_used}", "--limit=${limit}"]
    params:
      scope: {default: "", enum: ["", "artist", "album", "item", "collection"], description: "Scope of the tidbit"}
      key: {default: "", description: "Lookup key: artist name; album title for a note typed under it, or `Artist — Album` (the label a listing shows) for what enrich found; item id; or collection name"}
      label: {default: "", description: "Display label when adding a tidbit"}
      text: {default: "", description: "Non-empty saves a new tidbit; empty reads stored tidbits"}
      source: {default: "", description: "Provenance when saving (e.g. musicbrainz, wikipedia, owner)"}
      mark_used: {default: "", enum: ["", "yes"], description: "yes updates last_used_at for returned tidbits"}
      limit: {default: "10", description: "Max tidbits to return when reading"}
  - id: audit-tags
    description: Report extracted audio tracks missing core tags and output propose-only /play tags set lines (never writes audio files)
    risk: observe
    untrusted_output: true
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "audit-tags",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--collection=${collection}", "--limit=${limit}"]
    params:
      collection: {default: "", description: "Collection name (empty audits all)"}
      limit: {default: "25", description: "Max tracks to report (1 to 200)"}
  - id: enrich
    description: Enrich one bounded batch of unique catalog artists and albums from air-marked (on_air=yes) collections via the house's MusicBrainz and Wikipedia cards, writing 1-3 short sourced tidbits per pair for Live DJ (owner-approved plan action; paced <=1 req/s; stops under DARK; resumable; never writes audio files)
    risk: act
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 900
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "enrich",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--collection=${collection}", "--limit=${limit}",
           "--budget=${budget}", "--sources=${sources}",
           "--retry-errors=${retry_errors}"]
    params:
      collection: {default: "", description: "Collection name (empty enriches across air-marked on_air=yes collections only; off-air collections are refused)"}
      limit: {default: "50", description: "Max unique artist/album pairs in this batch (1 to 200)"}
      budget: {default: "300", description: "Wall-time budget in seconds (default 300, fits well inside the 900 s ceiling; remaining pairs stay pending for the next run)"}
      sources: {default: "musicbrainz,wikipedia", description: "Comma-separated keyless sources: musicbrainz, wikipedia"}
      retry_errors: {default: "", enum: ["", "yes"], description: "yes also retries pairs previously marked error"}
  - id: enrich-status
    description: Show local catalog enrichment queue counts (pending, done, skipped, error) and total stored DJ tidbits with zero network calls
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.library", "enrich-status",
           "--desk", "${XLII_DESK}", "--seat", "${XLII_SEAT}",
           "--collection=${collection}"]
    params:
      collection: {default: "", description: "Collection name (empty shows all collections)"}
---

# Collection Library

One local SQLite + FTS5 catalog (`~/.config/xlii/library/catalog.sqlite`) for
music and large collections across the whole house (`proposals/collection-library.md`).
It lives strictly on the box's own disk — never on a NAS share — and never
opens any collection file for writing.

- **Owner approval & on-air mark (`add`, `scan`, `scan-start`, `scan-stop`).**
  Registering a collection (`add`), running a foreground slice (`scan`), and
  starting or stopping a whole-pass background scan (`scan-start`, `scan-stop`)
  are `plan: true` (the owner's line via `/play library …`, never started by
  `dj` on its own). One `scan-start` covers one whole pass of one collection,
  runs niced in resumable slices without holding a seat turn, and exits when
  finished (a second pass or another collection needs a new approval).
  `scan-status` is observe-only and reports files seen, read, pending, failed,
  and start/finish times from local state. A collection
  is off-air by default; pass `on_air=yes` on `add` to mark a collection
  for the air. From the first collection registered, the radio station finds
  and plays only files under a marked one, and refuses any other path it is
  handed (the radio card says how). So mark the music's own collection at its
  first `add`: until it is marked, the station refuses the music it plays
  today. `add` on a collection that exists keeps what the line leaves out:
  its mark, its `include` and its `exclude`. So the folders a collection
  keeps back stay back, out of the scan and off the air, however many times
  it is added again; they change only when the line names them
  (`exclude=TBS,Ableton` sets them, `exclude=none` clears them; a folder
  really named none is written `none/`). The answer to `add` shows what the
  collection keeps back. Its `kind` is taken from the line, `audio` when
  left out. A `playlist` written
  into dj's setlist folder, which the station reads as its own, takes only
  on-air collections and names any it left out; a setlist on another seat's
  desk takes any collection.
- **Snapshot & diff (`scan`).** Walks each folder once, calling `stat` inside
  the folder's listing so CIFS attribute caches stay hot, skips unchanged files
  with zero opens, and extracts audio tags (all 14 `radio.AUDIO_SUFFIXES` via
  optional `mutagen` with `ffprobe` fallback) in resumable, budgeted batches.
  An unmounted or >50%-vanished root aborts pruning and marks the collection
  `offline` while keeping local search working.
- **Instant search & playlists (`find`, `browse`, `playlist`).** Queries run
  against local SQLite + FTS5 with zero share I/O and export `.m3u` setlists
  playable by `mpv`, `vlc`, and `radio`.
- **Classes (`tag-class`).** Classify non-music folders (`comedy`, `skit`,
  `commercial`, `spoken`) in the catalog. `enrich` works only through files
  classed `music`, which every audio file is until it is classed otherwise.
- **Catalog enrichment & tidbits (`enrich`, `enrich-status`, `tidbits`, `audit-tags`).**
  `enrich` (`plan: true`, owner-approved) works through unique `(artist, album)`
  pairs from air-marked (`on_air=yes`) music collections only, looking up via
  the house's `musicbrainz` and `wikipedia` cards in bounded batches (<=200
  pairs/run, caller-paced <=1 req/s for MusicBrainz, stopping under DARK,
  resumable across stops) and saving 1–3 short sourced tidbits per pair into the
  facts store for Live DJ to read locally first. `audit-tags` surfaces missing
  tags as propose-only `/play tags set` lines. Every returned filename, tag, and
  note arrives fenced as strangers' words (`untrusted_output: true`).
