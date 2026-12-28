---
id: supabase
name: Supabase CLI
style: instrument
description: The Supabase CLI on a token of the house's own — store it here (set), then read runs any look (projects list, functions list, secrets list, inspect) at once and change runs on the owner's approve (functions deploy, db push, branches create); destroy-tier calls (projects delete, db reset, db dump, db query, every key or secret read or set) are refused here and run only from the owner's terminal (xlii stack destroy); hosted projects only, by --project-ref
categories: [cloud, database, supabase, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
untrusted_label: Supabase's answer
probe:
  binary: supabase
transport:
  kind: argv
actions:
  - id: set
    description: Store the house's Supabase access token (and, for db push/lint/migration list, the database password) in the vault
    risk: act
    params:
      account: {account: true, form: true, default: "", description: "Which account this key is for (e.g. sample-org, or a client's name) — blank for the default; a call picks it with account=NAME"}
      SUPABASE_ACCESS_TOKEN: {secret: true, store: true, required: true, description: "An access token from supabase.com/dashboard/account/tokens (sbp_…)"}
      SUPABASE_DB_PASSWORD: {secret: true, store: true, default: "", description: "The project's database password — only for db push, db lint and migration list; leave empty otherwise"}
    output: raw
  - id: read
    description: One look — projects list, functions list --project-ref <ref>, secrets list (names only), branches list, storage ls, inspect db …, gen types — sorted by code before it runs; a call that would change or destroy anything is refused with the line that runs it; output cut at 16,000 characters
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "read", "--cli=supabase", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "group command [args] — e.g. functions list --project-ref abcd1234"}
      account: {default: "", description: "Which stored account runs it (blank: the default)"}
  - id: change
    description: One call that changes a project and can be undone (functions deploy, db push, branches create, config push, domains create) — the owner's approve runs it; add --yes, as the CLI's own prompt cannot be answered here; destroy-tier calls are refused here too
    risk: act
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "change", "--cli=supabase", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "group command [args] — e.g. functions deploy hello --project-ref abcd1234 --yes"}
      account: {default: "", description: "Which stored account runs it (blank: the default)"}
---

# Supabase CLI

The stack seat's Supabase hands (proposals/stack.md S2). Every call is sorted
**by code** before anything runs, never by the seat:

- **read:** `projects list`, `functions list`, `secrets list` (names only),
  `branches list`, `storage ls`, `inspect db …`, `gen types` run at once.
- **change:** alters a project and can be undone (`functions deploy`,
  `db push`, `branches create`, `config push`). It runs on the owner's approve;
  add `--yes`, since the CLI's own prompt cannot be answered from here.
- **destroy:** `projects delete`, `db reset`, `functions delete`,
  `storage rm`, `backups restore`, and also **`db dump`** (a copy of the whole
  database leaves), **`db query`** (SQL can write anything), and every key or
  secret read or written (`projects api-keys`, `secrets set`, `gen keys`,
  `encryption get-root-key`). Never here: the owner runs it from their own
  terminal with `xlii stack destroy "supabase <call>"`, after the admin secret
  and the operation typed back.

A call the table does not know counts as a change. `supabase login`, `link`,
`init`, `start`/`stop` and the other local Docker commands are refused (the
seat manages hosted projects, named with `--project-ref`), as are
`--profile`, `--workdir`, `--debug`, `--db-url`, `--password` and any
`postgres://` value.

**The token.** A Supabase access token reaches the whole account and cannot be
narrowed, which is why the table above is strict. Make one for the house alone
at supabase.com/dashboard/account/tokens, named so you can revoke it, and
store it with `/plugin call supabase.set`; the secret goes through the form,
straight to the vault. The database password is optional, only for `db push`,
`db lint` and `migration list`, and it reaches the CLI by environment, never
on its command line. Your own `supabase login` and `SUPABASE_*` variables
never reach it.

Every call and every refusal is a line in `~/.xlii/stack-audit.jsonl`.
