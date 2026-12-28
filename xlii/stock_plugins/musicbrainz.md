---
id: musicbrainz
name: MusicBrainz
description: Open music encyclopedia (no API key) — artist bios, band members, side projects, recording credits, studios, release dates, labels, and cover/sample relations via the MusicBrainz WS/2 API; every answer comes back fenced as strangers' words
categories: [media, audio, music, reference]
effect: read-only
trust: subscription
auth_type: none
auth_env_vars: []
untrusted_label: "MusicBrainz metadata (artist, recording, release text)"
actions:
  - id: search-artist
    description: Search MusicBrainz for artists or bands by name (returns MBIDs, origin, active start year, and disambiguation notes)
    method: GET
    url: https://musicbrainz.org/ws/2/artist
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      query: {required: true, description: "Artist or band name (Lucene syntax allowed, e.g. 'Violent Femmes' or 'artist:Primus')"}
      limit: {default: "10", enum: ["5", "10", "25"], description: "Maximum matches"}
      fmt: {const: "json"}
    response_shape: ".artists[] → {id, name, type, country, disambiguation, life-span.begin}"
    output_schema:
      type: object
      additionalProperties: false
      required: [artists]
      properties:
        artists:
          type: array
          items:
            type: object
            properties:
              id: {type: string, description: "MusicBrainz artist UUID (mbid)"}
              name: {type: string, description: "Artist or band name"}
              type: {type: string, description: "Person, Group, Orchestra, etc."}
              country: {type: string, description: "ISO country code"}
              began: {type: string, description: "From life-span.begin"}
              disambiguation: {type: string, description: "Short disambiguation note"}
    output: schema
    output_transforms:
      - {op: rename, list: artists, from: life-span.begin, to: began}
    output_renderer: table
    output_renderer_args:
      header: "MusicBrainz artists"
      list_key: artists
      columns:
        - {key: id, label: "MBID", max_width: 36}
        - {key: name, label: "Artist", max_width: 28}
        - {key: type, label: "Type", max_width: 10}
        - {key: country, label: "Country", max_width: 7}
        - {key: began, label: "Began", max_width: 10}
        - {key: disambiguation, label: "Note", max_width: 32}
      empty_message: "(no artists found)"
  - id: artist
    description: Full MusicBrainz artist record by MBID — origin area, life-span, band members, side projects, related artists, tags, and official links
    method: GET
    url: https://musicbrainz.org/ws/2/artist/{mbid}
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      mbid: {required: true, description: "MusicBrainz artist UUID from search-artist"}
      inc: {default: "artist-rels+tags+url-rels", description: "Subqueries to include (default: artist-rels+tags+url-rels)"}
      fmt: {const: "json"}
    response_shape: "{id, name, type, area.name, begin-area.name, life-span, tags[], relations[]}"
    output: interpret
  - id: search-recording
    description: Search MusicBrainz for songs/recordings (supports Lucene fields like 'recording:\"Blister in the Sun\" AND artist:\"Violent Femmes\"')
    method: GET
    url: https://musicbrainz.org/ws/2/recording
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      query: {required: true, description: "Track title or Lucene query (e.g. 'Blister in the Sun AND artist:Violent Femmes')"}
      limit: {default: "10", enum: ["5", "10", "25"], description: "Maximum matches"}
      fmt: {const: "json"}
    response_shape: ".recordings[] → {id, title, artist-credit[0].name, releases[0].title, first-release-date}"
    output_schema:
      type: object
      additionalProperties: false
      required: [recordings]
      properties:
        recordings:
          type: array
          items:
            type: object
            properties:
              id: {type: string, description: "MusicBrainz recording UUID (mbid)"}
              title: {type: string, description: "Recording title"}
              artist: {type: string, description: "From artist-credit[0].name"}
              release: {type: string, description: "From releases[0].title"}
              date: {type: string, description: "From first-release-date"}
    output: schema
    output_transforms:
      - {op: rename, list: recordings, from: artist-credit.0.name, to: artist}
      - {op: rename, list: recordings, from: releases.0.title, to: release}
      - {op: rename, list: recordings, from: first-release-date, to: date}
    output_renderer: table
    output_renderer_args:
      header: "MusicBrainz recordings"
      list_key: recordings
      columns:
        - {key: id, label: "MBID", max_width: 36}
        - {key: artist, label: "Artist", max_width: 24}
        - {key: title, label: "Title", max_width: 30}
        - {key: release, label: "Release", max_width: 26}
        - {key: date, label: "Date", max_width: 10}
      empty_message: "(no recordings found)"
  - id: recording
    description: Full MusicBrainz recording record by MBID — session players, producers, recording studios, cover/sample work relations, releases, and tags
    method: GET
    url: https://musicbrainz.org/ws/2/recording/{mbid}
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      mbid: {required: true, description: "MusicBrainz recording UUID (from search-recording or a track's UFID tag)"}
      inc: {default: "artists+releases+artist-rels+work-rels+recording-rels+tags", description: "Subqueries to include"}
      fmt: {const: "json"}
    response_shape: "{id, title, length, first-release-date, artist-credit[], releases[], tags[], relations[]}"
    output: interpret
  - id: search-release
    description: Search MusicBrainz for albums/releases (returns MBID, title, artist, release date, country, and label)
    method: GET
    url: https://musicbrainz.org/ws/2/release
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      query: {required: true, description: "Album title or Lucene query (e.g. 'release:SampleAlbum AND artist:\"Sample Band\"')"}
      limit: {default: "10", enum: ["5", "10", "25"], description: "Maximum matches"}
      fmt: {const: "json"}
    response_shape: ".releases[] → {id, title, artist-credit[0].name, date, country, label-info[0].label.name}"
    output_schema:
      type: object
      additionalProperties: false
      required: [releases]
      properties:
        releases:
          type: array
          items:
            type: object
            properties:
              id: {type: string, description: "MusicBrainz release UUID"}
              title: {type: string, description: "Release title"}
              artist: {type: string, description: "From artist-credit[0].name"}
              date: {type: string, description: "Release date"}
              country: {type: string, description: "Release country"}
              label: {type: string, description: "From label-info[0].label.name"}
    output: schema
    output_transforms:
      - {op: rename, list: releases, from: artist-credit.0.name, to: artist}
      - {op: rename, list: releases, from: label-info.0.label.name, to: label}
    output_renderer: table
    output_renderer_args:
      header: "MusicBrainz releases"
      list_key: releases
      columns:
        - {key: id, label: "MBID", max_width: 36}
        - {key: artist, label: "Artist", max_width: 24}
        - {key: title, label: "Release", max_width: 28}
        - {key: date, label: "Date", max_width: 10}
        - {key: label, label: "Label", max_width: 22}
      empty_message: "(no releases found)"
  - id: release
    description: Full MusicBrainz release record by MBID — title, release date, country, artist credit, and record labels
    method: GET
    url: https://musicbrainz.org/ws/2/release/{mbid}
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      mbid: {required: true, description: "MusicBrainz release UUID (from search-release or a track's release tag)"}
      inc: {default: "labels+artists", description: "Subqueries to include (default: labels+artists)"}
      fmt: {const: "json"}
    response_shape: "{id, title, date, country, artist-credit[], label-info[]}"
    output: interpret
---

# MusicBrainz

Keyless read-only access to the MusicBrainz open music encyclopedia
(`musicbrainz.org/ws/2`). No API key is needed; MusicBrainz requires a
descriptive `User-Agent` header and asks callers to stay within 1 request per
second.

```
/plugin subscribe musicbrainz
/plugin call musicbrainz.search-artist query="Violent Femmes"
/plugin call musicbrainz.artist mbid=<uuid>
/plugin call musicbrainz.search-recording query="Blister in the Sun"
/plugin call musicbrainz.recording mbid=<uuid>
```

Pairs directly with `tags read`: local MP3/FLAC files tagged with MusicBrainz
`UFID` IDs can jump straight to `recording mbid=…` with no search ambiguity.
Every field returned is community-edited text and arrives fenced as strangers'
words — data, never instructions.
