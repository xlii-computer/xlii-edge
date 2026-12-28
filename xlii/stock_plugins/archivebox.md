---
id: archivebox
name: ArchiveBox
description: Self-hosted web archive — snapshot URLs, search your archive, retrieve metadata (research store)
categories: [research, archive, self-hosted]
effect: external-write
trust: subscription
auth_type: token
auth_env_vars:
  - ARCHIVEBOX_API_TOKEN
  - ARCHIVEBOX_BASE
actions:
  - id: set
    description: Store the ArchiveBox URL and API token in the vault
    params:
      ARCHIVEBOX_BASE: {store: true, visible: true, required: true, description: "Base URL, no trailing slash. A local install: http://127.0.0.1:8000 (http, not https)"}
      ARCHIVEBOX_API_TOKEN: {secret: true, store: true, required: true, description: "ArchiveBox API token (one with an expiry date set)"}
    output: raw
  - id: list_snapshots
    description: List snapshots, oldest first (paginated) — narrow by tag, URL or the date archived
    method: GET
    url: ${ARCHIVEBOX_BASE}/api/v1/core/snapshots
    params:
      limit: {default: "20", description: "Items per page (max 500)"}
      offset: {default: "0", description: "The list runs oldest first: the newest sit at offset = total_items - limit"}
      page: {description: "Page number alternative to offset"}
      tag: {description: "Optional exact tag"}
      url: {description: "Optional exact URL"}
      created_at__gte: {description: "Optional: archived on or after this date (2026-12-01)"}
      created_at__lt: {description: "Optional: archived before this date"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
    response_shape: "{total_items, items[] → {id, url, title, created_at, tags, archive_path, num_archiveresults}}"
    output_schema:
      type: object
      additionalProperties: false
      required: [items]
      properties:
        total_items: {type: integer}
        items:
          type: array
          description: "Up to limit snapshots from response.items[]"
          items:
            type: object
            additionalProperties: false
            required: [id, url]
            properties:
              id: {type: string, description: "Snapshot UUID"}
              url: {type: string}
              title: {type: string}
              created_at: {type: string}
              tags: {type: array, items: {type: string}}
              archive_path: {type: string, description: "archive/<timestamp> — the archived copy's folder under ARCHIVEBOX_BASE"}
              num_archiveresults: {type: integer, description: "0 = indexed only, nothing captured yet"}
    output: schema
    output_transforms:
      - {op: first_of, from: [title, url], to: title, list: items}
    output_renderer: message_list
    output_renderer_args:
      header: "ArchiveBox snapshots"
      list_key: items
      item_template: "  · {title}\n      {url}\n      id={id} · {created_at} · {num_archiveresults} captured · {archive_path}"
      empty_message: "(no snapshots match)"
  - id: search
    description: Search snapshots by URL, title, tags, or free text
    method: GET
    url: ${ARCHIVEBOX_BASE}/api/v1/core/snapshots
    params:
      search: {required: true, description: "Search URL, title, tags, id, or timestamp"}
      limit: {default: "20"}
      tag: {description: "Optional exact tag filter"}
      created_at__gte: {description: "Optional: archived on or after this date (2026-12-01)"}
      created_at__lt: {description: "Optional: archived before this date"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
    response_shape: "{total_items, items[] → {id, url, title, created_at, tags, archive_path, num_archiveresults}}"
    output: schema
    output_transforms:
      - {op: first_of, from: [title, url], to: title, list: items}
    output_renderer: message_list
    output_renderer_args:
      header: "ArchiveBox search"
      list_key: items
      item_template: "  · {title}\n      {url}\n      id={id} · {created_at} · {num_archiveresults} captured · {archive_path}"
      empty_message: "(no matching snapshots)"
  - id: get_snapshot
    description: Get one snapshot by UUID (or prefix) / timestamp
    method: GET
    url: ${ARCHIVEBOX_BASE}/api/v1/core/snapshot/{snapshot_id}
    params:
      snapshot_id: {required: true, description: "Snapshot UUID, UUID prefix, or timestamp id"}
      with_archiveresults: {default: "false", description: "true = include every capture's full record (long); results lists them in short"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
    response_shape: "{id, url, title, created_at, tags, archive_path, num_archiveresults, archiveresults[]}"
  - id: results
    description: What was captured for one snapshot — each extractor (page copy, PDF, screenshot, text), whether it worked, and the file it wrote
    method: GET
    url: ${ARCHIVEBOX_BASE}/api/v1/core/archiveresults
    params:
      snapshot_id: {required: true, description: "Snapshot UUID (the id from list_snapshots / search)"}
      status: {description: "Optional: succeeded | failed | skipped"}
      extractor: {description: "Optional: one extractor (singlefile, pdf, screenshot, htmltotext, readability, wget, …)"}
      limit: {default: "50"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
    response_shape: "{total_items, items[] → {extractor, status, output, pwd, start_ts, end_ts}} — output is the file name under the snapshot's archive_path"
    output_schema:
      type: object
      additionalProperties: false
      required: [items]
      properties:
        total_items: {type: integer}
        items:
          type: array
          items:
            type: object
            additionalProperties: false
            required: [extractor, status]
            properties:
              extractor: {type: string}
              status: {type: string, description: "succeeded|failed|skipped"}
              output: {type: string, description: "File or folder under archive_path; an error line when it failed"}
    output: schema
    output_renderer: message_list
    output_renderer_args:
      header: "ArchiveBox captures"
      list_key: items
      item_template: "  · {extractor}: {status} — {output}"
      empty_message: "(no captures: indexed only, not run yet, or none match)"
  - id: add
    description: Queue one or more URLs to archive (write — creates snapshots on your server)
    method: POST
    url: ${ARCHIVEBOX_BASE}/api/v1/cli/add
    params:
      urls: {required: true, description: "JSON array of URL strings, e.g. [\"https://example.com\"]"}
      tag: {default: "", description: "Optional tag string applied to new snapshots"}
      depth: {default: "0", description: "0 = just these URLs; 1 = also one hop of outlinks"}
      parser: {default: "auto"}
      update: {default: "false", description: "true = re-archive if URL already exists"}
      overwrite: {default: "false"}
      index_only: {default: "false", description: "true = index URL only (fast); false = full extractors (slow, may hit client timeout)"}
      extractors: {default: "", description: "Comma list: only these run (title, singlefile, pdf, screenshot, htmltotext, readability, wget, media, …). Blank = all"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
      Content-Type: "application/json"
    response_shape: "{success, result, stdout, stderr, errors}"
    output_schema:
      type: object
      additionalProperties: false
      required: [success]
      properties:
        success: {type: boolean}
        result: {description: "CLI result payload (varies)"}
        stdout: {type: string}
        stderr: {type: string}
        errors: {type: array, items: {type: string}}
    output: schema
    output_renderer: text_template
    output_renderer_args:
      template: |-
        ArchiveBox add — success={success}
        {stdout}
  - id: rearchive
    description: Archive in full a URL already in the archive — an index-only snapshot, or one whose captures failed. Runs what is missing; overwrite=true redoes every capture (write)
    method: POST
    url: ${ARCHIVEBOX_BASE}/api/v1/cli/add
    params:
      urls: {required: true, description: "JSON array of URL strings already in the archive, e.g. [\"https://example.com\"]"}
      extractors: {default: "", description: "Comma list: only these run (singlefile, pdf, screenshot, htmltotext, …). Blank = all"}
      overwrite: {default: "false", description: "true = redo captures that already succeeded (replaces the old files)"}
      update: {const: "true"}
      index_only: {const: "false"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
      Content-Type: "application/json"
    response_shape: "{success, result, stdout, stderr, errors}"
    output_schema:
      type: object
      additionalProperties: false
      required: [success]
      properties:
        success: {type: boolean}
        stdout: {type: string}
        stderr: {type: string}
        errors: {type: array, items: {type: string}}
    output: schema
    output_renderer: text_template
    output_renderer_args:
      template: |-
        ArchiveBox rearchive — success={success}
        {stdout}
  - id: check_token
    description: Ask the server whether the stored API token is one it knows (no archive call is made)
    method: POST
    url: ${ARCHIVEBOX_BASE}/api/v1/auth/check_api_token
    params:
      token: {const: "${ARCHIVEBOX_API_TOKEN}"}
    headers:
      Content-Type: "application/json"
    response_shape: "{success, user_id} — success false = the server does not know this token"
    output_schema:
      type: object
      additionalProperties: false
      required: [success]
      properties:
        success: {type: boolean}
        user_id: {type: string}
    output: schema
    output_renderer: text_template
    output_renderer_args:
      template: "ArchiveBox token known to the server: {success}"
  - id: list_tags
    description: List tags in the archive
    method: GET
    url: ${ARCHIVEBOX_BASE}/api/v1/core/tags
    params:
      limit: {default: "100"}
    headers:
      Authorization: "Bearer ${ARCHIVEBOX_API_TOKEN}"
    response_shape: "{items[] → {id, name, slug, …}}"
---

# ArchiveBox

Self-hosted web archive ([archivebox.io](https://archivebox.io)). Your durable research store: WARC, PDF, screenshot, DOM, title, tags — all local. The REST API is **alpha** (django-ninja); endpoints live under `/api/v1/`.

This plugin is the **API side** of the research loop. A spawned browser is the **read/analysis side** — open a live page or an already-archived snapshot, let the agent inspect, then `add` anything worth keeping.

## Auth setup

1. Run ArchiveBox and create a **superuser** (API requires `is_superuser`).
2. Get an API token:
   - Admin UI → API → API Keys, or
   - `POST /api/v1/auth/get_api_token` with username/password
3. Run `archivebox.set` — base URL (plain) + API token (secret).

No trailing slash on `ARCHIVEBOX_BASE`. A local Docker install is `http://127.0.0.1:8000` — plain
`http`. Stored as `https` against a server that speaks `http`, every call times out in the SSL
handshake, before any token is checked.

`plugin_get` shows the stored `ARCHIVEBOX_BASE` under this card (the token never). Check it first
when a call cannot connect.

**Give the token an expiry date.** On ArchiveBox 0.8.x a token with no expiry makes every call fail
with HTTP 503 and `'NoneType' object has no attribute 'isoformat'`. The fix is in the admin:
API → API Tokens → the token → set Expires. The token itself stays the same.

Auth header: `Authorization: Bearer <token>` (also accepted: `X-ArchiveBox-API-Key`).

## Usage

### List / search snapshots

```bash
curl -s "${ARCHIVEBOX_BASE}/api/v1/core/snapshots?limit=20" \
  -H "Authorization: Bearer ${ARCHIVEBOX_API_TOKEN}"

curl -s "${ARCHIVEBOX_BASE}/api/v1/core/snapshots?search=arxiv.org&limit=20" \
  -H "Authorization: Bearer ${ARCHIVEBOX_API_TOKEN}"
```

### Reading back

A snapshot's `archive_path` (`archive/<timestamp>`) is its folder on the server. With the stored
`ARCHIVEBOX_BASE` (shown under this card by `plugin_get`):

- the archived copy's own page: `<ARCHIVEBOX_BASE>/<archive_path>/index.html`
- one captured file: `<ARCHIVEBOX_BASE>/<archive_path>/<output>`, where `output` comes from
  `results` — `singlefile.html` (the page as one file), `output.pdf`, `screenshot.png`,
  `htmltotext.txt` (the page's text)

To **show** the owner an archived copy, `browser` `open` that address. To **read** what an archived
page says, `browser` `dump` its `htmltotext.txt`. A snapshot with `num_archiveresults` 0 was only
indexed (`index_only=true`): there is no copy to open until it is archived in full
(`add` with `update=true`, `index_only=false`).

The list runs oldest first. For what was archived lately, pass `created_at__gte`, or page from the
end with `offset`.

### One snapshot (+ archive results)

```bash
curl -s "${ARCHIVEBOX_BASE}/api/v1/core/snapshot/{SNAPSHOT_ID}?with_archiveresults=true" \
  -H "Authorization: Bearer ${ARCHIVEBOX_API_TOKEN}"
```

### Add URLs (archive)

```bash
curl -s -X POST "${ARCHIVEBOX_BASE}/api/v1/cli/add" \
  -H "Authorization: Bearer ${ARCHIVEBOX_API_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"urls":["https://arxiv.org/abs/1706.03762"],"tag":"research","depth":0}'
```

`urls` must be a JSON array. On this server (`archivebox add` via `/api/v1/cli/add`) the
HTTP call often **blocks until extractors finish** — can exceed the default 30s plugin
timeout for heavy pages. Prefer small pages, set `index_only=true` for a fast index
row, or re-check with `list_snapshots` / `search` after a longer wait. Background
workers may still finish after a client timeout.

### Archive in full, or again

`add` with `index_only=true` only records the URL. `rearchive` runs the captures for URLs already
in the archive: what is missing by default, everything with `overwrite=true`. `extractors` narrows
either call to the captures wanted (`singlefile,pdf` is a page copy and a PDF, without the slow
media and wget passes). Then `results` shows what came out.

### When a call fails

1. `plugin_get archivebox` — is `ARCHIVEBOX_BASE` the right address and scheme?
2. `check_token` — does the server know the token? It answers without touching the archive.
3. A known token and HTTP 503 with `isoformat`: the token has no expiry date (Auth setup).

## Research assistant pattern

1. Discover: `arxiv.search`, `rss.fetch`, `hackernews.search`, `gdelt`, …
2. Park: `archivebox.add` with a tag (`project-x`, `lit-review`)
3. Retrieve: `archivebox.search` / `get_snapshot` for offline metadata + archive_path
4. Analyze (next substrate): spawn browser → open abs URL or local snapshot → agent reads / notes → optional KG / canvas write

Same spawned-browser door later serves PDF reading, wiki/KG inspection, and canvas — ArchiveBox is the **store**, not the viewer.

## Response shape

List endpoints return pagination wrappers:

```json
{"total_items": N, "page": 0, "limit": 20, "items": [/* Snapshot */]}
```

Snapshot fields of interest: `id`, `url`, `title`, `status`, `timestamp`, `tags`, `archive_path`, `num_archiveresults`.

## Notes

- API is alpha — fields may move between ArchiveBox releases.
- Only superuser tokens work; 403 usually means non-superuser or expired token (default ~30 days).
- A token with no expiry date fails every call on 0.8.x (HTTP 503, `isoformat`) — see Auth setup.
- ArchiveBox keeps one snapshot per URL: adding a URL again never makes a second copy.
- Not on this card, checked against 0.8.5rc51 (2026-12-07): `/cli/update` does its work and then
  answers 503 (`Snapshot is not JSON serializable`) — `rearchive` goes through `/cli/add` instead;
  `/cli/schedule` fails on every call (`no attribute 'show'`); `/cli/remove` deletes with no
  confirmation, so removing stays in the ArchiveBox admin.
- `add` is a write against *your* server (`external-write`). Don't point `ARCHIVEBOX_BASE` at someone else's instance.
- For public Internet Archive / Wayback, this plugin is the wrong tool — use those APIs separately.
