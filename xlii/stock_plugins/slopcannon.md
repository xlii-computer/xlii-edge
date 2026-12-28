---
id: slopcannon
name: SLOPCANNON
style: instrument
description: Music videos directed by a seat and rendered by SLOPCANNON (slop.cc) — install its agent skill, read readiness, rights and spend, and run its driver detached through every human gate; paid, and every upload and spend is the owner's approve
categories: [video, music, instrument]
effect: external-write
trust: always-confirm
risk: capture
plan: true
auth_type: bearer
auth_env_vars: [SLOPCANNON_AGENT_TOKEN]
probe:
  binary: node
transport:
  kind: argv
  limits: {limit: 50, max_credits: 1000000, concurrency: 16}
actions:
  - id: set-token
    description: Store the SLOPCANNON account token (from https://slop.cc/account) in the vault — a closed form, the keys panel's door for this card; the token never enters chat
    risk: act
    output: raw
    params:
      token: {required: true, secret: true, store: SLOPCANNON_AGENT_TOKEN, description: "Your SLOPCANNON agent token from https://slop.cc/account"}
  - id: install
    description: Fetch SLOPCANNON's agent skill (SKILL.md, references, its node driver) from slop.cc's well-known index into the global skills folder; update=yes fetches it again and names what changed
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "install", "--update", "${update}"]
    params:
      update: {default: "no", description: "yes to fetch an installed skill again"}
  - id: caps
    description: Can SLOPCANNON quote, submit and deliver right now (no token, nothing spent); records the endpoints in the production's ledger
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "caps", "${folder}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder on the desk (it holds the song, references, production.json and the driver's ledger)"}
  - id: rights
    description: The platform's rights statement, its version and the Terms / Acceptable Use links — show the owner all of it verbatim before any upload
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "rights", "${folder}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
  - id: status
    description: The production's ledger as a table — readiness, rights version presented, and per scene the project, assets, quote, generation, download
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "status", "${folder}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
  - id: usage
    description: The account's Cannon Credit ledger, newest first — holds, debits, refunds, purchases
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "usage", "${folder}", "--limit", "${limit}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
      limit: {default: "10", kind: number, description: "Entries, 1 to 50"}
  - id: workspace
    description: A project's scenes, their takes, the selected take and the revision a change must carry
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "workspace", "${folder}", "--project", "${project}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
      project: {required: true, description: "The project id"}
  - id: run
    description: The managed drive (upload, quote, first scene, the rest, assembly), started detached — it stops at every human gate (rights, approval and budget, first-scene review) and last says which
    risk: capture
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "run", "${folder}", "--production", "${production}",
           "--rights-accepted", "${rights_accepted}", "--approve", "${approve}", "--max-credits", "${max_credits}",
           "--review-first", "${review_first}", "--assembly", "${assembly}", "--concurrency", "${concurrency}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
      production: {default: "production.json", description: "The production file inside the folder"}
      rights_accepted: {default: "none", description: "The platform's rights version (rights-YYYY-MM-DD-vN) — only after the owner read the statement and said yes in their own words"}
      approve: {default: "none", description: "all to approve the quoted scenes — only with the owner's yes to the quote"}
      max_credits: {default: "0", kind: number, description: "The whole-project Cannon Credit ceiling the owner set (0 = none yet)"}
      review_first: {default: "none", description: "The sha256 of the first take the owner reviewed and accepted"}
      assembly: {default: "server", description: "server (included) or local (uses ffmpeg on this box)"}
      concurrency: {default: "4", kind: number, description: "Scenes in flight after the first-scene review, 1 to 16"}
  - id: last
    description: Where the detached run got to — running, stopped at a gate with what it needs, finished, or failed
    risk: observe
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "last", "${folder}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
  - id: stop
    description: Stop the detached run; the driver's ledger keeps every accepted job, and a later run resumes rather than repeats paid work
    risk: act
    output: interpret
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.slopcannon", "stop", "${folder}"]
    params:
      folder: {required: true, kind: folder, description: "The production folder"}
---

# SLOPCANNON

[SLOPCANNON](https://slop.cc) is a hosted music-video harness: bring a song,
reference images for the cast and an idea; the seat directs the film scene by
scene, SLOPCANNON generates the takes (MiniMax Hailuo, timed lip-sync), keeps
them in one project and assembles the finished MP4 on its server. It is paid
(Cannon Credits on the owner's account) and it publishes its own agent skill
and a node driver for it; this card installs the one and plays the other.

**Setup, once.** `install` fetches the skill from
`https://slop.cc/.well-known/skills/` into the global skills folder (every
file's SHA-256 recorded; `update=yes` names what changed). The owner creates a
token at `https://slop.cc/account` and stores it through the keys panel
(keys:// → slopcannon, the card's `set-token` form) or, in a terminal,
`xlii auth set slopcannon SLOPCANNON_AGENT_TOKEN` (it prompts; the token never enters chat)
— it reaches the driver from the vault as `SLOPCANNON_AGENT_TOKEN`, never as a
flag, and the driver's environment carries nothing else of the desk's.
Node.js 22 or newer must be on PATH (the probe).

**A production is a folder on the desk** holding the song, the reference
images, the `production.json` the seat writes from the owner's brief (the
skill's `references/agent-cli.md` has its shape) and the driver's ledger.
`caps`, `rights`, `status`, `usage`, `workspace` and `last` only read.

**Every gate is the owner's.** The card is `plan: true` and `run` is
capture-class (the song and references leave the box, credits are spent), so
a seat never runs it itself: it proposes the exact `/play slopcannon run …`
line and the owner's approve runs it. `run` starts the driver detached — a
film takes minutes to hours, longer than a verb may hold the door — and stops
with exit 2 at each human gate; `last` says which. The flags that pass a gate
ride the line the owner approves:

- `rights_accepted=<version>` — only after the seat showed `rights`
  verbatim, named the files, and the owner said yes in their own words;
- `approve=all max_credits=<ceiling>` — only for the quote the owner saw;
- `review_first=<sha256>` — only after the owner watched the first take.

Assembly is included on the server; `assembly=local` finishes with ffmpeg on
this box instead. `stop` ends a run; the ledger keeps every accepted job, so
the next `run` resumes and never repeats paid work.
