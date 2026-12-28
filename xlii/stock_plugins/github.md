---
id: github
name: GitHub (gh)
style: instrument
description: GitHub through gh on a fine-grained token of the house's own — store it here (set), then read runs any look (repo list, pr list, pr view, run list, issue list, api GET) at once and change runs on the owner's approve (issue create, pr create, label create, release create, workflow run — a billed CI run); destroy-tier calls (every merge, delete, archive, secret, deploy key, a repository's visibility, a commit straight to a branch, a GraphQL mutation) are refused here and run only from the owner's terminal (xlii stack destroy)
categories: [code, git, github, instrument]
effect: external-write
trust: subscription
risk: act
plan: false
untrusted_label: GitHub's answer
probe:
  binary: gh
transport:
  kind: argv
actions:
  - id: set
    description: Store the house's fine-grained GitHub token (only the repositories it needs) in the vault
    risk: act
    params:
      account: {account: true, form: true, default: "", description: "Which account this key is for (e.g. sample-org, or a client's name) — blank for the default; a call picks it with account=NAME"}
      GH_TOKEN: {secret: true, store: true, required: true, description: "A fine-grained token from github.com/settings/personal-access-tokens — only the repositories the house works on, only the permissions the jobs need"}
    output: raw
  - id: read
    description: One look — repo list, pr list -R owner/repo, pr view, pr checks, run list, run view --log-failed, issue list, release list, secret list (names only), api GET — sorted by code before it runs; a call that would change or destroy anything is refused with the line that runs it; output cut at 16,000 characters
    risk: observe
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "read", "--cli=github", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "gh's command [args], without the word gh, the repository named with -R — e.g. pr list -R owner/repo --json number,title"}
      account: {default: "", description: "Which stored account runs it (blank: the default, or the owner of the -R owner/repo when that account is stored)"}
  - id: change
    description: One call that changes the account and can be undone (issue create, issue comment, issue close, pr create, pr comment, label create, release create, workflow run, run rerun — the last three start a billed CI run) — the owner's approve runs it; destroy-tier calls are refused here too
    risk: act
    plan: true
    untrusted_output: true
    output: interpret
    timeout: 130
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.stack", "change", "--cli=github", "--command=${command}", "--by=${XLII_SEAT}", "--account=${account}"]
    params:
      command: {required: true, description: "gh's command [args] — e.g. issue create -R owner/repo --title 'Box SSH' --body '…'"}
      account: {default: "", description: "Which stored account runs it (blank: the default, or the owner of the -R owner/repo when that account is stored)"}
---

# GitHub (gh)

The stack seat's GitHub hands (proposals/stack.md S4), through `gh`. Every
call is sorted **by code** before anything runs, never by the seat:

- **read:** `repo list`, `pr list`, `pr view`, `pr diff`, `pr checks`,
  `run list`, `run view`, `issue list`, `release list`, `ruleset list`,
  `secret list` (names only), `search …`, `status`, and `api` with GET run at
  once.
- **change:** alters the account and can be undone (`issue create`,
  `issue comment`, `issue close`, `pr create`, `pr comment`, `label create`,
  `release create`, `run cancel`, `api` with POST, PATCH or PUT). It runs on
  the owner's approve. `workflow run`, `run rerun`, `pr create`, `pr reopen`
  and `pr ready` start a **billed CI run**, and the owner's line says so.
- **destroy:** **every merge** (`pr merge`, the merge endpoints: gh cannot
  say a pull request's base before it runs, and a merge into `main` is the
  owner's "push to main"), any delete, `repo archive`, a repository's
  visibility, every secret set, every SSH, GPG or deploy key added, a commit
  written straight to a branch (`api … contents`, `git/refs`), collaborators,
  rulesets, branch protection, webhooks, `api` with DELETE, and any GraphQL
  mutation. Never here: the owner runs it from their own terminal with
  `xlii stack destroy "github <call>"`, after the admin secret and the
  operation typed back.

A call the table does not know counts as a change. `gh auth`, `config`,
`alias`, `extension`, `browse` and `codespace` are refused, and so is any
first word gh does not ship (an alias or an extension runs code of its own).
Nothing works on a clone here: `pr checkout`, `repo clone`, downloads, `run
watch`, `--web`, `--clone`, `--source`, `--body-file` and `@file` values are
refused. gh runs from `/`, so every call names its repository with
`-R owner/repo`.

**The token.** github.com → Settings → Developer settings → Personal access
tokens → **Fine-grained tokens**: only the repositories the house works on,
only the permissions the jobs need (Contents, Issues and Pull requests read
for looks; write only where a job changes something). Store it with
`/plugin call github.set`; the secret goes through the form, straight to the
vault. Your own `gh auth login`, config, aliases and `GH_*`/`GITHUB_*`
variables never reach it: gh gets an empty config of the house's own.

Every call and every refusal is a line in `~/.xlii/stack-audit.jsonl`.
