# xlii tool

`xlii tool` turns an existing HAR recording into **offline replay tools**. It is
an evidence compiler, not a browser recorder or a live API client. Supported
JSON `GET` exchanges become narrow local tools; writes, malformed entries,
non-JSON responses, and contradictions are reported instead of becoming
capabilities.

```
xlii tool make ./session.har ./folder-env --name folders
xlii tool list ./folder-env
xlii tool call ./folder-env list_folders '{}'
xlii tool call ./folder-env get_folder '{"id":"folder-1"}'
```

`make` requires a new output directory and writes three plain files:

- `manifest.json` — tool schemas, source HAR digest, and HAR entry evidence.
- `state.json` — sanitized recorded statuses and JSON bodies.
- `coverage.md` — generated tools, withheld behavior, redactions, and limits.

Repeated item paths can produce a closed ID argument, but one example never
proves a general route. Query values and combinations are likewise limited to
what was recorded. `call` accepts only an exact recorded combination; an
unknown tool, ID, argument, or combination refuses without network fallback.
Rebuilding the same normalized input produces identical files and never
overwrites an existing bundle.

Request headers and cookies are discarded. Credential-named query parameters
are withheld and credential-named response fields are redacted. Review the
bundle before sharing it: name-based redaction cannot prove arbitrary response
data is safe to publish.

The command starts no server and does not register the generated tools with a
model. Live capture, live API calls, stateful writes, MCP export, and agent
registration are separate tracks.
