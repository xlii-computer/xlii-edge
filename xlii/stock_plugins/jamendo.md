---
id: jamendo
name: Jamendo
description: Independent and Creative Commons music catalog via Jamendo API v3.0 (free client_id) — search tracks by mood, genre tag, tempo, or vocal/instrumental, inspect artists, and get direct CC stream and download links; every answer comes back fenced as strangers' words
categories: [media, audio, music, discovery]
effect: read-only
trust: subscription
auth_type: query_param
auth_env_vars:
  - JAMENDO_CLIENT_ID
untrusted_label: "Jamendo catalog text (track, artist, album, tags)"
actions:
  - id: set
    description: Store your free Jamendo API client_id in the vault (from devportal.jamendo.com)
    params:
      JAMENDO_CLIENT_ID: {secret: true, store: true, required: true, description: "Free client_id from devportal.jamendo.com"}
    output: raw
  - id: search-tracks
    description: Search Creative Commons tracks on Jamendo by text, mood/genre tags, vocal/instrumental, or speed (returns track IDs, artist, album, duration, and stream URL)
    method: GET
    url: https://api.jamendo.com/v3.0/tracks/
    untrusted_output: true
    params:
      client_id: {const: "${JAMENDO_CLIENT_ID}"}
      format: {const: "json"}
      search: {description: "Free-text search over track, album, and artist names"}
      fuzzytags: {description: "Space- or plus-separated mood/genre tags (e.g. 'rock+instrumental', 'synthwave', 'chillout')"}
      vocalinstrumental: {enum: ["", "vocal", "instrumental"], default: "", description: "Filter to vocal or instrumental tracks"}
      speed: {enum: ["", "verylow", "low", "medium", "high", "veryhigh"], default: "", description: "Tempo band filter"}
      order: {default: "popularity_week", enum: ["popularity_week", "popularity_month", "popularity_total", "releasedate_desc", "buzzrate"], description: "Sort order"}
      limit: {default: "10", enum: ["5", "10", "20"], description: "Maximum tracks"}
    response_shape: ".results[] → {id, name, artist_name, album_name, duration, releasedate, audio, audiodownload, license_ccurl}"
    output_schema:
      type: object
      additionalProperties: false
      required: [results]
      properties:
        results:
          type: array
          items:
            type: object
            properties:
              id: {type: string, description: "Jamendo track id"}
              artist_name: {type: string, description: "Artist name"}
              name: {type: string, description: "Track title"}
              album_name: {type: string, description: "Album title"}
              duration: {type: integer, description: "Track length in seconds"}
              releasedate: {type: string, description: "Release date YYYY-MM-DD"}
              audio: {type: string, description: "Direct CC stream URL"}
    output: schema
    output_renderer: table
    output_renderer_args:
      header: "Jamendo tracks"
      list_key: results
      columns:
        - {key: id, label: "ID", max_width: 10}
        - {key: artist_name, label: "Artist", max_width: 22}
        - {key: name, label: "Track", max_width: 28}
        - {key: duration, label: "Sec", max_width: 5}
        - {key: releasedate, label: "Released", max_width: 10}
        - {key: audio, label: "Stream", max_width: 40}
      empty_message: "(no Jamendo tracks found)"
  - id: discover
    description: Discovery Hour lookup — fetch Creative Commons tracks with full musicinfo tags, CC license URL, stream URL, and download permission for DJ intros
    method: GET
    url: https://api.jamendo.com/v3.0/tracks/
    untrusted_output: true
    params:
      client_id: {const: "${JAMENDO_CLIENT_ID}"}
      format: {const: "json"}
      include: {const: "musicinfo+licenses"}
      fuzzytags: {required: true, description: "Genre/mood tags (e.g. 'stoner+rock', 'ambient+electronic', 'jazz')"}
      vocalinstrumental: {enum: ["", "vocal", "instrumental"], default: "", description: "Filter to vocal or instrumental"}
      speed: {enum: ["", "verylow", "low", "medium", "high", "veryhigh"], default: "", description: "Tempo band"}
      order: {default: "popularity_month", enum: ["popularity_week", "popularity_month", "popularity_total", "releasedate_desc", "buzzrate"], description: "Sort order"}
      limit: {default: "10", enum: ["5", "10", "15"], description: "Maximum tracks"}
    response_shape: ".results[] → {id, name, artist_name, album_name, duration, releasedate, audio, audiodownload, audiodownload_allowed, license_ccurl, musicinfo}"
    output: interpret
  - id: artist
    description: Look up an independent Jamendo artist — website, join date, and origin city/country for DJ intros
    method: GET
    url: https://api.jamendo.com/v3.0/artists/locations/
    untrusted_output: true
    params:
      client_id: {const: "${JAMENDO_CLIENT_ID}"}
      format: {const: "json"}
      namesearch: {required: true, description: "Artist name search"}
      limit: {default: "5", enum: ["5", "10"], description: "Maximum matches"}
    response_shape: ".results[] → {id, name, website, joindate, locations[]}"
    output: interpret
---

# Jamendo

Read-only discovery over Jamendo's Creative Commons independent music catalog
(`api.jamendo.com/v3.0`). Requires a free `client_id` from
`devportal.jamendo.com`, stored once in the vault:

```
/plugin subscribe jamendo
/plugin call jamendo.set
/plugin call jamendo.search-tracks fuzzytags=rock+instrumental speed=medium
/plugin call jamendo.discover fuzzytags=synthwave vocalinstrumental=instrumental
/plugin call jamendo.artist namesearch="Artist Name"
```

This card only searches and reads catalog metadata — it downloads nothing to
disk. Every title, artist name, and tag arrives fenced as strangers' words.
