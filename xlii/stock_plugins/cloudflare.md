---
id: cloudflare
name: Cloudflare (wrangler)
style: instrument
description: Cloudflare through wrangler on a token of the house's own — store it here (set), then read runs any look (whoami, d1 list, kv namespace list, r2 bucket list, deployments list) at once and change runs on the owner's approve (deploy, kv key put, d1 migrations apply, r2 bucket create); destroy-tier calls (delete, d1 execute, d1 export, every secret written, a credential uploaded, a container shell) are refused here and run only from the owner's terminal (xlii stack destroy)
categories: [cloud, hosting, cloudflare, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
untrusted_label: Cloudflare's answer
probe:
  binary: wrangler
transport:
  kind: argv
actions:
  - id: set
    description: Store the house's Cloudflare API token (narrowed to the job) and the account id in the vault
    risk: act
    params:
      account: {account: true, form: true, default: "", description: "Which account this key is for (e.g. sample-org, or a client's name) — blank for the default; a call picks it with account=NAME"}
      CLOUDFLARE_API_TOKEN: {secret: true, store: true, required: true, description: "An API token from dash.cloudflare.com → My Profile → API Tokens (the Edit Cloudflare Workers template, your account only)"}
      CLOUDFLARE_ACCOUNT_ID: {store: true, default: "", description: "Your account id (32 hex characters, Workers & Pages sidebar) — needed when the token reaches more than one account"}
    output: raw
  - id: read
    description: One look — whoami, deployments list, d1 list, d1 info, kv namespace list, kv key list, r2 bucket list, queues list, secret list (names only) — sorted by code before it runs; a call that would change or destroy anything is refused with the line that runs it; output cut at 16,000 characters
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "read", "--cli=cloudflare", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "wrangler's command [args], without the word wrangler — e.g. d1 list --json"}
      account: {default: "", description: "Which stored account runs it (blank: the default)"}
  - id: change
    description: One call that changes the account and can be undone (deploy, versions deploy, rollback, kv key put, d1 migrations apply --remote, r2 bucket create, queues create) — the owner's approve runs it; destroy-tier calls are refused here too
    risk: act
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "change", "--cli=cloudflare", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "wrangler's command [args] — e.g. kv key put greeting hello --namespace-id abc123 --remote"}
      account: {default: "", description: "Which stored account runs it (blank: the default)"}
---

# Cloudflare (wrangler)

The stack seat's Cloudflare hands (proposals/stack.md S3), through
`wrangler`. Every call is sorted **by code** before anything runs, never by
the seat:

- **read:** `whoami`, `deployments list`, `d1 list`, `kv namespace list`,
  `r2 bucket list`, `queues list`, `secret list` (names only) run at once.
- **change:** alters the account and can be undone (`deploy`,
  `versions deploy`, `rollback`, `kv key put`, `d1 migrations apply`,
  `r2 bucket create`). It runs on the owner's approve. Reading a stored value
  out (`kv key get`, `r2 object get`) is a change too.
- **destroy:** `delete` of anything, `d1 execute` (SQL can write anything),
  `d1 export` (the whole database out), every secret written (`secret put`,
  `pages secret`, `versions secret`, `secrets-store`), a credential uploaded
  (`cert upload`, `hyperdrive create`), and `containers ssh`. Never here: the
  owner runs it from their own terminal with
  `xlii stack destroy "cloudflare <call>"`, after the admin secret and the
  operation typed back.

A call the table does not know counts as a change. `wrangler login`, `auth`,
`dev`, `tail`, `init`, `types`, `tunnel run` and the local builds are refused
(a login, a local server, a stream that never ends, or a file written here),
as are `--profile`, `--cwd` and `--env-file`.

**The token.** dash.cloudflare.com → My Profile → API Tokens → Create Token,
from the **Edit Cloudflare Workers** template: your account only, only the
zones it needs; add D1, R2 or Pages edit if you use them. Skip IP filtering
on a changing address. Keep it separate from any other Cloudflare token (the
zodiac splash's Workers AI token stays its own). Store it with
`/plugin call cloudflare.set`; the secret goes through the form, straight to
the vault. Your own `wrangler login` and `CLOUDFLARE_*` variables never reach
it.

Every call and every refusal is a line in `~/.xlii/stack-audit.jsonl`.
