---
id: archive-audio
name: Internet Archive Audio
description: Keyless search and item metadata over Internet Archive audio collections — Live Music Archive (etree concert soundboards), netlabels, old-time radio, and 78rpm recordings; every title, note, and filename comes back fenced as strangers' words
categories: [media, audio, music, reference, discovery]
effect: read-only
trust: subscription
auth_type: none
auth_env_vars: []
untrusted_label: "Internet Archive metadata (titles, descriptions, taper notes, filenames)"
actions:
  - id: search
    description: Search Internet Archive audio items (Live Music Archive concerts, netlabels, old-time radio, podcasts) — returns identifiers, titles, creators, dates, and download counts
    method: GET
    url: https://archive.org/advancedsearch.php
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      q: {required: true, description: "Archive.org query (e.g. 'collection:etree AND \"Grateful Dead\" AND 1977', 'collection:oldtimeradio AND noir', or 'mediatype:audio AND blues')"}
      fl: {const: "identifier,title,creator,date,downloads"}
      rows: {default: "10", enum: ["5", "10", "25"], description: "Maximum results"}
      page: {default: "1", description: "Result page number"}
      sort: {default: "downloads desc", description: "Sort order (e.g. 'downloads desc', 'date asc', 'date desc')"}
      output: {const: "json"}
    response_shape: ".response.docs[] → {identifier, title, creator, date, downloads}"
    output_schema:
      type: object
      additionalProperties: false
      required: [response]
      properties:
        response:
          type: object
          properties:
            docs:
              type: array
              items:
                type: object
                properties:
                  identifier: {type: string, description: "Archive.org item identifier"}
                  creator: {type: string, description: "Artist or creator"}
                  title: {type: string, description: "Item title"}
                  date: {type: string, description: "Recording or release date"}
                  downloads: {type: integer, description: "Download count"}
    output: schema
    output_renderer: table
    output_renderer_args:
      header: "Internet Archive audio"
      list_key: response.docs
      columns:
        - {key: identifier, label: "Identifier", max_width: 32}
        - {key: creator, label: "Creator", max_width: 22}
        - {key: title, label: "Title", max_width: 34}
        - {key: date, label: "Date", max_width: 10}
        - {key: downloads, label: "DLs", max_width: 8}
      empty_message: "(no audio items found)"
  - id: item
    description: Full metadata and audio file list for one Internet Archive identifier — venue, date, coverage, lineage/taper notes, description, and track filenames (streamable/downloadable at https://archive.org/download/<identifier>/<file>)
    method: GET
    url: https://archive.org/metadata/{identifier}
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      identifier: {required: true, description: "Item identifier from search"}
    response_shape: "{metadata: {identifier, title, creator, date, venue, coverage, source, lineage, description}, files[]}"
    output: interpret
---

# Internet Archive Audio

Keyless read-only search and metadata lookup against `archive.org`, focused on
open audio collections:

- **Live Music Archive (`collection:etree`)** — artist-approved live concert
  soundboards and audience recordings, complete with venue, date, and taper
  lineage notes.
- **Old-Time Radio (`collection:oldtimeradio`)** — 1930s–1950s radio dramas,
  noir, sci-fi, and comedy broadcasts.
- **Netlabels (`collection:netlabels`)** and **78rpm (`collection:georgeblood`)**.

```
/plugin subscribe archive-audio
/plugin call archive-audio.search q='collection:etree AND "Grateful Dead" AND 1977'
/plugin call archive-audio.item identifier=<id>
```

This card only reads metadata — it downloads nothing to disk. Every title,
description, taper note, and filename arrives fenced as strangers' words.
