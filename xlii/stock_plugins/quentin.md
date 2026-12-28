---
id: quentin
name: Quentin production desk
style: instrument
description: Quentin's free desk helpers for short films — initialize a production folder on quentin's desk, save scribe's script, stage production.json for SLOPCANNON, deliver the finished summary, and inspect the house-owned spend ledger (read-only); spends nothing
categories: [video, music, instrument]
effect: local-system
trust: subscription
risk: act
plan: false
probe:
  module: json
transport:
  kind: argv
actions:
  - id: init
    description: Create a new film folder on quentin's desk (~/.xlii/agents/quentin/desk/films/<name>/) and write brief.md; refuses an existing film name; spends nothing
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.quentin", "init", "--name", "${name}", "--brief=${brief}", "--max-credits", "${max_credits}"]
    params:
      name: {required: true, description: "New film slug (letters, digits, . _ -)"}
      brief: {required: true, description: "The owner's short-film brief"}
      max_credits: {default: "100", kind: number, description: "Whole-project Cannon Credit ceiling for SLOPCANNON"}
  - id: brief
    description: Save scribe's script (read on stdin as data) into script.md inside quentin's film folder; spends nothing
    risk: act
    output: raw
    stdin: reply
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.quentin", "brief", "--name", "${name}"]
    params:
      name: {required: true, description: "The film slug"}
      reply: {required: true, data: true, description: "Scribe's script text, passed on stdin as data"}
  - id: stage
    description: Verify keyframe.png and score.mp3 inside quentin's film folder and write production.json for SLOPCANNON (never writes gate keys like rightsAccepted or approve); spends nothing
    risk: act
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.quentin", "stage", "--name", "${name}", "--brief=${brief}"]
    params:
      name: {required: true, description: "The film slug"}
      brief: {default: "", description: "Short brief/title for production.json"}
  - id: deliver
    description: Print the finished piece location on quentin's desk alongside a read-only summary from the house-owned film spend ledger; spends nothing
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.quentin", "deliver", "--name", "${name}"]
    params:
      name: {required: true, description: "The film slug"}
  - id: ledger
    description: Read-only view of quentin's daily caps (dollars and Cannon Credits), today's spend, and optionally one film's spend ledger; never writes the ledger
    risk: observe
    output: raw
    argv: ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.quentin", "ledger", "--film=${film}"]
    params:
      film: {default: "", description: "Optional film slug to show per-film spend lines"}
---

# Quentin production desk

Free local desk helpers for the `quentin` producer seat and the `quentin-reel`
stock task.

- Production briefs, scripts, key frames, Lyria scores, `production.json`, and
  finished cuts live on `quentin`'s own agent desk at
  `~/.xlii/agents/quentin/desk/films/<name>/`.
- The per-film spend ledger lives off `quentin`'s desk under
  `<config>/quentin/ledger/` where no seat's tools write; `quentin ledger` and
  `quentin deliver` only read it.
- `stage` writes `production.json` with zero SLOPCANNON gate keys
  (`rightsAccepted` and `approve` ride only on the owner's approved `/play`
  line).
